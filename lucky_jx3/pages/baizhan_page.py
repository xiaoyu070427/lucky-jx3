# -*- coding: utf-8 -*-
"""百战助手页面 Mixin 与专属弹窗（百战地图 + 角色信息 + 首领/技能详情弹窗）。"""
from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta
import functools
import hashlib
import os
from pathlib import Path
import time
import urllib.request

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

try:
    import baizhan_stat
except Exception:
    baizhan_stat = None

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件与工具函数。"""
    global _HOST
    _HOST = mod


def _host_mod():
    return _HOST


# 破绽色系（与魔盒官方 nColor 一致）与重数配色
_COLOR_BADGE = {
    "红": "#E06C75",
    "黄": "#E5B85B",
    "蓝": "#5CA8F0",
    "绿": "#58C496",
    "紫": "#B57BFF",
    "黑": "#7D8590",
    "无色": "#9AA4B2",
}

_CN_NUM = {
    1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六",
    7: "七", 8: "八", 9: "九", 10: "十", 11: "十一", 12: "十二", 13: "十三",
}


def _make_tadpole_pixmap(kind: str, size: int = 15) -> QPixmap:
    """绘制百战游戏内同款精（左弧紫蝌蚪）/ 耐（右弧琥珀金蝌蚪）矢量图标（2x DPR）。"""
    dpr = 2
    px = max(12, int(size)) * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(px / 24.0, px / 24.0)

    is_spirit = (kind == "spirit")
    if not is_spirit:
        # 水平镜像：耐力为开口朝左的琥珀金右弧勾玉/蝌蚪
        p.translate(24.0, 0.0)
        p.scale(-1.0, 1.0)

    # 左弧勾玉/蝌蚪轮廓：上端圆润饱满如蝌蚪头，沿左侧外弧弯向右下收尖
    path = QPainterPath()
    path.moveTo(15.2, 3.6)
    path.cubicTo(7.4, 2.0, 2.4, 8.2, 4.4, 15.6)
    path.cubicTo(5.8, 20.6, 11.4, 22.8, 17.6, 20.6)
    path.cubicTo(13.2, 20.2, 9.6, 17.2, 9.2, 13.0)
    path.cubicTo(8.9, 9.8, 11.4, 8.8, 14.0, 8.9)
    path.cubicTo(16.6, 8.9, 17.4, 4.2, 15.2, 3.6)
    path.closeSubpath()

    grad = QLinearGradient(6.0, 2.0, 16.0, 22.0)
    if is_spirit:
        grad.setColorAt(0.0, QColor("#D5A8FF"))
        grad.setColorAt(0.55, QColor("#A96CF2"))
        grad.setColorAt(1.0, QColor("#7E42D6"))
        rim = QColor(238, 218, 255, 190)
        glow = QColor(181, 123, 255, 90)
        dot = QColor(246, 236, 255, 220)
    else:
        grad.setColorAt(0.0, QColor("#FFE08A"))
        grad.setColorAt(0.55, QColor("#E3A43A"))
        grad.setColorAt(1.0, QColor("#B97416"))
        rim = QColor(255, 240, 196, 190)
        glow = QColor(229, 169, 60, 90)
        dot = QColor(255, 246, 214, 220)

    # 柔和外光晕
    p.setPen(QPen(glow, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)

    # 主体渐变 + 细高光描边
    p.setPen(QPen(rim, 0.7))
    p.setBrush(grad)
    p.drawPath(path)

    # 蝌蚪头部一点柔光高光
    p.setPen(Qt.NoPen)
    p.setBrush(dot)
    p.drawEllipse(QRectF(11.6, 5.1, 2.6, 2.2))

    p.end()
    pm.setDevicePixelRatio(float(dpr))
    return pm


def _cn_level(lv: int) -> str:
    lv = int(lv or 0)
    if lv <= 0:
        return ""
    return f"{_CN_NUM.get(lv, str(lv))}重"


class _BzGameSkillTile(QWidget):
    """复刻游戏内「武学 → 百战」技能格：居中大图标 + 顶部中文重数 + 左下星点消耗 + 底部招式名。"""
    clicked = Signal()

    def __init__(self, sid: int, name: str, level: int, cost_tier: int,
                 color_name: str, pm: QPixmap | None, fg: str, sub: str,
                 light: bool, parent=None):
        super().__init__(parent)
        self._sid = int(sid or 0)
        self._name = str(name or f"技能 #{sid}")
        self._level = int(level or 0)
        self._cost = max(0, min(3, int(cost_tier or 0)))
        self._color_name = str(color_name or "无色")
        self._pm = pm
        self._fg = fg
        self._sub = sub
        self._light = bool(light)
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(102)
        self.setMinimumWidth(86)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def enterEvent(self, ev):
        self._hover = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        self.update()
        super().leaveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        learned = self._level > 0
        # 悬停高亮底板
        if self._hover:
            hv_bg = QColor(0, 0, 0, 14) if self._light else QColor(255, 255, 255, 20)
            p.setBrush(hv_bg)
            p.setPen(QPen(QColor("#C9A227"), 1.2))
            p.drawRoundedRect(QRectF(2, 2, w - 4, h - 4), 10, 10)

        # 56×56 居中圆角图标（留顶部 12px 给立体中文重数，留底部 28px 给招式名）
        isz = 56
        ix = (w - isz) / 2.0
        iy = 12.0
        irec = QRectF(ix, iy, isz, isz)

        p.save()
        if not learned:
            p.setOpacity(0.42)
        if self._pm is not None and not self._pm.isNull():
            p.drawPixmap(int(ix), int(iy), self._pm)
        else:
            cc = _COLOR_BADGE.get(self._color_name, "#5C6B7A")
            fb = _make_monogram_pm(self._name, cc, isz, 9)
            p.drawPixmap(int(ix), int(iy), fb)
        p.restore()

        # 破绽色外框（有色鲜明描边，无色低调细框）
        if learned and self._color_name in ("黄", "蓝", "绿", "红", "紫", "黑"):
            bcol = QColor(_COLOR_BADGE[self._color_name])
            bcol.setAlpha(225 if self._hover else 195)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(bcol, 1.6))
            p.drawRoundedRect(irec.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
        else:
            bcol = QColor(0, 0, 0, 38) if self._light else QColor(255, 255, 255, 42)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(bcol, 1.0))
            p.drawRoundedRect(irec.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)

        # 顶部右上角叠绘中文重数（最高 13 级，如「十三重」「十重」「九重」）
        if learned:
            lv_txt = _cn_level(self._level)
            f_lv = QFont(p.font())
            f_lv.setPixelSize(11)
            f_lv.setBold(True)
            p.setFont(f_lv)
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(lv_txt) + 10
            th = 16
            tx = min(w - tw - 2.0, ix + isz - tw + 4.0)
            ty = iy - 6.0
            pill = QRectF(tx, ty, tw, th)
            p.setBrush(QColor(22, 24, 28, 218))
            p.setPen(QPen(QColor(255, 255, 255, 72), 0.8))
            p.drawRoundedRect(pill, 4, 4)
            # 重数渐变配色：13重满级赤金，11-12重亮金，10重暖金，9重浅紫，8重浅蓝，6-7重青绿
            if self._level >= 13:
                tcol = QColor("#FFAD5C")
            elif self._level >= 11:
                tcol = QColor("#F7D77E")
            elif self._level == 10:
                tcol = QColor("#E6C672")
            elif self._level == 9:
                tcol = QColor("#DFC8FF")
            elif self._level == 8:
                tcol = QColor("#C6E4FF")
            elif self._level >= 6:
                tcol = QColor("#A8EAD0")
            else:
                tcol = QColor("#F2F4F7")
            p.setPen(tcol)
            p.drawText(pill, Qt.AlignCenter, lv_txt)

        # 图标左下角：消耗星点（1~3 个青绿色圆点）
        if self._cost > 0:
            dot_d = 6.0
            gap = 2.0
            dx0 = ix + 4.0
            dy0 = iy + isz - dot_d - 4.0
            for i in range(self._cost):
                cx = dx0 + i * (dot_d + gap)
                p.setBrush(QColor("#5CD6B3") if learned else QColor("#8D99A6"))
                p.setPen(QPen(QColor(15, 20, 24, 210), 1.0))
                p.drawEllipse(QRectF(cx, dy0, dot_d, dot_d))

        # 底部居中：技能名
        f_nm = QFont(p.font())
        f_nm.setPixelSize(12)
        f_nm.setBold(False)
        p.setFont(f_nm)
        nm_col = QColor(self._fg if learned else self._sub)
        if not learned:
            nm_col.setAlpha(185)
        p.setPen(nm_col)
        fm_nm = p.fontMetrics()
        elided = fm_nm.elidedText(self._name, Qt.ElideRight, max(20, w - 6))
        p.drawText(QRectF(3, iy + isz + 6, w - 6, 22), Qt.AlignHCenter | Qt.AlignTop, elided)
        p.end()


def _level_color(lv: int, light: bool) -> str:
    if lv >= 13:
        return "#C85A17" if light else "#FFAD5C"
    if lv >= 11:
        return "#B87A0B" if light else "#F7D77E"
    if lv == 10:
        return "#A88218" if light else "#E6C672"
    if lv == 9:
        return "#7E4FD6" if light else "#B57BFF"
    if lv == 8:
        return "#1E78B4" if light else "#64B5F6"
    if lv >= 6:
        return "#1B8A6B" if light else "#5CC9A7"
    return "#6E7681" if light else "#9AA3AE"


def _unlearned_tag(srec: dict | None = None, role_sex: int = 0, sid: int = 0, name: str = "") -> str:
    if baizhan_stat is not None and hasattr(baizhan_stat, "skill_sex_mismatch"):
        req = baizhan_stat.skill_sex_mismatch(srec=srec, role_sex=role_sex, sid=sid, name=name)
        if req == 1:
            return "限男"
        if req == 2:
            return "限女"
    return "未学"


def _make_monogram_pm(text: str, bg_hex: str, size: int = 36, radius: int = 8) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    col = QColor(bg_hex)
    col.setAlpha(215)
    p.setBrush(col)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(0, 0, size, size, radius, radius)
    p.setPen(QColor("#FFFFFF"))
    f = QFont()
    f.setPixelSize(max(12, int(size * 0.44)))
    f.setBold(True)
    p.setFont(f)
    ch = (str(text or "?").strip() or "?")[:1]
    p.drawText(0, 0, size, size, Qt.AlignCenter, ch)
    p.end()
    return pm


class _BzClickCard(QFrame):
    """可点击卡片容器：QPainter 单次抗锯齿自绘圆角边框，彻底避免 QSS 1.5px 半透明边框拐角噪点。"""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFrameShape(QFrame.NoFrame)
        self.setAttribute(Qt.WA_Hover, True)
        self._hovered = False
        self._pressed = False
        self._bg_color = QColor(0, 0, 0, 0)
        self._border_color = QColor(0, 0, 0, 0)
        self._hover_border_color = QColor("#C9A227")
        self._border_width = 1.0
        self._radius = 10.0

    def set_card_style(
        self,
        bg: QColor,
        border: QColor,
        hover_border: QColor | None = None,
        radius: float = 10.0,
        border_width: float = 1.0,
    ):
        self._bg_color = QColor(bg)
        self._border_color = QColor(border)
        if hover_border is not None:
            self._hover_border_color = QColor(hover_border)
        self._radius = float(radius)
        self._border_width = float(border_width)
        self.update()

    def enterEvent(self, ev):
        self._hovered = True
        self.update()
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hovered = False
        self.update()
        super().leaveEvent(ev)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        bw = max(0.5, float(self._border_width))
        half = max(0.75, bw / 2.0 + 0.25)
        rect = QRectF(self.rect()).adjusted(half, half, -half, -half)
        bcol = self._hover_border_color if self._hovered else self._border_color
        p.setPen(QPen(bcol, bw, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(self._bg_color)
        p.drawRoundedRect(rect, self._radius, self._radius)
        p.end()

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._pressed = True
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        was_pressed = self._pressed
        self._pressed = False
        if was_pressed and ev.button() == Qt.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(ev)


_BZ_EFFECT_SHORT = {
    "1": ("+500", "#C98A1A"),
    "2": ("秒杀+100", "#D65B7A"),
    "3": ("稀有+120", "#D98A1C"),
    "4": ("随机+100", "#2E9A68"),
    "5": ("退6翻倍", "#9B7A14"),
    "6": ("进6减半", "#2C82B5"),
    "7": ("+200", "#C44D3D"),
    "8": ("退3+120", "#B84752"),
    "9": ("逆向前进", "#2A8F6B"),
}

_BZ_EFFECT_ICON_ID = {
    "0": 18505,
    "1": 4533,
    "2": 13548,
    "3": 13547,
    "4": 3313,
    "5": 4577,
    "6": 4543,
    "7": 4558,
    "8": 4576,
    "9": 4573,
}


def _bz_eff_short_and_color(eff: dict | None) -> tuple[str, str]:
    if not isinstance(eff, dict):
        return "", ""
    eid = str(eff.get("id") or "").strip()
    if eid in _BZ_EFFECT_SHORT:
        return _BZ_EFFECT_SHORT[eid]
    short = str(eff.get("short") or "").strip()
    col = str(eff.get("color") or "#C98A1A").strip()
    return short[:5], col


def _bz_eff_icon_id(eff: dict | None) -> int:
    if not isinstance(eff, dict):
        return int(_BZ_EFFECT_ICON_ID["0"])
    try:
        iid = int(eff.get("icon") or 0)
        if iid > 0:
            return iid
    except (TypeError, ValueError):
        pass
    eid = str(eff.get("id") or "").strip()
    return int(_BZ_EFFECT_ICON_ID.get(eid, _BZ_EFFECT_ICON_ID["0"]))


class _BzSnakeBoard(QWidget):
    """自绘 10 列 S 形蛇形走格子百战地图（抗锯齿连线 + 拐弯箭头 + 魔盒官方图标 + 防截断文字）。"""
    floorSelected = Signal(dict)
    floorActivated = Signal(dict)

    _COLS = 10
    _ROW_H = 100
    _PAD_X = 28
    _PAD_Y = 12
    _ICON_SZ = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._floors: list[dict] = []
        self._bosses: dict = {}
        self._icon_cache = None
        self._selected_floor = 0
        self._hover_floor = 0
        self._pressed_floor = 0
        self._match_floors: set[int] | None = None
        self._role_levels: dict[int, int] = {}
        self._role_sex: int = 0
        self._skills_map: dict = {}
        self._light = True
        self._fg = "#23211E"
        self._sub = "#6E6A63"
        self._cells: list[tuple[QRectF, dict, int, int]] = []  # (icon_rect, floor_obj, row, visual_col)

    def set_board_data(
        self,
        floors: list[dict],
        bosses: dict,
        icon_cache,
        selected_floor: int = 0,
        match_floors: set[int] | None = None,
        light: bool = True,
        fg: str = "#23211E",
        sub: str = "#6E6A63",
        role_levels: dict | None = None,
        skills_map: dict | None = None,
        role_sex: int = 0,
    ):
        self._floors = sorted(list(floors or []), key=lambda x: int(x.get("floor") or 0))
        self._bosses = bosses or {}
        self._icon_cache = icon_cache
        self._selected_floor = int(selected_floor or 0)
        self._match_floors = set(match_floors) if match_floors is not None else None
        self._role_levels = dict(role_levels or {})
        self._role_sex = int(role_sex or 0)
        self._skills_map = dict(skills_map or {})
        self._light = bool(light)
        self._fg = str(fg or ("#23211E" if light else "#EDE8DD"))
        self._sub = str(sub or ("#6E6A63" if light else "#969CA6"))
        rows = max(1, (len(self._floors) + self._COLS - 1) // self._COLS) if self._floors else 1
        self.setMinimumHeight(rows * self._ROW_H + self._PAD_Y * 2)
        self.setMinimumWidth(780)
        self._rebuild_geometry()
        self.update()

    def y_for_floor(self, fnum: int) -> int:
        fnum = int(fnum or 0)
        for irect, fl, _row, _vcol in self._cells:
            if int(fl.get("floor") or 0) == fnum:
                return max(0, int(irect.center().y()) - self._ROW_H)
        return 0

    def set_selected_floor(self, fnum: int):
        fnum = int(fnum or 0)
        if self._selected_floor != fnum:
            self._selected_floor = fnum
            self.update()

    def resizeEvent(self, ev):
        self._rebuild_geometry()
        super().resizeEvent(ev)

    def _rebuild_geometry(self):
        self._cells = []
        if not self._floors:
            return
        w = max(760.0, float(self.width()))
        usable_w = max(600.0, w - self._PAD_X * 2)
        col_w = usable_w / self._COLS
        isz = float(self._ICON_SZ)
        for idx, fl in enumerate(self._floors):
            row = idx // self._COLS
            pos = idx % self._COLS
            vcol = pos if (row % 2 == 0) else (self._COLS - 1 - pos)
            cx = self._PAD_X + (vcol + 0.5) * col_w
            iy = self._PAD_Y + row * self._ROW_H + 8.0
            irect = QRectF(cx - isz / 2.0, iy, isz, isz)
            self._cells.append((irect, fl, row, vcol))

    def _cell_at(self, pt: QPoint) -> dict | None:
        w = max(760.0, float(self.width()))
        col_w = max(600.0, w - self._PAD_X * 2) / self._COLS
        for irect, fl, row, vcol in self._cells:
            cx = irect.center().x()
            hit = QRectF(cx - col_w * 0.46, irect.top() - 6.0, col_w * 0.92, self._ROW_H - 12.0)
            if hit.contains(pt.x(), pt.y()):
                return fl
        return None

    def _format_tooltip(self, fl: dict) -> str:
        fnum = int(fl.get("floor") or 0)
        bname = str(fl.get("boss_name") or "未知首领")
        binfo = (self._bosses or {}).get(bname) or {}
        eff = fl.get("effect") if isinstance(fl.get("effect"), dict) else None
        lines = [f"第 {fnum} 层 · {bname}" if fnum > 0 else bname]
        if eff and eff.get("name"):
            eshort, _ = _bz_eff_short_and_color(eff)
            edesc = str(eff.get("desc") or "").strip()
            head = f"效果：[{eshort}] {eff['name']}" if eshort else f"效果：{eff['name']}"
            lines.append(f"{head}\n{edesc}" if edesc else head)
        drops = binfo.get("drops") or ()
        d_parts = []
        for x in drops[:6]:
            if not isinstance(x, dict):
                continue
            dnm = str(x.get("name") or "").strip()
            if not dnm:
                continue
            sid = int(x.get("id") or 0)
            if sid <= 0 and self._skills_map:
                for sk, sv in self._skills_map.items():
                    if isinstance(sv, dict) and str(sv.get("name") or "").strip() == dnm:
                        try:
                            sid = int(sv.get("id") or sk)
                        except (TypeError, ValueError):
                            pass
                        break
            if sid > 0 and self._role_levels:
                lv = int(self._role_levels.get(sid, 0) or 0)
                srec = self._skills_map.get(str(sid)) if self._skills_map else None
                tag = (_CN_NUM.get(lv, str(lv)) + "重") if lv > 0 else _unlearned_tag(srec, self._role_sex, sid, dnm)
                d_parts.append(f"{dnm}({tag})")
            else:
                d_parts.append(dnm)
        if d_parts:
            lines.append("掉落：" + " / ".join(d_parts))
        lines.append("点击查看完整掉落与推荐携带技能")
        return "\n".join(lines)

    def mouseMoveEvent(self, ev):
        fl = self._cell_at(ev.position().toPoint())
        fn = int(fl.get("floor") or 0) if fl else 0
        if fn != self._hover_floor:
            self._hover_floor = fn
            self.setCursor(Qt.PointingHandCursor if fn else Qt.ArrowCursor)
            self.setToolTip(self._format_tooltip(fl) if fl else "")
            self.update()
        super().mouseMoveEvent(ev)

    def leaveEvent(self, ev):
        if self._hover_floor:
            self._hover_floor = 0
            self.setCursor(Qt.ArrowCursor)
            self.setToolTip("")
            self.update()
        super().leaveEvent(ev)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            fl = self._cell_at(ev.position().toPoint())
            self._pressed_floor = int(fl.get("floor") or 0) if fl is not None else 0
            ev.accept()
            return
        super().mousePressEvent(ev)

    def mouseReleaseEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            pf = int(getattr(self, "_pressed_floor", 0) or 0)
            self._pressed_floor = 0
            if pf > 0:
                fl = self._cell_at(ev.position().toPoint())
                if fl is not None and int(fl.get("floor") or 0) == pf:
                    self._selected_floor = pf
                    self.update()
                    self.floorSelected.emit(fl)
            ev.accept()
            return
        super().mouseReleaseEvent(ev)

    def _draw_fallback_swirl(self, p: QPainter, rect: QRectF, eff: dict | None):
        p.save()
        clip = QPainterPath()
        clip.addRoundedRect(rect, 8.0, 8.0)
        p.setClipPath(clip)
        if eff and eff.get("id"):
            _, col_s = _bz_eff_short_and_color(eff)
            base = QColor(col_s or "#C98A1A")
            p.fillRect(rect, base.darker(150))
            p.setPen(Qt.NoPen)
            p.setBrush(base.lighter(120))
            p.drawEllipse(rect.adjusted(7, 7, -7, -7))
        else:
            p.fillRect(rect, QColor("#18326B"))
            p.setPen(QPen(QColor(115, 168, 245, 165), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(rect.adjusted(6, 6, -6, -6))
            p.setPen(QPen(QColor(175, 212, 255, 185), 1.3))
            p.drawEllipse(rect.adjusted(12, 12, -12, -12))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(195, 224, 255, 200))
            p.drawEllipse(QRectF(rect.center().x() - 3.5, rect.center().y() - 3.5, 7, 7))
        p.restore()

    def _draw_arrow_head(self, p: QPainter, x: float, y: float, dx: float, dy: float, col: QColor):
        sz = 4.5
        path = QPainterPath()
        path.moveTo(x, y)
        path.lineTo(x - dx * sz - dy * (sz * 0.72), y - dy * sz + dx * (sz * 0.72))
        path.lineTo(x - dx * sz + dy * (sz * 0.72), y - dy * sz - dx * (sz * 0.72))
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPath(path)

    def _build_cells_for_width(self, board_w: float, top_offset: float = 0.0) -> list[tuple[QRectF, dict, int, int]]:
        cells: list[tuple[QRectF, dict, int, int]] = []
        if not self._floors:
            return cells
        w = max(760.0, float(board_w))
        usable_w = max(600.0, w - self._PAD_X * 2)
        col_w = usable_w / self._COLS
        isz = float(self._ICON_SZ)
        for idx, fl in enumerate(self._floors):
            row = idx // self._COLS
            pos = idx % self._COLS
            vcol = pos if (row % 2 == 0) else (self._COLS - 1 - pos)
            cx = self._PAD_X + (vcol + 0.5) * col_w
            iy = top_offset + self._PAD_Y + row * self._ROW_H + 8.0
            cells.append((QRectF(cx - isz / 2.0, iy, isz, isz), fl, row, vcol))
        return cells

    def render_export_pixmap(self, title: str = "百战异闻录地图", subtitle: str = "") -> QPixmap:
        """离屏 2x 高清渲染无水印百战一图流 PNG（供复制到剪贴板发群）。"""
        dpr = 2
        board_w = 1040.0
        rows = max(1, (len(self._floors) + self._COLS - 1) // self._COLS) if self._floors else 1
        header_h = 52.0
        total_h = header_h + rows * self._ROW_H + self._PAD_Y * 2 + 8.0
        pm = QPixmap(int(board_w * dpr), int(total_h * dpr))
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.scale(float(dpr), float(dpr))

        light = self._light
        bg_c = QColor("#F6F2E9") if light else QColor("#1E1B17")
        p.fillRect(QRectF(0, 0, board_w, total_h), bg_c)

        # 顶部简洁标题与本周时间
        tf = QFont(self.font())
        tf.setPixelSize(18)
        tf.setBold(True)
        p.setFont(tf)
        p.setPen(QColor(self._fg))
        p.drawText(QRectF(28, 12, 620, 28), Qt.AlignLeft | Qt.AlignVCenter, str(title or "百战异闻录地图"))

        if subtitle:
            sf = QFont(self.font())
            sf.setPixelSize(13)
            sf.setBold(False)
            p.setFont(sf)
            p.setPen(QColor(self._sub))
            p.drawText(QRectF(board_w - 300, 12, 272, 28), Qt.AlignRight | Qt.AlignVCenter, str(subtitle))

        line_c = QColor(0, 0, 0, 24) if light else QColor(237, 229, 214, 28)
        p.setPen(QPen(line_c, 1.0))
        p.drawLine(24, header_h - 4, board_w - 24, header_h - 4)

        cells = self._build_cells_for_width(board_w, header_h)
        self._paint_board(p, cells, board_w, for_export=True)
        p.end()
        pm.setDevicePixelRatio(float(dpr))
        return pm

    def paintEvent(self, _ev):
        if not self._cells:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        self._paint_board(p, max(760.0, float(self.width())), for_export=False)
        p.end()

    def _paint_board(self, p: QPainter, cells_or_w, board_w: float | None = None, for_export: bool = False):
        if isinstance(cells_or_w, list):
            cells = cells_or_w
            w = max(760.0, float(board_w or self.width()))
        else:
            cells = self._cells
            w = max(760.0, float(cells_or_w))
        if not cells:
            return

        light = self._light
        line_col = QColor(0, 0, 0, 42) if light else QColor(237, 229, 214, 52)
        arrow_col = QColor(0, 0, 0, 90) if light else QColor(237, 229, 214, 118)
        col_w = max(600.0, w - self._PAD_X * 2) / self._COLS

        # 1) 蛇形连续路径连线 + 行尾 U 型拐弯箭头
        p.setPen(QPen(line_col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        for i in range(len(cells) - 1):
            r1, _f1, row1, _vc1 = cells[i]
            r2, _f2, row2, _vc2 = cells[i + 1]
            c1 = r1.center()
            c2 = r2.center()
            if row1 == row2:
                p.drawLine(c1, c2)
            else:
                going_right = (row1 % 2 == 0)
                turn_x = (r1.right() + 18.0) if going_right else (r1.left() - 18.0)
                path = QPainterPath()
                path.moveTo(c1.x(), c1.y())
                path.lineTo(turn_x, c1.y())
                path.lineTo(turn_x, c2.y())
                end_x = (r2.right() + 4.0) if going_right else (r2.left() - 4.0)
                path.lineTo(end_x, c2.y())
                p.setPen(QPen(line_col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
                self._draw_arrow_head(p, end_x, c2.y(), -1.0 if going_right else 1.0, 0.0, arrow_col)
                p.setPen(QPen(line_col, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)

        # 2) 逐格绘制
        fg_c = QColor(self._fg)
        pill_norm_bg = QColor(0, 0, 0, 14) if light else QColor(255, 255, 255, 20)
        pill_norm_fg = QColor("#4A453E") if light else QColor("#D5CEC2")
        ten_fg = QColor("#B94A3E") if light else QColor("#E48274")
        gold_sel = QColor("#C9972C")
        gold_bg = QColor(201, 151, 44, 34 if light else 42)
        gold_hov = QColor(201, 151, 44, 140)
        font_base = self.font()

        for irect, fl, _row, _vcol in cells:
            fnum = int(fl.get("floor") or 0)
            bname = str(fl.get("boss_name") or "未知首领")
            eff = fl.get("effect") if isinstance(fl.get("effect"), dict) else None
            has_eff = bool(eff and eff.get("name"))
            is_sel = (not for_export) and (fnum == self._selected_floor and fnum > 0)
            is_hov = (not for_export) and (fnum == self._hover_floor and fnum > 0)
            is_matched = for_export or (self._match_floors is None) or (fnum in self._match_floors)

            p.save()
            if not for_export and self._match_floors is not None and not is_matched:
                p.setOpacity(0.26)

            cx = irect.center().x()
            cell_bg = QRectF(cx - min(col_w * 0.45, 44.0), irect.top() - 5.0, min(col_w * 0.90, 88.0), self._ROW_H - 12.0)

            if is_sel:
                p.setPen(QPen(gold_sel, 1.6))
                p.setBrush(gold_bg)
                p.drawRoundedRect(cell_bg, 10.0, 10.0)
            elif not for_export and self._match_floors is not None and is_matched:
                p.setPen(QPen(QColor(201, 151, 44, 190), 1.3))
                p.setBrush(QColor(201, 151, 44, 22 if light else 28))
                p.drawRoundedRect(cell_bg, 10.0, 10.0)
            elif is_hov:
                p.setPen(QPen(gold_hov, 1.1))
                p.setBrush(QColor(0, 0, 0, 8) if light else QColor(255, 255, 255, 12))
                p.drawRoundedRect(cell_bg, 10.0, 10.0)

            iid = _bz_eff_icon_id(eff)
            pm = self._icon_cache.get(iid) if (self._icon_cache and iid > 0) else None
            if pm is not None and not pm.isNull():
                p.drawPixmap(int(round(irect.x())), int(round(irect.y())), _round_pixmap(pm, int(self._ICON_SZ), 8))
            else:
                self._draw_fallback_swirl(p, irect, eff)

            if has_eff:
                _, ec = _bz_eff_short_and_color(eff)
                p.setPen(QPen(QColor(ec or "#C98A1A"), 1.3))
            else:
                p.setPen(QPen(QColor(0, 0, 0, 38) if light else QColor(255, 255, 255, 42), 1.0))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(irect, 8.0, 8.0)

            # 右上角角标：异（困境/青年等带 · 首领）/ 换（逢 10 层关底）
            badge_txt = ""
            badge_bg = None
            if "·" in bname:
                badge_txt = "异"
                badge_bg = QColor("#8A4CE0")
            elif fnum > 0 and fnum % 10 == 0:
                badge_txt = "换"
                badge_bg = QColor("#2B9E7E")
            if badge_txt and badge_bg is not None:
                br = QRectF(irect.right() - 10.5, irect.top() - 4.5, 15.0, 15.0)
                p.setPen(QPen(QColor("#FFFFFF") if light else QColor("#23201B"), 1.0))
                p.setBrush(badge_bg)
                p.drawEllipse(br)
                bf = QFont(font_base)
                bf.setPixelSize(9)
                bf.setBold(True)
                p.setFont(bf)
                p.setPen(QColor("#FFFFFF"))
                p.drawText(br, Qt.AlignCenter, badge_txt)

            # 层数小牌
            eff_short, eff_col = _bz_eff_short_and_color(eff)
            pr = QRectF(cx - 18.0, irect.bottom() + 4.0, 36.0, 16.5)
            p.setPen(Qt.NoPen)
            if has_eff:
                p.setBrush(QColor(eff_col or "#B87D1E"))
                p.drawRoundedRect(pr, 4.5, 4.5)
                pf_col = QColor("#FFFFFF")
            else:
                p.setBrush(pill_norm_bg)
                p.drawRoundedRect(pr, 4.5, 4.5)
                pf_col = ten_fg if (fnum > 0 and fnum % 10 == 0) else pill_norm_fg
            pf = QFont(font_base)
            pf.setPixelSize(10)
            pf.setBold(True)
            p.setFont(pf)
            p.setPen(pf_col)
            p.drawText(pr, Qt.AlignCenter, str(fnum))

            # 首领名（铺满列宽、长名自适应字号不截半字）
            nf = QFont(font_base)
            nf.setPixelSize(10 if len(bname) >= 6 else 11)
            nf.setBold(is_sel)
            p.setFont(nf)
            p.setPen(fg_c)
            nrect = QRectF(cx - col_w * 0.48, pr.bottom() + 3.0, col_w * 0.96, 15.0)
            p.drawText(nrect, Qt.AlignCenter, bname)

            # 特殊效果短语
            if has_eff and eff_short:
                ef = QFont(font_base)
                ef.setPixelSize(9)
                ef.setBold(True)
                p.setFont(ef)
                ecol_q = QColor(eff_col or "#C98A1A")
                if not light:
                    ecol_q = ecol_q.lighter(128)
                p.setPen(ecol_q)
                erect = QRectF(cx - col_w * 0.48, nrect.bottom() + 1.0, col_w * 0.96, 13.0)
                p.drawText(erect, Qt.AlignCenter, eff_short)

            p.restore()


def _wrap_skill_desc(text: str) -> str:
    """在斜杠后插零宽空格，让 [9251/11388/.../605280] 这类长数组自然断行不裁切。"""
    return str(text or "").replace("/", "/\u200b")


class _BossAvatarWorker(QThread):
    """后台下载魔盒百战首领头像（单线程队列 + urllib，避免新建 QNetworkAccessManager）。"""
    fetched = Signal(str, bytes)

    def __init__(self, urls: list[str], parent=None):
        super().__init__(parent)
        self._urls = list(urls)

    def run(self):
        for url in self._urls:
            data = b""
            try:
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "JX3BoxViewer/1.0"},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=8) as r:
                    data = r.read()
            except Exception:
                data = b""
            self.fetched.emit(url, data)


class _BossAvatarCache(QObject):
    """魔盒首领真实头像缓存：内存 LRU + 磁盘缓存 + 异步批量拉取。"""
    updated = Signal()
    MEM_MAX = 128

    def __init__(self, parent=None, subdir="baizhan_boss_avatar"):
        super().__init__(parent)
        self._mem: OrderedDict[str, QPixmap] = OrderedDict()
        self._bad: set[str] = set()
        self._pending: list[str] = []
        self._pending_set: set[str] = set()
        self._worker: _BossAvatarWorker | None = None
        h = _host_mod()
        if h is not None and hasattr(h, "BoxApi") and h.BoxApi is not None:
            self._dir = Path(h.BoxApi.data_dir()) / subdir
        else:
            self._dir = Path(os.environ.get("APPDATA") or Path.home()) / "JX3KeyMover" / subdir
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._pump_timer = QTimer(self)
        self._pump_timer.setSingleShot(True)
        self._pump_timer.setInterval(80)
        self._pump_timer.timeout.connect(self._pump)

    def _file_for(self, url: str) -> Path:
        key = hashlib.md5(url.encode("utf-8")).hexdigest()[:16]
        return self._dir / f"{key}.png"

    def get(self, url: str) -> QPixmap | None:
        u = str(url or "").strip()
        if not u or not u.startswith(("https://", "http://")):
            return None
        pm = self._mem.get(u)
        if pm is not None:
            self._mem.move_to_end(u)
            return pm
        if u in self._bad:
            return None
        f = self._file_for(u)
        if f.is_file():
            pm = QPixmap(str(f))
            if not pm.isNull():
                self._remember(u, pm)
                return pm
            self._bad.add(u)
            return None
        if u not in self._pending_set:
            self._pending_set.add(u)
            self._pending.append(u)
            if not self._pump_timer.isActive():
                self._pump_timer.start()
        return None

    def _remember(self, url: str, pm: QPixmap):
        self._mem[url] = pm
        self._mem.move_to_end(url)
        while len(self._mem) > self.MEM_MAX:
            self._mem.popitem(last=False)

    def _pump(self):
        if self._worker is not None and self._worker.isRunning():
            return
        if not self._pending:
            return
        batch = self._pending[:24]
        self._pending = self._pending[24:]
        w = _BossAvatarWorker(batch, self)
        w.fetched.connect(self._on_fetched)
        w.finished.connect(self._on_worker_done)
        self._worker = w
        w.start()

    def _on_fetched(self, url: str, data: bytes):
        self._pending_set.discard(url)
        if data:
            pm = QPixmap()
            if pm.loadFromData(data):
                try:
                    self._file_for(url).write_bytes(data)
                except OSError:
                    pass
                self._remember(url, pm)
                self.updated.emit()
                return
        self._bad.add(url)

    def _on_worker_done(self):
        if self._pending:
            self._pump_timer.start()


def _round_pixmap(src: QPixmap, size: int = 36, radius: int = 7) -> QPixmap:
    if src is None or src.isNull():
        return QPixmap()
    scaled = src.scaled(size, size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    out = QPixmap(size, size)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.addRoundedRect(0, 0, size, size, radius, radius)
    p.setClipPath(path)
    ox = (size - scaled.width()) // 2
    oy = (size - scaled.height()) // 2
    p.drawPixmap(ox, oy, scaled)
    p.end()
    return out


class _BaizhanSyncWorker(QThread):
    """后台同步魔盒百战地图/首领/技能数据。"""
    finished_ok = Signal(object, str)

    def __init__(self, extra_skill_ids=None, parent=None):
        super().__init__(parent)
        self._extra_ids = list(extra_skill_ids or ())

    def run(self):
        if baizhan_stat is None:
            self.finished_ok.emit({}, "未加载 baizhan_stat 模块")
            return
        try:
            data, msg = baizhan_stat.fetch_box_baizhan_data(extra_skill_ids=self._extra_ids)
        except Exception as e:
            data = baizhan_stat.load_cached_box_data()
            msg = f"同步失败，已使用本地缓存：{e}"
        self.finished_ok.emit(data, msg)


class _BaizhanSkillFetchWorker(QThread):
    """按需补拉单个百战技能的魔盒详情。"""
    fetched = Signal(object)

    def __init__(self, skill_id: int, parent=None):
        super().__init__(parent)
        self._sid = int(skill_id or 0)

    def run(self):
        if baizhan_stat is None or self._sid <= 0:
            self.fetched.emit(None)
            return
        try:
            res = baizhan_stat.fetch_single_skill_detail(self._sid)
        except Exception:
            res = None
        self.fetched.emit(res)


# ════════════════════════════════════════════════════════════════
#  技能详情弹窗（点击角色技能或首领弹窗内技能图标触发）
# ════════════════════════════════════════════════════════════════
class BaizhanSkillDialog(QDialog):
    openBoss = Signal(str)
    locateFloor = Signal(int)
    skillUpdated = Signal(object)

    def __init__(self, skill: dict, role_name: str = "", role_level: int = 0,
                 icon_cache=None, week_floors: list[dict] | None = None, parent=None):
        super().__init__(parent)
        self.skill = dict(skill or {})
        self._role_name = str(role_name or "").strip()
        self._role_level = int(role_level or 0)
        self._icon_cache = icon_cache
        self._week_floors = list(week_floors or [])
        self._drag = None
        self._worker = None
        self._opened_at = time.monotonic()
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._build_ui()
        self._maybe_fetch_online()

    def _pal(self):
        h = _host_mod()
        return h._qss_pal(h.CUR_SKIN["key"]) if h else {}

    def _is_light(self) -> bool:
        h = _host_mod()
        return bool(h and h.is_light_skin(h.skin_of(h.CUR_SKIN["key"])))

    def _build_ui(self):
        h = _host_mod()
        pal = self._pal()
        light = self._is_light()
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        box_bg = "rgba(0,0,0,0.045)" if light else "rgba(255,255,255,0.055)"
        border = "rgba(0,0,0,0.10)" if light else "rgba(255,255,255,0.12)"

        self.setFixedWidth(468)
        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(12, 12, 12, 12)
        self.card = h.GlassCard(self, 16, h.C_GOLD, solid=True)
        wrap.addWidget(self.card)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(10)

        # ── 顶部：图标 + 技能名 + 破绽/重数标签 + 关闭 ──
        head = QHBoxLayout()
        head.setSpacing(10)
        self._lb_icon = QLabel()
        self._lb_icon.setFixedSize(44, 44)
        self._lb_icon.setAlignment(Qt.AlignCenter)
        self._refresh_icon()
        head.addWidget(self._lb_icon)

        tbox = QVBoxLayout()
        tbox.setSpacing(3)
        self._lb_title = QLabel(str(self.skill.get("name") or f"技能 #{self.skill.get('id') or ''}"))
        f = QFont(self._lb_title.font())
        f.setPixelSize(17)
        f.setBold(True)
        self._lb_title.setFont(f)
        self._lb_title.setStyleSheet(f"color:{fg};background:transparent;")
        tbox.addWidget(self._lb_title)

        tag_row = QHBoxLayout()
        tag_row.setSpacing(6)
        col_txt = str(self.skill.get("color") or "").strip()
        if col_txt:
            cc = _COLOR_BADGE.get(col_txt, "#8FD4E8")
            badge_txt = "无色招式" if col_txt in ("无色", "白") else f"{col_txt}破绽"
            lb_c = QLabel(badge_txt)
            lb_c.setStyleSheet(
                f"color:{cc};border:1px solid {cc};border-radius:4px;"
                "padding:1px 6px;font-size:11px;font-weight:700;background:transparent;"
            )
            tag_row.addWidget(lb_c)
        if self._role_name:
            if self._role_level > 0:
                lc = _level_color(self._role_level, light)
                lv_txt = f"{self._role_name} · {self._role_level}重"
            else:
                lc = sub
                lv_txt = f"{self._role_name} · 未习得"
            lb_lv = QLabel(lv_txt)
            lb_lv.setStyleSheet(
                f"color:{lc};border:1px solid {border};border-radius:4px;"
                f"padding:1px 6px;font-size:11px;font-weight:700;background:{box_bg};"
            )
            tag_row.addWidget(lb_lv)
        sid = int(self.skill.get("id") or 0)
        if sid > 0:
            lb_id = QLabel(f"ID {sid}")
            lb_id.setStyleSheet(f"color:{sub};font-size:11px;background:transparent;")
            tag_row.addWidget(lb_id)
        tag_row.addStretch(1)
        tbox.addLayout(tag_row)
        head.addLayout(tbox, 1)

        btn_close = h._DialogCloseButton("关闭", self)
        btn_close.setToolTip("关闭")
        btn_close.clicked.connect(self.close)
        head.addWidget(btn_close, 0, Qt.AlignTop)
        v.addLayout(head)

        # ── 参数条（冷却 / 距离 / 消耗）──
        self._meta_frame = QFrame()
        self._meta_frame.setStyleSheet(
            f"QFrame{{background:{box_bg};border:1px solid {border};border-radius:8px;}}"
        )
        mh = QHBoxLayout(self._meta_frame)
        mh.setContentsMargins(12, 8, 12, 8)
        mh.setSpacing(14)
        self._lb_meta = QLabel()
        self._lb_meta.setWordWrap(True)
        self._lb_meta.setStyleSheet(f"color:{fg};font-size:12px;border:none;background:transparent;")
        mh.addWidget(self._lb_meta, 1)
        v.addWidget(self._meta_frame)
        self._refresh_meta()

        # ── 魔盒技能详情描述 ──
        lb_dh = QLabel("技能详情")
        lb_dh.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
        v.addWidget(lb_dh)

        self._desc_scroll = QScrollArea()
        self._desc_scroll.setWidgetResizable(True)
        self._desc_scroll.setFrameShape(QFrame.NoFrame)
        self._desc_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._desc_scroll.setMaximumHeight(200)
        self._desc_scroll.setStyleSheet(
            f"QScrollArea{{background:{box_bg};border:1px solid {border};border-radius:8px;}}"
        )
        self._lb_desc = QLabel()
        self._lb_desc.setWordWrap(True)
        self._lb_desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._lb_desc.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self._lb_desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lb_desc.setStyleSheet(
            f"color:{fg};font-size:12.5px;line-height:1.48;"
            "background:transparent;border:none;padding:10px 12px;"
        )
        self._desc_scroll.setWidget(self._lb_desc)
        self._refresh_desc()
        v.addWidget(self._desc_scroll)

        # ── 掉落首领（可点击反跳首领弹窗）──
        bosses = [str(b).strip() for b in (self.skill.get("bosses") or ()) if str(b).strip()]
        if bosses:
            lb_bh = QLabel("掉落首领（点击查看首领）")
            lb_bh.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
            v.addWidget(lb_bh)
            brow = QHBoxLayout()
            brow.setSpacing(6)
            for bn in bosses[:6]:
                bt = QPushButton(bn)
                bt.setCursor(Qt.PointingHandCursor)
                bt.setFixedHeight(28)
                bt.setStyleSheet(
                    f"QPushButton{{color:{fg};background:{box_bg};border:1px solid {border};"
                    "border-radius:6px;padding:0 10px;font-size:12px;min-width:0;}"
                    "QPushButton:hover{border-color:#C9A227;}"
                )
                bt.clicked.connect(lambda _=False, name=bn: self._on_click_boss(name))
                brow.addWidget(bt)
            brow.addStretch(1)
            v.addLayout(brow)

        # ── 本周出现楼层（点击切回百战地图并定位高亮）──
        if self._week_floors:
            lb_wf = QLabel("本周出现楼层（点击定位地图）")
            lb_wf.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
            v.addWidget(lb_wf)
            wf_host = QWidget()
            wf_host.setStyleSheet("background:transparent;")
            wf_grid = QGridLayout(wf_host)
            wf_grid.setContentsMargins(0, 0, 0, 0)
            wf_grid.setHorizontalSpacing(6)
            wf_grid.setVerticalSpacing(6)
            for idx, fl in enumerate(self._week_floors[:8]):
                fn = int(fl.get("floor") or 0)
                bn = str(fl.get("boss_name") or "")
                eff = fl.get("effect") if isinstance(fl.get("effect"), dict) else None
                eshort, ecol = _bz_eff_short_and_color(eff)
                label = f"{fn}层 {bn}" + (f" · {eshort}" if eshort else "")
                fb = QPushButton(label)
                fb.setCursor(Qt.PointingHandCursor)
                fb.setFixedHeight(28)
                fg_c = ecol if (eff and ecol and light) else (QColor(ecol).lighter(130).name() if (eff and ecol) else fg)
                bdr_c = ecol if (eff and ecol) else border
                fb.setStyleSheet(
                    f"QPushButton{{color:{fg_c};background:{box_bg};border:1px solid {bdr_c};"
                    "border-radius:6px;padding:0 8px;font-size:11.5px;font-weight:600;min-width:0;}"
                    "QPushButton:hover{border-color:#C9A227;}"
                )
                fb.clicked.connect(lambda _=False, floor_num=fn: self._on_locate_floor(floor_num))
                wf_grid.addWidget(fb, idx // 2, idx % 2)
            v.addWidget(wf_host)

        # ── 底部按钮 ──
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_box = QPushButton("在魔盒查看百战技能")
        btn_box.setObjectName("petBoxLink")
        btn_box.setCursor(Qt.PointingHandCursor)
        btn_box.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
            baizhan_stat.BAIZHAN_BOX_URL if baizhan_stat else "https://www.jx3box.com/fb/baizhan"
        )))
        foot.addWidget(btn_box)
        v.addLayout(foot)

    def _refresh_icon(self):
        iid = int(self.skill.get("icon") or 0)
        pm = self._icon_cache.get(iid) if (self._icon_cache and iid > 0) else None
        if pm is not None and not pm.isNull():
            self._lb_icon.setPixmap(_round_pixmap(pm, 42, 8))
        else:
            col = _COLOR_BADGE.get(str(self.skill.get("color") or ""), "#3C7A74")
            self._lb_icon.setPixmap(_make_monogram_pm(self.skill.get("name") or "技", col, 42, 8))

    def _refresh_meta(self):
        parts = []
        if self.skill.get("cd"):
            parts.append(f"<b>调息：</b>{self.skill['cd']}")
        if self.skill.get("distance"):
            parts.append(f"<b>距离：</b>{self.skill['distance']}")
        if self.skill.get("cost"):
            parts.append(f"<b>消耗：</b>{self.skill['cost']}")
        if self.skill.get("tier"):
            parts.append(f"<b>激活消耗：</b>{self.skill['tier']}点（上限3点）")
        if not parts:
            self._lb_meta.setText("点击「同步魔盒数据」可补全冷却、距离与消耗参数")
        else:
            self._lb_meta.setText("　·　".join(parts))

    def _refresh_desc(self):
        desc = str(self.skill.get("desc") or "").strip()
        self._lb_desc.setText(_wrap_skill_desc(desc) if desc else "正在从魔盒拉取该技能详情…")
        self._lb_desc.adjustSize()
        sh = self._lb_desc.sizeHint().height()
        if hasattr(self, "_desc_scroll"):
            self._desc_scroll.setFixedHeight(min(200, max(72, sh + 8)))

    def _maybe_fetch_online(self):
        sid = int(self.skill.get("id") or 0)
        if sid <= 0:
            if not str(self.skill.get("desc") or "").strip():
                self._lb_desc.setText("暂无该技能详情，可点击「同步魔盒数据」或在魔盒网页查看。")
            return
        need = (not str(self.skill.get("desc") or "").strip()
                or str(self.skill.get("name") or "").startswith("技能 #"))
        if not need:
            return
        self._worker = _BaizhanSkillFetchWorker(sid, self)
        self._worker.fetched.connect(self._on_fetched)
        self._worker.start()

    def _on_fetched(self, res):
        if isinstance(res, dict) and res:
            for k, val in res.items():
                if val and (not self.skill.get(k) or str(self.skill.get(k)).startswith("技能 #")):
                    self.skill[k] = val
            self._lb_title.setText(str(self.skill.get("name") or f"技能 #{self.skill.get('id') or ''}"))
            self._refresh_icon()
            self._refresh_meta()
            self._refresh_desc()
            self.skillUpdated.emit(dict(self.skill))
        elif not str(self.skill.get("desc") or "").strip():
            self._lb_desc.setText("暂未拉取到在线详情，可点击右下角「在魔盒查看百战技能」。")

    def showEvent(self, e):
        self._opened_at = time.monotonic()
        super().showEvent(e)

    def _on_click_boss(self, boss_name: str):
        if time.monotonic() - float(getattr(self, "_opened_at", 0.0)) < 0.30:
            return
        self.close()
        self.openBoss.emit(boss_name)

    def _on_locate_floor(self, floor_num: int):
        if time.monotonic() - float(getattr(self, "_opened_at", 0.0)) < 0.30:
            return
        self.close()
        self.locateFloor.emit(int(floor_num or 0))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.card.geometry().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)


# ════════════════════════════════════════════════════════════════
#  首领详情弹窗（点击百战地图首领图标触发：掉落技能 + 建议携带技能）
# ════════════════════════════════════════════════════════════════
class BaizhanBossDialog(QDialog):
    openSkill = Signal(int, str)

    def __init__(self, boss_name: str, boss_info: dict, floor_info: dict | None = None,
                 skills_map: dict | None = None, role: dict | None = None,
                 icon_cache=None, boss_avatar_cache=None, parent=None):
        super().__init__(parent)
        self._boss_name = str(boss_name or "未知首领")
        self._boss_info = dict(boss_info or {})
        self._floor_info = dict(floor_info or {}) if floor_info else None
        self._skills_map = skills_map or {}
        self._role = role or {}
        self._icon_cache = icon_cache
        self._boss_avatar_cache = boss_avatar_cache
        self._drag = None
        self._opened_at = time.monotonic()
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._build_ui()

    def _pal(self):
        h = _host_mod()
        return h._qss_pal(h.CUR_SKIN["key"]) if h else {}

    def _is_light(self) -> bool:
        h = _host_mod()
        return bool(h and h.is_light_skin(h.skin_of(h.CUR_SKIN["key"])))

    def _find_skill(self, item: dict) -> tuple[int, str, dict]:
        sid = int(item.get("id") or 0)
        nm = str(item.get("name") or "").strip()
        if sid > 0 and str(sid) in self._skills_map:
            rec = self._skills_map[str(sid)]
            return sid, nm or str(rec.get("name") or f"技能 #{sid}"), rec
        if nm:
            for k, rec in self._skills_map.items():
                if isinstance(rec, dict) and str(rec.get("name") or "").strip() == nm:
                    try:
                        return int(rec.get("id") or k), nm, rec
                    except (TypeError, ValueError):
                        return 0, nm, rec
        return sid, nm or (f"技能 #{sid}" if sid else "未知技能"), {}

    def _build_skill_row(self, items: list, fg: str, sub: str, box_bg: str, border: str, light: bool) -> QWidget:
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        role_levels = self._role.get("levels") or {}
        role_sex = int(self._role.get("sex") or 0)
        has_role = bool(self._role.get("name"))

        if not items:
            lb = QLabel("暂无数据（点击「同步魔盒数据」可更新）")
            lb.setStyleSheet(f"color:{sub};font-size:12px;background:transparent;")
            grid.addWidget(lb, 0, 0)
            return host

        cols = 2
        for idx, it in enumerate(items):
            sid, nm, srec = self._find_skill(it if isinstance(it, dict) else {"name": str(it)})
            lv = int(role_levels.get(sid, 0) or 0) if sid > 0 else 0
            btn = _BzClickCard()
            btn.setObjectName("bzBossSkillBtn")
            btn.setFixedHeight(42)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            btn.setStyleSheet("QFrame#bzBossSkillBtn{background:transparent;border:none;}")
            bg_c = QColor(0, 0, 0, 11) if light else QColor(255, 255, 255, 14)
            bdr_c = QColor(0, 0, 0, 30) if light else QColor(255, 255, 255, 34)
            btn.set_card_style(bg_c, bdr_c, QColor("#C9A227"), radius=8.0, border_width=1.0)
            bh = QHBoxLayout(btn)
            bh.setContentsMargins(8, 6, 10, 6)
            bh.setSpacing(8)

            ilb = QLabel()
            ilb.setFixedSize(28, 28)
            ilb.setStyleSheet("background:transparent;border:none;")
            iid = int(srec.get("icon") or 0)
            pm = self._icon_cache.get(iid) if (self._icon_cache and iid > 0) else None
            if pm is not None and not pm.isNull():
                ilb.setPixmap(_round_pixmap(pm, 28, 6))
            else:
                cc = _COLOR_BADGE.get(str(srec.get("color") or ""), "#3C7A74")
                ilb.setPixmap(_make_monogram_pm(nm, cc, 28, 6))
            bh.addWidget(ilb, 0, Qt.AlignVCenter)

            nlb = QLabel(nm)
            nlb.setStyleSheet(f"color:{fg};font-size:12.5px;font-weight:600;background:transparent;border:none;")
            bh.addWidget(nlb, 1)

            if has_role:
                if lv > 0:
                    lv_lbl = QLabel(f"{lv}重")
                    lc = _level_color(lv, light)
                else:
                    lv_lbl = QLabel(_unlearned_tag(srec, role_sex, sid, nm))
                    lc = sub
                lv_lbl.setStyleSheet(f"color:{lc};font-size:11.5px;font-weight:700;background:transparent;border:none;")
                bh.addWidget(lv_lbl)

            btn.clicked.connect(lambda _=False, s_id=sid, s_nm=nm: self._on_click_skill(s_id, s_nm))
            grid.addWidget(btn, idx // cols, idx % cols)
        return host

    def _build_ui(self):
        h = _host_mod()
        pal = self._pal()
        light = self._is_light()
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        box_bg = "rgba(0,0,0,0.045)" if light else "rgba(255,255,255,0.055)"
        border = "rgba(0,0,0,0.10)" if light else "rgba(255,255,255,0.12)"

        self.setFixedWidth(480)
        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(12, 12, 12, 12)
        self.card = h.GlassCard(self, 16, h.C_GOLD, solid=True)
        wrap.addWidget(self.card)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(10)

        # ── 顶部：首领图标 + 名称 + 层数/精英 + 关闭 ──
        head = QHBoxLayout()
        head.setSpacing(10)
        ava = QLabel()
        ava.setFixedSize(46, 46)
        ava.setAlignment(Qt.AlignCenter)
        av_url = str(self._boss_info.get("avatar") or "").strip()
        pm = self._boss_avatar_cache.get(av_url) if (self._boss_avatar_cache and av_url) else None
        if pm is None:
            iid = int(self._boss_info.get("icon") or 0)
            pm = self._icon_cache.get(iid) if (self._icon_cache and iid > 0) else None
        is_elite = bool(self._floor_info and self._floor_info.get("elite"))
        if pm is not None and not pm.isNull():
            ava.setPixmap(_round_pixmap(pm, 44, 10))
        else:
            ava.setPixmap(_make_monogram_pm(self._boss_name, "#C88A2E" if is_elite else "#3A6EA5", 44, 10))
        head.addWidget(ava)

        tbox = QVBoxLayout()
        tbox.setSpacing(3)
        title = QLabel(self._boss_name)
        f = QFont(title.font())
        f.setPixelSize(18)
        f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f"color:{fg};background:transparent;")
        tbox.addWidget(title)

        subrow = QHBoxLayout()
        subrow.setSpacing(6)
        if self._floor_info and self._floor_info.get("floor"):
            lb_fl = QLabel(f"第 {int(self._floor_info['floor'])} 层")
            lb_fl.setStyleSheet(
                f"color:{fg};background:{box_bg};border:1px solid {border};"
                "border-radius:4px;padding:1px 7px;font-size:11px;font-weight:700;"
            )
            subrow.addWidget(lb_fl)
        if is_elite:
            lb_el = QLabel("精英首领")
            lb_el.setStyleSheet(
                "color:#E86A8A;border:1px solid #E86A8A;border-radius:4px;"
                "padding:1px 7px;font-size:11px;font-weight:700;background:transparent;"
            )
            subrow.addWidget(lb_el)
        if self._role.get("name"):
            lb_rn = QLabel(f"已联动角色：{self._role['name']}")
            lb_rn.setStyleSheet(f"color:{sub};font-size:11px;background:transparent;")
            subrow.addWidget(lb_rn)
        subrow.addStretch(1)
        tbox.addLayout(subrow)
        head.addLayout(tbox, 1)

        btn_close = h._DialogCloseButton("关闭", self)
        btn_close.setToolTip("关闭")
        btn_close.clicked.connect(self.close)
        head.addWidget(btn_close, 0, Qt.AlignTop)
        v.addLayout(head)

        # ── 特殊格子效果 ──
        eff = self._floor_info.get("effect") if self._floor_info else None
        if isinstance(eff, dict) and eff.get("name"):
            ec = str(eff.get("color") or "#E9C46A")
            eff_txt = f"<b>特殊效果：{eff['name']}</b>"
            if eff.get("desc"):
                eff_txt += f" — {eff['desc']}"
            lb_eff = QLabel(eff_txt)
            lb_eff.setWordWrap(True)
            lb_eff.setStyleSheet(
                f"color:{fg};font-size:12px;background:{box_bg};"
                f"border:1px solid {ec};border-radius:8px;padding:7px 10px;"
            )
            v.addWidget(lb_eff)

        # ── 技能掉落 ──
        lb_d = QLabel("首领技能掉落（点击技能看魔盒详情）")
        lb_d.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
        v.addWidget(lb_d)
        v.addWidget(self._build_skill_row(self._boss_info.get("drops") or [], fg, sub, box_bg, border, light))

        # ── 建议携带技能 ──
        lb_r = QLabel("建议携带技能")
        lb_r.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
        v.addWidget(lb_r)
        v.addWidget(self._build_skill_row(self._boss_info.get("recommend") or [], fg, sub, box_bg, border, light))

        # ── 应对要点 ──
        tip = str(self._boss_info.get("tip") or "").strip()
        if tip:
            lb_tip = QLabel(f"<b>打法要点：</b>{tip}")
            lb_tip.setWordWrap(True)
            lb_tip.setStyleSheet(
                f"color:{sub};font-size:12px;background:{box_bg};"
                f"border:1px solid {border};border-radius:8px;padding:8px 10px;"
            )
            v.addWidget(lb_tip)

        # ── 底部 ──
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_box = QPushButton("在魔盒查看百战攻略")
        btn_box.setObjectName("petBoxLink")
        btn_box.setCursor(Qt.PointingHandCursor)
        btn_box.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
            baizhan_stat.BAIZHAN_BOX_URL if baizhan_stat else "https://www.jx3box.com/fb/baizhan"
        )))
        foot.addWidget(btn_box)
        v.addLayout(foot)

    def showEvent(self, e):
        self._opened_at = time.monotonic()
        super().showEvent(e)

    def _on_click_skill(self, sid: int, name: str):
        if time.monotonic() - float(getattr(self, "_opened_at", 0.0)) < 0.30:
            return
        self.close()
        self.openSkill.emit(sid, name)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.card.geometry().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)


# ════════════════════════════════════════════════════════════════
#  百战助手主页面 Mixin（挂载到 MainWindow page 19）
# ════════════════════════════════════════════════════════════════
class BaizhanPageMixin:
    """百战助手：顶部切换「百战地图 / 角色信息」，支持魔盒同步与本地 LM_Monster 直读。"""

    def _build_page_baizhan(self):
        h = _host_mod()
        pg = QWidget()
        v = QVBoxLayout(pg)
        v.setContentsMargins(12, 8, 12, 10)
        v.setSpacing(8)

        self._bz_loaded = False
        self._bz_roles: list[dict] = []
        self._bz_db_path = ""
        self._bz_box_data: dict = {}
        self._bz_sync_worker = None
        self._bz_map_range = "81-130"  # 81-130 / 101-130 / 1-80 / all
        self._bz_selected_floor = 0
        self._bz_need_mode = "all"     # all / unlearned / core_lt10 / effect
        self._bz_only_elite = False
        self._bz_only_effect = False
        self._bz_collapsed_tiers: set[int] = {0}  # 0=未习得默认折叠
        self._bz_active_tab = "map"
        self._bz_icons = h.IconCache(self, subdir="baizhan_icon")
        self._bz_icons.updated.connect(self._bz_on_icons_updated)
        self._bz_boss_avatars = _BossAvatarCache(self)
        self._bz_boss_avatars.updated.connect(self._bz_on_icons_updated)

        # ── ① 顶部栏：分段页签（百战地图 / 角色信息）+ 状态 + 操作按钮 ──
        top = QHBoxLayout()
        top.setSpacing(6)
        self.bz_tab_group = QButtonGroup(self)
        self.bz_tab_group.setExclusive(True)
        self.bz_tab_btns = {}
        for key, label in (("map", "百战地图"), ("role", "角色信息"), ("overview", "多号总览")):
            b = QPushButton(label)
            b.setObjectName("snapSeg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            b.setMinimumWidth(96)
            b.clicked.connect(lambda _=False, k=key: self._bz_switch_tab(k))
            self.bz_tab_group.addButton(b)
            self.bz_tab_btns[key] = b
            top.addWidget(b)
        self.bz_tab_btns["map"].setChecked(True)

        self.bz_lb_week = QLabel("")
        self.bz_lb_week.setObjectName("subHint")
        self.bz_lb_week.setStyleSheet("padding-left:6px;font-size:12px;")
        top.addWidget(self.bz_lb_week)

        top.addStretch(1)

        self.bz_btn_sync = QPushButton("同步魔盒数据")
        self.bz_btn_sync.setObjectName("pdBtn")
        self.bz_btn_sync.setCursor(Qt.PointingHandCursor)
        self.bz_btn_sync.setFixedHeight(30)
        self.bz_btn_sync.setStyleSheet(
            "QPushButton#pdBtn{height:28px;min-height:28px;max-height:28px;padding:0 12px;border-radius:9px;font-size:12px;}"
        )
        self.bz_btn_sync.clicked.connect(lambda: self._bz_sync_box(manual=True))
        top.addWidget(self.bz_btn_sync)

        self.bz_btn_refresh = QPushButton("刷新本地")
        self.bz_btn_refresh.setObjectName("pdBtn")
        self.bz_btn_refresh.setCursor(Qt.PointingHandCursor)
        self.bz_btn_refresh.setFixedHeight(30)
        self.bz_btn_refresh.setStyleSheet(
            "QPushButton#pdBtn{height:28px;min-height:28px;max-height:28px;padding:0 12px;border-radius:9px;font-size:12px;}"
        )
        self.bz_btn_refresh.clicked.connect(self._bz_reload_local)
        top.addWidget(self.bz_btn_refresh)

        v.addLayout(top)

        # ── ② 多页签容器（百战地图 / 角色信息 / 多号总览）──
        self.bz_stack = QStackedWidget()
        self.bz_stack.addWidget(self._bz_build_map_tab())
        self.bz_stack.addWidget(self._bz_build_role_tab())
        self.bz_stack.addWidget(self._bz_build_overview_tab())
        v.addWidget(self.bz_stack, 1)

        return pg

    # ── 子页 1：百战地图（顶部选中层详情卡 + 10 列蛇形走格子棋盘）──
    def _bz_build_map_tab(self):
        tab = QWidget()
        v = QVBoxLayout(tab)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self._bz_range_group = QButtonGroup(self)
        self._bz_range_group.setExclusive(True)
        self._bz_range_btns = {}
        for rk, rlabel in (
            ("81-130", "挑战 81-130"),
            ("101-130", "后30层 101-130"),
            ("1-80", "练习 1-80"),
            ("all", "全部 1-130"),
        ):
            b = QPushButton(rlabel)
            b.setObjectName("snapSeg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            if rk == self._bz_map_range:
                b.setChecked(True)
            b.clicked.connect(lambda _=False, k=rk: self._bz_set_map_range(k))
            self._bz_range_group.addButton(b)
            self._bz_range_btns[rk] = b
            bar.addWidget(b)

        bar.addStretch(1)
        h = _host_mod()
        self.bz_sel_need = h.SelectBox(
            [
                ("all", "全部楼层", None),
                ("unlearned", "未学缺书", None),
                ("core_lt10", "核心低于十重", None),
                ("effect", "仅特殊格", None),
            ],
            value="all", width=116, parent=self,
        )
        self.bz_sel_need.setFixedHeight(28)
        self.bz_sel_need.setStyleSheet(
            "QPushButton#selectBox{height:28px;min-height:28px;max-height:28px;padding:0;border:none;}"
        )
        self.bz_sel_need.changed.connect(self._bz_on_need_changed)
        bar.addWidget(self.bz_sel_need)

        self.bz_ed_map_search = QLineEdit()
        self.bz_ed_map_search.setPlaceholderText("搜索首领 / 掉落技能")
        self.bz_ed_map_search.setClearButtonEnabled(True)
        self.bz_ed_map_search.setFixedWidth(168)
        self.bz_ed_map_search.setFixedHeight(28)
        self.bz_ed_map_search.setStyleSheet(
            "QLineEdit{height:26px;min-height:26px;max-height:26px;border-radius:9px;padding:0 10px;font-size:12px;}"
        )
        self.bz_ed_map_search.textChanged.connect(lambda _="": self._bz_render_map())
        bar.addWidget(self.bz_ed_map_search)

        self.bz_btn_copy_map = QPushButton("复制地图")
        self.bz_btn_copy_map.setObjectName("pdBtn")
        self.bz_btn_copy_map.setCursor(Qt.PointingHandCursor)
        self.bz_btn_copy_map.setFixedHeight(28)
        self.bz_btn_copy_map.setStyleSheet(
            "QPushButton#pdBtn{height:26px;min-height:26px;max-height:26px;padding:0 12px;border-radius:9px;font-size:12px;}"
        )
        self.bz_btn_copy_map.clicked.connect(self._bz_copy_map_image)
        bar.addWidget(self.bz_btn_copy_map)

        btn_web = QPushButton("魔盒原站")
        btn_web.setObjectName("pdBtn")
        btn_web.setCursor(Qt.PointingHandCursor)
        btn_web.setFixedHeight(28)
        btn_web.setStyleSheet(
            "QPushButton#pdBtn{height:26px;min-height:26px;max-height:26px;padding:0 12px;border-radius:9px;font-size:12px;}"
        )
        btn_web.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(
            baizhan_stat.BAIZHAN_BOX_URL if baizhan_stat else "https://www.jx3box.com/fb/baizhan"
        )))
        bar.addWidget(btn_web)
        v.addLayout(bar)

        self.bz_board_panel = _BzClickCard()
        self.bz_board_panel.setCursor(Qt.ArrowCursor)
        self.bz_board_panel.setStyleSheet("background:transparent;border:none;")
        bpv = QVBoxLayout(self.bz_board_panel)
        bpv.setContentsMargins(4, 4, 4, 4)
        bpv.setSpacing(0)

        self.bz_map_scroll = QScrollArea()
        self.bz_map_scroll.setWidgetResizable(True)
        self.bz_map_scroll.setFrameShape(QFrame.NoFrame)
        self.bz_map_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.bz_map_host = QWidget()
        self.bz_map_host.setStyleSheet("background:transparent;")
        self.bz_map_lay = QVBoxLayout(self.bz_map_host)
        self.bz_map_lay.setContentsMargins(2, 2, 2, 4)
        self.bz_map_lay.setSpacing(8)
        self.bz_snake_board = _BzSnakeBoard()
        self.bz_snake_board.floorSelected.connect(self._bz_on_floor_clicked)
        self.bz_map_lay.addWidget(self.bz_snake_board)
        self.bz_map_lay.addStretch(1)
        self.bz_map_scroll.setWidget(self.bz_map_host)
        bpv.addWidget(self.bz_map_scroll, 1)
        v.addWidget(self.bz_board_panel, 1)
        return tab

    # ── 子页 2：角色信息（复刻游戏内「武学 → 百战」界面）──────
    def _bz_build_role_tab(self):
        h = _host_mod()
        tab = QWidget()
        v = QVBoxLayout(tab)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)

        # 第 1 行：角色选择 + 快照信息 + 精 / 耐 / 周次数 / 已学 数值条
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        lb_r = QLabel("当前角色")
        lb_r.setObjectName("subHint")
        row1.addWidget(lb_r)

        self.bz_sel_role = h.SelectBox([], width=196, parent=self)
        self.bz_sel_role.setFixedHeight(30)
        self.bz_sel_role.setStyleSheet(
            "QPushButton#selectBox{height:30px;min-height:30px;max-height:30px;padding:0;border:none;}"
        )
        self.bz_sel_role.changed.connect(self._bz_on_role_changed)
        row1.addWidget(self.bz_sel_role)

        self.bz_lb_rname = QLabel("")
        self.bz_lb_rname.setVisible(False)
        self.bz_lb_rmeta = QLabel("")
        self.bz_lb_rmeta.setObjectName("subHint")
        row1.addWidget(self.bz_lb_rmeta)
        row1.addStretch(1)

        def _stat_pill(prefix: str, val_color: str, tadpole: str = ""):
            box = QFrame()
            box.setObjectName("bzStatPill")
            box.setFixedHeight(28)
            bh = QHBoxLayout(box)
            bh.setContentsMargins(8 if tadpole else 9, 0, 9, 0)
            bh.setSpacing(4)
            if tadpole:
                ic = QLabel()
                ic.setFixedSize(15, 15)
                ic.setAlignment(Qt.AlignCenter)
                ic.setStyleSheet("background:transparent;border:none;")
                ic.setPixmap(_make_tadpole_pixmap(tadpole, 15))
                bh.addWidget(ic)
            lp = QLabel(prefix)
            lp.setStyleSheet("font-size:12px;font-weight:600;background:transparent;border:none;")
            lv = QLabel("—")
            lv.setStyleSheet(f"color:{val_color};font-size:12.5px;font-weight:700;background:transparent;border:none;")
            bh.addWidget(lp)
            bh.addWidget(lv)
            row1.addWidget(box)
            return box, lv

        self._bz_pill_spirit, self.bz_v_spirit = _stat_pill("精", "#B57BFF", tadpole="spirit")
        self._bz_pill_endur, self.bz_v_endur = _stat_pill("耐", "#D9A13B", tadpole="endur")
        self._bz_pill_times, self.bz_v_times = _stat_pill("周次数", "#5CC9A7")

        self.bz_btn_sprint = QPushButton("精耐冲刺")
        self.bz_btn_sprint.setObjectName("pdBtn")
        self.bz_btn_sprint.setCursor(Qt.PointingHandCursor)
        self.bz_btn_sprint.setFixedHeight(28)
        self.bz_btn_sprint.setStyleSheet(
            "QPushButton#pdBtn{height:26px;min-height:26px;max-height:26px;padding:0 11px;border-radius:8px;font-size:12px;}"
        )
        self.bz_btn_sprint.clicked.connect(self._bz_open_sprint_dialog)
        row1.addWidget(self.bz_btn_sprint)
        v.addLayout(row1)

        # 第 2 行：游戏内同款 5 件套筛选栏（全部严格统一外框 32px 高、圆角 9px）
        bar = QHBoxLayout()
        bar.setSpacing(6)
        _sel_qss = "QPushButton#selectBox{height:32px;min-height:32px;max-height:32px;padding:0;border:none;}"
        self.bz_ed_skill_search = QLineEdit()
        self.bz_ed_skill_search.setPlaceholderText("招式名/首领名")
        self.bz_ed_skill_search.setClearButtonEnabled(True)
        self.bz_ed_skill_search.setFixedWidth(168)
        self.bz_ed_skill_search.setFixedHeight(32)
        self.bz_ed_skill_search.setStyleSheet(
            "QLineEdit{height:30px;min-height:30px;max-height:30px;border-radius:9px;padding:0 10px;font-size:12.5px;}"
        )
        self.bz_ed_skill_search.textChanged.connect(lambda _="": self._bz_render_role())
        bar.addWidget(self.bz_ed_skill_search)

        eff_items = [(0, "全部效果", None)]
        type_names = getattr(baizhan_stat, "SKILL_TYPE_NAMES", {}) if baizhan_stat else {}
        for tid in sorted(type_names):
            eff_items.append((tid, type_names[tid], None))
        self.bz_sel_effect = h.SelectBox(eff_items, value=0, width=124, parent=self)
        self.bz_sel_effect.setFixedHeight(32)
        self.bz_sel_effect.setStyleSheet(_sel_qss)
        self.bz_sel_effect.changed.connect(lambda _=0: self._bz_render_role())
        bar.addWidget(self.bz_sel_effect)

        self.bz_sel_cost = h.SelectBox(
            [(0, "全部消耗", None), (1, "消耗1点", None), (2, "消耗2点", None), (3, "消耗3点", None)],
            value=0, width=100, parent=self,
        )
        self.bz_sel_cost.setFixedHeight(32)
        self.bz_sel_cost.setStyleSheet(_sel_qss)
        self.bz_sel_cost.changed.connect(lambda _=0: self._bz_render_role())
        bar.addWidget(self.bz_sel_cost)

        self.bz_sel_color = h.SelectBox(
            [
                ("all", "全部颜色", None),
                ("无色", "无色招式", None),
                ("黄", "黄色", None),
                ("蓝", "蓝色", None),
                ("绿", "绿色", None),
                ("红", "红色", None),
                ("紫", "紫色", None),
                ("黑", "黑色", None),
            ],
            value="all", width=98, parent=self,
        )
        self.bz_sel_color.setFixedHeight(32)
        self.bz_sel_color.setStyleSheet(_sel_qss)
        self.bz_sel_color.changed.connect(lambda _="all": self._bz_render_role())
        bar.addWidget(self.bz_sel_color)

        self.bz_sel_tier = h.SelectBox(
            [("all", "全部重数", None)] + [(f"lv:{i}", _cn_level(i), None) for i in range(1, 14)],
            value="all", width=98, parent=self,
        )
        self.bz_sel_tier.setFixedHeight(32)
        self.bz_sel_tier.setStyleSheet(_sel_qss)
        self.bz_sel_tier.changed.connect(lambda _="all": self._bz_render_role())
        bar.addWidget(self.bz_sel_tier)

        bar.addStretch(1)
        v.addLayout(bar)

        # 游戏内风格大画板：8 列圆角技能图标网格（整页一镜到底，按重数从高到低）
        self.bz_role_panel = QFrame()
        self.bz_role_panel.setObjectName("bzSkillPanel")
        pv = QVBoxLayout(self.bz_role_panel)
        pv.setContentsMargins(6, 6, 6, 6)
        pv.setSpacing(0)

        self.bz_role_scroll = QScrollArea()
        self.bz_role_scroll.setWidgetResizable(True)
        self.bz_role_scroll.setFrameShape(QFrame.NoFrame)
        self.bz_role_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.bz_role_host = QWidget()
        self.bz_role_host.setStyleSheet("background:transparent;")
        self.bz_role_lay = QVBoxLayout(self.bz_role_host)
        self.bz_role_lay.setContentsMargins(8, 8, 8, 12)
        self.bz_role_lay.setSpacing(6)
        self.bz_role_scroll.setWidget(self.bz_role_host)
        pv.addWidget(self.bz_role_scroll, 1)
        v.addWidget(self.bz_role_panel, 1)
        return tab

    # ── 子页 3：多号总览（齿轮设置里开启后显示）──────────────
    def _bz_build_overview_tab(self):
        tab = QWidget()
        v = QVBoxLayout(tab)
        v.setContentsMargins(0, 2, 0, 0)
        v.setSpacing(8)

        self.bz_ov_panel = _BzClickCard()
        self.bz_ov_panel.setCursor(Qt.ArrowCursor)
        self.bz_ov_panel.setStyleSheet("background:transparent;border:none;")
        pv = QVBoxLayout(self.bz_ov_panel)
        pv.setContentsMargins(8, 8, 8, 8)
        pv.setSpacing(0)

        self.bz_ov_scroll = QScrollArea()
        self.bz_ov_scroll.setWidgetResizable(True)
        self.bz_ov_scroll.setFrameShape(QFrame.NoFrame)
        self.bz_ov_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.bz_ov_host = QWidget()
        self.bz_ov_host.setStyleSheet("background:transparent;")
        self.bz_ov_lay = QVBoxLayout(self.bz_ov_host)
        self.bz_ov_lay.setContentsMargins(4, 2, 4, 8)
        self.bz_ov_lay.setSpacing(6)
        self.bz_ov_scroll.setWidget(self.bz_ov_host)
        pv.addWidget(self.bz_ov_scroll, 1)
        v.addWidget(self.bz_ov_panel, 1)
        return tab

    # ── 公共入口 & 页签切换 ───────────────────────────────────
    def _bz_switch_tab(self, key: str):
        if key not in ("map", "role", "overview"):
            key = "map"
        self._bz_active_tab = key
        idx = {"map": 0, "role": 1, "overview": 2}.get(key, 0)
        if hasattr(self, "bz_stack"):
            self.bz_stack.setCurrentIndex(idx)
        for k, b in (getattr(self, "bz_tab_btns", {}) or {}).items():
            b.setChecked(k == key)
        if key == "map":
            self._bz_render_map()
        elif key == "overview":
            self._bz_render_overview()
        else:
            self._bz_render_role()

    def _bz_overview_cols(self) -> list[tuple[str, str]]:
        defaults = list(getattr(baizhan_stat, "OVERVIEW_CORE_COLS", ()) or ())
        short_map = {str(full): str(short) for full, short in defaults}
        raw = self.cfg.get("bz_overview_skills")
        if not isinstance(raw, list) or not raw:
            return defaults
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for item in raw:
            nm = str(item or "").strip()
            if not nm or nm in seen:
                continue
            seen.add(nm)
            out.append((nm, short_map.get(nm, nm[:2])))
            if len(out) >= 8:
                break
        return out or defaults

    def _bz_open_overview_cols_dialog(self):
        h = _host_mod()
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        box_bg = "rgba(0,0,0,0.04)" if light else "rgba(255,255,255,0.05)"
        border = "rgba(0,0,0,0.10)" if light else "rgba(255,255,255,0.12)"

        defaults = [str(f) for f, _s in (getattr(baizhan_stat, "OVERVIEW_CORE_COLS", ()) or ())]
        selected: list[str] = [f for f, _s in self._bz_overview_cols()]

        # 收集可选技能（优先魔盒全量，兜底合并默认 8 项）
        skills_map = (self._bz_box_data or {}).get("skills") or {}
        all_skills: list[tuple[str, dict]] = []
        seen_nm: set[str] = set()
        for _sk, sv in skills_map.items():
            if not isinstance(sv, dict):
                continue
            nm = str(sv.get("name") or "").strip()
            if nm and nm not in seen_nm:
                seen_nm.add(nm)
                all_skills.append((nm, sv))
        for nm in defaults:
            if nm not in seen_nm:
                seen_nm.add(nm)
                all_skills.append((nm, {"name": nm}))
        sel_set_init = set(selected)
        all_skills.sort(key=lambda x: (0 if x[0] in sel_set_init else 1, x[0]))

        dlg = QDialog(self)
        dlg.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        dlg.setAttribute(Qt.WA_TranslucentBackground, True)
        dlg.setFixedWidth(440)
        wrap = QVBoxLayout(dlg)
        wrap.setContentsMargins(12, 12, 12, 12)
        card = h.GlassCard(dlg, 16, h.C_GOLD, solid=True)
        wrap.addWidget(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        lb_title = QLabel("自定义技能列")
        lb_title.setStyleSheet(f"color:{fg};font-size:15px;font-weight:700;background:transparent;")
        head.addWidget(lb_title)
        head.addStretch(1)
        lb_cnt = QLabel(f"{len(selected)} / 8")
        lb_cnt.setStyleSheet(f"color:{sub};font-size:12px;font-weight:700;background:transparent;")
        head.addWidget(lb_cnt)
        bc = h._DialogCloseButton("关闭", dlg)
        bc.clicked.connect(dlg.close)
        head.addWidget(bc)
        v.addLayout(head)

        ed_search = QLineEdit()
        ed_search.setPlaceholderText("搜索招式名")
        ed_search.setClearButtonEnabled(True)
        ed_search.setFixedHeight(30)
        v.addWidget(ed_search)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setFixedHeight(300)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 2, 4, 2)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        scroll.setWidget(host)
        v.addWidget(scroll)

        bg_off = QColor(0, 0, 0, 9) if light else QColor(255, 255, 255, 11)
        bdr_off = QColor(0, 0, 0, 26) if light else QColor(255, 255, 255, 30)
        bg_on = QColor(201, 162, 39, 36) if light else QColor(201, 162, 39, 48)
        bdr_on = QColor("#C9A227")

        def _render_grid():
            self._bz_clear_layout(grid)
            lb_cnt.setText(f"{len(selected)} / 8")
            kw = str(ed_search.text() or "").strip().lower()
            shown = [(nm, sv) for nm, sv in all_skills if (not kw or kw in nm.lower())]
            for idx, (nm, sv) in enumerate(shown):
                is_on = nm in selected
                btn = _BzClickCard()
                btn.setFixedHeight(36)
                btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                btn.setStyleSheet("background:transparent;border:none;")
                btn.set_card_style(bg_on if is_on else bg_off, bdr_on if is_on else bdr_off, bdr_on, radius=8.0, border_width=1.0)
                bh = QHBoxLayout(btn)
                bh.setContentsMargins(8, 4, 8, 4)
                bh.setSpacing(6)

                ilb = QLabel()
                ilb.setFixedSize(22, 22)
                ilb.setStyleSheet("background:transparent;border:none;")
                iid = int(sv.get("icon") or 0)
                pm = self._bz_icons.get(iid) if (getattr(self, "_bz_icons", None) and iid > 0) else None
                if pm is not None and not pm.isNull():
                    ilb.setPixmap(_round_pixmap(pm, 22, 5))
                else:
                    cc = _COLOR_BADGE.get(str(sv.get("color") or ""), "#3C7A74")
                    ilb.setPixmap(_make_monogram_pm(nm, cc, 22, 5))
                bh.addWidget(ilb)

                nlb = QLabel(nm)
                nlb.setStyleSheet(f"color:{fg};font-size:12px;font-weight:{'700' if is_on else '500'};background:transparent;border:none;")
                bh.addWidget(nlb, 1)

                if is_on:
                    mk = QLabel("✓")
                    mk.setStyleSheet("color:#C9A227;font-size:12px;font-weight:700;background:transparent;border:none;")
                    bh.addWidget(mk)

                def _toggle(_=False, s_nm=nm):
                    if s_nm in selected:
                        selected.remove(s_nm)
                    elif len(selected) < 8:
                        selected.append(s_nm)
                    _render_grid()
                btn.clicked.connect(_toggle)
                grid.addWidget(btn, idx // 2, idx % 2)
            row_cnt = (len(shown) + 1) // 2
            grid.setRowStretch(row_cnt, 1)

        ed_search.textChanged.connect(lambda _t="": _render_grid())
        _render_grid()

        foot = QHBoxLayout()
        foot.setSpacing(8)
        btn_reset = QPushButton("恢复默认")
        btn_reset.setObjectName("pdBtn")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.setFixedHeight(28)
        btn_reset.setStyleSheet(
            "QPushButton#pdBtn{height:26px;min-height:26px;max-height:26px;padding:0 12px;border-radius:8px;font-size:12px;}"
        )
        def _reset():
            selected.clear()
            selected.extend(defaults[:8])
            _render_grid()
        btn_reset.clicked.connect(_reset)
        foot.addWidget(btn_reset)
        foot.addStretch(1)

        btn_cancel = QPushButton("取消")
        btn_cancel.setObjectName("pdBtn")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(28)
        btn_cancel.setStyleSheet(
            "QPushButton#pdBtn{height:26px;min-height:26px;max-height:26px;padding:0 12px;border-radius:8px;font-size:12px;}"
        )
        btn_cancel.clicked.connect(dlg.close)
        foot.addWidget(btn_cancel)

        btn_ok = QPushButton("确定")
        btn_ok.setCursor(Qt.PointingHandCursor)
        btn_ok.setFixedHeight(28)
        btn_ok.setStyleSheet(
            "QPushButton{height:26px;min-height:26px;max-height:26px;padding:0 16px;"
            "border-radius:8px;font-size:12px;font-weight:700;color:#21180A;"
            "background:#C9A227;border:1px solid #C9A227;}"
            "QPushButton:hover{background:#D8B138;}"
        )
        def _save():
            self.cfg["bz_overview_skills"] = list(selected[:8])
            if not getattr(self, "no_save", False):
                try:
                    self._save_cfg()
                except Exception:
                    pass
                try:
                    self._sync_schedule_push()
                except Exception:
                    pass
            dlg.close()
            self._bz_render_overview()
        btn_ok.clicked.connect(_save)
        foot.addWidget(btn_ok)
        v.addLayout(foot)

        self._bz_ov_cols_dlg = dlg
        self._bz_center_dialog(dlg)

    def _bz_render_overview(self):
        h = _host_mod()
        if not hasattr(self, "bz_ov_lay"):
            return
        self._bz_clear_layout(self.bz_ov_lay)
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        panel_bg = QColor(0, 0, 0, 6) if light else QColor(255, 255, 255, 8)
        panel_bdr = QColor(0, 0, 0, 26) if light else QColor(255, 255, 255, 28)
        self.bz_ov_panel.set_card_style(panel_bg, panel_bdr, panel_bdr, radius=12.0, border_width=1.0)

        roles = list(getattr(self, "_bz_roles", None) or [])
        if not roles:
            lb = QLabel("未检测到本机或云端百战角色")
            lb.setAlignment(Qt.AlignCenter)
            lb.setStyleSheet(f"color:{sub};font-size:13px;padding:36px;")
            self.bz_ov_lay.addWidget(lb)
            self.bz_ov_lay.addStretch(1)
            return

        skills_map = (self._bz_box_data or {}).get("skills") or {}
        name_to_sid: dict[str, int] = {}
        for sk, sv in skills_map.items():
            if isinstance(sv, dict) and sv.get("name"):
                try:
                    name_to_sid[str(sv["name"]).strip()] = int(sv.get("id") or sk)
                except (TypeError, ValueError):
                    pass
        core_cols = self._bz_overview_cols()

        # 表头
        hdr = QWidget()
        hdr.setFixedHeight(30)
        hdr.setStyleSheet("background:transparent;")
        hh = QHBoxLayout(hdr)
        hh.setContentsMargins(10, 0, 10, 0)
        hh.setSpacing(4)
        def _hc(txt: str, w: int, align=Qt.AlignCenter, tip: str = ""):
            lb = QLabel(txt)
            lb.setFixedWidth(w)
            lb.setAlignment(align | Qt.AlignVCenter)
            lb.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
            if tip:
                lb.setToolTip(tip)
            hh.addWidget(lb)
        _hc("角色 · 区服", 144, Qt.AlignLeft)
        _hc("精", 54)
        _hc("耐", 54)
        _hc("周次数", 50)
        _hc("≥10重", 44)
        _hc("≥12重", 44)
        _hc("已学", 44)
        for full_nm, short in core_cols:
            _hc(short, 38, Qt.AlignCenter, full_nm)
        hh.addStretch(1)
        btn_cols = QPushButton("自定义")
        btn_cols.setObjectName("pdBtn")
        btn_cols.setCursor(Qt.PointingHandCursor)
        btn_cols.setFixedHeight(24)
        btn_cols.setStyleSheet(
            "QPushButton#pdBtn{height:22px;min-height:22px;max-height:22px;padding:0 10px;border-radius:7px;font-size:11.5px;}"
        )
        btn_cols.clicked.connect(self._bz_open_overview_cols_dialog)
        hh.addWidget(btn_cols)
        self.bz_ov_lay.addWidget(hdr)

        row_bg = QColor(0, 0, 0, 9) if light else QColor(255, 255, 255, 11)
        row_bdr = QColor(0, 0, 0, 24) if light else QColor(255, 255, 255, 26)
        for r in roles:
            guid = str(r.get("guid") or "")
            nm = str(r.get("name") or guid)
            srv = str(r.get("server") or "")
            is_cloud = (r.get("source") == "cloud")
            levels = r.get("levels") or {}
            cnt_all = sum(1 for v in levels.values() if int(v or 0) > 0)
            cnt_10 = sum(1 for v in levels.values() if int(v or 0) >= 10)
            cnt_12 = sum(1 for v in levels.values() if int(v or 0) >= 12)
            mt = r.get("monster_times")
            mt_txt = f"{mt[0]}+{mt[1]}" if mt else "—"

            row_card = _BzClickCard()
            row_card.setFixedHeight(44)
            row_card.setStyleSheet("background:transparent;border:none;")
            row_card.set_card_style(row_bg, row_bdr, QColor("#C9A227"), radius=9.0, border_width=1.0)
            rh = QHBoxLayout(row_card)
            rh.setContentsMargins(10, 0, 10, 0)
            rh.setSpacing(4)

            name_box = QWidget()
            name_box.setFixedWidth(144)
            name_box.setStyleSheet("background:transparent;")
            nbh = QHBoxLayout(name_box)
            nbh.setContentsMargins(0, 0, 0, 0)
            nbh.setSpacing(4)
            nlb = QLabel(f"{nm} · {srv}" if srv else nm)
            nlb.setStyleSheet(f"color:{fg};font-size:12px;font-weight:700;background:transparent;")
            nbh.addWidget(nlb)
            if is_cloud:
                clb = QLabel("云")
                clb.setFixedSize(16, 16)
                clb.setAlignment(Qt.AlignCenter)
                clb.setStyleSheet(
                    "color:#5CA8F0;background:rgba(92,168,240,0.16);border-radius:4px;font-size:10px;font-weight:700;"
                )
                nbh.addWidget(clb)
            nbh.addStretch(1)
            rh.addWidget(name_box)

            def _vc(txt: str, w: int, color: str, bold: bool = False):
                lb = QLabel(txt)
                lb.setFixedWidth(w)
                lb.setAlignment(Qt.AlignCenter)
                lb.setStyleSheet(
                    f"color:{color};font-size:12px;font-weight:{'700' if bold else '500'};background:transparent;"
                )
                rh.addWidget(lb)

            _vc(str(int(r.get("spirit") or 0)), 54, "#B57BFF" if not light else "#8F4EDB", True)
            _vc(str(int(r.get("endurance") or 0)), 54, "#D9A13B" if not light else "#B87A14", True)
            _vc(mt_txt, 50, "#5CC9A7" if not light else "#1E8F6E", True)
            _vc(str(cnt_10), 44, fg, True)
            _vc(str(cnt_12), 44, "#C98A1A" if cnt_12 else sub, True)
            _vc(str(cnt_all), 44, sub, False)

            role_sex = int(r.get("sex") or 0)
            for full_nm, _short in core_cols:
                sid = name_to_sid.get(full_nm, 0)
                lv = int(levels.get(sid, 0) or 0) if sid > 0 else 0
                if lv > 0:
                    _vc(str(lv), 38, _level_color(lv, light), True)
                else:
                    srec = skills_map.get(str(sid)) if sid > 0 else None
                    utag = _unlearned_tag(srec, role_sex, sid, full_nm)
                    _vc(utag if utag != "未学" else "—", 38, sub, False)
            rh.addStretch(1)

            def _jump(_=False, g=guid):
                self._bz_cur_guid = g
                if hasattr(self, "bz_sel_role"):
                    self.bz_sel_role.blockSignals(True)
                    self.bz_sel_role.set_value(g)
                    self.bz_sel_role.blockSignals(False)
                self._bz_switch_tab("role")
            row_card.clicked.connect(_jump)
            self.bz_ov_lay.addWidget(row_card)

        self.bz_ov_lay.addStretch(1)

    def _bz_open_sprint_dialog(self):
        role = self._bz_current_role()
        if not role:
            return
        h = _host_mod()
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        box_bg = "rgba(0,0,0,0.04)" if light else "rgba(255,255,255,0.05)"
        border = "rgba(0,0,0,0.10)" if light else "rgba(255,255,255,0.12)"

        levels = role.get("levels") or {}
        role_sex = int(role.get("sex") or 0)
        skills_map = (self._bz_box_data or {}).get("skills") or {}
        bosses_map = (self._bz_box_data or {}).get("bosses") or {}
        week_map = (self._bz_box_data or {}).get("map") or []
        core_names = set(getattr(baizhan_stat, "CORE_SKILL_NAMES", ()) or ())

        def _is_mismatch(srec_obj, s_id, s_nm):
            return bool(baizhan_stat and hasattr(baizhan_stat, "skill_sex_mismatch")
                        and baizhan_stat.skill_sex_mismatch(srec=srec_obj, role_sex=role_sex, sid=s_id, name=s_nm))

        cnt_12 = sum(1 for v in levels.values() if int(v or 0) >= 12)
        cnt_10 = sum(1 for v in levels.values() if int(v or 0) >= 10)
        cnt_8 = sum(1 for v in levels.values() if int(v or 0) >= 8)
        eligible_skills = [
            (sk, srec) for sk, srec in skills_map.items()
            if isinstance(srec, dict) and not _is_mismatch(srec, int(srec.get("id") or sk or 0), str(srec.get("name") or ""))
        ]
        total_known = len(eligible_skills) or len(levels)
        cnt_un = max(0, total_known - sum(1 for v in levels.values() if int(v or 0) > 0))

        def _best_floor(sid: int, snm: str) -> dict | None:
            drops_b = set()
            srec = skills_map.get(str(sid)) or {}
            for b in (srec.get("bosses") or ()):
                if str(b).strip():
                    drops_b.add(str(b).strip())
            for bn, bi in bosses_map.items():
                for dr in (bi.get("drops") or ()):
                    if isinstance(dr, dict) and ((sid > 0 and int(dr.get("id") or 0) == sid) or str(dr.get("name") or "").strip() == snm):
                        drops_b.add(str(bn).strip())
                        break
            cands = [fl for fl in week_map if str(fl.get("boss_name") or "").strip() in drops_b]
            if not cands:
                return None
            def _score(fl):
                eid = str((fl.get("effect") or {}).get("id") or "")
                pri = 0 if eid == "3" else (1 if eid == "2" else (2 if eid in ("1", "7", "4") else 3))
                return (pri, 0 if int(fl.get("floor") or 0) >= 81 else 1, -int(fl.get("floor") or 0))
            cands.sort(key=_score)
            return cands[0]

        core_low = []
        near_up = []
        for sk, srec in skills_map.items():
            if not isinstance(srec, dict):
                continue
            sid = int(srec.get("id") or sk or 0)
            snm = str(srec.get("name") or "").strip()
            if _is_mismatch(srec, sid, snm):
                continue
            lv = int(levels.get(sid, 0) or 0)
            if snm in core_names and lv < 10:
                core_low.append((lv, sid, snm, srec))
            elif lv in (9, 11):
                bf = _best_floor(sid, snm)
                if bf is not None:
                    near_up.append((lv, sid, snm, srec, bf))
        core_low.sort(key=lambda x: (x[0], x[2]))
        near_up.sort(key=lambda x: (-x[0], x[2]))

        dlg = QDialog(self)
        dlg.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        dlg.setAttribute(Qt.WA_TranslucentBackground, True)
        dlg.setFixedWidth(500)
        wrap = QVBoxLayout(dlg)
        wrap.setContentsMargins(12, 12, 12, 12)
        card = h.GlassCard(dlg, 16, h.C_GOLD, solid=True)
        wrap.addWidget(card)
        v = QVBoxLayout(card)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(10)

        head = QHBoxLayout()
        t = QLabel(f"{role.get('name') or ''} · 精耐冲刺分析")
        t.setStyleSheet(f"color:{fg};font-size:15px;font-weight:700;background:transparent;")
        head.addWidget(t, 1)
        bc = h._DialogCloseButton("关闭", dlg)
        bc.clicked.connect(dlg.close)
        head.addWidget(bc)
        v.addLayout(head)

        kpi = QHBoxLayout()
        kpi.setSpacing(6)
        for label, val, col in (
            ("精", str(int(role.get("spirit") or 0)), "#B57BFF" if not light else "#8F4EDB"),
            ("耐", str(int(role.get("endurance") or 0)), "#D9A13B" if not light else "#B87A14"),
            ("≥12重", str(cnt_12), "#C98A1A"),
            ("≥10重", str(cnt_10), fg),
            ("≥8重", str(cnt_8), fg),
            ("未学", str(cnt_un), sub),
        ):
            pill = QFrame()
            pill.setStyleSheet(f"QFrame{{background:{box_bg};border:1px solid {border};border-radius:7px;}}")
            ph = QHBoxLayout(pill)
            ph.setContentsMargins(8, 4, 8, 4)
            ph.setSpacing(4)
            kl = QLabel(label)
            kl.setStyleSheet(f"color:{sub};font-size:11px;border:none;background:transparent;")
            vl = QLabel(val)
            vl.setStyleSheet(f"color:{col};font-size:12px;font-weight:700;border:none;background:transparent;")
            ph.addWidget(kl)
            ph.addWidget(vl)
            kpi.addWidget(pill)
        kpi.addStretch(1)
        v.addLayout(kpi)

        def _add_sec(title_txt: str, rows_data: list):
            lt = QLabel(title_txt)
            lt.setStyleSheet(f"color:{sub};font-size:11.5px;font-weight:700;background:transparent;")
            v.addWidget(lt)
            if not rows_data:
                empty = QLabel("当前已全部达标 ✓")
                empty.setStyleSheet("color:#2E9A68;font-size:12px;background:transparent;padding:4px 0;")
                v.addWidget(empty)
                return
            for item in rows_data[:6]:
                lv, sid, snm, srec, bf = item
                rw = QHBoxLayout()
                rw.setSpacing(8)
                il = QLabel()
                il.setFixedSize(24, 24)
                ipm = self._bz_icons.get(int(srec.get("icon") or 0)) if int(srec.get("icon") or 0) > 0 else None
                if ipm is not None and not ipm.isNull():
                    il.setPixmap(_round_pixmap(ipm, 24, 5))
                else:
                    il.setPixmap(_make_monogram_pm(snm, _COLOR_BADGE.get(str(srec.get("color") or ""), "#3C7A74"), 24, 5))
                rw.addWidget(il)
                nl = QLabel(snm)
                nl.setStyleSheet(f"color:{fg};font-size:12.5px;font-weight:600;background:transparent;")
                rw.addWidget(nl, 1)
                lvl = QLabel(f"{_CN_NUM.get(lv, str(lv))}重" if lv > 0 else "未学")
                lvl.setStyleSheet(f"color:{_level_color(lv, light) if lv > 0 else sub};font-size:11.5px;font-weight:700;background:transparent;")
                rw.addWidget(lvl)
                if bf is not None:
                    fn = int(bf.get("floor") or 0)
                    es, ec = _bz_eff_short_and_color(bf.get("effect"))
                    ftxt = f"{fn}层 {bf.get('boss_name')}" + (f" · {es}" if es else "")
                    fb = QPushButton(ftxt)
                    fb.setCursor(Qt.PointingHandCursor)
                    fb.setFixedHeight(26)
                    fb.setStyleSheet(
                        f"QPushButton{{color:{ec if es else fg};background:{box_bg};border:1px solid {ec if es else border};"
                        "border-radius:6px;padding:0 8px;font-size:11px;font-weight:600;min-width:0;}"
                        "QPushButton:hover{border-color:#C9A227;}"
                    )
                    fb.clicked.connect(lambda _=False, floor_num=fn, d=dlg: (d.close(), self._bz_locate_floor_on_map(floor_num)))
                    rw.addWidget(fb)
                v.addLayout(rw)

        core_rows = [(lv, sid, snm, srec, _best_floor(sid, snm)) for lv, sid, snm, srec in core_low]
        _add_sec("核心常用书（低于十重 · 点击定位本周优选层）", core_rows)
        _add_sec("差 1 重升档（九重/十一重 · 本周有掉落）", near_up)

        self._bz_sprint_dlg = dlg
        self._bz_center_dialog(dlg)

    def _bz_open_role_tab(self):
        """供「茗伊快照 → 百战信息」页签一键跳转调用。"""
        self._switch_page(19)
        self._bz_switch_tab("role")

    def _bz_on_enter(self):
        if not getattr(self, "_bz_loaded", False):
            self._bz_loaded = True
            self._bz_box_data = baizhan_stat.load_cached_box_data() if baizhan_stat else {}
            self._bz_reload_local(render=False)
            # 缓存为空或超过 6 小时自动后台静默同步一次魔盒数据
            upd = int((self._bz_box_data or {}).get("updated_at") or 0)
            has_map = bool((self._bz_box_data or {}).get("map"))
            if not has_map or (time.time() - upd > 6 * 3600):
                self._bz_sync_box(manual=False)
            self._bz_render_map()
            self._bz_render_role()
        else:
            # 每次切回都刷新一次视图以同步皮肤或当前角色
            if self._bz_active_tab == "map":
                self._bz_render_map()
            else:
                self._bz_render_role()

    def _bz_apply_style(self):
        if not getattr(self, "_bz_loaded", False):
            return
        if self._bz_active_tab == "map":
            self._bz_render_map()
        elif self._bz_active_tab == "overview":
            self._bz_render_overview()
        else:
            self._bz_render_role()

    def _bz_on_icons_updated(self):
        if not getattr(self, "_bz_loaded", False):
            return
        if not getattr(self, "_bz_icon_timer", None):
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(120)
            t.timeout.connect(self._bz_apply_style)
            self._bz_icon_timer = t
        self._bz_icon_timer.start()

    # ── 数据加载与魔盒同步 ────────────────────────────────────
    def _bz_client_root(self) -> str:
        if hasattr(self, "_money_root"):
            try:
                r = str(self._money_root() or "").strip()
                if r:
                    return r
            except Exception:
                pass
        return str(getattr(self, "userdata", "") or self.cfg.get("manual_client_path") or "").strip()

    def _bz_sync_pre_flush(self, force: bool = False) -> bool:
        if baizhan_stat is None or getattr(self, "no_save", False):
            return False
        now_t = time.time()
        if not force and now_t - float(getattr(self, "_bz_pre_flush_at", 0) or 0) < 60.0:
            return False
        self._bz_pre_flush_at = now_t
        try:
            local_roles, _db = baizhan_stat.load_local_roles(self._bz_client_root())
            if not local_roles:
                return False
            return bool(baizhan_stat.save_synced_roles(local_roles))
        except Exception:
            return False

    def _bz_reload_local(self, render: bool = True):
        if baizhan_stat is None:
            self._bz_roles = []
            self._bz_db_path = ""
        else:
            local_roles, self._bz_db_path = baizhan_stat.load_local_roles(self._bz_client_root())
            if local_roles and not getattr(self, "no_save", False):
                try:
                    baizhan_stat.save_synced_roles(local_roles)
                except Exception:
                    pass
            synced_map = baizhan_stat.load_synced_roles()
            self._bz_roles = baizhan_stat.merge_local_and_synced_roles(local_roles, synced_map)
        self._bz_fill_role_selector()
        if render:
            if self._bz_active_tab == "overview":
                self._bz_render_overview()
            else:
                self._bz_render_role()
                self._bz_render_map()

    def _bz_fill_role_selector(self):
        sel = getattr(self, "bz_sel_role", None)
        if sel is None:
            return
        items = []
        for r in self._bz_roles:
            guid = str(r.get("guid") or "")
            nm = str(r.get("name") or guid)
            srv = str(r.get("server") or "")
            label = f"{nm} · {srv}" if srv else nm
            items.append((guid, label, None))
        if not items:
            items = [("__none__", "未检测到本机百战统计角色", None)]
        keys = [k for k, _, _ in items]
        keep = str(self.cfg.get("bz_role_guid") or "")
        cur = keep if keep in keys else keys[0]
        sel.set_items(items, cur)
        sel.update()
        self._bz_cur_guid = cur

    def _bz_current_role(self) -> dict | None:
        guid = getattr(self, "_bz_cur_guid", "")
        for r in self._bz_roles:
            if str(r.get("guid") or "") == guid:
                return r
        return self._bz_roles[0] if self._bz_roles else None

    def _bz_on_role_changed(self, key: str):
        self._bz_cur_guid = str(key or "")
        if not getattr(self, "no_save", False) and self._bz_cur_guid and self._bz_cur_guid != "__none__":
            self.cfg["bz_role_guid"] = self._bz_cur_guid
            try:
                self._save_cfg()
            except Exception:
                pass
        self._bz_render_role()

    def _bz_sync_box(self, manual: bool = False):
        w = getattr(self, "_bz_sync_worker", None)
        if w is not None and w.isRunning():
            return
        all_ids = set()
        for r in self._bz_roles:
            for sid in (r.get("levels") or {}).keys():
                try:
                    all_ids.add(int(sid))
                except (TypeError, ValueError):
                    pass
        if hasattr(self, "bz_btn_sync"):
            self.bz_btn_sync.setEnabled(False)
            self.bz_btn_sync.setText("同步中…")
        worker = _BaizhanSyncWorker(extra_skill_ids=sorted(all_ids), parent=self)
        worker.finished_ok.connect(self._bz_on_sync_done)
        self._bz_sync_worker = worker
        worker.start()

    def _bz_on_sync_done(self, data, msg: str):
        if hasattr(self, "bz_btn_sync"):
            self.bz_btn_sync.setEnabled(True)
            self.bz_btn_sync.setText("同步魔盒数据")
        if isinstance(data, dict) and data:
            self._bz_box_data = data
        self._bz_render_map()
        self._bz_render_role()

    # ── 渲染：百战地图（顶部详情卡 + 10 列蛇形棋盘）────────────
    def _bz_set_map_range(self, rk: str):
        self._bz_map_range = rk
        b = (getattr(self, "_bz_range_btns", {}) or {}).get(rk)
        if b is not None and not b.isChecked():
            b.setChecked(True)
        self._bz_render_map()

    def _bz_on_map_filter(self, _checked: bool):
        self._bz_render_map()

    def _bz_on_floor_clicked(self, fl: dict):
        if not isinstance(fl, dict):
            return
        self._bz_selected_floor = int(fl.get("floor") or 0)
        self._bz_open_boss_dialog(str(fl.get("boss_name") or ""), fl)

    def _bz_select_floor(self, fl: dict):
        if not isinstance(fl, dict):
            return
        self._bz_selected_floor = int(fl.get("floor") or 0)
        if hasattr(self, "bz_snake_board"):
            self.bz_snake_board.set_selected_floor(self._bz_selected_floor)

    def _bz_on_need_changed(self, mode: str):
        self._bz_need_mode = str(mode or "all")
        self._bz_render_map()

    def _bz_copy_map_image(self):
        board = getattr(self, "bz_snake_board", None)
        if board is None:
            return
        rng_labels = {
            "81-130": "挑战 81-130",
            "101-130": "后30层 101-130",
            "1-80": "练习 1-80",
            "all": "全部 1-130",
        }
        title = "百战异闻录 · " + rng_labels.get(getattr(self, "_bz_map_range", "81-130"), "本周地图")
        sub = self.bz_lb_week.text() if hasattr(self, "bz_lb_week") else ""
        pm = board.render_export_pixmap(title=title, subtitle=sub)
        if not pm.isNull():
            QApplication.clipboard().setPixmap(pm)
            btn = getattr(self, "bz_btn_copy_map", None)
            if btn is not None:
                btn.setText("已复制 ✓")
                QTimer.singleShot(1800, lambda: btn.setText("复制地图") if btn else None)

    def _bz_locate_floor_on_map(self, fnum: int):
        fnum = int(fnum or 0)
        if fnum <= 0:
            return
        self._bz_switch_tab("map")
        target_range = "81-130" if fnum >= 81 else "1-80"
        self._bz_map_range = target_range
        b = (getattr(self, "_bz_range_btns", {}) or {}).get(target_range)
        if b is not None:
            b.setChecked(True)
        if hasattr(self, "bz_ed_map_search"):
            self.bz_ed_map_search.blockSignals(True)
            self.bz_ed_map_search.setText("")
            self.bz_ed_map_search.blockSignals(False)
        self._bz_need_mode = "all"
        sel_need = getattr(self, "bz_sel_need", None)
        if sel_need is not None:
            sel_need.blockSignals(True)
            sel_need.set_value("all")
            sel_need.blockSignals(False)
        self._bz_selected_floor = fnum
        self._bz_render_map()
        scroll = getattr(self, "bz_map_scroll", None)
        board = getattr(self, "bz_snake_board", None)
        if scroll is not None and board is not None:
            scroll.verticalScrollBar().setValue(board.y_for_floor(fnum))

    def _bz_find_skill_rec(self, item: dict) -> tuple[int, str, dict]:
        skills_map = (self._bz_box_data or {}).get("skills") or {}
        sid = int(item.get("id") or 0)
        nm = str(item.get("name") or "").strip()
        if sid > 0 and str(sid) in skills_map:
            rec = skills_map[str(sid)]
            return sid, nm or str(rec.get("name") or f"技能 #{sid}"), rec
        if nm:
            for k, rec in skills_map.items():
                if isinstance(rec, dict) and str(rec.get("name") or "").strip() == nm:
                    try:
                        return int(rec.get("id") or k), nm, rec
                    except (TypeError, ValueError):
                        return 0, nm, rec
        return sid, nm or (f"技能 #{sid}" if sid else "未知技能"), {}

    def _bz_render_floor_detail(self, fl: dict | None):
        h = _host_mod()
        if not hasattr(self, "bz_detail_card"):
            return
        self._bz_selected_floor_obj = dict(fl) if isinstance(fl, dict) else None
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        card_bg = QColor(0, 0, 0, 8) if light else QColor(255, 255, 255, 10)
        border_c = QColor(0, 0, 0, 28) if light else QColor(255, 255, 255, 30)
        self.bz_detail_card.set_card_style(card_bg, border_c, border_c, radius=12.0, border_width=1.0)

        self._bz_clear_layout(self.bz_det_skills_lay)
        if not isinstance(fl, dict) or not fl.get("boss_name"):
            self.bz_det_ava.clear()
            self.bz_det_title.setText("请选择百战楼层")
            self.bz_det_title.setStyleSheet(f"color:{fg};font-size:15px;font-weight:700;background:transparent;border:none;")
            self.bz_det_eff_tag.setVisible(False)
            self.bz_det_desc.setText("")
            self.bz_det_btn_guide.setEnabled(False)
            return

        bosses = (self._bz_box_data or {}).get("bosses") or {}
        fnum = int(fl.get("floor") or 0)
        bname = str(fl.get("boss_name") or "未知首领")
        binfo = bosses.get(bname) or {}
        eff = fl.get("effect") if isinstance(fl.get("effect"), dict) else None
        self.bz_det_btn_guide.setEnabled(True)

        av_url = str(binfo.get("avatar") or "").strip()
        pm = self._bz_boss_avatars.get(av_url) if (getattr(self, "_bz_boss_avatars", None) and av_url) else None
        if pm is None:
            iid = int(binfo.get("icon") or 0)
            pm = self._bz_icons.get(iid) if iid > 0 else None
        if pm is not None and not pm.isNull():
            self.bz_det_ava.setPixmap(_round_pixmap(pm, 52, 10))
        else:
            self.bz_det_ava.setPixmap(_make_monogram_pm(bname, "#3A6EA5", 52, 10))

        prefix = f"第 {fnum} 层 · " if fnum > 0 else ""
        self.bz_det_title.setText(f"{prefix}{bname}")
        self.bz_det_title.setStyleSheet(f"color:{fg};font-size:15px;font-weight:700;background:transparent;border:none;")

        if eff and eff.get("name"):
            eshort, ecol = _bz_eff_short_and_color(eff)
            tag_fg = ecol if light else QColor(ecol or "#E9C46A").lighter(130).name()
            self.bz_det_eff_tag.setText(f" {eshort or eff['name']} ")
            self.bz_det_eff_tag.setStyleSheet(
                f"color:{tag_fg};font-size:11px;font-weight:700;"
                f"background:{'rgba(201,151,44,0.14)' if light else 'rgba(201,151,44,0.22)'};"
                "border:none;border-radius:5px;padding:1px 6px;"
            )
            self.bz_det_eff_tag.setVisible(True)
            edesc = str(eff.get("desc") or "").strip()
            self.bz_det_desc.setText(f"{eff['name']}：{edesc}" if edesc else str(eff["name"]))
        else:
            self.bz_det_eff_tag.setVisible(False)
            tips = str(binfo.get("tips") or "").strip()
            self.bz_det_desc.setText(tips or "点击「推荐打法」查看建议携带技能，双击格子也可直接打开")
        self.bz_det_desc.setStyleSheet(f"color:{sub};font-size:11.5px;background:transparent;border:none;")

        role = self._bz_current_role() or {}
        role_levels = role.get("levels") or {}
        role_sex = int(role.get("sex") or 0)
        drops = list(binfo.get("drops") or [])[:6]
        if drops:
            lb_k = QLabel("掉落")
            lb_k.setStyleSheet(f"color:{sub};font-size:11.5px;background:transparent;border:none;")
            self.bz_det_skills_lay.addWidget(lb_k)
            chip_bg = QColor(0, 0, 0, 10) if light else QColor(255, 255, 255, 14)
            chip_bdr = QColor(0, 0, 0, 26) if light else QColor(255, 255, 255, 30)
            for it in drops:
                sid, nm, srec = self._bz_find_skill_rec(it if isinstance(it, dict) else {"name": str(it)})
                chip = _BzClickCard()
                chip.setFixedHeight(26)
                chip.setStyleSheet("background:transparent;border:none;")
                chip.set_card_style(chip_bg, chip_bdr, QColor("#C9A227"), radius=6.0, border_width=1.0)
                ch = QHBoxLayout(chip)
                ch.setContentsMargins(4, 2, 7, 2)
                ch.setSpacing(5)
                ilb = QLabel()
                ilb.setFixedSize(20, 20)
                ilb.setStyleSheet("background:transparent;border:none;")
                iid = int(srec.get("icon") or 0)
                ipm = self._bz_icons.get(iid) if iid > 0 else None
                if ipm is not None and not ipm.isNull():
                    ilb.setPixmap(_round_pixmap(ipm, 20, 4))
                else:
                    cc = _COLOR_BADGE.get(str(srec.get("color") or ""), "#3C7A74")
                    ilb.setPixmap(_make_monogram_pm(nm, cc, 20, 4))
                ch.addWidget(ilb, 0, Qt.AlignVCenter)
                nlb = QLabel(nm)
                nlb.setStyleSheet(f"color:{fg};font-size:11.5px;font-weight:600;background:transparent;border:none;")
                ch.addWidget(nlb, 0, Qt.AlignVCenter)
                if sid > 0 and role_levels:
                    lv = int(role_levels.get(sid, 0) or 0)
                    if lv > 0:
                        lv_txt = _CN_NUM.get(lv, str(lv)) + "重"
                        lc = _level_color(lv, light)
                    else:
                        lv_txt = _unlearned_tag(srec, role_sex, sid, nm)
                        lc = sub
                    llb = QLabel(lv_txt)
                    llb.setStyleSheet(f"color:{lc};font-size:10.5px;font-weight:700;background:transparent;border:none;")
                    ch.addWidget(llb, 0, Qt.AlignVCenter)
                chip.clicked.connect(lambda _=False, s_id=sid, s_nm=nm: self._bz_open_skill_dialog(s_id, s_nm))
                self.bz_det_skills_lay.addWidget(chip)
        self.bz_det_skills_lay.addStretch(1)

    def _bz_clear_layout(self, lay):
        while lay.count():
            item = lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout() is not None:
                self._bz_clear_layout(item.layout())

    def _bz_render_map(self):
        h = _host_mod()
        if not hasattr(self, "bz_snake_board"):
            return
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        panel_bg = QColor(0, 0, 0, 6) if light else QColor(255, 255, 255, 8)
        panel_bdr = QColor(0, 0, 0, 26) if light else QColor(255, 255, 255, 28)
        self.bz_board_panel.set_card_style(panel_bg, panel_bdr, panel_bdr, radius=12.0, border_width=1.0)

        ms = str((self._bz_box_data or {}).get("map_start") or "").strip()[:10]
        if hasattr(self, "bz_lb_week"):
            week_txt = ""
            if ms:
                try:
                    dt0 = datetime.strptime(ms, "%Y-%m-%d")
                    dt1 = dt0 + timedelta(days=6)
                    week_txt = f"{dt0.strftime('%m/%d')} - {dt1.strftime('%m/%d')}"
                except Exception:
                    week_txt = ms
            self.bz_lb_week.setText(week_txt)

        floors = list((self._bz_box_data or {}).get("map") or ())
        bosses = (self._bz_box_data or {}).get("bosses") or {}
        kw = str(self.bz_ed_map_search.text() or "").strip().lower()

        if not floors:
            self.bz_snake_board.set_board_data([], bosses, self._bz_icons, 0, None, light, fg, sub)
            return

        max_floor = max((int(x.get("floor") or 0) for x in floors), default=130)
        lo, hi = 1, max(130, max_floor)
        if self._bz_map_range == "81-130":
            lo, hi = 81, max(130, max_floor)
        elif self._bz_map_range == "101-130":
            lo, hi = 101, max(130, max_floor)
        elif self._bz_map_range == "1-80":
            lo, hi = 1, 80

        seg_floors = [fl for fl in floors if lo <= int(fl.get("floor") or 0) <= hi]
        seg_floors.sort(key=lambda x: int(x.get("floor") or 0))

        skills_map = (self._bz_box_data or {}).get("skills") or {}
        role = self._bz_current_role() or {}
        role_levels = role.get("levels") or {}
        role_sex = int(role.get("sex") or 0)

        search_floors: set[int] | None = None
        if kw:
            search_floors = set()
            for fl in seg_floors:
                fnum = int(fl.get("floor") or 0)
                bname = str(fl.get("boss_name") or "")
                binfo = bosses.get(bname) or {}
                drop_txt = " ".join(str(x.get("name") or "") for x in (binfo.get("drops") or ()) if isinstance(x, dict))
                eff_txt = str((fl.get("effect") or {}).get("name") or "")
                if kw in bname.lower() or kw in drop_txt.lower() or kw in eff_txt.lower() or kw == str(fnum):
                    search_floors.add(fnum)

        need_mode = str(getattr(self, "_bz_need_mode", "all") or "all")
        core_names = set(getattr(baizhan_stat, "CORE_SKILL_NAMES", ()) or ())
        need_floors: set[int] | None = None
        if need_mode == "effect":
            need_floors = {
                int(fl.get("floor") or 0) for fl in seg_floors
                if isinstance(fl.get("effect"), dict) and fl["effect"].get("name")
            }
        elif need_mode in ("unlearned", "core_lt10") and role_levels:
            need_floors = set()
            for fl in seg_floors:
                fnum = int(fl.get("floor") or 0)
                bname = str(fl.get("boss_name") or "")
                binfo = bosses.get(bname) or {}
                hit_need = False
                for dr in (binfo.get("drops") or ()):
                    if not isinstance(dr, dict):
                        continue
                    sid, nm, _sr = self._bz_find_skill_rec(dr)
                    if sid <= 0:
                        continue
                    lv = int(role_levels.get(sid, 0) or 0)
                    if lv <= 0 and baizhan_stat and hasattr(baizhan_stat, "skill_sex_mismatch") and baizhan_stat.skill_sex_mismatch(_sr, role_sex, sid, nm):
                        continue
                    if need_mode == "unlearned" and lv <= 0:
                        hit_need = True
                        break
                    if need_mode == "core_lt10" and nm in core_names and lv < 10:
                        hit_need = True
                        break
                if hit_need:
                    need_floors.add(fnum)

        if search_floors is not None and need_floors is not None:
            match_floors: set[int] | None = search_floors & need_floors
        elif search_floors is not None:
            match_floors = search_floors
        elif need_floors is not None:
            match_floors = need_floors
        else:
            match_floors = None

        by_floor = {int(fl.get("floor") or 0): fl for fl in seg_floors}
        sel_fn = int(getattr(self, "_bz_selected_floor", 0) or 0)
        if sel_fn not in by_floor:
            sel_fn = 0
        self._bz_selected_floor = sel_fn

        self.bz_snake_board.set_board_data(
            seg_floors, bosses, self._bz_icons, sel_fn, match_floors, light, fg, sub,
            role_levels=role_levels, skills_map=skills_map, role_sex=role_sex,
        )

    def _bz_make_floor_tile(self, fl: dict, bosses: dict, fg: str, sub: str,
                            card_bg: str, border: str, light: bool) -> QFrame:
        bname = str(fl.get("boss_name") or "未知首领")
        binfo = bosses.get(bname) or {}
        elite = bool(fl.get("elite"))
        eff = fl.get("effect") if isinstance(fl.get("effect"), dict) else None
        fnum = int(fl.get("floor") or 0)

        tile = _BzClickCard()
        tile.setObjectName("bzFloorTile")
        tile.setFixedHeight(86)
        tile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        tile.setStyleSheet("QFrame#bzFloorTile{background:transparent;border:none;}")
        bg_c = QColor(0, 0, 0, 9) if light else QColor(255, 255, 255, 11)
        bdr_c = QColor("#E08E36") if elite else (QColor(0, 0, 0, 32) if light else QColor(255, 255, 255, 34))
        tile.set_card_style(bg_c, bdr_c, QColor("#C9A227"), radius=10.0, border_width=1.0)
        tv = QVBoxLayout(tile)
        tv.setContentsMargins(10, 7, 10, 7)
        tv.setSpacing(4)

        # 顶行：层数 + 精英/效果角标
        top = QHBoxLayout()
        top.setSpacing(4)
        if fnum > 0:
            lf = QLabel(f"{fnum}层")
            lf.setStyleSheet(f"color:{sub};font-size:11px;font-weight:700;background:transparent;border:none;")
            top.addWidget(lf)
        if elite:
            le = QLabel("精英")
            le.setStyleSheet(
                "color:#E86A8A;border:1px solid #E86A8A;border-radius:4px;"
                "padding:0px 4px;font-size:10px;font-weight:700;background:transparent;"
            )
            top.addWidget(le)
        if eff and eff.get("name"):
            ec = str(eff.get("color") or "#E9C46A")
            leff = QLabel(str(eff.get("short") or eff.get("name")[:2]))
            leff.setToolTip(f"{eff.get('name')}: {eff.get('desc') or ''}")
            leff.setStyleSheet(
                f"color:{ec};border:1px solid {ec};border-radius:4px;"
                "padding:0px 4px;font-size:10px;font-weight:700;background:transparent;"
            )
            top.addWidget(leff)
        top.addStretch(1)
        tv.addLayout(top)

        # 中行：首领头像 + 首领名
        mid = QHBoxLayout()
        mid.setSpacing(8)
        ilb = QLabel()
        ilb.setFixedSize(34, 34)
        ilb.setStyleSheet("background:transparent;border:none;")
        av_url = str(binfo.get("avatar") or "").strip()
        pm = self._bz_boss_avatars.get(av_url) if (getattr(self, "_bz_boss_avatars", None) and av_url) else None
        if pm is None:
            iid = int(binfo.get("icon") or 0)
            pm = self._bz_icons.get(iid) if iid > 0 else None
        if pm is not None and not pm.isNull():
            ilb.setPixmap(_round_pixmap(pm, 34, 7))
        else:
            ilb.setPixmap(_make_monogram_pm(bname, "#C88A2E" if elite else "#3A6EA5", 34, 7))
        mid.addWidget(ilb)

        nlb = QLabel(bname)
        nlb.setStyleSheet(f"color:{fg};font-size:13px;font-weight:700;background:transparent;border:none;")
        mid.addWidget(nlb, 1)
        tv.addLayout(mid)

        # 底行：首条掉落技能提示
        drops = binfo.get("drops") or []
        d_names = [str(x.get("name") or "") for x in drops if isinstance(x, dict) and x.get("name")]
        dlb = QLabel(("掉落：" + " / ".join(d_names[:2])) if d_names else "点击查看掉落与推荐技能")
        dlb.setStyleSheet(f"color:{sub};font-size:10.5px;background:transparent;border:none;")
        tv.addWidget(dlb)

        tile.clicked.connect(lambda _=False, bn=bname, f_obj=fl: self._bz_open_boss_dialog(bn, f_obj))
        return tile

    # ── 渲染：角色信息（复刻游戏内「武学 → 百战」8 列无缝大图标网格）──
    def _bz_render_role(self):
        h = _host_mod()
        if not hasattr(self, "bz_role_lay"):
            return
        self._bz_clear_layout(self.bz_role_lay)
        pal = h._qss_pal(h.CUR_SKIN["key"])
        light = h.is_light_skin(h.skin_of(h.CUR_SKIN["key"]))
        fg = str(pal.get("C_TEXT") or ("#23211E" if light else "#EDE8DD"))
        sub = str(pal.get("C_SUB") or ("#6E6A63" if light else "#969CA6"))
        panel_bg = "rgba(0,0,0,0.028)" if light else "rgba(255,255,255,0.032)"
        pill_bg = "rgba(0,0,0,0.038)" if light else "rgba(255,255,255,0.055)"
        border = "rgba(0,0,0,0.10)" if light else "rgba(255,255,255,0.12)"

        # 皮肤化数值胶囊与大画板
        for pill in (
            getattr(self, "_bz_pill_spirit", None),
            getattr(self, "_bz_pill_endur", None),
            getattr(self, "_bz_pill_times", None),
        ):
            if pill is not None:
                pill.setStyleSheet(
                    f"QFrame#bzStatPill{{background:{pill_bg};border:1px solid {border};border-radius:8px;}}"
                    f"QFrame#bzStatPill QLabel{{color:{sub};}}"
                )
        if hasattr(self, "bz_role_panel"):
            self.bz_role_panel.setStyleSheet(
                f"QFrame#bzSkillPanel{{background:{panel_bg};border:1px solid {border};border-radius:12px;}}"
            )

        role = self._bz_current_role()
        if not role:
            self.bz_lb_rname.setText("未读取到本地百战角色")
            self.bz_lb_rmeta.setText("请先开启枫影「百战统计」并登录角色")
            self.bz_v_spirit.setText("—")
            self.bz_v_endur.setText("—")
            self.bz_v_times.setText("—")
            return

        # 顶部角色精简信息 & 数值胶囊
        force_cn = ""
        if hasattr(h, "jcl_calc") and h.jcl_calc:
            fid = h.jcl_calc.force_norm(int(role.get("force") or 0))
            force_cn = h.jcl_calc.FORCE_CN.get(fid, "")
        ts = int(role.get("time") or 0)
        ts_str = datetime.fromtimestamp(ts).strftime("%m/%d %H:%M") if ts else ""
        self.bz_lb_rname.setText(str(role.get("name") or "未命名角色"))
        self.bz_lb_rmeta.setText(" · ".join(x for x in (force_cn, f"快照 {ts_str}" if ts_str else "") if x))

        self.bz_v_spirit.setText(str(int(role.get("spirit") or 0)))
        self.bz_v_endur.setText(str(int(role.get("endurance") or 0)))
        mt = role.get("monster_times")
        self.bz_v_times.setText(f"{mt[0]}+{mt[1]}" if mt else "—")

        levels: dict[int, int] = role.get("levels") or {}
        skills_map = (self._bz_box_data or {}).get("skills") or {}
        # 合并已学技能 + 魔盒全量技能
        all_rows: list[tuple[int, int, dict]] = []
        seen_sids: set[int] = set()
        for sid, lv in levels.items():
            try:
                isid = int(sid)
                ilv = int(lv)
            except (TypeError, ValueError):
                continue
            if isid <= 0:
                continue
            srec = skills_map.get(str(isid)) or {"id": isid, "name": f"技能 #{isid}"}
            all_rows.append((isid, ilv, srec))
            seen_sids.add(isid)
        for sk, srec in skills_map.items():
            if not isinstance(srec, dict):
                continue
            try:
                isid = int(srec.get("id") or sk)
            except (TypeError, ValueError):
                continue
            if isid > 0 and isid not in seen_sids:
                all_rows.append((isid, 0, srec))
                seen_sids.add(isid)

        # 重数筛选保持游戏内固定列表（全部重数 / 一重~十三重）
        tier_sel = getattr(self, "bz_sel_tier", None)
        cur_tier = str(tier_sel.value) if tier_sel is not None else "all"

        # 读取 5 件套筛选条件
        kw = str(self.bz_ed_skill_search.text() or "").strip().lower()
        eff_val = int(getattr(self, "bz_sel_effect", None).value or 0) if hasattr(self, "bz_sel_effect") else 0
        cost_val = int(getattr(self, "bz_sel_cost", None).value or 0) if hasattr(self, "bz_sel_cost") else 0
        color_val = str(getattr(self, "bz_sel_color", None).value or "all") if hasattr(self, "bz_sel_color") else "all"

        filtered: list[tuple[int, int, dict]] = []
        for sid, lv, rec in all_rows:
            if cur_tier == "learned" and lv <= 0:
                continue
            if cur_tier == "unlearned" and lv > 0:
                continue
            if cur_tier.startswith("lv:"):
                try:
                    if lv != int(cur_tier[3:]):
                        continue
                except ValueError:
                    pass
            if eff_val > 0:
                types = rec.get("types") or ()
                if eff_val not in types:
                    continue
            if cost_val > 0:
                if int(rec.get("tier") or 0) != cost_val:
                    continue
            if color_val != "all":
                rc = str(rec.get("color") or "无色")
                if color_val == "无色":
                    if rc not in ("无色", "白", ""):
                        continue
                elif rc != color_val:
                    continue
            if kw:
                nm_l = str(rec.get("name") or "").lower()
                bs_l = " ".join(str(b) for b in (rec.get("bosses") or ())).lower()
                if kw not in nm_l and kw not in bs_l and kw not in str(sid):
                    continue
            filtered.append((sid, lv, rec))

        # 严格按重数从高到低排序（同重数按消耗星级降序、招式名排序）
        filtered.sort(key=lambda x: (-x[1], -int(x[2].get("tier") or 0), str(x[2].get("name") or ""), x[0]))

        if not filtered:
            lb = QLabel("没有符合筛选条件的百战招式")
            lb.setAlignment(Qt.AlignCenter)
            lb.setStyleSheet(f"color:{sub};font-size:13px;padding:48px;background:transparent;")
            self.bz_role_lay.addWidget(lb)
            self.bz_role_lay.addStretch(1)
            return

        grid_host = QWidget()
        grid_host.setStyleSheet("background:transparent;")
        grid = QGridLayout(grid_host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(6)
        cols = 8
        for idx, (sid, lv, rec) in enumerate(filtered):
            nm = str(rec.get("name") or f"技能 #{sid}")
            iid = int(rec.get("icon") or 0)
            pm = self._bz_icons.get(iid) if iid > 0 else None
            if pm is not None and not pm.isNull():
                pm = _round_pixmap(pm, 56, 9)
            cost_tier = int(rec.get("tier") or 0)
            cname = str(rec.get("color") or "无色")
            tile = _BzGameSkillTile(
                sid=sid, name=nm, level=lv, cost_tier=cost_tier,
                color_name=cname, pm=pm, fg=fg, sub=sub, light=light,
            )
            tip_parts = [nm, _cn_level(lv) if lv > 0 else "未习得"]
            if cname and cname != "无色":
                tip_parts.append(f"{cname}破绽")
            if cost_tier > 0:
                tip_parts.append(f"消耗{cost_tier}点（激活上限3点）")
            tip_line1 = " · ".join(tip_parts)
            bosses_str = " / ".join(str(b) for b in (rec.get("bosses") or ()) if str(b).strip())
            tile.setToolTip(
                f"{tip_line1}\n"
                + (f"掉落首领：{bosses_str}\n" if bosses_str else "")
                + f"ID {sid} · 点击查看魔盒详情"
            )
            tile.clicked.connect(lambda s_id=sid, s_nm=nm: self._bz_open_skill_dialog(s_id, s_nm))
            grid.addWidget(tile, idx // cols, idx % cols)
        # 末行不足 8 列时补齐列宽权重，避免左挤或拉伸畸形
        for c in range(cols):
            grid.setColumnStretch(c, 1)
        self.bz_role_lay.addWidget(grid_host)
        self.bz_role_lay.addStretch(1)

    def _bz_add_skill_group(self, tier: int, title: str, items: list, accent: str,
                            fg: str, sub: str, card_bg: str, border: str):
        collapsed = tier in self._bz_collapsed_tiers
        box = QFrame()
        box.setStyleSheet(
            f"QFrame{{background:{card_bg};border:1px solid {border};border-radius:10px;}}"
        )
        gv = QVBoxLayout(box)
        gv.setContentsMargins(12, 8, 12, 10)
        gv.setSpacing(8)

        hdr = _BzClickCard()
        hdr.setFixedHeight(32)
        hdr.setStyleSheet("QFrame{background:transparent;border:none;}")
        hh = QHBoxLayout(hdr)
        hh.setContentsMargins(2, 0, 4, 0)
        hh.setSpacing(8)

        bar_dot = QFrame()
        bar_dot.setFixedSize(4, 16)
        bar_dot.setStyleSheet(f"QFrame{{background:{accent};border:none;border-radius:2px;}}")
        hh.addWidget(bar_dot)

        arrow = QLabel("▸" if collapsed else "▾")
        arrow.setStyleSheet(f"color:{accent};font-size:13px;font-weight:700;background:transparent;border:none;")
        hh.addWidget(arrow)

        lt = QLabel(title)
        lt.setStyleSheet(f"color:{accent};font-size:14.5px;font-weight:700;background:transparent;border:none;")
        hh.addWidget(lt)

        cnt = QLabel(f"{len(items)} 个")
        cnt.setStyleSheet(
            f"color:{sub};font-size:11.5px;font-weight:600;"
            f"background:transparent;border:1px solid {border};border-radius:6px;padding:1px 7px;"
        )
        hh.addWidget(cnt)
        hh.addStretch(1)

        hint = QLabel("点击展开" if collapsed else "点击收起")
        hint.setStyleSheet(f"color:{sub};font-size:11px;background:transparent;border:none;")
        hh.addWidget(hint)

        hdr.clicked.connect(lambda t=tier: self._bz_toggle_tier(t))
        gv.addWidget(hdr)

        if not collapsed:
            grid_host = QWidget()
            grid_host.setStyleSheet("background:transparent;")
            grid = QGridLayout(grid_host)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(6)
            cols = 5
            for idx, (sid, rec) in enumerate(items):
                nm = str(rec.get("name") or f"技能 #{sid}")
                btn = _BzClickCard()
                btn.setObjectName("bzSkillCard")
                btn.setFixedHeight(42)
                btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                btn.setStyleSheet(
                    f"QFrame#bzSkillCard{{background:transparent;border:1px solid {border};border-radius:8px;}}"
                    "QFrame#bzSkillCard:hover{border-color:#C9A227;}"
                )
                bh = QHBoxLayout(btn)
                bh.setContentsMargins(7, 4, 8, 4)
                bh.setSpacing(7)

                ilb = QLabel()
                ilb.setFixedSize(28, 28)
                ilb.setStyleSheet("background:transparent;border:none;")
                iid = int(rec.get("icon") or 0)
                pm = self._bz_icons.get(iid) if iid > 0 else None
                if pm is not None and not pm.isNull():
                    ilb.setPixmap(_round_pixmap(pm, 28, 6))
                else:
                    cc = _COLOR_BADGE.get(str(rec.get("color") or ""), accent)
                    ilb.setPixmap(_make_monogram_pm(nm, cc, 28, 6))
                bh.addWidget(ilb)

                nlb = QLabel(nm)
                nlb.setStyleSheet(f"color:{fg if tier > 0 else sub};font-size:12px;font-weight:600;background:transparent;border:none;")
                bh.addWidget(nlb, 1)

                btn.setToolTip(f"{nm}（ID {sid}）\n点击查看魔盒技能详情")
                btn.clicked.connect(lambda _=False, s_id=sid, s_nm=nm: self._bz_open_skill_dialog(s_id, s_nm))
                grid.addWidget(btn, idx // cols, idx % cols)
            gv.addWidget(grid_host)

        self.bz_role_lay.addWidget(box)

    def _bz_toggle_tier(self, tier: int):
        if tier in self._bz_collapsed_tiers:
            self._bz_collapsed_tiers.discard(tier)
        else:
            self._bz_collapsed_tiers.add(tier)
        self._bz_render_role()

    # ── 弹窗联动（首领 ↔ 技能双向跳转）────────────────────────
    def _bz_center_dialog(self, dlg: QDialog):
        dlg.adjustSize()
        geo = self.frameGeometry()
        cx = geo.center().x() - dlg.width() // 2
        cy = geo.center().y() - dlg.height() // 2
        dlg.move(max(10, cx), max(10, cy))
        dlg.show()

    def _bz_open_boss_dialog(self, boss_name: str, floor_info: dict | None = None):
        bosses = (self._bz_box_data or {}).get("bosses") or {}
        skills = (self._bz_box_data or {}).get("skills") or {}
        binfo = bosses.get(boss_name) or {"name": boss_name, "drops": [], "recommend": [], "tip": ""}
        if floor_info is None:
            for fl in ((self._bz_box_data or {}).get("map") or ()):
                if str(fl.get("boss_name") or "") == boss_name:
                    floor_info = fl
                    break
        dlg = BaizhanBossDialog(
            boss_name=boss_name,
            boss_info=binfo,
            floor_info=floor_info,
            skills_map=skills,
            role=self._bz_current_role(),
            icon_cache=self._bz_icons,
            boss_avatar_cache=getattr(self, "_bz_boss_avatars", None),
            parent=self,
        )
        dlg.openSkill.connect(self._bz_open_skill_dialog)
        self._bz_last_dlg = dlg
        self._bz_center_dialog(dlg)

    def _bz_open_skill_dialog(self, skill_id: int, skill_name: str = ""):
        skills = (self._bz_box_data or {}).setdefault("skills", {})
        rec = None
        if skill_id and str(skill_id) in skills:
            rec = dict(skills[str(skill_id)])
        elif skill_name:
            for k, sv in skills.items():
                if isinstance(sv, dict) and str(sv.get("name") or "").strip() == skill_name:
                    rec = dict(sv)
                    break
        if rec is None:
            rec = {"id": int(skill_id or 0), "name": skill_name or f"技能 #{skill_id}"}

        role = self._bz_current_role() or {}
        rlevels = role.get("levels") or {}
        sid = int(rec.get("id") or skill_id or 0)
        rlv = int(rlevels.get(sid, 0) or 0) if sid > 0 else 0

        # 双向反查本周地图中掉落该技能的楼层
        snm = str(rec.get("name") or skill_name or "").strip()
        drop_bosses = {str(b).strip() for b in (rec.get("bosses") or ()) if str(b).strip()}
        bosses_map = (self._bz_box_data or {}).get("bosses") or {}
        for bn, binfo in bosses_map.items():
            if not isinstance(binfo, dict):
                continue
            for dr in (binfo.get("drops") or ()):
                if not isinstance(dr, dict):
                    continue
                if (sid > 0 and int(dr.get("id") or 0) == sid) or (snm and str(dr.get("name") or "").strip() == snm):
                    drop_bosses.add(str(bn).strip())
                    break
        week_floors = [
            fl for fl in ((self._bz_box_data or {}).get("map") or ())
            if str(fl.get("boss_name") or "").strip() in drop_bosses
        ]
        week_floors.sort(key=lambda x: int(x.get("floor") or 0))

        dlg = BaizhanSkillDialog(
            skill=rec,
            role_name=str(role.get("name") or ""),
            role_level=rlv,
            icon_cache=self._bz_icons,
            week_floors=week_floors,
            parent=self,
        )
        dlg.openBoss.connect(lambda bn: self._bz_open_boss_dialog(bn, None))
        dlg.locateFloor.connect(self._bz_locate_floor_on_map)
        dlg.skillUpdated.connect(self._bz_on_single_skill_updated)
        self._bz_last_dlg = dlg
        self._bz_center_dialog(dlg)

    def _bz_on_single_skill_updated(self, updated: dict):
        if not isinstance(updated, dict):
            return
        sid = int(updated.get("id") or 0)
        if sid <= 0:
            return
        skills = (self._bz_box_data or {}).setdefault("skills", {})
        old = skills.get(str(sid)) or {}
        old.update(updated)
        skills[str(sid)] = old
        if baizhan_stat is not None:
            baizhan_stat.save_cached_box_data(self._bz_box_data)
        if self._bz_active_tab == "role":
            self._bz_render_role()
