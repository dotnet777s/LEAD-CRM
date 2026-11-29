import hashlib
import hmac
import time

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from catalogo.models import FotoVeiculo, Veiculo


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class PonteStudioTests(TestCase):
    def setUp(self):
        self.v = Veiculo.objects.create(rid="77", placa="ABC1D23", marca="TOYOTA", modelo="YARIS", ano_modelo=2019, km=45000,
                                        valor_venda=69900, cambio="AUTOMATICO", opcionais=["Ar digital"], sincronizado_em=timezone.now())
        FotoVeiculo.objects.create(id="a", veiculo_rid="77", ordem=1, url="https://x/1.jpg")
        FotoVeiculo.objects.create(id="b", veiculo_rid="77", ordem=2, url="https://x/2.jpg")

    def test_estoque_exige_token(self):
        self.assertEqual(self.client.get("/api/studio-estoque/").status_code, 403)
        self.assertEqual(self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="errado").status_code, 403)

    def test_estoque_formato_do_studio(self):
        r = self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="seg")
        self.assertEqual(r.status_code, 200)
        v = r.json()["veiculos"][0]
        self.assertEqual((v["id"], v["marca"], v["status"], v["fotos"]), (self.v.pk, "Toyota", "loja_olinda", ["https://x/1.jpg", "https://x/2.jpg"]))
        self.assertEqual(v["valor_venda"], 69900.0)
        self.assertEqual(v["ficha"]["diferenciais"], ["Ar digital"])

    def test_retirado_antigo_nao_vai(self):
        Veiculo.objects.create(rid="78", marca="FIAT", modelo="UNO", ano_modelo=2010, status="retirado",
                               sincronizado_em=timezone.now() - timezone.timedelta(days=200))
        ids = [x["modelo"] for x in self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="seg").json()["veiculos"]]
        self.assertNotIn("Uno", ids)

    def test_ir_studio_precisa_login_e_entrega_cookie_valido(self):
        self.assertEqual(self.client.get("/ir-studio/").status_code, 302)
        u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(u)
        r = self.client.get("/ir-studio/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/studio/")
        ts, ass = r.cookies["studio_login"].value.split(".")
        self.assertEqual(ass, hmac.new(b"seg", ts.encode(), hashlib.sha256).hexdigest())
        self.assertLess(abs(time.time() - int(ts)), 10)


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class EstudioNoCrmTests(TestCase):
    def setUp(self):
        from unittest import mock
        self.u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(self.u)
        self.v = Veiculo.objects.create(rid="9", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas = []
        hoje = timezone.localdate().isoformat()
        base = {"data": hoje, "hora": "10:00", "projeto": "p1", "crm_id": self.v.pk, "descricao": "d", "motivo": "m", "legenda": "L", "thumb": "https://x/t.jpg", "carro": "Chevrolet Tracker 2024"}
        self.story = dict(base, id="s1", formato="story", tipo="oferta", status="sugerido", titulo="Oferta rápida: Tracker")
        self.reels = dict(base, id="r1", formato="reels", tipo="reels", status="sugerido", titulo="Reels · tour guiado: Tracker", hora="12:00")

        def falso(metodo, caminho, **kw):
            self.chamadas.append((metodo, caminho))
            if caminho.startswith("/api/sugestoes/s1"):
                return self.story
            if caminho.startswith("/api/sugestoes/r1"):
                return self.reels
            if caminho.startswith("/api/sugestoes"):
                return [self.story, self.reels]
            if caminho == "/api/saude":
                return {"alerta_disco": False, "processando": 0, "na_fila": 0}
            if caminho == "/api/estoque":
                return [{"id": "p1", "etapa": "gravar", "estoque": {"status": "disponivel"}, "topcrm": {"id": self.v.pk}, "carro": {"marca": "CHEVROLET", "modelo": "TRACKER", "ano": "2024", "preco": "91.990"},
                         "takes": {"total": 2, "trabalhando": 0, "analisados": 2}, "fotos": 8, "dias_no_estoque": 30, "thumb": "https://x/t.jpg", "videos": 0}]
            if caminho.startswith("/api/roteiro/"):
                return {"titulo": "Tour guiado: Chevrolet Tracker", "formato": "Reels", "duracao": 30, "gancho": "Procurando um Tracker?", "ganchos_alternativos": ["a"], "takes": 2,
                        "planos": [{"titulo": "Abertura", "filmar": "f", "dica": "d", "fala": "oi", "dur": 5, "coberto": True}], "fechamento": [{"titulo": "CTA", "filmar": "f", "dica": "d", "fala": "chama", "dur": 3}],
                        "checklist": ["c"], "regras": ["r"], "carro": {"versao": "LT", "km": "1", "cambio": "Auto", "cor": "BRANCO", "placa": "AAA"}}
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p1", "takes": [{"id": "t1", "status": "analisado", "dur": 4.2, "thumb": "takes/t1.jpg", "analisado": True}], "stories": [self.story],
                        "bytes": 5 * 1048576, "pode_liberar": False, "fotos": 3}
            return {}
        self.p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_hoje_mostra_reels_e_stories(self):
        r = self.client.get("/estudio/")
        self.assertContains(r, "Oferta rápida: Tracker")
        self.assertContains(r, "Reels do dia")
        self.assertContains(r, "Roteiro para imprimir")
        self.assertIn("studio_login", r.cookies)

    def test_acoes_da_peca_chamam_o_studio(self):
        self.client.post("/pecas/s1/aprovar/")
        self.client.post("/pecas/r1/gravar/")
        self.client.post("/pecas/s1/postado/")
        for c in (("POST", "/api/sugestoes/s1/aprovar"), ("POST", "/api/sugestoes/r1/gravar"), ("POST", "/api/sugestoes/s1/postado")):
            self.assertIn(c, self.chamadas)
        self.assertEqual(self.client.post("/pecas/s1/descartar/").content, b"")

    def test_carros_lista_com_takes(self):
        r = self.client.get("/estudio/carros/")
        self.assertContains(r, "Chevrolet Tracker 2024")
        self.assertContains(r, "2 takes")

    def test_pagina_do_carro_tem_roteiro_e_takes(self):
        r = self.client.get(f"/estudio/carro/{self.v.pk}/")
        self.assertContains(r, "Roteiro de gravação")
        self.assertContains(r, "Procurando um Tracker?")
        parcial = self.client.get(f"/carros/{self.v.pk}/videos/")
        self.assertContains(parcial, "Takes (1)")
        self.assertContains(parcial, "Reels com meus takes")
        self.assertContains(parcial, "5 MB")

    def test_criar_peca_e_reels_a_partir_do_carro(self):
        self.client.post(f"/carros/{self.v.pk}/videos/peca/", {"tipo": "curiosidade"})
        self.client.post(f"/carros/{self.v.pk}/videos/reels/")
        self.assertEqual(self.chamadas.count(("POST", "/api/projetos/p1/peca")), 2)

    def test_roteiro_imprimivel(self):
        r = self.client.get(f"/estudio/roteiro/{self.v.pk}/")
        self.assertContains(r, "Tour guiado: Chevrolet Tracker")
        self.assertContains(r, "Gancho")
        self.assertContains(self.client.get("/estudio/roteiros/imprimir/"), "Tour guiado")

    def test_semana_e_postagens(self):
        self.assertContains(self.client.get("/conteudo/"), "Cronograma da semana")
        self.client.post("/conteudo/planejar/", {"inicio": "2026-11-23", "voltar": "https://mal.com"})
        self.assertIn(("POST", "/api/semana/planejar"), self.chamadas)
        self.assertEqual(self.client.get("/conteudo/postagens/").status_code, 200)

    def test_planejar_nao_redireciona_para_fora(self):
        r = self.client.post("/conteudo/planejar/", {"voltar": "https://mal.com"})
        self.assertEqual(r["Location"], "/conteudo/")

    def test_editor_embute_o_studio(self):
        self.assertContains(self.client.get(f"/estudio/editor/?carro={self.v.pk}"), f"embed=editor&amp;carro={self.v.pk}")

    def test_sem_login_vai_para_entrar(self):
        self.client.logout()
        for url in ("/estudio/", "/conteudo/", "/pecas/s1/"):
            self.assertEqual(self.client.get(url).status_code, 302, url)


@override_settings(STUDIO_TOKEN="seg")
class IdeiasIaTests(TestCase):
    def test_ideias_ia_aparecem_na_pagina(self):
        from unittest import mock
        u = get_user_model().objects.create_user("bia", password="x")
        self.client.force_login(u)
        v = Veiculo.objects.create(rid="5", marca="FIAT", modelo="ARGO", ano_modelo=2020, sincronizado_em=timezone.now())

        def falso(metodo, caminho, **kw):
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p9"}
            return {"ganchos": ["Procurando um Argo?"], "curiosidades": ["Tem câmera de ré."], "ideias_reels": [{"titulo": "Tour", "conceito": "c"}], "ideias_stories": [{"titulo": "Enquete", "conceito": "e"}]}
        with mock.patch("captacao.studio_cliente.chamar", side_effect=falso):
            r = self.client.post(f"/estudio/carro/{v.pk}/ideias/")
        self.assertContains(r, "Procurando um Argo?")
        self.assertContains(r, "Enquete")
