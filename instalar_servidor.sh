#!/usr/bin/env bash
# Instala o actualiza el bot en el servidor Linux (Ubuntu) y lo deja como servicio 24/7.
# Lo ejecuta subir_al_servidor.bat automáticamente; también se puede correr a mano:
#   bash ~/FinanzasPareja/instalar_servidor.sh
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"
USUARIO="$(whoami)"

echo "==> Instalando Python (solo la primera vez tarda)..."
if ! python3 -m venv --help >/dev/null 2>&1 || ! dpkg -s python3-venv >/dev/null 2>&1; then
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv
fi

echo "==> Preparando entorno..."
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "==> Revisando que todo funcione..."
.venv/bin/python -W ignore pruebas.py >/tmp/pruebas_bot.log 2>&1 || { cat /tmp/pruebas_bot.log; echo "Fallaron las pruebas"; exit 1; }

echo "==> Configurando servicio..."
sudo tee /etc/systemd/system/finanzas-bot.service >/dev/null <<SERVICIO
[Unit]
Description=Bot de finanzas en pareja
After=network-online.target
Wants=network-online.target

[Service]
User=${USUARIO}
WorkingDirectory=${DIR}
ExecStart=${DIR}/.venv/bin/python bot.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
SERVICIO
sudo systemctl daemon-reload
sudo systemctl enable -q finanzas-bot
sudo systemctl restart finanzas-bot
sleep 5

if systemctl is-active --quiet finanzas-bot; then
  echo ""
  echo "✅ El bot está corriendo en la nube."
  sudo journalctl -u finanzas-bot -n 8 --no-pager -o cat
else
  echo "❌ El bot no arrancó. Últimos mensajes:"
  sudo journalctl -u finanzas-bot -n 30 --no-pager -o cat
  exit 1
fi
