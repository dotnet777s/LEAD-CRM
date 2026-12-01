"""Checagem do vídeo pronto (portão de qualidade pós-render): formato, áudio, duração e volume, lidos do próprio arquivo."""
import re
import subprocess

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def _lida(caminho):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(caminho), "-af", "volumedetect", "-vn", "-f", "null", "-"], capture_output=True, timeout=180)
    return r.stderr.decode("utf-8", "replace")


def checar_video(caminho, esperado_s=None, narrado=True):
    """Lista de itens {nome, ok, msg}. `narrado`: o vídeo precisa ter voz audível."""
    txt = _lida(caminho)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", txt)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    tam = re.search(r"Video:.*?, (\d{3,4})x(\d{3,4})", txt)
    w, h = (int(tam.group(1)), int(tam.group(2))) if tam else (0, 0)
    tem_audio = "Audio:" in txt
    media = re.search(r"mean_volume: (-?[\d.]+) dB", txt)
    pico = re.search(r"max_volume: (-?[\d.]+) dB", txt)
    media = float(media.group(1)) if media else None
    pico = float(pico.group(1)) if pico else None
    itens = []

    def C(nome, ok, msg):
        itens.append({"nome": nome, "ok": bool(ok), "msg": "" if ok else msg})

    C(f"Formato vertical {w}x{h}", (w, h) == (1080, 1920), f"O vídeo está {w}x{h}; o Story pede 1080x1920.")
    C("Tem áudio", tem_audio or not narrado, "O vídeo saiu sem áudio.")
    C(f"Duração {dur:.0f} s", 8 <= dur <= 60, f"Duração de {dur:.0f} s fora do ideal (8 a 60 s).")
    if esperado_s:
        C("Duração igual ao roteiro", abs(dur - esperado_s) <= 1.5, f"O vídeo tem {dur:.1f} s e o roteiro previa {esperado_s:.1f} s.")
    if narrado and media is not None:
        C(f"Volume médio {media:.0f} dB", -28 <= media <= -9, f"Volume médio de {media:.0f} dB: a voz pode ficar baixa ou alta demais.")
    if pico is not None:
        C("Sem estourar o áudio", pico < -0.1, f"O áudio estoura (pico {pico:.1f} dB).")
    return itens
