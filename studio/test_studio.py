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


def com_takes(pid, n=3, analisados=True):
    """Cria n takes pequenos (clipes reais de 2 s) já processados, como se tivessem passado pela fila."""
    import subprocess
    from conteudo import ORDEM_TOUR  # noqa: F401
    pasta = studio.PROJETOS / pid / "takes"
    pasta.mkdir(exist_ok=True)
    planos = ["Frente do carro", "Painel e volante", "Traseira do carro", "Bancos de couro"]
    for i in range(n):
        arq = pasta / f"t{i}_proxy.mp4"
        subprocess.run([studio.midia.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc2=size=270x480:rate=30:duration=2.5",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(arq)], check=True)
        analise = {"qualidade_geral": 8, "resumo": planos[i % 4], "segmentos": [{"plano": planos[i % 4], "descricao": planos[i % 4], "nota": 8, "inicio": 0.2, "fim": 2.4}]}
        take = {"id": f"t{i}", "nome": f"t{i}", "status": "analisado" if analisados else "pronto", "proxy": f"takes/{arq.name}", "dur": 2.5}
        if analisados:
            take["analise"] = analise
        studio.alterar_midias(pid, lambda m, take=take: m["takes"].append(take))


class Sugestoes(unittest.TestCase):
    def test_story_exige_takes(self):
        pid = novo_carro()
        r = cliente().post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("takes", r.get_json()["erro"].lower())

    def test_story_com_takes_aprova_e_produz(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "aprovar": False, "modo": "auto"}).get_json()
        self.assertIn("R$ 69.900", s["legenda"])
        c.post(f"/api/sugestoes/{s['id']}/aprovar")
        studio.produzir_sugestao(s["id"])  # roda o que a fila rodaria
        feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))
        self.assertTrue((studio.RENDERS / s["id"] / "story.mp4").stat().st_size > 5_000)
        self.assertTrue(any(e.get("arquivo") for e in json.loads((studio.DADOS / "calendario.json").read_text(encoding="utf-8"))))
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/postado").status_code, 200)

    def test_todos_os_tipos_de_story_produzem(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        for tipo in ("curiosidade", "vitrine", "detalhes", "movimento", "dinamica"):
            s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": tipo, "aprovar": False}).get_json()
            c.post(f"/api/sugestoes/{s['id']}/aprovar")
            studio.produzir_sugestao(s["id"])
            feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
            self.assertEqual(feito["status"], "pronto", (tipo, feito.get("erro")))

    def test_dinamica_traz_o_adesivo_para_postar(self):
        pid = novo_carro()
        com_takes(pid, 2)
        s = cliente().post(f"/api/projetos/{pid}/peca", json={"tipo": "dinamica", "sub": "preco", "aprovar": False}).get_json()
        self.assertEqual(s["sticker"]["tipo"], "Quiz")
        self.assertIn("R$ 69.900", s["sticker"]["opcoes"])

    def test_reels_espera_os_takes_e_edita_sozinho_quando_chegam(self):
        pid = novo_carro()
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "reels", "modo": "auto"}).get_json()
        self.assertEqual(s["status"], "roteiro")              # roteiro pronto, esperando takes
        com_takes(pid, 3)
        studio.avancar_pecas(pid)                              # o que o fim do processamento dos takes dispara
        atual = c.get(f"/api/sugestoes/{s['id']}").get_json()
        self.assertEqual(atual["status"], "na fila")           # modo automático: foi direto para a edição
        studio.produzir_sugestao(s["id"])
        feito = c.get(f"/api/sugestoes/{s['id']}").get_json()
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))

    def test_reels_modo_editor_para_em_takes_prontos(self):
        pid = novo_carro()
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "reels", "modo": "editor"}).get_json()
        com_takes(pid, 3)
        studio.avancar_pecas(pid)
        self.assertEqual(c.get(f"/api/sugestoes/{s['id']}").get_json()["status"], "takes_prontos")
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/editar").get_json()["status"], "editando")

    def test_finalizar_com_o_video_do_editor(self):
        pid = novo_carro()
        com_takes(pid, 1)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "vitrine", "modo": "editor"}).get_json()
        self.assertEqual(s["status"], "editando")
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/finalizar", json={}).status_code, 400)  # nada exportado ainda
        pasta = studio.RENDERS / "jexport"
        pasta.mkdir(exist_ok=True)
        (pasta / "meu.mp4").write_bytes(b"x" * 100)
        r = c.post(f"/api/sugestoes/{s['id']}/finalizar", json={})
        self.assertEqual(r.get_json()["status"], "pronto")
        self.assertTrue(r.get_json()["arquivo"].endswith("/jexport/meu.mp4"))

    def test_descartar_some_da_lista(self):
        pid = novo_carro()
        com_takes(pid, 1)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "vitrine", "aprovar": False}).get_json()
        c.post(f"/api/sugestoes/{s['id']}/descartar")
        self.assertFalse([x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"]])

    def test_roteiro_de_gravacao_do_carro(self):
        pid = novo_carro()
        r = cliente().get(f"/api/roteiro/{pid}").get_json()
        self.assertGreaterEqual(len(r["planos"]), 5)
        self.assertIn("Yaris", r["gancho"])
        self.assertNotIn("R$", r["gancho"])
        self.assertTrue(any("R$ 69.900" in p["fala"] for p in r["fechamento"]))

    def test_logo_oficial_e_usada(self):
        studio.garantir_logo()
        self.assertTrue(studio.logo_da_marca().exists())
        self.assertEqual(studio.ler_json(studio.MARCA, {}).get("logo"), "logo.png")


class MotorDeConteudo(unittest.TestCase):
    CARRO = {"marca": "TOYOTA", "modelo": "YARIS", "ano": "2019", "preco": "69.900", "km": "45000", "cambio": "Automático", "cor": "PRATA",
             "diferenciais": "Câmera de ré\nApple CarPlay\nStart Stop\nAr condicionado"}
    MARCA = {"cta": "Chama no WhatsApp da TopCar", "whatsapp": "81960002209", "condicoes_loja": ["Financiamento em até 60x em todos os bancos"]}

    def test_preco_nunca_na_primeira_cena(self):
        from pathlib import Path as P
        fotos = [P(f"f{i}.jpg") for i in range(5)]
        for tipo in ("oferta", "curiosidade", "vitrine", "detalhes"):
            cenas = studio.cont.construir_cenas(tipo, self.CARRO, self.MARCA, fotos, [])
            self.assertNotIn("R$", " ".join(str(v) for v in cenas[0].values() if isinstance(v, str)), tipo)
            self.assertIn("WhatsApp", cenas[-1]["destaque"], tipo)
        oferta = studio.cont.construir_cenas("oferta", self.CARRO, self.MARCA, fotos, [])
        self.assertTrue(any("R$ 69.900" in str(c.get("destaque", "")) for c in oferta[1:]))

    def test_curiosidades_so_do_que_o_carro_tem(self):
        titulos = [t for t, _, _ in studio.cont.curiosidades_do_carro(self.CARRO)]
        self.assertIn("Câmera de ré", titulos)
        self.assertNotIn("Teto solar", titulos)

    def test_categoria_do_take_pela_analise(self):
        take = {"analise": {"resumo": "x", "segmentos": [{"plano": "Interior / Cockpit", "descricao": "volante e painel", "nota": 9}]}}
        self.assertEqual(studio.cont.categoria_take(take), "painel")
        self.assertEqual(studio.cont.categoria_take({"analise": {"resumo": "Travelling revelando a traseira do carro"}}), "traseira")

    def test_reels_usa_takes_em_ordem_de_tour_e_preco_depois(self):
        from pathlib import Path as P
        def tk(i, plano):
            return {"arquivo": P(f"t{i}.mp4"), "dur": 4, "analise": {"qualidade_geral": 8, "segmentos": [{"plano": plano, "descricao": plano, "nota": 8, "inicio": 0.5, "fim": 3.5}]}}
        takes = [tk(1, "Painel central"), tk(2, "Frente do carro"), tk(3, "Traseira"), tk(4, "Bancos de couro")]
        cenas = studio.cont.construir_cenas("reels", self.CARRO, self.MARCA, [P("f.jpg")], takes)
        self.assertEqual(cenas[0]["arquivo"].name, "t2.mp4")           # abre pela frente
        self.assertNotIn("R$", cenas[0]["titulo"] + cenas[0].get("detalhe", ""))
        self.assertTrue(any("R$" in str(c.get("destaque", "")) for c in cenas[1:-1]))
        with self.assertRaises(ValueError):
            studio.cont.construir_cenas("reels", self.CARRO, self.MARCA, [], takes[:2])

    def test_semana_sem_repetir_carro_no_dia_nem_tipo_no_carro(self):
        import datetime as dt
        carros = [{"pid": f"p{i}", "nome": f"Carro {i}", "dias": 10 * i, "fotos": 8, "takes": 4 if i % 4 else 0, "itens": ["Câmera de ré", "Start-Stop"]} for i in range(1, 9)]
        seg = dt.date(2026, 11, 23)
        plano = studio.cont.planejar_semana(seg, carros)
        self.assertGreaterEqual(len([p for p in plano if p["formato"] == "story"]), 10)
        self.assertTrue(all(next(c for c in carros if c["pid"] == p["projeto"])["takes"] >= 1 for p in plano if p["formato"] == "story"))  # Stories só com takes
        self.assertEqual({p["data"] for p in plano if p["formato"] == "reels"}, {"2026-11-23", "2026-11-25", "2026-11-27"})
        por_dia = {}
        for p in plano:
            por_dia.setdefault(p["data"], []).append(p["projeto"])
        self.assertTrue(all(len(v) == len(set(v)) for v in por_dia.values()))
        self.assertEqual(len({(p["projeto"], p["tipo"]) for p in plano}), len(plano))
        self.assertEqual(studio.cont.planejar_semana(seg, carros, plano), [])  # idempotente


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
