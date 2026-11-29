"""探一下 ALIST 的 WebDAV：认证、目录结构、Range 支持。

这一步不能靠猜 —— 各家 WebDAV 实现的 XML 细节差别很大，
写适配器之前先看清真实响应长什么样。
"""

import base64
import sys
from xml.etree import ElementTree

import requests

BASE = "http://127.0.0.1:5244/dav"
USER = "admin"
PASSWORD = sys.argv[1] if len(sys.argv) > 1 else ""

auth = "Basic " + base64.b64encode(("%s:%s" % (USER, PASSWORD)).encode()).decode()
headers = {"Authorization": auth, "Depth": "1"}

print("=== PROPFIND / (Depth 1) ===")
resp = requests.request("PROPFIND", BASE + "/", headers=headers, timeout=15)
print("状态:", resp.status_code)
print("DAV:", resp.headers.get("DAV"))
print("Content-Type:", resp.headers.get("Content-Type"))
print("响应体前 600 字符:")
print(resp.text[:600])

print()
print("=== 解析结果 ===")
try:
    root = ElementTree.fromstring(resp.content)
    ns = {"d": "DAV:"}
    for item in root.findall("d:response", ns):
        href = item.find("d:href", ns)
        propstat = item.find("d:propstat", ns)
        prop = propstat.find("d:prop", ns) if propstat is not None else None
        display = prop.find("d:displayname", ns) if prop is not None else None
        length = prop.find("d:getcontentlength", ns) if prop is not None else None
        restype = prop.find("d:resourcetype", ns) if prop is not None else None
        is_dir = restype is not None and restype.find("d:collection", ns) is not None
        print("  href=%s display=%s dir=%s size=%s"
              % (href.text if href is not None else "-",
                 display.text if display is not None else "-",
                 is_dir,
                 length.text if length is not None else "-"))
except Exception as exc:
    print("  解析失败:", exc)

print()
print("=== 不认证会怎样 ===")
bare = requests.request("PROPFIND", BASE + "/", headers={"Depth": "1"}, timeout=15)
print("状态:", bare.status_code)
print("WWW-Authenticate:", bare.headers.get("WWW-Authenticate"))
