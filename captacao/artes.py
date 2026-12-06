"""Artes de anúncio: o carro REAL da loja recortado da foto e colocado sobre o fundo da marca, com preço e selos.

Regras: o carro nunca é alterado nem gerado por IA (só se troca o fundo); sem cor e sem quilometragem no texto; preço sempre visível;
formatos do Instagram/Facebook (feed 1080x1350, Stories e Reels 1080x1920, quadrado 1080x1080) com as áreas de segurança dos botões.
O recorte usa o modelo U²-Net pequeno (studio/modelos/u2netp.onnx, 4,5 MB, Apache 2.0) rodando no próprio servidor."""
import hashlib
import io
import logging
from pathlib import Path

import numpy as np
from django.conf import settings
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from . import fotos, mensagens_carro, utils

log = logging.getLogger(__name__)

VERSAO = 3                                   # muda quando o desenho muda: as artes antigas são refeitas
MODELO = Path(settings.BASE_DIR) / "studio" / "modelos" / "u2netp.onnx"
FONTES = Path(settings.BASE_DIR) / "studio" / "fontes"
LOGO = Path(settings.BASE_DIR) / "captacao" / "static" / "captacao" / "logo.png"
VERDE, FUNDO_A, FUNDO_B, BRANCO, CINZA = (37, 211, 102), (8, 12, 17), (19, 28, 37), (244, 246, 248), (150, 160, 170)
_REDE = None

ESTILOS = {"oferta": "Oferta (preço em destaque)", "confianca": "Confiança (selos em destaque)"}
# y de cada bloco (px). Stories: topo e rodapé livres dos botões da plataforma (~250 e ~340 px).
FORMATOS = {
    "feed": dict(rotulo="Feed 1080x1350", w=1080, h=1350, logo=52, nome=170, carro=(400, 930), preco=950, selos=1130, cta=1228, fnome=92),
    "stories": dict(rotulo="Stories e Reels 1080x1920", w=1080, h=1920, logo=250, nome=400, carro=(660, 1190), preco=1200, selos=1385, cta=1476, fnome=100),
    "quadrado": dict(rotulo="Quadrado 1080x1080", w=1080, h=1080, logo=36, nome=118, carro=(290, 650), preco=668, selos=842, cta=930, fnome=76),
}


def _fonte(tam, forte=True):
    return ImageFont.truetype(str(FONTES / ("BarlowCondensed-Bold.ttf" if forte else "BarlowCondensed-SemiBold.ttf")), tam)


# ---------------------------------------------------------------- recorte
def disponivel():
    return MODELO.exists()


def _mascara(rgb):
    """Matriz 0..1 do que é carro (U²-Net pequeno via OpenCV)."""
    global _REDE
    import cv2
    if _REDE is None:
        _REDE = cv2.dnn.readNetFromONNX(str(MODELO))
    x = cv2.resize(rgb, (320, 320), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    x = (x - np.float32((0.485, 0.456, 0.406))) / np.float32((0.229, 0.224, 0.225))
    _REDE.setInput(x.transpose(2, 0, 1)[None].astype(np.float32))
    m = _REDE.forward(_REDE.getUnconnectedOutLayersNames()[0])[0, 0]
    m = (m - m.min()) / (m.max() - m.min() + 1e-6)
    return cv2.resize(m, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_LINEAR)


def recortar(img):
    """(RGBA do carro recortado, ok). Fica só o maior objeto, com o contorno preenchido (vidros incluídos) e borda suave.
    ok=False quando o carro não ficou bem separado do fundo: aí a arte usa a foto inteira em vez do recorte."""
    import cv2
    rgb = np.array(img.convert("RGB"))
    m = _mascara(rgb)
    binario = (np.clip((m - 0.12) / 0.3, 0, 1) > 0.5).astype(np.uint8)
    binario = cv2.morphologyEx(binario, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    lado = max(9, int(min(binario.shape) * 0.045))                 # abertura: corta o que só se liga ao carro por uma faixa fina (carro vizinho, poste)
    nucleo = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (lado, lado))
    aberto = cv2.morphologyEx(binario, cv2.MORPH_OPEN, nucleo)
    if aberto.sum() > 0.6 * binario.sum():
        binario = aberto
    n, rotulos, stats, _ = cv2.connectedComponentsWithStats(binario, 8)
    if n < 2:
        return img.convert("RGBA"), False
    maior = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    solido = np.zeros_like(binario)
    contornos, _ = cv2.findContours((rotulos == maior).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(solido, contornos, -1, 1, thickness=cv2.FILLED)
    h, w = solido.shape
    area = solido.sum() / (h * w)
    x, y, lw, lh = cv2.boundingRect(contornos[0] if len(contornos) == 1 else np.vstack(contornos))
    ok = 0.12 <= area <= 0.88 and lw >= 0.5 * w
    alfa = cv2.erode(solido, np.ones((3, 3), np.uint8)).astype(np.float32)
    alfa = cv2.GaussianBlur(alfa, (0, 0), 1.6)
    saida = img.convert("RGBA")
    saida.putalpha(Image.fromarray((alfa * 255).astype(np.uint8)))
    return saida.crop(saida.getbbox()), ok


# ---------------------------------------------------------------- desenho
def _fundo(w, h):
    topo, base = np.array(FUNDO_A, np.float32), np.array(FUNDO_B, np.float32)
    t = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    img = Image.fromarray((topo + (base - topo) * t).repeat(w, axis=1).astype(np.uint8), "RGB").convert("RGBA")
    brilho = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(brilho).ellipse((w * 0.05, h * 0.30, w * 0.95, h * 0.78), fill=VERDE + (46,))
    return Image.alpha_composite(img, brilho.filter(ImageFilter.GaussianBlur(w * 0.09)))


def _colar_carro(tela, carro, zona, w):
    topo, base = zona
    alvo_l = int(w * 0.94)
    escala = min(alvo_l / carro.width, (base - topo) * 0.9 / carro.height)
    carro = carro.resize((max(1, int(carro.width * escala)), max(1, int(carro.height * escala))), Image.LANCZOS)
    x, y = (w - carro.width) // 2, base - carro.height - 30
    sombra = Image.new("RGBA", tela.size, (0, 0, 0, 0))
    ImageDraw.Draw(sombra).ellipse((x + carro.width * 0.04, y + carro.height - 22, x + carro.width * 0.96, y + carro.height + 30), fill=(0, 0, 0, 190))
    tela.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(16)))
    reflexo = ImageOps.flip(carro)
    reflexo = reflexo.crop((0, 0, reflexo.width, int(reflexo.height * 0.30)))
    degrade = np.tile(np.linspace(0.30, 0, reflexo.height, dtype=np.float32)[:, None], (1, reflexo.width))
    alfa = np.array(reflexo.getchannel("A"), np.float32) / 255 * degrade
    reflexo.putalpha(Image.fromarray((alfa * 255).astype(np.uint8)))
    tela.alpha_composite(reflexo, (x, y + carro.height - 6))
    tela.alpha_composite(carro, (x, y))


def _texto_centro(d, w, y, texto, fonte, cor, folga=0):
    larg = d.textlength(texto, font=fonte)
    d.text(((w - larg) / 2, y), texto, font=fonte, fill=cor)
    return larg


def _selo(d, x, y, texto, fonte, h, forte=False):
    larg = d.textlength(texto, font=fonte) + h + 22
    d.rounded_rectangle((x, y, x + larg, y + h), radius=h // 2, outline=VERDE, width=2, fill=(37, 211, 102, 38) if forte else (255, 255, 255, 10))
    cx, cy, r = x + h * 0.55, y + h / 2, h * 0.17            # visto desenhado (as fontes da marca não têm o símbolo)
    d.line([(cx - r, cy), (cx - r * 0.3, cy + r * 0.8), (cx + r * 1.1, cy - r * 0.8)], fill=VERDE, width=max(3, h // 12), joint="curve")
    d.text((x + h * 0.95 + 8, y + (h - fonte.size) / 2 - 3), texto, font=fonte, fill=BRANCO)
    return larg


def _linha_selos(d, w, y, textos, fonte, h, forte):
    """Centraliza os selos; o que não cabe vai para a linha de baixo."""
    folga, linhas, atual, soma = 14, [], [], 0
    for t in textos:
        larg = d.textlength(t, font=fonte) + h + 22
        if atual and soma + folga + larg > w - 100:
            linhas.append(atual)
            atual, soma = [], 0
        atual.append((t, larg))
        soma += larg + (folga if len(atual) > 1 else 0)
    linhas.append(atual)
    for i, linha in enumerate(linhas):
        total = sum(l for _, l in linha) + folga * (len(linha) - 1)
        x = (w - total) / 2
        for t, larg in linha:
            _selo(d, x, y + i * (h + 12), t, fonte, h, forte)
            x += larg + folga
    return len(linhas) * (h + 12)


def _numero(valor):
    return f"{int(valor):,}".replace(",", ".")


def desenhar(carro_png, v, formato, estilo, ok_recorte=True, foto_inteira=None):
    f = FORMATOS[formato]
    w, h = f["w"], f["h"]
    tela = _fundo(w, h)
    if ok_recorte:
        _colar_carro(tela, carro_png, f["carro"], w)
    else:                                                                    # recorte ruim: a foto inteira, sem inventar nada
        foto = ImageOps.fit(foto_inteira.convert("RGB"), (w, f["carro"][1] - f["carro"][0] + 60), Image.LANCZOS).convert("RGBA")
        tela.alpha_composite(foto, (0, f["carro"][0] - 20))
    camada = Image.new("RGBA", tela.size, (0, 0, 0, 0))             # textos e selos numa camada à parte: a transparência dos selos mistura de verdade
    d = ImageDraw.Draw(camada)
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGBA")
        logo.thumbnail((250, 130))
        camada.alpha_composite(logo, (56, f["logo"]))
    d.text((w - 56 - d.textlength("SEMINOVOS · OLINDA", font=_fonte(30, False)), f["logo"] + 30), "SEMINOVOS · OLINDA", font=_fonte(30, False), fill=CINZA)
    marca_modelo = f"{v.marca_fmt} {v.modelo_fmt}".upper()
    tam = f["fnome"]
    while d.textlength(marca_modelo, font=_fonte(tam)) > w - 120 and tam > 40:
        tam -= 4
    _texto_centro(d, w, f["nome"], marca_modelo, _fonte(tam), BRANCO)
    sub = " ".join(x for x in (v.versao_fmt, str(v.ano)) if x).upper()
    _texto_centro(d, w, f["nome"] + tam + 6, sub, _fonte(max(30, tam // 2), False), VERDE)
    # preço
    escala = 1.0 if estilo == "oferta" else 0.72
    if v.valor_venda:
        grande, pequeno = _fonte(int(170 * escala)), _fonte(int(58 * escala))
        numero, rs = _numero(v.valor_venda), "R$"
        larg = d.textlength(rs, font=pequeno) + 14 + d.textlength(numero, font=grande)
        x0, y0 = (w - larg) / 2, f["preco"] + (0 if estilo == "oferta" else 24)
        d.text((x0, y0 + 14 * escala), rs, font=pequeno, fill=BRANCO)
        d.text((x0 + d.textlength(rs, font=pequeno) + 14, y0), numero, font=grande, fill=VERDE)
    # selos
    selos = ["GARANTIA 90 DIAS", "VISTORIA CAUTELAR APROVADA", "ENTRADA NO CARTÃO EM ATÉ 21X"] if estilo == "confianca" \
        else ["GARANTIA 90 DIAS", "ENTRADA NO CARTÃO EM ATÉ 21X"]
    alto = 56 if estilo == "confianca" else 50
    usado = _linha_selos(d, w, f["selos"], selos, _fonte(30 if estilo == "confianca" else 28, False), alto, estilo == "confianca")
    # chamada
    y_cta = max(f["cta"], f["selos"] + usado + 8)
    d.rounded_rectangle((60, y_cta, w - 60, y_cta + 88), radius=44, fill=VERDE)
    texto = f"CHAME NO WHATSAPP · {settings.LOJA.get('whatsapp_fmt', '')}"
    ft = _fonte(46)
    d.text(((w - d.textlength(texto, font=ft)) / 2, y_cta + 18), texto, font=ft, fill=(4, 33, 15))
    return Image.alpha_composite(tela, camada).convert("RGB")


# ---------------------------------------------------------------- arquivo em cache
def pasta():
    p = Path(getattr(settings, "ARTES_CACHE", Path(settings.BASE_DIR) / "media_cache" / "artes"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def _assinatura(v, foto, estilo, formato):
    base = f"{VERSAO}|{v.pk}|{foto.pk if foto else 0}|{estilo}|{formato}|{v.marca}|{v.modelo}|{v.versao}|{v.ano}|{v.valor_venda}|{settings.LOJA.get('whatsapp_fmt')}"
    return hashlib.sha1(base.encode()).hexdigest()[:12]


def foto_escolhida(v, foto_id=None):
    lista, _ = fotos.midia_do_veiculo(v.pk)
    if foto_id:
        achada = next((f for f in lista if str(f.pk) == str(foto_id)), None)
        if achada:
            return achada, lista
    return (lista[0] if lista else None), lista


def gerar(v, estilo="oferta", formato="feed", foto_id=None, recorte=recortar):
    """Caminho do JPEG da arte (refaz só se algo mudou). Levanta FileNotFoundError sem foto e RuntimeError sem o modelo."""
    if estilo not in ESTILOS or formato not in FORMATOS:
        raise ValueError("estilo ou formato desconhecido")
    foto, _ = foto_escolhida(v, foto_id)
    if not foto:
        raise FileNotFoundError("O carro não tem foto.")
    destino = pasta() / f"{v.pk}-{estilo}-{formato}-{_assinatura(v, foto, estilo, formato)}.jpg"
    if destino.exists():
        return destino
    if recorte is recortar and not disponivel():
        raise RuntimeError("Falta o modelo de recorte (studio/modelos/u2netp.onnx).")
    original = ImageOps.exif_transpose(Image.open(io.BytesIO(fotos._bytes_originais(foto)))).convert("RGB")
    original.thumbnail((1600, 1600))
    carro, ok = recorte(original)
    arte = desenhar(carro, v, formato, estilo, ok, original)
    tmp = destino.with_suffix(".tmp")
    arte.save(tmp, format="JPEG", quality=92, optimize=True)
    tmp.replace(destino)
    for antigo in pasta().glob(f"{v.pk}-{estilo}-{formato}-*.jpg"):             # só a versão atual fica
        if antigo != destino:
            antigo.unlink(missing_ok=True)
    return destino
