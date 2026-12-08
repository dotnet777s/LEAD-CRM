"""Carro do anúncio que abre o WhatsApp: o título é o nome da página; o carro está no texto."""
from django.test import override_settings

from captacao import carro_anuncio, followup, whatsapp
from captacao.models import FollowUp, FollowUpPasso, Lead

from .falso_wa import API, conectar_wa, upsert
from .helpers import Base, novo_veiculo

POLO = "🚗 Volkswagen Polo MPI 2021\n\nUm hatch completo.\n✅ Aceitamos seu usado na troca\n\n💰 Por apenas R$ 65.990\n📍 Loja 11"


def anuncio(corpo, titulo="Topcar Veiculos"):
    return {"sourceType": "ad", "sourceId": "1", "title": titulo, "body": corpo}


class CarroDoAnuncioTests(Base):
    def test_texto_do_anuncio_aponta_o_carro_do_estoque(self):
        polo = novo_veiculo(marca="Volkswagen", modelo="Polo", ano_modelo=2021, valor_venda=65990)
        novo_veiculo(marca="Fiat", modelo="Argo", ano_modelo=2021, valor_venda=65990)
        self.assertEqual(carro_anuncio.identificar(anuncio(POLO))[0], polo)

    def test_ano_e_preco_desempatam_unidades_iguais(self):
        novo_veiculo(marca="Chevrolet", modelo="Onix", ano_modelo=2018, valor_venda=48990)
        a = novo_veiculo(marca="Chevrolet", modelo="Onix", ano_modelo=2021, valor_venda=59990)
        b = novo_veiculo(marca="Chevrolet", modelo="Onix", ano_modelo=2021, valor_venda=61990)
        self.assertEqual(carro_anuncio.identificar(anuncio("Onix 2021 por R$ 61.990"))[0], b)
        self.assertEqual(carro_anuncio.identificar(anuncio("Onix 2021 por R$ 59.990,00"))[0], a)
        self.assertEqual(carro_anuncio.identificar(anuncio("Onix 2021")), (None, "Chevrolet Onix 2021"))

    def test_nomes_parecidos_e_modelos_curtos(self):
        novo_veiculo(marca="Toyota", modelo="Corolla", ano_modelo=2013)
        cross = novo_veiculo(marca="Toyota", modelo="Corolla Cross", ano_modelo=2024)
        tcross = novo_veiculo(marca="Volkswagen", modelo="T-Cross", ano_modelo=2020)
        peugeot = novo_veiculo(marca="Peugeot", modelo="208", ano_modelo=2024)
        self.assertEqual(carro_anuncio.identificar(anuncio("Toyota Corolla Cross 2024"))[0], cross)
        self.assertEqual(carro_anuncio.identificar(anuncio("VW T Cross 2020"))[0], tcross)
        self.assertEqual(carro_anuncio.identificar(anuncio("Peugeot 208 2024"))[0], peugeot)
        self.assertEqual(carro_anuncio.identificar(anuncio("Entrada a partir de R$ 208 por dia"))[1], "")

    def test_sem_modelo_ou_com_varios_nao_chuta(self):
        novo_veiculo(marca="Volkswagen", modelo="Polo", ano_modelo=2021)
        novo_veiculo(marca="Fiat", modelo="Argo", ano_modelo=2021)
        for texto in ("Feirão de seminovos", "Polo e Argo esperando você", ""):
            self.assertEqual(carro_anuncio.identificar(anuncio(texto)), (None, ""), texto)

    def test_carro_que_ja_saiu_guarda_o_nome_sem_ligar_a_outro_ano(self):
        novo_veiculo(marca="Volkswagen", modelo="Polo", ano_modelo=2024)
        self.assertEqual(carro_anuncio.identificar(anuncio(POLO)), (None, "Volkswagen Polo 2021"))


@override_settings(**API)
class AnuncioNoWhatsAppTests(Base):
    def test_cliente_do_anuncio_chega_com_o_carro_e_o_follow_up_usa(self):
        conectar_wa()
        polo = novo_veiculo(marca="Volkswagen", modelo="Polo", ano_modelo=2021, valor_venda=65990)
        evento = upsert("Bom dia")
        evento["data"]["contextInfo"] = {"externalAdReply": anuncio(POLO)}
        whatsapp.processar_webhook(evento)
        l = Lead.objects.get()
        self.assertEqual((l.veiculo_id, l.carro_texto.split(" · ")[0]), (polo.pk, "Volkswagen Polo 2021"))
        passo = FollowUpPasso(ordem=1, variantes=["Oi! Ainda pensando no {carro}?"])
        self.assertIn("Volkswagen Polo 2021", followup.montar_mensagem(FollowUp(lead=l), passo))
