"""网盘适配器的测试（115 + 百度）。

全部打本地假服务器：不联网、不需要真账号，但走的是真实请求路径。
"""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from app.cloud import CloudError, catalog, get
from app.cloud import baidu, p115
from fake_p115 import GOOD_COOKIE, PAYLOAD, start as start_p115


@pytest.fixture
def fake115(monkeypatch):
    srv, base = start_p115()
    monkeypatch.setattr(p115, "BASE_URL", base)
    try:
        yield srv
    finally:
        srv.shutdown()


CRED = {"cookie": GOOD_COOKIE}


# ---------------------------------------------------------------- 115

def test_115_check_ok(fake115):
    info = p115.check(dict(CRED))
    assert info["ok"] is True
    assert info["name"] == "115 网盘"


def test_115_check_rejects_bad_cookie(fake115):
    with pytest.raises(CloudError) as exc:
        p115.check({"cookie": "UID=x; CID=y; SEID=z; KID=w"})
    assert "过期" in str(exc.value) or "拒绝" in str(exc.value)


def test_115_requires_full_cookie(fake115):
    """只复制一两个字段是调不通的，要提前说清楚。"""
    with pytest.raises(CloudError) as exc:
        p115.check({"cookie": "UID=1000"})
    assert "缺少" in str(exc.value)


def test_115_empty_cookie(fake115):
    with pytest.raises(CloudError) as exc:
        p115.check({"cookie": ""})
    assert "Cookie" in str(exc.value)


def test_115_list_files(fake115):
    items, marker = p115.list_files(dict(CRED), "0")

    names = [i["name"] for i in items]
    assert names == ["电影", "a.mkv"]

    folder = items[0]
    assert folder["is_dir"] is True
    assert folder["file_id"] == "111"          # 目录用 cid

    file_item = items[1]
    assert file_item["is_dir"] is False
    assert file_item["size"] == len(PAYLOAD)
    # 文件用 pickcode —— 下载全靠它
    assert file_item["file_id"] == "pick1"
    assert marker == ""


def test_115_resolve(fake115):
    info = p115.resolve(dict(CRED), "pick1")
    # 真直链在 CDN 主机上，不是 dl302 那个拦截页
    assert "/cdn/" in info["url"]
    assert info["filename"] == "a.mkv"
    assert info["size"] == len(PAYLOAD)
    # 必须带第二步种下的那个临时 cookie，而不是登录 cookie
    assert info["headers"]["Cookie"].startswith("tok_ae66de9e=")
    assert "UID=" not in info["headers"]["Cookie"]


def test_115_resolve_unknown_file(fake115):
    with pytest.raises(CloudError) as exc:
        p115.resolve(dict(CRED), "nope")
    assert "错误" in str(exc.value) or "不存在" in str(exc.value)


def test_115_resolve_requires_pickcode(fake115):
    with pytest.raises(CloudError) as exc:
        p115.resolve(dict(CRED), "")
    assert "pickcode" in str(exc.value)


def test_115_parse_cookie_masks_secrets():
    parsed = p115.parse_cookie(GOOD_COOKIE)
    assert parsed["UID"] == "1000_A1_2000"
    assert parsed["SEID"] == "******"
    assert parsed["KID"] == "******"


def test_115_cookie_tolerates_browser_copy_paste():
    """从浏览器复制出来的各种脏格式都要能吃下。

    真实情况：用户从 Request Headers 整行复制，会带上 "Cookie:" 前缀；
    多行复制会带换行；结尾常多一个分号。
    """
    messy = "Cookie: UID=u1;\n CID=c1;\r\n SEID=s1;\tKID=k1; \n"
    pairs = p115._cookie_dict(messy)

    assert pairs["UID"] == "u1"
    assert pairs["CID"] == "c1"
    assert pairs["SEID"] == "s1"
    assert pairs["KID"] == "k1"

    # 整理成标准串后可以直接放进请求头
    normalized = p115._normalize_cookie(messy)
    assert normalized == "UID=u1; CID=c1; SEID=s1; KID=k1"


# ---------------------------------------------------------------- 百度（只测本地逻辑）

class _TokenHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        query = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        self.server.last_query = query
        if query.get("grant_type") == "refresh_token":
            body = b'{"access_token":"at-2","refresh_token":"rt-1","expires_in":60}'
            code = 200
        else:
            body = b'{"error":"unsupported"}'
            code = 400
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def token_server(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _TokenHandler)
    srv.last_query = {}
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(baidu, "TOKEN_URL", base + "/oauth/2.0/token")
    baidu._tokens.clear()
    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


def test_baidu_requires_app_key(token_server):
    with pytest.raises(CloudError) as exc:
        baidu.check({"app_key": "", "secret_key": "", "refresh_token": ""})
    assert "缺少必填项" in str(exc.value)


def test_baidu_parse_share_link():
    parsed = baidu.parse_share_link("https://pan.baidu.com/s/1AbCdEf?pwd=1234")
    assert parsed == {"share_id": "1AbCdEf", "code": "1234"}
    assert baidu.parse_share_link("https://example.com/x") is None


# ---------------------------------------------------------------- 注册表

def test_catalog_lists_providers():
    items = catalog()
    ids = [item["provider"] for item in items]
    assert ids == ["baidu", "p115"]
    for item in items:
        assert item["label"]
        assert item["fields"], "每个网盘都要声明绑定时需要哪些字段"


def test_p115_needs_only_cookie():
    """115 的优势：一个 cookie 就够，不需要注册应用。"""
    fields = p115.CREDENTIAL_FIELDS
    assert [f["key"] for f in fields] == ["cookie"]
    assert fields[0]["secret"] is True


def test_get_unknown_provider():
    with pytest.raises(CloudError) as exc:
        get("unknown")
    assert "不支持的网盘" in str(exc.value)


# ---------------------------------------------------------------- 115 上传

def test_115_upload(fake115, tmp_path, monkeypatch):
    """上传三步：拿 OSS 表单参数 → 传 OSS → 回调登记。"""
    base = "http://127.0.0.1:%d" % fake115.server_address[1]
    monkeypatch.setattr(p115, "UPLOAD_INIT_URL", base + "/upload_init")

    sample = tmp_path / "hello.txt"
    payload = b"NexLoad upload test\n" * 20
    sample.write_bytes(payload)

    seen = []
    result = p115.upload(dict(CRED), str(sample), remote_dir="0",
                         on_progress=seen.append)

    assert result["size"] == len(payload)
    # 进度回调要跑到满
    assert seen and seen[-1] == len(payload)
    # 初始化只调一次
    assert fake115.upload_inits == 1
    # OSS 那条真的收到了 multipart，而且内容里有文件数据
    assert len(fake115.upload_bodies) == 1
    body = fake115.upload_bodies[0]
    assert "multipart/form-data" in body["type"]
    assert b"NexLoad upload test" in body["body"]


def test_115_upload_reports_stale_cookie(fake115, tmp_path, monkeypatch):
    """下载能用的 cookie 未必能上传 —— 要给用户明确的重绑提示。"""
    base = "http://127.0.0.1:%d" % fake115.server_address[1]
    monkeypatch.setattr(p115, "UPLOAD_INIT_URL", base + "/upload_init")

    sample = tmp_path / "x.txt"
    sample.write_bytes(b"x")

    from app.cloud import CloudError

    # UID 必须是数字前缀，否则更早就报"格式不对"，到不了登录校验
    bad = {"cookie": "UID=12345_A1_1; CID=y; SEID=z; KID=w"}
    with pytest.raises(CloudError) as exc:
        p115.upload(bad, str(sample), remote_dir="0")
    assert "重新绑定" in str(exc.value) or "未登录" in str(exc.value)


def test_115_upload_rejects_empty_file(fake115, tmp_path):
    sample = tmp_path / "empty.txt"
    sample.write_bytes(b"")

    from app.cloud import CloudError
    with pytest.raises(CloudError) as exc:
        p115.upload(dict(CRED), str(sample))
    assert "空文件" in str(exc.value)


def test_115_size_limit_message(fake115, monkeypatch):
    """50028 是 115 按体积限制网页下载 —— 要翻译成人话，别糊一串 JSON。"""
    from app.cloud import CloudError

    original = p115.http_json

    def limited(method, url, **kwargs):
        if url.endswith("/files/download"):
            return {
                "state": False, "msg": "文件大小超出限制，请使用115电脑端下载",
                "msg_code": 50028, "is_vip": 0,
                "file_name": "big.exe", "file_size": "269963808",
            }
        return original(method, url, **kwargs)

    monkeypatch.setattr(p115, "http_json", limited)

    with pytest.raises(CloudError) as exc:
        p115.resolve(dict(CRED), "pick1")

    text = str(exc.value)
    assert "257.5 MB" in text
    assert "会员" in text
    assert "客户端" in text
    # 不该把原始字段名漏给用户
    assert "msg_code" not in text


def test_baidu_resolve_appends_access_token(fake115, monkeypatch):
    """直链必须拼上 access_token，否则 403 user not exists。

    不需要网页 Cookie —— 这是实测出来的：dlink + ?access_token= + UA 就 206。
    """
    from app.cloud import baidu as b

    def fake_get(cred, path, params, _retried=False):
        if path.endswith("/xpan/multimedia"):
            return {"list": [{"dlink": "https://d.pcs.baidu.com/file/x?fid=1", "size": 10}]}
        return {"errno": 0, "baidu_name": "t"}

    monkeypatch.setattr(b, "_get", fake_get)
    monkeypatch.setattr(b, "access_token", lambda cred, force=False: "TK123")

    info = b.resolve({"app_key": "k", "secret_key": "s", "refresh_token": "r"}, "123")
    assert info["url"] == "https://d.pcs.baidu.com/file/x?fid=1&access_token=TK123"
    assert info["headers"]["User-Agent"] == "pan.baidu.com"
    # 不该再要求 Cookie
    assert "Cookie" not in info["headers"]


def test_baidu_resolve_handles_dlink_without_query(fake115, monkeypatch):
    """dlink 没有查询串时要用 ? 接，而不是 &。"""
    from app.cloud import baidu as b

    def fake_get(cred, path, params, _retried=False):
        if path.endswith("/xpan/multimedia"):
            return {"list": [{"dlink": "https://d.pcs.baidu.com/file/y", "size": 10}]}
        return {"errno": 0, "baidu_name": "t"}

    monkeypatch.setattr(b, "_get", fake_get)
    monkeypatch.setattr(b, "access_token", lambda cred, force=False: "TK")

    info = b.resolve({"app_key": "k", "secret_key": "s", "refresh_token": "r"}, "1")
    assert info["url"] == "https://d.pcs.baidu.com/file/y?access_token=TK"
