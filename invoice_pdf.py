"""ساخت PDF فارسی فاکتور و آرشیو آن روی سرور.

فایل‌ها در پوشه «invoices» کنار bot.py ذخیره می‌شوند:
    invoices/invoice-1001.pdf
فونت فارسی: Vazirmatn.ttf کنار همین فایل (اگر نبود، خودکار دانلود می‌شود).
لوگو (اختیاری): «Photo/Logo black.webp» یا فایل «invoice-logo.*» / «logo.*» کنار bot.py یا در پوشهٔ Photo.
پس‌زمینه (اختیاری): فایل «invoice-bg.*» کنار bot.py.
پکیج‌های لازم: reportlab، arabic-reshaper، python-bidi، pillow (اگر نبودند، خودکار نصب می‌شوند).
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FONT_PATH = BASE_DIR / "Vazirmatn.ttf"
ARCHIVE_DIR = BASE_DIR / "invoices"
FONT_NAME = "Vazirmatn"

FONT_URLS = (
    "https://raw.githubusercontent.com/rastikerdar/vazirmatn/master/fonts/ttf/Vazirmatn-Regular.ttf",
    "https://github.com/rastikerdar/vazirmatn/raw/refs/heads/master/fonts/ttf/Vazirmatn-Regular.ttf",
    "https://unpkg.com/vazirmatn@33.0.3/fonts/ttf/Vazirmatn-Regular.ttf",
)
PACKAGES = ("reportlab", "arabic-reshaper", "python-bidi", "pillow")

# ---------------------------------------------------------------- چیدمان PDF
# همهٔ اندازه‌ها به میلی‌متر و از گوشهٔ بالا-چپ صفحهٔ A4 (۲۱۰ × ۲۹۷) هستند.
# برای جابه‌جایی هر بخش فقط عدد همان بخش را عوض کنید.
# PDF_VERSION را زیاد کنید تا PDFهای قدیمی آرشیو با چیدمان جدید ساخته شوند.
PDF_VERSION = 4
LAYOUT = {
    "page": {"w": 210.0, "h": 297.0},
    "margin_x": 14.6,
    # لوگو وسط بالا؛ اگر فایل لوگو نبود، نام فروشگاه اینجا نوشته می‌شود.
    "logo": {"cx": 105.0, "top": 4.5, "height": 23.0},
    "line_y": 30.5,
    # شماره و تاریخ سمت چپ، نام خریدار سمت راست
    "info": {
        "left_x": 14.6,
        "right_x": 195.4,
        "no_y": 36.7,
        "date_y": 47.4,
        "buyer_y": 45.8,
        "size": 12.0,
    },
    "table": {
        "top_y": 56.1,
        "font": 10.0,
        "head_font": 10.5,
        "pad": 1.3,
        "head_pad": 1.5,
        "bottom_limit": 282.0,
    },
    "cols": {"جمع": 31.3, "تعداد": 20.5, "قیمت واحد": 31.3, "نام جنس": 66.0, "کد جنس": 20.0, "ردیف": 11.7},
    "total": {"gap": 13.5, "size": 12.5},
    "note": {"gap": 7.0, "head_size": 12.5, "text_gap": 5.5, "size": 10.0, "leading": 15.0},
}

# مسیر و نام فایل لوگو و پس‌زمینه (نسبت به پوشهٔ bot.py؛ بزرگی/کوچکی حروف مهم نیست)
LOGO_PATHS = (
    ("Photo", "Logo black.webp"),
    ("Photo", "Logo black.png"),
    ("Photo", "Logo black.jpg"),
    ("Photo", "Logo black.jpeg"),
)
LOGO_NAMES = ("invoice-logo", "logo")
BG_NAMES = ("invoice-bg", "invoice-background")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

_lock = threading.RLock()
_last_error = ""
_install_error = ""
_font_file: Path | None = None
_deps = None  # (arabic_reshaper, get_display)


def last_error() -> str:
    """آخرین دلیل خطای ساخت PDF (برای نمایش به مدیر)."""
    return _last_error


def _valid_ttf(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size < 10000:
            return False
        with open(path, "rb") as f:
            head = f.read(4)
        return head in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf")
    except OSError:
        return False


def _find_font() -> Path | None:
    candidates = [
        FONT_PATH,
        BASE_DIR / "Vazirmatn-Regular.ttf",
        BASE_DIR / "Vazir.ttf",
        BASE_DIR / "fonts" / "Vazirmatn.ttf",
        BASE_DIR / "fonts" / "Vazirmatn-Regular.ttf",
    ]
    for pattern in ("*Vazir*.ttf", "*vazir*.ttf"):
        candidates.extend(sorted(BASE_DIR.glob(pattern)))
        candidates.extend(sorted((BASE_DIR / "fonts").glob(pattern)))
    for path in candidates:
        if _valid_ttf(path):
            return path
    return None


def _http_get(url: str) -> bytes | None:
    try:
        import httpx

        response = httpx.get(url, follow_redirects=True, timeout=10)
        if response.status_code == 200 and response.content:
            return response.content
    except Exception:
        pass
    try:
        import urllib.request

        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.read()
    except Exception:
        return None


def _download_font() -> Path | None:
    targets = [FONT_PATH, Path(tempfile.gettempdir()) / "Vazirmatn.ttf"]
    for url in FONT_URLS:
        data = _http_get(url)
        if not data or len(data) < 10000:
            continue
        if data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf"):
            continue
        for target in targets:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                if _valid_ttf(target):
                    return target
            except OSError:
                continue
    return None


def _ensure_font() -> Path | None:
    global _font_file
    if _font_file is not None and _valid_ttf(_font_file):
        return _font_file
    with _lock:
        if _font_file is not None and _valid_ttf(_font_file):
            return _font_file
        found = _find_font()
        if found is None:
            found = _download_font()
        _font_file = found
        return found


def _add_local_paths() -> None:
    """پوشه‌های پکیج‌های نصب‌شده در هاست (مثل .local) را به مسیر پایتون اضافه می‌کند."""
    candidates: list[Path] = []
    for base in (BASE_DIR, Path.home()):
        local = base / ".local"
        candidates.append(local / "lib" / "site-packages")
        candidates.append(local / "lib")
        try:
            candidates.extend(sorted(local.glob("lib/python*/site-packages")))
            candidates.extend(sorted(local.glob("lib/python*/dist-packages")))
        except OSError:
            pass
    candidates.append(BASE_DIR / ".pylibs")
    for path in candidates:
        try:
            if path.is_dir() and str(path) not in sys.path:
                sys.path.insert(0, str(path))
        except OSError:
            continue


def _import_deps():
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        from reportlab.pdfbase import pdfmetrics  # noqa: F401
        from reportlab.pdfbase.ttfonts import TTFont  # noqa: F401

        return arabic_reshaper, get_display
    except ImportError:
        return None


def _install_deps() -> None:
    global _install_error
    target = BASE_DIR / ".pylibs"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        target = Path(tempfile.gettempdir()) / "ziaei_pylibs"
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "-q",
        "--retries",
        "1",
        "--timeout",
        "15",
        "--target",
        str(target),
        *PACKAGES,
    ]
    try:
        result = subprocess.run(
            command,
            timeout=120,
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            lines = [line.strip() for line in (result.stderr or "").splitlines() if line.strip()]
            _install_error = lines[-1] if lines else f"pip exit {result.returncode}"
    except Exception as exc:
        _install_error = f"pip: {type(exc).__name__}: {exc}"
    if str(target) not in sys.path:
        sys.path.insert(0, str(target))
    importlib.invalidate_caches()


def _loaded():
    """پکیج‌ها و فونت را آماده می‌کند؛ اگر چیزی نبود None برمی‌گرداند."""
    global _deps, _last_error
    if _deps is not None:
        return _deps
    with _lock:
        if _deps is not None:
            return _deps
        _add_local_paths()
        deps = _import_deps()
        if deps is None:
            _install_deps()
            deps = _import_deps()
        if deps is None:
            _last_error = (
                "پکیج‌های PDF نصب نشدند (reportlab / arabic-reshaper / python-bidi). "
                "requirements.txt را آپلود کنید و ربات را Restart کنید."
            )
            if _install_error:
                _last_error += f" ({_install_error[:200]})"
            return None

        font = _ensure_font()
        if font is None:
            _last_error = (
                "فونت Vazirmatn.ttf پیدا نشد و دانلود خودکار هم ممکن نشد. "
                "فایل Vazirmatn.ttf را کنار bot.py آپلود کنید."
            )
            return None

        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont

        if FONT_NAME not in pdfmetrics.getRegisteredFontNames():
            try:
                pdfmetrics.registerFont(TTFont(FONT_NAME, str(font)))
            except Exception as first_exc:
                downloaded = _download_font()
                if downloaded is None:
                    _last_error = f"فونت Vazirmatn.ttf خراب است: {first_exc}"
                    return None
                try:
                    pdfmetrics.registerFont(TTFont(FONT_NAME, str(downloaded)))
                except Exception as exc:
                    _last_error = f"فونت Vazirmatn.ttf بارگذاری نشد: {exc}"
                    return None

        _deps = deps
        _last_error = ""
        return _deps


def _fa(text, arabic_reshaper, get_display) -> str:
    return get_display(arabic_reshaper.reshape(str(text or "")))


def _resolve_ci(parts) -> Path | None:
    """مسیر نسبی داخل پوشهٔ bot.py را بدون حساسیت به بزرگی/کوچکی حروف پیدا می‌کند."""
    current = BASE_DIR
    for part in parts:
        try:
            if not current.is_dir():
                return None
            target = current / part
            if not target.exists():
                low = part.lower()
                target = None
                for child in current.iterdir():
                    if child.name.lower() == low:
                        target = child
                        break
                if target is None:
                    return None
            current = target
        except OSError:
            return None
    return current


def _find_asset(names, exts, paths=(), photo_logo_scan=False) -> Path | None:
    """فایل تصویر (لوگو یا پس‌زمینه) را در مسیرهای مشخص، کنار bot.py یا پوشهٔ assets پیدا می‌کند."""
    for parts in paths:
        path = _resolve_ci(parts)
        try:
            if path is not None and path.is_file() and path.stat().st_size > 0:
                return path
        except OSError:
            continue
    for name in names:
        for ext in exts:
            for folder in (BASE_DIR, BASE_DIR / "assets", BASE_DIR / "Photo", BASE_DIR / "photo"):
                try:
                    path = folder / f"{name}{ext}"
                    if path.is_file() and path.stat().st_size > 0:
                        return path
                except OSError:
                    continue
    # هر تصویری در پوشهٔ Photo که در نامش logo باشد (فقط برای لوگو)
    if not photo_logo_scan:
        return None
    for folder_name in ("Photo", "photo"):
        folder = _resolve_ci((folder_name,))
        try:
            if folder is None or not folder.is_dir():
                continue
            for child in sorted(folder.iterdir()):
                if (
                    child.is_file()
                    and "logo" in child.name.lower()
                    and child.suffix.lower() in exts
                    and child.stat().st_size > 0
                ):
                    return child
        except OSError:
            continue
    return None


IMAGE_DPI = 160


def _image_source(path: Path, max_w_mm: float = 0, max_h_mm: float = 0, flatten: bool = False):
    """منبع تصویر برای reportlab، کوچک‌شده تا اندازهٔ چاپی تا PDF چند مگابایتی نشود.

    max_w_mm و max_h_mm اندازهٔ چاپی تصویر در PDF هستند؛ تصویر به همان اندازه
    (با IMAGE_DPI) کوچک و برای عکس به JPEG و برای تصویر شفاف به PNG تبدیل می‌شود.
    """
    try:
        import io

        from PIL import Image
        from reportlab.lib.utils import ImageReader

        with Image.open(path) as img:
            img.load()
            has_alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
            if flatten and has_alpha:
                rgba = img.convert("RGBA")
                base = Image.new("RGB", rgba.size, (255, 255, 255))
                base.paste(rgba, mask=rgba.split()[-1])
                converted = base
                has_alpha = False
            else:
                converted = img.convert("RGBA" if has_alpha else "RGB")
            if max_w_mm > 0 and max_h_mm > 0:
                max_w = max(1, int(max_w_mm / 25.4 * IMAGE_DPI))
                max_h = max(1, int(max_h_mm / 25.4 * IMAGE_DPI))
                if converted.width > max_w or converted.height > max_h:
                    ratio = min(max_w / converted.width, max_h / converted.height)
                    size = (
                        max(1, round(converted.width * ratio)),
                        max(1, round(converted.height * ratio)),
                    )
                    converted = converted.resize(size, Image.LANCZOS)
            buffer = io.BytesIO()
            if has_alpha:
                converted.save(buffer, format="PNG", optimize=True)
            else:
                converted.save(buffer, format="JPEG", quality=82, optimize=True)
            buffer.seek(0)
            return ImageReader(buffer)
    except Exception:
        from reportlab.lib.utils import ImageReader

        return ImageReader(str(path))


def _archive_dir() -> Path:
    try:
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        return ARCHIVE_DIR
    except OSError:
        alt = Path(tempfile.gettempdir()) / "ziaei_invoices"
        alt.mkdir(parents=True, exist_ok=True)
        return alt


def archive_path(code) -> Path:
    return _archive_dir() / f"invoice-{int(code)}.pdf"


def _version_path(pdf_path: Path) -> Path:
    return pdf_path.with_suffix(".ver")


def build_invoice_pdf(invoice: dict) -> Path | None:
    """PDF فاکتور را می‌سازد و مسیرش را برمی‌گرداند؛ در خطا None."""
    global _last_error
    loaded = _loaded()
    if loaded is None:
        return None
    arabic_reshaper, get_display = loaded
    _last_error = ""

    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
        from reportlab.platypus import Paragraph, Table, TableStyle

        def fa(text) -> str:
            return _fa(text, arabic_reshaper, get_display)

        def money(value) -> str:
            try:
                amount = int(value or 0)
            except (TypeError, ValueError):
                amount = 0
            return f"{amount:,} تومان"

        def X(value_mm: float) -> float:
            return value_mm * mm

        layout = LAYOUT
        page_w_mm = layout["page"]["w"]
        page_h_mm = layout["page"]["h"]
        page_w = X(page_w_mm)
        page_h = X(page_h_mm)

        def Y(value_mm: float) -> float:
            """فاصله از بالای صفحه (میلی‌متر) به مختصات PDF."""
            return page_h - X(value_mm)

        code = invoice.get("code") or (1000 + int(invoice.get("id") or 0))
        shown_code = str(invoice.get("invoice_no") or "").strip() or code
        path = archive_path(code)

        margin = X(layout["margin_x"])
        content_w = page_w - 2 * margin
        right_x = X(layout["info"]["right_x"])
        shop_name = invoice.get("shop_name") or "فروشگاه روسری ضیایی"
        background = _find_asset(BG_NAMES, IMAGE_EXTS)
        logo_path = _find_asset(LOGO_NAMES, IMAGE_EXTS, LOGO_PATHS, photo_logo_scan=True)
        background_source = None
        if background is not None:
            background_source = _image_source(
                background, page_w_mm, page_h_mm, flatten=True
            )
        logo_source = None
        if logo_path is not None:
            try:
                logo_source = _image_source(logo_path, 80, layout["logo"]["height"])
            except Exception:
                traceback.print_exc()
                logo_source = None

        c = canvas.Canvas(str(path), pagesize=(page_w, page_h), pageCompression=1)
        c.setTitle(f"Invoice {shown_code}")

        def draw_page_frame() -> None:
            """پس‌زمینه، لوگو، خط جداکننده و اطلاعات بالای صفحه (در هر صفحه)."""
            if background_source is not None:
                try:
                    c.drawImage(background_source, 0, 0, page_w, page_h, mask="auto")
                except Exception:
                    traceback.print_exc()
            logo = layout["logo"]
            logo_drawn = False
            if logo_source is not None:
                try:
                    source = logo_source
                    iw, ih = source.getSize()
                    height = X(logo["height"])
                    width = height * (iw / float(ih)) if ih else height
                    c.drawImage(
                        source,
                        X(logo["cx"]) - width / 2,
                        Y(logo["top"]) - height,
                        width,
                        height,
                        mask="auto",
                    )
                    logo_drawn = True
                except Exception:
                    traceback.print_exc()
            if not logo_drawn:
                c.setFillColor(colors.HexColor("#222222"))
                c.setFont(FONT_NAME, 18)
                c.drawCentredString(
                    X(logo["cx"]),
                    Y(logo["top"] + logo["height"] / 2) - 6,
                    fa(shop_name),
                )
            c.setFillColor(colors.black)
            c.setStrokeColor(colors.HexColor("#b07a8a"))
            c.setLineWidth(0.9)
            c.line(margin, Y(layout["line_y"]), page_w - margin, Y(layout["line_y"]))
            info = layout["info"]
            c.setFont(FONT_NAME, info["size"])
            c.drawString(X(info["left_x"]), Y(info["no_y"]), fa(f"شماره فاکتور: {shown_code}"))
            c.drawString(
                X(info["left_x"]),
                Y(info["date_y"]),
                fa(f"تاریخ فاکتور: {invoice.get('shamsi_date') or '—'}"),
            )
            c.drawRightString(
                right_x,
                Y(info["buyer_y"]),
                fa(f"اسم خریدار: {invoice.get('buyer_name') or '—'}"),
            )

        # جدول اقلام (از راست به چپ: ردیف، کد جنس، نام جنس، قیمت واحد، تعداد، جمع)
        cell_style = ParagraphStyle(
            "cell",
            fontName=FONT_NAME,
            fontSize=layout["table"]["font"],
            leading=13,
            alignment=2,  # راست‌چین
        )
        head_style = ParagraphStyle(
            "head",
            fontName=FONT_NAME,
            fontSize=layout["table"]["head_font"],
            leading=13,
            alignment=1,  # وسط‌چین
        )

        def cell(text: str):
            return Paragraph(fa(text).replace("\n", "<br/>"), cell_style)

        def head(text: str):
            return Paragraph(fa(text), head_style)

        data = [[head(t) for t in ("جمع", "تعداد", "قیمت واحد", "نام جنس", "کد جنس", "ردیف")]]
        total = 0
        for index, item in enumerate(invoice.get("items") or [], start=1):
            line_total = int(item.get("line_total_toman") or 0)
            total += line_total
            data.append(
                [
                    cell(money(line_total)),
                    head(str(item.get("quantity") or "")),
                    cell(money(item.get("unit_price_toman"))),
                    cell(item.get("product_name") or ""),
                    head(str(item.get("item_code") or "—")),
                    head(str(index)),
                ]
            )
        if total <= 0:
            total = int(invoice.get("total_toman") or 0)

        cols = layout["cols"]
        table = Table(
            data,
            colWidths=[
                X(cols["جمع"]),
                X(cols["تعداد"]),
                X(cols["قیمت واحد"]),
                X(cols["نام جنس"]),
                X(cols["کد جنس"]),
                X(cols["ردیف"]),
            ],
            repeatRows=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("FONTNAME", (0, 0), (-1, -1), FONT_NAME),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f3e3e8")),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#b07a8a")),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, 0), X(layout["table"]["head_pad"])),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), X(layout["table"]["head_pad"])),
                    ("TOPPADDING", (0, 1), (-1, -1), X(layout["table"]["pad"])),
                    ("BOTTOMPADDING", (0, 1), (-1, -1), X(layout["table"]["pad"])),
                    ("LEFTPADDING", (0, 0), (-1, -1), X(1.5)),
                    ("RIGHTPADDING", (0, 0), (-1, -1), X(1.5)),
                ]
            )
        )

        # بلوک پایانی: جمع کل + توضیحات
        note_cfg = layout["note"]
        note_text = (invoice.get("note") or "").strip()
        note_style = ParagraphStyle(
            "note",
            fontName=FONT_NAME,
            fontSize=note_cfg["size"],
            leading=note_cfg["leading"],
            alignment=TA_RIGHT,
            textColor=colors.HexColor("#333333"),
        )
        note_para = None
        note_height = 0.0
        if note_text:
            note_para = Paragraph(fa(note_text).replace("\n", "<br/>"), note_style)
            _, note_height = note_para.wrap(content_w, 500 * mm)
        tail_h = (
            X(layout["total"]["gap"])
            + X(layout["total"]["size"])
            + X(note_cfg["gap"])
            + X(note_cfg["head_size"])
            + (X(note_cfg["text_gap"]) + note_height if note_para is not None else 0)
        )

        table_top_mm = layout["table"]["top_y"]
        max_h = X(layout["table"]["bottom_limit"] - table_top_mm)

        remaining = table
        while True:
            draw_page_frame()
            # cursor: فاصلهٔ لبهٔ پایین جدولِ کشیده‌شده از بالای صفحه (میلی‌متر)
            cursor = table_top_mm
            _, full_h = remaining.wrapOn(c, content_w, max_h)
            if full_h <= max_h - tail_h:
                remaining.drawOn(c, margin, Y(cursor) - full_h)
                cursor += full_h / mm
                remaining = None
            else:
                parts = remaining.split(content_w, max_h - tail_h)
                parts = [part for part in parts if part is not None]
                if parts:
                    first = parts[0]
                    _, first_h = first.wrapOn(c, content_w, max_h - tail_h)
                    first.drawOn(c, margin, Y(cursor) - first_h)
                    cursor += first_h / mm
                    remaining = parts[1] if len(parts) > 1 else None
                else:
                    remaining.drawOn(c, margin, Y(cursor) - full_h)
                    cursor += full_h / mm
                    remaining = None
            if remaining is not None:
                c.showPage()
                continue

            # صفحهٔ آخر: جمع کل و توضیحات
            total_y = Y(cursor + layout["total"]["gap"])
            c.setFillColor(colors.HexColor("#222222"))
            c.setFont(FONT_NAME, layout["total"]["size"])
            c.drawString(margin, total_y, fa("جمع کل فاکتور"))
            c.drawRightString(page_w - margin, total_y, fa(money(total)))

            heading_y = Y(cursor + layout["total"]["gap"] + note_cfg["gap"])
            c.setFont(FONT_NAME, note_cfg["head_size"])
            c.drawRightString(right_x, heading_y, fa("توضیحات"))
            if note_para is not None:
                note_para.drawOn(
                    c,
                    margin,
                    heading_y - X(note_cfg["text_gap"]) - note_height,
                )

            c.showPage()
            c.save()
            try:
                _version_path(path).write_text(str(PDF_VERSION), encoding="utf-8")
            except OSError:
                pass
            return path
    except Exception as exc:
        _last_error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        return None


def ensure_invoice_pdf(invoice: dict) -> Path | None:
    """اگر PDF با همین چیدمان در آرشیو هست همان را برمی‌گرداند؛ وگرنه می‌سازد."""
    global _last_error
    code = invoice.get("code") or (1000 + int(invoice.get("id") or 0))
    try:
        path = archive_path(code)
        if (
            path.is_file()
            and path.stat().st_size > 0
            and _version_path(path).is_file()
            and _version_path(path).read_text(encoding="utf-8").strip() == str(PDF_VERSION)
        ):
            return path
    except Exception:
        pass
    try:
        return build_invoice_pdf(invoice)
    except Exception as exc:
        _last_error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        return None


# ------------------------------------------------------- فرم چاپی دست‌نویس
# برگهٔ خالی A4 برای نوشتن فاکتور با دست؛ ستون‌ها همان ترتیبی هستند که
# هوش مصنوعی انتظار دارد (از راست به چپ: ردیف، کد جنس، نام جنس، تعداد،
# قیمت واحد، جمع). اگر چیدمان را عوض کردید، PROMPT در invoice_ocr.py را هم عوض کنید.
FORM_PATH = BASE_DIR / "invoice-form.pdf"
FORM_VERSION = 3
FORM_ROWS = 12
FORM_COLS = (
    ("ردیف", 11.0),
    ("کد جنس", 22.0),
    ("نام جنس", 62.0),
    ("تعداد", 18.0),
    ("قیمت واحد (تومان)", 36.0),
    ("جمع (تومان)", 33.0),
)
FORM_GUIDE = (
    "با خودکار مشکی یا آبی پررنگ و با خط خوانا بنویسید.",
    "شمارهٔ فاکتور را واضح بالای برگه بنویسید؛ ربات آن را در فاکتور ثبت می‌کند.",
    "هر قلم در یک ردیف؛ ردیف‌های خالی را خط بزنید.",
    "همهٔ عددها را با رقم انگلیسی بنویسید: 0 1 2 3 4 5 6 7 8 9",
    "سه صفر آخر عدد را می‌توانید به شکل خط تیره بنویسید (مثل 370— یعنی 370000).",
    "کد جنس فقط در ستون «کد جنس» و نام جنس فقط در ستون «نام جنس» نوشته شود.",
    "ستون جمع را خالی بگذارید یا واضح بنویسید؛ ربات جمع را حساب می‌کند.",
    "کاغذ را صاف و از بالا عکس بگیرید؛ نور کافی باشد و سایه نیفتد.",
    "عدد را بازنویسی (خط‌خورده) نکنید؛ اگر اشتباه شد برگهٔ تازه بردارید.",
)


def build_invoice_form(force: bool = False) -> Path | None:
    """PDF برگهٔ خالی فاکتور دست‌نویس را می‌سازد و مسیرش را برمی‌گرداند؛ در خطا None."""
    global _last_error
    try:
        if (
            not force
            and FORM_PATH.is_file()
            and FORM_PATH.stat().st_size > 0
            and _version_path(FORM_PATH).is_file()
            and _version_path(FORM_PATH).read_text(encoding="utf-8").strip() == str(FORM_VERSION)
        ):
            return FORM_PATH
    except Exception:
        pass
    loaded = _loaded()
    if loaded is None:
        return None
    arabic_reshaper, get_display = loaded
    _last_error = ""
    try:
        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas

        def fa(text) -> str:
            return _fa(text, arabic_reshaper, get_display)

        def X(value_mm: float) -> float:
            return value_mm * mm

        page_w_mm, page_h_mm = 210.0, 297.0
        page_w, page_h = X(page_w_mm), X(page_h_mm)

        def Y(value_mm: float) -> float:
            return page_h - X(value_mm)

        margin = 14.0
        left, right = margin, page_w_mm - margin
        ink = colors.HexColor("#222222")
        line_color = colors.HexColor("#b07a8a")
        soft = colors.HexColor("#f3e3e8")

        path = FORM_PATH
        c = canvas.Canvas(str(path), pagesize=(page_w, page_h))
        c.setTitle("Invoice handwriting form")

        # سربرگ
        c.setFillColor(ink)
        c.setFont(FONT_NAME, 17)
        c.drawCentredString(X(page_w_mm / 2), Y(15.5), fa("فروشگاه روسری ضیایی"))
        c.setFont(FONT_NAME, 11)
        c.drawCentredString(X(page_w_mm / 2), Y(23.0), fa("برگهٔ فاکتور دست‌نویس (فرم استاندارد)"))
        c.setStrokeColor(line_color)
        c.setLineWidth(0.9)
        c.line(X(left), Y(28.5), X(right), Y(28.5))

        # نام خریدار (راست) و تاریخ (چپ)
        c.setFillColor(ink)
        c.setFont(FONT_NAME, 11.5)
        c.drawRightString(X(right), Y(40.0), fa("نام خریدار:"))
        c.setStrokeColor(colors.HexColor("#888888"))
        c.setLineWidth(0.5)
        c.line(X(72.0), Y(40.8), X(128.0), Y(40.8))
        c.setStrokeColor(line_color)
        c.setFillColor(ink)
        c.drawRightString(X(52.0), Y(40.0), fa("تاریخ:"))
        c.setStrokeColor(colors.HexColor("#888888"))
        c.line(X(left), Y(40.8), X(49.0), Y(40.8))
        c.setFont(FONT_NAME, 8)
        c.setFillColor(colors.HexColor("#777777"))
        c.drawRightString(X(52.0), Y(36.3), fa("مثال: 1405/09/26"))

        c.setFillColor(ink)
        c.setFont(FONT_NAME, 11.5)
        c.drawRightString(X(right), Y(50.5), fa("شماره فاکتور:"))
        c.setStrokeColor(colors.HexColor("#888888"))
        c.line(X(150.0), Y(51.3), X(174.0), Y(51.3))
        c.setStrokeColor(line_color)
        c.setFillColor(ink)
        c.drawRightString(X(142.0), Y(50.5), fa("توضیحات:"))
        c.setStrokeColor(colors.HexColor("#888888"))
        c.line(X(left), Y(51.3), X(124.0), Y(51.3))

        # جدول اقلام (از راست به چپ)
        table_top = 60.0
        head_h = 10.0
        row_h = 11.5
        table_bottom = table_top + head_h + FORM_ROWS * row_h
        xs = [right]
        for _, width in FORM_COLS:
            xs.append(xs[-1] - width)

        c.setFillColor(soft)
        c.rect(X(left), Y(table_top + head_h), X(right - left), X(head_h), stroke=0, fill=1)
        c.setStrokeColor(line_color)
        c.setLineWidth(0.9)
        c.rect(X(left), Y(table_bottom), X(right - left), X(table_bottom - table_top), stroke=1, fill=0)
        c.setLineWidth(0.5)
        c.line(X(left), Y(table_top + head_h), X(right), Y(table_top + head_h))
        for index in range(1, FORM_ROWS):
            y = table_top + head_h + index * row_h
            c.line(X(left), Y(y), X(right), Y(y))
        c.line(X(left), Y(table_top), X(right), Y(table_top))
        for x in xs[1:-1]:
            c.line(X(x), Y(table_top), X(x), Y(table_bottom))

        c.setFillColor(ink)
        c.setFont(FONT_NAME, 9.0)
        for index, (title, width) in enumerate(FORM_COLS):
            cx = (xs[index] + xs[index + 1]) / 2
            c.drawCentredString(X(cx), Y(table_top + head_h / 2 + 1.4), fa(title))
        c.setFillColor(colors.HexColor("#999999"))
        c.setFont(FONT_NAME, 8.5)
        for row in range(FORM_ROWS):
            cy = table_top + head_h + row * row_h + row_h / 2 + 1.2
            cx = (xs[0] + xs[1]) / 2
            c.drawCentredString(X(cx), Y(cy), str(row + 1))

        # جمع کل
        c.setFillColor(ink)
        c.setFont(FONT_NAME, 11.5)
        c.drawString(X(left), Y(table_bottom + 11.0), fa("جمع کل فاکتور:"))
        c.setStrokeColor(colors.HexColor("#888888"))
        c.line(X(70.0), Y(table_bottom + 11.8), X(170.0), Y(table_bottom + 11.8))
        c.setFillColor(ink)
        c.drawRightString(X(right), Y(table_bottom + 11.0), fa("تومان"))

        # راهنمای نوشتن
        box_top = table_bottom + 19.0
        box_bottom = page_h_mm - 11.0
        c.setFillColor(colors.HexColor("#fbf5f7"))
        c.setStrokeColor(line_color)
        c.setLineWidth(0.7)
        c.roundRect(X(left), Y(box_bottom), X(right - left), X(box_bottom - box_top), X(2.0), stroke=1, fill=1)
        c.setFillColor(ink)
        c.setFont(FONT_NAME, 10.0)
        c.drawRightString(X(right - 4.0), Y(box_top + 6.5), fa("راهنمای نوشتن (برای خواندن درست با هوش مصنوعی):"))
        c.setFont(FONT_NAME, 8.4)
        line_y = box_top + 12.0
        for line in FORM_GUIDE:
            c.drawRightString(X(right - 4.0), Y(line_y), fa("• " + line))
            line_y += 5.3

        c.showPage()
        c.save()
        try:
            _version_path(path).write_text(str(FORM_VERSION), encoding="utf-8")
        except OSError:
            pass
        return path
    except Exception as exc:
        _last_error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        return None
