#!/usr/bin/env bash
# Instala (ou atualiza) a Evolution API do CRM e o worker do WhatsApp. Rode como root:
#   bash /opt/adcrm/deploy/evolution/instalar.sh
# As chaves são geradas aqui no servidor e ficam só em /opt/evolution/.env e /opt/adcrm/.env (não aparecem na tela).
set -euo pipefail
APP=/opt/adcrm
DIR=/opt/evolution

docker compose version >/dev/null || { echo "Falta o 'docker compose' neste servidor."; exit 1; }
install -d -m 700 "$DIR"
cp "$APP/deploy/evolution/docker-compose.yml" "$DIR/"
if [ ! -f "$DIR/.env" ]; then
  umask 077
  { echo "EVOLUTION_API_KEY=$(openssl rand -hex 32)"
    echo "EVOLUTION_DB_PASSWORD=$(openssl rand -hex 24)"
    echo "EVOLUTION_WEBHOOK_TOKEN=$(openssl rand -hex 32)"; } > "$DIR/.env"
  umask 022
fi
chmod 600 "$DIR/.env"

# leva ao CRM o que ele precisa (substitui linhas antigas; o resto do .env fica como está)
valor() { grep -E "^$1=" "$DIR/.env" | cut -d= -f2-; }
cp -p "$APP/.env" "/root/backups/env_antes_whatsapp_$(date +%Y%m%d_%H%M%S)"
sed -i -E '/^(EVOLUTION_URL|EVOLUTION_API_KEY|EVOLUTION_INSTANCIA|EVOLUTION_WEBHOOK_TOKEN)=/d' "$APP/.env"
[ -z "$(tail -c1 "$APP/.env")" ] || echo >> "$APP/.env"
{ echo "EVOLUTION_URL=http://127.0.0.1:8080"
  echo "EVOLUTION_API_KEY=$(valor EVOLUTION_API_KEY)"
  echo "EVOLUTION_INSTANCIA=topcar"
  echo "EVOLUTION_WEBHOOK_TOKEN=$(valor EVOLUTION_WEBHOOK_TOKEN)"; } >> "$APP/.env"

(cd "$DIR" && docker compose up -d)

cp "$APP/deploy/adcrm-whatsapp.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable adcrm-whatsapp
systemctl restart adcrm-web adcrm-telegram adcrm-whatsapp

echo "Esperando a Evolution responder..."
for _ in $(seq 1 60); do
  curl -fsS -o /dev/null http://127.0.0.1:8080/ && { echo "Evolution no ar. Abra o CRM > Configurações > WhatsApp e leia o QR Code."; exit 0; }
  sleep 3
done
echo "A Evolution não respondeu. Veja: cd $DIR && docker compose logs --tail 80 evolution-api"
exit 1
