"""Motor de movimento do Studio (a ideia do engine.js do Studio antigo, em Python/Pillow, sem navegador).

Cada cena de take vira um trecho em que a camada de texto é ANIMADA quadro a quadro e entra por cima do vídeo:
  • título, destaque e detalhe entram em sequência (sobe, desliza, aparece ou "pop" com overshoot), com a barra de marca crescendo;
  • preço com CONTADOR (conta de zero até o valor) e flash de impacto;
  • selo de garantia/vistoria que "pula" na tela;
  • LEGENDA ANIMADA palavra por palavra, sincronizada com a voz (a palavra falada fica na cor da marca e dá um pulso).
Os quadros vão por um pipe direto para o ffmpeg (nada de arquivos temporários); quadros iguais são reaproveitados.
"""
import math
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

import produtor as P

W, H, FPS = P.W, P.H, P.FPS
GAP = 38  # espaço entre as palavras da legenda
ENTRADAS = ("sobe", "esquerda", "pop", "direita", "aparece")


def _saida(x):  # desaceleração suave
    x = min(max(x, 0.0), 1.0)
    return 1 - (1 - x) ** 3


def _overshoot(x):  # passa um pouco do ponto e volta (efeito "pop")
    x = min(max(x, 0.0), 1.0)
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _com_alpha(img, a):
    if a >= 0.999:
        return img
    if a <= 0.0:
        return None
    out = img.copy()
    out.putalpha(out.getchannel("A").point(lambda v: int(v * a)))
    return out


def _colar(quadro, img, x, y):
    """Cola `img` em (x, y) mesmo quando parte dela sai da tela (o texto desliza de fora para dentro)."""
    x0, y0 = max(x, 0), max(y, 0)
    corte = img.crop((x0 - x, y0 - y, min(img.width, W - x), min(img.height, H - y)))
    if corte.width > 0 and corte.height > 0:
        quadro.alpha_composite(corte, (x0, y0))


def _preco_numero(texto):
    m = re.search(r"R\$\s*([\d\.]+)", str(texto or ""))
    return int(m.group(1).replace(".", "")) if m else None


def _fmt_preco(n):
    return "R$ " + f"{int(n):,}".replace(",", ".")


# --------------------------------------------------------------------------- camadas estáticas
def _base(marca, logo, cor):
    """Degradê da base e do topo + logo (nunca se mexem)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(H - 1150, H):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(235 * ((y - (H - 1150)) / 1150) ** 1.25)))
    for y in range(0, 330):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(120 * (1 - y / 330) ** 1.6)))
    if logo and Path(logo).exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((300, int(lg.height * 300 / lg.width)), Image.LANCZOS)
        img.alpha_composite(lg, (50, P.ZONA_TOPO - 150))
    else:
        d.text((60, P.ZONA_TOPO - 120), "TOPCAR", font=P.fonte(64), fill=cor + (255,))
    return img


def _grupo(linhas):
    """Imagem RGBA com as linhas de um bloco de texto (título, destaque ou detalhe)."""
    if not linhas:
        return None
    alt = int(sum(f.size * 1.18 for _, f, _ in linhas)) + 16
    img = Image.new("RGBA", (W, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    y = 4
    for ln, f, c in linhas:
        d.text((60, y), ln, font=f, fill=c + (255,), stroke_width=4, stroke_fill=(0, 0, 0, 215))
        y += f.size * 1.18
    return img


def _blocos(cena, cor, destaque_texto=None):
    """[(imagem, altura)] para título, destaque e detalhe, na ordem em que entram."""
    d = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    saida = []
    tit, dest, det = cena.get("titulo"), destaque_texto if destaque_texto is not None else cena.get("destaque"), cena.get("detalhe")
    if tit:
        f = P.fonte(78)
        saida.append(_grupo([(ln, f, (255, 255, 255)) for ln in P.quebrar(d, tit, f, W - 140)]))
    if dest:
        base = cena.get("destaque") or dest
        f = P.fonte(112 if len(base) <= 12 else 84 if len(base) <= 24 else 66)
        saida.append(_grupo([(ln, f, cor) for ln in P.quebrar(d, dest, f, W - 140)]))
    if det:
        f = P.fonte(50, False)
        saida.append(_grupo([(ln, f, (235, 235, 235)) for ln in P.quebrar(d, det, f, W - 140)]))
    return [g for g in saida if g]


# --------------------------------------------------------------------------- legenda animada
def _pedacos(palavras, max_pal=3, max_car=20):
    """Agrupa as palavras faladas em pedaços curtos de legenda: [(inicio, fim, [palavras])]."""
    pedacos, atual = [], []
    for p in palavras:
        texto = str(p[0]).replace("*", "").strip()
        if not texto:
            continue
        item = [texto, float(p[1]), float(p[2])]
        if atual and (len(atual) >= max_pal or len(" ".join(x[0] for x in atual + [item])) > max_car):
            pedacos.append(atual)
            atual = []
        atual.append(item)
    if atual:
        pedacos.append(atual)
    saida = []
    for i, pc in enumerate(pedacos):
        ini = pc[0][1] - 0.04
        fim = pc[-1][2] + 0.14
        if i + 1 < len(pedacos):
            fim = min(fim, pedacos[i + 1][0][1] - 0.04 - 0.005)  # some um instante antes de o próximo entrar (sem sobreposição)
        saida.append((ini, max(fim, ini + 0.2), pc))
    return saida


def _desenhar_pedaco(pc, ativa, pulso, cor, tamanho=80):
    """Imagem RGBA (W x altura) do pedaço de legenda, com a palavra `ativa` destacada. `pulso` (0-1) cresce a palavra falada."""
    textos = [p[0].upper() for p in pc]
    tam = tamanho
    while tam > 44:
        f = P.fonte(tam)
        tmp = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        larg = sum(tmp.textlength(t, font=f) for t in textos) + GAP * (len(textos) - 1)
        if larg <= W - 150:
            break
        tam -= 4
    img = Image.new("RGBA", (W, int(tam * 1.9)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    ws = [d.textlength(t, font=P.fonte(tam)) for t in textos]
    x = (W - (sum(ws) + GAP * (len(ws) - 1))) / 2
    for i, (t, w) in enumerate(zip(textos, ws)):
        e = i == ativa
        escala = 1 + 0.16 * _overshoot(pulso) if e else 1.0
        f = P.fonte(int(tam * escala))
        wy = d.textlength(t, font=f)
        d.text((x + w / 2 - wy / 2, tam * 0.45 - (f.size - tam) / 2), t, font=f, fill=(cor if e else (255, 255, 255)) + (255,), stroke_width=7, stroke_fill=(0, 0, 0, 235))
        x += w + GAP
    return img


# --------------------------------------------------------------------------- quadros
def quadros(cena, marca, logo, dur):
    """Gera os quadros RGBA (bytes) da camada de texto animada, um por 1/FPS, com reaproveitamento dos iguais."""
    cor = P.cor_hex((marca.get("cores") or {}).get("primaria"))
    base = _base(marca, logo, cor)
    entrada = cena.get("anim") if cena.get("anim") in ENTRADAS else "sobe"
    estatica = cena.get("anim") == "nenhuma"
    preco = _preco_numero(cena.get("destaque"))
    selo = bool(re.search(r"garantia|vistoria|revisad|laudo", f"{cena.get('titulo', '')} {cena.get('destaque', '')}", re.I))
    pedacos = _pedacos(cena.get("palavras") or [])
    cache_blocos = {}

    def blocos_para(texto_dest):
        if texto_dest not in cache_blocos:
            cache_blocos[texto_dest] = _blocos(cena, cor, texto_dest)
        return cache_blocos[texto_dest]

    alturas = [g.height for g in blocos_para(None)]
    y_base = H - P.ZONA_BASE - sum(alturas) - 20
    cache_leg, ultimo_chave, ultimo_bytes = {}, None, None
    n = max(int(round(dur * FPS)), 1)
    for k in range(n):
        t = k / FPS
        # contador do preço
        texto_dest = None
        if preco is not None and not estatica:
            v = preco * _saida((t - 0.12) / 0.85)
            texto_dest = _fmt_preco(v if t < 0.97 else preco)
        # entrada dos blocos (em sequência) e flash
        prog = tuple(1.0 if estatica else round(min(max((t - 0.09 * i) / 0.42, 0), 1), 2) for i in range(4))
        flash = 0.0 if (estatica or preco is None) else max(0.0, 0.45 * (1 - t / 0.2)) if t < 0.2 else 0.0
        # legenda
        leg = None
        for ini, fim, pc in pedacos:
            if ini <= t < fim:
                ativa = max((i for i, p in enumerate(pc) if p[1] <= t), default=0)
                leg = (id(pc), ativa, round(min((t - pc[ativa][1]) / 0.16, 1), 1))
                break
        chave = (prog, texto_dest, round(flash, 2), leg, selo and round(min(t / 0.5, 1), 1))
        if chave == ultimo_chave:
            yield ultimo_bytes
            continue
        quadro = base.copy()
        y = y_base
        gs = blocos_para(texto_dest)
        if gs:  # barra da marca crescendo, depois os blocos entrando em sequência
            d = ImageDraw.Draw(quadro)
            largura_barra = int(150 * (1.0 if estatica else _saida(t / 0.3)))
            d.rectangle([60, y - 34, 60 + largura_barra, y - 24], fill=cor + (255,))
        for i, g in enumerate(gs):
            p = prog[min(i, 3)]
            e = _saida(p)
            dx = dy = 0
            peca, a = g, min(1.0, p * 2.2)
            if p < 1.0:
                if entrada == "sobe":
                    dy = int((1 - e) * 90)
                elif entrada == "esquerda":
                    dx = int(-(1 - e) * 320)
                elif entrada == "direita":
                    dx = int((1 - e) * 320)
                elif entrada == "aparece":
                    dy = int((1 - e) * 24)
                elif entrada == "pop":
                    esc = 0.82 + 0.18 * _overshoot(p)
                    peca = g.resize((max(int(g.width * esc), 1), max(int(g.height * esc), 1)), Image.BILINEAR)
                    dx, dy = int((g.width - peca.width) / 2 * 0), int((g.height - peca.height) / 2)
            peca = _com_alpha(peca, a)
            if peca is not None:
                _colar(quadro, peca, dx, y + dy)
            y += g.height
        if selo:  # selo de garantia: círculo com o ✔ que "pula"
            e = _overshoot(min(t / 0.5, 1)) if not estatica else 1.0
            r = int(46 * max(e, 0.01))
            cx, cy = W - 130, y_base - 70
            d = ImageDraw.Draw(quadro)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=cor + (255,), outline=(0, 0, 0, 200), width=4)
            if r > 20:
                d.line([(cx - r * 0.45, cy), (cx - r * 0.1, cy + r * 0.38), (cx + r * 0.5, cy - r * 0.38)], fill=(255, 255, 255, 255), width=max(int(r * 0.2), 4), joint="curve")
        if leg:
            idp, ativa, pulso = leg
            pc = next(x for ini, fim, x in pedacos if id(x) == idp)
            lg = _desenhar_pedaco(pc, ativa, pulso, cor)
            quadro.alpha_composite(lg, (0, int(H * 0.50)))
        if flash > 0.01:
            quadro.alpha_composite(Image.new("RGBA", (W, H), (255, 255, 255, int(255 * flash))))
        ultimo_chave, ultimo_bytes = chave, quadro.tobytes()
        yield ultimo_bytes


def cena_take_animada(cena, marca, logo, destino):
    """Renderiza o trecho do take com a camada animada (quadros enviados direto ao ffmpeg)."""
    dur = float(cena.get("dur") or 3)
    fades = ((",fade=t=in:d=0.12" if cena.get("fade_ini", True) else "") + (f",fade=t=out:st={max(dur - 0.12, 0):.2f}:d=0.12" if cena.get("fade_fim", True) else ""))
    zoom = f",scale={int(W * 1.14)}:{int(H * 1.14)},crop={W}:{H}" if cena.get("zoom") else ""
    filtro = (f"[0:v]tpad=stop_mode=clone:stop_duration=8,split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:5[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2{zoom},fps={FPS}[v];"
              f"[v][1:v]overlay=0:0:format=auto{fades},format=yuv420p[o]")
    args = [P.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{float(cena.get('ini') or 0):.2f}", "-i", str(cena["arquivo"]),
            "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-filter_complex", filtro, "-map", "[o]", "-t", f"{dur:.2f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an", str(destino)]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=err)
        try:
            for q in quadros(cena, marca, logo, dur):
                proc.stdin.write(q)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        proc.wait(timeout=600)
        if proc.returncode:
            err.seek(0)
            raise P.ErroProducao(err.read().decode("utf-8", "replace")[-400:])
