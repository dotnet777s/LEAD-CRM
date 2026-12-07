"""Follow-up: sequência de tentativas para quem não respondeu.

Como funciona (parecido com o do Avise Aí, com melhorias):
- começa quando a equipe faz o 1º contato (abre o WhatsApp do lead) ou quando alguém inicia pelo CRM;
- cada passo tem espera, horário fixo opcional e até 3 variações de texto (A/B/C) com taxa de resposta medida;
- respeita o horário comercial (e domingo, se desligado): fora dele, empurra para a próxima manhã;
- PARA SOZINHO quando o cliente responde (pelo webhook do WhatsApp), quando o lead avança de etapa ou quando alguém marca;
- sem a API conectada, cada passo vira uma TAREFA do SDR (mensagem pronta + link do WhatsApp);
  com a API e o envio automático ligados, o CRM manda o texto (dentro das 24 h) ou o template aprovado (fora delas)."""
from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from . import textos_padrao, utils
from .models import FollowUp, FollowUpConfig, FollowUpPasso, FollowUpTentativa, Historico, Lead, WhatsAppMensagem

LETRAS = "ABC"

PASSOS_PADRAO = textos_padrao.PASSOS


def garantir_passos():
    """Cria a sequência padrão na primeira vez (a tela de configuração edita depois)."""
    if not FollowUpPasso.objects.exists():
        for p in PASSOS_PADRAO:
            FollowUpPasso.objects.create(**p)


def passos_ativos():
    garantir_passos()
    return list(FollowUpPasso.objects.filter(ativo=True).order_by("ordem"))


# quem entra sozinho no follow-up: chegou pelo WhatsApp (com ou sem anúncio), pela página do anúncio ou pela OLX
ENTRA_SOZINHO = Q(origem__in=[Lead.Origem.WHATSAPP, Lead.Origem.META_LP]) | Q(portal=Lead.Portal.OLX)
CONVERSA_RECENTE = timedelta(hours=24)         # conversa parada há mais que isso não é puxada sozinha (nada de disparo em massa)
ORIGENS_DE_CONVERSA = ("", "celular", "ia", "programada")      # o que conta como "a loja respondeu"
NAO_ATENDEU = "Ligação: não atendeu"


# ---------------------------------------------------------------- horário
def ajustar_horario(dt, cfg):
    """Empurra `dt` para dentro da janela de envio (hora_inicio..hora_fim, sem domingo se desligado)."""
    loc = timezone.localtime(dt)
    for _ in range(10):
        if not cfg.enviar_domingo and loc.weekday() == 6:
            loc = datetime.combine(loc.date() + timedelta(days=1), time(cfg.hora_inicio), tzinfo=loc.tzinfo)
        elif loc.hour < cfg.hora_inicio:
            loc = loc.replace(hour=cfg.hora_inicio, minute=0, second=0, microsecond=0)
        elif loc.hour >= cfg.hora_fim:
            loc = datetime.combine(loc.date() + timedelta(days=1), time(cfg.hora_inicio), tzinfo=loc.tzinfo)
        else:
            break
    return loc


def agendar(passo, base, cfg):
    """Quando o passo vence, contando a partir de `base`."""
    loc = timezone.localtime(base)
    loc = loc + (timedelta(days=passo.espera_dias) if passo.espera_dias else timedelta(hours=passo.espera_horas))
    if passo.hora_envio is not None and passo.espera_dias:
        loc = loc.replace(hour=passo.hora_envio, minute=0, second=0, microsecond=0)
    return ajustar_horario(loc, cfg)


# ---------------------------------------------------------------- ciclo de vida
def ativo_do_lead(lead):
    return lead.followups.filter(status__in=[FollowUp.Status.ATIVO, FollowUp.Status.PAUSADO]).first()


def bloqueado_por_etiqueta(lead):
    return lead.etiquetas.filter(bloqueia_followup=True).exists()


@transaction.atomic
def iniciar(lead, agora=None, manual=False, imediato=False):
    """Inicia a sequência. Automático: só leads numa etapa que aciona follow-up e sem etiqueta que impeça.
    Manual (botão no lead): vale em qualquer etapa aberta. Imediato (lead que acabou de chegar por e-mail de portal):
    a 1ª tentativa vence agora, com o texto de primeiro contato. Nunca para quem pediu para não receber mensagens."""
    agora = agora or timezone.now()
    cfg = FollowUpConfig.obter()
    if not cfg.ativo or lead.nao_contatar or lead.etapa in (Lead.Etapa.VENDIDO, Lead.Etapa.PERDIDO) or ativo_do_lead(lead):
        return None
    if not manual and ((not imediato and lead.etapa not in cfg.etapas_gatilho) or bloqueado_por_etiqueta(lead)):
        return None
    passos = passos_ativos()
    if not passos:
        return None
    fu = FollowUp.objects.create(lead=lead, passo_atual=passos[0].ordem, variante=lead.pk % len(LETRAS),
                                 proximo_em=ajustar_horario(agora, cfg) if imediato else agendar(passos[0], agora, cfg),
                                 iniciado_em=agora, imediato=imediato)
    Historico.objects.create(lead=lead, tipo=Historico.Tipo.NOTA, criado_em=agora,
                             texto=f"Follow-up iniciado ({len(passos)} tentativas, 1ª em {timezone.localtime(fu.proximo_em):%d/%m %H:%M})")
    return fu


def _fechar(fu, status, agora, texto, usuario=None):
    fu.status, fu.finalizado_em, fu.proximo_em = status, agora, None
    fu.save(update_fields=["status", "finalizado_em", "proximo_em"])
    Historico.objects.create(lead=fu.lead, tipo=Historico.Tipo.NOTA, criado_em=agora, usuario=usuario, texto=texto[:500])


def encerrar_se_avancou(lead, agora=None):
    """Chamado ao mudar de etapa: se o lead saiu das etapas que acionam follow-up, a sequência não faz mais sentido."""
    if lead.etapa not in FollowUpConfig.obter().etapas_gatilho:
        agora = agora or timezone.now()
        for fu in lead.followups.filter(status__in=[FollowUp.Status.ATIVO, FollowUp.Status.PAUSADO]):
            _fechar(fu, FollowUp.Status.ENCERRADO, agora, f"Follow-up encerrado: lead foi para {lead.get_etapa_display()}")


def sincronizar(agora=None, limite=200):
    """Por estágio do funil (como no Avise Aí): todo lead que ENTROU numa etapa marcada, depois da data de ativação,
    e não respondeu, entra na sequência. A espera da 1ª tentativa conta a partir da entrada na etapa.
    Fora: quem pediu para sair, quem tem etiqueta que impede, quem já respondeu depois de entrar na etapa."""
    agora = agora or timezone.now()
    cfg = FollowUpConfig.obter()
    if not cfg.ativo or not cfg.etapas_gatilho:
        return 0
    respondeu = WhatsAppMensagem.objects.filter(lead=OuterRef("pk"), direcao="in", criado_em__gte=OuterRef("etapa_desde"))
    ja_tem = FollowUp.objects.filter(lead=OuterRef("pk"), iniciado_em__gte=OuterRef("etapa_desde"))
    qs = (Lead.objects.filter(ENTRA_SOZINHO, etapa__in=cfg.etapas_gatilho, nao_contatar=False, etapa_desde__gte=cfg.vale_desde)
          .exclude(etiquetas__bloqueia_followup=True).exclude(Exists(respondeu)).exclude(Exists(ja_tem))
          .distinct().order_by("etapa_desde")[:limite])
    return sum(1 for l in qs if iniciar(l, l.etapa_desde)) + sincronizar_conversas_paradas(agora)


def sincronizar_conversas_paradas(agora=None, limite=200):
    """O cliente conversou, a loja respondeu e ele sumiu: começa o follow-up a partir da última resposta da loja.
    Não entra quem está esperando o consultor (a IA passou e ninguém respondeu), quem tem a conversa finalizada ou etiqueta que impede."""
    agora = agora or timezone.now()
    cfg = FollowUpConfig.obter()
    if not cfg.ativo:
        return 0
    desde = agora - CONVERSA_RECENTE
    qs = (Lead.objects.filter(ENTRA_SOZINHO, etapa__in=cfg.etapas_gatilho, nao_contatar=False, arquivada=False,
                              mensagens_wa__direcao="out", mensagens_wa__criado_em__gte=desde)
          .exclude(etiquetas__bloqueia_followup=True).distinct()[:limite])
    n = 0
    for lead in qs:
        ultima = lead.mensagens_wa.filter(apagada=False).order_by("-criado_em", "-pk").first()
        if not ultima or ultima.direcao != "out" or ultima.origem not in ORIGENS_DE_CONVERSA or ultima.criado_em < desde:
            continue
        do_cliente = lead.mensagens_wa.filter(direcao="in").order_by("-criado_em", "-pk").first()
        if not do_cliente or lead.followups.filter(iniciado_em__gte=do_cliente.criado_em).exists():
            continue
        if lead.ia_passou_em and not lead.mensagens_wa.filter(direcao="out", automatica=False, criado_em__gt=lead.ia_passou_em).exists():
            continue
        n += bool(iniciar(lead, ultima.criado_em, manual=True))
    return n


def lista_de_ligacao(agora=None):
    """Quem recebeu todas as mensagens e não respondeu: o atendente liga e qualifica ou descarta."""
    agora = agora or timezone.now()
    etapas = FollowUpConfig.obter().etapas_gatilho
    qs = (FollowUp.objects.select_related("lead", "lead__veiculo", "lead__vendedor")
          .filter(status=FollowUp.Status.ESGOTADO, finalizado_em__gte=agora - timedelta(days=30), lead__etapa__in=etapas,
                  lead__nao_contatar=False).order_by("-finalizado_em"))
    lista, vistos = [], set()
    for fu in qs:
        if fu.lead_id in vistos:
            continue
        vistos.add(fu.lead_id)
        if fu.lead.mensagens_wa.filter(direcao="in", criado_em__gt=fu.finalizado_em).exists() or ativo_do_lead(fu.lead):
            continue
        fu.nao_atendeu = fu.lead.historico.filter(texto=NAO_ATENDEU, criado_em__gte=fu.finalizado_em).count()
        lista.append(fu)
    return lista


def cliente_respondeu(lead, usuario=None, agora=None):
    """O cliente respondeu (webhook do WhatsApp ou marcação manual): para a sequência e credita a variação."""
    agora = agora or timezone.now()
    n = 0
    for fu in lead.followups.filter(status__in=[FollowUp.Status.ATIVO, FollowUp.Status.PAUSADO]):
        ultima = fu.tentativas.order_by("-feita_em").first()
        if ultima:
            ultima.respondeu = True
            ultima.save(update_fields=["respondeu"])
        _fechar(fu, FollowUp.Status.RESPONDEU, agora, "Cliente respondeu: follow-up parado", usuario)
        n += 1
    return n


def pausar(fu, usuario=None, agora=None):
    if fu.status == FollowUp.Status.ATIVO:
        fu.status = FollowUp.Status.PAUSADO
        fu.save(update_fields=["status"])
        Historico.objects.create(lead=fu.lead, tipo=Historico.Tipo.NOTA, usuario=usuario, texto="Follow-up pausado")


def retomar(fu, usuario=None, agora=None):
    if fu.status == FollowUp.Status.PAUSADO:
        agora = agora or timezone.now()
        fu.status, fu.proximo_em = FollowUp.Status.ATIVO, ajustar_horario(agora, FollowUpConfig.obter())
        fu.save(update_fields=["status", "proximo_em"])
        Historico.objects.create(lead=fu.lead, tipo=Historico.Tipo.NOTA, usuario=usuario, texto="Follow-up retomado")


# ---------------------------------------------------------------- mensagem
def passo_do(fu):
    return FollowUpPasso.objects.filter(ordem=fu.passo_atual).first()


def montar_mensagem(fu, passo=None, usuario=None):
    passo = passo or passo_do(fu)
    if not passo or not passo.variantes:
        return ""
    cfg = FollowUpConfig.obter()
    texto = cfg.texto_portal if fu.imediato and cfg.texto_portal.strip() else passo.variantes[fu.variante % len(passo.variantes)]
    nome = utils.so_nome(fu.lead.nome, primeiro=cfg.primeiro_nome)
    carro = (fu.lead.carro_texto or "").split(" · ")[0] or "o carro que você viu"
    return utils.preencher_nome(texto, nome).replace("{carro}", carro)


def total_passos():
    return len(passos_ativos())


def posicao(fu):
    """(n, total): qual tentativa é a próxima, entre as ativas."""
    ordens = [p.ordem for p in passos_ativos()]
    return (ordens.index(fu.passo_atual) + 1 if fu.passo_atual in ordens else len(ordens)), len(ordens)


@transaction.atomic
def registrar_tentativa(fu, usuario=None, agora=None, via_api=False, mensagem=None):
    """Marca o passo como feito (a equipe enviou, ou a API enviou) e agenda o próximo (ou esgota a sequência)."""
    agora = agora or timezone.now()
    passo = passo_do(fu)
    if fu.status != FollowUp.Status.ATIVO or not passo:
        return None
    texto = mensagem if mensagem is not None else montar_mensagem(fu, passo, usuario)
    t = FollowUpTentativa.objects.create(followup=fu, passo=passo.ordem, variante=fu.variante, mensagem=texto,
                                         via_api=via_api, usuario=usuario, feita_em=agora, primeiro_contato=fu.imediato)
    if fu.imediato:
        fu.imediato = False
        fu.save(update_fields=["imediato"])
    n, total = posicao(fu)
    Historico.objects.create(lead=fu.lead, tipo=Historico.Tipo.NOTA, usuario=usuario, criado_em=agora,
                             texto=f"Follow-up {n}/{total} enviado{' (automático)' if via_api else ''}: {texto}"[:500])
    seguinte = next((p for p in passos_ativos() if p.ordem > passo.ordem), None)
    if seguinte:
        fu.passo_atual, fu.proximo_em = seguinte.ordem, agendar(seguinte, agora, FollowUpConfig.obter())
        fu.save(update_fields=["passo_atual", "proximo_em"])
    else:
        _fechar(fu, FollowUp.Status.ESGOTADO, agora, "Follow-up sem resposta: todas as tentativas foram enviadas")
    return t


def pular(fu, usuario=None, agora=None):
    """Pula o passo atual sem enviar (ex.: o cliente já foi atendido por telefone)."""
    agora = agora or timezone.now()
    passo = passo_do(fu)
    seguinte = next((p for p in passos_ativos() if passo and p.ordem > passo.ordem), None)
    if seguinte:
        fu.passo_atual, fu.proximo_em, fu.imediato = seguinte.ordem, agendar(seguinte, agora, FollowUpConfig.obter()), False
        fu.save(update_fields=["passo_atual", "proximo_em", "imediato"])
    else:
        _fechar(fu, FollowUp.Status.ESGOTADO, agora, "Follow-up encerrado: último passo pulado", usuario)


# ---------------------------------------------------------------- fila e números
PESO_CLASSE = {"A": 0, "B": 1, "C": 2}


def devidos(agora=None):
    """Tarefas para fazer agora: mais quentes primeiro, depois as mais atrasadas."""
    agora = agora or timezone.now()
    lista = list(FollowUp.objects.select_related("lead", "lead__veiculo", "lead__vendedor")
                 .filter(status=FollowUp.Status.ATIVO, proximo_em__lte=agora))
    lista.sort(key=lambda f: (not f.imediato, PESO_CLASSE.get(f.lead.classe, 1), f.proximo_em))   # quem acabou de chegar primeiro
    return lista


def contagens(agora=None):
    agora = agora or timezone.now()
    q = FollowUp.objects
    return {
        "agora": q.filter(status="ativo", proximo_em__lte=agora).count(),
        "agendados": q.filter(status="ativo", proximo_em__gt=agora).count(),
        "pausados": q.filter(status="pausado").count(),
        "esgotados": len(lista_de_ligacao(agora)),
        "responderam": q.filter(status="respondeu").count(),
    }


def desempenho():
    """Taxa de resposta por passo e variação (A/B/C): qual texto funciona melhor."""
    linhas = (FollowUpTentativa.objects.filter(primeiro_contato=False).values("passo", "variante")
              .annotate(enviadas=Count("id"), respostas=Count("id", filter=Q(respondeu=True))).order_by("passo", "variante"))
    return [{"passo": l["passo"], "letra": LETRAS[l["variante"] % 3], "enviadas": l["enviadas"], "respostas": l["respostas"],
             "taxa": round(100 * l["respostas"] / l["enviadas"]) if l["enviadas"] else 0} for l in linhas]
