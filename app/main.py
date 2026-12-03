"""FastAPI 应用：API + Next.js 静态导出产物，单进程 127.0.0.1:8799。

前端构建产物在 `frontend/out/`（`npm run build` 生成），mount 在所有 `/api`
路由注册之后，因此 API 优先；产物不存在时 `/` 返回 503，提示先构建。
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .api import (
    routes_browse,
    routes_drafts,
    routes_engage,
    routes_growth,
    routes_health,
    routes_publish,
    routes_distribute,
    routes_quality,
    routes_settings,
    routes_watch,
)
from .core.config import PROJECT_ROOT, settings
from .core.db import engine, init_db
from .core.logging import get_logger
from .scheduler import shutdown as stop_scheduler
from .scheduler import start as start_scheduler
from .services import distribution_queue

log = get_logger("main")

FRONTEND_OUT = PROJECT_ROOT / "frontend" / "out"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    log.info(
        "启动 %s %s | dry_run=%s | publish_mode=%s | database=%s | scheduler=%s | ui=%s",
        settings.app_name,
        settings.version,
        settings.dry_run,
        settings.publish_mode,
        engine.url.render_as_string(hide_password=True),
        "on" if settings.scheduler else "off",
        "frontend/out" if (FRONTEND_OUT / "index.html").exists() else "未构建",
    )
    if settings.scheduler:
        start_scheduler()
    distribution_queue.start()
    if not settings.opencli_profile.strip():
        log.warning(
            "STUDIO_OPENCLI_PROFILE 未设置：本机有多个浏览器 profile 在线时必须设置它，"
            "否则 opencli 返回 BROWSER_CONNECT（退出码 69），采集与发布都会失败"
        )
    log.info(
        "发布门：dry_run=%s publish_username=%s live_publishing=%s auto_approve=%s",
        settings.dry_run,
        settings.publish_username or "(未设置)",
        settings.live_publishing,
        settings.auto_approve,
    )
    yield
    distribution_queue.stop()
    stop_scheduler()


app = FastAPI(
    title="twitter-studio",
    version=settings.version,
    description="Twitter 采集 / 出稿 / 审核 / 发布 / 互动的本地单进程工具（opencli）",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.web_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(routes_health.router)
app.include_router(routes_browse.router)
app.include_router(routes_drafts.router)
app.include_router(routes_publish.router)
app.include_router(routes_quality.router)
app.include_router(routes_engage.router)
app.include_router(routes_growth.router)
app.include_router(routes_settings.router)
app.include_router(routes_watch.router)
app.include_router(routes_distribute.router)

# 分发素材的本地文件（media/distributed/...）；只读静态目录，先于前端 mount。
settings.media_dir.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")

# mount 必须最后：/api、/docs、/openapi.json 已先注册，不受影响。
if (FRONTEND_OUT / "index.html").exists():
    app.mount("/", StaticFiles(directory=FRONTEND_OUT, html=True), name="ui")
else:

    @app.get("/", include_in_schema=False)
    def frontend_missing() -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "前端未构建，先执行 make web-build"})
