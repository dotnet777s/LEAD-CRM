import io
import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from PIL import Image

from captacao import artes, copys, meta_ads
from catalogo.models import FotoArquivo, FotoVeiculo

from .helpers import novo_veiculo


def jpeg(cor=(120, 130, 140), tam=(800, 600)):
    b = io.BytesIO()
    Image.new("RGB", tam, cor).save(b, "JPEG")
    return b.getvalue()


def recorte_falso(img):
    """Troca o modelo: um 'carro' retangular, para testar o desenho sem depender da rede neural."""
    carro = Image.new("RGBA", (600, 260), (200, 30, 30, 255))
    return carro, True


class ArtesTests(TestCase):
    def setUp(self):
        self.v = novo_veiculo(marca="Fiat", modelo="Argo", versao="1.0 Drive", ano_modelo=2025, valor_venda=Decimal("71990"), fotos=2)
        for f in FotoVeiculo.objects.filter(veiculo_rid=self.v.rid):
            FotoArquivo.objects.create(foto=f, jpeg=jpeg(), miniatura=jpeg(tam=(200, 150)))

    def test_cada_formato_sai_no_tamanho_certo_e_fica_em_cache(self):
        with override_settings(ARTES_CACHE=__import__("tempfile").mkdtemp()):
            for formato, (w, h) in {"feed": (1080, 1350), "stories": (1080, 1920), "quadrado": (1080, 1080)}.items():
                caminho = artes.gerar(self.v, "oferta", formato, recorte=recorte_falso)
                self.assertEqual(Image.open(caminho).size, (w, h))
            antes = caminho.stat().st_mtime_ns
            self.assertEqual(artes.gerar(self.v, "oferta", "quadrado", recorte=recorte_falso).stat().st_mtime_ns, antes)

    def test_mudar_o_preco_refaz_a_arte(self):
        with override_settings(ARTES_CACHE=__import__("tempfile").mkdtemp()):
            a = artes.gerar(self.v, "confianca", "feed", recorte=recorte_falso)
            self.v.valor_venda = Decimal("69990")
            self.v.save()
            b = artes.gerar(self.v, "confianca", "feed", recorte=recorte_falso)
            self.assertNotEqual(a, b)
            self.assertFalse(a.exists())                      # só a versão atual fica no disco

    def test_sem_foto_ou_formato_invalido(self):
        sem = novo_veiculo(modelo="Mobi", fotos=0)
        with self.assertRaises(FileNotFoundError):
            artes.gerar(sem, "oferta", "feed", recorte=recorte_falso)
        with self.assertRaises(ValueError):
            artes.gerar(self.v, "x", "feed", recorte=recorte_falso)

    def test_recorte_ruim_usa_a_foto_inteira(self):
        with override_settings(ARTES_CACHE=__import__("tempfile").mkdtemp()):
            p = artes.gerar(self.v, "oferta", "feed", recorte=lambda img: (img.convert("RGBA"), False))
            self.assertEqual(Image.open(p).size, (1080, 1350))

    def test_modelo_de_recorte_existe_no_projeto(self):
        self.assertTrue(artes.disponivel())


class TextosTests(TestCase):
    def test_textos_seguem_as_regras_da_loja(self):
        v = novo_veiculo(marca="Fiat", modelo="Argo", ano_modelo=2025, cor="Preto", km=45000, opcionais=["Câmera de ré", "Central multimídia"])
        kit = copys.kit(v)
        tudo = " ".join(t["texto"] for t in kit["textos"]) + kit["mensagem"] + " ".join(kit["titulos"])
        self.assertNotIn("http", tudo)
        self.assertNotIn("Preto", tudo)
        self.assertNotIn("45.000", tudo)
        self.assertNotIn("aprova", tudo.lower().replace("aprovada", ""))      # nunca promete crédito aprovado
        self.assertEqual(len(kit["textos"]), 4)
        self.assertTrue(all(len(t) <= 40 for t in kit["titulos"]))
        self.assertIn("Ainda está disponível?", kit["mensagem"])
        self.assertIn("Câmera de ré", kit["textos"][0]["texto"])

    def test_nome_do_anuncio_e_reconhecido_pelo_crm(self):
        v = novo_veiculo(modelo="Spin", ano_modelo=2024)
        nome = copys.nome_do_anuncio(v, "oferta")
        self.assertEqual(nome, "AD - OFERTA - SPIN 24")
        self.assertTrue(re.search(r"\b([a-z0-9-]{3,}|\d{3})\s+(\d{2})\s*$", nome.lower()))   # mesmo padrão do alerta de estoque


class TelasArtesTests(TestCase):
    def setUp(self):
        self.v = novo_veiculo(modelo="Argo", fotos=2)
        for f in FotoVeiculo.objects.filter(veiculo_rid=self.v.rid):
            FotoArquivo.objects.create(foto=f, jpeg=jpeg(), miniatura=jpeg(tam=(200, 150)))

    def test_so_gestor(self):
        U = get_user_model()
        self.client.force_login(U.objects.create_user("vend", password="x12345678"))
        self.assertEqual(self.client.get("/anuncios/artes/").status_code, 403)          # a lista de prioridades é do gestor
        self.assertEqual(self.client.get(f"/anuncios/artes/{self.v.pk}/").status_code, 200)   # gerar a arte de um carro é de todos
        self.client.logout()
        self.assertEqual(self.client.get(f"/anuncios/artes/{self.v.pk}/oferta/feed.jpg").status_code, 302)

    def test_botao_gerar_arte_aparece_no_estoque(self):
        self.client.force_login(get_user_model().objects.create_user("vend", password="x12345678"))
        self.assertContains(self.client.get("/carros/"), f"/anuncios/artes/{self.v.pk}/")
        self.assertContains(self.client.get(f"/carros/{self.v.pk}/"), "Gerar arte com fundo novo")

    def test_paginas_e_imagem_para_o_gestor(self):
        self.client.force_login(get_user_model().objects.create_superuser("chefe", password="x12345678"))
        self.assertContains(self.client.get("/anuncios/artes/"), "Artes e textos")
        r = self.client.get(f"/anuncios/artes/{self.v.pk}/")
        self.assertContains(r, "Textos prontos")
        self.assertContains(r, "AD - OFERTA - ARGO")
        with override_settings(ARTES_CACHE=__import__("tempfile").mkdtemp()):
            with unittest_patch(artes, "recortar", recorte_falso):
                r = self.client.get(f"/anuncios/artes/{self.v.pk}/oferta/quadrado.jpg?baixar=1")
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/jpeg"))
        self.assertIn("attachment", r["Content-Disposition"])


def unittest_patch(obj, nome, novo):
    from unittest import mock
    return mock.patch.object(obj, nome, novo)
