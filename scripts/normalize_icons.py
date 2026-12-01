"""从用户给的 AI 出图里生成 app 图标（favicon / PWA / apple-touch）。

**导航栏图标不在这里生成了** —— 它们已经改成矢量（web/src/icons.ts），
这样能跟着 13 套配色变色。这个脚本只负责"位图必须存在"的那几个位置：
favicon.ico、PWA 192/512、maskable、apple-touch-icon。

原始素材的问题（@C:\\Users\\31243\\Desktop\\图标）：
- 尺寸 1254² / 1536×1024 / 1774×887，都不是图标规格
- 6/8 张没有透明通道，自带纯黑方底
- 单张 0.8~1.5 MB

这个脚本做的事：
1. 按"和角落颜色的差异"裁掉空白画布
2. 方形化 + 按 22.5% 圆角挖透明（圆角之外的黑底去掉）
3. 导出标准尺寸

踩过的坑：不能"扫第一行非黑像素"来估圆角 —— 瓷砖底色 (0,3,16) 和外部
黑底 (1,1,9) 几乎一样黑，扫出来永远是 0~8，掩膜只切掉几个像素，
四周黑边全留着。所以直接按比例取 22.5%（接近 iOS squircle）。
"""

import pathlib

from PIL import Image, ImageChops, ImageDraw

SRC = pathlib.Path(r"C:\Users\31243\Desktop\图标")
PUBLIC = pathlib.Path("D:/NexLoad/web/public")
# 界面里直接用的那份（侧边栏品牌图标）
ICON_ASSET = pathlib.Path("D:/NexLoad/web/src/assets/app-icon.png")

APP_SOURCE = SRC / "app图标" / "蓝青渐变玻璃质感字母N图标.png"

# 瓷砖圆角约占边长 22~24%（AI 出图的常见值，也和 iOS squircle 接近）
CORNER_RATIO = 0.225


def crop_to_content(img):
    """按"和角落颜色的差异"裁掉空白画布。"""
    rgb = img.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    diff = ImageChops.difference(rgb, background).convert("L")
    box = diff.point(lambda v: 255 if v > 12 else 0).getbbox()
    return img.crop(box) if box else img


def rounded_mask(size, radius):
    """圆角矩形遮罩，用来把瓷砖四角的黑边挖成透明。"""
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1],
                                           radius=radius, fill=255)
    return mask


def build_app_icons():
    tile = crop_to_content(Image.open(APP_SOURCE).convert("RGB"))

    # 方形化（内容框本身接近正方形，补齐到长边）
    side = max(tile.size)
    square = Image.new("RGB", (side, side), tile.getpixel((2, 2)))
    square.paste(tile, ((side - tile.width) // 2, (side - tile.height) // 2))

    radius = int(side * CORNER_RATIO)
    print("  app 图标: 裁后 %dx%d，圆角半径 %d（%.1f%%）"
          % (side, side, radius, CORNER_RATIO * 100))

    transparent = square.convert("RGBA")
    transparent.putalpha(rounded_mask(side, radius))

    # 1) 透明底版本（浏览器标签、PWA）
    for size in (512, 192):
        transparent.resize((size, size), Image.LANCZOS).save(
            PUBLIC / ("icon-%d.png" % size), optimize=True)

    # 2) apple-touch 必须不透明：iOS 会自己切圆角，透明区域会变黑
    opaque = Image.new("RGBA", square.size, square.getpixel((side // 2, side // 2)) + (255,))
    opaque.paste(square, (0, 0))
    opaque.resize((180, 180), Image.LANCZOS).convert("RGB").save(
        PUBLIC / "apple-touch-icon.png", optimize=True)

    # 3) maskable：图案缩到 60% 居中，四周留安全区（Android 会裁成圆形或多边形）
    maskable = Image.new("RGB", (512, 512), square.getpixel((2, 2)))
    inner = square.resize((int(512 * 0.6), int(512 * 0.6)), Image.LANCZOS)
    maskable.paste(inner, ((512 - inner.width) // 2, (512 - inner.height) // 2))
    maskable.save(PUBLIC / "icon-maskable-512.png", optimize=True)

    # 4) favicon.ico（多尺寸，PIL 会写成多帧）
    transparent.resize((256, 256), Image.LANCZOS).save(
        PUBLIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])

    # 5) 界面里用的那份（侧边栏左上角的品牌图标，显示 30px）。
    #    单独放 src/assets 而不是复用 public/icon-192.png：public 里的文件
    #    不进构建哈希，而且 192 那张有 35 KB —— 侧边栏只要 128 就够。
    ICON_ASSET.parent.mkdir(parents=True, exist_ok=True)
    transparent.resize((128, 128), Image.LANCZOS).save(ICON_ASSET, optimize=True)

    print("  → icon-512 / icon-192 / icon-maskable-512 / apple-touch-icon "
          "/ favicon.ico / assets/app-icon.png")


if __name__ == "__main__":
    build_app_icons()
    for path in sorted(PUBLIC.glob("icon*")) + sorted(PUBLIC.glob("apple-touch*")) \
            + sorted(PUBLIC.glob("favicon*")):
        print("  %-24s %6.1f KB" % (path.name, path.stat().st_size / 1024))