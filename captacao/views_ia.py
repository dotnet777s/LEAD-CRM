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


def _num(valor, padrao, minimo=0, maximo=23):
    try:
        return min(maximo, max(minimo, int(valor)))
    except (TypeError, ValueError):
        return padrao


def _hora(valor, padrao):
    return _num(valor, padrao)


# botão da tela -> (modo da loja, "a qualquer hora" ou só no horário; None = não mexe)
MODOS = {"desligado": (ConfigIA.Modo.DESLIGADO, None), "sugerir": (ConfigIA.Modo.SUGERIR, None),
         "sempre": (ConfigIA.Modo.AUTOMATICO, True), "horario": (ConfigIA.Modo.AUTOMATICO, False),
         "automatico": (ConfigIA.Modo.AUTOMATICO, None)}          # "automatico" vem do formulário antigo
COR_STATUS = {"usada": "ok", "automatica": "ok", "editada": "info", "pendente": "warn", "aguardando": "warn", "gerando": "warn",
              "descartada": "", "expirada": "", "falhou": "ruim"}


def modo_atual(cfg):
    if cfg.modo == ConfigIA.Modo.AUTOMATICO:
        return "sempre" if cfg.auto_sempre else "horario"
    return cfg.modo


def estado(cfg):
    """O que a IA está fazendo agora, em palavras (cabeçalho da tela)."""
    if cfg.modo == ConfigIA.Modo.DESLIGADO:
        return {"cor": "", "titulo": "IA desligada", "texto": "Não responde nem sugere. Só atende as conversas em que você ligou a IA à mão."}
    if cfg.modo == ConfigIA.Modo.SUGERIR:
        return {"cor": "sugere", "titulo": "IA só sugerindo", "texto": "Prepara a resposta e o atendente revisa e envia. Nada sai sem uma pessoa."}
    if cfg.na_janela_automatica():
        quando = "a qualquer dia e hora" if cfg.auto_sempre else f"dentro do horário ({cfg.horario_txt()})"
        return {"cor": "ligada", "titulo": "IA respondendo sozinha", "texto": f"Envia a resposta na hora, {quando}. Quando alguém da loja escreve, ela para naquela conversa."}
    return {"cor": "espera", "titulo": "IA em espera", "texto": f"Fora do horário automático ({cfg.horario_txt()}). Até lá ela só sugere e o atendente envia."}


def cartoes(cfg):
    """Os quatro botões de modo: (valor, título, explicação, ícone, avisa antes de ligar)."""
    return [("desligado", "Desligada", "Não responde nem sugere.", "s-pause", False),
            ("sugerir", "Só sugere", "Prepara a resposta; o atendente revisa e envia.", "s-edit", False),
            ("sempre", "Responde sozinha", "Envia na hora, a qualquer dia e hora, sem esperar ninguém.", "s-bolt", True),
            ("horario", "Responde no horário", f"Sozinha {cfg.horario_txt()}. Fora dele, só sugere.", "s-hist", True)]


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
        recentes = list(SugestaoIA.objects.select_related("lead")[:15])
        for s in recentes:
            s.cor = COR_STATUS.get(s.status, "")
        ctx.update(cfg=cfg, estado=estado(cfg), modo_atual=modo_atual(cfg), cartoes=cartoes(cfg), prompt=ia_atendimento.prompt_ativo(),
                   versoes=PromptIA.objects.all()[:8], chave_ok=ia_atendimento.disponivel(),
                   usadas=usadas, editadas=editadas, descartadas=descartadas, auto=auto, falhas=cont.get(S.FALHOU, 0),
                   pct_aprovada=round(100 * (usadas + editadas) / decididas) if decididas else None,
                   n_melhorias=MelhoriaIA.objects.filter(status="pendente").count(),
                   passou=Lead.objects.filter(ia_passou_em__gte=desde).count(),
                   recentes=recentes)
        return ctx

    def post(self, request, *a, **kw):
        p, cfg = request.POST, ConfigIA.obter()
        escolha = MODOS.get(p.get("modo", ""))
        if escolha:
            cfg.modo = escolha[0]
            if escolha[1] is not None:
                cfg.auto_sempre = escolha[1]
        if p.get("acao") == "modo":                      # botões de cima: só trocam o modo, valem na hora
            cfg.save()
            avisos = {"desligado": "IA desligada.", "sugerir": "IA só sugerindo: o atendente aprova cada resposta.",
                      "sempre": "IA ligada: responde sozinha a qualquer dia e hora.", "horario": f"IA ligada: responde sozinha {cfg.horario_txt()}."}
            messages.success(request, avisos.get(p.get("modo"), "IA atualizada."))
            return redirect("captacao:ia")
        for campo, padrao in (("auto_das", 18), ("auto_ate", 6), ("visita_de", 8), ("visita_ate", 18), ("visita_ate_sabado", 17)):
            setattr(cfg, campo, _hora(p.get(campo), padrao))
        cfg.auto_domingo, cfg.visita_domingo = "auto_domingo" in p, "visita_domingo" in p
        cfg.vagas_por_horario = _num(p.get("vagas_por_horario"), 2, 1, 20)
        cfg.antecedencia_h = _num(p.get("antecedencia_h"), 2, 0, 48)
        cfg.max_trocas = _num(p.get("max_trocas"), 10, 2, 40)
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
                messages.success(request, f"{n} sugestão(ões) nova(s) para você decidir." if n else
                                 "Nada novo para sugerir agora (é preciso ter 3 respostas da IA comparadas ou 10 respostas da equipe, "
                                 "e as ideias repetidas ficam de fora).")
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
