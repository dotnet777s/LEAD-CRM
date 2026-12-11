"""Studio e Conteúdo dentro do CRM.

- Studio: o que produzir hoje, os carros (takes, roteiro de gravação), os roteiros para imprimir e o editor.
- Conteúdo: o cronograma semanal e as postagens (prontas / já postadas).

O processamento pesado (fila de takes, FFmpeg, IA) roda em segundo plano no serviço do Studio; aqui ficam só as telas.
"""
import json
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from catalogo.models import FotoVeiculo, Veiculo

from . import fotos
from . import studio_cliente as st
from .views_studio import VALIDADE_LOGIN, cookie_studio

DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
ICONE_TIPO = {"oferta": "💰", "curiosidade": "💡", "vitrine": "🚘", "detalhes": "✨", "movimento": "🎞", "dinamica": "🗳", "motivos": "3️⃣", "ficha": "📋", "reels": "🎬"}
OCUPADO = ("preparando", "na fila", "produzindo")
EM_ESTEIRA = ("roteiro", "gravar", "takes_prontos", "editando", "preparando", "na fila", "produzindo", "erro")
TIPOS_BTN = [("oferta", "💰 Oferta rápida"), ("curiosidade", "💡 Você sabia?"), ("vitrine", "🚘 Vitrine"), ("detalhes", "✨ O que você leva"), ("movimento", "🎞 Em movimento")]
ROTULO = {"sugerido": "Sugerido", "roteiro": "Roteiro pronto · aguardando takes", "gravar": "Aguardando takes", "takes_prontos": "Takes prontos", "editando": "Em edição", "preparando": "Montando cenas…", "na fila": "Na fila", "produzindo": "Produzindo…", "pronto": "Pronto", "postado": "Postado", "erro": "Erro"}


def _com_cookie(resp):
    """O navegador precisa do cookie do Studio para abrir vídeos/capas e o editor (o CRM já o autenticou)."""
    if settings.STUDIO_TOKEN:
        resp.set_cookie("studio_login", cookie_studio(), max_age=VALIDADE_LOGIN, httponly=True, samesite="Lax", secure=not settings.DEBUG)
    return resp


class CookieStudio(LoginRequiredMixin):
    def dispatch(self, request, *a, **kw):
        resp = super().dispatch(request, *a, **kw)
        return _com_cookie(resp) if request.user.is_authenticated else resp


def _peca(s):
    """Prepara uma peça para o cartão: links de mídia completos, rótulo, ícone e se está ocupada."""
    st.com_urls(s)
    s["capa_download"] = s["capa_url"].replace("/studio/previa/", "/studio/renders/")
    d = date.fromisoformat(s["data"])
    s.update(ocupado=s["status"] in OCUPADO, reels=s.get("formato") == "reels", icone=ICONE_TIPO.get(s["tipo"], "🎬"),
             rotulo=ROTULO.get(s["status"], s["status"]), dia=f"{DIAS[d.weekday()]} {d.strftime('%d/%m')}", d=d)
    s["editor_url"] = f"/estudio/editor/?carro={s['crm_id']}&peca={s['id']}" if s.get("crm_id") else ""
    return s


def _pecas(de=None, ate=None):
    q = []
    if de:
        q.append(f"de={de}")
    if ate:
        q.append(f"ate={ate}")
    return [_peca(s) for s in st.chamar("GET", "/api/sugestoes" + ("?" + "&".join(q) if q else ""), timeout=60)]


# ---------------------------------------------------------------- Studio · hoje
class EstudioHojeView(LoginRequiredMixin, View):
    """O Studio começa na Mesa de trabalho (os agentes, os pedidos de vídeo e o que espera a sua aprovação)."""

    def get(self, request):
        from django.shortcuts import redirect
        return redirect("captacao:mesa")


class _EstudioHojeAntigo(CookieStudio, TemplateView):
    template_name = "captacao/estudio_hoje.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        hoje = timezone.localdate()
        ctx.update(erro="", pecas=[], saude={}, hoje=hoje, dia=f"{DIAS[hoje.weekday()]}, {hoje.strftime('%d/%m')}")
        try:
            pecas = [p for p in _pecas(hoje.isoformat(), hoje.isoformat())]
            if not pecas:  # primeira visita do dia: o Studio monta a semana sozinho
                st.chamar("POST", "/api/sugestoes/gerar", json={}, timeout=120)
                pecas = _pecas(hoje.isoformat(), hoje.isoformat())
            ctx["saude"] = st.chamar("GET", "/api/saude")
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
            return ctx
        ctx["reels"] = [p for p in pecas if p["reels"]]
        ctx["stories"] = [p for p in pecas if not p["reels"]]
        return ctx


class EstudioGerarView(LoginRequiredMixin, View):
    """Troca os Stories de hoje que ainda não foram aprovados por outros carros."""

    def post(self, request):
        from django.shortcuts import redirect
        try:
            st.chamar("POST", "/api/sugestoes/gerar", json={"forcar": True}, timeout=120)
        except st.StudioIndisponivel:
            pass
        return redirect("captacao:estudio_hoje")


# ---------------------------------------------------------------- cartão de peça (HTMX)
class PecaView(LoginRequiredMixin, View):
    def get(self, request, sid):
        try:
            return render(request, "captacao/_peca_card.html", {"s": _peca(st.chamar("GET", f"/api/sugestoes/{sid}"))})
        except st.StudioIndisponivel as e:
            return HttpResponse(f'<div class="box err">{e}</div>')


class PecaAcaoView(LoginRequiredMixin, View):
    def post(self, request, sid, acao):
        aviso = ""
        try:
            if acao == "legenda":
                st.chamar("PUT", f"/api/sugestoes/{sid}", json={"legenda": request.POST.get("legenda", "")})
                return HttpResponse(status=204)
            if acao == "descartar":
                st.chamar("POST", f"/api/sugestoes/{sid}/descartar", json={})
                return HttpResponse("")
            if acao == "data":
                st.chamar("PUT", f"/api/sugestoes/{sid}", json={"data": request.POST.get("data", "")})
            elif acao == "modo":
                st.chamar("POST", f"/api/sugestoes/{sid}/modo", json={"modo": request.POST.get("modo", "auto")})
            elif acao in ("aprovar", "gravar", "postado", "editar", "finalizar"):
                st.chamar("POST", f"/api/sugestoes/{sid}/{acao}", json={})
        except st.StudioIndisponivel as e:
            aviso = str(e)
        try:
            s = _peca(st.chamar("GET", f"/api/sugestoes/{sid}"))
        except st.StudioIndisponivel as e:
            return HttpResponse(f'<div class="box err">{e}</div>')
        return render(request, "captacao/_peca_card.html", {"s": s, "aviso": aviso})


# ---------------------------------------------------------------- Studio · esteira (do roteiro/takes até o vídeo pronto)
COLUNAS = [("roteiro", "Roteiro · aguardando takes", ("roteiro", "gravar")), ("takes", "Takes prontos", ("takes_prontos",)),
           ("edicao", "Em edição", ("editando", "preparando", "na fila", "produzindo", "erro")), ("prontos", "Prontos para postar", ("pronto",))]


def _contexto_esteira():
    hoje = timezone.localdate()
    ctx = {"erro": "", "colunas": [], "ocupado": False, "postadas": []}
    try:
        pecas = _pecas((hoje - timedelta(days=30)).isoformat(), (hoje + timedelta(days=21)).isoformat())
    except st.StudioIndisponivel as e:
        ctx["erro"] = str(e)
        return ctx
    for chave, nome, estados in COLUNAS:
        ctx["colunas"].append({"chave": chave, "nome": nome, "pecas": [p for p in pecas if p["status"] in estados]})
    ctx["postadas"] = [p for p in pecas if p["status"] == "postado"][-6:][::-1]
    ctx["ocupado"] = any(p["status"] in EM_ESTEIRA for p in pecas)
    return ctx


class EstudioEsteiraView(CookieStudio, TemplateView):
    template_name = "captacao/estudio_esteira.html"

    def get_context_data(self, **kw):
        return {**super().get_context_data(**kw), **_contexto_esteira()}


class EsteiraParcialView(LoginRequiredMixin, View):
    def get(self, request):
        return render(request, "captacao/_esteira_board.html", _contexto_esteira())


class NovoConteudoView(LoginRequiredMixin, View):
    """Assistente (diálogo) para criar conteúdo direto de Carros e takes: Reels (roteiro), Story ou dinâmica, e quem edita."""

    def _contexto(self, pk, tipo):
        v = get_object_or_404(Veiculo, pk=pk)
        ctx = {"v": v, "tipo": tipo, "direcoes": [], "dinamicas": [], "prontos": 0, "bloqueado": False}
        try:
            d = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)
            ctx["prontos"] = sum(1 for t in d["takes"] if t.get("status") in ("pronto", "analisado"))
            if tipo == "story" and ctx["prontos"]:
                opcoes = st.chamar("GET", f"/api/projetos/{d['pid']}/direcoes", timeout=60)
                ctx.update(direcoes=opcoes.get("direcoes", []), dinamicas=opcoes.get("dinamicas", []), medidas=opcoes.get("medidas", 0))
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
        ctx["bloqueado"] = tipo != "reels" and ctx["prontos"] < 1
        return ctx

    def get(self, request, pk, tipo):
        if tipo not in ("reels", "story"):
            return HttpResponse(status=404)
        return render(request, "captacao/_novo_conteudo.html", self._contexto(pk, tipo))

    def post(self, request, pk, tipo):
        if tipo not in ("reels", "story"):
            return HttpResponse(status=404)
        p = request.POST
        corpo = {"tipo": "reels", "modo": "auto", "sub": "", "aprovar": False}
        if tipo == "story":   # um roteiro de venda só: o direcionamento diz o que vender e a dinâmica (opcional) como interagir
            sub = (p.get("direcao") or "completo")[:20]
            if p.get("dinamica"):
                sub += "+" + p["dinamica"][:20]
            corpo.update(tipo="oferta", sub=sub, ideia=" ".join((p.get("ideia") or "").split())[:160],
                         preparar=True, usuario=request.user.get_username())
        try:
            pid = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)["pid"]
            peca = st.chamar("POST", f"/api/projetos/{pid}/peca", json=corpo, timeout=60)
        except st.StudioIndisponivel as e:
            ctx = self._contexto(pk, tipo)
            ctx["erro"] = str(e)
            return render(request, "captacao/_novo_conteudo.html", ctx)
        resp = HttpResponse(status=204)
        if tipo == "story" and isinstance(peca, dict) and peca.get("id"):
            # a tela não fica esperando: fecha o diálogo, e o crm.js avisa quando as cenas ficarem prontas
            resp["HX-Trigger"] = json.dumps({"storyCriado": {"id": peca["id"]}})
        else:
            resp["HX-Redirect"] = f"/estudio/peca/{peca['id']}/" if isinstance(peca, dict) and peca.get("id") else "/estudio/esteira/"
        return resp


class PecasEstadoView(LoginRequiredMixin, View):
    """Estado das peças que estão montando as cenas (o crm.js pergunta de tempos em tempos para avisar)."""

    def get(self, request):
        saida = {}
        for sid in [x for x in request.GET.get("ids", "").split(",") if x][:10]:
            if not sid.isalnum():
                continue
            try:
                s = st.chamar("GET", f"/api/sugestoes/{sid[:30]}", timeout=15)
            except st.StudioIndisponivel as e:
                if "404" in str(e) or "não encontr" in str(e).lower():
                    saida[sid] = {"status": "descartado"}
                continue
            saida[sid] = {"status": s.get("status"), "titulo": s.get("titulo", ""), "erro": s.get("erro", ""), "url": f"/estudio/peca/{sid}/"}
        return JsonResponse(saida)


# ---------------------------------------------------------------- Studio · carros
class EstudioCarrosView(LoginRequiredMixin, TemplateView):
    template_name = "captacao/estudio_carros.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(erro="", carros=[], studio_origem=st.origem_publica())
        try:
            fichas = st.chamar("GET", "/api/estoque", timeout=60)
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
            return ctx
        q = (self.request.GET.get("q") or "").strip().lower()
        existentes = set(Veiculo.objects.values_list("pk", flat=True))   # projetos de carros que já saíram do CRM não aparecem
        fichas = [f for f in fichas if (f.get("topcrm") or {}).get("id") in existentes]
        for f in fichas:
            if f.get("etapa") == "vendido" or (f.get("estoque") or {}).get("status") != "disponivel" or not (f.get("topcrm") or {}).get("id"):
                continue
            c = f.get("carro") or {}
            if q and q not in f"{c.get('marca', '')} {c.get('modelo', '')} {c.get('placa', '')} {c.get('ano', '')}".lower():
                continue
            t = f["takes"]
            f["crm_id"] = f["topcrm"]["id"]
            f["passo"] = ("Gravar" if not t["total"] else "Processando" if t["trabalhando"] else "Pronto para editar")
            f["pode_story"] = t["total"] > t["trabalhando"]
            f["thumb_url"] = (f["thumb"] if (f.get("thumb") or "").startswith("http") else st.origem_publica() + f["thumb"]) if f.get("thumb") else ""
            ctx["carros"].append(f)
        filtro = self.request.GET.get("f", "")
        com = sum(1 for c in ctx["carros"] if c["takes"]["total"])
        ctx["n"] = {"todos": len(ctx["carros"]), "takes": com, "sem": len(ctx["carros"]) - com}
        if filtro == "takes":
            ctx["carros"] = [c for c in ctx["carros"] if c["takes"]["total"]]
        elif filtro == "sem":
            ctx["carros"] = [c for c in ctx["carros"] if not c["takes"]["total"]]
        ctx["carros"].sort(key=lambda c: (-c["dias_no_estoque"]))
        capas = fotos.capas([c["crm_id"] for c in ctx["carros"]])  # foto do CRM: o Studio só tem miniatura depois de baixar as fotos
        for c in ctx["carros"]:
            c["capa"] = capas.get(c["crm_id"])
        ctx.update(q=q, filtro=filtro)
        return ctx

    def dispatch(self, request, *a, **kw):
        resp = super().dispatch(request, *a, **kw)
        return _com_cookie(resp) if request.user.is_authenticated else resp


def _contexto_carro(pk, erro=""):
    v = get_object_or_404(Veiculo, pk=pk)
    ctx = {"v": v, "erro": erro, "takes": [], "stories": [], "tipos": TIPOS_BTN}
    try:
        d = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)
    except st.StudioIndisponivel as e:
        ctx["erro"] = erro or str(e)
        return ctx
    o = st.origem_publica()
    for t in d["takes"]:
        t["thumb_url"] = f"{o}/studio/media/{d['pid']}/{t['thumb']}" if t.get("thumb") else ""
        t["ocupado"] = t.get("status") in ("na fila", "processando", "analisando")
    ctx.update(pid=d["pid"], takes=d["takes"], stories=[_peca(s) for s in d["stories"]], mb=round(d["bytes"] / 1048576), pode_liberar=d["pode_liberar"],
               fotos=d["fotos"], ocupado=any(t["ocupado"] for t in d["takes"]) or any(s["ocupado"] for s in d["stories"]))
    # a página separa o que já virou vídeo (aba Vídeos) do que ainda está em produção (aba Conteúdos)
    ctx["videos"] = [s for s in ctx["stories"] if s["status"] in ("pronto", "postado")]
    ctx["andamento"] = [s for s in ctx["stories"] if s["status"] not in ("pronto", "postado")]
    return ctx


class EstudioCarroView(CookieStudio, TemplateView):
    template_name = "captacao/estudio_carro.html"

    def get_context_data(self, pk, **kw):
        ctx = super().get_context_data(**kw)
        c = _contexto_carro(pk)
        ctx.update(c)
        ctx["foto"] = FotoVeiculo.objects.filter(veiculo_rid=c["v"].rid).order_by("-capa", "ordem", "id").first()
        if c.get("pid"):
            try:
                r = st.chamar("GET", f"/api/roteiro/{c['pid']}", timeout=60)
            except st.StudioIndisponivel:
                return ctx
            partes = r["planos"] + r["fechamento"]
            r["falas"] = chr(10).join(f"{n}. {x}" for n, x in enumerate([x["fala"] for x in partes if x.get("fala")], 1))
            r["cobertos"] = sum(1 for x in r["planos"] if x.get("coberto"))
            ctx["roteiro"] = r
        return ctx


class CarroVideosView(LoginRequiredMixin, View):
    """Parcial (HTMX): takes, fila e peças do carro."""

    def get(self, request, pk):
        return render(request, "captacao/_video_carro.html", {**_contexto_carro(pk), "oob": True})


class CarroVideosAcaoView(LoginRequiredMixin, View):
    def post(self, request, pk, acao):
        erro = ""
        try:
            pid = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)["pid"]
            if acao == "enviar":
                arquivos = [("arquivos", (f.name, f.read(), f.content_type or "video/mp4")) for f in request.FILES.getlist("arquivos")]
                if not arquivos:
                    erro = "Escolha ao menos um vídeo."
                else:
                    st.chamar("POST", f"/api/projetos/{pid}/takes", files=arquivos, timeout=900)
            elif acao == "peca":
                tipo = request.POST.get("tipo", "auto")
                st.chamar("POST", f"/api/projetos/{pid}/peca", json={"tipo": tipo, "aprovar": tipo != "reels"}, timeout=60)
            elif acao == "reels":
                st.chamar("POST", f"/api/projetos/{pid}/peca", json={"tipo": "reels", "aprovar": True}, timeout=60)
            elif acao == "apagar-take":
                st.chamar("DELETE", f"/api/projetos/{pid}/takes/{request.POST.get('take', '')[:30]}")
            elif acao == "liberar":
                st.chamar("POST", f"/api/projetos/{pid}/takes/liberar", json={"confirmar": True})
            elif acao == "fotos":
                st.chamar("POST", f"/api/projetos/{pid}/fotos/autocerto", json={"limite": 12}, timeout=120)
        except st.StudioIndisponivel as e:
            erro = str(e)
        return render(request, "captacao/_video_carro.html", {**_contexto_carro(pk, erro), "oob": True})


class EstudioIdeiasView(LoginRequiredMixin, View):
    """Pede à IA ideias para o carro (ganchos, curiosidades, Reels e Stories) e mostra na própria página."""

    def post(self, request, pk):
        erro, ideias = "", None
        try:
            pid = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)["pid"]
            ideias = st.chamar("POST", f"/api/roteiro/{pid}/ideias", json={}, timeout=180)
        except st.StudioIndisponivel as e:
            erro = str(e)
        return render(request, "captacao/_ideias_ia.html", {"v": get_object_or_404(Veiculo, pk=pk), "ideias": ideias, "erro": erro})


# ---------------------------------------------------------------- Studio · roteiros (para imprimir e gravar)
def _roteiro_do_carro(pk):
    pid = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)["pid"]
    r = st.chamar("GET", f"/api/roteiro/{pid}", timeout=60)
    r["crm_id"] = pk
    return r


class RoteiroImprimirView(LoginRequiredMixin, TemplateView):
    template_name = "captacao/roteiro_imprimir.html"

    def get_context_data(self, pk, **kw):
        ctx = super().get_context_data(**kw)
        try:
            ctx["roteiros"] = [_roteiro_do_carro(pk)]
        except st.StudioIndisponivel as e:
            ctx.update(roteiros=[], erro=str(e))
        return ctx


class RoteirosView(CookieStudio, TemplateView):
    """Roteiros de gravação dos Reels gerados: o que filmar e as falas, plano a plano, com o estado de cada Reels."""
    template_name = "captacao/estudio_roteiros.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        hoje = timezone.localdate()
        ctx.update(erro="", itens=[])
        try:
            pecas = _pecas((hoje - timedelta(days=45)).isoformat(), (hoje + timedelta(days=30)).isoformat())
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
            return ctx
        vistos = set()
        for p in sorted((p for p in pecas if p["reels"] and p.get("crm_id") and p["status"] != "postado"), key=lambda p: (p["status"] == "pronto", p["data"])):
            if p["crm_id"] in vistos or len(vistos) >= 24:
                continue
            vistos.add(p["crm_id"])
            try:
                r = _roteiro_do_carro(p["crm_id"])
            except st.StudioIndisponivel:
                continue
            r["falas"] = [x["fala"] for x in r["planos"] + r["fechamento"] if x.get("fala")]
            r["texto_falas"] = chr(10).join(f"{n}. {f}" for n, f in enumerate(r["falas"], 1))
            ctx["itens"].append({"peca": p, "r": r})
        return ctx


class RoteirosImprimirView(LoginRequiredMixin, TemplateView):
    template_name = "captacao/roteiro_imprimir.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        hoje = timezone.localdate()
        ctx["roteiros"], ctx["erro"] = [], ""
        try:
            vistos = set()
            for p in _pecas(hoje.isoformat(), (hoje + timedelta(days=7)).isoformat()):
                if p["reels"] and p["status"] in ("sugerido", "gravar") and p.get("crm_id") and p["crm_id"] not in vistos:
                    vistos.add(p["crm_id"])
                    r = _roteiro_do_carro(p["crm_id"])
                    r["quando"] = p["dia"]
                    ctx["roteiros"].append(r)
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
        return ctx


# ---------------------------------------------------------------- Studio · editor (o editor de vídeo do Studio, dentro do CRM)
def _url_studio(params):
    q = "&".join(f"{k}={v}" for k, v in params.items() if v)
    base = settings.STUDIO_URL or "/studio/"
    return base + ("&" if "?" in base else "?") + q


class EstudioAvancadoView(CookieStudio, TemplateView):
    """O editor completo (linha do tempo, camadas, efeitos manuais): para quem quer controle total."""
    template_name = "captacao/video_painel.html"

    def get_context_data(self, **kw):
        g = self.request.GET
        carro = g.get("carro", "") if g.get("carro", "").isdigit() else ""
        return {**super().get_context_data(**kw), "ativa": "editor", "titulo_painel": "Editor avançado", "avancado": True,
                "src": _url_studio({"embed": "editor", "carro": carro, "projeto": g.get("projeto", "").strip()[:30], "conteudo": g.get("conteudo", "").strip()[:30],
                                    "peca": g.get("peca", "").strip()[:30]})}


# ---------------------------------------------------------------- Conteúdo · semana e postagens
class ConteudoSemanaView(CookieStudio, TemplateView):
    template_name = "captacao/conteudo_semana.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        try:
            desloc = int(self.request.GET.get("s", 0))
        except ValueError:
            desloc = 0
        hoje = timezone.localdate()
        seg = hoje - timedelta(days=hoje.weekday()) + timedelta(weeks=desloc)
        ctx.update(erro="", desloc=desloc, seg=seg, dom=seg + timedelta(days=6), hoje=hoje)
        dias = [{"d": seg + timedelta(days=i), "nome": DIAS[i], "pecas": []} for i in range(7)]
        ctx["dias"] = dias
        try:
            for p in _pecas(seg.isoformat(), (seg + timedelta(days=6)).isoformat()):
                dias[p["d"].weekday()]["pecas"].append(p)
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
        ctx["total"] = sum(len(d["pecas"]) for d in dias)
        ctx["prontas"] = sum(1 for d in dias for p in d["pecas"] if p["status"] in ("pronto", "postado"))
        return ctx


class ConteudoPlanejarView(LoginRequiredMixin, View):
    def post(self, request):
        from django.shortcuts import redirect
        seg = request.POST.get("inicio") or ""
        try:
            st.chamar("POST", "/api/semana/planejar", json={"inicio": seg, "refazer": request.POST.get("refazer") == "1"}, timeout=120)
        except st.StudioIndisponivel:
            pass
        voltar = request.POST.get("voltar") or "/conteudo/"
        return redirect(voltar if voltar.startswith("/conteudo/") else "/conteudo/")


class ConteudoPostagensView(CookieStudio, TemplateView):
    template_name = "captacao/conteudo_postagens.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        hoje = timezone.localdate()
        ctx.update(erro="", aba=self.request.GET.get("a", "prontas"))
        try:
            todas = _pecas((hoje - timedelta(days=45)).isoformat(), (hoje + timedelta(days=21)).isoformat())
        except st.StudioIndisponivel as e:
            ctx.update(erro=str(e), pecas=[])
            return ctx
        prontas = [p for p in todas if p["status"] == "pronto"]
        postadas = [p for p in todas if p["status"] == "postado"]
        ctx.update(prontas=len(prontas), postadas=len(postadas), pecas=(postadas if ctx["aba"] == "postadas" else prontas)[::-1])
        return ctx


# ---------------------------------------------------------------- Editor fácil (carro → tipo → cenas → fala → música → efeitos → vídeo)
TIPOS_EDICAO = [("reels", "🎬 Reels (tour guiado)"), ("oferta", "💰 Oferta rápida"), ("curiosidade", "💡 Você sabia?"), ("vitrine", "🚘 Vitrine"),
                ("detalhes", "✨ O que você leva"), ("movimento", "🎞 Em movimento"), ("dinamica", "🗳 Dinâmica")]


class EstudioEditorView(CookieStudio, TemplateView):
    """Começo do editor: escolha o carro e o tipo de vídeo. Vindo da esteira (?carro=&peca=) já abre a edição."""
    template_name = "captacao/editor_escolher.html"

    def get(self, request, *a, **kw):
        g = request.GET
        carro = g.get("carro", "")
        if not g.get("peca") and not g.get("carro"):
            from django.shortcuts import redirect
            return redirect("captacao:estudio_esteira")  # o editor abre a partir de uma peça da esteira
        if carro.isdigit() and (g.get("tipo") or g.get("peca")):
            from django.shortcuts import redirect
            try:
                pid = st.chamar("GET", f"/api/por-crm/{carro}", timeout=60)["pid"]
                tipo, sub = g.get("tipo", ""), g.get("sub", "")
                if g.get("peca"):  # já existe uma edição desta peça? continua dela
                    for ex in st.chamar("GET", f"/api/edicoes?pid={pid}"):
                        if ex.get("peca") == g["peca"][:30] and ex.get("status") != "pronto":
                            return redirect("captacao:editor_edicao", eid=ex["id"])
                if g.get("peca"):
                    p = st.chamar("GET", f"/api/sugestoes/{g['peca'][:30]}")
                    tipo, sub = tipo or p.get("tipo", "reels"), sub or p.get("sub", "")
                    st.chamar("POST", f"/api/sugestoes/{g['peca'][:30]}/editar", json={})
                e = st.chamar("POST", "/api/edicoes", json={"pid": pid, "tipo": tipo or "reels", "peca": g.get("peca", "")[:30] or None, "sub": sub}, timeout=90)
                return redirect("captacao:editor_edicao", eid=e["id"])
            except st.StudioIndisponivel as e:
                request.erro_editor = str(e)
        return super().get(request, *a, **kw)

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(erro=getattr(self.request, "erro_editor", ""), montar=[], carros=[], rascunhos=[])
        hoje = timezone.localdate()
        try:
            pecas = _pecas((hoje - timedelta(days=30)).isoformat(), (hoje + timedelta(days=21)).isoformat())
            ctx["montar"] = sorted((p for p in pecas if p.get("crm_id") and (p["status"] in ("takes_prontos", "editando") or (p["status"] == "sugerido" and not p["reels"]))),
                                   key=lambda p: ({"editando": 0, "takes_prontos": 1}.get(p["status"], 2), p["data"]))
            fichas = st.chamar("GET", "/api/estoque", timeout=60)
            for f in fichas:
                if f.get("etapa") == "vendido" or (f.get("estoque") or {}).get("status") != "disponivel" or not (f.get("topcrm") or {}).get("id") or not f["takes"]["total"]:
                    continue
                f["crm_id"] = f["topcrm"]["id"]
                f["thumb_url"] = (f["thumb"] if (f.get("thumb") or "").startswith("http") else st.origem_publica() + f["thumb"]) if f.get("thumb") else ""
                ctx["carros"].append(f)
            ctx["carros"].sort(key=lambda f: (-f["takes"]["total"], -f["dias_no_estoque"]))
            ctx["rascunhos"] = st.chamar("GET", "/api/edicoes")[:8]
        except st.StudioIndisponivel as e:
            ctx["erro"] = ctx["erro"] or str(e)
        return ctx


class EdicaoView(CookieStudio, TemplateView):
    template_name = "captacao/editor_facil.html"

    def get_context_data(self, eid, **kw):
        ctx = super().get_context_data(**kw)
        try:
            e = st.chamar("GET", f"/api/edicoes/{eid[:30]}", timeout=60)
            ctx["biblioteca"] = st.chamar("GET", "/api/biblioteca", timeout=60)
        except st.StudioIndisponivel as err:
            ctx.update(erro=str(err), edicao=None)
            return ctx
        o = st.origem_publica()
        ctx.update(erro="", edicao=e, eid=eid, studio_origem=o, api_base=f"/estudio/edicao/{eid[:30]}/api/")
        return ctx


class EdicaoApiView(LoginRequiredMixin, View):
    """Ponte do editor fácil com o Studio (JSON): dados, salvar, narrar, renderizar, estado e biblioteca de áudio."""
    ROTAS = {("GET", "dados"), ("PUT", "dados"), ("POST", "narrar"), ("POST", "renderizar"), ("GET", "estado"), ("GET", "biblioteca"), ("POST", "enviar-musica"), ("POST", "enviar-efeito"),
             ("DELETE", "biblioteca"), ("GET", "trilhas"), ("POST", "trilhas")}

    def _chamar(self, request, eid, acao):
        from django.http import JsonResponse
        m = request.method
        if (m, acao) not in self.ROTAS:
            return JsonResponse({"erro": "Ação inválida."}, status=404)
        eid = eid[:30]
        try:
            if acao == "dados":
                d = st.chamar("PUT", f"/api/edicoes/{eid}", json=json.loads(request.body or b"{}")) if m == "PUT" else st.chamar("GET", f"/api/edicoes/{eid}", timeout=60)
            elif acao == "narrar":
                d = st.chamar("POST", f"/api/edicoes/{eid}/narrar", json=json.loads(request.body or b"{}"), timeout=300)
            elif acao == "renderizar":
                d = st.chamar("POST", f"/api/edicoes/{eid}/renderizar", json={})
            elif acao == "estado":
                d = st.chamar("GET", f"/api/edicoes/{eid}/estado")
            elif acao == "trilhas":
                d = st.chamar("POST", "/api/biblioteca/trilhas/renovar", json={}) if m == "POST" else st.chamar("GET", "/api/biblioteca/trilhas")
            elif acao == "biblioteca" and m == "GET":
                d = st.chamar("GET", "/api/biblioteca")
            elif acao == "biblioteca":
                d = st.chamar("DELETE", f"/api/biblioteca/{request.GET.get('id', '')[:40]}")
            else:  # enviar-musica / enviar-efeito
                f = request.FILES.get("arquivo")
                if not f:
                    return JsonResponse({"erro": "Escolha um arquivo de áudio."}, status=400)
                tipo = "musica" if acao == "enviar-musica" else "efeito"
                d = st.chamar("POST", f"/api/biblioteca/{tipo}", files={"arquivo": (f.name, f.read(), f.content_type or "audio/mpeg")}, timeout=300)
        except st.StudioIndisponivel as e:
            return JsonResponse({"erro": str(e)}, status=502)
        except ValueError:
            return JsonResponse({"erro": "Pedido inválido."}, status=400)
        return JsonResponse(d, safe=False)

    def get(self, request, eid, acao):
        return self._chamar(request, eid, acao)

    post = put = delete = get


class EsteiraLimparView(LoginRequiredMixin, View):
    def post(self, request):
        from django.shortcuts import redirect
        try:
            st.chamar("POST", "/api/esteira/limpar", json={})
        except st.StudioIndisponivel:
            pass
        return redirect("captacao:estudio_esteira")


# ---------------------------------------------------------------- a página da peça: um lugar, um próximo passo
PASSOS_STORY = ["Formato", "Revisar e aprovar", "Produzindo", "Pronto"]
PASSOS_REELS = ["Copy", "Gravar e enviar takes", "Revisar e aprovar", "Produzindo", "Pronto"]
PASSO_STORY = {"preparando": 0, "sugerido": 1, "editando": 1, "erro": 1, "na fila": 2, "produzindo": 2, "pronto": 3, "postado": 4}
PASSO_REELS = {"sugerido": 0, "roteiro": 1, "gravar": 1, "takes_prontos": 2, "editando": 2, "erro": 2, "na fila": 3, "produzindo": 3, "pronto": 4, "postado": 5}


def _contexto_peca(sid, aviso=""):
    s = _peca(st.chamar("GET", f"/api/sugestoes/{sid[:30]}"))
    reels = s["reels"]
    passos = PASSOS_REELS if reels else PASSOS_STORY
    atual = (PASSO_REELS if reels else PASSO_STORY).get(s["status"], 1)
    ctx = {"s": s, "passos": [{"nome": n, "feito": i < atual, "atual": i == atual} for i, n in enumerate(passos)], "aviso": aviso, "previa": None, "roteiro": None, "takes": [], "takes_ocupado": False}
    if s["status"] in ("sugerido", "takes_prontos", "editando", "erro") and not (reels and s["status"] == "sugerido"):
        try:
            pv = st.chamar("GET", f"/api/sugestoes/{s['id']}/previa", timeout=60)
            o = st.origem_publica()
            for c in pv["cenas"]:
                c["thumb_url"] = (o + c["thumb"]) if c.get("thumb") else ""
            ctx["previa"] = pv
        except st.StudioIndisponivel as e:
            ctx["previa_erro"] = str(e)
    if s.get("crm_id"):
        if reels:
            try:
                ctx["roteiro"] = _roteiro_do_carro(s["crm_id"])
                ctx["roteiro"]["texto_falas"] = chr(10).join(f"{n}. {x['fala']}" for n, x in enumerate([x for x in ctx["roteiro"]["planos"] + ctx["roteiro"]["fechamento"] if x.get("fala")], 1))
            except st.StudioIndisponivel:
                pass
        if reels or s["status"] in ("sugerido", "erro"):
            try:
                d = st.chamar("GET", f"/api/por-crm/{s['crm_id']}", timeout=60)
                o = st.origem_publica()
                for x in d["takes"]:
                    x["thumb_url"] = f"{o}/studio/media/{d['pid']}/{x['thumb']}" if x.get("thumb") else ""
                    x["ocupado"] = x.get("status") in ("na fila", "processando", "analisando")
                ctx["takes"] = d["takes"]
                ctx["takes_ocupado"] = any(x["ocupado"] for x in d["takes"])
                ctx["prontos"] = sum(1 for x in d["takes"] if x.get("status") in ("pronto", "analisado"))
            except st.StudioIndisponivel:
                pass
    if s["status"] in ("pronto", "postado"):
        try:
            ctx["resumo"] = st.chamar("GET", "/api/desempenho", timeout=20)
        except st.StudioIndisponivel:
            pass
    ctx["ocupado"] = s["ocupado"] or ctx["takes_ocupado"]
    return ctx


class PecaPaginaView(CookieStudio, TemplateView):
    template_name = "captacao/peca_pagina.html"

    def get_context_data(self, sid, **kw):
        ctx = super().get_context_data(**kw)
        try:
            ctx.update(_contexto_peca(sid), erro="")
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
        return ctx


class PecaPaginaParcialView(LoginRequiredMixin, View):
    def get(self, request, sid):
        try:
            return render(request, "captacao/_peca_pagina.html", _contexto_peca(sid))
        except st.StudioIndisponivel as e:
            return HttpResponse(f'<div class="box err">{e}</div>')


class PecaPaginaAcaoView(LoginRequiredMixin, View):
    """Ações da página da peça: aprovar (gera o vídeo), editar, descartar, já postei, enviar takes."""

    def post(self, request, sid, acao):
        sid = sid[:30]
        aviso = ""
        try:
            if acao == "descartar":
                st.chamar("POST", f"/api/sugestoes/{sid}/descartar", json={})
                resp = HttpResponse(status=204)
                resp["HX-Redirect"] = "/estudio/esteira/"
                return resp
            if acao == "editar":
                s = _peca(st.chamar("GET", f"/api/sugestoes/{sid}"))
                st.chamar("POST", f"/api/sugestoes/{sid}/editar", json={})
                resp = HttpResponse(status=204)
                resp["HX-Redirect"] = s["editor_url"] or "/estudio/esteira/"
                return resp
            if acao == "desempenho":
                st.chamar("POST", f"/api/sugestoes/{sid}/desempenho", json={k: request.POST.get(k, "0") for k in ("views", "reacoes", "conversas")})
                aviso = "Métricas salvas: o Studio usa isso para escolher o que repetir."
            elif acao == "textos":
                st.chamar("POST", f"/api/sugestoes/{sid}/textos", json={"abertura": request.POST.get("abertura", ""), "chamada": request.POST.get("chamada", "")}, timeout=90)
                aviso = ""
            elif acao == "outra":
                st.chamar("POST", f"/api/sugestoes/{sid}/textos", json={"outra": True}, timeout=90)
            elif acao in ("aprovar", "postado", "finalizar", "gravar"):
                st.chamar("POST", f"/api/sugestoes/{sid}/{acao}", json={})
            elif acao == "takes":
                s = st.chamar("GET", f"/api/sugestoes/{sid}")
                arquivos = [("arquivos", (f.name, f.read(), f.content_type or "video/mp4")) for f in request.FILES.getlist("arquivos")]
                if not arquivos:
                    aviso = "Escolha ao menos um vídeo."
                else:
                    st.chamar("POST", f"/api/projetos/{s['projeto']}/takes", files=arquivos, timeout=900)
        except st.StudioIndisponivel as e:
            aviso = str(e)
        try:
            return render(request, "captacao/_peca_pagina.html", _contexto_peca(sid, aviso))
        except st.StudioIndisponivel as e:
            return HttpResponse(f'<div class="box err">{e}</div>')
