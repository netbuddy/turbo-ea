"""uvicorn 入口：``uvicorn cas_boot:app``。

这是一个**薄模块**，只负责把 ``turboea_cas.boot.app`` 暴露给 uvicorn。
真正的接线、自检、cookie 补丁、中间件和路由注册都在
``turboea_cas/boot.py``，这样入口文件不承载业务逻辑。

容器内路径约定：
- ``/opt/cas`` 是只读挂载的部署目录；
- ``PYTHONPATH=/opt/cas/src``；
- ``app.main`` 由官方 backend 镜像提供。
"""

from turboea_cas.boot import app

__all__ = ["app"]
