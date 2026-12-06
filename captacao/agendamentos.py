"""Mensagens do agendamento: confirmação ao marcar, lembretes (1 dia e 2 horas antes) e agradecimento depois da visita.

- Vai o texto configurado, pela fila de envios (captacao/envios.py).
- Sem o WhatsApp conectado, a mensagem fica "programada" e a agenda mostra o botão para enviar pelo WhatsApp do celular
  com o texto já pronto.
- Cancelou, faltou ou o cliente pediu para não receber: nada sai."""
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from . import modelos, utils, whatsapp
from .models import AgendaConfig, Agendamento, AgendamentoMensagem as M

DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def extras(ag):
    ini = timezone.localtime(ag.inicio)
    hoje = timezone.localdate()
    quando = "hoje" if ini.date() == hoje else "amanhã" if ini.date() == hoje + timedelta(days=1) else f"no dia {ini:%d/%m}"
    return {"data": f"{ini:%d/%m}", "hora": f"{ini:%H:%M}", "dia_semana": DIAS[ini.weekday()], "quando": quando,
            "atividade": ag.atividade.nome if ag.atividade else "Visita à loja", "profissional": ag.profissional.nome if ag.profissional else "nossa equipe"}


def texto(ag, tipo):
    cfg = AgendaConfig.obter()
    modelo_txt = {M.Tipo.CONFIRMACAO: cfg.txt_confirmacao, M.Tipo.POS: cfg.txt_pos}.get(tipo, cfg.txt_lembrete)
    e = extras(ag)
    primeiro = utils.so_nome(ag.lead.nome)
    valores = {"nome": primeiro, "data": e["data"], "hora": e["hora"], "dia": e["dia_semana"], "quando": e["quando"], "atividade": e["atividade"],
               "profissional": e["profissional"], "endereco": settings.LOJA.get("endereco", ""), "carro": (ag.lead.carro_texto or "").split(" · ")[0]}
    modelo_txt = utils.preencher_nome(modelo_txt, valores.pop("nome"))
    for k, v in valores.items():
        modelo_txt = modelo_txt.replace("{%s}" % k, v)
    return modelo_txt


def link_manual(ag, tipo):
    return f"https://wa.me/{ag.lead.telefone}?text={quote(texto(ag, tipo))}"


def programar(ag, agora=None):
    """Cria as mensagens do agendamento conforme a configuração (só as que ainda estão no futuro, exceto a confirmação)."""
    agora = agora or timezone.now()
    cfg = AgendaConfig.obter()
    planos = []
    if cfg.confirmar:
        planos.append((M.Tipo.CONFIRMACAO, agora))
    if cfg.lembrete_24h and ag.inicio - timedelta(hours=24) > agora:
        planos.append((M.Tipo.LEMBRETE_24H, ag.inicio - timedelta(hours=24)))
    if cfg.lembrete_2h and ag.inicio - timedelta(hours=2) > agora:
        planos.append((M.Tipo.LEMBRETE_2H, ag.inicio - timedelta(hours=2)))
    if cfg.pos_visita:
        planos.append((M.Tipo.POS, ag.fim + timedelta(hours=2)))
    for tipo, quando in planos:
        M.objects.get_or_create(agendamento=ag, tipo=tipo, defaults={"enviar_em": quando})


def cancelar_pendentes(ag, motivo="Agendamento cancelado."):
    ag.mensagens.filter(status="pendente").update(status="cancelada", erro=motivo)


def enviar(m, agora=None, automatico=True):
    """Tenta enviar uma mensagem. Devolve True se saiu."""
    agora = agora or timezone.now()
    ag = m.agendamento
    if ag.lead.nao_contatar:
        m.status, m.erro = "cancelada", "Cliente pediu para não receber mensagens."
    elif not whatsapp.conectado():
        m.status, m.erro = "pendente", "WhatsApp não conectado."
        m.save(update_fields=["status", "erro"])
        return False
    else:
        try:
            whatsapp.enviar_texto(ag.lead, texto(ag, m.tipo), origem="agenda" if automatico else "")
            m.status, m.enviada_em, m.erro = "enviada", agora, ""
        except whatsapp.Indisponivel as e:
            m.status, m.erro = "pendente", str(e)[:300]
        except whatsapp.WhatsAppErro as e:
            m.status, m.erro = "falhou", str(e)[:300]
            m.incerto = isinstance(e, whatsapp.Incerto)
    m.save(update_fields=["status", "erro", "enviada_em"])
    return m.status == "enviada"


def rodar(agora=None, limite=30, maximo=None):
    """Envia as mensagens vencidas dos agendamentos ainda válidos (no máximo `maximo`)."""
    agora = agora or timezone.now()
    if not whatsapp.conectado():
        return 0
    n = 0
    for m in M.objects.filter(status="pendente", enviar_em__lte=agora).select_related("agendamento", "agendamento__lead")[:limite]:
        if maximo is not None and n >= maximo:
            break
        st = m.agendamento.status
        valido = (st in ("agendado", "confirmado", "realizado")) if m.tipo == M.Tipo.POS else st in ("agendado", "confirmado")
        if m.tipo == M.Tipo.POS and st != "realizado" and agora < m.agendamento.fim + timedelta(hours=12):
            continue                                   # ainda esperando a equipe marcar "realizado"
        if not valido:
            m.status, m.erro = "cancelada", f"Agendamento {m.agendamento.get_status_display().lower()}."
            m.save(update_fields=["status", "erro"])
            continue
        n += enviar(m, agora)
        if getattr(m, "incerto", False):               # sem resposta a tempo: não emenda no próximo
            break
    return n
