"""Tela da IA de atendimento (Configurações): modo, horários, prompt e resultados. Só gestor."""
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect
from django.utils import timezone
from django.views.generic import TemplateView

from . import ia_atendimento
from .models import ConfigIA, Lead, MelhoriaIA, PromptIA, SugestaoIA
from .views_anuncios import SoGestor


def _hora(valor, padrao):
    try:
        return min(23, max(0, int(valor)))
    except (TypeError, ValueError):
        return padrao


class IAView(SoGestor, TemplateView):
    template_name = "captacao/ia.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        cfg = ConfigIA.obter()
        desde = timezone.now() - timedelta(days=30)
        cont = dict(SugestaoIA.objects.filter(criado_em__gte=desde).values_list("status").annotate(n=Count("pk")))
        S = SugestaoIA.Status
        usadas, editadas, descartadas, auto = (cont.get(x, 0) for x in (S.USADA, S.EDITADA, S.DESCARTADA, S.AUTOMATICA))
        decididas = usadas + editadas + descartadas
        ctx.update(cfg=cfg, modos=ConfigIA.Modo.choices, prompt=ia_atendimento.prompt_ativo(), versoes=PromptIA.objects.all()[:8],
                   chave_ok=ia_atendimento.disponivel(), na_janela=cfg.na_janela_automatica(),
                   usadas=usadas, editadas=editadas, descartadas=descartadas, auto=auto, falhas=cont.get(S.FALHOU, 0),
                   pct_aprovada=round(100 * (usadas + editadas) / decididas) if decididas else None,
                   n_melhorias=MelhoriaIA.objects.filter(status="pendente").count(),
                   passou=Lead.objects.filter(ia_passou_em__gte=desde).count(),
                   recentes=SugestaoIA.objects.select_related("lead")[:15])
        return ctx

    def post(self, request, *a, **kw):
        p, cfg = request.POST, ConfigIA.obter()
        if p.get("modo") in dict(ConfigIA.Modo.choices):
            cfg.modo = p["modo"]
        for campo, padrao in (("auto_das", 18), ("auto_ate", 6), ("visita_de", 8), ("visita_ate", 18), ("visita_ate_sabado", 17)):
            setattr(cfg, campo, _hora(p.get(campo), padrao))
        cfg.auto_domingo, cfg.visita_domingo = "auto_domingo" in p, "visita_domingo" in p
        cfg.vagas_por_horario = max(1, _hora(p.get("vagas_por_horario"), 2))
        cfg.antecedencia_h = _hora(p.get("antecedencia_h"), 2)
        cfg.max_trocas = max(2, _hora(p.get("max_trocas"), 10))
        cfg.save()
        texto = (p.get("prompt") or "").strip()
        atual = ia_atendimento.prompt_ativo()
        if texto and texto != atual.texto.strip():
            PromptIA.objects.filter(ativo=True).update(ativo=False)
            PromptIA.objects.create(versao=atual.versao + 1, texto=texto, criado_por=request.user, nota=(p.get("nota") or "")[:200])
        messages.success(request, "IA atualizada.")
        return redirect("captacao:ia")


class IAMelhoriasView(SoGestor, TemplateView):
    """Sugestões da IA: regras novas para o prompt, que só entram com a aprovação de uma pessoa."""
    template_name = "captacao/ia_melhorias.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(pendentes=MelhoriaIA.objects.filter(status="pendente"), historico=MelhoriaIA.objects.exclude(status="pendente")[:15],
                   material=ia_atendimento.material_da_analise())
        return ctx

    def post(self, request, *a, **kw):
        p = request.POST
        if p.get("acao") == "analisar":
            try:
                n = ia_atendimento.analisar()
                messages.success(request, f"{n} sugestão(ões) nova(s)." if n else "Ainda há poucas conversas corrigidas para sugerir algo (mínimo 3).")
            except ia_atendimento.ErroIA as e:
                messages.error(request, str(e))
            return redirect("captacao:ia_melhorias")
        m = MelhoriaIA.objects.filter(pk=p.get("id") or 0, status="pendente").first()
        if m and p.get("acao") == "aprovar":
            ia_atendimento.aprovar_melhoria(m, request.user, p.get("regra"))
            messages.success(request, "Aprovada: nova versão do prompt criada.")
        elif m and p.get("acao") == "recusar":
            m.status, m.decidido_em, m.decidido_por = "recusada", timezone.now(), request.user
            m.save()
        return redirect("captacao:ia_melhorias")
