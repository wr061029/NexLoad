"""pytest 公共 fixture。pytest 会自动加载本文件，不需要 import。"""

import pytest

from fake_server import FakeServer
from app.engines import source


@pytest.fixture(autouse=True)
def clean_source_health():
    """每个测试前后清空源健康缓存。

    否则一个测试里"直连失败"留下的冷却，会让后面的测试全部跳过直连。
    """
    source.reset_health()
    yield
    source.reset_health()


@pytest.fixture
def server_factory():
    """server_factory(payload, mode, etag, delay) -> 已启动的 FakeServer。"""
    started = []

    def make(payload, mode="range", etag='"v1"', disposition="", delay=0.0):
        srv = FakeServer(payload, mode=mode, etag=etag,
                         disposition=disposition, delay=delay).start()
        started.append(srv)
        return srv

    yield make

    for srv in started:
        srv.stop()


@pytest.fixture
def client(tmp_path):
    """带独立数据库 + 已设好密码的 TestClient。

    访问模式设成 any，这样测试客户端不必伪装成内网 IP。
    """
    from fastapi.testclient import TestClient

    from app.api import deps
    from app.config import settings as cfg
    from app.core import registry
    from app.core import settings_store as store
    from app.db import session as dbsession
    from app.main import create_app
    from app.security import password as pw
    from app.security import sessions

    dbsession.init_engine(str(tmp_path / "test.db"))

    # 把配置里的真实目录也指到 tmp：
    # 主题图片的上传目录读的是 cfg.data_dir，不改的话测试会把
    # 假图片写进用户真实的 data/uploads 里。
    cfg.data_dir = str(tmp_path / "data")
    cfg.download_dir = str(tmp_path / "downloads")

    store.reset()
    registry.clear()
    sessions.reset_cache()
    deps.reset_rate_limit()

    store.put("access_mode", "any")
    store.put("download_dir", str(tmp_path / "downloads"))
    store.put("password_hash", pw.hash_password("password123"))
    store.put("max_tasks_http", 2)
    store.put("max_tasks_bt", 1)
    store.put("threads", 4)
    # 测试里不碰网络：DHT 和公共 tracker 都关掉。
    # 用例要验的是本地做种端能不能连通，public tracker 只会带来
    # 20 次 announce 的等待和不确定性。
    store.put("bt_dht", False)
    store.put("bt_trackers", "")
    store.put("bt_port", 16891)
    store.put("bt_seed_after_finish", False)

    # 上一个用例可能留下 BT session（单例）。不关掉的话端口会冲突，
    # 而且它的 download_root 还停在旧目录上。
    from app.core.task_manager import manager as task_manager

    task_manager.stop_bt()

    # 任务 id 在每个临时库里都从 1 重新开始，而 manager 是进程级单例。
    # 不清掉上一个用例留下的"运行中"簿记，新任务会被误判成已在运行，
    # 永远停在 queued（单独跑没事、全量跑超时，就是这个问题）。
    task_manager.reset_runtime_state()

    application = create_app(start_scheduler=False)

    with TestClient(application) as http:
        yield http

    task_manager.stop_bt()
