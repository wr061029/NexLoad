"""生成一个静态预览页，用无头 Edge 截图核对卡片布局。

不是改产品代码，只是把 RemoteView 的卡片 DOM 和它的 scoped CSS 抽出来，
放进一个独立 HTML 里看一眼对齐、尺寸、留白。
"""

import pathlib
import re

ROOT = pathlib.Path("D:/NexLoad")
vue = (ROOT / "web/src/views/RemoteView.vue").read_text(encoding="utf-8")

# 取 <style scoped> 里的内容
style = re.search(r"<style scoped>(.*?)</style>", vue, re.S).group(1)

# 全局变量（从 style.css 里抠出 :root 那段）
globals_css = (ROOT / "web/src/style.css").read_text(encoding="utf-8")
root_block = re.search(r":root\s*\{(.*?)\}", globals_css, re.S).group(1)

html = """<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<style>
:root {%s}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 28px;
  background: #0b1420;
  color: #e6edf7;
  font-family: "Segoe UI", system-ui, sans-serif;
}
/* Element Plus 按钮的最小复刻（只为了看尺寸和对齐） */
.el-button {
  display: inline-flex; align-items: center; justify-content: center;
  height: 28px; padding: 0 12px; font-size: 12px;
  color: #d7e3f4; background: rgba(255,255,255,0.04);
  border: 1px solid rgba(255,255,255,0.14); border-radius: 6px;
  cursor: pointer; font-family: inherit;
}
.el-button:hover { border-color: #3b8cff; color: #fff; }
%s
.remote-view { width: 100%%; }
</style>
</head>
<body>
<div class="remote-view">
  <div class="remote-grid">

    <div class="remote-card">
      <div class="remote-card-main">
        <div class="remote-card-head">
          <span class="server-icon">⇄</span>
          <div class="server-titles">
            <div class="remote-name">ftp</div>
            <div class="remote-addr">127.0.0.1:21</div>
          </div>
        </div>
        <div class="server-state">
          <span class="status-pill ok"><span class="status-dot ok"></span>在线 · 2232ms</span>
          <span class="proto-tag">FTP</span>
          <span class="state-extra">wwr</span>
        </div>
        <div class="remote-ok-hint">点右侧箭头浏览文件</div>
        <div class="remote-actions">
          <button class="el-button">检查</button>
          <button class="el-button">上传</button>
          <button class="el-button">编辑</button>
          <button class="el-button">删除</button>
        </div>
      </div>
      <button class="drawer-toggle">
        <span class="chevron">›</span>
        <span class="drawer-label">文件</span>
      </button>
    </div>

    <div class="remote-card open">
      <div class="remote-card-main">
        <div class="remote-card-head">
          <span class="server-icon sftp">⇅</span>
          <div class="server-titles">
            <div class="remote-name">家里的群晖 NAS</div>
            <div class="remote-addr">192.168.1.10:22</div>
          </div>
        </div>
        <div class="server-state">
          <span class="status-pill ok"><span class="status-dot ok"></span>在线 · 12ms</span>
          <span class="proto-tag">SFTP</span>
        </div>
        <div class="remote-ok-hint">文件列表已展开</div>
        <div class="remote-actions">
          <button class="el-button">检查</button>
          <button class="el-button">上传</button>
          <button class="el-button">编辑</button>
          <button class="el-button">删除</button>
        </div>
      </div>
      <button class="drawer-toggle">
        <span class="chevron open">›</span>
        <span class="drawer-label">收起</span>
      </button>
    </div>

    <div class="remote-card">
      <div class="remote-card-main">
        <div class="remote-card-head">
          <span class="server-icon">⇄</span>
          <div class="server-titles">
            <div class="remote-name">实验室老 FTP</div>
            <div class="remote-addr">10.20.30.40:2121</div>
          </div>
        </div>
        <div class="server-state">
          <span class="status-pill failed"><span class="status-dot failed"></span>连接失败</span>
          <span class="proto-tag">FTP</span>
          <span class="proto-tag">FTPS</span>
        </div>
        <div class="remote-error">连不上 10.20.30.40:2121：[WinError 10060] 由于连接方在一段时间后没有正确答复或连接的主机没有反应，连接尝试失败。</div>
        <div class="remote-actions">
          <button class="el-button">检查</button>
          <button class="el-button">上传</button>
          <button class="el-button">编辑</button>
          <button class="el-button">删除</button>
        </div>
      </div>
      <button class="drawer-toggle">
        <span class="chevron">›</span>
        <span class="drawer-label">文件</span>
      </button>
    </div>

  </div>
</div>
</body>
</html>
""" % (root_block, style)

out = ROOT / ".preview"
out.mkdir(exist_ok=True)
path = out / "card.html"
path.write_text(html, encoding="utf-8")
print("预览页:", path)
