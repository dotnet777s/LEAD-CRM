"""Sincroniza o estoque com o Postgres que o integrador da loja alimenta (schema `estoque`).

- SÓ LEITURA: a conexão é aberta em modo somente leitura e aqui não existe nenhum comando que grave na origem.
- O id do carro no CRM é o `estoque.carros.id`, que nunca muda.
- Só a situação "em loja" (`disponivel`) aparece no CRM; preparação, reservado e vendido ficam guardados para o histórico.
- De fotos, só a capa: os bytes são buscados quando a capa muda e guardados no CRM.
- Resposta vazia ou com menos de metade dos carros de antes não altera nada."""
import logging
from datetime import datetime, time

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .autocerto import ErroEstoque
from .models import EstadoEstoque, FotoArquivo, FotoVeiculo, Veiculo

log = logging.getLogger(__name__)

ORIGEM = "integrador"
SQL_CARROS = ("SELECT id, placa, marca, modelo, versao, ano_fabricacao, ano_modelo, zero_km, km, cor, combustivel, cambio, "
              "carroceria, direcao, portas, preco_site, preco_classificados, valor_fipe, situacao_codigo, situacao, loja, "
              "data_entrada, data_venda, opcionais, caracteristicas, observacao, video, foto_id, anuncios, "
              "atualizado_em FROM estoque.carros ORDER BY id")


class LeitorPG:
    """Uma conexão somente leitura, com uma única foto consistente do banco (o integrador regrava as tabelas o tempo todo)."""

    def __enter__(self):
        if not configurado():
            raise ErroEstoque("Preencha ESTOQUE_PG_HOST, ESTOQUE_PG_BANCO, ESTOQUE_PG_USUARIO e ESTOQUE_PG_SENHA no .env.")
        import psycopg
        from psycopg.rows import dict_row
        cfg = settings.ESTOQUE_PG
        try:
            self.conn = psycopg.connect(host=cfg["host"], port=cfg["porta"], dbname=cfg["banco"], user=cfg["usuario"],
                                        password=cfg["senha"], connect_timeout=8, row_factory=dict_row,
                                        options="-c default_transaction_read_only=on -c statement_timeout=30000")
            self.conn.read_only = True
            self.conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        except psycopg.Error as e:  # a mensagem do driver pode citar usuário e endereço: fica só no log
            log.warning("estoque: conexão falhou: %s", e)
            raise ErroEstoque("Não consegui conectar no banco do estoque.") from e
        return self

    def __exit__(self, *exc):
        self.conn.close()

    def _ler(self, sql, params=None):
        import psycopg
        try:
            return self.conn.execute(sql, params).fetchall()
        except psycopg.Error as e:
            log.warning("estoque: consulta falhou: %s", e)
            raise ErroEstoque("Não consegui ler o banco do estoque.") from e

    def carros(self):
        return self._ler(SQL_CARROS)

    def envio(self):
        linhas = self._ler("SELECT atualizado_em, total_disponiveis FROM estoque.envio LIMIT 1")
        return linhas[0] if linhas else {}

    def fotos(self, carro_ids):
        """{carro_id: {foto_id, foto, miniatura}} só dos carros pedidos."""
        if not carro_ids:
            return {}
        return {r["carro_id"]: r for r in self._ler(
            "SELECT carro_id, foto_id, foto, miniatura FROM estoque.fotos WHERE carro_id = ANY(%s)", (list(carro_ids),))}


def configurado():
    return all(settings.ESTOQUE_PG.get(k) for k in ("host", "banco", "usuario", "senha"))


def placa_limpa(p):
    return "".join(c for c in str(p or "") if c.isalnum()).upper()[:10]


def _texto(v, n):
    return str(v or "").strip()[:n]


def _campos(c):
    extra = {
        "situacao": c["situacao"] or "", "carroceria": c["carroceria"] or "", "direcao": c["direcao"] or "",
        "ano_fabricacao": c["ano_fabricacao"], "preco_site": str(c["preco_site"]) if c["preco_site"] else "",
        "data_entrada": c["data_entrada"].isoformat() if c["data_entrada"] else "",
        "anuncios": {str(k): str(u) for k, u in (c["anuncios"] or {}).items() if str(u).startswith(("http://", "https://"))},
    }
    preco, fipe, entrada = c["preco_classificados"], c["valor_fipe"], c["data_entrada"]
    return {
        "rid": str(c["id"]), "origem": ORIGEM, "placa": placa_limpa(c["placa"]), "marca": _texto(c["marca"], 60),
        "modelo": _texto(c["modelo"], 80), "versao": _texto(c["versao"], 120), "ano_modelo": c["ano_modelo"] or 0,
        "km": c["km"], "valor_venda": preco if preco and preco > 0 else None, "fipe": fipe if fipe and fipe > 0 else None,
        "cor": _texto(c["cor"], 30), "cambio": _texto(c["cambio"], 30), "combustivel": _texto(c["combustivel"], 30),
        "portas": c["portas"], "zero_km": bool(c["zero_km"]), "opcionais": list(c["opcionais"] or []),
        "itens_serie": list(c["caracteristicas"] or []), "observacoes": c["observacao"] or "",
        "video_url": _texto(c["video"], 300), "status": _texto(c["situacao_codigo"], 20) or "preparacao",
        "unidade": _texto(c["loja"], 20) or None, "data_venda": c["data_venda"], "atualizado_em": c["atualizado_em"],
        "cadastrado_em": timezone.make_aware(datetime.combine(entrada, time(12))) if entrada else None, "extra": extra,
    }


def id_da_foto(carro_id, foto_id):
    return f"c{carro_id}-{foto_id}"[:24]


def _sincronizar_capas(leitor, carros):
    """Guarda a capa dos carros não vendidos; só baixa quando o foto_id muda."""
    guardadas = set(FotoVeiculo.objects.filter(arquivo__isnull=False).values_list("pk", flat=True))
    faltam = [c["id"] for c in carros
              if c["situacao_codigo"] != "vendido" and c["foto_id"] and id_da_foto(c["id"], c["foto_id"]) not in guardadas]
    novas = 0
    for carro_id, f in leitor.fotos(faltam).items():
        if not f["foto"]:
            continue
        rid, pk = str(carro_id), id_da_foto(carro_id, f["foto_id"])
        FotoVeiculo.objects.filter(veiculo_rid=rid).exclude(pk=pk).delete()
        foto, _ = FotoVeiculo.objects.update_or_create(pk=pk, defaults={
            "veiculo_rid": rid, "ordem": 1, "capa": True, "bytes": len(f["foto"]),
            "url": f"{settings.SITE_URL}/foto/{pk}/1200.webp"})
        FotoArquivo.objects.update_or_create(foto=foto, defaults={
            "jpeg": bytes(f["foto"]), "miniatura": bytes(f["miniatura"]) if f["miniatura"] else None})
        novas += 1
    FotoVeiculo.objects.filter(veiculo_rid__in=[str(c["id"]) for c in carros if not c["foto_id"]]).delete()
    return novas


def sincronizar(leitor=None):
    """Copia a origem para o CRM. Devolve {'novos', 'atualizados', 'retirados', 'total', 'em_loja', 'fotos'}."""
    if leitor is None:
        with LeitorPG() as pg:
            return sincronizar(pg)
    carros, envio = leitor.carros(), leitor.envio()
    if not carros:
        raise ErroEstoque("O banco do estoque não trouxe nenhum carro: nada foi alterado.")
    with transaction.atomic():
        if Veiculo.objects.filter(origem="autocerto").exists():
            raise ErroEstoque("Os ids dos carros ainda são os do AutoCerto. Rode antes: manage.py converter_ids_estoque.")
        existentes = {v.pk: v for v in Veiculo.objects.filter(origem=ORIGEM)}
        antes = sum(1 for v in existentes.values() if v.status != Veiculo.RETIRADO)
        if antes >= 10 and len(carros) < antes / 2:
            raise ErroEstoque(f"O banco trouxe só {len(carros)} carros (eram {antes}): não alterei o estoque.")
        agora = timezone.now()
        capas = _sincronizar_capas(leitor, carros)
        com_foto = set(FotoVeiculo.objects.values_list("veiculo_rid", flat=True))
        novos = atualizados = 0
        for c in carros:
            d = _campos(c)
            d["total_fotos"] = 1 if d["rid"] in com_foto else 0
            v = existentes.get(c["id"])
            if v is None:
                Veiculo.objects.create(id=c["id"], sincronizado_em=agora, **d)
                novos += 1
            elif any(getattr(v, k) != val for k, val in d.items()):   # só grava o que mudou (roda a cada minuto)
                for k, val in d.items():
                    setattr(v, k, val)
                v.save()
                atualizados += 1
        vistos = [c["id"] for c in carros]
        Veiculo.objects.filter(pk__in=vistos).update(sincronizado_em=agora)
        # apagado na origem: sai da tela, mas o registro fica (leads e histórico apontam para ele)
        retirados = (Veiculo.objects.filter(origem=ORIGEM).exclude(pk__in=vistos).exclude(status=Veiculo.RETIRADO)
                     .update(status=Veiculo.RETIRADO, sincronizado_em=agora))
        EstadoEstoque.objects.update_or_create(pk=1, defaults={
            "enviado_em": envio.get("atualizado_em"), "total_disponiveis": envio.get("total_disponiveis"), "conferido_em": agora})
    return {"novos": novos, "atualizados": atualizados, "retirados": retirados, "total": len(carros),
            "em_loja": sum(1 for c in carros if c["situacao_codigo"] == "disponivel"), "fotos": capas}
