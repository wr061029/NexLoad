"""假 FTP 服务器（用 pyftpdlib 跑真实协议）。

测试里真连真传，不是 mock —— FTP 这种"状态机 + 数据连接"的东西，
mock 掉就等于什么都没测。
"""

import threading

from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

USER = "tester"
PASSWORD = "secret123"


class FakeFTP:
    def __init__(self, root):
        self.root = str(root)
        self.port = 0
        self.server = None
        self.thread = None
        self.avatar = None

    def start(self):
        authorizer = DummyAuthorizer()
        # elradfmwMT = 读写、删除、改名、建目录、列目录、改权限
        authorizer.add_user(USER, PASSWORD, self.root, perm="elradfmwMT")

        handler = FTPHandler
        handler.authorizer = authorizer
        handler.banner = "NexLoad fake ftp ready"

        self.server = FTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"timeout": 0.2}, daemon=True)
        self.thread.start()
        return self

    def stop(self):
        if self.server is not None:
            self.server.close_all()
        if self.thread is not None:
            self.thread.join(timeout=3)

    def server_payload(self, password=PASSWORD):
        return {
            "protocol": "ftp",
            "host": "127.0.0.1",
            "port": self.port,
            "username": USER,
            "credential": {"password": password},
            "base_path": "/",
            "tls": False,
            "passive": True,
        }
