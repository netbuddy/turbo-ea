"""CAS 校验成功后的本地账号匹配和会话签发。

账号模型：**所有用户都是 Turbo EA 本地账号**，由管理员在 Users 页面创建。
CAS 只验证身份，不创建账号、不写 ``sso_subject_id``、不映射角色。

顺序（安全关键）：

1. CAS 属性 → 规范化邮箱（域名白名单）；
2. 按邮箱查 ``users``；找不到 → 不建号，回默认登录页；
3. ``_session_block`` 必须在成功审计和发 JWT 之前拒绝停用/过期账号；
4. 更新 ``last_login`` + 成功审计，一起 commit；
5. ``_issue_session`` 发 Turbo EA 自己的 JWT，302 回原页面。

数据库操作都在 CAS-2 网络调用完成之后，使用短会话。
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import auth as auth_mod
from app.models.user import User
from app.services import audit_log

from turboea_cas import reasons
from turboea_cas.cas_log import mask_email
from turboea_cas.cookies import (
    clear_cas_cookies,
    set_login_trace_cookie,
    set_login_user_cookie,
)
from turboea_cas.errors import error_page
from turboea_cas.identity import CasIdentityError, identity_from_attributes
from turboea_cas.models import CasValidation
from turboea_cas.runtime import Runtime
from turboea_cas.state import StateEntry
from turboea_cas.urls import validate_next


async def _record_failure(
    db: AsyncSession,
    *,
    actor: User | None,
    subject_email: str | None,
    reason: str,
    trace_id: str,
) -> None:
    """写一条 ``auth.sso.failed`` 审计并提交。"""
    await audit_log.record(
        db,
        action="auth.sso.failed",
        category="auth",
        outcome="failure",
        actor=actor,
        subject_email=subject_email,
        details={
            "reason": reason,
            "context": {"provider": "cas", "trace_id": trace_id},
        },
    )
    await db.commit()


async def _reject(
    runtime: Runtime,
    request: Request,
    db: AsyncSession,
    *,
    reason: str,
    trace_id: str,
    status_code: int,
    subject_email: str | None = None,
    actor: User | None = None,
    log_event: str,
    secure: bool,
) -> HTMLResponse:
    """记录失败、清掉 CAS 短时 Cookie，返回可读错误页。"""
    runtime.logger.event(
        log_event,
        level="WARNING",
        trace_id=trace_id,
        reason=reason,
        user=mask_email(subject_email) if subject_email else "",
    )
    await _record_failure(
        db,
        actor=actor,
        subject_email=subject_email,
        reason=reason,
        trace_id=trace_id,
    )
    response = error_page(trace_id, reason, status_code)
    clear_cas_cookies(response, secure=secure)
    return response


async def finish_login(
    runtime: Runtime,
    request: Request,
    db: AsyncSession,
    *,
    entry: StateEntry,
    validation: CasValidation,
    trace_id: str,
    ticket_id: str,
    secure: bool,
) -> RedirectResponse | HTMLResponse:
    """CAS 校验成功后，用邮箱匹配本地账号并签发会话。"""
    # 1. 身份映射：邮箱必填，且必须过域名白名单。
    try:
        identity = identity_from_attributes(runtime.settings, validation.attributes)
    except CasIdentityError as exc:
        return await _reject(
            runtime,
            request,
            db,
            reason=exc.reason,
            trace_id=trace_id,
            status_code=403,
            log_event="cas.identity.rejected",
            secure=secure,
        )

    # 2. 只匹配管理员已经创建好的本地账号。大小写不敏感，因为注册路径
    #    可能保留了邮箱 local part 的原始大小写；管理员创建路径会转小写。
    user = await db.scalar(select(User).where(func.lower(User.email) == identity.email))

    # 3. 没有本地账号：绝不自动建号，回到默认登录页。
    if user is None:
        runtime.logger.event(
            "cas.account.missing",
            level="WARNING",
            trace_id=trace_id,
            user=mask_email(identity.email),
            ticket_hash=ticket_id,
        )
        await _record_failure(
            db,
            actor=None,
            subject_email=identity.email,
            reason=reasons.REASON_NO_ACCOUNT,
            trace_id=trace_id,
        )
        response = RedirectResponse("/login", 302)
        clear_cas_cookies(response, secure=secure)
        return response

    # 4. 停用/过期：必须在成功审计和发 JWT 之前拒绝（F4）。
    blocked = auth_mod._session_block(user)
    if blocked is not None:
        return await _reject(
            runtime,
            request,
            db,
            reason=blocked[0],
            trace_id=trace_id,
            status_code=403,
            subject_email=identity.email,
            actor=user,
            log_event="cas.account.blocked",
            secure=secure,
        )

    # 5. 登录时间 + 成功审计一起提交；不修改 role、auth_provider 或 subject。
    user.last_login = datetime.now(timezone.utc)
    await audit_log.record(
        db,
        action="auth.sso.succeeded",
        category="auth",
        actor=user,
        context={
            "provider": "cas",
            "account": "local",
            "trace_id": trace_id,
        },
    )
    await db.commit()

    runtime.logger.event(
        "cas.account.matched",
        trace_id=trace_id,
        user=mask_email(identity.email),
        role=user.role,
        ticket_hash=ticket_id,
    )

    # 6. 签发 Turbo EA 自己的 JWT；cookie 补丁同时设置 marker。
    response = RedirectResponse(validate_next(entry.next_path), 302)
    try:
        auth_mod._issue_session(request, response, user)
        set_login_trace_cookie(response, trace_id, secure=secure)
        set_login_user_cookie(response, mask_email(identity.email), secure=secure)
    except HTTPException as exc:
        runtime.logger.event(
            "cas.session.failed",
            level="ERROR",
            trace_id=trace_id,
            status=exc.status_code,
            ticket_hash=ticket_id,
        )
        return error_page(trace_id, reasons.REASON_SESSION_FAILED, exc.status_code)
    clear_cas_cookies(response, secure=secure)
    runtime.logger.event(
        "cas.session.issued",
        trace_id=trace_id,
        user=mask_email(identity.email),
        role=user.role,
        ticket_hash=ticket_id,
    )
    return response
