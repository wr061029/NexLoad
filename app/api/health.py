"""健康检查。

故意只回一个状态词：这个接口免认证，不能泄露版本、路径、任务数量。
"""

from fastapi import APIRouter

router = APIRouter()


@router.get("/api/health")
def health():
    return {"status": "ok"}
