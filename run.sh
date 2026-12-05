#!/usr/bin/env bash
# Запуск на macOS/Linux: при первом запуске создаёт venv и ставит зависимости.
set -e
cd "$(dirname "$0")"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Создал .env. Открой его, впиши BOT_TOKEN от @BotFather и запусти ./run.sh ещё раз."
  exit 1
fi
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
exec .venv/bin/python -m bot
