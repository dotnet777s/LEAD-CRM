import json
import hashlib
import hmac
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao.models import NotificacaoTelegram, TelegramVinculo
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
class EstudioNoCrmTests(TestCase):
    def setUp(self):
        from unittest import mock
        self.u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(self.u)
        self.v = Veiculo.objects.create(rid="9", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas = []
        hoje = timezone.localdate().isoformat()
        base = {"data": hoje, "hora": "10:00", "projeto": "p1", "crm_id": self.v.pk, "descricao": "d", "motivo": "m", "legenda": "L", "thumb": "https://x/t.jpg", "carro": "Chevrolet Tracker 2024"}
        self.story = dict(base, id="s1", formato="story", tipo="oferta", status="sugerido", titulo="Oferta rápida: Tracker")
        self.reels = dict(base, id="r1", formato="reels", tipo="reels", status="sugerido", titulo="Reels · tour guiado: Tracker", hora="12:00")

        def falso(metodo, caminho, **kw):
            self.chamadas.append((metodo, caminho))
            if caminho.startswith("/api/sugestoes/s1"):
                return self.story
            if caminho.startswith("/api/sugestoes/r1"):
                return self.reels
            if caminho.startswith("/api/sugestoes"):
                return [self.story, self.reels]
            if caminho == "/api/saude":
                return {"alerta_disco": False, "processando": 0, "na_fila": 0}
            if caminho == "/api/edicoes":
                return []
            if caminho == "/api/estoque":
                return [{"id": "p1", "etapa": "gravar", "estoque": {"status": "disponivel"}, "topcrm": {"id": self.v.pk}, "carro": {"marca": "CHEVROLET", "modelo": "TRACKER", "ano": "2024", "preco": "91.990"},
                         "takes": {"total": 2, "trabalhando": 0, "analisados": 2}, "fotos": 8, "dias_no_estoque": 30, "thumb": "https://x/t.jpg", "videos": 0}]
            if caminho.startswith("/api/roteiro/"):
                return {"titulo": "Tour guiado: Chevrolet Tracker", "formato": "Reels", "duracao": 30, "gancho": "Procurando um Tracker?", "ganchos_alternativos": ["a"], "takes": 2,
                        "planos": [{"titulo": "Abertura", "filmar": "f", "dica": "d", "fala": "oi", "dur": 5, "coberto": True}], "fechamento": [{"titulo": "CTA", "filmar": "f", "dica": "d", "fala": "chama", "dur": 3}],
                        "checklist": ["c"], "regras": ["r"], "carro": {"versao": "LT", "km": "1", "cambio": "Auto", "cor": "BRANCO", "placa": "AAA"}}
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p1", "takes": [{"id": "t1", "status": "analisado", "dur": 4.2, "thumb": "takes/t1.jpg", "analisado": True}], "stories": [self.story],
                        "bytes": 5 * 1048576, "pode_liberar": False, "fotos": 3}
            return {}
        self.falso_original = falso
        self.p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_estudio_comeca_na_mesa_de_trabalho(self):
        r = self.client.get("/estudio/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/estudio/mesa/")
        pagina = self.client.get("/estudio/carros/")
        for aba in ("Mesa de trabalho", "Carros e takes", "Esteira e vídeos", "Modelos visuais", "Copy dos Reels"):
            self.assertContains(pagina, aba)
        self.assertIn("studio_login", pagina.cookies)

    def test_acoes_da_peca_chamam_o_studio(self):
        self.client.post("/pecas/s1/aprovar/")
        self.client.post("/pecas/r1/gravar/")
        self.client.post("/pecas/s1/postado/")
        for c in (("POST", "/api/sugestoes/s1/aprovar"), ("POST", "/api/sugestoes/r1/gravar"), ("POST", "/api/sugestoes/s1/postado")):
            self.assertIn(c, self.chamadas)
        self.assertEqual(self.client.post("/pecas/s1/descartar/").content, b"")

    def test_carros_lista_com_takes(self):
        r = self.client.get("/estudio/carros/")
        self.assertContains(r, "Chevrolet Tracker 2024")
        self.assertContains(r, "2 takes")
        self.assertContains(r, "Criar story")           # com takes: story
        self.assertNotContains(r, "Adicionar takes")

    def test_carro_sem_takes_oferece_takes_e_roteiro(self):
        import copy
        base = self.falso_original
        def sem_takes(metodo, caminho, **kw):
            d = base(metodo, caminho, **kw)
            if caminho == "/api/estoque":
                d = copy.deepcopy(d)
                d[0]["takes"] = {"total": 0, "trabalhando": 0, "analisados": 0}
            return d
        self.p.stop()
        from unittest import mock
        with mock.patch("captacao.studio_cliente.chamar", side_effect=sem_takes):
            r = self.client.get("/estudio/carros/")
        self.p.start()
        self.assertContains(r, "Adicionar takes")
        self.assertContains(r, "Gerar roteiro")
        self.assertNotContains(r, "Criar story")

    def test_roteiros_mostram_as_falas_de_cada_reels(self):
        r = self.client.get("/estudio/roteiros/")
        self.assertContains(r, "Procurando um Tracker?")
        self.assertContains(r, "“chama”")
        self.assertContains(r, "Copiar as falas")

    def test_pagina_do_carro_tem_roteiro_e_takes(self):
        r = self.client.get(f"/estudio/carro/{self.v.pk}/")
        self.assertContains(r, "Roteiro de gravação")
        self.assertContains(r, "Procurando um Tracker?")
        parcial = self.client.get(f"/carros/{self.v.pk}/videos/")
        self.assertContains(parcial, "Takes (1)")
        self.assertContains(parcial, "Roteiro p/ Reels")
        self.assertContains(parcial, "5 MB")

    def test_criar_peca_e_reels_a_partir_do_carro(self):
        self.client.post(f"/carros/{self.v.pk}/videos/peca/", {"tipo": "curiosidade"})
        self.client.post(f"/carros/{self.v.pk}/videos/reels/")
        self.assertEqual(self.chamadas.count(("POST", "/api/projetos/p1/peca")), 2)

    def test_roteiro_imprimivel(self):
        r = self.client.get(f"/estudio/roteiro/{self.v.pk}/")
        self.assertContains(r, "Tour guiado: Chevrolet Tracker")
        self.assertContains(r, "Gancho")
        self.assertContains(self.client.get("/estudio/roteiros/imprimir/"), "Tour guiado")

    def test_semana_e_postagens(self):
        self.assertContains(self.client.get("/conteudo/"), "Cronograma da semana")
        self.client.post("/conteudo/planejar/", {"inicio": "2026-11-23", "voltar": "https://mal.com"})
        self.assertIn(("POST", "/api/semana/planejar"), self.chamadas)
        self.assertEqual(self.client.get("/conteudo/postagens/").status_code, 200)

    def test_planejar_nao_redireciona_para_fora(self):
        r = self.client.post("/conteudo/planejar/", {"voltar": "https://mal.com"})
        self.assertEqual(r["Location"], "/conteudo/")

    def test_editor_avancado_embute_o_studio(self):
        self.assertContains(self.client.get(f"/estudio/avancado/?carro={self.v.pk}"), f"embed=editor&amp;carro={self.v.pk}")

    def test_editor_sem_peca_volta_para_a_esteira(self):
        r = self.client.get("/estudio/editor/")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/estudio/esteira/")

    def test_sem_login_vai_para_entrar(self):
        self.client.logout()
        for url in ("/estudio/", "/conteudo/", "/pecas/s1/"):
            self.assertEqual(self.client.get(url).status_code, 302, url)


@override_settings(STUDIO_TOKEN="seg")
class IdeiasIaTests(TestCase):
    def test_ideias_ia_aparecem_na_pagina(self):
        from unittest import mock
        u = get_user_model().objects.create_user("bia", password="x")
        self.client.force_login(u)
        v = Veiculo.objects.create(rid="5", marca="FIAT", modelo="ARGO", ano_modelo=2020, sincronizado_em=timezone.now())

        def falso(metodo, caminho, **kw):
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p9"}
            return {"ganchos": ["Procurando um Argo?"], "curiosidades": ["Tem câmera de ré."], "ideias_reels": [{"titulo": "Tour", "conceito": "c"}], "ideias_stories": [{"titulo": "Enquete", "conceito": "e"}]}
        with mock.patch("captacao.studio_cliente.chamar", side_effect=falso):
            r = self.client.post(f"/estudio/carro/{v.pk}/ideias/")
        self.assertContains(r, "Procurando um Argo?")
        self.assertContains(r, "Enquete")


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class EsteiraNoCrmTests(TestCase):
    def setUp(self):
        from unittest import mock
        self.client.force_login(get_user_model().objects.create_user("caio", password="x"))
        self.v = Veiculo.objects.create(rid="7", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas, self.takes = [], [{"id": "t1", "status": "analisado", "dur": 3, "analisado": True}]
        hoje = timezone.localdate().isoformat()
        base = {"data": hoje, "hora": "", "projeto": "p1", "crm_id": self.v.pk, "descricao": "d", "motivo": "", "legenda": "L", "thumb": "", "carro": "Chevrolet Tracker 2024", "modo": "auto"}
        self.pecas = [dict(base, id="a", formato="reels", tipo="reels", status="roteiro", titulo="Reels A"),
                      dict(base, id="b", formato="reels", tipo="reels", status="takes_prontos", titulo="Reels B"),
                      dict(base, id="c", formato="story", tipo="dinamica", status="editando", titulo="Dinâmica C", sticker={"tipo": "Enquete", "opcoes": ["Sim!", "Com certeza!"]}, pergunta="Você ficaria?"),
                      dict(base, id="d", formato="story", tipo="oferta", status="pronto", titulo="Oferta D", arquivo="/studio/renders/x/story.mp4", video="/studio/previa/x/story.mp4")]

        def falso(metodo, caminho, **kw):
            self.chamadas.append((metodo, caminho, kw.get("json")))
            if caminho.endswith("/previa"):
                return {"cenas": [{"n": 1, "titulo": "Tracker", "destaque": "", "detalhe": "", "dur": 3.0, "thumb": "/studio/media/p1/t.jpg", "fala": ""}], "total": 3.0, "narrado": False,
                        "sticker": None, "pergunta": None, "legenda": "L"}
            if caminho.startswith("/api/roteiro/"):
                return {"titulo": "Tour", "formato": "Reels", "duracao": 30, "gancho": "Procurando um Tracker?", "ganchos_alternativos": [], "takes": 1,
                        "planos": [{"titulo": "Abertura", "filmar": "f", "dica": "d", "fala": "oi", "dur": 5, "coberto": False}], "fechamento": [{"titulo": "CTA", "filmar": "f", "dica": "d", "fala": "chama no zap", "dur": 3}],
                        "checklist": [], "regras": [], "carro": {}}
            if caminho.startswith("/api/sugestoes/") and metodo == "GET":
                return next(p for p in self.pecas if caminho.endswith("/" + p["id"]))
            if caminho.startswith("/api/sugestoes"):
                return self.pecas
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p1", "takes": self.takes, "stories": [], "bytes": 0, "pode_liberar": False, "fotos": 3}
            if caminho.endswith("/direcoes"):
                return {"direcoes": [{"chave": "completo", "nome": "Venda completa", "desc": "Tudo", "itens": []},
                                     {"chave": "tecnologia", "nome": "Tecnologia", "desc": "", "itens": ["Câmera de ré"]}],
                        "dinamicas": [{"chave": "adivinhe", "nome": "Que parte do carro é essa?", "desc": "Close misterioso", "adesivo": "Quiz"}]}
            return {}
        p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        p.start()
        self.addCleanup(p.stop)

    def test_esteira_organiza_por_etapa(self):
        r = self.client.get("/estudio/esteira/")
        html = r.content.decode()
        for titulo in ("Reels A", "Reels B", "Dinâmica C", "Oferta D"):
            self.assertIn(titulo, html)
        self.assertIn("Aguardando takes", html.replace("aguardando takes", "Aguardando takes"))
        self.assertContains(r, "Adesivo ao postar")
        self.assertContains(r, "Revisar e aprovar")        # takes prontos: você revisa antes de gerar
        self.assertContains(r, "/estudio/peca/b/")         # cada cartão abre a página da peça

    def test_story_bloqueado_sem_takes_e_reels_liberado(self):
        self.takes = []
        self.assertContains(self.client.get(f"/estudio/carro/{self.v.pk}/novo/story/"), "ainda não tem")
        self.assertEqual(self.client.get(f"/estudio/carro/{self.v.pk}/novo/dinamica/").status_code, 404)  # dinâmicas agora fazem parte do Story
        self.assertNotContains(self.client.get(f"/estudio/carro/{self.v.pk}/novo/reels/"), "ainda não tem")

    def test_criar_story_envia_direcionamento_dinamica_e_ideia(self):
        r = self.client.post(f"/estudio/carro/{self.v.pk}/novo/story/", {"direcao": "tecnologia", "dinamica": "", "ideia": "  fim de   semana "})
        self.assertEqual(r.status_code, 204)
        extra = {"preparar": True, "usuario": r.wsgi_request.user.username}
        self.assertIn(("POST", "/api/projetos/p1/peca", {"tipo": "oferta", "modo": "auto", "sub": "tecnologia", "aprovar": False, "ideia": "fim de semana", **extra}), self.chamadas)
        self.client.post(f"/estudio/carro/{self.v.pk}/novo/story/", {"direcao": "completo", "dinamica": "preco"})
        self.assertIn(("POST", "/api/projetos/p1/peca", {"tipo": "oferta", "modo": "auto", "sub": "completo+preco", "aprovar": False, "ideia": "", **extra}), self.chamadas)
        self.client.post(f"/estudio/carro/{self.v.pk}/novo/reels/", {"modo": "auto"})
        self.assertIn(("POST", "/api/projetos/p1/peca", {"tipo": "reels", "modo": "auto", "sub": "", "aprovar": False}), self.chamadas)

    def test_revisao_permite_trocar_o_texto_do_locutor(self):
        self.client.post("/estudio/peca/b/textos/", {"abertura": "Vem ver!", "chamada": "Chama no WhatsApp!"})
        self.assertIn(("POST", "/api/sugestoes/b/textos", {"abertura": "Vem ver!", "chamada": "Chama no WhatsApp!"}), self.chamadas)
        self.client.post("/estudio/peca/b/outra/")
        self.assertIn(("POST", "/api/sugestoes/b/textos", {"outra": True}), self.chamadas)

    def test_dialogo_do_story_oferece_direcionamentos_e_dinamicas(self):
        r = self.client.get(f"/estudio/carro/{self.v.pk}/novo/story/")
        self.assertContains(r, 'value="tecnologia"')
        self.assertContains(r, "Que parte do carro é essa?")
        self.assertContains(r, 'value="adivinhe"')

    def test_acoes_da_esteira(self):
        self.client.post("/estudio/peca/b/aprovar/")
        r = self.client.post("/estudio/peca/b/editar/")
        self.assertEqual(r["HX-Redirect"], f"/estudio/editor/?carro={self.v.pk}&peca=b")
        r = self.client.post("/estudio/peca/b/descartar/")
        self.assertEqual(r["HX-Redirect"], "/estudio/esteira/")
        chamadas = [(m, c) for m, c, _ in self.chamadas]
        for esperado in (("POST", "/api/sugestoes/b/aprovar"), ("POST", "/api/sugestoes/b/editar"), ("POST", "/api/sugestoes/b/descartar")):
            self.assertIn(esperado, chamadas)

    def test_pagina_da_peca_guia_cada_etapa(self):
        r = self.client.get("/estudio/peca/b/")                 # Reels com takes prontos
        self.assertContains(r, "Os takes chegaram: revise e aprove")
        self.assertContains(r, "Aprovar e gerar o Reels")
        self.assertContains(r, "Cenas do Reels")
        r = self.client.get("/estudio/peca/a/")                 # Reels aguardando takes
        self.assertContains(r, "Grave os takes e envie aqui")
        self.assertContains(r, "Enviar takes")
        self.assertContains(r, "Copy do Reels")
        self.assertContains(r, "chama")                         # as falas da copy
        r = self.client.get("/estudio/peca/d/")                 # pronto
        self.assertContains(r, "Vídeo pronto")
        self.assertContains(r, "Já postei")

    def test_carros_com_botoes_de_conteudo(self):
        r = self.client.get("/estudio/carros/")
        self.assertEqual(r.status_code, 200)


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class EditorFacilTests(TestCase):
    def setUp(self):
        from unittest import mock
        self.client.force_login(get_user_model().objects.create_user("duda", password="x"))
        self.v = Veiculo.objects.create(rid="3", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas = []
        self.edicao = {"id": "ed1", "projeto": "p1", "tipo": "reels", "peca": None, "titulo": "Reels: Tracker", "status": "rascunho",
                       "cenas": [{"id": "c1", "tipo": "take", "arquivo": "takes/t1.mp4", "ini": 0, "dur": 2, "titulo": "Tracker", "destaque": "", "detalhe": "", "fala": "Olá", "efeito": ""}],
                       "voz": {"ligada": False, "estilo": "vinheta", "arquivos": {}}, "musica": {"id": "m_pop", "volume": 0.4, "duck": True}, "efeitos_auto": True,
                       "disponiveis": {"takes": [{"id": "t1", "arquivo": "takes/t1.mp4", "dur": 2, "thumb": "", "rotulo": "Por fora"}], "fotos": []}, "vozes": {"vinheta": "Vinheta de venda"}}

        def falso(metodo, caminho, **kw):
            self.chamadas.append((metodo, caminho, kw.get("json")))
            if caminho.startswith("/api/por-crm/"):
                return {"pid": "p1", "takes": [], "stories": []}
            if caminho == "/api/edicoes" and metodo == "POST":
                return self.edicao
            if caminho.startswith("/api/edicoes?"):
                return []
            if caminho == "/api/edicoes":
                return [{"id": "ed1", "titulo": "Reels: Tracker", "status": "rascunho", "projeto": "p1", "tipo": "reels", "peca": None}]
            if caminho == "/api/biblioteca":
                return [{"id": "m_pop", "tipo": "musica", "nome": "Pop animado", "categoria": "alegre", "bpm": 118, "arquivo": "musicas/pop.mp3", "origem": "pacote"}]
            if caminho == "/api/estoque":
                return [{"id": "p1", "etapa": "gravar", "estoque": {"status": "disponivel"}, "topcrm": {"id": self.v.pk}, "carro": {"marca": "CHEVROLET", "modelo": "TRACKER", "ano": "2024"},
                         "takes": {"total": 4, "trabalhando": 0}, "dias_no_estoque": 3, "thumb": "", "fotos": 5}]
            if caminho.startswith("/api/edicoes/"):
                return self.edicao if metodo != "POST" else {"ok": True}
            return {}
        p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        p.start()
        self.addCleanup(p.stop)

    def test_escolhendo_carro_e_tipo_cria_a_edicao_e_abre_o_editor_facil(self):
        r = self.client.get(f"/estudio/editor/?carro={self.v.pk}&tipo=reels")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "/estudio/editor/ed1/")
        self.assertIn(("POST", "/api/edicoes", {"pid": "p1", "tipo": "reels", "peca": None, "sub": ""}), self.chamadas)

    def test_vindo_da_esteira_marca_a_peca_como_em_edicao(self):
        self.client.get(f"/estudio/editor/?carro={self.v.pk}&peca=s9")
        self.assertIn(("POST", "/api/sugestoes/s9/editar", {}), self.chamadas)

    def test_pagina_do_editor_traz_os_dados_e_a_biblioteca(self):
        r = self.client.get("/estudio/editor/ed1/")
        self.assertContains(r, 'id="ed-dados"')
        self.assertContains(r, "Pop animado")
        self.assertContains(r, 'data-api="/estudio/edicao/ed1/api/"')
        self.assertContains(r, "editor_facil.js")

    def test_api_do_editor_repassa_ao_studio(self):
        import json as _j
        self.client.put("/estudio/edicao/ed1/api/dados/", _j.dumps({"titulo": "x"}), content_type="application/json")
        self.client.post("/estudio/edicao/ed1/api/narrar/", _j.dumps({"cenas": ["c1"]}), content_type="application/json")
        self.client.post("/estudio/edicao/ed1/api/renderizar/", "{}", content_type="application/json")
        self.assertEqual(self.client.get("/estudio/edicao/ed1/api/estado/").status_code, 200)
        self.assertEqual(self.client.get("/estudio/edicao/ed1/api/inventada/").status_code, 404)
        chamadas = [(m, c) for m, c, _ in self.chamadas]
        for esperado in (("PUT", "/api/edicoes/ed1"), ("POST", "/api/edicoes/ed1/narrar"), ("POST", "/api/edicoes/ed1/renderizar")):
            self.assertIn(esperado, chamadas)

    def test_limpar_esteira(self):
        self.client.post("/estudio/esteira/limpar/")
        self.assertIn(("POST", "/api/esteira/limpar", {}), self.chamadas)


class EnvioDeTakeGrandeTests(TestCase):
    """Take de celular vai para arquivo temporário no Django: o pedido ao Studio precisa montar mesmo assim (dava erro 500)."""

    @override_settings(STUDIO_TOKEN="t", FILE_UPLOAD_MAX_MEMORY_SIZE=0)
    def test_arquivo_temporario_chega_inteiro_ao_studio(self):
        import requests
        self.client.force_login(get_user_model().objects.create_user("take", password="x", is_staff=True))
        corpos = []

        def falso(metodo, url, files=None, **kw):
            if files:
                corpos.append(requests.Request(metodo, url, files=files).prepare().body)   # a montagem real do requests
            return mock.Mock(status_code=200, json=lambda: {"pid": "p1"})

        video = SimpleUploadedFile("take.mov", b"VIDEO" * 1000, content_type="video/quicktime")
        veiculo = Veiculo.objects.create(rid="99", marca="FIAT", modelo="ARGO", ano_modelo=2022, sincronizado_em=timezone.now())
        with mock.patch("captacao.studio_cliente.requests.request", side_effect=falso),                 mock.patch("captacao.views_video._contexto_carro", return_value={"v": veiculo}):
            r = self.client.post(f"/carros/{veiculo.pk}/videos/enviar/", {"arquivos": video})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"VIDEO" * 1000, corpos[0])


@override_settings(STUDIO_TOKEN="segredo", SITE_URL="https://crm.exemplo")
class AvisoDeCenasProntasTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("maria", password="x")
        TelegramVinculo.objects.create(user=self.user, chat_id=42)

    def avisar(self, token="segredo", **corpo):
        dados = {"usuario": "maria", "sid": "s123", "titulo": "Venda completa: HB20", **corpo}
        return self.client.post("/api/studio-aviso/", json.dumps(dados), content_type="application/json", HTTP_X_STUDIO_TOKEN=token)

    def test_avisa_no_telegram_quem_pediu(self):
        self.assertEqual(self.avisar(token="errado").status_code, 403)
        self.assertEqual(self.avisar().json(), {"enviado": True})
        self.avisar()                                                    # repetido não duplica
        n = NotificacaoTelegram.objects.get()
        self.assertEqual((n.chat_id, n.botoes[0][0]["url"]), (42, "https://crm.exemplo/estudio/peca/s123/"))
        self.assertIn("CENAS PRONTAS", n.texto)
        self.assertEqual(self.avisar(usuario="ninguem").json(), {"enviado": False})
        self.assertEqual(self.avisar(sid="../x").status_code, 400)

    def test_a_tela_pergunta_o_estado_sem_travar(self):
        self.client.force_login(self.user)
        with mock.patch("captacao.studio_cliente.chamar", return_value={"status": "sugerido", "titulo": "HB20"}):
            r = self.client.get("/estudio/pecas/estado/?ids=s123,../a")
        self.assertEqual(r.json(), {"s123": {"status": "sugerido", "titulo": "HB20", "erro": "", "url": "/estudio/peca/s123/"}})
