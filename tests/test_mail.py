"""邮件提醒的测试。

不 mock smtplib，而是起一个**真的说 SMTP 协议**的本地服务器：
握手、AUTH、MAIL/RCPT/DATA 都走一遍。这样测的是真实链路，
以后谁改坏了发信过程，这里会红。
"""

import socket
import socketserver
import threading

import pytest

from app.core import mailer


class _SMTPHandler(socketserver.StreamRequestHandler):
    """够用的最小 SMTP 服务器。"""

    def handle(self):
        server = self.server
        self.wfile.write(b"220 fake-smtp ready\r\n")

        sender = ""
        recipients = []

        while True:
            line = self.rfile.readline()
            if not line:
                return

            command = line.decode("utf-8", "replace").strip()
            upper = command.upper()

            if upper.startswith(("EHLO", "HELO")):
                self.wfile.write(b"250-fake-smtp\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
            elif upper.startswith("AUTH"):
                if server.reject_auth:
                    self.wfile.write(b"535 5.7.8 authentication failed\r\n")
                else:
                    server.auth_attempts.append(command)
                    self.wfile.write(b"235 2.7.0 accepted\r\n")
            elif upper.startswith("MAIL FROM"):
                sender = command
                recipients = []
                self.wfile.write(b"250 2.1.0 OK\r\n")
            elif upper.startswith("RCPT TO"):
                recipients.append(command)
                self.wfile.write(b"250 2.1.5 OK\r\n")
            elif upper == "DATA":
                self.wfile.write(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                lines = []
                while True:
                    chunk = self.rfile.readline()
                    if chunk in (b".\r\n", b".\n", b""):
                        break
                    lines.append(chunk)
                server.messages.append({
                    "from": sender,
                    "to": list(recipients),
                    "data": b"".join(lines).decode("utf-8", "replace"),
                })
                self.wfile.write(b"250 2.0.0 OK\r\n")
            elif upper == "QUIT":
                self.wfile.write(b"221 2.0.0 Bye\r\n")
                return
            elif upper == "RSET":
                self.wfile.write(b"250 2.0.0 OK\r\n")
            else:
                self.wfile.write(b"250 2.0.0 OK\r\n")


class _SMTPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


@pytest.fixture
def smtp_server():
    srv = _SMTPServer(("127.0.0.1", 0), _SMTPHandler)
    srv.messages = []
    srv.auth_attempts = []
    srv.reject_auth = False
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        yield srv
    finally:
        srv.shutdown()
        srv.server_close()


def login(client):
    return client.post("/api/auth/login", json={"password": "password123"})


def configure(store, smtp_server, **overrides):
    """把设置配成指向假服务器。"""
    values = {
        "mail_enabled": True,
        "mail_host": "127.0.0.1",
        "mail_port": smtp_server.server_address[1],
        "mail_security": "none",
        "mail_username": "",
        "mail_password": "",
        "mail_from": "nexload@example.com",
        "mail_to": "me@example.com",
        "mail_on_complete": True,
        "mail_on_fail": True,
        "mail_batch_window": 1,
    }
    values.update(overrides)
    store.put_many(values)
    return values


@pytest.fixture
def store(client):
    """client 已经把数据库指到临时文件了，这里拿全局设置存储。"""
    from app.core import settings_store

    settings_store.reload()
    yield settings_store
    settings_store.reload()


def decode(value) -> str:
    """主题是 RFC2047 编码、正文是 base64 —— 测试里都解回人话。"""
    from email.header import decode_header, make_header

    return str(make_header(decode_header(str(value))))


def parse(raw):
    """把收件服务器收到的那封信解析成 Message。"""
    import email

    return email.message_from_string(raw)


def body_of(message):
    """取解码后的正文。中文正文是 base64，不 decode 就是一堆乱码。"""
    payload = message.get_payload(decode=True)
    if payload is None:
        return ""
    charset = message.get_content_charset() or "utf-8"
    return payload.decode(charset, "replace")


def subject_of(message):
    return decode(message.get("Subject", ""))


# ---------------------------------------------------------------- 发送

def test_send_test_mail(store, smtp_server):
    configure(store, smtp_server)

    result = mailer.notifier.send_test()
    assert result["ok"] is True, result

    assert len(smtp_server.messages) == 1
    raw = smtp_server.messages[0]
    message = parse(raw["data"])
    assert "nexload@example.com" in raw["from"]
    assert any("me@example.com" in rcpt for rcpt in raw["to"])
    assert "测试邮件" in subject_of(message)
    assert "测试邮件" in body_of(message)


def test_send_requires_recipients(store, smtp_server):
    configure(store, smtp_server, mail_to="")

    result = mailer.notifier.send_test()
    assert result["ok"] is False
    assert "收件人" in result["error"]


def test_auth_failure_is_explained(store, smtp_server):
    """登录被拒要提示"用授权码"，这是最常见的坑。"""
    configure(store, smtp_server, mail_username="me@example.com",
              mail_password="wrong")
    smtp_server.reject_auth = True

    result = mailer.notifier.send_test()
    assert result["ok"] is False
    assert "授权码" in result["error"]


def test_connection_failure_is_explained(store, smtp_server):
    """端口填错时给的是"连不上"，不是一堆 traceback。"""
    configure(store, smtp_server, mail_port=1)

    result = mailer.notifier.send_test()
    assert result["ok"] is False
    assert "连不上" in result["error"] or "SMTP" in result["error"]


# ---------------------------------------------------------------- 头注入

def test_rejects_newline_in_recipient(store, smtp_server):
    """收件人里塞换行 = 注入额外邮件头，必须拒。"""
    with pytest.raises(mailer.MailError) as exc:
        mailer.parse_addresses("me@example.com\r\nBcc: evil@example.com")
    assert "换行" in str(exc.value)


def test_rejects_bad_recipient(store, smtp_server):
    with pytest.raises(mailer.MailError) as exc:
        mailer.parse_addresses("not-an-email")
    assert "格式" in str(exc.value)


def test_rejects_newline_in_subject(store, smtp_server):
    configure(store, smtp_server)
    with pytest.raises(mailer.MailError) as exc:
        mailer.send_mail("主题\r\nBcc: evil@example.com", "正文")
    assert "换行" in str(exc.value)


def test_multiple_recipients(store, smtp_server):
    configure(store, smtp_server, mail_to="a@example.com, b@example.com")

    assert mailer.notifier.send_test()["ok"] is True
    rcpts = " ".join(smtp_server.messages[0]["to"])
    assert "a@example.com" in rcpts and "b@example.com" in rcpts


# ---------------------------------------------------------------- 事件与合并

def test_disabled_sends_nothing(store, smtp_server):
    configure(store, smtp_server, mail_enabled=False)

    mailer.notifier.task_finished("任务A", True, size=100)
    mailer.notifier.flush()
    assert smtp_server.messages == []


def test_complete_event_is_sent(store, smtp_server):
    configure(store, smtp_server)

    mailer.notifier.task_finished("电影.mkv", True, size=2 * 1024 ** 3,
                                  path="D:/downloads/电影.mkv", elapsed=125)
    mailer.notifier.flush()

    assert len(smtp_server.messages) == 1
    body = body_of(parse(smtp_server.messages[0]["data"]))
    assert "电影.mkv" in body
    assert "2.0 GB" in body
    assert "2 分" in body


def test_fail_event_respects_toggle(store, smtp_server):
    configure(store, smtp_server, mail_on_fail=False)

    mailer.notifier.task_finished("坏任务", False, error="超时")
    mailer.notifier.flush()
    assert smtp_server.messages == []

    configure(store, smtp_server, mail_on_fail=True)
    mailer.notifier.task_finished("坏任务", False, error="超时")
    mailer.notifier.flush()
    assert len(smtp_server.messages) == 1
    assert "超时" in body_of(parse(smtp_server.messages[0]["data"]))


def test_batch_is_merged_into_one_mail(store, smtp_server):
    """批量下载 3 个文件只发一封 —— 否则就是刷屏。"""
    configure(store, smtp_server)

    for name in ("a.iso", "b.iso", "c.iso"):
        mailer.notifier.task_finished(name, True, size=1024)
    mailer.notifier.flush()

    assert len(smtp_server.messages) == 1
    message = parse(smtp_server.messages[0]["data"])
    body = body_of(message)
    for name in ("a.iso", "b.iso", "c.iso"):
        assert name in body
    assert "3 个完成" in subject_of(message)


def test_mixed_batch_shows_both_sections(store, smtp_server):
    configure(store, smtp_server)

    mailer.notifier.task_finished("好人.iso", True, size=1024)
    mailer.notifier.task_finished("坏人.iso", False, error="磁盘满了")
    mailer.notifier.flush()

    body = body_of(parse(smtp_server.messages[0]["data"]))
    assert "好人.iso" in body and "坏人.iso" in body
    assert "磁盘满了" in body


def test_send_failure_does_not_raise(store, smtp_server):
    """SMTP 挂了也不能把调用方带崩 —— 它是在任务线程里被调用的。"""
    configure(store, smtp_server, mail_port=1)

    mailer.notifier.task_finished("x.iso", True)
    mailer.notifier.flush()          # 不该抛异常
    assert mailer.notifier.last_result["ok"] is False


# ---------------------------------------------------------------- 接口

def test_settings_api_masks_password(client, smtp_server):
    login(client)
    from app.core import settings_store as store

    configure(store, smtp_server, mail_username="me@example.com",
              mail_password="secret-code")
    store.put_many({"mail_password": "secret-code"})

    data = client.get("/api/settings").json()
    assert data["mail_password"] == "********"
    assert data["mail_password_set"] is True


def test_settings_api_keeps_password_when_masked(client, smtp_server):
    login(client)
    """前端把掩码原样提交回来时，不能把真授权码覆盖成 ********。"""
    from app.core import settings_store as store

    store.put_many({"mail_password": "secret-code"})
    client.put("/api/settings", json={"values": {"mail_password": "********"}})

    assert store.get("mail_password") == "secret-code"


def test_settings_api_rejects_bad_recipient(client):
    login(client)
    r = client.put("/api/settings", json={"values": {
        "mail_to": "me@example.com\r\nBcc: evil@example.com"}})
    assert r.status_code == 400


def test_settings_api_rejects_bad_security(client):
    login(client)
    r = client.put("/api/settings", json={"values": {"mail_security": "tls"}})
    assert r.status_code == 400


def test_mail_test_endpoint(client, smtp_server):
    login(client)
    from app.core import settings_store as store

    configure(store, smtp_server)
    r = client.post("/api/settings/mail/test")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert len(smtp_server.messages) == 1

