"""打 Linux 源码包（tar.gz）。

用法：python scripts/package_linux.py

和 package_release.py（Windows zip）是一对：内容基本一致，区别是
  · 多带 install.sh / start.sh（带可执行位）；
  · 不带 *.cmd（Windows 脚本，Linux 上没意义）；
  · 用 tar.gz 而不是 zip —— 能保留权限位，`tar xzf` 之后 .sh 直接能跑。

不含：tests（用户不需要）、docs（内部审阅材料）、node_modules / venv /
      .python / data / logs / 各种打包产物。
"""

import os
import pathlib
import shutil
import tarfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = pathlib.Path(os.environ.get("TEMP", "/tmp")) / "nexload-linux-release"
# 每次用全新的暂存目录：Windows 上 rmtree 常因为只读属性/占用删不干净，
# 残留的旧文件会让 copy2 报 Permission denied
STAGE = BASE / ("release-%d" % int(time.time()))
OUT = ROOT.parent / "NexLoad-release" / "NexLoad-v0.2-linux.tar.gz"
PREFIX = "NexLoad-v0.2"

# 整个目录纳入
DIRS = ["app", "alembic", "docker", "scripts", "web"]

# 单个文件纳入
FILES = ["README.md", "USAGE.md", "pyproject.toml", "alembic.ini",
         "docker-compose.yml", "requirements.txt", "install.sh", "start.sh",
         ".dockerignore", ".gitignore"]

# 任何层级命中这些目录名就跳过
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".venv", "venv",
             ".python", ".git", ".tools", ".preview", ".tmp", "data", "logs"}


def copy_tree(source: pathlib.Path, target: pathlib.Path):
    for item in source.iterdir():
        if item.is_dir():
            if item.name in SKIP_DIRS:
                continue
            copy_tree(item, target / item.name)
            continue
        if item.suffix in (".zip", ".tar", ".pyc", ".cmd", ".ps1"):
            continue
        if item.name.startswith(".") and item.name not in (
                ".npmrc", ".dockerignore", ".gitignore"):
            continue
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target / item.name)


def _tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo:
    """统一权限，让解压出来的东西不依赖打包者的 umask。

    Windows 上文件根本没有可执行位，不在这里补的话 install.sh 解压出来
    是 644，`./install.sh` 会直接 Permission denied。
    """
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    if info.isdir():
        info.mode = 0o755
    elif info.name.endswith(".sh"):
        info.mode = 0o755
    else:
        info.mode = 0o644
    return info


def build():
    if STAGE.exists():
        shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True, exist_ok=True)

    package = STAGE / PREFIX
    package.mkdir(parents=True, exist_ok=True)

    for name in DIRS:
        source = ROOT / name
        if not source.exists():
            print("  ! 缺少目录：%s" % name)
            continue
        copy_tree(source, package / name)

    for name in FILES:
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, package / name)
        else:
            print("  ! 缺少文件：%s" % name)

    # 空的下载目录（tar 里保留空目录需要有实体）
    (package / "downloads").mkdir(exist_ok=True)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()

    count = 0
    with tarfile.open(OUT, "w:gz", compresslevel=9) as archive:
        # add(recursive=True) 一次就够了；再逐个 add 子项会把每个文件写两遍
        archive.add(package, arcname=PREFIX, filter=_tar_filter)
    count = sum(1 for p in package.rglob("*") if p.is_file())

    size = OUT.stat().st_size / 1024 / 1024
    print("  %s  %.2f MB  %d 个文件" % (OUT.name, size, count))
    return OUT


if __name__ == "__main__":
    started = time.time()
    print("=== 打 Linux tar.gz ===")
    build()
    print("  耗时 %.1fs" % (time.time() - started))