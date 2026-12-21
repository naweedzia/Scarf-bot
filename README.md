# ربات فروشگاه روسری ضیایی (بدون سرور، بدون وبهوک)

ربات کامل فروشگاه + پنل مدیریت، همه داخل خود تلگرام:

- **مشتری** با اکانت واقعی تلگرام خودش وارد می‌شود (`/start`) و همه‌چیز با همان آیدی ثبت می‌شود.
- **عکس محصول** با خود تلگرام آپلود می‌شود؛ ربات فقط `file_id` را ذخیره می‌کند (هیچ فایل یا سروری لازم نیست).
- **دیتابیس** یک فایل SQLite (`shop.db`) کنار کد است.
- **دریافت پیام‌ها** با long polling انجام می‌شود؛ نه دامنه لازم است، نه HTTPS، نه وبهوک.
- **پنل مدیر** داخل ربات: محصولات، دسته‌ها، سفارش‌ها، مشتریان، فاکتور، پرداخت، آمار، پیام همگانی، تنظیمات.

## فایل‌ها

| فایل | کار |
| --- | --- |
| `bot.py` | همه هندلرها، پنل مدیر و منوی مشتری |
| `store.py` | دیتابیس SQLite و منطق سفارش/فاکتور/پرداخت |
| `ai_helper.py` | دستیار هوشمند (اختیاری، با کلید Gemini) |
| `texts.py` | متن‌های فارسی |
| `config.py` | خواندن توکن/آیدی/کلید از محیط یا فایل |
| `db.py` | ساخت/ارتقای دیتابیس — `python db.py` |
| `setup.sh` | راه‌اندازی اولیه و ذخیره امن رمزها |
| `run.sh` | اجرای ربات |

## راه‌اندازی در Termux (اندروید)

```bash
pkg update && pkg install python -y
termux-wake-lock
cd ~/ziaeiscarfbot          # همان پوشه قبلی
# فایل‌های این پوشه (telegram-bot) را اینجا کپی کنید

bash setup.sh                # توکن + آیدی مدیر + کلید AI را می‌پرسد
python bot.py
```

سپس در تلگرام:

```
/start
/admin
```

## راه‌اندازی روی VPS لینوکس

```bash
sudo apt update && sudo apt install -y python3 python3-venv
cd ~/ziaeiscarfbot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
bash setup.sh
python bot.py
```

## امنیت (مهم)

- توکن/کلید را **هیچ‌وقت** داخل کد یا گیت نگذارید. `setup.sh` آن‌ها را در فایل‌های `chmod 600` می‌نویسد و
  `.gitignore` جلوی کامیت شدنشان را می‌گیرد.
- اگر توکن یا کلید جایی منتشر شد: در BotFather دستور `/revoke` و در Google AI Studio حذف کلید.
- فقط یک نسخه از ربات را اجرا کنید (اگر کد قبلی روی Termux در حال اجراست، ببندید).


## همیشه روشن نگه‌داشتن ربات

ربات با polling کار می‌کند؛ برای «همیشه روشن» فقط باید **یک پروسه در یک ماشین همیشه‌روشن** زنده بماند.

### الف) روی گوشی با Termux (رایگان)

```bash
pkg install tmux -y
cd ~/ziaei-telegram-shop/telegram-bot
bash keepalive.sh          # اگر کرش کند ۱۰ ثانیه بعد خودش بالا می‌آید + لاگ
```
در نشست جدا: `tmux new -s shop "bash keepalive.sh"` و خروج با `Ctrl+B` سپس `D`، برگشت با `tmux attach -t shop`.

موارد لازم اندروید (وگرنه اندروید پروسه را می‌کشد):

1. `termux-wake-lock` (داخل `keepalive.sh` خودکار اجرا می‌شود).
2. تنظیمات → برنامه‌ها → Termux → باتری → **بدون محدودیت / Unrestricted**.
3. اگر گوشی شیائومی/هواوی/سامسونگ است: قفل کردن Termux در «recents» و فعال‌کردن Autostart.
4. اجرای خودکار پس از روشن شدن گوشی: برنامه **Termux:Boot** را از F-Droid نصب کن و:
   ```bash
   mkdir -p ~/.termux/boot
   cp ~/ziaei-telegram-shop/telegram-bot/termux-boot.sh ~/.termux/boot/ziaei-bot.sh
   chmod +x ~/.termux/boot/ziaei-bot.sh
   ```
5. اندروید ۱۲+ گاهی «phantom process» را می‌کشد؛ یا با adb:
   `adb shell settings put global settings_enable_monitor_phantom_procs false`
   یا ربات را روی VPS/Docker ببر.

محدودیت گوشی: با قطع کامل اینترنت/باتری، ربات می‌خوابد. برای فروشگاه واقعی، گزینه ب یا ج بهتر است.

### ب) VPS ارزان (پیشنهاد برای فروشگاه واقعی)

```bash
sudo apt update && sudo apt install -y python3 python3-venv
sudo useradd -m -s /bin/bash botuser || true
sudo mkdir -p /opt/ziaei-telegram-shop && sudo chown -R botuser:botuser /opt/ziaei-telegram-shop
# فایل‌ها را در /opt/ziaei-telegram-shop/telegram-bot کپی کنید، سپس:
cd /opt/ziaei-telegram-shop/telegram-bot
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
bash setup.sh
sudo cp ziaei-bot.service /etc/systemd/system/ziaei-bot.service
sudo systemctl daemon-reload && sudo systemctl enable --now ziaei-bot
systemctl status ziaei-bot --no-pager
journalctl -u ziaei-bot -f        # لاگ زنده
```
سرویس با `Restart=always` خودش بعد از کرش یا ری‌بوت بالا می‌آید. اگر مسیر یا یوزر فرق دارد، در فایل
`ziaei-bot.service` مقدار `User` و `WorkingDirectory` را اصلاح کن.

### ج) Docker (هر سروری، با compose)

```bash
cd telegram-bot
cp .env.example .env      # توکن/آیدی/کلید را داخل .env بگذار (chmod 600 .env)
docker compose up -d --build
docker compose logs -f
docker compose restart bot
```
`shop.db` داخل `./data` می‌ماند و با به‌روزرسانی کد پاک نمی‌شود.

### بررسی زنده بودن

- در تلگرام (اکانت مدیر): **`/status`** → مدت روشن بودن، مسیر دیتابیس، تعداد مشتری/محصول/سفارش.
- در Termux: `tail -f logs/bot.log`
- روی سرور: `systemctl status ziaei-bot` یا `docker compose ps`

### پشتیبان‌گیری خودکار (روزی یک‌بار)

```bash
mkdir -p ~/bot-backups
cp shop.db ~/bot-backups/shop-$(date +%F).db
```
در cron: `0 3 * * * cd ~/ziaei-telegram-shop/telegram-bot && cp shop.db ~/bot-backups/shop-$(date +\%F).db`

> فقط **یک** نمونه از ربات را اجرا کن. دو نمونه هم‌زمان باعث می‌شود پیام‌ها تکراری/گم شوند
> (خطای `Conflict: terminated by other getUpdates request`).

## پشتیبان‌گیری

```bash
cp shop.db "shop-backup-$(date +%F).db"
```

## دستورهای ربات

| دستور | کار |
| --- | --- |
| `/start` | منوی اصلی مشتری |
| `/admin` | پنل مدیریت (فقط آیدی مدیر) |
| `/adminid` | نمایش آیدی عددی شما (برای پر کردن `admin_id.txt`) |
| `/cancel` | لغو عملیات نیمه‌کاره |

## جریان کار

1. مدیر از «➕ افزودن محصول» عکس، نام، قیمت، موجودی، گزینه‌ها و توضیحات را وارد می‌کند.
2. مشتری دسته → محصول → گزینه → «افزودن به سبد» → سبد → «ثبت سفارش» را می‌زند.
3. مدیر سفارش را در «⏳ سفارش‌های در انتظار» تایید می‌کند → فاکتور خودکار صادر و موجودی کم می‌شود.
4. پرداخت مشتری از پرونده او («💵 ثبت پرداخت») ثبت می‌شود و مانده حساب به‌روز می‌شود.
5. مشتری در «🧾 حساب من» فاکتورها، پرداخت‌ها و مانده را می‌بیند.

## اگر ربات جواب نداد

- خطای «توکن پیدا نشد»: `setup.sh` را اجرا کنید یا `bot_token.txt` بسازید.
- خطای `Invalid token`: توکن باطل شده؛ توکن تازه بگیرید.
- ربات پیام‌های قدیمی را دوباره جواب می‌دهد: نسخه قبلی (`python bot.py` روی Termux) هنوز در حال اجراست؛ ببندید.
- «دستیار وصل نشد»: کلید Gemini نیامده یا مدل اشتباه است؛ در پنل → تنظیمات، مدل را `gemini-2.0-flash` بگذارید.
