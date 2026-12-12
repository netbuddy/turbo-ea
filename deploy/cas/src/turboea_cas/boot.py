"""把 wrapper 接入官方 app。

这是唯一 import ``app.main`` 的模块。职责：
1. 加载官方 FastAPI app（生命周期、路由、RBAC 全部保留）；
2. 读取配置并做依赖自检；
3. 安装 cookie marker 补丁；
4. 挂上 ``/api/v1/auth/sso/config`` 响应改写中间件；
5. 注册 ``GET /api/v1/auth/cas``；
6. 注册只读诊断端点（``/api/v1/auth/cas/diagnostics``）；
7. 配置错误时只禁用 CAS，不让 backend 整体启动失败。
"""

from __future__ import annotations

from urllib.parse import urlsplit

from app.main import app as official_app

from turboea_cas.cas_log import CasLogger
from turboea_cas.config import CasSettings, load_settings
from turboea_cas.cookies import install_cookie_marker
from turboea_cas.diagnostic_routes import make_diagnostics_router
from turboea_cas.middleware import (
    CasRequiredHealthMiddleware,
    LogoutLogMiddleware,
    SsoConfigMiddleware,
)
from turboea_cas.routes import make_cas_login
from turboea_cas.runtime import Runtime
from turboea_cas.state import RateLimiter, StateStore
from turboea_cas.urls import CAS_ROUTE


def _dependency_check() -> list[str]:
    """检查 wrapper 依赖的官方内部函数。

    账号由管理员在 Turbo EA 本地创建，CAS 只做身份验证，因此不再依赖
    ``_provision_federated_user``、``_federated_user_exists``、角色映射或
    ``_default_role_key``。缺失任一必需函数 → 禁用 CAS，保留本地登录。
    """
    from app.api.v1 import auth as auth_mod

    required = (
        "_set_auth_cookie",
        "_clear_auth_cookie",
        "_issue_session",
        "_session_block",
    )
    return [name for name in required if not hasattr(auth_mod, name)]


# ---------------------------------------------------------------------------
# 1. 配置与自检
# ---------------------------------------------------------------------------
settings: CasSettings = load_settings()
logger = CasLogger(settings)
missing_dependencies = _dependency_check()
available = settings.ready and not missing_dependencies

if missing_dependencies:
    logger.event(
        "cas.boot.dependencies_missing",
        level="ERROR",
        missing=missing_dependencies,
    )
if settings.errors:
    logger.event("cas.config.invalid", level="ERROR", errors=list(settings.errors))

# 2. cookie marker 补丁：所有官方登录路径都会经过 _set_auth_cookie。
if not install_cookie_marker():
    available = False
    logger.event(
        "cas.boot.cookie_patch_failed",
        level="ERROR",
        message="auth cookie helpers are missing; CAS disabled",
    )

# 3. 运行时对象：路由通过闭包拿到它，测试也可直接替换字段。
runtime = Runtime(
    settings=settings,
    logger=logger,
    state=StateStore(),
    rate_limiter=RateLimiter(settings.rate_limit),
    available=available,
    missing_dependencies=tuple(missing_dependencies),
)

# 启动日志只记录 host/path 摘要，不记录任何 ticket/secret。
logger.event(
    "cas.config.loaded",
    enabled=settings.enabled,
    available=runtime.available,
    account_model="local",
    login_host=urlsplit(settings.login_url).netloc if settings.login_url else "",
    validate_host=urlsplit(settings.validate_url).netloc
    if settings.validate_url
    else "",
    service_url=settings.service_url,
    service_host=urlsplit(settings.service_url).netloc if settings.service_url else "",
    service_path=urlsplit(settings.service_url).path if settings.service_url else "",
    log_raw=settings.log_raw,
    required=settings.required,
    errors=list(settings.errors),
)

# 4. 登出日志：官方 /auth/logout 已经有 audit_log；这里补一条 cas.logout，
#    用登录时留下的 cas_login_trace Cookie 关联，并在响应里删除它。
official_app.add_middleware(LogoutLogMiddleware, logger=runtime.logger)

# 只有 CAS 可用且配置了登出地址时才改写 sso/config；否则完全不碰官方响应。
if runtime.available and settings.logout_url:
    official_app.add_middleware(SsoConfigMiddleware, logout_url=settings.logout_url)

# 生产门禁：TURBO_EA_CAS_REQUIRED=true 且 CAS 已启用但不可用时，官方
# /api/health 返回 503，容器标记 unhealthy。必须在 CAS 不可用时也安装，
# 因此不放在上面的 available 条件里。
official_app.add_middleware(CasRequiredHealthMiddleware, runtime=runtime)

# 5. 注册唯一的 CAS 回调路由。include_in_schema=False：这是部署级路由，
#    不进入产品 OpenAPI。路径固定为 /api/v1/auth/cas/login.html；文件型 URL
#    兼容要求扩展名的网关。service URL 由 origin + 该固定路径派生，不单独配置。
if not any(getattr(route, "path", "") == CAS_ROUTE for route in official_app.routes):
    official_app.add_api_route(
        CAS_ROUTE,
        make_cas_login(runtime),
        methods=["GET"],
        include_in_schema=False,
        name="cas_login",
        response_model=None,
    )

# 6. 诊断端点：CAS 被禁用时也要可用，所以不受 runtime.available 限制。
#    权限在路由内部通过 require_permission("admin.events") 校验。
official_app.include_router(make_diagnostics_router(runtime))

app = official_app
