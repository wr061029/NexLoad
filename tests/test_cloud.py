"""网盘适配器的测试（百度）。

全部打本地假服务器：不联网、不需要真账号，但走的是真实请求路径。
"""

import pytest

from app.cloud import CloudError, catalog, get
from app.cloud import baidu
from fake_baidu import GOOD_CRED, PAYLOAD, patch, start


@pytest.fixture
def fake(monkeypatch):
    srv, base = start()
    patch(monkeypatch, base)
    try:
        yield srv
    finally:
        srv.shutdown()
        baidu._tokens.clear()


CRED = dict(GOOD_CRED)


# ---------------------------------------------------------------- 基础

def test_check_ok(fake):
    info = baidu.check(dict(CRED))
    assert info["ok"] is True
    assert info["name"] == "测试用户"


def test_check_requires_fields(fake):
    with pytest.raises(CloudError) as exc:
        baidu.check({"app_key": "", "secret_key": "", "refresh_token": ""})
    assert "缺少必填项" in str(exc.value)


def test_list_files(fake):
    items, marker = baidu.list_files(dict(CRED), "/电影")

    assert [i["name"] for i in items] == ["电影", "a.mkv"]

    folder = items[0]
    assert folder["is_dir"] is True
    # 进目录用 nav_id（绝对路径），下载用 file_id（fs_id）—— 两者不能混
    assert folder["nav_id"] == "/电影"
    assert folder["file_id"] == "11"

    file_item = items[1]
    assert file_item["is_dir"] is False
    assert file_item["size"] == len(PAYLOAD)
    assert file_item["file_id"] == "22"
    assert marker == ""


def test_resolve_appends_access_token(fake):
    info = baidu.resolve(dict(CRED), "22")
    assert "/dl/a.mkv" in info["url"]
    # 直链必须拼 access_token，否则 403 user not exists
    assert "access_token=" in info["url"]
    # 只需要 UA，不需要 Cookie
    assert info["headers"]["User-Agent"] == "pan.baidu.com"
    assert "Cookie" not in info["headers"]


# ---------------------------------------------------------------- 注册表

def test_catalog_lists_providers():
    items = catalog()
    assert [item["provider"] for item in items] == ["baidu"]

    fields = [f["key"] for f in items[0]["fields"]]
    # OAuth 三件套，不需要 Cookie
    assert fields == ["app_key", "secret_key", "refresh_token"]


def test_get_unknown_provider():
    with pytest.raises(CloudError) as exc:
        get("unknown")
    assert "不支持的网盘" in str(exc.value)


def test_parse_share_link():
    parsed = baidu.parse_share_link("https://pan.baidu.com/s/1AbCdEf?pwd=1234")
    assert parsed == {"share_id": "1AbCdEf", "code": "1234"}
    assert baidu.parse_share_link("https://example.com/x") is None


# ---------------------------------------------------------------- 上传

def test_upload_three_steps(fake, tmp_path):
    """precreate → 分片 → create 三步都要正常走完。"""
    sample = tmp_path / "tiny.bin"
    # 两个分片，验证分块逻辑
    sample.write_bytes(b"x" * (4 * 1024 * 1024 + 100))

    seen = []
    result = baidu.upload(dict(CRED), str(sample), remote_dir="/apps/NexLoad",
                          on_progress=seen.append)

    assert result["path"] == "/apps/NexLoad/tiny.bin"
    assert result["seconds"] is False
    # 分了 2 块
    assert len(fake.parts) == 2
    # 进度跑到满
    assert seen and seen[-1] == sample.stat().st_size
    # create 登记成功
    assert fake.files == [{"path": "/apps/NexLoad/tiny.bin",
                           "size": sample.stat().st_size, "parts": 2}]


def test_upload_sends_autoinit(fake, tmp_path):
    """precreate 必须带 autoinit，否则百度不返回 uploadid。

    这条是踩过的坑：少了它分片上传必然 400 param error。
    """
    sample = tmp_path / "a.txt"
    sample.write_bytes(b"hello")

    baidu.upload(dict(CRED), str(sample), remote_dir="/apps")
    assert fake.precreate_forms, "没有发 precreate"
    assert "autoinit" in fake.precreate_forms[0]
    assert fake.precreate_forms[0]["path"] == "/apps/a.txt"


def test_upload_without_autoinit_would_fail(fake, monkeypatch, tmp_path):
    """反过来验证：如果 autoinit 没发出去，就会因为缺 uploadid 而失败。

    这样以后谁删掉 autoinit，上面的用例和这条都会红。
    """
    from app.cloud.base import CloudError

    sample = tmp_path / "b.txt"
    sample.write_bytes(b"hello")

    # 让 http_json 偷偷把 autoinit 去掉，模拟"忘了加"
    original = baidu.http_json

    def stripped(method, url, **kwargs):
        data = dict(kwargs.get("data") or {})
        data.pop("autoinit", None)
        kwargs["data"] = data
        return original(method, url, **kwargs)

    monkeypatch.setattr(baidu, "http_json", stripped)

    with pytest.raises(CloudError) as exc:
        baidu.upload(dict(CRED), str(sample))
    assert "uploadid" in str(exc.value)


def test_upload_rejects_missing_file(fake):
    from app.cloud.base import CloudError
    with pytest.raises(CloudError) as exc:
        baidu.upload(dict(CRED), "D:/definitely/not/here.bin")
    assert "不存在" in str(exc.value)


def test_create_errno_is_translated(fake, monkeypatch, tmp_path):
    """errno 要给可操作提示，而不是甩一串数字。"""
    from app.cloud.base import CloudError

    sample = tmp_path / "c.txt"
    sample.write_bytes(b"hello")

    original = baidu.http_json

    def broken_create(method, url, **kwargs):
        payload = original(method, url, **kwargs)
        if (kwargs.get("params") or {}).get("method") == "create":
            return {"errno": -10, "path": ""}
        return payload

    monkeypatch.setattr(baidu, "http_json", broken_create)

    with pytest.raises(CloudError) as exc:
        baidu.upload(dict(CRED), str(sample))
    text = str(exc.value)
    assert "-10" in text
    assert "限流" in text or "配额" in text


def test_upload_normalizes_relative_dir(fake, tmp_path):
    """手填 "apps/NexLoad" 也要变成绝对路径 /apps/NexLoad。"""
    sample = tmp_path / "n.txt"
    sample.write_bytes(b"hello")

    baidu.upload(dict(CRED), str(sample), remote_dir="apps/NexLoad")
    assert fake.precreate_forms[-1]["path"] == "/apps/NexLoad/n.txt"


def test_upload_treats_bare_root_as_root(fake, tmp_path):
    """前端目录接口用 "root" 表示根，不能变成 /root。"""
    sample = tmp_path / "r.txt"
    sample.write_bytes(b"hello")

    baidu.upload(dict(CRED), str(sample), remote_dir="root")
    assert fake.precreate_forms[-1]["path"] == "/r.txt"


def test_upload_rejects_parent_segments(fake, tmp_path):
    """目标目录里带 .. 直接拒，不要拼出一个逃逸路径。"""
    from app.cloud.base import CloudError

    sample = tmp_path / "x.txt"
    sample.write_bytes(b"x")

    with pytest.raises(CloudError) as exc:
        baidu.upload(dict(CRED), str(sample), remote_dir="/apps/../../etc")
    assert ".." in str(exc.value)


# ---------------------------------------------------------------- 缓存键隔离

def test_token_cache_is_per_account():
    """两个账号共用同一个开放平台应用时，token 缓存不能串。

    只按 app_key 做缓存键的话：A 刷新后缓存里是 A 的 access_token，
    B 的凭据过期时命中缓存，就会以 A 的身份读网盘。
    """
    a = {"app_key": "shared-app", "account_marker": "acct-1"}
    b = {"app_key": "shared-app", "account_marker": "acct-2"}
    again = {"app_key": "shared-app", "account_marker": "acct-1"}

    assert baidu._cache_key(a) != baidu._cache_key(b), "不同账号必须分开缓存"
    assert baidu._cache_key(a) == baidu._cache_key(again), "同一账号键要稳定"


def test_call_with_writes_account_marker(client):
    """call_with 要把稳定的账号标识写进凭据并落库。"""
    import json

    from app.cloud import call_with
    from app.cloud.base import dump_credential
    from app.db import repository as repo

    account_id = repo.create_cloud_account(
        "baidu", "test-account", dump_credential(dict(GOOD_CRED)))
    account = repo.get_cloud_account(account_id)

    call_with(account, lambda cred: cred.get("account_marker"))

    stored = json.loads(repo.get_cloud_account(account_id).credential)
    assert stored.get("account_marker") == "acct-%d" % account_id
