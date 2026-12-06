from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import meta_ads
from captacao.models import AcaoAnuncio, AnuncioMeta, ConfigAnuncios, GastoDiario, Investimento, Lead

ROTA = "captacao.meta_ads.requests.request"
CONTA = dict(META_ADS_TOKEN="segredo-de-teste", META_AD_ACCOUNT_ID="123", META_ADS_COMANDOS=True)


class Resposta:
    def __init__(self, corpo, status=200):
        self.corpo, self.status_code = corpo, status

    def json(self):
        return self.corpo


def anuncio(ad="1", nome="AD - SPIN 24", verba="3000", conjunto="c1"):
    return {"id": ad, "name": nome, "status": "ACTIVE", "effective_status": "ACTIVE",
            "adset": {"id": conjunto, "name": "Recife", "status": "ACTIVE", "daily_budget": verba},
            "campaign": {"id": "k1", "name": "CP - LEADS", "status": "ACTIVE"}}


def meta_falsa(anuncios, gasto="90.00"):
    hoje = timezone.localdate().isoformat()

    def responder(metodo, url, params=None, data=None, **kw):
        assert kw["headers"]["Authorization"] == "Bearer segredo-de-teste" and "access_token" not in (params or {})
        if metodo == "POST":
            return Resposta({"success": True})
        if url.endswith("/ads"):
            return Resposta({"data": anuncios})
        return Resposta({"data": [{"ad_id": a["id"], "ad_name": a["name"], "date_start": hoje, "spend": gasto,
                                   "impressions": "3000", "inline_link_clicks": "15",
                                   "actions": [{"action_type": "lead", "value": "2"}]} for a in anuncios]})
    return responder


@override_settings(**CONTA)
class AnunciosTests(TestCase):
    def sincronizar(self, anuncios=None, **kw):
        with mock.patch(ROTA, side_effect=meta_falsa(anuncios or [anuncio()], **kw)):
            return meta_ads.sincronizar()

    def lead(self, tel="5581999990000", **kw):
        return Lead.objects.create(nome="Ana", telefone=tel, **kw)

    def test_le_a_conta_e_cruza_com_os_leads(self):
        self.assertEqual(self.sincronizar(), (1, 1))
        self.lead(utm_content="AD - SPIN 24", utm_campaign="CP - LEADS", etapa="vendido", valor_venda=Decimal("50000"))
        self.lead("5581999990001", utm_term="1")
        self.lead("5581999990002")                                   # veio da página sem UTM
        hoje = timezone.localdate()
        linhas, total, sem = meta_ads.resultados(hoje - timedelta(days=6), hoje)
        l = linhas[0]
        self.assertEqual((l["leads"], l["vendas"], l["custo_lead"], l["ctr"]), (2, 1, Decimal("45.00"), 0.5))
        self.assertEqual((total["leads"], sem["leads"]), (3, 1))
        self.assertEqual(AnuncioMeta.objects.get().conjunto_verba, Decimal("30"))
        self.assertEqual(Investimento.objects.get(mes=hoje.replace(day=1)).valor, Decimal("90"))
        p = meta_ads.projecao()
        self.assertEqual((p["leads"], p["poucos_dados"]), (50, True))

    def test_ler_de_novo_nao_duplica_o_gasto(self):
        self.sincronizar()
        self.sincronizar()
        self.assertEqual(GastoDiario.objects.count(), 1)

    def test_alertas_de_gasto_sem_lead_e_pouco_clique(self):
        self.sincronizar()
        hoje = timezone.localdate()
        textos = " ".join(t for _, t in meta_ads.alertas(meta_ads.resultados(hoje, hoje)[0]))
        self.assertIn("sem nenhum lead", textos)
        self.assertIn("pouca gente clica", textos)

    def test_erro_da_meta_fica_registrado(self):
        with mock.patch(ROTA, return_value=Resposta({"error": {"message": "Token vencido"}}, 400)):
            self.assertFalse(meta_ads.sincronizar_se_vencido())
            self.assertFalse(meta_ads.sincronizar_se_vencido())      # espera o intervalo antes de tentar de novo
        self.assertEqual(ConfigAnuncios.obter().erro, "Token vencido")

    def test_verba_nunca_passa_do_teto_do_mes(self):
        self.sincronizar()
        self.assertEqual(meta_ads.teto_diario(), Decimal("49.34"))
        with mock.patch(ROTA) as req:
            with self.assertRaises(meta_ads.ErroAnuncios):
                meta_ads.mudar_verba("conjunto", "c1", Decimal("60"))
            req.assert_not_called()
        with mock.patch(ROTA, return_value=Resposta({"success": True})) as req:
            meta_ads.mudar_verba("conjunto", "c1", Decimal("45"))
            self.assertEqual(req.call_args.kwargs["data"], {"daily_budget": 4500})
        self.assertEqual(AcaoAnuncio.objects.count(), 1)

    def test_ligar_conjunto_que_estoura_o_teto_e_recusado(self):
        self.sincronizar([anuncio(verba="4000"), anuncio("2", "AD - MOBI 24", "4000", "c2")])
        AnuncioMeta.objects.filter(conjunto_id="c2").update(conjunto_status="PAUSED")
        with mock.patch(ROTA) as req, self.assertRaises(meta_ads.ErroAnuncios):
            meta_ads.mudar_status("conjunto", "c2", True)
        req.assert_not_called()

    def test_id_que_nao_e_da_conta_nao_vai_para_a_meta(self):
        with mock.patch(ROTA) as req, self.assertRaises(meta_ads.ErroAnuncios):
            meta_ads.mudar_status("anuncio", "999/outro", False)
        req.assert_not_called()

    def test_tela_e_comandos_so_para_gestor(self):
        self.sincronizar()
        U = get_user_model()
        self.client.force_login(U.objects.create_user("vendedor", password="x12345678"))
        self.assertEqual(self.client.get("/anuncios/").status_code, 403)
        self.assertEqual(self.client.post("/anuncios/acao/", {"acao": "pausar"}).status_code, 403)
        self.client.force_login(U.objects.create_superuser("chefe", password="x12345678"))
        self.assertContains(self.client.get("/anuncios/"), "AD - SPIN 24")
        with mock.patch(ROTA, return_value=Resposta({"success": True})):
            self.client.post("/anuncios/acao/", {"acao": "pausar", "nivel": "anuncio", "alvo": "1"})
        self.assertEqual(AnuncioMeta.objects.get().status, "PAUSED")
        self.client.post("/anuncios/acao/", {"acao": "teto", "valor": "2000"})
        self.assertEqual(ConfigAnuncios.obter().verba_mensal, 2000)

    @override_settings(META_ADS_TOKEN="")
    def test_sem_conta_a_tela_explica_o_que_falta(self):
        self.client.force_login(get_user_model().objects.create_superuser("chefe", password="x12345678"))
        self.assertContains(self.client.get("/anuncios/"), "Falta conectar a conta de anúncios")
        self.assertFalse(meta_ads.sincronizar_se_vencido())


class RecomendacoesTests(TestCase):
    def linha(self, nome, gasto, leads=0, visitas=0, conversas=0, ctr=2.0, imp=5000):
        a = AnuncioMeta(ad_id=nome, nome=nome, situacao="ACTIVE")
        l = meta_ads._zerado()
        l.update(anuncio=a, gasto=Decimal(gasto), leads=leads, visitas=visitas, conversas=conversas, impressoes=imp,
                 cliques=int(imp * ctr / 100), veiculos=set())
        return meta_ads._custos(l)

    def tipos(self, linhas):
        return {a.nome: t for t, a, _ in meta_ads.recomendacoes(linhas)}

    def test_regras(self):
        r = self.tipos([self.linha("novo", "10", conversas=1), self.linha("morto", "50"),
                        self.linha("caro", "200", leads=10, visitas=1, conversas=10), self.linha("bom", "100", leads=10, visitas=5, conversas=10),
                        self.linha("ok1", "100", leads=5, visitas=2, conversas=5), self.linha("ok2", "100", leads=5, visitas=2, conversas=5),
                        self.linha("curioso", "80", leads=5, visitas=0, conversas=5)])
        self.assertEqual(r["novo"], "aguardar")
        self.assertEqual(r["morto"], "pausar")
        self.assertEqual(r["caro"], "pausar")
        self.assertEqual(r["bom"], "escalar")
        self.assertEqual(r["curioso"], "criativo")
        self.assertNotIn("ok1", r)

    def test_pausado_nao_recebe_sugestao(self):
        l = self.linha("x", "100")
        l["anuncio"].situacao = "PAUSED"
        self.assertEqual(meta_ads.recomendacoes([l]), [])

    @override_settings(**{**CONTA, "META_ADS_COMANDOS": False})
    def test_por_padrao_o_crm_nao_comanda_a_meta(self):
        with mock.patch(ROTA) as req, self.assertRaises(meta_ads.ErroAnuncios):
            meta_ads.mudar_status("anuncio", "1", False)
        req.assert_not_called()


class PlanoDeCarrosTests(TestCase):
    def setUp(self):
        from .helpers import novo_veiculo
        self.novo = novo_veiculo
        self.agora = timezone.now()

    def test_prioriza_procura_e_deixa_de_fora_carro_com_poucas_fotos(self):
        from captacao import plano_anuncios
        procurado = self.novo(modelo="Argo", fotos=8, cadastrado_em=self.agora - timedelta(days=20))
        parado = self.novo(modelo="Mobi", fotos=6, cadastrado_em=self.agora - timedelta(days=60))
        self.novo(modelo="Uno", fotos=2)
        for i in range(3):
            Lead.objects.create(nome="A", telefone=f"558199990{i:03d}", veiculo=procurado)
        r = plano_anuncios.plano(self.agora)
        nomes = [x["carro"].modelo for x in r["anunciar"]]
        self.assertEqual(nomes[0], "Argo")
        self.assertIn("Mobi", nomes)
        self.assertNotIn("Uno", nomes)
        self.assertTrue(any("3 cliente" in m for m in r["anunciar"][0]["motivos"]))
        self.assertLessEqual(sum(x["verba_dia"] for x in r["anunciar"]), r["verba_dia"])

    def test_carro_com_anuncio_no_ar_vai_para_a_lista_de_ja_anunciados(self):
        from captacao import plano_anuncios
        v = self.novo(modelo="Spin", ano_modelo=2024, fotos=6)
        AnuncioMeta.objects.create(ad_id="1", nome="AD - SPIN 24", situacao="ACTIVE")
        r = plano_anuncios.plano(self.agora)
        self.assertEqual([x["carro"].pk for x in r["no_ar"]], [v.pk])
        self.assertEqual(r["anunciar"], [])

    def test_tela_mostra_o_plano(self):
        self.novo(modelo="Argo", fotos=6)
        self.client.force_login(get_user_model().objects.create_superuser("chefe", password="x12345678"))
        self.assertContains(self.client.get("/anuncios/"), "Carros para anunciar esta semana")
