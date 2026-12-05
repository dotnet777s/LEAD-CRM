"""Evolution de mentira para os testes: configuração, número conectado, respostas da API e eventos do webhook."""
import itertools
import tempfile
from datetime import datetime
from unittest import mock

from django.utils import timezone

from captacao.models import WhatsAppConexao

API = dict(EVOLUTION_URL="http://evolution.teste", EVOLUTION_API_KEY="k", EVOLUTION_INSTANCIA="topcar",
           EVOLUTION_WEBHOOK_TOKEN="segredo-teste", EVOLUTION_WEBHOOK_URL="https://crm.teste/whatsapp/webhook/",
           WHATSAPP_MIDIA_DIR=__import__("pathlib").Path(tempfile.mkdtemp(prefix="wa-teste-")))
DESLIGADA = dict(EVOLUTION_URL="", EVOLUTION_API_KEY="")
ROTA = "captacao.evolution.requests.request"
_ids = itertools.count(1)


def conectar_wa(estado="open"):
    WhatsAppConexao.objects.update_or_create(pk=1, defaults={"estado": estado, "proximo_envio_em": None})


def resposta(dados=None, status=201):
    return mock.Mock(status_code=status, json=lambda: dados if dados is not None else {})


def resposta_ok(wamid=None):
    """Resposta de envio aceito. Sem `wamid`, cada chamada devolve um id novo."""
    def corpo():
        return {"key": {"id": wamid or f"OUT{next(_ids)}", "remoteJid": "5581999998888@s.whatsapp.net", "fromMe": True}}
    return mock.Mock(status_code=201, json=corpo)


def resposta_erro(mensagem, status=400):
    return resposta({"status": status, "error": "Bad Request", "response": {"message": [mensagem]}}, status)


def upsert(telefone="558199998888", texto="oi", wamid="m1", de_mim=False, nome="Cliente Teste", conteudo=None, quando=None,
           jid=None, source="android", **chave):
    quando = quando or timezone.now()
    ts = int(quando.timestamp()) if isinstance(quando, datetime) else quando
    return {"event": "messages.upsert", "instance": "topcar", "data": {
        "key": {"id": wamid, "remoteJid": jid or f"{telefone}@s.whatsapp.net", "fromMe": de_mim, **chave},
        "pushName": nome, "message": conteudo or {"conversation": texto}, "messageTimestamp": ts, "source": source}}


def status(wamid, valor):
    return {"event": "messages.update", "instance": "topcar", "data": {"keyId": wamid, "status": valor}}
