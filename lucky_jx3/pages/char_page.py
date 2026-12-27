# -*- coding: utf-8 -*-
"""角色名片页面 Mixin 与专属卡片/弹窗（拆分自 jx3_keymover.py）。"""
from pathlib import Path
import html
import json
import os
import shutil
import sys
import time

from PySide6.QtCore import QPoint
from PySide6.QtCore import QPointF
from PySide6.QtCore import QRect
from PySide6.QtCore import QRectF
from PySide6.QtCore import QSize
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QFont
from PySide6.QtGui import QFontMetrics
from PySide6.QtGui import QImage
from PySide6.QtGui import QLinearGradient
from PySide6.QtGui import QPainter
from PySide6.QtGui import QPainterPath
from PySide6.QtGui import QPen
from PySide6.QtGui import QPixmap
from PySide6.QtGui import QRadialGradient
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QGraphicsDropShadowEffect
from PySide6.QtWidgets import QGridLayout
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QListWidget
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QSizePolicy
from PySide6.QtWidgets import QStackedWidget
from PySide6.QtWidgets import QToolButton
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget

import html as _html_mod
_html_esc = _html_mod.escape
_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件与工具函数。"""
    global _HOST
    _HOST = mod


def _host_mod():
    if _HOST is not None:
        return _HOST
    return sys.modules.get("jx3_keymover") or sys.modules.get("__main__")


class ZiliRoleCardDialog(_host_mod()._JjcDialogBase):
    """资历排行榜点击头像弹出：名片图 + 个人信息 + 同账号角色（无嵌套框精简版）。"""

    def __init__(self, parent, role_row, demo_data=None):
        super().__init__(parent, width=616)
        self.role = dict(role_row or {})
        self._worker = None
        self._build_ui()
        if demo_data is not None:
            self._apply_data(demo_data)
        else:
            self._start_load()

    def _hairline(self, vertical=False):
        q = self._qss
        ln = QFrame()
        if vertical:
            ln.setFixedWidth(1)
            ln.setFixedHeight(32)
        else:
            ln.setFixedHeight(1)
        ln.setStyleSheet(
            f"background:{q('rgba(255,255,255,0.08)', 'rgba(22,19,15,0.09)')};border:none;")
        return ln

    def _build_ui(self):
        q = self._qss
        r = self.role
        nm = str(r.get("name") or "—")
        rank = int(r.get("rank") or 0)
        force = str(r.get("force") or "—").strip() or "—"
        srv = str(r.get("server") or "").strip() or "—"
        val_txt = str(r.get("value") or r.get("value_raw") or "—")
        try:
            if val_txt.isdigit():
                val_txt = f"{int(val_txt):,}"
        except Exception:
            pass

        # ── 主体两栏：左名片大图（贯穿全高），右无框排版信息 ──
        body = QHBoxLayout()
        body.setContentsMargins(2, 2, 0, 2)
        body.setSpacing(20)

        # 左栏：无外框圆角名片图 + 底部轻量获赞文字
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(8)

        self.lb_card_img = QLabel("正在加载名片…")
        self.lb_card_img.setAlignment(Qt.AlignCenter)
        self.lb_card_img.setWordWrap(True)
        self.lb_card_img.setFixedSize(222, 304)
        self.lb_card_img.setStyleSheet(
            f"background:{q('rgba(255,255,255,0.035)', 'rgba(22,19,15,0.04)')};"
            f"color:{q('#8E98A8', '#7B7163')};font-size:12px;"
            "border:none;border-radius:10px;")
        left.addWidget(self.lb_card_img, 0, Qt.AlignTop)

        cap = QHBoxLayout()
        cap.setContentsMargins(2, 0, 2, 0)
        cap.setSpacing(6)
        self.lb_like = QLabel("获赞 —")
        self.lb_like.setStyleSheet(
            f"color:{q('#E5C982', '#8A6A22')};font-size:11.5px;font-weight:700;")
        cap.addWidget(self.lb_like)
        cap.addStretch(1)
        self.lb_card_tag = QLabel("推栏名片")
        self.lb_card_tag.setStyleSheet(
            f"color:{q('#757F90', '#8E8475')};font-size:11px;")
        cap.addWidget(self.lb_card_tag)
        left.addLayout(cap)
        left.addStretch(1)
        body.addLayout(left)

        # 右栏：直接排版在弹窗底色上，仅用细分割线划分层级
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        # 1) 头部：角色名 + 名次胶囊 + 在线状态 + 关闭按钮
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        lb_nm = QLabel(nm)
        lb_nm.setStyleSheet(
            f"color:{q('#F3EDE0', '#16130F')};font-size:20px;font-weight:700;")
        head.addWidget(lb_nm)
        if rank > 0:
            rk_pill = QLabel(f"第 {rank} 名")
            rk_pill.setStyleSheet(
                f"background:{q('rgba(217,185,106,0.16)', '#EFE4C8')};"
                f"color:{q('#EAD193', '#7A5B14')};"
                "border:none;border-radius:8px;padding:2px 8px;font-size:11px;font-weight:700;")
            head.addWidget(rk_pill, 0, Qt.AlignVCenter)
        head.addStretch(1)
        head.addWidget(self._close_btn(), 0, Qt.AlignTop)
        right.addLayout(head)

        sub_row = QHBoxLayout()
        sub_row.setContentsMargins(0, 4, 0, 0)
        sub_row.setSpacing(10)
        sub = QLabel(f"{force}  ·  {srv}")
        sub.setStyleSheet(f"color:{q('#9CA7B8', '#6B6254')};font-size:12px;")
        sub_row.addWidget(sub)
        self._vl_on = QLabel("● 查询中")
        self._vl_on.setStyleSheet(
            f"color:{q('#8A95A6', '#8E8475')};font-size:11.5px;font-weight:600;")
        sub_row.addWidget(self._vl_on)
        sub_row.addStretch(1)
        right.addLayout(sub_row)

        right.addSpacing(12)
        right.addWidget(self._hairline())
        right.addSpacing(12)

        # 2) 无框横排关键指标：资历 | 装分 | 等级
        metrics = QHBoxLayout()
        metrics.setContentsMargins(0, 0, 0, 0)
        metrics.setSpacing(0)
        m_zili, self._vl_zili = self._kpi_box("资历", val_txt)
        m_gear, self._vl_gear = self._kpi_box("装分", "—")
        m_lv, self._vl_lv = self._kpi_box("等级", "—")
        metrics.addWidget(m_zili, 1)
        metrics.addWidget(self._hairline(vertical=True), 0, Qt.AlignVCenter)
        metrics.addWidget(m_gear, 1)
        metrics.addWidget(self._hairline(vertical=True), 0, Qt.AlignVCenter)
        metrics.addWidget(m_lv, 1)
        right.addLayout(metrics)

        right.addSpacing(12)
        right.addWidget(self._hairline())
        right.addSpacing(11)

        # 3) 角色资料（无框两列排版）
        sec_info_t = QLabel("角色资料")
        sec_info_t.setStyleSheet(
            f"color:{q(_host_mod().C_GOLD, '#8A6A22')};font-size:11.5px;font-weight:700;")
        right.addWidget(sec_info_t)
        right.addSpacing(5)
        self._lb_info = QLabel("")
        self._lb_info.setWordWrap(True)
        self._lb_info.setTextFormat(Qt.RichText)
        self._lb_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lb_info.setStyleSheet(
            f"color:{q('#CBD3E0', '#2E2A25')};font-size:12px;")
        right.addWidget(self._lb_info)
        self._update_info_text()

        right.addSpacing(11)
        right.addWidget(self._hairline())
        right.addSpacing(11)

        # 4) 同账号角色（无框清爽列表）
        sec_bound_t = QLabel("同账号角色")
        sec_bound_t.setStyleSheet(
            f"color:{q(_host_mod().C_GOLD, '#8A6A22')};font-size:11.5px;font-weight:700;")
        right.addWidget(sec_bound_t)
        right.addSpacing(4)
        self._lb_bound = QLabel("正在查询…")
        self._lb_bound.setWordWrap(True)
        self._lb_bound.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lb_bound.setStyleSheet(
            f"color:{q('#B8C2D1', '#4A433A')};font-size:12px;line-height:165%;")
        right.addWidget(self._lb_bound)

        right.addStretch(1)
        right.addSpacing(8)
        self.lb_status = QLabel("正在同步推栏名片与实时信息…")
        self.lb_status.setStyleSheet(
            f"color:{q('#757F90', '#8E8475')};font-size:10.5px;")
        right.addWidget(self.lb_status)

        body.addLayout(right, 1)
        self.v.addLayout(body)

    def _kpi_box(self, title, value, hint=""):
        q = self._qss
        box = QWidget()
        bv = QVBoxLayout(box)
        bv.setContentsMargins(0, 0, 8, 0)
        bv.setSpacing(2)
        v = QLabel(str(value))
        v.setAlignment(Qt.AlignCenter)
        v.setStyleSheet(
            f"color:{q('#F3EDE0', '#16130F')};font-size:17px;font-weight:700;")
        t = QLabel(title)
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet(
            f"color:{q('#8A95A6', '#7A7061')};font-size:11px;")
        bv.addWidget(v)
        bv.addWidget(t)
        return box, v

    def _update_info_text(self, bodily="", camp="", map_name="", rank_txt=""):
        q = self._qss
        r = self.role
        rid = str(r.get("role_id") or "—")
        force = str(r.get("force") or "—").strip() or "—"
        srv = str(r.get("server") or "—").strip() or "—"
        rows = [
            ("区服", srv),
            ("门派", force + (f"（{bodily}）" if bodily else "")),
            ("角色 ID", rid),
        ]
        if camp:
            rows.append(("阵营", camp))
        if rank_txt:
            rows.append(("段位", rank_txt))
        if map_name:
            rows.append(("位置", map_name))
        k_col = q("#8A95A6", "#83796B")
        v_col = q("#DCE2EC", "#26221D")
        trs = []
        for k, v in rows:
            ke = _html_esc(k) if "_html_esc" in globals() else k
            ve = str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            trs.append(
                f"<tr>"
                f"<td style='color:{k_col};padding:1.5px 14px 1.5px 0;white-space:nowrap;'>{ke}</td>"
                f"<td style='color:{v_col};padding:1.5px 0;'>{ve}</td>"
                f"</tr>"
            )
        self._lb_info.setText(
            "<table cellspacing='0' cellpadding='0'>" + "".join(trs) + "</table>"
        )

    def _start_load(self):
        tk = ""
        try:
            p = self.parent()
            if p is not None and isinstance(getattr(p, "cfg", None), dict):
                tk = str(p.cfg.get("jx3api_ticket") or "").strip()
        except Exception:
            tk = ""
        wk = _host_mod()._ZiliRoleCardWorker(self.role, self, ticket=tk)
        wk.done.connect(self._on_loaded)
        self._worker = wk
        wk.start()

    def _on_loaded(self, data):
        try:
            self._apply_data(data or {})
        except RuntimeError:
            pass

    def _apply_data(self, data):
        q = self._qss
        # 名片图（四角圆角，无外框）
        cpath = str(data.get("card_path") or "")
        if cpath and os.path.isfile(cpath):
            pm = QPixmap(cpath)
            if not pm.isNull():
                tw, th = 222, 304
                scaled = pm.scaled(tw, th, Qt.KeepAspectRatioByExpanding,
                                   Qt.SmoothTransformation)
                sx = max(0, (scaled.width() - tw) // 2)
                sy = max(0, int((scaled.height() - th) * 0.16))
                cropped = scaled.copy(sx, sy, tw, th)
                out = QPixmap(tw, th)
                out.fill(Qt.transparent)
                p = QPainter(out)
                p.setRenderHint(QPainter.Antialiasing, True)
                path = QPainterPath()
                path.addRoundedRect(QRectF(0, 0, tw, th), 10, 10)
                p.setClipPath(path)
                p.drawPixmap(0, 0, cropped)
                p.end()
                self.lb_card_img.setStyleSheet("background:transparent;border:none;")
                self.lb_card_img.setPixmap(out)
        else:
            err = str(data.get("card_err") or "")
            hint = "未生成游戏内名片" if ("为空" in err or not err) else f"名片暂不可用\n{err}"
            self.lb_card_img.setText(hint)

        like = data.get("like")
        self.lb_like.setText(f"◆ 获赞 {int(like):,}" if like else "获赞 —")

        badge = data.get("badge") or {}
        stranger = data.get("stranger") or {}

        gear = badge.get("gear")
        self._vl_gear.setText(f"{int(gear):,}" if gear else "—")
        qual = badge.get("qualification")
        if qual and str(self._vl_zili.text()) in ("", "—"):
            self._vl_zili.setText(f"{int(qual):,}")

        lv = stranger.get("level") or badge.get("level")
        self._vl_lv.setText(f"{int(lv)} 级" if lv else "—")

        if "gameLogin" in stranger:
            online = int(stranger.get("gameLogin") or 0) == 1
            self._vl_on.setText("● 在线" if online else "● 离线")
            col = q("#4CD98E", "#1E8E5A") if online else q("#8A95A6", "#8E8475")
            self._vl_on.setStyleSheet(f"color:{col};font-size:11.5px;font-weight:600;")
        else:
            self._vl_on.setText("● 未知")
            self._vl_on.setStyleSheet(
                f"color:{q('#8A95A6', '#8E8475')};font-size:11.5px;font-weight:600;")

        bodily = str(stranger.get("bodily") or "").strip()
        camp = str(stranger.get("campName") or stranger.get("camp") or "").strip()
        map_name = str(stranger.get("mapName") or "").strip()
        _rk = str(data.get("rank_txt") or badge.get("rank_txt") or "").strip()
        if _rk in ("-", "—", "–", "－"):
            _rk = ""
        _mmr = data.get("jjc_score")
        if _rk and _mmr:
            rank_txt = f"{_rk}（{int(_mmr)} 分）"
        elif _rk:
            rank_txt = _rk
        elif _mmr:
            rank_txt = f"{int(_mmr)} 分"
        else:
            rank_txt = "暂无"
        self._update_info_text(bodily=bodily, camp=camp, map_name=map_name, rank_txt=rank_txt)

        bound = data.get("bound_roles") or []
        if bound:
            lines = []
            for cand in bound[:5]:
                if not isinstance(cand, dict):
                    continue
                cn = str(cand.get("name") or "—")
                cf = str(cand.get("kungfu") or cand.get("force") or "").strip()
                cs = str(cand.get("server") or "").split("/")[-1].strip()
                parts = [cn] + ([cf] if cf else []) + ([cs] if cs else [])
                lines.append(" · ".join(parts))
            if len(bound) > 5:
                lines.append(f"…另 {len(bound) - 5} 个绑定角色")
            self._lb_bound.setText("\n".join(lines))
        else:
            self._lb_bound.setText("未公开或未查到其他绑定角色")

        errs = data.get("errors") or []
        if data.get("demo"):
            self.lb_status.setText("演示数据预览（真实点击头像将拉取推栏实时名片与状态）")
        elif errs:
            self.lb_status.setText("部分字段暂缺：" + "；".join(errs[:2]))
        else:
            self.lb_status.setText("已同步推栏实时数据")

    def reject(self):
        if self._worker is not None:
            try:
                self._worker.done.disconnect(self._on_loaded)
            except Exception:
                pass
            self._worker = None
        super().reject()



class AddRoleDialog(QDialog):
    """点空名片加号弹出的「添加角色」：从魔盒添加 / 角色搜索 / 推栏名搜索 / 本机角色添加

    魔盒那条只把用户带到顶部的连接入口（角色仍由魔盒账号管理，本工具不代绑）；
    下面两条是真搜索：搜到的候选列在框里，点一个就加进名片墙。
    角色名走 自建库 → 推栏昵称 → JX3API，前两步不要令牌。
    """

    picked = Signal(str)          # box：跳到顶部「连接魔盒」入口
    chosen = Signal(dict)         # 选中的候选（_role_cand 结构）

    def __init__(self, parent, done_text="完成", token=""):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self._drag = None
        self._cands = []
        self._worker = None
        self._active_input = ""
        self._auto_add_single = False
        self.token = str(token or "")
        # 传主窗的客户端路径：不传会退回硬编码 5 个安装目录，非标准路径用户
        # 拿不到本机角色。parent 为 None（自检构造）时退回无参查找。
        _root = ""
        try:
            if parent is not None and hasattr(parent, "_money_root"):
                _root = os.path.dirname(parent._money_root() or "")
        except Exception:
            _root = ""
        self.local_roles = self._load_local_roles(_root)

        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(26, 22, 26, 28)
        card = _host_mod().GlassCard(self, 20, _host_mod().C_GOLD, solid=True)
        wrap.addWidget(card)
        sh = QGraphicsDropShadowEffect(self)
        sh.setBlurRadius(46)
        sh.setOffset(0, 10)
        sh.setColor(QColor(0, 0, 0, 200))
        card.setGraphicsEffect(sh)

        v = QVBoxLayout(card)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(11)

        head = QHBoxLayout()
        t = QLabel("添加角色")
        t.setObjectName("dlgTitle")
        head.addWidget(t)
        head.addStretch(1)
        head.addWidget(_host_mod()._make_dialog_close_btn(self.reject), 0, Qt.AlignTop)
        v.addLayout(head)

        # ① 从魔盒添加（怎么绑定在顶部那个问号里，这行不再写说明文字）
        self.btn_box = self._mk_btn("从魔盒添加", "box")
        v.addWidget(self._row(self.btn_box, None))

        # ② 角色名搜索：角色名 → 候选（同名多服会全列出来）
        self.btn_role = self._mk_btn("角色名搜索", tone="role")
        self.ed_role = self._mk_edit("输入格式：角色名 区服（如：点点回忆 破阵子）")
        self.btn_role.clicked.connect(lambda: self._search("role"))
        self.ed_role.returnPressed.connect(lambda: self._search("role"))
        self.ed_role.textChanged.connect(lambda _t: self._on_input_changed("role"))
        v.addWidget(self._row(self.btn_role, self.ed_role))

        # ③ 推栏名搜索：推栏昵称 → 昵称名下的角色
        self.btn_nick = self._mk_btn("推栏名搜索", tone="nick")
        self.ed_nick = self._mk_edit("输入推栏名")
        self.btn_nick.clicked.connect(lambda: self._search("person"))
        self.ed_nick.returnPressed.connect(lambda: self._search("person"))
        self.ed_nick.textChanged.connect(lambda _t: self._on_input_changed("person"))
        v.addWidget(self._row(self.btn_nick, self.ed_nick))

        # ④ 本机角色添加：读本地茗伊角色列表（零联网/零令牌），手输或下拉点选后
        # 用 ownerkey 低 32 位当 roleId 直接加进名片墙。
        self.btn_local = self._mk_btn("本机角色添加", tone="local")
        self.cmb_local = _host_mod().LocalRoleCombo(self.local_roles, self)
        self.btn_local.clicked.connect(self._add_local)
        self.cmb_local.ed.returnPressed.connect(self._add_local)
        self.cmb_local.ed.textChanged.connect(lambda _t: self._on_input_changed("local"))
        v.addWidget(self._row(self.btn_local, self.cmb_local))

        # 候选：搜到才出现，一行一个「角色名 · 双线区/破阵子 · 苍云」
        self.list = QListWidget()
        self.list.setObjectName("addRoleList")
        self.list.setFixedHeight(0)
        self.list.setVisible(False)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 只设容器，不碰 ::item —— 深色 / 浅色皮肤都要能看清；选中态由委托自绘
        self.list.setItemDelegate(_host_mod()._CandRowDelegate(self.list))
        self.list.setStyleSheet(
            "QListWidget { background: rgba(127,127,127,0.06);"
            "border: 1px solid rgba(127,127,127,0.18); border-radius: 10px;"
            "padding: 4px; outline: 0; font-size: 12px;"
            "selection-background-color: rgba(90,150,255,90);"
            "selection-color: #FFFFFF; }")
        self.list.itemSelectionChanged.connect(self._sync_done)
        self.list.itemDoubleClicked.connect(lambda _i: self._pick())
        v.addWidget(self.list)

        # 状态行：只在「搜索中 / 没搜到」时说话
        self.tip = QLabel("")
        self.tip.setObjectName("dlgLine")
        self.tip.setWordWrap(True)
        self.tip.setVisible(False)
        v.addWidget(self.tip)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_done = QPushButton(done_text)
        self.btn_done.setObjectName("priBtn")
        self.btn_done.setCursor(Qt.PointingHandCursor)
        self.btn_done.clicked.connect(self._pick)
        bottom.addWidget(self.btn_done)
        v.addLayout(bottom)
        # 加宽对话框：四行的框一起变长，「本机角色添加」六个字的按钮也不挤
        self.setFixedWidth(640)

    # ── 小件 ──
    # 三个入口各给一个色调，扫一眼就能分出是哪个入口（深色皮肤 / 浅色皮肤两套文字色）
    _TONE = {
        "box":  ((90, 150, 255), "#B7CEFF", "#1B4C9E"),    # 魔盒：蓝
        "role": ((217, 185, 106), "#F0DAA6", "#755613"),   # 角色名：金
        "nick": ((150, 120, 255), "#CFC0FF", "#45288F"),   # 推栏名：紫
        "local": ((96, 176, 148), "#BFE9D6", "#17604A"),   # 本机角色：青绿
    }

    @staticmethod
    def _load_local_roles(root=""):
        """本机茗伊角色列表：{name, server, zone, force_cn, role_cn, ownerkey, role_id}。

        ownerkey 是 18 位 GUID；低 32 位就是名片接口要的 roleId（重制版 0x40 高位
        那批已验证过）。失败返回空列表，缺数据时这一行只是不可用，不拖垮弹窗。
        root 由调用方传设置里的客户端路径（zhcn_hd 根），不传则退回硬编码查找。
        """
        out = []
        try:
            if _host_mod().jcl_calc is None:
                return out
            # list_roles 收的是「db 文件路径」不是根目录：先 find_equip_db
            # 解析出 equip_stat.v4.db，否则传目录会被当文件 copy 而 PermissionError。
            db = _host_mod().jcl_calc.find_equip_db(root) if root else _host_mod().jcl_calc.find_equip_db()
            for r in _host_mod().jcl_calc.list_roles(db):
                ok = str(r.get("ownerkey") or "").strip()
                name = str(r.get("name") or "").strip()
                if not (ok and name):
                    continue
                try:
                    rid = str(int(ok) & 0xFFFFFFFF)
                except (ValueError, TypeError):
                    rid = ""
                out.append({
                    "name": name,
                    "server": str(r.get("server") or "").strip(),
                    "zone": "",
                    "force_cn": str(r.get("force_cn") or "").strip(),
                    "role_cn": str(r.get("role_cn") or "").strip(),
                    "ownerkey": ok,
                    "role_id": rid,
                })
        except Exception:
            return []
        return out

    def _add_local(self):
        """把本机角色（下拉选中或手输匹配）的候选发给主窗，写进名片墙。"""
        txt = self.cmb_local.ed.text().strip()
        if not txt:
            self.cmb_local.ed.setFocus()
            return
        picked = self.cmb_local.picked
        if picked is None:
            # 手输：按名字精确 / 子串匹配本机角色
            picked = next((r for r in self.local_roles
                           if r["name"] == txt), None)
            if picked is None:
                picked = next((r for r in self.local_roles
                               if txt in r["name"] or r["name"] in txt), None)
        if picked is None:
            self._tip("本机角色里没找到「%s」，点右侧 ▾ 从列表里选一个" % txt)
            return
        rid = picked.get("role_id") or ""
        ok = picked.get("ownerkey") or ""
        if not rid:
            self._tip("这个角色的 ID 读不出来，换一个再试")
            return
        # 大区从金钱快照补（同一 GUID），补不到就留空，不影响名片裸查
        zone = ""
        try:
            if _host_mod().mingyi_money is not None:
                mv = _host_mod().mingyi_money.load_role_money().get(ok) or {}
                zone = str(mv.get("region") or "")
        except Exception:
            pass
        self.chosen.emit({
            "roleid": rid,
            "global_id": ok,
            "name": _host_mod()._strip_role_server_suffix(picked.get("name") or "", picked.get("server") or ""),
            "zone": zone,
            "server": picked.get("server") or "",
            "kungfu": picked.get("force_cn") or "",
        })
        self.accept()

    def _mk_btn(self, text, act="", tone=""):
        b = QPushButton(text)
        b.setObjectName("addRoleBtn")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedSize(108, 34)   # 四个按钮统一加宽，「本机角色添加」六字不贴边
        # 关掉自动默认按钮：第一个按钮会被 QDialog 画成「默认」，三行就不一样深了
        b.setAutoDefault(False)
        b.setFocusPolicy(Qt.NoFocus)
        rgb, fg_dark, fg_light = self._TONE.get(
            tone or act, ((127, 127, 127), "", ""))
        r, g, bl = rgb
        bg = _host_mod().ui_a(0.16, 0.13)
        bg_h = _host_mod().ui_a(0.26, 0.22)
        bd = _host_mod().ui_a(0.42, 0.40)
        fg = (_host_mod().ui_c(fg_dark, fg_light).name() if fg_dark
              else _host_mod().ui_c("#C9D2E0", "#3A4556").name())
        b.setStyleSheet(
            f"QPushButton {{ background: rgba({r},{g},{bl},{bg});"
            f"border: 1px solid rgba({r},{g},{bl},{bd}); border-radius: 8px;"
            f"font-size: 12px; color: {fg}; }}"
            f"QPushButton:hover {{ background: rgba({r},{g},{bl},{bg_h}); }}"
            "QPushButton:disabled { color: rgba(127,127,127,0.55);"
            " background: rgba(127,127,127,0.10);"
            " border-color: rgba(127,127,127,0.20); }")
        if act:
            b.clicked.connect(lambda: self._choose(act))
        return b

    @staticmethod
    def _mk_edit(ph):
        ed = QLineEdit()
        ed.setObjectName("charInput")
        # 全局 QSS 里 QLineEdit 有 height:38px / min-height:34px，会盖掉 setFixedHeight，
        # 结果输入框比左边的按钮高 6px、还往下沉一截。这里把高度钉死成 32（+边框 = 34），
        # 与按钮同高，再靠布局 AlignVCenter 对齐。
        ed.setStyleSheet(
            "QLineEdit#charInput { height: 32px; min-height: 32px; max-height: 32px; }")
        ed.setFixedHeight(34)
        ed.setPlaceholderText(ph)
        return ed

    def _row(self, btn, right):
        row = QFrame()
        row.setObjectName("addRoleRow")
        row.setStyleSheet(
            "QFrame#addRoleRow { background: rgba(127,127,127,0.07);"
            "border: 1px solid rgba(127,127,127,0.18); border-radius: 10px; }")
        h = QHBoxLayout(row)
        h.setContentsMargins(11, 8, 11, 8)
        h.setSpacing(12)
        h.addWidget(btn, 0, Qt.AlignVCenter)
        if right is None:
            h.addStretch(1)
        elif isinstance(right, str):
            lb = QLabel(right)
            lb.setObjectName("dlgLine")
            lb.setWordWrap(True)
            h.addWidget(lb, 1, Qt.AlignVCenter)
        else:
            h.addWidget(right, 1, Qt.AlignVCenter)
        return row

    def _tip(self, txt=""):
        self.tip.setText(str(txt or ""))
        self.tip.setVisible(bool(txt))
        self.adjustSize()

    def _on_input_changed(self, kind):
        self._active_input = kind
        if hasattr(self, "list") and self.list.isVisible():
            self._cands = []
            self.list.clear()
            self.list.setVisible(False)
            self.list.setFixedHeight(0)
            self.adjustSize()
        if hasattr(self, "tip") and self.tip.isVisible():
            self._tip("")
        self._sync_done()

    # ── 搜索 ──
    def _search(self, mode, auto_add_single=False):
        w = self._worker
        if w is not None and w.isRunning():
            return
        ed = self.ed_role if mode == "role" else self.ed_nick
        text = ed.text().strip()
        if not text:
            ed.setFocus()
            return
        self._active_input = mode
        self._auto_add_single = bool(auto_add_single)
        btn = self.btn_role if mode == "role" else self.btn_nick
        btn.setEnabled(False)
        self.btn_done.setEnabled(False)
        self._tip("搜索中…")
        self._worker = _host_mod().RoleSearchWorker(self, mode, text, self.token)
        self._worker.done.connect(self._on_found)
        self._worker.start()

    def _on_found(self, mode, cands, note):
        self.btn_role.setEnabled(True)
        self.btn_nick.setEnabled(True)
        self.btn_done.setEnabled(True)
        auto_add = self._auto_add_single
        self._auto_add_single = False
        self._cands = list(cands or [])
        self.list.clear()
        for c in self._cands:
            where = " · ".join(x for x in (
                "/".join([p for p in (c.get("zone"), c.get("server")) if p]),
                c.get("kungfu")) if x)
            label = c.get("name") or ""
            if where:
                label += "　" + where
            if c.get("nick") and c["nick"] != c.get("name"):
                label += "　推栏：" + c["nick"]
            it = QListWidgetItem(label)
            it.setSizeHint(QSize(0, 30))
            self.list.addItem(it)
        n = len(self._cands)
        if n == 1 and auto_add:
            self.chosen.emit(dict(self._cands[0]))
            self.accept()
            return
        if n:
            self.list.setVisible(True)
            self.list.setFixedHeight(min(n, 4) * 30 + 10)
            self.list.setCurrentRow(0)    # 默认选中第一条，底部按钮随之变「添加到名片」
            if auto_add and n > 1:
                self._tip(note or f"找到 {n} 个角色，请选中后点「添加到名片」")
            else:
                self._tip(note or "")
        else:
            self.list.setVisible(False)
            self.list.setFixedHeight(0)
            self._tip(note or "没找到")
        self._sync_done()

    def _sync_done(self):
        if not hasattr(self, "btn_done"):
            return
        sel = bool(self.list.isVisible() and self.list.selectedItems())
        has_input = bool(
            self.cmb_local.picked is not None
            or self.cmb_local.ed.text().strip()
            or self.ed_role.text().strip()
            or self.ed_nick.text().strip()
        )
        self.btn_done.setText("添加到名片" if (sel or has_input) else "完成")

    # ── 结果 ──
    def _pick(self):
        w = self._worker
        if w is not None and w.isRunning():
            return
        i = self.list.currentRow()
        if self.list.isVisible() and self.list.selectedItems() \
                and 0 <= i < len(self._cands):
            self.chosen.emit(dict(self._cands[i]))
            self.accept()
            return
        order = [self._active_input, "local", "role", "person"]
        seen = set()
        for kind in order:
            if not kind or kind in seen:
                continue
            seen.add(kind)
            if kind == "local" and (
                self.cmb_local.picked is not None or self.cmb_local.ed.text().strip()
            ):
                self._add_local()
                return
            if kind == "role" and self.ed_role.text().strip():
                self._search("role", auto_add_single=True)
                return
            if kind == "person" and self.ed_nick.text().strip():
                self._search("person", auto_add_single=True)
                return
        self.accept()

    def _choose(self, act):
        self.picked.emit(act)
        self.accept()

    def _stop_worker(self):
        """关窗前把搜索线程收干净：QThread 还在跑时被销毁会直接 abort"""
        w = self._worker
        self._worker = None
        if w is not None and w.isRunning():
            w.quit()
            w.wait(3000)

    def done(self, r):
        self._stop_worker()
        super().done(r)

    def paintEvent(self, e):
        return

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)



class CharCard(QFrame):
    """角色信息页的一张竖版名片卡：名片图在上，资料与数据依次在下。

    一排 5 张从左到右直接并列，每张都显示自己角色的完整信息；
    没有角色的位置是虚线框 + 中间加号，点一下去魔盒绑定新角色。
    """

    picked = Signal(int)
    refresh = Signal(int)        # 右上角那枚 ↻：只刷这一张（不碰别的角色）
    # 四格数字点一下 → 跳对应模块并切到这个角色。
    # kind: gear / sen / qiyu / jjc；后两个参数是 jx3id 和原始全名，
    # 主窗优先按 jx3id 精确匹配，匹配不到再退到名字。
    stat_clicked = Signal(str, str, str)
    # 2026-11-24 像素级还原「首页_水墨版.html」：浅色纸卡 + 顶部真人名片图。
    # 设计稿窗口 1120 / 侧栏 200 / 内容 padding 16*2 / 5 卡 gap 12
    # → 每卡 (1120-200-32-48)/5 = 168（墨白皮肤严格按这个来）。
    # 其它皮肤仍沿用原来的 160 宽，不改它们的版式。
    # art 区固定 190 高（object-fit:cover / object-position:center 18%），
    # 信息区按设计稿算出来是 152（上 9 / 下 11 + 名字 21 + chips 2×18+4 + 数据 2×26+5）
    CARD_W, CARD_H = 160, 350
    ART_H = 190
    INFO_H = 160                              # 信息区固定高：art = 卡高 - INFO_H
    # 小屏幕只压名片图区，信息区不压
    MIN_H = 310

    def __init__(self, idx, parent=None):
        super().__init__(parent)
        if _host_mod().INK_UI["on"]:
            self.CARD_W = 168
            # 真人立绘整图完整显示且顶部贴边：竖图 570×758 铺满 168 宽正好 223 高，
            # 图区就给 223，图片顶边贴住卡片顶、不留纸白横带；底部仍是直角。
            self.ART_H = 223
            # 2026-11-27：名字行原来是 17px 宋体压在 21px 槽里、顶部只留 6px，
            # 字的上沿盖住了立绘底边；加上帮会下的金钱行，内容实际要 ~169px。
            # 信息区抬到 175 并把顶部 margin 从 6 加到 12：字整体下移、卡框加长，
            # 立绘区 223 不变（图不被压缩）。
            self.INFO_H = 175
            self.CARD_H = self.ART_H + self.INFO_H
        self.idx = idx
        self.role = None
        self.jx3id = ""
        self._avatar_path = ""      # 换肤时按新主题重刷线稿用
        self._avatar_fill = False
        self._avatar_initial = ""   # 兜底姓氏牌的字（不知道体型时用）
        self._force = ""            # 当前门派（决定整卡背景纹理）
        self._bg_pix = None
        self.setObjectName("charCard")
        self.setProperty("kind", "empty")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(self.CARD_W, self.CARD_H)
        if _host_mod().INK_UI["on"]:
            # 设计稿 .card：box-shadow 0 6px 16px rgba(22,19,15,.07)
            _sh = QGraphicsDropShadowEffect(self)
            _sh.setBlurRadius(16)
            _sh.setOffset(0, 6)
            _sh.setColor(QColor(22, 19, 15, 18))
            self.setGraphicsEffect(_sh)
        self._h = self.CARD_H          # 当前实际高度（小屏会被 fit_height 压低）

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)

        # 单张刷新（2026-11-21）：名片图右上角一枚小 ↻，只刷这一张卡。
        # 号多又开了 API 的用户不该为了一张卡把所有人的额度都花一遍。
        # 不加悬停提示（本页已按要求全清），按钮本身就是说明。
        self.btn_refresh = QToolButton(self)
        self.btn_refresh.setObjectName("cardRefresh")
        self.btn_refresh.setText("↻")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.setFixedSize(20, 20)
        self.btn_refresh.clicked.connect(lambda: self.refresh.emit(self.idx))
        self.btn_refresh.hide()

        # 空位页：整格虚线框，中间一个加号
        e = QWidget()
        ev = QVBoxLayout(e)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(4 if not _host_mod().INK_UI["on"] else 9)   # 设计稿 .empty：gap 9
        ev.addStretch(1)
        if _host_mod().INK_UI["on"]:
            # 设计稿的加号是两根 2px 墨条拼的 26×26，不是「+」字符
            plus = _host_mod().PlusMark()
        else:
            plus = QLabel("+")
            plus.setObjectName("charCardPlus")
            plus.setAlignment(Qt.AlignCenter)
        ev.addWidget(plus, 0, Qt.AlignHCenter)
        hint = QLabel("添加角色")
        hint.setObjectName("charCardHint")
        hint.setAlignment(Qt.AlignCenter)
        ev.addWidget(hint)
        ev.addStretch(1)
        self.stack.addWidget(e)

        # 角色页（像素级照「首页_水墨版.html」）：
        #   art 真人名片图（铺满卡宽，顶部 18% 取景）+ 左下 ◆获赞 + 右下状态
        #   → 名字 / 体型·等级 → 五个小 chip → 两行数据（3+2）
        r = QWidget()
        rv = QVBoxLayout(r)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(0)

        # ── 名片图区：160 宽 × 190 高，cover 裁切，底部一道发丝线 ──
        portrait = QFrame()
        portrait.setObjectName("charArt")
        # 立绘必须落在卡片边框「里面」：QLabel 是子控件，永远画在父控件的
        # QSS 边框之上，按 CARD_W 铺满会把左右上三边 1px 描边盖掉，圆角处
        # 还会比内弧凸出去一截（用户 11-29 圈出来的两个方角）。
        # 正解：图从卡片内容区 (1,1) 起画，mask 圆角 = 边框内径（14-1=13），
        # 后再补右/下那 1px 到外框边，左/上仍让出圆角描边。
        portrait.setFixedSize(self.CARD_W, self.ART_H)
        self.art = portrait
        self.img = QLabel(portrait)
        self.img.setObjectName("charCardImg")
        # QSS 的 1px border 已经把内容区内缩了 1px，portrait 本身就在 (1,1)，
        # img 再 move 会多让出一圈纸白横带（实测顶部 2px 黄条），保持 (0,0)。
        # 顶部/左侧仍留 1px 给外框圆角；右侧和下侧要一直贴到外框，
        # 不能像上一版那样四边都内缩 1px（用户截图里右/下会露出一条缝）。
        self.img.setFixedSize(self.CARD_W - 1, self.ART_H - 1)
        self.img.setAlignment(Qt.AlignCenter)
        self.img.setScaledContents(False)
        # 左下评分胶囊「◆ 3,442」
        self.like = _host_mod().PillLabel(QColor(22, 19, 15, 184), radius=10, parent=portrait,
                              role="score")
        self.like.setObjectName("charArtScore")
        self.like.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.like.hide()
        # 右下在线状态胶囊「离线」
        self.lb_online = _host_mod().PillLabel(QColor(251, 249, 244, 219),
                                   QColor(22, 19, 15, 89), radius=5,
                                   parent=portrait, role="state")
        self.lb_online.setObjectName("charArtState")
        self.lb_online.setAlignment(Qt.AlignCenter)
        # 兼容旧调用：lb_app 是隐藏影子，三态已合到 lb_online
        self.lb_app = QLabel("")
        self.lb_app.setObjectName("charOnline")
        self.lb_app.hide()
        rv.addWidget(portrait, 0, Qt.AlignTop)

        # ── 信息区：padding 9 / 10 / 11，名字 → chips → 数据 ──
        col = QWidget()
        col.setObjectName("charInfo")
        self._info_col = col
        cv = QVBoxLayout(col)
        if _host_mod().INK_UI["on"]:
            # 2×2 胶囊 + 帮会行 + 金钱行 + 四列数据；顶部 12px 让名字不压立绘
            cv.setContentsMargins(10, 12, 10, 8)
            cv.setSpacing(4)
        else:
            cv.setContentsMargins(9, 8, 10, 10)
            cv.setSpacing(6)

        self.name_row = QWidget()
        self.name_row.setFixedHeight(21)
        nh = QHBoxLayout(self.name_row)
        nh.setContentsMargins(0, 0, 0, 0)
        nh.setSpacing(5)
        self.lb_name = QLabel("—")
        self.lb_name.setObjectName("charName")
        self.lb_name.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lb_name.setFixedHeight(21)
        nh.addWidget(self.lb_name, 0, Qt.AlignLeft)
        self.lb_level = QLabel("")       # 「成女 · 50 级」：体型由 set_profile 补
        self.lb_level.setObjectName("charBodyLv")
        self.lb_level.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.lb_level.setFixedHeight(21)
        nh.addWidget(self.lb_level, 1, Qt.AlignLeft)
        self._name_full = ""            # 原始全名（含 @后缀，仅 tooltip 用）
        self._name_display = ""         # 显示名：@ 后缀不显示，只留 @ 前面
        cv.addWidget(self.name_row)

        # 兼容旧标签清理入口（两种版式都要有这个引用）
        self.tags = QVBoxLayout()

        if _host_mod().INK_UI["on"]:
            # 墨白版式：2×2 四枚胶囊 = 服务器 / 阵营 / 门派 / 体型。
            # 大区（双线区）不再占格；体型从名字行挪进来，名字行只留等级。
            # 取不到就写「字段：/」，四格常驻，别让卡片高度跳动。
            panel = QFrame()
            panel.setObjectName("charInfoPanel")
            panel.setStyleSheet(
                "QFrame#charInfoPanel { background: transparent; border: none; }")
            pg = QGridLayout(panel)
            pg.setContentsMargins(6, 5, 6, 5)
            pg.setHorizontalSpacing(5)
            pg.setVerticalSpacing(4)
            self.lb_server = self._chip(pg, 0, 0, "服务器：/")  # 破阵子
            self.lb_camp = self._chip(pg, 0, 1, "阵营：/")      # 恶人谷
            self.lb_job = self._chip(pg, 1, 0, "门派：/")       # 丐帮
            self.lb_body = self._chip(pg, 1, 1, "体型：/")      # 成女
            # 旧代码仍会写 lb_zone（大区）；墨白不放这一格，给隐藏壳子兜住引用。
            self.lb_zone = QLabel("")
            self.lb_zone.hide()
            cv.addWidget(panel)

            _rule = "background: rgba(22,19,15,0.18); border: none;"
            # 四列之间的竖线要一眼看得见：0.18 的淡灰夹在两个墨黑数字中间基本消失，
            # 视觉上两列就并成一串。加粗到 0.34，仍比正文浅，但足以分开数字。
            _vrule = "background: rgba(22,19,15,0.34); border: none;"
            ln1 = QFrame(); ln1.setFixedHeight(1); ln1.setStyleSheet(_rule)
            cv.addWidget(ln1)
            self.lb_identity = QLabel("帮会 · /")
            self.lb_identity.setObjectName("charIdentityLine")
            self.lb_identity.setAlignment(Qt.AlignCenter)
            self.lb_identity.setFixedHeight(16)
            # 颜色交给全局 QSS（QLabel#charIdentityLine）：浅色 #3E3A34、
            # 玄夜 #C4BAA8。原来内联写死 #3E3A34，深色下帮会看不清。
            cv.addWidget(self.lb_identity)
            # 帮会下面一行：本地茗伊角色金钱（金条 / 金元宝 / 银元宝 / 铜钱）。
            # 数字照游戏货币栏排，但不加千位逗号；拿不到数据就整行留空。
            self.lb_money = QLabel("")
            self.lb_money.setObjectName("charMoneyLine")
            self.lb_money.setAlignment(Qt.AlignCenter)
            self.lb_money.setFixedHeight(14)
            cv.addWidget(self.lb_money)
            ln2 = QFrame(); ln2.setFixedHeight(1); ln2.setStyleSheet(_rule)
            cv.addWidget(ln2)

            # 四列数据：标题在上、数值在下，列间一道竖线
            stats = QGridLayout()
            stats.setContentsMargins(0, 0, 0, 0)
            # 2026-11-25：原来 hspacing=0，四列数字贴在一起（17511|180195 会读成
            # 一个错乱的巨数）。11px 字号下四列自然宽 107px + 3 根竖线，
            # 卡内可用 146px：间距给 4px 会超 1px（资历列被裁掉尾数），3px 正好。
            stats.setHorizontalSpacing(3)
            stats.setVerticalSpacing(2)
            self.lb_gear = self._stat(stats, 0, 0, 1, "装备分")
            self.sen_num = self._stat(stats, 0, 2, 1, "资历数")
            self.lb_perfect = self._stat(stats, 0, 4, 1, "奇遇")
            self.rank_num = self._stat(stats, 0, 6, 1, "JJC")
            # 奇遇列要放「绝世|普通」两段（如 13|26），比其它列宽一点；
            # 竖线列固定 1px，数据列按 stretch 分配。
            for _c, _st in ((0, 3), (1, 0), (2, 3), (3, 0),
                            (4, 4), (5, 0), (6, 3)):
                stats.setColumnStretch(_c, _st)
            for _c in (1, 3, 5):
                _v = QFrame(); _v.setFixedWidth(1); _v.setStyleSheet(_vrule)
                stats.addWidget(_v, 0, _c, 2, 1)
            # 光靠 stretch 均分不够：六位资历（180195）在 11px 下要 33px，
            # 而 3:3:4:3 只分到 31px，尾巴会被 QLabel 直接裁掉（不出省略号）。
            # 这里按「每列最长的实际内容」定最小宽，剩下的余量再按 stretch 摊。
            for _c, _w in ((0, 30), (2, 34), (4, 30), (6, 26)):
                stats.setColumnMinimumWidth(_c, _w)
            # 普通奇遇这版不放进界面，但保留引用给旧 setter 写，避免 AttributeError
            self.lb_normal = QLabel("")
            self.lb_normal.hide()
            self.lb_event = self.lb_perfect
            self._stats_grid = stats
            cv.addLayout(stats)
        else:
            # 其它皮肤：保持原来的流式 chip + 两行数据版式
            chips = QGridLayout()
            chips.setContentsMargins(0, 0, 0, 0)
            chips.setHorizontalSpacing(4)
            chips.setVerticalSpacing(4)
            self.lb_zone = self._chip(chips, 0, 0, "—")
            self.lb_server = self._chip(chips, 0, 1, "—")
            self.lb_camp = self._chip(chips, 0, 2, "—")
            self.lb_job = self._chip(chips, 1, 0, "—")
            self.lb_identity = self._chip(chips, 1, 1, "帮会 · /", 2)
            cv.addLayout(chips)
            self.lb_money = QLabel("")
            self.lb_money.setObjectName("charMoneyLine")
            self.lb_money.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.lb_money.setFixedHeight(15)
            cv.addWidget(self.lb_money)

            stats = QGridLayout()
            stats.setContentsMargins(0, 0, 0, 0)
            stats.setHorizontalSpacing(4)
            stats.setVerticalSpacing(5)
            self.lb_gear = self._stat(stats, 0, 0, 2, "装备分")
            self.sen_num = self._stat(stats, 0, 2, 2, "资历")
            self.rank_num = self._stat(stats, 0, 4, 2, "3V3")
            self.lb_perfect = self._stat(stats, 2, 0, 3, "绝世")
            self.lb_normal = self._stat(stats, 2, 3, 3, "普通")
            self.lb_event = self.lb_perfect
            self._stats_grid = stats
            cv.addLayout(stats)
        cv.addStretch(1)

        rv.addWidget(col, 1)
        self.stack.addWidget(r)
        self.stack.setCurrentIndex(0)

        # 子控件不吃鼠标事件，点整张卡都能落到自己身上
        # 例外：右上角那枚 ↻ 必须自己收事件，否则点击会穿过去（v1.89 修的：
        # 这个循环把 btn_refresh 也设成穿透了，看起来有点、点了没反应）
        for w in self.findChildren(QWidget):
            if w is self.btn_refresh:
                continue
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.btn_refresh.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    @staticmethod
    def _chip(cont, *args):
        """资料小牌：10px 淡墨字 + 1px 细框 + 4px 圆角。

        墨白走 FlowLayout（设计稿 .chips 是 flex-wrap，宽度跟着文字走）：
          _chip(flow, "文字")
        其它皮肤仍走老的 QGridLayout：
          _chip(grid, row, col, "文字"[, span])
        """
        if len(args) == 1:
            text, row, col, span = args[0], None, None, 1
        else:
            row, col, text = args[0], args[1], args[2]
            span = args[3] if len(args) > 3 else 1
        lb = QLabel(text)
        lb.setObjectName("charTagChip")
        lb.setAlignment(Qt.AlignCenter)
        lb.setFixedHeight(18 if _host_mod().INK_UI["on"] else 17)
        if row is None:
            cont.addWidget(lb)
        else:
            cont.addWidget(lb, row, col, 1, span)
        return lb

    @staticmethod
    def _stat(grid, row, col, span, caption):
        """一格数据：上说明（9.5px）、下数字（12.5px 衬线），设计稿的两行 grid"""
        cap = QLabel(caption)
        cap.setObjectName("charStatCap")
        cap.setAlignment((Qt.AlignHCenter if _host_mod().INK_UI["on"] else Qt.AlignLeft) | Qt.AlignVCenter)
        cap.setFixedHeight(11 if _host_mod().INK_UI["on"] else 13)
        grid.addWidget(cap, row, col, 1, span)
        num = QLabel("—")
        num.setObjectName("charStatNum")
        num.setAlignment((Qt.AlignHCenter if _host_mod().INK_UI["on"] else Qt.AlignLeft) | Qt.AlignVCenter)
        num.setFixedHeight(15 if _host_mod().INK_UI["on"] else 18)
        grid.addWidget(num, row + 1, col, 1, span)
        return num

    def _clear_tags(self):
        while self.tags.count():
            it = self.tags.takeAt(0)
            sub = it.layout()
            if sub is not None:
                while sub.count():
                    jt = sub.takeAt(0)
                    w = jt.widget()
                    if w is not None:
                        self._drop_tag(w)
                try:
                    sub.setParent(None)
                except Exception:
                    pass
            else:
                w = it.widget()
                if w is not None:
                    self._drop_tag(w)

    @staticmethod
    def _drop_tag(w):
        """旧标签要当场隐藏：deleteLater 是排队删，
        在它真正销毁前仍会以默认 640×480 画在卡片上（金色块就是这么来的）"""
        w.hide()
        w.setParent(None)
        w.deleteLater()

    def set_card_width(self, w):
        """按内容区宽度调卡宽：5 张正好铺满（设计稿 168 是 1120 窗口下的值，
        我们窗口更宽，等比铺满才不会右边空一大条）。"""
        w = int(w)
        if w == self.CARD_W:
            return
        self.CARD_W = w
        # 墨白图区高度必须跟 __init__ 一致（223）：旧代码写死 190，
        # 只要窗口不是 1120 宽（cw≠168）就会把立绘压回 190、卡高从 380 变 347。
        # 非墨白才按卡宽等比缩放图区。
        self.ART_H = 223 if _host_mod().INK_UI["on"] else int(round(w * 190.0 / 168.0))
        self.CARD_H = self.ART_H + self.INFO_H
        self.art.setFixedWidth(w)
        self.art.setFixedHeight(self.ART_H)
        self.img.setFixedSize(w - 2, self.ART_H - 2)
        self._h = self.CARD_H
        self.setFixedSize(w, self._h)
        self._place_like()
        if self._avatar_path and os.path.isfile(self._avatar_path):
            self.set_avatar_file(self._avatar_path, self._avatar_fill)
        elif self._avatar_initial:
            self.set_avatar_initial(self._avatar_initial)
        elif self.stack.currentIndex() == 1:
            self.placeholder()

    def set_like(self, like):
        """获赞贴到名片图左下角「◆ 3,442」；None / 0 就不显示角标"""
        if like is None or like == "":
            self.like.hide()
            return
        try:
            n = int(like)
        except (TypeError, ValueError):
            n = None
        self.like.setText(f"◆ {n}" if n is not None else f"◆ {like}")
        self.like.show()
        self.like.adjustSize()
        self._place_like()

    def _place_like(self):
        """获赞胶囊贴名片图左下角、状态胶囊贴右下角（内缩 7px）"""
        parent = self.img.parentWidget()
        if parent is None:
            return
        if _host_mod().INK_UI["on"]:
            self.like.setFixedHeight(19)
        self.like.move(7, max(0, self.img.y() + self.img.height() - self.like.height() - 7))
        st = getattr(self, "lb_online", None)
        if st is not None:
            st.adjustSize()
            if _host_mod().INK_UI["on"]:
                st.setFixedHeight(19)
            st.move(max(0, self.img.x() + self.img.width() - st.width() - 7),
                    max(0, self.img.y() + self.img.height() - st.height() - 7))

    def _polish(self):
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def paintEvent(self, e):
        # 设计稿是浅色纸卡，没有门派纹理，卡片底 / 描边全交 QSS。
        super().paintEvent(e)
        if not (_host_mod().INK_UI["on"] and self.property("kind") == "empty"):
            return
        # .empty{ border:1.5px dashed rgba(22,19,15,.30); border-radius:14px }
        # Chrome 的 dash 是 3px 实 / 2px 空；QPen 的 dashPattern 以线宽为单位，
        # 线宽 1.5 → [2, 1.333] 正好 3 / 2。背景也一起画，避免 border:none 后
        # QSS 把圆角背景塌成方角。
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        # 2026-11-26：按用户要求空卡底色改 #F0E7DE（原来是半透明白）
        _sk = _host_mod().skin_of(_host_mod().CUR_SKIN["key"])
        _ec = (_sk.get("frame") if isinstance(_sk.get("frame"), str)
               else ("#F0E7DE" if _host_mod().CUR_SKIN["key"] == "ink" else _sk.get("panel")))
        _light = _host_mod().is_light_skin(_sk)
        _glass = bool(_host_mod().SCHOOL_BG.get("key") and not _light)
        if _glass:
            # 铺了门派底图：QSS 底层已是 rgba，这里只薄薄压一层烟熏，
            # 千万别再填不透明底色 —— 那样底下的图永远透不上来。
            _g = QColor(_ec)
            _g.setAlpha(40)
            p.fillPath(path, _g)
        elif _host_mod().SCHOOL_BG.get("key") and _light:
            # 浅色门派皮肤：空位卡跟大卡片保持一致（不透明 + 门派色淡染）。
            if _host_mod()._has_sect_white():
                _g = QColor(*_host_mod()._white_card_rgb())
                _g.setAlpha(_host_mod()._white_card_alpha())
            else:
                _g = QColor(_ec)
                _g.setAlpha(222)
            p.fillPath(path, _g)
        else:
            p.fillPath(path, QColor(_ec))
        pen = QPen(QColor(22, 19, 15, 77), 1.5)
        if _host_mod()._has_sect_white() and _light:
            pen = QPen(QColor(22, 19, 15, 56), 1.5)
        if _host_mod().SCHOOL_BG.get("key") and not _light:
            # 玻璃底上原来的近黑虚线看不见，换成浅暖线；默认皮肤不动
            pen = QPen(QColor(237, 229, 214, 64), 1.5)
        pen.setDashPattern([1.5, 1.7])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.end()

    def fit_height(self, h):
        """矮屏只缩顶部名片图区（art），信息区高度固定不动。"""
        h = int(max(self.MIN_H, min(self.CARD_H, h)))
        if h == self._h:
            return
        self._h = h
        self.setFixedSize(self.CARD_W, h)
        art_h = max(90, h - self.INFO_H)
        self.art.setFixedHeight(art_h)
        self.img.setFixedSize(self.CARD_W - 2, art_h - 2)
        self._place_like()
        # 图片按新框重新 cover 一遍
        if self._avatar_path and os.path.isfile(self._avatar_path):
            self.set_avatar_file(self._avatar_path, self._avatar_fill)
        elif self._avatar_initial:
            self.set_avatar_initial(self._avatar_initial)
        elif self.stack.currentIndex() == 1:
            self.placeholder()

    def placeholder(self, txt="暂无名片"):
        self._avatar_path = ""
        self._avatar_fill = False
        self._avatar_initial = ""
        self.art.setStyleSheet("")      # 清掉真人立绘时设的透明底，交回 QSS
        self.img.setPixmap(QPixmap())
        self.img.setStyleSheet(
            "background:rgba(22,19,15,0.035);"
            "border:none;color:#7A746B;font-size:12px;")
        self.img.setText(txt)

    def set_avatar_initial(self, ch=""):
        """不知道体型时的兜底：姓字牌（不猜性别，也不会空成一块）"""
        self._avatar_path = ""
        self._avatar_fill = False
        self._avatar_initial = (str(ch or "").strip()[:1]) or "侠"
        self.art.setStyleSheet("")      # 清掉真人立绘时设的透明底
        self.img.setStyleSheet("")      # 去掉占位虚线，边框交回 QSS
        self.img.setText("")
        self.img.setPixmap(_host_mod().initial_avatar_pixmap(self._avatar_initial,
                                                 self.img.width(), self.img.height()))

    def set_avatar_file(self, path, fill=False):
        """设计稿的 art 区：图片 cover 铺满、object-position:center 18%（偏上取景）。"""
        self._avatar_path = str(path)
        self._avatar_fill = bool(fill)
        self._avatar_initial = ""
        pm = QPixmap(str(path))
        if pm.isNull():
            self.placeholder()
            return
        # 滤镜缓存按「源图」算键：下面的 canvas 每次都是新建的，拿它的
        # cacheKey 当键必然 miss，同一张头像会被逐像素重算十几遍。
        src_key = pm.cacheKey()
        self.img.setStyleSheet("")
        self.img.setText("")
        if fill and _host_mod()._is_school_vector(path):
            # 门派纹章：深色徽标压到浅灰底，等比居中
            pm = _host_mod()._vector_ink_pixmap(str(path), pm) or pm
        if fill:
            # 默认图（门派纹章 / 内置线稿）不是真人名片：等比缩进框里居中，
            # 别按 cover 裁——纹章被放大裁掉一半会变成一块看不懂的色块。
            self.art.setStyleSheet("")   # 纹章用 QSS 自带底色，保持原样
            pm = pm.scaled(self.img.size(), Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
            canvas = QPixmap(self.img.size())
            canvas.fill(QColor(0, 0, 0, 0))
            pt = QPainter(canvas)
            pt.setRenderHint(QPainter.SmoothPixmapTransform)
            pt.drawPixmap((self.img.width() - pm.width()) // 2,
                          (self.img.height() - pm.height()) // 2, pm)
            pt.end()
            self.img.setPixmap(self._decorate_art(canvas, fade=False))
            return
        # 真人立绘必须铺满图区左右（用户 11-25 再次纠正：两侧不能留纸白）。
        # 用 cover 等比放大到宽高都盖住图区；顶部贴边对齐，多出来的高度
        # 全部裁在底部——头顶不会被切，左右也贴住卡片边框。
        # 之前的 KeepAspectRatio「完整显示」会在竖图两侧露纸白边，已弃用。
        pm = pm.scaled(self.img.size(), Qt.KeepAspectRatioByExpanding,
                       Qt.SmoothTransformation)
        canvas = QPixmap(self.img.size())
        canvas.fill(_host_mod().ink_paper_color() if _host_mod().INK_UI["on"] else QColor(0, 0, 0, 0))
        pt = QPainter(canvas)
        pt.setRenderHint(QPainter.SmoothPixmapTransform)
        # cover 后 pm 宽度 >= 图区宽，x 取负数居中；y 固定 0 贴顶，
        # 底部超出部分自然被 canvas 裁掉。
        pt.drawPixmap((self.img.width() - pm.width()) // 2, 0, pm)
        pt.end()
        if _host_mod().INK_UI["on"]:
            canvas = self._css_filter(canvas, src_key)
        # 真人立绘顶部圆角外要露出卡片纸白。pixmap 已裁成透明圆角，但
        # img(QSS #DCD7C9) 和 art(QSS #E7E3D8) 自带底色会从透明处透出一圈
        # 灰弧。这两层对真人立绘设透明，让卡片底直接透上来；art 的发丝线
        # 和圆角由 QSS 定义，这里只覆盖背景色。
        _line = "rgba(22,19,15,0.16)" if _host_mod().INK_UI["on"] else "rgba(128,128,128,0.22)"
        self.img.setStyleSheet("background:transparent;border:none;")
        self.art.setStyleSheet(
            "QFrame#charArt{background:transparent;border:none;"
            "border-top-left-radius:13px;border-top-right-radius:13px;"
            "border-bottom:1px solid %s;}" % _line)
        self.img.setPixmap(self._decorate_art(canvas))

    _filter_cache = {}

    @classmethod
    def _css_filter(cls, pm, src_key=None):
        """设计稿 .art img{ filter: saturate(.86) contrast(1.03) }

        逐像素走一遍，结果按「源图 cacheKey + 输出尺寸」缓存：fit_height /
        换肤会反复调 set_avatar_file，不缓存每次都要重算 3 万像素。
        注意不能用 pm.cacheKey()——传进来的是每次新建的 canvas，键必 miss。
        """
        key = (src_key if src_key is not None else pm.cacheKey(),
               pm.width(), pm.height())
        hit = cls._filter_cache.get(key)
        if hit is not None:
            return hit
        img = pm.toImage().convertToFormat(QImage.Format_ARGB32)
        sat, con = 0.86, 1.03
        # 一次取出像素字节再改，别用 pixelColor/setPixelColor：每张 3.7 万像素
        # 要走 7 万多次 C++ 调用 + QColor 构造，实测慢 3 倍多。
        # ARGB32 内存布局（小端）是 B,G,R,A；按行 stride 走以兼容扫描线对齐。
        mv = img.bits()
        ba = bytearray(mv.tobytes())
        stride, w = img.bytesPerLine(), img.width()
        for yy in range(img.height()):
            row = yy * stride
            for xx in range(w):
                i = row + xx * 4
                b0, g0, r0 = ba[i], ba[i + 1], ba[i + 2]
                lum = 0.213 * r0 + 0.715 * g0 + 0.072 * b0
                r = (lum + (r0 - lum) * sat - 127.5) * con + 127.5
                g = (lum + (g0 - lum) * sat - 127.5) * con + 127.5
                b = (lum + (b0 - lum) * sat - 127.5) * con + 127.5
                ba[i] = 0 if b < 0 else (255 if b > 255 else int(b + 0.5))
                ba[i + 1] = 0 if g < 0 else (255 if g > 255 else int(g + 0.5))
                ba[i + 2] = 0 if r < 0 else (255 if r > 255 else int(r + 0.5))
        mv[:len(ba)] = ba
        out = QPixmap.fromImage(img)
        if len(cls._filter_cache) > 24:
            cls._filter_cache.clear()
        cls._filter_cache[key] = out
        return out

    def _decorate_art(self, pm, fade=True):
        """art 区 1:1 照设计稿：顶部两角 13px 圆角 + 两道叠在图上的渐变

        .art::after 的两层：
          linear-gradient(to top, rgba(247,244,237,.55) 0, rgba(...,.12) 16%, transparent 34%)
          radial-gradient(120% 70% at 50% 0%, rgba(22,19,15,.10), transparent 58%)
        """
        rd = QPixmap(pm.size())
        # 圆角外一律真透明（alpha=0）：让卡片的纸白底和 14px 外框圆角从
        # 下面透上来，立绘才与卡片外轮廓完美贴合。
        # 旧做法给真人立绘填一层不透明纸白，但 rd 是矩形 pixmap，填色的
        # 方角压在卡片圆角外侧，顶部就露出一个直角 + 白弧（反复修不掉）。
        # 纹章（fade=False）本来就是透明底，维持不变。
        rd.fill(QColor(0, 0, 0, 0))
        pt = QPainter(rd)
        pt.setRenderHint(QPainter.Antialiasing)
        pt.setRenderHint(QPainter.SmoothPixmapTransform)
        w_, h_ = pm.width(), pm.height()
        # 只裁上面两角为圆角、下面两角保持直角、左右平直。
        # 关键坑：arcTo 的角度方向极易写错（180/90 实测画成顶部斜线+右上角缺口），
        # quadTo 是抛物线又和卡片圆弧不同心。最稳的做法是画一个四角圆角矩形，
        # 再用两个方块把底部两角补回直角——alpha 实测顶部圆/底部直/左右平直。
        # 圆角必须等于「卡片外圆角 − 1px 描边」= 边框内径：
        #   墨白卡 14 → 图裁 13；深色卡 12 → 图裁 11。
        # 且图已内缩到 (1,1)、宽高各减 2，圆弧圆心才与内弧同心 (14,14)。
        # 旧版图从 (0,0) 铺满、却按 13/14 裁：圆心与内弧错开 1px，圆角处
        # 就凸出一道方角 + 一条纸白月牙（用户 11-29 圈出来的那两个角）。
        r = (14 if _host_mod().INK_UI["on"] else 12) - 1
        inner = QRectF(0, 0, w_, h_)
        mask = QPainterPath()
        mask.addRoundedRect(inner, r, r)
        btm = QPainterPath()
        btm.addRect(QRectF(inner.left(), inner.bottom() - r, r, r))
        mask = mask.united(btm)
        btm2 = QPainterPath()
        btm2.addRect(QRectF(inner.right() - r, inner.bottom() - r, r, r))
        mask = mask.united(btm2)
        pt.setClipPath(mask)
        pt.drawPixmap(0, 0, pm)
        if not fade:
            if _host_mod().INK_UI["on"]:
                # 内置纹章是透明底、等比居中，底部两角会露出灰底形成弧形，
                # 看起来像被裁了圆角。用纹章米色只补透明像素，不盖图案本身。
                band = max(28, r * 2)
                fill = QLinearGradient(0, h_ - band, 0, h_)
                c0 = _host_mod().ink_band_color()
                c0.setAlpha(0)
                c1 = _host_mod().ink_band_color()
                fill.setColorAt(0.0, c0)
                fill.setColorAt(1.0, c1)
                pt.setCompositionMode(QPainter.CompositionMode_DestinationOver)
                pt.fillRect(0, h_ - band, w_, band, fill)
                pt.setCompositionMode(QPainter.CompositionMode_SourceOver)
            pt.end()
            return rd
        paper = _host_mod().ink_paper_color()
        g = QLinearGradient(0, h_, 0, 0)          # to top
        c = QColor(paper)
        c.setAlphaF(0.55)
        g.setColorAt(0.0, c)
        c = QColor(paper)
        c.setAlphaF(0.12)
        g.setColorAt(0.16, c)
        c = QColor(paper)
        c.setAlphaF(0.0)
        g.setColorAt(0.34, c)
        g.setColorAt(1.0, c)
        pt.fillRect(0, 0, w_, h_, g)
        # radial-gradient(120% 70% at 50% 0%, rgba(22,19,15,.10), transparent 58%)
        pt.save()
        pt.translate(w_ * 0.5, 0)
        pt.scale(w_ * 1.2, h_ * 0.7)
        rg = QRadialGradient(QPointF(0, 0), 1.0)
        _shade = QColor((_host_mod().skin_of(_host_mod().CUR_SKIN["key"]).get("pal") or {}).get("C_TEXT") or "#16130F")
        c0 = QColor(_shade)
        c0.setAlphaF(0.10)
        c1 = QColor(_shade)
        c1.setAlphaF(0.0)
        rg.setColorAt(0.0, c0)
        rg.setColorAt(0.58, c1)
        rg.setColorAt(1.0, c1)
        pt.setPen(Qt.NoPen)
        pt.setBrush(rg)
        pt.drawRect(QRectF(-0.5 / 1.2, 0, 1.0 / 1.2, 1.0 / 0.7))
        pt.restore()
        pt.end()
        return rd

    def _apply_force_bg(self, force):
        """设计稿的卡片一律纸白，不再按门派铺底色 / 纹理。"""
        self._force = ""
        self._bg_pix = None

    def set_force(self, force):
        """只补门派：卡片铺出来时还没有身份，官方接口回来后再把标签和背景补上

        为什么单独一个方法：set_profile 会连带重置区服/阵营/帮会/获赞，那些字段
        在这一帧里没有，整份重刷会把已有的「恶人谷」「破阵子」擦成「—」。
        """
        f = str(force or "").strip()
        if not f or f.isdigit():
            return
        self._set_job_text(f)
        self.lb_job.setVisible(True)
        self._apply_force_bg(f)

    def _set_job_text(self, job):
        """门派胶囊：图标放在门派名前面；取不到图标时只留文字。"""
        job = str(job or "").strip()
        if not job or job.isdigit():
            job = ""
        label = job or ("门派：/" if _host_mod().INK_UI["on"] else "—")
        path = _host_mod()._school_icon_clean_path(job) if job else None
        if path:
            url = bytes(QUrl.fromLocalFile(path).toEncoded()).decode("ascii")
            label = ('<img src="%s" width="13" height="13" valign="middle"> '
                     % url) + label
        self.lb_job.setText(label)

    def set_empty(self):
        self.role = None
        self.jx3id = ""
        self.btn_refresh.hide()
        self.setProperty("kind", "empty")
        if _host_mod().INK_UI["on"]:
            # 空位卡的虚线自己画：Qt 的 dashed 是 8 实 / 4 空，稿上是 3 实 / 2 空
            self.setStyleSheet(
                "QFrame#charCard[kind='empty'], QFrame#charCard[kind='empty']:hover "
                "{ background: transparent; border: none; }")
        self.stack.setCurrentIndex(0)
        self._apply_force_bg("")
        self.setToolTip("")      # 用户要求：角色卡（含空位）不弹悬停说明
        self.set_fresh("")
        self.set_card_status({}, state="")
        self.set_like(None)
        self.set_money(None)
        self._polish()

    def set_role(self, role, stat=None, money=None):
        self.role = role or {}
        self.jx3id = str(self.role.get("jx3id") or "")
        self.setProperty("kind", "role")
        self.stack.setCurrentIndex(1)
        self.set_money(money)
        self._apply_force_bg(self.role.get("profession"))
        self._name_full = str(
            self.role.get("name") or self.jx3id or "未命名角色")
        # 角色名常带「@服务器 / .服务器 / ·服务器」后缀（如 某某@梦江南、某某.破阵子）；
        # 主页名称统一去掉区服后缀，全名留给 tooltip。
        self._name_display = _host_mod()._strip_role_server_suffix(
            self._name_full, str(self.role.get("server") or "")) or self._name_full
        self.lb_name.setText(self._name_display)
        self._fit_name_row()
        self.set_profile()
        self.placeholder()
        self.set_seniority(stat)
        self.set_event_text("等待查询…")
        self.set_card_status({}, state="")
        self.set_fresh("")
        self._polish()
        # 有角色才给 ↻；位置钉在名片图右上角（卡片尺寸固定，不用跟着布局走）
        self.btn_refresh.setVisible(bool(self.jx3id))   # 墨白也留：单张刷新不能因为版式删掉
        self.btn_refresh.move(self.width() - 26, 8)
        self.btn_refresh.raise_()

    def set_tong(self, tong, state=""):
        """只更新「帮会」那一行，不重铺整张卡。

        帮会有两条来源，都要 JX3API 令牌（都不是免费的）：
          ① 身份的 /role/detail —— 7 天缓存，且只收录「在世界频道发过言」的
             角色，没收录的返回 404、收录了但档案没帮会的返回 null；
          ② 批量在线 /role/online/status —— 一批 1 次额度，覆盖面比 ① 广，
             走的是 20 分钟的刷新通道，会顺带把帮会带回来。
        ② 的存在就是为了补 ① 的空缺：不单独开这个口子，② 拿到了帮会也没人
        去改那一行，卡片会一直停在「帮会：/」，只能按住 Ctrl 单卡强刷。
        """
        tong = str(tong or "").strip()
        self._tong = tong
        if _host_mod().INK_UI["on"]:
            self.lb_identity.setText(f"帮会：{tong}" if tong else "帮会：/")
        else:
            self.lb_identity.setText(f"帮会 · {tong}" if tong else "帮会 · /")
        tip = {
            "noapi": "需 JX3API 令牌", "missing": "接口未收录",
            "ticket": "ticket 失效", "error": "接口出错",
        }.get(state, "")
        self.lb_identity.setToolTip(tip or ("帮会 " + tong if tong else "无帮会"))

    def set_profile(self, identity=None, like=None, state="ok"):
        """门派 / 体型 / 区服胶囊 + 阵营帮会；付费接口回来后再补获赞

        state 说明这行为什么是空的，四种原因分开写，别让用户以为卡坏了：
        ok / noapi（没填令牌）/ missing（接口没收录）/ error（其它报错）
        """
        ident = identity or {}
        role = self.role or {}
        self.set_like(like)
        self._apply_force_bg(ident.get("forceName") or role.get("profession"))

        # 魔盒 server 常写成「双线区/破阵子」；墨白只取后半段服务器名，
        # 大区不再单独占一格（其它皮肤维持原来的双胶囊）。
        full = str(ident.get("serverName") or role.get("server") or "").strip()
        zone = str(ident.get("zoneName") or ident.get("areaName") or "").strip()
        srv = full
        if "/" in full:
            zone, srv = [p.strip() for p in full.split("/", 1)]
        elif not zone:
            # 魔盒只给「破阵子」不给大区：用本地区服表反推（斗转星移 → 电信区）
            zone = _host_mod().zone_of_server(srv)
        if _host_mod().INK_UI["on"]:
            self.lb_zone.setText(zone)       # 隐藏壳子，兼容旧引用
            self.lb_server.setText(srv or "服务器：/")
            self.lb_server.setVisible(True)
        else:
            self.lb_zone.setText(zone or "—")
            self.lb_zone.setVisible(bool(zone))
            self.lb_server.setText(srv or "—")
            self.lb_server.setVisible(bool(srv))

        camp = str(ident.get("campName") or "").strip()
        if _host_mod().INK_UI["on"]:
            self.lb_camp.setText(camp or "阵营：/")
            self.lb_camp.setVisible(True)
        else:
            self.lb_camp.setText(camp or "—")
            self.lb_camp.setVisible(bool(camp))

        # 职业框：优先用接口的 forceName，没有就用角色列表里的 profession
        job = str(ident.get("forceName") or role.get("profession") or "").strip()
        if not job or job.isdigit():
            job = ""
        self._set_job_text(job)
        self.lb_job.setVisible(True if _host_mod().INK_UI["on"] else bool(job))

        # 体型：接口 bodyName 优先，退回魔盒 raw.body_type（1成男/2成女/5正太/6萝莉）
        body = str(ident.get("bodyName") or "").strip()
        if not body:
            bt = (role.get("raw") or {}).get("body_type")
            try:
                body = _host_mod().BODY_TYPE_CN.get(int(bt), "")
            except (TypeError, ValueError):
                body = ""
        self._body = body
        _body_lb = getattr(self, "lb_body", None)
        if _body_lb is not None:
            _body_lb.setText((body or "体型：/") if _host_mod().INK_UI["on"] else (body or "—"))
            _body_lb.setVisible(True)
        self._sync_body_lv()

        self.set_tong(ident.get("tongName"), state)

    def set_money(self, record=None):
        """帮会行下面的本地金钱：数字 + 游戏原生货币图标，不加千位逗号。

        record 是 mingyi_money.load_role_money() 的一条记录；缺数据就整行留空。
        图标取自 jcl_data/currency（原图同游戏客户端内的 currency 资源），随 jcl_data
        一起打包，不需要额外安装助手程序。
        """
        lb = getattr(self, "lb_money", None)
        if lb is None:
            return
        money = (record or {}).get("money") if isinstance(record, dict) else None
        if not money or _host_mod().mingyi_money is None:
            lb.setText("")
            lb.setToolTip("")
            return
        sizes = {"gold_brick": (14, 14), "gold": (15, 12),
                 "silver": (15, 12), "copper": (13, 13)}
        units = {"gold_brick": "万金", "gold": "金", "silver": "银", "copper": "铜"}
        parts = []
        try:
            for num, key in _host_mod().mingyi_money.money_units(money):
                path = _host_mod().mingyi_money.money_icon_path(key)
                if path and os.path.isfile(path):
                    url = bytes(QUrl.fromLocalFile(path).toEncoded()).decode("ascii")
                    w, h = sizes.get(key, (14, 13))
                    parts.append('%s<img src="%s" width="%d" height="%d" valign="middle">'
                                 % (num, url, w, h))
                else:
                    parts.append(num + units.get(key, ""))
        except Exception:
            lb.setText("")
            lb.setToolTip("")
            return
        lb.setText("".join(parts))
        lb.setToolTip("本地茗伊：" + _host_mod().mingyi_money.format_money(money) + "\n点击打开记账小本")

    def set_seniority(self, stat):
        """资历列：本地成就数据（免费层），照魔盒写法不加千分位"""
        pts = (stat or (None, None, None))[0]
        self.sen_num.setText(str(int(pts)) if pts is not None else "—")
        self.sen_num.setToolTip("本地成就数据（离线可查）" if pts is not None else "未同步成就")

    def set_event_loading(self):
        """奇遇列：先占位，别让卡片底部空一块"""
        lb = getattr(self, "lb_event", None)
        for _key in ("lb_perfect", "lb_normal"):
            _lb = getattr(self, _key, None)
            if _lb is None:
                continue
            _lb.setText("…")
            _lb.setToolTip("正在统计奇遇")

    def set_event_text(self, txt):
        """没有奇遇数据：数字留「—」，原因挂悬停"""
        self.set_event_stat({}, note=str(txt or ""))

    def set_event_stat(self, st, note=""):
        """设计稿的第二行两格数据：绝世 / 普通各占半宽（level 2 = 绝世，level 1 = 普通）。

        st 兼容两种来源：_char_event_stat 返回的 {"lv1": (已触发, 总数), ...}，
        或调用方直接给 {"perfect": n, "normal": n}。
        """
        st = st if isinstance(st, dict) else {}

        def _got(*keys):
            for k in keys:
                v = st.get(k)
                if isinstance(v, (tuple, list)) and v:
                    return int(v[0])
                if isinstance(v, int):
                    return v
            return None

        w = _got("lv2", "perfect")
        n = _got("lv1", "normal")
        p = getattr(self, "lb_perfect", None)
        m = getattr(self, "lb_normal", None)
        ws = str(w) if w is not None else "—"
        ns = str(n) if n is not None else "—"
        if p is not None:
            if _host_mod().INK_UI["on"]:
                # 墨白：主页只显示奇遇总数（绝世 + 普通），明细留在悬停提示里。
                # 两边都没数据时留「—」，不摆一个骗人的 0。
                total = (w or 0) + (n or 0)
                p.setText(str(total) if (w is not None or n is not None) else "—")
                p.setStyleSheet(
                    "font-size: 11px; letter-spacing: 0;")
            else:
                p.setText(ws)
        if m is not None and not _host_mod().INK_UI["on"]:
            m.setText(ns)
        tip = f"绝世奇遇 {w if w is not None else '—'} 个 · " \
              f"普通奇遇 {n if n is not None else '—'} 个"
        if note:
            tip += f"（{note}）"
        for _lb in (p, m):
            if _lb is not None:
                _lb.setToolTip(tip)

    def set_card_status(self, u=None, state=""):
        """ID 后面的三态在线标签 + 装备分 / JJC 分数（推栏官方）

        三态只显示其一，优先级：游戏在线 > 推栏在线 > 离线。
        - 游戏在线：u["online"] is True（推栏 gameLogin / JX3API 真查到的）
        - 推栏在线：游戏离线但 official.app is True（挂着推栏 App 没上游戏）
        - 离线：其余（含未查 / 接口没返回 / 明确离线）
        两种登录态、地图、来源都塞进 tooltip，卡面保持干净。
        """
        u = u if isinstance(u, dict) else {}
        on = u.get("online")
        official = u.get("official") if isinstance(u.get("official"), dict) else {}
        # 免费通道（推栏 stranger）顺带带回的门派/阵营/体型：JX3API 身份没给时
        # 用它兜底，这样没令牌也能显示真实门派与阵营，不必为这两个字花 api 额度。
        # set_profile 里的门派/阵营若已填（有令牌时），这里不覆盖。
        fb_force = str(official.get("force") or "").strip()
        fb_camp = str(official.get("camp") or "").strip()
        # 墨白的空格是「门派：/」「阵营：/」，别把这些当成已有数据跳过兜底
        if fb_force and (not self.lb_job.text() or self.lb_job.text() in ("—", "门派：/")):
            self.lb_job.setText(fb_force)
            self.lb_job.setVisible(True)
            self._apply_force_bg(fb_force)
        if fb_camp and (not self.lb_camp.text() or self.lb_camp.text() in ("—", "阵营：/")):
            self.lb_camp.setText(fb_camp)
            self.lb_camp.setVisible(True)
        # 体型：推栏 stranger 的 official.body 也顺带兜上（按角色名加的角色没有
        # raw.body_type，JX3API 身份接口没给 bodyName 时就只剩「体型：/」）。
        # 收敛到成男/成女/正太/萝莉四词，避免「萝莉体型」这种带后缀的对不上默认图。
        fb_body = str(official.get("body") or "").strip()
        cur_body = str(getattr(self, "_body", "") or "").strip()
        if fb_body and not cur_body:
            norm = ""
            if fb_body.isdigit():
                norm = _host_mod().BODY_TYPE_CN.get(int(fb_body), "")
            else:
                for k in ("萝莉", "正太", "成女", "成男"):
                    if k in fb_body:
                        norm = k
                        break
                norm = norm or fb_body
            if norm:
                self._body = norm
                _body_lb = getattr(self, "lb_body", None)
                if _body_lb is not None:
                    _body_lb.setText(("体型：" + norm) if _host_mod().INK_UI["on"] else norm)
                self._sync_body_lv()
        app_on = official.get("app")
        src = {"pvp": " · 推栏官方",
               "official": " · JX3API 转推栏"}.get(
                   str(u.get("online_src") or ""), "")
        mp = str(u.get("map") or "").strip()
        if state == "loading":
            txt, tip, prop = "查询中", "正在查询在线状态…", "2"
        elif on is True:
            txt = "游戏在线"
            tip = "游戏在线" + (f" · {mp}" if mp else "") + src
            prop = "1"
        elif app_on is True:
            txt = "推栏在线"
            tip = "推栏在线（游戏离线，推栏 App 挂着）" + src
            prop = "1"
        elif on is False:
            # 明确查到游戏离线（推栏 gameLogin=false / JX3API onlineStatus=false）
            txt = "离线"
            tip = "游戏离线" + src
            prop = "0"
        else:
            # 查不到 ≠ 离线：数据源没回话（票据过期 / 接口超时）时
            # 如实显示「未知」，别把查询失败说成「人不在游戏」。
            txt = "未知"
            tip = ("未查询在线状态" if state in ("", "loading")
                   else "在线数据源没返回，状态未知") + src
            prop = "3"
        self.lb_online.setText(txt)
        self.lb_online.setToolTip(tip)
        self._set_online_prop(self.lb_online, prop)
        self.lb_online.adjustSize()
        self._place_like()          # 状态胶囊重新贴到名片图右下角
        # 影子标签跟着同步，兼容任何仍读 lb_app 的旧代码（不显示）
        self.lb_app.setText(txt)
        self.lb_app.setToolTip(tip)
        self._set_online_prop(self.lb_app, prop)

        # 魔盒三列：装备分 / 资历 / 3V3段位。装备分照截图不加千分位
        gear = u.get("gear")
        if isinstance(gear, int) and gear > 0:
            self.lb_gear.setText(str(gear))
            jjc = u.get("jjc")
            tip = f"装备分 {gear}"
            if isinstance(jjc, int) and jjc > 0:
                tip += f" · JJC {jjc}"
            self.lb_gear.setToolTip(tip)
        else:
            self.lb_gear.setText("查询中" if state == "loading" else "—")
            tip = "装备分"
            if isinstance(u.get("jjc"), int) and u["jjc"] > 0:
                tip += f" · JJC {u['jjc']}"
            elif state not in ("", "loading"):
                # role-badge 需要推栏登录态，匿名查只回 503；说清楚别让用户以为算错了
                tip += "（推栏未返回：装备分要登录推栏并同步角色后才能取到）"
            self.lb_gear.setToolTip(tip)

        # 资历兜底：本地成就缓存（set_seniority）优先；没有本地数据时，用推栏
        # badge 返回的资历补上——否则没同步成就的角色（如孤鸿照影）资历恒为「—」。
        qual = u.get("qualification")
        cur = self.sen_num.text().strip()
        if isinstance(qual, int) and qual > 0 and (not cur or cur in ("—", "查询中")):
            self.sen_num.setText(str(qual))
            self.sen_num.setToolTip("推栏徽章资历（本地成就未同步时的兜底）")

        lv = u.get("level")
        self._lv = int(lv) if isinstance(lv, (int, float)) and lv > 0 else None
        self._sync_body_lv()

        # 段位：优先用徽章接口的段位名；拿不到就用比赛记录里的当前 3V3 分数
        rk = str(u.get("rank_txt") or "").strip()
        # 推栏徽章对没打过 JJC 的角色回的是占位符「-」，那不是段位名。
        # 以前它被当成真值上屏，正好把后面 jjc_score 的兜底挡住，卡片就
        # 停在一个「-」上（看着像「查询失败」）。
        if rk in ("-", "—", "–", "－"):
            rk = ""
        sc = u.get("jjc_score")
        has_sc = isinstance(sc, int) and sc > 0
        src = "推栏" if u.get("jjc_src") == "pvp" else ""
        if rk:
            self.rank_num.setText(rk)
            self.rank_num.setToolTip(f"3V3段位 {rk}" + (f" · 当前 {sc} 分" if has_sc else "")
                                     + f"（{src}）")
        elif has_sc:
            self.rank_num.setText(str(sc))
            self.rank_num.setToolTip(f"3V3 当前分数 {sc}（段位名需推栏登录后同步 · {src}）")
        else:
            self.rank_num.setText("查询中" if state == "loading" else "—")
            self.rank_num.setToolTip("3V3 段位")

    def _sync_body_lv(self):
        """名字后那行小字：墨白已把体型放进胶囊，这里只留「50 级」。"""
        body = str(getattr(self, "_body", "") or "").strip()
        lv = getattr(self, "_lv", None)
        if _host_mod().INK_UI["on"]:
            txt = f"{lv} 级" if lv else ""
        else:
            txt = f"{body} · {lv} 级" if body and lv else (
                f"{body}" if body else (f"{lv} 级" if lv else ""))
        self.lb_level.setText(txt)
        self._fit_name_row()

    def _fit_name_row(self):
        """名字 + 体型·等级 一行自适应：长 id（如带 @服务器）不挤出卡片。

        墨白卡宽固定 168，信息区左右各 9/10 → 名字行可用约 149px。
        先按超出比例缩名字字号（下限 10px）、必要时体型也缩（下限 8px）；
        仍放不下才对名字 elide，并把全名挂 tooltip。字号用 QFont 显式设并
        清掉 QSS 里的固定 font-size（否则 QSS 优先级高、度量算不准）。
        """
        lv = self.lb_level.text() or ""
        if not _host_mod().INK_UI["on"]:
            self.lb_name.setStyleSheet("")
            self.lb_level.setStyleSheet("")
            return
        # 不依赖 name_row.width()：控件未 show 时它返回 0、不同容器下又偏大，
        # 时序不稳会把 6 字名误判成超宽而 elide。用设计稿的固定可用宽度。
        avail = float(self.CARD_W - 20)
        gap = 5
        base_n, base_l = 17.0, 9.5
        # charName 有 letter-spacing .10em；QFontMetrics 不计入，手动补
        def tw(text, px, letter=0.0):
            f = QFont(self.lb_name.font())
            f.setPixelSize(max(6, int(round(px))))
            return (QFontMetrics(f).horizontalAdvance(text)
                    + letter * px * max(0, len(text) - 1))
        nm = self._name_display or self.lb_name.text() or ""
        # 有 @ 后缀时全名挂 tooltip，界面上只留 @ 前面的显示名
        full_tip = self._name_full if self._name_full and \
            self._name_full != nm else ""
        # 迭代缩小字号：优先保名字完整，逐步降名字→体型字号，
        # 直到整行放得下；只有都到下限仍超才 elide（极端长名）。
        npx, lpx = base_n, base_l
        need = tw(nm, npx, 0.10) + (gap + tw(lv, lpx) if lv else 0)
        while need > avail:
            before = (npx, lpx)
            if npx > 10.0:
                npx = max(10.0, npx - 0.5)
            elif lv and lpx > 8.0:
                lpx = max(8.0, lpx - 0.5)
            if (npx, lpx) == before:
                break
            need = tw(nm, npx, 0.10) + (gap + tw(lv, lpx) if lv else 0)
        if need > avail:
            # 已到字号下限仍放不下：省略名字，全名挂 tooltip
            f = QFont(self.lb_name.font())
            f.setPixelSize(max(6, int(round(npx))))
            room = max(12, avail - (gap + tw(lv, lpx) if lv else 0)
                       - int(0.10 * npx * len(nm)))
            self.lb_name.setText(QFontMetrics(f).elidedText(
                nm, Qt.ElideRight, room))
            self.lb_name.setToolTip(full_tip or nm)
        else:
            self.lb_name.setText(nm)
            self.lb_name.setToolTip(full_tip)
        # inline 只覆盖 font-size；颜色/字族仍从全局 QSS 继承
        self.lb_name.setStyleSheet("font-size: %.1fpx;" % npx)
        self.lb_level.setStyleSheet("font-size: %.1fpx;" % lpx)

    def _set_online_prop(self, label, val):
        if label.property("on") != val:
            label.setProperty("on", val)
            label.style().unpolish(label)
            label.style().polish(label)

    def set_fresh(self, txt="", tip="", warn=False):
        """兼容壳：卡片底部那行数据时间已按用户要求删除，txt / warn 不再生效。

        现在唯一的作用是把曾用名 / 帮会履历挂到「阵营帮会」那行的悬停上。
        """
        tip = str(tip or "").strip()
        self.lb_identity.setToolTip(tip)
        self.lb_identity.setAttribute(Qt.WA_TransparentForMouseEvents, not tip)
        self.lb_identity.setCursor(Qt.WhatsThisCursor if tip else Qt.ArrowCursor)

    def _stat_hit(self, pt):
        """点击落在哪一格数据上：gear / sen / qiyu / jjc / money（上下多给 14px 盖住标题）。"""
        if self.stack.currentIndex() != 1:      # 空位卡没有数据格子
            return ""
        if not (self._name_full or self.jx3id):
            return ""
        # 金钱行：点一下直接打开「记账小本」（只看金额，不抢整张卡的选中）
        lbm = getattr(self, "lb_money", None)
        if lbm is not None and lbm.text():
            r = QRect(lbm.mapTo(self, QPoint(0, 0)), lbm.size())
            if r.adjusted(-4, -4, 4, 4).contains(pt):
                return "money"
        pairs = [
            ("gear", getattr(self, "lb_gear", None)),
            ("sen", getattr(self, "sen_num", None)),
            ("qiyu", getattr(self, "lb_perfect", None)),
            ("jjc", getattr(self, "rank_num", None)),
        ]
        # 非墨白皮肤多一格「普通奇遇」，也归到奇遇页
        if not _host_mod().INK_UI["on"]:
            pairs.append(("qiyu", getattr(self, "lb_normal", None)))
        for kind, lb in pairs:
            if lb is None:
                continue
            # 空格子（—）也能点：用户点的是这一格，不是非要有数字才跳。
            r = QRect(lb.mapTo(self, QPoint(0, 0)), lb.size())
            if r.adjusted(-4, -12, 4, 2).contains(pt):
                return kind
        return ""

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            kind = self._stat_hit(e.position().toPoint())
            if kind:
                self.stat_clicked.emit(
                    kind, self.jx3id, self._name_full or self.lb_name.text())
                return
            self.picked.emit(self.idx)
        super().mousePressEvent(e)



class CharPageMixin:
    """MainWindow CharPageMixin 方法集合。"""

    def _char_fit_cards(self):
        """把 5 张角色名片卡收到「角色名片」面板能放下的高度。

        卡片行前面只有标题行和分割线，所以卡片在面板里的 y 就是它的
        起点，跟卡片本身多高无关——用它反推可用高度最稳。
        """
        slots = getattr(self, "char_slots", None)
        if not slots:
            return
        scroll = getattr(self, "char_cards_scroll", None)
        bar = 0
        if scroll is not None and scroll.viewport().height() > 0:
            # 卡片现在在横向滚动区里：用视口高度扣掉滚动条占用，
            # 别再用 parentWidget().height()（那是整个内容 widget 的高度）。
            sb = scroll.horizontalScrollBar()
            bar = sb.height() if (sb is not None and sb.isVisible()) else 0
            avail = scroll.viewport().height() - bar - 4
        else:
            panel = slots[0].parentWidget()
            if panel is None or panel.height() <= 0:
                return
            avail = panel.height() - slots[0].y() - 12   # 12 = 面板下边距
        # 卡宽按「一屏 5 张起」自适应：常规 1120 宽仍严格 5×168；
        # 侧栏收起或窗口最大化时按可用宽度自动增列（单卡封顶 216px），避免 5 张卡拉成巨宽。
        try:
            n = len(slots)
            gap = self.char_cards_row.spacing()
            vw = scroll.viewport().width() if scroll is not None else 0
            if vw > 40 and n:
                fit_cols = max(5, (vw + gap) // (172 + gap))
                visible = min(n, fit_cols) if n >= 5 else min(5, max(1, n))
                cw = max(150, min(216, (vw - gap * (max(1, visible) - 1)) // max(1, visible)))
                for c in slots:
                    c.set_card_width(cw)
        except Exception:
            pass
        if self.height() >= 700:      # 窗口够高：按设计稿卡高（图区仍随宽等比）
            avail = max(avail, slots[0].CARD_H)
        for c in slots:
            c.fit_height(avail)
        # widgetResizable=False：内容 widget 要显式给尺寸，横向滚动才生效
        host = slots[0].parentWidget()
        if host is not None and scroll is not None:
            n = len(slots)
            spacing = self.char_cards_row.spacing()
            card_w = slots[0].CARD_W
            content_w = n * card_w + (n - 1) * spacing + (0 if _host_mod().INK_UI["on"] else 4)
            host_w = max(content_w, scroll.viewport().width())
            host_h = max(slots[0].height() + 4, scroll.viewport().height() - bar)
            host.setFixedSize(host_w, host_h)

    def _char_reskin_avatars(self):
        """换肤后重刷名片图：内置线稿的描边色是烧进 pixmap 的，得重新上色"""
        for c in getattr(self, "char_slots", []) or []:
            p = getattr(c, "_avatar_path", "")
            if p:
                c.set_avatar_file(p, fill=getattr(c, "_avatar_fill", False))
                continue
            ch = getattr(c, "_avatar_initial", "")
            if ch:
                c.set_avatar_initial(ch)     # 姓字牌同样是烧死的色，跟着皮肤重画

    def _char_money_map(self):
        """名片墙共用一份本地金钱表，别每张卡都读一遍快照。

        读空时**不**留永久缓存（30 秒后才重试）：以前 `if cache is None` 会把
        空 {} 也缓存住，启动瞬间一次读取抖动就整轮卡片都没金钱，只能重启软件。
        """
        cache = getattr(self, "_char_money_map_cache", None)
        if cache is None:
            now = time.time()
            if now >= (getattr(self, "_char_money_next_try", 0) or 0):
                cache = self._local_money() or {}
                self._char_money_map_cache = cache or None
                self._char_money_next_try = now + (0 if cache else 30)
            else:
                cache = {}
        return cache

    def _char_money_for_role(self, role):
        """把魔盒角色对应到本地茗伊金钱记录：先 ID，后名字+区服。

        魔盒 jx3id 常是 7~8 位 roleId，本地茗伊 GUID 是 18 位 ownerkey，
        两边不一定同源；所以名字 + 服务器（去掉「双线区/」和 @后缀）做兜底。
        """
        data = self._char_money_map()
        if not data:
            return None
        role = role or {}
        for key in ("jx3id", "guid", "ownerkey", "global_id", "roleId"):
            rec = data.get(str(role.get(key) or ""))
            if rec:
                return rec
        base = lambda s: str(s or "").split("@", 1)[0].strip()
        tail = lambda s: str(s or "").split("/")[-1].strip()
        name, srv = base(role.get("name")), tail(role.get("server"))
        if not name:
            return None
        for rec in data.values():
            if base(rec.get("name")) == name and (not srv or tail(rec.get("server")) == srv):
                return rec
        hits = [r for r in data.values() if base(r.get("name")) == name]
        return hits[0] if len(hits) == 1 else None

    def _build_page_character(self):
        pg = QWidget()
        v = QVBoxLayout(pg)
        if _host_mod().INK_UI["on"]:
            # 设计稿 .main：padding 14px 16px 12px，块间 gap 10（标题行在顶栏里）
            v.setContentsMargins(16, 6, 16, 12)
            v.setSpacing(9)
        else:
            v.setContentsMargins(16, 8, 16, 10)
            v.setSpacing(12)
        # 多账号角色从配置恢复；连接新账号时在 _char_on_roles 里合并而不是覆盖
        self.char_roles = self._char_apply_prefs(self._char_stored_roles())
        self.char_cur = None
        self._char_worker = None
        self._char_probe = None
        self._char_card_worker = None
        self._char_stat_worker = None
        self.char_card_cache = self._char_cache_load()
        self._char_install_defaults()      # 4 张默认名片图放一份到 %APPDATA%，方便替换

        # 标题（含朱印 / 毛笔横）在顶栏那行，页面里直接从连接面板开始
        # ── 面板：三行各成一条，行间一条发丝线（2026-11-24 按水墨稿重排）──
        c1 = QFrame()
        c1.setObjectName("setCard")
        c1.setProperty("connPanel", "1")
        v1 = QVBoxLayout(c1)
        v1.setContentsMargins(0, 0, 0, 0)
        v1.setSpacing(0)

        row1 = QWidget()
        row1.setFixedHeight(35)       # 设计稿：三行各 35px
        r1 = QHBoxLayout(row1)
        r1.setContentsMargins(10 if _host_mod().INK_UI["on"] else 12, 0,
                              10 if _host_mod().INK_UI["on"] else 12, 0)
        r1.setSpacing(9 if _host_mod().INK_UI["on"] else 8)
        # 标题「数据入口」按用户要求删掉；连接魔盒（含问号）挪到整行最左侧
        # 2026-11-24 第二次改：墨底按钮 → 细线胶囊（照参考稿），跟下面两行的输入口同一种语言
        # 2026-11-24 第三次改：胶囊收到 **72×20**，跟右边那枚「已连接 · 2 个角色」
        # 状态胶囊同高（用户两次说它太高）；外面仍套 90 宽槽，三行问号齐成一条竖线。
        self.btn_char_box = (_host_mod().SolidPillButton("连接魔盒") if _host_mod().INK_UI["on"]
                             else QPushButton("连接魔盒"))
        self.btn_char_box.setObjectName("charBtn")
        if _host_mod().INK_UI["on"]:
            # 选择器要跟全局那条 [primary="1"] 一样具体，否则会被它的直角黑底
            # 盖住；颜色用 rgb() 写，免得 reskin_text_tree 把白字压成深字。
            # 2026-11-26：底色改回背景底色（不再是墨底实心），白字会隐身，
            # 一律读当前皮肤正文色。
            _fc = (QColor((_host_mod().skin_of(_host_mod().CUR_SKIN["key"]).get("pal") or {}).get("C_TEXT") or "#16130F").name()
                   if _host_mod().is_light_skin(_host_mod().skin_of(_host_mod().CUR_SKIN["key"])) else "rgb(248,245,238)")
            self.btn_char_box.setStyleSheet(
                "QPushButton#charBtn[primary=\"1\"] { background: transparent;"
                " border: none; color: %s; font-size: 12px;"
                " font-weight: 500; padding: 0 4px; }" % _fc)
        self.btn_char_box.setCursor(Qt.PointingHandCursor)
        self.btn_char_box.setFixedSize(72, 27)   # 设计稿：实心按钮 72×27
        self.btn_char_box.setProperty("primary", "1")   # 胶囊描边：全页唯一的主入口
        # 属性是建完再设的，样式表已经应用过一轮，得重刷才认 [primary="1"]
        self.btn_char_box.style().unpolish(self.btn_char_box)
        self.btn_char_box.style().polish(self.btn_char_box)
        self.btn_char_box.clicked.connect(lambda: self.char_connect_box(False))
        _slot_box = QWidget()
        _slot_box.setFixedWidth(72 if _host_mod().INK_UI["on"] else 84)   # 三个 ? 与标签列右缘齐
        _sb = QHBoxLayout(_slot_box)
        _sb.setContentsMargins(0, 0, 0, 0)
        _sb.setSpacing(0)
        _sb.addWidget(self.btn_char_box, 0, Qt.AlignVCenter)
        _sb.addStretch(1)
        r1.addWidget(_slot_box, 0, Qt.AlignVCenter)
        # 去魔盒绑定角色的方法：悬停说明 + 点击直达绑定页
        help_box = QToolButton()
        help_box.setObjectName("charBoxHelp")
        help_box.setText("?")
        help_box.setCursor(Qt.PointingHandCursor)
        help_box.setFixedSize(16, 16) if _host_mod().INK_UI["on"] else help_box.setFixedSize(19, 19)
        help_box.setToolTip(
            "<b>去哪绑定角色？</b><br><br>"
            "角色由 <b>魔盒（www.jx3box.com）</b> 管理，本工具只读取"
            "你已绑好的角色，不能代替魔盒做绑定。<br><br>"
            "1. 在浏览器里登录魔盒账号<br>"
            "2. 打开「绑定角色」页面：<br>"
            "<b>https://www.jx3box.com/dashboard/role/bind</b><br>"
            "3. 按页面指引把游戏角色绑到这个账号<br>"
            "4. 回到本工具点「连接魔盒」，角色就会读出来<br><br>"
            "点一下这个问号可以直接打开绑定页面。")
        help_box.setStyleSheet(
            "QToolTip { background:#FBF9F4; color:#16130F;"
            " border:1px solid rgba(22,19,15,0.55);"
            "border-radius:8px; padding:9px 12px; font-size:12px; }")
        help_box.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://www.jx3box.com/dashboard/role/bind")))
        r1.addWidget(help_box)
        self.char_chip_box = _host_mod().DotPill("未连接") if _host_mod().INK_UI["on"] else QLabel("未连接")
        self.char_chip_box.setObjectName("charChip")
        if _host_mod().INK_UI["on"]:
            # 浅墨：左侧给那枚 6px 墨点让位；深色不再画点，左右留白对称
            if _host_mod().is_light_skin(_host_mod().skin_of(_host_mod().CUR_SKIN["key"])):
                self.char_chip_box.setContentsMargins(12, 0, 0, 0)
            else:
                self.char_chip_box.setContentsMargins(0, 0, 0, 0)
        self.char_chip_box.setFixedHeight(24 if _host_mod().INK_UI["on"] else 20)
        self.char_chip_box.setProperty("pill", "1")   # 第一行那枚状态胶囊（区别于后缀）
        r1.addWidget(self.char_chip_box)
        r1.addWidget(_host_mod().DotLeader(), 1)          # 点状引导线：把两端连成一条
        self.btn_char_refresh = QPushButton("切换账号")
        self.btn_char_refresh.setObjectName("linkBtn")
        self.btn_char_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_char_refresh.setFixedHeight(26)
        # 切换账号：先问是否保留当前角色，再清登录态走全新浏览器登录
        self.btn_char_refresh.clicked.connect(self.char_switch_account)
        self._ink_act(self.btn_char_refresh)
        self.btn_char_logout = QPushButton("退出登录")
        self.btn_char_logout.setObjectName("linkBtn")
        self.btn_char_logout.setCursor(Qt.PointingHandCursor)
        self.btn_char_logout.clicked.connect(self.char_logout)
        self._ink_act(self.btn_char_logout, warn=True)
        if _host_mod().INK_UI["on"]:
            # 第一行也要那条竖线 + 152 定宽槽（跟下面两行的保存/删除对齐）
            _vr = QFrame()
            _vr.setObjectName("connVRule")
            _vr.setFixedSize(1, 22)
            r1.addWidget(_vr, 0, Qt.AlignVCenter)
            _acts = QFrame()
            _acts.setObjectName("connActs")
            _acts.setFixedWidth(152)
            _al = QHBoxLayout(_acts)
            _al.setContentsMargins(4, 0, 0, 0)
            _al.setSpacing(0)
            _al.addStretch(1)
            _al.addWidget(self.btn_char_refresh, 0, Qt.AlignVCenter)
            _vr2 = QFrame()
            _vr2.setObjectName("connVRule")
            _vr2.setFixedSize(1, 22)
            _al.addWidget(_vr2, 0, Qt.AlignVCenter)
            _al.addWidget(self.btn_char_logout, 0, Qt.AlignVCenter)
            r1.addWidget(_acts, 0, Qt.AlignVCenter)
        else:
            r1.addWidget(self.btn_char_refresh, 0, Qt.AlignVCenter)
            r1.addWidget(self.btn_char_logout, 0, Qt.AlignVCenter)
        v1.addWidget(row1)
        v1.addWidget(self._char_row_sep())      # 发丝线：三行之间

        # JX3API 输入口：令牌 + 保存/删除，收在一行里
        # 行结构改成「标签 | 输入框 | 尾部控件」三列网格（v1.77）：两行的输入框
        # 落在同一列，宽度由网格统一定，令牌框与票据框永远一样长。
        # 2026-11-24 按水墨稿重排：标签定宽 72、操作降级成行内文字，三行各自成条。
        # 两行的行尾控件共用一个网格（2026-11-22 重排）：保存 / 删除固定落在同一列，
        # 右边缘齐成一条线。空出来的那一格（票据行没有「显示」）不占位，
        # 所以两行的「保存」还是同一个 x。
        # 2026-11-24：三行改成各自成条，行内不再用网格对齐，统一由 _char_conn_row 组装。
        lb_api = QLabel("JX3API 令牌")
        lb_api.setObjectName("charRole")
        lb_api.setFixedWidth(72 if _host_mod().INK_UI["on"] else 84)
        lb_api.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.dot_api = self._mk_dot()          # 令牌行：设计稿这里没有状态点
        if _host_mod().INK_UI["on"]:
            self.dot_api.setVisible(False)
        self.ed_jx3_token = QLineEdit()
        self.ed_jx3_token.setObjectName("charInput")
        self.ed_jx3_token.setFixedHeight(26)
        self.ed_jx3_token.setPlaceholderText("粘贴你的 JX3API 令牌（本工具不内置，需自备）")
        # 令牌默认遮挡：截图、录屏、旁边有人时不会把值直接露出来
        self.ed_jx3_token.setEchoMode(QLineEdit.Password)
        self.ed_jx3_token.setProperty("echoPwd", 1)   # QSS 用：遮挡态换小字号圆点
        self.ed_jx3_token.setText(str(self.cfg.get("jx3api_token") or ""))
        self.ed_jx3_token.textChanged.connect(self._sync_token_btns)
        # 令牌来源说明：谁在卖、为什么收费、跟本工具的关系
        help_api = QToolButton()
        help_api.setObjectName("charApiHelp")
        help_api.setText("?")
        help_api.setCursor(Qt.PointingHandCursor)
        help_api.setFixedSize(16, 16) if _host_mod().INK_UI["on"] else help_api.setFixedSize(19, 19)
        help_api.setToolTip(
            "<b>令牌在哪买？是谁在卖？</b><br><br>"
            "令牌由 <b>JX3API（www.jx3api.com）</b> 出售 —— 这是一个"
            "<b>第三方独立运营</b>的付费数据接口站（粤ICP备19086182号），"
            "<b>不是剑网3官方（金山 / 西山居）</b>，也不是本工具作者。<br><br>"
            "他们的接口要从外部网络抓取并转发游戏数据，有服务器与带宽成本，"
            "所以按调用次数收费（Token 制）。购买地址：<br>"
            "<b>https://www.jx3api.com/</b><br><br>"
            "本工具只是调用方：<b>不内置、不代售、不分成</b>；"
            "你填的令牌只保存在本机配置文件里。<br>"
            "点一下这个问号可以直接打开官网。")
        help_api.setStyleSheet(
            "QToolTip { background:#FBF9F4; color:#16130F;"
            " border:1px solid rgba(22,19,15,0.55);"
            "border-radius:8px; padding:9px 12px; font-size:12px; }")
        help_api.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://www.jx3api.com/")))
        # 令牌额度：紧跟在令牌框后面，直接给出「还剩多少次」，省得再去官网查
        self.char_chip_api = _host_mod().TokenChip("未配置")
        self.char_chip_api.setObjectName("charChip")
        self.char_chip_api.setAlignment(Qt.AlignCenter)
        # 高度跟 connSuffix(16) 一致：24 会比外框(26)还挤，文字看着往上飘
        self.char_chip_api.setFixedHeight(16 if _host_mod().INK_UI["on"] else 20)
        self.char_chip_api.setStyleSheet(
            "QToolTip { background:#FBF9F4; color:#16130F;"
            " border:1px solid rgba(22,19,15,0.55);"
            "border-radius:8px; padding:9px 12px; font-size:12px; }")
        self.char_chip_api.clicked.connect(self._api_quota_click)
        self.btn_char_save = QPushButton("保存")
        self.btn_char_save.setObjectName("linkBtn")
        self.btn_char_save.setCursor(Qt.PointingHandCursor)
        self.btn_char_save.setFixedHeight(26)
        self.btn_char_save.clicked.connect(self.char_save_api)
        self._ink_act(self.btn_char_save)
        # 「测试连接」2026-11-22 撤掉：保存时本来就会查一次额度（顺带验令牌），
        # 左边那个蓝点已经表达了有效 / 失效，再留一个按钮只是多一处要解释的东西。
        # 显隐改成胶囊最右端的小眼睛（2026-11-24 第二次改）：原来挂在输入框
        # 的尾部动作位上，状态字就被挤到眼睛左边；现在眼睛是胶囊里的独立小按钮，
        # 顺序是「值 → 状态点 → 状态字 → 眼睛」，跟参考稿一致。
        self.btn_char_eye = QToolButton()
        self.btn_char_eye.setObjectName("connEye")
        self.btn_char_eye.setCursor(Qt.PointingHandCursor)
        self.btn_char_eye.setFixedSize(20, 20)
        self.btn_char_eye.setIconSize(QSize(15, 15))
        self.btn_char_eye.setIcon(self._eye_icon(False))
        self.btn_char_eye.setToolTip("切换令牌的明文 / 遮挡显示")
        self.btn_char_eye.clicked.connect(self._char_toggle_token_eye)
        self.btn_char_del = QPushButton("删除")
        self.btn_char_del.setObjectName("linkBtn")
        self.btn_char_del.setCursor(Qt.PointingHandCursor)
        self.btn_char_del.setFixedHeight(26)
        self.btn_char_del.setToolTip("清空本机保存的 JX3API 令牌")
        self.btn_char_del.clicked.connect(self.char_clear_token)
        self._ink_act(self.btn_char_del, warn=True)
        self._sync_token_btns()
        self._api_quota_chip()     # 先用上本机缓存的额度，进页面再按需刷新

        # 推栏 ticket：查「真实游戏在线 / 装分」的可选凭证。
        # 匿名票对陌生角色永远回离线；带上自己的票走推栏官方才准。
        lb_tk = QLabel("推栏 ticket")
        lb_tk.setObjectName("charRole")
        lb_tk.setFixedWidth(72 if _host_mod().INK_UI["on"] else 84)
        lb_tk.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.dot_ticket = self._mk_dot()
        if _host_mod().INK_UI["on"]:
            # 墨白下 ticket 可用要显绿色（用户 11-25 要求），和令牌/其它点区分
            self.dot_ticket.setObjectName("charDotTicket")
        self.ed_ticket = QLineEdit()
        self.ed_ticket.setObjectName("charInput")
        self.ed_ticket.setFixedHeight(26)
        self.ed_ticket.setPlaceholderText(
            "可选：粘贴推栏登录标识，填了才显示真实「游戏在线」")
        self.ed_ticket.setEchoMode(QLineEdit.Password)
        self.ed_ticket.setProperty("echoPwd", 1)      # QSS 用：遮挡态换小字号圆点
        self.ed_ticket.setText(str(self.cfg.get("jx3api_ticket") or ""))
        self.ed_ticket.textChanged.connect(self._sync_ticket_btns)
        # 一个快捷入口：作者 ticket（可能过期）。点了直接填好并触发一次验证。
        # 「使用公共ticket」按钮 2026-11-21 撤掉：名片已走裸 GET 不看票，装分/在线
        # 在票失效时本来就会自动降级到免票接口，留个按钮只是多一处要解释的东西；
        # 想走公共渠道，直接点行尾「删除」即可（无票 == 公共渠道）。
        # 「更新默认ticket」按钮 2026-11-22 撤掉：启动时已经静默自动拉一次，
        # 页面上再放一个按钮等于让用户手动做一件本来就会自动做的事。
        help_tk = QToolButton()
        help_tk.setObjectName("charApiHelp")
        help_tk.setText("?")
        help_tk.setCursor(Qt.PointingHandCursor)
        help_tk.setFixedSize(16, 16) if _host_mod().INK_UI["on"] else help_tk.setFixedSize(19, 19)
        help_tk.setToolTip(
            "<b>推栏 ticket 是什么？怎么取？</b><br><br>"
            "它是推栏 App 的登录凭据，带上它，本工具才能查角色的"
            "<b>真实游戏在线状态</b>。<br><br>"
            "<b>▲ 懒人方案一：用作者的 ticket（默认自动）</b><br>"
            "本工具每次启动都会自动从作者的 Github 拉一次最新的写进来，"
            "不用自己动手。注意：这份 ticket 是作者的，可能会过期或被风控。<br><br>"
            "<b>▲ 作者的 ticket 失效了怎么办？</b><br>"
            "点行尾「删除」后，本软件就自动改从 "
            "点行尾「删除」后，本软件改用免票接口（在线/装分只覆盖推栏公开的角色）。"
            "想稳定查全部角色的在线与装分，还是得取一份自己的 ticket（见下方取法）。<br><br>"
            "<b>取法一（推荐，免抓包）</b><br>"
            "1. 在 MuMu 等安卓模拟器里装推栏并登录<br>"
            "2. 模拟器设置里打开 root<br>"
            "3. 用魔盒工具「免抓包提取推栏 token」跑一次，把 token 复制过来<br>"
            "<b>https://www.jx3box.com/tool/110098</b><br><br>"
            "<b>取法二</b>：手机装抓包工具，抓推栏请求头里的 token 字段。<br><br>"
            "ticket 会随推栏重新登录失效；失效后卡片会提示「ticket 失效」，"
            "重新取一次即可。它只保存在本机配置文件里。")
        # 底色跟随全局墨白 QToolTip（纸白底墨字），不再用内联深蓝黑覆盖
        help_tk.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://www.jx3box.com/tool/110098")))
        self.chip_ticket = QLabel("未配置")
        self.chip_ticket.setObjectName("charChip")
        self.chip_ticket.setAlignment(Qt.AlignCenter)
        self.chip_ticket.setFixedHeight(16 if _host_mod().INK_UI["on"] else 20)
        self.btn_ticket_save = QPushButton("保存")
        self.btn_ticket_save.setObjectName("linkBtn")
        self.btn_ticket_save.setCursor(Qt.PointingHandCursor)
        self.btn_ticket_save.setFixedHeight(26)
        self.btn_ticket_save.clicked.connect(self.char_save_ticket)
        self._ink_act(self.btn_ticket_save)
        self.btn_ticket_del = QPushButton("删除")
        self.btn_ticket_del.setObjectName("linkBtn")
        self.btn_ticket_del.setCursor(Qt.PointingHandCursor)
        self.btn_ticket_del.setFixedHeight(26)
        self.btn_ticket_del.setToolTip("清空本机保存的推栏 ticket")
        self.btn_ticket_del.clicked.connect(self.char_clear_ticket)
        self._ink_act(self.btn_ticket_del, warn=True)

        # ── 三行各自成条：标签 84 · 问号 · 胶囊(值/状态/眼睛) │ 保存 │ 删除 ──
        v1.addWidget(self._char_conn_row(lb_api, help_api, self.ed_jx3_token,
                                         self.char_chip_api, self.dot_api,
                                         (self.btn_char_save, self.btn_char_del),
                                         eye=self.btn_char_eye))
        v1.addWidget(self._char_row_sep())
        v1.addWidget(self._char_conn_row(lb_tk, help_tk, self.ed_ticket,
                                         self.chip_ticket, self.dot_ticket,
                                         (self.btn_ticket_save, self.btn_ticket_del)))
        self._sync_ticket_btns()
        self._char_dot_update()          # 两个状态点：绿=有效 / 红=失效 / 灰=没验证过

        # 输入框压到 24：主题 QSS 的 padding 会把 setFixedHeight 撑回 30+，
        # 边框交给外层胶囊（QFrame#connField），这里必须彻底透明无线
        for _ed in (self.ed_jx3_token, self.ed_ticket):
            _ed.setFixedHeight(24)
            _ed.setStyleSheet("QLineEdit { background:transparent; border:none; "
                              "padding:0 2px; height:24px; min-height:0; max-height:24px; }")

        # 状态 / 提示两行不再挤在输入框下面（2026-11-21 按要求挪到下方「角色信息」
        # 卡里），这块只留入口本身。
        v.addWidget(c1)

        # ── 卡 2：5 张竖版名片卡从左到右直接并列 ──
        # 每张都是完整档案（名片图 + 名字 + 标签 + 阵营帮会 + 资历 + 奇遇）；
        # 没有角色的位置是虚线框 + 中间加号，不再另设详情卡或切换卡。
        # 2026-11-24：这一块不再套一层 setCard，卡片直接落在纸面上（照水墨稿）
        c2 = QWidget()
        c2.setObjectName("charRoles")
        v2 = QVBoxLayout(c2)
        v2.setContentsMargins(0, 0, 0, 0) if _host_mod().INK_UI["on"] else \
            v2.setContentsMargins(2, 0, 2, 0)
        v2.setSpacing(9 if _host_mod().INK_UI["on"] else 8)     # 设计稿 .roles gap 9

        top = QHBoxLayout()
        if _host_mod().INK_UI["on"]:
            # 设计稿标题行与卡片行只隔 9px；QHBoxLayout 默认 9px 上下外距
            # 会把卡片整体往下推 18px，这里手动收掉
            top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        t2 = QLabel("角色信息")
        t2.setObjectName("charRolesTitle" if _host_mod().INK_UI["on"] else "setCardTitle")
        if _host_mod().INK_UI["on"]:
            t2.setFixedHeight(20)
        top.addWidget(t2)
        # 标题后那行：有实时反馈就显示反馈，几秒后自动回到「当前状态」。
        # 单行 + 固定高度：内容再长也不许把标题行撑高（用户要求别缩放卡片）。
        self.char_card_title = QLabel("")
        self.char_card_title.setObjectName("charHint")
        self.char_card_title.setWordWrap(False)
        self.char_card_title.setFixedHeight(20 if _host_mod().INK_UI["on"] else 22)
        self.char_card_title.setMinimumWidth(0)
        self.char_card_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        # 纯文本状态行：登录通道已移除（2026-12-03），不再有可点击链接。
        self._card_quota_out = False
        top.addWidget(self.char_card_title, 1)
        # 刷新入口（2026-11-22 按要求只留「全部刷新」）：免费数据照样会跟着刷，
        # 见 _char_refresh_clicked；按钮本身不弹悬停提示，说明统一收进整行最后的问号。
        self.btn_char_card_refresh = QPushButton("全部刷新")
        self.btn_char_card_refresh.setObjectName("linkBtn")
        self.btn_char_card_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_char_card_refresh.setFixedHeight(17 if _host_mod().INK_UI["on"] else 26)
        self.btn_char_card_refresh.clicked.connect(self._char_refresh_clicked)
        self._ink_act(self.btn_char_card_refresh, strong=True)
        if _host_mod().INK_UI["on"]:
            self.btn_char_card_refresh.setFixedHeight(20)
        top.addWidget(self.btn_char_card_refresh)
        self.btn_char_manage = QPushButton("角色管理")
        self.btn_char_manage.setObjectName("linkBtn")
        self.btn_char_manage.setCursor(Qt.PointingHandCursor)
        self.btn_char_manage.setFixedHeight(17 if _host_mod().INK_UI["on"] else 26)
        self.btn_char_manage.clicked.connect(self._char_manage_open)
        self._ink_act(self.btn_char_manage, strong=True)
        if _host_mod().INK_UI["on"]:
            self.btn_char_manage.setFixedHeight(20)
        top.addWidget(self.btn_char_manage)
        # 整行最末的问号：三个按钮的说明都放这里，鼠标悬停或点一下都能看
        self.btn_char_help = QToolButton()
        self.btn_char_help.setObjectName("charRefreshHelp")
        self.btn_char_help.setText("?")
        self.btn_char_help.setCursor(Qt.PointingHandCursor)
        self.btn_char_help.setFixedSize(16, 16) if _host_mod().INK_UI["on"] else \
            self.btn_char_help.setFixedSize(22, 22)
        self.btn_char_help.setToolTip(_host_mod().CHAR_REFRESH_HELP)
        # 点一下也弹同一个自绘气泡（原生 QToolTip 四角带直角底，已弃用）
        self.btn_char_help.clicked.connect(lambda: _host_mod().tip_show_text(
            self.btn_char_help.mapToGlobal(QPoint(0, self.btn_char_help.height() + 4)),
            _host_mod().CHAR_REFRESH_HELP))
        top.addWidget(self.btn_char_help, 0, Qt.AlignVCenter)
        v2.addLayout(top)

        # 状态槽（原顶部输入框下面那两行灰字的位置）：内容照旧写入，但不自己
        # 上屏，统一喂给「角色信息」右边那行 —— 有反馈显示反馈，没有就显示当前状态。
        # 用 StateSlot 而不是 QLabel：以前那两个 QLabel 在构造时会以顶层窗口闪一下。
        self.char_box_state = _host_mod().StateSlot(lambda: self._char_on_state("box"))
        self.char_api_state = _host_mod().StateSlot(lambda: self._char_on_state("api"))
        self.char_hint_box = None

        div = QFrame()
        div.setObjectName("charDivider")
        div.setFixedHeight(1)
        if not _host_mod().INK_UI["on"]:
            v2.addWidget(div)

        # 卡片行放进横向滚动区：≤5 张时 stretch 居中（保持原样），
        # >5 张时自动出横向滚动条，往后拖能看到后面的角色。
        self.char_cards_scroll = QScrollArea()
        self.char_cards_scroll.setObjectName("charCardsScroll")
        self.char_cards_scroll.setWidgetResizable(False)   # 不拉伸内容，卡片多了才出横向滚动条
        self.char_cards_scroll.setFrameShape(QFrame.NoFrame)
        self.char_cards_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.char_cards_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        cards_host = QWidget()
        row = QHBoxLayout(cards_host)
        row.setContentsMargins(0, 0, 0, 2)
        row.setSpacing(12 if _host_mod().INK_UI["on"] else 14)
        row.addStretch(1)                       # 左 stretch：≤5 张时整体居中
        row.addStretch(1)                       # 右 stretch：卡片插在它前面
        self.char_slots = []
        self.char_cards_row = row
        self.char_cards_scroll.setWidget(cards_host)
        v2.addWidget(self.char_cards_scroll, 1)
        self._char_rebuild_slots(5)
        self._char_fill_roles()
        self._char_sync_title()        # 一进来就有那句状态提示，不用等切页
        v.addWidget(c2, 1)
        return pg

    def _char_row_sep(self):
        """连接面板三行之间的发丝线"""
        sep = QFrame()
        sep.setObjectName("charDivider")
        sep.setFixedHeight(1)
        sep.setMinimumWidth(0)
        return sep

    def _char_conn_row(self, label_widget, help_widget, field, chip, dot, btns,
                       eye=None):
        """连接面板里的一行：标签 84 · 问号 · 胶囊(值/状态/眼睛) │ 保存 │ 删除

        三个元素定死：标签列 84 宽 → 三行的胶囊左边缘齐成一条；胶囊吃满剩余
        宽度 → 右边缘齐；保存 / 删除落在最右，中间用 1px 竖线隔开（照参考稿）。
        """
        w = QWidget()
        w.setFixedHeight(35)          # 设计稿：三行各 35px
        h = QHBoxLayout(w)
        h.setContentsMargins(10 if _host_mod().INK_UI["on"] else 12, 0,
                            10 if _host_mod().INK_UI["on"] else 12, 0)
        h.setSpacing(9 if _host_mod().INK_UI["on"] else 8)
        h.addWidget(label_widget, 0, Qt.AlignVCenter)
        h.addWidget(help_widget, 0, Qt.AlignVCenter)
        h.addWidget(self._char_field(field, chip, dot, eye), 1)
        acts = QHBoxLayout()
        if _host_mod().INK_UI["on"]:
            # 设计稿 .acts：定宽 152、靠右、左侧一条 1px 竖线（把「值」和「操作」隔开）
            h.setSpacing(9)
            acts_w = QFrame()          # QFrame 才认 QSS 的 border-left
            acts_w.setObjectName("connActs")
            acts_w.setFixedWidth(152)
            acts.setContentsMargins(4, 0, 0, 0)
            acts.setSpacing(0)
            acts.addStretch(1)
            for i, b in enumerate(btns):
                if i:
                    acts.addWidget(self._char_vrule(), 0, Qt.AlignVCenter)
                acts.addWidget(b, 0, Qt.AlignVCenter)
            acts_w.setLayout(acts)
            # 分隔竖线单独一枚：QFrame 的 QSS border 在布局里时有时无，画个控件最稳
            vr = QFrame()
            vr.setObjectName("connVRule")
            vr.setFixedSize(1, 22)
            h.addWidget(vr, 0, Qt.AlignVCenter)
            h.addWidget(acts_w, 0, Qt.AlignVCenter)
            return w
        h.setSpacing(8)
        acts.setContentsMargins(2, 0, 0, 0)
        acts.setSpacing(7)
        for i, b in enumerate(btns):
            if i:
                acts.addWidget(self._char_vrule(), 0, Qt.AlignVCenter)
            acts.addWidget(b, 0, Qt.AlignVCenter)
        h.addWidget(self._char_vrule(), 0, Qt.AlignVCenter)
        h.addLayout(acts)
        return w

    def _char_field(self, field, chip, dot=None, eye=None):
        """把「输入值 · 状态点 · 状态字 · 眼睛」收进一个胶囊框

        边框画在外层 ConnField 上，里面的输入框彻底透明 —— 这样状态字和眼睛
        才落在框内部（以前状态字在框外面，看着像断开的两块）。
        """
        box = _host_mod().ConnField()
        box.setObjectName("connField")
        box.setFixedHeight(26 if _host_mod().INK_UI["on"] else 28)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(10 if _host_mod().INK_UI["on"] else 12, 0, 3, 0)
        lay.setSpacing(6)
        lay.addWidget(field, 1)
        if _host_mod().INK_UI["on"]:
            # 设计稿 .field .suffix：左边一条 1px 竖线、高 16、内距 8、与值隔 6
            if chip is not None or dot is not None:
                suf = QFrame()
                suf.setObjectName("connSuffix")
                suf.setFixedHeight(16)
                sv = QHBoxLayout(suf)
                sv.setContentsMargins(8, 0, 2, 0)
                sv.setSpacing(5)
                if dot is not None:
                    sv.addWidget(dot, 0, Qt.AlignVCenter)
                if chip is not None:
                    sv.addWidget(chip, 0, Qt.AlignVCenter)
                lay.setSpacing(6)
                lay.addWidget(suf, 0, Qt.AlignVCenter)
            if eye is not None:
                lay.addWidget(eye, 0, Qt.AlignVCenter)
            box.attach(field)
            return box
        if dot is not None:
            lay.addWidget(dot, 0, Qt.AlignVCenter)
        if chip is not None:
            lay.addWidget(chip, 0, Qt.AlignVCenter)
        if eye is not None:
            lay.addWidget(eye, 0, Qt.AlignVCenter)
        box.attach(field)
        return box

    def _char_vrule(self):
        """行内竖分隔：1px 发丝线（照参考稿把「值」和「操作」隔开）"""
        r = QFrame()
        r.setObjectName("connVRule")
        r.setFixedSize(1, 14)
        return r

    def _char_hidden(self):
        """本机移除清单：兼容早期存成 list 的情况"""
        h = self.cfg.get("char_hidden_roles") or {}
        if isinstance(h, dict):
            return {str(k): (dict(v) if isinstance(v, dict) else {})
                    for k, v in h.items()}
        return {str(x): {} for x in (h or [])}

    def _char_stored_roles(self):
        """上次连接各魔盒账号时累计保存下来的角色（跨重启不丢）"""
        out = []
        for r in (self.cfg.get("char_box_roles") or []):
            if isinstance(r, dict) and str(r.get("jx3id") or "").strip():
                out.append(dict(r))
        return out

    def _char_apply_prefs(self, roles):
        """按保存的顺序排，并过滤已移除的角色；没排过的保持魔盒原顺序"""
        hidden = self._char_hidden()
        order = [str(x) for x in (self.cfg.get("char_role_order") or []) if x]
        pos = {j: i for i, j in enumerate(order)}
        live = [r for r in (roles or [])
                if str(r.get("jx3id") or "")
                and str(r.get("jx3id") or "") not in hidden]
        live.sort(key=lambda r: pos.get(str(r.get("jx3id") or ""),
                                        len(pos) + 1000))
        return live

    def _char_extra_roles(self):
        """本机手动添加的角色（搜索进来的，不属于魔盒账号）"""
        out = []
        for r in (self.cfg.get("char_extra_roles") or []):
            if isinstance(r, dict) and str(r.get("jx3id") or "").strip():
                out.append(dict(r))
        return out

    def _char_all_roles(self):
        """魔盒角色 + 手动添加的角色

        同一角色两边都有时只留魔盒那份（魔盒那份带资历 / 门派，信息更全）；
        判重用「角色名 + 区服末段」，因为手动那份的 jx3id 是 roleId（7~8 位），
        和魔盒的 18 位 ID 对不上。
        """
        base = [dict(r) for r in (getattr(self, "char_roles", None) or [])]
        keys = {(str(r.get("name") or ""),
                 _host_mod().BoxApi.jx3api_server_hint(str(r.get("server") or "")))
                for r in base}
        for r in self._char_extra_roles():
            k = (str(r.get("name") or ""),
                 _host_mod().BoxApi.jx3api_server_hint(str(r.get("server") or "")))
            if k in keys:
                continue
            keys.add(k)
            base.append(r)
        return base

    def _char_visible_roles(self, limit=None):
        """角色页各处统一取「排序并过滤后」的角色，避免卡片与实际数据错位。

        默认取全部（卡片墙支持横向滚动后不再只显示 5 个）；显式传 limit 的
        调用点（如当前角色、计数）仍按给定值截断。
        """
        roles = self._char_apply_prefs(self._char_all_roles())
        return roles if limit is None else roles[:limit]

    def _char_rebuild_slots(self, n):
        """把名片卡数量调整到 n（n = max(5, 角色数+1)，末尾留一个加号空位）。

        横向滚动区里卡片按需增删；≤5 张靠两端 stretch 居中，>5 张撑出滚动条。
        """
        row = getattr(self, "char_cards_row", None)
        slots = getattr(self, "char_slots", None)
        if row is None or slots is None:
            return
        if len(slots) == n:
            return
        # 2026-12-15 闪退修复：销毁旧卡片前先收起悬停气泡、把队列里指向
        # 旧卡片的 ToolTip 事件处理掉，避免 deleteLater 后过滤器打到已失效对象。
        _app = QApplication.instance()
        _ctrl = getattr(_app, "_tip_ctrl", None) if _app is not None else None
        if _ctrl is not None and _host_mod()._qt_alive(getattr(_ctrl, "card", None)):
            try:
                _ctrl.card.hide()
            except Exception:
                pass
        _app.processEvents() if _app is not None else None
        # 清空整行（含两端 stretch）
        while row.count():
            it = row.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        old = slots[:]
        slots[:] = []
        row.addStretch(1)
        for i in range(n):
            card = CharCard(i)
            card.picked.connect(self._char_slot_clicked)
            card.refresh.connect(self._char_refresh_one)
            card.stat_clicked.connect(self._open_stat_for_role)
            row.addWidget(card, 0, Qt.AlignTop)
            slots.append(card)
        row.addStretch(1)
        for c in old:
            c.deleteLater()
        # 卡片数变了，横向滚动区的内容尺寸和卡片高度都要重算
        QTimer.singleShot(0, self._char_fit_cards)

    def _char_manage_open(self):
        """角色管理：排序 / 移除 / 恢复，结果写入本机配置并立刻重排名片

        搜索添加进来的角色也一起列出来 —— 不然它们进了名片墙却没有移除入口。
        """
        roles = self._char_apply_prefs(self._char_all_roles())
        dlg = _host_mod().RoleManageDialog(self, roles, self._char_hidden())
        if dlg.exec() != QDialog.Accepted:
            return
        order_ids = dlg.result_order()
        pool = dlg.result_roles()
        hidden = dlg.result_hidden()
        self.cfg["char_role_order"] = order_ids
        self.cfg["char_hidden_roles"] = hidden
        self._save_cfg()

        self.char_roles = [pool[j] for j in order_ids if j in pool]
        dirty = False
        for jid in hidden:
            if jid in order_ids:
                continue
            self.char_card_cache.pop(jid, None)
            try:
                (_host_mod().BoxApi.data_dir() / "char_card" / f"{jid}.png").unlink(
                    missing_ok=True)
            except Exception:
                pass
            dirty = True
        if dirty:
            self._char_cache_save()
        self.char_cur = self.char_roles[0] if self.char_roles else None
        self._char_fill_roles()
        self.char_api_state.setText(
            f"已保存 · 名片按新顺序显示（{len(roles)} 张）")
        self._char_sync_title()

    def _char_fill_relay_tong(self):
        """用免费中转给缺帮会的角色补一次（添加角色后自动触发）

        所有添加方式（角色搜索 / 推栏 / 本机 / 魔盒 / 茗伊快照 / 恢复）最终都会
        走 _char_fill_roles，这里统一兜底：中转免令牌、不扣 JX3API 额度，只查
        「帮会还空着且 24 小时内没试过」的角色；查完（含无帮会）写时间戳防反复。
        """
        if getattr(self, "_char_demo", False) or getattr(self, "no_save", False):
            return
        if not _host_mod().BoxApi.jx3_relay_enabled():
            return
        inflight = getattr(self, "_char_tong_inflight", None)
        if inflight is None:
            inflight = self._char_tong_inflight = set()
        w = getattr(self, "_char_tong_worker", None)
        if w is not None:
            # 上一轮还在跑（或 finished 回调还没跑）：等它结束再扫一次，新加的不会漏
            self._char_tong_again = True
            return
        now = time.time()
        targets = []
        for r in self._char_visible_roles():
            jid = str(r.get("jx3id") or "")
            if not jid or jid in inflight:
                continue
            ent = self.char_card_cache.get(jid) or {}
            ident = ent.get("identity") or {}
            if str(ident.get("tongName") or "").strip():
                continue
            try:
                last = float(ent.get("relay_tong_at") or 0)
            except (TypeError, ValueError):
                last = 0.0
            if last and now - last < 86400:
                continue
            targets.append(r)
        if not targets:
            return
        inflight.update(str(r.get("jx3id") or "") for r in targets)
        w = _host_mod().RelayTongWorker(self, targets)
        w.one.connect(self._char_relay_tong_done)
        w.finished.connect(self._char_tong_finished)
        self._char_tong_worker = w
        w.start()

    def _char_relay_tong_done(self, jid, res):
        jid = str(jid or "")
        inflight = getattr(self, "_char_tong_inflight", None)
        if inflight is not None:
            inflight.discard(jid)
        res = res or {}
        ent = dict(self.char_card_cache.get(jid) or {})
        ent["relay_tong_at"] = time.time()
        ok = bool(res.get("ok"))
        d = res.get("detail") or {}
        if ok and isinstance(d, dict) and d:
            ident = dict(ent.get("identity") or {})
            for k in ("roleName", "serverName", "zoneName", "roleId", "globalId",
                      "forceName", "bodyName", "campName", "tongName", "tongId"):
                v = d.get(k)
                if v not in (None, "") and not str(ident.get(k) or "").strip():
                    ident[k] = v
            if ident:
                ent["identity"] = ident
            hist = _host_mod()._role_history(d)
            if hist:
                ent["history"] = hist
        self.char_card_cache[jid] = ent
        self._char_cache_save()
        if ok:
            c = self._char_card_for(jid)
            if c is not None:
                c.set_tong((ent.get("identity") or {}).get("tongName") or "", "ok")

    def _char_tong_finished(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_char_tong_worker", None)
        _host_mod()._retire_slot(self, "_char_tong_worker", w)
        if getattr(self, "_char_tong_again", False):
            self._char_tong_again = False
            QTimer.singleShot(0, self._char_fill_relay_tong)

    def _char_fill_roles(self):
        """把魔盒角色依次铺到横向卡片墙；至少 5 张，末尾永远留一个加号空位。

        ≤4 角色 → 5 张（现状）；5 角色 → 6 张（第 6 个加号）；
        >5 角色 → 角色数+1 张，自动出横向滚动条。
        """
        cards = getattr(self, "char_slots", None)
        if not cards:
            return
        roles = self._char_visible_roles()
        self._char_rebuild_slots(max(5, len(roles) + 1))
        cards = self.char_slots
        for i, c in enumerate(cards):
            if i < len(roles):
                r = roles[i]
                jid = str(r.get("jx3id") or "")
                c.set_role(r, self._char_seniority(jid),
                           money=self._char_money_for_role(r))
                # 有接口缓存就用真名片，没有就按体型铺内置默认图（萝莉1/正太2/成女3/成男4）
                f = self._char_avatar_file(jid)
                if f:
                    c.set_avatar_file(f)
                else:
                    d = self._char_default_avatar(r)
                    if d:
                        c.set_avatar_file(d, fill=True)
                    else:
                        # 体型两边都没给：用姓字牌，别让卡片空成「暂无名片」
                        c.set_avatar_initial(r.get("name") or jid)
            else:
                c.set_empty()
        self.char_cur = roles[0] if roles else None
        self._char_load_cached_cards()
        # 缓存先上屏；免费接口的补查挪到事件循环里跑。构建 16 个页面时
        # 同步启动 CharStatusWorker/成就线程会和 UI 抢 CPU，实测窗口晚出来
        # 一秒多；延后到下一轮事件，界面先显示在用户面前。
        QTimer.singleShot(0, self._char_load_cards)
        # 缺帮会的角色（不限添加方式）用免费中转补一次，免令牌不扣额度
        QTimer.singleShot(0, self._char_fill_relay_tong)

    def _char_refresh_one(self, i):
        """名片右上角 ↻：只刷这一张卡（免费渠道 + 有令牌时补身份/名片）

        为什么要它：号多又开了 API 的人点「全部刷新」会按角色数花额度，
        只想知道某一张准不准的时候不该连累别人。这里只对这一个角色发请求。
        """
        roles = self._char_visible_roles()
        if not (0 <= int(i) < len(roles)):
            return
        r = roles[int(i)]
        self._refresh_local_money()
        name = str(r.get("name") or r.get("jx3id") or "这个角色")
        tok = str(self.cfg.get("jx3api_token") or "").strip()
        ready = bool(tok or _host_mod().BoxApi.jx3_relay_enabled())
        # 免费数据（在线 / 装分 / 名片图 / 获赞）只刷这一个；
        # 单卡 ↻ 是手动入口，允许那 1 次 JX3API 批量在线补真实在线 / 帮会
        n, st = self._char_status_refresh(force=True, only=int(i), paid=True)
        if st == "busy":
            self._char_live(f"「{name}」正在刷新中…结束后会自动补一次", hold=8)
        elif st == "demo":
            pass
        elif ready:
            # 有令牌 / 免费通道：接着补身份细节与奇遇，反馈由下面那轮写
            self._char_live(f"正在刷新「{name}」（含 JX3API 补查）…", hold=30)
        elif n:
            self._char_live(f"正在刷新「{name}」的在线 / 装分 / 名片…", hold=20)
        else:
            self._char_live(f"「{name}」没有可刷的免费项", hold=6)
        # 魔盒成就（资历 / 绝世·普通奇遇）跟着这张卡主动重拉一次（免费，不花 JX3API 额度）；
        # 按角色各自的账号 token 查，切过号的旧角色同样能刷新。
        self._char_stat_refresh(force=True, only=int(i))
        if ready:
            self._char_card_refresh(only=int(i), force=True)

    def _char_slot_clicked(self, i):
        """点有角色的卡：只把这张设成当前角色，**不联网重查**（用户要求：
        误点一张卡就烧掉 3 次调用太亏）；要更新请点右上角「刷新名片」。
        点空位：弹「添加角色」（从魔盒添加 / 角色搜索 / 推栏名搜索）。
        """
        roles = self._char_visible_roles()
        if i < len(roles):
            self.char_cur = roles[i]
        else:
            self._char_add_role_dialog()

    def _char_add_role_dialog(self):
        """空名片加号 → 添加角色：从魔盒添加 / 角色搜索 / 推栏名搜索"""
        if getattr(self, "_char_demo", False):
            return
        dlg = AddRoleDialog(self, token=str(self.cfg.get("jx3api_token") or ""))
        dlg.picked.connect(self._char_add_role_action)
        dlg.chosen.connect(self._char_add_searched)
        # 搜索线程挂在窗上，窗不能中途被 GC 掉
        self._add_role_dlg = dlg
        try:
            dlg.exec()
        finally:
            self._add_role_dlg = None

    def _char_add_role_action(self, act):
        """「从魔盒添加」：默认保留已有角色，清理当前魔盒浏览器登录态并登录新魔盒账号追加角色。"""
        if act == "box":
            if getattr(self, "_char_demo", False):
                return
            w = getattr(self, "_char_worker", None)
            if w is not None and w.isRunning():
                self._char_live("正在连接魔盒，等这一轮结束再添加新魔盒账号…", hold=6)
                return
            # 保留已有角色，新登录的魔盒账号角色会合并追加进来（旧角色各自令牌保留在 box_role_tokens.json）
            self._char_replace_roles = False
            self._char_unhide_on_add = True
            self.box_token = ""
            self.char_connect_box(False, switch_new=True)

    def _char_add_searched(self, cand):
        """搜索结果 → 追加到名片墙（存本机配置，下次启动还在）

        拿到的 ID 直接当名片缓存的键（roleId 优先）：免费那条链
        （推栏官方 / badge / 名片直连）全靠它认人。
        """
        cand = dict(cand or {})
        rid = str(cand.get("roleid") or "").strip()
        gid = str(cand.get("global_id") or "").strip()
        jid = rid or gid
        name = str(cand.get("name") or "").strip()
        if not (jid and name):
            self.char_api_state.setText("这个角色没有可用的角色 ID，换一个候选再试")
            return
        zone = str(cand.get("zone") or "").strip()
        srv = str(cand.get("server") or "").strip()
        # 2026-12-11：kungfu 三种写法都要收 —— 门派名直接用；心法名
        # （易筋经/孤锋诀/问水诀…）走 jcl_calc 反推门派；推栏拼音走
        # KUNGFU_CN。反不出才留空交给免费渠道 official.force 兜底，
        # 绝不把心法名当门派种进去（配色错，还会挡住兜底）。
        _kf_raw = str(cand.get("kungfu") or "").strip()
        _kf = ""
        if _kf_raw and _host_mod().jcl_calc:
            _kf = _host_mod().jcl_calc.force_from_kungfu(_kf_raw)
            if not _kf:
                _kf = str(_host_mod()._JjcDialogBase.KUNGFU_CN.get(
                    _kf_raw.lower(), "") or "").strip()
        role = {"jx3id": jid, "name": name,
                "server": f"{zone}/{srv}" if (zone and srv) else (srv or zone),
                "zone": zone, "roleId": rid, "profession": _kf or _kf_raw,
                "global_id": gid, "manual": True}
        extras = [r for r in (self.cfg.get("char_extra_roles") or [])
                  if isinstance(r, dict)
                  and str(r.get("jx3id") or "") != jid]
        extras.append(role)
        self.cfg["char_extra_roles"] = extras
        # 用户主动搜索重新添加时，解除旧的本机隐藏记录（按 jx3id 及同名同服匹配）
        _hidden = self._char_hidden()
        if _hidden:
            _srv_hint = _host_mod().BoxApi.jx3api_server_hint(role["server"])
            _drop = [jid]
            for _hk, _hv in _hidden.items():
                if _hk in _drop:
                    continue
                if isinstance(_hv, dict):
                    _hn = str(_hv.get("name") or "").strip()
                    _hs = _host_mod().BoxApi.jx3api_server_hint(str(_hv.get("server") or ""))
                    if _hn and _hn == name and (not _srv_hint or not _hs or _hs == _srv_hint):
                        _drop.append(_hk)
            _changed_h = False
            for _dk in _drop:
                if _dk in _hidden:
                    _hidden.pop(_dk, None)
                    _changed_h = True
            if _changed_h:
                self.cfg["char_hidden_roles"] = _hidden
        # 2026-12-11：搜索候选已经带 roleId / globalId / 门派 / 区服 —— 直接种进
        # identity 分区当缓存。这样「搜一个角色花 4 次额度」变成：搜索 1 次
        # （拿 ID，省不掉）+ 状态刷新 1 次（真实在线）；身份 / 名片那两笔
        # /role/detail + /card/record 不再自动花。门派 / 帮会 / 装分 / 名片图 /
        # 获赞全部由推栏免费渠道（CharStatusWorker）补上。
        now = time.time()
        ent = dict(self.char_card_cache.get(jid) or {})
        idt = dict(ent.get("identity") or {})
        # _kf 已在上面把门派名/心法名/拼音统一归一成标准中文门派名。
        for _k, _v in (("roleId", rid), ("globalId", gid),
                       ("forceName", _kf),
                       ("serverName", srv), ("zoneName", zone)):
            if _v and not str(idt.get(_k) or "").strip():
                idt[_k] = _v
        if idt:
            ent["identity"] = idt
        ats = dict(ent.get("at") or {})
        # 两张付费分区都打上时间戳：card 分区留空也不是「没查过」，新鲜度判断
        # 就不会把 /role/detail + /card/record 当成待补项反复扣额度。
        # 想要更全的身份细节（曾用名 / 帮会履历）仍可单卡 ↻ 强制补查。
        if not ats.get("identity"):
            ats["identity"] = now
        if not ats.get("card"):
            ats["card"] = now
        ent["at"] = ats
        ent.setdefault("history", {})
        ent.setdefault("errors", [])
        self.char_card_cache[jid] = ent
        self._save_cfg()
        self._char_cache_save()
        self._char_fill_roles()
        roles = self._char_visible_roles()
        idx = next((i for i, r in enumerate(roles)
                    if str(r.get("jx3id") or "") == jid), -1)
        if idx >= 0:
            # 设成当前角色后只走免费渠道刷。不调 _char_refresh_one —— 它里面
            # force=True 的 _char_card_refresh 会花身份 + 名片两笔 JX3API 额度。
            self.char_cur = roles[idx]
            self._char_sync_title()
            self._char_status_refresh(force=True, only=idx)  # 在线/门派/装分/名片图/获赞（推栏免费）
            self._char_stat_refresh(only=idx)                # 资历/奇遇数（魔盒免费）
            c = self._char_card_for(jid)
            if c is not None:
                self._char_apply_card(c, self.char_card_cache.get(jid) or {})
        self.char_api_state.setText(f"已添加「{name}」")

    def _char_seniority(self, jid):
        """算某个角色的 (资历, 完成数, 总数)；成就库没加载就返回 None

        与成就页同一套口径：已完成成就点数 + 隐藏成就点数（游戏里算、百科列表没有）。
        """
        items = getattr(self, "box_items", None) or []
        stats = (getattr(self, "box_role_stats", None)
                 or self.cfg.get("box_role_stats") or {})
        if not items:
            # 成就库还没加载：退回缓存快照
            st = stats.get(jid) or {}
            if st.get("pts") is not None:
                return (st.get("pts"), st.get("done"), st.get("total") or 1)
            return None
        done = (getattr(self, "box_role_done", {}) or {}).get(jid)
        cur = str((getattr(self, "box_role", None) or {}).get("jx3id") or "")
        if done is None and jid == cur:
            done = getattr(self, "box_done", set())
        if done is None:
            st = stats.get(jid) or {}
            if st.get("pts") is not None:
                return (st.get("pts"), st.get("done"), st.get("total") or 1)
            return None
        if not done:
            # 当前角色实时 done 还是空集（成就页刚加载完、数据没到），
            # 但缓存里有算好的点数：先用缓存，别把资历闪成「—」
            st = stats.get(jid) or {}
            if st.get("pts") is not None:
                return (st.get("pts"), st.get("done"), st.get("total") or 1)
            return None
        # 2026-12-14：资历点数和成就页圆环统一走 _box_pts_current（实时算），
        # 消除「上方卡 178940 / 下方圆环 180595」那种快照漂移。
        pts = self._box_pts_current(done)
        total = sum(1 for it in items if self._in_total(it))
        n = sum(1 for it in items if it["id"] in done and self._in_total(it))
        return (pts, n, total or 1)

    def _char_event_stat(self, ev):
        """奇遇口径：只算普通 / 绝世奇遇（level 1、2），已触发按 status 判定。

        实测 /event/records?full=1 返回 143 条：132 条 status=1（已触发），
        11 条 status=0（未触发）；但只有 59 条带 time。老版本拿 time 当
        「已触发」，于是把 132 算成 59；又把 82 条等级 3 的宠物 / 小奇遇
        算进分母，才出现 59/143。工作台的 50/60 正是只看 level 1、2：
        实测 61 个里已触发 50 个、未触发 11 个。
        """
        rows = [x for x in (ev or []) if isinstance(x, dict)]
        big = [x for x in rows if x.get("level") in (1, 2)]
        pet = [x for x in rows if x.get("level") not in (1, 2)]
        if not big:                       # 接口改口径时退回全量，不写死等级
            big, pet = rows, []

        def hit(x):
            return (x.get("status") == 1 or bool(x.get("time"))
                    or (x.get("source") or 0) > 0)

        def pair(lst):
            return (sum(1 for x in lst if hit(x)), len(lst))

        return {
            "got": pair(big)[0], "total": len(big),
            "miss": [str(x.get("event") or "") for x in big if not hit(x)],
            "lv1": pair([x for x in big if x.get("level") == 1]),
            "lv2": pair([x for x in big if x.get("level") == 2]),
            "pet": len(pet), "pet_got": pair(pet)[0],
        }

    def _char_cache_path(self):
        return _host_mod().BoxApi.data_dir() / "char_card" / "cache.json"

    def _char_cache_load(self):
        try:
            p = self._char_cache_path()
            if p.is_file():
                mtime = p.stat().st_mtime
                d = json.loads(p.read_text(encoding="utf-8"))
                out = {}
                fixed = False
                for k, v in d.items():
                    if not isinstance(v, dict):
                        continue
                    if not isinstance(v.get("at"), dict):
                        # v1.63 及更早的缓存没记时间：用文件修改时间兜底，
                        # 卡片上至少有个日期，而不是一进来就显示「过期」
                        v["at"] = {"identity": mtime, "card": mtime, "event": mtime}
                    else:
                        # 也有 at 在、但只记了 identity 的中间版本：缺哪个分区就用
                        # 文件时间补哪个 —— 前提是该分区确实有内容，不然会把
                        # 「从没查过」当成「刚查过」。
                        for _p in ("identity", "card", "event"):
                            if not v["at"].get(_p) and v.get(_p):
                                v["at"][_p] = mtime
                    # 跨机搬来的缓存：avatar_file 存的是**别人机器**上的绝对
                    # 路径，本机读不到就让整张卡退回门派纹章。这里就地改成本机
                    # 能读到的路径（同名文件优先，其次按 jid）并回写缓存。
                    av = v.get("avatar_file")
                    if av:
                        rv = self._char_avatar_resolve(av, str(k))
                        if rv != av:
                            v["avatar_file"] = rv
                            fixed = True
                    # 历史缓存键迁移：旧版本把在线/装分这块存在 "unua" 下。
                    # 搬到 status 后立刻删掉旧键，下次保存落盘就彻底没有了；
                    # 不迁移的话升级后老用户第一次进页面会白一轮再重新查。
                    if "unua" in v:
                        if not v.get("status"):
                            v["status"] = v.get("unua")
                        v.pop("unua", None)
                        fixed = True
                    # 2026-12-11：老 version 的 status 块没有 at，_char_status_refresh
                    # 据此算 TTL，读到 0 就当过期 → 每次打开都白花 1 次 JX3API 批量
                    # 在线额度。用缓存文件修改时间兜底，让 TTL 立即生效。
                    _st = v.get("status")
                    if isinstance(_st, dict) and not _st.get("at"):
                        _st["at"] = mtime
                        fixed = True
                    out[str(k)] = v
                if fixed:
                    try:
                        p.write_text(json.dumps(out, ensure_ascii=False),
                                     encoding="utf-8")
                    except Exception:
                        pass
                return out
        except Exception:
            pass
        return {}

    def _char_cache_save(self):
        try:
            p = self._char_cache_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(self.char_card_cache, ensure_ascii=False),
                         encoding="utf-8")
        except Exception:
            pass

    def _char_cache_clear(self):
        self.char_card_cache = {}
        try:
            self._char_cache_path().unlink(missing_ok=True)
        except Exception:
            pass

    def _char_avatar_file(self, jid):
        try:
            p = _host_mod().BoxApi.data_dir() / "char_card" / f"{jid}.png"
            return str(p) if p.is_file() else ""
        except Exception:
            return ""

    def _char_avatar_resolve(self, path, jid=""):
        """名片图路径归一化 —— 缓存里的绝对路径可能来自**另一台机器**。

        v1.74 起缓存跟着交接包跨机搬过，avatar_file 存的是别人机器上的
        `C:\\Users\\<别人的用户名>\\...\\char_card\\<jid>.png`，在本机 isfile()
        为假，卡片就静默退回门派纹章 —— 表现为「获取不到名片」。
        这里只认**文件名**：原路径能读就用；读不到就按同名文件去本机
        char_card 目录找；再不行按 jid 找；全都没有才返回空串。
        """
        p = str(path or "").strip()
        if p and os.path.isfile(p):
            return p
        try:
            base = os.path.basename(p.replace("\\", "/"))
            if base:
                q = _host_mod().BoxApi.data_dir() / "char_card" / base
                if q.is_file():
                    return str(q)
        except Exception:
            pass
        return self._char_avatar_file(jid)

    def _char_cached_ident(self, jid):
        """缓存里能拼出的门派/体型

        新电脑只登录魔盒 + 填票据时，身份接口（要令牌）没跑过，identity 是空的；
        门派/体型只有推栏官方那份（存在 status.official 里）。不兜这一层，
        兜底名片图就会退到「4 个简笔画」，而不是门派纹章。
        """
        ent = (getattr(self, "char_card_cache", {}) or {}).get(str(jid or "")) or {}
        ident = ent.get("identity") or {}
        off = ent.get("official") or (ent.get("status") or {}).get("official") or {}
        out = {}
        f = str(ident.get("forceName") or off.get("force") or "").strip()
        b = str(ident.get("bodyName") or off.get("body") or "").strip()
        if f:
            out["forceName"] = f
        if b:
            out["bodyName"] = b
        return out

    def _char_body_cn(self, role, ident=None):
        """体型中文名：付费接口优先，其次魔盒的 body_type

        接口偶尔会给「萝莉体型」这种带后缀的写法，统一收敛到四个词，
        否则默认名片图对不上。
        """
        body = str((ident or {}).get("bodyName") or "").strip()
        if body:
            if body.isdigit():
                return _host_mod().BODY_TYPE_CN.get(int(body), "")
            for k in ("萝莉", "正太", "成女", "成男"):
                if k in body:
                    return k
            return body
        raw = (role or {}).get("raw")
        if not isinstance(raw, dict):
            raw = {}
        try:
            got = _host_mod().BODY_TYPE_CN.get(int(raw.get("body_type")), "") or ""
        except (TypeError, ValueError):
            got = ""
        if got:
            return got
        # 魔盒角色列表常常不给体型，退回缓存里官方那份
        return self._char_cached_ident((role or {}).get("jx3id")).get("bodyName", "")

    def _char_force_name(self, role, ident=None):
        """门派名（收敛别名），用来匹配「门派_体型.png」这张默认名片图"""
        ident = ident if isinstance(ident, dict) else {}
        role = role if isinstance(role, dict) else {}
        f = str(ident.get("forceName") or role.get("profession") or "").strip()
        if not f or f.isdigit():      # 魔盒偶尔给门派编号，不能当名字用
            raw = role.get("raw")
            if isinstance(raw, dict):
                f = str(raw.get("force_name") or "").strip()
        if not f or f.isdigit():
            # 免费模式下身份接口没跑，门派只在缓存的官方结果里
            f = self._char_cached_ident(role.get("jx3id")).get("forceName", "")
        if not f or f.isdigit():
            return ""
        return _host_mod()._FORCE_ALIAS.get(f, f)

    def _char_default_avatar(self, role, ident=None):
        """拿不到真名片图时的内置替代图，三级匹配

        1. 先找「门派_体型.png」，例如 `万灵山庄_成女.png`
           —— 立绘是分门派体型的，绝不能拿一张图套所有角色；
        2. 没有立绘就用门派纹章（school_vector/ 里的魔盒矢量图标）：
           只有门派一个维度，绝不会把体型/门派画错，跟整卡背景同一个徽记；
        3. 门派都不知道才退回按体型的线稿：萝莉 1 / 正太 2 / 成女 3 / 成男 4。

        %APPDATA%\\JX3KeyMover\\char_default\\ 里放同名文件可覆盖内置图。
        """
        body = self._char_body_cn(role, ident)
        names = []
        force = self._char_force_name(role, ident)
        if force and body:
            names.append(f"{force}_{body}.png")

        dirs = []
        try:
            base = os.environ.get("APPDATA") or str(Path.home())
            dirs.append(os.path.join(base, "JX3KeyMover", "char_default"))
        except Exception:
            pass
        exe_base = getattr(sys, "_MEIPASS", None)
        if exe_base:
            dirs.append(os.path.join(exe_base, "char_default"))
        try:
            dirs.append(os.path.join(os.path.dirname(os.path.abspath(_host_mod().__file__)),
                                     "char_default"))
        except NameError:
            pass
        for name in names:
            for d in dirs:
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    return p
        # 没有这张立绘：用门派纹章顶上（比按体型硬套线稿可靠，也不会串门派）
        v = _host_mod()._school_vector_path(force)
        if v:
            return v
        # 连门派都没有，才用分体型的线稿兜底
        body_img = _host_mod().BODY_DEFAULT_IMG.get(body)
        if body_img:
            for d in dirs:
                p = os.path.join(d, body_img)
                if os.path.isfile(p):
                    return p
        return ""

    def _char_install_defaults(self):
        """把内置默认名片图放一份到 %APPDATA%，方便用户替换

        只补齐缺的文件、不覆盖已有文件：用户改过的图不会被下次启动盖掉，
        而新版本追加的「门派_体型.png」也能自动出现。
        """
        src = ""
        for c in (os.path.join(getattr(sys, "_MEIPASS", "") or "", "char_default"),
                  os.path.join(os.path.dirname(os.path.abspath(_host_mod().__file__)),
                               "char_default")):
            if c and os.path.isdir(c):
                src = c
                break
        if not src:
            return 0
        try:
            base = os.environ.get("APPDATA") or str(Path.home())
            out = Path(base) / "JX3KeyMover" / "char_default"
        except Exception:
            return 0
        n = 0
        try:
            out.mkdir(parents=True, exist_ok=True)
            for fn in sorted(os.listdir(src)):
                if not fn.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue
                dst = out / fn
                if dst.is_file():          # 用户可能改过，别覆盖
                    continue
                s = os.path.join(src, fn)
                if os.path.isfile(s):
                    shutil.copy2(s, dst)
                    n += 1
        except OSError:
            pass
        return n

    def _char_card_for(self, jid):
        for c in getattr(self, "char_slots", []) or []:
            if c.role is not None and c.jx3id == str(jid):
                return c
        return None

    def _char_load_cached_cards(self):
        """有本机缓存就先渲染身份 / 奇遇，不必每次启动都花付费额度"""
        for c in getattr(self, "char_slots", []) or []:
            if c.role is None:
                continue
            out = self.char_card_cache.get(c.jx3id)
            if out:
                self._char_apply_card(c, out, from_cache=True)

    def _char_gap(self, jid, part):
        """分区没过期，但里面字段空着 → 返回空缺项名，齐全返回空列表

        以前只按 7 天 TTL 判断，接口给了一份「有门派没帮会」的残缺数据，
        就要空等一周才会重问 —— 这就是「有的人显示帮会、有的人一直空」。
        """
        prev = self.char_card_cache.get(str(jid)) or {}
        if part == "identity":
            idt = prev.get("identity") or {}
            if not isinstance(idt, dict) or not idt:
                return []            # 整份都没有，交给 TTL 那条处理
            return [k for k in self.CHAR_GAP_KEYS if not str(idt.get(k) or "").strip()]
        if part == "card":
            c = prev.get("card") or {}
            if not isinstance(c, dict) or not c:
                return []
            if not str(prev.get("avatar_file") or "").strip():
                return ["avatar_file"]
        return []

    def _char_part_ts(self, jid, part):
        out = self.char_card_cache.get(str(jid)) or {}
        at = out.get("at") or {}
        try:
            return float(at.get(part) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _char_due_parts(self, jid, parts=("identity", "card")):
        """这个角色哪几项该补查了

        算「该查」的两种情况：
          ① 没缓存，或过了 TTL（身份 / 名片 7 天）；
          ② 没过期，但字段空着（帮会 / 门派 / 体型 / 阵营 / 名片图）——
             接口对不同角色给的完整度不一样，按「哪个空补哪个」处理；
             但同一项两次补查至少隔 CHAR_GAP_RETRY，免得散人角色反复花钱。

        奇遇(event)已从卡面删除，不再查它白花 token 额度。
        """
        now = time.time()
        due = []
        for p in parts:
            ts = self._char_part_ts(jid, p)
            if not ts or now - ts > self.CHAR_TTL.get(p, 86400):
                due.append(p)
                continue
            if self._char_gap(jid, p) and now - ts > self.CHAR_GAP_RETRY:
                due.append(p)
        return due

    def _char_history_tip(self, jid, out=None):
        """曾用名 / 帮会履历做成状态行的悬停提示（卡片本身不弹悬停）"""
        h = ((out or self.char_card_cache.get(str(jid)) or {}).get("history") or {})
        if not isinstance(h, dict):
            return ""
        lines = []
        names = [n for n in (h.get("names") or []) if n]
        if names:
            more = f" 等 {len(names)} 个" if len(names) > 6 else ""
            lines.append("曾用名：" + "、".join(names[:6]) + more)
        tongs = [t for t in (h.get("tongs") or [])
                 if isinstance(t, dict) and t.get("name")]
        if tongs:
            bits = []
            for t in tongs[:8]:
                a = t.get("first") or t.get("time") or ""
                b = t.get("last") or a
                when = f"{a}~{b}" if b and b != a else a
                bits.append(f"{when} {t['name']}".strip())
            lines.append("帮会履历：" + "；".join(bits))
        # roleHistory 里每条都带当时的 server，出现过当前区服以外的才值得提
        src = out or self.char_card_cache.get(str(jid)) or {}
        ident = src.get("identity") or {}
        cur = str(ident.get("serverName") or ident.get("server") or "").strip()
        srv = [s for s in (h.get("servers") or []) if s and s != cur]
        if srv:
            lines.append("履历区服：" + "、".join(srv[:6]))
        if not lines:
            return ""
        return ("<b>角色履历</b><br>" + "<br>".join(html.escape(x) for x in lines)
                + "<br><span style='color:#9AA6B5'>来源 /role/detail?history=1</span>")

    def _char_fail_state(self, errs):
        """把报错归成四类，卡片上分别写原因，别混成一句「未返回」"""
        txt = " ".join(str(e) for e in (errs or []))
        if not txt:
            return "ok"
        if "令牌" in txt:
            return "noapi"
        if "没收录" in txt or "404" in txt:
            return "missing"
        if "ticket" in txt.lower():
            return "ticket"
        return "error"

    def _char_event_hint(self, state, errs):
        if state == "ok":
            return "—（无奇遇记录）"
        if state == "noapi":
            return "—（需 JX3API 令牌）"
        if state == "missing":
            return "—（接口未收录）"
        if state == "ticket":
            return "—（ticket 失效）"
        return ("；".join(errs)[:22] if errs else "—（接口出错）")

    def _char_stat_refresh(self, force=False, only=None):
        """给名片卡补「资历 / 绝世·普通」：只读魔盒成就，免费，不花 JX3API 额度

        触发时机：连上魔盒拿到角色后、进入角色页时。
        - 缓存里已有结果：先把数字刷上屏（换号 / 成就页刷新后卡片不会自动重画，
          这是「资历明明算过却显示 —」的根因）；
        - 「奇遇数」比资历多一份数据（每角色的已完成成就 id），所以没算过 ev
          就补拉一轮，算完连同资历一起落盘，之后不再请求。
        """
        if getattr(self, "_char_demo", False) or getattr(self, "no_save", False):
            return
        # 磁盘兜底：启动后还没点过「连接魔盒」时 box_token 是空的，
        # 以前这里直接 return，资历/奇遇就一直是「—」。
        tok = getattr(self, "box_token", "") or _host_mod().BoxApi.load_token()
        if tok:
            self.box_token = tok
        role_tokens = _host_mod().BoxApi.load_role_tokens()   # 多账号：角色 → 各自账号 token
        roles = self._char_visible_roles()
        if only is not None:
            roles = [roles[only]] if 0 <= only < len(roles) else []
        if not roles:
            return
        if not tok and not role_tokens:
            # 2026-12-22：浏览器里登录魔盒 ≠ 软件拿到 token，只有「连接魔盒」
            # 才会把登录态存进 box_token.json。手动刷新时缺 token 以前是静默
            # return，看起来像「点了没同步」，这里给一句明确指引；自动路径不打扰。
            if force:
                self._char_live("魔盒未连接：先点左上角「连接魔盒」，成就/奇遇才能同步", hold=10)
            return
        w = getattr(self, "_char_stat_worker", None)
        if w is not None:
            # 上一轮还没走完（含 finished 回调排队中）：保留 force 标志，等它结束立刻补刷
            self._char_stat_again = True
            self._char_stat_again_force = (
                bool(getattr(self, "_char_stat_again_force", False)) or bool(force))
            return
        done_map = getattr(self, "box_role_done", None) or {}
        stats = getattr(self, "box_role_stats", None) or {}
        if not stats:
            stats = self.cfg.get("box_role_stats") or {}
        need = []
        for r in roles:
            jid = str(r.get("jx3id") or "")
            if not jid:
                continue
            st = stats.get(jid) or {}
            # 有缓存先把资历/奇遇刷上屏，不联网
            self._char_stat_apply(jid, st)
            if not force and (jid in done_map or "ev" in st):
                continue
            need.append(r)
        if not need:
            return
        w = _host_mod().CharStatWorker(self, tok, need, role_tokens=role_tokens)
        w.got.connect(self._char_stat_ready)
        w.finished.connect(self._char_stat_finished)
        self._char_stat_worker = w
        w.start()

    def _char_stat_apply(self, jid, st):
        """把一份已算好的资历 / 奇遇刷到那张卡上（不联网、不写盘）"""
        c = self._char_card_for(str(jid or ""))
        st = st if isinstance(st, dict) else {}
        if c is None or c.role is None or not st:
            return
        if st.get("pts") is not None:
            c.set_seniority((st["pts"], st.get("done"), st.get("total")))
        evc = st.get("ev") or {}
        if evc:
            c.set_event_stat({k: (int(v), 0) for k, v in evc.items()
                              if v is not None})

    def _char_stat_ready(self, jid, info):
        """一个角色的资历 / 奇遇算完：写缓存 + 就地刷那一张卡"""
        jid = str(jid or "")
        info = dict(info or {})
        if not jid:
            return
        if not hasattr(self, "box_role_done"):
            self.box_role_done = {}
        stats = getattr(self, "box_role_stats", None)
        if not isinstance(stats, dict) or not stats:
            stats = dict(self.cfg.get("box_role_stats") or {})
        old = stats.get(jid) or {}
        ids = info.get("ids")
        if isinstance(ids, list) and ids:
            self.box_role_done[jid] = set(ids)
        ev = self._char_event_counts(jid) if (isinstance(ids, list) and ids) else {}
        # 没有成就库或本次拉取返回空时，保留旧资历与旧奇遇缓存，避免刷新把已有数字抹成「—」
        pts = info.get("pts")
        if pts is None and old.get("pts") is not None:
            pts = old["pts"]
        st = {"pts": pts, "done": info.get("done") or old.get("done"),
              "total": info.get("total") or old.get("total"),
              "at": int(time.time())}
        if ev:
            st["ev"] = {k: (int(v[0]) if isinstance(v, (tuple, list)) else int(v))
                        for k, v in ev.items()}
        elif old.get("ev"):
            st["ev"] = dict(old["ev"])
        else:
            # 确实从未有过奇遇记录时写空字典：标记「这一项算过了」，下次启动不再重复发请求
            st["ev"] = {}
        stats[jid] = st
        self.box_role_stats = stats
        self.cfg["box_role_stats"] = stats
        self._save_cfg()
        self._char_stat_apply(jid, st)
        if hasattr(self, "qiyu_grid"):
            try:
                self._qiyu_render()
            except Exception:
                pass

    def _char_stat_finished(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_char_stat_worker", None)
        _host_mod()._retire_slot(self, "_char_stat_worker", w)
        if getattr(self, "_char_stat_again", False):
            self._char_stat_again = False
            again_force = bool(getattr(self, "_char_stat_again_force", False))
            self._char_stat_again_force = False
            QTimer.singleShot(60, lambda f=again_force: self._char_stat_refresh(force=f))

    def _char_event_counts(self, jid, ev=None):
        """名片底部那行用的 (绝世, 普通) 已触发数

        有 JX3API 的 /event/records 就用它（准，含触发状态）；
        没令牌时退回「本机成就 id + qiyu_data.json 的 ach 字段」自己算，
        这样免费模式也能看到两个数字，而不是恒为「—」。
        """
        if ev:
            st = self._char_event_stat(ev)
            return {"lv2": st["lv2"], "lv1": st["lv1"]}
        done = set()
        for x in ((getattr(self, "box_role_done", {}) or {}).get(str(jid)) or []):
            try:
                done.add(int(x))
            except (TypeError, ValueError):
                pass
        if not done:
            cur = str((getattr(self, "box_role", None) or {}).get("jx3id") or "")
            if jid and str(jid) == cur:
                for x in (getattr(self, "box_done", set()) or ()):
                    try:
                        done.add(int(x))
                    except (TypeError, ValueError):
                        pass
        if not done:
            # 上次算好并落盘的结果（换号 / 重启 / 懒加载未进成就页时也能读到）
            stats = (getattr(self, "box_role_stats", None)
                     or self.cfg.get("box_role_stats") or {})
            evc = (stats.get(str(jid)) or {}).get("ev") or {}
            if evc:
                out = {}
                for key in ("lv2", "lv1"):
                    if evc.get(key) is not None:
                        out[key] = (int(evc[key]), 0)
                if out:
                    return out
            return {}
        rows = self._qiyu_load_data()
        out = {}
        for kind, key in (("perfect", "lv2"), ("normal", "lv1")):
            sub = [r for r in rows if r.get("kind") == kind]
            if not sub:
                continue
            out[key] = (sum(1 for r in sub
                            if r.get("ach") in done), len(sub))
        return out

    @staticmethod
    def _char_ident_merged(out):
        """身份接口没跑过（只登录魔盒 + 票据）时，用推栏官方那份补门派与体型

        不补这一步，兜底名片图会退到「按体型的 4 张简笔画」。
        """
        out = out if isinstance(out, dict) else {}
        ident = dict(out.get("identity") or {})
        off = out.get("official") or (out.get("status") or {}).get("official") or {}
        if not str(ident.get("forceName") or "").strip() and off.get("force"):
            ident["forceName"] = off["force"]
        if not str(ident.get("bodyName") or "").strip() and off.get("body"):
            ident["bodyName"] = off["body"]
        # 帮会同理：/role/detail 只收录「在世界频道发过言」的角色 —— 没收录的
        # 返回 404、收录了但档案里没帮会的返回 null。JX3API 的批量在线接口
        # （official.tong）覆盖面更广，所以帮会也交一份给它兜。
        if not str(ident.get("tongName") or "").strip() and str(off.get("tong") or "").strip():
            ident["tongName"] = off["tong"]
        return ident

    def _char_apply_card(self, c, out, from_cache=False):
        """把一份 JX3API 结果渲染到指定的那张名片卡"""
        card = out.get("card") or {}
        ident = self._char_ident_merged(out)
        errs = out.get("errors") or []
        state = self._char_fail_state(errs)
        c.set_profile(ident, card.get("showLike"), state=state)
        f = self._char_avatar_resolve(out.get("avatar_file"), c.jx3id)
        if f and os.path.isfile(f):
            c.set_avatar_file(f)
        else:
            d = self._char_default_avatar(c.role, ident)
            if d:
                c.set_avatar_file(d, fill=True)
            else:
                c.set_avatar_initial((c.role or {}).get("name") or c.jx3id)
        ev = out.get("event") or []
        # 若魔盒成就刚刷新过且时间比缓存的 JX3API event 更新，优先用最新魔盒成就算奇遇数，
        # 避免点刷新后被陈旧的 JX3API 缓存反覆盖。
        _ev_ts = float((out.get("at") or {}).get("event") or 0)
        _st_map = (getattr(self, "box_role_stats", None)
                   or self.cfg.get("box_role_stats") or {})
        _box_ts = float((_st_map.get(str(c.jx3id)) or {}).get("at") or 0)
        _use_ev = ev if (ev and _ev_ts >= _box_ts) else None
        # 卡片最底一行「绝世 X 普通 Y」：按较新的数据源展示（魔盒刷新后立刻用魔盒新数据）
        c.set_event_stat(self._char_event_counts(c.jx3id, _use_ev),
                         note="" if _use_ev else self._char_event_hint(state, errs))
        u = out.get("status") or {}
        c.set_card_status(u, state=("ok" if u.get("ok")
                             else ("error" if u.get("err") else "")))
        # 底部「名片 今天 · 奇遇 今天」那行已删除，这里只把履历挂到悬停上
        c.set_fresh(tip=self._char_history_tip(c.jx3id, out))

    def _char_status_refresh(self, force=False, only=None, paid=False):
        """按 20 分钟缓存补查：在线状态变化快，装备分 / JJC 分数一天也动不了几次

        2026-12-12：paid=True 只在用户手动点「全部刷新」/ 单卡 ↻ 时传。
        自动路径（进页面 / 启动 / 加角色 / 存票据）一律 False —— 推栏免费
        渠道照常补，但不再自动调用 JX3API /role/online/status 烧令牌额度。

        返回 (本次要查的角色数, 状态)，状态给调用方拼反馈用：
        demo / none / fresh（都在缓存期内）/ busy（上一轮还没跑完）/ start。
        """
        if getattr(self, "_char_demo", False):    # 截图演示不联网，免得覆盖演示数据
            return 0, "demo"
        roles = self._char_visible_roles()
        if only is not None:
            roles = [roles[only]] if 0 <= only < len(roles) else []
        if not roles:
            return 0, "none"
        now = time.time()
        plan = []
        for r in roles:
            jid = str(r.get("jx3id") or "")
            if not jid:
                continue
            prev = (self.char_card_cache.get(jid) or {}).get("status") or {}
            try:
                ts = float(prev.get("at") or 0)
            except (TypeError, ValueError):
                ts = 0.0
            # 老缓存里的门派没有「主人名」字段，无法校验是不是这个角色的
            # （空山新雨顶着丐帮那份就是这么留下来的）：进页面时静默重查一次。
            off = prev.get("official") or {}
            legacy = bool(off.get("force")) and not str(off.get("name") or "")
            # 「未找到该角色」这类失败缓存不能压 20 分钟：以前 roleId 为空才失败，
            # 现在代码能反推了，必须立刻重查一次，否则用户点刷新也还是旧错误。
            failed = bool(str(prev.get("err") or "").strip()) or prev.get("ok") is False
            # 「哪个空补哪个」：在线 / 装备分 / 帮会里有空着的，就别等 20 分钟
            # 的 TTL，点刷新就补一次；但同一个角色两次补空之间至少隔 10 分钟，
            # 免得连点几下反复花额度（批量接口一轮 1 次，全角色共用）。
            gap = (not str(off.get("tong") or "").strip()
                   or _host_mod()._as_int(prev.get("gear")) is None
                   or not isinstance(prev.get("online"), bool))
            gap_due = bool(gap and ts and now - ts > 10 * 60)
            if force or legacy or failed or gap_due or now - ts > _host_mod().CARD_STATUS_TTL:
                plan.append(r)
        if not plan:
            return 0, "fresh"
        w = getattr(self, "_char_status_worker", None)
        if w is not None:
            if force:
                # 正在刷的时候又点了「全部刷新」/ 保存了票据：这一轮结束后补跑一次，
                # 否则这次点击会被静默丢掉（保存票据后一直不刷新就是这么来的）
                self._char_status_again = True
                # 补刷沿用「付费与否」的上下文：手动点进来的补刷仍可付费，
                # 自动路径（存票据等）的补刷依旧不碰额度
                self._char_status_again_paid = bool(
                    getattr(self, "_char_status_again_paid", False)) or bool(paid)
            return 0, "busy"
        for r in plan:
            c = self._char_card_for(str(r.get("jx3id") or ""))
            if c is not None and c.role is not None:
                c.set_card_status({}, state="loading")
        # 上次查到的全局角色 ID（接口抖动时，直连还能接着用）
        gids, rids = {}, {}
        for r in roles:
            jid = str(r.get("jx3id") or "")
            ent = self.char_card_cache.get(jid) or {}
            prev = ent.get("status") or {}
            g = str(prev.get("global_role_id") or "")
            if jid and g:
                gids[jid] = g
            # JX3API 的数字 roleId / globalId：推栏 badge 靠它拿装分，
            # 不依赖 JJC 记录 —— 没打过 JJC 的角色也能查装分
            ident = ent.get("identity") or {}
            card = ent.get("card") or {}
            # 推栏 badge 的 game_role_id 必须是 JX3API 的数字 roleId（7~8 位，
            # 如孤鸿照影 12345678），不是魔盒的 18 位 globalId（288230376164057422）。
            # 18 位 ID 传给 badge 会返回空装分——曾导致孤鸿照影无装备分/资历。
            # 所以这里的顺序是 roleId 优先，globalId 只作最后兜底。
            rid = str(card.get("roleId") or ident.get("roleId")
                      or r.get("roleId") or "").strip()
            if not rid:
                rid = _host_mod().roleid_from_guid(jid)
            if jid and rid and rid.isdigit():
                rids[jid] = rid
        w = _host_mod().CharStatusWorker(self, plan, force=force,
                       token=str(self.cfg.get("jx3api_token") or "").strip(),
                       ticket=self._ticket(), gids=gids, rids=rids,
                       paid=bool(paid))
        w.one.connect(self._char_status_done)
        w.note.connect(self._char_ticket_note)
        w.status.connect(self._char_query_status)
        w.spent.connect(self._char_ticket_spent)
        w.finished.connect(self._char_status_batch_done)
        # 本轮每一步的状态累积到标题行的 tooltip，刷新开始时清空。
        # 额度标记也跟着重置：上一轮用尽不代表这一轮还用尽（可能已登录 / 换了票）。
        self._char_query_log = []
        self._card_quota_out = False
        self._char_status_worker = w
        self._char_status_count = len(plan)     # 完成后拼「已更新 N 个角色」用
        w.start()
        return len(plan), "start"

    def _char_status_done(self, jid, data):
        data = dict(data or {})
        partial = bool(data.pop("_partial", False))   # 快速帧：只上屏，不写缓存
        c = self._char_card_for(jid)
        rn = ""
        rsrv = ""
        if c is not None and c.role is not None:
            rsrv = str(c.role.get("server") or "")
            rn = _host_mod()._strip_role_server_suffix(str(c.role.get("name") or ""), rsrv)

        def _off_ok(off):
            """门派/体型必须是这个角色的。官方回的名字对不上就丢掉 ——
            「空山新雨顶着丐帮」就是整批返回被按顺序硬套造成的，宁可空着。"""
            if not isinstance(off, dict) or not off.get("force"):
                return False
            own = _host_mod()._strip_role_server_suffix(str(off.get("name") or ""), rsrv)
            return not (rn and own and own != rn)

        if not _off_ok(data.get("official")):
            data.pop("official", None)
        if not partial:
            out = self.char_card_cache.get(str(jid)) or {}
            # 本轮失败（切公共票、票过期、没收录）时别把上一轮已经拿到
            # 的门派 / 装分 / 资历擦掉 —— 擦掉就从门派纹章退回简笔画，用户会
            # 以为「点一下更差了」。静态快照留着比「—」有用，标 stale 即可。
            prev = (out.get("status") or {})
            if isinstance(prev, dict):
                for k in ("gear", "gear_src", "qualification",
                          "rank_txt", "level", "like",
                          # JJC 分数只由推栏一路提供：接口超时时
                          # 时 data 里没有它，不保留就会把上一轮查到的分数擦成「—」。
                          "jjc_score", "jjc", "jjc2", "wins", "total",
                          "jjc_src"):
                    if data.get(k) in (None, "", {}, []) and prev.get(k) not in (
                            None, "", {}, []):
                        data[k] = prev[k]
                        data["stale"] = True
                if "official" not in data and _off_ok(prev.get("official")):
                    data["official"] = prev["official"]
                    data["stale"] = True
            # 2026-12-11：status 必须自带时间戳。_char_status_refresh 读的是
            # status["at"]，以前从没写过 → ts 恒为 0 → 每次开软件都判成过期，
            # 触发 CharStatusWorker 里那次 JX3API /role/online/status（1 次额度）。
            data["at"] = time.time()
            out["status"] = data
            self.char_card_cache[str(jid)] = out
            self._char_cache_save()
        if c is not None and c.role is not None:
            st = "loading" if partial else ("ok" if data.get("ok") else "error")
            c.set_card_status(data, state=st)
            # 门派标签与整卡背景：首次铺卡 / 旧缓存纠正时，门派是这一帧才拿到的，
            # 不在这里补，卡上就一直停在「—」或者上一轮的旧门派。
            c.set_force((data.get("official") or {}).get("force"))
            # 帮会：这一帧的 official 可能来自批量在线接口（一批 1 次额度），
            # 它是 ① /role/detail 之外唯一带帮会的来源。而身份那条路有 7 天
            # 缓存压着、对未收录角色还直接 404 —— 不在这里补，用户就得按住
            # Ctrl 单卡强刷一次才看得到帮会。只补空缺，不覆盖已有值。
            _tg = str((data.get("official") or {}).get("tong") or "").strip()
            if _tg and not str(getattr(c, "_tong", "") or "").strip():
                c.set_tong(_tg)
            # 免费拿到的高清名片图 / 获赞数：只在有值时覆盖，
            # 没查到（无 JJC 角色）时保留原来的 api 真名片 / 门派图兜底。
            af = self._char_avatar_resolve(data.get("avatar_file"), jid)
            if af:
                c.set_avatar_file(af)
            else:
                # 没有真名片：这一步刚拿到门派 / 体型，得当场把兜底图从
                # 「按体型的简笔画」换成门派纹章。初次铺卡时缓存还空着，
                # 那时只能画简笔画，不在这里重算就一直停在简笔画上。
                cur = str(getattr(c, "_avatar_path", "") or "").replace("\\", "/")
                is_real = (os.path.basename(cur) == f"{jid}.png"
                           and "char_card" in cur)
                if not is_real:
                    ident = self._char_ident_merged(
                        {"official": data.get("official") or {}})
                    d = self._char_default_avatar(c.role, ident)
                    if d:
                        c.set_avatar_file(d, fill=True)
            if data.get("like") is not None:
                c.set_like(data.get("like"))

    def _char_status_batch_done(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_char_status_worker", None)
        _host_mod()._retire_slot(self, "_char_status_worker", w)
        n = int(getattr(self, "_char_status_count", 0) or 0)
        self._char_status_count = 0
        if getattr(self, "_char_status_again", False):
            self._char_status_again = False
            again_paid = bool(getattr(self, "_char_status_again_paid", False))
            self._char_status_again_paid = False
            self._char_live("正在补刷一轮（刚才点的刷新）…", hold=30)
            QTimer.singleShot(60, lambda: self._char_status_refresh(
                force=True, paid=again_paid))
            return
        if n:
            log = getattr(self, "_char_query_log", None) or []
            bad = [x for x in log if any(k in x for k in (
                "用完", "用尽", "失败", "未收录", "熔断", "额度", "不可用"))]
            lb = getattr(self, "char_card_title", None)
            if getattr(self, "_card_quota_out", False):
                # 额度用尽：把只读提示顶到标题行（hold 久一点，别一闪而过），
                # 详细原因仍留在悬停 tooltip 里。
                self._char_live(self._quota_hint_text(), hold=120)
                if lb is not None and log:
                    lb.setToolTip("\n".join(log[-30:]))
            else:
                tail = f" · {len(bad)} 项受限（悬停看详情）" if bad else ""
                self._char_live(f"已更新 · {n} 个角色的在线 / 装分 / 名片{tail}", hold=20)
                if lb is not None and log:
                    lb.setToolTip("\n".join(log[-30:]))
        self.char_api_state.clear()

    def _char_mode_text(self):
        """按「有没有魔盒登录态 / 有没有角色 / 有没有票」选一句提示

        票的来源看 `cfg["ticket_src"]`：own = 用户自己填的，default = 点了
        启动时自动更新（或点「更新默认ticket」）拉来的作者票，空 = 没填或已清空。
        """
        roles = self._char_visible_roles()
        tok = str(getattr(self, "box_token", "") or "")
        if not tok:
            try:
                tok = _host_mod().BoxApi.load_token()
            except Exception:
                tok = ""
            if tok:
                self.box_token = tok        # 存过登录态就别每次再读盘
        if not tok:
            return self.CHAR_MODE_NONE
        if not roles:
            w = getattr(self, "_char_worker", None)
            if w is not None and w.isRunning():
                return "正在读取魔盒角色…"      # 连接中，先别急着说「没绑定」
            return self.CHAR_MODE_NO_ROLE
        if not str(self.cfg.get("jx3api_ticket") or "").strip():
            return self.CHAR_MODE_NO_TICKET
        if str(self.cfg.get("ticket_src") or "") == "default":
            return self.CHAR_MODE_DEFAULT
        return self.CHAR_MODE_OWN

    def _char_on_state(self, src):
        """状态槽写入后调到这儿：谁最后写就显示谁（api 优先于 box 是不可能的，
        这里只认「最近一次写入的那个槽」，避免旧文本赖在上面）"""
        slot = getattr(self, "char_api_state" if src == "api" else "char_box_state", None)
        if slot is not None and slot.text().strip():
            self._char_live(slot.text())

    def _char_live(self, text=None, hold=6.0):
        """「角色信息」右边那行：先显示实时反馈，hold 秒后自己回到当前状态。

        不调用 `_char_fit_cards` —— 卡片高度一次都不动（用户明确要求别缩放卡片）。
        """
        if text is not None:
            t = str(text).strip()
            self._char_live_text = t
            self._char_live_until = (time.time() + hold) if t else 0.0
        self._char_paint_live()
        if getattr(self, "_char_live_text", ""):
            ms = int(max(0.0, getattr(self, "_char_live_until", 0.0)
                         - time.time()) * 1000) + 150
            QTimer.singleShot(ms, self._char_paint_live)

    def _char_paint_live(self):
        """把「反馈 or 状态」画到标题右边；文字长了只截断，绝不换行撑高。

        免费数据源额度用尽且没有临时反馈压着时，显示一句只读提示，告诉用户
        JJC 为什么是「—」、什么时候自己会好（登录通道已移除，没有可点的入口）。
        """
        lb = getattr(self, "char_card_title", None)
        if lb is None:
            return
        txt = getattr(self, "_char_live_text", "")
        if txt and time.time() < getattr(self, "_char_live_until", 0.0):
            lb.setText(txt)
        else:
            self._char_live_text = ""
            self._char_live_until = 0.0
            lb.setText(self._quota_hint_text() if getattr(self, "_card_quota_out", False)
                       else self._char_mode_text())
        lb.setVisible(True)

    def _char_sync_title(self, extra=""):
        """标题右边那句：extra 是刚发生的反馈，空着就显示当前状态"""
        if extra:
            self._char_live(extra)
        else:
            self._char_paint_live()

    def _char_refresh_clicked(self):
        """「全部刷新」：免费数据 + JX3API 令牌补身份细节；Ctrl = 全部重查

        2026-11-22 撤掉「免费刷新」按钮：这一下本来就把免费那套（推栏）
        一起刷了，单独留个按钮只是让用户去猜两者差在哪。
        """
        force = bool(QApplication.keyboardModifiers() & Qt.ControlModifier)
        self._refresh_local_money()
        self._char_card_refresh(force=force)
        # 在线 / 装备分 / JJC 走推栏官方免费渠道，跟着一起刷。
        # 只有这一个手动入口允许 JX3API 批量在线补真实在线 / 帮会（1 次额度）
        self._char_status_refresh(force=force, paid=True)
        # 资历 / 绝世·普通奇遇走魔盒成就（免费，不花 JX3API 额度）：
        # 点「全部刷新」每次都主动向魔盒重拉最新成就并刷新奇遇与资历。
        self._char_stat_refresh(force=True)

    def _char_load_cards(self):
        """页面刷新 / 角色变化时：缓存先上屏；只走免费渠道，不碰 JX3API 额度

        2026-12-08：原先这里会对「完全没缓存」的角色 auto 补查身份 / 名片，
        首次填 token 后一进页面就把额度花掉了。现在身份 / 名片一律等用户
        点「全部刷新」或单卡 ↻ 才查；在线 / 装分 / 资历仍是免费接口，照常补。
        """
        # 那三项是免票接口，进页面就按 20 分钟缓存自己补
        self._char_status_refresh()
        # 资历 / 奇遇数同样免费：有缓存直接用，没缓存才拉（只在换号 / 首次启动时）
        self._char_stat_refresh()
        # 有票但从没验证过：角色读出来后静默验一次（0.2 秒、不花额度），
        # 让标签后那个点一进页面就是准的绿 / 红，而不是一直灰着
        ok = self.cfg.get("char_ok") or {}
        if (self._ticket() and ok.get("ticket") is None
                and not getattr(self, "_ticket_auto_done", False)
                and not getattr(self, "_ticket_auto_pending", False)
                and not getattr(self, "_char_demo", False)
                and not self.no_save):
            self._ticket_auto_pending = True
            _tk = self._ticket()

            def _auto():
                # 角色还没读出来就先不发；等下次 _char_load_cards 再来
                self._ticket_auto_pending = False
                if self._char_ticket_probe(_tk, quiet=True):
                    self._ticket_auto_done = True

            QTimer.singleShot(1200, _auto)
        token = str(self.cfg.get("jx3api_token") or "").strip()
        if not token:
            # 没令牌也别把卡片标成「noapi 需令牌」：门派/区服来自魔盒、
            # 阵营帮会暂时空着、名片与在线走免票通道，都照常显示。
            for c in getattr(self, "char_slots", []) or []:
                if c.role is not None and c.jx3id not in self.char_card_cache:
                    c.set_profile({}, None, state="")   # 不显示「需令牌」提示
                    c.set_fresh("")
        self._char_sync_title()

    def _char_card_refresh(self, only=None, force=False, parts=None):
        """刷新名片（手动入口专用：点「全部刷新」/ 单卡 ↻ / 奇遇同步）

        2026-12-08：删掉 auto 分支 —— 那是「进页面自动补查」的口子，
        会在用户没点刷新时花掉 JX3API 额度。
        force=True → 三项全部重查（Ctrl + 点按钮 / 点单张卡）
        默认        → 只补过期分区：身份/名片 7 天、奇遇 24 小时
        parts=("event",) → 只查指定分区（奇遇页「同步触发时间」专用，省额度）
        """
        if isinstance(only, bool):        # 旧信号会把 checked 一起传进来
            only = None
        token = str(self.cfg.get("jx3api_token") or "").strip()
        relay = _host_mod().BoxApi.jx3_relay_enabled()
        if not (token or relay):
            self._char_sync_title(
                "身份细节与奇遇需 JX3API 令牌（免费查询通道暂不可用）；"
                "名片/在线/装分已走免费渠道")
            return
        roles = self._char_visible_roles()
        if only is not None:
            roles = [roles[only]] if 0 <= only < len(roles) else []
        plan = []
        for r in roles:
            jid = str(r.get("jx3id") or "")
            prev = self.char_card_cache.get(jid) or {}
            if parts is not None:
                item_parts = list(parts)   # 调用方指定（奇遇页只查 event）
            elif force:
                item_parts = ["identity", "card"]
            else:
                item_parts = self._char_due_parts(jid)
            if not token and "card" in item_parts:
                # 中转的名片接口要 VIP（免令牌用不了），没自带令牌时
                # 别去撞这个必然 403 的请求，只查中转能给的 identity / event
                item_parts = [p for p in item_parts if p != "card"]
            if item_parts:
                plan.append({"role": r, "parts": item_parts, "prev": prev})
        if not plan:
            # 别静默什么都不做：用户会以为「点了没反应 / 只刷了第一个」
            if only is not None:
                self.char_api_state.setText("这个角色的数据刚更新过（按住 Ctrl 单卡刷新可强制重查）")
            else:
                self.char_api_state.setText(
                    "所有角色的身份 / 名片都是最新的；按住 Ctrl 点「全部刷新」可强制重查")
            self._char_sync_title()
            return
        running = getattr(self, "_char_card_worker", None)
        if running is not None:
            # 上一轮还没跑完（含 finished 回调排队中）：把这次点击记下来，跑完立刻补做。
            # 以前这里直接 return，点「全部刷新」会整下被吃掉，
            # 表面看就是「只刷新了第一个」（那一轮只含 1 个角色）。
            self._char_card_again = (only, force)
            self.char_api_state.setText("上一轮还在刷新，等它结束就接着补查…")
            return
        for item in plan:
            c = self._char_card_for(str((item["role"] or {}).get("jx3id") or ""))
            if c is not None and "event" in item["parts"]:
                c.set_event_loading()
        cost = sum(len(x["parts"]) for x in plan)
        self.btn_char_card_refresh.setEnabled(False)
        self.char_api_state.setText(
            f"正在补查 {len(plan)} 个角色 · 约 {cost} 次调用…")
        self._char_sync_title()
        w = _host_mod().CharCardWorker(self, plan, token, force=force)
        w.done.connect(self._char_card_done)
        w.finished.connect(self._char_card_batch_done)
        self._char_card_worker = w
        w.start()

    def _char_card_done(self, jid, out):
        # CharCardWorker 只回 identity / card / event / history 这一组，
        # 不含在线/装分（这些是 CharStatusWorker 单独写进缓存的）。
        # 这里整条覆盖会把上一轮的在线/装分一起擦掉，卡片立刻变成
        # 「在线 —、装备分 —、JJC —」——填了令牌、点一次刷新就全没了；
        # 要等 CARD_STATUS_TTL（20 分钟）过期才会重查回来，看起来就像是
        # 「输入 API 之后在线和装备反而消失了」。
        key = str(jid)
        prev = self.char_card_cache.get(key) or {}
        if prev.get("status") and not out.get("status"):
            out["status"] = prev["status"]
        self.char_card_cache[key] = out
        self._char_cache_save()
        n = int(out.get("calls") or 0)
        if n:
            # 接口不返回余额，只能本机记账：实际发了几次就加几次
            self.cfg["char_api_calls"] = int(self.cfg.get("char_api_calls") or 0) + n
            self.cfg["char_api_calls_last"] = n
            self._save_cfg()
        c = self._char_card_for(jid)
        if c is not None:
            self._char_apply_card(c, out)

    def _char_card_batch_done(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_char_card_worker", None)
        _host_mod()._retire_slot(self, "_char_card_worker", w)
        self.btn_char_card_refresh.setEnabled(True)
        last = int(self.cfg.get("char_api_calls_last") or 0)
        total = int(self.cfg.get("char_api_calls") or 0)
        if last:
            # 刚花掉几次，剩余额度要跟着动
            self._api_quota_refresh(force=True)
            self._char_sync_title(
                f"已更新 · 本次 {last} 次 · 本机累计 {total} 次"
                f"（≈{total * 0.01:.2f} 元）")
        else:
            self._char_sync_title()
        if hasattr(self, "qiyu_grid"):
            self._qiyu_render()
        # 刷新途中点过「全部刷新」/ 某张卡的 ↻：这一轮结束后补做，
        # 否则那次点击就白点了（看起来像「只刷新了第一个」）
        pend = getattr(self, "_char_card_again", None)
        self._char_card_again = None
        if pend is not None:
            only, force = pend
            QTimer.singleShot(0, lambda: self._char_card_refresh(
                only=only, force=force))

    def _char_sync_state(self):
        """进页面时同步一下状态；本机有登录态就静默读一次角色

        「要不要静默连一次」只看魔盒那批角色（self.char_roles），不能看名片墙
        上的总数：手动添加的角色也算在墙里，之前用它判断，只要手动加过一个，
        条件就永远不成立 —— 关掉软件再打开，魔盒角色就再也不自动加载了。
        """
        if not hasattr(self, "char_chip_box"):
            return
        box_roles = list(getattr(self, "char_roles", None) or [])
        tok = getattr(self, "box_token", "") or _host_mod().BoxApi.load_token()
        if box_roles:
            self.char_chip_box.setText(
                f"已连接 · {len(box_roles)} 个角色" if tok
                else f"已保存 · {len(box_roles)} 个角色")
        elif tok:
            self.char_chip_box.setText("已保存登录态")
        else:
            self.char_chip_box.setText("未连接")
        self._char_sync_title()            # 标题后那句跟着状态走
        # 2026-12-13：进页面 / 启动只读本机缓存的额度，**不再自动请求 JX3API**
        # （/token/stats 虽实测不扣次数，但用户要求「不手动就不调 API」）。
        # 要更新数字请点令牌框后那个额度胶囊，或手动刷新后自动跟一次。
        self._api_quota_chip()
        if not box_roles and tok and not getattr(self, "_char_demo", False):
            w = getattr(self, "_char_worker", None)
            if w is None or not w.isRunning():
                QTimer.singleShot(90, lambda: self.char_connect_box(True))

    def _char_worker_done(self, w=None):
        if w is None:
            w = self.sender()
        if w is None:
            w = getattr(self, "_char_worker", None)
        _host_mod()._retire_slot(self, "_char_worker", w)
        self.btn_char_box.setEnabled(True)
        # 一个角色都没读出来：按钮改成「重试连接」，给一条明确的补救路径
        self.btn_char_box.setText("连接魔盒" if (self.char_roles or []) else "重试连接")

    def _char_on_token(self, tok):
        # 复用成就页的 token 变量：这边登录完，成就页切过去就能直接用
        self.box_token = tok
        self.char_box_state.setText("登录有效，正在读取角色…")

    def _char_on_roles(self, roles):
        """连接魔盒：把当前账号角色**合并**进已读列表，不再整批覆盖。

        用户会在一个程序里连多个魔盒账号；以前默认替换，第二个账号一连上来
        第一个账号的角色就没了。现在只有「退出登录」或「切换账号 → 清空后重连」
        会把 `_char_replace_roles` 置真，走整批替换；其它情况一律按 jx3id 去重
        合并，并把结果写回配置，重启后还在。
        """
        unhide = bool(getattr(self, "_char_unhide_on_add", False))
        self._char_unhide_on_add = False
        if unhide and roles:
            incoming_ids = {
                str(r.get("jx3id") or "").strip()
                for r in (roles or [])
                if isinstance(r, dict) and str(r.get("jx3id") or "").strip()
            }
            if incoming_ids:
                _hidden = self._char_hidden()
                if any(j in _hidden for j in incoming_ids):
                    for j in incoming_ids:
                        _hidden.pop(j, None)
                    self.cfg["char_hidden_roles"] = _hidden
                _bh_cur = set(str(x) for x in (getattr(self, "box_hide_roles", set()) or []))
                if any(j in _bh_cur for j in incoming_ids):
                    _bh_cur.difference_update(incoming_ids)
                    self.box_hide_roles = _bh_cur
                _bh_cfg = [str(x) for x in (self.cfg.get("box_hide_roles") or [])]
                if any(j in incoming_ids for j in _bh_cfg):
                    self.cfg["box_hide_roles"] = [j for j in _bh_cfg if j not in incoming_ids]
        hidden_box = {str(x) for x in (getattr(self, "box_hide_roles", set()) or [])}
        incoming = self._char_apply_prefs(
            [r for r in (roles or [])
             if str(r.get("jx3id") or "") not in hidden_box])
        # 每个角色记住自己所属魔盒账号的 token。只写「本次账号读到的角色」，
        # 旧账号的角色保留它们各自的 token —— 切换账号时只清当前 token，
        # 这张表不动，旧角色仍能用自己的 token 补资历 / 奇遇。
        cur_tok = str(getattr(self, "box_token", "") or "")
        if cur_tok:
            for r in incoming:
                jid = str(r.get("jx3id") or "")
                if jid:
                    _host_mod().BoxApi.save_role_token(jid, cur_tok)
        replace = bool(getattr(self, "_char_replace_roles", False))
        self._char_replace_roles = False
        if replace:
            merged = incoming
        else:
            by_id = {}
            order = []
            for r in list(getattr(self, "char_roles", None) or []) + incoming:
                jid = str(r.get("jx3id") or "")
                if not jid or jid in hidden_box:
                    continue
                if jid not in by_id:
                    order.append(jid)
                    by_id[jid] = dict(r)
                else:
                    # 同一角色重新连到时拿新数据刷新（门派/区服/roleId 等）
                    by_id[jid].update(r)
            merged = [by_id[j] for j in order]
        self.char_roles = self._char_apply_prefs(merged)
        self.cfg["char_box_roles"] = [dict(r) for r in self.char_roles]
        self._save_cfg()
        self.char_cur = None
        self._char_fill_roles()
        # 资历 / 奇遇数：只读魔盒成就，免费；换号后新角色没有缓存，这里补一次
        self._char_stat_refresh()
        if self.char_roles:
            self.char_chip_box.setText(f"已连接 · {len(self.char_roles)} 个角色")
            self.char_box_state.setText("")
        else:
            self.char_chip_box.setText("已连接 · 无绑定角色")
            # 具体该去哪绑，由标题后那句说，这里不再重复一行
            self.char_box_state.setText("")
        self._char_sync_title()

    def _char_on_fail(self, msg):
        self._char_unhide_on_add = False
        self.char_box_state.setText(str(msg))
        if not (getattr(self, "char_roles", None) or []):
            self.char_chip_box.setText("未连接")
        self._char_sync_title()

    def _char_ticket_probe(self, tk, quiet=False):
        """用本机角色真查一次官方接口；查不到角色时直接收尾，别让文案一直挂着

        返回 True = 已经真发出验证请求（结果会通过 ok/bad 回来）；
        False = 还没角色 / 已有一次在跑，调用方可以稍后再试。
        """
        pairs, fallback = [], []
        for r in self._char_visible_roles():
            # pvp_stranger_role 只认 gameGlobalRoleId（SK01-…）；传数字 roleId
            # 或 18 位 GUID 都会「成功但返回全空记录」，被误判成 ticket 失效。
            # 有 SK01 的排前面优先验证，没的留作兜底（万一哪天接口放宽）。
            gid = str(r.get("global_id") or "").strip()
            jid = str(r.get("jx3id") or "").strip()
            srv = _host_mod().BoxApi.jx3api_server_hint(str(r.get("server") or ""))
            if gid:
                pairs.append((gid, srv))
            elif jid:
                fallback.append((jid, srv))
        pairs.extend(fallback)
        if not pairs:
            if not quiet:
                self.char_api_state.setText(
                    "ticket 已保存（还没读到角色，连上魔盒后会自动验证）")
            return False
        w = getattr(self, "_ticket_probe", None)
        if w is not None:
            return False
        w = _host_mod().TicketProbe(self, tk, pairs[:3])    # 最多试 3 个，够判断票死没死
        w.ok.connect(self._char_ticket_ok)
        w.bad.connect(self._char_ticket_bad)
        w.finished.connect(self._ticket_probe_done)
        self._ticket_probe = w
        w.start()
        return True

    def _char_ticket_ok(self, txt):
        self._char_dot_set("ticket", True)
        self.char_api_state.setText(f"ticket 可用 · {txt}")

    def _char_ticket_bad(self, msg):
        m = str(msg or "验证失败")
        self._char_dot_set("ticket", False)
        if "ticket" in m.lower() or "票据" in m:
            # 报错本身已经带了「推栏 ticket 无效或已过期…」，别再加前缀凑成
            # 「ticket 失效：推栏 ticket 无效…」这种重复读法
            body = m.replace("推栏 ticket ", "").replace("推栏票据", "")
            self.char_api_state.setText(
                f"ticket 失效 · {body}（重新取一份，点「?」看取法）")
        else:
            self.char_api_state.setText(f"ticket 没验证成功：{m}")

    def _char_query_status(self, msg):
        """查询过程中每一步的状态写到「角色信息」标题行。

        一行放不下全部：标题行实时显示最新一条，本轮所有状态留在悬停
        tooltip 里。以前额度耗尽只写进缓存，界面上只看到 JJC「—」，
        用户根本不知道原因；现在明确显示「今日免登录次数已用完」。
        """
        msg = str(msg or "").strip()
        if not msg:
            return
        log = getattr(self, "_char_query_log", None)
        if log is None:
            log = []
            self._char_query_log = log
        log.append(msg)
        # 一旦看到额度用尽，记下状态：临时反馈滚过去后标题行就固定显示
        # 只读提示，别让用户对着 JJC「—」猜原因（登录通道已移除）。
        if any(k in msg for k in ("查询次数已用完", "免登录查询", "每日上限",
                                  "请登录后继续查询", "次数已用完", "quota")):
            self._card_quota_out = True
        self._char_live(f"查询中（{len(log)} 条）· {msg}", hold=12)
        lb = getattr(self, "char_card_title", None)
        if lb is not None:
            lb.setToolTip("\n".join(log[-30:]))

    def _char_ticket_note(self, msg):
        """票据失效 / 官方接口报错：说清楚，别让卡片默默回到「离线」"""
        msg = str(msg or "").strip()
        if not msg:
            return
        self.char_api_state.setText(msg)
        self._char_live(msg, hold=15)   # 失败原因别一闪而过
        if "ticket" in msg.lower() or "票据" in msg:
            chip = getattr(self, "chip_ticket", None)
            if chip is not None:
                chip.setText("已失效")
                chip.setToolTip(msg)

    def _char_ticket_spent(self, n):
        """官方在线是 1 次额度：照令牌那套本机记账"""
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            return
        if n <= 0:
            return
        self.cfg["char_api_calls"] = int(self.cfg.get("char_api_calls") or 0) + n
        self._save_cfg()
        # 刚花掉 1 次，胶囊上的剩余次数要跟着动（查额度本身不计次）
        self._api_quota_refresh(force=True)

    def _char_dot_update(self):
        """按本机记录刷新两个点；没填的一律灰（不能红，红会被当成失效）"""
        st = self.cfg.get("char_ok") or {}
        pairs = (
            (getattr(self, "dot_api", None), "api",
             bool(str(self.cfg.get("jx3api_token") or "").strip())),
            (getattr(self, "dot_ticket", None), "ticket", bool(self._ticket())),
        )
        for dot, key, has in pairs:
            if dot is None:
                continue
            # 水墨稿第 2 行（令牌）没有状态点，这里保持隐藏，只留取值逻辑
            if _host_mod().INK_UI["on"] and key == "api":
                continue
            v = st.get(key) if has else None
            on = "ok" if v == 1 else ("bad" if v == 0 else "none")
            if dot.property("on") != on:
                dot.setProperty("on", on)
                dot.style().unpolish(dot)
                dot.style().polish(dot)

    def _char_dot_set(self, key, ok):
        """记一次验证结果（None = 清成未知）并刷新显示"""
        st = dict(self.cfg.get("char_ok") or {})
        if ok is None:
            st.pop(key, None)
        else:
            st[key] = 1 if ok else 0
        self.cfg["char_ok"] = st
        self._save_cfg()
        self._char_dot_update()

    def _char_toggle_token_eye(self):
        """明文 ↔ 遮挡切换，切完把光标放到末尾，省得再拖一次"""
        ed = self.ed_jx3_token
        show = ed.echoMode() == QLineEdit.Password
        ed.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)
        # QSS 用 [echoPwd="1"] 控制遮挡态字号。**不能**叫 echoMode ——
        # 那是 QLineEdit 自己的 Q_PROPERTY，setProperty 会直接转调 setEchoMode，
        # 把 Normal(0) 覆盖成 NoEcho(1)，输入框就变成什么都不显示。
        ed.setProperty("echoPwd", 1 if not show else 0)
        ed.style().unpolish(ed)
        ed.style().polish(ed)
        self.btn_char_eye.setToolTip("切换为遮挡显示" if show else "切换为明文显示")
        self.btn_char_eye.setText("隐藏" if show else "显示")
        ed.setFocus()
        ed.end(False)
