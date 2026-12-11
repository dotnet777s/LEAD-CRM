from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import ia_atendimento as ia, transcricao
from captacao.models import ConfigIA, Lead, SugestaoIA, WhatsAppMensagem

from .test_ia import Falso, fala


def audio(lead, **kw):
    dados = dict(lead=lead, telefone=lead.telefone, direcao="in", tipo="audio", texto="[áudio]", wamid="W1", midia_id="W1",
                 midia_tipo="audio/ogg", criado_em=timezone.now() - timedelta(minutes=1))
    dados.update(kw)
    return WhatsAppMensagem.objects.create(**dados)


@override_settings(GEMINI_API_KEY="k")
class TranscricaoTests(TestCase):
    def setUp(self):
        self.lead = Lead.objects.create(nome="Maria", telefone="5581999998888", origem=Lead.Origem.WHATSAPP)

    def test_transcreve_e_grava(self):
        m = audio(self.lead)
        with mock.patch("captacao.whatsapp.baixar_midia", return_value=(b"x" * 100, "audio/ogg; codecs=opus")):
            self.assertEqual(transcricao.rodar(chamar=lambda d, mime: "Quero ver o Argo amanhã"), "transcrito")
        m.refresh_from_db()
        self.assertEqual(m.transcricao, "Quero ver o Argo amanhã")

    def test_falha_conta_tentativa_e_desiste_depois_de_tres(self):
        m = audio(self.lead)
        with mock.patch("captacao.whatsapp.baixar_midia", return_value=(b"x" * 100, "audio/ogg")):
            for _ in range(5):
                transcricao.rodar(chamar=mock.Mock(side_effect=RuntimeError("503")))
        m.refresh_from_db()
        self.assertEqual(m.transcricao_tentativas, transcricao.TENTATIVAS)
        self.assertEqual(m.transcricao, "")
        self.assertFalse(transcricao.aguardando(m))

    def test_ignora_audio_da_loja_e_ja_transcrito(self):
        audio(self.lead, direcao="out", wamid="W2")
        audio(self.lead, transcricao="oi", wamid="W3")
        self.assertIsNone(transcricao.rodar(chamar=lambda d, mime: "x"))

    def test_ia_espera_a_transcricao_e_depois_usa_o_texto(self):
        cfg = ConfigIA.obter(); cfg.modo = "sugerir"; cfg.save()
        m = audio(self.lead, criado_em=timezone.now() - timedelta(minutes=3))
        agora = timezone.now()
        self.assertIsNone(ia.proximo_candidato(agora))           # ainda sem transcrição
        WhatsAppMensagem.objects.filter(pk=m.pk).update(transcricao="Quero ver o Argo amanhã de manhã")
        self.assertEqual(ia.proximo_candidato(agora).pk, m.pk)
        falso = Falso(fala("Claro! Posso te receber amanhã de manhã. Que horas fica bom?"))
        ia.gerar(self.lead, falso, agora)
        self.assertIn("Quero ver o Argo amanhã de manhã", falso.vistos[0][1][0]["text"])
        self.assertIn("transcrito", falso.vistos[0][1][0]["text"])

    def test_ia_segue_quando_a_transcricao_falhou(self):
        m = audio(self.lead, transcricao_tentativas=transcricao.TENTATIVAS, criado_em=timezone.now() - timedelta(minutes=3))
        cfg = ConfigIA.obter(); cfg.modo = "sugerir"; cfg.save()
        self.assertEqual(ia.proximo_candidato(timezone.now()).pk, m.pk)
        falso = Falso(fala("Não consegui ouvir o áudio, pode escrever?"))
        ia.gerar(self.lead, falso, timezone.now())
        self.assertIn("não foi possível transcrever", falso.vistos[0][1][0]["text"])

    def test_audio_da_equipe_vira_texto_sem_furar_a_fila_do_cliente(self):
        velho = audio(self.lead, direcao="out", origem="celular", wamid="E1", criado_em=timezone.now() - timedelta(hours=5))
        novo = audio(self.lead, direcao="out", origem="", wamid="E2", criado_em=timezone.now() - timedelta(hours=1))
        audio(self.lead, direcao="out", origem="ia", wamid="E3")                              # IA e envio automático ficam de fora
        audio(self.lead, direcao="out", origem="followup", automatica=True, wamid="E4")
        audio(self.lead, wamid="C1")                                                         # áudio do cliente esperando
        with mock.patch("captacao.whatsapp.baixar_midia", return_value=(b"x" * 100, "audio/ogg")):
            self.assertIsNone(transcricao.rodar_equipe(chamar=lambda d, mime: "x"))             # o do cliente vem antes
            transcricao.rodar(chamar=lambda d, mime: "Quero ver o Argo")
            self.assertEqual(transcricao.rodar_equipe(chamar=lambda d, mime: "O Argo tá aqui, pode vir"), "transcrito")
            novo.refresh_from_db()
            self.assertEqual(novo.transcricao, "O Argo tá aqui, pode vir")                    # do mais novo para o mais antigo
            self.assertEqual(transcricao.rodar_equipe(chamar=lambda d, mime: "Bom dia"), "transcrito")
            self.assertIsNone(transcricao.rodar_equipe(chamar=lambda d, mime: "x"))
        velho.refresh_from_db()
        self.assertEqual(velho.transcricao, "Bom dia")

    def test_ia_entende_o_audio_da_equipe_e_responde_sem_o_marcador(self):
        agora = timezone.now()
        WhatsAppMensagem.objects.create(lead=self.lead, telefone=self.lead.telefone, direcao="in", texto="tem o argo?",
                                        criado_em=agora - timedelta(minutes=10))
        audio(self.lead, direcao="out", origem="celular", wamid="E9", transcricao="Tem sim! Quer vir ver amanhã de manhã?",
              criado_em=agora - timedelta(minutes=8))
        WhatsAppMensagem.objects.create(lead=self.lead, telefone=self.lead.telefone, direcao="in", texto="pode ser às 10h",
                                        criado_em=agora - timedelta(minutes=2))
        falso = Falso(fala("(áudio da loja, transcrito) Combinado, te espero às 10h!"))
        texto, _ = ia.gerar(self.lead, falso, agora)
        self.assertEqual(texto, "Combinado, te espero às 10h!")
        self.assertEqual(falso.vistos[0][1][1]["role"], "model")
        self.assertIn("(áudio da loja, transcrito) Tem sim!", falso.vistos[0][1][1]["text"])


@override_settings(GEMINI_API_KEY="k")
class BotaoTranscreverTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        self.u = get_user_model().objects.create_user("g", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.u)
        self.lead = Lead.objects.create(nome="Maria", telefone="5581999998888", origem=Lead.Origem.WHATSAPP)

    def test_botao_aparece_em_todo_audio_sem_texto(self):
        a = audio(self.lead, wamid="A1")
        b = audio(self.lead, wamid="A2", direcao="out")
        from django.template.loader import render_to_string
        for m in (a, b):
            self.assertIn("Transcrever", render_to_string("captacao/_transcricao.html", {"m": m}))

    def test_clicar_transcreve_audio_da_loja_e_mostra_o_texto(self):
        m = audio(self.lead, direcao="out", wamid="A3")
        with mock.patch("captacao.whatsapp.baixar_midia", return_value=(b"x" * 50, "audio/ogg")),                 mock.patch("captacao.transcricao._gemini", return_value="Bom dia, o carro está disponível"):
            r = self.client.post(f"/whatsapp/midia/{m.pk}/transcrever/")
        self.assertContains(r, "Bom dia, o carro está disponível")
        self.assertNotContains(r, "Transcrever</span>")

    def test_falha_mostra_aviso_e_mantem_o_botao(self):
        m = audio(self.lead, wamid="A4")
        with mock.patch("captacao.whatsapp.baixar_midia", return_value=(b"x" * 50, "audio/ogg")),                 mock.patch("captacao.transcricao._gemini", side_effect=RuntimeError("503")):
            r = self.client.post(f"/whatsapp/midia/{m.pk}/transcrever/")
        self.assertContains(r, "Não consegui transcrever")
        self.assertContains(r, "Transcrever")
