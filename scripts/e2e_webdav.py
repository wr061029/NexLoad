"""用真实 ALIST 跑完整闭环：绑定 WebDAV 账号 → 浏览 → 建任务 → 下载完成。

这不是单元测试，是拿真服务验证一遍，脚本跑完可以直接看结果。
"""

import sys
import time
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8388"
DAV = "http://127.0.0.1:5244/dav"
ALIST_USER = "admin"
ALIST_PASS = sys.argv[1] if len(sys.argv) > 1 else ""

session = requests.Session()
session.trust_env = False

print("1) 登录 NexLoad")
print("   状态:", session.post(BASE + "/api/auth/login",
                              json={"password": "password123"}, timeout=10).status_code)

print("2) 绑定 WebDAV 账号（指向真实 ALIST）")
r = session.post(BASE + "/api/cloud/accounts", json={
    "provider": "webdav",
    "name": "本地 ALIST",
    "credential": {"base_url": DAV, "username": ALIST_USER, "password": ALIST_PASS},
}, timeout=20)
print("   状态:", r.status_code)
if r.status_code != 201:
    print("   失败:", r.text[:300])
    raise SystemExit(1)
account = r.json()
print("   账号:", account["id"], account["name"], "状态:", account["status"])
print("   凭据（前端看到的）:", account["credential"])
assert account["credential"]["password"] == "********", "密码必须打码"

print("3) 列根目录")
root = session.get(BASE + "/api/cloud/accounts/%d/files" % account["id"],
                   params={"path": "/"}, timeout=20).json()
print("   项目:", [(i["name"], i["is_dir"]) for i in root["items"]])

print("4) 进 /local 目录")
listing = session.get(BASE + "/api/cloud/accounts/%d/files" % account["id"],
                      params={"path": "/local"}, timeout=20).json()
for item in listing["items"]:
    print("   ", "DIR " if item["is_dir"] else "FILE", item["name"], item["size"], item["file_id"])

target = next((i for i in listing["items"] if i["name"] == "sample.bin"), None)
if target is None:
    print("   没找到 sample.bin，先跑 setup_alist.py")
    raise SystemExit(1)

print("5) 建下载任务:", target["name"], target["size"], "字节")
created = session.post(BASE + "/api/cloud/tasks", json={
    "account_id": account["id"],
    "file_id": target["file_id"],
    "name": target["name"],
    "path": target["file_id"],
    "size": target["size"],
}, timeout=20)
print("   状态:", created.status_code, created.json())
task_id = created.json()["id"]

print("6) 等下载完成")
for _ in range(40):
    time.sleep(0.5)
    detail = session.get(BASE + "/api/tasks/%d" % task_id, timeout=10).json()
    if detail["status"] in ("completed", "failed"):
        break

detail = session.get(BASE + "/api/tasks/%d" % task_id, timeout=10).json()
print("   状态:", detail["status"], " 下载:", detail["downloaded"], "/", detail["total_size"])
print("   落盘:", detail["save_path"])
print("   事件:")
for event in detail.get("events", []):
    print("     [%s] %s" % (event["level"], event["message"]))

if detail["status"] == "completed":
    saved = Path(detail["save_path"])
    original = Path("D:/NexLoad/.alist/local/sample.bin")
    same = saved.exists() and saved.read_bytes() == original.read_bytes()
    print("   内容与源文件一致:", same)
