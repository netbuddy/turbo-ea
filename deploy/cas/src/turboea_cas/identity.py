"""把 CAS 属性映射成 Turbo EA 本地账号的匹配信息。

账号模型是 **全本地账号**：

- 管理员在 Turbo EA 的 Users 页面创建用户；
- CAS 只验证身份，不创建账号、不决定角色；
- 用 CAS 返回并校验过的企业邮箱匹配 ``users.email``。

因此这里只需要邮箱（匹配键）、登录名（日志/显示兜底）和显示名；没有
``sso_subject_id``、角色映射或 bootstrap 管理员。
"""

from __future__ import annotations

import re
from typing import Mapping, Sequence

from turboea_cas import reasons
from turboea_cas.config import CasSettings
from turboea_cas.models import CasIdentity

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class CasIdentityError(Exception):
    """身份映射被拒绝；``reason`` 是统一原因码。"""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


def pick_attribute(attributes: Mapping[str, Sequence[str]], name: str) -> str | None:
    """取属性的第一个非空值；先精确匹配，再大小写不敏感匹配。"""
    values = attributes.get(name)
    if not values:
        lowered = name.lower()
        for key, candidate in attributes.items():
            if key.lower() == lowered:
                values = candidate
                break
    if not values:
        return None
    for value in values:
        text = str(value).strip()
        if text:
            return text
    return None


def normalize_email(value: str | None) -> str | None:
    """去空格、转小写并做基本格式/长度校验；不合法返回 None。"""
    if not value:
        return None
    email = value.strip().lower()
    if len(email) > 320 or not _EMAIL_RE.match(email):
        return None
    return email


def email_domain_allowed(email: str, allowed_domains: Sequence[str]) -> bool:
    """按精确域名匹配白名单；白名单为空时配置阶段已经拒绝启动 CAS。"""
    domain = email.rsplit("@", 1)[-1].lower()
    return domain in {item.lower() for item in allowed_domains}


def identity_from_attributes(
    settings: CasSettings, attributes: Mapping[str, Sequence[str]]
) -> CasIdentity:
    """把 CAS 属性映射成身份；拒绝时抛 ``CasIdentityError``。

    邮箱是唯一的本地账号匹配键，所以先要求邮箱，再检查域名。登录名和
    显示名都允许用邮箱兜底，不阻塞登录。
    """
    email = normalize_email(pick_attribute(attributes, settings.email_attribute))
    if email is None:
        raise CasIdentityError(
            reasons.REASON_NO_EMAIL,
            f"CAS did not return a usable {settings.email_attribute}",
        )
    if not email_domain_allowed(email, settings.allowed_domains):
        raise CasIdentityError(
            reasons.REASON_DOMAIN_REJECTED,
            f"email domain is not allowed: {email.rsplit('@', 1)[-1]}",
        )

    return CasIdentity(
        login_account=(
            pick_attribute(attributes, settings.login_attribute) or email
        ),
        email=email,
        display_name=(
            pick_attribute(attributes, settings.name_attribute)
            or email.split("@", 1)[0]
        ),
        attributes=dict(attributes),
    )
