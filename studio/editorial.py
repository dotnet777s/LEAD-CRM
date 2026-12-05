"""Estilo editorial dos Stories (padrão das referências de loja que a TopCar escolheu).

  ed_titulo  marca espaçada, MODELO gigante em itálico condensado e etiquetas inclinadas (câmbio, ano)
  ed_numero  "DESTAQUES  01 | ITEM": cada opcional numerado
  ed_lista   lista numerada que entra linha por linha
  ed_heroi   fundo desfocado e um número/palavra enorme no centro (garantia, preço)
  ed_final   assinatura da loja, carro, botão do WhatsApp e chamada
Cada função devolve o mesmo formato do motor de movimento: ([{'img','x','y','ordem','modo'}], altura).
"""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import produtor as P

W, H = P.W, P.H
BRANCO = (255, 255, 255)
LAYOUTS = ("ed_titulo", "ed_numero", "ed_lista", "ed_heroi", "ed_final")
MARGEM = 64


def fonte(tam, variacao="Bold Condensed"):
    """Barlow Condensed (vai junto com o código, licença OFL): o vídeo sai igual no Windows e no servidor Linux."""
    return P.fonte(tam, variacao.startswith("Bold"))


def _largura(txt, f):
    return ImageDraw.Draw(Image.new("RGBA", (8, 8))).textlength(txt, font=f)


def texto(txt, f, cor=BRANCO, italico=True, espaco=0, sombra=True):
    """Uma linha de texto: itálico por inclinação, letras espaçadas (kicker) e sombra suave para ler sobre o vídeo."""
    asc, desc = f.getmetrics()
    larg = int(_largura(txt, f) + espaco * max(len(txt) - 1, 0)) + 16
    img = Image.new("RGBA", (larg, asc + desc + 10), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def escrever(dx, dy, c):
        if not espaco:
            d.text((8 + dx, 4 + dy), txt, font=f, fill=c)
            return
        x = 8.0 + dx
        for ch in txt:
            d.text((x, 4 + dy), ch, font=f, fill=c)
            x += _largura(ch, f) + espaco

    if sombra:
        escrever(3, 4, (0, 0, 0, 150))
    escrever(0, 0, tuple(cor) + (255,))
    if italico:
        k = 0.17
        extra = int(img.height * k)
        img = img.transform((img.width + extra, img.height), Image.AFFINE, (1, k, -extra, 0, 1, 0), resample=Image.BICUBIC)
    return img


def ajustado(txt, tam, largura, cor=BRANCO, variacao="Bold Condensed", minimo=48, **kw):
    """Texto no maior tamanho (até `tam`) que cabe em `largura`."""
    while tam > minimo and _largura(txt, fonte(tam, variacao)) > largura - 40:
        tam -= 6
    img = texto(txt, fonte(tam, variacao), cor, **kw)
    if img.width > largura:
        img = img.resize((largura, max(int(img.height * largura / img.width), 1)), Image.LANCZOS)
    return img


def barra(larg, cor, alt=8):
    """Traço de duas cores (marca + branco), a assinatura gráfica do estilo."""
    img = Image.new("RGBA", (larg, alt), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, int(larg * 0.6), alt - 1], fill=cor + (255,))
    d.rectangle([int(larg * 0.62), 0, larg - 1, alt - 1], fill=BRANCO + (235,))
    return img


def etiqueta(txt, fundo, cor_txt):
    """Etiqueta inclinada (paralelogramo) para ano, câmbio, versão."""
    t = texto(txt.upper(), fonte(46), cor_txt, sombra=False)
    larg, alt, k = t.width + 44, 66, 16
    img = Image.new("RGBA", (larg + k, alt), (0, 0, 0, 0))
    ImageDraw.Draw(img).polygon([(k, 0), (larg + k, 0), (larg, alt), (0, alt)], fill=fundo + (255,))
    img.alpha_composite(t, ((img.width - t.width) // 2, max((alt - t.height) // 2, 0)))
    return img


def _el(img, x, y, ordem, modo):
    return {"img": img, "x": x, "y": y, "ordem": ordem, "modo": modo}


def _centro(img):
    return (W - img.width) // 2


def _quebrar2(txt):
    """Divide em até duas linhas equilibradas."""
    ps = txt.split()
    if len(ps) < 2 or len(txt) <= 14:
        return [txt]
    corte = min(range(1, len(ps)), key=lambda i: max(len(" ".join(ps[:i])), len(" ".join(ps[i:]))))
    return [" ".join(ps[:corte]), " ".join(ps[corte:])]


def _itens(detalhe):
    return [p.strip() for p in re.split(r"\s*[·•|]\s*", str(detalhe or "")) if p.strip()]


def montar(layout, cena, cor, dest):
    carro = cena.get("carro") or {}
    tit = str(cena.get("titulo") or "").strip()
    dest = str(dest or "").strip()
    util = W - 2 * MARGEM
    el, y, n = [], 0, 0

    def por(img, modo, x=MARGEM, folga=0, centro=False):
        nonlocal y, n
        el.append(_el(img, _centro(img) if centro else x, y, n, modo))
        y += img.height + folga
        n += 1

    if layout == "ed_titulo":
        marca_c = str(carro.get("marca") or "").upper()
        modelo = str(carro.get("modelo") or dest or tit).upper()
        if marca_c:
            por(texto(marca_c, fonte(40, "SemiBold"), italico=False, espaco=12), "esquerda")
            por(barra(260, cor), "revela", x=MARGEM + 8, folga=4)
        if not cena.get("atras_ok"):  # com a palavra atrás do carro, o modelo já está na tela
            por(ajustado(modelo, 210, util), "zoom", folga=-6)
        x = MARGEM + 6
        versao = ""
        for p in str(carro.get("versao") or "").split():  # etiqueta curta sem cortar palavra no meio
            if len(f"{versao} {p}".strip()) > 14:
                break
            versao = f"{versao} {p}".strip()
        tags = [t for t in (versao, str(carro.get("cambio") or ""), str(carro.get("ano") or "")) if t]
        for i, t in enumerate(tags[:3]):
            img = etiqueta(t, cor if i % 2 == 0 else BRANCO, (14, 14, 14))
            if x + img.width > W - MARGEM:
                break
            el.append(_el(img, x, y, n, "pop"))
            x += img.width + 10
            n += 1
        return el, y + (72 if tags else 0)

    if layout == "ed_numero":
        num = f"{int(cena.get('numero') or 1):02d}"
        por(texto("DESTAQUES", fonte(34, "SemiBold"), italico=False, espaco=10), "esquerda")
        por(barra(120, cor, 6), "revela", x=MARGEM + 8, folga=10)
        img_num = texto(num, fonte(124), cor)
        x_txt = MARGEM + img_num.width + 44
        linhas = [ajustado(l.upper(), 90, W - x_txt - MARGEM) for l in _quebrar2(dest or tit)]
        alt_txt = sum(l.height - 8 for l in linhas) + 8
        alt = max(alt_txt, img_num.height)
        el.append(_el(img_num, MARGEM, y + (alt - img_num.height) // 2, n, "pop"))
        traco = Image.new("RGBA", (8, alt), cor + (255,))
        el.append(_el(traco, MARGEM + img_num.width + 18, y, n + 1, "revela"))
        yy = y + (alt - alt_txt) // 2
        for i, l in enumerate(linhas):
            el.append(_el(l, x_txt, yy, n + 2 + i, "esquerda"))
            yy += l.height - 8
        return el, y + alt

    if layout == "ed_lista":
        if tit:
            por(texto(tit.upper(), fonte(36, "SemiBold"), italico=False, espaco=10), "esquerda")
            por(barra(140, cor, 6), "revela", x=MARGEM + 8, folga=12)
        itens = _itens(cena.get("detalhe")) or ([dest] if dest else [])
        for i, item in enumerate(itens[:4]):
            num = texto(f"{i + 1:02d}", fonte(62), cor)
            nome = ajustado(item.upper(), 66, util - num.width - 36, minimo=40)
            el.append(_el(num, MARGEM, y, n, "esquerda"))
            el.append(_el(nome, MARGEM + num.width + 24, y + max((num.height - nome.height) // 2, 0), n + 1, "esquerda"))
            y += max(num.height, nome.height) + 8
            n += 2
        return el, y

    if layout == "ed_heroi":
        kicker = str(cena.get("kicker") or tit).upper()
        heroi = str(cena.get("heroi") or dest).upper()
        if re.match(r"R\$", dest):  # preço: usa o valor do contador
            heroi = dest
        if kicker:
            por(texto(kicker, fonte(46, "SemiBold"), italico=False, espaco=12), "blur", centro=True, folga=4)
        if cena.get("pergunta"):
            for linha in _quebrar2(heroi)[:-1]:
                por(ajustado(linha, 120, util, minimo=44), "zoom", centro=True, folga=-4)
            img = ajustado(_quebrar2(heroi)[-1], 120, util, minimo=44)
        else:
            img = ajustado(heroi, 250, util)
        por(img, "zoom", centro=True)
        por(barra(min(img.width, 700), cor, 10), "revela", centro=True, folga=16)
        if cena.get("sub"):
            por(ajustado(str(cena["sub"]).upper(), 44, util, variacao="SemiBold", italico=False, espaco=8, minimo=30), "sobe", centro=True)
        return el, y

    # ed_final
    por(texto("VENHA PARA A", fonte(40, "SemiBold"), italico=False, espaco=12), "blur", centro=True)
    por(ajustado("TOPCAR", 250, util, cor=cor), "zoom", centro=True, folga=-14)
    por(texto("VEÍCULOS", fonte(64, "SemiLight"), italico=False, espaco=22), "revela", centro=True, folga=10)
    por(barra(520, cor, 8), "revela", centro=True, folga=24)
    linha = " • ".join(x for x in (" ".join(str(carro.get(k) or "") for k in ("marca", "modelo")).strip(), str(carro.get("ano") or "")) if x)
    if linha:
        por(ajustado(linha.upper(), 52, util, variacao="SemiBold", italico=False, minimo=32), "sobe", centro=True, folga=40)
    rotulo = texto("CHAME NO WHATSAPP", fonte(66), (14, 14, 14), sombra=False)
    botao = Image.new("RGBA", (rotulo.width + 80, rotulo.height + 36), (0, 0, 0, 0))
    ImageDraw.Draw(botao).rounded_rectangle([0, 0, botao.width - 1, botao.height - 1], 18, fill=cor + (255,))
    botao.alpha_composite(rotulo, (40, 18))
    el.append({**_el(botao, _centro(botao), y, n, "pop"), "pulsa": True})
    y += botao.height + 18
    n += 1
    if cena.get("detalhe"):
        por(ajustado(str(cena["detalhe"]), 54, util, variacao="SemiBold", italico=False, minimo=32), "sobe", centro=True)
    return el, y


def escolher_layout(cena, posicao, total, numero):
    """(campos_extras, novo_numero): decide o desenho pelo CONTEÚDO da cena, como um editor faria."""
    tit, dest, det = (str(cena.get(k) or "") for k in ("titulo", "destaque", "detalhe"))
    junto = f"{tit} {dest} {det}".lower()
    fala = str(cena.get("fala") or "").lower()
    if posicao == total - 1 or re.search(r"whats", junto):
        return {"layout": "ed_final", "desfoque": True}, numero
    if cena.get("pergunta"):  # pergunta da dinâmica: grande, no centro, em até duas linhas
        return {"layout": "ed_heroi", "kicker": tit, "desfoque": False}, numero
    if posicao == 0:
        return {"layout": "ed_titulo", "abertura": True}, numero
    if re.match(r"\s*r\$", dest.lower()):
        return {"layout": "ed_heroi", "kicker": "Por apenas" if "apenas" in junto else (tit or "Valor"), "sub": " • ".join(_itens(det)), "desfoque": "leve"}, numero
    if re.search(r"garantia", junto + fala) and not (cena.get("da_fala") and len(_itens(det)) >= 2):
        dias = re.search(r"(\d+)\s*dias", junto + " " + fala)
        if dias:
            return {"layout": "ed_heroi", "kicker": "Garantia de", "heroi": f"{dias.group(1)} dias",
                    "sub": "Carro revisado" if "revisad" in junto + fala else "", "desfoque": "leve"}, numero
    if len(_itens(det)) >= 2:
        return {"layout": "ed_lista"}, numero
    if dest:
        return {"layout": "ed_numero", "numero": numero + 1}, numero + 1
    return {"layout": "ed_titulo"}, numero
