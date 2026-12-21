"""صفحه شخصی و ساخت فاکتور تحت وب — روی همان پورت سرور (SERVER_PORT).

آدرس‌ها:
  /          صفحه شخصی (panel.html اگر باشد، وگرنه فرم فاکتور) — فقط با کد ورود
  /invoice   فرم ساخت فاکتور (همیشه در دسترس)
  /login     بررسی کد ورود (POST)
  /logout    خروج از صفحه
  /health    پاسخ سالم بودن سرور
  /status    وضعیت فروشگاه
  /api/customers  لیست مشتریان (JSON)
  /api/invoice    ساخت فاکتور (POST, JSON)

کد ورود: از متغیر محیطی PANEL_CODE یا فایل panel_code.txt خوانده می‌شود.
"""

import hashlib
import html
import json
import os
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import config
import store
import invoice_pdf

BASE_DIR = config.BASE_DIR
CODE_FILE = BASE_DIR / "panel_code.txt"
CONTENT_FILE = BASE_DIR / "panel.html"
COOKIE_NAME = "panel_auth"
MAX_BODY = 65536
LOCK_SECONDS = 120
MAX_FAILS = 8

_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()
_bot_username_cache = {"v": None}


# ------------------------------------------------------------ کد ورود و توکن
def get_code() -> str:
    env = (os.environ.get("PANEL_CODE") or "").strip()
    if env:
        return env
    try:
        if CODE_FILE.is_file():
            code = CODE_FILE.read_text(encoding="utf-8").strip()
            if code:
                return code
    except OSError:
        pass
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"
    code = "".join(secrets.choice(alphabet) for _ in range(10))
    try:
        CODE_FILE.write_text(code + "\n", encoding="utf-8")
        os.chmod(CODE_FILE, 0o600)
    except OSError:
        pass
    return code


def _token(code: str) -> str:
    return hashlib.sha256(("ziaei-panel:" + code).encode("utf-8")).hexdigest()


# ------------------------------------------------------------ محدودیت تلاش
def _lock_left(ip: str) -> int:
    now = time.time()
    with _fails_lock:
        rec = _fails.get(ip)
        if not rec:
            return 0
        if rec[1] > now:
            return int(rec[1] - now) + 1
        if rec[1]:
            _fails.pop(ip, None)
        return 0


def _record_fail(ip: str) -> None:
    now = time.time()
    with _fails_lock:
        rec = _fails.get(ip) or [0, 0]
        fails = rec[0] + 1
        until = now + LOCK_SECONDS if fails >= MAX_FAILS else 0
        _fails[ip] = [fails, until]


def _clear_fails(ip: str) -> None:
    with _fails_lock:
        _fails.pop(ip, None)


# ------------------------------------------------------------ تلگرام (اعلان)
def _bot_username() -> str:
    if _bot_username_cache["v"] is not None:
        return _bot_username_cache["v"]
    token = (config.TOKEN or "").strip()
    if not token:
        _bot_username_cache["v"] = ""
        return ""
    try:
        import httpx

        r = httpx.get(f"https://api.telegram.org/bot{token}/getMe", timeout=8)
        data = r.json()
        if data.get("ok"):
            _bot_username_cache["v"] = data["result"].get("username") or ""
        else:
            _bot_username_cache["v"] = ""
    except Exception:
        _bot_username_cache["v"] = ""
    return _bot_username_cache["v"]


def _notify_admin_invoice(invoice: dict) -> None:
    token = (config.TOKEN or "").strip()
    admin_id = config.ADMIN_ID
    if not token or not admin_id:
        return
    code = invoice.get("code")
    try:
        import httpx

        base = f"https://api.telegram.org/bot{token}"
        text = (
            f"🧾 فاکتور {code} به مبلغ {store.fmt_toman(invoice.get('total_toman'))} "
            f"از صفحه وب ساخته شد.\n"
            f"خریدار: {invoice.get('buyer_name') or '—'}\n"
            f"تاریخ: {invoice.get('shamsi_date') or '—'}\n"
            "برای دیدن PDF به «تاریخچه فاکتور» در پنل مدیر بروید."
        )
        httpx.post(
            f"{base}/sendMessage",
            data={"chat_id": admin_id, "text": text},
            timeout=10,
        )
        pdf_path = invoice_pdf.ensure_invoice_pdf(invoice)
        if pdf_path and Path(pdf_path).is_file():
            with open(pdf_path, "rb") as f:
                httpx.post(
                    f"{base}/sendDocument",
                    data={"chat_id": admin_id, "caption": f"فاکتور {code}"},
                    files={"document": (f"invoice-{code}.pdf", f, "application/pdf")},
                    timeout=30,
                )
        else:
            reason = invoice_pdf.last_error()
            warning = f"⚠️ ساخت PDF فاکتور {code} ممکن نشد."
            if reason:
                warning += f"\nجزئیات: {reason[:300]}"
            httpx.post(
                f"{base}/sendMessage",
                data={"chat_id": admin_id, "text": warning},
                timeout=10,
            )
    except Exception:
        pass


# ------------------------------------------------------------ صفحه‌ها
STYLE = """
*{box-sizing:border-box}
body{margin:0;min-height:100vh;padding:20px;background:#ffffff;color:#2b2723;
  font-family:Vazirmatn,Vazir,Tahoma,"Segoe UI",sans-serif;direction:rtl}
.box{width:100%;max-width:520px;margin:0 auto;background:#fff;border:1px solid #e8dfd8;
  border-radius:18px;padding:28px 24px;box-shadow:0 8px 28px rgba(60,40,20,.07)}
h1{font-size:22px;margin:0 0 10px}
p{line-height:1.9;margin:0 0 14px;color:#5a524b}
.muted{font-size:14px}
input,select,textarea{width:100%;padding:10px 12px;font-size:15px;border:1px solid #d8cec6;
  border-radius:12px;background:#fbf9f7;margin-bottom:12px;font-family:inherit}
button{padding:12px;font-size:16px;font-family:inherit;font-weight:700;
  color:#fff;background:#b06a4a;border:0;border-radius:12px;cursor:pointer}
button:hover{background:#99593c}
button.secondary{background:#7a6a60}
.err{background:#fdecec;color:#a12828;border:1px solid #f3c4c4;border-radius:12px;
  padding:10px 12px;font-size:14px;margin-bottom:14px}
.ok{background:#eaf5ea;color:#1f6b2a;border:1px solid #b9dfb9;border-radius:12px;
  padding:10px 12px;font-size:14px;margin-bottom:14px}
code{font-family:Consolas,monospace;background:#f1eae4;padding:1px 6px;border-radius:6px;direction:ltr;display:inline-block}
table{width:100%;border-collapse:collapse;margin-bottom:12px}
th,td{padding:6px 4px;font-size:13px}
th{background:#f3e3e8}
input.qty,input.price,input.code{margin:0;padding:6px}
.row{display:flex;gap:8px;align-items:center;margin-bottom:8px}
.row button{width:auto;padding:6px 10px;font-size:13px}
.total{font-size:18px;font-weight:700;text-align:left;margin:8px 0 16px}
.actions{display:flex;gap:8px}
.actions button{flex:1}
"""

LOGIN_PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>صفحه شخصی — ورود</title>
<style>__STYLE__</style>
</head>
<body>
<main class="box">
  <h1>🔒 صفحه شخصی</h1>
  <p class="muted">برای دیدن صفحه، کد ورود را بنویس.</p>
  __ERROR__
  <form method="post" action="/login" autocomplete="off">
    <input type="password" name="code" placeholder="کد ورود" required autofocus>
    <button type="submit">ورود</button>
  </form>
</main>
</body>
</html>
"""

INVOICE_PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ساخت فاکتور</title>
<style>__STYLE__</style>
<style>
.logo{text-align:center;margin-bottom:12px}
.logo-mark{font-size:24px;font-weight:800;color:#b06a4a}
.logo-sub{font-size:16px;color:#5a524b}
.meta{display:flex;justify-content:space-between;margin-bottom:12px;font-size:14px;gap:8px}
.meta-left{text-align:left}
.meta-right{text-align:right}
.search{position:relative;margin-bottom:12px}
.results{display:none;position:absolute;right:0;left:0;background:#fff;border:1px solid #d8cec6;border-radius:12px;margin-top:-8px;z-index:10;max-height:220px;overflow:auto;box-shadow:0 8px 20px rgba(60,40,20,.1)}
.result-item{padding:8px 10px;cursor:pointer;border-bottom:1px solid #f1eae4}
.result-item:hover{background:#f6f2ee}
.items{width:100%;border-collapse:collapse;margin-bottom:12px;table-layout:fixed}
.items th,.items td{padding:4px 2px;font-size:12px;border:1px solid #e8dfd8;text-align:center;vertical-align:middle}
.items th{background:#f3e3e8;font-weight:700}
.items input{margin:0;padding:4px 6px;font-size:13px;border:1px solid #d8cec6;border-radius:8px;background:#fbf9f7;width:100%}
.items .line{font-weight:700;text-align:left;white-space:nowrap}
.items .results{display:none;position:absolute;right:0;left:0;top:100%;background:#fff;border:1px solid #d8cec6;border-radius:12px;margin-top:2px;z-index:10;max-height:200px;overflow:auto;box-shadow:0 8px 20px rgba(60,40,20,.1)}
.note-box{border:1px solid #e8dfd8;border-radius:12px;padding:12px;margin-bottom:12px;background:#fbf9f7}
.bottom{display:flex;gap:10px;margin:12px 0;align-items:flex-start}
.bottom-left{flex:1}
.bottom-right{flex:1;text-align:left;font-size:13px;color:#5a524b}
.shop-name{font-weight:700;margin-bottom:4px}
textarea{width:100%;padding:10px 12px;font-size:15px;border:1px solid #d8cec6;border-radius:12px;background:#fbf9f7;margin-bottom:12px;font-family:inherit}
@media (max-width:480px){.bottom{flex-direction:column}}
</style>
</head>
<body>
<main class="box" style="max-width:520px">
  <div class="logo">
    <img src="/ziaei-logo.jpg" alt="لوگو" style="height:48px;max-width:120px;object-fit:contain;margin-bottom:6px" onerror="this.style.display='none'">
    <div class="logo-mark">Ziaei Scarf</div>
    <div class="logo-sub">روسری ضیایی</div>
  </div>
  <div class="meta">
    <div class="meta-right">خریدار: <span id="buyerName">—</span></div>
    <div class="meta-left">
      <div>کد فاکتور: <span id="invCode">...</span></div>
      <div id="invDate"></div>
    </div>
  </div>
  <div id="msg"></div>
  <label>خریدار</label>
  <div class="search">
    <input id="custSearch" type="text" placeholder="نام مشتری را تایپ کن..." autocomplete="off">
    <div id="custResults" class="results"></div>
  </div>
  <input type="hidden" id="customerId">
  <label>تاریخ (شمسی)</label>
  <input id="date" type="text" placeholder="1405/09/25">
  <label>اقلام فاکتور</label>
  <table class="items" id="itemsTable">
    <thead><tr><th>کد</th><th>نام کالا</th><th>تعداد</th><th>قیمت واحد</th><th>جمع</th><th></th></tr></thead>
    <tbody id="items"></tbody>
  </table>
  <button type="button" class="secondary" id="addRow" style="margin-bottom:12px">➕ افزودن قلم</button>
  <div class="bottom">
    <div class="bottom-left">
      <div class="total">جمع کل: <span id="total">0</span> تومان</div>
    </div>
    <div class="bottom-right">
      <div id="shopName" class="shop-name"></div>
      <div id="shopContact" class="shop-contact"></div>
    </div>
  </div>
  <div class="note-box">
    <label>توضیحات فاکتور</label>
    <textarea id="note" rows="3" placeholder="توضیحات (اختیاری)"></textarea>
  </div>
  <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;font-size:14px">
    <input type="checkbox" id="saveProducts" style="width:auto;margin:0">
    ذخیره اقلام به عنوان محصول جدید (کاتالوگ)
  </label>
  <div class="actions">
    <button type="button" id="submit">✅ ثبت فاکتور</button>
    <button type="button" class="secondary" id="reset">پاک کردن</button>
  </div>
  <div id="return"></div>
</main>
<script>
function esc(s){return (s==null?'':String(s)).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');}
let rows=[];
let prodTimers={};
function addRow(item){ rows.push(item||{code:'',name:'',price:0,qty:1}); render(); }
function removeRow(i){ rows.splice(i,1); if(!rows.length) addRow({code:'',name:'',price:0,qty:1}); else { render(); recalc(); } }
function render(){
  const tbody=document.getElementById('items');
  tbody.innerHTML='';
  rows.forEach((r,i)=>{
    const tr=document.createElement('tr');
    tr.setAttribute('data-i',i);
    tr.innerHTML=
      '<td><input class="code" placeholder="کد" value="'+esc(r.code)+'" oninput="rows['+i+'].code=this.value; searchProducts('+i+', this.value, true)"><div class="results" id="prodResultsCode'+i+'"></div></td>'+
      '<td style="position:relative"><input class="name" placeholder="نام کالا" value="'+esc(r.name)+'" oninput="rows['+i+'].name=this.value; searchProducts('+i+', this.value, false)"><div class="results" id="prodResultsName'+i+'"></div></td>'+
      '<td><input class="qty" type="number" min="1" value="'+(r.qty||1)+'" oninput="rows['+i+'].qty=this.value; recalc()"></td>'+
      '<td><input class="price" type="number" min="0" value="'+(r.price||0)+'" oninput="rows['+i+'].price=this.value; recalc()"></td>'+
      '<td class="line" id="line'+i+'">0</td>'+
      '<td><button type="button" onclick="removeRow('+i+')" style="padding:4px 6px;font-size:12px;background:#a12828">🗑</button></td>';
    tbody.appendChild(tr);
  });
  recalc();
}
function recalc(){
  let total=0;
  rows.forEach((r,i)=>{
    const line=(parseInt(r.price)||0)*(parseInt(r.qty)||0);
    total+=line;
    const el=document.getElementById('line'+i);
    if(el) el.textContent=line.toLocaleString();
  });
  document.getElementById('total').textContent=total.toLocaleString();
}
function normDigits(s){return String(s==null?'':s).replace(/[۰-۹]/g,d=>'۰۱۲۳۴۵۶۷۸۹'.indexOf(d)).replace(/[٠-٩]/g,d=>'٠١٢٣٤٥٦٧٨٩'.indexOf(d));}
function fillProductRow(i,p){
  p=p||{};
  const code=(p.code==null||p.code==='')?String(p.id):String(p.code);
  rows[i].code=code;
  rows[i].name=p.name||'';
  rows[i].price=p.price||0;
  const card=document.querySelector('[data-i="'+i+'"]');
  if(card){
    card.querySelector('.code').value=code;
    card.querySelector('.name').value=p.name||'';
    card.querySelector('.price').value=p.price||0;
  }
  const box=document.getElementById('prodResultsCode'+i);
  if(box){ box.style.display='none'; box.innerHTML=''; }
  const box2=document.getElementById('prodResultsName'+i);
  if(box2){ box2.style.display='none'; box2.innerHTML=''; }
  recalc();
}
function searchProducts(i,q,byCode){
  clearTimeout(prodTimers[i]);
  q=(q||'').trim();
  const box=document.getElementById(byCode?'prodResultsCode'+i:'prodResultsName'+i);
  if(!q){ box.style.display='none'; box.innerHTML=''; return; }
  prodTimers[i]=setTimeout(async ()=>{
    try{
      const r=await fetch('/api/products?search='+encodeURIComponent(q)+'&limit=5',{credentials:'same-origin'});
      const d=await r.json();
      if(byCode && d.products){
        const exact=d.products.find(p=>String(p.code||p.id).toLowerCase()===normDigits(q).toLowerCase());
        if(exact){ fillProductRow(i,exact); return; }
      }
      box.innerHTML='';
      if(!d.products||!d.products.length){ box.style.display='none'; return; }
      d.products.forEach(p=>{
        const div=document.createElement('div');
        div.className='result-item';
        div.textContent=p.name+' (کد: '+(p.code||p.id)+') - '+ (p.price||0).toLocaleString();
        div.onclick=function(){ fillProductRow(i,p); };
        box.appendChild(div);
      });
      box.style.display='block';
    }catch(e){}
  },300);
}
// customer search
let custTimer;
const custInput=document.getElementById('custSearch');
const custResults=document.getElementById('custResults');
custInput.addEventListener('input',function(){
  clearTimeout(custTimer);
  const q=this.value.trim();
  document.getElementById('customerId').value='';
  document.getElementById('buyerName').textContent='—';
  if(q.length<1){ custResults.style.display='none'; custResults.innerHTML=''; return; }
  custTimer=setTimeout(async ()=>{
    try{
      const r=await fetch('/api/customers?search='+encodeURIComponent(q)+'&limit=5',{credentials:'same-origin'});
      const d=await r.json();
      custResults.innerHTML='';
      if(!d.customers||!d.customers.length){ custResults.style.display='none'; return; }
      d.customers.forEach(c=>{
        const div=document.createElement('div');
        div.className='result-item';
        div.textContent=c.name+' ('+c.telegram_id+')';
        div.onclick=function(){
          document.getElementById('customerId').value=c.telegram_id;
          custInput.value=c.name;
          document.getElementById('buyerName').textContent=c.name;
          custResults.style.display='none';
        };
        custResults.appendChild(div);
      });
      custResults.style.display='block';
    }catch(e){}
  },300);
});
document.addEventListener('click',function(e){
  if(!custInput.contains(e.target) && !custResults.contains(e.target)){ custResults.style.display='none'; }
  document.querySelectorAll('.results[id^="prodResults"]').forEach(b=>{
    // hide if click outside that card
  });
});
function showMsg(t,cls){ document.getElementById('msg').innerHTML='<div class="'+cls+'">'+t+'</div>'; }
async function init(){
  addRow({code:'',name:'',price:0,qty:1});
  try{
    const r=await fetch('/api/next_code',{credentials:'same-origin'});
    const d=await r.json();
    document.getElementById('invCode').textContent=d.code||'...';
  }catch(e){}
  try{
    const r=await fetch('/api/today',{credentials:'same-origin'});
    const d=await r.json();
    document.getElementById('date').value=d.date||'';
    document.getElementById('invDate').textContent=d.date||'';
  }catch(e){}
  try{
    const r=await fetch('/api/shop',{credentials:'same-origin'});
    const d=await r.json();
    document.getElementById('shopName').textContent=d.name||'';
    document.getElementById('shopContact').textContent=d.contact||'';
  }catch(e){}
  try{
    const r=await fetch('/api/me',{credentials:'same-origin'});
    const d=await r.json();
    if(d.username){
      document.getElementById('return').innerHTML='<a href="https://t.me/'+d.username+'" target="_blank" style="color:#b06a4a;font-weight:700">🔗 بازگشت به ربات</a>';
    }
  }catch(e){}
}
init();
document.getElementById('addRow').onclick=function(){ addRow({code:'',name:'',price:0,qty:1}); };
document.getElementById('reset').onclick=function(){ rows=[]; render(); addRow({code:'',name:'',price:0,qty:1}); document.getElementById('msg').innerHTML=''; document.getElementById('note').value=''; document.getElementById('customerId').value=''; document.getElementById('custSearch').value=''; document.getElementById('buyerName').textContent='—'; };
document.getElementById('submit').onclick=async function(){
  const cid=document.getElementById('customerId').value;
  const date=document.getElementById('date').value.trim();
  const items=rows.map(r=>({code:(r.code||'').toString().trim(),name:(r.name||'').trim(),unit_price:parseInt(r.price)||0,quantity:parseInt(r.qty)||1}));
  if(!cid){ showMsg('خریدار را انتخاب کن.','err'); return; }
  if(!items.length || items.every(it=>!it.name)){ showMsg('حداقل یک قلم وارد کن.','err'); return; }
  if(items.some(it=>it.name && !it.name)){ }
  if(items.some(it=>it.name===''?false:false)){}
  if(items.filter(it=>it.name).some(it=>false)){}
  const realItems=items.filter(it=>it.name);
  if(!realItems.length){ showMsg('حداقل یک قلم وارد کن.','err'); return; }
  try{
    const res=await fetch('/api/invoice',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({customer_id:parseInt(cid),date:date,items:realItems,note:document.getElementById('note').value,save_products:!!document.getElementById('saveProducts').checked}),credentials:'same-origin'});
    const data=await res.json();
    if(!res.ok||!data.ok){ showMsg(data.error||'خطا در ثبت فاکتور.','err'); return; }
    showMsg('✅ فاکتور '+data.code+' به مبلغ '+data.total.toLocaleString()+' تومان ثبت شد.','ok');
    rows=[]; render(); addRow({code:'',name:'',price:0,qty:1});
    const ru=document.getElementById('return');
    ru.innerHTML='<p class="muted">به ربات تلگرام برگرد و فاکتور را در تاریخچه ببین.</p>';
  }catch(e){ showMsg('خطای شبکه.','err'); }
};
</script>
</body>
</html>
"""

DEFAULT_PAGE = """<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>صفحه شخصی</title>
<style>__STYLE__</style>
</head>
<body>
<main class="box">
  <h1>سلام! 👋</h1>
  <p>این صفحه شخصی توست و فقط با کد ورود باز می‌شود.</p>
  <p class="muted">برای ساخت فاکتور به <a href="/invoice" style="color:#b06a4a">/invoice</a> برو.</p>
  <form method="post" action="/logout">
    <button type="submit">خروج</button>
  </form>
</main>
</body>
</html>
"""


def _login_page(error: str = "") -> bytes:
    err_html = f'<div class="err">{html.escape(error)}</div>' if error else ""
    page = LOGIN_PAGE.replace("__STYLE__", STYLE).replace("__ERROR__", err_html)
    return page.encode("utf-8")


def _content() -> bytes:
    try:
        if CONTENT_FILE.is_file():
            return CONTENT_FILE.read_bytes()
    except OSError:
        pass
    return DEFAULT_PAGE.replace("__STYLE__", STYLE).encode("utf-8")


def _invoice_page() -> bytes:
    return INVOICE_PAGE.replace("__STYLE__", STYLE).encode("utf-8")


def _json_response(handler, code: int, data: dict) -> None:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler._send(code, body, "application/json; charset=utf-8")



# ------------------------------------------------------------ سرور
class _Handler(BaseHTTPRequestHandler):
    server_version = "ZiaeiPanel/1.0"

    def log_message(self, fmt: str, *args) -> None:
        return

    def _send(self, code: int, body: bytes, ctype: str, headers: list | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in headers or []:
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, b'{"ok":true}', "application/json; charset=utf-8")
            return
        if path == "/status":
            try:
                data = self.server.status_fn()
            except Exception:
                data = {"ok": True}
            self._send(
                200,
                json.dumps(data, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path in ("/", "/panel"):
            if self._authed():
                self._send(200, self._content(), "text/html; charset=utf-8")
            else:
                self._send(200, _login_page(), "text/html; charset=utf-8")
            return
        if path == "/invoice":
            if self._authed():
                self._send(200, _invoice_page(), "text/html; charset=utf-8")
            else:
                self._send(200, _login_page(), "text/html; charset=utf-8")
            return

        # API (auth required)
        if path.startswith("/api/"):
            if not self._authed():
                _json_response(self, 401, {"ok": False, "error": "unauthorized"})
                return
            qs = urlparse(self.path).query
            qparams = parse_qs(qs)
            if path == "/api/customers":
                search = (qparams.get("search") or [""])[0]
                try:
                    limit = int((qparams.get("limit") or ["5"])[0])
                except (TypeError, ValueError):
                    limit = 5
                limit = max(1, min(limit, 20))
                customers = store.list_customers(search=search, limit=limit, offset=0)
                out = []
                for c in customers:
                    name = " ".join(
                        part for part in (c.get("first_name"), c.get("last_name")) if part
                    ).strip()
                    if not name:
                        name = "@" + str(c.get("username")) if c.get("username") else "مشتری"
                    out.append(
                        {
                            "telegram_id": int(c["telegram_id"]),
                            "name": name,
                            "balance": int(c.get("balance") or 0),
                        }
                    )
                _json_response(self, 200, {"ok": True, "customers": out})
                return
            if path == "/api/products":
                search = (qparams.get("search") or [""])[0]
                try:
                    limit = int((qparams.get("limit") or ["5"])[0])
                except (TypeError, ValueError):
                    limit = 5
                limit = max(1, min(limit, 20))
                products = store.search_products(term=search, limit=limit)
                out = [
                    {
                        "id": int(p["id"]),
                        "code": str(p.get("code") or p["id"]),
                        "name": p.get("name") or "",
                        "price": int(p.get("price_toman") or 0),
                    }
                    for p in products
                ]
                _json_response(self, 200, {"ok": True, "products": out})
                return
            if path == "/api/next_code":
                _json_response(self, 200, {"ok": True, "code": store.next_invoice_code()})
                return
            if path == "/api/shop":
                _json_response(
                    self,
                    200,
                    {
                        "ok": True,
                        "name": store.get_setting("shop_name", "روسری ضیایی"),
                        "contact": store.get_setting("contact_info", ""),
                    },
                )
                return
            if path == "/api/today":
                _json_response(self, 200, {"ok": True, "date": store.today_shamsi()})
                return
            if path == "/api/me":
                _json_response(self, 200, {"ok": True, "username": _bot_username()})
                return
            _json_response(self, 404, {"ok": False, "error": "not found"})
            return

        # تصاویر لوکال (برای لوگو)
        name = path.lstrip("/")
        if name and "/" not in name and name.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".ico", ".svg")):
            fpath = BASE_DIR / name
            try:
                if fpath.is_file():
                    ctype = "image/jpeg"
                    if name.lower().endswith(".png"):
                        ctype = "image/png"
                    elif name.lower().endswith(".webp"):
                        ctype = "image/webp"
                    elif name.lower().endswith(".svg"):
                        ctype = "image/svg+xml"
                    elif name.lower().endswith(".ico"):
                        ctype = "image/x-icon"
                    self._send(200, fpath.read_bytes(), ctype)
                    return
            except OSError:
                pass

        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        ip = self.client_address[0] if self.client_address else "?"
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length < 0 or length > MAX_BODY:
            self._send(400, b"bad request", "text/plain; charset=utf-8")
            return
        raw = self.rfile.read(length) if length else b""

        if path == "/login":
            left = _lock_left(ip)
            if left:
                self._send(
                    429,
                    _login_page(f"تلاش زیاد بود. {left} ثانیه دیگر دوباره امتحان کن."),
                    "text/html; charset=utf-8",
                )
                return
            form = parse_qs(raw.decode("utf-8", "replace"))
            typed = (form.get("code") or [""])[0].strip()
            if typed and secrets.compare_digest(typed, get_code()):
                _clear_fails(ip)
                cookie = (
                    f"{COOKIE_NAME}={_token(get_code())}; Path=/; HttpOnly; "
                    "SameSite=Lax; Max-Age=2592000"
                )
                self._send(303, b"", "text/html; charset=utf-8", [("Set-Cookie", cookie), ("Location", "/")])
                return
            _record_fail(ip)
            time.sleep(0.7)
            self._send(401, _login_page("کد ورود درست نیست."), "text/html; charset=utf-8")
            return

        if path == "/logout":
            cookie = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
            self._send(303, b"", "text/html; charset=utf-8", [("Set-Cookie", cookie), ("Location", "/")])
            return

        if path == "/api/invoice":
            if not self._authed():
                _json_response(self, 401, {"ok": False, "error": "unauthorized"})
                return
            try:
                payload = json.loads(raw.decode("utf-8", "replace") or "{}")
            except (ValueError, json.JSONDecodeError):
                _json_response(self, 400, {"ok": False, "error": "bad json"})
                return
            try:
                customer_id = int(payload.get("customer_id"))
            except (TypeError, ValueError):
                _json_response(self, 400, {"ok": False, "error": "customer_id invalid"})
                return
            date_raw = (payload.get("date") or "").strip()
            date = store.parse_shamsi(date_raw) if date_raw else store.today_shamsi()
            if not date:
                date = store.today_shamsi()
            note = (str(payload.get("note") or "")).strip()[:300]
            items_in = payload.get("items") or []
            clean_items = []
            for it in items_in:
                name = (str(it.get("name") or "")).strip()[:120]
                if not name:
                    continue
                try:
                    unit = max(0, int(it.get("unit_price") or 0))
                    qty = max(1, int(it.get("quantity") or 1))
                except (TypeError, ValueError):
                    _json_response(self, 400, {"ok": False, "error": "price/qty invalid"})
                    return
                clean_items.append(
                    {
                        "code": (str(it.get("code") or "")).strip()[:40],
                        "name": name,
                        "unit_price": unit,
                        "quantity": qty,
                    }
                )
            if not clean_items:
                _json_response(self, 400, {"ok": False, "error": "no items"})
                return
            save_products = bool(payload.get("save_products"))
            try:
                invoice_id = store.create_item_invoice(
                    customer_id, date, clean_items, config.ADMIN_ID or 0, note
                )
            except Exception as exc:
                _json_response(self, 500, {"ok": False, "error": str(exc)})
                return
            if save_products:
                try:
                    store.add_products_from_items(clean_items)
                except Exception:
                    pass
            invoice = store.get_invoice(invoice_id)
            code = invoice.get("code") if invoice else None
            total = invoice.get("total_toman") if invoice else 0
            # اعلان در پس‌زمینه تا پاسخ سریع بماند
            if invoice:
                threading.Thread(
                    target=_notify_admin_invoice, args=(invoice,), daemon=True
                ).start()
            _json_response(
                self,
                200,
                {
                    "ok": True,
                    "invoice_id": invoice_id,
                    "code": code,
                    "total": int(total or 0),
                },
            )
            return

        self._send(404, b"not found", "text/plain; charset=utf-8")

    def _content(self) -> bytes:
        try:
            if CONTENT_FILE.is_file():
                return CONTENT_FILE.read_bytes()
        except OSError:
            pass
        return DEFAULT_PAGE.replace("__STYLE__", STYLE).encode("utf-8")

    def _authed(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return False
        jar = SimpleCookie()
        try:
            jar.load(raw)
        except Exception:
            return False
        morsel = jar.get(COOKIE_NAME)
        if not morsel:
            return False
        return secrets.compare_digest(morsel.value, _token(get_code()))


def start_panel_server(port: int, status_fn) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("0.0.0.0", port), _Handler)
    server.daemon_threads = True
    server.status_fn = status_fn
    thread = threading.Thread(target=server.serve_forever, name="web-panel", daemon=True)
    thread.start()
    return server
