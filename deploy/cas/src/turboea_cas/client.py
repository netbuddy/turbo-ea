"""CAS-2 HTTP 客户端。

设计取舍：
- 每次登录只发一个请求，不维护长连接/会话；
- 超时、TLS 校验、CA bundle 都显式配置；
- 本模块不记录 ticket；调用方默认只写 ``ticket_hash``，
  只有 ``TURBO_EA_CAS_LOG_RAW=true`` 时才写入原始 ticket / CAS 响应。
"""

from __future__ import annotations

from urllib.parse import quote

from turboea_cas import reasons
from turboea_cas.config import CasSettings
from turboea_cas.models import CasValidation
from turboea_cas.parsing import CasParseError, parse_validate_response


class CasTransportError(Exception):
    """CAS-2 不可达/超时/HTTP 错误/响应过大/格式错误。"""

    def __init__(self, reason: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.status = status


class CasClient:
    """最小化的异步 CAS-2 客户端。"""

    def __init__(self, settings: CasSettings) -> None:
        self.settings = settings

    async def validate(self, ticket: str, service_url: str) -> CasValidation:
        """调用 ``serviceValidate``。

        ``service_url`` 必须与 CAS-1 登录时使用的 service 完全一致；否则
        CAS 会返回 ``INVALID_SERVICE``。
        """
        import httpx

        separator = "&" if "?" in self.settings.validate_url else "?"
        url = (
            f"{self.settings.validate_url}{separator}"
            f"format=json"
            f"&service={quote(service_url, safe='')}"
            f"&ticket={quote(ticket, safe='')}"
        )
        try:
            async with httpx.AsyncClient(
                timeout=self.settings.timeout,
                verify=self.settings.ca_bundle or True,
            ) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise CasTransportError(
                reasons.REASON_CAS2_TIMEOUT, "CAS-2 timed out"
            ) from exc
        except httpx.RequestError as exc:
            # 网络/DNS/连接拒绝；不要把 ticket 拼进异常消息。
            raise CasTransportError(
                reasons.REASON_CAS2_UNREACHABLE, f"CAS-2 unreachable: {exc}"
            ) from exc

        if response.status_code >= 400:
            raise CasTransportError(
                reasons.REASON_CAS2_HTTP_ERROR,
                f"CAS-2 returned HTTP {response.status_code}",
                status=response.status_code,
            )
        # 防御异常大的响应，避免解析器/内存被拖垮。
        if len(response.content) > 1_000_000:
            raise CasTransportError(
                reasons.REASON_PARSE_ERROR, "CAS-2 response is too large"
            )
        try:
            return parse_validate_response(response.text)
        except CasParseError as exc:
            raise CasTransportError(reasons.REASON_PARSE_ERROR, str(exc)) from exc
