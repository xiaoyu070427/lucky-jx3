# -*- coding: utf-8 -*-
"""记账小本页面 Mixin 与专属组件（拆分自 jx3_keymover.py）。"""
import calendar
import ctypes
import math
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta

from PySide6.QtCore import QPoint, QPointF, QRectF, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QCursor, QFont, QIntValidator, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMenu,
    QMessageBox, QPushButton, QScrollArea, QSizePolicy, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

try:
    import ledger_book
except Exception:
    ledger_book = None
try:
    import mingyi_money
except Exception:
    mingyi_money = None

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件。"""
    global _HOST
    _HOST = mod


def _h():
    return _HOST


class _MarqueeLabel(QLabel):
    """单行状态文字过长时平滑横向滚动；悬停暂停，隐藏或短文本时停止计时器。"""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._offset = 0.0
        self._dir = 1
        self._pause_ticks = 30
        self._hover = False
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._tick)
        self.setTextFormat(Qt.PlainText)

    def _overflow(self):
        fm = self.fontMetrics()
        return max(0, fm.horizontalAdvance(self.text()) - max(0, self.width() - 4))

    def _sync_timer(self):
        if self.isVisible() and self._overflow() > 0:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._offset = 0.0
            self._dir = 1
            self._pause_ticks = 30

    def setText(self, text):
        super().setText(text)
        self._offset = 0.0
        self._dir = 1
        self._pause_ticks = 30
        self._sync_timer()
        self.update()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._sync_timer()

    def showEvent(self, ev):
        super().showEvent(ev)
        self._sync_timer()

    def hideEvent(self, ev):
        super().hideEvent(ev)
        self._timer.stop()

    def enterEvent(self, ev):
        self._hover = True
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        self._hover = False
        super().leaveEvent(ev)

    def _tick(self):
        if self._hover:
            return
        over = self._overflow()
        if over <= 0:
            self._sync_timer()
            self.update()
            return
        if self._pause_ticks > 0:
            self._pause_ticks -= 1
            return
        self._offset += self._dir * 1.1
        if self._offset >= over:
            self._offset = float(over)
            self._dir = -1
            self._pause_ticks = 40
        elif self._offset <= 0:
            self._offset = 0.0
            self._dir = 1
            self._pause_ticks = 40
        self.update()

    def paintEvent(self, ev):
        txt = self.text()
        if not txt:
            return
        p = QPainter(self)
        p.setClipRect(self.rect())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        over = self._overflow()
        if over <= 0:
            p.drawText(self.rect().adjusted(0, 0, -4, 0),
                       Qt.AlignRight | Qt.AlignVCenter, txt)
        else:
            p.drawText(QRectF(-self._offset, 0, self.width() + over + 4, self.height()),
                       Qt.AlignLeft | Qt.AlignVCenter, txt)


_BUY_CHIME_WAV = None


def _get_buy_chime_wav():
    """惰性合成轻快两音“叮”提示音 WAV（16-bit mono 22050Hz，约 160ms）。"""
    global _BUY_CHIME_WAV
    if _BUY_CHIME_WAV is not None:
        return _BUY_CHIME_WAV
    import math as _m
    import struct as _st
    sr = 22050
    notes = ((1318.5, 0.070), (1760.0, 0.090))  # E6 -> A6
    pcm = bytearray()
    for freq, dur in notes:
        n = int(sr * dur)
        for i in range(n):
            t = i / float(sr)
            env = min(1.0, i / 40.0) * _m.exp(-t * 24.0)
            val = int(max(-32767, min(32767, 32767.0 * 0.36 * env * _m.sin(2.0 * _m.pi * freq * t))))
            pcm += _st.pack("<h", val)
    data_size = len(pcm)
    hdr = _st.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_size, b"WAVE",
        b"fmt ", 16, 1, 1, sr, sr * 2, 2, 16,
        b"data", data_size,
    )
    _BUY_CHIME_WAV = bytes(hdr + pcm)
    return _BUY_CHIME_WAV


def _play_buy_chime():
    """后台线程播放记账成功轻提示音（解决 winsound 禁止 SND_MEMORY|SND_ASYNC 组合）。"""
    try:
        wav = _get_buy_chime_wav()
        import winsound
        threading.Thread(
            target=lambda: winsound.PlaySound(wav, winsound.SND_MEMORY),
            daemon=True,
        ).start()
    except Exception:
        pass


class _BuyOverlayToast(QFrame):
    """游戏窗口顶部居中 3 秒半透明悬浮提示条（鼠标穿透 + WS_EX_NOACTIVATE 不抢焦点）。"""

    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        pill = QFrame(self)
        pill.setStyleSheet(
            "QFrame{background:rgba(22,22,28,224);"
            "border:1px solid rgba(214,178,96,205);"
            "border-radius:14px;}"
        )
        pl = QHBoxLayout(pill)
        pl.setContentsMargins(16, 8, 16, 8)
        pl.setSpacing(6)
        self._lb = QLabel("")
        self._lb.setStyleSheet(
            "QLabel{background:transparent;border:none;color:#F7F1E1;"
            "font-size:13px;font-weight:600;font-family:'Microsoft YaHei UI','Microsoft YaHei',sans-serif;}"
        )
        pl.addWidget(self._lb)
        lay.addWidget(pill)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._ex_applied = False

    def _apply_noactivate(self):
        if self._ex_applied:
            return
        try:
            u = ctypes.windll.user32
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            flags = 0x08000000 | 0x00000020 | 0x00000080  # NOACTIVATE | TRANSPARENT | TOOLWINDOW
            get_fn = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            set_fn = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            cur = get_fn(hwnd, GWL_EXSTYLE)
            set_fn(hwnd, GWL_EXSTYLE, cur | flags)
            self._ex_applied = True
        except Exception:
            pass

    def show_notice(self, text, win_rect=None, duration_ms=3000):
        self._lb.setText(str(text or ""))
        self.adjustSize()
        w, h = self.width(), self.height()
        x = y = None
        if win_rect and len(win_rect) == 4:
            try:
                cl, ct, cr, cb = [float(v) for v in win_rect]
                cx_phys, cy_phys = 0.5 * (cl + cr), ct + 40.0
                scr = QApplication.primaryScreen()
                for s in QApplication.screens():
                    g = s.geometry()
                    dpr = float(s.devicePixelRatio() or 1.0)
                    if g.x() * dpr <= cx_phys < (g.x() + g.width()) * dpr and g.y() * dpr <= cy_phys < (g.y() + g.height()) * dpr:
                        scr = s
                        break
                dpr = float(scr.devicePixelRatio() or 1.0) if scr is not None else 1.0
                x = int(round((cl + cr) * 0.5 / dpr - w * 0.5))
                y = int(round(ct / dpr + 56))
            except Exception:
                x = y = None
        if x is None or y is None:
            scr = QApplication.primaryScreen()
            if scr is not None:
                g = scr.availableGeometry()
                x = g.x() + (g.width() - w) // 2
                y = g.y() + 56
            else:
                x, y = 200, 56
        self.move(int(x), int(y))
        self.show()
        self._apply_noactivate()
        self.raise_()
        self._timer.start(max(800, int(duration_ms)))


_LEDGER_UNIT_CN = {"gold_brick": "砖", "gold": "金", "silver": "银", "copper": "铜"}
# 本赛季起始日：「苍生铸世」赛季 2026-10-29 开服（换赛季时改这里即可）
LEDGER_SEASON_START = (2026, 10, 29)
# 周期选择（本周 / 本月 / 本赛季）显示名
_LEDGER_RANGE_CN = {"week": "本周", "month": "本月", "season": "本赛季"}


def ledger_money_html(copper, icon_h=16, commas=True):
    """铜 → 游戏原生货币图标富文本（金砖 / 元宝 / 银元宝 / 铜钱）。

    只显示非零段（金砖与金成对出现）；金额为 0 时显示 0 金。
    图标取自 jcl_data/currency（原图同游戏客户端 currency 资源），缺图退纯文字。
    """
    v = abs(int(round(copper or 0)))
    g_total, rem = divmod(v, 10000)
    silver, cu = divmod(rem, 100)
    bricks, gold = divmod(g_total, 10000)
    segs = []
    if bricks:
        segs.append((bricks, "gold_brick"))
    if bricks or gold:
        segs.append((gold, "gold"))
    if silver:
        segs.append((silver, "silver"))
    if cu:
        segs.append((cu, "copper"))
    if not segs:
        segs = [(0, "gold")]
    sizes = {"gold_brick": (icon_h, icon_h),
             "gold": (int(round(icon_h * 1.28)), icon_h),
             "silver": (int(round(icon_h * 1.28)), icon_h),
             "copper": (icon_h, icon_h)}
    parts = []
    for num, key in segs:
        txt = ("{:,}".format(num) if commas else str(num))
        path = mingyi_money.money_icon_path(key) if mingyi_money else ""
        if path and os.path.isfile(path):
            url = bytes(QUrl.fromLocalFile(path).toEncoded()).decode("ascii")
            w, h = sizes.get(key, (icon_h, icon_h))
            parts.append('%s<img src="%s" width="%d" height="%d" valign="middle">'
                         % (txt, url, w, h))
        else:
            parts.append(txt + _LEDGER_UNIT_CN.get(key, ""))
    return "&nbsp;".join(parts)


def ledger_balance_text(copper):
    """铜 → 文本余额（4 砖 7884 金 / 450 金 / 30 银 5 铜）。"""
    v = int(copper or 0)
    b, g, s, c = ledger_book.split_copper(v) if ledger_book else (0, 0, 0, abs(v))
    parts = []
    if b:
        parts.append("%d 砖" % b)
    if b or g:
        parts.append("%d 金" % g)
    if s:
        parts.append("%d 银" % s)
    if c:
        parts.append("%d 铜" % c)
    if not parts:
        parts = ["0 金"]
    return ("-" if v < 0 else "") + " ".join(parts)


def ledger_gold_text(copper):
    """汇总卡副标题用：19,810 金 / 30 银 5 铜。"""
    b, g, s, c = ledger_book.split_copper(copper) if ledger_book else (0, 0, 0, abs(int(copper or 0)))
    total_g = b * 10000 + g
    if total_g:
        return "{:,} 金".format(total_g)
    if s:
        return "%d 银" % s
    return "%d 铜" % c


class LedgerChart(QWidget):
    """每日金币余额折线图（自绘）：金色折线 + 每日点（涨绿跌红）+ 少量天数全标 + 鼠标悬停浮标。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._days = []          # [(日, 余额铜), ...]
        self._month = None       # (年, 月)
        self._labels = []        # X 轴标签（MM-DD），空则按月+日拼
        self._x_step = 3         # 每隔几个点标一个 X 标签
        self._empty_text = "本月还没有记录"
        self._hover_idx = -1
        self._plot_pts = []      # [(x, y, val_gold, date_txt), ...]
        self.setMinimumHeight(104)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

    def set_days(self, days, month=None, empty_text=None, labels=None, x_step=3):
        self._days = list(days or [])
        if month is not None:
            self._month = tuple(month)
        if empty_text is not None:
            self._empty_text = str(empty_text)
        self._labels = list(labels or [])
        self._x_step = max(1, int(x_step or 1))
        self._hover_idx = -1
        self._plot_pts = []
        self.update()

    def mouseMoveEvent(self, e):
        pts = self._plot_pts
        if not pts:
            if self._hover_idx != -1:
                self._hover_idx = -1
                self.update()
            return super().mouseMoveEvent(e)
        mx = float(e.position().x())
        my = float(e.position().y())
        # 仅在图表主体范围内触发悬停
        if mx < 28.0 or mx > self.width() - 4.0 or my < 2.0 or my > self.height() - 2.0:
            if self._hover_idx != -1:
                self._hover_idx = -1
                self.update()
            return super().mouseMoveEvent(e)
        best_i = min(range(len(pts)), key=lambda i: abs(pts[i][0] - mx))
        if best_i != self._hover_idx:
            self._hover_idx = best_i
            self.update()
        return super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.update()
        return super().leaveEvent(e)

    @staticmethod
    def _fmt_tick(v):
        av = abs(v)
        sign = "\u2212" if v < 0 else ""
        if av >= 1000:
            s = ("%.1f" % (av / 1000.0)).rstrip("0").rstrip(".")
            return sign + s + "k"
        return sign + ("%d" % int(round(av)))

    @staticmethod
    def _fmt_label(v):
        iv = int(round(v))
        return ("\u2212" if iv < 0 else "") + "{:,}".format(abs(iv))

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        sk = _h().skin_of(_h().CUR_SKIN["key"])
        pal = sk.get("pal") or {}
        c_text = QColor(pal.get("C_TEXT") or "#16130F")
        c_sub = QColor(pal.get("C_SUB") or "#5B554C")
        c_ok = QColor(pal.get("C_OK") or "#2F6B4F")
        c_err = QColor(pal.get("C_ERR") or "#A6392A")
        c_gold = QColor(pal.get("C_GOLD") or "#8A6A2F")
        c_card = QColor(sk.get("field") or "#FCFBF8")
        w, h = float(self.width()), float(self.height())
        f = QFont(self.font())
        f.setPixelSize(10)
        p.setFont(f)
        days = self._days
        if not days:
            p.setPen(c_sub)
            p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, self._empty_text)
            p.end()
            return
        vals = [float(v) / 10000.0 for _, v in days]   # 铜 → 金
        lo = min(vals)
        hi = max(vals)
        if hi - lo < 1e-6:
            hi = lo + 1000.0
        pad = (hi - lo) * 0.18
        ymin, ymax = lo - pad, hi + pad
        raw = (ymax - ymin) / 4.0
        mag = 10.0 ** math.floor(math.log10(max(raw, 1e-9)))
        step = min((1 * mag, 2 * mag, 2.5 * mag, 5 * mag, 10 * mag),
                   key=lambda s: abs(s - raw))
        padL, padR, padT, padB = 46.0, 14.0, 16.0, 18.0
        plot_w = max(10.0, w - padL - padR)
        plot_h = max(10.0, h - padT - padB)
        n = len(days)

        def sx(i):
            if n <= 1:
                return padL + plot_w / 2.0
            return padL + i * plot_w / (n - 1)

        def sy(v):
            return padT + (ymax - v) / (ymax - ymin) * plot_h

        # 网格 + Y 轴刻度
        gv = math.ceil(ymin / step) * step
        grid = []
        while gv <= ymax + step * 0.01 and len(grid) < 12:
            grid.append(gv)
            gv += step
        for v in grid:
            y = sy(v)
            zero = abs(v) < 1e-9
            pen = QPen(c_sub)
            pen.setWidthF(1.0)
            if zero:
                pen.setColor(QColor(c_sub.red(), c_sub.green(), c_sub.blue(), 170))
            else:
                pen.setColor(QColor(c_sub.red(), c_sub.green(), c_sub.blue(), 70))
                pen.setStyle(Qt.DashLine)
                pen.setDashPattern([3, 4])
            p.setPen(pen)
            p.drawLine(QPointF(padL, y), QPointF(w - padR, y))
            p.setPen(c_sub)
            p.drawText(QRectF(0, y - 7, padL - 8, 14),
                       Qt.AlignVCenter | Qt.AlignRight, self._fmt_tick(v))

        # X 轴日期：每 x_step 天一个 + 最后一天（末个常规刻度离末日太近就换成末日）
        mon = self._month[1] if self._month else 0
        x_idx = list(range(0, n, self._x_step))
        if (n - 1) not in x_idx:
            if x_idx and (n - 1) - x_idx[-1] < max(1, self._x_step * 0.5):
                x_idx[-1] = n - 1
            else:
                x_idx.append(n - 1)
        for i in x_idx:
            if i < len(self._labels):
                txt = self._labels[i]
            else:
                day = days[i][0]
                txt = ("%02d-%02d" % (mon, day)) if mon else ("%d" % day)
            x = sx(i)
            p.setPen(c_sub)
            if i == 0 and i != n - 1:
                p.drawText(QRectF(x - 2, h - 16, 48, 14),
                           Qt.AlignVCenter | Qt.AlignLeft, txt)
            elif i == n - 1 and i != 0:
                p.drawText(QRectF(x - 46, h - 16, 48, 14),
                           Qt.AlignVCenter | Qt.AlignRight, txt)
            else:
                p.drawText(QRectF(x - 24, h - 16, 48, 14),
                           Qt.AlignVCenter | Qt.AlignHCenter, txt)

        # 缓存每个数据点像素坐标与日期文本，供悬停检测与浮标绘制
        pts = []
        for i in range(n):
            if i < len(self._labels):
                d_lbl = self._labels[i]
            else:
                day = days[i][0]
                d_lbl = ("%02d-%02d" % (mon, day)) if mon else ("%d" % day)
            pts.append((sx(i), sy(vals[i]), vals[i], d_lbl))
        self._plot_pts = pts

        # 折线
        pen = QPen(c_gold)
        pen.setWidthF(2.0)
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(sx(i), sy(vals[i])) for i in range(n)]))

        # 悬停竖虚线（画在数据点下方）
        hi_idx = self._hover_idx if (0 <= self._hover_idx < n) else -1
        if hi_idx >= 0:
            hx = sx(hi_idx)
            hpen = QPen(QColor(c_gold.red(), c_gold.green(), c_gold.blue(), 130))
            hpen.setWidthF(1.0)
            hpen.setStyle(Qt.DashLine)
            hpen.setDashPattern([3, 3])
            p.setPen(hpen)
            p.drawLine(QPointF(hx, padT), QPointF(hx, padT + plot_h))

        # 每日数据点：余额较前一日涨绿 / 跌红 / 持平灰（首点金色）；点多时缩小点
        r_base = 3.0 if n <= 16 else 1.8
        for i in range(n):
            if i == 0:
                col = c_gold
            else:
                dv = vals[i] - vals[i - 1]
                col = c_ok if dv > 0 else (c_err if dv < 0 else c_sub)
            r = 4.0 if i == n - 1 else r_base
            if i == hi_idx:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(col.red(), col.green(), col.blue(), 65))
                p.drawEllipse(QPointF(sx(i), sy(vals[i])), r + 4.5, r + 4.5)
                r = max(r, 4.5)
            p.setPen(QPen(c_card, 1.5))
            p.setBrush(col)
            p.drawEllipse(QPointF(sx(i), sy(vals[i])), r, r)

        # 预计算鼠标悬停圆角浮标卡片矩形（供下方静态标注避让）
        hover_info = None
        if hi_idx >= 0:
            hx, hy, hv, hdate = pts[hi_idx]
            dv_txt = ""
            dv_col = c_sub
            if hi_idx > 0:
                dv = hv - vals[hi_idx - 1]
                if abs(dv) >= 0.5:
                    dv_col = c_ok if dv > 0 else c_err
                    sgn = "+" if dv > 0 else "\u2212"
                    dv_txt = "  %s%s" % (sgn, "{:,}".format(int(round(abs(dv)))))
            main_txt = "%s · %s 金" % (hdate, self._fmt_label(hv))
            ft = QFont(self.font())
            ft.setPixelSize(11)
            ft.setBold(True)
            p.setFont(ft)
            fm = p.fontMetrics()
            tw_main = fm.horizontalAdvance(main_txt)
            tw_dv = fm.horizontalAdvance(dv_txt) if dv_txt else 0
            box_w = tw_main + tw_dv + 18.0
            box_h = 22.0
            bx = hx + 10.0
            if bx + box_w > w - 4.0:
                bx = hx - 10.0 - box_w
            bx = max(padL, min(bx, w - box_w - 4.0))
            by = hy - box_h - 10.0
            if by < 2.0:
                by = min(h - box_h - 20.0, hy + 10.0)
            brect = QRectF(bx, by, box_w, box_h)
            hover_info = (brect, bx, by, box_h, tw_main, tw_dv, main_txt, dv_txt, dv_col)

        # 静态标注：n<=10（如本周）每日都显示金额；n>10 仅标最高/最低/最新
        if n <= 10:
            marks = {}
            for i in range(n):
                if 0 < i < n - 1 and vals[i] < vals[i - 1] and vals[i] <= vals[i + 1]:
                    marks[i] = 15
                elif n > 1 and i == n - 1 and vals[i] < vals[i - 1]:
                    marks[i] = 15
                else:
                    marks[i] = -9
        else:
            imax = max(range(n), key=lambda i: vals[i])
            imin = min(range(n), key=lambda i: vals[i])
            if imax == imin:
                marks = {n - 1: -9}
            else:
                marks = {imax: -9, imin: 15}
                marks[n - 1] = 15 if (n - 1) == imin else -9
        fb = QFont(f)
        fb.setBold(True)
        p.setFont(fb)
        hx_skip = sx(hi_idx) if hi_idx >= 0 else None
        for i, dy in marks.items():
            x, y = sx(i), sy(vals[i])
            # 悬停时隐藏当前点及邻近静态标签，避免与浮标重叠
            if hx_skip is not None and abs(x - hx_skip) < 52.0:
                continue
            # 标在点下方的数值若会压到 X 轴日期，就翻到点上方
            if dy > 0 and y + dy > h - 18:
                dy = -9
            # 标在点上方的数值若会出顶边，就翻到点下方
            if dy < 0 and y + dy < 7:
                dy = 15
            txt = self._fmt_label(vals[i])
            if i == 0 and i != n - 1:
                rect = QRectF(x - 2, y + dy - 7, 68, 14)
                al = Qt.AlignVCenter | Qt.AlignLeft
            elif i == n - 1 and i != 0:
                rect = QRectF(x - 66, y + dy - 7, 68, 14)
                al = Qt.AlignVCenter | Qt.AlignRight
            else:
                rect = QRectF(x - 34, y + dy - 7, 68, 14)
                al = Qt.AlignVCenter | Qt.AlignHCenter
            if hover_info is not None and hover_info[0].adjusted(-6, -4, 6, 4).intersects(rect):
                continue
            p.setPen(c_text)
            p.drawText(rect, al, txt)

        # 绘制鼠标悬停圆角浮标卡片（全周期生效）
        if hover_info is not None:
            brect, bx, by, box_h, tw_main, tw_dv, main_txt, dv_txt, dv_col = hover_info
            ft = QFont(self.font())
            ft.setPixelSize(11)
            ft.setBold(True)
            p.setFont(ft)
            bg_col = QColor(c_card.red(), c_card.green(), c_card.blue(), 245)
            bd_col = QColor(c_gold.red(), c_gold.green(), c_gold.blue(), 170)
            p.setPen(QPen(bd_col, 1.0))
            p.setBrush(bg_col)
            p.drawRoundedRect(brect, 5.0, 5.0)
            p.setPen(c_text)
            p.drawText(QRectF(bx + 9.0, by, tw_main, box_h),
                       Qt.AlignVCenter | Qt.AlignLeft, main_txt)
            if dv_txt:
                p.setPen(dv_col)
                p.drawText(QRectF(bx + 9.0 + tw_main, by, tw_dv, box_h),
                           Qt.AlignVCenter | Qt.AlignLeft, dv_txt)
        p.end()



class LedgerPageMixin:
    """MainWindow 记账小本页面方法集合。"""

    def _ledger_pal(self):
        sk = _h().skin_of(_h().CUR_SKIN["key"])
        pal = sk.get("pal") or {}
        return {
            "text": pal.get("C_TEXT") or "#16130F",
            "sub": pal.get("C_SUB") or "#5B554C",
            "ok": pal.get("C_OK") or "#2F6B4F",
            "err": pal.get("C_ERR") or "#A6392A",
            "gold": pal.get("C_GOLD") or "#8A6A2F",
        }

    def _ledger_set_state(self, text):
        lb = getattr(self, "ledger_state", None)
        if lb is not None:
            s = str(text or "")
            lb.setText(s)
            tip = s
            ar = getattr(self, "_buy_active_role", None)
            if isinstance(ar, dict) and ar.get("name") and s.startswith("监控："):
                srv = str(ar.get("server") or "").strip()
                tip = ("监控中 · 当前角色：%s（%s）" % (ar["name"], srv)) if srv else (
                    "监控中 · 当前角色：%s" % ar["name"])
            lb.setToolTip(tip)

    def _build_page_ledger(self):
        """记账小本：角色每日金钱变动 + 手动记账 + 折线图（数据只存本机）。"""
        self.ledger_ready = False
        self.ledger_roles = []
        self.ledger_role_key = ""
        self.ledger_data = None
        _now = time.localtime()
        self.ledger_ym = (_now.tm_year, _now.tm_mon)
        self.ledger_range = "month"
        self.ledger_filter = "all"
        self.ledger_edit_id = ""
        self._ledger_demo = False
        self._ledger_demo_roles = []
        self._ledger_demo_data = None

        pg = QWidget()
        v = QVBoxLayout(pg)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(8)

        # 全局 QSS 给 QLineEdit/priBtn/ghostBtn 钉了 height:38px，会盖掉 setFixedHeight；
        # 用实例样式表把高度钉死（内容高 = 目标高 - 2px 上下边框），颜色/悬停仍走全局 QSS。
        def _pin_h(w, h):
            ch = max(1, h - 2)
            w.setFixedHeight(h)
            w.setStyleSheet("height:%dpx;min-height:%dpx;max-height:%dpx;" % (ch, ch, ch))

        # ── 顶部工具条：角色 / 月份切换 / 记一笔 ──
        bar = QFrame()
        bar.setObjectName("setCard")
        bar.setFixedHeight(40)
        bh = QHBoxLayout(bar)
        bh.setContentsMargins(12, 0, 12, 0)
        bh.setSpacing(8)
        cap = QLabel("角色")
        cap.setObjectName("setCardTitle")
        bh.addWidget(cap)
        self.ledger_sel_role = _h().SelectBox([], width=164)
        self.ledger_sel_role.setFixedHeight(28)
        self.ledger_sel_role.setStyleSheet(
            "QPushButton#selectBox{padding:0;height:26px;min-height:26px;max-height:26px;}")
        self.ledger_sel_role.changed.connect(lambda k: self._ledger_on_role(k))
        bh.addWidget(self.ledger_sel_role)
        self.ledger_btn_add_role = QPushButton("+")
        self.ledger_btn_add_role.setObjectName("miniBtn")
        self.ledger_btn_add_role.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_add_role.setFixedSize(24, 24)
        self.ledger_btn_add_role.setStyleSheet(
            "min-width:24px;max-width:24px;height:22px;"
            "min-height:22px;max-height:22px;padding:0;font-size:14px;")
        self.ledger_btn_add_role.setToolTip("添加记账角色")
        self.ledger_btn_add_role.clicked.connect(self._ledger_add_role_dialog)
        bh.addWidget(self.ledger_btn_add_role)
        # 周期选择：本周 / 本月 / 本赛季（紧跟角色名之后）
        self.ledger_range_btns = {}
        rg = QButtonGroup(self)
        rg.setExclusive(True)
        for rkey, rtxt in (("week", "本周"), ("month", "本月"), ("season", "本赛季")):
            b = QPushButton(rtxt)
            b.setObjectName("ledgerRange")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(24)
            b.setStyleSheet("height:22px;min-height:22px;max-height:22px;padding:0 10px;")
            b.clicked.connect(lambda _=False, k=rkey: self._ledger_set_range(k))
            rg.addButton(b)
            self.ledger_range_btns[rkey] = b
            bh.addWidget(b)
        self.ledger_range_btns["month"].setChecked(True)
        self.ledger_btn_prev = QPushButton("‹")
        self.ledger_btn_next = QPushButton("›")
        for b in (self.ledger_btn_prev, self.ledger_btn_next):
            b.setObjectName("miniBtn")
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedSize(24, 24)
            b.setStyleSheet("min-width:24px;max-width:24px;height:22px;"
                            "min-height:22px;max-height:22px;padding:0;")
        self.ledger_btn_prev.clicked.connect(lambda: self._ledger_shift_month(-1))
        self.ledger_btn_next.clicked.connect(lambda: self._ledger_shift_month(1))
        bh.addWidget(self.ledger_btn_prev)
        self.ledger_lb_month = QLabel("")
        self.ledger_lb_month.setObjectName("ledgerMonth")
        self.ledger_lb_month.setAlignment(Qt.AlignCenter)
        self.ledger_lb_month.setMinimumWidth(98)
        self.ledger_lb_month.setMaximumWidth(124)
        bh.addWidget(self.ledger_lb_month)
        bh.addWidget(self.ledger_btn_next)
        self.ledger_state = _MarqueeLabel("")
        self.ledger_state.setObjectName("hint")
        self.ledger_state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.ledger_state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        bh.addWidget(self.ledger_state, 1)
        self.ledger_btn_new = QPushButton("＋ 记一笔")
        self.ledger_btn_new.setObjectName("priBtn")
        self.ledger_btn_new.setCursor(Qt.PointingHandCursor)
        _pin_h(self.ledger_btn_new, 26)
        self.ledger_btn_new.setStyleSheet("height:24px;min-height:24px;max-height:24px;"
                                          "padding:0 12px;")
        self.ledger_btn_new.clicked.connect(self._ledger_new_entry)
        bh.addWidget(self.ledger_btn_new)
        v.addWidget(bar)

        # ── 自动购买记账轻提示条（默认隐藏，记录时展开 12s，可一键撤销）──
        if not hasattr(self, "_buy_mon"):
            self._buy_mon = None
        if not hasattr(self, "_buy_rec_dedup"):
            self._buy_rec_dedup = {}
        self._buy_toast_last = None  # (role_key, entry_id)
        self._buy_toast_timer = QTimer(self)
        self._buy_toast_timer.setSingleShot(True)
        self._buy_toast_timer.timeout.connect(
            lambda: self.ledger_buy_toast.setVisible(False)
            if getattr(self, "ledger_buy_toast", None) is not None else None)
        toast = QFrame()
        toast.setObjectName("setCard")
        toast.setFixedHeight(34)
        toast.setVisible(False)
        th = QHBoxLayout(toast)
        th.setContentsMargins(12, 0, 8, 0)
        th.setSpacing(8)
        self.ledger_buy_toast_lb = QLabel("")
        self.ledger_buy_toast_lb.setObjectName("hint")
        th.addWidget(self.ledger_buy_toast_lb, 1)
        self.ledger_buy_toast_undo = QPushButton("撤销")
        self.ledger_buy_toast_undo.setObjectName("miniBtn")
        self.ledger_buy_toast_undo.setCursor(Qt.PointingHandCursor)
        self.ledger_buy_toast_undo.setFixedHeight(22)
        self.ledger_buy_toast_undo.setStyleSheet(
            "height:20px;min-height:20px;max-height:20px;padding:0 10px;")
        self.ledger_buy_toast_undo.clicked.connect(self._ledger_undo_buy_toast)
        th.addWidget(self.ledger_buy_toast_undo)
        self.ledger_buy_toast_close = QPushButton("×")
        self.ledger_buy_toast_close.setObjectName("miniBtn")
        self.ledger_buy_toast_close.setCursor(Qt.PointingHandCursor)
        self.ledger_buy_toast_close.setFixedSize(22, 22)
        self.ledger_buy_toast_close.setStyleSheet(
            "min-width:22px;max-width:22px;height:20px;"
            "min-height:20px;max-height:20px;padding:0;")
        self.ledger_buy_toast_close.clicked.connect(lambda: toast.setVisible(False))
        th.addWidget(self.ledger_buy_toast_close)
        self.ledger_buy_toast = toast
        v.addWidget(toast)

        # ── 汇总卡（4 张）：数字用游戏原生货币图标 ──
        pal = self._ledger_pal()
        colmap = {"ok": pal["ok"], "err": pal["err"], "gold": pal["gold"], "text": pal["text"]}
        cards = QHBoxLayout()
        cards.setSpacing(8)
        self.ledger_cards = {}
        for key, title, col in (("income", "本月收入", "ok"),
                                ("expense", "本月支出", "err"),
                                ("net", "本月净变动", "gold"),
                                ("cur", "当前金币", "text")):
            c = QFrame()
            c.setObjectName("ledgerCard")
            c.setFixedHeight(82)
            cv = QVBoxLayout(c)
            cv.setContentsMargins(14, 9, 14, 8)
            cv.setSpacing(1)
            dot = ("" if key == "cur" else
                   '<span style="color:%s;font-size:9px">●</span>&nbsp;' % colmap[col])
            k = QLabel(dot + title)
            k.setObjectName("ledgerK")
            k.setTextFormat(Qt.RichText)
            if key == "cur":
                kh = QHBoxLayout()
                kh.setContentsMargins(0, 0, 0, 0)
                kh.setSpacing(4)
                kh.addWidget(k)
                kh.addStretch(1)
                rbtn = QPushButton("↻")
                rbtn.setObjectName("miniBtn")
                rbtn.setToolTip("刷新本地茗伊实际金币数据")
                rbtn.setCursor(Qt.PointingHandCursor)
                rbtn.setFixedSize(20, 20)
                rbtn.setStyleSheet(
                    "min-width:20px;max-width:20px;height:18px;"
                    "min-height:18px;max-height:18px;padding:0;font-size:12px;")
                rbtn.clicked.connect(lambda: self._refresh_local_money(from_ledger=True))
                self.ledger_btn_refresh_money = rbtn
                kh.addWidget(rbtn)
                cv.addLayout(kh)
            else:
                cv.addWidget(k)
            val = QLabel("")
            val.setObjectName("ledgerVal")
            val.setTextFormat(Qt.RichText)
            val.setStyleSheet("color:%s;" % colmap[col])
            val.setFixedHeight(28)
            cv.addWidget(val)
            sub = QLabel("")
            sub.setObjectName("ledgerSub")
            cv.addWidget(sub)
            cv.addStretch(1)
            cards.addWidget(c, 1)
            self.ledger_cards[key] = {"frame": c, "k": k, "col": col, "dot": dot, "val": val, "sub": sub}
        v.addLayout(cards)

        # ── 每日净变动折线图（最大化时随窗口高度弹性舒展，正常尺寸保持约 166px）──
        chart_card = QFrame()
        chart_card.setObjectName("ledgerCard")
        chart_card.setMinimumHeight(156)
        chart_card.setMaximumHeight(280)
        self.ledger_chart_card = chart_card
        ccv = QVBoxLayout(chart_card)
        ccv.setContentsMargins(14, 9, 14, 5)
        ccv.setSpacing(1)
        ch = QHBoxLayout()
        ch.setSpacing(8)
        ct = QLabel("金币余额变化")
        ct.setObjectName("ledgerTitle")
        ch.addWidget(ct)
        self.ledger_chart_sub = QLabel("")
        self.ledger_chart_sub.setObjectName("ledgerSub")
        ch.addWidget(self.ledger_chart_sub)
        ch.addStretch(1)
        self.ledger_chart_legend = QLabel("")
        self.ledger_chart_legend.setObjectName("ledgerSub")
        self.ledger_chart_legend.setTextFormat(Qt.RichText)
        ch.addWidget(self.ledger_chart_legend)
        ccv.addLayout(ch)
        self.ledger_chart = LedgerChart()
        ccv.addWidget(self.ledger_chart, 1)
        v.addWidget(chart_card, 2)

        # ── 主体两栏：左每日明细 / 右记一笔 ──
        main = QHBoxLayout()
        main.setSpacing(10)

        list_card = QFrame()
        list_card.setObjectName("ledgerCard")
        lv = QVBoxLayout(list_card)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(0)
        lhead = QHBoxLayout()
        lhead.setContentsMargins(14, 9, 14, 5)
        lhead.setSpacing(8)
        lt = QLabel("每日明细")
        lt.setObjectName("ledgerTitle")
        lhead.addWidget(lt)
        self.ledger_lb_count = QLabel("0 笔")
        self.ledger_lb_count.setObjectName("hint")
        lhead.addWidget(self.ledger_lb_count)
        lhead.addStretch(1)
        self.ledger_filter_btns = {}
        fg = QButtonGroup(self)
        fg.setExclusive(True)
        for fkey, ftxt in (("all", "全部"), ("in", "收入"), ("out", "支出")):
            b = QPushButton(ftxt)
            b.setObjectName("ledgerSeg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(24)
            b.setStyleSheet("min-height:24px;max-height:24px;")
            b.clicked.connect(lambda _=False, k=fkey: self._ledger_set_filter(k))
            fg.addButton(b)
            self.ledger_filter_btns[fkey] = b
            lhead.addWidget(b)
        self.ledger_filter_btns["all"].setChecked(True)
        self.ledger_show_sys = bool(self.cfg.get("ledger_sys_log", True))
        self.ledger_btn_sys = QPushButton("系统记录")
        self.ledger_btn_sys.setObjectName("ledgerSeg")
        self.ledger_btn_sys.setCheckable(True)
        self.ledger_btn_sys.setChecked(self.ledger_show_sys)
        self.ledger_btn_sys.setToolTip("读取本地茗伊聊天库的系统收入与拍团支出（退出游戏落盘后自动同步）")
        self.ledger_btn_sys.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_sys.setFixedHeight(24)
        self.ledger_btn_sys.setStyleSheet("min-height:24px;max-height:24px;")
        self.ledger_btn_sys.toggled.connect(self._ledger_toggle_sys)
        lhead.addWidget(self.ledger_btn_sys)
        self.ledger_btn_sys_cfg = QPushButton("⚙")
        self.ledger_btn_sys_cfg.setObjectName("miniBtn")
        self.ledger_btn_sys_cfg.setToolTip("系统记录时间范围与批量管理（改备注 / 批量删除）")
        self.ledger_btn_sys_cfg.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_sys_cfg.setFixedSize(24, 24)
        self.ledger_btn_sys_cfg.setStyleSheet(
            "min-width:24px;max-width:24px;height:22px;"
            "min-height:22px;max-height:22px;padding:0;font-size:13px;")
        self.ledger_btn_sys_cfg.clicked.connect(self._ledger_open_sys_manage)
        lhead.addWidget(self.ledger_btn_sys_cfg)
        self.ledger_sys_lag_badge = QLabel("退游后同步")
        self.ledger_sys_lag_badge.setAlignment(Qt.AlignCenter)
        self.ledger_sys_lag_badge.setFixedHeight(24)
        self.ledger_sys_lag_badge.setToolTip("系统记录读取自茗伊插件，退出游戏落盘后自动同步")
        self.ledger_sys_lag_badge.setVisible(False)
        lhead.addWidget(self.ledger_sys_lag_badge)
        self._ledger_game_running = None
        self._ledger_game_timer = QTimer(self)
        self._ledger_game_timer.setInterval(4000)
        self._ledger_game_timer.timeout.connect(self._ledger_poll_game_state)
        self._ledger_game_timer.start()
        QTimer.singleShot(300, self._ledger_poll_game_state)
        self.ledger_auto_comp = bool(self.cfg.get("ledger_auto_comp", True))
        self.ledger_btn_comp = QPushButton("自动补偿")
        self.ledger_btn_comp.setObjectName("ledgerSeg")
        self.ledger_btn_comp.setCheckable(True)
        self.ledger_btn_comp.setChecked(self.ledger_auto_comp)
        self.ledger_btn_comp.setToolTip("当相邻两天茗伊实际金币差值与当日明细对不上时，自动补一条「差值补偿」")
        self.ledger_btn_comp.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_comp.setFixedHeight(24)
        self.ledger_btn_comp.setStyleSheet("min-height:24px;max-height:24px;")
        self.ledger_btn_comp.toggled.connect(self._ledger_toggle_comp)
        lhead.addWidget(self.ledger_btn_comp)
        self.ledger_buy_mon = bool(self.cfg.get("ledger_buy_mon", True))
        self.ledger_btn_buy_mon = QPushButton("监控购买")
        self.ledger_btn_buy_mon.setObjectName("ledgerSeg")
        self.ledger_btn_buy_mon.setCheckable(True)
        _mon_now = getattr(self, "_buy_mon", None)
        self.ledger_btn_buy_mon.setChecked(bool(_mon_now is not None and _mon_now.isRunning()))
        self.ledger_btn_buy_mon.setToolTip(
            "自动监控游戏内「购买物品」弹窗并记录金钱支出\n"
            "（仅窗口/无边框模式生效，纯代币购买自动跳过）")
        self.ledger_btn_buy_mon.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_buy_mon.setFixedHeight(24)
        self.ledger_btn_buy_mon.setStyleSheet("min-height:24px;max-height:24px;")
        self.ledger_btn_buy_mon.toggled.connect(self._ledger_toggle_buy_mon)
        lhead.addWidget(self.ledger_btn_buy_mon)
        self.ledger_buy_hud = bool(self.cfg.get("ledger_buy_hud", True))
        self.ledger_buy_sound = bool(self.cfg.get("ledger_buy_sound", True))
        self.ledger_btn_buy_opt = QPushButton("⚙")
        self.ledger_btn_buy_opt.setObjectName("ledgerSeg")
        self.ledger_btn_buy_opt.setToolTip("监控提醒设置（悬浮提示 / 提示音）")
        self.ledger_btn_buy_opt.setCursor(Qt.PointingHandCursor)
        self.ledger_btn_buy_opt.setFixedSize(26, 24)
        self.ledger_btn_buy_opt.setStyleSheet("min-height:24px;max-height:24px;padding:0;")
        self.ledger_btn_buy_opt.clicked.connect(self._ledger_open_buy_opt_menu)
        lhead.addWidget(self.ledger_btn_buy_opt)
        lv.addLayout(lhead)
        self.ledger_scroll = QScrollArea()
        self.ledger_scroll.setWidgetResizable(True)
        self.ledger_scroll.setFrameShape(QFrame.NoFrame)
        self.ledger_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ledger_scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.ledger_scroll.viewport().setAutoFillBackground(False)
        self.ledger_days_host = QWidget()
        self.ledger_days_lay = QVBoxLayout(self.ledger_days_host)
        self.ledger_days_lay.setContentsMargins(14, 0, 10, 10)
        self.ledger_days_lay.setSpacing(0)
        self.ledger_days_lay.setSizeConstraint(QLayout.SetMinimumSize)
        self.ledger_scroll.setWidget(self.ledger_days_host)
        lv.addWidget(self.ledger_scroll, 1)
        main.addWidget(list_card, 1)

        # 记一笔弹窗（点右上角「＋ 记一笔」或单条「✎」弹出，释放底部每日明细全宽）
        from PySide6.QtWidgets import QDialog
        entry_dlg = QDialog(self)
        entry_dlg.setWindowTitle("记一笔")
        entry_dlg.setFixedWidth(368)
        self.ledger_entry_dlg = entry_dlg
        dlg_lay = QVBoxLayout(entry_dlg)
        dlg_lay.setContentsMargins(10, 10, 10, 10)
        entry_card = QFrame(entry_dlg)
        entry_card.setObjectName("ledgerCard")
        self.ledger_entry_card = entry_card
        dlg_lay.addWidget(entry_card)
        ev = QVBoxLayout(entry_card)
        ev.setContentsMargins(16, 14, 16, 14)
        ev.setSpacing(12)
        self.ledger_entry_title = QLabel("记一笔")
        self.ledger_entry_title.setObjectName("ledgerTitle")
        ev.addWidget(self.ledger_entry_title)
        ev.addSpacing(2)

        def _row(label):
            h = QHBoxLayout()
            h.setSpacing(10)
            lb = QLabel(label)
            lb.setObjectName("ledgerK")
            lb.setFixedWidth(32)
            h.addWidget(lb)
            return h

        r = _row("日期")
        self.ledger_ed_date = QLineEdit()
        self.ledger_ed_date.setPlaceholderText("YYYY-MM-DD（点击选日历）")
        self.ledger_ed_date.setToolTip("点击弹出日历选择日期，也可直接输入 YYYY-MM-DD")
        _pin_h(self.ledger_ed_date, 32)
        self.ledger_ed_date.setText(time.strftime("%Y-%m-%d"))
        _orig_date_mp = self.ledger_ed_date.mousePressEvent

        def _date_mp(ev, _orig=_orig_date_mp):
            _orig(ev)
            if ev.button() == Qt.LeftButton:
                self._ledger_open_calendar()

        self.ledger_ed_date.mousePressEvent = _date_mp
        r.addWidget(self.ledger_ed_date, 1)
        ev.addLayout(r)

        r = _row("时间")
        self.ledger_ed_time = QLineEdit()
        self.ledger_ed_time.setPlaceholderText("HH:MM（例如 14:30）")
        _pin_h(self.ledger_ed_time, 32)
        self.ledger_ed_time.setText(time.strftime("%H:%M"))
        r.addWidget(self.ledger_ed_time, 1)
        ev.addLayout(r)

        r = _row("类型")
        self.ledger_btn_in = QPushButton("收入")
        self.ledger_btn_out = QPushButton("支出")
        kg = QButtonGroup(self)
        kg.setExclusive(True)
        for b, kd in ((self.ledger_btn_in, "in"), (self.ledger_btn_out, "out")):
            b.setObjectName("ledgerKindBtn")
            b.setCheckable(True)
            b.setProperty("kind", kd)
            b.setCursor(Qt.PointingHandCursor)
            _pin_h(b, 32)
            b.setStyleSheet(b.styleSheet() + "padding:0;")
            kg.addButton(b)
            r.addWidget(b, 1)
        self.ledger_btn_in.setChecked(True)
        ev.addLayout(r)

        r = _row("金额")
        self.ledger_ed_gold = QLineEdit()
        self.ledger_ed_silver = QLineEdit()
        self.ledger_ed_copper = QLineEdit()
        for ed, ph in ((self.ledger_ed_gold, "金"), (self.ledger_ed_silver, "银"),
                       (self.ledger_ed_copper, "铜")):
            ed.setPlaceholderText(ph)
            _pin_h(ed, 32)
            ed.setAlignment(Qt.AlignCenter)
            ed.setValidator(QIntValidator(0, 99999999, self))
            ed.returnPressed.connect(self._ledger_save_entry)
            r.addWidget(ed, 1)
        ev.addLayout(r)

        r = _row("备注")
        self.ledger_ed_note = QLineEdit()
        self.ledger_ed_note.setPlaceholderText("例如：卖五彩石 / 修装备 / 工资")
        _pin_h(self.ledger_ed_note, 32)
        self.ledger_ed_note.returnPressed.connect(self._ledger_save_entry)
        r.addWidget(self.ledger_ed_note, 1)
        ev.addLayout(r)

        ev.addSpacing(4)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.ledger_btn_save = QPushButton("保存这一笔")
        self.ledger_btn_save.setObjectName("priBtn")
        self.ledger_btn_save.setCursor(Qt.PointingHandCursor)
        _pin_h(self.ledger_btn_save, 34)
        self.ledger_btn_save.clicked.connect(self._ledger_save_entry)
        srow.addWidget(self.ledger_btn_save, 1)
        self.ledger_btn_cancel = QPushButton("取消")
        self.ledger_btn_cancel.setObjectName("ghostBtn")
        self.ledger_btn_cancel.setCursor(Qt.PointingHandCursor)
        _pin_h(self.ledger_btn_cancel, 34)
        self.ledger_btn_cancel.clicked.connect(lambda: self._ledger_cancel_edit())
        srow.addWidget(self.ledger_btn_cancel)
        ev.addLayout(srow)
        self.ledger_hint = QLabel("")
        self.ledger_hint.setObjectName("hint")
        self.ledger_hint.setWordWrap(True)
        ev.addWidget(self.ledger_hint)
        v.addLayout(main, 5)

        self.ledger_ready = True
        return pg

    def _ledger_local_roles(self):
        """主页绑定角色中有本地茗伊金钱快照的角色列表（按主页顺序）。"""
        roles = []
        try:
            m = self._char_money_map() or {}
        except Exception:
            m = {}
        try:
            home_roles = self._char_visible_roles() or []
        except Exception:
            home_roles = []
        seen = set()
        for hr in home_roles:
            if not isinstance(hr, dict):
                continue
            rec = self._char_money_for_role(hr)
            if not isinstance(rec, dict):
                continue
            guid = ""
            for k, v in m.items():
                if v is rec:
                    guid = str(k)
                    break
            if not guid:
                guid = str(rec.get("guid") or hr.get("jx3id") or "").strip()
            if not guid or guid in seen:
                continue
            seen.add(guid)
            nm = str(hr.get("name") or rec.get("name") or "").split("@", 1)[0].split(".", 1)[0].strip()
            if not nm:
                continue
            srv = str(hr.get("server") or rec.get("server") or "").split("@")[0].split("/")[-1].strip()
            try:
                total = int(rec.get("total") or 0)
            except (TypeError, ValueError):
                total = 0
            try:
                ts = float(rec.get("time") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            roles.append({"key": guid, "name": nm, "server": srv,
                          "total": total, "time": ts, "has_local": True})
        return roles

    def _ledger_role_meta(self, key):
        for r in (getattr(self, "ledger_roles", None) or []):
            if str(r.get("key")) == str(key):
                return r
        return None

    def _ledger_on_role(self, key):
        key = str(key or "")
        if key == getattr(self, "ledger_role_key", ""):
            return
        self.ledger_role_key = key
        self._ledger_cancel_edit(silent=True)
        self._ledger_set_state("")
        self._ledger_refresh()
        if not bool(getattr(self, "_ledger_demo", False)):
            mon = getattr(self, "_buy_mon", None)
            if mon is not None and mon.isRunning() and hasattr(mon, "bind_manual_role"):
                meta = self._ledger_role_meta(key)
                if meta:
                    try:
                        mon.bind_manual_role(key, meta.get("name", ""), meta.get("server", ""))
                    except Exception:
                        pass

    def _ledger_shift_month(self, delta):
        if getattr(self, "ledger_range", "month") != "month":
            return
        y, m = getattr(self, "ledger_ym", (time.localtime().tm_year, time.localtime().tm_mon))
        m += int(delta)
        if m < 1:
            y, m = y - 1, 12
        elif m > 12:
            y, m = y + 1, 1
        self.ledger_ym = (y, m)
        self._ledger_set_state("")
        self._ledger_refresh()

    def _ledger_set_range(self, key):
        """切换周期：本周 / 本月 / 本赛季。"""
        key = key if key in ("week", "month", "season") else "month"
        if key == getattr(self, "ledger_range", "month"):
            return
        self.ledger_range = key
        b = (getattr(self, "ledger_range_btns", {}) or {}).get(key)
        if b is not None and not b.isChecked():
            b.setChecked(True)
        self._ledger_set_state("")
        self._ledger_refresh()

    def _ledger_range_bounds(self):
        """当前周期的起止日期；chart_end 为折线图画到的最后一天（空串=不画）。"""
        rng = getattr(self, "ledger_range", "month")
        today = time.localtime()
        t_y, t_m, t_d = today.tm_year, today.tm_mon, today.tm_mday
        today_s = "%04d-%02d-%02d" % (t_y, t_m, t_d)
        if rng == "week":
            t0 = datetime(t_y, t_m, t_d)
            mon = t0 - timedelta(days=t0.weekday())
            sun = mon + timedelta(days=6)
            return {"range": "week", "start": mon.strftime("%Y-%m-%d"),
                    "end": sun.strftime("%Y-%m-%d"), "chart_end": today_s,
                    "ym": (t_y, t_m), "label": "本周", "begin": "周初"}
        if rng == "season":
            sy, sm, sd = LEDGER_SEASON_START
            s0 = datetime(sy, sm, sd)
            t0 = datetime(t_y, t_m, t_d)
            if s0 > t0:
                s0 = t0
            return {"range": "season", "start": s0.strftime("%Y-%m-%d"),
                    "end": today_s, "chart_end": today_s,
                    "ym": (t_y, t_m), "label": "本赛季", "begin": "赛季初"}
        y, m = getattr(self, "ledger_ym", (t_y, t_m))
        nd = calendar.monthrange(y, m)[1]
        start = "%04d-%02d-01" % (y, m)
        end = "%04d-%02d-%02d" % (y, m, nd)
        if (y, m) == (t_y, t_m):
            chart_end = today_s
        elif (y, m) > (t_y, t_m):
            chart_end = ""      # 未来月份：不画点
        else:
            chart_end = end
        return {"range": "month", "start": start, "end": end, "chart_end": chart_end,
                "ym": (y, m), "label": "本月", "begin": "月初"}

    def _ledger_set_filter(self, key):
        self.ledger_filter = key if key in ("all", "in", "out") else "all"
        b = (getattr(self, "ledger_filter_btns", {}) or {}).get(self.ledger_filter)
        if b is not None and not b.isChecked():
            b.setChecked(True)
        self._ledger_render_days()

    def _ledger_style_sys_lag_badge(self):
        lb = getattr(self, "ledger_sys_lag_badge", None)
        if lb is None:
            return
        pal = self._ledger_pal()
        fg = pal.get("gold") or pal.get("sub") or pal.get("text") or "#B8860B"
        bd = pal.get("line") or "rgba(184,134,11,0.35)"
        bg = pal.get("card") or "transparent"
        lb.setStyleSheet(
            "QLabel{color:%s;background:%s;border:1px solid %s;"
            "border-radius:6px;padding:0 8px;font-size:11px;"
            "height:22px;min-height:22px;max-height:22px;}" % (fg, bg, bd)
        )

    def _ledger_sync_sys_lag_badge(self):
        lb = getattr(self, "ledger_sys_lag_badge", None)
        if lb is None:
            return
        show = (
            bool(getattr(self, "_ledger_game_running", False))
            and bool(getattr(self, "ledger_show_sys", False))
            and not bool(getattr(self, "_ledger_demo", False))
        )
        self._ledger_style_sys_lag_badge()
        lb.setVisible(show)

    def _ledger_poll_game_state(self):
        running = False
        try:
            import buy_ocr
            running = bool(buy_ocr.list_game_processes())
        except Exception:
            running = False
        prev = getattr(self, "_ledger_game_running", None)
        self._ledger_game_running = running
        self._ledger_sync_sys_lag_badge()
        if prev is True and not running:
            QTimer.singleShot(2500, self._ledger_on_game_exited_sync)

    def _ledger_on_game_exited_sync(self):
        self._ledger_sys_cache = {}
        if getattr(self, "_ledger_demo", False):
            return
        try:
            if hasattr(self, "_ledger_refresh"):
                self._ledger_refresh()
            else:
                self._ledger_refresh_all()
        except Exception:
            pass

    def _ledger_toggle_sys(self, checked):
        self.ledger_show_sys = bool(checked)
        self.cfg["ledger_sys_log"] = self.ledger_show_sys
        try:
            self._save_cfg()
        except Exception:
            pass
        self._ledger_sys_cache = {}
        self._ledger_sync_sys_lag_badge()
        self._ledger_refresh_all()

    def _ledger_toggle_comp(self, checked):
        self.ledger_auto_comp = bool(checked)
        self.cfg["ledger_auto_comp"] = self.ledger_auto_comp
        try:
            self._save_cfg()
        except Exception:
            pass
        self._ledger_refresh_all()

    def _ledger_toggle_buy_mon(self, checked):
        """开关游戏内「购买物品」弹窗实时监控与自动记账。"""
        want = bool(checked)
        if not want:
            self.ledger_buy_mon = False
            self.cfg["ledger_buy_mon"] = False
            try:
                self._save_cfg()
            except Exception:
                pass
            self._ledger_stop_buy_mon()
            self._ledger_set_state("已关闭购买弹窗监控")
            return
        if not self._ledger_start_buy_mon():
            btn = getattr(self, "ledger_btn_buy_mon", None)
            if btn is not None and btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(False)
                btn.blockSignals(False)
            self.ledger_buy_mon = False
            self.cfg["ledger_buy_mon"] = False
            try:
                self._save_cfg()
            except Exception:
                pass
            return
        self.ledger_buy_mon = True
        self.cfg["ledger_buy_mon"] = True
        try:
            self._save_cfg()
        except Exception:
            pass

    def _ledger_auto_start_buy_mon(self):
        """启动后按配置默认静默开启购买监控（缺失扩展包时不弹窗打扰）。"""
        if any(a.startswith("--shot") or a == "--selftest" or a == "--demo" for a in sys.argv):
            return
        if not bool(self.cfg.get("ledger_buy_mon", True)):
            return
        if self._ledger_start_buy_mon(silent=True):
            btn = getattr(self, "ledger_btn_buy_mon", None)
            if btn is not None and not btn.isChecked():
                btn.blockSignals(True)
                btn.setChecked(True)
                btn.blockSignals(False)

    def _ledger_select_role_if_match(self, role):
        """按识别到的当前登录角色自动切换记账页下拉框到对应角色。"""
        if not isinstance(role, dict):
            return False
        if bool(getattr(self, "_ledger_demo", False)):
            return False
        if not getattr(self, "ledger_ready", False):
            return False
        roles = getattr(self, "ledger_roles", None) or []
        if not roles:
            return False
        uid = str(role.get("uid") or "").strip()
        rname = str(role.get("name") or "").strip()
        hit = None
        if uid:
            hit = next((r for r in roles if str(r.get("key") or "") == uid), None)
        if hit is None and rname:
            base = re.split(r"[@.·]", rname)[0].strip()
            if base:
                hit = next(
                    (r for r in roles
                     if re.split(r"[@.·]", str(r.get("name") or ""))[0].strip() == base),
                    None)
        if hit is None:
            if uid and rname and ledger_book is not None:
                if not isinstance(getattr(self, "ledger_data", None), dict):
                    try:
                        self.ledger_data = ledger_book.load_book()
                    except Exception:
                        self.ledger_data = {"v": 1, "books": {}}
                ledger_book.ensure_role(
                    self.ledger_data, uid, name=rname,
                    server=str(role.get("server") or ""))
                if not getattr(self, "no_save", False):
                    try:
                        ledger_book.save_book(self.ledger_data)
                        self._sync_schedule_push()
                    except Exception:
                        pass
                self.ledger_role_key = uid
                try:
                    self._ledger_cancel_edit(silent=True)
                except Exception:
                    pass
                self._ledger_refresh()
                return True
            return False
        target_key = str(hit.get("key") or "")
        if not target_key or target_key == str(getattr(self, "ledger_role_key", "") or ""):
            return False
        self.ledger_role_key = target_key
        try:
            self._ledger_cancel_edit(silent=True)
        except Exception:
            pass
        self._ledger_refresh()
        return True

    def _ledger_add_role_dialog(self):
        """添加记账角色：优先列出本机茗伊未加入的角色，底部支持手动填写。"""
        if ledger_book is None:
            return
        if bool(getattr(self, "_ledger_demo", False)):
            return
        from PySide6.QtWidgets import QDialog, QListWidget, QListWidgetItem, QLineEdit
        import uuid

        dlg = QDialog(self)
        dlg.setWindowTitle("添加角色")
        dlg.resize(360, 320)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        existing = getattr(self, "ledger_roles", None) or []
        exist_keys = {str(r.get("key") or "").strip() for r in existing}
        exist_names = {
            re.split(r"[@.·]", str(r.get("name") or ""))[0].strip()
            for r in existing if str(r.get("name") or "").strip()
        }
        scanned = []
        try:
            import buy_ocr
            scanned = buy_ocr.scan_all_roles(self._money_root() or "") or []
        except Exception:
            scanned = []
        cands = []
        for r in scanned:
            uid = str(r.get("uid") or "").strip()
            nm = str(r.get("name") or "").strip()
            srv = str(r.get("server") or "").strip()
            if not uid or not nm:
                continue
            base = re.split(r"[@.·]", nm)[0].strip()
            if uid in exist_keys or base in exist_names:
                continue
            cands.append({"uid": uid, "name": nm, "server": srv})

        def _commit_role(uid, name, server):
            if not isinstance(getattr(self, "ledger_data", None), dict):
                try:
                    self.ledger_data = ledger_book.load_book()
                except Exception:
                    self.ledger_data = {"v": 1, "books": {}}
            ledger_book.ensure_role(self.ledger_data, uid, name=name, server=server)
            if not getattr(self, "no_save", False):
                try:
                    ledger_book.save_book(self.ledger_data)
                    self._sync_schedule_push()
                except Exception:
                    pass
            self.ledger_role_key = str(uid)
            try:
                self._ledger_cancel_edit(silent=True)
            except Exception:
                pass
            self._ledger_refresh()
            dlg.accept()

        lst = QListWidget()
        lst.setStyleSheet("QListWidget{border-radius:8px;padding:4px;}"
                          "QListWidget::item{height:30px;padding:0 8px;border-radius:6px;}")
        for c in cands:
            txt = ("%s · %s" % (c["name"], c["server"])) if c["server"] else c["name"]
            it = QListWidgetItem(txt)
            it.setData(Qt.UserRole, c)
            lst.addItem(it)
        if cands:
            lst.setCurrentRow(0)
            lst.itemDoubleClicked.connect(
                lambda it: _commit_role(**it.data(Qt.UserRole)))
            lay.addWidget(lst, 1)
            btn_pick = QPushButton("添加选中")
            btn_pick.setObjectName("priBtn")
            btn_pick.setFixedHeight(32)
            btn_pick.setCursor(Qt.PointingHandCursor)
            btn_pick.clicked.connect(
                lambda: _commit_role(**lst.currentItem().data(Qt.UserRole))
                if lst.currentItem() is not None else None)
            lay.addWidget(btn_pick)
        else:
            empty_lb = QLabel("未检测到可新增的本机角色（请先确认客户端路径，或直接在下方手动输入）")
            empty_lb.setObjectName("hint")
            empty_lb.setWordWrap(True)
            lay.addWidget(empty_lb)

        row = QHBoxLayout()
        row.setSpacing(8)
        ed_name = QLineEdit()
        ed_name.setPlaceholderText("角色名")
        ed_name.setFixedHeight(32)
        ed_srv = QLineEdit()
        ed_srv.setPlaceholderText("区服")
        ed_srv.setFixedHeight(32)
        ed_srv.setFixedWidth(96)
        btn_add = QPushButton("添加")
        btn_add.setObjectName("priBtn")
        btn_add.setFixedHeight(32)
        btn_add.setFixedWidth(72)
        btn_add.setCursor(Qt.PointingHandCursor)
        for _w in (ed_name, ed_srv):
            _w.setStyleSheet("height:30px;min-height:30px;max-height:30px;border-radius:8px;padding:0 8px;")
        btn_add.setStyleSheet("height:30px;min-height:30px;max-height:30px;border-radius:8px;padding:0 12px;")

        def _add_manual():
            nm = ed_name.text().strip()
            srv = ed_srv.text().strip()
            if not nm:
                return
            match = next(
                (r for r in scanned
                 if re.split(r"[@.·]", str(r.get("name") or ""))[0].strip() == nm
                 and (not srv or str(r.get("server") or "").strip() == srv)),
                None)
            if match and match.get("uid"):
                _commit_role(str(match["uid"]), str(match.get("name") or nm),
                             str(match.get("server") or srv))
            else:
                _commit_role("manual:" + uuid.uuid4().hex[:10], nm, srv)

        btn_add.clicked.connect(_add_manual)
        ed_name.returnPressed.connect(_add_manual)
        ed_srv.returnPressed.connect(_add_manual)
        row.addWidget(ed_name, 1)
        row.addWidget(ed_srv)
        row.addWidget(btn_add)
        lay.addLayout(row)
        dlg.exec()

    def _ledger_start_buy_mon(self, silent=False):
        """确保 OCR 扩展包就绪并启动 BuyPopupMonitor 后台线程。"""
        mon = getattr(self, "_buy_mon", None)
        if mon is not None and mon.isRunning():
            # 已在运行中：顺便把记账页跳到当前识别到的角色
            cur_r = getattr(self, "_buy_active_role", None)
            if cur_r:
                self._ledger_select_role_if_match(cur_r)
            return True
        try:
            if silent:
                pet_mod = self._pet_ocr_pack_ready()
                if pet_mod is None:
                    return False
            else:
                pet_mod = self._pet_ocr_ensure_pack(feature="监控购买")
                if pet_mod is None:
                    self._ledger_set_state("未就绪：已取消下载离线识别扩展包")
                    return False
            import buy_ocr
            client_root = ""
            try:
                client_root = self._money_root() or ""
            except Exception:
                pass
            mon = buy_ocr.BuyPopupMonitor(client_root=client_root, parent=self)
            mon.purchase_detected.connect(self._ledger_on_buy_detected)
            mon.status_changed.connect(self._ledger_set_state)
            mon.active_role_changed.connect(self._ledger_on_buy_role_changed)
            self._buy_active_role = None
            self._buy_mon = mon
            # 立即探测一次当前登录角色并自动跳到对应角色（优先按运行中剑三进程 PID 配对）
            try:
                role = buy_ocr.detect_running_role(client_root)
                if role and role.get("uid"):
                    self._buy_active_role = dict(role)
                    self._ledger_select_role_if_match(role)
            except Exception:
                pass
            mon.start()
            return True
        except Exception as e:
            if not silent:
                self._ledger_set_state("购买监控启动失败：%s" % e)
            return False

    def _ledger_on_buy_role_changed(self, role):
        """接收监控线程识别到的当前登录游戏角色，并自动切换记账页角色。"""
        if isinstance(role, dict) and role.get("uid"):
            self._buy_active_role = dict(role)
            self._ledger_select_role_if_match(role)

    def _ledger_open_buy_opt_menu(self):
        """弹出「监控购买」提醒设置菜单（游戏内悬浮提示 / 记账提示音）。"""
        btn = getattr(self, "ledger_btn_buy_opt", None)
        menu = QMenu(self)
        act_hud = menu.addAction("游戏内悬浮提示")
        act_hud.setCheckable(True)
        act_hud.setChecked(bool(self.cfg.get("ledger_buy_hud", True)))
        act_hud.toggled.connect(self._ledger_toggle_buy_hud)
        act_snd = menu.addAction("记账提示音")
        act_snd.setCheckable(True)
        act_snd.setChecked(bool(self.cfg.get("ledger_buy_sound", True)))
        act_snd.toggled.connect(self._ledger_toggle_buy_sound)
        if btn is not None:
            menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))
        else:
            menu.exec(QCursor.pos())

    def _ledger_toggle_buy_hud(self, checked):
        """开关游戏内记账悬浮轻提示条。"""
        self.ledger_buy_hud = bool(checked)
        self.cfg["ledger_buy_hud"] = self.ledger_buy_hud
        if not self.ledger_buy_hud:
            hud = getattr(self, "_buy_hud_toast", None)
            if hud is not None:
                try:
                    hud.hide()
                except Exception:
                    pass
        try:
            self._save_cfg()
        except Exception:
            pass

    def _ledger_toggle_buy_sound(self, checked):
        """开关记账成功轻提示音。"""
        self.ledger_buy_sound = bool(checked)
        self.cfg["ledger_buy_sound"] = self.ledger_buy_sound
        try:
            self._save_cfg()
        except Exception:
            pass

    def _ledger_stop_buy_mon(self):
        """安全停止 BuyPopupMonitor 后台线程。"""
        hud = getattr(self, "_buy_hud_toast", None)
        if hud is not None:
            try:
                hud.hide()
            except Exception:
                pass
        mon = getattr(self, "_buy_mon", None)
        if mon is None:
            return
        try:
            mon.stop()
            if mon.isRunning():
                mon.wait(2000)
        except Exception:
            pass
        self._buy_mon = None

    def _ledger_resolve_buy_role(self, info=None):
        """解析购买归属角色，返回 (role_key, role_name, role_server)。

        优先级：事件附带 role → 缓存的当前登录角色 → 即时探测 my#data → 记账页选中角色。
        """
        cand = None
        if isinstance(info, dict) and isinstance(info.get("role"), dict) and info["role"].get("uid"):
            cand = info["role"]
        elif isinstance(getattr(self, "_buy_active_role", None), dict) and self._buy_active_role.get("uid"):
            cand = self._buy_active_role
        else:
            try:
                import buy_ocr
                cand = buy_ocr.detect_active_role(self._money_root() or "")
            except Exception:
                cand = None

        if cand and cand.get("uid"):
            rk = str(cand["uid"])
            meta = self._ledger_role_meta(rk) or {}
            rname = str(cand.get("name") or meta.get("name") or rk)
            rsrv = str(cand.get("server") or meta.get("server") or "")
            return rk, rname, rsrv

        rk = str(getattr(self, "ledger_role_key", "") or "")
        meta = self._ledger_role_meta(rk) or {}
        return rk, str(meta.get("name") or rk), str(meta.get("server") or "")

    def _ledger_on_buy_detected(self, info):
        """收到购买确认事件后写入账本支出，并弹出可一键撤销的轻提示条。"""
        if ledger_book is None or not isinstance(info, dict):
            return
        name = str(info.get("name") or "").strip()
        qty = int(info.get("qty") or 1)
        copper = int(info.get("copper") or 0)
        if not name or copper <= 0:
            return
        role_key, role_name, role_server = self._ledger_resolve_buy_role(info)
        if not role_key:
            self._ledger_set_state("未选择记账角色，已跳过：%s" % name)
            return
        # 主窗口级 0.9s 去重（防同一笔重复入账，且不误吞 1~3s 内连续购买同名物品）
        _now_m = time.monotonic()
        _dedup = getattr(self, "_buy_rec_dedup", None)
        if not isinstance(_dedup, dict):
            _dedup = {}
            self._buy_rec_dedup = _dedup
        for _k in [k for k, t in _dedup.items() if _now_m - t > 0.9]:
            _dedup.pop(_k, None)
        _dkey = (role_key, name, qty, copper)
        if _dkey in _dedup:
            return
        _dedup[_dkey] = _now_m
        ts_val = float(info.get("ts") or time.time())
        date_str = time.strftime("%Y-%m-%d", time.localtime(ts_val))
        custom_note = str(info.get("note") or "").strip()
        note = custom_note if custom_note else ("购买：%s" % name if qty <= 1 else "购买：%s×%d" % (name, qty))
        demo = bool(getattr(self, "_ledger_demo", False))
        if not demo and not isinstance(getattr(self, "ledger_data", None), dict):
            try:
                self.ledger_data = ledger_book.load_book()
            except Exception:
                self.ledger_data = {"v": 1, "books": {}}
        data = self._ledger_demo_data if demo else self.ledger_data
        if not isinstance(data, dict):
            data = {"v": 1, "books": {}}
            if demo:
                self._ledger_demo_data = data
            else:
                self.ledger_data = data
        entry = ledger_book.add_entry(
            data, role_key, date_str, "out", copper, note=note, ts=ts_val,
            name=role_name, server=role_server, src="mon")
        if entry is None:
            return
        if not demo and not getattr(self, "no_save", False):
            ledger_book.save_book(data)
            try:
                self._sync_schedule_push()
            except Exception:
                pass
        # 若记账页已就绪：新角色刷新列表，且自动切换到刚入账的角色以便立即看到记录
        if getattr(self, "ledger_ready", False) and not demo:
            known_keys = {str(r.get("key") or "") for r in (getattr(self, "ledger_roles", None) or [])}
            cur_rk = str(getattr(self, "ledger_role_key", "") or "")
            if role_key not in known_keys:
                try:
                    self._ledger_refresh()
                except Exception:
                    pass
            if cur_rk != role_key:
                try:
                    self._ledger_select_role_if_match({
                        "uid": role_key, "name": role_name, "server": role_server,
                    })
                except Exception:
                    pass
        self._buy_toast_last = (role_key, str(entry.get("id") or ""))
        rname = role_name or role_key
        amt = ledger_gold_text(copper)
        msg = "已自动记账：%s  \u2212%s（%s）" % (note, amt, rname)
        if info.get("chat_verified"):
            msg += " · 已核对"
        lb = getattr(self, "ledger_buy_toast_lb", None)
        toast = getattr(self, "ledger_buy_toast", None)
        if lb is not None and toast is not None:
            lb.setText(msg)
            toast.setVisible(True)
            tm = getattr(self, "_buy_toast_timer", None)
            if tm is not None:
                tm.start(12000)
        if not demo and bool(self.cfg.get("ledger_buy_hud", True)):
            try:
                hud = getattr(self, "_buy_hud_toast", None)
                if hud is None:
                    hud = _BuyOverlayToast()
                    self._buy_hud_toast = hud
                hud.show_notice(
                    "✓ 已记账 · %s｜%s  \u2212%s" % (rname, note, amt),
                    win_rect=info.get("win_rect"),
                    duration_ms=3000,
                )
            except Exception:
                pass
        if not demo and bool(self.cfg.get("ledger_buy_sound", True)):
            _play_buy_chime()
        self._ledger_set_state(msg)
        try:
            self._ledger_refresh_all()
        except Exception:
            pass

    def _ledger_undo_buy_toast(self):
        """撤销轻提示条对应的操作（自动购买记账撤销 / 手动删除撤销恢复）。"""
        del_last = getattr(self, "_del_toast_last", None)
        last = getattr(self, "_buy_toast_last", None)
        toast = getattr(self, "ledger_buy_toast", None)
        if toast is not None:
            toast.setVisible(False)
        tm = getattr(self, "_buy_toast_timer", None)
        if tm is not None:
            tm.stop()
        if ledger_book is None:
            return
        demo = bool(getattr(self, "_ledger_demo", False))
        data = self._ledger_demo_data if demo else self.ledger_data
        if del_last:
            self._del_toast_last = None
            self._buy_toast_last = None
            role_key, entry_copy = del_last
            if isinstance(data, dict) and ledger_book.restore_entry(data, role_key, entry_copy):
                if not demo and not getattr(self, "no_save", False):
                    ledger_book.save_book(data)
                    try:
                        self._sync_schedule_push()
                    except Exception:
                        pass
                self._ledger_set_state("已撤销删除，记录已恢复")
                try:
                    self._ledger_refresh_all()
                except Exception:
                    pass
            return
        if not last:
            return
        role_key, entry_id = last
        self._buy_toast_last = None
        if not role_key or not entry_id:
            return
        if isinstance(data, dict) and ledger_book.delete_entry(data, role_key, entry_id):
            if not demo and not getattr(self, "no_save", False):
                ledger_book.save_book(data)
                try:
                    self._sync_schedule_push()
                except Exception:
                    pass
            self._ledger_set_state("已撤销刚才的自动购买记账")
            try:
                self._ledger_refresh_all()
            except Exception:
                pass

    def _ledger_open_calendar(self):
        """点击日期框弹出日历选择日期（类似 Excel 日期选择器）。"""
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QCalendarWidget
        ed = getattr(self, "ledger_ed_date", None)
        if ed is None:
            return
        pop = getattr(self, "_ledger_cal_popup", None)
        if pop is not None and _h()._qt_alive(pop):
            pop.close()
        pop = QFrame(self, Qt.Popup | Qt.FramelessWindowHint)
        pop.setObjectName("ledgerCard")
        pop.setProperty("popup", "1")
        pl = QVBoxLayout(pop)
        pl.setContentsMargins(6, 6, 6, 6)
        cal = QCalendarWidget(pop)
        cal.setGridVisible(True)
        cal.setVerticalHeaderFormat(QCalendarWidget.NoVerticalHeader)
        p = ledger_book.parse_date(ed.text().strip()) if ledger_book else None
        if p:
            cal.setSelectedDate(QDate(p[0], p[1], p[2]))
        else:
            cal.setSelectedDate(QDate.currentDate())

        def _pick(qd):
            ed.setText(qd.toString("yyyy-MM-dd"))
            pop.close()

        cal.clicked.connect(_pick)
        pl.addWidget(cal)
        self._ledger_cal_popup = pop
        pop.adjustSize()
        pos = ed.mapToGlobal(QPoint(0, ed.height() + 4))
        pop.move(pos)
        pop.show()

    def _ledger_sys_date_window(self, rb):
        """根据设置计算系统记录的时间窗口 (start, end)。"""
        mode = str(self.cfg.get("ledger_sys_range") or "follow")
        today = datetime.now().date()
        today_s = today.isoformat()
        if mode == "today":
            return today_s, today_s
        if mode == "3d":
            return (today - timedelta(days=2)).isoformat(), today_s
        if mode == "7d":
            return (today - timedelta(days=6)).isoformat(), today_s
        if mode == "30d":
            return (today - timedelta(days=29)).isoformat(), today_s
        if mode == "custom":
            cs = str(self.cfg.get("ledger_sys_start") or "").strip()
            ce = str(self.cfg.get("ledger_sys_end") or "").strip()
            p0 = ledger_book.parse_date(cs) if ledger_book else None
            p1 = ledger_book.parse_date(ce) if ledger_book else None
            if p0 and p1:
                s0, s1 = "%04d-%02d-%02d" % p0, "%04d-%02d-%02d" % p1
                return (s0, s1) if s0 <= s1 else (s1, s0)
        return str(rb["start"]), str(rb["end"])

    def _ledger_collect_sys_rows(self, data, key, s_lo, s_hi, rname="", rsrv=""):
        """合并本机茗伊聊天库与云端同步缓存的系统记录，并把本机新采集记录落盘上云。"""
        ov, hd = ledger_book.sys_meta_of(data, key)
        ck = (str(key), str(rname), str(s_lo), str(s_hi))
        cache = getattr(self, "_ledger_sys_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._ledger_sys_cache = cache
        if ck not in cache:
            try:
                local_sys = ledger_book.load_system_entries(
                    key, s_lo, s_hi, client_root=self._money_root(),
                    overrides=None, hidden=None,
                    role_name=rname, role_server=rsrv)
            except Exception:
                local_sys = []
            cache[ck] = local_sys
            if local_sys and not getattr(self, "_ledger_demo", False):
                try:
                    if ledger_book.upsert_sys_entries(
                            data, key, local_sys, name=rname, server=rsrv):
                        if not getattr(self, "no_save", False):
                            if ledger_book.save_book(data):
                                try:
                                    self._sync_schedule_push()
                                except Exception:
                                    pass
                except Exception:
                    pass
        local_sys = cache.get(ck) or []
        by_id = {}
        for se in ledger_book.sys_entries_of(data, key):
            d = str(se.get("date") or "")
            if s_lo <= d <= s_hi:
                sid = str(se.get("id") or "").strip()
                if sid:
                    by_id[sid] = dict(se)
        for se in local_sys:
            sid = str(se.get("id") or "").strip()
            if sid:
                by_id[sid] = dict(se)
        out = []
        for sid, se in by_id.items():
            if sid in hd:
                continue
            if sid in ov and str(ov[sid]).strip():
                se["note"] = str(ov[sid]).strip()
            out.append(se)
        return out

    def _ledger_merged_entries(self, key, rb):
        """合并手工记录与（开启时）本地/云端同步的系统记录。"""
        data = (self._ledger_demo_data if getattr(self, "_ledger_demo", False)
                else self.ledger_data) or {"v": 1, "books": {}}
        manual = ledger_book.entries_of(data, key) if key else []
        merged = list(manual)
        if key and not getattr(self, "_ledger_demo", False) and getattr(self, "ledger_show_sys", False):
            s_lo, s_hi = self._ledger_sys_date_window(rb)
            rmeta = self._ledger_role_meta(key) or {}
            rname = str(rmeta.get("name") or "")
            rsrv = str(rmeta.get("server") or "")
            sys_rows = self._ledger_collect_sys_rows(data, key, s_lo, s_hi, rname=rname, rsrv=rsrv)
            merged.extend(ledger_book.dedup_system_entries(manual, sys_rows))
        if key and not getattr(self, "_ledger_demo", False) and getattr(self, "ledger_auto_comp", True):
            try:
                comps = ledger_book.auto_comp_entries(data, key, merged, rb["start"], rb["end"])
                if comps:
                    merged.extend(comps)
            except Exception:
                pass
        # 同日内差值补偿（comp=True）置顶在每日明细最上方，其余记录仍按时间倒序
        merged.sort(key=lambda x: (
            str(x.get("date") or ""),
            1 if x.get("comp") else 0,
            float(x.get("ts") or 0.0),
        ), reverse=True)
        return merged

    def _ledger_open_sys_manage(self):
        """齿轮设置弹窗：系统记录时间范围 + 批量改备注 / 批量删除。"""
        from PySide6.QtWidgets import (
            QDialog, QComboBox, QTableWidget, QTableWidgetItem,
            QHeaderView, QAbstractItemView, QMessageBox
        )
        key = getattr(self, "ledger_role_key", "")
        role = self._ledger_role_meta(key)
        if not key or ledger_book is None:
            self._ledger_set_state("请先选择角色后再管理记录")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("系统记录设置与批量管理 — %s" % (role.get("name") if role else key))
        dlg.resize(740, 520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 1. 系统记录时间范围设置
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(QLabel("系统记录时间范围："))
        cmb = QComboBox(dlg)
        modes = [
            ("follow", "跟随当前周期（默认）"),
            ("today", "仅今天"),
            ("3d", "最近 3 天"),
            ("7d", "最近 7 天"),
            ("30d", "最近 30 天"),
            ("custom", "自定义日期范围"),
        ]
        for mk, ml in modes:
            cmb.addItem(ml, mk)
        cur_mode = str(self.cfg.get("ledger_sys_range") or "follow")
        for idx_m, (mk, _) in enumerate(modes):
            if mk == cur_mode:
                cmb.setCurrentIndex(idx_m)
                break
        top.addWidget(cmb)
        ed_s = QLineEdit(str(self.cfg.get("ledger_sys_start") or time.strftime("%Y-%m-01")))
        ed_e = QLineEdit(str(self.cfg.get("ledger_sys_end") or time.strftime("%Y-%m-%d")))
        ed_s.setPlaceholderText("YYYY-MM-DD")
        ed_e.setPlaceholderText("YYYY-MM-DD")
        ed_s.setFixedWidth(104)
        ed_e.setFixedWidth(104)
        lb_to = QLabel("至")
        btn_apply_rng = QPushButton("应用范围")
        btn_apply_rng.setObjectName("ghostBtn")
        top.addWidget(ed_s)
        top.addWidget(lb_to)
        top.addWidget(ed_e)
        top.addWidget(btn_apply_rng)
        top.addStretch(1)
        lay.addLayout(top)

        def _sync_custom_vis():
            is_c = cmb.currentData() == "custom"
            ed_s.setVisible(is_c)
            lb_to.setVisible(is_c)
            ed_e.setVisible(is_c)
            btn_apply_rng.setVisible(is_c)

        _sync_custom_vis()

        # 2. 快捷勾选栏
        sel_bar = QHBoxLayout()
        sel_bar.setSpacing(6)
        lb_stat = QLabel("")
        lb_stat.setObjectName("hint")
        for txt, fn in (
            ("全选", lambda: _check_by(lambda r: True)),
            ("取消全选", lambda: _check_by(lambda r: False)),
            ("仅选系统", lambda: _check_by(lambda r: bool(r.get("system")))),
            ("仅选手动", lambda: _check_by(lambda r: not r.get("system"))),
        ):
            b = QPushButton(txt)
            b.setObjectName("ghostBtn")
            b.setFixedHeight(28)
            b.setStyleSheet("QPushButton#ghostBtn{height:26px;min-height:26px;max-height:26px;padding:0 10px;}")
            b.clicked.connect(fn)
            sel_bar.addWidget(b)
        sel_bar.addStretch(1)
        sel_bar.addWidget(lb_stat)
        lay.addLayout(sel_bar)

        # 3. 记录表格
        tbl = QTableWidget(0, 5, dlg)
        tbl.setHorizontalHeaderLabels(["选", "日期", "来源", "金额", "备注（可双击单条修改）"])
        tbl.verticalHeader().setVisible(False)
        tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        tbl.setAlternatingRowColors(True)
        hh = tbl.horizontalHeader()
        hh.setFixedHeight(32)
        tbl.setStyleSheet("QHeaderView::section{padding:4px 6px;min-height:28px;}")
        hh.setSectionResizeMode(0, QHeaderView.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.Fixed)
        hh.setSectionResizeMode(3, QHeaderView.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.Stretch)
        tbl.setColumnWidth(0, 38)
        tbl.setColumnWidth(1, 96)
        tbl.setColumnWidth(2, 68)
        tbl.setColumnWidth(3, 120)
        lay.addWidget(tbl, 1)

        rows_ref = []
        _loading_tbl = [False]

        def _persist_and_refresh():
            if not getattr(self, "no_save", False):
                ledger_book.save_book(self.ledger_data)
                try:
                    self._sync_schedule_push()
                except Exception:
                    pass
            self._ledger_sys_cache = {}
            self._ledger_refresh_all()

        def _reload_table():
            _loading_tbl[0] = True
            try:
                rb = self._ledger_range_bounds()
                s_lo, s_hi = self._ledger_sys_date_window(rb)
                data = self.ledger_data or {"v": 1, "books": {}}
                all_manual = ledger_book.entries_of(data, key)
                manual = ledger_book.range_entries(all_manual, rb["start"], rb["end"])
                _ov, hd = ledger_book.sys_meta_of(data, key)
                rmeta = self._ledger_role_meta(key) or {}
                sys_rows = self._ledger_collect_sys_rows(
                    data, key, s_lo, s_hi,
                    rname=str(rmeta.get("name") or ""),
                    rsrv=str(rmeta.get("server") or ""))
                sys_rows = ledger_book.dedup_system_entries(all_manual, sys_rows)
                all_rows = list(manual) + list(sys_rows)
                all_rows.sort(key=lambda x: (str(x.get("date") or ""), float(x.get("ts") or 0.0)), reverse=True)
                rows_ref.clear()
                rows_ref.extend(all_rows)
                tbl.setRowCount(len(all_rows))
                for i, e in enumerate(all_rows):
                    it_chk = QTableWidgetItem("")
                    it_chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    it_chk.setCheckState(Qt.Unchecked)
                    tbl.setItem(i, 0, it_chk)
                    it_d = QTableWidgetItem(str(e.get("date") or ""))
                    it_d.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    tbl.setItem(i, 1, it_d)
                    is_sys = bool(e.get("system"))
                    is_in = str(e.get("kind")) != "out"
                    is_mon = (not is_sys) and (
                        str(e.get("src") or "") == "mon"
                        or str(e.get("note") or "").startswith("购买：")
                    )
                    src = ("系统收入" if is_in else "系统支出") if is_sys else (
                        ("监控收入" if is_in else "监控支出") if is_mon
                        else ("手动收入" if is_in else "手动支出")
                    )
                    it_s = QTableWidgetItem(src)
                    it_s.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    tbl.setItem(i, 2, it_s)
                    amt_txt = ("+" if is_in else "-") + ledger_balance_text(int(e.get("copper") or 0))
                    it_a = QTableWidgetItem(amt_txt)
                    it_a.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                    tbl.setItem(i, 3, it_a)
                    raw_note = str(e.get("note") or "")
                    if is_mon and not re.match(r"^\d{2}:\d{2}\s", raw_note):
                        try:
                            ets = float(e.get("ts") or 0.0)
                            if ets > 0:
                                raw_note = "%s %s" % (time.strftime("%H:%M", time.localtime(ets)), raw_note)
                        except Exception:
                            pass
                    it_n = QTableWidgetItem(raw_note)
                    it_n.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable)
                    tbl.setItem(i, 4, it_n)
                lb_stat.setText("共 %d 条（系统 %d · 手动 %d · 已隐藏系统 %d）"
                                % (len(all_rows), len(sys_rows), len(manual), len(hd)))
            finally:
                _loading_tbl[0] = False

        def _check_by(pred):
            for i, e in enumerate(rows_ref):
                it = tbl.item(i, 0)
                if it is not None:
                    it.setCheckState(Qt.Checked if pred(e) else Qt.Unchecked)

        def _checked_rows():
            return [rows_ref[i] for i in range(len(rows_ref))
                    if tbl.item(i, 0) is not None and tbl.item(i, 0).checkState() == Qt.Checked]

        def _on_item_changed(it):
            if _loading_tbl[0] or it.column() != 4:
                return
            r = it.row()
            if not (0 <= r < len(rows_ref)):
                return
            e = rows_ref[r]
            new_note = it.text().strip()
            if e.get("system"):
                ledger_book.set_sys_note(
                    self.ledger_data, key, e["id"], new_note,
                    name=(role.get("name") if role else ""), server=(role.get("server") if role else ""))
            else:
                ledger_book.update_entry(self.ledger_data, key, e["id"], note=new_note)
            e["note"] = new_note
            _persist_and_refresh()

        tbl.itemChanged.connect(_on_item_changed)

        def _save_range():
            self.cfg["ledger_sys_range"] = cmb.currentData()
            self.cfg["ledger_sys_start"] = ed_s.text().strip()
            self.cfg["ledger_sys_end"] = ed_e.text().strip()
            try:
                self._save_cfg()
            except Exception:
                pass
            self._ledger_sys_cache = {}
            self._ledger_refresh_all()
            _reload_table()

        cmb.currentIndexChanged.connect(lambda _: (_sync_custom_vis(), _save_range()))
        btn_apply_rng.clicked.connect(_save_range)

        # 4. 底部批量操作栏
        bot = QHBoxLayout()
        bot.setSpacing(8)
        ed_batch = QLineEdit()
        ed_batch.setPlaceholderText("输入新备注，点击「批量改备注」应用到勾选记录…")
        ed_batch.setFixedHeight(32)
        ed_batch.setStyleSheet("height:30px;min-height:30px;max-height:30px;")
        bot.addWidget(ed_batch, 1)
        btn_note = QPushButton("批量改备注")
        btn_note.setObjectName("priBtn")
        btn_del = QPushButton("批量删除")
        btn_del.setObjectName("ghostBtn")
        btn_restore = QPushButton("恢复已隐藏系统")
        btn_restore.setObjectName("ghostBtn")
        btn_close = QPushButton("关闭")
        btn_close.setObjectName("ghostBtn")
        for b in (btn_note, btn_del, btn_restore, btn_close):
            b.setFixedHeight(32)
            b.setStyleSheet("height:30px;min-height:30px;max-height:30px;padding:0 12px;")
            bot.addWidget(b)
        lay.addLayout(bot)

        def _do_batch_note():
            sel = _checked_rows()
            txt = ed_batch.text().strip()
            if not sel:
                QMessageBox.information(dlg, "提示", "请先勾选要修改备注的记录。")
                return
            if not txt:
                QMessageBox.information(dlg, "提示", "请先输入新的备注内容。")
                return
            for e in sel:
                if e.get("system"):
                    ledger_book.set_sys_note(
                        self.ledger_data, key, e["id"], txt,
                        name=(role.get("name") if role else ""), server=(role.get("server") if role else ""))
                else:
                    ledger_book.update_entry(self.ledger_data, key, e["id"], note=txt)
            _persist_and_refresh()
            _reload_table()
            ed_batch.clear()

        def _do_batch_del():
            sel = _checked_rows()
            if not sel:
                QMessageBox.information(dlg, "提示", "请先勾选要删除的记录。")
                return
            ans = QMessageBox.question(
                dlg, "确认批量删除",
                "确定删除/隐藏选中的 %d 条记录吗？\n（手动记录将被删除；系统记录将被隐藏，不修改游戏文件且可随时恢复）" % len(sel))
            if ans != QMessageBox.Yes:
                return
            sys_ids = []
            for e in sel:
                if e.get("system"):
                    sys_ids.append(e["id"])
                else:
                    ledger_book.delete_entry(self.ledger_data, key, e["id"])
            if sys_ids:
                ledger_book.hide_sys_entries(
                    self.ledger_data, key, sys_ids,
                    name=(role.get("name") if role else ""), server=(role.get("server") if role else ""))
            _persist_and_refresh()
            _reload_table()

        def _do_restore():
            n = ledger_book.restore_sys_hidden(self.ledger_data, key)
            if n <= 0:
                QMessageBox.information(dlg, "提示", "当前角色没有已隐藏的系统记录。")
                return
            _persist_and_refresh()
            _reload_table()

        btn_note.clicked.connect(_do_batch_note)
        btn_del.clicked.connect(_do_batch_del)
        btn_restore.clicked.connect(_do_restore)
        btn_close.clicked.connect(dlg.accept)

        _reload_table()
        dlg.exec()

    def _ledger_sync_pre_flush(self, force=False):
        """云同步上传前顺手把本机最新茗伊余额刷新进 snapshots，不必先切到记账页。"""
        if ledger_book is None or getattr(self, "no_save", False) or getattr(self, "_ledger_demo", False):
            return False
        now_t = time.time()
        if not force and now_t - float(getattr(self, "_ledger_pre_flush_at", 0) or 0) < 60.0:
            return False
        self._ledger_pre_flush_at = now_t
        try:
            roles = self._ledger_local_roles()
        except Exception:
            return False
        if not roles:
            return False
        try:
            data = ledger_book.load_book()
        except Exception:
            return False
        dirty = False
        for r in roles:
            if not r.get("has_local"):
                continue
            try:
                ts = float(r.get("time") or 0)
                ds = time.strftime("%Y-%m-%d", time.localtime(ts)) if ts > 0 else time.strftime("%Y-%m-%d")
            except Exception:
                ts = 0.0
                ds = time.strftime("%Y-%m-%d")
            if ledger_book.record_snapshot(
                    data, r["key"], ds, int(r.get("total") or 0),
                    name=r.get("name") or "", server=r.get("server") or "",
                    ts=(ts if ts > 0 else None)):
                dirty = True
        if dirty:
            ledger_book.save_book(data)
            if getattr(self, "ledger_ready", False):
                self.ledger_data = data
        return dirty

    def _ledger_refresh(self):
        """重读角色/账本，重排汇总卡、折线图与每日明细。"""
        if not getattr(self, "ledger_ready", False) or ledger_book is None:
            return
        demo = bool(getattr(self, "_ledger_demo", False))
        if demo:
            roles = list(self._ledger_demo_roles)
            data = self._ledger_demo_data or {"v": 1, "books": {}}
        else:
            data = ledger_book.load_book()
            self.ledger_data = data
            roles = self._ledger_local_roles()
            # 自动记录各角色当日最后的茗伊真实余额快照（用于真实折线图，不倒推）
            snap_dirty = False
            for r in roles:
                if not r.get("has_local"):
                    continue
                try:
                    ts = float(r.get("time") or 0)
                    ds = time.strftime("%Y-%m-%d", time.localtime(ts)) if ts > 0 else time.strftime("%Y-%m-%d")
                except Exception:
                    ts = 0.0
                    ds = time.strftime("%Y-%m-%d")
                if ledger_book.record_snapshot(
                        data, r["key"], ds, int(r.get("total") or 0),
                        name=r.get("name") or "", server=r.get("server") or "",
                        ts=(ts if ts > 0 else None)):
                    snap_dirty = True
            if snap_dirty and not getattr(self, "no_save", False):
                if ledger_book.save_book(data):
                    try:
                        self._sync_schedule_push()
                    except Exception:
                        pass
            # 补齐云端同步过来但本机暂无茗伊金钱快照的角色（含仅有快照/手动新建的角色）
            seen_keys = {r["key"] for r in roles}
            for bkey, book in (data.get("books") or {}).items():
                bk = str(bkey)
                if bk in seen_keys or not isinstance(book, dict):
                    continue
                if not (book.get("entries") or book.get("snapshots") or book.get("sys_entries") or book.get("name")):
                    continue
                bnm = str(book.get("name") or "").strip() or bk
                bsrv = str(book.get("server") or "").strip()
                roles.append({"key": bk, "name": bnm, "server": bsrv,
                              "total": 0, "time": 0.0, "has_local": False})
            # 保持主页绑定角色顺序在前，云端补充角色在后
        self.ledger_roles = roles
        items = [(r["key"],
                  ("%s · %s" % (r["name"], r["server"])) if r.get("server") else r["name"],
                  None) for r in roles]
        key = getattr(self, "ledger_role_key", "")
        keys = [r["key"] for r in roles]
        if key not in keys:
            key = keys[0] if keys else ""
        self.ledger_role_key = key
        self.ledger_sel_role.blockSignals(True)
        self.ledger_sel_role.set_items(items, value=(key if key else None))
        self.ledger_sel_role.blockSignals(False)
        self.ledger_sel_role.setEnabled(bool(items))
        # 监控已开启时，同步按钮勾选态并优先切到当前识别到的在线角色
        btn_bm = getattr(self, "ledger_btn_buy_mon", None)
        mon_bm = getattr(self, "_buy_mon", None)
        if btn_bm is not None:
            is_on = bool(mon_bm is not None and mon_bm.isRunning())
            if btn_bm.isChecked() != is_on:
                btn_bm.blockSignals(True)
                btn_bm.setChecked(is_on)
                btn_bm.blockSignals(False)
        if not getattr(self, "_ledger_buy_role_synced", False) and not getattr(self, "_ledger_demo", False):
            self._ledger_buy_role_synced = True
            cur_r = getattr(self, "_buy_active_role", None)
            if isinstance(cur_r, dict) and cur_r.get("uid"):
                if self._ledger_select_role_if_match(cur_r):
                    return
            elif bool(self.cfg.get("ledger_buy_mon", True)):
                QTimer.singleShot(200, self._ledger_auto_start_buy_mon)
        rb = self._ledger_range_bounds()
        if rb["range"] == "month":
            y, m = rb["ym"]
            self.ledger_lb_month.setText("%d 年 %d 月" % (y, m))
            self.ledger_btn_prev.setVisible(True)
            self.ledger_btn_next.setVisible(True)
        else:
            self.ledger_lb_month.setText("%s ~ %s" % (rb["start"][5:], rb["end"][5:]))
            self.ledger_btn_prev.setVisible(False)
            self.ledger_btn_next.setVisible(False)
        b = (getattr(self, "ledger_range_btns", {}) or {}).get(rb["range"])
        if b is not None and not b.isChecked():
            b.setChecked(True)
        self._ledger_refresh_all()

    def _ledger_refresh_all(self):
        if not getattr(self, "ledger_ready", False) or ledger_book is None:
            return
        self._ledger_sync_sys_lag_badge()
        rb = self._ledger_range_bounds()
        rng, rname = rb["range"], rb["label"]
        y, m = rb["ym"]
        key = getattr(self, "ledger_role_key", "")
        role = self._ledger_role_meta(key)
        entries = self._ledger_merged_entries(key, rb) if key else []
        summ = ledger_book.range_summary(entries, rb["start"], rb["end"])
        pal = self._ledger_pal()

        # 汇总卡标题与字色随周期及皮肤同步：本周收入 / 本月收入 / 本赛季收入
        for ck, tail in (("income", "收入"), ("expense", "支出"), ("net", "净变动"), ("cur", "当前金币")):
            c = (self.ledger_cards or {}).get(ck)
            if not c:
                continue
            col_hex = pal.get(c.get("col", "text"), pal["text"])
            if c.get("val") is not None:
                c["val"].setStyleSheet("color:%s;" % col_hex)
            if ck != "cur" and c.get("k") is not None:
                dot = '<span style="color:%s;font-size:9px">●</span>&nbsp;' % col_hex
                c["dot"] = dot
                c["k"].setText(dot + rname + tail)

        def _set_card(k, copper, mode, icon_h=18):
            c = (self.ledger_cards or {}).get(k)
            if not c:
                return
            v = int(copper or 0)
            if mode == "in":
                sign = "+" if v > 0 else ""
            elif mode == "out":
                sign = "\u2212" if v > 0 else ""
            elif mode == "net":
                sign = "+" if v > 0 else ("\u2212" if v < 0 else "")
            else:
                sign = ""
            c["val"].setText(sign + ledger_money_html(abs(v), icon_h=icon_h))

        data_cur = (self._ledger_demo_data if getattr(self, "_ledger_demo", False)
                    else self.ledger_data) or {"v": 1, "books": {}}
        _set_card("income", summ["income"], "in")
        _set_card("expense", summ["expense"], "out")
        _set_card("net", summ["net"], "net")
        # 当前金币：对比本机茗伊快照与云端/账本 snapshots 日期（同日比秒级时间戳），取较新的一方
        snaps_all = ledger_book.snapshots_of(data_cur, key) if key else {}
        snap_ts_all = ledger_book.snapshot_ts_of(data_cur, key) if key else {}
        latest_snap_d = max(snaps_all) if snaps_all else ""
        cloud_ts = float(snap_ts_all.get(latest_snap_d) or 0) if latest_snap_d else 0.0
        local_d = ""
        local_ts = 0.0
        local_has = bool(role and role.get("has_local", True))
        local_total = int(role.get("total") or 0) if role else 0
        if local_has:
            try:
                local_ts = float(role.get("time") or 0)
                if local_ts > 0:
                    local_d = time.strftime("%Y-%m-%d", time.localtime(local_ts))
            except Exception:
                local_ts = 0.0
                local_d = ""
        use_cloud_snap = bool(
            latest_snap_d and (
                not local_has
                or (local_d and latest_snap_d > local_d)
                or (local_d and latest_snap_d == local_d and cloud_ts > local_ts > 0)
                or (not local_d and local_total == 0)
            )
        )
        if use_cloud_snap:
            cur_total = int(snaps_all[latest_snap_d])
        else:
            cur_total = local_total
        _set_card("cur", cur_total, "plain")

        if summ["in_count"]:
            self.ledger_cards["income"]["sub"].setText(
                "共 %d 笔 · %s" % (summ["in_count"], ledger_gold_text(summ["income"])))
        else:
            self.ledger_cards["income"]["sub"].setText("%s还没有收入" % rname)
        if summ["out_count"]:
            self.ledger_cards["expense"]["sub"].setText(
                "共 %d 笔 · %s" % (summ["out_count"], ledger_gold_text(summ["expense"])))
        else:
            self.ledger_cards["expense"]["sub"].setText("%s还没有支出" % rname)
        self.ledger_cards["net"]["sub"].setText("收入 − 支出")
        if use_cloud_snap:
            cur_sub = ledger_balance_text(cur_total) + " · " + latest_snap_d[5:] + " 云端同步"
        elif role is None:
            cur_sub = "未读取到本地角色"
        elif not role.get("has_local", True):
            cur_sub = "本机暂无茗伊金钱快照"
        else:
            cur_sub = ledger_balance_text(cur_total)
            try:
                ts = float(role.get("time") or 0)
                if ts > 0:
                    cur_sub += " · " + time.strftime("%m-%d", time.localtime(ts)) + " 记录"
            except Exception:
                pass
        self.ledger_cards["cur"]["sub"].setText(cur_sub)

        # 折线图：只画有真实茗伊快照的日期，不倒推之前没有记录的日子
        bal_days = []
        labels = []
        base_bal = None
        first_lbl = ""
        x_step = 1
        if key and rb["chart_end"]:
            pts = ledger_book.snapshot_points(data_cur, key, rb["start"], rb["chart_end"])
            if pts:
                bal_days = [(i, v) for i, (_, v) in enumerate(pts)]
                labels = [ds[5:] for ds, _ in pts]
                first_lbl = labels[0]
                base_bal = pts[0][1]
                if len(pts) <= 8:
                    x_step = 1
                else:
                    x_step = max(2, int(math.ceil(len(pts) / 7.0)))
        if bal_days:
            self.ledger_chart_sub.setText("%s ~ %s · 每日茗伊实际余额（单位：金）"
                                          % (labels[0], labels[-1]))
            self.ledger_chart_legend.setText(
                "%s %s&nbsp;&nbsp;最新 %s"
                % (first_lbl, ledger_gold_text(base_bal), ledger_gold_text(bal_days[-1][1])))
        else:
            self.ledger_chart_sub.setText("每日茗伊实际余额 · 单位：金")
            self.ledger_chart_legend.setText("")
        if not key:
            empty = "未读取到本地角色 · 请先打开游戏或检查客户端路径"
        else:
            empty = "%s暂无每日茗伊快照 · 每天打开时自动记录当日余额" % rname
        self.ledger_chart.set_days(bal_days, month=(y, m), empty_text=empty,
                                   labels=labels, x_step=x_step)
        self._ledger_render_days()

    def _ledger_render_days(self):
        lay = getattr(self, "ledger_days_lay", None)
        if lay is None or ledger_book is None:
            return
        # 记录当前滚动位置，避免删除/刷新重建列表时跳回或被焦点链拉到底部
        scroll = getattr(self, "ledger_scroll", None)
        sb = scroll.verticalScrollBar() if scroll is not None else None
        saved_y = int(sb.value()) if sb is not None else 0
        host = getattr(self, "ledger_days_host", None)
        fw = QApplication.focusWidget()
        if host is not None and fw is not None and (fw is host or host.isAncestorOf(fw)):
            fw.clearFocus()
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        rb = self._ledger_range_bounds()
        key = getattr(self, "ledger_role_key", "")
        role = self._ledger_role_meta(key)
        entries = self._ledger_merged_entries(key, rb) if key else []
        month_all = ledger_book.range_entries(entries, rb["start"], rb["end"])
        filt = getattr(self, "ledger_filter", "all")
        lb_cnt = getattr(self, "ledger_lb_count", None)
        if lb_cnt is not None:
            lb_cnt.setText("%d 笔" % len(month_all))
        if not key:
            empty = "未读取到本地角色，暂时不能记账"
        elif not entries:
            empty = "还没有记账 · 在右侧记一笔，这里会按天汇总"
        elif not month_all:
            empty = "%s还没有记录 · 在右侧记一笔" % rb["label"]
        else:
            empty = ""
        if empty:
            lb = QLabel(empty)
            lb.setObjectName("ledgerEmpty")
            lb.setAlignment(Qt.AlignCenter)
            lb.setMinimumHeight(120)
            lay.addWidget(lb)
            lay.addStretch(1)
            return
        by_day = {}
        for e in month_all:
            by_day.setdefault(str(e.get("date")), []).append(e)
        data_cur = (self._ledger_demo_data if getattr(self, "_ledger_demo", False)
                    else self.ledger_data) or {"v": 1, "books": {}}
        bals = ledger_book.snapshots_of(data_cur, key) if key else {}
        for date in sorted(by_day, reverse=True):
            day_all = by_day[date]
            shown_day = [e for e in day_all
                         if filt == "all" or str(e.get("kind")) == filt]
            if not shown_day:
                continue
            inc = sum(int(e.get("copper") or 0) for e in day_all if str(e.get("kind")) != "out")
            exp = sum(int(e.get("copper") or 0) for e in day_all if str(e.get("kind")) == "out")
            lay.addWidget(self._ledger_day_block(date, shown_day, inc, exp,
                                                 inc - exp, bals.get(date)))
        lay.addStretch(1)
        if sb is not None:
            sb.setValue(min(saved_y, sb.maximum()))
            QTimer.singleShot(
                0, lambda s=sb, y=saved_y: s.setValue(min(y, s.maximum())) if _h()._qt_alive(s) else None
            )

    def _ledger_day_block(self, date, shown_day, inc, exp, net, balance):
        pal = self._ledger_pal()
        box = QFrame()
        box.setObjectName("ledgerDay")
        box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        dv = QVBoxLayout(box)
        dv.setContentsMargins(0, 8, 0, 4)
        dv.setSpacing(2)
        dv.setSizeConstraint(QLayout.SetMinimumSize)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        try:
            dt = time.strptime(date, "%Y-%m-%d")
            d_txt = "%02d-%02d" % (dt.tm_mon, dt.tm_mday)
            wk = "周" + "一二三四五六日"[dt.tm_wday]
        except Exception:
            d_txt, wk = str(date)[5:], ""
        collapsed_set = getattr(self, "_ledger_collapsed_days", None)
        if not isinstance(collapsed_set, set):
            collapsed_set = set()
            self._ledger_collapsed_days = collapsed_set
        is_col = str(date) in collapsed_set
        btn_fold = QPushButton("▸" if is_col else "▾")
        btn_fold.setObjectName("miniBtn")
        btn_fold.setFocusPolicy(Qt.NoFocus)
        btn_fold.setCursor(Qt.PointingHandCursor)
        btn_fold.setFixedSize(20, 20)
        btn_fold.setStyleSheet(
            "min-width:20px;max-width:20px;height:18px;"
            "min-height:18px;max-height:18px;padding:0;font-size:11px;")
        btn_fold.setToolTip("展开当天明细" if is_col else "折叠当天明细")
        head.addWidget(btn_fold)
        lb_d = QLabel(d_txt)
        lb_d.setObjectName("ledgerDay")
        head.addWidget(lb_d)
        lb_w = QLabel(wk)
        lb_w.setObjectName("ledgerWeek")
        head.addWidget(lb_w)
        head.addStretch(1)
        net_col = pal["ok"] if net > 0 else (pal["err"] if net < 0 else pal["sub"])

        def _g(v):
            av = abs(int(v))
            g = av / 10000.0
            return ("{:,}".format(int(g)) if av % 10000 == 0
                    else "{:,.2f}".format(g))

        def _sgn(v):
            return ("+" if v > 0 else ("\u2212" if v < 0 else "")) + _g(v)

        for lbl_html, w_col in (
            ('收 <b style="color:%s">+%s 金</b>' % (pal["ok"], _g(inc)), 98),
            ('支 <b style="color:%s">%s 金</b>' % (pal["err"], (("\u2212" + _g(exp)) if exp else "0")), 86),
            ('净 <b style="color:%s">%s 金</b>' % (net_col, _sgn(net)), 98),
        ):
            lb_s = QLabel(lbl_html)
            lb_s.setObjectName("ledgerSum")
            lb_s.setTextFormat(Qt.RichText)
            lb_s.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lb_s.setFixedWidth(w_col)
            head.addWidget(lb_s)
        if balance is not None:
            lb_b = QLabel("余 " + ledger_balance_text(balance))
            lb_b.setObjectName("ledgerBal")
            head.addWidget(lb_b)
        dv.addLayout(head)
        rows_host = QWidget(box)
        rv = QVBoxLayout(rows_host)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(2)
        for e in shown_day:
            rv.addWidget(self._ledger_entry_row(e, pal))
        rows_host.setVisible(not is_col)
        dv.addWidget(rows_host)

        def _toggle_day(_=False, d=str(date), b=btn_fold, h=rows_host):
            cs = getattr(self, "_ledger_collapsed_days", None)
            if not isinstance(cs, set):
                cs = set()
                self._ledger_collapsed_days = cs
            if d in cs:
                cs.discard(d)
                h.setVisible(True)
                b.setText("▾")
                b.setToolTip("折叠当天明细")
            else:
                cs.add(d)
                h.setVisible(False)
                b.setText("▸")
                b.setToolTip("展开当天明细")

        btn_fold.clicked.connect(_toggle_day)
        return box

    def _ledger_entry_row(self, e, pal):
        is_comp = bool(e.get("comp"))
        is_sys = bool(e.get("system"))
        is_in = str(e.get("kind")) != "out"
        col = pal["ok"] if is_in else pal["err"]
        sys_col = "#6CA6DF" if _h().CUR_SKIN.get("key") == "noir" else "#3B6EA5"
        comp_col = pal["gold"]
        tag_col = comp_col if is_comp else (sys_col if is_sys else col)
        row = QFrame()
        row.setObjectName("ledgerRow")
        row.setFixedHeight(32)
        rh = QHBoxLayout(row)
        rh.setContentsMargins(6, 0, 4, 0)
        rh.setSpacing(8)
        is_mon = (not is_comp) and (not is_sys) and (
            str(e.get("src") or "") == "mon"
            or str(e.get("note") or "").startswith("购买：")
        )
        tag_txt = "自动补偿" if is_comp else (
            ("系统收入" if is_in else "系统支出") if is_sys else (
                ("监控收入" if is_in else "监控支出") if is_mon
                else ("手动收入" if is_in else "手动支出")
            )
        )
        tag = QLabel(tag_txt)
        tag.setFixedSize(58, 20)
        tag.setAlignment(Qt.AlignCenter)
        qc = QColor(tag_col)
        tag.setStyleSheet(
            "color:%s;background:rgba(%d,%d,%d,0.14);border-radius:6px;"
            "font-size:11px;font-weight:700;" % (tag_col, qc.red(), qc.green(), qc.blue()))
        rh.addWidget(tag)
        note_txt = str(e.get("note") or "（无备注）")
        if is_mon and not re.match(r"^\d{2}:\d{2}\s", note_txt):
            try:
                ets = float(e.get("ts") or 0.0)
                if ets > 0:
                    note_txt = "%s %s" % (time.strftime("%H:%M", time.localtime(ets)), note_txt)
            except Exception:
                pass
        note = QLabel(note_txt)
        note.setObjectName("ledgerNote")
        note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if e.get("tip"):
            note.setToolTip(str(e.get("tip")))
        rh.addWidget(note, 1)
        amt = QLabel(("+" if is_in else "\u2212")
                     + ledger_money_html(int(e.get("copper") or 0), icon_h=13))
        amt.setObjectName("ledgerAmt")
        amt.setTextFormat(Qt.RichText)
        amt.setStyleSheet("color:%s;" % col)
        amt.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        rh.addWidget(amt)
        if not is_comp:
            eid = str(e.get("id") or "")
            b_edit = QPushButton("✎")
            b_del = QPushButton("✕")
            for b in (b_edit, b_del):
                b.setObjectName("ledgerOp")
                b.setFocusPolicy(Qt.NoFocus)
                b.setCursor(Qt.PointingHandCursor)
                b.setFixedSize(22, 22)
                b.setStyleSheet("min-width:22px;max-width:22px;min-height:22px;max-height:22px;")
                rh.addWidget(b)
            if is_sys:
                b_edit.setToolTip("编辑系统记录备注")
                b_del.setToolTip("隐藏/删除这条系统记录（不改游戏文件，可在齿轮设置恢复）")
                b_edit.clicked.connect(lambda _=False, row_e=dict(e): self._ledger_edit_sys_entry(row_e))
                b_del.clicked.connect(lambda _=False, i=eid: self._ledger_delete_sys_entry(i))
            else:
                b_edit.setToolTip("编辑这一笔")
                b_del.setToolTip("删除这一笔")
                b_edit.clicked.connect(lambda _=False, i=eid: self._ledger_edit_entry(i))
                b_del.clicked.connect(lambda _=False, i=eid: self._ledger_delete_entry(i))
        else:
            auto_lb = QLabel("补偿")
            auto_lb.setFixedSize(52, 20)
            auto_lb.setAlignment(Qt.AlignCenter)
            auto_lb.setStyleSheet("color:%s;font-size:11px;" % pal["sub"])
            rh.addWidget(auto_lb)
        return row

    def _ledger_parse_amount(self):
        def _int(ed):
            try:
                return max(0, int(str(ed.text() or "0").strip() or 0))
            except (TypeError, ValueError):
                return 0
        return (_int(self.ledger_ed_gold) * 10000
                + _int(self.ledger_ed_silver) * 100
                + _int(self.ledger_ed_copper))

    def _ledger_clear_form(self, keep_date=True):
        if not keep_date and getattr(self, "ledger_ed_date", None) is not None:
            self.ledger_ed_date.setText(time.strftime("%Y-%m-%d"))
        for nm in ("ledger_ed_gold", "ledger_ed_silver", "ledger_ed_copper", "ledger_ed_note"):
            ed = getattr(self, nm, None)
            if ed is not None:
                ed.setText("")

    def _ledger_set_form_locked(self, locked):
        """系统记录编辑时锁定日期/时间/类型/金额，仅允许修改备注。"""
        en = not bool(locked)
        for nm in ("ledger_ed_date", "ledger_ed_time", "ledger_btn_in", "ledger_btn_out",
                   "ledger_ed_gold", "ledger_ed_silver", "ledger_ed_copper"):
            w = getattr(self, nm, None)
            if w is not None:
                w.setEnabled(en)

    def _ledger_new_entry(self):
        self.ledger_edit_id = ""
        self.ledger_edit_sys_id = ""
        self._ledger_set_form_locked(False)
        if getattr(self, "ledger_entry_title", None) is not None:
            self.ledger_entry_title.setText("记一笔")
        if getattr(self, "ledger_btn_save", None) is not None:
            self.ledger_btn_save.setText("保存这一笔")
        if getattr(self, "ledger_ed_date", None) is not None:
            self.ledger_ed_date.setText(time.strftime("%Y-%m-%d"))
        if getattr(self, "ledger_ed_time", None) is not None:
            self.ledger_ed_time.setText(time.strftime("%H:%M"))
        if getattr(self, "ledger_btn_in", None) is not None:
            self.ledger_btn_in.setChecked(True)
        self._ledger_clear_form(keep_date=True)
        if getattr(self, "ledger_ed_gold", None) is not None:
            self.ledger_ed_gold.setFocus()
        dlg = getattr(self, "ledger_entry_dlg", None)
        if dlg is not None:
            dlg.setWindowTitle("记一笔")
            dlg.exec()

    def _ledger_cancel_edit(self, silent=False):
        self.ledger_edit_id = ""
        self.ledger_edit_sys_id = ""
        self._ledger_set_form_locked(False)
        if getattr(self, "ledger_entry_title", None) is not None:
            self.ledger_entry_title.setText("记一笔")
            self.ledger_btn_save.setText("保存这一笔")
        if getattr(self, "ledger_ed_date", None) is not None:
            self._ledger_clear_form(keep_date=False)
            self.ledger_btn_in.setChecked(True)
        dlg = getattr(self, "ledger_entry_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.reject()
        if not silent:
            self._ledger_set_state("已取消")

    def _ledger_save_entry(self):
        if ledger_book is None or not getattr(self, "ledger_ready", False):
            return
        key = getattr(self, "ledger_role_key", "")
        if not key:
            self._ledger_set_state("请先选择角色（未读取到本地角色）")
            return
        edit_sys_id = getattr(self, "ledger_edit_sys_id", "")
        if edit_sys_id:
            note = str(self.ledger_ed_note.text() or "").strip()
            role = self._ledger_role_meta(key) or {}
            demo = bool(getattr(self, "_ledger_demo", False))
            data = self._ledger_demo_data if demo else self.ledger_data
            if not isinstance(data, dict):
                data = {"v": 1, "books": {}}
                if demo:
                    self._ledger_demo_data = data
                else:
                    self.ledger_data = data
            ledger_book.set_sys_note(
                data, key, edit_sys_id, note,
                name=role.get("name", ""), server=role.get("server", ""))
            self.ledger_edit_sys_id = ""
            self._ledger_set_form_locked(False)
            if not demo and not getattr(self, "no_save", False):
                ledger_book.save_book(data)
                try:
                    self._sync_schedule_push()
                except Exception:
                    pass
            dlg = getattr(self, "ledger_entry_dlg", None)
            if dlg is not None and dlg.isVisible():
                dlg.accept()
            self._ledger_sys_cache = {}
            self._ledger_refresh_all()
            self._ledger_set_state("已更新系统记录备注")
            return
        date = str(self.ledger_ed_date.text() or "").strip()
        pd = ledger_book.parse_date(date)
        if pd is None:
            self._ledger_set_state("日期格式不对，请填 YYYY-MM-DD")
            return
        tm_s = str(getattr(self, "ledger_ed_time", None).text() or "").strip() if getattr(self, "ledger_ed_time", None) is not None else ""
        hh_m, mm_m = time.localtime().tm_hour, time.localtime().tm_min
        if tm_s:
            parts = tm_s.replace("：", ":").split(":")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                h0, m0 = int(parts[0]), int(parts[1])
                if 0 <= h0 <= 23 and 0 <= m0 <= 59:
                    hh_m, mm_m = h0, m0
        ts_val = float(time.mktime((pd[0], pd[1], pd[2], hh_m, mm_m, 0, 0, 0, -1)))
        copper = self._ledger_parse_amount()
        if copper <= 0:
            self._ledger_set_state("请填写金额（金/银/铜至少填一个）")
            return
        kind = "out" if self.ledger_btn_out.isChecked() else "in"
        note = str(self.ledger_ed_note.text() or "").strip()
        role = self._ledger_role_meta(key) or {}
        demo = bool(getattr(self, "_ledger_demo", False))
        data = self._ledger_demo_data if demo else self.ledger_data
        if not isinstance(data, dict):
            data = {"v": 1, "books": {}}
            if demo:
                self._ledger_demo_data = data
            else:
                self.ledger_data = data
        edit_id = getattr(self, "ledger_edit_id", "")
        if edit_id:
            ok = ledger_book.update_entry(data, key, edit_id, date=date,
                                          kind=kind, copper=copper, note=note, ts=ts_val)
            if not ok:
                self._ledger_set_state("没找到要修改的记录")
                return
            self.ledger_edit_id = ""
            msg = "已保存修改"
        else:
            entry = ledger_book.add_entry(data, key, date, kind, copper, note=note, ts=ts_val,
                                          name=role.get("name", ""),
                                          server=role.get("server", ""))
            if entry is None:
                self._ledger_set_state("保存失败，请检查输入")
                return
            self._ledger_clear_form(keep_date=True)
            msg = "已记一笔：%s%s" % ("+" if kind == "in" else "\u2212",
                                      ledger_gold_text(copper))
        dlg = getattr(self, "ledger_entry_dlg", None)
        if dlg is not None and dlg.isVisible():
            dlg.accept()
        if not demo and not getattr(self, "no_save", False):
            ledger_book.save_book(data)
            try:
                self._sync_schedule_push()   # 账本改动后防抖自动同步到云端
            except Exception:
                pass
        try:
            y, m, _d = ledger_book.parse_date(date)
            self.ledger_ym = (y, m)
        except Exception:
            pass
        self._ledger_refresh()
        self._ledger_set_state(msg)

    def _ledger_edit_sys_entry(self, e):
        """编辑系统记录：锁定日期/时间/类型/金额，只允许修改备注。"""
        if ledger_book is None or not isinstance(e, dict):
            return
        self.ledger_edit_id = ""
        self.ledger_edit_sys_id = str(e.get("id") or "")
        self.ledger_ed_date.setText(str(e.get("date") or ""))
        if getattr(self, "ledger_ed_time", None) is not None:
            try:
                ets = float(e.get("ts") or 0)
                self.ledger_ed_time.setText(
                    time.strftime("%H:%M", time.localtime(ets)) if ets > 0 else "")
            except Exception:
                self.ledger_ed_time.setText("")
        if str(e.get("kind")) == "out":
            self.ledger_btn_out.setChecked(True)
        else:
            self.ledger_btn_in.setChecked(True)
        b, g, s, c = ledger_book.split_copper(int(e.get("copper") or 0))
        total_g = b * 10000 + g
        self.ledger_ed_gold.setText(str(total_g) if total_g else "")
        self.ledger_ed_silver.setText(str(s) if s else "")
        self.ledger_ed_copper.setText(str(c) if c else "")
        self.ledger_ed_note.setText(str(e.get("note") or ""))
        self.ledger_entry_title.setText("编辑系统记录备注")
        self.ledger_btn_save.setText("保存备注")
        self.ledger_btn_cancel.setVisible(True)
        self._ledger_set_form_locked(True)
        self.ledger_ed_note.setFocus()
        self.ledger_ed_note.selectAll()
        dlg = getattr(self, "ledger_entry_dlg", None)
        if dlg is not None:
            dlg.setWindowTitle("编辑系统记录备注")
            dlg.exec()

    def _ledger_delete_sys_entry(self, sys_id):
        """隐藏/删除单条系统记录（不改游戏原文件，可在齿轮设置恢复）。"""
        if ledger_book is None:
            return
        key = getattr(self, "ledger_role_key", "")
        if not key:
            return
        role = self._ledger_role_meta(key) or {}
        demo = bool(getattr(self, "_ledger_demo", False))
        data = (self._ledger_demo_data if demo else self.ledger_data) or {"v": 1, "books": {}}
        ledger_book.hide_sys_entries(
            data, key, [sys_id],
            name=role.get("name", ""), server=role.get("server", ""))
        if not demo and not getattr(self, "no_save", False):
            ledger_book.save_book(data)
            try:
                self._sync_schedule_push()
            except Exception:
                pass
        self._ledger_sys_cache = {}
        self._ledger_refresh_all()
        self._ledger_set_state("已隐藏该条系统记录（可在齿轮设置中恢复）")

    def _ledger_edit_entry(self, entry_id):
        if ledger_book is None:
            return
        self.ledger_edit_sys_id = ""
        self._ledger_set_form_locked(False)
        key = getattr(self, "ledger_role_key", "")
        data = (self._ledger_demo_data if getattr(self, "_ledger_demo", False)
                else self.ledger_data) or {"v": 1, "books": {}}
        for e in ledger_book.entries_of(data, key):
            if str(e.get("id")) != str(entry_id):
                continue
            self.ledger_edit_id = str(entry_id)
            self.ledger_ed_date.setText(str(e.get("date") or ""))
            if getattr(self, "ledger_ed_time", None) is not None:
                try:
                    ets = float(e.get("ts") or 0)
                    self.ledger_ed_time.setText(
                        time.strftime("%H:%M", time.localtime(ets)) if ets > 0 else time.strftime("%H:%M"))
                except Exception:
                    self.ledger_ed_time.setText(time.strftime("%H:%M"))
            if str(e.get("kind")) == "out":
                self.ledger_btn_out.setChecked(True)
            else:
                self.ledger_btn_in.setChecked(True)
            b, g, s, c = ledger_book.split_copper(int(e.get("copper") or 0))
            total_g = b * 10000 + g
            self.ledger_ed_gold.setText(str(total_g) if total_g else "")
            self.ledger_ed_silver.setText(str(s) if s else "")
            self.ledger_ed_copper.setText(str(c) if c else "")
            self.ledger_ed_note.setText(str(e.get("note") or ""))
            self.ledger_entry_title.setText("编辑记录")
            self.ledger_btn_save.setText("保存修改")
            self.ledger_btn_cancel.setVisible(True)
            dlg = getattr(self, "ledger_entry_dlg", None)
            if dlg is not None:
                dlg.setWindowTitle("编辑记录")
                dlg.exec()
            return
        self._ledger_set_state("没找到这条记录")

    def _ledger_delete_entry(self, entry_id):
        if ledger_book is None:
            return
        key = getattr(self, "ledger_role_key", "")
        demo = bool(getattr(self, "_ledger_demo", False))
        data = (self._ledger_demo_data if demo else self.ledger_data) or {"v": 1, "books": {}}
        target = None
        for e in ledger_book.entries_of(data, key):
            if str(e.get("id")) == str(entry_id):
                target = e
                break
        if target is None:
            return
        is_in = str(target.get("kind")) != "out"
        lines = [
            "%s · %s %s%s" % (target.get("date"),
                              "收入" if is_in else "支出",
                              "+" if is_in else "\u2212",
                              ledger_gold_text(int(target.get("copper") or 0))),
            str(target.get("note") or "（无备注）"),
        ]
        dlg = _h().ConfirmDialog(self, "删除这笔记录", lines, ok_text="删除", accent=_h().C_ERR)
        if dlg.exec() != QDialog.Accepted:
            return
        entry_backup = dict(target)
        if ledger_book.delete_entry(data, key, entry_id):
            if not demo and not getattr(self, "no_save", False):
                ledger_book.save_book(data)
                try:
                    self._sync_schedule_push()   # 账本改动后防抖自动同步到云端
                except Exception:
                    pass
            if str(getattr(self, "ledger_edit_id", "")) == str(entry_id):
                self._ledger_cancel_edit(silent=True)
            self._ledger_refresh()
            self._ledger_set_state("已删除这笔记录")
            self._del_toast_last = (key, entry_backup)
            self._buy_toast_last = None
            toast = getattr(self, "ledger_buy_toast", None)
            lb = getattr(self, "ledger_buy_toast_lb", None)
            if toast is not None and lb is not None:
                lb.setText("已删除：%s %s%s  %s" % (
                    target.get("date") or "",
                    "+" if is_in else "\u2212",
                    ledger_gold_text(int(target.get("copper") or 0)),
                    str(target.get("note") or "").strip()[:18]))
                toast.setVisible(True)
                tm = getattr(self, "_buy_toast_timer", None)
                if tm is not None:
                    tm.start(10000)

    def _ledger_demo_load(self):
        """--shot --page ledger --demo：假角色 + 12 月 18 天账本，只用于截图预览。"""
        if ledger_book is None:
            return
        role_key = "demo-role-1"
        data = {"v": 1, "books": {role_key: {"name": "萤惑守心", "server": "破阵子",
                                             "entries": []}}}
        plan = [
            ("2026-12-01", "in", 1200, "日常任务与赏金"),
            ("2026-12-02", "out", 800, "购买精炼材料"),
            ("2026-12-03", "in", 3500, "出售五彩石"),
            ("2026-12-04", "out", 1500, "修理装备"),
            ("2026-12-05", "in", 900, "帮会任务奖励"),
            ("2026-12-06", "out", 2200, "拍材料"),
            ("2026-12-08", "in", 1800, "代练结算"),
            ("2026-12-09", "out", 600, "小吃小药"),
            ("2026-12-10", "in", 2600, "团队副本工资"),
            ("2026-12-11", "out", 1200, "购买附魔"),
            ("2026-12-12", "in", 400, "出售材料"),
            ("2026-12-13", "out", 300, "修理装备"),
            ("2026-12-14", "in", 1500, "任务与日常"),
            ("2026-12-15", "out", 2170, "小药 · 宴席材料"),
            ("2026-12-16", "in", 4500, "代练工资结算"),
            ("2026-12-17", "in", 1860, "25 人英雄洛阳之战 · 工资"),
            ("2026-12-17", "out", 1200, "拍装备 · 逐尘裤·尊"),
            ("2026-12-18", "in", 3200, "卖出六级五彩石 · 2 组"),
            ("2026-12-18", "out", 450, "修装备"),
            # 11 月几笔：让「本赛季」视图有更长的曲线（不影响 12 月统计）
            ("2026-11-05", "in", 2200, "团队副本工资"),
            ("2026-11-18", "out", 1800, "拍材料"),
            ("2026-11-27", "in", 900, "出售材料"),
        ]
        t0 = 1797000000.0
        for i, (d, k, g, note) in enumerate(plan):
            ledger_book.add_entry(data, role_key, d, k, g * 10000, note=note,
                                  ts=t0 + i * 60)
        self._ledger_demo = True
        self._ledger_demo_data = data
        self._ledger_demo_roles = [{"key": role_key, "name": "萤惑守心",
                                    "server": "破阵子", "total": 44754 * 10000,
                                    "time": 1795709020.0}]
        self.ledger_role_key = role_key
        self.ledger_ym = (2026, 12)
        self.ledger_range = "month"
        b = (getattr(self, "ledger_range_btns", {}) or {}).get("month")
        if b is not None:
            b.setChecked(True)
        self._ledger_refresh()
