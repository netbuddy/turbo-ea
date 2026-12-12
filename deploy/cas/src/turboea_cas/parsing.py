"""CAS-2 JSON 响应解析。

wrapper 始终向 CAS-2 请求 ``format=json``，因此这里只实现 JSON 结构
（XML 已在瘦身时删除，避免维护两套路径）。属性值可能是标量或数组，
统一归一化为 ``dict[str, list[str]]``；格式错误抛 ``CasParseError``。
"""

from __future__ import annotations

import json
from typing import Any

from turboea_cas.models import CasValidation


class CasParseError(ValueError):
    """CAS-2 响应既不是成功也不是已知失败（格式错误）。"""


def _as_values(value: Any) -> list[str]:
    """把任意属性值转成字符串列表。

    CAS 不同版本可能返回：
    - 标量：``"EMAIL": "a@b"``；
    - 数组：``"ROLE": ["admin", "user"]``；
    - 少数实现包一层对象：``{"#text": "a@b"}``。
    """
    if value is None:
        return []
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            result.extend(_as_values(item))
        return result
    if isinstance(value, dict):
        for key in ("#text", "value", "_"):
            if key in value:
                return _as_values(value[key])
        return []
    return [str(value)]


def _normalize_attributes(raw: Any) -> dict[str, list[str]]:
    """去掉空值，只保留有内容的属性。"""
    if not isinstance(raw, dict):
        return {}
    attributes: dict[str, list[str]] = {}
    for name, value in raw.items():
        values = [item for item in _as_values(value) if item.strip()]
        if values:
            attributes[str(name)] = values
    return attributes


def parse_validate_response(body: str) -> CasValidation:
    """解析 CAS-2 ``serviceValidate`` 的 JSON 响应。

    CAS 的标准结构是 ``serviceResponse.authenticationSuccess`` 或
    ``serviceResponse.authenticationFailure``；也兼容直接返回
    ``authenticationSuccess`` 的实现。
    """
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise CasParseError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise CasParseError("response is not an object")

    # 允许两种根结构：带 serviceResponse 包装，或直接是 authenticationSuccess。
    response = payload.get("serviceResponse", payload)
    if not isinstance(response, dict):
        raise CasParseError("serviceResponse is not an object")

    success = response.get("authenticationSuccess")
    if isinstance(success, dict):
        attributes = _normalize_attributes(
            success.get("attributes") or success.get("cas:attributes")
        )
        user = success.get("user")
        return CasValidation(
            success=True,
            user=str(user) if user is not None else None,
            attributes=attributes,
            raw=body,
        )

    failure = response.get("authenticationFailure")
    if isinstance(failure, dict):
        code = failure.get("code") or failure.get("errorCode")
        message = failure.get("description") or failure.get("message")
        return CasValidation(
            success=False,
            code=str(code) if code is not None else None,
            message=str(message) if message is not None else None,
            raw=body,
        )
    raise CasParseError("no authenticationSuccess or authenticationFailure")
