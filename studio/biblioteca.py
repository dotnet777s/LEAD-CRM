"""Biblioteca de áudio do Studio: músicas de fundo e efeitos sonoros.

- Vem com um pacote próprio (sintetizado aqui, sem direitos autorais): 12 músicas de estilos diferentes, com introdução, desenvolvimento e final,
  e ~44 efeitos variados (transições, impactos, subidas, interface, dinheiro, carro...).
- Você pode adicionar as suas próprias faixas e efeitos (MP3/WAV licenciados): entram na mesma lista e são usados pelo editor e pelos vídeos automáticos.
- `escolher_musica` e `escolher_efeitos` revezam as faixas para os vídeos não repetirem sempre a mesma coisa.
"""
import json
import random
import subprocess
import time
import uuid
from pathlib import Path

import imageio_ffmpeg
import numpy as np

SR = 44100
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def uid(prefixo=""):
    return prefixo + uuid.uuid4().hex[:8]


# ---------------------------------------------------------------- síntese (números → som)
def tempo(n):
    return np.arange(n) / SR


def adsr(n, a=0.005, d=0.1, s=0.6, r=0.1):
    e = np.ones(n)
    na, nd, nr = int(a * SR), int(d * SR), int(r * SR)
    na, nd, nr = max(na, 1), max(nd, 1), max(nr, 1)
    e[:na] = np.linspace(0, 1, na)
    if na + nd < n:
        e[na:na + nd] = np.linspace(1, s, nd)
        e[na + nd:] = s
    if nr < n:
        e[-nr:] *= np.linspace(1, 0, nr)
    return e


def decai(n, tau):
    return np.exp(-tempo(n) / max(tau, 1e-4))


def nota_hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def harm(freq, n, pesos, detune=0.0, fase=0.0):
    """Síntese aditiva (suave, sem serrilhado): soma de harmônicos com os pesos dados."""
    t = tempo(n)
    y = np.zeros(n)
    for k, w in enumerate(pesos, 1):
        if freq * k < SR / 2.2:
            y += w * np.sin(2 * np.pi * freq * (1 + detune) * k * t + fase * k)
    return y


SERRA = [1 / k for k in range(1, 9)]
QUADRADA = [1 / k if k % 2 else 0 for k in range(1, 12)]
SUAVE = [1, 0.35, 0.12, 0.05]
ELETRICO = [1, 0.5, 0.45, 0.3, 0.2, 0.1]


def passa_alta(x, c=0.97):
    y = np.zeros_like(x)
    y[1:] = x[1:] - c * x[:-1]
    return y


def passa_baixa(x, a=0.2):
    # filtro de um polo via FFT (rápido para arrays grandes)
    n = len(x)
    f = np.fft.rfft(x)
    fr = np.fft.rfftfreq(n, 1 / SR)
    corte = max(a * SR / 2, 50)
    f *= 1 / (1 + (fr / corte) ** 4)
    return np.fft.irfft(f, n)


def filtro_faixa(x, f1, f2):
    n = len(x)
    f = np.fft.rfft(x)
    fr = np.fft.rfftfreq(n, 1 / SR)
    f *= (1 / (1 + (f1 / np.maximum(fr, 1)) ** 4)) * (1 / (1 + (fr / max(f2, 1)) ** 4))
    return np.fft.irfft(f, n)


def normaliza(x, pico=0.9):
    m = np.max(np.abs(x)) or 1.0
    return x / m * pico


def mistura(destino, som, inicio, ganho=1.0):
    i = int(inicio * SR)
    if i >= len(destino):
        return
    n = min(len(som), len(destino) - i)
    destino[i:i + n] += som[:n] * ganho


# ---------------------------------------------------------------- sons de bateria / instrumentos (um disparo cada)
def bumbo(forte=1.0, grave=48, queda=110):
    n = int(0.42 * SR)
    t = tempo(n)
    f = grave + queda * np.exp(-t * 28)
    fase = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(fase) * decai(n, 0.17) * forte + 0.25 * forte * np.sin(fase * 2) * decai(n, 0.04)


def caixa(rng, tom=190, corpo=0.5, ruido=0.9):
    n = int(0.26 * SR)
    t = tempo(n)
    r = passa_alta(rng.standard_normal(n), 0.9) * decai(n, 0.07) * ruido
    return r + np.sin(2 * np.pi * tom * t) * decai(n, 0.05) * corpo


def palma(rng):
    n = int(0.3 * SR)
    y = np.zeros(n)
    for d in (0, 0.011, 0.023, 0.036):
        r = filtro_faixa(rng.standard_normal(n), 900, 5200) * decai(n, 0.045)
        mistura(y, r[: int(0.18 * SR)], d)
    return y * 1.4


def chimbal(rng, aberto=False):
    n = int((0.22 if aberto else 0.06) * SR)
    return passa_alta(passa_alta(rng.standard_normal(n), 0.95), 0.95) * decai(n, 0.09 if aberto else 0.02) * 0.9


def tom_perc(freq=160):
    n = int(0.3 * SR)
    t = tempo(n)
    return np.sin(2 * np.pi * (freq + 60 * np.exp(-t * 20)) * t) * decai(n, 0.1)


def sino(freq=800):
    n = int(0.5 * SR)
    return (harm(freq, n, [1, 0.6, 0.4], 0) + 0.5 * np.sin(2 * np.pi * freq * 2.76 * tempo(n))) * decai(n, 0.18) * 0.6


def baixo(freq, dur, tipo="sub"):
    n = int(dur * SR)
    pesos = {"sub": [1, 0.25, 0.08], "serra": [1, 0.5, 0.33, 0.25, 0.2], "eletrico": ELETRICO}[tipo]
    return harm(freq, n, pesos) * adsr(n, 0.004, 0.08, 0.8, 0.05)


def acorde(notas, dur, tipo="stab", brilho=1.0):
    n = int(dur * SR)
    y = np.zeros(n)
    for m in notas:
        for dt in (-0.004, 0.004):
            if tipo == "pad":
                y += harm(nota_hz(m), n, SUAVE, dt)
            else:
                y += harm(nota_hz(m), n, [1, 0.6 * brilho, 0.35 * brilho, 0.2 * brilho], dt)
    env = adsr(n, 0.5, 0.2, 0.8, 0.6) if tipo == "pad" else adsr(n, 0.004, 0.12, 0.35, 0.1)
    return y * env / max(len(notas), 1)


def pluck(freq, dur=0.35):
    n = int(dur * SR)
    return harm(freq, n, [1, 0.7, 0.5, 0.3, 0.15]) * decai(n, dur / 3) * 0.7


def rhodes(freq, dur=0.9):
    n = int(dur * SR)
    t = tempo(n)
    return (harm(freq, n, [1, 0.25, 0.1]) + 0.35 * np.sin(2 * np.pi * freq * 4 * t) * decai(n, 0.05)) * decai(n, dur / 2.2) * 0.8


def lead(freq, dur, vibrato=True):
    n = int(dur * SR)
    t = tempo(n)
    f = freq * (1 + (0.004 * np.sin(2 * np.pi * 5.5 * t) * np.minimum(t * 3, 1) if vibrato else 0))
    fase = 2 * np.pi * np.cumsum(f) / SR
    return (np.sin(fase) + 0.4 * np.sin(2 * fase) + 0.2 * np.sin(3 * fase)) * adsr(n, 0.01, 0.1, 0.7, 0.08) * 0.6


# ---------------------------------------------------------------- músicas
ESTILOS = {
    "house": dict(nome="House energético", humor="energia", bpm=124, raiz=57, escala=[0, 3, 7, 10], prog=[0, 8, 3, 10], grade="house"),
    "phonk": dict(nome="Phonk (car edit)", humor="agressivo", bpm=132, raiz=53, escala=[0, 3, 7, 10], prog=[0, 0, 8, 7], grade="phonk"),
    "trap": dict(nome="Trap escuro", humor="premium", bpm=140, raiz=50, escala=[0, 3, 7, 10], prog=[0, 5, 8, 3], grade="trap"),
    "funk": dict(nome="Funk BR (batidão)", humor="energia", bpm=130, raiz=52, escala=[0, 3, 7], prog=[0, 0, 5, 7], grade="funk"),
    "lofi": dict(nome="Lo-fi calmo", humor="calmo", bpm=84, raiz=60, escala=[0, 4, 7, 11], prog=[0, 9, 5, 7], grade="lofi"),
    "pop": dict(nome="Pop animado", humor="alegre", bpm=118, raiz=60, escala=[0, 4, 7], prog=[0, 7, 9, 5], grade="pop"),
    "dembow": dict(nome="Dembow / reggaeton", humor="alegre", bpm=96, raiz=57, escala=[0, 3, 7], prog=[0, 8, 3, 7], grade="dembow"),
    "synthwave": dict(nome="Synthwave (retrô)", humor="nostalgia", bpm=108, raiz=57, escala=[0, 3, 7, 10], prog=[0, 8, 3, 10], grade="synth"),
    "cinematico": dict(nome="Cinematográfico", humor="premium", bpm=90, raiz=50, escala=[0, 3, 7, 10], prog=[0, 8, 5, 10], grade="cine"),
    "corporativo": dict(nome="Corporativo confiante", humor="confianca", bpm=100, raiz=60, escala=[0, 4, 7, 11], prog=[0, 5, 9, 7], grade="corp"),
    "house2": dict(nome="Deep house (noite)", humor="premium", bpm=120, raiz=55, escala=[0, 3, 7, 10], prog=[0, 5, 3, 8], grade="house"),
    "pop2": dict(nome="Pop de verão", humor="alegre", bpm=124, raiz=62, escala=[0, 4, 7], prog=[0, 9, 5, 7], grade="pop"),
}


def acordes_da_prog(est):
    notas = []
    for g in est["prog"]:
        base = est["raiz"] + g
        menor = est["escala"][1] == 3
        notas.append([base, base + (3 if menor else 4), base + 7] + ([base + 10] if menor and 10 in est["escala"] else []))
    return notas


def gerar_musica(chave, dur=44.0, semente=1):
    est = ESTILOS[chave]
    rng = np.random.default_rng(semente)
    py = random.Random(semente)
    bpm = est["bpm"]
    passo = 60 / bpm / 4            # semicolcheia
    n_passos = int(dur / passo)
    y = np.zeros(int((dur + 1.5) * SR))
    acordes = acordes_da_prog(est)
    grade = est["grade"]
    swing = 0.06 * passo if grade in ("lofi", "funk") else 0.0
    bumbo_s, caixa_s, palma_s = bumbo(1.0), caixa(rng), palma(rng)
    hat_f, hat_a = chimbal(rng), chimbal(rng, True)
    # melodia (motivo) em notas da escala
    escala = [est["raiz"] + 12 + g for g in est["escala"]] + [est["raiz"] + 24 + g for g in est["escala"]]
    motivo = [py.choice(escala) for _ in range(8)]
    padrao_bumbo = {"house": [0, 4, 8, 12], "phonk": [0, 3, 6, 10, 12], "trap": [0, 7, 10], "funk": [0, 3, 6, 8, 11, 14], "lofi": [0, 5, 8, 11], "pop": [0, 4, 8, 12],
                    "dembow": [0, 4, 8, 12], "synth": [0, 4, 8, 12], "cine": [0, 8], "corp": [0, 6, 8, 14]}[grade]
    padrao_caixa = {"house": [4, 12], "phonk": [4, 12], "trap": [8], "funk": [4, 12], "lofi": [4, 12], "pop": [4, 12], "dembow": [3, 6, 11, 14], "synth": [4, 12], "cine": [8], "corp": [4, 12]}[grade]
    for p in range(n_passos):
        t = p * passo + (swing if p % 2 else 0)
        compasso, i = divmod(p, 16)
        sec = compasso % 8                       # forma: 0-1 intro · 2-3 corpo · 4-5 pico · 6-7 queda
        total_c = n_passos // 16
        ultimo = compasso >= total_c - 1
        ac = acordes[(compasso // 1) % len(acordes)]
        # camada de base (pad/acorde) em todo o compasso
        if i == 0:
            tipo = "pad" if grade in ("cine", "lofi", "synth", "corp") else "stab"
            mistura(y, acorde([m for m in ac], passo * 16, "pad" if tipo == "pad" else "pad"), t, 0.16 if tipo == "pad" else 0.1)
        # bateria entra depois da introdução
        if compasso >= 1 and not (ultimo and i > 0):
            if i in padrao_bumbo:
                mistura(y, bumbo_s, t, 0.85 if sec != 6 else 0.5)
            if i in padrao_caixa and sec != 0:
                mistura(y, palma_s if grade in ("house", "pop", "funk") else caixa_s, t, 0.5)
            if grade in ("house", "pop", "synth", "corp", "dembow") and i % 2 == 0 and sec >= 1:
                mistura(y, hat_f, t, 0.22 + 0.05 * (i % 4 == 2))
            if grade in ("trap", "phonk", "funk", "lofi") and sec >= 1:
                mistura(y, hat_f, t, 0.18)
                if grade == "trap" and i % 4 == 3 and sec >= 2:
                    mistura(y, hat_f, t + passo / 2, 0.14)
            if i == 14 and sec in (3, 7):
                mistura(y, hat_a, t, 0.2)
        # baixo
        if compasso >= 1 and sec != 0 and not ultimo:
            raiz_ac = ac[0] - 24
            if grade in ("house", "synth", "pop", "corp") and i % 4 in (2, 3):
                mistura(y, baixo(nota_hz(raiz_ac), passo * 1.6, "serra" if grade in ("house", "synth") else "sub"), t, 0.32)
            elif grade in ("phonk", "trap") and i in (0, 7, 10):
                mistura(y, baixo(nota_hz(raiz_ac - 12), passo * 3, "sub"), t, 0.55)
            elif grade in ("funk", "dembow") and i in (0, 3, 6, 8, 11, 14):
                mistura(y, baixo(nota_hz(raiz_ac), passo * 1.5, "eletrico"), t, 0.38)
            elif grade in ("lofi", "cine") and i in (0, 8):
                mistura(y, baixo(nota_hz(raiz_ac), passo * 7, "sub"), t, 0.4)
        # arpejo / melodia no corpo e no pico
        if sec >= 2 and sec <= 5 and not ultimo:
            if grade in ("house", "pop", "synth", "corp") and i % 2 == 0:
                nota = ac[(i // 2) % len(ac)] + 12
                mistura(y, pluck(nota_hz(nota), passo * 3), t, 0.14 if sec < 4 else 0.2)
            if grade in ("lofi",) and i in (0, 6, 10):
                mistura(y, rhodes(nota_hz(ac[(i // 3) % len(ac)] + 12)), t, 0.16)
            if grade in ("phonk", "trap", "funk", "dembow") and i in (2, 10) and sec >= 3:
                mistura(y, sino(nota_hz(motivo[(compasso + i) % 8])), t, 0.12)
            if sec in (4, 5) and i % 8 == 0:
                mistura(y, lead(nota_hz(motivo[(compasso * 2 + i // 8) % 8]), passo * 6), t, 0.12)
            if grade == "cine" and i == 0 and sec in (2, 4):
                mistura(y, tom_perc(70) * 1.2, t, 0.7)
        # varredura de energia antes do pico
        if sec == 3 and i >= 8 and grade in ("house", "pop", "trap", "phonk", "synth"):
            mistura(y, caixa_s, t, 0.12 + 0.02 * (i - 8))
    # "pumping" leve (sidechain falso) no house/pop
    if grade in ("house", "pop", "synth"):
        t = tempo(len(y))
        y *= 1 - 0.28 * np.exp(-((t % (60 / bpm)) * 9))
    # entrada e saída suaves
    y = y[: int(dur * SR)]
    fi, fo = int(0.15 * SR), int(2.2 * SR)
    y[:fi] *= np.linspace(0, 1, fi)
    y[-fo:] *= np.linspace(1, 0, fo)
    return normaliza(np.tanh(y * 1.4), 0.89)


# ---------------------------------------------------------------- efeitos
def varredura(dur, f0, f1, rng, ruido=0.85, faixa=0.5):
    n = int(dur * SR)
    t = tempo(n)
    f = f0 * (f1 / f0) ** (t / dur)
    fase = 2 * np.pi * np.cumsum(f) / SR
    r = filtro_faixa(rng.standard_normal(n), 400, 8000) * ruido
    return (r * (0.4 + 0.6 * np.sin(fase) ** 2) + np.sin(fase) * (1 - ruido))


def efeitos_definicao(rng):
    """Cada efeito: (id, nome, categoria, função → áudio)."""
    E = []

    def add(i, nome, cat, fn):
        E.append((i, nome, cat, fn))

    def whoosh(dur, f0, f1):
        def f():
            n = int(dur * SR)
            return filtro_faixa(rng.standard_normal(n), f0, f1) * np.sin(np.pi * np.linspace(0, 1, n)) ** 2
        return f
    for i, (d, a, b) in enumerate([(0.35, 500, 6000), (0.6, 300, 4000), (0.25, 1500, 9000), (0.9, 200, 2500), (0.45, 800, 7000)], 1):
        add(f"whoosh{i}", f"Whoosh {['rápido', 'médio', 'agudo', 'longo e grave', 'suave'][i - 1]}", "Transição", whoosh(d, a, b))

    def swipe(dir_=1):
        def f():
            n = int(0.4 * SR)
            t = tempo(n)
            fr = (800 + 4000 * np.linspace(0, 1, n) ** 2) if dir_ > 0 else (4800 - 4000 * np.linspace(0, 1, n))
            return (filtro_faixa(rng.standard_normal(n), 300, 7000) * 0.6 + np.sin(2 * np.pi * np.cumsum(fr) / SR) * 0.25) * np.sin(np.pi * np.linspace(0, 1, n)) ** 1.5
        return f
    add("swipe_sobe", "Swipe subindo", "Transição", swipe(1))
    add("swipe_desce", "Swipe descendo", "Transição", swipe(-1))

    def reverso():
        n = int(0.8 * SR)
        y = filtro_faixa(rng.standard_normal(n), 400, 5000)
        return y * np.linspace(0, 1, n) ** 2.2
    add("reverso", "Whoosh reverso (entrada)", "Transição", reverso)

    def glitch(k):
        def f():
            n = int(0.3 * SR)
            y = np.zeros(n)
            for _ in range(6 + k):
                seg = int(rng.uniform(0.01, 0.04) * SR)
                p = int(rng.uniform(0, 0.25) * SR)
                fim = min(seg, n - p)
                if fim <= 0:
                    continue
                som = np.sign(np.sin(2 * np.pi * rng.uniform(200, 2500) * tempo(fim))) if rng.random() < 0.5 else rng.standard_normal(fim)
                y[p:p + fim] += som * 0.45 * decai(fim, 0.02)
            return y
        return f
    for k in range(3):
        add(f"glitch{k + 1}", f"Glitch digital {k + 1}", "Transição", glitch(k))

    def tape_stop():
        n = int(0.7 * SR)
        t = tempo(n)
        fr = 400 * np.exp(-t * 4.5)
        return np.sin(2 * np.pi * np.cumsum(fr) / SR) * np.linspace(1, 0.1, n) * 0.7 + np.sin(4 * np.pi * np.cumsum(fr) / SR) * 0.25
    add("tape_stop", "Freada de fita", "Transição", tape_stop)

    def impacto(grave, dur, ruido):
        def f():
            n = int(dur * SR)
            t = tempo(n)
            y = np.sin(2 * np.pi * np.cumsum(grave * (1 + 2.2 * np.exp(-t * 18))) / SR) * decai(n, dur / 3.5)
            y += passa_baixa(rng.standard_normal(n), 0.12) * decai(n, 0.12) * ruido
            return y
        return f
    for i, (g, d, r) in enumerate([(45, 1.1, 0.6), (60, 0.5, 0.3), (38, 1.6, 0.8), (80, 0.35, 0.2), (52, 0.9, 1.0)], 1):
        add(f"impacto{i}", f"Impacto {['grave', 'seco', 'cinematográfico', 'curto', 'explosivo'][i - 1]}", "Impacto", impacto(g, d, r))

    def drop():
        n = int(1.4 * SR)
        t = tempo(n)
        return np.sin(2 * np.pi * np.cumsum(120 * np.exp(-t * 2.2) + 30) / SR) * decai(n, 0.7)
    add("drop_grave", "Bass drop", "Impacto", drop)

    def stab():
        n = int(0.5 * SR)
        return (acorde([57, 60, 64], 0.5, "stab", 1.4)[:n]) * 1.2
    add("stab", "Acorde de impacto", "Impacto", stab)

    def riser(dur, f0, f1, ruido):
        def f():
            n = int(dur * SR)
            t = tempo(n)
            fr = f0 * (f1 / f0) ** (t / dur)
            y = np.sin(2 * np.pi * np.cumsum(fr) / SR) * (1 - ruido) + filtro_faixa(rng.standard_normal(n), 800, 9000) * ruido
            return y * np.linspace(0.05, 1, n) ** 2.2 * (np.linspace(1, 0.2, n) ** 0.3)
        return f
    for i, (d, a, b, r) in enumerate([(1.2, 200, 2400, 0.5), (2.0, 150, 3500, 0.6), (0.8, 400, 3000, 0.2), (1.6, 100, 1800, 0.8)], 1):
        add(f"riser{i}", f"Subida {['rápida', 'longa', 'tonal', 'tensa'][i - 1]}", "Subida", riser(d, a, b, r))

    def ui_tom(freqs, dur=0.22, dec=0.08):
        def f():
            n = int(dur * SR)
            y = np.zeros(n)
            for k, fr in enumerate(freqs):
                mistura(y, harm(fr, n, [1, 0.3]) * decai(n, dec), k * 0.07)
            return y
        return f
    add("pop", "Pop", "Interface", lambda: np.sin(2 * np.pi * (500 + 900 * np.exp(-tempo(int(0.12 * SR)) * 60)) * tempo(int(0.12 * SR))) * decai(int(0.12 * SR), 0.03))
    add("clique", "Clique", "Interface", lambda: passa_alta(rng.standard_normal(int(0.05 * SR)), 0.8) * decai(int(0.05 * SR), 0.008))
    add("tick", "Tique", "Interface", ui_tom([1800], 0.08, 0.015))
    add("ding", "Ding", "Interface", ui_tom([1318], 0.9, 0.22))
    add("notificacao", "Notificação", "Interface", ui_tom([880, 1175], 0.7, 0.15))
    add("sucesso", "Sucesso", "Interface", ui_tom([523, 659, 784], 0.8, 0.18))
    add("brilho", "Brilho (sparkle)", "Interface", ui_tom([2093, 2637, 3136, 4186], 0.9, 0.1))
    add("bolha", "Bolha", "Interface", lambda: np.sin(2 * np.pi * (300 + 1200 * tempo(int(0.15 * SR)) / 0.15) * tempo(int(0.15 * SR))) * decai(int(0.15 * SR), 0.05))
    add("batida_tela", "Toque na tela", "Interface", lambda: np.sin(2 * np.pi * 150 * tempo(int(0.15 * SR))) * decai(int(0.15 * SR), 0.03))

    def caixa_reg():
        y = np.zeros(int(1.3 * SR))
        mistura(y, passa_alta(rng.standard_normal(int(0.06 * SR)), 0.85) * decai(int(0.06 * SR), 0.015), 0, 0.6)
        for k, fr in enumerate([2093, 3136]):
            n = int(0.9 * SR)
            mistura(y, harm(fr, n, [1, 0.4, 0.2]) * decai(n, 0.3), 0.14 + k * 0.05, 0.5)
        return y
    add("caixa", "Caixa registradora", "Preço", caixa_reg)

    def moedas():
        y = np.zeros(int(1.0 * SR))
        for k in range(6):
            n = int(0.3 * SR)
            mistura(y, harm(rng.uniform(3000, 5200), n, [1, 0.5]) * decai(n, 0.06), k * 0.06 + rng.uniform(0, 0.03), 0.4)
        return y
    add("moedas", "Moedas caindo", "Preço", moedas)
    add("preco_ding", "Preço (ding duplo)", "Preço", ui_tom([1568, 2093], 1.0, 0.25))
    add("oferta", "Oferta! (arpejo)", "Preço", ui_tom([523, 659, 784, 1047], 1.0, 0.2))

    def motor():
        n = int(1.8 * SR)
        t = tempo(n)
        fr = 55 + 110 * (1 - np.exp(-t * 1.6))
        fase = 2 * np.pi * np.cumsum(fr) / SR
        y = np.sin(fase) + 0.6 * np.sin(2 * fase) + 0.45 * np.sin(3 * fase) + 0.3 * np.sign(np.sin(4 * fase))
        return y * np.minimum(t * 4, 1) * np.linspace(1, 0.4, n) * 0.5
    add("motor_acelera", "Motor acelerando", "Carro", motor)

    def motor_curto():
        n = int(0.9 * SR)
        t = tempo(n)
        fase = 2 * np.pi * np.cumsum(70 + 180 * (t / 0.9) ** 1.5) / SR
        return (np.sin(fase) + 0.5 * np.sin(2 * fase) + 0.35 * np.sign(np.sin(3 * fase))) * np.sin(np.pi * np.linspace(0, 1, n)) ** 0.7 * 0.5
    add("motor_rev", "Rev de motor", "Carro", motor_curto)

    def buzina():
        n = int(0.5 * SR)
        return (harm(420, n, ELETRICO) + harm(520, n, ELETRICO)) * adsr(n, 0.01, 0.05, 0.9, 0.08) * 0.5
    add("buzina", "Buzina", "Carro", buzina)

    def porta():
        n = int(0.45 * SR)
        y = passa_baixa(rng.standard_normal(n), 0.1) * decai(n, 0.05) * 1.2
        mistura(y, np.sin(2 * np.pi * 90 * tempo(int(0.3 * SR))) * decai(int(0.3 * SR), 0.07), 0.0, 1.0)
        mistura(y, passa_alta(rng.standard_normal(int(0.03 * SR)), 0.8) * decai(int(0.03 * SR), 0.006), 0.06, 0.5)
        return y
    add("porta", "Porta fechando", "Carro", porta)

    def pneu():
        n = int(0.8 * SR)
        t = tempo(n)
        return filtro_faixa(rng.standard_normal(n), 1500, 4500) * (0.5 + 0.5 * np.sin(2 * np.pi * 14 * t)) * np.sin(np.pi * np.linspace(0, 1, n)) * 0.7
    add("pneu", "Pneu cantando", "Carro", pneu)

    def chave():
        y = np.zeros(int(0.6 * SR))
        for k in range(3):
            mistura(y, passa_alta(rng.standard_normal(int(0.02 * SR)), 0.7) * decai(int(0.02 * SR), 0.004), k * 0.08, 0.7)
        mistura(y, sino(1500) * 0.5, 0.3)
        return y
    add("chave", "Chave / destravar", "Carro", chave)

    def aplausos():
        n = int(1.8 * SR)
        r = filtro_faixa(rng.standard_normal(n), 1500, 7000)
        mod = np.abs(passa_baixa(rng.standard_normal(n), 0.002)) * 25
        return r * np.minimum(mod, 1) * np.sin(np.pi * np.linspace(0, 1, n)) ** 0.5
    add("aplausos", "Aplausos", "Festa", aplausos)
    add("confete", "Confete / estouro", "Festa", lambda: passa_alta(rng.standard_normal(int(0.4 * SR)), 0.9) * decai(int(0.4 * SR), 0.1) + np.sin(2 * np.pi * 200 * tempo(int(0.4 * SR))) * decai(int(0.4 * SR), 0.03))
    return E


def gravar_wav(caminho, x, estereo=False):
    x = np.clip(x, -1, 1)
    dados = (x * 32767).astype("<i2")
    if estereo:
        dados = np.repeat(dados[:, None], 2, axis=1)
    import wave
    with wave.open(str(caminho), "wb") as w:
        w.setnchannels(2 if estereo else 1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(dados.tobytes())


def codificar(origem, destino, filtros="", mp3=True):
    args = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(origem)]
    if filtros:
        args += ["-af", filtros]
    args += (["-c:a", "libmp3lame", "-q:a", "3"] if mp3 else []) + [str(destino)]
    r = subprocess.run(args, capture_output=True, timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace")[-300:])


# ---------------------------------------------------------------- biblioteca em disco
class Biblioteca:
    def __init__(self, pasta):
        self.pasta = Path(pasta)
        (self.pasta / "musicas").mkdir(parents=True, exist_ok=True)
        (self.pasta / "efeitos").mkdir(parents=True, exist_ok=True)
        self.indice = self.pasta / "index.json"

    def itens(self):
        try:
            return json.loads(self.indice.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def salvar(self, itens):
        self.indice.write_text(json.dumps(itens, ensure_ascii=False, indent=1), encoding="utf-8")

    def gerar_pacote(self, forcar=False):
        """Cria as músicas e os efeitos do pacote próprio (uma vez; ~1 minuto)."""
        itens = self.itens()
        ja = {i["id"] for i in itens}
        novos = []
        for k, (chave, est) in enumerate(ESTILOS.items()):
            if f"m_{chave}" in ja and not forcar:
                continue
            x = gerar_musica(chave, 44.0, semente=11 + k * 7)
            tmp = self.pasta / "musicas" / f"{chave}.wav"
            gravar_wav(tmp, x, estereo=True)
            mp3 = self.pasta / "musicas" / f"{chave}.mp3"
            codificar(tmp, mp3, "aecho=0.7:0.5:70:0.12,loudnorm=I=-16:TP=-1.5:LRA=9")
            tmp.unlink(missing_ok=True)
            novos.append({"id": f"m_{chave}", "tipo": "musica", "nome": est["nome"], "categoria": est["humor"], "bpm": est["bpm"], "dur": 44.0,
                          "arquivo": f"musicas/{chave}.mp3", "origem": "pacote"})
        rng = np.random.default_rng(5)
        for ident, nome, cat, fn in efeitos_definicao(rng):
            if f"e_{ident}" in ja and not forcar:
                continue
            x = normaliza(np.asarray(fn(), dtype=float), 0.85)
            tmp = self.pasta / "efeitos" / f"{ident}.wav"
            gravar_wav(tmp, x)
            novos.append({"id": f"e_{ident}", "tipo": "efeito", "nome": nome, "categoria": cat, "dur": round(len(x) / SR, 2), "arquivo": f"efeitos/{ident}.wav", "origem": "pacote"})
        if novos:
            self.salvar([i for i in itens if i["id"] not in {n["id"] for n in novos}] + novos)
        return len(novos)

    def adicionar(self, tipo, dados, nome_original, nome="", categoria=""):
        """Guarda uma faixa/efeito enviado pelo usuário (MP3, WAV, M4A…), convertido para MP3/WAV."""
        ident = uid("u_")
        sub = "musicas" if tipo == "musica" else "efeitos"
        bruto = self.pasta / sub / f"{ident}_orig{Path(nome_original).suffix.lower() or '.mp3'}"
        bruto.write_bytes(dados)
        ext = ".mp3" if tipo == "musica" else ".wav"
        destino = self.pasta / sub / f"{ident}{ext}"
        codificar(bruto, destino, "loudnorm=I=-16:TP=-1.5:LRA=11" if tipo == "musica" else "", mp3=(tipo == "musica"))
        bruto.unlink(missing_ok=True)
        dur = duracao(destino)
        item = {"id": ident, "tipo": tipo, "nome": nome or Path(nome_original).stem[:60], "categoria": categoria or ("minhas" if tipo == "musica" else "Meus efeitos"),
                "dur": round(dur, 2), "arquivo": f"{sub}/{destino.name}", "origem": "enviada"}
        if tipo == "musica":
            item["bpm"] = None
        self.salvar(self.itens() + [item])
        return item

    def adicionar_remota(self, c, humor):
        """Baixa uma trilha aberta (Jamendo), normaliza o volume e guarda com autor e licença (crédito)."""
        import requests
        ident = "j_" + uuid.uuid4().hex[:10]
        bruto = self.pasta / "musicas" / f"{ident}_orig.mp3"
        r = requests.get(c["url"], timeout=60, headers={"User-Agent": "TopCarStudio/1.0"})
        r.raise_for_status()
        bruto.write_bytes(r.content)
        destino = self.pasta / "musicas" / f"{ident}.mp3"
        try:
            codificar(bruto, destino, "atrim=0:90,afade=t=out:st=84:d=6,loudnorm=I=-16:TP=-1.5:LRA=11", mp3=True)
        finally:
            bruto.unlink(missing_ok=True)
        item = {"id": ident, "tipo": "musica", "nome": c["nome"], "categoria": humor, "bpm": c.get("bpm"), "dur": round(duracao(destino), 2), "arquivo": f"musicas/{destino.name}",
                "origem": c.get("origem", "jamendo"), "jid": c["jid"], "artista": c["artista"], "licenca": c["licenca"], "pagina": c["pagina"], "baixado": time.time(),
                "credito": (f"Música: \"{c['nome']}\" de Kevin MacLeod (incompetech.com), licença Creative Commons CC BY 4.0" if c.get("origem") == "incompetech"
                            else f"Música: {c['nome']} — {c['artista']} ({c['licenca']}, Jamendo)")}
        self.salvar(self.itens() + [item])
        return item

    def remover(self, ident):
        itens = self.itens()
        alvo = next((i for i in itens if i["id"] == ident and i.get("origem") in ("enviada", "jamendo", "incompetech")), None)
        if not alvo:
            return False
        (self.pasta / alvo["arquivo"]).unlink(missing_ok=True)
        self.salvar([i for i in itens if i["id"] != ident])
        return True

    def caminho(self, ident):
        i = next((x for x in self.itens() if x["id"] == ident), None)
        return (self.pasta / i["arquivo"]) if i else None


def duracao(caminho):
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(caminho)], capture_output=True)
    import re
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr.decode("utf-8", "replace"))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0


# ---------------------------------------------------------------- escolha com revezamento
HUMOR_POR_TIPO = {"oferta": ["energia", "alegre", "confianca"], "curiosidade": ["alegre", "confianca", "calmo"], "vitrine": ["premium", "confianca", "nostalgia"],
                  "detalhes": ["confianca", "calmo", "premium"], "movimento": ["agressivo", "energia", "premium"], "dinamica": ["alegre", "energia"], "motivos": ["confianca", "energia", "alegre"], "ficha": ["calmo", "confianca", "premium"],
                  "reels": ["energia", "premium", "agressivo", "alegre"]}


def escolher_musica(itens, tipo, recentes=(), semente=None):
    """Música do tipo de conteúdo, evitando as usadas há pouco (recentes = ids, mais novos por último)."""
    musicas = [i for i in itens if i["tipo"] == "musica"]
    if not musicas:
        return None
    humores = HUMOR_POR_TIPO.get(tipo, ["energia"])
    pref = [m for m in musicas if m["categoria"] in humores or m.get("origem") == "enviada"] or musicas
    rnd = random.Random(semente if semente is not None else time.time())
    reais = [m for m in pref if m.get("origem") in ("incompetech", "jamendo", "enviada")]  # música de verdade soa mais profissional que a sintetizada do pacote
    if reais and rnd.random() < 0.8:
        pref = reais
    livres = [m for m in pref if m["id"] not in list(recentes)[-4:]] or pref
    return rnd.choice(livres)


def escolher_efeitos(itens, n, categorias=("Transição", "Impacto", "Subida"), recentes=(), semente=None):
    """n efeitos diferentes entre si e diferentes dos usados há pouco."""
    cands = [i for i in itens if i["tipo"] == "efeito" and i["categoria"] in categorias] or [i for i in itens if i["tipo"] == "efeito"]
    rnd = random.Random(semente if semente is not None else time.time())
    rnd.shuffle(cands)
    cands.sort(key=lambda e: (e["id"] in list(recentes)[-12:]))
    escolhidos, cats = [], []
    for e in cands:
        if len(escolhidos) >= n:
            break
        if e["id"] in [x["id"] for x in escolhidos]:
            continue
        if cats.count(e["categoria"]) >= max(2, n // 2) and len(cands) > n:
            continue
        escolhidos.append(e)
        cats.append(e["categoria"])
    return escolhidos
