"""状态机的测试：转移表要全覆盖。"""

import pytest

from app.core import states


def test_main_path():
    assert states.next_status("queued", "start") == "downloading"
    assert states.next_status("downloading", "finish") == "completed"


def test_pause_and_resume():
    assert states.next_status("queued", "pause") == "paused"
    assert states.next_status("downloading", "pause") == "paused"
    assert states.next_status("paused", "resume") == "queued"


def test_failure_can_retry():
    assert states.next_status("downloading", "fail") == "failed"
    assert states.next_status("failed", "resume") == "queued"


def test_cancel_from_non_terminal():
    for status in ("queued", "downloading", "paused", "failed",
                   "verifying", "seeding"):
        assert states.next_status(status, "cancel") == "cancelled"


def test_terminal_states_reject_everything():
    for status in ("completed", "cancelled"):
        for event in ("start", "pause", "resume", "cancel", "fail", "finish"):
            with pytest.raises(states.InvalidTransition):
                states.next_status(status, event)


def test_cancelled_cannot_resume():
    """cancelled 是终态：要重下就新建任务。"""
    with pytest.raises(states.InvalidTransition):
        states.next_status("cancelled", "resume")


def test_completed_cannot_be_paused():
    with pytest.raises(states.InvalidTransition):
        states.next_status("completed", "pause")


def test_recover_paths():
    for status in ("downloading", "verifying", "seeding"):
        assert states.next_status(status, "recover") == "queued"


def test_no_unknown_state_leaks():
    """转移表里出现的状态必须都在枚举里。"""
    known = set(states.ALL_STATUSES)
    for (state, _event), target in states.TRANSITIONS.items():
        assert state in known, state
        assert target in known, target


def test_events_for():
    assert "pause" in states.events_for("downloading")
    assert "resume" in states.events_for("failed")
    assert states.events_for("completed") == []
    assert states.events_for("cancelled") == []

def test_queued_and_seeding_can_fail():
    """排队 / 做种阶段也必须能直接失败。

    没有这两条转移时，调用方只能"先伪造一次 start 再 fail"，
    事件日志里会出现假的 queued→downloading 和假的 started_at；
    做种阶段出错则会被静默吞掉，任务永远卡在 seeding。
    """
    from app.core import states

    assert states.next_status("queued", "fail") == "failed"
    assert states.next_status("seeding", "fail") == "failed"

    # 这两条不能顺手把"取消后不能复活"的约束放松
    with pytest.raises(states.InvalidTransition):
        states.next_status("cancelled", "resume")

