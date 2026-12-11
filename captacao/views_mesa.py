"""Mesa de trabalho do Studio: os agentes trabalhando nos vídeos, a biblioteca de modelos visuais e a prévia ao vivo.

O trabalho pesado (IA, Chromium, FFmpeg) roda no serviço do Studio; aqui ficam as telas e as suas decisões.
A prévia de cada modelo é uma página isolada (iframe com sandbox e CSP sem rede): o código dos modelos — inclusive
os criados pela IA — não enxerga o CRM, os cookies nem a internet.
"""
import json
import time
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.generic import TemplateView

from catalogo.models import Veiculo

from . import studio_cliente as st
from .models import Agendamento, Lead
from .views import eh_gestor
from .views_video import CookieStudio

# rosto de cada agente (traço simples, cor do estado vem do CSS)
ROSTOS = {
    "estrategista": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1"/><path d="M12 1.5v3M12 19.5v3M1.5 12h3M19.5 12h3"/>',
    "espiao": '<path d="M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12z"/><circle cx="12" cy="12" r="3.2"/>',
    "copywriter": '<path d="M4 20l4.2-1 10.6-10.6a2.1 2.1 0 0 0-3-3L5.2 16 4 20z"/><path d="M13.5 6.5l3 3"/><path d="M4 22h16" opacity=".5"/>',
    "diretor_arte": '<path d="M12 3a9 9 0 1 0 0 18c1.4 0 2-1 2-2 0-1.4-1.2-1.6-1.2-3 0-1 .8-1.8 1.8-1.8H17a4 4 0 0 0 4-4C21 6.4 17 3 12 3z"/><circle cx="7.5" cy="11" r="1.2"/><circle cx="10" cy="7" r="1.2"/><circle cx="15" cy="7" r="1.2"/>',
    "editor": '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M3 7l3-4h3l-3 4M9 7l3-4h3l-3 4M15 7l3-4h3"/><path d="M10 11.5v5l4.2-2.5z"/>',
    "revisor": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/><path d="M7.8 10.6l1.9 1.9 3.6-3.9"/>',
}
ESTADO_AG = {"trabalhando": ("Trabalhando", "on"), "criando modelo": ("Criando um modelo", "on"), "vigiando": ("De olho", "vig"),
             "à disposição": ("À disposição", ""), "parado": ("Desligado", "off"), "esperando navegador": ("Esperando o navegador", "esp"),
             "erro": ("Com erro", "err")}
STATUS = {"na fila": ("Na fila", "fila"), "trabalhando": ("Trabalhando", "on"), "aguardando você": ("Pronto para você", "ok"),
          "precisa de você": ("Precisa de você", "esp"), "erro": ("Parou com erro", "err"), "aprovado": ("Aprovado · na esteira", "apr"),
          "descartado": ("Descartado", "off")}
ABERTOS = ("na fila", "trabalhando")


def _quando(ts):
    if not ts:
        return ""
    s = max(0, time.time() - float(ts))
    if s < 60:
        return "agora"
    if s < 3600:
        return f"há {int(s // 60)} min"
    if s < 86400:
        return f"há {int(s // 3600)} h"
    return f"há {int(s // 86400)} d"


def _daqui(ts):
    if not ts:
        return ""
    s = float(ts) - time.time()
    if s <= 60:
        return "em instantes"
    return f"em {int(s // 60)} min" if s < 3600 else f"em {int(s // 3600)} h"


def _trabalho(t):
    rot, cls = STATUS.get(t["status"], (t["status"], ""))
    t.update(rotulo=rot, cls=cls, quando=_quando(t.get("criado")), ocupado=t["status"] in ABERTOS)
    t.setdefault("feitos", sum(1 for p in t.get("passos", []) if p.get("status") == "feito"))
    t["fase"] = next((p["nome"] for p in t.get("passos", []) if p.get("status") == "trabalhando"), "")
    if t.get("video"):
        st.com_urls(t["video"])
    return t


def _compacto(n):
    """1234567 → "1,2 mi"; 45200 → "45 mil" (visualizações do mercado)."""
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return ""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} mi".replace(".", ",").replace(",0 ", " ")
    return f"{n // 1000} mil" if n >= 1000 else str(n)


def _agente(a):
    rot, cls = ESTADO_AG.get(a.get("estado") or "", (a.get("estado") or "", ""))
    a.update(estado_txt=rot, cls=cls, rosto=ROSTOS.get(a["id"], ""))
    if a.get("ultimo"):
        a["ultimo"]["quando"] = _quando(a["ultimo"].get("fim"))
    a["proxima_txt"] = _daqui(a.get("proxima")) if a.get("ligado") else ""
    a["ultima_txt"] = _quando(a.get("ultima"))
    return a


def carros_com_takes():
    """Carros do estoque que já têm takes prontos (só eles viram vídeo), com o id do CRM."""
    try:
        fichas = st.chamar("GET", "/api/estoque", timeout=60)
    except st.StudioIndisponivel:
        return []
    existentes = set(Veiculo.objects.values_list("pk", flat=True))
    saida = []
    for f in fichas:
        cid = (f.get("topcrm") or {}).get("id")
        if not cid or cid not in existentes or f.get("etapa") == "vendido" or (f.get("estoque") or {}).get("status") != "disponivel":
            continue
        t = f.get("takes") or {}
        prontos = int(t.get("total") or 0) - int(t.get("trabalhando") or 0)
        c = f.get("carro") or {}
        nome = " ".join(str(c.get(k) or "") for k in ("marca", "modelo", "ano")).strip().title() or f.get("nome", "")
        saida.append({"crm_id": cid, "nome": nome, "takes": prontos, "dias": f.get("dias_no_estoque", 0)})
    return sorted(saida, key=lambda x: (-(x["takes"] > 0), -x["dias"]))


def dados_do_crm(crm_id):
    """O que o CRM sabe do carro e entrega ao Estrategista: contatos e visitas nos últimos 30 dias."""
    desde = timezone.now() - timedelta(days=30)
    try:
        cid = int(crm_id)
    except (TypeError, ValueError):
        return {}
    return {"leads_30d": Lead.objects.filter(veiculo_id=cid, criado_em__gte=desde).count(),
            "visitas_30d": Agendamento.objects.filter(lead__veiculo_id=cid, inicio__gte=desde).exclude(status=Agendamento.Status.CANCELADO).count()}


def contexto_mesa(request):
    ctx = {"erro": "", "agentes": [], "trabalhos": [], "recomendacoes": [], "insights": [], "mercado": {}, "motor": {"html": True},
           "gestor": eh_gestor(request.user), "ocupado": False}
    try:
        d = st.chamar("GET", "/api/mesa", timeout=30)
    except st.StudioIndisponivel as e:
        ctx["erro"] = str(e)
        return ctx
    ctx.update(agentes=[_agente(a) for a in d.get("agentes", [])], trabalhos=[_trabalho(t) for t in d.get("trabalhos", [])],
               recomendacoes=d.get("recomendacoes", []), insights=d.get("insights", []), mercado=d.get("mercado") or {},
               motor=d.get("motor") or {}, modelos=d.get("modelos") or {}, objetivos=d.get("objetivos") or {}, formatos=d.get("formatos") or {})
    ctx["ocupado"] = any(t["ocupado"] for t in ctx["trabalhos"]) or any(a.get("cls") == "on" for a in ctx["agentes"])
    ctx["abertos"] = [t for t in ctx["trabalhos"] if t["status"] != "aprovado"]
    ctx["aprovados"] = [t for t in ctx["trabalhos"] if t["status"] == "aprovado"][:6]
    ctx["estrategista"] = next((a for a in ctx["agentes"] if a["id"] == "estrategista"), {})
    ctx["espiao"] = next((a for a in ctx["agentes"] if a["id"] == "espiao"), {})
    for v in ctx["mercado"].get("videos") or []:
        v["views_txt"] = _compacto(v.get("views"))
    return ctx


class MesaView(CookieStudio, TemplateView):
    template_name = "captacao/mesa.html"

    def get_context_data(self, **kw):
        ctx = {**super().get_context_data(**kw), **contexto_mesa(self.request)}
        ctx["carros"] = carros_com_takes() if not ctx["erro"] else []
        ctx["carro_escolhido"] = self.request.GET.get("carro", "")
        ctx["objetivo_escolhido"] = self.request.GET.get("objetivo", "auto")
        return ctx


class MesaQuadroView(LoginRequiredMixin, View):
    def get(self, request):
        return render(request, "captacao/_mesa_quadro.html", contexto_mesa(request))


class MesaPedirView(LoginRequiredMixin, View):
    """Pede um vídeo à mesa: o Studio cria o trabalho e os agentes começam na hora."""

    def post(self, request):
        p = request.POST
        crm_id = p.get("carro") or ""
        if not crm_id.isdigit():
            messages.error(request, "Escolha o carro.")
            return redirect("captacao:mesa")
        corpo = {"crm_id": int(crm_id), "formato": p.get("formato") or "story", "objetivo": p.get("objetivo") or "auto",
                 "nota": " ".join((p.get("nota") or "").split())[:300], "dados_crm": dados_do_crm(crm_id), "usuario": request.user.get_username()}
        try:
            t = st.chamar("POST", "/api/mesa/trabalhos", json=corpo, timeout=60)
        except st.StudioIndisponivel as e:
            messages.error(request, str(e))
            return redirect("captacao:mesa")
        return redirect("captacao:mesa_trabalho", tid=t["id"])


def contexto_trabalho(tid):
    try:
        t = st.chamar("GET", f"/api/mesa/trabalhos/{tid}", timeout=30)
    except st.StudioIndisponivel as e:
        if "não encontrado" in str(e).lower():
            raise Http404 from None
        return {"erro": str(e), "t": None}
    _trabalho(t)
    nomes = {p["agente"]: p["nome"] for p in t["passos"]}
    nomes["você"] = "Você"
    for p in t["passos"]:
        p["rosto"] = ROSTOS.get("revisor" if p["agente"] == "revisor_final" else p["agente"], "")
        p["tempo"] = f"{int(p['fim'] - p['ini'])} s" if p.get("fim") and p.get("ini") else ""
    for n in t.get("notas") or []:
        n["quando_txt"] = _quando(n.get("quando"))
        n["de_txt"] = nomes.get(n.get("de"), n.get("de"))
        n["para_txt"] = nomes.get(n.get("para"), n.get("para"))
    arte = {a["cena"]: a for a in t.get("arte") or []}
    for c in t.get("cenas") or []:
        c["arte"] = arte.get(c["id"])
        c["thumb_url"] = (st.origem_publica() + c["thumb"]) if c.get("thumb") else ""
    # o que o editor ao vivo (mesa.js) precisa: modelo e campos de cada cena
    t["cenas_js"] = [{"id": c["id"], "modelo": c["html"].get("modelo"), "props": c["html"].get("props") or {}, "papel": c.get("papel")}
                     for c in t.get("cenas") or [] if c.get("html")]
    editavel = t["status"] in ("aguardando você", "precisa de você", "erro")
    etapa = (t.get("edicao_estado") or {}).get("etapa") or ""
    return {"t": t, "erro": "", "editavel": editavel, "etapa": etapa, "hoje": timezone.localdate().isoformat(),
            "refazer": [("copywriter", "Copywriter · reescrever as falas e textos"), ("diretor_arte", "Diretor de arte · trocar o visual"),
                        ("editor", "Editor · gravar e renderizar de novo"), ("estrategista", "Estrategista · repensar o ângulo")]}


class MesaTrabalhoView(CookieStudio, TemplateView):
    template_name = "captacao/mesa_trabalho.html"

    def get_context_data(self, **kw):
        return {**super().get_context_data(**kw), **contexto_trabalho(kw["tid"])}


class MesaTrabalhoParcialView(LoginRequiredMixin, View):
    def get(self, request, tid):
        return render(request, "captacao/_mesa_trabalho.html", contexto_trabalho(tid))


class MesaTrabalhoAcaoView(LoginRequiredMixin, View):
    """Suas decisões: aprovar (vai para a esteira), pedir para refazer, descartar ou salvar a edição ao vivo de uma cena."""

    def post(self, request, tid, acao):
        if acao not in ("aprovar", "refazer", "descartar", "cena"):
            raise Http404
        if acao == "cena":
            try:
                corpo = json.loads(request.body or b"{}")
            except ValueError:
                return JsonResponse({"erro": "Dados inválidos."}, status=400)
            try:
                st.chamar("POST", f"/api/mesa/trabalhos/{tid}/cena", json={k: corpo.get(k) for k in ("cena", "modelo", "props")}, timeout=30)
            except st.StudioIndisponivel as e:
                return JsonResponse({"erro": str(e)}, status=400)
            return JsonResponse({"ok": True})
        p = request.POST
        corpo = {"aprovar": {"data": p.get("data") or None}, "refazer": {"agente": p.get("agente") or "copywriter", "nota": p.get("nota") or ""},
                 "descartar": {}}[acao]
        try:
            r = st.chamar("POST", f"/api/mesa/trabalhos/{tid}/{acao}", json=corpo, timeout=60)
        except st.StudioIndisponivel as e:
            messages.error(request, str(e))
            return redirect("captacao:mesa_trabalho", tid=tid)
        if acao == "aprovar":
            messages.success(request, "Vídeo aprovado: ele está em Esteira e vídeos › Prontos para postar. Postar continua com você.")
            return redirect(reverse("captacao:peca_pagina", args=[r["peca"]])) if r.get("peca") else redirect("captacao:estudio_esteira")
        if acao == "descartar":
            messages.success(request, "Trabalho descartado.")
            return redirect("captacao:mesa")
        messages.success(request, "Pedido enviado: os agentes já estão refazendo.")
        return redirect("captacao:mesa_trabalho", tid=tid)


CSP_PREVIA = ("sandbox allow-scripts; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
              "font-src data:; img-src data:; base-uri 'none'; form-action 'none'")


@method_decorator(xframe_options_sameorigin, name="dispatch")
class MesaPreviaView(LoginRequiredMixin, View):
    """A página ao vivo de uma cena ou de um modelo, servida isolada (sandbox: sem acesso ao CRM, sem rede)."""

    def get(self, request):
        q = {k: request.GET[k] for k in ("trabalho", "cena", "modelo", "props") if request.GET.get(k)}
        try:
            html = st.chamar("GET", "/api/mesa/previa?" + urlencode(q), timeout=30)["html"]
        except (st.StudioIndisponivel, KeyError) as e:
            html = f"<!doctype html><meta charset=utf-8><body style='background:#0b0f14;color:#c1cdd8;font:14px system-ui;padding:20px'>{e}"
        resp = HttpResponse(html, content_type="text/html; charset=utf-8")
        resp["Content-Security-Policy"] = CSP_PREVIA
        resp["Cache-Control"] = "no-store"
        resp["Referrer-Policy"] = "no-referrer"
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


class MesaModelosView(CookieStudio, TemplateView):
    template_name = "captacao/mesa_modelos.html"

    def get_context_data(self, **kw):
        ctx = {**super().get_context_data(**kw), "erro": "", "gestor": eh_gestor(self.request.user)}
        try:
            d = st.chamar("GET", "/api/mesa/modelos", timeout=30)
        except st.StudioIndisponivel as e:
            ctx["erro"] = str(e)
            return ctx
        papeis = d.get("papeis") or {}
        for m in d["modelos"]:
            m["papel_txt"] = papeis.get(m.get("papel"), m.get("papel"))
            m["miniatura_url"] = (st.origem_publica() + m["miniatura"]) if m.get("miniatura") else ""
            m["quando"] = _quando(m.get("criado"))
        ordem = list(papeis)
        biblioteca = sorted((m for m in d["modelos"] if m["status"] == "aprovado"),  # na ordem das cenas de um vídeo; os da IA primeiro
                            key=lambda m: (ordem.index(m["papel"]) if m.get("papel") in ordem else 99, m.get("origem") != "ia", m.get("nome") or ""))
        ctx.update(papeis=papeis, biblioteca=biblioteca, propostos=[m for m in d["modelos"] if m["status"] == "proposto"],
                   recusados=[m for m in d["modelos"] if m["status"] == "recusado"], motor=d.get("motor") or {},
                   diretor=d.get("diretor_arte") or {}, criando=(d.get("diretor_arte") or {}).get("status") == "criando modelo")
        return ctx


class MesaModeloAcaoView(LoginRequiredMixin, View):
    """Pedir um modelo novo ao Diretor de arte, ou aprovar/recusar o que a IA criou (só gestor)."""

    def post(self, request, acao, mid=""):
        if not eh_gestor(request.user):
            messages.error(request, "Só o gestor aprova modelos e pede modelos novos.")
            return redirect("captacao:mesa_modelos")
        try:
            if acao == "propor":
                st.chamar("POST", "/api/mesa/modelos/propor", json={"papel": request.POST.get("papel") or "gancho",
                                                                    "pedido": " ".join((request.POST.get("pedido") or "").split())[:300]})
                messages.success(request, "O Diretor de arte começou a criar. Em alguns minutos o modelo aparece aqui esperando você.")
            elif acao in ("aprovar", "recusar") and mid:
                st.chamar("POST", f"/api/mesa/modelos/{mid}/{acao}", json={"motivo": request.POST.get("motivo") or ""})
                messages.success(request, "Modelo aprovado: os próximos vídeos já podem usar." if acao == "aprovar" else "Modelo recusado.")
            else:
                raise Http404
        except st.StudioIndisponivel as e:
            messages.error(request, str(e))
        return redirect("captacao:mesa_modelos")


class MesaAgenteView(LoginRequiredMixin, View):
    """Liga, desliga ou roda agora um agente contínuo (Espião e Estrategista)."""

    def post(self, request, aid, acao):
        if acao in ("ligar", "desligar") and not eh_gestor(request.user):
            messages.error(request, "Só o gestor liga ou desliga os agentes.")
            return redirect("captacao:mesa")
        try:
            st.chamar("POST", f"/api/mesa/agentes/{aid}/{acao}", json={})
        except st.StudioIndisponivel as e:
            messages.error(request, str(e))
        if request.headers.get("HX-Request"):
            return render(request, "captacao/_mesa_quadro.html", contexto_mesa(request))
        return redirect("captacao:mesa")
