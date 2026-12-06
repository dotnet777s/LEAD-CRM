"""Gestão de anúncios da Meta (só gestor)."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views import View
from django.views.generic import TemplateView

from catalogo.models import Veiculo

from . import artes, copys, meta_ads, plano_anuncios, utils
from .models import AcaoAnuncio, ConfigAnuncios
from .utils import parse_valor
from .views import eh_gestor
from .views_painel import intervalo


class SoGestor(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return eh_gestor(self.request.user)


class AnunciosView(SoGestor, TemplateView):
    template_name = "captacao/anuncios.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        g = self.request.GET.copy()
        g.setdefault("periodo", "30d")
        periodo, de, ate = intervalo(g)
        linhas, total, sem_anuncio = meta_ads.resultados(de, ate)
        ctx.update(periodo=periodo, de=de, ate=ate, linhas=linhas, total=total, sem_anuncio=sem_anuncio,
                   alertas=meta_ads.alertas(linhas), recomendacoes=meta_ads.recomendacoes(linhas), plano=plano_anuncios.plano(), comandos=settings.META_ADS_COMANDOS, ritmo=meta_ads.ritmo_do_mes(), projecao=meta_ads.projecao(),
                   cfg=ConfigAnuncios.obter(), configurado=meta_ads.configurado(), acoes=AcaoAnuncio.objects.all()[:15],
                   periodos=[("hoje", "Hoje"), ("7d", "7 dias"), ("30d", "30 dias"), ("mes", "Este mês"), ("custom", "Datas")])
        return ctx


class AnunciosAcaoView(SoGestor, View):
    def post(self, request):
        p = request.POST
        acao, nivel, alvo = p.get("acao"), p.get("nivel", ""), p.get("alvo", "")
        try:
            if acao == "atualizar":
                n, _ = meta_ads.sincronizar()
                messages.success(request, f"{n} anúncios atualizados.")
            elif acao in ("ligar", "pausar"):
                meta_ads.mudar_status(nivel, alvo, acao == "ligar", request.user)
                messages.success(request, "Feito na Meta.")
            elif acao == "verba":
                meta_ads.mudar_verba(nivel, alvo, parse_valor(p.get("valor", "")), request.user)
                messages.success(request, "Verba alterada na Meta.")
            elif acao == "teto":
                valor = parse_valor(p.get("valor", ""))
                if valor is None or valor < 0:
                    raise meta_ads.ErroAnuncios("Informe a verba do mês.")
                cfg = ConfigAnuncios.obter()
                AcaoAnuncio.objects.create(usuario=request.user, texto=f"Verba do mês: R$ {cfg.verba_mensal} → R$ {valor}")
                cfg.verba_mensal = valor
                cfg.save(update_fields=["verba_mensal"])
                messages.success(request, "Verba do mês salva.")
            else:
                raise meta_ads.ErroAnuncios("Ação desconhecida.")
        except meta_ads.ErroAnuncios as e:
            messages.error(request, str(e))
        return redirect("captacao:anuncios")


class ArtesView(SoGestor, TemplateView):
    """Lista os carros para montar artes e textos, na ordem do plano da semana (os mais fortes primeiro)."""
    template_name = "captacao/artes.html"

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        p = plano_anuncios.plano(quantos=100)
        ctx.update(prioridade=[x["carro"] for x in p["anunciar"]], no_ar=[x["carro"] for x in p["no_ar"]], modelo_ok=artes.disponivel())
        return ctx


class ArteCarroView(LoginRequiredMixin, TemplateView):
    """Aberta a todos os usuários (estoque). Kit de um carro: as artes (2 estilos x 3 formatos), a escolha da foto e os textos prontos."""
    template_name = "captacao/arte_carro.html"

    def get_context_data(self, pk, **kw):
        ctx = super().get_context_data(**kw)
        v = get_object_or_404(Veiculo, pk=pk, status__in=Veiculo.EM_LOJA)
        foto, lista = artes.foto_escolhida(v, self.request.GET.get("foto"))
        ctx.update(v=v, foto=foto, fotos=lista[:12], kit=copys.kit(v), estilos=artes.ESTILOS, formatos=artes.FORMATOS, modelo_ok=artes.disponivel())
        return ctx


class ArteImagemView(LoginRequiredMixin, View):
    def get(self, request, pk, estilo, formato):
        v = get_object_or_404(Veiculo, pk=pk)
        try:
            caminho = artes.gerar(v, estilo, formato, request.GET.get("foto"))
        except (ValueError, FileNotFoundError):
            raise Http404("Sem foto ou formato inválido")
        except RuntimeError as e:
            return HttpResponse(str(e), status=503, content_type="text/plain; charset=utf-8")
        r = FileResponse(open(caminho, "rb"), content_type="image/jpeg")
        r["Cache-Control"] = "private, max-age=3600"
        if request.GET.get("baixar"):
            r["Content-Disposition"] = f'attachment; filename="{utils.slug_veiculo(v)}-{estilo}-{formato}.jpg"'
        return r
