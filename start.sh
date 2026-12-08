#!/usr/bin/env bash
# NexLoad 启动（Linux）
#
#   ./start.sh                     默认 http://127.0.0.1:8388
#   NEXLOAD_BIND=0.0.0.0 ./start.sh   局域网可访问
#   NEXLOAD_PORT=9000 ./start.sh      换端口
#
# 额外参数会原样转给 uvicorn，例如 ./start.sh --log-level debug
#
# 注意必须 --workers 1：任务队列、下载线程、BT session 都在进程内存里，
# 多 worker 会让状态分裂、WebSocket 推错进程。

set -uo pipefail

cd "$(dirname "$0")" || exit 1

if [ ! -x venv/bin/python ]; then
    printf '\033[33m[!] 还没安装依赖，先跑 ./install.sh\033[0m\n'
    exit 1
fi

export NEXLOAD_BIND="${NEXLOAD_BIND:-127.0.0.1}"
export NEXLOAD_PORT="${NEXLOAD_PORT:-8388}"

if [ -z "${NEXLOAD_PASSWORD:-}" ]; then
    printf '\033[36m[i] 没设 NEXLOAD_PASSWORD，首次启动会打印一个随机密码\033[0m\n'
fi

printf '\033[32m[*] NexLoad 启动中：http://%s:%s\033[0m\n' "$NEXLOAD_BIND" "$NEXLOAD_PORT"
[ "$NEXLOAD_BIND" = "0.0.0.0" ] && printf '\033[36m[i] 监听 0.0.0.0，局域网设备用本机 IP 访问\033[0m\n'

exec venv/bin/python -m uvicorn app.main:app \
    --host "$NEXLOAD_BIND" \
    --port "$NEXLOAD_PORT" \
    --workers 1 \
    "$@"