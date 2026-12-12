"""用户可见的错误页与原因文案。

错误页只显示：
- 一句用户能理解的原因；
- 一个 trace_id 参考号；
- 让用户把参考号发给管理员的提示。

绝不显示内部 URL、堆栈、CAS 原始响应或 ticket；所有动态值都经过 HTML 转义。
"""

from __future__ import annotations

import html

from fastapi.responses import HTMLResponse

from turboea_cas import reasons

# 原因码 -> 用户文案。未知原因统一回落为通用提示，避免泄露内部细节。
_REASON_TEXT = {
    reasons.REASON_CAS_DISABLED: "CAS 登录未启用，请联系管理员。",
    reasons.REASON_INVALID_TICKET: "CAS 校验失败（ticket 无效或已过期）。",
    reasons.REASON_INVALID_SERVICE: "CAS 服务地址不匹配，请联系管理员。",
    reasons.REASON_CAS2_UNREACHABLE: "CAS 校验服务暂时不可用，请稍后重试。",
    reasons.REASON_CAS2_TIMEOUT: "CAS 校验服务超时，请稍后重试。",
    reasons.REASON_CAS2_HTTP_ERROR: "CAS 校验服务返回错误，请稍后重试。",
    reasons.REASON_PARSE_ERROR: "CAS 返回格式无法解析，请联系管理员。",
    reasons.REASON_STATE_INVALID: "登录状态无效或已过期，请重新登录。",
    reasons.REASON_RATE_LIMITED: "请求过于频繁，请稍后再试。",
    reasons.REASON_SESSION_FAILED: (
        "CAS 校验成功，但登录会话尚未启用，请联系管理员。"
    ),
}


def reason_text(reason: str) -> str:
    """把内部原因码翻成用户文案。"""
    return _REASON_TEXT.get(reason, "登录失败，请联系管理员。")


def error_page(trace_id: str, reason: str, status_code: int = 400) -> HTMLResponse:
    """生成带参考号的错误页；保留最小样式和严格 CSP。"""
    message = html.escape(reason_text(reason))
    trace = html.escape(trace_id)
    body = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>登录失败</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 36rem; margin: 12vh auto;
       padding: 0 1rem; }}
</style>
</head>
<body>
<h1>登录失败</h1>
<p>{message}</p>
<p>参考号：<code>{trace}</code></p>
<p>请把参考号发给管理员，或在诊断页搜索该参考号。</p>
</body>
</html>"""
    return HTMLResponse(
        body,
        status_code=status_code,
        headers={
            # 错误页不缓存、不嗅探 MIME、只允许最小内联样式。
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )
