"""Testes da Mesa de trabalho e do motor HTML (rodar de dentro da pasta studio):  ../.venv/Scripts/python -m unittest test_mesa -v

Os testes que precisam do Chromium (render de verdade, teste de modelos) são pulados se o Playwright/Chromium não estiver instalado.
"""
import json
import os
import time
import unittest
from unittest import mock

import test_studio as base  # prepara a pasta de dados temporária e o app (mesmo ambiente dos testes do Studio)

studio = base.studio
import mesa  # noqa: E402
import motor_html as mh  # noqa: E402

TEM_CHROMIUM = mh.disponivel()[0]


class MotorHtml(unittest.TestCase):
    def test_modelos_da_casa_carregam_e_passam_na_validacao(self):
        casa = [m for m in mh.todos(com_codigo=True) if m["origem"] == "casa"]
        self.assertGreaterEqual(len(casa), 9)
        self.assertEqual({m["papel"] for m in casa}, set(mh.PAPEIS))
        for m in casa:
            self.assertEqual(mh.validar_codigo(m["css"], m["js"]), [], m["id"])
            self.assertTrue(m.get("exemplo"), m["id"])

    def test_validacao_barra_codigo_que_quebra_o_tempo_ou_acessa_a_rede(self):
        ok_js = 'Motor.modelo("x", function (raiz, p, M) { raiz.appendChild(M.h("div", {}, p.item)); });'
        self.assertEqual(mh.validar_codigo(".a{color:red}", ok_js), [])
        for ruim in ("setTimeout(f, 10);", "fetch('https://x.com');", "var t = Date.now();", "window.parent.document.body;", "document.cookie"):
            self.assertTrue(mh.validar_codigo("", ok_js + ruim), ruim)
        self.assertTrue(mh.validar_codigo(".a{transition: all 1s}", ok_js))
        self.assertTrue(mh.validar_codigo(".a{background:url(https://x.com/a.png)}", ok_js))
        self.assertTrue(mh.validar_codigo("", "console.log(1)"))  # não registra o modelo

    def test_documento_roda_sem_rede_e_escapa_os_textos(self):
        m = mh.obter("item_card")
        doc = mh.documento(m, {"item": "</script><b>oi</b>"}, {"modo": "render", "dur": 3})
        self.assertIn("Content-Security-Policy", doc)
        self.assertIn("default-src 'none'", doc)
        self.assertNotIn("</script><b>", doc)
        self.assertIn("Barlow Condensed", doc)

    def test_campos_sao_cortados_no_tamanho_do_papel(self):
        p = mh.limpar_props("item", {"item": "x" * 80, "beneficio": "ok", "hack": "nao", "cor": "#ff0000", "indice": "2"})
        self.assertEqual(len(p["item"]), 28)
        self.assertNotIn("hack", p)
        self.assertEqual(p["indice"], 2)
        self.assertEqual(p["cor"], "#ff0000")
        p = mh.limpar_props("lista", {"itens": ["a", "b", "c", "d", "e", ""]})
        self.assertEqual(p["itens"], ["a", "b", "c", "d"])
        self.assertEqual(mh.limpar_props("cta", {"numero": "(81) 96000-2209"})["numero"], "(81) 96000-2209")  # WhatsApp é texto
        self.assertEqual(mh.limpar_props("preco", {"numero": "104.900"})["numero"], 104900)  # o do preço vira contador

    @unittest.skipUnless(TEM_CHROMIUM, "sem Chromium do Playwright")
    def test_modelos_rodam_no_chromium_dentro_das_zonas_e_quadros_iguais_nao_sao_refotografados(self):
        with mh.Palco() as palco:
            for m in mh.todos(com_codigo=True):
                r = mh.testar(m, None, {}, None, palco=palco)
                self.assertTrue(r["ok"], (m["id"], r["problemas"]))
                self.assertTrue(r["png"].startswith(b"\x89PNG"))
            m = mh.obter("selo_carimbo")
            palco.carregar(mh.documento(m, mh.limpar_props("prova", m["exemplo"]), {"modo": "render", "dur": 3.0}))
            antes = palco.fotos
            n = sum(1 for _ in palco.quadros(0, 3.0))
            self.assertEqual(n, 90)
            self.assertLess(palco.fotos - antes, 60)  # depois da entrada a tela fica parada: não fotografa de novo

    @unittest.skipUnless(TEM_CHROMIUM, "sem Chromium do Playwright")
    def test_texto_fora_da_zona_segura_e_apontado(self):
        m = {**mh.obter("item_card"), "id": "teste_zona"}
        m["js"] = m["js"].replace('Motor.modelo("item_card"', 'Motor.modelo("teste_zona"')
        m["css"] += ".ic{bottom:20px !important}"
        r = mh.testar(m, None, {}, None)
        self.assertFalse(r["ok"])
        self.assertTrue(any("base que o Instagram cobre" in p for p in r["problemas"]), r["problemas"])


class Diretor(unittest.TestCase):
    CARRO = {"marca": "VOLKSWAGEN", "modelo": "T-CROSS", "ano": "2021", "cambio": "Automático", "cor": "Branco"}
    MARCA = {"whatsapp": "81960002209", "instagram": "@topcar"}

    def test_papel_de_cada_cena(self):
        cenas = [{"titulo": "Volkswagen T-Cross 2021", "detalhe": "Automático", "fala": "T-Cross 2021."},
                 {"titulo": "Por dentro", "destaque": "Central multimídia", "fala": "Olha por dentro."},
                 {"titulo": "Compra tranquila", "destaque": "Vistoria cautelar", "fala": "Vistoria cautelar aprovada."},
                 {"titulo": "Esse é o preço", "destaque": "R$ 104.900", "detalhe": "Aceitamos carro ou moto na troca", "fala": "Sai por cento e quatro mil."},
                 {"titulo": "Facilita", "destaque": "Financiamento em até 60x", "fala": "Financia em até 60 vezes."},
                 {"destaque": "Chama no WhatsApp da TopCar", "detalhe": "(81) 96000-2209", "fala": "Chama no WhatsApp!"}]
        papeis = [mesa.papel_da_cena(c, i, len(cenas), self.CARRO) for i, c in enumerate(cenas)]
        self.assertEqual(papeis, ["ficha", "item", "prova", "preco", "condicao", "cta"])

    def test_campos_preenchidos_sem_cor_nem_km(self):
        ficha = mesa.props_da_cena("ficha", {"titulo": "VW T-Cross", "detalhe": "Branco"}, self.CARRO, self.MARCA, {})
        self.assertEqual((ficha["modelo"], ficha["ano"]), ("T-Cross", "2021"))
        self.assertNotIn("Branco", ficha["chips"])
        preco = mesa.props_da_cena("preco", {"titulo": "Esse é o preço", "destaque": "R$ R$ 104.900"}, self.CARRO, self.MARCA, {})
        self.assertEqual((preco["valor"], preco["numero"]), ("R$ 104.900", "104900"))
        cta = mesa.props_da_cena("cta", {"destaque": "Chama no WhatsApp"}, self.CARRO, self.MARCA, {})
        self.assertEqual(cta["numero"], "(81) 96000-2209")
        item = mesa.props_da_cena("item", {"destaque": "Câmera de ré"}, self.CARRO, self.MARCA, {"item_atual": 1, "itens": 2})
        self.assertEqual((item["icone"], item["indice"], item["total"]), ("camera", 1, 2))
        g = mesa.props_da_cena("gancho", {"destaque": "Esse SUV automático chegou agora na loja"}, self.CARRO, self.MARCA, {})
        self.assertTrue(g["linha1"] and g["linha2"])

    def test_rodizio_nao_repete_o_modelo_da_cena_anterior(self):
        papel, m1 = mesa.escolher_modelo("gancho", None, 0)
        self.assertEqual(papel, "gancho")
        _, m2 = mesa.escolher_modelo("gancho", m1["id"], 0)
        self.assertNotEqual(m1["id"], m2["id"])
        papel, m = mesa.escolher_modelo("condicao", None, 3)
        self.assertEqual(m["papel"], papel)


class Trabalho(unittest.TestCase):
    def setUp(self):
        p1 = mock.patch.object(studio.ia, "narrar", return_value=base.voz_falsa())
        p2 = mock.patch.dict(os.environ, {"ABORDAGEM_IA": "0", "VOZ_VINHETA": "0"})
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def _rodar(self, **kw):
        pid = base.novo_carro()
        base.com_takes(pid, 3)
        tr = mesa.criar(pid, kw.pop("formato", "story"), kw.pop("objetivo", "vender"), kw.pop("nota", ""), {"leads_30d": 0})
        mesa.executar(tr["id"])
        return pid, mesa.ler(tr["id"])

    def test_do_pedido_ao_video_aprovado_na_esteira(self):
        pid, tr = self._rodar(formato="reels")
        self.assertEqual(tr["status"], "aguardando você", [(p["agente"], p.get("resumo")) for p in tr["passos"]])
        self.assertTrue(all(p["status"] == "feito" for p in tr["passos"]))
        self.assertEqual(tr["brief"]["tipo"], "oferta")
        self.assertTrue(tr["arte"] and all(a["modelo"] for a in tr["arte"]))
        papeis = [a["papel"] for a in tr["arte"]]
        self.assertEqual(papeis[-1], "cta")
        self.assertNotEqual(papeis[0], "preco")
        arq = studio.RENDERS / tr["edicao"] / "video.mp4"
        self.assertTrue(arq.exists())
        motor = tr["video"]["motor"]
        if TEM_CHROMIUM:
            self.assertGreater(motor["html"], 0, motor)
            self.assertEqual(motor["html_falhas"], [])
        # suas decisões: aprova e vira peça pronta na esteira (postar continua com você)
        sid = mesa.aprovar(tr["id"])
        s = next(x for x in studio.ler_json(studio.SUGESTOES, []) if x["id"] == sid)
        self.assertEqual((s["status"], s["formato"], s["mesa"]), ("pronto", "reels", tr["id"]))
        self.assertTrue(s["arquivo"].endswith("/video.mp4"))
        self.assertEqual(mesa.ler(tr["id"])["status"], "aprovado")
        with self.assertRaises(mesa.ErroAgente):
            mesa.refazer(tr["id"], "editor")

    def test_editar_cena_ao_vivo_fica_fixo_e_o_editor_renderiza_de_novo(self):
        _pid, tr = self._rodar()
        cena = tr["arte"][1]
        mesa.editar_cena(tr["id"], cena["cena"], "item_card", {"item": "Teto solar", "beneficio": "Luz natural", "icone": "estrela"})
        t = mesa.ler(tr["id"])
        self.assertEqual(t["arte_fixa"][cena["cena"]]["props"]["item"], "Teto solar")
        e = studio.ler_edicao(t["edicao"])
        self.assertEqual(next(c for c in e["cenas"] if c["id"] == cena["cena"])["html"]["modelo"], "item_card")
        with mock.patch.object(mesa.fila, "put") as por:
            mesa.refazer(tr["id"], "editor", "pode renderizar")
        por.assert_called_once()
        mesa.executar(tr["id"], "editor")
        t = mesa.ler(tr["id"])
        self.assertEqual(t["status"], "aguardando você")
        self.assertEqual(passo(t, "copywriter")["status"], "feito")  # o texto não foi refeito

    def test_revisor_devolve_ao_copywriter_e_para_depois_das_rodadas(self):
        bloqueio = {"nota": 40, "bloqueia": True, "checks": [{"nome": "x", "ok": False, "msg": "Preço na abertura.", "peso": 3, "critico": True}]}
        pid = base.novo_carro()
        base.com_takes(pid, 3)
        tr = mesa.criar(pid, "story", "vender")
        editor = mock.Mock(return_value={})
        with mock.patch("avaliador.avaliar", return_value=bloqueio), mock.patch.dict(mesa.FUNCOES, {"editor": editor}):
            mesa.executar(tr["id"])
        t = mesa.ler(tr["id"])
        self.assertEqual(t["status"], "precisa de você")
        self.assertEqual(t["rodada"], mesa.MAX_RODADAS)
        self.assertEqual(len([n for n in t["notas"] if n["para"] == "copywriter"]), mesa.MAX_RODADAS)
        editor.assert_not_called()

    def test_carro_sem_takes_explica_o_que_falta(self):
        pid = base.novo_carro()
        tr = mesa.criar(pid, "story", "auto")
        mesa.executar(tr["id"])
        t = mesa.ler(tr["id"])
        self.assertEqual(t["status"], "erro")
        self.assertIn("takes", t["erro"])


def passo(t, agente):
    return next(p for p in t["passos"] if p["agente"] == agente)


class Continuos(unittest.TestCase):
    def test_estrategista_recomenda_os_carros_com_takes_primeiro(self):
        pid = base.novo_carro()
        base.com_takes(pid, 2)
        sem = base.novo_carro()
        mesa.rodar_estrategista()
        est = mesa.estado_agentes()["estrategista"]
        self.assertEqual(est["status"], "vigiando")
        recs = est["recomendacoes"]
        self.assertTrue(recs)
        idx = {r["pid"]: i for i, r in enumerate(recs)}
        if pid in idx and sem in idx:
            self.assertLess(idx[pid], idx[sem])
        self.assertGreater(est["proxima"], time.time())

    def test_espiao_sem_navegador_fica_esperando(self):
        with mock.patch.object(mh, "disponivel", return_value=(False, "Falta instalar o Chromium")):
            mesa.rodar_espiao()
        est = mesa.estado_agentes()["espiao"]
        self.assertEqual(est["status"], "esperando navegador")
        self.assertIn("Chromium", est["erro"])

    def test_resumo_do_mercado(self):
        arq = studio.DADOS / "mercado_teste.json"
        arq.write_text(json.dumps({"quando": 1, "youtube": {"carro": [
            {"titulo": "Olha esse Tracker 2024 automático", "views": 900, "dur": 31},
            {"titulo": "Olha esse Onix com entrada no cartão", "views": 500, "dur": 25},
            {"titulo": "Tracker 2024 vale a pena?", "views": 100, "dur": 40}]},
            "meta": {"carro": [{"anunciante": "Loja X", "texto": "Oferta", "desde": "1"}]}}), encoding="utf-8")
        r = mesa.resumir_mercado(arq)
        self.assertEqual(r["videos"][0]["views"], 900)
        self.assertIn("olha", r["ganchos"])
        self.assertEqual((r["anuncios"], r["dur_media"]), (1, 32))


class Rotas(unittest.TestCase):
    def test_painel_lista_os_agentes_e_o_motor(self):
        r = base.cliente().get("/api/mesa").get_json()
        self.assertEqual([a["id"] for a in r["agentes"]], ["estrategista", "espiao", "copywriter", "diretor_arte", "editor", "revisor"])
        self.assertIn("html", r["motor"])
        self.assertIn("vender", r["objetivos"])
        self.assertEqual(base.cliente(False).get("/api/mesa").status_code, 401)

    def test_pedir_video_de_carro_desconhecido(self):
        r = base.cliente().post("/api/mesa/trabalhos", json={"crm_id": 987654})
        self.assertEqual(r.status_code, 404)

    def test_previa_de_modelo_e_biblioteca(self):
        c = base.cliente()
        html = c.get("/api/mesa/previa?modelo=gancho_corte").get_json()["html"]
        self.assertIn("Motor.iniciar", html)
        self.assertIn('"modo": "previa"', html)
        props = json.dumps({"linha1": "Teste ao vivo"})
        self.assertIn("Teste ao vivo", c.get(f"/api/mesa/previa?modelo=gancho_corte&props={props}").get_json()["html"])
        self.assertEqual(c.get("/api/mesa/previa?modelo=nao_existe").status_code, 404)
        lst = c.get("/api/mesa/modelos").get_json()
        self.assertGreaterEqual(len(lst["modelos"]), 9)
        self.assertIn("gancho", lst["papeis"])

    def test_ligar_e_desligar_agente_continuo(self):
        c = base.cliente()
        self.assertFalse(c.post("/api/mesa/agentes/espiao/desligar").get_json()["ligado"])
        self.assertTrue(c.post("/api/mesa/agentes/espiao/ligar").get_json()["ligado"])
        self.assertEqual(c.post("/api/mesa/agentes/copywriter/rodar").status_code, 404)


@unittest.skipUnless(TEM_CHROMIUM, "sem Chromium do Playwright")
class ModelosDaIA(unittest.TestCase):
    BOM = {"nome": "Faixa neon", "descricao": "Faixa com o item", "legenda": "baixo",
           "css": ".xq-a{position:absolute;left:60px;right:60px;bottom:640px;padding:30px;background:rgba(0,0,0,.8);font:700 80px/1 var(--fonte)}",
           "js": 'Motor.modelo("qualquer", function (raiz, p, M) { var a = M.h("div", {class: "xq-a"}, p.item || ""); raiz.appendChild(a); M.de(a, {x: -900}, 0, 0.5, "saida4"); });'}

    def test_ia_cria_modelo_que_espera_aprovacao_e_depois_entra_na_biblioteca(self):
        with mock.patch.object(studio.ia, "gerar_json", return_value=dict(self.BOM)):
            meta = mesa.propor_modelo("item", "algo com neon")
        self.assertIsNotNone(meta)
        self.assertEqual(meta["status"], "proposto")
        self.assertNotIn(meta["id"], [m["id"] for m in mh.aprovados("item")])
        self.assertTrue((mesa.MINIATURAS / f"{meta['id']}.jpg").exists())
        r = base.cliente().post(f"/api/mesa/modelos/{meta['id']}/aprovar").get_json()
        self.assertEqual(r["status"], "aprovado")
        self.assertIn(meta["id"], [m["id"] for m in mh.aprovados("item")])
        self.assertEqual(base.cliente().post("/api/mesa/modelos/item_card/recusar").status_code, 400)  # os da casa não mudam

    def test_modelo_com_codigo_proibido_nao_entra(self):
        ruim = {**self.BOM, "js": self.BOM["js"] + " setTimeout(function(){}, 10);"}
        with mock.patch.object(studio.ia, "gerar_json", return_value=ruim) as g:
            self.assertIsNone(mesa.propor_modelo("item"))
        self.assertEqual(g.call_count, 2)  # tentou corrigir uma vez
        self.assertIn("proibido", studio.ler_json(mesa.AGENTES_ARQ, {})["diretor_arte"]["erro"])


if __name__ == "__main__":
    unittest.main()
