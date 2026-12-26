# -*- coding: utf-8 -*-
"""自动弹奏页面 Mixin 与专属组件（拆分自 jx3_keymover.py）。"""
import ctypes
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

import piano_tool as Piano

try:
    import jx3_updater
except Exception:
    jx3_updater = None

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件。"""
    global _HOST
    _HOST = mod


def _h():
    return _HOST


PIANO_BUILTIN_VER = 2
PIANO_BUILTIN = [
    ("红河谷.mid", "红河谷", 32.0),
    ("摇篮曲.mid", "摇篮曲", 34.0),
    ("在那遥远的地方.mid", "在那遥远的地方", 37.0),
    ("茉莉花.mid", "茉莉花", 42.0),
    ("苏武牧羊.mid", "苏武牧羊", 46.0),
    ("瑶族舞曲.mid", "瑶族舞曲", 47.5),
    ("夏日最后一朵玫瑰.mid", "夏日最后一朵玫瑰", 48.0),
    ("捉泥鳅.mid", "捉泥鳅", 55.0),
    ("友谊地久天长.mid", "友谊地久天长", 64.0),
    ("送别.mid", "送别", 64.0),
    ("C大调前奏曲.mid", "C大调前奏曲", 98.3),
    ("小天鹅舞曲.mid", "小天鹅舞曲", 99.0),
    ("步步高.mid", "步步高", 119.5),
    ("花儿与少年.mid", "花儿与少年", 120.5),
    ("婚礼进行曲.mid", "婚礼进行曲", 122.5),
    ("金蛇狂舞.mid", "金蛇狂舞", 122.5),
    ("卡农.mid", "卡农", 143.5),
    ("天鹅.mid", "天鹅", 150.5),
    ("斯卡布罗集市.mid", "斯卡布罗集市", 300.0),
    # 2026-12-26 新增：midify.cn 流行曲库单声部主旋律（28 键音域规整，avgCh=1.00, skip=0）
    ("世界末日.mid", "世界末日", 145.3),
    ("今天我要嫁给你.mid", "今天我要嫁给你", 264.8),
    ("伤心太平洋.mid", "伤心太平洋", 231.1),
    ("千千阙歌.mid", "千千阙歌", 267.8),
    ("天空之城.mid", "天空之城", 154.4),
    ("失恋阵线联盟.mid", "失恋阵线联盟", 201.4),
    ("就让这大雨全都落下.mid", "就让这大雨全都落下", 224.5),
    ("忘情水.mid", "忘情水", 252.2),
    ("情非得已.mid", "情非得已", 212.2),
    ("明天会更好.mid", "明天会更好", 148.6),
    ("晴天.mid", "晴天", 268.2),
    ("朋友.mid", "朋友", 132.8),
    ("水手.mid", "水手", 205.7),
    ("江南.mid", "江南", 237.0),
    ("流星雨.mid", "流星雨", 219.1),
    ("特别的爱给特别的你.mid", "特别的爱给特别的你", 209.7),
    ("盛夏的果实.mid", "盛夏的果实", 212.9),
    ("红豆.mid", "红豆", 162.9),
    ("老鼠爱大米.mid", "老鼠爱大米", 257.0),
    ("花海.mid", "花海", 261.1),
    ("蒲公英的约定.mid", "蒲公英的约定", 231.0),
    ("虹.mid", "虹", 222.0),
    ("说好幸福呢.mid", "说好幸福呢", 171.3),
    ("青花瓷.mid", "青花瓷", 230.6),
    ("黄昏.mid", "黄昏", 226.4),
]


PIANO_TRANSPOSES = (-24, -12, -9, -6, -3, 0, 3, 6, 9, 12, 24)
PIANO_SPEEDS = (0.5, 0.7, 0.85, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0)
PIANO_GAPS = (4, 6, 8, 10, 14, 20, 26, 34)


def _snap(value, choices):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return choices[0]
    return min(choices, key=lambda c: abs(c - v))


# ════════════════════════════════════════════════════════════════
#  自动弹奏：铺面预览（缩略钢琴卷帘，播放时带播放头）

class PianoRoll(QWidget):
    """把整首曲子压在一屏里：横轴时间、纵轴音高（4 个八度 28 键）

    只是「看个大概」用的缩略谱：不缩放、不编辑，播放时画一条播放头。
    """

    BANDS = ((36, 47, "倍低"), (48, 59, "低"), (60, 71, "中"), (72, 84, "高"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.notes = []
        self.duration = 0.0
        self.playhead = 0.0
        self.lo, self.hi = 48, Piano.HIGH_PITCH
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_song(self, notes, duration):
        self.notes = list(notes or [])
        self.duration = max(0.05, float(duration or 0.0))
        self.playhead = 0.0
        # 纵轴只框住这首曲子实际用到的八度，音都在一两个八度里时不至于挤成一条线
        lim_lo, lim_hi = Piano.LOW_PITCH, Piano.HIGH_PITCH
        ps = [int(n["pitch"]) for n in self.notes
              if isinstance(n.get("pitch"), int) and lim_lo <= int(n["pitch"]) <= lim_hi]
        if ps:
            lo = max(lim_lo, (min(ps) // 12) * 12)
            hi = min(lim_hi, (max(ps) // 12) * 12 + 11)
            if hi - lo < 11:                # 至少给一个八度的高度
                hi = min(lim_hi, lo + 11)
                lo = max(lim_lo, hi - 11)
            self.lo, self.hi = lo, hi
        else:
            self.lo, self.hi = 48, lim_hi
        self.update()

    def set_playhead(self, t):
        self.playhead = max(0.0, float(t))
        self.update()

    def _band_color(self, idx):
        dark = ("#3ED0D0", "#4FA8FF", "#B57BFF", "#FFB86B")
        light = ("#0E8A80", "#1D6FD0", "#7A4FD0", "#B2701C")
        return QColor((light if _h().LIGHT_UI["on"] else dark)[idx])

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0, 0, -1, -1)

        bg = (QColor(0, 0, 0, 10) if _h().LIGHT_UI["on"] else QColor(255, 255, 255, 12))
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, 10, 10)

        pad_l, pad_r = 6.0, 6.0
        top, bottom = 10.0, 16.0
        plot = QRectF(r.left() + pad_l, r.top() + top,
                      r.width() - pad_l - pad_r, r.height() - top - bottom)
        if plot.height() <= 8 or plot.width() <= 8:
            p.end()
            return

        lo, hi = self.lo, self.hi
        span = float(max(1, hi - lo))

        def y_of(pitch):
            return plot.bottom() - (pitch - lo) / span * plot.height()

        # 四个音区的浅色底 + 分界 C 线的音名（只画这一屏框到的那几个区）
        for i, (b_lo, b_hi, name) in enumerate(self.BANDS):
            b_lo, b_hi = max(b_lo, lo), min(b_hi, hi)
            if b_lo > hi or b_hi < lo:
                continue
            y1, y2 = y_of(b_hi + 1), y_of(b_lo)
            band = QRectF(plot.left(), min(y1, y2), plot.width(), abs(y2 - y1))
            c = self._band_color(i)
            c.setAlpha(_h().ui_a(12, 10))
            p.fillRect(band, c)
            if i:
                p.setPen(QPen(_h().ui_c(QColor(255, 255, 255, 26), QColor(0, 0, 0, 26)), 1))
                p.drawLine(QPointF(plot.left(), y2), QPointF(plot.right(), y2))
            p.setPen(_h().ui_c(QColor(255, 255, 255, 62), QColor(0, 0, 0, 72)))
            f = p.font()
            f.setPixelSize(9)
            p.setFont(f)
            p.drawText(QRectF(plot.left() + 4, min(y1, y2), 40, abs(y2 - y1)),
                       Qt.AlignVCenter | Qt.AlignLeft, name)

        # 时间网格（10 等分）
        p.setPen(QPen(_h().ui_c(QColor(255, 255, 255, 18), QColor(0, 0, 0, 16)), 1))
        for k in range(1, 10):
            x = plot.left() + plot.width() * k / 10.0
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        if not self.notes:
            p.setPen(_h().ui_c(QColor(255, 255, 255, 90), QColor(0, 0, 0, 110)))
            f = p.font()
            f.setPixelSize(12)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, "导入 MIDI 后，这里显示整首曲子的铺面")
            p.end()
            return

        # 音符块：同一毫秒内的音重合在一列上
        step = plot.height() / (span + 1)
        note_h = max(2.0, min(6.0, step))
        for n in self.notes:
            pitch = int(n.get("pitch", 0))
            if pitch < lo or pitch > hi:
                continue
            x1 = plot.left() + plot.width() * min(1.0, float(n.get("start", 0)) / self.duration)
            x2 = plot.left() + plot.width() * min(
                1.0, (float(n.get("start", 0)) + float(n.get("dur", 0.05))) / self.duration)
            band = 3
            for i, (b_lo, b_hi, _n) in enumerate(self.BANDS):
                if b_lo <= pitch <= b_hi:
                    band = i
                    break
            c = self._band_color(band)
            c.setAlpha(_h().ui_a(215, 210))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x1, y_of(pitch) - note_h / 2,
                                     max(1.6, x2 - x1), note_h), 1.4, 1.4)

        # 播放头
        if self.playhead > 0:
            x = plot.left() + plot.width() * min(1.0, self.playhead / self.duration)
            p.setPen(QPen(_h().lit_accent() if _h().LIGHT_UI["on"] else QColor(255, 180, 90), 1.6))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

        # 右下角时间
        p.setPen(_h().ui_c(QColor(255, 255, 255, 70), QColor(0, 0, 0, 110)))
        f = p.font()
        f.setPixelSize(9)
        p.setFont(f)
        p.drawText(QRectF(plot.right() - 60, plot.bottom() + 1, 60, bottom - 1),
                   Qt.AlignRight | Qt.AlignVCenter, _h().fmt_clock(self.duration))
        p.end()


class PianoPlayThread(QThread):
    sig_log = Signal(str)
    sig_tick = Signal(float)
    sig_done = Signal(bool, str)

    def __init__(self, events, chord_gap_ms=10, hold_ms=45, countdown=3.0,
                 require_pid=0, backend=None):
        super().__init__()
        self.events = list(events)
        self.chord_gap_ms = chord_gap_ms
        self.hold_ms = hold_ms
        self.countdown = countdown
        self.require_pid = require_pid
        self.backend = backend
        self._player = None
        self._stop = False

    def run(self):
        self._player = Piano.Player(
            self.events, countdown=self.countdown,
            chord_gap_ms=self.chord_gap_ms, hold_ms=self.hold_ms,
            # 倒计时结束时若前台是本工具，直接中止，别把按键打进自己界面；
            # 前台不是游戏也不发，避免把按键打到别的程序里
            guard_pid=os.getpid(), require_pid=self.require_pid,
            backend=self.backend,
            log=self.sig_log.emit, tick=self.sig_tick.emit)
        if self._stop:
            self._player.stop()
        try:
            ok, msg = self._player.run()
        except Exception as exc:
            ok, msg = False, "演奏出错：%s" % exc
        self.sig_done.emit(ok, msg)

    def stop(self):
        self._stop = True
        if self._player is not None:
            self._player.stop()



class PianoPageMixin:
    """MainWindow 自动弹奏页面方法集合。"""

    def _piano_dirs(self):
        base = os.environ.get("APPDATA") or str(Path.home())
        d = Path(base) / "JX3KeyMover" / "piano"
        mid = d / "midi"
        try:
            mid.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return d, mid

    def _piano_builtin_res(self):
        """exe 里捆的 piano_midi 目录：解包目录优先，其次源码同目录"""
        return _h().res_dir("piano_midi")

    def _piano_install_builtin(self):
        """把内置曲目释放到用户曲库（只做一次；用户删掉的不再补回）"""
        try:
            if int(self.cfg.get("piano_builtin") or 0) >= PIANO_BUILTIN_VER:
                return 0
        except (TypeError, ValueError):
            pass
        src = self._piano_builtin_res()
        if not src:
            return 0
        _d, mid = self._piano_dirs()
        have = {str(s.get("file")) for s in self._piano_songs}
        added = 0
        for i, (fname, title, dur) in enumerate(PIANO_BUILTIN):
            s = os.path.join(src, fname)
            if not os.path.isfile(s):
                continue
            if fname not in have:
                try:
                    shutil.copy2(s, mid / fname)
                except OSError:
                    continue
                self._piano_songs.append({
                    "id": "bi%02d" % i, "name": title, "file": fname,
                    "duration": float(dur), "builtin": True,
                })
                have.add(fname)
                added += 1
        if added:
            self._piano_save_songs()
        self.cfg["piano_builtin"] = PIANO_BUILTIN_VER
        if not getattr(self, "no_save", False):
            self._save_cfg()
        return added

    def _piano_load_songs(self):
        d, _mid = self._piano_dirs()
        try:
            data = json.loads((d / "songs.json").read_text("utf-8"))
            return [s for s in data if isinstance(s, dict) and s.get("file")]
        except Exception:
            return []

    def _piano_save_songs(self):
        d, _mid = self._piano_dirs()
        try:
            (d / "songs.json").write_text(
                json.dumps(self._piano_songs, ensure_ascii=False, indent=1), "utf-8")
        except OSError:
            pass

    def _piano_params(self):
        """当前参数（默认值抄自原帖建议）"""
        p = dict(getattr(self, "cfg", {}).get("piano") or {})
        return {
            "transpose": int(_snap(p.get("transpose", 0), PIANO_TRANSPOSES)),
            "auto_octave": bool(p.get("auto_octave", True)),
            "speed": float(_snap(p.get("speed", 1.0), PIANO_SPEEDS)),
            "chord_gap": int(_snap(p.get("chord_gap", 10), PIANO_GAPS)),
            "track": p.get("track", "all"),
        }

    def _piano_save_params(self):
        if getattr(self, "no_save", False):
            return
        self.cfg["piano"] = {
            "transpose": self.sel_piano_trans.value,
            "auto_octave": self.sel_piano_oct.value == "on",
            "speed": float(self.sel_piano_speed.value),
            "chord_gap": int(self.sel_piano_gap.value),
            "track": self.sel_piano_track.value,
        }
        self._save_cfg()

    def _build_page_piano(self):
        pg = QWidget()
        v = QVBoxLayout(pg)
        v.setContentsMargins(16, 5, 16, 10)
        v.setSpacing(10)

        self._piano_thread = None
        self._piano_song = None
        self._piano_events = None
        self._piano_sel = None
        self._piano_loaded = None
        self._piano_songs = self._piano_load_songs()
        self._piano_install_builtin()
        prm = self._piano_params()

        card = QFrame()
        card.setObjectName("setCard")
        h = QHBoxLayout(card)
        h.setContentsMargins(20, 16, 18, 16)
        h.setSpacing(18)

        # ── 左：曲库 ──────────────────────────────
        lw = QWidget()
        lw.setFixedWidth(306)
        lc = QVBoxLayout(lw)
        lc.setContentsMargins(0, 0, 0, 0)
        lc.setSpacing(8)

        r0 = QHBoxLayout()
        r0.setSpacing(8)
        t = QLabel("自动弹奏")
        t.setObjectName("setCardTitle")
        r0.addWidget(t)
        r0.addStretch(1)
        btn_imp = QPushButton("导入 MIDI")
        btn_imp.setObjectName("charBtn")
        btn_imp.setCursor(Qt.PointingHandCursor)
        btn_imp.setFixedSize(104, 30)
        btn_imp.setToolTip("导入 .mid / .midi，自动换算成游戏按键")
        btn_imp.clicked.connect(self.piano_import)
        r0.addWidget(btn_imp)
        lc.addLayout(r0)

        # 注入方式提示：装了 DD 虚拟键鼠驱动就自动隐藏；没装/驱动没起来才出现，
        # 同时给「安装驱动」入口（游戏提权拦了系统按键时再加「以管理员重启」）。
        self.piano_inj_bar = QFrame()
        self.piano_inj_bar.setObjectName('pzEqRow')
        ab = QHBoxLayout(self.piano_inj_bar)
        ab.setContentsMargins(8, 4, 8, 4)
        ab.setSpacing(6)
        self.piano_inj_lb = QLabel("")
        self.piano_inj_lb.setObjectName('charHint')
        self.piano_inj_lb.setWordWrap(True)
        ab.addWidget(self.piano_inj_lb, 1)
        self.btn_piano_dd = _h().SolidPillButton("安装虚拟键鼠驱动")
        self.btn_piano_dd.setFixedHeight(26)
        self.btn_piano_dd.setToolTip(
            "安装 DD 虚拟 HID 键鼠驱动（只需一次，需在 UAC 窗口点「是」）。"
            "装好后游戏不会再过滤弹奏按键，装完重启本软件生效。")
        self.btn_piano_dd.clicked.connect(self._piano_install_dd)
        ab.addWidget(self.btn_piano_dd)
        self.btn_piano_admin = _h().SolidPillButton("以管理员重启")
        self.btn_piano_admin.setFixedHeight(26)
        self.btn_piano_admin.setToolTip("重启本程序并请求管理员权限，让系统按键能发给提权的游戏")
        self.btn_piano_admin.clicked.connect(self._piano_restart_admin)
        ab.addWidget(self.btn_piano_admin)
        self.piano_inj_bar.setVisible(False)
        lc.addWidget(self.piano_inj_bar)

        self.piano_search = QLineEdit()
        self.piano_search.setObjectName("charInput")
        self.piano_search.setPlaceholderText("搜索曲名…")
        self.piano_search.setFixedHeight(32)
        self.piano_search.textChanged.connect(self._piano_fill_list)
        lc.addWidget(self.piano_search)

        self.piano_list = QListWidget()
        self.piano_list.setObjectName("charMgrList")
        self.piano_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.piano_list.customContextMenuRequested.connect(self._piano_menu)
        self.piano_list.currentItemChanged.connect(self._piano_pick)
        lc.addWidget(self.piano_list, 1)

        frow = QHBoxLayout()
        frow.setSpacing(6)
        self.piano_count = QLabel("0 首")
        self.piano_count.setObjectName("charHint")
        frow.addWidget(self.piano_count)
        frow.addStretch(1)
        btn_dir = QPushButton("曲库目录")
        btn_dir.setObjectName("linkBtn")
        btn_dir.setCursor(Qt.PointingHandCursor)
        btn_dir.setFixedHeight(24)
        btn_dir.clicked.connect(self._piano_open_dir)
        frow.addWidget(btn_dir)
        lc.addLayout(frow)
        h.addWidget(lw)

        # ── 右：曲目 / 参数 / 铺面 / 控制 ──────────
        rw = QWidget()
        rc = QVBoxLayout(rw)
        rc.setContentsMargins(0, 0, 0, 0)
        rc.setSpacing(8)

        trow = QHBoxLayout()
        trow.setSpacing(8)
        self.piano_title = QLabel("还没有曲目")
        self.piano_title.setObjectName("setCardTitle")
        trow.addWidget(self.piano_title, 1)
        self.piano_meta = QLabel("")
        self.piano_meta.setObjectName("charHint")
        trow.addWidget(self.piano_meta)
        b_src = self._src_link(Piano.POST_URL, "")
        self.btn_piano_src = b_src
        trow.addWidget(b_src)
        rc.addLayout(trow)

        prow = QHBoxLayout()
        prow.setSpacing(8)
        # 2026-11-30：这行 5 个下拉原本固定宽累加 598px，ink 窗口只有 1120
        # 宽、参数区放不下，最右的音轨框被挤出窗口 61px，「全部音轨（推荐）」
        # 右括号和箭头被切掉。整体收窄并把间距 12→8，保证 1120 下也不溢出；
        # 音轨框 160 - 左右 padding(42) = 118px avail，14px 字「全部音轨（推荐）」
        # 实测 112px，放得下且箭头完整；1120 窗口下右边缘留 ~11px 余量。
        self.sel_piano_trans = _h().SelectBox(
            [(str(k), ("%+d 半音" % k) if k else "不移调", None)
             for k in PIANO_TRANSPOSES],
            value=str(prm["transpose"]), width=92)
        self.sel_piano_oct = _h().SelectBox(
            [("on", "自动落进音域", None), ("off", "按原音高", None)],
            value="on" if prm["auto_octave"] else "off", width=108)
        def _spd(v):
            return "原速" if abs(v - 1.0) < 1e-6 else ("%gx" % v)

        self.sel_piano_speed = _h().SelectBox(
            [(str(s), _spd(s), None)
             for s in PIANO_SPEEDS],
            value=str(prm["speed"]), width=76)
        self.sel_piano_gap = _h().SelectBox(
            [(str(g), "%d ms" % g, None) for g in PIANO_GAPS],
            value=str(prm["chord_gap"]), width=80)
        self.sel_piano_track = _h().SelectBox(
            [("all", "全部音轨", None)], value=str(prm["track"]), width=160)

        for lab, w in (("移调", self.sel_piano_trans), ("音域", self.sel_piano_oct),
                       ("速度", self.sel_piano_speed), ("键间隔", self.sel_piano_gap),
                       ("音轨", self.sel_piano_track)):
            box = QVBoxLayout()
            box.setSpacing(3)
            lb = QLabel(lab)
            lb.setObjectName("charRole")
            box.addWidget(lb)
            box.addWidget(w)
            prow.addLayout(box)
        prow.addStretch(1)
        rc.addLayout(prow)

        for w in (self.sel_piano_trans, self.sel_piano_oct, self.sel_piano_speed,
                  self.sel_piano_gap, self.sel_piano_track):
            w.changed.connect(self._piano_param_changed)

        self.piano_stat = QLabel("—")
        self.piano_stat.setObjectName("charHint")
        rc.addWidget(self.piano_stat)

        self.piano_roll = PianoRoll()
        rc.addWidget(self.piano_roll, 1)

        ctl = QHBoxLayout()
        ctl.setSpacing(10)
        self.btn_piano_play = QPushButton(" 开始演奏")
        self.btn_piano_play.setObjectName("heroBtn")
        self.btn_piano_play.setCursor(Qt.PointingHandCursor)
        self.btn_piano_play.setFixedSize(140, 42)
        self.btn_piano_play.setIcon(QIcon(_h().glyph_pixmap("play", QColor("#FFFFFF"), 14)))
        self.btn_piano_play.setIconSize(QSize(14, 14))
        self.btn_piano_play.clicked.connect(self.piano_start)
        ctl.addWidget(self.btn_piano_play)

        self.btn_piano_stop = QPushButton(" 停止")
        self.btn_piano_stop.setObjectName("secBtn")
        self.btn_piano_stop.setCursor(Qt.PointingHandCursor)
        self.btn_piano_stop.setFixedSize(92, 42)
        self.btn_piano_stop.setEnabled(False)
        self.btn_piano_stop.clicked.connect(self.piano_stop)
        ctl.addWidget(self.btn_piano_stop)

        self.piano_status = QLabel("就绪 · ESC 停止")
        self.piano_status.setObjectName("charHint")
        self.piano_status.setWordWrap(True)
        ctl.addWidget(self.piano_status, 1)

        self.piano_clock = QLabel("0:00 / 0:00")
        self.piano_clock.setObjectName("charHint")
        ctl.addWidget(self.piano_clock)
        rc.addLayout(ctl)

        self.piano_bar = _h().BoxBar()
        rc.addWidget(self.piano_bar)

        h.addWidget(rw, 1)
        v.addWidget(card, 1)

        self._piano_fill_list()
        return pg

    def _piano_fill_list(self):
        if not hasattr(self, "piano_list"):
            return
        q = (self.piano_search.text() or "").strip().lower()
        keep = self._piano_sel
        self.piano_list.blockSignals(True)
        self.piano_list.clear()
        shown = 0
        for s in self._piano_songs:
            if q and q not in str(s.get("name", "")).lower():
                continue
            dur = s.get("duration")
            text = str(s.get("name") or s.get("file"))
            if dur:
                text += "    " + _h().fmt_clock(dur)
            it = QListWidgetItem(text)
            it.setData(Qt.UserRole, s.get("id"))
            self.piano_list.addItem(it)
            shown += 1
            if s.get("id") == keep:
                self.piano_list.setCurrentItem(it)
        self.piano_list.blockSignals(False)
        # 刷新后列表选中项可能没变（信号被屏蔽掉了），这里补一次载入
        cur = self.piano_list.currentItem()
        if cur is not None and cur.data(Qt.UserRole) != self._piano_loaded:
            self._piano_pick(cur)
        nb = sum(1 for s in self._piano_songs if s.get("builtin"))
        txt = "%d 首" % len(self._piano_songs)
        if nb and nb < len(self._piano_songs):
            txt += "（内置 %d）" % nb
        self.piano_count.setText(txt + ("（筛出 %d）" % shown if q else ""))

    def _piano_song_by_id(self, sid):
        for s in self._piano_songs:
            if s.get("id") == sid:
                return s
        return None

    def _piano_pick(self, cur, _prev=None):
        if cur is None:
            return
        sid = cur.data(Qt.UserRole)
        song = self._piano_song_by_id(sid)
        if not song:
            return
        self._piano_sel = sid
        self._piano_loaded = sid
        _d, mid = self._piano_dirs()
        path = mid / str(song["file"])
        try:
            info = Piano.parse_midi(str(path))
        except Exception as exc:
            self._piano_song = None
            self._piano_events = None
            self.piano_title.setText(str(song.get("name") or song["file"]))
            self.piano_meta.setText("")
            self.piano_stat.setText("解析失败：%s" % exc)
            self.piano_roll.set_song([], 0)
            return
        self._piano_song = info
        self.piano_title.setText(str(song.get("name") or info["name"]))
        # 音轨下拉按文件重建
        items = [("all", "全部音轨（推荐）", None)]
        for tr in info["tracks"]:
            if tr["notes"]:
                items.append((str(tr["index"]),
                              "%d · %s（%d 音）" % (tr["index"], tr["name"][:10], tr["notes"]),
                              None))
        self.sel_piano_track.set_items(items, value="all")
        self.piano_meta.setText("%s · %d 个音 · BPM %s"
                                % (_h().fmt_clock(info["duration"]), len(info["notes"]),
                                   ("%.0f" % info["bpm"])))
        self._piano_rebuild()
        self._piano_log("已载入 %s（%d 个音）" % (self.piano_title.text(), len(info["notes"])))

    def _piano_param_changed(self, *_a):
        self._piano_save_params()
        self._piano_rebuild()

    def _piano_rebuild(self):
        if not self._piano_song:
            self.piano_stat.setText("—")
            self.piano_roll.set_song([], 0)
            self.piano_bar.set_value(0)
            self.piano_clock.setText("0:00 / 0:00")
            self.btn_piano_play.setEnabled(False)
            return
        trk = self.sel_piano_track.value
        tracks = None if trk in (None, "all") else {int(trk)}
        ev = Piano.build_events(
            self._piano_song["notes"],
            transpose=int(self.sel_piano_trans.value),
            speed=float(self.sel_piano_speed.value),
            tracks=tracks,
            chord_gap_ms=int(self.sel_piano_gap.value),
            auto_octave=self.sel_piano_oct.value == "on")
        self._piano_events = ev
        self.piano_stat.setText(
            "可弹 %d 个音 · 按键 %d 次 · 演奏时长 %s%s"
            % (ev["notes"], ev["presses"], _h().fmt_clock(ev["duration"]),
               ("　·　%d 个音超出音域已跳过" % ev["skipped"]) if ev["skipped"] else ""))
        # 铺面按实际发声的音（已移调、已落进音域）重画
        total = int(self.sel_piano_trans.value) + int(ev["shift"])
        shown = [{"start": n["start"] / float(self.sel_piano_speed.value),
                  "dur": max(0.04, n["dur"]) / float(self.sel_piano_speed.value),
                  "pitch": n["pitch"] + total}
                 for n in self._piano_song["notes"]
                 if (not tracks or n["track"] in tracks)
                 and Piano.LOW_PITCH <= n["pitch"] + total <= Piano.HIGH_PITCH]
        self.piano_roll.set_song(shown, ev["duration"])
        self.piano_bar.set_value(0)
        self.piano_clock.setText("0:00 / " + _h().fmt_clock(ev["duration"]))
        self.btn_piano_play.setEnabled(bool(ev["events"]))

    def piano_import(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择 MIDI 文件", "", "MIDI 文件 (*.mid *.midi)")
        if not files:
            return
        _d, mid = self._piano_dirs()
        added = 0
        for src in files:
            try:
                name = Path(src).stem
                target = mid / Path(src).name
                k = 1
                while target.exists():
                    target = mid / ("%s_%d%s" % (name, k, Path(src).suffix))
                    k += 1
                shutil.copy2(src, target)
                dur = 0.0
                try:
                    dur = Piano.parse_midi(str(target))["duration"]
                except Exception:
                    pass
                self._piano_songs.append({
                    "id": "%d%03d" % (int(time.time() * 1000), k),
                    "name": name, "file": target.name,
                    "duration": round(dur, 2),
                    "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
                })
                added += 1
            except Exception as exc:
                self._piano_log("导入失败：%s（%s）" % (Path(src).name, exc))
        if added:
            self._piano_save_songs()
            self._piano_sel = self._piano_songs[-1]["id"]
            self._piano_fill_list()
            self._piano_log("已导入 %d 首" % added)

    def _piano_menu(self, pos):
        it = self.piano_list.itemAt(pos)
        if it is None:
            return
        sid = it.data(Qt.UserRole)
        song = self._piano_song_by_id(sid)
        if not song:
            return
        m = QMenu(self)
        if _h().LIGHT_UI["on"]:
            m.setStyleSheet(
                "QMenu{background:#FBF9F4;border:1px solid rgba(0,0,0,0.12);"
                "border-radius:9px;padding:6px;}"
                "QMenu::item{color:#2A3340;font-size:12px;padding:7px 18px 7px 10px;"
                "border-radius:6px;}"
                "QMenu::item:selected{background:rgba(44,184,160,0.16);color:#16232E;}")
        else:
            m.setStyleSheet(
                "QMenu{background:#161B25;border:1px solid rgba(255,255,255,0.11);"
                "border-radius:9px;padding:6px;}"
                "QMenu::item{color:#C6D1E0;font-size:12px;padding:7px 18px 7px 10px;"
                "border-radius:6px;}"
                "QMenu::item:selected{background:rgba(10,132,255,0.26);color:#EEF3FA;}")
        _h().round_popup(m)
        a_ren = m.addAction("重命名")
        a_re = m.addAction("重新换算")
        a_open = m.addAction("在文件夹中显示")
        m.addSeparator()
        a_del = m.addAction("删除（含文件）")
        act = m.exec(self.piano_list.viewport().mapToGlobal(pos))
        if act == a_ren:
            name, ok = QInputDialog.getText(self, "重命名", "曲名：", text=str(song["name"]))
            if ok and name.strip():
                song["name"] = name.strip()
                self._piano_save_songs()
                self._piano_fill_list()
        elif act == a_del:
            if QMessageBox.question(
                    self, "删除曲目",
                    "从曲库删掉「%s」？\n（midi 文件也会一起删）" % song["name"],
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                _d, mid = self._piano_dirs()
                try:
                    (mid / str(song["file"])).unlink()
                except OSError:
                    pass
                self._piano_songs = [s for s in self._piano_songs if s.get("id") != sid]
                self._piano_sel = None
                self._piano_loaded = None
                self._piano_save_songs()
                self._piano_fill_list()
                self._piano_song = None
                self._piano_events = None
                self.piano_title.setText("还没有曲目")
                self.piano_meta.setText("")
                self._piano_rebuild()
        elif act == a_re:
            self._piano_pick(self.piano_list.itemAt(pos))
        elif act == a_open:
            _d, mid = self._piano_dirs()
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(mid / str(song["file"]))))

    def _piano_open_dir(self):
        d, _mid = self._piano_dirs()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _piano_demo(self):
        """截图用的假曲库：一段五声音阶小样，不读任何真实 MIDI"""
        mel = [(72, 0.5), (74, 0.5), (76, 0.5), (79, 1.0), (76, 0.5), (74, 0.5),
               (72, 1.0), (67, 0.5), (69, 0.5), (72, 1.5)]
        notes = []
        t = 0.0
        for rnd in range(3):
            for pitch, dur in mel:
                notes.append({"start": round(t, 3), "dur": dur, "pitch": pitch,
                              "track": 0, "ch": 0})
                t += dur + (0.0 if dur > 0.9 else 0.02)
            for chord in ((48, 60, 64), (53, 65, 69), (55, 67, 71)):
                notes.append({"start": round(t, 3), "dur": 0.8, "pitch": chord[rnd],
                              "track": 1, "ch": 1})
                t += 1.2
        self._piano_songs = [
            {"id": "demo1", "name": "示例 · 五声音阶", "file": "demo1.mid",
             "duration": round(t, 2)},
            {"id": "demo2", "name": "示例 · 沧海一声笑", "file": "demo2.mid", "duration": 96.4},
            {"id": "demo3", "name": "示例 · 琴师", "file": "demo3.mid", "duration": 142.8},
        ]
        self._piano_sel = "demo1"
        self._piano_fill_list()
        self._piano_song = {"notes": notes, "duration": round(t, 3),
                            "tracks": [{"index": 0, "name": "主旋律", "notes": len(notes)},
                                       {"index": 1, "name": "和弦", "notes": 9}],
                            "bpm": 120.0}
        self.piano_title.setText("示例 · 五声音阶")
        self.piano_meta.setText("%s · %d 个音 · BPM 120"
                                % (_h().fmt_clock(t), len(notes)))
        self.sel_piano_track.set_items(
            [("all", "全部音轨（推荐）", None),
             ("0", "0 · 主旋律（%d 音）" % len(notes), None),
             ("1", "1 · 和弦（9 音）", None)], value="all")
        self._piano_rebuild()
        self._piano_tick(round(t * 0.35, 1))
        self._piano_log("演示数据 · 未读取任何 MIDI 文件")

    def _piano_log(self, text):
        if hasattr(self, "piano_status"):
            self.piano_status.setText(text)

    # ── 自动弹奏：演奏控制 ───────────────────────────
    def _piano_restart_admin(self):
        """以管理员权限重启本程序（UIPI：游戏提权时普通进程按键发不进去）"""
        exe = sys.executable
        if jx3_updater.is_frozen():
            params = ""
        else:
            params = '"%s"' % os.path.abspath(_h().__file__)
        try:
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe,
                                                     params, None, 1)
        except Exception:
            rc = 0
        if rc <= 32:
            _h().notify(self, "需要授权", "请在弹出的 UAC 窗口点「是」，程序才会以管理员重启。", "info")
            return
        QApplication.instance().quit()

    def _piano_refresh_inject(self):
        """按当前注入后端刷新弹奏页提示条：DD 可用就整条藏掉，不打扰"""
        if not hasattr(self, "piano_inj_bar"):
            return
        ok, _msg = Piano.dd_ready()
        if ok:
            self.piano_inj_bar.setVisible(False)
            return
        try:
            blocked = Piano.input_blocked_by_uipI()
        except Exception:
            blocked = False
        if blocked:
            self.piano_inj_lb.setText(
                "还没装虚拟键鼠驱动，而游戏以管理员运行，系统按键会被直接拦掉。"
                "装一次驱动就能绕开（推荐），或点「以管理员重启」。")
        else:
            self.piano_inj_lb.setText(
                "还没装虚拟键鼠驱动，现在只能发系统按键，游戏可能过滤这类注入。"
                "装一次驱动就能稳定弹奏。")
        self.btn_piano_dd.setVisible(True)
        self.btn_piano_admin.setVisible(bool(blocked))
        self.piano_inj_bar.setVisible(True)

    def _piano_install_dd(self):
        """装 DD 虚拟键鼠驱动（官方签名驱动，提权后由 ddc.exe 安装）"""
        ok, msg = Piano.install_dd_driver()
        self._piano_log(("🔧 " if ok else "⚠ ") + msg)
        if ok and hasattr(self, "piano_inj_lb"):
            self.piano_inj_lb.setText(
                "驱动安装已经启动：在 UAC 窗口点「是」，等安装程序跑完，"
                "然后重启本软件就能用 DD 驱动弹奏了。")

    def piano_start(self):
        if self._piano_thread is not None and self._piano_thread.isRunning():
            return
        if not self._piano_events or not self._piano_events.get("events"):
            self._piano_log("没有可弹的音符：换个音轨或改移调再试")
            return
        pid, _exe = Piano.jx3_process()
        if not pid:
            self._piano_log("没检测到剑三客户端（JX3ClientX64.exe），先开游戏再点开始")
            return
        # 注入后端：优先 DD 驱动（按键在系统看来是真实键盘发的，游戏过滤不掉），
        # 没装驱动才退回 SendInput（提权游戏会拦）
        dd_ok, dd_msg = Piano.dd_ready()
        self._piano_refresh_inject()
        if dd_ok:
            self._piano_log("🔧 注入方式：DD 虚拟键鼠驱动")
        else:
            self._piano_log("⚠ 没装虚拟键鼠驱动（%s），先退回系统按键；"
                            "游戏里没反应就点上方「安装虚拟键鼠驱动」" % dd_msg)
        self._piano_thread = PianoPlayThread(
            self._piano_events["events"],
            chord_gap_ms=int(self.sel_piano_gap.value),
            hold_ms=45, countdown=3.0, require_pid=pid,
            backend=("dd" if dd_ok else None))
        self._piano_thread.sig_log.connect(self._piano_log)
        self._piano_thread.sig_tick.connect(self._piano_tick)
        self._piano_thread.sig_done.connect(self._piano_done)
        self.btn_piano_play.setEnabled(False)
        self.btn_piano_stop.setEnabled(True)
        self.piano_bar.set_value(0)
        self._piano_log("3 秒后开始，请切到游戏窗口…")
        self._piano_thread.start()

    def piano_stop(self):
        if self._piano_thread is not None:
            self._piano_thread.stop()
            self._piano_log("正在停止…（也可在游戏里按 ESC）")

    def _piano_tick(self, sec):
        total = (self._piano_events or {}).get("duration") or 0.0
        self.piano_roll.set_playhead(sec)
        self.piano_bar.set_value(sec / total if total else 0)
        self.piano_clock.setText("%s / %s" % (_h().fmt_clock(sec), _h().fmt_clock(total)))

    def _piano_done(self, ok, msg):
        self.btn_piano_play.setEnabled(bool(self._piano_events and self._piano_events.get("events")))
        self.btn_piano_stop.setEnabled(False)
        if ok:
            self.piano_bar.set_value(1.0)
            self._piano_log("演奏完成")
        else:
            self.piano_bar.set_value(0)
            self.piano_roll.set_playhead(0)
            self._piano_log(msg or "已停止")
        self.piano_clock.setText("0:00 / " + _h().fmt_clock(
            (self._piano_events or {}).get("duration") or 0))
