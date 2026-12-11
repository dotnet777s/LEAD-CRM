"""Transcrição automática dos áudios do WhatsApp (Gemini).

Roda no worker, uma mensagem por vez. Áudio do cliente vem primeiro (a IA espera por ele para responder). Falha não trava a conversa:
tenta até TENTATIVAS vezes e depois deixa o áudio sem texto (a IA então pede ao cliente que escreva, e o atendente ouve).
Áudio que a equipe manda (CRM ou celular) também vira texto, sem pressa (um por minuto): a IA entende o que foi dito na conversa
e a análise semanal aprende o jeito de falar da equipe."""
import logging
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from . import whatsapp
from .models import WhatsAppMensagem

log = logging.getLogger(__name__)
TENTATIVAS = 3
IDADE_MAXIMA = timedelta(days=2)
IDADE_MAXIMA_EQUIPE = timedelta(days=30)     # o WhatsApp apaga mídias antigas; mais velho que isso quase sempre falha
LIMITE_BYTES = 6 * 1024 * 1024
PEDIDO = ("Transcreva fielmente, em português do Brasil, o que a pessoa fala neste áudio. Devolva só o texto falado, sem comentários, "
          "sem aspas e sem resumir. Mantenha números, nomes de carros e valores como foram ditos. Se não houver fala ou não entender, "
          "devolva apenas: [inaudível]")


def pendentes(agora=None):
    agora = agora or timezone.now()
    return WhatsAppMensagem.objects.filter(direcao="in", tipo="audio", midia_id__gt="", transcricao="", apagada=False,
                                           transcricao_tentativas__lt=TENTATIVAS, criado_em__gte=agora - IDADE_MAXIMA)


def aguardando(msg):
    """True enquanto este áudio ainda pode receber a transcrição (a IA espera por ela)."""
    return msg.tipo == "audio" and not msg.transcricao and msg.transcricao_tentativas < TENTATIVAS


def _gemini(dados, mime):
    from google import genai
    from google.genai import types
    cliente = genai.Client(api_key=settings.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=40_000))
    ultimo = None
    from .ia_atendimento import Gemini
    for modelo in sorted(settings.IA_MODELOS, key=lambda m: m != Gemini.ultimo_bom):   # começa pelo que respondeu por último
        try:
            r = cliente.models.generate_content(
                model=modelo, contents=[types.Part.from_bytes(data=dados, mime_type=mime), PEDIDO],
                config=types.GenerateContentConfig(temperature=0, max_output_tokens=1500))
            Gemini.ultimo_bom = modelo
            return (r.text or "").strip()
        except Exception as e:  # noqa: BLE001 - tenta o próximo modelo
            ultimo = e
            log.warning("transcricao: %s falhou: %s", modelo, type(e).__name__)
    raise RuntimeError(f"nenhum modelo respondeu ({type(ultimo).__name__})")


def transcrever(msg, chamar=None):
    """Transcreve um áudio e grava na mensagem. Devolve o texto ou "" se não conseguiu."""
    chamar = chamar or _gemini
    WhatsAppMensagem.objects.filter(pk=msg.pk).update(transcricao_tentativas=msg.transcricao_tentativas + 1)
    try:
        dados, mime = whatsapp.baixar_midia(msg)
        if len(dados) > LIMITE_BYTES:
            WhatsAppMensagem.objects.filter(pk=msg.pk).update(transcricao_tentativas=TENTATIVAS)
            return ""
        mime = (mime or "audio/ogg").split(";")[0]
        texto = chamar(dados, mime)
    except Exception as e:  # noqa: BLE001 - nunca derruba o worker
        log.warning("transcricao: mensagem %s: %s", msg.pk, e)
        return ""
    if texto:
        WhatsAppMensagem.objects.filter(pk=msg.pk).update(transcricao=texto[:4000])
    return texto


def rodar(agora=None, chamar=None):
    """Um passo do worker: transcreve o áudio mais antigo ainda sem texto."""
    if not (chamar or settings.GEMINI_API_KEY):
        return None
    msg = pendentes(agora).order_by("criado_em").first()
    if not msg:
        return None
    return "transcrito" if transcrever(msg, chamar) else "falhou"


def pendentes_equipe(agora=None):
    """Áudios que uma pessoa da loja mandou (CRM ou celular) ainda sem texto."""
    agora = agora or timezone.now()
    return WhatsAppMensagem.objects.filter(direcao="out", tipo="audio", automatica=False, origem__in=("", "celular"), midia_id__gt="",
                                           transcricao="", apagada=False, transcricao_tentativas__lt=TENTATIVAS,
                                           criado_em__gte=agora - IDADE_MAXIMA_EQUIPE)


def rodar_equipe(agora=None, chamar=None):
    """Transcreve um áudio da equipe, do mais novo para o mais antigo. Só quando nenhum áudio de cliente espera na fila."""
    if not (chamar or settings.GEMINI_API_KEY):
        return None
    if pendentes(agora).exists():
        return None
    msg = pendentes_equipe(agora).order_by("-criado_em").first()
    if not msg:
        return None
    return "transcrito" if transcrever(msg, chamar) else "falhou"
