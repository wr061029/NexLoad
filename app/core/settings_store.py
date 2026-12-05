"""配置读写：数据库里存，内存里缓存。

默认值就是"能直接跑"的那套；Web 设置页改的就是这里。
"""

import json
import threading

from app.config import settings as cfg
from app.db import repository as repo

# 敏感字段：绝不出现在 API 的读接口里
SECRET_KEYS = {"password_hash", "bili_cookie"}

DEFAULTS = {
    # 访问控制：private = 只允许局域网；any = 允许所有来源；custom = 自定义网段
    "access_mode": "private",
    "access_cidrs": "",
    # GitHub 镜像池
    "mirrors": list(cfg.mirrors),
    # 下载
    "threads": 8,
    "block_mb": 8,
    # 并发槽按协议分开：BT 任务动辄跑几小时，和 HTTP 共用槽会把小任务饿死
    "max_tasks_http": 2,
    "max_tasks_bt": 2,
    # 网盘单独一组：并发拉满是风控/封号的高危动作（115 尤其严），
    # 而且离线下载本来就慢，稳比快重要
    "max_tasks_cloud": 2,
    "cloud_threads": 2,
    "retries": 3,
    "reserve_ratio": 0.1,
    "download_dir": cfg.download_dir,
    # 是否信任 X-Forwarded-For。Docker + nginx 下要打开，直接对外时必须关闭，
    # 否则任何人伪造这个头就能绕过网段白名单。
    "trust_proxy": False,
    # 面板背景图：空字符串 = 不设。值必须是 /uploads/ 下已上传的图片地址。
    "theme_background": "",
    # 配色方案 id，见前端 web/src/theme.ts 里的 COLOR_THEMES
    "theme_color": "default",
    # ---- BT ----
    "bt_port": 6881,
    # DHT / PEX / LSD：公开种子靠它找 peer；私有种子 libtorrent 会自动忽略
    "bt_dht": True,
    # 留空则用 libtorrent 内置的引导节点（基本都在国外，国内常连不上）
    "bt_dht_nodes": "",
    # 上传限速，KB/s。0 表示不限。BT 协议一定要上传才换得到下载，
    # 完全不给上限会把上行打满，局域网里别的设备就卡了。
    "bt_upload_limit_kb": 512,
    "bt_connections_limit": 200,
    # 下完之后是否继续做种。默认关：这是下载器不是做种机。
    "bt_seed_after_finish": False,
    # 磁力链接没带 tracker 时补的公共 tracker（逗号分隔）。
    # 很多站点给的磁力只有 xt/dn/xl，不带 tr=，那时只能靠 DHT 找 peer。
    # 这份列表是 2026-11 在真实网络下逐条 announce 验证过的（见
    # scripts/probe_trackers.py），死了的就删、不照抄网上的清单。
    "bt_trackers": (
        # UDP：量大、开销小，优先
        "udp://tracker.qu.ax:6969/announce,"
        "udp://tracker.opentrackr.org:1337/announce,"
        "udp://tracker-udp.gbitt.info:80/announce,"
        "udp://open.stealth.si:80/announce,"
        "udp://tracker.torrent.eu.org:451/announce,"
        "udp://tracker.wildkat.net:6969/announce,"
        "udp://open.demonii.com:1337/announce,"
        "udp://tracker.opentrackr.com:6969/announce,"
        "udp://tracker2.dler.org:80/announce,"
        "udp://tr4ck3r.duckdns.org:6969/announce,"
        "udp://ns575949.ip-51-222-82.net:6969/announce,"
        "udp://tracker.torrents.observer:80/announce,"
        # HTTP/HTTPS：UDP 被运营商掐掉时的备胎，也能穿透只放 443 的网络
        "http://tracker.dhitechnical.com:6969/announce,"
        "http://tracker.dler.com:6969/announce,"
        "https://tracker.nekomi.cn:443/announce,"
        "http://tracker.renfei.net:8080/announce,"
        "https://004430.xyz:443/announce,"
        "http://tracker.mywaifu.best:6969/announce,"
        "http://bt1.archive.org:6969/announce,"
        "https://tracker.7471.top:443/announce"
    ),
    # 等不到种子元数据的容忍时长（秒）。冷门种子做种的人可能很久才上线，
    # 等太短会误判成失败。
    "bt_metadata_timeout": 600,

    # ---- B 站 ----
    # 0 = 自动：登录了要最高档，没登录只能 480P（bili 引擎自己决定）
    "bili_qn": 0,

    # ---- 邮件提醒 ----
    "mail_enabled": False,
    "mail_host": "smtp.qq.com",
    "mail_port": 465,
    # ssl = 465 直连加密；starttls = 587 先明文再升级；none = 内网明文
    "mail_security": "ssl",
    "mail_username": "",
    "mail_password": "",
    "mail_from": "",
    # 多个收件人用逗号分隔
    "mail_to": "",
    "mail_on_complete": True,
    "mail_on_fail": True,
    # 一批任务在这个窗口内完成就合并成一封 —— 批量下载不该刷几十封邮件
    "mail_batch_window": 30,
}

_lock = threading.RLock()
_cache = None


def load(force=False):
    """从数据库读全部配置。缺的键用默认值补。"""
    global _cache
    with _lock:
        if _cache is not None and not force:
            return dict(_cache)

        raw = repo.all_settings()
        data = dict(DEFAULTS)
        for key, text in raw.items():
            try:
                data[key] = json.loads(text)
            except (TypeError, ValueError):
                data[key] = text

        # 兼容旧类型：线程数之类必须是数字
        _cache = data
        return dict(data)


def reload():
    return load(force=True)


def reset():
    global _cache
    with _lock:
        _cache = None


def get(key, default=None):
    data = load()
    return data.get(key, DEFAULTS.get(key, default))


def get_int(key, default=None):
    try:
        return int(get(key, default))
    except (TypeError, ValueError):
        return int(default or 0)


def get_float(key, default=None):
    try:
        return float(get(key, default))
    except (TypeError, ValueError):
        return float(default or 0.0)


def get_bool(key, default=False):
    value = get(key, default)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def get_list(key, default=None):
    value = get(key, default)
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return []


def put(key, value):
    repo.set_setting(key, value)
    reload()


def put_many(mapping):
    for key, value in mapping.items():
        repo.set_setting(key, value)
    reload()


def public():
    """给前端看的配置，去掉敏感字段。"""
    data = load()
    out = {k: v for k, v in data.items() if k not in SECRET_KEYS}

    # 邮箱授权码不回明文，但要告诉前端"已经设过了"，
    # 否则用户会以为没保存成功、反复重填。
    out["mail_password_set"] = bool(data.get("mail_password"))
    out["mail_password"] = "********" if out["mail_password_set"] else ""
    return out
