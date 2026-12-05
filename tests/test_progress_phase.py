"""WebSocket 进度快照里 `phase` 字段的逻辑。

`phase` 只用来区分"HTTP 还在探测"和"真的在下载"。
BT 任务没有探测阶段，如果把它也算成 probing，一个正在飞速下载的种子
在界面上会一直显示「探测中」——这个 bug 真出现过。

这里不建真任务：`probing` 是个瞬时状态（引擎几毫秒内就把 fetch_url 填上了），
拿真任务测就是跟时序赛跑，必然 flaky。直接构造任务对象喂给快照函数，
测的是判定逻辑本身。
"""

import pytest

PASSWORD = "password123"


class FakeTask:
    """只带 _build_snapshot 需要的字段。"""

    def __init__(self, **kwargs):
        self.id = 1
        self.name = "x"
        self.status = "downloading"
        self.protocol = "http"
        self.fetch_url = ""
        self.downloaded = 0
        self.total_size = 0
        self.error = ""
        for key, value in kwargs.items():
            setattr(self, key, value)


@pytest.fixture
def snapshot_for(monkeypatch):
    """用假任务替换掉库查询，返回快照里的那一条。"""
    from app.api import ws

    def _build(task):
        monkeypatch.setattr(ws.repo, "list_tasks", lambda: [task])
        monkeypatch.setattr(ws.registry, "get", lambda task_id: None)
        # 快照有 250ms 缓存，不清掉会读到上一个用例的数据
        ws._snapshot["data"] = None
        ws._snapshot["at"] = 0.0
        payload = ws._build_snapshot()
        return payload["items"][0]

    return _build


def test_http_task_without_fetch_url_is_probing(snapshot_for):
    """HTTP 任务还没探测出真实地址 → 界面显示"探测中"。"""
    item = snapshot_for(FakeTask(protocol="http", status="downloading", fetch_url=""))
    assert item["phase"] == "probing"


def test_http_task_with_fetch_url_is_downloading(snapshot_for):
    item = snapshot_for(
        FakeTask(protocol="http", status="downloading",
                 fetch_url="https://mirror.example/file.bin"))
    assert item["phase"] == "downloading"


def test_bt_task_is_never_probing(snapshot_for):
    """BT 没有"探测"阶段，不管 fetch_url 空不空都不能标成 probing。"""
    item = snapshot_for(FakeTask(protocol="bt", status="downloading", fetch_url=""))
    assert item["phase"] == "downloading"
    assert item["phase"] != "probing"


def test_completed_task_phase_is_its_status(snapshot_for):
    item = snapshot_for(FakeTask(protocol="http", status="completed", fetch_url=""))
    assert item["phase"] == "completed"


def test_paused_task_phase_is_its_status(snapshot_for):
    item = snapshot_for(FakeTask(protocol="http", status="paused", fetch_url=""))
    assert item["phase"] == "paused"


# ---------------------------------------------------------------- B 站合并

def test_merging_stage_is_reported():
    """B 站下完两条流后在合并，字节不动，但必须显示"合并中"。"""
    from app.core import phases

    item = phases.phase_of(
        FakeTask(protocol="bili", status="downloading"),
        {"stage": "merging"},
    )
    assert item == "merging"


def test_bili_task_without_stage_is_plain_downloading():
    """B 站没有"探测 fetch_url"这套：stage 为空就是普通下载中。"""
    from app.core import phases

    item = phases.phase_of(FakeTask(protocol="bili", status="downloading"))
    assert item == "downloading"


def test_probing_stage_from_engine_wins():
    from app.core import phases

    item = phases.phase_of(
        FakeTask(protocol="bili", status="downloading"),
        {"stage": "probing"},
    )
    assert item == "probing"
