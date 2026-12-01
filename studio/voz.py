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
    "vinheta":  {"voz": "pt-BR-AntonioNeural",            "rate": 12, "pitch": -3, "volume": 8},
    "animado":  {"voz": "pt-BR-FranciscaNeural",          "rate": 16, "pitch": 3,  "volume": 6},
    "premium":  {"voz": "pt-BR-AntonioNeural",            "rate": -2, "pitch": -9, "volume": 0},
    "amigavel": {"voz": "pt-BR-ThalitaMultilingualNeural", "rate": 6,  "pitch": 1,  "volume": 4},
}
# ajuste (pontos percentuais de velocidade, Hz de tom) por papel da fala: abertura viva, preço firme e mais lento, chamada final calma
PAPEL = {"gancho": (4, 2), "corpo": (0, 0), "preco": (-9, -3), "cta": (-3, -2)}


class ErroVoz(Exception):
    pass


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
    erro_edge = ""
    if MOTOR == "edge":
        cfg = ESTILOS.get(estilo) or ESTILOS["vinheta"]
        dr, dp = PAPEL.get(papel, (0, 0))
        try:
            mp3, palavras = asyncio.run(_edge(texto, cfg, cfg["rate"] + ajuste_ritmo + dr, cfg["pitch"] + dp))
            wav = locucao.tratar(_mp3_para_wav(mp3), aparar=False)  # sem aparar: os tempos das palavras continuam exatos
            return {"wav": wav, "palavras": palavras, "motor": "edge"}
        except Exception as e:  # noqa: BLE001  (sem internet, serviço fora do ar...)
            erro_edge = f"{type(e).__name__}: {str(e)[:100]}"
            print(f"[voz] edge falhou ({erro_edge}); tentando o Gemini")
    import ia
    try:
        wav = locucao.tratar(ia.narrar(texto, voz_gemini, "", None), aparar=True)
    except Exception as e:  # noqa: BLE001
        raise ErroVoz(f"Nenhuma voz respondeu (edge: {erro_edge or 'desligada'}; gemini: {str(e)[:100]}).") from e
    import midia
    return {"wav": wav, "palavras": estimar_palavras(texto, midia.duracao_wav(wav)), "motor": "gemini"}
