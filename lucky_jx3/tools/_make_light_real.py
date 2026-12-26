# -*- coding: utf-8 -*-
"""真实景（B站游戏录屏抽帧）→ 浅色门派底图 sect_bg/light/<拼音>.jpg

亮图处理和侠迹那张暗图相反，不走反相/去雾：
  cover 裁 16:9 → 降饱和 → 提亮压平动态范围 → 与纸色混合 → 门派色柔光 → 轻锐化
目的是让画面「退成纸面上的一层淡影」，字压上去还读得清。

用法：
  python _make_light_real.py --sect 纯阳 --src D:/tmp/jx3vid/h_01.jpg
  python _make_light_real.py --sect 纯阳 --src ... --alpha 0.50 --crop-x 0.5 --out x.jpg
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageFilter

PAPER = np.array([247, 244, 237], dtype=np.float32)

# 门派 → (拼音, 门派主色)
SECTS = {
    "纯阳": ("chunyang", (47, 92, 140)),
    "长歌": ("changge", (44, 97, 99)),
    "万花": ("wanhua", (78, 58, 106)),
    "少林": ("shaolin", (150, 96, 36)),
    "七秀": ("qixiu", (170, 78, 96)),
}

HERE = os.path.dirname(os.path.abspath(__file__))


def cover_169(im, crop_x=0.5):
    """按 16:9 裁切（源更宽就裁左右），crop_x 控制取景重心 0~1。"""
    w, h = im.size
    tw, th = (h * 16 // 9, h) if w / h > 16 / 9 else (w, w * 9 // 16)
    x0 = int(max(0, min(w - tw, (w - tw) * crop_x)))
    y0 = int((h - th) * 0.5)
    return im.crop((x0, y0, x0 + tw, y0 + th))


def to_paper(rgb, lo=0.66, gamma=1.0, sat_gain=1.8, tint=0.06, force=None):
    """把实景压到纸面层次：亮度映射到 [lo,1] 再补饱和度。

    直接与纸色插值会把彩度等比冲掉（长歌的桃花、纯阳的蓝调全变灰），
    所以只压亮度、不压色：先抬暗部到 lo，再用 HSV 提饱和把颜色找回来。
    """
    x = np.clip(rgb, 0, 255) / 255.0
    if gamma != 1.0:
        x = np.power(x, gamma)
    x = lo + (1.0 - lo) * x
    im = Image.fromarray(np.clip(x * 255, 0, 255).astype(np.uint8))
    if sat_gain != 1.0:
        h, s, v = im.convert("HSV").split()
        s = s.point(lambda p: min(255, int(p * sat_gain)))
        im = Image.merge("HSV", (h, s, v)).convert("RGB")
    a = np.asarray(im, dtype=np.float32)
    if force is not None and tint:
        f = np.array(force, dtype=np.float32)
        a = a * (1 - tint) + f * tint
    return a


def make(src, force, size=(1920, 1080), lo=0.66, sat=1.8, tint=0.06,
         gamma=1.0, sharp=55, crop_x=0.5):
    """lo = 暗部亮度下限（越小越淡）；sat = 饱和增益；tint = 门派色柔光。"""
    im = Image.open(src).convert("RGB")
    im = cover_169(im, crop_x).resize(size, Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32)
    out = to_paper(a, lo=lo, gamma=gamma, sat_gain=sat, tint=tint, force=force)
    im = Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))
    if sharp:
        im = im.filter(ImageFilter.UnsharpMask(radius=1.6, percent=sharp, threshold=3))
    return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sect", required=True)
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--lo", type=float, default=0.66)
    ap.add_argument("--sat", type=float, default=1.8)
    ap.add_argument("--crop-x", type=float, default=0.5)
    ap.add_argument("--size", default="1920x1080")
    a = ap.parse_args()
    w, h = [int(v) for v in a.size.lower().split("x")]
    py, force = SECTS[a.sect]
    img = make(a.src, force, (w, h), lo=a.lo, sat=a.sat, crop_x=a.crop_x)
    out = a.out or os.path.join(HERE, "sect_bg", "light", py + ".jpg")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    img.save(out, quality=92, optimize=True)
    print("saved", out, img.size, round(os.path.getsize(out) / 1024), "KB")


if __name__ == "__main__":
    main()
