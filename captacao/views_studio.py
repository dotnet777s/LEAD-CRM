"""Ponte entre o CRM e o Studio (vídeos e conteúdo, que roda como serviço à parte em /studio).

- /api/studio-estoque/ : o Studio lê daqui o estoque (que o CRM lê da fonte configurada), com as URLs das fotos.
- /ir-studio/          : quem está logado no CRM ganha o cookie de acesso ao Studio e é levado até ele.
"""
import hashlib
import hmac
import json
import time
from datetime import timedelta
from urllib.parse import quote

import requests
from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpResponse, HttpResponseRedirect, JsonResponse, StreamingHttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from catalogo import fonte
from catalogo.models import FotoVeiculo, Veiculo

from . import studio_cliente as st
from . import telegram
from .models import TelegramVinculo

VALIDADE_LOGIN = 12 * 3600


def cookie_studio(agora=None):
    """Mesmo cálculo do Studio (studio/app.py: cookie_login)."""
    ts = int(agora or time.time())
    assinatura = hmac.new(settings.STUDIO_TOKEN.encode(), str(ts).encode(), hashlib.sha256).hexdigest()
    return f"{ts}.{assinatura}"


def _status_studio(v):
    """Reservado e em preparação NÃO são venda: o Studio manda para a lixeira o conteúdo de carro vendido."""
    if v.status == Veiculo.DISPONIVEL:
        return "loja_olinda"
    return "preparacao" if v.status in ("preparacao", "reservado") else "vendido"


def veiculo_para_studio(v, fotos):
    """Um veículo no formato que o Studio entende (o mesmo do antigo TopCRM)."""
    ficha = {"cambio": v.cambio_fmt, "motor": v.motor or "", "diferenciais": list(v.opcionais or []), "itens_serie": list(v.itens_serie or [])}
    return {
        "id": v.pk, "marca": v.marca_fmt, "modelo": v.modelo_fmt, "versao": v.versao_fmt, "ano_modelo": v.ano_modelo,
        "placa": v.placa or "", "cor": v.cor_fmt, "km": v.km or 0, "valor_venda": float(v.valor_venda or 0),
        "status": _status_studio(v),
        "possui_fotos": bool(fotos), "data_venda": v.data_venda.isoformat() if v.data_venda else None, "ficha": ficha,
        "criado_em": (v.cadastrado_em or v.sincronizado_em).isoformat() if (v.cadastrado_em or v.sincronizado_em) else None,
        "atualizado_em": v.atualizado_em.isoformat() if v.atualizado_em else None,
        "fotos": fotos,
    }


def atualizar_estoque_se_velho():
    """Sem o serviço que lê o estoque sozinho (computador local), o estoque parava no tempo e carro vendido continuava na tela."""
    ultima = Veiculo.objects.order_by("-sincronizado_em").values_list("sincronizado_em", flat=True).first()
    if not ultima or timezone.now() - ultima < timedelta(seconds=fonte.intervalo_seg()):
        return
    try:
        fonte.sincronizar()
    except fonte.ErroEstoque as e:  # fonte fora do ar ou estranha: segue com o que tem
        print("[estoque] não atualizei:", e)


class StudioEstoqueView(View):
    """Estoque para o Studio. Protegido pelo STUDIO_TOKEN (cabeçalho X-Studio-Token)."""

    def get(self, request):
        token = request.headers.get("X-Studio-Token", "")
        if not settings.STUDIO_TOKEN or not hmac.compare_digest(token, settings.STUDIO_TOKEN):
            return JsonResponse({"erro": "não autorizado"}, status=403)
        atualizar_estoque_se_velho()
        corte = timezone.now() - timedelta(days=90)
        veiculos = [v for v in Veiculo.objects.all()
                    if v.status == Veiculo.DISPONIVEL or (v.sincronizado_em and v.sincronizado_em >= corte)]
        fotos = {}
        for f in FotoVeiculo.objects.filter(veiculo_rid__in=[v.rid for v in veiculos]).order_by("ordem", "id"):
            if f.url:
                fotos.setdefault(f.veiculo_rid, []).append(f.url)
        return JsonResponse({"veiculos": [veiculo_para_studio(v, fotos.get(v.rid, [])) for v in veiculos]})


@method_decorator(csrf_exempt, name="dispatch")
class StudioAvisoView(View):
    """O Studio avisa que terminou de montar as cenas: manda a notificação no Telegram de quem pediu (protegido pelo STUDIO_TOKEN)."""

    def post(self, request):
        token = request.headers.get("X-Studio-Token", "")
        if not settings.STUDIO_TOKEN or not hmac.compare_digest(token, settings.STUDIO_TOKEN):
            return JsonResponse({"erro": "não autorizado"}, status=403)
        try:
            d = json.loads(request.body or b"{}")
            sid, usuario = str(d["sid"]), str(d["usuario"])
        except (ValueError, KeyError, TypeError):
            return JsonResponse({"erro": "pedido inválido"}, status=400)
        if not sid.isalnum() or len(sid) > 30:
            return JsonResponse({"erro": "pedido inválido"}, status=400)
        vinculo = TelegramVinculo.objects.filter(user__username=usuario, user__is_active=True, chat_id__isnull=False).first()
        if not vinculo:
            return JsonResponse({"enviado": False})
        titulo, falha = telegram.esc(str(d.get("titulo") or "Story")[:120]), str(d.get("erro") or "")[:200]
        url = f"{settings.SITE_URL}/estudio/peca/{sid}/"
        texto = (f"⚠ <b>{titulo}</b>\n{telegram.esc(falha)}" if falha else f"🎬 <b>CENAS PRONTAS PARA REVISAR</b>\n{titulo}")
        telegram.enfileirar(vinculo.chat_id, texto, [[{"text": "Abrir", "url": url}]], None, "studio", f"studio:{sid}:{int(bool(falha))}")
        return JsonResponse({"enviado": True})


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


class StudioMidiaView(LoginRequiredMixin, View):
    """Entrega vídeos, capas, takes e áudios do Studio pelo endereço do CRM, para quem está logado.
    Em produção o servidor web encaminha /studio/ direto ao Studio e esta tela nem é chamada."""
    PASTAS = ("previa", "renders", "media", "biblioteca", "marca", "refmedia", "mesa")

    def get(self, request, caminho):
        partes = caminho.split("/")
        if len(partes) < 2 or partes[0] not in self.PASTAS or any(p in ("", ".", "..") or "\\" in p for p in partes):
            raise Http404
        cab = {"X-Studio-Token": settings.STUDIO_TOKEN}
        if request.headers.get("Range"):  # o player do telefone pede o vídeo aos pedaços
            cab["Range"] = request.headers["Range"]
        try:
            r = requests.get(f"{st.base()}/{quote(caminho)}", headers=cab, stream=True, timeout=60)
        except requests.RequestException:
            return HttpResponse("O Studio não está respondendo.", status=502)
        if r.status_code not in (200, 206):
            r.close()
            return HttpResponse(status=404 if r.status_code == 404 else 502)
        resp = StreamingHttpResponse(r.iter_content(256 * 1024), status=r.status_code, content_type=r.headers.get("Content-Type", "application/octet-stream"))
        for h in ("Content-Length", "Content-Range", "Accept-Ranges", "Last-Modified"):
            if r.headers.get(h):
                resp[h] = r.headers[h]
        return resp

