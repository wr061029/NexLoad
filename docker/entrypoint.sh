#!/bin/sh
# 容器入口。以 root 起，做两件事后把控制权交给 supervisord。
#
# 为什么 supervisord 不降权：它要把子进程的日志写到 /dev/stdout，
# 非 root 打开那个设备会 EACCES，表现为启动即 FATAL。
# 真正的服务进程由 supervisor 的 user=nexload 降权，它们才是干活的。
#
# 为什么要 chown：/data 和 /downloads 通常是宿主机挂进来的卷，属主多为 root。
# 不修的话非 root 子进程写不了数据库，错误信息只有
# "unable to open database file"，很难看出真正原因。

set -e

mkdir -p /data/uploads /downloads

if ! chown -R nexload:nexload /data /downloads 2>/dev/null; then
    echo "[warn] 无法修改 /data 或 /downloads 的属主，写入可能会失败" >&2
fi

exec "$@"
