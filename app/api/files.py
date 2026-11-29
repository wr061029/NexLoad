"""文件管理：浏览 / 下载到本机 / 删除下载目录里的东西。

三条硬规矩：
1. 所有路径都相对下载根目录解析，越界一律 400 —— 这个接口直接接文件系统，
   路径校验写松一点就是任意文件读取/删除漏洞。
2. `.cache`（分片工作目录）默认不混在文件列表里，单独统计，界面上分开显示。
3. 删目录必须显式 recursive，避免右键一下就删掉一整个种子目录。
"""

import os
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.common.paths import free_space
from app.core import settings_store as store
from app.engines.http import CACHE_DIRNAME

router = APIRouter(prefix="/api/files", tags=["files"])

# 打包下载的上限。超过就拒绝：临时 ZIP 要占一份和原文件一样大的空间
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024 * 1024

# 列表里不显示的目录（缓存、隐藏文件）
HIDDEN_DIRS = {CACHE_DIRNAME}


def _root():
    return Path(store.get("download_dir")).resolve()


def _resolve(rel):
    """把界面传来的相对路径解析成绝对路径，越界直接拒绝。"""
    root = _root()
    raw = (rel or "").strip()
    text = raw.replace("\\", "/")

    # 绝对路径直接判错，而不是"悄悄拼到根目录下再报文件不存在"：
    # 前者是客户端的错，后者会把 /etc/passwd 显示成"文件不存在"，容易误导。
    if text.startswith("/"):
        raise HTTPException(status_code=400, detail="路径必须是相对下载根目录的")
    head = text.split("/", 1)[0]
    if ":" in head:          # C: / D: 这类盘符
        raise HTTPException(status_code=400, detail="不接受绝对路径或盘符")

    target = (root / text).resolve() if text else root

    # resolve() 会把符号链接解开，所以链接指向外部的情况也会在这里被拦下
    if target != root and root not in target.parents:
        raise HTTPException(status_code=400, detail="路径越界，只允许下载目录内部")
    return target


def _rel(target):
    root = _root()
    if target == root:
        return ""
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        return ""


def _entry(target):
    stat = target.stat()
    return {
        "name": target.name,
        "path": _rel(target),
        "is_dir": target.is_dir(),
        "size": 0 if target.is_dir() else stat.st_size,
        "mtime": int(stat.st_mtime),
    }


def _cache_dir():
    return _root() / CACHE_DIRNAME


def _cache_stats():
    """缓存目录占用（分片 + 续传元数据）。"""
    cache = _cache_dir()
    if not cache.is_dir():
        return {"size": 0, "files": 0}
    size = 0
    files = 0
    for root, _dirs, names in os.walk(cache):
        for name in names:
            try:
                size += os.path.getsize(os.path.join(root, name))
            except OSError:
                continue
            files += 1
    return {"size": size, "files": files}


@router.get("")
def list_files(path: str = Query("", description="相对下载根目录的路径")):
    root = _root()
    root.mkdir(parents=True, exist_ok=True)

    target = _resolve(path)
    if not target.exists():
        raise HTTPException(status_code=404, detail="路径不存在")
    if target.is_file():
        target = target.parent

    items = []
    try:
        for entry in target.iterdir():
            if entry.name in HIDDEN_DIRS:
                continue
            try:
                items.append(_entry(entry))
            except OSError:
                continue
    except OSError as exc:
        raise HTTPException(status_code=500, detail="读取目录失败：%s" % exc)

    # 目录在前，同类按名称排序
    items.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))

    used = sum(item["size"] for item in items)
    return {
        "path": _rel(target),
        "root": str(root),
        "items": items,
        "count": len(items),
        "size": used,
        "cache": _cache_stats(),
    }


@router.get("/raw")
def download_file(path: str = Query(..., description="相对下载根目录的文件路径")):
    """把服务器上的文件发回浏览器（右侧菜单的"下载到本机"）。"""
    target = _resolve(path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(str(target), filename=target.name)


@router.delete("")
def remove_file(path: str = Query(...), recursive: bool = Query(False)):
    root = _root()
    target = _resolve(path)

    if target == root:
        raise HTTPException(status_code=400, detail="不能删除下载根目录")
    if not target.exists():
        raise HTTPException(status_code=404, detail="路径不存在")

    if target.is_dir():
        try:
            empty = not any(target.iterdir())
        except OSError:
            empty = False
        if not empty and not recursive:
            raise HTTPException(
                status_code=400, detail="目录不为空；要连里面的文件一起删请勾选递归")
        shutil.rmtree(target, ignore_errors=True)
    else:
        try:
            target.unlink()
        except OSError as exc:
            raise HTTPException(status_code=500, detail="删除失败：%s" % exc)

    return {"ok": True, "path": _rel(target), "cache": _cache_stats()}


@router.post("/cache/clean")
def clean_cache():
    """清空下载缓存（分片 + 续传元数据）。

    只在没有任务正在跑的时候允许 —— 否则会把别人正在用的分片删掉，
    那个任务下次续传时数据就是坏的。
    """
    from app.db import repository as repo

    running = [
        t for t in repo.list_tasks()
        if t.status in ("downloading", "verifying", "seeding")
    ]
    if running:
        raise HTTPException(
            status_code=409,
            detail="有 %d 个任务正在运行，先暂停或取消它们再清理缓存" % len(running))

    cache = _cache_dir()
    before = _cache_stats()
    if cache.is_dir():
        shutil.rmtree(cache, ignore_errors=True)

    return {"ok": True, "removed": before}


def _collect_archive_entries(targets):
    """把选中的路径展开成 (磁盘路径, 包内路径) 列表。

    目录会递归展开并保留相对结构；单个文件用文件名当包内路径
    （否则下载一个文件，包里会带着一长串目录）。
    """
    root = _root()
    entries = []
    single = len(targets) == 1

    for target in targets:
        if target.is_dir():
            for current, _dirs, names in os.walk(target):
                for name in names:
                    full = Path(current) / name
                    try:
                        arc = full.relative_to(root).as_posix()
                    except ValueError:
                        continue
                    entries.append((full, arc))
        else:
            arc = target.name if single else _rel(target)
            entries.append((target, arc))
    return entries


@router.get("/archive")
def archive(path: list[str] = Query(default=[])):
    """把选中的多个文件/目录打成一个 ZIP 发回去。

    实现取舍：先写到磁盘再流式发出，而不是边压边发。
    原因是标准库的 zipfile 不支持真正的流式写入（要自己拼 ZIP 结构），
    而打一个几十 GB 的包在内存里做等于直接把进程打死。
    代价是需要一份和原文件等大的临时空间 —— 所以有上限，也会先查磁盘。
    """
    if not path:
        raise HTTPException(status_code=400, detail="没有选择任何文件")

    targets = []
    for rel in path:
        target = _resolve(rel)
        if not target.exists():
            raise HTTPException(status_code=404, detail="%s 不存在" % rel)
        targets.append(target)

    entries = _collect_archive_entries(targets)
    if not entries:
        raise HTTPException(status_code=400, detail="选中的目录里没有文件")

    total = 0
    for full, _arc in entries:
        try:
            total += full.stat().st_size
        except OSError:
            continue

    if total > MAX_ARCHIVE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="选中的文件共 %.1f GB，超过打包上限 %.0f GB"
                   % (total / 1024 ** 3, MAX_ARCHIVE_BYTES / 1024 ** 3))

    cache = _cache_dir() / "archive"
    cache.mkdir(parents=True, exist_ok=True)

    # 临时包要一份和原文件等大的空间，先看看够不够
    available = free_space(str(cache))
    if available < total * 1.05:
        raise HTTPException(
            status_code=507,
            detail="磁盘空间不足：打包需要约 %.1f GB，可用 %.1f GB"
                   % (total / 1024 ** 3, available / 1024 ** 3))

    tmp = cache / ("%s.zip" % uuid.uuid4().hex)
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for full, arc in entries:
                try:
                    zf.write(full, arc)
                except OSError as exc:
                    raise HTTPException(
                        status_code=500, detail="写入压缩包失败：%s" % exc)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    stamp = time.strftime("%Y%m%d-%H%M%S")
    return FileResponse(
        str(tmp),
        media_type="application/zip",
        filename="nexload-%s.zip" % stamp,
        background=BackgroundTask(tmp.unlink, missing_ok=True),
    )
