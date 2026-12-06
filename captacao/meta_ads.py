"""Anúncios da Meta dentro do CRM (Marketing API): lê campanhas e gasto, cruza com os leads e, quando o gestor
manda, pausa, ativa ou muda a verba. Nada aqui gasta dinheiro sozinho, e a verba diária nunca passa do teto do mês.

O token vai no cabeçalho (não aparece em URL nem em log). Os valores são os da Meta, sem impostos."""
import calendar
import json
import logging
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

import requests
from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from catalogo.models import Veiculo

from . import utils
from .models import AcaoAnuncio, AnuncioMeta, ConfigAnuncios, GastoDiario, Investimento, Lead

log = logging.getLogger(__name__)

DIAS_SINCRONIA = 35
INTERVALO_SINCRONIA = timedelta(hours=1)
DIAS_NO_MES = Decimal("30.4")
GASTO_SEM_LEAD = Decimal("60")        # gastou isso no período sem trazer ninguém: avaliar
IMPRESSOES_MINIMAS, CTR_FRACO = 2000, 0.8


class ErroAnuncios(Exception):
    pass


def configurado():
    return bool(settings.META_ADS_TOKEN and settings.META_AD_ACCOUNT_ID)


def _conta():
    return "act_" + settings.META_AD_ACCOUNT_ID.removeprefix("act_")


def _pedir(metodo, caminho, params=None, dados=None):
    url = caminho if caminho.startswith("https://") else f"https://graph.facebook.com/{settings.META_ADS_API_VERSION}/{caminho}"
    try:
        r = requests.request(metodo, url, params=params, data=dados, timeout=45,
                             headers={"Authorization": f"Bearer {settings.META_ADS_TOKEN}"})
        corpo = r.json()
    except (requests.RequestException, ValueError) as e:
        raise ErroAnuncios(f"Sem resposta da Meta ({type(e).__name__}).") from e
    if r.status_code >= 400 or "error" in corpo:
        erro = corpo.get("error") or {}
        raise ErroAnuncios(str(erro.get("error_user_msg") or erro.get("message") or f"Erro {r.status_code} da Meta")[:300])
    return corpo


def _todas(caminho, params):
    corpo = _pedir("GET", caminho, params=params)
    for _ in range(100):
        yield from corpo.get("data", [])
        proxima = (corpo.get("paging") or {}).get("next")
        if not proxima:
            return
        if not proxima.startswith("https://graph.facebook.com/"):
            raise ErroAnuncios("Endereço de página inesperado na resposta da Meta.")
        corpo = _pedir("GET", proxima)


def _reais(centavos):
    return Decimal(centavos) / 100 if centavos not in (None, "", "0", 0) else None


def _acao(acoes, *tipos):
    valores = {a.get("action_type"): a.get("value") for a in acoes or []}
    for t in tipos:
        if t in valores:
            return int(float(valores[t]))
    return 0


# ---------------------------------------------------------------- leitura
def sincronizar(dias=DIAS_SINCRONIA):
    """Traz os anúncios e o gasto por dia. Devolve (anúncios, linhas de gasto)."""
    if not configurado():
        raise ErroAnuncios("Falta META_ADS_TOKEN ou META_AD_ACCOUNT_ID no .env.")
    cfg = ConfigAnuncios.obter()
    hoje = timezone.localdate()
    desde = min(hoje - timedelta(days=dias - 1), hoje.replace(day=1))
    try:
        anuncios = list(_todas(f"{_conta()}/ads", {
            "fields": "id,name,status,effective_status,adset{id,name,status,daily_budget},campaign{id,name,status,daily_budget}",
            "limit": 200}))
        linhas = list(_todas(f"{_conta()}/insights", {
            "level": "ad", "time_increment": 1, "limit": 500,
            "fields": "ad_id,ad_name,adset_id,adset_name,campaign_id,campaign_name,spend,impressions,inline_link_clicks,actions",
            "time_range": json.dumps({"since": desde.isoformat(), "until": hoje.isoformat()})}))
    except ErroAnuncios as e:
        cfg.erro = str(e)
        cfg.save(update_fields=["erro"])
        raise
    with transaction.atomic():
        for a in anuncios:
            conj, camp = a.get("adset") or {}, a.get("campaign") or {}
            AnuncioMeta.objects.update_or_create(ad_id=a["id"], defaults={
                "nome": a.get("name", "")[:200], "status": a.get("status", ""), "situacao": a.get("effective_status", ""),
                "conjunto_id": conj.get("id", ""), "conjunto": conj.get("name", "")[:200], "conjunto_status": conj.get("status", ""),
                "conjunto_verba": _reais(conj.get("daily_budget")),
                "campanha_id": camp.get("id", ""), "campanha": camp.get("name", "")[:200], "campanha_status": camp.get("status", ""),
                "campanha_verba": _reais(camp.get("daily_budget"))})
        AnuncioMeta.objects.exclude(ad_id__in=[a["id"] for a in anuncios]).update(status="REMOVIDO", situacao="REMOVIDO",
                                                                                  conjunto_status="", campanha_status="")
        GastoDiario.objects.filter(dia__gte=desde).delete()
        GastoDiario.objects.bulk_create([GastoDiario(
            ad_id=l["ad_id"], dia=date.fromisoformat(l["date_start"]), gasto=Decimal(l.get("spend") or "0"),
            impressoes=int(l.get("impressions") or 0), cliques=int(l.get("inline_link_clicks") or 0),
            leads_meta=_acao(l.get("actions"), "lead", "offsite_conversion.fb_pixel_lead"),
            conversas=_acao(l.get("actions"), "onsite_conversion.messaging_conversation_started_7d")) for l in linhas])
        for l in linhas:      # anúncio já apagado continua com nome nas contas antigas
            AnuncioMeta.objects.get_or_create(ad_id=l["ad_id"], defaults={
                "nome": l.get("ad_name", "")[:200], "status": "REMOVIDO", "situacao": "REMOVIDO",
                "conjunto_id": l.get("adset_id", ""), "conjunto": l.get("adset_name", "")[:200],
                "campanha_id": l.get("campaign_id", ""), "campanha": l.get("campaign_name", "")[:200]})
        _atualizar_investimento(desde)
        cfg.ultima_sync, cfg.erro = timezone.now(), ""
        cfg.save(update_fields=["ultima_sync", "erro"])
    return len(anuncios), len(linhas)


def _atualizar_investimento(desde):
    """O painel de resultados passa a usar o gasto real (só nos meses inteiramente lidos)."""
    mes = desde if desde.day == 1 else (desde.replace(day=28) + timedelta(days=4)).replace(day=1)
    hoje = timezone.localdate()
    while mes <= hoje:
        total = GastoDiario.objects.filter(dia__year=mes.year, dia__month=mes.month).aggregate(t=Sum("gasto"))["t"]
        if total:
            Investimento.objects.update_or_create(mes=mes, defaults={"valor": total})
        mes = (mes.replace(day=28) + timedelta(days=4)).replace(day=1)


def sincronizar_se_vencido(agora=None):
    """Chamado pelo worker. Uma falha só volta a ser tentada depois do intervalo."""
    if not configurado():
        return False
    agora = agora or timezone.now()
    cfg = ConfigAnuncios.obter()
    if cfg.ultima_tentativa and agora - cfg.ultima_tentativa < INTERVALO_SINCRONIA:
        return False
    ConfigAnuncios.objects.filter(pk=cfg.pk).update(ultima_tentativa=agora)
    try:
        sincronizar()
    except ErroAnuncios as e:
        log.warning("anúncios: %s", e)
        return False
    return True


# ---------------------------------------------------------------- verba
def teto_diario():
    return (ConfigAnuncios.obter().verba_mensal / DIAS_NO_MES).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def verbas_ativas(extra_campanha=None, extra_conjunto=None, troca=None):
    """Soma das verbas diárias do que está ligado. Verba na campanha vale no lugar da dos conjuntos.
    `extra_*` conta como se já estivesse ligado; `troca` = (id, nova_verba)."""
    campanhas, conjuntos = {}, {}
    for a in AnuncioMeta.objects.all():
        camp_ligada = a.campanha_status == "ACTIVE" or a.campanha_id == extra_campanha
        if not camp_ligada:
            continue
        if a.campanha_verba:
            campanhas[a.campanha_id] = a.campanha_verba
        elif a.conjunto_verba and (a.conjunto_status == "ACTIVE" or a.conjunto_id == extra_conjunto):
            conjuntos[a.conjunto_id] = a.conjunto_verba
    if troca:
        for grupo in (campanhas, conjuntos):
            if troca[0] in grupo:
                grupo[troca[0]] = troca[1]
    return sum(campanhas.values(), Decimal(0)) + sum(conjuntos.values(), Decimal(0))


# ---------------------------------------------------------------- comandos (só com clique do gestor)
NIVEIS = {"anuncio": ("ad_id", "nome", "status"), "conjunto": ("conjunto_id", "conjunto", "conjunto_status"),
          "campanha": ("campanha_id", "campanha", "campanha_status")}


def _linhas(nivel, alvo):
    if nivel not in NIVEIS:
        raise ErroAnuncios("Item desconhecido.")
    qs = AnuncioMeta.objects.filter(**{NIVEIS[nivel][0]: alvo}).exclude(status="REMOVIDO")
    if not alvo or not qs.exists():
        raise ErroAnuncios("Item não encontrado. Atualize a lista.")
    return qs


def _exigir_comandos():
    if not settings.META_ADS_COMANDOS:
        raise ErroAnuncios("Os comandos estão desligados: faça a mudança no Gerenciador de Anúncios da Meta.")


def mudar_status(nivel, alvo, ligar, usuario=None):
    _exigir_comandos()
    qs = _linhas(nivel, alvo)
    _, campo_nome, campo_status = NIVEIS[nivel]
    if ligar and nivel != "anuncio":
        depois = verbas_ativas(**{f"extra_{nivel}": alvo})
        if depois > teto_diario() and depois > verbas_ativas():
            raise ErroAnuncios(f"Ligar isto levaria a verba diária a R$ {depois}, acima do teto de R$ {teto_diario()}.")
    novo = "ACTIVE" if ligar else "PAUSED"
    nome = getattr(qs.first(), campo_nome)
    _pedir("POST", alvo, dados={"status": novo})
    qs.update(**{campo_status: novo}, **({"situacao": novo} if nivel == "anuncio" else {}))
    AcaoAnuncio.objects.create(usuario=usuario, texto=f"{'Ligou' if ligar else 'Pausou'} {nivel} “{nome}”"[:300])


def mudar_verba(nivel, alvo, valor, usuario=None):
    _exigir_comandos()
    if nivel == "anuncio":
        raise ErroAnuncios("A verba fica no conjunto ou na campanha.")
    qs = _linhas(nivel, alvo)
    campo = f"{nivel}_verba"
    atual = getattr(qs.first(), campo)
    if not atual:
        raise ErroAnuncios("Este item não tem verba diária própria.")
    if valor is None or valor < 6:
        raise ErroAnuncios("Verba diária mínima: R$ 6.")
    depois = verbas_ativas(troca=(alvo, valor))
    if valor > atual and depois > teto_diario():
        raise ErroAnuncios(f"A verba diária total iria a R$ {depois}, acima do teto de R$ {teto_diario()}.")
    nome = getattr(qs.first(), NIVEIS[nivel][1])
    _pedir("POST", alvo, dados={"daily_budget": int(valor * 100)})
    qs.update(**{campo: valor})
    AcaoAnuncio.objects.create(usuario=usuario, texto=f"Verba de {nivel} “{nome}”: R$ {atual} → R$ {valor} por dia"[:300])


# ---------------------------------------------------------------- resultados
def _casar(leads, anuncios):
    """{lead.pk: ad_id}. Procura o ID do anúncio no lead; sem ele, o nome (utm_content), desempatando pela campanha."""
    ids = {a.ad_id for a in anuncios}
    por_nome = defaultdict(list)
    for a in anuncios:
        por_nome[a.nome.strip().lower()].append(a)
    out = {}
    for l in leads:
        direto = next((v for v in (l.anuncio_id, l.utm_term, l.utm_content) if v and v in ids), None)
        if direto:
            out[l.pk] = direto
            continue
        iguais = por_nome.get(l.utm_content.strip().lower()) if l.utm_content else None
        if iguais:
            mesma = [a for a in iguais if a.campanha.strip().lower() == l.utm_campaign.strip().lower()]
            out[l.pk] = (mesma or iguais)[0].ad_id
    return out


def _somar(linha, lead, nivel_alcancado, ordem):
    linha["leads"] += 1
    linha["qualificados"] += nivel_alcancado >= ordem["qualificado"]
    linha["visitas"] += nivel_alcancado >= ordem["visita"]
    if lead.etapa == Lead.Etapa.VENDIDO:
        linha["vendas"] += 1
        linha["receita"] += lead.valor_venda or 0


def _zerado():
    return {"gasto": Decimal(0), "impressoes": 0, "cliques": 0, "leads_meta": 0, "conversas": 0,
            "leads": 0, "qualificados": 0, "visitas": 0, "vendas": 0, "receita": Decimal(0)}


def _custos(l):
    div = lambda n: (l["gasto"] / n).quantize(Decimal("0.01")) if n and l["gasto"] else None  # noqa: E731
    l.update(custo_lead=div(l["leads"]), custo_qualificado=div(l["qualificados"]), custo_visita=div(l["visitas"]),
             custo_venda=div(l["vendas"]), ctr=round(100 * l["cliques"] / l["impressoes"], 2) if l["impressoes"] else None)
    return l


def resultados(de, ate):
    """Uma linha por anúncio no período, mais o total e os leads de anúncio que não deu para ligar a um anúncio."""
    from .views_painel import etapas_alcancadas          # evita import circular
    ordem = {e.value: i for i, e in enumerate(Lead.FUNIL)}
    anuncios = list(AnuncioMeta.objects.all())
    todos = Lead.objects.filter(criado_em__date__gte=de, criado_em__date__lte=ate)
    leads = [l for l in todos if l.origem == Lead.Origem.META_LP or l.anuncio_wa_em]
    alc, casados = etapas_alcancadas(leads), _casar(leads, anuncios)
    gastos = {g["ad_id"]: g for g in GastoDiario.objects.filter(dia__gte=de, dia__lte=ate).values("ad_id").annotate(
        gasto_t=Sum("gasto"), imp=Sum("impressoes"), cli=Sum("cliques"), lm=Sum("leads_meta"), conv=Sum("conversas"))}
    linhas = {}
    for a in anuncios:
        l = _zerado()
        g = gastos.get(a.ad_id)
        if g:
            l.update(gasto=g["gasto_t"], impressoes=g["imp"], cliques=g["cli"], leads_meta=g["lm"], conversas=g["conv"])
        l.update(anuncio=a, veiculos=set())
        linhas[a.ad_id] = l
    total, sem_anuncio = _zerado(), _zerado()
    for lead in leads:
        ad = casados.get(lead.pk)
        _somar(total, lead, alc[lead.pk], ordem)
        _somar(linhas[ad] if ad else sem_anuncio, lead, alc[lead.pk], ordem)
        if ad and lead.veiculo_id:
            linhas[ad]["veiculos"].add(lead.veiculo_id)
    visiveis = [l for l in linhas.values() if l["gasto"] or l["leads"] or l["anuncio"].situacao == "ACTIVE"]
    for l in visiveis:
        for k in ("gasto", "impressoes", "cliques", "leads_meta", "conversas"):
            total[k] += l[k]
        _custos(l)
    visiveis.sort(key=lambda l: (-l["vendas"], -l["qualificados"], -l["leads"], -l["gasto"]))
    return visiveis, _custos(total), sem_anuncio


def _sem_o_carro(nome, em_loja):
    """Nome do tipo "AD - SPIN 24": há carro desse modelo e ano no estoque? Só responde True se tiver certeza do padrão."""
    import re
    m = re.search(r"\b([a-z0-9-]{3,}|\d{3})\s+(\d{2})\s*$", utils.sem_acento(nome).lower())
    if not m:
        return False
    modelo, ano = m.group(1), "20" + m.group(2)
    return not any(modelo in texto and ano in anos for texto, anos in em_loja)


def alertas(linhas):
    """Frases curtas do que olhar. Nada é feito sozinho."""
    out = []
    estoque = list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA))
    em_loja = [(utils.sem_acento(f"{v.marca} {v.modelo} {v.versao}").lower(), str(v.ano)) for v in estoque]
    ids_em_loja = {v.pk for v in estoque}
    for l in linhas:
        a = l["anuncio"]
        if a.situacao != "ACTIVE":
            continue
        vendidos = l["veiculos"] and not l["veiculos"] & ids_em_loja
        if vendidos or (em_loja and _sem_o_carro(a.nome, em_loja)):
            out.append(("erro", f"“{a.nome}”: o carro parece não estar mais no estoque. Confira e pause."))
        if l["gasto"] >= GASTO_SEM_LEAD and not l["leads"]:
            out.append(("aviso", f"“{a.nome}”: gastou R$ {l['gasto']} no período sem nenhum lead no CRM."))
        if l["impressoes"] >= IMPRESSOES_MINIMAS and l["ctr"] is not None and l["ctr"] < CTR_FRACO:
            out.append(("aviso", f"“{a.nome}”: pouca gente clica ({l['ctr']}%). Troque o começo do vídeo ou o criativo."))
    if verbas_ativas() > teto_diario() * Decimal("1.01"):
        out.append(("erro", f"As verbas ligadas somam R$ {verbas_ativas()} por dia; o teto é R$ {teto_diario()}."))
    return out


GASTO_PARA_DECIDIR = Decimal("30")      # abaixo disso o anúncio ainda não tem dado para uma decisão


def _mediana(valores):
    v = sorted(valores)
    return v[len(v) // 2] if v else None


def recomendacoes(linhas):
    """Sugestões para fazer à mão no Gerenciador da Meta: [(tipo, anuncio, motivo)], tipos: pausar, escalar, criativo, aguardar.
    Compara cada anúncio no ar com a mediana dos outros (custo por visita; sem visitas, por conversa ou lead)."""
    ativos = [l for l in linhas if l["anuncio"].situacao == "ACTIVE"]
    conversas = lambda l: l["gasto"] / (l["conversas"] or l["leads"]) if (l["conversas"] or l["leads"]) and l["gasto"] else None   # noqa: E731
    med_visita = _mediana([l["custo_visita"] for l in ativos if l["custo_visita"] and l["gasto"] >= GASTO_PARA_DECIDIR])
    med_conversa = _mediana([conversas(l) for l in ativos if conversas(l) and l["gasto"] >= GASTO_PARA_DECIDIR])
    out = []
    for l in ativos:
        a, g = l["anuncio"], l["gasto"]
        nome = f"“{a.nome}”"
        if g < GASTO_PARA_DECIDIR:
            out.append(("aguardar", a, f"{nome}: gastou só R$ {g:.2f}. Espere chegar a R$ {GASTO_PARA_DECIDIR} antes de decidir."))
            continue
        if not l["leads"] and not l["conversas"]:
            out.append(("pausar", a, f"{nome}: R$ {g:.2f} gastos e nenhuma conversa ou lead. Pausar."))
        elif med_visita and l["custo_visita"] and l["custo_visita"] > 2 * med_visita:
            out.append(("pausar", a, f"{nome}: cada visita custa R$ {l['custo_visita']}, mais que o dobro da mediana (R$ {med_visita}). Pausar ou trocar o começo do vídeo."))
        elif l["leads"] >= 3 and not l["visitas"] and g >= 2 * GASTO_PARA_DECIDIR:
            out.append(("criativo", a, f"{nome}: {l['leads']} leads e nenhuma visita (R$ {g:.2f}). Atrai curioso: reforce preço e condição no anúncio."))
        elif med_visita and l["custo_visita"] and l["custo_visita"] <= Decimal("0.7") * med_visita and l["visitas"] >= 2:
            out.append(("escalar", a, f"{nome}: visita a R$ {l['custo_visita']} (mediana R$ {med_visita}). Subir a verba em até 20%, respeitando o teto."))
        elif med_conversa and conversas(l) and conversas(l) > 2 * med_conversa:
            out.append(("pausar", a, f"{nome}: conversa a R$ {conversas(l):.2f}, mais que o dobro da mediana (R$ {med_conversa:.2f})."))
        elif l["ctr"] is not None and l["impressoes"] >= IMPRESSOES_MINIMAS and l["ctr"] < CTR_FRACO:
            out.append(("criativo", a, f"{nome}: CTR de {l['ctr']}%. Troque o começo do vídeo."))
    ordem = {"pausar": 0, "criativo": 1, "escalar": 2, "aguardar": 3}
    return sorted(out, key=lambda x: ordem[x[0]])


def ritmo_do_mes():
    hoje = timezone.localdate()
    gasto = GastoDiario.objects.filter(dia__year=hoje.year, dia__month=hoje.month).aggregate(t=Sum("gasto"))["t"] or Decimal(0)
    dias = calendar.monthrange(hoje.year, hoje.month)[1]
    verba = ConfigAnuncios.obter().verba_mensal
    return {"gasto": gasto, "verba": verba, "pct": min(100, round(100 * gasto / verba)) if verba else 0,
            "previsto": (gasto / hoje.day * dias).quantize(Decimal("0.01")), "teto_diario": teto_diario(),
            "ligado_por_dia": verbas_ativas()}


def projecao():
    """Quanto a verba do mês tende a render, pelo que aconteceu nos últimos 30 dias. None sem dado para isso."""
    hoje = timezone.localdate()
    _, total, _ = resultados(hoje - timedelta(days=29), hoje)
    if not total["gasto"] or not total["leads"]:
        return None
    verba = ConfigAnuncios.obter().verba_mensal
    leads = verba / (total["gasto"] / total["leads"])
    parte = lambda n: round(float(leads) * n / total["leads"], 1) if n else None  # noqa: E731
    return {"base_leads": total["leads"], "custo_lead": total["custo_lead"], "leads": round(float(leads)),
            "qualificados": parte(total["qualificados"]), "visitas": parte(total["visitas"]), "vendas": parte(total["vendas"]),
            "poucos_dados": total["leads"] < 30}
