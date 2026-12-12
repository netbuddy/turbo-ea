"""传给路由的进程级运行时对象。

把可变状态收进一个对象（而不是散落的模块全局变量），好处：
- ``boot.py`` 是唯一接线处；
- 测试可以替换 ``runtime.settings`` / ``runtime.available`` 而不重新 import；
- 路由函数由 ``make_cas_login(runtime)`` 闭包捕获，天然隔离。
"""

from __future__ import annotations

from dataclasses import dataclass

from turboea_cas.cas_log import CasLogger
from turboea_cas.config import CasSettings
from turboea_cas.state import RateLimiter, StateStore


@dataclass
class Runtime:
    settings: CasSettings
    logger: CasLogger
    state: StateStore
    rate_limiter: RateLimiter
    available: bool                       # 配置合法 + 必需依赖齐全 + 补丁成功
    missing_dependencies: tuple[str, ...] = ()
