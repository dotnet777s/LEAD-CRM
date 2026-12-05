"""Troca os ids dos carros do AutoCerto pelos ids do banco da loja (estoque.carros.id), casando pela placa.

Roda uma única vez, na virada. Atualiza leads, interações, funil, campanhas e os arquivos do Studio, e guarda os ids
antigos para os links de anúncios continuarem funcionando. Nenhum carro é apagado: o que não tem correspondente vai para
uma faixa alta de ids, como retirado."""
import json
from pathlib import Path

from django.db import connection, transaction
from django.db.models import Count

from .autocerto import ErroEstoque
from .integrador import ORIGEM, placa_limpa
from .models import FotoVeiculo, IdAntigo, Veiculo

SEM_PAR = 1_000_000
TEMP = 2_000_000


def _tem_coluna_origem():
    with connection.cursor() as c:
        return any(col.name == "origem" for col in connection.introspection.get_table_description(c, Veiculo._meta.db_table))


def planejar(carros):
    """Uma linha por carro hoje no CRM. Só lê (funciona até antes da migração, para conferir sem tocar no banco)."""
    from captacao.models import Lead
    from captacao.utils import slug_veiculo
    qs = Veiculo.objects.filter(origem="autocerto") if _tem_coluna_origem() else Veiculo.objects.all()
    antigos = list(qs.values("pk", "rid", "placa", "marca", "modelo", "ano_modelo", "status", "sincronizado_em"))
    por_placa = {}
    for c in sorted(carros, key=lambda c: (c["situacao_codigo"] != "vendido", c["id"])):
        if placa_limpa(c["placa"]):
            por_placa[placa_limpa(c["placa"])] = c["id"]      # fica o não vendido de maior id
    leads = dict(Lead.objects.filter(veiculo_id__isnull=False).values_list("veiculo_id").annotate(n=Count("id")))
    # quando o AutoCerto recadastrou o mesmo carro, o registro atual vira o principal; os outros só entregam as referências
    antigos.sort(key=lambda a: (a["status"] == "disponivel", a["sincronizado_em"].timestamp() if a["sincronizado_em"] else 0, a["pk"]),
                 reverse=True)
    usados, linhas = set(), []
    for a in antigos:
        novo = por_placa.get(placa_limpa(a["placa"]))
        principal = novo is not None and novo not in usados
        usados.add(novo)
        v = Veiculo(marca=a["marca"], modelo=a["modelo"], ano_modelo=a["ano_modelo"])
        linhas.append({"antigo": a["pk"], "rid": a["rid"], "placa": a["placa"], "carro": str(v), "slug": slug_veiculo(v),
                       "novo": novo, "principal": principal, "referencias": novo if novo is not None else a["pk"] + SEM_PAR,
                       "linha": novo if principal else a["pk"] + SEM_PAR, "leads": leads.get(a["pk"], 0)})
    return sorted(linhas, key=lambda x: x["antigo"])


@transaction.atomic
def aplicar(linhas):
    from captacao.models import Campanha, EventoFunil, Interacao, Lead
    referencias = [(Lead, "veiculo_id"), (Lead, "veiculo_vendido_id"), (Interacao, "veiculo_id"), (EventoFunil, "veiculo_id")]
    if not linhas:
        raise ErroEstoque("Não há carros do AutoCerto para converter (a conversão já foi feita?).")
    if max(x["antigo"] for x in linhas) >= SEM_PAR or any((x["novo"] or 0) >= SEM_PAR for x in linhas):
        raise ErroEstoque("Há ids acima do limite previsto: confira antes de converter.")

    ids = {x["antigo"] for x in linhas}
    # referências a carros que nem existem mais no CRM não podem grudar num carro novo que receba o mesmo número
    for modelo, campo in referencias[:3]:
        modelo.objects.filter(**{f"{campo}__isnull": False}).exclude(**{f"{campo}__in": ids}).update(**{campo: None})
    for orfao in set(EventoFunil.objects.exclude(veiculo_id__isnull=True).values_list("veiculo_id", flat=True)) - ids:
        if orfao < SEM_PAR:
            EventoFunil.objects.filter(veiculo_id=orfao).update(veiculo_id=orfao + SEM_PAR)

    for x in linhas:      # 1º passo: tudo para uma faixa temporária (os ids novos podem coincidir com antigos)
        de, para = x["antigo"], x["antigo"] + TEMP
        Veiculo.objects.filter(pk=de).update(id=para, rid=f"t{de}")
        FotoVeiculo.objects.filter(veiculo_rid=x["rid"]).update(veiculo_rid=f"t{de}")
        for modelo, campo in referencias:
            modelo.objects.filter(**{campo: de}).update(**{campo: para})
    for x in linhas:      # 2º passo: destino final
        de, temp = x["antigo"], x["antigo"] + TEMP
        rid = str(x["novo"]) if x["principal"] else f"old-{de}"
        mudancas = {"id": x["linha"], "rid": rid, "origem": ORIGEM}
        if not x["principal"]:
            mudancas.update(origem="antigo", status=Veiculo.RETIRADO)
        Veiculo.objects.filter(pk=temp).update(**mudancas)
        FotoVeiculo.objects.filter(veiculo_rid=f"t{de}").update(veiculo_rid=rid)
        for modelo, campo in referencias:
            modelo.objects.filter(**{campo: temp}).update(**{campo: x["referencias"]})
        IdAntigo.objects.create(antigo_id=de, slug=x["slug"][:120], novo_id=x["referencias"])

    mapa = {x["antigo"]: x["referencias"] for x in linhas}
    for c in Campanha.objects.all():
        vid = str((c.config or {}).get("veiculo_id") or "")
        if vid.isdigit() and int(vid) in mapa:
            c.config["veiculo_id"] = str(mapa[int(vid)])
            c.save(update_fields=["config"])
    return mapa


def converter_studio(dados, mapa):
    """Atualiza os ids guardados nos arquivos do Studio. Rode com o Studio parado. Devolve quantos arquivos mudaram."""
    def novo_id(valor):
        try:
            n = int(valor)
        except (TypeError, ValueError):
            return valor
        n = mapa.get(n, n + SEM_PAR if n < SEM_PAR else n)
        return str(n) if isinstance(valor, str) else n

    def trocar(no):
        if isinstance(no, dict):
            for k, val in no.items():
                if k == "crm_id" and val:
                    no[k] = novo_id(val)
                elif k == "topcrm" and isinstance(val, dict) and val.get("id"):
                    val["id"] = novo_id(val["id"])
                else:
                    trocar(val)
        elif isinstance(no, list):
            for item in no:
                trocar(item)

    dados = Path(dados)
    if not (dados / "projetos").is_dir():
        raise ErroEstoque(f"{dados} não parece a pasta de dados do Studio.")
    mudaram = 0
    for arq in [*dados.glob("projetos/*/projeto.json"), dados / "sugestoes.json"]:
        if not arq.exists():
            continue
        conteudo = json.loads(arq.read_text(encoding="utf-8"))
        antes = json.dumps(conteudo, sort_keys=True)
        trocar(conteudo)
        if json.dumps(conteudo, sort_keys=True) != antes:
            # grava por cima (sem trocar de arquivo) para manter o dono: o comando costuma rodar com outro usuário
            arq.write_text(json.dumps(conteudo, ensure_ascii=False, indent=1), encoding="utf-8")
            mudaram += 1
    return mudaram
