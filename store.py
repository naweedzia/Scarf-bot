"""لایه دیتابیس (SQLite) — همان ساختار نسخه قبلی با اصلاحات و تکمیل.

قواعد مهم:
- همه مبالغ «تومان» و بصورت عدد صحیح ذخیره می‌شوند.
- عکس محصول، file_id تلگرام است؛ فایلی روی سرور نگه‌داری نمی‌شود.
- delete محصول، ردیف سفارش‌های قدیمی را حذف نمی‌کند (تاریخچه حفظ می‌شود).
- کد فاکتور خودکار است و از ۱۰۰۱ شروع می‌شود (کد = ۱۰۰۰ + شناسه فاکتور).
- تاریخ فاکتور شمسی است، مثل 1405/09/25.
"""

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import DB_PATH
import texts as T

PERSIAN_DIGITS = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    phone TEXT,
    ai_mode INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    code TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    price_toman INTEGER NOT NULL DEFAULT 0,
    photo_file_id TEXT NOT NULL DEFAULT '',
    options_json TEXT NOT NULL DEFAULT '[]',
    stock INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS cart_items (
    customer_id INTEGER NOT NULL REFERENCES customers(telegram_id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    option_text TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (customer_id, product_id, option_text)
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(telegram_id) ON DELETE RESTRICT,
    status TEXT NOT NULL DEFAULT 'pending',
    total_toman INTEGER NOT NULL DEFAULT 0,
    customer_note TEXT NOT NULL DEFAULT '',
    admin_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    reviewed_at TEXT,
    reviewed_by INTEGER
);
CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_name TEXT NOT NULL,
    item_code TEXT NOT NULL DEFAULT '',
    option_text TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL,
    unit_price_toman INTEGER NOT NULL,
    line_total_toman INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id) ON DELETE RESTRICT,
    customer_id INTEGER NOT NULL REFERENCES customers(telegram_id) ON DELETE RESTRICT,
    total_toman INTEGER NOT NULL,
    code INTEGER,
    shamsi_date TEXT NOT NULL DEFAULT '',
    buyer_name TEXT NOT NULL DEFAULT '',
    invoice_no TEXT NOT NULL DEFAULT '',
    payment_method TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(telegram_id) ON DELETE RESTRICT,
    invoice_id INTEGER REFERENCES invoices(id) ON DELETE SET NULL,
    amount_toman INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    recorded_by INTEGER,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ai_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(telegram_id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category_id, is_active);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id, created_at);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_invoices_customer ON invoices(customer_id);
CREATE INDEX IF NOT EXISTS idx_payments_customer ON payments(customer_id);
CREATE INDEX IF NOT EXISTS idx_ai_messages_customer ON ai_messages(customer_id);
"""

INVOICE_RETENTION_MONTHS = 18

DEFAULT_SETTINGS = {
    "shop_name": T.SHOP_TITLE,
    "welcome_text": T.DEFAULT_WELCOME,
    "contact_info": T.DEFAULT_CONTACT,
    "ai_model": "gemini-3.5-flash-lite",
    "ai_enabled": "1",
}


# ---------------------------------------------------------------- اتصال
def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value)
            )
        for name in ("روسری", "شال"):
            conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", (name,))
        conn.commit()
    finally:
        conn.close()


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    except sqlite3.Error:
        return False
    return any(row["name"] == column for row in rows)


def ensure_schema() -> None:
    """ساخت/ارتقای دیتابیس؛ روی فایل shop.db قدیمی هم بی‌خطر است."""
    init_db()
    conn = connect()
    try:
        upgrades = [
            ("customers", "ai_mode", "INTEGER NOT NULL DEFAULT 0"),
            ("customers", "phone", "TEXT"),
            ("orders", "customer_note", "TEXT NOT NULL DEFAULT ''"),
            ("orders", "admin_note", "TEXT NOT NULL DEFAULT ''"),
            ("products", "stock", "INTEGER"),
            ("products", "photo_file_id", "TEXT NOT NULL DEFAULT ''"),
            ("products", "code", "TEXT NOT NULL DEFAULT ''"),
            ("order_items", "item_code", "TEXT NOT NULL DEFAULT ''"),
            ("invoices", "code", "INTEGER"),
            ("invoices", "shamsi_date", "TEXT NOT NULL DEFAULT ''"),
            ("invoices", "buyer_name", "TEXT NOT NULL DEFAULT ''"),
            ("invoices", "invoice_no", "TEXT NOT NULL DEFAULT ''"),
            ("invoices", "payment_method", "TEXT NOT NULL DEFAULT ''"),
        ]
        for table, column, ddl in upgrades:
            if not _has_column(conn, table, column):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        # تکمیل فاکتورهای قدیمی: کد از ۱۰۰۱، تاریخ شمسی و نام خریدار
        rows = conn.execute(
            """
            SELECT i.id, i.customer_id, i.code, i.shamsi_date, i.buyer_name, i.created_at,
                   c.first_name, c.last_name, c.username
            FROM invoices i LEFT JOIN customers c ON c.telegram_id = i.customer_id
            WHERE i.code IS NULL OR i.shamsi_date = '' OR i.buyer_name = ''
            """
        ).fetchall()
        for row in rows:
            code = row["code"] if row["code"] else 1000 + int(row["id"])
            shamsi = row["shamsi_date"] or _shamsi_from_timestamp(row["created_at"])
            buyer = row["buyer_name"] or customer_display(dict(row))
            conn.execute(
                "UPDATE invoices SET code = ?, shamsi_date = ?, buyer_name = ? WHERE id = ?",
                (code, shamsi, buyer, row["id"]),
            )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_invoices_code ON invoices(code)")
        # کد کالا: محصولات قدیمی کد ندارند؛ کد = شناسه فعلی تا فاکتورهای قبلی هم بخوانند
        # مدل قدیمی جمنای بازنشسته شده؛ به مدل رایگان جدید منتقل کن
        conn.execute(
            "UPDATE settings SET value = 'gemini-3.5-flash-lite' WHERE key = 'ai_model' "
            "AND value IN ('gemini-2.0-flash', 'gemini-2.0-flash-lite', 'gemini-2.5-flash', "
            "'gemini-2.5-flash-lite', 'gemini-1.5-flash')"
        )
        conn.execute("UPDATE products SET code = CAST(id AS TEXT) WHERE code = ''")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_products_code ON products(code) "
            "WHERE code != ''"
        )
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------- تاریخ شمسی
def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    if gy > 1600:
        jy = 979
        gy -= 1600
    else:
        jy = 0
        gy -= 621
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        365 * gy
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        - 80
        + gd
        + g_d_m[gm - 1]
    )
    jy += 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def format_shamsi(gy: int, gm: int, gd: int) -> str:
    jy, jm, jd = gregorian_to_jalali(gy, gm, gd)
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def today_shamsi() -> str:
    now = datetime.now(TEHRAN_TZ)
    return format_shamsi(now.year, now.month, now.day)


def _shamsi_from_timestamp(timestamp) -> str:
    raw = str(timestamp or "").strip()
    match = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", raw)
    if match:
        try:
            return format_shamsi(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass
    return today_shamsi()


def parse_shamsi(text: str):
    """تاریخ شمسی را می‌خواند و بصورت 1405/09/25 برمی‌گرداند؛ نامعتبر: None."""
    cleaned = normalize_digits(text or "")
    for token in ("-", ".", " "):
        cleaned = cleaned.replace(token, "/")
    cleaned = cleaned.strip("/")
    match = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", cleaned)
    if not match:
        return None
    jy, jm, jd = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not (1300 <= jy <= 1500) or not (1 <= jm <= 12) or not (1 <= jd <= 31):
        return None
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


# ------------------------------------------------------------ قالب‌بندی
def normalize_digits(text: str) -> str:
    return (text or "").translate(PERSIAN_DIGITS)


def parse_int_amount(text: str):
    cleaned = normalize_digits(text)
    for token in (",", "،", "٬", "_", " ", "\u200c", "تومان", "تومن", "ریال"):
        cleaned = cleaned.replace(token, "")
    cleaned = cleaned.strip()
    if not cleaned.isdigit():
        return None
    return int(cleaned)


def parse_options(text: str) -> list[str]:
    raw = (text or "").strip()
    if not raw or raw == ".":
        return []
    for sep in ("،", "|", "\n"):
        raw = raw.replace(sep, ",")
    result: list[str] = []
    for part in raw.split(","):
        item = part.strip()[:40]
        if item and item not in result:
            result.append(item)
        if len(result) >= 12:
            break
    return result


def fmt_toman(amount) -> str:
    try:
        value = int(amount or 0)
    except (TypeError, ValueError):
        value = 0
    sign = "-" if value < 0 else ""
    return f"{sign}{abs(value):,} تومان"


def balance_label(balance: int) -> str:
    if balance > 0:
        return f"بدهکار {fmt_toman(balance)}"
    if balance < 0:
        return f"بستانکار {fmt_toman(abs(balance))}"
    return T.BALANCE_SETTLED


def customer_display(row) -> str:
    if not row:
        return "مشتری بدون نام"
    name = " ".join(
        part for part in (row.get("first_name"), row.get("last_name")) if part
    ).strip()
    if name:
        return name
    if row.get("username"):
        return "@" + str(row["username"])
    return "مشتری بدون نام"


# ------------------------------------------------------------- تنظیمات
def get_setting(key: str, default: str = "") -> str:
    conn = connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()
    finally:
        conn.close()


def get_settings() -> dict:
    conn = connect()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    finally:
        conn.close()
    data = dict(DEFAULT_SETTINGS)
    for row in rows:
        data[row["key"]] = row["value"]
    return data


# ------------------------------------------------------------- مشتریان
def upsert_customer(telegram_id: int, username: str = "", first_name: str = "", last_name: str = "") -> None:
    conn = connect()
    try:
        conn.execute(
            """
            INSERT INTO customers(telegram_id, username, first_name, last_name)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_name = excluded.last_name
            """,
            (telegram_id, username or "", first_name or "", last_name or ""),
        )
        conn.commit()
    finally:
        conn.close()


def get_customer(telegram_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM customers WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def create_manual_customer(name: str, phone: str = "", telegram_id=None) -> int:
    """مشتری جدید از طرف مدیر؛ بدون آیدی تلگرام یک آیدی منفی ساخته می‌شود."""
    name = (name or "").strip()[:100]
    phone = normalize_digits(phone or "").strip()[:30]
    parts = name.split(" ", 1)
    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else ""
    conn = connect()
    try:
        if telegram_id is None:
            row = conn.execute(
                "SELECT COALESCE(MIN(telegram_id), 0) AS m FROM customers WHERE telegram_id < 0"
            ).fetchone()
            telegram_id = min(int(row["m"]), 0) - 1
        else:
            telegram_id = int(telegram_id)
            existing = conn.execute(
                "SELECT 1 FROM customers WHERE telegram_id = ?", (telegram_id,)
            ).fetchone()
            if existing:
                if name:
                    conn.execute(
                        "UPDATE customers SET first_name = ?, last_name = ? WHERE telegram_id = ?",
                        (first_name, last_name, telegram_id),
                    )
                if phone:
                    conn.execute(
                        "UPDATE customers SET phone = ? WHERE telegram_id = ?", (phone, telegram_id)
                    )
                conn.commit()
                return telegram_id
        conn.execute(
            "INSERT INTO customers(telegram_id, username, first_name, last_name, phone) "
            "VALUES (?, '', ?, ?, ?)",
            (telegram_id, first_name, last_name, phone),
        )
        conn.commit()
        return telegram_id
    finally:
        conn.close()


def set_customer_phone(telegram_id: int, phone: str) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE customers SET phone = ? WHERE telegram_id = ?",
            (normalize_digits(phone).strip()[:30], telegram_id),
        )
        conn.commit()
    finally:
        conn.close()


def set_ai_mode(telegram_id: int, enabled: bool) -> None:
    conn = connect()
    try:
        conn.execute(
            "UPDATE customers SET ai_mode = ? WHERE telegram_id = ?",
            (1 if enabled else 0, telegram_id),
        )
        conn.commit()
    finally:
        conn.close()


def all_customer_ids() -> list[int]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT telegram_id FROM customers ORDER BY created_at ASC"
        ).fetchall()
        return [int(row["telegram_id"]) for row in rows]
    finally:
        conn.close()


def count_customers(search: str = "") -> int:
    conn = connect()
    try:
        term = normalize_digits(search).strip()
        if term:
            like = f"%{term}%"
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM customers WHERE CAST(telegram_id AS TEXT) LIKE ? "
                "OR username LIKE ? OR first_name LIKE ? OR last_name LIKE ?",
                (like, like, like, like),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()
        return int(row["c"])
    finally:
        conn.close()


def list_customers(search: str = "", limit: int = 10, offset: int = 0) -> list[dict]:
    conn = connect()
    try:
        term = normalize_digits(search).strip()
        params: list = []
        where = ""
        if term:
            like = f"%{term}%"
            where = (
                "WHERE CAST(c.telegram_id AS TEXT) LIKE ? OR c.username LIKE ? "
                "OR c.first_name LIKE ? OR c.last_name LIKE ?"
            )
            params.extend([like, like, like, like])
        rows = conn.execute(
            f"""
            SELECT c.*,
                COALESCE((SELECT SUM(i.total_toman) FROM invoices i
                          WHERE i.customer_id = c.telegram_id), 0) AS total_invoiced,
                COALESCE((SELECT SUM(p.amount_toman) FROM payments p
                          WHERE p.customer_id = c.telegram_id), 0) AS total_paid,
                (SELECT COUNT(*) FROM orders o
                          WHERE o.customer_id = c.telegram_id AND o.status = 'pending') AS pending_count
            FROM customers c
            {where}
            ORDER BY (total_invoiced - total_paid) DESC, c.created_at DESC
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
    finally:
        conn.close()
    items = []
    for row in rows:
        data = dict(row)
        data["balance"] = int(data.get("total_invoiced", 0)) - int(data.get("total_paid", 0))
        items.append(data)
    return items


def get_customer_summary(telegram_id: int) -> dict:
    conn = connect()
    try:
        inv = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(total_toman), 0) AS total "
            "FROM invoices WHERE customer_id = ?",
            (telegram_id,),
        ).fetchone()
        pay = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_toman), 0) AS total "
            "FROM payments WHERE customer_id = ?",
            (telegram_id,),
        ).fetchone()
        pend = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE customer_id = ? AND status = 'pending'",
            (telegram_id,),
        ).fetchone()
    finally:
        conn.close()
    total_invoiced = int(inv["total"])
    total_paid = int(pay["total"])
    return {
        "invoice_count": int(inv["cnt"]),
        "payment_count": int(pay["cnt"]),
        "pending_count": int(pend["c"]),
        "total_invoiced": total_invoiced,
        "total_paid": total_paid,
        "balance": total_invoiced - total_paid,
    }


# ---------------------------------------------------------- دسته‌بندی‌ها
def list_categories(active_only: bool = True) -> list[dict]:
    conn = connect()
    try:
        where = "WHERE c.is_active = 1" if active_only else ""
        rows = conn.execute(
            f"""
            SELECT c.*,
                (SELECT COUNT(*) FROM products p
                 WHERE p.category_id = c.id AND p.is_active = 1) AS product_count
            FROM categories c {where}
            ORDER BY c.id ASC
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def get_category(category_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT * FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def add_category(name: str) -> int:
    clean = (name or "").strip()[:50]
    if not clean:
        raise ValueError("empty category")
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO categories(name, is_active) VALUES (?, 1) "
            "ON CONFLICT(name) DO UPDATE SET is_active = 1",
            (clean,),
        )
        conn.commit()
        row = conn.execute("SELECT id FROM categories WHERE name = ?", (clean,)).fetchone()
        return int(row["id"])
    finally:
        conn.close()


def toggle_category(category_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT is_active FROM categories WHERE id = ?", (category_id,)
        ).fetchone()
        if not row:
            return None
        value = 0 if row["is_active"] else 1
        conn.execute(
            "UPDATE categories SET is_active = ? WHERE id = ?", (value, category_id)
        )
        conn.commit()
        return bool(value)
    finally:
        conn.close()


def delete_category(category_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------------- محصولات
def normalize_product_code(text: str) -> str:
    cleaned = normalize_digits(str(text or "")).strip()
    cleaned = cleaned.replace(" ", "").replace("_", "-")
    cleaned = re.sub(r"[^0-9A-Za-z\-]", "", cleaned).lower()
    return cleaned[:30]


def _next_product_code(conn: sqlite3.Connection) -> str:
    rows = conn.execute("SELECT code FROM products WHERE code != ''").fetchall()
    numbers = [int(row["code"]) for row in rows if str(row["code"]).isdigit()]
    return str(max(1000, max(numbers) if numbers else 1000) + 1)


def product_code_exists(code: str, exclude_id=None) -> bool:
    clean = normalize_product_code(code)
    if not clean:
        return False
    conn = connect()
    try:
        if exclude_id is None:
            row = conn.execute(
                "SELECT id FROM products WHERE code = ?", (clean,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT id FROM products WHERE code = ? AND id != ?",
                (clean, int(exclude_id)),
            ).fetchone()
        return row is not None
    finally:
        conn.close()


def _hydrate_product(row) -> dict:
    data = dict(row)
    try:
        options = json.loads(data.get("options_json") or "[]")
        data["options"] = options if isinstance(options, list) else []
    except (ValueError, TypeError):
        data["options"] = []
    return data


def add_product(
    category_id,
    name: str,
    price_toman: int,
    description: str = "",
    photo_file_id: str = "",
    options=None,
    stock=None,
    code: str = "",
) -> int:
    clean_code = normalize_product_code(code)
    conn = connect()
    try:
        if clean_code:
            duplicate = conn.execute(
                "SELECT id FROM products WHERE code = ?", (clean_code,)
            ).fetchone()
            if duplicate:
                raise ValueError("product code exists")
        else:
            clean_code = _next_product_code(conn)
        cursor = conn.execute(
            """
            INSERT INTO products(category_id, code, name, description, price_toman,
                photo_file_id, options_json, stock, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                category_id,
                clean_code,
                (name or "").strip()[:100],
                (description or "").strip()[:1000],
                max(0, int(price_toman or 0)),
                (photo_file_id or "").strip(),
                json.dumps(options or [], ensure_ascii=False),
                stock if stock is None else max(0, int(stock)),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def get_product(product_id: int, active_only: bool = False):
    conn = connect()
    try:
        extra = "AND p.is_active = 1" if active_only else ""
        row = conn.execute(
            f"""
            SELECT p.*, COALESCE(c.name, '') AS category_name
            FROM products p LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.id = ? {extra}
            """,
            (product_id,),
        ).fetchone()
        return _hydrate_product(row) if row else None
    finally:
        conn.close()


def list_products(
    category_id=None, active_only: bool = True, limit: int = 10, offset: int = 0
) -> list[dict]:
    conn = connect()
    try:
        clauses: list[str] = []
        params: list = []
        if active_only:
            clauses.append("p.is_active = 1")
        if category_id is not None:
            clauses.append("p.category_id = ?")
            params.append(category_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"""
            SELECT p.*, COALESCE(c.name, '') AS category_name
            FROM products p LEFT JOIN categories c ON c.id = p.category_id
            {where}
            ORDER BY p.id DESC LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
        return [_hydrate_product(row) for row in rows]
    finally:
        conn.close()


def count_products(category_id=None, active_only: bool = True) -> int:
    conn = connect()
    try:
        clauses: list[str] = []
        params: list = []
        if active_only:
            clauses.append("is_active = 1")
        if category_id is not None:
            clauses.append("category_id = ?")
            params.append(category_id)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        row = conn.execute(
            f"SELECT COUNT(*) AS c FROM products {where}", params
        ).fetchone()
        return int(row["c"])
    finally:
        conn.close()


ALLOWED_PRODUCT_FIELDS = {
    "code",
    "name",
    "description",
    "price_toman",
    "photo_file_id",
    "options_json",
    "stock",
    "is_active",
    "category_id",
}


def update_product_field(product_id: int, field: str, value) -> None:
    if field not in ALLOWED_PRODUCT_FIELDS:
        raise ValueError("field not allowed")
    if field == "options_json" and isinstance(value, list):
        value = json.dumps(value, ensure_ascii=False)
    conn = connect()
    try:
        if field == "code":
            value = normalize_product_code(value)
            if not value:
                raise ValueError("empty code")
            duplicate = conn.execute(
                "SELECT id FROM products WHERE code = ? AND id != ?",
                (value, product_id),
            ).fetchone()
            if duplicate:
                raise ValueError("product code exists")
        conn.execute(
            f"UPDATE products SET {field} = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (value, product_id),
        )
        conn.commit()
    finally:
        conn.close()


def toggle_product(product_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT is_active FROM products WHERE id = ?", (product_id,)
        ).fetchone()
        if not row:
            return None
        value = 0 if row["is_active"] else 1
        conn.execute("UPDATE products SET is_active = ? WHERE id = ?", (value, product_id))
        conn.commit()
        return bool(value)
    finally:
        conn.close()


def delete_product(product_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        conn.commit()
    finally:
        conn.close()


def category_id_by_name(name: str):
    """شناسهٔ دسته را از روی نام برمی‌گرداند (یا None)."""
    conn = connect()
    try:
        row = conn.execute("SELECT id FROM categories WHERE name = ?", (name or "",)).fetchone()
        return int(row["id"]) if row else None
    finally:
        conn.close()


def guess_category_id(name: str):
    """بر اساس نام کالا دستهٔ روسری یا شال را حدس می‌زند."""
    text = (name or "")
    if "شال" in text:
        return category_id_by_name("شال")
    return category_id_by_name("روسری")


def add_products_from_items(items) -> int:
    """اقلام فاکتور را به عنوان محصول جدید در کاتالوگ ذخیره می‌کند.

    کد کالا اگر داده شده باشد استفاده می‌شود؛ در غیر این صورت خودکار ساخته می‌شود.
    اقلامی که کدشان قبلاً در کاتالوگ هستند رد می‌شوند.
    """
    created = 0
    for item in items or []:
        name = (str(item.get("name") or "")).strip()[:100]
        if not name:
            continue
        try:
            unit = max(0, int(item.get("unit_price") or 0))
        except (TypeError, ValueError):
            unit = 0
        code = (str(item.get("code") or "")).strip()
        if code and product_code_exists(code):
            continue
        try:
            add_product(
                guess_category_id(name),
                name,
                unit,
                code=code,
            )
            created += 1
        except Exception:
            # اگر کد تکراری بود، بدون کد (خودکار) دوباره تلاش کن
            try:
                add_product(guess_category_id(name), name, unit)
                created += 1
            except Exception:
                pass
    return created


def seed_products(items, seed_key: str = "products_seed_v1") -> int:
    """فهرست محصولات اولیه را یک بار (بر اساس seed_key) به کاتالوگ اضافه می‌کند.

    کد خودکار ساخته می‌شود؛ نامی که قبلاً در کاتالوگ است رد می‌شود.
    """
    if str(get_setting(seed_key, "")).strip() == "1":
        return 0
    created = 0
    conn = connect()
    try:
        for item in items or []:
            try:
                name, price = item[0], item[1]
            except (TypeError, IndexError, KeyError):
                continue
            name = str(name or "").strip()[:100]
            if not name:
                continue
            duplicate = conn.execute(
                "SELECT id FROM products WHERE name = ?", (name,)
            ).fetchone()
            if duplicate:
                continue
            try:
                add_product(guess_category_id(name), name, int(price or 0))
                created += 1
            except Exception:
                pass
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, '1') "
            "ON CONFLICT(key) DO UPDATE SET value = '1'",
            (seed_key,),
        )
        conn.commit()
    finally:
        conn.close()
    return created


# ----------------------------------------------------------- سبد خرید
def add_to_cart(customer_id: int, product_id: int, option_text: str = "", qty: int = 1) -> dict:
    conn = connect()
    try:
        product = conn.execute(
            "SELECT id, name, stock, options_json FROM products "
            "WHERE id = ? AND is_active = 1",
            (product_id,),
        ).fetchone()
        if not product:
            return {"ok": False, "reason": "unavailable", "quantity": 0}
        current = conn.execute(
            "SELECT COALESCE(SUM(quantity), 0) AS q FROM cart_items WHERE customer_id = ?",
            (customer_id,),
        ).fetchone()
        option = (option_text or "").strip()[:40]
        existing = conn.execute(
            "SELECT quantity FROM cart_items WHERE customer_id = ? AND product_id = ? "
            "AND option_text = ?",
            (customer_id, product_id, option),
        ).fetchone()
        already = int(existing["quantity"]) if existing else 0
        stock = product["stock"]
        if stock is not None and int(current["q"]) + qty > int(stock):
            return {"ok": False, "reason": "stock", "quantity": already}
        conn.execute(
            """
            INSERT INTO cart_items(customer_id, product_id, option_text, quantity)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(customer_id, product_id, option_text)
            DO UPDATE SET quantity = cart_items.quantity + excluded.quantity,
                          updated_at = CURRENT_TIMESTAMP
            """,
            (customer_id, product_id, option, max(1, int(qty))),
        )
        conn.commit()
        return {"ok": True, "reason": "ok", "quantity": already + max(1, int(qty))}
    finally:
        conn.close()


def get_cart(customer_id: int) -> dict:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT ci.rowid AS item_id, ci.product_id, ci.option_text, ci.quantity,
                   p.name AS product_name, p.price_toman, p.photo_file_id
            FROM cart_items ci JOIN products p ON p.id = ci.product_id
            WHERE ci.customer_id = ? AND p.is_active = 1
            ORDER BY ci.rowid ASC
            """,
            (customer_id,),
        ).fetchall()
    finally:
        conn.close()
    items = []
    total = 0
    count = 0
    for row in rows:
        data = dict(row)
        line = int(data["quantity"]) * int(data["price_toman"])
        data["line_total_toman"] = line
        total += line
        count += int(data["quantity"])
        items.append(data)
    return {"items": items, "total_toman": total, "count": count}


def get_cart_item(customer_id: int, item_id: int):
    conn = connect()
    try:
        row = conn.execute(
            "SELECT rowid AS item_id, product_id, option_text, quantity FROM cart_items "
            "WHERE rowid = ? AND customer_id = ?",
            (item_id, customer_id),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def set_cart_quantity(customer_id: int, item_id: int, quantity: int) -> None:
    conn = connect()
    try:
        if quantity <= 0:
            conn.execute(
                "DELETE FROM cart_items WHERE rowid = ? AND customer_id = ?",
                (item_id, customer_id),
            )
        else:
            conn.execute(
                "UPDATE cart_items SET quantity = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE rowid = ? AND customer_id = ?",
                (min(20, quantity), item_id, customer_id),
            )
        conn.commit()
    finally:
        conn.close()


def delete_cart_item(customer_id: int, item_id: int) -> None:
    conn = connect()
    try:
        conn.execute(
            "DELETE FROM cart_items WHERE rowid = ? AND customer_id = ?",
            (item_id, customer_id),
        )
        conn.commit()
    finally:
        conn.close()


def clear_cart(customer_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM cart_items WHERE customer_id = ?", (customer_id,))
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------------- سفارش‌ها
def create_order_from_cart(customer_id: int, customer_note: str = ""):
    cart = get_cart(customer_id)
    if not cart["items"]:
        return None
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            "INSERT INTO orders(customer_id, status, total_toman, customer_note) "
            "VALUES (?, 'pending', ?, ?)",
            (customer_id, cart["total_toman"], (customer_note or "").strip()[:500]),
        )
        order_id = int(cursor.lastrowid)
        for item in cart["items"]:
            conn.execute(
                """
                INSERT INTO order_items(order_id, product_id, product_name, option_text,
                    quantity, unit_price_toman, line_total_toman)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    item["product_id"],
                    item["product_name"],
                    item["option_text"],
                    item["quantity"],
                    item["price_toman"],
                    item["line_total_toman"],
                ),
            )
        conn.execute("DELETE FROM cart_items WHERE customer_id = ?", (customer_id,))
        conn.commit()
        return order_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def create_direct_order(customer_id: int, product_id: int, option_text: str = "", quantity: int = 1, note: str = ""):
    product = get_product(product_id, active_only=True)
    if not product:
        return None
    qty = max(1, int(quantity))
    total = qty * int(product["price_toman"])
    conn = connect()
    try:
        cursor = conn.execute(
            "INSERT INTO orders(customer_id, status, total_toman, customer_note) "
            "VALUES (?, 'pending', ?, ?)",
            (customer_id, total, (note or "").strip()[:500]),
        )
        order_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO order_items(order_id, product_id, product_name, option_text,
                quantity, unit_price_toman, line_total_toman)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                product["id"],
                product["name"],
                (option_text or "").strip()[:40],
                qty,
                product["price_toman"],
                total,
            ),
        )
        conn.commit()
        return order_id
    finally:
        conn.close()


def get_order(order_id: int):
    conn = connect()
    try:
        row = conn.execute(
            """
            SELECT o.*, c.username, c.first_name, c.last_name, c.phone,
                   (SELECT i.id FROM invoices i WHERE i.order_id = o.id) AS invoice_id
            FROM orders o JOIN customers c ON c.telegram_id = o.customer_id
            WHERE o.id = ?
            """,
            (order_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        items = conn.execute(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id ASC", (order_id,)
        ).fetchall()
        data["items"] = [dict(item) for item in items]
        return data
    finally:
        conn.close()


def list_orders(status: str = "pending", limit: int = 10) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT o.*, c.username, c.first_name, c.last_name,
                   (SELECT COUNT(*) FROM order_items oi WHERE oi.order_id = o.id) AS item_count
            FROM orders o JOIN customers c ON c.telegram_id = o.customer_id
            WHERE o.status = ? ORDER BY o.id DESC LIMIT ?
            """,
            (status, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def count_orders(status: str = "pending") -> int:
    conn = connect()
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE status = ?", (status,)
        ).fetchone()
        return int(row["c"])
    finally:
        conn.close()


def list_customer_orders(customer_id: int, limit: int = 5) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT o.*, (SELECT i.id FROM invoices i WHERE i.order_id = o.id) AS invoice_id
            FROM orders o WHERE o.customer_id = ? ORDER BY o.id DESC LIMIT ?
            """,
            (customer_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def approve_order(order_id: int, admin_id: int, admin_note: str = ""):
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            conn.rollback()
            return {"ok": False, "reason": "not_found"}
        if order["status"] == "approved":
            invoice = conn.execute(
                "SELECT id FROM invoices WHERE order_id = ?", (order_id,)
            ).fetchone()
            conn.rollback()
            return {
                "ok": False,
                "reason": "already",
                "invoice_id": int(invoice["id"]) if invoice else None,
            }
        if order["status"] != "pending":
            conn.rollback()
            return {"ok": False, "reason": "status"}
        items = conn.execute(
            "SELECT product_id, quantity FROM order_items WHERE order_id = ?", (order_id,)
        ).fetchall()
        for item in items:
            if item["product_id"]:
                conn.execute(
                    "UPDATE products SET stock = MAX(0, stock - ?), "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND stock IS NOT NULL",
                    (item["quantity"], item["product_id"]),
                )
        note = (admin_note or "").strip()[:300]
        conn.execute(
            """
            UPDATE orders SET status = 'approved',
                admin_note = CASE WHEN ? != '' THEN ? ELSE admin_note END,
                reviewed_at = CURRENT_TIMESTAMP, reviewed_by = ?
            WHERE id = ?
            """,
            (note, note, admin_id, order_id),
        )
        invoice_id = _insert_invoice(
            conn, order_id, int(order["customer_id"]), int(order["total_toman"])
        )
        conn.commit()
        return {
            "ok": True,
            "invoice_id": invoice_id,
            "customer_id": int(order["customer_id"]),
            "total": int(order["total_toman"]),
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def reject_order(order_id: int, admin_id: int, admin_note: str = ""):
    conn = connect()
    try:
        order = conn.execute("SELECT status, customer_id FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            return {"ok": False, "reason": "not_found"}
        if order["status"] != "pending":
            return {"ok": False, "reason": "status"}
        conn.execute(
            """
            UPDATE orders SET status = 'rejected', admin_note = ?,
                reviewed_at = CURRENT_TIMESTAMP, reviewed_by = ?
            WHERE id = ?
            """,
            ((admin_note or "رد شده توسط مدیر").strip()[:300], admin_id, order_id),
        )
        conn.commit()
        return {"ok": True, "customer_id": int(order["customer_id"])}
    finally:
        conn.close()


# --------------------------------------------------- فاکتور و پرداخت
def _insert_invoice(
    conn: sqlite3.Connection,
    order_id: int,
    customer_id: int,
    total: int,
    shamsi_date: str = "",
    buyer_name: str = "",
    invoice_no: str = "",
    payment_method: str = "",
) -> int:
    """فاکتور را با کد خودکار (از ۱۰۰۱)، تاریخ شمسی، نام خریدار، شمارهٔ روی برگه و نحوهٔ پرداخت ثبت می‌کند."""
    customer = conn.execute(
        "SELECT first_name, last_name, username FROM customers WHERE telegram_id = ?",
        (customer_id,),
    ).fetchone()
    buyer = buyer_name or customer_display(dict(customer) if customer else None)
    date = parse_shamsi(shamsi_date) or shamsi_date or today_shamsi()
    cursor = conn.execute(
        "INSERT INTO invoices(order_id, customer_id, total_toman, shamsi_date, buyer_name, invoice_no, payment_method) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            order_id,
            customer_id,
            max(0, int(total)),
            date,
            buyer,
            (invoice_no or "").strip()[:30],
            (payment_method or "").strip()[:40],
        ),
    )
    invoice_id = int(cursor.lastrowid)
    conn.execute("UPDATE invoices SET code = ? WHERE id = ?", (1000 + invoice_id, invoice_id))
    return invoice_id


def create_manual_invoice(customer_id: int, amount: int, title: str, admin_id: int) -> int:
    total = max(0, int(amount))
    item_title = (title or "فاکتور دستی").strip()[:120]
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO customers(telegram_id) VALUES (?)", (customer_id,))
        cursor = conn.execute(
            """
            INSERT INTO orders(customer_id, status, total_toman, admin_note, reviewed_at, reviewed_by)
            VALUES (?, 'approved', ?, ?, CURRENT_TIMESTAMP, ?)
            """,
            (customer_id, total, item_title, admin_id),
        )
        order_id = int(cursor.lastrowid)
        conn.execute(
            """
            INSERT INTO order_items(order_id, product_id, product_name, option_text,
                quantity, unit_price_toman, line_total_toman)
            VALUES (?, NULL, ?, '', 1, ?, ?)
            """,
            (order_id, item_title, total, total),
        )
        invoice_id = _insert_invoice(conn, order_id, customer_id, total)
        conn.commit()
        return invoice_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def search_products(term: str, limit: int = 5, active_only: bool = True) -> list[dict]:
    conn = connect()
    try:
        term = normalize_digits((term or "").strip())
        clauses: list[str] = []
        params: list = []
        if active_only:
            clauses.append("is_active = 1")
        order = "id DESC"
        order_params: list = []
        if term:
            like = f"%{term}%"
            clauses.append("(code LIKE ? OR name LIKE ? OR CAST(id AS TEXT) LIKE ?)")
            params.extend([like, like, like])
            order = "CASE WHEN LOWER(code) = ? THEN 0 ELSE 1 END, id DESC"
            order_params.append(term.lower())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            f"SELECT id, code, name, price_toman, photo_file_id FROM products {where} "
            f"ORDER BY {order} LIMIT ?",
            [*params, *order_params, max(1, min(int(limit or 5), 20))],
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def next_invoice_code() -> int:
    conn = connect()
    try:
        row = conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM invoices").fetchone()
        return 1000 + int(row["m"]) + 1
    finally:
        conn.close()


def create_item_invoice(
    customer_id: int,
    shamsi_date: str,
    items: list[dict],
    admin_id: int,
    note: str = "",
    invoice_no: str = "",
    payment_method: str = "",
) -> int:
    """فاکتور جدید با اقلام: کد جنس، نام جنس، قیمت واحد، تعداد و جمع قلم."""
    clean: list[tuple[str, str, int, int, int]] = []
    for item in items or []:
        code = (str(item.get("code") or "")).strip()[:40]
        name = (str(item.get("name") or "")).strip()[:120]
        unit = max(0, int(item.get("unit_price") or 0))
        qty = max(1, int(item.get("quantity") or 1))
        if not name:
            continue
        clean.append((code, name, unit, qty, unit * qty))
    if not clean:
        raise ValueError("empty invoice")
    total = sum(row[4] for row in clean)
    date = parse_shamsi(shamsi_date) or today_shamsi()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("INSERT OR IGNORE INTO customers(telegram_id) VALUES (?)", (customer_id,))
        cursor = conn.execute(
            """
            INSERT INTO orders(customer_id, status, total_toman, admin_note, reviewed_at, reviewed_by)
            VALUES (?, 'approved', ?, ?, CURRENT_TIMESTAMP, ?)
            """,
            (customer_id, total, (note.strip() or "فاکتور جدید")[:300], admin_id),
        )
        order_id = int(cursor.lastrowid)
        for code, name, unit, qty, line_total in clean:
            conn.execute(
                """
                INSERT INTO order_items(order_id, product_id, product_name, item_code,
                    option_text, quantity, unit_price_toman, line_total_toman)
                VALUES (?, NULL, ?, ?, '', ?, ?, ?)
                """,
                (order_id, name, code, qty, unit, line_total),
            )
        invoice_id = _insert_invoice(
            conn, order_id, customer_id, total, date, invoice_no=invoice_no, payment_method=payment_method
        )
        conn.commit()
        return invoice_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_invoice(invoice_id: int):
    """فاکتور کامل با اقلام، کد، تاریخ شمسی، خریدار و مبلغ پرداخت‌شده."""
    conn = connect()
    try:
        row = conn.execute(
            """
                            SELECT i.*, c.username, c.first_name, c.last_name, c.phone,
                       COALESCE(NULLIF(o.admin_note, 'فاکتور جدید'), '') AS note,
                       COALESCE((SELECT SUM(p.amount_toman) FROM payments p
                             WHERE p.invoice_id = i.id), 0) AS paid_toman
                FROM invoices i LEFT JOIN customers c ON c.telegram_id = i.customer_id
                LEFT JOIN orders o ON o.id = i.order_id
                WHERE i.id = ?
            """,
            (invoice_id,),
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["code"] = data.get("code") or (1000 + int(data["id"]))
        data["buyer_name"] = data.get("buyer_name") or customer_display(data)
        data["shamsi_date"] = data.get("shamsi_date") or ""
        rows = conn.execute(
            """
            SELECT COALESCE(
                       NULLIF(item_code, ''),
                       CASE WHEN product_id IS NOT NULL THEN CAST(product_id AS TEXT) ELSE '' END
                   ) AS item_code,
                   product_name, option_text, quantity,
                   unit_price_toman, line_total_toman
            FROM order_items WHERE order_id = ? ORDER BY id ASC
            """,
            (data["order_id"],),
        ).fetchall()
        items = []
        for item in rows:
            entry = dict(item)
            entry["item_code"] = entry.get("item_code") or ""
            items.append(entry)
        data["items"] = items
        data["shop_name"] = get_setting("shop_name", T.SHOP_TITLE)
        return data
    finally:
        conn.close()


def add_payment(customer_id: int, amount: int, note: str = "", admin_id=None, invoice_id=None) -> int:
    value = max(1, int(amount))
    conn = connect()
    try:
        conn.execute("INSERT OR IGNORE INTO customers(telegram_id) VALUES (?)", (customer_id,))
        cursor = conn.execute(
            "INSERT INTO payments(customer_id, invoice_id, amount_toman, note, recorded_by) "
            "VALUES (?, ?, ?, ?, ?)",
            (customer_id, invoice_id, value, (note or "").strip()[:200], admin_id),
        )
        conn.commit()
        return int(cursor.lastrowid)
    finally:
        conn.close()


def list_customer_invoices(customer_id: int, limit: int = 5, offset: int = 0) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT i.*,
                   COALESCE((SELECT SUM(p.amount_toman) FROM payments p
                             WHERE p.invoice_id = i.id), 0) AS paid_toman
            FROM invoices i WHERE i.customer_id = ?
            ORDER BY i.id DESC LIMIT ? OFFSET ?
            """,
            (customer_id, limit, offset),
        ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["code"] = data.get("code") or (1000 + int(data["id"]))
            items = conn.execute(
                "SELECT product_name, option_text, quantity, line_total_toman "
                "FROM order_items WHERE order_id = ? ORDER BY id ASC",
                (data["order_id"],),
            ).fetchall()
            data["items"] = [dict(item) for item in items]
            result.append(data)
        return result
    finally:
        conn.close()


def list_invoices(limit: int = 5, offset: int = 0) -> list[dict]:
    """تاریخچه همه فاکتورها برای پنل مدیر."""
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT i.*, c.username, c.first_name, c.last_name,
                   COALESCE((SELECT SUM(p.amount_toman) FROM payments p
                             WHERE p.invoice_id = i.id), 0) AS paid_toman
            FROM invoices i LEFT JOIN customers c ON c.telegram_id = i.customer_id
            ORDER BY i.id DESC LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["code"] = data.get("code") or (1000 + int(data["id"]))
            data["buyer_name"] = data.get("buyer_name") or customer_display(data)
            data["shamsi_date"] = data.get("shamsi_date") or ""
            result.append(data)
        return result
    finally:
        conn.close()


def shamsi_months_ago(months: int = INVOICE_RETENTION_MONTHS) -> str:
    """تاریخ شمسی «چند ماه قبل» را به شکل 1404/03/21 برمی‌گرداند."""
    jy, jm, jd = (int(part) for part in today_shamsi().split("/"))
    index = jy * 12 + (jm - 1) - int(months)
    return f"{index // 12:04d}/{index % 12 + 1:02d}/{jd:02d}"


def purge_old_invoices(months: int = INVOICE_RETENTION_MONTHS) -> int:
    """فاکتورهای قدیمی‌تر از ۱۸ ماه را با اقلام، سفارش و پرداخت‌های وابسته‌شان حذف می‌کند."""
    cutoff = shamsi_months_ago(months)
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT id, order_id, shamsi_date, created_at FROM invoices"
        ).fetchall()
        doomed: list[tuple[int, int]] = []
        for row in rows:
            date = parse_shamsi(row["shamsi_date"]) or _shamsi_from_timestamp(row["created_at"])
            if date and date < cutoff:
                doomed.append((int(row["id"]), int(row["order_id"])))
        for invoice_id, order_id in doomed:
            conn.execute("DELETE FROM payments WHERE invoice_id = ?", (invoice_id,))
            conn.execute("DELETE FROM invoices WHERE id = ?", (invoice_id,))
            conn.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
            conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))
        conn.commit()
        return len(doomed)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def count_invoices() -> int:
    conn = connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM invoices").fetchone()
        return int(row["c"])
    finally:
        conn.close()


def invoice_report() -> dict:
    """گزارش کلی فاکتورها: تعداد، جمع کل، پرداخت‌شده، مانده، میانگین و گزارش ماهانه."""
    conn = connect()
    try:
        inv = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(total_toman), 0) AS total FROM invoices"
        ).fetchone()
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_toman), 0) AS total FROM payments"
        ).fetchone()
        months = conn.execute(
            """
            SELECT substr(shamsi_date, 1, 7) AS month,
                   COUNT(*) AS cnt, COALESCE(SUM(total_toman), 0) AS total
            FROM invoices WHERE shamsi_date != ''
            GROUP BY substr(shamsi_date, 1, 7)
            ORDER BY month DESC LIMIT 6
            """
        ).fetchall()
    finally:
        conn.close()
    count = int(inv["cnt"])
    total = int(inv["total"])
    total_paid = int(paid["total"])
    return {
        "count": count,
        "total": total,
        "paid": total_paid,
        "balance": total - total_paid,
        "average": int(total / count) if count else 0,
        "monthly": [dict(row) for row in months],
    }


def list_customer_payments(customer_id: int, limit: int = 5) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT * FROM payments WHERE customer_id = ? ORDER BY id DESC LIMIT ?",
            (customer_id, limit),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def list_debtors(limit: int = 5) -> list[dict]:
    return [row for row in list_customers(limit=100) if row["balance"] > 0][:limit]


# ---------------------------------------------------------------- آمار
def get_stats() -> dict:
    conn = connect()
    try:
        customers = conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()["c"]
        products = conn.execute(
            "SELECT COUNT(*) AS c FROM products WHERE is_active = 1"
        ).fetchone()["c"]
        pending = conn.execute(
            "SELECT COUNT(*) AS c FROM orders WHERE status = 'pending'"
        ).fetchone()["c"]
        invoiced = conn.execute(
            "SELECT COALESCE(SUM(total_toman), 0) AS s FROM invoices"
        ).fetchone()["s"]
        paid = conn.execute(
            "SELECT COALESCE(SUM(amount_toman), 0) AS s FROM payments"
        ).fetchone()["s"]
        week = conn.execute(
            "SELECT COALESCE(SUM(total_toman), 0) AS s FROM invoices "
            "WHERE created_at >= datetime('now', '-7 days')"
        ).fetchone()["s"]
    finally:
        conn.close()
    return {
        "customers": int(customers),
        "active_products": int(products),
        "pending_orders": int(pending),
        "total_invoiced": int(invoiced),
        "total_paid": int(paid),
        "receivable": int(invoiced) - int(paid),
        "week_invoiced": int(week),
    }


# ------------------------------------------------------- دستیار هوشمند
def save_ai_turn(customer_id: int, user_text: str, assistant_text: str, keep_last: int = 12) -> None:
    conn = connect()
    try:
        conn.execute("INSERT OR IGNORE INTO customers(telegram_id) VALUES (?)", (customer_id,))
        conn.execute(
            "INSERT INTO ai_messages(customer_id, role, content) VALUES (?, 'user', ?)",
            (customer_id, (user_text or "")[:1500]),
        )
        conn.execute(
            "INSERT INTO ai_messages(customer_id, role, content) VALUES (?, 'assistant', ?)",
            (customer_id, (assistant_text or "")[:2500]),
        )
        conn.execute(
            """
            DELETE FROM ai_messages WHERE customer_id = ? AND id NOT IN (
                SELECT id FROM ai_messages WHERE customer_id = ?
                ORDER BY id DESC LIMIT ?
            )
            """,
            (customer_id, customer_id, max(2, int(keep_last))),
        )
        conn.commit()
    finally:
        conn.close()


def get_ai_history(customer_id: int, limit: int = 6) -> list[dict]:
    conn = connect()
    try:
        rows = conn.execute(
            """
            SELECT role, content FROM (
                SELECT id, role, content FROM ai_messages
                WHERE customer_id = ? ORDER BY id DESC LIMIT ?
            ) ORDER BY id ASC
            """,
            (customer_id, limit),
        ).fetchall()
        return [{"role": row["role"], "content": row["content"]} for row in rows]
    finally:
        conn.close()


def clear_ai_history(customer_id: int) -> None:
    conn = connect()
    try:
        conn.execute("DELETE FROM ai_messages WHERE customer_id = ?", (customer_id,))
        conn.commit()
    finally:
        conn.close()


def build_catalog_snapshot(limit: int = 40) -> str:
    products = list_products(active_only=True, limit=limit)
    if not products:
        return "هنوز محصول فعالی ثبت نشده است."
    lines = []
    for product in products:
        options = ""
        if product["options"]:
            options = " | گزینه‌ها: " + "، ".join(product["options"])
        stock = ""
        if product["stock"] is not None:
            stock = f" | موجودی: {product['stock']}"
        description = (
            f" | {product['description'][:120]}" if product["description"] else ""
        )
        lines.append(
            f"- [{product['category_name']}] {product['name']} | "
            f"{fmt_toman(product['price_toman'])}{options}{stock}{description}"
        )
    return "\n".join(lines)
