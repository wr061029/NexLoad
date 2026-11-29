"""文件名清洗的测试：Windows 保留名、非法字符、路径穿越。"""

from app.common.paths import human, hms, safe_filename


def test_strips_path_traversal():
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("C:\\Windows\\system32\\cmd.exe") == "cmd.exe"


def test_removes_illegal_chars():
    assert safe_filename('a<b>c:d"e|f?g*h.txt') == "a_b_c_d_e_f_g_h.txt"


def test_windows_reserved_names():
    assert safe_filename("CON") == "_CON"
    assert safe_filename("nul.txt") == "_nul.txt"


def test_empty_falls_back():
    assert safe_filename("") == "download.bin"
    assert safe_filename("...") == "download.bin"


def test_human():
    assert human(0) == "0B"
    assert human(999) == "999B"
    assert human(1536) == "1.5KB"
    assert human(15 * 1024 * 1024) == "15.0MB"


def test_hms():
    assert hms(0) == "00:00"
    assert hms(65) == "01:05"
    assert hms(3725) == "1:02:05"
