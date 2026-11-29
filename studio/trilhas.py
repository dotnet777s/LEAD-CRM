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


def configurado():
    return bool(os.environ.get("JAMENDO_CLIENT_ID", "").strip())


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
        return []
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
    ja = {i.get("jid") for i in itens if i.get("origem") == "jamendo"}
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
    remotas = sorted([i for i in bib.itens() if i.get("origem") == "jamendo"], key=lambda i: i.get("baixado", 0))
    for velho in remotas[:max(0, len(remotas) - LIMITE_REMOTAS)]:
        bib.remover(velho["id"])
    return {"novas": novas, "total": sum(1 for i in bib.itens() if i.get("origem") == "jamendo"), "erros": erros[:5]}


def novo_id():
    return "j_" + uuid.uuid4().hex[:10]
