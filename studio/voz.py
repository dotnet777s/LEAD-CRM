"""Motor de voz do Studio: narração em português do Brasil, estável e sem cota.

Motor principal: Edge TTS (vozes neurais pt-BR nativas, grátis, sem chave). Devolve também o TEMPO DE CADA PALAVRA, usado na legenda
animada (karaoke) do vídeo. Reserva: Gemini TTS (ia.narrar), mais expressivo, mas com cota gratuita pequena.
O jeito de falar (vinheta, animado, consultor, premium) vem da voz + velocidade + tom de cada estilo e do papel da fala (abertura, preço, chamada final).
"""
import asyncio
import difflib
import os
import re
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
MOTOR = (os.environ.get("VOZ_MOTOR") or "edge").lower()  # "edge" (padrão) | "gemini"

# estilo → voz Edge, velocidade base (%), tom (Hz) e volume (%). A velocidade final soma o ajuste do ritmo do vídeo e do papel da fala.
ESTILOS = {
    "vinheta":  {"voz": "pt-BR-AntonioNeural",            "rate": 38, "pitch": 3,  "volume": 14},  # locutor de vinheta de vendas: rápido, alto astral, empolgado
    "animado":  {"voz": "pt-BR-FranciscaNeural",          "rate": 40, "pitch": 5,  "volume": 12},
    "premium":  {"voz": "pt-BR-AntonioNeural",            "rate": -2, "pitch": -9, "volume": 0},
    "amigavel": {"voz": "pt-BR-FranciscaNeural",          "rate": 22, "pitch": 3,  "volume": 8},  # nunca a voz "Multilingual": ela lê as palavras em inglês com sotaque inglês
}
# ajuste (pontos percentuais de velocidade, Hz de tom) por papel da fala: abertura vibrante, preço firme (só um pouco mais devagar), chamada final animada
PAPEL = {"gancho": (6, 4), "corpo": (0, 1), "preco": (-4, 0), "cta": (2, 2)}


class ErroVoz(Exception):
    pass


# Palavras estrangeiras e siglas que as vozes pt-BR leriam com sotaque inglês: escrevemos como se fala em português (a legenda mantém a grafia original).
PRONUNCIA = {
    "zap": "Zápi", "bluetooth": "Blutuz", "usb": "U ésse bê", "led": "Léd",
    "abs": "A bê ésse", "gps": "Gê pê ésse", "suv": "Ésse u vê", "sedan": "Sedã", "hatch": "Réti", "tracker": "Tráquer", "topcar": "Tópi Cár", "top": "Tóp",
    "chevrolet": "Chevrolé", "hyundai": "Riundai", "volkswagen": "Fólksvagen", "jeep": "Djipe", "ford": "Fórdi", "renault": "Renô", "peugeot": "Pejô", "citroën": "Sitroén",
    "kia": "Quia", "nissan": "Nissã", "kicks": "Quicks", "compass": "Cômpas", "onix": "Ônix", "t-cross": "Tê crós", "cross": "Crós", "highline": "Hailáin",
    "comfortline": "Cômfortlain", "premier": "Premiê", "premium": "Prêmium", "style": "Estáil", "full": "Fúl", "turbo": "Túrbo", "flex": "Flécs", "multimídia": "Multimídia",
    "start": "Istárti", "stop": "Istópi", "sport": "Isporti", "play": "Plêi", "air": "Ér", "bag": "Bégui", "airbag": "Érbégui", "smart": "Ismárti", "digital": "Digital",
    "wifi": "Uai fai", "wi-fi": "Uai fai", "mp3": "Ême pê três", "cvt": "Cê vê tê", "tsi": "Tê ésse i", "gt": "Gê tê", "lt": "Él tê", "ltz": "Él tê zê", "rs": "Érre ésse",
}


def pronuncia(texto):
    """(texto falado, grupos): `grupos[i]` = quantas palavras faladas saíram da palavra i do texto original (para a legenda voltar à grafia certa)."""
    falado, grupos = [], []
    for w in texto.split():
        if not re.search(r"\w", w):  # '/', '-', '&' soltos não são falados
            grupos.append(0)
            continue
        m = re.match(r"^(\W*)(.*?)(\W*)$", w, re.U)
        pre, miolo, pos = m.group(1), m.group(2), m.group(3)
        troca = PRONUNCIA.get(miolo.lower())
        novo = (pre + troca + pos) if troca else w
        falado.append(novo)
        grupos.append(len(troca.split()) if troca else 1)
    return " ".join(falado), grupos


def alinhar_legenda(original, palavras, grupos):
    """Legenda SEMPRE com a grafia original: junta as palavras faladas que vieram de uma só ("Tê crós" → "T-Cross"). Quando a voz separa
    as palavras de outro jeito, o tempo de cada uma é achado comparando letra por letra."""
    orig = original.split()
    if len(orig) != len(grupos) or not palavras:
        return palavras
    uteis = [(w, g) for w, g in zip(orig, grupos) if g]
    limpa = lambda w: re.sub(r"^\W+|\W+$", "", w) or w
    if sum(grupos) == len(palavras):
        saida, k = [], 0
        for w, g in uteis:
            saida.append([limpa(w), palavras[k][1], palavras[k + g - 1][2]])
            k += g
        return saida
    letras = lambda s: re.sub(r"\W", "", s.lower())
    faladas = pronuncia(original)[0].split()
    texto_a, dono, k = "", [], 0   # o que foi pedido para falar, com a palavra original dona de cada letra
    for n, (_w, g) in enumerate(uteis):
        pedaco = "".join(letras(x) for x in faladas[k:k + g])
        k += g
        texto_a += pedaco
        dono += [n] * len(pedaco)
    texto_b, token = "", []        # o que a voz devolveu, com o tempo de cada letra
    for m, (w, _ini, _fim) in enumerate(palavras):
        texto_b += letras(w)
        token += [m] * len(letras(w))
    achados = [[] for _ in uteis]
    for a, b, tam in difflib.SequenceMatcher(None, texto_a, texto_b, autojunk=False).get_matching_blocks():
        for d in range(tam):
            achados[dono[a + d]].append(token[b + d])
    saida, fim_anterior = [], palavras[0][1]
    for n, (w, _g) in enumerate(uteis):
        if achados[n]:
            ini, fim = palavras[min(achados[n])][1], palavras[max(achados[n])][2]
        else:   # não achada: ocupa o vão até a próxima que foi
            prox = next((palavras[min(x)][1] for x in achados[n + 1:] if x), palavras[-1][2])
            ini, fim = fim_anterior, max(prox, fim_anterior)
        ini = max(ini, fim_anterior)
        fim_anterior = max(fim, ini)
        saida.append([limpa(w), ini, fim_anterior])
    return saida


def _numero(valor, unidade):
    return f"{'+' if valor >= 0 else '-'}{abs(int(round(valor)))}{unidade}"


async def _edge(texto, cfg, rate, pitch):
    import edge_tts
    com = edge_tts.Communicate(texto, voice=cfg["voz"], rate=_numero(rate, "%"), pitch=_numero(pitch, "Hz"), volume=_numero(cfg["volume"], "%"), boundary="WordBoundary")
    audio, palavras = b"", []
    async for ch in com.stream():
        if ch["type"] == "audio":
            audio += ch["data"]
        elif ch["type"] == "WordBoundary":
            ini = ch["offset"] / 1e7
            palavras.append([ch["text"], round(ini, 3), round(ini + ch["duration"] / 1e7, 3)])
    if not audio:
        raise ErroVoz("A voz não devolveu áudio.")
    return audio, palavras


def _mp3_para_wav(mp3):
    r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ar", "44100", "-ac", "1", "-f", "wav", "pipe:1"], input=mp3, capture_output=True, timeout=60)
    if r.returncode or len(r.stdout) < 1000:
        raise ErroVoz("Não consegui converter o áudio da voz.")
    return r.stdout


def _recortar(wav, palavras, antes=0.08, depois=0.24):
    """Tira o silêncio do começo e do fim da fala (o Edge deixa ~0,4 s de cada lado: era isso que dava a sensação de fala lenta, com buraco entre as cenas)
    e devolve (wav, palavras) com os tempos das palavras já deslocados."""
    if not palavras:
        return wav, palavras
    ini = max(palavras[0][1] - antes, 0.0)
    fim = palavras[-1][2] + depois
    dur = fim - ini
    r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-af", f"atrim=start={ini:.3f}:end={fim:.3f},asetpts=PTS-STARTPTS,afade=t=out:st={max(dur - 0.07, 0):.3f}:d=0.07",
                        "-ar", "44100", "-ac", "1", "-f", "wav", "pipe:1"], input=wav, capture_output=True, timeout=60)
    if r.returncode or len(r.stdout) < 1000:
        return wav, palavras
    return r.stdout, [[w[0], round(max(w[1] - ini, 0), 3), round(max(w[2] - ini, 0), 3)] for w in palavras]


def estimar_palavras(texto, dur):
    """Sem tempos reais (voz de reserva): distribui as palavras pela duração, proporcional ao tamanho de cada uma."""
    ps = str(texto).replace("*", "").split()
    if not ps:
        return []
    pesos = [max(len(p), 2) for p in ps]
    total, t, saida = float(sum(pesos)), 0.0, []
    util = max(dur - 0.15, 0.3)
    for p, w in zip(ps, pesos):
        d = util * w / total
        saida.append([p, round(t + 0.05, 3), round(t + 0.05 + d, 3)])
        t += d
    return saida


# Voz de vinheta com interpretação (Gemini, voz Puck): escolhida pela loja ouvindo. Testado: com este pedido curto o modelo 2.5 NÃO lê o comando
# em voz alta (o 3.8 lê). O roteiro inteiro vai numa chamada só (a cota grátis é pequena) e é cortado nas pausas, uma fala por cena.
MODELO_VINHETA = "gemini-2.5-flash-preview-tts"
RITMO_VINHETA = 1.1  # acelera sem mudar o tom: a Puck fala mais devagar que o Story pede
PEDIDO_VINHETA = ("Perform this as an over-the-top, super energetic Brazilian TV car sale commercial announcer: loud, excited, smiling, punchy, "
                  "stressing the key words, fast paced, with a clear one second pause between paragraphs: ")
# tratamento de vinheta de rádio: tom um pouco mais alto, graves e presença, compressão forte, brilho e um eco curto de locução
EFEITO_VINHETA = ("highpass=f=90,asetrate=44100*1.035,aresample=44100,atempo={tempo:.3f},equalizer=f=170:t=q:w=1:g=3.5,equalizer=f=2800:t=q:w=1:g=4.5,"
                  "treble=g=2.5:f=8000,acompressor=threshold=0.07:ratio=6:attack=3:release=60:makeup=3.2,aecho=0.9:0.55:32|61:0.16|0.09,volume=1.5,alimiter=limit=0.92")


def _filtrar(wav, filtro):
    """Aplica um filtro de áudio gravando em ARQUIVO: assim o WAV sai com o tamanho certo no cabeçalho."""
    with tempfile.TemporaryDirectory() as d:
        entrada, saida = os.path.join(d, "e.wav"), os.path.join(d, "s.wav")
        with open(entrada, "wb") as f:
            f.write(wav)
        r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", entrada, "-af", filtro, "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", saida],
                           capture_output=True, timeout=60)
        if r.returncode or not os.path.exists(saida) or os.path.getsize(saida) < 1000:
            return wav
        with open(saida, "rb") as f:
            return f.read()


def _aparar(wav):
    """Tira o silêncio das pontas de um pedaço da narração."""
    return _filtrar(wav, "silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.04,areverse,silenceremove=start_periods=1:start_threshold=-42dB:start_silence=0.1,areverse")


def efeito_vinheta(wav, ritmo=1.1):
    return _filtrar(wav, EFEITO_VINHETA.format(tempo=ritmo / 1.035))


def _silencios(wav, ruido=-36, minimo=0.18):
    """[(inicio, fim)] das pausas do áudio."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", "pipe:0", "-af", f"silencedetect=noise={ruido}dB:d={minimo}", "-f", "null", "-"], input=wav, capture_output=True, timeout=60)
    log = r.stderr.decode("utf-8", "replace")
    ini = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", log)]
    fim = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    return list(zip(ini, fim))


def cortar_roteiro(textos, silencios, dur):
    """Escolhe uma pausa para cada divisão entre falas, perto de onde ela deveria cair pelo tamanho do texto. [(ini, fim)] ou None."""
    pesos = [len(t) for t in textos]
    total = float(sum(pesos)) or 1.0
    meio = [(a, b) for a, b in silencios if a > 0.25 and b < dur - 0.25]
    cortes, acumulado, anterior = [], 0, 0.0
    for p in pesos[:-1]:
        acumulado += p
        alvo = dur * acumulado / total
        livres = [s for s in meio if s[0] > anterior + 0.3]
        if not livres:
            return None
        a, b = min(livres, key=lambda s: abs((s[0] + s[1]) / 2 - alvo) - 2.2 * (s[1] - s[0]))  # perto do esperado; pausa longa ganha
        if abs((a + b) / 2 - alvo) > max(dur * 0.12, 3.0):
            return None
        cortes.append((a, b))
        anterior = b
    ini = [0.0] + [b for _, b in cortes]
    fim = [a for a, _ in cortes] + [dur]
    partes = list(zip(ini, fim))
    for (a, b), p in zip(partes, pesos):
        esperado = dur * p / total
        if not 0.4 * esperado - 0.4 <= b - a <= 2.3 * esperado + 0.8:  # parte curta ou longa demais: o corte caiu no lugar errado
            return None
    return partes


def falar_roteiro(textos, voz_nome="Puck"):
    """Todas as falas do vídeo numa narração só → [{'wav','palavras','motor'}] na mesma ordem. Levanta ErroVoz se não der para usar."""
    import ia
    import midia
    limpos = [re.sub(r"\s+", " ", str(t).replace("*", "")).strip() for t in textos]
    try:
        wav = ia.narrar(PEDIDO_VINHETA + (chr(10) * 2).join(re.sub(r"[.]$", "!", t) for t in limpos), voz_nome, "", MODELO_VINHETA, so_este=True, limite=150)
    except Exception as e:  # noqa: BLE001  (sem cota ou sem internet)
        raise ErroVoz(f"voz de vinheta indisponível: {str(e)[:100]}") from e
    partes = None
    for ruido, minimo in ((-36, 0.18), (-32, 0.15), (-28, 0.14), (-24, 0.12), (-40, 0.1)):  # cada narração respira de um jeito
        partes = cortar_roteiro(limpos, _silencios(wav, ruido, minimo), midia.duracao_wav(wav))
        if partes:
            break
    if not partes:  # guarda o áudio para conferir o que deu errado
        (Path(__file__).parent / "dados" / "ultima_narracao.wav").write_bytes(wav)
    if not partes:
        raise ErroVoz("não consegui separar as falas pelas pausas")
    saida = []
    for texto, (a, b) in zip(limpos, partes):
        r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-af", f"atrim=start={max(a - 0.06, 0):.3f}:end={b + 0.12:.3f},asetpts=PTS-STARTPTS",
                            "-ar", "44100", "-ac", "1", "-f", "wav", "pipe:1"], input=wav, capture_output=True, timeout=60)
        if r.returncode or len(r.stdout) < 1000:
            raise ErroVoz("falha ao cortar a narração")
        pedaco = efeito_vinheta(_aparar(r.stdout), RITMO_VINHETA)
        saida.append({"wav": pedaco, "palavras": estimar_palavras(texto, midia.duracao_wav(pedaco)), "motor": "gemini"})
    return saida


def falar(texto, estilo="vinheta", papel="corpo", ajuste_ritmo=0, voz_gemini="Fenrir"):
    """Texto → {'wav': bytes (já com tratamento de rádio), 'palavras': [[texto, ini, fim], ...], 'motor': 'edge'|'gemini'}.
    `ajuste_ritmo`: pontos percentuais somados à velocidade (relâmpago acelera, premium segura)."""
    texto = re.sub(r"\s+", " ", str(texto).replace("*", "")).strip()
    if not texto:
        raise ErroVoz("Fala vazia.")
    import locucao
    original = texto
    texto, grupos = pronuncia(texto)
    if estilo in ("vinheta", "animado") and papel in ("gancho", "cta") and texto.endswith("."):
        texto = texto[:-1] + "!"  # tom de vinheta: fecha a frase com força
    erro_edge = ""
    if MOTOR == "edge":
        cfg = ESTILOS.get(estilo) or ESTILOS["vinheta"]
        dr, dp = PAPEL.get(papel, (0, 0))
        try:
            mp3, palavras = asyncio.run(_edge(texto, cfg, cfg["rate"] + ajuste_ritmo + dr, cfg["pitch"] + dp))
            wav, palavras = _recortar(_mp3_para_wav(mp3), palavras)  # corta o silêncio das pontas e desloca os tempos das palavras junto
            if estilo in ("vinheta", "animado"):
                wav = efeito_vinheta(wav, 1.0)
                palavras = [[w[0], round(w[1] / 1.0, 3), round(w[2] / 1.0, 3)] for w in palavras]
            else:
                wav = locucao.tratar(wav, aparar=False)  # sem aparar: os tempos das palavras continuam exatos
            return {"wav": wav, "palavras": alinhar_legenda(original, palavras, grupos), "motor": "edge"}
        except Exception as e:  # noqa: BLE001  (sem internet, serviço fora do ar...)
            erro_edge = f"{type(e).__name__}: {str(e)[:100]}"
            print(f"[voz] edge falhou ({erro_edge}); tentando o Gemini")
    import ia
    try:
        wav = locucao.tratar(ia.narrar(texto, voz_gemini, "", None), aparar=True)
    except Exception as e:  # noqa: BLE001
        raise ErroVoz(f"Nenhuma voz respondeu (edge: {erro_edge or 'desligada'}; gemini: {str(e)[:100]}).") from e
    import midia
    return {"wav": wav, "palavras": estimar_palavras(original, midia.duracao_wav(wav)), "motor": "gemini"}
