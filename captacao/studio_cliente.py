"""Cliente do Studio (serviço de vídeo que roda em segundo plano): o CRM pede, o Studio processa e responde.

Fala de servidor para servidor, com o STUDIO_TOKEN no cabeçalho. O navegador só vê as telas do CRM.
"""
import requests
from django.conf import settings


class StudioIndisponivel(Exception):
    pass


def base():
    return (getattr(settings, "STUDIO_INTERNO", "") or "http://127.0.0.1:5000/studio").rstrip("/")


def chamar(metodo, caminho, json=None, files=None, timeout=30):
    """Chama o Studio e devolve o JSON. Levanta StudioIndisponivel com texto para mostrar ao usuário."""
    if not settings.STUDIO_TOKEN:
        raise StudioIndisponivel("O Studio não está configurado (falta STUDIO_TOKEN no .env).")
    try:
        r = requests.request(metodo, base() + caminho, headers={"X-Studio-Token": settings.STUDIO_TOKEN}, json=json, files=files, timeout=timeout)
    except requests.RequestException:
        raise StudioIndisponivel("O Studio (serviço de vídeo) não está respondendo agora. Tente em instantes.") from None
    try:
        dados = r.json()
    except ValueError:
        dados = {}
    if r.status_code >= 400:
        raise StudioIndisponivel(dados.get("erro") or f"O Studio respondeu com erro {r.status_code}.")
    return dados


def origem_publica():
    """Prefixo para links de mídia que o NAVEGADOR abre (vazio em produção, onde o Studio está no mesmo domínio)."""
    u = settings.STUDIO_URL or "/studio/"
    if u.startswith("http"):
        partes = u.split("/", 3)
        if partes[2].split(":")[0] in ("127.0.0.1", "localhost"):
            return ""  # Studio só neste computador: o próprio CRM entrega os vídeos (funciona também no telefone)
        return f"{partes[0]}//{partes[2]}"
    return ""


def com_urls(story):
    """Acrescenta os endereços completos de vídeo/capa de um Story (para <video> e <img>)."""
    o = origem_publica()
    for k in ("video", "previa", "arquivo", "thumb", "capa"):
        v = story.get(k)
        story[k + "_url"] = (o + v) if v and v.startswith("/") else (v or "")
    return story
