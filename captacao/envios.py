"""Quem faz os envios automáticos: uma fila só, no ritmo de uma pessoa.

A Evolution usa o WhatsApp comum, e número que dispara em rajada é bloqueado. Por isso tudo o que sai sozinho passa
aqui: UMA mensagem por vez, com intervalo sorteado entre o mínimo e o máximo da configuração, e um teto em 24 h.

Ordem de prioridade: lembretes da agenda > mensagens programadas > follow-up > avisos > campanhas.
O teto diário vale para follow-up, avisos e campanhas; lembrete e mensagem programada o cliente está esperando."""
import logging
import random
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from . import agendamentos, avisos, campanhas, followup, whatsapp
from .models import FollowUp, FollowUpConfig, Historico, WhatsAppConexao, WhatsAppMensagem

log = logging.getLogger(__name__)
MAX_FALHAS = 3
FOLGA_APOS_HUMANO = timedelta(hours=24)       # alguém da loja falou com o cliente: o robô espera
ATRASO_MAXIMO = timedelta(hours=24)           # mais atrasado que isso, o robô não manda: fica como tarefa


def enviadas_24h(agora=None):
    agora = agora or timezone.now()
    return WhatsAppMensagem.objects.filter(automatica=True, criado_em__gte=agora - timedelta(hours=24)).exclude(origem="ia").count()   # resposta da IA a quem escreveu não é abordagem


def folga_do_dia(agora=None):
    return max(0, FollowUpConfig.obter().limite_diario - enviadas_24h(agora))


def _reservar(agora):
    """Pega a vez de enviar (só um processo consegue). Devolve o valor anterior, ou False se ainda não é a vez."""
    c = WhatsAppConexao.obter()
    cfg = FollowUpConfig.obter()
    menor = max(10, cfg.intervalo_min_seg)
    espera = random.randint(menor, max(menor, cfg.intervalo_max_seg))
    livre = Q(proximo_envio_em__isnull=True) | Q(proximo_envio_em__lte=agora)
    pegou = WhatsAppConexao.objects.filter(livre, pk=c.pk).update(proximo_envio_em=agora + timedelta(seconds=espera))
    return (c.proximo_envio_em,) if pegou else False


def rodar(agora=None):
    """Chamado pelo worker a cada poucos segundos. Envia no máximo uma mensagem e diz de onde ela veio (ou None)."""
    agora = agora or timezone.now()
    if not whatsapp.conectado():
        return None
    vez = _reservar(agora)
    if vez is False:
        return None
    fontes = [("agenda", lambda: agendamentos.rodar(agora, maximo=1)),
              ("programada", lambda: whatsapp.enviar_programadas(agora, limite=1))]
    if folga_do_dia(agora):
        fontes += [("followup", lambda: followup_automatico(agora)),
                   ("aviso", lambda: avisos.rodar(agora, maximo=1)),
                   ("campanha", lambda: campanhas.rodar_lote(agora, limite=1))]
    antes = WhatsAppMensagem.objects.filter(automatica=True).count()
    saiu = None
    for nome, fonte in fontes:
        try:
            if fonte():
                saiu = nome
        except Exception:  # noqa: BLE001 - uma fonte com defeito não trava as outras
            log.exception("envios: falha em %s", nome)
        if saiu or WhatsAppMensagem.objects.filter(automatica=True).count() != antes:
            break
    if not saiu and WhatsAppMensagem.objects.filter(automatica=True).count() == antes:
        WhatsAppConexao.objects.filter(pk=1).update(proximo_envio_em=vez[0])      # não saiu nada: devolve a vez
    return saiu


# ---------------------------------------------------------------- follow-up
def _humano_falou(lead, agora):
    """Última mensagem que uma pessoa da loja mandou há menos de um dia (pelo CRM ou pelo celular)."""
    return (lead.mensagens_wa.filter(direcao="out", automatica=False, criado_em__gt=agora - FOLGA_APOS_HUMANO)
            .order_by("-criado_em").values_list("criado_em", flat=True).first())


def _elegivel(fu, cfg, agora):
    return not (fu.lead.nao_contatar or not fu.lead.telefone or followup.bloqueado_por_etiqueta(fu.lead)
                or (cfg.auto_desde and fu.proximo_em < cfg.auto_desde)      # vencido antes de ligar: fica como tarefa
                or fu.proximo_em < agora - ATRASO_MAXIMO)


def followup_automatico(agora=None):
    """Envia o passo vencido do follow-up mais prioritário. Devolve 1 se saiu, 0 se não havia ou não deu."""
    agora = agora or timezone.now()
    cfg = FollowUpConfig.obter()
    if not (cfg.ativo and cfg.envio_automatico and whatsapp.conectado()):
        return 0
    if followup.ajustar_horario(agora, cfg) != timezone.localtime(agora):    # fora do horário permitido
        return 0
    for fu in followup.devidos(agora):
        if not _elegivel(fu, cfg, agora):
            continue
        passo = followup.passo_do(fu)
        if not passo or not passo.ativo:
            followup.pular(fu, agora=agora)
            continue
        humano = _humano_falou(fu.lead, agora)
        if humano:
            FollowUp.objects.filter(pk=fu.pk).update(proximo_em=followup.ajustar_horario(humano + FOLGA_APOS_HUMANO, cfg))
            continue
        # marca como "em envio" antes de mandar: se outro processo pegou, ou o cliente respondeu, não sai
        if not FollowUp.objects.filter(pk=fu.pk, status=FollowUp.Status.ATIVO, proximo_em=fu.proximo_em).update(
                proximo_em=agora + timedelta(minutes=15)):
            continue
        texto = followup.montar_mensagem(fu, passo)
        try:
            whatsapp.enviar_texto(fu.lead, texto, origem="followup")
        except whatsapp.Indisponivel:
            FollowUp.objects.filter(pk=fu.pk).update(proximo_em=fu.proximo_em)
            return 0
        except whatsapp.Incerto:
            followup.registrar_tentativa(fu, agora=agora, via_api=True, mensagem=texto)   # conta como feita: nunca repete
            return 1
        except whatsapp.WhatsAppErro as e:
            _falhou(fu, str(e), agora)
            return 0
        followup.registrar_tentativa(fu, agora=agora, via_api=True, mensagem=texto)
        FollowUp.objects.filter(pk=fu.pk).update(falhas=0, ultimo_erro="")
        return 1
    return 0


def _falhou(fu, erro, agora):
    falhas = fu.falhas + 1
    FollowUp.objects.filter(pk=fu.pk).update(falhas=falhas, ultimo_erro=erro[:300], proximo_em=agora + timedelta(hours=1))
    log.warning("follow-up %s não enviado (%s/%s): %s", fu.pk, falhas, MAX_FALHAS, erro)
    if falhas >= MAX_FALHAS:
        FollowUp.objects.filter(pk=fu.pk).update(status=FollowUp.Status.PAUSADO)
        Historico.objects.create(lead=fu.lead, tipo=Historico.Tipo.NOTA, criado_em=agora,
                                 texto=f"Follow-up pausado: o envio automático falhou {falhas} vezes ({erro})"[:500])
