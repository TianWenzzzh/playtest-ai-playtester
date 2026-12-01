"""魔搭创空间入口。

平台两条硬规矩写在这里，别处不重复：
  · 服务必须监听 0.0.0.0:7860（创空间的路由前提）；
  · 后端不得占用 Authorization / X-modelscope-* / X-studio-* 请求头。
"""
from __future__ import annotations

import os
import sys

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from gradio import mount_gradio_app
from starlette.middleware import Middleware

from playtest.health import health_payload
from playtest.ui import (
    GAMES_DIR,
    WORK,
    ZIP_LIMIT,
    _CSS,
    _MOBILE_HEAD,
    _WORKBENCH_CSS,
    _DownloadGuard,
    _theme,
    build,
)


def resolve_server_name(server_name: str | None = None) -> str:
    if sys.platform != "linux":
        server_name = server_name or "127.0.0.1"
        if server_name not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("公开上传试玩需要 Linux 网络隔离；当前系统只能绑定回环地址。")
        return server_name
    return server_name or "0.0.0.0"


def create_app(server_name: str | None = None, server_port: int = 7860) -> FastAPI:
    server_name = resolve_server_name(server_name)
    os.environ.setdefault("GRADIO_TEMP_DIR", str(WORK / "incoming"))
    roots = (GAMES_DIR, WORK / "packs", WORK / "exports", WORK / "frames")
    application = FastAPI()

    @application.get("/healthz")
    def healthz():
        return JSONResponse(health_payload())

    return mount_gradio_app(
        application,
        build(),
        path="/",
        server_name=server_name,
        server_port=server_port,
        max_file_size=ZIP_LIMIT,
        theme=_theme(),
        css=_CSS + _WORKBENCH_CSS,
        head=_MOBILE_HEAD,
        allowed_paths=[str(path) for path in roots],
        app_kwargs={"middleware": [Middleware(_DownloadGuard, roots=roots)]},
    )


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=resolve_server_name(), port=7860)
