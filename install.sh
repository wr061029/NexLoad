#!/usr/bin/env bash
# NexLoad 一键安装（Linux）
#
#   ./install.sh              装依赖（默认先试官方 PyPI，失败再换国内镜像）
#   ./install.sh --mirror     直接先用国内镜像
#   PYTHON=python3.12 ./install.sh    指定用哪个解释器
#
# 三件事：
#   1. 找一个 3.11 ~ 3.13 的 64 位 python3（libtorrent 只发到这个范围）
#   2. 在项目目录建 venv，装 requirements.txt
#   3. 校验 libtorrent / ffmpeg 真能 import
#
# 全程不需要 root：venv 和依赖都落在项目目录里，不碰系统 Python，不写 /usr。
#
# 为什么卡 3.11~3.13：libtorrent 的预编译包只覆盖到 cp313（cp314 还没有）。
# 在 3.14 上 pip 会直接报 No matching distribution found，一个依赖都装不上。

set -uo pipefail

cd "$(dirname "$0")" || exit 1

RED=''; GREEN=''; YELLOW=''; CYAN=''; RESET=''
if [ -t 1 ]; then
    RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'
    CYAN=$'\033[36m'; RESET=$'\033[0m'
fi

info() { printf '%s%s%s\n' "$CYAN" "$*" "$RESET"; }
ok()   { printf '%s%s%s\n' "$GREEN" "$*" "$RESET"; }
warn() { printf '%s%s%s\n' "$YELLOW" "$*" "$RESET"; }
fail() { printf '%s%s%s\n' "$RED" "$*" "$RESET" >&2; exit 1; }

MIRROR_FIRST=0
[ "${1:-}" = "--mirror" ] && MIRROR_FIRST=1

VENV="venv"
VENV_PY="$VENV/bin/python"
REQ="requirements.txt"

# ---------------------------------------------------------------- 环境判断

# musl（Alpine）上 libtorrent 没有预编译包，pip 只会报一句看不懂的错，提前说清楚
if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    OS_NAME="${PRETTY_NAME:-$ID}"
else
    OS_NAME="unknown"
fi
if ldd --version 2>&1 | head -n1 | grep -qi musl; then
    warn "检测到 musl libc（$OS_NAME）。"
    warn "libtorrent 只发布 glibc 的 wheel，这个环境装不上 BT 引擎。"
    warn "建议改用 Docker（镜像基于 Debian），或者换一个 glibc 的发行版。"
    printf '\n'
fi

py_version_ok() {
    "$1" - <<'PY' >/dev/null 2>&1
import struct, sys
sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) and struct.calcsize("P") == 8 else 1)
PY
}

py_version_of() {
    "$1" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null
}

find_python() {
    if [ -n "${PYTHON:-}" ]; then
        if command -v "$PYTHON" >/dev/null 2>&1; then
            if py_version_ok "$(command -v "$PYTHON")"; then
                command -v "$PYTHON"; return 0
            fi
            warn "PYTHON=$PYTHON 版本是 $(py_version_of "$(command -v "$PYTHON")")，不在 3.11~3.13 内"
        else
            warn "PYTHON=$PYTHON 找不到"
        fi
    fi
    for c in python3.12 python3.13 python3.11 python3; do
        command -v "$c" >/dev/null 2>&1 || continue
        if py_version_ok "$(command -v "$c")"; then
            command -v "$c"; return 0
        fi
    done
    return 1
}

install_hint() {
    warn "没找到可用的 Python（需要 3.11 ~ 3.13 的 64 位版本）。"
    if command -v python3 >/dev/null 2>&1; then
        warn "你当前的 python3 是 $(py_version_of "$(command -v python3)" 2>/dev/null || echo 未知)，不能用。"
    fi
    printf '\n'
    case "${ID:-}" in
        ubuntu|debian|linuxmint|pop)
            printf '  sudo apt update && sudo apt install -y python3.12 python3.12-venv\n'
            printf '  # 或先看有哪些：apt-cache search ^python3\\.1[123]$\n' ;;
        fedora)
            printf '  sudo dnf install -y python3.12\n' ;;
        centos|rhel|rocky|almalinux)
            printf '  sudo dnf install -y python3.12 python3.12-pip\n' ;;
        arch|manjaro)
            printf '  sudo pacman -S --noconfirm python\n' ;;
        alpine)
            printf '  # Alpine 是 musl，没有 libtorrent 的预编译包，建议改用 Docker\n' ;;
        *)
            printf '  装一个 3.12 的 Python，或者直接用 Docker 方式（不需要 Python）\n' ;;
    esac
    printf '\n'
    printf '  也可以自己指定：PYTHON=/path/to/python3.12 ./install.sh\n'
    exit 1
}

# ---------------------------------------------------------------- venv

has_pip() {
    [ -x "$VENV_PY" ] && "$VENV_PY" -m pip --version >/dev/null 2>&1
}

bootstrap_pip() {
    # Debian/Ubuntu 精简安装里没有 ensurepip，导致 python3 -m venv 直接失败。
    # 不装系统包也能救：先用 --without-pip 建 venv，再跑官方 get-pip.py。
    # 这样整个安装过程不需要 sudo。
    info "venv 里没有 pip，尝试用 get-pip.py 补上（不需要 root）..."
    tmp="$(mktemp -d)"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --max-time 120 https://bootstrap.pypa.io/get-pip.py -o "$tmp/get-pip.py" \
            || curl -fsSL --max-time 120 https://mirrors.aliyun.com/pypi/get-pip.py -o "$tmp/get-pip.py" \
            || { rm -rf "$tmp"; return 1; }
    elif command -v wget >/dev/null 2>&1; then
        wget -q -T 120 -O "$tmp/get-pip.py" https://bootstrap.pypa.io/get-pip.py \
            || { rm -rf "$tmp"; return 1; }
    else
        rm -rf "$tmp"; return 1
    fi
    "$VENV_PY" "$tmp/get-pip.py" --no-warn-script-location >/dev/null 2>&1
    rm -rf "$tmp"
    has_pip
}

# ---------------------------------------------------------------- 主流程

info "=========================================="
info " NexLoad 安装程序"
info "=========================================="
info "系统：$OS_NAME"
info "目录：$(pwd)"
printf '\n'

PY="$(find_python)" || install_hint
ok "使用 Python：$PY（$(py_version_of "$PY")）"

if has_pip; then
    ok "venv 已就绪：$("$VENV_PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
else
    if [ -d "$VENV" ]; then
        info "现有 venv 不完整，重建"
        rm -rf "$VENV"
    fi

    info "创建虚拟环境 venv/ ..."
    if ! "$PY" -m venv "$VENV" 2>/tmp/nexload-venv.log; then
        # 典型情况：Debian/Ubuntu 缺 python3-venv（ensurepip 不存在）
        info "标准方式建不出来，改用 --without-pip 再补 pip"
        rm -rf "$VENV"
        if ! "$PY" -m venv --without-pip "$VENV"; then
            cat /tmp/nexload-venv.log >&2 2>/dev/null || true
            fail "创建 venv 失败。Debian/Ubuntu 上装一下 venv 支持再试：
  sudo apt install -y python3-venv"
        fi
    fi

    if ! has_pip; then
        if ! bootstrap_pip; then
            fail "venv 里装不上 pip。装一下系统包再试：
  sudo apt install -y python3-venv   # Debian/Ubuntu
  sudo dnf install -y python3-pip    # Fedora"
        fi
    fi
    ok "venv 就绪：$("$VENV_PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')"
fi

printf '\n'
if [ ! -f "$REQ" ]; then
    fail "找不到 $REQ，是不是没在项目根目录跑？"
fi

install_deps() {
    # $1 = 索引地址（空 = 官方源）
    local idx="$1"
    if [ -z "$idx" ]; then
        info "安装依赖（官方 PyPI，首次约 150 MB）..."
        "$VENV_PY" -m pip install --disable-pip-version-check -r "$REQ"
    else
        info "换源安装：$idx"
        "$VENV_PY" -m pip install --disable-pip-version-check -r "$REQ" -i "$idx"
    fi
}

TUNA="https://pypi.tuna.tsinghua.edu.cn/simple"
ALIYUN="https://mirrors.aliyun.com/pypi/simple"

installed=0
if [ "$MIRROR_FIRST" -eq 1 ]; then
    ORDER=("$TUNA" "$ALIYUN" "")
else
    ORDER=("" "$TUNA" "$ALIYUN")
fi

for idx in "${ORDER[@]}"; do
    if install_deps "$idx"; then
        installed=1
        break
    fi
    warn "这个源没装上，换下一个"
done

if [ "$installed" -ne 1 ]; then
    fail "依赖没装上。可以手动执行：
  venv/bin/python -m pip install -r requirements.txt -i $TUNA"
fi

printf '\n'
info "校验安装结果..."
if ! "$VENV_PY" - <<'PY'
import sys
mods = ["fastapi", "uvicorn", "sqlalchemy", "alembic", "argon2",
        "paramiko", "psutil", "libtorrent", "imageio_ffmpeg"]
missing = []
for name in mods:
    try:
        __import__(name)
    except Exception as exc:  # noqa: BLE001
        missing.append("%s (%s)" % (name, exc))
if missing:
    print("  缺少模块：" + ", ".join(missing))
    raise SystemExit(1)
import libtorrent, imageio_ffmpeg
print("  Python      %s" % sys.version.split()[0])
print("  libtorrent  %s" % getattr(libtorrent, "__version__", "?"))
print("  ffmpeg      %s" % imageio_ffmpeg.get_ffmpeg_exe())
PY
then
    fail "依赖装完了但有模块 import 不了，把上面的报错发出来看看。"
fi

if [ -f web/dist/index.html ]; then
    ok "  前端产物    web/dist 已就绪"
else
    warn "  web/dist 不存在：这不是正常发布的包，需要自己 npm run build"
fi

printf '\n'
ok "=========================================="
ok " 安装完成"
ok "=========================================="
info "启动：./start.sh"
info "  默认 http://127.0.0.1:8388"
info "  局域网访问：NEXLOAD_BIND=0.0.0.0 ./start.sh"
info "  换端口：    NEXLOAD_PORT=9000 ./start.sh"
info "首次启动会打印一个随机密码，登录后到「设置 → 账号」改掉。"
info "更多说明见 USAGE.md。"
printf '\n'