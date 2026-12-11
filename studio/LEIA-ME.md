# Studio (motor de vídeo e conteúdo)

Serviço Flask (waitress) em segundo plano. **As telas ficam no CRM**: menu **Studio** (Mesa de trabalho, Carros e takes, Esteira e vídeos, Modelos visuais, Copy dos Reels) e **Conteúdo** (Semana, Postagens).
O editor de vídeo (canvas) abre dentro do CRM em `?embed=editor`; a UI antiga do Studio não tem mais menu próprio.

- **Dados** fora do git: `STUDIO_DADOS` (padrão `studio/dados`; servidor `/var/lib/adcrm-studio`).
- **Estoque/fotos**: do CRM (`CRM_URL` + `STUDIO_TOKEN` → `/api/studio-estoque/`). O CRM fala com o Studio de servidor a servidor (cabeçalho `X-Studio-Token`).
- **Esteira** (CRM: Studio > Esteira): Reels começa pelo roteiro e espera os takes; Stories e dinâmicas só para carros com takes; em cada peça escolhe-se quem edita (Studio ou editor) e o editor devolve o vídeo exportado (`?peca=`) ou "Finalizar vídeo".
- **Motor de conteúdo** (`conteudo.py`): Stories (oferta, curiosidade, vitrine, detalhes, movimento), Reels de tour guiado editado dos takes, roteiro de gravação
  (imprimível) e cronograma semanal (Stories 2×/dia, Reels seg/qua/sex). Só dados reais do carro; preço nunca na 1ª cena; CTA sempre WhatsApp.
- **Produção** (`produtor.py`): FFmpeg + Pillow, logo oficial (`static/studio/logo.png`, copiada para a Marca na 1ª vez), fila única (um vídeo por vez).
- **IA (Gemini)**: ideias por carro, roteiros do editor e análise dos takes. Sem cota, tudo que é automático continua funcionando (regras fixas).
- **Takes**: no disco do servidor; "apagar os takes" só com vídeo final pronto e confirmação.
- **Migrar os dados do ROUTE**: no ROUTE `python dados.py backup`; no servidor, com `STUDIO_DADOS`, `python dados.py restaurar arquivo.zip`.
- **Testes** (dentro de `studio/`): `../.venv/Scripts/python -m unittest test_studio`. Local: `python app.py` (porta 5000).

## Reorganização do Studio (2026-11-29)
- **Carros e takes** é onde se cria: sem takes → *Adicionar takes* e *Gerar roteiro* (Reels); com takes → *Criar story* (15 formatos: 8 dinâmicas com adesivo — você ficaria?, que parte é essa?, por fora ou por dentro?, qual item?, tem ou não tem?, quanto custa?, nota, caixinha — mais 3 motivos, ficha rápida, você sabia?, oferta, vitrine, detalhes, em movimento). Catálogo em `conteudo.CATALOGO_STORIES`, exposto em `/api/stories/catalogo`.
- **Roteiros**: um cartão por Reels gerado, com o que filmar e as falas de cada plano (imprimir, copiar as falas, enviar takes, montar no editor).
- **Editor** = montagem e validação: lista as peças com takes (Reels com takes prontos e Stories) e as edições em andamento; o passo final valida as regras da loja (preço fora da 1ª cena, WhatsApp, sem promessa de crédito, duração). Montagem livre por carro fica recolhida.
- **Trilhas abertas** (`trilhas.py`): com `JAMENDO_CLIENT_ID` (chave gratuita), o Studio baixa músicas do Jamendo só com licença CC BY/CC0 (uso comercial), a cada 24 h ou pelo botão "Buscar músicas novas"; guarda no máx. 36, o crédito do autor entra na legenda da peça.

## Editor fácil, biblioteca de áudio e voz (2026-11-29)
- **Editor** (CRM > Studio > Editor): escolher tipo e carro → cenas → fala → música → efeitos → vídeo. Rascunho automático (`edicao.py`); render em `produtor.py` com falas nos tempos certos,
  música com ducking e efeitos variados. O editor completo antigo ficou em "Editor avançado" (`/estudio/avancado/`).
- **Biblioteca** (`biblioteca.py`, `dados/biblioteca`): 12 músicas e 44 efeitos sintetizados (gerados na 1ª execução, ~30 s) + uploads do usuário (MP3/WAV licenciados). Revezamento: não repete o que saiu há pouco.
- **Locução** (`locucao.py`): 4 estilos (vinheta de venda, animado, premium, amigável), direção por papel da fala (abertura/corpo/preço/chamada) e tratamento de rádio. A voz roda em segundo plano
  (uma chamada por fala); a IA grátis é lenta e limitada, então falhas viram aviso e o vídeo ainda sai sem locução.
- **Esteira**: botão "Limpar esteira" (só o que está em andamento; vídeos prontos e postados ficam).

## Motor de conteúdo (2026-12-01)

Cadeia: **pesquisa → pauta → roteiro (pacote + variante) → trava de qualidade → produção (takes + voz + movimento) → checagem do vídeo → postagem → métrica → aprendizado.**

| Módulo | O que faz |
|---|---|
| `voz.py` | Voz **Edge TTS** (pt-BR neural, grátis, sem cota) com o **tempo de cada palavra**; estilos vinheta/animado/consultor/premium; reserva no Gemini TTS (`VOZ_MOTOR=gemini` força o Gemini). |
| `movimento.py` | Camada de texto animada quadro a quadro (a ideia do `engine.js` do Studio antigo, em Pillow): entradas sobe/desliza/pop, contador de preço, selo de garantia, flash e **legenda palavra por palavra sincronizada com a voz**. |
| `conteudo.py` | Roteiros com 6–7 cenas, 14 aberturas (cada uma com um tipo de gancho), textos de tela sorteados, garantia/vistoria antes do preço, 4 ritmos (relâmpago, vinheta, consultor, premium), imagem que acompanha o item falado. |
| `avaliador.py` | **Trava de qualidade** do roteiro (do Studio antigo): nota 0–100; itens críticos bloqueiam (preço na abertura, promessa de crédito, cena muda, sem WhatsApp no fim). |
| `qualidade.py` | **Checagem do vídeo pronto**: 1080x1920, áudio, duração, volume médio, sem estourar. |
| `playbook.py` | Regras de mercado (hipóteses com fontes), ganchos da pesquisa (Gemini; precisa de cota), classificador de gancho e ranking por **ritmo, tipo de gancho, tipo de vídeo e faixa de duração** a partir das métricas reais. |

Regras: a voz nunca recebe a direção de estilo no texto (os modelos leem em voz alta); a prévia aprovada e o vídeo gerado usam o mesmo roteiro (ritmo e abertura ficam gravados na peça); pesquisa e ranking tratam o que vem da internet como hipótese a testar.
Pendente (precisa de autorização/serviços): coletores de anúncios e Shorts (Playwright), métricas automáticas do Instagram (API oficial), deploy.

## Acabamento profissional (2026-12-01)
- **Cinco desenhos de texto** em rodízio (cartão, faixa de TV, etiquetas, minimalista, topo) + botão de WhatsApp pulsante na chamada final (`movimento.LAYOUTS`); cada vídeo começa num ponto diferente do rodízio.
- **Entradas animadas**: sobe, desliza, aparece, pop, zoom, revela; ficha do carro em chips que pulam em sequência; preço com contador + brilho que passa + flash.
- **Legenda em pílula** na cor da marca (palavra falada), fora do centro do carro (abaixo do meio; no layout "topo" desce mais).
- **Sem repetição**: nos cortes seguintes da mesma fala o cartão não volta (só uma etiqueta com o preço, se houver); títulos de tela de um vídeo nunca repetem (pools maiores, sorteio por variante).
- **Câmera e cor (ffmpeg)**: push-in, pull-out e punch de zoom por corte, contraste/saturação, nitidez e vinheta; logo sobre plaquinha escura.
- Bug conhecido do ffmpeg do Windows: `scale ... eval=frame` com expressão de subtração direta (`1.12-0.09*t`) derruba o processo (0xC0000005); usar `max(...)` (ver `_movimento_camera`).

## Música livre, visão e coletores (2026-12-01)
- **Músicas sem direitos autorais**: `trilhas.py` agora baixa do catálogo do Incompetech (Kevin MacLeod, CC BY 4.0, sem chave): só faixas alegres/energéticas por humor e bpm, nada sombrio. A renovação roda a cada 24 h e em `/api/biblioteca/trilhas/renovar`. O crédito vai sozinho na legenda do post. YouTube não é usado: baixar de lá fere os termos do site e a Audio Library não tem API.
- **OpenCV (`visao.py`)**: cada take é amostrado e recebe nota de nitidez/exposição/suavidade; os cortes usam os melhores trechos (cache em `dados/visao_cache.json`).
- **Playwright** instalado (Chromium headless) para os coletores de mercado, ainda não ligados.

## Mesa de trabalho e motor HTML (2026-12-09)
CRM > Studio abre na **Mesa de trabalho** (`/estudio/mesa/`): você pede o vídeo (carro, Story/Reels, objetivo, recado) e a equipe de agentes faz em sequência;
cada etapa aparece com resumo, tempo e detalhes. Postar e mexer na verba continuam só com o seu ok.

| Agente | Quando trabalha | O que faz |
|---|---|---|
| Estrategista | contínuo (a cada 6 h) e no pedido | ranking dos carros (pátio, takes, tempo sem vídeo) + números do CRM (leads e visitas 30 dias) e do playbook; define objetivo, ângulo e duração |
| Espião | contínuo (a cada 12 h) | coletor de mercado (`coletores.py`, só leitura, sem login): vídeos mais vistos, palavras que abrem os títulos, anúncios ativos |
| Copywriter | no pedido | falas, textos de tela e legenda dentro das regras da loja |
| Diretor de arte | no pedido / sob demanda | escolhe o modelo visual de cada cena (rodízio sem repetir) e **cria modelos novos** que ficam esperando aprovação |
| Revisor | no pedido (2×) | antes do render: regras, fatos da ficha e zonas do Instagram (devolve ao Copywriter até `MAX_RODADAS`); depois: confere o vídeo pronto |
| Editor | no pedido | voz, takes, trilha e render |

- **Fluxo**: `mesa.py` (fila própria, um trabalho por vez; estado em `STUDIO_DADOS/mesa/trabalhos/*.json`). "Aguardando você" → **Aprovar** cria a peça na Esteira (Prontos) com a data de postagem; também dá para pedir refazer a partir de um agente ou descartar.
- **Motor HTML** (`motor_html.py`, `html/runtime.js`, `html/base.css`, `html/modelos/*.html`): cada cena é um modelo HTML/CSS/JS 1080×1920 com papel (gancho, ficha, item, lista, preço, prova, condição, cta).
  O Chromium (Playwright) chama `Motor.seek(t)` quadro a quadro e tira PNG transparente; o FFmpeg põe a camada por cima do take (o carro nunca é alterado). Sem Chromium, volta para o motor Pillow (`movimento.py`).
- **Modelos da IA**: entram como "proposto" e só são usados depois que um gestor aprova em *Modelos visuais*. A validação barra rede, timers, `Date`/`performance`, `postMessage` etc. (`PROIBIDO_JS/CSS`) e o teste no Chromium confere zonas seguras e textos que cabem.
- **Prévia ao vivo no CRM**: iframe `sandbox="allow-scripts"` (origem opaca) + CSP `default-src 'none'`; a página conversa com a prévia só por `postMessage` (`{destino:"motor", acao}` ↔ `{origem:"motor", evento}`).
  Editar uma cena (modelo e textos) aparece na hora; salvar marca "Renderizar de novo" e bloqueia a aprovação até o vídeo ser refeito.
- **Cuidado (prévias)**: iframe que carrega fora da tela pode medir tudo 0×0; o runtime marca `E.semLayout` e remonta quando o palco ganha tamanho (senão o `M.caber` deixa o texto no tamanho máximo).
- **Servidor**: precisa do Chromium do Playwright (`sudo -u adcrm .venv/bin/python -m playwright install chromium` e, como root, `.venv/bin/python -m playwright install-deps chromium`). Sem ele a mesa mostra o aviso e o Espião fica "esperando navegador".
- **Testes**: `../.venv/Scripts/python -m unittest test_mesa` (no CRM: `captacao/tests/test_mesa.py`).
