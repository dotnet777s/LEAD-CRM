from django.test import TestCase, override_settings

from captacao import meta, services, utils, whatsapp
from captacao.models import EventoMeta, Lead

from .falso_wa import upsert


def lead(**kw):
    kw.setdefault("telefone", "5581999998888")
    return Lead.objects.create(nome="Maria Souza", **kw)


class EventosDoCrmTests(TestCase):
    def nomes(self):
        return sorted(EventoMeta.objects.values_list("nome", flat=True))

    def test_direto_para_a_venda_conta_tambem_como_qualificado(self):
        l = lead(consent_meta=True, email="Maria@Exemplo.com ")
        meta.enfileirar_evento_crm(l, Lead.Etapa.VENDIDO)
        self.assertEqual(self.nomes(), ["Purchase", "QualifiedLead"])
        p = EventoMeta.objects.get(nome="Purchase").payload
        self.assertEqual(p["user_data"]["em"], [utils.sha256("maria@exemplo.com")])
        self.assertEqual(p["custom_data"]["event_source"], "crm")

    def anuncio_no_whatsapp(self):
        whatsapp.processar_webhook(upsert(conteudo={"extendedTextMessage": {"text": "Oi", "contextInfo": {
            "externalAdReply": {"sourceType": "ad", "sourceId": "120210", "ctwaClid": "ARAk"}}}}))
        l = Lead.objects.get()
        self.assertEqual((l.anuncio_id, l.ctwa_clid, l.utm_content), ("120210", "ARAk", "120210"))
        self.assertIsNotNone(l.anuncio_wa_em)
        return l

    def test_anuncio_no_whatsapp_so_informa_se_ligado(self):
        l = self.anuncio_no_whatsapp()
        self.assertIsNone(meta.enfileirar_evento_crm(l, Lead.Etapa.QUALIFICADO))
        with override_settings(META_CAPI_ANUNCIO_WHATSAPP=True):
            ev = meta.enfileirar_evento_crm(l, Lead.Etapa.QUALIFICADO)
        self.assertEqual(ev.payload["action_source"], "chat")
        self.assertNotIn("client_ip_address", ev.payload["user_data"])

    @override_settings(META_CAPI_ANUNCIO_WHATSAPP=True)
    def test_quem_recusou_cookies_na_pagina_nunca_e_informado(self):
        l = lead(origem=Lead.Origem.META_LP, anuncio_wa_em="2026-12-01T10:00:00Z")
        self.assertIsNone(meta.enfileirar_evento_crm(l, Lead.Etapa.VENDIDO))

    def test_clique_novo_substitui_os_identificadores(self):
        antigo = lead(origem=Lead.Origem.META_LP, fbc="fb.1.1.velho", utm_content="video1")
        services._clique_mais_recente(antigo, {"fbc": "fb.1.2.novo", "fbp": ""}, None)
        self.assertEqual((antigo.fbc, antigo.utm_content), ("fb.1.2.novo", "video1"))
