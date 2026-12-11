"""Worker do WhatsApp: acompanha a conexão e faz os envios automáticos (um por vez, ver captacao/envios.py)."""
import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections
from django.utils import timezone

from captacao import campanhas, envios, followup, ia_atendimento, transcricao, whatsapp
from captacao.models import WhatsAppConexao

log = logging.getLogger(__name__)
PAUSA = 5


def ciclo(agora_s, ultimos):
    """Um passo do worker. `ultimos` guarda quando cada tarefa periódica rodou."""
    if agora_s - ultimos.get("estado", 0) >= 60:
        ultimos["estado"] = agora_s
        whatsapp.atualizar_estado()
    if agora_s - ultimos.get("filas", 0) >= 30:
        ultimos["filas"] = agora_s
        followup.sincronizar()                  # leads que entraram numa etapa com follow-up
        campanhas.rodar_automaticas()           # régua, aniversário e "avise quando chegar"
    try:
        transcricao.rodar()                     # áudios do cliente viram texto antes de a IA responder
        if agora_s - ultimos.get("transcricao_equipe", 0) >= 60:
            ultimos["transcricao_equipe"] = agora_s
            transcricao.rodar_equipe()          # áudios da equipe: um por minuto (contexto da IA e aprendizado)
    except Exception:  # noqa: BLE001
        log.exception("transcrição de áudio falhou")
    try:
        ia_atendimento.rodar()                  # sugestão ou resposta da IA (desligada por padrão)
        if agora_s - ultimos.get("ia_analise", 0) >= 3600:
            ultimos["ia_analise"] = agora_s
            ia_atendimento.analise_semanal()    # segunda-feira, uma vez por semana
    except Exception:  # noqa: BLE001 - a IA nunca derruba os envios
        log.exception("IA de pré-atendimento falhou")
    return envios.rodar(timezone.now())


class Command(BaseCommand):
    help = "Worker do WhatsApp: situação da conexão, follow-up e demais envios automáticos."

    def add_arguments(self, p):
        p.add_argument("--uma-vez", action="store_true", help="roda um ciclo e sai (teste)")

    def handle(self, *a, **o):
        self.stdout.write("Worker do WhatsApp em execução (Ctrl+C para parar).")
        ultimos = {}
        while True:
            try:
                close_old_connections()
                if whatsapp.configurado():
                    WhatsAppConexao.obter()
                    saiu = ciclo(time.time(), ultimos)
                else:
                    saiu = None
                    followup.sincronizar()
            except KeyboardInterrupt:
                return
            except Exception:  # noqa: BLE001 - o worker nunca morre por um erro de ciclo
                log.exception("whatsapp: falha no ciclo")
                saiu = None
            if o["uma_vez"]:
                self.stdout.write(f"Ciclo concluído. Enviado: {saiu or 'nada'}")
                return
            time.sleep(PAUSA if whatsapp.configurado() else 60)
