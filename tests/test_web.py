"""前端托管 + 路由兜底的测试。

dist 不存在时自动跳过 —— 没构建过前端不应该让测试挂掉。
"""

from pathlib import Path

import pytest

DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
PASSWORD = "password123"


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def test_unknown_api_path_is_json_404(client):
    """前端 catch-all 不能把接口的 404 吞成 index.html。"""
    login(client)
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


def test_api_404_does_not_return_html(client):
    login(client)
    r = client.get("/api/tasks/999999")
    assert r.status_code == 404
    assert "text/html" not in r.headers["content-type"]


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="前端未构建")
def test_spa_shell_is_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert '<div id="app">' in r.text


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="前端未构建")
def test_spa_fallback_for_client_routes(client):
    """刷新 /settings 这种前端路由必须还回 index.html，否则一刷新就 404。"""
    for path in ("/tasks", "/settings", "/some/deep/route"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert '<div id="app">' in r.text


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="前端未构建")
def test_static_assets_are_served(client):
    import re

    html = client.get("/").text
    match = re.search(r"/assets/(index-[^\"]+\.js)", html)
    assert match, "index.html 里没有找到入口 JS"

    asset = client.get("/assets/" + match.group(1))
    assert asset.status_code == 200
    assert len(asset.content) > 1000


@pytest.mark.skipif(not (DIST / "index.html").is_file(), reason="前端未构建")
def test_static_path_traversal_blocked(client):
    """静态文件不能读到 dist 外面去。"""
    r = client.get("/../app/config.py")
    assert r.status_code in (200, 404)
    assert "SECRET" not in r.text
    assert "NEXLOAD_PASSWORD" not in r.text
