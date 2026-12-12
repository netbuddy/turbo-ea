"""跨模块共享的小型不可变值对象。

所有对象都不依赖数据库/FastAPI，便于纯单元测试。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CasValidation:
    """一次 CAS-2 ``serviceValidate`` 的结果。

    - ``success=True``：CAS 返回 ``authenticationSuccess``；
    - ``success=False``：CAS 明确返回 ``authenticationFailure``；
    - 响应格式错误时由 ``CasParseError`` 抛出，不伪装成“校验失败”。
    """

    success: bool
    user: str | None = None
    attributes: dict[str, list[str]] = field(default_factory=dict)
    code: str | None = None
    message: str | None = None
    raw: str | None = None


@dataclass(frozen=True)
class CasIdentity:
    """CAS 验证过的身份，用来匹配一个已有的 Turbo EA 本地账号。

    ``email`` 已经小写并校验过域名，是本地账号的匹配键；
    ``attributes`` 保留原始属性名/值，只用于排障和审计上下文。
    """

    login_account: str
    email: str
    display_name: str
    attributes: dict[str, list[str]]
