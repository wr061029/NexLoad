"""FastAPI 应用装配。

职责只有四件事：初始化环境、装中间件、挂路由、管生命周期。
业务逻辑一律不写在这里。
"""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api import auth as auth_api
from app.api import bili as bili_api
from app.api import cloud as cloud_api
from app.api import deps
from app.api import files as files_api
from app.api import health as health_api
from app.api import overview as overview_api
from app.api import remote as remote_api
from app.api import settings_api
from app.api import tasks as tasks_api
from app.api import theme as theme_api
from app.api import ws as ws_api
from app.common import logging as logmod
from app.config import settings
from app.core import metrics
from app.core import settings_store as store
from app.core.scheduler import Scheduler
from app.core.task_manager import manager
from app.db import migrate
from app.db import session as dbsession
from app.engines import bili as bili_engine
from app.security import password as pw
from app.security import sessions
from app.web import routes as web_routes

log = logging.getLogger("nexload")

# 免认证路径。新增接口默认就是受保护的，只有列在这里的才公开。
PUBLIC_PATHS = {"/api/health", "/api/auth/login", "/api/auth/status"}


def ensure_password():
    """首次启动时造一个密码。

    优先用环境变量 NEXLOAD_PASSWORD；没设就随机生成并打印到日志。
    """
    if store.get("password_hash"):
        return None

    raw = (os.environ.get("NEXLOAD_PASSWORD") or "").strip()
    if raw:
        if len(raw) < pw.MIN_LENGTH:
            raise RuntimeError("NEXLOAD_PASSWORD 至少 %d 位" % pw.MIN_LENGTH)
        store.put("password_hash", pw.hash_password(raw))
        log.info("已使用环境变量里的密码初始化")
        return None

    generated = pw.generate_password()
    store.put("password_hash", pw.hash_password(generated))
    return generated


def create_app(start_scheduler=True):
    @asynccontextmanager
    async def lifespan(app):
        logmod.setup()

        # 只建连接；表结构交给 alembic，这样以后加字段不用手工改库
        dbsession.init_engine(create_schema=False)
        state = migrate.ensure_schema(dbsession.get_url())
        if state != "upgraded":
            log.info("数据库结构：%s", state)

        store.reset()

        generated = ensure_password()
        if generated:
            log.warning("=" * 64)
            log.warning("  初始密码: %s", generated)
            log.warning("  登录后请立刻修改；忘了就设 NEXLOAD_PASSWORD 重启")
            log.warning("=" * 64)

        sessions.purge_expired()

        scheduler = Scheduler(manager)
        manager.attach_scheduler(scheduler)

        recovered = manager.recover()
        if recovered:
            log.info("启动恢复：%d 个任务重新排队", recovered)

        if start_scheduler:
            scheduler.start()

        # 速度采样线程不在这里启动：它挂在 /api/overview 的第一次请求上
        # （见 overview.ensure_sampler）。没人看仪表盘就不该有后台线程，
        # 测试套件也不会因为几十次启停被拖慢。
        metrics.reset()

        app.state.scheduler = scheduler

        # B 站任务的音视频是两条流，合并硬依赖 ffmpeg。启动时查一次并说清楚：
        # 等用户添加了任务、下完 20MB 再报"没找到 ffmpeg"是最糟的时机。
        if bili_engine.find_ffmpeg() is None:
            log.warning("没找到 ffmpeg：B 站任务会在下载前直接失败（Docker 镜像已内置）")

        log.info("NexLoad %s 就绪", __version__)

        yield

        metrics.stop()
        scheduler.stop()
        manager.stop_bt()
        log.info("已停止")

    app = FastAPI(
        title="NexLoad",
        version=__version__,
        lifespan=lifespan,
        # 文档页默认是公开的，这里直接关掉，避免绕过认证看接口
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def guard(request, call_next):
        path = request.url.path
        ip = deps.client_ip(request)

        if not deps.ip_allowed(ip):
            return JSONResponse({"detail": "当前网络不允许访问"}, status_code=403)

        if path.startswith("/api") and path not in PUBLIC_PATHS:
            if not deps.is_authenticated(request):
                return JSONResponse({"detail": "未登录"}, status_code=401)

        return await call_next(request)

    app.include_router(health_api.router)
    app.include_router(auth_api.router)
    app.include_router(tasks_api.router)
    app.include_router(bili_api.router)
    app.include_router(settings_api.router)
    app.include_router(overview_api.router)
    app.include_router(files_api.router)
    app.include_router(cloud_api.router)
    app.include_router(remote_api.router)
    app.include_router(theme_api.router)
    app.include_router(ws_api.router)

    # 用户上传的主题图片。生产环境由 nginx 直接托管，这里是为了开发/无 nginx 时也能用。
    # 必须在 SPA 兜底路由之前挂载，否则 /uploads/x.png 会被 index.html 吞掉。
    #
    # 故意不在这里 mkdir：create_app() 在 import 时就会执行，如果在模块导入阶段
    # 建目录，跑测试（或任何只 import 不启动的场景）都会在用户真实的数据目录里
    # 留下空文件夹。目录由 theme.upload_dir() 在真正上传时创建。
    upload_root = Path(settings.data_dir) / "uploads"
    app.mount(
        "/uploads",
        StaticFiles(directory=str(upload_root), check_dir=False),
        name="uploads",
    )

    # 前端兜底必须最后挂：它的 catch-all 会匹配任何路径
    app.include_router(web_routes.router)

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=int(os.environ.get("NEXLOAD_PORT", "8388")),
        workers=1,          # 硬性要求：任务状态在内存 + SQLite 单写 + WebSocket 广播
        log_config=None,
    )
