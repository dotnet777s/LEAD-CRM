"""Testes do Studio (rodar de dentro da pasta studio):  ../.venv/Scripts/python -m unittest test_studio -v"""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="studio_teste_")
os.environ["STUDIO_DADOS"] = _tmp
os.environ["STUDIO_TOKEN"] = "token-de-teste"
os.environ.pop("STUDIO_SEM_LOGIN", None)
os.environ["ESTOQUE_DATABASE_URL"] = ""

import app as studio  # noqa: E402
from PIL import Image  # noqa: E402


def cliente(logado=True):
    c = studio.app.test_client()
    if logado:
        c.set_cookie("studio_login", studio.cookie_login())
    return c


class Login(unittest.TestCase):
    def test_sem_cookie_api_da_401_e_pagina_redireciona(self):
        c = cliente(False)
        self.assertEqual(c.get("/api/projetos").status_code, 401)
        r = c.get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("ir-studio", r.headers["Location"])

    def test_cookie_valido_e_expirado(self):
        self.assertTrue(studio.login_valido(studio.cookie_login()))
        self.assertFalse(studio.login_valido(studio.cookie_login(time.time() - 13 * 3600)))
        self.assertFalse(studio.login_valido("123.abc"))
        self.assertFalse(studio.login_valido(""))

    def test_logado_acessa(self):
        self.assertEqual(cliente().get("/api/projetos").status_code, 200)
        self.assertEqual(cliente().get("/").status_code, 200)


def novo_carro(**extra):
    pid = studio.novo_projeto("Toyota Yaris 2019", dict(marca="TOYOTA", modelo="YARIS", ano="2019", preco="69.900", km="45000",
                                                      cambio="Automático", diferenciais="Ar digital\nBancos de couro", **extra))
    pasta = studio.PROJETOS / pid
    (pasta / "fotos").mkdir(exist_ok=True)
    fotos = []
    for i in range(4):
        fid = f"f{i}"
        Image.new("RGB", (1024, 768), (40 * i + 30, 90, 160)).save(pasta / "fotos" / f"{fid}.jpg")
        Image.new("RGB", (100, 75), (40 * i + 30, 90, 160)).save(pasta / "fotos" / f"{fid}_mini.jpg")
        fotos.append({"id": fid, "arquivo": f"fotos/{fid}.jpg", "mini": f"fotos/{fid}_mini.jpg", "origem_url": f"u{i}"})
    studio.gravar_fotos(pid, fotos)
    return pid


class Sugestoes(unittest.TestCase):
    def test_gera_aprova_e_produz(self):
        pid = novo_carro()
        c = cliente()
        lst = c.post("/api/sugestoes/gerar", json={"quantidade": 3, "forcar": True}).get_json()
        mine = [s for s in lst if s["projeto"] == pid]
        self.assertTrue(mine, "o carro com 4 fotos deveria ser sugerido")
        s = mine[0]
        self.assertEqual(s["status"], "sugerido")
        self.assertIn("R$ 69.900", s["legenda"])
        c.post(f"/api/sugestoes/{s['id']}/aprovar")
        studio.produzir_sugestao(s["id"])  # roda o que a fila rodaria
        feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))
        self.assertTrue((studio.RENDERS / s["id"] / "story.mp4").stat().st_size > 10_000)
        self.assertTrue(any(e.get("arquivo") for e in json.loads((studio.DADOS / "calendario.json").read_text(encoding="utf-8"))))
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/postado").status_code, 200)

    def test_descartar_some_da_lista(self):
        pid = novo_carro()
        c = cliente()
        s = next(x for x in c.post("/api/sugestoes/gerar", json={"forcar": True}).get_json() if x["projeto"] == pid)
        c.post(f"/api/sugestoes/{s['id']}/descartar")
        self.assertFalse([x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"]])


class LiberarTakes(unittest.TestCase):
    def test_exige_confirmacao_e_video_pronto(self):
        pid = novo_carro()
        pasta = studio.PROJETOS / pid
        (pasta / "takes" / "t1_original.mp4").write_bytes(b"x" * 1000)
        studio.alterar_midias(pid, lambda m: m["takes"].append({"id": "t1", "original": "takes/t1_original.mp4"}))
        c = cliente()
        self.assertEqual(c.post(f"/api/projetos/{pid}/takes/liberar", json={}).status_code, 400)             # sem confirmar
        self.assertEqual(c.post(f"/api/projetos/{pid}/takes/liberar", json={"confirmar": True}).status_code, 400)  # sem vídeo final
        self.assertTrue((pasta / "takes" / "t1_original.mp4").exists())
        cal = studio.ler_json(studio.CALENDARIO, [])
        cal.append({"id": "ex1", "projeto": pid, "arquivo": "/studio/renders/x/story.mp4", "data": "2026-01-01"})
        studio.gravar_json(studio.CALENDARIO, cal)
        r = c.post(f"/api/projetos/{pid}/takes/liberar", json={"confirmar": True})
        self.assertEqual(r.status_code, 200)
        self.assertFalse((pasta / "takes" / "t1_original.mp4").exists())
        self.assertEqual(studio.midias(pid)["takes"], [])
        self.assertTrue((pasta / "fotos" / "f0.jpg").exists())  # fotos ficam


class Sincronizacao(unittest.TestCase):
    def test_sincroniza_estoque_do_crm_com_fotos(self):
        veic = [{"id": 901, "marca": "BYD", "modelo": "Dolphin Mini", "versao": "GS", "ano_modelo": 2027, "placa": "AAA1B23", "cor": "Cinza",
                 "km": 0, "valor_venda": 129990.0, "status": "loja_olinda", "possui_fotos": True, "data_venda": None,
                 "ficha": {"cambio": "Automático", "diferenciais": ["Alarme"], "itens_serie": []}, "criado_em": None,
                 "fotos": ["https://exemplo/f1.jpg", "https://exemplo/f2.jpg"]}]
        r = studio.sincronizar_topcrm(veic, origem="crm")
        self.assertEqual(r["criados"], 1)
        pj = studio.ler_json(next(p for p in studio.PROJETOS.iterdir() if "DOLPHIN" in (studio.ler_json(p / "projeto.json", {}).get("nome") or "").upper()) / "projeto.json", {})
        self.assertEqual(pj["autocerto_fotos"][0], "https://exemplo/f1.jpg")
        self.assertEqual(pj["carro"]["preco"], "129.990")


if __name__ == "__main__":
    unittest.main()
