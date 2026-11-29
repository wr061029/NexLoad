"""续传的测试：只补下缺的块；ETag 变了就全部作废。"""

import os

from app.engines import http


def _seed(target, data, blocks, done_count, etag, name="direct", fetch_url=""):
    """手工造出"上次下到一半"的状态：写好已完成的块 + meta 文件。

    分片现在放在 downloads/.cache/<文件名-哈希>/ 里，所以路径要用引擎
    自己的 work_dir_for 算，不能手拼成 <target>.partNNNN（那是旧布局）。
    """
    dest = os.path.dirname(target)
    work = http.work_dir_for(http.cache_root_for(dest), os.path.basename(target))
    os.makedirs(work, exist_ok=True)

    parts = [os.path.join(work, "part%04d" % i) for i in range(len(blocks))]
    for i in range(done_count):
        start, end = blocks[i]
        with open(parts[i], "wb") as f:
            f.write(data[start:end + 1])

    info = {
        "ok": True, "status": 206, "total": len(data), "range": True,
        "etag": etag, "last_modified": "", "filename": "file.bin",
        "final_url": fetch_url, "content_type": "", "ms": 1, "error": "",
    }
    http._save_meta(os.path.join(work, "meta.json"), name, fetch_url, info, blocks)
    return parts


def test_resume_only_fetches_missing_blocks(server_factory, tmp_path):
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"e1"')

    target = str(tmp_path / "file.bin")
    block = http.plan_block_size(total, 4)
    blocks = http.make_blocks(total, block)
    assert len(blocks) == 4

    _seed(target, data, blocks, done_count=2, etag='"e1"', fetch_url=srv.url)

    result = http.download_file(srv.url, str(tmp_path), threads=4)

    assert result["ok"] is True
    assert (tmp_path / "file.bin").read_bytes() == data

    fetched = srv.data_requests()
    assert len(fetched) == 2, "应该只补下缺的 2 块，实际请求了 %s" % fetched

    # 成功后临时文件应该清理干净
    leftovers = [p.name for p in tmp_path.iterdir()]
    assert leftovers == ["file.bin"]


def test_etag_change_discards_progress(server_factory, tmp_path):
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"NEW"')

    target = str(tmp_path / "file.bin")
    block = http.plan_block_size(total, 4)
    blocks = http.make_blocks(total, block)

    # 上次用的是旧 ETag，服务器文件已经换过了
    _seed(target, bytearray(total), blocks, done_count=2,
          etag='"OLD"', fetch_url=srv.url)

    result = http.download_file(srv.url, str(tmp_path), threads=4)

    assert result["ok"] is True
    assert (tmp_path / "file.bin").read_bytes() == data

    # 全部 4 块都必须重新下，不能复用旧块
    assert len(srv.data_requests()) == 4


def test_no_resume_discards_progress(server_factory, tmp_path):
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"e1"')

    target = str(tmp_path / "file.bin")
    blocks = http.make_blocks(total, http.plan_block_size(total, 4))
    _seed(target, data, blocks, done_count=2, etag='"e1"', fetch_url=srv.url)

    http.download_file(srv.url, str(tmp_path), threads=4, resume=False)

    assert (tmp_path / "file.bin").read_bytes() == data
    assert len(srv.data_requests()) == 4


def test_source_change_discards_progress(server_factory, tmp_path):
    """换源之后旧块必须作废：不同镜像的校验信息不一样，混着用有风险。"""
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"e1"')

    target = str(tmp_path / "file.bin")
    blocks = http.make_blocks(total, http.plan_block_size(total, 4))
    _seed(target, data, blocks, done_count=2, etag='"e1"', name="其他源")

    http.download_file(srv.url, str(tmp_path), threads=4)

    assert (tmp_path / "file.bin").read_bytes() == data
    assert len(srv.data_requests()) == 4


def test_partial_block_resumes_from_offset(server_factory, tmp_path):
    """块内续传：part 文件里已有的字节不再重下。

    这一条很重要 —— 块被放大到几十 MB 之后，如果暂停就丢掉整块，
    用户每次暂停要多损失几十 MB。
    """
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"e1"')

    target = str(tmp_path / "file.bin")
    block = http.plan_block_size(total, 4)
    blocks = http.make_blocks(total, block)
    assert len(blocks) == 4

    parts = _seed(target, data, blocks, done_count=0, etag='"e1"', fetch_url=srv.url)

    # 手工把第 0 块写一半，模拟"暂停在块中间"
    half = 100_000
    with open(parts[0], "wb") as f:
        f.write(data[:half])

    http.download_file(srv.url, str(tmp_path), threads=4)

    assert (tmp_path / "file.bin").read_bytes() == data

    # 第 0 块必须从 half 处续，而不是从 0 重下
    ranges = srv.data_requests()
    expected_tail = "bytes=%d-%d" % (half, blocks[0][1])
    assert expected_tail in ranges, "没有从断点续传，实际请求：%s" % ranges


def test_oversized_part_is_discarded(server_factory, tmp_path):
    """part 文件比应有长度还大，说明数据不可信，必须丢掉重下。"""
    total = 4 * 1024 * 1024
    data = os.urandom(total)
    srv = server_factory(data, "range", etag='"e1"')

    target = str(tmp_path / "file.bin")
    blocks = http.make_blocks(total, http.plan_block_size(total, 4))
    parts = _seed(target, data, blocks, done_count=0, etag='"e1"', fetch_url=srv.url)

    with open(parts[0], "wb") as f:
        f.write(b"\x00" * (blocks[0][1] - blocks[0][0] + 5000))

    http.download_file(srv.url, str(tmp_path), threads=4)

    assert (tmp_path / "file.bin").read_bytes() == data
