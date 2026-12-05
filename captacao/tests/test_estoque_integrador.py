import io
import json
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from PIL import Image

from captacao import fotos, utils
from captacao.models import Campanha, EventoFunil, Interacao, Lead, ModeloWhatsApp
from captacao.views_studio import veiculo_para_studio
from catalogo import autocerto, conversao, fonte, integrador
from catalogo.models import EstadoEstoque, FotoVeiculo, IdAntigo, Veiculo

from .helpers import Base, novo_veiculo


def jpeg(largura=800, cor=(200, 20, 20)):
    saida = io.BytesIO()
    Image.new("RGB", (largura, largura * 3 // 4), cor).save(saida, "JPEG")
    return saida.getvalue()


def carro(i, **kw):
    base = {"id": i, "placa": f"ABC-{i % 10}D{i % 100:02d}", "marca": "FIAT", "modelo": "ARGO", "versao": "1.0 DRIVE",
            "ano_fabricacao": 2021, "ano_modelo": 2022, "zero_km": False, "km": 30000, "cor": "PRATA", "combustivel": "Flex",
            "cambio": "Manual", "carroceria": "Hatch", "direcao": "Elétrica", "portas": 4, "preco_site": Decimal("61900"),
            "preco_classificados": Decimal("59900"), "valor_fipe": Decimal("63000"), "situacao_codigo": "disponivel",
            "situacao": "Em loja", "loja": "Olinda", "data_entrada": date(2026, 11, 1), "data_venda": None,
            "opcionais": ["Alarme"], "caracteristicas": ["Único dono"], "observacao": "", "video": "", "foto_id": 100 + i,
            "anuncios": {"olx": "https://olx.exemplo/1", "site": "javascript:alert(1)"}, "atualizado_em": timezone.now()}
    base.update(kw)
    return base


class Leitor:
    def __init__(self, carros, enviado=None):
        self.lista, self.enviado, self.pedidos = carros, enviado or timezone.now(), []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def carros(self):
        return [dict(c) for c in self.lista]

    def envio(self):
        return {"atualizado_em": self.enviado, "total_disponiveis": len(self.lista)}

    def fotos(self, ids):
        self.pedidos.append(sorted(ids))
        return {c["id"]: {"carro_id": c["id"], "foto_id": c["foto_id"], "foto": jpeg(1200), "miniatura": jpeg(200, (0, 200, 0))}
                for c in self.lista if c["id"] in ids}


@override_settings(ESTOQUE_FONTE="integrador", FOTOS_CACHE=tempfile.mkdtemp(prefix="fotos_int_"),
                   SITE_URL="https://crm.exemplo", ESTOQUE_PG={"host": "h", "porta": 1, "banco": "b", "usuario": "u", "senha": "s"})
class IntegradorTests(Base):
    def entrar(self):
        self.client.force_login(get_user_model().objects.create_user("g", password="x", is_staff=True))

    def test_copia_com_o_mesmo_id_e_so_mostra_os_em_loja(self):
        r = integrador.sincronizar(Leitor([carro(7), carro(8, modelo="MOBI", situacao_codigo="preparacao", placa="XYZ-1A11"),
                                           carro(9, modelo="TORO", situacao_codigo="reservado"),
                                           carro(10, modelo="PULSE", situacao_codigo="vendido", data_venda=date(2026, 12, 1))]))
        self.assertEqual((r["novos"], r["total"], r["em_loja"]), (4, 4, 1))
        v = Veiculo.objects.get(pk=7)
        self.assertEqual((v.rid, v.placa, v.valor_venda, v.local, v.total_fotos), ("7", "ABC7D07", Decimal("59900"), "Olinda", 1))
        self.assertEqual(list(v.extra["anuncios"]), ["olx"])                       # link que não é http fica fora
        self.entrar()
        html = self.client.get("/carros/").content.decode()
        self.assertIn("Argo", html)
        for fora in ("Mobi", "Toro", "Pulse"):
            self.assertNotIn(fora, html)
        self.assertIn("Argo", self.client.get("/carros/?q=abc-7d07&v=lista").content.decode())
        ficha = self.client.get("/carros/7/").content.decode()
        for trecho in ("https://olx.exemplo/1", "Hatch", "Único dono", "Alarme", "R$ 63.000", "Em loja"):
            self.assertIn(trecho, ficha)
        self.assertNotIn("javascript:alert", ficha)
        self.assertNotIn("Galeria", ficha)

    def test_so_a_capa_e_so_baixa_quando_muda(self):
        leitor = Leitor([carro(7), carro(10, situacao_codigo="vendido")])
        integrador.sincronizar(leitor)
        integrador.sincronizar(leitor)
        self.assertEqual(leitor.pedidos, [[7], []])                                 # vendido não baixa; capa igual também não
        foto = FotoVeiculo.objects.get(veiculo_rid="7")
        self.assertEqual((foto.pk, foto.url), ("c7-107", "https://crm.exemplo/foto/c7-107/1200.webp"))
        self.assertEqual(self.client.get("/foto/c7-107/800.webp").status_code, 200)
        self.assertGreater(Image.open(fotos.arquivo_webp(foto, 160)).convert("RGB").getpixel((5, 5))[1], 150)  # veio da miniatura
        leitor.lista[0]["foto_id"] = 555
        integrador.sincronizar(leitor)
        self.assertEqual([f.pk for f in FotoVeiculo.objects.filter(veiculo_rid="7")], ["c7-555"])
        leitor.lista[0]["foto_id"] = None
        integrador.sincronizar(leitor)
        self.assertFalse(FotoVeiculo.objects.filter(veiculo_rid="7").exists())
        self.assertEqual(Veiculo.objects.get(pk=7).total_fotos, 0)

    def test_apagado_na_origem_sai_da_tela_e_reserva_nao_e_venda(self):
        integrador.sincronizar(Leitor([carro(7), carro(8)]))
        lead = Lead.objects.create(nome="A", telefone="5581999998888", veiculo_id=8)
        r = integrador.sincronizar(Leitor([carro(7, situacao_codigo="reservado", preco_classificados=Decimal("57000"))]))
        self.assertEqual((r["atualizados"], r["retirados"]), (1, 1))
        lead.refresh_from_db()
        self.assertEqual((lead.veiculo_id, Veiculo.objects.get(pk=8).status), (8, "retirado"))
        self.assertEqual(veiculo_para_studio(Veiculo.objects.get(pk=7), [])["status"], "preparacao")
        self.assertEqual(veiculo_para_studio(Veiculo.objects.get(pk=8), [])["status"], "vendido")

    def test_resposta_vazia_ou_pela_metade_nao_mexe(self):
        integrador.sincronizar(Leitor([carro(i) for i in range(1, 13)]))
        for lista in ([], [carro(1)]):
            with self.assertRaises(integrador.ErroEstoque):
                integrador.sincronizar(Leitor(lista))
        self.assertEqual(Veiculo.objects.filter(status="disponivel").count(), 12)

    def test_depois_da_virada_o_autocerto_nao_grava_mais(self):
        integrador.sincronizar(Leitor([carro(7)]))
        with override_settings(ESTOQUE_FONTE="autocerto"), self.assertRaisesMessage(integrador.ErroEstoque, "banco da loja"):
            autocerto.sincronizar(b"<estoque><veiculo><idveiculo>1</idveiculo></veiculo></estoque>")
        self.assertEqual((Veiculo.objects.count(), Veiculo.objects.get(pk=7).status), (1, "disponivel"))

    def test_nao_copia_antes_de_converter_os_ids(self):
        novo_veiculo()
        with self.assertRaisesMessage(integrador.ErroEstoque, "converter_ids_estoque"):
            integrador.sincronizar(Leitor([carro(7)]))

    def test_loja_sem_novidade_nao_gera_aviso(self):
        integrador.sincronizar(Leitor([carro(7)], enviado=timezone.now() - timedelta(days=3)))
        self.entrar()
        self.assertNotIn("desatualizado", self.client.get("/carros/").content.decode())

    def test_sem_senha_nao_esta_configurado(self):
        with override_settings(ESTOQUE_PG={"host": "h", "porta": 1, "banco": "b", "usuario": "u", "senha": ""}):
            self.assertFalse(fonte.configurada())
            with self.assertRaises(integrador.ErroEstoque):
                integrador.sincronizar()


@override_settings(ESTOQUE_FONTE="integrador", FOTOS_CACHE=tempfile.mkdtemp(prefix="fotos_conv_"))
class ConversaoTests(Base):
    def setUp(self):
        super().setUp()
        # os ids novos trocam de lugar com os antigos de propósito (5 vira 7 e 7 vira 5)
        self.a = novo_veiculo(id=5, placa="AAA1A11", marca="TOYOTA", modelo="YARIS", ano_modelo=2019)
        self.b = novo_veiculo(id=7, placa="BBB2B22", marca="FIAT", modelo="ARGO", ano_modelo=2022)
        self.velho = novo_veiculo(id=9, placa="AAA1A11", status="retirado", modelo="YARIS VELHO")   # recadastro do mesmo carro
        self.sem = novo_veiculo(id=11, placa="ZZZ9Z99", status="retirado", marca="VW", modelo="GOL", ano_modelo=2015)
        self.origem = [carro(7, placa="AAA-1A11", marca="TOYOTA", modelo="YARIS", ano_modelo=2019), carro(5, placa="BBB-2B22")]

    def test_leva_leads_funil_campanhas_studio_e_links(self):
        la = Lead.objects.create(nome="A", telefone="5581900000001", veiculo_id=5, veiculo_vendido_id=7)
        lv = Lead.objects.create(nome="V", telefone="5581900000002", veiculo_id=9)
        ls = Lead.objects.create(nome="S", telefone="5581900000003", veiculo_id=11)
        orfao = Lead.objects.create(nome="O", telefone="5581900000004", veiculo_id=5000, carro_texto="Sumido")
        inter = Interacao.objects.create(lead=la, veiculo_id=7)
        ev = EventoFunil.objects.create(veiculo_id=5, etapa="view")
        perdido = EventoFunil.objects.create(veiculo_id=7777, etapa="view")
        modelo = ModeloWhatsApp.objects.create(nome="m", corpo="oi")
        camp = Campanha.objects.create(nome="c", tipo="item", modelo=modelo, config={"veiculo_id": "5"})

        linhas = conversao.planejar(self.origem)
        self.assertEqual([(x["antigo"], x["referencias"], x["linha"]) for x in linhas],
                         [(5, 7, 7), (7, 5, 5), (9, 7, 1000009), (11, 1000011, 1000011)])
        self.assertEqual(Veiculo.objects.get(pk=5).placa, "AAA1A11")                 # planejar não grava
        mapa = conversao.aplicar(linhas)

        for obj in (la, lv, ls, orfao, inter, ev, perdido, camp):
            obj.refresh_from_db()
        self.assertEqual((la.veiculo_id, la.veiculo_vendido_id, lv.veiculo_id, ls.veiculo_id), (7, 5, 7, 1000011))
        self.assertEqual((orfao.veiculo_id, orfao.carro_texto), (None, "Sumido"))
        self.assertEqual((inter.veiculo_id, ev.veiculo_id, perdido.veiculo_id, camp.config["veiculo_id"]), (5, 7, 1007777, "7"))
        self.assertEqual((Veiculo.objects.get(pk=7).placa, Veiculo.objects.get(pk=5).placa), ("AAA1A11", "BBB2B22"))
        self.assertEqual(Veiculo.objects.get(pk=1000011).status, "retirado")
        self.assertEqual(FotoVeiculo.objects.filter(veiculo_rid="7").count(), 1)
        with self.assertRaises(integrador.ErroEstoque):                              # segunda vez não faz nada
            conversao.aplicar(conversao.planejar(self.origem))

        integrador.sincronizar(Leitor(self.origem))
        self.assertEqual(Veiculo.objects.filter(status="disponivel").count(), 2)
        self.assertEqual(FotoVeiculo.objects.get(veiculo_rid="7").pk, "c7-107")

        # link antigo do Yaris (/v/5-...) leva ao id novo; o do Argo que ocupa o 5 continua abrindo
        cache.clear()
        r = self.client.get(f"/v/5-{utils.slug_veiculo(self.a)}/?utm_source=x", HTTP_USER_AGENT="Mozilla/5.0")
        self.assertEqual((r.status_code, r["Location"]), (301, f"/v/7-{utils.slug_veiculo(self.a)}/?utm_source=x"))
        self.assertEqual(self.client.get(r["Location"], HTTP_USER_AGENT="Mozilla/5.0").status_code, 200)
        self.assertEqual(self.client.get(f"/v/5-{utils.slug_veiculo(self.b)}/", HTTP_USER_AGENT="Mozilla/5.0").status_code, 200)

        dados = Path(tempfile.mkdtemp(prefix="studio_conv_"))
        (dados / "projetos" / "p1").mkdir(parents=True)
        (dados / "projetos" / "p1" / "projeto.json").write_text(json.dumps({"topcrm": {"id": 5, "placa": "AAA1A11"}}), encoding="utf-8")
        (dados / "sugestoes.json").write_text(json.dumps([{"crm_id": 7}, {"crm_id": None}]), encoding="utf-8")
        self.assertEqual(conversao.converter_studio(dados, mapa), 2)
        self.assertEqual(json.loads((dados / "projetos" / "p1" / "projeto.json").read_text(encoding="utf-8"))["topcrm"]["id"], 7)
        self.assertEqual(json.loads((dados / "sugestoes.json").read_text(encoding="utf-8")), [{"crm_id": 5}, {"crm_id": None}])

    def test_comando_so_mostra_sem_aplicar(self):
        from django.core.management import call_command
        saida = io.StringIO()
        with mock.patch("catalogo.integrador.LeitorPG", return_value=Leitor(self.origem)):
            call_command("converter_ids_estoque", stdout=saida)
        self.assertIn("1 sem par", saida.getvalue())
        self.assertIn("Nada foi alterado", saida.getvalue())
        self.assertFalse(IdAntigo.objects.exists())
