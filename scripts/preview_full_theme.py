"""整套配色的预览：侧边栏 + 页面 + 卡片 + 文字 + 按钮 全都跟着色相变。

用编译后的真实 CSS，每个格子设一组变量 —— 和运行时机制一样。
"""

import pathlib
import re

ROOT = pathlib.Path("D:/NexLoad")

theme_ts = (ROOT / "web/src/theme.ts").read_text(encoding="utf-8")
palettes = []
for line in theme_ts.splitlines():
    line = line.strip()
    if line.startswith("{ id: '") and "hex:" in line:
        fields = {}
        for key in ("id", "name", "en", "hex"):
            marker = key + ": "
            start = line.index(marker) + len(marker)
            quote = line[start]
            end = line.index(quote, start + 1)
            fields[key] = line[start + 1:end]
        palettes.append(fields)

css_text = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / "web/dist/assets").glob("*.css")))


def hex_to_rgb(value):
    value = value.replace("#", "")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hsl(r, g, b):
    r, g, b = r / 255, g / 255, b / 255
    high, low = max(r, g, b), min(r, g, b)
    light = (high + low) / 2
    if high == low:
        return 0, 0, light
    delta = high - low
    sat = delta / (2 - high - low) if light > 0.5 else delta / (high + low)
    if high == r:
        hue = ((g - b) / delta + (6 if g < b else 0)) / 6
    elif high == g:
        hue = ((b - r) / delta + 2) / 6
    else:
        hue = ((r - g) / delta + 4) / 6
    return hue, sat, light


def hsl_to_hex(h, s, l):
    h = ((h % 1) + 1) % 1
    s = min(1, max(0, s))
    l = min(1, max(0, l))
    if s == 0:
        v = round(l * 255)
        return "#%02x%02x%02x" % (v, v, v)
    q = l * (1 + s) if l < 0.5 else l + s - l * s
    p = 2 * l - q

    def channel(t):
        t = t + 1 if t < 0 else (t - 1 if t > 1 else t)
        if t < 1 / 6:
            return p + (q - p) * 6 * t
        if t < 1 / 2:
            return q
        if t < 2 / 3:
            return p + (q - p) * (2 / 3 - t) * 6
        return p

    return "#%02x%02x%02x" % tuple(round(channel(h + d) * 255) for d in (1 / 3, 0, -1 / 3))


def luminance(hex_value):
    def f(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = hex_to_rgb(hex_value)
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def derive(hex_value):
    h, s, l = rgb_to_hsl(*hex_to_rgb(hex_value))
    sat = min(0.92, max(0.55, s * 1.45))
    light = 0.58 if l > 0.7 else min(0.62, max(0.46, l))
    primary = hsl_to_hex(h, sat, light)
    for _ in range(15):
        if contrast("#ffffff", primary) >= 3:
            break
        light = max(0.28, light - 0.02)
        primary = hsl_to_hex(h, sat, light)

    surface_sat = min(0.5, max(0.16, s * 0.55))
    border_rgb = ",".join(str(v) for v in hex_to_rgb(hsl_to_hex(h, min(0.55, surface_sat + 0.1), 0.66)))
    sidebar = hsl_to_hex(h, surface_sat, 0.075)

    return {
        "--primary": primary,
        "--primary-rgb": ",".join(str(v) for v in hex_to_rgb(primary)),
        "--accent": hsl_to_hex(h + 32 / 360, min(0.9, sat * 0.92), light + 0.1),
        "--bg-sidebar": sidebar,
        "--bg-sidebar-rgb": ",".join(str(v) for v in hex_to_rgb(sidebar)),
        "--bg-page": hsl_to_hex(h, surface_sat, 0.1),
        "--bg-panel": hsl_to_hex(h, surface_sat, 0.13),
        "--bg-panel-2": hsl_to_hex(h, surface_sat, 0.16),
        "--bg-hover": hsl_to_hex(h, surface_sat, 0.185),
        "--border-rgb": border_rgb,
        "--border": "rgba(%s, 0.13)" % border_rgb,
        "--border-strong": "rgba(%s, 0.24)" % border_rgb,
        "--text": hsl_to_hex(h, 0.35, 0.94),
        "--text-dim": hsl_to_hex(h, 0.25, 0.64),
        "--text-faint": hsl_to_hex(h, 0.22, 0.47),
    }


cells = []
for item in palettes:
    style = "; ".join("%s: %s" % (k, v) for k, v in derive(item["hex"]).items())
    cells.append(f"""
    <div class="cell" style="{style}">
      <div class="app">
        <div class="side">
          <div class="logo">{item['name']}</div>
          <div class="nav on">总览</div>
          <div class="nav">下载任务</div>
          <div class="nav">文件管理</div>
        </div>
        <div class="main">
          <div class="topbar">下载任务 <span class="link">设置</span></div>
          <div class="stats">
            <div class="stat"><b>3</b><span>进行中</span></div>
            <div class="stat"><b>12</b><span>已完成</span></div>
          </div>
          <div class="panel">
            <div class="row"><span class="t">ubuntu-24.04.iso</span><span class="dim">62%</span></div>
            <div class="bar"><i></i></div>
            <div class="row"><span class="dim">8.1 MB/s · 剩余 4 分钟</span><span class="link">暂停</span></div>
          </div>
          <div class="btns"><button>主要</button><button class="ghost">次要</button></div>
        </div>
      </div>
    </div>""")

html = """<!doctype html><html><head><meta charset="utf-8"><style>
%s
* { box-sizing: border-box; }
body { margin: 0; padding: 20px; background: #080c14; font-family: "Segoe UI", system-ui, sans-serif; }
.grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; }
.cell .app { display: flex; height: 176px; border-radius: 12px; overflow: hidden;
             border: 1px solid var(--border); background: var(--bg-page); }
.side { width: 74px; background: var(--bg-sidebar); padding: 10px 8px; display: flex;
        flex-direction: column; gap: 6px; border-right: 1px solid var(--border); }
.logo { font-size: 11px; color: var(--primary); font-weight: 600; margin-bottom: 4px; }
.nav { font-size: 10px; color: var(--text-dim); padding: 3px 5px; border-radius: 5px; }
.nav.on { background: var(--primary-soft); color: var(--text); }
.main { flex: 1; padding: 9px 10px; display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.topbar { font-size: 11px; color: var(--text); display: flex; justify-content: space-between; }
.link { color: var(--primary); }
.stats { display: flex; gap: 7px; }
.stat { flex: 1; background: var(--bg-panel); border: 1px solid var(--border); border-radius: 7px;
        padding: 5px 7px; display: flex; flex-direction: column; }
.stat b { font-size: 14px; color: var(--text); }
.stat span { font-size: 9px; color: var(--text-dim); }
.panel { background: var(--bg-panel); border: 1px solid var(--border); border-radius: 8px;
         padding: 7px 8px; display: flex; flex-direction: column; gap: 4px; }
.row { display: flex; justify-content: space-between; font-size: 10px; }
.t { color: var(--text); }
.dim { color: var(--text-dim); }
.bar { height: 4px; border-radius: 2px; background: var(--bg-hover); overflow: hidden; }
.bar i { display: block; height: 100%%; width: 62%%; background: var(--primary); }
.btns { display: flex; gap: 6px; margin-top: auto; }
.btns button { flex: 1; height: 20px; font-size: 10px; border-radius: 5px; border: 1px solid var(--primary);
               background: var(--primary); color: #fff; font-family: inherit; }
.btns .ghost { background: var(--bg-panel-2); color: var(--text); border-color: var(--border-strong); }
</style></head><body><div class="grid">%s</div></body></html>
""" % (css_text, "\n".join(cells))

out = ROOT / ".preview"
out.mkdir(exist_ok=True)
(out / "full-theme.html").write_text(html, encoding="utf-8")
print("已生成", out / "full-theme.html")
