#!/data/data/com.termux/files/usr/bin/bash
# اجرای همیشگی ربات در Termux: اگر کرش کند دوباره بالا می‌آید و همه‌چیز در bot.log ثبت می‌شود.
# استفاده:  bash keepalive.sh      (برای توقف: Ctrl+C یا کشتن همین اسکریپت)
cd "$(dirname "$0")" || exit 1
mkdir -p logs

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  echo "🔒 wakelock گرفته شد (پردازش در پس‌زمینه زنده می‌ماند)."
fi

LOG="logs/bot.log"
echo "=== شروع نگهبان ربات: $(date '+%F %T') ===" >>"$LOG"

while true; do
  echo "--- اجرای ربات: $(date '+%F %T') ---" >>"$LOG"
  python bot.py >>"$LOG" 2>&1
  code=$?
  if [ "$code" -eq 0 ]; then
    echo "ربات عادی بسته شد (کد ۰). نگهبان هم متوقف می‌شود." >>"$LOG"
    break
  fi
  echo "⚠️ ربات با کد $code بسته شد؛ ۱۰ ثانیه بعد دوباره اجرا می‌شود." >>"$LOG"
  sleep 10
done
