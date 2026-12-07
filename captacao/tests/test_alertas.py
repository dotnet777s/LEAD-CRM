from datetime import datetime, timedelta, timezone as tz

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from captacao import telegram
from captacao.models import Lead, NotificacaoTelegram, TelegramVinculo, WhatsAppMensagem

SEG_10H = datetime(2026, 11, 23, 13, 0, tzinfo=tz.utc)      # segunda, 10h em Recife
DOM_23H = datetime(2026, 11, 30, 2, 0, tzinfo=tz.utc)


@override_settings(TELEGRAM_BOT_TOKEN="t", TELEGRAM_NIVEL="essencial")
class AlertasTests(TestCase):
    def setUp(self):
        u = get_user_model().objects.create_user("s", password="x")
        TelegramVinculo.objects.create(user=u, chat_id=1)

    def lead(self, nome="Maria", **kw):
        return Lead.objects.create(nome=nome, telefone="5581999998888", origem=Lead.Origem.WHATSAPP, **kw)

    def mensagem(self, lead, quando, direcao="in", **kw):
        return WhatsAppMensagem.objects.create(lead=lead, telefone=lead.telefone, direcao=direcao, texto="oi", criado_em=quando, **kw)

    def test_essencial_corta_aviso_de_rotina_e_mantem_a_passagem(self):
        l = self.lead()
        telegram.avisar_novo_lead(l)
        telegram.avisar_mensagem_whatsapp(l, "oi", "w1")
        self.assertEqual(NotificacaoTelegram.objects.count(), 0)
        telegram.avisar_ia_passou(l, "simulação de financiamento", "Entrada: até R$ 10 mil")
        telegram.avisar_visita(l, SEG_10H)
        self.assertEqual(sorted(NotificacaoTelegram.objects.values_list("tipo", flat=True)), ["ia", "visita"])

    def test_followup_manual_continua_avisando(self):
        _, criada = telegram.enfileirar(1, "x", tipo="followup", chave="f1")
        self.assertTrue(criada)

    def test_cliente_esperando_junta_em_um_aviso_e_nao_repete(self):
        a, b = self.lead("Ana", ia_passou_em=SEG_10H - timedelta(minutes=20)), self.lead("Bia")
        self.mensagem(b, SEG_10H - timedelta(minutes=40))
        self.assertEqual(telegram.alertas_cliente_esperando(SEG_10H), 1)
        texto = NotificacaoTelegram.objects.exclude(texto="").get().texto
        self.assertIn("Ana", texto)
        self.assertIn("Bia", texto)
        self.assertEqual(telegram.alertas_cliente_esperando(SEG_10H + timedelta(minutes=5)), 0)

    def test_nao_avisa_se_alguem_respondeu_ou_loja_fechada(self):
        l = self.lead(ia_passou_em=SEG_10H - timedelta(minutes=30))
        self.mensagem(l, SEG_10H - timedelta(minutes=10), "out")
        self.assertEqual(telegram.alertas_cliente_esperando(SEG_10H), 0)
        m = self.lead("Caio")
        self.mensagem(m, DOM_23H - timedelta(hours=1))
        self.assertEqual(telegram.alertas_cliente_esperando(DOM_23H), 0)
