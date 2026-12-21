"""سازنده/ارتقادهنده دیتابیس — سازگار با دستور آشنای `python db.py`.

این فایل هیچ داده‌ای را پاک نمی‌کند؛ اگر فایل shop.db از نسخه قبلی وجود داشته باشد،
جدول‌های جدید و ستون‌های تازه به آن اضافه می‌شوند.

اجرا:
    python db.py          # ساخت/ارتقای دیتابیس
    python db.py --stats  # نمایش خلاصه آمار پس از ساخت
"""

import sys

import store
import texts as T


def main() -> None:
    store.ensure_schema()

    print("Database ready:", store.DB_PATH)
    print("فروشگاه:", store.get_setting("shop_name", T.SHOP_TITLE))

    categories = store.list_categories(active_only=False)
    print("دسته‌بندی‌ها:", "، ".join(c["name"] for c in categories) or "—")

    if "--stats" in sys.argv:
        stats = store.get_stats()
        print("مشتریان:", stats["customers"])
        print("محصولات فعال:", stats["active_products"])
        print("سفارش‌های در انتظار:", stats["pending_orders"])
        print("جمع فاکتورها:", store.fmt_toman(stats["total_invoiced"]))
        print("جمع دریافتی‌ها:", store.fmt_toman(stats["total_paid"]))
        print("مانده قابل دریافت:", store.fmt_toman(stats["receivable"]))


if __name__ == "__main__":
    main()
