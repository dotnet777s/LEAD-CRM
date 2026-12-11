"""Mesa de trabalho do Studio: agentes que trabalham juntos para entregar o melhor vídeo.

Sob demanda (quando você pede um vídeo):
  Estrategista → Copywriter → Diretor de arte → Revisor → Editor → Revisor do vídeo → você aprova.
  O Revisor devolve o trabalho ao Copywriter quando uma regra da loja não passa (até 2 rodadas).
Contínuos (trabalham sozinhos de tempos em tempos):
  Espião: vigia o mercado (Shorts e anúncios de lojas de carro; só leitura, sem login, em ritmo humano).
  Estrategista: lê os números da loja e indica quais carros e formatos merecem vídeo agora.
Limites: nada é postado e nenhuma verba de anúncio é mexida aqui. O vídeo aprovado vai para a esteira como "pronto";
postar continua com você. Modelos visuais criados pela IA só entram nos vídeos depois que você aprova.
"""
import json
import os
import queue
import re
import threading
import time
import traceback
import unicodedata
from pathlib import Path

import motor_html as mh

H = None  # o módulo do app (funções e pastas do Studio), ligado em registrar()
PASTA = TRABALHOS = AGENTES_ARQ = MINIATURAS = None
fila = queue.Queue()
trava = threading.RLock()
MAX_RODADAS = 2

AGENTES = [
    {"id": "estrategista", "nome": "Estrategista", "icone": "alvo", "continuo": True,
     "papel": "Lê os números da loja e o mercado; define o objetivo, o ângulo e a duração de cada vídeo."},
    {"id": "espiao", "nome": "Espião", "icone": "olho", "continuo": True,
     "papel": "Vigia vídeos e anúncios de carros: ganchos, formatos e tendências que estão funcionando."},
    {"id": "copywriter", "nome": "Copywriter", "icone": "caneta",
     "papel": "Escreve o gancho, as falas, os textos da tela e a legenda dentro das regras da loja."},
    {"id": "diretor_arte", "nome": "Diretor de arte", "icone": "pincel",
     "papel": "Escolhe o modelo visual de cada cena e cria modelos novos para você aprovar."},
    {"id": "editor", "nome": "Editor", "icone": "claquete",
     "papel": "Casa os takes com as falas, grava a voz, põe a trilha no ritmo e renderiza."},
    {"id": "revisor", "nome": "Revisor", "icone": "lupa",
     "papel": "Confere regras, fatos da ficha, zonas do Instagram e a qualidade do vídeo pronto."},
]
ETAPAS = [("estrategista", "Estrategista", "Objetivo e ângulo"), ("copywriter", "Copywriter", "Falas e textos"),
          ("diretor_arte", "Diretor de arte", "Visual de cada cena"), ("revisor", "Revisor", "Regras, fatos e zonas"),
          ("editor", "Editor", "Voz, takes, trilha e render"), ("revisor_final", "Revisor", "Vídeo pronto")]
ORDEM = [a for a, _, _ in ETAPAS]
OBJETIVOS = {"auto": ("O estrategista decide", None), "vender": ("Vender (oferta)", "oferta"), "vitrine": ("Apresentar o carro", "vitrine"),
             "detalhes": ("O que você leva", "detalhes"), "motivos": ("3 motivos para levar", "motivos"), "curiosidade": ("Você sabia?", "curiosidade")}
FORMATOS = {"story": "Story", "reels": "Reels"}
TITULO_TIPO = {"oferta": "Oferta", "vitrine": "Vitrine", "detalhes": "O que você leva", "motivos": "3 motivos", "curiosidade": "Você sabia?"}
PADRAO_AGENTES = {"espiao": {"ligado": True, "intervalo_h": 12}, "estrategista": {"ligado": True, "intervalo_h": 6}}
ABERTOS = ("na fila", "trabalhando")


class ErroAgente(Exception):
    pass


def _norm(t):
    return unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()


# ================================================================ trabalhos (um por vídeo pedido)
def arq(tid):
    return TRABALHOS / f"{H.secure_filename(str(tid))}.json"


def ler(tid):
    return H.ler_json(arq(tid), None)


def gravar(tr):
    tr["atualizado"] = time.time()
    H.gravar_json(arq(tr["id"]), tr)


def alterar(tid, fn):
    with trava:
        tr = ler(tid)
        if tr is None:
            return None
        fn(tr)
        gravar(tr)
        return tr


def passo(tr, agente):
    return next(p for p in tr["passos"] if p["agente"] == agente)


def listar(limite=30):
    itens = []
    for f in sorted(TRABALHOS.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:limite * 2]:
        tr = H.ler_json(f, None)
        if tr and tr.get("status") != "descartado":
            itens.append(tr)
    return sorted(itens, key=lambda t: -t.get("criado", 0))[:limite]


def criar(pid, formato="story", objetivo="auto", nota="", dados_crm=None, usuario=""):
    import conteudo as cont
    pj = H.ler_json(H.pasta_projeto(pid) / "projeto.json", {})
    carro = pj.get("carro") or {}
    tid = H.uid("t")
    tr = {"id": tid, "criado": time.time(), "status": "na fila", "rodada": 0, "agente_atual": "",
          "pedido": {"pid": pid, "crm_id": (pj.get("topcrm") or {}).get("id"), "carro": cont.nome_carro(carro) if carro else pj.get("nome", ""),
                     "formato": formato if formato in FORMATOS else "story", "objetivo": objetivo if objetivo in OBJETIVOS else "auto",
                     "nota": " ".join(str(nota or "").split())[:300], "dados_crm": dados_crm or {}, "usuario": str(usuario or "")[:60]},
          "passos": [{"agente": a, "nome": n, "titulo": t, "status": "esperando"} for a, n, t in ETAPAS],
          "notas": [], "arte_fixa": {}}
    gravar(tr)
    fila.put(lambda: executar(tid))
    return tr


def executar(tid, desde="estrategista"):
    """Roda os agentes em sequência a partir de `desde`. O Revisor pode devolver o trabalho a um agente anterior."""
    tr = ler(tid)
    if not tr or tr["status"] in ("aprovado", "descartado"):
        return
    i = ORDEM.index(desde)

    def preparar(t, de):
        t.update(status="trabalhando", erro="")
        if de <= ORDEM.index("editor"):
            t.update(video=None, pendente_render=False)  # o vídeo anterior deixa de valer: sai um novo (ou nenhum, se o Revisor barrar)
        for p in t["passos"][de:]:
            p.update(status="esperando", resumo="", detalhes=[], ini=None, fim=None)
    alterar(tid, lambda t: preparar(t, i))
    while i < len(ORDEM):
        agente = ORDEM[i]
        alterar(tid, lambda t: (t.update(agente_atual=agente), passo(t, agente).update(status="trabalhando", ini=time.time())))
        try:
            res = FUNCOES[agente](ler(tid)) or {}
        except Exception as e:  # noqa: BLE001
            msg = str(e) if isinstance(e, ErroAgente) else f"{type(e).__name__}: {str(e)[:200]}"
            if not isinstance(e, ErroAgente):
                traceback.print_exc()

            def falhou(t):
                passo(t, agente).update(status="erro", fim=time.time(), resumo=msg[:300])
                t.update(status="erro", erro=msg[:300], agente_atual="")
            alterar(tid, falhou)
            return

        def concluir(t):
            t.update(res.get("dados") or {})
            passo(t, agente).update(status="feito", fim=time.time(), resumo=res.get("resumo", ""), detalhes=res.get("detalhes") or [])
        alterar(tid, concluir)
        if res.get("volta_para"):
            volta = ORDEM.index(res["volta_para"])

            def voltar(t):
                t["rodada"] = t.get("rodada", 0) + 1
                t["notas"].append({"de": agente, "para": res["volta_para"], "texto": res.get("resumo", ""), "quando": time.time()})
                for p in t["passos"][volta:]:
                    if p["agente"] != agente:
                        p.update(status="esperando", resumo="", detalhes=[], ini=None, fim=None)
            alterar(tid, voltar)
            i = volta
            continue
        if res.get("parar"):
            alterar(tid, lambda t: t.update(status="precisa de você", agente_atual=""))
            return
        i += 1
    alterar(tid, lambda t: t.update(status="aguardando você", agente_atual="", pronto=time.time()))


# ================================================================ agentes sob demanda
def _carro(pid):
    carro, fotos, takes, extras = H.dados_do_carro(pid)
    return carro, fotos, takes, extras, H.ler_json(H.MARCA, {})


def estrategista(tr):
    """Brief do vídeo: tipo, direção, duração, o que destacar e o ângulo — a partir dos números da loja, do pátio e do mercado."""
    import conteudo as cont
    import playbook
    ped = tr["pedido"]
    pid = ped["pid"]
    carro, _fotos, takes, extras, marca = _carro(pid)
    if not takes:
        raise ErroAgente("Esse carro ainda não tem takes prontos: grave os takes (veja o roteiro de gravação na ficha do carro) e peça de novo.")
    pecas = H.ler_json(H.SUGESTOES, [])
    ficha = next((f for f in H.fichas_ativas() if f["id"] == pid), None) or {}
    dias = int(ficha.get("dias_no_estoque") or 0)
    pb = playbook.resumo(pecas)
    detalhes = []
    tipo = OBJETIVOS.get(ped.get("objetivo") or "auto", OBJETIVOS["auto"])[1]
    recentes = [p for p in pecas if p.get("projeto") == pid and p.get("status") != "descartado" and time.time() - float(p.get("criado") or 0) < 14 * 86400]
    if not tipo:
        candidatos = ["oferta", "motivos", "detalhes"] if dias >= 30 else ["oferta", "detalhes", "motivos", "vitrine", "curiosidade"]
        medidos = [x["nome"] for x in pb.get("tipos", []) if x.get("pecas", 0) >= 2]
        usados = {p.get("tipo") for p in recentes}
        tipo = sorted(candidatos, key=lambda t: (t in usados, medidos.index(t) if t in medidos else 99, candidatos.index(t)))[0]
        if medidos and tipo == medidos[0]:
            detalhes.append(f"“{TITULO_TIPO.get(tipo, tipo)}” é o formato que mais rendeu nas peças medidas da loja.")
        elif tipo not in usados and usados:
            detalhes.append(f"Escolhi “{TITULO_TIPO.get(tipo, tipo)}” porque esse carro já teve {', '.join(TITULO_TIPO.get(u, u) for u in usados if u)} nas últimas 2 semanas.")
    sub = ""
    if tipo == "oferta":
        dirs = [d["chave"] for d in cont.direcoes_do_carro(carro, marca, extras)]
        melhor = playbook.melhor_direcao(pecas)
        sub = melhor if melhor in dirs else ("completo" if "completo" in dirs else (dirs[0] if dirs else ""))
        if melhor and melhor == sub:
            detalhes.append("A direção de venda que mais trouxe resultado nas peças medidas foi mantida.")
    bons, _basicos = cont.itens_por_valor(carro, extras)
    destaques = [x["nome"] for x in bons[:3]]
    faixa = (15, 22) if tipo != "curiosidade" else (12, 18)
    duracoes = [x for x in pb.get("duracoes", []) if x.get("pecas", 0) >= 2]
    if duracoes:
        detalhes.append(f"Duração que mais segurou o público até aqui: {duracoes[0]['nome']}.")
    if dias >= 30:
        angulo = f"{dias} dias no pátio: foco em preço, condição e chamada forte para o WhatsApp."
    elif dias <= 7:
        angulo = "Carro recém-chegado: apresentar como novidade da loja."
    else:
        angulo = "Mostrar os pontos fortes do carro e chamar para ver de perto."
    mercado = list(((marca.get("mercado") or {}).get("ganchos_campeoes") or [])[:2])
    achados = (estado_agentes().get("espiao") or {}).get("achados") or {}
    if achados.get("ganchos"):
        mercado.append("Ganchos em alta no mercado: " + ", ".join(achados["ganchos"][:4]))
    dados_crm = ped.get("dados_crm") or {}
    if dados_crm.get("leads_30d") is not None:
        detalhes.append(f"No CRM: {dados_crm.get('leads_30d')} contato(s) desse carro nos últimos 30 dias" + (f", {dados_crm['visitas_30d']} visita(s)." if dados_crm.get("visitas_30d") else "."))
        if not dados_crm.get("leads_30d") and dias >= 15:
            angulo = "Carro sem contatos recentes: gancho forte nos 2 primeiros segundos e condição clara."
    ideia = " ".join(x for x in [ped.get("nota") or "", ("Destaque: " + ", ".join(destaques) + ".") if destaques else ""] if x)
    detalhes.insert(0, angulo)
    if destaques:
        detalhes.append("Destacar: " + ", ".join(destaques) + ".")
    brief = {"tipo": tipo, "sub": sub, "faixa": faixa, "destaques": destaques, "angulo": angulo, "mercado": mercado[:3], "ideia": ideia[:300], "dias": dias}
    return {"resumo": f"{TITULO_TIPO.get(tipo, tipo)} · {faixa[0]} a {faixa[1]} s · {angulo}", "detalhes": detalhes, "dados": {"brief": brief}}


def copywriter(tr):
    """Escreve o roteiro (abertura, falas e textos de tela) com o motor de conteúdo da loja e a IA para o gancho."""
    import conteudo as cont
    brief = tr["brief"]
    pid = tr["pedido"]["pid"]
    if tr.get("edicao"):
        H.arquivo_edicao(tr["edicao"]).unlink(missing_ok=True)  # a versão anterior do texto foi recusada pelo Revisor (ou por você)
    try:
        e = H.nova_edicao(pid, brief["tipo"], brief.get("sub", ""), None, ideia=brief.get("ideia", ""),
                          variante_extra=tr.get("rodada", 0) + int(tr.get("variacao_texto") or 0), semente=tr["id"])
    except ValueError as ex:
        raise ErroAgente(str(ex)) from None
    carro, _f, _t, extras, marca = _carro(pid)
    legenda = cont.legenda(brief["tipo"], carro, marca, extras, brief.get("sub", ""), e.get("variante") or 0)
    cenas = [{"id": c["id"], "titulo": c.get("titulo", ""), "destaque": c.get("destaque", ""), "detalhe": c.get("detalhe", ""), "fala": c.get("fala", ""),
              "dur": c.get("dur")} for c in e["cenas"]]
    gancho = next((c["fala"] for c in cenas if c["fala"]), "")
    ab = e.get("abordagem") or {}
    detalhes = [f"Cena {k + 1}: {c['fala']}" for k, c in enumerate(cenas) if c["fala"]]
    if ab.get("angulo"):
        detalhes.insert(0, f"Ângulo da abertura (IA): {ab['angulo']}.")
    return {"resumo": f"{len(cenas)} cenas · abre com “{gancho[:80]}”", "detalhes": detalhes,
            "dados": {"edicao": e["id"], "roteiro": {"cenas": cenas, "legenda": legenda, "gancho": gancho, "ritmo": e.get("ritmo"), "variante": e.get("variante")}}}


CADEIA_PAPEIS = {"gancho": ["gancho", "ficha", "item"], "ficha": ["ficha", "gancho", "item"], "item": ["item"], "lista": ["lista", "item"],
                 "preco": ["preco", "item"], "prova": ["prova", "item"], "condicao": ["condicao", "lista", "item"], "cta": ["cta"]}
ICONES_ITEM = (("multim|central|tela|carplay|android", "tela"), ("camera", "camera"), ("sensor|estacion", "radar"), ("ar[- ]cond|climatiz|ar digital", "floco"),
               ("banco|couro", "banco"), ("roda|liga leve|pneu", "roda"), ("piloto|cruise|velocidade", "velocimetro"), ("automat|cambio|cvt", "cambio"),
               ("garantia", "escudo"), ("vistoria|laudo|cautelar", "lupa"), ("revisad|revisao|manutenc", "chave"), ("financ|parcela|60x", "dinheiro"),
               ("cartao|21x|entrada", "cartao"), ("troca", "troca"), ("whats|zap", "conversa"), ("turbo|motor|tsi|potencia", "chama"))


def icone_do_texto(texto):
    t = _norm(texto)
    return next((ic for rx, ic in ICONES_ITEM if re.search(rx, t)), "estrela")


def papel_da_cena(c, i, n, carro):
    tela = _norm(" ".join(str(c.get(k) or "") for k in ("titulo", "destaque", "detalhe")))
    fala = _norm(c.get("fala"))
    if i == n - 1 and re.search(r"whats|zap", f"{tela} {fala}"):
        return "cta"
    if re.search(r"r\$|\breais\b", _norm(f"{c.get('destaque', '')} {c.get('titulo', '')}")):
        return "preco"
    if re.search(r"garantia|vistoria|revisad|laudo|cautelar", tela):
        return "prova"
    if re.search(r"financ|entrada|cartao|troca|parcel|\d+x\b", tela):
        return "condicao"
    if i == 0:
        modelo = _norm(carro.get("modelo")).split()
        return "ficha" if modelo and modelo[0] in tela else "gancho"
    return "item"


def _duas_linhas(texto, limite=24):
    palavras = str(texto or "").split()
    if len(" ".join(palavras)) <= limite or len(palavras) < 2:
        return " ".join(palavras), ""
    melhor = min(range(1, len(palavras)), key=lambda k: abs(len(" ".join(palavras[:k])) - len(" ".join(palavras[k:]))))
    return " ".join(palavras[:melhor]), " ".join(palavras[melhor:])


def _telefone(marca):
    d = re.sub(r"\D", "", str(marca.get("whatsapp") or ""))
    d = d[2:] if d.startswith("55") and len(d) > 11 else d
    return f"({d[:2]}) {d[2:7]}-{d[7:]}" if len(d) == 11 else (f"({d[:2]}) {d[2:6]}-{d[6:]}" if len(d) == 10 else d)


def props_da_cena(papel, c, carro, marca, contagem):
    import conteudo as cont
    tit, dest, det, fala = (str(c.get(k) or "").strip() for k in ("titulo", "destaque", "detalhe", "fala"))
    cor = _norm(carro.get("cor"))
    proibido = re.compile(r"\bkm\b|quilomet|rodad" + (rf"|\b{re.escape(cor)}\b" if cor else ""), re.I)

    def ok(x):
        return x and not proibido.search(_norm(x))
    if papel == "gancho":
        principal = dest or tit or fala.split(".")[0]
        l1, l2 = _duas_linhas(principal)
        return {"kicker": tit if dest and ok(tit) else "", "linha1": l1, "linha2": l2}
    if papel == "ficha":
        chips = [x for x in (det, cont.bonito(carro.get("cambio")) if carro.get("cambio") else "") if ok(x)]
        return {"marca": cont.bonito(carro.get("marca") or ""), "modelo": cont.bonito(carro.get("modelo") or tit), "ano": str(carro.get("ano") or "")[:4],
                "chips": list(dict.fromkeys(chips))[:2]}
    if papel == "item":
        nome = dest or tit
        return {"item": nome, "beneficio": det or (tit if dest and tit != nome else ""), "icone": icone_do_texto(f"{nome} {det}"),
                "indice": contagem.get("item_atual", 0), "total": contagem.get("itens", 0)}
    if papel == "lista":
        return {"titulo": tit, "itens": [x for x in (dest, det) if ok(x)]}
    if papel == "preco":
        bruto = dest if re.search(r"\d", dest) else tit
        numero = re.sub(r"\D", "", bruto.split(",")[0])
        valor = f"R$ {int(numero):,}".replace(",", ".") if numero else bruto
        return {"rotulo": tit if tit and not re.search(r"\d", tit) else "Por apenas", "valor": valor, "numero": numero, "condicoes": [det] if ok(det) else []}
    if papel == "prova":
        selo = dest or tit or "Vistoria cautelar"
        return {"selo": selo, "linha": tit if tit and tit != selo else "Compra com segurança", "icone": icone_do_texto(selo)}
    if papel == "condicao":
        return {"titulo": tit or "Facilita pra você", "itens": [x for x in (dest, det) if ok(x)]}
    if papel == "cta":
        numero = det if re.search(r"\d{4}", det) else _telefone(marca)
        return {"chamada": dest or "Chama no WhatsApp", "numero": numero, "instagram": marca.get("instagram") or ""}
    return {}


def escolher_modelo(papel, anterior, semente, evitar=()):
    """Modelo aprovado para o papel (ou o papel mais próximo), em rodízio por trabalho e sem repetir o da cena anterior."""
    for p in CADEIA_PAPEIS.get(papel, [papel, "item"]):
        ops = [m for m in mh.aprovados(p) if m["id"] not in evitar] or mh.aprovados(p)
        if not ops:
            continue
        ops = sorted(ops, key=lambda m: (m.get("origem") != "ia", m["id"]))  # os aprovados criados pela IA entram primeiro no rodízio
        k = semente % len(ops)
        escolhido = ops[k] if ops[k]["id"] != anterior or len(ops) == 1 else ops[(k + 1) % len(ops)]
        return p, escolhido
    return None, None


def diretor_arte(tr):
    """Escolhe o modelo visual de cada cena e preenche os campos dele com os textos do Copywriter."""
    pid = tr["pedido"]["pid"]
    carro, _f, _t, _x, marca = _carro(pid)
    e = H.ler_edicao(tr["edicao"])
    cenas = e["cenas"]
    semente = sum(ord(ch) for ch in tr["id"]) + int(tr.get("variacao_arte") or 0)
    papeis = [papel_da_cena(c, i, len(cenas), carro) for i, c in enumerate(cenas)]
    contagem = {"itens": papeis.count("item"), "item_atual": 0}
    arte, anterior, usados = [], None, []
    evitar = tr.get("evitar_modelos") or {}
    for i, (c, papel) in enumerate(zip(cenas, papeis)):
        fixo = (tr.get("arte_fixa") or {}).get(c["id"])
        if fixo and mh.obter(fixo.get("modelo")):
            m = mh.obter(fixo["modelo"])
            final, props = m.get("papel"), fixo.get("props") or {}
        else:
            final, m = escolher_modelo(papel, anterior, semente + i, evitar.get(c["id"], ()))
            if not m:
                c.pop("html", None)
                continue
            if final == "item":
                contagem["item_atual"] += 1
            props = props_da_cena(final, c, carro, marca, contagem)
        c["html"] = {"modelo": m["id"], "props": mh.limpar_props(final, props)}
        arte.append({"cena": c["id"], "papel": final, "modelo": m["id"], "nome": m.get("nome", m["id"]), "props": c["html"]["props"],
                     "fixo": bool(fixo), "ia": m.get("origem") == "ia"})
        anterior = m["id"]
        usados.append(m.get("nome", m["id"]))
    H.gravar_edicao(e)
    ok, motivo = mh.disponivel()
    detalhes = [f"Cena {k + 1}: {a['nome']}" + (" (você escolheu)" if a["fixo"] else "") for k, a in enumerate(arte)]
    if not ok:
        detalhes.append(f"Atenção: o motor HTML não está disponível aqui ({motivo}). O vídeo sai com o visual antigo até o Chromium ser instalado.")
    return {"resumo": f"{len(arte)} cenas com visual: " + ", ".join(dict.fromkeys(usados)), "detalhes": detalhes, "dados": {"arte": arte}}


def revisor(tr):
    """Antes do render: regras da loja (avaliador), fatos da ficha, cor do carro e as zonas do Instagram de cada modelo."""
    import avaliador
    pid = tr["pedido"]["pid"]
    carro, _f, _t, extras, marca = _carro(pid)
    e = H.ler_edicao(tr["edicao"])
    cenas = e["cenas"]
    av = avaliador.avaliar(cenas, tr["brief"]["tipo"])
    problemas = [{"msg": c["msg"], "critico": c["critico"]} for c in av["checks"] if not c["ok"]]
    cor = _norm(carro.get("cor"))
    if cor:
        for k, c in enumerate(cenas):
            texto = _norm(" ".join(str(c.get(x) or "") for x in ("titulo", "destaque", "detalhe", "fala")) + " " + json.dumps((c.get("html") or {}).get("props") or {}, ensure_ascii=False))
            if re.search(rf"\b{re.escape(cor)}\b", texto):
                problemas.append({"msg": f"A cena {k + 1} fala a cor do carro (a loja não usa cor nos vídeos).", "critico": True})
    roteiro = {"cenas": [{"texto_tela": " | ".join(str(c.get(x) or "") for x in ("titulo", "destaque", "detalhe") if c.get(x)), "narracao": c.get("fala", "")} for c in cenas]}
    extra = " ".join(str(x) for x in extras) + " garantia 90 dias vistoria cautelar laudo revisado financiamento 60x entrada cartão 21x carro moto troca whatsapp " + json.dumps(marca, ensure_ascii=False)
    fora = H.checar_fatos(roteiro, carro, extra)
    if fora:
        problemas.append({"msg": f"Frase que não está na ficha do carro: “{str(fora[0])[:70]}”.", "critico": True})
    detalhes = []
    ok_nav, motivo = mh.disponivel()
    if ok_nav:
        with mh.Palco() as palco:
            for k, c in enumerate(cenas):
                info = c.get("html")
                m = mh.obter((info or {}).get("modelo"))
                if not m:
                    continue
                r = mh.testar(m, info.get("props") or {}, marca, H.logo_da_marca(), palco=palco, foto=False)
                for p in r["problemas"][:2]:
                    problemas.append({"msg": f"Cena {k + 1} ({m.get('nome')}): {p}", "critico": False, "cena": c["id"], "modelo": m["id"]})
    else:
        detalhes.append(f"Zonas do Instagram não conferidas: motor HTML indisponível ({motivo}).")
    criticos = [p for p in problemas if p["critico"]]
    detalhes = [("✖ " if p["critico"] else "• ") + p["msg"] for p in problemas] + detalhes
    dados = {"revisao": {"nota": av["nota"], "problemas": problemas}}
    zonas = [p for p in problemas if p.get("modelo")]
    if criticos:
        if tr.get("rodada", 0) < MAX_RODADAS:
            return {"resumo": f"Nota {av['nota']}/100 · devolvi ao Copywriter: {criticos[0]['msg']}", "detalhes": detalhes, "dados": dados, "volta_para": "copywriter"}
        return {"resumo": f"Nota {av['nota']}/100 · depois de {MAX_RODADAS + 1} versões ainda há regra quebrada. Ajuste o texto ou peça de novo.",
                "detalhes": detalhes, "dados": dados, "parar": True}
    if zonas and not tr.get("zonas_refeitas"):  # o diretor de arte troca o modelo das cenas que não couberam (uma vez)
        evitar = dict(tr.get("evitar_modelos") or {})
        for p in zonas:
            evitar.setdefault(p["cena"], []).append(p["modelo"])
        dados.update(evitar_modelos=evitar, zonas_refeitas=True)
        return {"resumo": f"Nota {av['nota']}/100 · {len(zonas)} cena(s) sem caber na tela: pedi outro visual ao Diretor de arte.",
                "detalhes": detalhes, "dados": dados, "volta_para": "diretor_arte"}
    return {"resumo": f"Nota {av['nota']}/100 · " + ("tudo dentro das regras." if not problemas else f"{len(problemas)} aviso(s) leve(s)."), "detalhes": detalhes, "dados": dados}


def editor(tr):
    """Grava a voz (se o texto mudou), casa os takes com as falas, põe a trilha e renderiza na fila única de vídeo."""
    eid = tr["edicao"]
    e = H.ler_edicao(eid)
    falas = [c for c in e["cenas"] if c.get("fala", "").strip()]
    arquivos = (e.get("voz") or {}).get("arquivos") or {}
    falta_voz = e["voz"].get("status") != "pronta" or any((arquivos.get(c["id"]) or {}).get("texto") != c["fala"] for c in falas)
    if falas and falta_voz:
        e["voz"].update(status="gravando", feitas=0, total=len(falas), erro="", arquivos={})
        H.gravar_edicao(e)
        H.narrar_edicao_job(eid, None)
        e = H.ler_edicao(eid)
        if e["voz"].get("status") != "pronta":
            raise ErroAgente("A narração não foi gravada (" + (e["voz"].get("erro") or "a voz da IA não respondeu") + "). Peça ao Editor para refazer em alguns minutos.")
    feito = threading.Event()
    e.update(status="na fila", etapa="aguardando a vez na fila de vídeo", erro="")
    H.gravar_edicao(e)

    def renderizar():
        try:
            H.renderizar_edicao(eid)
        finally:
            feito.set()
    H.fila.put(renderizar)
    if not feito.wait(timeout=45 * 60):
        raise ErroAgente("O render passou de 45 minutos. Tente de novo mais tarde.")
    e = H.ler_edicao(eid)
    if e.get("status") != "pronto":
        raise ErroAgente(e.get("erro") or "Não consegui renderizar o vídeo.")
    s = e["saida"]
    motor = s.get("motor") or {}
    n = len(e["cenas"])
    partes = [f"Vídeo de {float(s.get('dur') or 0):.0f} s", f"{motor.get('html', 0)} trecho(s) no motor HTML" if motor.get("html") else "visual antigo (motor HTML indisponível)"]
    partes += [x for x, v in (("voz", s.get("voz")), ("trilha", s.get("musica"))) if v]
    detalhes = [f"{n} cenas na edição · {s.get('efeitos', 0)} efeito(s) sonoro(s)."] + [f"Motor HTML: {x}" for x in (motor.get("html_falhas") or [])[:3]]
    return {"resumo": " · ".join(partes), "detalhes": detalhes, "dados": {"pendente_render": False,
            "video": {k: s.get(k) for k in ("arquivo", "video", "previa", "capa", "dur", "motor", "checagem", "voz", "musica")}}}


def revisor_final(tr):
    """Depois do render: formato, áudio, volume e duração do vídeo pronto (qualidade.py) e o que caiu no motor antigo."""
    v = tr.get("video") or {}
    ruins = [c for c in (v.get("checagem") or []) if not c.get("ok")]
    falhas = (v.get("motor") or {}).get("html_falhas") or []
    detalhes = [f"✖ {c.get('msg')}" for c in ruins] + [f"• Cena no visual antigo: {x}" for x in falhas[:3]]
    if not ruins:
        return {"resumo": "Vídeo conferido: vertical 1080x1920, áudio e duração dentro do ideal. Pronto para você aprovar.", "detalhes": detalhes}
    return {"resumo": f"{len(ruins)} ponto(s) para você olhar antes de aprovar.", "detalhes": detalhes}


FUNCOES = {"estrategista": estrategista, "copywriter": copywriter, "diretor_arte": diretor_arte, "revisor": revisor,
           "editor": editor, "revisor_final": revisor_final}


# ================================================================ suas decisões
def aprovar(tid, data=None, hora=""):
    """O vídeo vira uma peça pronta na esteira (e no calendário). Postar continua com você."""
    import datetime as dt
    import playbook
    tr = ler(tid)
    if not tr or tr["status"] != "aguardando você" or not (tr.get("video") or {}).get("arquivo"):
        raise ErroAgente("Esse trabalho ainda não tem vídeo pronto para aprovar.")
    if tr.get("pendente_render"):
        raise ErroAgente("Você mudou cenas depois do vídeo: clique em “Renderizar de novo” antes de aprovar.")
    ped, brief, rot = tr["pedido"], tr.get("brief") or {}, tr.get("roteiro") or {}
    data = data or dt.date.today().isoformat()
    with H.trava:
        s = H.nova_peca(ped["pid"], brief.get("tipo") or "oferta", data, hora, f"Mesa de trabalho · {brief.get('angulo', '')}"[:160],
                        modo="auto", sub=brief.get("sub", ""), status="editando")
        s.update(legenda=rot.get("legenda") or s.get("legenda", ""), ritmo=rot.get("ritmo") or s.get("ritmo"), variante=rot.get("variante", s.get("variante")),
                 gancho=rot.get("gancho", ""), gancho_tipo=playbook.classificar_gancho(rot.get("gancho", "")), mesa=tid, edicao=tr.get("edicao"),
                 modelos=[a["modelo"] for a in tr.get("arte") or []], capa=(tr["video"] or {}).get("capa", ""), checagem=(tr["video"] or {}).get("checagem"),
                 dur=(tr["video"] or {}).get("dur"))
        if ped.get("formato") == "reels":
            s["formato"] = "reels"
        lst = H.ler_json(H.SUGESTOES, [])
        lst.append(s)
        H.gravar_json(H.SUGESTOES, lst)
    H.anexar_video(s["id"], tr["video"]["arquivo"])
    alterar(tid, lambda t: t.update(status="aprovado", peca=s["id"], aprovado=time.time()))
    return s["id"]


def refazer(tid, agente, nota=""):
    if agente not in ("copywriter", "diretor_arte", "editor", "estrategista"):
        raise ErroAgente("Esse agente não pode refazer o trabalho.")
    nota = " ".join(str(nota or "").split())[:300]

    def ajustar(t):
        if t["status"] in ABERTOS:
            raise ErroAgente("Os agentes ainda estão trabalhando nesse vídeo.")
        if nota:
            t["notas"].append({"de": "você", "para": agente, "texto": nota, "quando": time.time()})
            if agente in ("copywriter", "estrategista"):
                t["pedido"]["nota"] = " ".join(x for x in (t["pedido"].get("nota"), nota) if x)[:300]
                if t.get("brief"):
                    t["brief"]["ideia"] = " ".join(x for x in (nota, t["brief"].get("ideia")) if x)[:300]
        if agente == "diretor_arte":
            t["variacao_arte"] = int(t.get("variacao_arte") or 0) + 1
        if agente == "copywriter":
            t["rodada"] = 0
            t["variacao_texto"] = int(t.get("variacao_texto") or 0) + 1
        t.update(status="na fila", erro="", peca=None)
    with trava:
        tr = ler(tid)
        if not tr:
            raise ErroAgente("Trabalho não encontrado.")
        if tr["status"] == "aprovado":
            raise ErroAgente("Esse vídeo já foi aprovado e está na esteira.")
        ajustar(tr)
        gravar(tr)
    fila.put(lambda: executar(tid, agente))
    return ler(tid)


def descartar(tid):
    def f(t):
        if t["status"] in ABERTOS:
            raise ErroAgente("Espere os agentes terminarem para descartar.")
        t.update(status="descartado", descartado=time.time())
    with trava:
        tr = ler(tid)
        if not tr:
            raise ErroAgente("Trabalho não encontrado.")
        f(tr)
        gravar(tr)
    return tr


def editar_cena(tid, cid, modelo=None, props=None):
    """Edição ao vivo: você troca o modelo ou os textos da tela de uma cena. Fica fixo nas próximas rodadas; depois é só renderizar de novo."""
    tr = ler(tid)
    if not tr or not tr.get("edicao"):
        raise ErroAgente("Trabalho sem roteiro ainda.")
    if tr["status"] in ABERTOS:
        raise ErroAgente("Os agentes ainda estão trabalhando nesse vídeo.")
    with H.trava:
        e = H.ler_edicao(tr["edicao"])
        c = next((x for x in e["cenas"] if x["id"] == cid), None)
        if not c:
            raise ErroAgente("Cena não encontrada.")
        atual = c.get("html") or {}
        m = mh.obter(modelo or atual.get("modelo"))
        if not m or m["status"] != "aprovado":
            raise ErroAgente("Escolha um modelo aprovado.")
        novos = {k: v for k, v in mh.limpar_props(m.get("papel"), props if props is not None else atual.get("props") or {}).items()
                 if k not in mh.COMUNS}  # cor e logo vêm sempre da marca
        c["html"] = {"modelo": m["id"], "props": novos}
        H.gravar_edicao(e)

    def f(t):
        t["pendente_render"] = bool(t.get("video"))  # o vídeo pronto ficou diferente da prévia: renderizar antes de aprovar
        t.setdefault("arte_fixa", {})[cid] = {"modelo": m["id"], "props": novos}
        for a in t.get("arte") or []:
            if a["cena"] == cid:
                a.update(modelo=m["id"], nome=m.get("nome"), props=novos, papel=m.get("papel"), fixo=True)
    return alterar(tid, f)


# ================================================================ agentes contínuos
def estado_agentes():
    d = H.ler_json(AGENTES_ARQ, {})
    return {k: {**v, **(d.get(k) or {})} for k, v in PADRAO_AGENTES.items()}


def alterar_agente(aid, **campos):
    with trava:
        d = H.ler_json(AGENTES_ARQ, {})
        d.setdefault(aid, {}).update(campos)
        H.gravar_json(AGENTES_ARQ, d)


def rodar_estrategista():
    """Quais carros merecem vídeo agora (pátio, takes, tempo sem vídeo) e o que os números da loja já provam."""
    import playbook
    alterar_agente("estrategista", status="trabalhando", inicio=time.time())
    try:
        pecas = H.ler_json(H.SUGESTOES, [])
        recs = []
        for f in H.fichas_ativas():
            if (f.get("estoque") or {}).get("status") != "disponivel":
                continue
            takes = H.takes_prontos_do_carro(f["id"])[0]
            prontas = [float(p.get("criado") or 0) for p in pecas if p.get("projeto") == f["id"] and p.get("status") in ("pronto", "postado")]
            sem_video = (time.time() - max(prontas)) / 86400 if prontas else None
            dias = int(f.get("dias_no_estoque") or 0)
            nota = min(dias, 90) + (min(sem_video, 30) * 1.5 if sem_video is not None else 45) + (20 if takes else -40)
            motivos = [f"{dias} dias no pátio"]
            motivos.append(f"sem vídeo há {int(sem_video)} dias" if sem_video is not None else "nunca teve vídeo")
            motivos.append(f"{takes} take(s) pronto(s)" if takes else "faltam os takes")
            recs.append({"pid": f["id"], "carro": f.get("nome") or "", "crm_id": ((H.ler_json(H.PROJETOS / f["id"] / "projeto.json", {}).get("topcrm")) or {}).get("id"),
                         "nota": round(nota), "motivo": " · ".join(motivos), "objetivo": "vender" if dias >= 30 else "auto", "pode": bool(takes), "thumb": f.get("thumb")})
        recs.sort(key=lambda r: (-r["pode"], -r["nota"]))
        pb = playbook.resumo(pecas)
        insights = []
        for campo, nome in (("tipos", "Formato"), ("ritmos", "Ritmo"), ("ganchos", "Tipo de abertura"), ("duracoes", "Duração")):
            top = [x for x in pb.get(campo, []) if x.get("pecas", 0) >= 2]
            if top:
                insights.append(f"{nome} que mais rende: {top[0]['nome']} (média {top[0]['media']} em {top[0]['pecas']} peças).")
        if pb.get("falta"):
            insights.append(f"Faltam {pb['falta']} peça(s) com desempenho anotado para o ranking deixar de ser palpite: marque views e conversas nas postagens.")
        intervalo = float(estado_agentes()["estrategista"].get("intervalo_h") or 6)
        alterar_agente("estrategista", status="vigiando", ultima=time.time(), proxima=time.time() + intervalo * 3600, recomendacoes=recs[:6], insights=insights,
                       resumo=f"{sum(1 for r in recs if r['pode'])} carro(s) prontos para vídeo; {len(insights)} sinal(is) dos números.", erro="")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        alterar_agente("estrategista", status="erro", erro=str(e)[:200], proxima=time.time() + 3600)


STOP = {"de", "da", "do", "das", "dos", "e", "o", "a", "os", "as", "um", "uma", "com", "pra", "para", "no", "na", "em", "que", "por", "seu", "sua", "é", "the", "|", "-", "–"}


def resumir_mercado(arquivo):
    """O que o espião leu: os vídeos mais vistos, as palavras que mais abrem os títulos e quantos anúncios ativos."""
    try:
        d = json.loads(Path(arquivo).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    videos = sorted((i for v in (d.get("youtube") or {}).values() for i in v), key=lambda x: -(x.get("views") or 0))
    inicio = {}
    for v in videos[:60]:
        palavras = [w for w in re.findall(r"[\wÀ-ú$]+", str(v.get("titulo") or "").lower()) if w not in STOP][:3]
        for w in palavras:
            inicio[w] = inicio.get(w, 0) + 1
    ganchos = [w for w, n in sorted(inicio.items(), key=lambda x: -x[1]) if n >= 2][:8]
    durs = [v["dur"] for v in videos if v.get("dur")]
    anuncios = [i for v in (d.get("meta") or {}).values() for i in v]
    return {"videos": [{"titulo": v.get("titulo", "")[:110], "views": v.get("views", 0), "dur": v.get("dur", 0)} for v in videos[:8]],
            "ganchos": ganchos, "dur_media": round(sum(durs) / len(durs)) if durs else None, "anuncios": len(anuncios),
            "anunciantes": list(dict.fromkeys(a.get("anunciante", "") for a in anuncios if a.get("anunciante")))[:6], "quando": d.get("quando")}


def rodar_espiao():
    """Lê o mercado com o coletor (Playwright, só leitura). Sem Chromium, fica esperando a instalação."""
    import coletores
    est = estado_agentes()["espiao"]
    intervalo = float(est.get("intervalo_h") or 12)
    ok, motivo = mh.disponivel()
    if not ok:
        alterar_agente("espiao", status="esperando navegador", erro=motivo, proxima=time.time() + 6 * 3600)
        return
    alterar_agente("espiao", status="trabalhando", inicio=time.time(), erro="")
    try:
        if not mh.NAVEGADOR.acquire(timeout=1800):
            raise RuntimeError("o navegador ficou ocupado com renders")
        try:
            r = coletores.coletar(est.get("buscas") or None)
        finally:
            mh.NAVEGADOR.release()
        achados = resumir_mercado(coletores.ARQUIVO)
        alterar_agente("espiao", status="vigiando", ultima=time.time(), proxima=time.time() + intervalo * 3600, achados=achados,
                       resumo=f"{r.get('youtube', 0)} vídeos e {r.get('meta', 0)} anúncios lidos" + (f" · {len(r['erros'])} fonte(s) com erro" if r.get("erros") else ""),
                       erro="; ".join(r.get("erros") or [])[:300])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        alterar_agente("espiao", status="erro", erro=str(e)[:200], proxima=time.time() + 3 * 3600)


CONTINUOS = {"estrategista": rodar_estrategista, "espiao": rodar_espiao}


def relogio():
    """Acorda a cada 5 min e roda os agentes contínuos que estão na hora (um de cada vez, na fila da mesa)."""
    time.sleep(90)
    while True:
        try:
            est = estado_agentes()
            for aid, fn in CONTINUOS.items():
                a = est[aid]
                if a.get("ligado") and a.get("status") != "trabalhando" and time.time() >= float(a.get("proxima") or 0):
                    alterar_agente(aid, status="trabalhando")
                    fila.put(fn)
        except Exception as e:  # noqa: BLE001
            print("[mesa] relógio:", e)
        time.sleep(300)


def trabalhador():
    while True:
        tarefa = fila.get()
        try:
            tarefa()
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            print("[mesa] erro:", e)
        finally:
            fila.task_done()


# ================================================================ modelos criados pela IA
SISTEMA_MODELO = """Você é diretor de arte de vídeos verticais (Stories/Reels 1080x1920) de uma loja de carros seminovos (TopCar Veículos, Olinda-PE).
Crie UM modelo visual: a camada gráfica transparente que vai POR CIMA do vídeo real do carro, para uma cena com um papel definido.

Regras de layout (obrigatórias):
- Palco 1080x1920, fundo transparente. Monte tudo dentro de `raiz` com position:absolute.
- Nada de texto ou elemento importante com y < 250 (o Instagram cobre o topo) nem y > 1560 (cobre a base); margem lateral mínima de 40px.
- A legenda da narração ocupa a faixa y 1400 a 1530: fique acima de y 1320 (ou responda legenda "alto" ou "nenhuma").
- O carro aparece no meio do vídeo (faixa y 650 a 1260): não cubra o carro inteiro; prefira o terço de baixo (y 900 a 1320) ou o alto (y 300 a 600).
- Texto grande e legível sobre vídeo: fonte var(--fonte) (Barlow Condensed, pesos 600 e 700), sombra ou caixa escura translúcida.
- Cores: var(--cor) (cor da loja), var(--escuro), var(--claro). Nunca desenhe carro, nunca use imagens externas.
- Nunca escreva cor do carro, quilometragem ou promessa de crédito.

API do motor (JS):
Motor.modelo("ID_DO_MODELO", function (raiz, p, M) { ... });
- Monte o DOM com M.h(tag, {class: "...", style: {...}, html: svg}, ...filhos) — textos de `p` sempre como filhos (nunca em html).
- M.de(el ou lista, {x, y, escala, escalaX, escalaY, rot, opacidade, blur, cT, cR, cB, cL}, ini, dur, curva, intervalo): entra desse estado até o natural.
- M.para(el, {...}, ini, dur, curva): vai do estado atual até esse.  M.revelar(el, ini, dur, "esquerda"|"direita"|"baixo"|"cima").
- M.contar(el, numero, ini, dur, "R$ "): contador.  M.tracar(pathSvg ou lista, ini, dur): desenha o traço de um SVG.
- M.caber(el, max, min, linhas): diminui a fonte até caber (chame depois de pôr o elemento na página; ele precisa ter largura).
- M.icone(nome): SVG de linha — tela, camera, radar, floco, banco, roda, velocimetro, cambio, escudo, lupa, chave, dinheiro, cartao, troca, conversa, estrela, check, seta, pino, chama.
- M.dur: duração da cena (≈2,5 a 4 s). Curvas: linear, saida, saida4, entrada, suave, volta, mola, quique.
- @keyframes no CSS também funcionam (o motor controla o tempo).
- PROIBIDO: transition, setTimeout, setInterval, requestAnimationFrame, Date, performance, fetch, URL externa, innerHTML com texto de `p`.
- Tudo entra animado no primeiro 1,2 s e depois fica parado e legível. Movimento com personalidade (máscaras, molas, contadores), sem exagero.
- Prefixe as classes CSS com um prefixo curto e único (ex.: "xq-") e não estilize html, body nem seletores globais.
Responda só o JSON pedido."""
SCHEMA_MODELO = {"type": "object", "properties": {
    "nome": {"type": "string"}, "descricao": {"type": "string"}, "legenda": {"type": "string", "enum": ["baixo", "alto", "nenhuma"]},
    "css": {"type": "string"}, "js": {"type": "string"}}, "required": ["nome", "descricao", "css", "js"]}


def exemplo_do_papel(papel):
    casa = next((m for m in mh.todos(com_codigo=True) if m.get("origem") == "casa" and m.get("papel") == papel), None)
    return casa


def propor_modelo(papel, pedido="", tentativas=2):
    """O Diretor de arte cria um modelo novo com a IA, testa no Chromium e deixa esperando a sua aprovação."""
    import ia
    if papel not in mh.PAPEIS:
        raise ErroAgente("Papel de cena desconhecido.")
    alterar_agente("diretor_arte", status="criando modelo", pedido=pedido[:200], papel=papel, erro="")
    ok_nav, motivo = mh.disponivel()
    if not ok_nav:
        alterar_agente("diretor_arte", status="", erro=f"Não dá para testar modelos novos sem o Chromium: {motivo}")
        return None
    base = exemplo_do_papel(papel)
    campos = mh.PAPEIS[papel][1]
    tid = "ia_" + papel + "_" + H.uid()
    mercado = (estado_agentes().get("espiao") or {}).get("achados") or {}
    conversa = (f"Papel da cena: {papel} ({mh.PAPEIS[papel][0]}).\nCampos de p (todos opcionais; listas são arrays de texto curto): {json.dumps(campos, ensure_ascii=False)}.\n"
                f"Exemplo de valores: {json.dumps((base or {}).get('exemplo') or {}, ensure_ascii=False)}.\n"
                + (f"Pedido do lojista para o estilo: {pedido}\n" if pedido else "Estilo: surpreenda, diferente do modelo de exemplo, mas limpo e premium.\n")
                + (f"Palavras que abrem os vídeos mais vistos do mercado agora: {', '.join(mercado.get('ganchos') or [])}\n" if mercado.get("ganchos") else "")
                + (f"\nModelo de exemplo que já funciona neste motor (não copie o visual, só a forma de usar a API):\n<style>{base['css']}</style>\n<script>{base['js']}</script>" if base else ""))
    erros_ant = []
    for n in range(tentativas):
        pedido_ia = conversa + (("\n\nA versão anterior falhou nestes pontos, corrija: " + "; ".join(erros_ant)) if erros_ant else "")
        try:
            r = ia.gerar_json(SISTEMA_MODELO, pedido_ia, SCHEMA_MODELO, temperatura=1.0)
        except Exception as e:  # noqa: BLE001
            alterar_agente("diretor_arte", status="", erro=f"A IA não respondeu: {str(e)[:150]}")
            return None
        js = re.sub(r"Motor\.modelo\(\s*['\"][^'\"]*['\"]", f'Motor.modelo("{tid}"', str(r.get("js") or ""), count=1)
        css = str(r.get("css") or "")
        erros_ant = mh.validar_codigo(css, js)
        meta = {"id": tid, "nome": str(r.get("nome") or "Modelo novo")[:40], "papel": papel, "descricao": str(r.get("descricao") or "")[:200],
                "legenda": r.get("legenda") if r.get("legenda") in ("baixo", "alto", "nenhuma") else "baixo", "fundo": "",
                "exemplo": (base or {}).get("exemplo") or {}, "origem": "ia", "status": "proposto", "criado": time.time(), "pedido": pedido[:200]}
        if erros_ant:
            continue
        teste = mh.testar({**meta, "css": css, "js": js}, meta["exemplo"], H.ler_json(H.MARCA, {}), H.logo_da_marca())
        if not teste["ok"]:
            erros_ant = teste["problemas"][:4]
            continue
        mh.gravar_arquivo(mh.pasta_ia() / f"{tid}.html", meta, css, js)
        if teste.get("png"):
            mh.miniatura(teste["png"], MINIATURAS / f"{tid}.jpg")
        alterar_agente("diretor_arte", status="", ultimo_modelo=tid, erro="", ultima=time.time())
        return meta
    alterar_agente("diretor_arte", status="", erro="O modelo criado pela IA não passou nos testes: " + "; ".join(erros_ant)[:250])
    return None


def garantir_miniaturas():
    """Foto de cada modelo da casa para a biblioteca (feita uma vez, quando o Chromium existe)."""
    if not mh.disponivel()[0]:
        return
    faltam = [m for m in mh.todos(com_codigo=True) if not (MINIATURAS / f"{m['id']}.jpg").exists()]
    if not faltam:
        return
    with mh.Palco() as palco:
        for m in faltam:
            r = mh.testar(m, None, H.ler_json(H.MARCA, {}), H.logo_da_marca(), palco=palco)
            if r.get("png"):
                mh.miniatura(r["png"], MINIATURAS / f"{m['id']}.jpg")


# ================================================================ o que as telas do CRM recebem
def _ultimo_por_agente(trabalhos):
    vistos = {}
    for t in trabalhos:
        for p in t["passos"]:
            ag = "revisor" if p["agente"] == "revisor_final" else p["agente"]
            if p.get("fim") and (ag not in vistos or p["fim"] > vistos[ag]["fim"]):
                vistos[ag] = {"fim": p["fim"], "resumo": p.get("resumo", ""), "carro": t["pedido"].get("carro", ""), "trabalho": t["id"]}
    return vistos


def painel():
    trabalhos = listar(24)
    est = estado_agentes()
    ultimos = _ultimo_por_agente(trabalhos)
    ok_nav, motivo = mh.disponivel()
    agentes = []
    for a in AGENTES:
        ativo = next((t for t in trabalhos if t.get("status") == "trabalhando" and ("revisor" if t.get("agente_atual") == "revisor_final" else t.get("agente_atual")) == a["id"]), None)
        item = {**a, "ultimo": ultimos.get(a["id"])}
        if ativo:
            item.update(estado="trabalhando", agora=f"{ativo['pedido'].get('carro', '')}", trabalho=ativo["id"])
        elif a.get("continuo"):
            e = est.get(a["id"]) or {}
            item.update(ligado=bool(e.get("ligado")), estado=e.get("status") or ("vigiando" if e.get("ligado") else "parado"), resumo=e.get("resumo", ""),
                        ultima=e.get("ultima"), proxima=e.get("proxima"), erro=e.get("erro", ""))
            if not e.get("ligado"):
                item["estado"] = "parado"
        elif a["id"] == "diretor_arte" and (est.get("diretor_arte") or {}).get("status") == "criando modelo":
            item.update(estado="criando modelo")
        else:
            item["estado"] = "à disposição"
        agentes.append(item)
    da = H.ler_json(AGENTES_ARQ, {}).get("diretor_arte") or {}
    todos = mh.todos()
    return {"agentes": agentes, "trabalhos": [resumo_trabalho(t) for t in trabalhos],
            "recomendacoes": (est.get("estrategista") or {}).get("recomendacoes") or [], "insights": (est.get("estrategista") or {}).get("insights") or [],
            "mercado": (est.get("espiao") or {}).get("achados") or {},
            "modelos": {"total": sum(1 for m in todos if m["status"] == "aprovado"), "propostos": sum(1 for m in todos if m["status"] == "proposto")},
            "diretor_arte": {k: da.get(k) for k in ("status", "erro", "ultimo_modelo")},
            "motor": {"html": ok_nav, "motivo": motivo}, "objetivos": {k: v[0] for k, v in OBJETIVOS.items()}, "formatos": FORMATOS,
            "fila": fila.qsize()}


def _textos(t):
    ped, tipo = t["pedido"], (t.get("brief") or {}).get("tipo")
    return {"formato_txt": FORMATOS.get(ped.get("formato"), "Story"), "objetivo_txt": OBJETIVOS.get(ped.get("objetivo"), OBJETIVOS["auto"])[0],
            "tipo_txt": TITULO_TIPO.get(tipo, "") if tipo else ""}


def resumo_trabalho(t):
    v = t.get("video") or {}
    feitos = sum(1 for p in t["passos"] if p.get("status") == "feito")
    return {"id": t["id"], "status": t["status"], "criado": t.get("criado"), "atualizado": t.get("atualizado"), "pedido": t["pedido"],
            "agente_atual": t.get("agente_atual", ""), "rodada": t.get("rodada", 0), "erro": t.get("erro", ""),
            "passos": [{k: p.get(k) for k in ("agente", "nome", "titulo", "status", "resumo")} for p in t["passos"]], "feitos": feitos,
            "video": {k: v.get(k) for k in ("video", "previa", "capa", "dur")} if v else None, "peca": t.get("peca"),
            "revisao": {"nota": (t.get("revisao") or {}).get("nota")}, "pendente_render": bool(t.get("pendente_render")), **_textos(t)}


def detalhe(tid):
    t = ler(tid)
    if not t:
        return None
    out = {**t, **_textos(t)}
    if t.get("edicao"):
        e = H.ler_json(H.arquivo_edicao(t["edicao"]), None)
        if e:
            out["edicao_estado"] = {k: e.get(k) for k in ("status", "etapa", "erro")}
            out["edicao_estado"]["voz"] = {k: (e.get("voz") or {}).get(k) for k in ("status", "feitas", "total", "erro")}
            out["cenas"] = [{"id": c["id"], "titulo": c.get("titulo", ""), "destaque": c.get("destaque", ""), "detalhe": c.get("detalhe", ""),
                             "fala": c.get("fala", ""), "dur": c.get("dur"), "html": c.get("html"), "papel": (mh.obter((c.get("html") or {}).get("modelo")) or {}).get("papel"),
                             "thumb": _thumb_da_cena(t["pedido"]["pid"], c)} for c in e["cenas"]]
    out["modelos"] = [{k: m.get(k) for k in ("id", "nome", "papel", "origem")} for m in mh.aprovados()]
    out["papeis"] = {k: {"nome": v[0], "campos": v[1]} for k, v in mh.PAPEIS.items()}
    return out


def _thumb_da_cena(pid, c):
    try:
        t = next((x for x in H.midias(pid)["takes"] if x.get("proxy") == c.get("arquivo")), None)
    except Exception:  # noqa: BLE001
        return ""
    return f"/studio/media/{pid}/{t['thumb']}" if t and t.get("thumb") else ""


def _fundo_da_cena(pid, c):
    try:
        pasta = H.pasta_projeto(pid)
        t = next((x for x in H.midias(pid)["takes"] if x.get("proxy") == c.get("arquivo")), None)
        if t and t.get("thumb"):
            return mh.data_uri(pasta / t["thumb"], lado=720, formato="JPEG")
    except Exception:  # noqa: BLE001
        pass
    return ""


def previa(trabalho=None, cena=None, modelo=None, props=None):
    """Página ao vivo (para o iframe isolado do CRM): uma cena de um trabalho ou um modelo da biblioteca com o exemplo."""
    marca = H.ler_json(H.MARCA, {})
    logo = H.logo_da_marca()
    if trabalho:
        t = ler(trabalho)
        e = H.ler_json(H.arquivo_edicao(t["edicao"]), None) if t and t.get("edicao") else None
        c = next((x for x in (e or {}).get("cenas", []) if x["id"] == cena), None)
        if not c or not c.get("html"):
            raise ErroAgente("Cena sem visual ainda.")
        m = mh.obter(modelo or c["html"]["modelo"])
        if not m:
            raise ErroAgente("Modelo não encontrado.")
        arq_voz = ((e.get("voz") or {}).get("arquivos") or {}).get(c["id"]) or {}
        palavras = [[w, round(a + 0.1, 3), round(b + 0.1, 3)] for w, a, b in (arq_voz.get("palavras") or [])]
        dados = props if props is not None else (c["html"]["props"] if not modelo or modelo == c["html"]["modelo"] else m.get("exemplo"))
        return mh.previa(m, dados, marca, logo, fundo=_fundo_da_cena(t["pedido"]["pid"], c), dur=max(float(c.get("dur") or 3), 2.5), palavras=palavras)
    m = mh.obter(modelo)
    if not m:
        raise ErroAgente("Modelo não encontrado.")
    return mh.previa(m, props if props is not None else m.get("exemplo"), marca, logo, dur=3.4)


# ================================================================ rotas
def registrar(app, h):
    """Liga a mesa ao app do Studio (h = o próprio módulo do app: pastas, fila de vídeo e funções)."""
    global H, PASTA, TRABALHOS, AGENTES_ARQ, MINIATURAS
    from flask import abort, jsonify, request, send_from_directory
    H = h
    PASTA = Path(h.DADOS) / "mesa"
    TRABALHOS, MINIATURAS = PASTA / "trabalhos", PASTA / "miniaturas"
    AGENTES_ARQ = PASTA / "agentes.json"
    for p in (TRABALHOS, MINIATURAS, PASTA / "modelos"):
        p.mkdir(parents=True, exist_ok=True)
    mh.DADOS = h.DADOS

    def falha(e, status=400):
        return jsonify(erro=str(e)), status

    @app.get("/api/mesa")
    def mesa_painel():
        return jsonify(painel())

    @app.post("/api/mesa/trabalhos")
    def mesa_criar():
        d = request.get_json(silent=True) or {}
        pid = d.get("pid")
        if not pid and d.get("crm_id"):
            pid = h.projeto_do_crm(d["crm_id"])
            if not pid:
                try:
                    h.sincronizar_topcrm()
                except Exception:  # noqa: BLE001
                    pass
                pid = h.projeto_do_crm(d["crm_id"])
        if not pid or not (h.PROJETOS / h.secure_filename(str(pid)) / "projeto.json").exists():
            return falha("Carro não encontrado no Studio (sincronize o estoque e tente de novo).", 404)
        return jsonify(criar(pid, d.get("formato") or "story", d.get("objetivo") or "auto", d.get("nota") or "", d.get("dados_crm") or {}, d.get("usuario") or ""))

    @app.get("/api/mesa/trabalhos/<tid>")
    def mesa_trabalho(tid):
        t = detalhe(tid)
        return jsonify(t) if t else falha("Trabalho não encontrado.", 404)

    @app.post("/api/mesa/trabalhos/<tid>/<acao>")
    def mesa_acao(tid, acao):
        d = request.get_json(silent=True) or {}
        try:
            if acao == "aprovar":
                return jsonify(ok=True, peca=aprovar(tid, d.get("data") or None, d.get("hora") or ""))
            if acao == "refazer":
                return jsonify(resumo_trabalho(refazer(tid, d.get("agente") or "copywriter", d.get("nota") or "")))
            if acao == "descartar":
                return jsonify(resumo_trabalho(descartar(tid)))
            if acao == "cena":
                return jsonify(resumo_trabalho(editar_cena(tid, str(d.get("cena") or ""), d.get("modelo") or None, d.get("props"))))
        except ErroAgente as e:
            return falha(e)
        abort(404)

    @app.get("/api/mesa/previa")
    def mesa_previa():
        a = request.args
        props = None
        if a.get("props"):
            try:
                props = json.loads(a["props"])
            except ValueError:
                return falha("Campos inválidos.")
        try:
            return jsonify(html=previa(a.get("trabalho") or None, a.get("cena") or None, a.get("modelo") or None, props))
        except ErroAgente as e:
            return falha(e, 404)

    @app.get("/api/mesa/modelos")
    def mesa_modelos():
        itens = []
        for m in mh.todos():
            mini = MINIATURAS / f"{m['id']}.jpg"
            itens.append({**m, "miniatura": f"/studio/mesa/miniatura/{m['id']}.jpg?v={int(mini.stat().st_mtime)}" if mini.exists() else ""})
        da = H.ler_json(AGENTES_ARQ, {}).get("diretor_arte") or {}
        return jsonify(modelos=itens, papeis={k: v[0] for k, v in mh.PAPEIS.items()}, motor=dict(zip(("html", "motivo"), mh.disponivel())),
                       diretor_arte={k: da.get(k) for k in ("status", "erro", "ultimo_modelo", "papel", "pedido")})

    @app.post("/api/mesa/modelos/propor")
    def mesa_propor():
        d = request.get_json(silent=True) or {}
        papel = d.get("papel") or "gancho"
        if papel not in mh.PAPEIS:
            return falha("Papel de cena desconhecido.")
        alterar_agente("diretor_arte", status="criando modelo", papel=papel, pedido=str(d.get("pedido") or "")[:200], erro="")
        fila.put(lambda: propor_modelo(papel, str(d.get("pedido") or "")[:300]))
        return jsonify(ok=True)

    @app.post("/api/mesa/modelos/<mid>/<acao>")
    def mesa_modelo_acao(mid, acao):
        if acao not in ("aprovar", "recusar"):
            abort(404)
        try:
            m = mh.alterar_status(mid, "aprovado" if acao == "aprovar" else "recusado", str((request.get_json(silent=True) or {}).get("motivo") or ""))
        except mh.ErroMotor as e:
            return falha(e)
        return jsonify(m)

    @app.get("/mesa/miniatura/<mid>.jpg")
    def mesa_miniatura(mid):
        return send_from_directory(MINIATURAS, f"{h.secure_filename(mid)}.jpg", max_age=3600)

    @app.post("/api/mesa/agentes/<aid>/<acao>")
    def mesa_agente(aid, acao):
        if aid not in CONTINUOS or acao not in ("rodar", "ligar", "desligar"):
            abort(404)
        if acao == "rodar":
            alterar_agente(aid, status="trabalhando")
            fila.put(CONTINUOS[aid])
        else:
            alterar_agente(aid, ligado=acao == "ligar", **({"status": "parado"} if acao == "desligar" else {"status": "vigiando", "proxima": time.time()}))
        return jsonify(estado_agentes()[aid])


def iniciar():
    """Chamado quando o serviço sobe: retoma trabalhos interrompidos, liga o trabalhador da mesa e o relógio dos contínuos."""
    for t in listar(60):
        if t.get("status") in ABERTOS:
            atual = t.get("agente_atual") or "estrategista"
            fila.put(lambda i=t["id"], a=atual: executar(i, a if a in ORDEM else "estrategista"))
    with trava:
        d = H.ler_json(AGENTES_ARQ, {})
        for aid in CONTINUOS:
            if (d.get(aid) or {}).get("status") == "trabalhando":
                d[aid]["status"] = "vigiando"
        if (d.get("diretor_arte") or {}).get("status") == "criando modelo":
            d["diretor_arte"]["status"] = ""
        H.gravar_json(AGENTES_ARQ, d)
    threading.Thread(target=trabalhador, daemon=True).start()
    threading.Thread(target=relogio, daemon=True).start()
    fila.put(garantir_miniaturas)
