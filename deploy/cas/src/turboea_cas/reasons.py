"""CAS 失败原因码（唯一来源）。

这些码同时出现在三处：JSONL 文件日志、审计记录的 details、错误页背后的
trace_id 查询结果。调用点不要临时拼字符串，统一从这里引用。

与 ``design/15-cas-logging-and-diagnostics.md`` 的“原因码”表保持同步。
"""

from __future__ import annotations

# 配置/开关
REASON_CONFIG_ERROR = "config_error"
REASON_CAS_DISABLED = "cas_disabled"

# 与 CAS-2 通信
REASON_CAS2_UNREACHABLE = "cas2_unreachable"
REASON_CAS2_TIMEOUT = "cas2_timeout"
REASON_CAS2_HTTP_ERROR = "cas2_http_error"

# CAS 协议层
REASON_INVALID_TICKET = "invalid_ticket"
REASON_INVALID_SERVICE = "invalid_service"
REASON_PARSE_ERROR = "parse_error"

# 身份/账号策略
REASON_NO_EMAIL = "no_email"
REASON_DOMAIN_REJECTED = "domain_rejected"
REASON_NO_ACCOUNT = "no_account"
REASON_INACTIVE = "inactive"
REASON_EXPIRED = "expired"

# 登录状态/流量控制
REASON_STATE_INVALID = "state_invalid"
REASON_RATE_LIMITED = "rate_limited"

# 会话
REASON_SESSION_FAILED = "session_failed"
REASON_NEXT_REJECTED = "next_rejected"
