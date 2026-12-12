"""JSONL 文件日志，按天轮转。

每个事件一行 JSON，字段固定以 ``ts``/``level``/``logger``/``event`` 开头，
后接调用方传入的字段。调用方负责对常规字段做掩码；本模块只做换行
清理和长度截断，防止恶意显示名伪造日志行。``TURBO_EA_CAS_LOG_RAW=true`` 时，
调用方会额外写入原始 ticket / CAS 响应，日志因此是敏感数据，只能由
``admin.events`` 或诊断 token 读取。

日志位置：``/app/data/logs/cas/cas.log``（backend_data 卷）。
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from turboea_cas.config import CasSettings


class CasLogger:
    """CAS 专用 logger；文件写入失败时退化为 stderr，不影响 backend。"""

    LOGGER_NAME = "turboea.cas"

    def __init__(
        self,
        settings: CasSettings,
        *,
        stdout: bool = True,
        backup_days: int = 30,
    ) -> None:
        self.settings = settings
        self.stdout = stdout
        self.backup_days = backup_days
        self.logger = logging.getLogger(self.LOGGER_NAME)
        self.logger.setLevel(getattr(logging, settings.log_level, logging.INFO))
        # 不向 root logger 传播，避免官方 app 的日志格式重复输出。
        self.logger.propagate = False
        if not any(
            getattr(handler, "_turboea_cas_handler", False)
            for handler in self.logger.handlers
        ):
            self._install_handlers()

    def _install_handlers(self) -> None:
        formatter = logging.Formatter("%(message)s")
        try:
            Path(self.settings.log_dir).mkdir(parents=True, exist_ok=True)
            file_handler = logging.handlers.TimedRotatingFileHandler(
                os.path.join(self.settings.log_dir, "cas.log"),
                when="midnight",
                backupCount=self.backup_days,
                encoding="utf-8",
                delay=True,
            )
            file_handler.setFormatter(formatter)
            file_handler._turboea_cas_handler = True  # type: ignore[attr-defined]
            self.logger.addHandler(file_handler)
        except OSError as exc:
            # 只读/权限错误的卷不能让整个 backend 起不来。
            print(f"turboea.cas: file logging disabled: {exc}", file=sys.stderr)
        if self.stdout:
            stream = logging.StreamHandler(sys.stdout)
            stream.setFormatter(formatter)
            stream._turboea_cas_handler = True  # type: ignore[attr-defined]
            self.logger.addHandler(stream)

    @staticmethod
    def _clean(value: Any) -> Any:
        """清理控制字符并限制单字段长度，避免日志注入/爆行。"""
        if isinstance(value, str):
            return value.replace("\r", " ").replace("\n", " ")[:2000]
        if isinstance(value, (int, float, bool)) or value is None:
            return value
        if isinstance(value, (list, tuple)):
            return [CasLogger._clean(item) for item in value]
        if isinstance(value, dict):
            return {str(key): CasLogger._clean(item) for key, item in value.items()}
        return str(value)[:2000]

    def event(self, event: str, level: str = "INFO", **fields: Any) -> None:
        """写一条结构化事件；``event`` 用点号命名，例如 ``cas.validate.ok``。"""
        record = {
            "ts": datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": level,
            "logger": "turboea.cas",
            "event": event,
        }
        record.update({key: self._clean(value) for key, value in fields.items()})
        self.logger.log(
            getattr(logging, level, logging.INFO),
            json.dumps(record, ensure_ascii=False, separators=(",", ":")),
        )


def ticket_hash(ticket: str) -> str:
    """默认只以短哈希形式进日志；raw 模式由调用方另写原始 ticket。"""
    return sha256(ticket.encode("utf-8", "replace")).hexdigest()[:16]


def new_trace_id() -> str:
    """一次登录尝试的参考号，显示在错误页并写入日志。"""
    return f"C-{os.urandom(8).hex()}"


def mask_email(email: str) -> str:
    """日志里只保留邮箱首字母和域名。"""
    local, separator, domain = email.partition("@")
    if not separator:
        return "***"
    return f"{local[:1]}***@{domain}"


def mask_value(value: str | None) -> str:
    """非空值一律显示为 ``***``。"""
    return "***" if value else ""
