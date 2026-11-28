# Studio (vídeos e conteúdo)

Serviço Flask (waitress) que roda ao lado do CRM e abre em `/studio/` (menu **Studio** do CRM).
Veio do projeto ROUTE e foi adaptado: estoque e fotos vêm do CRM (AutoCerto), login é o do CRM, fila de vídeo única.

- **Dados** ficam fora do git: `STUDIO_DADOS` (padrão `studio/dados`; no servidor `/var/lib/adcrm-studio`).
- **Estoque**: `CRM_URL` + `STUDIO_TOKEN` → `GET /api/studio-estoque/` do CRM (a cada 15 min e no botão de sincronizar).
- **Login**: o CRM (`/ir-studio/`) entrega o cookie `studio_login` (assinado com `STUDIO_TOKEN`, 12 h).
- **Fila**: um take/vídeo por vez (FFmpeg); análises da IA em paralelo, sem travar a fila.
- **Stories do dia**: `/api/sugestoes` (gerado pela rotina das 6h). Aprovar → fila → `produtor.py` gera o MP4.
- **Takes**: depois do vídeo final pronto, "apagar os takes" (confirmação) libera o disco.
- **Migrar os dados do ROUTE**: no ROUTE `python dados.py backup`; no servidor, com `STUDIO_DADOS` definido, `python dados.py restaurar arquivo.zip`.
- **Testes**: dentro de `studio/`: `../.venv/Scripts/python -m unittest test_studio`.
- Local: `python app.py` (porta 5000) com `STUDIO_URL=http://127.0.0.1:5000/studio/` no `.env`.
