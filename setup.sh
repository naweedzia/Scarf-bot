#!/usr/bin/env bash
# راه‌انداز اولیه ربات — توکن را از شما می‌گیرد و امن ذخیره می‌کند
set -u
cd "$(dirname "$0")" || exit 1

echo "=============================================="
echo " راه‌اندازی ربات فروشگاه روسری ضیایی"
echo "=============================================="
echo

if ! command -v python >/dev/null 2>&1; then
  echo "پایتون نصب نیست. در Termux این را بزنید:"
  echo "  pkg update && pkg install python -y"
  exit 1
fi

echo "۱) نصب پکیج‌ها..."
python -m pip install --upgrade pip >/dev/null 2>&1
python -m pip install -r requirements.txt || exit 1

echo
echo "۲) توکن ربات"
echo "   توکن قبلی را در BotFather با /revoke باطل کنید و توکن تازه بگیرید."
printf "   توکن جدید را بچسبانید و Enter بزنید (نمایش داده نمی‌شود): "
read -rs TOKEN
echo
if [ -z "$TOKEN" ]; then
  echo "توکن خالی بود. خارج می‌شوم."
  exit 1
fi
printf '%s' "$TOKEN" > bot_token.txt
chmod 600 bot_token.txt
unset TOKEN

echo
echo "۳) آیدی عددی مدیر"
echo "   اگر نمی‌دانید: ربات را یک‌بار اجرا کنید، در تلگرام /adminid بفرستید."
printf "   آیدی عددی (فقط رقم): "
read -r ADMIN_ID
if ! printf '%s' "$ADMIN_ID" | grep -Eq '^[0-9]+$'; then
  echo "آیدی باید فقط رقم باشد."
  exit 1
fi
printf '%s' "$ADMIN_ID" > admin_id.txt
chmod 600 admin_id.txt

echo
printf "۴) کلید هوش مصنوعی (اختیاری، Enter = رد کردن): "
read -rs AIKEY
echo
if [ -n "$AIKEY" ]; then
  printf '%s' "$AIKEY" > ai_key.txt
  chmod 600 ai_key.txt
  unset AIKEY
  echo "   ذخیره شد. پاسخ‌ها از مدل می‌آید."
else
  echo "   بدون کلید هم ربات کار می‌کند؛ دستیار از کاتالوگ پاسخ می‌دهد."
fi

echo
echo "۵) ساخت دیتابیس..."
python -c "import store; store.ensure_schema(); print('   آماده:', store.DB_PATH)" || exit 1

echo
echo "✅ همه‌چیز آماده است."
echo "اجرای ربات:  python bot.py"
echo "در تلگرام:    /start   و برای پنل:  /admin"
