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
