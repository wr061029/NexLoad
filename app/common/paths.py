"""路径与单位工具：文件名清洗、磁盘空间、人类可读的字节数。"""

import os
import re
import shutil

# Windows 文件名里不允许的字符 + 控制字符
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_RESERVED = {"CON", "PRN", "AUX", "NUL"}
_RESERVED.update("COM%d" % i for i in range(1, 10))
_RESERVED.update("LPT%d" % i for i in range(1, 10))


def safe_filename(name, fallback="download.bin"):
    """把任意来源（URL / Content-Disposition）给的名字变成安全的本地文件名。"""
    if not name:
        return fallback

    # 只保留最后一段，防止 ../../ 之类的路径穿越
    name = name.replace("\\", "/").rsplit("/", 1)[-1]

    name = _ILLEGAL.sub("_", name)
    name = name.strip().strip(".")

    if not name:
        return fallback

    stem = name.split(".")[0].upper()
    if stem in _RESERVED:
        name = "_" + name

    if len(name) > 180:
        root, ext = os.path.splitext(name)
        name = root[: 180 - len(ext)] + ext

    return name


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)
    return path


def free_space(path):
    """返回该路径所在分区的剩余字节数；失败返回 0。"""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def human(n):
    """1536 -> '1.5KB'"""
    if not n:
        return "0B"
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024:
            if unit == "B":
                return "%dB" % int(v)
            return "%.1f%s" % (v, unit)
        v /= 1024
    return "%.1fTB" % v


def hms(seconds):
    """3725 -> '1:02:05'"""
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%02d:%02d" % (minutes, secs)
