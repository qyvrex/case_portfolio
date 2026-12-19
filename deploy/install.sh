#!/usr/bin/env bash
# Установка и обновление бота на VPS (Ubuntu/Debian). Запускать от root:
#   bash deploy/install.sh
# Первый запуск ставит Docker и создаёт .env. Повторный запуск подтягивает
# свежий код из GitHub и перезапускает контейнер.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/portfolio-bot}"
REPO_URL="${REPO_URL:-https://github.com/qyvrex/case_portfolio.git}"
NAME="portfolio-bot"

if ! command -v docker >/dev/null 2>&1; then
  echo "Ставлю Docker..."
  apt-get update -q
  apt-get install -y -q docker.io git
  systemctl enable --now docker
fi
command -v git >/dev/null 2>&1 || apt-get install -y -q git

if [ -d "$APP_DIR/.git" ]; then
  if [ -z "${INSTALL_UPDATED:-}" ]; then
    git -C "$APP_DIR" pull --ff-only
    # pull мог поменять этот самый скрипт: перезапускаемся, чтобы выполнить уже новую версию
    INSTALL_UPDATED=1 exec bash "$APP_DIR/deploy/install.sh" "$@"
  fi
else
  git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "Создал $APP_DIR/.env. Впиши BOT_TOKEN и ADMIN_ID (nano $APP_DIR/.env) и запусти скрипт ещё раз."
  exit 1
fi

# Форма заказа на сайте: API бота на 127.0.0.1:8081, наружу его отдаёт Caddy барбер-бота (/portfolio/)
grep -q '^API_PORT=' .env || echo 'API_PORT=8081' >> .env

docker build -q -t "$NAME" .
docker rm -f "$NAME" >/dev/null 2>&1 || true
# --network host: боту нужен только исходящий доступ к api.telegram.org.
# Так Docker не создаёт для него сеть и NAT-правила и не мешает VPN
# (Amnezia/XRay), если он стоит на этом же сервере.
# data/ с базой счетов лежит на диске сервера, поэтому переживает пересборку контейнера
mkdir -p "$APP_DIR/data"
docker run -d --name "$NAME" --restart unless-stopped --network host --env-file .env \
  -v "$APP_DIR/data:/app/data" "$NAME" >/dev/null
sleep 3
docker ps --filter "name=$NAME" --format "Контейнер {{.Names}}: {{.Status}}"
echo "Логи: docker logs -f $NAME"
API_PORT="$(grep '^API_PORT=' .env | tail -1 | cut -d= -f2)"
if [ "$API_PORT" != "0" ]; then
  if curl -fsS "http://127.0.0.1:$API_PORT/api/health" >/dev/null 2>&1; then
    echo "API заказов работает на 127.0.0.1:$API_PORT"
  else
    echo "API заказов пока не отвечает: docker logs $NAME"
  fi
fi
