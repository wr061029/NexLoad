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
