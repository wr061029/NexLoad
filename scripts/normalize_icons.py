"""把用户给的图标规范成"能用"的资源。

输入  C:\\Users\\31243\\Desktop\\图标\\
输出  web/public/            favicon / PWA / apple-touch
      web/src/assets/icons/  导航栏线稿（透明底、统一画布、统一视觉重量）

规范化的具体做法（都在代码里写清了原因）：
1. 所有输出都是**正方形 + 透明底**（PWA/apple-touch 用不透明底，见下）
2. 先按"和角落颜色的差异"裁掉 AI 出图的大片空白画布
3. 瓷砖边框亮度约 95、线稿是 255 → alpha 以 120 为界，天然去掉边框和底色
4. 每个 glyph 按自身包围盒缩放并居中到同一画布，视觉重量才一致
   （直接用原图缩小的话，有的图标只占 11px、有的占 20px）
5. 文件类型那张按用户要求先不动
"""

import pathlib

from PIL import Image, ImageChops, ImageDraw

SRC = pathlib.Path(r"C:\Users\31243\Desktop\图标")
PUBLIC = pathlib.Path("D:/NexLoad/web/public")
ICONS = pathlib.Path("D:/NexLoad/web/src/assets/icons")

# 线稿亮度阈值：瓷砖边框约 95，白色线稿 255
STROKE_FLOOR = 120

# 导航图标的画布尺寸与"内容占比"。96 是为了 24px 显示时正好 4 倍整数缩放
NAV_CANVAS = 96
NAV_FILL = 0.86


def crop_to_content(img):
    """按"和角落像素的差异"裁掉空白画布。"""
    rgb = img.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    diff = ImageChops.difference(rgb, background).convert("L")
    box = diff.point(lambda v: 255 if v > 12 else 0).getbbox()
    return img.crop(box) if box else img


def glyph_from_tile(path):
    """深底白线稿 → 透明底白线稿。

    alpha 用亮度线性换算，并把 120 以下全部归零：这样纯黑底和那条
    亮度约 95 的圆角边框都会消失，只留下线稿。
    """
    tile = crop_to_content(Image.open(path).convert("RGB"))
    out = Image.new("RGBA", tile.size)
    src = tile.load()
    dst = out.load()
    for y in range(tile.height):
        for x in range(tile.width):
            lum = max(src[x, y])
            if lum <= STROKE_FLOOR:
                dst[x, y] = (255, 255, 255, 0)
                continue
            alpha = min(255, int((lum - STROKE_FLOOR) * 255 / (255 - STROKE_FLOOR)))
            dst[x, y] = (255, 255, 255, alpha)
    return out


def normalize_glyph(img, canvas=NAV_CANVAS, fill=NAV_FILL):
    """裁到线稿自身包围盒，等比缩放到画布的 fill 比例，居中放。"""
    box = img.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if box:
        img = img.crop(box)

    target = int(canvas * fill)
    scale = min(target / img.width, target / img.height)
    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    img = img.resize(size, Image.LANCZOS)

    out = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    out.paste(img, ((canvas - size[0]) // 2, (canvas - size[1]) // 2), img)
    return out


def rounded_mask(size, radius):
    """圆角矩形遮罩，用来把瓷砖四角的黑边挖成透明。"""
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1],
                                           radius=radius, fill=255)
    return mask


# 瓷砖自己的圆角约占边长 22~24%（AI 出图的常见值）。
# 不能去"扫第一行非黑像素"来估：瓷砖底色 (0,3,16) 和外部黑底 (1,1,9) 几乎一样黑，
# 扫出来永远是 0~8，于是掩膜只切掉几个像素 —— 四周黑边全留着（踩过）。
CORNER_RATIO = 0.225


def build_app_icons():
    """N 图标 → favicon.ico / PWA / apple-touch。"""
    source = SRC / "app图标" / "蓝青渐变玻璃质感字母N图标.png"
    tile = crop_to_content(Image.open(source).convert("RGB"))

    # 方形化（内容框本身接近正方形，补齐到长边）
    side = max(tile.size)
    square = Image.new("RGB", (side, side), tile.getpixel((2, 2)))
    square.paste(tile, ((side - tile.width) // 2, (side - tile.height) // 2))

    # 圆角之外挖透明
    radius = int(side * CORNER_RATIO)
    print("  app 图标: 裁后 %dx%d，圆角半径 %d（%.1f%%）"
          % (side, side, radius, CORNER_RATIO * 100))

    transparent = square.convert("RGBA")
    transparent.putalpha(rounded_mask(side, radius))

    # 1) 透明底版本（浏览器标签、PWA）
    for size in (512, 192):
        transparent.resize((size, size), Image.LANCZOS).save(
            PUBLIC / ("icon-%d.png" % size), optimize=True)

    # 2) apple-touch 必须不透明（iOS 会自己切圆角，透明会变黑）
    opaque = Image.new("RGBA", (square.width, square.height),
                       square.getpixel((side // 2, side // 2)) + (255,))
    opaque.paste(square, (0, 0))
    opaque.resize((180, 180), Image.LANCZOS).convert("RGB").save(
        PUBLIC / "apple-touch-icon.png", optimize=True)

    # 3) maskable：图案缩到 60% 居中，四周留安全区（Android 会裁成圆形）
    maskable = Image.new("RGB", (512, 512), square.getpixel((2, 2)))
    inner = square.resize((int(512 * 0.6), int(512 * 0.6)), Image.LANCZOS)
    maskable.paste(inner, ((512 - inner.width) // 2, (512 - inner.height) // 2))
    maskable.save(PUBLIC / "icon-maskable-512.png", optimize=True)

    # 4) favicon.ico（多尺寸，PIL 会写成多帧）
    transparent.resize((256, 256), Image.LANCZOS).save(
        PUBLIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])

    print("  → icon-512 / icon-192 / icon-maskable-512 / apple-touch-icon / favicon.ico")


def build_nav_icons():
    """导航栏 5 张 + 图标集左边那个 → 统一的 96x96 透明线稿。"""
    ICONS.mkdir(parents=True, exist_ok=True)

    mapping = {
        "nav-overview.png": SRC / "导航栏" / "深色极简速度仪表盘图标.png",
        "nav-files.png": SRC / "导航栏" / "深色背景白色文件夹图标.png",
        "nav-remote.png": SRC / "导航栏" / "深色服务器文件夹传输图标.png",
        "nav-cloud.png": SRC / "导航栏" / "深色云端下载图标.png",
        "nav-settings.png": SRC / "导航栏" / "深色圆角方块齿轮图标.png",
    }

    for name, path in mapping.items():
        glyph = normalize_glyph(glyph_from_tile(path))
        glyph.save(ICONS / name, optimize=True)
        print("  %-20s %d 字节" % (name, (ICONS / name).stat().st_size))

    # 图标集：取左边那个（分界在 x=808~961 的空白带）
    sheet = Image.open(SRC / "导航栏" / "深色霓虹下载图标集.png").convert("RGBA")
    left = sheet.crop((0, 0, 808, sheet.height))
    # 先把透明底压到黑底再做同样的提线稿流程
    flattened = Image.new("RGB", left.size, (0, 0, 0))
    flattened.paste(left, (0, 0), left)

    buffer = ICONS / "_tmp.png"
    flattened.save(buffer)
    glyph = normalize_glyph(glyph_from_tile(buffer))
    buffer.unlink()

    glyph.save(ICONS / "nav-tasks.png", optimize=True)
    print("  %-20s %d 字节（图标集左边那个）"
          % ("nav-tasks.png", (ICONS / "nav-tasks.png").stat().st_size))


def build_preview():
    """出两张对照图：导航线稿在真实侧边栏底色上、app 图标各尺寸。"""
    background = (10, 17, 29)          # --bg-sidebar
    names = ["nav-overview.png", "nav-tasks.png", "nav-files.png",
             "nav-remote.png", "nav-cloud.png", "nav-settings.png"]

    sheet = Image.new("RGB", (560, 150), background)
    draw = ImageDraw.Draw(sheet)
    draw.text((14, 10), "24px 显示效果（背景 = 侧边栏 #0a111d）", fill=(140, 160, 190))
    x = 20
    for name in names:
        icon = Image.open(ICONS / name).convert("RGBA")
        small = icon.resize((24, 24), Image.LANCZOS)
        active = Image.new("RGBA", (36, 36), (59, 140, 255, 40))
        sheet.paste(active, (x - 6, 52), active)
        sheet.paste(small, (x, 58), small)
        x += 84

    big = Image.open(ICONS / "nav-tasks.png").convert("RGBA")
    sheet.paste(big.resize((64, 64), Image.LANCZOS), (20, 76), big.resize((64, 64), Image.LANCZOS))
    sheet.save(pathlib.Path(r"C:\Users\31243\AppData\Local\Temp\nexload-build\nav-normalized.png"))

    app = Image.open(PUBLIC / "icon-512.png").convert("RGBA")
    strip = Image.new("RGB", (560, 180), (18, 24, 34))
    draw = ImageDraw.Draw(strip)
    draw.text((14, 10), "app 图标：512 / 192 / 48 / 32 / 16", fill=(140, 160, 190))
    x = 20
    for size in (160, 96, 48, 32, 16):
        thumb = app.resize((size, size), Image.LANCZOS)
        strip.paste(thumb, (x, 60 + (160 - size) // 2), thumb)
        x += size + 18
    strip.save(pathlib.Path(r"C:\Users\31243\AppData\Local\Temp\nexload-build\app-normalized.png"))
    print("  预览图已生成（nav-normalized.png / app-normalized.png）")


print("=== app 图标 ===")
build_app_icons()
print("=== 导航栏图标 ===")
build_nav_icons()
print("=== 预览 ===")
build_preview()