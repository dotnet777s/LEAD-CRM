"""Vídeos dentro do CRM: Stories do dia, takes de cada carro, painel de conteúdo e editor.

O processamento (fila de takes, FFmpeg, IA) roda em segundo plano no serviço do Studio; aqui ficam só as telas.
"""
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views import View
from django.views.generic import TemplateView

from catalogo.models import Veiculo

from . import studio_cliente as st
from .views_studio import VALIDADE_LOGIN, cookie_studio


def _com_cookie(resp):
    """O navegador precisa do cookie do Studio para abrir vídeos/capas e o editor (o CRM já o autenticou)."""
    if settings.STUDIO_TOKEN:
        resp.set_cookie("studio_login", cookie_studio(), max_age=VALIDADE_LOGIN, httponly=True, samesite="Lax", secure=not settings.DEBUG)
    return resp


class CookieStudio(LoginRequiredMixin):
    def dispatch(self, request, *a, **kw):
        resp = super().dispatch(request, *a, **kw)
        return _com_cookie(resp) if request.user.is_authenticated else resp


def _ocupado(story):
    return story.get("status") in ("na fila", "produzindo")


# ---------------------------------------------------------------- Stories do dia
def _contexto_stories(pedir_gerar=False):
    ctx = {"erro": "", "stories": [], "hoje": [], "antigos": [], "saude": {}}
    try:
        lista = st.chamar("GET", "/api/sugestoes")
        ctx["saude"] = st.chamar("GET", "/api/saude")
    except st.StudioIndisponivel as e:
        ctx["erro"] = str(e)
        return ctx
    from django.utils import timezone
    hoje = timezone.localdate().isoformat()
    lista = [st.com_urls(s) for s in lista]
    ctx["hoje"] = [s for s in lista if s["data"] == hoje]
    ctx["antigos"] = [s for s in lista if s["data"] != hoje and s["status"] in ("pronto", "postado")]
    ctx["ocupado"] = any(_ocupado(s) for s in lista) or bool(ctx["saude"].get("processando") or ctx["saude"].get("na_fila"))
    ctx["studio_base"] = settings.STUDIO_URL
    return ctx


class VideoHojeView(CookieStudio, TemplateView):
    template_name = "captacao/video_hoje.html"

    def get_context_data(self, **kw):
        return {**super().get_context_data(**kw), **_contexto_stories()}


class VideoStoriesParcialView(LoginRequiredMixin, View):
    """Parcial (HTMX) com os Stories; atualiza sozinho enquanto algo está na fila."""

    def get(self, request):
        return render(request, "captacao/_video_stories.html", _contexto_stories())


class VideoSugestaoAcaoView(LoginRequiredMixin, View):
    def post(self, request, sid, acao):
        corpo = None
        if acao == "legenda":
            corpo = {"legenda": request.POST.get("legenda", "")}
            st.chamar("PUT", f"/api/sugestoes/{sid}", json=corpo)
        elif acao in ("aprovar", "descartar", "postado"):
            try:
                st.chamar("POST", f"/api/sugestoes/{sid}/{acao}", json={})
            except st.StudioIndisponivel as e:
                ctx = _contexto_stories()
                ctx["erro"] = str(e)
                return render(request, "captacao/_video_stories.html", ctx)
        return render(request, "captacao/_video_stories.html", _contexto_stories())


class VideoGerarView(LoginRequiredMixin, View):
    def post(self, request):
        try:
            st.chamar("POST", "/api/sugestoes/gerar", json={"quantidade": 3, "forcar": request.POST.get("forcar") == "1"}, timeout=60)
        except st.StudioIndisponivel as e:
            ctx = _contexto_stories()
            ctx["erro"] = str(e)
            return render(request, "captacao/_video_stories.html", ctx)
        return render(request, "captacao/_video_stories.html", _contexto_stories())


# ---------------------------------------------------------------- painel de conteúdo e editor (Studio dentro do CRM)
def _url_studio(params):
    q = "&".join(f"{k}={v}" for k, v in params.items() if v)
    base = settings.STUDIO_URL or "/studio/"
    return base + ("&" if "?" in base else "?") + q


class VideoConteudoView(CookieStudio, TemplateView):
    template_name = "captacao/video_painel.html"

    def get_context_data(self, **kw):
        return {**super().get_context_data(**kw), "ativa": "conteudo", "titulo_painel": "Conteúdo", "src": _url_studio({"embed": "setor"})}


class VideoEditorView(CookieStudio, TemplateView):
    template_name = "captacao/video_painel.html"

    def get_context_data(self, **kw):
        g = self.request.GET
        carro = g.get("carro", "") if g.get("carro", "").isdigit() else ""
        return {**super().get_context_data(**kw), "ativa": "editor", "titulo_painel": "Editor",
                "src": _url_studio({"embed": "editor", "carro": carro, "projeto": g.get("projeto", "").strip()[:30], "conteudo": g.get("conteudo", "").strip()[:30]}),
                "editor": True}


# ---------------------------------------------------------------- vídeos na ficha do carro
def _contexto_carro(pk, erro=""):
    v = get_object_or_404(Veiculo, pk=pk)
    ctx = {"v": v, "erro": erro, "takes": [], "stories": [], "studio_base": settings.STUDIO_URL}
    try:
        d = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)
    except st.StudioIndisponivel as e:
        ctx["erro"] = erro or str(e)
        return ctx
    o = st.origem_publica()
    for t in d["takes"]:
        t["thumb_url"] = f"{o}/studio/media/{d['pid']}/{t['thumb']}" if t.get("thumb") else ""
        t["ocupado"] = t.get("status") in ("na fila", "processando", "analisando")
    ctx.update(pid=d["pid"], takes=d["takes"], stories=[st.com_urls(s) for s in d["stories"]], mb=round(d["bytes"] / 1048576), pode_liberar=d["pode_liberar"],
               fotos=d["fotos"], ocupado=any(t["ocupado"] for t in d["takes"]) or any(_ocupado(s) for s in d["stories"]))
    return ctx


class CarroVideosView(LoginRequiredMixin, View):
    """Parcial da ficha do carro: takes, fila e Stories."""

    def get(self, request, pk):
        return render(request, "captacao/_video_carro.html", _contexto_carro(pk))


class CarroVideosAcaoView(LoginRequiredMixin, View):
    def post(self, request, pk, acao):
        erro = ""
        try:
            pid = st.chamar("GET", f"/api/por-crm/{pk}", timeout=60)["pid"]
            if acao == "enviar":
                arquivos = [("arquivos", (f.name, f.file, f.content_type or "video/mp4")) for f in request.FILES.getlist("arquivos")]
                if not arquivos:
                    erro = "Escolha ao menos um vídeo."
                else:
                    st.chamar("POST", f"/api/projetos/{pid}/takes", files=arquivos, timeout=900)
            elif acao == "story":
                st.chamar("POST", f"/api/projetos/{pid}/story-automatico", json={}, timeout=60)
            elif acao == "apagar-take":
                st.chamar("DELETE", f"/api/projetos/{pid}/takes/{request.POST.get('take', '')[:30]}")
            elif acao == "liberar":
                st.chamar("POST", f"/api/projetos/{pid}/takes/liberar", json={"confirmar": True})
            elif acao == "fotos":
                st.chamar("POST", f"/api/projetos/{pid}/fotos/autocerto", json={"limite": 12}, timeout=120)
        except st.StudioIndisponivel as e:
            erro = str(e)
        return render(request, "captacao/_video_carro.html", _contexto_carro(pk, erro))
