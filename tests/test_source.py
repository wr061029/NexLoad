"""源池的测试：只有 GitHub 才走镜像；健康状态按「源 + 域名」分开记。"""

from app.engines import source

GH = "github.com"


def test_non_github_only_direct():
    url = "https://mirrors.huaweicloud.com/python/3.12.10/python-3.12.10-amd64.exe"
    assert source.candidates(url) == [("direct", url)]


def test_github_has_mirrors_and_direct_last():
    url = "https://github.com/cli/cli/releases/download/v1/f.zip"
    cands = source.candidates(url, mirrors=["https://a.example/", "https://b.example/"])

    names = [c[0] for c in cands]
    assert names == ["a.example", "b.example", "direct"]
    assert cands[0][1] == "https://a.example/" + url
    assert cands[-1][1] == url


def test_mirror_prefix_gets_trailing_slash():
    url = "https://github.com/x/y/releases/download/v1/f.zip"
    cands = source.candidates(url, mirrors=["https://m.example"])
    assert cands[0][1] == "https://m.example/" + url


def test_health_cooldown():
    source.mark_fail("bad.example", GH)
    assert source.is_usable("bad.example", GH) is False

    source.mark_ok("bad.example", GH, 120)
    assert source.is_usable("bad.example", GH) is True
    assert source.rank("bad.example", GH) == 120


def test_health_is_scoped_by_host():
    """直连华为云成功，不能被当成「直连 GitHub 也可用」。"""
    source.mark_ok("direct", "mirrors.huaweicloud.com", 200)

    assert source.is_usable("direct", "mirrors.huaweicloud.com") is True
    # github.com 上直连还是未知状态，排序应把它排到最后
    assert source.rank("direct", GH) == 999999


def test_unknown_source_is_usable_once():
    assert source.is_usable("never-seen.example", GH) is True
    assert source.rank("never-seen.example", GH) == 999999
