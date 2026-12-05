"""Testes do Studio (rodar de dentro da pasta studio):  ../.venv/Scripts/python -m unittest test_studio -v"""
import json
import os
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="studio_teste_")
os.environ["STUDIO_DADOS"] = _tmp
os.environ["STUDIO_TOKEN"] = "token-de-teste"
os.environ.pop("STUDIO_SEM_LOGIN", None)
os.environ["ESTOQUE_DATABASE_URL"] = ""
os.environ["VOZ_VINHETA"] = "0"  # testes não chamam o Gemini de verdade (não gastam a cota)
os.environ["ABORDAGEM_IA"] = "0"

import app as studio  # noqa: E402
studio.voz.MOTOR = "gemini"  # os testes de fluxo não usam a internet: a voz de reserva (ia.narrar) é simulada em cada teste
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


def voz_falsa():
    """1 s de 'voz' para os testes (a IA de voz de verdade é lenta e limitada)."""
    import io, wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes([0, 16]) * 24000)
    return buf.getvalue()


class Sugestoes(unittest.TestCase):
    def setUp(self):
        from unittest import mock
        p = mock.patch.object(studio.ia, "narrar", return_value=voz_falsa())
        self.tts = p.start()
        self.addCleanup(p.stop)

    def test_story_sem_voz_nao_sai_mudo(self):
        from unittest import mock
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "aprovar": False}).get_json()
        studio.alterar_sugestao(s["id"], status="na fila")   # sem enfileirar: o teste roda a produção direto
        with mock.patch.object(studio.ia, "narrar", side_effect=RuntimeError("cota esgotada")):
            studio.produzir_sugestao(s["id"])
        feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
        self.assertEqual(feito["status"], "erro")
        self.assertIn("narração", feito["erro"])

    def test_story_usa_so_takes_e_cada_cena_tem_fala(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "aprovar": False}).get_json()
        studio.alterar_sugestao(s["id"], status="na fila")   # sem enfileirar: o teste roda a produção direto
        studio.produzir_sugestao(s["id"])
        feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))
        edicao = next(json.loads(f.read_text(encoding="utf-8")) for f in studio.EDICOES.glob("*.json") if json.loads(f.read_text(encoding="utf-8")).get("peca") == s["id"])
        self.assertTrue(all(x["tipo"] == "take" for x in edicao["cenas"]))     # nenhuma foto parada
        self.assertTrue(edicao["saida"]["voz"])                                  # a narração entrou no vídeo
        self.assertIn("sai por", " ".join(x["fala"] for x in edicao["cenas"]).lower())  # o preço é falado por extenso
        self.assertNotIn("R$", edicao["cenas"][0]["fala"])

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
        studio.alterar_sugestao(s["id"], status="na fila")   # sem enfileirar: o teste roda a produção direto
        studio.produzir_sugestao(s["id"])  # roda o que a fila rodaria
        feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))
        self.assertTrue(feito["arquivo"].endswith("video.mp4"))
        self.assertTrue(any(e.get("arquivo") for e in json.loads((studio.DADOS / "calendario.json").read_text(encoding="utf-8"))))
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/postado").status_code, 200)

    def test_todos_os_tipos_de_story_produzem(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        for tipo, sub in (("curiosidade", ""), ("vitrine", ""), ("detalhes", ""), ("movimento", ""), ("motivos", ""), ("ficha", ""), ("dinamica", "adivinhe"), ("dinamica", "lado"),
                          ("dinamica", "tem"), ("dinamica", "nota"), ("dinamica", "item")):
            s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": tipo, "sub": sub, "aprovar": False}).get_json()
            studio.alterar_sugestao(s["id"], status="na fila")   # sem enfileirar: o teste roda a produção direto
            studio.produzir_sugestao(s["id"])
            feito = next(x for x in c.get("/api/sugestoes").get_json() if x["id"] == s["id"])
            self.assertEqual(feito["status"], "pronto", (tipo, sub, feito.get("erro")))

    def test_dinamica_traz_o_adesivo_para_postar(self):
        pid = novo_carro()
        com_takes(pid, 2)
        s = cliente().post(f"/api/projetos/{pid}/peca", json={"tipo": "dinamica", "sub": "preco", "aprovar": False}).get_json()
        self.assertEqual(s["sticker"]["tipo"], "Quiz")
        self.assertIn("R$ 69.900", s["sticker"]["opcoes"])

    def test_reels_espera_os_takes_e_so_gera_depois_da_sua_aprovacao(self):
        pid = novo_carro()
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "reels"}).get_json()
        self.assertEqual(s["status"], "roteiro")              # copy pronta, esperando takes
        com_takes(pid, 3)
        studio.avancar_pecas(pid)                              # o que o fim do processamento dos takes dispara
        self.assertEqual(c.get(f"/api/sugestoes/{s['id']}").get_json()["status"], "takes_prontos")   # para na sua revisão
        previa = c.get(f"/api/sugestoes/{s['id']}/previa").get_json()
        self.assertGreaterEqual(len(previa["cenas"]), 3)
        self.assertFalse(previa["narrado"])                    # no Reels quem fala é você, nos takes
        self.assertEqual(c.post(f"/api/sugestoes/{s['id']}/aprovar").get_json()["status"], "na fila")
        studio.produzir_sugestao(s["id"])
        feito = c.get(f"/api/sugestoes/{s['id']}").get_json()
        self.assertEqual(feito["status"], "pronto", feito.get("erro"))

    def test_story_nasce_para_revisar_e_a_previa_mostra_cenas_e_falas(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "dinamica", "sub": "item", "aprovar": False}).get_json()
        self.assertEqual(s["status"], "sugerido")              # nada é produzido sem a sua aprovação
        previa = c.get(f"/api/sugestoes/{s['id']}/previa").get_json()
        self.assertTrue(previa["narrado"])
        self.assertTrue(all(x["fala"] or x["n"] > 1 for x in previa["cenas"][:1]))
        self.assertTrue(any("Qual você mais gosta" in x["destaque"] for x in previa["cenas"]))
        self.assertEqual(previa["sticker"]["tipo"], "Enquete")

    def test_reels_modo_editor_para_em_takes_prontos(self):
        pid = novo_carro()
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "reels"}).get_json()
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
        outro = studio.RENDERS / "joutro"                      # vídeo exportado de OUTRO carro não pode ser pego
        outro.mkdir(exist_ok=True)
        (outro / "alheio.mp4").write_bytes(b"y" * 100)
        studio.gravar_json(outro / "meta.json", {"projeto": "pxxxx"})
        studio.gravar_json(pasta / "meta.json", {"projeto": pid})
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
    MARCA = {"cta": "Chama no WhatsApp da TopCar", "whatsapp": "81960002209", "condicoes_loja": ["Financiamento em até 60x", "Entrada no cartão em até 21x", "Aceitamos carro ou moto na troca"]}

    def test_preco_nunca_na_primeira_cena(self):
        from pathlib import Path as P
        fotos = [P(f"f{i}.jpg") for i in range(5)]
        for tipo in ("oferta", "curiosidade", "vitrine", "detalhes"):
            cenas = studio.cont.construir_cenas(tipo, self.CARRO, self.MARCA, fotos, [])
            self.assertNotIn("R$", " ".join(str(v) for v in cenas[0].values() if isinstance(v, str)), tipo)
            self.assertIn("WhatsApp", cenas[-1]["destaque"], tipo)
        oferta = studio.cont.construir_cenas("oferta", self.CARRO, self.MARCA, fotos, [])
        self.assertTrue(any("R$ 69.900" in str(c.get("destaque", "")) for c in oferta[1:]))

    def takes_falsos(self):
        from pathlib import Path as P
        def tk(i, plano):
            return {"arquivo": P(f"t{i}.mp4"), "dur": 3.0, "analise": {"qualidade_geral": 8, "resumo": plano, "segmentos": [{"plano": plano, "descricao": plano, "nota": 8, "inicio": 0.2, "fim": 2.8}]}}
        return [tk(0, "Frente do carro"), tk(1, "Painel e volante"), tk(2, "Traseira do carro"), tk(3, "Bancos de couro")]

    def test_dinamicas_variam_a_montagem_e_usam_so_dados_reais(self):
        from pathlib import Path as P
        fotos, takes = [P("f0.jpg")], self.takes_falsos()
        c = studio.cont
        formas = {}
        for sub in c.DINAMICAS:
            din = c.dinamica(self.CARRO, self.MARCA, sub, takes)
            cenas = c.construir_cenas("dinamica", self.CARRO, self.MARCA, fotos, takes, (), sub)
            formas[sub] = [x.get("titulo") for x in cenas]
            self.assertIn(din["pergunta"], " ".join(str(x.get("destaque", "")) for x in cenas), sub)
            self.assertNotIn("R$", " ".join(str(v) for v in cenas[0].values() if isinstance(v, str)), sub)   # preço nunca na 1ª cena
        self.assertEqual(len({tuple(v) for v in formas.values()}), len(formas))   # cada dinâmica monta de um jeito
        self.assertEqual(c.dinamica(self.CARRO, self.MARCA, "tem", takes)["item"] in c.difs(self.CARRO), True)
        adivinhe = c.dinamica(self.CARRO, self.MARCA, "adivinhe", takes)
        self.assertEqual(adivinhe["sticker"]["tipo"], "Quiz")
        self.assertIn(c.PARTES[adivinhe["parte"]], adivinhe["sticker"]["opcoes"])
        # sem takes de fora E de dentro, o duelo cai na enquete simples
        self.assertEqual(c.dinamica(self.CARRO, self.MARCA, "lado", takes[:1])["sub"], "voce_ficaria")

    def test_motivos_e_ficha_com_dados_do_cadastro(self):
        from pathlib import Path as P
        c = studio.cont
        m = c.construir_cenas("motivos", self.CARRO, self.MARCA, [P("f.jpg")], self.takes_falsos())
        titulos = [x["titulo"] for x in m[1:4]]
        for n, t in enumerate(titulos, 1):  # o texto varia por vídeo
            self.assertIn(str(n), t)  # mas cada motivo sempre traz o seu número
        self.assertIn("Câmera de ré", [x.get("destaque") for x in m])  # os motivos vêm ordenados por valor do item
        f = c.construir_cenas("ficha", self.CARRO, self.MARCA, [P("f.jpg")], self.takes_falsos())
        self.assertNotIn("45.000 km", [x.get("destaque") for x in f])  # regra da loja: km nunca aparece
        self.assertIn("Automático", [x.get("destaque") for x in f])
        self.assertIn("WhatsApp", f[-1]["destaque"])

    def test_catalogo_de_stories_tem_variedade(self):
        r = cliente().get("/api/stories/catalogo").get_json()
        self.assertGreaterEqual(len(r), 12)
        self.assertTrue(all(x["nome"] and x["desc"] for x in r))
        self.assertEqual(len({(x["tipo"], x["sub"]) for x in r}), len(r))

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


    def test_carro_que_sai_do_estoque_leva_o_conteudo_junto(self):
        base = {"marca": "FIAT", "modelo": "Toro", "versao": "", "ano_modelo": 2022, "placa": "ZZZ9Z99", "cor": "Preto", "km": 1, "valor_venda": 99990.0,
                "possui_fotos": False, "data_venda": None, "ficha": {}, "criado_em": None, "fotos": []}
        studio.sincronizar_topcrm([dict(base, id=977, status="loja_olinda")], origem="crm")
        pid = studio.projeto_do_crm(977)
        pasta = studio.PROJETOS / pid
        (pasta / "takes" / "t1_original.mp4").write_bytes(b"x")
        studio.gravar_json(studio.SUGESTOES, studio.ler_json(studio.SUGESTOES, []) + [{"id": "s977", "projeto": pid, "arquivo": "/studio/renders/r977/story.mp4"}])
        studio.gravar_json(studio.CALENDARIO, studio.ler_json(studio.CALENDARIO, []) + [{"id": "a977", "projeto": pid}])
        studio.gravar_json(studio.EDICOES / "ed977.json", {"id": "ed977", "projeto": pid})
        for jid in ("r977", "ed977"):
            (studio.RENDERS / jid).mkdir(parents=True, exist_ok=True)
        r = studio.sincronizar_topcrm([dict(base, id=977, status="vendido")], origem="crm")
        self.assertEqual(r["removidos"], 1)
        self.assertIsNone(studio.projeto_do_crm(977))
        self.assertFalse(pasta.exists())
        self.assertFalse((studio.EDICOES / "ed977.json").exists())
        self.assertFalse((studio.RENDERS / "r977").exists() or (studio.RENDERS / "ed977").exists())
        self.assertFalse(any(x.get("projeto") == pid for x in studio.ler_json(studio.SUGESTOES, []) + studio.ler_json(studio.CALENDARIO, [])))
        lixo = next((studio.DADOS / "lixeira").glob(f"*-{pid}"))
        self.assertTrue((lixo / "projeto" / "takes" / "t1_original.mp4").exists())  # ainda dá para recuperar
        self.assertEqual(studio.sincronizar_topcrm([dict(base, id=977, status="vendido")], origem="crm")["criados"], 0)


    def test_recadastro_do_mesmo_carro_nao_apaga_o_conteudo(self):
        base = {"marca": "FIAT", "modelo": "Pulse", "versao": "", "ano_modelo": 2023, "placa": "QQQ1Q11", "cor": "Branco", "km": 1, "valor_venda": 89990.0,
                "possui_fotos": False, "data_venda": None, "ficha": {}, "criado_em": None, "fotos": []}
        studio.sincronizar_topcrm([dict(base, id=981, status="loja_olinda")], origem="crm")
        pid = studio.projeto_do_crm(981)
        r = studio.sincronizar_topcrm([dict(base, id=981, status="vendido"), dict(base, id=982, status="loja_olinda")], origem="crm")
        self.assertEqual(r["removidos"], 0)
        self.assertEqual(studio.projeto_do_crm(982), pid)  # a pasta (e os takes) passa para o registro novo


def mini_biblioteca():
    """Biblioteca pequena (rápida de gerar) para os testes: 2 músicas e efeitos de 4 categorias."""
    import numpy as np
    from pathlib import Path as P
    b = studio.BIB
    if len(b.itens()) >= 8:
        return
    itens = []
    for k, chave in enumerate(("house", "lofi")):
        x = studio.bib.gerar_musica(chave, 6.0, semente=3 + k)
        tmp = b.pasta / "musicas" / f"{chave}.wav"
        studio.bib.gravar_wav(tmp, x, estereo=True)
        mp3 = b.pasta / "musicas" / f"{chave}.mp3"
        studio.bib.codificar(tmp, mp3)
        itens.append({"id": f"m_{chave}", "tipo": "musica", "nome": chave, "categoria": "energia", "bpm": 120, "dur": 6.0, "arquivo": f"musicas/{chave}.mp3", "origem": "pacote"})
    rng = np.random.default_rng(1)
    for ident, nome, cat, fn in studio.bib.efeitos_definicao(rng):
        if cat in ("Transição", "Impacto", "Preço", "Subida") and sum(1 for i in itens if i["categoria"] == cat) < 3:
            x = studio.bib.normaliza(np.asarray(fn(), dtype=float), 0.8)
            studio.bib.gravar_wav(b.pasta / "efeitos" / f"{ident}.wav", x)
            itens.append({"id": f"e_{ident}", "tipo": "efeito", "nome": nome, "categoria": cat, "dur": 1, "arquivo": f"efeitos/{ident}.wav", "origem": "pacote"})
    b.salvar(itens)


class EditorFacil(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mini_biblioteca()

    def test_valor_por_extenso(self):
        v = studio.ed.valor_por_extenso
        self.assertEqual(v("R$ 91.990"), "noventa e um mil novecentos e noventa reais")
        self.assertEqual(v("R$ 59.900"), "cinquenta e nove mil e novecentos reais")
        self.assertEqual(v("R$ 120.000"), "cento e vinte mil reais")

    def test_efeitos_variados_e_sem_repeticao_recente(self):
        itens = studio.BIB.itens()
        escolhidos = studio.bib.escolher_efeitos(itens, 4, ("Transição", "Impacto", "Preço", "Subida"), recentes=[])
        ids = [e["id"] for e in escolhidos]
        self.assertEqual(len(ids), len(set(ids)))
        de_novo = studio.bib.escolher_efeitos(itens, 4, ("Transição", "Impacto", "Preço", "Subida"), recentes=ids)
        self.assertTrue(set(ids) - {e["id"] for e in de_novo} or len(itens) < 12)  # prefere os que não saíram há pouco

    def test_musica_revezada(self):
        itens = studio.BIB.itens()
        a = studio.bib.escolher_musica(itens, "oferta", recentes=["m_house"], semente=1)
        self.assertEqual(a["id"], "m_lofi")

    def test_edicao_do_zero_ao_video_com_voz_musica_e_efeitos(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        e = c.post("/api/edicoes", json={"pid": pid, "tipo": "oferta"}).get_json()
        self.assertGreaterEqual(len(e["cenas"]), 3)
        self.assertTrue(any("sai por" in x["fala"].lower() for x in e["cenas"]))          # fala do preço por extenso
        self.assertNotIn("R$", e["cenas"][0]["destaque"] + e["cenas"][0]["titulo"])  # preço nunca na 1ª cena
        # fala gravada "de mentira" (WAV de 1,2 s) na cena 1: o vídeo precisa durar ao menos isso + respiro
        import wave
        wav = studio.ler_json(studio.PROJETOS / pid / "projeto.json", {})
        (studio.PROJETOS / pid / "narracao").mkdir(exist_ok=True)
        with wave.open(str(studio.PROJETOS / pid / "narracao" / "teste.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100); w.writeframes(bytes([16, 0]) * int(44100 * 3.6))
        ed_ = studio.ler_edicao(e["id"])
        cid = ed_["cenas"][0]["id"]
        ed_["voz"]["arquivos"][cid] = {"url": "narracao/teste.wav", "dur": 3.6, "texto": ed_["cenas"][0]["fala"]}
        ed_["voz"]["ligada"] = True
        studio.gravar_edicao(ed_)
        studio.renderizar_edicao(e["id"])
        pronto = c.get(f"/api/edicoes/{e['id']}/estado").get_json()
        self.assertEqual(pronto["status"], "pronto", pronto.get("erro"))
        self.assertTrue(pronto["saida"]["voz"] and pronto["saida"]["musica"] and pronto["saida"]["efeitos"] >= 2)
        self.assertGreaterEqual(pronto["saida"]["dur"], 3.9)                        # a cena esticou para caber a fala
        self.assertTrue((studio.RENDERS / e["id"] / "video.mp4").stat().st_size > 10_000)

    def test_voz_em_segundo_plano_com_andamento_e_erro(self):
        import io, wave
        from unittest import mock
        pid = novo_carro()
        com_takes(pid, 2)
        c = cliente()
        e = c.post("/api/edicoes", json={"pid": pid, "tipo": "oferta"}).get_json()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes([0, 16]) * 24000)   # 1 s de "voz"
        with mock.patch.object(studio.ia, "narrar", return_value=buf.getvalue()) as tts:
            r = c.post(f"/api/edicoes/{e['id']}/narrar", json={})
            self.assertEqual(r.get_json()["status"], "gravando")
            studio.narrar_edicao_job(e["id"], None)          # o que a fila faz
        voz = c.get(f"/api/edicoes/{e['id']}/estado").get_json()["voz"]
        self.assertEqual(voz["status"], "pronta")
        self.assertGreaterEqual(tts.call_count, len(voz["arquivos"]))
        self.assertTrue(all(v["dur"] > 0.5 for v in voz["arquivos"].values()))
        with mock.patch.object(studio.ia, "narrar", side_effect=RuntimeError("cota esgotada")):
            studio.narrar_edicao_job(e["id"], None)
        voz = c.get(f"/api/edicoes/{e['id']}/estado").get_json()["voz"]
        self.assertEqual(voz["status"], "erro")
        self.assertIn("cota", voz["erro"])

    def test_salvar_edicao_valida_arquivos_e_limites(self):
        pid = novo_carro()
        com_takes(pid, 2)
        c = cliente()
        e = c.post("/api/edicoes", json={"pid": pid, "tipo": "vitrine"}).get_json()
        ruim = [dict(e["cenas"][0], arquivo="../../../../etc/passwd")]
        self.assertEqual(c.put(f"/api/edicoes/{e['id']}", json={"cenas": ruim}).status_code, 400)
        ok = [dict(e["cenas"][0], dur=99, titulo="Novo título")]
        r = c.put(f"/api/edicoes/{e['id']}", json={"cenas": ok, "musica": None}).get_json()
        self.assertEqual(r["cenas"][0]["dur"], 20.0)
        self.assertEqual(r["cenas"][0]["titulo"], "Novo título")
        self.assertIsNone(r["musica"])

    def test_biblioteca_aceita_audio_do_usuario(self):
        import io
        c = cliente()
        wav = io.BytesIO()
        import wave
        with wave.open(wav, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050); w.writeframes(bytes([0, 16]) * 22050)
        r = c.post("/api/biblioteca/musica", data={"arquivo": (io.BytesIO(wav.getvalue()), "minha.wav"), "nome": "Minha faixa"}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_json())
        novo = r.get_json()
        self.assertEqual(novo["origem"], "enviada")
        self.assertTrue(studio.BIB.caminho(novo["id"]).exists())
        self.assertEqual(c.delete(f"/api/biblioteca/{novo['id']}").status_code, 200)
        self.assertEqual(c.delete("/api/biblioteca/m_house").status_code, 404)       # o pacote não se apaga

    def test_trilhas_abertas_so_com_licenca_comercial_e_com_credito(self):
        import trilhas
        self.assertEqual(trilhas.licenca_comercial("https://creativecommons.org/licenses/by/3.0/"), "CC BY 3.0")
        self.assertIsNone(trilhas.licenca_comercial("https://creativecommons.org/licenses/by-nc-sa/3.0/"))   # uso não comercial: fora
        self.assertIsNone(trilhas.licenca_comercial("https://creativecommons.org/licenses/by-nd/4.0/"))
        self.assertTrue(trilhas.licenca_comercial("https://creativecommons.org/publicdomain/zero/1.0/"))
        bib_dir = Path(tempfile.mkdtemp())
        b = studio.bib.Biblioteca(bib_dir)
        feitas = []

        def falso_baixar(c, humor):
            feitas.append(c["jid"])
            item = {"id": "j_" + c["jid"], "tipo": "musica", "nome": c["nome"], "categoria": humor, "arquivo": "musicas/x.mp3", "origem": "jamendo", "jid": c["jid"],
                    "baixado": len(feitas), "credito": "Música: x"}
            b.salvar(b.itens() + [item])
        b.adicionar_remota = falso_baixar
        n = {"i": 0}

        def busca(humor, qtd, pagina):
            n["i"] += 1
            return [{"jid": f"{humor}{k}", "nome": "n", "artista": "a", "dur": 100, "url": "u", "licenca": "CC BY 3.0", "pagina": ""} for k in range(qtd)]
        r = trilhas.renovar(b, por_humor=2, buscar_fn=busca)
        self.assertEqual(r["novas"], 2 * len(trilhas.BUSCA_POR_HUMOR))
        trilhas.renovar(b, por_humor=2, buscar_fn=busca)
        trilhas.renovar(b, por_humor=2, buscar_fn=busca)
        jids = [x["jid"] for x in b.itens() if x.get("origem") == "jamendo"]
        self.assertEqual(len(jids), len(set(jids)))            # nenhuma faixa entra duas vezes
        self.assertLessEqual(len(jids), trilhas.LIMITE_REMOTAS)  # o excedente mais antigo é apagado

    def test_esteira_limpar_remove_em_andamento_e_mantem_prontos(self):
        pid = novo_carro()
        com_takes(pid, 1)
        c = cliente()
        a = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "reels", "modo": "editor"}).get_json()
        b = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "vitrine", "aprovar": False}).get_json()
        studio.alterar_sugestao(b["id"], status="pronto")
        self.assertGreaterEqual(c.post("/api/esteira/limpar").get_json()["removidas"], 1)
        estados = {x["id"]: x["status"] for x in studio.ler_json(studio.SUGESTOES, [])}
        self.assertEqual(estados[a["id"]], "descartado")
        self.assertEqual(estados[b["id"]], "pronto")


class SemCorNemItemBasico(unittest.TestCase):
    """Regra da loja: o vídeo já mostra a cor, e item básico (ABS, airbag, vidros...) não é assunto."""

    HB20 = {"marca": "HYUNDAI", "modelo": "HB20", "versao": "SENSE 1.0", "ano": "2023", "preco": "59.990", "cor": "BRANCO", "cambio": "Manual",
            "diferenciais": "Alarme\nAr condicionado\nDireção Elétrica\nFreios ABS\nVidros elétricos\nAirbag motorista\nBluetooth\nMultimídia"}
    PROIBIDO = ("branc", "abs", "airbag", "vidros", "alarme", "direção", "ar-condicionado", "ar condicionado", "bluetooth", "carplay")

    def test_nenhum_formato_cita_cor_ou_basico(self):
        import conteudo as c
        takes = [{"arquivo": f"{i}.mp4", "dur": 5, "analise": {"plano": p}} for i, p in enumerate(("frente", "lateral", "interior", "painel"))]
        marca = {"whatsapp": "81960002209", "condicoes_loja": ["Aceitamos carro ou moto na troca"]}
        casos = [("oferta", s) for s in ("completo", "visual", "completo+tem", "completo+item")] + [(t, "") for t in ("vitrine", "detalhes", "motivos", "ficha", "curiosidade")]
        for tipo, sub in casos:
            for variante in (0, 232, 233, 247):
                cenas = c.construir_cenas(tipo, self.HB20, marca, [], takes, [], sub, variante)
                tudo = " ".join(f"{x.get(k, '')}" for x in cenas for k in ("titulo", "destaque", "detalhe", "fala")).lower()
                tudo += " " + c.legenda(tipo, self.HB20, marca, [], sub, variante).lower().split("#")[0]
                for palavra in self.PROIBIDO:
                    self.assertNotRegex(tudo, r"(?<![a-zà-ú])" + palavra, f"{tipo} {sub} {variante}: {tudo}")
        self.assertEqual(c.destaques_do_carro(self.HB20), ["Central multimídia"])   # sem inventar CarPlay

    def test_ia_nao_pode_citar_a_cor(self):
        import abordagem
        self.assertEqual(abordagem.valida("Quer levar esse HB20 2023 branco hoje?"), "")
        self.assertTrue(abordagem.valida("Quer levar esse HB20 2023 hoje?"))

    def test_story_pedido_pelo_crm_prepara_em_segundo_plano(self):
        pid = novo_carro()
        com_takes(pid, 2)
        with mock.patch.object(studio.fila_ia, "put") as por, mock.patch.object(studio, "avisar_crm") as avisar:
            s = cliente().post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "aprovar": False, "preparar": True, "usuario": "maria"}).get_json()
            self.assertEqual((s["status"], s["pedido_por"]), ("preparando", "maria"))
            with mock.patch.dict(os.environ, {"ABORDAGEM_IA": "0"}):
                por.call_args[0][0]()
        self.assertEqual(studio._peca(s["id"])["status"], "sugerido")
        avisar.assert_called_once()


class RitmoDosVideos(unittest.TestCase):
    """Vídeos curtos, com cortes e jeitos diferentes de apresentar (sem o comando de entonação na voz)."""

    CARRO = {"modelo": "TRACKER", "ano": "2024", "cambio": "AUTOMATICO", "km": "74000", "cor": "BRANCO", "preco": "R$ 91.990"}

    def test_aberturas_variam_e_sao_curtas(self):
        import conteudo as c
        falas = {c.abertura_falada(self.CARRO, v) for v in range(5)}
        self.assertEqual(len(falas), 5)
        for f in falas:
            self.assertLess(len(f), 80)
            self.assertIn("Tracker", f)

    def test_ritmo_varia_por_tipo_e_por_peca(self):
        import conteudo as c
        usados = {c.ritmo_para(t, s)[0] for t in c.TIPO_RITMOS for s in ("a", "b", "c", "d")}
        self.assertGreaterEqual(len(usados), 3)
        self.assertEqual(c.ritmo_para("oferta", "x"), c.ritmo_para("oferta", "x"))  # estável para a mesma peça

    def test_dinamizar_corta_fala_longa_sem_perder_a_fala(self):
        import edicao
        cenas = [{"id": "c1", "tipo": "take", "arquivo": "takes/a.mp4", "ini": 0, "dur": 5.0, "fala": "Olha esse Tracker.", "titulo": "T"},
                 {"id": "c2", "tipo": "take", "arquivo": "takes/b.mp4", "ini": 0, "dur": 1.5, "fala": "Chama!"}]
        pool = [{"arquivo": "takes/a.mp4", "dur": 6}, {"arquivo": "takes/b.mp4", "dur": 4}, {"arquivo": "takes/c.mp4", "dur": 5}]
        out = edicao.dinamizar(cenas, pool, (1.0, 1.6))
        self.assertGreaterEqual(len(out), 4)
        self.assertAlmostEqual(sum(x["dur"] for x in out), 6.5, delta=0.3)  # a soma fecha com a fala
        self.assertEqual([x["fala"] for x in out if x["fala"]], ["Olha esse Tracker.", "Chama!"])  # a fala fica só no 1º plano
        self.assertTrue(all(x["dur"] <= 1.8 for x in out if x["id"].startswith("c1")))
        self.assertEqual(len({x["arquivo"] for x in out}), 3)  # alterna takes
        self.assertTrue(all(x.get("efeito") == "nenhum" for x in out if x.get("corte")))

    def test_cena_dura_o_que_a_fala_dura(self):
        import edicao
        out = edicao.ajustar_duracoes([{"id": "c1", "dur": 3.4}], {"c1": 2.0})
        self.assertAlmostEqual(out[0]["dur"], 2.22, places=2)

    def test_voz_nunca_leva_o_comando_de_estilo_no_texto(self):
        import json as _j
        import ia
        enviados = []

        class Resp:
            def read(self):
                import base64
                return _j.dumps({"candidates": [{"content": {"parts": [{"inlineData": {"data": base64.b64encode(b"\x00\x01" * 24000).decode()}}]}}]}).encode()

        def falso(req, timeout=0):
            enviados.append(_j.loads(req.data))
            return Resp()

        import urllib.request
        original, ia_chave = urllib.request.urlopen, os.environ.get("GEMINI_API_KEY")
        urllib.request.urlopen, os.environ["GEMINI_API_KEY"] = falso, "x"
        try:
            ia.narrar("Olha esse Tracker.", "Puck", "Locutor de vinheta: voz grave e energia alta")
        finally:
            urllib.request.urlopen = original
            os.environ["GEMINI_API_KEY"] = ia_chave or ""
        self.assertEqual(enviados[0]["contents"][0]["parts"][0]["text"], "Olha esse Tracker.")

    def test_audio_longo_demais_para_a_frase_e_descartado(self):
        import ia
        self.assertGreater(ia._dur_wav(ia._wav(b"\x00\x01" * 24000 * 20)), 15)  # 20 s de áudio: para "Oi." seria descartado pela trava


class MotorDePerformance(unittest.TestCase):
    """O Studio aprende com as métricas reais da loja e só aceita ganchos de pesquisa que respeitam as regras da loja."""

    def test_ganchos_da_pesquisa_barram_preco_e_promessa_de_credito(self):
        import playbook
        ok = playbook.ganchos_validos([
            "Esse {mod} {ano} chegou e vale a olhada.",         # ok
            "{mod} {ano} por apenas R$ 50 mil.",                # preço
            "Financie o {mod} em 60x sem entrada.",             # parcela/entrada
            "Crédito aprovado para o {mod} {ano}, garantido.",  # promessa de crédito
            "Olha o {mod} com {placa}.",                        # campo desconhecido
            "Oi.",                                              # curto demais
        ])
        self.assertEqual(ok, ["Esse {mod} {ano} chegou e vale a olhada."])

    def test_pontuacao_valoriza_conversa_no_whatsapp(self):
        import playbook
        self.assertGreater(playbook.pontuacao({"views": 100, "conversas": 3}), playbook.pontuacao({"views": 400, "conversas": 0}))

    def test_so_aprende_com_amostra_minima(self):
        import playbook
        pecas = [{"ritmo": "relampago", "desempenho": {"views": 900}}, {"ritmo": "relampago", "desempenho": {"views": 1100}},
                 {"ritmo": "premium", "desempenho": {"views": 5000}}]  # premium só tem 1 peça: é ruído
        pesos = playbook.pesos_por_ritmo(pecas)
        self.assertEqual(list(pesos), ["relampago"])
        self.assertEqual(playbook.resumo(pecas)["medidas"], 3)
        self.assertGreater(playbook.resumo(pecas)["falta"], 0)

    def test_ritmo_repete_o_vencedor_na_maioria_e_ainda_explora(self):
        import conteudo as c
        pesos = {"vinheta": 100, "consultor": 9000}
        escolhas = [c.ritmo_para("vitrine", f"peca{i}", pesos)[0] for i in range(60)]
        self.assertGreater(escolhas.count("consultor"), 30)      # repete o que rendeu
        self.assertTrue(set(escolhas) - {"consultor"})           # mas continua testando outros

    def test_aberturas_novas_da_pesquisa(self):
        import conteudo as c
        carro = {"modelo": "TRACKER", "ano": "2024", "cambio": "AUTOMÁTICO", "km": "74000"}
        self.assertTrue(c.abertura_falada(carro, 5).startswith("POV"))
        self.assertNotIn("74", c.abertura_falada(carro, 6))  # sem km
        c.GANCHOS_EXTRAS[:] = ["Já viu um {mod} {cambio} assim?"]
        try:
            self.assertEqual(c.abertura_falada(carro, 100), "Já viu um Tracker automático assim?")
        finally:
            c.GANCHOS_EXTRAS[:] = []

    def test_desempenho_da_peca_e_resumo(self):
        cl = cliente()
        lst = studio.ler_json(studio.SUGESTOES, [])
        novas = [{"id": f"t{i}", "data": "2026-12-01", "formato": "story", "tipo": "oferta", "projeto": "p", "carro": "X", "status": "postado", "ritmo": "relampago"} for i in range(2)]
        studio.gravar_json(studio.SUGESTOES, lst + novas)
        try:
            r = cl.post("/api/sugestoes/t0/desempenho", json={"views": "1.200", "reacoes": 30, "conversas": 2})
            self.assertEqual(r.status_code, 200)
            cl.post("/api/sugestoes/t1/desempenho", json={"views": 800, "reacoes": 10, "conversas": 1})
            resumo = cl.get("/api/desempenho").get_json()
            self.assertEqual(resumo["ritmos"][0]["nome"], "relampago")
            self.assertEqual(resumo["ritmos"][0]["pecas"], 2)
            self.assertTrue(resumo["regras"])
        finally:
            studio.gravar_json(studio.SUGESTOES, [x for x in studio.ler_json(studio.SUGESTOES, []) if not x["id"].startswith("t") or len(x["id"]) > 3])


class TravaDeQualidade(unittest.TestCase):
    """Avaliador do roteiro (ideia do Studio antigo): nota + itens críticos que bloqueiam a geração."""

    CARRO = {"modelo": "TRACKER", "ano": "2024", "cambio": "AUTOMÁTICO", "km": "74000", "cor": "BRANCO", "preco": "R$ 91.990", "diferenciais": "Alarme\nAndroid Auto\nApple CarPlay"}
    MARCA = {"cta": "Chama no WhatsApp da TopCar", "telefone": "(81) 96000-2209"}
    TAKES = [{"arquivo": f"/x/{i}.mp4", "dur": 5, "analise": {"qualidade_geral": 5, "categoria": c}} for i, c in enumerate(["frente", "lateral", "painel", "traseira", "roda"])]

    def cenas(self, tipo, variante=0):
        import conteudo as c
        return [{"titulo": x.get("titulo", ""), "destaque": x.get("destaque", ""), "detalhe": x.get("detalhe", ""), "fala": x.get("fala", ""), "dur": x["dur"]}
                for x in c.construir_cenas(tipo, self.CARRO, self.MARCA, [], self.TAKES, (), "", variante)]

    def test_todos_os_formatos_passam_na_trava(self):
        import avaliador
        for tipo in ("oferta", "vitrine", "motivos", "detalhes", "ficha", "curiosidade", "movimento"):
            for v in range(8):
                av = avaliador.avaliar(self.cenas(tipo, v), tipo)
                self.assertFalse(av["bloqueia"], f"{tipo} v{v}: {[x['msg'] for x in av['checks'] if not x['ok']]}")

    def test_preco_na_abertura_e_promessa_de_credito_bloqueiam(self):
        import avaliador
        cs = self.cenas("oferta")
        cs[0]["fala"] = "Esse Tracker sai por noventa e um mil reais."
        self.assertTrue(avaliador.avaliar(cs, "oferta")["bloqueia"])
        cs = self.cenas("oferta")
        cs[2]["fala"] = "Crédito aprovado na hora, sem consulta."
        av = avaliador.avaliar(cs, "oferta")
        self.assertTrue(av["bloqueia"])
        self.assertTrue(any(not x["ok"] and "promessa" in x["nome"].lower() for x in av["checks"]))

    def test_cena_muda_e_sem_whatsapp_bloqueiam(self):
        import avaliador
        cs = self.cenas("vitrine")
        cs[2]["fala"] = ""
        self.assertTrue(avaliador.avaliar(cs, "vitrine")["bloqueia"])
        cs = self.cenas("vitrine")
        cs[-1].update(fala="Até a próxima!", titulo="", destaque="", detalhe="")
        self.assertTrue(avaliador.avaliar(cs, "vitrine")["bloqueia"])

    def test_dinamica_nao_exige_whatsapp_no_fim(self):
        import avaliador
        cs = [{"titulo": "Adivinhe", "destaque": "Que parte é?", "fala": "Que parte é essa? Vota aí!", "dur": 3.4},
              {"titulo": "Tracker", "fala": "Olha esse Tracker 2024.", "dur": 2.6}, {"titulo": "", "fala": "Na cor branca.", "dur": 2.4}]
        self.assertFalse(avaliador.avaliar(cs, "dinamica")["bloqueia"])

    def test_textos_de_tela_variam_entre_variantes(self):
        titulos = {tuple(x["titulo"] for x in self.cenas("oferta", v)) for v in range(8)}
        self.assertGreaterEqual(len(titulos), 4)

    def test_aberturas_cenas_e_duracao_do_story_rico(self):
        cs = self.cenas("oferta")
        self.assertGreaterEqual(len(cs), 6)
        self.assertGreaterEqual(sum(x["dur"] for x in cs), 16)

    def test_cor_concorda_com_o_genero(self):
        import conteudo as c
        self.assertEqual(c.cor_falada({"cor": "BRANCO"}), "branca")
        self.assertEqual(c.cor_falada({"cor": "PRATA"}), "prata")
        self.assertEqual(c.item_falado("Android Auto"), "Android Auto")
        self.assertEqual(c.item_falado("Ar digital"), "ar digital")


class VozEMovimento(unittest.TestCase):
    """Voz neural pt-BR com tempo das palavras, legenda animada, checagem do vídeo e classificação dos ganchos."""

    PALAVRAS = [["Olha", 0.09, 0.3], ["esse", 0.36, 0.5], ["Tracker", 0.54, 0.9], ["dois", 0.95, 1.2], ["mil", 1.25, 1.4], ["e", 1.45, 1.5], ["vinte", 1.55, 1.9]]

    def test_voz_edge_devolve_wav_e_tempo_das_palavras(self):
        from unittest import mock
        import voz
        antes = voz.MOTOR
        voz.MOTOR = "edge"
        try:
            async def falso(texto, cfg, rate, pitch):
                falso.args = (texto, cfg["voz"], rate, pitch)
                return b"mp3", self.PALAVRAS
            with mock.patch.object(voz, "_edge", falso), mock.patch.object(voz, "_mp3_para_wav", return_value=voz_falsa()):
                r = voz.falar("Olha *esse* Tracker", "vinheta", "preco", ajuste_ritmo=4)
        finally:
            voz.MOTOR = antes
        self.assertEqual(r["motor"], "edge")
        self.assertEqual(r["palavras"][2][0], "Tracker")
        self.assertEqual(r["wav"][:4], b"RIFF")
        texto, voz_nome, rate, pitch = falso.args
        self.assertNotIn("*", texto)
        self.assertEqual(voz_nome, "pt-BR-AntonioNeural")
        self.assertEqual(rate, 38 + 4 - 4)  # base do estilo + ritmo + papel "preço" (um pouco mais lento)
        self.assertEqual(pitch, 3 + 0)

    def test_voz_cai_para_o_gemini_se_a_edge_falhar(self):
        from unittest import mock
        import voz
        antes = voz.MOTOR
        voz.MOTOR = "edge"
        try:
            async def quebra(*a, **k):
                raise OSError("sem internet")
            with mock.patch.object(voz, "_edge", quebra), mock.patch.object(studio.ia, "narrar", return_value=voz_falsa()):
                r = voz.falar("Chama no WhatsApp!", "animado", "cta")
        finally:
            voz.MOTOR = antes
        self.assertEqual(r["motor"], "gemini")
        self.assertTrue(r["palavras"])  # tempos estimados

    def test_estimar_palavras_cabe_na_duracao(self):
        import voz
        ps = voz.estimar_palavras("Chama no WhatsApp da TopCar", 2.0)
        self.assertEqual(len(ps), 5)
        self.assertLessEqual(ps[-1][2], 2.0)
        self.assertTrue(all(ps[i][2] <= ps[i + 1][1] + 0.001 for i in range(4)))

    def test_legenda_agrupa_em_pedacos_curtos(self):
        import movimento
        pedacos = movimento._pedacos(self.PALAVRAS)
        self.assertGreaterEqual(len(pedacos), 2)
        self.assertTrue(all(len(pc) <= 3 for _, _, pc in pedacos))
        self.assertTrue(all(pedacos[i][1] <= pedacos[i + 1][0] for i in range(len(pedacos) - 1)))  # um pedaço some antes do próximo entrar

    def test_quadros_animados_mudam_e_tem_o_tamanho_certo(self):
        import movimento
        cena = {"titulo": "Quanto custa?", "destaque": "R$ 91.990", "detalhe": "Financiamento", "anim": "sobe", "palavras": self.PALAVRAS, "dur": 1.0}
        qs = list(movimento.quadros(cena, {}, None, 1.0))
        self.assertEqual(len(qs), movimento.FPS)
        self.assertTrue(all(len(q) == movimento.W * movimento.H * 4 for q in qs))
        self.assertNotEqual(qs[0], qs[10])   # entrada animada + contador + legenda
        self.assertNotEqual(qs[10], qs[25])  # a legenda troca de palavra

    def test_texto_fixo_nos_cortes_internos(self):
        import movimento
        cena = {"titulo": "Compra tranquila", "destaque": "Garantia de 90 dias", "anim": "nenhuma", "dur": 0.5}
        qs = list(movimento.quadros(cena, {}, None, 0.5))
        self.assertEqual(qs[0], qs[-1])  # sem animação e sem fala: quadro estável

    def test_todos_os_desenhos_de_texto_renderizam_e_diferem(self):
        import movimento
        cena = {"titulo": "Quanto custa?", "destaque": "R$ 91.990", "detalhe": "Automático · 74.000 km · Branco", "anim": "sobe", "dur": 1.0}
        quadro = {}
        for lay in movimento.LAYOUTS + ("mini",):
            qs = list(movimento.quadros({**cena, "layout": lay}, {}, None, 1.0))
            self.assertEqual(len(qs), movimento.FPS)
            quadro[lay] = qs[-1]
        self.assertEqual(len(set(quadro.values())), len(quadro))  # cada desenho é visualmente diferente
        cta = list(movimento.quadros({"titulo": "Chama no WhatsApp da TopCar", "detalhe": "(81) 96000-2209", "anim": "pop", "dur": 1.0}, {}, None, 1.0))
        self.assertNotEqual(cta[20], cta[29])  # o botão do WhatsApp pulsa

    def test_visao_escolhe_trechos_nitidos_e_o_corte_usa(self):
        import tempfile, numpy as np, cv2, visao, edicao
        self.assertTrue(visao.disponivel())
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d) / "v.mp4"
            w = cv2.VideoWriter(str(arq), cv2.VideoWriter_fourcc(*"mp4v"), 10, (160, 90))
            rng = np.random.default_rng(1)
            for k in range(60):  # 0-3 s: quadro liso e escuro (ruim) · 3-6 s: textura nítida e bem exposta (boa)
                q = np.full((90, 160, 3), 12, np.uint8) if k < 30 else rng.integers(60, 200, (90, 160, 3), dtype=np.uint8)
                w.write(q)
            w.release()
            ini = visao.melhores_inicios(arq, 1.5, 2)
            self.assertTrue(ini and ini[0] >= 2.6, ini)
            pool = [{"arquivo": "a.mp4", "dur": 6, "inicios": [4.0]}, {"arquivo": "b.mp4", "dur": 6, "inicios": [3.5]}]
            out = edicao.dinamizar([{"id": "c1", "tipo": "take", "arquivo": "a.mp4", "ini": 0, "dur": 5.0, "fala": "Oi."}], pool, (1.0, 1.6))
            self.assertTrue(all(x["ini"] in (3.5, 4.0) for x in out if x.get("corte")))

    def test_quilometragem_nunca_aparece_nem_e_falada(self):
        import re as _re
        import conteudo as c
        import avaliador
        carro = {"marca": "Chevrolet", "modelo": "Tracker", "ano": "2024", "preco": "91.990", "km": "74000", "cor": "Branco", "cambio": "Automático", "opcionais": ["Alarme", "Android Auto"]}
        takes = [{"arquivo": "a.mp4", "dur": 5, "analise": {"categoria": "frente"}}] * 3
        for tipo in ("oferta", "vitrine", "motivos", "detalhes", "ficha", "curiosidade", "movimento"):
            for v in range(14):
                cenas = c.construir_cenas(tipo, carro, {}, [], takes, variante=v)
                texto = " ".join(str(x.get(k) or "") for x in cenas for k in ("titulo", "destaque", "detalhe", "fala"))
                self.assertIsNone(_re.search(r"\bkm\b|quil[ôo]metr|rodados|74\.?000", texto, _re.I), (tipo, v, texto))
        ruim = [{"titulo": "T", "fala": "Só 74 mil km rodados."}] * 5
        self.assertTrue(avaliador.avaliar(ruim, "oferta")["bloqueia"])

    def test_pronuncia_em_portugues_e_legenda_com_grafia_original(self):
        import voz
        falado, grupos = voz.pronuncia("Tem Android Auto e WhatsApp, Tracker!")
        self.assertIn("WhatsApp", falado)  # a voz lê melhor a grafia original (testado ouvindo)
        self.assertNotIn("Tracker", falado)
        self.assertIn("Tópi Cár", voz.pronuncia("Vem pra TopCar.")[0])
        palavras = [[w, i * 0.3, i * 0.3 + 0.25] for i, w in enumerate(falado.replace(",", "").replace("!", "").split())]
        volta = voz.alinhar_legenda("Tem Android Auto e WhatsApp, Tracker!", palavras, grupos)
        self.assertEqual([x[0] for x in volta], ["Tem", "Android", "Auto", "e", "WhatsApp", "Tracker"])
        self.assertNotIn("Multilingual", str(voz.ESTILOS))

    def test_coletores_leem_numeros_e_montam_exemplos(self):
        import json as _j
        import tempfile
        import coletores
        self.assertEqual(coletores._numero("1,2 mi de visualizações"), 1200000)
        self.assertEqual(coletores._numero("34 mil visualizações"), 34000)
        self.assertEqual(coletores._numero("5.230 visualizações"), 5230)
        self.assertEqual(coletores._numero("141 visualizações"), 141)
        self.assertEqual(coletores._segundos("1:05"), 65)
        antigo = coletores.ARQUIVO
        try:
            with tempfile.TemporaryDirectory() as d:
                coletores.ARQUIVO = Path(d) / "m.json"
                coletores.ARQUIVO.write_text(_j.dumps({"youtube": {"x": [{"titulo": "Gancho A", "views": 900, "dur": 20}, {"titulo": "Gancho B", "views": 5000, "dur": 30}]},
                                                       "meta": {"x": [{"texto": "Oferta tal", "desde": "1 de mai de 2026"}]}}), encoding="utf-8")
                txt = coletores.exemplos_para_pesquisa()
                self.assertLess(txt.index("Gancho B"), txt.index("Gancho A"))  # o mais visto vem primeiro
                self.assertIn("no ar desde 1 de mai de 2026", txt)
        finally:
            coletores.ARQUIVO = antigo

    def test_cortes_seguintes_nao_repetem_o_cartao(self):
        import edicao
        cenas = [{"id": "c1", "tipo": "take", "arquivo": "a.mp4", "ini": 0, "dur": 5.0, "fala": "Oi.", "titulo": "T", "destaque": "R$ 90.000"},
                 {"id": "c2", "tipo": "take", "arquivo": "a.mp4", "ini": 0, "dur": 5.0, "fala": "Oi.", "titulo": "Y"}]
        out = edicao.dinamizar(cenas, [{"arquivo": "a.mp4", "dur": 6}, {"arquivo": "b.mp4", "dur": 6}], (1.0, 1.6))
        c1 = [x for x in out if x["id"].startswith("c1")]
        self.assertTrue(all(x.get("layout") == "mini" for x in c1[1:]))      # preço continua, só como etiqueta pequena
        c2 = [x for x in out if x["id"].startswith("c2")]
        self.assertTrue(all(x.get("sem_bloco") for x in c2[1:]))             # sem destaque: o texto não volta
        self.assertGreaterEqual(len({x["zoom"] for x in out}), 3)            # câmera: aproxima, soco e afasta

    def test_camera_em_movimento_renderiza_nos_tres_modos(self):
        import movimento
        import produtor
        for z in ("in", "out", "punch"):
            self.assertTrue(movimento._movimento_camera({"zoom": z}, 2).startswith(",perspective="))  # subpixel: não estica nem treme
        self.assertEqual(movimento._movimento_camera({}, 2), "")

    def test_titulos_de_tela_nao_se_repetem_no_mesmo_video(self):
        import conteudo as c
        carro = {"marca": "Chevrolet", "modelo": "Tracker", "ano": "2024", "preco": 91990, "km": 74000, "cor": "Branco", "cambio": "Automático", "opcionais": ["Alarme", "Android Auto"]}
        for v in range(8):
            cenas = c.construir_cenas("motivos", carro, {}, [], [{"arquivo": "a.mp4", "dur": 5, "analise": {"categoria": "frente"}}] * 3, variante=v)
            titulos = [x["titulo"] for x in cenas if x.get("titulo")]
            self.assertEqual(len(titulos), len(set(titulos)), titulos)

    def test_checagem_do_video_pronto(self):
        import tempfile
        import qualidade
        import subprocess
        with tempfile.TemporaryDirectory() as t:
            mp4 = Path(t) / "v.mp4"
            subprocess.run([qualidade.FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:d=1:r=30",
                            "-f", "lavfi", "-i", "sine=frequency=300:duration=1", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(mp4)], check=True)
            r = qualidade.checar_video(mp4, 1.0)
        por_nome = {}
        for x in r:
            por_nome.setdefault(x["nome"].split(" ")[0], x)  # o 1º item de cada tipo (há dois que começam com "Duração")
        self.assertTrue(por_nome["Formato"]["ok"])
        self.assertTrue(por_nome["Tem"]["ok"])
        self.assertFalse(por_nome["Duração"]["ok"])  # 1 s é curto demais para um Story

    def test_classifica_ganchos_e_faixas(self):
        import playbook
        casos = {"Você já viu um Tracker assim?": "pergunta", "POV: você achou o Tracker.": "pov", "Calma: esse Tracker só tem 74 mil.": "contraste",
                 "Acabou de chegar: Tracker 2024.": "novidade", "Três coisas pra saber desse Tracker.": "lista", "Antes de decidir, olha esse Tracker.": "convite",
                 "Olha esse Tracker 2024, 74 mil quilômetros.": "dado"}
        for fala, tipo in casos.items():
            self.assertEqual(playbook.classificar_gancho(fala), tipo, fala)
        self.assertEqual(playbook.faixa_duracao(12), "até 15 s")
        self.assertEqual(playbook.faixa_duracao(24), "23 a 30 s")

    def test_ranking_por_gancho_e_duracao(self):
        import playbook
        pecas = [{"gancho_tipo": "pergunta", "dur": 20, "tipo": "oferta", "ritmo": "vinheta", "desempenho": {"views": 1000, "conversas": 3}},
                 {"gancho_tipo": "dado", "dur": 28, "tipo": "oferta", "ritmo": "vinheta", "desempenho": {"views": 1000}}]
        r = playbook.resumo(pecas)
        self.assertEqual(r["ganchos"][0]["nome"], "pergunta")
        self.assertEqual({x["nome"] for x in r["duracoes"]}, {"16 a 22 s", "23 a 30 s"})

    def test_ritmo_escolhe_o_gancho_que_rende(self):
        import conteudo as c
        escolhas = [c.ritmo_para("oferta", f"p{i}", None, {"pergunta": 9000, "dado": 10})[2] for i in range(80)]
        tipos = [c.tipo_do_gancho(v) for v in escolhas]
        self.assertGreater(tipos.count("pergunta"), 15)

    def test_gravar_json_aguenta_threads_simultaneas(self):
        import tempfile
        import threading
        erros = []
        with tempfile.TemporaryDirectory() as t:
            arq = Path(t) / "dados.json"

            def escrever(i):
                try:
                    for k in range(25):
                        studio.gravar_json(arq, {"i": i, "k": k})
                        studio.ler_json(arq, {})
                except Exception as e:  # noqa: BLE001
                    erros.append(repr(e))
            ths = [threading.Thread(target=escrever, args=(i,)) for i in range(8)]
            [x.start() for x in ths]
            [x.join() for x in ths]
            self.assertEqual(erros, [])
            self.assertEqual(list(Path(t).glob("*.tmp")), [])  # nenhum temporário sobra

    def test_quatorze_aberturas_diferentes(self):
        import conteudo as c
        carro = {"modelo": "TRACKER", "ano": "2024", "cambio": "AUTOMÁTICO", "km": "74000"}
        self.assertEqual(len({c.abertura_falada(carro, v) for v in range(14)}), 14)


class Direcionamentos(unittest.TestCase):
    """Todo Story segue a espinha de venda; o direcionamento escolhe o destaque e a dinâmica é uma camada por cima."""
    CARRO = MotorDeConteudo.CARRO
    MARCA = MotorDeConteudo.MARCA

    def montar(self, sub, tipo="oferta"):
        import conteudo as c
        return c.construir_cenas(tipo, self.CARRO, self.MARCA, [], MotorDeConteudo.takes_falsos(self), (), sub)

    def test_so_oferece_o_que_a_ficha_sustenta(self):
        import conteudo as c
        chaves = [d["chave"] for d in c.direcoes_do_carro(self.CARRO, self.MARCA)]
        self.assertIn("tecnologia", chaves)
        self.assertNotIn("visual", chaves)   # este carro não tem rodas de liga, LED nem teto

    def test_direcionamento_muda_a_ordem_dos_itens(self):
        itens = [x.get("destaque") for x in self.montar("seguranca")]
        self.assertIn("Câmera de ré", itens)

    def test_toda_dinamica_mantem_a_venda(self):
        import conteudo as c
        for direcao in c.DIRECOES:
            for din in ("",) + tuple(c.DINAMICAS):
                cenas = self.montar(f"{direcao}+{din}" if din else direcao)
                self.assertIn("WhatsApp", cenas[-1]["destaque"], (direcao, din))
                self.assertNotIn("R$", " ".join(str(v) for v in cenas[0].values() if isinstance(v, str)), (direcao, din))
                tudo = " ".join(str(x.get("destaque", "")) for x in cenas)
                real = c.partes_do_roteiro("oferta", f"{direcao}+{din}")[1]
                self.assertEqual("R$ 69.900" in tudo, real != "preco", (direcao, din))

    def test_peca_criada_pela_tela_leva_adesivo_nome_e_ideia(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        opcoes = c.get(f"/api/projetos/{pid}/direcoes").get_json()
        self.assertEqual(opcoes["direcoes"][0]["chave"], "completo")
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "sub": "completo+preco", "ideia": "clima de praia", "aprovar": False}).get_json()
        self.assertEqual(s["sticker"]["tipo"], "Quiz")
        self.assertEqual(s["ideia"], "clima de praia")
        self.assertTrue(s["titulo"].startswith("Venda completa com quiz:"), s["titulo"])
        self.assertNotIn("💰", s["legenda"])   # quem pergunta o preço não entrega a resposta

    def test_pergunta_fica_na_tela_como_escrita(self):
        import fala_tela
        cenas = self.montar("completo+item")
        q = next(x for x in cenas if x.get("pergunta"))
        self.assertEqual(fala_tela.aplicar(q, 3, 8)["destaque"], q["destaque"])


class TextoAprovadoRitmoCapaResultado(unittest.TestCase):
    def test_o_texto_aprovado_e_o_texto_do_video(self):
        pid = novo_carro()
        com_takes(pid, 3)
        c = cliente()
        s = c.post(f"/api/projetos/{pid}/peca", json={"tipo": "oferta", "sub": "completo", "aprovar": False}).get_json()
        r = c.post(f"/api/sugestoes/{s['id']}/textos", json={"abertura": "Olha esse carro de perto!", "chamada": "Chama a gente no WhatsApp!"})
        self.assertEqual(r.status_code, 200)
        previa = c.get(f"/api/sugestoes/{s['id']}/previa").get_json()
        self.assertEqual(previa["abertura"], "Olha esse carro de perto!")
        e = studio.nova_edicao(pid, "oferta", "completo", s["id"])
        self.assertEqual([x["fala"] for x in e["cenas"]], [x["fala"] for x in previa["cenas"]])

    def test_cortes_caem_na_batida_sem_cortar_a_fala(self):
        import numpy as np
        import batida
        sinal = np.zeros(batida.TAXA * 20, dtype=np.float32)
        for k in range(39):   # 120 batidas por minuto
            i = int(k * 0.5 * batida.TAXA)
            sinal[i:i + 400] = np.random.default_rng(k).uniform(-1, 1, 400)
        periodo, fase = batida.grade_do_sinal(sinal)
        self.assertAlmostEqual(periodo, 0.5, delta=0.005)
        self.assertLess(min(fase, periodo - fase), 0.06)
        cenas = [{"dur": 3.13}, {"dur": 1.9}, {"dur": 1.7, "corte": True, "palavras": [["oi", 0.1, 0.3]]}, {"dur": 2.2}]
        novas = batida.encaixar(cenas, (0.5, 0.0))
        fim = 0.0
        for i, x in enumerate(novas):
            fim += x["dur"]
            self.assertAlmostEqual(fim / 0.25, round(fim / 0.25), delta=0.15, msg=f"cena {i}")
        self.assertGreaterEqual(novas[0]["dur"], 3.09)
        self.assertGreaterEqual(novas[1]["dur"] + novas[2]["dur"], 3.56)   # a fala do bloco cabe
        self.assertEqual(batida.encaixar(cenas, None), cenas)

    def test_capa_padrao_da_loja(self):
        import tempfile
        from PIL import Image
        import capa
        with tempfile.TemporaryDirectory() as d:
            foto = Path(d) / "f.jpg"
            Image.new("RGB", (1280, 720), (200, 200, 200)).save(foto)
            saida = capa.desenhar(foto, {"marca": "VW", "modelo": "T-CROSS", "ano": "2020"}, {"cidade": "Olinda"}, None, Path(d) / "capa.jpg")
            self.assertEqual(Image.open(saida).size, (1080, 1920))

    def test_o_que_mais_rende_so_decide_com_dados_comparaveis(self):
        import playbook
        def p(sub, conversas):
            return {"tipo": "oferta", "sub": sub, "desempenho": {"views": 100, "conversas": conversas}}
        self.assertEqual(playbook.melhor_direcao([p("tecnologia", 5), p("tecnologia", 4)]), "")
        pecas = [p("tecnologia", 5), p("tecnologia", 4), p("completo+preco", 1), p("completo", 0)]
        self.assertEqual(playbook.melhor_direcao(pecas), "tecnologia")
        self.assertEqual(playbook.por_direcao(pecas)["completo"]["pecas"], 2)


class FalaNaTela(unittest.TestCase):
    """O que é dito entra na tela e escolhe a imagem."""

    def cena(self, fala, **k):
        return dict({"id": "c2", "tipo": "take", "fala": fala, "titulo": "E ainda", "destaque": "", "detalhe": "", "dur": 5.0, "arquivo": "a.mp4"}, **k)

    def test_item_e_condicao_acrescentados_na_fala_aparecem(self):
        import fala_tela as ft
        c = ft.aplicar(self.cena("Olha só: câmera de ré e sensor de estacionamento", destaque="Câmera de ré"), 2, 8)
        self.assertEqual(c["detalhe"], "Câmera de ré · Sensor de estacionamento")
        p = ft.aplicar(self.cena("Sai por noventa mil. Financiamos em ate 60 meses", destaque="R$ 92.990"), 6, 8)
        self.assertEqual((p["destaque"], p["detalhe"]), ("R$ 92.990", "Financiamento em até 60x"))
        g = ft.aplicar(self.cena("Vistoria cautelar aprovado e com garantia de 90 dias"), 5, 8)
        self.assertEqual(g["detalhe"], "Vistoria cautelar aprovada · Garantia de 90 dias")
        self.assertEqual(ft.acentuar("direcao eletrica em ate 60 meses"), "direção elétrica em até 60 meses")

    def test_texto_manual_e_aviso_de_item_fora_da_ficha(self):
        import fala_tela as ft
        manual = self.cena("Tem teto solar", destaque="Meu texto", tela_manual=True)
        self.assertEqual(ft.aplicar(manual, 2, 8), manual)
        self.assertTrue(ft.avisos(self.cena("ar digital e direcao eletrica"), "Ar condicionado Digital"))
        self.assertFalse(ft.avisos(self.cena("bancos de couro"), "Bancos de Couro"))

    def test_imagem_segue_cada_item_e_respeita_o_take_escolhido(self):
        import casamento
        seg = lambda d: {"segmentos": [{"inicio": 0, "fim": 6, "descricao": d, "nota": 7}]}  # noqa: E731
        takes = [{"arquivo": "banco.mp4", "dur": 6, "analise": seg("bancos de couro do motorista")}, {"arquivo": "tras.mp4", "dur": 6, "analise": seg("traseira com lanterna")},
                 {"arquivo": "frente.mp4", "dur": 6, "analise": seg("dianteira do carro")}]
        abre = self.cena("Olha esse carro", id="c1", dur=2.0)
        meio = self.cena("Tem bancos de couro bem cuidados e também sensor de estacionamento", dur=5.0)
        planos = casamento.montar([abre, meio], takes)
        self.assertEqual([p["arquivo"] for p in planos[1:]], ["banco.mp4", "tras.mp4"])
        fixo = casamento.montar([abre, dict(meio, take_fixo=True, arquivo="frente.mp4")], takes)
        self.assertEqual([p["arquivo"] for p in fixo[1:]], ["frente.mp4"])



class ViasDePagamento(unittest.TestCase):
    MARCA = {"cta": "Chama no WhatsApp", "whatsapp": "81960002209",
             "condicoes_loja": ["Financiamento em até 60x", "Entrada no cartão em até 21x", "Aceitamos carro ou moto na troca", "Carros revisados"]}
    CARRO = {"marca": "VOLKSWAGEN", "modelo": "T-CROSS", "ano": "2020", "preco": "92.990", "cor": "BRANCO", "cambio": "AUTOMATICO",
             "diferenciais": "Central multimídia\nBancos de couro\nCâmera de ré"}
    TAKES = [{"arquivo": f"t{i}.mp4", "dur": 6, "analise": {"categoria": c}} for i, c in enumerate(("frente", "lateral", "painel", "bancos", "traseira", "roda"))]

    def cenas(self, sub, variante=0):
        import conteudo as c
        return c.construir_cenas("oferta", self.CARRO, self.MARCA, [], self.TAKES, (), sub, variante)

    @staticmethod
    def vias_citadas(cenas):
        texto = " ".join(f"{x.get('fala', '')} {x.get('destaque', '')} {x.get('detalhe', '')}" for x in cenas).lower()
        return {v for v, termo in (("financia", "financ"), ("entrada", "cart"), ("troca", "troca")) if termo in texto}

    def test_cada_video_fala_de_uma_via_so_e_elas_se_revezam(self):
        vistas = set()
        for variante in range(30):
            citadas = self.vias_citadas(self.cenas("completo", variante))
            self.assertEqual(len(citadas), 1, citadas)
            vistas |= citadas
        self.assertEqual(vistas, {"financia", "entrada", "troca"})

    def test_via_escolhida_como_dinamica(self):
        import conteudo as c
        for via, trecho in (("troca", "carro ou moto"), ("entrada", "21 vezes"), ("financia", "60 meses")):
            cenas = self.cenas(f"completo+{via}", 3)
            self.assertEqual(self.vias_citadas(cenas), {via})
            self.assertIn(trecho, " ".join(x.get("fala", "") for x in cenas).lower())
            legenda = c.legenda("oferta", self.CARRO, self.MARCA, (), f"completo+{via}", 3)
            self.assertIn(c.vias_da_loja(self.MARCA)[via], legenda)

    def test_via_nao_cadastrada_nao_e_inventada(self):
        import conteudo as c
        marca = {**self.MARCA, "condicoes_loja": ["Financiamento em até 60x"]}
        self.assertEqual(c.dinamica(self.CARRO, marca, "troca")["sub"], "voce_ficaria")


class LegendaGrafiaOriginal(unittest.TestCase):
    def test_legenda_nunca_mostra_a_grafia_de_pronuncia(self):
        import voz
        original = "Para tudo: T-Cross 2020 na TopCar."
        falado, grupos = voz.pronuncia(original)
        iguais = [[w, i * 0.5, i * 0.5 + 0.4] for i, w in enumerate(falado.replace(":", "").replace(".", "").split())]
        juntas = [["Para", 0, .4], ["tudo", .5, .9], ["Tê crós", 1, 1.9], ["2020", 2, 2.9], ["na", 3, 3.2], ["Tópi", 3.3, 3.6], ["Cár", 3.7, 4]]
        sem_uma = [x for x in juntas if x[0] != "na"]
        for palavras in (iguais, juntas, sem_uma):
            r = voz.alinhar_legenda(original, palavras, grupos)
            self.assertEqual([x[0] for x in r], ["Para", "tudo", "T-Cross", "2020", "na", "TopCar"])
            self.assertTrue(all(a[1] <= a[2] <= b[1] + 0.001 for a, b in zip(r, r[1:])), r)

if __name__ == "__main__":
    unittest.main()
