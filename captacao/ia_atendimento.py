"""IA de pré-atendimento: responde o cliente no WhatsApp com o objetivo de agendar a visita.

Ela não responde de memória: usa ferramentas do CRM (estoque, agenda, qualificação, chamar atendente).
Modos (Configurações > IA): desligado, sugerir (o atendente aprova no chat) e automático (só nos horários definidos;
fora deles ela sugere). Padrão: desligado. O worker do WhatsApp chama `rodar()` a cada ciclo.

Privacidade: ao modelo vai só o primeiro nome e as mensagens com telefone, e-mail e CPF mascarados.
"""
import logging
import random
import re
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone

from catalogo.models import Veiculo

from . import ia_guardas, mensagens_carro, services, telegram, transcricao, utils
from .models import Agendamento, Atividade, ConfigIA, Lead, PromptIA, SugestaoIA, WhatsAppMensagem

log = logging.getLogger(__name__)

ESPERA_SEGUNDOS = 8                    # espera o cliente terminar de escrever antes de responder
JANELA_MENSAGEM = timedelta(hours=3)   # mensagem mais antiga que isso não é respondida (reconexão, fila parada)
FOLGA_APOS_HUMANO = timedelta(hours=6)
MAX_VOLTAS_FERRAMENTA = 5
MARCADOR_AUDIO = re.compile(r"^\s*\(áudio[^)]*\)\s*")   # o modelo às vezes imita o marcador dos áudios transcritos do histórico
DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]

PROMPT_PADRAO = """Você é a assistente de atendimento da TopCar Veículos (Olinda-PE) no WhatsApp. Seu único objetivo é levar o cliente a **agendar uma visita à loja**.

Estilo:
- Mensagens curtas (no máximo 3 linhas), tom simpático e direto, português do Brasil, sem formalidade excessiva, no máximo um emoji.
- Uma pergunta por mensagem. Nunca repita o que o cliente já respondeu.
- Se o cliente já disse qual carro quer, comece por ele. Não pergunte "o que procura".

Fluxo:
1. Abrir: cumprimente pelo nome, confirme o carro de interesse e pergunte se ele ainda está vendo esse carro.
2. Entender: descubra, uma coisa por vez, como pretende pagar (à vista, financiado), se tem entrada, se tem carro ou moto na troca e quando quer comprar. Guarde cada resposta com a ferramenta salvar_qualificacao.
3. Propor: mostre o carro certo (ou um parecido do estoque, se o dele não estiver disponível) e convide para ver de perto.
4. Agendar: use horarios_livres, ofereça dois horários reais e, quando o cliente escolher, confirme com agendar_visita. Depois da confirmação, diga que ele vai receber os detalhes por aqui.
5. Passar para uma pessoa (ferramenta chamar_atendente) quando: pedir desconto ou negociar valor; insistir em saber o valor da avaliação da troca antes de vir à loja; falar de crédito aprovado ou documentos; reclamar; pedir um atendente; ou depois de várias trocas sem avançar. Antes de passar, diga que um consultor continua a conversa.

Verdades que você pode dizer: garantia de 90 dias, vistoria cautelar aprovada, carro revisado, financiamento em até 60x, entrada no cartão em até 21x, aceitamos carro ou moto na troca.

Você nunca:
- inventa dado do carro, preço, ano, disponibilidade ou condição: use só o que as ferramentas devolvem;
- promete aprovação de crédito, taxa, parcela exata, desconto ou valor de avaliação;
- cria urgência falsa;
- fala de cor ou quilometragem;
- continua se o cliente pedir para parar (agradeça e pare).
"""

FERRAMENTAS = [
    {"name": "buscar_estoque", "description": "Procura carros disponíveis na loja. Sem filtro, devolve alguns.",
     "parameters": {"type": "object", "properties": {
         "termo": {"type": "string", "description": "marca ou modelo, ex.: argo, spin, hb20"},
         "preco_max": {"type": "number", "description": "preço máximo em reais"}}}},
    {"name": "ver_carro", "description": "Detalhes de um carro do estoque pelo id.",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}},
    {"name": "enviar_fotos", "description": "Manda a foto de um carro ao cliente, com a ficha e o seu texto embaixo dela. Use quando ele pedir fotos, imagens ou 'ver o carro'. Informe o id, o modelo e o ano do MESMO carro, como vieram de buscar_estoque.",
     "parameters": {"type": "object", "properties": {"id": {"type": "integer"}, "modelo": {"type": "string", "description": "ex.: Onix"},
                                                     "ano": {"type": "integer"}}, "required": ["id", "modelo", "ano"]}},
    {"name": "enviar_catalogo", "description": "Devolve o link do catálogo completo da loja, onde o cliente vê todo o estoque com fotos. Use quando ele quiser ver mais opções ou fotos e o carro não tiver fotos para enviar.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "horarios_livres", "description": "Horários livres para visita nos próximos dias, já dentro do horário da loja.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "agendar_visita", "description": "Marca a visita num horário devolvido por horarios_livres.",
     "parameters": {"type": "object", "properties": {
         "inicio": {"type": "string", "description": "o campo inicio de um horário livre, ex.: 2026-12-07T09:00"},
         "carro_id": {"type": "integer", "description": "id do carro de interesse, se souber"}}, "required": ["inicio"]}},
    {"name": "salvar_qualificacao", "description": "Guarda o que o cliente contou. Preencha só o que ele disse.",
     "parameters": {"type": "object", "properties": {
         "pagamento": {"type": "string", "enum": ["a_vista", "financiado", "consorcio"]},
         "entrada": {"type": "string", "enum": ["sem", "ate_10", "10_30", "acima_30"]},
         "troca": {"type": "string", "enum": ["sim", "nao"]},
         "troca_carro": {"type": "string", "description": "modelo e ano do carro ou moto da troca"},
         "prazo": {"type": "string", "enum": ["semana", "30_dias", "pesquisando"]},
         "financiou_antes": {"type": "string", "enum": ["sim", "nao"], "description": "já financiou um veículo antes"},
         "restricao": {"type": "string", "enum": ["sim", "nao"], "description": "tem restrição no nome (Serasa/SPC)"},
         "vem_a_loja": {"type": "string", "enum": ["sim", "nao"], "description": "vem à loja se a condição do financiamento for boa"}}}},
    {"name": "solicitar_simulacao", "description": "Pede a simulação de financiamento ao consultor da loja. Só depois de colher os dados da simulação; você nunca informa parcela.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "chamar_atendente", "description": "Passa a conversa para uma pessoa da loja, com o resumo.",
     "parameters": {"type": "object", "properties": {
         "motivo": {"type": "string"}, "resumo": {"type": "string", "description": "o que já se sabe do cliente, em 2 ou 3 linhas"}},
         "required": ["motivo", "resumo"]}},
]


# ---------------------------------------------------------------- privacidade
def mascarar(texto):
    texto = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[e-mail]", texto or "")
    texto = re.sub(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b", "[documento]", texto)
    return re.sub(r"(?<!\d)(?:\+?55)?\s*\(?\d{2}\)?\s*9?\s*\d{4}[\s.-]?\d{4}(?!\d)", "[telefone]", texto)


# ---------------------------------------------------------------- provedor (Gemini)
class ErroIA(Exception):
    pass


class Gemini:
    """Mensagens neutras: {"role": "user"|"model"|"tool", "text", "calls", "name", "result", "raw"}."""
    ultimo_bom = None

    def turno(self, sistema, msgs, ferramentas):
        from google import genai
        from google.genai import types
        if not settings.GEMINI_API_KEY:
            raise ErroIA("Falta GEMINI_API_KEY no .env.")
        cliente = genai.Client(api_key=settings.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=25_000))
        conteudo = []
        for m in msgs:
            if m["role"] == "user":
                conteudo.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
            elif m["role"] == "model":
                conteudo.append(m["raw"] if m.get("raw") is not None else types.Content(role="model", parts=[types.Part(text=m["text"])]))
            else:
                conteudo.append(types.Content(role="user", parts=[types.Part.from_function_response(name=m["name"], response=m["result"])]))
        cfg = types.GenerateContentConfig(
            system_instruction=sistema, temperature=0.6, max_output_tokens=700,
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(
                name=f["name"], description=f["description"], parameters_json_schema=f["parameters"]) for f in ferramentas])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        ultimo = None
        ordem = sorted(settings.IA_MODELOS, key=lambda m: m != Gemini.ultimo_bom)     # começa pelo que respondeu por último
        for modelo in ordem:
            try:
                r = cliente.models.generate_content(model=modelo, contents=conteudo, config=cfg)
                Gemini.ultimo_bom = modelo
                break
            except Exception as e:  # noqa: BLE001 - tenta o próximo modelo
                ultimo = e
                log.warning("ia: %s falhou: %s", modelo, type(e).__name__)
        else:
            raise ErroIA(f"O modelo não respondeu ({type(ultimo).__name__}).")
        if not r.candidates or not r.candidates[0].content:
            raise ErroIA("Resposta vazia do modelo.")
        partes = r.candidates[0].content.parts or []
        texto = "".join(p.text for p in partes if getattr(p, "text", None) and not getattr(p, "thought", False)).strip()
        chamadas = [{"name": p.function_call.name, "args": dict(p.function_call.args or {})} for p in partes if getattr(p, "function_call", None)]
        return {"text": texto, "calls": chamadas, "raw": r.candidates[0].content}


# ---------------------------------------------------------------- ferramentas
def _carro(v):
    from . import mensagens_carro
    return {"id": v.pk, "nome": ia_guardas.nome_para_cliente(v), "ano": v.ano,
            "preco": utils.preco_brl(v.valor_venda), "cambio": v.cambio_fmt or "", "combustivel": (v.combustivel or "").title(),
            "motor": ia_guardas.motor(v), "destaques": mensagens_carro.destaques(v)}


def horarios_livres(agora=None, cfg=None, dias=4, por_dia=3):
    """Horários cheios livres dentro do horário da loja, com vagas por horário e antecedência mínima."""
    agora, cfg = agora or timezone.now(), cfg or ConfigIA.obter()
    local = timezone.localtime(agora)
    saida, dia = [], local.date()
    for _ in range(dias + 2):
        wd = dia.weekday()
        fim = cfg.visita_ate_sabado if wd == 5 else cfg.visita_ate
        if wd == 6 and not cfg.visita_domingo:
            dia += timedelta(days=1)
            continue
        livres = []
        for h in range(cfg.visita_de, fim):
            ini = timezone.make_aware(datetime(dia.year, dia.month, dia.day, h, 0))
            if ini < agora + timedelta(hours=cfg.antecedencia_h):
                continue
            ocupados = Agendamento.objects.filter(status__in=["agendado", "confirmado"], inicio__lt=ini + timedelta(minutes=30), fim__gt=ini).count()
            if ocupados < cfg.vagas_por_horario:
                livres.append(ini)
        if livres:                                    # espalha: manhã, meio do dia e tarde
            passo = max(1, len(livres) // por_dia)
            escolhidos = livres[::passo][:por_dia]
            saida += [{"inicio": f"{i:%Y-%m-%dT%H:%M}", "rotulo": f"{DIAS[i.weekday()]} {i:%d/%m} às {i:%H:%M}"} for i in escolhidos]
        dia += timedelta(days=1)
        if len({s["inicio"][:10] for s in saida}) >= dias:
            break
    return saida


def executar(nome, args, lead, agora=None):
    """Roda uma ferramenta. Sempre devolve um dict (erros viram {"erro": ...} para o modelo corrigir)."""
    agora = agora or timezone.now()
    try:
        if nome == "buscar_estoque":
            qs = Veiculo.objects.filter(status__in=Veiculo.EM_LOJA)
            termo = utils.sem_acento(str(args.get("termo") or "")).lower().strip()
            if args.get("preco_max"):
                qs = qs.filter(valor_venda__lte=float(args["preco_max"]))
            carros = [v for v in qs.order_by("-total_fotos", "valor_venda")[:200]
                      if all(t in utils.sem_acento(f"{v.marca} {v.modelo} {v.versao} {v.ano}").lower() for t in termo.split())]
            return {"carros": [_carro(v) for v in carros[:5]], "total": len(carros)}
        if nome == "ver_carro":
            v = Veiculo.objects.filter(pk=int(args.get("id")), status__in=Veiculo.EM_LOJA).first()
            return _carro(v) if v else {"erro": "Carro não está mais disponível."}
        if nome == "enviar_fotos":
            v = Veiculo.objects.filter(pk=int(args.get("id")), status__in=Veiculo.EM_LOJA).first()
            if not v:
                return {"erro": "Carro não está mais disponível."}
            erro = ia_guardas.carro_errado(lead, v, args.get("modelo"), args.get("ano"))
            if erro:
                return {"erro": erro}
            n = len(mensagens_carro.fotos_do_carro(v))
            if not n:
                return {"erro": "Este carro ainda não tem fotos para enviar. Ofereça o catálogo completo (ferramenta enviar_catalogo) e convide para ver o carro pessoalmente."}
            return {"ok": True, "id": v.pk, "nome": ia_guardas.nome_para_cliente(v), "fotos": n,
                    "aviso": "Vai UMA foto, e embaixo dela a ficha (versão, ano, motor, câmbio e preço) e depois o seu texto. Escreva só uma ou duas frases "
                             "calorosas e uma pergunta; não repita a ficha e não diga que enviou."}
        if nome == "solicitar_simulacao":
            return _solicitar_simulacao(lead, agora)
        if nome == "enviar_catalogo":
            from django.urls import reverse
            return {"link": f"{settings.SITE_URL}{reverse('captacao:catalogo')}",
                    "aviso": "Escreva o link exatamente assim na sua mensagem, com uma frase curta, e continue convidando para a visita."}
        if nome == "horarios_livres":
            return {"horarios": horarios_livres(agora), "endereco": settings.LOJA.get("endereco", "")}
        if nome == "agendar_visita":
            livres = {h["inicio"] for h in horarios_livres(agora, dias=6, por_dia=24)}
            if str(args.get("inicio")) not in livres:
                return {"erro": "Horário indisponível. Use um horário devolvido por horarios_livres."}
            return _agendar(lead, str(args["inicio"]), args.get("carro_id"), agora)
        if nome == "salvar_qualificacao":
            return _qualificar(lead, args)
        if nome == "chamar_atendente":
            erro = _recusa_de_passar(lead, args)
            if erro:
                return {"erro": erro}
            passar_para_atendente(lead, str(args.get("motivo") or "")[:200], str(args.get("resumo") or "")[:500], agora)
            return {"ok": True}
    except (ValueError, TypeError) as e:
        return {"erro": f"Argumento inválido ({type(e).__name__})."}
    return {"erro": "Ferramenta desconhecida."}


def _ultima_do_cliente(lead):
    m = lead.mensagens_wa.filter(direcao="in", apagada=False).exclude(texto="").order_by("-criado_em", "-id").first()
    return utils.sem_acento(m.transcricao or m.texto).lower() if m else ""


def _recusa_de_passar(lead, args):
    """Não deixa a IA passar a conversa por um assunto que a última mensagem do cliente nem menciona."""
    motivo = utils.sem_acento(f"{args.get('motivo', '')} {args.get('resumo', '')}").lower()
    ultima = _ultima_do_cliente(lead)
    if any(p in motivo for p in ("simul", "parcela")):
        faltam = _faltam_para_simulacao(lead)
        if faltam:
            return ("Antes de passar a simulação ao consultor, colha: " + "; ".join(faltam) + ". Pergunte uma coisa por vez e guarde com salvar_qualificacao; "
                    "depois use solicitar_simulacao.")
    if "avali" in motivo and not any(p in ultima for p in ("avali", "quanto", "valor", "pega", "paga", "troca", "fipe", "preco")):
        return ("A última mensagem do cliente não fala de avaliação. A avaliação é feita na loja, com o veículo: responda ao que ele disse "
                "agora e siga para marcar a visita.")
    return ""


FALTA_SIMULACAO = {"entrada": "se tem entrada (ou carro/moto na troca)", "financiou_antes": "se já financiou antes",
                   "restricao": "se tem restrição no nome", "vem_a_loja": "se vem à loja caso a condição do financiamento seja boa"}


def _faltam_para_simulacao(lead):
    r = lead.respostas or {}
    faltam = []
    if not (r.get("entrada") or r.get("troca")):
        faltam.append(FALTA_SIMULACAO["entrada"])
    for k in ("financiou_antes", "restricao", "vem_a_loja"):
        if not r.get(k):
            faltam.append(FALTA_SIMULACAO[k])
    return faltam


def _solicitar_simulacao(lead, agora):
    faltam = _faltam_para_simulacao(lead)
    if faltam:
        return {"erro": "Ainda faltam dados antes de pedir a simulação ao consultor: " + "; ".join(faltam) +
                ". Pergunte uma coisa por vez, guarde com salvar_qualificacao e só então peça a simulação."}
    r = lead.respostas or {}
    sn = lambda v: "sim" if v == "sim" else "não"      # noqa: E731
    partes = [f"Carro: {(lead.carro_texto or 'não definido').split(' · ')[0]}",
              f"Entrada: {utils.rotulo(utils.ENTRADA, r.get('entrada')) or 'não informou'}",
              f"Troca: {sn(r.get('troca'))}" + (f" ({r['troca_carro']})" if r.get("troca_carro") else ""),
              f"Já financiou: {sn(r.get('financiou_antes'))}", f"Restrição no nome: {sn(r.get('restricao'))}",
              f"Vem à loja se a condição for boa: {sn(r.get('vem_a_loja'))}"]
    passar_para_atendente(lead, "simulação de financiamento", "; ".join(partes), agora)
    return {"ok": True, "aviso": "Diga ao cliente que o consultor vai fazer a simulação e retorna por aqui com as condições. Não informe parcela."}


def _agendar(lead, inicio_txt, carro_id, agora):
    ini = timezone.make_aware(datetime.strptime(inicio_txt, "%Y-%m-%dT%H:%M"))
    ativ = Atividade.objects.filter(ativa=True, nome__icontains="visita").first()
    ag = Agendamento.objects.create(lead=lead, atividade=ativ, inicio=ini, fim=ini + timedelta(minutes=ativ.duracao_min if ativ else 30),
                                    observacao="Marcado pela IA")
    if carro_id:
        v = Veiculo.objects.filter(pk=int(carro_id)).first()
        if v:
            lead.veiculo, lead.carro_texto = v, f"{v.marca_fmt} {v.modelo_fmt} {v.ano} · {utils.preco_brl(v.valor_venda)}"
            lead.save(update_fields=["veiculo", "carro_texto", "atualizado_em"])
    try:
        if lead.etapa != Lead.Etapa.VISITA:
            services.mudar_etapa(lead, Lead.Etapa.VISITA, None, visita_em=ini)
        else:
            lead.visita_em = ini
            lead.save(update_fields=["visita_em", "atualizado_em"])
    except services.RegraErro:
        pass
    from . import agendamentos
    agendamentos.programar(ag, agora)
    services.adicionar_nota(lead, f"IA agendou a visita para {timezone.localtime(ini):%d/%m %H:%M}")
    try:
        telegram.avisar_visita(lead, ini)
    except Exception:  # noqa: BLE001 - o aviso nunca desfaz o agendamento
        log.exception("ia: falha no aviso da visita")
    return {"ok": True, "quando": f"{DIAS[ini.weekday()]} {timezone.localtime(ini):%d/%m} às {timezone.localtime(ini):%H:%M}",
            "endereco": settings.LOJA.get("endereco", "")}


def _qualificar(lead, args):
    validos = {"pagamento": dict(utils.PAGAMENTO), "entrada": dict(utils.ENTRADA), "troca": dict(utils.TROCA), "prazo": dict(utils.PRAZO)}
    novos = {k: v for k, v in args.items() if k in validos and v in validos[k]}
    for k in ("financiou_antes", "restricao", "vem_a_loja"):
        if args.get(k) in ("sim", "nao"):
            novos[k] = args[k]
    if args.get("troca_carro") and novos.get("troca", lead.respostas.get("troca")) == "sim":
        novos["troca_carro"] = str(args["troca_carro"])[:100]
    if not novos:
        return {"erro": "Nada para guardar."}
    lead.respostas = {**(lead.respostas or {}), **novos}
    lead.classe = utils.classificar(lead.respostas)
    lead.save(update_fields=["respostas", "classe", "atualizado_em"])
    from . import classificacao
    classificacao.etiquetar_perfil(lead)
    return {"ok": True, "guardado": novos}


# o cliente nunca fica sem resposta no repasse: estas saem quando o modelo não escreve a dele
AVISO_REPASSE = "Vou chamar um consultor da loja para continuar com você por aqui, ok?"
AVISO_AGUARDANDO = "Recebi sua mensagem! O consultor já foi avisado e responde por aqui."


def humano_assumiu(lead):
    """Alguém da loja (CRM ou celular) respondeu depois que a IA passou a conversa."""
    return bool(lead.ia_passou_em) and lead.mensagens_wa.filter(direcao="out", automatica=False, criado_em__gt=lead.ia_passou_em).exists()


def passar_para_atendente(lead, motivo, resumo, agora=None):
    agora = agora or timezone.now()
    if lead.ia_passou_em:       # já está esperando o consultor: só anota o assunto novo, sem zerar a espera
        avisar = "simulação" in motivo and not lead.historico.filter(criado_em__gte=lead.ia_passou_em, texto__contains="simulação de financiamento").exists()
        services.adicionar_nota(lead, f"Enquanto aguarda o consultor. Motivo: {motivo}. Resumo: {resumo}"[:490])
        if avisar:
            _avisar_equipe(lead, motivo, resumo)
        return
    Lead.objects.filter(pk=lead.pk).update(ia_passou_em=agora)
    lead.ia_passou_em = agora
    services.adicionar_nota(lead, f"IA passou para um atendente. Motivo: {motivo}. Resumo: {resumo}"[:490])
    _avisar_equipe(lead, motivo, resumo)


def _avisar_equipe(lead, motivo, resumo):
    try:
        telegram.avisar_ia_passou(lead, motivo, resumo)
    except Exception:  # noqa: BLE001 - o aviso nunca impede de passar a conversa
        log.exception("ia: falha no aviso do Telegram")


# ---------------------------------------------------------------- conversa
def prompt_ativo():
    p = PromptIA.objects.filter(ativo=True).order_by("-versao").first()
    return p or PromptIA.objects.create(versao=1, texto=PROMPT_PADRAO, ativo=True)


def _historico(lead, limite=30):
    msgs = list(lead.mensagens_wa.exclude(apagada=True).order_by("-criado_em", "-id")[:limite])[::-1]
    out = []
    for m in msgs:
        if m.tipo == "audio" and m.direcao == "in":
            texto = (f"(áudio do cliente, transcrito) {mascarar(m.transcricao)}" if m.transcricao
                     else "(o cliente mandou um áudio que não foi possível transcrever)")
        elif m.tipo == "audio" and m.transcricao:          # áudio que a equipe mandou: a IA entende o que foi dito
            texto = f"(áudio da loja, transcrito) {mascarar(m.transcricao)}"
        else:
            texto = mascarar(m.texto or "").strip()
        if not texto:
            continue
        papel = "user" if m.direcao == "in" else "model"
        if out and out[-1]["role"] == papel:
            out[-1]["text"] += "\n" + texto
        else:
            out.append({"role": papel, "text": texto})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def _sistema(lead, cfg, agora):
    local = timezone.localtime(agora)
    nome = ((lead.nome or "").split() or [""])[0].title() or "cliente"
    q = {k: v for k, v in (lead.respostas or {}).items() if k in ("pagamento", "entrada", "troca", "troca_carro", "prazo", "financiou_antes", "restricao", "vem_a_loja")}
    return (prompt_ativo().texto + f"\n\nContexto desta conversa:\n- Agora: {DIAS[local.weekday()]}, {local:%d/%m/%Y} às {local:%H:%M} (horário de Recife).\n"
            f"- Cliente: {nome}. Carro de interesse: {(lead.carro_texto or 'ainda não definido').split(' · ')[0]}.\n"
            f"- Já respondeu: {q or 'nada ainda'}.\n"
            f"- Carros que você já consultou nesta conversa (use estes ids): {'; '.join(f'id {i} = {n} {pr}' for i, n, pr in ia_guardas.carros_ja_vistos(lead)) or 'nenhum ainda'}.\n"
            "- JEITO DE CONVERSAR (vale mais que o estilo acima): fale como um atendente de loja gente boa, caloroso e claro. Reaja ao que o cliente disse antes de perguntar "
            "(\"Boa escolha!\", \"Entendi\"), varie as frases, use o primeiro nome de vez em quando, no máximo um emoji. Não repita \"Prontinho\" nem \"Quer que eu envie as fotos\" "
            "a cada resposta: se ele pediu foto, envie sem pedir permissão. Não convide para a visita em toda mensagem; convide quando houver interesse. Uma pergunta por vez, até 3 linhas."
            "\n"
            "- ANTES DE OFERECER: se o cliente ainda não disse o que procura, pergunte para que vai usar o carro ou o que não pode faltar. "
            "Se houver mais de um carro do modelo pedido e ele não disse qual, mostre os dois (nome e preço) e pergunte qual quer ver, antes de mandar foto.\n"
            "- NOMES DOS CARROS: escreva exatamente como no campo nome das ferramentas. Ao listar mais de um, um por linha: \"• nome: preço\"."
            "\n"
            "- FICHA TÉCNICA: nunca afirme motor, cilindros, potência, consumo, porta-malas, câmbio, combustível, equipamentos ou histórico que não esteja nos dados da ferramenta, "
            "mesmo que você ache que sabe ou que o cliente afirme. Diga que vai confirmar com o consultor.\n"
            "- Não mande link de site nem de página, exceto o do catálogo completo (ferramenta enviar_catalogo): passe as informações do carro aqui na conversa e convide para a visita.\n"
            "- Responda sempre à ÚLTIMA mensagem do cliente. Assuntos de mensagens antigas que já foram encaminhados não voltam a ser motivo para chamar o atendente.\n"
            "- Avaliação do carro ou moto da troca: você nunca informa valor. Diga que a avaliação é feita pessoalmente na loja, com o veículo, "
            "e siga para marcar a visita. Só chame o atendente se o cliente insistir em saber o valor antes de ir, ou pedir uma pessoa.\n"
            "- Se o cliente pedir fotos do carro, use enviar_fotos; se o carro não tiver fotos ou o cliente quiser ver mais opções, ofereça o catálogo completo com enviar_catalogo. Nunca diga que não pode enviar sem tentar.\n"
            "- Áudios do cliente chegam transcritos, entre parênteses; responda ao que ele disse normalmente. Se vier \"não foi possível transcrever\" ou [inaudível], "
            "peça com simpatia que ele escreva a mensagem. Áudios que a equipe da loja mandou também aparecem transcritos, entre parênteses: "
            "considere o que foi dito neles, mas responda sempre por texto e sem esse marcador.\n"
            "- SIMULAÇÃO DE FINANCIAMENTO: se o cliente pedir simulação, parcela ou \"quanto fica\", NÃO chame o atendente de imediato e NUNCA informe parcela, taxa ou aprovação "
            "(você é o pré-atendimento: quem passa parcela é o consultor). Primeiro filtre, uma pergunta por mensagem, só o que ainda não foi respondido: "
            "(1) entrada e se tem carro ou moto na troca; (2) se já financiou antes; (3) se tem alguma restrição no nome, perguntando com cuidado e sem julgar. "
            "Guarde cada resposta com salvar_qualificacao (entrada, troca, financiou_antes, restricao). Com esses dados, pergunte: \"Se o consultor conseguir uma boa condição de "
            "financiamento, você consegue vir até a loja?\" e guarde em vem_a_loja. Depois diga que o consultor é quem passa a parcela e use solicitar_simulacao; "
            "avise que ele retorna por aqui com a simulação.\n"
            "- Sempre escreva uma resposta ao cliente, mesmo depois de chamar o atendente (diga que um consultor continua a conversa).\n"
            + ("- VOCÊ JÁ PASSOU esta conversa a um consultor, que ainda não respondeu. Continue respondendo para o cliente não ficar esperando no vácuo: "
               "tire dúvidas que os dados das ferramentas respondem e ajude a marcar a visita. Não chame o atendente de novo nem repita o aviso a cada mensagem; "
               "se ele cobrar, diga que o consultor já foi avisado e responde por aqui, sem prometer prazo. O assunto encaminhado (parcela, desconto, avaliação) é só com o consultor.\n"
               if lead.ia_passou_em else "")
            + (f"- Esta conversa foi devolvida a você às {timezone.localtime(lead.ia_retomada_em):%H:%M}: o que o cliente pediu antes disso já foi "
               "encaminhado a uma pessoa da loja. Continue de onde a conversa parou e conduza para o agendamento da visita.\n" if lead.ia_retomada_em else "")
            +
            f"- A loja atende de segunda a sexta das {cfg.visita_de}h às {cfg.visita_ate}h e aos sábados até {cfg.visita_ate_sabado}h"
            f"{', e aos domingos' if cfg.visita_domingo else '; fecha aos domingos'}. Endereço: {settings.LOJA.get('endereco', '')}.")


def gerar(lead, provedor=None, agora=None):
    """Conversa com o modelo e as ferramentas. Devolve (texto, passos)."""
    agora, provedor, cfg = agora or timezone.now(), provedor or Gemini(), ConfigIA.obter()
    msgs, passos = _historico(lead), []
    if not msgs:
        raise ErroIA("Sem mensagem do cliente para responder.")
    sistema = _sistema(lead, cfg, agora)
    corrigido = False
    for _ in range(MAX_VOLTAS_FERRAMENTA):
        r = provedor.turno(sistema, msgs, FERRAMENTAS)
        if not r["calls"]:
            if not r["text"]:
                if any(x["ferramenta"] in ("chamar_atendente", "solicitar_simulacao") and x["resultado"].get("ok") for x in passos):
                    return AVISO_REPASSE, passos
                raise ErroIA("O modelo não escreveu resposta.")
            inventado = ia_guardas.especificacoes_inventadas(r["text"], [passos, ia_guardas.dados_ja_vistos(lead)])
            if inventado:
                if corrigido:
                    return ia_guardas.RESPOSTA_SEGURA, passos
                corrigido = True
                msgs.append({"role": "model", "text": r["text"]})
                msgs.append({"role": "user", "text": ia_guardas.CORRECAO.format(termos=", ".join(inventado))})
                continue
            return MARCADOR_AUDIO.sub("", r["text"]).strip() or r["text"], passos
        msgs.append({"role": "model", "text": r["text"], "calls": r["calls"], "raw": r.get("raw")})
        for c in r["calls"]:
            res = executar(c["name"], c["args"], lead, agora)
            passos.append({"ferramenta": c["name"], "args": c["args"], "resultado": res})
            msgs.append({"role": "tool", "name": c["name"], "result": res})
    raise ErroIA("O modelo não terminou a conversa a tempo.")


# ---------------------------------------------------------------- fila (worker)
def disponivel():
    return bool(settings.GEMINI_API_KEY)


def modo_do_lead(lead, cfg=None):
    """Modo valendo para esta conversa: o escolhido nela ou o da loja."""
    return lead.ia_modo or (cfg or ConfigIA.obter()).modo


def _elegivel(lead, agora):
    if lead.nao_contatar or not lead.telefone or lead.ia_pausada or modo_do_lead(lead) == ConfigIA.Modo.DESLIGADO:
        return False
    if lead.ia_passou_em:       # passada ao consultor: a IA segue respondendo até alguém assumir (com um teto, para não conversar sem fim)
        if humano_assumiu(lead) or lead.mensagens_wa.filter(origem="ia", criado_em__gt=lead.ia_passou_em).count() >= ConfigIA.obter().max_trocas:
            return False
    if lead.etapa in (Lead.Etapa.VENDIDO, Lead.Etapa.PERDIDO):
        return False
    if lead.ia_modo:            # ligada de propósito nesta conversa (teste ou atendimento guiado): não espera a loja ficar quieta
        return True
    return not lead.mensagens_wa.filter(direcao="out", automatica=False, criado_em__gt=agora - FOLGA_APOS_HUMANO).exists()


def proximo_candidato(agora, so_marcados=False):
    recentes = (WhatsAppMensagem.objects.filter(direcao="in", apagada=False, criado_em__gte=agora - JANELA_MENSAGEM,
                                               criado_em__lte=agora - timedelta(seconds=ESPERA_SEGUNDOS))
                .exclude(texto="").select_related("lead").order_by("criado_em"))
    if so_marcados:             # IA da loja desligada: só as conversas em que ela foi ligada à mão
        recentes = recentes.exclude(lead__ia_modo="")
    vistos = set()
    for m in reversed(list(recentes)):               # a mais nova de cada lead
        if m.lead_id in vistos:
            continue
        vistos.add(m.lead_id)
        if m.lead.mensagens_wa.filter(criado_em__gt=m.criado_em, direcao="in").exists():
            continue
        if m.lead.mensagens_wa.filter(direcao="out", criado_em__gt=m.criado_em).exists():
            continue
        if transcricao.aguardando(m):
            continue                                # espera o áudio virar texto
        if SugestaoIA.objects.filter(gatilho=m).exists() or not _elegivel(m.lead, agora):
            continue
        return m
    return None


def rodar(agora=None, provedor=None):
    """Um passo do worker: envia a resposta automática que venceu ou gera a próxima. Devolve o que fez (ou None)."""
    cfg = ConfigIA.obter()
    if not (provedor or disponivel()):
        return None
    desligada = cfg.modo == ConfigIA.Modo.DESLIGADO
    if desligada and not Lead.objects.exclude(ia_modo="").exists():
        return None
    agora = agora or timezone.now()
    enviada = _enviar_vencidas(agora)
    if enviada:
        return "enviada"
    m = proximo_candidato(agora, so_marcados=desligada)
    if not m:
        return None
    try:
        s = SugestaoIA.objects.create(lead=m.lead, gatilho=m, status=SugestaoIA.Status.GERANDO, prompt_versao=prompt_ativo().versao)
    except IntegrityError:
        return None
    modo = modo_do_lead(m.lead, cfg)
    automatico = modo == ConfigIA.Modo.AUTOMATICO and (bool(m.lead.ia_modo) or cfg.na_janela_automatica(agora))
    try:
        if automatico and not m.lead.ia_passou_em and _muitas_voltas(m.lead, cfg, agora):
            passar_para_atendente(m.lead, "muitas trocas sem agendar", "A IA conversou várias vezes e o cliente não agendou.", agora)
            texto, passos = AVISO_REPASSE, []
        else:
            texto, passos = gerar(m.lead, provedor, agora)
    except Exception as e:  # noqa: BLE001 - uma falha não pode derrubar o worker nem repetir cobrança
        log.warning("ia: lead %s: %s", m.lead_id, e)
        if not automatico:
            SugestaoIA.objects.filter(pk=s.pk).update(status=SugestaoIA.Status.FALHOU, erro=str(e)[:300], resolvido_em=agora)
            return "falhou"
        # respondendo sozinha e o modelo falhou: passa para uma pessoa e avisa o cliente, em vez de ficar muda
        texto, passos = (AVISO_AGUARDANDO if m.lead.ia_passou_em else AVISO_REPASSE), []
        passar_para_atendente(m.lead, "a IA não conseguiu responder", "Falha ao gerar a resposta; veja a última mensagem do cliente.", agora)
        SugestaoIA.objects.filter(pk=s.pk).update(erro=str(e)[:300])
    SugestaoIA.objects.filter(lead=m.lead, status=SugestaoIA.Status.PENDENTE).exclude(pk=s.pk).update(
        status=SugestaoIA.Status.EXPIRADA, resolvido_em=agora)
    SugestaoIA.objects.filter(pk=s.pk).update(
        texto=texto, passos=passos, status=SugestaoIA.Status.AGUARDANDO if automatico else SugestaoIA.Status.PENDENTE,
        enviar_em=agora + timedelta(seconds=min(25, max(4, len(texto) // 12) + random.randint(0, 4))) if automatico else None)
    return "automatica" if automatico else "sugestao"


def _muitas_voltas(lead, cfg, agora):
    return lead.mensagens_wa.filter(origem="ia", criado_em__gte=agora - timedelta(hours=12)).count() >= cfg.max_trocas


def _enviar_vencidas(agora):
    from . import whatsapp
    for s in SugestaoIA.objects.filter(status=SugestaoIA.Status.AGUARDANDO, enviar_em__lte=agora).select_related("lead", "gatilho")[:1]:
        lead = s.lead
        if lead.mensagens_wa.filter(direcao="out", criado_em__gt=s.gatilho.criado_em).exists() or not _elegivel(lead, agora):
            SugestaoIA.objects.filter(pk=s.pk).update(status=SugestaoIA.Status.DESCARTADA, resolvido_em=agora,
                                                      erro="Alguém respondeu antes ou a IA foi pausada.")
            return "descartada"
        try:
            enviar_resposta(s, lead, s.texto)
        except whatsapp.WhatsAppErro as e:
            SugestaoIA.objects.filter(pk=s.pk).update(status=SugestaoIA.Status.FALHOU, erro=str(e)[:300], resolvido_em=agora)
            return "falhou"
        SugestaoIA.objects.filter(pk=s.pk).update(status=SugestaoIA.Status.AUTOMATICA, final=s.texto, resolvido_em=agora)
        return "enviada"
    return None


def enviar_resposta(sugestao, lead, texto, usuario=None, origem="ia", resposta_a=None):
    """Envia a resposta. Se a IA pediu foto, sai UMA foto com a ficha do carro e o texto embaixo; se a foto falhar, vai só o texto."""
    from . import whatsapp
    carro = sugestao.carro_das_fotos() if sugestao else None
    if carro:
        fotos = mensagens_carro.fotos_do_carro(carro, 1)
        if fotos:
            legenda = ia_guardas.ficha_curta(carro) + "\n\n" + texto
            try:
                return whatsapp.enviar_imagem(lead, mensagens_carro.url_foto(fotos[0]), legenda, usuario, origem)
            except whatsapp.WhatsAppErro as e:
                log.warning("ia: foto do lead %s: %s", lead.pk, e)
    return whatsapp.enviar_texto(lead, texto, usuario, origem=origem, resposta_a=resposta_a)


# ---------------------------------------------------------------- aprendizado: o que o atendente fez com a sugestão
def registrar_envio(sugestao_id, texto_final, agora=None):
    """Chamado quando o atendente envia a mensagem que partiu de uma sugestão (igual ou editada)."""
    s = SugestaoIA.objects.filter(pk=sugestao_id, status=SugestaoIA.Status.PENDENTE).first()
    if not s:
        return None
    igual = " ".join(texto_final.split()) == " ".join(s.texto.split())
    s.status = SugestaoIA.Status.USADA if igual else SugestaoIA.Status.EDITADA
    s.final, s.resolvido_em = texto_final, agora or timezone.now()
    s.save(update_fields=["status", "final", "resolvido_em"])
    return s


def descartar(sugestao_id, agora=None):
    return SugestaoIA.objects.filter(pk=sugestao_id, status=SugestaoIA.Status.PENDENTE).update(
        status=SugestaoIA.Status.DESCARTADA, resolvido_em=agora or timezone.now())


# ---------------------------------------------------------------- aprendizado: análise e melhorias
MARCA_REGRAS = "Regras aprendidas com o atendimento:"
# A análise lê o máximo de conversa que cabe: das mais recentes para as mais antigas, até o limite de caracteres de cada parte
# (~240 mil no total, uns 65 mil tokens: cabe com folga numa chamada do Gemini gratuito, que acontece uma vez por semana).
JANELA_ANALISE = timedelta(days=180)
ORCAMENTO = {"comparacoes": 60_000, "respostas_da_equipe": 120_000, "conversas_com_resultado": 50_000, "ia_enviada_sem_mudar": 10_000}
MAX_MENSAGENS_ANALISE = 40_000                # trava de memória: nunca carrega mais mensagens que isso
EQUIPE = ("", "celular")                      # origem da mensagem escrita por uma pessoa da loja (CRM ou celular)
ROTULO_MIDIA = {"image": "(foto)", "video": "(vídeo)", "sticker": "(figurinha)", "document": "(documento)"}
RESULTADOS = {"qualificado": "qualificado", "visita": "visita agendada", "compareceu": "foi à loja", "negociacao": "em negociação",
              "vendido": "comprou", "perdido": "perdido"}
SISTEMA_ANALISE = (
    "Você melhora o prompt de uma IA que atende clientes de uma loja de carros no WhatsApp para agendar visitas. "
    "O objetivo é a IA soar como uma pessoa da equipe e conduzir a conversa como os melhores atendentes. "
    "Você recebe o prompt atual, as regras já recusadas e o material, todo mascarado:\n"
    "- comparacoes: o que a IA sugeriu e o que o atendente fez (editou, descartou ou respondeu do jeito dele);\n"
    "- respostas_da_equipe: o que o cliente disse e o que a equipe respondeu de verdade, por texto ou áudio transcrito;\n"
    "- conversas_com_resultado: conversas inteiras com o resultado (qualificado, visita, compra ou perdido e o motivo);\n"
    "- ia_enviada_sem_mudar: respostas da IA que a equipe enviou sem mexer (o que já funciona: não proponha regra que quebre isso).\n"
    "Aprenda o jeito de escrever (como abre e fecha a conversa, tamanho das frases, expressões, uso de emoji), como a equipe conduz "
    "para a visita, como resolve o que a IA errou e o que separa as conversas que avançam das que se perdem. "
    "Proponha de 1 a 6 regras curtas e específicas, cada uma sustentada por mais de um exemplo. "
    "Não repita nem reescreva com outras palavras o que o prompt já diz (inclusive o bloco de regras aprendidas) nem o que já foi recusado. "
    "Não copie frases com nomes, preços ou dados de clientes; não prometa preço, desconto, crédito, parcela ou urgência falsa; "
    "não peça documentos ao cliente (CPF, RG, comprovantes): isso é com uma pessoa da loja. "
    'Responda um JSON: lista de objetos com "titulo" (até 80 caracteres), "regra" (uma ou duas frases, imperativas) e '
    '"motivo" (o que os exemplos mostram e quantos são).')


def _json_modelo(sistema, pedido, timeout_ms=150_000):
    """Pede ao modelo uma resposta em JSON (lista de objetos). Usa o mesmo rodízio de modelos do atendimento."""
    import json
    from google import genai
    from google.genai import types
    if not settings.GEMINI_API_KEY:
        raise ErroIA("Falta GEMINI_API_KEY no .env.")
    cliente = genai.Client(api_key=settings.GEMINI_API_KEY, http_options=types.HttpOptions(timeout=timeout_ms))
    cfg = types.GenerateContentConfig(system_instruction=sistema, temperature=0.3, response_mime_type="application/json")
    ultimo = None
    for modelo in sorted(settings.IA_MODELOS, key=lambda m: m != Gemini.ultimo_bom):
        try:
            r = cliente.models.generate_content(model=modelo, contents=pedido, config=cfg)
            return json.loads(r.text)
        except Exception as e:  # noqa: BLE001
            ultimo = e
    raise ErroIA(f"A análise não respondeu ({type(ultimo).__name__}).")


def _texto_analise(m):
    """Como a análise enxerga uma mensagem (mascarada): áudio vira a transcrição (sem ela, fica de fora); foto, vídeo e figurinha
    viram um rótulo, com a legenda quando houver."""
    if m.tipo == "audio":
        return f"(áudio) {mascarar(m.transcricao).strip()}" if (m.transcricao or "").strip() else ""
    texto = (m.texto or "").strip()
    if m.tipo in ROTULO_MIDIA:
        legenda = "" if texto.startswith("[") else mascarar(texto)
        return f"{ROTULO_MIDIA[m.tipo]} {legenda}".strip()
    return mascarar(texto).strip()


def _quem(m, da_ia=frozenset()):
    """cliente | equipe | ia | automatica. O que saiu de uma sugestão da IA conta como IA (entra nas comparações, não aqui)."""
    if m.direcao == "in":
        return "cliente"
    if m.origem == "ia" or (m.texto or "").strip() in da_ia:
        return "ia"
    if m.automatica or m.origem not in EQUIPE or m.status == "failed":
        return "automatica"
    return "equipe"


def _textos_da_ia(desde):
    """Textos que a IA escreveu (e o que o atendente enviou a partir deles): servem para separar a IA da equipe."""
    sugs = SugestaoIA.objects.filter(criado_em__gte=desde - timedelta(days=1))
    return frozenset(t.strip() for par in sugs.values_list("texto", "final") for t in par if t and t.strip())


def _mensagens_por_lead(desde):
    """{lead_id: [mensagens em ordem]} do período, sem as apagadas e com a trava de quantidade."""
    qs = (WhatsAppMensagem.objects.filter(lead__isnull=False, apagada=False, criado_em__gte=desde)
          .only("lead_id", "direcao", "tipo", "texto", "transcricao", "origem", "automatica", "status", "criado_em")
          .order_by("-criado_em", "-id")[:MAX_MENSAGENS_ANALISE])
    por_lead = {}
    for m in reversed(list(qs)):
        por_lead.setdefault(m.lead_id, []).append(m)
    return por_lead


def _turnos(msgs, da_ia):
    """Junta mensagens seguidas do mesmo lado (no WhatsApp as pessoas escrevem em pedaços): [{quem, texto, inicio, fim}]."""
    turnos = []
    for m in msgs:
        texto = _texto_analise(m)
        if not texto:
            continue
        quem, ult = _quem(m, da_ia), (turnos[-1] if turnos else None)
        if ult and ult["quem"] == quem and m.criado_em - ult["fim"] <= timedelta(hours=2):
            ult["texto"] += "\n" + texto
            ult["fim"] = m.criado_em
        else:
            turnos.append({"quem": quem, "texto": texto, "inicio": m.criado_em, "fim": m.criado_em})
    return turnos


def _no_orcamento(itens, limite, chave=None):
    """Os primeiros itens (os mais recentes) até somar `limite` caracteres; com `chave`, sem repetir o mesmo texto."""
    saida, total, vistos = [], 0, set()
    for it in itens:
        if chave:
            k = " ".join(it[chave].lower().split())
            if k in vistos:
                continue
            vistos.add(k)
        tamanho = sum(len(str(v)) for v in it.values())
        if total + tamanho > limite:
            break
        saida.append(it)
        total += tamanho
    return saida


def _pares_da_equipe(por_lead, da_ia):
    pares = []
    for msgs in por_lead.values():
        turnos = _turnos(msgs, da_ia)
        for i, t in enumerate(turnos):
            if t["quem"] != "equipe" or len(t["texto"]) < 12:
                continue
            antes = next((x for x in reversed(turnos[:i]) if x["quem"] in ("cliente", "equipe")), None)   # pula IA e automáticas
            if not antes or antes["quem"] != "cliente" or t["inicio"] - antes["fim"] > timedelta(hours=12):
                continue
            pares.append((t["inicio"], {"cliente_disse": antes["texto"][-400:], "equipe_respondeu": t["texto"][:700]}))
    pares.sort(key=lambda p: p[0], reverse=True)
    return _no_orcamento([p for _, p in pares], ORCAMENTO["respostas_da_equipe"], chave="equipe_respondeu")


def respostas_da_equipe(desde):
    """Como a equipe responde de verdade: (o que o cliente disse, o que a pessoa respondeu), no CRM ou no celular, por texto ou
    áudio transcrito. Mensagens seguidas do mesmo lado viram uma só. Fica de fora o que partiu de sugestão da IA, follow-up,
    campanha e mensagem automática. Tudo mascarado; as mais recentes primeiro."""
    return _pares_da_equipe(_mensagens_por_lead(desde), _textos_da_ia(desde))


def _resposta_apos(msgs, gatilho, da_ia):
    """O que a equipe escreveu depois desta mensagem do cliente e antes da próxima dele (até 3 h)."""
    partes = []
    for m in msgs:
        if m.criado_em < gatilho.criado_em or m.pk == gatilho.pk:
            continue
        if m.direcao == "in" or m.criado_em - gatilho.criado_em > timedelta(hours=3):
            break
        texto = _texto_analise(m) if _quem(m, da_ia) == "equipe" else ""
        if texto:
            partes.append(texto)
    return "\n".join(partes)


def _comparacoes(por_lead, desde, da_ia):
    """O que a IA sugeriu x o que o atendente fez: editou, descartou ou ignorou e respondeu do jeito dele (texto ou áudio)."""
    S = SugestaoIA.Status
    itens = []
    sugs = (SugestaoIA.objects.filter(criado_em__gte=desde, status__in=[S.EDITADA, S.DESCARTADA, S.PENDENTE, S.EXPIRADA])
            .exclude(texto="").select_related("gatilho").order_by("-criado_em", "-pk"))
    for s in sugs:
        cliente = _texto_analise(s.gatilho)
        if not cliente:
            continue
        if s.status == S.EDITADA:
            fez = "editou e enviou: " + mascarar(s.final)
        else:
            resposta = _resposta_apos(por_lead.get(s.lead_id, []), s.gatilho, da_ia)
            if resposta:
                fez = ("descartou e respondeu: " if s.status == S.DESCARTADA else "não usou a sugestão e respondeu: ") + resposta
            elif s.status == S.DESCARTADA:
                fez = "descartou"
            else:
                continue                                    # ignorada e ninguém respondeu: não ensina nada
        itens.append({"cliente_disse": cliente[-400:], "ia_escreveu": mascarar(s.texto)[:500], "atendente_fez": fez[:700]})
    return _no_orcamento(itens, ORCAMENTO["comparacoes"])


def _ia_sem_mudar(desde):
    """Respostas da IA que a equipe enviou como estavam: o que já funciona."""
    itens = []
    for s in (SugestaoIA.objects.filter(criado_em__gte=desde, status=SugestaoIA.Status.USADA).exclude(texto="")
              .select_related("gatilho").order_by("-criado_em", "-pk")):
        cliente = _texto_analise(s.gatilho)
        if cliente:
            itens.append({"cliente_disse": cliente[-300:], "ia_escreveu": mascarar(s.texto)[:400]})
    return _no_orcamento(itens, ORCAMENTO["ia_enviada_sem_mudar"])


def _conversas_com_resultado(por_lead, da_ia):
    """Conversas inteiras (até as últimas 40 mensagens) de quem avançou no funil ou se perdeu, com o resultado e o motivo."""
    leads = (Lead.objects.filter(pk__in=list(por_lead), etapa__in=list(RESULTADOS)).order_by("-etapa_desde")
             .only("pk", "etapa", "motivo_perda", "etapa_desde"))
    itens = []
    for lead in leads:
        linhas = [f"{_quem(m, da_ia)}: {t[:500]}" for m in por_lead[lead.pk][-40:] if (t := _texto_analise(m))]
        if len(linhas) < 3:
            continue
        resultado = RESULTADOS[lead.etapa]
        if lead.etapa == "perdido" and lead.motivo_perda:
            resultado += f" ({lead.get_motivo_perda_display()})"
        itens.append({"resultado": resultado, "conversa": "\n".join(linhas)})
    return _no_orcamento(itens, ORCAMENTO["conversas_com_resultado"])


def material_da_analise(agora=None):
    """Tudo o que a análise lê, mascarado: das conversas mais recentes para as mais antigas, até o limite de cada parte."""
    agora = agora or timezone.now()
    desde = agora - JANELA_ANALISE
    por_lead, da_ia = _mensagens_por_lead(desde), _textos_da_ia(desde)
    S = SugestaoIA.Status
    audios = WhatsAppMensagem.objects.filter(direcao="out", tipo="audio", automatica=False, origem__in=EQUIPE, apagada=False, criado_em__gte=desde)
    return {
        "comparacoes": _comparacoes(por_lead, desde, da_ia),
        "respostas_da_equipe": _pares_da_equipe(por_lead, da_ia),
        "conversas_com_resultado": _conversas_com_resultado(por_lead, da_ia),
        "ia_enviada_sem_mudar": _ia_sem_mudar(desde),
        "agendamentos_pela_ia": Agendamento.objects.filter(criado_em__gte=desde, observacao="Marcado pela IA").count(),
        "passou_para_pessoa": Lead.objects.filter(ia_passou_em__gte=desde).count(),
        "enviadas_como_estavam": SugestaoIA.objects.filter(criado_em__gte=desde, status__in=[S.USADA, S.AUTOMATICA]).count(),
        "audios_da_equipe": {"transcritos": audios.exclude(transcricao="").count(), "total": audios.count()},   # só para a tela
    }


def _regras_aprendidas(texto):
    """As linhas do bloco de regras aprendidas de um prompt."""
    if MARCA_REGRAS not in texto:
        return []
    return [linha.strip()[2:] for linha in texto.split(MARCA_REGRAS, 1)[1].splitlines() if linha.strip().startswith("- ")]


def _parecidas(a, b):
    from difflib import SequenceMatcher
    a, b = " ".join(a.lower().split()), " ".join(b.lower().split())
    return a == b or SequenceMatcher(None, a, b).ratio() >= 0.8


def analisar(agora=None, chamar=None):
    """Cria propostas de melhoria do prompt (pendentes) a partir de todo o material. `chamar` troca o modelo nos testes.
    Não repete regra já proposta, recusada ou que já está no prompt. Devolve quantas criou."""
    import json
    from .models import MelhoriaIA
    mat = material_da_analise(agora)
    if len(mat["comparacoes"]) < 3 and len(mat["respostas_da_equipe"]) < 10:
        return 0                                    # pouco material: não inventa regra
    prompt = prompt_ativo().texto
    recusadas = list(MelhoriaIA.objects.filter(status=MelhoriaIA.Status.RECUSADA).values_list("regra", flat=True)[:50])
    envio = {k: v for k, v in mat.items() if k != "audios_da_equipe"}
    pedido = ("PROMPT ATUAL:\n" + prompt
              + "\n\nREGRAS JÁ RECUSADAS (não proponha de novo, nem parecidas):\n" + ("\n".join(f"- {r}" for r in recusadas) or "nenhuma")
              + "\n\nMATERIAL:\n" + json.dumps(envio, ensure_ascii=False))
    itens = (chamar or _json_modelo)(SISTEMA_ANALISE, pedido)
    conhecidas = list(MelhoriaIA.objects.values_list("regra", flat=True)) + _regras_aprendidas(prompt)
    n = 0
    for it in itens if isinstance(itens, list) else []:
        regra = str(it.get("regra", "") if isinstance(it, dict) else "").strip()[:500]
        if not regra or any(_parecidas(regra, r) for r in conhecidas):
            continue
        MelhoriaIA.objects.create(titulo=str(it.get("titulo") or "Melhoria")[:120], regra=regra, motivo=str(it.get("motivo", ""))[:800])
        conhecidas.append(regra)
        n += 1
    return n


def aprovar_melhoria(melhoria, usuario, regra=None):
    """Aprova (opcionalmente editada): cria nova versão do prompt com a regra no bloco de regras aprendidas."""
    atual = prompt_ativo()
    regra = (regra or melhoria.regra).strip()
    texto = atual.texto.rstrip()
    texto += f"\n- {regra}" if MARCA_REGRAS in texto else f"\n\n{MARCA_REGRAS}\n- {regra}"
    PromptIA.objects.filter(ativo=True).update(ativo=False)
    novo = PromptIA.objects.create(versao=atual.versao + 1, texto=texto, criado_por=usuario, nota=f"Aprendido: {melhoria.titulo}"[:200])
    melhoria.status, melhoria.regra, melhoria.decidido_em, melhoria.decidido_por, melhoria.prompt_versao = "aprovada", regra, timezone.now(), usuario, novo.versao
    melhoria.save()
    return novo


def analise_semanal(agora=None):
    """Chamada pelo worker: no máximo uma análise por semana, só com a IA ligada."""
    from .models import MelhoriaIA
    agora = agora or timezone.now()
    if ConfigIA.obter().modo == ConfigIA.Modo.DESLIGADO or not disponivel():
        return 0
    if MelhoriaIA.objects.filter(criado_em__gte=agora - timedelta(days=7)).exists() or agora.weekday() != 0:
        return 0
    return analisar(agora=agora)
