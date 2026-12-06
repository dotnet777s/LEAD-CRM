"""Mensagem do carro para o WhatsApp: tudo dentro da conversa (sem mandar o cliente para uma página).
Segue as regras da loja: sem cor, sem km, só opcional que se destaca, sem promessa de crédito."""
import re

from django.conf import settings
from django.urls import reverse

from . import fotos, utils

MAX_FOTOS = 8
# (trecho sem acento, como aparece na mensagem). Só o que pesa na decisão; item básico (ABS, airbag, vidros) não entra.
DESTAQUES = [("teto solar", "Teto solar"), ("couro", "Bancos de couro"), ("carplay", "CarPlay e Android Auto"), ("android auto", "CarPlay e Android Auto"),
             ("multimidia", "Central multimídia"), ("camera de re", "Câmera de ré"), ("sensor de estacionamento", "Sensor de estacionamento"),
             ("sensor de re", "Sensor de estacionamento"), ("piloto automatico", "Piloto automático"), ("controle de cruzeiro", "Piloto automático"),
             ("partida sem chave", "Partida sem chave"), ("start stop", "Start/Stop"), ("ar condicionado digital", "Ar digital"),
             ("ar digital", "Ar digital"), ("bancos eletricos", "Bancos elétricos"), ("rodas de liga", "Rodas de liga"), ("turbo", "Motor turbo"),
             ("4x4", "Tração 4x4"), ("facility", "Facilities"), ("farol de led", "Faróis de LED"), ("sensor de chuva", "Sensor de chuva"),
             ("sensor crepuscular", "Faróis automáticos"), ("freio de estacionamento eletrico", "Freio de estacionamento elétrico"),
             ("alerta de ponto cego", "Alerta de ponto cego"), ("unico dono", "Único dono")]


def destaques(v, limite=4):
    texto = utils.sem_acento(" ".join(str(x) for x in list(v.opcionais or []) + list(v.itens_serie or []) + [v.versao or "", v.motor or ""])).lower()
    achados = []
    for chave, nome in DESTAQUES:
        if re.search(r"(?<![a-z0-9])" + re.escape(chave), texto) and nome not in achados:
            achados.append(nome)
    return achados[:limite]


def primeiro_nome(lead):
    """Primeiro nome só se tiver letras (contato com emoji ou só número não vira 'Olá, 🥷')."""
    nome = ((lead.nome or "").split() or [""])[0]
    return nome.title() if re.search(r"[A-Za-zÀ-ÿ]{2}", nome) else ""


def legenda(v, lead=None):
    """Texto completo do carro, editável antes do envio."""
    nome = f"{v.marca_fmt} {v.modelo_fmt} {v.versao_fmt} {v.ano}".replace("  ", " ").strip()
    linhas = [f"*{nome}*"]
    if v.valor_venda:
        linhas.append(f"💰 *{utils.preco_brl(v.valor_venda)}*")
    ficha = " · ".join(x for x in (v.cambio_fmt, (v.combustivel or "").title()) if x)
    if ficha:
        linhas.append(f"⚙️ {ficha}")
    dest = destaques(v)
    if dest:
        linhas += ["", "✅ " + " · ".join(dest)]
    linhas += ["", f"🛡️ Garantia de {settings.LOJA.get('garantia', '90 dias')} e vistoria cautelar aprovada",
               "💳 Financiamos em até 60x e aceitamos seu carro ou moto na troca", ""]
    quem = primeiro_nome(lead) if lead else ""
    linhas.append((f"{quem}, quer" if quem else "Quer") + " ver de perto? Me diz o melhor dia e horário que eu deixo tudo separado para você 😉")
    return "\n".join(linhas)


def url_foto(foto, largura=1200):
    return f"{settings.SITE_URL}{reverse('captacao:foto', args=[foto.pk, largura])}"


def fotos_do_carro(v, limite=MAX_FOTOS):
    lista, _ = fotos.midia_do_veiculo(v.pk)
    return lista[:limite]
