import hashlib
import hmac
import time

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from catalogo.models import FotoVeiculo, Veiculo


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class PonteStudioTests(TestCase):
    def setUp(self):
        self.v = Veiculo.objects.create(rid="77", placa="ABC1D23", marca="TOYOTA", modelo="YARIS", ano_modelo=2019, km=45000,
                                        valor_venda=69900, cambio="AUTOMATICO", opcionais=["Ar digital"], sincronizado_em=timezone.now())
        FotoVeiculo.objects.create(id="a", veiculo_rid="77", ordem=1, url="https://x/1.jpg")
        FotoVeiculo.objects.create(id="b", veiculo_rid="77", ordem=2, url="https://x/2.jpg")

    def test_estoque_exige_token(self):
        self.assertEqual(self.client.get("/api/studio-estoque/").status_code, 403)
        self.assertEqual(self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="errado").status_code, 403)

    def test_estoque_formato_do_studio(self):
        r = self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="seg")
        self.assertEqual(r.status_code, 200)
        v = r.json()["veiculos"][0]
        self.assertEqual((v["id"], v["marca"], v["status"], v["fotos"]), (self.v.pk, "Toyota", "loja_olinda", ["https://x/1.jpg", "https://x/2.jpg"]))
        self.assertEqual(v["valor_venda"], 69900.0)
        self.assertEqual(v["ficha"]["diferenciais"], ["Ar digital"])

    def test_retirado_antigo_nao_vai(self):
        Veiculo.objects.create(rid="78", marca="FIAT", modelo="UNO", ano_modelo=2010, status="retirado",
                               sincronizado_em=timezone.now() - timezone.timedelta(days=200))
        ids = [x["modelo"] for x in self.client.get("/api/studio-estoque/", HTTP_X_STUDIO_TOKEN="seg").json()["veiculos"]]
        self.assertNotIn("Uno", ids)

    def test_ir_studio_precisa_login_e_entrega_cookie_valido(self):
        self.assertEqual(self.client.get("/ir-studio/").status_code, 302)
        u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(u)
        r = self.client.get("/ir-studio/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/studio/")
        ts, ass = r.cookies["studio_login"].value.split(".")
        self.assertEqual(ass, hmac.new(b"seg", ts.encode(), hashlib.sha256).hexdigest())
        self.assertLess(abs(time.time() - int(ts)), 10)


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class VideoNoCrmTests(TestCase):
    def setUp(self):
        from unittest import mock
        self.u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(self.u)
        self.v = Veiculo.objects.create(rid="9", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas = []
        hoje = timezone.localdate().isoformat()
        self.story = {"id": "s1", "data": hoje, "status": "sugerido", "titulo": "Vitrine: Tracker", "descricao": "Vitrine", "motivo": "m", "legenda": "L", "thumb": "https://x/t.jpg"}

        def falso(metodo, caminho, **kw):
            self.chamadas.append((metodo, caminho))
            if caminho == "/api/sugestoes":
                return [self.story]
            if caminho == "/api/saude":
                return {"alerta_disco": False, "processando": 0, "na_fila": 0}
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p1", "takes": [{"id": "t1", "status": "analisado", "dur": 4.2, "thumb": "takes/t1.jpg", "analisado": True}], "stories": [],
                        "bytes": 5 * 1048576, "pode_liberar": False, "fotos": 3}
            return {}
        self.p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_stories_do_dia(self):
        r = self.client.get("/video/")
        self.assertContains(r, "Vitrine: Tracker")
        self.assertContains(r, "Aprovar e produzir")
        self.assertIn("studio_login", r.cookies)

    def test_aprovar_chama_o_studio(self):
        self.client.post("/video/sugestao/s1/aprovar/")
        self.assertIn(("POST", "/api/sugestoes/s1/aprovar"), self.chamadas)

    def test_ficha_do_carro_lista_takes_e_gera_story(self):
        r = self.client.get(f"/carros/{self.v.pk}/videos/")
        self.assertContains(r, "Takes (1)")
        self.assertContains(r, "5 MB")
        self.client.post(f"/carros/{self.v.pk}/videos/story/")
        self.assertIn(("POST", "/api/projetos/p1/story-automatico"), self.chamadas)

    def test_liberar_so_com_confirmacao_do_studio(self):
        self.client.post(f"/carros/{self.v.pk}/videos/liberar/")
        self.assertIn(("POST", "/api/projetos/p1/takes/liberar"), self.chamadas)

    def test_painel_e_editor_embutem_o_studio(self):
        self.assertContains(self.client.get("/video/conteudo/"), "embed=setor")
        self.assertContains(self.client.get(f"/video/editor/?carro={self.v.pk}"), f"embed=editor&amp;carro={self.v.pk}")

    def test_sem_login_vai_para_entrar(self):
        self.client.logout()
        self.assertEqual(self.client.get("/video/").status_code, 302)
