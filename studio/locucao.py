"""Locução: voz humanizada, dinâmica, no tom de vinheta/narração de vídeo de venda.

O texto vai para a voz da IA com uma direção de interpretação por PAPEL da fala (abertura forte, corpo informativo, preço com ênfase, chamada final firme)
e o áudio passa por um tratamento de rádio (corte de graves, presença, compressão, leve eco e volume padronizado).
"""
import re
import subprocess

import imageio_ffmpeg

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

VOZES = {
    "vinheta": {"nome": "Vinheta de venda (locutor)", "voz": "Fenrir",
                "estilo": "Locutor de vinheta de loja de carros: voz grave, calorosa e confiante, energia alta, ritmo marcante e cadenciado, "
                          "ênfase forte nas palavras-chave, pausas curtas e dramáticas, final firme e impactante. Português do Brasil, sotaque nordestino leve e simpático."},
    "animado": {"nome": "Animado (vendedor jovem)", "voz": "Puck",
                "estilo": "Vendedor de carros jovem e animado, sorrindo ao falar, ritmo rápido mas claro, entonação variada e empolgada. Português do Brasil."},
    "premium": {"nome": "Premium (elegante)", "voz": "Charon",
                "estilo": "Voz grave e elegante, calma e segura, como comercial de carro premium: pausas longas, ênfase suave e sofisticada. Português do Brasil."},
    "amigavel": {"nome": "Amigável (conversa)", "voz": "Kore",
                 "estilo": "Voz natural e simpática, como um vendedor de confiança conversando com um amigo: calorosa, próxima, com variações naturais de ritmo. Português do Brasil."},
}

PAPEIS = {
    "gancho": "Esta é a ABERTURA: comece com energia máxima, prenda a atenção nas primeiras palavras, tom de curiosidade e entusiasmo.",
    "corpo": "Esta é uma fala de apresentação: informativa, animada e clara, com ênfase nas características do carro.",
    "preco": "Esta fala traz o PREÇO: faça uma pequena pausa antes do valor, fale o número com orgulho e peso, desacelere nele.",
    "cta": "Esta é a CHAMADA FINAL: firme, direta e convidativa, desacelere nas últimas palavras e termine para baixo, com confiança.",
}


def papel_da_fala(texto, i, total):
    t = (texto or "").lower()
    if re.search(r"r\$|reais|\bpor \d|sai por", t):
        return "preco"
    if i == total - 1 and (re.search(r"whats|chama|fala com|vem|garanta|agende", t) or total > 1):
        return "cta"
    if i == 0:
        return "gancho"
    return "corpo"


def direcao(estilo_chave, papel, extra=""):
    v = VOZES.get(estilo_chave) or VOZES["vinheta"]
    return v["voz"], " ".join(x for x in (v["estilo"], PAPEIS.get(papel, ""), extra) if x)


def tratar(wav_bytes, aparar=True, tempo=1.0):
    """Tratamento de rádio: remove silêncio das pontas, corta graves, dá presença, comprime e padroniza o volume."""
    cadeia = []
    if abs(tempo - 1.0) > 0.01:  # ritmo da fala: acelera/desacelera sem mudar o tom
        cadeia.append(f"atempo={min(max(tempo, 0.8), 1.5):.3f}")
    if aparar:
        cadeia.append("silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.04")
        cadeia.append("areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.12,areverse")
    cadeia += ["highpass=f=75", "equalizer=f=130:t=q:w=1:g=2.5", "equalizer=f=3000:t=q:w=1.1:g=2.5", "equalizer=f=9000:t=h:w=0.7:g=-2",
               "acompressor=threshold=0.09:ratio=3.5:attack=6:release=90:makeup=2.5", "aecho=0.85:0.3:38:0.1", "loudnorm=I=-15:TP=-1.5:LRA=7"]
    import os
    import tempfile
    fd, saida = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:  # o ffmpeg grava o WAV num arquivo (pelo pipe o cabeçalho sai sem o tamanho e a duração fica errada)
        r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-af", ",".join(cadeia), "-ar", "44100", "-ac", "1", saida],
                           input=wav_bytes, capture_output=True, timeout=120)
        with open(saida, "rb") as f:
            dados = f.read()
        return dados if (r.returncode == 0 and len(dados) > 1000) else wav_bytes  # sem tratamento é melhor que sem áudio
    finally:
        try:
            os.unlink(saida)
        except OSError:
            pass
