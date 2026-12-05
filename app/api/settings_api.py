"""配置接口 + 镜像站测速。"""

import re
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.core import mailer
from app.core import settings_store as store
from app.engines import http as engine

router = APIRouter(prefix="/api/settings", tags=["settings"])

# 允许通过 Web 修改的键（password_hash 等敏感字段不在里面）
EDITABLE = {
    "access_mode", "access_cidrs", "mirrors",
    "threads", "block_mb", "max_tasks_http", "max_tasks_bt", "retries",
    "max_tasks_cloud", "cloud_threads",
    "reserve_ratio", "download_dir", "trust_proxy",
    "theme_background", "theme_color",
    # B 站：0 = 自动（登录了要最高档，没登录 480P）
    "bili_qn",
    # BT
    "bt_port", "bt_dht", "bt_dht_nodes", "bt_upload_limit_kb",
    "bt_connections_limit", "bt_seed_after_finish",
    "bt_trackers", "bt_metadata_timeout",
    # 邮件提醒
    "mail_enabled", "mail_host", "mail_port", "mail_security",
    "mail_username", "mail_password", "mail_from", "mail_to",
    "mail_on_complete", "mail_on_fail", "mail_batch_window",
}

INT_KEYS = (
    "threads", "block_mb", "max_tasks_http", "max_tasks_bt", "retries",
    "max_tasks_cloud", "cloud_threads",
    "bt_port", "bt_upload_limit_kb", "bt_connections_limit",
    "bt_metadata_timeout",
    "mail_port", "mail_batch_window",
)

# 这几个键的 0 是有语义的，不能被 max(1) 抬成 1：
#   bt_upload_limit_kb = 0  → 不限速（settings_store 的注释就是这么写的）
#   retries            = 0  → 不重试
#   mail_batch_window  = 0  → 尽快合并发送
# 一律 max(1) 的后果很难查：用户设了 0（想不限速），实际被写成 1 KB/s，
# 上行几乎为零 → BT 换不到下载 → 表现为"网速正常但 BT 永远下不动"。
INT_KEYS_MIN_0 = ("bt_upload_limit_kb", "retries", "mail_batch_window")

BOOL_KEYS = ("bt_dht", "bt_seed_after_finish", "trust_proxy",
             "mail_enabled", "mail_on_complete", "mail_on_fail")

VALID_ACCESS_MODES = {"private", "any", "custom"}
VALID_MAIL_SECURITY = {"ssl", "starttls", "none"}

# 背景图只接受本程序上传的图片地址。不校验的话，用户能把任何 URL
# （包括外部站点、甚至是 /api/... 这种会被浏览器当资源请求的地址）
# 塞进来，变成一个开放重定向/SSRF 的小口子。
THEME_COLOR_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

THEME_BACKGROUND_RE = re.compile(r"^/uploads/[0-9a-f]{32}\.(png|jpg|webp)$")

# 测速用一个稳定的公开文件，只读 1 个字节，几乎不耗流量
TEST_TARGET = ("https://github.com/cli/cli/releases/download/"
               "v2.106.0/gh_2.106.0_macOS_amd64.zip")


@router.get("")
def get_settings():
    data = store.public()
    data["password_set"] = bool(store.get("password_hash"))
    # 最近一次发信的结果，界面用来显示"上次发送成功/失败"
    data["mail_last_result"] = mailer.notifier.last_result
    return data


class SettingsUpdate(BaseModel):
    values: dict


@router.put("")
def update_settings(body: SettingsUpdate):
    values = dict(body.values or {})
    for key in values:
        if key not in EDITABLE:
            raise HTTPException(status_code=400, detail="不可修改的配置项: %s" % key)

    if "access_mode" in values and values["access_mode"] not in VALID_ACCESS_MODES:
        raise HTTPException(status_code=400, detail="access_mode 只能是 private/any/custom")

    if "access_cidrs" in values:
        import ipaddress
        bad = []
        for cidr in str(values["access_cidrs"]).split(","):
            cidr = cidr.strip()
            if not cidr:
                continue
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError:
                bad.append(cidr)
        if bad:
            raise HTTPException(status_code=400,
                                detail="这些网段格式不对: %s" % ", ".join(bad))

    if "mirrors" in values:
        mirrors = values["mirrors"]
        if not isinstance(mirrors, list):
            raise HTTPException(status_code=400, detail="mirrors 必须是列表")
        values["mirrors"] = [m.strip().rstrip("/") + "/"
                             for m in mirrors if str(m).strip().startswith("http")]

    if "theme_color" in values:
        color = str(values["theme_color"] or "").strip() or "default"
        # 配色表在前端（theme.ts 的 COLOR_THEMES），后端不重复维护名单，
        # 但格式必须约束住，免得奇怪的东西被写进样式变量
        if not THEME_COLOR_RE.match(color):
            raise HTTPException(status_code=400, detail="配色 id 不合法")
        values["theme_color"] = color

    if "theme_background" in values:
        background = str(values["theme_background"] or "").strip()
        if background and not THEME_BACKGROUND_RE.match(background):
            raise HTTPException(
                status_code=400,
                detail="背景图必须是本程序上传的图片（在设置页上传后再选择）")
        values["theme_background"] = background

    if "bili_qn" in values:
        try:
            qn = int(values["bili_qn"])
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="B 站画质必须是整数")
        # 0 = 自动；其余是 B 站 playurl 的 qn（16=360P … 127=8K）
        if qn != 0 and not (16 <= qn <= 127):
            raise HTTPException(status_code=400, detail="B 站画质取值不合法")
        values["bili_qn"] = qn

    for key, value in values.items():
        if key in INT_KEYS_MIN_0:
            try:
                # 0 有语义（不限速 / 不重试 / 尽快合并），只挡住负数
                values[key] = max(0, int(value))
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="%s 必须是整数" % key)
        elif key in INT_KEYS:
            try:
                values[key] = max(1, int(value))
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="%s 必须是整数" % key)
        elif key in BOOL_KEYS:
            values[key] = bool(value)

    if "bt_port" in values and not (1 <= values["bt_port"] <= 65535):
        raise HTTPException(status_code=400, detail="BT 端口必须在 1-65535 之间")

    if "mail_security" in values:
        security = str(values["mail_security"] or "").lower()
        if security not in VALID_MAIL_SECURITY:
            raise HTTPException(status_code=400,
                                detail="邮件加密方式只能是 ssl / starttls / none")
        values["mail_security"] = security

    if "mail_port" in values and not (1 <= values["mail_port"] <= 65535):
        raise HTTPException(status_code=400, detail="SMTP 端口必须在 1-65535 之间")

    if "mail_to" in values:
        text = str(values["mail_to"] or "").strip()
        if text:
            try:
                mailer.parse_addresses(text)
            except mailer.MailError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        values["mail_to"] = text

    # 前端拿到的是掩码；原样提交回来时不要覆盖掉真正的授权码
    if values.get("mail_password") == "********":
        values.pop("mail_password", None)

    if "bt_dht_nodes" in values:
        import re as _re
        nodes = str(values["bt_dht_nodes"] or "").strip()
        for node in [n.strip() for n in nodes.split(",") if n.strip()]:
            if not _re.match(r"^[^\s:]+:\d{1,5}$", node):
                raise HTTPException(
                    status_code=400,
                    detail="DHT 节点格式应为 host:port，例如 1.2.3.4:6881")
        values["bt_dht_nodes"] = nodes

    store.put_many(values)
    return get_settings()


@router.post("/mail/test")
def test_mail():
    """立刻发一封测试邮件。同步等结果，界面能直接显示哪里配错了。"""
    return mailer.notifier.send_test()


@router.post("/mail/flush")
def flush_mail():
    """把攒着的通知立刻发出去（不想等合并窗口时用）。"""
    mailer.notifier.flush()
    return {"ok": True, "last": mailer.notifier.last_result}


class MirrorTest(BaseModel):
    prefix: str


@router.post("/mirrors/test")
def test_mirror(body: MirrorTest):
    """测一个镜像前缀：能不能用、支不支持 Range、多久响应。"""
    prefix = (body.prefix or "").strip()
    if not prefix.startswith("http"):
        raise HTTPException(status_code=400, detail="镜像地址必须是 http(s) 开头")
    if not prefix.endswith("/"):
        prefix += "/"

    started = time.time()
    try:
        info = engine.probe(prefix + TEST_TARGET, timeout=10)
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200], "prefix": prefix}

    return {
        "prefix": prefix,
        "ok": bool(info.get("ok")),
        "status": info.get("status"),
        "range": info.get("range"),
        "total": info.get("total"),
        "elapsed_ms": int((time.time() - started) * 1000),
        "error": info.get("error", ""),
    }
