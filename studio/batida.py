"""Cortes no ritmo da música: acha a batida da trilha e leva cada troca de imagem para cima dela.

Só numpy + ffmpeg. A fala nunca é cortada: o fim de cada bloco falado avança até a próxima batida (ou meia batida); os cortes internos
(troca de imagem no meio da fala) vão para a batida mais próxima.
"""
import subprocess

import imageio_ffmpeg
import numpy as np

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
TAXA = 11025
SALTO = 128
FPS = 30


def _ataques(sinal):
    """Força de cada começo de som (quanto a energia dos graves e médios sobe de um instante para o outro)."""
    janela = 512
    n = 1 + (len(sinal) - janela) // SALTO
    if n < 200:
        return None
    idx = np.arange(janela)[None, :] + SALTO * np.arange(n)[:, None]
    espectro = np.log1p(np.abs(np.fft.rfft(sinal[idx] * np.hanning(janela), axis=1)))
    sobe = np.maximum(np.diff(espectro, axis=0), 0).sum(axis=1)
    sobe = sobe - np.convolve(sobe, np.ones(32) / 32, mode="same")
    return np.maximum(sobe, 0)


def grade_do_sinal(sinal):
    """(periodo_s, fase_s) da batida, ou None quando a música não tem pulso claro."""
    forca = _ataques(np.asarray(sinal, dtype=np.float32))
    if forca is None or forca.max() <= 0:
        return None
    passo = SALTO / TAXA
    x = np.arange(len(forca))
    melhor = (0.0, 0.0, 0.0)
    for periodo in np.arange(60 / 170, 60 / 80, 0.0005):  # 80 a 170 batidas por minuto
        p = periodo / passo
        fases = np.arange(0, p, 1.0)
        batidas = fases[:, None] + p * np.arange(int((len(forca) - p) / p))[None, :]
        notas = np.interp(batidas, x, forca).mean(axis=1)
        k = int(notas.argmax())
        if notas[k] > melhor[0]:
            melhor = (float(notas[k]), float(periodo), float(fases[k] * passo))
    nota, periodo, fase = melhor
    if nota < 2.0 * float(forca.mean()):
        return None
    return periodo, (fase + 256 / TAXA) % periodo  # o ataque aparece no meio da janela de análise


def grade(arquivo, segundos=45):
    """Batida do arquivo de música (lê o começo dele, que é o trecho que toca no vídeo)."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-t", str(segundos), "-i", str(arquivo), "-ac", "1", "-ar", str(TAXA), "-f", "f32le", "-"],
                       capture_output=True, timeout=120)
    if r.returncode or len(r.stdout) < TAXA * 4 * 8:
        return None
    return grade_do_sinal(np.frombuffer(r.stdout, dtype=np.float32))


def encaixar(cenas, g):
    """Cópia das cenas com as trocas de imagem em cima da batida. `g`: (periodo, fase) de grade()."""
    if not g or not cenas:
        return cenas
    periodo, fase = g
    unidade = periodo if periodo <= 0.42 else periodo / 2  # música lenta: vale a meia batida
    cenas = [dict(c) for c in cenas]

    def ponto(t, acima):
        k = (t - fase) / unidade
        k = np.ceil(k - 1e-6) if acima else np.round(k)
        return round(float(fase + k * unidade) * FPS) / FPS

    fim = 0.0       # onde a cena atual começa, já no ritmo
    atraso = 0.0    # quanto o começo da cena atual andou dentro do bloco falado
    for i, c in enumerate(cenas):
        dur = float(c["dur"])
        proxima = cenas[i + 1] if i + 1 < len(cenas) else None
        if atraso and c.get("palavras"):
            c["palavras"] = [[w, round(a - atraso, 3), round(b - atraso, 3)] for w, a, b in c["palavras"]]
        alvo = fim + dur - atraso
        if proxima is not None and proxima.get("corte"):  # corte interno: batida mais próxima, sem deixar plano relâmpago
            novo = ponto(alvo, False)
            if novo - fim < 0.7 or alvo + float(proxima["dur"]) - novo < 0.7:
                novo = alvo
            atraso = novo - alvo
        else:  # fim da fala: só avança (a voz nunca é cortada)
            novo = ponto(alvo - 0.04, True)
            atraso = 0.0
        c["dur"] = round(novo - fim, 4)
        fim = novo
    return cenas
