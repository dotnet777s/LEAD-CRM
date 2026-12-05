"""Escolhe de onde vem o estoque (ESTOQUE_FONTE no .env): "autocerto" (XML) ou "integrador" (Postgres da loja).

A troca é explícita de propósito: preencher a senha do banco não muda nada sozinho, porque antes os ids dos carros
precisam ser convertidos (manage.py converter_ids_estoque)."""
from django.conf import settings

from . import autocerto, integrador
from .autocerto import ErroEstoque  # noqa: F401 - quem usa a fonte trata este erro


def integrada():
    return settings.ESTOQUE_FONTE == "integrador"


def nome():
    return "banco da loja" if integrada() else "AutoCerto"


def configurada():
    return integrador.configurado() if integrada() else bool(settings.AUTOCERTO_URL)


def intervalo_seg():
    return settings.ESTOQUE_PG_INTERVALO_SEG if integrada() else settings.ESTOQUE_SINCRONIZAR_MIN * 60


def sincronizar():
    return integrador.sincronizar() if integrada() else autocerto.sincronizar()


def aquecer_capas():
    return autocerto.aquecer_capas()

