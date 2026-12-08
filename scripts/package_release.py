"""打源码 zip。

用法：python scripts/package_release.py



包含：app / alembic / docker / scripts / web（含已构建的 dist）
      README.md / USAGE.md / pyproject.toml / alembic.ini / docker-compose.yml
      requirements.txt / 一键安装.cmd / 启动.cmd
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
OUT = ROOT.parent / "NexLoad-release" / "NexLoad-v0.2.zip"
PREFIX = "NexLoad-v0.2"

# 整个目录纳入
DIRS = ["app", "alembic", "docker", "scripts", "web"]

# 单个文件纳入
FILES = ["README.md", "USAGE.md", "pyproject.toml", "alembic.ini",
         "docker-compose.yml", "requirements.txt", "一键安装.cmd", "启动.cmd",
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


STARTUP = """NexLoad v0.2
=============

自托管的离线下载管理器（HTTP / BT / B 站 / 百度网盘 / FTP / SFTP）

每个页面怎么操作、设置项什么意思、常见故障怎么处理，都在同目录的
USAGE.md 里（GitHub 上也能直接看）。这份文件只讲怎么把它跑起来。


一、Docker 跑（推荐）
---------------------
镜像在同目录的 nexload-v0.2.tar 里，导入后直接运行：

  docker load -i nexload-v0.2.tar

  # 也可以直接从 Docker Hub 拉（amd64）：
  #   docker pull wwrcdcd/nexload:v0.2.0

  docker run -d --name nexload ^
    -p 8653:8653 ^
    -v D:\\Downloads:/downloads ^
    -v D:\\NexLoad-data:/data ^
    nexload:0.2.0

  # 容器内 nginx 对外监听 8653，静态资源由 nginx 直接发，
  # /api 和 /ws 反代给内部的 uvicorn（只监听 127.0.0.1:8388）。

  # /downloads  → 宿主机真实的下载文件夹（下载的文件落在这里）
  # /data       → 数据库 + 上传的主题图片，务必持久化

  打开 http://127.0.0.1:8653
  首次启动会让你设置访问密码（也可以启动时给 NEXLOAD_PASSWORD 环境变量）。
  镜像里已经带好 ffmpeg（随 pip 依赖打包，不是 apt 装的大包），
  B 站下载不用额外配置。

  # 想用 docker compose：目录里有 docker-compose.yml，改一下挂载路径再
  #   docker compose up -d

  自己构建（可选）：
    docker build -f docker/Dockerfile -t nexload:0.2.0 .
    # 网络拉不动 Docker Hub 时换镜像站：
    docker build -f docker/Dockerfile -t nexload:0.2.0 ^
      --build-arg BASE_IMAGE=docker.m.daocloud.io/library/python:3.12-slim .


二、直接跑（Windows，双击两次）
-------------------------------
1. 双击「一键安装.cmd」

   它会自己找一个 3.11 ~ 3.13 的 64 位 Python；一个都没有就问你一句，
   然后把 Python 3.12 装进本项目的 .python 目录（不动系统 PATH、不改环境变量）。
   接着建 venv、装依赖；PyPI 连不上会自动换清华 / 阿里镜像重试。

   为什么必须 3.11 ~ 3.13：libtorrent（BT 引擎）只提供到 Python 3.13 的
   预编译包。用 3.14 装会直接报 "No matching distribution found for
   libtorrent"，整条安装中断，一个依赖都装不上 —— 不是这个项目的毛病，
   是包还没跟上。别用系统里最新的那个 Python 硬装。

2. 双击「启动.cmd」

   浏览器打开 http://127.0.0.1:8388，首次启动会打印一个随机密码
   （想自己定就先设 NEXLOAD_PASSWORD 环境变量）。

   注意：必须 --workers 1。任务队列、下载线程、BT session 都在进程内存里，
   多 worker 会让状态分裂。

   前端不用自己构建：web/dist 里已经是构建好的产物。
   ffmpeg 随 imageio-ffmpeg 装在 venv 里，B 站下载不用另外配 PATH。


三、目录说明
------------
  app/            后端（FastAPI + 下载引擎）
    engines/      HTTP / BT / B 站下载引擎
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
- B 站视频下载：粘贴链接 / 整段分享文案自动识别视频码；先预览标题、画质、
  两条流大小再下载；支持合集批量下载（一集一个任务）
- B 站扫码登录：设置页有独立「B 站下载」板块，扫码页单独打开、二维码居中，
  手机扫过后二维码立即移除；登录后按账号权限取画质，默认画质可选
  （自动 / 480P / 1080P / 4K …）
- 文件管理：操作全部走右键菜单；新增「移动到…」；上传 / 新建文件夹
  改到右键空白处
- 外观：自定义背景图能真正显示（修复了 body 底色盖住背景层的 bug），
  侧边栏和顶栏跟随同一张背景，不再出现"上下分层"
- 合并中的 .merging 临时文件不再出现在文件列表里
- 13 套配色、文件类型图标、品牌图标、PWA manifest


六、已知限制
------------
- 单实例运行，不支持多 worker / 多副本
- BT 需要放行对应端口才能连上外网 peer
- B 站：番剧 / 课程（PGC）不支持；4K / 8K / 杜比需要对应大会员权限；
  未登录最高 480P
- 百度网盘：非会员网页端下载有体积上限；上传受账号策略限制


七、装不上怎么办
----------------
- 报 No matching distribution found for libtorrent
    当前 Python 是 3.14 或更高。删掉 venv 目录，重跑「一键安装.cmd」，
    它会自动装一个 3.12 到 .python\\ 里。
- 下载依赖卡住 / timeout
    脚本会自动换清华、阿里云镜像重试；还不行就手动：
      venv\\Scripts\\python.exe -m pip install -r requirements.txt ^
        -i https://pypi.tuna.tsinghua.edu.cn/simple
- 已经有 3.12 想复用自己的
      set NEXLOAD_PYTHON=C:\\Python312\\python.exe
    再跑「一键安装.cmd」。
- 公司网络完全禁 pip
    用第一部分 Docker 那条路，镜像里依赖都是现成的。
"""


if __name__ == "__main__":
    started = time.time()
    print("=== 打源码 zip ===")
    build()
    print("  耗时 %.1fs" % (time.time() - started))