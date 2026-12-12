"""CAS 诊断日志的只读读取与过滤。

这里只做文件/JSONL 处理，不依赖 FastAPI；HTTP 路由在
``diagnostic_routes.py``，权限检查和响应格式在那一层。

安全边界：
- 只能读 ``TURBO_EA_CAS_LOG_DIR`` 下的 ``cas.log*``；
- 返回的是 wrapper 已经脱敏的 JSONL，不读取原始 HTTP/ticket；
- 查询参数只做字符串/时间过滤，不执行正则或 SQL。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

LEVELS = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
    "CRITICAL": 50,
}
TRACE_RE = re.compile(r"^C-[0-9a-f]{8,64}$")
SINCE_RE = re.compile(r"^(\d+)([mhd])$")
MAX_SCAN_BYTES = 8 * 1024 * 1024


def valid_trace_id(value: str) -> bool:
    return bool(TRACE_RE.fullmatch(value))


def parse_since(value: str | None) -> datetime | None:
    """把 ``15m`` / ``2h`` / ``7d`` 转成 UTC 截止时间；空值返回 None。"""
    if not value:
        return None
    match = SINCE_RE.fullmatch(value.strip().lower())
    if match is None:
        raise ValueError("since must look like 15m, 2h or 7d")
    amount = int(match.group(1))
    unit = match.group(2)
    delta = {
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
    }[unit]
    return datetime.now(timezone.utc) - delta


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _log_files(log_dir: str) -> list[Path]:
    directory = Path(log_dir)
    if not directory.is_dir():
        return []
    files = [
        path
        for path in directory.iterdir()
        if path.is_file()
        and (path.name == "cas.log" or path.name.startswith("cas.log."))
    ]
    return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)


def file_summaries(log_dir: str) -> list[dict[str, Any]]:
    """日志文件清单，供 summary 和 logs 响应使用。"""
    result: list[dict[str, Any]] = []
    for path in _log_files(log_dir):
        stat = path.stat()
        result.append(
            {
                "name": path.name,
                "size": stat.st_size,
                "modified": datetime.fromtimestamp(
                    stat.st_mtime, tz=timezone.utc
                ).isoformat(),
            }
        )
    return result


def read_logs(
    log_dir: str,
    *,
    trace_id: str | None = None,
    level: str | None = None,
    q: str | None = None,
    since: datetime | None = None,
    limit: int = 200,
    newest_first: bool = True,
    max_scan_bytes: int = MAX_SCAN_BYTES,
) -> dict[str, Any]:
    """读取并过滤 ``cas.log*``，返回 JSON 友好的结果。

    ``level`` 是**最低级别**：``WARNING`` 会包含 WARNING/ERROR/CRITICAL。
    坏行（非 JSON 对象）直接跳过，不能让一行脏数据毁掉整个诊断页。
    """
    if level and level.upper() not in LEVELS:
        raise ValueError("level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
    minimum = LEVELS[level.upper()] if level else 0
    needle = (q or "").strip().lower()
    files = _log_files(log_dir)
    summaries = file_summaries(log_dir)
    entries: list[dict[str, Any]] = []
    scanned_lines = 0
    scanned_bytes = 0
    truncated = False

    for path in files:
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if scanned_bytes + size > max_scan_bytes:
            truncated = True
            break
        scanned_bytes += size
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for raw in handle:
                    scanned_lines += 1
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        entry = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    if trace_id and entry.get("trace_id") != trace_id:
                        continue
                    if minimum and LEVELS.get(str(entry.get("level", "")).upper(), 0) < minimum:
                        continue
                    if since is not None:
                        ts = _timestamp(entry.get("ts"))
                        if ts is None or ts < since:
                            continue
                    if needle and needle not in raw.lower():
                        continue
                    entries.append(entry)
        except OSError:
            continue

    entries.sort(
        key=lambda entry: _timestamp(entry.get("ts"))
        or datetime.min.replace(tzinfo=timezone.utc),
        reverse=newest_first,
    )
    if len(entries) > limit:
        entries = entries[:limit]
        truncated = True

    return {
        "files": summaries,
        "scanned_files": len(files),
        "scanned_lines": scanned_lines,
        "truncated": truncated,
        "entries": entries,
    }
