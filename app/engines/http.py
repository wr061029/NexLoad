"""HTTP 下载引擎：探测 -> 规划 -> 分块/单流 -> 合并 -> 校验。

这一层不关心"任务""数据库""界面"，只负责一件事：
    把一个 URL 变成一个内容正确的本地文件，并且中断后能接着下。

对外接口：
    probe(url)                       探测：状态码 / 总大小 / 是否支持 Range / ETag
    pick_source(url)                 逐个试候选源，返回第一个能用的
    download_file(url, dest_dir)     完整下载，返回结果 dict
    plan_block_size(total, threads)  算出块大小
    make_blocks(total, block)        切出 [(start, end), ...]

命令行：
    python -m app.engines.http <url> [-o DIR] [-t 8] [--json]
"""

import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urlparse

import requests

from app.common.paths import free_space, hms, human, safe_filename
from app.config import settings
from app.engines import source

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) NexLoad/0.1")

# 分片和续传元数据放在这里，不跟成品混在一层。
# 放在下载目录内部的子目录（而不是 data/）：同一个卷，合并时只需复制+删除，
# 跨卷会变成两倍 IO 加两份空间占用。
CACHE_DIRNAME = ".cache"

MIN_BLOCK = 1024 * 1024          # 块最小 1MB，避免切出一堆碎片
MAX_BLOCKS = 64                  # 块数上限：请求太密会被镜像限流
READ_CHUNK = 256 * 1024          # 每次读 256KB
PROGRESS_INTERVAL = 0.2          # 进度回调最短间隔（秒）
META_VERSION = 1

_insecure_silenced = False


class DownloadError(Exception):
    """下载失败。调用方捕获它来判断是否需要重试。"""


class DownloadCancelled(DownloadError):
    """被用户暂停或取消。已完成的块会保留，可以接着续。"""


class _LinkExpired(Exception):
    """内部信号：直链过期了（网盘常见），需要换一条新链接再试。

    它不是用户可见的错误 —— 能刷新就继续下，刷新不了才会变成 DownloadError。
    """

    def __init__(self, status):
        super().__init__("直链已失效（HTTP %d）" % status)
        self.status = status


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("已取消")


# ------------------------------------------------------------------ 基础请求

def _headers(rng=None):
    """下载请求统一用 identity 编码。

    为什么要显式指定：如果服务器对响应做 gzip 压缩，
    Content-Length 就变成压缩后的大小，Range 的字节偏移也会错位，
    分块下载会直接得到损坏的文件。
    """
    h = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if rng:
        h["Range"] = "bytes=%s" % rng
    return h


def _silence_insecure():
    global _insecure_silenced
    if _insecure_silenced:
        return
    _insecure_silenced = True
    try:
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        pass


def _get(url, rng=None, insecure=False, session=None, timeout=None, headers=None):
    merged = _headers(rng)
    # 网盘直链对 UA/Referer 有硬要求，调用方传进来的头必须覆盖默认值
    if headers:
        merged.update(headers)

    kwargs = {
        "headers": merged,
        "stream": True,
        "allow_redirects": True,
        "timeout": timeout or settings.read_timeout,
    }
    if insecure:
        kwargs["verify"] = False
        _silence_insecure()
    if session is None:
        return requests.get(url, **kwargs)
    return session.get(url, **kwargs)


def _short(exc):
    text = "%s: %s" % (type(exc).__name__, exc)
    return text[:90]


def _total_size(resp):
    """206 看 Content-Range 的尾部，200 看 Content-Length。"""
    if resp.status_code == 206:
        cr = resp.headers.get("Content-Range", "")
        if "/" in cr:
            tail = cr.rsplit("/", 1)[-1].strip()
            if tail.isdigit():
                return int(tail)
        return 0
    cl = resp.headers.get("Content-Length", "")
    return int(cl) if cl.isdigit() else 0


_CD_STAR = re.compile(r"filename\*\s*=\s*([^;]+)", re.I)
_CD_PLAIN = re.compile(r'filename\s*=\s*"?([^";]+)"?', re.I)


def _filename(resp):
    """文件名优先级：Content-Disposition > URL 路径。"""
    cd = resp.headers.get("Content-Disposition", "")
    if cd:
        m = _CD_STAR.search(cd)
        if m:
            raw = m.group(1).strip().strip('"')
            if "''" in raw:
                raw = raw.split("''", 1)[1]
            return unquote(raw)

        m = _CD_PLAIN.search(cd)
        if m:
            return unquote(m.group(1).strip())

    path = urlparse(resp.url).path
    name = path.rstrip("/").rsplit("/", 1)[-1]
    return unquote(name)


# ------------------------------------------------------------------ 探测

def probe(url, timeout=None, insecure=False, headers=None):
    """探测一个 URL。永远返回 dict，不抛异常。

    返回:
        ok          是否可以下载
        status      HTTP 状态码
        total       文件总字节数（未知为 0）
        range       是否真的支持 Range（用实测判断，不看 Accept-Ranges 声明）
        etag / last_modified   续传校验用
        filename    从 Content-Disposition 或 URL 推断的文件名
        final_url   跟随重定向后的真实地址
        ms          发出请求到收到响应头的耗时
        error       失败原因
    """
    info = {
        "ok": False, "status": None, "total": 0, "range": False,
        "etag": "", "last_modified": "", "filename": "", "final_url": url,
        "content_type": "", "ms": None, "error": "",
    }

    started = time.perf_counter()
    try:
        resp = _get(url, "0-0", insecure=insecure,
                    timeout=timeout or settings.probe_timeout, headers=headers)
    except Exception as exc:
        info["ms"] = int((time.perf_counter() - started) * 1000)
        info["error"] = _short(exc)
        return info

    try:
        info["ms"] = int((time.perf_counter() - started) * 1000)
        info["status"] = resp.status_code
        info["final_url"] = resp.url

        if resp.status_code not in (200, 206):
            info["error"] = "HTTP %d" % resp.status_code
            return info

        info["ok"] = True
        info["range"] = resp.status_code == 206
        info["total"] = _total_size(resp)
        info["etag"] = resp.headers.get("ETag", "")
        info["last_modified"] = resp.headers.get("Last-Modified", "")
        info["content_type"] = resp.headers.get("Content-Type", "")
        info["filename"] = _filename(resp)
    finally:
        resp.close()

    return info


def pick_source(url, timeout=None, insecure=False, mirrors=None, headers=None):
    """按健康状态排序逐个探测候选源，返回第一个能用的。

    返回 {"name", "url", "info"}
    全部失败抛 DownloadError。

    headers 是给网盘直链用的：离开特定 UA/Referer 直接 403，
    探测阶段就得带上，否则连"能不能下"都判断不了。
    带 headers 时**不做镜像替换** —— 网盘直链是签名过的，换个域名就是废链。
    """
    host = (urlparse(url).hostname or "").lower()

    if headers:
        cands = [("direct", url)]
    else:
        cands = [c for c in source.candidates(url, mirrors)
                 if source.is_usable(c[0], host)]
        cands.sort(key=lambda c: source.rank(c[0], host))

    errors = []
    for name, full in cands:
        info = probe(full, timeout=timeout, insecure=insecure, headers=headers)
        if info["ok"]:
            source.mark_ok(name, host, info["ms"] or 0)
            return {"name": name, "url": full, "info": info}
        source.mark_fail(name, host)
        errors.append("%s: %s" % (name, info["error"] or "HTTP %s" % info["status"]))

    if not cands:
        raise DownloadError("没有可用候选源（全部处于失败冷却中）")

    raise DownloadError("所有源都不可用:\n  " + "\n  ".join(errors))


# ------------------------------------------------------------------ 分块规划

def plan_block_size(total, threads, block_mb=None):
    """块大小 = clamp(总大小/线程数, 1MB, block_mb)，再保证块数不超过 64。

    为什么要有块数上限：实测 mirrors.163.com 在 6 个块请求之后就开始回 503。
    4.4GB 按 8MB 切是 568 个请求，几乎必然被限流；切成 64 块只有 64 个请求，
    代价是断点续传的粒度变粗（4.4GB 时一块约 74MB）。
    """
    cap = (block_mb or settings.block_mb) * 1024 * 1024
    threads = max(1, int(threads or 1))
    ideal = total // threads
    block = max(MIN_BLOCK, min(cap, ideal))

    if total > 0:
        min_for_count = (total + MAX_BLOCKS - 1) // MAX_BLOCKS
        block = max(block, min_for_count)

    return block


def make_blocks(total, block):
    """切成连续的 [(start, end), ...]，闭区间，首尾相接。"""
    blocks = []
    start = 0
    while start < total:
        end = min(start + block - 1, total - 1)
        blocks.append([start, end])
        start = end + 1
    return blocks


# ------------------------------------------------------------------ 进度

class _Progress:
    """跨线程的进度聚合。线程安全，自带节流。"""

    def __init__(self, total, base, callback):
        self.total = total
        self.bytes = base
        self.callback = callback
        self.last = 0.0
        self.lock = threading.Lock()

    def add(self, delta, force=False):
        with self.lock:
            self.bytes += delta
            now = time.time()
            if not force and now - self.last < PROGRESS_INTERVAL:
                return
            self.last = now
            current = self.bytes
        if self.callback:
            self.callback(max(0, current), self.total)

    def finish(self):
        self.add(0, force=True)


# ------------------------------------------------------------------ 元信息

def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def work_dir_for(cache_root, filename):
    """某个下载目标的分片工作目录。

    带一段名字哈希，避免两个不同目录下的同名文件撞在一起。
    """
    digest = hashlib.sha1(filename.encode("utf-8", "replace")).hexdigest()[:8]
    stem = safe_filename(filename, "download")[:60]
    return os.path.join(cache_root, "%s-%s" % (stem, digest))


def cache_root_for(dest_dir, cache_dir=None):
    return cache_dir or os.path.join(dest_dir, CACHE_DIRNAME)


def cleanup_work(target, cache_dir=None):
    """删掉某个目标的分片工作目录，返回删除的文件数。"""
    work = work_dir_for(cache_root_for(os.path.dirname(target), cache_dir),
                        os.path.basename(target))
    if not os.path.isdir(work):
        return 0
    count = sum(len(files) for _root, _dirs, files in os.walk(work))
    shutil.rmtree(work, ignore_errors=True)
    return count


def partial_paths(target):
    """列出某个下载目标产生的临时文件（分片 + 续传元数据）。

    命名规则见 download_file：
        <目标>.part0000 / .part0001 ...
        <目标>.meta.json

    只认这两种，绝不碰别的文件 —— 这个函数会被"取消任务时清理磁盘"调用，
    多删一个字节都是事故。
    """
    folder = os.path.dirname(target) or "."
    if not os.path.isdir(folder):
        return []

    prefix = os.path.basename(target)
    try:
        names = os.listdir(folder)
    except OSError:
        return []

    found = []
    for name in names:
        if name == prefix + ".meta.json":
            found.append(os.path.join(folder, name))
            continue
        # 合并阶段的临时文件：<目标>.part（没有编号）
        if name == prefix + ".part":
            found.append(os.path.join(folder, name))
            continue
        # _merge 写的是 <目标>.merging。合并中途崩掉会留下残骸，
        # 不在名单里的话它永远没人清，还会出现在文件列表里。
        if name == prefix + ".merging":
            found.append(os.path.join(folder, name))
            continue
        if not name.startswith(prefix + ".part"):
            continue
        if name[len(prefix) + 5:].isdigit():
            found.append(os.path.join(folder, name))
    return found


def cleanup_partials(target):
    """删除某个目标的所有临时文件，返回删除个数。

    已经合并完成的目标没有这些文件，返回 0。
    """
    removed = 0
    for path in partial_paths(target):
        try:
            os.remove(path)
            removed += 1
        except OSError:
            pass
    return removed


def _part_state(path, block):
    """返回 (已写字节数, 是否完整)。

    大小超过期望值说明这份数据不可信（例如服务器错误地回了整份文件），
    直接删掉重下，不能当成"下完了"。
    """
    expected = block[1] - block[0] + 1
    try:
        size = os.path.getsize(path)
    except OSError:
        return 0, False
    if size > expected:
        _remove(path)
        return 0, False
    return size, size == expected


def _save_meta(path, name, fetch_url, info, blocks):
    meta = {
        "version": META_VERSION,
        "source": name,
        "fetch_url": fetch_url,
        "etag": info.get("etag", ""),
        "last_modified": info.get("last_modified", ""),
        "total": info.get("total", 0),
        "blocks": blocks,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f)
    os.replace(tmp, path)


def _meta_valid(path, info, name, blocks):
    """旧的分块进度还能不能接着用。

    任一条件不满足就作废重下：
      - 总大小变了
      - ETag / Last-Modified 变了（服务器文件被替换）
      - 用的源变了（不同镜像的校验信息不一样，混着用有风险）
      - 分块方案变了
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        return False

    if meta.get("version") != META_VERSION:
        return False
    if meta.get("total") != info.get("total"):
        return False
    if meta.get("source") != name:
        return False
    if meta.get("blocks") != blocks:
        return False

    if meta.get("etag") and info.get("etag") and meta["etag"] != info["etag"]:
        return False
    if (meta.get("last_modified") and info.get("last_modified")
            and meta["last_modified"] != info["last_modified"]):
        return False

    return True


# ------------------------------------------------------------------ 单流

def _single(fetch_url, target, total, insecure, progress, cancel_event=None,
            work_dir=None, headers=None):
    """服务器不支持 Range 时只能整条流下来。中断就得从头再来。"""
    work = work_dir or os.path.dirname(target)
    os.makedirs(work, exist_ok=True)
    part = os.path.join(work, "body.part")
    got = 0
    try:
        resp = _get(fetch_url, None, insecure=insecure, headers=headers)
    except Exception as exc:
        raise DownloadError("连接失败: %s" % _short(exc))

    try:
        if resp.status_code not in (200, 206):
            raise DownloadError("HTTP %d" % resp.status_code)

        with open(part, "wb") as f:
            for chunk in resp.iter_content(chunk_size=READ_CHUNK):
                if not chunk:
                    continue
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelled("已取消")
                f.write(chunk)
                got += len(chunk)
                progress.add(len(chunk))
    except DownloadError:
        raise
    except Exception as exc:
        raise DownloadError("传输中断: %s（已下 %d 字节）" % (_short(exc), got))
    finally:
        resp.close()

    if total and got != total:
        _remove(part)
        raise DownloadError("长度不符: %d != %d" % (got, total))

    os.replace(part, target)


# ------------------------------------------------------------------ 分块

# 直链失效常见的返回码。网盘（115、百度等）的下载链接有有效期，
# 大文件下到一半过期是常态，不是异常。
EXPIRED_STATUSES = (401, 403, 410)


class LinkSource:
    """下载链接的持有者，支持"过期后换一条新的"。

    网盘直链有有效期，而离线下载一个大文件可能跑几小时，中途必然过期。
    朴素做法是让每个线程各自重试，结果是一堆线程同时撞 403、同时去刷新。
    这里用代数（generation）解决：谁先刷新成功，其它线程发现代数变了就直接
    用新链接，不会重复请求刷新接口。
    """

    def __init__(self, url, refresh=None):
        self._url = url
        self._refresh = refresh
        self._generation = 0
        self._lock = threading.Lock()
        # 单独一把"刷新锁"：网络调用必须在 _lock 之外做。
        # 原来在 _lock 里调 _refresh()：一次刷新（网盘解析 + token 重试，
        # 可能 15~30 秒）期间所有 worker 都堵在 get()/generation() 上，
        # 整个下载停摆；而且堵在锁上的线程不响应取消。
        self._refresh_lock = threading.Lock()
        self._refreshes = 0

    def get(self):
        with self._lock:
            return self._url

    def generation(self):
        with self._lock:
            return self._generation

    def can_refresh(self):
        return self._refresh is not None

    @property
    def refreshes(self):
        with self._lock:
            return self._refreshes

    def refresh(self, seen_generation):
        """换一条新链接。别人已经换过了就直接用新的，避免重复请求。

        返回 (新链接, 是否真的刷新了)。

        双检锁：
          1. 先在 _lock 里看一眼代际 —— 别人刷过就直接返回（快路径）；
          2. 拿 _refresh_lock 串行化真正的刷新（同一时刻只有一个线程问网盘）；
          3. 进锁后再确认一次代际 —— 排队期间别人可能已经刷完了。
        _refresh() 在**任何锁之外**调用，get()/generation() 永不等网络。
        """
        with self._lock:
            if self._generation != seen_generation:
                return self._url, False
            if self._refresh is None:
                return self._url, False

        with self._refresh_lock:
            with self._lock:
                if self._generation != seen_generation:
                    return self._url, False       # 排队期间别人刷好了

            try:
                new_url = self._refresh()
            except Exception:
                # 回调抛异常 == 刷新失败。原来会从 except _LinkExpired 一路
                # 穿透、整个下载立刻非正常失败；这里降级成"没刷成"，
                # 交给上层按分片重试预算处理。
                new_url = ""

            with self._lock:
                if not new_url:
                    return self._url, False
                self._url = new_url
                self._generation += 1
                self._refreshes += 1
                return new_url, True
            return self._url, False


def _fetch_block(session, link, part_path, start, end, insecure, retries,
                 progress, cancel_event=None, headers=None):
    """下一块。支持块内续传：文件里已经有的字节不再重下。

    为什么块内续传是必须的：块数被压到 64 之后，4.4GB 文件一块有 74MB，
    如果暂停就丢掉整块，用户一次暂停最多损失 74MB × 线程数。
    改成从文件尾接着请求，暂停最多只丢一个 256KB 的 chunk。

    进度只增不减：写入磁盘的字节一律算数，失败重试也从断点续，不回收。
    """
    expected = end - start + 1
    last_error = "未知错误"

    for attempt in range(1, max(1, retries) + 1):
        offset = _part_state(part_path, (start, end))[0]
        if offset >= expected:
            return

        try:
            _check_cancel(cancel_event)

            generation = link.generation()
            resp = _get(link.get(), "%d-%d" % (start + offset, end),
                        insecure=insecure, session=session, headers=headers)
            try:
                if resp.status_code in EXPIRED_STATUSES and link.can_refresh():
                    # 直链过期：换个新链接立刻重试，不算一次失败掉落
                    raise _LinkExpired(resp.status_code)

                if resp.status_code != 206:
                    # 这是最关键的一道防线：服务器忽略了 Range 就会回 200，
                    # 读下去会把整个文件当成一块追加进来，最后合并出成倍的垃圾。
                    raise DownloadError(
                        "块 %d-%d 期望 206，实际 %d" % (start, end, resp.status_code))

                mode = "ab" if offset else "wb"
                with open(part_path, mode) as f:
                    for chunk in resp.iter_content(chunk_size=READ_CHUNK):
                        if not chunk:
                            continue
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled("已取消")
                        f.write(chunk)
                        f.flush()          # 让文件大小及时反映进度，硬杀后也能续
                        offset += len(chunk)
                        progress.add(len(chunk))
            finally:
                resp.close()

            if offset != expected:
                raise DownloadError("块长度不符: %d != %d" % (offset, expected))
            return

        except _LinkExpired as exc:
            new_url, refreshed = link.refresh(generation)
            if not refreshed:
                # 刷新失败：真没辙了，按普通错误处理（可能是凭据失效/文件被删）
                last_error = "直链已失效（HTTP %d），刷新失败" % exc.status
                if attempt >= max(1, retries):
                    break
                time.sleep(min(7, 2 ** attempt))
            # 刷新成功则立刻重试，不 sleep

        except DownloadCancelled:
            raise

        except Exception as exc:
            last_error = _short(exc)
            if attempt >= max(1, retries):
                break
            time.sleep(min(7, 2 ** attempt))

    raise DownloadError("块 %d-%d 重试 %d 次仍失败: %s"
                        % (start, end, retries, last_error))


def _run_blocks(link, parts, blocks, todo, threads, insecure,
                progress, retries, cancel_event=None, headers=None):
    """动态分配块：谁先空下来谁领下一块，避免某个慢块拖死一整条线程。

    任一块最终失败、或被取消，就立刻置停，其它线程不再领新块 ——
    否则一个失败要等剩下的块全部下完才报错，白浪费流量和时间。
    """
    pending = list(todo)
    lock = threading.Lock()
    stop = threading.Event()

    def take():
        with lock:
            if stop.is_set() or not pending:
                return None
            return pending.pop(0)

    def worker():
        session = requests.Session()
        try:
            while True:
                index = take()
                if index is None:
                    return
                start, end = blocks[index]
                try:
                    _fetch_block(session, link, parts[index], start, end,
                                 insecure, retries, progress, cancel_event, headers)
                except Exception:
                    stop.set()
                    raise
        finally:
            session.close()

    count = max(1, min(threads, len(todo)))
    with ThreadPoolExecutor(max_workers=count) as pool:
        futures = [pool.submit(worker) for _ in range(count)]
        for fut in futures:
            fut.result()          # 任何一个线程抛异常都会在这里冒出来


def _merge(parts, target, total):
    """按顺序拼接。每复制完一块就把那块删掉。

    这样峰值磁盘占用是"总大小 + 一个块"，而不是"总大小 × 2"。
    4.4GB 的文件如果要求 2 倍空间，很多用户会被卡住。
    代价：合并中途崩溃会丢掉已删的块，下次重下那几块（而不是全部）。
    """
    tmp = target + ".merging"
    written = 0
    try:
        with open(tmp, "wb") as out:
            for path in parts:
                with open(path, "rb") as f:
                    while True:
                        buf = f.read(1024 * 1024)
                        if not buf:
                            break
                        out.write(buf)
                        written += len(buf)
                _remove(path)
    except Exception:
        _remove(tmp)
        raise

    if total and written != total:
        _remove(tmp)
        raise DownloadError("合并后大小不符: %d != %d" % (written, total))

    os.replace(tmp, target)


def _segmented(fetch_url, target, total, threads, block_mb, name, info,
               resume, insecure, on_progress, retries, log, cancel_event=None,
               work_dir=None, link=None, headers=None):
    block = plan_block_size(total, threads, block_mb)
    blocks = make_blocks(total, block)

    # 分片和 meta 都放工作目录，不跟成品混在一起
    work = work_dir or os.path.dirname(target)
    os.makedirs(work, exist_ok=True)
    meta_path = os.path.join(work, "meta.json")
    parts = [os.path.join(work, "part%04d" % i) for i in range(len(blocks))]

    base = 0
    done = []
    if resume and _meta_valid(meta_path, info, name, blocks):
        for i, p in enumerate(parts):
            size, complete = _part_state(p, blocks[i])
            base += size
            if complete:
                done.append(i)
        log("resume  已完成 %d/%d 块，已有 %s" % (len(done), len(blocks), human(base)))
    else:
        for p in parts:
            _remove(p)
        _save_meta(meta_path, name, fetch_url, info, blocks)

    done_set = set(done)
    todo = [i for i in range(len(blocks)) if i not in done_set]

    progress = _Progress(total, base, on_progress)
    progress.finish()

    if todo:
        log("split   %d 块 x %s" % (len(blocks), human(block)))
        source = link or LinkSource(fetch_url)
        try:
            _run_blocks(source, parts, blocks, todo, threads,
                        insecure, progress, retries, cancel_event, headers)
        finally:
            progress.finish()
        if source.refreshes:
            log("link    下载过程中刷新了 %d 次直链" % source.refreshes)
    else:
        log("split   全部块已完成，直接合并")

    _merge(parts, target, total)

    # 合并成功，工作目录里只剩空壳（分片已被 _merge 逐个删掉）
    if work_dir:
        shutil.rmtree(work_dir, ignore_errors=True)

    for p in parts:
        _remove(p)
    _remove(meta_path)


# ------------------------------------------------------------------ 主流程

def download_file(url, dest_dir=None, threads=None, block_mb=None, resume=True,
                  force=False, insecure=False, on_progress=None, retries=None,
                  mirrors=None, log=None, cancel_event=None, on_source=None,
                  on_target=None, cache_dir=None, refresh_url=None,
                  headers=None):
    """下载一个 URL 到 dest_dir，返回结果 dict。

    refresh_url: 可选回调，返回一条新的直链。网盘（115/百度）的链接会
    过期，大文件下到一半失效时靠它续命；普通 HTTP 传 None 即可，行为不变。

    抛出 DownloadError 表示失败；调用方负责决定是否重试整个任务。
    """
    dest_dir = dest_dir or settings.download_dir
    threads = threads or settings.threads
    retries = settings.retries if retries is None else retries
    log = log or (lambda msg: None)

    os.makedirs(dest_dir, exist_ok=True)

    _check_cancel(cancel_event)
    picked = pick_source(url, insecure=insecure, mirrors=mirrors, headers=headers)
    _check_cancel(cancel_event)
    name = picked["name"]
    fetch_url = picked["url"]
    info = picked["info"]
    total = info["total"]

    log("probe   %s%s  size=%s  range=%s  etag=%s"
        % (info["status"], "" if info["ok"] else " ERR",
           human(total), "yes" if info["range"] else "no",
           info["etag"] or "-"))
    log("source  %s  (%sms)" % (name, info["ms"]))

    # 立刻把"实际用的源"和"真实大小"告诉上层，界面上马上能看到
    if on_source is not None:
        on_source({"name": name, "url": fetch_url, "info": info})

    filename = safe_filename(info["filename"] or "download.bin", "download.bin")
    target = os.path.join(dest_dir, filename)

    # 立刻把落盘路径告诉上层：下载中途取消时要靠它找到该删哪些分片。
    # 只在下载完成时才写 save_path 是不够的 —— 那正好是取消时拿不到路径。
    if on_target is not None:
        try:
            on_target(target)
        except Exception:
            pass

    if os.path.exists(target) and not force:
        size = os.path.getsize(target)
        log("skip    %s 已存在（%s），用 --force 覆盖" % (target, human(size)))
        return {"ok": True, "path": target, "bytes": size, "source": name,
                "elapsed": 0.0, "skipped": True}

    if total:
        need = int(total * (1 + settings.reserve_ratio))
        available = free_space(dest_dir)
        if available < need:
            raise DownloadError("磁盘空间不足: 需要 %s，可用 %s"
                                % (human(need), human(available)))

    started = time.time()

    # 分片工作目录：downloads/.cache/<文件名-哈希>/
    work_dir = work_dir_for(cache_root_for(dest_dir, cache_dir), filename)
    os.makedirs(work_dir, exist_ok=True)

    can_split = info["range"] and total >= 2 * MIN_BLOCK and threads > 1
    link = LinkSource(fetch_url, refresh_url)
    if can_split:
        _segmented(fetch_url, target, total, threads, block_mb, name, info,
                   resume, insecure, on_progress, retries, log, cancel_event,
                   work_dir=work_dir, link=link, headers=headers)
    else:
        if not info["range"]:
            log("plan    单流（服务器不支持 Range）")
        elif total >= 2 * MIN_BLOCK:
            log("plan    单流（线程数=1）")
        else:
            log("plan    单流（文件太小，不值得切块）")
        progress = _Progress(total, 0, on_progress)
        try:
            if refresh_url is not None:
                # 单流不支持续传：链接一过期就只能从头来，所以提前说明白，
                # 别让用户以为是网络抖动。
                log("plan    单流（直链模式下无法中途换链接，断线需重下）")
            _single(fetch_url, target, total, insecure, progress, cancel_event,
                    work_dir=work_dir, headers=headers)
        finally:
            progress.finish()

    # 成功之后工作目录不该留下任何东西；缓存根目录空了也一起收掉，
    # 免得 downloads/ 里常驻一个空的 .cache（有别的任务在用时 rmdir 会失败，无妨）
    shutil.rmtree(work_dir, ignore_errors=True)
    try:
        os.rmdir(os.path.dirname(work_dir))
    except OSError:
        pass

    size = os.path.getsize(target)
    if total and size != total:
        raise DownloadError("最终大小不符: %d != %d" % (size, total))

    elapsed = time.time() - started
    return {"ok": True, "path": target, "bytes": size, "source": name,
            "fetch_url": fetch_url, "elapsed": round(elapsed, 2), "skipped": False}


# ------------------------------------------------------------------ 命令行

def _bar(pct, width=20):
    filled = int(round(width * max(0.0, min(100.0, pct)) / 100.0))
    return "[" + "#" * filled + "." * (width - filled) + "]"


class _CliProgress:
    def __init__(self, quiet):
        self.quiet = quiet
        self.t0 = time.time()
        self.total = 0
        self.dirty = False

    def clear(self):
        """擦掉当前进度行，让日志能干净地另起一行。"""
        if self.quiet or not self.dirty:
            return
        sys.stderr.write("\r" + " " * 90 + "\r")
        sys.stderr.flush()
        self.dirty = False

    def __call__(self, done, total):
        self.total = total
        if self.quiet:
            return
        pct = (done * 100.0 / total) if total else 0.0
        elapsed = max(0.001, time.time() - self.t0)
        speed = done / elapsed
        eta = ((total - done) / speed) if speed > 0 and total else 0
        sys.stderr.write("\r  %s %5.1f%%  %s/%s  %s/s  ETA %s      "
                         % (_bar(pct), pct, human(done), human(total),
                            human(int(speed)), hms(eta)))
        sys.stderr.flush()
        self.dirty = True

    def finish(self):
        if self.quiet or not self.dirty:
            return
        sys.stderr.write("\n")
        sys.stderr.flush()
        self.dirty = False


def main(argv=None):
    import argparse

    from app.common import logging as logmod

    # Windows 控制台默认用 GBK，中文日志和帮助会乱码
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        prog="python -m app.engines.http",
        description="NexLoad 下载引擎（阶段 1）")
    parser.add_argument("url")
    parser.add_argument("-o", "--out", default=None, help="保存目录，默认 ./downloads")
    parser.add_argument("-t", "--threads", type=int, default=None, help="分块线程数")
    parser.add_argument("-b", "--block-mb", type=int, default=None, help="分块大小上限(MB)")
    parser.add_argument("--force", action="store_true", help="目标已存在时覆盖")
    parser.add_argument("--no-resume", action="store_true", help="丢弃已完成的块")
    parser.add_argument("--insecure", action="store_true", help="跳过 HTTPS 证书校验")
    parser.add_argument("--quiet", action="store_true", help="不打印进度")
    parser.add_argument("--json", action="store_true", help="输出 JSON 结果")
    args = parser.parse_args(argv)

    logmod.setup()

    bar = _CliProgress(args.quiet)

    def say(msg):
        if args.quiet:
            return
        bar.clear()
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()

    try:
        result = download_file(
            args.url,
            dest_dir=args.out,
            threads=args.threads,
            block_mb=args.block_mb,
            resume=not args.no_resume,
            force=args.force,
            insecure=args.insecure,
            on_progress=bar,
            log=say,
        )
    except DownloadError as exc:
        bar.finish()
        sys.stderr.write("失败: %s\n" % exc)
        return 1

    bar.finish()

    if args.json:
        sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    else:
        say("done    %s  %ss  -> %s"
            % (human(result["bytes"]), result["elapsed"], result["path"]))

    return 0


if __name__ == "__main__":
    sys.exit(main())
