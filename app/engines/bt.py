"""BT 引擎（libtorrent）。

和 HTTP 引擎最大的不同：HTTP 是我们起线程去"拉"，BT 是 libtorrent
在自己的线程里跑，我们去"收"它的事件。所以这里是一个常驻的 session
加一个 alert 泵，而不是每个任务一个线程。

一个进程只允许一个 session：
- 监听端口、连接数、上传限速都是全局资源
- DHT 的路由表也是进程级的
多个 session 会互相抢端口、重复维护 DHT 表，纯属自找麻烦。

安全上有一件事必须做：种子里面的文件路径是不可信的。恶意种子可以写
../../.ssh/authorized_keys 或者绝对路径，libtorrent 会照着写。所以拿到
元数据后、开始下载前，必须逐个校验文件路径。
"""

import os
import threading
import time
from pathlib import Path, PurePosixPath

import libtorrent as lt

# 元数据迟迟拿不到的容忍时间（秒）。magnet 只给了 info_hash，
# 没有元数据就不知道要下什么，一直等下去用户只会看到 0%。
# 冷门种子可能要等很久才有做种的人上线，所以做成可配置。
METADATA_TIMEOUT = 600

# alert 泵的轮询间隔
PUMP_INTERVAL = 0.2


def apply_default_trackers(params, trackers):
    """magnet 里没有 tr= 时补上默认 tracker 列表。

    很多站点给的磁力链接是"裸的"（只有 xt/dn/xl），不带 tracker，
    这时唯一的 Peer 发现途径就是 DHT。DHT 在部分网络下不稳定，
    补一批公共 tracker 能显著提高成功率。

    种子自带 tracker 就绝不覆盖 —— 那是发布者指定的，换了可能连不上。
    返回是否真的注入了。
    """
    if params.trackers or not trackers:
        return False
    params.trackers = [str(t).strip() for t in trackers if str(t).strip()]
    return bool(params.trackers)


class BTError(Exception):
    """BT 相关错误。"""


class TorrentPathError(BTError):
    """种子里的文件路径不安全。"""


# ------------------------------------------------------------------ 路径校验

def check_file_paths(paths):
    """确认种子里的每个文件路径都落在下载目录内部。

    拒绝：绝对路径、带盘符的路径、任何一层是 .. 的路径。
    """
    for raw in paths:
        text = str(raw).replace("\\", "/")

        if not text.strip():
            raise TorrentPathError("种子里有空路径")

        if text.startswith("/") or text.startswith("//"):
            raise TorrentPathError("种子包含绝对路径：%s" % text)

        # Windows 盘符，例如 C:/windows/system32
        if len(text) >= 2 and text[1] == ":":
            raise TorrentPathError("种子包含盘符路径：%s" % text)

        for part in PurePosixPath(text).parts:
            if part == "..":
                raise TorrentPathError("种子包含上跳路径：%s" % text)

    return True


def normalize_save_path(download_root, *names):
    """把下载根目录和一个名字拼成绝对路径，并确认没跑出根目录。"""
    root = Path(download_root).resolve()
    target = (root / names[0]) if names else root
    resolved = target.resolve()

    if resolved != root and root not in resolved.parents:
        raise TorrentPathError("目标路径跑出了下载目录：%s" % resolved)
    return str(resolved)


# ------------------------------------------------------------------ 状态映射

# libtorrent 的 state 名字 -> 我们任务状态机里的事件
# 只映射我们关心的几个，其余交给上层按"仍在进行中"处理
def classify_state(state_name, paused, seeds):
    """把一个 peer 状态归类成 downloading / verifying / seeding / paused。"""
    if paused:
        return "paused"
    if state_name in ("checking_files", "checking_resume_data", "allocating"):
        return "verifying"
    if state_name == "seeding":
        return "seeding"
    if state_name == "queued_for_checking":
        return "verifying"
    return "downloading"


def _state_name(status):
    name = getattr(status, "state", "")
    return getattr(name, "name", str(name))


def _info_hash_hex(status):
    hashes = getattr(status, "info_hashes", None)
    if hashes is not None:
        v1 = getattr(hashes, "v1", None)
        if v1 is not None:
            return str(v1)
    legacy = getattr(status, "info_hash", None)
    return str(legacy) if legacy is not None else ""


# ------------------------------------------------------------------ Session

class BTSession:
    """常驻的 libtorrent session + alert 泵。

    上层通过构造时传进来的回调把事件接走，这样 bt 引擎不认识数据库、
    也不认识状态机，保持和 http 引擎一样的"只干活"定位。
    """

    def __init__(self, on_progress=None, on_state=None, on_meta=None,
                 on_error=None, on_finished=None, on_timeout=None, port=6881,
                 dht=True, dht_nodes=None, upload_limit=0, connections_limit=200,
                 trackers=None, metadata_timeout=None):
        self.on_progress = on_progress or (lambda *a, **k: None)
        self.on_state = on_state or (lambda *a, **k: None)
        self.on_meta = on_meta or (lambda *a, **k: None)
        self.on_error = on_error or (lambda *a, **k: None)
        self.on_finished = on_finished or (lambda *a, **k: None)
        # 元数据超时单独一个回调：它不该走"失败→重试"的循环。
        # 等不到 peer 立刻重试也不会变好，直接终态让用户手动重试更清楚。
        self.on_timeout = on_timeout or (lambda *a, **k: None)

        self.trackers = [str(t).strip() for t in (trackers or []) if str(t).strip()]
        self.metadata_timeout = (METADATA_TIMEOUT if metadata_timeout is None
                                 else float(metadata_timeout))

        self.download_root = ""
        self._lock = threading.RLock()
        self._handles = {}        # info_hash_hex -> (task_id, handle)
        self._task_index = {}     # task_id -> info_hash_hex
        self._added_at = {}       # task_id -> monotonic 时间
        self._paused = set()      # task_id

        settings = {
            "listen_interfaces": "0.0.0.0:%d" % int(port),
            # 必须全量：metadata_received_alert、torrent_finished_alert、
            # save_resume_data_alert 分属不同类别，少开一类行为就悄悄缺失。
            # libtorrent 的 alert 本身很轻，全开没有性能问题。
            "alert_mask": lt.alert.category_t.all_categories,
            "enable_dht": bool(dht),
            "enable_lsd": bool(dht),
            "enable_upnp": False,
            "enable_natpmp": False,
            "connections_limit": int(connections_limit),
            "announce_to_all_trackers": True,
            "announce_to_all_tiers": True,
            "user_agent": "NexLoad/0.1",
        }
        if upload_limit:
            settings["upload_rate_limit"] = int(upload_limit)

        self.session = lt.session(settings)
        self.port = int(port)

        if dht:
            for node in (dht_nodes or []):
                node = str(node).strip()
                if not node or ":" not in node:
                    continue
                host, _, port_text = node.rpartition(":")
                if not port_text.isdigit():
                    continue
                try:
                    self.session.add_dht_node((host, int(port_text)))
                except Exception:
                    pass

        self._running = threading.Event()
        self._pump_thread = None

    # -------------------------------------------------------------- 生命周期

    def start(self, download_root):
        self.download_root = str(Path(download_root).resolve())
        if self._pump_thread is not None:
            return

        self._running.set()
        self._pump_thread = threading.Thread(
            target=self._pump, name="bt-alert-pump", daemon=True)
        self._pump_thread.start()

    def stop(self):
        self._running.clear()
        if self._pump_thread is not None:
            self._pump_thread.join(timeout=5)
            self._pump_thread = None

    # -------------------------------------------------------------- 添加任务

    def add_magnet(self, task_id, uri, save_path=None):
        try:
            params = lt.parse_magnet_uri(uri)
        except Exception as exc:
            raise BTError("磁力链接解析失败：%s" % exc)

        params.save_path = save_path or self.download_root
        apply_default_trackers(params, self.trackers)
        handle = self.session.add_torrent(params)

        # 注意：这里绝不能用 handle.status() 去算 info_hash。
        # magnet 在拿到元数据之前，status 里的 info_hashes 是空的/垃圾值，
        # 用它当键会让后面所有 alert 都对不上任务（表现是元数据到了却没反应）。
        info_hash = str(getattr(params.info_hashes, "v1", "") or "")
        return self._register(task_id, handle, info_hash)

    def add_torrent_file(self, task_id, data, save_path=None):
        """data 是 .torrent 文件的原始字节。"""
        try:
            info = lt.torrent_info(lt.bdecode(data))
        except Exception as exc:
            raise BTError("种子文件解析失败：%s" % exc)

        paths = self._validate_metadata(info)

        params = lt.add_torrent_params()
        params.ti = info
        params.save_path = save_path or self.download_root
        handle = self.session.add_torrent(params)
        self._register(task_id, handle, str(info.info_hash()))

        # 关键：用 .torrent 添加时元数据已经有了，libtorrent 不会发
        # metadata_received_alert，所以这里必须主动上报一次文件列表，
        # 否则上层永远拿不到「共 N 个文件」和总大小。
        try:
            self.on_meta(task_id, "files", {
                "name": info.name(),
                "total_size": int(info.total_size()),
                "files": paths,
            })
        except Exception:
            pass

        return handle

    def add_resume_data(self, task_id, blob, save_path=None):
        """用上次存下的 resume data 把任务挂回去（重启恢复用）。"""
        try:
            params = lt.read_resume_data(blob)
        except Exception as exc:
            raise BTError("续传数据解析失败：%s" % exc)

        params.save_path = save_path or self.download_root
        handle = self.session.add_torrent(params)
        return self._register(task_id, handle, str(getattr(params.info_hashes, "v1", "") or ""))

    def _validate_metadata(self, info):
        """元数据到手后立刻校验文件路径，不安全直接拒绝。"""
        try:
            storage = info.files()
            paths = [storage.file_path(i) for i in range(storage.num_files())]
        except Exception as exc:
            raise BTError("读取种子文件列表失败：%s" % exc)

        check_file_paths(paths)
        return paths

    def _register(self, task_id, handle, info_hash=""):
        key = (info_hash or "").strip().lower()
        with self._lock:
            self._handles[key] = (task_id, handle)
            self._task_index[task_id] = key
            self._added_at[task_id] = time.monotonic()
        return handle

    # -------------------------------------------------------------- 控制

    def _handle_of(self, task_id):
        with self._lock:
            key = self._task_index.get(task_id)
            entry = self._handles.get(key) if key else None
            return entry[1] if entry else None

    def pause(self, task_id):
        handle = self._handle_of(task_id)
        if handle is None:
            return False
        self._paused.add(task_id)
        handle.pause()
        return True

    def resume(self, task_id):
        handle = self._handle_of(task_id)
        if handle is None:
            return False
        self._paused.discard(task_id)
        handle.resume()
        return True

    def remove(self, task_id, delete_files=False):
        handle = self._handle_of(task_id)
        with self._lock:
            key = self._task_index.pop(task_id, None)
            self._handles.pop(key, None)
            self._added_at.pop(task_id, None)
            self._paused.discard(task_id)
        if handle is None:
            return False
        flags = lt.session.delete_files if delete_files else 0
        try:
            self.session.remove_torrent(handle, flags)
        except TypeError:
            # 2.x 里第二个参数是 flags 的枚举，某些版本只接受 int
            self.session.remove_torrent(handle, int(flags))
        return True

    def is_known(self, task_id):
        return self._handle_of(task_id) is not None

    def save_resume_data(self, task_id):
        handle = self._handle_of(task_id)
        if handle is None:
            return None
        handle.save_resume_data()
        return True

    def connect_peer(self, task_id, endpoint):
        """手动连一个 peer。测试用（不依赖 tracker / DHT）。"""
        handle = self._handle_of(task_id)
        if handle is None:
            return False
        handle.connect_peer(tuple(endpoint))
        return True

    # -------------------------------------------------------------- alert 泵

    def _pump(self):
        while self._running.is_set():
            try:
                self._tick()
            except Exception:
                # 泵不能死：一个任务的异常不该让所有 BT 任务停止更新
                pass
            time.sleep(PUMP_INTERVAL)

    def _tick(self):
        # 先处理 alert：元数据、完成、错误、resume data 都在这里
        for alert in self.session.pop_alerts():
            self._dispatch(alert)

        # 进度不依赖 state_update_alert。实测这个构建里
        # torrent_status.info_hashes 读出来是不可靠的（临时对象，值会变），
        # 拿它当键会查不到任务、进度永远是 0。直接遍历我们自己持有的 handle
        # 读状态，简单且确定。
        with self._lock:
            items = list(self._handles.items())

        for _key, (task_id, handle) in items:
            try:
                if not handle.is_valid():
                    continue
                self._on_status(task_id, handle.status())
            except Exception:
                continue

    def _dispatch(self, alert):
        kind = type(alert).__name__

        if kind == "state_update_alert":
            return          # 进度走 _tick 里的直接读取

        if kind == "metadata_received_alert":
            self._on_metadata(alert)
            return

        if kind == "torrent_finished_alert":
            task_id = self._task_id_of_handle(alert.handle)
            if task_id is not None:
                self.on_finished(task_id, self._safe_name(alert.handle))
            return

        if kind == "torrent_error_alert":
            task_id = self._task_id_of_handle(alert.handle)
            if task_id is not None:
                self.on_error(task_id, str(getattr(alert, "error", "未知错误")))
            return

        if kind == "save_resume_data_alert":
            task_id = self._task_id_of_handle(alert.handle)
            if task_id is not None:
                try:
                    self.on_meta(task_id, "resume", lt.write_resume_data_buf(alert.params))
                except Exception:
                    pass
            return

        if kind == "torrent_removed_alert":
            return

        if kind == "add_torrent_alert":
            handle = getattr(alert, "handle", None)
            if handle is not None and not handle.is_valid():
                task_id = self._task_id_of_handle(handle)
                if task_id is not None:
                    self.on_error(task_id, str(getattr(alert, "error", "添加种子失败")))

    def _task_id_of_handle(self, handle):
        if handle is None:
            return None
        try:
            task_id = self._task_id_of_handle_obj(handle.status())
            if task_id is not None:
                return task_id
        except Exception:
            pass

        # 兜底：按 handle 身份匹配。magnet 在拿到元数据之前，
        # status 里的 info_hash 不可靠，只能靠对象本身对回来。
        with self._lock:
            for _key, (task_id, stored) in self._handles.items():
                try:
                    if stored == handle:
                        return task_id
                except Exception:
                    continue
        return None

    def _safe_name(self, handle):
        try:
            return handle.status().name or ""
        except Exception:
            return ""

    def _on_metadata(self, alert):
        task_id = self._task_id_of_handle(alert.handle)
        if task_id is None:
            return

        try:
            info = alert.handle.torrent_file()
            if info is None:
                return
            paths = self._validate_metadata(info)
            total = int(info.total_size())
        except TorrentPathError as exc:
            # 路径不安全：直接把任务废掉，绝不能让它开始写磁盘
            self.on_error(task_id, str(exc))
            self.remove(task_id, delete_files=False)
            return
        except Exception:
            return

        self.on_meta(task_id, "files", {
            "name": info.name(),
            "total_size": total,
            "files": paths,
        })

    def _on_status(self, task_id, status):
        if task_id is None:
            return

        name = _state_name(status)
        paused = bool(getattr(status, "paused", False))
        phase = classify_state(name, paused, getattr(status, "num_seeds", 0))

        done = int(getattr(status, "total_done", 0) or 0)
        total = int(getattr(status, "total_wanted", 0) or 0)

        error = getattr(status, "error", None)
        if error:
            self.on_error(task_id, str(error))
            return

        # 元数据一直拿不到：给一个上限，别让用户对着 0% 干等
        if total == 0:
            added = self._added_at.get(task_id, time.monotonic())
            if time.monotonic() - added > self.metadata_timeout:
                # 必须走 remove()：它既清簿记**也**把 torrent 从 session 里摘掉。
                # 只 pop 簿记的话有两个后果：
                #   1. 种子留在 libtorrent 里变僵尸，永久占 connections_limit、
                #      一直 announce，直到进程退出；
                #   2. 上层超时回调里再调 remove() 时 _handle_of 已经查不到，
                #      session.remove_torrent 根本不执行；用户点"重试"时
                #      is_known() 为 False → 同一 info_hash 重复添加 → 报错，
                #      等于这个磁力链在本进程内被判死刑。
                self.remove(task_id, delete_files=False)
                self.on_timeout(
                    task_id,
                    "未获取到种子元数据（可能没有可用的 peer 或 tracker）")
                return

        self.on_progress(task_id, {
            "phase": phase,
            "downloaded": done,
            "total": total,
            "peers": int(getattr(status, "num_peers", 0) or 0),
            "seeds": int(getattr(status, "num_seeds", 0) or 0),
            "download_rate": int(getattr(status, "download_rate", 0) or 0),
            "upload_rate": int(getattr(status, "upload_rate", 0) or 0),
            "name": getattr(status, "name", "") or "",
        })

    def _task_id_of_handle_obj(self, status):
        info_hash = _info_hash_hex(status).lower()
        if not info_hash:
            return None
        with self._lock:
            entry = self._handles.get(info_hash)
        return entry[0] if entry else None

    # -------------------------------------------------------------- 诊断

    def stats(self):
        with self._lock:
            return {
                "port": self.port,
                "torrents": len(self._handles),
                "trackers": len(self.trackers),
            }

    def total_upload_rate(self):
        """所有种子当前上传速率之和（B/s）。"""
        with self._lock:
            items = list(self._handles.values())

        total = 0
        for _task_id, handle in items:
            try:
                total += int(getattr(handle.status(), "upload_rate", 0) or 0)
            except Exception:
                continue
        return total

    def total_peers(self):
        with self._lock:
            items = list(self._handles.values())

        peers = 0
        for _task_id, handle in items:
            try:
                peers += int(getattr(handle.status(), "num_peers", 0) or 0)
            except Exception:
                continue
        return peers
