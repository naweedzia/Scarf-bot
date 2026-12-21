"""ربات فروشگاه روسری ضیایی — بدون وب‌سرور، با long polling.

اجرا:  python bot.py
عکس‌ها با file_id خود تلگرام ذخیره می‌شوند؛ هیچ فایلی روی سرور لازم نیست.
"""

import asyncio
import logging
import re
import time
import traceback

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, Update
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

import ai_helper
import invoice_ocr
import invoice_pdf
import products_seed
import store
import texts as T
import config
from config import ADMIN_ID, DB_PATH, PUBLIC_URL, SERVER_PORT, TOKEN, WEBHOOK_SECRET

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.WARNING
)
logging.getLogger("httpx").setLevel(logging.WARNING)
LOGGER = logging.getLogger("ziaeibot")
START_TIME = time.time()

BOT_VERSION = "2026-12-21-plainmenu1"
INPUT = 1
PAGE_SIZE = 5

# متن‌های فاکتور از عکس؛ حتی اگر texts.py روی سرور قدیمی باشد، ربات خطا نمی‌دهد.
ASK_INVOICE_PHOTO = getattr(
    T, "ASK_INVOICE_PHOTO", "📷 عکس برگهٔ فاکتور را بفرستید."
)
INVOICE_PHOTO_READING = getattr(
    T, "INVOICE_PHOTO_READING", "⏳ در حال خواندن عکس فاکتور با هوش مصنوعی..."
)
INVOICE_PHOTO_FAILED = getattr(
    T, "INVOICE_PHOTO_FAILED", "⚠️ خواندن عکس فاکتور ممکن نشد."
)
INVOICE_FORM_BTN = getattr(T, "INVOICE_FORM_BTN", "🖨 فرم چاپی فاکتور")
INVOICE_FORM_CAPTION = getattr(
    T,
    "INVOICE_FORM_CAPTION",
    "🖨 فرم چاپی فاکتور دست‌نویس\n\n"
    "این برگه را چاپ کنید و فاکتورها را روی آن بنویسید:\n"
    "• با خودکار مشکی یا آبی پررنگ و خط خوانا بنویسید.\n"
    "• هر قلم در یک ردیف؛ ردیف‌های خالی را خط بزنید.\n"
    "• همهٔ عددها را با رقم انگلیسی بنویسید (0 تا 9).\n"
    "• کد جنس و نام جنس را در ستون خودشان بنویسید.\n"
    "• عکس را صاف، از بالا و با نور کافی بگیرید.",
)
PRODUCT_PAGE = 4
ADMIN_PAGE = 5
INVOICE_PAGE = 5

ADMIN_FLOWS = {
    "addprod",
    "addcat",
    "code",
    "price",
    "stock",
    "name",
    "desc",
    "opts",
    "photo",
    "phone",
    "pay",
    "inv",
    "msg",
    "set",
    "bcast",
    "csearch",
    "newinv",
    "nicust",
    "addcust",
}


# ------------------------------------------------------------ کمک‌کننده‌ها
def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text[:64], callback_data=data[:64])


def url_btn(text: str, url: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text[:64], url=url)


def admin_chat_btn() -> InlineKeyboardButton:
    """دکمهٔ باز کردن چت خصوصی با مدیر."""
    username = (getattr(config, "ADMIN_USERNAME", "") or "").strip().lstrip("@")
    url = f"https://t.me/{username}" if username else f"tg://user?id={ADMIN_ID}"
    return url_btn(T.BTN_CONTACT, url)


def kb(rows: list) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(rows)


def fmt(amount) -> str:
    return store.fmt_toman(amount)


def invoice_number(invoice: dict):
    """شمارهٔ فاکتور: اول شمارهٔ روی برگه، وگرنه کد داخلی."""
    number = str(invoice.get("invoice_no") or "").strip()
    if number:
        return number
    return invoice.get("code") or (1000 + int(invoice.get("id") or 0))


def _flow_total_warning(flow: dict) -> str:
    """اگر جمع نوشته‌شده روی برگه با جمع اقلام نمی‌خواند، هشدار بده."""
    items = flow.get("items") or []
    total = sum(int(item.get("line") or 0) for item in items)
    grand = int(flow.get("grand_total") or 0)
    if grand and items and grand != total:
        return (
            f"⚠️ جمع نوشته‌شده روی برگه: {fmt(grand)} — با جمع اقلام ({fmt(total)}) نمی‌خواند. "
            "عددها را بررسی کنید."
        )
    return ""


def is_admin(user_id) -> bool:
    return int(user_id) == ADMIN_ID


def customer_title(row: dict) -> str:
    name = " ".join(
        part for part in (row.get("first_name"), row.get("last_name")) if part
    ).strip()
    if name:
        return name
    if row.get("username"):
        return "@" + str(row["username"])
    return "مشتری بدون نام"


def menu_markup(user_id) -> InlineKeyboardMarkup:
    rows = [
        [btn(T.BTN_SHOP, "shop"), btn(T.BTN_CART, "cart"), btn(T.BTN_ACCOUNT, "account")],
        [btn(T.BTN_ORDERS, "orders"), btn(T.BTN_AI, "ai"), admin_chat_btn()],
    ]
    if is_admin(user_id):
        rows.append([btn(T.BTN_ADMIN, "admin")])
    return kb(rows)


def main_reply_markup(user_id) -> ReplyKeyboardMarkup:
    """منوی ثابت پایین صفحه."""
    rows = [
        [T.BTN_SHOP, T.BTN_CART, T.BTN_ACCOUNT],
        [T.BTN_ORDERS, T.BTN_AI, T.BTN_CONTACT],
    ]
    if is_admin(user_id):
        rows.append([T.BTN_ADMIN])
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)


MENU_SECTIONS = {
    T.BTN_SHOP: "shop",
    T.BTN_CART: "cart",
    T.BTN_ACCOUNT: "account",
    T.BTN_ORDERS: "orders",
    T.BTN_AI: "ai",
    T.BTN_CONTACT: "contact",
    T.BTN_ADMIN: "admin",
    T.BTN_MENU: "menu",
}


async def send_menu_section(message, user, section: str) -> None:
    """پاسخ به دکمه‌های منوی پایین؛ پیام تازه بالای منو فرستاده می‌شود."""
    cid = user.id
    markup = None
    if section == "shop":
        text, markup = categories_view()
    elif section == "cart":
        text, markup = cart_view(cid)
    elif section == "account":
        text, markup = account_view(cid)
    elif section == "orders":
        text, markup = customer_orders_view(cid)
    elif section == "ai":
        store.set_ai_mode(cid, True)
        text = T.AI_GUIDE
        markup = kb([[btn("🔄 پاک کردن حافظه", "ai:reset")]])
    elif section == "contact":
        text = "برای هماهنگی و ارسال رسید، روی دکمهٔ زیر بزنید تا چت خصوصی با مدیر باز شود:"
        markup = kb([[admin_chat_btn()]])
    elif section == "admin":
        if is_admin(cid):
            text, markup = T.ADMIN_TITLE, admin_markup()
        else:
            text = T.NOT_ADMIN
    else:
        text = "از دکمه‌های منوی پایین انتخاب کنید."
    await message.reply_text(text[:4096], reply_markup=markup)


def admin_markup() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("📦 محصولات", "a:prod:0"), btn("🗂 دسته‌بندی‌ها", "a:cats"), btn("⏳ سفارش‌های در انتظار", "a:orders:0")],
            [btn("👥 مشتریان", "a:cust:0"), btn("🧾 فاکتور", "a:inv"), btn("📊 آمار فروش", "a:stats")],
            [btn("📢 پیام همگانی", "flow:bcast"), btn("⚙️ تنظیمات", "a:settings"), btn(T.BTN_ADD_PRODUCT, "flow:addprod")],
            [btn(T.BTN_MENU, "menu")],
        ]
    )


def cancel_markup() -> InlineKeyboardMarkup:
    return kb([[btn(T.BTN_CANCEL, "cancel")]])


async def ack(query) -> None:
    try:
        await query.answer()
    except BadRequest:
        pass


async def show(update: Update, text: str, markup=None) -> None:
    """ویرایش پیام فعلی؛ اگر رسانه بود کپشن، وگرنه متن. در خطا پیام تازه می‌فرستد."""
    query = update.callback_query
    message = query.message if query else None
    if message is None:
        return
    try:
        if message.photo or message.document or message.video:
            await query.edit_message_caption(caption=text[:1024], reply_markup=markup)
        else:
            await query.edit_message_text(text[:4096], reply_markup=markup)
    except BadRequest:
        await message.reply_text(text[:4096], reply_markup=markup)


# --------------------------------------------------------------- منوها
def categories_view() -> tuple[str, InlineKeyboardMarkup]:
    categories = store.list_categories(active_only=True)
    if not categories:
        return T.NO_CATS, kb([[btn(T.BTN_MENU, "menu")]])
    rows = []
    pair: list = []
    for category in categories:
        pair.append(btn(f"{category['name']} ({category['product_count']})", f"cat:{category['id']}:0"))
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([btn(T.BTN_CART, "cart"), btn(T.BTN_MENU, "menu")])
    return T.CHOOSE_CAT, kb(rows)


def products_view(category_id: int, page: int) -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_products(category_id, active_only=True)
    offset = page * PRODUCT_PAGE
    products = store.list_products(
        category_id, active_only=True, limit=PRODUCT_PAGE, offset=offset
    )
    category = store.get_category(category_id)
    title = f"🧣 محصولات دسته «{category['name'] if category else '—'}»"
    if not products:
        return T.NO_PRODS, kb([[btn("⬅️ بازگشت", "shop"), btn(T.BTN_MENU, "menu")]])
    rows = [
        [btn(f"{product['name']} · {fmt(product['price_toman'])}", f"prod:{product['id']}")]
        for product in products
    ]
    nav = []
    if page > 0:
        nav.append(btn("⬅️ صفحه قبل", f"cat:{category_id}:{page - 1}"))
    if offset + PRODUCT_PAGE < total:
        nav.append(btn("صفحه بعد ➡️", f"cat:{category_id}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ بازگشت به دسته‌ها", "shop"), btn(T.BTN_MENU, "menu")])
    return title, kb(rows)


def product_text(product: dict, selected_option: str, cart_note: str = "") -> str:
    stock = (
        "نامحدود"
        if product.get("stock") is None
        else ("ناموجود" if int(product["stock"]) <= 0 else f"{product['stock']} عدد")
    )
    lines = [
        f"🧣 {product['name']}",
        f"دسته: {product['category_name'] or '—'}",
        f"قیمت: {fmt(product['price_toman'])}",
        f"موجودی: {stock}",
    ]
    if product["options"]:
        lines.append("گزینه‌ها: " + "، ".join(product["options"]))
        if selected_option:
            lines.append(f"گزینه انتخابی: {selected_option}")
    if product["description"]:
        lines.append("")
        lines.append(product["description"][:500])
    if cart_note:
        lines.append("")
        lines.append(cart_note)
    return "\n".join(lines)


def product_markup(product: dict, selected_index: int) -> InlineKeyboardMarkup:
    rows: list = []
    options = product["options"]
    if options:
        pair: list = []
        for index, option in enumerate(options):
            mark = "✅ " if index == selected_index else ""
            pair.append(btn(f"{mark}{option}", f"opt:{product['id']}:{index}"))
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
    rows.append([btn("➕ افزودن به سبد خرید", f"add:{product['id']}")])
    back = f"cat:{product['category_id']}:0" if product.get("category_id") else "shop"
    rows.append([btn(T.BTN_CART, "cart"), btn("⬅️ بازگشت", back)])
    rows.append([btn(T.BTN_MENU, "menu")])
    return kb(rows)


async def show_product(update: Update, context: ContextTypes.DEFAULT_TYPE, product: dict) -> None:
    options = product["options"]
    selected = context.user_data.get("selected_option", {}).get(product["id"], 0)
    if options and not (0 <= selected < len(options)):
        selected = 0
    option_text = options[selected] if options else ""
    text = product_text(product, option_text)
    markup = product_markup(product, selected)
    query = update.callback_query
    if query and query.message and query.message.photo:
        await show(update, text, markup)
        return
    if product["photo_file_id"]:
        await update.effective_chat.send_photo(
            photo=product["photo_file_id"],
            caption=text[:1024],
            reply_markup=markup,
        )
    else:
        await update.effective_chat.send_message(text[:4096], reply_markup=markup)


def cart_view(customer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    cart = store.get_cart(customer_id)
    if not cart["items"]:
        return T.CART_EMPTY, kb([[btn(T.BTN_SHOP, "shop"), btn(T.BTN_MENU, "menu")]])
    lines = []
    rows = []
    for index, item in enumerate(cart["items"], start=1):
        option = f" ({item['option_text']})" if item["option_text"] else ""
        lines.append(
            f"{index}. {item['product_name']}{option}\n"
            f"    {item['quantity']} × {fmt(item['price_toman'])} = {fmt(item['line_total_toman'])}"
        )
        rows.append(
            [
                btn("➖", f"cart:dec:{item['item_id']}"),
                btn(f"{item['quantity']} عدد", f"cart:noop:{item['item_id']}"),
                btn("➕", f"cart:inc:{item['item_id']}"),
                btn("🗑", f"cart:del:{item['item_id']}"),
            ]
        )
    text = "🧺 سبد خرید شما:\n\n" + "\n".join(lines) + f"\n\nجمع کل: {fmt(cart['total_toman'])}"
    rows.append([btn("✅ ثبت سفارش", "flow:checkout")])
    rows.append([btn("🗑 خالی کردن سبد", "cart:clear")])
    rows.append([btn(T.BTN_SHOP, "shop"), btn(T.BTN_MENU, "menu")])
    return text, kb(rows)


def account_view(customer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    summary = store.get_customer_summary(customer_id)
    invoices = store.list_customer_invoices(customer_id, limit=4)
    payments = store.list_customer_payments(customer_id, limit=3)
    lines = [
        "🧾 وضعیت حساب شما:",
        f"جمع فاکتورها: {fmt(summary['total_invoiced'])} ({summary['invoice_count']} فاکتور)",
        f"جمع پرداخت‌ها: {fmt(summary['total_paid'])}",
        f"مانده حساب: {fmt(summary['balance'])}",
        f"سفارش در انتظار تایید: {summary['pending_count']}",
    ]
    if invoices:
        lines.append("\n📄 آخرین فاکتورها (برای دیدن PDF روی دکمه بزنید):")
        for invoice in invoices:
            paid = int(invoice["paid_toman"])
            remaining = int(invoice["total_toman"]) - paid
            state = "تسویه" if remaining <= 0 else f"مانده {fmt(remaining)}"
            code = invoice_number(invoice)
            date = invoice.get("shamsi_date") or "—"
            lines.append(f"• فاکتور {code} · {date} · {fmt(invoice['total_toman'])} · {state}")
    if payments:
        lines.append("\n💳 آخرین پرداخت‌ها:")
        for payment in payments:
            lines.append(f"• {fmt(payment['amount_toman'])} · {payment['note'] or 'پرداخت'}")
    if not invoices:
        lines.append("\nهنوز فاکتور تاییدشده‌ای ندارید.")
    lines.append("\n" + store.get_setting("contact_info", T.DEFAULT_CONTACT))
    rows = []
    for invoice in invoices:
        code = invoice_number(invoice)
        date = invoice.get("shamsi_date") or "—"
        rows.append(
            [btn(f"📄 فاکتور {code} · {date} · {fmt(invoice['total_toman'])}", f"mi:pdf:{invoice['id']}")]
        )
    if summary["invoice_count"] > len(invoices):
        rows.append([btn("📚 همه فاکتورها", "mi:list:0")])
    rows.append([btn(T.BTN_ORDERS, "orders"), admin_chat_btn()])
    rows.append([btn(T.BTN_SHOP, "shop"), btn(T.BTN_MENU, "menu")])
    return "\n".join(lines), kb(rows)


def customer_orders_view(customer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    orders = store.list_customer_orders(customer_id, limit=8)
    if not orders:
        return "هنوز سفارشی ثبت نکرده‌اید.", kb(
            [[btn(T.BTN_SHOP, "shop"), btn(T.BTN_MENU, "menu")]]
        )
    lines = ["📦 سفارش‌های شما (۸ مورد آخر):"]
    for order in orders:
        status = T.STATUS_LABELS.get(order["status"], order["status"])
        invoice = f" · فاکتور {1000 + int(order['invoice_id'])}" if order["invoice_id"] else ""
        lines.append(f"#{order['id']} · {status} · {fmt(order['total_toman'])}{invoice}")
    return "\n".join(lines), kb([[btn(T.BTN_SHOP, "shop"), btn(T.BTN_MENU, "menu")]])


# ------------------------------------------------------------ فاکتورها
def _invoice_pay_view(flow: dict) -> tuple[str, InlineKeyboardMarkup]:
    """قبل از ثبت فاکتور: انتخاب پرداخت نقدی یا ثبت به حساب (بدهی) مشتری."""
    items = flow.get("items") or []
    total = sum(int(item.get("line") or 0) for item in items)
    lines = [
        "💳 نحوهٔ ثبت فاکتور",
        f"خریدار: {flow.get('buyer_name') or '—'}",
        f"شماره فاکتور: {flow.get('invoice_no') or '—'}",
        f"تاریخ: {flow.get('date') or '—'}",
        f"اقلام: {len(items)} قلم · جمع کل: {fmt(total)}",
    ]
    warning = _flow_total_warning(flow)
    if warning:
        lines.append(warning)
    lines.append("")
    lines.append("پرداخت نقدی است یا به حساب مشتری (بدهی) ثبت شود؟")
    rows = [
        [btn("💵 پرداخت نقدی", "ni:save:cash"), btn("📄 پرداخت بدهی (به حساب مشتری)", "ni:save:credit")],
        [btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")],
    ]
    return "\n".join(lines), kb(rows)


def _newinv_markup() -> InlineKeyboardMarkup:
    return kb(
        [
            [btn("✅ پایان و ثبت فاکتور", "ni:finish")],
            [btn("✏️ شماره فاکتور", "ni:invno"), btn("✏️ اصلاح اقلام", "ni:editlist")],
            [btn("➕ افزودن قلم", "ni:additem"), btn("💾 ذخیره اقلام به محصولات", "ni:saveprods")],
            [btn(T.BTN_CANCEL, "cancel")],
        ]
    )


def _photo_start_markup() -> InlineKeyboardMarkup:
    """دکمه‌های صفحهٔ «عکس فاکتور را بفرستید»: فرم چاپی + انصراف."""
    return kb(
        [
            [btn(INVOICE_FORM_BTN, "ni:form")],
            [btn(T.BTN_CANCEL, "cancel")],
        ]
    )


def parse_item_line(raw: str):
    """خط «کد | نام | قیمت واحد | تعداد» را به قلم فاکتور تبدیل می‌کند."""
    parts = [part.strip() for part in (raw or "").replace("،", "|").split("|")]
    if len(parts) != 4:
        return None
    item_code, name, price_part, qty_part = parts
    unit = store.parse_int_amount(price_part)
    qty = store.parse_int_amount(qty_part)
    if not name or unit is None or not qty or qty < 1:
        return None
    return {
        "code": item_code[:40],
        "name": name[:120],
        "unit_price": unit,
        "quantity": qty,
        "line": unit * qty,
    }


def customer_ref(customer: dict) -> str:
    tid = int(customer.get("telegram_id") or 0)
    return "مشتری دستی" if tid < 0 else str(tid)


def _items_edit_view(flow: dict) -> tuple[str, InlineKeyboardMarkup]:
    """فهرست اقلام فاکتور برای اصلاح یا حذف یا افزودن قلم."""
    items = flow.get("items") or []
    lines = ["✏️ اصلاح اقلام فاکتور", f"شماره فاکتور: {flow.get('invoice_no') or '—'}", ""]
    if not items:
        lines.append("هنوز قلمی در فاکتور نیست. با دکمهٔ «افزودن قلم» اضافه کنید.")
    rows = []
    for index, item in enumerate(items[:20]):
        lines.append(
            f"{index + 1}. {item.get('name')} | کد {item.get('code') or '—'} | "
            f"{item.get('quantity')} × {fmt(item.get('unit_price'))} = {fmt(item.get('line'))}"
        )
        rows.append(
            [
                btn(f"✏️ {index + 1}. {str(item.get('name'))[:20]}", f"ni:edit:{index}"),
                btn("🗑", f"ni:del:{index}"),
            ]
        )
    if len(items) > 20:
        lines.append(f"… و {len(items) - 20} قلم دیگر")
    total = sum(int(item.get("line") or 0) for item in items)
    lines.append("")
    lines.append(f"جمع اقلام: {fmt(total)}")
    warning = _flow_total_warning(flow)
    if warning:
        lines.append(warning)
    lines.append("برای اصلاح روی هر قلم بزنید؛ برای حذف 🗑 را بزنید.")
    rows.append([btn("✏️ شماره فاکتور", "ni:invno"), btn("➕ افزودن قلم", "ni:additem")])
    rows.append([btn("💾 ذخیره اقلام به محصولات", "ni:saveprods")])
    rows.append([btn("✅ بازگشت به بررسی فاکتور", "ni:back")])
    rows.append([btn(T.BTN_CANCEL, "cancel")])
    return "\n".join(lines), kb(rows)


def _newinv_item_prompt(flow: dict) -> str:
    items = flow.get("items") or []
    total = sum(int(item.get("line") or 0) for item in items)
    lines = [
        "🧾 فاکتور جدید",
        f"شماره فاکتور: {flow.get('invoice_no') or '—'}",
        f"خریدار: {flow.get('buyer_name') or '—'}",
        f"تاریخ: {flow.get('date') or '—'}",
    ]
    if flow.get("ocr_buyer"):
        lines.append(f"نام روی برگه: {flow['ocr_buyer']}")
    if items:
        lines.append(f"اقلام ثبت‌شده: {len(items)} قلم · جمع تا اینجا: {fmt(total)}")
        for index, item in enumerate(items[:20], start=1):
            lines.append(
                f"{index}. {item.get('name')} | کد {item.get('code') or '—'} | "
                f"{item.get('quantity')} × {fmt(item.get('unit_price'))} = {fmt(item.get('line'))}"
            )
        if len(items) > 20:
            lines.append(f"… و {len(items) - 20} قلم دیگر")
    if flow.get("note"):
        lines.append(f"توضیحات: {flow['note']}")
    warning = _flow_total_warning(flow)
    if warning:
        lines.append(warning)
    lines.append("")
    lines.append(T.ASK_INVOICE_ITEM)
    return "\n".join(lines)


def _ocr_buyer_view(flow: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
    """خلاصهٔ فاکتور خوانده‌شده از عکس + انتخاب خریدار از مشتریان."""
    ocr = flow.get("ocr") or {}
    items = flow.get("items") or ocr.get("items") or []
    total = sum(int(item.get("line") or 0) for item in items)
    lines = ["📷 فاکتور از عکس خوانده شد", ""]
    lines.append(f"شماره فاکتور روی برگه: {flow.get('invoice_no') or ocr.get('invoice_number') or '—'}")
    if ocr.get("buyer_name"):
        lines.append(f"نام خریدار روی برگه: {ocr['buyer_name']}")
    lines.append(f"تاریخ روی برگه: {ocr.get('date') or '—'}")
    for index, item in enumerate(items[:15], start=1):
        lines.append(
            f"{index}. {item.get('name')} | کد {item.get('code') or '—'} | "
            f"{item.get('quantity')} × {fmt(item.get('unit_price'))} = {fmt(item.get('line'))}"
        )
    if len(items) > 15:
        lines.append(f"… و {len(items) - 15} قلم دیگر")
    if ocr.get("note"):
        lines.append(f"توضیحات: {ocr['note']}")
    lines.append("")
    lines.append(f"جمع اقلام: {fmt(total)}")
    warning = _flow_total_warning(flow)
    if warning:
        lines.append(warning)
    lines.append("")
    lines.append("خریدار این فاکتور کدام مشتری است؟")
    count = store.count_customers()
    offset = page * PAGE_SIZE
    customers = store.list_customers(limit=PAGE_SIZE, offset=offset)
    rows = []
    for customer in customers:
        rows.append(
            [
                btn(
                    f"{customer_title(customer)} · {customer_ref(customer)}",
                    f"ni:ocrbuy:{customer['telegram_id']}",
                )
            ]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"ni:ocrpage:{page - 1}"))
    if offset + PAGE_SIZE < count:
        nav.append(btn("➡️", f"ni:ocrpage:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("✏️ شماره فاکتور", "ni:invno"), btn("✏️ تاریخ", "ni:date")])
    rows.append([btn("✏️ اصلاح اقلام", "ni:editlist"), btn("➕ افزودن قلم", "ni:additem")])
    rows.append([btn("💾 ذخیره اقلام به محصولات", "ni:saveprods")])
    rows.append([btn("👤 مشتری جدید", "ni:newcust")])
    # اگر نام خریدار از عکس خوانده شده، دکمهٔ ساخت سریع مشتری
    ocr_buyer = (flow.get("ocr") or {}).get("buyer_name") or flow.get("ocr_buyer")
    if ocr_buyer and not flow.get("buyer_id"):
        rows.insert(len(rows) - 2, [btn(f"👤 ایجاد مشتری «{str(ocr_buyer)[:24]}»", "ni:mkcust")])
    rows.append([btn("📷 عکس دیگر", "ni:photo"), btn(INVOICE_FORM_BTN, "ni:form")])
    rows.append([btn(T.BTN_CANCEL, "cancel")])
    return "\n".join(lines), kb(rows)


def new_invoice_customers_view(page: int) -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_customers()
    offset = page * PAGE_SIZE
    customers = store.list_customers(limit=PAGE_SIZE, offset=offset)
    if not customers:
        return T.NO_CUSTOMERS, kb(
            [[btn("📷 فاکتور از عکس", "ni:photo")], [btn("⬅️ فاکتورها", "a:inv"), btn("⬅️ پنل", "admin")]]
        )
    lines = ["🆕 فاکتور جدید", "خریدار را از بین مشتریان انتخاب کنید یا فاکتور را از عکس ثبت کنید:"]
    rows = [[btn("📷 فاکتور از عکس", "ni:photo")]]
    for customer in customers:
        lines.append(f"• {customer_title(customer)} · {customer['telegram_id']}")
        rows.append(
            [
                btn(
                    f"{customer_title(customer)} · {customer['telegram_id']}",
                    f"flow:nicust:{customer['telegram_id']}",
                )
            ]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"ni:page:{page - 1}"))
    if offset + PAGE_SIZE < total:
        nav.append(btn("➡️", f"ni:page:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ فاکتورها", "a:inv"), btn("⬅️ پنل", "admin")])
    return "\n".join(lines), kb(rows)


def admin_invoice_menu() -> tuple[str, InlineKeyboardMarkup]:
    report = store.invoice_report()
    lines = [
        "🧾 بخش فاکتورها",
        f"تعداد فاکتورها: {report['count']}",
        f"جمع کل فاکتورها: {fmt(report['total'])}",
        "",
        "یکی از گزینه‌ها را انتخاب کنید:",
        "(راه دوم: دستور /photo را بفرستید)",
    ]
    panel_url = (getattr(config, "PANEL_URL", "") or getattr(config, "PUBLIC_URL", "") or "").rstrip("/")
    if panel_url:
        rows = [
            [InlineKeyboardButton("🆕 فاکتور جدید (صفحه وب)", url=panel_url + "/invoice")],
            [btn("📷 فاکتور از عکس", "ni:photo")],
            [btn("📚 تاریخچه فاکتور", "a:invhist:0"), btn("📊 گزارش فاکتور", "a:invreport")],
            [btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")],
        ]
        lines = lines + ["", f"آدرس صفحه: {panel_url}/invoice"]
    else:
        rows = [
            [btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")],
            [btn("📚 تاریخچه فاکتور", "a:invhist:0"), btn("📊 گزارش فاکتور", "a:invreport")],
            [btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")],
        ]
    return "\n".join(lines), kb(rows)


def admin_invoice_history(page: int) -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_invoices()
    offset = page * INVOICE_PAGE
    invoices = store.list_invoices(limit=INVOICE_PAGE, offset=offset)
    if not invoices:
        return "هنوز فاکتوری ثبت نشده است.", kb(
            [[btn("🆕 فاکتور جدید", "flow:newinv"), btn("⬅️ فاکتورها", "a:inv")]]
        )
    lines = [f"📚 تاریخچه فاکتورها ({total} فاکتور):", "برای دیدن PDF روی هر فاکتور بزنید.", ""]
    rows = []
    for invoice in invoices:
        buyer = invoice.get("buyer_name") or customer_title(invoice)
        date = invoice.get("shamsi_date") or "—"
        number = invoice_number(invoice)
        lines.append(f"• فاکتور {number} · {date} · {buyer} · {fmt(invoice['total_toman'])}")
        rows.append(
            [
                btn(
                    f"📄 {number} · {date} · {buyer[:18]} · {fmt(invoice['total_toman'])}",
                    f"a:invpdf:{invoice['id']}",
                )
            ]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:invhist:{page - 1}"))
    if offset + INVOICE_PAGE < total:
        nav.append(btn("➡️", f"a:invhist:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ فاکتورها", "a:inv"), btn("⬅️ پنل", "admin")])
    return "\n".join(lines), kb(rows)


def admin_invoice_report_view() -> tuple[str, InlineKeyboardMarkup]:
    report = store.invoice_report()
    lines = [
        "📊 گزارش فاکتورها",
        f"تعداد فاکتورها: {report['count']}",
        f"جمع کل فاکتورها: {fmt(report['total'])}",
        f"جمع پرداخت‌ها: {fmt(report['paid'])}",
        f"مانده قابل دریافت: {fmt(report['balance'])}",
        f"میانگین هر فاکتور: {fmt(report['average'])}",
    ]
    if report["monthly"]:
        lines.append("\nبر اساس ماه:")
        for month in report["monthly"]:
            label = month["month"] or "—"
            lines.append(f"• {label} · {month['cnt']} فاکتور · {fmt(month['total'])}")
    rows = [[btn("⬅️ فاکتورها", "a:inv"), btn("⬅️ پنل", "admin")]]
    return "\n".join(lines), kb(rows)


def customer_invoices_view(customer_id: int, page: int) -> tuple[str, InlineKeyboardMarkup]:
    summary = store.get_customer_summary(customer_id)
    total = summary["invoice_count"]
    if total <= 0:
        return "هنوز فاکتوری ندارید.", kb(
            [[btn("⬅️ حساب من", "account"), btn(T.BTN_MENU, "menu")]]
        )
    offset = page * INVOICE_PAGE
    invoices = store.list_customer_invoices(customer_id, limit=INVOICE_PAGE, offset=offset)
    lines = [
        "📚 آرشیو فاکتورهای شما:",
        f"جمع کل فاکتورها: {fmt(summary['total_invoiced'])} ({total} فاکتور)",
        "برای دیدن PDF روی هر فاکتور بزنید.",
        "",
    ]
    rows = []
    for invoice in invoices:
        code = invoice_number(invoice)
        date = invoice.get("shamsi_date") or "—"
        lines.append(f"• فاکتور {code} · {date} · {fmt(invoice['total_toman'])}")
        rows.append(
            [
                btn(
                    f"📄 فاکتور {code} · {date} · {fmt(invoice['total_toman'])}",
                    f"mi:pdf:{invoice['id']}",
                )
            ]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"mi:list:{page - 1}"))
    if offset + INVOICE_PAGE < total:
        nav.append(btn("➡️", f"mi:list:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ حساب من", "account"), btn(T.BTN_MENU, "menu")])
    return "\n".join(lines), kb(rows)


def _invoice_caption(invoice: dict) -> str:
    text = (
        f"🧾 فاکتور {invoice_number(invoice)}\n"
        f"خریدار: {invoice.get('buyer_name') or '—'}\n"
        f"تاریخ: {invoice.get('shamsi_date') or '—'}\n"
        f"جمع کل: {fmt(invoice.get('total_toman'))}"
    )
    method = str(invoice.get("payment_method") or "").strip()
    if method:
        text += f"\nپرداخت: {method}"
    return text


async def send_invoice_pdf(message, invoice: dict) -> None:
    status = None
    try:
        status = await message.reply_text("⏳ در حال ساخت PDF فاکتور...")
    except TelegramError:
        status = None
    try:
        # ساخت PDF در نخ جداگانه تا ربات هنگام نصب/دانلود فونت قفل نشود
        path = await asyncio.to_thread(invoice_pdf.ensure_invoice_pdf, invoice)
    except Exception as exc:
        LOGGER.exception("ساخت PDF ناموفق بود")
        path = None
        reason = f"{type(exc).__name__}: {exc}"
    else:
        reason = invoice_pdf.last_error()
    if status is not None:
        try:
            await status.delete()
        except TelegramError:
            pass
    if path is None:
        text = T.INVOICE_PDF_ERROR
        if reason:
            text += f"\n\nجزئیات: {reason[:300]}"
        await message.reply_text(text)
        return
    try:
        with open(path, "rb") as file:
            await message.reply_document(
                document=file,
                filename=f"invoice-{invoice_number(invoice)}.pdf",
                caption=_invoice_caption(invoice)[:1024],
            )
    except Exception as exc:
        LOGGER.error("ارسال PDF ناموفق بود: %s", traceback.format_exc())
        await message.reply_text(f"⚠️ ارسال PDF ناموفق بود.\n\nجزئیات: {type(exc).__name__}: {exc}"[:400])


async def send_invoice_form(message) -> None:
    """فرم چاپی خالی فاکتور دست‌نویس را برای مدیر می‌فرستد."""
    try:
        path = await asyncio.to_thread(invoice_pdf.build_invoice_form)
    except Exception as exc:
        LOGGER.exception("ساخت فرم چاپی ناموفق بود")
        path = None
        reason = f"{type(exc).__name__}: {exc}"
    else:
        reason = invoice_pdf.last_error()
    if path is None:
        text = T.INVOICE_PDF_ERROR
        if reason:
            text += f"\n\nجزئیات: {reason[:300]}"
        await message.reply_text(text)
        return
    try:
        with open(path, "rb") as file:
            await message.reply_document(
                document=file,
                filename="invoice-form.pdf",
                caption=INVOICE_FORM_CAPTION[:1024],
            )
    except Exception as exc:
        LOGGER.error("ارسال فرم چاپی ناموفق بود: %s", traceback.format_exc())
        await message.reply_text(f"⚠️ ارسال فرم ناموفق بود.\n\nجزئیات: {type(exc).__name__}: {exc}"[:400])


# ------------------------------------------------------------ پنل مدیر
def admin_products_view(page: int) -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_products(active_only=False)
    offset = page * ADMIN_PAGE
    products = store.list_products(active_only=False, limit=ADMIN_PAGE, offset=offset)
    if not products:
        return "هنوز محصولی ثبت نشده است.", kb(
            [
                [btn(T.BTN_ADD_PRODUCT, "flow:addprod")],
                [btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")],
            ]
        )
    rows = []
    for product in products:
        mark = "✅" if product["is_active"] else "⛔️"
        code = product.get("code") or product["id"]
        rows.append([btn(f"{mark} [{code}] {product['name']} · {fmt(product['price_toman'])}", f"a:pcard:{product['id']}")])
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:prod:{page - 1}"))
    if offset + ADMIN_PAGE < total:
        nav.append(btn("➡️", f"a:prod:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn(T.BTN_ADD_PRODUCT, "flow:addprod"), btn("⬅️ پنل", "admin")])
    return f"📦 مدیریت محصولات ({total} مورد):", kb(rows)


def admin_product_card(product_id: int) -> tuple[str, InlineKeyboardMarkup]:
    product = store.get_product(product_id)
    if not product:
        return "محصول پیدا نشد.", kb([[btn("⬅️ محصولات", "a:prod:0")]])
    stock = "نامحدود" if product["stock"] is None else product["stock"]
    lines = [
        f"📦 {product['name']}",
        f"کد کالا: {product.get('code') or product['id']}",
        f"دسته: {product['category_name'] or '—'}",
        f"قیمت: {fmt(product['price_toman'])}",
        f"موجودی: {stock}",
        f"گزینه‌ها: {'، '.join(product['options']) if product['options'] else '—'}",
        f"وضعیت: {'فعال' if product['is_active'] else 'غیرفعال'}",
        f"عکس: {'دارد' if product['photo_file_id'] else 'ندارد'}",
    ]
    if product["description"]:
        lines += ["", product["description"][:300]]
    rows = [
        [btn("💰 قیمت", f"flow:price:{product_id}"), btn("📦 موجودی", f"flow:stock:{product_id}")],
        [btn("✏️ نام", f"flow:name:{product_id}"), btn("🏷 کد کالا", f"flow:code:{product_id}")],
        [btn("📝 توضیحات", f"flow:desc:{product_id}"), btn("🖼 عکس", f"flow:photo:{product_id}")],
        [btn("🎨 گزینه‌ها", f"flow:opts:{product_id}")],
        [btn("🔁 فعال/غیرفعال", f"a:ptoggle:{product_id}"), btn("🗑 حذف", f"a:pdel:{product_id}")],
        [btn("⬅️ محصولات", "a:prod:0"), btn("⬅️ پنل", "admin")],
    ]
    return "\n".join(lines), kb(rows)


def admin_orders_view(page: int) -> tuple[str, InlineKeyboardMarkup]:
    pending = store.list_orders("pending", limit=100)
    if not pending:
        return T.NO_PENDING, kb([[btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")]])
    chunk = pending[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    lines = [f"⏳ سفارش‌های در انتظار تایید ({len(pending)} مورد):"]
    rows = []
    for order in chunk:
        lines.append(
            f"#{order['id']} · {customer_title(order)} · {fmt(order['total_toman'])}"
        )
        rows.append(
            [btn(f"#{order['id']} · {customer_title(order)[:20]} · {fmt(order['total_toman'])}", f"a:ocard:{order['id']}")]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:orders:{page - 1}"))
    if (page + 1) * PAGE_SIZE < len(pending):
        nav.append(btn("➡️", f"a:orders:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")])
    return "\n".join(lines), kb(rows)


def admin_order_card(order_id: int) -> tuple[str, InlineKeyboardMarkup]:
    order = store.get_order(order_id)
    if not order:
        return "سفارش پیدا نشد.", kb([[btn("⬅️ سفارش‌ها", "a:orders:0")]])
    status = T.STATUS_LABELS.get(order["status"], order["status"])
    lines = [
        f"🧾 سفارش #{order['id']}",
        f"وضعیت: {status}",
        f"مشتری: {customer_title(order)} ({order['customer_id']})",
    ]
    if order.get("phone"):
        lines.append(f"تماس: {order['phone']}")
    lines.append(f"جمع: {fmt(order['total_toman'])}")
    lines.append("\nاقلام:")
    for item in order["items"]:
        option = f" ({item['option_text']})" if item["option_text"] else ""
        lines.append(
            f"• {item['product_name']}{option} × {item['quantity']} = {fmt(item['line_total_toman'])}"
        )
    if order["customer_note"]:
        lines.append(f"\nیادداشت مشتری: {order['customer_note']}")
    rows = []
    if order["status"] == "pending":
        rows.append([btn(T.BTN_APPROVE, f"a:approve:{order_id}")])
        rows.append([btn(T.BTN_REJECT, f"a:reject:{order_id}")])
    rows.append([btn("⬅️ سفارش‌ها", "a:orders:0"), btn("⬅️ پنل", "admin")])
    return "\n".join(lines), kb(rows)


def admin_customers_view(page: int, search: str = "") -> tuple[str, InlineKeyboardMarkup]:
    total = store.count_customers(search)
    offset = page * PAGE_SIZE
    customers = store.list_customers(search=search, limit=PAGE_SIZE, offset=offset)
    title = f"👥 مشتریان ({total} نفر){' · جست‌وجو: ' + search if search else ''}"
    if not customers:
        return T.NO_CUSTOMERS, kb(
            [
                [btn("👤 مشتری جدید", "a:addcust")],
                [btn("🔍 جست‌وجو", "flow:csearch")],
                [btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")],
            ]
        )
    rows = []
    for customer in customers:
        rows.append(
            [btn(f"{customer_title(customer)} · {store.balance_label(customer['balance'])}", f"a:ccard:{customer['telegram_id']}")]
        )
    nav = []
    if page > 0:
        nav.append(btn("⬅️", f"a:cust:{page - 1}"))
    if offset + PAGE_SIZE < total:
        nav.append(btn("➡️", f"a:cust:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("👤 مشتری جدید", "a:addcust"), btn("🔍 جست‌وجو", "flow:csearch")])
    rows.append([btn("⬅️ پنل", "admin")])
    return title, kb(rows)


def admin_customer_card(customer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    customer = store.get_customer(customer_id)
    if not customer:
        return "مشتری پیدا نشد.", kb([[btn("⬅️ مشتریان", "a:cust:0")]])
    summary = store.get_customer_summary(customer_id)
    invoices = store.list_customer_invoices(customer_id, limit=3)
    lines = [
        f"👤 {customer_title(customer)}",
        f"آیدی: {customer_id}",
        f"یوزرنیم: @{customer['username']}" if customer.get("username") else "یوزرنیم: —",
        f"تلفن: {customer.get('phone') or '—'}",
        "",
        f"جمع فاکتورها: {fmt(summary['total_invoiced'])}",
        f"پرداخت‌ها: {fmt(summary['total_paid'])}",
        f"مانده: {store.balance_label(summary['balance'])}",
        f"سفارش در انتظار: {summary['pending_count']}",
    ]
    if invoices:
        lines.append("\nآخرین فاکتورها:")
        for invoice in invoices:
            remaining = int(invoice["total_toman"]) - int(invoice["paid_toman"])
            code = invoice_number(invoice)
            date = invoice.get("shamsi_date") or "—"
            lines.append(
                f"• فاکتور {code} · {date} · {fmt(invoice['total_toman'])} · "
                f"{'تسویه' if remaining <= 0 else 'مانده ' + fmt(remaining)}"
            )
    cid = customer_id
    rows = [
        [btn("💵 ثبت پرداخت", f"flow:pay:{cid}"), btn("🧾 فاکتور دستی", f"flow:inv:{cid}")],
        [btn("📞 شماره تماس", f"flow:phone:{cid}"), btn("✉️ پیام به مشتری", f"flow:msg:{cid}")],
        [btn("⬅️ مشتریان", "a:cust:0"), btn("⬅️ پنل", "admin")],
    ]
    return "\n".join(lines), kb(rows)


def admin_stats_view() -> tuple[str, InlineKeyboardMarkup]:
    stats = store.get_stats()
    debtors = store.list_debtors(5)
    lines = [
        "📊 آمار فروشگاه",
        f"مشتریان: {stats['customers']}",
        f"محصولات فعال: {stats['active_products']}",
        f"سفارش در انتظار: {stats['pending_orders']}",
        f"جمع فاکتورها: {fmt(stats['total_invoiced'])}",
        f"جمع دریافتی‌ها: {fmt(stats['total_paid'])}",
        f"مانده قابل دریافت: {fmt(stats['receivable'])}",
        f"فروش ۷ روز اخیر: {fmt(stats['week_invoiced'])}",
    ]
    if debtors:
        lines.append("\nبیشترین بدهکاران:")
        for debtor in debtors:
            lines.append(f"• {customer_title(debtor)}: {fmt(debtor['balance'])}")
    return "\n".join(lines), kb([[btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")]])


def admin_settings_view() -> tuple[str, InlineKeyboardMarkup]:
    settings = store.get_settings()
    lines = [
        "⚙️ تنظیمات فروشگاه",
        f"نام فروشگاه: {settings.get('shop_name')}",
        f"مدل دستیار: {settings.get('ai_model')}",
        f"دستیار: {'روشن' if settings.get('ai_enabled') == '1' else 'خاموش'}",
        f"ساعت پاسخ‌گویی: {settings.get('support_hours') or '—'}",
        "حذف خودکار فاکتورها: بعد از ۱ سال و نیم (۱۸ ماه)",
        "",
        f"متن خوش‌آمد:\n{settings.get('welcome_text', '')[:400]}",
        "",
        f"اطلاعات تماس:\n{settings.get('contact_info', '')[:300]}",
    ]
    rows = [
        [btn("✏️ متن خوش‌آمد", "flow:set:welcome_text"), btn("✏️ اطلاعات تماس", "flow:set:contact_info")],
        [btn("🤖 مدل دستیار", "flow:set:ai_model"), btn("🔁 روشن/خاموش دستیار", "a:aitoggle")],
        [btn("⬅️ پنل", "admin"), btn(T.BTN_MENU, "menu")],
    ]
    return "\n".join(lines), kb(rows)


# --------------------------------------------------------- اعلان‌ها
async def notify_admin_new_order(application, order_id: int) -> None:
    order = store.get_order(order_id)
    if not order:
        return
    lines = [
        f"{T.ADMIN_NEW_ORDER} #{order_id}",
        f"مشتری: {customer_title(order)} ({order['customer_id']})",
        f"مبلغ: {fmt(order['total_toman'])}",
        "",
    ]
    for item in order["items"]:
        option = f" ({item['option_text']})" if item["option_text"] else ""
        lines.append(f"• {item['product_name']}{option} × {item['quantity']}")
    if order["customer_note"]:
        lines.append(f"\nیادداشت: {order['customer_note']}")
    lines.append("\nبرای تایید: /admin")
    try:
        await application.bot.send_message(
            ADMIN_ID,
            "\n".join(lines),
            reply_markup=kb([[btn("پنل مدیریت", "admin")]]),
        )
    except TelegramError:
        pass


async def notify_customer(application, customer_id: int, text: str) -> None:
    try:
        await application.bot.send_message(customer_id, text, reply_markup=main_reply_markup(customer_id))
    except TelegramError:
        pass


# ----------------------------------------------------------- دستورها
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.effective_message is None:
        return
    store.upsert_customer(user.id, user.username or "", user.first_name or "", user.last_name or "")
    settings = store.get_settings()
    text = "🌸 " + settings.get("shop_name", T.SHOP_TITLE) + "\n\n" + settings.get(
        "welcome_text", T.DEFAULT_WELCOME
    )
    contact = settings.get("contact_info", "")
    if contact:
        text += "\n\n" + contact
    if is_admin(user.id):
        text += "\n\n(شما مدیر هستید؛ /admin را بزنید.)"
    await update.effective_message.reply_text(text[:4096], reply_markup=main_reply_markup(user.id))


async def cmd_adminid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user and update.effective_message:
        await update.effective_message.reply_text(
            f"آیدی عددی شما: {user.id}\nاین عدد را در فایل admin_id.txt بگذارید."
        )


async def cmd_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.effective_message is None:
        return
    if not is_admin(user.id):
        await update.effective_message.reply_text(T.NOT_ADMIN)
        return
    await update.effective_message.reply_text(T.ADMIN_TITLE, reply_markup=admin_markup())


async def cmd_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """شروع «فاکتور از عکس» بدون دکمه؛ فقط برای مدیر."""
    user = update.effective_user
    message = update.effective_message
    if user is None or message is None:
        return
    if not is_admin(user.id):
        await message.reply_text(T.NOT_ADMIN)
        return
    context.user_data["flow"] = {"key": "newinv_photo", "items": []}
    await message.reply_text(ASK_INVOICE_PHOTO, reply_markup=_photo_start_markup())


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("flow", None)
    context.user_data.pop("wizard", None)
    if update.effective_message:
        await update.effective_message.reply_text(
            T.CANCELLED, reply_markup=menu_markup(update.effective_user.id)
        )
    return ConversationHandler.END




def _uptime() -> str:
    seconds = int(time.time() - START_TIME)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days} روز")
    if hours:
        parts.append(f"{hours} ساعت")
    if minutes:
        parts.append(f"{minutes} دقیقه")
    parts.append(f"{secs} ثانیه")
    return " و ".join(parts)


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or update.effective_message is None:
        return
    if not is_admin(user.id):
        await update.effective_message.reply_text(T.NOT_ADMIN)
        return
    stats = store.get_stats()
    lines = [
        "🟢 وضعیت ربات",
        f"روشن از: {_uptime()}",
        f"دیتابیس: {DB_PATH}",
        f"مشتریان: {stats['customers']}",
        f"محصولات فعال: {stats['active_products']}",
        f"سفارش در انتظار: {stats['pending_orders']}",
        f"مانده قابل دریافت: {store.fmt_toman(stats['receivable'])}",
        f"دستیار: {'روشن' if store.get_setting('ai_enabled', '1') == '1' else 'خاموش'}",
        f"نسخهٔ کد: {BOT_VERSION}",
    ]
    await update.effective_message.reply_text("\n".join(lines), reply_markup=admin_markup())


# ----------------------------------------------------- منوی مشتری
async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or query.message is None:
        return
    await ack(query)
    data = query.data or ""
    user = query.from_user
    store.upsert_customer(user.id, user.username or "", user.first_name or "", user.last_name or "")
    customer_id = user.id

    if data.startswith(("a:", "ni:")) and not is_admin(user.id):
        await show(update, T.NOT_ADMIN, menu_markup(user.id))
        return

    # فرم چاپی خالی فاکتور دست‌نویس
    if data == "ni:form":
        await send_invoice_form(query.message)
        return

    # اگر دکمهٔ «فاکتور از عکس» از مسیر ConversationHandler رد نشد، اینجا شروع شود
    if data == "ni:photo":
        await photo_entry(update, context)
        return

    if data == "menu":
        await show(update, "🏠 منوی اصلی فروشگاه:", menu_markup(user.id))
        return

    if data == "shop":
        text, markup = categories_view()
        await show(update, text, markup)
        return

    if data.startswith("cat:"):
        parts = data.split(":")
        category_id = int(parts[1])
        page = int(parts[2]) if len(parts) > 2 else 0
        text, markup = products_view(category_id, page)
        await show(update, text, markup)
        return

    if data.startswith("prod:"):
        product = store.get_product(int(data.split(":")[1]), active_only=True)
        if not product:
            await show(update, T.PRODUCT_UNAVAILABLE, kb([[btn("⬅️ فروشگاه", "shop")]]))
            return
        await show_product(update, context, product)
        return

    if data.startswith("opt:"):
        _, product_id, index = data.split(":")
        product = store.get_product(int(product_id), active_only=True)
        if not product:
            await show(update, T.PRODUCT_UNAVAILABLE, kb([[btn("⬅️ فروشگاه", "shop")]]))
            return
        selected = int(index)
        context.user_data.setdefault("selected_option", {})[int(product_id)] = selected
        option = product["options"][selected] if product["options"] else ""
        await show(update, product_text(product, option), product_markup(product, selected))
        return

    if data.startswith("add:"):
        product_id = int(data.split(":")[1])
        product = store.get_product(product_id, active_only=True)
        if not product:
            await show(update, T.PRODUCT_UNAVAILABLE, kb([[btn("⬅️ فروشگاه", "shop")]]))
            return
        selected = context.user_data.get("selected_option", {}).get(product_id, 0)
        option = product["options"][selected] if product["options"] else ""
        result = store.add_to_cart(customer_id, product_id, option, 1)
        if not result["ok"]:
            reason = "موجودی این محصول محدود است." if result["reason"] == "stock" else T.PRODUCT_UNAVAILABLE
            await show(update, product_text(product, option, "⚠️ " + reason), product_markup(product, selected))
            return
        note = f"✅ {T.ADDED_TO_CART} (تعداد در سبد: {result['quantity']})"
        await show(update, product_text(product, option, note), product_markup(product, selected))
        return

    if data == "cart" or data.startswith("cart:"):
        if data.startswith("cart:inc") or data.startswith("cart:dec") or data.startswith("cart:del"):
            _, action, item_id = data.split(":")
            item = store.get_cart_item(customer_id, int(item_id))
            if item:
                if action == "inc":
                    store.set_cart_quantity(customer_id, int(item_id), int(item["quantity"]) + 1)
                elif action == "dec":
                    store.set_cart_quantity(customer_id, int(item_id), int(item["quantity"]) - 1)
                else:
                    store.delete_cart_item(customer_id, int(item_id))
        elif data == "cart:clear":
            store.clear_cart(customer_id)
        text, markup = cart_view(customer_id)
        await show(update, text, markup)
        return

    if data == "account":
        text, markup = account_view(customer_id)
        await show(update, text, markup)
        return

    if data == "orders":
        text, markup = customer_orders_view(customer_id)
        await show(update, text, markup)
        return

    if data.startswith("mi:list:"):
        text, markup = customer_invoices_view(customer_id, int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("mi:pdf:"):
        invoice = store.get_invoice(int(data.split(":")[2]))
        if not invoice or int(invoice["customer_id"]) != customer_id:
            await show(update, "فاکتور پیدا نشد.", kb([[btn("⬅️ حساب من", "account")]]))
            return
        await send_invoice_pdf(query.message, invoice)
        return

    if data == "ai":
        store.set_ai_mode(customer_id, True)
        await show(update, T.AI_GUIDE, kb([[btn("🔄 پاک کردن حافظه", "ai:reset")], [btn(T.BTN_MENU, "menu")]]))
        return

    if data == "ai:reset":
        store.clear_ai_history(customer_id)
        await show(update, T.AI_RESET, kb([[btn(T.BTN_MENU, "menu")]]))
        return

    if data == "checkout:skip":
        order_id = store.create_order_from_cart(customer_id, "")
        context.user_data.pop("flow", None)
        if not order_id:
            text, markup = cart_view(customer_id)
            await show(update, T.CART_EMPTY, markup)
            return
        await show(update, T.ORDER_SUBMITTED + f"\nشماره سفارش: #{order_id}", menu_markup(user.id))
        await notify_admin_new_order(context.application, order_id)
        return

    if data == "cancel":
        context.user_data.pop("flow", None)
        context.user_data.pop("wizard", None)
        await show(update, T.CANCELLED, menu_markup(user.id))
        return

    # ------------------------------------------------------ پنل مدیر
    if data == "admin":
        await show(update, T.ADMIN_TITLE, admin_markup())
        return

    if data == "a:inv":
        text, markup = admin_invoice_menu()
        await show(update, text, markup)
        return

    if data.startswith("a:invhist:"):
        text, markup = admin_invoice_history(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data == "a:invreport":
        text, markup = admin_invoice_report_view()
        await show(update, text, markup)
        return

    if data.startswith("a:invpdf:"):
        invoice = store.get_invoice(int(data.split(":")[2]))
        if not invoice:
            await show(update, "فاکتور پیدا نشد.", kb([[btn("⬅️ تاریخچه", "a:invhist:0")]]))
            return
        await send_invoice_pdf(query.message, invoice)
        return

    if data.startswith("ni:page:"):
        text, markup = new_invoice_customers_view(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("ni:ocrpage:"):
        flow = context.user_data.get("flow") or {}
        if flow.get("key") != "newinv_photo_buyer" or not flow.get("ocr"):
            await show(
                update,
                "برای فاکتور از عکس، اول عکس فاکتور را بفرستید.",
                kb([[btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        text, markup = _ocr_buyer_view(flow, int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("ni:ocrbuy:"):
        flow = context.user_data.get("flow") or {}
        if flow.get("key") != "newinv_photo_buyer" or not flow.get("ocr"):
            await show(
                update,
                "برای فاکتور از عکس، اول عکس فاکتور را بفرستید.",
                kb([[btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        customer = store.get_customer(int(data.split(":")[2]))
        if not customer:
            await show(update, "مشتری پیدا نشد.", admin_markup())
            return
        ocr = flow["ocr"]
        flow["buyer_id"] = int(customer["telegram_id"])
        flow["buyer_name"] = customer_title(customer)
        flow["ocr_buyer"] = ocr.get("buyer_name") or ""
        flow["items"] = flow.get("items") or ocr.get("items") or []
        flow["note"] = ocr.get("note") or ""
        flow["invoice_no"] = ocr.get("invoice_number") or flow.get("invoice_no") or ""
        flow["grand_total"] = int(ocr.get("grand_total") or 0)
        context.user_data["flow"] = flow
        if ocr.get("date"):
            flow["date"] = ocr["date"]
            flow["key"] = "newinv_item"
            await show(update, _newinv_item_prompt(flow)[:4096], _newinv_markup())
        else:
            flow["key"] = "newinv"
            prompt = T.ASK_INVOICE_DATE + f"\n\nخریدار: {flow['buyer_name']}"
            markup = kb(
                [
                    [btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")],
                    [btn("✏️ اصلاح اقلام", "ni:editlist"), btn(T.BTN_CANCEL, "cancel")],
                ]
            )
            await show(update, prompt[:4096], markup)
        return

    if data == "ni:invno":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv"):
            await show(
                update,
                "برای اصلاح شماره فاکتور، اول فاکتور جدید را شروع کنید.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        if flow.get("key") != "newinv_invno":
            current = flow.get("key")
            if current in ("newinv_photo_buyer", "newinv_item", "newinv_editlist"):
                flow["return_key"] = current
            else:
                flow["return_key"] = (
                    "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
                )
        flow["key"] = "newinv_invno"
        context.user_data["flow"] = flow
        prompt = (
            "✏️ شماره فاکتور\n\n"
            f"شماره فعلی: {flow.get('invoice_no') or '—'}\n\n"
            "شمارهٔ روی برگهٔ فاکتور را بفرستید (فقط عدد، مثل 7769).\n"
            "اگر شماره ندارد، یک نقطه «.» بفرستید."
        )
        markup = kb([[btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")]])
        await show(update, prompt[:4096], markup)
        return

    if data == "ni:date":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv"):
            await show(
                update,
                "برای اصلاح تاریخ، اول فاکتور جدید را شروع کنید.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        if flow.get("key") != "newinv_date":
            current = flow.get("key")
            if current in ("newinv_photo_buyer", "newinv_item", "newinv_editlist"):
                flow["return_key"] = current
            else:
                flow["return_key"] = (
                    "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
                )
        flow["key"] = "newinv_date"
        context.user_data["flow"] = flow
        prompt = (
            "✏️ تاریخ فاکتور\n\n"
            f"تاریخ فعلی: {flow.get('date') or '—'}\n\n"
            "تاریخ شمسی را به شکل 1405/09/26 بفرستید.\n"
            "اگر خالی باشد، تاریخ امروز ثبت می‌شود."
        )
        markup = kb(
            [
                [btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")],
                [btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")],
            ]
        )
        await show(update, prompt[:4096], markup)
        return

    if data == "ni:editlist":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv"):
            await show(
                update,
                "برای اصلاح فاکتور، اول فاکتور جدید را شروع کنید.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        flow.setdefault("items", [])
        if flow.get("key") in ("newinv_photo_buyer", "newinv_item"):
            flow["return_key"] = (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
        flow["key"] = "newinv_editlist"
        context.user_data["flow"] = flow
        text, markup = _items_edit_view(flow)
        await show(update, text[:4096], markup)
        return

    if data.startswith(("ni:edit:", "ni:del:")):
        flow = context.user_data.get("flow") or {}
        items = flow.get("items") or []
        if not str(flow.get("key", "")).startswith("newinv") or not items:
            await show(
                update,
                "قلمی برای اصلاح نیست.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        index = int(data.split(":")[2])
        if not (0 <= index < len(items)):
            text, markup = _items_edit_view(flow)
            await show(update, "این قلم پیدا نشد.\n\n" + text[:3900], markup)
            return
        if data.startswith("ni:del:"):
            items.pop(index)
            flow["items"] = items
            flow["key"] = "newinv_editlist"
            context.user_data["flow"] = flow
            text, markup = _items_edit_view(flow)
            await show(update, "🗑 قلم حذف شد.\n\n" + text[:3900], markup)
            return
        if flow.get("key") in ("newinv_photo_buyer", "newinv_item"):
            flow["return_key"] = (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
        flow["edit_index"] = index
        flow["key"] = "newinv_edit_item"
        context.user_data["flow"] = flow
        item = items[index]
        prompt = (
            f"✏️ اصلاح قلم {index + 1}\n\n"
            f"فعلی: {item.get('code') or '—'} | {item.get('name')} | "
            f"{int(item.get('unit_price') or 0)} | {item.get('quantity')}\n\n"
            "مقدار جدید را در یک خط با همین قالب بفرستید:\nکد جنس | نام جنس | قیمت واحد | تعداد"
        )
        markup = kb(
            [
                [btn("🗑 حذف این قلم", f"ni:del:{index}")],
                [btn("⬅️ بازگشت به اقلام", "ni:editlist"), btn(T.BTN_CANCEL, "cancel")],
            ]
        )
        await show(update, prompt[:4096], markup)
        return

    if data == "ni:additem":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv"):
            await show(
                update,
                "برای افزودن قلم، اول فاکتور جدید را شروع کنید.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📷 فاکتور از عکس", "ni:photo")]]),
            )
            return
        if flow.get("key") in ("newinv_photo_buyer", "newinv_item"):
            flow["return_key"] = (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
        flow["key"] = "newinv_add_item"
        context.user_data["flow"] = flow
        prompt = (
            "➕ قلم جدید فاکتور را در یک خط بفرستید:\n"
            "کد جنس | نام جنس | قیمت واحد | تعداد\n"
            "مثال: 101 | شال نخی | 450000 | 2"
        )
        markup = kb([[btn("⬅️ بازگشت به اقلام", "ni:editlist")], [btn(T.BTN_CANCEL, "cancel")]])
        await show(update, prompt, markup)
        return

    if data == "ni:newcust":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv") and not flow.get("ocr"):
            await show(
                update,
                "برای ساخت مشتری جدید، اول فاکتور از عکس را شروع کنید.",
                kb([[btn("📷 فاکتور از عکس", "ni:photo"), btn("🆕 فاکتور جدید", "flow:newinv")]]),
            )
            return
        flow["key"] = "newinv_newcust"
        context.user_data["flow"] = flow
        prompt = "👤 مشتری جدید\n\nنام و نام خانوادگی مشتری را بفرستید."
        hint = (flow.get("ocr") or {}).get("buyer_name") or flow.get("ocr_buyer") or ""
        if hint:
            prompt += f"\nنام روی برگه: {hint}"
        prompt += (
            "\n\nاگر آیدی عددی تلگرام مشتری را می‌دانید، این‌طور بفرستید:\n"
            "آیدی عددی | نام مشتری\n"
            "مثال: 123456789 | زهرا احمدی"
        )
        markup = kb([[btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")]])
        await show(update, prompt[:4096], markup)
        return

    if data == "ni:saveprods":
        flow = context.user_data.get("flow") or {}
        items = flow.get("items") or (flow.get("ocr") or {}).get("items") or []
        if not items:
            await show(update, "قلمی برای ذخیره نیست.", kb([[btn("⬅️ بازگشت", "ni:back")]]))
            return
        created = store.add_products_from_items(items)
        await show(
            update,
            f"✅ {created} محصول به کاتالوگ اضافه شد (با کد خودکار).\n\n"
            + ("برای دیدن: پنل مدیر → محصولات" if created else "ممکن است کدها تکراری باشند."),
            kb([[btn("⬅️ بازگشت", "ni:back")]]),
        )
        return

    if data == "ni:mkcust":
        flow = context.user_data.get("flow") or {}
        name = (flow.get("ocr") or {}).get("buyer_name") or flow.get("ocr_buyer") or ""
        name = (name or "").strip()
        if not name:
            await show(update, "نام خریدار خوانده نشد.", kb([[btn("👤 مشتری جدید", "ni:newcust")]]))
            return
        customer_id = store.create_manual_customer(name)
        customer = store.get_customer(customer_id)
        flow["buyer_id"] = int(customer_id)
        flow["buyer_name"] = customer_title(customer or {"first_name": name})
        context.user_data["flow"] = flow
        if flow.get("date"):
            flow["key"] = "newinv_item"
        else:
            flow["key"] = "newinv"
        context.user_data["flow"] = flow
        if flow.get("date"):
            text, markup = _newinv_item_prompt(flow), _newinv_markup()
        else:
            text = T.ASK_INVOICE_DATE + f"\n\nخریدار: {flow['buyer_name']}"
            markup = kb(
                [
                    [btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")],
                    [btn("✏️ اصلاح اقلام", "ni:editlist"), btn(T.BTN_CANCEL, "cancel")],
                ]
            )
        await show(update, f"✅ مشتری «{flow['buyer_name']}» ساخته شد.\n\n" + text[:3900], markup)
        return

    if data == "ni:back":
        flow = context.user_data.get("flow") or {}
        if not str(flow.get("key", "")).startswith("newinv"):
            await show(update, "فاکتور فعالی نیست.", kb([[btn("⬅️ فاکتورها", "a:inv")]]))
            return
        if flow.get("key") == "newinv_invno":
            target = flow.pop("return_key", "") or (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
            flow["key"] = target
            context.user_data["flow"] = flow
            if target == "newinv_photo_buyer":
                text, markup = _ocr_buyer_view(flow, 0)
            elif target == "newinv_editlist":
                text, markup = _items_edit_view(flow)
            else:
                text, markup = _newinv_item_prompt(flow), _newinv_markup()
            await show(update, text[:4096], markup)
            return
        if flow.get("key") == "newinv_date":
            target = flow.pop("return_key", "") or (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
            flow["key"] = target
            context.user_data["flow"] = flow
            if target == "newinv_photo_buyer":
                text, markup = _ocr_buyer_view(flow, 0)
            elif target == "newinv_editlist":
                text, markup = _items_edit_view(flow)
            else:
                text, markup = _newinv_item_prompt(flow), _newinv_markup()
            await show(update, text[:4096], markup)
            return
        if flow.get("ocr") and not flow.get("buyer_id"):
            flow["key"] = "newinv_photo_buyer"
            context.user_data["flow"] = flow
            text, markup = _ocr_buyer_view(flow, 0)
            await show(update, text[:4096], markup)
            return
        if flow.get("buyer_id") and not flow.get("date"):
            flow["key"] = "newinv"
            context.user_data["flow"] = flow
            prompt = T.ASK_INVOICE_DATE + f"\n\nخریدار: {flow.get('buyer_name') or '—'}"
            markup = kb(
                [
                    [btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")],
                    [btn("✏️ اصلاح اقلام", "ni:editlist"), btn(T.BTN_CANCEL, "cancel")],
                ]
            )
            await show(update, prompt[:4096], markup)
            return
        if not flow.get("buyer_id"):
            await show(
                update,
                "اول خریدار فاکتور را انتخاب کنید.",
                kb([[btn("⬅️ انتخاب خریدار", "flow:newinv"), btn(T.BTN_CANCEL, "cancel")]]),
            )
            return
        flow["key"] = "newinv_item"
        context.user_data["flow"] = flow
        await show(update, _newinv_item_prompt(flow)[:4096], _newinv_markup())
        return

    if data == "ni:today":
        flow = context.user_data.get("flow") or {}
        if flow.get("key") == "newinv":
            flow["date"] = store.today_shamsi()
            flow["key"] = "newinv_item"
            await show(update, _newinv_item_prompt(flow), _newinv_markup())
            return
        if flow.get("key") == "newinv_date":
            flow["date"] = store.today_shamsi()
            target = flow.pop("return_key", "") or (
                "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
            )
            flow["key"] = target
            context.user_data["flow"] = flow
            if target == "newinv_photo_buyer":
                text, markup = _ocr_buyer_view(flow, 0)
            elif target == "newinv_editlist":
                text, markup = _items_edit_view(flow)
            else:
                text, markup = _newinv_item_prompt(flow), _newinv_markup()
            await show(update, text[:4096], markup)
            return
        await show(update, "برای فاکتور جدید از «فاکتور جدید» شروع کنید.", admin_markup())
        return

    if data == "ni:finish":
        flow = context.user_data.get("flow") or {}
        if flow.get("key") not in ("newinv_item", "newinv_pay") or not flow.get("items"):
            await show(update, T.INVALID_INVOICE_ITEM, kb([[btn("⬅️ فاکتورها", "a:inv")]]))
            return
        if not flow.get("buyer_id"):
            await show(
                update,
                "اول خریدار فاکتور را انتخاب کنید.",
                kb([[btn("⬅️ انتخاب خریدار", "flow:newinv"), btn(T.BTN_CANCEL, "cancel")]]),
            )
            return
        flow["key"] = "newinv_pay"
        context.user_data["flow"] = flow
        text, markup = _invoice_pay_view(flow)
        await show(update, text[:4096], markup)
        return

    if data.startswith("ni:save:"):
        mode = data.split(":", 2)[2]
        flow = context.user_data.get("flow") or {}
        if flow.get("key") != "newinv_pay" or not flow.get("items") or not flow.get("buyer_id"):
            await show(
                update,
                "فاکتور فعالی برای ثبت نیست.",
                kb([[btn("🆕 فاکتور جدید", "flow:newinv"), btn("📚 تاریخچه", "a:invhist:0")]]),
            )
            return
        labels = {"cash": "نقدی", "credit": "به حساب مشتری"}
        if mode not in labels:
            text, markup = _invoice_pay_view(flow)
            await show(update, text[:4096], markup)
            return
        label = labels[mode]
        buyer_id = int(flow["buyer_id"])
        try:
            invoice_id = store.create_item_invoice(
                buyer_id,
                flow.get("date", ""),
                flow["items"],
                user.id,
                flow.get("note", ""),
                invoice_no=flow.get("invoice_no", ""),
                payment_method=label,
            )
        except ValueError:
            await show(update, T.INVALID_INVOICE_ITEM, kb([[btn("⬅️ فاکتورها", "a:inv")]]))
            return
        invoice = store.get_invoice(invoice_id)
        if mode == "cash":
            store.add_payment(
                buyer_id,
                int(invoice["total_toman"]),
                "پرداخت نقدی",
                user.id,
                invoice_id,
            )
            invoice = store.get_invoice(invoice_id)
        context.user_data.pop("flow", None)
        code = invoice_number(invoice)
        paid_line = (
            f"\n💳 پرداخت نقدی: {fmt(invoice['total_toman'])} (به حساب مشتری اضافه نشد)"
            if mode == "cash"
            else "\n📄 فاکتور به حساب و پروفایل مشتری ثبت شد."
        )
        await notify_customer(
            context.application,
            buyer_id,
            f"🧾 فاکتور {code} به مبلغ {fmt(invoice['total_toman'])} صادر شد."
            + ("\nپرداخت: نقدی" if mode == "cash" else "\nبه حساب شما ثبت شد.")
            + "\nبرای دیدن PDF به «حساب من» بروید و روی ردیف فاکتور بزنید.",
        )
        await show(
            update,
            f"{T.INVOICE_CREATED}{paid_line}\n\n{_invoice_caption(invoice)}",
            kb([[btn("⬅️ فاکتورها", "a:inv"), btn("📚 تاریخچه", "a:invhist:0")]]),
        )
        await send_invoice_pdf(query.message, invoice)
        return

    if data.startswith("a:prod:"):
        text, markup = admin_products_view(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:pcard:"):
        text, markup = admin_product_card(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:ptoggle:"):
        store.toggle_product(int(data.split(":")[2]))
        text, markup = admin_product_card(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:pdel:"):
        store.delete_product(int(data.split(":")[2]))
        text, markup = admin_products_view(0)
        await show(update, T.DELETED + "\n\n" + text, markup)
        return

    if data == "a:cats":
        categories = store.list_categories(active_only=False)
        lines = ["🗂 دسته‌بندی‌ها:"]
        rows = []
        for category in categories:
            state = "✅" if category["is_active"] else "⛔️"
            lines.append(f"• {state} {category['name']} ({category['product_count']} محصول)")
            rows.append([btn(f"{state} {category['name']}", f"a:ctoggle:{category['id']}")])
        if not categories:
            lines.append("دسته‌ای ثبت نشده است.")
        rows.append([btn(T.BTN_ADD_CATEGORY, "flow:addcat"), btn("⬅️ پنل", "admin")])
        await show(update, "\n".join(lines), kb(rows))
        return

    if data.startswith("a:ctoggle:"):
        store.toggle_category(int(data.split(":")[2]))
        categories = store.list_categories(active_only=False)
        rows = []
        lines = ["🗂 دسته‌بندی‌ها:"]
        for category in categories:
            state = "✅" if category["is_active"] else "⛔️"
            lines.append(f"• {state} {category['name']} ({category['product_count']} محصول)")
            rows.append([btn(f"{state} {category['name']}", f"a:ctoggle:{category['id']}")])
        rows.append([btn(T.BTN_ADD_CATEGORY, "flow:addcat"), btn("⬅️ پنل", "admin")])
        await show(update, "\n".join(lines), kb(rows))
        return

    if data.startswith("a:orders:"):
        text, markup = admin_orders_view(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:ocard:"):
        text, markup = admin_order_card(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:approve:"):
        order_id = int(data.split(":")[2])
        result = store.approve_order(order_id, ADMIN_ID)
        if result["ok"]:
            code = 1000 + int(result["invoice_id"])
            await notify_customer(
                context.application,
                result["customer_id"],
                f"✅ سفارش #{order_id} شما تایید شد.\n"
                f"فاکتور {code} به مبلغ {fmt(result['total'])} صادر گردید.\n"
                "برای دیدن PDF به «حساب من» بروید.",
            )
            message = f"{T.APPROVED}\nفاکتور: {code}\nمبلغ: {fmt(result['total'])}"
        elif result.get("reason") == "already":
            old = result.get("invoice_id")
            message = f"این سفارش قبلاً تایید شده است (فاکتور {1000 + int(old) if old else ''})."
        else:
            message = "این سفارش قابل تایید نیست."
        text, markup = admin_orders_view(0)
        await show(update, message + "\n\n" + text, markup)
        return

    if data.startswith("a:reject:"):
        order_id = int(data.split(":")[2])
        result = store.reject_order(order_id, ADMIN_ID)
        if result.get("ok"):
            await notify_customer(
                context.application,
                result["customer_id"],
                f"❌ سفارش #{order_id} تایید نشد. برای اطلاعات بیشتر با ادمین در تماس باشید.",
            )
        text, markup = admin_orders_view(0)
        await show(update, T.REJECTED + "\n\n" + text, markup)
        return

    if data == "a:addcust":
        context.user_data["flow"] = {"key": "addcust"}
        prompt = "👤 مشتری جدید\n\nنام و نام خانوادگی مشتری را بفرستید."
        prompt += (
            "\n\nاگر آیدی عددی تلگرام مشتری را می‌دانید، این‌طور بفرستید:\n"
            "آیدی عددی | نام مشتری\n"
            "مثال: 123456789 | زهرا احمدی"
        )
        markup = kb([[btn("⬅️ مشتریان", "a:cust:0"), btn(T.BTN_CANCEL, "cancel")]])
        await show(update, prompt[:4096], markup)
        return

    if data.startswith("a:cust:"):
        text, markup = admin_customers_view(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data.startswith("a:ccard:"):
        text, markup = admin_customer_card(int(data.split(":")[2]))
        await show(update, text, markup)
        return

    if data == "a:stats":
        text, markup = admin_stats_view()
        await show(update, text, markup)
        return

    if data == "a:settings":
        text, markup = admin_settings_view()
        await show(update, text, markup)
        return

    if data == "a:aitoggle":
        current = store.get_setting("ai_enabled", "1")
        store.set_setting("ai_enabled", "0" if current == "1" else "1")
        text, markup = admin_settings_view()
        await show(update, text, markup)
        return

    if data.startswith("wzcat:"):
        wizard = context.user_data.get("wizard") or {}
        if not wizard.get("name"):
            await show(update, "اطلاعات محصول کامل نیست؛ دوباره از «افزودن محصول» شروع کنید.", admin_markup())
            return
        category_id = int(data.split(":")[1]) or None
        try:
            product_id = store.add_product(
                category_id=category_id,
                name=wizard.get("name", ""),
                price_toman=wizard.get("price", 0),
                description=wizard.get("description", ""),
                photo_file_id=wizard.get("photo", ""),
                options=wizard.get("options", []),
                stock=wizard.get("stock"),
                code=wizard.get("code", ""),
            )
        except ValueError:
            await show(update, T.CODE_EXISTS, admin_markup())
            return
        context.user_data.pop("wizard", None)
        context.user_data.pop("flow", None)
        product = store.get_product(product_id)
        lines = [T.PRODUCT_CREATED, ""]
        if product:
            lines += [
                f"🧣 {product['name']}",
                f"کد کالا: {product.get('code') or product['id']} (این کد را در فاکتور وارد کنید)",
                f"قیمت: {fmt(product['price_toman'])}",
                f"دسته: {product['category_name'] or '—'}",
                f"گزینه‌ها: {'، '.join(product['options']) if product['options'] else '—'}",
                f"عکس: {'دارد' if product['photo_file_id'] else 'ندارد'}",
            ]
        rows = [[btn("✏️ مدیریت این محصول", f"a:pcard:{product_id}")], [btn(T.BTN_ADD_PRODUCT, "flow:addprod"), btn("⬅️ پنل", "admin")]]
        await show(update, "\n".join(lines), kb(rows))
        return

    await show(update, T.UNKNOWN, menu_markup(user.id))


# ------------------------------------------------------------- جریان‌ها
PROMPTS = {
    "addprod": T.ASK_PRODUCT_CODE,
    "addcat": T.ASK_CATEGORY_NAME,
    "code": T.ASK_PRODUCT_CODE_EDIT,
    "price": T.ASK_PRICE,
    "stock": T.ASK_STOCK,
    "name": "نام جدید محصول را وارد کنید:",
    "desc": "توضیحات جدید محصول را وارد کنید (نقطه برای خالی کردن):",
    "opts": T.ASK_PRODUCT_OPTIONS,
    "photo": T.ASK_PRODUCT_PHOTO,
    "phone": T.ASK_PHONE,
    "pay": T.ASK_PAYMENT,
    "inv": T.ASK_INVOICE,
    "msg": T.ASK_MESSAGE,
    "set": T.ASK_SETTING,
    "bcast": T.ASK_BROADCAST,
    "csearch": T.ASK_SEARCH,
    "checkout": T.ASK_ORDER_NOTE,
    "contact": "پیام، سوال یا عکس رسید خود را بفرستید تا برای ادمین ارسال شود:",
}


async def photo_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """ورود به جریان «فاکتور از عکس» از دکمهٔ 📷."""
    query = update.callback_query
    if query is None:
        return ConversationHandler.END
    await ack(query)
    if not is_admin(query.from_user.id):
        await show(update, T.NOT_ADMIN, menu_markup(query.from_user.id))
        return ConversationHandler.END
    context.user_data["flow"] = {"key": "newinv_photo", "items": []}
    markup = _photo_start_markup()
    try:
        if query.message is None:
            raise TelegramError("no message")
        await query.message.reply_text(ASK_INVOICE_PHOTO, reply_markup=markup)
    except TelegramError:
        await context.bot.send_message(query.from_user.id, ASK_INVOICE_PHOTO, reply_markup=markup)
    return INPUT


async def flow_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    if query is None or query.message is None:
        return ConversationHandler.END
    await ack(query)
    _, key, *rest = (query.data or "").split(":")
    arg = rest[0] if rest else ""
    if key in ADMIN_FLOWS and not is_admin(query.from_user.id):
        await show(update, T.NOT_ADMIN, menu_markup(query.from_user.id))
        return ConversationHandler.END

    if key == "newinv":
        text, markup = new_invoice_customers_view(0)
        await query.message.reply_text(text[:4096], reply_markup=markup)
        return ConversationHandler.END

    if key == "nicust":
        customer = store.get_customer(int(arg)) if arg else None
        if not customer:
            await show(update, "مشتری پیدا نشد.", admin_markup())
            return ConversationHandler.END
        name = customer_title(customer)
        context.user_data["flow"] = {
            "key": "newinv",
            "buyer_id": int(arg),
            "buyer_name": name,
            "date": "",
            "items": [],
        }
        prompt = T.ASK_INVOICE_DATE + f"\n\nخریدار: {name}"
        markup = kb(
            [[btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")], [btn(T.BTN_CANCEL, "cancel")]]
        )
        await query.message.reply_text(prompt[:4096], reply_markup=markup)
        return INPUT

    context.user_data["flow"] = {"key": key, "arg": arg}
    if key == "addprod":
        context.user_data["wizard"] = {"step": "code"}
        prompt = T.ASK_PRODUCT_CODE
    elif key == "code":
        product = store.get_product(int(arg))
        prompt = T.ASK_PRODUCT_CODE_EDIT
        if product:
            prompt += f"\n\nکالا: {product['name']}\nکد فعلی: {product.get('code') or product['id']}"
    elif key == "price":
        product = store.get_product(int(arg))
        prompt = T.ASK_PRICE + "\n\n" + (product["name"] if product else "")
    elif key == "stock":
        product = store.get_product(int(arg))
        prompt = T.ASK_STOCK + "\n\n" + (product["name"] if product else "")
    elif key == "opts":
        product = store.get_product(int(arg))
        prompt = T.ASK_PRODUCT_OPTIONS
        if product and product["options"]:
            prompt += "\n\nفعلی: " + "، ".join(product["options"])
    elif key == "photo":
        prompt = T.ASK_PRODUCT_PHOTO
    elif key == "set":
        settings = store.get_settings()
        prompt = T.ASK_SETTING + f"\n\nمقدار فعلی ({arg}):\n{settings.get(arg, '')[:600]}"
    elif key == "pay":
        customer = store.get_customer(int(arg))
        prompt = T.ASK_PAYMENT + f"\n\nمشتری: {customer_title(customer or {})}"
    elif key == "inv":
        customer = store.get_customer(int(arg))
        prompt = T.ASK_INVOICE + f"\n\nمشتری: {customer_title(customer or {})}"
    elif key == "msg":
        customer = store.get_customer(int(arg))
        prompt = T.ASK_MESSAGE + f"\n\nگیرنده: {customer_title(customer or {})}"
    elif key == "checkout":
        prompt = T.ASK_ORDER_NOTE
    else:
        prompt = PROMPTS.get(key, "ورودی را بفرستید:")

    markup = cancel_markup()
    if key == "checkout":
        markup = kb([[btn("✅ ثبت بدون توضیح", "checkout:skip")], [btn(T.BTN_CANCEL, "cancel")]])
    await query.message.reply_text(prompt[:4096], reply_markup=markup)
    return INPUT


def _photo_ref(message) -> str:
    if message.photo:
        return message.photo[-1].file_id
    if message.document and (message.document.mime_type or "").startswith("image/"):
        return message.document.file_id
    text = (message.text or "").strip()
    if text.startswith("http://") or text.startswith("https://"):
        return text[:400]
    return ""


async def flow_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    flow = context.user_data.get("flow")
    message = update.effective_message
    user = update.effective_user
    if not flow or message is None or user is None:
        return ConversationHandler.END

    key = flow["key"]
    arg = flow.get("arg", "")
    raw = (message.text or message.caption or "").strip()

    # اگر کاربر در میانهٔ کار دکمهٔ منوی پایین را زد، کار نیمه‌کاره کنار گذاشته شود
    if not message.photo and not message.document and raw in MENU_SECTIONS:
        context.user_data.pop("flow", None)
        context.user_data.pop("wizard", None)
        await send_menu_section(message, user, MENU_SECTIONS[raw])
        return ConversationHandler.END

    def done(text: str, markup=None) -> int:
        context.user_data.pop("flow", None)
        context.user_data.pop("wizard", None)
        return ConversationHandler.END

    # ---------------------------------------------- فاکتور از عکس
    if key in ("newinv_photo", "newinv_photo_buyer"):
        is_image = bool(message.photo) or bool(
            message.document and (message.document.mime_type or "").startswith("image/")
        )
        photo_markup = kb(
            [[btn("📷 عکس دیگر", "ni:photo"), btn(INVOICE_FORM_BTN, "ni:form")], [btn(T.BTN_CANCEL, "cancel")]]
        )
        if not is_image:
            await message.reply_text(ASK_INVOICE_PHOTO, reply_markup=_photo_start_markup())
            return INPUT
        if message.photo:
            file_id = message.photo[-1].file_id
            mime = "image/jpeg"
        else:
            file_id = message.document.file_id
            mime = message.document.mime_type or "image/jpeg"
        status = await message.reply_text(INVOICE_PHOTO_READING)
        try:
            telegram_file = await context.bot.get_file(file_id)
            image_bytes = bytes(await telegram_file.download_as_bytearray())
            parsed = await asyncio.to_thread(invoice_ocr.extract_invoice, image_bytes, mime)
        except invoice_ocr.InvoiceReadError as exc:
            await status.edit_text(f"{INVOICE_PHOTO_FAILED}\n\n{exc}"[:4096], reply_markup=photo_markup)
            return INPUT
        except Exception as exc:
            LOGGER.exception("خواندن عکس فاکتور ناموفق بود")
            await status.edit_text(
                f"{INVOICE_PHOTO_FAILED}\n\n{type(exc).__name__}: {exc}"[:4096], reply_markup=photo_markup
            )
            return INPUT
        flow["key"] = "newinv_photo_buyer"
        flow["ocr"] = parsed
        flow["items"] = parsed.get("items") or []
        flow["invoice_no"] = parsed.get("invoice_number") or ""
        flow["grand_total"] = int(parsed.get("grand_total") or 0)
        context.user_data["flow"] = flow
        text, markup = _ocr_buyer_view(flow, 0)
        try:
            await status.edit_text(text[:4096], reply_markup=markup)
        except TelegramError:
            await message.reply_text(text[:4096], reply_markup=markup)
        return INPUT

    # ---------------------------------------------- افزودن محصول
    if key == "addprod":
        wizard = context.user_data.setdefault("wizard", {"step": "code"})
        step = wizard.get("step", "code")
        if step == "code":
            if raw in (".", "-", ""):
                wizard["code"] = ""
            else:
                code = store.normalize_product_code(raw)
                if not code:
                    await message.reply_text(T.CODE_INVALID, reply_markup=cancel_markup())
                    return INPUT
                if store.product_code_exists(code):
                    await message.reply_text(T.CODE_EXISTS, reply_markup=cancel_markup())
                    return INPUT
                wizard["code"] = code
            wizard["step"] = "name"
            await message.reply_text(T.ASK_PRODUCT_NAME, reply_markup=cancel_markup())
            return INPUT
        if step == "name":
            if not raw:
                await message.reply_text("نام محصول را وارد کنید:", reply_markup=cancel_markup())
                return INPUT
            wizard["name"] = raw[:100]
            wizard["step"] = "price"
            await message.reply_text(T.ASK_PRODUCT_PRICE, reply_markup=cancel_markup())
            return INPUT
        if step == "price":
            price = store.parse_int_amount(raw)
            if price is None:
                await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
                return INPUT
            wizard["price"] = price
            wizard["step"] = "stock"
            await message.reply_text(T.ASK_PRODUCT_STOCK, reply_markup=cancel_markup())
            return INPUT
        if step == "stock":
            if raw in (".", "-", ""):
                wizard["stock"] = None
            else:
                stock = store.parse_int_amount(raw)
                if stock is None:
                    await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
                    return INPUT
                wizard["stock"] = stock
            wizard["step"] = "options"
            await message.reply_text(T.ASK_PRODUCT_OPTIONS, reply_markup=cancel_markup())
            return INPUT
        if step == "options":
            wizard["options"] = store.parse_options(raw)
            wizard["step"] = "description"
            await message.reply_text(T.ASK_PRODUCT_DESC, reply_markup=cancel_markup())
            return INPUT
        if step == "description":
            wizard["description"] = "" if raw in (".", "-") else raw[:1000]
            wizard["step"] = "photo"
            await message.reply_text(T.ASK_PRODUCT_PHOTO, reply_markup=cancel_markup())
            return INPUT
        if step == "photo":
            if message.photo or message.document or raw.startswith("http"):
                reference = _photo_ref(message)
                if not reference:
                    await message.reply_text(T.ASK_PRODUCT_PHOTO, reply_markup=cancel_markup())
                    return INPUT
                wizard["photo"] = reference
            else:
                wizard["photo"] = ""
            wizard["step"] = "category"
            categories = store.list_categories(active_only=False)
            rows = [[btn(category["name"], f"wzcat:{category['id']}")] for category in categories]
            rows.append([btn("بدون دسته", "wzcat:0")])
            rows.append([btn(T.BTN_CANCEL, "cancel")])
            await message.reply_text(T.ASK_PRODUCT_CATEGORY, reply_markup=kb(rows))
            # اطلاعات ویزارد نگه داشته می‌شود تا با انتخاب دسته، محصول ساخته شود
            context.user_data.pop("flow", None)
            return ConversationHandler.END
    # ------------------------------------------------- سایر جریان‌ها
    if key == "addcat":
        name = raw[:50]
        if not name:
            await message.reply_text(T.ASK_CATEGORY_NAME, reply_markup=cancel_markup())
            return INPUT
        store.add_category(name)
        await message.reply_text(T.SAVED, reply_markup=admin_markup())
        return done("")

    if key in ("price", "stock", "name", "desc", "opts", "photo", "code"):
        product_id = int(arg)
        product = store.get_product(product_id)
        if not product:
            await message.reply_text("محصول پیدا نشد.", reply_markup=admin_markup())
            return done("")
        if key == "code":
            code = store.normalize_product_code(raw)
            if not code:
                await message.reply_text(T.CODE_INVALID, reply_markup=cancel_markup())
                return INPUT
            if store.product_code_exists(code, exclude_id=product_id):
                await message.reply_text(T.CODE_EXISTS, reply_markup=cancel_markup())
                return INPUT
            store.update_product_field(product_id, "code", code)
        elif key == "price":
            value = store.parse_int_amount(raw)
            if value is None:
                await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
                return INPUT
            store.update_product_field(product_id, "price_toman", value)
        elif key == "stock":
            if raw in (".", "-", ""):
                store.update_product_field(product_id, "stock", None)
            else:
                value = store.parse_int_amount(raw)
                if value is None:
                    await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
                    return INPUT
                store.update_product_field(product_id, "stock", value)
        elif key == "name":
            if not raw:
                await message.reply_text("نام نمی‌تواند خالی باشد.", reply_markup=cancel_markup())
                return INPUT
            store.update_product_field(product_id, "name", raw[:100])
        elif key == "desc":
            store.update_product_field(
                product_id, "description", "" if raw in (".", "-") else raw[:1000]
            )
        elif key == "opts":
            store.update_product_field(product_id, "options_json", store.parse_options(raw))
        elif key == "photo":
            reference = _photo_ref(message)
            if not reference:
                await message.reply_text(T.ASK_PRODUCT_PHOTO, reply_markup=cancel_markup())
                return INPUT
            store.update_product_field(product_id, "photo_file_id", reference)
        text, markup = admin_product_card(product_id)
        await message.reply_text(T.SAVED + "\n\n" + text[:3500], reply_markup=markup)
        return done("")

    if key == "phone":
        store.set_customer_phone(int(arg), raw)
        text, markup = admin_customer_card(int(arg))
        await message.reply_text(T.SAVED + "\n\n" + text[:3500], reply_markup=markup)
        return done("")

    if key == "pay":
        amount_part, _, note_part = raw.partition("|")
        amount = store.parse_int_amount(amount_part)
        if not amount:
            await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
            return INPUT
        store.add_payment(int(arg), amount, note_part.strip() or "پرداخت ثبت‌شده توسط مدیر", ADMIN_ID)
        await notify_customer(
            context.application,
            int(arg),
            f"💳 پرداخت {fmt(amount)} در حساب شما ثبت شد.",
        )
        text, markup = admin_customer_card(int(arg))
        await message.reply_text(T.SAVED + "\n\n" + text[:3500], reply_markup=markup)
        return done("")

    if key == "inv":
        amount_part, _, title_part = raw.partition("|")
        amount = store.parse_int_amount(amount_part)
        if not amount:
            await message.reply_text(T.INVALID_NUMBER, reply_markup=cancel_markup())
            return INPUT
        invoice_id = store.create_manual_invoice(
            int(arg), amount, title_part.strip() or "فاکتور دستی", ADMIN_ID
        )
        await notify_customer(
            context.application,
            int(arg),
            f"🧾 فاکتور {1000 + int(invoice_id)} به مبلغ {fmt(amount)} صادر شد.\n"
            "برای دیدن PDF به «حساب من» بروید.",
        )
        text, markup = admin_customer_card(int(arg))
        await message.reply_text(T.SAVED + "\n\n" + text[:3500], reply_markup=markup)
        return done("")

    if key == "msg":
        if not raw:
            await message.reply_text(T.ASK_MESSAGE, reply_markup=cancel_markup())
            return INPUT
        try:
            await context.application.bot.send_message(
                int(arg),
                T.NOTIFY_FROM_ADMIN + raw[:3500],
                reply_markup=menu_markup(int(arg)),
            )
            await message.reply_text("✅ پیام ارسال شد.", reply_markup=admin_markup())
        except TelegramError:
            await message.reply_text(
                "⚠️ ارسال نشد؛ مشتری ربات را بلاک کرده یا آیدی معتبر نیست.",
                reply_markup=admin_markup(),
            )
        return done("")

    if key == "set":
        store.set_setting(arg, raw[:1500])
        text, markup = admin_settings_view()
        await message.reply_text(T.SAVED + "\n\n" + text[:3500], reply_markup=markup)
        return done("")

    if key == "bcast":
        if not raw:
            await message.reply_text(T.ASK_BROADCAST, reply_markup=cancel_markup())
            return INPUT
        recipients = store.all_customer_ids()
        sent = 0
        for recipient in recipients:
            try:
                await context.application.bot.send_message(recipient, raw[:3500])
                sent += 1
            except TelegramError:
                continue
        await message.reply_text(
            f"📢 پیام برای {sent} از {len(recipients)} مشتری ارسال شد.", reply_markup=admin_markup()
        )
        return done("")

    if key == "csearch":
        text, markup = admin_customers_view(0, search=raw)
        await message.reply_text(text[:3500], reply_markup=markup)
        return done("")

    if key == "newinv":
        date = store.parse_shamsi(raw)
        if not date:
            await message.reply_text(T.INVALID_INVOICE_DATE, reply_markup=cancel_markup())
            return INPUT
        flow["date"] = date
        flow["key"] = "newinv_item"
        context.user_data["flow"] = flow
        await message.reply_text(_newinv_item_prompt(flow)[:4096], reply_markup=_newinv_markup())
        return INPUT

    if key == "newinv_invno":
        back_markup = kb([[btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")]])
        text_value = re.sub(r"[^0-9A-Za-z]", "", store.normalize_digits(raw))[:30]
        # فقط پیشوند «00» حذف می‌شود؛ صفرهای بعدی حفظ می‌شوند.
        value = text_value[2:] if text_value.startswith("00") else text_value
        if not value and text_value:
            value = "0"
        if raw in (".", "-", ""):
            value = ""
        elif not value:
            await message.reply_text("شمارهٔ فاکتور را با عدد بفرستید (مثل 7769).", reply_markup=back_markup)
            return INPUT
        flow["invoice_no"] = value
        target = flow.pop("return_key", "") or (
            "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
        )
        flow["key"] = target
        context.user_data["flow"] = flow
        if target == "newinv_photo_buyer":
            text, markup = _ocr_buyer_view(flow, 0)
        elif target == "newinv_editlist":
            text, markup = _items_edit_view(flow)
        else:
            text, markup = _newinv_item_prompt(flow), _newinv_markup()
        await message.reply_text("✅ شماره فاکتور ذخیره شد.\n\n" + text[:3900], reply_markup=markup)
        return INPUT

    if key == "newinv_date":
        back_markup = kb([[btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")]])
        date = store.parse_shamsi(raw)
        if not date:
            await message.reply_text(T.INVALID_INVOICE_DATE, reply_markup=back_markup)
            return INPUT
        flow["date"] = date
        target = flow.pop("return_key", "") or (
            "newinv_photo_buyer" if (flow.get("ocr") and not flow.get("buyer_id")) else "newinv_item"
        )
        flow["key"] = target
        context.user_data["flow"] = flow
        if target == "newinv_photo_buyer":
            text, markup = _ocr_buyer_view(flow, 0)
        elif target == "newinv_editlist":
            text, markup = _items_edit_view(flow)
        else:
            text, markup = _newinv_item_prompt(flow), _newinv_markup()
        await message.reply_text("✅ تاریخ ذخیره شد.\n\n" + text[:3900], reply_markup=markup)
        return INPUT

    if key == "newinv_pay":
        text, markup = _invoice_pay_view(flow)
        await message.reply_text(text[:4096], reply_markup=markup)
        return INPUT

    if key == "newinv_item":
        item = parse_item_line(raw)
        if not item:
            await message.reply_text(T.INVALID_INVOICE_ITEM, reply_markup=_newinv_markup())
            return INPUT
        flow.setdefault("items", []).append(item)
        context.user_data["flow"] = flow
        await message.reply_text(_newinv_item_prompt(flow)[:4096], reply_markup=_newinv_markup())
        return INPUT

    if key == "newinv_add_item":
        item = parse_item_line(raw)
        back_markup = kb([[btn("⬅️ بازگشت به اقلام", "ni:editlist")], [btn(T.BTN_CANCEL, "cancel")]])
        if not item:
            await message.reply_text(T.INVALID_INVOICE_ITEM, reply_markup=back_markup)
            return INPUT
        flow.setdefault("items", []).append(item)
        flow["key"] = "newinv_editlist"
        context.user_data["flow"] = flow
        text, markup = _items_edit_view(flow)
        await message.reply_text("✅ قلم اضافه شد.\n\n" + text[:3900], reply_markup=markup)
        return INPUT

    if key == "newinv_edit_item":
        back_markup = kb([[btn("⬅️ بازگشت به اقلام", "ni:editlist")], [btn(T.BTN_CANCEL, "cancel")]])
        item = parse_item_line(raw)
        if not item:
            await message.reply_text(T.INVALID_INVOICE_ITEM, reply_markup=back_markup)
            return INPUT
        items = flow.setdefault("items", [])
        index = int(flow.get("edit_index", -1))
        if 0 <= index < len(items):
            items[index] = item
        else:
            items.append(item)
        flow["key"] = "newinv_editlist"
        context.user_data["flow"] = flow
        text, markup = _items_edit_view(flow)
        await message.reply_text("✅ قلم اصلاح شد.\n\n" + text[:3900], reply_markup=markup)
        return INPUT

    if key == "newinv_newcust":
        raw_clean = raw.strip()
        back_markup = kb([[btn("⬅️ بازگشت", "ni:back"), btn(T.BTN_CANCEL, "cancel")]])
        tg_id = None
        name = raw_clean
        if "|" in raw_clean or "،" in raw_clean:
            parts = [part.strip() for part in raw_clean.replace("،", "|").split("|")]
            if len(parts) >= 2:
                digits = store.normalize_digits(parts[0]).strip()
                if digits.isdigit() and len(digits) >= 5:
                    tg_id = int(digits)
                    name = parts[1]
        if not name:
            await message.reply_text("نام مشتری را وارد کنید.", reply_markup=back_markup)
            return INPUT
        customer_id = store.create_manual_customer(name, telegram_id=tg_id)
        customer = store.get_customer(customer_id)
        flow["buyer_id"] = int(customer_id)
        flow["buyer_name"] = customer_title(customer or {"first_name": name})
        context.user_data["flow"] = flow
        if flow.get("date"):
            flow["key"] = "newinv_item"
            context.user_data["flow"] = flow
            await message.reply_text(
                f"✅ مشتری «{flow['buyer_name']}» ساخته شد.\n\n" + _newinv_item_prompt(flow)[:3900],
                reply_markup=_newinv_markup(),
            )
        else:
            flow["key"] = "newinv"
            context.user_data["flow"] = flow
            prompt = T.ASK_INVOICE_DATE + f"\n\nخریدار: {flow['buyer_name']}"
            markup = kb(
                [
                    [btn(f"📅 امروز: {store.today_shamsi()}", "ni:today")],
                    [btn("✏️ اصلاح اقلام", "ni:editlist"), btn(T.BTN_CANCEL, "cancel")],
                ]
            )
            await message.reply_text(prompt[:4096], reply_markup=markup)
        return INPUT

    if key == "checkout":
        note = "" if raw in (".", "-") else raw[:500]
        order_id = store.create_order_from_cart(user.id, note)
        if not order_id:
            await message.reply_text(T.CART_EMPTY, reply_markup=menu_markup(user.id))
            return done("")
        await message.reply_text(
            T.ORDER_SUBMITTED + f"\nشماره سفارش: #{order_id}", reply_markup=menu_markup(user.id)
        )
        await notify_admin_new_order(context.application, order_id)
        return done("")

    if key == "contact":
        header = (
            f"{T.ADMIN_NEW_MESSAGE}\n"
            f"از: {customer_title({'first_name': user.first_name, 'last_name': user.last_name, 'username': user.username})}\n"
            f"آیدی: {user.id}"
        )
        try:
            await context.application.bot.send_message(ADMIN_ID, header[:3500])
            await message.forward(ADMIN_ID)
            await message.reply_text("✅ پیام شما برای ادمین ارسال شد.", reply_markup=menu_markup(user.id))
        except TelegramError:
            await message.reply_text("⚠️ ارسال نشد؛ بعداً تلاش کنید.", reply_markup=menu_markup(user.id))
        return done("")

    if key == "addcust":
        raw_clean = raw.strip()
        back_markup = kb([[btn("⬅️ مشتریان", "a:cust:0"), btn(T.BTN_CANCEL, "cancel")]])
        tg_id = None
        name = raw_clean
        if "|" in raw_clean or "،" in raw_clean:
            parts = [part.strip() for part in raw_clean.replace("،", "|").split("|")]
            if len(parts) >= 2:
                digits = store.normalize_digits(parts[0]).strip()
                if digits.isdigit() and len(digits) >= 5:
                    tg_id = int(digits)
                    name = parts[1]
        if not name:
            await message.reply_text("نام مشتری را وارد کنید.", reply_markup=back_markup)
            return INPUT
        customer_id = store.create_manual_customer(name, telegram_id=tg_id)
        customer = store.get_customer(customer_id)
        context.user_data.pop("flow", None)
        await message.reply_text(
            f"✅ مشتری «{customer_title(customer or {'first_name': name})}» ساخته شد.",
            reply_markup=kb([[btn("⬅️ مشتریان", "a:cust:0"), btn("⬅️ پنل", "admin")]]),
        )
        return done("")

    await message.reply_text(T.UNKNOWN, reply_markup=menu_markup(user.id))
    return done("")


# -------------------------------------------------------- پیام آزاد
async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    if is_admin(user.id) and (message.text or "").strip() == "فاکتور از عکس":
        context.user_data["flow"] = {"key": "newinv_photo", "items": []}
        await message.reply_text(ASK_INVOICE_PHOTO, reply_markup=_photo_start_markup())
        return
    if context.user_data.get("flow"):
        flow = context.user_data.get("flow") or {}
        # اگر جریان از بیرون ConversationHandler شروع شده باشد، ورودی را به همان جریان بده
        if is_admin(user.id) and str(flow.get("key", "")).startswith("newinv"):
            await flow_input(update, context)
        return
    store.upsert_customer(user.id, user.username or "", user.first_name or "", user.last_name or "")
    text = (message.text or "").strip()
    section = MENU_SECTIONS.get(text)
    if section:
        context.user_data.pop("flow", None)
        context.user_data.pop("wizard", None)
        await send_menu_section(message, user, section)
        return
    await message.chat.send_action("typing")
    reply = await ai_helper.answer(user.id, message.text or "")
    await message.reply_text(reply[:4096], reply_markup=menu_markup(user.id))


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    if context.user_data.get("flow"):
        flow = context.user_data.get("flow") or {}
        # اگر جریان از بیرون ConversationHandler شروع شده باشد، عکس را به همان جریان بده
        if is_admin(user.id) and str(flow.get("key", "")).startswith("newinv"):
            await flow_input(update, context)
        return
    store.upsert_customer(user.id, user.username or "", user.first_name or "", user.last_name or "")
    try:
        await context.application.bot.send_message(
            ADMIN_ID,
            f"🖼 عکس/رسید از {customer_title({'first_name': user.first_name, 'last_name': user.last_name, 'username': user.username})} ({user.id})",
        )
        await message.forward(ADMIN_ID)
        await message.reply_text(
            "✅ عکس شما برای ادمین ارسال شد.", reply_markup=menu_markup(user.id)
        )
    except TelegramError:
        await message.reply_text("⚠️ ارسال نشد.", reply_markup=menu_markup(user.id))


async def _invoice_cleanup_loop() -> None:
    """هر ۶ ساعت فاکتورهای قدیمی‌تر از ۱۸ ماه را خودکار پاک می‌کند."""
    while True:
        await asyncio.sleep(6 * 60 * 60)
        try:
            removed = await asyncio.to_thread(store.purge_old_invoices)
            if removed:
                print(f"{removed} فاکتور قدیمی‌تر از ۱۸ ماه حذف شد.")
        except Exception:
            LOGGER.exception("پاک‌سازی خودکار فاکتورهای قدیمی ناموفق بود")


async def _post_init(application: Application) -> None:
    application.create_task(_invoice_cleanup_loop())


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOGGER.error("خطا: %s", context.error)
    # خطا را به مدیر نشان بده تا خطای بی‌صدا نماند
    try:
        err = context.error
        detail = f"{type(err).__name__}: {err}" if err is not None else "نامشخص"
        await context.bot.send_message(ADMIN_ID, f"⚠️ خطای ربات:\n{detail}"[:1000])
    except Exception:
        pass


# ------------------------------------------------------------- اجرا
def build_application() -> Application:
    config.check_config()
    store.ensure_schema()
    seeded = store.seed_products(products_seed.PRODUCTS, products_seed.SEED_KEY)
    if seeded:
        print(f"{seeded} محصول اولیه به کاتالوگ اضافه شد.")
    removed = store.purge_old_invoices()
    if removed:
        print(f"{removed} فاکتور قدیمی‌تر از ۱۸ ماه حذف شد.")
    application = Application.builder().token(TOKEN).post_init(_post_init).build()

    conversation = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(flow_entry, pattern=r"^flow:"),
            CallbackQueryHandler(photo_entry, pattern=r"^ni:photo$"),
        ],
        states={INPUT: [MessageHandler(filters.ALL & ~filters.COMMAND, flow_input)]},
        fallbacks=[CommandHandler("cancel", cmd_cancel), CommandHandler("start", cmd_start)],
        allow_reentry=True,
    )

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("admin", cmd_admin))
    application.add_handler(CommandHandler("status", cmd_status))
    application.add_handler(CommandHandler("photo", cmd_photo))
    application.add_handler(CommandHandler("adminid", cmd_adminid))
    application.add_handler(CommandHandler("id", cmd_adminid))
    application.add_handler(CommandHandler("cancel", cmd_cancel))
    application.add_handler(conversation)
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    application.add_error_handler(on_error)
    return application


def main() -> None:
    application = build_application()
    print("ربات اجرا شد. دیتابیس:", DB_PATH)
    print("آیدی مدیر:", ADMIN_ID)
    if SERVER_PORT:
        print("پورت میزبانی:", SERVER_PORT)

    # حالت وبهوک (اختیاری): اگر پنل PUBLIC_URL و WEBHOOK_SECRET داده باشد
    if PUBLIC_URL and SERVER_PORT:
        try:
            print("حالت وبهوک:", f"{PUBLIC_URL}/{config.WEBHOOK_PATH}")
            application.run_webhook(
                listen="0.0.0.0",
                port=SERVER_PORT,
                url_path=config.WEBHOOK_PATH,
                webhook_url=f"{PUBLIC_URL}/{config.WEBHOOK_PATH}",
                secret_token=WEBHOOK_SECRET or None,
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False,
            )
            return
        except ImportError:
            print("هشدار: برای حالت وبهوک، پکیج tornado لازم است.")
            print("راه‌حل: pip install 'python-telegram-bot[webhooks]==22.8'")
            print("فعلاً با polling ادامه می‌دهیم.")

    # حالت polling + سرور سلامت روی SERVER_PORT تا پنل، ربات را سالم ببیند
    if SERVER_PORT:
        try:
            from healthserver import start_health_server

            def status() -> dict:
                stats = store.get_stats()
                return {
                    "ok": True,
                    "service": "ziaei-scarf-telegram-bot",
                    "mode": "polling",
                    "uptime_seconds": int(time.time() - START_TIME),
                    "customers": stats["customers"],
                    "active_products": stats["active_products"],
                    "pending_orders": stats["pending_orders"],
                }

            start_health_server(SERVER_PORT, status)
            print(f"سرور سلامت روی 0.0.0.0:{SERVER_PORT} فعال شد (/health و /status).")
        except OSError as error:
            print("سرور سلامت بالا نیامد (پورت اشغال است؟):", error)

    print("برای توقف Ctrl+C را بزنید.")
    application.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
