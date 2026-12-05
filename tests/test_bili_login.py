"""B 站扫码登录接口。

登录链路有三段：要二维码 → 轮询扫码状态 → 成功时把 Set-Cookie 里的会话
存起来。这里全程离线：二维码和账号校验都由替身接管，只验接口逻辑
（状态映射、凭据落库、不下发明文、登出清理）。
"""

PASSWORD = "password123"


def login(client):
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200


def test_qr_generate_returns_url_and_key(client, monkeypatch):
    from app.engines import bili as bili_engine

    monkeypatch.setattr(
        bili_engine, "qr_generate",
        lambda session=None: {"url": "https://qr.example/abc", "key": "k1"},
    )
    login(client)

    resp = client.post("/api/bili/login/qr")

    assert resp.status_code == 200
    assert resp.json() == {"url": "https://qr.example/abc", "key": "k1"}


def test_poll_pending_and_scanned(client, monkeypatch):
    from app.engines import bili as bili_engine

    def poll(key, session=None):
        return {"status": "pending", "code": 86101, "message": "", "cookies": {}}

    monkeypatch.setattr(bili_engine, "qr_poll", poll)
    login(client)

    body = client.get("/api/bili/login/qr/k1").json()
    assert body["status"] == "pending"

    def poll_scanned(key, session=None):
        return {"status": "scanned", "code": 86090, "message": "扫码成功", "cookies": {}}

    monkeypatch.setattr(bili_engine, "qr_poll", poll_scanned)
    body = client.get("/api/bili/login/qr/k1").json()
    assert body["status"] == "scanned"


def test_poll_success_stores_cookie_and_hides_it(client, monkeypatch):
    from app.core import settings_store as store
    from app.engines import bili as bili_engine

    monkeypatch.setattr(
        bili_engine, "qr_poll",
        lambda key, session=None: {
            "status": "success",
            "code": 0,
            "message": "",
            "cookies": {"SESSDATA": "s1", "bili_jct": "j1", "DedeUserID": "42"},
        },
    )
    monkeypatch.setattr(
        bili_engine, "account",
        lambda cookie, session=None: {
            "logged_in": True, "mid": 42, "name": "测试账号",
            "face": "https://face.example/a.jpg", "vip": True,
        },
    )
    login(client)

    body = client.get("/api/bili/login/qr/k1").json()

    assert body["status"] == "success"
    assert body["user"]["name"] == "测试账号"
    assert body["user"]["vip"] is True

    # 凭据落库，但绝不出现在设置接口里
    saved = store.get("bili_cookie")
    assert "SESSDATA=s1" in saved and "bili_jct=j1" in saved
    assert "bili_cookie" not in client.get("/api/settings").json()

    state = client.get("/api/bili/login/state").json()
    assert state["logged_in"] is True
    assert state["user"]["name"] == "测试账号"


def test_poll_success_without_sessdata_is_rejected(client, monkeypatch):
    from app.core import settings_store as store
    from app.engines import bili as bili_engine

    store.put("bili_cookie", "")
    monkeypatch.setattr(
        bili_engine, "qr_poll",
        lambda key, session=None: {
            "status": "success", "code": 0, "message": "", "cookies": {"bili_jct": "j1"},
        },
    )
    login(client)

    body = client.get("/api/bili/login/qr/k1").json()
    assert body["status"] == "error"
    assert store.get("bili_cookie") == ""


def test_poll_rejects_cookie_the_api_says_is_logged_out(client, monkeypatch):
    from app.core import settings_store as store
    from app.engines import bili as bili_engine

    store.put("bili_cookie", "")
    monkeypatch.setattr(
        bili_engine, "qr_poll",
        lambda key, session=None: {
            "status": "success", "code": 0, "message": "",
            "cookies": {"SESSDATA": "stale"},
        },
    )
    monkeypatch.setattr(
        bili_engine, "account",
        lambda cookie, session=None: {"logged_in": False, "mid": 0, "name": "", "face": "", "vip": False},
    )
    login(client)

    body = client.get("/api/bili/login/qr/k1").json()
    assert body["status"] == "error"
    assert store.get("bili_cookie") == ""


def test_logout_clears_credentials(client):
    from app.core import settings_store as store

    store.put("bili_cookie", "SESSDATA=x")
    store.put("bili_user", {"name": "某人"})
    login(client)

    assert client.post("/api/bili/login/logout").status_code == 200
    assert store.get("bili_cookie") == ""
    assert client.get("/api/bili/login/state").json()["logged_in"] is False


def test_probe_uses_stored_login_and_quality(client, monkeypatch):
    from app.core import settings_store as store
    from app.engines import bili as bili_engine

    store.put("bili_cookie", "SESSDATA=s1")
    store.put("bili_qn", 80)

    seen = {}

    def fake_preview(text, page=1, qn=None, cookie="", session=None):
        seen.update({"text": text, "qn": qn, "cookie": cookie})
        return {"title": "t", "bvid": "BV1xx411c7mD", "duration": 1}

    monkeypatch.setattr(bili_engine, "preview", fake_preview)
    login(client)

    resp = client.post("/api/bili/probe", json={"url": "BV1xx411c7mD"})

    assert resp.status_code == 200
    assert seen["cookie"] == "SESSDATA=s1"
    assert seen["qn"] == 80


def test_quality_setting_is_validated(client):
    login(client)
    assert client.put("/api/settings", json={"values": {"bili_qn": 80}}).status_code == 200
    assert client.put("/api/settings", json={"values": {"bili_qn": 999}}).status_code == 400
    assert client.put("/api/settings", json={"values": {"bili_qn": -1}}).status_code == 400