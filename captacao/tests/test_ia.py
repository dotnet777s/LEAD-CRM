from datetime import datetime, timedelta, timezone as tz
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from captacao import ia_atendimento as ia, ia_guardas
from captacao.models import Agendamento, Atividade, ConfigIA, Lead, SugestaoIA, WhatsAppMensagem

from .falso_wa import API, ROTA, conectar_wa, resposta_ok
from .helpers import novo_veiculo

# segunda-feira 10h em Recife (UTC-3) e domingo 10h
SEG_10H = datetime(2026, 11, 23, 13, 0, tzinfo=tz.utc)
SEG_20H = datetime(2026, 11, 23, 23, 0, tzinfo=tz.utc)
DOM_10H = datetime(2026, 11, 29, 13, 0, tzinfo=tz.utc)


class Falso:
    """Modelo de mentira: devolve as respostas combinadas, uma por turno."""
    def __init__(self, *turnos):
        self.turnos, self.vistos = list(turnos), []

    def turno(self, sistema, msgs, ferramentas):
        self.vistos.append((sistema, [dict(m) for m in msgs]))
        return {"raw": None, **self.turnos.pop(0)}


def fala(texto):
    return {"text": texto, "calls": []}


def chama(nome, **args):
    return {"text": "", "calls": [{"name": nome, "args": args}]}


def lead_com_mensagem(texto="Oi, quero saber do Argo", quando=None, **kw):
    dados = dict(nome="Maria Souza", telefone="5581999998888", carro_texto="Fiat Argo 2022 · R$ 59.900", origem=Lead.Origem.PORTAL)
    dados.update(kw)
    l = Lead.objects.create(**dados)
    m = WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="in", texto=texto, criado_em=quando or timezone.now() - timedelta(minutes=1))
    return l, m


@override_settings(GEMINI_API_KEY="k")
class JanelaETextoTests(TestCase):
    def test_janela_automatica_padrao(self):
        c = ConfigIA.obter()
        self.assertTrue(c.na_janela_automatica(SEG_20H))
        self.assertFalse(c.na_janela_automatica(SEG_10H))
        self.assertTrue(c.na_janela_automatica(DOM_10H))
        self.assertTrue(c.na_janela_automatica(datetime(2026, 11, 24, 6, 0, tzinfo=tz.utc)))    # 03h de terça

    def test_a_qualquer_hora_ignora_horario_e_domingo(self):
        c = ConfigIA.obter()
        c.auto_sempre, c.auto_domingo = True, False
        c.save()
        for quando in (SEG_10H, SEG_20H, DOM_10H):
            self.assertTrue(c.na_janela_automatica(quando))
        c.auto_sempre = False
        c.save()
        self.assertFalse(c.na_janela_automatica(SEG_10H))
        self.assertFalse(c.na_janela_automatica(DOM_10H))      # sem "domingo o dia todo", domingo de manhã fica de fora

    def test_mascara_telefone_email_e_cpf(self):
        t = ia.mascarar("me liga (81) 99999-8888 ou joao@x.com, cpf 123.456.789-09")
        self.assertNotIn("9999", t)
        self.assertNotIn("joao@", t)
        self.assertNotIn("123.456", t)

    def test_horarios_livres_respeitam_loja_e_vagas(self):
        cfg = ConfigIA.obter()
        livres = ia.horarios_livres(SEG_10H, cfg)
        self.assertTrue(livres)
        self.assertTrue(all(8 <= int(h["inicio"][11:13]) < 18 for h in livres))
        self.assertTrue(all(h["inicio"] >= "2026-11-23T12" for h in livres))       # antecedência de 2 h
        self.assertFalse(any("domingo" in h["rotulo"] for h in livres))
        # horário cheio some
        l, _ = lead_com_mensagem()
        ini = timezone.make_aware(datetime(2026, 11, 24, 9, 0))
        for _ in range(cfg.vagas_por_horario):
            Agendamento.objects.create(lead=l, inicio=ini, fim=ini + timedelta(minutes=30))
        self.assertNotIn("2026-11-24T09:00", {h["inicio"] for h in ia.horarios_livres(SEG_10H, cfg, dias=6, por_dia=24)})


@override_settings(GEMINI_API_KEY="k")
class FerramentasTests(TestCase):
    def test_buscar_estoque_so_devolve_carro_disponivel(self):
        novo_veiculo(modelo="Argo")
        novo_veiculo(modelo="Onix", marca="Chevrolet", status="vendido")
        l, _ = lead_com_mensagem()
        r = ia.executar("buscar_estoque", {"termo": "argo"}, l)
        self.assertEqual(len(r["carros"]), 1)
        self.assertEqual(ia.executar("buscar_estoque", {"termo": "onix"}, l)["total"], 0)

    def test_enviar_fotos_sem_foto_avisa_e_nao_promete(self):
        v = novo_veiculo(modelo="Ka")
        l, _ = lead_com_mensagem("Tem foto do Ka?")
        with mock.patch("captacao.mensagens_carro.fotos_do_carro", return_value=[]):
            r = ia.executar("enviar_fotos", {"id": v.pk, "modelo": "Ka", "ano": v.ano}, l)
        self.assertIn("erro", r)

    def test_simulacao_exige_filtro_antes_de_chamar_o_consultor(self):
        l, _ = lead_com_mensagem("Quero fazer uma simulação")
        r = ia.executar("solicitar_simulacao", {}, l)
        self.assertIn("faltam", r["erro"])
        r = ia.executar("chamar_atendente", {"motivo": "pediu simulação", "resumo": "quer parcela"}, l)
        self.assertIn("erro", r)
        l.refresh_from_db()
        self.assertIsNone(l.ia_passou_em)

    def test_simulacao_com_dados_completos_passa_ao_consultor_com_resumo(self):
        l, _ = lead_com_mensagem("Quero fazer uma simulação")
        ia.executar("salvar_qualificacao", {"entrada": "ate_10", "troca": "nao", "financiou_antes": "sim", "restricao": "nao"}, l)
        self.assertIn("faltam", ia.executar("solicitar_simulacao", {}, l)["erro"])      # ainda não perguntou se vem à loja
        ia.executar("salvar_qualificacao", {"vem_a_loja": "sim"}, l)
        r = ia.executar("solicitar_simulacao", {}, l)
        self.assertTrue(r["ok"])
        l.refresh_from_db()
        self.assertIsNotNone(l.ia_passou_em)
        nota = l.historico.filter(tipo="nota").latest("pk").texto
        self.assertIn("simulação de financiamento", nota)
        self.assertIn("Restrição no nome: não", nota)

    def test_enviar_catalogo_devolve_o_link(self):
        l, _ = lead_com_mensagem()
        r = ia.executar("enviar_catalogo", {}, l)
        self.assertTrue(r["link"].endswith("/catalogo/"))

    def test_enviar_fotos_com_foto_confirma(self):
        v = novo_veiculo(modelo="Ka")
        l, _ = lead_com_mensagem("Tem foto do Ka?")
        with mock.patch("captacao.mensagens_carro.fotos_do_carro", return_value=[mock.Mock(pk=1), mock.Mock(pk=2)]):
            r = ia.executar("enviar_fotos", {"id": v.pk, "modelo": "Ka", "ano": v.ano}, l)
        self.assertTrue(r["ok"])
        self.assertEqual(r["fotos"], 2)

    def test_agendar_visita_cria_agendamento_e_move_o_lead(self):
        Atividade.objects.create(nome="Visita à loja", duracao_min=30)
        l, _ = lead_com_mensagem()
        inicio = ia.horarios_livres(SEG_10H)[0]["inicio"]
        r = ia.executar("agendar_visita", {"inicio": inicio}, l, SEG_10H)
        self.assertTrue(r["ok"])
        l.refresh_from_db()
        self.assertEqual(l.etapa, Lead.Etapa.VISITA)
        self.assertEqual(l.agendamentos.count(), 1)

    def test_agendar_horario_inventado_e_recusado(self):
        l, _ = lead_com_mensagem()
        r = ia.executar("agendar_visita", {"inicio": "2026-11-29T10:00"}, l, SEG_10H)   # domingo
        self.assertIn("erro", r)
        self.assertEqual(l.agendamentos.count(), 0)

    def test_qualificacao_ignora_valor_invalido(self):
        l, _ = lead_com_mensagem()
        r = ia.executar("salvar_qualificacao", {"pagamento": "financiado", "prazo": "amanha"}, l)
        l.refresh_from_db()
        self.assertEqual(l.respostas.get("pagamento"), "financiado")
        self.assertNotIn("prazo", l.respostas)
        self.assertIn("ok", r)

    def test_chamar_atendente_marca_o_lead(self):
        l, _ = lead_com_mensagem()
        ia.executar("chamar_atendente", {"motivo": "pediu desconto", "resumo": "Quer o Argo"}, l)
        l.refresh_from_db()
        self.assertIsNotNone(l.ia_passou_em)
        self.assertTrue(l.historico.filter(texto__contains="pediu desconto").exists())


@override_settings(GEMINI_API_KEY="k", **API)
class FilaTests(TestCase):
    def setUp(self):
        conectar_wa()

    def modo(self, m):
        c = ConfigIA.obter()
        c.modo = m
        c.save()

    def test_desligada_nao_faz_nada(self):
        lead_com_mensagem()
        self.assertIsNone(ia.rodar(SEG_10H, Falso()))
        self.assertEqual(SugestaoIA.objects.count(), 0)

    def test_sugerir_cria_pendente_e_nao_envia(self):
        self.modo("sugerir")
        l, m = lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))
        falso = Falso(fala("Oi, Maria! Ainda está de olho no Argo?"))
        with mock.patch(ROTA) as rota:
            self.assertEqual(ia.rodar(SEG_10H, falso), "sugestao")
            rota.assert_not_called()
        s = SugestaoIA.objects.get()
        self.assertEqual(s.status, "pendente")
        self.assertEqual(ia.rodar(SEG_10H, Falso()), None)           # mesma mensagem não gera de novo

    def test_modelo_recebe_primeiro_nome_e_texto_mascarado(self):
        self.modo("sugerir")
        l, m = lead_com_mensagem("meu zap 81 99999-8888", quando=SEG_10H - timedelta(minutes=1))
        falso = Falso(fala("ok"))
        ia.rodar(SEG_10H, falso)
        sistema, msgs = falso.vistos[0]
        self.assertIn("Maria", sistema)
        self.assertNotIn("Souza", sistema)
        self.assertNotIn("99999", msgs[0]["text"])

    def test_automatico_fora_da_janela_so_sugere(self):
        self.modo("automatico")
        lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))
        ia.rodar(SEG_10H, Falso(fala("oi")))
        self.assertEqual(SugestaoIA.objects.get().status, "pendente")

    def test_automatico_manda_uma_foto_com_ficha_e_texto_embaixo(self):
        self.modo("automatico")
        v = novo_veiculo(modelo="Ka", marca="Ford", versao="SE 1.0")
        l, _ = lead_com_mensagem("Manda foto do Ka", quando=SEG_20H - timedelta(minutes=1))
        falso = Falso(chama("enviar_fotos", id=v.pk, modelo="Ka", ano=v.ano), fala("Olha ele aí! Gostou?"))
        with mock.patch("captacao.mensagens_carro.fotos_do_carro", return_value=[mock.Mock(pk=7), mock.Mock(pk=8)]):
            self.assertEqual(ia.rodar(SEG_20H, falso), "automatica")
            s = SugestaoIA.objects.get()
            with mock.patch("captacao.whatsapp.enviar_texto") as txt, mock.patch("captacao.whatsapp.enviar_imagem") as img:
                self.assertEqual(ia.rodar(s.enviar_em + timedelta(seconds=1), Falso()), "enviada")
        txt.assert_not_called()
        img.assert_called_once()
        legenda = img.call_args.args[2]
        for parte in ("*Ford Ka*", "Versão: SE 1.0", f"Ano: {v.ano}", "Motor: 1.0", "Olha ele aí! Gostou?"):
            self.assertIn(parte, legenda)
        self.assertTrue(legenda.endswith("Gostou?"))

    def test_motor_so_aparece_se_estiver_no_cadastro(self):
        self.assertEqual(ia_guardas.motor(novo_veiculo(versao="LT2")), "")
        self.assertEqual(ia_guardas.motor(novo_veiculo(versao="TURBO LT 1.0 AUT")), "1.0 Turbo")

    def test_automatico_na_janela_envia_depois_do_atraso(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem(quando=SEG_20H - timedelta(minutes=1))
        self.assertEqual(ia.rodar(SEG_20H, Falso(fala("Oi, Maria! Ainda está de olho no Argo?"))), "automatica")
        s = SugestaoIA.objects.get()
        self.assertEqual(s.status, "aguardando")
        with mock.patch(ROTA, return_value=resposta_ok()):
            self.assertEqual(ia.rodar(s.enviar_em + timedelta(seconds=1), Falso()), "enviada")
        s.refresh_from_db()
        self.assertEqual(s.status, "automatica")
        saida = l.mensagens_wa.get(direcao="out")
        self.assertEqual(saida.origem, "ia")
        self.assertTrue(saida.automatica)

    def test_a_qualquer_hora_responde_sozinha_de_dia_e_so_sugere_fora_do_horario(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))
        self.assertEqual(ia.rodar(SEG_10H, Falso(fala("Oi, Maria!"))), "sugestao")           # 10h, só no horário: apenas sugere
        SugestaoIA.objects.all().delete()
        c = ConfigIA.obter()
        c.auto_sempre = True
        c.save()
        self.assertEqual(ia.rodar(SEG_10H, Falso(fala("Oi, Maria!"))), "automatica")         # a qualquer hora: sai sozinha
        self.assertEqual(SugestaoIA.objects.get().status, "aguardando")

    def test_humano_respondeu_antes_cancela_o_envio(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem(quando=SEG_20H - timedelta(minutes=1))
        ia.rodar(SEG_20H, Falso(fala("oi")))
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", texto="Oi, sou o João", criado_em=SEG_20H, usuario=None)
        s = SugestaoIA.objects.get()
        with mock.patch(ROTA) as rota:
            ia.rodar(s.enviar_em + timedelta(seconds=1), Falso())
            rota.assert_not_called()
        s.refresh_from_db()
        self.assertEqual(s.status, "descartada")

    def enviar(self, falso=None):
        s = SugestaoIA.objects.latest("pk")
        with mock.patch(ROTA, return_value=resposta_ok()):
            return ia.rodar(s.enviar_em + timedelta(seconds=1), falso or Falso())

    def test_aviso_de_repasse_chega_ao_cliente(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem("Tem desconto?", quando=SEG_20H - timedelta(minutes=1))
        ia.rodar(SEG_20H, Falso(chama("chamar_atendente", motivo="pediu desconto", resumo="Argo"), fala("Vou chamar o consultor!")))
        self.assertEqual(self.enviar(), "enviada")
        self.assertEqual(l.mensagens_wa.get(direcao="out").texto, "Vou chamar o consultor!")

    def test_depois_do_repasse_responde_ate_alguem_assumir(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem("E aí?", quando=SEG_20H - timedelta(minutes=1))
        Lead.objects.filter(pk=l.pk).update(ia_passou_em=SEG_20H - timedelta(minutes=10))
        falso = Falso(chama("chamar_atendente", motivo="cobrou", resumo="espera"), fala("O consultor já foi avisado."))
        self.assertEqual(ia.rodar(SEG_20H, falso), "automatica")
        self.assertIn("VOCÊ JÁ PASSOU", falso.vistos[0][0])
        l.refresh_from_db()
        self.assertEqual(l.ia_passou_em, SEG_20H - timedelta(minutes=10))     # a espera não recomeça
        self.assertEqual(self.enviar(), "enviada")

    def test_depois_que_alguem_assume_a_ia_se_cala(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem("Obrigado", quando=SEG_20H - timedelta(minutes=1))
        Lead.objects.filter(pk=l.pk).update(ia_passou_em=SEG_20H - timedelta(hours=10), ia_modo="automatico")
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", texto="Sou o João", criado_em=SEG_20H - timedelta(hours=9))
        self.assertIsNone(ia.rodar(SEG_20H, Falso()))

    def test_modelo_fora_do_ar_no_automatico_avisa_o_cliente_e_passa(self):
        self.modo("automatico")
        l, _ = lead_com_mensagem(quando=SEG_20H - timedelta(minutes=1))

        class Quebrado:
            def turno(self, *a):
                raise ia.ErroIA("fora do ar")
        self.assertEqual(ia.rodar(SEG_20H, Quebrado()), "automatica")
        l.refresh_from_db()
        self.assertIsNotNone(l.ia_passou_em)
        self.assertEqual(self.enviar(), "enviada")
        self.assertEqual(l.mensagens_wa.get(direcao="out").texto, ia.AVISO_REPASSE)

    def test_nao_responde_lead_pausado_nem_que_pediu_para_parar(self):
        self.modo("sugerir")
        lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1), ia_pausada=True)
        lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1), telefone="5581988887777", nao_contatar=True)
        self.assertIsNone(ia.rodar(SEG_10H, Falso()))

    def test_atendente_recente_bloqueia_a_ia(self):
        self.modo("sugerir")
        l, m = lead_com_mensagem(quando=SEG_10H - timedelta(minutes=30))
        u = get_user_model().objects.create_user("ana")
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", texto="oi", usuario=u, criado_em=SEG_10H - timedelta(minutes=20))
        WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="in", texto="quero ver", criado_em=SEG_10H - timedelta(minutes=2))
        self.assertIsNone(ia.rodar(SEG_10H, Falso()))

    def test_falha_do_modelo_registra_e_nao_repete(self):
        self.modo("sugerir")
        lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))

        class Quebrado:
            def turno(self, *a):
                raise ia.ErroIA("fora do ar")
        self.assertEqual(ia.rodar(SEG_10H, Quebrado()), "falhou")
        self.assertEqual(SugestaoIA.objects.get().status, "falhou")
        self.assertIsNone(ia.rodar(SEG_10H, Quebrado()))

    def test_ferramentas_rodam_no_meio_da_resposta(self):
        self.modo("sugerir")
        l, _ = lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))
        falso = Falso(chama("salvar_qualificacao", pagamento="financiado"), fala("Anotado! Tem carro na troca?"))
        ia.rodar(SEG_10H, falso)
        l.refresh_from_db()
        self.assertEqual(l.respostas["pagamento"], "financiado")
        self.assertEqual(SugestaoIA.objects.get().passos[0]["ferramenta"], "salvar_qualificacao")

    def test_registrar_envio_marca_usada_ou_editada(self):
        self.modo("sugerir")
        l, _ = lead_com_mensagem(quando=SEG_10H - timedelta(minutes=1))
        ia.rodar(SEG_10H, Falso(fala("Oi, Maria!")))
        s = SugestaoIA.objects.get()
        ia.registrar_envio(s.pk, "Oi, Maria! Tudo bem?")
        s.refresh_from_db()
        self.assertEqual(s.status, "editada")


@override_settings(GEMINI_API_KEY="k", **API)
class TelasTests(TestCase):
    def setUp(self):
        conectar_wa()
        self.u = get_user_model().objects.create_superuser("adm", password="x")
        self.client.force_login(self.u)

    def test_tela_de_configuracao_salva_modo_horarios_e_nova_versao_do_prompt(self):
        r = self.client.get("/ia/")
        self.assertContains(r, "IA de atendimento")
        r = self.client.post("/ia/", {"modo": "sugerir", "auto_das": "19", "auto_ate": "5", "visita_de": "9", "visita_ate": "17",
                                       "visita_ate_sabado": "13", "vagas_por_horario": "3", "antecedencia_h": "1", "max_trocas": "8",
                                       "prompt": "Novo prompt", "nota": "teste"})
        self.assertEqual(r.status_code, 302)
        c = ConfigIA.obter()
        self.assertEqual((c.modo, c.auto_das, c.visita_ate_sabado, c.auto_domingo), ("sugerir", 19, 13, False))
        self.assertEqual(ia.prompt_ativo().texto, "Novo prompt")
        self.assertEqual(ia.prompt_ativo().versao, 2)

    def test_botoes_de_modo_ligam_a_ia_na_hora_sem_mexer_no_resto(self):
        c = ConfigIA.obter()
        c.auto_das, c.visita_ate = 19, 17
        c.save()
        r = self.client.post("/ia/", {"acao": "modo", "modo": "sempre"})
        self.assertEqual(r.status_code, 302)
        c.refresh_from_db()
        self.assertEqual((c.modo, c.auto_sempre, c.auto_das, c.visita_ate), ("automatico", True, 19, 17))
        self.assertTrue(c.na_janela_automatica(SEG_10H))
        self.client.post("/ia/", {"acao": "modo", "modo": "horario"})
        c.refresh_from_db()
        self.assertEqual((c.modo, c.auto_sempre, c.auto_das), ("automatico", False, 19))
        self.assertFalse(c.na_janela_automatica(SEG_10H))
        self.client.post("/ia/", {"acao": "modo", "modo": "sugerir"})
        c.refresh_from_db()
        self.assertEqual((c.modo, c.auto_das, c.visita_ate), ("sugerir", 19, 17))
        self.client.post("/ia/", {"acao": "modo", "modo": "desligado"})
        c.refresh_from_db()
        self.assertEqual(c.modo, "desligado")
        self.client.post("/ia/", {"acao": "modo", "modo": "qualquer-coisa"})                    # valor inválido não muda nada
        c.refresh_from_db()
        self.assertEqual(c.modo, "desligado")

    def test_pagina_mostra_o_estado_e_o_cartao_das_configuracoes(self):
        self.client.post("/ia/", {"acao": "modo", "modo": "sempre"})
        r = self.client.get("/ia/")
        self.assertContains(r, "IA respondendo sozinha")
        self.assertContains(r, "a qualquer dia e hora")
        self.assertContains(r, 'href="/ia/"')                                                  # aba "IA de atendimento"
        self.assertContains(self.client.get("/configuracoes/"), "Responde sozinha, a qualquer hora")
        c = ConfigIA.obter()
        c.modo, c.auto_sempre, c.auto_das, c.auto_ate, c.auto_domingo = "automatico", False, 8, 8, False      # janela vazia: sempre fora do horário
        c.save()
        self.assertContains(self.client.get("/ia/"), "IA em espera")
        self.assertContains(self.client.get("/configuracoes/"), "Responde sozinha, só no horário")
        self.client.post("/ia/", {"acao": "modo", "modo": "desligado"})
        self.assertContains(self.client.get("/ia/"), "IA desligada")

    def test_limites_dos_numeros_da_tela(self):
        self.client.post("/ia/", {"acao": "config", "max_trocas": "40", "antecedencia_h": "48", "vagas_por_horario": "20", "visita_de": "99"})
        c = ConfigIA.obter()
        self.assertEqual((c.max_trocas, c.antecedencia_h, c.vagas_por_horario, c.visita_de), (40, 48, 20, 23))

    def test_chat_mostra_sugestao_e_envio_registra_o_uso(self):
        c = ConfigIA.obter(); c.modo = "sugerir"; c.save()
        l, m = lead_com_mensagem()
        s = SugestaoIA.objects.create(lead=l, gatilho=m, texto="Oi, Maria!", status="pendente")
        self.assertContains(self.client.get(f"/conversas/{l.pk}/"), "Sugestão da IA")
        with mock.patch(ROTA, return_value=resposta_ok()):
            self.client.post(f"/conversas/{l.pk}/enviar/", {"texto": "Oi, Maria!", "sugestao": str(s.pk)})
        s.refresh_from_db()
        self.assertEqual(s.status, "usada")

    def test_descartar_e_pausar(self):
        c = ConfigIA.obter(); c.modo = "sugerir"; c.save()
        l, m = lead_com_mensagem()
        s = SugestaoIA.objects.create(lead=l, gatilho=m, texto="Oi", status="pendente")
        self.client.post(f"/conversas/{l.pk}/acao/ia_descartar/")
        s.refresh_from_db()
        self.assertEqual(s.status, "descartada")
        self.client.post(f"/conversas/{l.pk}/acao/ia_pausar/")
        l.refresh_from_db()
        self.assertTrue(l.ia_pausada)

    def test_configuracoes_mostra_o_cartao(self):
        self.assertContains(self.client.get("/configuracoes/"), "IA de atendimento")


@override_settings(GEMINI_API_KEY="k", **API)
class MelhoriasTests(TestCase):
    def setUp(self):
        self.u = get_user_model().objects.create_superuser("adm", password="x")
        self.client.force_login(self.u)

    def corrigidas(self, n=3):
        for i in range(n):
            l, m = lead_com_mensagem(f"quanto fica a entrada {i}?", telefone=f"558188880{i:03d}")
            SugestaoIA.objects.create(lead=l, gatilho=m, texto="Ótima pergunta!", final="Depende do carro, qual você viu?", status="editada")

    def test_poucos_exemplos_nao_geram_sugestao(self):
        self.corrigidas(2)
        self.assertEqual(ia.analisar(chamar=lambda s, p: [{"titulo": "x", "regra": "y"}]), 0)

    def test_analise_aprovacao_cria_nova_versao_do_prompt(self):
        from captacao.models import MelhoriaIA
        self.corrigidas()
        n = ia.analisar(chamar=lambda s, p: [{"titulo": "Sem elogio vazio", "regra": "Não elogie a pergunta; responda direto.", "motivo": "3 edições"}])
        self.assertEqual(n, 1)
        self.assertEqual(ia.analisar(chamar=lambda s, p: [{"titulo": "Sem elogio vazio", "regra": "Não elogie a pergunta; responda direto."}]), 0)   # não repete
        self.assertContains(self.client.get("/ia/sugestoes/"), "Sem elogio vazio")
        m = MelhoriaIA.objects.get()
        self.client.post("/ia/sugestoes/", {"acao": "aprovar", "id": m.pk, "regra": "Responda direto, sem elogiar."})
        m.refresh_from_db()
        self.assertEqual(m.status, "aprovada")
        atual = ia.prompt_ativo()
        self.assertEqual(atual.versao, m.prompt_versao)
        self.assertIn("Responda direto, sem elogiar.", atual.texto)
        self.assertIn(ia.MARCA_REGRAS, atual.texto)

    def test_analise_tambem_le_o_que_a_equipe_escreve(self):
        l = Lead.objects.create(nome="Maria", telefone="5581999998888")
        def troca(pergunta, resposta, origem="", automatica=False, minutos=0):
            quando = timezone.now() - timedelta(hours=2, minutes=minutos)
            WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="in", texto=pergunta, criado_em=quando)
            return WhatsAppMensagem.objects.create(lead=l, telefone=l.telefone, direcao="out", texto=resposta, origem=origem, automatica=automatica,
                                                   tipo="text", status="sent", criado_em=quando + timedelta(minutes=1))
        troca("tem Onix? meu fone 81 99999-1234", "Oi! Temos sim, quer passar aqui hoje pra ver?", minutos=40)
        troca("e a entrada?", "Fechou, vou ver aqui pra você, um minutinho", origem="celular", minutos=30)
        troca("e o valor?", "Mensagem de follow-up da sequência", origem="followup", minutos=20)
        troca("qual horario?", "Resposta automática da própria IA aqui", automatica=True, minutos=10)
        pares = ia.respostas_da_equipe(timezone.now() - timedelta(days=2))
        self.assertEqual([p["equipe_respondeu"] for p in pares], ["Fechou, vou ver aqui pra você, um minutinho", "Oi! Temos sim, quer passar aqui hoje pra ver?"])
        self.assertIn("[telefone]", pares[1]["cliente_disse"])
        vistos = {}
        self.assertEqual(ia.analisar(chamar=lambda s, p: vistos.update(pedido=p) or []), 0)          # 2 respostas: pouco material
        for i in range(9):
            troca(f"pergunta {i}", f"Resposta da equipe numero {i} aqui", minutos=50 + 3 * i)
        ia.analisar(chamar=lambda s, p: vistos.update(sistema=s, pedido=p) or [{"titulo": "Tom da equipe", "regra": "Fale curto e com um emoji."}])
        self.assertIn("equipe_respondeu", vistos["pedido"])
        self.assertIn("soar como uma pessoa da equipe", vistos["sistema"])

    def _msg(self, lead, direcao, texto="", minutos=0, **kw):
        return WhatsAppMensagem.objects.create(lead=lead, telefone=lead.telefone, direcao=direcao, texto=texto,
                                               criado_em=timezone.now() - timedelta(minutes=minutos), **kw)

    def test_equipe_em_pedacos_e_audio_transcrito_dos_dois_lados(self):
        l = Lead.objects.create(nome="Ana", telefone="5581999997777")
        self._msg(l, "in", "oi", 60)
        self._msg(l, "in", "tem argo?", 59)
        self._msg(l, "out", "Oi, Ana! Temos sim", 58, status="sent")
        self._msg(l, "out", "[áudio]", 57, tipo="audio", origem="celular", status="sent", transcricao="o argo tá aqui, quer vir ver amanhã?")
        self._msg(l, "in", "[áudio]", 30, tipo="audio", transcricao="e aceita moto na troca?")
        self._msg(l, "out", "Aceitamos sim! Me manda o modelo e o ano dela", 29, status="sent")
        self._msg(l, "out", "[áudio]", 28, tipo="audio", origem="celular", status="sent")      # ainda sem transcrição: fica de fora
        pares = ia.respostas_da_equipe(timezone.now() - timedelta(days=1))
        self.assertEqual(pares, [
            {"cliente_disse": "(áudio) e aceita moto na troca?", "equipe_respondeu": "Aceitamos sim! Me manda o modelo e o ano dela"},
            {"cliente_disse": "oi\ntem argo?", "equipe_respondeu": "Oi, Ana! Temos sim\n(áudio) o argo tá aqui, quer vir ver amanhã?"},
        ])

    def test_comparacoes_trazem_o_que_a_equipe_fez_no_lugar_da_ia(self):
        l = Lead.objects.create(nome="Ana", telefone="5581999997777")
        def sugestao(pergunta, minutos, status, texto="Ótima pergunta! Vou ver para você.", final=""):
            gatilho = self._msg(l, "in", pergunta, minutos)
            return SugestaoIA.objects.create(lead=l, gatilho=gatilho, texto=texto, final=final, status=status,
                                             criado_em=gatilho.criado_em + timedelta(seconds=10))
        sugestao("qual a entrada?", 90, "pendente")
        self._msg(l, "out", "A entrada depende do banco, mas a partir de 20% já dá", 88, status="sent")
        sugestao("aceita cartão?", 80, "descartada", texto="Aceitamos sim no cartão!")
        sugestao("e a garantia?", 70, "expirada", texto="Tem garantia sim.")
        self._msg(l, "in", "oi??", 69)                                          # o cliente escreveu de novo antes de alguém responder
        sugestao("posso ir sábado?", 60, "editada", texto="Pode sim!", final="Pode sim, sábado até as 17h")
        self._msg(l, "out", "Pode sim, sábado até as 17h", 59, status="sent")     # saiu da sugestão: não conta como resposta da equipe
        mat = ia.material_da_analise()
        feitos = {c["cliente_disse"]: c["atendente_fez"] for c in mat["comparacoes"]}
        self.assertEqual(feitos, {
            "qual a entrada?": "não usou a sugestão e respondeu: A entrada depende do banco, mas a partir de 20% já dá",
            "aceita cartão?": "descartou",
            "posso ir sábado?": "editou e enviou: Pode sim, sábado até as 17h",
        })
        self.assertEqual([p["equipe_respondeu"] for p in mat["respostas_da_equipe"]], ["A entrada depende do banco, mas a partir de 20% já dá"])

    def test_conversa_perdida_entra_com_o_motivo(self):
        l = Lead.objects.create(nome="Ana", telefone="5581999997777", etapa="perdido", motivo_perda="preco")
        self._msg(l, "in", "quanto é o argo?", 30)
        self._msg(l, "out", "Oi, Ana! Está 59.900, quer vir ver?", 29, status="sent")
        self._msg(l, "in", "achei caro", 20)
        conversas = ia.material_da_analise()["conversas_com_resultado"]
        self.assertEqual(len(conversas), 1)
        self.assertEqual(conversas[0]["resultado"], "perdido (Preço)")
        self.assertIn("cliente: achei caro", conversas[0]["conversa"])
        self.assertIn("equipe: Oi, Ana!", conversas[0]["conversa"])

    def test_analise_manda_as_recusadas_e_nao_repete_regra_que_ja_existe(self):
        from captacao.models import MelhoriaIA, PromptIA
        self.corrigidas()
        PromptIA.objects.create(versao=1, texto=ia.PROMPT_PADRAO + f"\n\n{ia.MARCA_REGRAS}\n- Pergunte se é compra ou troca.")
        MelhoriaIA.objects.create(titulo="CPF", regra="Peça o CPF do cliente para simular.", status="recusada")
        vistos = {}
        n = ia.analisar(chamar=lambda s, p: vistos.update(pedido=p) or [
            {"titulo": "a", "regra": "Pergunte se é compra ou troca!"},
            {"titulo": "b", "regra": "Peça o CPF do cliente para simular"},
            {"titulo": "c", "regra": "Responda em até duas linhas."}, "lixo"])
        self.assertEqual(n, 1)
        self.assertEqual(MelhoriaIA.objects.filter(status="pendente").get().titulo, "c")
        self.assertIn("REGRAS JÁ RECUSADAS", vistos["pedido"])
        self.assertIn("Peça o CPF do cliente para simular.", vistos["pedido"])
        self.assertNotIn("audios_da_equipe", vistos["pedido"])

    def test_recusar_nao_mexe_no_prompt(self):
        from captacao.models import MelhoriaIA
        m = MelhoriaIA.objects.create(titulo="t", regra="r")
        antes = ia.prompt_ativo().versao
        self.client.post("/ia/sugestoes/", {"acao": "recusar", "id": m.pk})
        m.refresh_from_db()
        self.assertEqual((m.status, ia.prompt_ativo().versao), ("recusada", antes))


@override_settings(GEMINI_API_KEY="k")
class TravasTests(TestCase):
    def test_nao_manda_foto_de_outro_carro(self):
        onix = novo_veiculo(modelo="Onix", marca="Chevrolet")
        tracker = novo_veiculo(modelo="Tracker", marca="Chevrolet")
        l, _ = lead_com_mensagem("quero foto do Onix", carro_texto="")
        with mock.patch("captacao.mensagens_carro.fotos_do_carro", return_value=[mock.Mock(pk=1)]):
            self.assertIn("outro carro", ia.executar("enviar_fotos", {"id": tracker.pk, "modelo": "Onix", "ano": onix.ano}, l)["erro"])
            self.assertIn("não foi citado", ia.executar("enviar_fotos", {"id": tracker.pk, "modelo": "Tracker", "ano": tracker.ano}, l)["erro"])
            self.assertTrue(ia.executar("enviar_fotos", {"id": onix.pk, "modelo": "Onix", "ano": onix.ano}, l)["ok"])

    def test_busca_aceita_modelo_e_ano_juntos(self):
        v = novo_veiculo(modelo="Onix", marca="Chevrolet")
        l, _ = lead_com_mensagem()
        self.assertEqual(ia.executar("buscar_estoque", {"termo": f"Onix {v.ano}"}, l)["total"], 1)

    def test_ficha_tecnica_inventada_e_reescrita(self):
        l, _ = lead_com_mensagem("ele é quantos cilindros?")
        falso = Falso(fala("Ele tem motor 3 cilindros."), fala("Boa pergunta! Vou confirmar o motor com o consultor para você."))
        texto, _ = ia.gerar(l, falso)
        self.assertNotIn("3 cilindros", texto)
        self.assertIn("confirmar", texto)

    def test_ficha_inventada_duas_vezes_vira_resposta_segura(self):
        l, _ = lead_com_mensagem("ele faz quanto por litro?")
        texto, _ = ia.gerar(l, Falso(fala("Faz 14 km/l na cidade."), fala("O consumo é de 14 km/l.")))
        self.assertEqual(texto, ia_guardas.RESPOSTA_SEGURA)
