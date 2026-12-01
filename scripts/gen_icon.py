#!/usr/bin/env python3
"""Generate a 180x180 apple-touch-icon (vinyl record) with zero dependencies."""
import math, struct, zlib, sys

W = H = 180
CX = CY = 90.0
R = 80.0          # record radius
LABEL = 30.0      # center label radius
HOLE = 4.5        # spindle hole radius

# brand gradient endpoints: mint -> violet
C1 = (0, 224, 164)
C2 = (123, 108, 255)


def clamp(v):
    return 0 if v < 0 else 255 if v > 255 else int(v)


def lerp(a, b, t):
    return a + (b - a) * t


BG = "dark"          # dark：深色背景（网页/桌面图标）；gradient：薄荷→紫色渐变（小尺寸更醒目）
SCALE = 1.0          # 唱片占画布比例，安卓自适应图标前景用 0.72
ALPHA = False        # True 时背景透明（给安卓前景层用）


def _pixel(x, y):
    dx, dy = x - CX, y - CY
    d = math.hypot(dx, dy) / SCALE
    ang = math.atan2(dy, dx)

    if BG == "gradient":
        # 对角渐变底色，缩到 48px 也认得出是黑胶
        t = min(1.0, max(0.0, ((x + y) / (2.0 * W) - 0.08) / 0.84))
        bg = tuple(lerp(C1[i], C2[i], t) for i in range(3))
    else:
        # background: subtle radial glow on near-black
        bg_t = min(1.0, d / 130.0)
        bg = tuple(lerp(20, 8, bg_t) for _ in range(3))

    if d >= R:
        return None if ALPHA else tuple(clamp(c) for c in bg)

    # vinyl grooves: concentric rings with a soft conic sheen
    groove = 20 + 5 * math.sin(d * 1.05) + 2 * math.sin(d * 0.35)
    sheen = 26 * (max(0.0, math.cos(ang - 0.65)) ** 10)
    shade = -14 * (max(0.0, math.cos(ang - 0.65 - math.pi)) ** 6)
    v = clamp(groove + sheen + shade - 12 * (d / R))
    rgb = [v, v, v + 3]

    if d <= LABEL:
        if BG == "gradient":
            # 渐变底色时用白标签，缩到 48px 也能一眼看出是唱片
            t = min(1.0, max(0.0, ((dx + dy) / (2 * LABEL) + 0.5)))
            rgb = [lerp(236, 252, t) for _ in range(3)]
            edge = 1.0 - 0.14 * (d / LABEL)
            rgb = [c * edge for c in rgb]
        else:
            # center label gradient
            t = min(1.0, max(0.0, ((dx + dy) / (2 * LABEL) + 0.5)))
            rgb = [lerp(C1[i], C2[i], t) for i in range(3)]
            # label ring shading
            edge = 1.0 - 0.18 * (d / LABEL)
            rgb = [c * edge for c in rgb]
        if d <= HOLE:
            rgb = [12, 12, 18]

    return tuple(clamp(c) for c in rgb)


def pixel(x, y):
    rgb = _pixel(x, y)
    if rgb is None:
        return (0, 0, 0, 0)
    if ALPHA:
        return (rgb[0], rgb[1], rgb[2], 255)
    return rgb


def set_bg(mode):
    global BG
    BG = mode


def set_alpha(on):
    global ALPHA
    ALPHA = on


def set_scale(value):
    global SCALE
    SCALE = value


def render(size=W, ss=2):
    """渲染 size×size 的 PNG 字节；ss 倍超采样后降采样，缩小时边缘更干净。"""
    n = size * ss
    k = W / float(n)                      # 采样坐标换算回 180 的设计空间
    grid = []
    for y in range(n):
        yy = (y + 0.5) * k
        grid.append([pixel((x + 0.5) * k, yy) for x in range(n)])

    raw = bytearray()
    for y in range(size):
        raw.append(0)                     # PNG filter: none
        for x in range(size):
            r = g = b = 0
            for dy in range(ss):
                for dx in range(ss):
                    p = grid[y * ss + dy][x * ss + dx]
                    r += p[0]
                    g += p[1]
                    b += p[2]
            cnt = ss * ss
            if ALPHA:
                a = 0
                for dy in range(ss):
                    for dx in range(ss):
                        a += grid[y * ss + dy][x * ss + dx][3]
                raw.extend((r // cnt, g // cnt, b // cnt, a // cnt))
            else:
                raw.extend((r // cnt, g // cnt, b // cnt))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6 if ALPHA else 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    return png


def main(out, size=W):
    png = render(size)
    with open(out, "wb") as f:
        f.write(png)
    print(f"wrote {out} ({len(png)} bytes)")


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="生成黑胶图标 PNG")
    ap.add_argument("out", nargs="?", default="apple-touch-icon.png")
    ap.add_argument("--size", type=int, default=W, help="边长像素，默认 180")
    ap.add_argument("--bg", default="dark", choices=["dark", "gradient"],
                    help="dark 深色底 / gradient 渐变底（小图标更醒目）")
    ap.add_argument("--scale", type=float, default=1.0, help="唱片占画布比例，默认 1.0")
    ap.add_argument("--alpha", action="store_true", help="背景透明（安卓前景层）")
    a = ap.parse_args()
    set_bg(a.bg)
    set_scale(a.scale)
    set_alpha(a.alpha)
    main(a.out, a.size)

