"""Cria as respostas rápidas básicas (endereço, documentos, horário, garantia). Só quando não existe nenhuma:
nada que a loja já escreveu é alterado."""
from django.conf import settings
from django.core.management.base import BaseCommand

from captacao.models import RespostaRapida


def textos():
    loja = settings.LOJA
    return [
        ("Endereço", f"Estamos na {loja['endereco']}.\nComo chegar: {loja['mapa_url']}"),
        ("Documentos para simulação", "Para fazer a simulação eu preciso de: nome completo, CPF, data de nascimento, "
                                      "se tem CNH e quanto pensa em dar de entrada (ou o carro/moto da troca)."),
        ("Horário", f"Nosso horário: {loja['horario']}. Qual dia fica melhor para você vir?"),
        ("Garantia e condições", "Nossos carros são revisados, com vistoria cautelar aprovada e garantia de 90 dias. "
                                 "Financiamos em até 60x, a entrada pode ir no cartão em até 21x e aceitamos carro ou moto na troca."),
    ]


class Command(BaseCommand):
    help = "Cria as respostas rápidas básicas, se ainda não houver nenhuma."

    def handle(self, *args, **opts):
        if RespostaRapida.objects.exists():
            self.stdout.write("Já existem respostas rápidas: nada foi alterado.")
            return
        for ordem, (titulo, texto) in enumerate(textos()):
            RespostaRapida.objects.create(titulo=titulo, texto=texto, ordem=ordem)
        self.stdout.write("Respostas rápidas criadas.")
