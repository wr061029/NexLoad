"""文件管理：浏览 / 下载到本机 / 删除下载目录里的东西。

三条硬规矩：
1. 所有路径都相对下载根目录解析，越界一律 400 —— 这个接口直接接文件系统，
   路径校验写松一点就是任意文件读取/删除漏洞。
2. `.cache`（分片工作目录）默认不混在文件列表里，单独统计，界面上分开显示。
3. 删目录必须显式 recursive，避免右键一下就删掉一整个种子目录。
"""

import os
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.core import settings_store as store
from app.engines.http import CACHE_DIRNAME

router = APIRouter(prefix="/api/files", tags=["files"])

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
