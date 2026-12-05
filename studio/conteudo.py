"""Motor de conteúdo da loja: ideias de Stories (oferta, curiosidade, vitrine…), roteiro de gravação de Reels, edição automática
a partir dos takes e o cronograma semanal. Tudo feito só com dados reais do carro (nada inventado) e seguindo as regras da loja:
preço nunca na primeira cena, CTA sempre para o WhatsApp, nada de promessa de crédito.

Funções puras (sem Flask, sem rede): recebem dicionários/listas e devolvem dicionários/listas. O app.py liga isso ao disco e à fila.
"""
import datetime as dt
import random
import re
import unicodedata

# ---------------------------------------------------------------- texto
HASHTAGS = "#seminovos #carrosusados #olinda #recife #pernambuco #topcarveiculos"


def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s or "")) if unicodedata.category(c) != "Mn").lower()


def bonito(s):
    s = str(s or "").strip()
    return s.title() if s.isupper() else s


def nome_carro(c, versao=False):
    return bonito(" ".join(x for x in (c.get("marca"), c.get("modelo"), c.get("versao") if versao else "", c.get("ano")) if x))


def modelo_ano(c):
    return bonito(" ".join(x for x in (c.get("modelo"), c.get("ano")) if x))


def km_txt(c):
    """REGRA DA LOJA: a quilometragem nunca aparece nem é falada nos vídeos. Fica aqui para que nenhum formato a use por engano."""
    return ""


def preco_txt(c):
    p = str(c.get("preco") or "").strip()
    return f"R$ {p}" if p else ""


def fatos(c):
    return " · ".join(x for x in (bonito(c.get("cambio")), km_txt(c), bonito(c.get("cor"))) if x)


def zap_txt(marca):
    n = re.sub(r"\D", "", str(marca.get("whatsapp") or ""))
    if len(n) == 11:
        return f"({n[:2]}) {n[2:7]}-{n[7:]}"
    return n


def item_falado(item):
    """'Ar digital' → 'ar digital', mas 'Android Auto' e 'Apple CarPlay' mantêm as maiúsculas (nomes próprios)."""
    item = str(item).strip()
    return item if any(ch.isupper() for ch in item[1:]) else item[:1].lower() + item[1:]


def cor_falada(carro):
    """'Branco' → 'branca': a fala diz 'na cor branca' (cor é feminino)."""
    c = bonito(carro.get("cor")).lower()
    return re.sub(r"\b(\w+?)o\b", lambda m: m.group(1) + "a", c) if c.endswith("o") else c


def difs(c):
    return [x.strip() for x in re.split(r"[\n;]", str(c.get("diferenciais") or "")) if x.strip()]


def condicao(marca, i=0):
    cs = marca.get("condicoes_loja") or []
    return cs[i] if len(cs) > i else ""


# VIAS de pagamento: três facilidades reais da loja. Cada vídeo fala de UMA só (em rodízio); cada uma também pode ser a dinâmica do vídeo.
VIAS = {"financia": "financ", "entrada": "cart", "troca": "troca"}   # dinâmica → trecho que a identifica nas condições da marca


def vias_da_loja(marca):
    """{via: texto da tela} com o que está cadastrado nas condições da marca."""
    cs = [str(x) for x in marca.get("condicoes_loja") or []]
    achadas = {via: next((c for c in cs if marca_ in sem_acento(c).lower()), "") for via, marca_ in VIAS.items()}
    return {k: v for k, v in achadas.items() if v}


def via_da_vez(marca, variante=0):
    """A facilidade deste vídeo (o mesmo vídeo sempre sorteia a mesma). Sem via cadastrada, a primeira condição."""
    vias = list(vias_da_loja(marca).values())
    return random.Random(f"{variante}|via").choice(vias) if vias else condicao(marca)


def via_falada(texto):
    """'Entrada no cartão em até 21x' → frase para o locutor."""
    n = re.search(r"(\d+)\s*(?:x|vezes|meses)", str(texto))
    base = sem_acento(str(texto)).lower()
    if "financ" in base and n:
        return f"Financiamos em até {n.group(1)} meses."
    if "cart" in base and n:
        return f"Parcelamos sua entrada no cartão em até {n.group(1)} vezes."
    return str(texto).rstrip(".") + "." if texto else ""


def cta(marca):
    return {"destaque": marca.get("cta") or "Chama no WhatsApp", "detalhe": zap_txt(marca)}


# ---------------------------------------------------------------- curiosidades (o que cada equipamento faz — verdade geral, sem exagero)
CURIOSIDADES = [
    (("camera de re", "câmera de ré"), "Câmera de ré", "Ajuda nas manobras e na hora de estacionar."),
    (("start stop", "start-stop"), "Start-Stop", "Desliga o motor nas paradas para economizar combustível."),
    (("controle de tracao", "controle de tração"), "Controle de tração", "Ajuda a manter o carro firme em piso molhado."),
    (("piloto automatico", "controle de velocidade"), "Piloto automático", "Mantém a velocidade na estrada: mais conforto na viagem."),
    (("chave presencial",), "Chave presencial", "Abre e liga o carro sem tirar a chave do bolso."),
    (("apple carplay", "android auto"), "Apple CarPlay / Android Auto", "Espelha o celular na tela: mapas, música e chamadas."),
    (("freios abs", "abs"), "Freios ABS", "Evita o travamento das rodas na frenagem forte."),
    (("airbag",), "Airbags", "Proteção extra para quem está na frente."),
    (("bancos de couro",), "Bancos de couro", "Mais acabamento e mais fácil de limpar."),
    (("rodas de liga",), "Rodas de liga leve", "Mais leves e com visual mais esportivo."),
    (("ar condicionado digital", "ar-condicionado digital", "climatizador"), "Ar digital", "Você escolhe a temperatura exata e ele mantém."),
    (("teto solar",), "Teto solar", "Mais luz e ar dentro do carro quando você quiser."),
    (("sensor de estacionamento", "sensor de re"), "Sensor de estacionamento", "Avisa a distância dos obstáculos ao manobrar."),
    (("farol de led", "luz diurna", "drl"), "Faróis de LED", "Iluminam melhor e deixam o visual mais moderno."),
    (("multimidia", "multimídia", "central multim"), "Central multimídia", "Música, GPS e celular na tela do painel."),
    (("bluetooth",), "Bluetooth", "Atende chamadas e toca música sem fio."),
    (("direcao eletrica", "direção elétrica", "direcao hidraulica"), "Direção leve", "Facilita as manobras e o dia a dia na cidade."),
    (("retrovisores eletricos", "retrovisores elétricos"), "Retrovisores elétricos", "Ajuste do retrovisor sem sair do banco."),
    (("vidros eletricos", "vidros elétricos"), "Vidros elétricos", "Praticidade nos quatro cantos do carro."),
    (("alarme",), "Alarme", "Mais tranquilidade quando o carro fica estacionado."),
    (("banco do motorista com ajuste de altura",), "Ajuste de altura do banco", "Posição de dirigir certa para cada pessoa."),
    (("volante com regulagem",), "Volante regulável", "Encontre a posição ideal para dirigir."),
    (("turbo",), "Motor turbo", "Mais força nas retomadas com consumo equilibrado."),
]


def curiosidades_do_carro(c, extras=()):
    """Itens do próprio carro (cadastro + ficha da versão) que têm uma explicação útil. Devolve [(titulo, explicacao, item)]."""
    itens = difs(c) + [str(x) for x in extras] + [c.get("versao") or ""]
    achados, vistos = [], set()
    for item in itens:
        base = sem_acento(item)
        for chaves, titulo, texto in CURIOSIDADES:
            if titulo in vistos:
                continue
            if any(sem_acento(k) in base for k in chaves):
                achados.append((titulo, texto, item))
                vistos.add(titulo)
    return achados


# ---------------------------------------------------------------- classificação dos takes
CATEGORIAS = {
    "frente": "Por fora", "lateral": "Por fora", "traseira": "Traseira", "roda": "Detalhe", "bancos": "Conforto",
    "painel": "Tecnologia", "interior": "Por dentro", "porta_malas": "Espaço", "motor": "Motor", "geral": "",
}
ORDEM_TOUR = ["frente", "lateral", "roda", "traseira", "bancos", "interior", "painel", "porta_malas", "motor", "geral"]
PALAVRAS = [
    ("porta_malas", ("porta-malas", "porta malas", "bagageiro", "mala")),
    ("motor", ("motor", "cofre")),
    ("roda", ("roda", "pneu", "calota")),
    ("painel", ("painel", "volante", "multim", "central", "cockpit", "console", "tela", "instrumentos")),
    ("bancos", ("banco", "couro", "estofad", "assento")),
    ("interior", ("interior", "interno", "cabine", "por dentro")),
    ("traseira", ("traseira", "traseiro", "lanterna", "parte de tras")),
    ("frente", ("dianteira", "frente", "frontal", "farol", "grade", "capo")),
    ("lateral", ("lateral", "perfil", "porta", "exterior")),
]


def categoria_take(take):
    """Em qual parte do carro o take foca (pela análise da IA: plano e descrição do melhor trecho)."""
    a = take.get("analise") or {}
    segs = a.get("segmentos") or []
    melhor = max(segs, key=lambda s: float(s.get("nota") or 0), default={})
    texto = sem_acento(" ".join([str(melhor.get("plano", "")), str(melhor.get("descricao", "")), str(a.get("resumo", ""))]))
    for cat, chaves in PALAVRAS:
        if any(k in texto for k in chaves):
            return cat
    return "geral"


def melhor_trecho(take, dur_max=3.2, dur_min=1.0):
    """(início, duração) do melhor trecho do take: o segmento de maior nota, limitado ao tamanho do arquivo."""
    total = float(take.get("dur") or 0) or 4.0
    segs = (take.get("analise") or {}).get("segmentos") or []
    s = max(segs, key=lambda x: (float(x.get("nota") or 0), -float(x.get("inicio") or 0)), default=None)
    ini = float(s.get("inicio") or 0) if s else min(0.3, total * 0.1)
    fim = float(s.get("fim") or (ini + dur_max)) if s else total
    dur = min(dur_max, max(fim - ini, dur_min), max(total - ini, 0.5))
    if ini + dur > total:
        ini = max(total - dur, 0)
    return round(ini, 2), round(max(dur, 0.5), 2)


# ---------------------------------------------------------------- cenas dos vídeos (o produtor renderiza)
def cena_foto(foto, dur=3.0, **txt):
    return {"tipo": "foto", "arquivo": foto, "dur": dur, **txt}


DINAMICAS = {
    "voce_ficaria": "Você ficaria com ele? (enquete)",
    "item": "Qual item você mais gosta? (enquete)",
    "preco": "Quanto você acha que custa? (quiz)",
    "caixinha": "Pergunte o que quiser (caixinha)",
    "adivinhe": "Que parte do carro é essa? (quiz)",
    "lado": "Por fora ou por dentro? (enquete)",
    "nota": "Que nota você dá? (controle de emoji)",
    "tem": "Tem ou não tem? (quiz)",
    "troca": "Tem carro ou moto pra troca? (enquete)",
    "entrada": "Quer parcelar a entrada? (enquete)",
    "financia": "Quer financiar? (enquete)",
}
PARTES = {"frente": "Frente", "lateral": "Lateral", "traseira": "Traseira", "roda": "Roda", "bancos": "Bancos", "painel": "Painel", "interior": "Interior",
          "porta_malas": "Porta-malas", "motor": "Motor"}
FORA, DENTRO = ("frente", "lateral", "traseira", "roda"), ("bancos", "painel", "interior")


def partes_do_item(item):
    """Que parte do carro mostrar quando a fala cita um equipamento (a imagem acompanha o que está sendo dito)."""
    t = (item or "").lower()
    if re.search(r"multim|android|carplay|tela|usb|bluetooth|\bsom\b|ar[- ]?cond|digital|volante|banco|couro|painel|c[aâ]mbio|dire[cç][aã]o|vidro|trava|piloto|computador|central", t):
        return ("painel", "interior", "bancos")
    if re.search(r"\broda|\bpneu|\bliga\b|\baro\b", t):
        return ("roda", "lateral")
    if re.search(r"farol|led|xen[oô]n|milha|drl", t):
        return ("frente", "lateral")
    if re.search(r"sensor|c[aâ]mera|r[eé]\b|traseir|estacion|porta[- ]?malas", t):
        return ("traseira", "porta_malas")
    return ("lateral", "frente", "traseira")


def _take_da(takes, cats):
    """Melhor take (pela nota da IA) cuja parte do carro está em `cats`; None se não houver."""
    c = [t for t in takes if categoria_take(t) in cats]
    return max(c, key=lambda t: float((t.get("analise") or {}).get("qualidade_geral") or 0)) if c else None


def dinamica(carro, marca, sub="voce_ficaria", takes=()):
    """Dinâmica de Story: a pergunta que aparece no vídeo e o adesivo (enquete, quiz, caixinha, nota) que a equipe coloca ao postar.
    Só usa dados reais do carro; sem dado suficiente para a dinâmica pedida, cai na enquete simples."""
    mod = modelo_ano(carro)
    d = difs(carro)
    if sub in VIAS and sub in vias_da_loja(marca):
        pergunta, opcoes = {"troca": ("Tem carro ou moto pra dar na troca?", ["Tenho!", "Ainda não"]),
                            "entrada": ("Quer parcelar a entrada no cartão?", ["Quero!", "Agora não"]),
                            "financia": (f"Quer financiar esse {bonito(carro.get('modelo'))}?", ["Quero!", "Pago à vista"])}[sub]
        return {"sub": sub, "pergunta": pergunta, "sticker": {"tipo": "Enquete", "opcoes": opcoes}, "via": vias_da_loja(marca)[sub]}
    if sub == "item" and len(d) >= 2:
        return {"sub": sub, "pergunta": f"Qual você mais gosta no {bonito(carro.get('modelo'))}?", "sticker": {"tipo": "Enquete", "opcoes": [d[0], d[1]]}, "itens": [d[0], d[1]]}
    if sub == "preco" and preco_txt(carro):
        n = int(re.sub(r"\D", "", str(carro.get("preco"))) or 0)
        opcoes = sorted({f"R$ {n:,}".replace(",", "."), f"R$ {round(n * 0.92 / 1000) * 1000:,}".replace(",", "."), f"R$ {round(n * 1.08 / 1000) * 1000:,}".replace(",", ".")})
        return {"sub": sub, "pergunta": f"Quanto você acha que custa esse {bonito(carro.get('modelo'))}?", "sticker": {"tipo": "Quiz", "opcoes": opcoes},
                "resposta": f"A resposta certa é {preco_txt(carro)}: conte no próximo Story."}
    if sub == "caixinha":
        return {"sub": sub, "pergunta": f"Dúvida sobre o {mod}? Pergunta aqui", "sticker": {"tipo": "Caixinha de perguntas", "opcoes": []}}
    if sub == "adivinhe" and takes:
        alvo = _take_da(takes, ("roda", "traseira"))   # o close misterioso abre o vídeo, então precisa ser de fora
        cat = categoria_take(alvo) if alvo else ""
        if cat in PARTES:
            outras = [PARTES[k] for k in ("painel", "roda", "bancos", "porta_malas", "traseira", "motor") if k != cat][:2]
            opcoes = [PARTES[cat]] + outras
            random_ordem = sorted(opcoes, key=lambda x: sem_acento(x))
            return {"sub": sub, "pergunta": "Que parte do carro é essa?", "sticker": {"tipo": "Quiz", "opcoes": random_ordem}, "resposta": f"É o(a) {PARTES[cat].lower()} do {mod}.", "parte": cat}
    if sub == "lado" and takes and _take_da(takes, FORA) and _take_da(takes, DENTRO):
        return {"sub": sub, "pergunta": f"No {bonito(carro.get('modelo'))}, o que mais te chama atenção?", "sticker": {"tipo": "Enquete", "opcoes": ["Por fora", "Por dentro"]}}
    if sub == "nota":
        return {"sub": sub, "pergunta": f"Que nota você dá pra esse {mod}?", "sticker": {"tipo": "Controle de emoji (nota)", "opcoes": []}}
    if sub == "tem" and d:
        item = d[(len(mod) + len(d)) % len(d)]
        return {"sub": sub, "pergunta": f"Será que o {bonito(carro.get('modelo'))} tem {item}?", "sticker": {"tipo": "Quiz", "opcoes": ["Tem sim", "Não tem"]}, "resposta": f"Tem sim: {item}.", "item": item}
    return {"sub": "voce_ficaria", "pergunta": f"Você ficaria com esse {mod}?", "sticker": {"tipo": "Enquete", "opcoes": ["Sim!", "Com certeza!"]}}


# DIRECIONAMENTO: o que o vídeo está vendendo. Todo Story segue a mesma espinha de venda (apresenta → destaques → confiança → preço → WhatsApp);
# o direcionamento escolhe o que ganha destaque e a dinâmica (opcional) é a camada de interação por cima.
# chave: (nome, o que faz, título de tela, itens que puxa para a frente, quantos itens precisa ter no carro)
DIRECOES = {
    "completo": ("Venda completa", "Os melhores itens do carro, a segurança e as condições.", "", (), 0),
    "tecnologia": ("Tecnologia", "Puxa a tela, a câmera, os sensores e o que conecta o celular.", "Tecnologia",
                   ("Multimídia com CarPlay e Android Auto", "Câmera de ré", "Sensor de estacionamento", "Chave presencial", "Piloto automático", "Ar digital", "Bluetooth", "Faróis de LED"), 2),
    "conforto": ("Conforto", "Para quem passa horas no carro: bancos, ar, direção e praticidade.", "Conforto",
                 ("Bancos de couro", "Ar digital", "Ar-condicionado", "Direção elétrica", "Direção leve", "Piloto automático", "Chave presencial", "Vidros elétricos", "Teto solar"), 2),
    "seguranca": ("Segurança", "Para a família: freios, airbags, câmera e sensores.", "Segurança",
                  ("Airbags", "Freios ABS", "Controle de tração", "Câmera de ré", "Sensor de estacionamento", "Alarme", "Faróis de LED"), 2),
    "visual": ("Visual", "O carro por fora: rodas, faróis, teto e cor.", "No visual", ("Teto solar", "Rodas de liga leve", "Faróis de LED"), 1),
    "condicoes": ("Condições", "Menos itens e mais facilidade: como pagar e levar.", "", (), 0),
    "chegou": ("Chegou agora", "Anuncia a novidade no pátio e apresenta o carro.", "", (), 0),
}


def _todos_os_itens(carro, extras=()):
    bons, basicos = itens_por_valor(carro, extras)
    nomes = {v[1]: v for v in VALOR}
    simples = [{"nome": n, "falado": nomes[n][2] if n in nomes else item_falado(n), "beneficio": "", "nota": nomes[n][4] if n in nomes else 3} for n in basicos]
    if any(x["nome"] == "Ar digital" for x in bons):   # quem tem ar digital não precisa anunciar "ar-condicionado" de novo
        simples = [x for x in simples if x["nome"] != "Ar-condicionado"]
    return bons, simples


def titulo_da_peca(tipo, sub=""):
    """Nome da peça nas telas: o direcionamento (e a dinâmica) dizem o que é o vídeo."""
    if tipo != "oferta":
        return TITULO_TIPO.get(tipo, tipo)
    direcao, din = partes_do_roteiro(tipo, sub)
    return DIRECOES[direcao][0] + (" com " + DINAMICAS[din].split(" (")[1].rstrip(")").split(" de ")[-1] if din else "")


def direcoes_do_carro(carro, marca, extras=()):
    """Só os direcionamentos que este carro sustenta com dados reais: [{chave, nome, desc, itens}]."""
    bons, simples = _todos_os_itens(carro, extras)
    tem = [x["nome"] for x in bons + simples]
    saida = []
    for chave, (nome, desc, _titulo, puxa, minimo) in DIRECOES.items():
        itens = [x for x in tem if x in puxa]
        if len(itens) < minimo or (chave == "condicoes" and not condicao(marca)):
            continue
        saida.append({"chave": chave, "nome": nome, "desc": desc, "itens": itens[:4]})
    return saida


def partes_do_roteiro(tipo, sub=""):
    """(direcionamento, dinâmica) da peça. Oferta guarda 'direção+dinâmica' no sub; a dinâmica antiga guarda só a dinâmica."""
    if tipo == "dinamica":
        return "completo", sub if sub in DINAMICAS else "voce_ficaria"
    d, _, din = str(sub or "").partition("+")
    return (d if d in DIRECOES else "completo"), (din if din in DINAMICAS else "")


# Catálogo de Stories para a tela "Criar story": (tipo, sub, ícone, nome, o que é, adesivo para colocar ao postar)
CATALOGO_STORIES = [
    ("dinamica", "voce_ficaria", "🗳", "Você ficaria com ele?", "Apresenta o carro em takes e termina numa enquete.", "Enquete"),
    ("dinamica", "adivinhe", "🔎", "Que parte do carro é essa?", "Close de um take misterioso: o público adivinha a parte.", "Quiz"),
    ("dinamica", "lado", "↔", "Por fora ou por dentro?", "Duelo: um take de fora contra um de dentro.", "Enquete"),
    ("dinamica", "item", "⚔", "Qual item você mais gosta?", "Dois equipamentos reais do carro, um contra o outro.", "Enquete"),
    ("dinamica", "tem", "❓", "Tem ou não tem?", "Pergunta sobre um equipamento da ficha; a resposta aparece no vídeo.", "Quiz"),
    ("dinamica", "preco", "💬", "Quanto você acha que custa?", "Palpite de preço, sem revelar antes da hora.", "Quiz"),
    ("dinamica", "nota", "⭐", "Que nota você dá?", "Cortes rápidos e o público dá nota ao carro.", "Controle de emoji"),
    ("dinamica", "caixinha", "📩", "Pergunte o que quiser", "Convite para tirar dúvidas direto no WhatsApp.", "Caixinha de perguntas"),
    ("dinamica", "troca", "🔁", "Carro ou moto na troca", "Pergunta se a pessoa tem carro ou moto para dar na troca.", "Enquete"),
    ("dinamica", "entrada", "💳", "Entrada no cartão", "Destaca a entrada parcelada no cartão.", "Enquete"),
    ("dinamica", "financia", "🏦", "Financiamento", "Destaca o financiamento e o prazo.", "Enquete"),
    ("motivos", "", "3️⃣", "3 motivos para levar", "Três motivos reais (itens do carro), um por cena.", ""),
    ("ficha", "", "📋", "Ficha rápida", "Ano, câmbio e cor, cada um em uma cena.", ""),
    ("curiosidade", "", "💡", "Você sabia?", "O que cada equipamento do carro faz, em linguagem simples.", ""),
    ("oferta", "", "💰", "Oferta rápida", "Apresenta, mostra o que tem e só então o preço.", ""),
]


# Ritmos de apresentação (o jeito de contar muda de vídeo para vídeo, como nos perfis de loja que performam):
#  relâmpago = cortes de ~1s e fala acelerada, staccato; vinheta = locutor de loja, cortes médios; consultor = conversa calma de vendedor de confiança;
#  premium = planos longos e voz elegante. `corte`: duração (min, máx) de cada plano dentro de uma fala; `tempo`: velocidade da voz.
RITMOS = {
    "relampago": {"nome": "Relâmpago", "corte": (0.9, 1.4), "tempo": 1.18, "voz": "animado", "variantes": (1, 6, 9, 11)},
    "vinheta": {"nome": "Vinheta de loja", "corte": (1.2, 1.8), "tempo": 1.10, "voz": "vinheta", "variantes": (0, 3, 12, 10)},
    "consultor": {"nome": "Consultor", "corte": (1.8, 2.6), "tempo": 1.04, "voz": "amigavel", "variantes": (2, 7, 8, 13)},
    "premium": {"nome": "Premium", "corte": (2.2, 3.2), "tempo": 1.0, "voz": "premium", "variantes": (4, 5, 10, 11)},
}
TIPO_RITMOS = {"oferta": ("vinheta", "relampago"), "vitrine": ("consultor", "premium"), "detalhes": ("consultor", "vinheta"), "movimento": ("premium", "relampago"),
               "motivos": ("relampago", "vinheta"), "ficha": ("consultor", "relampago"), "curiosidade": ("consultor", "premium"), "dinamica": ("relampago", "vinheta")}


# Tipo de gancho de cada abertura (a taxonomia do Studio antigo: o aprendizado mede qual tipo gera mais resultado)
VARIANTE_TIPO = {0: "dado", 1: "dado", 2: "pergunta", 3: "novidade", 4: "pergunta", 5: "pov", 6: "contraste", 7: "convite",
                 8: "pergunta", 9: "dado", 10: "promessa", 11: "novidade", 12: "pergunta", 13: "lista"}
GANCHOS_EXTRAS = []  # modelos de abertura vindos da pesquisa (playbook.json); o app preenche ao iniciar


# ---------------------------------------------------------------- itens do carro por VALOR (o vídeo fala dos que vendem, não do alarme)
# (palavras, nome na tela, como se fala, benefício curto, nota 1-10)
VALOR = [
    (("teto solar",), "Teto solar", "teto solar", "Mais luz e ar quando você quiser.", 10),
    (("bancos de couro", "banco de couro", "couro"), "Bancos de couro", "bancos de couro", "Mais acabamento e mais fácil de limpar.", 9),
    (("chave presencial", "partida sem chave", "start button"), "Chave presencial", "chave presencial", "Abre e liga sem tirar a chave do bolso.", 9),
    (("apple carplay", "android auto", "multimidia", "central multim"), "Multimídia com CarPlay e Android Auto", "multimídia com Android Auto e CarPlay", "Mapas, música e chamadas na tela.", 9),
    (("camera de re",), "Câmera de ré", "câmera de ré", "Manobra e estaciona sem sufoco.", 8),
    (("piloto automatico", "controle de velocidade"), "Piloto automático", "piloto automático", "Mais conforto na estrada.", 8),
    (("farol de led", "luz diurna", "drl", "farois de led"), "Faróis de LED", "faróis de LED", "Iluminam melhor e deixam o visual moderno.", 8),
    (("turbo",), "Motor turbo", "motor turbo", "Mais força nas retomadas.", 8),
    (("rodas de liga",), "Rodas de liga leve", "rodas de liga leve", "Visual mais esportivo.", 7),
    (("sensor de estacionamento", "sensor de re"), "Sensor de estacionamento", "sensor de estacionamento", "Avisa a distância dos obstáculos.", 7),
    (("ar condicionado digital", "climatizador"), "Ar digital", "ar digital", "Você escolhe a temperatura exata.", 7),
    (("controle de tracao", "controle de estabilidade"), "Controle de tração", "controle de tração", "Firmeza em piso molhado.", 6),
    (("start stop", "start-stop"), "Start-Stop", "start-stop", "Economiza nas paradas.", 5),
    (("airbag", "air bag"), "Airbags", "airbags", "Proteção extra pra quem vai na frente.", 5),
    (("freios abs", "abs"), "Freios ABS", "freios ABS", "Evita o travamento das rodas na frenagem forte.", 5),
    (("ar condicionado", "ar-condicionado"), "Ar-condicionado", "ar-condicionado", "Conforto no calor.", 4),
    (("bluetooth",), "Bluetooth", "bluetooth", "Atende chamadas sem fio.", 4),
    (("direcao eletrica",), "Direção elétrica", "direção elétrica", "", 3),
    (("direcao hidraulica", "direcao assistida"), "Direção leve", "direção leve", "", 3),
    (("retrovisores eletricos",), "Retrovisores elétricos", "retrovisores elétricos", "", 3),
    (("vidros eletricos",), "Vidros elétricos", "vidros elétricos", "", 2),
    (("travas eletricas", "trava eletrica"), "Travas elétricas", "travas elétricas", "", 2),
    (("alarme",), "Alarme", "alarme", "", 2),
]


def itens_por_valor(carro, extras=()):
    """(destaques, basicos): destaques = [{'nome','falado','beneficio','nota'}] do mais valioso ao menos; basicos = nomes dos itens simples (nota < 5).
    Junta o cadastro, a ficha da versão e o motor; nunca inventa: só o que está nos dados do carro."""
    fontes = difs(carro) + [str(x) for x in extras] + [str(carro.get("versao") or "")]
    achados = {}
    for item in fontes:
        base = sem_acento(item)
        melhor = None
        for chaves, nome, falado, benef, nota in VALOR:
            if any(re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", base) for k in chaves):
                if melhor is None or nota > melhor[4]:
                    melhor = (chaves, nome, falado, benef, nota)
        if melhor and melhor[1] not in achados:
            achados[melhor[1]] = {"nome": melhor[1], "falado": melhor[2], "beneficio": melhor[3], "nota": melhor[4]}
        elif not melhor and item.strip() and len(item.strip()) <= 40 and item.strip() not in achados and not re.search(r"\d\.\d", item):
            achados[item.strip()] = {"nome": bonito(item), "falado": item_falado(item), "beneficio": "", "nota": 3}
    todos = sorted(achados.values(), key=lambda x: -x["nota"])
    return [x for x in todos if x["nota"] >= 5], [x["nome"] for x in todos if x["nota"] < 5]


CONECTORES = ["Tem {x}.", "Vem com {x}.", "E olha: {x}.", "Ainda leva {x}.", "Pra completar: {x}.", "Traz {x}.", "Conta com {x}.", "Olha só: {x}.", "Também tem {x}."]


def fala_do_item(it, variante, i):
    """Fala de um item: conector sorteado (muda a cada item) + o benefício em frase curta."""
    ordem = list(CONECTORES)
    random.Random(f"{variante}|conectores").shuffle(ordem)  # uma ordem por vídeo; dentro dele nenhum conector repete
    fala = ordem[i % len(ordem)].format(x=it["falado"])
    if it.get("beneficio") and i in (0, 2):
        fala += " " + it["beneficio"]
    return fala


# ---------------------------------------------------------------- aberturas GERADAS (dezenas de jeitos × os dados reais do carro)
# (tipo de gancho, modelo). Campos: {mod} {ano} {cam} (câmbio) {cor}. Sem preço, sem km, sem promessa de crédito.
GERADOS = [
    ("pergunta", "Você já viu um {mod} {ano} assim de perto?"), ("pergunta", "Tá procurando {mod}? Então olha esse aqui."),
    ("pergunta", "E se o seu próximo carro fosse esse {mod}?"), ("pergunta", "Qual a primeira coisa que você olha num {mod}?"),
    ("pergunta", "Dá pra imaginar você nesse {mod} {ano}?"), ("pergunta", "Já pensou em dirigir esse {mod} {cam}?"),
    ("novidade", "Chegou na TopCar: {mod} {ano}."), ("novidade", "Acabou de entrar no pátio: {mod} {ano}."),
    ("novidade", "Novidade quentinha: {mod} {cor_m}."), ("novidade", "Olha quem chegou hoje: {mod} {ano}."),
    ("novidade", "Saiu do forno: {mod} {ano} na TopCar."),
    ("pov", "POV: você acabou de achar o {mod} {ano}."), ("pov", "POV: o {mod} {cor_m} que você queria chegou."),
    ("pov", "POV: hoje você sai de {mod}."), ("pov", "POV: sua semana com esse {mod} {ano}."),
    ("convite", "Vem conhecer esse {mod} {ano} de pertinho."), ("convite", "Passa aqui na TopCar e vê esse {mod}."),
    ("convite", "Bora dar uma volta nesse {mod} comigo?"), ("convite", "Me acompanha nesse tour pelo {mod} {ano}."),
    ("promessa", "Em poucos segundos você conhece esse {mod} inteiro."), ("promessa", "Vou te mostrar tudo que esse {mod} {ano} tem."),
    ("promessa", "Fica até o final e vê o que esse {mod} traz."), ("promessa", "Tudo que esse {mod} tem, sem enrolação."),
    ("dado", "{mod}, {ano}, {cam}, na cor {cor}."), ("dado", "Ficha rápida: {mod} {ano}, {cam}."),
    ("dado", "{ano}, {cam}, {cor_m}: esse é o {mod}."), ("dado", "{mod} {ano} {cam}. Olha o que ele tem."),
    ("contraste", "Calma: dá uma olhada nesse {mod} {ano}."), ("contraste", "Antes de passar, olha esse {mod}."),
    ("contraste", "Para tudo: {mod} {ano} na TopCar."), ("contraste", "Não rola o dedo: {mod} {cor_m}."),
    ("lista", "Três motivos pra você olhar esse {mod}."), ("lista", "Três coisas pra saber desse {mod} {ano}."),
    ("lista", "Cinco itens que esse {mod} traz."),
]
BASE_GERADOS = 200


def abertura_gerada(carro, variante):
    campos = {"mod": bonito(carro.get("modelo")), "ano": str(carro.get("ano") or ""), "cam": bonito(carro.get("cambio")).lower() if carro.get("cambio") else "",
              "cor": cor_falada(carro) if carro.get("cor") else "", "cor_m": bonito(carro.get("cor")).lower() if carro.get("cor") else ""}
    tipo, modelo = GERADOS[(variante - BASE_GERADOS) % len(GERADOS)]
    faltando = [k for k in campos if "{" + k + "}" in modelo and not campos[k]]
    if faltando:  # o modelo pede um dado que o carro não tem: cai no jeito mais simples
        return f"Olha esse {campos['mod']} {campos['ano']}.".replace("  ", " ")
    return " ".join(modelo.format(**campos).split())


def tipo_do_gancho(variante):
    if variante >= BASE_GERADOS:
        return GERADOS[(variante - BASE_GERADOS) % len(GERADOS)][0]
    return VARIANTE_TIPO.get(variante)


def ritmo_para(tipo, seed="", pesos=None, pesos_gancho=None):
    """(chave, ritmo, variante_da_abertura): varia sozinho por tipo e por peça, sem repetir sempre o mesmo jeito de falar.
    `pesos` ({ritmo: desempenho médio real}): em ~60% das peças repete o ritmo que mais rendeu; nas outras explora, para continuar aprendendo."""
    h = sum(ord(c) for c in f"{tipo}{seed}")
    opcoes = TIPO_RITMOS.get(tipo, ("vinheta", "relampago"))
    chave = opcoes[h % len(opcoes)]
    if pesos and h % 10 < 6:
        conhecidas = [o for o in RITMOS if o in pesos]
        if conhecidas:
            chave = max(conhecidas, key=lambda o: pesos[o])
    r = RITMOS[chave]
    variante = r["variantes"][(h // 2) % len(r["variantes"])]
    if pesos_gancho and (h // 5) % 10 < 6:  # na maioria das vezes, o tipo de gancho que mais rendeu; nas outras explora
        melhores = sorted((v for v in r["variantes"] if VARIANTE_TIPO.get(v) in pesos_gancho), key=lambda v: -pesos_gancho[VARIANTE_TIPO[v]])
        if melhores:
            variante = melhores[0]
    if (h // 13) % 10 < 7:  # a maioria das aberturas é GERADA (dezenas de modelos x dados do carro), escolhida pelo tipo de gancho que mais rendeu
        cands = list(range(BASE_GERADOS, BASE_GERADOS + len(GERADOS)))
        if pesos_gancho and (h // 5) % 10 < 6:
            ranque = sorted((t for t in {x[0] for x in GERADOS} if t in pesos_gancho), key=lambda t: -pesos_gancho[t])
            if ranque:
                cands = [v for v in cands if tipo_do_gancho(v) == ranque[0]] or cands
        variante = cands[(h // 17) % len(cands)]
    if GANCHOS_EXTRAS and (h // 3) % 5 == 0:  # de vez em quando usa um gancho novo da pesquisa
        variante = 100 + (h // 7) % len(GANCHOS_EXTRAS)
    return chave, r, variante


def _km_falado(carro):
    k = km_txt(carro)
    return k.replace(" km", " quilômetros") if k else ""


def abertura_falada(carro, variante=0):
    """Primeira fala de um Story: o carro e os dados reais (modelo, ano, câmbio; a quilometragem NUNCA entra: regra da loja). Curta, e com 5 jeitos diferentes de abrir."""
    mod = bonito(carro.get("modelo"))
    ano = str(carro.get("ano") or "")
    cam = bonito(carro.get("cambio")).lower() if carro.get("cambio") else ""
    km = _km_falado(carro)
    if variante >= BASE_GERADOS:
        return abertura_gerada(carro, variante)
    if variante >= 100 and GANCHOS_EXTRAS:  # gancho vindo da pesquisa de mercado (já validado: só {mod} {ano} {cambio} {km})
        try:
            return " ".join(GANCHOS_EXTRAS[(variante - 100) % len(GANCHOS_EXTRAS)].format(mod=mod, ano=ano, cambio=cam, km=km).split())
        except (KeyError, IndexError):
            variante = 0
    if variante == 8:  # pergunta
        return f"Você já viu um {mod} {ano}{' ' + cam if cam else ''} assim?".replace("  ", " ")
    if variante == 9:  # o dado primeiro
        return " ".join(x for x in (f"{mod} {ano}.", f"{cam.capitalize()}." if cam else "", "É esse aqui.") if x)
    if variante == 10:  # promessa
        return f"Tudo que você precisa saber sobre esse {mod}."
    if variante == 11:  # novidade
        return f"Novidade na loja: {mod} {ano}."
    if variante == 12:  # procura
        return f"Procurando {mod}? Olha esse {ano}."
    if variante == 13:  # lista
        return f"Três coisas pra saber desse {mod} {ano}."
    if variante == 5:  # POV
        return f"POV: você achou o {mod} {ano} que estava procurando.".replace("  ", " ")
    if variante == 6:  # freio: pede atenção antes de passar
        return f"Calma: dá uma olhada nesse {mod} {ano}."
    if variante == 7:  # pede para ver antes de decidir
        return f"Antes de decidir, olha esse {mod} {ano}."
    if variante == 1:  # staccato
        return " ".join(x for x in (f"{mod}.", f"{ano}." if ano else "", f"{cam.capitalize()}." if cam else "", f"{km}." if km else "") if x)
    if variante == 2:  # pergunta do cliente
        return f"Procurando um {mod}{' ' + cam if cam else ''}? Chegou na TopCar."
    if variante == 3:  # novidade
        return f"Acabou de chegar: {mod} {ano}".strip() + (f", com {km}" if km else "") + "."
    if variante == 4:  # convite calmo
        return f"Quer ver esse {mod} {ano} de perto?".replace("  ", " ")
    return f"Olha esse {mod} {ano}".strip() + (f", {cam}" if cam else "") + (f", {km}" if km else "") + "."


def frases_de_fato(carro):
    """Frases curtas e verdadeiras sobre o carro (cada uma vira a fala de uma cena de transição)."""
    out = []
    if carro.get("cor"):
        out.append(f"Na cor {cor_falada(carro)}.")
    for d in difs(carro)[:6]:
        out.append(f"Tem {d.lower()}.")
    if carro.get("cambio"):
        out.append(f"Câmbio {bonito(carro['cambio']).lower()}.")
    return out


# Textos de tela e falas de apoio com mais de um jeito de dizer: cada vídeo sorteia (pela variante) para não repetir sempre o mesmo texto.
TEXTOS = {
    "equipado": ["Equipado", "O que ele tem", "Olha o que vem", "Tudo isso nele", "Itens que fazem diferença", "Tá completo", "Repara no conforto", "Recheado de item", "Vem com isso"],
    "preco": ["Oportunidade", "O valor", "Fica por", "Quanto custa?", "Preço de hoje", "Esse é o preço", "Bora ao valor", "Olha o valor", "Condição da semana"],
    "porfora": ["Por fora", "O visual", "Olha por fora", "Por fora é assim", "Que visual", "Pintura e lataria", "Bate o olho", "Esse porte"],
    "confira": ["Confira", "Repara nisso", "Detalhe", "Olha só", "Presta atenção", "Olha esse detalhe", "Vale o zoom", "Bem aqui"],
    "confianca": ["Compra tranquila", "Segurança na compra", "Pode confiar", "Procedência", "Sem susto", "Tudo conferido", "Compra segura", "Carro conferido"],
    "agora": ["Agora é com você", "Sua vez", "Bora votar?", "Qual sua opinião?", "Me conta aí", "Qual você escolhe?"],
    "motivo": ["Motivo {i} de {n}", "{i}º motivo", "Razão {i}", "Número {i}", "Ponto {i}", "Mais um: {i}"],
}
# Garantias que a loja confirmou (as mesmas dos selos do site). Nada além disso entra no vídeo.
CONFIANCA = [
    ("Garantia de 90 dias", "Todo carro com garantia de 90 dias."),
    ("Vistoria cautelar", "Vistoria cautelar com laudo aprovado."),
    ("Revisado por completo", "Carro revisado e com garantia de 90 dias."),
    ("Laudo aprovado", "Vistoria cautelar aprovada e garantia de 90 dias."),
]
CHAMADAS = ["Chama no WhatsApp da TopCar!", "Quer ver de perto? Chama no WhatsApp!", "Vem conhecer. Chama no WhatsApp!", "Agenda sua visita pelo WhatsApp!"]


def construir_cenas(tipo, carro, marca, fotos, takes, extras=(), sub="", variante=0, abertura=None, chamada=None):
    """Lista de cenas para o produtor. Stories usam SÓ os takes (sem foto parada) e cada cena já traz a fala da narração (`fala`).
    `takes`: dicts com 'arquivo' (caminho), 'dur', 'analise'. `fotos` só entra se não houver nenhum take (não é o fluxo normal).
    Regra da loja: o preço só aparece depois de apresentar o carro (nunca na 1ª cena)."""
    if not fotos and not takes:
        raise ValueError("Este carro não tem takes para o vídeo. Grave e envie os takes primeiro.")
    nome = nome_carro(carro)
    ft = fatos(carro)
    fim_txt = cta(marca)
    mod = modelo_ano(carro)
    ordem = sorted(takes, key=lambda t: ORDEM_TOUR.index(categoria_take(t)) if categoria_take(t) in ORDEM_TOUR else 99)
    cont = {"i": 0}
    fatos_f = iter(frases_de_fato(carro))
    cta_fala = CHAMADAS[variante % len(CHAMADAS)] if variante < 100 else CHAMADAS[0]
    if chamada:  # chamada final escrita pelo Gemini para este vídeo (abordagem.py)
        cta_fala = chamada

    estado_t = {}

    def T(chave, **f):
        """Texto de tela sorteado (pela variante) de um pool: o mesmo carro não sai sempre com os mesmos títulos."""
        opts = TEXTOS[chave]
        usados = estado_t.setdefault(chave, [])
        livres = [o for o in opts if o not in usados] or opts  # dentro do mesmo vídeo nenhum título se repete
        escolhido = random.Random(f"{variante}|{chave}|{len(usados)}").choice(livres)
        usados.append(escolhido)
        return escolhido.format(**f)

    def conf():
        return CONFIANCA[variante % len(CONFIANCA)]

    def vis(dur, **txt):
        """Próxima imagem do vídeo: take (melhor trecho) em rodízio; foto só se não existir nenhum take."""
        if ordem:
            t = ordem[cont["i"] % len(ordem)]
            cont["i"] += 1
            ini, d = melhor_trecho(t, dur)
            return {"tipo": "take", "arquivo": t["arquivo"], "ini": ini, "dur": d, "parte_nome": PARTES.get(categoria_take(t), ""), **txt}
        f = fotos[cont["i"] % len(fotos)]
        cont["i"] += 1
        return cena_foto(f, dur, **txt)

    def fecho(dur=2.6):
        return vis(dur, fala=cta_fala, **fim_txt)

    neutras = iter(["Olha só esse detalhe.", "Mais um ângulo dele.", "Vem ver de perto.", "Repara nesse lado."])

    def fato():
        """Próxima frase verdadeira sobre o carro; se os fatos acabarem, uma frase neutra (nunca deixa a cena sem fala)."""
        return next(fatos_f, "") or next(neutras, "Olha só.")

    if tipo == "reels":
        return cenas_reels(carro, marca, fotos, takes)

    def take_de(cats, dur, **txt):
        """Cena com o melhor take das partes pedidas (cai em qualquer take se não houver)."""
        t = _take_da(takes, cats)
        if not t:
            return vis(dur, **txt)
        ini, d = melhor_trecho(t, dur)
        return {"tipo": "take", "arquivo": t["arquivo"], "ini": ini, "dur": d, "parte_nome": PARTES.get(categoria_take(t), ""), **txt}

    abre = abertura or abertura_falada(carro, variante)
    cenas = []
    if tipo == "movimento" and takes:
        cenas.append(vis(2.4, titulo=nome, detalhe=ft, fala=abre))
        melhores = sorted(range(len(takes)), key=lambda i: -float((takes[i].get("analise") or {}).get("qualidade_geral") or 0))[:4]
        for i in sorted(melhores):
            t = takes[i]
            ini, dur = melhor_trecho(t, 2.6)
            cenas.append({"tipo": "take", "arquivo": t["arquivo"], "ini": ini, "dur": dur, "titulo": CATEGORIAS.get(categoria_take(t), "") or T("confira"), "detalhe": "", "fala": fato()})
        c_t, c_f = conf()
        cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=c_f))
        if preco_txt(carro):
            cenas.append(vis(2.8, titulo=T("preco"), destaque=preco_txt(carro), detalhe=via_da_vez(marca, variante), fala=f"Sai por {valor_extenso(preco_txt(carro))}."))
        cenas.append(fecho())
        return cenas
    if tipo == "motivos":  # 3 motivos reais (itens da ficha), um por cena
        dest_m = [x["nome"] for x in itens_por_valor(carro, extras)[0]]
        motivos = (dest_m + [bonito(carro["cambio"])] if carro.get("cambio") else dest_m)[:3]
        if len(motivos) < 2:
            motivos = [x for x in (km_txt(carro), bonito(carro.get("cor")), bonito(carro.get("cambio"))) if x][:3]
        cenas.append(vis(2.6, titulo=nome, detalhe=f"{len(motivos)} motivos para levar", fala=f"{len(motivos)} motivos para você levar esse {bonito(carro.get('modelo'))}."))
        for i, m in enumerate(motivos, 1):
            cenas.append(take_de(partes_do_item(m), 2.8, titulo=T("motivo", i=i, n=len(motivos)), destaque=m, fala=f"Motivo {i}: {m}."))
        c_t, c_f = conf()
        cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=f"E tem mais: {c_f[0].lower() + c_f[1:]}"))
        cenas.append(fecho())
        return cenas
    if tipo == "ficha":  # dados reais do cadastro, um por cena
        dados = [("Ano", str(carro.get("ano") or ""), f"Ano {carro.get('ano')}."), ("Quilometragem", km_txt(carro), f"{_km_falado(carro)} rodados."),
                 ("Câmbio", bonito(carro.get("cambio")), f"Câmbio {bonito(carro.get('cambio')).lower()}."), ("Cor", bonito(carro.get("cor")), f"Na cor {cor_falada(carro)}.")]
        cenas.append(vis(2.4, titulo=nome, fala=abre))
        for rot, val, fala in [x for x in dados if x[1]][:4]:
            cenas.append(vis(2.2, titulo=rot, destaque=val, fala=fala))
        c_t, c_f = conf()
        cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=c_f))
        cenas.append(fecho())
        return cenas
    if tipo == "curiosidade":
        cur = curiosidades_do_carro(carro, extras)[:3]
        cenas.append(vis(2.6, titulo="Você sabia?", destaque=mod, fala=f"Você sabia? O {mod} tem coisas que você precisa conhecer."))
        for titulo, texto, _item in cur:
            cenas.append(vis(3.2, titulo=f"{mod} tem", destaque=titulo, detalhe=texto, fala=f"{titulo}. {str(texto).split(chr(46))[0][:90]}."))
        if not cur:
            cenas.append(vis(3.0, titulo=T("confira"), detalhe=ft, fala=abre))
        cenas.append(fecho())
        return cenas
    if tipo == "detalhes":
        dest_, basic_ = itens_por_valor(carro, extras)
        cenas.append(vis(2.8, titulo=nome, detalhe="O que você leva:", fala=abre))
        for i, it in enumerate(dest_[:5]):
            cenas.append(take_de(partes_do_item(it["nome"]), 2.6, titulo=T("equipado"), destaque=it["nome"], fala=fala_do_item(it, variante, i)))
        if not dest_ and carro.get("cambio"):
            cenas.append(vis(2.6, titulo=T("equipado"), destaque=bonito(carro["cambio"]), fala=f"Câmbio {bonito(carro['cambio']).lower()}."))
        if basic_:
            cenas.append(vis(2.8, titulo="E tem mais", destaque="O básico todo", detalhe=" · ".join(basic_[:3]), fala="E o básico todo: " + ", ".join(x.lower() for x in basic_[:3]) + "."))
        c_t, c_f = conf()
        cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=c_f))
        cenas.append(fecho())
        return cenas
    destaques, basicos = itens_por_valor(carro, extras)

    def frase_lista(nomes):
        baixos = [x[:1].lower() + x[1:] for x in nomes]
        return ", ".join(baixos[:-1]) + " e " + baixos[-1] if len(baixos) > 1 else "".join(baixos)

    def cenas_dos_itens(lista, n, titulo_1=""):
        """Uma cena para cada um dos `n` primeiros itens (com a imagem da parte do carro) e os demais juntos numa cena só."""
        for i, it in enumerate(lista[:n]):
            fala = CONECTORES[(variante + i) % len(CONECTORES)].format(x=it["falado"])   # sem explicar o benefício: o vídeo fica em ~25 s
            cenas.append(take_de(partes_do_item(it["nome"]), 2.4, titulo=titulo_1 if (i == 0 and titulo_1) else T("equipado"), destaque=it["nome"], fala=fala))
        sobra = [x["nome"] for x in lista[n:n + 3]]
        if len(sobra) >= 2:  # os itens menores entram juntos, numa passada só
            cenas.append(take_de(DENTRO, 2.6, titulo="E ainda tem", destaque="Mais itens", detalhe=" · ".join(sobra), fala="E ainda " + frase_lista(sobra) + "."))

    if tipo in ("oferta", "dinamica"):  # espinha de venda: apresenta, mostra o que tem, dá segurança, só então o preço e o WhatsApp
        direcao, din_sub = partes_do_roteiro(tipo, sub)
        din = dinamica(carro, marca, din_sub, takes) if din_sub else None
        din_sub = din["sub"] if din else ""
        _nome_d, _desc, titulo_d, puxa, _min = DIRECOES[direcao]
        bons, simples = _todos_os_itens(carro, extras)
        lista = [x for x in bons + simples if x["nome"] in puxa] + [x for x in bons if x["nome"] not in puxa] if puxa else list(bons)
        pergunta = din["pergunta"] if din else ""

        def P(dur, titulo, fala, cats=FORA):
            """Cena da dinâmica: a pergunta fica na tela do jeito que foi escrita."""
            return take_de(cats, dur, titulo=titulo, destaque=pergunta, fala=fala, pergunta=True, tela_manual=True)

        mod_curto = bonito(carro.get("modelo"))
        if direcao == "chegou" and not abertura:
            abre = f"Chegou na TopCar: {mod_curto} {carro.get('ano') or ''}!".replace(" !", "!")
        elif titulo_d and not abertura:
            abre = f"{mod_curto} {carro.get('ano') or ''}, pra quem quer {titulo_d.lower().replace('no visual', 'presença')}.".replace(" ,", ",")
        if din_sub == "adivinhe":  # close misterioso de fora, depois o carro inteiro
            cenas.append(take_de((din["parte"],), 3.0, titulo="Adivinhe", destaque=pergunta, fala=pergunta + " Responde no quiz!", pergunta=True, tela_manual=True, take_fixo=True))
        topo = "Chegou agora" if direcao == "chegou" else ""
        cenas.append(take_de(FORA, 3.0, titulo=topo or nome, detalhe=ft, fala=abre))
        if din_sub == "lado":
            cenas.append(take_de(DENTRO, 2.4, titulo="E por dentro", fala="E olha como é por dentro."))
        if din_sub == "tem":
            lista = [x for x in lista if x["nome"].lower() != din["item"].lower()]
            cenas.append(P(2.8, "Será?", pergunta + " Responde aí!"))
            cenas.append(take_de(partes_do_item(din["item"]), 2.4, titulo="Tem sim!", destaque=din["item"], fala=f"Tem sim! {din['item']}."))
        quantos = 2 if (din_sub or direcao == "condicoes") else 3
        if carro.get("cor") and (len(lista) < 3 or direcao == "visual") and not (abertura and cor_falada(carro).lower() in abertura.lower()):  # carro com poucos itens (ou foco no visual): a cor ganha cena
            cenas.append(take_de(FORA, 2.4, titulo=T("porfora"), detalhe=bonito(carro.get("cor")), fala=f"Na cor {cor_falada(carro)}."))
        cenas_dos_itens(lista, quantos, titulo_d)
        if din_sub == "item":
            a, b = din["itens"]
            cenas.append(P(3.0, "Escolha o seu", f"Qual você prefere: {a.lower()} ou {b.lower()}? Vota aí!", DENTRO))
        c_t, c_f = conf()
        cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=c_f))
        cond = via_da_vez(marca, variante)
        if din_sub in VIAS:   # a facilidade é a própria dinâmica: pergunta e responde, e o vídeo não repete outra
            resposta = {"troca": "Aceitamos! Vota aí!", "entrada": via_falada(din["via"]), "financia": via_falada(din["via"])}[din_sub]
            cenas.append(take_de(FORA, 3.4, titulo={"troca": "Na troca", "entrada": "Sua entrada", "financia": "Para financiar"}[din_sub], destaque=pergunta, detalhe=din["via"], fala=f"{pergunta} {resposta}", pergunta=True, tela_manual=True))
        elif direcao == "condicoes" and cond:
            cenas.append(vis(2.8, titulo="Como levar", destaque=cond, fala=via_falada(cond)))
        if din_sub == "preco":  # o valor não aparece: a resposta vem pelo WhatsApp ou no próximo Story
            cenas.append(P(3.0, "Dê o seu palpite", "Quanto você acha que custa? Dá o seu palpite!"))
        elif preco_txt(carro):
            cenas.append(vis(3.4, titulo=T("preco"), destaque=preco_txt(carro), detalhe="" if direcao == "condicoes" or din_sub in VIAS else cond, fala=f"Sai por {valor_extenso(preco_txt(carro))}."))
        if din_sub in ("voce_ficaria", "nota", "caixinha", "lado"):
            titulos = {"voce_ficaria": ("Responde aí", f"Você ficaria com esse {mod_curto}? Vota aí!"), "nota": ("Dá sua nota", "Que nota você dá, de zero a dez?"),
                       "caixinha": ("Fala comigo", "Ficou com alguma dúvida? Pergunta aqui!"), "lado": ("Fora ou dentro?", "Por fora ou por dentro? Vota aí!")}
            cenas.append(P(3.0, *titulos[din_sub]))
        cenas.append(fecho())
        return cenas
    # vitrine (padrão): sem preço, só apresentação
    cenas.append(vis(3.0, titulo=nome, detalhe=ft, fala=abre))
    cenas.append(take_de(FORA, 2.8, titulo=T("porfora"), detalhe=bonito(carro.get("cor")), fala=fato()))
    cenas_dos_itens(destaques, 4)
    c_t, c_f = conf()
    cenas.append(vis(2.8, titulo=T("confianca"), destaque=c_t, fala=c_f))
    cenas.append(fecho())
    return cenas


def valor_extenso(texto):
    """'R$ 91.990' → 'noventa e um mil novecentos e noventa reais' (a voz lê melhor por extenso)."""
    import edicao
    return edicao.valor_por_extenso(texto)


def cenas_reels(carro, marca, fotos, takes):
    """Reels de ~25–30 s só com os takes, na ordem de um tour (por fora → por dentro → tecnologia): abertura com dados do carro,
    o preço depois da apresentação e o fechamento para o WhatsApp."""
    if len(takes) < 3:
        raise ValueError("Para o Reels automático grave ao menos 3 takes (veja o roteiro de gravação do carro).")
    por_cat = {}
    for t in takes:
        por_cat.setdefault(categoria_take(t), []).append(t)
    escolhidos = []
    for cat in ORDEM_TOUR:  # um take (o melhor) de cada parte do carro, na ordem do tour
        if cat in por_cat:
            escolhidos.append((cat, max(por_cat[cat], key=lambda t: float((t.get("analise") or {}).get("qualidade_geral") or 0))))
    extras = [t for t in takes if all(t is not e[1] for e in escolhidos)]
    for t in sorted(extras, key=lambda t: -float((t.get("analise") or {}).get("qualidade_geral") or 0)):
        if len(escolhidos) >= 8:
            break
        escolhidos.append(("geral", t))
    escolhidos = escolhidos[:8]
    nome, ft = nome_carro(carro), fatos(carro)
    cenas = []
    for i, (cat, t) in enumerate(escolhidos):
        ini, dur = melhor_trecho(t, 3.2 if i else 3.6)
        c = {"tipo": "take", "arquivo": t["arquivo"], "ini": ini, "dur": dur, "titulo": "", "detalhe": ""}
        if i == 0:
            c.update(titulo=nome, detalhe=ft)
        else:
            c.update(titulo=CATEGORIAS.get(cat, ""))
        cenas.append(c)
    if preco_txt(carro) and len(cenas) >= 3:  # o preço entra depois de apresentar o carro, sobre o take do meio
        alvo = cenas[min(len(cenas) - 1, max(2, len(cenas) * 2 // 3))]
        alvo.update(titulo="Oportunidade", destaque=preco_txt(carro), detalhe=via_da_vez(marca, len(nome)))
    cenas.append(cena_foto(fotos[-1], 2.6, **cta(marca)) if fotos else {"tipo": "take", "arquivo": escolhidos[-1][1]["arquivo"], "ini": 0, "dur": 2.6, **cta(marca)})
    return cenas


# ---------------------------------------------------------------- legendas
def legenda(tipo, carro, marca, extras=(), sub="", variante=0):
    nome, ft = nome_carro(carro, versao=True), fatos(carro)
    zap = f"📲 {marca.get('cta') or 'Chama no WhatsApp'}" + (f": {zap_txt(marca)}" if zap_txt(marca) else "")
    if tipo == "curiosidade":
        cur = curiosidades_do_carro(carro, extras)[:3]
        linhas = [f"Você sabia? O {modelo_ano(carro)} da TopCar tem:"] + [f"✅ {t}: {x}" for t, x, _ in cur] + ["", nome + (f" · {ft}" if ft else "")]
    elif tipo == "oferta":
        direcao, din_sub = partes_do_roteiro(tipo, sub)
        puxa = DIRECOES[direcao][3]
        itens = [x["nome"] for g in _todos_os_itens(carro, extras) for x in g if x["nome"] in puxa][:4]
        valor = f"💰 {preco_txt(carro)}" if preco_txt(carro) and din_sub != "preco" else ""
        pergunta = dinamica(carro, marca, din_sub)["pergunta"] if din_sub in ("voce_ficaria", "nota", "caixinha", "preco", *VIAS) else ""
        linhas = [pergunta, f"{nome}", ft, ""] + [f"✅ {x}" for x in itens] + ["", valor, vias_da_loja(marca).get(din_sub) or via_da_vez(marca, variante)]
    elif tipo == "reels":
        linhas = [f"Tour completo: {nome}", ft, "", f"Preço e condições no vídeo. {via_da_vez(marca, variante)}".strip()]
    elif tipo == "dinamica":
        linhas = [dinamica(carro, marca, sub)["pergunta"], "", nome + (f" · {ft}" if ft else "")]
    elif tipo == "motivos":
        linhas = [f"{nome}: motivos para levar", ft, ""] + [f"✅ {x}" for x in difs(carro)[:3]]
    else:
        linhas = [nome, ft, "", " · ".join(difs(carro)[:4])]
    linhas += ["", zap, "", HASHTAGS]
    out, vazio = [], False
    for l in linhas:  # sem linhas em branco repetidas
        if not str(l).strip():
            if out and not vazio:
                out.append("")
            vazio = True
        else:
            out.append(str(l))
            vazio = False
    return "\n".join(out).strip()


# ---------------------------------------------------------------- roteiro de gravação (Reels de tour guiado)
def roteiro_gravacao(carro, marca, takes=()):
    """Roteiro para imprimir e gravar na loja: gancho, os planos (o que filmar, dica, fala), fechamento e checklist.
    `takes` (opcional): takes já gravados; cada plano mostra se já está coberto."""
    nome, mod, ano = nome_carro(carro), bonito(carro.get("modelo")), carro.get("ano") or ""
    d = difs(carro)
    base = sem_acento(" ".join(d) + " " + str(carro.get("versao", "")))
    tem = lambda *ks: any(sem_acento(k) in base for k in ks)  # noqa: E731
    cambio = bonito(carro.get("cambio")).lower()
    cobertos = {categoria_take(t) for t in takes}
    km = km_txt(carro)
    fala_dados = f"{mod} {ano}" + (f", {cambio}" if cambio else "") + (f", só {km} rodados" if km else "")
    ganchos = [
        f"Procurando um {mod} {ano} em Olinda? Vem ver esse aqui.",
        f"Olha que {mod} {ano} chegou na TopCar" + (f", {cambio}." if cambio else "."),
        f"Esse {mod} {ano} tem muita coisa pra te mostrar. Vem comigo.",
    ]
    planos = [
        dict(cat="frente", titulo="Abertura: frente do carro", filmar="Você ao lado do carro, câmera na altura do peito, carro em 3/4 pela frente. Comece falando para a câmera.",
             dica="Luz do dia, sem contraluz. Vertical 9:16, 60 fps. 4 a 5 segundos.", fala=f"{ganchos[0]} {fala_dados}.", dur=5),
        dict(cat="lateral", titulo="Lateral andando", filmar="Caminhe ao longo da lateral do carro, câmera estável, mostrando o perfil e as rodas.", dica="Passos lentos; segure o celular com as duas mãos.",
             fala="", dur=3),
    ]
    if tem("roda", "liga"):
        planos.append(dict(cat="roda", titulo="Detalhe da roda", filmar="Aproxime da roda de liga leve e suba devagar até o farol.", dica="Movimento lento de baixo para cima.", fala="", dur=2))
    planos.append(dict(cat="traseira", titulo="Traseira", filmar="Gire pela traseira mostrando lanternas e porta-malas fechado.", dica="Faça um arco curto em volta do carro.", fala="", dur=3))
    planos.append(dict(cat="bancos", titulo="Por dentro: bancos", filmar="Abra a porta do motorista e mostre os bancos" + (" de couro" if tem("couro") else "") + " e o console.",
                       dica="Abra a porta com a câmera já rodando; evite sombra forte no banco.", fala="Por dentro, olha o acabamento." if tem("couro") else "Por dentro, tudo conservado.", dur=3))
    planos.append(dict(cat="painel", titulo="Painel e multimídia", filmar="Mostre o volante, o painel e a tela da central" + (" com Apple CarPlay / Android Auto" if tem("carplay", "android auto") else "") + ".",
                       dica="Ligue a tela antes de gravar; limpe a tela do carro.",
                       fala=("Tem " + ("Apple CarPlay e Android Auto" if tem("carplay", "android auto") else "central multimídia") + ".") if tem("carplay", "android auto", "multim") else "", dur=3))
    destaque = [(t, x) for t, x, _ in curiosidades_do_carro(carro) if t in ("Câmera de ré", "Teto solar", "Chave presencial", "Piloto automático", "Start-Stop", "Sensor de estacionamento", "Ar digital")][:1]
    if destaque:
        planos.append(dict(cat="geral", titulo=f"Destaque: {destaque[0][0]}", filmar=f"Mostre {destaque[0][0].lower()} em uso (o botão, a tela ou o recurso funcionando).",
                           dica="Close curto, mostrando o recurso funcionando.", fala=f"{destaque[0][0]}: {destaque[0][1]}", dur=3))
    planos.append(dict(cat="porta_malas", titulo="Espaço do porta-malas", filmar="Abra o porta-malas e mostre o espaço.", dica="Porta-malas vazio e limpo.", fala="E o porta-malas é espaçoso.", dur=2))
    for p in planos:
        p["coberto"] = p["cat"] in cobertos and p["cat"] != "geral"
    fechamento = []
    if preco_txt(carro):
        fechamento.append(dict(titulo="Preço e condições (depois de mostrar o carro)", filmar="Volte para a frente do carro e fale para a câmera.", dica="Só agora o preço.",
                               fala=f"Esse {mod} sai por {preco_txt(carro)}. " + via_falada(via_da_vez(marca, len(nome))), dur=6))
    fechamento.append(dict(titulo="Chamada para o WhatsApp", filmar="Olhando para a câmera, sorrindo.", dica="Termine com a chamada, sem enrolar.", fala=(marca.get("cta") or "Chama no WhatsApp da TopCar") + ".", dur=3))
    total = sum(p["dur"] for p in planos + fechamento)
    return {
        "titulo": f"Tour guiado: {nome}", "formato": "Reels · tour guiado com apresentador", "duracao": total, "gancho": ganchos[0], "ganchos_alternativos": ganchos[1:],
        "planos": planos, "fechamento": fechamento,
        "checklist": ["Carro lavado e limpo por dentro", "Tela da central ligada", "Bateria do celular e espaço livre", "Vertical 9:16, 60 fps, lente limpa",
                      "Luz natural (evite contraluz)", "Microfone de lapela, se tiver", "Dados conferidos: " + (fatos(carro) or "veja a ficha do carro")],
        "regras": (marca.get("regras_loja") or [])[:5],
        "legenda": legenda("reels", carro, marca),
    }


# ---------------------------------------------------------------- cronograma semanal
# (dia da semana 0=segunda) → tipos de Story do dia
ROTINA_STORIES = {0: ["oferta", "curiosidade"], 1: ["vitrine", "dinamica"], 2: ["motivos", "curiosidade"], 3: ["dinamica", "movimento"],
                  4: ["oferta", "ficha"], 5: ["oferta", "dinamica"], 6: ["curiosidade"]}
DIAS_REELS = (0, 2, 4)  # segunda, quarta e sexta
HORA = {"story1": "10:00", "story2": "18:00", "reels": "12:00"}
TITULO_TIPO = {"oferta": "Oferta rápida", "curiosidade": "Você sabia?", "vitrine": "Vitrine", "detalhes": "O que você leva", "movimento": "Em movimento", "dinamica": "Dinâmica", "motivos": "3 motivos", "ficha": "Ficha rápida", "reels": "Reels · tour guiado"}


def inicio_da_semana(d):
    return d - dt.timedelta(days=d.weekday())


def planejar_semana(inicio, carros, pecas_existentes=(), marca=None, evitar=()):
    """Monta os Stories e Reels da semana que começa em `inicio` (segunda).
    carros: [{pid, nome, dias, fotos, takes, itens}] só os disponíveis. Não repete carro no mesmo dia nem o mesmo tipo no mesmo carro na semana;
    carros com mais dias no pátio e com menos conteúdo recente vêm primeiro. Devolve só as peças NOVAS (o que já existe é respeitado)."""
    ocupados = {(p["data"], p.get("formato", "story"), p["tipo"]) for p in pecas_existentes if p.get("status") != "descartado"}
    usos = {}
    for p in pecas_existentes:
        if p.get("status") != "descartado":
            usos[p["projeto"]] = usos.get(p["projeto"], 0) + 1
    usados_tipo = {(p["projeto"], p["tipo"]) for p in pecas_existentes if p.get("status") != "descartado"} | set(evitar)
    novas = []

    def escolher(tipo, dia, preferencia):
        do_dia = {p["projeto"] for p in list(pecas_existentes) + novas if p["data"] == dia and p.get("status") != "descartado"}
        cand = []
        for c in carros:
            if c["pid"] in do_dia or (c["pid"], tipo) in usados_tipo:
                continue
            if tipo == "reels":
                if c["fotos"] < 3 and c["takes"] < 3:
                    continue
            elif c["takes"] < (2 if tipo == "movimento" else 1):  # Stories só para carros que já têm takes
                continue
            if tipo in ("curiosidade", "motivos") and len(c.get("itens", [])) < 2:
                continue
            cand.append(c)
        if not cand:
            return None
        cand.sort(key=lambda c: (usos.get(c["pid"], 0), preferencia(c)))
        return cand[0]

    for k in range(7):
        dia = inicio + dt.timedelta(days=k)
        dia_s = dia.isoformat()
        for n, tipo in enumerate(ROTINA_STORIES[k]):
            if (dia_s, "story", tipo) in ocupados:
                continue
            c = escolher(tipo, dia_s, (lambda c: (-c["dias"])) if tipo == "oferta" else (lambda c: (-c["takes"], -c["dias"])))
            if not c:
                continue
            novas.append({"data": dia_s, "hora": HORA["story1" if n == 0 else "story2"], "formato": "story", "tipo": tipo, "projeto": c["pid"], "carro": c["nome"]})
            usos[c["pid"]] = usos.get(c["pid"], 0) + 1
            usados_tipo.add((c["pid"], tipo))
        if k in DIAS_REELS and (dia_s, "reels", "reels") not in ocupados:
            c = escolher("reels", dia_s, lambda c: (-min(c["takes"], 1), -c["dias"]))
            if c:
                novas.append({"data": dia_s, "hora": HORA["reels"], "formato": "reels", "tipo": "reels", "projeto": c["pid"], "carro": c["nome"]})
                usos[c["pid"]] = usos.get(c["pid"], 0) + 1
                usados_tipo.add((c["pid"], "reels"))
    return novas
