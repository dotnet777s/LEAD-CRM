"""Motor de vídeo em HTML: a camada gráfica de cada cena é uma página (HTML/CSS/JS) desenhada quadro a quadro.

Com HTML/CSS/JS a liberdade visual é total (máscaras, contadores, SVG, @keyframes) e o mesmo modelo roda ao vivo na
prévia do CRM. O tempo é determinístico: o Python manda a página para o instante t (Motor.seek), fotografa com fundo
transparente e o FFmpeg põe essa camada sobre o take filmado (câmera, cor e desfoque continuam no FFmpeg). O carro
nunca é desenhado nem alterado: só o que vai por cima dele.

Modelos: html/modelos/*.html (da casa, aprovados) e DADOS/mesa/modelos/*.html (criados pela IA: só entram nos vídeos
depois que você aprova). Cada modelo atende a um papel de cena e recebe os campos desse papel (PAPEIS).
Se o Chromium não estiver instalado, quem chama cai no motor antigo (Pillow) e o vídeo sai do mesmo jeito.
"""
import base64
import hashlib
import html as html_lib
import io
import json
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

PASTA = Path(__file__).parent / "html"
MODELOS_CASA = PASTA / "modelos"
FONTES = Path(__file__).parent / "fontes"
W, H, FPS = 1080, 1920, 30
ZONA = {"topo": 250, "base": 360, "lado": 40}
DADOS = None  # o app define (pasta de dados do Studio): onde ficam os modelos criados pela IA

# papel da cena → (nome, campos e tamanho máximo de cada um; listas: [quantos itens, letras por item])
PAPEIS = {
    "gancho": ("Abertura (gancho)", {"kicker": 28, "linha1": 26, "linha2": 26}),
    "ficha": ("Ficha do carro", {"marca": 20, "modelo": 18, "ano": 4, "chips": [3, 18]}),
    "item": ("Equipamento", {"item": 28, "beneficio": 46, "icone": 12, "indice": 2, "total": 2}),
    "lista": ("Lista", {"titulo": 28, "itens": [4, 30]}),
    "preco": ("Preço", {"rotulo": 22, "valor": 16, "numero": 9, "condicoes": [3, 30]}),
    "prova": ("Confiança", {"selo": 24, "linha": 32, "icone": 12}),
    "condicao": ("Condições", {"titulo": 24, "itens": [3, 34]}),
    "cta": ("Chamada final", {"chamada": 34, "numero": 18, "instagram": 28}),
}
COMUNS = ("cor", "cor2", "escuro", "claro", "logo", "loja", "cidade")
NAVEGADOR = threading.Semaphore(1)  # um Chromium por vez (render, espião e teste de modelos dividem 1 vCPU)

PROIBIDO_JS = re.compile(r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|importScripts|eval|Function|setTimeout|setInterval|requestAnimationFrame|"
                         r"localStorage|sessionStorage|indexedDB|Date|performance|Worker|SharedWorker|navigator|postMessage)\b"
                         r"|document\.cookie|window\.(?:top|parent|opener|location)|\b(?:top|parent)\.(?:location|document)"
                         r"|import\s*\(|</?\s*(?:script|style|iframe|object|embed|link|meta|base)\b|https?://(?!www\.w3\.org/)|\bsrc\s*=\s*['\"](?!data:)")
PROIBIDO_CSS = re.compile(r"transition\s*:|@import|url\s*\(\s*['\"]?(?!data:)|</?\s*(style|script)|expression\s*\(", re.I)
LIMITE_CSS, LIMITE_JS = 9000, 14000


class ErroMotor(Exception):
    pass


# ---------------------------------------------------------------- modelos
def _parte(texto, tag):
    m = re.search(rf"<{tag}>(.*?)</{tag}>", texto, re.S | re.I)
    return m.group(1).strip() if m else ""


def ler_arquivo(caminho):
    """Lê um modelo (.html com <meta name="modelo">, <style> e <script>). Devolve o dicionário ou None se estiver quebrado."""
    try:
        texto = Path(caminho).read_text(encoding="utf-8")
        m = re.search(r"<meta name=\"modelo\" content='(.*?)'\s*/?>", texto, re.S)
        meta = json.loads(html_lib.unescape(m.group(1)))
    except (OSError, ValueError, AttributeError):
        return None
    meta.setdefault("legenda", "baixo")
    meta.setdefault("fundo", "")
    meta.setdefault("exemplo", {})
    return {**meta, "css": _parte(texto, "style"), "js": _parte(texto, "script"), "arquivo": str(caminho)}


def gravar_arquivo(caminho, meta, css, js):
    meta = {k: v for k, v in meta.items() if k not in ("css", "js", "arquivo")}
    conteudo = json.dumps(meta, ensure_ascii=False).replace("&", "&amp;").replace("'", "&#39;")
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(".tmp")
    tmp.write_text(f"<meta name=\"modelo\" content='{conteudo}'>\n<style>\n{css}\n</style>\n<script>\n{js}\n</script>\n", encoding="utf-8")
    tmp.replace(caminho)


def pasta_ia():
    return Path(DADOS) / "mesa" / "modelos" if DADOS else None


def todos(com_codigo=False):
    """Biblioteca: os da casa (aprovados) e os criados pela IA (propostos, aprovados ou recusados)."""
    saida = []
    for p in sorted(MODELOS_CASA.glob("*.html")):
        m = ler_arquivo(p)
        if m:
            saida.append({**m, "origem": "casa", "status": "aprovado"})
    pia = pasta_ia()
    if pia and pia.exists():
        for p in sorted(pia.glob("*.html"), key=lambda x: x.stat().st_mtime, reverse=True):
            m = ler_arquivo(p)
            if m:
                saida.append({"origem": "ia", "status": "proposto", **m})
    if not com_codigo:
        saida = [{k: v for k, v in m.items() if k not in ("css", "js", "arquivo")} for m in saida]
    return saida


def obter(mid):
    if not re.fullmatch(r"[a-z0-9_]{2,48}", str(mid or "")):
        return None
    for m in todos(com_codigo=True):
        if m["id"] == mid:
            return m
    return None


def aprovados(papel=None):
    return [m for m in todos() if m["status"] == "aprovado" and (papel is None or m.get("papel") == papel)]


def alterar_status(mid, status, motivo=""):
    """Aprova ou recusa um modelo criado pela IA (os da casa não mudam)."""
    m = obter(mid)
    if not m or m.get("origem") != "ia":
        raise ErroMotor("Só os modelos criados pela IA podem ser aprovados ou recusados.")
    m.update(status=status, decidido=time.time(), motivo=motivo[:200])
    gravar_arquivo(m["arquivo"], m, m["css"], m["js"])
    return {k: v for k, v in m.items() if k not in ("css", "js", "arquivo")}


def validar_codigo(css, js):
    """Checagem estática antes de qualquer teste: tamanho, nada de rede, relógio de verdade ou acesso fora da página."""
    erros = []
    if len(css) > LIMITE_CSS or len(js) > LIMITE_JS:
        erros.append("O modelo é grande demais.")
    for nome, codigo, rx in (("JS", js, PROIBIDO_JS), ("CSS", css, PROIBIDO_CSS)):
        achou = rx.search(codigo or "")
        if achou:
            erros.append(f"{nome} usa algo proibido no motor: “{achou.group(0)[:30]}”.")
    if not re.search(r"Motor\.modelo\(\s*['\"][a-z0-9_]+['\"]", js or ""):
        erros.append("O JS não registra o modelo com Motor.modelo(\"id\", função).")
    return erros


def limpar_props(papel, props):
    """Só os campos do papel (e os da marca), cortados no tamanho máximo: nada de texto gigante estourando a tela."""
    campos = PAPEIS.get(papel, ("", {}))[1]
    saida = {}
    for k, lim in campos.items():
        v = props.get(k)
        if v in (None, "", []):
            continue
        if isinstance(lim, list):
            saida[k] = [str(x).strip()[:lim[1]] for x in (v if isinstance(v, list) else [v]) if str(x).strip()][:lim[0]]
        elif k in ("indice", "total") or (k == "numero" and papel == "preco"):  # no "cta", número é o WhatsApp (texto)
            try:
                saida[k] = int(re.sub(r"\D", "", str(v)) or 0)
            except ValueError:
                continue
        else:
            saida[k] = str(v).strip()[:lim]
    for k in COMUNS:
        if props.get(k):
            saida[k] = str(props[k])
    return saida


# ---------------------------------------------------------------- página
_CACHE = {}


def _fontes_css():
    if "fontes" not in _CACHE:
        regras = []
        for peso, arq in ((700, "BarlowCondensed-Bold.ttf"), (600, "BarlowCondensed-SemiBold.ttf")):
            p = FONTES / arq
            if p.exists():
                b64 = base64.b64encode(p.read_bytes()).decode()
                regras.append(f'@font-face{{font-family:"Barlow Condensed";font-weight:{peso};font-style:normal;src:url(data:font/ttf;base64,{b64}) format("truetype");}}')
        _CACHE["fontes"] = "\n".join(regras)
    return _CACHE["fontes"]


def _arquivo_fixo(nome):
    if nome not in _CACHE:
        _CACHE[nome] = (PASTA / nome).read_text(encoding="utf-8")
    return _CACHE[nome]


def _json(x):
    return json.dumps(x, ensure_ascii=False).replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def data_uri(caminho, lado=None, formato=None):
    """Imagem como data: (a página não acessa nada fora dela). `lado` reduz a imagem (miniaturas da prévia)."""
    p = Path(caminho) if caminho else None
    if not p or not p.exists():
        return ""
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(p))
        formato = formato or ("PNG" if im.mode in ("RGBA", "LA", "P") else "JPEG")
        if lado:
            im.thumbnail((lado, lado))
        buf = io.BytesIO()
        (im.convert("RGBA") if formato == "PNG" else im.convert("RGB")).save(buf, formato, **({"quality": 82} if formato == "JPEG" else {}))
        return f"data:image/{formato.lower()};base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return ""


def documento(modelo, props, config=None):
    """A página completa (fontes, runtime, modelo e dados) num arquivo só: roda sem rede, no Chromium e no iframe da prévia."""
    config = dict(config or {})
    config.setdefault("modo", "render")
    config.setdefault("legenda", modelo.get("legenda", "baixo"))
    config["modelo"] = modelo["id"]
    fundo = config.pop("fundo", "")
    estilo_fundo = f' style="background-image:url({fundo})"' if fundo and fundo.startswith("data:image/") else ""
    csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src data:; img-src data:"
    return ("<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
            f"<meta http-equiv=\"Content-Security-Policy\" content=\"{csp}\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"<style>{_fontes_css()}\n{_arquivo_fixo('base.css')}</style><style>{modelo.get('css', '')}</style></head><body>"
            f"<div id=\"m-palco\"><div id=\"m-fundo\"{estilo_fundo}></div><div id=\"m-raiz\"></div><div id=\"m-marca\"></div>"
            "<div id=\"m-legenda\"></div><div id=\"m-guias\"></div></div>"
            f"<script>{_arquivo_fixo('runtime.js')}</script><script>{modelo.get('js', '')}</script>"
            f"<script>Motor.iniciar({_json(props)}, {_json(config)});</script></body></html>")


# ---------------------------------------------------------------- Chromium
_DISP = {"quando": 0, "ok": None, "motivo": ""}


def disponivel(forcar=False):
    """(True/False, motivo). Testa abrir o Chromium uma vez e guarda a resposta por 30 min."""
    if not forcar and _DISP["ok"] is not None and time.time() - _DISP["quando"] < 1800:
        return _DISP["ok"], _DISP["motivo"]
    if not NAVEGADOR.acquire(timeout=0.5):  # ocupado renderizando: está instalado se já funcionou antes
        return bool(_DISP["ok"]), _DISP["motivo"] or "Ocupado."
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            nav = pw.chromium.launch(headless=True, args=["--disable-gpu"])
            nav.close()
        _DISP.update(ok=True, motivo="", quando=time.time())
    except ImportError:
        _DISP.update(ok=False, motivo="O Playwright não está instalado.", quando=time.time())
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        motivo = "Falta instalar o Chromium do Playwright (python -m playwright install chromium)." if "Executable doesn't exist" in msg or "install" in msg.lower() else msg[:160]
        _DISP.update(ok=False, motivo=motivo, quando=time.time())
    finally:
        NAVEGADOR.release()
    return _DISP["ok"], _DISP["motivo"]


class Palco:
    """Um Chromium sem tela, aberto uma vez por vídeo (várias cenas). Só um por vez no servidor."""

    def __init__(self):
        self._pw = self._nav = self._pg = self._cdp = None
        self._preso = False
        self.erros = []
        self.atual = None
        self.fotos = 0

    def __enter__(self):
        self.abrir()
        return self

    def __exit__(self, *_):
        self.fechar()

    def abrir(self, espera=600):
        if not NAVEGADOR.acquire(timeout=espera):
            raise ErroMotor("O navegador do motor está ocupado há muito tempo.")
        self._preso = True
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._nav = self._pw.chromium.launch(headless=True, args=["--disable-gpu", "--font-render-hinting=none", "--disable-lcd-text",
                                                                       "--hide-scrollbars", "--disable-dev-shm-usage", "--mute-audio"])
            self._pg = self._nav.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            self._pg.route("**/*", lambda r: r.abort())  # a página não acessa nada fora dela
            self._pg.on("pageerror", lambda e: self.erros.append(str(e)[:200]))
            self._cdp = self._pg.context.new_cdp_session(self._pg)
        except Exception as e:  # noqa: BLE001
            self.fechar()
            _DISP.update(ok=False, motivo=str(e)[:160], quando=time.time())
            raise ErroMotor(f"Não consegui abrir o Chromium: {str(e)[:160]}") from None

    def carregar(self, doc, chave=None, espera=20000):
        if chave is not None and chave == self.atual:
            return
        self.erros = []
        self.atual = None
        self._pg.set_content(doc, wait_until="load", timeout=espera)
        self._pg.wait_for_function("() => window.Motor && Motor.pronto === true", timeout=espera)
        erro = self._pg.evaluate("() => Motor.erro")
        if erro or self.erros:
            raise ErroMotor(f"O modelo falhou na página: {(erro or self.erros[0])[:200]}")
        self._cdp.send("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
        self.atual = chave

    def seek(self, t):
        return self._pg.evaluate("t => Motor.seek(t)", float(t))

    def foto(self):
        self.fotos += 1
        return base64.b64decode(self._cdp.send("Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True})["data"])

    def relatorio(self):
        return self._pg.evaluate("() => Motor.relatorio()")

    def quadros(self, t0, dur, fps=FPS):
        """PNGs (transparentes) de t0 até t0+dur. Quadro igual ao anterior não é fotografado de novo."""
        n = max(int(round(dur * fps)), 1)
        chave_ant, png = None, None
        for k in range(n):
            chave = self.seek(t0 + k / fps)
            if png is None or chave != chave_ant:
                png = self.foto()
                chave_ant = chave
            yield png

    def fechar(self):
        for fim in (lambda: self._nav and self._nav.close(), lambda: self._pw and self._pw.stop()):
            try:
                fim()
            except Exception:  # noqa: BLE001
                pass
        self._pw = self._nav = self._pg = self._cdp = None
        if self._preso:
            self._preso = False
            NAVEGADOR.release()


# ---------------------------------------------------------------- cenas do vídeo
ENTRADA_PNG = ["-f", "image2pipe", "-framerate", str(FPS), "-c:v", "png", "-i", "-"]


def config_da_cena(cena, modelo, dur_total, t0=0.0):
    """Configuração do runtime para a cena: duração da cena inteira (os cortes continuam a mesma animação) e as palavras da voz."""
    palavras = [[w, round(a + t0, 3), round(b + t0, 3)] for w, a, b in (cena.get("palavras") or [])]
    papel = modelo.get("papel")
    return {"modo": "render", "dur": round(float(dur_total), 3), "palavras": palavras,
            "marcaDagua": bool(cena["html"].get("marca_dagua", papel not in ("cta",))), "legenda": modelo.get("legenda", "baixo")}


def renderizar_cena(cena, marca, logo, destino, palco, t0=0.0, dur_total=None):
    """Trecho .mp4 da cena: o take (ou a foto) no FFmpeg + a camada HTML quadro a quadro por cima."""
    import movimento
    info = cena["html"]
    modelo = obter(info.get("modelo"))
    if not modelo or (modelo.get("origem") == "ia" and modelo.get("status") != "aprovado"):
        raise ErroMotor(f"Modelo indisponível: {info.get('modelo')}")
    dur = float(cena.get("dur") or 3)
    dur_total = float(dur_total or dur)
    props = {**props_da_marca(marca, logo), **limpar_props(modelo.get("papel"), info.get("props") or {})}
    raiz = info.get("raiz") or cena.get("id") or ""
    chave = hashlib.md5(_json([raiz, modelo["id"], props, dur_total, modelo.get("js", "")[:64]]).encode()).hexdigest()
    palco.carregar(documento(modelo, props, config_da_cena(cena, modelo, dur_total, t0)), chave)
    cena = dict(cena)
    if modelo.get("fundo") and not cena.get("desfoque"):
        cena["desfoque"] = "leve" if modelo["fundo"] == "leve" else True
    if cena.get("tipo") == "foto":
        return _foto_com_camada(cena, destino, palco.quadros(t0, dur), dur)
    movimento.cena_take_animada(cena, marca, logo, destino, camada=(ENTRADA_PNG, palco.quadros(t0, dur)))
    return destino


def _foto_com_camada(cena, destino, quadros, dur):
    """Foto (sem take): fundo desfocado + a foto inteira com aproximação lenta, e a camada HTML por cima."""
    import produtor as P
    fundo = Path(f"{destino}.fundo.jpg")
    P.fundo_foto(cena["arquivo"], fundo)
    n = int(dur * FPS)
    zoom = "min(1+0.0012*on,1.18)"
    filtro = (f"[0:v]zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={n}:s={W}x{H}:fps={FPS}[v];"
              f"[v][1:v]overlay=0:0:format=auto,fade=t=in:d=0.15,format=yuv420p[o]")
    args = [P.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(fundo), *ENTRADA_PNG, "-filter_complex", filtro, "-map", "[o]",
            "-t", f"{dur:.2f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", str(destino)]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=err)
        try:
            for q in quadros:
                proc.stdin.write(q)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        except Exception:
            proc.kill()
            proc.wait(timeout=30)
            fundo.unlink(missing_ok=True)
            raise
        proc.wait(timeout=600)
        fundo.unlink(missing_ok=True)
        if proc.returncode:
            err.seek(0)
            raise ErroMotor(err.read().decode("utf-8", "replace")[-300:])
    return destino


def props_da_marca(marca, logo=None):
    cores = (marca or {}).get("cores") or {}
    return {"cor": cores.get("primaria") or "#7DC242", "cor2": cores.get("acento") or cores.get("primaria") or "#7DC242",
            "escuro": cores.get("escuro") or "#0E0F10", "claro": cores.get("claro") or "#FFFFFF",
            "loja": (marca or {}).get("nome") or "", "cidade": (marca or {}).get("cidade") or "",
            "logo": _logo_uri(logo)}


def _logo_uri(logo):
    if not logo:
        return ""
    chave = f"logo:{logo}:{Path(logo).stat().st_mtime if Path(logo).exists() else 0}"
    if chave not in _CACHE:
        _CACHE[chave] = data_uri(logo, lado=600, formato="PNG")
    return _CACHE[chave]


# ---------------------------------------------------------------- prévia e testes
def previa(modelo, props, marca=None, logo=None, fundo="", dur=3.2, palavras=None, tocar=True):
    """Página da prévia ao vivo (iframe isolado no CRM): mesma página do render, com play, barra de tempo e guias."""
    base = {**props_da_marca(marca or {}, logo), **limpar_props(modelo.get("papel"), props or {})}
    return documento(modelo, base, {"modo": "previa", "dur": dur, "palavras": palavras or [], "fundo": fundo, "tocar": tocar,
                                    "marcaDagua": modelo.get("papel") != "cta"})


def testar(modelo, props=None, marca=None, logo=None, palco=None, foto=True):
    """Roda o modelo de verdade no Chromium: erros de JS, zonas do Instagram e uma foto do fim da animação.
    Devolve {"ok", "problemas", "png"}. Usado para aprovar modelos novos da IA e pelo Revisor."""
    props = props if props is not None else modelo.get("exemplo") or {}
    base = {**props_da_marca(marca or {}, logo), **limpar_props(modelo.get("papel"), props)}
    dono = palco is None
    palco = palco or Palco()
    try:
        if dono:
            palco.abrir()
        palco.carregar(documento(modelo, base, {"modo": "render", "dur": 3.0, "marcaDagua": False}))
        rel = palco.relatorio()
        png = None
        if foto:
            palco.seek(max(rel.get("fim") or 3.0, 3.0))
            png = palco.foto()
        return {"ok": not rel.get("problemas"), "problemas": rel.get("problemas") or [], "png": png, "fim": rel.get("fim")}
    except ErroMotor as e:
        return {"ok": False, "problemas": [str(e)], "png": None}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "problemas": [f"Falhou ao testar: {str(e)[:160]}"], "png": None}
    finally:
        if dono:
            palco.fechar()


def miniatura(png, destino, fundo=None, largura=360):
    """Foto do modelo (PNG transparente) sobre um fundo escuro (ou a imagem da cena), reduzida para a biblioteca."""
    from PIL import Image, ImageDraw
    camada = Image.open(io.BytesIO(png)).convert("RGBA")
    if fundo and Path(fundo).exists():
        from PIL import ImageOps
        base = ImageOps.fit(Image.open(fundo).convert("RGB"), (W, H)).convert("RGBA")
    else:
        base = Image.new("RGBA", (W, H), (14, 15, 16, 255))
        d = ImageDraw.Draw(base)
        for y in range(H):
            c = int(18 + 26 * (1 - abs(y - H * 0.4) / (H * 0.6)))
            d.line([(0, y), (W, y)], fill=(c, c + 3, c + 5, 255))
    base.alpha_composite(camada)
    base = base.convert("RGB").resize((largura, int(largura * H / W)))
    Path(destino).parent.mkdir(parents=True, exist_ok=True)
    base.save(destino, quality=84)
    return destino
