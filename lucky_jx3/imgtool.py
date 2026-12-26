"""分享图生成：奇遇水墨圈圈 / 自定义成就图

两个工具都照 jx3box 上「滚滚」的两件作品复刻，出图尺寸与文字排版按原
网页的 canvas 逻辑 1:1 搬过来（原站是 1000×1000 与 840×270）：

    https://www.jx3box.com/tool/106489   奇遇水墨圈圈生成编辑器
    https://www.jx3box.com/tool/109432   自定义成就图片生成工具

素材（水墨圈圈底纹、成就弹窗底图、完成印章）与原作者同源，放在
gen_img/ 里随包分发。本模块只做绘制，不依赖主程序的皮肤系统。
"""

import os
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,
    QPainterPath, QPen, QPixmap,
)

POST_URL_INK = "https://www.jx3box.com/tool/106489"
POST_URL_ACH = "https://www.jx3box.com/tool/109432"

# 隶书优先——原站用的就是 simli.ttf（隶书），后面几个是本机可能装了的近似字
LI_FAMILIES = ["LiSu", "SimLi", "隶书", "STLiti", "华文隶书", "STXingkai", "华文行楷",
               "FZLiShu", "KaiTi", "楷体", "Microsoft YaHei"]
# 成就弹窗用黑体系（原站写死 PingFang / 雅黑 / 黑体）
HEI_FAMILIES = ["Microsoft YaHei", "微软雅黑", "PingFang SC", "SimHei", "黑体",
                "Source Han Sans SC", "Noto Sans SC"]


def asset_dir():
    """素材目录：打包后取 _MEIPASS，源码跑取本文件同级的 gen_img/"""
    base = getattr(sys, "_MEIPASS", "") or ""
    for c in ((os.path.join(base, "gen_img") if base else ""),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "gen_img")):
        if c and os.path.isdir(c):
            return c
    return ""


def asset(name):
    d = asset_dir()
    p = os.path.join(d, name) if d else ""
    return p if p and os.path.isfile(p) else ""


def _font(families, size, bold=False):
    f = QFont()
    f.setFamilies(families)
    f.setPixelSize(max(1, int(round(size))))
    f.setBold(bold)
    return f


def _fit_font(families, text, base, max_w, min_size, bold=False):
    """按可用宽度缩字号（能装下就不缩），对应原站的 drawTextFitted"""
    size = float(base)
    while size > min_size:
        f = _font(families, size, bold)
        if QFontMetricsF(f).horizontalAdvance(text) <= max_w:
            return f
        size -= 1
    return _font(families, min_size, bold)


def _painter(img):
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    return p


def _load(path):
    return QPixmap(str(path)) if path else QPixmap()


def _center_path(font, text, cx, cy, left=None):
    """把文字做成 QPainterPath：水平居中（或左对齐到 left）、垂直居中在 cy

    canvas 的 textBaseline='middle' 对应这里「字形上下居中」，
    换算成基线 = cy - (ascent+descent)/2 + ascent。
    """
    fm = QFontMetricsF(font)
    w = fm.horizontalAdvance(text)
    x = (cx - w / 2.0) if left is None else left
    base_y = cy - (fm.ascent() + fm.descent()) / 2.0 + fm.ascent()
    path = QPainterPath()
    path.addText(QPointF(x, base_y), font, text)
    return path


# ── 一、奇遇水墨圈圈 ──────────────────────────────
class InkCircle:
    """上传一张图 + 一个奇遇名 → 1000×1000 的水墨圈圈成品图"""

    SIZE = 1000
    FONT_SIZE = 90
    DEPTH = 16
    TEXT_Y = SIZE - 90          # 原站 y = CANVAS_SIZE - 90

    @staticmethod
    def render(user_pixmap, text, frame_path="", view=None):
        """view=(zoom, cx, cy)：缩放倍数 + 图片中心在画布上的归一化位置

        默认 (1, 0.5, 0.5) 就是原来的「铺满 + 居中裁切」；界面上拖动 / 拉伸
        圈圈图时只改这三个数，预览和成品走同一份几何，所见即所得。
        """
        img = QImage(InkCircle.SIZE, InkCircle.SIZE, QImage.Format_ARGB32)
        img.fill(QColor("#FFFFFF"))
        p = _painter(img)

        if user_pixmap is not None and not user_pixmap.isNull():
            InkCircle._draw_cover(p, user_pixmap, view)

        frame = _load(frame_path or asset("ink_circle.png"))
        if not frame.isNull():
            p.drawPixmap(QRectF(0, 0, InkCircle.SIZE, InkCircle.SIZE),
                         frame, QRectF(frame.rect()))

        t = (text or "").strip()
        if t:
            InkCircle._draw_title(p, t)
        p.end()
        return img

    @staticmethod
    def cover_rect(src_size, size=None, view=None):
        """图片在画布上的显示矩形（预览与成品共用这一份算法）"""
        S = float(size or InkCircle.SIZE)
        zoom, cx, cy = view or (1.0, 0.5, 0.5)
        zoom = max(0.2, min(6.0, float(zoom)))
        w = max(1, int(src_size.width() or 1))
        h = max(1, int(src_size.height() or 1))
        if w >= h:
            dh0, dw0 = S, w * (S / float(h))
        else:
            dw0, dh0 = S, h * (S / float(w))
        dw, dh = dw0 * zoom, dh0 * zoom
        return QRectF(cx * S - dw / 2.0, cy * S - dh / 2.0, dw, dh)

    @staticmethod
    def _draw_cover(p, pm, view=None):
        """等比铺满画布，再按 view 缩放 / 平移（默认就是居中裁切）"""
        r = InkCircle.cover_rect(pm.size(), InkCircle.SIZE, view)
        p.drawPixmap(r, pm, QRectF(pm.rect()))

    @staticmethod
    def _draw_title(p, text):
        size, depth = InkCircle.FONT_SIZE, InkCircle.DEPTH
        cx, cy = InkCircle.SIZE / 2.0, float(InkCircle.TEXT_Y)
        f = _font(LI_FAMILIES, size, bold=True)
        base = _center_path(f, text, cx, cy)

        def moved(dy):
            tr = QPainterPath(base)
            tr.translate(0, dy)
            return tr

        p.save()
        p.setBrush(Qt.NoBrush)

        # 1. 环境投影：没有模糊，就用几层递减透明度的偏移描边凑出晕开的影子
        for k, a in ((depth + 10, 26), (depth + 7, 46), (depth + 4, 70)):
            p.setPen(QPen(QColor(0, 0, 0, a), 16 - k * 0.25,
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(moved(k))
        p.setPen(Qt.NoPen)
        p.fillPath(moved(depth + 2), QColor(0, 0, 0, 120))

        # 2. 深色外壳：正面上下一圈都描一遍，侧面压出来的边才不出白缝
        p.setPen(QPen(QColor("#0d0700"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(base)
        p.drawPath(moved(depth))

        # 3. 3D 侧面：从最厚处往正面叠，最外侧那条亮黄是描边
        p.setPen(Qt.NoPen)
        for i in range(depth, 0, -1):
            if i == depth:
                c = QColor("#ffdf00")
            elif i > depth - 4:
                c = QColor("#78350f")
            else:
                c = QColor("#422006")
            p.fillPath(moved(i), c)

        # 4. 正面渐变
        g = QLinearGradient(cx, cy - size / 2.1, cx, cy + size / 2.1)
        g.setColorAt(0.0, QColor("#F4ED7C"))
        g.setColorAt(0.35, QColor("#E9CD42"))
        g.setColorAt(0.70, QColor("#D6991C"))
        g.setColorAt(1.0, QColor("#EED342"))
        p.fillPath(base, g)
        p.restore()


# ── 二、自定义成就图 ──────────────────────────────
class AchCard:
    """标题 / 描述 / 点数 / 图标 → 840×270 的「隐元秘鉴」成就达成弹窗图"""

    W, H = 840, 270
    ICON_X, ICON_Y, ICON_S = 121, 75, 103
    TITLE_CX = 328                 # 标题左对齐的参考中心
    TITLE_REF = "韭菜成精"          # 原站拿这串字算对齐起点

    @staticmethod
    def render(title, desc, score="40", icon_path="", stamp=True):
        title = (title or "").strip() or "成就达成"
        desc = (desc or "").strip() or "今天也完成了重要的一步！"
        score = str(score or "40").strip() or "40"

        img = QImage(AchCard.W, AchCard.H, QImage.Format_ARGB32)
        img.fill(QColor("#030506"))
        p = _painter(img)

        base = _load(asset("ach_base.png"))
        if not base.isNull():
            # 底图四周自带黑边（左18/上19/右42/下23）。原样 drawPixmap 会把
            # 黑边一起画进成品，预览里像"显示不全"。按内容边界裁掉再铺满画布。
            src = base.rect().adjusted(18, 19, -42, -23)
            if src.width() > 0 and src.height() > 0:
                p.drawPixmap(QRectF(0, 0, AchCard.W, AchCard.H), base,
                             QRectF(src))
            else:
                p.drawPixmap(QRectF(0, 0, AchCard.W, AchCard.H), base,
                             QRectF(base.rect()))
        else:
            AchCard._fallback_base(p)

        ink = QColor("#171918")
        p.setPen(ink)
        p.setBrush(Qt.NoBrush)

        # 顶栏「隐元秘鉴」：原站定点 (428, 45) 居中
        f_head = _font(HEI_FAMILIES, 30)
        p.fillPath(_center_path(f_head, "隐元秘鉴", 428, 45), ink)

        # 自定义图标（可选）：先把底图里烘焙的示例图标擦掉，否则它会在
        # 自定义图标的上边/左边露出几像素蓝边，看着像图标和边框错位
        if icon_path:
            AchCard._clear_base_icon(p, base)
            AchCard._draw_icon(p, icon_path)

        # 点数：原站固定 40、字号 39、最宽 55
        f_sc = _fit_font(HEI_FAMILIES, score, 39, 55, 30)
        p.fillPath(_center_path(f_sc, score, 687, 119), ink)

        # 标题：31px、最宽 320，左边缘对齐在 TITLE_CX 的居中位置
        f_ref = _font(HEI_FAMILIES, 31)
        ref_w = QFontMetricsF(f_ref).horizontalAdvance(AchCard.TITLE_REF)
        left = AchCard.TITLE_CX - ref_w / 2.0
        # 原站标题不缩字号，字一多就压到印章和分数上；这里最宽 320 内先缩、
        # 缩到 24 还放不下就省略号截断，位置和正常标题保持一致。
        f_t = _fit_font(HEI_FAMILIES, title, 31, 320, 24)
        shown = title
        if QFontMetricsF(f_t).horizontalAdvance(shown) > 320:
            shown = QFontMetricsF(f_t).elidedText(title, Qt.ElideRight, 320)
        p.fillPath(_center_path(f_t, shown, AchCard.TITLE_CX, 121, left=left), ink)

        # 描述：居中 (420, 197)、29px、最宽 430，最小 14
        f_d = _fit_font(HEI_FAMILIES, desc, 29, 430, 14)
        p.fillPath(_center_path(f_d, desc, 420, 197), ink)

        # 完成印章
        if stamp:
            st = _load(asset("ach_stamp.png"))
            if not st.isNull():
                p.save()
                p.setOpacity(0.82)
                # 原位置 (381,73) 正好压住「成就达成」，用户反馈字被盖住；
                # 挪到右下角、缩小一档，标题/描述/点数都完整露出。
                p.drawPixmap(QRectF(646, 166, 150, 86), st, QRectF(st.rect()))
                p.restore()
            else:
                AchCard._fallback_stamp(p)
        p.end()
        return img

    @staticmethod
    def _clear_base_icon(p, base):
        """擦掉底图里烘焙的示例图标（输出坐标 x119..221, y69..171）。

        自定义图标画在 (121,75,103,103) 且带 4px 青框，盖不全底图那张
        示例图标，会在上方多出约 6px、左侧多出 2px 的蓝/青边，看起来
        像图标偏移了。逐行用同一行的纸面颜色填平，保留底图明暗渐变。
        """
        x0, y0, x1, y1 = 114, 66, 226, 176
        p.save()
        p.setPen(Qt.NoPen)
        if not base.isNull():
            src = base.rect().adjusted(18, 19, -42, -23)
            bi = base.toImage()
            for y in range(y0, y1 + 1):
                sy = 19 + int(round((y + 0.5) * src.height() / float(AchCard.H)))
                sy = max(0, min(bi.height() - 1, sy))
                col = bi.pixelColor(74, sy)
                p.fillRect(QRectF(x0, y, x1 - x0 + 1, 1), col)
        else:
            p.fillRect(QRectF(x0, y0, x1 - x0 + 1, y1 - y0 + 1),
                       QColor("#deddd5"))
        p.restore()

    @staticmethod
    def _draw_icon(p, icon_path):
        pm = _load(icon_path)
        if pm.isNull():
            return
        x, y, s = AchCard.ICON_X, AchCard.ICON_Y, AchCard.ICON_S
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(x, y, s, s), 2, 2)
        p.setClipPath(clip)
        p.fillRect(QRectF(x, y, s, s), QColor("#f5f3eb"))
        k = min(s / float(pm.width()), s / float(pm.height()))
        dw, dh = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(x + (s - dw) / 2.0, y + (s - dh) / 2.0, dw, dh),
                     pm, QRectF(pm.rect()))
        p.restore()
        # 描边：4px 青 + 1px 深青（原站 drawIconFrame）
        p.save()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#2d6662"), 4))
        p.drawRect(QRectF(x + 2, y + 2, s - 4, s - 4))
        p.setPen(QPen(QColor(16, 43, 43, 235), 1))
        p.drawRect(QRectF(x + 4, y + 4, s - 8, s - 8))
        p.restore()

    @staticmethod
    def _fallback_base(p):
        g = QLinearGradient(0, 12, 0, 258)
        g.setColorAt(0, QColor("#f4f2e9"))
        g.setColorAt(.5, QColor("#deddd5"))
        g.setColorAt(1, QColor("#c9c8c0"))
        p.fillRect(QRectF(0, 0, 840, 270), QColor("#030506"))
        p.fillRect(QRectF(42, 8, 780, 246), g)
        p.setPen(QPen(QColor(46, 59, 57, 90), 1))
        p.drawRect(QRectF(42, 8, 780, 246))

    @staticmethod
    def _fallback_stamp(p):
        p.save()
        p.translate(468, 119)
        p.rotate(-6.9)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(158, 39, 42, 204), 4))
        p.drawRect(QRectF(-73, -24, 146, 48))
        p.setPen(QColor(158, 39, 42, 210))
        p.setFont(_font(HEI_FAMILIES, 28, True))
        p.drawText(QRectF(-73, -24, 146, 48), int(Qt.AlignCenter), "完成")
        p.restore()
