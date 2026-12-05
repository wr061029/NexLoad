"""前后端字段契约检查。

前端（Vue）读的每个字段都必须真的存在。少一个不会有任何报错，
只会让界面显示 undefined —— 这种 bug 靠肉眼很难发现，所以用脚本钉住。

用法（先起服务）：
    python scripts/check_contract.py
"""

import sys
import time

import requests

BASE = "http://127.0.0.1:8388"
PASSWORD = "testpass123"

# 前端 src/types.ts 里声明的字段
TASK_FIELDS = [
    "id", "name", "protocol", "source_url", "source_name", "status", "phase",
    "priority", "save_path", "total_size", "downloaded", "speed", "threads",
    "retry_count", "max_retries", "error", "created_at", "updated_at",
    "completed_at", "allowed_events",
]

TASK_DETAIL_FIELDS = TASK_FIELDS + ["events"]

SETTINGS_FIELDS = [
    "access_mode", "access_cidrs", "mirrors", "threads", "block_mb",
    # 并发槽按协议分开了，旧的 max_tasks 已经不存在（脚本之前一直漏改，
    # 每次跑都报"缺少 max_tasks"，真问题会被这条假失败淹掉）
    "max_tasks_http", "max_tasks_bt", "max_tasks_cloud", "cloud_threads",
    "retries", "reserve_ratio", "download_dir", "trust_proxy",
    "password_set",
]

WS_ITEM_FIELDS = [
    "id", "name", "status", "phase", "downloaded", "total_size", "speed", "error",
]

SMALL = ("https://mirrors.huaweicloud.com/python/3.12.10/"
         "python-3.12.10-amd64.zip")


def main():
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        print("%-46s %s %s" % (label, "OK" if cond else "FAIL", extra))
        if not cond:
            ok = False

    s = requests.Session()
    r = s.post(BASE + "/api/auth/login", json={"password": PASSWORD})
    check("登录", r.status_code == 200)

    # ---- 配置字段 ----
    settings = s.get(BASE + "/api/settings").json()
    missing = [f for f in SETTINGS_FIELDS if f not in settings]
    check("设置接口字段完整", not missing, "缺少: %s" % missing if missing else "")

    # ---- 任务字段（列表）----
    tid = s.post(BASE + "/api/tasks", json={"url": SMALL, "threads": 4}).json()["id"]

    listed = s.get(BASE + "/api/tasks").json()["items"]
    assert listed, "任务列表为空"
    missing = [f for f in TASK_FIELDS if f not in listed[0]]
    check("任务列表字段完整", not missing, "缺少: %s" % missing if missing else "")

    # ---- 任务字段（详情，含事件）----
    detail = s.get("%s/api/tasks/%d" % (BASE, tid)).json()
    missing = [f for f in TASK_DETAIL_FIELDS if f not in detail]
    check("任务详情字段完整", not missing, "缺少: %s" % missing if missing else "")
    check("事件日志是列表", isinstance(detail.get("events"), list))

    # ---- 阶段字段 ----
    check("phase 有值", detail.get("phase") in
          ("probing", "queued", "downloading", "paused", "completed", "failed",
           "cancelled", "verifying", "seeding"),
          "-" if detail.get("phase") else "空")

    # ---- 等下载完成，确认最终状态 ----
    deadline = time.time() + 120
    while time.time() < deadline:
        detail = s.get("%s/api/tasks/%d" % (BASE, tid)).json()
        if detail["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)

    check("任务完成", detail["status"] == "completed", detail.get("error", ""))
    check("total_size 是数字", isinstance(detail["total_size"], int), detail["total_size"])
    check("source_name 已落库", bool(detail.get("source_name")), detail.get("source_name"))
    check("allowed_events 是列表", isinstance(detail.get("allowed_events"), list))

    # ---- WebSocket 字段 ----
    try:
        import websocket  # type: ignore
    except ImportError:
        print("%-46s SKIP %s" % ("WebSocket 字段", "未安装 websocket-client"))
    else:
        cookie = "; ".join("%s=%s" % (k, v) for k, v in s.cookies.items())
        ws = websocket.create_connection(
            BASE.replace("http", "ws") + "/ws",
            header=["Cookie: " + cookie],
            timeout=10,
        )
        import json

        message = json.loads(ws.recv())
        ws.close()
        check("WebSocket 收到 tasks 消息", message.get("type") == "tasks")
        if message.get("items"):
            missing = [f for f in WS_ITEM_FIELDS if f not in message["items"][0]]
            check("WebSocket 字段完整", not missing,
                  "缺少: %s" % missing if missing else "")
        else:
            check("WebSocket 字段完整", False, "items 为空")

    # ---- 镜像测速接口 ----
    test = s.post(BASE + "/api/settings/mirrors/test",
                  json={"prefix": "https://gh-proxy.com/"}).json()
    check("镜像测速返回结构", {"ok", "range", "elapsed_ms", "prefix"} <= set(test),
          "ok=%s %sms" % (test.get("ok"), test.get("elapsed_ms")))

    # 清理
    s.delete("%s/api/tasks/%d" % (BASE, tid))

    print()
    print("契约检查通过" if ok else "契约检查失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
