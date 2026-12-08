from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import classificacao, followup, ia_atendimento as ia, mensagens_carro, utils
from captacao.models import ConfigIA, FollowUp, Lead, SugestaoIA, WhatsAppMensagem

from .falso_wa import API, ROTA, conectar_wa, resposta_ok
from .helpers import novo_veiculo
from .test_ia import Falso, fala, lead_com_mensagem


class NomeETextoTests(TestCase):
    def test_nome_so_com_letras(self):
        self.assertEqual(utils.so_nome("🥷🏻"), "")
        self.assertEqual(utils.so_nome("5581999990000"), "")
        self.assertEqual(utils.so_nome("Cliente do portal OLX"), "")
        self.assertEqual(utils.so_nome("maria souza"), "Maria")

    def test_frase_continua_certa_sem_nome(self):
        self.assertEqual(utils.preencher_nome("Olá, {nome}! Tudo bem?", ""), "Olá! Tudo bem?")
        self.assertEqual(utils.preencher_nome("Olá, {nome}, tudo bem?", ""), "Olá, tudo bem?")
        self.assertEqual(utils.preencher_nome("{nome}, passando rapidinho", ""), "Passando rapidinho")
        self.assertEqual(utils.preencher_nome("Olá, {nome}!", "Ana"), "Olá, Ana!")

    def test_followup_tem_quebra_de_linha_e_nao_chama_emoji_de_nome(self):
        l = Lead.objects.create(nome="🥷🏻", telefone="5581985271251", carro_texto="Fiat Argo 2025 · R$ 71.990")
        fu = followup.iniciar(l, timezone.now())
        txt = followup.montar_mensagem(fu)
        self.assertIn("\n", txt)
        self.assertNotIn("🥷", txt)
        self.assertNotIn("{", txt)
        self.assertIn("Fiat Argo 2025", txt)


class MensagemCarroTests(TestCase):
    def test_legenda_sem_link_cor_nem_km(self):
        v = novo_veiculo(marca="Fiat", modelo="Argo", versao="1.0 Drive", ano_modelo=2025, cor="Preto", km=12345,
                         cambio="manual", combustivel="flex", opcionais=["Central multimídia", "Câmera de ré", "Vidros elétricos"])
        l = Lead.objects.create(nome="Maria Souza", telefone="5581999990000")
        t = mensagens_carro.legenda(v, l)
        self.assertIn("*Fiat Argo 1.0 Drive 2025*", t)
        self.assertIn("R$", t)
        self.assertNotIn("http", t)
        self.assertNotIn("Preto", t)
        self.assertNotIn("12.345", t)
        self.assertIn("Câmera de ré", t)
        self.assertNotIn("Vidros", t)
        self.assertIn("Maria, quer ver de perto", t)

    @override_settings(**API)
    def test_envio_so_capa_ou_catalogo_completo(self):
        conectar_wa()
        u = get_user_model().objects.create_superuser("adm", password="x")
        self.client.force_login(u)
        v = novo_veiculo(fotos=4)
        l = Lead.objects.create(nome="Maria", telefone="5581999990000")
        self.assertContains(self.client.get(f"/conversas/{l.pk}/carro/form/?carro={v.pk}"), "Catálogo completo")
        with mock.patch(ROTA, return_value=resposta_ok()) as rota:
            self.client.post(f"/conversas/{l.pk}/carro/", {"carro": v.pk, "legenda": "Texto do carro", "modo": "capa"})
        self.assertEqual(l.mensagens_wa.filter(direcao="out").count(), 1)
        with mock.patch(ROTA, return_value=resposta_ok()):
            self.client.post(f"/conversas/{l.pk}/carro/", {"carro": v.pk, "legenda": "Texto do carro", "modo": "completo"})
        saidas = list(l.mensagens_wa.filter(direcao="out").order_by("id"))
        self.assertEqual(len(saidas), 5)
        self.assertEqual(saidas[1].texto, "Texto do carro")
        l.refresh_from_db()
        self.assertEqual(l.veiculo_id, v.pk)


class EtiquetasDePerfilTests(TestCase):
    def test_perfil_vira_marca_interna_e_troca(self):
        v = novo_veiculo(marca="Fiat", modelo="Argo")
        l = Lead.objects.create(nome="Ana", telefone="5581999990000", veiculo=v,
                                respostas={"pagamento": "financiado", "entrada": "ate_10", "troca": "sim", "prazo": "semana"}, classe="A")
        classificacao.etiquetar_perfil(l)
        nomes = set(l.etiquetas.values_list("nome", flat=True))
        self.assertEqual(nomes, {"Financiado", "Entrada até 10 mil", "Tem troca", "Compra esta semana", "Classe A"})
        self.assertEqual(l.etiquetas_visiveis, [])
        l.respostas = {**l.respostas, "pagamento": "a_vista", "prazo": "pesquisando"}
        l.classe = "C"
        classificacao.etiquetar_perfil(l)
        nomes = set(l.etiquetas.values_list("nome", flat=True))
        self.assertIn("À vista", nomes)
        self.assertNotIn("Financiado", nomes)
        self.assertIn("Classe C", nomes)
        self.assertNotIn("Classe A", nomes)

    def test_origem_tambem_etiqueta_o_perfil(self):
        l = Lead.objects.create(nome="Ana", telefone="5581999990000", origem=Lead.Origem.META_LP, respostas={"pagamento": "financiado"})
        classificacao.etiquetar_origem(l)
        nomes = set(l.etiquetas.values_list("nome", flat=True))
        self.assertTrue({"Anúncio pago", "Landing page", "Financiado"} <= nomes)


@override_settings(GEMINI_API_KEY="k", **API)
class IAPorConversaTests(TestCase):
    def setUp(self):
        conectar_wa()

    def test_loja_desligada_mas_conversa_ligada_em_sugerir(self):
        agora = timezone.now()
        l, m = lead_com_mensagem(quando=agora - timedelta(minutes=1), ia_modo="sugerir")
        outra, _ = lead_com_mensagem(quando=agora - timedelta(minutes=1), telefone="5581988887777")
        self.assertEqual(ia.rodar(agora, Falso(fala("Oi!"))), "sugestao")
        self.assertEqual(SugestaoIA.objects.get().lead_id, l.pk)          # a outra conversa continua sem IA
        self.assertIsNone(ia.rodar(agora, Falso(fala("Oi!"))))

    def test_conversa_automatica_responde_fora_da_janela_e_mesmo_com_humano_recente(self):
        agora = timezone.now()
        l, m = lead_com_mensagem(quando=agora - timedelta(minutes=1), ia_modo="automatico")
        u = get_user_model().objects.create_user("ana")
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", texto="oi", usuario=u, criado_em=agora - timedelta(minutes=30))
        WhatsAppMensagem.objects.filter(pk=m.pk).update(criado_em=agora - timedelta(minutes=1))
        self.assertEqual(ia.rodar(agora, Falso(fala("Oi!"))), "automatica")
        s = SugestaoIA.objects.get()
        with mock.patch(ROTA, return_value=resposta_ok()):
            self.assertEqual(ia.rodar(s.enviar_em + timedelta(seconds=1), Falso()), "enviada")

    def test_escolher_o_modo_na_conversa_e_ver_a_sugestao_sem_recarregar(self):
        u = get_user_model().objects.create_superuser("adm", password="x")
        self.client.force_login(u)
        l, m = lead_com_mensagem()
        self.client.post(f"/conversas/{l.pk}/acao/ia_modo/", {"modo": "sugerir"})
        l.refresh_from_db()
        self.assertEqual(l.ia_modo, "sugerir")
        self.assertContains(self.client.get(f"/conversas/{l.pk}/sugestao/"), "") 
        SugestaoIA.objects.create(lead=l, gatilho=m, texto="Oi, tudo bem?", status="pendente")
        self.assertContains(self.client.get(f"/conversas/{l.pk}/sugestao/"), "Oi, tudo bem?")


@override_settings(GEMINI_API_KEY="k", **API)
class IARetomadaTests(TestCase):
    def setUp(self):
        conectar_wa()

    def test_nao_passa_de_novo_por_avaliacao_se_a_ultima_mensagem_nao_fala_disso(self):
        l, m = lead_com_mensagem("Posso ir amanhã", ia_modo="sugerir")
        r = ia.executar("chamar_atendente", {"motivo": "Avaliação de veículo na troca (Bros 2025)", "resumo": "quer saber a avaliação"}, l)
        self.assertIn("erro", r)
        l.refresh_from_db()
        self.assertIsNone(l.ia_passou_em)

    def test_passa_quando_o_cliente_realmente_pergunta_da_avaliacao(self):
        l, m = lead_com_mensagem("Você pega por quanto a minha moto?", ia_modo="sugerir")
        r = ia.executar("chamar_atendente", {"motivo": "Avaliação da moto", "resumo": "quer valor"}, l)
        self.assertTrue(r.get("ok"))

    def test_resposta_vazia_depois_de_passar_vira_aviso_ao_cliente(self):
        agora = timezone.now()
        l, m = lead_com_mensagem("quanto você paga na moto?", quando=agora - timedelta(minutes=1), ia_modo="sugerir")
        falso = Falso({"text": "", "calls": [{"name": "chamar_atendente", "args": {"motivo": "pediu valor", "resumo": "avaliação da moto"}}]}, fala(""))
        ia.rodar(agora, falso)
        self.assertIn("consultor", SugestaoIA.objects.get().texto)

    def test_conversa_devolvida_avisa_o_modelo_e_regra_da_avaliacao_vai_no_prompt(self):
        u = get_user_model().objects.create_superuser("adm", password="x")
        self.client.force_login(u)
        agora = timezone.now()
        l, m = lead_com_mensagem("Posso ir amanhã", quando=agora - timedelta(minutes=1))
        ia.passar_para_atendente(l, "avaliação", "quer valor da moto")
        self.client.post(f"/conversas/{l.pk}/acao/ia_modo/", {"modo": "sugerir"})
        l.refresh_from_db()
        self.assertIsNone(l.ia_passou_em)
        self.assertIsNotNone(l.ia_retomada_em)
        falso = Falso(fala("Fechado! Que horas fica bom?"))
        ia.rodar(agora, falso)
        sistema = falso.vistos[0][0]
        self.assertIn("devolvida a você", sistema)
        self.assertIn("nunca informa valor", sistema)
