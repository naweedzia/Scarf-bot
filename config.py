"""تنظیمات ربات — هیچ توکن یا کلیدی داخل کد نوشته نمی‌شود.

اولویت خواندن:
1) متغیرهای محیطی (export یا فایل .env)
2) فایل‌های bot_token.txt و admin_id.txt و ai_key.txt کنار همین فایل
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    """فایل .env را بدون نیاز به پکیج اضافه می‌خواند."""
    for name in (".env", ".env.local"):
        path = BASE_DIR / name
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


def _read_file(name: str) -> str:
    path = BASE_DIR / name
    if not path.is_file():
        return ""
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


_load_dotenv()

TOKEN: str = (
    os.environ.get("TELEGRAM_BOT_TOKEN")
    or os.environ.get("BOT_TOKEN")          # نام رایج در پنل‌های میزبانی
    or os.environ.get("TELEGRAM_TOKEN")
    or _read_file("bot_token.txt")
).strip()

AI_KEY: str = (
    os.environ.get("GEMINI_API_KEY")
    or os.environ.get("GOOGLE_API_KEY")
    or _read_file("ai_key.txt")
).strip()

_raw_admin = (
    os.environ.get("ADMIN_ID")
    or os.environ.get("ADMIN_TELEGRAM_ID")
    or os.environ.get("ADMIN")
    or _read_file("admin_id.txt")
).strip()
try:
    ADMIN_ID: int = int(_raw_admin) if _raw_admin else 0
except ValueError:
    ADMIN_ID = 0

# یوزرنیم تلگرام مدیر برای دکمهٔ «چت خصوصی» (بدون @). اگر خالی باشد، از آیدی عددی استفاده می‌شود.
ADMIN_USERNAME: str = (os.environ.get("ADMIN_USERNAME") or _read_file("admin_username.txt")).strip().lstrip("@")

DB_PATH = Path(os.environ.get("DB_PATH") or (BASE_DIR / "shop.db")).expanduser()


def _int_env(name: str) -> int:
    raw = (os.environ.get(name) or "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


# پنل‌های میزبانی (bot-hosting.net و مشابه) این‌ها را خودشان می‌دهند
SERVER_PORT: int = _int_env("SERVER_PORT") or _int_env("PORT")
PUBLIC_URL: str = (os.environ.get("PUBLIC_URL") or "").rstrip("/")
PANEL_URL: str = (os.environ.get("PANEL_URL") or "").rstrip("/")
WEBHOOK_SECRET: str = (os.environ.get("WEBHOOK_SECRET") or "").strip()
WEBHOOK_PATH: str = (os.environ.get("WEBHOOK_PATH") or "telegram").strip("/") or "telegram"

def missing_config() -> str:
    """اگر تنظیمات ناقص است، متن راهنما را برمی‌گرداند؛ وگرنه رشته خالی."""
    problems: list[str] = []
    if not TOKEN:
        problems.append(
            "توکن ربات پیدا نشد.\n"
            "ساده‌ترین راه:  bash setup.sh\n"
            "یا دستی:  read -rs TOKEN; printf '%s' \"$TOKEN\" > bot_token.txt; "
            "chmod 600 bot_token.txt; unset TOKEN"
        )
    if not ADMIN_ID:
        problems.append(
            "آیدی عددی مدیر پیدا نشد.\n"
            "دستی:  printf '%s' '8427036546' > admin_id.txt; chmod 600 admin_id.txt\n"
            "(آیدی خودتان را با /adminid از ربات بگیرید)"
        )
    if not problems:
        return ""
    return "\n\n".join(problems) + f"\n\nمسیر پروژه: {BASE_DIR}"


def check_config() -> None:
    """قبل از اجرای ربات صدا زده می‌شود؛ در صورت نقص با پیام فارسی خارج می‌شود."""
    message = missing_config()
    if message:
        raise SystemExit(message)
