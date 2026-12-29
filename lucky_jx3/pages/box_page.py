# -*- coding: utf-8 -*-
"""配装盒 / 物品查询页面 Mixin 与专属弹窗（拆分自 jx3_keymover.py）。"""
from pathlib import Path
import html
import json
import math
import os
import re
import time

from PySide6.QtCore import QRect
from PySide6.QtCore import QRectF
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QFont
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QPainter
from PySide6.QtGui import QPainterPath
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QButtonGroup
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QMenu
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QStackedWidget
from PySide6.QtWidgets import QTextBrowser
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件与工具函数。"""
    global _HOST
    _HOST = mod


def _host_mod():
    return _HOST


class BoxItemDialog(QDialog):
    """点物品弹出：内容照魔盒物品页排版，外壳跟软件其它弹窗一个做法。

    2026-12-14 v1.14 重做。上一版字段是自己拼的，颜色也没对上（用户：「和网页
    这个不像」）。这一版整页照魔盒/游戏物品页：
      名称按品质着色 → 不可交易/唯一/类型/需求 → 家具的装修评分 →
      居中图标或家具大图 → 品质等级 → 描述（黄）→ 属性（绿/内联色）→
      精炼等级 → 获取途径（橙标题 + 黄分组 + 绿箭头）→ 摆放上限 → 攻略补充。
    同名多改款（赤珠飞电·疾风…）在标题下给一排按钮，点了原地换内容。
    """

    _PAD = 7                     # 给自绘阴影留的边（2026-12-15 整体收紧）
    _W = 400                     # 卡片宽度（照魔盒物品页的紧凑窄条）

    def __init__(self, d, parent=None):
        super().__init__(parent)
        self._d = d or {}
        self._drag = None
        # 2026-12-17：改用 Qt.Popup | Qt.FramelessWindowHint（同筛选弹层）：
        # - 点击弹窗内任何区域（含空白处、正文、拖拽、在魔盒查看）都不关闭；
        # - 点击弹窗外任意区域立即关闭且不触发 Windows 模态蜂鸣；
        # - Esc / 右上角「关闭」/ 切走窗口同样自动关闭，无需在 QApplication 上挂全局 eventFilter。
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle("物品详情")
        self.setStyleSheet("QLabel{background:transparent;border:0;}")

        pw = self._PAD
        outer = QVBoxLayout(self)
        outer.setContentsMargins(pw, pw, pw, pw)
        outer.setSpacing(0)
        wrap = QVBoxLayout()
        wrap.setContentsMargins(10, 7, 10, 7)
        wrap.setSpacing(4)
        outer.addLayout(wrap)

        # ── 顶行：名称（品质色）+ 关闭 ────────────────────────────────
        # 关闭用 U+00D7「×」：本机字库没有 U+2715「✕」，会画成空白（用户
        # 反馈过「关不了」）。
        head = QHBoxLayout()
        head.setSpacing(8)
        head.setContentsMargins(0, 0, 0, 0)
        self.lb_name = QLabel()
        self.lb_name.setTextFormat(Qt.RichText)
        head.addWidget(self.lb_name, 1)
        self._btn_close = _host_mod()._make_dialog_close_btn(self.reject, "关闭（Esc）")
        head.addWidget(self._btn_close, 0, Qt.AlignTop)
        wrap.addLayout(head)

        # 改款按钮行已按用户要求整个删除（2026-12-15）；同名一族不再提供
        # 卡内切换，仍可从详情查询里选中其中一件。

        # ── 正文：一个富文本控件整页排（照网页那套行内样式） ──────────
        self.body = QTextBrowser(self)
        self.body.setFrameShape(QFrame.NoFrame)
        self.body.setOpenExternalLinks(False)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.body.setStyleSheet(
            "QTextBrowser{background:transparent;border:0;"
            "selection-background-color:#4A6A64;}"
            "QScrollBar:vertical{background:transparent;width:8px;margin:0;}"
            "QScrollBar::handle:vertical{background:#4E6B66;border-radius:4px;"
            "min-height:26px;}"
            "QScrollBar::handle:vertical:hover{background:#628C85;}"
            "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;"
            "border:0;background:transparent;}"
            "QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{"
            "background:transparent;}")
        self.body.viewport().setStyleSheet("background:transparent;")
        self.body.viewport().setAutoFillBackground(False)
        # 行距/字号：Qt 富文本不支持 line-height，行高跟着默认字体走。不钉死这里
        # 会继承软件主窗体的大字号，每一行都拖出十几像素的缝（第一版截图就是）。
        _bdoc = self.body.document()
        _bdoc.setDocumentMargin(0)
        _bf = QFont("Microsoft YaHei UI")
        _bf.setPixelSize(12)
        _bdoc.setDefaultFont(_bf)
        wrap.addWidget(self.body, 1)

        # ── 底行：查改款/魔盒按钮 + 关闭 ──────────────────────────────
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.btn_box = QPushButton("在魔盒查看")
        self.btn_box.setFixedHeight(23)
        self.btn_box.setCursor(Qt.PointingHandCursor)
        self.btn_box.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,0.07);border:1px solid "
            "rgba(255,255,255,0.16);border-radius:5px;color:#9FD3FF;"
            "font-size:12px;padding:0 12px;}"
            "QPushButton:hover{background:rgba(90,160,220,0.22);"
            "border-color:#5A90C8;color:#CFE8FF;}")
        self.btn_box.clicked.connect(self._open_web)
        # 用户要求：魔盒链接按钮放右下角
        foot.addStretch(1)
        foot.addWidget(self.btn_box, 0, Qt.AlignRight)
        wrap.addLayout(foot)

        scr = (parent.screen() if parent is not None else None) \
            or QGuiApplication.primaryScreen()
        self._area = (scr.availableGeometry() if scr is not None
                      else QRect(0, 0, 1920, 1080))
        self.setFixedWidth(self._W)
        self._load(self._d)
        self._center_on_parent(parent)

    def _cleanup_filters(self):
        """关闭/隐藏时摘掉关闭按钮的尺寸监听过滤器。"""
        btn = getattr(self, "_btn_close", None)
        if btn is not None and hasattr(btn, "detach"):
            btn.detach()

    # ── 内容渲染 ──────────────────────────────────────────────────────
    def _load(self, d):
        """填一张详情卡（尺寸按内容算）"""
        self._cur = d or {}
        q = 0
        try:
            q = int(self._cur.get("quality") or 0)
        except Exception:
            q = 0
        self.lb_name.setText(
            '<span style="color:%s;font-size:14px;font-weight:bold;">%s</span>'
            % (_host_mod().BOX_QCOL.get(q, "#FFFFFF"), html.escape(str(self._cur.get("name") or ""))))
        sid = str(self._cur.get("id") or "")
        self.btn_box.setVisible(bool(sid))
        if sid:
            url = "https://www.jx3box.com/item/view/%s" % sid
            self.btn_box.setToolTip(url + "\n点击用浏览器打开")
        self.body.setHtml(self._html(self._cur))
        self._fit_height()

    def _html(self, d):
        """整张卡 → HTML。一段一行，行距靠段落下边距控制（Qt 不认 line-height）"""
        out = []

        def _p(txt, color=_host_mod().BOX_FG, size=12, bold=False, indent=0, mb=2,
               lh="135%"):
            # Qt 富文本认 margin-top/bottom 与 line-height（简写不认），行距就靠
            # 这两个撑——不支持的话每行会挤成 17px，跟魔盒页那种疏排差很远
            st = ("margin:0 0 %dpx 0;line-height:%s;color:%s;font-size:%dpx;"
                  % (mb, lh, color, size))
            if bold:
                st += "font-weight:bold;"
            if indent:
                st += "margin-left:%dpx;" % indent
            return '<p style="%s">%s</p>' % (st, txt)

        # ① 绑定 / 唯一 / 类型 / 家具装修评分 / 需求
        if d.get("bind"):
            out.append(_p(html.escape(str(d["bind"]))))
        if d.get("unique"):
            out.append(_p("唯一"))
        if d.get("type"):
            out.append(_p(html.escape(str(d["type"]))))
        furn = d.get("furn") or {}
        rec = str(furn.get("record") or "").strip()
        if rec and rec not in ("0", "-1"):
            out.append(_p("装修评分：&nbsp;%s" % html.escape(rec), _host_mod().BOX_GRN))
        for r in (d.get("reqs") or []):
            out.append(_p(html.escape(str(r))))

        # ② 图：只有家具留展示大图，挂件/宠物/坐骑/马具等一律不显示
        #    （2026-12-15 用户要求；家具判定用魔盒的 furniture_attributes）
        img = _host_mod()._box_img_file(d.get("img")) if (furn and d.get("img")) else ""
        if img:
            out.append('<p align="center" style="margin:3px 0 3px 0;'
                       'line-height:100%%;"><img src="%s" width="130" height="130"></p>'
                       % QUrl.fromLocalFile(img).toString())

        # ③ 品质等级 / 描述 / 属性（精炼等级不显示：挂件等物品没必要）
        if d.get("quality_level"):
            out.append(_p("品质等级%s" % d["quality_level"], _host_mod().BOX_YEL))
        if d.get("desc"):
            _desc = re.sub(r"\\+", "", str(d["desc"]))   # 清旧缓存里的残留反斜线
            out.append(_p(html.escape(_desc).replace("\n", "<br>"), _host_mod().BOX_YEL))
        for a in (d.get("attrs") or []):
            s = str((a or {}).get("html") if isinstance(a, dict) else (a or ""))
            # 魔盒物品页：普通属性（color=white）是正文白字，只有带内联颜色
            # 的技能块（速度·劲足 / 精饲 / 骑术）才是绿色
            green = "color:" in s
            out.append(_p(s, _host_mod().BOX_GRN if green else _host_mod().BOX_FG))

        # ④ 获取途径：橙标题 + 黄分组 + 绿箭头子项（缩进跟魔盒页一样）
        src = d.get("source") or []
        if src:
            out.append(_p("获取途径：", _host_mod().BOX_ORG, 12, True, mb=1))
            for g in src:
                if g.get("label"):
                    out.append(_p(html.escape(str(g["label"])), _host_mod().BOX_YEL, indent=12,
                                  mb=0))
                for ch in (g.get("children") or []):
                    out.append(_p("\u2192 " + html.escape(str(ch)), _host_mod().BOX_GRN,
                                  indent=12, mb=0))

        # ⑤ 摆放上限（家具）/ 攻略补充（灰）
        lim = str(furn.get("limit") or "").strip()
        if lim and lim not in ("0", "-1"):
            out.append(_p("摆放上限：&nbsp;%s" % html.escape(lim), mb=2))

        out.append('<p style="margin:0;font-size:4px;">&nbsp;</p>')
        # 字体已经在 document 上钉死，这里只兜一层正文色
        return '<div style="color:%s;">%s</div>' % (_host_mod().BOX_FG, "".join(out))

    def _fit_height(self):
        """高度按内容算：正文高了在卡内滚动，不把卡片撑出屏幕

        不能用 layout().sizeHint()——QTextBrowser 的 sizeHint 是文档自身高度，
        已经 setFixedHeight 了它照样按内容报，卡片底部会多出一大片空白。

        2026-12-15 闪退修复：show 之后排的 0ms 回调可能在弹窗已被销毁后才
        执行（连点挂件/快速关闭时）。先逐个查活，任何一个子控件失效就整体
        放弃，绝不让 RuntimeError 冒到 Qt 的事件循环里。
        """
        if not _host_mod()._qt_alive(self):
            return
        for w in (getattr(self, "body", None), getattr(self, "_btn_close", None),
                  getattr(self, "btn_box", None)):
            if not _host_mod()._qt_alive(w):
                return
        doc = self.body.document()
        # 宽度按卡片内宽直接算：没 show 之前 viewport 还是默认尺寸，用它量出来的
        # 高度会虚高一截（第一版卡片底部因此空了一大片）
        inner_w = self._W - self._PAD * 2 - 20 - 2
        doc.setTextWidth(max(120, inner_w))
        h_doc = int(math.ceil(doc.size().height())) + 2
        # 上下自绘边距 + wrap 内边距 + 标题行 + 底栏 + 2 处 4px 间距 + 余量。
        # 标题行高度取关闭按钮实际高度（自适应尺寸，可能 38 或 26）：以前写死
        # 20，小窗按钮 38 高时正文被挤下去，最后一行被「在魔盒查看」压住。
        hd = max(20, int(self._btn_close.height() or 20))
        foot_h = max(23, int(self.btn_box.height() or 23))
        chrome = self._PAD * 2 + 14 + hd + foot_h + 8 + 2
        max_body = max(140, min(980, int(self._area.height() * 0.92)) - chrome)
        h = min(h_doc, max_body)
        self.body.setFixedHeight(h)
        self.body.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if h_doc > max_body else Qt.ScrollBarAlwaysOff)
        self.setFixedHeight(max(160, min(chrome + h, self._area.height() - 40)))

    def showEvent(self, e):
        """show 之后 viewport 才是真宽度，按真实宽度再量一次高度（防底部空一截）"""
        super().showEvent(e)
        self._fit_height()
        # 关闭按钮在子控件 showEvent 里才按窗口尺寸缩到紧凑档，再算一遍高度。
        # 2026-12-15：用带查活的闭包替代裸 bound method——弹窗秒关后这个 0ms
        # 回调才会执行，直接调 self._fit_height 会打到已删对象导致闪退。
        self_ref = self

        def _deferred_fit():
            try:
                if _host_mod()._qt_alive(self_ref):
                    self_ref._fit_height()
            except Exception:       # noqa: BLE001  装饰性重排，出错也不能拖垮进程
                pass

        QTimer.singleShot(0, _deferred_fit)

    def hideEvent(self, e):
        self._cleanup_filters()
        super().hideEvent(e)

    def closeEvent(self, e):
        """关闭时摘掉过滤器（闪退修复）。"""
        self._cleanup_filters()
        super().closeEvent(e)

    def reject(self):
        self._cleanup_filters()
        super().reject()

    def _open_web(self):
        sid = str(self._cur.get("id") or "")
        if sid:
            QDesktopServices.openUrl(
                QUrl("https://www.jx3box.com/item/view/%s" % sid))

    def keyPressEvent(self, e):
        """Esc 关闭（无边框窗口拿不到系统菜单，键盘用户唯一的退出口）"""
        if e.key() in (Qt.Key_Escape,):
            self.reject()
            return
        super().keyPressEvent(e)

    def _center_on_parent(self, parent):
        """在主窗口正中偏上出现；父窗口不可用时退回屏幕正中"""
        area = self._area
        if parent is not None and parent.isVisible():
            base = parent.frameGeometry()
            x = base.center().x() - self.width() // 2
            y = base.top() + max(50, (base.height() - self.height()) // 3)
        else:
            x = area.center().x() - self.width() // 2
            y = area.top() + (area.height() - self.height()) // 3
        x = max(area.left() + 8, min(x, area.right() - self.width() - 8))
        y = max(area.top() + 8, min(y, area.bottom() - self.height() - 8))
        self.move(x, y)

    # ── 无边框卡片：自绘深青底 + 软阴影，按住空白处可拖走 ──
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        pw = self._PAD
        r = QRectF(self.rect()).adjusted(pw + 0.5, pw + 0.5,
                                         -pw - 0.5, -pw - 0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        for w, a in ((3.0, 20), (2.0, 30), (1.0, 44)):
            p.setPen(QPen(QColor(0, 0, 0, a), w))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        p.setPen(QPen(QColor(_host_mod().BOX_BD), 1))
        p.setBrush(QColor(_host_mod().BOX_BG))
        p.drawPath(path)
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)



class BoxPageMixin:
    """MainWindow BoxPageMixin 方法集合。"""

    def _box_role_avatar_url(self, role):
        """魔盒「资历宝典」角色卡的门派默认头像 URL（隐元秘鉴角色卡用）。

        规律（2026-12-21 对照魔盒 /pvx/achievements 前端脚本确认）：
        https://cdn.jx3box.com/design/avatar/xisai/<门派id>-<体型编码>.png
        门派 id 优先取魔盒角色 raw.mount（1天策 2万花 3纯阳 4七秀 5少林 6藏剑
        7丐帮 8明教 9五毒 10唐门 18苍云 19长歌 20霸刀 21蓬莱 22凌雪 23衍天
        24药宗 26刀宗 29万灵 38段氏 39无相），缺了按门派名反查；
        体型编码 成男1 / 成女2 / 正太5 / 萝莉6（旧 3/4 在 _char_body_cn 里已归一）。
        缺门派或体型时返回空串，由调用方退回本地兜底图。
        """
        role = role if isinstance(role, dict) else {}
        raw = role.get("raw")
        if not isinstance(raw, dict):
            raw = {}
        sid = ""
        mount = raw.get("mount")
        try:
            if mount is not None and str(mount).strip():
                sid = str(int(str(mount).strip()))
        except (TypeError, ValueError):
            sid = ""
        if not sid:
            sid = str(_host_mod().BOX_SCHOOL_ID.get(self._char_force_name(role), "") or "")
        bid = _host_mod().BOX_BODY_ID.get(self._char_body_cn(role), "")
        if not sid or not bid:
            return ""
        return _host_mod().BOX_XISAI_AVATAR_URL % (sid, bid)

    def _build_page_box(self):
        pg = QWidget()
        v = QVBoxLayout(pg)
        # 2026-12-21：页签改竖排在左侧、状态按钮下移到角色条右侧，顶部整行省掉，
        # 整体上提；边距/间距再收紧一点
        v.setContentsMargins(0, 4, 0, 0)
        v.setSpacing(4)

        # ach_icons / equip_icons 已在 __init__ 统一创建，避免跨页懒加载依赖顺序
        if not hasattr(self, "ach_icons"):
            self.ach_icons = _host_mod().IconCache(self)
            self.ach_icons.updated.connect(self._box_icon_arrived)
        if not hasattr(self, "equip_icons"):
            self.equip_icons = _host_mod().IconCache(self, subdir="equip_icon")
            self.equip_icons.updated.connect(self._equip_icon_arrived)

        # ── 页签：竖着一列放在各页分类栏左侧（2026-12-21 改；五甲页签恢复显示）──
        self.box_tabs = QButtonGroup(self)
        self.box_tabs.setExclusive(True)
        self.box_tab_btns = []
        self.box_tab_bar = QWidget()
        self.box_tab_bar.setObjectName("boxTabBar")
        tbv = QVBoxLayout(self.box_tab_bar)
        tbv.setContentsMargins(0, 0, 0, 0)
        tbv.setSpacing(6)
        for i, nm in enumerate(("成就", "五甲", "奖励", "对比", "资历榜")):
            # 字也竖排（每个字一行），按钮窄条竖着排成一列
            b = _host_mod().BoxTab("\n".join(nm))
            b.setObjectName("boxTab")
            b.setFixedSize(30, 74)   # 就是把原来横着的 74×30 框竖过来
            self.box_tabs.addButton(b, i)
            self.box_tab_btns.append(b)
            tbv.addWidget(b)
        tbv.addStretch(1)
        self.box_tab_btns[0].setChecked(True)
        self.box_tabs.idClicked.connect(self._box_tab_changed)

        # 状态 + 刷新 / 魔盒原站：从顶栏挪到角色条最右侧（2026-12-21），
        # 数据就绪单独一行，刷新和魔盒原站一行
        self.box_dot = QLabel()
        self.box_dot.setFixedSize(7, 7)
        self.box_dot.setStyleSheet("background:#6E788C;border-radius:3px;")
        self.box_state = QLabel("未连接")
        self.box_state.setStyleSheet("color:#7C879B;font-size:10.5px;")
        self.box_state.setFixedWidth(158)

        self.btn_box_refresh = QPushButton("刷新")
        self.btn_box_refresh.setObjectName("miniBtn")
        self.btn_box_refresh.setCursor(Qt.PointingHandCursor)
        # 和右边「魔盒原站」同高，这组按钮才是一条线
        self.btn_box_refresh.setFixedSize(54, _host_mod().MainWindow.SRC_BTN_H)
        self.btn_box_refresh.setEnabled(False)
        self.btn_box_refresh.clicked.connect(lambda: self.box_connect())
        self.btn_box_connect = self._src_link(_host_mod().BOX_ACH_URL, "")
        self.btn_box_connect.setText(" 资历宝典")

        side = QWidget()
        sv = QVBoxLayout(side)
        sv.setContentsMargins(0, 0, 0, 0)
        sv.setSpacing(5)
        sr1 = QHBoxLayout()
        sr1.setContentsMargins(0, 0, 0, 0)
        sr1.setSpacing(5)
        sr1.addWidget(self.box_dot)
        sr1.addWidget(self.box_state)
        sr2 = QHBoxLayout()
        sr2.setContentsMargins(0, 0, 0, 0)
        sr2.setSpacing(6)
        sr2.addStretch(1)
        sr2.addWidget(self.btn_box_refresh)
        sr2.addWidget(self.btn_box_connect)
        sv.addLayout(sr1)
        sv.addLayout(sr2)
        side_holder = QWidget()
        shv = QVBoxLayout(side_holder)
        shv.setContentsMargins(0, 0, 0, 0)
        shv.addStretch(1)
        shv.addWidget(side)
        shv.addStretch(1)
        side_holder.setFixedWidth(170)

        # 角色：只显示当前这一个，右边「切换角色」按钮换号
        self.role_wall = _host_mod().RoleWall(avatar_resolver=self._ach_role_avatar)
        self.role_wall.picked.connect(self._box_pick_role)
        self.role_wall.ctx.connect(self._box_role_menu)
        self.role_wall.menu_action.connect(self._box_role_action)
        self.role_wall.tier_picked.connect(self._box_tier_pick)
        self.role_wall.hide()

        # 角色卡 + 三栏总览 + 最右状态/按钮 排一行
        head_row = QHBoxLayout()
        head_row.setContentsMargins(0, 0, 12, 0)
        head_row.setSpacing(10)
        head_row.addWidget(self.role_wall, 1)
        head_row.addWidget(side_holder, 0)
        v.addLayout(head_row)

        self.box_stack = QStackedWidget()
        self.box_stack.addWidget(self._build_pane_ach())
        self.box_stack.addWidget(self._build_pane_wujia())
        self.box_stack.addWidget(self._build_pane_reward())
        # 2026-12-21：资历对比（对齐魔盒 /pvx/achievements/compare），入口在左侧页签「资历榜」上面
        self.box_stack.addWidget(self._build_pane_cmp())
        # 资历榜：原来在左侧导航单独一页，按用户要求挪到这排页签最后一格
        self.page_rank = self._build_page_rank()
        self.box_stack.addWidget(self.page_rank)
        # 竖排页签 + 内容
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        body.addWidget(self.box_tab_bar, 0)
        body.addWidget(self.box_stack, 1)
        v.addLayout(body, 1)

        # 状态（保留懒加载前由角色页 / demo 预先写入的状态，避免被覆盖清零）
        self.box_token = getattr(self, "box_token", "") or ""
        self.box_roles = list(getattr(self, "box_roles", None) or [])
        self.box_role = getattr(self, "box_role", None)
        self._box_pending = None        # 读的时候点了别的角色，排队等这一轮读完
        # 角色卡片墙：本地隐藏的角色 + 各角色资历快照（下次打开秒显）
        self.box_hide_roles = set(str(x) for x in (self.cfg.get("box_hide_roles") or []))
        if not isinstance(getattr(self, "box_role_stats", None), dict) or not self.box_role_stats:
            self.box_role_stats = dict(self.cfg.get("box_role_stats") or {})
        self.box_role_done = getattr(self, "box_role_done", None) or {}
        self._role_stat_worker = None
        self.box_done = set()
        self.box_items = []
        # 全量点数表（含绝版 / 隐藏），右边四栏要靠它分类
        self.box_pts = _host_mod()._load_ach_points(None)
        self.box_tiers = {}
        # 上面四栏的筛选：空 = 不筛；否则是 normal / wujia / hidden / retired
        self.box_tier = ""
        self.box_tier_detail = self._tier_detail_load()
        self._tier_job = None
        self._tier_job_key = ""
        self.box_menus = {}
        # 五甲自己那棵分类树（id 18~28），左侧分类列筛五甲时要换用它
        self.box_menus_wj = {}
        # 隐藏成就点数：成就百科列表里没有、但游戏里算资历的那些
        self.box_hidden, self.box_hidden_seen = _host_mod()._load_hidden_pts()
        self.box_hidden_pts = 0
        self._hidden_job = None
        self._diff_job = None
        self.wiki_cache = self._wiki_load()
        self._wiki_job = None
        self._wiki_id_job = None
        self._wiki_dirty = False
        self._wiki_save_timer = None
        self.box_catname = {}
        self.box_order = {}
        self.box_stats = {}
        self.box_catset = {}
        self.box_details = {}
        self.box_cur_cat = ""
        self.box_cur_sub = ""
        self.box_expanded = set()
        # 2026-12-21：可展开成就卡的展开状态（存成就 id）；与左边分类树的 box_expanded 分开
        self.ach_expanded = set()
        self.box_cur_page = 0
        self._box_worker = None
        self._box_filling = False

        self._box_debounce = QTimer(self)
        self._box_debounce.setSingleShot(True)
        self._box_debounce.setInterval(200)
        self._box_debounce.timeout.connect(self._box_apply_filter)
        self.ed_box_search.textChanged.connect(lambda _=None: self._box_debounce.start())

        self._wj_debounce = QTimer(self)
        self._wj_debounce.setSingleShot(True)
        self._wj_debounce.setInterval(200)
        self._wj_debounce.timeout.connect(self._wj_apply_filter)
        self.ed_wj_search.textChanged.connect(lambda _=None: self._wj_debounce.start())

        self._box_set_state("未连接", "#6E788C")
        return pg

    def _box_tab_changed(self, i):
        self.box_cur_page = int(i)
        self.box_stack.setCurrentIndex(int(i))
        # 第三格「对比」：进入时对齐角色并重算
        if int(i) == 3:
            self._cmp_enter()
        # 第四格「资历榜」：首次切到时拉一次榜单（meta + 榜单 + 自己名次）
        if int(i) == 4 and not getattr(self, 'rank_loaded', False):
            self._rank_reload()
        if getattr(self, "box_items", None):
            self._box_refresh_page(int(i))

    def _box_refresh_page(self, i=None):
        """切换页签时按需重算那一页"""
        if i is None:
            i = self.box_cur_page
        if i == 0:
            self._box_render_summary()
        elif i == 1:
            self._box_fill_wujia()
        elif i == 2:
            self._box_fill_reward()

    def _box_set_state(self, text, color="#6E788C"):
        self.box_state.setText(text)
        self.box_state.setToolTip(text)
        self.box_dot.setStyleSheet(f"background:{color};border-radius:3px;")

    def _box_icon_arrived(self):
        for v in (getattr(self, "box_cards", None), getattr(self, "wj_cards", None),
                  getattr(self, "rw_cards", None), getattr(self, "cmp_cards", None)):
            if v is not None:
                try:
                    v.viewport().update()
                except Exception:
                    pass
        if getattr(self, "rw_model", None) is not None:
            self._reward_apply_filter()

    def _box_worker_done(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_box_worker", None)
        _host_mod()._retire_slot(self, "_box_worker", w)
        if self.box_roles:
            self.btn_box_refresh.setEnabled(True)
        # 读的过程中点过别的角色：这一轮结束立刻接着读（不丢点击）
        pend = getattr(self, "_box_pending", None)
        self._box_pending = None
        if pend is not None and 0 <= pend < len(self.box_roles):
            QTimer.singleShot(80, lambda p=pend: self._box_pick_role(p))

    def _box_on_token(self, tok):
        self.box_token = tok
        self._box_set_state("登录有效，正在读取角色…", _host_mod().C_OK)

    def _box_on_roles(self, roles):
        self._box_pending = None        # 角色列表换了一批，排队里的旧下标作废
        try:
            char_hidden = set((self._char_hidden() or {}).keys())
        except Exception:
            char_hidden = set()
        hide_ids = set(self.box_hide_roles or ()) | char_hidden
        api_roles = [r for r in (roles or [])
                     if str(r.get("jx3id") or "") not in hide_ids]
        # 2026-11-30 用户反馈「角色信息页 5 个角色，隐元秘鉴只有 2 个」：
        # 魔盒 team 账号的绑定列表会变（解绑 / 换号后只剩当前两个），但成就
        # 接口只认 token、不校验角色归属（实测不在列表里的北楼听雨照样能拉
        # 10157 条），所以这里以「角色信息页那份」为准，API 新绑的追加在后。
        local = []
        try:
            local = [dict(r) for r in self._char_visible_roles()
                     if str(r.get("jx3id") or "") not in hide_ids]
        except Exception:
            local = []
        have = {str(r.get("jx3id") or "") for r in local}
        for r in api_roles:
            jid = str(r.get("jx3id") or "")
            if jid and jid not in have:
                local.append(r)
                have.add(jid)
        self.box_roles = local
        if not self.box_roles:
            self.role_wall.set_roles([], 0)
            self._box_set_state("这个账号下没有绑定角色", _host_mod().C_WARN)
            return
        want = str(self.cfg.get("box_role") or "")
        idx = 0
        for i, r in enumerate(self.box_roles):
            if r.get("jx3id") == want:
                idx = i
                break
        self.role_wall.set_roles(self.box_roles, idx)
        # 换了一批角色，右边四栏的旧数字先清掉，等数据回来再填
        self.box_tiers = {}
        self.role_wall.set_tiers(None)
        self._box_set_state(f"已连接 · {len(self.box_roles)} 个角色", _host_mod().C_OK)
        self._box_stats_apply()             # 先把缓存/已知的资历铺上去
        self._cmp_on_data()
        def _first_load(i=idx):
            # 这 220ms 内用户可能已经手动切了号：别把旧号又排进队列抢回来
            if int(getattr(self.role_wall, "active", i) or 0) == i:
                self._box_load(i)
        QTimer.singleShot(220, _first_load)
        QTimer.singleShot(1400, self._box_stats_all)   # 其余角色的资历后台补

    def _box_pick_role(self, i):
        """「切换角色」菜单选中某号后切过去（点当前这张不重新加载）"""
        if i < 0 or i >= len(self.box_roles):
            return
        cur = str((self.box_role or {}).get("jx3id") or "")
        if cur and str(self.box_roles[i].get("jx3id") or "") == cur:
            return
        nm = self.box_roles[i].get("name") or self.box_roles[i].get("jx3id") or "角色"
        self.role_wall.set_active(i)
        # 换号时先把上一号的资历/进度清空，别让新卡顶着旧数字
        self.box_tiers = {}
        self.role_wall.set_tiers(None)
        if self._box_worker is not None:
            # 上一号还在读（或刚读完、回调还没跑）：记下来，这一轮一结束立刻接着读
            self._box_pending = i
            self._box_set_state(f"正在切换到「{nm}」…（等上一个角色读完）", _host_mod().C_WARN)
            return
        self._box_set_state(f"正在切换到「{nm}」…", _host_mod().C_WARN)
        self._box_load(i)

    def _box_role_menu(self, idx, pos):
        """卡片右键：切过去 / 刷新这个号 / 从列表里移除"""
        if idx < 0 or idx >= len(self.box_roles):
            return
        role = self.box_roles[idx]
        jid = str(role.get("jx3id") or "")
        cur = str((self.box_role or {}).get("jx3id") or "") == jid
        m = QMenu(self)
        a0 = m.addAction("已切到这个角色" if cur else "切到这个角色")
        a0.setEnabled(not cur)
        a1 = m.addAction("重新读取这个号")
        m.addSeparator()
        a2 = m.addAction("从这个列表里移除")
        act = m.exec(pos)
        if act is a0 and not cur:
            self._box_pick_role(idx)
        elif act is a1:
            self._box_role_action("reload", idx)
        elif act is a2:
            self._box_role_action("remove", idx)

    def _box_role_action(self, action, idx):
        """「切换角色」菜单底部的两个操作（和右键菜单共用一套逻辑）"""
        if idx < 0 or idx >= len(self.box_roles):
            return
        role = self.box_roles[idx]
        jid = str(role.get("jx3id") or "")
        cur = str((self.box_role or {}).get("jx3id") or "") == jid
        if action == "reload":
            self.box_role_done.pop(jid, None)
            self.box_role_stats.pop(jid, None)
            self.role_wall.stats.pop(idx, None)
            self._box_stats_apply()
            if cur:
                self._box_load(idx)
            else:
                self._box_stats_one(jid)
        elif action == "remove":
            self._box_remove_role(idx)

    def _box_remove_role(self, idx):
        role = self.box_roles[idx]
        jid = str(role.get("jx3id") or "")
        nm = role.get("name") or jid
        dlg = _host_mod().ConfirmDialog(
            self, f"移除角色「{nm}」",
            ["只把这张卡从本机列表里拿掉，魔盒上的角色不受影响。",
             "下次点「连接魔盒」还会把它读回来。"],
            "移除", accent=_host_mod().C_WARN, note="本机保存的成就缓存也会一起清掉")
        if dlg.exec() != QDialog.Accepted:
            return
        self.box_hide_roles.add(jid)
        self.box_role_stats.pop(jid, None)
        self.box_role_done.pop(jid, None)
        self.cfg["box_hide_roles"] = sorted(self.box_hide_roles)
        self.cfg["box_role_stats"] = self.box_role_stats
        self._save_cfg()
        rest = [r for r in self.box_roles if str(r.get("jx3id") or "") != jid]
        if not rest:
            self.box_roles = []
            self.role_wall.set_roles([], 0)
            self._box_set_state("这个账号下没有绑定角色", _host_mod().C_WARN)
            return
        self._box_on_roles(rest)

    def _box_done_restore_cache(self):
        """启动时从本机 done_ids.json 恢复各角色已完成成就到 box_role_done。

        done_ids.json 是隐元秘鉴页联网成功后落盘的完整成就缓存；宠物大全 /
        奇遇页只读 box_role_done，而它以前只在联网拉取时才填，导致「明明是
        魔盒角色、config 里有 token」却要手动连一次魔盒才显示拥有状态。
        这里在启动时先把缓存铺回去，离线也能正确显示。联网拉到新数据会覆盖。
        """
        base = Path(os.environ.get("APPDATA", "")) / "JX3KeyMover"
        p = base / "done_ids.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8")) or {}
        except Exception:
            return
        roles = d.get("roles") or {}
        for jid, ent in roles.items():
            try:
                ids = {int(x) for x in (ent.get("ids") or ())}
            except Exception:
                continue
            if ids and str(jid) not in self.box_role_done:
                self.box_role_done[str(jid)] = ids

    def _box_stats_apply(self):
        """用已知的已完成集合给每张卡算资历（当前角色用实时数据）"""
        if not self.box_items or not self.box_roles:
            return
        cnt = [it for it in self.box_items if self._in_total(it)]
        total = len(cnt)
        if not total:
            return
        lib = {it["id"] for it in self.box_items}
        hid = self.box_hidden or {}
        cur = str((self.box_role or {}).get("jx3id") or "")
        dirty = False
        for i, r in enumerate(self.box_roles):
            jid = str(r.get("jx3id") or "")
            done = self.box_role_done.get(jid)
            if done is None and jid == cur:
                done = self.box_done
            if done is None:
                st = self.box_role_stats.get(jid) or {}
                if st.get("pts") is not None:
                    self.role_wall.set_stat(i, st.get("pts"), st.get("done"), st.get("total"))
                else:
                    self.role_wall.set_stat(i, None, note="还没读取")
                continue
            if not done:
                # 拉到了但一条都没有：这号没在游戏里同步过成就
                self.role_wall.set_stat(i, None, note="未同步成就")
                continue
            # 资历跟游戏口径一样：节日/活动那类限时成就的点数也要算进去（完成度才排除它们）
            pts = sum(it["point"] for it in self.box_items if it["id"] in done)
            pts += sum(p for a, p in hid.items() if a in done and a not in lib)
            n = sum(1 for it in cnt if it["id"] in done)
            old_st = self.box_role_stats.get(jid) or {}
            ev_now = self._char_event_counts(jid)
            ev_keep = ({k: (int(v[0]) if isinstance(v, (tuple, list)) else int(v))
                        for k, v in ev_now.items()}
                       if ev_now else dict(old_st.get("ev") or {}))
            self.box_role_stats[jid] = {"pts": pts, "done": n, "total": total,
                                        "ev": ev_keep, "at": int(time.time())}
            self.role_wall.set_stat(i, pts, n, total)
            dirty = True
        if dirty:
            self.cfg["box_role_stats"] = self.box_role_stats
            self._save_cfg()

    def _box_stats_all(self):
        """后台把其他角色的已同步成就各拉一遍（每个号一次请求）"""
        tok = self.box_token or ""
        if not tok or not self.box_roles:
            return
        if self._role_stat_worker is not None:
            return
        cur = str((self.box_role or {}).get("jx3id") or "")
        ids = [str(r.get("jx3id") or "") for r in self.box_roles]
        ids = [i for i in ids if i and i != cur and i not in self.box_role_done]
        if not ids:
            return
        w = _host_mod().RoleStatWorker(self, tok, ids)
        w.got.connect(self._box_stat_got)
        w.finished.connect(self._box_stat_finished)
        self._role_stat_worker = w
        w.start()

    def _box_stats_one(self, jid):
        tok = self.box_token or ""
        if not tok or not jid:
            return
        if self._role_stat_worker is not None:
            # 上一轮还没结束：记下来，等它结束（finished 回调）再补这一个
            pend = getattr(self, "_role_stat_pending", None)
            if pend is None:
                pend = self._role_stat_pending = []
            if jid not in pend:
                pend.append(jid)
            return
        w = _host_mod().RoleStatWorker(self, tok, [jid])
        w.got.connect(self._box_stat_got)
        w.finished.connect(self._box_stat_finished)
        self._role_stat_worker = w
        w.start()

    def _box_stat_got(self, jid, ids):
        s = set()
        for x in ids or []:
            try:
                s.add(int(x))
            except (TypeError, ValueError):
                pass
        # 空集也算结果：说明这个号没在魔盒同步过成就，卡片上要写清楚
        self.box_role_done[str(jid)] = s
        self._box_stats_apply()
        self._cmp_on_data()

    def _box_stat_finished(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_role_stat_worker", None)
        _host_mod()._retire_slot(self, "_role_stat_worker", w)
        # 排队中的单角色补拉：上一个结束了接着做
        pend = getattr(self, "_role_stat_pending", None)
        if pend:
            nxt = pend.pop(0)
            QTimer.singleShot(0, lambda j=nxt: self._box_stats_one(j))

    def _box_load(self, i):
        if i < 0 or i >= len(self.box_roles):
            return
        if self._box_worker is not None:
            # 不丢点击：排队，等这一轮读完由 _box_worker_done 接着读
            self._box_pending = i
            return
        role = self.box_roles[i]
        self.box_role = role
        self.cfg["box_role"] = role.get("jx3id")
        self._save_cfg()
        # 换号后排行榜的「我的名次」立刻跟着换成新号，别停在上一个号上。
        # 纯本地比对已拉到的榜单，不发请求；榜单还没拉过就等它自己拉完再算。
        if getattr(self, "rank_lb_self", None) is not None and \
                getattr(self, "rank_all_roles", None):
            self._rank_find_self()
        # 对比页把当前角色固定为第一个，换号后跟着换主角色
        self._cmp_on_data()

        # 2026-12-22：磁盘兜底——box_token.json 已有登录态但 self.box_token
        # 还没经「连接魔盒」赋值时（如换机同步后重启），也能直接读成就。
        tok = getattr(self, "box_token", "") or _host_mod().BoxApi.load_token()
        if tok:
            self.box_token = tok
        self._box_set_state("正在读取成就…", _host_mod().C_WARN)
        w = _host_mod().BoxWorker("load", self, token=tok, jx3id=role["jx3id"])
        w.status.connect(lambda s: self._box_set_state(s, _host_mod().C_WARN))
        w.progress.connect(lambda a, b: self._box_set_state(
            f"正在加载成就百科 {a}/{b}", _host_mod().C_WARN) if b else None)
        w.data_ok.connect(self._box_on_data)
        w.failed.connect(self._box_failed)
        w.finished.connect(self._box_worker_done)
        self._box_worker = w
        w.start()

    def _box_failed(self, msg):
        self._box_set_state("读取失败", _host_mod().C_ERR)
        _host_mod().notify(self, "成就数据没读上来", msg, "warn")

    def _box_failed_quiet(self, msg):
        """静默连接失败（比如默认进这一页时还没登录）：只改状态文字，不弹窗打扰"""
        self._box_set_state("未连接魔盒 · 到「角色信息」页连接", "#6E788C")

    def _box_on_data(self, d):
        self.box_done = set()
        for x in (d.get("done") or []):
            try:
                self.box_done.add(int(x))
            except (TypeError, ValueError):
                pass
        # 当前角色的完成成就同步进 box_role_done：宠物/奇遇等页只读这个字典，
        # 以前只有「其他角色」经 _box_stats_all 才会写，当前号永远缺席 → 显示未同步。
        _cur_jid = str((self.box_role or {}).get("jx3id") or "")
        if _cur_jid:
            self.box_role_done[_cur_jid] = set(self.box_done)
        self.box_items = d.get("items") or []
        self.box_menus = d.get("menus") or {}
        self.box_menus_wj = d.get("menus_wj") or self.box_menus_wj or {}
        self.box_pts = d.get("pts") or self.box_pts
        self._box_update_hidden()
        self._box_build_index()
        self._box_build_cat_list()
        self._box_fill_scene()
        self._box_render_summary()
        self._box_apply_filter()
        self._box_fill_wujia()
        self._box_fill_reward()
        self._box_refresh_page()
        # 手动添加 / 老账号留下的号，魔盒里可能没开成就同步：done 是空集合，
        # 页面会全 0。别一句「数据已就绪」把人骗了，直接说清楚。
        if not self.box_done:
            self._box_set_state("这个号还没有成就同步数据（在魔盒打开成就同步后再读一次）", _host_mod().C_WARN)
        else:
            self._box_set_state("数据已就绪", _host_mod().C_OK)
        self.btn_box_refresh.setEnabled(True)
        self._box_stats_apply()
        self._cmp_on_data()
        # 攻略库慢一点启动，别和成就列表抢带宽
        QTimer.singleShot(4000, self._wiki_warm)
        QTimer.singleShot(1500, self._hidden_pts_warm)
        QTimer.singleShot(2500, self._diff_warm)

    def _box_diff_toggled(self, on):
        """「难易分析」开关：激活后成就卡才显示资历宝典评分行"""
        d = self.box_cards.itemDelegate()
        d.show_diff = bool(on)
        self.box_model.layoutChanged.emit()
        self.box_cards.doItemsLayout()
        self.box_cards.viewport().update()

    def _box_update_hidden(self):
        """按当前已完成集合算隐藏成就点数，供资历使用"""
        lib = {it["id"] for it in (self.box_items or [])}
        self.box_hidden_pts = sum(
            p for aid, p in (self.box_hidden or {}).items()
            if aid in self.box_done and aid not in lib)

    def _box_build_index(self):
        """建 id → 条目、分类 → 成就集合、子分类 → 集合、系列分组 四张表"""
        self.box_byid = {it["id"]: it for it in self.box_items}
        self.ach_items = [it for it in self.box_items if it.get("gen") != 2]
        self.ach_ids = {it["id"] for it in self.ach_items}
        self.box_catname = {}
        self.box_order = {}
        self.box_stats = {}
        self.box_catset = {}
        self.box_details = {}
        self.box_series_of = {}
        groups = []

        for k, m in (self.box_menus or {}).items():
            if not isinstance(m, dict):
                continue
            cid = str(m.get("id") or k)
            self.box_catname[cid] = str(m.get("name") or cid)
            self.box_order[cid] = _host_mod()._int_key(cid)
            allids = set()
            subs = []
            for ch in (m.get("children") or []):
                sids = set()
                arr = ch.get("achievements")
                self._flatten_ids(arr, sids)
                self._extract_series_groups(arr, groups)
                allids |= sids
                key = str(ch.get("id") or "")
                if key:
                    self.box_details.setdefault(cid, {})[key] = sids
                    subs.append((key, str(ch.get("name") or ""),
                                 len(sids & self.box_done), len(sids)))
            if not subs:
                arr = m.get("achievements")
                self._flatten_ids(arr, allids)
                self._extract_series_groups(arr, groups)
            self.box_catset[cid] = allids
            self.box_stats[cid] = (len(allids & self.box_done), len(allids))
            self.box_details.setdefault(cid, {})
            self.box_details[cid]["__subs__"] = subs

        for grp in groups:
            for sid in grp:
                self.box_series_of.setdefault(sid, grp)

    def _box_fill_scene(self):
        """「全部地图」下拉：只列当前库里有成就的地图"""
        cur = self.cmb_box_scene.currentData()
        names = sorted({_host_mod().ach_item_scene(it) for it in self.ach_items if _host_mod().ach_item_scene(it)})
        self.cmb_box_scene.blockSignals(True)
        self.cmb_box_scene.clear()
        self.cmb_box_scene.addItem("全部地图", "")
        for nm in names:
            self.cmb_box_scene.addItem(str(nm), nm)
        i = self.cmb_box_scene.findData(cur)
        self.cmb_box_scene.setCurrentIndex(max(0, i))
        self.cmb_box_scene.blockSignals(False)
        self.cmb_box_scene.setEnabled(bool(names))
        self.cmb_box_scene.update()

    def _box_build_cat_list(self):
        self._box_filling = True
        self.box_cats.blockSignals(True)
        self.box_cats.clear()

        tier = str(getattr(self, "box_tier", "") or "")
        if tier:
            # 右上点中某一类：左边这列跟着换成这一类的分类和数字
            self._box_fill_tier_cats(tier)
            self.box_cats.blockSignals(False)
            self._box_filling = False
            self._box_select_row(self.box_cur_cat, "")
            self._box_apply_filter()
            return

        allset = set()
        for s in self.box_catset.values():
            allset |= s
        if not allset:
            allset = set(self.ach_ids)
        self.box_allset = allset
        cnt = [it for it in self.box_items if self._in_total(it)]
        done_all = sum(1 for it in cnt if it["id"] in self.box_done)
        self._add_cat_row("", "全部成就", done_all, len(cnt), "all")

        for cid in sorted(self.box_stats, key=lambda c: self.box_order.get(c, _host_mod()._int_key(c))):
            done, total = self.box_stats[cid]
            subs = (self.box_details.get(cid) or {}).get("__subs__") or []
            exp = cid in self.box_expanded
            self._add_cat_row(cid, self.box_catname.get(cid, cid), done, total,
                              "cat", expanded=exp, has_subs=bool(subs))
            if exp:
                for key, nm, dn, tt in subs:
                    self._add_cat_row(key, nm, dn, tt, "sub", parent=cid)

        self.box_cats.blockSignals(False)
        self._box_filling = False
        lb = getattr(self, "lb_box_cats_title", None)
        if lb is not None:
            lb.setText("成就分类")
        self._box_select_row(self.box_cur_cat, self.box_cur_sub)
        self._box_apply_filter()

    def _box_fill_tier_cats(self, tier):
        """按当前这一类的口径重铺左侧分类列（数字跟着右上四栏一起变）"""
        short = _host_mod().TIER_SHORT.get(tier, tier)
        cats, lost = self._tier_cat_stats(tier)
        done_n = sum(c[2] for c in cats) + lost[0]
        total_n = sum(c[3] for c in cats) + lost[1]
        self._add_cat_row("", f"全部{short}成就", done_n, total_n, "all")
        for cid, nm, dn, tt in cats:
            self._add_cat_row(cid, nm, dn, tt, "cat")
        if lost[1] and cats:
            # 隐藏、绝版里有一批魔盒自己也没挂分类，单列一行别丢
            self._add_cat_row("!lost", "未分类", lost[0], lost[1], "cat")
        elif not cats:
            # 没有分类树：绝版是魔盒本来就分类（general=0 返回空），
            # 其它三类只是这棵树还没取到（演示模式 / 缓存缺 menus_wj），别混成一句话
            if tier == "retired":
                self._add_cat_row("!hint", "魔盒没给这一类分分类", 0, 0, "hint")
            else:
                # 这一列只有 150px 宽，长句会被省略号截断，给一句短的
                self._add_cat_row("!hint", f"{short}分类未加载", 0, 0, "hint")
        lb = getattr(self, "lb_box_cats_title", None)
        if lb is not None:
            lb.setText(f"成就分类 · {short}")

    def _box_select_row(self, cid, sub=""):
        """把选中行定位到 (一级分类, 子分类) 上，找不到就退回该一级分类"""
        want_id = sub or cid
        want_kind = "sub" if sub else ("all" if not cid else "cat")
        hit = -1
        fallback = 0
        for i in range(self.box_cats.count()):
            it = self.box_cats.item(i)
            d = it.data(Qt.UserRole) or {}
            if d.get("id") == want_id and d.get("kind") == want_kind:
                hit = i
                break
            if cid and d.get("id") == cid and d.get("kind") == "cat":
                fallback = i
        row = hit if hit >= 0 else fallback
        if hit < 0 and sub:
            # 子项所在的一级分类收起了，退回一级分类本身
            sub = ""
        self.box_cats.blockSignals(True)
        self.box_cats.setCurrentRow(row)
        it = self.box_cats.item(row)
        if it is not None:
            # 只保证可见，别居中——不然点一下父项展开，整栏会跳一下
            self.box_cats.scrollToItem(it, QAbstractItemView.EnsureVisible)
        self.box_cats.blockSignals(False)
        self.box_cur_cat = cid
        self.box_cur_sub = sub

    def _box_cat_clicked(self, item):
        """点一级分类 = 展开/收起（跟游戏里点一下那一条一样）"""
        d = item.data(Qt.UserRole) or {}
        if d.get("kind") != "cat" or not d.get("has_subs"):
            return
        cid = str(d.get("id") or "")
        if not cid:
            return
        if cid in self.box_expanded:
            self.box_expanded.discard(cid)
        else:
            self.box_expanded.add(cid)
        self._box_build_cat_list()

    def _box_cat_changed(self, row):
        if self._box_filling or row < 0:
            return
        item = self.box_cats.item(row)
        if item is None:
            return
        d = item.data(Qt.UserRole) or {}
        kind = d.get("kind")
        if kind == "hint":
            return
        if kind == "sub":
            self.box_cur_cat = str(d.get("parent") or "")
            self.box_cur_sub = str(d.get("id") or "")
        else:
            self.box_cur_cat = str(d.get("id") or "")
            self.box_cur_sub = ""
        # 右上四栏还选着的时候，左边只是在那一类里再细分，不取消筛选
        self._box_apply_filter()

    def _box_tier_pick(self, key):
        """点右上那一栏：同一个再点一次 = 取消；空串 = 清掉筛选"""
        key = str(key or "")
        want = "" if (not key or key == getattr(self, "box_tier", "")) else key
        if want and not self.box_items:
            self.lb_box_stat.setText("先在「角色信息」页连接魔盒，读到成就后才能按类筛选")
            return
        self.box_tier = want
        wall = getattr(self, "role_wall", None)
        if wall is not None:
            wall.set_tier_on(want)
        chip = getattr(self, "btn_box_tier", None)
        if chip is not None:
            chip.setText(f"{_host_mod().TIER_NAMES.get(want, want)} ×" if want else "")
            chip.setVisible(bool(want))
        if want:
            # 分类总览和左边分类列是同一批数据的两种切法，切过来时让步给总览
            if getattr(self, "box_cur_page", 0) != 0:
                b = self.box_tabs.button(0)
                if b is not None:
                    b.setChecked(True)
                self._box_tab_changed(0)
            self.box_cur_cat = ""
            self.box_cur_sub = ""
            # 地图下拉只对成就百科里那批条目有效，隐藏 / 绝版没有地图信息
            if self.cmb_box_scene.currentIndex() != 0:
                self.cmb_box_scene.blockSignals(True)
                self.cmb_box_scene.setCurrentIndex(0)
                self.cmb_box_scene.blockSignals(False)
        else:
            self.box_cur_cat = ""
            self.box_cur_sub = ""
        # 左边分类列按这一类的口径重铺（数字、分类名都跟着换），里面会再 apply 一次
        self._box_build_cat_list()
        if want in ("hidden", "retired"):
            self._tier_detail_warm(want)

    def _box_tier_rows(self, tier):
        """把某一类成就翻成列表行

        常规 / 五甲在成就百科列表里，字段齐全；
        隐藏 / 绝版的条目只在点数表里（有 ID 和点数，没名字），
        名字靠 _tier_detail_warm 按需补，补不到的先用占位名。
        """
        if not self.box_tiers:
            self._box_build_tiers()
        lib = getattr(self, "box_byid", {}) or {}
        cache = getattr(self, "box_tier_detail", {}) or {}
        rows = []
        for pos, pair in enumerate((self.box_tiers or {}).get(tier) or []):
            try:
                aid, p = int(pair[0]), int(pair[1])
            except (TypeError, ValueError, IndexError):
                continue
            if aid <= 0:
                continue            # 点数表里这个 0 号是占位，不是真成就
            it = lib.get(aid)
            d = cache.get(str(aid)) or {}
            scene = ""
            anon = False
            has_subs = False
            if it:
                name = it.get("name") or ""
                desc = it.get("desc") or ""
                icon = it.get("icon") or 0
                point = int(it.get("point") or p or 0)
                scene = it.get("scene") or ""
                cur, tot = self._box_progress(it)
                has_subs = bool(it.get("subs"))
            else:
                nm = d.get("name") or ""
                anon = not nm
                name = nm or f"{_host_mod().TIER_NAMES.get(tier, '')} #{aid}"
                desc = d.get("desc") or ""
                icon = d.get("icon") or 0
                point = int(d.get("point") or p or 0)
                cur, tot = 0, 0
            rows.append({
                "idx": pos, "id": aid, "name": name, "desc": desc,
                "done": aid in self.box_done, "point": point, "icon": icon,
                "cur": cur, "tot": tot, "scene": scene, "anon": anon,
                "has_subs": has_subs,
            })
        return rows

    def _box_apply_tier_filter(self, tier):
        state = str(self.cmb_box_state.currentData() or "all")
        kw = self.ed_box_search.text().strip().lower()
        scene = str(self.cmb_box_scene.currentData() or "")
        all_rows = self._box_tier_rows(tier)

        # 左边分类列点中某一类时，在这一类里再细分一层
        cid = str(getattr(self, "box_cur_cat", "") or "")
        cat_nm = ""
        if cid:
            names = {str(m.get("id") or ""): str(m.get("name") or "")
                     for m in (self._tier_menus(tier) or {}).values()
                     if isinstance(m, dict)}
            if cid == "!lost":
                cat_nm = "未分类"
                all_rows = [r for r in all_rows
                            if self._tier_cat_of(r["id"]) not in names]
            else:
                cat_nm = names.get(cid, "")
                all_rows = [r for r in all_rows if self._tier_cat_of(r["id"]) == cid]
        base = len(all_rows)
        done_n = sum(1 for r in all_rows if r["done"])

        rows = []
        for r in all_rows:
            if scene and _host_mod().ach_item_scene(r) != scene:
                continue
            if kw and kw not in r["name"].lower() and kw not in r["desc"].lower():
                continue
            if state == "undone" and r["done"]:
                continue
            if state == "done" and not r["done"]:
                continue
            rows.append(r)

        if state == "all":
            rows.sort(key=lambda r: r.get("idx") or 0)
        else:
            rows.sort(key=lambda r: (r["done"], -r["point"], r["name"]))

        self.box_cards.setUpdatesEnabled(False)
        self.box_model.set_rows(self._ach_expand_rows(rows))
        self.box_cards.setUpdatesEnabled(True)
        self.box_cards.scrollToTop()

        nm = _host_mod().TIER_NAMES.get(tier, tier)
        label = f"{nm} · {cat_nm}" if cat_nm else nm
        if kw and not rows:
            txt = f"「{label}」里没有匹配的成就，换个关键词或点卡片取消筛选"
        elif state == "done":
            txt = f"筛选「{label}」· 已完成 {len(rows)} 条 / 共 {base} 条"
        elif state == "undone":
            txt = f"筛选「{label}」· 未完成 {len(rows)} 条 / 共 {base} 条"
        else:
            txt = f"筛选「{label}」· 共 {base} 条，已完成 {done_n} 条"
        anon = sum(1 for r in all_rows if r.get("anon"))
        if anon:
            txt += f"（{anon} 条魔盒没公开名字，先显示编号）"
        self.lb_box_stat.setText(txt)
        self.lb_box_stat.setToolTip("")

    def _box_pts_current(self, done=None):
        """当前口径的资历点数：成就库内已完成点 + 隐藏成就点（实时算，不用快照）

        2026-12-14：用户反馈角色卡上方资历(178940)和成就页圆环成就点(180595)
        对不上。根因是圆环用了缓存快照 box_hidden_pts，而角色卡用实时遍历
        box_hidden，两者在不同时点算就漂移。统一走这个实时函数，两处调用同一份
        逻辑，必然一致。
        """
        items = getattr(self, "box_items", None) or []
        done = self.box_done if done is None else done
        lib = {it["id"] for it in items}
        pts = sum(it["point"] for it in items if it["id"] in done)
        hid = getattr(self, "box_hidden", {}) or {}
        pts += sum(p for aid, p in hid.items()
                   if aid in done and aid not in lib)
        return int(pts)

    def _box_render_summary(self):
        items = self.box_items
        if not items:
            return
        # 总进度的分子 / 分母按游戏口径：不含节日、活动这类限时成就
        cnt = [it for it in items if self._in_total(it)]
        done_n = sum(1 for it in cnt if it["id"] in self.box_done)
        total = len(cnt)
        pct = done_n / total if total else 0.0
        # 资历 = 成就库内已完成点数 + 隐藏成就点数（后者游戏里算，百科列表里没有）
        # 走统一实时口径，和角色卡上方资历同一份计算，避免快照漂移。
        pts = self._box_pts_current()

        tier = _host_mod()._ach_tier(pts)
        for badge, bar, lb_pct, lb_frac, lb_tier, stat in (
                (getattr(self, "ach_badge", None), getattr(self, "box_bar", None),
                 getattr(self, "lb_box_pct", None), getattr(self, "lb_ach_frac", None),
                 getattr(self, "lb_ach_tier", None), getattr(self, "ach_stat", None)),):
            if badge is None:
                continue
            badge.set_data(pct, pts)
            bar.set_value(pct)
            lb_pct.setText(f"总进度 {pct * 100:.1f}%")
            lb_frac.setText(f"{done_n} / {total}")
            lb_frac.show()
            lb_tier.setText(tier)
            if stat:
                stat["done"].setText(str(done_n))
                stat["left"].setText(str(total - done_n))
        if getattr(self, "lb_ach_tip", None):
            self.lb_ach_tip.setText(f"资历 {int(pts or 0)} · 覆盖 {len(self.box_catname)} 个分类")
            # 2026-11-21：隐元秘鉴页不再弹悬停提示
            self.lb_ach_tip.setToolTip("")
        role = self.box_role or {}
        nm = role.get("name") or ""
        srv = role.get("server") or ""
        if nm and getattr(self, "lb_ach_tier", None):
            self.lb_ach_tier.setToolTip("")
        self._box_render_tiers()

    def _box_build_tiers(self):
        """按魔盒资历宝典的口径把成就分成四类

        常规 = general 1 且在百科列表里（7877 条 / 213,915 资历）
        隐藏 = general 1 但不在列表里、且点数>0（398 条 / 10,235）
        五甲 = general 2 且在列表里（621 条 / 15,320）
        绝版 = general 0（322 条 / 2,165）
        这四组数字和 www.jx3box.com/pvx/achievements 的「分类总览」完全一致。
        """
        pts = self.box_pts or {}
        lib = {it["id"] for it in (self.box_items or [])}
        out = {"normal": [], "wujia": [], "hidden": [], "retired": []}
        for aid, val in pts.items():
            try:
                p, g = int(val[0]), int(val[1])
            except (TypeError, ValueError, IndexError):
                continue
            if g == 1:
                if aid in lib:
                    out["normal"].append((aid, p))
                elif p > 0:
                    out["hidden"].append((aid, p))
            elif g == 2:
                if aid in lib:
                    out["wujia"].append((aid, p))
            elif g == 0:
                out["retired"].append((aid, p))
        self.box_tiers = out

    def _box_render_tiers(self):
        """把四类成就的完成情况填到角色卡右边那四栏里"""
        wall = getattr(self, "role_wall", None)
        if wall is None or not hasattr(wall, "set_tiers"):
            return
        if not self.box_tiers:
            self._box_build_tiers()
        done = getattr(self, "box_done", None) or set()
        data = {}
        for key, rows in (self.box_tiers or {}).items():
            total = len(rows)
            if not total:
                continue
            got_n = 0
            got_pts = 0
            for aid, p in rows:
                if aid in done:
                    got_n += 1
                    got_pts += p
            data[key] = (got_n, total, got_pts, sum(p for _, p in rows))
        wall.set_tiers(data)

    def _box_fill_wujia(self):
        wj = [it for it in self.box_items if it.get("gen") == 2]
        self.wj_items = wj
        if not wj:
            return
        done_n = sum(1 for it in wj if it["id"] in self.box_done)
        total = len(wj)
        pct = done_n / total if total else 0.0

        self._wj_filling = True
        self.wj_cats.blockSignals(True)
        self.wj_cats.clear()
        self._wj_add("", "全部五甲", done_n, total)
        for sub, cid in _host_mod().WJ_SUBS:
            g = [it for it in wj if str(it.get("sub")) == str(sub)]
            if not g:
                continue
            dd = sum(1 for it in g if it["id"] in self.box_done)
            nm = self.box_catname.get(str(cid)) or f"分类 {cid}"
            self._wj_add(str(sub), nm, dd, len(g))
        self.wj_cats.blockSignals(False)
        self._wj_filling = False
        self.wj_cats.setCurrentRow(0)
        self._wj_cat_changed(0)

    def _box_fill_reward(self):
        rows = []
        for it in self.box_items:
            r = it.get("rew")
            if not r:
                continue
            rows.append({
                "id": it["id"],
                "name": r.get("name") or it["name"],
                "icon": r.get("icon"),
                "q": r.get("q") or 1,
                "type": r.get("type") or "其它",
                "done": it["id"] in self.box_done,
            })
        self.rw_rows = rows
        if not rows:
            self.lb_rw_stat.setText("获得奖励：0/0")
            return

        cur = self.cmb_rw_type.currentData()
        self.cmb_rw_type.blockSignals(True)
        self.cmb_rw_type.clear()
        self.cmb_rw_type.addItem("全部", "")
        for t in sorted({r["type"] for r in rows}):
            self.cmb_rw_type.addItem(str(t), t)
        i = self.cmb_rw_type.findData(cur)
        self.cmb_rw_type.setCurrentIndex(max(0, i))
        self.cmb_rw_type.blockSignals(False)
        _host_mod().combo_fit_popup(self.cmb_rw_type)
        self._reward_apply_filter()

    def _box_progress(self, it):
        """成就进度（游戏卡底部的 cur/tot 进度条）：
        ① 子成就型：已完成的子成就数 / 子成就总数（真实进度，保留）；
        ② 计数型（无子成就、TriggerVal > 1，如“完成 200 场麻将对局”）：
        接口不提供当前次数，只能画死 0/tot 的假进度——2026-12-22 用户要求
        删掉这类显示不了的进度条，只保留能算出真实进度的子成就型。
        已完成的成就不画进度条（游戏里只盖完成章）。"""
        if it["id"] in self.box_done:
            return 0, 0
        subs = it.get("subs") or []
        if subs:
            fin = sum(1 for s in subs if self._sub_id(s) in self.box_done)
            return fin, len(subs)
        return 0, 0

    def _box_card_clicked(self, idx):
        row = idx.data(Qt.UserRole) or {}
        if not row:
            return
        self._ach_card_clicked(self.box_cards, idx, self._box_apply_filter)

    def _box_card_menu(self, pos):
        self._card_menu(self.box_cards, pos)

    def _box_apply_filter(self):
        if not self.box_items:
            return
        tier = str(getattr(self, "box_tier", "") or "")
        if tier:
            # 右上分类总览点中了某一类：走另一套口径，无视左边分类
            self._box_apply_tier_filter(tier)
            return
        cid = self.box_cur_cat
        detail = str(getattr(self, "box_cur_sub", "") or "")
        state = str(self.cmb_box_state.currentData() or "all")
        kw = self.ed_box_search.text().strip().lower()
        scene = str(self.cmb_box_scene.currentData() or "")

        ids = None
        if cid:
            if detail:
                ids = (self.box_details.get(cid) or {}).get(detail) or set()
            else:
                ids = self.box_catset.get(cid) or set()

        rows = []
        seen_series = set()
        series_of = getattr(self, "box_series_of", None) or {}
        series_sel = getattr(self, "ach_series_sel", None) or {}
        for pos, it in enumerate(self.box_items):
            if ids is not None and it["id"] not in ids:
                continue
            # 「全部成就」按总进度口径，不列节日 / 活动；但搜索时全库搜
            if ids is None and not kw and not self._in_total(it):
                continue
            if scene and _host_mod().ach_item_scene(it) != scene:
                continue
            sk = series_of.get(it["id"])
            if sk and len(sk) >= 2:
                if sk in seen_series:
                    continue
                members = [self.box_byid[sid] for sid in sk if sid in self.box_byid]
                if len(members) >= 2:
                    if kw and not any(kw in m["name"].lower() or kw in m["desc"].lower() for m in members):
                        continue
                    if state == "undone":
                        cands = [m for m in members if m["id"] not in self.box_done]
                    elif state == "done":
                        cands = [m for m in members if m["id"] in self.box_done]
                    else:
                        cands = members
                    if not cands:
                        continue
                    seen_series.add(sk)
                    picked_id = series_sel.get(sk)
                    active = None
                    if picked_id is not None:
                        for m in members:
                            if m["id"] == picked_id:
                                active = m
                                break
                    if active is None:
                        undone_m = [m for m in cands if m["id"] not in self.box_done]
                        active = undone_m[0] if undone_m else cands[-1]
                    cur, tot = self._box_progress(active)
                    is_done = active["id"] in self.box_done
                    rows.append({
                        "idx": pos,
                        "id": active["id"],
                        "name": active["name"],
                        "desc": active["desc"],
                        "done": is_done,
                        "point": active["point"],
                        "icon": active["icon"],
                        "cur": cur,
                        "tot": tot,
                        "has_subs": True,
                        "is_series": True,
                        "series_key": sk,
                        "series_ids": list(sk),
                    })
                    continue
            is_done = it["id"] in self.box_done
            if state == "undone" and is_done:
                continue
            if state == "done" and not is_done:
                continue
            if kw and kw not in it["name"].lower() and kw not in it["desc"].lower():
                continue
            cur, tot = self._box_progress(it)
            rows.append({
                "idx": pos,
                "id": it["id"],
                "name": it["name"],
                "desc": it["desc"],
                "done": is_done,
                "point": it["point"],
                "icon": it["icon"],
                "cur": cur,
                "tot": tot,
                "has_subs": bool(it.get("subs")),
            })

        if state == "all":
            # 显示全部时按成就库原序，已完成/未完成交错，跟游戏里一致
            rows.sort(key=lambda r: r.get("idx") or 0)
        else:
            rows.sort(key=lambda r: (r["done"], -r["point"], r["name"]))

        self.box_cards.setUpdatesEnabled(False)
        self.box_model.set_rows(self._ach_expand_rows(rows))
        self.box_cards.setUpdatesEnabled(True)
        self.box_cards.scrollToTop()

        done_n = sum(1 for r in rows if r["done"])
        cat_name = self.box_catname.get(cid, "全部成就") if cid else "全部成就"
        sub_nm = ""
        for key, nm, _dn, _tt in ((self.box_details.get(cid) or {}).get("__subs__") or []):
            if key == detail:
                sub_nm = nm
                break
        if sub_nm:
            cat_name = f"{cat_name} · {sub_nm}"
        if cid:
            base = (self.box_stats.get(cid) or (0, 0))[1]
        else:
            base = sum(1 for it in self.box_items if self._in_total(it))
        note = "" if cid else " · 总进度不含节日/活动"
        if kw and not rows:
            txt = f"{cat_name} · 没有匹配的成就，换个关键词或切到「全部成就」"
        elif state == "done":
            txt = f"{cat_name} · 已完成 {len(rows)} 条 / 共 {base or len(rows)} 条{note}"
        elif state == "undone":
            txt = f"{cat_name} · 未完成 {len(rows)} 条 / 共 {base or len(rows)} 条{note}"
        else:
            txt = f"{cat_name} · 共 {len(rows)} 条，已完成 {done_n} 条{note}"
        self.lb_box_stat.setText(txt)
        self.lb_box_stat.setToolTip("")

    def _box_role_ach_synced(self, jid):
        """本地是否已有该角色从魔盒同步来的成就数据（区分「未绑定魔盒」）

        口径与卡片墙一致：done_ids.json 恢复出来的 box_role_done 或
        box_role_stats 里有真实资历/完成数，才算绑定并同步过成就；
        像「暗无天日」那样 stats 为 pts=None / done=None 的就是没同步。
        """
        jid = str(jid or "")
        if not jid:
            return False
        ids = (getattr(self, "box_role_done", None) or {}).get(jid)
        if ids and len(ids) > 0:
            return True
        st = ((getattr(self, "box_role_stats", None) or {})
              or (self.cfg.get("box_role_stats") or {})).get(jid) or {}
        if st.get("pts") is not None or (st.get("done") or 0) > 0:
            return True
        return False

    def _box_unsynced_tip(self, name):
        """点击名片资历，但角色没有绑定/同步魔盒成就时的提示"""
        _host_mod().MessageDialog(
            self, "该角色尚未绑定魔盒",
            "「%s」没有在剑网3魔盒绑定并同步成就，\n"
            "所以隐元秘鉴里看不到资历与成就明细（会显示为 0）。\n\n"
            "需先在游戏内获取魔盒角色令牌，到剑网3魔盒网页绑定该角色并同步成就，\n"
            "再回到软件点左上角「连接魔盒」读取。" % (name or "该角色"),
            "warn").exec()
