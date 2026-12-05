# NexLoad 单容器镜像：nginx（对 8653）+ uvicorn（只监听 127.0.0.1）
#
# 为什么用镜像源参数：Docker Hub 在有些网络下直连不通，
# 构建时可以用 --build-arg BASE_IMAGE=<镜像站>/library/python:3.12-slim 换源。
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

# Debian 软件源同样支持换镜像站（国内网络常用）
ARG APT_MIRROR=deb.debian.org

# pip 源：国内构建时 pypi.org 常常超时，和 apt 一样做成可替换参数
ARG PIP_INDEX=https://pypi.org/simple

ENV LANG=C.UTF-8 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    NEXLOAD_DATA_DIR=/data \
    NEXLOAD_DOWNLOAD_DIR=/downloads \
    NEXLOAD_TRUST_PROXY=1

# nginx 对前端 / 静态图片；supervisor 管两个进程；tini 收僵尸；curl 给健康检查。
# ffmpeg 不在这里装：Debian 的 ffmpeg 加依赖要 500MB+，改用 pip 的
# imageio-ffmpeg（静态二进制，约 37MB），见 pyproject.toml。
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g" \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || true ; \
    apt-get update \
 && apt-get install -y --no-install-recommends \
        nginx supervisor curl tini ca-certificates tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md alembic.ini ./
COPY app ./app
COPY alembic ./alembic
RUN pip install --no-cache-dir -i ${PIP_INDEX} .

# 前端构建产物（工作流里先在宿主机 npm run build，再打包镜像）
COPY web/dist /var/www/nexload

COPY docker/nginx.conf /etc/nginx/nginx.conf
COPY docker/supervisord.conf /etc/supervisor/conf.d/nexload.conf
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

RUN chmod +x /usr/local/bin/entrypoint.sh \
 && useradd --system --uid 1000 --create-home nexload \
 && mkdir -p /data/uploads /downloads \
 && chown -R nexload:nexload /data /downloads

# 服务端口：容器内 nginx 监听 8653
EXPOSE 8653

# /downloads = 下载目录（映射到宿主机真实文件夹）
# /data      = 数据库 + 上传的主题图片
VOLUME ["/downloads", "/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8653/api/health || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/nexload.conf"]
