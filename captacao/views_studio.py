"""Ponte entre o CRM e o Studio (vídeos e conteúdo, que roda como serviço à parte em /studio).

- /api/studio-estoque/ : o Studio lê daqui o estoque (que o CRM lê do XML do AutoCerto), com as URLs das fotos.
- /ir-studio/          : quem está logado no CRM ganha o cookie de acesso ao Studio e é levado até ele.
"""
import hashlib
import hmac
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponseRedirect, JsonResponse
from django.utils import timezone
from django.views import View

from catalogo.models import FotoVeiculo, Veiculo

VALIDADE_LOGIN = 12 * 3600


def cookie_studio(agora=None):
    """Mesmo cálculo do Studio (studio/app.py: cookie_login)."""
    ts = int(agora or time.time())
    assinatura = hmac.new(settings.STUDIO_TOKEN.encode(), str(ts).encode(), hashlib.sha256).hexdigest()
    return f"{ts}.{assinatura}"


def veiculo_para_studio(v, fotos):
    """Um veículo no formato que o Studio entende (o mesmo do antigo TopCRM)."""
    ficha = {"cambio": v.cambio_fmt, "motor": v.motor or "", "diferenciais": list(v.opcionais or []), "itens_serie": list(v.itens_serie or [])}
    return {
        "id": v.pk, "marca": v.marca_fmt, "modelo": v.modelo_fmt, "versao": v.versao_fmt, "ano_modelo": v.ano_modelo,
        "placa": v.placa or "", "cor": v.cor_fmt, "km": v.km or 0, "valor_venda": float(v.valor_venda or 0),
        "status": "loja_olinda" if v.status == Veiculo.DISPONIVEL else "vendido",
        "possui_fotos": bool(fotos), "data_venda": v.data_venda.isoformat() if v.data_venda else None, "ficha": ficha,
        "criado_em": (v.cadastrado_em or v.sincronizado_em).isoformat() if (v.cadastrado_em or v.sincronizado_em) else None,
        "atualizado_em": v.atualizado_em.isoformat() if v.atualizado_em else None,
        "fotos": fotos,
    }


class StudioEstoqueView(View):
    """Estoque para o Studio. Protegido pelo STUDIO_TOKEN (cabeçalho X-Studio-Token)."""

    def get(self, request):
        token = request.headers.get("X-Studio-Token", "")
        if not settings.STUDIO_TOKEN or not hmac.compare_digest(token, settings.STUDIO_TOKEN):
            return JsonResponse({"erro": "não autorizado"}, status=403)
        corte = timezone.now() - timedelta(days=90)
        veiculos = [v for v in Veiculo.objects.all()
                    if v.status == Veiculo.DISPONIVEL or (v.sincronizado_em and v.sincronizado_em >= corte)]
        fotos = {}
        for f in FotoVeiculo.objects.filter(veiculo_rid__in=[v.rid for v in veiculos]).order_by("ordem", "id"):
            if f.url:
                fotos.setdefault(f.veiculo_rid, []).append(f.url)
        return JsonResponse({"veiculos": [veiculo_para_studio(v, fotos.get(v.rid, [])) for v in veiculos]})


class IrParaStudioView(LoginRequiredMixin, View):
    def get(self, request):
        if not settings.STUDIO_TOKEN:
            return JsonResponse({"erro": "STUDIO_TOKEN não configurado no .env"}, status=503)
        destino = settings.STUDIO_URL
        carro = request.GET.get("carro", "")
        if carro.isdigit():  # abre o Studio já na ficha deste carro
            destino += ("&" if "?" in destino else "?") + f"carro={carro}"
        resp = HttpResponseRedirect(destino)
        resp.set_cookie("studio_login", cookie_studio(), max_age=VALIDADE_LOGIN, httponly=True, samesite="Lax",
                        secure=not settings.DEBUG)
        return resp
