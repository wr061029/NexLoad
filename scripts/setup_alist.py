"""在 ALIST 里创建一个本地存储，用于开发期测试 WebDAV。

产品形态是用户自己在 ALIST 里挂阿里云盘；这里挂本地目录只是为了
"有一个真实的 WebDAV 端点可以打"，不依赖任何网盘账号。
"""

import json
import sys
from pathlib import Path

import requests

BASE = "http://127.0.0.1:5244"
PASSWORD = sys.argv[1]

session = requests.Session()
session.trust_env = False

print("1) 登录 ALIST")
resp = session.post(BASE + "/api/auth/login",
                    json={"username": "admin", "password": PASSWORD}, timeout=15)
print("   状态:", resp.status_code)
if resp.status_code != 200:
    print("   失败:", resp.text[:200])
    raise SystemExit(1)

token = (resp.json().get("data") or {}).get("token")
if not token:
    print("   没拿到 token:", resp.text[:200])
    raise SystemExit(1)
session.headers["Authorization"] = token

print("2) 查看现有存储")
listing = session.get(BASE + "/api/admin/storage/list", timeout=15).json()
print("   现有:", [(s.get("mount_path"), s.get("driver")) for s in listing.get("content") or []])

print("3) 创建本地存储 /local")
addition = json.dumps({
    "root_folder_path": "/opt/alist/data/local",
    "thumbnail": False,
    "show_hidden": False,
    "mkdir_perm": "777",
})

body = {
    "mount_path": "/local",
    "order": 0,
    "driver": "Local",
    "cache_expiration": 30,
    "status": "work",
    "addition": addition,
    "remark": "开发测试用",
    "webdav_policy": "native_proxy",
}
created = session.post(BASE + "/api/admin/storage/create", json=body, timeout=15)
print("   状态:", created.status_code, created.text[:200])

print("4) 确认")
listing = session.get(BASE + "/api/admin/storage/list", timeout=15).json()
for item in listing.get("content") or []:
    print("   -", item.get("mount_path"), item.get("driver"), item.get("status"))

print("5) 写测试文件到宿主机映射目录")
target = Path("D:/NexLoad/.alist/local")
target.mkdir(parents=True, exist_ok=True)
sample = target / "hello.txt"
sample.write_text("这是通过 WebDAV 读到的测试文件。\n" * 100, encoding="utf-8")
print("   ", sample, sample.stat().st_size, "字节")

big = target / "sample.bin"
big.write_bytes(bytes(range(256)) * 4096)      # 1 MB
print("   ", big, big.stat().st_size, "字节")
