"""Põe as etiquetas de origem, categoria do carro e perfil em todos os leads que já existem (rode uma vez)."""
from django.core.management.base import BaseCommand

from captacao import classificacao
from captacao.models import Lead


class Command(BaseCommand):
    help = "Etiqueta os leads antigos (portal, anúncio, categoria do carro, pagamento, entrada, troca, prazo e classe)."

    def handle(self, *a, **o):
        n = 0
        for lead in Lead.objects.select_related("veiculo").iterator():
            antes = lead.etiquetas.count()
            classificacao.etiquetar_origem(lead)
            n += lead.etiquetas.count() != antes
        self.stdout.write(f"{n} leads receberam etiquetas novas.")
