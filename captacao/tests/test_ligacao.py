from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from captacao import followup
from captacao.models import FollowUp, FollowUpConfig, Lead, WhatsAppMensagem


def lead(nome="Maria", origem=Lead.Origem.WHATSAPP, **kw):
    return Lead.objects.create(nome=nome, telefone="5581999998888", origem=origem, etapa=Lead.Etapa.ATENDIMENTO, **kw)


def msg(l, direcao, ha, **kw):
    return WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao=direcao, texto="x",
                                           criado_em=timezone.now() - timedelta(**ha), **kw)


class ConversaParadaTests(TestCase):
    def setUp(self):
        FollowUpConfig.obter()

    def test_cliente_do_whatsapp_que_sumiu_entra_uma_vez(self):
        l = lead()
        msg(l, "in", {"hours": 3})
        msg(l, "out", {"hours": 2})
        self.assertEqual(followup.sincronizar_conversas_paradas(), 1)
        self.assertEqual(followup.sincronizar_conversas_paradas(), 0)

    def test_olx_entra_e_outras_origens_nao(self):
        olx = lead("Olx", Lead.Origem.PORTAL, portal=Lead.Portal.OLX)
        loja = lead("Loja", Lead.Origem.LOJA)
        for l in (olx, loja):
            msg(l, "in", {"hours": 3})
            msg(l, "out", {"hours": 2})
        followup.sincronizar_conversas_paradas()
        self.assertEqual(list(FollowUp.objects.values_list("lead__nome", flat=True)), ["Olx"])

    def test_nao_entra_se_o_cliente_falou_por_ultimo_ou_espera_o_consultor_ou_conversa_antiga(self):
        a = lead("A")
        msg(a, "out", {"hours": 3})
        msg(a, "in", {"hours": 2})
        b = lead("B", ia_passou_em=timezone.now() - timedelta(hours=2))
        msg(b, "in", {"hours": 3})
        msg(b, "out", {"hours": 2, "minutes": 1}, automatica=True, origem="ia")
        c = lead("C")
        msg(c, "in", {"days": 5})
        msg(c, "out", {"days": 4})
        self.assertEqual(followup.sincronizar_conversas_paradas(), 0)


class ListaDeLigacaoTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("g", password="x", is_staff=True))
        self.lead = lead()
        self.fu = FollowUp.objects.create(lead=self.lead, status="esgotado", finalizado_em=timezone.now() - timedelta(hours=1))

    def test_sem_resposta_vai_para_ligar_e_sai_se_responder(self):
        self.assertEqual(len(followup.lista_de_ligacao()), 1)
        r = self.client.get("/followup/lista/?aba=esgotados")
        self.assertContains(r, "tel:+5581999998888")
        msg(self.lead, "in", {"minutes": 1})
        self.assertEqual(followup.lista_de_ligacao(), [])

    def test_nao_atendeu_fica_e_qualificar_sai(self):
        self.client.post(f"/followup/{self.fu.pk}/nao_atendeu/")
        self.assertEqual(followup.lista_de_ligacao()[0].nao_atendeu, 1)
        self.client.post(f"/followup/{self.fu.pk}/qualificar/")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.etapa, Lead.Etapa.QUALIFICADO)
        self.assertEqual(followup.lista_de_ligacao(), [])

    def test_descartar_marca_perdido(self):
        self.client.post(f"/followup/{self.fu.pk}/perdido/")
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.etapa, Lead.Etapa.PERDIDO)
