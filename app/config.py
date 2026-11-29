"""配置：全部来自环境变量，带默认值。没有 pydantic-settings，就是一个普通类。"""

import os


def _int(name, default):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float(name, default):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# 项目根目录（app/ 的上一层）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DEFAULT_MIRRORS = [
    "https://gh-proxy.com/",
    "https://ghfast.top/",
    "https://ghproxy.net/",
]


class Settings:
    def __init__(self):
        self.base_dir = BASE_DIR

        # 目录
        self.data_dir = os.environ.get("NEXLOAD_DATA_DIR") or os.path.join(BASE_DIR, "data")
        self.download_dir = os.environ.get("NEXLOAD_DOWNLOAD_DIR") or os.path.join(BASE_DIR, "downloads")

        # 下载参数
        self.threads = _int("NEXLOAD_THREADS", 8)
        self.block_mb = _int("NEXLOAD_BLOCK_MB", 8)
        self.max_tasks = _int("NEXLOAD_MAX_TASKS", 3)
        self.retries = _int("NEXLOAD_RETRIES", 3)
        self.reserve_ratio = _float("NEXLOAD_RESERVE_RATIO", 0.1)

        # 网络
        self.probe_timeout = _int("NEXLOAD_PROBE_TIMEOUT", 12)
        self.read_timeout = _int("NEXLOAD_READ_TIMEOUT", 60)
        self.insecure = _bool("NEXLOAD_INSECURE", False)

        # 镜像
        raw = os.environ.get("NEXLOAD_MIRRORS")
        if raw is None:
            self.mirrors = list(DEFAULT_MIRRORS)
        else:
            self.mirrors = [p.strip() for p in raw.split(",") if p.strip()]

        # 日志
        self.log_level = os.environ.get("NEXLOAD_LOG_LEVEL", "INFO")

    def reload(self):
        """改了环境变量后重新读一遍（测试里用）。"""
        self.__init__()


settings = Settings()
