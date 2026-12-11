"""Produção automática de vídeos curtos (Stories / Reels) a partir das fotos e dos takes do carro, sem abrir o editor.

Cada cena vira um trecho 1080x1920 (foto com movimento suave, ou trecho de take) com a faixa de texto da marca por cima;
os trechos são unidos e, se houver música, ela entra com entrada e saída suaves. Roda no FFmpeg, uma cena por vez
(1 processo, pouca memória), dentro da fila única do Studio.

Plano de cenas (lista):
  {"tipo": "foto", "arquivo": Path, "dur": 3.0, "titulo": "...", "destaque": "...", "detalhe": "..."}
  {"tipo": "take", "arquivo": Path, "ini": 1.0, "dur": 3.0, "titulo": "...", "destaque": "...", "detalhe": "..."}
"""
import re
import shutil
import subprocess
import tempfile
import os
import zlib
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
W, H, FPS = 1080, 1920, 30
ZONA_TOPO, ZONA_BASE = 250, 360          # o Instagram cobre o topo (perfil) e a base (responder) dos Stories
FONTES_DA_LOJA = Path(__file__).parent / "fontes"      # vão junto com o código: mesmo visual em qualquer servidor
FONTES_NEGRITO = (str(FONTES_DA_LOJA / "BarlowCondensed-Bold.ttf"), "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                  "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf")
FONTES_NORMAL = (str(FONTES_DA_LOJA / "BarlowCondensed-SemiBold.ttf"), "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf")


class ErroProducao(Exception):
    pass


def fonte(tamanho, negrito=True):
    for caminho in (FONTES_NEGRITO if negrito else FONTES_NORMAL):
        if Path(caminho).exists():
            try:
                return ImageFont.truetype(caminho, tamanho)
            except OSError:
                continue
    return ImageFont.load_default(tamanho)  # Pillow ≥ 10.1 traz uma fonte própria


def cor_hex(valor, padrao=(125, 194, 66)):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(valor or "").strip())
    return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4)) if m else padrao


def quebrar(draw, texto, f, largura):
    """Quebra o texto em linhas que cabem na largura."""
    linhas, atual = [], ""
    for palavra in str(texto or "").split():
        teste = f"{atual} {palavra}".strip()
        if draw.textlength(teste, font=f) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = palavra
    if atual:
        linhas.append(atual)
    return linhas


def camada_texto(cena, marca, destino, logo=None):
    """PNG transparente 1080x1920: degradê na base, marca no topo, título/destaque/detalhe no terço inferior."""
    cor = cor_hex((marca.get("cores") or {}).get("primaria"))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(H - 1150, H):  # degradê preto na base para o texto ler sobre qualquer foto
        a = int(235 * ((y - (H - 1150)) / 1150) ** 1.25)
        d.line([(0, y), (W, y)], fill=(0, 0, 0, a))
    for y in range(0, 330):  # e leve no topo para a marca
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(120 * (1 - y / 330) ** 1.6)))
    if logo and Path(logo).exists():  # a logo oficial da loja (imagem), no topo à esquerda
        lg = Image.open(logo).convert("RGBA")
        larg = 300
        lg = lg.resize((larg, int(lg.height * larg / lg.width)), Image.LANCZOS)
        img.alpha_composite(lg, (50, ZONA_TOPO - 150))
    else:
        d.text((60, ZONA_TOPO - 120), "TOPCAR", font=fonte(64), fill=cor + (255,))
    blocos = []
    if cena.get("titulo"):
        blocos.append((cena["titulo"], fonte(78), (255, 255, 255)))
    if cena.get("destaque"):
        blocos.append((cena["destaque"], fonte(112 if len(cena["destaque"]) <= 12 else 84 if len(cena["destaque"]) <= 24 else 66), cor))
    if cena.get("detalhe"):
        blocos.append((cena["detalhe"], fonte(50, False), (235, 235, 235)))
    linhas = []
    for texto, f, c in blocos:
        for ln in quebrar(d, texto, f, W - 140):
            linhas.append((ln, f, c))
    altura = sum(f.size * 1.18 for _, f, _ in linhas)
    y = H - ZONA_BASE - altura - 20
    if linhas:
        d.rectangle([60, y - 34, 60 + 150, y - 24], fill=cor + (255,))
    for ln, f, c in linhas:
        d.text((60, y), ln, font=f, fill=c + (255,), stroke_width=4, stroke_fill=(0, 0, 0, 215))  # contorno: lê sobre foto clara ou escura
        y += f.size * 1.18
    img.save(destino)


def aparar_bordas(im):
    """O AutoCerto entrega fotos de celular dentro de uma tela 4:3 com margens brancas (ou pretas): corta a margem."""
    canto = im.getpixel((2, 2))
    if not (all(c >= 235 for c in canto) or all(c <= 20 for c in canto)):
        return im
    diff = ImageChops.difference(im, Image.new("RGB", im.size, canto)).convert("L").point(lambda p: 255 if p > 28 else 0)
    box = diff.getbbox()
    if not box:
        return im
    larg, alt = box[2] - box[0], box[3] - box[1]
    if (larg < im.width * 0.92 or alt < im.height * 0.92) and larg * alt > im.width * im.height * 0.25:
        return im.crop(box)
    return im


def fundo_foto(foto, destino):
    """Foto no formato do Story: fundo desfocado preenchendo a tela e a foto inteira (sem cortar) no meio."""
    im = aparar_bordas(ImageOps.exif_transpose(Image.open(foto)).convert("RGB"))
    fundo = ImageOps.fit(im, (W // 3, H // 3), Image.BILINEAR).filter(ImageFilter.GaussianBlur(14)).resize((W, H), Image.BILINEAR)
    fundo = Image.blend(fundo, Image.new("RGB", (W, H), (0, 0, 0)), 0.35)
    if im.width / im.height >= 0.9:  # paisagem ou quadrada: cabe pela largura
        frente = ImageOps.contain(im, (W, H), Image.LANCZOS)
    else:                             # retrato: preenche a tela
        frente = ImageOps.fit(im, (W, H), Image.LANCZOS)
    fundo.paste(frente, ((W - frente.width) // 2, (H - frente.height) // 2))
    fundo = fundo.resize((W * 2, H * 2), Image.LANCZOS)  # folga para o movimento (zoom) sem tremer
    fundo.save(destino, quality=92)


def rodar(args, timeout=900):
    r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args], capture_output=True, timeout=timeout)
    if r.returncode:
        raise ErroProducao(r.stderr.decode("utf-8", "replace")[-400:])


def cena_foto(cena, camada, destino, sentido=1):
    dur = float(cena.get("dur") or 3)
    quadros = int(dur * FPS)
    fundo = destino.with_suffix(".fundo.jpg")
    fundo_foto(cena["arquivo"], fundo)
    zoom = f"min(1+0.0012*on,1.18)" if sentido > 0 else f"max(1.18-0.0012*on,1.0)"
    filtro = (f"[0:v]zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={quadros}:s={W}x{H}:fps={FPS}[v];"
              f"[v][1:v]overlay=0:0,fade=t=in:d=0.2,fade=t=out:st={max(dur - 0.2, 0):.2f}:d=0.2,format=yuv420p[o]")
    rodar(["-i", str(fundo), "-i", str(camada), "-filter_complex", filtro, "-map", "[o]", "-t", f"{dur:.2f}", "-r", str(FPS),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an", str(destino)])
    fundo.unlink(missing_ok=True)


ANIMACOES = ("sobe", "glitch", "esquerda", "quica", "zoom", "blur", "direita", "onda", "aparece", "maquina", "revela", "pop")  # entradas do texto na tela, em rodízio (o texto não fica sempre parado)


def entrada_do_texto(anim):
    """Posição (x, y) da camada de texto nos primeiros 0,4 s: desliza com desaceleração e aparece junto (fade). 'nenhuma' = fixa."""
    p = "pow(1-min(t/0.4,1),2)"
    return {"sobe": ("0", f"80*{p}"), "esquerda": (f"-260*{p}", "0"), "direita": (f"260*{p}", "0"), "aparece": ("0", f"20*{p}")}.get(anim)


def cena_take(cena, camada, destino):
    """Trecho do take no formato do Story. Se o take acabar antes da duração pedida, segura o último quadro (o áudio e as falas não desencontram)."""
    dur = float(cena.get("dur") or 3)
    fades = ((",fade=t=in:d=0.12" if cena.get("fade_ini", True) else "") + (f",fade=t=out:st={max(dur - 0.12, 0):.2f}:d=0.12" if cena.get("fade_fim", True) else ""))
    pos = entrada_do_texto(cena.get("anim"))
    zoom = f",scale={int(W * 1.14)}:{int(H * 1.14)},crop={W}:{H}" if cena.get("zoom") else ""  # zoom de impacto nos cortes alternados
    filtro = (f"[0:v]tpad=stop_mode=clone:stop_duration=8,split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:5[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2{zoom},fps={FPS}[v];"
              + (f"[1:v]format=rgba,fade=t=in:st=0:d=0.3:alpha=1[tx];[v][tx]overlay=x='{pos[0]}':y='{pos[1]}'{fades},format=yuv420p[o]" if pos else f"[v][1:v]overlay=0:0{fades},format=yuv420p[o]"))
    entrada = ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.2f}"] if pos else []
    rodar(["-ss", f"{float(cena.get('ini') or 0):.2f}", "-i", str(cena["arquivo"]), *entrada, "-i", str(camada),
           "-filter_complex", filtro, "-map", "[o]", "-t", f"{dur:.2f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an", str(destino)])


def _raiz(cena, k):
    """Cena "de verdade" a que um corte pertence (c3_1 → c3): a animação HTML continua de um corte para o outro."""
    cid = str(cena.get("id") or f"k{k}")
    return cid.rsplit("_", 1)[0] if cena.get("corte") and "_" in cid else cid


def produzir(cenas, destino, marca=None, musica=None, progresso=None, logo=None, relatorio=None):
    """Renderiza o plano de cenas em `destino` (.mp4). Devolve a duração total. `progresso(texto)` é opcional.
    Cenas com "html" ({"modelo", "props"}) usam o motor HTML (motor_html.py); se ele falhar, a cena sai no motor antigo.
    `relatorio` (dict, opcional) recebe quantas cenas saíram no motor HTML e as falhas."""
    marca = marca or {}
    destino = Path(destino)
    if not cenas:
        raise ErroProducao("Sem cenas para produzir.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    relatorio = relatorio if relatorio is not None else {}
    relatorio.update(html=0, html_falhas=[])
    dur_raiz, decorrido = {}, {}
    for k, c in enumerate(cenas):
        dur_raiz[_raiz(c, k)] = dur_raiz.get(_raiz(c, k), 0.0) + float(c.get("dur") or 3)
    estado = [None, any(c.get("html") for c in cenas)]  # [palco do motor HTML, ainda vale tentar o motor HTML]
    try:
        return _produzir_cenas(cenas, destino, marca, musica, progresso, logo, relatorio, dur_raiz, decorrido, estado)
    finally:
        if estado[0] is not None:
            estado[0].fechar()


def _cena_html(cena, i, n, marca, logo, trecho, estado, relatorio, dur_raiz, decorrido):
    """Tenta a cena no motor HTML. Devolve True se saiu; False para cair no motor antigo."""
    import motor_html
    r = _raiz(cena, i - 1)
    t0 = decorrido.get(r, 0.0)
    decorrido[r] = t0 + float(cena.get("dur") or 3)
    try:
        if estado[0] is None:
            palco = motor_html.Palco()
            palco.abrir()  # sem Chromium, levanta erro e todas as cenas seguem no motor antigo
            estado[0] = palco
        c = {**cena, "html": {**cena["html"], "raiz": r}, "fade_ini": False, "fade_fim": i == n}
        if c.get("tipo") == "take":
            c.setdefault("zoom", ("in", "out")[i % 2])
            if i > 1 and not c.get("corte"):
                c.setdefault("transicao", ("lado", "cima")[i % 2])
        motor_html.renderizar_cena(c, marca, logo, trecho, estado[0], t0, dur_raiz.get(r))
        relatorio["html"] += 1
        return True
    except Exception as ex:  # noqa: BLE001  (o vídeo sai do mesmo jeito, com o visual antigo nesta cena)
        relatorio["html_falhas"].append(f"cena {i}: {str(ex)[:160]}")
        print(f"[motor_html] cena {i} no motor antigo:", str(ex)[:200])
        if estado[0] is None or "Chromium" in str(ex):
            estado[1] = False  # sem navegador: as próximas cenas nem tentam
        return False


def _produzir_cenas(cenas, destino, marca, musica, progresso, logo, relatorio, dur_raiz, decorrido, estado):
    with tempfile.TemporaryDirectory(prefix="prod_") as tmp:
        tmp = Path(tmp)
        trechos = []
        sorteio = zlib.crc32(destino.stem.encode())
        ordem_anim = list(ANIMACOES)
        __import__("random").Random(sorteio).shuffle(ordem_anim)  # cada vídeo usa as entradas numa ordem própria (e todas aparecem)  # desenho do texto em rodízio, começando num ponto diferente a cada vídeo
        n_bloco = 0
        classico = os.environ.get("ESTILO_EDICAO", "editorial") == "classico"
        numero, ultimo_ed = 0, {}
        cabecas = [k for k, c in enumerate(cenas) if not c.get("corte")]  # cenas "de verdade" (os cortes são só troca de imagem)
        for i, cena in enumerate(cenas, 1):
            if progresso:
                progresso(f"cena {i} de {len(cenas)}" + (" · motor HTML" if cena.get("html") and estado[1] else ""))
            trecho = tmp / f"c{i}.mp4"
            if cena.get("html") and estado[1] and _cena_html(cena, i, len(cenas), marca, logo, trecho, estado, relatorio, dur_raiz, decorrido):
                trechos.append(trecho)
                continue
            camada = tmp / f"t{i}.png"
            camada_texto(cena, marca, camada, logo)
            if cena["tipo"] == "take":
                if not classico and "layout" not in cena or (not classico and cena.get("corte") and cena.get("layout") == "mini"):
                    import editorial
                    if cena.get("corte"):  # o mesmo desenho continua na tela, parado, enquanto a imagem troca
                        cena = {**cena, **ultimo_ed, "anim": "nenhuma", "abertura": False}
                    else:
                        ultimo_ed, numero = editorial.escolher_layout(cena, cabecas.index(i - 1), len(cabecas), numero)
                        cena = {**cena, **ultimo_ed}
                    cena = {**cena, "editorial": True, "sem_bloco": False, "fade_ini": False, "fade_fim": i == len(cenas)}
                    if i > 1:
                        cena["transicao"] = ("lado", "cima")[i % 2]
                if not cena.get("corte") and "layout" not in cena:
                    import movimento
                    cena = {**cena, "layout": movimento.LAYOUTS[(sorteio + n_bloco) % len(movimento.LAYOUTS)]}
                    n_bloco += 1
                if not cena.get("zoom") and not cena.get("corte"):
                    cena = {**cena, "zoom": ("in", "out", "punch")[(sorteio + i) % 3]}
                if "anim" not in cena:  # entrada do texto em rodízio, para cada cena chegar de um jeito
                    cena = {**cena, "anim": ordem_anim[i % len(ordem_anim)]}
                try:  # motor de movimento: texto animado, contador de preço, selo e legenda palavra por palavra
                    import movimento
                    movimento.cena_take_animada(cena, marca, logo, trecho)
                except Exception as ex:  # noqa: BLE001  (se algo falhar, o vídeo sai com o texto simples em vez de não sair)
                    print("[movimento] falhou, usando texto simples:", str(ex)[:160])
                    cena_take(cena, camada, trecho)
            else:
                cena_foto(cena, camada, trecho, sentido=1 if i % 2 else -1)
            trechos.append(trecho)
        lista = tmp / "lista.txt"
        lista.write_text("".join(f"file '{t.as_posix()}'\n" for t in trechos), encoding="utf-8")
        total = sum(float(c.get("dur") or 3) for c in cenas)
        if progresso:
            progresso("juntando e finalizando")
        saida = tmp / "final.mp4"
        if musica and Path(musica).exists():
            rodar(["-f", "concat", "-safe", "0", "-i", str(lista), "-stream_loop", "-1", "-i", str(musica), "-t", f"{total:.2f}",
                   "-filter_complex", f"[1:a]afade=t=in:d=0.6,afade=t=out:st={max(total - 1.2, 0):.2f}:d=1.2,volume=0.55[a]",
                   "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(saida)])
        else:
            rodar(["-f", "concat", "-safe", "0", "-i", str(lista), "-c:v", "copy", "-movflags", "+faststart", str(saida)])
        shutil.move(str(saida), str(destino))
    rodar(["-ss", "1", "-i", str(destino), "-frames:v", "1", "-vf", "scale=360:-2", str(destino.with_suffix(".jpg"))])
    return total


def mixar_audio(video_in, destino, total, narracoes=(), musica=None, efeitos=()):
    """Põe o som no vídeo mudo: falas nos tempos certos, música com 'ducking' (abaixa quando há fala) e efeitos.
    narracoes: [(arquivo, inicio_s)] · musica: (arquivo, volume, ducking) ou None · efeitos: [(arquivo, inicio_s, volume)]."""
    entradas = ["-i", str(video_in)]
    filtros, rotulos = [], []
    idx = 1
    vozes = []
    for arq, t in narracoes:
        entradas += ["-i", str(arq)]
        ms = int(max(t, 0) * 1000)
        filtros.append(f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={ms}|{ms},volume=1.0[v{idx}]")
        vozes.append(f"[v{idx}]")
        idx += 1
    precisa_duck = bool(musica and musica[2] and vozes)
    if vozes:
        base = ("".join(vozes) + f"amix=inputs={len(vozes)}:normalize=0") if len(vozes) > 1 else vozes[0] + "anull"
        filtros.append(base + (",asplit=2[vozA][vozB]" if precisa_duck else "[vozA]"))
        rotulos.append("[vozA]")
    if musica and Path(musica[0]).exists():
        arq, vol, duck = musica
        entradas += ["-stream_loop", "-1", "-i", str(arq)]
        filtros.append(f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total:.2f},afade=t=in:d=0.6,afade=t=out:st={max(total - 1.4, 0):.2f}:d=1.4,volume={float(vol):.2f}[mus]")
        if duck and vozes:
            filtros.append("[mus][vozB]sidechaincompress=threshold=0.035:ratio=10:attack=15:release=450:makeup=1[musd]")
            rotulos.append("[musd]")
        else:
            rotulos.append("[mus]")
        idx += 1
    for arq, t, vol in efeitos:
        entradas += ["-i", str(arq)]
        ms = int(max(t, 0) * 1000)
        filtros.append(f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={ms}|{ms},volume={float(vol):.2f}[f{idx}]")
        rotulos.append(f"[f{idx}]")
        idx += 1
    if not rotulos:
        shutil.copy(video_in, destino)
        return
    filtros.append("".join(rotulos) + f"amix=inputs={len(rotulos)}:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100,alimiter=limit=0.95[a]")
    rodar([*entradas, "-filter_complex", ";".join(filtros), "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.2f}",
           "-movflags", "+faststart", str(destino)])
