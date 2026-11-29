"""主题图片上传的测试。

重点不是"能传上去"，而是"不该传的传不上去"：
SVG、伪装成 .png 的文本、超大文件，都必须被拒。
"""

import pytest

PASSWORD = "password123"

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 64
SVG = b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def login(client):
    return client.post("/api/auth/login", json={"password": PASSWORD})


def upload(client, data: bytes, filename="a.png", content_type="image/png"):
    return client.post(
        "/api/theme/images",
        files={"file": (filename, data, content_type)},
    )


def test_upload_png(client):
    login(client)
    r = upload(client, PNG)
    assert r.status_code == 201

    body = r.json()
    assert body["type"] == "png"
    assert body["size"] == len(PNG)
    assert body["name"].endswith(".png")
    assert body["url"] == "/uploads/" + body["name"]


def test_upload_jpeg_and_webp(client):
    login(client)
    assert upload(client, JPEG, "b.jpg", "image/jpeg").json()["type"] == "jpg"
    assert upload(client, WEBP, "c.webp", "image/webp").json()["type"] == "webp"


def test_rejects_svg(client):
    """SVG 能带 script，一旦被当成图片下发就是存储型 XSS。"""
    login(client)
    r = upload(client, SVG, "evil.svg", "image/svg+xml")
    assert r.status_code == 400
    assert "SVG" in r.json()["detail"]


def test_rejects_text_with_png_extension(client):
    """扩展名和 Content-Type 都能伪造，只有文件头算数。"""
    login(client)
    r = upload(client, b"<html>not an image</html>", "fake.png", "image/png")
    assert r.status_code == 400


def test_rejects_empty(client):
    login(client)
    assert upload(client, b"", "empty.png").status_code == 400


def test_rejects_oversize(client):
    login(client)
    big = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024 + 10)
    assert upload(client, big).status_code == 413


def test_uploaded_file_is_served(client):
    login(client)
    name = upload(client, PNG).json()["name"]

    r = client.get("/uploads/" + name)
    assert r.status_code == 200
    assert r.content == PNG


def test_list_images(client):
    login(client)
    first = upload(client, PNG).json()["name"]
    second = upload(client, JPEG, "x.jpg", "image/jpeg").json()["name"]

    items = client.get("/api/theme/images").json()["items"]
    names = {item["name"] for item in items}
    assert {first, second} <= names


def test_delete_image(client):
    login(client)
    name = upload(client, PNG).json()["name"]

    assert client.delete("/api/theme/images/" + name).status_code == 200
    assert client.get("/uploads/" + name).status_code == 404


def test_rejects_bad_filename_on_delete(client):
    login(client)
    # 路径穿越不管是被路径归一化挡掉（405）还是被正则挡掉（400），
    # 只要不是 200 就算拒绝。
    assert client.delete("/api/theme/images/..%2Fconfig.py").status_code != 200
    assert client.delete("/api/theme/images/passwd").status_code == 400


def test_delete_missing_image(client):
    login(client)
    assert client.delete(
        "/api/theme/images/" + "0" * 32 + ".png").status_code == 404


def test_requires_auth(client):
    assert upload(client, PNG).status_code == 401
    assert client.get("/api/theme/images").status_code == 401


def test_sniff_kind_unit():
    from app.api.theme import sniff_kind

    assert sniff_kind(PNG) == "png"
    assert sniff_kind(JPEG) == "jpg"
    assert sniff_kind(WEBP) == "webp"
    assert sniff_kind(SVG) is None
    assert sniff_kind(b"") is None
