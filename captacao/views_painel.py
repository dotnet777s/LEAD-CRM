"""Painel de resultados: leads, funil, tempo de resposta, rankings, perdas e custos."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import Count
from django.http import HttpResponseForbidden, HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from catalogo.models import Veiculo

from .utils import parse_valor
from .models import Historico, Investimento, Lead
from .views import eh_gestor, leads_visiveis

ETAPAS_FUNIL = [("leads", "Leads", None), ("qualificados", "Qualificados", Lead.Etapa.QUALIFICADO),
                ("visitas", "Visitas agendadas", Lead.Etapa.VISITA), ("compareceram", "Compareceram", Lead.Etapa.COMPARECEU),
                ("vendas", "Vendas", Lead.Etapa.VENDIDO)]


def _data(txt):
    try:
        return datetime.strptime(txt or "", "%Y-%m-%d").date()
    except ValueError:
        return None


def intervalo(params):
    hoje = timezone.localdate()
    p = params.get("periodo") or "mes"
    if p == "hoje":
        return p, hoje, hoje
    if p == "7d":
        return p, hoje - timedelta(days=6), hoje
    if p == "30d":
        return p, hoje - timedelta(days=29), hoje
    if p == "custom":
        de, ate = _data(params.get("de")), _data(params.get("ate"))
        if de and ate:
            return p, min(de, ate), max(de, ate)
    return "mes", hoje.replace(day=1), hoje


def etapas_alcancadas(leads):
    """{lead_id: índice mais alto do funil que o lead já alcançou} (usa o histórico, não só a etapa atual)."""
    ordem = {e.value: i for i, e in enumerate(Lead.FUNIL)}
    melhor = {l.pk: ordem.get(l.etapa, 0) for l in leads}
    ids = list(melhor)
    for lid, para in Historico.objects.filter(lead_id__in=ids, tipo=Historico.Tipo.ETAPA).values_list("lead_id", "para_etapa"):
        melhor[lid] = max(melhor[lid], ordem.get(para, 0))
    return melhor


def contar_funil(leads):
    alc = etapas_alcancadas(leads)
    ordem = {e.value: i for i, e in enumerate(Lead.FUNIL)}
    saida = []
    for chave, nome, etapa in ETAPAS_FUNIL:
        minimo = ordem[etapa.value] if etapa else 0
        saida.append({"chave": chave, "nome": nome, "n": sum(1 for v in alc.values() if v >= minimo)})
    anterior = None
    for linha in saida:
        linha["taxa"] = round(100 * linha["n"] / anterior, 1) if anterior else None
        anterior = linha["n"] or None
    topo = saida[0]["n"] or 1
    for linha in saida:
        linha["largura"] = max(4, round(100 * linha["n"] / topo)) if saida[0]["n"] else 0
    return saida, alc


class PainelView(LoginRequiredMixin, TemplateView):
    template_name = "captacao/painel.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        g = self.request.GET
        periodo, de, ate = intervalo(g)
        base = leads_visiveis(self.request.user).filter(origem=Lead.Origem.META_LP)
        if g.get("carro", "").isdigit():
            base = base.filter(veiculo_id=int(g["carro"]))
        if g.get("anuncio"):
            base = base.filter(utm_content=g["anuncio"])
        leads = list(base.filter(criado_em__date__gte=de, criado_em__date__lte=ate))

        # leads por dia e classe
        por_dia = defaultdict(Counter)
        for l in leads:
            por_dia[timezone.localtime(l.criado_em).date()][l.classe] += 1
        dias, d = [], de
        while d <= ate and len(dias) < 120:
            c = por_dia.get(d, Counter())
            dias.append({"dia": d, "A": c["A"], "B": c["B"], "C": c["C"], "total": sum(c.values())})
            d += timedelta(days=1)
        maximo = max([x["total"] for x in dias] + [1])
        for x in dias:
            x["h"] = round(100 * x["total"] / maximo)
        por_classe = Counter(l.classe for l in leads)

        funil, alc = contar_funil(leads)
        ordem = {e.value: i for i, e in enumerate(Lead.FUNIL)}

        # tempo de primeira resposta
        resp = [(l.primeira_resposta_em - l.criado_em).total_seconds() for l in leads if l.primeira_resposta_em]
        media_min = round(sum(resp) / len(resp) / 60, 1) if resp else None
        ate5 = sum(1 for s in resp if s <= 300)
        pct5 = round(100 * ate5 / len(leads)) if leads else None

        # rankings
        def ranking(chave_fn, nome_fn):
            grupos = defaultdict(lambda: {"leads": 0, "qualificados": 0, "vendas": 0})
            for l in leads:
                k = chave_fn(l)
                grupos[k]["leads"] += 1
                grupos[k]["qualificados"] += alc[l.pk] >= ordem["qualificado"]
                grupos[k]["vendas"] += l.etapa == Lead.Etapa.VENDIDO
            linhas = [{"nome": nome_fn(k), **v} for k, v in grupos.items()]
            return sorted(linhas, key=lambda x: (-x["vendas"], -x["qualificados"], -x["leads"]))[:10]

        anuncios = ranking(lambda l: l.utm_content or "", lambda k: k or "(sem anúncio)")
        carros = ranking(lambda l: l.carro_texto.split(" · ")[0] or "(sem carro)", lambda k: k)
        perdas = Counter(l.get_motivo_perda_display() for l in leads if l.etapa == Lead.Etapa.PERDIDO)

        # custos: usa o mês de 'ate' (a verba é mensal), com os mesmos filtros de carro/anúncio
        mes = ate.replace(day=1)
        inv = Investimento.objects.filter(mes=mes).first()
        leads_mes = list(base.filter(criado_em__date__gte=mes, criado_em__date__lte=ate))
        alc_mes = etapas_alcancadas(leads_mes)
        n_l, n_q = len(leads_mes), sum(1 for v in alc_mes.values() if v >= ordem["qualificado"])
        n_v = sum(1 for l in leads_mes if l.etapa == Lead.Etapa.VENDIDO)
        custo = lambda n: round(inv.valor / n, 2) if inv and n else None  # noqa: E731

        ctx.update(
            periodo=periodo, de=de, ate=ate, dias=dias, por_classe=por_classe, total=len(leads), funil=funil,
            media_min=media_min, pct5=pct5, anuncios=anuncios, carros=carros, perdas=perdas.most_common(),
            mes=mes, investimento=inv, custo_lead=custo(n_l), custo_qualificado=custo(n_q), custo_venda=custo(n_v),
            n_mes=(n_l, n_q, n_v), gestor=eh_gestor(self.request.user),
            veiculos=Veiculo.objects.filter(pk__in=base.values_list("veiculo_id", flat=True)).order_by("marca", "modelo"),
            lista_anuncios=sorted(set(base.exclude(utm_content="").values_list("utm_content", flat=True))),
            sel_carro=g.get("carro", ""), sel_anuncio=g.get("anuncio", ""),
            periodos=[("hoje", "Hoje"), ("7d", "7 dias"), ("30d", "30 dias"), ("mes", "Este mês"), ("custom", "Datas")],
            receita=sum((l.valor_venda or Decimal(0)) for l in leads if l.etapa == Lead.Etapa.VENDIDO))
        return ctx


class InvestimentoView(LoginRequiredMixin, View):
    def post(self, request):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        mes = _data(request.POST.get("mes"))
        valor = parse_valor(request.POST.get("valor", ""))
        if mes and valor is not None and valor >= 0:
            Investimento.objects.update_or_create(mes=mes.replace(day=1), defaults={"valor": valor})
        return HttpResponseRedirect(request.META.get("HTTP_REFERER") or reverse("captacao:painel"))


VIDEO_EXT = (".mp4", ".mov", ".webm")


ORDENS_CARROS = {"recentes": "Mais recentes", "menor": "Menor preço", "maior": "Maior preço", "leads": "Mais leads", "parados": "Mais tempo no estoque", "semfoto": "Sem foto primeiro"}


def _dias_no_estoque(v, agora):
    ref = v.cadastrado_em or v.atualizado_em
    return (agora - ref).days if ref else None


class CarrosView(LoginRequiredMixin, TemplateView):
    """Carros em loja: vitrine com foto, preço, leads e atalhos; é a base do 'workspace' de cada carro."""
    template_name = "captacao/carros.html"

    def get_context_data(self, **kw):
        from django.conf import settings
        from django.db.models import Max
        from catalogo import fonte
        from . import fotos as fotos_mod, utils
        ctx = super().get_context_data(**kw)
        g = self.request.GET
        q = (g.get("q") or "").strip().lower()
        marca, ordem, visao = g.get("marca", ""), g.get("ordem", "recentes"), g.get("v", "grade")
        agora = timezone.now()
        n_fotos = fotos_mod.contagem_por_veiculo()
        leads = dict(Lead.objects.filter(veiculo_id__isnull=False).values_list("veiculo_id").annotate(n=Count("id")))
        todos = list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA))
        capas = fotos_mod.capas([v.pk for v in todos])
        carros = []
        for v in todos:
            texto = f"{v.marca} {v.modelo} {v.versao} {v.ano} {v.placa} {v.cor}".lower()
            if q and q not in texto and q.replace("-", "") not in v.placa.lower():
                continue
            if marca and v.marca_fmt != marca:
                continue
            caminho = reverse("captacao:captura", args=[v.pk, utils.slug_veiculo(v)])
            carros.append({"v": v, "url": settings.SITE_URL + caminho, "caminho": caminho, "leads": leads.get(v.pk, 0), "fotos": n_fotos[v.pk],
                           "capa": capas.get(v.pk), "preco": utils.preco_brl(v.valor_venda), "dias": _dias_no_estoque(v, agora),
                           "detalhe": reverse("captacao:carro", args=[v.pk])})
        chave = {"menor": lambda c: (c["v"].valor_venda is None, c["v"].valor_venda or 0), "maior": lambda c: -(c["v"].valor_venda or 0),
                 "leads": lambda c: -c["leads"], "parados": lambda c: -(c["dias"] or 0), "semfoto": lambda c: (c["fotos"] > 0, c["v"].marca),
                 "recentes": lambda c: -(c["v"].cadastrado_em.timestamp() if c["v"].cadastrado_em else 0)}.get(ordem)
        if chave:
            carros.sort(key=chave)
        precos = [v.valor_venda for v in todos if v.valor_venda]
        ctx.update(
            carros=carros, q=q, marca=marca, ordem=ordem, visao=visao if visao in ("grade", "lista") else "grade", ordens=ORDENS_CARROS,
            marcas=sorted({v.marca_fmt for v in todos}), n_total=len(todos), n_sem_foto=sum(1 for v in todos if not n_fotos[v.pk]),
            n_parados=sum(1 for v in todos if (_dias_no_estoque(v, agora) or 0) > 45), preco_medio=utils.preco_brl(sum(precos) / len(precos)) if precos else "—",
            n_leads=sum(leads.get(v.pk, 0) for v in todos),
            ultima_sync=Veiculo.objects.aggregate(m=Max("sincronizado_em"))["m"], msg=g.get("msg", ""), erro=g.get("erro", ""),
            fonte_ok=fonte.configurada(), integrada=fonte.integrada(),
            intervalo_min=max(1, fonte.intervalo_seg() // 60), utm="utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.name}}")
        return ctx


class CarroDetalheView(LoginRequiredMixin, TemplateView):
    """Workspace do carro: dados, galeria, links, leads e (em breve) o conteúdo produzido no estúdio."""
    template_name = "captacao/carro_detalhe.html"

    def dispatch(self, request, *a, **kw):
        from .views_video import _com_cookie  # o navegador precisa do cookie do Studio para ver capas e vídeos
        resp = super().dispatch(request, *a, **kw)
        return _com_cookie(resp) if request.user.is_authenticated else resp

    def get_context_data(self, pk, **kw):
        from django.conf import settings
        from django.shortcuts import get_object_or_404
        from . import fotos as fotos_mod, utils
        ctx = super().get_context_data(**kw)
        from catalogo import fonte
        v = get_object_or_404(Veiculo, pk=pk)
        galeria, _ = fotos_mod.midia_do_veiculo(pk)
        extra = v.extra or {}
        nomes = {"site": "Site", "olx": "OLX", "mobiauto": "Mobiauto", "napista": "NaPista", "marketplace": "Marketplace",
                 "shopping": "Shopping"}
        ctx.update(integrada=fonte.integrada(), extra=extra,
                   anuncios=[(nomes.get(k, k.title()), u) for k, u in (extra.get("anuncios") or {}).items()],
                   fipe=utils.preco_brl(v.fipe) if v.fipe else "", itens=v.itens_serie or [],
                   preco_site=utils.preco_brl(Decimal(extra["preco_site"])) if extra.get("preco_site") else "",
                   entrada=date.fromisoformat(extra["data_entrada"]) if extra.get("data_entrada") else None)
        caminho = reverse("captacao:captura", args=[v.pk, utils.slug_veiculo(v)])
        ctx.update(
            v=v, galeria=galeria, url=settings.SITE_URL + caminho, caminho=caminho, preco=utils.preco_brl(v.valor_venda),
            utm="utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.name}}",
            leads=leads_visiveis(self.request.user).filter(veiculo_id=pk).order_by("-criado_em")[:30],
            dias=_dias_no_estoque(v, timezone.now()), opcionais=[o for o in (v.opcionais or []) if o],
            parcela=utils.preco_brl(utils.parcela_estimada(v.valor_venda, settings.FINANCIAMENTO_ENTRADA_PCT, settings.FINANCIAMENTO_PARCELAS,
                                                            settings.FINANCIAMENTO_TAXA_AM)[0] or 0) if v.valor_venda else "")
        return ctx


class MidiasView(LoginRequiredMixin, TemplateView):
    """Mídias do carro no estoque, fotos e vídeos separados (só leitura; vêm do portal do estoque)."""
    template_name = "captacao/_midias.html"

    def get_context_data(self, pk, **kw):
        from django.shortcuts import get_object_or_404
        from . import fotos as fotos_mod
        ctx = super().get_context_data(**kw)
        v = get_object_or_404(Veiculo, pk=pk)
        lista, videos = fotos_mod.midia_do_veiculo(pk)
        aba = self.request.GET.get("aba", "")
        ctx.update(v=v, aba=aba, fotos=lista, marcado=v.possui_fotos, videos=videos)
        return ctx


ROTULO_ETAPA = {"view": "Abriu a página", "comecou": "Começou o formulário", "q_pagamento": "Respondeu o pagamento",
                "q_prazo": "Respondeu o prazo", "contato": "Deixou nome e WhatsApp (virou lead)",
                "q_troca": "Respondeu a troca (opcional)", "q_entrada": "Respondeu a entrada (opcional)",
                "enviou": "Terminou o formulário"}
# Ordem atual: pagamento -> prazo -> contato (o lead já existe) -> passo opcional (troca e entrada) -> enviar.
ETAPAS_PRINCIPAIS = ["view", "comecou", "q_pagamento", "q_prazo", "contato", "enviou"]
OPCIONAIS = ["q_troca", "q_entrada"]
DICA_VAZAMENTO = {
    "comecou": "A maioria vê a página e nem toca no formulário. Revise o que vem antes dele: foto principal, preço, botões e o quanto o formulário aparece sem rolar.",
    "q_pagamento": "Começam o formulário e não respondem a primeira pergunta. Veja se as opções estão claras e se a pergunta aparece logo ao abrir.",
    "q_prazo": "Respondem o pagamento e param na pergunta de prazo. Considere deixar essa pergunta mais simples.",
    "contato": "Respondem as duas perguntas e travam ao pedir nome e WhatsApp. Reforce a promessa de simulação sem compromisso e a garantia junto ao botão, e confira se o campo de WhatsApp funciona bem no celular.",
    "enviou": "Deixam o contato (já são leads) e não terminam o último passo, que é opcional. Eles ficam na coluna Requalificar: o SDR deve chamar no WhatsApp.",
}


def _p_valor(n1, c1, n2, c2):
    """Teste z de duas proporções (conversão de A contra B). Devolve (z, p) ou (None, None) se não der para calcular."""
    import math
    if n1 < 1 or n2 < 1:
        return None, None
    p1, p2, p = c1 / n1, c2 / n2, (c1 + c2) / (n1 + n2)
    erro = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if erro == 0:
        return None, None
    z = (p1 - p2) / erro
    return z, math.erfc(abs(z) / math.sqrt(2))


def _contar(eventos):
    """{etapa: pessoas}. Com cookies conta visitantes únicos (sid); sem cookies não há como deduplicar: conta visitas."""
    unicos, anonimos = defaultdict(set), Counter()
    for etapa, sid, consent in eventos:
        if consent and sid:
            unicos[etapa].add(sid)
        else:
            anonimos[etapa] += 1
    return {e: len(unicos[e]) + anonimos[e] for e in ROTULO_ETAPA}


def _pct(n, total, casas=1):
    return round(100 * n / total, casas) if total else None


class FunilFormView(LoginRequiredMixin, TemplateView):
    """Dashboard do formulário da página de captura: onde as pessoas desistem, o que fazer e qual variante (A/B) converte mais."""
    template_name = "captacao/funil_form.html"

    def get_context_data(self, **kw):
        from .models import EventoFunil
        ctx = super().get_context_data(**kw)
        req = self.request
        try:
            dias = int(req.GET.get("dias", 30))
        except ValueError:
            dias = 30
        dias = dias if dias in (7, 14, 30, 90) else 30
        try:
            carro = int(req.GET.get("carro") or 0)
        except ValueError:
            carro = 0
        agora = timezone.now()
        desde = agora - timedelta(days=dias)
        antes = desde - timedelta(days=dias)
        base = EventoFunil.objects.all()
        if carro:
            base = base.filter(veiculo_id=carro)
        todos = list(base.filter(criado_em__gte=antes).values_list("etapa", "sid", "consent", "variante", "veiculo_id", "criado_em"))
        atuais = [e for e in todos if e[5] >= desde]
        anteriores = [e for e in todos if e[5] < desde]

        # ---- funil principal
        cont = _contar([(e[0], e[1], e[2]) for e in atuais])
        visitas = cont["view"]
        linhas, anterior = [], None
        for i, etapa in enumerate(ETAPAS_PRINCIPAIS):
            n = cont[etapa]
            perdeu_n = max(0, (anterior or 0) - n) if i else 0
            linhas.append({"chave": etapa, "nome": ROTULO_ETAPA[etapa], "n": n, "pct": _pct(n, visitas),
                           "perdeu_n": perdeu_n, "perdeu_pct": _pct(perdeu_n, anterior) if i and anterior else None,
                           "largura": round(100 * n / visitas, 1) if visitas else 0})
            anterior = n
        elegiveis = [l for l in linhas[1:] if (l["perdeu_n"] or 0) > 0 and visitas >= 20]
        vazamento = None
        if elegiveis:
            pior = max(elegiveis, key=lambda l: l["perdeu_n"])
            de = linhas[linhas.index(pior) - 1]
            vazamento = {"chave": pior["chave"], "de": de["nome"], "para": pior["nome"], "n": pior["perdeu_n"],
                         "pct": pior["perdeu_pct"], "dica": DICA_VAZAMENTO.get(pior["chave"], "")}
            pior["vazamento"] = True
        laterais = [{"nome": ROTULO_ETAPA[e], "n": cont[e], "pct": _pct(cont[e], cont["contato"])} for e in OPCIONAIS]

        # ---- período anterior (para as setas de comparação)
        cont_ant = _contar([(e[0], e[1], e[2]) for e in anteriores])
        conv, conv_ant = _pct(cont["contato"], visitas), _pct(cont_ant["contato"], cont_ant["view"])        # conversão = virou lead
        termino, termino_ant = _pct(cont["enviou"], cont["contato"]), _pct(cont_ant["enviou"], cont_ant["contato"])

        def delta(atual, ant, pontos=False):
            if atual is None or ant is None:
                return None
            if pontos:
                return round(atual - ant, 1)
            return round(100 * (atual - ant) / ant, 1) if ant else None

        kpis = {"visitas": visitas, "visitas_d": delta(visitas, cont_ant["view"]),
                "conversao": conv, "conversao_d": delta(conv, conv_ant, True), "leads": cont["contato"],
                "termino": termino, "termino_d": delta(termino, termino_ant, True), "enviou": cont["enviou"]}

        # ---- série por dia (duas séries, duas escalas: dois gráficos)
        dia_view, dia_env = Counter(), Counter()
        for etapa, sid, consent, var, vid, criado in atuais:
            d = timezone.localtime(criado).date()
            if etapa == "view":
                dia_view[d] += 1
            elif etapa == "contato":
                dia_env[d] += 1
        hoje = timezone.localdate()
        dias_lista = [hoje - timedelta(days=i) for i in range(dias - 1, -1, -1)]
        serie = {"rotulos": [d.strftime("%d/%m") for d in dias_lista],
                 "visitas": [dia_view[d] for d in dias_lista], "enviados": [dia_env[d] for d in dias_lista]}

        # ---- teste A/B (só quem aceitou os cookies tem variante)
        ab = {}
        for var in ("A", "B"):
            ev = [(e[0], e[1], e[2]) for e in atuais if e[3] == var and e[2] and e[1]]
            c = _contar(ev)
            ab[var] = {"visitas": c["view"], "leads": c["contato"], "enviou": c["enviou"], "c": c,
                       "taxa": _pct(c["contato"], c["view"])}        # o teste compara quem virou lead
        veredito, tom, p = "", "neutro", None
        a, b = ab["A"], ab["B"]
        if min(a["visitas"], b["visitas"]) < 100:
            veredito = "Amostra pequena (menos de 100 visitas por variante): ainda não dá para concluir qual é melhor."
        else:
            z, p = _p_valor(a["visitas"], a["leads"], b["visitas"], b["leads"])
            if p is None:
                veredito = "Sem dados suficientes para comparar."
            elif p < 0.05:
                veredito, tom = f"A variante {'A' if z > 0 else 'B'} converte mais, com diferença estatisticamente confiável (p = {p:.3f}).", "bom"
            else:
                veredito = f"Ainda não há diferença confiável entre A e B (p = {p:.2f}). Continue o teste."
        maior = max(ab["A"]["taxa"] or 0, ab["B"]["taxa"] or 0)       # as barras comparam A com B (a maior ocupa a largura toda)
        for var in ("A", "B"):
            ab[var]["largura"] = round(100 * (ab[var]["taxa"] or 0) / maior, 1) if maior else 0
        for var in ("A", "B"):
            c = ab[var].pop("c")
            ab[var]["retencao"] = [{"nome": ROTULO_ETAPA[e], "pct": _pct(c[e], c["view"])} for e in ETAPAS_PRINCIPAIS]

        # ---- por carro
        por = defaultdict(list)
        for etapa, sid, consent, var, vid, criado in atuais:
            por[vid].append((etapa, sid, consent))
        nomes = {v.pk: v.nome for v in Veiculo.objects.filter(pk__in=[k for k in por if k])}
        incompletos_carro = Counter(Lead.objects.filter(etapa=Lead.Etapa.REQUALIFICAR).values_list("veiculo_id", flat=True))
        carros = []
        for vid, evs in por.items():
            c = _contar(evs)
            carros.append({"nome": nomes.get(vid, f"Carro {vid}"), "pk": vid, "visitas": c["view"], "leads": c["contato"],
                           "enviou": c["enviou"], "conv": _pct(c["contato"], c["view"]), "incompletos": incompletos_carro.get(vid, 0),
                           "alerta": c["view"] >= 20 and c["contato"] == 0})
        carros.sort(key=lambda x: -x["visitas"])

        # ---- leads incompletos agora e por anúncio
        incompletos_qs = Lead.objects.filter(etapa=Lead.Etapa.REQUALIFICAR).order_by("criado_em")
        lista = [{"nome": l.nome, "carro": (l.carro_texto or "").split(" · ")[0], "telefone": l.telefone_formatado,
                  "ha": _ha(agora - l.criado_em), "url": l.whatsapp_requalificar_url, "pk": l.pk} for l in incompletos_qs[:8]]
        anuncios = defaultdict(lambda: {"total": 0, "incompletos": 0})
        for utm, resp in Lead.objects.filter(criado_em__gte=desde).exclude(utm_content="").values_list("utm_content", "respostas"):
            anuncios[utm]["total"] += 1
            anuncios[utm]["incompletos"] += 1 if (resp or {}).get("parcial") else 0
        por_anuncio = sorted(({"nome": k, **v, "pct_inc": _pct(v["incompletos"], v["total"], 0)} for k, v in anuncios.items()),
                             key=lambda x: -x["total"])[:8]
        recuperados = Historico.objects.filter(criado_em__gte=desde, texto__startswith="Terminou o formulário").count()

        ctx.update(
            dias=dias, carro=carro, opcoes_dias=[(7, "7 dias"), (14, "14 dias"), (30, "30 dias"), (90, "90 dias")],
            lista_carros=sorted(({"pk": k, "nome": v} for k, v in nomes.items()), key=lambda x: x["nome"]),
            kpis=kpis, linhas=linhas, laterais=laterais, vazamento=vazamento, poucos_dados=visitas < 30, serie=serie,
            ab=ab, veredito=veredito, veredito_tom=tom, carros=carros[:10], incompletos=incompletos_qs.count(),
            lista_incompletos=lista, por_anuncio=por_anuncio, recuperados=recuperados,
            sem_dados=not todos)
        return ctx


def _ha(delta):
    """'há 12 min', 'há 3 h', 'há 2 dias'."""
    seg = int(delta.total_seconds())
    if seg < 3600:
        return f"há {max(1, seg // 60)} min"
    if seg < 86400:
        return f"há {seg // 3600} h"
    d = seg // 86400
    return "há 1 dia" if d == 1 else f"há {d} dias"


class SincronizarEstoqueView(LoginRequiredMixin, View):
    """Atualiza o estoque agora, direto da fonte (o worker também faz isso sozinho)."""
    def post(self, request):
        from catalogo import fonte
        from .views import eh_gestor
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        try:
            r = fonte.sincronizar()
            fonte.aquecer_capas()
        except fonte.ErroEstoque as e:
            return redirect(f"/carros/?erro={e}")
        if r["retirados"] or r["novos"]:  # o Studio se atualiza na hora (carro que saiu leva o conteúdo junto)
            from . import studio_cliente
            try:
                studio_cliente.chamar("post", "/api/topcrm/sincronizar", timeout=20)
            except studio_cliente.StudioIndisponivel:
                pass  # ele também confere sozinho a cada 5 minutos
        return redirect(f"/carros/?msg=Estoque atualizado: {r['total']} carros ({r['novos']} novos, {r['retirados']} retirados)")
