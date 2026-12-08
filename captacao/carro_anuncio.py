"""Qual carro o cliente viu no anúncio que abre o WhatsApp.

O título que chega é o nome da página; o carro está no texto do anúncio ("🚗 Volkswagen Polo MPI 2021 ... R$ 65.990").
Procura os modelos do estoque no texto e desempata por ano e preço. Na dúvida entre duas unidades, guarda só o nome."""
import re

from catalogo.models import Veiculo

from . import portais, utils

RE_ANO = re.compile(r"(?<![\d.,])(?:19[89]\d|20[0-3]\d)(?![\d.,]*\d)")
RE_VALOR = re.compile(r"r\$\s*(\d[\d.]*(?:,\d{1,2})?)")


def _limpo(texto):
    return utils.sem_acento(texto or "").lower()


def _tem(nome, texto):
    """O nome aparece como palavra inteira? 'T-cross' também vale escrito 'T Cross' ou 'TCross'."""
    partes = re.findall(r"[a-z0-9]+", _limpo(nome))
    return bool(partes) and re.search(r"(?<![a-z0-9.,$])" + r"[\s\-]*".join(partes) + r"(?![a-z0-9]|[.,]\d)", texto) is not None


def _modelos(texto, veiculos):
    """Os (marca, modelo) citados no texto. 'Corolla Cross' não conta também como 'Corolla'."""
    achados = {}
    for v in veiculos:
        marca, modelo = v.marca_fmt, v.modelo_fmt
        curto = len(re.sub(r"[^a-z0-9]", "", _limpo(modelo))) <= 3          # 'Ka', '208': só com a marca junto
        if _tem(modelo, texto) and (not curto or _tem(marca, texto)):
            achados[(marca, _limpo(modelo))] = modelo
    nomes = [m for _, m in achados]
    return [(marca, modelo) for (marca, chave), modelo in achados.items()
            if not any(outro != chave and outro.startswith(chave + " ") for outro in nomes)]


def identificar(anuncio):
    """(veiculo ou None, nome do carro) do anúncio; (None, "") quando o texto não aponta um modelo só."""
    titulo, corpo = str(anuncio.get("title") or ""), str(anuncio.get("body") or "")
    chamada = next((l for l in corpo.splitlines() if l.strip()), "")
    inteiro, topo = _limpo(f"{titulo}\n{corpo}"), _limpo(f"{titulo}\n{chamada}")
    veiculos = list(Veiculo.objects.all())                                   # inclui vendidos: o anúncio pode estar velho
    achados = _modelos(topo, veiculos) or _modelos(inteiro, veiculos)
    if len(achados) != 1:
        return None, ""
    marca, modelo = achados[0]
    unidades = [v for v in veiculos if v.status in Veiculo.EM_LOJA and (v.marca_fmt, v.modelo_fmt) == (marca, modelo)]
    anos = {int(a) for a in RE_ANO.findall(topo) or RE_ANO.findall(inteiro)}
    if anos:
        unidades = [v for v in unidades if v.ano_modelo in anos]
    if len(unidades) > 1:
        precos = {portais._preco(p) for p in RE_VALOR.findall(inteiro)}
        unidades = [v for v in unidades if v.valor_venda is not None and float(v.valor_venda) in precos] or unidades
    if len(unidades) == 1:
        v = unidades[0]
        return v, f"{marca} {modelo} {v.ano}"
    return None, f"{marca} {modelo} {anos.pop()}" if len(anos) == 1 else f"{marca} {modelo}"


def aplicar(lead, anuncio, quando=None):
    """Grava no lead o carro do anúncio em que ele clicou. Devolve True quando mudou."""
    from .models import Historico
    veiculo, nome = identificar(anuncio)
    if not nome:
        return False
    texto = f"{nome} · {utils.preco_brl(veiculo.valor_venda)}" if veiculo and veiculo.valor_venda else nome
    if lead.carro_texto == texto[:150] and lead.veiculo_id == (veiculo.pk if veiculo else None):
        return False
    lead.veiculo, lead.carro_texto = veiculo, texto[:150]
    lead.save(update_fields=["veiculo", "carro_texto", "atualizado_em"])
    extra = {"criado_em": quando} if quando else {}
    Historico.objects.create(lead=lead, tipo=Historico.Tipo.NOTA, texto=f"Carro do anúncio: {nome}"[:500], **extra)
    return True
