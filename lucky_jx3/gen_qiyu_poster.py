# -*- coding: utf-8 -*-
"""
独立预览脚本：生成角色全奇遇「玄墨苍青 · 月夜江湖」水墨圈圈真实海报。
- 彻底告别暖黄底色：改为玄墨青岚 + 银月翠竹 + 远山云烟
- 不修改主程序任何文件
- 只读本机 qiyu_data.json / qiyu_img/*.jpg / %APPDATA%/JX3KeyMover 缓存
- 若本机有魔盒登录态，仅调用免费接口 BoxApi.done_achievements 读取已完成成就（不碰付费 JX3API）
- 奇遇图全部裁切为有机水墨圆徽（无长方形底卡），居中对称排布，无参差缺口
- 若放置 gen_img/qiyu_poster_bg.(png|jpg|jpeg|webp) 会自动优先铺底；否则程序绘制月夜青岚远山底图

用法：
    python gen_qiyu_poster.py
    python gen_qiyu_poster.py --role 萤惑守心
    python gen_qiyu_poster.py --role 萤惑守心 --out D:\\path\\to\\poster.png
"""
import argparse
import datetime
import json
import math
import os
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

try:
    import jx3box_api as BoxApi
except Exception:
    BoxApi = None

# ── 配色：「玄墨苍青 · 月夜江湖」（无黄底、高对比、微发光层次） ────────────
SKY_TOP = (15, 24, 31)          # 深夜玄青
SKY_MID = (34, 53, 62)          # 苍青岚雾
SKY_BOT = (14, 21, 27)          # 墨黛深底

TEXT_IVORY = (237, 240, 242)    # 月白主字
TEXT_SILVER = (182, 198, 206)   # 银岚辅字
TEXT_MUTED = (122, 140, 149)    # 幽青暗字
TEXT_LOCKED = (102, 118, 128)   # 未触发奇遇名

SEAL_RED = (184, 59, 50)        # 朱砂印（玄青底上更醒目）
GOLD_BRIGHT = (234, 205, 142)   # 绝世流金
GOLD_DEEP = (176, 138, 76)      # 暗金描边
JADE_RING = (158, 192, 198)     # 普通/宠物月银青环
MOON_GLOW = (214, 228, 235)     # 银月晕光


def _find_font(candidates, size):
    """按优先级查找 Windows 中文字体。"""
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for name in candidates:
        p = win_fonts / name
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                continue
        p2 = Path(name)
        if p2.is_file():
            try:
                return ImageFont.truetype(str(p2), size)
            except Exception:
                continue
    return ImageFont.load_default()


def load_fonts():
    brush_candidates = [
        "STXINGKA.TTF", "SIMKAI.TTF", "STKAITI.TTF",
        "FZSTK.TTF", "simkai.ttf", "STSONG.TTF", "simsun.ttc", "msyh.ttc"
    ]
    serif_candidates = [
        "STSONG.TTF", "SIMFANG.TTF", "simsun.ttc", "msyh.ttc", "simhei.ttf"
    ]
    ui_candidates = [
        "msyh.ttc", "msyhl.ttc", "simhei.ttf", "simsun.ttc"
    ]
    return {
        "title": _find_font(brush_candidates, 94),
        "section": _find_font(brush_candidates, 42),
        "subtitle": _find_font(serif_candidates, 24),
        "sec_count": _find_font(serif_candidates, 20),
        "name_big": _find_font(serif_candidates, 19),
        "name_mid": _find_font(serif_candidates, 16),
        "name_sm": _find_font(ui_candidates, 13),
        "seal": _find_font(brush_candidates, 28),
        "seal_sm": _find_font(brush_candidates, 18),
        "footer": _find_font(serif_candidates, 18),
    }


def load_qiyu_data():
    p = BASE_DIR / "qiyu_data.json"
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_role_data(target_role: str):
    """读取本机 char_card/cache.json 与魔盒免费已完成成就。"""
    cache_data = {}
    token = ""
    if BoxApi is not None:
        try:
            cache_path = BoxApi.data_dir() / "char_card" / "cache.json"
            if cache_path.is_file():
                cache_data = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"[提示] 读取本机名片缓存失败: {e}")
        try:
            token = BoxApi.load_token() or ""
        except Exception:
            token = ""

    matched_jid = ""
    matched_entry = {}
    role_name = target_role
    server_name = ""
    school_name = ""

    for jid, ent in (cache_data or {}).items():
        if not isinstance(ent, dict):
            continue
        ident = ent.get("identity") or ent.get("card") or {}
        if not isinstance(ident, dict):
            ident = {}
        rn = str(ident.get("roleName") or ident.get("name") or ent.get("name") or "")
        if rn == target_role or (target_role and target_role in rn):
            matched_jid = str(jid)
            matched_entry = ent
            role_name = rn or target_role
            server_name = str(ident.get("serverName") or ident.get("server") or ent.get("server") or "")
            school_name = str(ident.get("forceName") or ident.get("school") or ident.get("kungfuName") or ent.get("school") or "")
            break

    if not matched_jid and token and BoxApi is not None:
        try:
            roles = BoxApi.my_roles(token) or []
            for r in roles:
                rn = str(r.get("name") or r.get("roleName") or "")
                if rn == target_role or (target_role and target_role in rn):
                    matched_jid = str(r.get("jx3id") or r.get("ID") or "")
                    role_name = rn or target_role
                    server_name = str(r.get("server") or r.get("serverName") or "")
                    school_name = str(r.get("force") or r.get("school") or "")
                    break
        except Exception as e:
            print(f"[提示] 查询魔盒角色列表失败: {e}")

    ev_map = {}
    for e in (matched_entry.get("event") or []):
        if not isinstance(e, dict):
            continue
        nm = str(e.get("event") or "")
        if nm and ((e.get("time") or 0) > (ev_map.get(nm, {}).get("time") or 0) or nm not in ev_map):
            ev_map[nm] = e

    done_ids = set()
    if matched_jid and token and BoxApi is not None:
        try:
            print(f"[信息] 正在从魔盒免费接口读取「{role_name}」(jx3id={matched_jid}) 已完成成就...")
            for x in (BoxApi.done_achievements(token, matched_jid) or []):
                try:
                    done_ids.add(int(x))
                except (TypeError, ValueError):
                    pass
            print(f"[信息] 已读取成就数: {len(done_ids)}")
        except Exception as e:
            print(f"[提示] 读取魔盒成就失败: {e}")
    else:
        print(f"[提示] 未找到魔盒 token 或角色「{target_role}」jx3id（cache_ev={len(ev_map)}），"
              f"将仅使用本机 event 缓存判定已触发状态。")

    return {
        "jid": matched_jid,
        "name": role_name,
        "server": server_name,
        "school": school_name,
        "done_ids": done_ids,
        "ev_map": ev_map,
    }


def _lerp_rgb(c1, c2, t):
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def make_night_ink_bg(w: int, h: int, seed: int = 2026) -> Image.Image:
    """
    玄墨苍青 · 月夜江湖背景：
    若 gen_img/qiyu_poster_bg.(png|jpg|jpeg|webp) 存在，自动等比裁切铺底并叠加柔和暗青晕层以衬托圆徽；
    否则程序生成细腻苍青渐变 + 银月晕光 + 右上墨竹 + 底部远山云烟 + 微光星尘。
    """
    for ext in ("png", "jpg", "jpeg", "webp"):
        cand = BASE_DIR / "gen_img" / f"qiyu_poster_bg.{ext}"
        if cand.is_file():
            try:
                bg = Image.open(cand).convert("RGB")
                bg = ImageOps.fit(bg, (w, h), method=Image.Resampling.LANCZOS)
                # 中部柔和压暗一点，保证奇遇圆徽色彩通透突出
                veil = Image.new("RGBA", (w, h), (10, 18, 24, 92))
                return Image.alpha_composite(bg.convert("RGBA"), veil).convert("RGB")
            except Exception:
                pass

    rng = random.Random(seed)
    base = Image.new("RGB", (w, h), SKY_TOP)
    bd = ImageDraw.Draw(base)

    # 纵向三段渐变（玄青 → 苍青岚雾 → 墨黛）
    mid_y = int(h * 0.46)
    for y in range(h):
        if y <= mid_y:
            t = y / max(1, mid_y)
            c = _lerp_rgb(SKY_TOP, SKY_MID, t)
        else:
            t = (y - mid_y) / max(1, h - mid_y)
            c = _lerp_rgb(SKY_MID, SKY_BOT, t)
        bd.line([(0, y), (w, y)], fill=c)

    # 轻微水墨宣纸暗纹质感
    noise = Image.new("L", (w // 4, h // 4), 128)
    px = noise.load()
    for y in range(h // 4):
        for x in range(w // 4):
            px[x, y] = max(0, min(255, 128 + rng.randint(-14, 14)))
    noise = noise.resize((w, h), Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(1.5))
    tint = Image.new("RGB", (w, h), (52, 74, 84))
    base = Image.composite(tint, base, noise.point(lambda p: max(0, min(32, (p - 118) * 2))))

    fx = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fx)

    # 银月柔光（右上角）
    mx, my = int(w * 0.78), 165
    for rad, alpha in [(290, 12), (220, 18), (155, 28), (105, 42)]:
        fd.ellipse([mx - rad, my - rad, mx + rad, my + rad], fill=(*MOON_GLOW, alpha))
    moon_r = 74
    fd.ellipse([mx - moon_r, my - moon_r, mx + moon_r, my + moon_r], fill=(224, 235, 240, 195))

    # 淡淡流云掠过月轮
    cloud = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    cd = ImageDraw.Draw(cloud)
    for cx, cy, rx, ry, a in [
        (mx - 120, my + 48, 220, 26, 48),
        (mx + 60, my + 24, 175, 22, 42),
        (w * 0.25, h * 0.34, 340, 68, 18),
        (w * 0.72, h * 0.56, 360, 74, 16),
        (w * 0.50, h - 220, 680, 96, 36),
        (w * 0.28, h - 120, 460, 72, 44),
        (w * 0.78, h - 105, 490, 68, 42),
    ]:
        cd.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(138, 164, 174, a))
    cloud = cloud.filter(ImageFilter.GaussianBlur(34))

    # 右上墨竹剪影
    bamboo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bbd = ImageDraw.Draw(bamboo)
    for sx, lean, segs, lw, alpha in [
        (w - 115, -0.14, 5, 11, 138),
        (w - 220, -0.09, 4, 8, 95),
        (w - 48, -0.18, 4, 7, 110),
    ]:
        cx, cy = sx, -15
        for k in range(segs):
            nx = cx + int(lean * 96) + rng.randint(-6, 6)
            ny = cy + rng.randint(68, 94)
            bbd.line([(cx, cy), (nx, ny)], fill=(10, 16, 20, alpha), width=lw)
            bbd.line([(nx - lw, ny - 2), (nx + lw, ny + 2)], fill=(6, 11, 14, min(255, alpha + 25)), width=max(2, lw // 3))
            if k >= 1:
                for side in (-1, 1):
                    if rng.random() < 0.78:
                        ang = math.radians(150 + side * rng.randint(14, 50) if side < 0 else 210 + rng.randint(-28, 30))
                        leaf_len = rng.randint(52, 108)
                        tx = nx + int(math.cos(ang) * leaf_len)
                        ty = ny + int(math.sin(ang) * leaf_len * 0.62)
                        mx_l = (nx + tx) // 2 + rng.randint(-4, 4)
                        my_l = (ny + ty) // 2 + rng.randint(3, 10)
                        pts = [(nx, ny), (mx_l, my_l - rng.randint(5, 9)), (tx, ty), (mx_l, my_l + rng.randint(4, 8))]
                        bbd.polygon(pts, fill=(10, 16, 20, int(alpha * 0.9)))
            cx, cy = nx, ny
    bamboo = bamboo.filter(ImageFilter.GaussianBlur(0.8))

    # 底部三层远山墨影
    mtns = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    md = ImageDraw.Draw(mtns)
    for layer_h, amp, freq, phase, col in [
        (h - 270, 96, 0.0022, 0.4, (44, 64, 73, 105)),
        (h - 190, 74, 0.0031, 2.0, (24, 37, 45, 168)),
        (h - 110, 54, 0.0042, 4.1, (10, 17, 22, 215)),
    ]:
        pts = [(0, h)]
        for x in range(0, w + 20, 20):
            y = layer_h - int(
                amp * (0.55 * math.sin(x * freq + phase) + 0.30 * math.sin(x * freq * 2.1 + phase * 1.6) + 0.15 * math.cos(x * freq * 0.7))
            )
            pts.append((x, y))
        pts.append((w, h))
        md.polygon(pts, fill=col)
    mtns = mtns.filter(ImageFilter.GaussianBlur(1.5))

    # 星尘与淡金微光粒子
    stars = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars)
    for _ in range(180):
        sx = rng.randint(24, w - 24)
        sy = rng.randint(20, h - 24)
        sr = rng.choice([1, 1, 1, 2])
        if rng.random() < 0.25:
            col = (*GOLD_BRIGHT, rng.randint(45, 115))
        else:
            col = (*MOON_GLOW, rng.randint(35, 95))
        sd.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=col)

    out = Image.alpha_composite(base.convert("RGBA"), fx)
    out = Image.alpha_composite(out, cloud)
    out = Image.alpha_composite(out, mtns)
    out = Image.alpha_composite(out, bamboo)
    out = Image.alpha_composite(out, stars)

    # 四周极柔和暗角（无硬边框、无卷轴）
    vign = Image.new("L", (w, h), 0)
    vd = ImageDraw.Draw(vign)
    pad = int(min(w, h) * 0.10)
    vd.rectangle([pad, pad, w - pad, h - pad], fill=255)
    vign = vign.filter(ImageFilter.GaussianBlur(140))
    edge_dark = Image.new("RGB", (w, h), (8, 12, 16))
    return Image.composite(out.convert("RGB"), edge_dark, vign)


def load_ink_circle_asset():
    """读取项目自带 gen_img/ink_circle.png，转为浅银月/金墨可选外环遮罩。"""
    p = BASE_DIR / "gen_img" / "ink_circle.png"
    if not p.is_file():
        return None
    try:
        im = Image.open(p).convert("RGBA")
        corners = [im.getpixel((0, 0)), im.getpixel((im.width - 1, 0))]
        if all(c[3] > 240 and c[0] > 230 and c[1] > 230 and c[2] > 230 for c in corners):
            gray = im.convert("L")
            alpha = gray.point(lambda v: max(0, min(255, int((242 - v) * 1.45))))
            ink = Image.new("RGBA", im.size, (255, 255, 255, 0))
            ink.putalpha(alpha)
            return ink
        # 已有透明通道时提取 alpha 方便染色
        return im.split()[3]
    except Exception:
        return None


def make_organic_circle_mask(size: int, seed: int) -> Image.Image:
    """带轻微毛边起伏的圆形遮罩（无长方形边角）。"""
    rng = random.Random(seed)
    ss = size * 2
    mask = Image.new("L", (ss, ss), 0)
    d = ImageDraw.Draw(mask)
    cx = cy = ss / 2.0
    r_base = ss * 0.44
    phase1 = rng.uniform(0, math.tau)
    phase2 = rng.uniform(0, math.tau)
    pts = []
    steps = 96
    for i in range(steps):
        ang = math.tau * i / steps
        wobble = (
            math.sin(ang * 3 + phase1) * (ss * 0.007)
            + math.cos(ang * 5 + phase2) * (ss * 0.005)
            + rng.uniform(-ss * 0.002, ss * 0.002)
        )
        r = r_base + wobble
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    d.polygon(pts, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(1.2))
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def make_brush_ring(size: int, color_rgb, alpha_max: int, seed: int, thick_ratio: float = 0.032) -> Image.Image:
    """程序绘制自然毛笔水墨/流金圆环（起笔收笔轻重起伏）。"""
    rng = random.Random(seed + 101)
    ss = size * 2
    ring = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(ring)
    cx = cy = ss / 2.0
    r_base = ss * 0.450
    phase = rng.uniform(0, math.tau)
    steps = 120
    pts = []
    for i in range(steps + 1):
        ang = math.tau * i / steps
        r = r_base + math.sin(ang * 4 + phase) * (ss * 0.008) + math.cos(ang * 7 - phase) * (ss * 0.004)
        pts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))

    base_w = max(2, int(ss * thick_ratio))
    for i in range(steps):
        ang_norm = i / steps
        w_var = int(base_w * (0.68 + 0.50 * (0.5 + 0.5 * math.sin(ang_norm * math.tau * 2 + phase))))
        a_var = int(alpha_max * (0.62 + 0.38 * (0.5 + 0.5 * math.cos(ang_norm * math.tau + phase))))
        d.line([pts[i], pts[i + 1]], fill=(*color_rgb, a_var), width=max(1, w_var))

    ring = ring.filter(ImageFilter.GaussianBlur(0.8))
    return ring.resize((size, size), Image.Resampling.LANCZOS)


def make_medallion(img_path: Path, size: int, is_done: bool, kind: str, seed: int, ink_alpha_asset=None) -> Image.Image:
    """无长方形底卡的水墨发光圆徽（玄墨苍青夜色上像温润玉佩/漆画）。"""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    art_size = int(size * 0.86)
    art_offset = (size - art_size) // 2

    # 1. 已触发的柔和外光晕（绝世用淡金辉，普通用清岚微光）
    if is_done:
        halo_r = int(size * 0.48)
        halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        c = size // 2
        glow_rgb = GOLD_BRIGHT if kind == "perfect" else JADE_RING
        glow_alpha = 68 if kind == "perfect" else 34
        hd.ellipse([c - halo_r, c - halo_r, c + halo_r, c + halo_r], fill=(*glow_rgb, glow_alpha))
        halo = halo.filter(ImageFilter.GaussianBlur(max(4, size // 12)))
        canvas.alpha_composite(halo)

    # 2. 画作裁切入有机圆形
    if img_path.is_file():
        try:
            art = Image.open(img_path).convert("RGB")
            art = ImageOps.fit(art, (art_size, art_size), method=Image.Resampling.LANCZOS, centering=(0.5, 0.40))
            if is_done:
                art = ImageEnhance.Color(art).enhance(1.12)
                art = ImageEnhance.Contrast(art).enhance(1.06)
                art = ImageEnhance.Brightness(art).enhance(1.04)
            else:
                # 未触发：冷黛灰蓝剪影，自然沉入夜岚
                gray = ImageOps.grayscale(art).convert("RGB")
                art = Image.blend(gray, Image.new("RGB", gray.size, (32, 46, 54)), 0.62)
                art = ImageEnhance.Contrast(art).enhance(0.85)
        except Exception:
            art = Image.new("RGB", (art_size, art_size), (38, 52, 60) if not is_done else (120, 110, 95))
    else:
        art = Image.new("RGB", (art_size, art_size), (38, 52, 60) if not is_done else (120, 110, 95))

    mask = make_organic_circle_mask(art_size, seed)
    if not is_done:
        mask = mask.point(lambda p: int(p * 0.66))

    art_rgba = art.convert("RGBA")
    art_rgba.putalpha(mask)
    canvas.alpha_composite(art_rgba, (art_offset, art_offset))

    # 3. 外圈水墨/流金环
    if is_done and kind == "perfect":
        if ink_alpha_asset is not None:
            a_img = ink_alpha_asset if ink_alpha_asset.mode == "L" else ink_alpha_asset.split()[3]
            a_img = a_img.resize((size, size), Image.Resampling.LANCZOS).point(lambda v: int(v * 0.72))
            gold_ring = Image.new("RGBA", (size, size), (*GOLD_BRIGHT, 0))
            gold_ring.putalpha(a_img)
            gold_ring = gold_ring.rotate((seed * 37) % 360, resample=Image.Resampling.BICUBIC)
            canvas.alpha_composite(gold_ring)
        canvas.alpha_composite(make_brush_ring(size, GOLD_BRIGHT, 220, seed, thick_ratio=0.028))
        canvas.alpha_composite(make_brush_ring(size, GOLD_DEEP, 150, seed + 55, thick_ratio=0.015))
    elif is_done:
        ring_col = JADE_RING if kind == "normal" else (146, 174, 180)
        ring_alpha = 185 if kind == "normal" else 155
        thick = 0.026 if kind == "normal" else 0.022
        canvas.alpha_composite(make_brush_ring(size, ring_col, ring_alpha, seed, thick_ratio=thick))
    else:
        canvas.alpha_composite(make_brush_ring(size, (108, 128, 138), 72, seed, thick_ratio=0.018))

    return canvas


def draw_seal(draw: ImageDraw.ImageDraw, x: int, y: int, box_size: int, text: str, font):
    draw.rounded_rectangle([x, y, x + box_size, y + box_size], radius=4, fill=SEAL_RED)
    draw.rounded_rectangle([x + 2, y + 2, x + box_size - 2, y + box_size - 2], radius=3,
                           outline=(235, 168, 154, 120), width=1)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text((x + (box_size - tw) / 2 - bbox[0], y + (box_size - th) / 2 - bbox[1]),
              text, font=font, fill=(246, 238, 228))


def draw_section_header(draw: ImageDraw.ImageDraw, cx_left: int, cx_right: int, sy: int, label: str, count_str: str, fonts, accent_rgb):
    """居中对称的装饰性分区标题：渐隐细线 — ◆ 绝世 15/19 ◆ — 渐隐细线。"""
    mid_x = (cx_left + cx_right) // 2
    lb = draw.textbbox((0, 0), label, font=fonts["section"])
    lw = lb[2] - lb[0]
    cb = draw.textbbox((0, 0), count_str, font=fonts["sec_count"])
    cw_txt = cb[2] - cb[0]

    gap = 14
    block_w = lw + gap + cw_txt
    bx = mid_x - block_w // 2

    # 标题 + 小号进度
    draw.text((bx - lb[0], sy), label, font=fonts["section"], fill=TEXT_IVORY)
    draw.text((bx + lw + gap - cb[0], sy + 18), count_str, font=fonts["sec_count"], fill=accent_rgb)

    # 左右细装饰线 + 小菱形
    line_y = sy + 28
    pad = 24
    # 左线
    lx1, lx2 = cx_left + 16, bx - pad
    if lx2 > lx1:
        draw.line([(lx1, line_y), (lx2, line_y)], fill=(*accent_rgb, 110), width=1)
        draw.polygon([(lx2, line_y - 4), (lx2 + 4, line_y), (lx2, line_y + 4), (lx2 - 4, line_y)], fill=(*accent_rgb, 200))
    # 右线
    rx1, rx2 = bx + block_w + pad, cx_right - 16
    if rx2 > rx1:
        draw.line([(rx1, line_y), (rx2, line_y)], fill=(*accent_rgb, 110), width=1)
        draw.polygon([(rx1, line_y - 4), (rx1 + 4, line_y), (rx1, line_y + 4), (rx1 - 4, line_y)], fill=(*accent_rgb, 200))


def render_poster(role_name: str, out_path: Path):
    rows = load_qiyu_data()
    role = load_role_data(role_name)
    done_ids = role["done_ids"]
    ev_map = role["ev_map"]
    ink_alpha_asset = load_ink_circle_asset()

    groups = {"perfect": [], "normal": [], "pet": []}
    for r in rows:
        k = r.get("kind") or "normal"
        if k not in groups:
            continue
        nm = str(r.get("name") or "")
        e = ev_map.get(nm) or {}
        ts = int(e.get("time") or 0)
        is_done = (r.get("ach") in done_ids) or (e.get("status") == 1) or bool(ts)
        groups[k].append((r, is_done, ts))

    for k in groups:
        groups[k].sort(key=lambda x: (0 if x[1] else 1, -x[2], str(x[0].get("name") or "")))

    total_all = sum(len(v) for v in groups.values())
    done_all = sum(sum(1 for x in v if x[1]) for v in groups.values())
    pct = (done_all / total_all * 100.0) if total_all else 0.0

    # ── 画布尺寸与对称排版（宠物 85 = 17×5 零缺口，绝世/普通末行居中） ──
    W = 1520
    MX = 72
    CW = W - MX * 2

    specs = [
        ("perfect", "绝世", 148, 7,  24, 38, "name_big", GOLD_BRIGHT),
        ("normal",  "普通", 98,  11, 14, 30, "name_mid", JADE_RING),
        ("pet",     "宠物", 68,  17, 10, 24, "name_sm",  JADE_RING),
    ]

    header_h = 300
    footer_h = 116
    cur_y = header_h
    section_boxes = []
    for key, label, dia, cols, row_gap_label, row_gap_next, font_key, accent_rgb in specs:
        items = groups[key]
        if not items:
            continue
        rows_cnt = math.ceil(len(items) / cols)
        sec_title_h = 74
        cell_h = dia + row_gap_label + row_gap_next
        sec_h = sec_title_h + rows_cnt * cell_h + 22
        section_boxes.append((key, label, items, dia, cols, row_gap_label, row_gap_next, font_key, accent_rgb, cur_y, sec_title_h, cell_h))
        cur_y += sec_h + 44

    H = cur_y + footer_h
    print(f"[信息] 画布尺寸: {W}×{H}，奇遇总数: {total_all}，已触发: {done_all} ({pct:.1f}%)")

    fonts = load_fonts()
    bg = make_night_ink_bg(W, H, seed=2026)
    canvas = bg.convert("RGBA")
    draw = ImageDraw.Draw(canvas)

    # ── 顶部标题区（左上避开右上银月翠竹 + 精致微发光进度条） ──
    tx, ty = MX + 8, 76
    display_name = role["name"] or role_name

    # 极淡文字光晕增强层次
    title_glow = Image.new("RGBA", (W, 240), (0, 0, 0, 0))
    tgd = ImageDraw.Draw(title_glow)
    tgd.text((tx, ty), display_name, font=fonts["title"], fill=(*MOON_GLOW, 55))
    title_glow = title_glow.filter(ImageFilter.GaussianBlur(7))
    canvas.alpha_composite(title_glow, (0, 0))

    draw.text((tx, ty), display_name, font=fonts["title"], fill=TEXT_IVORY)
    tb = draw.textbbox((tx, ty), display_name, font=fonts["title"])
    draw_seal(draw, tb[2] + 22, ty + 30, 44, "侠", fonts["seal"])

    sub_parts = []
    if role["server"]:
        sub_parts.append(role["server"])
    if role["school"]:
        sub_parts.append(role["school"])
    sub_parts.append(f"{pct:.1f}%")
    sub_parts.append(f"{done_all} / {total_all}")
    draw.text((tx + 4, tb[3] + 20), "  ·  ".join(sub_parts), font=fonts["subtitle"], fill=TEXT_SILVER)

    # 极细流金进度条（不喧宾夺主，增添精致感）
    bar_x = tx + 4
    bar_y = tb[3] + 64
    bar_w = 340
    bar_h = 4
    draw.rounded_rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], radius=2, fill=(255, 255, 255, 36))
    fill_w = max(8, int(bar_w * (pct / 100.0)))
    draw.rounded_rectangle([bar_x, bar_y, bar_x + fill_w, bar_y + bar_h], radius=2, fill=(*GOLD_BRIGHT, 220))

    # ── 绘制三大分区（每行严格居中对称） ──
    for key, label, items, dia, cols, row_gap_label, row_gap_next, font_key, accent_rgb, sy, sec_title_h, cell_h in section_boxes:
        sec_done = sum(1 for x in items if x[1])
        sec_tot = len(items)
        draw_section_header(draw, MX, MX + CW, sy, label, f"{sec_done} / {sec_tot}", fonts, accent_rgb)

        step_x = (CW - dia) / (cols - 1) if cols > 1 else 0
        start_y = sy + sec_title_h
        name_font = fonts[font_key]
        total_rows = math.ceil(len(items) / cols)

        for row_i in range(total_rows):
            row_items = items[row_i * cols : (row_i + 1) * cols]
            row_n = len(row_items)
            # 末行不满整列时，水平居中对齐
            row_span = (row_n - 1) * step_x + dia if row_n > 1 else dia
            row_start_x = MX + (CW - row_span) / 2.0
            cy = int(start_y + row_i * cell_h)

            for col_i, (r, is_done, _ts) in enumerate(row_items):
                cx = int(row_start_x + col_i * step_x)
                img_file = str(r.get("img") or "")
                img_path = BASE_DIR / "qiyu_img" / img_file if img_file else Path("")
                seed = abs(hash((r.get("id"), r.get("name")))) % 100000
                med = make_medallion(img_path, dia, is_done, key, seed, ink_alpha_asset=ink_alpha_asset)
                canvas.alpha_composite(med, (cx, cy))

                nm = str(r.get("name") or "")
                nb = draw.textbbox((0, 0), nm, font=name_font)
                nw = nb[2] - nb[0]
                tx_nm = cx + (dia - nw) / 2 - nb[0]
                ty_nm = cy + dia + 4
                if is_done:
                    nm_color = GOLD_BRIGHT if key == "perfect" else TEXT_IVORY
                else:
                    nm_color = TEXT_LOCKED
                draw.text((tx_nm, ty_nm), nm, font=name_font, fill=nm_color)

    # ── 底部落款 ──
    today_str = datetime.datetime.now().strftime("%Y.%m.%d")
    fy = H - 72
    draw.text((MX + 8, fy), today_str, font=fonts["footer"], fill=TEXT_MUTED)
    brand_txt = "开心大侠"
    bb = draw.textbbox((0, 0), brand_txt, font=fonts["footer"])
    bw = bb[2] - bb[0]
    draw.text((W - MX - bw - 42, fy), brand_txt, font=fonts["footer"], fill=TEXT_SILVER)
    draw_seal(draw, W - MX - 30, fy - 2, 26, "侠", fonts["seal_sm"])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(str(out_path), format="PNG", quality=95)
    print(f"[完成] 海报已生成: {out_path}")


def main():
    ap = argparse.ArgumentParser(description="生成角色全奇遇「玄墨苍青 · 月夜江湖」水墨圈圈海报")
    ap.add_argument("--role", default="萤惑守心", help="角色名（默认：萤惑守心）")
    ap.add_argument("--out", default="", help="输出 PNG 路径（默认输出到桌面）")
    args = ap.parse_args()

    if args.out:
        out = Path(args.out)
    else:
        desktop = Path.home() / "Desktop"
        out = desktop / f"{args.role}_奇遇海报.png"

    render_poster(args.role, out)


if __name__ == "__main__":
    main()
