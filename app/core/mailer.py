"""邮件提醒。

三件事想清楚了才写的：

1. **发送必须在后台线程**。QQ/163 的 SMTP 有时候握手就要几秒，
   卡在任务线程里会让下载完成后迟迟不落库，看起来像卡死。

2. **一批任务合并成一封**。批量下载 20 个文件，逐个发就是 20 封邮件——
   没人想看这个。所以完成事件先进一个队列，等 `mail_batch_window` 秒
   （默认 30）没有新事件了，再合成一封。

3. **发信失败绝不影响下载**。邮件只是通知，失败了记一条日志就够，
   不能让一个 SMTP 故障把任务标记成失败。
"""

import re
import smtplib
import ssl
import threading
import time
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formatdate, formataddr

from app.core import settings_store as store

# 连接/读写的超时。SMTP 卡住时不能无限等
TIMEOUT = 15

# 地址校验。宁可严一点：收件人是拼进 SMTP 命令里的，
# 带空格或换行会被当成额外命令
ADDRESS_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[A-Za-z]{2,}$")

# 邮件头里绝对不能出现换行：一个 \r\n 就能注入 Bcc、Content-Type 之类的头
NEWLINE_RE = re.compile(r"[\r\n]")


class MailError(Exception):
    """发信失败。消息直接给用户看，写清楚是哪一步的问题。"""


def parse_addresses(raw):
    """把 "a@x.com, b@y.com" 拆成列表并逐个校验。"""
    text = str(raw or "").replace("；", ",").replace(";", ",")
    items = [part.strip() for part in text.split(",") if part.strip()]
    if not items:
        raise MailError("没有填写收件人")

    for item in items:
        if NEWLINE_RE.search(item):
            raise MailError("收件人里不能有换行")
        if not ADDRESS_RE.match(item):
            raise MailError("收件人地址格式不对：%s" % item)
    return items


def _header(text, label):
    """构造邮件头的安全版本。"""
    value = str(text or "")
    if NEWLINE_RE.search(value):
        raise MailError("%s 里不能有换行" % label)
    return value.strip()


def _config():
    """把当前配置整理成发信需要的一组值。"""
    host = str(store.get("mail_host") or "").strip()
    if not host:
        raise MailError("没有填写 SMTP 服务器")

    try:
        port = int(store.get("mail_port") or 0)
    except (TypeError, ValueError):
        raise MailError("SMTP 端口不是数字")
    if not 1 <= port <= 65535:
        raise MailError("SMTP 端口必须在 1-65535 之间")

    security = str(store.get("mail_security") or "ssl").lower()
    if security not in ("ssl", "starttls", "none"):
        raise MailError("加密方式只能是 ssl / starttls / none")

    username = str(store.get("mail_username") or "").strip()
    password = str(store.get("mail_password") or "")
    sender = str(store.get("mail_from") or "").strip() or username
    if not sender:
        raise MailError("没有填写发件人")

    recipients = parse_addresses(store.get("mail_to"))

    return {
        "host": host,
        "port": port,
        "security": security,
        "username": username,
        "password": password,
        "sender": sender,
        "recipients": recipients,
    }


def send_mail(subject, body):
    """同步发一封信。失败抛 MailError。"""
    config = _config()

    subject = _header(subject, "邮件主题")
    sender = _header(config["sender"], "发件人")
    if not ADDRESS_RE.match(sender):
        raise MailError("发件人地址格式不对：%s" % sender)

    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = Header(subject, "utf-8")
    message["From"] = formataddr(("NexLoad", sender))
    message["To"] = ", ".join(config["recipients"])
    message["Date"] = formatdate(localtime=True)

    host, port = config["host"], config["port"]

    try:
        if config["security"] == "ssl":
            server = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT,
                                      context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(host, port, timeout=TIMEOUT)

        try:
            if config["security"] == "starttls":
                server.starttls(context=ssl.create_default_context())

            if config["username"]:
                server.login(config["username"], config["password"])

            server.sendmail(sender, config["recipients"], message.as_string())
        finally:
            try:
                server.quit()
            except Exception:
                # 服务器已经断了，quit 失败没什么可做的
                pass

    except smtplib.SMTPAuthenticationError:
        raise MailError(
            "SMTP 登录被拒。QQ/163 这类邮箱要用「授权码」而不是登录密码，"
            "并且确认账号里开启了 SMTP 服务。")
    except smtplib.SMTPRecipientsRefused as exc:
        raise MailError("收件人被拒绝：%s" % exc)
    except smtplib.SMTPServerDisconnected:
        raise MailError("SMTP 服务器断开了连接，检查端口和加密方式是否匹配")
    except (OSError, ssl.SSLError) as exc:
        raise MailError("连不上 SMTP 服务器（%s:%s）：%s" % (host, port, exc))
    except smtplib.SMTPException as exc:
        raise MailError("SMTP 出错：%s" % exc)


def _format_size(size):
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return "%.1f %s" % (value, unit) if unit != "B" else "%d B" % value
        value /= 1024
    return "-"


def _format_duration(seconds):
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return "-"
    if total < 60:
        return "%d 秒" % total
    if total < 3600:
        return "%d 分 %d 秒" % (total // 60, total % 60)
    return "%d 小时 %d 分" % (total // 3600, (total % 3600) // 60)


def compose(batch):
    """把一批事件合成一封信。返回 (subject, body)。"""
    done = [item for item in batch if item["ok"]]
    failed = [item for item in batch if not item["ok"]]

    if len(batch) == 1:
        item = batch[0]
        if item["ok"]:
            subject = "NexLoad：下载完成 · %s" % item["name"]
        else:
            subject = "NexLoad：下载失败 · %s" % item["name"]
    else:
        parts = []
        if done:
            parts.append("%d 个完成" % len(done))
        if failed:
            parts.append("%d 个失败" % len(failed))
        subject = "NexLoad：%s" % "、".join(parts)

    lines = []
    if done:
        lines.append("已完成（%d）：" % len(done))
        for item in done:
            lines.append("  · %s  %s  用时 %s"
                         % (item["name"], _format_size(item.get("size")),
                            _format_duration(item.get("elapsed"))))
            if item.get("path"):
                lines.append("      %s" % item["path"])
        lines.append("")

    if failed:
        lines.append("失败（%d）：" % len(failed))
        for item in failed:
            lines.append("  · %s" % item["name"])
            if item.get("error"):
                lines.append("      %s" % str(item["error"])[:300])
        lines.append("")

    lines.append("—— 来自 NexLoad，时间 %s"
                 % time.strftime("%Y-%m-%d %H:%M:%S"))
    return subject, "\n".join(lines)


class Notifier:
    """收集完成/失败事件，攒够一个窗口后发一封邮件。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = []
        self._timer = None
        self.last_result = {"ok": None, "at": "", "error": "", "to": ""}

    # ---------------------------------------------------------------- 事件

    def task_finished(self, name, ok, size=0, path="", error="", elapsed=0):
        """任务结束。ok=False 表示彻底失败（重试已用尽）。"""
        if not store.get_bool("mail_enabled"):
            return
        if ok and not store.get_bool("mail_on_complete", True):
            return
        if not ok and not store.get_bool("mail_on_fail", True):
            return

        event = {
            "name": str(name or "未命名任务")[:120],
            "ok": bool(ok),
            "size": size or 0,
            "path": str(path or "")[:300],
            "error": str(error or "")[:300],
            "elapsed": elapsed or 0,
        }

        with self._lock:
            self._pending.append(event)
            if self._timer is None:
                window = max(1, store.get_int("mail_batch_window", 30))
                timer = threading.Timer(window, self._flush)
                timer.daemon = True
                self._timer = timer
                timer.start()

    def flush(self):
        """立刻发（测试和"马上结束"的场景用）。"""
        self._flush()

    # ---------------------------------------------------------------- 发送

    def _flush(self):
        with self._lock:
            batch = self._pending
            self._pending = []
            self._timer = None

        if not batch:
            return

        try:
            subject, body = compose(batch)
            send_mail(subject, body)
            self.last_result = {
                "ok": True,
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "error": "",
                "to": str(store.get("mail_to") or ""),
            }
        except MailError as exc:
            self._record_failure(str(exc))
        except Exception as exc:                     # noqa: BLE001
            # 邮件绝不能把下载流程带崩，所以这里兜住一切
            self._record_failure("%s: %s" % (type(exc).__name__, exc))

    def _record_failure(self, message):
        self.last_result = {
            "ok": False,
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "error": message[:300],
            "to": str(store.get("mail_to") or ""),
        }
        try:
            from app.db import repository as repo
            repo.log_event(0, "邮件提醒发送失败：%s" % message[:200], "warn")
        except Exception:
            # 记日志失败也不能再抛出去
            pass

    # ---------------------------------------------------------------- 测试

    def send_test(self):
        """设置页的"发送测试邮件"：同步发，把结果直接返回给用户。"""
        subject = "NexLoad：测试邮件"
        body = ("这是一封测试邮件。\n\n"
                "收到它，说明 SMTP 配置是对的，任务完成/失败时会给你发同样的通知。\n\n"
                "—— 来自 NexLoad，时间 %s" % time.strftime("%Y-%m-%d %H:%M:%S"))
        try:
            send_mail(subject, body)
        except MailError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:                     # noqa: BLE001
            return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}

        return {"ok": True, "to": str(store.get("mail_to") or "")}


notifier = Notifier()
