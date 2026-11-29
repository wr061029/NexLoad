"""托管 Vue 构建产物（web/dist）。

阶段 3 先用 FastAPI 直接发静态文件，这样不用装 nginx 也能在浏览器里用。
阶段 4 上 nginx 之后，这里仍然保留作降级路径（或者干脆摘掉，由 nginx 负责）。

要点：
1. 只拦非 /api、非 /ws 的路径 —— 否则接口的 404 会被吞成 index.html。
2. SPA 需要 fallback：刷新 /settings 这种前端路由必须还回 index.html，
   否则一刷新就 404。
3. dist 不存在时给一句明确的提示，而不是 500。
"""

import os
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

router = APIRouter()

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"

MISSING_HINT = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8">
<title>NexLoad</title>
<body style="font-family:system-ui;padding:40px;line-height:1.7">
<h1>前端还没构建</h1>
<p>在项目根目录执行：</p>
<pre style="background:#f5f7fa;padding:12px;border-radius:6px">cd web
npm install
npm run build</pre>
<p>然后刷新本页。</p>
</body></html>"""


def _index_file():
    candidate = DIST / "index.html"
    return candidate if candidate.is_file() else None


@router.get("/", include_in_schema=False)
def index():
    target = _index_file()
    if target is None:
        return HTMLResponse(MISSING_HINT, status_code=200)
    return FileResponse(target, media_type="text/html; charset=utf-8")


@router.get("/{full_path:path}", include_in_schema=False)
def spa_fallback(full_path: str):
    if full_path.startswith(("api/", "ws")):
        # 接口的未知路径必须 404，不能被前端路由吞掉
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    # 真实存在的静态文件（assets/*）直接发
    candidate = (DIST / full_path).resolve()
    try:
        inside = candidate.is_relative_to(DIST.resolve())
    except AttributeError:                      # Python < 3.9
        inside = str(candidate).startswith(str(DIST.resolve()))
    if inside and candidate.is_file():
        return FileResponse(candidate)

    target = _index_file()
    if target is None:
        return HTMLResponse(MISSING_HINT, status_code=200)
    return FileResponse(target, media_type="text/html; charset=utf-8")
