"""文件管理：浏览 / 下载到本机 / 删除下载目录里的东西。

三条硬规矩：
1. 所有路径都相对下载根目录解析，越界一律 400 —— 这个接口直接接文件系统，
   路径校验写松一点就是任意文件读取/删除漏洞。
2. `.cache`（分片工作目录）默认不混在文件列表里，单独统计，界面上分开显示。
3. 删目录必须显式 recursive，避免右键一下就删掉一整个种子目录。
"""

import os
import re
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from app.common.paths import free_space
from app.core import settings_store as store
from app.engines.bili import WORK_DIRNAME as BILI_WORK_DIRNAME
from app.engines.http import CACHE_DIRNAME

router = APIRouter(prefix="/api/files", tags=["files"])

# 打包下载的上限。超过就拒绝：临时 ZIP 要占一份和原文件一样大的空间
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024 * 1024

# 列表里不显示的目录（缓存、隐藏文件）
# .bili 是 B 站任务下载两条流的临时目录，合并成功/任务删除后自动清掉；
# 混进文件列表只会让用户以为下载目录里多了奇怪的东西。
HIDDEN_DIRS = {CACHE_DIRNAME, BILI_WORK_DIRNAME}

# 合并/上传过程中的中间文件：<目标>.merging、<目标>.uploading。
# 它们只在任务运行的那几秒~几分钟存在，合并成功后会改名成正式文件。
# 显示出来只会让用户以为"下载的文件名多了个后缀"。
TEMP_SUFFIXES = (".merging", ".uploading")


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


# 正在生成的临时压缩包放在这里。清理缓存时必须绕开它，
# 否则会把用户正在下载的 ZIP 删掉，传输直接中断。
ARCHIVE_DIRNAME = "archive"


def _cache_stats():
    """缓存目录占用（分片 + 续传元数据），不含正在生成的临时 ZIP。"""
    cache = _cache_dir()
    if not cache.is_dir():
        return {"size": 0, "files": 0}
    size = 0
    files = 0
    for current, dirs, names in os.walk(cache):
        # 跳过归档临时目录：那是"正在传输"的数据，不是可清理的缓存
        dirs[:] = [d for d in dirs if d != ARCHIVE_DIRNAME]
        for name in names:
            try:
                size += os.path.getsize(os.path.join(current, name))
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
            if entry.name.endswith(TEMP_SUFFIXES):
                # 正在合并 / 上传的中间文件，不是用户的文件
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


# ------------------------------------------------------------------ 上传 / 新建文件夹
#
# 这里和「网盘上传」是两回事：那是把服务器上的文件传到网盘，
# 这是把用户电脑上的文件传到服务器。

# 单个文件上限。浏览器上传没有断点续传，太大容易半路失败
MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024

# 文件名里不能出现的东西（Windows 上非法，或者能跳出目录）
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_name(name):
    """把用户给的文件名/目录名收敛成安全的名字。

    这里不是"尽量保留原样"，而是**必须挡住路径成分**：
    上传接口写的是磁盘，一个 "../" 就能写到下载目录外面去。
    """
    text = (name or "").strip()
    text = os.path.basename(text)          # 去掉任何目录成分
    text = _BAD_NAME.sub("_", text)
    text = text.strip(" .")                # Windows 上结尾的点和空格会被吃掉
    if not text or text in (".", ".."):
        raise HTTPException(status_code=400, detail="文件名不合法")
    if len(text) > 200:
        text = text[:200]
    return text


def _ensure_dir(parent, relative):
    """按 folder upload 传来的相对路径，逐级建目录。"""
    current = parent
    for part in (relative or "").replace("\\", "/").split("/"):
        if not part:
            continue
        current = current / _safe_name(part)
        current.mkdir(exist_ok=True)
    return current


@router.post("/upload")
async def upload_file(
    path: str = Query("", description="目标目录（相对下载根目录）"),
    relative: str = Query("", description="保留的子目录结构，用于文件夹上传"),
    file: UploadFile = File(...),
):
    """把用户电脑上的一个文件传到服务器。

    一次一个文件：浏览器端可以按文件报进度、失败只重传那一个。
    文件夹上传时前端把 webkitRelativePath 放进 relative，这里按目录结构落盘。
    """
    root = _root()
    parent = _resolve(path)
    if not parent.is_dir():
        raise HTTPException(status_code=400, detail="目标目录不存在")

    name = _safe_name(file.filename or "upload.bin")

    # folder upload：先在目标目录下还原子目录
    folder = _ensure_dir(parent, relative)
    if folder != root and root not in folder.parents and folder != parent:
        raise HTTPException(status_code=400, detail="路径越界")

    target = folder / name
    if target.exists():
        raise HTTPException(status_code=409, detail="同名文件已存在：%s" % name)

    # 先写临时文件，成功后再改名 —— 中途断开不会留下半个文件冒充成品
    temp = target.with_name(target.name + ".uploading")
    written = 0
    try:
        with open(temp, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="文件超过上限 %.0f GB" % (MAX_UPLOAD_BYTES / 1024 ** 3))
                out.write(chunk)
        os.replace(temp, target)
    except HTTPException:
        temp.unlink(missing_ok=True)
        raise
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="写入失败：%s" % exc)

    return {
        "ok": True,
        "name": name,
        "path": _rel(target),
        "size": written,
    }


@router.post("/mkdir", status_code=201)
def make_dir(path: str = Query("", description="建在哪个目录下"), name: str = Query(...)):
    """新建文件夹。"""
    parent = _resolve(path)
    if not parent.is_dir():
        raise HTTPException(status_code=400, detail="父目录不存在")

    folder = parent / _safe_name(name)
    if folder.exists():
        raise HTTPException(status_code=409, detail="同名文件夹已存在")

    try:
        folder.mkdir()
    except OSError as exc:
        raise HTTPException(status_code=500, detail="创建失败：%s" % exc)

    return {"ok": True, "name": folder.name, "path": _rel(folder)}


@router.post("/move")
def move_entry(path: str = Query(..., description="要移动的文件/文件夹（相对下载根目录）"),
               to: str = Query("", description="目标目录（相对下载根目录）")):
    """把一个文件或文件夹移到另一个目录。

    只允许下载根目录内部的移动：`path` 和 `to` 都走 `_resolve`，越界直接 400。
    目标目录已有同名项目时拒绝而不是覆盖 —— 覆盖一个同名文件是不可逆的数据丢失，
    让用户自己先删或改名更安全。
    """
    root = _root()
    source = _resolve(path)
    destination_dir = _resolve(to)

    if source == root:
        raise HTTPException(status_code=400, detail="不能移动下载根目录")
    if not source.exists():
        raise HTTPException(status_code=404, detail="路径不存在")
    if not destination_dir.is_dir():
        raise HTTPException(status_code=400, detail="目标目录不存在")
    if source.parent == destination_dir:
        raise HTTPException(status_code=400, detail="它已经在这个目录里了")

    target = destination_dir / source.name

    # 目录不能移进它自己或它的子孙目录里，否则 shutil.move 会边搬边递归，
    # 轻则报错，重则把目录搬丢。
    if source.is_dir() and (target == source or source in target.parents):
        raise HTTPException(status_code=400, detail="不能把文件夹移动到它自己里面")

    if target.exists():
        raise HTTPException(
            status_code=409, detail="目标目录已有同名文件或文件夹：%s" % source.name)

    try:
        shutil.move(str(source), str(target))
    except OSError as exc:
        raise HTTPException(status_code=500, detail="移动失败：%s" % exc)

    return {"ok": True, "name": target.name, "path": _rel(target)}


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
def clean_cache(force: bool = Query(False)):
    """清理分片缓存（分片 + 续传元数据）。

    之前的实现有两个坑，都是真出过问题的：
    1. 把整个 .cache 删掉，连 `.cache/archive/` 里正在传输的临时 ZIP 一起删了
       —— 用户正在下载的压缩包会当场中断。
    2. 只挡住了"运行中"的任务，暂停中的任务分片被静默删掉，续传进度直接丢失。

    现在的语义：**只清理没有任务引用的缓存**。
    还有任务（运行中、暂停、失败待重试）指向哪些工作目录，就保留哪些；
    其余（对应任务已被删除/取消后的残留）才清掉。
    `force=true` 才整锅端，但仍然绕开 archive。
    """
    from app.db import repository as repo
    from app.engines.http import work_dir_for

    cache = _cache_dir()
    if not cache.is_dir():
        return {"ok": True, "removed": {"size": 0, "files": 0}, "kept": 0, "forced": force}

    # 哪些工作目录还有任务在用：按 save_path 的文件名反推出目录名
    keep = set()
    if not force:
        for task in repo.list_tasks():
            if task.status in ("completed", "cancelled"):
                continue
            if not task.save_path:
                continue
            keep.add(Path(work_dir_for(str(cache), os.path.basename(task.save_path))).name)

    removed_size = 0
    removed_files = 0
    kept_dirs = 0

    for entry in list(cache.iterdir()):
        # 归档临时目录永远不动：里面是正在发给浏览器的 ZIP
        if entry.name == ARCHIVE_DIRNAME:
            continue
        if entry.is_dir():
            if entry.name in keep:
                kept_dirs += 1
                continue
            for current, _dirs, names in os.walk(entry):
                for name in names:
                    try:
                        removed_size += os.path.getsize(os.path.join(current, name))
                    except OSError:
                        continue
                    removed_files += 1
            shutil.rmtree(entry, ignore_errors=True)
        else:
            try:
                removed_size += entry.stat().st_size
                entry.unlink()
                removed_files += 1
            except OSError:
                continue

    # 都清空了就把 .cache 也收掉（archive 或保留目录还在时 rmdir 会失败，无妨）
    try:
        os.rmdir(cache)
    except OSError:
        pass

    return {
        "ok": True,
        "removed": {"size": removed_size, "files": removed_files},
        "kept": kept_dirs,
        "forced": force,
    }


def _is_link(path):
    """符号链接或 Windows 目录联接（junction）。

    junction 不需要管理员权限就能建，是更现实的逃逸手段；
    `os.path.islink` 对 junction 返回 False，必须单独判断（3.12 起有 isjunction）。
    """
    try:
        if os.path.islink(path):
            return True
        checker = getattr(os.path, "isjunction", None)
        if checker is not None and checker(path):
            return True
    except OSError:
        return True
    return False


def _collect_archive_entries(targets):
    """把选中的路径展开成 (磁盘路径, 包内路径) 列表。

    目录会递归展开并保留相对结构；单个文件用文件名当包内路径
    （否则下载一个文件，包里会带着一长串目录）。
    """
    root = _root()
    entries = []
    single = len(targets) == 1

    def _safe(full):
        """展开出来的每一项都要重新校验。

        `_resolve` 只校验了用户"选中"的那一层。目录一旦递归展开，
        里面可能藏着指向外部的符号链接/目录联接 —— 直接把链接目标读进
        压缩包，就等于让人从下载目录里读出服务器上任意文件。
        这里一律跳过链接，并要求解析后的真实路径仍在根目录内。
        """
        try:
            if _is_link(full):
                return None
            real = full.resolve()
        except OSError:
            return None
        if real != root and root not in real.parents:
            return None
        return real

    for target in targets:
        if _is_link(target):
            continue
        if target.is_dir():
            for current, dirs, names in os.walk(target):
                dirs[:] = [d for d in dirs
                           if not _is_link(os.path.join(current, d))]
                for name in names:
                    full = Path(current) / name
                    safe = _safe(full)
                    if safe is None:
                        continue
                    try:
                        arc = full.relative_to(root).as_posix()
                    except ValueError:
                        continue
                    entries.append((safe, arc))
        else:
            safe = _safe(target)
            if safe is None:
                raise HTTPException(status_code=400, detail="选中的文件不是普通文件")
            arc = target.name if single else _rel(target)
            entries.append((safe, arc))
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
