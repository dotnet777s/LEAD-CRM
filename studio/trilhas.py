"""Trilhas abertas: músicas livres de uso comercial buscadas na API pública do Jamendo, para a biblioteca nunca ficar repetitiva.

- Precisa de uma chave gratuita (JAMENDO_CLIENT_ID, em devportal.jamendo.com). Sem a chave, o Studio usa só o pacote próprio e as músicas enviadas.
- Só entram faixas com licença que permite uso comercial: Creative Commons BY (com crédito) ou CC0 / domínio público.
  Faixas "NC" (uso não comercial) e "ND" (sem derivados) são descartadas: a TopCar é uma loja.
- Cada faixa guarda autor, licença e página de origem; o crédito aparece no editor e deve ir na legenda.
- A renovação sorteia outra "página" de resultados a cada vez, então as faixas mudam sempre; o excedente mais antigo é apagado.
"""
import os
import random
import re
import time
import uuid

API = "https://api.jamendo.com/v3.0/tracks/"
# humor da biblioteca → termos de busca (gêneros/estilos que combinam com carro e venda)
BUSCA_POR_HUMOR = {
    "energia": "electronic+house+dance",
    "alegre": "pop+funk+upbeat",
    "premium": "lounge+deephouse+chillout",
    "agressivo": "hiphop+trap+rock",
    "confianca": "corporate+pop+motivation",
    "calmo": "ambient+lofi+chillout",
    "nostalgia": "synthwave+retro+electronic",
}
LIMITE_REMOTAS = 36
UA = {"User-Agent": "TopCarStudio/1.0"}


ORIGENS = ("jamendo", "incompetech")
# Incompetech (Kevin MacLeod): catálogo público em JSON, MP3 direto, CC BY 4.0 (uso comercial com crédito). Não precisa de chave.
INCOMPETECH_JSON = "https://incompetech.com/music/royalty-free/pieces.json"
INCOMPETECH_MP3 = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
# humor → (sensações do catálogo aceitas, faixa de bpm). Nada sombrio, tenso ou "estranho": é loja de carro.
HUMOR_INCOMPETECH = {
    "energia": ({"Driving", "Bright", "Uplifting", "Action"}, (112, 150)),
    "alegre": ({"Bouncy", "Bright", "Uplifting"}, (100, 140)),
    "premium": ({"Grooving", "Relaxed", "Bright"}, (84, 118)),
    "agressivo": ({"Aggressive", "Intense", "Driving", "Action"}, (110, 165)),
    "confianca": ({"Uplifting", "Epic", "Driving", "Bright"}, (90, 130)),
    "calmo": ({"Calming", "Relaxed"}, (60, 100)),
    "nostalgia": ({"Grooving", "Bright", "Bouncy"}, (90, 125)),
}
PROIBIDOS = {"Dark", "Eerie", "Unnerving", "Somber", "Suspenseful", "Mysterious", "Mystical", "Humorous"}
_CATALOGO = {"dados": None}


def configurado():
    return True  # o Incompetech não pede chave; o Jamendo, se houver chave, entra também


def _segundos(texto):
    try:
        p = [int(x) for x in str(texto).split(":")]
        return sum(v * 60 ** i for i, v in enumerate(reversed(p)))
    except ValueError:
        return 0


def buscar_incompetech(humor, n=6, pagina=0, sessao=None, catalogo=None):
    """Faixas do Incompetech para um humor: [{'jid','nome','artista','dur','url','licenca','pagina','origem'}]."""
    import requests
    from urllib.parse import quote
    dados = catalogo
    if dados is None:
        if _CATALOGO["dados"] is None:
            r = (sessao or requests).get(INCOMPETECH_JSON, headers=UA, timeout=30)
            r.raise_for_status()
            _CATALOGO["dados"] = r.json()
        dados = _CATALOGO["dados"]
    sens, (b0, b1) = HUMOR_INCOMPETECH.get(humor, HUMOR_INCOMPETECH["energia"])
    achados = []
    for p in dados:
        feel = {x.strip() for x in str(p.get("feel") or "").split(",") if x.strip()}
        try:
            bpm = int(float(p.get("bpm") or 0))
        except ValueError:
            continue
        if feel & PROIBIDOS or not (feel & sens) or not (b0 <= bpm <= b1) or not (60 <= _segundos(p.get("length")) <= 330) or not p.get("filename"):
            continue
        achados.append({"jid": "inc_" + re.sub(r"\W+", "", p["title"].lower())[:40], "nome": p["title"][:60], "artista": "Kevin MacLeod", "dur": float(_segundos(p.get("length"))),
                        "url": INCOMPETECH_MP3 + quote(p["filename"]), "licenca": "CC BY 4.0", "pagina": "https://incompetech.com", "origem": "incompetech", "bpm": bpm})
    random.shuffle(achados)
    return achados[:n]


def licenca_comercial(url):
    """('CC BY 3.0' | 'CC0' | ...) se a licença permite uso comercial com remix/edição; senão None."""
    u = (url or "").lower()
    if "creativecommons.org/publicdomain" in u:
        return "CC0 / domínio público"
    m = re.search(r"creativecommons\.org/licenses/([a-z\-]+)/([\d.]+)", u)
    if not m:
        return None
    tipo = m.group(1)
    if tipo != "by":  # by-nc, by-nd, by-sa… ficam de fora
        return None
    return f"CC BY {m.group(2)}"


def buscar(humor, n=6, pagina=0, sessao=None):
    """Faixas candidatas de um humor. Devolve [{'jid','nome','artista','dur','url','licenca','pagina'}]."""
    import requests
    cid = os.environ.get("JAMENDO_CLIENT_ID", "").strip()
    if not cid:
        return buscar_incompetech(humor, n, pagina, sessao)
    params = {"client_id": cid, "format": "json", "limit": 40, "offset": pagina * 40, "fuzzytags": BUSCA_POR_HUMOR.get(humor, "pop"),
              "include": "licenses", "audioformat": "mp32", "order": "popularity_month", "audiodlformat": "mp32", "durationbetween": "50_240", "vocalinstrumental": "instrumental"}
    r = (sessao or requests).get(API, params=params, headers=UA, timeout=25)
    r.raise_for_status()
    achados = []
    for t in r.json().get("results", []):
        lic = licenca_comercial(t.get("license_ccurl"))
        url = t.get("audiodownload") if t.get("audiodownload_allowed") else t.get("audio")
        if lic and url:
            achados.append({"jid": str(t["id"]), "nome": t.get("name", "")[:60], "artista": t.get("artist_name", ""), "dur": float(t.get("duration") or 0), "url": url,
                            "licenca": lic, "pagina": t.get("shareurl") or t.get("shorturl") or ""})
    random.shuffle(achados)
    return achados[:n]


def renovar(bib, por_humor=2, agora=time.time, buscar_fn=None):
    """Baixa faixas novas (outra página de resultados a cada chamada) e apaga as remotas mais antigas além do limite.
    Devolve {'novas': n, 'total': n, 'erros': [..]}."""
    buscar_fn = buscar_fn or buscar
    itens = bib.itens()
    ja = {i.get("jid") for i in itens if i.get("origem") in ORIGENS}
    novas, erros = 0, []
    for humor in BUSCA_POR_HUMOR:
        try:
            cand = [c for c in buscar_fn(humor, por_humor * 3, random.randint(0, 6)) if c["jid"] not in ja][:por_humor]
        except Exception as e:  # noqa: BLE001
            erros.append(f"{humor}: {str(e)[:80]}")
            continue
        for c in cand:
            try:
                bib.adicionar_remota(c, humor)
                ja.add(c["jid"])
                novas += 1
            except Exception as e:  # noqa: BLE001
                erros.append(f"{c['nome']}: {str(e)[:80]}")
    remotas = sorted([i for i in bib.itens() if i.get("origem") in ORIGENS], key=lambda i: i.get("baixado", 0))
    for velho in remotas[:max(0, len(remotas) - LIMITE_REMOTAS)]:
        bib.remover(velho["id"])
    return {"novas": novas, "total": sum(1 for i in bib.itens() if i.get("origem") in ORIGENS), "erros": erros[:5]}


def novo_id():
    return "j_" + uuid.uuid4().hex[:10]
