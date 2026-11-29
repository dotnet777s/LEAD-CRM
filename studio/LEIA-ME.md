# Studio (motor de vídeo e conteúdo)

Serviço Flask (waitress) em segundo plano. **As telas ficam no CRM**: menu **Studio** (Hoje, Carros e takes, Roteiros, Editor) e **Conteúdo** (Semana, Postagens).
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
