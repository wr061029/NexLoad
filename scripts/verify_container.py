"""容器端到端验收：对着已经跑起来的 docker 容器做完整检查。

用法：
    docker run -d --name nexload-test -p 8488:8653 \
      -e NEXLOAD_PASSWORD=testpass123 \
      -v "$PWD/dockerdata:/data" -v "$PWD/dockerdownloads:/downloads" \
      nexload:0.1.0
    python scripts/verify_container.py
"""

import json
import os
import sys
import time
from pathlib import Path

import requests

BASE = os.environ.get("NEXLOAD_BASE", "http://127.0.0.1:8488")
PASSWORD = os.environ.get("NEXLOAD_PASSWORD", "testpass123")

# 宿主机上挂给 /data 的目录（用来从容器外塞测试文件）
UPLOADS_HOST = Path(os.environ.get("NEXLOAD_UPLOADS_HOST", "dockerdata/uploads"))

SMALL = ("https://mirrors.huaweicloud.com/python/3.12.10/"
         "python-3.12.10-amd64.zip")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 128
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def main():
    ok = True

    def check(label, cond, extra=""):
        nonlocal ok
        print("%-44s %s %s" % (label, "OK" if cond else "FAIL", extra))
        if not cond:
            ok = False

    s = requests.Session()

    # ---------------- nginx 静态 ----------------
    r = s.get(BASE + "/")
    check("nginx 发 SPA 首页", r.status_code == 200 and '<div id="app">' in r.text)
    check("响应来自 nginx", "nginx" in r.headers.get("Server", "").lower(),
          r.headers.get("Server", ""))

    r = s.get(BASE + "/settings")
    check("SPA 路由刷新不 404", r.status_code == 200 and '<div id="app">' in r.text)

    import re
    asset = re.search(r'/assets/(index-[^"]+\.js)', s.get(BASE + "/").text)
    if asset:
        r = s.get(BASE + "/assets/" + asset.group(1))
        check("静态 JS 可访问", r.status_code == 200, "%d 字节" % len(r.content))
        check("静态资源有长缓存头",
              "immutable" in r.headers.get("Cache-Control", ""),
              r.headers.get("Cache-Control", ""))
    else:
        check("静态 JS 可访问", False, "index.html 里没找到入口 JS")

    # ---------------- 反代 ----------------
    check("健康检查经 nginx 转发", s.get(BASE + "/api/health").json() == {"status": "ok"})
    check("未登录接口被拒", s.get(BASE + "/api/tasks").status_code == 401)
    check("未知接口返回 JSON 404",
          s.get(BASE + "/api/nope").status_code == 401)  # 未登录先 401

    # ---------------- 登录 ----------------
    r = s.post(BASE + "/api/auth/login", json={"password": PASSWORD})
    check("登录成功", r.status_code == 200)
    check("cookie 带 HttpOnly", "httponly" in r.headers.get("set-cookie", "").lower(),
          r.headers.get("set-cookie", "")[:60])
    check("登录后未知接口 404",
          s.get(BASE + "/api/nope").status_code == 404)

    # ---------------- 下载 ----------------
    r = s.post(BASE + "/api/tasks", json={"url": SMALL, "threads": 4})
    check("创建下载任务", r.status_code == 201)
    task_id = r.json()["id"]

    deadline = time.time() + 180
    task = {}
    while time.time() < deadline:
        task = s.get("%s/api/tasks/%d" % (BASE, task_id)).json()
        if task["status"] in ("completed", "failed"):
            break
        time.sleep(0.5)

    check("下载完成", task.get("status") == "completed", task.get("error", ""))
    check("大小正确", task.get("total_size") == 32399384, str(task.get("total_size")))
    check("文件落在挂载卷上",
          "dockerdownloads" in task.get("save_path", "") or
          task.get("save_path", "").startswith("/downloads"),
          task.get("save_path", ""))

    # ---------------- WebSocket ----------------
    try:
        import websocket
    except ImportError:
        check("WebSocket 经 nginx 升级", False, "未安装 websocket-client")
    else:
        cookie = "; ".join("%s=%s" % (k, v) for k, v in s.cookies.items())
        try:
            ws = websocket.create_connection(
                "ws://127.0.0.1:8488/ws",
                header=["Cookie: " + cookie],
                timeout=10,
            )
            message = json.loads(ws.recv())
            ws.close()
            check("WebSocket 经 nginx 升级", message.get("type") == "tasks")
        except Exception as exc:
            check("WebSocket 经 nginx 升级", False, type(exc).__name__)

    # ---------------- 主题图片（nginx 直出）----------------
    r = s.post(BASE + "/api/theme/images",
               files={"file": ("a.png", PNG, "image/png")})
    check("上传 PNG", r.status_code == 201, r.json().get("name", "") if r.ok else "")
    if r.ok:
        name = r.json()["name"]
        img = requests.get(BASE + "/uploads/" + name)
        check("nginx 直出上传的图片", img.status_code == 200 and img.content == PNG)
        check("图片 Content-Type 正确",
              img.headers.get("Content-Type", "").startswith("image/png"),
              img.headers.get("Content-Type", ""))
        check("带 nosniff 头",
              img.headers.get("X-Content-Type-Options") == "nosniff")

        # 绕过上传接口，直接往卷里塞一个 .txt —— 模拟"有人想办法把非图片放进去了"。
        # nginx 必须按二进制下发，绝不能当成 html/svg 执行。
        host_dir = UPLOADS_HOST
        if host_dir.is_dir():
            (host_dir / "probe.txt").write_bytes(b"<script>alert(1)</script>")
            probe = requests.get(BASE + "/uploads/probe.txt")
            ctype = probe.headers.get("Content-Type", "")
            check("白名单外的扩展名不外泄为可执行类型",
                  "html" not in ctype.lower() and "svg" not in ctype.lower(),
                  "%s %s" % (probe.status_code, ctype))
        else:
            check("白名单外的扩展名不外泄为可执行类型", False,
                  "找不到宿主机挂载目录 %s" % host_dir)

    # 不存在的文件必须是 404，且不能回退成 index.html
    missing = requests.get(BASE + "/uploads/does-not-exist.png")
    check("uploads 下不存在就是 404",
          missing.status_code == 404 and '<div id="app">' not in missing.text,
          str(missing.status_code))

    r = s.post(BASE + "/api/theme/images",
               files={"file": ("evil.svg", SVG, "image/svg+xml")})
    check("SVG 被拒", r.status_code == 400)

    # ---------------- 清理 ----------------
    s.delete("%s/api/tasks/%d" % (BASE, task_id))

    print()
    print("容器验收通过" if ok else "容器验收失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
