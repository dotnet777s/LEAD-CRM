"""Travas da IA de atendimento: nome do carro bem escrito, foto só do carro certo e nada de ficha técnica inventada.

Instrução no prompt não basta: o modelo já inventou motor de um carro e mandou a foto de outro. Estas conferências rodam no código."""
import json
import re

from . import utils

# trechos da versão cadastrada que o cliente não precisa ler
_RUIDO = {"SPE/4", "SPE", "MPFI", "8V", "16V", "12V", "FLEX", "4P", "2P", "5P", "MANUAL", "MEC", "MEC.", "AUT", "AUT.", "AUTOMATICO", "AUTOMÁTICO"}
_PALAVRAS = {"JOY": "Joy", "PREMIER": "Premier", "TURBO": "Turbo", "SENSE": "Sense", "DRIVE": "Drive", "TREKKING": "Trekking", "ADVANCE": "Advance",
             "EXCLUSIVE": "Exclusive", "COMFORT": "Comfort", "HIGHLINE": "Highline", "VISION": "Vision", "ACTIVE": "Active", "ALLURE": "Allure",
             "INTENSE": "Intense", "ZEN": "Zen", "LIFE": "Life", "LIKE": "Like", "EVOLUTION": "Evolution", "ENDURANCE": "Endurance",
             "FREEDOM": "Freedom", "VOLCANO": "Volcano", "PLUS": "Plus", "SEDAN": "Sedan", "HATCH": "Hatch"}

# ficha técnica e equipamentos: só podem ser afirmados se vierem dos dados do estoque
ESPECIFICACOES = [r"cilindr\w*", r"\b\d+\s*(?:cv|cavalos)\b", r"potencia", r"torque", r"kgfm", r"km\s*/\s*l", r"km por litro", r"consumo",
                  r"porta-?\s*malas", r"\d+\s*litros", r"airbags?", r"\babs\b", r"controle de (?:tracao|estabilidade)", r"unico dono",
                  r"automatic[oa]\b", r"cambio manual", r"\bturbo\b", r"\bflex\b", r"gasolina", r"diesel", r"etanol", r"couro", r"multimidia",
                  r"carplay", r"android auto", r"camera de re", r"sensor\w*", r"teto solar", r"ar[ -]condicionado", r"direcao (?:eletrica|hidraulica)",
                  r"\d\s*portas"]
_SEGUE_SEM_AFIRMAR = ("confirm", "verific", "consultor")

RESPOSTA_SEGURA = ("Essa informação técnica eu prefiro confirmar com o consultor, para não te passar nada errado 😉 "
                   "Se quiser, já separo o carro para você ver de perto. Qual dia fica melhor?")
CORRECAO = ("[instrução interna, o cliente não vê] Sua resposta afirmou uma informação técnica que não está nos dados do estoque: {termos}. "
            "Reescreva sem afirmar isso. Se o cliente perguntou sobre esse ponto, diga com naturalidade que vai confirmar com o consultor.")


def _plano(texto):
    return utils.sem_acento(str(texto or "")).lower()


def _chave(texto):
    return re.sub(r"[^a-z0-9]", "", _plano(texto))


def nome_para_cliente(v):
    """Ex.: "Chevrolet Onix LT 1.0 2019"."""
    versao = []
    for t in str(v.versao or "").upper().split():
        if t not in _RUIDO:
            versao.append(_PALAVRAS.get(t, t))
    return " ".join(x for x in [v.marca_fmt, v.modelo_fmt, *versao, str(v.ano)] if x)


def especificacoes_inventadas(texto, dados):
    """Termos técnicos afirmados na resposta que não aparecem nos dados consultados. Perguntar ou prometer confirmar não conta."""
    base = _plano(json.dumps(dados, ensure_ascii=False, default=str))
    achados = []
    for frase in re.split(r"(?<=[.!?\n])\s*", _plano(texto)):
        if not frase or frase.rstrip().endswith("?") or any(p in frase for p in _SEGUE_SEM_AFIRMAR):
            continue
        for padrao in ESPECIFICACOES:
            m = re.search(padrao, frase)
            if m and m.group(0) not in base and m.group(0) not in achados:
                achados.append(m.group(0))
    return achados


def carro_errado(lead, v, modelo, ano):
    """Motivo para NÃO mandar as fotos deste carro, ou "" se está certo."""
    pedido, real = _chave(modelo), _chave(v.modelo)
    if not pedido or not (real in pedido or pedido in real) or str(ano or "") != str(v.ano):
        return (f"O id {v.pk} é de outro carro: {nome_para_cliente(v)}. Chame buscar_estoque, pegue o id do carro certo "
                "e repita enviar_fotos com o mesmo modelo e ano dele.")
    conversa = " ".join(f"{m.texto} {m.transcricao}" for m in lead.mensagens_wa.filter(apagada=False).order_by("-criado_em", "-pk")[:12])
    if real not in _chave(f"{conversa} {lead.carro_texto}"):
        return (f"O {v.modelo_fmt} não foi citado nesta conversa. Confirme com o cliente qual carro ele quer ver antes de enviar fotos.")
    return ""


def carros_ja_vistos(lead, limite=8):
    """[(id, nome, preco)] que a IA consultou nas últimas respostas desta conversa, para não chutar o id."""
    vistos = {}
    for passos in lead.sugestoes_ia.order_by("-criado_em", "-pk").values_list("passos", flat=True)[:6]:
        for p in passos or []:
            r = p.get("resultado") or {}
            for c in (r.get("carros") or []) + ([r] if p.get("ferramenta") == "ver_carro" else []):
                if c.get("id") and c.get("nome"):
                    vistos.setdefault(c["id"], (c["id"], c["nome"], c.get("preco", "")))
    return list(vistos.values())[:limite]


def dados_ja_vistos(lead):
    return list(lead.sugestoes_ia.order_by("-criado_em", "-pk").values_list("passos", flat=True)[:6])


def motor(v):
    """Motor como está no cadastro (campo motor ou o número na versão, ex.: "LT 1.0" -> "1.0"). Sem dado, devolve ""."""
    if v.motor:
        return str(v.motor).strip()
    versao = str(v.versao or "").upper()
    m = re.search(r"(?<![\d.])\d\.\d(?![\d.])", versao)
    return (m.group(0) + (" Turbo" if "TURBO" in versao or "TSI" in versao else "")) if m else ""


def ficha_curta(v):
    """Linhas que vão embaixo da foto: nome, versão, ano, motor e câmbio (só o que existe no cadastro) e preço."""
    nome = " ".join(x for x in (v.marca_fmt, v.modelo_fmt) if x)
    versao = nome_para_cliente(v)[len(nome):].rsplit(" ", 1)[0].strip()
    linhas = [f"*{nome}*", f"Versão: {versao}" if versao else "", f"Ano: {v.ano}", f"Motor: {motor(v)}" if motor(v) else "",
              f"Câmbio: {v.cambio_fmt}" if v.cambio else "", f"{utils.preco_brl(v.valor_venda)}"]
    return "\n".join(x for x in linhas if x)
