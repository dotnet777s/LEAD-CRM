"""Plano de carros para anunciar na semana. Só sugere: quem decide e monta o anúncio é a loja, no Gerenciador da Meta.

Pontua o estoque com o que o CRM sabe: procura (leads e conversas nos últimos 30 dias), novidade ou tempo parado, fotos e preço.
Carro que já tem anúncio no ar aparece à parte, e a verba sugerida respeita o teto do mês."""
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count
from django.utils import timezone

from catalogo.models import Veiculo

from . import fotos, utils
from .meta_ads import teto_diario
from .models import AnuncioMeta, Lead

FRENTE_CAPTACAO = Decimal("0.65")      # parte da verba do dia que vai para quem ainda não conhece a loja
MINIMO_FOTOS = 4
POR_CARRO_MINIMO = Decimal("6")        # verba diária mínima da Meta por conjunto


def _chave(texto):
    return utils.sem_acento(texto or "").lower()


def anuncio_do_carro(v, anuncios):
    """Anúncios no ar cujo nome cita o modelo e o ano do carro (padrão "AD - SPIN 24")."""
    modelo, ano = _chave(v.modelo), str(v.ano)
    return [a for a in anuncios if modelo in _chave(a.nome) and (ano in a.nome or ano[2:] in _chave(a.nome).split())]


def pontuar(v, leads_30d, agora, n_fotos):
    pontos, motivos = 0, []
    if leads_30d:
        pontos += min(15, 3 * leads_30d)
        motivos.append(f"{leads_30d} cliente(s) pediram este carro em 30 dias")
    ref = v.cadastrado_em or v.atualizado_em
    dias = (agora - ref).days if ref else None
    if dias is not None:
        if dias < 10:
            pontos += 4
            motivos.append(f"chegou há {dias} dia(s): novidade chama atenção")
        elif dias >= 45:
            pontos += 6
            motivos.append(f"parado há {dias} dias: vale empurrar")
        elif dias >= 30:
            pontos += 3
            motivos.append(f"há {dias} dias na loja")
    if n_fotos >= 8:
        pontos += 3
        motivos.append(f"{n_fotos} fotos")
    elif n_fotos >= MINIMO_FOTOS:
        pontos += 1
    return pontos, motivos


def plano(agora=None, quantos=5):
    """{"anunciar": [...], "no_ar": [...], "verba_dia": Decimal} com os carros em ordem de prioridade."""
    agora = agora or timezone.now()
    carros = list(Veiculo.objects.filter(status__in=Veiculo.EM_LOJA, valor_venda__isnull=False))
    contagem = fotos.contagem_por_veiculo()
    demanda = dict(Lead.objects.filter(criado_em__gte=agora - timedelta(days=30), veiculo__isnull=False)
                   .values_list("veiculo").annotate(n=Count("pk")))
    no_ar = [a for a in AnuncioMeta.objects.filter(situacao="ACTIVE")]
    anunciar, ja = [], []
    for v in carros:
        n_fotos = contagem.get(v.pk, 0)
        if n_fotos < MINIMO_FOTOS:
            continue
        pontos, motivos = pontuar(v, demanda.get(v.pk, 0), agora, n_fotos)
        linha = {"carro": v, "pontos": pontos, "motivos": motivos, "preco": utils.preco_brl(v.valor_venda)}
        achados = anuncio_do_carro(v, no_ar)
        if achados:
            linha["anuncios"] = [a.nome for a in achados]
            ja.append(linha)
        else:
            anunciar.append(linha)
    chave = lambda x: (-x["pontos"], x["carro"].valor_venda)           # noqa: E731
    anunciar.sort(key=chave)
    ja.sort(key=chave)
    escolhidos = anunciar[:quantos]
    verba = (teto_diario() * FRENTE_CAPTACAO).quantize(Decimal("0.01"))
    soma = sum(max(x["pontos"], 1) for x in escolhidos) or 1
    for x in escolhidos:                                                # verba proporcional à pontuação, nunca abaixo do mínimo da Meta
        x["verba_dia"] = max(POR_CARRO_MINIMO, (verba * max(x["pontos"], 1) / soma).quantize(Decimal("1")))
    while escolhidos and sum(x["verba_dia"] for x in escolhidos) > verba and len(escolhidos) > 1:
        escolhidos.pop()                                                # com pouca verba, menos carros: concentrar rende mais que espalhar
    return {"anunciar": escolhidos, "no_ar": ja, "verba_dia": verba, "teto_dia": teto_diario()}
