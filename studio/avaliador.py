"""Avaliador do roteiro dos Stories (ideia do Studio antigo: nota por critérios, com itens críticos que BLOQUEIAM a aprovação).
Cada critério tem peso; `critico=True` reprovado impede de gerar o vídeo, seja qual for a nota. Só olha o roteiro (cenas, textos e falas), não o vídeo."""
import re

PROMESSA = re.compile(r"cr[eé]dito\s+(aprovado|garantido|liberado)|aprova[cç][aã]o\s+(garantida|imediata|na hora)|sem\s+consulta|sem\s+an[aá]lise|"
                      r"100\s*%\s*aprovad|milagr|melhor\s+pre[cç]o\s+do|garantido\s+que|menor\s+pre[cç]o|n[aã]o\s+tem\s+risco", re.I)
PRECO = re.compile(r"r\$|\breais\b|\bpre[cç]o\b|\bsai por\b|\bquanto custa\b", re.I)
KM = re.compile(r"\bkm\b|quil[ôo]metr|\brodados\b", re.I)
ZAP = re.compile(r"whats", re.I)
SEM_CTA_WHATSAPP = ("dinamica",)  # as dinâmicas terminam na pergunta/adesivo, não no WhatsApp


def _texto(c):
    return " ".join(str(c.get(k) or "") for k in ("titulo", "destaque", "detalhe", "fala"))


def avaliar(cenas, tipo):
    """cenas: lista de dicts (titulo, destaque, detalhe, fala, dur). Devolve {'nota': 0-100, 'bloqueia': bool, 'checks': [...]}."""
    falas = [str(c.get("fala") or "").strip() for c in cenas]
    total = sum(max(1.4, len(f) / 12.5 + 0.4) if f else float(c.get("dur") or 0) for c, f in zip(cenas, falas))  # a cena dura o que a fala dura (~12 letras/s)
    idx_preco = next((i for i, c in enumerate(cenas) if PRECO.search(_texto(c))), None)
    idx_conf = next((i for i, c in enumerate(cenas) if re.search(r"garantia|vistoria|revisad|laudo", _texto(c), re.I)), None)
    titulos = {str(c.get("titulo") or "").strip().lower() for c in cenas[1:] if c.get("titulo")}
    primeira = falas[0] if falas else ""
    lista = []

    def C(nome, ok, msg, peso=1, critico=False):
        lista.append({"nome": nome, "ok": bool(ok), "msg": "" if ok else msg, "peso": peso, "critico": critico})

    C("Todas as cenas têm fala", all(falas), "Há cena sem fala: o Story não pode sair mudo.", 3, True)
    C("Sem quilometragem (regra da loja)", not KM.search(" ".join(_texto(c) for c in cenas)), "Há quilometragem (km) no vídeo: a loja não permite.", 3, True)
    C("Preço nunca na primeira cena", not PRECO.search(_texto(cenas[0])) if cenas else False, "O preço aparece na abertura. Apresente o carro antes.", 3, True)
    C("Sem promessa de crédito ou exagero", not PROMESSA.search(" ".join(_texto(c) for c in cenas)), "Há promessa de crédito/aprovação ou exagero (proibido).", 3, True)
    if tipo not in SEM_CTA_WHATSAPP:
        C("Fecha chamando no WhatsApp", bool(cenas) and bool(ZAP.search(_texto(cenas[-1]))), "A última cena precisa chamar no WhatsApp.", 3, True)
    C("Abertura curta (até 12 palavras)", 0 < len(primeira.split()) <= 12, "A fala de abertura está longa para prender nos 3 primeiros segundos.", 2)
    minimo = 8 if tipo in SEM_CTA_WHATSAPP else 14  # as dinâmicas são curtas por natureza
    C(f"Duração entre {minimo} e 34 s", minimo <= total <= 34, f"O Story tem cerca de {total:.0f} s (o ideal é {minimo} a 34 s).", 2)
    C("Pelo menos 5 cenas" if tipo not in SEM_CTA_WHATSAPP else "Pelo menos 3 cenas", len(cenas) >= (3 if tipo in SEM_CTA_WHATSAPP else 5), "Poucas cenas: o vídeo fica parado.", 2)
    C("Falas curtas (até 14 palavras)", all(len(f.split()) <= 14 for f in falas), "Há fala longa demais para um Story.", 1)
    C("Textos de tela variados", len(titulos) >= 3 or len(cenas) < 5, "Os títulos de tela se repetem demais.", 1)
    if idx_preco is not None and tipo not in SEM_CTA_WHATSAPP:
        C("Segurança (garantia/vistoria) antes do preço", idx_conf is not None and idx_conf < idx_preco, "Mostre a garantia/vistoria antes de falar o preço.", 1)
    total_peso = sum(x["peso"] for x in lista)
    nota = round(100 * sum(x["peso"] for x in lista if x["ok"]) / max(total_peso, 1))
    return {"nota": nota, "bloqueia": any(x["critico"] and not x["ok"] for x in lista), "checks": lista}
