"""任务管理器：状态变更的唯一入口 + 下载任务的生命周期。

三条硬规矩：
1. 只有 transition() 能改 status，它查状态机表，非法转移直接抛异常。
2. 一个任务同时只有一个执行者（HTTP 是线程，BT 是 session 里的一个 handle）。
3. 暂停/取消不强杀：HTTP 置 cancel_event 让引擎自己退出，BT 调 handle.pause()。

两类引擎的差别（这是 BT 带来的）：
- pull（HTTP/FTP/SFTP）：我们起线程去"拉"，函数返回即结束
- push（BT）：libtorrent 自己跑，我们只接收 alert 里的状态
所以 running_counts() 分开统计，调度器也按协议分组算并发槽。
"""

import os
import shutil
import threading
from datetime import datetime, timedelta, timezone

from app.core import mailer, registry, states
from app.core.settings_store import get as get_setting
from app.core.settings_store import get_bool, get_int, get_list
from app.db import repository as repo
from app.engines import bili as bili_engine
from app.engines import bt as bt_engine
from app.engines import http as engine

# 进度落库的节流间隔（秒）。界面靠 registry 的实时值，DB 只做低频持久化。
DB_WRITE_INTERVAL = 2.0

# 哪些协议走"我们拉"，哪些走"libtorrent 推"
PULL_PROTOCOLS = ("http", "https", "ftp", "sftp", "bili")
PUSH_PROTOCOLS = ("bt", "magnet")

# 引擎的 stage 标签 → registry 里的阶段名。中文标签是给事件日志看的，
# 阶段名是给前端看的，两者不要混用。
BILI_STAGES = {"合并": "merging"}


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TaskManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._threads = {}        # task_id -> Thread（pull 引擎）
        self._cancel = {}         # task_id -> threading.Event
        self._bt_running = set()  # 正在由 BTSession 管的任务
        self._bili_work = {}      # task_id -> B 站引擎的临时工作目录
        self._last_db_write = {}  # task_id -> monotonic 时间
        self._last_bt_stats = {}  # task_id -> (peers, seeds)
        self._scheduler = None
        self._bt = None           # BTSession，懒加载

    # ---------------------------------------------------------------- 基础

    def attach_scheduler(self, scheduler):
        self._scheduler = scheduler

    def running_count(self):
        with self._lock:
            return len(self._threads) + len(self._bt_running)

    def running_counts(self):
        """按引擎类型分别统计，调度器用它算各自的并发槽。

        网盘任务必须单独算：它和普通 HTTP 共用 "pull" 槽的话，
        一个慢吞吞的网盘任务会占掉 HTTP 的位置，反之亦然。
        """
        with self._lock:
            cloud = 0
            pull = 0
            for task_id in self._threads:
                task = repo.get_task(task_id)
                if task is not None and task.cloud_account_id:
                    cloud += 1
                else:
                    pull += 1
            return {"pull": pull, "push": len(self._bt_running), "cloud": cloud}

    def is_running(self, task_id):
        with self._lock:
            return task_id in self._threads or task_id in self._bt_running

    def transition(self, task_id, event, **extra):
        """全项目唯一能改 status 的地方。"""
        with self._lock:
            task = repo.get_task(task_id)
            if task is None:
                raise LookupError("任务 %s 不存在" % task_id)

            new_status = states.next_status(task.status, event)
            fields = {"status": new_status}

            if event == "start":
                fields["started_at"] = utcnow()
            if event in ("finish", "fail", "cancel"):
                fields["completed_at"] = utcnow()
            fields.update(extra)

            repo.update_task(task_id, **fields)
            repo.log_event(task_id, "%s -> %s" % (task.status, new_status))
            # 总览接口有 1 秒缓存，任务状态变了要立刻作废，
            # 否则刚点"暂停"，仪表盘上的计数还会慢半拍。
            from app.api import overview as overview_api
            overview_api.reset_overview_cache()
            return new_status

    # ---------------------------------------------------------------- 创建

    def create(self, url, threads=None, priority=50, save_dir=None,
               insecure=False, max_retries=None, protocol=None,
               magnet="", torrent_blob=None, name="", total_size=0,
               file_count=0, info_hash=""):
        threads = int(threads or get_int("threads", 8))
        save_dir = save_dir or get_setting("download_dir")
        max_retries = get_int("retries", 3) if max_retries is None else int(max_retries)

        if protocol is None:
            protocol = "bt" if url.lower().startswith("magnet:") else "http"

        task_id = repo.create_task(
            source_url=url,
            save_dir=save_dir,
            priority=int(priority),
            threads=threads,
            insecure=bool(insecure),
            max_retries=max_retries,
            protocol=protocol,
            magnet=magnet or (url if url.lower().startswith("magnet:") else ""),
            torrent_blob=torrent_blob,
            name=name,
            info_hash=info_hash,
        )
        if total_size or file_count:
            repo.update_task(task_id, total_size=int(total_size),
                             file_count=int(file_count))
        repo.log_event(task_id, "已创建（%s），等待调度" % protocol)
        self.kick()
        return task_id

    # ---------------------------------------------------------------- BT session

    def bt(self):
        """懒加载常驻 BTSession。只有真的用到 BT 时才创建。"""
        with self._lock:
            if self._bt is not None:
                return self._bt

            self._bt = bt_engine.BTSession(
                on_progress=self._bt_progress,
                on_meta=self._bt_meta,
                on_error=self._bt_error,
                on_finished=self._bt_finished,
                on_timeout=self._bt_timeout,
                port=get_int("bt_port", 6881),
                dht=get_bool("bt_dht", True),
                # 留空则用 libtorrent 内置引导节点
                dht_nodes=[n for n in get_list("bt_dht_nodes") if ":" in str(n)],
                upload_limit=get_int("bt_upload_limit_kb", 512) * 1024,
                connections_limit=get_int("bt_connections_limit", 200),
                trackers=get_list("bt_trackers"),
                metadata_timeout=get_int("bt_metadata_timeout", 600),
            )
            self._bt.start(get_setting("download_dir"))
            return self._bt

    def stop_bt(self):
        with self._lock:
            session = self._bt
            self._bt = None
            self._bt_running.clear()
        if session is not None:
            session.stop()

    def upload_rate(self):
        """全局上传速率（B/s）。只有 BT 会上传，HTTP 下载不上传。"""
        with self._lock:
            session = self._bt
        if session is None:
            return 0
        try:
            return session.total_upload_rate()
        except Exception:
            return 0

    # ---------------------------------------------------------------- 启动

    def start(self, task_id):
        """由调度器调用。返回是否真的启动了。"""
        with self._lock:
            if task_id in self._threads or task_id in self._bt_running:
                return False

            task = repo.get_task(task_id)
            if task is None or task.status != states.Status.QUEUED.value:
                return False

            if (task.protocol or "http") in PUSH_PROTOCOLS:
                return self._start_bt(task_id, task)

            self.transition(task_id, "start")

            cancel_event = threading.Event()
            thread = threading.Thread(
                target=self._run,
                args=(task_id, cancel_event),
                name="download-%s" % task_id,
                daemon=True,
            )
            self._cancel[task_id] = cancel_event
            self._threads[task_id] = thread
            thread.start()
            return True

    # ---------------------------------------------------------------- BT 启动

    def _start_bt(self, task_id, task):
        download_root = task.save_dir or get_setting("download_dir")
        os.makedirs(download_root, exist_ok=True)

        session = self.bt()

        # 暂停过的任务是"留在 session 里但被 pause 了"，直接恢复句柄即可。
        # 重新 add 会因为 duplicate torrent 失败，而且会触发一次全量校验。
        if session.is_known(task_id):
            session.resume(task_id)
            with self._lock:
                self._bt_running.add(task_id)
            self._safe_transition(task_id, "start")
            repo.log_event(task_id, "BT 任务已恢复")
            return True

        blob, resume = repo.get_blobs(task_id)

        try:
            if resume:
                session.add_resume_data(task_id, resume, download_root)
            elif blob:
                session.add_torrent_file(task_id, blob, download_root)
            elif task.magnet:
                session.add_magnet(task_id, task.magnet, download_root)
            else:
                raise bt_engine.BTError("任务没有种子内容（既无 .torrent 也无磁力链接）")
        except bt_engine.BTError as exc:
            repo.log_event(task_id, str(exc), "error")
            self._fail_now(task_id, str(exc))
            return False
        except Exception as exc:
            repo.log_event(task_id, "BT 启动失败：%s" % exc, "error")
            self._fail_now(task_id, "BT 启动失败：%s" % exc)
            return False

        with self._lock:
            self._bt_running.add(task_id)

        try:
            self.transition(task_id, "start")
        except states.InvalidTransition:
            pass
        repo.log_event(task_id, "已交给 BT 引擎")
        return True

    # ---------------------------------------------------------------- BT 回调

    def _safe_transition(self, task_id, event, **extra):
        try:
            return self.transition(task_id, event, **extra)
        except (states.InvalidTransition, LookupError):
            return None

    def _fail_now(self, task_id, message):
        """绕过重试，直接把任务判失败。用于种子本身有问题的情况。

        状态机现在有 (queued, fail) 这条转移，不用再"先伪造一次 start 再 fail"。
        伪造会往事件日志里塞假的 queued→downloading 和假的 started_at，
        排查时非常误导（看起来像任务真的跑过）。
        """
        self._safe_transition(task_id, "fail", error=message[:1000])
        with self._lock:
            self._bt_running.discard(task_id)
        if self._scheduler is not None:
            self._scheduler.kick()

    def _bt_progress(self, task_id, info):
        """alert 泵每 200ms 会调好几次，所以这里必须轻。"""
        if not self.is_running(task_id):
            return

        phase = info.get("phase")
        downloaded = int(info.get("downloaded") or 0)
        total = int(info.get("total") or 0)

        registry.update(task_id, downloaded, total)

        seed_after = get_bool("bt_seed_after_finish", False)

        if phase == "seeding":
            if seed_after:
                self._safe_transition(task_id, "start_seeding")
            else:
                # 不做种：下完就收工，把 torrent 从 session 里摘掉停止上传
                self._finish_bt(task_id)
            return

        if phase == "verifying":
            self._safe_transition(task_id, "checking")
        elif phase == "downloading":
            self._safe_transition(task_id, "transferring")

        import time
        now = time.monotonic()
        last = self._last_db_write.get(task_id, 0.0)

        # peer / 种子数变化时立刻落库：本地快速下载可能不到 2 秒就完成，
        # 只靠节流写库的话界面永远看不到 peer 数（BT 里这是最关键的诊断信息）。
        stats_changed = self._last_bt_stats.get(task_id) != (
            info.get("peers", 0), info.get("seeds", 0))

        if stats_changed or now - last >= DB_WRITE_INTERVAL:
            self._last_db_write[task_id] = now
            self._last_bt_stats[task_id] = (info.get("peers", 0), info.get("seeds", 0))
            repo.update_task(task_id, downloaded=downloaded)
            repo.set_bt_stats(
                task_id,
                peers=info.get("peers"),
                seeds=info.get("seeds"),
                uploaded=info.get("uploaded", 0),
            )

    def _bt_meta(self, task_id, kind, payload):
        if kind == "files":
            files = payload.get("files") or []
            count = repo.replace_task_files(
                task_id, payload.get("name", ""),
                int(payload.get("total_size") or 0), files)
            repo.update_task(
                task_id,
                save_path="",
                file_count=count,
            )
            repo.log_event(task_id, "种子元数据到达：%s，共 %d 个文件"
                           % (payload.get("name", ""), count))
            return

        if kind == "resume":
            repo.save_resume_blob(task_id, payload)

    def _bt_error(self, task_id, message):
        """BT 失败的处理。

        不走通用的 _on_failure：那条路在"当前状态不接受 fail 事件"时会直接
        返回、不计数，BT 这边（错误常常在 queued/downloading 之间来回跳）
        就会陷入无限重试。这里自己确定地数次数。
        """
        repo.log_event(task_id, "BT 错误：%s" % message, "error")
        with self._lock:
            self._bt_running.discard(task_id)

        task = repo.get_task(task_id)
        if task is None or task.status in (states.Status.PAUSED.value,
                                           states.Status.CANCELLED.value):
            return

        retried = task.retry_count or 0
        budget = task.max_retries or 0

        try:
            self.bt().remove(task_id, delete_files=False)
        except Exception:
            pass

        if retried >= budget:
            if task.status != states.Status.FAILED.value:
                self._safe_transition(task_id, "fail", error=str(message)[:1000])
            repo.log_event(task_id, "重试次数用尽，BT 任务失败", "error")
        else:
            repo.update_task(task_id, retry_count=retried + 1,
                             error=str(message)[:1000])
            self._safe_transition(task_id, "fail", error=str(message)[:1000])
            self._safe_transition(task_id, "resume")
            repo.log_event(task_id, "第 %d/%d 次失败，重新排队"
                           % (retried + 1, budget), "warn")

        if self._scheduler is not None:
            self._scheduler.kick()

    def _bt_timeout(self, task_id, message):
        """元数据超时：直接判失败，不自动重试。"""
        repo.log_event(task_id, message, "error")
        with self._lock:
            self._bt_running.discard(task_id)

        task = repo.get_task(task_id)
        if task is None or task.status in (states.Status.PAUSED.value,
                                           states.Status.CANCELLED.value):
            return

        try:
            self.bt().remove(task_id, delete_files=False)
        except Exception:
            pass

        if task.status == states.Status.QUEUED.value:
            self._safe_transition(task_id, "start")

        self._safe_transition(
            task_id, "fail",
            error="%s。可以先检查这个种子有没有资源，再点「重试」。" % message)

        if self._scheduler is not None:
            self._scheduler.kick()

    def _bt_finished(self, task_id, name):
        self._finish_bt(task_id)

    def _finish_bt(self, task_id):
        with self._lock:
            was_running = task_id in self._bt_running
            self._bt_running.discard(task_id)

        if not was_running:
            return

        task = repo.get_task(task_id)
        if task is None:
            return

        # 从 seeding 回到 downloading 再 finish，因为状态机里 seeding 是终态方向
        if task.status == states.Status.SEEDING.value:
            self._safe_transition(task_id, "transferring")

        if task.status == states.Status.QUEUED.value:
            self._safe_transition(task_id, "start")

        self._safe_transition(task_id, "finish")
        repo.update_task(task_id, downloaded=task.total_size or task.downloaded)

        # 不做种：把种子从 session 摘掉，停止继续上传（文件保留）
        try:
            self.bt().remove(task_id, delete_files=False)
        except Exception:
            pass

        repo.log_event(task_id, "BT 下载完成")

        try:
            task = repo.get_task(task_id)
            if task is not None:
                mailer.notifier.task_finished(
                    task.name, True, size=task.total_size or task.downloaded,
                    path=task.save_path or "")
        except Exception:
            pass
        if self._scheduler is not None:
            self._scheduler.kick()

    def _run(self, task_id, cancel_event):
        task = repo.get_task(task_id)
        if task is None:
            with self._lock:
                self._threads.pop(task_id, None)
                self._cancel.pop(task_id, None)
            return

        try:
            if (task.protocol or "").lower() == "bili":
                result = self._download_bili(task, cancel_event)
            elif task.remote_server_id:
                result = self._download_remote(task, cancel_event)
            elif task.cloud_account_id:
                result = self._download_cloud(task, cancel_event)
            else:
                result = engine.download_file(
                    task.source_url,
                    dest_dir=task.save_dir or get_setting("download_dir"),
                    threads=task.threads,
                    block_mb=get_int("block_mb", 8),
                    retries=get_int("retries", 3),
                    insecure=bool(task.insecure),
                    mirrors=get_list("mirrors"),
                    on_progress=lambda done, total: self._on_progress(task_id, done, total),
                    on_source=lambda src: self._on_source(task_id, src),
                    on_target=lambda path: self._on_target(task_id, path),
                    log=lambda msg: repo.log_event(task_id, msg),
                    cancel_event=cancel_event,
                )
        except engine.DownloadCancelled:
            repo.log_event(task_id, "已中断，进度已保留（可续传）", "warn")
        except Exception as exc:
            self._on_failure(task_id, exc)
        else:
            self._on_success(task_id, result)
        finally:
            with self._lock:
                self._threads.pop(task_id, None)
                self._cancel.pop(task_id, None)
                self._last_db_write.pop(task_id, None)
            if self._scheduler is not None:
                self._scheduler.kick()

    def _download_remote(self, task, cancel_event):
        """FTP / SFTP 任务。

        和 HTTP 引擎的区别：这边是**单连接顺序下载**，没有分块和多线程
        （FTP/SFTP 每次开数据连接都有成本，并行反而更慢，还容易被服务器限制）。
        续传靠 `.part` 文件：下次启动时按已有大小接着下。
        """
        import os
        from pathlib import Path

        from app.remote import RemoteError
        from app.remote import get as get_remote
        from app.remote.base import as_server, safe_name

        task_id = task.id
        row = repo.get_remote_server(task.remote_server_id)
        if row is None:
            raise engine.DownloadError("FTP/SFTP 服务器已被删除，无法下载")

        module = get_remote(row.protocol)
        server = as_server(row)

        name = safe_name(task.name or task.remote_path.rsplit("/", 1)[-1])
        dest_dir = Path(task.save_dir or get_setting("download_dir")).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        final = dest_dir / name
        part = final.with_name(final.name + ".part")

        # 提前把目标路径落库（对齐 HTTP 引擎的 on_target 提前回调）。
        # 不写的话，任务还在下载时被删除，save_path 是空的 ——
        # 清理逻辑连 <目标>.part 都找不到，半截文件永久留在磁盘上。
        repo.update_task(task_id, save_path=str(final))

        repo.log_event(task_id, "连接 %s（%s:%d）…"
                       % (row.protocol.upper(), row.host, int(row.port or 0)))

        def on_progress(done, total):
            self._on_progress(task_id, done, total)

        try:
            result = module.download(server, task.remote_path, str(part),
                                     on_progress=on_progress,
                                     cancel_event=cancel_event)
        except RemoteError as exc:
            raise engine.DownloadError("下载失败：%s" % exc)

        # 下载完成后改名。中途失败就留着 .part，下次续传
        try:
            os.replace(part, final)
        except OSError as exc:
            raise engine.DownloadError("改名失败：%s" % exc)

        return {
            "path": str(final),
            "bytes": int(result.get("downloaded") or 0),
            "files": [{"rel_path": name, "size": int(result.get("downloaded") or 0)}],
        }

    def _download_cloud(self, task, cancel_event):
        """网盘任务：先把 file_id 解析成直链，再交给同一个下载引擎。

        刻意不把直链写进数据库 —— 它几小时就失效，存下来只会让任务
        在几小时后变成"永远失败"。库里存的是 file_id，每次下载前重新解析。
        """
        from app.cloud import call_with
        from app.cloud import get as get_provider
        from app.cloud.base import CloudError

        task_id = task.id
        account = repo.get_cloud_account(task.cloud_account_id)
        if account is None:
            raise engine.DownloadError("网盘账号已被删除，无法解析直链")

        module = get_provider(account.provider)

        repo.log_event(task_id, "解析直链（%s）…" % module.LABEL)
        try:
            # call_with 会把刷新过的 refresh_token 写回库（百度的一次性令牌）
            link = call_with(account, lambda cred: module.resolve(cred, task.cloud_file_id))
        except CloudError as exc:
            raise engine.DownloadError("网盘解析失败：%s" % exc)

        def refresh():
            """直链过期时由引擎回调。返回新直链，失败返回空串。"""
            repo.log_event(task_id, "直链已过期，正在重新解析…", "warn")
            try:
                fresh = repo.get_cloud_account(task.cloud_account_id) or account
                return call_with(
                    fresh,
                    lambda cred: module.resolve(cred, task.cloud_file_id).get("url", ""))
            except CloudError as exc:
                repo.log_event(task_id, "重新解析失败：%s" % exc, "warn")
                return ""

        if link.get("size"):
            repo.update_task(task_id, total_size=int(link["size"]))

        return engine.download_file(
            link["url"],
            dest_dir=task.save_dir or get_setting("download_dir"),
            threads=task.threads,
            block_mb=get_int("block_mb", 8),
            retries=get_int("retries", 3),
            # 网盘直链对 UA/Referer 有硬要求，少了就 403
            headers=link.get("headers"),
            refresh_url=refresh if task.cloud_file_id else None,
            on_progress=lambda done, total: self._on_progress(task_id, done, total),
            # 不传 on_source：那会把直链写进 fetch_url，而直链几小时就失效了
            on_target=lambda path: self._on_target(task_id, path),
            log=lambda msg: repo.log_event(task_id, msg),
            cancel_event=cancel_event,
        )

    def _download_bili(self, task, cancel_event):
        """B 站任务：解析 → 两条流 → 合并。

        和 HTTP 任务的差别只在"一条链"变成"三段"：
        解析要 WBI 签名，两条流复用同一个 http 引擎下载，最后
        ffmpeg -c copy 换容器。进度是 bili 引擎汇总的一条累积曲线。

        这里刻意不自己拼进度条：引擎已经把"视频 + 音频"的字节数
        加好了，任务层只负责落库和阶段名，避免两处各算一套。
        """
        task_id = task.id
        dest_dir = task.save_dir or get_setting("download_dir")

        # 没 ffmpeg 就别先下那 20MB：合并是硬依赖，失败原因要在动手前说清
        ffmpeg = bili_engine.find_ffmpeg()
        if ffmpeg is None:
            raise engine.DownloadError(
                "没找到 ffmpeg：B 站的音频和视频是两条独立的流，必须合并。"
                "Docker 镜像已内置；本机请把 ffmpeg 放进 PATH 或项目 .tools/ 目录。")

        cookie = get_setting("bili_cookie", "") or ""
        # 0 = 自动：引擎按"有没有登录"决定要 480P 还是最高档
        qn = get_int("bili_qn", 0) or None
        registry.set_stage(task_id, "probing")
        repo.log_event(task_id, "解析 B 站视频信息…")

        try:
            info = bili_engine.probe(task.source_url, qn=qn, cookie=cookie)
        except bili_engine.BiliError as exc:
            raise engine.DownloadError("B 站解析失败：%s" % exc)

        name = bili_engine.safe_name(info.get("title") or task.name)
        if int(info.get("page_count") or 1) > 1:
            name = "%s-P%d" % (name, int(info.get("page") or 1))

        repo.update_task(task_id, name=name[:255], source_name="bilibili")
        repo.log_event(
            task_id,
            "将要下载：%s（%s %s%s）" % (
                info.get("title") or name,
                info.get("quality_name") or "",
                info.get("codec") or "",
                # 未登录最高 480P，明说，免得用户以为代码选错档
                "，未登录已降到 480P" if info.get("quality_capped") else "",
            ),
        )

        def on_stage(label):
            registry.set_stage(task_id, BILI_STAGES.get(label, "downloading"))
            repo.log_event(task_id, "阶段：%s" % label)

        def on_workdir(path):
            with self._lock:
                self._bili_work[task_id] = path

        def on_target(path):
            repo.update_task(task_id, save_path=path)

        try:
            result = bili_engine.download(
                info,
                dest_dir,
                on_progress=lambda done, total: self._on_progress(
                    task_id, done, total),
                on_stage=on_stage,
                log=lambda message: repo.log_event(task_id, message),
                cancel_event=cancel_event,
                ffmpeg=ffmpeg,
                threads=task.threads,
                on_workdir=on_workdir,
                on_target=on_target,
            )
        except engine.DownloadCancelled:
            # pause / cancel 的正常路径，交给 _run 统一记日志
            raise
        except bili_engine.BiliError as exc:
            raise engine.DownloadError("B 站下载失败：%s" % exc)

        if not result.get("ok"):
            # 引擎在 ffmpeg 缺失时会把两条流留下并返回手动命令
            raise engine.DownloadError(
                "两条流已下好，但 ffmpeg 没找到，未合并。手动合并：%s"
                % result.get("command", ""))

        # 成功时引擎已经删掉了工作目录，簿记也一起清掉
        with self._lock:
            self._bili_work.pop(task_id, None)

        path = result.get("path") or ""
        size = int(result.get("bytes") or 0)
        return {
            "path": path,
            "bytes": size,
            "files": [{"rel_path": os.path.basename(path), "size": size}],
        }

    # ---------------------------------------------------------------- 回调

    def _on_source(self, task_id, src):
        """选定源之后立刻落库，界面马上就能看到"实际从哪下"和真实大小。"""
        info = src.get("info") or {}
        repo.update_task(
            task_id,
            source_name=src.get("name", ""),
            fetch_url=src.get("url", ""),
            total_size=int(info.get("total") or 0),
            etag=(info.get("etag") or "")[:255],
            last_modified=(info.get("last_modified") or "")[:255],
        )

    def _on_target(self, task_id, path):
        """引擎一确定落盘路径就记下来。

        取消任务时要靠 save_path 找到该删的分片；只在 _on_success 里写
        是不够的（那时已经下完了，也不存在"取消"）。
        """
        repo.update_task(task_id, save_path=path)

    def _on_progress(self, task_id, done, total):
        registry.update(task_id, done, total)

        # 低频落库，避免 SQLite 被进度写打爆
        import time
        now = time.monotonic()
        last = self._last_db_write.get(task_id, 0.0)
        if now - last >= DB_WRITE_INTERVAL:
            self._last_db_write[task_id] = now
            repo.update_task(task_id, downloaded=int(done), total_size=int(total))

    def _on_success(self, task_id, result):
        repo.update_task(
            task_id,
            save_path=result.get("path", ""),
            downloaded=int(result.get("bytes", 0)),
            total_size=int(result.get("bytes", 0)),
            error="",
            retry_count=0,
        )
        try:
            self.transition(task_id, "finish")
        except (states.InvalidTransition, LookupError):
            # 任务在这期间被删了，或者状态被别的操作改了，都不该让线程崩掉
            pass
        repo.log_event(task_id, "下载完成：%s" % result.get("path", ""))

        # 邮件提醒：失败也不影响任务
        try:
            task = repo.get_task(task_id)
            if task is not None:
                elapsed = 0
                if task.created_at and task.completed_at:
                    elapsed = (task.completed_at - task.created_at).total_seconds()
                mailer.notifier.task_finished(
                    task.name, True, size=result.get("bytes", 0),
                    path=result.get("path", ""), elapsed=elapsed)
        except Exception:
            pass

    def _on_failure(self, task_id, exc):
        task = repo.get_task(task_id)
        if task is None:
            return

        # 用户已经暂停/取消了，失败不应该覆盖状态
        if task.status in (states.Status.PAUSED.value, states.Status.CANCELLED.value):
            return

        retried = task.retry_count or 0
        budget = task.max_retries or 0

        try:
            self.transition(task_id, "fail", error=str(exc)[:1000])
        except states.InvalidTransition:
            return

        if retried < budget:
            repo.update_task(task_id, retry_count=retried + 1)
            repo.log_event(
                task_id,
                "第 %d/%d 次失败：%s —— 重新排队" % (retried + 1, budget, exc),
                "warn",
            )
            try:
                self.transition(task_id, "resume")
            except states.InvalidTransition:
                pass
            # 重排队后要立刻唤醒调度器，否则任务会一直躺在 queued 里，
            # 只能等下一轮 2 秒心跳 —— 心跳停了（比如测试）就永远不动。
            if self._scheduler is not None:
                self._scheduler.kick()
        else:
            repo.log_event(task_id, "重试次数用尽，任务失败：%s" % exc, "error")
            try:
                failed_task = repo.get_task(task_id)
                if failed_task is not None:
                    mailer.notifier.task_finished(
                        failed_task.name, False, error=str(exc))
            except Exception:
                pass
            if self._scheduler is not None:
                self._scheduler.kick()

    # ---------------------------------------------------------------- 操作

    def pause(self, task_id):
        task = repo.get_task(task_id)
        if task is None:
            raise LookupError("任务 %s 不存在" % task_id)

        if (task.protocol or "http") in PUSH_PROTOCOLS:
            try:
                self.bt().pause(task_id)
            except Exception:
                pass
            with self._lock:
                # 暂停立刻释放并发槽，后面的任务马上能上
                self._bt_running.discard(task_id)
            status = self.transition(task_id, "pause")
            self._flush_progress(task_id)
            if self._scheduler is not None:
                self._scheduler.kick()
            return status

        with self._lock:
            event = self._cancel.get(task_id)
        if event is not None:
            event.set()
        with self._lock:
            status = self.transition(task_id, "pause")
        self._flush_progress(task_id)
        return status

    def cancel(self, task_id):
        task = repo.get_task(task_id)
        if task is None:
            raise LookupError("任务 %s 不存在" % task_id)

        if (task.protocol or "http") in PUSH_PROTOCOLS:
            try:
                # delete_files=True：取消就是不要了，种子数据一起清掉。
                # 注意失败/超时那两条路径仍然保留数据（可以重试续传），
                # 只有用户主动取消才删。
                self.bt().remove(task_id, delete_files=True)
            except Exception:
                pass
            with self._lock:
                self._bt_running.discard(task_id)
            status = self.transition(task_id, "cancel")
            self._flush_progress(task_id)
            if self._scheduler is not None:
                self._scheduler.kick()
            return status

        with self._lock:
            event = self._cancel.get(task_id)
        if event is not None:
            event.set()
        with self._lock:
            status = self.transition(task_id, "cancel")
        self._flush_progress(task_id)

        # 引擎线程收到 cancel_event 后会自己退出；等它退干净再删文件，
        # 否则它可能正在往分片里写，删了又被创建出来。
        self._join_pull(task_id, timeout=5.0)
        self._cleanup_artifacts(task_id, task)
        return status

    def _join_pull(self, task_id, timeout=3.0):
        with self._lock:
            thread = self._threads.get(task_id)
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    def _cleanup_artifacts(self, task_id, task, remove_final=False):
        """删掉一个任务留下的未完成产物。取消和删除都走这里。

        产物有四类，原来只清后两类的一半：
        - 新布局的分片工作目录 downloads/.cache/<文件名-哈希>/
        - 旧布局躺在下载目录里的分片和 meta（升级前开始的任务）
        - 合并中途崩溃留下的 <目标>.merging
        - FTP/SFTP 写到一半的 <目标>.part

        remove_final=True 时连成品一起删（用户勾了"同时删除文件"）。

        路径不可信时宁可什么都不删：必须落在下载根目录之内。
        """
        target = (task.save_path or "").strip()

        removed = 0

        # B 站任务的临时流在 .bili/<标题>/ 里，和成品 mp4 是两条路径。
        # 这里必须在 target 判断之前清：取消时成品路径可能还没写进库
        # （要等下完两条流、合并前才会确定），等下去就永远清不掉。
        if (task.protocol or "").lower() == "bili":
            with self._lock:
                work = self._bili_work.pop(task_id, None)
            if work:
                root_dir = os.path.abspath(get_setting("download_dir"))
                work_abs = os.path.abspath(work)
                if work_abs.startswith(root_dir + os.sep) and os.path.isdir(work_abs):
                    shutil.rmtree(work_abs, ignore_errors=True)
                    removed += 1
                    # 空的 .bili 父目录也收掉，免得下载目录里常驻一个空文件夹
                    try:
                        os.rmdir(os.path.dirname(work_abs))
                    except OSError:
                        pass
                    repo.log_event(task_id, "已清理 B 站临时流文件")

        if not target:
            return removed

        root = os.path.abspath(get_setting("download_dir"))
        absolute = os.path.abspath(target)
        if absolute != root and not absolute.startswith(root + os.sep):
            repo.log_event(task_id, "清理：目标路径不在下载目录内，跳过", "warn")
            return removed

        removed += engine.cleanup_work(absolute)
        removed += engine.cleanup_partials(absolute)

        if remove_final:
            for candidate in (absolute, absolute + ".part"):
                try:
                    os.remove(candidate)
                    removed += 1
                except OSError:
                    pass

        if removed:
            repo.log_event(task_id, "已清理未完成的临时文件（%d 个）" % removed)
        return removed

    def _flush_progress(self, task_id):
        """把内存里最新的进度写进库。

        暂停/取消时引擎线程还没退，实时值只在 registry 里；
        不写这一次，界面上的进度会掉回上一次落库的旧值。
        """
        live = registry.get(task_id)
        if live:
            repo.update_task(task_id, downloaded=int(live["done"]))

    def resume(self, task_id):
        new_status = self.transition(task_id, "resume")
        repo.log_event(task_id, "已重新排队")
        self.kick()
        return new_status

    def retry(self, task_id):
        repo.update_task(task_id, retry_count=0, error="")
        return self.resume(task_id)

    def delete(self, task_id, delete_files=False):
        task = repo.get_task(task_id)
        if task is None:
            raise LookupError("任务 %s 不存在" % task_id)

        if (task.protocol or "http") in PUSH_PROTOCOLS:
            try:
                self.bt().remove(task_id, delete_files=delete_files)
            except Exception:
                pass
            with self._lock:
                self._bt_running.discard(task_id)
        else:
            with self._lock:
                event = self._cancel.get(task_id)
            if event is not None:
                event.set()
            # 先等下载线程退出再删文件：Windows 上删除正在写的文件会失败，
            # 而且线程事后还会往已删的任务上写日志，产生孤儿事件。
            # cancel() 一直有这个 join，delete() 之前漏了。
            self._join_pull(task_id, timeout=5.0)

        # 清理必须在删库之前做：save_path 还在 task 对象上
        self._cleanup_artifacts(task_id, task, remove_final=delete_files)

        repo.delete_task(task_id)
        registry.drop(task_id)

    def kick(self):
        if self._scheduler is not None:
            self._scheduler.kick()

    def reset_runtime_state(self):
        """清掉"运行中任务"的簿记。

        只给测试用：manager 是进程级单例，而每个测试的临时库里任务 id 都从 1
        重新开始。上一个测试留下的 `_threads` 条目会让新任务被误判成"已在运行"，
        于是永远停在 queued（真踩过：单独跑没问题，全量跑就超时）。
        """
        with self._lock:
            self._threads.clear()
            self._cancel.clear()
            self._last_db_write.clear()
            self._bt_running.clear()
            self._bili_work.clear()

    # ---------------------------------------------------------------- 恢复

    def recover(self):
        """启动时把上次没跑完的任务重新排队。

        downloading/verifying/seeding 都是"进程被杀时正在忙"的状态，
        库里不可能还有真实线程在跑，所以一律回到 queued。
        """
        recovered = 0
        for task in repo.list_tasks(status=["downloading", "verifying", "seeding"]):
            try:
                self.transition(task.id, "recover")
                repo.log_event(task.id, "启动恢复：重新排入队列")
                recovered += 1
            except states.InvalidTransition:
                continue
        if recovered:
            self.kick()
        return recovered


manager = TaskManager()
