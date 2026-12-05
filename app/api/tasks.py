"""任务接口。"""

import libtorrent as lt
from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from app.core import phases, registry, states
from app.core.task_manager import manager
from app.db import repository as repo
from app.engines import bili as bili_engine
from app.engines import bt as bt_engine

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

# .torrent 文件上限：正常种子几百 KB，给足余量
MAX_TORRENT_BYTES = 10 * 1024 * 1024


class TaskCreate(BaseModel):
    url: str
    threads: int | None = None
    priority: int = 50
    save_dir: str | None = None
    insecure: bool = False


def _task_or_404(task_id):
    task = repo.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


def _with_progress(task):
    data = repo.to_dict(task)
    live = registry.get(task.id)
    if live:
        data["downloaded"] = max(data["downloaded"], live["done"])
        data["speed"] = round(live.get("speed", 0.0), 1)
    else:
        data["speed"] = 0.0
    data["allowed_events"] = states.events_for(task.status)

    # 探测阶段（还没定下从哪个源下）、B 站的合并阶段都处在 downloading，
    # 但此时字节并不在动。给前端一个明确的信号，别显示成"卡在 0%/100%"。
    data["phase"] = phases.phase_of(task, live)

    return data


def _check_save_dir(save_dir):
    """保存目录必须在下载根目录之内。

    这是接口层唯一的路径校验：引擎拿到路径就直接写盘，这里放过去
    就等于允许把文件写到任意目录。
    """
    if not save_dir:
        return save_dir
    import os

    from app.core import settings_store as store

    root = os.path.abspath(store.get("download_dir"))
    target = os.path.abspath(save_dir)
    if target != root and not target.startswith(root + os.sep):
        raise HTTPException(
            status_code=400,
            detail="保存目录必须在下载根目录之内（要换磁盘请改设置里的下载目录）")
    return save_dir


@router.get("")
def list_tasks():
    return {"items": [_with_progress(t) for t in repo.list_tasks()]}


@router.post("", status_code=201)
def create_task(body: TaskCreate):
    url = (body.url or "").strip()
    lowered = url.lower()

    if lowered.startswith("magnet:"):
        try:
            params = lt.parse_magnet_uri(url)
        except Exception:
            raise HTTPException(status_code=400, detail="磁力链接格式不对")

        info_hash = str(getattr(params.info_hashes, "v1", "") or "")
        # 用 dn= 里的种子名，别拿整条 magnet 当任务名（界面上会是一长串）
        display_name = (params.name or "").strip()
        if not display_name:
            display_name = "磁力任务 %s" % (info_hash[:8] or "")

        task_id = manager.create(
            url,
            priority=body.priority,
            save_dir=body.save_dir,
            protocol="bt",
            magnet=url,
            name=display_name,
            info_hash=info_hash,
        )
        return _with_progress(_task_or_404(task_id))

    if bili_engine.looks_like(url):
        # 解析放到工作线程里，接口立刻返回：BV → 标题/画质要请求几次 B 站
        # 接口，放在这里会让"添加任务"卡一两秒，网络差的时候更久。
        task_id = manager.create(
            url,
            threads=body.threads,
            priority=body.priority,
            save_dir=_check_save_dir(body.save_dir),
            protocol="bili",
        )
        return _with_progress(_task_or_404(task_id))

    if not lowered.startswith(("http://", "https://")):
        raise HTTPException(status_code=400,
                            detail="只支持 http/https 地址、磁力链接、.torrent 文件或 B 站视频链接")

    task_id = manager.create(
        url,
        threads=body.threads,
        priority=body.priority,
        save_dir=_check_save_dir(body.save_dir),
        insecure=body.insecure,
    )
    return _with_progress(_task_or_404(task_id))


@router.post("/torrent", status_code=201)
async def create_bt_task(file: UploadFile = File(...),
                         priority: int = 50):
    """上传 .torrent 文件创建 BT 任务。

    这里先自己解析一遍而不是直接丢给引擎，是为了在「建任务」这一刻就把
    坏种子和危险路径挡住 —— 建完之后再失败，用户还得手动删任务。
    """
    data = await file.read(MAX_TORRENT_BYTES + 1)
    if not data:
        raise HTTPException(status_code=400, detail="空文件")
    if len(data) > MAX_TORRENT_BYTES:
        raise HTTPException(status_code=413, detail="种子文件不能超过 10MB")

    try:
        info = lt.torrent_info(lt.bdecode(data))
    except Exception:
        raise HTTPException(status_code=400, detail="不是有效的 .torrent 文件")

    try:
        storage = info.files()
        paths = [storage.file_path(i) for i in range(storage.num_files())]
        bt_engine.check_file_paths(paths)
    except bt_engine.TorrentPathError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="读取种子文件列表失败：%s" % exc)

    task_id = manager.create(
        "torrent:%s" % info.name(),
        priority=priority,
        protocol="bt",
        torrent_blob=data,
        name=info.name(),
        total_size=int(info.total_size()),
        file_count=len(paths),
    )
    return _with_progress(_task_or_404(task_id))


@router.get("/{task_id}")
def get_task(task_id: int):
    task = _task_or_404(task_id)
    data = _with_progress(task)
    data["events"] = [
        {"ts": e.ts.isoformat(sep=" ", timespec="seconds") if e.ts else None,
         "level": e.level, "message": e.message}
        for e in repo.list_events(task_id, 100)
    ]
    return data


@router.post("/{task_id}/{action}")
def act(task_id: int, action: str):
    _task_or_404(task_id)

    handlers = {
        "pause": manager.pause,
        "resume": manager.resume,
        "cancel": manager.cancel,
        "retry": manager.retry,
    }
    handler = handlers.get(action)
    if handler is None:
        raise HTTPException(status_code=400, detail="未知操作: %s" % action)

    try:
        handler(task_id)
    except states.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except LookupError:
        raise HTTPException(status_code=404, detail="任务不存在")

    return _with_progress(_task_or_404(task_id))


@router.delete("/{task_id}")
def delete_task(task_id: int, delete_files: bool = False):
    try:
        manager.delete(task_id, delete_files=delete_files)
    except LookupError:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"ok": True}
