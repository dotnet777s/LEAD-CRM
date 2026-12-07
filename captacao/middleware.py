from pathlib import Path

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponse
from django.shortcuts import resolve_url

# Públicos: página de captura do carro, obrigado, privacidade, fotos, estáticos e admin (login próprio).
PUBLICOS = ("/v/", "/catalogo/", "/whatsapp/webhook/", "/privacidade/", "/foto/", "/api/studio-estoque/", "/api/studio-aviso/", "/static/", "/admin/", "/robots.txt", "/favicon.ico", "/sw.js", "/offline/")


class LoginObrigatorioMiddleware:
    """O CRM inteiro é privado; só a captação (página do carro) e a política de privacidade são públicas."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.user.is_authenticated and not self._livre(request.path_info):
            login = resolve_url(settings.LOGIN_URL)
            if request.headers.get("HX-Request"):
                resposta = HttpResponse(status=204)
                resposta["HX-Redirect"] = login
                return resposta
            return redirect_to_login(request.get_full_path(), login)
        return self.get_response(request)

    @staticmethod
    def _livre(caminho):
        return caminho == resolve_url(settings.LOGIN_URL) or caminho.startswith(PUBLICOS)


def _versao_estatica():
    """Muda quando o CSS ou o JS do CRM mudam: o endereço leva ?v= e o navegador não fica com a versão antiga em cache."""
    pasta = Path(__file__).resolve().parent / "static" / "captacao"
    return format(int(max((pasta / n).stat().st_mtime for n in ("crm.css", "crm.js"))), "x")


V_ESTATICO = _versao_estatica()


def contexto_crm(request):
    """Disponibiliza `eh_gestor` e os contadores do menu lateral (conversas não lidas, follow-ups para agora)."""
    u = getattr(request, "user", None)
    if not (u and u.is_authenticated) or request.path_info.startswith(PUBLICOS):
        return {"eh_gestor": False, "v_estatico": V_ESTATICO}
    from . import followup
    from .views import eh_gestor
    from .views_conversas import total_nao_lidas
    from . import whatsapp
    return {"v_estatico": V_ESTATICO, "wa_crm": whatsapp.conectado(), "eh_gestor": eh_gestor(u), "menu_nao_lidas": total_nao_lidas(u), "menu_followup": followup.contagens()["agora"]}
