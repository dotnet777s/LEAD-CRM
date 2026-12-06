"""Textos de anúncio por carro, só com dados reais e dentro das regras da loja: sem cor, sem quilometragem, só opcional que se destaca,
sem prometer aprovação de crédito, desconto ou urgência falsa. Sem link: o destino é a conversa no WhatsApp."""
from django.conf import settings

from . import mensagens_carro, utils

ANGULOS = {
    "oferta": "Oferta",
    "troca": "Troca",
    "parcela": "Parcela",
    "prova": "Confiança",
}


def nome_do_carro(v):
    return f"{v.marca_fmt} {v.modelo_fmt} {v.ano}".replace("  ", " ").strip()


def nome_do_anuncio(v, angulo):
    """Padrão que o CRM reconhece: o modelo e o ano ficam no fim (ex.: 'AD - OFERTA - ARGO 25')."""
    modelo = utils.sem_acento(v.modelo_fmt).upper()
    return f"AD - {ANGULOS[angulo].upper().replace('Ç', 'C')} - {modelo} {str(v.ano)[2:]}"


def mensagem_pre_preenchida(v):
    return f"Olá! Vi o {nome_do_carro(v)} no anúncio. Ainda está disponível?"


def textos(v):
    nome, preco = nome_do_carro(v), utils.preco_brl(v.valor_venda) if v.valor_venda else ""
    dest = mensagens_carro.destaques(v, 3)
    garantia = settings.LOJA.get("garantia", "90 dias")
    linha_dest = (" Tem " + ", ".join(dest[:-1]) + (" e " if len(dest) > 1 else "") + dest[-1] + ".") if dest else ""
    cab = f"{nome}" + (f" · {preco}" if preco else "")
    return [
        {"angulo": "oferta", "rotulo": ANGULOS["oferta"],
         "texto": f"{cab} 🔥\nVistoria cautelar aprovada e {garantia} de garantia.{linha_dest}\n"
                  f"Entrada no cartão em até 21x ou financiamento em até 60x.\nToque em Enviar mensagem e veja se ele serve para você."},
        {"angulo": "troca", "rotulo": ANGULOS["troca"],
         "texto": f"Tem um carro ou uma moto parada na garagem?\nDê ela de entrada no {nome} e financie o resto.\n"
                  f"A avaliação é feita na loja, sem compromisso. Chame a gente e agende sua visita."},
        {"angulo": "parcela", "rotulo": ANGULOS["parcela"],
         "texto": f"Quer sair de {nome} sem pesar no bolso?\nSimule a entrada e as parcelas aqui no WhatsApp, em minutos.\n"
                  f"Atendimento de verdade, sem enrolação."},
        {"angulo": "prova", "rotulo": ANGULOS["prova"],
         "texto": f"Aqui o carro tem procedência.\nVistoria cautelar aprovada, revisado e {garantia} de garantia.\n"
                  f"Venha ver o {nome} de perto: manda uma mensagem e a gente separa para você."},
    ]


def titulos(v):
    return [t for t in (f"{v.marca_fmt} {v.modelo_fmt} {v.ano}" + (f" · {utils.preco_brl(v.valor_venda).replace('R$ ', 'R$')}" if v.valor_venda else ""),
                        "Entrada no cartão em até 21x", "Aceitamos seu carro ou moto", f"Garantia de {settings.LOJA.get('garantia', '90 dias')}",
                        "Financiamos em até 60x") if len(t) <= 40]


def kit(v):
    lista = textos(v)
    for t in lista:
        t["nome_anuncio"] = nome_do_anuncio(v, t["angulo"])
    return {"textos": lista, "titulos": titulos(v), "mensagem": mensagem_pre_preenchida(v)}
