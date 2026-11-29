"""端到端冒烟测试：对着真的 FastAPI 服务跑一遍完整流程。

用法（先启动服务）：
    set NEXLOAD_PASSWORD=testpass123
    python -m uvicorn app.main:app --port 8388 --workers 1
    python scripts/smoke.py
"""

import sys
import time

import requests

BASE = "http://127.0.0.1:8388"
PASSWORD = "testpass123"

SMALL = ("https://mirrors.huaweicloud.com/python/3.12.10/"
         "python-3.12.10-amd64.exe")
SMALL_SIZE = 26964224

GITHUB = ("https://github.com/cli/cli/releases/download/v2.106.0/"
          "gh_2.106.0_macOS_amd64.zip")
GITHUB_SIZE = 15785124

BIG = ("https://mirrors.163.com/ubuntu-releases/22.04/"
       "ubuntu-22.04.5-desktop-amd64.iso")


def wait(session, task_id, wanted, timeout=120.0, quiet=True):
    deadline = time.time() + timeout
    last = {}
    while time.time() < deadline:
        last = session.get("%s/api/tasks/%d" % (BASE, task_id)).json()
        if last.get("status") in wanted:
            return last
        time.sleep(0.3)
    raise AssertionError("等待 %s 超时，最后状态 %s" % (wanted, last.get("status")))


def wait_transfer(session, task_id, timeout=60.0):
    """等到真的有字节在走（探测阶段 downloaded 一直是 0）。"""
    deadline = time.time() + timeout
    value = 0
    while time.time() < deadline:
        value = session.get("%s/api/tasks/%d" % (BASE, task_id)).json()["downloaded"]
        if value > 0:
            return value
        time.sleep(0.3)
    return value


def wait_growth(session, task_id, base, timeout=60.0):
    """等到下载量超过基准值。"""
    deadline = time.time() + timeout
    value = base
    while time.time() < deadline:
        value = session.get("%s/api/tasks/%d" % (BASE, task_id)).json()["downloaded"]
        if value > base:
            return value
        time.sleep(0.3)
    return value


def main():
    s = requests.Session()
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        print("%-42s %s %s" % (label, "OK" if cond else "FAIL", extra))
        if not cond:
            ok = False

    # 1. 健康检查免认证
    check("健康检查", s.get(BASE + "/api/health").json() == {"status": "ok"})

    # 2. 未登录被拦
    check("未登录访问被拒绝", s.get(BASE + "/api/tasks").status_code == 401)

    # 3. 错密码
    check("错误密码被拒绝",
          s.post(BASE + "/api/auth/login", json={"password": "x"}).status_code == 401)

    # 4. 登录
    check("登录成功",
          s.post(BASE + "/api/auth/login", json={"password": PASSWORD}).status_code == 200)

    # 5. 普通下载
    r = s.post(BASE + "/api/tasks", json={"url": SMALL, "threads": 8})
    check("创建任务", r.status_code == 201, "id=%s" % r.json().get("id"))
    small_id = r.json()["id"]
    task = wait(s, small_id, {"completed", "failed"})
    check("普通下载完成", task["status"] == "completed", task.get("error", ""))
    check("文件大小正确", task["total_size"] == SMALL_SIZE,
          "%s 字节" % task["total_size"])

    # 6. GitHub 走镜像
    r = s.post(BASE + "/api/tasks", json={"url": GITHUB, "threads": 8})
    git_id = r.json()["id"]
    task = wait(s, git_id, {"completed", "failed"}, timeout=180)
    check("GitHub 下载完成", task["status"] == "completed", task.get("error", ""))
    check("GitHub 大小正确", task["total_size"] == GITHUB_SIZE)
    detail = s.get("%s/api/tasks/%d" % (BASE, git_id)).json()
    check("走了镜像源", detail["source_name"] != "direct", detail["source_name"])

    # 7. 暂停 / 继续 / 取消
    r = s.post(BASE + "/api/tasks", json={"url": BIG, "threads": 8})
    big_id = r.json()["id"]
    wait(s, big_id, {"downloading"})

    # 探测可能要好几秒，等真的有字节在走再测暂停
    waited = wait_transfer(s, big_id, timeout=60)
    check("已经开始传数据", waited > 0, "%d 字节" % waited)

    paused = s.post("%s/api/tasks/%d/pause" % (BASE, big_id)).json()
    check("暂停生效", paused["status"] == "paused")

    time.sleep(1.5)
    a = s.get("%s/api/tasks/%d" % (BASE, big_id)).json()["downloaded"]
    time.sleep(1.5)
    b = s.get("%s/api/tasks/%d" % (BASE, big_id)).json()["downloaded"]
    check("暂停后进度不再增长", a == b, "%d -> %d" % (a, b))

    resumed = s.post("%s/api/tasks/%d/resume" % (BASE, big_id)).json()
    check("继续生效", resumed["status"] in ("queued", "downloading"))
    wait(s, big_id, {"downloading"})

    grew = wait_growth(s, big_id, base=b, timeout=60)
    check("继续后进度恢复增长", grew > b, "%d -> %d" % (b, grew))

    cancelled = s.post("%s/api/tasks/%d/cancel" % (BASE, big_id)).json()
    check("取消生效", cancelled["status"] == "cancelled")
    time.sleep(1.0)

    # 8. 状态机保护
    check("已完成任务不能再暂停",
          s.post("%s/api/tasks/%d/pause" % (BASE, small_id)).status_code == 409)

    # 9. 配置
    check("读配置不含密码哈希",
          "password_hash" not in s.get(BASE + "/api/settings").json())
    r = s.put(BASE + "/api/settings", json={"values": {"threads": 16}})
    check("改配置生效", r.json().get("threads") == 16)

    print()
    print("全部通过" if ok else "有失败项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
