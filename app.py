"""نقطه ورود سازگار با پنل‌های میزبانی رایگان.

بعضی پنل‌ها (Pterodactyl / FPS / Kerit و …) فایل شروع پیش‌فرض `app.py` را اجرا می‌کنند.
این فایل ربات اصلی را بالا می‌آورد و برای اجرای مستقیم هم بی‌خطر است:
    python app.py
"""

from bot import build_application, main

__all__ = ["build_application", "main"]

if __name__ == "__main__":
    main()
