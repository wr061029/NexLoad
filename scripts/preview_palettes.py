"""把 13 种配色套在同一套小界面上，截图看效果。

用的是**编译后的真实 CSS**：每个色块左上角设一组 --primary / --accent，
因为 CSS 变量会继承，所以下面所有组件都会跟着变 —— 这正是应用里的机制。
"""

import json
import pathlib

ROOT = pathlib.Path("D:/NexLoad")

# 从 theme.ts 里抠出配色表（避免两份数据不同步）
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

print("配色数:", len(palettes))

# 编译后的 CSS
css_files = sorted((ROOT / "web/dist/assets").glob("*.css"))
css_text = "\n".join(p.read_text(encoding="utf-8") for p in css_files)

# 用和 theme.ts 一样的推导规则（这里简化：直接算 HSL 后压暗）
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

    return "#%02x%02x%02x" % tuple(
        round(channel(h + d) * 255) for d in (1 / 3, 0, -1 / 3)
    )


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
    accent = hsl_to_hex(h + 32 / 360, min(0.9, sat * 0.92), light + 0.1)
    r, g, b = hex_to_rgb(primary)
    return primary, accent, "%d, %d, %d" % (r, g, b)


cards = []
for item in palettes:
    primary, accent, rgb = derive(item["hex"])
    cards.append(f"""
    <div class="preview-cell" style="--primary: {primary}; --primary-rgb: {rgb};
         --accent: {accent}; background: {item['hex']}22;">
      <div class="preview-head">
        <span class="preview-dot" style="background: {item['hex']}"></span>
        <strong>{item['name']}</strong>
        <span class="preview-en">{item['en']}</span>
      </div>
      <div class="preview-body">
        <div class="btn-row">
          <button class="fake-btn primary">主要按钮</button>
          <button class="fake-btn">次要</button>
        </div>
        <div class="fake-card">
          <div class="fake-line strong">下载任务</div>
          <div class="fake-line dim">1.2 GB / 3.4 GB · 12.3 MB/s</div>
          <div class="fake-progress"><span></span></div>
        </div>
        <div class="fake-tags">
          <span class="fake-tag">在线</span>
          <span class="fake-tag">BT</span>
        </div>
      </div>
    </div>""")

html = """<!doctype html>
<html><head><meta charset="utf-8">
<style>
%s
body { margin: 0; padding: 22px; background: var(--bg-page); color: var(--text);
       font-family: "Segoe UI", system-ui, sans-serif; }
h2 { font-size: 14px; color: var(--text-dim); margin: 0 0 14px; font-weight: 500; }
.grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }
.preview-cell { border: 1px solid var(--border); border-radius: var(--radius);
                padding: 12px; display: flex; flex-direction: column; gap: 10px; }
.preview-head { display: flex; align-items: baseline; gap: 6px; }
.preview-dot { width: 10px; height: 10px; border-radius: 50%%; display: inline-block; }
.preview-head strong { font-size: 13px; }
.preview-en { font-size: 11px; color: var(--text-faint); }
.btn-row { display: flex; gap: 6px; }
.fake-btn { flex: 1; height: 28px; border-radius: 6px; font-size: 12px; cursor: default;
            border: 1px solid var(--border-strong); background: var(--bg-panel-2);
            color: var(--text); font-family: inherit; }
.fake-btn.primary { background: var(--primary); border-color: var(--primary); color: #fff; }
.fake-card { border: 1px solid var(--border); border-radius: 10px; padding: 9px 10px;
             background: var(--bg-panel); display: flex; flex-direction: column; gap: 5px; }
.fake-line { font-size: 12px; }
.fake-line.strong { font-weight: 600; }
.fake-line.dim { color: var(--text-dim); font-size: 11px; }
.fake-progress { height: 5px; border-radius: 3px; background: var(--bg-hover); overflow: hidden; }
.fake-progress span { display: block; height: 100%%; width: 62%%; background: var(--primary); }
.fake-tags { display: flex; gap: 6px; }
.fake-tag { font-size: 10px; padding: 2px 7px; border-radius: 999px;
            background: rgba(var(--primary-rgb), 0.16); color: var(--primary); }
</style></head>
<body>
<h2>13 种配色 · 同一套界面（只换 --primary / --accent，布局完全一样）</h2>
<div class="grid">%s</div>
</body></html>
""" % (css_text, "\n".join(cards))

out = ROOT / ".preview"
out.mkdir(exist_ok=True)
(ROOT / ".preview" / "palettes.html").write_text(html, encoding="utf-8")
print("预览页:", out / "palettes.html")
