"""Capa padrão da loja (1080x1920): a mesma moldura em todo vídeo, com o carro, o modelo e o ano.

Os textos ficam dentro do miolo 4:5 (o recorte da grade do Instagram). Sem preço e sem quilometragem.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

import editorial as E
import produtor as P

W, H = P.W, P.H


def quadro(video, instante, destino):
    P.rodar(["-ss", f"{max(float(instante), 0):.2f}", "-i", str(video), "-frames:v", "1", "-q:v", "2", str(destino)])


def desenhar(foto, carro, marca, logo, destino):
    base = ImageOps.fit(Image.open(foto).convert("RGB"), (W, H), Image.LANCZOS).convert("RGBA")
    cor = P.cor_hex((marca.get("cores") or {}).get("primaria"))
    sombra = Image.new("L", (1, H), 0)
    for y in range(H):
        sombra.putpixel((0, y), int(max(150 * (1 - y / 480), 235 * min(max((y - 780) / 500, 0), 1), 0)))
    preto = Image.new("RGBA", (W, H), (6, 8, 10, 255))
    preto.putalpha(sombra.resize((W, H)))
    base.alpha_composite(preto)

    def centro(img, y):
        base.alpha_composite(img, ((W - img.width) // 2, int(y)))
        return y + img.height

    if logo and Path(logo).exists():
        lg = Image.open(logo).convert("RGBA")
        lg.thumbnail((380, 170), Image.LANCZOS)
        centro(lg, 310)
    y = 1060
    nome_marca = str(carro.get("marca") or "").upper()
    if nome_marca:
        y = centro(E.texto(nome_marca, E.fonte(48, "SemiBold"), italico=False, espaco=14), y)
    y = centro(E.ajustado(str(carro.get("modelo") or "").upper(), 240, W - 120), y - 6)
    y = centro(E.barra(520, cor, 10), y + 4) + 26
    tags = [E.etiqueta(t, cor if i == 0 else (255, 255, 255), (14, 14, 14))
            for i, t in enumerate(x for x in (str(carro.get("ano") or ""), str(carro.get("cambio") or "")) if x)]
    x = (W - sum(t.width + 14 for t in tags) + 14) // 2
    for t in tags:
        base.alpha_composite(t, (x, int(y)))
        x += t.width + 14
    cidade = str(marca.get("cidade") or "").strip()
    rodape = "TOPCAR VEÍCULOS" + (f"  •  {cidade.upper()}" if cidade else "")
    centro(E.ajustado(rodape, 34, W - 200, variacao="SemiBold", italico=False, espaco=8, minimo=24), max(y + 110, 1540))
    base.convert("RGB").save(destino, "JPEG", quality=92)
    return destino


def gerar(video_take, instante, carro, marca, logo, destino):
    """Tira o quadro do take de fora e monta a capa em `destino`."""
    tmp = Path(f"{destino}.quadro.jpg")
    try:
        quadro(video_take, instante, tmp)
        return desenhar(tmp, carro, marca, logo, destino)
    finally:
        tmp.unlink(missing_ok=True)
