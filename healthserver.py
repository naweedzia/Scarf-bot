"""سرور سلامت و صفحه شخصی روی SERVER_PORT.

ربات (bot.py) بدون تغییر فقط start_health_server(port, status) را صدا می‌زند؛
صفحه شخصی با کد ورود در web_panel.py است و روی همین پورت بالا می‌آید.
"""

import web_panel


def start_health_server(port: int, status_fn):
    return web_panel.start_panel_server(port, status_fn)
