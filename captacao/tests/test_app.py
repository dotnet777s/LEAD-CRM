import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from captacao import push
from captacao.models import ConfigPush, Lead, PushInscricao

SUB = {"endpoint": "https://push.exemplo.com/abc", "keys": {"p256dh": "BPk", "auth": "aut"}}


class AppTests(TestCase):
    def setUp(self):
        self.u = get_user_model().objects.create_user("ana", password="x12345678")

    def test_service_worker_e_offline_abrem_sem_login(self):
        r = self.client.get("/sw.js")
        self.assertEqual((r.status_code, r["Content-Type"], r["Service-Worker-Allowed"]), (200, "application/javascript", "/"))
        self.assertContains(self.client.get("/offline/"), "Sem internet")

    def test_manifesto_e_tags_do_app(self):
        self.client.force_login(self.u)
        html = self.client.get("/conversas/").content.decode()
        self.assertIn("manifest.webmanifest", html)
        self.assertIn("apple-touch-icon", html)
        self.assertIn("app.js", html)

    def test_chaves_sao_geradas_uma_vez(self):
        self.client.force_login(self.u)
        a = self.client.get("/app/push/chave/").json()["chave"]
        self.assertTrue(a.startswith("B"))
        self.assertEqual(a, self.client.get("/app/push/chave/").json()["chave"])
        self.assertEqual(ConfigPush.objects.count(), 1)

    def test_inscrever_e_sair_exigem_login_e_validam(self):
        post = lambda url, d: self.client.post(url, json.dumps(d), content_type="application/json")   # noqa: E731
        self.assertEqual(post("/app/push/inscrever/", SUB).status_code, 302)
        self.client.force_login(self.u)
        self.assertEqual(post("/app/push/inscrever/", {"endpoint": "http://x"}).status_code, 400)
        self.assertEqual(post("/app/push/inscrever/", {"endpoint": "https://x"}).status_code, 400)
        self.assertEqual(post("/app/push/inscrever/", SUB).status_code, 200)
        self.assertEqual(post("/app/push/inscrever/", SUB).status_code, 200)     # repetir não duplica
        self.assertEqual(PushInscricao.objects.count(), 1)
        post("/app/push/sair/", SUB)
        self.assertEqual(PushInscricao.objects.count(), 0)

    @override_settings(PUSH_SINCRONO=True)
    def test_novo_lead_avisa_o_celular(self):
        PushInscricao.objects.create(user=self.u, endpoint=SUB["endpoint"], p256dh="x", auth="y")
        with mock.patch("pywebpush.webpush") as w:
            from captacao import telegram
            lead = Lead.objects.create(nome="Maria", telefone="5581999990000", carro_texto="Fiat Argo 2022 · R$ 59.900")
            telegram.avisar_novo_lead(lead)
        carga = json.loads(w.call_args.args[1])
        self.assertEqual((carga["titulo"], carga["url"]), ("Novo lead", f"/lead/{lead.pk}/"))
        self.assertIn("Maria", carga["corpo"])

    def test_aparelho_que_saiu_e_removido(self):
        from pywebpush import WebPushException
        PushInscricao.objects.create(user=self.u, endpoint=SUB["endpoint"], p256dh="x", auth="y")
        erro = WebPushException("gone", response=mock.Mock(status_code=410))
        with mock.patch("pywebpush.webpush", side_effect=erro):
            self.assertEqual(push.enviar("t", "c"), 0)
        self.assertEqual(PushInscricao.objects.count(), 0)

    def test_sem_aparelho_nao_faz_nada(self):
        self.assertEqual(push.enviar("t", "c"), 0)


class MenuAnunciosTests(TestCase):
    def test_menu_mostra_anuncios_so_para_gestor(self):
        U = get_user_model()
        self.client.force_login(U.objects.create_user("vend", password="x12345678"))
        self.assertNotContains(self.client.get("/conversas/"), "/anuncios/")
        self.client.force_login(U.objects.create_superuser("chefe", password="x12345678"))
        self.assertContains(self.client.get("/conversas/"), 'href="/anuncios/"')
