"""上传任务表（网盘 / FTP-SFTP 共用一份）的行为。

合并前是两份几乎一样的实现，已经出现过这些不一致：
  · 状态字符串一个 "uploading" 一个 "running"
  · list_jobs 一个列全部、一个只列运行中（刷新就看不到失败记录）
  · cancel 一个置 cancelled、一个只置事件（随后线程把状态覆盖成 failed）
  · 一个查文件是否存在、另一个不查
  · 上限一个 32GB 一个 8GB
这里把这几条都钉住。
"""

import threading
import time

import pytest

from app.core import upload_jobs


def wait_finished(job_id, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = upload_jobs.get(job_id)
        if job and job["status"] in upload_jobs.FINISHED:
            return job
        time.sleep(0.02)
    raise AssertionError("上传任务没有在超时内结束")


@pytest.fixture(autouse=True)
def clean_jobs():
    upload_jobs.clear_finished()
    yield
    upload_jobs.clear_finished()


def _file(tmp_path, name="payload.bin", size=16):
    path = tmp_path / name
    path.write_bytes(b"x" * size)
    return path


def test_missing_file_is_rejected(tmp_path):
    """文件不存在要立刻报错，不能照样起线程。"""
    with pytest.raises(ValueError):
        upload_jobs.start("cloud", "网盘", str(tmp_path / "nope.bin"),
                          lambda job, cancel, progress: None)


def test_size_limit_is_enforced(tmp_path):
    path = _file(tmp_path)
    with pytest.raises(ValueError):
        upload_jobs.start("remote", "FTP", str(path),
                          lambda job, cancel, progress: None,
                          max_bytes=4)


def test_done_job_reports_percent(tmp_path):
    path = _file(tmp_path, size=100)

    job = upload_jobs.start("cloud", "网盘", str(path),
                            lambda job, cancel, progress: progress(100, 100))
    done = wait_finished(job["id"])

    assert done["status"] == "done"
    assert done["sent"] == done["size"] == 100
    assert done["percent"] == 100.0


def test_failure_records_error(tmp_path):
    path = _file(tmp_path)

    def boom(job, cancel, progress):
        raise RuntimeError("服务器拒绝了")

    job = upload_jobs.start("cloud", "网盘", str(path), boom)
    done = wait_finished(job["id"])

    assert done["status"] == "failed"
    assert "服务器拒绝了" in done["error"]


def test_cancel_stays_cancelled(tmp_path):
    """取消后终态必须是 cancelled，不能被线程覆盖成 failed。"""
    path = _file(tmp_path)
    started = threading.Event()

    def slow(job, cancel, progress):
        started.set()
        cancel.wait(5)                     # 等取消事件
        raise RuntimeError("被取消了（因为 cancel_event 已经置位）")

    job = upload_jobs.start("remote", "FTP", str(path), slow)
    assert started.wait(2)

    assert upload_jobs.cancel(job["id"]) is True
    done = wait_finished(job["id"])

    assert done["status"] == "cancelled", "取消被覆盖成了 %s" % done["status"]
    assert done["error"] == "已取消"


def test_list_jobs_includes_finished_and_filters_kind(tmp_path):
    """list_jobs 要列出已结束的任务，并且按来源隔离。

    合并前 remote 那份只列 running —— 用户刷新一下就看不到失败记录了。
    """
    path = _file(tmp_path)

    cloud_job = upload_jobs.start("cloud", "网盘", str(path),
                                  lambda job, cancel, progress: progress(1, 1))
    remote_job = upload_jobs.start("remote", "FTP", str(path),
                                   lambda job, cancel, progress: progress(1, 1))
    wait_finished(cloud_job["id"])
    wait_finished(remote_job["id"])

    cloud_items = upload_jobs.list_jobs("cloud")
    remote_items = upload_jobs.list_jobs("remote")

    assert [item["id"] for item in cloud_items] == [cloud_job["id"]]
    assert [item["id"] for item in remote_items] == [remote_job["id"]]
    # 两个来源都看得见"已完成"的记录
    assert cloud_items[0]["status"] == "done"
    assert remote_items[0]["status"] == "done"


def test_concurrency_is_capped(tmp_path):
    """同时进行的上传不超过 MAX_CONCURRENT 个。"""
    path = _file(tmp_path)
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}

    def execute(job, cancel, progress):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.15)
        with lock:
            state["now"] -= 1

    ids = [upload_jobs.start("cloud", "网盘", str(path), execute)["id"]
           for _ in range(upload_jobs.MAX_CONCURRENT + 2)]
    for job_id in ids:
        wait_finished(job_id)

    assert state["peak"] <= upload_jobs.MAX_CONCURRENT, \
        "并发数达到 %d，上限是 %d" % (state["peak"], upload_jobs.MAX_CONCURRENT)


def test_extra_fields_are_passed_through(tmp_path):
    """协议相关的字段（account_id / server_id）要合并进对外快照。"""
    path = _file(tmp_path)

    job = upload_jobs.start("cloud", "网盘", str(path),
                            lambda job, cancel, progress: None,
                            extra={"account_id": 7, "provider": "baidu"})
    wait_finished(job["id"])

    assert job["account_id"] == 7
    assert job["provider"] == "baidu"