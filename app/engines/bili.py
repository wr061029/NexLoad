"""B 站下载引擎。

它是 NexLoad 里第一个"一个任务对应多份产物"的引擎。DASH 把视频和音频
分成两条独立的流，必须都下完再合并 —— 只下一条的话，出来的片子要么
没声音、要么没画面。所以它的形状和 http 引擎不同：

    http 引擎：一个直链  → 一个文件
    bili 引擎：一个页面  → 两条流 → 合并 → 一个文件

分工（不想把已经写好的东西重写一遍）：
- **元数据**在这里做：BV/av → aid/cid → playurl，需要 WBI 签名
- **两条流**交给 app.engines.http.download_file 下载：断点续传、分块、
  重试、进度都已具备，这里只负责换正确的请求头和汇总进度
- **合并**交给 ffmpeg -c copy：只换容器不转码，几秒完成、画质零损失

刻意不做（和参考实现一致，都是另一个量级的东西）：
登录扫码、4K/8K/杜比/Hi-Res、番剧/课程（PGC/PUGV 是另一套接口和响应）、
弹幕转 ASS、字幕、封面、多 CDN 换源。

两个必须记住的事实（踩过才知道，写在这里免得下次又怀疑代码）：
1. `accept_quality` 是"这个视频有哪些档"，**不是"给你哪档"**。未登录
   上限就是 480P，写 qn=120 也没用。判断实际拿到什么只能看 dash.video[].id。
2. 下 CDN 的流必须带 `Referer: https://www.bilibili.com/` 和桌面 UA，
   否则直接 403；但 **Cookie 不能发给 CDN** —— 那是把 SESSDATA 递给
   边缘节点，完全没必要。
"""

import hashlib
import os
import re
import shutil
import subprocess
import time
import urllib.parse

import requests

from app.engines.http import download_file

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36"
)
REFERER = "https://www.bilibili.com/"
API = "https://api.bilibili.com"
TIMEOUT = 20

# 画质 id → 人话。只用于显示，取值本身是接口事实
QUALITY_NAMES = {
    6: "240P", 16: "360P", 32: "480P", 64: "720P", 74: "720P60",
    80: "1080P", 112: "1080P+", 116: "1080P60", 120: "4K", 125: "HDR",
    126: "杜比视界", 127: "8K",
}
CODEC_NAMES = {7: "AVC/H.264", 12: "HEVC/H.265", 13: "AV1"}
AUDIO_QUALITY_NAMES = {
    30216: "64K", 30232: "132K", 30280: "192K", 30250: "杜比全景声", 30251: "Hi-Res 无损",
}

# 未登录和已登录的默认目标画质。真正给哪档由服务端决定，见模块说明第 1 条
DEFAULT_QN_ANON = 80
DEFAULT_QN_LOGGED_IN = 127

# WBI 的 64 位重排表：把 img_key+sub_key 拼起来后按这个顺序取字符，前 32 位是 mixinKey
MIXIN_TAB = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

# 两条流先落在这个子目录里，合并成功后整个目录删掉。
# 用固定子目录而不是散在下载目录里：合并失败时用户能一眼看到"哪两个文件要合"，
# 而且不会把 .m4s 混进正常的文件列表
WORK_DIRNAME = ".bili"


class BiliError(Exception):
    """接口没按预期返回，或者解析失败。

    消息要能让人自己判断下一步（要登录 / 要大会员 / 视频没了），不吞原因。
    """


# --------------------------------------------------------------------- 输入解析

# 任务入口用来判断"这是不是 B 站的东西"。只认域名和两种裸编号，不做网络请求：
# 用户在添加任务的那一刻就该立刻看到任务，而不是等一次接口往返。
BILI_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn")

# 从"分享文案"里抠链接。B 站 App 复制出来的是一整段：
# 【标题】 https://b23.tv/xxxx 复制打开...
# 所以不能把整段当 URL 去请求，也不能按空白硬切（中文文案里没有空格）。
URL_RE = re.compile(
    r"https?://[^\s\u4e00-\u9fff，。！？；：、（）【】《》“”‘’]+", re.I)


def extract(text):
    """从任意粘贴内容里抠出"B 站能用的那个标识"。

    三种形态：完整链接、b23 短链、裸 BV/av 号。
    抠不出来就原样返回，让 parse_input 去报它自己的错。
    """
    raw = (text or "").strip()
    if not raw:
        return ""

    match = URL_RE.search(raw)
    if match:
        # 句末的英文标点不属于链接
        return match.group(0).rstrip(".,;:!?)]}>'\"")

    match = re.search(r"BV[0-9A-Za-z]{10}", raw)
    if match:
        return match.group(0)

    match = re.search(r"(?<![0-9A-Za-z])av\d{1,12}(?![0-9])", raw, re.I)
    if match:
        return match.group(0)

    return raw


def looks_like(text):
    """这个输入该不该交给 B 站引擎。

    宁可漏判也不要错判：错判会把一个普通 HTTP 链接丢进 B 站引擎，
    报出来的错和用户想下的事完全无关。所以只认域名 + 严格格式的裸编号。

    域名必须按主机名比，不能 `"bilibili.com" in url`：那样
    `https://example.com/?ref=bilibili.com` 和 `notbilibili.com` 都会被误判。
    """
    raw = extract(text)
    if not raw:
        return False

    if "://" in raw:
        host = (urllib.parse.urlsplit(raw).hostname or "").lower()
    else:
        # b23.tv/xxxx 这种省略协议的写法
        host = raw.split("/", 1)[0].lower()

    if host and any(host == known or host.endswith("." + known)
                    for known in BILI_HOSTS):
        return True

    if re.fullmatch(r"BV[0-9A-Za-z]{10}", raw):
        return True
    if re.fullmatch(r"av\d{1,12}", raw, re.I):
        return True
    return False


def parse_input(text):
    """把用户给的东西归一成 {bvid, aid, page}。

    支持：BV 号、av 号、完整链接、b23.tv 短链（要跟一次跳转）、带 ?p=3 的分P。
    番剧明确拒绝 —— 它走 PGC 接口，是另一套响应结构。
    """
    raw = extract(text)
    if not raw:
        raise BiliError("没给链接或 BV 号")

    # 短链要跟随跳转才拿得到真实地址
    if "b23.tv" in raw:
        raw = _resolve_short(raw)

    page = 1
    match = re.search(r"[?&]p=(\d+)", raw)
    if match:
        page = max(1, int(match.group(1)))

    match = re.search(r"(BV[0-9A-Za-z]{10})", raw)
    if match:
        return {"bvid": match.group(1), "aid": None, "page": page}

    match = re.search(r"(?:^|/|av)(\d{1,12})(?:\D|$)", raw, re.I)
    if match:
        return {"bvid": None, "aid": int(match.group(1)), "page": page}

    if re.search(r"bangumi/play/(?:ep|ss)\d+", raw):
        raise BiliError("这是番剧链接。番剧走 PGC 接口，本引擎没实现。")

    raise BiliError("认不出来：%s（只支持 BV 号 / av 号 / 视频链接）" % raw)


def _resolve_short(text):
    """b23.tv 短链 → 真实地址。"""
    url = text if text.startswith("http") else "https://" + text
    try:
        resp = requests.get(url, timeout=TIMEOUT, allow_redirects=True,
                            headers={"User-Agent": USER_AGENT})
        return resp.url
    except requests.RequestException as exc:
        raise BiliError("短链解析失败：%s" % exc)


# --------------------------------------------------------------------- WBI 签名

class WbiSigner:
    """B 站 web 接口的 w_rid 签名。

    每个请求要 wts（秒级时间戳）+ w_rid（参数串 + mixinKey 的 md5）。
    mixinKey 来自 nav 接口：拿 img_key + sub_key 按 MIXIN_TAB 重排取前 32 位。

    缓存 10 分钟：一次任务里要请求 view 和 playurl 两个接口，不缓存就多一次往返。
    """

    CACHE_SECONDS = 600

    def __init__(self, cookie="", session=None):
        self._cookie = cookie
        self._session = session
        self._key = None
        self._stamp = 0.0

    def key(self):
        if self._key and time.time() - self._stamp < self.CACHE_SECONDS:
            return self._key

        payload = _api_json(API + "/x/web-interface/nav",
                            cookie=self._cookie, session=self._session)
        data = payload.get("data") or {}
        img = (data.get("wbi_img") or {}).get("img_url", "")
        sub = (data.get("wbi_img") or {}).get("sub_url", "")
        if not img or not sub:
            raise BiliError("nav 没有返回 wbi_img（code=%s %s）"
                            % (payload.get("code"), payload.get("message")))

        img_key = img.rsplit("/", 1)[-1].split(".")[0]
        sub_key = sub.rsplit("/", 1)[-1].split(".")[0]
        raw = img_key + sub_key
        self._key = "".join(raw[i] for i in MIXIN_TAB if i < len(raw))[:32]
        self._stamp = time.time()
        return self._key

    def sign(self, params):
        """返回带 wts / w_rid 的查询串。"""
        values = {k: str(v) for k, v in params.items() if str(v) != ""}
        values["wts"] = str(int(time.time()))
        # 这几个字符 urlencode 之后与 B 站的口径不一致，必须先剔掉
        values = {k: re.sub(r"[!'()*]", "", v) for k, v in values.items()}

        query = urllib.parse.urlencode(sorted(values.items()))
        values["w_rid"] = hashlib.md5((query + self.key()).encode()).hexdigest()
        return urllib.parse.urlencode(sorted(values.items()))


# --------------------------------------------------------------------- HTTP

def _api_json(url, params=None, cookie="", session=None):
    """请求 API 并返回 JSON。Cookie 只在这里出现 —— 下 CDN 流时不带。"""
    headers = {
        "User-Agent": USER_AGENT,
        "Referer": REFERER,
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookie:
        headers["Cookie"] = cookie

    client = session or requests
    try:
        resp = client.get(url, params=params, headers=headers, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise BiliError("连不上 %s：%s" % (url.split("?")[0], exc))

    if resp.status_code >= 400:
        raise BiliError("HTTP %s %s：%s" % (
            resp.status_code, url.split("?")[0], resp.text[:300]))

    try:
        return resp.json()
    except ValueError:
        raise BiliError("返回的不是 JSON：%s" % resp.text[:200])


def cdn_headers():
    """下载 CDN 流用的头。

    只有 Referer 和 UA —— **故意不带 Cookie**：SESSDATA 发给 bilivideo.com
    的边缘节点没有任何必要，泄露面白白变大。
    """
    return {"Referer": REFERER, "User-Agent": USER_AGENT}


# --------------------------------------------------------------------- 扫码登录

PASSPORT = "https://passport.bilibili.com"

# 轮询返回的 data.code → 界面状态。只有 0 才是真的登录成功。
QR_STATUS = {
    0: "success",
    86101: "pending",     # 还没扫
    86090: "scanned",     # 扫了，手机端还没点确认
    86038: "expired",     # 二维码过期
}

# 登录会话要用的 cookie。SESSDATA 是身份，bili_jct 是写操作 token，
# 另外两个是前端识别账号用的，一起存下来省得以后补。
LOGIN_COOKIE_KEYS = ("SESSDATA", "bili_jct", "DedeUserID",
                     "DedeUserID__ckMd5", "sid")


def qr_generate(session=None):
    """要一张登录二维码的"内容"。

    返回的 url 是二维码里要装的东西，不是图片 —— 图片由前端用 qrcode
    库画出来，这样不用把二维码图片往服务端存/转发。
    """
    payload = _api_json(
        PASSPORT + "/x/passport-login/web/qrcode/generate", session=session)
    data = payload.get("data") or {}
    if not data.get("url") or not data.get("qrcode_key"):
        raise BiliError("生成登录二维码失败：%s"
                        % (payload.get("message") or "接口没有返回 qrcode_key"))
    return {"url": data["url"], "key": data["qrcode_key"]}


def qr_poll(key, session=None):
    """查一次扫码状态；成功时把 Set-Cookie 里的会话凭据一起带回去。"""
    client = session or requests
    try:
        resp = client.get(
            PASSPORT + "/x/passport-login/web/qrcode/poll",
            params={"qrcode_key": key},
            headers=cdn_headers(),
            timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise BiliError("查询扫码状态失败：%s" % exc)

    if resp.status_code >= 400:
        raise BiliError("查询扫码状态失败：HTTP %s" % resp.status_code)

    try:
        payload = resp.json()
    except ValueError:
        raise BiliError("扫码接口返回的不是 JSON")

    data = payload.get("data") or {}
    code = int(data.get("code") or 0)
    status = QR_STATUS.get(code, "error")

    cookies = {}
    if status == "success":
        cookies = {
            name: value
            for name, value in resp.cookies.get_dict().items()
            if name in LOGIN_COOKIE_KEYS
        }

    return {
        "status": status,
        "code": code,
        "message": (data.get("message") or payload.get("message") or "").strip(),
        "cookies": cookies,
    }


def account(cookie, session=None):
    """用 cookie 问一次 nav：验证是否还有效，顺便拿昵称/头像。"""
    payload = _api_json(API + "/x/web-interface/nav",
                        cookie=cookie, session=session)
    data = payload.get("data") or {}
    return {
        "logged_in": bool(data.get("isLogin")),
        "mid": int(data.get("mid") or 0),
        "name": (data.get("uname") or "").strip(),
        "face": data.get("face") or "",
        "vip": bool(int(data.get("vipStatus") or 0)),
    }


# --------------------------------------------------------------------- 元数据

def fetch_view(bvid=None, aid=None, cookie="", session=None):
    params = {"bvid": bvid} if bvid else {"aid": aid}
    payload = _api_json(API + "/x/web-interface/view", params,
                        cookie=cookie, session=session)
    if payload.get("code") != 0:
        raise BiliError("取视频信息失败：%s %s"
                        % (payload.get("code"), payload.get("message")))
    return payload["data"]


def fetch_playurl(signer, aid, cid, qn, cookie="", session=None):
    """要 DASH 流（fnval=16）。

    qn 只是"我想要什么"，实际给什么看账号 —— 不假装能越过登录。

    **Cookie 必须跟着这个请求走**：playurl 是按 Cookie 判身份的，不带 Cookie
    就是匿名请求，qn 传 120 也只发 480P。签名（w_rid）只是防篡改，不代表身份。
    """
    params = {
        "avid": aid,
        "cid": cid,
        "qn": qn,
        "fnver": "0",
        "fnval": "16",       # 16 = 要 DASH；老视频没有 DASH 会返回 durl
        "fourk": "1",
    }
    url = API + "/x/player/wbi/playurl?" + signer.sign(params)
    payload = _api_json(url, cookie=cookie, session=session)

    if payload.get("code") != 0:
        code = payload.get("code")
        hint = {
            -101: "（这个清晰度要登录）",
            -10403: "（这个清晰度要大会员）",
            -404: "（视频不存在或已删除）",
            -403: "（被风控拦了，换网络或稍后再试）",
        }.get(code, "")
        raise BiliError("取播放地址失败：%s %s%s"
                        % (code, payload.get("message"), hint))
    return payload["data"]


def _url_of(item):
    return item.get("baseUrl") or item.get("base_url") or ""


def _backups_of(item):
    return item.get("backupUrl") or item.get("backup_url") or []


def pick_streams(dash):
    """画质优先；同画质优先 AVC（兼容性最好）。

    注意杜比全景声在 dash.dolby.audio、无损在 dash.flac.audio，都不在
    dash.audio 里。这里只取 dash.audio（普通 AAC）—— 那两个要大会员，
    而且 ffmpeg 合成还要额外参数。
    """
    videos = [v for v in (dash.get("video") or []) if _url_of(v)]
    audios = [a for a in (dash.get("audio") or []) if _url_of(a)]

    if not videos:
        raise BiliError("响应里没有视频流（可能需要登录，或这是番剧/课程）")

    videos.sort(key=lambda v: (int(v.get("id") or 0),
                               int(v.get("codecid") or 0) == 7),
                reverse=True)
    best_video = videos[0]
    best_audio = max(audios, key=lambda a: int(a.get("id") or 0)) if audios else None
    return best_video, best_audio


def describe_video(stream):
    if not stream:
        return "无"
    return "%s %s %sx%s" % (
        QUALITY_NAMES.get(int(stream.get("id") or 0), "qn=%s" % stream.get("id")),
        CODEC_NAMES.get(int(stream.get("codecid") or 0), "codecid=%s" % stream.get("codecid")),
        stream.get("width"), stream.get("height"),
    )


def describe_audio(stream):
    if not stream:
        return "无"
    return "%s (%s kbps)" % (
        AUDIO_QUALITY_NAMES.get(int(stream.get("id") or 0), "id=%s" % stream.get("id")),
        int(int(stream.get("bandwidth") or 0) / 1000),
    )


def _collection_of(view):
    """从 view 响应里取出"这个视频属于哪个合集"。

    B 站把合集放在 ugc_season 里：sections[].episodes[]，每条带 bvid / 标题 / 时长。
    一个视频可能同时属于"合集"和"系列"，这里只认合集 —— 系列是另一套接口，
    而且页面上通常也没合集显眼。

    返回 None 表示这是散装视频。合集信息只用来给用户挑，不影响单集下载。
    """
    season = view.get("ugc_season") or {}
    if not season.get("id"):
        return None

    episodes = []
    for section in season.get("sections") or []:
        for entry in section.get("episodes") or []:
            bvid = (entry.get("bvid") or "").strip()
            if not bvid:
                continue
            arc = entry.get("arc") or {}
            page = entry.get("page") or {}
            duration = arc.get("duration")
            if duration is None:
                duration = page.get("duration")
            episodes.append({
                "bvid": bvid,
                "title": (entry.get("title") or arc.get("title") or "").strip(),
                "duration": int(duration or 0),
            })

    if not episodes:
        return None

    return {
        "id": season.get("id"),
        "title": (season.get("title") or "").strip(),
        "count": len(episodes),
        "episodes": episodes,
    }


def probe(text, page=1, qn=None, cookie="", session=None):
    """只解析不下载：把页面变成"两条流的地址 + 标题 + 画质"。

    这是引擎对外的"看一眼"接口，UI 加任务前用它显示"将要下什么"。
    """
    target = parse_input(text)
    if page and page > 1:
        target["page"] = page

    view = fetch_view(bvid=target["bvid"], aid=target["aid"],
                      cookie=cookie, session=session)
    pages = view.get("pages") or []
    index = max(1, int(target.get("page") or 1))
    if pages and index > len(pages):
        raise BiliError("这个视频只有 %d 个分P" % len(pages))

    entry = pages[index - 1] if pages else {}
    cid = entry.get("cid")
    if not cid:
        raise BiliError("没拿到 cid（分P 信息为空）")

    wanted = qn or (DEFAULT_QN_LOGGED_IN if cookie else DEFAULT_QN_ANON)
    signer = WbiSigner(cookie=cookie, session=session)
    data = fetch_playurl(signer, view.get("aid"), cid, wanted,
                         cookie=cookie, session=session)

    dash = data.get("dash")
    if not dash:
        raise BiliError("没有 DASH 流（老视频只有 FLV/MP4 分段，本引擎不支持）")

    video, audio = pick_streams(dash)
    title = (view.get("title") or "").strip()
    part_title = (entry.get("part") or "").strip()

    return {
        "bvid": view.get("bvid"),
        "aid": view.get("aid"),
        "cid": cid,
        "title": title,
        "part_title": part_title,
        # 封面图：B 站给的是 http，换成 https 免得浏览器报混合内容
        "cover": (view.get("pic") or "").replace("http://", "https://"),
        "author": ((view.get("owner") or {}).get("name") or "").strip(),
        "page": index,
        "page_count": len(pages),
        "duration": view.get("duration"),
        "quality": int(video.get("id") or 0),
        "quality_name": QUALITY_NAMES.get(int(video.get("id") or 0),
                                          "qn=%s" % video.get("id")),
        "codec": CODEC_NAMES.get(int(video.get("codecid") or 0), "?"),
        "video": {
            "url": _url_of(video),
            "backups": _backups_of(video),
            "width": video.get("width"),
            "height": video.get("height"),
            "bandwidth": int(video.get("bandwidth") or 0),
        },
        "audio": {
            "url": _url_of(audio),
            "backups": _backups_of(audio),
            "quality": int(audio.get("id") or 0),
            "bandwidth": int(audio.get("bandwidth") or 0),
        } if audio else None,
        # 未登录拿到 480P 时明确告诉用户，而不是让人以为代码选错了档
        "quality_capped": int(video.get("id") or 0) < wanted,
        # 这个视频属于哪个合集；散装视频是 None
        "collection": _collection_of(view),
    }


def duration_text(seconds):
    """秒 → 3:32 / 1:02:03。拿不到就空串，界面上不显示。"""
    try:
        total = int(seconds or 0)
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""

    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)


def preview(text, page=1, qn=None, cookie="", session=None):
    """给"下载前先看一眼"用的解析：标题、画质、两条流的大小。

    比 probe 多两次 HEAD（Range: bytes=0-0），换来界面上能显示
    "视频 19.9MB / 音频 5.2MB / 合计 25.1MB" —— 点下载前就知道要下多少。
    返回里刻意**不带两条流的真实地址**：地址两小时就过期，界面存它没有意义，
    下载时任务层会重新解析一次拿新鲜的。
    """
    media = probe(text, page=page, qn=qn, cookie=cookie, session=session)
    headers = cdn_headers()

    video_size = _probe_size(media["video"]["url"], headers, session)
    audio_url = (media.get("audio") or {}).get("url") or ""
    audio_size = _probe_size(audio_url, headers, session) if audio_url else 0

    result = dict(media)
    result.pop("video", None)
    result.pop("audio", None)
    result.update({
        "video_size": video_size,
        "audio_size": audio_size,
        "total_size": video_size + audio_size,
        "duration_text": duration_text(media.get("duration")),
        "ffmpeg_ready": find_ffmpeg() is not None,
    })
    return result


# --------------------------------------------------------------------- 合并

def find_ffmpeg(explicit=None):
    """按顺序找 ffmpeg：显式指定 → PATH → 项目 bin/ → imageio-ffmpeg。

    为什么要有两条兜底：容器里不一定装 ffmpeg；而 Windows 上如果只装了
    imageio-ffmpeg，它只对装它的那个解释器可见 —— 换个 python 跑就"合并坏了"，
    其实只是没找到。找不到不报错，见 download()。
    """
    if explicit:
        return explicit

    found = shutil.which("ffmpeg")
    if found:
        return found

    here = os.path.dirname(os.path.abspath(__file__))
    project = os.path.dirname(os.path.dirname(here))
    for candidate in (os.path.join(here, "bin", "ffmpeg.exe"),
                      os.path.join(here, "bin", "ffmpeg"),
                      os.path.join(os.path.dirname(here), "..", "bin",
                                   "ffmpeg.exe"),
                      # 本地开发：便携版放项目里，不污染系统 PATH
                      os.path.join(project, ".tools", "ffmpeg.exe"),
                      os.path.join(project, ".tools", "ffmpeg"),
                      os.path.join(project, "bin", "ffmpeg.exe"),
                      os.path.join(project, "bin", "ffmpeg")):
        if os.path.isfile(candidate):
            return candidate

    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def merge(video, audio, out, ffmpeg):
    """-c copy：不转码，只换容器。"""
    args = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-y", "-i", video]
    if audio:
        args += ["-i", audio, "-map", "0:v:0", "-map", "1:a:0"]
    else:
        args += ["-map", "0:v:0"]
    args += ["-c", "copy"]
    if out.lower().endswith(".mp4"):
        args += ["-movflags", "+faststart"]
    args += [out]

    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise BiliError("ffmpeg 合并失败：%s"
                        % (result.stderr.strip()[:400] or "未知错误"))


def manual_command(video, audio, out):
    """没装 ffmpeg 时给用户一条能直接粘的命令。"""
    audio_part = ' -i "%s" -map 0:v:0 -map 1:a:0' % audio if audio else " -map 0:v:0"
    return 'ffmpeg -i "%s"%s -c copy -movflags +faststart "%s"' % (
        video, audio_part, out)


# --------------------------------------------------------------------- 下载

def safe_name(name):
    """文件名消毒：B 站标题里有 / 和 ? 是常事。"""
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name or "")
    return cleaned.strip(" .")[:120] or "video"


def _unique_path(path):
    """目标已存在就加 (2)(3)，不覆盖用户已有的文件。"""
    if not os.path.exists(path):
        return path

    stem, ext = os.path.splitext(path)
    for index in range(2, 100):
        candidate = "%s (%d)%s" % (stem, index, ext)
        if not os.path.exists(candidate):
            return candidate
    return "%s (%d)%s" % (stem, int(time.time()), ext)


def _probe_size(url, headers, session=None):
    """拿两条流的大小，用来算总进度。拿不到就返回 0（进度退化成"已下载字节"）。"""
    client = session or requests
    try:
        resp = client.get(url, headers=dict(headers, Range="bytes=0-0"),
                          timeout=TIMEOUT, stream=True)
        try:
            content_range = resp.headers.get("Content-Range") or ""
            match = re.search(r"/(\d+)$", content_range)
            if match:
                return int(match.group(1))
            return int(resp.headers.get("Content-Length") or 0)
        finally:
            resp.close()
    except (requests.RequestException, ValueError):
        return 0


def download(media, dest_dir, on_progress=None, on_stage=None, log=None,
             cancel_event=None, cookie="", ffmpeg=None, keep_parts=False,
             retries=None, threads=1, on_workdir=None, on_target=None):
    """下载 + 合并，返回结果 dict。

    参数里的 media 是 probe() 的返回值；也就是说解析和下载是分开的两步，
    调用方可以先把"将要下什么"显示给用户，确认后再下。

    on_workdir / on_target 是给任务层留的钩子：工作目录在开始时就知道，
    成品路径在合并前就知道。任务被取消或删除时要靠它们找到该清的临时文件，
    而不是等函数正常返回 —— 取消的路径永远走不到 return。

    进度是一条累积曲线：先视频后音频，total = 两条流大小之和。
    单条流内部由 http 引擎报（分块并行时也是单调的），这里只做加法和
    阶段切换。拿不到大小时 total 报 0，调用方按"已下载字节"显示即可。

    ffmpeg 找不到时**不报错**：两条流照常下好，返回 merged=False 和一条
    可直接粘贴的手动合并命令。这比"下完了才发现合不了"有用。
    """
    log = log or (lambda message: None)
    stage = on_stage or (lambda name: None)
    report = on_progress or (lambda done, total: None)

    os.makedirs(dest_dir, exist_ok=True)
    name = safe_name(media.get("title") or "video")
    if int(media.get("page_count") or 1) > 1:
        name = "%s-P%d" % (name, int(media.get("page") or 1))

    work = os.path.join(dest_dir, WORK_DIRNAME, name)
    os.makedirs(work, exist_ok=True)
    if on_workdir is not None:
        on_workdir(work)

    video_url = (media.get("video") or {}).get("url") or ""
    audio_info = media.get("audio") or {}
    audio_url = audio_info.get("url") or ""
    if not video_url:
        raise BiliError("没有视频流地址")

    headers = cdn_headers()
    video_size = _probe_size(video_url, headers)
    audio_size = _probe_size(audio_url, headers) if audio_url else 0
    total = video_size + audio_size

    # 两条流共用一份累积进度：http 引擎报的是"这一条流的下到哪了"
    state = {"done": 0, "base": 0, "last_total": total}

    def track(done, stream_total):
        overall = state["base"] + int(done or 0)
        state["done"] = overall
        report(overall, state["last_total"])

    def stage_download(url, label, filename):
        stage(label)
        log("下载%s：%s" % (label, url.split("?")[0][:80]))
        result = download_file(
            url, dest_dir=work, threads=threads, retries=retries,
            headers=headers, on_progress=track, cancel_event=cancel_event,
            log=log,
        )
        target = os.path.join(work, filename)
        if os.path.abspath(result["path"]) != os.path.abspath(target):
            os.replace(result["path"], target)
        return target, int(result.get("bytes") or 0)

    video_path, got_video = stage_download(video_url, "视频", name + ".video.m4s")
    state["base"] = got_video

    audio_path = ""
    if audio_url:
        audio_path, got_audio = stage_download(
            audio_url + ("&" if "?" in audio_url else "?"),
            "音频", name + ".audio.m4s")
        state["base"] = got_video + got_audio

    if cancel_event is not None and cancel_event.is_set():
        raise BiliError("已取消")

    stage("合并")
    out_path = _unique_path(os.path.join(dest_dir, name + ".mp4"))
    if on_target is not None:
        on_target(out_path)
    ffmpeg_exe = find_ffmpeg(ffmpeg)

    if ffmpeg_exe is None:
        log("没找到 ffmpeg：两条流已下好但未合并")
        return {
            "ok": False,
            "merged": False,
            "reason": "ffmpeg-missing",
            "video": video_path,
            "audio": audio_path or None,
            "path": None,
            "bytes": got_video + (got_audio if audio_url else 0),
            "command": manual_command(video_path, audio_path or None, out_path),
        }

    merge(video_path, audio_path or None, out_path, ffmpeg_exe)

    size = os.path.getsize(out_path)
    report(total or size, total or size)

    if not keep_parts:
        shutil.rmtree(work, ignore_errors=True)
        # 再把空的 .bili 父目录收掉，否则下载目录里会常驻一个空文件夹
        try:
            os.rmdir(os.path.dirname(work))
        except OSError:
            pass

    return {
        "ok": True,
        "merged": True,
        "path": out_path,
        "bytes": size,
        "quality": media.get("quality"),
        "quality_name": media.get("quality_name"),
        "video": video_path if keep_parts else None,
        "audio": (audio_path or None) if keep_parts else None,
    }