"""任务当前处于哪个阶段（给界面看的 `phase`）。

`status` 只有 8 个值，但"下载中"里其实混着三种完全不同的状态：
探测地址、真的在走字节、下完在合并。界面把三者显示成同一个"下载中"，
用户就会以为卡住了（0% 不动 / 100% 不动）。

所以 phase 是 status 的细化，只用于显示，不参与状态机。
BT 任务没有探测阶段，不能按"fetch_url 为空"判成 probing ——
一个正在飞速下载的种子会一直显示"获取元数据"（真踩过）。
"""

# 这些协议是"先探地址再下载"的，fetch_url 为空时确实还没开始走字节
PROBE_PROTOCOLS = ("http", "https", "ftp", "sftp")

# 引擎通过 registry 报上来的、值得覆盖显示阶段的名字
STAGE_OVERRIDES = ("probing", "merging")


def phase_of(task, live=None):
    """返回界面显示用的 phase。

    live 是 registry 里的实时进度项（可能没有）。只有引擎明确报过
    probing/merging 才覆盖；其余情况仍按协议 + fetch_url 推断。
    """
    status = task.status
    if status != "downloading":
        return status

    stage = (live or {}).get("stage") or ""
    if stage in STAGE_OVERRIDES:
        return stage

    protocol = (task.protocol or "http").lower()
    if protocol in PROBE_PROTOCOLS and not task.fetch_url:
        return "probing"

    return status