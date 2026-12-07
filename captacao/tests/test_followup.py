import json
from datetime import datetime, timedelta, timezone as tz
from email.message import EmailMessage
from email.utils import format_datetime
from unittest import mock

import requests
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import campanhas, classificacao, envios, followup, portais, services, whatsapp
from captacao.models import Etiqueta, FollowUp, FollowUpConfig, FollowUpPasso, Historico, Lead, ModeloWhatsApp, WhatsAppConexao, WhatsAppMensagem

from .falso_wa import API, DESLIGADA, ROTA, conectar_wa, resposta, resposta_ok, status, upsert
from .helpers import novo_veiculo


def novo_lead(**kw):
    dados = dict(nome="Maria Souza", telefone="5581999998888", carro_texto="Fiat Argo 2022 · R$ 59.900", origem=Lead.Origem.PORTAL)
    dados.update(kw)
    return Lead.objects.create(**dados)


# segunda-feira 10h (America/Recife) em UTC: 13h
SEGUNDA_10H = datetime(2026, 11, 23, 13, 0, tzinfo=tz.utc)


class MotorTests(TestCase):
    def test_primeiro_contato_inicia_e_agenda_uma_hora_depois(self):
        l = novo_lead()
        fu = followup.iniciar(l, SEGUNDA_10H)
        self.assertEqual(fu.passo_atual, 1)
        self.assertEqual(fu.proximo_em, SEGUNDA_10H + timedelta(hours=1))

    def janela_comercial(self):
        """A loja usa qualquer horário; a janela continua disponível em Follow-up > Configurar."""
        cfg = followup.FollowUpConfig.obter()
        cfg.hora_inicio, cfg.hora_fim, cfg.enviar_domingo = 8, 20, False
        cfg.save()

    def test_padrao_e_qualquer_horario_e_dia(self):
        l = novo_lead()
        sab_noite = datetime(2026, 11, 29, 2, 30, tzinfo=tz.utc)   # sábado 23:30 em Recife
        fu = followup.iniciar(l, sab_noite)
        self.assertEqual(fu.proximo_em, sab_noite + timedelta(hours=1))   # domingo 00:30, sem empurrar

    def test_fora_do_horario_vai_para_a_manha_seguinte(self):
        self.janela_comercial()
        l = novo_lead()
        noite = datetime(2026, 11, 23, 23, 30, tzinfo=tz.utc)      # 20:30 em Recife
        fu = followup.iniciar(l, noite)
        loc = timezone.localtime(fu.proximo_em)
        self.assertEqual((loc.day, loc.hour), (24, 8))

    def test_domingo_pula_para_segunda(self):
        self.janela_comercial()
        l = novo_lead()
        sab = datetime(2026, 11, 28, 22, 0, tzinfo=tz.utc)         # sábado 19h em Recife
        fu = followup.iniciar(l, sab)
        self.assertEqual(timezone.localtime(fu.proximo_em).weekday(), 0)

    def test_nao_duplica_e_respeita_config_desligada(self):
        l = novo_lead()
        a = followup.iniciar(l, SEGUNDA_10H)
        self.assertIsNone(followup.iniciar(l, SEGUNDA_10H))
        self.assertEqual(l.followups.count(), 1)
        cfg = FollowUpConfig.obter()
        cfg.ativo = False
        cfg.save()
        self.assertIsNone(followup.iniciar(novo_lead(telefone="5581999990000"), SEGUNDA_10H))
        self.assertTrue(a)

    def test_sequencia_ate_esgotar(self):
        l = novo_lead()
        fu = followup.iniciar(l, SEGUNDA_10H)
        agora = SEGUNDA_10H
        for n in range(1, 5):
            agora = fu.proximo_em
            self.assertIsNotNone(followup.registrar_tentativa(fu, agora=agora))
            fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.Status.ESGOTADO)
        self.assertEqual(fu.tentativas.count(), 4)
        self.assertIsNone(fu.proximo_em)

    def test_proxima_tentativa_e_no_dia_seguinte_as_10h(self):
        fu = followup.iniciar(novo_lead(), SEGUNDA_10H)
        followup.registrar_tentativa(fu, agora=fu.proximo_em)
        fu.refresh_from_db()
        loc = timezone.localtime(fu.proximo_em)
        self.assertEqual((loc.day, loc.hour), (24, 10))

    def test_cliente_respondeu_para_e_credita_a_variante(self):
        l = novo_lead()
        fu = followup.iniciar(l, SEGUNDA_10H)
        followup.registrar_tentativa(fu, agora=fu.proximo_em)
        self.assertEqual(followup.cliente_respondeu(l), 1)
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.Status.RESPONDEU)
        self.assertTrue(fu.tentativas.get().respondeu)
        self.assertEqual(followup.desempenho()[0]["respostas"], 1)

    def test_avancar_de_etapa_encerra(self):
        l = novo_lead()
        followup.iniciar(l, SEGUNDA_10H)
        services.mudar_etapa(l, Lead.Etapa.QUALIFICADO)
        self.assertEqual(l.followups.get().status, FollowUp.Status.ENCERRADO)

    def test_mensagem_usa_primeiro_nome_e_carro(self):
        fu = followup.iniciar(novo_lead(nome="maria aparecida souza"), SEGUNDA_10H)
        txt = followup.montar_mensagem(fu)
        self.assertIn("Maria", txt)
        self.assertNotIn("Aparecida", txt)
        self.assertIn("Fiat Argo 2022", txt)
        self.assertNotIn("{", txt)

    def test_pausar_e_retomar_e_pular(self):
        fu = followup.iniciar(novo_lead(), SEGUNDA_10H)
        followup.pausar(fu)
        self.assertEqual(fu.status, FollowUp.Status.PAUSADO)
        followup.retomar(fu, agora=SEGUNDA_10H)
        self.assertEqual(fu.status, FollowUp.Status.ATIVO)
        followup.pular(fu, agora=SEGUNDA_10H)
        self.assertEqual(fu.passo_atual, 2)

    def test_fila_ordena_quentes_primeiro(self):
        a = novo_lead(telefone="5581999991111", classe="C")
        b = novo_lead(telefone="5581999992222", classe="A")
        fa, fb = followup.iniciar(a, SEGUNDA_10H), followup.iniciar(b, SEGUNDA_10H)
        agora = SEGUNDA_10H + timedelta(hours=3)
        self.assertEqual([f.lead_id for f in followup.devidos(agora)], [b.pk, a.pk])
        self.assertTrue(fa and fb)


class TelasTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("sdr", password="x", is_staff=True)
        self.client.force_login(self.user)

    def test_telas_abrem(self):
        l = novo_lead()
        followup.iniciar(l, timezone.now() - timedelta(hours=3))
        for url in ("/", "/followup/", "/followup/lista/", "/followup/configurar/", "/portais/", f"/lead/{l.pk}/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertIn("Maria", self.client.get("/followup/lista/").content.decode())

    def test_acoes_do_follow_up(self):
        l = novo_lead()
        fu = followup.iniciar(l, timezone.now() - timedelta(hours=3))
        r = self.client.post(f"/followup/{fu.pk}/enviei/")
        self.assertEqual(r.status_code, 204)
        fu.refresh_from_db()
        self.assertEqual(fu.passo_atual, 2)
        self.assertEqual(self.client.post(f"/followup/{fu.pk}/respondeu/").status_code, 204)
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.Status.RESPONDEU)
        self.assertEqual(self.client.post(f"/followup/{fu.pk}/xyz/").status_code, 404)

    def test_card_do_quadro_mostra_selo(self):
        l = novo_lead(etapa=Lead.Etapa.ATENDIMENTO, portal="olx")
        followup.iniciar(l, timezone.now() - timedelta(hours=3))
        html = self.client.get("/quadro/").content.decode()
        self.assertIn("Follow-up", html)
        self.assertIn("OLX", html)

    def test_configurar_salva_e_exige_gestor(self):
        followup.garantir_passos()
        p1 = FollowUpPasso.objects.get(ordem=1)
        dados = {"ativo": "on", "primeiro_nome": "on", "hora_inicio": "9", "hora_fim": "19", f"p{p1.pk}_ativo": "on",
                 f"p{p1.pk}_horas": "2", f"p{p1.pk}_dias": "0", f"p{p1.pk}_v0": "Oi {nome}", f"p{p1.pk}_v1": "", f"p{p1.pk}_v2": ""}
        for p in FollowUpPasso.objects.exclude(pk=p1.pk):
            dados[f"p{p.pk}_ativo"] = "on"
            dados[f"p{p.pk}_dias"] = "1"
            dados[f"p{p.pk}_v0"] = "Texto"
        r = self.client.post("/followup/configurar/", dados)
        self.assertContains(r, "Configuração salva")
        p1.refresh_from_db()
        self.assertEqual((p1.espera_horas, p1.variantes, FollowUpConfig.obter().hora_inicio, FollowUpConfig.obter().envio_automatico), (2, ["Oi {nome}"], 0, True))
        comum = get_user_model().objects.create_user("vend", password="x")
        self.client.force_login(comum)
        self.assertEqual(self.client.get("/followup/configurar/").status_code, 403)


@override_settings(**API)
class WhatsAppTests(TestCase):
    """Webhook da Evolution."""

    def post(self, payload, token="segredo-teste"):
        return self.client.post("/whatsapp/webhook/", json.dumps(payload), content_type="application/json", HTTP_X_WEBHOOK_TOKEN=token)

    def test_sem_o_token_certo_recusa(self):
        self.assertEqual(self.post(upsert(), "errado").status_code, 403)
        with override_settings(EVOLUTION_WEBHOOK_TOKEN=""):
            self.assertEqual(self.post(upsert(), "").status_code, 403)
        self.assertEqual(self.client.get("/whatsapp/webhook/").status_code, 405)
        self.assertEqual(WhatsAppMensagem.objects.count(), 0)

    def test_mensagem_do_cliente_para_o_follow_up(self):
        l = novo_lead(telefone="5581999998888")
        fu = followup.iniciar(l, SEGUNDA_10H)
        self.assertEqual(self.post(upsert()).status_code, 200)     # 558199998888 = mesmo número sem o 9
        fu.refresh_from_db()
        self.assertEqual(fu.status, FollowUp.Status.RESPONDEU)
        m = WhatsAppMensagem.objects.get()
        self.assertEqual((m.lead_id, m.direcao, m.lida), (l.pk, "in", False))
        self.assertTrue(Historico.objects.filter(lead=l, texto__icontains="respondeu").exists())

    def test_reenvio_do_webhook_nao_duplica(self):
        novo_lead()
        self.post(upsert())
        self.post(upsert())
        self.assertEqual(WhatsAppMensagem.objects.count(), 1)

    def test_numero_desconhecido_vira_lead(self):
        self.assertEqual(self.post(upsert("5581977776666", wamid="w9")).status_code, 200)
        l = Lead.objects.get()
        self.assertEqual((l.origem, l.nome, l.telefone), (Lead.Origem.WHATSAPP, "Cliente Teste", "5581977776666"))

    def test_grupo_status_e_outra_instancia_ficam_de_fora(self):
        self.post(upsert(jid="12036302@g.us"))
        self.post(upsert(jid="status@broadcast", wamid="m2"))
        self.post(dict(upsert(wamid="m3"), instance="outra"))
        self.assertEqual((Lead.objects.count(), WhatsAppMensagem.objects.count()), (0, 0))

    def test_endereco_anonimo_usa_o_telefone_alternativo(self):
        l = novo_lead(telefone="5581999998888")
        self.post(upsert(jid="9988776655@lid", remoteJidAlt="558199998888@s.whatsapp.net"))
        self.assertEqual(WhatsAppMensagem.objects.get().lead, l)

    def test_enviada_pelo_celular_so_entra_em_conversa_de_cliente(self):
        self.post(upsert("5581955554444", de_mim=True, wamid="c0"))      # fornecedor, família: fora do CRM
        self.assertEqual((Lead.objects.count(), WhatsAppMensagem.objects.count()), (0, 0))
        l = novo_lead(telefone="5581999998888")
        self.post(upsert(de_mim=True, wamid="c1", texto="Bom dia, aqui é da loja"))
        m = WhatsAppMensagem.objects.get()
        self.assertEqual((m.direcao, m.origem, m.lead), ("out", "celular", l))
        l.refresh_from_db()
        self.assertEqual(l.etapa, Lead.Etapa.ATENDIMENTO)

    def test_status_de_entrega_so_avanca(self):
        l = novo_lead()
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", wamid="w.out", status="sent")
        self.post(status("w.out", "READ"))
        self.post(status("w.out", "DELIVERY_ACK"))                     # chegou atrasado: não volta
        self.assertEqual(WhatsAppMensagem.objects.get().status, "read")

    def test_resposta_citada_reacao_e_apagada(self):
        l = novo_lead(telefone="5581999998888")
        nossa = WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", wamid="n1", status="sent", texto="Proposta")
        self.post(upsert(wamid="r1", conteudo={"extendedTextMessage": {"text": "Gostei", "contextInfo": {"stanzaId": "n1"}}}))
        self.post(upsert(wamid="r2", conteudo={"reactionMessage": {"key": {"id": "n1"}, "text": "👍"}}))
        self.assertEqual(WhatsAppMensagem.objects.get(wamid="r1").resposta_a, nossa)
        self.post({"event": "messages.delete", "instance": "topcar", "data": {"id": "r1"}})
        nossa.refresh_from_db()
        self.assertEqual(nossa.reacao_cliente, "👍")
        self.assertTrue(WhatsAppMensagem.objects.get(wamid="r1").apagada)
        self.assertEqual(WhatsAppMensagem.objects.count(), 2)

    def test_queda_da_conexao_e_gravada_e_qr_so_aceita_imagem(self):
        conectar_wa()
        self.post({"event": "connection.update", "instance": "topcar", "data": {"state": "close"}})
        self.assertFalse(whatsapp.conectado())
        self.post({"event": "qrcode.updated", "instance": "topcar", "data": {"qrcode": {"base64": "javascript:alert(1)"}}})
        self.assertEqual(WhatsAppConexao.obter().qr, "")

    def test_arquivo_perigoso_do_cliente_e_baixado_e_nao_aberto(self):
        u = get_user_model().objects.create_user("g", password="x", is_staff=True)
        self.client.force_login(u)
        l = novo_lead()
        m = WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="in", tipo="document", texto="a.html",
                                            wamid="h1", midia_id="h1", midia_tipo="text/html")
        with mock.patch(ROTA, return_value=resposta({"base64": "PHNjcmlwdD4="})):
            r = self.client.get(f"/whatsapp/midia/{m.pk}/")
        self.assertEqual(r["Content-Type"], "application/octet-stream")
        self.assertIn("attachment", r["Content-Disposition"])

    def test_desligado_por_padrao(self):
        with override_settings(**DESLIGADA):
            self.assertFalse(whatsapp.configurado())
            with self.assertRaises(whatsapp.WhatsAppErro):
                whatsapp.enviar_texto(novo_lead(), "x")

    def test_veiculo_helper_importado(self):
        self.assertTrue(novo_veiculo())


@override_settings(**API)
class FilaDeEnviosTests(TestCase):
    """Follow-up automático e o ritmo dos envios."""

    def setUp(self):
        conectar_wa()
        cfg = FollowUpConfig.obter()
        cfg.envio_automatico, cfg.auto_desde = True, timezone.now() - timedelta(days=1)
        cfg.save()

    def vencido(self, telefone="5581999998888", **kw):
        fu = followup.iniciar(novo_lead(telefone=telefone, **kw), manual=True)
        FollowUp.objects.filter(pk=fu.pk).update(proximo_em=timezone.now() - timedelta(minutes=5))
        fu.refresh_from_db()
        return fu

    def liberar(self):
        WhatsAppConexao.objects.update(proximo_envio_em=None)

    @mock.patch(ROTA)
    def test_envia_um_por_vez_com_intervalo(self, req):
        req.return_value = resposta_ok()
        a, b = self.vencido(), self.vencido("5581988887777")
        self.assertEqual(envios.rodar(), "followup")
        self.assertIsNone(envios.rodar())                       # ainda não é a vez
        self.assertEqual(req.call_count, 1)
        espera = (WhatsAppConexao.obter().proximo_envio_em - timezone.now()).total_seconds()
        self.assertTrue(50 < espera <= 180, espera)
        self.liberar()
        self.assertEqual(envios.rodar(), "followup")
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.passo_atual, b.passo_atual), (2, 2))
        m = WhatsAppMensagem.objects.first()
        self.assertEqual((m.automatica, m.origem, m.usuario), (True, "followup", None))

    @mock.patch(ROTA)
    def test_so_com_a_opcao_ligada_e_conectado(self, req):
        self.vencido()
        conectar_wa("close")
        self.assertIsNone(envios.rodar())
        conectar_wa()
        FollowUpConfig.objects.update(envio_automatico=False)
        self.assertIsNone(envios.rodar())
        self.assertIsNone(WhatsAppConexao.obter().proximo_envio_em)     # nada saiu: a vez não foi gasta
        req.assert_not_called()

    @mock.patch(ROTA)
    def test_o_que_venceu_antes_de_ligar_continua_tarefa(self, req):
        self.vencido()
        FollowUpConfig.objects.update(auto_desde=timezone.now())
        self.assertIsNone(envios.rodar())
        req.assert_not_called()

    @mock.patch(ROTA)
    def test_espera_se_alguem_da_loja_falou(self, req):
        fu = self.vencido()
        WhatsAppMensagem.objects.create(lead=fu.lead, telefone=fu.lead.telefone, direcao="out", status="sent", origem="celular")
        self.assertIsNone(envios.rodar())
        req.assert_not_called()
        fu.refresh_from_db()
        self.assertGreater(fu.proximo_em, timezone.now() + timedelta(hours=23))

    @mock.patch(ROTA)
    def test_teto_diario(self, req):
        req.return_value = resposta_ok()
        FollowUpConfig.objects.update(limite_diario=1)
        self.vencido()
        self.vencido("5581988887777")
        self.assertEqual(envios.rodar(), "followup")
        self.liberar()
        self.assertIsNone(envios.rodar())
        self.assertEqual(req.call_count, 1)

    @mock.patch(ROTA)
    def test_tres_falhas_pausam_e_anotam(self, req):
        req.return_value = resposta({"response": {"message": [{"exists": False}]}}, 400)
        fu = self.vencido()
        for _ in range(3):
            FollowUp.objects.filter(pk=fu.pk).update(proximo_em=timezone.now() - timedelta(minutes=1))
            self.liberar()
            envios.rodar()
        fu.refresh_from_db()
        self.assertEqual((fu.status, fu.falhas), ("pausado", 3))
        self.assertIn("não tem WhatsApp", fu.ultimo_erro)
        self.assertTrue(Historico.objects.filter(lead=fu.lead, texto__icontains="falhou 3 vezes").exists())

    @mock.patch(ROTA)
    def test_sem_resposta_a_tempo_nao_repete(self, req):
        req.side_effect = requests.ReadTimeout()
        fu = self.vencido()
        envios.rodar()
        fu.refresh_from_db()
        self.assertEqual(fu.passo_atual, 2)                     # conta como enviada
        self.assertEqual(WhatsAppMensagem.objects.get().status, "pendente")

    @mock.patch(ROTA)
    def test_evolution_fora_do_ar_deixa_para_depois(self, req):
        req.side_effect = requests.ConnectionError()
        fu = self.vencido()
        antes = fu.proximo_em
        envios.rodar()
        fu.refresh_from_db()
        self.assertEqual((fu.passo_atual, fu.proximo_em, fu.falhas), (1, antes, 0))

    @mock.patch(ROTA)
    def test_campanha_sem_resposta_a_tempo_nao_emenda_no_proximo(self, req):
        req.side_effect = requests.ReadTimeout()
        modelo = ModeloWhatsApp.objects.create(nome="r", status="APPROVED", corpo="Oi")
        novo_lead()
        novo_lead(telefone="5581988887777")
        c = campanhas.criar("x", modelo, {})
        campanhas.iniciar(c)
        envios.rodar()
        self.assertEqual(req.call_count, 1)
        self.assertEqual((c.envios.filter(status="falhou").count(), c.envios.filter(status="pendente").count()), (1, 1))
        self.assertIsNotNone(WhatsAppConexao.obter().proximo_envio_em)

    @mock.patch(ROTA)
    def test_botao_enviar_pelo_crm(self, req):
        req.return_value = resposta_ok()
        fu = self.vencido()
        self.assertTrue(whatsapp.enviar_followup(fu))
        fu.refresh_from_db()
        self.assertEqual(fu.passo_atual, 2)


@override_settings(**API, PORTAIS_ATIVOS=("olx",))
class PortalNaHoraTests(TestCase):
    """Lead que chega por e-mail de portal recebe o primeiro contato na hora."""

    def setUp(self):
        conectar_wa()
        cfg = FollowUpConfig.obter()
        cfg.envio_automatico, cfg.auto_desde = True, timezone.now() - timedelta(days=30)
        cfg.save()

    def chegar(self, telefone="81999998888", idade=timedelta(minutes=1), mid="<a@olx>"):
        m = EmailMessage()
        m["From"], m["Subject"], m["Message-ID"] = "contato@olx.com.br", "Novo contato", mid
        m["Date"] = format_datetime(timezone.now() - idade)
        m.set_content(f"Nome: joao silva\nTelefone: {telefone}\nVeículo: Fiat Argo 2022")
        return portais.processar(m).lead

    @mock.patch(ROTA)
    def test_dispara_assim_que_o_email_e_lido(self, req):
        req.return_value = resposta_ok()
        l = self.chegar()
        self.assertEqual(envios.rodar(), "followup")
        texto = req.call_args.kwargs["json"]["text"]
        self.assertIn("Olá, Joao! 👋" + chr(10) * 2 + "Aqui é da TopCar Veículos. Recebemos seu interesse no Fiat Argo 2022", texto)
        fu = l.followups.get()
        self.assertEqual((fu.imediato, fu.passo_atual), (False, 2))
        self.assertTrue(fu.tentativas.get().primeiro_contato)
        self.assertEqual(followup.desempenho(), [])
        self.assertEqual(followup.sincronizar(), 0)                 # não abre uma segunda sequência

    @mock.patch(ROTA)
    def test_email_antigo_nao_dispara(self, req):
        for i, idade in enumerate((timedelta(hours=3), timedelta(days=5))):
            self.chegar(f"8198888{i:04d}", idade, f"<{i}@olx>")
        followup.sincronizar()
        FollowUp.objects.filter(lead__criado_em__lt=timezone.now() - timedelta(days=4)).update(proximo_em=timezone.now() - timedelta(days=4))
        self.assertFalse(FollowUp.objects.filter(imediato=True).exists())
        self.assertFalse(Lead.objects.filter(followups__proximo_em__lte=timezone.now(), criado_em__gt=timezone.now() - timedelta(hours=1)).exists())
        envios.rodar()
        for chamada in req.call_args_list:
            self.assertNotIn("81988880001", chamada.kwargs["json"].get("number", ""))     # o de 5 dias nunca sai sozinho

    def test_com_o_automatico_desligado_vira_tarefa_na_hora(self):
        FollowUpConfig.objects.update(envio_automatico=False)
        l = self.chegar()
        self.assertEqual([f.lead for f in followup.devidos()], [l])

    def test_napista_e_mobiauto_cadastrados_a_mao_ganham_portal_e_etiqueta(self):
        for i, portal in enumerate(("napista", "mobiauto")):
            l = services.criar_lead_manual("Ana", f"558198888000{i}", None, f"portal:{portal}")
            self.assertEqual((l.origem, l.portal), ("portal", portal))
            self.assertEqual([e.nome for e in l.etiquetas.all()], [dict(Lead.Portal.choices)[portal]])


@override_settings(**API)
class EtiquetasDeOrigemTests(TestCase):
    def nomes(self, lead):
        return set(lead.etiquetas.values_list("nome", flat=True))

    def test_olx_e_etiquetado_mesmo_em_crm_que_ja_tinha_etiquetas(self):
        Etiqueta.objects.create(nome="Antiga")
        l, _ = services.criar_lead_portal("olx", "Ana", "5581988880000", "Argo", None)
        self.assertEqual(self.nomes(l), {"OLX"})

    def test_quem_ja_era_lead_e_volta_pela_olx_ganha_a_etiqueta(self):
        antigo = services.criar_lead_manual("Ana", "5581988880000")
        l, criado = services.criar_lead_portal("olx", "Ana", "5581988880000", "Argo", None)
        self.assertEqual((l.pk, criado), (antigo.pk, False))
        self.assertIn("OLX", self.nomes(l))

    def test_anuncio_que_abre_o_whatsapp(self):
        for i, contexto in enumerate(({"externalAdReply": {"sourceType": "ad", "title": "Argo 2022"}},
                                      {"entryPointConversionSource": "ctwa_ad"}, {"conversionSource": "FB_Ads"})):
            whatsapp.processar_webhook(upsert(f"55819777700{i:02d}", wamid=f"a{i}", conteudo={
                "extendedTextMessage": {"text": "Oi, vi o anúncio", "contextInfo": contexto}}))
            l = Lead.objects.get(telefone=f"55819777700{i:02d}")
            self.assertTrue({"Anúncio pago", "Anúncio WhatsApp"} <= self.nomes(l), contexto)
        self.assertTrue(Historico.objects.filter(texto__icontains="anúncio: Argo 2022").exists())

    def test_anuncio_informado_fora_da_mensagem(self):
        evento = upsert("5581977771111", wamid="fora")
        evento["data"]["contextInfo"] = {"externalAdReply": {"ctwaClid": "x"}}
        whatsapp.processar_webhook(evento)
        self.assertIn("Anúncio WhatsApp", self.nomes(Lead.objects.get()))

    def test_link_com_previa_nao_e_anuncio(self):
        whatsapp.processar_webhook(upsert(conteudo={"extendedTextMessage": {
            "text": "olha este", "contextInfo": {"externalAdReply": {"title": "Notícia", "sourceUrl": "https://x"}}}}))
        self.assertNotIn("Anúncio pago", self.nomes(Lead.objects.get()))

    def test_pagina_de_captura(self):
        l = novo_lead(origem=Lead.Origem.META_LP, portal="")
        classificacao.etiquetar_origem(l)
        self.assertEqual(self.nomes(l), {"Anúncio pago", "Landing page"})


@override_settings(**API)
class TelasComWhatsAppLigadoTests(TestCase):
    """Conectado, os botões trabalham dentro do CRM e não abrem o WhatsApp do celular."""
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser("chefe", password="x12345678"))
        self.lead = novo_lead(portal="olx")
        followup.iniciar(self.lead, timezone.now() - timedelta(hours=3), manual=True)

    def paginas(self):
        return [self.client.get("/followup/lista/").content.decode(), self.client.get(f"/lead/{self.lead.pk}/").content.decode(),
                self.client.get("/quadro/").content.decode()]

    def test_desconectado_continua_abrindo_o_whatsapp_do_celular(self):
        self.assertTrue(all("wa.me" in p for p in self.paginas()))

    def test_conectado_envia_e_conversa_pelo_crm(self):
        conectar_wa()
        for p in self.paginas():
            self.assertNotIn("wa.me", p)
        lista, detalhe, _ = self.paginas()
        self.assertIn("Enviar pelo WhatsApp", lista)
        self.assertIn("Enviar pelo WhatsApp", detalhe)
        self.assertIn(f"/conversas/?lead={self.lead.pk}", detalhe)
