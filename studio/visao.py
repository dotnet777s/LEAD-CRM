"""Visão do Studio (OpenCV): escolhe os melhores trechos de cada take para a edição.

Os cortes dos Stories não caem mais "onde der": cada take é amostrado (~3 quadros por segundo, em baixa resolução) e cada instante recebe uma nota
de nitidez (variância do Laplaciano), exposição (nem escuro nem estourado) e movimento suave (nada de tranco). `melhores_inicios` devolve os
começos de janela com a melhor nota média, sem se sobrepor, para o vídeo usar só imagem boa. O resultado fica em cache por arquivo.
"""
import json
import math
from pathlib import Path

import numpy as np

try:
    import cv2
except Exception:  # noqa: BLE001  (sem OpenCV o Studio segue com o corte antigo)
    cv2 = None

CACHE = Path(__file__).parent / "dados" / "visao_cache.json"
PASSO = 0.33  # segundos entre amostras


def disponivel():
    return cv2 is not None


def _ler_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _gravar_cache(c):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(c), encoding="utf-8")
    except OSError:
        pass


def _nota(gray, anterior):
    nitidez = math.log1p(float(cv2.Laplacian(gray, cv2.CV_64F).var()))  # 0..~8
    brilho = float(gray.mean())
    exposicao = 1.0 - min(abs(brilho - 120) / 120, 1.0) ** 1.5           # 1 = bem exposto
    mov = 0.0
    if anterior is not None:
        mov = float(np.abs(gray.astype(np.int16) - anterior.astype(np.int16)).mean())
    suave = 1.0 - min(max(mov - 6, 0) / 20, 1.0)                          # troca brusca de imagem = tranco
    return nitidez / 8 * 0.55 + exposicao * 0.30 + suave * 0.15


def analisar(arquivo):
    """[(t, nota)] do take, com cache (chave: caminho + tamanho + data)."""
    if cv2 is None:
        return []
    p = Path(arquivo)
    try:
        st = p.stat()
    except OSError:
        return []
    chave = f"{p.name}|{st.st_size}|{int(st.st_mtime)}"
    cache = _ler_cache()
    if chave in cache:
        return cache[chave]
    v = cv2.VideoCapture(str(p))
    fps = v.get(cv2.CAP_PROP_FPS) or 30
    n = v.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    dur = n / fps if fps else 0
    saida, anterior, t = [], None, 0.0
    while t < max(dur, 0.1):
        v.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, quadro = v.read()
        if not ok:
            break
        h, w = quadro.shape[:2]
        esc = 320 / max(h, w)
        gray = cv2.cvtColor(cv2.resize(quadro, (max(int(w * esc), 1), max(int(h * esc), 1))), cv2.COLOR_BGR2GRAY)
        saida.append([round(t, 2), round(_nota(gray, anterior), 4)])
        anterior = gray
        t += PASSO
    v.release()
    cache[chave] = saida
    if len(cache) > 400:
        cache = dict(list(cache.items())[-300:])
    _gravar_cache(cache)
    return saida


def melhores_inicios(arquivo, dur, n=3):
    """Até `n` começos de janela (segundos) de `dur` s com as melhores notas médias, sem sobreposição; [] se não souber analisar."""
    amostras = analisar(arquivo)
    if len(amostras) < 3:
        return []
    ts = [a[0] for a in amostras]
    notas = [a[1] for a in amostras]
    total = ts[-1] + PASSO
    janela = max(int(round(dur / PASSO)), 1)
    cand = []
    for i in range(0, max(len(notas) - janela, 0) + 1):
        ini = ts[i]
        if ini + dur > total + 0.2 and i:
            continue
        cand.append((sum(notas[i:i + janela]) / len(notas[i:i + janela]), ini))
    cand.sort(reverse=True)
    saida = []
    for _, ini in cand:
        if all(abs(ini - o) >= dur * 0.9 for o in saida):
            saida.append(round(ini, 2))
        if len(saida) >= n:
            break
    return saida
