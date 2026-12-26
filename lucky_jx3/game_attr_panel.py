# -*- coding: utf-8 -*-
"""游戏内「角色·属性」面板像素级复刻（自绘 QWidget）

设计坐标按游戏截图 1036×862，paintEvent 里等比缩放居中，随可用空间自适应。
固定深墨绿风格——这是复刻游戏界面，不跟随软件的墨白/玄夜主题。

红框元素已全部剔除：角色头像、编辑小图标、共用>>、评分区(秘境/对抗/
攻击/守御/属性·详细/战阶天赋)、左下战0/装备强化募铸、右下98%圆标。
右侧属性列表上移并把第二页(破防/无双/御劲/化劲/跑速)并入同一屏。
"""
from PySide6.QtWidgets import QWidget
from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (
    QPainter, QColor, QBrush, QPen, QFont, QLinearGradient, QRadialGradient,
    QPixmap, QPainterPath, QFontMetrics, QImage,
)

# 简笔绘白底 → 透明线稿缓存
_INK_CACHE = {}


def _ink_from_white(pm):
    """char_default 线稿是白底黑线：白底转透明、线条重染成浅米白，
    这样叠在深墨绿面板上不会是一块刺眼白方块。按 pixmap cacheKey 缓存。"""
    if pm is None or pm.isNull():
        return QPixmap()
    key = pm.cacheKey()
    hit = _INK_CACHE.get(key)
    if hit is not None:
        return hit
    try:
        img = pm.toImage().convertToFormat(QImage.Format_RGB32)
        w, h = img.width(), img.height()
        out = QImage(w, h, QImage.Format_ARGB32)
        out.fill(QColor(0, 0, 0, 0))
        src = bytes(img.bits())
        dst = memoryview(out.bits())
        # 目标线色 R,G,B（浅米白，游戏里立绘偏白）
        tr, tg, tb = 236, 233, 224
        for i in range(0, len(src), 4):
            b, g, r = src[i], src[i + 1], src[i + 2]
            lum = (r * 299 + g * 587 + b * 114) // 1000
            a = 255 - lum                      # 白→0，黑→255
            if a:
                a = min(255, a * 3 // 2)      # 提对比，浅灰边更透
            dst[i] = tb; dst[i + 1] = tg; dst[i + 2] = tr; dst[i + 3] = a
        res = QPixmap.fromImage(out)
    except Exception:
        res = pm
    if len(_INK_CACHE) > 16:
        _INK_CACHE.clear()
    _INK_CACHE[key] = res
    return res

DW, DH = 1036.0, 862.0

# 品质 → 边框色（游戏里紫/粉/金三档为主）
QUALITY_COLOR = {
    1: "#9AA3A8",   # 白
    2: "#4FC3A1",   # 绿
    3: "#5C9BE6",   # 蓝
    4: "#C15AC8",   # 紫
    5: "#E8A33D",   # 金
}

LEFT_SLOTS = [
    ("HAT", "冠"), ("JACKET", "衣"), ("BELT", "带"),
    ("PRIMARY_WEAPON", "武"), ("TERTIARY_WEAPON", "暗"),
]
RIGHT_SLOTS = [
    ("BOTTOMS", "裤"), ("SHOES", "鞋"), ("NECKLACE", "链"),
    ("PENDANT", "坠"), ("RING_1", "戒"), ("RING_2", "戒"), ("WRIST", "腕"),
]


class GameAttrPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.role_name = ""
        self.force = ""
        self.score = 0
        self.suit_idx = 1
        self.level = ""
        self.attrs = []          # [(名称, 显示值)]
        self.equip = {}          # {pos: {"name","quality","strength"}}
        self.art = QPixmap()
        self.hint = ""

    def set_data(self, **kw):
        for k, v in kw.items():
            if k == "art" and isinstance(v, QPixmap) and not v.isNull():
                v = _ink_from_white(v)
            setattr(self, k, v)
        self.update()

    # ── 坐标变换 ───────────────────────────────────
    def _scale(self):
        s = min(self.width() / DW, self.height() / DH)
        ox = (self.width() - DW * s) / 2.0
        oy = (self.height() - DH * s) / 2.0
        return s, ox, oy

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        # 留白区也填游戏底色，保证整块连贯
        p.fillRect(self.rect(), QColor("#2E3A40"))
        s, ox, oy = self._scale()
        p.translate(ox, oy)
        p.scale(s, s)
        self._background(p)
        self._topbar(p)
        self._tabs(p)
        self._equips(p)
        self._art(p)
        self._score_panel(p)
        p.end()

    # ── 背景：深墨绿渐变 + 水墨云纹 ──────────────
    def _background(self, p):
        g = QLinearGradient(0, 0, DW, DH)
        g.setColorAt(0.0, QColor("#3B5B58"))
        g.setColorAt(0.28, QColor("#33464A"))
        g.setColorAt(0.62, QColor("#2C333B"))
        g.setColorAt(1.0, QColor("#40525A"))
        p.fillRect(QRectF(0, 0, DW, DH), g)
        # 顶部一层墨绿罩染
        g2 = QLinearGradient(0, 0, 0, 210)
        g2.setColorAt(0, QColor(59, 91, 88, 120))
        g2.setColorAt(1, QColor(59, 91, 88, 0))
        p.fillRect(QRectF(0, 0, DW, 210), g2)
        # 水墨弧形装饰（半透明）
        p.save()
        p.setPen(Qt.NoPen)
        for cx, cy, r, w, c in [
            (470, 930, 300, 2, (210, 226, 222, 24)),
            (470, 930, 360, 1, (210, 226, 222, 16)),
            (470, 930, 430, 1, (210, 226, 222, 12)),
            (120, 40, 280, 1, (200, 222, 214, 16)),
        ]:
            p.setPen(QPen(QColor(*c), w))
            p.drawArc(QRectF(cx - r, cy - r, r * 2, r * 2), 200 * 16, 140 * 16)
        p.restore()
        # 竖向分隔：左区 / 属性区
        p.setPen(QPen(QColor(255, 255, 255, 16), 1))
        p.drawLine(QPointF(636, 78), QPointF(636, DH - 20))

    # ── 顶栏 ──────────────────────────────────────
    def _topbar(self, p):
        p.fillRect(QRectF(0, 0, DW, 72), QColor(20, 34, 36, 90))
        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(QPointF(0, 72), QPointF(DW, 72))
        # 角色名（头像/编辑图标已删，名字左移）
        f = QFont("Microsoft YaHei")
        f.setPixelSize(30); f.setBold(True)
        p.setFont(f); p.setPen(QColor("#F2F1EC"))
        p.drawText(QRectF(30, 8, 460, 40), Qt.AlignLeft | Qt.AlignVCenter, self.role_name or "—")
        f2 = QFont("Microsoft YaHei"); f2.setPixelSize(16)
        p.setFont(f2); p.setPen(QColor(220, 230, 226, 190))
        sub = "  ·  ".join(x for x in (self.force, self.level) if x)
        p.drawText(QRectF(32, 44, 460, 24), Qt.AlignLeft | Qt.AlignVCenter, sub)
        # 中间装饰 X（游戏里是关闭，界面里仅作视觉，不做交互）
        p.setFont(QFont("Microsoft YaHei", 22)); p.setPen(QColor(255, 255, 255, 90))
        p.drawText(QRectF(590, 8, 60, 56), Qt.AlignCenter, "×")
        # 右上标题「属性」+ 扇形纹章
        p.setFont(f); p.setPen(QColor("#F2F1EC"))
        p.drawText(QRectF(790, 8, 130, 56), Qt.AlignCenter, "属性")
        self._fan_icon(p, 930, 36, 22)

    def _fan_icon(self, p, cx, cy, r):
        p.save(); p.translate(cx, cy)
        p.setPen(QPen(QColor(206, 224, 218, 170), 1.4))
        p.setBrush(QBrush(QColor(206, 224, 218, 30)))
        path = QPainterPath()
        path.moveTo(-r, 4)
        for i in range(9):
            a = 3.14159 + (3.14159 * i / 8.0)
            path.lineTo(-r + (r * 2) * i / 8.0, 4 - 9 * abs((i / 8.0) - 0.5) * 2)
        path.lineTo(r, 4)
        path.closeSubpath()
        p.drawPath(path)
        for i in range(7):
            a = 3.14159 + (3.14159 * i / 6.0)
            p.drawLine(QPointF(0, 4), QPointF(__import__("math").cos(a) * r, 4 + __import__("math").sin(a) * r * 0.5))
        p.restore()

    # ── 第二行：套装页签 + 等级/心法 ──────────────
    def _tabs(self, p):
        cx = 52
        for i in range(1, 5):
            active = (i == self.suit_idx)
            p.save(); p.translate(cx + (i - 1) * 56, 100)
            path = QPainterPath()
            path.moveTo(-15, 0); path.lineTo(0, -17); path.lineTo(15, 0); path.lineTo(0, 17)
            path.closeSubpath()
            p.setPen(QPen(QColor(180, 208, 202, 150 if active else 70), 1.2))
            p.setBrush(QBrush(QColor(120, 180, 170, 70 if active else 22)))
            p.drawPath(path)
            f = QFont("Microsoft YaHei"); f.setPixelSize(15); f.setBold(active)
            p.setFont(f); p.setPen(QColor("#F0F3EE") if active else QColor(220, 230, 226, 150))
            p.drawText(QRectF(-14, -14, 28, 28), Qt.AlignCenter, str(i))
            p.restore()
        # 等级 + 心法（简笔涡纹）
        f = QFont("Microsoft YaHei"); f.setPixelSize(20)
        p.setFont(f); p.setPen(QColor("#E8EDE8"))
        p.drawText(QRectF(268, 78, 150, 42), Qt.AlignLeft | Qt.AlignVCenter,
                   "等级%s" % (self.level or "—"))
        self._heart_icon(p, 432, 100)

    def _heart_icon(self, p, cx, cy):
        p.save(); p.translate(cx, cy)
        p.setPen(QPen(QColor("#7EC8E8"), 2.2))
        p.setBrush(Qt.NoBrush)
        for k in (-1, 1):
            path = QPainterPath()
            path.moveTo(0, 0)
            path.cubicTo(6 * k, -12, 20 * k, -6, 16 * k, 4)
            p.drawPath(path)
        p.restore()

    # ── 装备格：左5 + 右7 ─────────────────────────
    def _equips(self, p):
        # 左列
        for idx, (pos, cn) in enumerate(LEFT_SLOTS):
            self._slot(p, 24, 132 + idx * 92, pos, cn)
        # 左下角技能圆标「200」（非红框，保留）
        self._skill_orb(p, 58, 690, "200")
        # 右列
        for idx, (pos, cn) in enumerate(RIGHT_SLOTS):
            self._slot(p, 552, 132 + idx * 92, pos, cn)

    def _slot(self, p, x, y, pos, cn):
        eq = self.equip.get(pos, {})
        q = eq.get("quality", 0) or 0
        col = QColor(QUALITY_COLOR.get(q, "#7E8B90"))
        w = 68.0
        p.fillRect(QRectF(x, y, w, w), QColor(18, 28, 30, 150))
        p.setPen(QPen(col, 2.2))
        p.drawRect(QRectF(x + 1, y + 1, w - 2, w - 2))
        # 抽象装备形：部位字居中偏上，底下留强化条
        f = QFont("Microsoft YaHei"); f.setPixelSize(28); f.setBold(True)
        p.setFont(f); p.setPen(QColor(235, 240, 234, 220))
        p.drawText(QRectF(x, y + 6, w, w - 24), Qt.AlignCenter, cn)
        # 左上蓝色小箭头（游戏里每格都有）
        p.setPen(Qt.NoPen); p.setBrush(QBrush(QColor("#4FA8E0")))
        ar = QPainterPath(); ar.moveTo(x + 4, y + 4); ar.lineTo(x + 15, y + 4); ar.lineTo(x + 4, y + 15)
        ar.closeSubpath(); p.drawPath(ar)
        # 底部强化条
        st = eq.get("strength", 0) or 0
        p.fillRect(QRectF(x + 2, y + w - 18, w - 4, 16), QColor(10, 18, 20, 170))
        if st:
            f2 = QFont("Microsoft YaHei"); f2.setPixelSize(12); f2.setBold(True)
            p.setFont(f2); p.setPen(QColor("#FFD873"))
            p.drawText(QRectF(x + 4, y + w - 18, w - 8, 16), Qt.AlignCenter, "+%d" % st)

    def _skill_orb(self, p, cx, cy, text):
        p.save()
        p.setPen(QPen(QColor(120, 170, 170, 120), 1.5))
        p.setBrush(QBrush(QColor(30, 48, 50, 180)))
        p.drawEllipse(QRectF(cx - 26, cy - 26, 52, 52))
        f = QFont("Microsoft YaHei"); f.setPixelSize(20); f.setBold(True)
        p.setFont(f); p.setPen(QColor("#EDEFE9"))
        p.drawText(QRectF(cx - 26, cy - 26, 52, 52), Qt.AlignCenter, text)
        p.restore()

    # ── 中间简笔绘立绘 ────────────────────────────
    def _art(self, p):
        # 淡水墨圆底
        g = QRadialGradient(322, 500, 230)
        g.setColorAt(0, QColor("#4A6660"))
        g.setColorAt(1, QColor(74, 102, 96, 0))
        p.setPen(Qt.NoPen); p.setBrush(QBrush(g))
        p.drawEllipse(QRectF(322 - 230, 500 - 300, 460, 600))
        if not self.art.isNull():
            area = QRectF(120, 130, 405, 700)
            pm = self.art
            ratio = min(area.width() / pm.width(), area.height() / pm.height())
            w, h = pm.width() * ratio, pm.height() * ratio
            p.drawPixmap(QRectF(area.center().x() - w / 2, area.bottom() - h, w, h),
                         pm, QRectF(0, 0, pm.width(), pm.height()))

    # ── 右侧属性面板：装分 + 上提后的 11 项属性 ──
    def _score_panel(self, p):
        x, y, w = 650, 82, 372
        h = DH - y - 18
        # 半透明面板底
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        p.setBrush(QBrush(QColor(24, 36, 40, 120)))
        p.drawRoundedRect(QRectF(x, y, w, h), 8, 8)
        # 装分徽章
        self._badge(p, x + 66, y + 62, 46)
        f = QFont("Microsoft YaHei"); f.setPixelSize(22)
        p.setFont(f); p.setPen(QColor("#D9E1DC"))
        p.drawText(QRectF(x + 128, y + 24, w - 140, 34), Qt.AlignLeft | Qt.AlignVCenter, "装备分数")
        f2 = QFont("Microsoft YaHei"); f2.setPixelSize(46); f2.setBold(True); f2.setItalic(True)
        p.setFont(f2); p.setPen(QColor("#E4EE38"))
        p.drawText(QRectF(x + 126, y + 56, w - 138, 56), Qt.AlignLeft | Qt.AlignVCenter,
                   str(int(self.score or 0)))
        # 属性列表（红框评分区删除后整体上提到 y+150 起）
        top = y + 152
        fk = QFont("Microsoft YaHei"); fk.setPixelSize(22)
        fv = QFont("Microsoft YaHei"); fv.setPixelSize(22); fv.setBold(True)
        n = len(self.attrs)
        row_h = min(58.0, (h - 168) / max(n, 1))
        for i, (name, val) in enumerate(self.attrs):
            ry = top + i * row_h
            if i % 2 == 0:
                p.fillRect(QRectF(x + 8, ry, w - 16, row_h - 2), QColor(255, 255, 255, 7))
            p.setFont(fk); p.setPen(QColor("#CBD6D1"))
            p.drawText(QRectF(x + 22, ry, 180, row_h - 2), Qt.AlignLeft | Qt.AlignVCenter, name)
            p.setFont(fv); p.setPen(QColor("#F4F6F1"))
            p.drawText(QRectF(x + 190, ry, w - 214, row_h - 2), Qt.AlignRight | Qt.AlignVCenter, val)

    def _badge(self, p, cx, cy, r):
        p.save(); p.translate(cx, cy)
        # 翼
        p.setPen(QPen(QColor("#B08A3E"), 1.4)); p.setBrush(QBrush(QColor(196, 158, 86, 120)))
        for s in (-1, 1):
            path = QPainterPath()
            path.moveTo(0, 6)
            path.cubicTo(s * 18, -18, s * 40, -14, s * 46, 2)
            path.cubicTo(s * 32, -6, s * 18, -2, 0, 14)
            path.closeSubpath(); p.drawPath(path)
        # 中心宝石
        g = QRadialGradient(0, 0, 16)
        g.setColorAt(0, QColor("#F6D98A")); g.setColorAt(1, QColor("#8A6420"))
        p.setPen(QPen(QColor("#E8C878"), 1.5)); p.setBrush(QBrush(g))
        p.drawEllipse(QRectF(-13, -16, 26, 30))
        # 下方两颗珠
        p.setBrush(QBrush(QColor("#C7762E"))); p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(-30, 22, 9, 9)); p.drawEllipse(QRectF(21, 22, 9, 9))
        p.restore()
