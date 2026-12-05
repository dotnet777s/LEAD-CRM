"""Recorte do carro (modelo U²-Net pequeno, via OpenCV) para o efeito de PALAVRA ATRÁS DO CARRO.

O modelo fica em studio/modelos/u2netp.onnx (4,5 MB, projeto rembg/U²-Net, licença Apache 2.0). Sem o arquivo, ou quando o take não tem um
carro bem separado do fundo (interior, detalhe muito perto), o efeito simplesmente não é aplicado e o vídeo sai normal.
"""
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

import editorial as E
import produtor as P

W, H, FPS = P.W, P.H, P.FPS
MODELO = Path(__file__).parent / "modelos" / "u2netp.onnx"
_REDE = None


def disponivel():
    return MODELO.exists()


def mascara(rgb):
    """Quadro RGB (H, W, 3) → matriz 0..1 do que está em primeiro plano."""
    global _REDE
    import cv2
    if _REDE is None:
        _REDE = cv2.dnn.readNetFromONNX(str(MODELO))
    x = cv2.resize(rgb, (320, 320), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
    x = (x - np.float32((0.485, 0.456, 0.406))) / np.float32((0.229, 0.224, 0.225))
    _REDE.setInput(x.transpose(2, 0, 1)[None].astype(np.float32))
    m = _REDE.forward(_REDE.getUnconnectedOutLayersNames()[0])[0, 0]
    m = (m - m.min()) / (m.max() - m.min() + 1e-6)
    m = np.clip((m - 0.08) / 0.30, 0, 1)  # lataria clara sai meio transparente no modelo: firma o que é carro
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    return cv2.resize(m, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_LINEAR)


def altura_da_palavra(m, alfa, x):
    """Em que linha colocar a palavra para o carro esconder só um pedaço dela (25–40%). `alfa`: 0..1 da palavra. None = o take não serve."""
    if not 0.08 <= float(m.mean()) <= 0.55:
        return None
    alt, larg = alfa.shape
    total = float(alfa.sum()) or 1.0
    melhor = None
    for y in range(P.ZONA_TOPO + 10, int(H * 0.55), 12):
        escondido = float((alfa * m[y:y + alt, x:x + larg]).sum()) / total
        if escondido > 0.42:
            break
        if escondido >= 0.12:
            melhor = y
            if escondido >= 0.28:
                break
    return melhor


def palavra_atras(video_in, video_out, palavra, cor, dur):
    """Grava `video_out` com `palavra` gigante atrás do carro. Devolve False (sem gravar) se o take não servir."""
    if not disponivel():
        return False
    ler = [P.FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(video_in), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    tam = W * H * 3
    leitor = subprocess.Popen(ler, stdout=subprocess.PIPE)
    escritor = None
    try:
        bruto = leitor.stdout.read(tam)
        if len(bruto) < tam:
            return False
        quadro = np.frombuffer(bruto, np.uint8).reshape(H, W, 3)
        m = mascara(quadro)
        txt = E.ajustado(palavra.upper(), 460, W - 60, variacao="Bold Condensed", italico=True)
        x = (W - txt.width) // 2
        destino_y = altura_da_palavra(m, np.asarray(txt.getchannel("A"), np.float32) / 255, x)
        if destino_y is None:
            return False
        escritor = subprocess.Popen([P.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(video_out)], stdin=subprocess.PIPE)
        suave, k = m, 0
        while len(bruto) == tam:
            quadro = np.frombuffer(bruto, np.uint8).reshape(H, W, 3)
            if k:
                suave = 0.4 * suave + 0.6 * mascara(quadro)  # média no tempo: a borda não "ferve"
            p = min(max((k / FPS - 0.1) / 0.9, 0.0), 1.0)
            e = 1 - (1 - p) ** 3
            camada = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            if p > 0:
                t = txt.copy()
                t.putalpha(t.getchannel("A").point(lambda v: int(v * min(p * 1.8, 1.0))))
                camada.paste(t, (x, destino_y + int((1 - e) * 150)), t)  # sobe de trás do carro
            c = np.asarray(camada, dtype=np.float32)
            a = (c[..., 3] / 255.0) * (1.0 - suave)
            saida = quadro.astype(np.float32) * (1 - a[..., None]) + c[..., :3] * a[..., None]
            escritor.stdin.write(saida.astype(np.uint8).tobytes())
            k += 1
            bruto = leitor.stdout.read(tam)
        escritor.stdin.close()
        return escritor.wait(timeout=600) == 0
    finally:
        leitor.kill()
        if escritor and escritor.poll() is None:
            escritor.kill()
