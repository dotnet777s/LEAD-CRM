"""Motor de movimento do Studio (a ideia do engine.js do Studio antigo, em Python/Pillow, sem navegador).

Cada cena de take vira um trecho em que a camada gráfica é ANIMADA quadro a quadro e entra por cima do vídeo:
  • CINCO desenhos de texto (cartão, faixa de TV, etiquetas, minimalista, topo) em rodízio, mais o botão de WhatsApp pulsante na chamada final;
  • entradas variadas (sobe, desliza, aparece, pop com overshoot, zoom, revela) e itens da ficha como "chips" que pulam em sequência;
  • preço com CONTADOR (conta de zero até o valor), brilho que passa por cima e flash de impacto;
  • selo de garantia/vistoria que "pula" na tela;
  • LEGENDA ANIMADA palavra por palavra, sincronizada com a voz (a palavra falada ganha uma pílula na cor da marca e dá um pulso);
  • nos cortes seguintes da mesma fala o cartão não se repete: fica só uma etiqueta pequena com o destaque.
Os quadros vão por um pipe direto para o ffmpeg (nada de arquivos temporários); quadros iguais são reaproveitados.
O ffmpeg ainda aplica movimento de câmera (push-in, pull-out, punch), correção de cor, nitidez e vinheta.
"""
import math
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

import editorial as E
import produtor as P

W, H, FPS = P.W, P.H, P.FPS
GAP = 52  # espaço entre as palavras da legenda
ENTRADAS = ("sobe", "esquerda", "pop", "direita", "aparece", "zoom", "revela", "glitch", "blur", "quica", "onda", "maquina")  # as 5 últimas vêm do Studio antigo
LAYOUTS = ("cartao", "faixa", "etiqueta", "minimo", "topo")
ESCURO = (14, 14, 14)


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
    x, y = int(x), int(y)
    if x >= W or y >= H or x + img.width <= 0 or y + img.height <= 0:  # ainda (ou já) fora da tela: nada a colar
        return
    x0, y0 = max(x, 0), max(y, 0)
    corte = img.crop((x0 - x, y0 - y, min(img.width, W - x), min(img.height, H - y)))
    if corte.width > 0 and corte.height > 0:
        quadro.alpha_composite(corte, (x0, y0))


def _preco_numero(texto):
    m = re.search(r"R\$\s*([\d\.]+)", str(texto or ""))
    return int(m.group(1).replace(".", "")) if m else None


def _fmt_preco(n):
    return "R$ " + f"{int(n):,}".replace(",", ".")


def _medida(txt, f):
    return ImageDraw.Draw(Image.new("RGBA", (10, 10))).textlength(txt, font=f)


# --------------------------------------------------------------------------- camada fixa
def _base(marca, logo, cor):
    """Degradê da base e do topo + logo sobre uma plaquinha escura (a logo clara some em fundo branco)."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for y in range(H - 1150, H):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(215 * ((y - (H - 1150)) / 1150) ** 1.3)))
    for y in range(0, 380):
        d.line([(0, y), (W, y)], fill=(0, 0, 0, int(150 * (1 - y / 380) ** 1.5)))
    if logo and Path(logo).exists():
        lg = Image.open(logo).convert("RGBA")
        lg = lg.resize((190, int(lg.height * 190 / lg.width)), Image.LANCZOS)  # pequena e colada no canto
        x, y = 30, P.ZONA_TOPO - 70
        d.rounded_rectangle([x - 12, y - 8, x + lg.width + 12, y + lg.height + 8], 16, fill=(0, 0, 0, 150))
        img.alpha_composite(lg, (x, y))
    else:
        d.text((34, P.ZONA_TOPO - 70), "TOPCAR", font=P.fonte(46), fill=cor + (255,), stroke_width=4, stroke_fill=(0, 0, 0, 200))
    return img


# --------------------------------------------------------------------------- peças de texto
def _linhas(txt, f, cor, largura, stroke=4, alinhar="e"):
    """Imagem RGBA do texto quebrado em linhas (contorno escuro: lê sobre foto clara ou escura)."""
    tmp = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    ls = P.quebrar(tmp, txt, f, largura)
    alt = int(len(ls) * f.size * 1.16) + 12
    larg = int(max(_medida(x, f) for x in ls)) + 2 * stroke + 12
    img = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, ln in enumerate(ls):
        x = 6 + stroke if alinhar == "e" else (larg - _medida(ln, f)) / 2
        d.text((x, 4 + i * f.size * 1.16), ln, font=f, fill=cor + (255,), stroke_width=stroke, stroke_fill=(0, 0, 0, 215) if stroke else None)
    return img


def _pilula(txt, f, fundo, cor_txt, px=34, py=14, borda=None):
    larg = int(_medida(txt, f)) + 2 * px
    alt = int(f.size * 1.2) + 2 * py
    img = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, larg - 1, alt - 1], alt // 2, fill=fundo, outline=borda, width=3 if borda else 0)
    d.text((px, py - f.size * 0.02), txt, font=f, fill=cor_txt)
    return img


def _chips(detalhe, cor):
    """Itens da ficha (separados por · ou vírgula) viram etiquetas; texto longo vira uma linha só."""
    partes = [p.strip() for p in re.split(r"\s*[·•|]\s*", str(detalhe or "")) if p.strip()]
    if len(partes) <= 1 and len(str(detalhe or "")) > 26:
        return [_linhas(str(detalhe), P.fonte(44, False), (240, 240, 240), W - 200, stroke=3)]
    f = P.fonte(42)
    return [_pilula(p, f, (255, 255, 255, 235), ESCURO + (255,), 26, 10) for p in partes[:4]]


def _tam_destaque(base):
    return 112 if len(base) <= 12 else 84 if len(base) <= 24 else 66


def _linha_de_chips(chips, gap=14, larg_max=W - 140):
    """Quebra os chips em linhas; devolve [(imagem, x, y)] relativos ao canto da pilha e a altura total."""
    pos, x, y, alt = [], 0, 0, 0
    for c in chips:
        if x and x + c.width > larg_max:
            x, y = 0, y + alt + gap
            alt = 0
        pos.append((c, x, y))
        x += c.width + gap
        alt = max(alt, c.height)
    return pos, y + alt


def _montar(layout, cena, cor, dest):
    """Elementos do bloco de texto: [{'img','x','y','ordem','modo'}] e a altura total (y relativo ao topo do bloco)."""
    if layout in E.LAYOUTS:
        return E.montar(layout, cena, cor, dest)
    tit = cena.get("titulo")
    base_dest = cena.get("destaque") or ""
    el, y = [], 0
    pad_x = 60
    if layout == "mini":  # corte seguinte da mesma fala: só uma etiqueta pequena com o destaque
        if not dest:
            return [], 0
        img = _pilula(dest, P.fonte(54), cor + (255,), ESCURO + (255,), 30, 10)
        return [{"img": img, "x": pad_x, "y": 0, "ordem": 0, "modo": "pop"}], img.height
    if layout == "cta":  # chamada final: botão que pulsa + telefone grande
        txt = "CHAME NO WHATSAPP"
        botao = _pilula(txt, P.fonte(66), cor + (255,), ESCURO + (255,), 52, 24)
        el.append({"img": botao, "x": (W - botao.width) // 2, "y": 0, "ordem": 0, "modo": "pop", "pulsa": True})
        y = botao.height + 22
        if cena.get("detalhe"):
            tel = _linhas(str(cena["detalhe"]), P.fonte(58), (255, 255, 255), W - 140, stroke=4, alinhar="c")
            el.append({"img": tel, "x": (W - tel.width) // 2, "y": y, "ordem": 1, "modo": "aparece"})
            y += tel.height
        return el, y

    chips = _chips(cena.get("detalhe"), cor) if cena.get("detalhe") else []
    f_dest = P.fonte(_tam_destaque(base_dest))

    def pilha_chips(x, y0, ordem0):
        pos, alt = _linha_de_chips(chips, larg_max=W - 140 - (x - pad_x))
        for k, (c, cx, cy) in enumerate(pos):
            el.append({"img": c, "x": x + cx, "y": y0 + cy, "ordem": ordem0 + k, "modo": "pop"})
        return alt

    if layout == "cartao":
        pad, x0 = 38, pad_x + 38 + 16
        partes = []
        if tit:
            partes.append(("t", _linhas(tit, P.fonte(58), (255, 255, 255), W - 2 * x0 - 20)))
        if dest:
            partes.append(("d", _linhas(dest, f_dest, cor, W - 2 * x0 - 20)))
        yy = pad
        ordem = 1
        maior = 0
        for tipo, img in partes:
            el.append({"img": img, "x": x0, "y": yy, "ordem": ordem, "modo": "revela" if tipo == "t" else "pop"})
            yy += img.height
            maior = max(maior, img.width)
            ordem += 1
        if chips:
            yy += 4
            alt = pilha_chips(x0, yy, ordem)
            maior = max(maior, max(x["x"] - x0 + x["img"].width for x in el if x["ordem"] >= ordem))
            yy += alt
        yy += pad
        larg_cartao = min(W - 2 * pad_x, maior + 2 * pad + 16 + 24)
        fundo = Image.new("RGBA", (larg_cartao, yy), (0, 0, 0, 0))
        d = ImageDraw.Draw(fundo)
        d.rounded_rectangle([0, 0, larg_cartao - 1, yy - 1], 34, fill=(6, 6, 6, 190))
        d.rounded_rectangle([0, 0, 18, yy - 1], 9, fill=cor + (255,))
        el.insert(0, {"img": fundo, "x": pad_x, "y": 0, "ordem": 0, "modo": "revela"})
        return el, yy

    if layout == "faixa":
        ordem = 0
        if tit:
            f = P.fonte(48)
            pil = _pilula(tit.upper(), f, (0, 0, 0, 225), (255, 255, 255, 255), 30, 10)
            el.append({"img": pil, "x": pad_x, "y": 0, "ordem": ordem, "modo": "esquerda"})
            y += pil.height
            ordem += 1
        if dest:
            ln = _linhas(dest, f_dest, ESCURO, W - 260, stroke=0)
            band = Image.new("RGBA", (ln.width + 80, ln.height + 22), (0, 0, 0, 0))
            ImageDraw.Draw(band).rounded_rectangle([0, 0, band.width - 1, band.height - 1], 14, fill=cor + (255,))
            band.alpha_composite(ln, (40, 8))
            el.append({"img": band, "x": pad_x, "y": y, "ordem": ordem, "modo": "revela"})
            y += band.height
            ordem += 1
        if chips:
            y += 16
            y += pilha_chips(pad_x, y, ordem)
        return el, y

    if layout == "minimo":
        ordem = 0
        if tit:
            t = _linhas(tit.upper(), P.fonte(44), cor, W - 140, stroke=4)
            el.append({"img": t, "x": pad_x, "y": y, "ordem": ordem, "modo": "sobe"})
            y += t.height
            ordem += 1
        if dest:
            f = P.fonte(min(_tam_destaque(base_dest) + 24, 136))
            dd = _linhas(dest, f, (255, 255, 255), W - 140, stroke=6)
            el.append({"img": dd, "x": pad_x, "y": y, "ordem": ordem, "modo": "zoom"})
            y += dd.height
            ordem += 1
            barra = Image.new("RGBA", (min(dd.width, 420), 12), cor + (255,))
            el.append({"img": barra, "x": pad_x + 6, "y": y + 2, "ordem": ordem, "modo": "revela"})
            y += 24
            ordem += 1
        if chips:
            y += 8
            y += pilha_chips(pad_x, y, ordem)
        return el, y

    # "etiqueta" e "topo": título branco grande + destaque dentro de uma pílula da marca + chips
    ordem = 0
    if tit:
        t = _linhas(tit, P.fonte(74), (255, 255, 255), W - 140)
        el.append({"img": t, "x": pad_x, "y": y, "ordem": ordem, "modo": "sobe"})
        y += t.height
        ordem += 1
    if dest:
        pil = _pilula(dest, f_dest, cor + (255,), ESCURO + (255,), 40, 12)
        if pil.width > W - 120:
            pil = pil.resize((W - 120, int(pil.height * (W - 120) / pil.width)), Image.LANCZOS)
        el.append({"img": pil, "x": pad_x, "y": y + 6, "ordem": ordem, "modo": "pop"})
        y += pil.height + 14
        ordem += 1
    if chips:
        y += 6
        y += pilha_chips(pad_x, y, ordem)
    return el, y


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
    """Imagem RGBA (W x altura) do pedaço de legenda. A palavra `ativa` ganha uma pílula na cor da marca e cresce com o `pulso` (0-1)."""
    textos = [p[0].upper() for p in pc]
    tam = tamanho
    while tam > 44:
        f = P.fonte(tam)
        larg = sum(_medida(t, f) for t in textos) + GAP * (len(textos) - 1)
        if larg <= W - 170:
            break
        tam -= 4
    alt = int(tam * 2.3)
    img = Image.new("RGBA", (W, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f0 = P.fonte(tam)
    ws = [d.textlength(t, font=f0) for t in textos]
    x = (W - (sum(ws) + GAP * (len(ws) - 1))) / 2
    cy = alt / 2
    for i, (t, w) in enumerate(zip(textos, ws)):
        e = i == ativa
        escala = 1 + 0.12 * _overshoot(pulso) if e else 1.0
        f = P.fonte(int(tam * escala))
        wy = d.textlength(t, font=f)
        cx = x + w / 2
        if e:
            d.rounded_rectangle([cx - wy / 2 - 20, cy - f.size * 0.62, cx + wy / 2 + 20, cy + f.size * 0.62], 24, fill=cor + (255,), outline=(0, 0, 0, 200), width=4)
            d.text((cx - wy / 2, cy - f.size * 0.56), t, font=f, fill=ESCURO + (255,))
        else:
            d.text((cx - wy / 2, cy - f.size * 0.56), t, font=f, fill=(255, 255, 255, 255), stroke_width=8, stroke_fill=(0, 0, 0, 240))
        x += w + GAP
    return img


def _legenda_limpa(pc, ativa, cor):
    """Legenda discreta do estilo editorial: frase branca com sombra; só a palavra falada muda de cor."""
    tam = 58
    while tam > 36 and sum(_medida(p[0], E.fonte(tam, "Bold SemiCondensed")) for p in pc) + 16 * (len(pc) - 1) > W - 120:
        tam -= 4
    f = E.fonte(tam, "Bold SemiCondensed")
    larguras = [_medida(p[0], f) for p in pc]
    img = Image.new("RGBA", (W, int(tam * 1.7)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x = (W - sum(larguras) - 16 * (len(pc) - 1)) / 2
    for i, (p, larg) in enumerate(zip(pc, larguras)):
        d.text((x, 8), p[0], font=f, fill=(cor if i == ativa else (255, 255, 255)) + (255,), stroke_width=3, stroke_fill=(0, 0, 0, 205))
        x += larg + 16
    return img


# --------------------------------------------------------------------------- entradas
def _rebote(x):
    """easeOutBounce: 0→1 quicando no final."""
    x = min(max(x, 0.0), 1.0)
    if x < 1 / 2.75:
        return 7.5625 * x * x
    if x < 2 / 2.75:
        x -= 1.5 / 2.75
        return 7.5625 * x * x + 0.75
    if x < 2.5 / 2.75:
        x -= 2.25 / 2.75
        return 7.5625 * x * x + 0.9375
    x -= 2.625 / 2.75
    return 7.5625 * x * x + 0.984375


def _animar(el, t, modo, estatica):
    """(imagem, dx, dy) do elemento no instante t, ou None se ainda não entrou."""
    img = el["img"]
    if estatica:
        return img, 0, 0
    atraso = 0.075 * el["ordem"] + (0.1 if el.get("preco") else 0.0)
    if el.get("suave"):  # estilo editorial: sobe pouco, sem quicar nem esticar
        p = min(max((t - atraso) / 0.55, 0.0), 1.0)
        if p <= 0:
            return None
        e = _saida(p)
        dx = int(-(1 - e) * 46) if modo == "esquerda" else 0
        dy = 0 if modo in ("esquerda", "revela") else int((1 - e) * 30)
        if modo == "revela" and p < 1:
            img = img.crop((0, 0, max(int(img.width * e), 1), img.height))
        if el.get("pulsa"):
            esc = 1 + 0.018 * math.sin(2 * math.pi * 1.2 * t)
            novo = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.BICUBIC)
            dx, dy = dx + int((img.width - novo.width) / 2), dy + int((img.height - novo.height) / 2)
            img = novo
        img = _com_alpha(img, min(1.0, p * 1.7))
        return (img, dx, dy) if img is not None else None
    p = min(max((t - atraso) / (0.62 if modo in ("quica", "onda") else 0.42), 0.0), 1.0)
    if p <= 0:
        return None
    e = _saida(p)
    a = min(1.0, p * 2.4)
    dx = dy = 0
    if p < 1.0:
        if modo == "sobe":
            dy = int((1 - e) * 90)
        elif modo == "esquerda":
            dx = int(-(1 - e) * 340)
        elif modo == "direita":
            dx = int((1 - e) * 340)
        elif modo == "aparece":
            dy = int((1 - e) * 24)
        elif modo == "revela":
            larg = max(int(img.width * e), 1)
            img = img.crop((0, 0, larg, img.height))
            a = 1.0
        elif modo == "glitch":  # tremida com canais de cor separados que assenta (a "glitch" do Studio antigo)
            f = int(t * 30)
            forca = int((1 - e) * 34)
            dx = ((f * 37) % 21 - 10) * forca // 10
            dy = ((f * 53) % 13 - 6) * forca // 14
            if (f % 3) or forca < 3:
                r_, g_, b_, a_ = img.split()
                img = Image.merge("RGBA", (ImageChops.offset(r_, forca, 0), g_, ImageChops.offset(b_, -forca, 0), a_))
            else:
                a = a * 0.45  # pisca
        elif modo == "blur":  # entra desfocado e ganha foco
            raio = (1 - e) * 16
            if raio > 0.8:
                img = img.filter(ImageFilter.GaussianBlur(raio))
            esc = 1.10 - 0.10 * e
            novo = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.BILINEAR)
            dx, dy = int((img.width - novo.width) / 2), int((img.height - novo.height) / 2)
            img = novo
        elif modo == "quica":  # cai de cima e quica no chão
            dy = -int((1 - _rebote(p)) * 300)
            a = min(1.0, p * 6)
        elif modo == "onda":  # sobe balançando como uma onda
            dy = int((1 - e) * 70 + math.sin(p * math.pi * 3 + el["ordem"]) * 16 * (1 - p))
        elif modo == "maquina":  # letras surgindo aos poucos, como digitação
            passos = max(img.width // 26, 4)
            larg = max(int(math.ceil(e * passos) * img.width / passos), 1)
            img = img.crop((0, 0, min(larg, img.width), img.height))
            a = 1.0
        elif modo in ("pop", "zoom"):
            esc = (0.55 + 0.45 * _overshoot(p)) if modo == "pop" else (1.45 - 0.45 * e)
            novo = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.BILINEAR)
            dx, dy = int((img.width - novo.width) / 2), int((img.height - novo.height) / 2)
            img = novo
    if el.get("pulsa"):  # botão de WhatsApp respira
        esc = 1 + 0.035 * math.sin(2 * math.pi * 1.7 * t)
        novo = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.BILINEAR)
        dx, dy = dx + int((img.width - novo.width) / 2), dy + int((img.height - novo.height) / 2)
        img = novo
    img = _com_alpha(img, a)
    return (img, dx, dy) if img is not None else None


def _brilho(larg, alt, pos):
    """Faixa diagonal clara que passa por cima do preço (pos 0..1)."""
    img = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = -120 + (larg + 240) * pos
    d.polygon([(cx - 40, 0), (cx + 40, 0), (cx - 10, alt), (cx - 90, alt)], fill=(255, 255, 255, 105))
    return img


# --------------------------------------------------------------------------- opcionais animados
ICONES = (  # (trecho do texto da cena, emoji): o opcional ganha um ícone que quica, flutua e pulsa
    ("multim", "📱"), ("carplay", "📱"), ("android auto", "📱"), ("couro", "💺"), ("banco", "💺"),
    ("camera", "📷"), ("câmera", "📷"), ("chave", "🔑"), ("turbo", "🚀"), ("roda", "⚙️"),
    ("liga leve", "⚙️"), ("teto", "☀️"), ("piloto", "🛣️"), ("farol", "💡"), ("led", "💡"),
    ("sensor", "📡"), ("ar-cond", "❄️"), ("ar cond", "❄️"), ("ar digital", "❄️"), ("alarme", "🚨"),
    ("bluetooth", "🎧"), ("direção", "🎯"), ("direcao", "🎯"), ("airbag", "🛡️"), ("abs", "🛑"),
    ("tração", "🧭"), ("start", "⚡"), ("vidros", "🪟"), ("trava", "🔒"), ("retrovisor", "🪞"),
    ("itens", "✨"), ("básico", "✅"), ("basico", "✅"),
)
_FONTE_EMOJI = None
_CACHE_EMOJI = {}


def _icone_do_texto(txt):
    t = (txt or "").lower()
    for chave, emoji in ICONES:
        if chave in t:
            return emoji
    return ""


def _emoji_img(emoji, tam=150):
    """Emoji colorido como imagem RGBA (Segoe UI Emoji / Noto Color Emoji); None se o computador não tiver a fonte."""
    global _FONTE_EMOJI
    if (emoji, tam) in _CACHE_EMOJI:
        return _CACHE_EMOJI[(emoji, tam)]
    img = None
    try:
        if _FONTE_EMOJI is None:
            for caminho in ("C:/Windows/Fonts/seguiemj.ttf", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf"):
                if Path(caminho).exists():
                    _FONTE_EMOJI = ImageFont.truetype(caminho, 109)
                    break
            else:
                _FONTE_EMOJI = False
        if _FONTE_EMOJI:
            tela = Image.new("RGBA", (180, 160), (0, 0, 0, 0))
            ImageDraw.Draw(tela).text((10, 6), emoji, font=_FONTE_EMOJI, embedded_color=True)
            caixa = tela.getbbox()
            if caixa:
                img = tela.crop(caixa)
                esc = tam / max(img.size)
                img = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.LANCZOS)
    except Exception:  # noqa: BLE001  (fonte sem suporte a emoji colorido: o vídeo sai sem o ícone)
        img = None
    _CACHE_EMOJI[(emoji, tam)] = img
    return img


def _icone_animado(quadro, img, cx, cy, t, cor, atraso=0.25, calmo=False):
    """Ícone do opcional: entra quicando, depois flutua e balança; um anel da marca "pinga" ao redor e estrelinhas piscam."""
    p = (t - atraso) / 0.55
    if p <= 0:
        return
    p = min(p, 1.0)
    if calmo:  # estilo limpo: só aparece e flutua devagar
        e = _saida(p)
        g = img.resize((max(int(img.width * (0.9 + 0.1 * e)), 1), max(int(img.height * (0.9 + 0.1 * e)), 1)), Image.BICUBIC)
        g = _com_alpha(g, e)
        if g is not None:
            quadro.alpha_composite(g, (int(cx - g.width / 2), int(cy - g.height / 2 + math.sin(2 * math.pi * 0.45 * t) * 5 + (1 - e) * 20)))
        return
    esc = _rebote(p) if p < 1 else 1.0
    esc = max(esc, 0.05) * (1 + 0.045 * math.sin(2 * math.pi * 1.4 * t) if p >= 1 else 1)
    flutua = math.sin(2 * math.pi * 0.9 * t) * 9 if p >= 1 else 0
    graus = math.sin(2 * math.pi * 0.7 * t) * 7 if p >= 1 else (1 - p) * 25
    g = img.resize((max(int(img.width * esc), 1), max(int(img.height * esc), 1)), Image.BILINEAR).rotate(graus, expand=True, resample=Image.BILINEAR)
    d = ImageDraw.Draw(quadro)
    ciclo = ((t - atraso) % 1.3) / 1.3  # anel que se expande e some
    if p >= 1:
        r = int(img.width * 0.55 + ciclo * img.width * 0.55)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=cor + (int(190 * (1 - ciclo)),), width=6)
    if p >= 0.8:  # estrelinhas de brilho em volta
        for i, (ang, dist) in enumerate(((-0.9, 1.05), (0.25, 1.15), (2.3, 1.0), (3.6, 1.2))):
            brilho = max(0.0, math.sin(2 * math.pi * (t * 1.1 + i * 0.27)))
            if brilho < 0.15:
                continue
            sx, sy = cx + math.cos(ang) * img.width * 0.62 * dist, cy + math.sin(ang) * img.width * 0.62 * dist
            rr = 6 + 14 * brilho
            d.polygon([(sx, sy - rr), (sx + rr * 0.28, sy - rr * 0.28), (sx + rr, sy), (sx + rr * 0.28, sy + rr * 0.28),
                       (sx, sy + rr), (sx - rr * 0.28, sy + rr * 0.28), (sx - rr, sy), (sx - rr * 0.28, sy - rr * 0.28)], fill=(255, 255, 255, int(235 * brilho)))
    quadro.alpha_composite(g, (int(cx - g.width / 2), int(cy - g.height / 2 + flutua)))


def _etiqueta_parte(nome, cor):
    """Etiqueta de canto com a parte do carro em cena (FRENTE, PAINEL...), com um pontinho da marca."""
    f = P.fonte(32)
    txt = nome.upper()
    larg = int(_medida(txt, f)) + 70
    img = Image.new("RGBA", (larg, 58), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, larg - 1, 57], 29, fill=(0, 0, 0, 165))
    d.ellipse([18, 21, 34, 37], fill=cor + (255,))
    d.text((46, 8), txt, font=f, fill=(255, 255, 255, 255))
    return img


def _confete(quadro, t, cx, cy, cor):
    """Explosão de confete (cor da marca, branco e dourado) que sobe e cai por ~1,1 s a partir do preço."""
    rnd = [((i * 2654435761) % 1000) / 1000 for i in range(120)]
    d = ImageDraw.Draw(quadro)
    paleta = (cor, (255, 255, 255), (255, 200, 40))
    for i in range(40):
        a = rnd[i * 3] * math.pi * 2
        v = 260 + rnd[i * 3 + 1] * 520
        x = cx + math.cos(a) * v * t * 0.75
        y = cy + math.sin(a) * v * t * 0.75 - 140 * t + 900 * t * t
        vida = max(0.0, 1 - t / 1.1)
        r = 5 + rnd[i * 3 + 2] * 7
        d.rectangle([x - r, y - r / 2, x + r, y + r / 2], fill=paleta[i % 3] + (int(235 * vida),))


def _linhas_de_velocidade(quadro, t):
    """Riscos brancos que cortam as bordas no soco de zoom (primeiros 0,35 s)."""
    a = int(150 * max(0.0, 1 - t / 0.35))
    d = ImageDraw.Draw(quadro)
    for i in range(16):
        y = 140 + i * 105 + (i % 3) * 20
        c = 90 + (i * 53) % 150
        d.line([(0, y), (c, y - 34)], fill=(255, 255, 255, a), width=5)
        d.line([(W, y + 40), (W - c, y + 6)], fill=(255, 255, 255, a), width=5)


def _setas(quadro, t, cx, y, cor):
    """Três setas para baixo que acendem em sequência: apontam o botão do WhatsApp."""
    d = ImageDraw.Draw(quadro)
    for i in range(3):
        brilho = max(0.0, math.sin(2 * math.pi * (t * 1.4 - i * 0.16)))
        a = int(60 + 195 * brilho)
        yy = y + i * 30
        d.polygon([(cx - 26, yy), (cx + 26, yy), (cx, yy + 22)], fill=cor + (a,))


def _pino_cidade(cidade, cor):
    f = P.fonte(38, False)
    larg = int(_medida(cidade, f)) + 84
    img = Image.new("RGBA", (larg, 62), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, larg - 1, 61], 31, fill=(0, 0, 0, 170))
    d.ellipse([20, 14, 46, 40], fill=cor + (255,))
    d.polygon([(21, 31), (45, 31), (33, 52)], fill=cor + (255,))
    d.ellipse([28, 21, 38, 31], fill=(0, 0, 0, 255))
    d.text((58, 9), cidade, font=f, fill=(255, 255, 255, 255))
    return img


# --------------------------------------------------------------------------- quadros
def _layout_da_cena(cena):
    if cena.get("layout") == "mini":
        return "mini"
    if cena.get("layout") in E.LAYOUTS:
        return cena["layout"]
    if re.search(r"whats", f"{cena.get('titulo', '')} {cena.get('destaque', '')}", re.I):
        return "cta"
    nome = cena.get("layout")
    return nome if nome in LAYOUTS else "cartao"


def quadros(cena, marca, logo, dur):
    """Gera os quadros RGBA (bytes) da camada gráfica animada, um por 1/FPS, com reaproveitamento dos iguais."""
    cor = P.cor_hex((marca.get("cores") or {}).get("primaria"))
    base = _base(marca, logo, cor)
    estatica = cena.get("anim") == "nenhuma"
    layout = _layout_da_cena(cena)
    if cena.get("sem_bloco"):
        layout = "nenhum"
    entrada = cena.get("anim") if cena.get("anim") in ENTRADAS else "sobe"
    preco = _preco_numero(cena.get("destaque"))
    selo = layout not in ("mini", "nenhum", "cta") and layout not in E.LAYOUTS and bool(re.search(r"garantia|vistoria|revisad|laudo", f"{cena.get('titulo', '')} {cena.get('destaque', '')}", re.I))
    editorial = layout in E.LAYOUTS or bool(cena.get("editorial"))
    pedacos = _pedacos(cena.get("palavras") or [], 4, 28) if editorial else _pedacos(cena.get("palavras") or [])
    if layout == "ed_final":
        pedacos = []  # a assinatura final não leva legenda por cima
    cache_blocos = {}

    def bloco(texto_dest):
        if texto_dest not in cache_blocos:
            if layout == "nenhum":
                cache_blocos[texto_dest] = ([], 0)
            else:
                els, alt = _montar(layout, cena, cor, texto_dest or cena.get("destaque"))
                lado = 0
                for x in els:
                    if layout not in E.LAYOUTS and x["modo"] in ("sobe", "esquerda", "direita", "aparece") and x["img"].height > 40:  # a entrada da cena vale para todo o bloco, não só para o 1º elemento
                        if entrada in ("esquerda", "direita"):
                            x["modo"] = ("esquerda", "direita")[(lado + (entrada == "direita")) % 2]
                            lado += 1
                        else:
                            x["modo"] = entrada
                    if preco is not None and x["modo"] in ("pop", "zoom") and x["img"].height > 60 and x["ordem"] <= 2 and layout != "ed_final":
                        x["preco"] = True
                if layout in E.LAYOUTS:
                    for x in els:
                        x["suave"] = True
                cache_blocos[texto_dest] = (els, alt)
        return cache_blocos[texto_dest]

    _, alt_bloco = bloco(None)
    no_topo = layout == "topo"
    tem_leg = bool(pedacos)
    y_leg = H - P.ZONA_BASE - 175  # narração embaixo, logo acima da área que o Instagram cobre
    if layout in ("ed_heroi", "ed_final"):  # peça central sobre o fundo desfocado
        y_base = max((H - alt_bloco) // 2 - 90, P.ZONA_TOPO)
    elif no_topo:
        y_base = P.ZONA_TOPO + 70
    elif tem_leg:
        y_base = y_leg - alt_bloco - 8  # o bloco de texto fica logo acima da legenda
    elif layout == "cta":
        y_base = H - P.ZONA_BASE - alt_bloco - 60
    else:
        y_base = H - P.ZONA_BASE - alt_bloco - 20
    cache_leg, ultimo_chave, ultimo_bytes = {}, None, None
    parte = str(cena.get("parte_nome") or "").strip()
    etiqueta = _etiqueta_parte(parte, cor) if parte and layout not in ("mini", "cta") and layout not in E.LAYOUTS else None
    cidade = str(marca.get("cidade") or "").strip()
    pino = _pino_cidade(cidade, cor) if cidade and layout in ("cta", "ed_final") else None
    icone = None
    if not estatica and not editorial and layout not in ("mini", "nenhum", "cta", "ed_titulo", "ed_lista", "ed_heroi", "ed_final") and not selo:
        emoji = _icone_do_texto(f"{cena.get('destaque', '')} {cena.get('icone', '')}")
        icone = _emoji_img(emoji, 150) if emoji else None
    punch = cena.get("zoom") in ("punch", True) and not estatica
    n = max(int(round(dur * FPS)), 1)
    for k in range(n):
        t = k / FPS
        texto_dest = None
        if preco is not None and not estatica:
            v = preco * _saida((t - 0.12) / 0.85)
            texto_dest = _fmt_preco(v if t < 0.97 else preco)
        flash = 0.0 if (estatica or preco is None) else max(0.0, 0.45 * (1 - t / 0.2)) if t < 0.2 else 0.0
        brilho_pos = None
        if preco is not None and not estatica and 0.95 <= t < 1.55:
            brilho_pos = round((t - 0.95) / 0.6, 2)
        if editorial:
            flash = 0.0
        leg = None
        for ini, fim, pc in pedacos:
            if ini <= t < fim:
                ativa = max((i for i, p in enumerate(pc) if p[1] <= t), default=0)
                leg = (id(pc), ativa, round(min((t - pc[ativa][1]) / 0.16, 1), 1))
                break
        els, _ = bloco(texto_dest)
        estado = tuple(None if estatica else round(min(max((t - 0.075 * e["ordem"]) / 0.42, 0), 1), 2) for e in els)
        pulso = round(math.sin(2 * math.pi * 1.7 * t), 2) if (not estatica and any(e.get("pulsa") for e in els)) else 0
        confete = preco is not None and not estatica and not editorial and 0.9 <= t < 2.0
        riscos = punch and not editorial and t < 0.35
        tag_p = None if (etiqueta is None or estatica) else round(min(max((t - 0.15) / 0.35, 0), 1), 2)
        setas = layout in ("cta", "ed_final") and not estatica
        chave = (estado, texto_dest, round(flash, 2), leg, brilho_pos, pulso, selo and round(min(t / 0.5, 1), 1), k if (confete or riscos or setas or icone is not None or t < 0.8) else None, tag_p)
        if chave == ultimo_chave:
            yield ultimo_bytes
            continue
        quadro = base.copy()
        for e in els:
            r = _animar(e, t, e["modo"], estatica)
            if r:
                img, dx, dy = r
                _colar(quadro, img, e["x"] + dx, y_base + e["y"] + dy)
        if brilho_pos is not None and els:  # brilho passando pelo destaque
            alvo = max((e for e in els if e.get("preco")), key=lambda e: e["img"].width, default=None)
            if alvo:
                br = _brilho(alvo["img"].width, alvo["img"].height, brilho_pos)
                mascara = alvo["img"].getchannel("A")
                br.putalpha(Image.composite(br.getchannel("A"), Image.new("L", br.size, 0), mascara))
                _colar(quadro, br, alvo["x"], y_base + alvo["y"])
        if selo:  # selo de garantia: círculo com o ✔ que "pula"
            e = _overshoot(min(t / 0.5, 1)) if not estatica else 1.0
            r = int(46 * max(e, 0.01))
            cx, cy = W - 120, max(y_base - 60, P.ZONA_TOPO + 40)
            d = ImageDraw.Draw(quadro)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=cor + (255,), outline=(0, 0, 0, 200), width=4)
            if r > 20:
                d.line([(cx - r * 0.45, cy), (cx - r * 0.1, cy + r * 0.38), (cx + r * 0.5, cy - r * 0.38)], fill=(255, 255, 255, 255), width=max(int(r * 0.2), 4), joint="curve")
        if etiqueta is not None and (tag_p is None or tag_p > 0):
            e_t = _saida(tag_p if tag_p is not None else 1.0)
            _colar(quadro, etiqueta, W - 30 - etiqueta.width + int((1 - e_t) * 320), P.ZONA_TOPO - 66)
        if pino is not None:
            _colar(quadro, pino, W - 30 - pino.width, P.ZONA_TOPO - 66)
        if icone is not None:
            ix = W - 190
            iy = (y_base + alt_bloco + 10 + icone.height // 2 + 30) if no_topo else max(y_base - icone.height // 2 - 50, P.ZONA_TOPO + icone.height // 2 + 10)
            _icone_animado(quadro, icone, ix, iy, t, cor, calmo=editorial)
        if setas:
            _setas(quadro, t, W // 2, int(y_base - 112 if layout == "cta" else y_base + alt_bloco + 24), cor)
        if confete:
            alvo = max((e for e in els if e.get("preco")), key=lambda e: e["img"].width, default=None)
            if alvo:
                _confete(quadro, t - 0.9, alvo["x"] + alvo["img"].width / 2, y_base + alvo["y"] + alvo["img"].height / 2, cor)
        if riscos:
            _linhas_de_velocidade(quadro, t)
        if leg:
            idp, ativa, p_leg = leg
            pc = next(x for ini, fim, x in pedacos if id(x) == idp)
            lg = _legenda_limpa(pc, ativa, cor) if editorial else _desenhar_pedaco(pc, ativa, p_leg, cor)
            quadro.alpha_composite(lg, (0, y_leg))
        if flash > 0.01:
            quadro.alpha_composite(Image.new("RGBA", (W, H), (255, 255, 255, int(255 * flash))))
        ultimo_chave, ultimo_bytes = chave, quadro.tobytes()
        yield ultimo_bytes


def _movimento_camera(cena, dur):
    """Aproximação ou afastamento lento e contínuo (no máximo 6%), com começo e fim suaves. Devolve o trecho de filtro ou ''."""
    modo = cena.get("zoom")
    if not modo:
        return ""
    n = max(int(round(max(dur, 0.5) * FPS)) - 1, 1)
    p = f"(0.5-0.5*cos(PI*min(on/{n},1)))"
    z = f"(1.06-0.06*{p})" if modo == "out" else f"(1.0+0.06*{p})"
    mx, my = f"W*(1-1/{z})/2", f"H*(1-1/{z})/2"
    cantos = f"x0='{mx}':y0='{my}':x1='W-{mx}':y1='{my}':x2='{mx}':y2='H-{my}':x3='W-{mx}':y3='H-{my}'"
    return f",perspective={cantos}:interpolation=cubic:sense=source:eval=frame"


def cena_take_animada(cena, marca, logo, destino, camada=None):
    """Renderiza o trecho do take com a camada animada (quadros enviados direto ao ffmpeg), câmera em movimento e acabamento de cor.
    `camada`: (argumentos de entrada do ffmpeg, quadros) vindos de fora (motor HTML); sem ela, a camada é desenhada aqui (Pillow)."""
    dur = float(cena.get("dur") or 3)
    fades = ((",fade=t=in:d=0.12" if cena.get("fade_ini", True) else "") + (f",fade=t=out:st={max(dur - 0.12, 0):.2f}:d=0.12" if cena.get("fade_fim", True) else ""))
    camera = _movimento_camera(cena, dur)
    # fundo das cartelas: o preço escurece e desfoca de leve (o carro continua reconhecível); a assinatura final desfoca um pouco mais
    efeito = {"leve": ",gblur=sigma=5,eq=brightness=-0.15:saturation=0.92", True: ",gblur=sigma=12,eq=brightness=-0.18:saturation=0.85"}.get(cena.get("desfoque"), "")
    if cena.get("transicao"):  # troca de cena com um foco rápido e macio, sem arrasto nem tranco
        efeito += ",gblur=sigma=11:enable='lt(t,0.07)',gblur=sigma=4:enable='between(t,0.07,0.15)'"
    acabamento = ",eq=contrast=1.07:saturation=1.14:gamma=0.98,unsharp=5:5:0.45:5:5:0.0,vignette=angle=PI/6"
    base = (f"[0:v]tpad=stop_mode=clone:stop_duration=8,split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30:5[bg];"
            f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={FPS}{camera}{efeito}{acabamento}[v]")
    entrada = ["-ss", f"{float(cena.get('ini') or 0):.2f}", "-i", str(cena["arquivo"])]
    temporarios = []
    if cena.get("atras"):  # palavra gigante atrás do carro: primeiro o vídeo base, depois o recorte quadro a quadro
        import recorte
        cru, com_palavra = Path(f"{destino}.base.mp4"), Path(f"{destino}.atras.mp4")
        temporarios = [cru, com_palavra]
        try:
            P.rodar([*entrada, "-filter_complex", base, "-map", "[v]", "-t", f"{dur:.2f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-an", str(cru)])
            if recorte.palavra_atras(cru, com_palavra, cena["atras"], P.cor_hex((marca.get("cores") or {}).get("primaria")), dur):
                entrada, base = ["-i", str(com_palavra)], "[0:v]null[v]"
                cena = {**cena, "atras_ok": True}
        except Exception as ex:  # noqa: BLE001  (o efeito é um extra: se falhar, a cena sai sem ele)
            print("[recorte] sem efeito nesta cena:", str(ex)[:160])
    filtro = f"{base};[v][1:v]overlay=0:0:format=auto{fades},format=yuv420p[o]"
    if camada is None:
        entrada_camada, fonte = ["-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"], quadros(cena, marca, logo, dur)
    else:
        entrada_camada, fonte = camada
    args = [P.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *entrada, *entrada_camada,
            "-filter_complex", filtro, "-map", "[o]", "-t", f"{dur:.2f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an", str(destino)]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=err)
        try:
            for q in fonte:
                proc.stdin.write(q)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        except Exception:  # a camada falhou no meio: não deixa o ffmpeg esperando para sempre
            proc.kill()
            proc.wait(timeout=30)
            raise
        proc.wait(timeout=600)
        if proc.returncode:
            err.seek(0)
            raise P.ErroProducao(err.read().decode("utf-8", "replace")[-400:])
    for t in temporarios:
        t.unlink(missing_ok=True)
