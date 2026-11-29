"""FTP / FTPS 传输。

用标准库 ftplib，不引第三方依赖。几个实际会踩的点都写在这：

- **断点续传**：FTP 靠 `REST <offset>` + `RETR`。有的服务器不支持 REST，
  那就只能从头来 —— 所以要检查返回码，别假装续传成功。
- **MLSD 比 LIST 靠谱**：LIST 的输出格式各服务器都不一样，解析容易翻车。
  优先 `MLSD`（标准化的键值对），不支持再退回 `LIST`。
- **FTPS 是显式 TLS**：先明文连上，`AUTH TLS` 升级，再 `PROT P` 让数据通道也加密。
  漏了 `PROT P` 会下载失败（数据通道还是明文）。
- **被动模式**：默认开。主动模式在 NAT/防火墙后面基本连不上，但有些内网只认它。
"""

import ftplib
import re
import socket
import time

from app.remote.base import RemoteError, load_credential, join_path

PROTOCOL = "ftp"

CONNECT_TIMEOUT = 15
# 单次读的块大小。太小会让进度回调太频繁，太大又响应不了取消
CHUNK = 256 * 1024

# LIST 的兜底解析：权限 链接数 属主 组 大小 月 日 时间/年 名字
_LIST_RE = re.compile(
    r"^([-dl])[rwxsStT-]{9}\s+\d+\s+\S+\s+\S+\s+(\d+)\s+"
    r"(\w{3}\s+\d+\s+[\d:]+)\s+(.+)$")


def _connect(server):
    """连上去并登录。返回 ftplib 的 FTP/FTP_TLS 对象。"""
    cred = load_credential(server.get("credential"))
    password = str(cred.get("password") or "")
    host = server["host"]
    port = int(server["port"] or 21)

    try:
        if server.get("tls"):
            ftp = ftplib.FTP_TLS(timeout=CONNECT_TIMEOUT)
            ftp.encoding = "utf-8"
            ftp.connect(host, port, timeout=CONNECT_TIMEOUT)
            # 显式 TLS：先明文握手，再升级
            ftp.auth()
            ftp.login(server["username"], password)
            # 没有这行，数据通道仍是明文，有的服务器会直接拒绝 RETR
            ftp.prot_p()
        else:
            ftp = ftplib.FTP(timeout=CONNECT_TIMEOUT)
            ftp.encoding = "utf-8"
            ftp.connect(host, port, timeout=CONNECT_TIMEOUT)
            ftp.login(server["username"], password)

        ftp.set_pasv(bool(server.get("passive", True)))
    except ftplib.error_perm as exc:
        raise RemoteError("登录被拒绝：%s" % exc)
    except socket.gaierror as exc:
        raise RemoteError("域名解析失败（%s）：%s" % (host, exc))
    except (OSError, socket.timeout) as exc:
        raise RemoteError("连不上 %s:%s：%s" % (host, port, exc))
    except ftplib.all_errors as exc:
        raise RemoteError("FTP 连接失败：%s" % exc)

    return ftp


def _ensure_binary(ftp):
    """切到二进制模式。

    FTP 默认是 ASCII 模式，而这个模式下很多服务器会拒绝 SIZE
    （实测 pyftpdlib 直接回 550）。取文件大小之前必须切一次。
    """
    try:
        ftp.voidcmd("TYPE I")
    except ftplib.all_errors:
        # 少数服务器不认 TYPE I，原样继续
        pass


def _close(ftp):
    try:
        ftp.quit()
    except Exception:
        # 服务器已经断了，quit 报错没什么可做的
        try:
            ftp.close()
        except Exception:
            pass


def check(server):
    """连一次，量一下耗时。成功返回 ok。"""
    started = time.time()
    ftp = _connect(server)

    try:
        # 一个便宜的命令，证明登录后还能正常对话
        ftp.voidcmd("NOOP")
        message = ftp.getwelcome() or ""
    except ftplib.all_errors as exc:
        raise RemoteError("登录成功但 NOOP 失败：%s" % exc)
    finally:
        _close(ftp)

    return {
        "ok": True,
        "latency_ms": int((time.time() - started) * 1000),
        "message": message.splitlines()[0] if message else "",
    }


def list_dir(server, path):
    """列目录。优先 MLSD，不支持就退回 LIST。"""
    ftp = _connect(server)

    try:
        entries = []

        try:
            for name, facts in ftp.mlsd(path or "/"):
                kind = str(facts.get("type", "")).lower()
                if kind in ("cdir", "pdir"):
                    continue
                entries.append({
                    "name": name,
                    "path": join_path(path or "/", name),
                    "is_dir": kind == "dir",
                    "size": int(facts.get("size") or 0),
                    "mtime": _parse_mlsd_time(facts.get("modify")),
                })
        except ftplib.error_perm:
            # 服务器不支持 MLSD，退回老的 LIST
            entries = _list_fallback(ftp, path)

    except ftplib.error_perm as exc:
        raise RemoteError("列目录失败：%s" % exc)
    except ftplib.all_errors as exc:
        raise RemoteError("列目录出错：%s" % exc)
    finally:
        _close(ftp)

    entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    return entries


def _parse_mlsd_time(value):
    """MLSD 的时间是 YYYYMMDDHHMMSS(.sss)。"""
    text = str(value or "").strip()
    if len(text) < 14 or not text[:14].isdigit():
        return 0
    try:
        return int(time.mktime(time.strptime(text[:14], "%Y%m%d%H%M%S")))
    except (ValueError, OverflowError):
        return 0


def _list_fallback(ftp, path):
    """解析 LIST 输出。搞不清的条目直接跳过，不要瞎猜。"""
    lines = []
    try:
        ftp.retrlines("LIST %s" % (path or "/"), lines.append)
    except ftplib.error_perm as exc:
        raise RemoteError("列目录失败：%s" % exc)

    entries = []
    for line in lines:
        match = _LIST_RE.match(line)
        if not match:
            continue
        kind, size, _stamp, name = match.groups()
        if name in (".", ".."):
            continue
        entries.append({
            "name": name,
            "path": join_path(path or "/", name),
            "is_dir": kind == "d",
            "size": int(size) if kind == "-" else 0,
            "mtime": 0,
        })
    return entries


def size(server, path):
    """取文件大小。取不到返回 -1（服务器可能不支持 SIZE）。"""
    ftp = _connect(server)
    try:
        _ensure_binary(ftp)
        try:
            return int(ftp.size(path))
        except ftplib.error_perm:
            return -1
    finally:
        _close(ftp)


def download(server, remote_path, local_path, on_progress=None, cancel_event=None):
    """下载到 local_path。

    已经存在的部分文件会被当作"已下载"，用 REST 续传；
    服务器不支持 REST 时从头来（会先把本地文件截断）。
    """
    ftp = _connect(server)

    try:
        _ensure_binary(ftp)
        try:
            total = int(ftp.size(remote_path))
        except ftplib.error_perm:
            total = -1

        offset = 0
        try:
            import os
            offset = os.path.getsize(local_path)
        except OSError:
            offset = 0
        if total > 0 and offset > total:
            offset = 0
        if total < 0:
            offset = 0

        mode = "ab" if offset else "wb"
        written = offset

        connection = None
        try:
            if offset:
                try:
                    connection = ftp.transfercmd("RETR %s" % remote_path, rest=offset)
                except ftplib.error_perm:
                    # 不支持 REST：截断重来，别留下拼接坏的文件
                    offset = 0
                    written = 0
                    mode = "wb"
                    connection = ftp.transfercmd("RETR %s" % remote_path)
            else:
                connection = ftp.transfercmd("RETR %s" % remote_path)

            with open(local_path, mode) as handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RemoteError("已取消")

                    chunk = connection.recv(CHUNK)
                    if not chunk:
                        break
                    handle.write(chunk)
                    written += len(chunk)
                    if on_progress:
                        on_progress(written, total if total > 0 else written)
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
            # transfercmd 之后必须收尾，否则下次命令会错位
            try:
                ftp.voidresp()
            except Exception:
                pass

        return {"downloaded": written, "total": total if total > 0 else written}

    except RemoteError:
        raise
    except ftplib.error_perm as exc:
        raise RemoteError("下载被拒绝：%s" % exc)
    except ftplib.all_errors as exc:
        raise RemoteError("下载中断：%s" % exc)
    finally:
        _close(ftp)


def upload(server, local_path, remote_dir, on_progress=None, cancel_event=None):
    """把本地文件传到 remote_dir 下，文件名不变。"""
    import os

    name = os.path.basename(local_path)
    remote_path = join_path(remote_dir, name)
    total = os.path.getsize(local_path)

    ftp = _connect(server)

    try:
        sent = {"bytes": 0}

        class _Reader:
            """包一层文件对象：上传时分块读取，顺便报进度、响应取消。"""

            def __init__(self, handle):
                self.handle = handle

            def read(self, size=-1):
                if cancel_event is not None and cancel_event.is_set():
                    raise RemoteError("已取消")
                chunk = self.handle.read(size)
                if chunk and on_progress:
                    sent["bytes"] += len(chunk)
                    on_progress(sent["bytes"], total)
                return chunk

        with open(local_path, "rb") as handle:
            reader = _Reader(handle)
            try:
                ftp.storbinary("STOR %s" % remote_path, reader, blocksize=CHUNK)
            except RemoteError:
                raise
            except ftplib.error_perm as exc:
                raise RemoteError("上传被拒绝：%s" % exc)

        if on_progress:
            on_progress(total, total)
        return {"uploaded": total, "path": remote_path}

    except RemoteError:
        raise
    except ftplib.all_errors as exc:
        raise RemoteError("上传中断：%s" % exc)
    finally:
        _close(ftp)
