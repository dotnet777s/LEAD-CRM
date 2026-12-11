"""Estúdio de Reels para seminovos — servidor Flask + Google Gemini (plano gratuito)."""
import json
import os
import queue
import random
import re
import shutil
import threading
import time
import uuid
from pathlib import Path


def carregar_env():
    """Lê o arquivo .env (CHAVE=valor) sem dependências extras."""
    for env in (Path(__file__).parent / ".env", Path(__file__).parent.parent / ".env"):  # o .env do CRM serve para os dois
        if not env.exists():
            continue
        for linha in env.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            chave, valor = linha.split("=", 1)
            os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


carregar_env()

from flask import send_file, Flask, abort, jsonify, request, send_from_directory  # noqa: E402
from werkzeug.utils import secure_filename  # noqa: E402

import ia  # noqa: E402
import midia  # noqa: E402
import studio_prompts as sp  # noqa: E402
from prompt import CAMPOS, OUTPUT_SCHEMA, SYSTEM_PROMPT, montar_pedido  # noqa: E402

BASE = Path(__file__).parent                                      # código
DADOS = Path(os.environ.get("STUDIO_DADOS") or BASE / "dados")   # tudo que o Studio produz fica aqui (fora do git)
DADOS.mkdir(parents=True, exist_ok=True)
PROJETOS = DADOS / "projetos"
REFS = DADOS / "referencias"
RENDERS = DADOS / "renders"
for p in (PROJETOS, REFS, RENDERS):
    p.mkdir(exist_ok=True)

app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # takes de estúdio podem ser grandes
trava = threading.RLock()


def uid(prefixo=""):
    return prefixo + uuid.uuid4().hex[:8]


def ler_json(caminho, padrao):
    for n in range(10):  # no Windows, abrir o arquivo no instante em que outra thread o troca dá "permissão negada": espera e tenta de novo
        try:
            return json.loads(Path(caminho).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return padrao
        except PermissionError:
            time.sleep(0.02 * (n + 1))
    return json.loads(Path(caminho).read_text(encoding="utf-8"))


def gravar_json(caminho, dados):
    tmp = Path(f"{caminho}.{uuid.uuid4().hex[:8]}.tmp")  # um temporário por gravação: threads gravando o mesmo arquivo não pisam uma na outra
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    for n in range(10):  # no Windows a troca falha por instantes se outra thread está lendo/trocando o arquivo
        try:
            tmp.replace(caminho)
            return
        except PermissionError:
            time.sleep(0.03 * (n + 1))
    tmp.replace(caminho)


def pasta_projeto(pid):
    p = PROJETOS / secure_filename(pid)
    if not p.is_dir():
        abort(404)
    return p


def midias(pid):
    return ler_json(pasta_projeto(pid) / "midias.json", {"takes": [], "musicas": [], "logo": None})


def alterar_midias(pid, fn):
    with trava:
        m = midias(pid)
        fn(m)
        gravar_json(pasta_projeto(pid) / "midias.json", m)
        return m


def alterar_take(pid, tid, **campos):
    def f(m):
        for t in m["takes"]:
            if t["id"] == tid:
                t.update(campos)
    alterar_midias(pid, f)


def erro(msg, status=400):
    return jsonify(erro=msg), status


@app.errorhandler(ia.ErroIA)
def _erro_ia(e):
    return erro(str(e), e.status)


# ================================================================ páginas

@app.get("/")
def estudio():
    return send_from_directory(BASE / "static" / "studio", "index.html")


@app.get("/copy")
def pagina_copy():
    return send_from_directory(BASE / "static", "copy.html")


@app.get("/media/<pid>/<path:arquivo>")
def media(pid, arquivo):
    return send_from_directory(pasta_projeto(pid), arquivo, conditional=True)


@app.get("/refmedia/<path:arquivo>")
def refmedia(arquivo):
    return send_from_directory(REFS, arquivo, conditional=True)


# ================================================================ copy rápida (página antiga)

@app.post("/api/gerar")
def gerar_copy():
    dados = request.get_json(silent=True) or {}
    faltando = [c for c in ("marca", "modelo", "ano", "preco") if not str(dados.get(c, "")).strip()]
    if faltando:
        return erro(f"Preencha: {', '.join(faltando)}")
    return jsonify(ia.gerar_json(SYSTEM_PROMPT, montar_pedido(dados), OUTPUT_SCHEMA))


# ================================================================ projetos

@app.get("/api/projetos")
def listar_projetos():
    lista = []
    for p in sorted(PROJETOS.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        d = ler_json(p / "projeto.json", None)
        if d:
            lista.append({"id": p.name, "nome": d.get("nome", p.name), "alterado": p.stat().st_mtime})
    return jsonify(lista)


@app.post("/api/projetos")
def criar_projeto():
    d = request.get_json(silent=True) or {}
    return jsonify(id=novo_projeto(d.get("nome") or "Novo vídeo", d.get("carro")))


def novo_projeto(nome, carro=None):
    pid = uid("p")
    pasta = PROJETOS / pid
    for sub in ("takes", "musicas", "narracao", "img"):
        (pasta / sub).mkdir(parents=True)
    dados = {"nome": nome, "criado": time.time(), "estoque": {"status": "disponivel", "entrada": time.strftime("%Y-%m-%d")}}
    if carro:
        dados["carro"] = carro
    gravar_json(pasta / "projeto.json", dados)
    gravar_json(pasta / "midias.json", {"takes": [], "musicas": [], "logo": None})
    return pid


# ================================================================ Estoque (cada carro = um projeto) e estágio de produção

def eh_teste(nome):
    return str(nome or "").lower().startswith("zz")


def ficha_estoque(p):
    """Resumo de um carro do estoque com o estágio de produção de conteúdo."""
    pj = ler_json(p / "projeto.json", {})
    md = ler_json(p / "midias.json", {"takes": []})
    takes = md.get("takes", [])
    pre = pj.get("prerroteiro") or {}
    cal = [e for e in ler_json(CALENDARIO, []) if e.get("projeto") == p.name]
    videos = [e for e in cal if e.get("arquivo")]
    est = pj.get("estoque") or {"status": "disponivel"}
    carro = pj.get("carro") or {}
    analisados = sum(1 for t in takes if t.get("status") == "analisado")
    trabalhando = sum(1 for t in takes if t.get("status") in ("na fila", "processando", "analisando"))
    if est.get("status") == "vendido":
        etapa = "vendido"
    elif not all(str(carro.get(k, "")).strip() for k in ("marca", "modelo", "ano", "preco")):
        etapa = "cadastrar"
    elif not takes:
        etapa = "gravar" if pre else "pre_roteiro"
    elif trabalhando:
        etapa = "processando"
    elif not videos:
        etapa = "editar"
    elif not any(e.get("status") == "postado" for e in cal):
        etapa = "pronto"
    else:
        etapa = "no_ar"
    entrada = est.get("entrada") or time.strftime("%Y-%m-%d", time.localtime(pj.get("criado", time.time())))
    try:
        dias = (time.time() - time.mktime(time.strptime(entrada, "%Y-%m-%d"))) // 86400
    except ValueError:
        dias = 0
    externos = [t for t in takes if t.get("thumb") and re.search(r"frente|frontal|lateral|traseira|extern|exterior|três quartos|3/4|carroceria",
                                                                  str((t.get("analise") or {}).get("resumo", "")), re.I)]
    thumb = next((t.get("thumb") for t in externos + takes if t.get("thumb")), None)  # capa: de preferência o carro por fora
    fotos = ler_json(p / "fotos.json", [])
    if fotos:
        thumb = fotos[0]["mini"]  # a capa das fotos (definida pelo time) é a imagem do carro
    return {
        "fotos": len(fotos), "topcrm": pj.get("topcrm"), "portais": pj.get("portais") or {},
        "unidade": (pj.get("estoque") or {}).get("unidade") or (pj.get("topcrm") or {}).get("unidade") or "",
        "id": p.name, "nome": pj.get("nome"), "carro": carro, "estoque": est, "dias_no_estoque": int(dias), "etapa": etapa,
        "takes": {"total": len(takes), "analisados": analisados, "trabalhando": trabalhando,
                  "planejados": len(pre.get("takes", [])), "feitos_plano": len(pre.get("feitos", []))},
        "thumb": f"/studio/media/{p.name}/{thumb}" if thumb else (pj.get("autocerto_fotos") or [None])[0],
        "tem_prerroteiro": bool(pre), "pre_formato": pre.get("formato_nome"),
        "tem_roteiro": bool(pj.get("roteiro")), "serie": len((pj.get("serie") or {}).get("stories", [])),
        "videos": len(videos), "postados": sum(1 for e in cal if e.get("status") == "postado"),
        "proximos": sorted([{"id": e["id"], "data": e.get("data"), "hora": e.get("hora"), "tipo": e.get("tipo"), "titulo": e.get("titulo"),
                             "status": e.get("status")} for e in cal if e.get("data", "") >= time.strftime("%Y-%m-%d")],
                           key=lambda x: (x["data"], x.get("hora") or ""))[:6],
    }


@app.get("/api/estoque")
def listar_estoque():
    fichas = [ficha_estoque(p) for p in PROJETOS.iterdir() if (p / "projeto.json").exists()
              and not eh_teste(ler_json(p / "projeto.json", {}).get("nome"))]
    ordem = {"cadastrar": 0, "pre_roteiro": 1, "gravar": 2, "processando": 3, "editar": 4, "pronto": 5, "no_ar": 6, "vendido": 9}
    return jsonify(sorted(fichas, key=lambda f: (ordem.get(f["etapa"], 7), -f["dias_no_estoque"])))


@app.post("/api/estoque/importar")
def importar_estoque():
    """Cadastra vários carros de uma vez. Uma linha por carro: marca; modelo; versão; ano; preço; km; cor; câmbio; FIPE."""
    texto = (request.get_json(silent=True) or {}).get("texto", "")
    campos = ["marca", "modelo", "versao", "ano", "preco", "km", "cor", "cambio", "fipe"]
    criados = []
    for linha in texto.splitlines():
        partes = [x.strip() for x in re.split(r"[;\t|]", linha)]
        if len(partes) < 2 or not partes[0]:
            continue
        carro = {k: v for k, v in zip(campos, partes) if v}
        nome = " ".join(x for x in (carro.get("marca"), carro.get("modelo"), carro.get("ano")) if x)
        criados.append(novo_projeto(nome, carro))
    return jsonify(criados=len(criados), ids=criados)


@app.put("/api/estoque/<pid>")
def alterar_estoque(pid):
    """Status de venda (disponível, reservado, vendido) e data de entrada no pátio."""
    pasta = pasta_projeto(pid)
    d = request.get_json(silent=True) or {}
    with trava:
        pj = ler_json(pasta / "projeto.json", {})
        est = pj.get("estoque") or {}
        est.update({k: v for k, v in d.items() if k in ("status", "entrada", "obs", "unidade")})
        if d.get("status") == "vendido":
            est["vendido_em"] = time.strftime("%Y-%m-%d")
        pj["estoque"] = est
        gravar_json(pasta / "projeto.json", pj)
    if d.get("status") == "vendido":  # postagens futuras canceladas e anúncios retirados dos portais
        ao_vender(pid)
    return jsonify(ok=True)


@app.get("/api/projetos/<pid>")
def abrir_projeto(pid):
    pasta = pasta_projeto(pid)
    d = ler_json(pasta / "projeto.json", {})
    d.update(midias(pid))
    d["id"] = pid
    return jsonify(d)


@app.put("/api/projetos/<pid>")
def salvar_projeto(pid):
    pasta = pasta_projeto(pid)
    d = request.get_json(silent=True) or {}
    for k in ("takes", "musicas", "logo", "id"):
        d.pop(k, None)  # mídias são controladas pelo servidor
    with trava:
        atual = ler_json(pasta / "projeto.json", {})
        atual.update(d)
        gravar_json(pasta / "projeto.json", atual)
    return jsonify(ok=True)


DIAS_LIXEIRA = 7


def remover_carro(pid):
    """Carro saiu do estoque: TODO o conteúdo dele sai do Studio (takes, fotos, vozes, edições, vídeos, peças e agenda).
    Vai para dados/lixeira, de onde some de vez depois de 7 dias (take é filmagem original: um engano ainda tem volta)."""
    pasta = pasta_projeto(pid)
    destino = DADOS / "lixeira" / f"{int(time.time())}-{pid}"
    destino.mkdir(parents=True, exist_ok=True)
    registros = {}
    with trava:
        renders = set()
        for nome, arquivo in (("pecas", SUGESTOES), ("agenda", CALENDARIO)):
            lista = ler_json(arquivo, [])
            dele = [x for x in lista if x.get("projeto") == pid]
            if dele:
                registros[nome] = dele
                gravar_json(arquivo, [x for x in lista if x.get("projeto") != pid])
                for x in dele:
                    m = re.match(r"/studio/renders/([\w-]+)/", str(x.get("arquivo") or ""))
                    if m:
                        renders.add(m.group(1))
        for f in EDICOES.glob("*.json"):
            if ler_json(f, {}).get("projeto") == pid:
                renders.add(f.stem)
                (destino / "edicoes").mkdir(exist_ok=True)
                shutil.move(str(f), str(destino / "edicoes" / f.name))
        for jid in renders:
            if (RENDERS / jid).is_dir():
                (destino / "renders").mkdir(exist_ok=True)
                shutil.move(str(RENDERS / jid), str(destino / "renders" / jid))
        if pasta.is_dir():
            shutil.move(str(pasta), str(destino / "projeto"))
        gravar_json(destino / "registros.json", registros)
    print(f"[estoque] conteúdo do carro {pid} removido (lixeira por {DIAS_LIXEIRA} dias)")


def esvaziar_lixeira():
    for p in (DADOS / "lixeira").glob("*"):
        quando = p.name.split("-")[0]
        if p.is_dir() and quando.isdigit() and time.time() - int(quando) > DIAS_LIXEIRA * 86400:
            shutil.rmtree(p, ignore_errors=True)


@app.delete("/api/projetos/<pid>")
def apagar_projeto(pid):
    remover_carro(pid)
    return jsonify(ok=True)


# ================================================================ takes (fila de processamento)

fila = queue.Queue()      # FFmpeg (cópias leves): 1 por vez, para poupar memória
fila_ia = queue.Queue()   # análises da IA: rodam em paralelo e nunca travam o processamento dos takes


def trabalhador(q):
    while True:
        tarefa = q.get()
        try:
            tarefa()
        except Exception as e:  # noqa: BLE001
            print("[fila] erro:", e)
        finally:
            q.task_done()


threading.Thread(target=trabalhador, args=(fila,), daemon=True).start()
for _ in range(2):
    threading.Thread(target=trabalhador, args=(fila_ia,), daemon=True).start()


def processar_take(pid, tid, analisar=True):
    pasta = pasta_projeto(pid)
    t = next(x for x in midias(pid)["takes"] if x["id"] == tid)
    orig = pasta / t["original"]
    try:
        alterar_take(pid, tid, status="processando", etapa="lendo arquivo")
        info = midia.sondar(orig)
        if not info["dur"] or not info["w"]:
            raise RuntimeError("Arquivo de vídeo não reconhecido.")
        alterar_take(pid, tid, dur=info["dur"], w=info["w"], h=info["h"], tem_audio=info["tem_audio"],
                     etapa="criando cópia leve para edição")
        midia.criar_proxy(orig, pasta / "takes" / f"{tid}_proxy.mp4", info)
        pinfo = midia.sondar(pasta / "takes" / f"{tid}_proxy.mp4")
        midia.criar_miniatura(pasta / "takes" / f"{tid}_proxy.mp4", pasta / "takes" / f"{tid}.jpg",
                              min(info["dur"] * 0.3, 3))
        campos = {"proxy": f"takes/{tid}_proxy.mp4", "thumb": f"takes/{tid}.jpg", "fps": midia.fps_saida(info),
                  "w": pinfo["w"], "h": pinfo["h"], "dur": pinfo["dur"] or info["dur"]}
        if info["tem_audio"]:
            midia.extrair_audio(pasta / campos["proxy"], pasta / "takes" / f"{tid}.wav")
            campos["audio"] = f"takes/{tid}.wav"
            campos["fala"] = midia.segmentos_fala(pasta / "takes" / f"{tid}.wav")
        alterar_take(pid, tid, etapa="estabilizando e tratando a cor", **campos)
        aplicar_tratamento(pid, tid)
        alterar_take(pid, tid, etapa="preparando para a IA")
        midia.criar_proxy_ia(orig, pasta / "takes" / f"{tid}_ia.mp4", info["tem_audio"])
        alterar_take(pid, tid, status="pronto", etapa="")
    except Exception as e:  # noqa: BLE001
        alterar_take(pid, tid, status="erro", etapa="", erro=f"Falha ao processar: {str(e)[-200:]}")
        return
    if analisar:
        alterar_take(pid, tid, status="na fila", etapa="aguardando a IA")
        fila_ia.put(lambda: analisar_take(pid, tid))


def aplicar_tratamento(pid, tid, estabilizar=None, cor=None):
    """Tratamento profissional do take: mede o tremor, estabiliza (vidstab) se precisar, corrige exposição/cor
    e dá nitidez. A versão tratada vira a cópia de edição; a cópia crua fica guardada (proxy_bruto)."""
    pasta = pasta_projeto(pid)
    t = next(x for x in midias(pid)["takes"] if x["id"] == tid)
    bruto = pasta / (t.get("proxy_bruto") or t["proxy"])
    estabilizar = estabilizar or t.get("estabilizar") or "auto"
    cor = t.get("corrigir_cor", True) if cor is None else cor
    try:
        pi = midia.sondar(bruto)
        med = midia.medir_tremor(bruto, pi["w"], pi["h"])
        st = midia.medir_cor(bruto, pi["w"], pi["h"], pi["dur"]) if cor else False
        info = midia.sondar(pasta / t["original"])
        versao = int(t.get("versao_trat") or 0) + 1
        destino = pasta / "takes" / f"{tid}_trat{versao}.mp4"
        estab = midia.tratar_take(pasta / t["original"], bruto, destino, info, estabilizar, med["tremor"], st)
        tranco_cru = midia.medir_tranco(bruto, pi["w"], pi["h"])
        tranco = tranco_cru
        if estab:  # estabilizador inteligente: só fica se o resultado medir melhor que o take original
            di = midia.sondar(destino)
            tranco = midia.medir_tranco(destino, di["w"], di["h"])
            if tranco >= tranco_cru * 0.85 and estabilizar != "forte":
                print(f"[tratamento] {tid}: estabilizar piorou/não ajudou ({tranco_cru} → {tranco}); mantendo o movimento original")
                estab = midia.tratar_take(pasta / t["original"], bruto, destino, info, "off", med["tremor"], st)
                tranco = tranco_cru
        antigo = t.get("proxy") if t.get("proxy_bruto") else None
        alterar_take(pid, tid, proxy=f"takes/{destino.name}", proxy_bruto=str(bruto.relative_to(pasta)).replace("\\", "/"),
                     tremor=med["tremor"], estabilizado=estab, estabilizar=estabilizar, corrigir_cor=bool(cor),
                     versao_trat=versao, tratado=True, fps=midia.fps_saida(info), tranco=tranco, tranco_cru=tranco_cru)
        if antigo and antigo != f"takes/{destino.name}":
            (pasta / antigo).unlink(missing_ok=True)
        print(f"[tratamento] {tid}: tremor {med['tremor']} → {'estabilizado' if estab else 'sem estabilização'}, cor {'sim' if cor else 'não'}")
    except Exception as e:  # noqa: BLE001  (sem tratamento o take continua usável com a cópia crua)
        print(f"[tratamento] {tid} falhou: {e}")
        alterar_take(pid, tid, tratado=False, erro_trat=str(e)[-200:])


def analisar_take(pid, tid):
    pasta = pasta_projeto(pid)
    t = next(x for x in midias(pid)["takes"] if x["id"] == tid)
    alterar_take(pid, tid, status="analisando", etapa="a IA está assistindo o take", erro="")
    arquivo = None
    try:
        arquivo = ia.enviar_video(str(pasta / "takes" / f"{tid}_ia.mp4"))
        pedido = f"Duração do take: {t['dur']:.2f} segundos. Nome do arquivo: {t['nome']}."
        pre = ler_json(pasta / "projeto.json", {}).get("prerroteiro")
        if pre:
            pedido += ("\n\nEste take foi gravado seguindo o pré-roteiro abaixo. Identifique a qual take planejado ele corresponde "
                       "(campo take_planejado) e transcreva a fala se houver:\n" + sp.texto_prerroteiro(pre))
        analise = ia.gerar_json(sp.PROMPT_TAKE, [arquivo, pedido], sp.SCHEMA_TAKE, temperatura=0.3)
        for s in analise.get("segmentos", []):
            s["inicio"] = max(0.0, min(float(s["inicio"]), t["dur"] - 0.3))
            s["fim"] = max(s["inicio"] + 0.3, min(float(s["fim"]), t["dur"]))
            for k in ("foco_x", "foco_y", "destaque_x", "destaque_y"):
                s[k] = max(0.0, min(1.0, float(s.get(k, 0.5) or 0.5)))
        alterar_take(pid, tid, status="analisado", etapa="", analise=analise)
    except Exception as e:  # noqa: BLE001
        alterar_take(pid, tid, status="pronto", etapa="", erro=f"Análise da IA falhou: {e}")
    finally:
        if arquivo:
            ia.apagar_arquivo(arquivo)
    try:
        avancar_pecas(pid)  # esteira: Reels que esperavam takes
    except Exception as e:  # noqa: BLE001
        print("[esteira]", e)
    # processo: mídias do carro prontas (todas analisadas, pelo menos 4) e nenhum vídeo ainda → cria o pacote de conversão
    try:
        tks = midias(pid)["takes"]
        if (len([x for x in tks if x.get("proxy")]) >= 4 and not any(x.get("status") in ("na fila", "processando", "analisando") for x in tks)
                and not ler_conteudos(pid) and (ler_json(pasta_projeto(pid) / "projeto.json", {}).get("carro") or {}).get("preco")):
            print(f"[processo] mídias prontas em {pid}: carro pronto para criar vídeos")
    except Exception as e:  # noqa: BLE001
        print("[processo] pacote:", e)


@app.post("/api/projetos/<pid>/takes")
def enviar_takes(pid):
    pasta = pasta_projeto(pid)
    novos = []
    for f in request.files.getlist("arquivos"):
        tid = uid("t")
        ext = Path(f.filename or "video.mp4").suffix.lower() or ".mp4"
        nome_orig = f"takes/{tid}_original{ext}"
        f.save(pasta / nome_orig)
        take = {"id": tid, "nome": f.filename or tid, "original": nome_orig, "status": "na fila",
                "etapa": "aguardando", "dur": 0, "w": 0, "h": 0}
        alterar_midias(pid, lambda m, take=take: m["takes"].append(take))
        fila.put(lambda tid=tid: processar_take(pid, tid))
        novos.append(take)
    return jsonify(novos)


@app.post("/api/projetos/<pid>/takes/<tid>/analisar")
def reanalisar_take(pid, tid):
    alterar_take(pid, tid, status="na fila", etapa="aguardando análise")
    fila_ia.put(lambda: analisar_take(pid, tid))
    return jsonify(ok=True)


@app.delete("/api/projetos/<pid>/takes/<tid>")
def apagar_take(pid, tid):
    pasta = pasta_projeto(pid)
    alterar_midias(pid, lambda m: m.update(takes=[t for t in m["takes"] if t["id"] != tid]))
    for f in (pasta / "takes").glob(f"{tid}*"):
        try:
            f.unlink()
        except OSError:
            pass
    return jsonify(ok=True)


# ================================================================ músicas e logo

@app.post("/api/projetos/<pid>/musicas")
def enviar_musica(pid):
    pasta = pasta_projeto(pid)
    f = request.files.get("arquivo")
    if not f:
        return erro("Envie um arquivo de áudio.")
    mid = uid("m")
    orig = pasta / "musicas" / f"{mid}_orig{Path(f.filename or 'a.mp3').suffix.lower()}"
    f.save(orig)
    try:
        midia.converter_audio(orig, pasta / "musicas" / f"{mid}.wav")
    except Exception as e:  # noqa: BLE001
        return erro(f"Não consegui ler esse áudio: {str(e)[-150:]}")
    orig.unlink(missing_ok=True)
    musica = {"id": mid, "nome": Path(f.filename or mid).stem, "arquivo": f"musicas/{mid}.wav"}
    alterar_midias(pid, lambda m: m["musicas"].append(musica))
    return jsonify(musica)


@app.delete("/api/projetos/<pid>/musicas/<mid>")
def apagar_musica(pid, mid):
    alterar_midias(pid, lambda m: m.update(musicas=[x for x in m["musicas"] if x["id"] != mid]))
    (pasta_projeto(pid) / "musicas" / f"{mid}.wav").unlink(missing_ok=True)
    return jsonify(ok=True)


@app.post("/api/projetos/<pid>/logo")
def enviar_logo(pid):
    f = request.files.get("arquivo")
    if not f:
        return erro("Envie uma imagem.")
    nome = f"img/logo_{uid()}{Path(f.filename or 'l.png').suffix.lower()}"
    f.save(pasta_projeto(pid) / nome)
    alterar_midias(pid, lambda m: m.update(logo=nome))
    return jsonify(logo=nome)


# ================================================================ montagem com IA

def pedido_montagem(proj, takes, refs):
    carro = proj.get("carro", {})
    b = proj.get("briefing", {})
    linhas = ["# Dados do carro (use somente isto)"]
    for chave, rotulo in CAMPOS:
        v = str(carro.get(chave, "")).strip()
        if v:
            linhas.append(f"- {rotulo}: {v}")
    if carro.get("aceita_troca"):
        linhas.append("- Aceita troca: sim")
    if carro.get("financia"):
        linhas.append("- Financia: sim")
    linhas += [
        "\n# Briefing",
        f"- Duração alvo: {b.get('duracao') or 30} segundos (nunca passe disso)",
        f"- Formato: {b.get('formato') or 'Locução em off com imagens do carro'}",
        f"- Destino: {b.get('destino') or 'Reels'}" + (" (vídeo curto de 12-18 s COM narração curta e direta — 1 frase por cena —, texto grande, espaço livre no topo e na base para stickers)" if b.get("destino") == "Stories" else " (criativo de anúncio pago 15-22 s: gancho, prova, preço/condição e CTA com incentivo)" if b.get("destino") == "Anúncio" else ""),
        f"- Tom: {b.get('tom') or 'Automático'}",
        f"- Ritmo de edição: {b.get('ritmo') or 'Dinâmico (2 a 3 planos por cena, ~1 corte a cada 1-1,5 s)'}",
        f"- Público: {b.get('publico') or 'defina você'}",
    ]
    if str(carro.get("observacoes", "")).strip():
        linhas.append(f"- Observações do vendedor: {carro['observacoes']}")
    if proj.get("prerroteiro"):
        linhas += ["\n# PRÉ-ROTEIRO (o que foi planejado e gravado) — siga este plano: mesma ideia, gancho, estrutura e falas;"
                   " use os takes de acordo com o take planejado que cada um corresponde",
                   sp.texto_prerroteiro(proj["prerroteiro"])]
    linhas += ["\n# Takes disponíveis (catálogo)", sp.catalogo_takes(takes)]
    r = sp.resumo_referencias(refs)
    if r:
        linhas += ["\n# Referências: anúncios que estão vendendo (aplique os padrões)", r]
    linhas.append(sp.texto_marca(ler_json(MARCA, {})))
    linhas.append("\nMonte o vídeo completo: cenas na ordem, com take, trecho, narração, texto, "
                  "animação, transição, sfx e movimento. Depois a legenda, hashtags, textos do anúncio, "
                  "ganchos alternativos e alertas.")
    return "\n".join(linhas)


HISTORICO = DADOS / "historico.json"


def escolher_formato(pedido, evitar):
    """Formato pedido, ou rodízio: sorteia entre os menos usados recentemente."""
    if pedido in sp.FORMATOS:
        return pedido
    hist = ler_json(HISTORICO, [])
    recentes = [h.get("formato") for h in hist[-6:]] + list(evitar or [])
    candidatos = [k for k in sp.FORMATOS if k not in recentes] or [k for k in sp.FORMATOS if k not in recentes[-2:]]
    if not candidatos:
        candidatos = list(sp.FORMATOS)
    usos = {k: sum(1 for h in hist if h.get("formato") == k) for k in candidatos}
    menor = min(usos.values())
    return random.choice([k for k in candidatos if usos[k] == menor])


def validar_planos(cenas, takes):
    """Garante takes válidos e tempos dentro do take (nunca cartão vazio quando há takes)."""
    por_id = {t["id"]: t for t in takes}
    for ic, c in enumerate(cenas):
        planos = []
        for pl in c.get("planos") or []:
            t = por_id.get(pl.get("take_id"))
            if not t and takes:
                t = takes[(len(planos) + ic) % len(takes)]
                pl["take_id"], pl["inicio"] = t["id"], 0.0
            if t:
                pl["inicio"] = max(0.0, min(float(pl.get("inicio") or 0), t["dur"] - 0.3))
                pl["fim"] = max(pl["inicio"] + 0.3, min(float(pl.get("fim") or t["dur"]), t["dur"]))
            else:
                pl["take_id"] = ""
            pl["foco_x"] = max(0.0, min(1.0, float(pl.get("foco_x", 0.5))))
            pl["duracao_seg"] = max(0.25, float(pl.get("duracao_seg") or 1.0))
            planos.append(pl)
        c["planos"] = planos or [{"take_id": "", "inicio": 0, "fim": 0, "foco_x": 0.5, "movimento": "deriva", "rampa": "nenhuma",
                                  "punch": False, "impacto": False, "duracao_seg": float(c.get("duracao_seg") or 2), "transicao": "corte"}]
        for k in ("callout_x", "callout_y"):
            c[k] = max(0.0, min(1.0, float(c.get(k) or 0.5)))
    return cenas


@app.post("/api/projetos/<pid>/takes/<tid>/tratamento")
def refazer_tratamento(pid, tid):
    d = request.get_json(silent=True) or {}
    est = d.get("estabilizar") if d.get("estabilizar") in ("auto", "forte", "off") else None
    cor = d.get("cor") if isinstance(d.get("cor"), bool) else None
    antes = next((x.get("status") for x in midias(pid)["takes"] if x["id"] == tid), "pronto")
    antes = antes if antes in ("pronto", "analisado") else "pronto"
    alterar_take(pid, tid, status="processando", etapa="estabilizando e tratando a cor")

    def job():
        aplicar_tratamento(pid, tid, est, cor)
        alterar_take(pid, tid, status=antes, etapa="")
    fila.put(job)
    return jsonify(ok=True)


@app.post("/api/projetos/<pid>/tratar_todos")
def tratar_todos(pid):
    """Aplica o tratamento nos takes que ainda não têm (takes enviados antes desta versão)."""
    n = 0
    forcar = bool((request.get_json(silent=True) or {}).get("forcar"))
    for t in midias(pid)["takes"]:
        if t.get("proxy") and (forcar or not t.get("tratado") or not t.get("estabilizado")) and t.get("status") in ("pronto", "analisado", "erro"):
            st = t.get("status")
            alterar_take(pid, t["id"], status="processando", etapa="estabilizando e tratando a cor")

            def job(i=t["id"], s=st):
                aplicar_tratamento(pid, i)
                alterar_take(pid, i, status=s, etapa="")
            fila.put(job)
            n += 1
    return jsonify(enfileirados=n)


@app.post("/api/projetos/<pid>/serie")
def gerar_serie(pid):
    pasta = pasta_projeto(pid)
    proj = ler_json(pasta / "projeto.json", {})
    carro = proj.get("carro", {})
    faltando = [c for c in ("marca", "modelo", "ano", "preco") if not str(carro.get(c, "")).strip()]
    if faltando:
        return erro(f"Preencha os dados do carro: {', '.join(faltando)}")
    n = max(2, min(6, int((request.get_json(silent=True) or {}).get("n") or 4)))
    takes = [t for t in midias(pid)["takes"] if t.get("proxy")]
    refs = ler_json(REFS / "refs.json", [])
    pedido = pedido_montagem(proj, takes, refs)
    pedido += f"\n\nCrie uma SÉRIE de {n} STORIES deste carro, para postar em dias diferentes. Cada story com 3 a 5 cenas curtas.\n"
    serie = ia.gerar_json(sp.PROMPT_SERIE, pedido, sp.SCHEMA_SERIE, temperatura=1.0)
    for st in serie.get("stories", []):
        validar_planos(st.get("cenas", []), takes)
    serie["criado"] = time.time()
    with trava:
        atual = ler_json(pasta / "projeto.json", {})
        atual["serie"] = serie
        gravar_json(pasta / "projeto.json", atual)
    return jsonify(serie)


@app.post("/api/projetos/<pid>/prerroteiro")
def gerar_prerroteiro(pid):
    pasta = pasta_projeto(pid)
    proj = ler_json(pasta / "projeto.json", {})
    carro = proj.get("carro", {})
    faltando = [c for c in ("marca", "modelo", "ano", "preco") if not str(carro.get(c, "")).strip()]
    if faltando:
        return erro(f"Preencha os dados do carro: {', '.join(faltando)}")
    corpo = request.get_json(silent=True) or {}
    pedido_fmt = corpo.get("formato") or (proj.get("briefing") or {}).get("formato_roteiro") or "auto"
    evitar = list(corpo.get("evitar") or [])
    if (proj.get("prerroteiro") or {}).get("formato"):
        evitar.append(proj["prerroteiro"]["formato"])  # pedir de novo = outra ideia
    formato = escolher_formato(pedido_fmt, evitar if pedido_fmt == "auto" else None)
    b = proj.get("briefing") or {}
    pedido = pedido_montagem(proj, [], []).split("\n# Takes disponíveis")[0]
    pedido += sp.instrucao_formato(formato, ler_json(HISTORICO, [])[-6:])
    if corpo.get("ideia"):
        pedido += "\n# IDEIA DEFINIDA PELO TIME (siga a ideia; pode melhorar a execução):\n" + str(corpo["ideia"])[:2000] + "\n"
    quem = {"apresentador": "Apresentador falando para a câmera (vendedor da loja) + takes do carro",
            "off": "Locução em off com imagens do carro"}.get(corpo.get("quem"), b.get("formato") or "Locução em off com imagens do carro")
    if corpo.get("quem") in ("apresentador", "off"):
        with trava:
            atual = ler_json(pasta / "projeto.json", {})
            atual.setdefault("briefing", {})["formato"] = quem
            gravar_json(pasta / "projeto.json", atual)
    pedido += (f"\n# Gravação\n- Quem aparece: {quem}\n"
               f"- Equipamento: {corpo.get('equipamento') or 'celular (com ou sem gimbal) no estúdio da loja'}\n"
               "\nCrie o pré-roteiro completo deste vídeo: conceito, gancho, estrutura, lista de takes na ordem de gravação, "
               "falas (se houver apresentador) ou narração em off, preparação do carro, câmera/luz e dicas.")
    pre = ia.gerar_json(sp.PROMPT_PRE, pedido, sp.SCHEMA_PRE, temperatura=1.0)
    pre["formato"] = formato
    pre["formato_nome"] = sp.FORMATOS[formato]["nome"]
    pre["criado"] = time.time()
    with trava:
        atual = ler_json(pasta / "projeto.json", {})
        atual["prerroteiro"] = pre
        gravar_json(pasta / "projeto.json", atual)
    return jsonify(pre)


@app.get("/api/formatos")
def listar_formatos():
    return jsonify({k: v["nome"] for k, v in sp.FORMATOS.items()})


# ---------------------------------------------------------------- checagem de fatos: nada que não esteja na ficha do carro

AFIRMACOES = [  # (o que a IA escreveu, o que precisa existir na ficha para poder afirmar)
    (r"ipva", r"ipva"),
    (r"laudo|cautelar|vistoria|perícia|pericia", r"laudo|cautelar|vistoria|perícia|pericia"),
    (r"garantia", r"garantia"),
    (r"[úu]nico dono|primeiro dono", r"[úu]nico dono|primeiro dono"),
    (r"revis(ad|õ|o|ões|oes)", r"revis"),
    (r"chave reserva|manual do propriet", r"chave reserva|manual"),
    (r"tanque cheio", r"tanque"),
    (r"transfer[êe]ncia (gr[áa]tis|inclusa|por nossa)", r"transfer"),
    (r"blindad", r"blind"),
    (r"pneus? novos?", r"pneu"),
    (r"sem detalhes|zero detalhe|impec[áa]vel|nunca bateu|sem batida|sem retoque", r"bateu|batida|retoque|impec|detalhe"),
    (r"aprova(ção|cao|do) (garantid|na hora|imediat)|sem consulta", r"aprova"),
]


def _numeros_validos(carro):
    vals = set()
    for k in ("preco", "fipe", "entrada", "parcela", "km"):
        for n in re.findall(r"\d[\d.,]*", str(carro.get(k, ""))):
            d = re.sub(r"\D", "", n.split(",")[0])
            if d:
                vals.add(int(d))
    return vals


def limpar_tela(t):
    """Tira linhas vazias e separadores sobrando depois de remover frases."""
    partes = [x.strip() for x in t.split("\n")]
    partes = [re.sub(r"^\|\s*|\s*\|$", "", re.sub(r"(\|\s*){2,}", "| ", x)).strip() for x in partes]
    return "\n".join(x for x in partes if x)


def checar_fatos(roteiro, carro, extra=""):
    """Remove de cada cena as frases (tela e narração) que afirmam algo que não está na ficha. Devolve o que foi removido.
    `extra`: fatos verdadeiros além da ficha (condições da loja, itens de série da versão)."""
    ficha = (" ".join(str(v) for v in carro.values()) + " " + extra).lower()
    nums = _numeros_validos(carro)
    km = int(re.sub(r"\D", "", str(carro.get("km", ""))) or 0)
    removidos = []

    def invalida(frase):
        f = frase.lower().replace("*", "")
        for diz, precisa in AFIRMACOES:
            if re.search(diz, f) and not re.search(precisa, ficha):
                return True
        for m in re.finditer(r"(\d{1,3})(?:[.,](\d{3}))?\s*(mil)?\s*(km|quil[ôo]metro)", f):  # km diferente da ficha
            v = int(m.group(1)) * (1000 if (m.group(3) or m.group(2)) else 1) + (int(m.group(2)) if m.group(2) else 0) - (int(m.group(1)) * 1000 if m.group(2) else 0)
            v = int(m.group(1) + (m.group(2) or "")) if m.group(2) else v
            if km and abs(v - km) > km * 0.1:
                return True
        for m in re.finditer(r"r\$\s*(\d[\d.]*)", f):  # preço/valor que não está na ficha
            v = int(re.sub(r"\D", "", m.group(1)) or 0)
            if v >= 1000 and nums and not any(abs(v - n) <= max(5, n * 0.002) for n in nums):
                return True
        return False

    for c in roteiro.get("cenas", []):
        tela = c.get("texto_tela") or ""
        linhas = re.split(r"(\n|\|)", tela)
        boas = [l for l in linhas if l in ("\n", "|") or not invalida(l)]
        if len(boas) != len(linhas):
            removidos += [l.strip() for l in linhas if l not in ("\n", "|") and invalida(l)]
            c["texto_tela"] = limpar_tela("".join(boas))
        narr = c.get("narracao") or ""
        frases = re.split(r"(?<=[.!?])\s+", narr)
        ok = [f for f in frases if not invalida(f)]
        if len(ok) != len(frases):
            removidos += [f for f in frases if invalida(f)]
            c["narracao"] = " ".join(ok)
    if removidos:
        print("[fatos] removido por não estar na ficha:", removidos)
    roteiro["fatos_removidos"] = removidos
    return removidos


NOTA_MINIMA = 80
CRITERIOS_REVISAO = [
    ("Gancho", "Para o scroll no 1º segundo? Específico, sem 'olá pessoal'? REGRA DA LOJA: o gancho e a 1ª cena NÃO podem falar de preço/valor/FIPE (se falar, nota máxima 3)."),
    ("Clareza da oferta", "Modelo, versão e preço ficam claros (e o preço é falado de forma natural, depois da apresentação)?"),
    ("Tempo", "A fala cabe na duração sem atropelar? Frases curtas, uma ideia por cena?"),
    ("Voz da loja", "Soa como a loja (pernambucana, especialista, direta) e não como locutor genérico?"),
    ("Persuasão", "Usa gatilhos com honestidade (escassez real, especificidade, ancoragem)?"),
    ("CTA", "Um único CTA claro, SEMPRE para o WhatsApp (direct/link/perfil = nota máxima 5), com motivo para chamar agora?"),
    ("Conformidade", "Não inventa dados (FIPE, parcela, km, itens fora da ficha, estado de conservação sem dado), sem superlativo falso, ok com Meta Ads? Dado inventado = nota máxima 3. As condições da loja e a ficha da versão são verdadeiras; prometer aprovação de crédito não."),
    ("Originalidade", "Foge dos ganchos/ângulos usados recentemente?"),
]
SCHEMA_REVISAO = {"type": "object", "properties": {
    "criterios": {"type": "array", "items": {"type": "object", "properties": {"nome": {"type": "string"}, "nota": {"type": "number"}, "comentario": {"type": "string"}},
                                             "required": ["nome", "nota", "comentario"]}},
    "correcoes": {"type": "array", "items": {"type": "string"}}, "veredito": {"type": "string"}}, "required": ["criterios", "correcoes", "veredito"]}


def revisar_roteiro(roteiro, proj, tipo):
    """Revisor exigente (método do TopCRM): nota 0–100 em 8 critérios + correções concretas. Falha da IA → None (não bloqueia)."""
    entrada = {"tipo": tipo, "carro": {k: (proj.get("carro") or {}).get(k) for k in ("marca", "modelo", "versao", "ano", "preco")},
               "condicoes_da_loja": ler_json(MARCA, {}).get("condicoes_loja", []),
               "ganchos_recentes_para_nao_repetir": [h.get("gancho") for h in ler_json(HISTORICO, [])[-10:]],
               "roteiro": [{k: c.get(k) for k in ("narracao", "texto_tela")} for c in roteiro.get("cenas", [])],
               "criterios": [{"nome": n, "pergunta": q} for n, q in CRITERIOS_REVISAO]}
    try:
        rev = ia.gerar_json("Você é um revisor exigente de anúncios em vídeo (Meta Ads) para lojas de seminovos. Avalie com frieza, como quem paga "
                            "pela mídia: o que faz parar de rolar, entender a oferta e chamar no WhatsApp. Nota de 0 a 10 por critério e correções "
                            "CONCRETAS (reescreva a frase). Não elogie à toa.", "Revise este roteiro (JSON):\n" + json.dumps(entrada, ensure_ascii=False),
                            SCHEMA_REVISAO, temperatura=0.2)
    except Exception as e:  # noqa: BLE001
        print("[revisão] falhou:", e)
        return None
    notas = [max(0.0, min(10.0, float(c.get("nota") or 0))) for c in rev.get("criterios", [])]
    rev["nota"] = round(sum(notas) / len(notas) * 10) if notas else None
    print(f"[revisão] nota {rev['nota']}: {rev.get('veredito', '')[:100]}")
    return rev


@app.post("/api/projetos/<pid>/montar")
def montar(pid):
    proj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    faltando = [c for c in ("marca", "modelo", "ano", "preco") if not str(proj.get("carro", {}).get(c, "")).strip()]
    if faltando:
        return erro(f"Preencha os dados do carro: {', '.join(faltando)}")
    return jsonify(gerar_roteiro(pid, request.get_json(silent=True) or {}))


DURACAO_TIPO = {"Stories": 15, "Reels": 30, "Anúncio": 20}


def gerar_roteiro(pid, corpo):
    """Roteiro completo (cenas, planos, falas, textos) para um vídeo do carro.
    corpo: formato, evitar, destino (Reels/Stories/Anúncio), direcao (pauta/agenda que originou o conteúdo)."""
    pasta = pasta_projeto(pid)
    proj = ler_json(pasta / "projeto.json", {})
    carro = proj.get("carro", {})
    if corpo.get("destino"):
        proj["briefing"] = {**(proj.get("briefing") or {}), "destino": corpo["destino"],
                            "duracao": DURACAO_TIPO.get(corpo["destino"], 30)}
    takes = [t for t in midias(pid)["takes"] if t.get("proxy")]
    for t in takes:  # takes antigos: voz limpa + mapa de fala (para corte de pausas e legenda sincronizada)
        if t.get("audio") and "fala" not in t:
            try:
                midia.extrair_audio(pasta / t["proxy"], pasta / t["audio"])
                t["fala"] = midia.segmentos_fala(pasta / t["audio"])
                alterar_take(pid, t["id"], fala=t["fala"])
            except Exception as e:  # noqa: BLE001
                print("[fala] falhou:", e)
    refs = ler_json(REFS / "refs.json", [])
    pre = proj.get("prerroteiro") or {}
    if pre.get("formato") and not corpo.get("formato") and not corpo.get("evitar"):
        pedido_fmt = pre["formato"]  # o vídeo segue o formato que foi planejado e gravado
    else:
        pedido_fmt = corpo.get("formato") or (proj.get("briefing") or {}).get("formato_roteiro") or "auto"
    formato = escolher_formato(pedido_fmt, corpo.get("evitar"))
    hist = ler_json(HISTORICO, [])
    estilos_recentes = [h.get("opcionais") for h in hist[-2:] if h.get("opcionais")]
    extra = sp.instrucao_formato(formato, hist[-8:])
    if estilos_recentes:
        extra += f"\nPara os opcionais, NÃO use os estilos {estilos_recentes} (usados nos últimos vídeos); escolha outro de {sp.ESTILOS_OPCIONAIS}.\n"
    # rodízio de como a prova e o preço aparecem (para o miolo não ficar igual)
    ult = hist[-1] if hist else {}
    prova = random.choice([p for p in sp.ESTILOS_PROVA if p != ult.get("prova")] or sp.ESTILOS_PROVA)
    preco = random.choice([p for p in sp.ESTILOS_PRECO if p != ult.get("preco")] or sp.ESTILOS_PRECO)
    extra += f"\nNeste vídeo, apresente a PROVA (km/procedência) assim: {prova}.\nApresente o PREÇO assim: {preco}.\n"
    frases = [f for h in hist[-6:] for f in h.get("frases", [])]
    if frases:
        extra += "\nFrases de tela já usadas recentemente (NÃO repita nem parafraseie de perto):\n" + "\n".join(f"- {f}" for f in frases[-30:]) + "\n"
    extra += f"\nSemente criativa deste vídeo: {random.randint(1000, 9999)} (use para variar escolhas de palavras, ordem de planos e transições).\n"
    if corpo.get("direcao"):
        extra += ("\n# ESTE VÍDEO JÁ TEM PAUTA DEFINIDA (siga a ideia, o gancho e o CTA; adapte aos takes):\n" + str(corpo["direcao"])[:2500] + "\n")
    extra += ("\n# FATOS (regra absoluta): só afirme procedência, km, preço, IPVA, laudo, garantia, revisões, dono e ofertas que estejam"
              " LITERALMENTE nos dados do carro acima. Se não está na ficha, não existe. Na dúvida, fale do que se vê nos takes.\n")
    marca = ler_json(MARCA, {})
    fv = proj.get("ficha_versao") or {}
    fatos_extra = " ".join(marca.get("condicoes_loja", []) + fv.get("itens_serie", []) + fv.get("selos", []) + [fv.get("motor", ""), fv.get("cambio", "")])
    if fv.get("itens_serie"):
        extra += "\n# FICHA DA VERSÃO (itens de série pesquisados, verdadeiros): " + "; ".join(fv.get("itens_serie", [])[:14]) + "\n"
    roteiro = ia.gerar_json(sp.PROMPT_MONTAGEM, pedido_montagem(proj, takes, refs) + extra, sp.SCHEMA_MONTAGEM, temperatura=1.1)
    checar_fatos(roteiro, carro, fatos_extra)
    rev = revisar_roteiro(roteiro, proj, corpo.get("destino") or (proj.get("briefing") or {}).get("destino") or "Reels")
    if rev and rev.get("nota") is not None and rev["nota"] < NOTA_MINIMA:  # abaixo da nota: reescreve com as correções
        print(f"[revisão] nota {rev['nota']} < {NOTA_MINIMA}: reescrevendo")
        try:
            novo = ia.gerar_json(sp.PROMPT_MONTAGEM, pedido_montagem(proj, takes, refs) + extra
                                 + "\n# REVISÃO DO ROTEIRO ANTERIOR (corrija TUDO isto nesta versão):\n- " + "\n- ".join(rev.get("correcoes", [])),
                                 sp.SCHEMA_MONTAGEM, temperatura=0.9)
            checar_fatos(novo, carro, fatos_extra)
            rev2 = revisar_roteiro(novo, proj, corpo.get("destino") or "Reels")
            if not rev2 or rev2.get("nota") is None or rev2["nota"] >= rev["nota"]:
                roteiro, rev = novo, (rev2 or rev)
        except Exception as e:  # noqa: BLE001
            print("[revisão] reescrita falhou:", e)
    if rev:
        roteiro["revisao"] = rev
    roteiro["formato"] = formato
    roteiro["formato_nome"] = sp.FORMATOS[formato]["nome"]
    opc = next((c["estilo_texto"] for c in roteiro.get("cenas", []) if c.get("estilo_texto") in sp.ESTILOS_OPCIONAIS), None)
    with trava:
        hist = ler_json(HISTORICO, [])
        gancho = next((c.get("texto_tela") or c.get("narracao") for c in roteiro.get("cenas", [])), "")
        hist.append({"formato": formato, "gancho": (gancho or "")[:120], "angulo": roteiro.get("angulo_de_venda", "")[:160],
                     "opcionais": opc, "prova": prova, "preco": preco,
                     "frases": [c.get("texto_tela", "")[:80] for c in roteiro.get("cenas", []) if c.get("texto_tela")][:8],
                     "carro": f"{carro.get('marca', '')} {carro.get('modelo', '')}", "quando": time.time()})
        gravar_json(HISTORICO, hist[-60:])
    por_id = {t["id"]: t for t in takes}
    rodizio = [t for t in takes]
    for c in roteiro.get("cenas", []):
        planos = []
        for pl in c.get("planos") or []:
            t = por_id.get(pl.get("take_id"))
            if not t and rodizio:  # a IA deixou sem take: usa um take real (nunca cartão vazio quando há takes)
                t = rodizio[(len(planos) + roteiro["cenas"].index(c)) % len(rodizio)]
                pl["take_id"], pl["inicio"] = t["id"], 0.0
            if not t:
                pl["take_id"] = ""
            else:
                pl["inicio"] = max(0.0, min(float(pl["inicio"]), t["dur"] - 0.3))
                pl["fim"] = max(pl["inicio"] + 0.3, min(float(pl["fim"]), t["dur"]))
            pl["foco_x"] = max(0.0, min(1.0, float(pl.get("foco_x", 0.5))))
            pl["duracao_seg"] = max(0.25, float(pl.get("duracao_seg") or 1.0))
            planos.append(pl)
        if not planos:
            planos = [{"take_id": "", "inicio": 0, "fim": 0, "foco_x": 0.5, "movimento": "deriva", "rampa": "nenhuma",
                       "punch": False, "impacto": False, "duracao_seg": float(c.get("duracao_seg") or 2), "transicao": "corte"}]
        c["planos"] = planos
        for k in ("callout_x", "callout_y"):
            c[k] = max(0.0, min(1.0, float(c.get(k) or 0.5)))
    return roteiro


# ================================================================ narração

def salvar_wav(pid, wav, tempo=1.0, tratado=False):
    import locucao
    if not tratado:  # a voz do motor novo (voz.py) já vem com o tratamento de rádio
        wav = locucao.tratar(wav, tempo=tempo)  # tratamento de rádio: presença, compressão e volume padrão
    nome = f"narracao/{uid('n')}.wav"
    (pasta_projeto(pid) / nome).write_bytes(wav)
    return {"url": nome, "dur": round(midia.duracao_wav(wav), 3)}


@app.post("/api/projetos/<pid>/narrar")
def narrar(pid):
    d = request.get_json(silent=True) or {}
    return jsonify(narrar_linhas(pid, d.get("linhas", []), d.get("voz"), d.get("estilo")))


def narrar_linhas(pid, linhas, voz=None, estilo=None, estilo_voz="vinheta"):
    """Locução humanizada: cada fala recebe uma direção de interpretação conforme o papel (abertura, corpo, preço, chamada final)."""
    import locucao
    linhas = [str(x or "").replace("*", "").strip() for x in linhas]  # *destaques* só valem na tela
    validas = [(i, l) for i, l in enumerate(linhas) if l]
    saida = [None] * len(linhas)
    for k, (i, l) in enumerate(validas):
        v, direcao = locucao.direcao(estilo_voz, locucao.papel_da_fala(l, k, len(validas)), estilo or "")
        saida[i] = salvar_wav(pid, ia.narrar(l, voz or v, direcao))
    return saida


# ================================================================ referências (Biblioteca de Anúncios)

def analisar_referencia(rid):
    refs = ler_json(REFS / "refs.json", [])
    r = next((x for x in refs if x["id"] == rid), None)
    if not r:
        return

    def atualizar(**campos):
        with trava:
            lst = ler_json(REFS / "refs.json", [])
            for x in lst:
                if x["id"] == rid:
                    x.update(campos)
            gravar_json(REFS / "refs.json", lst)

    atualizar(status="analisando", erro="")
    arquivo = None
    try:
        if r.get("casa"):
            contexto = (f"VÍDEO DA PRÓPRIA LOJA ({ler_json(MARCA, {}).get('nome') or 'nossa loja'}): estude a identidade — cores, fontes, "
                        f"bordões, jeito do apresentador, estrutura.\nTipo: {r.get('tipo') or '?'}\n"
                        f"Resultados: {r.get('visualizacoes') or '?'} visualizações, {r.get('mensagens') or '?'} mensagens/contatos\n")
        else:
            contexto = ""
        contexto += (f"Anunciante: {r.get('anunciante') or '?'}\nNo ar há: {r.get('dias') or '?'} dias\n"
                    f"Versões/variações do anúncio: {r.get('variacoes') or '?'}\nLink: {r.get('link') or '-'}\n"
                    f"Texto do anúncio: {r.get('texto') or '-'}\nObservações: {r.get('obs') or '-'}")
        conteudo = contexto
        link = r.get("link") or ""
        if not r.get("video") and re.search(r"(youtube\.com/(watch|shorts)|youtu\.be/)", link):
            conteudo = [ia.parte_youtube(link), contexto]  # o Gemini assiste direto do YouTube
        elif r.get("video"):
            ia_path = REFS / f"{rid}_ia.mp4"
            info = midia.sondar(REFS / r["video"])
            midia.criar_proxy_ia(REFS / r["video"], ia_path, info["tem_audio"])
            arquivo = ia.enviar_video(str(ia_path))
            conteudo = [arquivo, contexto]
        analise = ia.gerar_json(sp.PROMPT_REFERENCIA, conteudo, sp.SCHEMA_REFERENCIA, temperatura=0.4)
        atualizar(status="analisado", analise=analise)
        sintese_automatica()
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        n = int(r.get("tentativas") or 0) + 1
        if n <= 8 and re.search(r"Limite|sobrecarregado|conexão|client has been closed", msg):
            # cota grátis do Gemini/instabilidade: volta para a fila e tenta de novo mais tarde
            atualizar(status="na fila", tentativas=n, erro="")
            threading.Timer(120 * n, lambda: fila_ia.put(lambda: analisar_referencia(rid))).start()
        else:
            atualizar(status="erro", erro=msg[:300])
    finally:
        if arquivo:
            ia.apagar_arquivo(arquivo)


# ================================================================ Calendário editorial + plano piloto

CALENDARIO = DADOS / "calendario.json"
PLANO = BASE / "plano_piloto.json"
DIAS_SEMANA = ["Segunda", "Terça", "Quarta", "Quinta", "Sexta", "Sábado", "Domingo"]


@app.get("/api/plano")
def obter_plano():
    return jsonify(ler_json(PLANO, {}))


@app.get("/api/calendario")
def listar_calendario():
    return jsonify(ler_json(CALENDARIO, []))


@app.post("/api/calendario")
def criar_entradas():
    d = request.get_json(silent=True) or {}
    novas = d if isinstance(d, list) else [d]
    with trava:
        cal = ler_json(CALENDARIO, [])
        for e in novas:
            e.setdefault("id", uid("e"))
            e.setdefault("status", "planejado")
            e.setdefault("criado", time.time())
            cal = [x for x in cal if x["id"] != e["id"]] + [e]
        gravar_json(CALENDARIO, cal)
    return jsonify(novas)


@app.put("/api/calendario/<eid>")
def alterar_entrada(eid):
    d = request.get_json(silent=True) or {}
    with trava:
        cal = ler_json(CALENDARIO, [])
        for e in cal:
            if e["id"] == eid:
                e.update({k: v for k, v in d.items() if k != "id"})
        gravar_json(CALENDARIO, cal)
    return jsonify(ok=True)


@app.delete("/api/calendario/<eid>")
def apagar_entrada(eid):
    with trava:
        gravar_json(CALENDARIO, [e for e in ler_json(CALENDARIO, []) if e["id"] != eid])
    return jsonify(ok=True)


@app.post("/api/calendario/plano")
def planejar_mes():
    """A IA monta o calendário do mês a partir do plano piloto, do estoque (projetos) e do guia da loja."""
    import datetime as _dt
    d = request.get_json(silent=True) or {}
    hoje = _dt.date.today()
    return jsonify(planejar(int(d.get("ano") or hoje.year), int(d.get("mes") or hoje.month)))


def planejar(ano, mes, inicio=None):
    """Monta o calendário de um mês (a partir de hoje ou de `inicio`) com o estoque, o plano e a inteligência de mercado."""
    import calendar as _cal
    import datetime as _dt
    hoje = inicio or _dt.date.today()
    ini = max(_dt.date(ano, mes, 1), hoje)
    fim = _dt.date(ano, mes, _cal.monthrange(ano, mes)[1])
    dias = [(ini + _dt.timedelta(days=i)) for i in range((fim - ini).days + 1)]
    ETAPA_TXT = {"cadastrar": "falta cadastro", "pre_roteiro": "precisa de pré-roteiro e gravação", "gravar": "PRECISA GRAVAR (pré-roteiro pronto)",
                 "processando": "takes processando", "editar": "takes gravados, PRECISA EDITAR", "pronto": "vídeos prontos para postar",
                 "no_ar": "já tem conteúdo no ar", "vendido": "VENDIDO"}
    fichas = [ficha_estoque(p) for p in PROJETOS.iterdir() if (p / "projeto.json").exists()
              and not eh_teste(ler_json(p / "projeto.json", {}).get("nome"))]
    fichas = [f for f in fichas if f["etapa"] != "vendido" and f["carro"].get("modelo")]
    estoque = [f"- [{f['id']}] {f['carro'].get('marca', '')} {f['carro'].get('modelo', '')} {f['carro'].get('versao', '')} {f['carro'].get('ano', '')}"
               f" — R$ {f['carro'].get('preco', '')} | {f['dias_no_estoque']} dias no pátio | {ETAPA_TXT.get(f['etapa'], f['etapa'])}"
               f" | {f['takes']['total']} takes" for f in fichas]
    plano = ler_json(PLANO, {})
    existentes = [e for e in ler_json(CALENDARIO, []) if str(e.get("data", "")).startswith(f"{ano:04d}-{mes:02d}")]
    pedido = (f"# Período\nDe {ini.isoformat()} a {fim.isoformat()} ({len(dias)} dias).\nDias: "
              + ", ".join(f"{x.isoformat()} ({DIAS_SEMANA[x.weekday()]})" for x in dias)
              + "\n\n# Estoque atual (carros com projeto no app)\n" + ("\n".join(estoque) or "(nenhum cadastrado — use 'Geral' e conteúdos de autoridade/bastidores)")
              + "\n\n# PLANO PILOTO\n" + json.dumps({k: plano.get(k) for k in ("funil", "pilares", "cadencia", "stories_por_dia", "anuncios")}, ensure_ascii=False)
              + sp.texto_marca(ler_json(MARCA, {}))
              + (("\n\n# Já agendado neste mês (não duplicar)\n" + "\n".join(f"- {e['data']} {e['tipo']}: {e.get('titulo', '')}" for e in existentes)) if existentes else "")
              + "\n\nCrie: 1 entrada de Stories POR DIA (a sequência do dia, com o tema do dia da semana), Reels conforme a cadência"
                " (segunda, quarta e sexta), 1 entrada de Anúncio por semana (segunda) listando os criativos a subir e, para cada carro que"
                " PRECISA GRAVAR ou precisa de pré-roteiro, 1 entrada de Gravação (terça de manhã, antes dos Reels dele)."
                " No campo carro, escreva o código entre colchetes do estoque, ex.: [p1234abcd] Ford Ka 2020."
                " Os Reels de Vitrine só podem ser de carros com takes ou com Gravação agendada antes deles."
                " Isto é uma ORDEM de produção, não sugestão: títulos no imperativo (Grave…, Poste…, Suba…).")
    r = ia.gerar_json(sp.PROMPT_CALENDARIO, pedido, sp.SCHEMA_CALENDARIO, temperatura=0.9)
    validas = []
    datas_ok = {x.isoformat() for x in dias}
    for e in r.get("entradas", []):
        if e.get("data") in datas_ok:
            e.update(id=uid("e"), status="planejado", criado=time.time(), origem="ia")
            pid = re.search(r"\[(p[0-9a-z]+)\]", e.get("carro", ""))
            alvo = next((f for f in fichas if pid and f["id"] == pid.group(1)), None) or next(
                (f for f in fichas if f["carro"].get("modelo") and f["carro"]["modelo"].lower() in str(e.get("carro", "")).lower()), None)
            if alvo:  # liga a postagem ao carro do estoque
                e["projeto"] = alvo["id"]
                e["carro"] = f"{alvo['carro'].get('marca', '')} {alvo['carro'].get('modelo', '')} {alvo['carro'].get('ano', '')}".strip()
            validas.append(e)
    with trava:
        cal = ler_json(CALENDARIO, []) + validas
        gravar_json(CALENDARIO, cal)
    return {"resumo": r.get("resumo", ""), "criadas": len(validas)}


@app.get("/api/calendario.ics")
def exportar_ics():
    """Arquivo para importar no Google Agenda / Agenda do celular (lembretes de postagem)."""
    linhas = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//TopCar Estudio//PT", "CALSCALE:GREGORIAN", "X-WR-CALNAME:Postagens da loja"]
    for e in ler_json(CALENDARIO, []):
        dt = str(e.get("data", "")).replace("-", "")
        h = re.sub(r"\D", "", str(e.get("hora") or "1200"))[:4].ljust(4, "0")
        if len(dt) != 8:
            continue
        txt = lambda s: str(s or "").replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")
        linhas += ["BEGIN:VEVENT", f"UID:{e['id']}@topcar-estudio", f"DTSTART:{dt}T{h}00", f"DURATION:PT30M",
                   f"SUMMARY:{txt(e.get('tipo'))}: {txt(e.get('titulo'))}",
                   f"DESCRIPTION:{txt(e.get('ideia'))}\\nGancho: {txt(e.get('gancho'))}\\nSticker: {txt(e.get('sticker'))}\\nStatus: {txt(e.get('status'))}",
                   "BEGIN:VALARM", "TRIGGER:-PT30M", "ACTION:DISPLAY", "DESCRIPTION:Hora de postar", "END:VALARM", "END:VEVENT"]
    linhas.append("END:VCALENDAR")
    from flask import Response
    return Response("\r\n".join(linhas), mimetype="text/calendar",
                    headers={"Content-Disposition": "attachment; filename=postagens.ics"})


@app.post("/api/calendario/<eid>/aprender")
def aprender_com_post(eid):
    """Post publicado + métricas -> vira 'vídeo da casa' para o guia de estilo aprender o que funciona."""
    e = next((x for x in ler_json(CALENDARIO, []) if x["id"] == eid), None)
    if not e or not e.get("arquivo"):
        return erro("Este post não tem vídeo exportado ligado a ele.")
    m = re.match(r"(?:/studio)?/renders/([^/]+)/(.+)$", e["arquivo"])
    origem = RENDERS / secure_filename(m.group(1)) / m.group(2) if m else None
    if not origem or not origem.exists():
        return erro("Não achei o arquivo do vídeo (foi apagado?).")
    rid = uid("r")
    destino = REFS / f"{rid}.mp4"
    shutil.copy(origem, destino)
    ref = {"id": rid, "casa": True, "anunciante": ler_json(MARCA, {}).get("nome") or "Nossa loja", "tipo": e.get("tipo"),
           "visualizacoes": str(e.get("views") or ""), "mensagens": str(e.get("mensagens") or ""),
           "obs": f"Post de {e.get('data')} ({e.get('pilar')}): {e.get('titulo')}. Alcance {e.get('alcance') or '?'}, "
                  f"retenção 3s {e.get('retencao') or '?'}%, custo por conversa {e.get('custo_conversa') or '?'}",
           "video": destino.name, "link": "", "dias": "", "variacoes": "", "texto": "", "status": "na fila", "usar": True, "criado": time.time()}
    with trava:
        lst = ler_json(REFS / "refs.json", [])
        lst.insert(0, ref)
        gravar_json(REFS / "refs.json", lst)
    fila_ia.put(lambda: analisar_referencia(rid))
    return jsonify(ok=True, ref=rid)


# ================================================================ Kit da marca + guia de estilo da casa

MARCA = DADOS / "marca"
MARCA.mkdir(exist_ok=True)
MARCA = MARCA / "marca.json"


@app.get("/api/marca")
def obter_marca():
    return jsonify(ler_json(MARCA, {}))


@app.put("/api/marca")
def salvar_marca():
    d = request.get_json(silent=True) or {}
    with trava:
        atual = ler_json(MARCA, {})
        d.pop("guia", None) if "guia" in d and d["guia"] is None else None
        atual.update(d)
        gravar_json(MARCA, atual)
    return jsonify(atual)


@app.post("/api/marca/logo")
def logo_marca():
    f = request.files.get("arquivo")
    if not f:
        return erro("Envie uma imagem.")
    nome = f"logo_{uid()}{Path(f.filename or 'l.png').suffix.lower() or '.png'}"
    f.save(MARCA.parent / nome)
    with trava:
        atual = ler_json(MARCA, {})
        atual["logo"] = nome
        gravar_json(MARCA, atual)
    return jsonify(logo=nome)


@app.get("/marca/<arquivo>")
def arquivo_marca(arquivo):
    return send_from_directory(MARCA.parent, secure_filename(arquivo))


@app.post("/api/marca/guia")
def gerar_guia():
    casa = [r for r in ler_json(REFS / "refs.json", []) if r.get("casa") and r.get("analise")]
    if not casa:
        return erro("Envie pelo menos 1 vídeo da loja na aba Marca e espere a análise terminar.")
    blocos = []
    for r in casa:
        a = r["analise"]
        blocos.append(
            f"## {a['titulo']} ({r.get('tipo') or '?'}) - {r.get('visualizacoes') or '?'} visualizações, {r.get('mensagens') or '?'} mensagens\n"
            f"Gancho [{a['tipo_gancho']}]: {a['gancho']}\nEstrutura: {' -> '.join(a['estrutura'])}\n"
            f"Ritmo: {a['cortes_por_10s']} cortes/10s | Texto na tela: {a['texto_na_tela']}\nNarração: {a['narracao']}\n"
            f"Música: {a['musica']} | CTA: {a['cta']}\nIdentidade visual: {a.get('identidade_visual', '')}\n"
            f"Técnicas: {'; '.join(a.get('tecnicas_edicao', []))}\nPor que funciona: {a['por_que_vende']}")
    m = ler_json(MARCA, {})
    cabeca = f"Loja: {m.get('nome') or 'loja de seminovos'} ({m.get('instagram') or ''})\n\n"
    guia = ia.gerar_json(sp.PROMPT_GUIA, cabeca + "\n\n".join(blocos), sp.SCHEMA_GUIA, temperatura=0.5)
    guia["base"] = len(casa)
    with trava:
        atual = ler_json(MARCA, {})
        atual["guia"] = guia
        gravar_json(MARCA, atual)
    return jsonify(guia)


@app.post("/api/referencias/sintese")
def sintetizar_mercado():
    refs = [r for r in ler_json(REFS / "refs.json", []) if r.get("analise") and not r.get("casa")]
    if len(refs) < 3:
        return erro("Analise pelo menos 3 referências antes de gerar a inteligência de mercado.")
    return jsonify(gerar_mercado(refs))


def sintese_automatica():
    """Quando a fila de estudo esvazia e há vídeos novos, a inteligência de mercado se atualiza sozinha."""
    lst = ler_json(REFS / "refs.json", [])
    if any(r.get("status") in ("na fila", "analisando") for r in lst):
        return
    refs = [r for r in lst if r.get("analise") and not r.get("casa")]
    base = (ler_json(MARCA, {}).get("mercado") or {}).get("base", 0)
    if len(refs) >= 3 and len(refs) - base >= 5:
        try:
            gerar_mercado(refs)
            print(f"[inteligência] atualizada com {len(refs)} vídeos")
        except Exception as e:  # noqa: BLE001
            print("[inteligência] falhou:", e)


def gerar_mercado(refs):
    blocos = []
    for r in refs:
        a = r["analise"]
        blocos.append(f"## {a['titulo']} — {r.get('anunciante') or '?'} (no ar há {r.get('dias') or '?'} dias, nota {a['nota_performance']})\n"
                      f"Gancho [{a['tipo_gancho']}]: {a['gancho']}\nEstrutura: {' -> '.join(a['estrutura'])}\n"
                      f"Ritmo: {a['cortes_por_10s']} cortes/10s | CTA: {a['cta']}\nTécnicas: {'; '.join(a.get('tecnicas_edicao', []))}\n"
                      f"Por que vende: {a['por_que_vende']}")
    mc = ia.gerar_json(sp.PROMPT_MERCADO, "\n\n".join(blocos), sp.SCHEMA_MERCADO, temperatura=0.5)
    mc["base"] = len(refs)
    mc["lojas"] = len({r.get("anunciante") for r in refs})
    mc["atualizado"] = time.time()
    with trava:
        atual = ler_json(MARCA, {})
        atual["mercado"] = mc
        gravar_json(MARCA, atual)
    return mc


@app.get("/api/referencias")
def listar_refs():
    return jsonify(ler_json(REFS / "refs.json", []))


@app.post("/api/referencias")
def criar_ref():
    rid = uid("r")
    f = request.files.get("video")
    ref = {k: (request.form.get(k) or "").strip() for k in ("anunciante", "link", "dias", "variacoes", "texto", "obs",
                                                           "visualizacoes", "mensagens", "tipo")}
    ref.update(id=rid, status="na fila", usar=True, criado=time.time(), casa=request.form.get("casa") == "1")
    if f and f.filename:
        ref["video"] = f"{rid}{Path(f.filename).suffix.lower() or '.mp4'}"
        f.save(REFS / ref["video"])
    elif not (ref["texto"] or ref["obs"] or re.search(r"youtube\.com|youtu\.be", ref["link"])):
        return erro("Envie o vídeo do anúncio, um link do YouTube ou pelo menos o texto/observações.")
    with trava:
        lst = ler_json(REFS / "refs.json", [])
        lst.insert(0, ref)
        gravar_json(REFS / "refs.json", lst)
    fila_ia.put(lambda: analisar_referencia(rid))
    return jsonify(ref)


@app.post("/api/referencias/retentar")
def retentar_refs():
    """Recoloca na fila as referências que deram erro."""
    with trava:
        lst = ler_json(REFS / "refs.json", [])
        ids = [x["id"] for x in lst if x.get("status") == "erro"]
        for x in lst:
            if x["id"] in ids:
                x.update(status="na fila", erro="", tentativas=0)
        gravar_json(REFS / "refs.json", lst)
    for rid in ids:
        fila_ia.put(lambda i=rid: analisar_referencia(i))
    return jsonify(recolocadas=len(ids))


@app.patch("/api/referencias/<rid>")
def alterar_ref(rid):
    d = request.get_json(silent=True) or {}
    with trava:
        lst = ler_json(REFS / "refs.json", [])
        for x in lst:
            if x["id"] == rid and "usar" in d:
                x["usar"] = bool(d["usar"])
        gravar_json(REFS / "refs.json", lst)
    return jsonify(ok=True)


@app.delete("/api/referencias/<rid>")
def apagar_ref(rid):
    with trava:
        lst = ler_json(REFS / "refs.json", [])
        gravar_json(REFS / "refs.json", [x for x in lst if x["id"] != rid])
    for f in REFS.glob(f"{secure_filename(rid)}*"):
        f.unlink(missing_ok=True)
    return jsonify(ok=True)


# ================================================================ render final

renders = {}


@app.post("/api/render/iniciar")
def render_iniciar():
    d = request.get_json(silent=True) or {}
    jid = uid("j")
    pasta = RENDERS / jid
    pasta.mkdir()
    renders[jid] = midia.Render(pasta, int(d.get("fps", 30)), int(d.get("w", 1080)), int(d.get("h", 1920)))
    return jsonify(id=jid)


@app.post("/api/render/<jid>/quadros")
def render_quadros(jid):
    r = renders.get(jid) or abort(404)
    nomes = sorted(request.files.keys())
    for n in nomes:
        r.quadro(request.files[n].read())
    return jsonify(quadros=r.quadros)


@app.post("/api/render/<jid>/finalizar")
def render_finalizar(jid):
    r = renders.pop(jid, None) or abort(404)
    audio = request.files.get("audio")
    wav = None
    if audio:
        wav = r.pasta / "audio.wav"
        audio.save(wav)
    nome = secure_filename(request.form.get("nome") or "reels") or "reels"
    gravar_json(r.pasta / "meta.json", {"projeto": request.form.get("projeto", "")})
    try:
        final = r.finalizar(wav)
    except Exception as e:  # noqa: BLE001
        return erro(f"Falha ao codificar o vídeo: {str(e)[-300:]}", 500)
    destino = r.pasta / f"{nome}.mp4"
    final.replace(destino)
    (r.pasta / "video.mp4").unlink(missing_ok=True)
    if wav:
        wav.unlink(missing_ok=True)
    return jsonify(url=f"/studio/renders/{jid}/{destino.name}")


@app.delete("/api/render/<jid>")
def render_cancelar(jid):
    r = renders.pop(jid, None)
    if r:
        r.cancelar()
        shutil.rmtree(r.pasta, ignore_errors=True)
    return jsonify(ok=True)


@app.get("/renders/<jid>/<arquivo>")
def baixar_render(jid, arquivo):
    return send_from_directory(RENDERS / secure_filename(jid), arquivo, as_attachment=True)


# ================================================================ Setor de Conteúdo & Visual: pautas, leads e integrações

PAUTAS = DADOS / "pautas.json"
LEADS = DADOS / "leads.json"
INTEG = DADOS / "integracoes.json"


def _registrar_colecao(nome, caminho, prefixo, padrao):
    """CRUD simples de uma coleção JSON (lista de dicts com id)."""
    def listar():
        return jsonify(ler_json(caminho, []))

    def criar():
        d = request.get_json(silent=True) or {}
        novos = d if isinstance(d, list) else [d]
        with trava:
            lst = ler_json(caminho, [])
            for x in novos:
                for k, v in padrao.items():
                    x.setdefault(k, v)
                x.setdefault("id", uid(prefixo))
                x.setdefault("criado", time.time())
                lst.insert(0, x)
            gravar_json(caminho, lst)
        return jsonify(novos)

    def alterar(xid):
        d = request.get_json(silent=True) or {}
        with trava:
            lst = ler_json(caminho, [])
            for x in lst:
                if x["id"] == xid:
                    x.update({k: v for k, v in d.items() if k != "id"})
            gravar_json(caminho, lst)
        return jsonify(ok=True)

    def apagar(xid):
        with trava:
            gravar_json(caminho, [x for x in ler_json(caminho, []) if x["id"] != xid])
        return jsonify(ok=True)

    app.add_url_rule(f"/api/{nome}", f"listar_{nome}", listar, methods=["GET"])
    app.add_url_rule(f"/api/{nome}", f"criar_{nome}", criar, methods=["POST"])
    app.add_url_rule(f"/api/{nome}/<xid>", f"alterar_{nome}", alterar, methods=["PUT"])
    app.add_url_rule(f"/api/{nome}/<xid>", f"apagar_{nome}", apagar, methods=["DELETE"])


_registrar_colecao("pautas", PAUTAS, "a", {"status": "nova"})
_registrar_colecao("leads", LEADS, "l", {"status": "novo"})


def fichas_ativas():
    fichas = [ficha_estoque(p) for p in PROJETOS.iterdir() if (p / "projeto.json").exists()
              and not eh_teste(ler_json(p / "projeto.json", {}).get("nome"))]
    return [f for f in fichas if f["etapa"] != "vendido" and f["carro"].get("modelo")]


@app.post("/api/pautas/gerar")
def gerar_pautas():
    """A IA cria o banco de pautas: quadros fixos + estoque + inteligência de mercado."""
    d = request.get_json(silent=True) or {}
    qtd = max(4, min(int(d.get("quantidade") or 10), 20))
    plano = ler_json(PLANO, {})
    fichas = fichas_ativas()
    estoque = [f"- [{f['id']}] {f['carro'].get('marca', '')} {f['carro'].get('modelo', '')} {f['carro'].get('versao', '')} "
               f"{f['carro'].get('ano', '')} — R$ {f['carro'].get('preco', '')} | {f['carro'].get('km', '?')} km | "
               f"{f['dias_no_estoque']} dias no pátio | etapa: {f['etapa']} | {f['takes']['total']} takes" for f in fichas]
    antigas = [p.get("titulo", "") for p in ler_json(PAUTAS, [])[:60]]
    pedido = ("# Quadros fixos da loja\n" + json.dumps(plano.get("quadros", []), ensure_ascii=False)
              + "\n\n# Pilares\n" + json.dumps(plano.get("pilares", []), ensure_ascii=False)
              + "\n\n# Estoque\n" + ("\n".join(estoque) or "(sem carros cadastrados)")
              + sp.texto_marca(ler_json(MARCA, {}))
              + (("\n\n# Pautas que já existem (NÃO repetir tema nem gancho)\n- " + "\n- ".join(antigas)) if antigas else "")
              + (f"\n\n# Pedido do gerente\n{d['pedido']}" if d.get("pedido") else "")
              + f"\n\nCrie {qtd} pautas prontas para produzir.")
    r = ia.gerar_json(sp.PROMPT_PAUTAS, pedido, sp.SCHEMA_PAUTAS, temperatura=1.0)
    novas = []
    for p in r.get("pautas", []):
        m = re.search(r"\[(p[0-9a-z]+)\]", p.get("carro", ""))
        alvo = next((f for f in fichas if m and f["id"] == m.group(1)), None)
        if alvo:
            p["projeto"] = alvo["id"]
            p["carro"] = f"{alvo['carro'].get('marca', '')} {alvo['carro'].get('modelo', '')} {alvo['carro'].get('ano', '')}".strip()
        limpa = lambda v: re.sub(r"\s*\[p[0-9a-z]{6,}\]\s*", " ", v).strip() if isinstance(v, str) else [limpa(x) for x in v] if isinstance(v, list) else v
        for k in ("titulo", "ideia", "gancho", "roteiro", "takes", "cta", "legenda", "por_que"):
            p[k] = limpa(p.get(k))
        p.update(id=uid("a"), status="nova", criado=time.time(), origem="ia")
        novas.append(p)
    with trava:
        gravar_json(PAUTAS, novas + ler_json(PAUTAS, []))
    return jsonify(pautas=novas)


@app.post("/api/pautas/<aid>/agendar")
def agendar_pauta(aid):
    d = request.get_json(silent=True) or {}
    with trava:
        lst = ler_json(PAUTAS, [])
        p = next((x for x in lst if x["id"] == aid), None)
        if not p:
            return erro("Pauta não encontrada.", 404)
        e = {"id": uid("e"), "data": d.get("data"), "hora": d.get("hora") or ("19:00" if p.get("tipo") == "Reels" else "12:00"),
             "tipo": p.get("tipo") or "Reels", "pilar": p.get("pilar") or "Vitrine", "titulo": p.get("titulo"),
             "ideia": p.get("ideia", ""), "gancho": p.get("gancho", ""), "carro": p.get("carro", ""), "projeto": p.get("projeto"),
             "formato_roteiro": p.get("formato_roteiro", "livre"), "cta": p.get("cta", ""), "legenda": p.get("legenda", ""),
             "quadro": p.get("quadro", ""), "pauta": aid, "status": "gravar" if p.get("precisa_gravar") else "editar",
             "criado": time.time(), "origem": "pauta"}
        cal = ler_json(CALENDARIO, [])
        cal.append(e)
        gravar_json(CALENDARIO, cal)
        p.update(status="agendada", entrada=e["id"], data=e["data"])
        gravar_json(PAUTAS, lst)
    return jsonify(entrada=e)


SEGREDOS = ("token", "chave", "segredo")
MASCARA = "••••"


def _mascarar(d):
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            out[k] = _mascarar(v)
        elif any(s in k for s in SEGREDOS) and v:
            out[k] = MASCARA + str(v)[-4:]
        else:
            out[k] = v
    return out


@app.get("/api/integracoes")
def obter_integracoes():
    return jsonify(_mascarar(ler_json(INTEG, {})))


@app.put("/api/integracoes")
def salvar_integracoes():
    d = request.get_json(silent=True) or {}
    with trava:
        atual = ler_json(INTEG, {})
        for servico, campos in d.items():
            if not isinstance(campos, dict):
                continue
            alvo = atual.setdefault(servico, {})
            for k, v in campos.items():
                if isinstance(v, str) and v.startswith(MASCARA):
                    continue  # valor mascarado: mantém o que já está salvo
                alvo[k] = v
        gravar_json(INTEG, atual)
    return jsonify(_mascarar(atual))


@app.post("/api/integracoes/<servico>/testar")
def testar_integracao(servico):
    """Confere se o token da Meta / WhatsApp Cloud API responde (só quando o usuário clica em Testar)."""
    import urllib.request as _ur, urllib.parse as _up, urllib.error as _ue
    cfg = ler_json(INTEG, {}).get(servico, {})
    token = cfg.get("token")
    if not token:
        return erro("Cole o token de acesso antes de testar.")
    alvo = {"meta": cfg.get("ig_id") or "me", "whatsapp": cfg.get("phone_id") or "me"}.get(servico, "me")
    campos = {"meta": "id,name,username", "whatsapp": "display_phone_number,verified_name,quality_rating"}.get(servico, "id,name")
    if servico == "meta" and alvo == "me":
        campos = "id,name"
    url = f"https://graph.facebook.com/v21.0/{_up.quote(alvo)}?fields={campos}&access_token={_up.quote(token)}"
    try:
        r = json.loads(_ur.urlopen(url, timeout=15).read())
        estado = {"conectado": True, "conta": r, "testado": time.time(), "erro": ""}
    except _ue.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", str(e))
        except Exception:
            msg = str(e)
        estado = {"conectado": False, "erro": msg, "testado": time.time()}
    except Exception as e:
        estado = {"conectado": False, "erro": str(e), "testado": time.time()}
    with trava:
        atual = ler_json(INTEG, {})
        atual.setdefault(servico, {}).update(estado)
        gravar_json(INTEG, atual)
    return jsonify(estado)


# ================================================================ Conteúdos do carro (cada vídeo: Reels, Stories, Anúncio)
# O carro é a base: dados + mídias (takes) + conteúdos. Cada conteúdo tem seu roteiro, falas, linha do tempo,
# vídeo final e ligação com a agenda e com a pauta que o originou.

ST_CONTEUDO = ["rascunho", "roteiro", "montado", "aprovado", "pronto", "postado"]


def arq_conteudos(pid):
    return pasta_projeto(pid) / "conteudos.json"


def ler_conteudos(pid):
    return ler_json(arq_conteudos(pid), [])


def alterar_conteudo(pid, cid, **campos):
    with trava:
        lst = ler_conteudos(pid)
        for c in lst:
            if c["id"] == cid:
                c.update(campos)
                c["atualizado"] = time.time()
        gravar_json(arq_conteudos(pid), lst)
    return next((c for c in lst if c["id"] == cid), None)


def novo_conteudo(pid, tipo="Reels", titulo="", origem="manual", direcao="", entrada=None, pauta=None, data=None):
    c = {"id": uid("c"), "tipo": tipo if tipo in DURACAO_TIPO else "Reels", "titulo": titulo or f"{tipo} do carro",
         "status": "rascunho", "origem": origem, "direcao": direcao, "entrada": entrada, "pauta": pauta, "data": data,
         "criado": time.time(), "atualizado": time.time()}
    with trava:
        lst = ler_conteudos(pid)
        lst.append(c)
        gravar_json(arq_conteudos(pid), lst)
    if entrada:  # liga a postagem da agenda ao conteúdo
        with trava:
            cal = ler_json(CALENDARIO, [])
            for e in cal:
                if e["id"] == entrada:
                    e["conteudo"] = c["id"]
                    e["projeto"] = pid
            gravar_json(CALENDARIO, cal)
    return c


def direcao_de(e):
    """Texto de direção a partir de uma postagem da agenda ou de uma pauta."""
    partes = [f"Título: {e.get('titulo', '')}", f"Ideia: {e.get('ideia', '')}", f"Gancho: {e.get('gancho', '')}",
              f"Pilar: {e.get('pilar', '')}", f"Quadro fixo: {e.get('quadro', '')}", f"CTA: {e.get('cta', '')}"]
    if e.get("roteiro"):
        partes.append("Roteiro: " + " | ".join(e["roteiro"]))
    if e.get("sticker"):
        partes.append(f"Sticker do Stories: {e['sticker']}")
    return "\n".join(p for p in partes if not p.endswith(": "))


def roteirizar_conteudo(pid, cid):
    """A parte pesada (IA): roteiro + narração. O navegador só monta o vídeo a partir disto, em segundos."""
    c = next((x for x in ler_conteudos(pid) if x["id"] == cid), None)
    if not c:
        return None
    proj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    b = proj.get("briefing") or {}
    alterar_conteudo(pid, cid, status="rascunho", etapa="escrevendo o roteiro", erro="")
    try:
        r = gerar_roteiro(pid, {"destino": c["tipo"], "direcao": c.get("direcao") or ""})
        apresentador = bool(re.search(r"apresentador", b.get("formato") or "", re.I)) and any(
            (t.get("analise") or {}).get("tem_fala") for t in midias(pid)["takes"])
        falas = [None] * len(r.get("cenas", []))
        if not apresentador and c.get("narrar", True) and any((x.get("narracao") or "").strip() for x in r.get("cenas", [])):
            alterar_conteudo(pid, cid, etapa="gravando a narração")
            estilo = ". ".join(x for x in [b.get("estilo"), r.get("estilo_narracao")] if x)
            falas = narrar_linhas(pid, [x.get("narracao", "") for x in r["cenas"]], b.get("voz"), estilo)
        return alterar_conteudo(pid, cid, roteiro=r, falas=falas, status="roteiro", etapa="", timeline=None,
                                aprendizado=r.get("aprendizado_aplicado", ""), legenda=r.get("legenda", ""))
    except Exception as e:  # noqa: BLE001
        alterar_conteudo(pid, cid, etapa="", erro=str(e)[:300])
        raise


@app.get("/api/projetos/<pid>/conteudos")
def listar_conteudos(pid):
    return jsonify(ler_conteudos(pid))


@app.post("/api/projetos/<pid>/conteudos")
def criar_conteudo(pid):
    d = request.get_json(silent=True) or {}
    direcao = d.get("direcao") or ""
    if d.get("pauta"):
        p = next((x for x in ler_json(PAUTAS, []) if x["id"] == d["pauta"]), None)
        if p:
            direcao = direcao or direcao_de(p)
            d.setdefault("tipo", p.get("tipo"))
            d.setdefault("titulo", p.get("titulo"))
    c = novo_conteudo(pid, d.get("tipo") or "Reels", d.get("titulo") or "", d.get("origem") or "manual", direcao,
                      d.get("entrada"), d.get("pauta"), d.get("data"))
    return jsonify(c)


@app.put("/api/projetos/<pid>/conteudos/<cid>")
def salvar_conteudo(pid, cid):
    d = request.get_json(silent=True) or {}
    d.pop("id", None)
    c = alterar_conteudo(pid, cid, **d)
    if c and d.get("arquivo") and c.get("entrada"):  # vídeo pronto: a postagem da agenda recebe o arquivo
        with trava:
            cal = ler_json(CALENDARIO, [])
            for e in cal:
                if e["id"] == c["entrada"]:
                    e.update(arquivo=d["arquivo"], status="pronto" if e.get("status") != "postado" else "postado",
                             legenda=e.get("legenda") or c.get("legenda", ""))
            gravar_json(CALENDARIO, cal)
    return jsonify(c or {})


@app.delete("/api/projetos/<pid>/conteudos/<cid>")
def apagar_conteudo(pid, cid):
    with trava:
        gravar_json(arq_conteudos(pid), [c for c in ler_conteudos(pid) if c["id"] != cid])
    return jsonify(ok=True)


@app.post("/api/projetos/<pid>/conteudos/<cid>/roteirizar")
def roteirizar(pid, cid):
    return jsonify(roteirizar_conteudo(pid, cid))


@app.get("/api/conteudos")
def todos_conteudos():
    """Todos os conteúdos de todos os carros (para Hoje, Produção e a fábrica de vídeos)."""
    out = []
    for p in PROJETOS.iterdir():
        if not (p / "conteudos.json").exists():
            continue
        pj = ler_json(p / "projeto.json", {})
        if eh_teste(pj.get("nome")):
            continue
        carro = pj.get("carro", {})
        nome = " ".join(str(carro.get(k, "")) for k in ("marca", "modelo", "ano")).strip() or pj.get("nome")
        for c in ler_json(p / "conteudos.json", []):
            out.append({k: v for k, v in c.items() if k not in ("timeline", "roteiro", "falas")} | {"projeto": p.name, "carro": nome})
    return jsonify(sorted(out, key=lambda c: (c.get("data") or "9999", c.get("criado", 0))))


# ================================================================ Rotina diária: o setor trabalha sozinho

ROTINA = DADOS / "rotina.json"


def rotina_diaria(forcar=False):
    """Uma vez por dia: completa a agenda, cria os conteúdos do dia (e de amanhã) já roteirizados e narrados,
    e repõe o banco de pautas. O que sobra para a equipe: gravar takes, revisar as falas e postar."""
    import datetime as _dt
    hoje = _dt.date.today()
    estado = ler_json(ROTINA, {})
    if estado.get("data") == hoje.isoformat() and not forcar:
        return estado
    log = []
    estado.update(data=hoje.isoformat(), inicio=time.time(), rodando=True, log=log)
    gravar_json(ROTINA, estado)

    def registrar(msg):
        print("[rotina]", msg)
        log.append({"t": time.time(), "msg": msg})
        estado["log"] = log
        gravar_json(ROTINA, estado)

    try:
        # 1. agenda: os próximos 10 dias precisam estar planejados
        cal = ler_json(CALENDARIO, [])
        prox = [e for e in cal if e.get("status") != "cancelado" and hoje.isoformat() <= e.get("data", "") <= (hoje + _dt.timedelta(days=10)).isoformat()]
        if len({e["data"] for e in prox if e.get("tipo") == "Stories"}) < 7:
            try:
                r = planejar(hoje.year, hoje.month)
                registrar(f"Agenda do mês completada: {r['criadas']} postagens novas.")
                fim_mes = _dt.date(hoje.year, hoje.month, 28)
                if hoje >= fim_mes - _dt.timedelta(days=5):
                    nm = (hoje.replace(day=28) + _dt.timedelta(days=5))
                    r = planejar(nm.year, nm.month, inicio=nm.replace(day=1))
                    registrar(f"Agenda do mês seguinte iniciada: {r['criadas']} postagens.")
            except Exception as e:  # noqa: BLE001
                registrar(f"Não consegui planejar a agenda agora: {e}")
        # 2. conteúdos: cada postagem de hoje até depois de amanhã vira um conteúdo num carro, já roteirizado e narrado.
        #    Postagem "Geral" (sem carro) recebe o carro do dia: o que tem takes, menos conteúdo recente e mais dias no pátio.
        dias_alvo = {(hoje + _dt.timedelta(days=k)).isoformat() for k in range(3)}
        fichas = [f for f in fichas_ativas() if f["takes"]["total"] > 0]
        recentes = {}
        for f in fichas:
            recentes[f["id"]] = sum(1 for c in ler_conteudos(f["id"]) if c.get("criado", 0) > time.time() - 7 * 86400)
        fila_carros = sorted(fichas, key=lambda f: (recentes[f["id"]], -f["dias_no_estoque"]))
        with trava:
            cal = ler_json(CALENDARIO, [])
            k = 0
            for e in cal:
                if (e.get("data") in dias_alvo and e.get("tipo") in ("Stories", "Reels", "Anúncio") and not e.get("projeto")
                        and e.get("status") not in ("cancelado", "postado") and fila_carros):
                    f = fila_carros[k % len(fila_carros)]
                    k += 1
                    e["projeto"], e["carro_auto"] = f["id"], True
                    e["carro"] = f"{f['carro'].get('marca', '')} {f['carro'].get('modelo', '')} {f['carro'].get('ano', '')}".strip()
            gravar_json(CALENDARIO, cal)
        if k:
            registrar(f"{k} postagens sem carro receberam o carro do dia (quem está há mais tempo sem conteúdo).")
        alvo = [e for e in cal if e.get("data") in dias_alvo
                and e.get("tipo") in ("Stories", "Reels", "Anúncio") and e.get("status") not in ("cancelado", "postado")
                and e.get("projeto") and not e.get("conteudo") and not e.get("arquivo")]
        alvo.sort(key=lambda e: (e["data"], e.get("hora", "")))
        for e in alvo:
            pid = e["projeto"]
            if not (PROJETOS / pid / "projeto.json").exists():
                continue
            if not any(t.get("proxy") for t in midias(pid)["takes"]):
                registrar(f"{e['titulo']}: o carro ainda não tem takes — vai para a lista de gravação.")
                continue
            c = novo_conteudo(pid, e["tipo"], e.get("titulo", ""), "rotina", direcao_de(e), e["id"], e.get("pauta"), e.get("data"))
            try:
                roteirizar_conteudo(pid, c["id"])
                registrar(f"Roteiro e narração prontos: {e['tipo']} {e['data'][8:]}/{e['data'][5:7]} — {e.get('titulo', '')}")
            except Exception as ex:  # noqa: BLE001
                registrar(f"Roteiro de '{e.get('titulo', '')}' ficou para depois ({str(ex)[:80]}).")
        # 2b. processo: todo carro com mídias prontas e sem vídeos ganha o pacote de conversão (agendado e roteirizado)
        for f in fichas_ativas():
            if False:  # pacote automático desligado: os vídeos nascem na ficha do carro
                conts = criar_pacote(f["id"], roteirizar=False)
                for c in conts:
                    _roteirizar_seguro(f["id"], c["id"])
                if conts:
                    registrar(f"Pacote de {len(conts)} vídeos criado e agendado para {f['carro'].get('modelo', '')} {f['carro'].get('ano', '')}.")
        # 2c. conteúdo do dia a dia (dinâmicas de Stories e ideias de Reels)
        if ler_json(DIA, {}).get("data") != hoje.isoformat():
            try:
                with app.test_request_context(json={}):
                    gerar_dia()
                registrar("Dinâmicas de Stories e ideias de Reels do dia geradas.")
            except Exception as e:  # noqa: BLE001
                registrar(f"Dinâmicas do dia ficaram para depois: {e}")
        # 2c2. Stories sugeridos para hoje (a equipe só aprova; a fila produz)
        try:
            n = len([x for x in gerar_sugestoes_dia(3) if x["status"] == "sugerido"])
            registrar(f"{n} sugestões de Story para aprovar hoje." if n else "Sem novas sugestões de Story hoje.")
        except Exception as e:  # noqa: BLE001
            registrar(f"Sugestões de Story ficaram para depois: {e}")
        # 2d. ficha da versão dos carros que ainda não têm (até 10 por dia, cota grátis)
        sem_ficha = [f for f in fichas_ativas() if not (ler_json(PROJETOS / f["id"] / "projeto.json", {}).get("ficha_versao") or {}).get("itens_serie")]
        for f in sem_ficha[:10]:
            _ficha_segura(f["id"])
        if sem_ficha:
            registrar(f"Ficha da versão pesquisada para {min(10, len(sem_ficha))} carros ({max(0, len(sem_ficha) - 10)} ficam para os próximos dias).")
        # 3. banco de pautas sempre com ideias frescas
        abertas = [p for p in ler_json(PAUTAS, []) if p.get("status") in ("nova", "aprovada")]
        if len(abertas) < 6:
            try:
                with app.test_request_context(json={"quantidade": 8}):
                    gerar_pautas()
                registrar("8 pautas novas no banco de ideias.")
            except Exception as e:  # noqa: BLE001
                registrar(f"Pautas ficaram para depois: {e}")
        registrar("Rotina do dia concluída.")
    finally:
        estado.update(rodando=False, fim=time.time())
        gravar_json(ROTINA, estado)
    return estado


def _relogio_rotina():
    """Confere a cada 10 min: depois das 6h, se a rotina de hoje não rodou, roda."""
    import datetime as _dt
    time.sleep(20)
    while True:
        try:
            agora = _dt.datetime.now()
            if agora.hour >= 6 and ler_json(ROTINA, {}).get("data") != agora.date().isoformat():
                fila_ia.put(rotina_diaria)
                time.sleep(120)
        except Exception as e:  # noqa: BLE001
            print("[rotina] relógio:", e)
        time.sleep(600)


@app.get("/api/rotina")
def status_rotina():
    return jsonify(ler_json(ROTINA, {}))


@app.post("/api/rotina/rodar")
def rodar_rotina():
    fila_ia.put(lambda: rotina_diaria(forcar=True))
    return jsonify(ok=True)


@app.post("/api/pautas/<aid>/produzir")
def produzir_pauta(aid):
    """Pauta → conteúdo no carro (e na agenda, se ainda não estiver)."""
    d = request.get_json(silent=True) or {}
    p = next((x for x in ler_json(PAUTAS, []) if x["id"] == aid), None)
    if not p:
        return erro("Pauta não encontrada.", 404)
    pid = d.get("projeto") or p.get("projeto")
    if not pid:
        return erro("Escolha o carro desta pauta.")
    c = novo_conteudo(pid, p.get("tipo") or "Reels", p.get("titulo", ""), "pauta", direcao_de(p), p.get("entrada"), aid, p.get("data"))
    with trava:
        lst = ler_json(PAUTAS, [])
        for x in lst:
            if x["id"] == aid:
                x.update(conteudo=c["id"], projeto=pid, status="agendada" if x.get("entrada") else "aprovada")
        gravar_json(PAUTAS, lst)
    return jsonify(c)


# ================================================================ Processo do carro: cadastro → mídias → pacote de vídeos → revisão → no ar

PACOTE = [  # o kit de conversão de todo carro que entra (cada um com o objetivo dele no funil)
    {"tipo": "Reels", "titulo": "Vitrine", "dia": [0, 2, 4], "hora": "19:00",
     "direcao": "REELS DE VITRINE (fundo e meio de funil): gancho campeão nos primeiros 1,5 s, ano/modelo/preço na tela, 3 opcionais que vendem, prova (km, laudo, revisão), condição e CTA para o WhatsApp com motivo para chamar hoje."},
    {"tipo": "Stories", "titulo": "Chegou na TopCar", "dia": None, "hora": "12:00",
     "direcao": "STORIES 'CHEGOU NA TOPCAR': novidade e urgência. Mostre a chegada, 2 destaques e o preço. Sticker: enquete 'Vale ou não vale?'."},
    {"tipo": "Stories", "titulo": "Quanto custa manter?", "dia": None, "hora": "19:00",
     "direcao": "STORIES 'QUANTO CUSTA MANTER?': quebre a objeção do custo — consumo, revisão, IPVA aproximado e a parcela. Sticker: caixa de perguntas."},
    {"tipo": "Anúncio", "titulo": "Anúncio de conversão", "dia": [0], "hora": "09:00",
     "direcao": "ANÚNCIO PAGO (objetivo: conversas no WhatsApp), 15-20 s: preço e condição até o 3º segundo, prova, oferta com incentivo ('diga que viu este vídeo') e CTA direto."},
]


def _proxima_data(dias_semana, ocupadas, inicio):
    """Próximo dia livre a partir de `inicio` (dias_semana: 0=segunda… ou None = qualquer dia)."""
    import datetime as _dt
    d = inicio
    for _ in range(30):
        if (dias_semana is None or d.weekday() in dias_semana) and d.isoformat() not in ocupadas:
            return d
        d += _dt.timedelta(days=1)
    return inicio


def criar_pacote(pid, roteirizar=True):
    """Cria o pacote de conteúdos do carro já agendado nos próximos espaços livres da agenda."""
    import datetime as _dt
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    car = pj.get("carro", {})
    nome = f"{car.get('modelo', '')} {car.get('ano', '')}".strip() or pj.get("nome", "")
    existentes = ler_conteudos(pid)
    if any(c.get("origem") == "pacote" for c in existentes):
        return []
    amanha = _dt.date.today() + _dt.timedelta(days=1)
    cal = ler_json(CALENDARIO, [])
    criados = []
    for item in PACOTE:
        ocupadas = {e["data"] for e in cal if e.get("tipo") == item["tipo"] and e.get("projeto") and e.get("status") != "cancelado"}
        d = _proxima_data(item["dia"], ocupadas, amanha)
        e = {"id": uid("e"), "data": d.isoformat(), "hora": item["hora"], "tipo": item["tipo"], "pilar": "Oferta" if item["tipo"] == "Anúncio" else "Vitrine",
             "titulo": f"{item['titulo']} — {nome}", "ideia": item["direcao"], "carro": nome, "projeto": pid, "status": "planejado",
             "criado": time.time(), "origem": "pacote"}
        cal.append(e)
        criados.append((item, e))
    with trava:
        atual = ler_json(CALENDARIO, [])
        atual += [e for _, e in criados]
        gravar_json(CALENDARIO, atual)
    conts = []
    for item, e in criados:
        c = novo_conteudo(pid, item["tipo"], e["titulo"], "pacote", item["direcao"], e["id"], None, e["data"])
        conts.append(c)
        if roteirizar:
            fila_ia.put(lambda c=c: _roteirizar_seguro(pid, c["id"]))
    return conts


def _roteirizar_seguro(pid, cid):
    try:
        roteirizar_conteudo(pid, cid)
    except Exception as e:  # noqa: BLE001
        print("[pacote] roteiro ficou para depois:", e)


def processo_carro(pid):
    """Em que passo do processo o carro está e qual é a próxima ação (uma só, objetiva)."""
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    car = pj.get("carro", {})
    takes = [t for t in midias(pid)["takes"]]
    prontos = [t for t in takes if t.get("proxy")]
    conts = ler_conteudos(pid)
    falta = [k for k in ("marca", "modelo", "ano", "preco", "km") if not str(car.get(k, "")).strip()]
    revisar = [c for c in conts if c.get("status") in ("montado", "roteiro", "aprovado") and not c.get("arquivo")]
    prontos_v = [c for c in conts if c.get("arquivo")]
    passos = [
        {"id": "cadastro", "nome": "Cadastro", "ok": not falta},
        {"id": "midias", "nome": "Mídias", "ok": len(prontos) >= 4},
        {"id": "videos", "nome": "Vídeos", "ok": len(conts) >= 4 and all(c.get("roteiro") or c.get("arquivo") for c in conts)},
        {"id": "revisao", "nome": "Revisão", "ok": bool(conts) and not revisar and bool(prontos_v)},
        {"id": "no_ar", "nome": "No ar", "ok": any(c.get("status") == "postado" for c in conts)},
    ]
    if (pj.get("estoque") or {}).get("status") == "vendido":
        acao = {"passo": "vendido", "texto": "Carro vendido — conteúdos encerrados."}
    elif falta:
        acao = {"passo": "cadastro", "texto": f"Completar o cadastro ({', '.join(falta)})"}
    elif any(t.get("status") in ("na fila", "processando", "analisando") for t in takes):
        acao = {"passo": "midias", "texto": "Mídias sendo tratadas pela IA (aguarde alguns minutos)"}
    elif len(prontos) < 4:
        acao = {"passo": "midias", "texto": ("Gravar os takes do roteiro e enviar" if pj.get("prerroteiro") else "Gerar o roteiro de gravação e gravar os takes")
                + f" ({len(prontos)} enviados)", "aba": "criar"}
    elif not conts:
        acao = {"passo": "videos", "texto": "Criar os vídeos do carro: Stories, Reels e 3 anúncios", "aba": "criar"}
    elif any(not c.get("roteiro") and not c.get("arquivo") for c in conts):
        acao = {"passo": "videos", "texto": "A IA está escrevendo e narrando os vídeos"}
    elif revisar:
        acao = {"passo": "revisao", "texto": f"Revisar as falas e aprovar {len(revisar)} vídeo(s)"}
    else:
        acao = {"passo": "no_ar", "texto": "Postar nos dias agendados e lançar os resultados"}
    return {"passos": passos, "acao": acao, "conteudos": len(conts), "prontos": len(prontos_v), "revisar": len(revisar), "takes": len(prontos)}


@app.get("/api/processos")
def todos_processos():
    out = {}
    for p in PROJETOS.iterdir():
        if (p / "projeto.json").exists() and not eh_teste(ler_json(p / "projeto.json", {}).get("nome")):
            try:
                out[p.name] = processo_carro(p.name)
            except Exception as e:  # noqa: BLE001
                print("[processo]", p.name, e)
    return jsonify(out)


@app.post("/api/projetos/<pid>/pacote")
def pacote_carro(pid):
    conts = criar_pacote(pid)
    if not conts:
        return erro("Este carro já tem o pacote de vídeos.")
    return jsonify(conts)


# ================================================================ Fluxo pelo carro: Stories (dos takes), Reels (roteiro → gravação → montagem), 3 anúncios

ANUNCIOS_AB = [
    {"letra": "A", "nome": "Oferta direta",
     "direcao": "CRIATIVO A — OFERTA DIRETA: gancho forte SEM preço (regra da loja); logo depois da apresentação do carro, o preço (e a comparação "
                "com a FIPE, se for menor) e a condição de pagamento (UMA só por vídeo, variando: financiamento em até 60 meses, entrada no cartão em até 21x ou carro/moto na troca). Ritmo rápido, 3 motivos curtos, CTA com "
                "incentivo para chamar hoje no WhatsApp."},
    {"letra": "B", "nome": "Prova e confiança",
     "direcao": "CRIATIVO B — PROVA E CONFIANÇA: gancho de objeção ('medo de comprar seminovo?'), mostre km real, laudo/vistoria, revisões e detalhes "
                "de conservação em close. O preço aparece depois da prova. CTA: 'veja pessoalmente / chama no WhatsApp'."},
    {"letra": "C", "nome": "Desejo e estilo de vida",
     "direcao": "CRIATIVO C — DESEJO: edição cinematográfica do carro (planos bonitos, câmera lenta, trilha marcante), gancho emocional/aspiracional "
                "(para quem é este carro), poucos textos, preço e CTA no final. Deve parecer comercial de marca."},
]


@app.post("/api/projetos/<pid>/anuncios")
def criar_anuncios(pid):
    """3 criativos de anúncio com abordagens diferentes para teste A/B/C no Meta Ads."""
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    nome = f"{pj.get('carro', {}).get('modelo', '')} {pj.get('carro', {}).get('ano', '')}".strip()
    conts = []
    for a in ANUNCIOS_AB:
        c = novo_conteudo(pid, "Anúncio", f"Anúncio {a['letra']} — {a['nome']} — {nome}", "anuncio_ab", a["direcao"])
        alterar_conteudo(pid, c["id"], teste=a["letra"], etapa="na fila da IA")
        conts.append(c)
        fila_ia.put(lambda c=c: _roteirizar_seguro(pid, c["id"]))
    return jsonify(conts)


@app.post("/api/projetos/<pid>/stories")
def criar_stories(pid):
    """Stories direto dos takes que o carro já tem."""
    d = request.get_json(silent=True) or {}
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    nome = f"{pj.get('carro', {}).get('modelo', '')} {pj.get('carro', {}).get('ano', '')}".strip()
    c = novo_conteudo(pid, "Stories", d.get("titulo") or f"Stories — {nome}", d.get("origem") or "stories", d.get("direcao") or
                      "STORIES DO CARRO: 12-18 s, gancho que prende no 1º segundo, 2-3 destaques reais dos takes, preço na tela e sticker com chamada para o WhatsApp.")
    return jsonify(c)


@app.post("/api/projetos/<pid>/reels")
def criar_reels(pid):
    """Reels a partir do roteiro de gravação (pré-roteiro): a montagem segue o que foi planejado e gravado."""
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    pre = pj.get("prerroteiro") or {}
    nome = f"{pj.get('carro', {}).get('modelo', '')} {pj.get('carro', {}).get('ano', '')}".strip()
    c = novo_conteudo(pid, "Reels", f"Reels — {pre.get('titulo') or nome}", "reels",
                      "REELS GRAVADO COM ROTEIRO: siga o pré-roteiro (gancho, estrutura, falas) usando os takes gravados para cada take planejado.")
    return jsonify(c)


# ---------------------------------------------------------------- Dia a dia: entretenimento e relacionamento (além dos carros)

DIA = DADOS / "dia.json"


@app.get("/api/dia")
def obter_dia():
    return jsonify(ler_json(DIA, {}))


@app.post("/api/dia/gerar")
def gerar_dia():
    """Dinâmicas de Stories para hoje + ideias de Reels elaborados (bastidores, humor, especialista), usando o estoque como cenário."""
    import datetime as _dt
    fichas = fichas_ativas()
    estoque = "\n".join(f"- [{f['id']}] {f['carro'].get('marca', '')} {f['carro'].get('modelo', '')} {f['carro'].get('ano', '')} — R$ {f['carro'].get('preco', '')}"
                        f" | {f['takes']['total']} takes" for f in fichas)
    antigos = ler_json(DIA, {})
    pedido = (f"# Hoje: {_dt.date.today().strftime('%A, %d/%m/%Y')}\n# Estoque (os carros são o carro-chefe; use-os como cenário e assunto)\n{estoque}\n"
              + sp.texto_marca(ler_json(MARCA, {}))
              + "\n# Quadros fixos\n" + json.dumps(ler_json(PLANO, {}).get("quadros", []), ensure_ascii=False)
              + (("\n# Já feitos ontem (não repetir)\n- " + "\n- ".join(x.get("titulo", "") for x in antigos.get("dinamicas", []) + antigos.get("reels", []))) if antigos else ""))
    r = ia.gerar_json(sp.PROMPT_DIA, pedido, sp.SCHEMA_DIA, temperatura=1.0)
    for x in r.get("dinamicas", []) + r.get("reels", []):
        x["id"] = uid("d")
        m = re.search(r"\[(p[0-9a-z]+)\]", x.get("carro", ""))
        f = next((f for f in fichas if m and f["id"] == m.group(1)), None)
        x["projeto"] = f["id"] if f else (fichas[0]["id"] if fichas else None)
        x["carro"] = f"{(f or {}).get('carro', {}).get('modelo', '')} {(f or {}).get('carro', {}).get('ano', '')}".strip() if f else "Geral"
    r["data"] = _dt.date.today().isoformat()
    r["criado"] = time.time()
    gravar_json(DIA, r)
    return jsonify(r)

# ================================================================ Cadastro e gestão dos carros (migrado do TopCRM)

import topcrm  # noqa: E402

SYNC = DADOS / "topcrm_sync.json"
PORTAIS = DADOS / "portais.json"
PORTAIS_PADRAO = [{"id": "olx", "nome": "OLX", "url_base": "https://www.olx.com.br"}, {"id": "webmotors", "nome": "Webmotors", "url_base": "https://www.webmotors.com.br"},
                  {"id": "napista", "nome": "Napista", "url_base": "https://napista.com.br"}, {"id": "mobiauto", "nome": "Mobiauto", "url_base": "https://www.mobiauto.com.br"},
                  {"id": "icarros", "nome": "iCarros", "url_base": "https://www.icarros.com.br"}, {"id": "marketplace", "nome": "Facebook Marketplace", "url_base": "https://www.facebook.com/marketplace"}]


def _km(x):
    return int(re.sub(r"\D", "", str(x or "")) or 0)


def sincronizar_topcrm(veiculos=None, origem="neon"):
    """Traz o estoque do TopCRM (banco Neon ou export JSON): cria os carros que faltam (inclusive vendidos, como histórico),
    atualiza dados/status dos existentes e liga os que já tinham sido cadastrados à mão aqui (placa ou modelo+ano+km)."""
    if veiculos is None:
        veiculos = topcrm.ler_estoque()
    projetos = {p.name: ler_json(p / "projeto.json", {}) for p in PROJETOS.iterdir() if (p / "projeto.json").exists()}
    por_id = {str((pj.get("topcrm") or {}).get("id")): pid for pid, pj in projetos.items() if (pj.get("topcrm") or {}).get("id")}
    por_placa = {re.sub(r"[^A-Z0-9]", "", str((pj.get("carro") or {}).get("placa", "")).upper()): pid
                 for pid, pj in projetos.items() if (pj.get("carro") or {}).get("placa")}
    cont = {"criados": 0, "atualizados": 0, "vendidos": 0, "ligados": 0, "preparacao": 0, "disponiveis": 0, "removidos": 0}
    # trava de segurança: se "saiu" mais da metade de um estoque grande, é falha da fonte, não venda: nada é apagado
    # placas que continuam à venda: o AutoCerto às vezes recadastra o mesmo carro com outro número, e o registro antigo (vendido) não pode apagar o atual
    a_venda = {topcrm.carro_de(v)[0]["placa"] for v in veiculos if topcrm.carro_de(v)[2]["status"] != "vendido"} - {""}
    saindo = [por_id[str(v["id"])] for v in veiculos if str(v["id"]) in por_id and topcrm.carro_de(v)[2]["status"] == "vendido"
              and topcrm.carro_de(v)[0]["placa"] not in a_venda]
    na_lista = {str(v["id"]) for v in veiculos}
    placas_lista = set(por_placa.get(topcrm.carro_de(v)[0]["placa"]) for v in veiculos if topcrm.carro_de(v)[2]["status"] != "vendido")
    sumidos = [pid for tid, pid in por_id.items() if tid not in na_lista and pid not in placas_lista] if len(veiculos) >= 10 else []
    saindo += sumidos
    pode_remover = len(saindo) <= max(5, len(projetos) // 2)
    esvaziar_lixeira()
    if pode_remover:
        for pid in sumidos:
            remover_carro(pid)
            projetos.pop(pid, None)
            cont["removidos"] += 1
        por_id = {k: v for k, v in por_id.items() if v in projetos}
        por_placa = {k: v for k, v in por_placa.items() if v in projetos}
    for v in veiculos:
        carro, difs, info = topcrm.carro_de(v)
        pid = por_id.get(str(v["id"])) or por_placa.get(carro["placa"])
        if info["status"] == "vendido":  # saiu do estoque: não cria nem mantém conteúdo
            cont["vendidos"] += 1
            if carro["placa"] in a_venda:  # mesmo carro recadastrado: quem manda é o registro à venda
                continue
            if pid and pode_remover and (PROJETOS / pid).is_dir():
                remover_carro(pid)
                projetos.pop(pid, None)
                cont["removidos"] += 1
            continue
        if not pid and info["status"] == "preparacao":  # só ganha ficha quando chegar à loja
            cont["preparacao"] += 1
            continue
        if not pid:  # já cadastrado à mão aqui? liga pelo modelo + ano + km (um único candidato)
            cands = []
            for qid, pj in projetos.items():
                c = pj.get("carro") or {}
                if eh_teste(pj.get("nome")) or (pj.get("topcrm") or {}).get("id"):
                    continue
                mod_a = str(c.get("modelo", "")).upper().split(" ")[0]
                if mod_a and mod_a == carro["modelo"].split(" ")[0] and str(c.get("ano", "")) == carro["ano"]:
                    ka, kb = _km(c.get("km")), _km(carro["km"])
                    if ka and kb and abs(ka - kb) <= max(1000, kb * 0.06):
                        cands.append((abs(ka - kb), qid))
            if cands:
                pid = sorted(cands)[0][1]
                cont["ligados"] += 1
        if not pid:
            pid = novo_projeto(" ".join(x for x in (carro["marca"], carro["modelo"], carro["ano"]) if x), dict(carro, diferenciais="\n".join(difs)))
            projetos[pid] = {}
            cont["criados"] += 1
        with trava:
            pj = ler_json(PROJETOS / pid / "projeto.json", {})
            atual = pj.get("carro") or {}
            atual.update({k: val for k, val in carro.items() if val})  # cadastro: o TopCRM era a fonte da verdade
            if not str(atual.get("diferenciais", "")).strip() and difs:
                atual["diferenciais"] = "\n".join(difs)
            pj["carro"] = atual
            pj["nome"] = " ".join(x for x in (carro["marca"], carro["modelo"], carro["ano"]) if x) or pj.get("nome")
            if info["ficha"]:
                pj["ficha_versao"] = info["ficha"]
            if v.get("fotos"):
                pj["autocerto_fotos"] = v["fotos"]
            pj["topcrm"] = {"id": v["id"], "placa": carro["placa"], "status": v.get("status"), "unidade": info["unidade"],
                            "possui_fotos": info["possui_fotos"], "sincronizado": time.time(), "origem": origem}
            est = pj.get("estoque") or {}
            est["status"] = info["status"]
            est["unidade"] = info["unidade"]
            if info["entrada"]:
                est["entrada"] = info["entrada"].isoformat()
            est.pop("vendido_em", None)
            pj["estoque"] = est
            gravar_json(PROJETOS / pid / "projeto.json", pj)
        if info["status"] == "preparacao":
            cont["preparacao"] += 1
        else:
            cont["disponiveis"] += 1
        cont["atualizados"] += 1
    r = {"quando": time.time(), "veiculos": len(veiculos), "origem": origem, "erro": "", **cont}
    gravar_json(SYNC, r)
    print(f"[topcrm] {r}")
    return r


def ao_vender(pid):
    """Carro vendido: postagens futuras canceladas e anúncio retirado de todos os portais (regra do TopCRM)."""
    hoje = time.strftime("%Y-%m-%d")
    with trava:
        cal = ler_json(CALENDARIO, [])
        for e in cal:
            if e.get("projeto") == pid and e.get("data", "") >= hoje and e.get("status") != "postado":
                e["status"] = "cancelado"
        gravar_json(CALENDARIO, cal)
        pj = ler_json(PROJETOS / pid / "projeto.json", {})
        for d in (pj.get("portais") or {}).values():
            if d.get("postado"):
                d.update(postado=False, removido=time.time())
        gravar_json(PROJETOS / pid / "projeto.json", pj)


def date_hoje():
    import datetime as _dt
    return _dt.date.today()


@app.get("/api/topcrm")
def status_topcrm():
    return jsonify({**ler_json(SYNC, {}), "configurado": topcrm.configurado()})


@app.post("/api/topcrm/sincronizar")
def rota_sincronizar_topcrm():
    try:
        return jsonify(sincronizar_topcrm())
    except topcrm.ErroTopCRM as e:
        gravar_json(SYNC, {**ler_json(SYNC, {}), "erro": str(e), "quando_erro": time.time()})
        return erro(str(e))


@app.post("/api/topcrm/importar")
def importar_topcrm():
    """Importa o export JSON da tabela estoque_veiculo (arquivo enviado ou corpo JSON)."""
    f = request.files.get("arquivo")
    try:
        veiculos = topcrm.ler_export(f.read() if f else request.get_data())
        return jsonify(sincronizar_topcrm(veiculos, origem="arquivo"))
    except topcrm.ErroTopCRM as e:
        return erro(str(e))


@app.post("/api/topcrm/aprendizado")
def importar_aprendizado_topcrm():
    """Traz o aprendizado do Studio do TopCRM: playbook (voz da loja, ganchos, estruturas, ângulos, regras) e o feedback dos roteiros
    entram em todo roteiro novo; as referências analisadas viram referências daqui (as da loja ensinam a voz)."""
    try:
        a = topcrm.ler_aprendizado()
    except topcrm.ErroTopCRM as e:
        return erro(str(e))
    with trava:
        m = ler_json(MARCA, {})
        if a["playbook"]:
            m["playbook_topcrm"] = {"conteudo": a["playbook"]["conteudo"], "fontes": a["playbook"].get("fontes"),
                                    "criado_em": str(a["playbook"].get("criado_em"))}
        m["feedback_topcrm"] = [{"carro": f"{x['marca']} {x['modelo']} {x['ano']}", "tipo": x.get("tipo"), "angulo": x.get("angulo"),
                                 "avaliacao": "aprovado" if x.get("avaliacao") == 1 else "reprovado" if x.get("avaliacao") == -1 else "",
                                 "motivo": x.get("motivo_avaliacao"), "resultado_no_ar": x.get("resultado_real")} for x in a["feedback"]]
        gravar_json(MARCA, m)
        refs = ler_json(REFS / "refs.json", [])
        ja = {r.get("topcrm_id") for r in refs}
        novas = 0
        for r in a["referencias"]:
            if r["id"] in ja:
                continue
            an = r.get("analise") or {}
            refs.append({"id": uid("r"), "topcrm_id": r["id"], "anunciante": "TopCar (Studio antigo)" if r.get("da_loja") else (r.get("titulo") or "Referência TopCRM"),
                         "link": r.get("link") or "", "casa": bool(r.get("da_loja")), "status": "importado", "usar": True, "criado": time.time(),
                         "obs": f"Importado do Studio do TopCRM. Resultados: {r.get('resultados') or '-'}. O que a loja gosta: {r.get('observacoes') or '-'}",
                         "analise_topcrm": an})
            novas += 1
        gravar_json(REFS / "refs.json", refs)
    return jsonify(playbook=bool(a["playbook"]), referencias=novas, feedback=len(a["feedback"]))


def _relogio_topcrm():
    """Enquanto o TopCRM existir: mantém igual a ele (a cada 30 min, se o banco estiver configurado)."""
    time.sleep(15)
    while True:
        if topcrm.configurado():
            try:
                sincronizar_topcrm()
            except Exception as e:  # noqa: BLE001
                print("[topcrm] sincronização falhou:", e)
        time.sleep(300)  # carro vendido some do Studio em até 5 minutos


# ---------------------------------------------------------------- Portais (controle de postagem por carro, como no TopCRM)

def lista_portais():
    lst = ler_json(PORTAIS, None)
    if lst is None:
        gravar_json(PORTAIS, PORTAIS_PADRAO)
        lst = PORTAIS_PADRAO
    return lst


@app.get("/api/portais")
def rota_portais():
    return jsonify(lista_portais())


@app.put("/api/portais")
def salvar_portais():
    lst = request.get_json(silent=True) or []
    out = []
    for x in lst:
        nome = str(x.get("nome", "")).strip()
        if nome:
            out.append({"id": x.get("id") or re.sub(r"[^a-z0-9]+", "", nome.lower()) or uid("pt"), "nome": nome,
                        "url_base": x.get("url_base", ""), "ativo": x.get("ativo", True) is not False})
    gravar_json(PORTAIS, out)
    return jsonify(out)


@app.put("/api/projetos/<pid>/portais/<portal>")
def postar_portal(pid, portal):
    """Marca o carro como postado/retirado num portal (com o link do anúncio). Sem foto não posta."""
    d = request.get_json(silent=True) or {}
    pasta = pasta_projeto(pid)
    with trava:
        pj = ler_json(pasta / "projeto.json", {})
        if d.get("postado"):
            if (pj.get("estoque") or {}).get("status") == "vendido":
                return erro("Carro vendido não pode ser postado.")
            if not ler_json(pasta / "fotos.json", []) and not (pj.get("topcrm") or {}).get("possui_fotos"):
                return erro("Este carro ainda não tem fotos — envie as fotos antes de postar no portal.")
        reg = (pj.setdefault("portais", {})).setdefault(portal, {})
        if "postado" in d:
            reg["postado"] = bool(d["postado"])
            reg["data" if d["postado"] else "removido"] = time.time()
        if "link" in d:
            reg["link"] = str(d["link"]).strip()
        gravar_json(pasta / "projeto.json", pj)
    return jsonify(pj["portais"])


# ---------------------------------------------------------------- Ficha da versão (itens de série pesquisados na web)

import ficha_versao  # noqa: E402


def pesquisar_ficha(pid):
    pasta = pasta_projeto(pid)
    pj = ler_json(pasta / "projeto.json", {})
    f = ficha_versao.pesquisar(pj.get("carro") or {})
    with trava:
        pj = ler_json(pasta / "projeto.json", {})
        pj["ficha_versao"] = f
        c = pj.setdefault("carro", {})
        if not str(c.get("diferenciais", "")).strip():  # opcionais vazios: entram os selos e diferenciais da versão
            c["diferenciais"] = "\n".join(dict.fromkeys([*f.get("selos", []), *f.get("diferenciais", [])]))
        for k in ("cambio", "motor"):
            if f.get(k) and not c.get(k):
                c[k] = f[k]
        gravar_json(pasta / "projeto.json", pj)
    print(f"[ficha] {pid}: {f.get('versao_confirmada')} ({len(f.get('itens_serie', []))} itens, confiança {f.get('confianca')})")
    return f


@app.post("/api/projetos/<pid>/ficha")
def rota_pesquisar_ficha(pid):
    try:
        return jsonify(pesquisar_ficha(pid))
    except (RuntimeError, ia.ErroIA) as e:
        return erro(str(e))


@app.post("/api/estoque/fichas")
def fichas_em_lote():
    """Pesquisa a ficha dos carros em estoque que ainda não têm (na fila da IA, até `limite` por vez — cota grátis)."""
    limite = max(1, min(int((request.get_json(silent=True) or {}).get("limite") or 10), 40))
    alvo = []
    for p in PROJETOS.iterdir():
        pj = ler_json(p / "projeto.json", {})
        if (p / "projeto.json").exists() and not eh_teste(pj.get("nome")) and (pj.get("estoque") or {}).get("status") != "vendido" \
                and not (pj.get("ficha_versao") or {}).get("itens_serie") and (pj.get("carro") or {}).get("modelo"):
            alvo.append(p.name)
    for pid in alvo[:limite]:
        fila_ia.put(lambda pid=pid: _ficha_segura(pid))
    return jsonify(enfileirados=min(len(alvo), limite), faltam=len(alvo))


def _ficha_segura(pid):
    try:
        pesquisar_ficha(pid)
    except Exception as e:  # noqa: BLE001
        print(f"[ficha] {pid}: {e}")


# ================================================================ Fotos dos carros (formulário e integrador de portais)

FOTOS_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif")


def fotos_de(pid):
    return ler_json(pasta_projeto(pid) / "fotos.json", [])


def gravar_fotos(pid, lst):
    for i, f in enumerate(lst):
        f["ordem"] = i + 1
        f["capa"] = i == 0
    gravar_json(pasta_projeto(pid) / "fotos.json", lst)


def preparar_foto(origem, pasta, fid):
    """Versão para portal (até 1920 px, JPEG 88%, sem metadados de GPS) + miniatura 480 px, na orientação certa."""
    from PIL import Image, ImageOps
    try:
        from pillow_heif import register_heif_opener  # opcional (fotos do iPhone)
        register_heif_opener()
    except ImportError:
        pass
    im = ImageOps.exif_transpose(Image.open(origem)).convert("RGB")
    w, h = im.size
    grande = im.copy(); grande.thumbnail((1920, 1920), Image.LANCZOS)
    grande.save(pasta / f"{fid}.jpg", "JPEG", quality=88, optimize=True, progressive=True)
    mini = im.copy(); mini.thumbnail((480, 480), Image.LANCZOS)
    mini.save(pasta / f"{fid}_mini.jpg", "JPEG", quality=80, optimize=True)
    return {"w": grande.size[0], "h": grande.size[1], "orig_w": w, "orig_h": h}


@app.get("/api/projetos/<pid>/fotos")
def listar_fotos(pid):
    return jsonify(fotos_de(pid))


@app.post("/api/projetos/<pid>/fotos")
def enviar_fotos(pid):
    pasta = pasta_projeto(pid) / "fotos"
    pasta.mkdir(exist_ok=True)
    novas, erros = [], []
    for f in request.files.getlist("arquivos"):
        ext = Path(f.filename or "foto.jpg").suffix.lower()
        if ext not in FOTOS_EXT:
            erros.append(f"{f.filename}: formato não suportado")
            continue
        fid = uid("f")
        orig = pasta / f"{fid}_original{ext}"
        f.save(orig)
        try:
            info = preparar_foto(orig, pasta, fid)
        except Exception as e:  # noqa: BLE001
            erros.append(f"{f.filename}: {str(e)[:80]}")
            orig.unlink(missing_ok=True)
            continue
        novas.append({"id": fid, "nome": f.filename, "arquivo": f"fotos/{fid}.jpg", "mini": f"fotos/{fid}_mini.jpg",
                      "original": f"fotos/{orig.name}", "criado": time.time(), **info})
    with trava:
        lst = fotos_de(pid) + novas
        gravar_fotos(pid, lst)
        pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
        pj["fotos_total"] = len(lst)
        gravar_json(pasta_projeto(pid) / "projeto.json", pj)
    return jsonify(enviadas=len(novas), erros=erros, fotos=fotos_de(pid))


@app.put("/api/projetos/<pid>/fotos")
def ordenar_fotos(pid):
    """Recebe a nova ordem (lista de ids); a primeira é a capa."""
    ordem = (request.get_json(silent=True) or {}).get("ordem") or []
    with trava:
        lst = fotos_de(pid)
        idx = {f["id"]: f for f in lst}
        nova = [idx[i] for i in ordem if i in idx] + [f for f in lst if f["id"] not in ordem]
        gravar_fotos(pid, nova)
    return jsonify(fotos_de(pid))


@app.delete("/api/projetos/<pid>/fotos/<fid>")
def apagar_foto(pid, fid):
    pasta = pasta_projeto(pid) / "fotos"
    with trava:
        lst = [f for f in fotos_de(pid) if f["id"] != fid]
        gravar_fotos(pid, lst)
        pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
        pj["fotos_total"] = len(lst)
        gravar_json(pasta_projeto(pid) / "projeto.json", pj)
    for arq in pasta.glob(f"{secure_filename(fid)}*"):
        arq.unlink(missing_ok=True)
    return jsonify(ok=True)


@app.get("/api/projetos/<pid>/fotos.zip")
def zip_fotos(pid):
    """Todas as fotos do carro (versão de portal, na ordem, capa primeiro) num ZIP."""
    import io, zipfile
    pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
    c = pj.get("carro") or {}
    nome = secure_filename(f"{c.get('marca', '')}_{c.get('modelo', '')}_{c.get('ano', '')}_{c.get('placa', '')}".strip("_")) or pid
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for f in fotos_de(pid):
            z.write(pasta_projeto(pid) / f["arquivo"], f"{nome}_{f['ordem']:02d}.jpg")
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True, download_name=f"{nome}_fotos.zip")


# ================================================================ API pública do estoque (formulário dos carros e integrador de portais)

def _url(pid, rel):
    return f"{request.host_url.rstrip('/')}/media/{pid}/{rel}" if rel else None


def _token_ok():
    tok = os.environ.get("API_ESTOQUE_TOKEN", "").strip()
    return not tok or request.headers.get("Authorization", "") == f"Bearer {tok}" or request.args.get("token") == tok


def carro_publico(pid):
    pj = ler_json(PROJETOS / pid / "projeto.json", {})
    c = pj.get("carro") or {}
    tc = pj.get("topcrm") or {}
    conts = ler_conteudos(pid) if (PROJETOS / pid / "conteudos.json").exists() else []
    return {
        "id": pid, "topcrm_id": tc.get("id"), "placa": c.get("placa") or tc.get("placa"),
        "marca": c.get("marca"), "modelo": c.get("modelo"), "versao": c.get("versao"), "ano": c.get("ano"),
        "preco": c.get("preco"), "km": c.get("km"), "cor": c.get("cor"), "cambio": c.get("cambio"), "combustivel": c.get("combustivel"),
        "motor": c.get("motor"), "fipe": c.get("fipe"),
        "opcionais": [x.strip() for x in str(c.get("diferenciais", "")).splitlines() if x.strip()],
        "procedencia": c.get("procedencia"), "observacoes": c.get("observacoes"),
        "status": (pj.get("estoque") or {}).get("status", "disponivel"), "unidade": tc.get("unidade"),
        "fotos": [{"ordem": f["ordem"], "capa": f["capa"], "url": _url(pid, f["arquivo"]), "miniatura": _url(pid, f["mini"]),
                   "largura": f.get("w"), "altura": f.get("h")} for f in fotos_de(pid)] if (PROJETOS / pid / "fotos.json").exists() else [],
        "videos": [{"tipo": x["tipo"], "titulo": x.get("titulo"), "url": f"{request.host_url.rstrip('/')}{x['arquivo']}"} for x in conts if x.get("arquivo")],
        "atualizado": max((PROJETOS / pid / "projeto.json").stat().st_mtime, (PROJETOS / pid / "fotos.json").stat().st_mtime if (PROJETOS / pid / "fotos.json").exists() else 0),
    }


@app.get("/api/publico/estoque")
def api_publica_estoque():
    """Estoque para integração: ?status=disponivel (padrão: todos menos vendidos) · ?com_fotos=1."""
    if not _token_ok():
        return erro("Token inválido.", 401)
    lista = []
    for p in PROJETOS.iterdir():
        if (p / "projeto.json").exists() and not eh_teste(ler_json(p / "projeto.json", {}).get("nome")):
            lista.append(carro_publico(p.name))
    st = request.args.get("status")
    lista = [c for c in lista if (c["status"] == st if st else c["status"] != "vendido")]
    if request.args.get("com_fotos"):
        lista = [c for c in lista if c["fotos"]]
    return jsonify(total=len(lista), carros=lista)


@app.get("/api/publico/carros/<pid>")
def api_publica_carro(pid):
    if not _token_ok():
        return erro("Token inválido.", 401)
    pasta_projeto(pid)
    return jsonify(carro_publico(pid))


# ================================================================ Banco do estoque na nuvem (consultado pelos outros apps)

import nuvem  # noqa: E402

NUVEM = DADOS / "nuvem.json"


def registro_nuvem(pid):
    pj = ler_json(PROJETOS / pid / "projeto.json", {})
    c = pj.get("carro") or {}
    tc = pj.get("topcrm") or {}
    est = pj.get("estoque") or {}
    fv = pj.get("ficha_versao") or {}
    reg = {
        "placa": re.sub(r"[^A-Z0-9]", "", str(c.get("placa") or tc.get("placa") or "").upper()),
        "marca": c.get("marca"), "modelo": c.get("modelo"), "versao": c.get("versao"),
        "ano": nuvem.inteiro(c.get("ano")), "km": nuvem.inteiro(c.get("km")), "preco": nuvem.dinheiro(c.get("preco")),
        "cor": c.get("cor"), "cambio": c.get("cambio"), "combustivel": c.get("combustivel"), "motor": c.get("motor"),
        "fipe": nuvem.dinheiro(c.get("fipe")),
        "opcionais": [x.strip() for x in str(c.get("diferenciais", "")).splitlines() if x.strip()],
        "itens_serie": fv.get("itens_serie") or [],
        "procedencia": c.get("procedencia"), "observacoes": c.get("observacoes"),
        "status": est.get("status") or "disponivel", "unidade": est.get("unidade") or tc.get("unidade") or "",
        "data_entrada": est.get("entrada"), "data_venda": est.get("vendido_em"),
        "portais": {k: {"postado": bool(v.get("postado")), "link": v.get("link") or ""} for k, v in (pj.get("portais") or {}).items()},
        "topcrm_id": tc.get("id"),
    }
    pasta = PROJETOS / pid
    fotos = [{"id": f["id"], "ordem": f["ordem"], "capa": f["capa"], "largura": f.get("w"), "altura": f.get("h"),
              "arquivo": pasta / f["arquivo"], "mini": pasta / f["mini"] if f.get("mini") else None}
             for f in ler_json(pasta / "fotos.json", []) if (pasta / f["arquivo"]).exists()]
    return {"registro": reg, "fotos": fotos}


def estoque_local():
    out = {}
    for p in PROJETOS.iterdir():
        pj = ler_json(p / "projeto.json", None)
        if pj and not eh_teste(pj.get("nome")) and (pj.get("carro") or {}).get("modelo"):
            out[p.name] = registro_nuvem(p.name)
    return out


def sincronizar_nuvem(forcar=False):
    st = ler_json(NUVEM, {})
    try:
        novo, res = nuvem.sincronizar(estoque_local(), st, forcar=forcar)
    except nuvem.ErroNuvem as e:
        gravar_json(NUVEM, {**st, "erro": str(e), "quando_erro": time.time()})
        raise
    if res.get("ocupado"):
        return res
    gravar_json(NUVEM, {**novo, "quando": time.time(), "erro": "; ".join(res["erros"])[:500], "ultimo": res})
    if res["enviados"] or res["removidos"] or res["erros"]:
        print(f"[nuvem] {res}")
    return res


@app.get("/api/nuvem")
def status_nuvem():
    st = ler_json(NUVEM, {})
    r = {"configurado": nuvem.configurado(), "modo_fotos": nuvem.modo_fotos(), "quando": st.get("quando"), "erro": st.get("erro", ""),
         "ultimo": st.get("ultimo"), "enviados": len(st.get("carros") or {})}
    if request.args.get("remoto") and nuvem.configurado():
        try:
            r["remoto"] = nuvem.resumo_remoto()
        except nuvem.ErroNuvem as e:
            r["erro"] = str(e)
    return jsonify(r)


@app.post("/api/nuvem/sincronizar")
def rota_sincronizar_nuvem():
    try:
        return jsonify(sincronizar_nuvem(forcar=bool((request.get_json(silent=True) or {}).get("forcar"))))
    except nuvem.ErroNuvem as e:
        return erro(str(e))


def _relogio_nuvem():
    """Espelha o estoque na nuvem a cada minuto (só o que mudou)."""
    time.sleep(20)
    while True:
        if nuvem.configurado():
            try:
                sincronizar_nuvem()
            except Exception as e:  # noqa: BLE001
                print("[nuvem] sincronização falhou:", e)
        time.sleep(60)

# ================================================================ Peças de conteúdo: Stories e Reels planejados, produzidos pela fila

import produtor  # noqa: E402
import conteudo as cont  # noqa: E402

SUGESTOES = DADOS / "sugestoes.json"   # cada item é uma "peça" de conteúdo (Story ou Reels) com data, tipo, carro e estado
TIPOS_SUGESTAO = {
    "oferta": "Oferta rápida (preço só depois de apresentar o carro)",
    "curiosidade": "Você sabia? (o que cada equipamento do carro faz)",
    "vitrine": "Vitrine (apresentação do carro)",
    "detalhes": "O que você leva (um equipamento por cena)",
    "movimento": "Em movimento (takes + fotos)",
    "dinamica": "Dinâmica (enquete, quiz, nota ou caixinha sobre o carro)",
    "motivos": "3 motivos para levar (itens reais do carro)",
    "ficha": "Ficha rápida (ano e câmbio)",
    "reels": "Reels · tour guiado (editado dos seus takes)",
}
LOGO_PADRAO = BASE / "static" / "studio" / "logo.png"


def logo_da_marca():
    """A logo oficial: a enviada na Marca; se não houver, a que acompanha o Studio."""
    m = ler_json(MARCA, {})
    p = MARCA.parent / m["logo"] if m.get("logo") else None
    return p if p and p.exists() else (LOGO_PADRAO if LOGO_PADRAO.exists() else None)


def garantir_logo():
    """Primeira vez: a Marca passa a usar a logo oficial da TopCar (o editor e os vídeos automáticos usam a mesma)."""
    with trava:
        m = ler_json(MARCA, {})
        if not m.get("logo") and LOGO_PADRAO.exists():
            shutil.copy(LOGO_PADRAO, MARCA.parent / "logo.png")
            m["logo"] = "logo.png"
            gravar_json(MARCA, m)


def dados_do_carro(pid, baixar_fotos=False):
    """Tudo que o motor de conteúdo precisa de um carro: cadastro, fotos e takes prontos (com caminhos), ficha da versão."""
    pasta = pasta_projeto(pid)
    pj = ler_json(pasta / "projeto.json", {})
    if baixar_fotos and len(fotos_de(pid)) < 6:
        importar_fotos_autocerto(pid, 8)
    fotos = [pasta / f["arquivo"] for f in fotos_de(pid) if (pasta / f["arquivo"]).exists()]
    takes = [dict(t, arquivo=pasta / t["proxy"]) for t in midias(pid)["takes"]
             if t.get("proxy") and (pasta / t["proxy"]).exists() and t.get("status") in ("pronto", "analisado")]
    fv = pj.get("ficha_versao") or {}
    extras = list(fv.get("diferenciais") or []) + list(fv.get("itens_serie") or [])
    return pj.get("carro") or {}, fotos, takes, extras


def alterar_sugestao(sid, **campos):
    with trava:
        lst = ler_json(SUGESTOES, [])
        for s in lst:
            if s["id"] == sid:
                s.update(campos)
        gravar_json(SUGESTOES, lst)


def takes_prontos_do_carro(pid):
    """Takes já processados (com cópia de edição) e se ainda há algum sendo trabalhado."""
    tks = midias(pid)["takes"]
    prontos = [t for t in tks if t.get("proxy") and t.get("status") in ("pronto", "analisado")]
    trabalhando = any(t.get("status") in ("na fila", "processando", "analisando") for t in tks)
    return len(prontos), trabalhando


def nova_peca(pid, tipo, data, hora="", motivo="", ficha=None, modo="auto", sub="", status="sugerido", **extra):
    marca = ler_json(MARCA, {})
    ficha = ficha or next((f for f in fichas_ativas() if f["id"] == pid), None) or abort(404)
    carro = ficha["carro"]
    pj = ler_json(PROJETOS / pid / "projeto.json", {})
    fv = pj.get("ficha_versao") or {}
    ex = list(fv.get("diferenciais") or [])
    nome = cont.nome_carro(carro)
    din = {}
    if tipo == "oferta" and cont.partes_do_roteiro(tipo, sub)[1]:
        direcao, din_sub = cont.partes_do_roteiro(tipo, sub)
        try:
            tks = dados_do_carro(pid, baixar_fotos=False)[2]
        except Exception:  # noqa: BLE001
            tks = []
        din = cont.dinamica(carro, marca, din_sub, tks)
        sub = f"{direcao}+{din['sub']}"
    elif tipo == "dinamica":
        subs = list(cont.DINAMICAS)
        try:
            tks = dados_do_carro(pid, baixar_fotos=False)[2]
        except Exception:  # noqa: BLE001
            tks = []
        din = cont.dinamica(carro, marca, sub if sub in cont.DINAMICAS else subs[(dt_ordinal() + len(pid)) % len(subs)], tks)
        sub = din["sub"]
    sid = uid("s")
    ritmo_k, _ritmo, variante = ritmo_da_peca(tipo, pid, sub, sid)   # decidido já aqui: legenda e vídeo falam da mesma facilidade
    return {"id": sid, "ritmo": ritmo_k, "variante": variante, "data": data, "hora": hora, "formato": "reels" if tipo == "reels" else "story", "tipo": tipo, "projeto": pid, "carro": nome,
            "crm_id": (pj.get("topcrm") or {}).get("id"), "modo": modo, "sub": sub, "sticker": din.get("sticker"), "pergunta": din.get("pergunta"),
            "titulo": f"{cont.titulo_da_peca(tipo, sub)}: {nome}", "descricao": TIPOS_SUGESTAO[tipo], "motivo": motivo,
            "legenda": cont.legenda(tipo, carro, marca, ex, sub, variante), "status": status, "criado": time.time(), "thumb": ficha["thumb"], **extra}


def dt_ordinal():
    import datetime as _dt
    return _dt.date.today().toordinal()


def cenas_da_sugestao(s, marca):
    carro, fotos, takes, extras = dados_do_carro(s["projeto"])
    tipo = s["tipo"]
    if tipo == "movimento" and len(takes) < 2:
        tipo = "vitrine"
    if tipo != "reels" and not takes:
        raise produtor.ErroProducao("Os Stories usam os takes do carro: envie os takes (veja o roteiro de gravação) e tente de novo.")
    try:
        return cont.construir_cenas(tipo, carro, marca, [], takes, extras, s.get("sub", ""))   # só takes: foto parada não é usada
    except ValueError as e:
        raise produtor.ErroProducao(str(e)) from None


def produzir_story_narrado(sid, s):
    """Story = takes + narração (voz de vinheta de venda) + música + efeitos. Sem voz o Story não sai: a peça fica em erro para tentar de novo."""
    try:
        alterar_sugestao(sid, status="produzindo", etapa="montando as cenas e as falas", erro="")
        e = nova_edicao(s["projeto"], s["tipo"], s.get("sub", ""), sid)
        abertura = next((c.get("fala", "") for c in e["cenas"] if c.get("fala")), "")
        alterar_sugestao(sid, ritmo=e.get("ritmo"), variante=e.get("variante"), gancho_tipo=playbook.classificar_gancho(abertura), gancho=abertura)  # registrado para cruzar com o desempenho depois
        total = sum(1 for c in e["cenas"] if c.get("fala", "").strip())
        e["voz"].update(status="gravando", feitas=0, total=total, erro="")
        gravar_edicao(e)
        alterar_sugestao(sid, etapa=f"gravando a narração ({total} falas)")
        narrar_edicao_job(e["id"], None)
        e = ler_edicao(e["id"])
        if e["voz"].get("status") != "pronta":
            raise produtor.ErroProducao("A narração não foi gravada (" + (e["voz"].get("erro") or "a voz da IA não respondeu") + "). O Story só sai com voz: tente de novo em alguns minutos.")
        alterar_sugestao(sid, etapa="renderizando o vídeo")
        renderizar_edicao(e["id"])
        e = ler_edicao(e["id"])
        if e["status"] != "pronto":
            raise produtor.ErroProducao(e.get("erro") or "Não consegui renderizar o vídeo.")
        alterar_sugestao(sid, previa=e["saida"]["previa"], dur=e["saida"]["dur"])
    except Exception as ex:  # noqa: BLE001
        alterar_sugestao(sid, status="erro", etapa="", erro=str(ex)[-250:])


def produzir_sugestao(sid):
    """Roda na fila única de vídeo: monta as cenas, renderiza e agenda a peça com o arquivo pronto."""
    s = next((x for x in ler_json(SUGESTOES, []) if x["id"] == sid), None)
    if not s or s.get("status") not in ("na fila", "produzindo"):
        return
    if s["tipo"] != "reels":
        return produzir_story_narrado(sid, s)
    try:
        alterar_sugestao(sid, status="produzindo", etapa="preparando as cenas", erro="")
        marca = ler_json(MARCA, {})
        cenas = cenas_da_sugestao(s, marca)
        pasta = RENDERS / sid
        pasta.mkdir(parents=True, exist_ok=True)
        musica_item, escolher, rec = usar_audio(s["tipo"])
        if musica_item and musica_item.get("credito") and musica_item["credito"] not in (s.get("legenda") or ""):
            alterar_sugestao(sid, legenda=((s.get("legenda") or "").rstrip() + NL * 2 + musica_item["credito"]).strip())
        mudo = pasta / f"mudo_{uid()}.mp4"
        dur = produtor.produzir(cenas, mudo, marca, progresso=lambda t: alterar_sugestao(sid, etapa=t), logo=logo_da_marca())
        alterar_sugestao(sid, etapa="misturando o áudio")
        efs = ed.plano_de_efeitos([dict(c, id=f"c{k}") for k, c in enumerate(cenas)], escolher)
        produtor.mixar_audio(mudo, pasta / "story.mp4", dur, [], (BIB.caminho(musica_item["id"]), 0.5, False) if musica_item else None,
                             [(BIB.caminho(x["id"]), x["t"], x["vol"]) for x in efs if BIB.caminho(x["id"])])
        mudo.unlink(missing_ok=True)
        lembrar_audio(rec, musica_item)
        arquivo = f"/studio/renders/{sid}/story.mp4"
        with trava:
            cal = ler_json(CALENDARIO, [])
            e = next((x for x in cal if x.get("sugestao") == sid), None)
            if not e:
                e = {"id": uid("e"), "sugestao": sid, "criado": time.time()}
                cal.append(e)
            e.update(data=s["data"], hora=s.get("hora", ""), tipo="Reels" if s.get("formato") == "reels" else "Stories", titulo=s["titulo"], projeto=s["projeto"],
                     legenda=s.get("legenda", ""), status="planejado", arquivo=arquivo, carro=s.get("carro", ""))
            gravar_json(CALENDARIO, cal)
        alterar_sugestao(sid, status="pronto", etapa="", arquivo=arquivo, video=f"/studio/previa/{sid}/story.mp4", previa=f"/studio/previa/{sid}/story.jpg",
                         dur=dur, produzido=time.time(), entrada=e["id"])
    except Exception as ex:  # noqa: BLE001
        alterar_sugestao(sid, status="erro", etapa="", erro=str(ex)[-250:])


def _cartas_para_planejar():
    cartas = []
    for f in fichas_ativas():
        if f["estoque"].get("status") != "disponivel" or f["etapa"] == "cadastrar":
            continue
        pj = ler_json(PROJETOS / f["id"] / "projeto.json", {})
        fv = pj.get("ficha_versao") or {}
        itens = [t for t, _, _ in cont.curiosidades_do_carro(f["carro"], list(fv.get("diferenciais") or []))]
        cartas.append({"pid": f["id"], "nome": cont.nome_carro(f["carro"]), "dias": f["dias_no_estoque"],
                       "fotos": max(len(pj.get("autocerto_fotos") or []), f["fotos"]), "takes": takes_prontos_do_carro(f["id"])[0], "itens": itens, "ficha": f})
    return cartas


def planejar_semana_auto(inicio=None, refazer=False):
    """Cronograma da semana: Stories (2 por dia) e Reels (seg, qua, sex) com carros do estoque, sem repetir. Só cria o que falta."""
    import datetime as _dt
    hoje = _dt.date.today()
    inicio = inicio or cont.inicio_da_semana(hoje)
    fim = inicio + _dt.timedelta(days=6)
    marca = ler_json(MARCA, {})
    with trava:
        lst = ler_json(SUGESTOES, [])
        if refazer:  # recomeça a semana: descarta o que ainda é só sugestão
            for s in lst:
                if inicio.isoformat() <= s["data"] <= fim.isoformat() and s["status"] in ("sugerido", "gravar"):
                    s["status"] = "descartado"
        semana = [s for s in lst if inicio.isoformat() <= s["data"] <= fim.isoformat()]
        cartas = _cartas_para_planejar()
        por_pid = {c["pid"]: c for c in cartas}
        evitar = {(x["projeto"], x["tipo"]) for x in lst if x["status"] == "descartado" and inicio.isoformat() <= x["data"] <= fim.isoformat()}
        novas = cont.planejar_semana(inicio, cartas, semana, marca, evitar)
        criadas = []
        for n in novas:
            if n["data"] < hoje.isoformat():
                continue
            c = por_pid[n["projeto"]]
            sub_semana = ""
            melhor = playbook.melhor_direcao(lst)
            if n["tipo"] == "oferta" and melhor and len(criadas) % 3 != 2:  # prioriza o que mais rende; 1 em cada 3 testa o completo
                carro_, _f, _t, extras_ = dados_do_carro(n["projeto"], baixar_fotos=False)
                if melhor in [d["chave"] for d in cont.direcoes_do_carro(carro_, marca, extras_)]:
                    sub_semana = melhor
            motivo = f"{c['dias']} dias no pátio" if c["dias"] >= 15 else "Carro novo no pátio"
            if n["tipo"] == "reels":
                motivo += "; roteiro de gravação pronto" + ("; já tem takes" if c["takes"] else "")
            criadas.append(nova_peca(n["projeto"], n["tipo"], n["data"], n["hora"], motivo, ficha=c["ficha"], modo="auto", sub=sub_semana))
        gravar_json(SUGESTOES, lst + criadas)
    return criadas


def gerar_sugestoes_dia(n=3, forcar=False):
    """Peças de hoje (Stories e Reels). Planeja a semana se faltar; `forcar` troca os Stories ainda não aprovados por outros carros."""
    import datetime as _dt
    hoje = _dt.date.today().isoformat()
    if forcar:
        with trava:
            lst = ler_json(SUGESTOES, [])
            for s in lst:
                if s["data"] == hoje and s["status"] == "sugerido" and s.get("formato", "story") == "story":
                    s["status"] = "descartado"
            gravar_json(SUGESTOES, lst)
    planejar_semana_auto()
    if _dt.date.today().weekday() >= 4:  # sexta a domingo: já deixa a semana seguinte pronta
        planejar_semana_auto(cont.inicio_da_semana(_dt.date.today()) + _dt.timedelta(days=7))
    return [s for s in ler_json(SUGESTOES, []) if s["data"] == hoje and s["status"] != "descartado"]


def _com_crm(lst):
    """Peças antigas não guardavam o id do carro no CRM: completa."""
    mapa = None
    for s in lst:
        s.setdefault("formato", "reels" if s.get("tipo") == "reels" else "story")
        s.setdefault("hora", "")
        if not s.get("crm_id"):
            mapa = mapa or {p.name: (ler_json(p / "projeto.json", {}).get("topcrm") or {}).get("id") for p in PROJETOS.iterdir()}
            s["crm_id"] = mapa.get(s["projeto"])
    return lst


@app.get("/api/sugestoes")
def listar_sugestoes():
    import datetime as _dt
    hoje = _dt.date.today()
    de = request.args.get("de") or (hoje - _dt.timedelta(days=7)).isoformat()
    ate = request.args.get("ate") or (hoje + _dt.timedelta(days=21)).isoformat()
    vivos = {p.name for p in PROJETOS.iterdir()}
    return jsonify(_com_crm(sorted([s for s in ler_json(SUGESTOES, []) if de <= s["data"] <= ate and s["status"] != "descartado" and s["projeto"] in vivos],
                                   key=lambda s: (s["data"], s.get("hora", ""), s.get("formato", "story")))))


@app.post("/api/sugestoes/gerar")
def rota_gerar_sugestoes():
    d = request.get_json(silent=True) or {}
    return jsonify(gerar_sugestoes_dia(int(d.get("quantidade") or 3), bool(d.get("forcar"))))


@app.post("/api/semana/planejar")
def rota_planejar_semana():
    import datetime as _dt
    d = request.get_json(silent=True) or {}
    try:
        inicio = cont.inicio_da_semana(_dt.date.fromisoformat(d["inicio"])) if d.get("inicio") else None
    except ValueError:
        return erro("Data inválida.")
    return jsonify(criadas=len(planejar_semana_auto(inicio, bool(d.get("refazer")))))


def _peca(sid):
    return next((x for x in ler_json(SUGESTOES, []) if x["id"] == sid), None) or abort(404)


@app.get("/api/sugestoes/<sid>")
def obter_sugestao(sid):
    return jsonify(_com_crm([_peca(sid)])[0])


def enfileirar(sid):
    alterar_sugestao(sid, status="na fila", etapa="aguardando a vez na fila", erro="", aprovado=time.time())
    fila.put(lambda: produzir_sugestao(sid))


def avancar_pecas(pid=None):
    """Esteira: Reels com roteiro que esperavam takes avançam quando os takes ficam prontos (e, no modo automático, já vão para a edição)."""
    for s in ler_json(SUGESTOES, []):
        if s.get("status") != "roteiro" or s["tipo"] != "reels" or (pid and s["projeto"] != pid):
            continue
        n, trabalhando = takes_prontos_do_carro(s["projeto"])
        if n >= 3 and not trabalhando:
            alterar_sugestao(s["id"], status="takes_prontos")   # os takes chegaram: agora é a sua revisão e aprovação


def textos_da_peca(s, carro=None, marca=None, outra=False):
    """Abertura e chamada desta peça: escritas UMA vez (pela IA) e guardadas, para o vídeo sair exatamente como foi aprovado."""
    atual = s.get("textos")
    if atual and atual.get("ia") and (abordagem.cita_cor(atual.get("gancho")) or abordagem.cita_cor(atual.get("chamada"))):
        atual = None   # texto antigo da IA que cita a cor: escreve de novo (regra da loja)
    if atual is not None and not outra:
        return atual
    if s["tipo"] == "reels" or os.environ.get("ABORDAGEM_IA", "1") == "0":
        return atual or {}
    carro = carro if carro is not None else dados_do_carro(s["projeto"], baixar_fotos=False)[0]
    direcao = cont.DIRECOES[cont.partes_do_roteiro(s["tipo"], s.get("sub", ""))[0]][0] if s["tipo"] in ("oferta", "dinamica") else ""
    nova = abordagem.gerar(carro, s["tipo"], marca or ler_json(MARCA, {}), direcao=direcao, ideia=s.get("ideia", ""))
    textos = {"gancho": nova["gancho"], "chamada": nova.get("chamada", ""), "angulo": nova.get("angulo", ""), "ia": True} if nova else (atual or {})
    alterar_sugestao(s["id"], textos=textos)
    s["textos"] = textos
    return textos


def roteiro_da_peca(s, carro, takes, extras, marca=None):
    """(chave_do_ritmo, ritmo, cenas) como o vídeo vai sair."""
    marca = marca or ler_json(MARCA, {})
    k, r, variante = ritmo_da_peca(s["tipo"], s["projeto"], s.get("sub", ""), s["id"])
    t = textos_da_peca(s, carro, marca)
    cenas = cont.construir_cenas(s["tipo"], carro, marca, [], takes, extras, s.get("sub", ""), variante, abertura=t.get("gancho") or None, chamada=t.get("chamada") or None)
    return k, r, (cenas if s["tipo"] == "reels" else fala_tela.aplicar_todas(cenas))


@app.post("/api/sugestoes/<sid>/textos")
def textos_da_sugestao(sid):
    """Antes de aprovar: salvar a abertura/chamada que você escreveu, ou pedir outra para a IA."""
    s = _peca(sid)
    d = request.get_json(silent=True) or {}
    if d.get("outra"):
        antes = (s.get("textos") or {}).get("gancho")
        novos = textos_da_peca(s, outra=True)
        if not novos.get("gancho") or novos.get("gancho") == antes:
            return erro("A IA não respondeu agora (cota ou instabilidade). O texto atual foi mantido; você também pode escrever o seu.")
    else:
        limpa = lambda k: " ".join(str(d.get(k) or "").split())[:160]  # noqa: E731
        antes = s.get("textos") or {}
        textos = {"gancho": limpa("abertura"), "chamada": limpa("chamada"), "ia": False}
        alterar_sugestao(sid, textos=textos)
    return jsonify(_peca(sid))


@app.get("/api/sugestoes/<sid>/previa")
def previa_sugestao(sid):
    """Prévia para revisar antes de aprovar: as cenas (miniatura do take, texto na tela, fala da narração e tempo), o adesivo e a legenda."""
    s = _peca(sid)
    marca = ler_json(MARCA, {})
    carro, _fotos, takes, extras = dados_do_carro(s["projeto"])
    if not takes:
        return erro("Este carro ainda não tem takes prontos.")
    try:
        _k, _r, cenas = roteiro_da_peca(s, carro, takes, extras, marca)
    except ValueError as e:
        return erro(str(e))
    thumbs = {str(x["arquivo"]): f"/studio/media/{s['projeto']}/{x['thumb']}" for x in takes if x.get("thumb")}
    narrado = s["tipo"] != "reels"
    saida = [{"n": i + 1, "titulo": c.get("titulo", ""), "destaque": c.get("destaque", ""), "detalhe": c.get("detalhe", ""),
              "dur": (round(max(1.4, len(str(c.get("fala") or "")) / 12.5 + 0.4), 1) if narrado and c.get("fala") else round(float(c.get("dur") or 3), 1)),  # no Story a cena dura o que a fala dura (estimado: ~12 letras/s)
              "thumb": thumbs.get(str(c.get("arquivo")), ""), "fala": (c.get("fala") if "fala" in c else ed.fala_da_cena(c, carro, marca, i, len(cenas))) if narrado else ""}
             for i, c in enumerate(cenas)]
    avaliacao = avaliador.avaliar(saida, s["tipo"]) if narrado else None
    return jsonify(cenas=saida, total=round(sum(x["dur"] for x in saida), 1), narrado=narrado, avaliacao=avaliacao, ritmo=_k, ritmo_nome=_r["nome"], textos=textos_da_peca(s), abertura=next((x["fala"] for x, c in zip(saida, cenas) if not c.get("pergunta")), ""), chamada=saida[-1]["fala"] if saida else "", sticker=s.get("sticker"), pergunta=s.get("pergunta"), legenda=s.get("legenda", ""))


@app.post("/api/sugestoes/<sid>/aprovar")
def aprovar_sugestao(sid):
    """Story/dinâmica: vai para a fila de edição (precisa de takes). Reels: vira roteiro e espera os takes (edita sozinho ao chegarem)."""
    s = _peca(sid)
    if s["status"] in ("preparando", "na fila", "produzindo"):
        return jsonify(s)
    n, trabalhando = takes_prontos_do_carro(s["projeto"])
    if s["tipo"] == "reels":
        if s["status"] in ("takes_prontos", "editando", "erro") and n >= 3 and not trabalhando:
            enfileirar(sid)   # você revisou e aprovou: gera o Reels
        elif s["status"] in ("takes_prontos", "editando", "erro"):
            alterar_sugestao(sid, status="roteiro", erro="", roteiro_em=time.time())
        else:
            alterar_sugestao(sid, status="roteiro", modo="auto", erro="", roteiro_em=time.time())
            avancar_pecas(s["projeto"])   # se os takes já existem, vai direto para a revisão
        return jsonify(_peca(sid))
    if n < 1:
        return erro("Os Stories usam os takes do carro. Grave e envie os takes antes (o roteiro de gravação está na aba Roteiros).")
    try:  # trava de qualidade: o roteiro precisa passar nos itens críticos (preço fora da abertura, WhatsApp no fim, sem promessa de crédito, sem cena muda)
        carro, _f, takes, extras = dados_do_carro(s["projeto"], baixar_fotos=False)
        cenas = roteiro_da_peca(s, carro, takes, extras)[2]
        av = avaliador.avaliar(cenas, s["tipo"])
        if av["bloqueia"]:
            falhas = "; ".join(x["msg"] for x in av["checks"] if x["critico"] and not x["ok"])
            return erro("O roteiro não passou na trava de qualidade: " + falhas)
    except ValueError as e:
        return erro(str(e))
    enfileirar(sid)
    return jsonify(_peca(sid))


@app.post("/api/esteira/limpar")
def limpar_esteira():
    """Tira da esteira tudo que está em andamento (roteiro, takes prontos, edição, fila, erro). Vídeos prontos e postados ficam."""
    n = 0
    with trava:
        lst = ler_json(SUGESTOES, [])
        for x in lst:
            if x.get("status") in ("roteiro", "gravar", "takes_prontos", "editando", "preparando", "na fila", "produzindo", "erro"):
                x["status"] = "descartado"
                n += 1
        gravar_json(SUGESTOES, lst)
    return jsonify(removidas=n)


@app.post("/api/sugestoes/<sid>/gravar")
def sugestao_gravar(sid):
    """Compatível: confirma o roteiro e espera os takes."""
    s = _peca(sid)
    if s["status"] in ("sugerido", "gravar"):
        alterar_sugestao(sid, status="roteiro", roteiro_em=time.time())
    avancar_pecas(s["projeto"])
    return jsonify(_peca(sid))


@app.post("/api/sugestoes/<sid>/modo")
def sugestao_modo(sid):
    """Escolhe quem edita: 'auto' (o Studio, quando os takes chegarem) ou 'editor' (você, no editor)."""
    modo = (request.get_json(silent=True) or {}).get("modo")
    if modo not in ("auto", "editor"):
        return erro("Modo inválido.")
    alterar_sugestao(sid, modo=modo)
    avancar_pecas(_peca(sid)["projeto"])
    return jsonify(_peca(sid))


@app.post("/api/sugestoes/<sid>/editar")
def sugestao_editar(sid):
    """Você vai editar no editor: a peça fica 'editando' até finalizar o vídeo."""
    _peca(sid)
    alterar_sugestao(sid, status="editando", modo="editor", editando_em=time.time(), erro="")
    return jsonify(_peca(sid))


def anexar_video(sid, arquivo):
    """Liga um vídeo já exportado (url /studio/renders/<id>/<arquivo>) à peça e a marca como pronta."""
    s = _peca(sid)
    partes = arquivo.strip("/").split("/")
    jid, nome = (partes[-2], partes[-1]) if len(partes) >= 2 else ("", "")
    alvo = RENDERS / secure_filename(jid) / secure_filename(nome)
    if not alvo.exists():
        raise ValueError("Não encontrei esse vídeo exportado.")
    with trava:
        cal = ler_json(CALENDARIO, [])
        e = next((x for x in cal if x.get("sugestao") == sid), None)
        if not e:
            e = {"id": uid("e"), "sugestao": sid, "criado": time.time()}
            cal.append(e)
        e.update(data=s["data"], hora=s.get("hora", ""), tipo="Reels" if s.get("formato") == "reels" else "Stories", titulo=s["titulo"], projeto=s["projeto"],
                 legenda=s.get("legenda", ""), status="planejado", arquivo=f"/studio/renders/{jid}/{nome}", carro=s.get("carro", ""))
        gravar_json(CALENDARIO, cal)
    alterar_sugestao(sid, status="pronto", etapa="", arquivo=f"/studio/renders/{jid}/{nome}", video=f"/studio/previa/{jid}/{nome}", produzido=time.time(), entrada=e["id"], erro="")


@app.post("/api/sugestoes/<sid>/finalizar")
def sugestao_finalizar(sid):
    """Finaliza a peça com o vídeo que você editou: o enviado pelo editor ou, sem informar, o último exportado depois que você começou a editar."""
    s = _peca(sid)
    arquivo = (request.get_json(silent=True) or {}).get("arquivo")
    if not arquivo:
        desde = s.get("editando_em") or 0
        achados = []
        for pasta in RENDERS.iterdir():
            if ler_json(pasta / "meta.json", {}).get("projeto") != s["projeto"]:
                continue  # só vídeos exportados no editor a partir deste carro
            for f in pasta.glob("*.mp4"):
                if f.stat().st_mtime >= desde - 5:
                    achados.append((f.stat().st_mtime, f"/studio/renders/{pasta.name}/{f.name}"))
        if not achados:
            return erro("Ainda não há vídeo exportado. Abra o editor, monte o vídeo e use Exportar MP4.")
        arquivo = max(achados)[1]
    try:
        anexar_video(sid, arquivo)
    except ValueError as e:
        return erro(str(e))
    return jsonify(_peca(sid))


@app.post("/api/sugestoes/<sid>/descartar")
def descartar_sugestao(sid):
    alterar_sugestao(sid, status="descartado")
    return jsonify(ok=True)


@app.put("/api/sugestoes/<sid>")
def editar_sugestao(sid):
    d = request.get_json(silent=True) or {}
    campos = {k: d[k] for k in ("legenda", "data", "hora") if k in d}
    if d.get("tipo") in TIPOS_SUGESTAO and d["tipo"] != "reels":
        campos["tipo"] = d["tipo"]
    alterar_sugestao(sid, **campos)
    return jsonify(_peca(sid))


@app.post("/api/sugestoes/<sid>/postado")
def sugestao_postada(sid):
    s = _peca(sid)
    alterar_sugestao(sid, status="postado", postado=time.time())
    if s.get("entrada"):
        with trava:
            cal = ler_json(CALENDARIO, [])
            for e in cal:
                if e["id"] == s["entrada"]:
                    e["status"] = "postado"
            gravar_json(CALENDARIO, cal)
    return jsonify(ok=True)


@app.post("/api/sugestoes/<sid>/desempenho")
def sugestao_desempenho(sid):
    """Métricas reais da peça depois de postada (views, reações, conversas no WhatsApp): é com isso que o Studio aprende o que repetir."""
    _peca(sid)
    d = request.get_json(silent=True) or {}

    def num(k):
        try:
            return max(0, min(int(float(str(d.get(k, 0)).replace(".", "").replace(",", ".") or 0)), 10_000_000))
        except ValueError:
            return 0
    alterar_sugestao(sid, desempenho={"views": num("views"), "reacoes": num("reacoes"), "conversas": num("conversas"), "medido": time.time()})
    return jsonify(playbook.resumo(ler_json(SUGESTOES, [])))


@app.get("/api/desempenho")
def resumo_desempenho():
    return jsonify({**playbook.resumo(ler_json(SUGESTOES, [])), "regras": playbook.REGRAS, "fontes": playbook.FONTES,
                    "pesquisa": {k: v for k, v in playbook.carregar(DADOS).items() if k in ("atualizado", "tendencias", "ganchos", "fontes")}})


@app.post("/api/playbook/atualizar")
def atualizar_playbook():
    """Pesquisa na web o que está funcionando e renova os ganchos de abertura (precisa de cota da IA)."""
    try:
        novo = playbook.atualizar_pesquisa(DADOS, os.environ.get("GEMINI_API_KEY") or "", ia.MODELOS)
    except RuntimeError as e:
        return erro(str(e))
    cont.GANCHOS_EXTRAS[:] = novo["ganchos"]
    return jsonify(novo)


ESTADO_MERCADO = {"ocupado": False, "ultima": None, "resumo": None}


@app.post("/api/mercado/coletar")
def coletar_mercado():
    """Coleta (Playwright, só leitura, sem login) Shorts e anúncios de lojas de carro. Roda em segundo plano."""
    import coletores
    if not coletores.disponivel():
        return erro("O Playwright não está instalado neste computador.")
    with trava:
        if ESTADO_MERCADO["ocupado"]:
            return jsonify(ESTADO_MERCADO)
        ESTADO_MERCADO["ocupado"] = True
    buscas = (request.get_json(silent=True) or {}).get("buscas") or None

    def rodar():
        try:
            ESTADO_MERCADO.update(resumo=coletores.coletar(buscas), ultima=time.time())
        except Exception as e:  # noqa: BLE001
            ESTADO_MERCADO.update(resumo={"youtube": 0, "meta": 0, "erros": [f"{type(e).__name__}: {str(e)[:120]}"]}, ultima=time.time())
        finally:
            ESTADO_MERCADO["ocupado"] = False
    threading.Thread(target=rodar, daemon=True).start()
    return jsonify(ESTADO_MERCADO)


@app.get("/api/mercado")
def estado_mercado():
    import coletores
    try:
        dados = json.loads(coletores.ARQUIVO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        dados = {}
    return jsonify(estado=ESTADO_MERCADO, youtube=dados.get("youtube", {}), meta=dados.get("meta", {}), quando=dados.get("quando"))


@app.get("/api/stories/catalogo")
def catalogo_stories():
    """Os formatos de Story que o Studio sabe montar com os takes do carro (para a tela Criar story)."""
    return jsonify([{"tipo": t, "sub": s, "icone": i, "nome": n, "desc": d, "adesivo": a} for t, s, i, n, d, a in cont.CATALOGO_STORIES])


@app.get("/api/projetos/<pid>/direcoes")
def direcoes_do_carro(pid):
    """O que a tela Criar story oferece para ESTE carro: direcionamentos que a ficha sustenta e as dinâmicas possíveis."""
    pasta_projeto(pid)
    carro, _fotos, takes, extras = dados_do_carro(pid, baixar_fotos=False)
    marca = ler_json(MARCA, {})
    dinamicas = [{"chave": s, "nome": n, "desc": d, "adesivo": a} for t, s, _i, n, d, a in cont.CATALOGO_STORIES
                 if t == "dinamica" and cont.dinamica(carro, marca, s, takes)["sub"] == s]
    pecas = ler_json(SUGESTOES, [])
    medidas, melhor = playbook.por_direcao(pecas), playbook.melhor_direcao(pecas)
    direcoes = cont.direcoes_do_carro(carro, marca, extras)
    for d in direcoes:
        d.update(resultado=medidas.get(d["chave"]), mais_rende=d["chave"] == melhor)
    direcoes.sort(key=lambda d: not d["mais_rende"])   # o que mais rende vem primeiro (e já marcado)
    return jsonify(direcoes=direcoes, dinamicas=dinamicas, medidas=sum(x["pecas"] for x in medidas.values()))


@app.post("/api/projetos/<pid>/peca")
def criar_peca_do_carro(pid):
    """Conteúdo para hoje a partir de um carro (tela Carros e takes). tipo: reels (roteiro), dinamica, oferta, curiosidade, vitrine, detalhes, movimento.
    modo: 'auto' (o Studio edita) ou 'editor' (você edita). Stories e dinâmicas exigem takes; o Reels começa pelo roteiro e espera os takes."""
    import datetime as _dt
    d = request.get_json(silent=True) or {}
    pasta_projeto(pid)
    tipo = d.get("tipo") or "auto"
    modo = d.get("modo") if d.get("modo") in ("auto", "editor") else "auto"
    ficha = next((f for f in fichas_ativas() if f["id"] == pid), None) or abort(404)
    n, _ = takes_prontos_do_carro(pid)
    if tipo == "auto":
        tipo = "movimento" if n >= 2 else "oferta"
    if tipo not in TIPOS_SUGESTAO:
        return erro("Tipo de conteúdo desconhecido.")
    if tipo != "reels" and n < 1:
        return erro("Stories e dinâmicas usam os takes do carro. Gere o roteiro do Reels, grave e envie os takes primeiro.")
    reels = tipo == "reels"
    ideia = " ".join(str(d.get("ideia") or "").split())[:160]
    preparar = bool(d.get("preparar")) and not reels and modo == "auto" and not d.get("aprovar", True)   # pedido do CRM: não espera na tela
    s = nova_peca(pid, tipo, _dt.date.today().isoformat(), "", "Pedido por você em Carros e takes", ficha=ficha, modo=modo, sub=d.get("sub", ""), ideia=ideia,
                  status="roteiro" if reels else "preparando" if preparar else "sugerido", roteiro_em=time.time() if reels else None)
    if preparar:
        s.update(etapa="escrevendo e montando as cenas", pedido_por=str(d.get("usuario") or "")[:150])
    with trava:
        gravar_json(SUGESTOES, ler_json(SUGESTOES, []) + [s])
    if reels:
        avancar_pecas(pid)
    elif modo == "editor":
        alterar_sugestao(s["id"], status="editando", editando_em=time.time())
    elif d.get("aprovar", True):
        enfileirar(s["id"])
    elif preparar:
        fila_ia.put(lambda i=s["id"]: preparar_peca(i))
    return jsonify(_peca(s["id"]))


def preparar_peca(sid):
    """Escreve os textos e monta a prévia em segundo plano; depois a peça fica pronta para revisar e o CRM é avisado."""
    s = next((x for x in ler_json(SUGESTOES, []) if x["id"] == sid), None)
    if not s or s.get("status") != "preparando":
        return
    falha = ""
    try:
        carro, _fotos, takes, extras = dados_do_carro(s["projeto"])
        if not takes:
            falha = "Este carro ainda não tem takes prontos."
        else:
            roteiro_da_peca(s, carro, takes, extras)
    except Exception as e:  # noqa: BLE001
        print("[preparar]", sid, type(e).__name__, str(e)[:200])
        falha = str(e)[:200] if isinstance(e, ValueError) else "Não consegui montar as cenas. Abra e tente de novo."
    agora = next((x for x in ler_json(SUGESTOES, []) if x["id"] == sid), None)
    if not agora or agora.get("status") != "preparando":   # descartada enquanto preparava
        return
    alterar_sugestao(sid, status="erro" if falha else "sugerido", etapa="", erro=falha)
    avisar_crm(s, falha)


def avisar_crm(s, falha=""):
    base, token = os.environ.get("CRM_URL", "").rstrip("/"), os.environ.get("STUDIO_TOKEN", "")
    if not (base and token and s.get("pedido_por")):
        return
    try:
        import requests
        requests.post(base + "/api/studio-aviso/", headers={"X-Studio-Token": token}, timeout=15,
                      json={"usuario": s["pedido_por"], "sid": s["id"], "titulo": s.get("titulo", ""), "erro": falha})
    except Exception as e:  # noqa: BLE001  (o aviso na tela continua valendo)
        print("[aviso] não avisei o CRM:", str(e)[:120])


@app.post("/api/projetos/<pid>/story-automatico")
def story_automatico(pid):
    """Compatível com a versão anterior: Story do carro, com takes se houver."""
    return criar_peca_do_carro(pid)


@app.get("/api/roteiro/<pid>")
def roteiro_do_carro(pid):
    """Roteiro de gravação (para imprimir) do carro, já mostrando quais planos os takes existentes cobrem."""
    pasta_projeto(pid)
    carro, fotos, takes, _ = dados_do_carro(pid, baixar_fotos=False)
    r = cont.roteiro_gravacao(carro, ler_json(MARCA, {}), takes)
    r["carro"] = {**carro, "nome": cont.nome_carro(carro, versao=True)}
    r["takes"] = len(takes)
    r["thumb"] = next((f["thumb"] for f in fichas_ativas() if f["id"] == pid), None)
    r["ideias"] = ler_json(pasta_projeto(pid) / "projeto.json", {}).get("ideias_ia")
    return jsonify(r)


SCHEMA_IDEIAS = {"type": "object", "properties": {
    "ganchos": {"type": "array", "items": {"type": "string"}},
    "curiosidades": {"type": "array", "items": {"type": "string"}},
    "ideias_reels": {"type": "array", "items": {"type": "object", "properties": {"titulo": {"type": "string"}, "conceito": {"type": "string"}}, "required": ["titulo", "conceito"]}},
    "ideias_stories": {"type": "array", "items": {"type": "object", "properties": {"titulo": {"type": "string"}, "conceito": {"type": "string"}}, "required": ["titulo", "conceito"]}},
}, "required": ["ganchos", "curiosidades", "ideias_reels", "ideias_stories"]}

SISTEMA_IDEIAS = """Você é o social media de uma loja de seminovos em Olinda/PE (TopCar Veículos). Português do Brasil, jeito direto e de loja, sem exagero.
Para o carro informado, entregue: 5 ganchos de abertura (a primeira fala de um Reels, SEM falar de preço), 3 curiosidades úteis sobre o carro (só o que está na ficha ou é
conhecimento comum e verificável do modelo; se não tiver certeza, não inclua), 3 ideias de Reels e 3 ideias de Stories (com dinâmica: enquete, caixinha, quiz...) usando os takes e fotos que existem.
Nunca invente estado de conservação, histórico ou número que não esteja nos dados. Nunca prometa aprovação de crédito. O CTA é sempre o WhatsApp.
Nunca cite a cor do carro (o vídeo já mostra). De equipamento, fale só dos listados em opcionais_destaque; nunca de item básico (ABS, airbag, vidros, travas, direção, ar comum, alarme)."""


NL = chr(10)


@app.post("/api/roteiro/<pid>/ideias")
def ideias_do_carro(pid):
    """Ideias da IA para o carro (ganchos, curiosidades, Reels e Stories), respeitando as regras da loja. Guarda no projeto."""
    pasta_projeto(pid)
    carro, fotos, takes, extras = dados_do_carro(pid, baixar_fotos=False)
    marca = ler_json(MARCA, {})
    resumos = NL.join('- ' + str((t.get('analise') or {}).get('resumo', '')) for t in takes[:10])
    dados = {k: carro.get(k) for k in ('marca', 'modelo', 'versao', 'ano', 'cambio', 'preco')}
    dados['opcionais_destaque'] = cont.destaques_do_carro(carro, extras)
    pedido = NL.join([sp.texto_marca(marca), '# CARRO', json.dumps(dados, ensure_ascii=False), '# TAKES JÁ GRAVADOS', resumos, f'# FOTOS: {len(fotos)}'])
    r = ia.gerar_json(SISTEMA_IDEIAS, pedido, SCHEMA_IDEIAS, temperatura=0.9)
    r.pop("_modelo", None)
    r["quando"] = time.time()
    with trava:
        pj = ler_json(pasta_projeto(pid) / "projeto.json", {})
        pj["ideias_ia"] = r
        gravar_json(pasta_projeto(pid) / "projeto.json", pj)
    return jsonify(r)


@app.get("/previa/<jid>/<arquivo>")
def previa_render(jid, arquivo):
    """Vídeo/imagem de uma produção, para ver na tela (sem forçar o download)."""
    return send_from_directory(RENDERS / secure_filename(jid), arquivo, conditional=True)


# ================================================================ Integração com o CRM: login, endereço /studio, fotos do AutoCerto, fila e espaço

import hashlib  # noqa: E402
import hmac  # noqa: E402

PFX = "/studio"
VALIDADE_LOGIN = 12 * 3600


def _assinar(ts):
    return hmac.new(os.environ.get("STUDIO_TOKEN", "").encode(), str(ts).encode(), hashlib.sha256).hexdigest()


def cookie_login(agora=None):
    """Valor do cookie que o CRM entrega a quem está logado nele (o CRM calcula igual; aqui só se confere)."""
    ts = int(agora or time.time())
    return f"{ts}.{_assinar(ts)}"


def login_valido(valor, agora=None):
    try:
        ts, assinatura = (valor or "").split(".", 1)
        return bool(os.environ.get("STUDIO_TOKEN")) and hmac.compare_digest(assinatura, _assinar(ts)) \
            and 0 <= (agora or time.time()) - int(ts) <= VALIDADE_LOGIN
    except (ValueError, TypeError):
        return False


@app.before_request
def exigir_login():
    if os.environ.get("STUDIO_SEM_LOGIN") == "1":
        return None
    if request.path.startswith(("/static/", "/api/publico/")):
        return None
    if login_valido(request.cookies.get("studio_login")):
        return None
    tk = request.headers.get("X-Studio-Token", "")  # o CRM fala com o Studio de servidor para servidor
    if tk and os.environ.get("STUDIO_TOKEN") and hmac.compare_digest(tk, os.environ["STUDIO_TOKEN"]):
        return None
    if request.path.startswith(("/api/", "/media/", "/renders/", "/previa/", "/biblioteca/", "/refmedia/", "/marca/", "/mesa/")):
        return jsonify(erro="Sessão expirada: entre de novo pelo CRM."), 401
    from flask import redirect
    return redirect(os.environ.get("CRM_LOGIN_URL", "/ir-studio/"))


@app.after_request
def prefixar_urls_json(resp):
    """Dados antigos guardam links como /renders/… ; o Studio mora em /studio, então os links ganham o prefixo na saída."""
    if resp.mimetype == "application/json" and not resp.direct_passthrough:
        corpo = resp.get_data(as_text=True)
        novo = re.sub(r'"/(renders|media|marca|refmedia)/', r'"/studio/\1/', corpo)
        if novo != corpo:
            resp.set_data(novo)
    return resp


def importar_fotos_autocerto(pid, limite=10):
    """Baixa para o projeto as primeiras fotos do carro no AutoCerto (as que ainda não vieram), já no formato do Studio."""
    import requests
    pasta = pasta_projeto(pid)
    urls = ler_json(pasta / "projeto.json", {}).get("autocerto_fotos") or []
    ja = {f.get("origem_url") for f in fotos_de(pid)}
    (pasta / "fotos").mkdir(exist_ok=True)
    novas = []
    for u in urls:
        if len(ja) + len(novas) >= limite:
            break
        if u in ja:
            continue
        try:
            r = requests.get(u, timeout=30)
            r.raise_for_status()
            fid = uid("f")
            orig = pasta / "fotos" / f"{fid}_original.jpg"
            orig.write_bytes(r.content)
            info = preparar_foto(orig, pasta / "fotos", fid)
            orig.unlink(missing_ok=True)  # a origem é o AutoCerto; só guardamos a versão tratada
            novas.append({"id": fid, "nome": u.rsplit("/", 1)[-1][:60], "arquivo": f"fotos/{fid}.jpg", "mini": f"fotos/{fid}_mini.jpg",
                          "original": "", "origem_url": u, "criado": time.time(), **info})
        except Exception as e:  # noqa: BLE001
            print("[fotos] falhou", u[:80], str(e)[:80])
    if novas:
        with trava:
            lst = fotos_de(pid) + novas
            gravar_fotos(pid, lst)
            pj = ler_json(pasta / "projeto.json", {})
            pj["fotos_total"] = len(lst)
            gravar_json(pasta / "projeto.json", pj)
    return len(novas)


@app.post("/api/projetos/<pid>/fotos/autocerto")
def rota_fotos_autocerto(pid):
    limite = int((request.get_json(silent=True) or {}).get("limite") or 12)
    pasta_projeto(pid)
    n = importar_fotos_autocerto(pid, min(limite, 40))
    return jsonify(novas=n, fotos=fotos_de(pid))


def tamanho_pasta(pasta):
    return sum(f.stat().st_size for f in Path(pasta).rglob("*") if f.is_file()) if Path(pasta).exists() else 0


def videos_prontos(pid):
    """O carro já tem vídeo final? (postagem da agenda com arquivo, ou conteúdo marcado como pronto/postado)."""
    if any(e.get("projeto") == pid and e.get("arquivo") for e in ler_json(CALENDARIO, [])):
        return True
    return any(c.get("status") in ("pronto", "postado") or c.get("arquivo") for c in ler_conteudos(pid))


@app.get("/api/projetos/<pid>/takes/espaco")
def espaco_takes(pid):
    pasta = pasta_projeto(pid)
    return jsonify(bytes=tamanho_pasta(pasta / "takes"), takes=len(midias(pid)["takes"]), pode_liberar=videos_prontos(pid))


@app.post("/api/projetos/<pid>/takes/liberar")
def liberar_takes(pid):
    """Com o vídeo final pronto e a equipe confirmando, apaga os takes (brutos, cópias de edição e áudios) para liberar o disco.
    O vídeo final, as fotos, o roteiro e as postagens ficam."""
    if not (request.get_json(silent=True) or {}).get("confirmar"):
        return erro("Confirme para apagar os takes deste carro.")
    if not videos_prontos(pid):
        return erro("Este carro ainda não tem vídeo final pronto. Produza o vídeo antes de apagar os takes.")
    pasta = pasta_projeto(pid)
    antes = tamanho_pasta(pasta / "takes")
    qtd = len(midias(pid)["takes"])
    with trava:
        shutil.rmtree(pasta / "takes", ignore_errors=True)
        (pasta / "takes").mkdir(exist_ok=True)
        alterar_midias(pid, lambda m: m.__setitem__("takes", []))
        pj = ler_json(pasta / "projeto.json", {})
        pj["takes_liberados"] = {"quando": time.time(), "takes": qtd, "bytes": antes}
        gravar_json(pasta / "projeto.json", pj)
    return jsonify(ok=True, takes=qtd, bytes=antes)


def projeto_do_crm(crm_id):
    """Id do projeto do Studio que corresponde ao carro do CRM (ou None)."""
    for p in PROJETOS.iterdir():
        pj = ler_json(p / "projeto.json", None)
        if pj and str((pj.get("topcrm") or {}).get("id")) == str(crm_id):
            return p.name
    return None


@app.get("/api/por-crm/<int:crm_id>")
def carro_do_crm(crm_id):
    """Tudo o que o CRM mostra na ficha de um carro: takes (e a fila), Stories produzidos/sugeridos e o espaço ocupado."""
    pid = projeto_do_crm(crm_id)
    if not pid:
        try:
            sincronizar_topcrm()
        except Exception as e:  # noqa: BLE001
            return erro(f"Estoque ainda não sincronizado: {e}", 503)
        pid = projeto_do_crm(crm_id) or abort(404)
    pasta = pasta_projeto(pid)
    takes = [{k: t.get(k) for k in ("id", "nome", "status", "etapa", "dur", "thumb", "tratado", "estabilizado", "erro", "erro_trat")} | {"analisado": bool(t.get("analise"))}
             for t in midias(pid)["takes"]]
    sug = [x for x in ler_json(SUGESTOES, []) if x["projeto"] == pid and x["status"] != "descartado"]
    return jsonify(pid=pid, takes=takes, stories=sug[-8:][::-1], bytes=tamanho_pasta(pasta / "takes"), pode_liberar=videos_prontos(pid),
                   fotos=len(fotos_de(pid)))


@app.get("/api/saude")
def saude():
    """Fila e espaço: quanto falta processar, quanto disco resta e quanto os takes ocupam."""
    uso = shutil.disk_usage(DADOS)
    takes_bytes, trabalhando, aguardando = 0, 0, 0
    for p in PROJETOS.iterdir():
        takes_bytes += tamanho_pasta(p / "takes")
        for t in (ler_json(p / "midias.json", {}) or {}).get("takes", []):
            trabalhando += t.get("status") == "processando"
            aguardando += t.get("status") == "na fila"
    return jsonify(livre_gb=round(uso.free / 1024 ** 3, 1), total_gb=round(uso.total / 1024 ** 3, 1),
                   takes_gb=round(takes_bytes / 1024 ** 3, 2), processando=trabalhando, na_fila=aguardando,
                   alerta_disco=uso.free < 5 * 1024 ** 3)



# ================================================================ Biblioteca de áudio, locução e Editor fácil

import biblioteca as bib  # noqa: E402
import edicao as ed  # noqa: E402
import locucao
import avaliador
import visao
import qualidade
import voz
import abordagem
import batida
import capa
import casamento
import fala_tela
import playbook  # noqa: E402

BIB = bib.Biblioteca(DADOS / "biblioteca")
EDICOES = DADOS / "edicoes"
EDICOES.mkdir(exist_ok=True)
AUDIO_REC = DADOS / "audio_recentes.json"
TIPOS_EDICAO = ("reels", "oferta", "curiosidade", "vitrine", "detalhes", "movimento", "dinamica", "motivos", "ficha")


def preparar_biblioteca():
    """Primeira execução: gera o pacote de músicas e efeitos (~30 s) em segundo plano."""
    try:
        if len(BIB.itens()) < 50:
            n = BIB.gerar_pacote()
            print(f"[biblioteca] {n} itens criados")
    except Exception as e:  # noqa: BLE001
        print("[biblioteca] falhou:", e)


@app.get("/api/biblioteca")
def listar_biblioteca():
    return jsonify(BIB.itens())


@app.get("/biblioteca/<path:arquivo>")
def arquivo_biblioteca(arquivo):
    return send_from_directory(BIB.pasta, arquivo, conditional=True)


@app.post("/api/biblioteca/<tipo>")
def enviar_biblioteca(tipo):
    """Adiciona música ou efeito seu (MP3/WAV/M4A). Use só material que você tem direito de usar."""
    if tipo not in ("musica", "efeito"):
        return erro("Tipo inválido.")
    f = request.files.get("arquivo")
    if not f:
        return erro("Escolha um arquivo de áudio.")
    try:
        return jsonify(BIB.adicionar(tipo, f.read(), f.filename or "audio.mp3", request.form.get("nome", ""), request.form.get("categoria", "")))
    except Exception as e:  # noqa: BLE001
        return erro(f"Não consegui ler esse áudio: {str(e)[-120:]}")


ESTADO_TRILHAS = {"ocupado": False, "ultima": None, "novas": 0, "erros": []}


def renovar_trilhas():
    """Busca músicas novas (API aberta) em segundo plano; uma de cada vez."""
    import trilhas
    with trava:
        if ESTADO_TRILHAS["ocupado"]:
            return False
        ESTADO_TRILHAS["ocupado"] = True

    def rodar():
        try:
            r = trilhas.renovar(BIB)
            ESTADO_TRILHAS.update(novas=r["novas"], erros=r["erros"], ultima=time.time())
        except Exception as e:  # noqa: BLE001
            ESTADO_TRILHAS.update(novas=0, erros=[str(e)[:120]], ultima=time.time())
        finally:
            ESTADO_TRILHAS["ocupado"] = False
    threading.Thread(target=rodar, daemon=True).start()
    return True


@app.get("/api/biblioteca/trilhas")
def estado_trilhas():
    import trilhas
    return jsonify(configurado=trilhas.configurado(), remotas=sum(1 for i in BIB.itens() if i.get("origem") in ("jamendo", "incompetech")), **ESTADO_TRILHAS)


@app.post("/api/biblioteca/trilhas/renovar")
def pedir_trilhas():
    import trilhas
    if not trilhas.configurado():
        return erro("Para buscar músicas abertas, cadastre a chave gratuita do Jamendo (JAMENDO_CLIENT_ID) no servidor.")
    renovar_trilhas()
    return jsonify(ok=True)


def ciclo_trilhas():
    """A cada 24 h renova as trilhas abertas (se houver chave): a biblioteca sempre muda."""
    import trilhas
    time.sleep(60)
    while True:
        try:
            if trilhas.configurado():
                renovar_trilhas()
        except Exception as e:  # noqa: BLE001
            print("[trilhas]", e)
        time.sleep(24 * 3600)


@app.delete("/api/biblioteca/<ident>")
def apagar_da_biblioteca(ident):
    return jsonify(ok=True) if BIB.remover(ident) else erro("Só dá para apagar o que você enviou.", 404)


def usar_audio(tipo_peca, n_efeitos=None):
    """Música e efeitos da biblioteca para um vídeo, revezando para não repetir os usados há pouco. Devolve (musica_item, escolher)."""
    itens = BIB.itens()
    rec = ler_json(AUDIO_REC, {"musicas": [], "efeitos": []})
    musica = bib.escolher_musica(itens, tipo_peca, rec["musicas"])

    def escolher(categorias, n):
        achados = bib.escolher_efeitos(itens, n, categorias, rec["efeitos"])
        rec["efeitos"] = (rec["efeitos"] + [e["id"] for e in achados])[-40:]
        return achados
    return musica, escolher, rec


def lembrar_audio(rec, musica):
    if musica:
        rec["musicas"] = (rec["musicas"] + [musica["id"]])[-12:]
    gravar_json(AUDIO_REC, rec)


def arquivo_edicao(eid):
    return EDICOES / f"{secure_filename(eid)}.json"


def ler_edicao(eid):
    return ler_json(arquivo_edicao(eid), None) or abort(404)


def gravar_edicao(e):
    e["atualizado"] = time.time()
    gravar_json(arquivo_edicao(e["id"]), e)


def midias_da_edicao(pid):
    pasta = pasta_projeto(pid)
    takes = [{"id": t["id"], "arquivo": t["proxy"], "dur": t.get("dur"), "thumb": f"/studio/media/{pid}/{t['thumb']}" if t.get("thumb") else "",
              "rotulo": cont.CATEGORIAS.get(cont.categoria_take(t), "") or "Take"} for t in midias(pid)["takes"]
             if t.get("proxy") and (pasta / t["proxy"]).exists() and t.get("status") in ("pronto", "analisado")]
    fotos = [{"id": f["id"], "arquivo": f["arquivo"], "thumb": f"/studio/media/{pid}/{f['mini']}"} for f in fotos_de(pid) if (pasta / f["arquivo"]).exists()]
    return takes, fotos


def ritmo_da_peca(tipo, pid, sub="", peca=None, semente=None):
    """(chave, ritmo, variante) da peça. Fica guardado na primeira vez (na prévia) para o vídeo gerado usar o MESMO roteiro que você aprovou.
    `semente`: varia o ritmo entre trabalhos do mesmo carro (a Mesa de trabalho usa o id do trabalho)."""
    s = next((x for x in ler_json(SUGESTOES, []) if x["id"] == peca), None) if peca else None
    if s and s.get("ritmo") in cont.RITMOS and s.get("variante") is not None:
        return s["ritmo"], cont.RITMOS[s["ritmo"]], int(s["variante"])
    todas = ler_json(SUGESTOES, [])
    chave, ritmo, variante = cont.ritmo_para(tipo, f"{semente or peca or pid}{sub}", playbook.pesos_por_ritmo(todas), playbook.pesos_por_ritmo(todas, campo="gancho_tipo"))
    if s:
        alterar_sugestao(peca, ritmo=chave, variante=variante)
    return chave, ritmo, variante


def nova_edicao(pid, tipo, sub="", peca=None, ideia="", variante_extra=0, semente=None):
    """O Studio monta o rascunho da edição: cenas só com takes, as falas da narração, música sugerida. Levanta ValueError se faltar take.
    `ideia`: pedido livre (ex.: o que a Mesa de trabalho recebeu); `variante_extra` troca a abertura quando o Revisor pede outra versão."""
    pasta = pasta_projeto(pid)
    carro, _fotos, takes, extras = dados_do_carro(pid)
    marca = ler_json(MARCA, {})
    ritmo_k, ritmo, variante = ritmo_da_peca(tipo, pid, sub, peca, semente)
    variante += int(variante_extra or 0)
    s_peca = next((x for x in ler_json(SUGESTOES, []) if x["id"] == peca), None) if peca else None
    if s_peca:  # a peça já tem (ou ganha agora) o texto que você viu na prévia
        nova = textos_da_peca(s_peca, carro, marca) or None
    else:
        direcao = cont.DIRECOES[cont.partes_do_roteiro(tipo, sub)[0]][0] if tipo in ("oferta", "dinamica") else ""
        nova = abordagem.gerar(carro, tipo, marca, direcao=direcao, ideia=ideia) if os.environ.get("ABORDAGEM_IA", "1") != "0" else None  # Gemini: ângulo e abertura diferentes a cada vídeo
    cenas = cont.construir_cenas(tipo, carro, marca, [], takes, extras, sub, variante, abertura=(nova or {}).get("gancho") or None, chamada=(nova or {}).get("chamada") or None)
    musica, _, _ = usar_audio(tipo)
    if ritmo["voz"] in ("vinheta", "animado"):  # vinheta de venda pede batida animada
        agitadas = [i for i in BIB.itens() if i.get("tipo") == "musica" and i.get("categoria") == "energia"]
        if agitadas:
            musica = random.choice(agitadas)
    e = {"id": uid("ed"), "projeto": pid, "tipo": tipo, "peca": peca, "criado": time.time(), "status": "rascunho", "etapa": "",
         "titulo": f"{cont.titulo_da_peca(tipo, sub)}: {cont.nome_carro(carro)}", "cenas": ed.para_cenas_editaveis(cenas, pasta, carro, marca),
         "voz": {"ligada": tipo != "reels", "estilo": ritmo["voz"], "arquivos": {}}, "musica": {"id": musica["id"], "volume": 0.5, "duck": True} if musica else None,
         "efeitos_auto": True, "ritmo": ritmo_k, "variante": variante, "abordagem": nova}
    gravar_edicao(e)
    return e


@app.post("/api/edicoes")
def criar_edicao():
    """Começa uma edição para ajustar no editor (cenas, falas, música, efeitos) e validar antes de gerar o vídeo."""
    d = request.get_json(silent=True) or {}
    pid, tipo = d.get("pid"), d.get("tipo") or "reels"
    if tipo not in TIPOS_EDICAO:
        return erro("Tipo de edição desconhecido.")
    pasta_projeto(pid)
    try:
        return jsonify(nova_edicao(pid, tipo, d.get("sub", ""), d.get("peca")))
    except ValueError as e:
        return erro(str(e))


@app.get("/api/edicoes")
def listar_edicoes():
    pid = request.args.get("pid")
    itens = [ler_json(f, {}) for f in sorted(EDICOES.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:60]]
    return jsonify([{k: x.get(k) for k in ("id", "projeto", "tipo", "titulo", "status", "peca", "atualizado")} for x in itens if x and (not pid or x.get("projeto") == pid)])


def com_tela(e):
    """Cópia da edição com o que vai aparecer em cada cena (`na_tela`) e os avisos de itens fora da ficha. Nada disso é gravado."""
    carro, _fotos, _takes, extras = dados_do_carro(e["projeto"])
    bons, basicos = cont.itens_por_valor(carro, extras)
    ficha = " ".join([x["nome"] for x in bons] + basicos + cont.difs(carro) + [str(x) for x in extras] + [str(carro.get("versao") or ""), str(carro.get("cambio") or "")])
    efetivas = fala_tela.aplicar_todas(e["cenas"])
    return {**e, "cenas": [{**c, "na_tela": fala_tela.na_tela(x), "avisos": fala_tela.avisos(c, ficha)} for c, x in zip(e["cenas"], efetivas)]}


@app.get("/api/edicoes/<eid>")
def obter_edicao(eid):
    e = ler_edicao(eid)
    takes, fotos = midias_da_edicao(e["projeto"])
    return jsonify({**com_tela(e), "disponiveis": {"takes": takes, "fotos": fotos}, "vozes": {k: v["nome"] for k, v in locucao.VOZES.items()},
                    "carro": ler_json(pasta_projeto(e["projeto"]) / "projeto.json", {}).get("carro") or {}})


@app.put("/api/edicoes/<eid>")
def salvar_edicao(eid):
    e = ler_edicao(eid)
    d = request.get_json(silent=True) or {}
    pasta = pasta_projeto(e["projeto"])
    if "cenas" in d:
        cenas = []
        for i, c in enumerate(d["cenas"][:30]):
            rel = str(c.get("arquivo") or "")
            alvo = (pasta / rel).resolve()
            if pasta.resolve() not in alvo.parents or not alvo.exists():
                return erro(f"A cena {i + 1} aponta para um arquivo que não existe.")
            cenas.append({"id": str(c.get("id") or uid("c")), "tipo": "take" if c.get("tipo") == "take" else "foto", "arquivo": rel, "ini": max(0.0, float(c.get("ini") or 0)),
                          "dur": min(max(float(c.get("dur") or 3), 0.8), 20.0), "titulo": str(c.get("titulo") or "")[:80], "destaque": str(c.get("destaque") or "")[:80],
                          "detalhe": str(c.get("detalhe") or "")[:140], "fala": str(c.get("fala") or "")[:300], "efeito": str(c.get("efeito") or ""),
                          **{k: True for k in ("tela_manual", "take_fixo", "pergunta") if c.get(k)}})
        if not cenas:
            return erro("O vídeo precisa de ao menos uma cena.")
        e["cenas"] = cenas
    for k in ("titulo", "efeitos_auto"):
        if k in d:
            e[k] = d[k]
    if "musica" in d:
        m = d["musica"]
        e["musica"] = {"id": str(m["id"]), "volume": min(max(float(m.get("volume", 0.4)), 0.0), 1.0), "duck": bool(m.get("duck", True))} if m and BIB.caminho(str(m.get("id"))) else None
    if "voz" in d:
        v = d["voz"]
        e["voz"] = {**e["voz"], "ligada": bool(v.get("ligada")), "estilo": v.get("estilo") if v.get("estilo") in locucao.VOZES else e["voz"]["estilo"]}
    gravar_edicao(e)
    return jsonify(com_tela(e))


@app.delete("/api/edicoes/<eid>")
def apagar_edicao(eid):
    arquivo_edicao(eid).unlink(missing_ok=True)
    return jsonify(ok=True)


def narrar_edicao_job(eid, ids):
    """Roda em segundo plano: grava a voz das falas e guarda o andamento na própria edição.
    Cada fala é uma chamada, com a interpretação do seu papel (energia na abertura, peso no preço, firmeza no final). A voz da IA grátis é lenta e limitada:
    por isso roda aqui, com andamento visível, e falhas aparecem como aviso (o vídeo ainda pode sair sem locução)."""
    from concurrent.futures import ThreadPoolExecutor
    e = ler_edicao(eid)
    falantes = [c for c in e["cenas"] if c.get("fala", "").strip()]
    papel = {c["id"]: locucao.papel_da_fala(c["fala"], k, len(falantes)) for k, c in enumerate(falantes)}
    alvo = [c for c in falantes if not ids or c["id"] in ids]
    estilo = e["voz"]["estilo"]
    grupos = {}
    for c in alvo:  # uma chamada por fala (as chamadas com várias falas juntas travavam a voz da IA)
        grupos[(papel[c["id"]], c["id"])] = [c]
    estado = {"feitas": 0, "erro": ""}

    ritmo = cont.RITMOS.get(e.get("ritmo")) or cont.RITMOS["vinheta"]

    def tempo_da(c):
        """Cada fala tem a sua velocidade: abertura mais viva, preço mais firme e devagar, final calmo, com pequena variação para não soar em esteira."""
        k = falantes.index(c)
        return ritmo["tempo"] + {"gancho": 0.04, "preco": -0.08, "cta": -0.03}.get(papel[c["id"]], 0) + (0, 0.025, -0.02)[k % 3]

    def guardar(c, wav, palavras=None, motor="gemini", tratado=False):
        r = salvar_wav(e["projeto"], wav, 1.0 if tratado else tempo_da(c), tratado)
        if not palavras:
            palavras = voz.estimar_palavras(c["fala"], r["dur"])
        with trava:
            atual = ler_edicao(eid)
            atual["voz"]["arquivos"][c["id"]] = {**r, "texto": c["fala"], "palavras": palavras, "motor": motor}
            estado["feitas"] += 1
            atual["voz"].update(status="gravando", feitas=estado["feitas"])
            gravar_edicao(atual)

    def grupo(item):
        (pap, _), cenas = item
        try:
            c = cenas[0]  # uma fala por chamada
            k = falantes.index(c)
            ajuste = round((ritmo["tempo"] - 1.10) * 50) + (0, 2, -2)[k % 3]  # cada ritmo fala numa velocidade; pequena variação entre as falas
            res = voz.falar(fala_tela.acentuar(c["fala"]), estilo, pap, ajuste, locucao.direcao(estilo, pap)[0])
            guardar(c, res["wav"], res["palavras"], res["motor"], tratado=True)
        except Exception as ex:  # noqa: BLE001
            estado["erro"] = estado["erro"] or str(ex)[-200:]
    # voz de vinheta com interpretação (escolha da loja): o roteiro inteiro numa chamada; se não der, o vídeo todo sai na voz padrão (nunca misturado)
    if estilo in ("vinheta", "animado") and os.environ.get("VOZ_VINHETA", "gemini") == "gemini" and not ids and len(alvo) > 1:
        try:
            for c, res in zip(alvo, voz.falar_roteiro([fala_tela.acentuar(c["fala"]) for c in alvo])):
                guardar(c, res["wav"], res["palavras"], res["motor"], tratado=True)
            grupos = {}
        except voz.ErroVoz as ex:
            print("[voz] vinheta Gemini não usada, seguindo com a voz padrão:", ex)
    with ThreadPoolExecutor(1) as pool:  # uma fala por vez, todas no mesmo modelo de voz (voz consistente e sem estourar o limite por minuto)
        list(pool.map(grupo, grupos.items()))
    with trava:
        atual = ler_edicao(eid)
        ok = estado["feitas"] == len(alvo)
        atual["voz"].update(status="pronta" if ok else "erro", feitas=estado["feitas"], erro="" if ok else (estado["erro"] or "Falhou ao gravar a voz."))
        atual["voz"]["ligada"] = atual["voz"]["ligada"] or estado["feitas"] > 0
        gravar_edicao(atual)


@app.post("/api/edicoes/<eid>/narrar")
def narrar_edicao(eid):
    """Começa a gravar a voz das falas (todas, ou só as cenas pedidas) em segundo plano; acompanhe pelo estado. A voz nova entra no vídeo."""
    e = ler_edicao(eid)
    ids = (request.get_json(silent=True) or {}).get("cenas")
    alvo = [c for c in e["cenas"] if c.get("fala", "").strip() and (not ids or c["id"] in ids)]
    if not alvo:
        return erro("Nenhuma fala para gravar. Escreva o texto da fala nas cenas.")
    if e["voz"].get("status") == "gravando":
        return jsonify(e["voz"])
    e["voz"].update(status="gravando", feitas=0, total=len(alvo), erro="")
    gravar_edicao(e)
    fila_ia.put(lambda: narrar_edicao_job(eid, ids))
    return jsonify(e["voz"])


def renderizar_edicao(eid):
    """Roda na fila: cenas + falas nas durações certas + música com ducking + efeitos variados."""
    e = ler_edicao(eid)
    try:
        e.update(status="renderizando", etapa="preparando", erro="")
        gravar_edicao(e)
        pid, pasta, marca = e["projeto"], pasta_projeto(e["projeto"]), ler_json(MARCA, {})
        vozes = {cid: v["dur"] for cid, v in (e["voz"]["arquivos"] if e["voz"]["ligada"] else {}).items() if any(c["id"] == cid and c.get("fala", "").strip() for c in e["cenas"])}
        cenas = ed.ajustar_duracoes(e["cenas"] if e.get("tipo") == "reels" else fala_tela.aplicar_todas(e["cenas"]), vozes)
        for c in cenas:  # tempo de cada palavra falada (a voz entra 0,1 s depois do início da cena): vira a legenda animada
            arq = (e["voz"]["arquivos"].get(c["id"]) if e["voz"]["ligada"] else None) or {}
            if arq.get("palavras") and c.get("fala", "").strip():
                c["palavras"] = [[w, round(x + 0.1, 3), round(y + 0.1, 3)] for w, x, y in arq["palavras"]]
        if e.get("tipo") != "reels" and os.environ.get("ESTILO_EDICAO", "editorial") != "classico":
            # a imagem acompanha a fala: falou em tela, mostra a multimídia; em sensor ou câmera de ré, a traseira (casamento.py)
            takes_a = [{"arquivo": t["arquivo"], "dur": t.get("dur"), "analise": {}} for t in midias_da_edicao(pid)[0]]
            brutos = {t.get("proxy"): t for t in midias(pid)["takes"]}
            for t in takes_a:
                t["analise"] = (brutos.get(t["arquivo"]) or {}).get("analise") or {}
            cenas = casamento.montar(cenas, takes_a)
            m_ = e.get("musica")
            if m_ and BIB.caminho(m_["id"]):  # as trocas de imagem caem na batida da trilha
                try:
                    cenas = batida.encaixar(cenas, batida.grade(BIB.caminho(m_["id"])))
                except Exception as ex_:  # noqa: BLE001  (é um acabamento: se falhar, os cortes seguem só a fala)
                    print("[batida] sem ajuste:", str(ex_)[:160])
        elif e.get("tipo") != "reels":
            pool = [{"arquivo": t["arquivo"], "dur": t.get("dur"), "inicios": visao.melhores_inicios(pasta / t["arquivo"], 1.6, 4)} for t in midias_da_edicao(pid)[0]]
            melhor = {p_["arquivo"]: p_["inicios"] for p_ in pool if p_["inicios"]}
            cenas = [{**c, "ini": melhor[c["arquivo"]][0]} if c.get("tipo") == "take" and not float(c.get("ini") or 0) and c.get("arquivo") in melhor else c for c in cenas]
            cenas = ed.dinamizar(cenas, pool, (2.2, 3.4) if os.environ.get("ESTILO_EDICAO", "editorial") != "classico" else cont.RITMOS.get(e.get("ritmo"), cont.RITMOS["vinheta"])["corte"])
        cb = ler_json(pasta / "projeto.json", {}).get("carro") or {}  # dados do carro para a cartela de título e a assinatura final
        ficha = {k: (str(cont.bonito(cb.get(k))) if cb.get(k) and k != "ano" else str(cb.get(k) or "")) for k in ("marca", "modelo", "versao", "cambio", "ano")}
        reais = [{**c, "arquivo": pasta / c["arquivo"], "carro": ficha} for c in cenas]
        inicios_s, total = ed.inicios(cenas)
        saida = RENDERS / e["id"]
        saida.mkdir(parents=True, exist_ok=True)
        mudo = saida / f"mudo_{uid()}.mp4"
        rel_motor = {}
        produtor.produzir(reais, mudo, marca, progresso=lambda t: gravar_edicao({**ler_edicao(eid), "etapa": t}), logo=logo_da_marca(), relatorio=rel_motor)
        gravar_edicao({**ler_edicao(eid), "etapa": "misturando o áudio"})
        musica_item, escolher, rec = usar_audio(e["tipo"])
        efs = ed.plano_de_efeitos(cenas, escolher) if e.get("efeitos_auto", True) else [
            {"id": c["efeito"], "t": max(inicios_s[k] - 0.05, 0), "vol": 0.6} for k, c in enumerate(cenas) if c.get("efeito") and c["efeito"] != "nenhum"]
        m = e.get("musica")
        musica_arq = (BIB.caminho(m["id"]), m["volume"], m["duck"]) if m and BIB.caminho(m["id"]) else None
        narr = [(pasta / e["voz"]["arquivos"][c["id"]]["url"], inicios_s[k] + 0.1) for k, c in enumerate(cenas) if c["id"] in vozes]
        efeitos = [(BIB.caminho(x["id"]), x["t"], x["vol"]) for x in efs if BIB.caminho(x["id"])]
        produtor.mixar_audio(mudo, saida / "video.mp4", total, narr, musica_arq, efeitos)
        mudo.unlink(missing_ok=True)
        checagem = qualidade.checar_video(saida / "video.mp4", total, narrado=bool(narr))  # portão de qualidade do vídeo pronto
        produtor.rodar(["-ss", "1", "-i", str(saida / "video.mp4"), "-frames:v", "1", "-vf", "scale=360:-2", str(saida / "video.jpg")])
        lembrar_audio(rec, musica_item if not m else next((i for i in BIB.itens() if i["id"] == m["id"]), None))
        capa_url = ""
        try:
            abre = next(c for c in reais if c.get("tipo") == "take")
            capa.gerar(abre["arquivo"], float(abre.get("ini") or 0) + 0.6, ficha, marca, logo_da_marca(), saida / "capa.jpg")
            capa_url = f"/studio/previa/{e['id']}/capa.jpg"
        except Exception as ex_:  # noqa: BLE001  (sem capa o vídeo continua valendo)
            print("[capa] não gerada:", str(ex_)[:160])
        e = ler_edicao(eid)
        e.update(status="pronto", etapa="", saida={"arquivo": f"/studio/renders/{e['id']}/video.mp4", "video": f"/studio/previa/{e['id']}/video.mp4", "previa": f"/studio/previa/{e['id']}/video.jpg",
                                                     "capa": capa_url, "dur": total, "efeitos": len(efeitos), "voz": bool(narr), "musica": bool(musica_arq), "checagem": checagem,
                                                     "motor": rel_motor})
        gravar_edicao(e)
        if e.get("peca"):
            try:
                alterar_sugestao(e["peca"], checagem=checagem, capa=capa_url)
                anexar_video(e["peca"], e["saida"]["arquivo"])
                mi = musica_item if not m else next((i for i in BIB.itens() if i["id"] == m["id"]), None)
                if mi and mi.get("credito"):
                    leg = (_peca(e["peca"]).get("legenda") or "")
                    if mi["credito"] not in leg:
                        alterar_sugestao(e["peca"], legenda=(leg.rstrip() + NL * 2 + mi["credito"]).strip())
            except Exception as ex:  # noqa: BLE001
                print("[edicao] peça:", ex)
    except Exception as ex:  # noqa: BLE001
        e = ler_edicao(eid)
        e.update(status="erro", etapa="", erro=str(ex)[-250:])
        gravar_edicao(e)


@app.post("/api/edicoes/<eid>/renderizar")
def rota_renderizar_edicao(eid):
    e = ler_edicao(eid)
    if e["status"] in ("na fila", "renderizando"):
        return jsonify(e)
    e.update(status="na fila", etapa="aguardando a vez na fila", erro="")
    gravar_edicao(e)
    fila.put(lambda: renderizar_edicao(eid))
    return jsonify(e)


@app.get("/api/edicoes/<eid>/estado")
def estado_edicao(eid):
    e = ler_edicao(eid)
    return jsonify({k: e.get(k) for k in ("status", "etapa", "erro", "saida", "voz")})


# Mesa de trabalho: os agentes (estrategista, espião, copywriter, diretor de arte, editor e revisor) e o motor HTML
import sys  # noqa: E402
import mesa  # noqa: E402

mesa.registrar(app, sys.modules[__name__])

# O Studio mora em /studio (o CRM fica na raiz do domínio)
from werkzeug.exceptions import NotFound  # noqa: E402
from werkzeug.middleware.dispatcher import DispatcherMiddleware  # noqa: E402

application = DispatcherMiddleware(NotFound(), {PFX: app})


if __name__ == "__main__":
    if not os.environ.get("GEMINI_API_KEY"):
        print("\n[!] GEMINI_API_KEY não encontrada. Copie .env.example para .env e coloque sua chave.")
        print("    Chave grátis em: https://aistudio.google.com/apikey\n")
    # Retoma takes que ficaram pela metade se o servidor foi fechado
    for pasta in PROJETOS.iterdir():
        m = ler_json(pasta / "midias.json", None)
        for t in (m or {}).get("takes", []):
            if t.get("status") in ("na fila", "processando") and not (t.get("proxy") and t.get("status") == "na fila"):
                fila.put(lambda p=pasta.name, i=t["id"]: processar_take(p, i))
            elif t.get("status") == "analisando" or (t.get("proxy") and t.get("status") == "na fila"):
                fila_ia.put(lambda p=pasta.name, i=t["id"]: analisar_take(p, i))
    for x in ler_json(SUGESTOES, []):
        if x.get("status") == "preparando":   # estavam montando as cenas quando o serviço parou
            fila_ia.put(lambda i=x["id"]: preparar_peca(i))
    for x in ler_json(SUGESTOES, []):  # Stories aprovados que ficaram pela metade
        if x.get("status") in ("na fila", "produzindo"):
            alterar_sugestao(x["id"], status="na fila")
            fila.put(lambda i=x["id"]: produzir_sugestao(i))
    for r in ler_json(REFS / "refs.json", []):  # referências que estavam na fila de estudo
        if r.get("status") in ("na fila", "analisando"):
            fila_ia.put(lambda i=r["id"]: analisar_referencia(i))
    cont.GANCHOS_EXTRAS[:] = playbook.ganchos_extras(DADOS)
    threading.Thread(target=preparar_biblioteca, daemon=True).start()
    threading.Thread(target=ciclo_trilhas, daemon=True).start()
    garantir_logo()
    try:
        avancar_pecas()
    except Exception as e:  # noqa: BLE001
        print('[esteira]', e)
    threading.Thread(target=_relogio_rotina, daemon=True).start()  # rotina diária automática
    threading.Thread(target=_relogio_topcrm, daemon=True).start()  # estoque sempre igual ao do TopCRM
    mesa.iniciar()  # mesa de trabalho: retoma trabalhos, agentes contínuos (espião e estrategista)
    porta = int(os.environ.get("PORTA", "5000"))
    print(f"Estúdio aberto em: http://localhost:{porta}/studio/   (gerador de copy rápida: /studio/copy)")
    print("Banco do estoque na nuvem:", f"ligado (fotos no {nuvem.modo_fotos()})" if nuvem.configurado() else "desligado (falta ESTOQUE_DATABASE_URL no .env)")
    try:
        from waitress import serve  # servidor de produção (mais estável que o do Flask para rodar o dia todo)
        serve(application, host=os.environ.get("HOST", "127.0.0.1"), port=porta, threads=16, channel_timeout=900,
              max_request_body_size=app.config["MAX_CONTENT_LENGTH"])
    except ImportError:
        from werkzeug.serving import run_simple
        run_simple(os.environ.get("HOST", "127.0.0.1"), porta, application, threaded=True)
