"""B 站视频的"下载前先看一眼"接口。

为什么不直接建任务让任务自己去解析：用户点「下载」之前应该能看到
标题、时长、画质和要下多少字节。先解析一次给界面用，真正下载时任务层
会再解析一次 —— 直链两小时就过期，拿预览阶段的地址去下是在赌运气。

下载仍然走 `POST /api/tasks`：B 站任务和别的任务一样进队列、进进度卡片，
不另建一套任务系统。合集用 `POST /api/bili/tasks` 批量建，一集一个任务。
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core import settings_store as store
from app.core.task_manager import manager
from app.db import repository as repo
from app.engines import bili as bili_engine

router = APIRouter(prefix="/api/bili", tags=["bili"])

# 一次最多建多少个任务。150 集的合集已经很大了；给到 200 是留余量，
# 同时挡住"一次把几千集全塞进队列"这种会拖垮调度器的请求。
MAX_BATCH = 200


class ProbeBody(BaseModel):
    url: str
    # 多 P 视频指定第几个分 P，从 1 开始
    page: int = 1


class EpisodeIn(BaseModel):
    url: str
    title: str = ""


class TasksBody(BaseModel):
    items: list[EpisodeIn]
    priority: int = 50


def _collection(collection):
    """合集信息转成接口结构，顺手给每集补一个人看的时长。"""
    if not collection:
        return None
    episodes = [
        {
            "bvid": item.get("bvid") or "",
            "title": item.get("title") or "",
            "duration": item.get("duration") or 0,
            "duration_text": bili_engine.duration_text(item.get("duration")),
        }
        for item in collection.get("episodes") or []
    ]
    return {
        "id": collection.get("id"),
        "title": collection.get("title") or "",
        "count": len(episodes),
        "episodes": episodes,
    }


# ------------------------------------------------------------------ 扫码登录
#
# 二维码内容在服务端拿，图片由前端画：B 站给的是"要编码进二维码的 URL"，
# 不是图片文件。会话凭据（SESSDATA 等）只在轮询成功那一刻出现在 Set-Cookie 里，
# 这里把它存进 settings，之后解析/下 CDN 都用它。

@router.post("/login/qr")
def login_qr():
    try:
        data = bili_engine.qr_generate()
    except bili_engine.BiliError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"url": data["url"], "key": data["key"]}


@router.get("/login/qr/{key}")
def login_poll(key: str):
    try:
        result = bili_engine.qr_poll(key)
    except bili_engine.BiliError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    status = result["status"]
    if status != "success":
        return {"status": status, "message": result["message"]}

    cookies = result.get("cookies") or {}
    if not cookies.get("SESSDATA"):
        return {"status": "error", "message": "登录成功但没拿到 SESSDATA，请重试"}

    cookie = "; ".join("%s=%s" % (name, value) for name, value in cookies.items())

    try:
        user = bili_engine.account(cookie)
    except bili_engine.BiliError as exc:
        return {"status": "error", "message": "获取账号信息失败：%s" % exc}

    if not user["logged_in"]:
        return {"status": "error", "message": "Cookie 无效，请重新扫码"}

    store.put("bili_cookie", cookie)
    store.put("bili_user", user)
    return {"status": "success", "user": user}


@router.get("/login/state")
def login_state():
    cookie = store.get("bili_cookie", "") or ""
    user = store.get("bili_user", {}) or {}
    return {"logged_in": bool(cookie), "user": user if cookie else None}


@router.post("/login/logout")
def login_logout():
    store.put("bili_cookie", "")
    store.put("bili_user", {})
    return {"ok": True}


# ------------------------------------------------------------------ 预览 / 批量


def _bili_login():
    """当前登录态 + 默认画质，预览和任务共用同一套取值。"""
    cookie = store.get("bili_cookie", "") or ""
    qn = store.get_int("bili_qn", 0) or None
    return cookie, qn


@router.post("/probe")
def probe(body: ProbeBody):
    text = (body.url or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="先粘贴视频链接或 BV 号")

    if not bili_engine.looks_like(text):
        raise HTTPException(
            status_code=400,
            detail="认不出这是 B 站视频：支持视频链接、b23.tv 短链、BV / av 号",
        )

    cookie, qn = _bili_login()
    try:
        media = bili_engine.preview(
            bili_engine.extract(text),
            page=max(1, int(body.page or 1)),
            qn=qn,
            cookie=cookie,
        )
    except bili_engine.BiliError as exc:
        # 引擎的报错是给人看的（番剧不支持、要登录、视频没了），原样透传
        raise HTTPException(status_code=400, detail=str(exc))

    return {
        "bvid": media.get("bvid"),
        "aid": media.get("aid"),
        "title": media.get("title") or "",
        "author": media.get("author") or "",
        "cover": media.get("cover") or "",
        "part_title": media.get("part_title") or "",
        "page": media.get("page") or 1,
        "page_count": media.get("page_count") or 1,
        "duration": media.get("duration") or 0,
        "duration_text": media.get("duration_text") or "",
        "quality": media.get("quality") or 0,
        "quality_name": media.get("quality_name") or "",
        "quality_capped": bool(media.get("quality_capped")),
        "codec": media.get("codec") or "",
        "video_size": media.get("video_size") or 0,
        "audio_size": media.get("audio_size") or 0,
        "total_size": media.get("total_size") or 0,
        "ffmpeg_ready": bool(media.get("ffmpeg_ready")),
        "collection": _collection(media.get("collection")),
    }


@router.post("/tasks", status_code=201)
def create_tasks(body: TasksBody):
    """批量建 B 站任务（合集里勾中的那些集）。

    一集一个任务，不做一个"合集任务"：暂停、取消、重试、进度都是按集
    独立操作的，硬塞进一个任务反而不好管。
    """
    if not body.items:
        raise HTTPException(status_code=400, detail="没有选中任何视频")
    if len(body.items) > MAX_BATCH:
        raise HTTPException(
            status_code=400,
            detail="一次最多添加 %d 个视频" % MAX_BATCH)

    normalized = []
    seen = set()
    for item in body.items:
        text = bili_engine.extract(item.url)
        if not text or not bili_engine.looks_like(text):
            continue
        if text in seen:
            # 同一个视频在选中列表里出现两次（分P / 手滑），只建一个任务
            continue
        seen.add(text)
        title = bili_engine.safe_name(item.title) if item.title else ""
        normalized.append((text, title))

    if not normalized:
        raise HTTPException(status_code=400, detail="选中的内容里没有可下载的 B 站视频")

    existing = repo.active_sources([url for url, _ in normalized])
    created = []
    for url, title in normalized:
        if url in existing:
            continue
        created.append(manager.create(
            url,
            protocol="bili",
            name=title[:255],
            priority=max(0, min(100, int(body.priority))),
        ))

    return {
        "created": len(created),
        "skipped": len(normalized) - len(created),
        "ids": created,
    }