#!/data/data/com.termux/files/usr/bin/bash
# اجرای خودکار ربات بعد از روشن شدن گوشی.
#
# نصب:
#   1) برنامه Termux:Boot را از F-Droid نصب و یک‌بار باز کنید.
#   2) mkdir -p ~/.termux/boot
#   3) cp ~/ziaei-telegram-shop/telegram-bot/termux-boot.sh ~/.termux/boot/ziaei-bot.sh
#   4) chmod +x ~/.termux/boot/ziaei-bot.sh
#   5) در تنظیمات اندروید، بهینه‌سازی باتری برای Termux و Termux:Boot را غیرفعال کنید.

termux-wake-lock || true

APP_DIR="$HOME/ziaei-telegram-shop/telegram-bot"
cd "$APP_DIR" || exit 1
mkdir -p logs

# اجرای ربات در یک نشست tmux تا با بستن ترمینال نمیرد
if command -v tmux >/dev/null 2>&1; then
  tmux has-session -t shop 2>/dev/null || \
    tmux new-session -d -s shop "cd '$APP_DIR' && bash keepalive.sh"
  echo "$(date '+%F %T') started tmux session 'shop'" >>"$APP_DIR/logs/boot.log"
else
  nohup bash keepalive.sh >/dev/null 2>&1 &
  echo "$(date '+%F %T') started with nohup (tmux نصب نیست)" >>"$APP_DIR/logs/boot.log"
fi
