"""Abordagens novas a cada vídeo, escritas pelo Gemini.

Cada Story sorteia um ÂNGULO diferente (curiosidade, desafio, bastidor, mini-história...) e pede ao Gemini uma abertura e uma chamada final
nesse ângulo, mostrando as últimas já usadas para ele não repetir. Só usa dados reais do carro. Se o Gemini estiver fora do ar ou estourar a
cota, devolve None e o Studio usa os modelos de abertura próprios (conteudo.GERADOS), então o vídeo nunca deixa de sair.
"""
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ARQUIVO = Path(__file__).parent / "dados" / "abordagens.json"
GUARDAR = 40
PRAZO = 45  # segundos

ANGULOS = (
    ("curiosidade", "abre uma curiosidade que só se resolve vendo o vídeo"),
    ("desafio", "desafia o espectador (ex.: duvido você não gostar...)"),
    ("bastidor", "fala como quem mostra o bastidor do pátio, em primeira pessoa"),
    ("mini-historia", "começa uma mini-história de 1 frase (a pessoa e o carro dela)"),
    ("pergunta-provocativa", "faz uma pergunta que o cliente se faz de verdade antes de comprar"),
    ("urgencia-honesta", "avisa que carro bom não fica parado, sem inventar escassez nem prazo"),
    ("comparacao", "compara com o dia a dia (trânsito, viagem, família), sem citar concorrente"),
    ("segredo", "tom de quem conta um segredo ou dica de quem entende de carro"),
    ("humor-leve", "humor leve e simpático, sem ironia com o cliente"),
    ("celebracao", "tom de festa, de quem anuncia uma conquista"),
    ("direto-ao-ponto", "vai direto: o carro, a vantagem e o convite, em ritmo de vinheta"),
    ("sonho", "convida a imaginar a cena: a primeira viagem, o primeiro dia com o carro"),
)

SCHEMA = {
    "type": "object",
    "properties": {
        "gancho": {"type": "string", "description": "Primeira fala do Story, 5 a 9 palavras, fala natural, termina com . ! ou ?"},
        "chamada": {"type": "string", "description": "Fala final convidando a chamar no WhatsApp da TopCar, 4 a 8 palavras"},
    },
    "required": ["gancho", "chamada"],
}

SISTEMA = (
    "Você é redator de vinhetas de venda de uma loja de seminovos (TopCar Veículos, Olinda-PE). Escreve falas curtas, em português do Brasil falado, "
    "com alto astral e empolgação, para um locutor ler em um Story de 25 segundos. Regras inegociáveis: NUNCA cite quilometragem, km, preço, valor, parcela, "
    "desconto ou prazo; NUNCA prometa aprovação de crédito; use SÓ os dados do carro informados (não invente item, ano ou condição); NUNCA cite a cor do carro (o vídeo já mostra) nem item básico (freios ABS, airbag, vidros, travas, direção, ar-condicionado, alarme); sem emoji, sem hashtag, "
    "sem aspas; a chamada final sempre manda chamar no WhatsApp. Cada pedido traz um ângulo: siga o ângulo e fuja das falas já usadas."
)


def _ler():
    try:
        d = json.loads(ARQUIVO.read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except (OSError, ValueError):
        return []


def _guardar(item):
    lista = (_ler() + [item])[-GUARDAR:]
    try:
        ARQUIVO.parent.mkdir(parents=True, exist_ok=True)
        ARQUIVO.write_text(json.dumps(lista, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


PROIBIDO = re.compile(r"\bkm\b|quil[oô]metr|\brodados\b|r\$|\breais\b|\bparcela|\bdesconto|aprova[cç][aã]o|sem consulta|\d{2}\.\d{3}", re.I)


CORES = re.compile(r"\b(na cor|branc[oa]|pret[oa]|prata|prateado|cinza|vermelh[oa]|azul|verde|amarel[oa]|marrom|bege|vinho|dourad[oa]|laranja)\b", re.I)


def cita_cor(texto):
    return bool(CORES.search(str(texto or "")))


def valida(texto, minimo=3, maximo=18):
    t = re.sub(r"\s+", " ", str(texto or "")).strip().strip('"“”')
    n = len(t.split())
    if not (minimo <= n <= maximo) or PROIBIDO.search(t) or cita_cor(t):
        return ""
    if not re.search(r"[.!?]$", t):
        t += "."
    return t


def gerar(carro, tipo="oferta", marca=None, semente=None, direcao="", ideia=""):
    """{'gancho', 'chamada', 'angulo'} novos para este vídeo, ou None se o Gemini não respondeu (aí vale o modelo de abertura próprio)."""
    try:
        import ia
        import conteudo as cont
    except Exception:  # noqa: BLE001
        return None
    historico = _ler()
    usados = [h.get("angulo") for h in historico[-6:]]
    rnd = random.Random(semente if semente is not None else time.time_ns())
    livres = [a for a in ANGULOS if a[0] not in usados] or list(ANGULOS)
    angulo, como = rnd.choice(livres)
    dados = {k: v for k, v in {
        "modelo": cont.bonito(carro.get("modelo")), "ano": carro.get("ano"), "cambio": cont.bonito(carro.get("cambio")) if carro.get("cambio") else "",
        "combustivel": carro.get("combustivel") or "",
    }.items() if v}
    recentes = [h["gancho"] for h in historico[-12:] if h.get("gancho")]
    pedido = (f"Carro (dados reais, não invente nada além deles): {json.dumps(dados, ensure_ascii=False)}\n"
              f"Tipo do Story: {tipo}.\nÂNGULO DESTE VÍDEO: {angulo} — {como}.\n"
              + (f"DIRECIONAMENTO DE VENDA (a abertura precisa servir a ele): {direcao}.\n" if direcao else "")
              + (f"Ideia do lojista para este vídeo (siga o clima, mas as regras inegociáveis valem mais): {ideia}\n" if ideia else "") +
              f"Cidade: Olinda. Tom: vinheta de venda, alto astral, empolgação.\n"
              f"Aberturas já usadas (NÃO repita estrutura nem palavras de início):\n- " + "\n- ".join(recentes[-10:] or ["(nenhuma ainda)"]))
    try:
        fila = ThreadPoolExecutor(1)  # prazo curto: o Gemini sobrecarregado segurava a criação do vídeo por minutos
        try:
            r = fila.submit(ia.gerar_json, SISTEMA, pedido, SCHEMA, temperatura=1.2).result(timeout=PRAZO)
        finally:
            fila.shutdown(wait=False, cancel_futures=True)
    except Exception as e:  # noqa: BLE001  (sem cota, sem internet...)
        print(f"[abordagem] Gemini indisponível: {type(e).__name__}: {str(e)[:100]}")
        return None
    gancho = valida(r.get("gancho"), 4, 12)
    chamada = valida(r.get("chamada"), 3, 11)
    if not gancho:
        return None
    if chamada and not re.search(r"whats|zap", chamada, re.I):
        chamada = ""
    _guardar({"gancho": gancho, "angulo": angulo, "quando": time.time()})
    return {"gancho": gancho, "chamada": chamada, "angulo": angulo}
