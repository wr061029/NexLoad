"""SFTP 传输，基于 paramiko。

几个关键点：

- **私钥认证**：私钥可能是 RSA / Ed25519 / ECDSA，要挨个试，
  不能只按 RSA 解析 —— 现在新一点的服务器默认给的就是 Ed25519。
- **Host key**：没做校验（AutoAddPolicy）。这是个真实的安全取舍：
  自建服务器很多没有固定指纹，做严格校验会让用户没法用。
  这里只保证连接是同一次会话，不做指纹持久化。
- **续传**：SFTP 直接 `seek(offset)` 就行，比 FTP 的 REST 干净。
- **取消**：paramiko 没有取消机制，靠分块循环里检查 flag。
"""

import io
import socket
import stat
import time

import paramiko

from app.remote.base import RemoteError, load_credential, join_path

PROTOCOL = "sftp"

CONNECT_TIMEOUT = 15

# 单次操作允许的最长"无数据"时间。SFTP 传大文件是连续出数据的，
# 60 秒一个字节都没有必然是链路已经死了（详见 _connect 里的说明）。
SFTP_OP_TIMEOUT = 60

CHUNK = 256 * 1024


def _load_private_key(text, passphrase):
    """挨个试私钥类型。

    私钥有两种常见封装：
    - OpenSSH 格式（`-----BEGIN OPENSSH PRIVATE KEY-----`）：现在的默认，
      只能走 paramiko 的通用入口。
    - PEM 老格式（`-----BEGIN RSA PRIVATE KEY-----`）：老服务器或手工生成的多，
      要按具体类型解析。

    两种都支持，所以先试通用入口，失败再按类型逐个试。
    """
    text = str(text or "").strip()
    if not text:
        return None

    password = passphrase or None
    errors = []

    loader = getattr(paramiko.PKey, "from_type_string", None)
    if loader is not None:
        try:
            return loader(text, password)
        except Exception as exc:                     # noqa: BLE001
            # 这个异常类的 __str__ 自己会抛 TypeError，只能取类型名
            errors.append("OpenSSH 格式：%s" % type(exc).__name__)

    for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            return cls.from_private_key(io.StringIO(text), password=password)
        except Exception as exc:                     # noqa: BLE001
            errors.append("%s：%s" % (cls.__name__, type(exc).__name__))

    raise RemoteError("私钥解析失败（支持 OpenSSH 与 PEM 格式的 RSA/Ed25519/ECDSA）：%s"
                      % "; ".join(errors[:4]))


def _connect(server):
    """建立 SSH + SFTP。返回 (client, sftp)。用完必须 close。"""
    cred = load_credential(server.get("credential"))
    host = server["host"]
    port = int(server["port"] or 22)

    client = paramiko.SSHClient()
    # 见文件头说明：不做指纹固定，否则自建服务器基本没法用
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    private_key = None
    if cred.get("private_key"):
        private_key = _load_private_key(cred.get("private_key"),
                                        cred.get("key_passphrase"))

    password = str(cred.get("password") or "") or None

    try:
        client.connect(
            hostname=host,
            port=port,
            username=server["username"],
            password=password if private_key is None else None,
            pkey=private_key,
            timeout=CONNECT_TIMEOUT,
            allow_agent=False,
            look_for_keys=False,
        )
    except paramiko.AuthenticationException:
        raise RemoteError("认证失败：账号/密码不对，或者私钥不匹配")
    except paramiko.SSHException as exc:
        raise RemoteError("SSH 握手失败：%s" % exc)
    except socket.gaierror as exc:
        raise RemoteError("域名解析失败（%s）：%s" % (host, exc))
    except (OSError, socket.timeout) as exc:
        raise RemoteError("连不上 %s:%s：%s" % (host, port, exc))

    try:
        sftp = client.open_sftp()
    except Exception as exc:                         # noqa: BLE001
        client.close()
        raise RemoteError("打不开 SFTP 子系统：%s" % exc)

    # paramiko 的 connect(timeout=15) 只管 TCP 握手和 banner，
    # 之后 open_sftp/listdir/read 都走 channel，**没有任何超时**。
    # 一条"连上了但不再说话"的连接会让下载线程永久阻塞：
    # cancel_event 只在两次 read 之间检查，卡死的 recv 永不返回 →
    # 取消没反应 → 线程变僵尸 → 永久占一个并发槽（pull 只有 2 个，
    # 两个僵尸就能把队列饿死，重启前无解）。
    sftp.get_channel().settimeout(SFTP_OP_TIMEOUT)

    return client, sftp


def _close(client):
    try:
        client.close()
    except Exception:
        pass


def check(server):
    started = time.time()
    client, sftp = _connect(server)

    try:
        # 列一下根目录，证明 SFTP 子系统真的可用（不只是 SSH 连上了）
        sftp.listdir_attr(server.get("base_path") or "/")
    except IOError as exc:
        raise RemoteError("登录成功但列目录失败：%s" % exc)
    finally:
        _close(client)

    return {
        "ok": True,
        "latency_ms": int((time.time() - started) * 1000),
        "message": "SFTP 就绪",
    }


def list_dir(server, path):
    client, sftp = _connect(server)

    try:
        entries = []
        for attr in sftp.listdir_attr(path or "/"):
            is_dir = stat.S_ISDIR(attr.st_mode or 0)
            entries.append({
                "name": attr.filename,
                "path": join_path(path or "/", attr.filename),
                "is_dir": is_dir,
                "size": 0 if is_dir else int(attr.st_size or 0),
                "mtime": int(attr.st_mtime or 0),
            })
    except IOError as exc:
        raise RemoteError("列目录失败：%s" % exc)
    finally:
        _close(client)

    entries.sort(key=lambda item: (not item["is_dir"], item["name"].lower()))
    return entries


def size(server, path):
    client, sftp = _connect(server)
    try:
        try:
            return int(sftp.stat(path).st_size or 0)
        except IOError:
            return -1
    finally:
        _close(client)


def download(server, remote_path, local_path, on_progress=None, cancel_event=None):
    import os

    client, sftp = _connect(server)

    try:
        try:
            total = int(sftp.stat(remote_path).st_size or 0)
        except IOError as exc:
            raise RemoteError("取文件信息失败：%s" % exc)

        offset = 0
        try:
            offset = os.path.getsize(local_path)
        except OSError:
            offset = 0
        if offset > total:
            offset = 0

        written = offset
        mode = "ab" if offset else "wb"

        with sftp.open(remote_path, "rb") as remote_handle:
            if offset:
                remote_handle.seek(offset)

            with open(local_path, mode) as local_handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RemoteError("已取消")

                    chunk = remote_handle.read(CHUNK)
                    if not chunk:
                        break
                    local_handle.write(chunk)
                    written += len(chunk)
                    if on_progress:
                        on_progress(written, total or written)

        return {"downloaded": written, "total": total or written}

    except RemoteError:
        raise
    except IOError as exc:
        raise RemoteError("下载中断：%s" % exc)
    finally:
        _close(client)


def upload(server, local_path, remote_dir, on_progress=None, cancel_event=None):
    import os

    name = os.path.basename(local_path)
    remote_path = join_path(remote_dir, name)
    total = os.path.getsize(local_path)

    client, sftp = _connect(server)

    try:
        sent = 0
        # 手动分块而不是 sftp.put，因为 put 的 callback 没法取消
        with open(local_path, "rb") as local_handle:
            with sftp.open(remote_path, "wb") as remote_handle:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RemoteError("已取消")

                    chunk = local_handle.read(CHUNK)
                    if not chunk:
                        break
                    remote_handle.write(chunk)
                    sent += len(chunk)
                    if on_progress:
                        on_progress(sent, total)

        if on_progress:
            on_progress(total, total)
        return {"uploaded": total, "path": remote_path}

    except RemoteError:
        raise
    except IOError as exc:
        raise RemoteError("上传中断：%s" % exc)
    finally:
        _close(client)
