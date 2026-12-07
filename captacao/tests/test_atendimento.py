"""Atendimento: tempo de espera e filtros da lista, resumo do cliente no topo e respostas rápidas básicas."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone

from captacao.models import Lead, RespostaRapida, WhatsAppMensagem

from .helpers import Base, novo_veiculo


class Atendimento(Base):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("ana", password="x", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)

    def lead(self, nome, *conversa):
        """conversa: (direção, minutos atrás, texto)."""
        lead = Lead.objects.create(nome=nome, telefone=f"55819{Lead.objects.count():08d}", origem="whatsapp")
        for i, (direcao, minutos, texto) in enumerate(conversa):
            m = WhatsAppMensagem.objects.create(lead=lead, direcao=direcao, texto=texto, wamid=f"{lead.pk}-{i}")
            WhatsAppMensagem.objects.filter(pk=m.pk).update(criado_em=timezone.now() - timedelta(minutes=minutos))
        return lead

    def lista(self, consulta=""):
        return self.client.get(f"/conversas/lista/{consulta}").content.decode()

    def test_espera_conta_da_primeira_mensagem_sem_resposta(self):
        self.lead("Bruno", ("out", 90, "oi"), ("in", 45, "tem?"), ("in", 2, "alô"))
        html = self.lista()
        self.assertIn("espera late", html)
        self.assertIn("esperando 45 min", html)

    def test_quem_ja_foi_respondido_nao_esta_esperando(self):
        self.lead("Carla", ("in", 30, "oi"), ("out", 5, "olá"))
        self.assertNotIn("esperando ", self.lista())
        self.assertNotIn("Carla", self.lista("?f=cliente"))

    def test_resposta_que_falhou_nao_conta(self):
        lead = self.lead("Davi", ("in", 20, "oi"), ("out", 10, "olá"))
        WhatsAppMensagem.objects.filter(lead=lead, direcao="out").update(status="failed")
        self.assertIn("esperando 20 min", self.lista())

    def test_cliente_esperando_mostra_primeiro_quem_espera_mais(self):
        self.lead("Recente", ("in", 3, "oi"))
        self.lead("Antigo", ("in", 300, "oi"))
        html = self.lista("?f=cliente")
        self.assertLess(html.index("Antigo"), html.index("Recente"))
        self.assertIn("esperando 5 h", html)
        self.assertIn("Cliente esperando<b>2</b>", html)

    def test_outro_filtro_escolhido_fica_a_vista(self):
        html = self.lista("?f=minhas")
        self.assertIn('class="on" data-f="minhas"', html.split('class="mais-f"')[0])

    def test_midia_aparece_com_nome_na_lista(self):
        self.lead("Eva", ("in", 1, "[áudio]"))
        html = self.lista()
        self.assertNotIn("[áudio]", html)
        self.assertIn("#s-mic", html)

    def test_atendente_anota_os_dados_do_cliente(self):
        carro = novo_veiculo(marca="Fiat", modelo="Argo")
        lead = self.lead("Fabio", ("in", 1, "oi"))
        r = self.client.post(f"/conversas/{lead.pk}/acao/resumo/", {
            "carro": str(carro.pk), "pagamento": "financiado", "entrada": "10_30", "troca": "", "troca_carro": "CG 160 2022",
            "financiou_antes": "nao", "restricao": "nao", "vem_a_loja": "xx", "prazo": ""})
        lead.refresh_from_db()
        self.assertEqual(lead.veiculo_id, carro.pk)
        self.assertEqual(lead.respostas, {"pagamento": "financiado", "entrada": "10_30", "troca": "sim", "troca_carro": "CG 160 2022",
                                          "financiou_antes": "nao", "restricao": "nao"})
        html = r.content.decode()
        for trecho in ("Entrada R$ 10–30 mil", "Troca: CG 160 2022", "Nunca financiou", "Sem restrição"):
            self.assertIn(trecho, html)

    def test_em_branco_apaga_e_mantem_o_que_nao_veio_no_formulario(self):
        lead = self.lead("Gil", ("in", 1, "oi"))
        lead.respostas = {"entrada": "sem", "parcial": True}
        lead.save()
        self.client.post(f"/conversas/{lead.pk}/acao/resumo/", {"entrada": ""})
        lead.refresh_from_db()
        self.assertEqual(lead.respostas, {"parcial": True})

    def test_respostas_prontas_so_quando_nao_ha_nenhuma(self):
        call_command("respostas_prontas", verbosity=0)
        self.assertEqual(RespostaRapida.objects.count(), 4)
        RespostaRapida.objects.exclude(titulo="Horário").delete()
        call_command("respostas_prontas", verbosity=0)
        self.assertEqual(RespostaRapida.objects.count(), 1)
