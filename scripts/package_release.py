"""打源码 zip。

用法：python scripts/package_release.py



包含：app / alembic / docker / scripts / web（含已构建的 dist）
      README.md / pyproject.toml / alembic.ini / docker-compose.yml
      .dockerignore / .gitignore / 空的 downloads/ / 启动说明.txt

不含：tests（后端测试，用户不需要）、docs（内部审阅材料）、
      node_modules / venv / data / logs / 各种打包产物
"""

import os
import pathlib
import shutil
import time
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = pathlib.Path(os.environ.get("TEMP", "/tmp")) / "nexload-release"
# 每次用全新的暂存目录：Windows 上 rmtree 经常因为只读属性/占用删不掉，
# 残留的旧文件会让 copy2 报 Permission denied（踩过两次）
STAGE = BASE / ("release-%d" % int(time.time()))
# 产物放项目外：项目目录里只留源码和环境，发布包统一在 ../NexLoad-release
OUT = ROOT.parent / "NexLoad-release" / "NexLoad-v0.1.zip"
PREFIX = "NexLoad-v0.1"

# 整个目录纳入
DIRS = ["app", "alembic", "docker", "scripts", "web"]

# 单个文件纳入
FILES = ["README.md", "pyproject.toml", "alembic.ini", "docker-compose.yml",
         ".dockerignore", ".gitignore"]

# 任何层级命中这些目录名就跳过
SKIP_DIRS = {"__pycache__", ".pytest_cache", "node_modules", ".venv", "venv",
             ".git", ".tools", ".preview", ".tmp", "data", "logs"}


def copy_tree(source: pathlib.Path, target: pathlib.Path):
    for item in source.iterdir():
        if item.is_dir():
            if item.name in SKIP_DIRS:
                continue
            copy_tree(item, target / item.name)
            continue
        if item.suffix in (".zip", ".tar", ".pyc"):
            continue
        if item.name.startswith(".") and item.name not in (
                ".npmrc", ".dockerignore", ".gitignore"):
            continue
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target / item.name)


def build():
    if STAGE.exists():
        shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True, exist_ok=True)

    package = STAGE / PREFIX
    # rmtree 可能因为文件被占用而清不干净，这里不能假设目录不存在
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

    # 空的下载目录（zip 里保留空目录需要有实体）
    (package / "downloads").mkdir(exist_ok=True)

    # 启动说明由脚本生成，保证里面的版本号和命令是当前的
    (package / "启动说明.txt").write_text(STARTUP, encoding="utf-8")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()

    count = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(package.rglob("*")):
            arcname = str(path.relative_to(STAGE)).replace("\\", "/")
            if path.is_dir():
                archive.writestr(arcname + "/", "")
                continue
            archive.write(path, arcname)
            count += 1

    size = OUT.stat().st_size / 1024 / 1024
    print("  %s  %.2f MB  %d 个文件" % (OUT.name, size, count))
    return OUT


STARTUP = """NexLoad v0.1
=============

自托管的离线下载管理器（HTTP / BT / 百度网盘 / FTP / SFTP）


一、Docker 跑（推荐）
---------------------
镜像在同目录的 nexload-v0.1.tar 里，导入后直接运行：

  docker load -i nexload-v0.1.tar

  docker run -d --name nexload ^
    -p 8653:8653 ^
    -v D:\\Downloads:/downloads ^
    -v D:\\NexLoad-data:/data ^
    nexload:0.1.0

  # 容器内 nginx 对外监听 8653，静态资源由 nginx 直接发，
  # /api 和 /ws 反代给内部的 uvicorn（只监听 127.0.0.1:8388）。

  # /downloads  → 宿主机真实的下载文件夹（下载的文件落在这里）
  # /data       → 数据库 + 上传的主题图片，务必持久化

  打开 http://127.0.0.1:8653
  首次启动会让你设置访问密码（也可以启动时给 NEXLOAD_PASSWORD 环境变量）。

  # 想用 docker compose：目录里有 docker-compose.yml，改一下挂载路径再
  #   docker compose up -d

  自己构建（可选）：
    docker build -f docker/Dockerfile -t nexload:0.1.0 .
    # 网络拉不动 Docker Hub 时换镜像站：
    docker build -f docker/Dockerfile -t nexload:0.1.0 ^
      --build-arg BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim .


二、直接跑（Windows，需要 Python 3.11+）
----------------------------------------
1. 安装依赖：
     pip install .

2. 启动：
     scripts\\run.cmd
   或者手动：
     python -m uvicorn app.main:app --host 127.0.0.1 --port 8388 --workers 1

3. 浏览器打开 http://127.0.0.1:8388

   注意：必须 --workers 1。任务队列、下载线程、BT session 都在进程内存里，
   多 worker 会让状态分裂。

   前端不用自己构建：web/dist 里已经是构建好的产物。


三、目录说明
------------
  app/            后端（FastAPI + 下载引擎）
    engines/      HTTP / BT 下载引擎
    cloud/        网盘适配器（百度）
    remote/       FTP / SFTP 传输
    api/          HTTP 接口
    core/         任务调度、状态机、邮件提醒
  web/            前端（Vue 3）；web/dist 是已构建好的产物
  docker/         Dockerfile、nginx.conf、supervisord.conf、entrypoint.sh
  alembic/        数据库迁移
  scripts/        开发/运维脚本（run.cmd 是 Windows 启动脚本）
  downloads/      默认下载目录（Docker 里映射到宿主机）


四、配置
--------
配置都在数据库里（设置页可改），也可以用环境变量覆盖路径：
  NEXLOAD_DATA_DIR      数据目录（默认 ./data）
  NEXLOAD_DOWNLOAD_DIR  下载目录（默认 ./downloads）
  NEXLOAD_TRUST_PROXY   反向代理后面设为 1（容器里已设）
  NEXLOAD_PASSWORD      首次启动的登录密码（不设则随机生成并打在日志里）


五、这版有什么
--------------
- 13 套配色（只改强调色，不动面板底色）
- 文件管理里按扩展名显示不同的文件类型图标
- 侧边栏品牌图标、浏览器标签图标、PWA manifest
- 代码审阅报告里 A/B 两档的修复（XFF 伪造、/ws 白名单、TokenCache 串号、
  SFTP 超时、全局写锁泄漏、迁移加 NOT NULL 失败、BT 僵尸种子、直链刷新
  持锁做网络调用、清理漏文件、两份上传表合并、状态机缺转移）


六、已知限制
------------
- 单实例运行，不支持多 worker / 多副本
- BT 需要放行对应端口才能连上外网 peer
- 百度网盘：非会员网页端下载有体积上限；上传受账号策略限制
- B 站下载引擎（app/engines/bili.py）已经在代码里并单独测试过，但**还没
  接进任务系统和界面** —— 下一版做，需要先补"一个任务多份产物"的建模
"""


if __name__ == "__main__":
    started = time.time()
    print("=== 打源码 zip ===")
    build()
    print("  耗时 %.1fs" % (time.time() - started))