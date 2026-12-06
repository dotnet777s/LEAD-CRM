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
