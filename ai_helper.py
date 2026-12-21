"""دستیار هوشمند فروشگاه روی Gemini (سازگار با OpenAI).

کلید از config.AI_KEY خوانده می‌شود (متغیر محیطی GEMINI_API_KEY یا فایل ai_key.txt).
اگر کلید نباشد یا خطا رخ دهد، پاسخ قاعده‌مند فارسی برگردانده می‌شود.
"""

import logging

import httpx

import texts as T
from config import AI_KEY
import store

LOGGER = logging.getLogger(__name__)

AI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
DEFAULT_MODEL = "gemini-2.0-flash"

SYSTEM_RULES = (
    "تو دستیار فروش فروشگاه روسری و شال «{shop}» هستی.\n"
    "قواعد:\n"
    "1. همیشه کوتاه، مودب و روان به فارسی پاسخ بده.\n"
    "2. فقط از محصولات و قیمت‌های فهرست زیر استفاده کن؛ هیچ محصول یا قیمتی از خودت نساز.\n"
    "3. مشتری را به دکمه‌های فروشگاه، سبد خرید و تماس با ادمین راهنمایی کن.\n"
    "4. اگر اطلاعاتی در فهرست نبود، بگو در فهرست موجود نیست و پیشنهاد کن از ادمین بپرسد.\n\n"
    "خلاصه حساب این مشتری: {summary}\n\n"
    "فهرست محصولات فعال:\n{catalog}"
)


def _summary_line(customer_id: int) -> str:
    summary = store.get_customer_summary(customer_id)
    return (
        f"جمع فاکتورها {store.fmt_toman(summary['total_invoiced'])}، "
        f"پرداخت‌شده {store.fmt_toman(summary['total_paid'])}، "
        f"مانده {store.fmt_toman(summary['balance'])}، "
        f"{summary['pending_count']} سفارش در انتظار تایید."
    )


def _fallback(customer_id: int, message: str) -> str:
    """پاسخ قاعده‌مند وقتی مدل در دسترس نیست."""
    text = (message or "").lower()
    summary = store.get_customer_summary(customer_id)
    if any(word in text for word in ("حساب", "مانده", "بدهی", "فاکتور", "پرداخت")):
        return (
            f"🧾 جمع فاکتورهای شما: {store.fmt_toman(summary['total_invoiced'])}\n"
            f"پرداخت‌ها: {store.fmt_toman(summary['total_paid'])}\n"
            f"مانده حساب: {store.fmt_toman(summary['balance'])}\n"
            f"سفارش در انتظار تایید: {summary['pending_count']}\n\n"
            f"{store.get_setting('contact_info', T.DEFAULT_CONTACT)}"
        )
    if any(word in text for word in ("قیمت", "چند", "هزینه", "نرخ", "موجود", "رنگ", "مدل")):
        return "🛍 محصولات فعال و قیمت‌ها:\n" + store.build_catalog_snapshot(limit=20)
    if any(word in text for word in ("سفارش", "ارسال", "پست", "پیگیری")):
        return (
            "سفارش شما بعد از ثبت، توسط مدیر بررسی می‌شود. با تایید مدیر، "
            "فاکتور صادر می‌شود و در بخش «حساب من» قابل مشاهده است."
        )
    return (
        "سلام 🌸 در خدمت شما هستم.\n"
        "می‌توانم درباره قیمت و موجودی محصولات، گزینه‌های رنگ، وضعیت سفارش و مانده حساب راهنمایی کنم.\n\n"
        + store.build_catalog_snapshot(limit=10)
    )


async def answer(customer_id: int, message: str) -> str:
    """پاسخ به پیام آزاد مشتری؛ همیشه یک متن فارسی برمی‌گرداند."""
    message = (message or "").strip()[:1200]
    if not message:
        return T.AI_GUIDE

    if store.get_setting("ai_enabled", "1") != "1":
        return _fallback(customer_id, message)

    if not AI_KEY:
        reply = _fallback(customer_id, message)
        store.save_ai_turn(customer_id, message, reply)
        return reply

    settings = store.get_settings()
    system_prompt = SYSTEM_RULES.format(
        shop=settings.get("shop_name", T.SHOP_TITLE),
        summary=_summary_line(customer_id),
        catalog=store.build_catalog_snapshot(limit=30),
    )
    if settings.get("contact_info"):
        system_prompt += f"\nاطلاعات تماس فروشگاه: {settings['contact_info']}"

    history = store.get_ai_history(customer_id, limit=6)
    payload = {
        "model": (settings.get("ai_model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            *history,
            {"role": "user", "content": message},
        ],
        "temperature": 0.5,
        "max_tokens": 500,
    }
    headers = {"Authorization": f"Bearer {AI_KEY}", "Content-Type": "application/json"}

    try:
        async with httpx.AsyncClient(timeout=40.0) as client:
            response = await client.post(AI_URL, headers=headers, json=payload)
        if response.status_code != 200:
            LOGGER.warning("AI status %s", response.status_code)
            reply = _fallback(customer_id, message)
        else:
            data = response.json()
            reply = (
                (data.get("choices") or [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
            )
            if not reply:
                reply = _fallback(customer_id, message)
    except Exception as error:  # noqa: BLE001 - شبکه/تایم‌اوت/JSON
        LOGGER.warning("AI error: %s", type(error).__name__)
        reply = _fallback(customer_id, message)

    store.save_ai_turn(customer_id, message, reply)
    return reply
