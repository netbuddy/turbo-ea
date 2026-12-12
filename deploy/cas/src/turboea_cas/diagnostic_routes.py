"""CAS 诊断 HTTP 端点（只读）。

浏览器流程：
- ``GET /diagnostics``：没有 token/管理员会话时显示 token 登录页；
  登录后显示摘要和查询表单。
- ``POST /diagnostics/login``：校验 ``TURBO_EA_CAS_DIAG_TOKEN``，设置
  HttpOnly 诊断 Cookie，303 回 ``/diagnostics``。
- ``GET /diagnostics/logout``：清除诊断 Cookie。

API 流程（JSON）：
- ``GET /diagnostics``（``Accept`` 不含 text/html，或 ``?format=json``）
- ``GET /diagnostics/logs``
- ``GET /diagnostics/trace`` / ``GET /diagnostics/trace/{trace_id}``
  （cas.log + 按 trace_id 合并的 audit_log；每条带 source）

认证二选一：Turbo EA 登录 + ``admin.events``，或请求头
``X-CAS-Diag-Token`` / 诊断 Cookie 匹配 ``TURBO_EA_CAS_DIAG_TOKEN``。
"""

from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.models.audit_log import AuditLogEntry
from app.services.permission_service import PermissionService

from turboea_cas.diagnostic_page import dashboard_page, login_page
from turboea_cas.diagnostics import (
    file_summaries,
    parse_since,
    read_logs,
    valid_trace_id,
)
from turboea_cas.runtime import Runtime

BASE = "/api/v1/auth/cas/diagnostics"
COOKIE_NAME = "cas_diag_token"
COOKIE_PATH = BASE
COOKIE_MAX_AGE = 3600
TRACE_LIMIT = 1000
NO_STORE = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _host(value: str | None) -> str:
    return urlsplit(value or "").netloc


def _port(value: str | None) -> int | None:
    try:
        return urlsplit(value or "").port
    except ValueError:
        return None


def _summary(runtime: Runtime) -> dict:
    settings = runtime.settings
    return {
        "ok": True,
        "enabled": settings.enabled,
        "required": settings.required,
        "ready": settings.ready,
        "available": runtime.available,
        "account_model": "local",
        "login_host": _host(settings.login_url),
        "login_port": _port(settings.login_url),
        "validate_host": _host(settings.validate_url),
        "validate_port": _port(settings.validate_url),
        "service_url": settings.service_url,
        "service_host": _host(settings.service_url),
        "service_path": urlsplit(settings.service_url).path,
        "log_dir": settings.log_dir,
        "log_raw": settings.log_raw,
        "log_files": file_summaries(settings.log_dir),
        "missing_dependencies": list(runtime.missing_dependencies),
        "config_errors": list(settings.errors),
    }


def _iso_z(value: datetime | None) -> str:
    """审计表的 ``created_at`` 统一成与 cas.log 相同的 UTC ``...Z`` 形式。"""
    if value is None:
        return ""
    return value.isoformat().replace("+00:00", "Z")


def _ts_key(entry: dict[str, Any]) -> datetime:
    """按真实时间排序；缺失/坏 ts 排在最前，避免整条 trace 500。"""
    value = entry.get("ts")
    if not isinstance(value, str) or not value:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _audit_entry(row: AuditLogEntry, trace_id: str) -> dict[str, Any]:
    """把一条 ``audit_log`` 行转成 trace 可读的事件。

    ``source`` 必须保留：它告诉 UI 这一行来自审计表，而不是 cas.log。
    """
    details = row.details if isinstance(row.details, dict) else {}
    context = details.get("context") if isinstance(details.get("context"), dict) else {}
    return {
        "ts": _iso_z(row.created_at),
        "level": "INFO" if row.outcome == "success" else "WARNING",
        "logger": "turbo_ea.audit",
        "event": row.action,
        "source": "audit_log",
        "trace_id": context.get("trace_id") or trace_id,
        "outcome": row.outcome,
        "user": row.subject_email or row.actor_email,
        "ip": row.ip,
        "details": details,
    }


async def _audit_entries(
    db: AsyncSession, trace_id: str, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    """按 ``details.context.trace_id`` 查审计行；失败时只返回错误名。

    诊断页不能因为审计查询失败就丢掉已经读到的 cas.log；调用方会把
    ``audit_error`` 展示出来，便于区分“没有审计行”和“审计查询失败”。
    """
    try:
        statement = (
            select(AuditLogEntry)
            .where(AuditLogEntry.details["context"]["trace_id"].astext == trace_id)
            .order_by(AuditLogEntry.created_at.asc())
            .limit(limit)
        )
        rows = (await db.scalars(statement)).all()
    except Exception as exc:  # noqa: BLE001 - diagnostics must degrade, not 500
        return [], type(exc).__name__
    return [_audit_entry(row, trace_id) for row in rows], None


def _wants_html(request: Request) -> bool:
    if request.query_params.get("format") == "json":
        return False
    return "text/html" in request.headers.get("accept", "").lower()


def _secure(request: Request) -> bool:
    return (
        request.headers.get("x-forwarded-proto") == "https"
        or request.url.scheme == "https"
    )


def _token_matches(runtime: Runtime, supplied: str | None) -> bool:
    expected = runtime.settings.diag_token
    return bool(expected and supplied and secrets.compare_digest(supplied, expected))


def _cookie_token(request: Request) -> str | None:
    return request.cookies.get(COOKIE_NAME)


async def _access_kind(
    runtime: Runtime, request: Request, db: AsyncSession
) -> str | None:
    """``"token"`` / ``"admin"``，未认证返回 None；非管理员抛 403。"""
    if _token_matches(runtime, request.headers.get("X-CAS-Diag-Token")):
        return "token"
    if _token_matches(runtime, _cookie_token(request)):
        return "token"
    try:
        user = await get_current_user(request, db)
    except HTTPException as exc:
        if exc.status_code == 401:
            return None
        raise
    await PermissionService.require_permission(db, user, "admin.events")
    return "admin"


def make_diagnostics_router(runtime: Runtime) -> APIRouter:
    router = APIRouter(prefix=BASE, include_in_schema=False)

    async def access(request: Request, db: AsyncSession = Depends(get_db)) -> None:
        if await _access_kind(runtime, request, db) is None:
            raise HTTPException(401, "Not authenticated")

    @router.get("")
    async def diagnostics_index(request: Request, db: AsyncSession = Depends(get_db)):
        kind = await _access_kind(runtime, request, db)
        if kind is None:
            if _wants_html(request):
                return login_page(token_configured=bool(runtime.settings.diag_token))
            raise HTTPException(401, "Not authenticated")
        if _wants_html(request):
            return dashboard_page(_summary(runtime))
        return JSONResponse(_summary(runtime), headers=NO_STORE)

    @router.get("/login")
    def diagnostics_login_form(request: Request):
        if _token_matches(runtime, _cookie_token(request)):
            return RedirectResponse(BASE, status_code=303)
        return login_page(token_configured=bool(runtime.settings.diag_token))

    @router.post("/login")
    async def diagnostics_login(request: Request):
        raw = (await request.body()).decode("utf-8", "replace")
        supplied = (parse_qs(raw).get("token") or [""])[0]
        if not runtime.settings.diag_token:
            return login_page("未配置 TURBO_EA_CAS_DIAG_TOKEN", token_configured=False)
        if not _token_matches(runtime, supplied):
            return login_page("诊断 token 不正确", token_configured=True)
        response = RedirectResponse(BASE, status_code=303)
        response.set_cookie(
            COOKIE_NAME,
            supplied,
            max_age=COOKIE_MAX_AGE,
            path=COOKIE_PATH,
            httponly=True,
            secure=_secure(request),
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/logout")
    def diagnostics_logout(request: Request):
        response = RedirectResponse(f"{BASE}/login", status_code=303)
        response.delete_cookie(
            COOKIE_NAME,
            path=COOKIE_PATH,
            httponly=True,
            secure=_secure(request),
            samesite="strict",
        )
        return response

    @router.get("/logs", dependencies=[Depends(access)])
    def diagnostics_logs(
        response: Response,
        trace_id: str | None = Query(None, max_length=80),
        level: str | None = Query(None, max_length=10),
        q: str | None = Query(None, max_length=200),
        since: str | None = Query(None, max_length=10),
        limit: int = Query(200, ge=1, le=1000),
    ) -> dict:
        response.headers.update(NO_STORE)
        if trace_id and not valid_trace_id(trace_id):
            raise HTTPException(400, "invalid trace_id")
        try:
            cutoff = parse_since(since)
            result = read_logs(
                runtime.settings.log_dir,
                trace_id=trace_id,
                level=level,
                q=q,
                since=cutoff,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, **result}

    async def _trace(trace_id: str, limit: int, db: AsyncSession) -> dict:
        if not valid_trace_id(trace_id):
            raise HTTPException(400, "invalid trace_id")
        result = read_logs(
            runtime.settings.log_dir,
            trace_id=trace_id,
            limit=limit,
            newest_first=False,
        )
        cas_entries = result["entries"]
        for entry in cas_entries:
            entry["source"] = "cas.log"

        audit_entries, audit_error = await _audit_entries(db, trace_id, limit)
        entries = sorted(
            [*cas_entries, *audit_entries],
            key=_ts_key,
        )
        truncated = bool(result["truncated"]) or len(entries) > limit
        entries = entries[:limit]
        payload = {
            "ok": True,
            "trace_id": trace_id,
            **result,
            "entries": entries,
            "sources": {
                "cas.log": sum(
                    1 for entry in entries if entry.get("source") == "cas.log"
                ),
                "audit_log": sum(
                    1 for entry in entries if entry.get("source") == "audit_log"
                ),
            },
            "truncated": truncated,
        }
        if audit_error is not None:
            payload["audit_error"] = audit_error
        return payload

    @router.get("/trace", dependencies=[Depends(access)])
    async def diagnostics_trace_query(
        response: Response,
        trace_id: str = Query(..., min_length=1, max_length=80),
        limit: int = Query(TRACE_LIMIT, ge=1, le=TRACE_LIMIT),
        db: AsyncSession = Depends(get_db),
    ) -> dict:
        response.headers.update(NO_STORE)
        return await _trace(trace_id, limit, db)

    @router.get("/trace/{trace_id}", dependencies=[Depends(access)])
    async def diagnostics_trace(
        response: Response,
        trace_id: str,
        limit: int = Query(TRACE_LIMIT, ge=1, le=TRACE_LIMIT),
        db: AsyncSession = Depends(get_db),
    ) -> dict:
        response.headers.update(NO_STORE)
        return await _trace(trace_id, limit, db)

    return router
