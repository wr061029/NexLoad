"""登录 / 登出 / 改密码。

单用户单密码：没有用户名，输对密码就进。
"""

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api import deps
from app.core import settings_store as store
from app.security import password as pw
from app.security import sessions

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    password: str


class PasswordBody(BaseModel):
    old: str
    new: str


@router.get("/status")
def status(request: Request):
    token = deps.request_token(request)
    return {
        "authenticated": sessions.lookup(token) is not None,
        "password_set": bool(store.get("password_hash")),
    }


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response):
    ip = deps.client_ip(request)

    wait = deps.login_blocked(ip)
    if wait:
        return JSONResponse({"detail": "尝试过多，请 %d 秒后再试" % wait},
                            status_code=429)

    hashed = store.get("password_hash")
    if not hashed:
        return JSONResponse({"detail": "尚未设置密码"}, status_code=503)

    if not pw.verify_password(body.password, hashed):
        deps.note_failure(ip)
        return JSONResponse({"detail": "密码错误"}, status_code=401)

    deps.clear_failures(ip)
    token = sessions.create(ip=ip, user_agent=request.headers.get("user-agent", ""))
    response.set_cookie(
        key=sessions.COOKIE_NAME,
        value=token,
        max_age=sessions.SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return {"ok": True}


@router.post("/logout")
def logout(request: Request, response: Response):
    token = deps.request_token(request)
    sessions.revoke(token)
    response.delete_cookie(sessions.COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/password")
def change_password(body: PasswordBody):
    hashed = store.get("password_hash")
    if not pw.verify_password(body.old, hashed):
        return JSONResponse({"detail": "原密码错误"}, status_code=401)

    try:
        new_hash = pw.hash_password(body.new)
    except pw.WeakPassword as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)

    store.put("password_hash", new_hash)
    sessions.revoke_all()      # 改密码后所有设备重新登录
    return {"ok": True}
