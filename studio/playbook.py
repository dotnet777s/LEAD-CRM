"""Playbook de conteúdo: o que a pesquisa de mercado indica + o que as métricas da própria loja provam.

Duas camadas:
  1. REGRAS/GANCHOS de partida (hipóteses vindas de guias de marketing; NÃO são dados medidos, e por isso o motor testa e aprende).
  2. Desempenho real das peças da loja (views, reações, conversas no WhatsApp): `pesos_por_ritmo` e `resumo` decidem o que repetir.
A pesquisa automática (`atualizar_pesquisa`) usa a busca do Gemini para renovar ganchos; precisa de cota (a chave gratuita costuma estourar).
"""
import json
import re
import time
import urllib.error
import urllib.request

REGRAS = [
    "Reels curtos (10 a 22 s) têm mais retenção; Stories de 10 a 18 s.",
    "Texto grande na tela nos 3 primeiros segundos e fala que reforça a mesma ideia (muita gente assiste sem som).",
    "Abrir com o carro e uma promessa específica (ano, câmbio, km) ou uma pergunta; preço nunca na primeira cena.",
    "Pessoa/rosto no começo do Reels aumenta a retenção (hipótese): grave o vendedor falando nos primeiros segundos.",
    "Formatos que se repetem nos guias do setor: POV, Top 3 motivos, 'o que você leva', bastidores da loja, entrega ao cliente.",
    "Stories com enquete/pergunta fazem o público interagir (sinal forte): uma dinâmica por Story, nunca duas.",
]
FONTES = [
    "https://propmark.com.br/digital/reels-ou-carrossel-qual-gera-mais-engajamento-no-instagram-em-2026/",
    "https://agenciagram.com.br/blog/reels-longos-vs-curtos-instagram-2026",
    "https://www.cloudpano.com/blog/top-5-templates-for-instagram-reels-for-car-dealerships-that-drive-lead-inquiries",
    "https://www.sendible.com/insights/creative-content-ideas-for-car-dealership-social-media",
    "https://verificarauto.com.br/vendedor-carros-influencer/",
]
CHAVES = ("mod", "ano", "cambio", "km")


def _arquivo(dados):
    return dados / "playbook.json"


def carregar(dados):
    try:
        return json.loads(_arquivo(dados).read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


def ganchos_validos(lista):
    """Só aceita modelos de abertura seguros: curtos, só com {mod} {ano} {cambio} {km}, sem preço e sem promessa de crédito."""
    ok = []
    for g in lista or []:
        g = str(g).strip()
        usados = set(re.findall(r"\{(\w+)\}", g))
        if not (12 <= len(g) <= 90) or not usados or not usados <= set(CHAVES):
            continue
        if re.search(r"r\$|reais|parcela|entrada|aprova|sem consulta|garantid|zero de entrada|\d+\s*x\b|impec|perfeit|ideal|perder|todo mundo|ningu[eé]m|melhor|barato|[uú]nic[oa]|imperd|corra|oportunidade", g, re.I):
            continue
        ok.append(g)
    return ok[:12]


def ganchos_extras(dados):
    return ganchos_validos(carregar(dados).get("ganchos"))


def pontuacao(d):
    """Valor de uma peça: conversa no WhatsApp pesa mais (é o que vende), depois reação (salvar/compartilhar/responder), depois visualização."""
    d = d or {}
    return int(d.get("views") or 0) + 25 * int(d.get("reacoes") or 0) + 150 * int(d.get("conversas") or 0)


def classificar_gancho(texto):
    """Tipo do gancho de uma fala de abertura (heurística em pt-BR, adaptada do Studio antigo)."""
    t = (texto or "").lower()
    if "?" in t:
        return "pergunta"
    if re.search(r"\bpov\b", t):
        return "pov"
    if re.search(r"\bcalma\b|\bn[aã]o acredit|\bsurpre", t):
        return "contraste"
    if re.search(r"acabou de chegar|novidade|chegou", t):
        return "novidade"
    if re.search(r"\b(tr[eê]s|\d+)\s+(coisas|motivos|raz[oõ]es|itens)", t):
        return "lista"
    if re.search(r"quer ver|antes de decidir|d[aá] uma olhada", t):
        return "convite"
    if re.search(r"tudo que voc[eê]", t):
        return "promessa"
    if re.search(r"\d", t):
        return "dado"
    return "convite"


def faixa_duracao(seg):
    seg = float(seg or 0)
    return "até 15 s" if seg <= 15 else "16 a 22 s" if seg <= 22 else "23 a 30 s" if seg <= 30 else "mais de 30 s"


def pesos_por_ritmo(pecas, minimo=2, campo="ritmo"):
    """{ritmo: pontuação média} só para ritmos com ao menos `minimo` peças medidas (menos que isso é ruído)."""
    soma, n = {}, {}
    for p in pecas:
        if p.get(campo) and p.get("desempenho"):
            soma[p[campo]] = soma.get(p[campo], 0) + pontuacao(p["desempenho"])
            n[p[campo]] = n.get(p[campo], 0) + 1
    return {r: soma[r] / n[r] for r in soma if n[r] >= minimo}


def direcao_da_peca(p):
    """O que o vídeo vendia (Venda completa, Tecnologia...). Só os Stories de venda têm direcionamento."""
    if p.get("tipo") == "oferta":
        d = str(p.get("sub") or "").partition("+")[0]
        return d or "completo"
    return "completo" if p.get("tipo") == "dinamica" else ""


def por_direcao(pecas):
    """{direcionamento: {pecas, media, views, conversas}} das peças com resultado anotado."""
    g = {}
    for p in pecas:
        d, r = direcao_da_peca(p), p.get("desempenho")
        if d and r:
            g.setdefault(d, []).append(r)
    return {d: {"pecas": len(v), "media": round(sum(pontuacao(x) for x in v) / len(v)), "views": round(sum(int(x.get("views") or 0) for x in v) / len(v)),
                "conversas": sum(int(x.get("conversas") or 0) for x in v)} for d, v in g.items()}


def melhor_direcao(pecas, minimo=2):
    """O direcionamento que mais rende. Só decide quando há ao menos dois comparáveis (cada um com `minimo` vídeos medidos)."""
    validos = {d: v for d, v in por_direcao(pecas).items() if v["pecas"] >= minimo}
    return max(validos, key=lambda d: validos[d]["media"]) if len(validos) >= 2 else ""


def resumo(pecas):
    """O que está funcionando: ranking de ritmos e de tipos de vídeo, com a quantidade de peças medidas."""
    medidas = [p for p in pecas if p.get("desempenho")]

    def rank(campo):
        g = {}
        for p in medidas:
            if p.get(campo):
                g.setdefault(p[campo], []).append(pontuacao(p["desempenho"]))
        return sorted(({"nome": k, "media": round(sum(v) / len(v)), "pecas": len(v)} for k, v in g.items()), key=lambda x: -x["media"])
    for x in medidas:  # faixa de duração do vídeo medido
        x["faixa"] = faixa_duracao(x.get("dur"))
    return {"medidas": len(medidas), "ritmos": rank("ritmo"), "tipos": rank("tipo"),
            "direcoes": sorted(({"nome": d, **v} for d, v in por_direcao(pecas).items()), key=lambda x: -x["media"]), "ganchos": rank("gancho_tipo"), "duracoes": rank("faixa"),
            "falta": max(0, 6 - len(medidas))}  # com menos de ~6 peças medidas o ranking ainda é só palpite


def atualizar_pesquisa(dados, chave, modelos):
    """Pesquisa na web (Gemini com busca do Google) o que está funcionando em vídeos de lojas de carros no Brasil e guarda os ganchos novos.
    Levanta RuntimeError com o motivo (cota, rede) se não conseguir: o app segue com o playbook de partida."""
    pedido = ("Pesquise na web, para o Brasil, os ganchos de abertura que mais funcionam em Reels e Stories de lojas de carros usados (Instagram/TikTok). "
              "Responda SOMENTE um JSON: {\"ganchos\": [\"...\"], \"tendencias\": [\"...\"]}. Cada gancho é uma frase falada curta (até 80 letras) em português, "
              "usando apenas os campos {mod} (modelo), {ano} e {cambio}; sem quilometragem, sem preço, sem parcela, sem promessa de crédito. 8 ganchos e 5 tendências.")
    try:
        import coletores
        reais = coletores.exemplos_para_pesquisa()
    except Exception:  # noqa: BLE001
        reais = ""
    if reais:  # dados reais coletados com o Playwright: o modelo aprende o padrão, não copia
        pedido += "\n\nEXEMPLOS REAIS COLETADOS AGORA (use só para entender o padrão do que performa; nunca copie):\n" + reais
    ultimo = "sem resposta"
    # 1ª rodada com a busca do Google (precisa de conta com cobrança ativada); 2ª sem busca (só o conhecimento do modelo, marcado como tal)
    for m, com_busca in [(m, True) for m in modelos] + [(m, False) for m in modelos]:
        corpo = json.dumps({"contents": [{"parts": [{"text": pedido}]}], **({"tools": [{"google_search": {}}]} if com_busca else {})}).encode()
        req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={chave}", corpo, {"Content-Type": "application/json"})
        try:
            r = json.load(urllib.request.urlopen(req, timeout=90))
            cand = r["candidates"][0]
            texto = "".join(p.get("text", "") for p in cand["content"]["parts"])
            achado = re.search(r"\{.*\}", texto, re.S)
            dado = json.loads(achado.group(0))
            fontes = [c.get("web", {}).get("uri") for c in cand.get("groundingMetadata", {}).get("groundingChunks", [])]
            novo = {"atualizado": time.time(), "modelo": m, "com_busca_web": com_busca, "ganchos": ganchos_validos(dado.get("ganchos")),
                    "tendencias": [str(t)[:160] for t in (dado.get("tendencias") or [])][:8], "fontes": [f for f in fontes if f][:10]}
            _arquivo(dados).write_text(json.dumps(novo, ensure_ascii=False, indent=1), encoding="utf8")
            return novo
        except urllib.error.HTTPError as e:
            ultimo = "cota da IA esgotada (429)" if e.code == 429 else f"erro {e.code}"
        except Exception as e:  # noqa: BLE001
            ultimo = f"{type(e).__name__}: {str(e)[:100]}"
    raise RuntimeError(f"Não consegui pesquisar agora: {ultimo}.")
