# -*- coding: utf-8 -*-
"""白底门派皮肤底图：白纸 + 门派色打光 + 徽标水印（原图同位置）+ 左下角人物立绘

和「实景淡化」是两条路：这条不带照片，只留门派色氛围和人物。
徽标位置取自侠迹原图（官网 KV 统一模板）：中心 (0.43, 0.25)，高约 0.16。

用法：
  python _make_white_bg.py --sect 万花 --out _shots/wb_wanhua.jpg
  python _make_white_bg.py --sect 万花 --hero-h 0.85 --glow 0.16
"""
import argparse
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # 无窗口渲染 SVG

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
SECT_DIR = r"E:/Program Files/xiaji/current/Assets/Sects"
ICON_DIR = os.path.join(HERE, "school_icons", "clean2x")
VECTOR_DIR = os.path.join(HERE, "school_vector")   # 256x256 矢量源（首选）

PAPER = (253, 252, 248)          # 白底（带一点暖，纯白 #FFF 显得冷硬）

def _load_sect_tables():
    """从主程序源码解析 FORCE_BG / _SECT_BG_PINYIN，避免维护第二份门派色表。

    jx3_keymover 直接 import 会拉起整套 PySide6 初始化，生成器只需要两个
    静态字典，所以用 ast 读字面量即可（无副作用、版本无关）。
    """
    import ast
    import re
    src_path = os.path.join(HERE, "jx3_keymover.py")
    with open(src_path, encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        t = node.targets[0]
        if not isinstance(t, ast.Name) or t.id not in ("FORCE_BG", "_SECT_BG_PINYIN"):
            continue
        try:
            out[t.id] = ast.literal_eval(node.value)
        except Exception:
            pass
    return out.get("FORCE_BG", {}), out.get("_SECT_BG_PINYIN", {})


_, _BG_PINYIN = _load_sect_tables()

# 打光色：2026-11-28 用户拍板【全部按茗伊最新源码】。
# 权威源：tinymins/JX3MY 开源仓库 MY_!Base/src/lib/Constant.lua
#   FORCE_FOREGROUND_COLOR（名字染色）/ FORCE_BACKGROUND_COLOR（背景条染色）
#   这是插件实际用的配色常量，比 2022 人工 PS 取色帖可靠。
# 转换规则：源码色相 + 打光档明度 v=0.70 + 饱和度 clamp[0.42,0.72]。
#   源码前景色太亮（v≈1）铺白纸看不见，背景色太暗（v≈0.3）会发脏，
#   所以只取色相、统一压到打光档。
# 两处例外（仍在源码内）：
#   明教前景 (240,70,96) 玫红与凌雪前景 (161,9,34) 深红色相几乎相同，转换后
#   两门 RGB 只差 2 会完全撞色 → 改用源码背景色 (145,80,17) 橙红的色相。
#   段氏、无相源码无显式配色（走官方接口回退），保留原手调值。
# 2026-11-29：改用【茗伊伤害统计面板(DPS)】实际取色 —— 用户要求"色相按DPS面板"。
# 权威源：jx3box《茗伊默认全局配色方案·人工取色》+ 实际 DPS 面板截图逐条取色交叉验证。
# 注意：DPS 面板里大面积显示的是【背景条染色】，与旧的【名字染色】色相不同
# （明教：名字玫红#F04660 vs 背景橙#915011；万花：淡紫#C498FF vs 深紫#2F0E46），
# 这就是"色相不对"的根因。这里用背景条色的【提亮版】（小清新战斗统计配色，
# 色相与默认背景条一致但明度适合铺白纸），从截图取色并保留门派色相。
# 15门有原色；唐门/衍天/药宗/刀宗/万灵/段氏/无相按同色系补齐。
# 2026-11-30：藏剑/七秀/五毒/万花 四个门派的打光色改为【推栏背景图】取色。
# 旧值里藏剑是 #DFDF3F（R≈G 的亮黄），铺出来发黄绿、调不出暖金，这是
# "打光色不对"的真正原因；七秀 #DF1FFF 是荧光品红，压到白纸上过艳。
# 取色源：用户提供的四张推栏背景截图（左空白区 + 量化主色簇）。
# 2026-11-30 晚【用户逐派定稿】：直接点名候选总览图里的第几格（1-based，
# 末格为该派推栏色），这里照抄该格 hex，不再做明度/饱和度再加工。
# 编号对照：1=当前打光 2=名字色原色 3=名字色柔化 4=DPS背景原色
#           5=DPS背景柔化 6=官方底图取色 7=少林徽标金 / 其余门派推栏色
_GLOW_COLOR = {
    "少林": (138, 106, 40),      # #8A6A28  徽标金（选 7，少林独有第 7 格）
    "万花": (133, 95, 184),      # #855FB8  名字色柔化（选 3）
    "天策": (105, 14, 14),       # #690E0E  DPS背景原色（选 4）
    "纯阳": (84, 166, 201),      # #54A6C9  推栏色（选 7）
    "七秀": (184, 95, 128),      # #B85F80  名字色柔化（选 3）
    "藏剑": (197, 162, 60),      # #C5A23C  推栏色（选 7）
    "五毒": (172, 121, 211),     # #AC79D3  推栏色（选 7）
    "唐门": (96, 147, 203),      # #6093CB  推栏色（选 7）
    "明教": (181, 58, 34),       # #B53A22  推栏色（选 7）
    "丐帮": (159, 102, 37),      # #9F6625  DPS背景原色（选 4）
    "苍云": (163, 79, 53),       # #A34F35  推栏色（选 7）
    "长歌": (95, 184, 167),      # #5FB8A7  DPS背景柔化（选 5）
    "霸刀": (31, 31, 127),       # #1F1F7F  当前打光（选 1）
    "蓬莱": (155, 170, 196),     # #9BAAC4  推栏色（选 7）
    "凌雪阁": (156, 35, 51),     # #9C2333  推栏色（选 7）
    "衍天宗": (96, 45, 148),     # #602D94  DPS背景原色（选 4）
    "药宗": (30, 150, 125),      # #1E967D  当前打光（选 1）
    "刀宗": (95, 145, 184),      # #5F91B8  名字色柔化（选 3）
    "万灵山庄": (200, 165, 80),  # #C8A550  当前打光（选 1）
    "段氏": (48, 64, 80),        # #304050  DPS背景原色（选 4）
    "无相": (128, 100, 156),     # #80649C  未指定，保留手调紫（不在皮肤卡列表）
}

# 门派 → (拼音, 打光色RGB, 徽标名)。拼音从主程序表取，保证和 _sect_white_path
# 查找的文件名一致；没有拼音表的门派（无相）用中文名兜底。
SECTS = {}
for _name, _color in _GLOW_COLOR.items():
    _py = _BG_PINYIN.get(_name, _name)
    if os.path.isfile(os.path.join(VECTOR_DIR, _name + ".svg")):
        SECTS[_name] = (_py, _color, _name)
LOGO_CX, LOGO_CY, LOGO_H = 0.43, 0.25, 0.16
RAIL_W = 0.1786                  # 左栏宽占窗口比例（与 PaperRoot 一致）


def radial(w, h, cx, cy, r, color, a0, power=2.0):
    """径向渐变层（RGBA），中心 alpha=a0，边缘 0。"""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((xx / w - cx) * (w / h)) ** 2 + (yy / h - cy) ** 2) / r
    k = np.clip(1.0 - d, 0, 1) ** power
    lay = np.zeros((h, w, 4), np.float32)
    lay[..., 0], lay[..., 1], lay[..., 2] = color
    lay[..., 3] = k * a0 * 255
    return Image.fromarray(lay.astype(np.uint8), "RGBA")


_SVG_RENDERER = {}


def _svg_alpha(icon, side):
    """用 Qt 的 QSvgRenderer 把矢量徽标直接渲染到目标尺寸，返回 alpha 蒙版。

    school_vector/<门派>.svg 是 Illustrator 导出的 256x256 矢量，任意尺寸都是
    逐像素精确绘制；school_icons/clean2x 那套只有 96x96（源头 48px），放大会糊成
    马赛克，只做小图标用，绝不能拿来铺左栏。

    返回 (alpha_uint8[side,side], 有效区域的包围盒)；找不到 SVG 时返回 None。
    """
    p = os.path.join(VECTOR_DIR, icon + ".svg")
    if not os.path.isfile(p):
        return None
    side = max(8, int(side))
    r = _SVG_RENDERER.get(p)
    if r is None:
        # 延迟导入：只有真的要渲 SVG 时才需要 QGuiApplication
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtSvg import QSvgRenderer
        if QGuiApplication.instance() is None:
            _app = QGuiApplication([])          # noqa: F841  保持引用不被回收
            globals()["_SVG_QAPP"] = _app
        r = QSvgRenderer(p)
        if not r.isValid():
            return None
        _SVG_RENDERER[p] = r
    from PySide6.QtGui import QImage, QPainter
    img = QImage(side, side, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    pa = QPainter(img)
    pa.setRenderHint(QPainter.Antialiasing, True)
    pa.setRenderHint(QPainter.SmoothPixmapTransform, True)
    r.render(pa)
    pa.end()
    a = np.frombuffer(img.constBits(), np.uint8).reshape(
        side, img.bytesPerLine() // 4, 4)[:, :side, 3].copy()
    bb = Image.fromarray(a).getbbox()
    return a, bb


def logo_layer(icon, size, force, alpha=0.13, box=None, pad=0.0, ink=None):
    """徽标染成指定颜色、透明底。

    优先走矢量（school_vector/*.svg）——任意尺寸都清晰；
    没有 SVG 才退回 clean2x 位图。

    box: (side_w, side_h) 指定画布，不传就是正方 size。
    pad: 画布内留白比例（0.06 = 四周各留 6%），避免笔画贴边。
    ink: 笔画颜色；不传就用 force（门派色）。大门派 logo 要传比打光更深
         的同色系深色，否则同色相 + 同明度，叠上去等于没画（看着还是"糊"）。
    """
    rgb = ink if ink else force
    side = int(size)
    dw, dh = box if box else (side, side)

    sv = _svg_alpha(icon, max(dw, dh))
    if sv is not None:
        a, bb = sv
        m = Image.fromarray(a)
        if bb:
            m = m.crop(bb)
        # 等比缩放到画布内（按较长边），再居中
        inner_w = max(1, int(dw * (1 - 2 * pad)))
        inner_h = max(1, int(dh * (1 - 2 * pad)))
        k = min(inner_w / max(1, m.width), inner_h / max(1, m.height))
        m = m.resize((max(1, int(m.width * k)), max(1, int(m.height * k))),
                     Image.LANCZOS)
        mm = np.asarray(m, np.float32) / 255.0
        lay = np.zeros((dh, dw, 4), np.float32)
        ox, oy = (dw - m.width) // 2, (dh - m.height) // 2
        lay[oy:oy + m.height, ox:ox + m.width, 0] = rgb[0]
        lay[oy:oy + m.height, ox:ox + m.width, 1] = rgb[1]
        lay[oy:oy + m.height, ox:ox + m.width, 2] = rgb[2]
        lay[oy:oy + m.height, ox:ox + m.width, 3] = mm * alpha * 255
        return Image.fromarray(lay.astype(np.uint8), "RGBA")

    # 位图退路（clean2x，96x96）
    rgba = np.asarray(Image.open(os.path.join(ICON_DIR, icon + ".png"))
                      .convert("RGBA"), np.float32)
    k = rgba[..., 3] / 255.0
    src = Image.fromarray((k * 255).astype(np.uint8)).resize((side, side),
                                                             Image.LANCZOS)
    m = np.asarray(src, np.float32) / 255.0
    lay = np.zeros((side, side, 4), np.float32)
    lay[..., 0], lay[..., 1], lay[..., 2] = rgb
    lay[..., 3] = m * alpha * 255
    return Image.fromarray(lay.astype(np.uint8), "RGBA")


def hero_layer(sect_key, target_h, body_span=0.85):
    """裁人物立绘并缩放到指定高度。

    立绘是「人物 + 长飘带/武器」的宽剪影，整体包围盒又宽又高：
    直接按它缩放，人物会被飘带拖小；不裁宽度直接铺，又会糊到内容区。
    所以先按「下半身（裙摆/双腿）的横向跨度」定身体宽，沿两侧各留
    body_span 倍，把飘带和武器截在合理范围内。
    """
    p = os.path.join(SECT_DIR, sect_key, "portrait.png")
    if not os.path.isfile(p):
        return None
    im = Image.open(p).convert("RGBA")
    a = np.asarray(im)[:, :, 3]
    solid = a > 245
    cols = solid.sum(0)
    rows = solid.sum(1)
    keep_c = np.where(cols > max(3, solid.shape[0] * 0.012))[0]
    keep_r = np.where(rows > max(3, solid.shape[1] * 0.012))[0]
    if len(keep_c) == 0 or len(keep_r) == 0:
        return None
    y0, y1 = int(keep_r.min()), int(keep_r.max())
    # 身体宽：取下半身的实心横向跨度（这一段没有飘带干扰）
    band = solid[int(y0 + (y1 - y0) * 0.55):y1, :]
    bc = band.sum(0)
    bx = np.where(bc > max(2, band.shape[0] * 0.05))[0]
    if len(bx) > 4:
        bx0, bx1 = int(bx.min()), int(bx.max())
        bcx, bw = (bx0 + bx1) / 2.0, float(bx1 - bx0)
        half = max(bw * body_span, 40.0)
        x0, x1 = int(max(0, bcx - half)), int(min(im.width, bcx + half))
    else:
        x0, x1 = int(keep_c.min()), int(keep_c.max())
    pad = int((x1 - x0) * 0.04)
    x0, x1 = max(0, x0 - pad), min(im.width, x1 + pad)
    im = im.crop((x0, y0, x1, min(im.height, y1)))
    k = target_h / im.height
    return im.resize((max(1, int(im.width * k)), int(target_h)), Image.LANCZOS)


def hero_body_cx(hr):
    """人物「身体」的水平中心。

    立绘常带长飘带/武器（天策的枪往右伸很长），整体包围盒的几何中心
    会明显偏外；取下半身（裙摆/双腿最实）的 alpha 质心才贴人物本身。
    """
    a = np.asarray(hr)[:, :, 3].astype(np.float32)
    h, w = a.shape
    col = a[int(h * 0.52):, :].sum(0)
    if col.sum() <= 0:
        return w / 2.0
    return float((col * np.arange(w)).sum() / col.sum())


def hero_face_cx(hr, win=(0.0, 0.42)):
    """脸的水平中心。

    立绘一侧常有武器/飘带（天策的枪尖一直伸到画面顶部），按肤色或按上部
    包围盒都会被带偏。头部的特征是「实心纵向连续段最长」——头发+脸是一整条
    竖着的实心，枪杆/飘带都是细斜线。所以按列的「最长连续实心段」加权取中心。
    """
    a = np.asarray(hr)[:, :, 3]
    h, w = a.shape
    y0, y1 = int(h * win[0]), int(h * win[1])
    band = a[y0:y1, :] > 200
    run = np.zeros(w, np.float32)
    for x in range(w):
        col = band[:, x]
        if not col.any():
            continue
        # 最长连续 True
        best = cur = 0
        for v in col:
            cur = cur + 1 if v else 0
            best = max(best, cur)
        run[x] = best
    if run.max() <= 0:
        return w / 2.0
    thr = run.max() * 0.45
    wts = np.where(run >= thr, run, 0).astype(np.float32)
    return float((wts * np.arange(w)).sum() / wts.sum())


def hero_mid_layer(hr, alpha=0.42, fade_right=True, fade_bottom=True):
    """把立绘压淡、柔化右/下边缘，用于叠在界面中间偏右当淡水印。"""
    if fade_right:
        a = np.asarray(hr)[:, :, 3].astype(np.float32)
        n = max(8, int(hr.width * 0.18))
        ramp = np.ones(hr.width, np.float32)
        ramp[-n:] = np.linspace(1.0, 0.0, n)
        hr.putalpha(Image.fromarray(
            np.clip(a * ramp[None, :], 0, 255).astype(np.uint8)))
    if fade_bottom:
        a = np.asarray(hr)[:, :, 3].astype(np.float32)
        n = max(8, int(hr.height * 0.14))
        ramp = np.ones(hr.height, np.float32)
        ramp[-n:] = np.linspace(1.0, 0.0, n)
        hr.putalpha(Image.fromarray(
            np.clip(a * ramp[:, None], 0, 255).astype(np.uint8)))
    al = hr.split()[3].point(lambda v: int(v * alpha))
    hr.putalpha(al)
    return hr


def make(sect, size=(1920, 1080), glow=0.14, hero_h=0.85, hero_x=0.045,
         hero_alpha=1.0, logo_alpha=0.13, logo_on=True, rail=False,
         crop=0.0, top_pad=0.012, logo_hero=0.0, logo_hero_cy=0.36,
         logo_hero_alpha=0.30, logo_hero_halo=0.30, logo_hero_w=0.86,
         logo_ink=None, ink_k=0.42, hero_mid=0.0, hero_mid_cx=0.68,
         hero_mid_cy=0.52, hero_mid_alpha=0.42):
    py, force, icon = SECTS[sect]
    W, H = size
    # logo 笔画色：默认按门派色压深（同色相、低明度）——和背景打光同色相
    # 才不会打架，压深才有对比，不会"叠上去等于没画"。
    ink = logo_ink or tuple(max(0, min(255, int(v * ink_k))) for v in force)

    bg = Image.new("RGB", (W, H), PAPER)

    # 1) 门派色打光：主光从画面中上方斜下来（徽标正好在光里），
    #    右下再反打一层弱光，避免整张纸一边倒。
    bg = Image.alpha_composite(bg.convert("RGBA"),
                               radial(W, H, 0.36, 0.08, 1.15, force, glow, 1.5))
    bg = Image.alpha_composite(bg, radial(W, H, 0.96, 1.02, 0.90, force,
                                          glow * 0.45, 2.0))

    # 2) 徽标水印：和侠迹原图同一位置
    #    大门派 logo 模式下不叠这枚小水印——两枚同样的徽标会互相抢视觉。
    if logo_on and logo_hero <= 0:
        lg = logo_layer(icon, int(H * LOGO_H), force, logo_alpha)
        bg.alpha_composite(lg, (int(W * LOGO_CX - lg.width / 2),
                                int(H * LOGO_CY - lg.height / 2)))

    # 3a) 大门派 logo 模式：左栏中间偏上放一枚大门派徽标（不要人物立绘）
    if logo_hero > 0:
        # 画布按栏宽收：栏内可视宽度只有 W*RAIL_W，徽标画布取栏宽的
        # logo_w_in 倍，既不会顶出左边界，也不用事后钳 x（钳了会偏出栏中线）。
        bw = int(W * RAIL_W * logo_hero_w)
        bh = int(H * logo_hero)
        # 光晕两层：一层超宽极淡（铺满左半张，看不出边界）+ 一层近处柔光，
        # 单层径向渐变在纯白上会露出一个圆斑边。
        bg = Image.alpha_composite(bg, radial(
            W, H, RAIL_W / 2, logo_hero_cy, logo_hero * 3.4, force,
            logo_hero_halo * 0.55, 1.25))
        bg = Image.alpha_composite(bg, radial(
            W, H, RAIL_W / 2, logo_hero_cy, logo_hero * 1.5, force,
            logo_hero_halo * 0.75, 2.1))
        lg = logo_layer(icon, bh, force, logo_hero_alpha, box=(bw, bh),
                        pad=0.04, ink=ink)
        bg.alpha_composite(lg, (int(W * RAIL_W / 2 - lg.width / 2),
                                int(H * logo_hero_cy - lg.height / 2)))
        # 3a2) 人物立绘叠到界面中间偏右当淡水印（可选，默认关）。
        #      用身体质心对齐 cx（武器会把几何中心带偏），整体压淡到 alpha，
        #      右/下边缘渐隐避免窗口边界切出硬边。
        if hero_mid > 0:
            hr = hero_layer(py, int(H * hero_mid))
            if hr is not None:
                hr = hero_mid_layer(hr, hero_mid_alpha)
                fcx = hero_face_cx(hr)
                x = int(round(W * hero_mid_cx - fcx))
                y = int(round(H * hero_mid_cy - hr.height / 2))
                bg.alpha_composite(hr, (x, y))
        return bg.convert("RGB")

    # 3b) 人物：rail=1 时铺满左侧栏（水平居中在栏内、底部贴窗口底）
    hr = hero_layer(py, int(H * hero_h))
    if hr is not None:
        if hero_alpha < 1.0:
            al = hr.split()[3].point(lambda v: int(v * hero_alpha))
            hr.putalpha(al)
        if rail:
            # 按身高铺满左栏，身体中线对齐栏中线。
            # crop>0 时再按身体中线裁成一条竖幅：半身像宽高比 1.18，想「铺满
            # 整个左栏高度」就必然横向超出 6 倍，只能裁两侧、留中间躯干和脸。
            cx = hero_face_cx(hr)
            if crop > 0:
                half = W * RAIL_W * crop
                x0 = int(round(cx - half))
                x1 = int(round(cx + half))
                hr = hr.crop((max(0, x0), 0, min(hr.width, x1), hr.height))
                # 右边缘做 alpha 渐隐：不然袖子被裁成一条直边，露在内容区很扎眼
                _a = np.asarray(hr)[:, :, 3].astype(np.float32)
                _n = max(8, int(hr.width * 0.16))
                _ramp = np.ones(hr.width, np.float32)
                _ramp[-_n:] = np.linspace(1.0, 0.0, _n)
                hr.putalpha(Image.fromarray(
                    np.clip(_a * _ramp[None, :], 0, 255).astype(np.uint8)))
                # 身体中线在裁切后的位置（不是 width/2——裁切窗口可能被画布边界顶掉一角）
                cx = cx - max(0, x0) if x0 > 0 else cx
            x = int(round(W * RAIL_W / 2 - cx))
            if x < 0:
                # paste 到画布外会把人物左半边切掉，宁可偏一点也不切
                x = 0
        else:
            x = int(W * hero_x)
        # 头像贴窗口顶边会显得「切头」，整体下压一点留出呼吸
        _ty = H - hr.height + int(H * top_pad)
        bg.paste(hr, (x, _ty), hr)
    return bg.convert("RGB")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sect", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--glow", type=float, default=0.14)
    ap.add_argument("--hero-h", type=float, default=0.85)
    ap.add_argument("--hero-x", type=float, default=0.045)
    ap.add_argument("--hero-alpha", type=float, default=1.0)
    ap.add_argument("--logo-alpha", type=float, default=0.13)
    ap.add_argument("--rail", action="store_true", help="人物铺满左侧栏")
    ap.add_argument("--crop", type=float, default=0.0,
                    help="rail 模式下按栏宽倍数裁两侧（0=不裁）")
    ap.add_argument("--logo-hero", type=float, default=0.0,
                    help="左栏放大门派徽标（值=logo 高度占画面高比例），代替人物")
    ap.add_argument("--logo-hero-cy", type=float, default=0.36,
                    help="徽标垂直中心（0~1）")
    ap.add_argument("--logo-hero-alpha", type=float, default=0.30)
    ap.add_argument("--logo-hero-halo", type=float, default=0.30)
    ap.add_argument("--logo-hero-w", type=float, default=0.86,
                    help="徽标宽占左栏宽比例（<=1 保证不出左边界）")
    ap.add_argument("--ink-k", type=float, default=0.42,
                    help="logo 笔画色明度系数（1.0=门派色本身，越小越深）")
    ap.add_argument("--hero-mid", type=float, default=0.0,
                    help="人物立绘高度占画面比例（0=不叠；0.78=中间偏右淡水印）")
    ap.add_argument("--hero-mid-cx", type=float, default=0.68)
    ap.add_argument("--hero-mid-cy", type=float, default=0.52)
    ap.add_argument("--hero-mid-alpha", type=float, default=0.42)
    ap.add_argument("--size", default="1920x1080")
    a = ap.parse_args()
    w, h = [int(v) for v in a.size.lower().split("x")]
    img = make(a.sect, (w, h), a.glow, a.hero_h, a.hero_x, a.hero_alpha,
               a.logo_alpha, rail=a.rail, crop=a.crop,
               logo_hero=a.logo_hero, logo_hero_cy=a.logo_hero_cy,
               logo_hero_alpha=a.logo_hero_alpha,
               logo_hero_halo=a.logo_hero_halo, logo_hero_w=a.logo_hero_w,
               ink_k=a.ink_k, hero_mid=a.hero_mid, hero_mid_cx=a.hero_mid_cx,
               hero_mid_cy=a.hero_mid_cy, hero_mid_alpha=a.hero_mid_alpha)
    out = a.out or os.path.join(HERE, "_shots", "wb_%s.jpg" % a.sect)
    img.save(out, quality=92)
    print("saved", out, img.size)


if __name__ == "__main__":
    main()
