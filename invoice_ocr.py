"""خواندن فاکتور دست‌نویس از روی عکس با هوش مصنوعی Gemini.

عکس به Gemini فرستاده می‌شود و خروجی ساخت‌یافته برمی‌گردد:
نام خریدار، تاریخ شمسی، توضیحات و اقلام (کد، نام، تعداد، قیمت واحد، جمع).

کلید از config.AI_KEY (همان GEMINI_API_KEY هاست) و مدل از تنظیم «ai_model» خوانده می‌شود.
"""

from __future__ import annotations

import base64
import io
import json
import re

import config
import store

DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ("gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-flash-latest")
# مدل‌های قدیمی بازنشسته شده‌اند؛ اگر در تنظیمات ذخیره شده باشند نادیده گرفته می‌شوند
RETIRED_MODELS = {
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-1.5-flash",
}
MAX_IMAGE_SIDE = 1600
API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = """این عکس یک برگهٔ فاکتور دست‌نویس فروشگاه است. متن فارسی دست‌نویس را با دقت بخوان و اطلاعات را استخراج کن.

نقشهٔ برگه:
- بالای برگه سمت راست «آقای / شرکت» است؛ این نام خریدار است. buyer_name فقط از همین قسمت سمت راست خوانده شود.
- کلمهٔ «توسط:» در وسط برگه نام خود فروشگاه است؛ هرگز آن را به عنوان نام خریدار نخوان.
- بالای برگه «شماره» است؛ این شمارهٔ فاکتور است و باید دقیق خوانده شود (مثلاً ۰۰۷۷۶۹ → 7769).
- «تاریخ» تاریخ شمسی فاکتور است.
- جدول اقلام در برگه‌های دفتری از راست به چپ این ستون‌ها را دارد: شماره ردیف، شرح کالا، تعداد، قیمت واحد، مبلغ کل.
- اگر برگه فرم چاپی فروشگاه بود، ستون‌ها این‌ها هستند: ردیف، کد جنس، نام جنس، تعداد، قیمت واحد (تومان)، جمع (تومان).
- «جمع کل» پایین جدول یا زیر اقلام نوشته شده است.

قواعد:
- هر ردیف جدول اقلام را به عنوان یک قلم در items بنویس. ردیف‌های خالی و ردیف «جمع کل» را قلم حساب نکن.
- شمارهٔ چاپی ردیف‌ها ممکن است با نوشته‌ها دقیقاً هم‌تراز نباشد؛ به آن تکیه نکن و ردیف‌ها را از روی نام جنس، تعداد و قیمت واحد جور کن.
- code همان کد جنس است (حروف انگلیسی یا عدد) و فقط از ستون کد جنس خوانده شود. اگر نوشته نشده خالی بگذار.
- name نام جنس است، همان‌طور که در ستون نام جنس نوشته شده. نام جنس را با کد جنس یا شماره ردیف قاطی نکن.
- quantity تعداد است (عدد).
- unit_price قیمت واحد به تومان است (فقط عدد، بدون کاما و بدون واحد پول).
- line_total جمع همان ردیف به تومان است. اگر نوشته نشده، قیمت واحد ضرب در تعداد.
- اگر جای قیمت واحد و جمع خالی بود، 0 بگذار.
- grand_total جمع کل نوشته‌شدهٔ فاکتور به تومان است. اگر نوشته نشده 0 بگذار.
- invoice_number شمارهٔ فاکتور است؛ پیشوند «00» را حذف کن و بقیهٔ رقم‌ها را همان‌طور بنویس (۰۰۷۷۶۹ → 7769، ۰۰۶۶۵۵ → 6655). اگر نوشته نشده خالی بگذار. شماره را با دقت بخوان؛ رقم ۶ را با ۷ اشتباه نگیر (هر رقمی که شبیه ۷ است در این فاکتورها ۶ است).
- date تاریخ فاکتور به شمسی است؛ به شکل 1405/09/26 بنویس (سال/ماه/روز). اگر تاریخ خوانا نبود خالی بگذار.
- buyer_name نام خریدار از سمت راست بالای برگه است («آقای / شرکت»). اگر ناخوانا بود حداقل یک نام تقریبی یا «نام ناخوانا» بنویس؛ خالی نگذار مگر هیچ اثری نباشد.
- note متن توضیحات برگه است. اگر نبود خالی بگذار.
- خط تیرهٔ کوتاه کنار عدد یعنی سه صفر: «۳۷۰—» یعنی 370000 و «۷۵۵۸۵—» یعنی 75585000. این خط را با منفی یا عدد اشتباه نگیر.
- نوشتهٔ «فقط» کنار جمع کل یعنی فاکتور تسویه شده است؛ آن را به جمع اضافه نکن.
- اعداد دست‌نویس را رقم به رقم بخوان و مراقب رقم‌های شبیه به هم باش (مثل ۲ و ۳، ۴ و ۶، ۵ و ۰، ۱ و ۷، و مهم‌تر از همه ۶ و ۷: هر رقمی که شبیه ۷ است اینجا ۶ است). جمع هر ردیف باید با تعداد ضرب در قیمت واحد برابر باشد؛ جمع همهٔ ردیف‌ها باید با grand_total بخواند. اگر نمی‌خواند، عددها را دوباره نگاه کن و عددی را بنویس که با بقیه هم‌خوان باشد.
- ردیف‌های کم‌نور، خط‌خورده یا پایین برگه را هم ببین و در items بیاور؛ هیچ ردیفی را به خاطر کم‌رنگ بودن نادیده نگیر.
- عدد کنار نام جنس (مثل ۱۲۰ یا ۱۴۰) اندازهٔ همان جنس است، اما هر عددی کنار نام اندازه نیست؛ گاهی تعداد سفارش مشتری است (مثلاً «۵۰ اندازه روسری منگوله دار نیست»). فقط وقتی مطمئنی عدد اندازه است آن را در name نگه دار.
- «روسری اسکالر منگوله دار» همیشه روسری است، نه شال.
- قیمت واحد را اگر خوانا نبود از روی مشخصات کالا حدس بزن: «ماری گلد برشکا ۱۴۰» → 445000 تومان.
- تعداد ضرب در قیمت واحد می‌شود و نتیجه مبلغ کل ردیف است؛ جمع همهٔ ردیف‌ها جمع کل (grand_total) است که پایین فاکتور نوشته شده.
- خط تیرهٔ کوتاه کنار عدد یعنی سه صفر: «۳۷۰—» یعنی 370000. آن را با منفی یا عدد اشتباه نگیر.
- نوشتهٔ «فقط» کنار جمع کل یعنی فاکتور تسویه شده است؛ آن را به جمع اضافه نکن.
- فقط چیزی را بنویس که در عکس هست؛ چیزی از خودت اضافه نکن.
- اعداد را با رقم انگلیسی برگردان."""

RESPONSE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "invoice_number": {"type": "STRING"},
        "buyer_name": {"type": "STRING"},
        "date": {"type": "STRING"},
        "note": {"type": "STRING"},
        "grand_total": {"type": "NUMBER"},
        "items": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "code": {"type": "STRING"},
                    "name": {"type": "STRING"},
                    "quantity": {"type": "NUMBER"},
                    "unit_price": {"type": "NUMBER"},
                    "line_total": {"type": "NUMBER"},
                },
                "required": ["name", "quantity", "unit_price"],
            },
        },
    },
    "required": ["items"],
}


class InvoiceReadError(Exception):
    """خطای خواندن عکس فاکتور؛ متن پیام برای نمایش به مدیر است."""


def _items_url(model: str) -> str:
    return API_URL.format(model=model)


def _prepare_image(image_bytes: bytes, mime_type: str) -> tuple[bytes, str]:
    """عکس را کوچک و JPEG می‌کند تا ارسال سریع‌تر و کم‌حجم‌تر باشد."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as img:
            img.load()
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=88)
            return out.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, (mime_type or "image/jpeg")


def _to_int(value) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if value is None:
        return 0
    text = str(value).strip()
    if not text:
        return 0
    try:
        return int(float(text.replace(",", "")))
    except ValueError:
        pass
    parsed = store.parse_int_amount(text)
    return int(parsed or 0)


def _compact(text: str) -> str:
    return re.sub(r"[\s\u200c\u200f\u200e]+", "", str(text or "")).lower()


def _enrich_items(items: list[dict]) -> None:
    """کد، نام یا قیمت جاافتاده را از کالاهای دیتابیس پر می‌کند."""
    for item in items:
        product = None
        try:
            if item["code"]:
                for candidate in store.search_products(item["code"], limit=5, active_only=True):
                    if (candidate.get("code") or "").strip().lower() == item["code"].strip().lower():
                        product = candidate
                        break
            if product is None and item["name"]:
                wanted = _compact(item["name"])
                for candidate in store.search_products(item["name"], limit=5, active_only=True):
                    have = _compact(candidate.get("name") or "")
                    if wanted and (wanted == have or wanted in have or have in wanted):
                        product = candidate
                        break
        except Exception:
            product = None
        if not product:
            continue
        if not item["code"] and product.get("code"):
            item["code"] = str(product["code"])[:40]
        if not item["name"]:
            item["name"] = str(product.get("name") or "")[:120]
        if item["unit_price"] <= 0 and product.get("price_toman"):
            item["unit_price"] = int(product["price_toman"])
        if item["line"] <= 0:
            item["line"] = item["unit_price"] * item["quantity"]


def _normalize(raw: dict) -> dict:
    items: list[dict] = []
    for entry in raw.get("items") or []:
        if not isinstance(entry, dict):
            continue
        code = str(entry.get("code") or "").strip()[:40]
        name = str(entry.get("name") or "").strip()[:120]
        quantity = _to_int(entry.get("quantity"))
        unit_price = _to_int(entry.get("unit_price"))
        line_total = _to_int(entry.get("line_total"))
        if not name and not code:
            continue
        if not name:
            name = code
        if quantity < 1:
            quantity = 1
        if line_total <= 0:
            line_total = unit_price * quantity
        if unit_price <= 0 and line_total > 0:
            unit_price = line_total // quantity
        items.append(
            {
                "code": code,
                "name": name,
                "quantity": quantity,
                "unit_price": max(0, unit_price),
                "line": max(0, line_total),
            }
        )
    if not items:
        raise InvoiceReadError("هیچ قلمی در عکس خوانده نشد. عکس واضح‌تر و نزدیک‌تری بفرستید.")
    _enrich_items(items)
    buyer_name = str(raw.get("buyer_name") or "").strip()[:120]
    date = store.parse_shamsi(str(raw.get("date") or "")) or ""
    note = str(raw.get("note") or "").strip()[:300]
    digits = re.sub(
        r"[^0-9A-Za-z]", "", store.normalize_digits(str(raw.get("invoice_number") or ""))
    )[:30]
    # فقط پیشوند «00» حذف می‌شود؛ صفرهای بعدی حفظ می‌شوند (۰۰۶۶۵۵ → 6655).
    invoice_number = digits[2:] if digits.startswith("00") else digits
    if not invoice_number and digits:
        invoice_number = "0"
    grand_total = max(0, _to_int(raw.get("grand_total")))
    return {
        "invoice_number": invoice_number,
        "buyer_name": buyer_name,
        "date": date,
        "note": note,
        "grand_total": grand_total,
        "items": items,
    }


def _response_text(payload: dict) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        raise InvoiceReadError("پاسخ خالی از هوش مصنوعی آمد. دوباره تلاش کنید.")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    return "".join(str(part.get("text") or "") for part in parts)


def _json_from_text(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            raise InvoiceReadError("پاسخ هوش مصنوعی قابل خواندن نبود. دوباره عکس بفرستید.")
        try:
            data = json.loads(text[start : end + 1])
        except (ValueError, TypeError):
            raise InvoiceReadError("پاسخ هوش مصنوعی قابل خواندن نبود. دوباره عکس بفرستید.")
    if not isinstance(data, dict):
        raise InvoiceReadError("پاسخ هوش مصنوعی قابل خواندن نبود. دوباره عکس بفرستید.")
    return data


def _models() -> list[str]:
    configured = ""
    try:
        configured = (store.get_setting("ai_model", DEFAULT_MODEL) or "").strip()
    except Exception:
        configured = ""
    models: list[str] = []
    for name in (configured, *FALLBACK_MODELS):
        if name and name not in models and name not in RETIRED_MODELS:
            models.append(name)
    return models


def _http_error_message(status: int, body: str) -> str:
    detail = ""
    try:
        payload = json.loads(body)
        detail = str((payload.get("error") or {}).get("message") or "")
    except (ValueError, TypeError):
        detail = (body or "").strip()[:200]
    if status == 429:
        return "سهمیهٔ روزانهٔ هوش مصنوعی پر شده است. سهمیه هر روز ۸ صبح به وقت ایران تازه می‌شود."
    if status in (401, 403):
        return "کلید هوش مصنوعی معتبر نیست یا دسترسی ندارد. GEMINI_API_KEY را در Environment هاست بررسی کنید."
    if status == 404:
        return "مدل هوش مصنوعی پیدا نشد."
    message = f"خطای هوش مصنوعی ({status})."
    if detail:
        message += f" {detail[:200]}"
    return message


def extract_invoice(image_bytes: bytes, mime_type: str = "image/jpeg") -> dict:
    """عکس فاکتور را می‌خواند و دیکشنری {buyer_name, date, note, items} برمی‌گرداند.

    در خطا InvoiceReadError با پیام فارسی می‌اندازد.
    """
    key = (getattr(config, "AI_KEY", "") or "").strip()
    if not key:
        raise InvoiceReadError(
            "کلید هوش مصنوعی (GEMINI_API_KEY) در Environment هاست تنظیم نشده است."
        )
    if not image_bytes:
        raise InvoiceReadError("عکس خالی است. دوباره عکس بفرستید.")
    try:
        import httpx
    except ImportError:
        raise InvoiceReadError("پکیج httpx نصب نیست. requirements.txt را نصب و ربات را Restart کنید.")

    data, mime = _prepare_image(image_bytes, mime_type)
    encoded = base64.b64encode(data).decode("ascii")
    body = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inline_data": {"mime_type": mime, "data": encoded}},
                    {"text": PROMPT},
                ],
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "responseSchema": RESPONSE_SCHEMA,
        },
    }

    last_error = "خطای نامشخص"
    for model in _models():
        try:
            response = httpx.post(
                _items_url(model),
                params={"key": key},
                json=body,
                timeout=90,
            )
        except Exception as exc:
            raise InvoiceReadError(f"اتصال به هوش مصنوعی برقرار نشد: {type(exc).__name__}: {exc}")
        if response.status_code == 200:
            try:
                payload = response.json()
            except ValueError:
                raise InvoiceReadError("پاسخ هوش مصنوعی قابل خواندن نبود. دوباره عکس بفرستید.")
            text = _response_text(payload)
            return _normalize(_json_from_text(text))
        last_error = _http_error_message(response.status_code, response.text)
        if response.status_code == 404:
            continue  # مدل بعدی را امتحان کن
        raise InvoiceReadError(last_error)
    raise InvoiceReadError(last_error)
