"""Conversas: a caixa de entrada do WhatsApp dentro do CRM (no estilo do Avise Aí): lista com abas e filtros,
conversa com barra de ações, funil na própria conversa, anexos, simulação de parcela, localização e notas."""
import io
import mimetypes
import re
from datetime import datetime, timedelta, timezone as fuso

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Count, Exists, OuterRef, Q, Subquery, Value
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from catalogo.models import Veiculo

from . import audio, classificacao, fotos, followup, funil, ia_atendimento, mensagens_carro, resumo_cliente, services, transcricao, utils, whatsapp
from .models import ConfigIA, Etiqueta, FollowUp, Historico, Lead, MensagemProgramada, ModeloWhatsApp, RespostaRapida, SugestaoIA, WhatsAppMensagem
from .views import Base, eh_gestor, leads_visiveis, trigger

ABAS = [("todas", "Todas"), ("meus", "Meus"), ("portais", "Portais"), ("arquivadas", "Arquivadas")]
FILTROS = [("todas", "Todas"), ("nao_lidas", "Não lidas"), ("minhas", "Minhas"), ("agendados", "Agendados"), ("programadas", "Programadas"),
           ("loja", "Esperando cliente"), ("cliente", "Cliente esperando"), ("sem_humano", "Sem humano"), ("sem_conversa", "Sem conversa")]
FILTROS_A_VISTA = ("todas", "nao_lidas", "cliente")     # os demais ficam no botão "Mais"
LIMITE_ARQUIVO = 16 * 1024 * 1024
REACOES = ["👍", "❤️", "😂", "😮", "😢", "🙏"]
INLINE = {"image/jpeg", "image/png", "image/webp", "image/gif", "audio/ogg", "audio/mpeg", "audio/mp4", "audio/aac", "audio/amr",
          "audio/webm", "audio/wav", "video/mp4", "video/3gpp", "video/webm", "application/pdf"}


def _conversas(user, filtro="todas", q="", tag="", aba="todas", etapa=""):
    msgs = WhatsAppMensagem.objects.filter(lead=OuterRef("pk")).order_by("-criado_em", "-id")
    humano = WhatsAppMensagem.objects.filter(lead=OuterRef("pk"), direcao="out", usuario__isnull=False)
    # desde quando o cliente espera: a primeira mensagem dele depois da última resposta que saiu
    ultima_saida = (WhatsAppMensagem.objects.filter(lead=OuterRef(OuterRef("pk")), direcao="out").exclude(status="failed")
                    .order_by("-criado_em").values("criado_em")[:1])
    espera = (WhatsAppMensagem.objects.filter(lead=OuterRef("pk"), direcao="in",
                                              criado_em__gt=Coalesce(Subquery(ultima_saida), Value(datetime(2000, 1, 1, tzinfo=fuso.utc))))
              .order_by("criado_em").values("criado_em")[:1])
    qs = (leads_visiveis(user).filter(mensagens_wa__isnull=(filtro == "sem_conversa")).distinct()
          .annotate(ultima=Subquery(msgs.values("criado_em")[:1]), ultima_dir=Subquery(msgs.values("direcao")[:1]),
                    ultimo_texto=Subquery(msgs.values("texto")[:1]),
                    espera_desde=Subquery(espera),
                    nao_lidas=Count("mensagens_wa", filter=Q(mensagens_wa__direcao="in", mensagens_wa__lida=False)),
                    tem_humano=Exists(humano)))
    qs = qs.filter(arquivada=True) if aba == "arquivadas" else qs.filter(arquivada=False)
    if aba == "meus":
        qs = qs.filter(vendedor=user)
    elif aba == "portais":
        qs = qs.filter(portal__gt="")
    if filtro == "nao_lidas":
        qs = qs.filter(Q(nao_lidas__gt=0) | Q(marcada_nao_lida=True))
    elif filtro == "minhas":
        qs = qs.filter(vendedor=user)
    elif filtro == "cliente":
        qs = qs.filter(espera_desde__isnull=False)
    elif filtro == "loja":
        qs = qs.filter(ultima_dir="out")
    elif filtro == "programadas":
        qs = qs.filter(programadas__status="pendente")
    elif filtro == "agendados":
        qs = qs.filter(etapa="visita")
    elif filtro == "sem_humano":
        qs = qs.filter(tem_humano=False)
    elif filtro == "sem_conversa":          # leads (ex.: da OLX) que ainda não trocaram nenhuma mensagem
        qs = qs.exclude(etapa__in=funil.fechadas()).exclude(nao_contatar=True)
    if tag.isdigit():
        qs = qs.filter(etiquetas__pk=int(tag))
    if etapa:
        qs = qs.filter(etapa=etapa)
    q = (q or "").strip()
    if q:
        dig = utils.so_digitos(q)
        cond = Q(nome__icontains=q)
        if dig:
            cond |= Q(telefone__contains=dig)
        qs = qs.filter(cond)
    ordem = ("-fixada", "espera_desde") if filtro == "cliente" else ("-fixada", "-ultima")     # quem espera há mais tempo primeiro
    return qs.prefetch_related("etiquetas").select_related("vendedor").order_by(*ordem)


def total_nao_lidas(user):
    return (WhatsAppMensagem.objects.filter(direcao="in", lida=False, lead__in=leads_visiveis(user)).values("lead").distinct().count())


class ConversasView(Base, TemplateView):
    template_name = "captacao/conversas.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        g = self.request.GET
        ctx.update(filtros=FILTROS, filtro=g.get("f", "todas"), abas=ABAS, aba=g.get("aba", "todas"), lead_id=g.get("lead", ""),
                   grupos_etiquetas=classificacao.grupos_do_menu(), tag=g.get("tag", ""), etapas=funil.choices(),
                   etapa=g.get("etapa", ""), api=whatsapp.configurado())
        return ctx


# mensagens sem texto (mídia) aparecem na lista com ícone, em vez de "[áudio]"
MIDIAS = {"[áudio]": ("Áudio", "s-mic"), "[imagem]": ("Foto", "s-image"), "[vídeo]": ("Vídeo", "s-image"),
          "[figurinha]": ("Figurinha", "s-image"), "[documento]": ("Documento", "s-doc")}


def _espera(desde, agora):
    """("12 min", "warn"): há quanto tempo o cliente espera. Verde até 5 min, amarelo até 30, depois vermelho."""
    minutos = max(1, int((agora - desde).total_seconds() // 60))
    texto = f"{minutos} min" if minutos < 60 else f"{minutos // 60} h" if minutos < 1440 else f"{minutos // 1440} d"
    return texto, "ok" if minutos < 5 else "warn" if minutos < 30 else "late"


class ListaView(Base, View):
    def get(self, request):
        g = request.GET
        filtro, aba = g.get("f", "todas"), g.get("aba", "todas")
        q, tag, etapa = g.get("q", ""), g.get("tag", ""), g.get("etapa", "")
        itens = list(_conversas(request.user, filtro, q, tag, aba, etapa)[:200])
        agora = timezone.now()
        for l in itens:
            l.hoje = timezone.localtime(l.ultima).date() == timezone.localdate() if l.ultima else True
            l.cor_etapa = funil.cor(l.etapa)
            l.nome_etapa = funil.nome(l.etapa)
            l.cor_av = AVATARES[l.pk % len(AVATARES)]
            l.previa, l.previa_icone = MIDIAS.get(l.ultimo_texto, (l.ultimo_texto or "", ""))
            l.espera, l.espera_cor = _espera(l.espera_desde, agora) if l.espera_desde else ("", "")
        contagem = {k: _conversas(request.user, k, q, tag, aba, etapa).count() for k in ("nao_lidas", "cliente")}
        nomes = dict(FILTROS)
        return render(request, "captacao/_conversas_lista.html", {
            "itens": itens, "filtro": filtro, "abas": ABAS, "aba": aba, "tag": tag,
            "a_vista": [(k, nomes[k], contagem.get(k)) for k in FILTROS_A_VISTA],
            "outros": [(k, n) for k, n in FILTROS if k not in FILTROS_A_VISTA],
            "escolhido": nomes.get(filtro, "") if filtro not in FILTROS_A_VISTA else "",
            "ativo": g.get("lead", ""), "q": q, "etapa": etapa})


AVATARES = ["#ec4899", "#a855f7", "#22c55e", "#3b82f6", "#f59e0b", "#14b8a6", "#ef4444", "#6366f1"]


def _eventos_e_mensagens(lead, msgs):
    """Mensagens + eventos do funil (mudança de etapa, atendente, notas) na ordem do tempo, como no Avise Aí."""
    itens = [{"t": "msg", "m": m, "quando": m.criado_em} for m in msgs]
    if msgs:
        ini = msgs[0].criado_em
        for h in lead.historico.select_related("usuario").filter(criado_em__gte=ini, tipo__in=[Historico.Tipo.ETAPA, Historico.Tipo.NOTA,
                                                                                               Historico.Tipo.CONSULTOR])[:60]:
            if h.tipo == Historico.Tipo.ETAPA:
                txt = f"Etapa: {funil.nome(h.de_etapa)} → {funil.nome(h.para_etapa)}"
            else:
                txt = h.texto
            quem = (h.usuario.first_name or h.usuario.username) if h.usuario else ""
            itens.append({"t": "ev", "texto": txt, "quem": quem, "quando": h.criado_em})
    itens.sort(key=lambda i: i["quando"])
    return itens


def _contexto_conversa(request, lead, erro=""):
    msgs = list(lead.mensagens_wa.select_related("usuario", "resposta_a").order_by("-criado_em", "-id")[:80])[::-1]
    fu = followup.ativo_do_lead(lead)
    if fu:
        fu.pos, fu.total = followup.posicao(fu)
    etapa = funil.mapa().get(lead.etapa)
    carros = list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA, total_fotos__gt=0).order_by("marca", "modelo"))
    return {**_resumo(lead, carros), **_estado_ia(lead), "ia_modo": ConfigIA.obter().modo, "ia_modos": Lead._meta.get_field("ia_modo").choices,
            "lead": lead, "itens": _eventos_e_mensagens(lead, msgs), "api": whatsapp.configurado(), "conectado": whatsapp.conectado(),
            "rapidas": RespostaRapida.objects.all(), "modelos": ModeloWhatsApp.objects.filter(status="APPROVED"), "reacoes": REACOES,
            "carros": carros,
            "erro": erro, "grupos_etiquetas": classificacao.grupos_do_menu(), "programadas": lead.programadas.filter(status="pendente"), "fu": fu,
            "etapas_lista": funil.todas(), "etapa_atual": etapa, "cor_av": AVATARES[lead.pk % len(AVATARES)],
            "atendentes": get_user_model().objects.filter(is_active=True).order_by("first_name", "username"),
            "gestor": eh_gestor(request.user)}


def _resumo(lead, carros):
    return {"resumo": resumo_cliente.itens(lead), "resumo_campos": resumo_cliente.campos(lead),
            "carro_do_lead": next((c for c in carros if c.pk == lead.veiculo_id), None)}


def _sugestao_pendente(lead):
    """Resposta que a IA preparou para a última mensagem do cliente (só vale enquanto ninguém respondeu)."""
    s = lead.sugestoes_ia.filter(status=SugestaoIA.Status.PENDENTE).select_related("gatilho").first()
    if s and lead.mensagens_wa.filter(direcao="out", criado_em__gt=s.gatilho.criado_em).exists():
        return None
    return s


def _estado_ia(lead):
    """Contexto da caixa de sugestão: a sugestão pendente ou o que a IA está fazendo agora."""
    ctx = {"lead": lead, "sugestao": _sugestao_pendente(lead), "ia_trabalhando": ""}
    if not ctx["sugestao"]:
        s = lead.sugestoes_ia.filter(status__in=[SugestaoIA.Status.GERANDO, SugestaoIA.Status.AGUARDANDO],
                                     criado_em__gte=timezone.now() - timedelta(minutes=3)).first()
        ctx["ia_trabalhando"] = s.status if s else ""
    return ctx


def _marcar_lidas(lead):
    nao = list(lead.mensagens_wa.filter(direcao="in", lida=False))
    if nao:
        lead.mensagens_wa.filter(direcao="in", lida=False).update(lida=True)
        whatsapp.confirmar_leitura(nao)
    if lead.marcada_nao_lida:
        lead.marcada_nao_lida = False
        lead.save(update_fields=["marcada_nao_lida"])


class SugestaoIAView(Base, View):
    def get(self, request, pk):
        lead = self.lead(request, pk)
        return render(request, "captacao/_sugestao_ia.html", _estado_ia(lead))


class ConversaView(Base, View):
    def get(self, request, pk):
        lead = self.lead(request, pk)
        _marcar_lidas(lead)
        return render(request, "captacao/_conversa.html", _contexto_conversa(request, lead))


class MensagensView(Base, View):
    """Só as bolhas (atualiza sozinha a cada poucos segundos)."""
    def get(self, request, pk):
        lead = self.lead(request, pk)
        _marcar_lidas(lead)
        return render(request, "captacao/_mensagens.html", _contexto_conversa(request, lead))


def _resposta(request, lead, erro=""):
    r = render(request, "captacao/_conversa.html", _contexto_conversa(request, lead, erro))
    return trigger(r, conversasAtualizar=1)


class EnviarView(Base, View):
    def post(self, request, pk):
        lead = self.lead(request, pk)
        texto = (request.POST.get("texto") or "").strip()[:1500]
        if not texto:
            return _resposta(request, lead)
        if lead.nao_contatar:
            return _resposta(request, lead, "Este cliente pediu para não receber mensagens.")
        try:
            sid = request.POST.get("sugestao", "")
            sug = lead.sugestoes_ia.filter(pk=sid).first() if sid.isdigit() else None
            ia_atendimento.enviar_resposta(sug, lead, texto, request.user, "", _citada(request, lead))
            services.marcar_atendimento(lead, request.user)
            if sug:
                ia_atendimento.registrar_envio(sug.pk, texto)
        except whatsapp.WhatsAppErro as e:
            return _resposta(request, lead, str(e))
        return _resposta(request, lead)


def _citada(request, lead):
    pk = request.POST.get("responder", "")
    return lead.mensagens_wa.filter(pk=pk).exclude(wamid="").first() if pk.isdigit() else None


class MensagemAcaoView(Base, View):
    """Reagir a uma mensagem ou apagar para todos (acao = reagir | apagar)."""
    def post(self, request, pk, acao):
        m = get_object_or_404(WhatsAppMensagem.objects.select_related("lead"), pk=pk, lead__in=leads_visiveis(request.user))
        try:
            if acao == "reagir":
                emoji = request.POST.get("emoji", "")
                if emoji and emoji not in REACOES:
                    return HttpResponse(status=400)
                whatsapp.reagir(m, emoji)
            elif acao == "apagar":
                whatsapp.apagar(m, request.user)
            else:
                return HttpResponse(status=404)
        except whatsapp.WhatsAppErro as e:
            return _resposta(request, m.lead, str(e))
        return _resposta(request, m.lead)


class EnviarArquivoView(Base, View):
    """Anexo (foto, vídeo, áudio ou documento) enviado pelo CRM."""
    def post(self, request, pk):
        lead = self.lead(request, pk)
        arq = request.FILES.get("arquivo")
        if not arq:
            return _resposta(request, lead, "Escolha um arquivo.")
        if lead.nao_contatar:
            return _resposta(request, lead, "Este cliente pediu para não receber mensagens.")
        if arq.size > LIMITE_ARQUIVO:
            return _resposta(request, lead, "O arquivo passa de 16 MB.")
        conteudo, nome, mime = arq.read(), arq.name, arq.content_type or "application/octet-stream"
        try:
            if request.POST.get("gravado"):                 # gravação do microfone: converte para OGG/Opus (mensagem de voz)
                conteudo, nome, mime = audio.para_ogg_opus(conteudo, mime), "audio.ogg", "audio/ogg"
            whatsapp.enviar_arquivo(lead, conteudo, nome, mime, (request.POST.get("legenda") or "")[:900], request.user,
                                    resposta_a=_citada(request, lead))
            services.marcar_atendimento(lead, request.user)
        except (whatsapp.WhatsAppErro, audio.ErroAudio) as e:
            return _resposta(request, lead, str(e))
        return _resposta(request, lead)


class ModeloEnvioView(Base, View):
    def post(self, request, pk):
        lead = self.lead(request, pk)
        modelo = ModeloWhatsApp.objects.filter(pk=request.POST.get("modelo", ""), status="APPROVED").first() if request.POST.get("modelo", "").isdigit() else None
        if not modelo:
            return _resposta(request, lead, "Escolha um modelo aprovado.")
        if lead.nao_contatar:
            return _resposta(request, lead, "Este cliente pediu para não receber mensagens.")
        try:
            whatsapp.enviar_modelo(lead, modelo, request.user)
            services.marcar_atendimento(lead, request.user)
        except whatsapp.WhatsAppErro as e:
            return _resposta(request, lead, str(e))
        return _resposta(request, lead)


class CarroFormView(Base, View):
    """Janela "Enviar carro": escolhe ou troca o carro, ajusta o texto e decide entre só a capa ou todas as fotos."""
    def get(self, request, pk):
        lead = self.lead(request, pk)
        carros = list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA, total_fotos__gt=0).order_by("marca", "modelo"))
        pedido = request.GET.get("carro", "")
        carro = next((c for c in carros if str(c.pk) == pedido), None) or next((c for c in carros if c.pk == lead.veiculo_id), None) or (carros[0] if carros else None)
        capas = fotos.capas([c.pk for c in carros]) if carros else {}
        return render(request, "captacao/_enviar_carro.html", {
            "lead": lead, "carros": carros, "carro": carro, "legenda": mensagens_carro.legenda(carro, lead) if carro else "",
            "n_fotos": min(carro.total_fotos, mensagens_carro.MAX_FOTOS) if carro else 0,
            "capa": capas.get(carro.pk) if carro else None})


class CarroEnvioView(Base, View):
    """Manda o carro: a capa com o texto, ou todas as fotos (o texto vai na primeira)."""
    def post(self, request, pk):
        lead = self.lead(request, pk)
        carro = Veiculo.objects.filter(pk=request.POST.get("carro", "")).first() if request.POST.get("carro", "").isdigit() else None
        if not carro:
            return _resposta(request, lead, "Escolha um carro.")
        if lead.nao_contatar:
            return _resposta(request, lead, "Este cliente pediu para não receber mensagens.")
        legenda = (request.POST.get("legenda") or "").strip()[:1000] or mensagens_carro.legenda(carro, lead)
        todas = request.POST.get("modo") == "completo"
        try:
            lista = mensagens_carro.fotos_do_carro(carro, mensagens_carro.MAX_FOTOS if todas else 1)
            if lista:
                for i, f in enumerate(lista):
                    whatsapp.enviar_imagem(lead, mensagens_carro.url_foto(f), legenda if i == 0 else "", request.user)
            else:
                whatsapp.enviar_texto(lead, legenda, request.user)
            if not lead.veiculo_id:
                lead.veiculo = carro
                lead.carro_texto = f"{carro.marca_fmt} {carro.modelo_fmt} {carro.ano} · {utils.preco_brl(carro.valor_venda)}"
                lead.save(update_fields=["veiculo", "carro_texto", "atualizado_em"])
            services.marcar_atendimento(lead, request.user)
        except whatsapp.WhatsAppErro as e:
            return _resposta(request, lead, str(e))
        r = render(request, "captacao/_conversa.html", _contexto_conversa(request, lead))
        return trigger(r, conversasAtualizar=1, fecharDlg=1)


class NotaInternaView(Base, View):
    def post(self, request, pk):
        lead = self.lead(request, pk)
        services.adicionar_nota(lead, request.POST.get("texto", ""), request.user)
        return _resposta(request, lead)


class EtapaView(Base, View):
    """Muda a etapa pela própria conversa (etapas que pedem dados extras abrem o formulário)."""
    def post(self, request, pk):
        lead = self.lead(request, pk)
        etapa = request.POST.get("etapa", "")
        if funil.com_form(etapa):
            return HttpResponse(status=400)
        try:
            services.mudar_etapa(lead, etapa, request.user)
        except services.RegraErro as e:
            return _resposta(request, lead, str(e))
        return _resposta(request, lead)


# ---- barra de ações da conversa -----------------------------------------------------------------
class AcaoConversaView(Base, View):
    """acao = atendente | fixar | nao_lida | finalizar | comentario | pausar_followup | renomear | resumo"""
    def post(self, request, pk, acao):
        lead = self.lead(request, pk)
        p = request.POST
        if acao == "atendente":
            novo = get_user_model().objects.filter(pk=p.get("atendente", "")).first() if p.get("atendente", "").isdigit() else None
            if not eh_gestor(request.user) and novo and novo.pk != request.user.pk:
                novo = request.user
            services.trocar_consultor(lead, novo, request.user)
        elif acao == "fixar":
            lead.fixada = not lead.fixada
            lead.save(update_fields=["fixada", "atualizado_em"])
        elif acao == "nao_lida":
            lead.marcada_nao_lida = True
            lead.save(update_fields=["marcada_nao_lida"])
            return HttpResponse(status=204, headers={"HX-Trigger": "conversasAtualizar"})
        elif acao == "finalizar":
            lead.arquivada = not lead.arquivada
            lead.save(update_fields=["arquivada", "atualizado_em"])
            services.adicionar_nota(lead, "Conversa finalizada" if lead.arquivada else "Conversa reaberta", request.user)
        elif acao == "comentario":
            lead.comentario_fixo = (p.get("texto") or "").strip()[:300]
            lead.save(update_fields=["comentario_fixo", "atualizado_em"])
        elif acao == "renomear":
            nome = (p.get("nome") or "").strip()[:120]
            if nome:
                lead.nome = nome
                lead.save(update_fields=["nome", "atualizado_em"])
        elif acao == "resumo":
            resumo_cliente.salvar(lead, p, list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA, total_fotos__gt=0)))
        elif acao == "ia_descartar":
            s = _sugestao_pendente(lead)
            if s:
                ia_atendimento.descartar(s.pk)
        elif acao == "ia_modo":
            modo = p.get("modo", "")
            if modo in ("", "desligado", "sugerir", "automatico"):
                lead.ia_modo, lead.ia_pausada, lead.ia_passou_em = modo, False, None
                lead.ia_retomada_em = timezone.now() if modo in ("sugerir", "automatico") else None
                lead.save(update_fields=["ia_modo", "ia_pausada", "ia_passou_em", "ia_retomada_em", "atualizado_em"])
                services.adicionar_nota(lead, f"IA nesta conversa: {lead.get_ia_modo_display()}", request.user)
        elif acao == "ia_pausar":
            lead.ia_pausada = not lead.ia_pausada
            if not lead.ia_pausada:
                lead.ia_passou_em, lead.ia_retomada_em = None, timezone.now()   # voltar a ligar também reabre depois de a IA ter passado a conversa
            lead.save(update_fields=["ia_pausada", "ia_passou_em", "ia_retomada_em", "atualizado_em"])
            services.adicionar_nota(lead, "IA pausada nesta conversa" if lead.ia_pausada else "IA liberada nesta conversa", request.user)
        elif acao == "pausar_followup":
            fu = lead.followups.filter(status__in=["ativo", "pausado"]).first()
            if fu:
                (followup.retomar if fu.status == "pausado" else followup.pausar)(fu, request.user)
        else:
            return HttpResponse(status=404)
        return _resposta(request, lead)


class SimularView(Base, View):
    """Texto pronto com a simulação de parcela do carro do lead (vai para a caixa de mensagem para revisar e enviar)."""
    def get(self, request, pk):
        lead = self.lead(request, pk)
        v = lead.veiculo
        if not v or not v.valor_venda:
            return JsonResponse({"texto": "", "erro": "Defina o carro de interesse na ficha para simular a parcela."})
        parcela, entrada = utils.parcela_estimada(v.valor_venda, settings.FINANCIAMENTO_ENTRADA_PCT, settings.FINANCIAMENTO_PARCELAS,
                                                  settings.FINANCIAMENTO_TAXA_AM)
        carro = f"{v.marca_fmt} {v.modelo_fmt} {v.ano}"
        texto = (f"Simulação do {carro} ({utils.preco_brl(v.valor_venda)}): entrada de {utils.preco_brl(entrada)} "
                 f"({settings.FINANCIAMENTO_ENTRADA_PCT}%) e {settings.FINANCIAMENTO_PARCELAS}x de {utils.preco_brl(parcela)}*. "
                 "*Valores estimados, sujeitos à análise de crédito. Posso preparar uma simulação com a entrada que você preferir.")
        return JsonResponse({"texto": texto})


class LocalizacaoView(Base, View):
    def get(self, request, pk):
        self.lead(request, pk)
        loja = settings.LOJA
        return JsonResponse({"texto": f"Estamos na {loja.get('endereco', '')}. Como chegar: {loja.get('mapa_url', '')}\n{loja.get('horario', '')}".strip()})


class NovaConversaView(Base, View):
    """Botão '+': abre uma conversa com um contato existente ou cria o contato pelo número."""
    def get(self, request):
        return render(request, "captacao/_nova_conversa.html", {"erro": ""})

    def post(self, request):
        p = request.POST
        tel = utils.normalizar_telefone(p.get("telefone", ""))
        nome = (p.get("nome") or "").strip()
        if not tel:
            return render(request, "captacao/_nova_conversa.html", {"erro": "Informe um telefone válido com DDD.", "dados": p})
        lead = Lead.objects.filter(telefone=tel).order_by("-criado_em").first()
        if not lead:
            if whatsapp.verificar_numero(tel) is False:
                return render(request, "captacao/_nova_conversa.html", {"erro": "Este número não tem WhatsApp.", "dados": p})
            if not nome:
                return render(request, "captacao/_nova_conversa.html", {"erro": "Informe o nome do contato.", "dados": p})
            lead = services.criar_lead_manual(nome, tel, None, Lead.Origem.WHATSAPP, request.user)
        r = HttpResponse(status=204)
        r["HX-Redirect"] = f"/conversas/?lead={lead.pk}"
        return r


class MidiaView(Base, View):
    """Mostra a imagem/áudio/vídeo/documento da conversa (só para quem está logado e pode ver o lead).
    O arquivo vem de um desconhecido: só tipos inofensivos abrem na tela, o resto é baixado."""
    def get(self, request, pk):
        m = get_object_or_404(WhatsAppMensagem, pk=pk, lead__in=leads_visiveis(request.user))
        if not m.midia_id:
            raise Http404
        try:
            dados, mime = whatsapp.baixar_midia(m)
        except whatsapp.WhatsAppErro as e:
            return HttpResponse(str(e), status=404)
        seguro = mime in INLINE
        nome = re.sub(r"[^\w. -]", "_", m.texto if m.tipo == "document" else "")[:80] or f"arquivo-{m.pk}{mimetypes.guess_extension(mime) or ''}"
        r = FileResponse(io.BytesIO(dados), content_type=mime if seguro else "application/octet-stream",
                         as_attachment=not seguro, filename=nome)
        r["Cache-Control"] = "private, max-age=3600"
        r["X-Content-Type-Options"] = "nosniff"
        return r


class TranscreverView(Base, View):
    """Botão "Transcrever" do áudio (qualquer áudio da conversa, do cliente ou da loja): devolve o bloco com o texto."""
    def post(self, request, pk):
        m = get_object_or_404(WhatsAppMensagem, pk=pk, tipo="audio", lead__in=leads_visiveis(request.user))
        erro = ""
        if not m.transcricao:
            if not settings.GEMINI_API_KEY:
                erro = "A transcrição não está configurada."
            elif not transcricao.transcrever(m):
                erro = "Não consegui transcrever agora. Tente de novo em instantes."
            m.refresh_from_db()
        return render(request, "captacao/_transcricao.html", {"m": m, "erro": erro})


class BadgeView(Base, View):
    """Número de conversas não lidas no menu (atualiza sozinho)."""
    def get(self, request):
        n = total_nao_lidas(request.user)
        return HttpResponse(f'<b class="pt">{n}</b>' if n else "")
