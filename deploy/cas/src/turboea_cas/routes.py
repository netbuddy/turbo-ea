"""CAS 单路由的两个分支。

- 没有 ``ticket``：生成 state / trace，302 到 CAS-1；
- 带 ``ticket``：校验 state、限流、调 CAS-2、解析，然后进入账号供给。

本模块只负责 HTTP/状态/校验层；CAS 校验成功后的本地账号匹配和
JWT 签发在 ``login.py``，两者通过 ``finish_login()`` 连接。
"""

from __future__ import annotations

import secrets
import time
from urllib.parse import urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from app.database import async_session

from turboea_cas import reasons
from turboea_cas.cas_log import new_trace_id, ticket_hash
from turboea_cas.client import CasClient, CasTransportError
from turboea_cas.cookies import STATE_COOKIE, TRACE_COOKIE, set_cas_cookie
from turboea_cas.errors import error_page
from turboea_cas.login import finish_login
from turboea_cas.runtime import Runtime
from turboea_cas.state import StateEntry
from turboea_cas.urls import build_login_url, build_service_url, validate_next


def client_ip(request: Request) -> str:
    """取真实客户端 IP。

    edge nginx 会覆盖 ``X-Real-IP``；优先用它，其次取 ``X-Forwarded-For``
    的第一段，最后才用直连地址。限流 key 用这个值，避免所有用户共用
    edge 的地址。
    """
    forwarded = request.headers.get("x-real-ip")
    if forwarded:
        return forwarded.strip()
    chain = request.headers.get("x-forwarded-for")
    if chain:
        return chain.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def request_purpose(request: Request) -> str:
    """浏览器预取/预渲染请求的 ``Sec-Purpose`` / ``Purpose`` 头。"""
    return (
        request.headers.get("sec-purpose") or request.headers.get("purpose") or ""
    ).strip()


def is_prefetch(purpose: str) -> bool:
    lowered = purpose.lower()
    return "prefetch" in lowered or "prerender" in lowered


def secure_request(request: Request) -> bool:
    """判断原始浏览器连接是否 HTTPS（edge 会传 X-Forwarded-Proto）。"""
    return (
        request.headers.get("x-forwarded-proto") == "https"
        or request.url.scheme == "https"
    )


def _start_login(runtime: Runtime, request: Request) -> RedirectResponse:
    """无 ticket 分支：准备 state，把浏览器送到 CAS-1。"""
    settings = runtime.settings
    trace_id = new_trace_id()
    purpose = request_purpose(request)

    # next 只允许站内路径；非法值回落到 /，并记录一条警告。
    raw_next = request.query_params.get("next")
    next_path = validate_next(raw_next)
    # "/" 是合法的默认值，不是被拒绝的 next；只有原始值非 "/" 却回落到 "/"
    # 时才记录拒绝（绝对 URL、//host、反斜杠、控制字符等）。
    if raw_next and raw_next != "/" and next_path == "/":
        runtime.logger.event(
            "cas.next.rejected",
            level="WARNING",
            trace_id=trace_id,
            next=raw_next[:200],
        )

    secure = secure_request(request)

    # 浏览器可能对同一个 / 连续发起两次导航（刷新、双击、恢复标签页）。第二次
    # 若带着仍有效的 cas_state，就复用原 trace/state，避免生成一条永远等不到
    # callback 的“未回调”轨迹。不同 next 或已过期 state 仍算新的尝试。
    existing_state = request.cookies.get(STATE_COOKIE)
    existing = runtime.state.peek(existing_state) if existing_state else None
    if existing is not None and existing.next_path == next_path:
        remaining = max(1, int(existing.expires_at - time.time()))
        response = RedirectResponse(
            build_login_url(settings.login_url, existing.service_url), 302
        )
        set_cas_cookie(response, STATE_COOKIE, existing_state, remaining, secure=secure)
        set_cas_cookie(
            response, TRACE_COOKIE, existing.trace_id, remaining, secure=secure
        )
        reused_fields = {
            "trace_id": existing.trace_id,
            "next": next_path,
            "client_ip": client_ip(request),
        }
        if purpose:
            reused_fields["purpose"] = purpose
        runtime.logger.event("cas.start.reused", **reused_fields)
        return response

    # 一次性 state：既防登录 CSRF，也用来找回本次尝试的 service URL/next。
    state = secrets.token_urlsafe(32)
    service_url = (
        build_service_url(settings.service_url, state)
        if settings.state_in_service
        else settings.service_url
    )
    runtime.state.put(
        state,
        StateEntry(
            service_url=service_url,
            next_path=next_path,
            trace_id=trace_id,
            expires_at=time.time() + settings.state_ttl,
        ),
    )

    # 302 到 CAS-1；service 必须整体 URL 编码。
    response = RedirectResponse(build_login_url(settings.login_url, service_url), 302)
    set_cas_cookie(response, STATE_COOKIE, state, settings.state_ttl, secure=secure)
    set_cas_cookie(response, TRACE_COOKIE, trace_id, settings.state_ttl, secure=secure)
    start_fields = {
        "trace_id": trace_id,
        "next": next_path,
        "client_ip": client_ip(request),
    }
    if purpose:
        start_fields["purpose"] = purpose
    runtime.logger.event("cas.start", **start_fields)
    runtime.logger.event(
        "cas.redirect",
        trace_id=trace_id,
        login_host=urlsplit(settings.login_url).netloc,
        service_host=urlsplit(settings.service_url).netloc,
        state_in_service=settings.state_in_service,
    )
    return response


async def _handle_callback(
    runtime: Runtime, request: Request, ticket: str
) -> RedirectResponse | HTMLResponse:
    """带 ticket 分支：防重放/限流 → 校验 state → CAS-2 校验 → 供给。"""
    settings = runtime.settings
    trace_id = request.cookies.get(TRACE_COOKIE) or new_trace_id()
    ip = client_ip(request)
    ticket_id = ticket_hash(ticket)
    callback_fields: dict[str, object] = {
        "client_ip": ip,
        "ticket_hash": ticket_id,
    }
    if settings.log_raw:
        # 调试开关：只在显式开启时记录原始 ticket；默认仍只记哈希。
        callback_fields["ticket"] = ticket
    runtime.logger.event("cas.callback", trace_id=trace_id, **callback_fields)

    # 1. 限流：在读 state/调 CAS-2 之前就拒绝，避免被刷。
    if not runtime.rate_limiter.allow(ip):
        runtime.logger.event(
            "cas.rate_limited", level="WARNING", trace_id=trace_id, client_ip=ip
        )
        return error_page(trace_id, reasons.REASON_RATE_LIMITED, 429)

    # 2. state 校验：cookie 必须存在；query 里若有 state，必须与 cookie 一致。
    cookie_state = request.cookies.get(STATE_COOKIE)
    query_state = request.query_params.get("state")
    if not cookie_state or (query_state and query_state != cookie_state):
        runtime.logger.event(
            "cas.state.invalid",
            level="WARNING",
            trace_id=trace_id,
            client_ip=ip,
            query_state=bool(query_state),
            cookie_state=bool(cookie_state),
        )
        return error_page(trace_id, reasons.REASON_STATE_INVALID, 400)

    # KIAM 可能不保留 service query；此时仍可用 cookie 证明“浏览器发起过流程”。
    # 真正的 service URL 存在 state entry 里，校验时用它。
    if not query_state:
        runtime.logger.event(
            "cas.state.query_missing", level="WARNING", trace_id=trace_id, client_ip=ip
        )

    # 3. state 一次性消费：取出即删除，重放会失败。
    entry = runtime.state.take(cookie_state)
    if entry is None:
        runtime.logger.event(
            "cas.state.expired", level="WARNING", trace_id=trace_id, client_ip=ip
        )
        return error_page(trace_id, reasons.REASON_STATE_INVALID, 400)
    runtime.logger.event(
        "cas.state.ok",
        trace_id=trace_id,
        client_ip=ip,
        query_state=bool(query_state),
    )

    # 4. 调 CAS-2：使用与 CAS-1 完全相同的 service URL。
    request_fields: dict[str, object] = {
        "validate_host": urlsplit(settings.validate_url).netloc,
        "ticket_hash": ticket_id,
    }
    if settings.log_raw:
        request_fields["ticket"] = ticket
    runtime.logger.event("cas.validate.request", trace_id=trace_id, **request_fields)
    try:
        validation = await CasClient(settings).validate(ticket, entry.service_url)
    except CasTransportError as exc:
        event = (
            "cas.validate.http_error"
            if exc.reason == reasons.REASON_CAS2_HTTP_ERROR
            else "cas.validate.unreachable"
        )
        runtime.logger.event(
            event,
            level="ERROR",
            trace_id=trace_id,
            reason=exc.reason,
            status=exc.status,
            ticket_hash=ticket_id,
        )
        return error_page(trace_id, exc.reason, 502)

    # 5. CAS 明确拒绝（ticket 无效/过期/已用/service 不匹配）。
    if not validation.success:
        failed_fields: dict[str, object] = {
            "reason": reasons.REASON_INVALID_TICKET,
            "cas_code": validation.code,
            "cas_message": (validation.message or "")[:200],
            "ticket_hash": ticket_id,
        }
        if settings.log_raw and validation.raw is not None:
            failed_fields["cas_response"] = validation.raw
        runtime.logger.event(
            "cas.validate.failed",
            level="WARNING",
            trace_id=trace_id,
            **failed_fields,
        )
        return error_page(trace_id, reasons.REASON_INVALID_TICKET, 401)

    # 6. 成功：顶层字段只记录属性名；raw 调试开关开启时才记录原始响应。
    ok_fields: dict[str, object] = {
        "user": _mask_identity(validation.user),
        "attributes": list(validation.attributes),
        "ticket_hash": ticket_id,
    }
    if settings.log_raw and validation.raw is not None:
        ok_fields["cas_response"] = validation.raw
    runtime.logger.event("cas.validate.ok", trace_id=trace_id, **ok_fields)

    # CAS 校验完成后才打开 DB 会话，绝不把数据库连接跨在 CAS-2 网络调用上。
    try:
        async with async_session() as db:
            return await finish_login(
                runtime,
                request,
                db,
                entry=entry,
                validation=validation,
                trace_id=trace_id,
                ticket_id=ticket_id,
                secure=secure_request(request),
            )
    except HTTPException as exc:
        runtime.logger.event(
            "cas.session.failed",
            level="ERROR",
            trace_id=trace_id,
            status=exc.status_code,
            ticket_hash=ticket_id,
        )
        return error_page(trace_id, reasons.REASON_SESSION_FAILED, exc.status_code)
    except Exception as exc:  # noqa: BLE001 - never leak a stack trace to the browser
        runtime.logger.event(
            "cas.session.failed",
            level="ERROR",
            trace_id=trace_id,
            error=type(exc).__name__,
            ticket_hash=ticket_id,
        )
        return error_page(trace_id, reasons.REASON_SESSION_FAILED, 500)


def _mask_identity(value: str | None) -> str:
    """日志里对 CAS 用户名只保留首字符。"""
    if not value:
        return ""
    return f"{value[:1]}***"


def make_cas_login(runtime: Runtime):
    """返回捕获了 runtime 的路由函数（便于测试替换 settings/available）。"""

    async def cas_login(request: Request) -> RedirectResponse | HTMLResponse:
        # kill switch：配置错误/依赖缺失/补丁失败时只禁用 CAS，不拖垮 app。
        if not runtime.available:
            trace_id = new_trace_id()
            runtime.logger.event(
                "cas.disabled",
                level="WARNING",
                trace_id=trace_id,
                client_ip=client_ip(request),
                errors=list(runtime.settings.errors)
                + list(runtime.missing_dependencies),
            )
            return error_page(trace_id, reasons.REASON_CAS_DISABLED, 503)

        ticket = (request.query_params.get("ticket") or "").strip()
        if not ticket:
            purpose = request_purpose(request)
            if is_prefetch(purpose):
                # 预取不是用户真的在登录：不创建 state/trace，也不跳 CAS。
                runtime.logger.event(
                    "cas.start.prefetch_ignored",
                    purpose=purpose,
                    client_ip=client_ip(request),
                )
                return Response(status_code=204)
            return _start_login(runtime, request)
        return await _handle_callback(runtime, request, ticket)

    return cas_login


__all__ = ["client_ip", "make_cas_login", "secure_request"]
