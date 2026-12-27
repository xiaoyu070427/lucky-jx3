# -*- coding: utf-8 -*-
"""独立浮窗与外壳控件（AnswerHUD / HwTaskbarBar / BootSplash，拆分自 jx3_keymover.py）。"""
import base64
import ctypes
import math
import random
import re
import time

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QTimer, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QGuiApplication, QImage,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

try:
    import hwmon
except Exception:
    hwmon = None

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/Win32 工具。"""
    global _HOST
    _HOST = mod


def _h():
    return _HOST


class AnswerHUD(QWidget):
    """置顶小浮窗：把答案直接盖在游戏画面上，不用切窗口"""

    WIDTH = 500

    def __init__(self, main):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.main = main
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("科举答案")
        self.setFixedWidth(self.WIDTH)
        self.setFixedHeight(116)
        self._drag = None
        self._fade = None
        self._sticky = False

        # 字号用 QFont 显式设，QSS 只负责颜色——否则字体度量算不准，文字会被裁
        f_cap = QFont(self.font())
        f_cap.setPixelSize(11)
        f_cap.setBold(True)
        f_src = QFont(self.font())
        f_src.setPixelSize(10)
        f_q = QFont(self.font())
        f_q.setPixelSize(12)

        self.dot = QLabel("●", self)
        self.dot.setFont(f_cap)
        self.dot.setStyleSheet("color:#6BEBC0;background:transparent;")

        self.lb_cap = QLabel("科举答案", self)
        self.lb_cap.setFont(f_cap)
        self.lb_cap.setStyleSheet("color:#8FA3BC;background:transparent;letter-spacing:1px;")

        self.lb_src = QLabel("", self)
        self.lb_src.setFont(f_src)
        self.lb_src.setStyleSheet("color:#5D6B80;background:transparent;")

        self.btn_close = QPushButton("×", self)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setStyleSheet(
            "QPushButton{color:#7C8AA0;border:none;background:transparent;font-size:15px;}"
            "QPushButton:hover{color:#E6EDF7;}")
        self.btn_close.clicked.connect(self.hide_now)

        self.lb_q = QLabel("", self)
        self.lb_q.setFont(f_q)
        self.lb_q.setStyleSheet("color:#97A5BA;background:transparent;")

        self.lb_a = QLabel("", self)
        self.lb_a.setWordWrap(True)
        self.lb_a.setStyleSheet("color:#6BEBC0;background:transparent;")
        self.lb_a.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._auto_hide)

    # ── 绘制 ────────────────────────────────────────
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, QColor(8, 14, 25, 240))
        p.setPen(QPen(QColor(107, 235, 192, 70), 1.2))
        p.drawPath(path)

        # 顶边一道青光，跟主窗口一致
        g = QLinearGradient(r.left(), r.top(), r.right(), r.top())
        g.setColorAt(0.0, QColor(107, 235, 192, 0))
        g.setColorAt(0.5, QColor(107, 235, 192, 130))
        g.setColorAt(1.0, QColor(107, 235, 192, 0))
        p.setPen(QPen(QBrush(g), 1.6))
        p.drawLine(QPointF(r.left() + 14, r.top() + 0.9),
                   QPointF(r.right() - 14, r.top() + 0.9))

        # 左下角一点氛围光
        glow = QRadialGradient(QPointF(r.left() + 46, r.bottom() - 10), 70)
        glow.setColorAt(0.0, QColor(107, 235, 192, 26))
        glow.setColorAt(1.0, QColor(107, 235, 192, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawRoundedRect(QRectF(r.left() + 1, r.bottom() - 62, 120, 61), 12, 12)
        p.end()

    # ── 布局 ────────────────────────────────────────
    def _answer_font(self, text):
        """答案越长字号越小，保证两行内放得下"""
        n = len(text)
        size = 23 if n <= 16 else (19 if n <= 28 else 16)
        f = QFont(self.font())
        f.setPixelSize(size)
        f.setBold(True)
        return f

    def _relayout(self):
        cw = self.WIDTH - 40
        fa = self.lb_a.fontMetrics()
        fq = self.lb_q.fontMetrics()
        qh = fq.height()
        ah = max(fa.lineSpacing(),
                 fa.boundingRect(0, 0, cw, 100000, Qt.TextWordWrap,
                                 self.lb_a.text()).height())
        top = 12
        qy = top + 18
        ay = qy + qh + 4
        h = ay + ah + 13
        self.setFixedHeight(max(88, h))
        self.dot.setGeometry(20, top + 3, 12, 15)
        self.lb_cap.setGeometry(31, top, 66, 18)
        self.lb_src.setGeometry(99, top + 2, self.WIDTH - 99 - 46, 15)
        self.btn_close.setGeometry(self.WIDTH - 34, top - 1, 20, 20)
        self.lb_q.setGeometry(20, qy, cw, qh)
        self.lb_a.setGeometry(20, ay, cw, ah)

    def show_answer(self, question, answers, source="", missing=False, pick=""):
        q = re.sub(r"\s{2,}", " ", question or "").strip() or "（未识别到题目）"
        self.lb_q.setText(self.lb_q.fontMetrics().elidedText(
            q, Qt.ElideRight, self.WIDTH - 44))
        if missing:
            text = "没查到这题 · 先看框有没有偏"
            f = QFont(self.font())
            f.setPixelSize(17)
            f.setBold(True)
            self.lb_a.setFont(f)
            self.lb_a.setStyleSheet("color:#F0A93B;background:transparent;")
            self.lb_a.setText(text)
        else:
            alts = [a for a in (answers or []) if a]
            if not alts:
                return
            text = alts[0]
            self.lb_a.setFont(self._answer_font(text))
            self.lb_a.setStyleSheet("color:#6BEBC0;background:transparent;")
            self.lb_a.setText(text)
        # 「第 3 个选项 / 顺序点 8」用橙色钉在来源右边，答题时不用自己数
        src_txt = source or ""
        if pick:
            src_txt = ((src_txt + " · ") if src_txt else "") + \
                f'<span style="color:#F0A93B;font-weight:700;">{pick}</span>'
        self.lb_src.setText(src_txt)
        self._relayout()
        self._popup()

    def _popup(self):
        # 已经在显示就只把透明度顶回去，不重新定位
        if self.isVisible() and self.windowOpacity() > 0.5:
            self.setWindowOpacity(1.0)
            self._restart_timer()
            return
        pos = self.main.cfg.get("hud_pos")
        if isinstance(pos, list) and len(pos) == 2:
            self.move(int(pos[0]), int(pos[1]))
            self._keep_on_screen()
        else:
            scr = QGuiApplication.primaryScreen()
            if scr:
                g = scr.availableGeometry()
                self.move(g.right() - self.width() - 26,
                          g.top() + int(g.height() * 0.26))
        self.setWindowOpacity(1.0)
        self.show()
        self.raise_()
        self._restart_timer()

    def _restart_timer(self):
        if self._sticky:
            self.timer.stop()
            return
        self.timer.start(22000)

    def _auto_hide(self):
        if not self.isVisible():
            return
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(260)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.InQuad)
        self._fade.finished.connect(self.hide)
        self._fade.start()

    def hide_now(self):
        self.timer.stop()
        self.hide()

    def _keep_on_screen(self):
        scr = (QGuiApplication.screenAt(self.frameGeometry().center())
               or QGuiApplication.primaryScreen())
        if scr is None:
            return
        g = scr.availableGeometry()
        x = min(max(self.x(), g.left()), g.right() - self.width())
        y = min(max(self.y(), g.top()), g.bottom() - self.height())
        self.move(x, y)

    def enterEvent(self, e):
        self.timer.stop()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._restart_timer()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.main.cfg["hud_pos"] = [self.x(), self.y()]
            self.main._save_cfg()

    def mouseDoubleClickEvent(self, e):
        self.hide_now()



class HwTaskbarBar(QWidget):
    """任务栏上那块：一行四组，透明底，鼠标穿透（不挡点任务栏）

    数值全部落在**定宽槽位**里：8% 变 16% 只在自己的槽里往右多占一点，
    后面的组一个像素都不动，整条宽度也从不改变。原来是按当前文字现算宽度、
    再 resize 整条，一位数变两位数时整条就往前挪一格，看着一直抖。
    """

    H = 20
    FOLLOW_MS = 800
    # 2026-12-04「切前后台闪一下」：原生 IsWindowVisible 在切前后台/截图那一帧
    # 会把挂进 explorer 的子窗口短暂标成不可见（单帧瞬态）。旧代码一帧就
    # show + force 重定位，条被藏一帧又强行拉回，看着就是闪一下。
    # 改成连续 N 帧都不可见才判定「真消失」再抢救，并加冷却避免反复抢。
    # FOLLOW_MS=800ms，3 帧约 2.4s，远大于切前后台的瞬态，不会误伤。
    TB_RESCUE_FRAMES = 3
    TB_RESCUE_COOLDOWN = 3.0
    # 2026-12-01 用户给了两张 4K 任务栏截图（iGame vs 我们），要求字体/尺寸一比一
    # 还原。实测同内容 iGame 那条约 208 物理 px 宽、我们 264（宽了约 27%），
    # 且我们字更大更粗、组间距更松。按截图收紧：字号降一档、槽余量/标签缝/组间距
    # 各减 1~2px、条高 22→20。iGame 的疏密仍是「组内紧、组间留白」。
    SEPS = 6                             # 组间留白（比组内大，才看得出分组）
    LOGO = 14                            # 左侧软件图标（水墨漩涡，透明底锐化版）
    LOGO_GAP = 2
    PAD_L = 2                            # 整条左内边距
    PAD_R = 3                            # 整条右内边距
    SLOT_PAD = 2                         # 数值槽余量（绘制时再吃掉 1px，见 paintEvent）
    LAB_PAD = 2                          # 标签与数值之间的缝
    LBL = ("处理器:", "显卡:", "内存:", "网速:")
    # 槽宽参考串：按「这个位置可能出现的最宽值」量一次，之后不再重算
    REFS = (("0.00GHz", "100°C", "100%"),
            ("0000MHz", "100°C", "100%"),
            ("000.0GB", "100%"),
            ("↓000KB", "↑000KB"))

    def _font_px(self):
        """逻辑字号 = 125PPI 基准字号 × 屏幕 PPI 缩放 ÷ dpr。

        旧写法只按 dpr 反算「固定物理 13px」：1080p 屏看着正好，
        27 寸 4K（约 163PPI）上同样 11~14 物理 px 就小了一圈。
        现在按 EDID 报出的物理 PPI 缩放，并用 hw_tb_scale 留手动覆盖。
        """
        try:
            dpr = float(QGuiApplication.primaryScreen().devicePixelRatio())
        except Exception:                    # noqa: BLE001
            dpr = 1.0
        if dpr <= 0:
            dpr = 1.0
        # 基准 13.5（原 11 偏小），下限 10：4K175% 下物理约 17~18px，
        # 和任务栏其它文字一个量级，不再显得小一圈。
        return max(10, min(28, int(round(13.5 * self.scale / dpr))))

    def __init__(self, parent=None):
        # 用 Window 而不是 Tool：Tool 窗口在主窗最小化/失焦时会被系统一并藏掉，
        # 用户遇到的「任务栏条自己消失」就是它。
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
                         | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # 这是 Qt.Window，会占用一个任务栏按钮；不给它窗口图标时 Windows 会显示
        # 通用「窗口」图标，用户看着就像软件图标没了。
        self.setWindowIcon(_h().app_icon())
        self.snap = {}
        self.items = [True, True, True, True]
        self._enabled = False                # stop() 后遗留的 follow 不许再把它 show 回来
        self._follow_gen = 0                 # 每次 start/stop 递增，作废上一轮的延迟 follow
        # A 方案：挂进 explorer 任务栏后的状态。_tb_hwnd 是当前的 Shell_TrayWnd，
        # explorer 重启会换新句柄，follow 里发现变了就重新 SetParent。
        self._tb_hwnd = None
        # Win11 的任务栏是 Composition 容器，跨进程 SetParent 经常被系统拒绝。
        # 挂不进去就退回置顶跟随：用屏幕绝对坐标定位，别把相对坐标当绝对坐标用。
        self._attached = False
        self._last_rel = None                # 上次设过的坐标，没变就不动窗口
        # 2026-12-04 抢救防抖：连续多少帧原生不可见 + 上次抢救时间戳（monotonic）。
        # 只有连续 TB_RESCUE_FRAMES 帧不可见且过了冷却，才执行 show + 重定位。
        self._tb_invis_streak = 0
        self._tb_rescue_at = 0.0
        # 尺寸按屏幕物理 PPI 自适应；config.json 的 hw_tb_scale 可手动覆盖
        # （0.5~3.0，1.0 = 96PPI 基准）。改完要重启软件才生效。
        try:
            override = float(parent.cfg.get("hw_tb_scale") or 0) if parent is not None else 0
        except Exception:                    # noqa: BLE001
            override = 0
        self.scale = override if 0.5 <= override <= 3.0 else _h()._taskbar_display_scale()
        self.H = max(16, int(round(20 * self.scale)))
        self.SEPS = max(3, int(round(6 * self.scale)))
        self.LOGO = max(10, int(round(14 * self.scale)))
        self.LOGO_GAP = max(1, int(round(2 * self.scale)))
        self.PAD_L = max(1, int(round(2 * self.scale)))
        self.PAD_R = max(1, int(round(3 * self.scale)))
        self.SLOT_PAD = max(1, int(round(2 * self.scale)))
        self.LAB_PAD = max(1, int(round(2 * self.scale)))
        self.light = _h()._taskbar_is_light()
        f = QFont("Microsoft YaHei UI")
        f.setPixelSize(self._font_px())
        f.setBold(False)                     # 对齐 iGame 的细字，别被全局 QSS 加粗
        f.setWeight(QFont.Normal)
        # 量宽和画字必须用同一份字体：widget 的 font 会被全局 QSS 改掉，
        # 那会「量的是 10px、画的是 13px」，每个槽位的最后半个字被裁掉。
        self._dfont = QFont(f)
        self.setFont(f)
        self._lab_w, self._slots, self._xs, self._w = self._calc_geom()
        self.resize(self._w, self.H)
        self._timer = QTimer(self)
        self._timer.setInterval(self.FOLLOW_MS)
        self._timer.timeout.connect(self.follow)

    def _calc_geom(self):
        """字号定了就定死的排版：标签列宽 + 每格槽宽 + 每组起点 + 整条宽度"""
        fm = QFontMetrics(self._dfont)
        # 槽位留 SLOT_PAD 而不是贴着算：雅黑数字不等宽，"4.49GHz" 比 "0.00GHz"
        # 略宽，贴着算会把最后一位裁掉半个字。
        lab = max(fm.horizontalAdvance(k) for k in self.LBL) + self.LAB_PAD
        slots = []
        xs = [None] * len(self.REFS)
        # 起点让出左侧 logo
        x = float(self.PAD_L + self.LOGO + self.LOGO_GAP)
        shown = False
        for i, refs in enumerate(self.REFS):
            sl = ([fm.horizontalAdvance(r) + self.SLOT_PAD for r in refs]
                  if self.items[i] else [])
            slots.append(sl)
            if sl:
                xs[i] = x
                x += lab + sum(sl) + self.SEPS
                shown = True
        return lab, slots, xs, (int(x - self.SEPS + self.PAD_R) if shown else 0)

    def set_items(self, items):
        """勾掉哪一组，任务栏上就不显示哪一组（只在这时重排一次，平时不动）"""
        items = ([bool(x) for x in items] + [True] * 4)[:4]
        if items == self.items:
            return
        self.items = items
        self._lab_w, self._slots, self._xs, self._w = self._calc_geom()
        if not self._w:
            self.hide()
            return
        self.resize(self._w, self.H)
        self.follow(force=True)
        self.update()

    # ── 文案 ──
    def _rows(self):
        """[(数值, 数值, ...)] —— 每组的格子数和 REFS 一一对应，缺的用空串占位"""
        s = self.snap or {}
        t = s.get("cpu_temp")
        cpu = (hwmon.fmt_ghz(s.get("cpu_mhz")) if s.get("cpu_mhz") else "--",
               "%d°C" % t if t is not None else "--",
               "%d%%" % s["cpu_usage"] if s.get("cpu_usage") is not None else "--")
        if s.get("gpu_ok"):
            gpu = ("%dMHz" % s["gpu_clock"] if s.get("gpu_clock") else "--",
                   "%d°C" % s["gpu_temp"] if s.get("gpu_temp") is not None else "--",
                   "%d%%" % s["gpu_util"] if s.get("gpu_util") is not None else "--")
        else:
            gpu = ("--", "", "")
        mem = (hwmon.fmt_gb(s.get("mem_used")),
               "%d%%" % (s.get("mem_percent") or 0))
        net = ("↓" + hwmon.fmt_speed(s.get("net_down")),
               "↑" + hwmon.fmt_speed(s.get("net_up")))
        return (cpu, gpu, mem, net)

    def _want_width(self):
        return self._w

    def set_data(self, snap):
        # 2026-12-08「首次打开监控不刷新，关掉再开才刷新」的根因：
        # 任务栏条跨进程挂进 explorer（或置顶跟随）后，Qt 的 update() 只把
        # 控件标脏，WM_PAINT 常被 explorer 的重排吞掉 —— 数据已经写进 snap，
        # 画面却停在 start() 首帧的 "--/0KB"。关掉再开时 toggle 在 start()
        # 之前先 set_data(hw_last)，首帧就带数据，所以看着像「重开就好了」。
        # 首帧数据到达时做一次 hide/show + 强制定位，让 Qt 重新走完整绘制，
        # 画面直接带数；只做这一次，后续每秒的采样仍走 update()，不会闪。
        first = not self.snap
        self.snap = snap or {}
        if first and self.snap and getattr(self, "_enabled", False):
            self.hide()
            self.show()
            self.follow(force=True)
            self.repaint()
        else:
            self.update()
            try:
                hwnd = int(self.winId())
                if hwnd:
                    _h()._u32_tb.InvalidateRect(hwnd, None, False)
            except Exception:
                pass

    # ── 跟任务栏 ──
    def _rects(self):
        """返回 (任务栏矩形, 托盘矩形)，**都是物理像素**。

        A 方案下定位走 Win32 SetWindowPos（子窗口坐标是父窗口的物理像素），
        不再喂给 Qt 的 setGeometry，所以这里不再除以 dpr。
        """
        tb = _h()._u32_tb.FindWindowW("Shell_TrayWnd", None)
        if not tb:
            return None
        tray = _h()._u32_tb.FindWindowExW(tb, None, "TrayNotifyWnd", None)
        if not tray or not _h()._u32_tb.IsWindowVisible(tb):
            return None
        out = []
        for h in (tb, tray):
            r = _h()._TRECT()
            if not _h()._u32_tb.GetWindowRect(h, ctypes.byref(r)):
                return None
            out.append((r.left, r.top, r.right, r.bottom))
        return out

    def _attach(self, tb):
        """把本窗口挂成 Shell_TrayWnd 的子窗口。

        挂上后：跟着任务栏一起移动/最小化/显隐，Z 序由 explorer 管，
        不再需要每周期抢 HWND_TOPMOST —— 截图和切前后台的闪烁从这里消失。
        """
        hwnd = ctypes.c_void_p(int(self.winId()))
        try:
            # explorer 重启会连子窗口一起销毁；Qt 侧还留着对象，句柄却已失效。
            # 发现失效就重建原生窗口再挂，否则 SetWindowPos 全打在死句柄上。
            if not _h()._u32_tb.IsWindow(hwnd):
                self.createWinId()
                hwnd = ctypes.c_void_p(int(self.winId()))
            # 无条件 show：跨进程挂到 explorer 后，explorer 的重排会把子窗口藏掉，
            # 而 Qt 的 isVisible() 仍报 True —— 用 isVisible 判断会漏掉这种「假可见」，
            # 重新打开时条就不出来了。show() 幂等，已经可见时是空操作。
            self.show()
            _h()._u32_tb.SetParent(hwnd, ctypes.c_void_p(tb))
            # SetParent 的返回值是「原父窗口」，不是成功标志；跨进程挂到 explorer
            # 被拒时它照样返回一个句柄，必须回读 GetParent 才能确认真的挂上了。
            try:
                self._attached = (int(_h()._u32_tb.GetParent(hwnd) or 0) == int(tb or 0))
            except Exception:                # noqa: BLE001
                self._attached = False
            if not self._attached:
                # 没挂上就明确恢复成顶层窗口，保证置顶跟随的绝对坐标有效
                _h()._u32_tb.SetParent(hwnd, None)
            self._tb_hwnd = tb
            self._last_rel = None            # 换父窗口后坐标基准变了，强制重定位
        except Exception:                    # noqa: BLE001 挂不上就退回置顶跟随
            self._attached = False
            self._tb_hwnd = None

    def _dpr(self):
        try:
            scr0 = QGuiApplication.primaryScreen()
            s = float(scr0.devicePixelRatio()) if scr0 else 1.0
        except Exception:                    # noqa: BLE001
            s = 1.0
        return s if s > 0 else 1.0

    def _tb_need_rescue(self):
        """原生可见性兜底：连续 N 帧不可见 + 过冷却才判定「真消失」。

        2026-12-04：切前后台/截图那一帧 Windows 会把挂进 explorer 的子窗口
        短暂标成不可见（单帧瞬态）。旧代码一帧就 show + force 重定位，条被
        藏一帧又强行拉回，看着就是「闪一下」。这里用连续帧确认过滤瞬态，
        并加冷却防止刚 show 又被判不可见而反复抢救。
        """
        hwnd_chk = ctypes.c_void_p(int(self.winId()))
        if _h()._u32_tb.IsWindowVisible(hwnd_chk):
            self._tb_invis_streak = 0
            return False
        self._tb_invis_streak += 1
        if self._tb_invis_streak < self.TB_RESCUE_FRAMES:
            return False
        now = time.monotonic()
        if now - self._tb_rescue_at < self.TB_RESCUE_COOLDOWN:
            return False
        self._tb_rescue_at = now
        self._tb_invis_streak = 0
        return True

    def follow(self, force=False):
        # 关掉监控后，_hw_taskbar_toggle 里那两个 400/1500ms 的延迟 follow 仍在队列，
        # 没有这道闸就会把已经 hide 的条重新 show 出来。
        if not self._enabled or not self._w:
            if self.isVisible():
                self.hide()
            return
        got = self._rects()
        if not got:
            # 截图工具遮住任务栏 / explorer 重启这一帧拿不到矩形。
            # 子窗口会随父窗口显隐，这里什么都别做——不 show、不 hide、不 SetWindowPos，
            # 这正是「截图一闪」的根因：旧代码在这些帧反复 show/hide + 抢顶层。
            # 唯一例外（2026-12-02）：没挂进任务栏的置顶窗口，explorer 重排会被系统
            # 藏掉，这一帧必须 show + 压回置顶，否则就是「过一会自己消失」。
            if not self._attached and self._tb_need_rescue():
                self.show()
                self._raise_topmost()
            return
        # explorer 重排任务栏时会把挂进去的子窗口藏掉，但 Qt 侧 isVisible() 仍报 True，
        # 于是 neither _attach 的 if-not-visible 还是这里的定位都不会救它 —— 表现就是
        # 「关了再开不显示 / 数值卡住」。用原生 IsWindowVisible 兜底：藏了就 show + 强制重定位。
        if self._tb_need_rescue():
            self.show()
            force = True
        (tl, tt, tr, tbot), (yl, yt, yr, ybot) = got
        # 任务栏句柄（explorer 重启会换）
        tb = _h()._u32_tb.FindWindowW("Shell_TrayWnd", None)
        if not tb:
            return
        if tb != self._tb_hwnd:
            self._attach(tb)
            if not self._tb_hwnd:
                return                       # 挂接失败，这一帧跳过

        scr = QGuiApplication.primaryScreen().geometry()
        s = self._dpr()
        th = tbot - tt
        # 自动隐藏 / 竖放任务栏：算不出位置就保持原位
        if (th < 20 or tt >= scr.bottom() * s + 1
                or tl >= scr.right() * s + 1 or (tr - tl) < 600 * s):
            return
        w = int(round(self._w * s))
        h = min(int(round(self.H * s)), int(th))
        x = int(yl - w - 2 * s)
        y = int(tt + (th - h) / 2.0)
        if x < 0:
            return
        # 挂进任务栏时坐标是相对父窗口客户区；SetParent 被系统拒绝（Win11 常见）
        # 时窗口仍是顶层窗口，必须用屏幕绝对坐标。旧代码不分情况一律 ScreenToClient，
        # 相对坐标被当成屏幕坐标用，条直接跑到屏幕外 —— 表现就是「关了再开不显示」。
        px, py = x, y
        if self._attached:
            pt = _h()._TPOINT(x, y)
            if not _h()._u32_tb.ScreenToClient(ctypes.c_void_p(tb), ctypes.byref(pt)):
                return
            px, py = pt.x, pt.y
        # 必须先 show 再定位：Qt 的 show() 会拿它自己记的逻辑几何把窗口摆回去，
        # 放在 SetWindowPos 之后会把刚设好的坐标覆盖掉（条瞬移到屏幕左上）。
        if not self.isVisible():
            self.show()
        rel = (px, py, w, h)
        if force or rel != self._last_rel:
            hwnd = ctypes.c_void_p(int(self.winId()))
            # HWND_TOP + SWP_NOACTIVATE | SWP_SHOWWINDOW：压在任务栏客户区之上，
            # 但不抢焦点、不刺激 explorer 重排 —— 这才是 iGame 那种「稳在那不动」。
            _h()._u32_tb.SetWindowPos(hwnd, 0, px, py, w, h, 0x0010 | 0x0040)
            self._last_rel = rel
        # 2026-12-02 BUGFIX「过一会自己消失」：上面用的是 HWND_TOP（普通窗口顶），
        # 压不过游戏/截图工具的 HWND_TOPMOST。Win11 26H2 跨进程挂任务栏经常被拒
        # （attached=False，走的就是这条置顶路线），被盖一次就再也回不来。
        # _raise_topmost() 原本定义了却从没被调用；这里每个 follow 周期压回真置顶。
        # 只在没挂进任务栏时做——挂进去的子窗口 Z 序归 explorer 管，别去抢。
        if not self._attached:
            self._raise_topmost()

    def defer_follow(self, delay_ms):
        """延迟补一次定位；关→开之间残留的回调靠 _follow_gen 作废。

        启动恢复时任务栏可能还没就绪，旧实现用两条裸 QTimer.singleShot；
        用户快速关→再开时，上一轮的回调会和新一轮抢着 show/SetWindowPos，
        看着就是「闪几下然后消失」。带上代次后只有当前这一轮有效。
        """
        gen = self._follow_gen

        def _cb():
            if self._enabled and gen == self._follow_gen:
                self.follow(force=True)

        QTimer.singleShot(delay_ms, _cb)

    def start(self):
        self._follow_gen += 1
        self._enabled = True
        self._last_rel = None
        # 2026-12-04：新一轮重置抢救防抖状态，别让上一轮残留的计数/冷却
        # 影响重开后的首次定位。
        self._tb_invis_streak = 0
        self._tb_rescue_at = 0.0
        # 父子关系在 stop() 里保留着（不摘），所以正常重开不需要重新 SetParent；
        # 只有 explorer 重启换了句柄（或首次启动还没挂过）才重挂。
        # 无条件重挂会让 explorer 反复重排，正是「关了再开不显示」的来源。
        tb = _h()._u32_tb.FindWindowW("Shell_TrayWnd", None)
        if tb and tb != self._tb_hwnd:
            self._attach(tb)
        self.show()                          # 无条件 show，绕开 Qt isVisible 假象
        if not self._timer.isActive():
            self._timer.start()
        self.follow(force=True)

    def stop(self):
        self._follow_gen += 1
        self._enabled = False
        self._timer.stop()
        # 只 hide，不 SetParent(None)：跨进程把子窗口从 explorer 摘下来后，
        # 再 SetParent 挂回去时 explorer 的布局状态容易错乱 —— 表现就是
        # 「关了再开不显示」。延迟 follow 已由 _follow_gen 作废，不需要摘父子关系。
        # 句柄失效（explorer 重启）由 follow() 里的 IsWindow 检查兜底重建。
        self.hide()

    def _raise_topmost(self):
        """截图工具等会把 HWND_TOPMOST 抢走；每个 follow 周期重新压回顶层。"""
        try:
            hwnd = ctypes.c_void_p(int(self.winId()))
            _h()._u32_tb.SetWindowPos(
                hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0,
                # 2026-11-30：补上 SWP_NOACTIVATE(0x0010)。原来只有 SHOWWINDOW，
                # 每 800ms 这一下会把焦点抢到任务栏条上 —— 表现就是「输入框点
                # 进去马上退出来」「按钮要点两下」（第一下只是把主窗拉回前台）。
                0x0001 | 0x0002 | 0x0040 | 0x0010)
        except Exception:                 # noqa: BLE001 没窗口句柄时忽略
            pass

    # ── 绘制 ──
    def _logo(self):
        """任务栏条左侧标识 = 软件图标水墨漩涡。

        用任务栏专用的透明底锐化版（内嵌 base64），不走 render_app_icon——
        后者优先取预烘焙小图标，那套带白底方框，且 16px 下笔触糊成一团。
        """
        pm = getattr(self, "_logo_pm", None)
        if pm is None:
            pm = QPixmap()
            try:
                import _taskbar_icon_data as T
                raw = base64.b64decode(T.TASKBAR_ICON_B64)
                pm.loadFromData(raw, "PNG")
                # 40px@2x 内嵌图：逻辑尺寸仍是 LOGO=20，但物理像素翻倍，
                # 175% 缩放下不再是最早那张 20px 图被硬放大的糊块。
                size = int(getattr(T, "TASKBAR_ICON_SIZE", 0) or 0)
                if size > self.LOGO:
                    pm.setDevicePixelRatio(size / float(self.LOGO))
            except Exception:                 # noqa: BLE001 内嵌异常才回退母图
                pass
            if pm.isNull():
                art = _h()._icon_art_image()
                if not art.isNull():
                    step = art
                    while step.width() > self.LOGO * 2:
                        step = step.scaled(self.LOGO * 2, self.LOGO * 2,
                                           Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    pm = QPixmap.fromImage(
                        step.scaled(self.LOGO, self.LOGO,
                                    Qt.KeepAspectRatio, Qt.SmoothTransformation))
            self._logo_pm = pm
        return pm

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        h = float(self.height())
        # 先在左边画 logo，再排四组数值（和 iGame 那条一样，前面有个标识）
        pm = self._logo()
        if pm is not None and not pm.isNull():
            dpr = max(1.0, pm.devicePixelRatio())
            lw = pm.width() / dpr
            lh = pm.height() / dpr
            p.drawPixmap(QPointF(float(self.PAD_L), (h - lh) / 2.0), pm)
        fg = QColor(26, 26, 26) if self.light else QColor(255, 255, 255)
        dim = QColor(fg)
        dim.setAlpha(215)                    # iGame 那行的标签也几乎是纯白
        p.setFont(self._dfont)
        rows = self._rows()
        for i, vals in enumerate(rows):
            if self._xs[i] is None:
                continue
            x = self._xs[i]
            p.setPen(dim)
            p.drawText(QRectF(x, 0, self._lab_w, h), Qt.AlignLeft | Qt.AlignVCenter,
                       self.LBL[i])
            vx = x + self._lab_w
            p.setPen(fg)
            for j, val in enumerate(vals):
                sw = self._slots[i][j]
                if val:
                    # 槽宽按最宽参考串 + SLOT_PAD 算，这里只吃掉 1px 字距缓冲，
                    # 剩下的才是真实余量（原写法减 2px，SLOT_PAD 一收紧就会裁末位）
                    p.drawText(QRectF(vx, 0, sw - 1, h),
                               Qt.AlignLeft | Qt.AlignVCenter, val)
                vx += sw



class BootSplash(QWidget):
    """启动加载动画 · 剑气破墨（墨白水墨统一版 · 异形无框展开）。

    2026-12-26 升级：
      · 异形无框透明（520×300），统一采用墨白水墨视觉（青墨烟云 + 青银剑气 +
        精修纯净实墨漩涡 Logo + 宣纸微光托底 + 朱砂印），不随深浅皮肤切换。
      · 三段式节奏：剑气破墨入场（~0.9s）→ 墨韵待机无缝循环 → 剑光扫过快速退场（~0.16s）。
      · 所有静态图层（宣纸楷体题名、朱砂印章、精修 Logo）在构造时预烘焙一次，
        配合 _LayeredSplash 后台线程逐帧预乘透明播放，不卡主线程。
    """

    _TICK_MS = 28
    _INTRO_S = 0.90
    _IDLE_CYCLE_S = 1.60

    _PUFF_SPECS = (
        # (x, y, rx, ry, rot_deg, layer, alpha, delay, drift, phase_idx)
        (258.0, 146.0, 148.0, 58.0, -3.4, 0, 0.92, 0.16, 4.5, 0),
        (165.0, 152.0, 108.0, 56.0,  6.9, 0, 0.88, 0.18, -5.5, 1),
        (348.0, 140.0, 112.0, 50.0, -8.0, 0, 0.86, 0.22, 6.0, 2),
        (225.0, 122.0,  94.0, 44.0, -10.3, 1, 0.74, 0.20, 7.0, 3),
        (298.0, 168.0, 102.0, 42.0,  5.7, 1, 0.72, 0.24, -6.5, 4),
        ( 96.0, 168.0,  78.0, 34.0, -12.6, 2, 0.56, 0.25, -8.5, 5),
        (420.0, 124.0,  82.0, 30.0, -10.3, 2, 0.54, 0.27, 9.0, 6),
        (132.0, 118.0,  72.0, 32.0,  13.8, 2, 0.48, 0.24, -7.0, 7),
        (382.0, 174.0,  76.0, 30.0,   9.2, 2, 0.46, 0.28, 7.5, 8),
        (262.0,  96.0,  88.0, 28.0,  -2.3, 2, 0.42, 0.26, 5.5, 9),
        (245.0, 196.0,  96.0, 28.0,   2.9, 2, 0.42, 0.28, -5.5, 10),
    )

    _CLOUD_RGB = (
        (26, 34, 40),
        (45, 59, 68),
        (78, 94, 104),
    )
    _EMBER_COLORS = (
        (226, 180, 93),
        (143, 211, 221),
        (252, 248, 240),
        (212, 162, 76),
    )

    def __init__(self, with_timer=True):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool
                         | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowModality(Qt.NonModal)
        self._W, self._H = 520, 300
        self.setFixedSize(self._W, self._H)

        # 确定性粒子表（破墨飞溅点 + 待机漂浮星火）
        rnd = random.Random(2026020)
        self._slash_drops = []
        for _ in range(30):
            u = 0.06 + rnd.random() * 0.88
            spread = (rnd.random() - 0.5) * 2.0
            self._slash_drops.append((
                u,
                spread * (14.0 + rnd.random() * 44.0),
                14.0 + rnd.random() * 34.0,
                spread * (16.0 + rnd.random() * 38.0),
                1.1 + rnd.random() * 3.0,
                rnd.random() > 0.46,
                rnd.randrange(4),
                0.42 + rnd.random() * 0.45,
            ))
        self._embers = []
        for _ in range(24):
            self._embers.append((
                92.0 + rnd.random() * 336.0,
                122.0 + rnd.random() * 108.0,
                0.9 + rnd.random() * 2.0,
                16.0 + rnd.random() * 22.0,
                5.0 + rnd.random() * 10.0,
                rnd.random() * 2.0 * math.pi,
                rnd.randrange(4),
                rnd.random(),
            ))

        # 预加载精修纯净实墨漩涡 Logo（优先直接读 icon_art.png，避免命中 icon_small[256] 纯白底盘）
        self._logo_img = _h()._icon_art_image()
        if not self._logo_img.isNull() and (self._logo_img.width() != 256 or self._logo_img.height() != 256):
            self._logo_img = self._logo_img.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if self._logo_img.isNull():
            self._logo_img = _h().render_app_icon(256)
        self._logo_pm = QPixmap.fromImage(self._logo_img)

        # 预烘焙 2× 高清题名与朱砂印，避免逐帧排版开销
        self._title_img = self._bake_title_image()
        self._title_scratch = QImage(self._title_img.size(), QImage.Format_ARGB32_Premultiplied)
        self._seal_img = self._bake_seal_image()

        self._t = 0.0
        self._prog = 0.0
        self._breath = 0.0
        self._finishing = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._spin)
        if with_timer:
            self._timer.start(self._TICK_MS)

    # ── 缓动与剑气贝塞尔曲线 ───────────────────────────────────
    @staticmethod
    def _clamp(v, lo=0.0, hi=1.0):
        return lo if v < lo else (hi if v > hi else v)

    @classmethod
    def _remap(cls, t, t0, t1):
        if t1 <= t0:
            return 1.0 if t >= t1 else 0.0
        return cls._clamp((t - t0) / (t1 - t0))

    @staticmethod
    def _ease_out_cubic(x):
        return 1.0 - (1.0 - x) ** 3

    @staticmethod
    def _ease_in_cubic(x):
        return x * x * x

    @staticmethod
    def _ease_out_quart(x):
        return 1.0 - (1.0 - x) ** 4

    @staticmethod
    def _ease_out_back(x):
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * ((x - 1.0) ** 3) + c1 * ((x - 1.0) ** 2)

    @staticmethod
    def _slash_pt(u):
        inv = 1.0 - u
        x = inv * inv * 40.0 + 2.0 * inv * u * 252.0 + u * u * 486.0
        y = inv * inv * 238.0 + 2.0 * inv * u * 122.0 + u * u * 58.0
        return x, y

    @staticmethod
    def _slash_tan(u):
        dx = 2.0 * (1.0 - u) * (252.0 - 40.0) + 2.0 * u * (486.0 - 252.0)
        dy = 2.0 * (1.0 - u) * (122.0 - 238.0) + 2.0 * u * (58.0 - 122.0)
        ln = math.hypot(dx, dy) or 1.0
        return dx / ln, dy / ln

    # ── 静态元素预烘焙 ────────────────────────────────────────
    def _bake_title_image(self):
        img = QImage(self._W * 2, self._H * 2, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.scale(2.0, 2.0)

        ft = _h()._splash_kai_font(28, True)
        ft.setPixelSize(44)
        try:
            ft.setLetterSpacing(QFont.AbsoluteSpacing, 3.0)
        except Exception:
            pass
        fm = QFontMetrics(ft)
        title = "开心大侠"
        tx = 214.0
        ty = 148.0 + (fm.ascent() - fm.descent()) * 0.5

        path = QPainterPath()
        path.addText(tx, ty, ft, title)

        # 外圈墨影与深色描边，保证浅/深桌面都清晰锐利
        p.setPen(QPen(QColor(20, 26, 31, 198), 3.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        tg = QLinearGradient(tx, 124.0, tx, 172.0)
        tg.setColorAt(0.0, QColor(255, 255, 255))
        tg.setColorAt(0.45, QColor(249, 245, 235))
        tg.setColorAt(1.0, QColor(238, 232, 218))
        p.fillPath(path, QBrush(tg))
        p.end()
        return img

    def _bake_seal_image(self):
        sw, sh = 30.0, 42.0
        bw, bh = 48, 60
        img = QImage(bw * 2, bh * 2, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        p.scale(2.0, 2.0)
        p.translate(bw / 2.0, bh / 2.0)

        # 朱砂印底
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#C8372D"))
        p.drawRoundedRect(QRectF(-sw / 2.0, -sh / 2.0, sw, sh), 4.0, 4.0)

        # 内刻细框
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#F4B5AD"), 1.1))
        p.drawRoundedRect(QRectF(-sw / 2.0 + 2.6, -sh / 2.0 + 2.6, sw - 5.2, sh - 5.2), 2.5, 2.5)

        # 印文（读取当前版本号，动态转中文大写如 2.1 -> 贰壹）
        ver = str(getattr(_h(), "APP_VER", "2.1") or "2.1")
        _cn_map = "零壹贰叁肆伍陆柒捌玖"
        _digits = [ch for ch in ver if ch.isdigit()][:2]
        _cn_ver = "".join(_cn_map[int(ch)] for ch in _digits) if _digits else "贰壹"
        p.setPen(QColor("#FFFAF5"))
        f_cn = _h()._splash_kai_font(10, True)
        f_cn.setPixelSize(11)
        p.setFont(f_cn)
        p.drawText(QRectF(-sw / 2.0, -sh / 2.0 + 3.0, sw, 18.0), Qt.AlignCenter, _cn_ver)
        f_v = QFont("Segoe UI")
        f_v.setPixelSize(10)
        f_v.setBold(True)
        p.setFont(f_v)
        p.drawText(QRectF(-sw / 2.0, 1.0, sw, 17.0), Qt.AlignCenter, "v" + ver)
        p.end()
        return img

    def showEvent(self, e):
        super().showEvent(e)
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(int(g.center().x() - self._W / 2),
                      int(g.center().y() - self._H / 2))

    def _spin(self):
        self._t += self._TICK_MS / 1000.0
        if self._t >= self._INTRO_S:
            idle_t = (self._t - self._INTRO_S) % self._IDLE_CYCLE_S
            self._prog = idle_t / self._IDLE_CYCLE_S
            self._breath = self._prog * 2.0 * math.pi
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self._t < self._INTRO_S:
            self._paint_at(p, self._t, idle_phase=None, exit_p=0.0)
        else:
            self._paint_at(p, self._INTRO_S, idle_phase=self._prog, exit_p=0.0)
        p.end()

    def _paint(self, p, prog, breath):
        """兼容旧签名：prog∈[0,1) 映射到待机循环。"""
        self._paint_at(p, self._INTRO_S, idle_phase=prog % 1.0, exit_p=0.0)

    def _paint_at(self, p, t, idle_phase=None, exit_p=0.0):
        """按时间点绘制单帧：
          · idle_phase=None：入场阶段（t ∈ [0, _INTRO_S]）
          · idle_phase∈[0, 1)：待机无缝循环阶段
          · exit_p∈(0, 1]：退场剑光消散阶段
        """
        exit_fade = 1.0 - self._ease_in_cubic(self._clamp(exit_p))
        if exit_fade <= 0.002:
            return

        # 周期相位：待机阶段严格对齐 2π，实现首尾零跳变循环
        if idle_phase is None:
            cyc = t * 1.4
            idle_w = self._clamp(self._remap(t, 0.50, 0.90))
        else:
            cyc = idle_phase * 2.0 * math.pi
            idle_w = 1.0

        self._draw_ink_clouds(p, t, cyc, idle_w, exit_p, exit_fade)
        if idle_phase is None and t < 0.68:
            self._draw_slash_particles(p, t, exit_fade)
        self._draw_logo(p, t, cyc, idle_phase, idle_w, exit_p, exit_fade)
        self._draw_title(p, t, exit_p, exit_fade)
        self._draw_seal(p, t, exit_fade)
        self._draw_embers(p, t, idle_phase, exit_p, exit_fade)
        if idle_phase is None and t < 0.68:
            self._draw_sword_slash(p, t)
        self._draw_status(p, t, idle_phase, exit_fade)
        if exit_p > 0.0:
            self._draw_exit_sweep(p, exit_p)

    # ── 分层绘制子过程 ────────────────────────────────────────
    def _draw_ink_clouds(self, p, t, cyc, idle_w, exit_p, exit_fade):
        spread = 1.0 + self._ease_out_cubic(exit_p) * 0.16
        p.save()
        p.translate(self._W * 0.5, self._H * 0.5)
        p.scale(spread, spread)
        p.translate(-self._W * 0.5, -self._H * 0.5)
        p.setPen(Qt.NoPen)

        for layer_pass in (2, 1, 0):
            r0, g0, b0 = self._CLOUD_RGB[layer_pass]
            for (x, y, rx, ry, rot_deg, layer, base_a, delay, drift, idx) in self._PUFF_SPECS:
                if layer != layer_pass:
                    continue
                grow = self._ease_out_quart(self._remap(t, delay, delay + 0.50))
                if grow <= 0.002:
                    continue
                ph = idx * 0.85
                breathe = math.sin(cyc + ph) * 0.032
                dx = math.sin(cyc + ph) * drift * 0.65 * idle_w
                dy = math.cos(cyc + ph) * 2.0 * idle_w

                cur_rx = rx * (0.25 + 0.75 * grow) * (1.0 + breathe)
                cur_ry = ry * (0.25 + 0.75 * grow) * (1.0 - breathe * 0.5)
                a = base_a * grow * exit_fade

                p.save()
                p.translate(x + dx, y + dy)
                p.rotate(rot_deg)
                p.scale(1.0, cur_ry / cur_rx)
                g = QRadialGradient(0.0, 0.0, cur_rx)
                g.setColorAt(0.0, QColor(r0, g0, b0, int(255 * a)))
                g.setColorAt(0.54, QColor(r0, g0, b0, int(255 * a * 0.68)))
                g.setColorAt(0.82, QColor(r0, g0, b0, int(255 * a * 0.22)))
                g.setColorAt(1.0, QColor(r0, g0, b0, 0))
                p.setBrush(QBrush(g))
                p.drawEllipse(QPointF(0.0, 0.0), cur_rx, cur_rx)
                p.restore()

        # 上缘宣纸微光轮廓
        rim_a = self._ease_out_cubic(self._remap(t, 0.35, 0.88)) * exit_fade
        if rim_a > 0.01:
            rg = QRadialGradient(268.0, 132.0, 180.0)
            rg.setColorAt(0.0, QColor(250, 245, 234, int(36 * rim_a)))
            rg.setColorAt(0.55, QColor(250, 245, 234, int(12 * rim_a)))
            rg.setColorAt(1.0, QColor(250, 245, 234, 0))
            p.setBrush(QBrush(rg))
            p.drawEllipse(QPointF(268.0, 136.0), 185.0, 68.0)

        p.restore()

    def _draw_sword_slash(self, p, t):
        head_p = self._ease_out_quart(self._remap(t, 0.0, 0.36))
        tail_p = self._ease_in_cubic(self._remap(t, 0.14, 0.62))
        fade = 1.0 - self._ease_in_cubic(self._remap(t, 0.30, 0.66))
        if head_p <= 0.002 or fade <= 0.002 or head_p <= tail_p + 0.01:
            return

        steps = 36
        left_pts = []
        right_pts = []
        for i in range(steps + 1):
            frac = i / float(steps)
            u = tail_p + (head_p - tail_p) * frac
            px, py = self._slash_pt(u)
            tx, ty = self._slash_tan(u)
            nx, ny = -ty, tx
            w_env = math.sin((frac ** 0.78) * math.pi)
            hw = w_env * 11.5 * (0.55 + 0.45 * (1.0 - tail_p))
            left_pts.append((px + nx * hw, py + ny * hw))
            right_pts.append((px - nx * hw * 0.45, py - ny * hw * 0.45))

        def make_path(scale_w):
            path = QPainterPath()
            for i in range(steps + 1):
                lx, ly = left_pts[i]
                rx, ry = right_pts[i]
                mx, my = (lx + rx) * 0.5, (ly + ry) * 0.5
                x = mx + (lx - mx) * scale_w
                y = my + (ly - my) * scale_w
                if i == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            for i in range(steps, -1, -1):
                lx, ly = left_pts[i]
                rx, ry = right_pts[i]
                mx, my = (lx + rx) * 0.5, (ly + ry) * 0.5
                path.lineTo(mx + (rx - mx) * scale_w, my + (ry - my) * scale_w)
            path.closeSubpath()
            return path

        p.save()
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.setPen(Qt.NoPen)

        p.setOpacity(fade * 0.48)
        p.fillPath(make_path(1.95), QColor(58, 125, 140, 175))
        p.setOpacity(fade * 0.86)
        p.fillPath(make_path(1.0), QColor(140, 214, 224))
        p.setOpacity(fade)
        p.fillPath(make_path(0.42), QColor(255, 255, 255))

        if head_p < 0.99:
            tx, ty = self._slash_pt(head_p)
            fg = QRadialGradient(tx, ty, 26.0)
            fg.setColorAt(0.0, QColor(255, 255, 255, 240))
            fg.setColorAt(0.35, QColor(140, 214, 224, 190))
            fg.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setOpacity(fade * 0.92)
            p.setBrush(QBrush(fg))
            p.drawEllipse(QPointF(tx, ty), 26.0, 26.0)
        p.restore()

    def _draw_slash_particles(self, p, t, exit_fade):
        p.save()
        p.setPen(Qt.NoPen)
        for (u, off_n, vel_t, vel_n, rad, is_spark, c_idx, life) in self._slash_drops:
            age = t - u * 0.34
            if age < 0.0 or age > life:
                continue
            pr = age / life
            ez = self._ease_out_cubic(pr)
            px, py = self._slash_pt(u)
            tx, ty = self._slash_tan(u)
            nx, ny = -ty, tx
            x = px + tx * (vel_t * ez) + nx * (off_n * 0.35 + vel_n * ez)
            y = py + ty * (vel_t * ez) + ny * (off_n * 0.35 + vel_n * ez)
            a = (1.0 - pr) * (pr / 0.15 if pr < 0.15 else 1.0) * exit_fade
            if is_spark:
                r0, g0, b0 = self._EMBER_COLORS[c_idx]
                p.setBrush(QColor(r0, g0, b0, int(255 * a)))
                rr = rad * (1.0 - pr * 0.45)
                p.drawEllipse(QPointF(x, y), rr, rr)
            else:
                p.setBrush(QColor(28, 36, 42, int(185 * a)))
                p.drawEllipse(QPointF(x, y), rad * 1.2, rad * 0.85)
        p.restore()

    def _draw_logo(self, p, t, cyc, idle_phase, idle_w, exit_p, exit_fade):
        appear = self._remap(t, 0.26, 0.72)
        if appear <= 0.002:
            return
        scale = (0.58 + 0.42 * self._ease_out_back(appear)) * (1.0 + self._ease_in_cubic(exit_p) * 0.12)
        alpha = self._ease_out_cubic(self._remap(t, 0.26, 0.54)) * exit_fade
        if alpha <= 0.002:
            return

        cx = 136.0
        cy = 146.0 + math.sin(cyc) * 1.8 * idle_w
        size = 128.0
        pulse = 0.94 + 0.06 * math.sin(cyc)

        # 破墨旋入 + 待机微幅缓慢呼吸摆动（无缝循环）+ 退场轻旋
        intro_deg = (1.0 - self._ease_out_quart(appear)) * -66.0
        idle_deg = math.sin(cyc) * 4.5 * idle_w
        exit_deg = self._ease_in_cubic(exit_p) * 32.0
        rot_deg = intro_deg + idle_deg + exit_deg

        p.save()
        p.translate(cx, cy)
        p.setOpacity(alpha)
        p.setPen(Qt.NoPen)

        # 宣纸月华柔光托底：让纯净实墨漩涡在深色游戏/浅色桌面下都清晰通透
        mist_r = size * 0.64 * pulse
        mg = QRadialGradient(0.0, 0.0, mist_r)
        mg.setColorAt(0.0, QColor(253, 249, 242, 224))
        mg.setColorAt(0.52, QColor(234, 240, 238, 126))
        mg.setColorAt(0.80, QColor(92, 154, 166, 36))
        mg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(QBrush(mg))
        p.drawEllipse(QPointF(0.0, 0.0), mist_r, mist_r)

        # 破墨初现微闪
        if idle_phase is None:
            flash = math.sin(self._remap(t, 0.26, 0.62) * math.pi)
            if flash > 0.01:
                p.save()
                p.setCompositionMode(QPainter.CompositionMode_Plus)
                fg = QRadialGradient(0.0, 0.0, size * 0.72)
                fg.setColorAt(0.0, QColor(220, 248, 252, int(115 * flash)))
                fg.setColorAt(1.0, QColor(255, 255, 255, 0))
                p.setBrush(QBrush(fg))
                p.drawEllipse(QPointF(0.0, 0.0), size * 0.72, size * 0.72)
                p.restore()

        # 精修水墨漩涡 Logo
        if not self._logo_pm.isNull():
            p.save()
            p.scale(scale, scale)
            p.rotate(rot_deg)
            half = size * 0.5
            p.drawPixmap(QRectF(-half, -half, size, size),
                         self._logo_pm,
                         QRectF(self._logo_pm.rect()))
            p.restore()
        p.restore()

    def _draw_title(self, p, t, exit_p, exit_fade):
        reveal = self._ease_out_cubic(self._remap(t, 0.38, 0.82))
        if reveal <= 0.002:
            return

        slide_x = (1.0 - reveal) * -10.0 + self._ease_in_cubic(exit_p) * 14.0
        p.save()
        p.setOpacity(exit_fade)

        if reveal >= 0.995:
            p.drawImage(QRectF(slide_x, 0.0, self._W, self._H), self._title_img)
        else:
            # 水平羽化毛笔拭开遮罩
            self._title_scratch.fill(Qt.transparent)
            tp = QPainter(self._title_scratch)
            tp.drawImage(0, 0, self._title_img)
            tp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
            mask_end = (200.0 + reveal * 224.0) * 2.0
            mg = QLinearGradient(mask_end - 88.0, 0.0, mask_end + 16.0, 0.0)
            mg.setColorAt(0.0, QColor(0, 0, 0, 255))
            mg.setColorAt(1.0, QColor(0, 0, 0, 0))
            tp.fillRect(self._title_scratch.rect(), QBrush(mg))
            tp.end()
            p.drawImage(QRectF(slide_x, 0.0, self._W, self._H), self._title_scratch)

        sub_p = self._ease_out_cubic(self._remap(t, 0.56, 0.88))
        if sub_p > 0.01:
            p.setOpacity(sub_p * exit_fade)
            f_sub = QFont("Microsoft YaHei UI")
            f_sub.setPixelSize(11)
            try:
                f_sub.setLetterSpacing(QFont.AbsoluteSpacing, 2.2)
            except Exception:
                pass
            p.setFont(f_sub)
            p.setPen(QColor(236, 230, 216, 220))
            p.drawText(QRectF(216.0 + slide_x * 0.4, 170.0, 220.0, 22.0),
                       Qt.AlignLeft | Qt.AlignVCenter, "LUCKY JX3 · 江湖伴行助手")
        p.restore()

    def _draw_seal(self, p, t, exit_fade):
        pr = self._remap(t, 0.68, 0.88)
        if pr <= 0.002:
            return
        scale = 1.48 - 0.48 * self._ease_out_back(pr)
        alpha = self._ease_out_cubic(self._clamp(pr * 1.4)) * exit_fade

        p.save()
        p.translate(420.0, 148.0)
        p.rotate(-2.6)
        p.scale(scale, scale)
        p.setOpacity(alpha)
        bw, bh = self._seal_img.width() / 2.0, self._seal_img.height() / 2.0
        p.drawImage(QRectF(-bw / 2.0, -bh / 2.0, bw, bh), self._seal_img)
        p.restore()

    def _draw_embers(self, p, t, idle_phase, exit_p, exit_fade):
        p.save()
        p.setPen(Qt.NoPen)
        base_cyc = idle_phase if idle_phase is not None else (t * 0.55)
        appear_all = self._clamp(self._remap(t, 0.35, 0.85))
        if appear_all <= 0.01:
            p.restore()
            return
        for (ex, ey, er, speed_y, sway_amp, phase, c_idx, offset) in self._embers:
            u = (base_cyc + offset) % 1.0
            fade = math.sin(u * math.pi)
            x = ex + math.sin(u * 2.0 * math.pi + phase) * sway_amp + self._ease_in_cubic(exit_p) * (ex - self._W * 0.5) * 0.22
            y = ey - u * speed_y * 2.2
            a = fade * appear_all * 0.80 * exit_fade
            if a <= 0.01:
                continue
            r0, g0, b0 = self._EMBER_COLORS[c_idx]
            p.setBrush(QColor(r0, g0, b0, int(255 * a)))
            p.drawEllipse(QPointF(x, y), er, er)
        p.restore()

    def _draw_status(self, p, t, idle_phase, exit_fade):
        fade_in = self._ease_out_cubic(self._remap(t, 0.72, 0.90))
        alpha = fade_in * exit_fade
        if alpha <= 0.01:
            return

        bar_w = 196.0
        bar_x = (self._W - bar_w) * 0.5
        bar_y = 236.0

        p.save()
        p.setOpacity(alpha)
        p.setPen(Qt.NoPen)

        # 底部柔和墨雾托底，确保浅/深桌面都能看清状态文字
        pg = QRadialGradient(self._W * 0.5, bar_y + 12.0, 128.0)
        pg.setColorAt(0.0, QColor(24, 31, 37, 198))
        pg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(QBrush(pg))
        p.drawEllipse(QPointF(self._W * 0.5, bar_y + 12.0), 128.0, 20.0)

        # 发丝底轨
        p.setBrush(QColor(248, 244, 234, 62))
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, 2.4), 1.2, 1.2)

        # 流动青金流光进度段（待机时循环平滑掠过）
        ph = idle_phase if idle_phase is not None else 0.0
        seg_w = 78.0
        seg_x = bar_x - seg_w + (bar_w + seg_w) * ph
        clip_r = QRectF(bar_x, bar_y, bar_w, 2.4)
        p.save()
        p.setClipRect(clip_r)
        fg = QLinearGradient(seg_x, 0.0, seg_x + seg_w, 0.0)
        fg.setColorAt(0.0, QColor(58, 125, 140, 0))
        fg.setColorAt(0.55, QColor(58, 125, 140, 230))
        fg.setColorAt(0.92, QColor(232, 194, 115, 255))
        fg.setColorAt(1.0, QColor(255, 255, 255, 255))
        p.setBrush(QBrush(fg))
        p.drawRoundedRect(QRectF(seg_x, bar_y, seg_w, 2.4), 1.2, 1.2)
        p.restore()

        f_st = QFont("Microsoft YaHei UI")
        f_st.setPixelSize(12)
        p.setFont(f_st)
        p.setPen(QColor(248, 244, 234, 232))
        p.drawText(QRectF(0.0, bar_y + 7.0, self._W, 20.0),
                   Qt.AlignHCenter | Qt.AlignTop, "正在加载江湖档案…")
        p.restore()

    def _draw_exit_sweep(self, p, exit_p):
        sweep_x = 40.0 + self._ease_out_cubic(exit_p) * 440.0
        a = math.sin(self._clamp(exit_p) * math.pi) * 0.65
        if a <= 0.01:
            return
        p.save()
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        p.setOpacity(a)
        p.setPen(Qt.NoPen)
        g = QLinearGradient(sweep_x - 42.0, 60.0, sweep_x + 42.0, 240.0)
        g.setColorAt(0.0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(140, 214, 224, 240))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        path = QPainterPath()
        path.moveTo(sweep_x - 14.0, 52.0)
        path.lineTo(sweep_x + 26.0, 52.0)
        path.lineTo(sweep_x - 20.0, 248.0)
        path.lineTo(sweep_x - 60.0, 248.0)
        path.closeSubpath()
        p.fillPath(path, QBrush(g))
        p.restore()

    def finish(self):
        """主窗口就绪后调用：立刻关闭，不做延迟/阻塞。"""
        if self._finishing:
            return
        self._finishing = True
        self._timer.stop()
        self.close()
