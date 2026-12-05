from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from catalogo import integrador


class Command(BaseCommand):
    help = "Testa a conexão somente leitura com o banco da loja e mostra o que o CRM enxerga. Não grava nada."

    def handle(self, *a, **o):
        try:
            with integrador.LeitorPG() as pg:
                carros, envio = pg.carros(), pg.envio()
                capas = pg.fotos([c["id"] for c in carros if c["situacao_codigo"] == "disponivel"])
        except integrador.ErroEstoque as e:
            raise CommandError(str(e))
        situacoes = Counter(c["situacao_codigo"] for c in carros)
        em_loja = [c for c in carros if c["situacao_codigo"] == "disponivel"]
        self.stdout.write(f"Conexão OK. Carros no banco: {len(carros)} · não vendidos: {len(carros) - situacoes['vendido']}")
        self.stdout.write("Por situação: " + ", ".join(f"{k}: {n}" for k, n in sorted(situacoes.items(), key=str)))
        self.stdout.write(f"Em loja (o que este CRM mostra): {len(em_loja)} · com capa: {len(capas)} · "
                          f"sem preço: {sum(1 for c in em_loja if not c['preco_classificados'])}")
        self.stdout.write(f"Último envio da loja: {envio.get('atualizado_em')} · total informado: {envio.get('total_disponiveis')}")
