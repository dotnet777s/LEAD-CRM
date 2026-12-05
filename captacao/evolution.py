"""Cliente HTTP da Evolution API v2 (2.3.8). Só fala com a API: nada de banco aqui.

Três tipos de erro, porque cada um pede uma reação diferente de quem envia:
- Indisponivel: a mensagem com certeza NÃO saiu (Evolution fora do ar, número desconectado). Pode tentar depois.
- Incerto: a Evolution não respondeu a tempo; a mensagem PODE ter saído. Nunca repetir sozinho.
- ErroEvolution: recusa definitiva (número sem WhatsApp, arquivo inválido...)."""
import requests
from django.conf import settings

EVENTOS = ["QRCODE_UPDATED", "CONNECTION_UPDATE", "MESSAGES_UPSERT", "MESSAGES_UPDATE", "MESSAGES_DELETE"]


class ErroEvolution(Exception):
    def __init__(self, mensagem, status=None):
        super().__init__(mensagem)
        self.status = status


class Indisponivel(ErroEvolution):
    pass


class Incerto(ErroEvolution):
    pass


def configurada():
    return bool(settings.EVOLUTION_URL and settings.EVOLUTION_API_KEY)


def _mensagem_de_erro(dados, status):
    corpo = dados.get("response") if isinstance(dados.get("response"), dict) else {}
    msg = corpo.get("message") or dados.get("message") or dados.get("error") or f"HTTP {status}"
    if isinstance(msg, list):
        if any(isinstance(m, dict) and m.get("exists") is False for m in msg):
            return "Este número não tem WhatsApp."
        msg = "; ".join(str(m) for m in msg)
    return str(msg)[:300]


def _pedir(metodo, caminho, corpo=None, espera=30, envio=False):
    if not configurada():
        raise Indisponivel("WhatsApp não configurado.")
    try:
        r = requests.request(metodo, settings.EVOLUTION_URL + caminho, json=corpo, timeout=(5, espera),
                             headers={"apikey": settings.EVOLUTION_API_KEY})
    except requests.ConnectionError as e:                     # inclui o tempo esgotado ao conectar: não saiu
        raise Indisponivel("A Evolution (serviço do WhatsApp) está fora do ar.") from e
    except requests.Timeout as e:
        if envio:
            raise Incerto("O WhatsApp demorou a responder: confira se a mensagem chegou antes de repetir.") from e
        raise Indisponivel("O WhatsApp demorou a responder.") from e
    except requests.RequestException as e:
        raise Indisponivel("Não consegui falar com o serviço do WhatsApp.") from e
    try:
        dados = r.json()
    except ValueError:
        dados = {}
    if r.status_code >= 400:
        msg = _mensagem_de_erro(dados if isinstance(dados, dict) else {}, r.status_code)
        baixo = msg.lower()
        if r.status_code in (401, 403):
            raise Indisponivel("A chave da Evolution foi recusada.", r.status_code)
        if "connection closed" in baixo or "not connected" in baixo or r.status_code in (502, 503):
            raise Indisponivel("O WhatsApp está desconectado.", r.status_code)
        if envio and r.status_code >= 500:
            raise Incerto(f"Falha no serviço do WhatsApp ({msg}): confira se a mensagem chegou.", r.status_code)
        raise ErroEvolution(msg, r.status_code)
    return dados


def _i():
    return settings.EVOLUTION_INSTANCIA


def _webhook():
    return {"enabled": True, "url": settings.EVOLUTION_WEBHOOK_URL, "byEvents": False, "base64": False, "events": EVENTOS,
            "headers": {"X-Webhook-Token": settings.EVOLUTION_WEBHOOK_TOKEN}}


# ---------------------------------------------------------------- instância
def estado():
    """'open' | 'connecting' | 'close' | None (a instância ainda não existe)."""
    try:
        d = _pedir("GET", f"/instance/connectionState/{_i()}", espera=10)
    except ErroEvolution as e:
        if e.status == 404:
            return None
        raise
    return ((d or {}).get("instance") or {}).get("state") or "close"


def criar_instancia():
    return _pedir("POST", "/instance/create", {
        "instanceName": _i(), "integration": "WHATSAPP-BAILEYS", "qrcode": True, "groupsIgnore": True,
        "alwaysOnline": False, "readMessages": False, "readStatus": False, "syncFullHistory": False,
        "rejectCall": False, "webhook": _webhook()}, espera=60)


def configurar_webhook():
    return _pedir("POST", f"/webhook/set/{_i()}", {"webhook": _webhook()})


def conectar():
    """QR Code para ler no celular: {"base64": "data:image/png;base64,...", ...}."""
    return _pedir("GET", f"/instance/connect/{_i()}", espera=60)


def desconectar():
    return _pedir("DELETE", f"/instance/logout/{_i()}")


# ---------------------------------------------------------------- envio
def _enviar(rota, corpo, espera=45):
    return _pedir("POST", f"/message/{rota}/{_i()}", {k: v for k, v in corpo.items() if v not in (None, "", 0)},
                  espera=espera, envio=True)


def enviar_texto(numero, texto, citada=None, atraso_ms=0):
    return _enviar("sendText", {"number": numero, "text": texto, "quoted": citada, "delay": atraso_ms})


def enviar_midia(numero, tipo, midia, mime="", nome="", legenda="", citada=None, atraso_ms=0):
    """`midia` é um link público ou o arquivo em base64. tipo: image | video | document."""
    return _enviar("sendMedia", {"number": numero, "mediatype": tipo, "media": midia, "mimetype": mime, "fileName": nome,
                                 "caption": legenda, "quoted": citada, "delay": atraso_ms}, espera=120)


def enviar_audio(numero, audio_b64, citada=None):
    """Mensagem de voz (a Evolution converte para OGG/Opus)."""
    return _enviar("sendWhatsAppAudio", {"number": numero, "audio": audio_b64, "quoted": citada}, espera=120)


def reagir(chave, emoji):
    return _pedir("POST", f"/message/sendReaction/{_i()}", {"key": chave, "reaction": emoji}, envio=True)


def apagar_para_todos(chave):
    return _pedir("DELETE", f"/chat/deleteMessageForEveryone/{_i()}", chave, envio=True)


# ---------------------------------------------------------------- consultas
def verificar_numeros(numeros):
    return _pedir("POST", f"/chat/whatsappNumbers/{_i()}", {"numbers": list(numeros)}, espera=15)


def marcar_lidas(chaves):
    return _pedir("POST", f"/chat/markMessageAsRead/{_i()}", {"readMessages": chaves}, espera=10)


def midia_base64(chave):
    return _pedir("POST", f"/chat/getBase64FromMediaMessage/{_i()}", {"message": {"key": chave}, "convertToMp4": False},
                  espera=60)
