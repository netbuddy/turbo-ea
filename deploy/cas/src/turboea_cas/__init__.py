"""Turbo EA 的 CAS 集成包（部署侧外挂，不修改官方源码）。

包内按职责拆分：
- config / models / reasons：配置、值对象、原因码；
- urls / parsing / identity / client：协议、解析、身份映射、CAS-2 调用；
- state / cookies / middleware / errors：登录状态、Cookie、配置响应改写、错误页；
- runtime / routes / login / boot：运行时对象、路由、本地账号匹配、接入官方 app；
- diagnostics / diagnostic_routes：只读日志检索与管理员诊断端点。

入口仍然是 ``src/cas_boot.py``，由 uvicorn 以 ``cas_boot:app`` 加载。
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
