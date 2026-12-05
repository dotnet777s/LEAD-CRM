#!/usr/bin/env bash
# Atualiza o ADCRM no servidor depois de um push no GitHub. Rode como root: bash /opt/adcrm/deploy/atualizar.sh
set -euo pipefail
APP_DIR=/opt/adcrm
U="sudo -u adcrm"

$U git -C "$APP_DIR" pull --ff-only
$U "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt" -q
$U "$APP_DIR/.venv/bin/python" "$APP_DIR/manage.py" migrate --noinput
$U "$APP_DIR/.venv/bin/python" "$APP_DIR/manage.py" collectstatic --noinput -v0
# serviço do Studio (instalado na primeira atualização que o traz)
if [ ! -f /etc/systemd/system/adcrm-studio.service ]; then
  install -d -o adcrm -g adcrm /var/lib/adcrm-studio
  apt-get install -y -qq fonts-dejavu-core >/dev/null || true
  cp "$APP_DIR/deploy/adcrm-studio.service" /etc/systemd/system/ && systemctl daemon-reload && systemctl enable adcrm-studio
  echo "ATENCAO: confira STUDIO_TOKEN, CRM_URL, STUDIO_URL e GEMINI_API_KEY no /opt/adcrm/.env e atualize o /etc/caddy/Caddyfile (deploy/Caddyfile)."
fi
systemctl restart adcrm-web adcrm-telegram adcrm-meta adcrm-portais adcrm-studio
if [ -f /etc/systemd/system/adcrm-whatsapp.service ]; then systemctl restart adcrm-whatsapp; fi
systemctl --no-pager --lines=0 status adcrm-web adcrm-telegram adcrm-meta adcrm-portais adcrm-studio | grep -E "●|Active"
