"""A fala manda na tela: o que a pessoa escreve na locução aparece em texto e escolhe a imagem.

Acrescentou "sensor de estacionamento" ou "financiamento em até 60 meses" numa fala, o item entra na tela como os outros e o plano
mostra a parte do carro que combina. Quem editar o texto da tela à mão (`tela_manual`) continua mandando.
"""
import re
import unicodedata


def _norm(t):
    """Minúsculas e sem acento, SEM mudar o tamanho (as posições valem no texto original)."""
    return "".join(unicodedata.normalize("NFD", ch)[0] for ch in str(t or "")).lower()


# (padrão na fala, texto na tela, assunto da imagem, como confirmar na ficha do carro)
ITENS = (
    (r"(?:multimidia[^.!?]{0,20}?)?(?:apple )?car ?play(?:[^.!?]{0,12}?android(?: auto)?)?|(?:multimidia[^.!?]{0,20}?)?android auto(?:[^.!?]{0,16}?car ?play)?",
     "Multimídia com CarPlay e Android Auto", "multimidia", r"carplay|android"),
    (r"(?:central )?multimidia", "Central multimídia", "multimidia", r"multimidia"),
    (r"bancos? (?:de|em) couro|\bcouro\b", "Bancos de couro", "bancos", r"couro"),
    (r"camera de re", "Câmera de ré", "re", r"camera de re"),
    (r"sensor(?:es)? de (?:estacionamento|re)", "Sensor de estacionamento", "re", r"sensor de (estacionamento|re)"),
    (r"chave presencial|partida sem chave", "Chave presencial", "chave", r"chave presencial|partida"),
    (r"piloto automatico|controle de velocidade", "Piloto automático", "volante", r"piloto|controle de velocidade"),
    (r"rodas?(?: de liga(?: leve)?)?\b|liga leve", "Rodas de liga leve", "rodas", r"rodas? de liga"),
    (r"ar(?:[- ]condicionado)? (?:digital|dual ?zone)(?: dual ?zone)?", "Ar digital", "ar", r"digital|dual zone|climatizador"),
    (r"ar[- ]condicionado", "Ar-condicionado", "ar", r"ar[- ]condicionado"),
    (r"direcao eletrica", "Direção elétrica", "volante", r"direcao eletrica"),
    (r"direcao (?:hidraulica|assistida)", "Direção hidráulica", "volante", r"direcao (hidraulica|assistida)"),
    (r"volante multifuncional", "Volante multifuncional", "volante", r"multifuncional"),
    (r"(?:freios? )?\babs\b", "Freios ABS", "rodas", r"\babs\b"),
    (r"air ?bags?", "Airbags", "volante", r"air ?bag"),
    (r"teto solar", "Teto solar", "teto", r"teto solar"),
    (r"far(?:ol|ois) (?:de|full) led|\bled\b", "Faróis de LED", "farois", r"\bled\b|drl"),
    (r"(?:motor )?\bturbo\b|\btsi\b", "Motor turbo", "motor", r"turbo|\btsi\b"),
    (r"(?:cambio )?automatico", "Câmbio automático", "cambio", r"automatico"),
    (r"retrovisores? eletricos?", "Retrovisores elétricos", "fora", r"retrovisor"),
    (r"vidros? eletricos?", "Vidros elétricos", "interior", r"vidros? eletric"),
    (r"travas? eletricas?", "Travas elétricas", "chave", r"travas? eletric"),
    (r"\balarme\b", "Alarme", "chave", r"alarme"),
    (r"bluetooth", "Bluetooth", "multimidia", r"bluetooth|multimidia"),
    (r"porta[- ]?malas", "Porta-malas", "re", None),
    (r"unico dono", "Único dono", "fora", r"unico dono"),
)


def _condicoes(n, fala):
    """Condições da loja ditas na fala: [(ini, fim, texto na tela)]."""
    achados = []

    def um(padrao, montar):
        m = re.search(padrao, n)
        if m:
            achados.append((m.start(), m.end(), montar(m)))

    um(r"entrada[^.!?]{0,25}?cartao(?:[^.!?]{0,20}?(\d{1,2}) ?(?:x\b|vezes))?", lambda m: "Entrada no cartão" + (f" em até {m.group(1)}x" if m.group(1) else ""))
    um(r"financ\w*(?:[^.!?]{0,40}?(\d{1,3}) ?(?:x\b|vezes|meses|parcelas))?", lambda m: f"Financiamento em até {m.group(1)}x" if m.group(1) else "Financiamento")
    um(r"(?:aceit\w+|pega\w*|recebe\w*)[^.!?]{0,30}?\btroca\b|\bna troca\b", lambda m: "Carro ou moto na troca" if "moto" in n else "Aceita troca")
    um(r"(?:(\d{1,3}) (dias|meses) de )?garantia(?:[^.!?,]{0,12}?(\d{1,3}) ?(dias|meses|anos?))?",
       lambda m: f"Garantia de {m.group(1) or m.group(3)} {m.group(2) or m.group(4)}" if (m.group(1) or m.group(3)) else "Garantia")
    um(r"(?:vistoria(?: cautelar)?|laudo cautelar|\bcautelar\b|\blaudo\b)", lambda m: "Vistoria cautelar aprovada" if "aprovad" in n else "Vistoria cautelar")
    um(r"\brevisad[oa]\b", lambda m: "Revisado")
    um(r"ipva[^.!?]{0,10}?pago", lambda m: "IPVA pago")
    return achados


def mencoes(fala):
    """Tudo que a fala cita, na ordem em que é dito: [{'pos', 'rotulo', 'assunto', 'condicao', 'ficha'}]."""
    n = _norm(fala)
    saida = [{"pos": i, "rotulo": r, "assunto": "fora", "condicao": True, "ficha": None} for i, _f, r in _condicoes(n, fala)]
    resto = n
    for padrao, rotulo, assunto, ficha in ITENS:  # do mais específico ao genérico: o trecho usado é apagado
        m = re.search(padrao, resto)
        if not m:
            continue
        resto = resto[:m.start()] + " " * (m.end() - m.start()) + resto[m.end():]
        saida.append({"pos": m.start(), "rotulo": rotulo, "assunto": assunto, "condicao": False, "ficha": ficha})
    return sorted(saida, key=lambda x: x["pos"])


def aplicar(cena, posicao, total):
    """Cópia da cena com o texto da tela de acordo com a fala. Abertura e chamada final mantêm o desenho delas."""
    if cena.get("tela_manual") or not str(cena.get("fala") or "").strip():
        return cena
    m = mencoes(cena["fala"])
    if "R$" in str(cena.get("destaque") or ""):  # preço: o valor fica, as condições ditas aparecem embaixo
        conds = [x["rotulo"] for x in m if x["condicao"]]
        return {**cena, "detalhe": " · ".join(conds), "da_fala": True} if conds else cena
    if not m or posicao == 0 or posicao == total - 1:
        return cena
    if len(m) == 1:
        return {**cena, "destaque": m[0]["rotulo"], "detalhe": "", "da_fala": True}
    return {**cena, "destaque": "", "detalhe": " · ".join(x["rotulo"] for x in m[:4]), "da_fala": True}


def aplicar_todas(cenas):
    return [aplicar(c, i, len(cenas)) for i, c in enumerate(cenas)]


def na_tela(cena):
    """Resumo do texto grande que vai aparecer (mostrado no editor)."""
    grande, pequeno = str(cena.get("destaque") or ""), str(cena.get("detalhe") or "")
    return " · ".join(x for x in (grande, pequeno) if x) or str(cena.get("titulo") or "")


def avisos(cena, ficha_do_carro):
    """Itens ditos que não estão na ficha: a loja só anuncia o que é real."""
    base = _norm(ficha_do_carro)
    out = [f"“{x['rotulo']}” não está na ficha deste carro: confira antes de publicar." for x in mencoes(cena.get("fala"))
           if x["ficha"] and not re.search(x["ficha"], base)]
    for x in mencoes(cena.get("fala")):
        n = re.search(r"Financiamento em até (\d+)x", x["rotulo"])
        if n and int(n.group(1)) > 60:
            out.append("O financiamento da loja vai até 60x.")
    return out


ACENTOS = {"automatico": "automático", "automatica": "automática", "direcao": "direção", "eletrica": "elétrica", "eletrico": "elétrico",
           "eletricos": "elétricos", "eletricas": "elétricas", "ate": "até", "camera": "câmera", "multimidia": "multimídia", "cambio": "câmbio",
           "tambem": "também", "voce": "você", "preco": "preço", "revisao": "revisão", "farois": "faróis", "hidraulica": "hidráulica",
           "musica": "música", "credito": "crédito", "cartao": "cartão", "unico": "único", "veiculo": "veículo", "so": "só"}


def acentuar(fala):
    """Corrige os acentos que faltaram na digitação (a voz pronuncia melhor e a legenda sai certa)."""
    def troca(m):
        p = m.group(0)
        novo = ACENTOS.get(p.lower())
        if not novo:
            return p
        return novo.capitalize() if p[0].isupper() else novo
    return re.sub(r"\bde re\b", "de ré", re.sub(r"[A-Za-zÀ-ÿ]+", troca, str(fala or "")), flags=re.I)
