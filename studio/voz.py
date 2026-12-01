"""Motor de voz do Studio: narração em português do Brasil, estável e sem cota.

Motor principal: Edge TTS (vozes neurais pt-BR nativas, grátis, sem chave). Devolve também o TEMPO DE CADA PALAVRA, usado na legenda
animada (karaoke) do vídeo. Reserva: Gemini TTS (ia.narrar), mais expressivo, mas com cota gratuita pequena.
O jeito de falar (vinheta, animado, consultor, premium) vem da voz + velocidade + tom de cada estilo e do papel da fala (abertura, preço, chamada final).
"""
import asyncio
import os
import re
import subprocess

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
MOTOR = (os.environ.get("VOZ_MOTOR") or "edge").lower()  # "edge" (padrão) | "gemini"

# estilo → voz Edge, velocidade base (%), tom (Hz) e volume (%). A velocidade final soma o ajuste do ritmo do vídeo e do papel da fala.
ESTILOS = {
    "vinheta":  {"voz": "pt-BR-AntonioNeural",            "rate": 18, "pitch": -2, "volume": 12},  # locutor de vinheta de vendas: grave, rápido, forte
    "animado":  {"voz": "pt-BR-FranciscaNeural",          "rate": 20, "pitch": 3,  "volume": 10},
    "premium":  {"voz": "pt-BR-AntonioNeural",            "rate": -2, "pitch": -9, "volume": 0},
    "amigavel": {"voz": "pt-BR-FranciscaNeural",          "rate": 8,  "pitch": 1,  "volume": 4},  # nunca a voz "Multilingual": ela lê as palavras em inglês com sotaque inglês
}
# ajuste (pontos percentuais de velocidade, Hz de tom) por papel da fala: abertura viva, preço firme e mais lento, chamada final calma
PAPEL = {"gancho": (4, 2), "corpo": (0, 0), "preco": (-9, -3), "cta": (-3, -2)}


class ErroVoz(Exception):
    pass


# Palavras estrangeiras e siglas que as vozes pt-BR leriam com sotaque inglês: escrevemos como se fala em português (a legenda mantém a grafia original).
PRONUNCIA = {
    "android": "Andróide", "auto": "Áuto", "whatsapp": "Uótsapi", "zap": "Zápi", "carplay": "Car plêi", "bluetooth": "Blutuz", "usb": "U ésse bê", "led": "Léd",
    "abs": "A bê ésse", "gps": "Gê pê ésse", "suv": "Ésse u vê", "sedan": "Sedã", "hatch": "Réti", "tracker": "Tráquer", "topcar": "Tópcar", "top": "Tóp",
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
    """Junta de volta as palavras faladas que vieram de uma só palavra e devolve a grafia original; se as contas não fecham, deixa como veio."""
    orig = original.split()
    if len(orig) != len(grupos) or sum(grupos) != len(palavras):
        return palavras
    saida, k = [], 0
    for w, g in zip(orig, grupos):
        if g == 0:
            continue
        grupo = palavras[k:k + g]
        k += g
        saida.append([re.sub(r"^\W+|\W+$", "", w) or w, grupo[0][1], grupo[-1][2]])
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
            wav = locucao.tratar(_mp3_para_wav(mp3), aparar=False)  # sem aparar: os tempos das palavras continuam exatos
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
