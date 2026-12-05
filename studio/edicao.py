"""Editor fácil: uma edição é uma lista de cenas (takes/fotos com texto), falas, música e efeitos, que o produtor renderiza.

Funções puras: transformam o rascunho do motor de conteúdo em cenas editáveis e calculam tempos/efeitos para a renderização.
"""
import re

import conteudo as cont

UNIDADES = ["", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze", "treze", "catorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove"]
DEZENAS = ["", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa"]
CENTENAS = ["", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos", "oitocentos", "novecentos"]


def _ate_999(n):
    if n == 0:
        return ""
    if n == 100:
        return "cem"
    c, r = divmod(n, 100)
    partes = [CENTENAS[c]] if c else []
    if r < 20:
        if r:
            partes.append(UNIDADES[r])
    else:
        d, u = divmod(r, 10)
        partes.append(DEZENAS[d] + (f" e {UNIDADES[u]}" if u else ""))
    return " e ".join(p for p in partes if p)


def valor_por_extenso(texto):
    """'R$ 91.990' → 'noventa e um mil novecentos e noventa reais' (a voz lê melhor por extenso)."""
    n = int(re.sub(r"\D", "", str(texto or "")) or 0)
    if not n:
        return ""
    mil, resto = divmod(n, 1000)
    partes = []
    if mil:
        partes.append("mil" if mil == 1 else f"{_ate_999(mil)} mil")
    if resto:
        partes.append(_ate_999(resto))
    sep = " e " if (resto < 100 or resto % 100 == 0) else " "
    return sep.join(partes) + " reais"


def fala_da_cena(cena, carro, marca, i, total):
    """Rascunho da fala de uma cena (a pessoa corrige à vontade). Só dados reais do carro."""
    mod, ano = cont.bonito(carro.get("modelo")), carro.get("ano") or ""
    titulo, destaque, detalhe = cena.get("titulo") or "", cena.get("destaque") or "", cena.get("detalhe") or ""
    if "R$" in destaque:
        return f"Esse {mod} sai por {valor_por_extenso(destaque)}."
    if destaque.lower().startswith("chama") or (destaque and i == total - 1):
        return (marca.get("cta") or "Chama no WhatsApp da TopCar") + "!"
    if i == 0 and (titulo or detalhe):
        km = cont.km_txt(carro)
        return f"Olha esse {mod} {ano}" + (f", {cont.bonito(carro.get('cambio')).lower()}" if carro.get("cambio") else "") + (f", só {km} rodados" if km else "") + "."
    if titulo == "Equipado" and detalhe:
        return "Vem equipado: " + detalhe.replace(" · ", ", ") + "."
    if titulo == "Você sabia?":
        return f"Você sabia? O {mod} {ano} tem muita coisa boa."
    if destaque and detalhe:
        return f"{destaque}. {detalhe}"
    if destaque:
        return destaque + "."
    if titulo in ("Por fora", "Tecnologia", "Por dentro", "Conforto", "Espaço", "Motor", "Traseira", "Detalhe"):
        return {"Por fora": "Por fora, impecável.", "Tecnologia": "Tecnologia de sobra.", "Por dentro": "Por dentro, muito bem cuidado.", "Conforto": "Conforto de sobra.",
                "Espaço": "E tem espaço de sobra.", "Motor": "Motor pronto pra rodar.", "Traseira": "Olha a traseira.", "Detalhe": "Cada detalhe conta."}[titulo]
    return ""


def para_cenas_editaveis(cenas, pasta, carro, marca):
    """Cenas do motor (com caminhos absolutos) → cenas editáveis (caminhos relativos ao projeto, com id e fala)."""
    saida = []
    for i, c in enumerate(cenas):
        arq = c["arquivo"]
        try:
            rel = str(arq.relative_to(pasta)).replace("\\", "/")
        except ValueError:
            rel = str(arq)
        item = {"id": f"c{i + 1}", "tipo": c["tipo"], "arquivo": rel, "ini": round(float(c.get("ini") or 0), 2), "dur": round(float(c.get("dur") or 3), 2),
                "titulo": c.get("titulo", ""), "destaque": c.get("destaque", ""), "detalhe": c.get("detalhe", ""), "efeito": ""}
        item.update({k: True for k in ("pergunta", "tela_manual", "take_fixo") if c.get(k)})
        item["fala"] = c["fala"] if "fala" in c else fala_da_cena(item, carro, marca, i, len(cenas))
        saida.append(item)
    return saida


def ajustar_duracoes(cenas, vozes):
    """A cena nunca é mais curta que a fala dela (+ respiro). `vozes`: {cena_id: dur_da_fala}. Devolve cópia com as durações finais."""
    out = []
    for c in cenas:
        c = dict(c)
        v = vozes.get(c["id"])
        if v:
            c["dur"] = round(max(v + 0.22, 1.3), 2)  # a cena dura o que a fala dura (sem esticar o vídeo além da voz)
        out.append(c)
    return out


def inicios(cenas):
    t, r = 0.0, []
    for c in cenas:
        r.append(round(t, 3))
        t += float(c["dur"])
    return r, round(t, 3)


def plano_de_efeitos(cenas, escolher):
    """Um efeito por virada de cena, variados: transição entre cenas, som de preço na cena do valor, ding no final.
    `escolher(categorias, n)` devolve n itens de biblioteca diferentes. Respeita o efeito escolhido em cada cena ('nenhum' desliga)."""
    ini, total = inicios(cenas)
    efs = []
    transicoes = escolher(("Transição",), max(len(cenas), 1))
    for k, c in enumerate(cenas):
        if c.get("efeito") == "nenhum" or c.get("corte"):  # cortes internos de uma fala não levam efeito: o ritmo vem da imagem
            continue
        if c.get("efeito"):
            efs.append({"id": c["efeito"], "t": max(ini[k] - 0.05, 0), "vol": 0.6})
            continue
        if "R$" in (c.get("destaque") or ""):
            alvo = escolher(("Preço",), 1)
            efs.append({"id": alvo[0]["id"], "t": ini[k] + 0.1, "vol": 0.55}) if alvo else None
        elif k > 0 and transicoes:
            efs.append({"id": transicoes[k % len(transicoes)]["id"], "t": max(ini[k] - 0.08, 0), "vol": 0.5})
        elif k == 0:
            alvo = escolher(("Impacto", "Subida"), 1)
            efs.append({"id": alvo[0]["id"], "t": 0.0, "vol": 0.45}) if alvo else None
    return efs


def dinamizar(cenas, pool, corte=(1.2, 1.8)):
    """Quebra cenas longas em planos curtos (como os Stories de loja que performam): a fala continua uma só, mas a imagem corta a cada ~1-2 s,
    alternando takes e trechos, com zoom de impacto em cortes alternados. `pool`: takes do carro [{'arquivo','dur'}] (caminhos relativos ao projeto).
    Só mexe em cenas de take com duração maior que o corte; a soma dos planos fecha com a duração da fala."""
    media = (corte[0] + corte[1]) / 2
    out, rodizio = [], 0
    for c in cenas:
        if c.get("tipo") != "take" or float(c["dur"]) < corte[1] * 1.45 or not pool:
            out.append(c)
            continue
        n = max(2, round(float(c["dur"]) / media))
        d = round(float(c["dur"]) / n, 2)
        for j in range(n):
            sub = dict(c)
            sub["dur"] = d
            if j:
                t = pool[(rodizio + j) % len(pool)]
                total = float(t.get("dur") or 0) or 4.0
                bons = t.get("inicios") or []  # visão (OpenCV): começos de trecho com imagem nítida, bem exposta e sem tranco
                ini = bons[(rodizio + j) % len(bons)] if bons else (j * 1.1) % max(total - d, 0.1)
                sub.update(parte_nome="", id=f"{c['id']}_{j}", arquivo=t["arquivo"], fala="", efeito="nenhum", corte=True, ini=round(min(max(ini, 0), max(total - d, 0)), 2))
            if c.get("palavras"):  # a legenda continua na linha do tempo da fala, mesmo cortando a imagem
                desloc = round(d * j, 3)
                sub["palavras"] = [[w, round(a - desloc, 3), round(b - desloc, 3)] for w, a, b in c["palavras"]]
            sub["zoom"] = ("in", "punch", "out")[j % 3]  # câmera: aproxima, soco de zoom que assenta, afasta
            if j:
                sub["anim"] = "nenhuma"  # o texto da cena já entrou no 1º plano: nos cortes seguintes ele não se repete:
                if c.get("destaque"):    # fica só uma etiqueta pequena com o destaque (o preço continua na tela)
                    sub["layout"] = "mini"
                else:
                    sub["sem_bloco"] = True
            sub["fade_ini"] = j == 0
            sub["fade_fim"] = j == n - 1
            out.append(sub)
        rodizio += n
    return out
