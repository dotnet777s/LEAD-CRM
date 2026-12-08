"""Resumo do cliente no topo da conversa: o que já se sabe (carro, pagamento, entrada, troca, financiamento, restrição, visita),
usando as mesmas respostas que o formulário do anúncio e a IA gravam no lead."""
from django.utils import timezone

from . import classificacao, utils

SIM_NAO = [("sim", "Sim"), ("nao", "Não")]
CAMPOS = [("pagamento", "Pagamento", utils.PAGAMENTO), ("entrada", "Entrada", utils.ENTRADA), ("troca", "Tem troca", utils.TROCA),
          ("financiou_antes", "Já financiou", SIM_NAO), ("restricao", "Restrição no nome", SIM_NAO),
          ("vem_a_loja", "Vem à loja", SIM_NAO), ("prazo", "Quando quer comprar", utils.PRAZO)]


def itens(lead):
    """Frases curtas, só do que o cliente já contou."""
    r = lead.respostas or {}
    saida = []
    if lead.carro_texto:
        saida.append(lead.carro_texto.split(" · ")[0])
    saida += estagio(lead)                       # logo depois do carro: o fim da linha pode ficar cortado
    if r.get("pagamento"):
        saida.append(utils.rotulo(utils.PAGAMENTO, r["pagamento"]))
    if r.get("entrada"):
        saida.append("Sem entrada" if r["entrada"] == "sem" else f"Entrada {utils.rotulo(utils.ENTRADA, r['entrada']).lower().replace('r$', 'R$')}")
    if r.get("troca") == "sim":
        saida.append(f"Troca: {r['troca_carro']}" if r.get("troca_carro") else "Tem troca")
    elif r.get("troca") == "nao":
        saida.append("Sem troca")
    for chave, sim, nao in (("financiou_antes", "Já financiou", "Nunca financiou"), ("restricao", "Com restrição", "Sem restrição"),
                            ("vem_a_loja", "Vem à loja", "Não vem à loja")):
        if r.get(chave) in ("sim", "nao"):
            saida.append(sim if r[chave] == "sim" else nao)
    if lead.visita_em and lead.etapa == "visita":
        saida.append(f"Visita {timezone.localtime(lead.visita_em):%d/%m %H:%M}")
    return saida


def estagio(lead):
    """O que o sistema percebeu da negociação: temperatura e assuntos que o cliente puxou e ainda não detalhou."""
    r = lead.respostas or {}
    nomes = {e.nome for e in lead.etiquetas.all()}
    saida = []
    if r.get("pagamento") and lead.classe in ("A", "B", "C"):
        saida.append({"A": "Lead quente", "B": "Lead morno", "C": "Lead frio"}[lead.classe])
    saida += [rotulo for nome, falta, rotulo in (
        ("Interessado", True, "Pediu preço"), ("Financiamento", not r.get("pagamento"), "Falou em financiamento"),
        ("Troca", not r.get("troca"), "Falou em troca"), ("Quer visitar", not r.get("vem_a_loja") and not lead.visita_em, "Quer visitar"))
        if nome in nomes and falta]
    return saida


def campos(lead):
    """Campos do formulário, com o valor atual."""
    r = lead.respostas or {}
    return [{"nome": k, "rotulo": rot, "opcoes": op, "valor": r.get(k, "")} for k, rot, op in CAMPOS]


def salvar(lead, dados, carros):
    """Grava o que o atendente anotou. Em branco apaga a resposta; o carro em branco mantém o atual."""
    r = dict(lead.respostas or {})
    for chave, _, opcoes in CAMPOS:
        if chave not in dados:
            continue
        valor = dados.get(chave, "")
        if not valor:
            r.pop(chave, None)
        elif valor in dict(opcoes):
            r[chave] = valor
    if "troca_carro" in dados:
        troca = (dados.get("troca_carro") or "").strip()[:100]
        if troca and r.get("troca") != "nao":
            r["troca"], r["troca_carro"] = "sim", troca
        else:
            r.pop("troca_carro", None)
    lead.respostas = r
    lead.classe = utils.classificar(r)
    campos_salvos = ["respostas", "classe", "atualizado_em"]
    carro = next((c for c in carros if str(c.pk) == dados.get("carro", "")), None)
    if carro and carro.pk != lead.veiculo_id:
        lead.veiculo = carro
        lead.carro_texto = f"{carro.marca_fmt} {carro.modelo_fmt} {carro.ano} · {utils.preco_brl(carro.valor_venda)}"[:150]
        campos_salvos += ["veiculo", "carro_texto"]
    lead.save(update_fields=campos_salvos)
    classificacao.etiquetar_perfil(lead)
