"""背景图片的测试。

重点是那道校验：背景图必须是本程序上传的图片地址，不能是任意 URL。
"""

PASSWORD = "password123"

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def upload_png(client):
    r = client.post("/api/theme/images",
                    files={"file": ("bg.png", PNG, "image/png")})
    assert r.status_code == 201
    return r.json()["url"]


def test_default_is_empty(client):
    login(client)
    assert client.get("/api/settings").json()["theme_background"] == ""


def test_can_set_uploaded_image(client):
    login(client)
    url = upload_png(client)

    r = client.put("/api/settings", json={"values": {"theme_background": url}})
    assert r.status_code == 200
    assert r.json()["theme_background"] == url

    # 重新读一次，确认真的落库了
    assert client.get("/api/settings").json()["theme_background"] == url


def test_can_clear_background(client):
    login(client)
    url = upload_png(client)
    client.put("/api/settings", json={"values": {"theme_background": url}})

    r = client.put("/api/settings", json={"values": {"theme_background": ""}})
    assert r.status_code == 200
    assert r.json()["theme_background"] == ""


def test_rejects_external_url(client):
    login(client)
    for bad in ("http://evil.example/x.png",
                "//evil.example/x.png",
                "/etc/passwd",
                "/uploads/../config.py",
                "javascript:alert(1)"):
        r = client.put("/api/settings", json={"values": {"theme_background": bad}})
        assert r.status_code == 400, bad


def test_rejects_wrong_filename_shape(client):
    login(client)
    # 形状不对（不是 32 位十六进制 + 允许的扩展名）一律拒绝
    for bad in ("/uploads/abc.png",
                "/uploads/" + "0" * 32 + ".svg",
                "/uploads/" + "0" * 32 + ".html",
                "/uploads/" + "A" * 32 + ".png"):   # 大写也不行
        r = client.put("/api/settings", json={"values": {"theme_background": bad}})
        assert r.status_code == 400, bad


def test_accepts_each_allowed_extension(client):
    login(client)
    for name, data in (
        ("a.png", PNG),
        ("b.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 32),
        ("c.webp", b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 16),
    ):
        r = client.post("/api/theme/images",
                        files={"file": (name, data, "image/png")})
        url = r.json()["url"]
        assert client.put(
            "/api/settings",
            json={"values": {"theme_background": url}}).status_code == 200
        assert client.get("/api/settings").json()["theme_background"] == url
