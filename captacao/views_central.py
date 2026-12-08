"""Telas de apoio da central: contatos, agenda de visitas, modelos e respostas rápidas, campanhas e conexão do WhatsApp."""
import csv
import io
import re
from datetime import timedelta

from django.conf import settings
from django.db.models import ProtectedError, Q
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from catalogo import fonte
from . import campanhas, envios, followup, funil, modelos, services, utils, whatsapp
from .models import (Agendamento, Atividade, Campanha, Etiqueta, FollowUpConfig, Historico, Lead, ModeloWhatsApp, Profissional,
                     RespostaRapida, WhatsAppConexao)
from .views import Base, eh_gestor, leads_visiveis, trigger

PAGINA = 100


# ---------------------------------------------------------------- contatos
def _filtrar_contatos(user, p):
    qs = leads_visiveis(user)
    q = (p.get("q") or "").strip()
    if q:
        dig = utils.so_digitos(q)
        cond = Q(nome__icontains=q) | Q(email__icontains=q)
        if dig:
            cond |= Q(telefone__contains=dig)
        qs = qs.filter(cond)
    if p.get("origem") in Lead.Origem.values:
        qs = qs.filter(origem=p["origem"])
    if p.get("etapa") in funil.chaves():
        qs = qs.filter(etapa=p["etapa"])
    if (p.get("etiqueta") or "").isdigit():
        qs = qs.filter(etiquetas__pk=int(p["etiqueta"]))
    if p.get("nc") == "1":
        qs = qs.filter(nao_contatar=True)
    return qs.order_by("nome")


class ContatosView(Base, TemplateView):
    template_name = "captacao/contatos.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        p = self.request.GET
        qs = _filtrar_contatos(self.request.user, p)
        try:
            pag = max(1, int(p.get("p", 1)))
        except ValueError:
            pag = 1
        total = qs.count()
        ctx.update(contatos=qs.prefetch_related("etiquetas")[(pag - 1) * PAGINA: pag * PAGINA], total=total, pag=pag, tem_mais=total > pag * PAGINA,
                   q=p.get("q", ""), origem=p.get("origem", ""), etapa=p.get("etapa", ""), nc=p.get("nc", ""),
                   etiquetas=Etiqueta.objects.filter(interna=False), etiqueta=p.get("etiqueta", ""),
                   origens=Lead.Origem.choices, etapas=funil.choices(), importado=p.get("importado"), ignorados=p.get("ignorados"),
                   gestor=eh_gestor(self.request.user))
        return ctx


class ContatosExportarView(Base, View):
    def get(self, request):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        r = HttpResponse(content_type="text/csv; charset=utf-8")
        r["Content-Disposition"] = 'attachment; filename="contatos-topcar.csv"'
        r.write("﻿")
        w = csv.writer(r, delimiter=";")
        w.writerow(["nome", "telefone", "email", "origem", "etapa", "carro", "criado_em"])
        for l in _filtrar_contatos(request.user, request.GET).iterator():
            w.writerow([l.nome, l.telefone, l.email, l.get_origem_display(), l.get_etapa_display(), l.carro_texto,
                        timezone.localtime(l.criado_em).strftime("%d/%m/%Y %H:%M")])
        return r


class ContatosImportarView(Base, View):
    """CSV com colunas nome e telefone (separador , ou ;). Telefones já cadastrados são ignorados."""
    def post(self, request):
        arq = request.FILES.get("arquivo")
        if not arq or arq.size > 2_000_000:
            return redirect("captacao:contatos")
        texto = arq.read().decode("utf-8-sig", errors="replace")
        sep = ";" if texto.splitlines()[0].count(";") >= texto.splitlines()[0].count(",") else ","
        novos = ign = 0
        for linha in csv.DictReader(io.StringIO(texto), delimiter=sep):
            l = {(k or "").strip().lower(): (v or "").strip() for k, v in linha.items()}
            tel = utils.normalizar_telefone(l.get("telefone") or l.get("celular") or l.get("whatsapp") or "")
            nome = l.get("nome") or l.get("name") or ""
            if not tel or not nome or Lead.objects.filter(telefone=tel).exists():
                ign += 1
                continue
            niver = None
            for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
                try:
                    from datetime import datetime as _dt
                    niver = _dt.strptime(l.get("aniversario") or "", fmt).date()
                    break
                except ValueError:
                    pass
            lead = Lead.objects.create(nome=nome[:120], telefone=tel, origem=Lead.Origem.OUTRO, email=(l.get("email") or "")[:254],
                                       etapa=Lead.Etapa.NOVO, aniversario=niver)
            Historico.objects.create(lead=lead, tipo=Historico.Tipo.CRIADO, usuario=request.user, texto="Importado por planilha")
            novos += 1
        return redirect(f"/contatos/?importado={novos}&ignorados={ign}")


# ---------------------------------------------------------------- agenda
class AgendaView(Base, TemplateView):
    template_name = "captacao/agenda.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        hoje = timezone.localdate()
        try:
            desloc = int(self.request.GET.get("s", 0))
        except ValueError:
            desloc = 0
        ini = hoje - timedelta(days=hoje.weekday()) + timedelta(weeks=desloc)
        fim = ini + timedelta(days=7)
        leads = (leads_visiveis(self.request.user).filter(visita_em__date__gte=ini, visita_em__date__lt=fim)
                 .exclude(etapa__in=[Lead.Etapa.PERDIDO]).order_by("visita_em"))
        agend = list(Agendamento.objects.select_related("lead", "profissional", "atividade").prefetch_related("mensagens")
                     .filter(lead__in=leads_visiveis(self.request.user), inicio__date__gte=ini, inicio__date__lt=fim).exclude(status="cancelado"))
        com_agend = {(a.lead_id, a.inicio) for a in agend}
        from . import agendamentos
        for a in agend:
            for m in a.mensagens.all():
                m.link = agendamentos.link_manual(a, m.tipo)
        dias = []
        for i in range(7):
            d = ini + timedelta(days=i)
            dias.append({"data": d, "hoje": d == hoje,
                         "visitas": [l for l in leads if timezone.localtime(l.visita_em).date() == d and (l.pk, l.visita_em) not in com_agend],
                         "agendamentos": [a for a in agend if timezone.localtime(a.inicio).date() == d]})
        atrasadas = (leads_visiveis(self.request.user).filter(etapa=Lead.Etapa.VISITA, visita_em__lt=timezone.now() - timedelta(hours=2))
                     .order_by("visita_em")[:30])
        ctx.update(dias=dias, ini=ini, fim=fim - timedelta(days=1), s=desloc, atrasadas=atrasadas,
                   total=sum(len(d["visitas"]) + len(d["agendamentos"]) for d in dias),
                   profissionais=Profissional.objects.filter(ativo=True), atividades=Atividade.objects.filter(ativa=True),
                   contatos=leads_visiveis(self.request.user).exclude(telefone="").order_by("nome")[:600], erro=self.request.GET.get("erro", ""),
                   lead_pre=self.request.GET.get("lead", ""))
        return ctx


class VisitaResultadoView(Base, View):
    """Depois da visita: 'compareceu' avança para Compareceu; 'faltou' volta o lead para atendimento com nota."""
    def post(self, request, pk, resultado):
        lead = self.lead(request, pk)
        try:
            if resultado == "compareceu":
                services.mudar_etapa(lead, Lead.Etapa.COMPARECEU, request.user)
            elif resultado == "faltou":
                services.adicionar_nota(lead, f"Não compareceu à visita de {timezone.localtime(lead.visita_em):%d/%m %H:%M}"
                                        if lead.visita_em else "Não compareceu à visita", request.user)
                services.mudar_etapa(lead, Lead.Etapa.ATENDIMENTO, request.user)
                followup.iniciar(lead)
            else:
                return HttpResponse(status=404)
        except services.RegraErro as e:
            return HttpResponse(str(e), status=400)
        return redirect(request.META.get("HTTP_REFERER") or "captacao:agenda")


# ---------------------------------------------------------------- modelos e respostas rápidas
class ModelosView(Base, TemplateView):
    template_name = "captacao/modelos.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(modelos=ModeloWhatsApp.objects.all(), rapidas=RespostaRapida.objects.all(), gestor=eh_gestor(self.request.user),
                   msg=self.request.GET.get("msg", ""), erro=self.request.GET.get("erro", ""), variaveis=modelos.VARIAVEIS)
        return ctx


class ModelosAcaoView(Base, View):
    def post(self, request, acao):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        p = request.POST
        try:
            if acao == "criar":
                nome = re.sub(r"[^a-z0-9_]", "_", utils.sem_acento(p.get("nome", "")).lower().strip())[:100]
                texto = (p.get("corpo") or "").strip()
                if not nome or not texto or len(texto) > 1024:
                    raise whatsapp.WhatsAppErro("Informe o nome e o texto (até 1024 caracteres).")
                erradas = modelos.invalidas(texto)
                if erradas:
                    raise whatsapp.WhatsAppErro("Variável desconhecida: " + ", ".join("{{%s}}" % e for e in erradas))
                url = (p.get("url") or "").strip()
                header = p.get("header_tipo") if p.get("header_tipo") in ("IMAGE", "VIDEO") else ""
                if header and not url.startswith("https://"):
                    raise whatsapp.WhatsAppErro("Informe o link (https) da imagem ou do vídeo.")
                corpo, ordem, _ = modelos.para_meta(texto)          # guarda {{1}}, {{2}}... e a ordem das variáveis
                ModeloWhatsApp.objects.update_or_create(nome=nome, idioma="pt_BR", defaults=dict(
                    status="APPROVED", corpo=corpo, corpo_local=texto, variaveis=ordem, n_variaveis=len(ordem),
                    header_tipo=header, header_url=url if header else "", atualizado_em=timezone.now()))
                return redirect("/modelos/?msg=Modelo salvo")
            if acao == "excluir":
                m = ModeloWhatsApp.objects.filter(pk=p.get("modelo", "")).first() if p.get("modelo", "").isdigit() else None
                if m:
                    try:
                        m.delete()
                    except ProtectedError:
                        raise whatsapp.WhatsAppErro("Este modelo está em uso numa campanha ou aviso e não pode ser apagado.")
                return redirect("/modelos/?msg=Modelo apagado")
            if acao == "cabecalho":
                m = ModeloWhatsApp.objects.filter(pk=p.get("modelo", "")).first() if p.get("modelo", "").isdigit() else None
                url = (p.get("url") or "").strip()
                if not m or (url and not url.startswith("https://")):
                    raise whatsapp.WhatsAppErro("Informe o link (https) da imagem ou do vídeo do cabeçalho.")
                m.header_url = url
                m.save(update_fields=["header_url"])
                return redirect("/modelos/?msg=Cabeçalho salvo")
            if acao == "rapida":
                titulo, texto = (p.get("titulo") or "").strip()[:60], (p.get("texto") or "").strip()[:1500]
                if titulo and texto:
                    RespostaRapida.objects.create(titulo=titulo, texto=texto, ordem=RespostaRapida.objects.count())
                return redirect("/modelos/?msg=Resposta rápida salva")
        except whatsapp.WhatsAppErro as e:
            return redirect(f"/modelos/?erro={e}")
        return HttpResponse(status=404)


class RapidaExcluirView(Base, View):
    def post(self, request, pk):
        if eh_gestor(request.user):
            RespostaRapida.objects.filter(pk=pk).delete()
        return redirect("captacao:modelos")


# ---------------------------------------------------------------- campanhas
class CampanhasView(Base, TemplateView):
    template_name = "captacao/campanhas.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        lista = list(Campanha.objects.select_related("modelo")[:50])
        for c in lista:
            c.n = campanhas.numeros(c)
        ctx.update(campanhas=lista, modelos=ModeloWhatsApp.objects.filter(status="APPROVED"), api=whatsapp.configurado(),
                   etapas=funil.choices(), etiquetas=Etiqueta.objects.all(), origens=Lead.Origem.choices, portais=Lead.Portal.choices, gestor=eh_gestor(self.request.user),
                   enviados_24h=envios.enviadas_24h(), limite=FollowUpConfig.obter().limite_diario, erro=self.request.GET.get("erro", ""))
        return ctx


def _filtro_do_form(p):
    return {"etapas": p.getlist("etapas"), "origem": p.get("origem", ""), "portal": p.get("portal", ""), "etiqueta": p.get("etiqueta", ""),
            "dias_parado": int(p.get("dias_parado") or 0) if (p.get("dias_parado") or "0").isdigit() else 0}


class CampanhaPreviaView(Base, View):
    """Quantas pessoas receberiam (atualiza ao mexer nos filtros)."""
    def get(self, request):
        n = campanhas.publico(_filtro_do_form(request.GET)).count()
        return HttpResponse(f"<b>{n}</b> pessoa(s) receberiam esta campanha.")


class CampanhaCriarView(Base, View):
    def post(self, request):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        p = request.POST
        modelo = ModeloWhatsApp.objects.filter(pk=p.get("modelo", ""), status="APPROVED").first() if p.get("modelo", "").isdigit() else None
        nome = (p.get("nome") or "").strip()
        if not modelo or not nome:
            return redirect("/campanhas/?erro=Informe o nome e escolha um modelo aprovado.")
        c = campanhas.criar(nome, modelo, _filtro_do_form(p), request.user)
        return redirect(f"/campanhas/?criada={c.pk}")


class CampanhaAcaoView(Base, View):
    def post(self, request, pk, acao):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        c = get_object_or_404(Campanha, pk=pk)
        try:
            if acao in ("iniciar", "retomar"):
                campanhas.iniciar(c)
            elif acao == "pausar":
                campanhas.pausar(c)
            else:
                return HttpResponse(status=404)
        except whatsapp.WhatsAppErro as e:
            return redirect(f"/campanhas/?erro={e}")
        return redirect("captacao:campanhas")


# ---------------------------------------------------------------- conexão do WhatsApp
def _ctx_conexao(request, erro=""):
    c = WhatsAppConexao.obter()
    qr_vale = bool(c.qr and c.qr_em and timezone.now() - c.qr_em < timedelta(seconds=90))
    return {"api": whatsapp.configurado(), "c": c, "qr": c.qr if qr_vale and not c.conectado else "", "erro": erro,
            "gestor": eh_gestor(request.user), "enviadas_24h": envios.enviadas_24h(), "limite": FollowUpConfig.obter().limite_diario}


class ConexaoView(Base, TemplateView):
    template_name = "captacao/whatsapp_conexao.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        if whatsapp.configurado():
            whatsapp.atualizar_estado()
        ctx.update(_ctx_conexao(self.request))
        return ctx


class ConexaoPainelView(Base, View):
    """Cartão da conexão, atualizado sozinho enquanto o QR Code está na tela (o webhook traz o QR novo)."""
    def get(self, request):
        c = WhatsAppConexao.obter()
        if whatsapp.configurado() and not c.conectado and (not c.atualizado_em or timezone.now() - c.atualizado_em > timedelta(seconds=10)):
            whatsapp.atualizar_estado()
        return render(request, "captacao/_wa_conexao.html", _ctx_conexao(request))


class ConexaoAcaoView(Base, View):
    """acao = conectar | desconectar"""
    def post(self, request, acao):
        if not eh_gestor(request.user):
            return HttpResponseForbidden()
        erro = ""
        try:
            if acao == "conectar":
                whatsapp.conectar()
            elif acao == "desconectar":
                whatsapp.desconectar()
            else:
                return HttpResponse(status=404)
        except whatsapp.WhatsAppErro as e:
            erro = str(e)
        return render(request, "captacao/_wa_conexao.html", _ctx_conexao(request, erro))


class ConfiguracoesView(Base, TemplateView):
    """Central de configurações: um cartão por assunto, com a situação de cada um."""
    template_name = "captacao/configuracoes.html"

    def get_context_data(self, **kw):
        from django.contrib.auth import get_user_model
        from .models import EtapaFunil, FollowUpConfig
        ctx = super().get_context_data(**kw)
        cfg = FollowUpConfig.obter()
        from .models import ConfigIA
        ia_cfg = ConfigIA.obter()
        funil.garantir_padroes()
        ctx.update(
            wa_ok=whatsapp.conectado(), n_modelos=ModeloWhatsApp.objects.filter(status="APPROVED").count(), n_etapas=EtapaFunil.objects.count(),
            n_etiquetas=Etiqueta.objects.count(), fu_ativo=cfg.ativo, fu_etapas=len(cfg.etapas_gatilho), n_equipe=get_user_model().objects.filter(is_active=True).count(),
            ia_modo=ia_cfg.modo, ia_modo_txt=ia_cfg.get_modo_display(),
            imap_ok=bool(settings.PORTAIS_IMAP_HOST and settings.PORTAIS_IMAP_USER), estoque_ok=fonte.configurada(), gestor=eh_gestor(self.request.user))
        return ctx
