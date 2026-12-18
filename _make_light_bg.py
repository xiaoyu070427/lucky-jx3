# -*- coding: utf-8 -*-
"""自制门派浅色背景：拆出"实景结构层" + 门派徽标 + 门派色打光

侠迹那张图本身就是"实景 + 门派 logo 水印 + 门派色打光"，
所以实景并不是没有，它就在图里——只是被压暗加雾盖住了。
这里把结构层拆出来重新打光，logo 和光都换成我们自己的，
颜色/浓度/光位全部可调，20 个门派一套参数出图。

用法：
  python _make_light_bg.py --sect 万花 --out _shots/mk_wanhua.jpg
"""
import argparse
import os
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PAPER = np.array([247, 244, 237], dtype=np.float32) / 255.0

# 门派：拼音 / 徽标文件 / 门派色
SECTS = {
    "万花": ("wanhua", "万花.png", (78, 58, 106)),
    "纯阳": ("chunyang", "纯阳.png", (47, 92, 140)),
    "少林": ("shaolin", "少林.png", (150, 96, 36)),
    "七秀": ("qixiu", "七秀.png", (168, 74, 112)),
    "天策": ("tiance", "天策.png", (150, 46, 40)),
    "藏剑": ("cangjian", "藏剑.png", (150, 122, 40)),
    "五毒": ("wudu", "五毒.png", (92, 60, 130)),
    "唐门": ("tangmen", "唐门.png", (46, 92, 92)),
    "明教": ("mingjiao", "明教.png", (170, 96, 30)),
    "丐帮": ("gaibang", "丐帮.png", (120, 92, 46)),
    "苍云": ("cangyun", "苍云.png", (70, 82, 96)),
    "长歌": ("changge", "长歌.png", (56, 104, 104)),
    "霸刀": ("badao", "霸刀.png", (110, 60, 44)),
    "蓬莱": ("penglai", "蓬莱.png", (46, 110, 130)),
    "凌雪阁": ("lingxuege", "凌雪阁.png", (56, 64, 96)),
    "衍天宗": ("yantianzong", "衍天宗.png", (100, 66, 120)),
    "北天药宗": ("beitianyaozong", "药宗.png", (86, 110, 60)),
    "万灵山庄": ("wanlingshanzhuang", "万灵山庄.png", (120, 96, 56)),
    "刀宗": ("daozong", "刀宗.png", (74, 86, 94)),
    "段氏": ("duanshi", "段氏.png", (120, 80, 60)),
}
SECT_BG = r"E:/Program Files/xiaji/current/Assets/Sects/%s/background.jpg"
LOGO_DIR = r"D:/WorkBuddy/workspace/辛启昌/jx3_v204/school_icons/clean2x"


def gblur(a, sigma):
    u8 = Image.fromarray(np.clip(a * 255, 0, 255).astype(np.uint8))
    return np.asarray(u8.filter(ImageFilter.GaussianBlur(sigma)), dtype=np.float32) / 255.0


def structure(rgb):
    """去雾 + Retinex：把雾压掉，得到实景的形体/纹理"""
    dark = rgb.min(axis=2)
    d = Image.fromarray((dark * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(9))
    dmin = np.asarray(d, dtype=np.float32) / 255.0
    A = np.percentile(rgb.reshape(-1, 3), 99.0, axis=0)
    t = np.clip(1.0 - 0.90 * dmin / max(float(A.min()), 1e-3), 0.10, 1.0)[..., None]
    rgb = np.clip((rgb - A) / t + A, 0, 1)
    g = gblur(rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114, 1.0)
    b = gblur(g, 25)
    r = np.log(g + 0.03) - np.log(b + 0.03)
    lo, hi = np.percentile(r, 1), np.percentile(r, 99)
    return np.clip((r - lo) / (hi - lo + 1e-6), 0, 1)


def tint(st, force, maxT=0.44, gamma=1.0):
    """结构 → 纸色底 + 门派色，结构越强的地方门派色越重"""
    tt = (maxT * st ** gamma)[..., None]
    return PAPER * (1 - tt) + (np.array(force, dtype=np.float32) / 255.0) * tt


def color_light(h, w, force, cx=0.22, cy=0.05, r=0.95, strength=0.10):
    """门派色径向打光：模拟从画面上方照下来的一束色光"""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx / w) - cx) ** 2 + ((yy / h) - cy) ** 2) / r
    k = np.clip(1 - d, 0, 1) ** 2.0 * strength
    return k[..., None] * (np.array(force, dtype=np.float32) / 255.0)


def beam_light(h, w, force, strength=0.10, center=0.28, width=0.16, slope=0.75):
    """斜向光柱：从左上打到右下的一条宽带，给画面一个明确光源"""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = (xx / w) * slope + (yy / h) * (1 - slope)
    k = np.exp(-((u - center) / width) ** 2) * strength
    return k[..., None] * (np.array(force, dtype=np.float32) / 255.0)


def apply_logo(img, logo_path, force, height_ratio=0.52, alpha=0.16, cx=0.5, cy=0.46):
    """门派徽标做水印/印章：嵌进画面，像刻在场景里的印记"""
    if not os.path.exists(logo_path):
        return img
    W, H = img.size
    lg = Image.open(logo_path).convert("RGBA")
    th = int(H * height_ratio)
    tw = int(lg.width * th / lg.height)
    lg = lg.resize((tw, th), Image.LANCZOS)
    # 徽标统一染成门派色，再按 alpha 叠
    arr = np.asarray(lg, dtype=np.float32)
    rgb = arr[..., :3] / 255.0
    a = (arr[..., 3:] / 255.0) * alpha
    # 只保留徽标的不透明形状，颜色压成门派色
    tint_rgb = np.array(force, dtype=np.float32) / 255.0
    out = np.asarray(img, dtype=np.float32) / 255.0
    x0, y0 = int(W * cx - tw / 2), int(H * cy - th / 2)
    x0 = max(0, min(x0, W - tw))
    y0 = max(0, min(y0, H - th))
    sub = out[y0:y0 + th, x0:x0 + tw]
    k = a * np.clip(rgb.mean(axis=2, keepdims=True) + 0.35, 0, 1)
    sub[:] = sub * (1 - k) + tint_rgb * k
    out[y0:y0 + th, x0:x0 + tw] = sub
    return Image.fromarray(np.clip(out * 255, 0, 255).astype(np.uint8))


def vignette(img, strength=0.45):
    W, H = img.size
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).ellipse([-W * 0.26, -H * 0.40, W * 1.26, H * 1.40], fill=255)
    m = m.filter(ImageFilter.GaussianBlur(W * 0.10)).point(lambda x: int(255 - (255 - x) * strength))
    return Image.composite(img, Image.new("RGB", (W, H), tuple(int(c * 255) for c in PAPER)), m)


def grain(img):
    W, H = img.size
    d = ImageDraw.Draw(img, "RGBA")
    for y in range(0, H, 4):
        d.line([(0, y), (W, y)], fill=(120, 108, 90, 6))
    return img


def make(sect, size=(1600, 900), maxT=0.44, logo=True, light=0.10,
         logo_alpha=0.16, smooth=8.0, sharp=1.5):
    pinyin, logo_file, force = SECTS[sect]
    im = Image.open(SECT_BG % pinyin).convert("RGB").resize(size, Image.LANCZOS)
    rgb = np.asarray(im, dtype=np.float32) / 255.0
    st = structure(rgb)
    # 只留大形：碎纹理（石面麻点、枝叶末梢）压掉，否则铺满界面很吵
    if smooth:
        st = gblur(st, smooth)
    st = st ** sharp
    out = tint(st, force, maxT)
    out = np.clip(out + color_light(size[1], size[0], force, strength=light), 0, 1)
    out = np.clip(out + beam_light(size[1], size[0], force, strength=light * 0.9), 0, 1)
    img = Image.fromarray((out * 255).astype(np.uint8))
    if logo:
        img = apply_logo(img, os.path.join(LOGO_DIR, logo_file), force,
                         height_ratio=0.60, alpha=logo_alpha)
    img = vignette(img)
    return grain(img)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sect", default="万花")
    ap.add_argument("--out", default="")
    ap.add_argument("--maxt", type=float, default=0.44)
    ap.add_argument("--size", default="1600x900")
    ap.add_argument("--desc", default="")
    ap.add_argument("--smooth", type=float, default=8.0)
    ap.add_argument("--sharp", type=float, default=1.5)
    ap.add_argument("--nologo", action="store_true")
    a = ap.parse_args()
    w, h = [int(v) for v in a.size.lower().split("x")]
    img = make(a.sect, (w, h), a.maxt, not a.nologo,
               smooth=a.smooth, sharp=a.sharp)
    out = a.out or ("_shots/mk_%s.jpg" % SECTS[a.sect][0])
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    img.save(out, quality=90)
    print("saved", out, img.size)


if __name__ == "__main__":
    main()
