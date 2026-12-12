"""CAS diagnostics 的部署级 HTML 页面。

这不是 React 产品页面，而是运维诊断页；因此不使用 MUI/i18n。登录页是
服务端渲染的表单；登录后的控制台是同一份静态 HTML/CSS/JS，由浏览器带
HttpOnly Cookie 调 ``/logs`` 与 ``/trace/{id}``。所有动态文本都经过
``html.escape`` 或前端 ``escapeText``，CSP 只允许带 nonce 的内联脚本。
"""

from __future__ import annotations

import html
import json
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

BASE = "/api/v1/auth/cas/diagnostics"
_STYLE = """
body{font-family:system-ui,sans-serif;max-width:58rem;margin:6vh auto;padding:0 1rem;color:#172033}
h1{font-size:1.5rem} h2{font-size:1.1rem;margin-top:2rem}
table{border-collapse:collapse;width:100%}
td,th{padding:.35rem .6rem;border-bottom:1px solid #d8dee9;text-align:left}
input,select{padding:.45rem;margin:.2rem .5rem .2rem 0;
  border:1px solid #9aa7b8;border-radius:.25rem}
input[type=number]{width:5rem}
button{padding:.45rem 1rem;border:1px solid #2f5f9f;background:#2f5f9f;
  color:#fff;border-radius:.25rem;cursor:pointer}
code,pre{background:#f3f6fa;padding:.2rem .35rem;border-radius:.2rem}
.error{color:#a61b1b} .muted{color:#5b687a} label{display:inline-block;margin-right:.8rem}
form{margin:.8rem 0}
"""


@lru_cache(maxsize=1)
def _ui_css() -> str:
    return Path(__file__).with_name("diagnostics_ui.css").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _ui_html() -> str:
    return Path(__file__).with_name("diagnostics_ui.html").read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def _ui_js() -> str:
    return Path(__file__).with_name("diagnostics_ui.js").read_text(encoding="utf-8")


def _page(
    title: str,
    body: str,
    *,
    status: int = 200,
    nonce: str | None = None,
    style: str | None = None,
    script: str | None = None,
    context: dict[str, Any] | None = None,
):
    from fastapi.responses import HTMLResponse

    nonce = nonce or secrets.token_urlsafe(18)
    css = _STYLE if style is None else style
    context_script = ""
    if context is not None:
        payload = json.dumps(
            context, ensure_ascii=False, separators=(",", ":")
        ).replace("<", r"\u003c")
        context_script = (
            f'<script nonce="{html.escape(nonce)}">'
            f"window.CAS_DIAG = {payload};</script>"
        )
    page_script = (
        f'<script nonce="{html.escape(nonce)}">{script}</script>' if script else ""
    )
    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{html.escape(title)}</title>
<style nonce="{html.escape(nonce)}">{css}</style>
</head><body>{body}{context_script}{page_script}</body></html>"""
    return HTMLResponse(
        document,
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'none'; "
                "style-src 'nonce-" + nonce + "'; "
                "script-src 'nonce-" + nonce + "'; "
                "connect-src 'self'; "
                "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
            ),
        },
    )


def login_page(error: str | None = None, *, token_configured: bool = True):
    error_html = f'<p class="error">{html.escape(error)}</p>' if error else ""
    if token_configured:
        body = f"""
<h1>CAS 诊断登录</h1>
<p>输入 <code>TURBO_EA_CAS_DIAG_TOKEN</code>。该 token 只用于诊断端点，
不会提供给普通用户。</p>
{error_html}
<form method="post" action="{BASE}/login">
  <label>诊断 token
    <input type="password" name="token" autofocus
      autocomplete="current-password" required></label>
  <button type="submit">登录</button>
</form>
<p class="muted">也可以使用 Turbo EA 管理员账号登录后直接访问诊断页。</p>
"""
    else:
        body = f"""
<h1>CAS 诊断登录</h1>
{error_html}
<p>当前未配置 <code>TURBO_EA_CAS_DIAG_TOKEN</code>。</p>
<p>请使用 Turbo EA 管理员账号登录后访问本页。</p>
"""
    return _page("CAS 诊断登录", body, status=401 if error else 200)


def dashboard_page(summary: dict[str, Any]):
    """Render the real operations console.

    The shell is static; the browser fetches ``/logs`` and ``/trace/{id}``
    with the same HttpOnly session/token cookie that opened this page.
    """
    body = _ui_html().replace("__BASE__", BASE)
    if summary.get("log_raw"):
        body = body.replace('id="rawWarning" hidden', 'id="rawWarning"')
    return _page(
        "CAS 诊断",
        body,
        style=_ui_css(),
        script=_ui_js(),
        context={"base": BASE, "summary": summary},
    )
