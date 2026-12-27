# -*- coding: utf-8 -*-
"""宠物大全页面 Mixin 与专属弹窗（拆分自 jx3_keymover.py）。"""
from pathlib import Path
import functools
import json
import os
import sys
import threading
import time
import urllib.error
import zipfile

from PySide6.QtCore import QPoint
from PySide6.QtCore import QRect
from PySide6.QtCore import QSize
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtCore import Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QFont
from PySide6.QtGui import QIcon
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QAbstractItemView
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QDialog
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QLineEdit
from PySide6.QtWidgets import QListView
from PySide6.QtWidgets import QMessageBox
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QScrollArea
from PySide6.QtWidgets import QVBoxLayout
from PySide6.QtWidgets import QWidget

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于动态读取主题/公共控件与工具函数。"""
    global _HOST
    _HOST = mod


def _host_mod():
    return _HOST


class PetDetailDialog(QDialog):
    """宠物详情弹窗：仿推栏宠物页（图2）—— 立绘 + 种类/途径/来源/分数/星级 +
    描述 + 获得线索 + 所属羁绊及成员；右上关闭，右下魔盒详情链接，
    另加「标记已拥有 / 取消标记」按角色保存。点击弹窗外自动关闭。
    """

    ownershipChanged = Signal(int, bool)   # (pet_id, owned)
    switchPet = Signal(object)             # 点击羁绊成员切换查看该宠物

    def __init__(self, pet, owned=False, manual=False, owned_set=None, parent=None):
        super().__init__(parent)
        self.pet = pet or {}
        self._owned = bool(owned)
        self._manual = bool(manual)
        self._owned_set = set(owned_set or ())
        self.setWindowFlags(Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._drag = None
        self._portrait_worker = None
        self._btn_close = None
        self._cleaned = False
        self._build_ui()

    def _pal(self):
        return _host_mod()._qss_pal(_host_mod().CUR_SKIN["key"])

    def _fg(self):
        return str(self._pal().get("C_TEXT") or "#EDE8DD")

    def _sub(self):
        return str(self._pal().get("C_SUB") or "#8A8F98")

    def _build_ui(self):
        wrap = QVBoxLayout(self)
        wrap.setContentsMargins(12, 12, 12, 12)
        self.card = _host_mod().GlassCard(self, 16, _host_mod().C_GOLD, solid=True)
        wrap.addWidget(self.card)
        v = QVBoxLayout(self.card)
        v.setContentsMargins(18, 14, 18, 16)
        v.setSpacing(10)
        d = self.pet
        light = _host_mod().is_light_skin(_host_mod().skin_of(_host_mod().CUR_SKIN["key"]))

        # ── 标题行 ──
        head = QHBoxLayout()
        title = QLabel(str(d.get("name") or "宠物"))
        title.setObjectName("setCardTitle")
        f = QFont(title.font()); f.setPixelSize(19); f.setBold(True); title.setFont(f)
        head.addWidget(title)
        q = int(d.get("quality") or 1)
        qc = (_host_mod().pet_tool.QUALITY_COLORS if _host_mod().pet_tool else {}).get(q, "#A8B0BC")
        tag = QLabel("★%d" % int(d.get("star") or 0))
        tag.setStyleSheet("color:%s;font-weight:700;font-size:13px;" % qc)
        head.addWidget(tag)
        head.addStretch(1)
        close = _host_mod()._DialogCloseButton("关闭", self)
        close.setToolTip("关闭")
        close.clicked.connect(self.close)
        self._btn_close = close
        head.addWidget(close)
        v.addLayout(head)

        # ── 主体：左立绘 + 右信息 ──
        body = QHBoxLayout()
        body.setSpacing(14)
        portrait = QLabel()
        portrait.setObjectName("petPortrait")
        portrait.setFixedSize(172, 220)
        portrait.setAlignment(Qt.AlignCenter)
        portrait.setStyleSheet(
            "QLabel#petPortrait{border:2px solid %s;border-radius:10px;background:%s;padding:0;}" % (
                qc, _host_mod().QiyuDetailDialog._qss("#1E2428", "#EFE9DC")))
        icon_path = _host_mod().pet_tool.pet_icon_path(d.get("icon")) if _host_mod().pet_tool else ""
        if icon_path:
            pm = QPixmap(icon_path)
            if not pm.isNull():
                portrait.setPixmap(_host_mod()._round_pixmap(pm, 168, 216, 8))
        body.addWidget(portrait)
        self._portrait = portrait
        bg = str(d.get("bg") or "")
        if bg:
            self._start_portrait(bg)

        # 右信息
        info = QVBoxLayout()
        info.setSpacing(6)
        src_names = "、".join(d.get("src_names") or []) or "—"
        adv_name = str(d.get("adv") or "").strip()
        origin_txt = f"奇遇《{adv_name}》" if adv_name else ("世界" if src_names != "—" else "—")
        star_n = max(0, min(6, int(d.get("star") or 0)))
        rows = [
            ("种　类", str(d.get("cls_name") or "—"), self._fg()),
            ("获得途径", src_names, self._fg()),
            ("来　源", origin_txt, self._fg()),
            ("宠物分数", str(d.get("score") or 0), self._fg()),
            ("星　级", ("★" * star_n) or "—", "#E5A823"),
        ]
        for k, val, vcol in rows:
            row = QHBoxLayout(); row.setSpacing(6)
            kl = QLabel(k + ":")
            kl.setStyleSheet("color:%s;font-size:12px;" % self._sub())
            kl.setFixedWidth(64)
            vl = QLabel(val)
            vl.setStyleSheet("color:%s;font-size:12.5px;font-weight:600;" % vcol)
            vl.setWordWrap(True)
            row.addWidget(kl); row.addWidget(vl, 1)
            info.addLayout(row)
        # 描述
        desc_txt = str(d.get("desc") or "").strip()
        if desc_txt:
            desc = QLabel(desc_txt)
            desc.setWordWrap(True)
            desc.setStyleSheet("color:%s;font-size:11.5px;margin-top:4px;" % self._sub())
            info.addWidget(desc)
        info.addStretch(1)
        body.addLayout(info, 1)
        v.addLayout(body)

        # ── 获得线索 ──
        clue = str(d.get("clue") or "").strip()
        if clue:
            lb = QLabel(clue)
            lb.setWordWrap(True)
            clue_bg = "rgba(184,134,47,0.11)" if light else "rgba(201,162,39,0.12)"
            clue_fg = "#8B6214" if light else "#E0C36A"
            lb.setStyleSheet(
                f"color:{clue_fg};font-size:12px;background:{clue_bg};"
                "border-radius:6px;padding:6px 9px;")
            v.addWidget(lb)

        # ── 羁绊及成员（仿推栏宠物页：图标 + 下方名称 + 已激活状态）──
        medal_ids = d.get("medals") or []
        if _host_mod().pet_tool and medal_ids:
            mb = QLabel("羁绊")
            mb.setObjectName("setCardTitle")
            mf = QFont(mb.font()); mf.setPixelSize(13); mf.setBold(True); mb.setFont(mf)
            v.addWidget(mb)

            pdata = _host_mod().pet_tool.load_data()
            medal_map = pdata.get("medal_by_id") or {}
            pet_map = pdata.get("pet_by_id") or {}
            bond_host = QWidget()
            bond_v = QVBoxLayout(bond_host)
            bond_v.setContentsMargins(0, 0, 4, 0)
            bond_v.setSpacing(8)
            shown_bonds = 0
            for mid in medal_ids:
                m = medal_map.get(int(mid))
                if not m:
                    continue
                shown_bonds += 1
                pids = [int(x) for x in (m.get("pets") or ())]
                all_got = bool(pids) and all(pid in self._owned_set for pid in pids)
                tier_nm = (_host_mod().pet_tool.MEDAL_TIER_NAMES or {}).get(int(m.get("type") or 0), "羁绊")
                mscore = int(m.get("score") or 0)

                mhdr = QHBoxLayout(); mhdr.setSpacing(6)
                mn = QLabel("◆ %s" % str(m.get("name") or ""))
                mn.setStyleSheet("color:%s;font-size:12px;font-weight:700;" % ("#B07D1E" if light else "#E0C36A"))
                mhdr.addWidget(mn)
                tag_txt = f"{tier_nm} · +{mscore}分" + (" · 已激活 ✓" if all_got else "")
                mtag = QLabel(tag_txt)
                mtag.setStyleSheet("color:%s;font-size:11px;font-weight:%s;" % (
                    "#2E8B57" if all_got else self._sub(), "700" if all_got else "400"))
                mhdr.addWidget(mtag)
                mhdr.addStretch(1)
                bond_v.addLayout(mhdr)

                mrow = QHBoxLayout(); mrow.setSpacing(8)
                for pid in pids:
                    pp = pet_map.get(pid) or {}
                    p_got = pid in self._owned_set
                    tile = QWidget()
                    tile.setFixedSize(54, 58)
                    tile.setToolTip(f"{pp.get('name') or pid}（{'已拥有' if p_got else '未拥有'} · 点击查看）")
                    tv = QVBoxLayout(tile); tv.setContentsMargins(0, 2, 0, 2); tv.setSpacing(3)
                    mini = QPushButton()
                    mini.setFlat(True)
                    mini.setCursor(Qt.PointingHandCursor)
                    mini.setFixedSize(36, 36)
                    pq = int(pp.get("quality") or 1)
                    pqc = (_host_mod().pet_tool.QUALITY_COLORS if _host_mod().pet_tool else {}).get(pq, "#A8B0BC") if p_got else ("#A6ACB5" if light else "#5A6270")
                    mini.setStyleSheet(
                        f"QPushButton{{border:1.5px solid {pqc};border-radius:7px;"
                        f"background:{(_host_mod().QiyuDetailDialog._qss('#16161A', '#EFE9DC') if p_got else 'transparent')};padding:0;min-height:0;min-width:0;}}"
                        f"QPushButton:hover{{border-color:#C9A227;}}")
                    mpm = _host_mod()._pet_icon_pm(pp.get("icon"), 33, p_got, radius=5)
                    if mpm is not None:
                        mini.setIcon(QIcon(mpm))
                        mini.setIconSize(QSize(33, 33))
                    if pp and pid != int(d.get("id") or 0):
                        mini.clicked.connect(lambda _chk=False, target=pp: self._on_switch_pet(target))
                    tv.addWidget(mini, 0, Qt.AlignHCenter)
                    nl = QLabel(str(pp.get("name") or pid))
                    nl.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
                    nl.setFixedHeight(15)
                    nl.setStyleSheet("color:%s;font-size:10.5px;background:transparent;" % (self._fg() if p_got else self._sub()))
                    tv.addWidget(nl)
                    mrow.addWidget(tile)
                mrow.addStretch(1)
                bond_v.addLayout(mrow)

            if shown_bonds > 2:
                bscroll = QScrollArea()
                bscroll.setWidgetResizable(True)
                bscroll.setFrameShape(QFrame.NoFrame)
                bscroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
                bscroll.setWidget(bond_host)
                bscroll.setMaximumHeight(176)
                v.addWidget(bscroll)
            else:
                v.addWidget(bond_host)

        # ── 底部：手动拥有 + 魔盒链接 ──
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self._own_btn = QPushButton()
        self._own_btn.setObjectName("petOwnBtn")
        self._own_btn.setCursor(Qt.PointingHandCursor)
        self._own_btn.clicked.connect(self._toggle_owned)
        self._refresh_own_btn()
        foot.addWidget(self._own_btn)
        foot.addStretch(1)
        link = QPushButton("在魔盒查看详情")
        link.setObjectName("petBoxLink")
        link.setCursor(Qt.PointingHandCursor)
        link.clicked.connect(self._open_box)
        foot.addWidget(link)
        v.addLayout(foot)

        own_bg = "rgba(184,134,47,0.12)" if light else "rgba(201,162,39,0.16)"
        own_hov = "rgba(184,134,47,0.22)" if light else "rgba(201,162,39,0.28)"
        self.setStyleSheet(
            f"QPushButton#petOwnBtn{{padding:6px 14px;border-radius:8px;color:{self._fg()};"
            f"background:{own_bg};font-size:12px;font-weight:700;border:1px solid {_host_mod().C_GOLD};}}"
            f"QPushButton#petOwnBtn:hover{{background:{own_hov};}}"
            f"QPushButton#petBoxLink{{padding:6px 14px;border-radius:8px;"
            f"font-size:12px;font-weight:600;"
            f"background:{_host_mod().QiyuDetailDialog._qss('#2B6CB0', _host_mod().C_GOLD)};"
            f"color:#FFFFFF;border:none;}}"
            f"QPushButton#petBoxLink:hover{{"
            f"background:{_host_mod().QiyuDetailDialog._qss('#3182CE', '#A4813B')};}}")
        self.setFixedWidth(548)
        self.adjustSize()

    def _on_switch_pet(self, target_pet):
        self.close()
        self.switchPet.emit(target_pet)

    def _refresh_own_btn(self):
        if self._owned:
            txt = "✓ 已拥有" + ("（手动）" if self._manual else "（成就）")
            self._own_btn.setText(txt)
        else:
            self._own_btn.setText("＋ 标记已拥有")

    def _toggle_owned(self):
        self._owned = not self._owned
        self._manual = self._owned
        pid = int(self.pet.get("id") or 0)
        if self._owned:
            self._owned_set.add(pid)
        else:
            self._owned_set.discard(pid)
        self._refresh_own_btn()
        self.ownershipChanged.emit(pid, self._owned)

    def _open_box(self):
        pid = int(self.pet.get("id") or 0)
        url = f"https://www.jx3box.com/pet/{pid}" if pid > 0 else "https://www.jx3box.com/pet/"
        QDesktopServices.openUrl(QUrl(url))

    def _start_portrait(self, bg):
        """异步拉官方立绘卡图，回调在主线程替换 QLabel（统一走模块级 QThread）。"""
        pt = _host_mod().pet_tool.portrait_cache_path(bg)
        if pt and pt.is_file() and pt.stat().st_size > 200:
            self._apply_portrait(str(pt))
            return
        try:
            w = _host_mod()._PetPortraitWorker(bg)
            self._portrait_worker = w
            w.got.connect(self._apply_portrait, Qt.QueuedConnection)
            w.finished.connect(functools.partial(_host_mod()._retire_slot, self, "_portrait_worker", w))
            w.start()
        except Exception:
            pass

    def _apply_portrait(self, path):
        if not _host_mod()._qt_alive(self) or not _host_mod()._qt_alive(getattr(self, "_portrait", None)):
            return
        if not path or not os.path.isfile(path):
            return
        pm = QPixmap(path)
        if pm.isNull():
            return
        pm = _host_mod()._round_pixmap(pm, 168, 216, 8)
        if pm is not None:
            self._portrait.setPixmap(pm)

    def _cleanup(self):
        if self._cleaned:
            return
        self._cleaned = True
        w = getattr(self, "_portrait_worker", None)
        if w is not None:
            try:
                w.requestInterruption()
            except Exception:
                pass
            try:
                w.got.disconnect(self._apply_portrait)
            except Exception:
                pass
            _host_mod()._retire_slot(self, "_portrait_worker", w)
        bc = getattr(self, "_btn_close", None)
        if bc is not None and _host_mod()._qt_alive(bc):
            try:
                bc.clicked.disconnect()
            except Exception:
                pass

    def hideEvent(self, e):
        self._cleanup()
        super().hideEvent(e)

    def closeEvent(self, e):
        self._cleanup()
        super().closeEvent(e)

    def reject(self):
        self._cleanup()
        super().reject()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)



class PetPageMixin:
    """MainWindow PetPageMixin 方法集合。"""

    def _pet_role_key(self):
        """当前宠物页选中的角色 jx3id（空串=未绑定）。"""
        return str(getattr(self, "pet_role_key", "") or "")

    def _pet_manual_map(self):
        """进程内缓存手动拥有表，避免每次筛选都重读磁盘。"""
        if not _host_mod().pet_tool:
            return {}
        mp = getattr(self, "pet_manual_all", None)
        if mp is None:
            mp = _host_mod().pet_tool.load_manual_all()
            self.pet_manual_all = mp
        return mp

    def _pet_pick_role(self, key):
        """用户在宠物页下拉切换角色：更新选中角色、按需后台同步成就并刷新。"""
        k = str(key or "")
        if not k:
            return
        self.pet_role_key = k
        if not getattr(self, "no_save", False):
            self.cfg["pet_role_key"] = k
            try:
                self._save_cfg()
            except Exception:
                pass
        self._pet_ensure_done()
        self._pet_refresh()

    def _pet_sync_roles(self, refresh=True):
        """同步主页角色列表到宠物页角色下拉。"""
        sel = getattr(self, "pet_sel_role", None)
        if sel is None:
            return
        roles = self._char_visible_roles() or []
        items = []
        for r in roles:
            jid = str(r.get("jx3id") or "").strip()
            if not jid:
                continue
            nm = _host_mod()._strip_role_server_suffix(r.get("name") or jid or "未命名角色")
            srv = str(r.get("server") or "")
            items.append((jid, f"{nm} · {srv}" if srv else nm, None))
        if not items:
            items = [("__none__", "未绑定角色", None)]
        keys = [k for k, _, _ in items]
        keep = str(getattr(self, "pet_role_key", "") or self.cfg.get("pet_role_key") or "")
        cur = keep if keep in keys else keys[0]
        changed = (cur != getattr(self, "pet_role_key", ""))
        sel.set_items(items, cur)
        sel.update()
        self.pet_role_key = cur
        if refresh and changed:
            self._pet_ensure_done()
            self._pet_refresh()

    def _pet_done_ids(self):
        """取当前角色已完成成就 id 集合；没同步过返回 None（区别于空集合）。"""
        jid = self._pet_role_key()
        if not jid or jid == "__none__":
            return None
        s = (getattr(self, "box_role_done", {}) or {}).get(jid)
        if s is None:
            return None
        try:
            return {int(x) for x in s}
        except Exception:
            return set()

    def _pet_role_context(self):
        """取当前选中角色的 (门派名, 本地茗伊真实宠物分数)。"""
        jid = self._pet_role_key()
        if not jid or jid == "__none__":
            return "", 0
        role = None
        for r in (self._char_visible_roles() or []):
            if str(r.get("jx3id") or "").strip() == jid:
                role = r
                break
        school = ""
        if role is not None:
            try:
                school = self._char_force_name(role) or ""
            except Exception:
                school = ""
        # 本地茗伊 role_stat.jx3dat 直接读取真实 pet_score（与游戏内宠物秘鉴 100% 一致）
        my_score = 0
        my_force = 0
        if _host_mod().mingyi_money:
            _mroot = self._money_root() if hasattr(self, "_money_root") else ""
            if not _mroot:
                _mroot = str(getattr(self, "userdata", "") or "").strip()
            cache = getattr(self, "_pet_mingyi_cache", None)
            cache_root = getattr(self, "_pet_mingyi_root", None)
            # 绝不永久缓存空结果：启动期定位/预热未完成时可能暂时为空，
            # 后续切页或客户端路径定位完成后自动重读。
            if not cache or cache_root != _mroot:
                try:
                    cache = (_host_mod().mingyi_money.load_role_money(root=_mroot)
                             or _host_mod().mingyi_money.load_role_stat_direct(_mroot)
                             or _host_mod().mingyi_money.load_warmed_cache(_mroot)
                             or {})
                except Exception:
                    cache = {}
                if cache:
                    self._pet_mingyi_cache = cache
                    self._pet_mingyi_root = _mroot
            row = cache.get(jid) if isinstance(cache, dict) else None
            if row is None and role is not None and isinstance(cache, dict):
                rnm = _host_mod()._strip_role_server_suffix(role.get("name") or "")
                rsrv = str(role.get("server") or "").strip()
                for v in cache.values():
                    if not isinstance(v, dict):
                        continue
                    if _host_mod()._strip_role_server_suffix(v.get("name") or "") == rnm and (
                        not rsrv or rsrv in str(v.get("server") or "")
                    ):
                        row = v
                        break
            # 兜底：若全局汇总没含该角色，直接尝试读单角色目录 <jid>@zhcn_hd/userdata/role_statistics/role_stat.jx3dat
            if row is None and jid.isdigit():
                try:
                    croot = _host_mod().mingyi_money.find_client_root(_mroot)
                    if croot:
                        for tag in ("@zhcn_hd", "@zhcn_exp"):
                            sp = os.path.join(croot, "interface", "my#data",
                                              jid + tag, "userdata",
                                              "role_statistics", "role_stat.jx3dat")
                            if os.path.isfile(sp):
                                txt = _host_mod().mingyi_money.decrypt_role_stat(sp).decode("gbk", "replace")
                                obj = _host_mod().mingyi_money.parse_lua_plain(txt)
                                if isinstance(obj, dict) and obj.get("pet_score") is not None:
                                    row = obj
                                    break
                except Exception:
                    pass
            if isinstance(row, dict):
                try:
                    my_score = int(row.get("pet_score") or 0)
                except Exception:
                    my_score = 0
                try:
                    my_force = int(row.get("force") or 0)
                except Exception:
                    my_force = 0
        if not school and my_force and _host_mod().pet_tool:
            school = _host_mod().pet_tool.norm_school(my_force)
        return school, my_score

    def _pet_ownership(self):
        """返回 (owned:set, ach_owned:set, manual_add:set, no_data:bool)。"""
        if not _host_mod().pet_tool:
            return set(), set(), set(), True
        done = self._pet_done_ids()
        manual_all = self._pet_manual_map()
        entry = manual_all.get(self._pet_role_key()) or {}
        if done is None:
            # 没同步成就：不反推，只认手动 add
            try:
                add = {int(x) for x in (entry.get("add") or ())}
            except Exception:
                add = set()
            return add, set(), add, True
        school, _ = self._pet_role_context()
        owned, ach, add = _host_mod().pet_tool.compute_ownership(done, entry, role_school=school)
        return owned, ach, add, False

    def _build_page_pet(self):
        pg = QWidget()
        v = QVBoxLayout(pg)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(8)
        if not _host_mod().pet_tool:
            lb = QLabel("宠物数据模块不可用（pet_tool.py 缺失）")
            lb.setObjectName("hint"); v.addWidget(lb)
            return pg

        d = _host_mod().pet_tool.load_data()
        # ── 顶部工具条：角色 / 拥有筛选 / 种类 / 途径 / 搜索（统一 30px 对齐）──
        tb = QHBoxLayout(); tb.setSpacing(6)
        self.pet_sel_role = _host_mod().SelectBox([], width=160, parent=self)
        self.pet_sel_role.setObjectName("pdRoleBox")
        self.pet_sel_role.setFixedSize(160, 30)
        self.pet_sel_role.setProperty("lockH", 30)
        self.pet_sel_role.changed.connect(self._pet_pick_role)
        tb.addWidget(self.pet_sel_role)

        self.pet_sel_own = _host_mod().SelectBox(
            [("all", "全部", None), ("owned", "已拥有", None), ("unowned", "未拥有", None)],
            value="owned", width=88, parent=self)
        self.pet_sel_own.setObjectName("pdRoleBox")
        self.pet_sel_own.setFixedSize(88, 30)
        self.pet_sel_own.setProperty("lockH", 30)
        self.pet_sel_own.changed.connect(lambda _k: self._pet_refresh())
        tb.addWidget(self.pet_sel_own)

        cls_items = [("all", "所有种类", None)]
        for cid, cname in (d.get("classes") or []):
            cls_items.append((str(cid), str(cname), None))
        self.pet_sel_cls = _host_mod().SelectBox(cls_items, value="all", width=96, parent=self)
        self.pet_sel_cls.setObjectName("pdRoleBox")
        self.pet_sel_cls.setFixedSize(96, 30)
        self.pet_sel_cls.setProperty("lockH", 30)
        self.pet_sel_cls.changed.connect(lambda _k: self._pet_refresh())
        tb.addWidget(self.pet_sel_cls)

        src_items = [("all", "所有途径", None)]
        for sid, sname in (d.get("sources") or []):
            src_items.append((str(sid), str(sname), None))
        self.pet_sel_src = _host_mod().SelectBox(src_items, value="all", width=102, parent=self)
        self.pet_sel_src.setObjectName("pdRoleBox")
        self.pet_sel_src.setFixedSize(102, 30)
        self.pet_sel_src.setProperty("lockH", 30)
        self.pet_sel_src.changed.connect(lambda _k: self._pet_refresh())
        tb.addWidget(self.pet_sel_src)

        # 宠物秘鉴实时识别：框选游戏内「已获得」宠物列表，边滚边识别并写入拥有记录
        self.btn_pet_ocr = QPushButton("秘鉴识别")
        self.btn_pet_ocr.setObjectName("pdBtn")
        self.btn_pet_ocr.setCursor(Qt.PointingHandCursor)
        self.btn_pet_ocr.setFixedSize(96, 30)
        self.btn_pet_ocr.setProperty("lockH", 30)
        self.btn_pet_ocr.setStyleSheet(
            "QPushButton#pdBtn{height:28px;min-height:28px;max-height:28px;padding-top:0px;padding-bottom:0px;}")
        self.btn_pet_ocr.setToolTip(
            "框选游戏内宠物秘鉴的「已获得」列表区域，边滚动边实时识别；\n"
            "识别到的宠物自动写入当前角色的「已拥有」记录")
        self.btn_pet_ocr.clicked.connect(self._pet_ocr_start)
        tb.addWidget(self.btn_pet_ocr)

        # 重置：撤销上次秘鉴识别 / 清空当前或全部角色的 OCR 识别与手动标记（保留成就反推）
        self.btn_pet_reset = QPushButton("重置 ▾")
        self.btn_pet_reset.setObjectName("pdBtn")
        self.btn_pet_reset.setCursor(Qt.PointingHandCursor)
        self.btn_pet_reset.setFixedSize(70, 30)
        self.btn_pet_reset.setProperty("lockH", 30)
        self.btn_pet_reset.setStyleSheet(
            "QPushButton#pdBtn{height:28px;min-height:28px;max-height:28px;padding-top:0px;padding-bottom:0px;}")
        self.btn_pet_reset.setToolTip(
            "重置宠物拥有记录：清空 OCR 识别记录和手动标记，保留通过成就反推的拥有状态；\n"
            "也可逐次撤销上一次「秘鉴识别」写入的记录")
        self.btn_pet_reset.clicked.connect(self._pet_reset_menu)
        tb.addWidget(self.btn_pet_reset)

        tb.addStretch(1)
        self.ed_pet_search = QLineEdit()
        self.ed_pet_search.setObjectName("pdSearch")
        self.ed_pet_search.setPlaceholderText("搜索宠物 / 线索")
        self.ed_pet_search.setClearButtonEnabled(True)
        self.ed_pet_search.setFixedSize(196, 30)
        self.ed_pet_search.setProperty("lockH", 30)
        self.ed_pet_search.textChanged.connect(lambda _=None: self._pet_refresh())
        tb.addWidget(self.ed_pet_search)
        v.addLayout(tb)

        # ── 主体：左统计面板 + 右虚拟化自适应网格 ──
        body = QHBoxLayout(); body.setSpacing(12)
        left = QFrame(); left.setObjectName("setCard")
        lv = QVBoxLayout(left); lv.setContentsMargins(12, 12, 12, 12); lv.setSpacing(8)
        self.pet_title = _host_mod().PetTitleBanner("—", left)
        lv.addWidget(self.pet_title, 0, Qt.AlignHCenter)
        self.pet_badge = _host_mod().PetBadge(0, left)
        lv.addWidget(self.pet_badge, 0, Qt.AlignHCenter)
        self.pet_owned_lb = QLabel("我的宠物 0"); self.pet_owned_lb.setAlignment(Qt.AlignHCenter)
        self.pet_owned_lb.setObjectName("setCardTitle")
        fo = QFont(self.pet_owned_lb.font()); fo.setPixelSize(12); fo.setBold(True)
        self.pet_owned_lb.setFont(fo)
        lv.addWidget(self.pet_owned_lb)
        lv.addSpacing(2)
        self.pet_bars = {}
        _bar_defs = [
            ("adv", "奇遇宠物", "#C9A227"),
            ("exp", "探索宠物", "#C9A227"),
            ("rare", "稀有羁绊", "#D2691E"),
            ("precious", "珍贵羁绊", "#D98436"),
            ("classic", "经典羁绊", "#B8862F"),
        ]
        for _k, _lb, _col in _bar_defs:
            _b = _host_mod().PetStatBar(_lb, 0, 0, _col, left)
            self.pet_bars[_k] = _b
            lv.addWidget(_b)
        lv.addStretch(1)
        left.setFixedWidth(196)
        body.addWidget(left)

        right_card = QFrame(); right_card.setObjectName("setCard")
        right = QVBoxLayout(right_card)
        right.setContentsMargins(10, 8, 10, 8); right.setSpacing(6)
        self.pet_hint = QLabel(""); self.pet_hint.setObjectName("hint")
        self.pet_hint.setWordWrap(True)
        right.addWidget(self.pet_hint)
        self.pet_count_lb = QLabel(""); self.pet_count_lb.setObjectName("charHint")
        right.addWidget(self.pet_count_lb)

        self.pet_view = QListView(right_card)
        self.pet_view.setViewMode(QListView.IconMode)
        self.pet_view.setResizeMode(QListView.Adjust)
        self.pet_view.setMovement(QListView.Static)
        self.pet_view.setWrapping(True)
        self.pet_view.setUniformItemSizes(True)
        self.pet_view.setSpacing(6)
        self.pet_view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.pet_view.setSelectionMode(QAbstractItemView.NoSelection)
        self.pet_view.setFocusPolicy(Qt.NoFocus)
        self.pet_view.setMouseTracking(True)
        self.pet_view.setCursor(Qt.PointingHandCursor)
        self.pet_view.setFrameShape(QFrame.NoFrame)
        self.pet_view.setStyleSheet(
            "QListView{background:transparent;border:none;outline:none;}")
        self.pet_model = _host_mod()._PetGridModel(self.pet_view)
        self.pet_delegate = _host_mod()._PetGridDelegate(self.pet_view)
        self.pet_view.setModel(self.pet_model)
        self.pet_view.setItemDelegate(self.pet_delegate)
        self.pet_view.clicked.connect(self._pet_on_item_clicked)
        right.addWidget(self.pet_view, 1)
        body.addWidget(right_card, 1)
        v.addLayout(body, 1)

        self._pet_done_worker = None
        self._pet_done_loading = ""
        self.pet_sel_role.set_items([], None)
        self._pet_sync_roles(refresh=False)
        self._pet_ensure_done()
        self._pet_refresh()
        return pg

    def _pet_hline(self):
        line = QFrame(); line.setFixedHeight(1)
        line.setStyleSheet("background:rgba(140,140,140,0.25);")
        return line

    def _pet_resolve_box_token(self, jid):
        """按「角色专属 token → 内存 box_token → 磁盘默认 token」顺序取魔盒 token。"""
        if not _host_mod().BoxApi:
            return ""
        try:
            rt = (_host_mod().BoxApi.load_role_tokens() or {}).get(jid)
            if rt:
                return str(rt)
        except Exception:
            pass
        tok = getattr(self, "box_token", "") or ""
        if tok:
            return str(tok)
        try:
            return str(_host_mod().BoxApi.load_token() or "")
        except Exception:
            return ""

    def _pet_ensure_done(self):
        """进页/切角色时若目标角色没有 done 缓存且有魔盒 token，后台异步拉一次。"""
        jid = self._pet_role_key()
        if not jid or jid == "__none__" or not _host_mod().BoxApi:
            return
        if jid in (getattr(self, "box_role_done", {}) or {}):
            return
        if getattr(self, "_pet_done_loading", "") == jid:
            return
        tok = self._pet_resolve_box_token(jid)
        if not tok:
            return
        self._pet_done_loading = jid
        try:
            w = _host_mod()._PetDoneWorker(tok, jid)
            self._pet_done_worker = w
            w.doneReady.connect(self._pet_on_done_ready, Qt.QueuedConnection)
            w.finished.connect(functools.partial(_host_mod()._retire_slot, self, "_pet_done_worker", w))
            w.start()
        except Exception:
            self._pet_done_loading = ""

    def _pet_on_done_ready(self, jid, ids):
        if not _host_mod()._qt_alive(self):
            return
        if getattr(self, "_pet_done_loading", "") == jid:
            self._pet_done_loading = ""
        if ids is not None:
            if not hasattr(self, "box_role_done") or self.box_role_done is None:
                self.box_role_done = {}
            self.box_role_done[jid] = set(ids)
            if jid == self._pet_role_key():
                self._pet_refresh()

    def _pet_on_item_clicked(self, index):
        if not index or not index.isValid():
            return
        pet = self.pet_model.pet_at(index.row())
        if pet:
            self._pet_open_detail(pet)

    def _pet_refresh(self):
        if not _host_mod().pet_tool or not hasattr(self, "pet_model"):
            return
        d = _host_mod().pet_tool.load_data()
        owned, ach, manual_add, no_data = self._pet_ownership()
        lucky_ids = _host_mod().pet_tool.today_lucky_ids()
        all_pets = d.get("pets") or []

        # 左侧统计面板（仅使用本地茗伊真实宠物分数，无本地茗伊数据时直接提示）
        school, my_score = self._pet_role_context()
        summary = _host_mod().pet_tool.compute_summary(owned, role_school=school, real_score=my_score)
        has_my = (summary.get("score_source") == "mingyi")
        self.pet_title.setText(summary.get("title") or ("—" if has_my else "无茗伊数据"))
        self.pet_badge.setScore(summary.get("score") if has_my else None)
        self.pet_badge.setToolTip(
            "宠物分数来源：本地茗伊 role_stat.jx3dat" if has_my
            else "没有本地茗伊数据，无法读取该角色真实宠物分数")
        self.pet_owned_lb.setText("我的宠物 %d" % (summary.get("owned") or 0))
        for _k in ("adv", "exp", "rare", "precious", "classic"):
            _cur, _tot = summary.get(_k, (0, 0))
            self.pet_bars[_k].setData(_cur, _tot)

        if not has_my and no_data:
            self.pet_hint.setText("⚠ 没有本地茗伊数据，且该角色未同步魔盒成就；"
                                  "宠物分数需本机茗伊记录，拥有状态可在详情里手动标记。")
        elif not has_my:
            self.pet_hint.setText("⚠ 没有本地茗伊数据（宠物分数仅从本机茗伊读取）；"
                                  "拥有状态按成就反推，无成就宠物可在详情里手动标记。")
        elif no_data:
            self.pet_hint.setText("⚠ 宠物分数已直读本地茗伊真实数据；该角色未同步魔盒成就，"
                                  "拥有状态可在详情里手动标记，或先在「隐元秘鉴」同步。")
        else:
            self.pet_hint.setText("宠物分数已直读本地茗伊真实数据；拥有状态按成就反推，"
                                  "无成就的运营/积分宠物可在详情里手动标记。")

        own_key = self.pet_sel_own.value
        cls_key = self.pet_sel_cls.value
        src_key = self.pet_sel_src.value
        kw = (self.ed_pet_search.text() or "").strip().lower()

        lucky_shown = []
        normal_shown = []
        for p in all_pets:
            pid = int(p.get("id") or 0)
            if own_key == "owned" and pid not in owned:
                continue
            if own_key == "unowned" and pid in owned:
                continue
            if cls_key != "all" and str(p.get("cls") or "") != str(cls_key):
                continue
            src_ids = [str(x) for x in (p.get("src_ids") or [])]
            if src_key != "all" and str(src_key) not in src_ids:
                continue
            if kw:
                hay = (str(p.get("name") or "") + " " + str(p.get("clue") or "")
                       + " " + " ".join(p.get("src_names") or [])).lower()
                if kw not in hay:
                    continue
            if pid in lucky_ids:
                lucky_shown.append(p)
            else:
                normal_shown.append(p)

        shown = lucky_shown + normal_shown
        self.pet_model.set_items(shown, owned, lucky_ids)
        lucky_tip = (" · 今日福缘 %d 只" % len(lucky_shown)) if lucky_shown else ""
        self.pet_count_lb.setText("显示 %d / %d 只%s" % (len(shown), len(all_pets), lucky_tip))

    def _pet_open_detail(self, pet):
        if not pet:
            return
        pid = int(pet.get("id") or 0)
        owned, ach, add, no_data = self._pet_ownership()
        dlg = PetDetailDialog(
            pet,
            owned=(pid in owned),
            manual=(pid in add),
            owned_set=owned,
            parent=self,
        )
        dlg.ownershipChanged.connect(self._pet_toggle_manual)
        dlg.switchPet.connect(lambda nxt: QTimer.singleShot(0, lambda p2=nxt: self._pet_open_detail(p2)))
        # 居中于主窗口
        try:
            g = self.frameGeometry()
            dlg.move(g.center() - QPoint(dlg.width() // 2, dlg.height() // 2))
        except Exception:
            pass
        dlg.exec()

    def _pet_toggle_manual(self, pet_id, owned):
        """按角色保存手动拥有覆盖（同时支持 add 与 del）并刷新。"""
        if not _host_mod().pet_tool:
            return
        pid = int(pet_id or 0)
        if not pid:
            return
        mp = self._pet_manual_map()
        rk = self._pet_role_key()
        ent = mp.setdefault(rk, {"add": set(), "del": set()})
        add = set(ent.get("add") or ())
        dl = set(ent.get("del") or ())
        _, ach_owned, _, _ = self._pet_ownership()
        if owned:
            add.add(pid)
            dl.discard(pid)
        else:
            add.discard(pid)
            if pid in ach_owned:
                dl.add(pid)
            else:
                dl.discard(pid)
        ent["add"] = add
        ent["del"] = dl
        if not getattr(self, "no_save", False):
            _host_mod().pet_tool.save_manual_all(mp)
            self._sync_schedule_push()
        self._pet_refresh()

    def _pet_role_items(self):
        """角色下拉候选项 [(jx3id, 显示名, None)]，当前角色始终在列。"""
        roles = []
        try:
            roles = list(self._char_visible_roles() or [])
        except Exception:
            roles = []
        items, seen = [], set()
        for r in roles:
            if not isinstance(r, dict):
                continue
            jid = str(r.get("jx3id") or "").strip()
            if not jid or jid in seen:
                continue
            seen.add(jid)
            nm = _host_mod()._strip_role_server_suffix(r.get("name") or jid, r.get("server") or "")
            srv = str(r.get("server") or "").strip()
            items.append((jid, ("%s · %s" % (nm, srv)) if srv else nm, None))
        cur = self._pet_role_key()
        if cur and cur != "__none__" and cur not in seen:
            items.insert(0, (cur, self._pet_role_label(cur), None))
        return items

    def _pet_role_label(self, rk):
        """角色的可读标识：名字 · 区服（查不到时退回 jx3id）。"""
        rk = str(rk or "").strip()
        if not rk or rk == "__none__":
            return "未选择角色"
        roles = []
        try:
            roles += list(self._char_visible_roles() or [])
        except Exception:
            pass
        try:
            roles += list(getattr(self, "char_roles", None) or [])
        except Exception:
            pass
        for r in roles:
            if not isinstance(r, dict):
                continue
            if str(r.get("jx3id") or "").strip() == rk:
                nm = _host_mod()._strip_role_server_suffix(r.get("name") or rk, r.get("server") or "")
                srv = str(r.get("server") or "").strip()
                return ("%s · %s" % (nm, srv)) if srv else nm
        return rk

    def _pet_ocr_legacy_last(self):
        """把旧版 pet_ocr_last.json（只有 new_names 没有 new_ids）补成一条可撤销历史。"""
        try:
            fp = _host_mod().pet_tool.pet_owned_path().parent / "pet_ocr_last.json"
            if not fp.exists():
                return None
            raw = json.loads(fp.read_text(encoding="utf-8"))
            names = list(raw.get("new_names") or [])
            rk = str(raw.get("role_key") or "")
            if not rk or not names:
                return None
            pets = _host_mod().pet_tool.load_data().get("pets") or []
            by_name = {}
            for pet in pets:
                nm = str(pet.get("name") or "").strip()
                if nm:
                    by_name.setdefault(nm, []).append(pet)
            ids, nms = [], []
            for nm in names:
                ps = by_name.get(nm) or []
                if not ps:
                    continue
                ps_sorted = sorted(ps, key=lambda p: (
                    0 if int(p.get("only_have") or 0) == 0 else 1,
                    -(int(p.get("score") or 0)),
                    int(p.get("id") or 0),
                ))
                try:
                    pid = int(ps_sorted[0].get("id") or 0)
                except Exception:
                    pid = 0
                if pid:
                    ids.append(pid)
                    nms.append(nm)
            if not ids:
                return None
            return {
                "at": str(raw.get("generated_at") or ""),
                "ts": -1,
                "role_key": rk,
                "role_name": self._pet_role_label(rk),
                "new_ids": ids,
                "new_names": nms,
                "recognized": int(raw.get("recognized") or 0),
                "undone": False,
                "legacy": True,
            }
        except Exception:
            return None

    def _pet_ocr_records(self):
        """识别写入历史（旧→新）；首次运行时一次性把旧 pet_ocr_last.json 迁移进来。"""
        if not _host_mod().pet_tool:
            return []
        hp = _host_mod().pet_tool.pet_ocr_history_path()
        if not hp.exists():
            hist = []
            lg = self._pet_ocr_legacy_last()
            if lg:
                hist.append(lg)
            _host_mod().pet_tool.save_ocr_history(hist)
            return hist
        return _host_mod().pet_tool.load_ocr_history()

    def _pet_ocr_undo_record(self, rec, confirm=False):
        """撤销某次秘鉴识别写入：只移除该次新增的拥有标记，保留其他手动记录与成就反推。"""
        if not _host_mod().pet_tool or not isinstance(rec, dict):
            return False
        rk = str(rec.get("role_key") or "")
        ids = []
        for x in (rec.get("new_ids") or ()):
            try:
                ids.append(int(x))
            except Exception:
                pass
        rname = str(rec.get("role_name") or "") or self._pet_role_label(rk)
        if not rk or not ids:
            if confirm:
                _host_mod().MessageDialog(self, "无法撤销",
                              "这条识别记录没有保存宠物 ID，无法精确撤销；"
                              "可用「重置当前角色」清空该角色的 OCR 识别与手动标记。",
                              "warn").exec()
            return False
        if confirm:
            names = list(rec.get("new_names") or [])
            detail = "、".join(names[:12]) + (" 等" if len(names) > 12 else "")
            dlg = _host_mod().ConfirmDialog(
                self, "撤销秘鉴识别",
                ["将撤销写入角色「%s」的上一次秘鉴识别：" % rname,
                 "从「已拥有」手动记录中移除本次新增的 %d 只宠物，保留其他手动记录和成就反推结果。" % len(ids),
                 "包含：" + (detail or "（无名称记录）")],
                ok_text="撤销写入", accent=_host_mod().C_WARN,
                note="只撤销这一次识别新增的标记，不会影响此前手动标记的宠物。")
            if dlg.exec() != QDialog.Accepted:
                return False
        mp = self._pet_manual_map()
        ent = mp.get(rk)
        if ent:
            add = set(ent.get("add") or ())
            add -= set(ids)
            ent["add"] = add
            if not add and not set(ent.get("del") or ()):
                mp.pop(rk, None)
        self.pet_manual_all = mp
        hist = self._pet_ocr_records()
        def _rec_ids(h):
            out = []
            for x in (h.get("new_ids") or ()):
                try:
                    out.append(int(x))
                except Exception:
                    pass
            return out
        cands = [h for h in hist
                 if not h.get("undone") and str(h.get("role_key") or "") == rk
                 and _rec_ids(h) == ids]
        target = None
        for h in cands:
            if h.get("ts") == rec.get("ts"):
                target = h
                break
        if target is None and cands:
            target = cands[0]
        if target is not None:
            target["undone"] = True
        else:
            r2 = dict(rec)
            r2["undone"] = True
            hist.append(r2)
        if not getattr(self, "no_save", False):
            _host_mod().pet_tool.save_manual_all(mp)
            _host_mod().pet_tool.save_ocr_history(hist)
            self._sync_schedule_push()
        self._pet_refresh()
        return True

    def _pet_ocr_undo_last(self):
        """撤销最近一次未撤销的秘鉴识别写入（确认后执行）。"""
        if not _host_mod().pet_tool:
            return
        rec = None
        for h in reversed(self._pet_ocr_records()):
            if h.get("undone") or not h.get("new_ids"):
                continue
            rec = h
            break
        if rec is None:
            _host_mod().MessageDialog(self, "撤销秘鉴识别", "没有可撤销的秘鉴识别记录。", "info").exec()
            return
        self._pet_ocr_undo_record(rec, confirm=True)

    def _pet_reset_scope(self, rk=None):
        """重置宠物拥有记录：rk 为空清空全部角色，否则只清该角色。

        清空 OCR 识别记录和手动标记（pet_owned.json 里的 add/del），
        保留通过魔盒成就反推的拥有状态（清空后即回到纯成就反推）。
        """
        if not _host_mod().pet_tool:
            return
        mp = self._pet_manual_map()
        hist = self._pet_ocr_records()
        if rk:
            rk = str(rk)
            label = self._pet_role_label(rk)
            ent = mp.get(rk) or {}
            na = len(ent.get("add") or ())
            nd = len(ent.get("del") or ())
            n_undo = sum(1 for h in hist
                         if not h.get("undone") and str(h.get("role_key") or "") == rk
                         and h.get("new_ids"))
            title = "重置角色「%s」的宠物记录" % label
            lines = [
                "将清空该角色的 OCR 识别记录和手动标记（手动新增 %d 条、手动排除 %d 条）。" % (na, nd),
                "保留通过成就反推的拥有状态：清空后该角色的宠物是否拥有只由魔盒已同步的成就决定。",
            ]
            if n_undo:
                lines.append("同时清除该角色 %d 条可撤销的秘鉴识别记录。" % n_undo)
            note = "清空该角色的 OCR 识别记录和手动标记，保留通过成就反推的拥有状态；此操作不可恢复。"
        else:
            na = sum(len((v or {}).get("add") or ()) for v in mp.values())
            nd = sum(len((v or {}).get("del") or ()) for v in mp.values())
            title = "重置全部角色的宠物记录"
            lines = [
                "将清空全部 %d 个角色的 OCR 识别记录和手动标记（手动新增 %d 条、手动排除 %d 条）。" % (len(mp), na, nd),
                "保留通过成就反推的拥有状态：清空后所有角色的宠物是否拥有只由魔盒已同步的成就决定。",
            ]
            note = "清空全部角色的 OCR 识别记录和手动标记，保留通过成就反推的拥有状态；此操作不可恢复。"
        dlg = _host_mod().ConfirmDialog(self, title, lines, ok_text="清空", accent=_host_mod().C_ERR, note=note)
        if dlg.exec() != QDialog.Accepted:
            return
        if rk:
            mp.pop(rk, None)
            hist = [h for h in hist
                    if not (str(h.get("role_key") or "") == rk and not h.get("undone"))]
        else:
            mp.clear()
            hist = []
        self.pet_manual_all = mp
        if not getattr(self, "no_save", False):
            _host_mod().pet_tool.save_manual_all(mp)
            _host_mod().pet_tool.save_ocr_history(hist)
            self._sync_schedule_push()
        self._pet_refresh()
        _host_mod().MessageDialog(
            self, "已重置宠物记录",
            "已清空%s的 OCR 识别记录和手动标记，保留通过成就反推的拥有状态。"
            % (("角色「%s」" % label) if rk else "全部角色"), "ok").exec()

    def _pet_reset_menu(self):
        """「重置 ▾」菜单：撤销上次识别 / 重置当前角色 / 重置全部角色。"""
        if not _host_mod().pet_tool:
            return
        rk = self._pet_role_key()
        mp = self._pet_manual_map()
        hist = self._pet_ocr_records()
        undo_rec = None
        for h in reversed(hist):
            if not h.get("undone") and h.get("new_ids"):
                undo_rec = h
                break
        m = _host_mod().KeepOpenMenu(self)
        m.setStyleSheet(
            "QMenu::item{font-size:12px;padding:6px 24px 6px 12px;border-radius:6px;}")
        _host_mod().round_popup(m)
        if undo_rec is not None:
            rname = str(undo_rec.get("role_name") or "") or self._pet_role_label(undo_rec.get("role_key"))
            a = m.addAction("撤销上次秘鉴识别：%s · %d 只" % (rname, len(undo_rec.get("new_ids") or ())))
            a.triggered.connect(lambda _=False, rec=undo_rec: self._pet_ocr_undo_record(rec, confirm=True))
        else:
            a = m.addAction("撤销上次秘鉴识别（暂无记录）")
            a.setEnabled(False)
        m.addSeparator()
        ent = mp.get(rk) or {}
        na, nd = len(ent.get("add") or ()), len(ent.get("del") or ())
        rname = self._pet_role_label(rk) if rk and rk != "__none__" else "未选择角色"
        a = m.addAction("重置当前角色：%s（清空 OCR 与手动标记）" % rname)
        a.setEnabled(bool(rk and rk != "__none__"))
        a.triggered.connect(lambda _=False, key=rk: self._pet_reset_scope(key))
        a = m.addAction("重置全部角色（%d 个角色有手动记录）" % len(mp))
        a.setEnabled(bool(mp) or bool(hist))
        a.triggered.connect(lambda _=False: self._pet_reset_scope(None))
        btn = self.btn_pet_reset if _host_mod()._qt_alive(getattr(self, "btn_pet_reset", None)) else self.btn_pet_ocr
        m.exec(btn.mapToGlobal(QPoint(0, btn.height() + 4)))

    def _pet_ocr_restore_window(self):
        try:
            if getattr(self, "_pet_ocr_was_max", False):
                self.showMaximized()
            else:
                self.show()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass

    def _pet_ocr_close_selector(self):
        sel = getattr(self, "_pet_ocr_selector", None)
        self._pet_ocr_selector = None
        if sel is not None:
            try:
                sel.hide()
                sel.close()
                sel.deleteLater()
            except Exception:
                pass

    def _pet_ocr_cleanup_ui(self):
        tm = getattr(self, "_pet_ocr_timer", None)
        self._pet_ocr_timer = None
        if tm is not None:
            try:
                tm.stop()
                tm.deleteLater()
            except Exception:
                pass
        hud = getattr(self, "_pet_ocr_hud", None)
        self._pet_ocr_hud = None
        if hud is not None:
            try:
                hud.force_close()
                hud.deleteLater()
            except Exception:
                pass
        self._pet_ocr_close_selector()

    def _pet_ocr_abort(self):
        """停掉识别线程与浮窗/遮罩（关窗退出或异常时调用，不改窗口可见性）。"""
        self._pet_ocr_cleanup_ui()
        w = getattr(self, "_pet_ocr_worker", None)
        if w is not None:
            try:
                w.stop()
                if w.isRunning():
                    w.wait(3000)
            except Exception:
                pass
            self._pet_ocr_worker = None
        self._pet_ocr_busy = False
        self._pet_ocr_finishing = False
        self._pet_ocr_running = False
        self._pet_ocr_has_region = False
        self._pet_ocr_resume_after_select = False

    def _pet_ocr_pack_dir(self):
        return Path(os.environ.get("APPDATA") or os.path.expanduser("~")) / "JX3KeyMover" / "pet_ocr_pack"

    def _pet_ocr_inject_pack(self):
        pack_dir = self._pet_ocr_pack_dir()
        if not pack_dir.is_dir():
            return
        sp = str(pack_dir)
        if sp not in sys.path:
            sys.path.insert(0, sp)
        if hasattr(os, "add_dll_directory"):
            for sub in (pack_dir / "onnxruntime" / "capi", pack_dir / "numpy.libs"):
                if sub.is_dir():
                    try:
                        os.add_dll_directory(str(sub))
                    except Exception:
                        pass

    def _pet_ocr_pack_ready(self):
        """静默检查 OCR 扩展包是否已就绪（不弹下载提示框）。"""
        self._pet_ocr_inject_pack()
        try:
            import numpy  # noqa: F401
            import onnxruntime  # noqa: F401
            import pet_ocr
            pet_ocr.find_model()
            return pet_ocr
        except Exception:
            return None

    def _pet_ocr_ensure_pack(self, feature="秘鉴识别"):
        """确保离线文字识别（OCR）扩展包（numpy + onnxruntime + 模型）就绪；缺失时按需从 GitHub 下载。"""
        self._pet_ocr_inject_pack()
        try:
            import numpy  # noqa: F401
            import onnxruntime  # noqa: F401
            import pet_ocr
            pet_ocr.find_model()
            return pet_ocr
        except Exception:
            pass

        other = "宠物秘鉴识别" if feature == "监控购买" else "监控购买"
        ans = QMessageBox.question(
            self, "下载离线识别扩展包",
            f"首次使用「{feature}」需要下载离线文字识别（OCR）扩展包（约 37 MB，含识别模型与运行库）。\n"
            f"该扩展包与「{other}」共用，仅需下载一次，后续软件升级无需重复下载。是否立即下载？")
        if ans != QMessageBox.Yes:
            return None

        urls = [
            "https://gh-proxy.com/https://github.com/xiaoyu070427/lucky-jx3/releases/download/assets-pet-ocr/pet-ocr-pack-win64.zip",
            "https://github.com/xiaoyu070427/lucky-jx3/releases/download/assets-pet-ocr/pet-ocr-pack-win64.zip",
        ]
        pack_dir = self._pet_ocr_pack_dir()
        pack_dir.mkdir(parents=True, exist_ok=True)
        tmp_zip = pack_dir / "pet-ocr-pack-win64.zip.tmp"

        from PySide6.QtWidgets import QProgressDialog
        prog = QProgressDialog("正在下载离线识别扩展包…", "取消", 0, 100, self)
        prog.setWindowTitle("下载离线识别扩展包")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setValue(0)

        state = {"done": False, "ok": False, "err": "", "pct": 0, "msg": "正在连接下载源…"}

        def _worker():
            last_err = ""
            for u in urls:
                if prog.wasCanceled():
                    state["err"] = "已取消下载"
                    state["done"] = True
                    return
                try:
                    req = urllib.request.Request(u, headers={"User-Agent": "lucky-jx3/%s" % _host_mod().APP_VER})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        total = int(resp.headers.get("Content-Length") or 0)
                        got = 0
                        with open(tmp_zip, "wb") as fp:
                            while True:
                                if prog.wasCanceled():
                                    state["err"] = "已取消下载"
                                    state["done"] = True
                                    return
                                chunk = resp.read(131072)
                                if not chunk:
                                    break
                                fp.write(chunk)
                                got += len(chunk)
                                if total > 0:
                                    state["pct"] = min(95, int(got * 95 / total))
                                    state["msg"] = "正在下载扩展包… %.1f / %.1f MB" % (
                                        got / 1048576.0, total / 1048576.0)
                                else:
                                    state["msg"] = "正在下载扩展包… %.1f MB" % (got / 1048576.0)
                    state["pct"] = 96
                    state["msg"] = "正在解压扩展包…"
                    with zipfile.ZipFile(tmp_zip, "r") as zf:
                        zf.extractall(pack_dir)
                    try:
                        tmp_zip.unlink(missing_ok=True)
                    except Exception:
                        pass
                    state["pct"] = 100
                    state["ok"] = True
                    state["done"] = True
                    return
                except Exception as e:
                    last_err = str(e)
            state["err"] = last_err or "下载失败"
            state["done"] = True

        th = threading.Thread(target=_worker, daemon=True)
        th.start()
        while not state["done"]:
            prog.setLabelText(state["msg"])
            prog.setValue(state["pct"])
            QApplication.processEvents()
            time.sleep(0.05)
        prog.close()

        if not state["ok"]:
            try:
                tmp_zip.unlink(missing_ok=True)
            except Exception:
                pass
            if state["err"] != "已取消下载":
                QMessageBox.warning(
                    self, "下载失败",
                    "离线识别扩展包下载失败：%s\n请检查网络后重试。" % state["err"])
            return None

        self._pet_ocr_inject_pack()
        try:
            import importlib
            import pet_ocr
            importlib.reload(pet_ocr)
            pet_ocr.find_model()
            return pet_ocr
        except Exception as e:
            QMessageBox.warning(self, "识别组件不可用", "离线识别扩展包解压后加载失败：%s" % e)
            return None

    def _pet_ocr_start(self):
        if not _host_mod().pet_tool or not hasattr(self, "pet_model"):
            return
        if getattr(self, "_pet_ocr_busy", False):
            return
        cur = self._pet_role_key()
        items = self._pet_role_items()
        if not items:
            _host_mod().MessageDialog(self, "宠物识别", "请先在宠物页顶部选择要写入拥有记录的角色。", "warn").exec()
            return
        # 开始前确认写入角色：识别期间程序看不到游戏当前登录的是谁，
        # 写错角色会让拥有记录混乱；这里明确列出目标角色并允许当场改选。
        sel = _host_mod().SelectBox(items, value=(cur if any(k == cur for k, _, _ in items) else None),
                        width=420, parent=self)
        sel.setFixedSize(420, 36)
        lbl_role = QLabel("本次识别结果将写入角色：")
        lbl_role.setObjectName("dlgLine")
        steps = QLabel("操作：在游戏内打开宠物秘鉴 → 筛选「已获得」→ 点击框选按钮框选秘鉴中间区域"
                       "（不要框选喜爱宠物）→ 识别期间缓慢滚动列表。")
        steps.setObjectName("dlgLine")
        steps.setWordWrap(True)
        dlg = _host_mod().ConfirmDialog(
            self, "宠物秘鉴识别", [lbl_role, sel, steps],
            ok_text="开始识别", accent=_host_mod().C_GOLD,
            note="请确认游戏内当前登录的就是上面选中的角色；识别到的宠物会记入该角色的「已拥有」。")
        if dlg.exec() != QDialog.Accepted:
            return
        rk = str(sel.value or "").strip()
        if not rk:
            return
        if rk != cur:
            # 与宠物页下拉保持一致：切到这次要写入的角色
            self.pet_role_key = rk
            try:
                if hasattr(self, "pet_sel_role"):
                    self.pet_sel_role.set_value(rk)
            except Exception:
                pass
            if not getattr(self, "no_save", False):
                self.cfg["pet_role_key"] = rk
                try:
                    self._save_cfg()
                except Exception:
                    pass
            self._pet_ensure_done()
            self._pet_refresh()
        pet_ocr = self._pet_ocr_ensure_pack()
        if pet_ocr is None:
            return
        self._pet_ocr_mod = pet_ocr
        self._pet_ocr_busy = True
        self._pet_ocr_finishing = False
        self._pet_ocr_running = False
        self._pet_ocr_has_region = False
        self._pet_ocr_resume_after_select = False
        self._pet_ocr_selector = None
        self._pet_ocr_hud = None
        self._pet_ocr_was_max = self.isMaximized()
        self._pet_ocr_role = rk
        self._pet_ocr_rect = pet_ocr.SharedRect()
        self._pet_ocr_bbox = None
        # 主窗口让开，露出游戏；等它消失后再弹识别浮窗
        try:
            self.hide()
        except Exception:
            pass
        QTimer.singleShot(220, self._pet_ocr_open_hud)

    def _pet_ocr_open_hud(self):
        mod = getattr(self, "_pet_ocr_mod", None)
        if not getattr(self, "_pet_ocr_busy", False) or mod is None:
            return
        try:
            hud = mod.PetOcrHud(
                on_finish=self._pet_ocr_finish,
                on_select=self._pet_ocr_request_select,
                on_toggle_start=self._pet_ocr_toggle_start,
            )
            self._pet_ocr_hud = hud
            hud.rect_hook = self._pet_ocr_rect.set
            self._pet_ocr_place_hud_initial(hud)
            hud.show()
            hud._report_rect()
        except Exception as e:                      # noqa: BLE001
            self._pet_ocr_fail("无法创建识别浮窗：%s" % e)

    def _pet_ocr_place_hud_initial(self, hud):
        """刚进入识别界面（尚未框选）：先放到主屏右上角，用户可拖动。"""
        scr = QApplication.primaryScreen()
        vg = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
        x = max(vg.left() + 8, vg.right() - hud.width() - 40)
        y = max(vg.top() + 8, vg.top() + 70)
        hud.move(int(x), int(y))

    def _pet_ocr_fail(self, msg):
        try:
            self._pet_ocr_abort()
        except Exception:
            pass
        self._pet_ocr_busy = False
        self._pet_ocr_finishing = False
        self._pet_ocr_restore_window()
        try:
            QMessageBox.warning(self, "宠物识别", str(msg))
        except Exception:
            pass

    def _pet_ocr_request_select(self):
        """浮窗「框选」：隐藏浮窗 → 打开全屏框选遮罩；正在识别时先暂停，框完自动继续。"""
        mod = getattr(self, "_pet_ocr_mod", None)
        if mod is None or not getattr(self, "_pet_ocr_busy", False):
            return
        if getattr(self, "_pet_ocr_finishing", False):
            return
        if getattr(self, "_pet_ocr_selector", None) is not None:
            return
        w = getattr(self, "_pet_ocr_worker", None)
        self._pet_ocr_resume_after_select = False
        if w is not None and w.isRunning() and not w.is_paused():
            try:
                w.pause()
                self._pet_ocr_resume_after_select = True
                self._pet_ocr_set_running(False)
            except Exception:
                pass
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.hide()
            except Exception:
                pass
        try:
            sel = mod.RegionSelector(self._pet_ocr_on_region, self._pet_ocr_select_cancelled)
            self._pet_ocr_selector = sel
            sel.start()
        except Exception as e:                      # noqa: BLE001
            self._pet_ocr_fail("无法显示框选遮罩：%s" % e)

    def _pet_ocr_select_cancelled(self):
        """框选时右键/Esc：回到浮窗（不结束整个识别流程）。"""
        self._pet_ocr_close_selector()
        if not getattr(self, "_pet_ocr_busy", False):
            self._pet_ocr_resume_after_select = False
            return
        QTimer.singleShot(90, self._pet_ocr_reselect_done)

    def _pet_ocr_on_region(self, bbox):
        mod = getattr(self, "_pet_ocr_mod", None)
        if mod is None or not getattr(self, "_pet_ocr_busy", False):
            return
        self._pet_ocr_close_selector()
        self._pet_ocr_bbox = tuple(int(v) for v in bbox)
        self._pet_ocr_has_region = True
        w = getattr(self, "_pet_ocr_worker", None)
        if w is not None:
            try:
                w.set_bbox(self._pet_ocr_bbox)
            except Exception:
                pass
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.set_region(True)
                if w is None:
                    bw = self._pet_ocr_bbox[2] - self._pet_ocr_bbox[0]
                    bh = self._pet_ocr_bbox[3] - self._pet_ocr_bbox[1]
                    hud.set_status("已框选区域 %d×%d px\n在游戏内筛选「已获得」，点击「开始」后滚动列表"
                                   % (bw, bh))
                self._pet_ocr_place_hud(hud)
            except Exception:
                pass
        # 遮罩消失留一点时间，避免重新开始时第一帧抓到压暗遮罩
        QTimer.singleShot(100, self._pet_ocr_reselect_done)

    def _pet_ocr_reselect_done(self):
        if not getattr(self, "_pet_ocr_busy", False) or getattr(self, "_pet_ocr_finishing", False):
            return
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.show()
                hud._report_rect()
            except Exception:
                pass
        if getattr(self, "_pet_ocr_resume_after_select", False):
            self._pet_ocr_resume_after_select = False
            w = getattr(self, "_pet_ocr_worker", None)
            if w is not None and w.isRunning():
                try:
                    w.resume()
                except Exception:
                    pass
                self._pet_ocr_set_running(True)

    def _pet_ocr_set_running(self, on):
        self._pet_ocr_running = bool(on)
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.set_running(on)
            except Exception:
                pass

    def _pet_ocr_start_timer(self):
        tm = getattr(self, "_pet_ocr_timer", None)
        if tm is not None:
            try:
                tm.start()
            except Exception:
                pass
            return
        tm = QTimer()
        tm.setInterval(160)
        tm.timeout.connect(self._pet_ocr_tick)
        tm.start()
        self._pet_ocr_timer = tm

    def _pet_ocr_place_hud(self, hud):
        """把浮窗放到框选区域外侧（优先右边/左边/上边），不挡住宠物卡片。"""
        l, t, r, b = self._pet_ocr_bbox
        scr = QApplication.primaryScreen()
        dpr = float(scr.devicePixelRatio() or 1.0) if scr is not None else 1.0
        vg = scr.geometry() if scr is not None else QRect(0, 0, 1920, 1080)
        # 抓屏 bbox 是物理像素；Qt 窗口坐标是逻辑像素（除以屏幕缩放）
        L, T, R, B = l / dpr, t / dpr, r / dpr, b / dpr
        W, H = hud.width(), hud.height()
        gap = 14
        cands = []
        if R + gap + W <= vg.right() + 1:
            cands.append((R + gap, T))
        if L - gap - W >= vg.left():
            cands.append((L - gap - W, T))
        if T - gap - H >= vg.top():
            cands.append((L, T - gap - H))
        if B + gap + H <= vg.bottom() + 1:
            cands.append((L, B + gap))
        if not cands:
            cands.append((vg.right() - W - 24, vg.top() + 60))
        x, y = cands[0]
        x = max(vg.left() + 8, min(int(round(x)), vg.right() - W - 8))
        y = max(vg.top() + 8, min(int(round(y)), vg.bottom() - H - 8))
        hud.move(x, y)

    def _pet_ocr_toggle_start(self):
        """浮窗「开始/暂停」：未启动则创建识别线程；运行中则暂停/继续。"""
        mod = getattr(self, "_pet_ocr_mod", None)
        if (mod is None or not getattr(self, "_pet_ocr_busy", False)
                or getattr(self, "_pet_ocr_finishing", False)):
            return
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is None:
            return
        w = getattr(self, "_pet_ocr_worker", None)
        if w is not None and w.isRunning():
            try:
                if w.is_paused():
                    w.resume()
                    self._pet_ocr_set_running(True)
                else:
                    w.pause()
                    self._pet_ocr_set_running(False)
            except Exception:
                pass
            return
        if w is not None:
            return                                   # 线程已退出、槽位待回收
        if not getattr(self, "_pet_ocr_has_region", False) or not self._pet_ocr_bbox:
            hud.set_status("请先点击「框选」选择游戏内宠物秘鉴的识别区域")
            return
        try:
            debug_dir = str(_host_mod().pet_tool.pet_owned_path().parent)
            w = mod.PetOcrWorker(
                self._pet_ocr_bbox,
                exclude_fn=self._pet_ocr_rect.get,
                debug_dir=debug_dir,
                interval=0.12,
            )
            self._pet_ocr_worker = w
            # 先接「异常退出」处理，再接线程回收（两者都在主线程排队执行，顺序按连接先后）
            w.finished.connect(functools.partial(self._pet_ocr_worker_done, w))
            w.finished.connect(functools.partial(_host_mod()._retire_slot, self, "_pet_ocr_worker", w))
            hud.set_snapshot(None)
            hud.set_status("正在加载识别模型…")
            w.start()
        except Exception as e:                      # noqa: BLE001
            self._pet_ocr_worker = None
            hud.set_status("启动识别失败：%s" % e)
            return
        self._pet_ocr_set_running(True)
        self._pet_ocr_start_timer()

    def _pet_ocr_worker_done(self, w):
        """识别线程非预期退出（模型/依赖加载失败等）：停在浮窗里提示，不直接写结果。"""
        if getattr(self, "_pet_ocr_finishing", False) or not getattr(self, "_pet_ocr_busy", False):
            return
        cur = getattr(self, "_pet_ocr_worker", None)
        if cur is not None and cur is not w:
            return
        err = getattr(w, "error", "") or "识别线程已退出"
        self._pet_ocr_worker = None
        tm = getattr(self, "_pet_ocr_timer", None)
        if tm is not None:
            try:
                tm.stop()
            except Exception:
                pass
        self._pet_ocr_set_running(False)
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.set_snapshot(None)
                hud.set_status("识别启动失败：%s\n请检查模型文件后点「开始」重试，或点「完成」退出。" % err)
            except Exception:
                pass

    def _pet_ocr_tick(self):
        hud = getattr(self, "_pet_ocr_hud", None)
        w = getattr(self, "_pet_ocr_worker", None)
        if hud is None or w is None:
            return
        if not getattr(self, "_pet_ocr_finishing", False):
            if w.isFinished() and not w.isRunning():
                return                               # 交给 _pet_ocr_worker_done 提示
        sc = getattr(w, "scanner", None)
        if sc is None:
            return
        try:
            snap = sc.snapshot()
        except Exception:
            return
        hud.set_snapshot(snap)

    def _pet_ocr_finish(self):
        if not getattr(self, "_pet_ocr_busy", False) or getattr(self, "_pet_ocr_finishing", False):
            return
        self._pet_ocr_finishing = True
        hud = getattr(self, "_pet_ocr_hud", None)
        if hud is not None:
            try:
                hud.set_status("正在结束并写入…")
            except Exception:
                pass
        tm = getattr(self, "_pet_ocr_timer", None)
        if tm is not None:
            try:
                tm.stop()
            except Exception:
                pass
        w = getattr(self, "_pet_ocr_worker", None)
        had_worker = w is not None
        payload = {"ok": True, "error": "", "owned": [], "stats": {}, "counts": {}, "pets": {}}
        if w is not None:
            try:
                w.stop()
                if w.isRunning():
                    w.wait(3000)
                payload = w.collect()
            except Exception as e:                  # noqa: BLE001
                payload = {"ok": False, "error": "结束识别失败：%s" % e}
        self._pet_ocr_worker = None
        self._pet_ocr_cleanup_ui()
        self._pet_ocr_busy = False
        self._pet_ocr_finishing = False
        self._pet_ocr_running = False
        self._pet_ocr_has_region = False
        self._pet_ocr_resume_after_select = False
        self._pet_ocr_bbox = None
        self._pet_ocr_restore_window()
        if not payload.get("ok"):
            QMessageBox.warning(self, "宠物识别", payload.get("error") or "识别异常结束")
            return
        if not had_worker:
            return                                  # 没开始识别就点完成：直接退出即可
        self._pet_ocr_apply(payload)

    def _pet_ocr_apply(self, payload):
        """把识别到的已获得宠物名字写入当前角色的手动拥有记录，并刷新图鉴。"""
        names = list(payload.get("owned") or [])
        stats = payload.get("stats") or {}
        rk = getattr(self, "_pet_ocr_role", "") or self._pet_role_key()
        owned_before, _ach, _add, _no = self._pet_ownership()
        pets = _host_mod().pet_tool.load_data().get("pets") or []
        by_name = {}
        for p in pets:
            nm = str(p.get("name") or "").strip()
            if nm:
                by_name.setdefault(nm, []).append(p)

        matched = already = 0
        unmatched = []
        new_ids = []
        new_names = []
        mp = self._pet_manual_map()
        ent = mp.get(rk)
        if ent is None:
            ent = {"add": set(), "del": set()}
        add = set(ent.get("add") or ())
        dl = set(ent.get("del") or ())
        for nm in names:
            ps = by_name.get(nm) or []
            if not ps:
                unmatched.append(nm)
                continue
            matched += 1
            ids = []
            for p in ps:
                try:
                    ids.append(int(p.get("id")))
                except Exception:
                    pass
            if any(i in owned_before for i in ids):
                already += 1
                continue
            # 同名多条（库里历史重复条目）：优先正常条目（only_have=0）→ 积分高 → id 小
            ps_sorted = sorted(ps, key=lambda p: (
                0 if int(p.get("only_have") or 0) == 0 else 1,
                -(int(p.get("score") or 0)),
                int(p.get("id") or 0),
            ))
            try:
                pid = int(ps_sorted[0].get("id") or 0)
            except Exception:
                pid = 0
            if not pid:
                continue
            add.add(pid)
            dl.discard(pid)
            new_ids.append(pid)
            new_names.append(nm)
        changed = bool(new_ids)
        if changed:
            ent["add"] = add
            ent["del"] = dl
            mp[rk] = ent
            if not getattr(self, "no_save", False):
                try:
                    _host_mod().pet_tool.save_manual_all(mp)
                    self._sync_schedule_push()
                except Exception:
                    pass
        self._pet_refresh()

        rlabel = self._pet_role_label(rk)
        rec_hist = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ts": int(time.time()),
            "role_key": rk,
            "role_name": rlabel,
            "new_ids": list(new_ids),
            "new_names": list(new_names),
            "recognized": len(names),
            "already_owned": already,
            "unmatched": list(unmatched),
            "undone": False,
        }
        if changed:
            try:
                hist = self._pet_ocr_records()
                hist.append(rec_hist)
                if not getattr(self, "no_save", False):
                    _host_mod().pet_tool.save_ocr_history(hist)
            except Exception:
                pass

        # 保存最近一次识别结果，方便排查（不含截图）
        try:
            out_dir = _host_mod().pet_tool.pet_owned_path().parent
            rec = {
                "generated_at": rec_hist["at"],
                "role_key": rk,
                "role_name": rlabel,
                "recognized": len(names),
                "new_marked": len(new_ids),
                "new_names": new_names,
                "new_ids": list(new_ids),
                "already_owned": already,
                "unmatched": unmatched,
                "stats": stats,
                "pets": payload.get("pets") or {},
            }
            q = getattr(self, "_pet_ocr_mod", None)
            if q is not None:
                q.write_json_atomic(out_dir / "pet_ocr_last.json", rec)
        except Exception:
            pass

        # 结果提示：明确写入目标角色；可当场「保留写入」或「撤销本次写入」
        lines = ["识别到已获得宠物 %d 只。" % len(names)]
        if names:
            tail = "本次新标记拥有 %d 只，此前已拥有 %d 只。" % (len(new_ids), already)
            if unmatched:
                tail += "（未在宠物库匹配到 %d 条：%s）" % (
                    len(unmatched), "、".join(unmatched[:8]))
            lines.append(tail)
        else:
            lines.append("没有识别到已获得宠物：请确认游戏内宠物秘鉴已筛选「已获得」、"
                         "框选区域包含图标和名字，识别期间滚动列表。")
        if stats:
            lines.append("处理 %d 帧 · 候选框 %d · 命中卡片 %d 次 · 跳过非已获得 %d 次" % (
                stats.get("processed", 0), stats.get("cands", 0),
                stats.get("cards", 0), stats.get("non_owned", 0)))
        if stats.get("debug_saved"):
            lines.append("调试画面已保存：%s" % (_host_mod().pet_tool.pet_owned_path().parent / "pet_ocr_debug.jpg"))
        try:
            dlg = _host_mod().PetOcrResultDialog(
                self, rlabel, lines, can_undo=bool(new_ids),
                keep_text=("保留写入" if new_ids else "知道了"))
            dlg.exec()
            if dlg.undo:
                self._pet_ocr_undo_record(rec_hist)
                try:
                    _host_mod().MessageDialog(
                        self, "已撤销本次写入",
                        "已从角色「%s」的已拥有手动记录中移除本次新增的 %d 只宠物；"
                        "此前的手动标记和通过成就反推的拥有状态都保留。" % (rlabel, len(new_ids)),
                        "ok").exec()
                except Exception:
                    pass
        except Exception:
            pass
