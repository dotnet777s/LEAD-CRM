"""Acesso ao Google Gemini (plano gratuito): texto/JSON, análise de vídeo e narração (TTS)."""
import base64
import json
import os
import time

from google import genai
from google.genai import errors, types

MODELOS = [
    m.strip()
    for m in os.environ.get(
        "GEMINI_MODELOS", "gemini-3.8-flash,gemini-3.6-flash,gemini-3.5-flash-lite"
    ).split(",")
    if m.strip()
]
# o "lite" vem primeiro: respondeu pt-BR de forma consistente e sem estourar a cota; os outros só entram se ele falhar de vez
MODELOS_TTS = ["gemini-3.8-flash-lite-tts", "gemini-2.5-flash-preview-tts", "gemini-3.8-flash-tts"]
IDIOMA_TTS = "pt-BR"
TENTATIVAS_POR_MODELO = 3

_client = None
_client_tts = None


class ErroIA(Exception):
    def __init__(self, msg, status=502):
        super().__init__(msg)
        self.status = status


_trava_cliente = __import__("threading").Lock()


def client():
    """Cliente único e compartilhado (com trava: dois workers criando ao mesmo tempo fechavam um ao outro)."""
    global _client
    with _trava_cliente:
        if _client is None:
            # tempo máximo por chamada: sem isso, uma chamada presa travava o app para sempre
            _client = genai.Client(api_key=os.environ.get("GEMINI_API_KEY") or None,
                                   http_options=types.HttpOptions(timeout=150_000))
    return _client


def client_tts():
    global _client_tts
    with _trava_cliente:
        if _client_tts is None:
            _client_tts = genai.Client(
                api_key=os.environ.get("GEMINI_API_KEY") or None,
                http_options={"api_version": "v1beta", "timeout": 45_000},
            )
    return _client_tts


def _com_tentativas(modelos, chamada):
    """Roda `chamada(modelo)` com novas tentativas e modelos reserva."""
    ultimo = "Erro desconhecido."
    for modelo in modelos:
        for n in range(TENTATIVAS_POR_MODELO):
            if n:
                time.sleep(3 * n)
            try:
                return modelo, chamada(modelo)
            except errors.APIError as e:
                print(f"[{modelo}] tentativa {n + 1}: erro {e.code} - {str(e.message)[:140]}")
                if e.code in (400, 401, 403) and "API key" in str(e.message):
                    raise ErroIA("Chave do Gemini inválida. Confira o GEMINI_API_KEY no .env.", 401)
                if e.code == 429:
                    ultimo = "Limite gratuito do Gemini atingido por agora. Espere 1 minuto e tente de novo."
                    break  # cota do modelo acabou: vai direto para o próximo
                if e.code in (404,):
                    ultimo = f"Modelo {modelo} indisponível."
                    break
                if e.code in (500, 503, 504):
                    ultimo = "Gemini sobrecarregado no momento. Tente de novo em instantes."
                    continue
                raise ErroIA(f"Erro do Gemini ({e.code}): {e.message}")
            except json.JSONDecodeError:
                ultimo = "A IA devolveu um formato inesperado."
                continue
            except ErroIA:
                raise
            except Exception as e:  # rede, timeout
                print(f"[{modelo}] falha: {e}")
                ultimo = "Sem conexão com o Gemini. Verifique a internet."
                continue
    raise ErroIA(ultimo, 503)


def gerar_json(sistema, conteudo, schema, temperatura=0.9):
    """Gera uma resposta JSON validada pelo schema. `conteudo` pode ser texto ou lista (vídeo + texto)."""
    config = types.GenerateContentConfig(
        system_instruction=sistema,
        response_mime_type="application/json",
        response_json_schema=schema,
        temperature=temperatura,
    )

    def chamada(modelo):
        r = client().models.generate_content(model=modelo, contents=conteudo, config=config)
        return json.loads(r.text or "")

    modelo, dados = _com_tentativas(MODELOS, chamada)
    print(f"[{modelo}] JSON gerado")
    dados["_modelo"] = modelo
    return dados


def enviar_video(caminho):
    """Sobe um vídeo para a Files API do Gemini e espera ficar pronto."""
    f = client().files.upload(file=caminho, config={"mime_type": "video/mp4"})
    for _ in range(90):
        estado = getattr(f.state, "name", str(f.state))
        if estado == "ACTIVE":
            return f
        if estado == "FAILED":
            raise ErroIA("O Gemini não conseguiu processar este vídeo.")
        time.sleep(2)
        f = client().files.get(name=f.name)
    raise ErroIA("O Gemini demorou demais para processar o vídeo.")


def parte_youtube(url):
    """Vídeo público do YouTube como entrada (o Gemini assiste direto, sem baixar)."""
    return types.Part(file_data=types.FileData(file_uri=url, mime_type="video/*"))


def apagar_arquivo(f):
    try:
        client().files.delete(name=f.name)
    except Exception:
        pass


LIMITE_NARRACAO = 40  # segundos por chamada de voz


def _wav(dados):
    """A API devolve WAV em alguns modelos e PCM cru (24 kHz, mono, 16 bits) em outros: sempre entrega WAV."""
    if dados[:4] == b"RIFF":
        return dados
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(dados)
    return buf.getvalue()


def _dur_wav(wav):
    import io
    import wave
    with wave.open(io.BytesIO(wav)) as w:
        return w.getnframes() / float(w.getframerate())


def narrar(texto, voz="Puck", estilo="", modelo_fixo=None, so_este=False, limite=None):
    """Texto -> WAV (24 kHz, mono, 16 bits). Usa a API REST direta, com limite de tempo real por chamada:
    o SDK novo (interactions) ficava tentando de novo sem fim quando a cota de um modelo acabava e travava a fila de vídeo."""
    import urllib.error
    import urllib.request
    chave = os.environ.get("GEMINI_API_KEY") or ""
    if not chave:
        raise ErroIA("Chave do Gemini não configurada. Confira o GEMINI_API_KEY no .env.", 401)
    def pedido(modelo):
        # NUNCA manda a direção de estilo junto do texto: os modelos de voz leem o comando em voz alta.
        # O jeito de falar vem da voz escolhida e do ritmo aplicado depois (velocidade por fala).
        return json.dumps({"contents": [{"parts": [{"text": texto}]}],
                           "generationConfig": {"responseModalities": ["AUDIO"],
                                                "speechConfig": {"languageCode": IDIOMA_TTS, "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voz}}}}}).encode()
    ultimo = "A voz da IA não respondeu. Tente de novo em alguns minutos."
    ordem = [modelo_fixo] if (so_este and modelo_fixo) else ([modelo_fixo] if modelo_fixo else []) + [m for m in MODELOS_TTS if m != modelo_fixo]  # `modelo_fixo`: todas as falas de um vídeo com a mesma voz
    for modelo in ordem:
        for n in range(4):
            req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent?key={chave}", pedido(modelo),
                                         {"Content-Type": "application/json"})
            try:
                r = json.load(urllib.request.urlopen(req, timeout=limite or LIMITE_NARRACAO))
                dados = base64.b64decode(r["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
                wav = _wav(dados)
                dur = len(dados) / 48000 if dados[:4] != b"RIFF" else _dur_wav(wav)
                if dur > len(texto) / 13 * 2 + 1.5:  # áudio longo demais para a frase: a voz inventou/leu algo que não era o texto
                    print(f"[{modelo}] áudio de {dur:.1f}s para {len(texto)} letras: descartado")
                    ultimo = "A voz da IA devolveu um áudio fora do normal. Tente de novo."
                    break
                print(f"[{modelo}] narração gerada ({dur:.1f}s)")
                narrar.ultimo_modelo = modelo
                return wav
            except urllib.error.HTTPError as e:
                print(f"[{modelo}] tentativa {n + 1}: erro {e.code}")
                if e.code == 429:
                    ultimo = "Limite gratuito da voz do Gemini atingido por agora. Tente de novo em alguns minutos."
                    if n < 2:
                        time.sleep(6 * (n + 1))  # limite por minuto: espera e tenta o MESMO modelo (muda de modelo só em último caso, para a voz não mudar no meio do vídeo)
                        continue
                    break  # cota deste modelo acabou: próximo modelo
                if e.code in (400, 401, 403):
                    ultimo = f"A voz do Gemini recusou o pedido ({e.code})."
                    break
                time.sleep(2)
            except Exception as e:  # noqa: BLE001  (rede, timeout, resposta sem áudio)
                print(f"[{modelo}] falha: {type(e).__name__} {str(e)[:120]}")
                ultimo = "A voz da IA não respondeu a tempo. Tente de novo em alguns minutos."
                time.sleep(2)
    raise ErroIA(ultimo, 503)
