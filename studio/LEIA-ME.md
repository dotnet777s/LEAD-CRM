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
