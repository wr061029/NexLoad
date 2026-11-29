"""假 SFTP 服务器（paramiko 自己就能当服务器）。

同样是真的 SSH 握手 + 真的 SFTP 协议，只是把文件系统换成测试目录。
"""

import os
import socket
import threading

import paramiko

USER = "sftptester"


class _Server(paramiko.ServerInterface):
    """只接受密码认证，够测试用。"""

    def __init__(self, username, password, authorized_key=None):
        self.username = username
        self.password = password
        self.authorized_key = authorized_key
        self.event = threading.Event()

    def check_auth_password(self, username, password):
        if username == self.username and password == self.password:
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_auth_publickey(self, username, key):
        """私钥认证：比对公钥指纹。"""
        if (self.authorized_key is not None and username == self.username
                and key.get_fingerprint() == self.authorized_key.get_fingerprint()):
            return paramiko.AUTH_SUCCESSFUL
        return paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_subsystem_request(self, channel, name):
        # 让 paramiko 的 SFTP 子系统接管
        return paramiko.ServerInterface.check_channel_subsystem_request(
            self, channel, name)

    def get_allowed_auths(self, username):
        return "publickey,password"


class _SFTPHandle(paramiko.SFTPHandle):
    def stat(self):
        try:
            return paramiko.SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError:
            return paramiko.SFTPServer.convert_errno(2)


class _SFTPServer(paramiko.SFTPServerInterface):
    ROOT = "."

    def _real(self, path):
        clean = path.replace("\\", "/").lstrip("/")
        return os.path.join(self.ROOT, clean) if clean else self.ROOT

    def list_folder(self, path):
        target = self._real(path)
        try:
            out = []
            for name in os.listdir(target):
                attr = paramiko.SFTPAttributes.from_stat(
                    os.stat(os.path.join(target, name)))
                attr.filename = name
                out.append(attr)
            return out
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def stat(self, path):
        try:
            return paramiko.SFTPAttributes.from_stat(os.stat(self._real(path)))
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    lstat = stat

    def open(self, path, flags, attr):
        target = self._real(path)
        try:
            binary_flag = getattr(os, "O_BINARY", 0)
            flags |= binary_flag

            mode = getattr(attr, "st_mode", None) or 0o666
            fd = os.open(target, flags, mode)
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

        if flags & os.O_WRONLY:
            handle = _SFTPHandle(paramiko.SFTP_NO_SUCH_FILE)
            handle.writefile = os.fdopen(fd, "wb")
        elif flags & os.O_RDWR:
            handle = _SFTPHandle(paramiko.SFTP_NO_SUCH_FILE)
            handle.readfile = os.fdopen(fd, "r+b")
            handle.writefile = handle.readfile
        else:
            handle = _SFTPHandle(paramiko.SFTP_NO_SUCH_FILE)
            handle.readfile = os.fdopen(fd, "rb")

        handle.filename = target
        return handle

    def remove(self, path):
        try:
            os.remove(self._real(path))
            return paramiko.SFTP_OK
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)

    def mkdir(self, path, attr):
        try:
            os.mkdir(self._real(path))
            return paramiko.SFTP_OK
        except OSError as exc:
            return paramiko.SFTPServer.convert_errno(exc.errno)


class FakeSFTP:
    """监听一个端口，每条连接起一个线程处理。"""

    def __init__(self, root, password="secret123", authorized_key=None):
        self.root = str(root)
        self.password = password
        # 给了公钥就同时接受私钥认证（测试私钥登录用）
        self.authorized_key = authorized_key
        self.port = 0
        self._sock = None
        self._thread = None
        self._running = False
        self.host_key = paramiko.RSAKey.generate(2048)

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.port = self._sock.getsockname()[1]
        self._running = True
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()
        return self

    def _serve(self):
        while self._running:
            try:
                client, _addr = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client):
        transport = None
        try:
            transport = paramiko.Transport(client)
            transport.add_server_key(self.host_key)
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, _SFTPServer)
            _SFTPServer.ROOT = self.root
            transport.start_server(server=_Server(USER, self.password, self.authorized_key))
            # 等会话结束
            transport.join(timeout=30)
        except Exception:
            pass
        finally:
            try:
                if transport is not None:
                    transport.close()
            except Exception:
                pass

    def stop(self):
        self._running = False
        try:
            self._sock.close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=3)

    def server_payload(self, password=None):
        return {
            "protocol": "sftp",
            "host": "127.0.0.1",
            "port": self.port,
            "username": USER,
            "credential": {"password": password or self.password},
            "base_path": "/",
            "tls": False,
            "passive": True,
        }
