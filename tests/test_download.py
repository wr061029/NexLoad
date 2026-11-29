"""download_file() 的测试：完整下载、分块、降级、失败不落盘。"""

import os

import pytest

from app.engines import http


def test_single_stream_matches(server_factory, tmp_path):
    """服务器不支持 Range -> 自动降级单流，内容必须一致。"""
    data = os.urandom(200_000)
    srv = server_factory(data, "no-range")

    result = http.download_file(srv.url, str(tmp_path), threads=4)

    assert result["ok"] is True
    assert result["skipped"] is False
    assert (tmp_path / "file.bin").read_bytes() == data


def test_segmented_matches(server_factory, tmp_path):
    """3MB 切 4 线程下载，合并后必须和原文件一致。"""
    data = os.urandom(3 * 1024 * 1024)
    srv = server_factory(data, "range")

    result = http.download_file(srv.url, str(tmp_path), threads=4)

    assert result["ok"] is True
    assert (tmp_path / "file.bin").read_bytes() == data
    # 除探测外应该真的发了多个分块请求
    assert len(srv.data_requests()) >= 2


def test_segmented_single_thread_falls_back(server_factory, tmp_path):
    """线程数=1 时走单流，不该切块。"""
    data = os.urandom(3 * 1024 * 1024)
    srv = server_factory(data, "range")

    http.download_file(srv.url, str(tmp_path), threads=1)

    assert (tmp_path / "file.bin").read_bytes() == data
    assert srv.data_requests() == []


def test_404_creates_no_file(server_factory, tmp_path):
    """404 必须报错，而且目录里不能多出任何文件。"""
    srv = server_factory(b"", "404")

    with pytest.raises(http.DownloadError):
        http.download_file(srv.url, str(tmp_path), threads=4)

    assert list(tmp_path.iterdir()) == []


def test_skip_existing_without_force(server_factory, tmp_path):
    data = os.urandom(1000)
    (tmp_path / "file.bin").write_bytes(b"old")
    srv = server_factory(data, "range")

    result = http.download_file(srv.url, str(tmp_path))

    assert result["skipped"] is True
    assert (tmp_path / "file.bin").read_bytes() == b"old"


def test_force_overwrites(server_factory, tmp_path):
    data = os.urandom(1000)
    (tmp_path / "file.bin").write_bytes(b"old")
    srv = server_factory(data, "range")

    result = http.download_file(srv.url, str(tmp_path), force=True)

    assert result["skipped"] is False
    assert (tmp_path / "file.bin").read_bytes() == data


def test_truncated_blocks_raise(server_factory, tmp_path):
    """服务器短响应时必须报错，不能把半块当成完成。"""
    data = os.urandom(3 * 1024 * 1024)
    srv = server_factory(data, "short")

    with pytest.raises(http.DownloadError):
        http.download_file(srv.url, str(tmp_path), threads=4, retries=1)


def test_tiny_file_uses_single_stream(server_factory, tmp_path):
    """小于 2MB 的文件不值得切块，走单流。"""
    data = os.urandom(100_000)
    srv = server_factory(data, "range")

    http.download_file(srv.url, str(tmp_path), threads=8)

    assert (tmp_path / "file.bin").read_bytes() == data
    assert srv.data_requests() == []


def test_plan_block_size():
    # 15MB / 8 线程 -> 约 1.9MB，受下限 1MB 夹住，块数上限不影响
    assert http.plan_block_size(15 * 1024 * 1024, 8) == 15 * 1024 * 1024 // 8
    # 很小的文件被顶到下限 1MB
    assert http.plan_block_size(100_000, 8) == http.MIN_BLOCK
    # 超大文件受"块数不超过 64"约束，而不是 8MB 上限
    assert http.plan_block_size(4 * 1024 * 1024 * 1024, 8) == \
        4 * 1024 * 1024 * 1024 // http.MAX_BLOCKS


def test_block_count_never_exceeds_limit():
    """4.4GB 这种大文件必须把请求数压到 64 个以内，否则会被镜像限流。"""
    total = 4762707968
    block = http.plan_block_size(total, 8)
    blocks = http.make_blocks(total, block)
    assert len(blocks) <= http.MAX_BLOCKS
    assert blocks[-1][1] == total - 1


def test_make_blocks_is_contiguous():
    blocks = http.make_blocks(1000, 300)
    assert blocks == [[0, 299], [300, 599], [600, 899], [900, 999]]
    # 首尾相接，不重不漏
    for a, b in zip(blocks, blocks[1:]):
        assert b[0] == a[1] + 1
    assert blocks[-1][1] == 999
