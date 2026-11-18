#!/usr/bin/env bash
# Instala o PromoBot num Ubuntu (Oracle Cloud) e registra como serviço 24h.
# Uso:  cd ~/promobot && bash install.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> Pacotes do sistema"
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip
sudo timedatectl set-timezone America/Sao_Paulo || true

# Máquinas de 1 GB (VM.Standard.E2.1.Micro) ficam mais estáveis com swap
if [ "$(free -m | awk '/^Mem:/{print $2}')" -lt 2000 ] && ! swapon --show | grep -q .; then
  echo "==> Criando 1 GB de swap"
  sudo fallocate -l 1G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

echo "==> Ambiente Python"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --upgrade pip
"$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"

echo "==> Testando a leitura de preços"
(cd "$DIR" && .venv/bin/python test_parsing.py) || echo "⚠️  Algum teste falhou (veja acima). O bot ainda pode ser usado."

if [ ! -f "$DIR/.env" ]; then
  cp "$DIR/.env.example" "$DIR/.env"
fi
chmod 600 "$DIR/.env"

echo "==> Serviço systemd"
sudo tee /etc/systemd/system/promobot.service > /dev/null <<EOF
[Unit]
Description=PromoBot (alertas de promocao no Telegram)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python bot.py
Restart=always
RestartSec=15
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable promobot

cat <<'EOF'

✅ Instalado. Próximos passos:
  1) nano .env                      (preencha API_ID, API_HASH, BOT_TOKEN)
  2) .venv/bin/python login.py      (login da sua conta, uma vez só)
  3) No Telegram, abra o seu bot e mande /start
  4) sudo systemctl start promobot
  5) journalctl -u promobot -f      (ver os logs; Ctrl+C para sair)
EOF
