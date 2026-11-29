"""主题图片上传。

nginx 直接托管这些文件（/uploads/），所以这一层只负责「收、验、存、删」，
不负责发。

安全约束（都不是可选项）：
1. 只认位图，按文件头判断，不看扩展名，**不接受 SVG** ——
   SVG 里可以写 <script>，一旦按 text/html 或 image/svg+xml 下发就是存储型 XSS。
2. 文件名一律重命名为随机 UUID，杜绝路径穿越和覆盖站点文件。
3. 大小上限 5MB，避免被当成免费图床。
4. nginx 侧强制按扩展名给 Content-Type 并加 nosniff，双保险。
"""

import re
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from app.config import settings

router = APIRouter(prefix="/api/theme", tags=["theme"])

MAX_BYTES = 5 * 1024 * 1024

# 只接受这三种位图
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
RIFF_MAGIC = b"RIFF"
WEBP_TAG = b"WEBP"

# 只允许这个形状的文件名被读取/删除
NAME_RE = re.compile(r"^[0-9a-f]{32}\.(png|jpg|webp)$")


def upload_dir() -> Path:
    path = Path(settings.data_dir) / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


def sniff_kind(head: bytes):
    """按文件头判断真实类型。返回 None 表示不是我们接受的位图。"""
    if head.startswith(PNG_MAGIC):
        return "png"
    if head.startswith(JPEG_MAGIC):
        return "jpg"
    if len(head) >= 12 and head[0:4] == RIFF_MAGIC and head[8:12] == WEBP_TAG:
        return "webp"
    return None


@router.post("/images", status_code=201)
async def upload_image(file: UploadFile = File(...)):
    data = await file.read(MAX_BYTES + 1)

    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 5MB")

    kind = sniff_kind(data[:16])
    if kind is None:
        raise HTTPException(
            status_code=400,
            detail="只接受 PNG / JPEG / WebP（不接受 SVG 或其它文件）",
        )

    name = "%s.%s" % (uuid.uuid4().hex, kind)
    (upload_dir() / name).write_bytes(data)

    return {
        "name": name,
        "url": "/uploads/" + name,
        "size": len(data),
        "type": kind,
    }


@router.get("/images")
def list_images():
    items = []
    for path in sorted(upload_dir().iterdir()):
        if path.is_file() and NAME_RE.match(path.name):
            items.append({
                "name": path.name,
                "url": "/uploads/" + path.name,
                "size": path.stat().st_size,
            })
    return {"items": items}


@router.delete("/images/{name}")
def delete_image(name: str):
    if not NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="文件名不合法")

    path = upload_dir() / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="图片不存在")

    path.unlink()
    return {"ok": True}
