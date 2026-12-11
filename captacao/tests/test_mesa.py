"""Mesa de trabalho do Studio no CRM: telas, pedidos, decisões e a prévia isolada (o Studio é simulado)."""
import copy
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import studio_cliente as st
from captacao.models import Agendamento, Lead
from catalogo.models import Veiculo

PASSOS = [("estrategista", "Estrategista", "Objetivo e ângulo"), ("copywriter", "Copywriter", "Falas e textos"),
          ("diretor_arte", "Diretor de arte", "Visual de cada cena"), ("revisor", "Revisor", "Regras, fatos e zonas"),
          ("editor", "Editor", "Voz, takes, trilha e render"), ("revisor_final", "Revisor", "Vídeo pronto")]


def _trabalho(status="aguardando você", **extra):
    feito = status not in ("na fila", "trabalhando")
    t = {"id": "t1", "status": status, "criado": 1, "pedido": {"pid": "p1", "crm_id": 1, "carro": "Chevrolet Tracker 2024", "formato": "reels",
                                                                 "objetivo": "vender", "nota": "teto solar", "usuario": "ana"},
         "formato_txt": "Reels", "objetivo_txt": "Vender (oferta)", "tipo_txt": "Oferta", "rodada": 0, "agente_atual": "" if feito else "copywriter",
         "passos": [{"agente": a, "nome": n, "titulo": ti, "status": "feito" if feito else ("trabalhando" if a == "copywriter" else "esperando"),
                     "resumo": f"resumo {a}", "detalhes": [f"detalhe {a}"], "ini": 10, "fim": 14} for a, n, ti in PASSOS],
         "notas": [{"de": "revisor", "para": "copywriter", "texto": "Nota 60/100 · devolvi", "quando": 1}],
         "video": {"arquivo": "/studio/renders/e1/video.mp4", "video": "/studio/previa/e1/video.mp4", "previa": "/studio/previa/e1/video.jpg",
                   "capa": "", "dur": 18.4, "motor": {"html": 5}} if feito else None,
         "revisao": {"nota": 88, "problemas": []}, "roteiro": {"legenda": "Tracker 2024 na TopCar\nChama no WhatsApp"},
         "arte": [{"cena": "c1", "papel": "gancho", "modelo": "gancho_corte", "nome": "Corte", "props": {"linha1": "Oi"}, "fixo": False, "ia": False}],
         "cenas": [{"id": "c1", "titulo": "", "destaque": "Oi", "detalhe": "", "fala": "Procurando um SUV?", "dur": 3,
                    "html": {"modelo": "gancho_corte", "props": {"linha1": "Procurando", "linha2": "um SUV?"}}, "papel": "gancho", "thumb": "/studio/media/p1/t1.jpg"},
                   {"id": "c2", "titulo": "", "destaque": "", "detalhe": "", "fala": "Chama", "dur": 3, "html": None, "papel": None, "thumb": ""}],
         "modelos": [{"id": "gancho_corte", "nome": "Corte", "papel": "gancho", "origem": "casa"}, {"id": "cta_zap", "nome": "Zap", "papel": "cta", "origem": "casa"}],
         "papeis": {"gancho": {"nome": "Abertura (gancho)", "campos": {"kicker": 28, "linha1": 26, "linha2": 26}},
                    "cta": {"nome": "Chamada final", "campos": {"chamada": 34, "numero": 18, "instagram": 28}}},
         "edicao_estado": {"status": "pronto", "etapa": ""}, "peca": None, "pendente_render": False}
    t.update(extra)
    return t


@override_settings(STUDIO_TOKEN="seg", STUDIO_URL="/studio/")
class MesaTests(TestCase):
    def setUp(self):
        self.u = get_user_model().objects.create_user("ana", password="x")
        self.client.force_login(self.u)
        self.v = Veiculo.objects.create(rid="9", marca="CHEVROLET", modelo="TRACKER", ano_modelo=2024, sincronizado_em=timezone.now())
        self.chamadas = []
        self.trabalho = _trabalho()
        self.painel = {
            "agentes": [{"id": "estrategista", "nome": "Estrategista", "papel": "Lê os números", "continuo": True, "ligado": True, "estado": "vigiando",
                         "resumo": "3 carros prontos", "ultima": 1, "proxima": 9e12},
                        {"id": "espiao", "nome": "Espião", "papel": "Vigia o mercado", "continuo": True, "ligado": True, "estado": "esperando navegador",
                         "erro": "Chromium não instalado"},
                        {"id": "copywriter", "nome": "Copywriter", "papel": "Escreve", "estado": "à disposição",
                         "ultimo": {"fim": 1, "resumo": "6 cenas", "carro": "Tracker", "trabalho": "t1"}},
                        {"id": "diretor_arte", "nome": "Diretor de arte", "papel": "Visual", "estado": "à disposição"},
                        {"id": "editor", "nome": "Editor", "papel": "Renderiza", "estado": "à disposição"},
                        {"id": "revisor", "nome": "Revisor", "papel": "Confere", "estado": "à disposição"}],
            "trabalhos": [self._resumo(self.trabalho)],
            "recomendacoes": [{"pid": "p1", "carro": "Chevrolet Tracker 2024", "crm_id": self.v.pk, "nota": 120, "motivo": "40 dias no pátio · nunca teve vídeo",
                               "objetivo": "vender", "pode": True}],
            "insights": ["Formato que mais rende: Oferta (média 900 em 3 peças)."],
            "mercado": {"videos": [{"titulo": "SUV usado vale a pena?", "views": 1250000, "dur": 21}], "ganchos": ["suv", "usado"], "anuncios": 12,
                        "anunciantes": ["Loja X"], "dur_media": 24},
            "modelos": {"total": 9, "propostos": 1}, "motor": {"html": False, "motivo": "Chromium não instalado."},
            "objetivos": {"auto": "O estrategista decide", "vender": "Vender (oferta)"}, "formatos": {"story": "Story", "reels": "Reels"}, "fila": 0}
        self.modelos = {"modelos": [{"id": "gancho_corte", "nome": "Corte", "papel": "gancho", "status": "aprovado", "origem": "casa", "miniatura": "/studio/mesa/miniatura/gancho_corte.jpg?v=1"},
                                    {"id": "ia_preco_ab12", "nome": "Etiqueta", "papel": "preco", "status": "proposto", "origem": "ia", "descricao": "Preço de vitrine", "criado": 1, "pedido": "vitrine"},
                                    {"id": "ia_cta_zz", "nome": "Velho", "papel": "cta", "status": "recusado", "origem": "ia", "motivo": "feio"}],
                        "papeis": {"gancho": "Abertura (gancho)", "preco": "Preço", "cta": "Chamada final"}, "motor": {"html": True, "motivo": ""},
                        "diretor_arte": {"status": "", "erro": ""}}

        def falso(metodo, caminho, json=None, **kw):
            self.chamadas.append((metodo, caminho, json))
            if caminho == "/api/mesa":
                return copy.deepcopy(self.painel)
            if caminho == "/api/estoque":
                return [{"id": "p1", "etapa": "gravar", "estoque": {"status": "disponivel"}, "topcrm": {"id": self.v.pk},
                         "carro": {"marca": "CHEVROLET", "modelo": "TRACKER", "ano": "2024"}, "takes": {"total": 2, "trabalhando": 0}, "dias_no_estoque": 40}]
            if caminho == "/api/mesa/trabalhos" and metodo == "POST":
                return {"id": "t1"}
            if caminho.startswith("/api/mesa/trabalhos/t1/"):
                return {"ok": True, "peca": "s9"} if caminho.endswith("/aprovar") else self._resumo(self.trabalho)
            if caminho == "/api/mesa/trabalhos/t1":
                return copy.deepcopy(self.trabalho)
            if caminho.startswith("/api/mesa/trabalhos/"):
                raise st.StudioIndisponivel("Trabalho não encontrado.")
            if caminho.startswith("/api/mesa/previa"):
                return {"html": "<!doctype html><title>prévia</title><script>Motor.iniciar({}, {})</script>"}
            if caminho == "/api/mesa/modelos":
                return copy.deepcopy(self.modelos)
            return {"ok": True}
        p = mock.patch("captacao.studio_cliente.chamar", side_effect=falso)
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def _resumo(t):
        r = {k: t.get(k) for k in ("id", "status", "criado", "pedido", "formato_txt", "objetivo_txt", "tipo_txt", "rodada", "agente_atual", "peca", "pendente_render")}
        r.update(passos=[{k: p[k] for k in ("agente", "nome", "titulo", "status", "resumo")} for p in t["passos"]], erro="",
                 video={k: (t["video"] or {}).get(k) for k in ("video", "previa", "capa", "dur")} if t.get("video") else None, revisao={"nota": 88},
                 feitos=sum(1 for p in t["passos"] if p["status"] == "feito"))
        return r

    def _gestor(self):
        g = get_user_model().objects.create_user("gil", password="x", is_staff=True)
        self.client.force_login(g)

    # ---------------------------------------------------------------- telas
    def test_studio_abre_na_mesa_com_a_equipe_e_o_pedido(self):
        r = self.client.get("/estudio/", follow=True)
        self.assertEqual(r.redirect_chain[-1][0], "/estudio/mesa/")
        for texto in ("Mesa de trabalho", "Estrategista", "Espião", "Diretor de arte", "Pedir um vídeo", "Chevrolet Tracker 2024 · 2 takes · 40 dias no pátio",
                      "Esperando o navegador", "O Estrategista sugere", "40 dias no pátio · nunca teve vídeo", "1,2 mi views", "Motor HTML desligado",
                      "Pronto para você", "Assistir e aprovar"):
            self.assertContains(r, texto)
        self.assertContains(r, 'href="/estudio/mesa/t1/"')
        self.assertContains(r, 'class="ia-bolinha"')  # 1 modelo esperando aprovação
        self.assertIn("studio_login", r.cookies)
        self.assertNotContains(r, "ms-chave")  # ligar/desligar agente: só o gestor

    def test_menu_lateral_e_abas_levam_a_mesa(self):
        r = self.client.get("/estudio/carros/")
        self.assertContains(r, 'href="/estudio/mesa/"')
        self.assertContains(r, 'href="/estudio/modelos/"')

    def test_quadro_atualiza_sozinho_so_quando_alguem_trabalha(self):
        r = self.client.get("/estudio/mesa/quadro/")
        self.assertNotContains(r, "hx-trigger")
        self.trabalho = _trabalho(status="trabalhando")
        self.painel["trabalhos"] = [self._resumo(self.trabalho)]
        r = self.client.get("/estudio/mesa/quadro/")
        self.assertContains(r, 'hx-trigger="every 5s"')
        self.assertContains(r, "Copywriter trabalhando")

    def test_recomendacao_pre_preenche_o_pedido(self):
        r = self.client.get(f"/estudio/mesa/?carro={self.v.pk}&objetivo=vender")
        self.assertContains(r, f'<option value="{self.v.pk}" selected>')
        self.assertContains(r, '<option value="vender" selected>')

    # ---------------------------------------------------------------- pedir
    def test_pedir_manda_os_numeros_do_crm_ao_estrategista(self):
        agora = timezone.now()
        lead = Lead.objects.create(nome="Ana", telefone="5581999990000", veiculo=self.v)
        Agendamento.objects.create(lead=lead, inicio=agora + timedelta(days=1), fim=agora + timedelta(days=1, minutes=30))
        r = self.client.post("/estudio/mesa/pedir/", {"carro": str(self.v.pk), "formato": "reels", "objetivo": "vender", "nota": "  teto \n solar  "})
        self.assertRedirects(r, "/estudio/mesa/t1/", fetch_redirect_response=False)
        corpo = next(j for m, c, j in self.chamadas if c == "/api/mesa/trabalhos")
        self.assertEqual((corpo["crm_id"], corpo["formato"], corpo["objetivo"], corpo["nota"], corpo["usuario"]), (self.v.pk, "reels", "vender", "teto solar", "ana"))
        self.assertEqual(corpo["dados_crm"], {"leads_30d": 1, "visitas_30d": 1})

    def test_pedir_sem_carro_nao_chama_o_studio(self):
        r = self.client.post("/estudio/mesa/pedir/", {"carro": ""}, follow=True)
        self.assertContains(r, "Escolha o carro.")
        self.assertFalse([c for m, c, j in self.chamadas if c == "/api/mesa/trabalhos"])

    # ---------------------------------------------------------------- um trabalho
    def test_trabalho_pronto_mostra_video_decisoes_e_cenas_ao_vivo(self):
        r = self.client.get("/estudio/mesa/t1/")
        for texto in ("Chevrolet Tracker 2024", "Reels · Oferta", "“teto solar”", "nota do Revisor", "resumo copywriter", "Conversa da equipe",
                      "Nota 60/100 · devolvi", "Aprovar vídeo", "Pedir para refazer", "Descartar trabalho", "5 cenas no motor HTML", "Editar visual", "Legenda do post"):
            self.assertContains(r, texto)
        self.assertContains(r, 'src="/studio/previa/e1/video.mp4"')
        self.assertContains(r, 'src="/estudio/mesa/previa/?trabalho=t1&amp;cena=c1" sandbox="allow-scripts"')
        self.assertNotContains(r, "allow-same-origin")
        self.assertContains(r, 'id="ms-dados-cenas"')
        self.assertContains(r, "captacao/mesa.js")
        self.assertNotContains(r, 'hx-get="/estudio/mesa/t1/parcial/"')  # pronto: para de atualizar
        self.assertContains(r, 'data-rerender hidden')  # nada mudado: a barra de renderizar fica escondida

    def test_trabalho_em_andamento_atualiza_e_nao_carrega_previas(self):
        self.trabalho = _trabalho(status="trabalhando")
        r = self.client.get("/estudio/mesa/t1/parcial/")
        self.assertContains(r, 'hx-get="/estudio/mesa/t1/parcial/"')
        self.assertContains(r, "Copywriter trabalhando")
        self.assertNotContains(r, "<iframe")
        self.assertNotContains(r, "Aprovar vídeo")
        self.assertNotContains(r, "ms-dados-cenas")

    def test_cena_mudada_pede_render_antes_de_aprovar(self):
        self.trabalho = _trabalho(pendente_render=True)
        r = self.client.get("/estudio/mesa/t1/")
        self.assertContains(r, "Renderizar de novo")
        self.assertNotContains(r, "data-rerender hidden")
        self.assertContains(r, "data-aprovar hidden")

    def test_trabalho_que_nao_existe_da_404(self):
        self.assertEqual(self.client.get("/estudio/mesa/tzz/").status_code, 404)

    def test_aprovar_leva_a_peca_e_postar_continua_com_voce(self):
        r = self.client.post("/estudio/mesa/t1/aprovar/", {"data": "2026-12-20"})
        self.assertRedirects(r, "/estudio/peca/s9/", fetch_redirect_response=False)
        self.assertIn(("POST", "/api/mesa/trabalhos/t1/aprovar", {"data": "2026-12-20"}), self.chamadas)

    def test_refazer_e_descartar(self):
        self.client.post("/estudio/mesa/t1/refazer/", {"agente": "diretor_arte", "nota": "mais limpo"})
        self.assertIn(("POST", "/api/mesa/trabalhos/t1/refazer", {"agente": "diretor_arte", "nota": "mais limpo"}), self.chamadas)
        r = self.client.post("/estudio/mesa/t1/descartar/")
        self.assertRedirects(r, "/estudio/mesa/", fetch_redirect_response=False)
        self.assertEqual(self.client.post("/estudio/mesa/t1/apagar/").status_code, 404)

    def test_salvar_cena_ao_vivo(self):
        corpo = {"cena": "c1", "modelo": "gancho_corte", "props": {"linha1": "Novo"}, "logo": "x"}
        r = self.client.post("/estudio/mesa/t1/cena/", json.dumps(corpo), content_type="application/json")
        self.assertEqual(r.json(), {"ok": True})
        self.assertIn(("POST", "/api/mesa/trabalhos/t1/cena", {"cena": "c1", "modelo": "gancho_corte", "props": {"linha1": "Novo"}}), self.chamadas)
        self.assertEqual(self.client.post("/estudio/mesa/t1/cena/", "{quebrado", content_type="application/json").status_code, 400)

    # ---------------------------------------------------------------- prévia isolada
    def test_previa_isolada_sem_rede_e_sem_acesso_ao_crm(self):
        r = self.client.get("/estudio/mesa/previa/?trabalho=t1&cena=c1&outra=1")
        self.assertEqual(r.status_code, 200)
        csp = r["Content-Security-Policy"]
        for parte in ("sandbox allow-scripts", "default-src 'none'", "form-action 'none'"):
            self.assertIn(parte, csp)
        self.assertNotIn("allow-same-origin", csp)
        self.assertEqual(r["X-Frame-Options"], "SAMEORIGIN")
        self.assertEqual((r["Cache-Control"], r["Referrer-Policy"]), ("no-store", "no-referrer"))
        chamada = next(c for m, c, j in self.chamadas if c.startswith("/api/mesa/previa"))
        self.assertEqual(chamada, "/api/mesa/previa?trabalho=t1&cena=c1")

    def test_previa_exige_login(self):
        self.client.logout()
        r = self.client.get("/estudio/mesa/previa/?modelo=gancho_corte")
        self.assertEqual(r.status_code, 302)
        self.assertFalse(self.chamadas)

    # ---------------------------------------------------------------- modelos visuais e agentes
    def test_modelos_mostra_biblioteca_e_os_que_esperam_aprovacao(self):
        r = self.client.get("/estudio/modelos/")
        for texto in ("Modelos visuais", "Esperando sua aprovação (1)", "Etiqueta", "Preço de vitrine", "Abertura (gancho)", "Da casa", "Recusados (1)"):
            self.assertContains(r, texto)
        self.assertContains(r, 'src="/estudio/mesa/previa/?modelo=ia_preco_ab12" sandbox="allow-scripts"')
        self.assertContains(r, "/studio/mesa/miniatura/gancho_corte.jpg?v=1")
        self.assertNotContains(r, "Pedir um modelo novo")  # só o gestor pede e aprova
        self.assertNotContains(r, "/estudio/modelos/ia_preco_ab12/aprovar/")

    def test_aprovar_e_criar_modelo_so_gestor(self):
        r = self.client.post("/estudio/modelos/ia_preco_ab12/aprovar/", follow=True)
        self.assertContains(r, "Só o gestor")
        self.assertFalse([c for m, c, j in self.chamadas if "/aprovar" in c])
        self._gestor()
        self.client.post("/estudio/modelos/ia_preco_ab12/aprovar/")
        self.client.post("/estudio/modelos/propor/", {"papel": "preco", "pedido": "etiqueta   de vitrine"})
        self.assertIn(("POST", "/api/mesa/modelos/ia_preco_ab12/aprovar", {"motivo": ""}), self.chamadas)
        self.assertIn(("POST", "/api/mesa/modelos/propor", {"papel": "preco", "pedido": "etiqueta de vitrine"}), self.chamadas)
        r = self.client.get("/estudio/modelos/")
        self.assertContains(r, "Pedir um modelo novo")

    def test_agentes_continuos_rodar_todos_ligar_so_gestor(self):
        r = self.client.post("/estudio/mesa/agente/estrategista/rodar/", HTTP_HX_REQUEST="true")
        self.assertContains(r, 'id="ms-quadro"')
        self.assertIn(("POST", "/api/mesa/agentes/estrategista/rodar", {}), self.chamadas)
        self.client.post("/estudio/mesa/agente/espiao/desligar/")
        self.assertNotIn(("POST", "/api/mesa/agentes/espiao/desligar", {}), self.chamadas)
        self._gestor()
        self.assertContains(self.client.get("/estudio/mesa/"), "ms-chave")
        self.client.post("/estudio/mesa/agente/espiao/desligar/")
        self.assertIn(("POST", "/api/mesa/agentes/espiao/desligar", {}), self.chamadas)

    def test_studio_fora_do_ar(self):
        with mock.patch("captacao.studio_cliente.chamar", side_effect=st.StudioIndisponivel("O Studio não está respondendo agora.")):
            r = self.client.get("/estudio/mesa/")
            self.assertContains(r, "O Studio não respondeu")
            self.assertNotContains(r, "Pedir um vídeo")
            self.assertContains(self.client.get("/estudio/mesa/quadro/"), "Tentar de novo")
            self.assertContains(self.client.get("/estudio/modelos/"), "O Studio não respondeu")
