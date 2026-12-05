import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalogo import conversao, integrador


class Command(BaseCommand):
    help = ("Mostra (e com --aplicar executa) a troca dos ids do AutoCerto pelos ids do banco da loja, casando pela placa. "
            "Pare os serviços (web, telegram e studio) antes de aplicar e faça cópia do banco.")

    def add_arguments(self, p):
        p.add_argument("--aplicar", action="store_true", help="Grava a conversão (sem isto, só mostra a tabela).")
        p.add_argument("--studio-dados", help="Pasta de dados do Studio, para atualizar os ids lá também.")
        p.add_argument("--registro", help="Salva a tabela de conversão neste arquivo JSON.")

    def handle(self, *a, **o):
        if o["studio_dados"] and not (Path(o["studio_dados"]) / "projetos").is_dir():
            raise CommandError("A pasta informada em --studio-dados não tem a subpasta projetos.")
        try:
            with integrador.LeitorPG() as pg:
                carros = pg.carros()
            linhas = conversao.planejar(carros)
            self.stdout.write(f"{'id atual':>8} {'id novo':>8}  {'placa':8} {'leads':>5}  carro")
            for x in linhas:
                novo = x["novo"] if x["principal"] else (f"={x['novo']}" if x["novo"] else "sem par")
                self.stdout.write(f"{x['antigo']:>8} {novo!s:>8}  {x['placa']:8} {x['leads']:>5}  {x['carro']}")
            sem = [x for x in linhas if x["novo"] is None]
            self.stdout.write(f"\n{len(linhas)} carros no CRM · {len(linhas) - len(sem)} com par pela placa · {len(sem)} sem par "
                              f"({sum(x['leads'] for x in sem)} leads neles) · {len(carros)} carros no banco da loja")
            if o["registro"]:
                Path(o["registro"]).write_text(json.dumps(linhas, ensure_ascii=False, indent=1), encoding="utf-8")
            if not o["aplicar"]:
                self.stdout.write("Nada foi alterado (use --aplicar para converter).")
                return
            mapa = conversao.aplicar(linhas)
            self.stdout.write(f"Convertidos {len(mapa)} ids.")
            if o["studio_dados"]:
                self.stdout.write(f"Arquivos do Studio atualizados: {conversao.converter_studio(o['studio_dados'], mapa)}")
        except integrador.ErroEstoque as e:
            raise CommandError(str(e))
