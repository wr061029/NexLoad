"""任务状态机。

8 个状态 + 一张转移表。全项目只有 task_manager.transition() 能改 status，
它每次都查这张表，非法转移直接抛异常 —— 这样状态 bug 在开发期就炸，不会拖到线上。

注意 recovering / retrying 不是状态：
- 重启恢复是启动时跑一次 recover 事件，不是常驻状态
- 重试就是回 queued，用 retry_count 字段表达
"""

from enum import Enum


class Status(str, Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    VERIFYING = "verifying"      # BT 校验，v0.1 不用
    SEEDING = "seeding"          # BT 做种，v0.1 不用
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


ALL_STATUSES = [s.value for s in Status]

# 终态：不能再自己动，只能靠 resume 回到 queued，或者被删除
TERMINAL = {Status.COMPLETED.value, Status.CANCELLED.value}

# 普通事件都可以作用的"非终态"
NON_TERMINAL = {
    Status.QUEUED.value,
    Status.DOWNLOADING.value,
    Status.PAUSED.value,
    Status.VERIFYING.value,
    Status.SEEDING.value,
    Status.FAILED.value,
}

# (当前状态, 事件) -> 新状态
TRANSITIONS = {
    (Status.QUEUED.value, "start"): Status.DOWNLOADING.value,
    (Status.QUEUED.value, "pause"): Status.PAUSED.value,
    (Status.QUEUED.value, "cancel"): Status.CANCELLED.value,
    # 排队阶段也可能失败（种子内容损坏、磁力解析失败在 start 之前就报错）。
    # 没有这条的话调用方只能"先伪造一次 start 再 fail"，事件日志里会出现
    # 假的 queued→downloading 和假的 started_at。
    (Status.QUEUED.value, "fail"): Status.FAILED.value,

    (Status.DOWNLOADING.value, "finish"): Status.COMPLETED.value,
    (Status.DOWNLOADING.value, "fail"): Status.FAILED.value,
    (Status.DOWNLOADING.value, "pause"): Status.PAUSED.value,
    (Status.DOWNLOADING.value, "cancel"): Status.CANCELLED.value,

    (Status.PAUSED.value, "resume"): Status.QUEUED.value,
    (Status.PAUSED.value, "cancel"): Status.CANCELLED.value,

    (Status.FAILED.value, "resume"): Status.QUEUED.value,
    (Status.FAILED.value, "cancel"): Status.CANCELLED.value,

    # 启动恢复：进程被杀时正在忙的任务，重启后不能停在 downloading
    (Status.DOWNLOADING.value, "recover"): Status.QUEUED.value,
    (Status.VERIFYING.value, "recover"): Status.QUEUED.value,
    (Status.SEEDING.value, "recover"): Status.QUEUED.value,

    # BT 专用，v0.1 不会走到
    (Status.VERIFYING.value, "finish"): Status.COMPLETED.value,
    (Status.VERIFYING.value, "fail"): Status.FAILED.value,
    (Status.VERIFYING.value, "pause"): Status.PAUSED.value,
    (Status.VERIFYING.value, "cancel"): Status.CANCELLED.value,

    (Status.SEEDING.value, "pause"): Status.PAUSED.value,
    (Status.SEEDING.value, "cancel"): Status.CANCELLED.value,
    # 做种途中出错也要能落到 failed。没有这条的话 _bt_error 的 fail 被
    # _safe_transition 吞掉，任务永远卡在 seeding、又不在 _bt_running 里，
    # 直到重启 recover 才动。
    (Status.SEEDING.value, "fail"): Status.FAILED.value,

    # BT 专用：torrent 会在"校验 / 传输 / 做种"之间来回切换。
    # 这些不是用户操作，是 libtorrent 报上来的客观状态。
    (Status.DOWNLOADING.value, "checking"): Status.VERIFYING.value,
    (Status.VERIFYING.value, "transferring"): Status.DOWNLOADING.value,
    (Status.DOWNLOADING.value, "start_seeding"): Status.SEEDING.value,
    (Status.SEEDING.value, "transferring"): Status.DOWNLOADING.value,
    (Status.VERIFYING.value, "start_seeding"): Status.SEEDING.value,
    (Status.SEEDING.value, "checking"): Status.VERIFYING.value,
}


class InvalidTransition(Exception):
    def __init__(self, current, event):
        super().__init__("状态 %s 不接受事件 %s" % (current, event))
        self.current = current
        self.event = event


def can_transition(current, event):
    return (current, event) in TRANSITIONS


def next_status(current, event):
    """返回新状态；非法转移抛 InvalidTransition。"""
    try:
        return TRANSITIONS[(current, event)]
    except KeyError:
        raise InvalidTransition(current, event)


def events_for(current):
    """当前状态接受哪些事件（给前端决定按钮显隐用）。"""
    return sorted(event for (state, event) in TRANSITIONS if state == current)


def is_terminal(current):
    return current in TERMINAL
