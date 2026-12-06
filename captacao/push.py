"""Avisos no celular (Web Push) para quem instalou o app: lead novo, mensagem do cliente e conversa passada pela IA.
Convivem com os avisos do Telegram. Nada aqui bloqueia o atendimento: falha de envio só é registrada."""
import json
import logging
import threading

from django.conf import settings

from .models import ConfigPush, PushInscricao

log = logging.getLogger(__name__)


def _enviar_um(insc, carga, chave):
    from pywebpush import WebPushException, webpush
    try:
        webpush({"endpoint": insc.endpoint, "keys": {"p256dh": insc.p256dh, "auth": insc.auth}}, json.dumps(carga, ensure_ascii=False),
                vapid_private_key=chave, vapid_claims={"sub": settings.SITE_URL}, ttl=3600)
        return True
    except WebPushException as e:
        if getattr(e.response, "status_code", None) in (404, 410):      # aparelho saiu ou desinstalou
            insc.delete()
        else:
            log.warning("push: falha %s", e)
    except Exception:  # noqa: BLE001
        log.exception("push: erro inesperado")
    return False


def enviar(titulo, corpo, url="/", tag="", usuarios=None):
    """Envia agora a todos os aparelhos inscritos (ou só aos `usuarios`). Devolve quantos receberam."""
    qs = PushInscricao.objects.all()
    if usuarios is not None:
        qs = qs.filter(user__in=usuarios)
    qs = qs.filter(user__is_active=True)
    inscricoes = list(qs)
    if not inscricoes:
        return 0
    chave = ConfigPush.obter().chave_privada
    carga = {"titulo": titulo[:80], "corpo": corpo[:160], "url": url, "tag": tag}
    return sum(_enviar_um(i, carga, chave) for i in inscricoes)


def avisar(titulo, corpo, url="/", tag=""):
    """Chamado pelo fluxo do atendimento: envia em segundo plano para não atrasar o webhook nem o formulário."""
    try:
        if not PushInscricao.objects.exists():
            return
        if getattr(settings, "PUSH_SINCRONO", False):
            enviar(titulo, corpo, url, tag)
        else:
            threading.Thread(target=enviar, args=(titulo, corpo, url, tag), daemon=True).start()
    except Exception:  # noqa: BLE001 - aviso nunca derruba o atendimento
        log.exception("push: falha ao avisar")
