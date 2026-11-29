"""探测 tracker 是否可用。

不依赖 libtorrent 的 announce 调度（挂太多会排队，测不出来），
直接按协议自己发一次 announce：

- HTTP/HTTPS tracker：GET ?info_hash=...&peer_id=...&compact=1
- UDP tracker：connect(magic) -> announce

返回每个 tracker 的做种数/下载者数，或者失败原因。
这样"这个 tracker 到底活没活"是确定的，不是猜的。
"""

import concurrent.futures
import random
import socket
import struct
import sys
from urllib.parse import quote_from_bytes, urlsplit

import requests

TIMEOUT = 5.0
PEER_ID = b"-NX0001-" + bytes(random.getrandbits(8) for _ in range(12))


def _parse_peers_count(body: bytes):
    """从 bencoded 响应里抠出 peers 数量。

    只做最小解析：找 failure reason / peers 字段。
    """
    try:
        import libtorrent as lt
        data = lt.bdecode(body)
    except Exception:
        return None, "响应不是 bencode"

    if not isinstance(data, dict):
        return None, "响应格式异常"

    if b"failure reason" in data:
        reason = data[b"failure reason"]
        if isinstance(reason, bytes):
            reason = reason.decode("utf-8", "replace")
        return None, "拒绝: %s" % str(reason)[:50]

    peers = data.get(b"peers")
    if peers is None:
        return None, "没有 peers 字段"
    if isinstance(peers, bytes):
        count = len(peers) // 6          # compact：每个 peer 6 字节
    elif isinstance(peers, list):
        count = len(peers)
    else:
        return None, "peers 字段格式未知"

    # HTTP tracker 不告诉我们做种数，只给 peer 总数，用 -1 表示未知
    return {"seeders": -1, "leechers": count}, None


def probe_http(url: str, info_hash: bytes):
    separator = "&" if "?" in url else "?"
    query = (
        "info_hash=%s&peer_id=%s&port=6881&uploaded=0&downloaded=0&left=0"
        "&compact=1&event=started&numwant=50"
        % (quote_from_bytes(info_hash), quote_from_bytes(PEER_ID))
    )
    try:
        resp = requests.get(url + separator + query, timeout=TIMEOUT,
                            headers={"User-Agent": "NexLoad/0.1"})
    except requests.exceptions.SSLError:
        return None, "TLS 失败"
    except requests.exceptions.Timeout:
        return None, "超时"
    except Exception as exc:
        return None, type(exc).__name__

    if resp.status_code != 200:
        return None, "HTTP %d" % resp.status_code

    return _parse_peers_count(resp.content)


def probe_udp(url: str, info_hash: bytes):
    parts = urlsplit(url)
    host = parts.hostname
    port = parts.port or 6969
    if not host:
        return None, "地址不合法"

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(TIMEOUT)
    try:
        # 1) connect
        txn = random.getrandbits(32)
        sock.sendto(struct.pack(">QII", 0x41727101980, 0, txn), (host, port))
        data, _ = sock.recvfrom(2048)
        if len(data) < 16:
            return None, "connect 响应过短"
        action, _, connection_id = struct.unpack(">IIQ", data[:16])
        if action != 0:
            return None, "connect 被拒"

        # 2) announce
        txn2 = random.getrandbits(32)
        packet = struct.pack(">QII", connection_id, 1, txn2)
        packet += info_hash
        packet += PEER_ID
        packet += struct.pack(">QQQ", 0, 0, 0)     # downloaded / left / uploaded
        packet += struct.pack(">I", 0)             # event: none
        packet += struct.pack(">I", 0)             # ip
        packet += struct.pack(">I", 0)             # key
        packet += struct.pack(">i", 50)            # num_want
        packet += struct.pack(">H", 6881)
        sock.sendto(packet, (host, port))

        data, _ = sock.recvfrom(4096)
        if len(data) < 20:
            return None, "announce 响应过短"
        action, _, interval, leechers, seeders = struct.unpack(">IIIII", data[:20])
        if action != 1:
            return None, "announce 被拒"
        return {"seeders": seeders, "leechers": leechers}, None
    except socket.timeout:
        return None, "超时"
    except socket.gaierror:
        return None, "域名解析失败"
    except Exception as exc:
        return None, type(exc).__name__
    finally:
        sock.close()


def probe(url: str, info_hash: bytes):
    if url.startswith("udp://"):
        return probe_udp(url, info_hash)
    if url.startswith(("http://", "https://")):
        return probe_http(url, info_hash)
    return None, "不支持的协议"


def main():
    info_hash_hex = sys.argv[1] if len(sys.argv) > 1 else "22ad209951fab375a766d6aba5c517dabf77295a"
    info_hash = bytes.fromhex(info_hash_hex)

    urls = [line.strip() for line in
            open("trackers_candidates.txt", encoding="utf-8-sig") if line.strip()]

    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        futures = {pool.submit(probe, u, info_hash): u for u in urls}
        for future in concurrent.futures.as_completed(futures):
            url = futures[future]
            try:
                results[url] = future.result()
            except Exception as exc:
                results[url] = (None, type(exc).__name__)

    usable = []
    rejected = []
    dead = []
    for url, (value, error) in results.items():
        if value is not None:
            usable.append((value.get("seeders", 0), value.get("leechers", 0), url, value))
        elif error and error.startswith("拒绝"):
            rejected.append((url, error))
        else:
            dead.append((url, error or "无响应"))

    usable.sort(key=lambda x: (-x[0], -x[1]))

    print("=== 可用、且认识这条种子 (%d) ===" % len(usable))
    for seeders, leechers, url, _ in usable:
        print("  种子 %-5s 下载者 %-5s %s" % (seeders, leechers, url))

    print()
    print("=== 连得上但拒绝了这个 hash (%d) ===" % len(rejected))
    for url, error in sorted(rejected):
        print("  %-58s %s" % (url, error))

    print()
    print("=== 无响应 (%d) ===" % len(dead))
    for url, error in sorted(dead):
        print("  %-58s %s" % (url, error))

    print()
    print("小结：可用 %d / 拒绝 %d / 死链 %d / 共 %d"
          % (len(usable), len(rejected), len(dead), len(urls)))

    with open("trackers_result.json", "w", encoding="utf-8") as f:
        import json
        json.dump({
            "usable": [u for _, _, u, _ in usable],
            "rejected": [u for u, _ in sorted(rejected)],
            "dead": [u for u, _ in sorted(dead)],
        }, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
