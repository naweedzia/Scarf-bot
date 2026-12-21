#!/usr/bin/env bash
# اجرای ربات در Termux یا هر لینوکس — بدون سرور و بدون وبهوک (polling)
cd "$(dirname "$0")" || exit 1
if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi
exec python bot.py
