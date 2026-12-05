"""B 站视频的"下载前先看一眼"接口。

为什么不直接建任务让任务自己去解析：用户点「下载」之前应该能看到
标题、时长、画质和要下多少字节。先解析一次给界面用，真正下载时任务层
会再解析一次 —— 直链两小时就过期，拿预览阶段的地址去下是在赌运气。

下载仍然走 `POST /api/tasks`：B 站任务和别的任务一样进队列、进进度卡片，
不另建一套任务系统。
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.engines import bili as bili_engine

router = APIRouter(prefix="/api/bili", tags=["bili"])


class ProbeBody(BaseModel):
    url: str
    # 多 P 视频指定第几个分 P，从 1 开始
    page: int = 1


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

    try:
        media = bili_engine.preview(
            bili_engine.extract(text), page=max(1, int(body.page or 1)))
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
    }