"""把「文件类型.png」切成 8 个独立的文件类型图标。

原图是一张 4×2 的拼图（1536×1024、RGB 无透明通道），用它当资源必须先切。
每个色块约 292×306 —— 不是正方形，而且四角是"深色底 + 圆角"，
所以处理三步：方形化 → 按 22.5% 圆角把外边挖成透明 → 缩到 64×64。

为什么输出 64×64：文件列表里按 18~20px 显示，64 是 3 倍余量，
高分屏和稍大的地方（比如详情面板）都够用，单张约 4~6 KB。
"""

import pathlib

from PIL import Image, ImageDraw

SRC = pathlib.Path(r"C:\Users\31243\Desktop\图标\文件类型.png")
OUT = pathlib.Path("D:/NexLoad/web/src/assets/filetypes")

# 拼图里 8 个色块的位置（探测得到的行/列边界）
ROWS = [(140, 445), (531, 840)]
COLS = [(93, 385), (446, 740), (801, 1094), (1156, 1448)]

# 按位置命名。t5 是 Adobe Acrobat 的标志，logo 有商标风险（见文件末尾说明），
# 这里仍按原名保留，将来要换就直接替换这一个文件。
NAMES = ["doc", "image", "video", "audio", "pdf", "code", "archive", "folder"]

SIZE = 64
CORNER_RATIO = 0.225


def rounded_alpha(size, radius):
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1],
                                           radius=radius, fill=255)
    return mask


def square(tile):
    """裁成正方形：内容本来接近方形，补齐到长边、居中。"""
    side = max(tile.size)
    canvas = Image.new("RGB", (side, side), tile.getpixel((2, 2)))
    canvas.paste(tile, ((side - tile.width) // 2, (side - tile.height) // 2))
    return canvas


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    source = Image.open(SRC).convert("RGB")

    index = 0
    for y0, y1 in ROWS:
        for x0, x1 in COLS:
            tile = source.crop((x0, y0, x1 + 1, y1 + 1))
            square_tile = square(tile)

            resized = square_tile.resize((SIZE, SIZE), Image.LANCZOS).convert("RGBA")
            resized.putalpha(rounded_alpha(SIZE, int(SIZE * CORNER_RATIO)))

            path = OUT / ("%s.png" % NAMES[index])
            resized.save(path, optimize=True)
            print("  %-12s %5d 字节  ← 原图 %dx%d"
                  % (path.name, path.stat().st_size, tile.width, tile.height))
            index += 1

    print("\n输出目录:", OUT)
    print("注意：pdf.png 用的是 Adobe Acrobat 的标志。自用没问题，"
          "但如果这个项目要公开分发，建议换成一个通用文档图标。")


if __name__ == "__main__":
    main()