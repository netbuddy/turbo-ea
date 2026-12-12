"""短时服务端状态与按 IP 限流。

wrapper 运行在单个 backend 进程里（官方镜像只有一个 uvicorn worker），
因此内存字典足够。进程重启会丢掉未完成的登录尝试，用户重新走一次即可。
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass


@dataclass
class StateEntry:
    """一次 CAS 登录尝试在服务端的记录。

    保存 ``service_url`` 是为了在回调时用**完全相同的 service** 去 CAS-2
    校验；``next_path`` 是登录成功后要跳回的前端路径。
    """

    service_url: str
    next_path: str
    trace_id: str
    expires_at: float


class StateStore:
    """一次性 state：取出即删除，过期即失效。"""

    def __init__(self) -> None:
        self._items: dict[str, StateEntry] = {}

    def put(self, state: str, entry: StateEntry) -> None:
        # 顺手清理过期项，避免长期运行时字典无限增长。
        now = time.time()
        for key in [key for key, value in self._items.items() if value.expires_at <= now]:
            self._items.pop(key, None)
        self._items[state] = entry

    def peek(self, state: str) -> StateEntry | None:
        """查看但不消费；不存在或已过期返回 None。"""
        entry = self._items.get(state)
        if entry is None or entry.expires_at <= time.time():
            self._items.pop(state, None)
            return None
        return entry

    def take(self, state: str) -> StateEntry | None:
        """取出并删除；不存在或已过期返回 None（防重放）。"""
        entry = self._items.pop(state, None)
        if entry is None or entry.expires_at <= time.time():
            return None
        return entry


class RateLimiter:
    """固定 60 秒窗口的按 IP 限流器。

    key 使用真实客户端 IP（调用方优先取 ``X-Real-IP``），避免把 edge 的
    地址当成所有用户的地址。``limit=0`` 表示关闭限流。
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        if self.limit <= 0:
            return True
        now = time.monotonic()
        bucket = self._buckets.setdefault(key, deque())
        while bucket and now - bucket[0] >= 60:
            bucket.popleft()
        if len(bucket) >= self.limit:
            return False
        bucket.append(now)
        # 防止被大量伪造 IP 撑爆内存；只清理已经静默超过 60 秒的桶。
        if len(self._buckets) > 10_000:
            cutoff = now - 60
            for stale in [
                item
                for item, stamps in self._buckets.items()
                if not stamps or stamps[-1] < cutoff
            ]:
                self._buckets.pop(stale, None)
        return True
