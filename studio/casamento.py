"""Casa a imagem com a fala: cada cena mostra o trecho de take que tem a ver com o que está sendo dito.

Cada take analisado traz trechos com descrição ("detalhe da central multimídia", "traseira com a placa"...). Aqui cada assunto da fala vira
uma lista de palavras procuradas nessas descrições, em ordem de preferência: falou em tela, mostra a multimídia; falou em sensor de
estacionamento ou câmera de ré, mostra a traseira; roda, mostra a roda. Quando a fala cita vários itens, a imagem troca junto com a palavra.
"""
import re
import unicodedata

import fala_tela


def _norm(t):
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if unicodedata.category(c) != "Mn")


# (assunto, como aparece na fala/tela, o que procurar na descrição do take — do melhor para o aceitável)
ASSUNTOS = (
    ("multimidia", r"multimidia|carplay|android auto|bluetooth|\btela\b", ("central multimidia", "multimidia", "painel central")),
    ("re", r"camera de re|sensor de (estacionamento|re)\b|porta-?malas|traseira", ("traseira", "lanterna", "porta-malas")),
    ("bancos", r"bancos? de couro|couro", ("bancos", "banco", "couro")),
    ("rodas", r"\broda|liga leve|pneu", ("roda", "pneu")),
    ("chave", r"chave|partida|alarme|travas? eletric", ("destravamento", "farol pisca", "porta aberta", "cambio", "painel")),
    ("volante", r"piloto automatico|controle de velocidade|volante|direcao", ("volante multifuncional", "botoes", "volante", "mostradores")),
    ("ar", r"ar[- ]condicionado|ar digital|climatiz", ("ar condicionado", "saidas de ar", "painel central", "painel")),
    ("motor", r"motor|turbo", ("motor", "grade", "dianteira", "frente")),
    ("farois", r"farol|farois|\bled\b", ("farol", "farois", "dianteira")),
    ("cambio", r"cambio", ("cambio", "console", "painel")),
    ("interior", r"interior|conforto|espaco|por dentro", ("interior", "cockpit", "bancos")),
    ("teto", r"teto solar", ("teto solar", "teto")),
    ("fora", r"por fora|na cor|garantia|vistoria|revisad|reais|r\$|whats|branc|pret|prata|cinza|vermelh", ("dianteira", "frontal", "lateral", "traseira")),
)


def assunto(texto):
    """Primeiro assunto citado no texto (pela posição), ou None."""
    t = _norm(texto)
    achados = []
    for nome, padrao, _ in ASSUNTOS:
        m = re.search(padrao, t)
        if m:
            achados.append((m.start(), nome))
    # "piloto automático" não é câmbio, "fora" só vale se nada mais específico apareceu
    especificos = [a for a in achados if a[1] not in ("fora", "cambio")]
    achados = especificos or achados
    return min(achados)[1] if achados else None


DE_DENTRO = r"interior|painel|cockpit|volante|banco|multimidia|console|cambio|mostradores"


def externo(trecho):
    """O trecho mostra o carro por fora? ("travelling lateral" dentro do carro não conta como a lateral dele)."""
    return not re.search(DE_DENTRO, f"{trecho['texto']} {trecho['resumo']}")


def trechos(takes):
    """takes: [{'arquivo', 'dur', 'analise'}] → [{'arquivo', 'ini', 'fim', 'total', 'texto', 'nota'}]."""
    out = []
    for t in takes:
        a = t.get("analise") or {}
        total = float(t.get("dur") or 0) or 3.0
        segs = a.get("segmentos") or [{"inicio": 0, "fim": total, "descricao": a.get("resumo", ""), "nota": 5}]
        for s in segs:
            out.append({"arquivo": t["arquivo"], "ini": float(s.get("inicio") or 0), "fim": float(s.get("fim") or total), "total": total,
                        "texto": _norm(f"{s.get('descricao', '')}"), "resumo": _norm(a.get("resumo", "")), "nota": float(s.get("nota") or 5)})
    return out


def escolher(lista, tema, usados, dur, evitar=None):
    """Melhor trecho para o assunto; o já usado perde pontos para a imagem não repetir. None se nada combina."""
    chaves = next((c for n, _, c in ASSUNTOS if n == tema), ())
    melhor, nota_melhor = None, None
    for s in lista:
        if s["arquivo"] == evitar:
            continue
        if tema == "fora" and not externo(s):  # abertura, preço, garantia e chamada: sempre por fora
            continue
        pontos = 0.0
        for i, c in enumerate(chaves):
            achou = re.search(rf"\b{c}\b", s["texto"])  # palavra inteira: "motor" não pode achar "motorista"
            if achou:
                pontos = max(pontos, 100 - i * 14 + (8 if achou.start() < 40 else 0))
            elif re.search(rf"\b{c}\b", s["resumo"]):
                pontos = max(pontos, 55 - i * 10)
        if not pontos:
            continue
        pontos += s["nota"] - 26 * usados.get((s["arquivo"], s["ini"]), 0) - 9 * usados.get(s["arquivo"], 0)
        if s["total"] + 0.3 < dur:
            pontos -= 30  # take curto demais: o último quadro ficaria parado
        if nota_melhor is None or pontos > nota_melhor:
            melhor, nota_melhor = s, pontos
    return melhor


def _partes_da_fala(c, dur):
    """[(peso, assunto)] pelos itens ditos: a imagem troca quando a fala chega em cada um. Cada plano tem ao menos ~1 s."""
    fala = str(c.get("fala") or "")
    m = fala_tela.mencoes(fala)
    if not m:
        return None
    por_letra = dur / max(len(fala), 1)
    marcos = [[0, m[0]["assunto"]]]
    for x in m[1:]:
        if x["assunto"] != marcos[-1][1] and (x["pos"] - marcos[-1][0]) * por_letra >= 1.0 and (len(fala) - x["pos"]) * por_letra >= 1.0:
            marcos.append([x["pos"], x["assunto"]])
    fins = [p for p, _ in marcos[1:]] + [len(fala)]
    return [(max(fim - ini, 1), tema) for (ini, tema), fim in zip(marcos, fins)]


def _partes_da_cena(c):
    """[(peso, assunto)] na ordem em que a fala cita as coisas. Lista ("piloto, turbo e rodas") vira uma imagem por item."""
    itens = [p.strip() for p in re.split(r"\s*[·•|]\s*", str(c.get("detalhe") or "")) if p.strip()]
    if len(itens) >= 2 and all(assunto(i) for i in itens):
        return [(max(len(i), 6), assunto(i)) for i in itens]
    tema = assunto(f"{c.get('destaque', '')} {c.get('detalhe', '')}") or assunto(c.get("fala")) or assunto(c.get("titulo")) or "fora"
    return [(1, tema)]


def montar(cenas, takes, plano=3.2):
    """Devolve as cenas com o take certo; cenas longas viram 2 planos DO MESMO ASSUNTO (a fala e o texto na tela continuam)."""
    lista = trechos(takes)
    if not lista:
        return cenas
    usados, out = {}, []
    for i, c in enumerate(cenas):
        if c.get("tipo") != "take":
            out.append(c)
            continue
        dur = float(c["dur"])
        if c.get("take_fixo"):  # a pessoa escolheu a imagem desta cena no editor
            usados[c["arquivo"]] = usados.get(c["arquivo"], 0) + 1
            out.append(c)
            continue
        partes = _partes_da_fala(c, dur) or _partes_da_cena(c)
        if not i or re.search(r"r\$|reais", _norm(f"{c.get('destaque', '')} {c.get('fala', '')}")):
            partes = [(1, "fora")]  # abertura e preço mostram o carro por fora
        if len(partes) == 1 and dur >= plano * 1.35:  # inclui a abertura: take de 5 s não segura uma fala de 7 s
            partes = partes * 2
        total_peso = float(sum(p for p, _ in partes))
        desloc = 0.0
        for j, (peso, tema) in enumerate(partes):
            d = round(dur * peso / total_peso, 2) if j < len(partes) - 1 else round(dur - desloc, 2)
            sub = dict(c)
            sub["dur"] = d
            antes = out[-1] if j else None
            evitar = antes["arquivo"] if antes else None
            s = escolher(lista, tema, usados, d, evitar)
            if not s and not (antes and antes.get("assunto") == tema):
                s = escolher(lista, "fora", usados, d, evitar)
            if antes and not s:  # só há um take sobre o assunto: o plano continua, sem voltar o mesmo trecho
                antes["dur"] = round(antes["dur"] + d, 2)
                total = next((x["total"] for x in lista if x["arquivo"] == antes["arquivo"]), 0)
                antes["ini"] = round(min(antes["ini"], max(total - antes["dur"], 0)), 2)
                desloc = round(desloc + d, 2)
                continue
            if s:
                usados[(s["arquivo"], s["ini"])] = usados.get((s["arquivo"], s["ini"]), 0) + 1
                usados[s["arquivo"]] = usados.get(s["arquivo"], 0) + 1
                sub["arquivo"] = s["arquivo"]
                sub["ini"] = round(min(s["ini"], max(s["total"] - d, 0)), 2)
                sub["assunto"] = tema
            if c.get("palavras"):
                sub["palavras"] = [[w, round(a - desloc, 3), round(b - desloc, 3)] for w, a, b in c["palavras"]]
            sub["zoom"] = ("in", "out")[(i + j) % 2]
            if j:
                sub.update(id=f"{c['id']}_{j}", fala="", efeito="nenhum", corte=True, anim="nenhuma", fade_ini=False, parte_nome="")
                if c.get("destaque"):
                    sub["layout"] = "mini"
                else:
                    sub["sem_bloco"] = True
            desloc = round(desloc + d, 2)
            out.append(sub)
    return out
