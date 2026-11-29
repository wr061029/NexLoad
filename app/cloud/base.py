"""网盘适配器的公共部分。

设计原则（很重要，别被"插件化"带跑）：
**适配器只负责"把网盘文件变成一条可下载的直链"，不负责下载。**
下载永远走 app/engines/http.py —— 那里已经有分片、续传、限速、取消清理，
再写一套只会重复劳动，而且网盘一改接口就得改两遍。

每个 provider 模块都要提供：
    PROVIDER          字符串 id，存进数据库
    LABEL             界面显示名
    CREDENTIAL_FIELDS 绑定账号时要填哪些字段（给前端渲染表单用）
    check(cred)       校验凭据是否可用，返回账号信息 dict
    list_files(cred, parent_id)   列目录
    resolve(cred, file_id)        拿直链 → {"url", "headers", "filename", "size"}
"""

import json
import threading
import time

import requests

# 网盘接口都用 JSON，超时要短：这是交互式操作，用户在前端等着
TIMEOUT = 15
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) NexLoad/0.1")


class CloudError(Exception):
    """网盘侧的错误（凭据失效、文件不存在、被限流……）。

    和 DownloadError 分开：前者是"网盘不让你下"，后者是"下载过程出错"，
    界面上要给出完全不同的提示和操作建议。
    """


def http_json(method, url, *, headers=None, params=None, data=None, json_body=None):
    """统一的 JSON 请求，把 HTTP 错误翻译成 CloudError。"""
    merged = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        merged.update(headers)

    try:
        resp = requests.request(
            method, url, headers=merged, params=params,
            data=data, json=json_body, timeout=TIMEOUT,
        )
    except requests.RequestException as exc:
        raise CloudError("连接网盘失败：%s" % exc)

    text = resp.text
    try:
        payload = json.loads(text) if text else {}
    except ValueError:
        payload = {"raw": text[:200]}

    if resp.status_code >= 400:
        # 网盘的错误信息通常在 code/message 里，尽量原样透出来，
        # 否则用户只会看到"下载失败"四个字，完全没法自查。
        code = payload.get("code") or payload.get("error") or resp.status_code
        message = payload.get("message") or payload.get("error_description") or text[:200]
        raise CloudError("%s %s：%s" % (resp.status_code, code, message))

    return payload


class TokenCache:
    """按凭据缓存 access_token，过期前 60 秒就重新换。

    没有它的话，每解析一个文件都要多一次网络往返；批量下几十个文件时
    很容易触发网盘的频率限制。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._items = {}

    def get(self, key):
        with self._lock:
            item = self._items.get(key)
            if item and item["expires_at"] > time.time() + 60:
                return item["token"]
            return None

    def put(self, key, token, expires_in):
        with self._lock:
            self._items[key] = {
                "token": token,
                "expires_at": time.time() + max(0, int(expires_in or 0)),
            }

    def drop(self, key):
        with self._lock:
            self._items.pop(key, None)

    def clear(self):
        with self._lock:
            self._items.clear()


def load_credential(raw):
    """凭据可以是 JSON 字符串，也可以是已经解析好的 dict。

    对 dict **不做拷贝**：适配器会在里面写回刷新后的 refresh_token
    （百度的一次性令牌），拷贝了调用方就看不到，令牌也就丢了。
    """
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def dump_credential(cred):
    return json.dumps(cred, ensure_ascii=False)
