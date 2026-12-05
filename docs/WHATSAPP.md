# WhatsApp pela Evolution API

## Como funciona

- A **Evolution API 2.3.8** roda em Docker no próprio servidor (`/opt/evolution`), com banco próprio, e só atende em
  `127.0.0.1:8080`. Versão fixa: a linha 2.4 exige ativação de licença.
- O CRM fala com ela por `captacao/evolution.py`. A Evolution entrega o que chega em `/whatsapp/webhook/`, com o
  cabeçalho `X-Webhook-Token`.
- O número é ligado em **Configurações > WhatsApp**, lendo o QR Code (só gestor).
- `adcrm-whatsapp` (`manage.py whatsapp_worker`) acompanha a conexão e faz os envios automáticos.

## O que o CRM faz

Receber e enviar texto, foto, vídeo, áudio de voz e documento; localização e contato recebidos; responder citando,
reagir, apagar para todos; marcas de entregue/lida; marcar como lida; mensagens enviadas pelo celular aparecem na
conversa; contato novo vira lead; "parar"/"sair" bloqueia os envios; aviso no Telegram se a conexão cair.

Fora: grupos, status, ligações, editar mensagem enviada, histórico anterior à conexão.

## Envios automáticos (`captacao/envios.py`)

Uma fila só, uma mensagem por vez, intervalo sorteado entre o mínimo e o máximo e teto em 24 h (Configurações >
Follow-up). Prioridade: agenda > programadas > follow-up > avisos > campanhas. O teto não vale para agenda e programadas.

Portais: o e-mail traz só os leads da OLX. Napista e Mobiauto são cadastrados à mão (Novo lead > origem) e entram
no mesmo follow-up dos demais. Etiquetas de origem: OLX, Napista, Mobiauto, Anúncio pago,
Landing page e Anúncio WhatsApp (clique em anúncio que abre a conversa).

Lead que chega por e-mail da OLX: o follow-up começa na hora, com o texto de primeiro contato (editável), e fura a
fila dos outros follow-ups. Só para e-mail recebido há menos de 2 h e contato novo (não repetido em 30 dias).

Follow-up automático (desligado até alguém ligar):

- só envia o que vencer depois de ligado; o atrasado (antes de ligar, ou mais de 24 h) continua como tarefa;
- espera se alguém da loja falou com o cliente nas últimas 24 h;
- para quando o cliente responde;
- falha: tenta de novo em 1 h e, na 3ª, pausa e anota no lead;
- sem resposta da Evolution a tempo, conta como enviada (nunca repete sozinho).

## Variáveis no `.env`

`EVOLUTION_URL`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCIA`, `EVOLUTION_WEBHOOK_TOKEN` e, opcional,
`EVOLUTION_WEBHOOK_URL` (padrão: `SITE_URL/whatsapp/webhook/`).

## Instalar no servidor

Depois do código atualizado e do `migrate`: `bash /opt/adcrm/deploy/evolution/instalar.sh` (gera as chaves no próprio
servidor). Logs: `cd /opt/evolution && docker compose logs --tail 80 evolution-api` e `journalctl -u adcrm-whatsapp`.

## Desligar

`systemctl disable --now adcrm-whatsapp`, `cd /opt/evolution && docker compose down` e apagar as linhas `EVOLUTION_*`
do `/opt/adcrm/.env`. O CRM volta a abrir o WhatsApp do celular.

## Riscos

Ligação não oficial: a Meta pode bloquear o número, principalmente com disparo em massa ou para quem nunca falou com a
loja. Comece com limite baixo e use campanha só com quem já conversou.
