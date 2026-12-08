"""WhatsApp do CRM pela Evolution API: conexão, envio, recebimento (webhook), mídia e leitura.

Tudo fica desligado até o .env ter EVOLUTION_URL e EVOLUTION_API_KEY. Com o número conectado:
- o cliente que escreve cai no CRM (lead novo ou o já existente) e, se havia follow-up, ele PARA sozinho;
- a equipe conversa pelo CRM (ou pelo próprio celular: o que sair de lá aparece na conversa);
- os envios automáticos saem aos poucos, pela fila de captacao/envios.py."""
import base64
import hashlib
import hmac
import logging
from datetime import datetime, timedelta
from datetime import timezone as tz

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import carro_anuncio, classificacao, evolution, followup, modelos, services, telegram, utils
from .models import Historico, Lead, MensagemProgramada, TelegramVinculo, WhatsAppConexao, WhatsAppMensagem

log = logging.getLogger(__name__)
PEDIDOS_DE_SAIDA = {"sair", "parar", "pare", "cancelar", "stop", "nao quero receber", "não quero receber"}
LIMITE_MIDIA = 32 * 1024 * 1024
ROTULOS = {"image": "[imagem]", "video": "[vídeo]", "audio": "[áudio]", "document": "[documento]", "sticker": "[figurinha]",
           "location": "[localização]", "contact": "[contato]"}
# status só anda para a frente (a Evolution pode entregar os avisos fora de ordem)
ORDEM_STATUS = {"pendente": 0, "sent": 1, "delivered": 2, "read": 3}


class WhatsAppErro(Exception):
    pass


class Indisponivel(WhatsAppErro):
    """Não saiu e vale tentar depois (desconectado, serviço fora do ar)."""


class Incerto(WhatsAppErro):
    """Pode ter saído: não repetir sozinho."""


def _traduzir(e):
    classe = Indisponivel if isinstance(e, evolution.Indisponivel) else Incerto if isinstance(e, evolution.Incerto) else WhatsAppErro
    return classe(str(e))


def configurado():
    return evolution.configurada()


def conectado():
    """Situação que o webhook e o worker gravaram por último (não consulta a Evolution)."""
    return configurado() and WhatsAppConexao.objects.filter(pk=1, estado="open").exists()


# ---------------------------------------------------------------- telefone
def variantes_telefone(tel):
    """O WhatsApp pode entregar celular BR sem o 9 (55 + DDD + 8 dígitos). Devolve as duas formas para casar com o lead."""
    d = utils.so_digitos(tel)
    out = {d}
    if d.startswith("55") and len(d) == 12:
        out.add(d[:4] + "9" + d[4:])
    elif d.startswith("55") and len(d) == 13 and d[4] == "9":
        out.add(d[:4] + d[5:])
    return out


def lead_do_telefone(telefone):
    return Lead.objects.filter(telefone__in=variantes_telefone(telefone)).order_by("-criado_em").first()


def destino(lead):
    """Para onde enviar: o endereço da conversa já existente (certeiro, mesmo sem o 9) ou o telefone do cadastro."""
    jid = (WhatsAppMensagem.objects.filter(lead=lead, direcao="in").exclude(jid="").order_by("-criado_em")
           .values_list("jid", flat=True).first())
    if jid and (jid.endswith("@lid") or utils.so_digitos(jid.split("@")[0]) in variantes_telefone(lead.telefone)):
        return jid
    if not lead.telefone:
        raise WhatsAppErro("Este contato não tem telefone.")
    return lead.telefone


def verificar_numero(telefone):
    """True/False se o número tem WhatsApp; None se não deu para saber agora."""
    if not conectado():
        return None
    try:
        r = evolution.verificar_numeros([telefone])
    except evolution.ErroEvolution:
        return None
    return bool(r[0].get("exists")) if isinstance(r, list) and r else None


# ---------------------------------------------------------------- envio
def chave(m):
    return {"id": m.wamid, "remoteJid": m.jid or f"{m.telefone}@s.whatsapp.net", "fromMe": m.direcao == "out"}


def _citada(m):
    return {"key": chave(m)} if m and m.wamid else None


def _gravar_saida(lead, wamid, **campos):
    """Grava o que o CRM enviou. Se o webhook chegou primeiro e já criou a linha, ela é completada (não duplica)."""
    dados = dict(lead=lead, telefone=lead.telefone, direcao="out", status=WhatsAppMensagem.Status.ENVIADA, origem="", **campos)
    if not wamid:
        return WhatsAppMensagem.objects.create(**dados)
    try:
        with transaction.atomic():
            return WhatsAppMensagem.objects.create(wamid=wamid, **dados)
    except IntegrityError:
        m = WhatsAppMensagem.objects.get(wamid=wamid)
        for k, v in dados.items():
            if k not in ("status", "criado_em") and v not in (None, ""):
                setattr(m, k, v)
        m.origem = dados["origem"]
        m.save()
        return m


def _enviar(lead, chamada, tipo, texto, usuario=None, origem="", resposta_a=None, midia_tipo="", conteudo=None):
    """Faz a chamada à Evolution e registra o resultado. `chamada(numero)` devolve a resposta da API."""
    if not configurado():
        raise Indisponivel("WhatsApp não configurado.")
    numero = destino(lead)
    campos = dict(tipo=tipo, texto=texto, usuario=usuario, resposta_a=resposta_a, midia_tipo=midia_tipo[:100],
                  automatica=bool(origem) and usuario is None)
    try:
        r = chamada(numero)
    except evolution.Incerto as e:
        # fica registrada como "enviando", para a equipe conferir antes de repetir
        m = _gravar_saida(lead, "", **campos)
        m.status, m.erro, m.origem = WhatsAppMensagem.Status.PENDENTE, str(e)[:300], origem
        m.save(update_fields=["status", "erro", "origem"])
        raise _traduzir(e) from e
    except evolution.ErroEvolution as e:
        raise _traduzir(e) from e
    k = (r or {}).get("key") or {}
    wamid = k.get("id", "")
    m = _gravar_saida(lead, wamid, jid=k.get("remoteJid", ""), midia_id=wamid if tipo in ("image", "video", "audio", "document") else "",
                      **campos)
    if origem:
        m.origem = origem
        m.automatica = usuario is None
        m.save(update_fields=["origem", "automatica"])
    if conteudo is not None and wamid:
        _guardar_midia(wamid, conteudo)
    return m


def enviar_texto(lead, texto, usuario=None, resposta_a=None, origem=""):
    atraso = 1500 if origem else 0                       # nos automáticos mostra "digitando..." antes
    return _enviar(lead, lambda n: evolution.enviar_texto(n, texto, _citada(resposta_a), atraso), "text", texto,
                   usuario, origem, resposta_a)


def enviar_imagem(lead, link, legenda="", usuario=None, origem=""):
    """Imagem por link público (ex.: foto do carro)."""
    return _enviar(lead, lambda n: evolution.enviar_midia(n, "image", link, legenda=legenda[:1000]), "image",
                   legenda or ROTULOS["image"], usuario, origem, midia_tipo="image/jpeg")


def _tipo_do_mime(mime):
    base = (mime or "").split("/")[0]
    return base if base in ("image", "video", "audio") else "document"


def enviar_arquivo(lead, conteudo, nome, mime, legenda="", usuario=None, resposta_a=None):
    """Anexo pelo CRM: imagem, vídeo, áudio (vai como mensagem de voz) ou documento."""
    if len(conteudo) > LIMITE_MIDIA:
        raise WhatsAppErro("O arquivo é grande demais para o WhatsApp.")
    tipo = _tipo_do_mime(mime)
    b64 = base64.b64encode(conteudo).decode()
    if tipo == "audio":
        chamada = lambda n: evolution.enviar_audio(n, b64, _citada(resposta_a))                      # noqa: E731
        legenda = ""
    else:
        chamada = lambda n: evolution.enviar_midia(n, tipo, b64, mime, nome[:100], legenda, _citada(resposta_a))   # noqa: E731
    texto = legenda or (nome[:100] if tipo == "document" else ROTULOS[tipo])
    return _enviar(lead, chamada, tipo, texto, usuario, "", resposta_a, midia_tipo=mime, conteudo=conteudo)


def enviar_modelo(lead, modelo, usuario=None, extras=None, origem=""):
    """Envia um modelo salvo no CRM ao lead, preenchendo as variáveis ({{nome}}, {{saudacao}}...) e a mídia do cabeçalho."""
    texto = modelos.texto_final(modelo, modelos.parametros(modelo, lead, extras))
    if modelo.header_tipo and modelo.header_url:
        tipo = "video" if modelo.header_tipo == "VIDEO" else "image"
        return _enviar(lead, lambda n: evolution.enviar_midia(n, tipo, modelo.header_url, legenda=texto), tipo, texto,
                       usuario, origem, midia_tipo="video/mp4" if tipo == "video" else "image/jpeg")
    return enviar_texto(lead, texto, usuario, origem=origem)


def enviar_followup(fu, usuario=None, agora=None):
    """Botão 'Enviar pelo CRM' da fila: manda o passo atual agora. Devolve True se saiu."""
    passo = followup.passo_do(fu)
    if not passo or not conectado() or fu.lead.nao_contatar:
        return False
    texto = followup.montar_mensagem(fu, passo)
    try:
        enviar_texto(fu.lead, texto, usuario, origem="followup")
    except WhatsAppErro as e:
        log.warning("whatsapp: follow-up %s não enviado: %s", fu.pk, e)
        return False
    followup.registrar_tentativa(fu, usuario=usuario, agora=agora, via_api=True, mensagem=texto)
    return True


def reagir(m, emoji):
    if not m.wamid or m.apagada:
        raise WhatsAppErro("Não dá para reagir a esta mensagem.")
    try:
        evolution.reagir(chave(m), emoji)
    except evolution.ErroEvolution as e:
        raise _traduzir(e) from e
    m.reacao_loja = emoji[:16]
    m.save(update_fields=["reacao_loja"])


def apagar(m, usuario=None):
    if m.direcao != "out" or not m.wamid:
        raise WhatsAppErro("Só dá para apagar mensagens enviadas pela loja.")
    try:
        evolution.apagar_para_todos(chave(m))
    except evolution.ErroEvolution as e:
        raise _traduzir(e) from e
    m.apagada = True
    m.save(update_fields=["apagada"])


def enviar_programadas(agora=None, limite=30):
    """Mensagens programadas que venceram. A fila (envios.py) chama com limite=1."""
    agora = agora or timezone.now()
    if not conectado():
        return 0
    n, parar = 0, False
    for p in MensagemProgramada.objects.filter(status="pendente", enviar_em__lte=agora).select_related("lead"):
        if parar or n >= limite:
            break
        if p.lead.nao_contatar:
            p.status, p.erro = "cancelada", "Cliente pediu para não receber mensagens."
        else:
            try:
                enviar_texto(p.lead, p.texto, p.criada_por, origem="programada")
                p.status = "enviada"
                n += 1
            except Indisponivel:
                break                                          # continua pendente
            except WhatsAppErro as e:
                p.status, p.erro = "falhou", str(e)[:300]
                parar = isinstance(e, Incerto)
        p.save(update_fields=["status", "erro"])
    return n


def confirmar_leitura(mensagens):
    """Avisa o WhatsApp que a loja leu (o cliente vê o 'azul'). Melhor esforço: falha não atrapalha."""
    chaves = [chave(m) for m in mensagens if m.wamid and m.jid]
    if not (chaves and conectado()):
        return
    try:
        evolution.marcar_lidas(chaves[-20:])
    except evolution.ErroEvolution:
        pass


# ---------------------------------------------------------------- mídia
def _arquivo_de(wamid):
    return settings.WHATSAPP_MIDIA_DIR / hashlib.sha256(wamid.encode()).hexdigest()


def _guardar_midia(wamid, conteudo):
    try:
        settings.WHATSAPP_MIDIA_DIR.mkdir(parents=True, exist_ok=True)
        _arquivo_de(wamid).write_bytes(conteudo)
    except OSError:
        log.exception("whatsapp: não consegui guardar a mídia")


def baixar_midia(m):
    """(bytes, mime) da mídia de uma mensagem: do disco ou, na primeira vez, da Evolution."""
    mime = m.midia_tipo or "application/octet-stream"
    arq = _arquivo_de(m.wamid)
    if arq.is_file():
        return arq.read_bytes(), mime
    try:
        r = evolution.midia_base64(chave(m))
    except evolution.ErroEvolution as e:
        raise WhatsAppErro("Mídia indisponível (o WhatsApp apaga arquivos antigos).") from e
    try:
        conteudo = base64.b64decode(r.get("base64") or "")
    except ValueError:
        conteudo = b""
    if not conteudo or len(conteudo) > LIMITE_MIDIA:
        raise WhatsAppErro("Mídia indisponível.")
    _guardar_midia(m.wamid, conteudo)
    return conteudo, mime


# ---------------------------------------------------------------- conexão
def atualizar_estado(agora=None):
    """Pergunta à Evolution como está o número e grava. Avisa os gestores se a conexão cair."""
    if not configurado():
        return None
    try:
        estado = evolution.estado()
    except evolution.ErroEvolution as e:
        log.warning("whatsapp: sem situação da Evolution: %s", e)
        estado = "close"
    return _gravar_estado(estado or "", agora=agora)


def _gravar_estado(estado, numero="", nome="", agora=None):
    agora = agora or timezone.now()
    c = WhatsAppConexao.obter()
    caiu = c.estado == "open" and estado == "close"
    c.estado, c.atualizado_em = estado[:12], agora
    if estado == "open":
        c.qr, c.qr_em = "", None
        c.numero = numero or c.numero
        c.nome_perfil = nome[:120] or c.nome_perfil
    c.save(update_fields=["estado", "atualizado_em", "qr", "qr_em", "numero", "nome_perfil"])
    if caiu:
        _avisar_queda(agora)
    return c


def _avisar_queda(agora):
    texto = (f"⚠ <b>WHATSAPP DESCONECTADO</b>\nAs mensagens não estão saindo nem chegando no CRM.\n"
             f"{telegram.esc(settings.SITE_URL)}/whatsapp/")
    for v in TelegramVinculo.objects.filter(chat_id__isnull=False, user__is_active=True, user__is_staff=True):
        telegram.enfileirar(v.chat_id, texto, [], None, "whatsapp", f"wa-caiu:{agora:%Y%m%d%H}:{v.chat_id}")


def conectar():
    """Cria a instância se preciso, acerta o webhook e guarda o QR Code para a tela."""
    if not configurado():
        raise WhatsAppErro("WhatsApp não configurado no servidor (EVOLUTION_URL e EVOLUTION_API_KEY).")
    if not settings.EVOLUTION_WEBHOOK_TOKEN:
        raise WhatsAppErro("Falta EVOLUTION_WEBHOOK_TOKEN no .env.")
    try:
        estado = evolution.estado()
        if estado is None:
            r = evolution.criar_instancia()
            qr = ((r or {}).get("qrcode") or {}).get("base64", "")
        else:
            evolution.configurar_webhook()
            qr = ""
        if estado == "open":
            return _gravar_estado("open")
        if not qr:
            qr = (evolution.conectar() or {}).get("base64", "")
    except evolution.ErroEvolution as e:
        raise _traduzir(e) from e
    c = _gravar_estado("connecting")
    if qr:
        _gravar_qr(qr)
        c.refresh_from_db()
    return c


def desconectar():
    try:
        evolution.desconectar()
    except evolution.ErroEvolution as e:
        raise _traduzir(e) from e
    WhatsAppConexao.objects.filter(pk=1).update(estado="close", qr="", numero="", nome_perfil="", atualizado_em=timezone.now())


def _gravar_qr(qr):
    if str(qr).startswith("data:image/"):
        WhatsAppConexao.obter()
        WhatsAppConexao.objects.filter(pk=1).update(qr=qr, qr_em=timezone.now())


# ---------------------------------------------------------------- webhook
def token_valido(valor):
    """A Evolution manda o nosso segredo no cabeçalho. Sem segredo configurado, recusa tudo."""
    segredo = settings.EVOLUTION_WEBHOOK_TOKEN
    return bool(segredo) and hmac.compare_digest(segredo.encode(), (valor or "").encode())


def _desembrulhar(conteudo):
    for _ in range(4):
        for k in ("ephemeralMessage", "viewOnceMessage", "viewOnceMessageV2", "viewOnceMessageV2Extension",
                  "documentWithCaptionMessage", "editedMessage"):
            interno = (conteudo.get(k) or {}).get("message")
            if interno:
                conteudo = interno
                break
        else:
            break
    return conteudo


def ler_conteudo(conteudo):
    """Traduz o conteúdo do WhatsApp em (tipo, texto, mime, contexto). tipo None = nada para mostrar."""
    c = _desembrulhar(conteudo or {})
    if c.get("conversation"):
        return "text", c["conversation"], "", {}
    if "extendedTextMessage" in c:
        m = c["extendedTextMessage"] or {}
        return "text", m.get("text", ""), "", m.get("contextInfo") or {}
    for chave_, tipo in (("imageMessage", "image"), ("videoMessage", "video"), ("ptvMessage", "video"), ("audioMessage", "audio"),
                         ("documentMessage", "document"), ("stickerMessage", "sticker")):
        if chave_ in c:
            m = c[chave_] or {}
            texto = m.get("caption") or (m.get("fileName") if tipo == "document" else "") or ROTULOS[tipo]
            return tipo, texto, (m.get("mimetype") or "").split(";")[0], m.get("contextInfo") or {}
    for chave_ in ("locationMessage", "liveLocationMessage"):
        if chave_ in c:
            m = c[chave_] or {}
            lat, lon = m.get("degreesLatitude"), m.get("degreesLongitude")
            nome = " ".join(x for x in (m.get("name"), m.get("address")) if x)
            mapa = f"https://maps.google.com/?q={lat},{lon}" if lat is not None else ""
            return "location", f"[localização] {nome} {mapa}".strip(), "", m.get("contextInfo") or {}
    if "contactMessage" in c:
        return "contact", f"[contato] {(c['contactMessage'] or {}).get('displayName', '')}".strip(), "", {}
    if "contactsArrayMessage" in c:
        nomes = ", ".join(x.get("displayName", "") for x in (c["contactsArrayMessage"] or {}).get("contacts", []))
        return "contact", f"[contatos] {nomes}".strip(), "", {}
    for chave_, campo in (("buttonsResponseMessage", "selectedDisplayText"), ("templateButtonReplyMessage", "selectedDisplayText"),
                          ("listResponseMessage", "title")):
        if chave_ in c:
            m = c[chave_] or {}
            return "text", m.get(campo) or "[resposta]", "", m.get("contextInfo") or {}
    if "pollCreationMessage" in c or "pollCreationMessageV3" in c:
        m = c.get("pollCreationMessage") or c.get("pollCreationMessageV3") or {}
        return "text", f"[enquete] {m.get('name', '')}".strip(), "", {}
    return None, "", "", {}


def ler_anuncio(contexto):
    """Dados do anúncio quando a conversa começou por um clique nele (None se não veio de anúncio).
    Um simples link com prévia também traz `externalAdReply`, por isso só vale com marca de anúncio."""
    previa = contexto.get("externalAdReply") or {}
    origem = f"{contexto.get('conversionSource') or ''} {contexto.get('entryPointConversionSource') or ''}".lower()
    if str(previa.get("sourceType") or "").lower() == "ad" or previa.get("ctwaClid") or "_ads" in origem or "ctwa_ad" in origem:
        return previa
    return None


def _enderecos(k):
    """(jid para responder, telefone em dígitos). Conversa de grupo, status ou canal devolve (None, '')."""
    jid = k.get("remoteJid") or ""
    if not jid or jid.endswith(("@g.us", "@broadcast", "@newsletter")):
        return None, ""
    if jid.endswith("@lid"):                              # endereço anônimo: o telefone vem no campo alternativo
        alt = k.get("remoteJidAlt") or k.get("senderPn") or ""
        if alt.endswith("@s.whatsapp.net"):
            jid = alt
        else:
            return jid, ""
    return jid, utils.so_digitos(jid.split("@")[0].split(":")[0])


def _quando(data, agora):
    try:
        t = datetime.fromtimestamp(int(data.get("messageTimestamp")), tz=tz.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return agora
    return min(t, agora)


def _lead_da_conversa(jid, telefone):
    if telefone:
        return lead_do_telefone(telefone)
    m = WhatsAppMensagem.objects.filter(jid=jid, lead__isnull=False).order_by("-criado_em").select_related("lead").first()
    return m.lead if m else None


def _reacao(m, k):
    alvo_id = ((m.get("reactionMessage") or {}).get("key") or {}).get("id")
    campo = "reacao_loja" if k.get("fromMe") else "reacao_cliente"
    WhatsAppMensagem.objects.filter(wamid=alvo_id or "-").update(**{campo: str((m.get("reactionMessage") or {}).get("text") or "")[:16]})


def _mensagem(data, nome_perfil, agora):
    """Uma mensagem nova (do cliente, ou da loja enviada pelo celular). Devolve a mensagem gravada ou None."""
    k = data.get("key") or {}
    wamid = k.get("id") or ""
    jid, telefone = _enderecos(k)
    if jid is None or not wamid:
        return None
    conteudo = _desembrulhar(data.get("message") or {})
    if "reactionMessage" in conteudo:
        _reacao(conteudo, k)
        return None
    protocolo = conteudo.get("protocolMessage") or {}
    if protocolo:
        if protocolo.get("type") in ("REVOKE", 0):
            WhatsAppMensagem.objects.filter(wamid=(protocolo.get("key") or {}).get("id") or "-").update(apagada=True)
        return None
    tipo, texto, mime, contexto = ler_conteudo(conteudo)
    if tipo is None:
        return None
    if WhatsAppMensagem.objects.filter(wamid=wamid).exists():
        return None                                        # a Evolution reenvia: não duplica
    contexto = contexto or data.get("contextInfo") or {}
    resposta_a = WhatsAppMensagem.objects.filter(wamid=contexto.get("stanzaId") or "-").first()
    quando = _quando(data, agora)
    com_midia = tipo in ("image", "video", "audio", "document", "sticker")
    base = dict(telefone=telefone[:15], jid=jid[:80], tipo=tipo, texto=texto[:4000], wamid=wamid, criado_em=quando,
                resposta_a=resposta_a, midia_id=wamid if com_midia else "", midia_tipo=mime[:100])
    lead = _lead_da_conversa(jid, telefone)

    if k.get("fromMe"):                                    # enviada pelo celular da loja
        if lead is None:                                   # conversa que não é de cliente do CRM: fica fora
            return None
        msg = WhatsAppMensagem.objects.create(lead=lead, direcao="out", status="sent", origem="celular", **base)
        if data.get("source") in ("android", "ios"):       # alguém da loja respondeu pelo celular
            services.marcar_atendimento(lead)
        return msg

    novo = False
    if lead is None:
        tel = utils.normalizar_telefone(telefone) or telefone
        lead = Lead.objects.create(nome=(nome_perfil or "Cliente WhatsApp")[:120], telefone=tel[:13], origem=Lead.Origem.WHATSAPP,
                                   criado_em=quando, etapa_desde=quando)
        Historico.objects.create(lead=lead, tipo=Historico.Tipo.CRIADO, criado_em=quando, texto="Cliente chamou direto no WhatsApp")
        novo = True
    msg = WhatsAppMensagem.objects.create(lead=lead, direcao="in", status=WhatsAppMensagem.Status.RECEBIDA, lida=False, **base)
    anuncio = ler_anuncio({**(data.get("contextInfo") or {}), **contexto})
    if anuncio is not None:
        Historico.objects.create(lead=lead, tipo=Historico.Tipo.NOTA, criado_em=quando,
                                 texto=f"Veio por um anúncio: {anuncio.get('title') or ''} {anuncio.get('sourceUrl') or ''}".strip()[:500])
        try:
            classificacao.veio_de_anuncio_no_whatsapp(lead, anuncio, quando)
        except Exception:  # noqa: BLE001 - etiquetar nunca impede de gravar a mensagem
            log.exception("whatsapp: falha ao etiquetar o anúncio")
        try:
            carro_anuncio.aplicar(lead, anuncio, quando)
        except Exception:  # noqa: BLE001 - idem: sem o carro, a conversa segue
            log.exception("whatsapp: falha ao identificar o carro do anúncio")
    if lead.arquivada:
        lead.arquivada = False
        lead.save(update_fields=["arquivada", "atualizado_em"])
    if tipo == "text" and texto.strip().lower().strip("!. ") in PEDIDOS_DE_SAIDA and not lead.nao_contatar:
        lead.nao_contatar = True
        lead.save(update_fields=["nao_contatar", "atualizado_em"])
        Historico.objects.create(lead=lead, tipo=Historico.Tipo.NOTA, criado_em=quando, texto="Cliente pediu para não receber mais mensagens")
    parou = followup.cliente_respondeu(lead, agora=quando)
    try:
        classificacao.cliente_respondeu(lead)
        classificacao.aplicar_regras(lead, texto)
        if com_midia:
            classificacao.arquivo_recebido(lead)
    except Exception:  # noqa: BLE001 - classificar nunca impede de gravar a mensagem
        log.exception("whatsapp: falha ao classificar")
    if agora - quando < timedelta(hours=2):               # mensagem antiga (reconexão) não vira alerta
        try:
            if novo:
                telegram.avisar_novo_lead(lead)
            else:
                telegram.avisar_mensagem_whatsapp(lead, texto, wamid, parou > 0)
        except Exception:  # noqa: BLE001 - aviso nunca impede de gravar a mensagem
            log.exception("whatsapp: falha no aviso do Telegram")
    return msg


def _status(data):
    wamid = data.get("keyId") or (data.get("key") or {}).get("id") or ""
    st = {"SERVER_ACK": "sent", "DELIVERY_ACK": "delivered", "READ": "read", "PLAYED": "read", "ERROR": "failed"}.get(data.get("status"))
    if not (wamid and st):
        return
    for m in WhatsAppMensagem.objects.filter(wamid=wamid):
        if m.direcao == "in":                              # a loja leu no celular: sai das não lidas
            if st == "read" and not m.lida:
                m.lida = True
                m.save(update_fields=["lida"])
        elif st == "failed":
            if m.status not in ("delivered", "read"):
                m.status, m.erro = "failed", "O WhatsApp não aceitou a mensagem."
                m.save(update_fields=["status", "erro"])
        elif ORDEM_STATUS[st] > ORDEM_STATUS.get(m.status, 0):
            m.status, m.erro = st, ""
            m.save(update_fields=["status", "erro"])


@transaction.atomic
def _entrada(data, agora):
    return _mensagem(data, data.get("pushName") or "", agora)


def processar_webhook(payload, agora=None):
    """Processa um evento da Evolution. Devolve quantas mensagens novas do cliente entraram."""
    agora = agora or timezone.now()
    if payload.get("instance") not in (None, settings.EVOLUTION_INSTANCIA):
        return 0
    evento = str(payload.get("event") or "").lower().replace("_", ".")
    dados = payload.get("data")
    itens = dados if isinstance(dados, list) else [dados or {}]
    n = 0
    for d in itens:
        if not isinstance(d, dict):
            continue
        if evento == "messages.upsert":
            msg = _entrada(d, agora)
            n += bool(msg and msg.direcao == "in")
        elif evento == "messages.update":
            _status(d)
        elif evento == "messages.delete":
            wamid = d.get("keyId") or d.get("id") or (d.get("key") or {}).get("id")
            WhatsAppMensagem.objects.filter(wamid=wamid or "-").update(apagada=True)
        elif evento == "connection.update":
            if d.get("state") in ("open", "connecting", "close", "refused"):
                numero = utils.so_digitos(str(d.get("wuid") or "").split("@")[0].split(":")[0])
                _gravar_estado("close" if d["state"] == "refused" else d["state"], numero, d.get("profileName") or "", agora)
        elif evento == "qrcode.updated":
            _gravar_qr((d.get("qrcode") or {}).get("base64", ""))
    return n
