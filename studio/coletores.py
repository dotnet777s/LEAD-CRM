"""Coletores de mercado (Playwright): olham, SEM login e só para leitura, o que as lojas de carro estão publicando e o que performa.

- YouTube Shorts: títulos, canais, visualizações e duração dos Shorts de venda de carro mais vistos para cada busca.
- Biblioteca de Anúncios da Meta (pública): textos dos anúncios ativos de lojas do Brasil para cada busca.
Poucas páginas por vez, com pausas, no ritmo de uma pessoa navegando. O resultado vai para `dados/mercado.json` e alimenta a pesquisa de ganchos.
Nada aqui entra no vídeo sozinho: os textos coletados são só referência de padrão (gancho, ritmo, estrutura), nunca cópia.
"""
import json
import re
import time
from pathlib import Path
from urllib.parse import quote

ARQUIVO = Path(__file__).parent / "dados" / "mercado.json"
BUSCAS_PADRAO = ["carro seminovo olinda", "seminovos pernambuco", "loja de carros recife", "carro usado oferta", "tracker 2024"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"


def disponivel():
    try:
        import playwright  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _numero(texto):
    """'1,2 mi de visualizações' → 1200000 · '34 mil views' → 34000 · '5.230 visualizações' → 5230."""
    t = str(texto or "").lower().replace("\xa0", " ")
    m = re.search(r"([\d\.,]+)\s*(mil|mi|k|m)?", t)
    if not m:
        return 0
    n = m.group(1)
    n = n.replace(".", "").replace(",", ".") if (m.group(2) or "," in n) else n.replace(".", "").replace(",", "")
    try:
        v = float(n)
    except ValueError:
        return 0
    return int(v * {"mil": 1_000, "k": 1_000, "mi": 1_000_000, "m": 1_000_000}.get(m.group(2) or "", 1))


def _segundos(texto):
    try:
        p = [int(x) for x in str(texto).strip().split(":")]
        return sum(v * 60 ** i for i, v in enumerate(reversed(p)))
    except ValueError:
        return 0


def shorts_do_youtube(pagina, termo, limite=15):
    """Shorts/vídeos curtos de uma busca, ordenados por visualizações: [{titulo, canal, views, dur, url}]."""
    pagina.goto("https://www.youtube.com/results?search_query=" + quote(termo + " shorts") + "&hl=pt-BR&gl=BR", wait_until="domcontentloaded", timeout=45000)
    try:
        pagina.wait_for_selector("ytd-video-renderer, ytd-reel-item-renderer, grid-shelf-view-model", timeout=15000)
    except Exception:  # noqa: BLE001
        return []
    pagina.mouse.wheel(0, 2500)
    pagina.wait_for_timeout(1500)
    itens = pagina.evaluate("""() => [...document.querySelectorAll('ytd-video-renderer')].slice(0, 40).map(v => ({
        titulo: (v.querySelector('#video-title')||{}).innerText || '',
        canal: ((v.querySelector('#channel-name a')||{}).innerText || '').trim(),
        meta: [...v.querySelectorAll('#metadata-line span')].map(s => s.innerText).join(' | '),
        dur: ((v.querySelector('ytd-thumbnail-overlay-time-status-renderer')||{}).innerText || '').trim(),
        url: (v.querySelector('a#video-title')||{}).href || ''
    }))""")
    shorts = pagina.evaluate("""() => [...document.querySelectorAll('ytm-shorts-lockup-view-model')].slice(0, 60).map(v => ({
        texto: v.innerText || '', url: (v.querySelector('a')||{}).href || ''}))""")
    saida = []
    for i in itens:
        dur = _segundos(i["dur"].split("\n")[-1]) if i["dur"] else 0
        if i["titulo"] and (dur == 0 or dur <= 75):
            saida.append({"titulo": i["titulo"].strip()[:140], "canal": i["canal"][:60], "views": _numero(i["meta"].split("|")[0]), "dur": dur, "url": i["url"].split("&")[0], "short": False})
    for sh in shorts:
        linhas = [x.strip() for x in sh["texto"].split("\n") if x.strip() and x.strip().lower() not in ("novo", "shorts")]
        views = next((x for x in linhas if "visualiza" in x.lower()), "")
        titulo = max((x for x in linhas if x != views), key=len, default="")
        if titulo:
            saida.append({"titulo": titulo[:140], "canal": "", "views": _numero(views), "dur": 0, "url": sh["url"].split("&")[0], "short": True})
    saida.sort(key=lambda x: -x["views"])
    return saida[:limite]


def anuncios_da_meta(pagina, termo, limite=15):
    """Textos de anúncios ativos na Biblioteca de Anúncios da Meta (pública) para uma busca no Brasil: [{texto}]."""
    url = ("https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=BR&media_type=video&search_type=keyword_unordered&q=" + quote(termo))
    pagina.goto(url, wait_until="domcontentloaded", timeout=45000)
    pagina.wait_for_timeout(6000)
    for _ in range(2):
        pagina.mouse.wheel(0, 3000)
        pagina.wait_for_timeout(1500)
    texto = pagina.evaluate("() => document.body.innerText")
    saida = []
    for cartao in texto.split("Identificação da biblioteca:")[1:]:
        linhas = [x.strip() for x in cartao.replace("\u200b", "").split("\n") if x.strip()]
        desde = next((x for x in linhas if x.startswith("Veiculação iniciada")), "")
        if "Patrocinado" not in linhas:
            continue
        k = linhas.index("Patrocinado")
        anunciante = linhas[k - 1] if k else ""
        copia = []
        for x in linhas[k + 1:]:
            if x in ("Saiba mais", "Enviar mensagem", "Fale conosco", "Ligar agora", "Comprar agora", "Ver mais", "Ver detalhes do anúncio") or x.startswith("Identificação"):
                break
            copia.append(x)
            if len(copia) >= 4:
                break
        if copia:
            limpo = re.sub(r"\b\d+:\d{2}\s*/\s*\d+:\d{2}\b", "", " ".join(copia))
            saida.append({"anunciante": anunciante[:60], "desde": desde.replace("Veiculação iniciada em ", ""), "texto": re.sub(r"\s+", " ", limpo).strip()[:300]})
    return saida[:limite]


def coletar(buscas=None, youtube=True, meta=True, pausa=3.0):
    """Roda os coletores e grava `mercado.json`. Devolve o resumo; erros de uma fonte não derrubam as outras."""
    from playwright.sync_api import sync_playwright
    buscas = buscas or BUSCAS_PADRAO
    resultado = {"quando": time.time(), "youtube": {}, "meta": {}, "erros": []}
    with sync_playwright() as pw:
        navegador = pw.chromium.launch(headless=True)
        contexto = navegador.new_context(user_agent=UA, locale="pt-BR", viewport={"width": 1280, "height": 900})
        pagina = contexto.new_page()
        for termo in buscas:
            for ativo, nome, fn in ((youtube, "youtube", shorts_do_youtube), (meta, "meta", anuncios_da_meta)):
                if not ativo:
                    continue
                try:
                    resultado[nome][termo] = fn(pagina, termo)
                except Exception as e:  # noqa: BLE001
                    resultado["erros"].append(f"{nome} · {termo}: {type(e).__name__} {str(e)[:90]}")
                time.sleep(pausa)
        navegador.close()
    try:
        ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        ARQUIVO.write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass
    return {"youtube": sum(len(v) for v in resultado["youtube"].values()), "meta": sum(len(v) for v in resultado["meta"].values()), "erros": resultado["erros"][:6]}


def exemplos_para_pesquisa(max_titulos=25, max_anuncios=10):
    """Texto curto com os padrões reais coletados, para a pesquisa de ganchos usar como referência."""
    try:
        d = json.loads(ARQUIVO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    yt = sorted((i for v in d.get("youtube", {}).values() for i in v), key=lambda x: -x["views"])[:max_titulos]
    meta = [f"{i['texto']} (no ar desde {i.get('desde', '?')})" for v in d.get("meta", {}).values() for i in v][:max_anuncios]
    linhas = []
    if yt:
        linhas.append("Shorts de venda de carro mais vistos (título · visualizações · segundos):")
        linhas += [f"- {i['titulo']} · {i['views']} · {i['dur']}s" for i in yt]
    if meta:
        linhas.append("Textos de anúncios ativos de lojas (só padrão, nunca copie):")
        linhas += [f"- {t}" for t in meta]
    return "\n".join(linhas)
