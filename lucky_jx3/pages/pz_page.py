# -*- coding: utf-8 -*-
"""配装计算器与对比页面 Mixin（拆分自 jx3_keymover.py）。"""
import html
import os
import re
import time

from PySide6.QtCore import QPoint
from PySide6.QtCore import QRectF
from PySide6.QtCore import QSize
from PySide6.QtCore import QTimer
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtGui import QDesktopServices
from PySide6.QtGui import QFont
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import QImage
from PySide6.QtGui import QPainter
from PySide6.QtGui import QPainterPath
from PySide6.QtGui import QPen
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from PySide6.QtWidgets import QFrame
from PySide6.QtWidgets import QHBoxLayout
from PySide6.QtWidgets import QLabel
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtWidgets import QPushButton
from PySide6.QtWidgets import QSizePolicy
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


class PzPageMixin:
    """MainWindow PzPageMixin 方法集合。"""

    def _cmp_role_name(self, role):
        return str((role or {}).get("name") or (role or {}).get("jx3id") or "未命名")

    def _cmp_primary_jid(self):
        r = getattr(self, "box_role", None) or {}
        jid = str(r.get("jx3id") or "")
        if jid:
            return jid
        roles = getattr(self, "box_roles", None) or []
        act = int(getattr(getattr(self, "role_wall", None), "active", 0) or 0)
        if 0 <= act < len(roles):
            return str(roles[act].get("jx3id") or "")
        return ""

    def _cmp_chip_qss(self, checked):
        if _host_mod().LIGHT_UI["on"]:
            if checked:
                return ("QPushButton{background:#5B554C;border:1px solid #5B554C;"
                        "border-radius:8px;color:#F7F4ED;font-size:11px;font-weight:600;"
                        "padding:0 10px;height:26px;min-height:26px;max-height:26px;}")
            return ("QPushButton{background:#EFEBE3;border:1px solid rgba(22,19,15,0.12);"
                    "border-radius:8px;color:#4E473E;font-size:11px;font-weight:600;"
                    "padding:0 10px;height:26px;min-height:26px;max-height:26px;}"
                    "QPushButton:hover{background:#E6E0D5;"
                    "border-color:rgba(22,19,15,0.22);}")
        if checked:
            return ("QPushButton{color:#21180A;background:qlineargradient(x1:0,y1:0,x2:0,y2:1,"
                    "stop:0 #EFD493,stop:1 #C9A24E);"
                    "border:1px solid rgba(217,185,106,0.90);"
                    "border-radius:8px;font-size:11px;font-weight:700;"
                    "padding:0 10px;height:26px;min-height:26px;max-height:26px;}")
        return ("QPushButton{color:#8C97AB;background:rgba(255,255,255,0.045);"
                "border:1px solid rgba(255,255,255,0.07);border-radius:8px;"
                "font-size:11px;font-weight:600;"
                "padding:0 10px;height:26px;min-height:26px;max-height:26px;}"
                "QPushButton:hover{color:#EAF0FA;background:rgba(255,255,255,0.09);}")

    def _cmp_sync_roles(self, reset_state=False):
        """对齐当前角色列表：当前角色排第一，其余按角色顺序补到最多 4 个。

        取消勾选的角色记在 cfg["cmp_roles_off"] 里，下次进来保持原样。
        """
        roles = getattr(self, "box_roles", None) or []
        byid = {str(r.get("jx3id") or ""): r for r in roles}
        primary = self._cmp_primary_jid()
        if primary and primary not in byid:
            primary = ""
        if not primary and roles:
            primary = str(roles[0].get("jx3id") or "")
        off = set(str(x) for x in (self.cfg.get("cmp_roles_off") or []))
        sel = [primary] if primary else []
        for r in roles:
            j = str(r.get("jx3id") or "")
            if not j or j in sel or j in off:
                continue
            if len(sel) >= _host_mod().CMP_MAX_ROLES:
                break
            sel.append(j)
        self.cmp_roles_sel = sel
        prev_primary = getattr(self, "_cmp_last_primary", None)
        self._cmp_last_primary = primary
        if prev_primary is not None and prev_primary != primary:
            reset_state = True      # 换了主角色，按角色筛的状态项重新指向，先回「显示全部」
        self._cmp_rebuild_chips()
        self._cmp_rebuild_state_combo(reset=reset_state)

    def _cmp_rebuild_chips(self):
        box = getattr(self, "cmp_chip_box", None)
        if box is None:
            return
        while box.count():
            it = box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cmp_chip_btns = {}
        primary = self._cmp_primary_jid()
        sel = set(self.cmp_roles_sel or [])
        for role in (getattr(self, "box_roles", None) or []):
            jid = str(role.get("jx3id") or "")
            if not jid:
                continue
            is_primary = (jid == primary)
            nm = self._cmp_role_name(role)
            b = QPushButton((nm + " · 当前") if is_primary else nm)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(26)
            b.setChecked(jid in sel)
            b.setStyleSheet(self._cmp_chip_qss(jid in sel))
            b.setToolTip("当前角色固定参与对比" if is_primary else
                         ("点掉就不参与对比" if jid in sel else "点一下加入对比（最多 4 个）"))
            b.clicked.connect(lambda _=False, j=jid: self._cmp_chip_clicked(j))
            box.addWidget(b)
            self._cmp_chip_btns[jid] = b
        box.addStretch(1)

    def _cmp_chip_clicked(self, jid):
        primary = self._cmp_primary_jid()
        if jid == primary:
            self._cmp_rebuild_chips()       # 当前角色不能取消，恢复选中态
            return
        off = set(str(x) for x in (self.cfg.get("cmp_roles_off") or []))
        if jid in off:
            if len(self.cmp_roles_sel or []) >= _host_mod().CMP_MAX_ROLES:
                self.lb_cmp_hint.setText(f"最多 {_host_mod().CMP_MAX_ROLES} 个角色，先点掉一个再选")
                QTimer.singleShot(2600, self._cmp_reset_hint)
                self._cmp_rebuild_chips()
                return
            off.discard(jid)
        else:
            off.add(jid)
        self.cfg["cmp_roles_off"] = sorted(off)
        self._save_cfg()
        self._cmp_sync_roles(reset_state=True)
        self._cmp_refresh()
        self._cmp_fetch_missing()

    def _cmp_reset_hint(self):
        lb = getattr(self, "lb_cmp_hint", None)
        if lb is not None:
            lb.setText("当前角色固定参与 · 最多 4 个")

    def _cmp_rebuild_state_combo(self, reset=False):
        cmb = getattr(self, "cmp_cmb_state", None)
        if cmb is None:
            return
        cur = "all" if reset else str(cmb.currentData() or "all")
        roles = getattr(self, "box_roles", None) or []
        byid = {str(r.get("jx3id") or ""): r for r in roles}
        sel = [jid for jid in (self.cmp_roles_sel or []) if jid in byid]
        cmb.blockSignals(True)
        cmb.clear()
        cmb.addItem("显示全部", "all")
        cmb.addItem("共同未完成", "none")
        cmb.addItem("全员已完成", "all_done")
        for i, jid in enumerate(sel):
            nm = self._cmp_role_name(byid[jid])
            cmb.addItem(f"{nm} · 已完成", f"r{i}_done")
            cmb.addItem(f"{nm} · 未完成", f"r{i}_undone")
        idx = cmb.findData(cur)
        cmb.setCurrentIndex(idx if idx >= 0 else 0)
        cmb.blockSignals(False)
        _host_mod().combo_fit_popup(cmb)

    def _cmp_done_for(self, jid):
        jid = str(jid or "")
        if not jid:
            return set()
        if jid == self._cmp_primary_jid():
            d = getattr(self, "box_done", None)
            if d:
                return d
            return self.box_role_done.get(jid) or set()
        return self.box_role_done.get(jid) or set()

    def _cmp_sel_roles(self):
        roles = getattr(self, "box_roles", None) or []
        byid = {str(r.get("jx3id") or ""): r for r in roles}
        out = []
        for jid in (self.cmp_roles_sel or []):
            if jid in byid:
                out.append((jid, byid[jid], self._cmp_done_for(jid)))
        return out

    def _cmp_fetch_missing(self):
        """选中角色里还没拿到已同步成就的，后台补读一次（魔盒免费接口，一号一次）"""
        tok = getattr(self, "box_token", "") or ""
        if not tok or tok == "demo":
            return
        primary = self._cmp_primary_jid()
        for jid in (self.cmp_roles_sel or []):
            if not jid or jid == primary:
                continue
            if jid in self.box_role_done:
                continue
            try:
                self._box_stats_one(jid)
            except Exception:
                pass

    def _cmp_enter(self):
        if not hasattr(self, "cmp_cards"):
            return
        self._cmp_sync_roles()
        self._cmp_refresh()
        self._cmp_fetch_missing()

    def _cmp_on_data(self):
        """成就库 / 角色已完成成就更新后，对比页开着就重算"""
        if not hasattr(self, "cmp_cards"):
            return
        if getattr(self, "box_cur_page", 0) != 3:
            return
        try:
            self._cmp_sync_roles()
            self._cmp_refresh()
            self._cmp_fetch_missing()
        except Exception:
            pass

    def _cmp_refresh(self):
        if not hasattr(self, "cmp_cards"):
            return
        items = getattr(self, "box_items", None) or []
        self._cmp_universe = [it for it in items if self._in_total(it)]
        self._cmp_fill_scenes()
        self._cmp_rebuild_cats()
        self._cmp_apply_filter()

    def _cmp_fill_scenes(self):
        cmb = getattr(self, "cmp_cmb_scene", None)
        if cmb is None:
            return
        cur = cmb.currentData()
        names = sorted({_host_mod().ach_item_scene(it)
                        for it in (self._cmp_universe or []) if _host_mod().ach_item_scene(it)})
        cmb.blockSignals(True)
        cmb.clear()
        cmb.addItem("全部地图", "")
        for nm in names:
            cmb.addItem(nm, nm)
        i = cmb.findData(cur)
        cmb.setCurrentIndex(max(0, i))
        cmb.blockSignals(False)
        cmb.setEnabled(bool(names))
        cmb.update()

    def _cmp_cat_scope_ids(self, cid, sub=""):
        if not cid:
            return None
        if sub:
            return set(((self.box_details or {}).get(cid) or {}).get(sub) or ())
        return set((self.box_catset or {}).get(cid) or ())

    def _cmp_add_cat_row(self, cid, name, done, total, kind="cat",
                         expanded=False, has_subs=False, parent=""):
        item = QListWidgetItem()
        item.setData(Qt.UserRole, {"id": cid, "name": name, "done": done,
                                   "total": total, "kind": kind,
                                   "expanded": expanded, "has_subs": has_subs,
                                   "parent": parent})
        d = _host_mod().AchCatDelegate
        item.setSizeHint(QSize(0, d.SUB_H if kind == "sub" else d.ROW_H))
        self.cmp_cats.addItem(item)

    def _cmp_rebuild_cats(self):
        lw = getattr(self, "cmp_cats", None)
        if lw is None:
            return
        self._cmp_filling = True
        lw.blockSignals(True)
        lw.clear()
        universe = getattr(self, "_cmp_universe", None) or []
        uset = {it["id"] for it in universe}
        primary = self._cmp_primary_jid()
        done = self._cmp_done_for(primary) if primary else set()
        done_n = sum(1 for it in universe if it["id"] in done)
        self._cmp_add_cat_row("", "全部成就", done_n, len(universe), "all")
        cats = []
        for cid, ids in (self.box_catset or {}).items():
            scoped = set(ids) & uset
            if scoped:
                cats.append((cid, scoped))
        cats.sort(key=lambda p: self.box_order.get(p[0], _host_mod()._int_key(p[0])))
        for cid, ids in cats:
            sub_names = {}
            subs = []
            for key, sub_ids in ((self.box_details or {}).get(cid) or {}).items():
                if key == "__subs__":
                    continue
                si = set(sub_ids) & uset
                if si:
                    subs.append((key, si))
            for s in (((self.box_details or {}).get(cid) or {}).get("__subs__") or []):
                if isinstance(s, (tuple, list)) and s:
                    sub_names[str(s[0])] = str(s[1] if len(s) > 1 else s[0])
            exp = cid in (self.cmp_expanded or set())
            self._cmp_add_cat_row(cid, self.box_catname.get(cid, cid),
                                  sum(1 for aid in ids if aid in done), len(ids),
                                  "cat", expanded=exp, has_subs=bool(subs))
            if exp:
                for key, si in subs:
                    self._cmp_add_cat_row(key, sub_names.get(key) or key,
                                          sum(1 for aid in si if aid in done), len(si),
                                          "sub", parent=cid)
        lw.blockSignals(False)
        self._cmp_filling = False
        want_id = self.cmp_sub or self.cmp_cat
        want_kind = "sub" if self.cmp_sub else ("all" if not self.cmp_cat else "cat")
        row = 0
        for i in range(lw.count()):
            d = lw.item(i).data(Qt.UserRole) or {}
            if d.get("id") == want_id and d.get("kind") == want_kind:
                row = i
                break
        lw.blockSignals(True)
        lw.setCurrentRow(row)
        lw.blockSignals(False)

    def _cmp_cat_changed(self, row):
        if getattr(self, "_cmp_filling", False) or row < 0:
            return
        it = self.cmp_cats.item(row)
        if it is None:
            return
        d = it.data(Qt.UserRole) or {}
        kind = d.get("kind")
        if kind == "hint":
            return
        if kind == "sub":
            self.cmp_cat = str(d.get("parent") or "")
            self.cmp_sub = str(d.get("id") or "")
        else:
            self.cmp_cat = str(d.get("id") or "")
            self.cmp_sub = ""
        self._cmp_apply_filter()

    def _cmp_cat_clicked(self, item):
        """点一级分类 = 展开/收起子分类（和成就页一样）"""
        d = item.data(Qt.UserRole) or {}
        if d.get("kind") != "cat" or not d.get("has_subs"):
            return
        cid = str(d.get("id") or "")
        if not cid:
            return
        exp = getattr(self, "cmp_expanded", None)
        if exp is None:
            exp = self.cmp_expanded = set()
        if cid in exp:
            exp.discard(cid)
        else:
            exp.add(cid)
        self._cmp_rebuild_cats()

    def _cmp_reset(self):
        for w in (getattr(self, "ed_cmp_search", None),):
            if w is not None:
                w.blockSignals(True)
                w.clear()
                w.blockSignals(False)
        cmb = getattr(self, "cmp_cmb_scene", None)
        if cmb is not None:
            cmb.blockSignals(True)
            cmb.setCurrentIndex(0)
            cmb.blockSignals(False)
        st = getattr(self, "cmp_cmb_state", None)
        if st is not None:
            st.blockSignals(True)
            st.setCurrentIndex(0)
            st.blockSignals(False)
        self.cmp_cat = ""
        self.cmp_sub = ""
        self.cmp_expanded = set()
        self._cmp_rebuild_cats()
        self._cmp_apply_filter()

    def _cmp_card_clicked(self, idx):
        row = idx.data(Qt.UserRole) or {}
        aid = row.get("id")
        if aid:
            self._open_ach_detail(aid)

    def _cmp_role_global(self, done, ptmap):
        """全库口径：完成条数 / 总条数 / 资历（库内点数 + 隐藏成就点）"""
        universe = getattr(self, "_cmp_universe", None) or []
        total = len(universe)
        done_n = sum(1 for it in universe if it["id"] in done)
        pts = sum(int(ptmap.get(a, 0)) for a in done)
        lib = ptmap
        hid = getattr(self, "box_hidden", {}) or {}
        pts += sum(int(p) for a, p in hid.items() if a in done and a not in lib)
        pct = (done_n / float(total)) if total else 0.0
        return done_n, total, pts, pct

    def _cmp_stat_set(self, msg=""):
        """对比页状态小字：空串直接隐藏，不占位"""
        lb = getattr(self, "lb_cmp_stat", None)
        if lb is None:
            return
        lb.setText(msg or "")
        lb.setVisible(bool(msg))

    def _cmp_set_empty(self, msg):
        model = getattr(self, "cmp_model", None)
        if model is None:
            return
        self.cmp_header.set_cols([])
        self.cmp_delegate.ncols = max(1, len(self.cmp_roles_sel or []))
        model.set_rows([])
        self._cmp_stat_set(msg)

    def _cmp_apply_filter(self):
        model = getattr(self, "cmp_model", None)
        if model is None:
            return
        items = getattr(self, "box_items", None) or []
        if not items:
            self._cmp_set_empty("先在「角色信息」页连接魔盒读到成就后，才能对比")
            return
        universe = getattr(self, "_cmp_universe", None) or []
        if not universe:
            universe = self._cmp_universe = [it for it in items if self._in_total(it)]
        sel = self._cmp_sel_roles()
        if not sel:
            self._cmp_set_empty("没有可对比的角色")
            return
        ptmap = {it["id"]: int(it.get("point") or 0) for it in items}

        # 1) 分类 / 地图 / 关键词范围（不看状态筛选，用来算交叉统计和短板）
        scoped = universe
        if self.cmp_cat:
            sids = self._cmp_cat_scope_ids(self.cmp_cat, self.cmp_sub)
            if sids is not None:
                scoped = [it for it in scoped if it["id"] in sids]
        scene = str(self.cmp_cmb_scene.currentData() or "")
        if scene:
            scoped = [it for it in scoped if _host_mod().ach_item_scene(it) == scene]
        kw = self.ed_cmp_search.text().strip().lower()
        if kw:
            scoped = [it for it in scoped
                      if kw in str(it.get("name") or "").lower()
                      or kw in str(it.get("desc") or "").lower()]

        # 2) 状态筛选：共同未完成 / 全员已完成 / 某角色已完成或未完成
        st = str(self.cmp_cmb_state.currentData() or "all")
        dones = [d for _, _, d in sel]
        rows = []
        for it in scoped:
            aid = it["id"]
            flags = [aid in d for d in dones]
            if st == "none":
                if any(flags):
                    continue
            elif st == "all_done":
                if not all(flags):
                    continue
            elif st.startswith("r"):
                try:
                    ri_s, mode = st[1:].split("_", 1)
                    ri = int(ri_s)
                except Exception:
                    ri, mode = -1, ""
                if 0 <= ri < len(flags):
                    if mode == "done" and not flags[ri]:
                        continue
                    if mode == "undone" and flags[ri]:
                        continue
            rows.append({"id": aid, "name": it.get("name") or "",
                         "desc": it.get("desc") or "",
                         "point": int(it.get("point") or 0),
                         "icon": it.get("icon") or 0, "done": flags})
        rows.sort(key=lambda r: (-r["point"], r["id"]))

        # 3) 表头：角色名 + 全库完成度
        n = len(sel)
        self.cmp_delegate.ncols = n
        cols = []
        for _jid, role, done in sel:
            _dn, _tot, _pts, pct = self._cmp_role_global(done, ptmap)
            cols.append((self._cmp_role_name(role),
                         ("%.1f%%" % (pct * 100)) if _tot else "—"))
        self.cmp_header.set_cols(cols)

        self.cmp_cards.setUpdatesEnabled(False)
        model.set_rows(rows)
        self.cmp_cards.setUpdatesEnabled(True)
        self.cmp_cards.scrollToTop()

        # 4) 状态小字：不再显示「范围/匹配」计数，只在亲友角色还在补读时提示
        primary = self._cmp_primary_jid()
        missing = [self._cmp_role_name(role) for jid, role, _d in sel
                   if jid != primary and jid not in self.box_role_done]
        self._cmp_stat_set(
            ("正在补读 " + "、".join(missing[:2]) + " 的成就…") if missing else "")

    @staticmethod
    def _pz_round_icon(pm, radius=6):
        """把装备图标四角裁成圆角。

        QLabel 的 QSS `border-radius` 只裁画在控件上的边框，不裁 setPixmap 贴上去
        的图本身——游戏图标自带紫边黑底方块，四角就露成直角。这里在像素层面按
        圆角路径裁一次，四角透明，和 QSS 那条 6px 圆角边框正好对上。
        """
        if pm is None or pm.isNull():
            return pm
        dpr = pm.devicePixelRatio() or 1.0
        w, h = pm.width(), pm.height()
        out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        r = radius * dpr
        path.addRoundedRect(QRectF(0, 0, w, h), r, r)
        p.setClipPath(path)
        # QPainter 会按 pixmap 的 devicePixelRatio 把它当逻辑尺寸画：
        # dpr=3 的 102x102 图只会被画成 34x34，剩下 2/3 画布是透明的，
        # 于是图标缩在左上角。临时把副本 dpr 复位成 1，按物理像素画满画布。
        src = QPixmap(pm)
        src.setDevicePixelRatio(1.0)
        p.drawPixmap(0, 0, src)
        p.end()
        res = QPixmap.fromImage(out)
        res.setDevicePixelRatio(dpr)
        return res

    @staticmethod
    def _pz_gold_edge(pm, color="#F020E0"):
        """满精炼装备：叠加魔盒真实的品红品质框 + 金色祥云角饰。

        2026-11-30：不再用代码画直线 L 形包角（用户明确指出那是瞎画）。
        角饰改为从魔盒配装器真实截图提取的祥云纹素材
        `jcl_data/decor/gold_corner_overlay.png`（透明底，左上 + 右下角），
        品质框用品红细线（魔盒同款 rgb(240,32,224)）。
        """
        if pm is None or pm.isNull():
            return pm
        dpr = pm.devicePixelRatio() or 1.0
        w, h = pm.width(), pm.height()
        out = pm.toImage().convertToFormat(QImage.Format_ARGB32)

        # ① 魔盒真实祥云角饰：纯像素 alpha 合成，绕开 QPainter 在 Premultiplied
        #    目标 / dpr 缩放下贴边角饰丢失的问题（实测 drawPixmap/drawImage 都会
        #    让右下角饰消失）。这里逐点做 source-over，完全可控。
        overlay = ""
        try:
            if _host_mod().jcl_calc:
                overlay = os.path.join(_host_mod().jcl_calc.data_dir(), "decor",
                                       "gold_corner_overlay_400.png")
        except Exception:
            overlay = ""
        if overlay and os.path.isfile(overlay):
            deco = QImage(overlay).convertToFormat(QImage.Format_ARGB32)
            if not deco.isNull():
                deco = deco.scaled(w, h, Qt.IgnoreAspectRatio,
                                   Qt.SmoothTransformation)
                buf = bytearray(out.bits())       # ARGB32 内存序：B G R A
                dbf = bytes(deco.constBits())
                for i in range(0, min(len(buf), len(dbf)), 4):
                    a = dbf[i + 3]
                    if not a:
                        continue
                    if a == 255:
                        buf[i] = dbf[i]; buf[i+1] = dbf[i+1]
                        buf[i+2] = dbf[i+2]; buf[i+3] = 255
                    else:
                        ia = 255 - a
                        for c in (0, 1, 2):
                            buf[i+c] = (dbf[i+c]*a + buf[i+c]*ia) // 255
                        buf[i+3] = max(buf[i+3], a)
                out = QImage(bytes(buf), w, h, QImage.Format_ARGB32).copy()

        # ② 品红品质框（贴在图标内侧，魔盒同款）
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing, True)
        frame = QColor(color)
        frame.setAlpha(230)
        pen = QPen(frame, max(1.0, 1.0 * dpr))
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        off = 0.5 * dpr
        p.drawRoundedRect(QRectF(off, off, w - off * 2 - 1, h - off * 2 - 1),
                          6 * dpr, 6 * dpr)
        p.end()

        res = QPixmap.fromImage(out)
        res.setDevicePixelRatio(dpr)
        return res

    def _pz_pixmap(self, icon_id, size, gold=False):
        try:
            iid = int(icon_id or 0)
        except (TypeError, ValueError):
            iid = 0
        key = (iid, int(size), bool(gold))
        cache = _host_mod().MainWindow._PZ_PM_CACHE
        if key in cache:
            return cache[key]
        pm = None
        if iid:
            src = None
            p = _host_mod().jcl_calc.icon_path(iid) if _host_mod().jcl_calc else ""
            if p:
                src = QPixmap(p)
                if src.isNull():
                    src = None
            if src is None:
                # 内置图库没有这张（新装备 IconID 常对不上）：查在线补图缓存，
                # 没有就排队从魔盒 CDN 下载，下次重画时命中磁盘缓存。
                online = getattr(self, "equip_icons", None)
                if online is not None:
                    src = online.get(iid)
            if src is not None:
                # 固定 3x 超采样：不再跟屏幕 DPR 挂钩。175% 屏上按 DPR 缩放
                # 再 setDevicePixelRatio 会让图标只占格子左上角一小块；固定
                # 物理 3x + dpr=3 时逻辑尺寸恒等于 size，任何缩放下都填满格子。
                _ss = 3.0
                pm = src.scaled(int(size * _ss), int(size * _ss),
                                Qt.KeepAspectRatio, Qt.SmoothTransformation)
                pm.setDevicePixelRatio(_ss)
                # 四角裁圆角，和 pzEqIcon 的 6px QSS 边框对齐
                pm = self._pz_round_icon(pm, 6)
                # 满精炼（按装备自身 MaxStrengthLevel）加魔盒同款金色包角
                if gold:
                    pm = self._pz_gold_edge(pm)
        cache[key] = pm
        return pm

    def _pz_stone_pixmap(self, icon_id, size, level=0):
        """五行石图标：本地透明底 → 在线图标缓存 → 按等级兜底 → 通用五行石。

        2026-12-11：在线查询里 mountDiamond 给的 iconId 常常本地图库没有
        （内置只收了 7526/7528/7529 三档），原来直接返回 None → 界面画一个裸
        "·"，看着像坏格。现在多级兜底，永远给一枚能认的五行石图标。
        """
        try:
            iid = int(icon_id or 0)
        except (TypeError, ValueError):
            iid = 0
        try:
            lv = int(level or 0)
        except (TypeError, ValueError):
            lv = 0
        key = ("stone", iid, int(size), lv)
        cache = _host_mod().MainWindow._PZ_PM_CACHE
        if key in cache:
            return cache[key]

        def _pm_from(i):
            """图标 ID → 透明底/原图 QPixmap（按屏幕 DPR 缩放）。"""
            if not i or not _host_mod().jcl_calc:
                return None
            src_path = _host_mod().jcl_calc.icon_path(i)
            if not src_path:
                return None
            # 透明底图命名 stone_<icon_id>.png（与带深色方块的原图分开存）
            _dir = os.path.dirname(src_path)
            nobg = os.path.join(_dir, f"stone_{i}.png")
            p = nobg if os.path.isfile(nobg) else src_path
            src = QPixmap(p)
            if src.isNull():
                return None
            dpr = 1.0
            scr = QGuiApplication.primaryScreen()
            if scr:
                dpr = scr.devicePixelRatio() or 1.0
            out = src.scaled(int(size * dpr), int(size * dpr),
                             Qt.KeepAspectRatio, Qt.SmoothTransformation)
            out.setDevicePixelRatio(dpr)
            return out

        pm = _pm_from(iid)
        # 本地没有：查在线图标缓存（无则排队下载，下次重画命中磁盘缓存）
        if pm is None and iid:
            online = getattr(self, "equip_icons", None)
            if online is not None:
                src = online.get(iid)
                if src is not None:
                    dpr = 1.0
                    scr = QGuiApplication.primaryScreen()
                    if scr:
                        dpr = scr.devicePixelRatio() or 1.0
                    pm = src.scaled(int(size * dpr), int(size * dpr),
                                    Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    pm.setDevicePixelRatio(dpr)
        # 还没有：按等级用本地三档五行石兜底（4级→7526 / 5-6→7528 / 7+→7529）
        if pm is None and lv:
            fb = 7526 if lv <= 4 else (7528 if lv <= 6 else 7529)
            pm = _pm_from(fb)
        # 最后兜底：通用七级五行石，绝不再画裸 "·"
        if pm is None:
            pm = _pm_from(7529)
        cache[key] = pm
        return pm

    def _pz_ench_pixmap(self, tag, size):
        """魔盒同款固定附魔图标：小附魔绿眼、大附魔橙红眼（不用装备自带图标）。"""
        if not _host_mod().jcl_calc:
            return None
        p = os.path.join(_host_mod().jcl_calc.data_dir(), "icons",
                         "ench_small.png" if tag == "小" else "ench_big.png")
        key = (p, int(size))
        cache = _host_mod().MainWindow._PZ_PM_CACHE
        if key in cache:
            return cache[key]
        pm = None
        src = QPixmap(p)
        if not src.isNull():
            dpr = 1.0
            scr = QGuiApplication.primaryScreen()
            if scr:
                dpr = scr.devicePixelRatio() or 1.0
            pm = src.scaled(int(size * dpr), int(size * dpr),
                            Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
        cache[key] = pm
        return pm

    def _pz_school_pixmap(self, force, size=38, kind="school"):
        """门派徽标 / 心法图标（官方原图 48×48）。

        kind="school" 读 school_icons/<门派>.png（门派徽标），
        kind="xinfa"  读 xinfa_icons/<心法ID>.png（心法图标，如 10698=孤锋诀）。
        配装页属性卡头部写的是心法名，必须用 kind="xinfa"，不能用门派徽标顶替。

        优先读各自的 `clean2x/`（离线 2× 重采样的 96×96 版）：徽标要占 40 逻辑 px，
        175% 缩放下是 70 物理 px，从 48 放大必然发糊；从 96 缩下来就锐了。2x 版先
        按 alpha 反预乘再分别放大 RGB/A、最后预乘回去，所以边缘不会渗灰。退而求
        其次读 `clean/`（去底 48×48），都没有才用原图裁圆角，避免黑方块。
        """
        key = (kind, str(force or ""), int(size))
        cache = _host_mod().MainWindow._PZ_PM_CACHE
        if key in cache:
            return cache[key]
        pm = None
        if kind == "xinfa":
            path = _host_mod()._xinfa_icon_path(force)
        else:
            path = _host_mod()._school_icon_path(force) if force else None
        if path:
            base = os.path.basename(path)
            root = os.path.dirname(path)
            big = os.path.join(root, "clean2x", base)
            if os.path.isfile(big):
                cleaned, cut = big, False
            else:
                cleaned = os.path.join(root, "clean", base)
                cut = not os.path.isfile(cleaned)
            if not cut:
                path = cleaned
            src = QPixmap(path)
            if not src.isNull():
                dpr = 1.0
                scr = QGuiApplication.primaryScreen()
                if scr:
                    dpr = scr.devicePixelRatio() or 1.0
                n = max(1, int(round(size * dpr)))
                pm = src.scaled(n, n, Qt.KeepAspectRatio,
                                Qt.SmoothTransformation)
                if cut:                       # 原图是实底，收成圆角徽章
                    mask = QPixmap(pm.size())
                    mask.fill(Qt.transparent)
                    mp = QPainter(mask)
                    mp.setRenderHint(QPainter.Antialiasing, True)
                    mp.setBrush(QColor(0, 0, 0))
                    mp.setPen(Qt.NoPen)
                    mp.drawRoundedRect(QRectF(0, 0, n, n),
                                       n * 0.22, n * 0.22)
                    mp.end()
                    out = QPixmap(pm.size())
                    out.fill(Qt.transparent)
                    op = QPainter(out)
                    op.drawPixmap(0, 0, pm)
                    op.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                    op.drawPixmap(0, 0, mask)
                    op.end()
                    pm = out
                pm.setDevicePixelRatio(dpr)
        cache[key] = pm
        return pm

    def _build_page_pz(self):
        self.pz_roles = []
        self.pz_suits = []
        self.pz_cur = None
        self.pz_eng = None
        # 数据来源：local=本机茗伊快照（免费）/ api=JX3API 在线（1 次额度）
        self.pz_src = str(self.cfg.get("pz_src") or "local")
        if self.pz_src not in ("local", "api"):
            self.pz_src = "local"
        self.pz_api_role = None      # {"name","server"}：在线模式查的是谁
        self.pz_api_cache = {}       # (name,server) -> (data, 取回时间)，同角色不重复花额度
        self.pz_api_worker = None
        # 在线装备的权威详情（图标 ID / tooltip 原文）按 tabIndex 从魔盒免费接口拿，
        # 不查本机茗伊库 —— 本机库是另一个角色的数据，拿它兜底必然串号（拂照→饮欢）。
        self.pz_api_box_eq = {}      # tabIndex -> 魔盒装备详情
        self.pz_api_box_worker = None
        self.pz_api_set_defs = {}    # setId -> 套装 5 部位定义（部位→两档品级名）
        self._pz_api_from_jump = False
        pg = QWidget()
        # 装备详情浮层的父控件（浮层贴行显示，点别处收起）
        self.pz_page = pg
        v = QVBoxLayout(pg)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(8)
        # 顶部工具条（选角色/套装/心法 + 刷新）——复刻面板之外的功能控件
        bar = QFrame(); bar.setObjectName('setCard'); bar.setFixedHeight(46)
        bh = QHBoxLayout(bar); bh.setContentsMargins(12,0,12,0); bh.setSpacing(8)
        # 数据来源：本机＝茗伊快照（不花钱）；在线＝JX3API，一次 1 次额度
        cap_src = QLabel('数据来源'); cap_src.setObjectName('setCardTitle')
        bh.addWidget(cap_src)
        self.pz_sel_src = _host_mod().SelectBox([("local", "本机", None),
                                    ("api", "在线", None)], width=84)
        self.pz_sel_src.setToolTip(
            "本机：读茗伊装备快照；在线：向 JX3API 查（每次 1 次额度）")
        self.pz_sel_src.set_value(self.pz_src)
        bh.addWidget(self.pz_sel_src)
        self.pz_sel_src.changed.connect(lambda k: self._pz_on_src(k))
        cap = QLabel('角色'); cap.setObjectName('setCardTitle'); bh.addWidget(cap)
        self.pz_sel_role = _host_mod().SelectBox([], width=170); bh.addWidget(self.pz_sel_role)
        self.pz_sel_suit = _host_mod().SelectBox([], width=104); bh.addWidget(self.pz_sel_suit)
        items = [(k, (_host_mod().jcl_calc.MOUNT_NAMES.get(k,'x') if _host_mod().jcl_calc else 'x'), None)
                 for k in sorted((_host_mod().jcl_calc.MOUNT_NAMES if _host_mod().jcl_calc else {}))]
        self.pz_sel_mount = _host_mod().SelectBox(items, width=104); bh.addWidget(self.pz_sel_mount)
        for _sb in (self.pz_sel_src, self.pz_sel_role, self.pz_sel_suit, self.pz_sel_mount):
            _sb.setFixedHeight(30)
            _sb.setStyleSheet(
                "QPushButton#selectBox{padding:0;height:28px;min-height:28px;max-height:28px;}")
        # 信号用 lambda 转发，避免自定义 Signal 直接连 bound method 时
        # 在本机 PySide6 下触发 shiboken 的段错误（见 _pz_* 方法）
        self.pz_sel_role.changed.connect(lambda k: self._pz_on_role(k))
        self.pz_sel_suit.changed.connect(lambda k: self._pz_on_suit(k))
        self.pz_sel_mount.changed.connect(lambda k: self._pz_on_mount(k))
        bh.addStretch(1)
        self.pz_lb_state = QLabel(''); self.pz_lb_state.setObjectName('hint'); bh.addWidget(self.pz_lb_state)
        btn = _host_mod().SolidPillButton('刷新') if _host_mod().INK_UI['on'] else QPushButton('刷新')
        btn.setObjectName('pzBtn'); btn.setFixedHeight(28)
        self.pz_btn_refresh = btn
        btn.clicked.connect(lambda: (self._pz_refresh(api_force=True),
                                     self._pz_flash(btn, '已刷新')))
        bh.addWidget(btn)
        # 导出配装码：按魔盒「数据版」格式生成，粘进配装器就能还原这套装备
        btn_exp = _host_mod().SolidPillButton('导出配装码') if _host_mod().INK_UI['on'] else QPushButton('导出配装码')
        btn_exp.setObjectName('pzBtn'); btn_exp.setFixedHeight(28)
        self.pz_btn_export = btn_exp
        btn_exp.clicked.connect(lambda: (self._pz_export(),
                                         self._pz_flash(btn_exp, '已导出')))
        bh.addWidget(btn_exp)
        # 右上角：一键跳到魔盒配装器（jx3box 在线配装大厅）
        btn_box = _host_mod().SolidPillButton('魔盒配装 ↗') if _host_mod().INK_UI['on'] else QPushButton('魔盒配装 ↗')
        btn_box.setObjectName('pzBtn'); btn_box.setFixedHeight(28)
        self.pz_btn_box = btn_box
        btn_box.clicked.connect(lambda: (
            QDesktopServices.openUrl(QUrl(_host_mod().PZ_BOX_URL)),
            self._pz_flash(btn_box, '已打开')))
        bh.addWidget(btn_box)
        v.addWidget(bar)
        # 主体：左 = 装备清单（图标/精炼星/五行石/附魔），右 = 属性面板
        from PySide6.QtWidgets import QScrollArea as _QSA
        body = QHBoxLayout(); body.setSpacing(10); v.addLayout(body, 1)

        # ── 左：装备清单（两列，按部位固定排布）───────
        # 左列：帽子 / 上衣 / 腰带 / 武器 / 暗器；右列：护腕 / 下装 / 鞋子 /
        # 项链 / 腰坠 / 戒指① / 戒指②。列内顺序固定，缺件时留占位不塌陷。
        eq_card = QFrame(); eq_card.setObjectName('setCard')
        ev = QVBoxLayout(eq_card); ev.setContentsMargins(10, 9, 8, 9); ev.setSpacing(4)
        eq_wrap = QWidget(); ew = QHBoxLayout(eq_wrap)
        ew.setContentsMargins(0, 0, 0, 0); ew.setSpacing(8)
        self.pz_rows = {}
        # 行控件 → 部位 key：点一下弹「装备详情」（游戏 tooltip 同款）
        self.pz_row_index = {}
        # 暗器槽在快照里是 SECONDARY_WEAPON（TERTIARY_WEAPON 是藏剑重兵槽）
        pz_cols = (("HAT", "JACKET", "BELT", "PRIMARY_WEAPON", "SECONDARY_WEAPON"),
                   ("WRIST", "BOTTOMS", "SHOES", "NECKLACE", "PENDANT",
                    "RING_1", "RING_2"))
        _key_cn = ({v: k for k, v in _host_mod().jcl_calc.POS.items()} if _host_mod().jcl_calc else {})
        _pos_cn = (_host_mod().jcl_calc.POS_CN if _host_mod().jcl_calc else {})
        for _keys in pz_cols:
            col = QWidget(); cv = QVBoxLayout(col)
            cv.setContentsMargins(0, 0, 0, 0); cv.setSpacing(2)
            for _k in _keys:
                row = QFrame(); row.setObjectName('pzEqRow')
                row.setMinimumHeight(58)
                row.setCursor(Qt.PointingHandCursor)
                self.pz_row_index[row] = _k
                row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
                rh = QHBoxLayout(row); rh.setContentsMargins(6, 2, 7, 2); rh.setSpacing(6)
                # 图标贴格子左上角；部位名放名字行末尾（省出横向空间给四行信息）
                ic = QLabel(); ic.setObjectName('pzEqIcon')
                ic.setFixedSize(34, 34); ic.setAlignment(Qt.AlignCenter)
                # 魔盒「稀」角标：叠在装备图标右下角，默认隐藏，命中 is_special 才显示。
                # 用父控件 = row（不是 ic），避免 setPixmap 时把子标签冲掉。
                rare = QLabel(row); rare.setObjectName('pzRare')
                rare.setText("稀"); rare.setGeometry(26, 22, 12, 12)
                rare.setAlignment(Qt.AlignCenter); rare.hide()
                pos = QLabel(_pos_cn.get(_key_cn.get(_k, -1), ''))
                pos.setObjectName('pzPos')
                pos.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                rh.addWidget(ic, 0, Qt.AlignLeft | Qt.AlignTop)
                mid = QVBoxLayout(); mid.setSpacing(1); mid.setContentsMargins(0, 0, 0, 0)
                # ① 名字 + 精炼星 + 强化数字
                l1 = QHBoxLayout(); l1.setSpacing(4); l1.setContentsMargins(0, 0, 0, 0)
                nm = QLabel('—'); nm.setObjectName('pzEqName')
                st = QLabel(''); st.setObjectName('pzStars')
                ql = QLabel(''); ql.setObjectName('pzQ')
                l1.addWidget(nm); l1.addWidget(st); l1.addWidget(ql)
                l1.addStretch(1); l1.addWidget(pos)
                # ② 装分 + 属性词条
                l2 = QHBoxLayout(); l2.setSpacing(4); l2.setContentsMargins(0, 0, 0, 0)
                sc = QLabel(''); sc.setObjectName('pzEqScore')
                pr = QLabel(''); pr.setObjectName('pzEqProps')
                l2.addWidget(sc); l2.addWidget(pr); l2.addStretch(1)
                # ③ 五行石图标 + 孔属性
                l3 = QHBoxLayout(); l3.setSpacing(4); l3.setContentsMargins(0, 0, 0, 0)
                sbox = QHBoxLayout(); sbox.setSpacing(1); sbox.setContentsMargins(0, 0, 0, 0)
                sbw = QWidget(); sbw.setLayout(sbox); sbw.setFixedHeight(15)
                hl = QLabel(''); hl.setObjectName('pzHole')
                l3.addWidget(sbw); l3.addWidget(hl); l3.addStretch(1)
                # ④ 小附魔(绿) + 大附魔(红)：各占固定宽度槽位
                # 原来缺一个时另一个会「补位」左移（只有大附魔时红字跑到左边），
                # 用固定宽度容器把两个槽钉死：绿永远在左、红永远在右，互不顶替。
                l4 = QHBoxLayout(); l4.setSpacing(0); l4.setContentsMargins(0, 0, 0, 0)
                slot_s = QWidget(); slot_s.setFixedWidth(117)
                sl_ = QHBoxLayout(slot_s); sl_.setSpacing(3); sl_.setContentsMargins(0, 0, 0, 0)
                ei_s = QLabel(); ei_s.setObjectName('pzEnchIcon'); ei_s.setFixedSize(18, 18)
                et_s = QLabel(''); et_s.setObjectName('pzEnchS')
                et_s.setFixedWidth(96)
                sl_.addWidget(ei_s); sl_.addWidget(et_s)
                slot_b = QWidget(); slot_b.setFixedWidth(117)
                bl_ = QHBoxLayout(slot_b); bl_.setSpacing(3); bl_.setContentsMargins(0, 0, 0, 0)
                ei_b = QLabel(); ei_b.setObjectName('pzEnchIcon'); ei_b.setFixedSize(18, 18)
                et_b = QLabel(''); et_b.setObjectName('pzEnchB')
                et_b.setFixedWidth(96)
                bl_.addWidget(ei_b); bl_.addWidget(et_b)
                l4.addWidget(slot_s); l4.addSpacing(4)
                l4.addWidget(slot_b); l4.addStretch(1)
                mid.addLayout(l1); mid.addLayout(l2); mid.addLayout(l3); mid.addLayout(l4)
                rh.addLayout(mid, 1)
                # rare 先于图标成为 row 的子控件，默认会被后加进布局的图标盖住；
                # 所有兄弟控件都落位后提到最前，角标才压在图标右下角上。
                rare.raise_()
                cv.addWidget(row, 1)
                self.pz_rows[_k] = {'row': row, 'icon': ic, 'rare': rare,
                                    'name': nm, 'stars': st,
                                    'q': ql, 'score': sc, 'props': pr, 'sbox': sbox,
                                    'hole': hl, 'ei_s': ei_s, 'et_s': et_s,
                                    'ei_b': ei_b, 'et_b': et_b, 'pos': pos}
            ew.addWidget(col, 1)
        escroll = _QSA(); escroll.setWidgetResizable(True)
        escroll.setFrameShape(QFrame.NoFrame); escroll.setWidget(eq_wrap)
        ev.addWidget(escroll, 1)
        body.addWidget(eq_card, 1)

        # ── 右：属性面板 ──────────────────────────────
        ac = QFrame(); ac.setObjectName('setCard'); ac.setFixedWidth(244)
        av = QVBoxLayout(ac); av.setContentsMargins(13, 12, 13, 12); av.setSpacing(0)
        # 头部一行两组：左＝心法徽标 + 心法名/门派；右＝装备分数（金色大字）
        hd = QHBoxLayout(); hd.setSpacing(9); hd.setContentsMargins(0, 0, 0, 0)
        self.pz_mount_icon = QLabel('◆'); self.pz_mount_icon.setObjectName('pzMountIcon')
        self.pz_mount_icon.setFixedSize(40, 40)
        self.pz_mount_icon.setAlignment(Qt.AlignCenter)
        hd.addWidget(self.pz_mount_icon, 0, Qt.AlignVCenter)
        mv = QVBoxLayout(); mv.setSpacing(0); mv.setContentsMargins(0, 0, 0, 0)
        mv.addStretch(1)
        self.pz_lb_mount = QLabel('—'); self.pz_lb_mount.setObjectName('pzMountName')
        self.pz_lb_force = QLabel(''); self.pz_lb_force.setObjectName('hint')
        mv.addWidget(self.pz_lb_mount); mv.addWidget(self.pz_lb_force)
        mv.addStretch(1)
        hd.addLayout(mv, 1)
        sv = QVBoxLayout(); sv.setSpacing(0); sv.setContentsMargins(0, 0, 0, 0)
        sv.addStretch(1)
        sc_cap = QLabel('装备分数'); sc_cap.setObjectName('pzScoreCap')
        sc_cap.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pz_lb_score = QLabel('—'); self.pz_lb_score.setObjectName('pzScore')
        self.pz_lb_score.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        sv.addWidget(sc_cap); sv.addWidget(self.pz_lb_score)
        sv.addStretch(1)
        hd.addLayout(sv)
        av.addLayout(hd); av.addSpacing(7)
        self.pz_lb_role = QLabel(''); self.pz_lb_role.setObjectName('pzRoleName')
        av.addWidget(self.pz_lb_role)
        # meta 行：左＝等级/件数，右＝茗伊快照时间（同一行，别另占高度）
        meta_row = QHBoxLayout(); meta_row.setSpacing(6)
        meta_row.setContentsMargins(0, 0, 0, 0)
        self.pz_lb_meta = QLabel(''); self.pz_lb_meta.setObjectName('hint')
        self.pz_lb_snap = QLabel(''); self.pz_lb_snap.setObjectName('hint')
        self.pz_lb_snap.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pz_lb_snap.setToolTip("本机装备数据的快照时间（游戏内茗伊插件记录）")
        meta_row.addWidget(self.pz_lb_meta, 1)
        meta_row.addWidget(self.pz_lb_snap, 0)
        av.addLayout(meta_row)
        div = QFrame(); div.setObjectName('pzDiv'); div.setFixedHeight(1)
        av.addSpacing(9); av.addWidget(div); av.addSpacing(7)
        # 2026-12-10：照魔盒按心法切换属性行（DPS 12 / 奶 11 / T 12 项）。
        # UI 预建最多 12 行，填充时按实际条数隐藏多余行（不再写死 11 行）。
        self.pz_attr_rows = []
        _n_rows = max(12, len(_host_mod().jcl_calc._ATTR_MAP) if _host_mod().jcl_calc else 12)
        for _i in range(_n_rows):
            _name = (_host_mod().jcl_calc._ATTR_MAP[_i][0] if _host_mod().jcl_calc and _i < len(_host_mod().jcl_calc._ATTR_MAP)
                     else '')
            r = QFrame(); r.setObjectName('pzAttrRow'); r.setFixedHeight(28)
            rl = QHBoxLayout(r); rl.setContentsMargins(9, 0, 9, 0); rl.setSpacing(6)
            nl = QLabel(_name); nl.setObjectName('sectLabel')
            vl = QLabel('—'); vl.setObjectName('pzAttrVal')
            vl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            rl.addWidget(nl); rl.addStretch(1); rl.addWidget(vl)
            av.addWidget(r); av.addSpacing(3)
            self.pz_attr_rows.append((r, nl, vl))
        av.addStretch(1)
        body.addWidget(ac)
        return pg

    def _pz_flash(self, btn, done_text):
        """点一下给按钮本身的短反馈：不弹窗、不写状态栏，1.1 秒后复原。"""
        if btn is None or not btn.isEnabled():
            return
        if btn.property('pzOrigText') is None:
            btn.setProperty('pzOrigText', btn.text())
        btn.setText(done_text)
        btn.setEnabled(False)
        QTimer.singleShot(1100, lambda b=btn: self._pz_flash_done(b))

    def _pz_flash_done(self, btn):
        btn.setText(btn.property('pzOrigText') or '')
        btn.setEnabled(True)

    def _pz_refresh(self, api_force=False):
        """进页/点刷新：本机模式重读茗伊角色；在线模式只补下拉，不主动烧额度。

        api_force=True 只由「刷新」按钮传进来——那是用户明确要拉新数据，
        才允许跳过缓存再花 1 次额度。
        """
        self._pz_detail_close()      # 数据要重读，旧详情先收起，免得对不上
        if not _host_mod().jcl_calc:
            self.pz_lb_state.setText("配装模块不可用")
            return
        if self.pz_src == "api":
            if not self.pz_api_role:
                # 上次退出时是在线模式、但没记住查谁：退回本机，别给一张空页
                self._pz_set_src("local", persist=False)
            else:
                self._pz_refresh_api_list(force=api_force)
                return
        # _money_root() 已按正式/测试服分键取路径并校验存在性；find_equip_db
        # 要的是 zhcn_hd 根目录（_DB_REL 从 interface 起算），所以去掉末尾 userdata。
        db = _host_mod().jcl_calc.find_equip_db(os.path.dirname(self._money_root()))
        if not db:
            self.pz_lb_state.setText("未找到游戏数据（equip_stat.v4.db）")
            self._pz_show_empty()
            return
        self.pz_db = db
        self.pz_roles = sorted(_host_mod().jcl_calc.list_roles(db),
                               key=lambda r: r.get("time", 0), reverse=True)
        if not self.pz_roles:
            self.pz_lb_state.setText("未读到角色，请先进游戏登录一次")
            self._pz_show_empty()
            return
        items = []
        res = _host_mod().jcl_calc.load_resources()
        for r in self.pz_roles:
            label = "%s · %s" % (r["name"], r["force_cn"] or r["server"])
            items.append((r["ownerkey"], label, None))
        cur = getattr(self, "pz_ownerkey", None)
        if cur not in [x[0] for x in items]:
            # 默认挑最近登录、且当前套装装备详情齐全（≥10/12）的角色，
            # 避免一进来就是装备详情缺失、「属性算不全」的角色。
            cur = next(
                (r["ownerkey"] for r in self.pz_roles
                 if _host_mod().jcl_calc.suit_detail_count(r["ownerkey"], r["suit"], db, res) >= 10),
                items[0][0])
        self.pz_sel_role.set_items(items, cur)
        self.pz_ownerkey = cur
        self.pz_lb_state.setText("")
        self._pz_sync_src_ui()
        self._pz_load_suits()

    def _pz_export(self):
        """导出当前角色的这套装备 → 魔盒配装器「数据版」代码。"""
        if self.pz_src == "api":
            _host_mod().MessageDialog(self, "在线数据不能导出",
                          "在线查询只有结果、没有本地装备库，导不出配装码。\n\n"
                          "切回「本机」数据来源后再导出。", "warn").exec()
            return
        if not _host_mod().jcl_calc or not getattr(self, "pz_ownerkey", None):
            _host_mod().MessageDialog(self, "还不能导出", "先选一个本地角色。", "warn").exec()
            return
        try:
            suit = int(str(self.pz_sel_suit.value).lstrip("s") or 1)
        except (TypeError, ValueError):
            suit = 1
        mount = int(self.pz_sel_mount.value or 0)
        role = next((r for r in self.pz_roles
                     if r["ownerkey"] == self.pz_ownerkey), None) or {}
        title = "%s·%s" % (role.get("name", ""),
                           _host_mod().jcl_calc.MOUNT_NAMES.get(mount, "")) if role else ""
        code, meta = _host_mod().jcl_calc.export_box_code(
            self.pz_ownerkey, suit, mount, getattr(self, "pz_db", ""), title=title)
        if not code:
            _host_mod().MessageDialog(self, "导出失败",
                          (meta or {}).get("err") or "没读到装备数据。", "error").exec()
            return
        QApplication.clipboard().setText(code)
        _host_mod().PzCodeDialog(self, code, meta).exec()

    def _pz_show_empty(self):
        rows = getattr(self, "pz_rows", {})
        for rw in (rows.values() if isinstance(rows, dict) else rows):
            rw["row"].setVisible(False)
        # 标签也要复位：主属性/攻击行是随职业变的（治疗量、根骨…），
        # 不清会残留上一个角色的行名。
        _names = [x[0] for x in (_host_mod().jcl_calc._ATTR_MAP if _host_mod().jcl_calc else [])]
        for i, (r, nl, vl) in enumerate(getattr(self, "pz_attr_rows", [])):
            if i < len(_names):
                nl.setText(_names[i])
            vl.setText("—")
            r.setVisible(False)
        if getattr(self, "pz_lb_score", None):
            self.pz_lb_score.setText("—")
            self.pz_lb_role.setText("")
            self.pz_lb_meta.setText("")
            if getattr(self, "pz_lb_mount", None):
                self.pz_lb_mount.setText("—")
                self.pz_lb_force.setText("")
            pass

    def _pz_clear_stones(self, box):
        while box.count():
            it = box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    @staticmethod
    def _pz_desc_items(desc):
        """茗伊 desc 富文本 → [(行文本, 图标URL)]，图标取自该行前面的 <image>。

        游戏 tooltip 的图标是富文本里的 <image> 元素，两种来源：
          path="fromiconid" frame=<icon id>                    → 五行石/物品图标
          path="ui/Image/UICommon/FEPanel.UITex" frame=42/44   → 未强化 / 特效图标
        行尾的换行是「反斜杠 + 真换行」，所以按 \n 切段累加即可；
        正则必须 re.S，否则 `\\.` 匹配不到换行、整段 text 会被跳过。
        """
        if not desc:
            return []
        # 茗伊的 image 不是标准 XML：属性写在 <image>…</image> 之间，
        # 例如 <image>w=24 h=24 path="fromiconid" frame=7529</image>。
        # 12-09：同时抓 text 节点自己的 font/rgb——颜色依据就在这里。
        tok = re.compile(r'<image>\s*([^<]*?)\s*</image>'
                         r'|<[Tt]ext>text="((?:[^"\\]|\\.)*)"([^<]*)</text>', re.S)
        out, segs, pend = [], [], ""
        for m in tok.finditer(desc):
            if m.group(1) is not None:
                attrs = m.group(1)
                mp = re.search(r'path="([^"]+)"', attrs)
                mf = re.search(r'frame=(s?\d+)', attrs)   # s 前缀=带方块底五行石
                if not (mp and mf):
                    continue
                _fr = mf.group(1)
                if mp.group(1) == "fromiconid":
                    # 12-13：frame=sNNNN 前缀 = 本机同款「带方块底」五行石图标，
                    # 用原图 NNNN.png；普通数字帧仍用透明底 stone_NNNN.png。
                    if _fr.startswith("s") and _fr[1:].isdigit():
                        pend = _host_mod().MainWindow._pz_icon_url(_fr[1:], stone=False)
                    else:
                        pend = _host_mod().MainWindow._pz_icon_url(_fr, stone=True)
                else:
                    pend = _host_mod().MainWindow._pz_fe_icon(mp.group(1), _fr)
                continue
            txt = m.group(2).replace("\\n", "\n").replace("\\t", "")
            txt = txt.replace("\\", "").replace("\t", "  ")
            attrs = m.group(3) or ""
            fm = re.search(r"font=(\d+)", attrs)
            font = int(fm.group(1)) if fm else 0
            rm = re.search(r"r=(\d+)\s+g=(\d+)\s+b=(\d+)", attrs)
            rgb = (int(rm.group(1)), int(rm.group(2)), int(rm.group(3))) if rm else None
            if "\n" in txt:
                head, _, tail = txt.partition("\n")
                if head:
                    segs.append((head, font, rgb))
                line = "".join(s[0] for s in segs).strip()
                if line:
                    out.append((line, pend, list(segs)))
                segs, pend = [], ""
                tail = tail.strip()
                if tail:
                    segs.append((tail, font, rgb))
            else:
                if txt:
                    segs.append((txt, font, rgb))
        line = "".join(s[0] for s in segs).strip()
        if line:
            out.append((line, pend, list(segs)))
        return out

    @staticmethod
    def _pz_icon_url(icon_id, stone=False):
        """图标 ID → file:// 绝对路径（五行石优先透明底 stone_<id>.png）。

        12-13：内置图库只收 7526/7528/7529，八级石 7530 等新图在用户目录
        的在线图标缓存 equip_icon 里。这里也查一次，否则在线详情里 8 级石
        会掉回写死的 7528（6 级图标）。
        """
        if not icon_id:
            return ""
        try:
            iid = int(icon_id)
        except (TypeError, ValueError):
            return ""
        p = ""
        try:
            if _host_mod().jcl_calc:
                p = _host_mod().jcl_calc.icon_path(iid) or ""
        except Exception:
            p = ""
        if not p:
            # 在线图标缓存（BoxApi.data_dir()/equip_icon/<id>.png）
            try:
                cache = os.path.join(_host_mod().BoxApi.data_dir(), "equip_icon", "%d.png" % iid)
                if os.path.isfile(cache):
                    p = cache
            except Exception:
                pass
        if not p:
            return ""
        if stone:
            nb = os.path.join(os.path.dirname(p), "stone_%d.png" % iid)
            if os.path.isfile(nb):
                p = nb
        return "file:///" + p.replace("\\", "/")

    @staticmethod
    def _pz_ui_icon(fn):
        """jcl_data/icons 下的 UI 小图标 → file:// URL。"""
        if not _host_mod().jcl_calc or not fn:
            return ""
        p = os.path.join(_host_mod().jcl_calc.data_dir(), "icons", fn)
        return ("file:///" + p.replace("\\", "/")) if os.path.isfile(p) else ""

    @staticmethod
    def _pz_fe_icon(path, frame):
        """UI 图集 path + 帧号 → 本地替代图标（file:// URL）。"""
        base = os.path.basename(str(path or ""))
        fn = _host_mod().MainWindow._PZ_UI_ICON.get((base, str(frame)))
        return _host_mod().MainWindow._pz_ui_icon(fn) if fn else ""

    def _pz_api_as_show(self, e, box_eq=None, set_ctx=None):
        """JX3API equipList 单条 → 本机 show 项同构（含合成 desc 富文本）。

        set_ctx：由当前在线整身装备算出的套装信息 {count,total,name,members}，
        不传就只按单件魔盒 _SetData 显示（本地快照路径不需要）。

        喂给本机同一个 _pz_detail_html 渲染，和本机详情天然同款。

        2026-12-11 按游戏真实 tooltip 逐行重做，每一行的数字都从真实字段+
        配装器固定公式算出，不写死截图内容：
          · 词条「体质提高483(+60)」：魔盒基础值 + pz_attr_bonus(基础,精炼)
          · 武器伤害/速度/每秒伤害：魔盒 Base1/Base2/Base3 字段
          · 两段特殊属性效果：魔盒 _Magic*Type.label（游戏原文富文本）
          · 熔嵌孔：魔盒 _DiamondAttributeIDn 基础值 + 公式加成
          · 五彩石三行：API colorDiamond.itemAttr；附魔：attribute1Value1
          · 品质等级=魔盒 Level(+公式加成)；装备分=pz_base_score(+精炼+石头)
          · 背景故事：魔盒 _SkillDesc（游戏原文富文本）
        """
        def _int(v):
            try:
                return int(v or 0)
            except (TypeError, ValueError):
                return 0

        def _esc(t):
            return (str(t).replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;"))

        def _node(s, font=None, icon=None, rgb=None):
            """单个 text 节点（不带换行）——用于一行多色拼接。"""
            attrs = ""
            if font:
                attrs += " font=%d" % font
            if rgb:
                attrs += " r=%d g=%d b=%d" % rgb
            node = '<text>text="%s"%s </text>' % (_esc(s), attrs)
            if icon:
                node = ('<image>w=16 h=16 path="fromiconid" frame=%s</image>' % icon) + node
            return node

        def _text(s, font=None, icon=None, rgb=None):
            return _node(s, font, icon, rgb) + '<text>text="\\\n"</text>'

        def _line(*nodes):
            """多个节点拼成一行，末尾统一换行（供 (+xx) 拆分成独立 font 节点）。"""
            return "".join(nodes) + '<text>text="\\\n"</text>'

        box = box_eq if isinstance(box_eq, dict) else {}
        idx = _int(e.get("itemIndex"))
        st_lv = _int(e.get("strengthLevel"))
        pieces = []

        # ① 用途标签：游戏只有「秘境挑战 / 竞技对抗 / 休闲」三种，位置在
        #    「不可交易」之前、装备名之后。API 的 itemDesc 有原文时优先；
        #    没有就按魔盒来源字段归类（副本→秘境挑战，PVP→竞技对抗，其余休闲）。
        #    这是在线合成，本机路径直接用茗伊 desc 原文，不受这里影响。
        labels = []
        for d in (e.get("itemDesc") or []):
            t = str(d or "").strip()
            if t and t in self._PZ_LABEL_RGB:
                labels.append(t)
        if not labels:
            itype = str(e.get("itemType") or "").upper()
            get_type = str(box.get("GetType") or "")
            magic_type = str(box.get("MagicType") or "")
            if itype == "PVE" or "副本" in get_type or "挑战" in get_type:
                labels.append("秘境挑战")
            elif itype == "PVP" or "PVP" in magic_type or "竞技" in get_type \
                    or "阵营" in get_type:
                labels.append("竞技对抗")
            else:
                labels.append("休闲")
        for lab in labels:
            pieces.append(_text(lab, 163, rgb=self._PZ_LABEL_RGB[lab]))

        # ② 部位行：游戏里紧跟「总数」那行，如「武器　千机匣」。
        #    名称是渲染占位 phase=0 的第一行，必须有一个，否则后面词条错位。
        pos_cn = _host_mod().jcl_calc.POS_CN.get(idx, "") if _host_mod().jcl_calc else ""
        if idx == 0:
            pos_cn = "武器"      # 游戏 tooltip 主武器行只写「武器」
        subtype = str(box.get("DetailType") or "")
        # 武器细分（千机匣/剑/…）魔盒没有中文字段，用部位名兜底，不编造。
        pieces.append(_text(pos_cn or "武器", 106))

        # ③ 武器伤害/速度/每秒伤害：魔盒 Base1Min(基础) + Base2Min(浮动)、
        #    Base3Min=速度×16；每秒伤害=(2×基础+浮动)/2（游戏口径）。
        if idx == 0 and _host_mod().jcl_calc:  # 0=武器（含暗器等），其余部位无伤害行
            b1 = _int(box.get("Base1Min"))
            b2 = _int(box.get("Base2Min"))
            sp = box.get("Base3Min")
            if b1 > 0:
                dmg = "伤害提高%d-%d" % (b1, b1 + b2)
                if sp not in (None, "", 0, "0"):
                    try:
                        dmg += "  速度%.1f" % (float(sp) / 16.0)
                    except (TypeError, ValueError):
                        pass
                pieces.append(_text("武器" + dmg, 106))
                if b2 >= 0:
                    pieces.append(_text("每秒伤害%d" % int((2 * b1 + b2) / 2), 106))

        # ④ 基础/战斗词条：主体用魔盒基础值，(+加成) 用配装器公式。
        #    顺序按魔盒 itemMagic（体质/力道/外功攻击/会心/破防/加速…），
        #    和游戏 tooltip 完全一致；技能触发/套装那几条(label)留到⑧处理。
        for m in (e.get("itemMagic") or []):
            if not isinstance(m, dict):
                continue
            raw = str(m.get("itemName") or "")
            if raw in ("技能触发", "技能效果"):
                continue
            cn = self._PZ_API_EN2CN.get(str(m.get("typeName") or "")) or raw
            if self._PZ_API_EN2CN.get(str(m.get("typeName") or "")):
                cn = self._PZ_API_EN2CN[str(m["typeName"])]
            mv = m.get("itemValue") or {}
            base = mv.get("Param1Min")
            if base in (None, "") or not cn:
                continue
            b = _int(base)
            # 游戏里基础属性「体质/力道/防御/气血」白字 font=106，其余绿字 105。
            is_base = any(cn.startswith(k) for k in self._PZ_BASE_ATTR)
            font = 106 if is_base else 105
            nodes = [_node("%s提高%d" % (cn, b), font)]
            if _host_mod().jcl_calc and st_lv > 0:
                bonus = _host_mod().jcl_calc.pz_attr_bonus(b, st_lv)
                if bonus > 0:
                    nodes.append(_node(" (+%d)" % bonus, 192))
            pieces.append(_line(*nodes))

        # ⑤ 两段特殊属性效果：魔盒 _Magic7~15Type 的 label 就是游戏原文富文本。
        #    游戏里分成两块（技能触发 / 套装招式），各有一行「特殊属性效果」标头
        #    （font=100 黄）；每条特效带圆点「· 」、金橙字。
        #    12-11 用户截图纠正：特效正文是金橙（魔盒 label 原文 font=101），
        #    不是绿字。之前误按本机 font=101=装备分数橙改写成 105 绿，整段发绿；
        #    这里保留 font=101，由本机色表 orange #fc9000 渲染，和游戏一致。
        fx, use_fx = [], []
        for i in range(1, 17):
            m = box.get("_Magic%dType" % i)
            if isinstance(m, dict) and m.get("label"):
                fx.append(m["label"])
        # 魔盒详情没到时，API itemMagic 的 itemDesc 就是游戏特效原文（装备：…），
        # 不能因为缺缓存就整段不显示；这里补上同源兜底。
        if not fx:
            for m in (e.get("itemMagic") or []):
                if not isinstance(m, dict) or str(m.get("itemName") or "") not in ("技能触发", "技能效果"):
                    continue
                raw = str(m.get("itemDesc") or "")
                if raw:
                    fx.append('<text>text="%s" </text>' % raw.replace('"', '\\"'))
        # 橙武「使用：大幅提升…」这类主动特效在游戏 tooltip 里排在附魔之后、
        # 诗词之前；「进入战斗后…」这类被动特效排在词条之后、熔嵌孔之前。
        # 按原文前缀分流，不把两种特效混成一段。
        fx = [x for x in fx if not re.search(r'text="使用[：:]', x)]
        use_fx = [x for x in (box.get("_Magic%dType" % i) for i in range(1, 17))
                  if isinstance(x, dict) and re.search(r'text="使用[：:]', str(x.get("label") or ""))]
        if fx:
            pieces.append(_text("特殊属性效果", 100))
            prev_equip_prefix = None
            second_header_done = False
            for label in fx:
                # 提取 <text>text="..." 的正文（保留游戏原始措辞），每条前面
                # 加圆点；原文里的 \n 换成分隔，让长句按游戏那样折行显示。
                tm = re.search(r'<[Tt]ext>text="((?:[^"\\]|\\.)*)"', label)
                if not tm:
                    continue
                body = tm.group(1).replace('\\"', '"').replace('\\n', '\n')
                # 游戏里特效分两段、各带一个「特殊属性效果」标头：前段是
                # 「装备：」技能触发，后段是招式/套装效果。按前缀切换插入第二标头。
                equip_prefix = body.startswith("装备：") or body.startswith("装备:")
                if prev_equip_prefix is True and not equip_prefix and not second_header_done:
                    pieces.append(_text("特殊属性效果", 100))
                    second_header_done = True
                prev_equip_prefix = equip_prefix
                for ln in body.split("\n"):
                    ln = ln.strip()
                    if ln:
                        pieces.append(_text("· %s" % ln, 101))

        # ⑥ 熔嵌孔：属性类型由装备孔决定（魔盒 _DiamondAttributeIDn 的 key），
        #    数值由实际镶嵌的五行石等级决定。JX3API itemAttrib 是最终面板值，
        #    所以石头贡献 = 最终值 - 装备词条当前值 - 该词条精炼加成 - 附魔加成。
        #    实测「斫崖转石」外功破防 284 - 219 - 27 = 38，与游戏截图一致；
        #    「苍黎·缄影护腕」外功攻击 320 - 262 - 20 = 38、会心同理。
        #    不用截图硬编码，取不到真实字段时才退回旧口径（孔基础值+精炼）。
        attr_final = {}
        for it in (e.get("itemAttrib") or []):
            if isinstance(it, dict) and it.get("name"):
                attr_final[str(it["name"])] = _int(it.get("value"))
        base_by_key, extra_by_name = {}, {}
        for m in (e.get("itemMagic") or []):
            if not isinstance(m, dict):
                continue
            k = str(m.get("typeName") or "")
            mv = m.get("itemValue") or {}
            if k and mv.get("Param1Min") not in (None, ""):
                base_by_key[k] = _int(mv.get("Param1Min"))
        for ench_key in ("minEnchant", "maxEnchant"):
            en = e.get(ench_key)
            if isinstance(en, dict):
                ek = str(en.get("attribute1ID") or "")
                val = _int(en.get("attribute1Value1"))
                nm = self._PZ_API_ATTR_NAME.get(ek) or self._PZ_API_EN2CN.get(ek)
                if nm and val:
                    extra_by_name[nm] = extra_by_name.get(nm, 0) + val
        cd0 = e.get("colorDiamond")
        if isinstance(cd0, dict):
            for k, val in (cd0.get("itemAttr") or {}).items():
                nm = self._PZ_API_ATTR_NAME.get(str(k)) or self._PZ_API_EN2CN.get(str(k))
                if nm:
                    extra_by_name[nm] = extra_by_name.get(nm, 0) + _int(val)

        stone_icons = []
        # mountDiamond 按孔顺序给出实际镶嵌的五行石（含 iconId，八级=7530）。
        # 12-13：之前写死 7528（六级），本机 8 级石头就画错图标。这里按真实
        # iconId 取；取不到才按属性档兜底（4级→7526/5-6→7528/7+→7529）。
        mounts = [m for m in (e.get("mountDiamond") or [])
                  if isinstance(m, dict) and (m.get("iconId") or m.get("itemId"))]
        mi = 0
        for i in range(1, 4):
            da = box.get("_DiamondAttributeID%d" % i)
            if not isinstance(da, (list, tuple)) or len(da) < 2:
                continue
            en = str(da[0])
            cn = self._PZ_API_EN2CN.get(en)
            v = _int(da[1])
            if not cn or v <= 0:
                continue
            bonus = _host_mod().jcl_calc.pz_attr_bonus(v, st_lv) if _host_mod().jcl_calc and st_lv > 0 else 0
            attr_name = self._PZ_API_ATTR_NAME.get(en, cn)
            base = base_by_key.get(en)
            final = attr_final.get(attr_name)
            if base is not None and final is not None:
                refine = _host_mod().jcl_calc.pz_attr_bonus(base, st_lv) if _host_mod().jcl_calc and st_lv > 0 else 0
                shown = max(0, final - base - refine - extra_by_name.get(attr_name, 0))
            else:
                shown = bonus if bonus > 0 else v
            # 本机熔嵌孔是「深棕方块 + 金宝石」实体图标，不是透明底火焰。
            # frame 前缀 s（solid）→ _pz_desc_items 走 stone=False 取带底原图。
            iid = 0
            if mi < len(mounts):
                m = mounts[mi]
                try:
                    iid = int(m.get("iconId") or 0)
                except (TypeError, ValueError):
                    iid = 0
                mi += 1
            if not iid:
                iid = 7526 if shown <= 30 else (7528 if shown <= 60 else 7529)
            _img = ('<image>w=16 h=16 path="fromiconid" frame=s%d</image>' % iid)
            pieces.append(_img + _node("熔嵌孔：%s提高%d" % (cn, shown), 161) +
                          '<text>text="\\\n"</text>')
            stone_icons.append(iid)

        # ⑦ 需要等级：游戏里紧跟熔嵌孔，在小/大附魔之前。
        need = _int(box.get("Require1Value")) or _int(e.get("needLevel"))
        if need:
            pieces.append(_text("需要等级%d" % need, 106))

        # ⑧ 五彩石三行（API colorDiamond.itemAttr，font=105 绿 + 自身图标）
        #    再小/大附魔（attribute1Value1，font=113 紫 + 特效图标 frame=44）。
        cd = e.get("colorDiamond")
        if isinstance(cd, dict):
            cd_icon = _int(cd.get("iconId")) or None
            for en, val in (cd.get("itemAttr") or {}).items():
                cn = self._PZ_API_EN2CN.get(str(en))
                if cn and val:
                    pieces.append(_text("%s提高%s" % (cn, val), 105, icon=cd_icon))
        # 12-13：游戏本机 tooltip 的附魔两行 =「图标 + 效果说明」：
        #   小附魔 = 绿漩涡(FEPanel 41, ench_small) + 属性说明「力道提高36」
        #   大附魔 = 红眼(FEPanel 44, ench_big) + 触发效果原文
        #           「释放伤害招式…名剑大会中无法生效」
        # 说明文字从内置附魔库 enchant_details.json 按 itemName 取（小附魔 AttriName /
        # 大附魔 _AttriName 富文本原文），这是真实数据；取不到再用 API 字段兜底。
        # 昨天(12-12)曾误改成「附魔：<itemName> 无图标」，与本机不符，这里纠正。
        def _rich_text(raw):
            m = re.search(r'<[Tt]ext>text="((?:[^"\\]|\\.)*)"', str(raw or ""))
            s = m.group(1) if m else str(raw or "")
            return (s.replace('\\"', '"').replace("\\n", "")
                     .replace("\n", "").strip())

        def _ench_name_key(s):
            """附魔名归一化：API「定尘血玉·伤·腰」↔魔盒「定尘血石·伤·腰」。

            12-13：大附魔效果在魔盒 enchant 表里，API 的物品名偶有异体字
            （玉/石），精确匹配不上就退回空 attribute1Name，只剩物品名、没有
            效果描述。归一化到「去分隔符 + 常见异体字」再查，不做模糊猜测。
            """
            s = str(s or "").strip()
            for a, b in (("玉", "石"), ("·", ""), (" ", ""), ("　", "")):
                s = s.replace(a, b)
            return s

        def _ench_desc(ench, is_big):
            nm = str(ench.get("itemName") or "").strip()
            ent = None
            if nm and _host_mod().jcl_calc:
                try:
                    res = _host_mod().jcl_calc.load_resources()
                    by_name = (res or {}).get("enchant_by_name")
                    if by_name is None:
                        by_name = {}
                        for _e in ((res or {}).get("enchant") or {}).values():
                            _n = str(_e.get("Name") or "").strip()
                            if _n:
                                by_name.setdefault(_n, _e)
                        res["enchant_by_name"] = by_name
                    ent = by_name.get(nm)
                    if not ent:
                        # 归一化再查（异体字/中点差异）。只匹配唯一命中，
                        # 多个候选时不要用第一个，免得张冠李戴。
                        k = _ench_name_key(nm)
                        hit = [_v for _n, _v in by_name.items()
                               if _ench_name_key(_n) == k]
                        if len(hit) == 1:
                            ent = hit[0]
                except Exception:
                    ent = None
            if ent:
                raw = (ent.get("_AttriName") if is_big else None) or ent.get("AttriName")
                txt = _rich_text(raw)
                if txt:
                    return txt
            # 库里没有：小附魔按 attribute1ID + attribute1Value1 生成
            # 「力道提高36」（和本机同款口径，en2cn 映射不编造）；
            # 大附魔用 API 的 attribute1Name 原文（触发类常为空则退回物品名）。
            if not is_big:
                en_id = str(ench.get("attribute1ID") or "")
                cn = self._PZ_API_EN2CN.get(en_id)
                val = str(ench.get("attribute1Value1") or ench.get("attribute1Value2") or "").strip()
                if cn and val and val.isdigit():
                    return "%s提高%s" % (cn, val)
            api_name = str(ench.get("attribute1Name") or "").strip()
            return api_name or nm

        small = e.get("minEnchant")
        big = e.get("maxEnchant")
        if isinstance(small, dict) and small:
            desc = _ench_desc(small, False)
            if desc:
                _img = ('<image>w=16 h=16 path="ui/Image/UICommon/FEPanel.UITex" '
                        'frame=41</image>')
                pieces.append(_img + _node(desc, 113) +
                              '<text>text="\\\n"</text>')
        else:
            # 游戏里「小附魔没打」显示灰色「未强化」+ 灰漩涡图标（FEPanel 42）。
            _img = ('<image>w=16 h=16 path="ui/Image/UICommon/FEPanel.UITex" '
                    'frame=42</image>')
            pieces.append(_img + _node("未强化", 102) +
                          '<text>text="\\\n"</text>')
        # 大附魔没打就直接跳过，游戏里不会出现空的大附魔行。
        if isinstance(big, dict) and big:
            desc = _ench_desc(big, True)
            if desc:
                _img = ('<image>w=16 h=16 path="ui/Image/UICommon/FEPanel.UITex" '
                        'frame=44</image>')
                pieces.append(_img + _node(desc, 113) +
                              '<text>text="\\\n"</text>')

        # 主动特效「使用：…」：游戏里排在附魔之后、诗词之前，保留原文措辞。
        for raw in use_fx:
            tm = re.search(r'<[Tt]ext>text="((?:[^"\\]|\\.)*)"', str(raw.get("label") or ""))
            if not tm:
                continue
            body = (tm.group(1).replace('\\"', '"').replace('\\n', '\n')
                    .replace('\n', '').strip())
            if body:
                pieces.append(_text(body, 101))

        # ⑭ 套装效果：件数按当前在线整身同 setId 的装备算（用户不用一件件查），
        #    条目取魔盒 _SetData；游戏原文 label 优先，空 label 用 attr+固定属性名。
        sd = box.get("_SetData") or {}
        sc = set_ctx if isinstance(set_ctx, dict) else {}
        tiers = []
        for k in sd:
            try:
                tiers.append(int(str(k).split("_")[0]))
            except (TypeError, ValueError):
                pass
        # 分母 = 套装部位数。PVE 门派套 / PVP 防具套固定 5 个部位
        #（帽子、上衣、腰带、护手、鞋子；裤子不计入）。
        # 旧写法 max(tiers) 取的是 _SetData 的键号最大值=6，那些 5_/6_ 档
        # 全是 null 空位，键号只是「效果激活档位」，不是套装件数，故得 6 是错的。
        total = _int(sc.get("total")) or 5
        cnt = _int(sc.get("count"))
        sname = str(sc.get("name") or "").strip()
        members = [str(x) for x in (sc.get("members") or []) if x]
        # 游戏里套装段第一行是「能激活套装属性的内功：XX内功」，
        # 门派由装备的 BelongSchool 给出（API 的 schoolName 兜底），不写死。
        if sd or members:
            force = str(box.get("BelongSchool") or e.get("schoolName") or "").strip()
            if force and force != "通用":
                pieces.append(_text("能激活套装属性的内功：%s内功" % force, 100))
        if sname and total:
            pieces.append(_text("%s(%d/%d)" % (sname, cnt, total), 108))
        for nm in members:
            pieces.append(_text(nm, 108))
        if sd or members:
            pieces.append(_text("套装属性效果", 100))
        # 12-12：游戏本机 tooltip 把「同一激活档位」的多条效果合到一行、中文逗号
        # 隔开（[2]全会心等级提高381，全会心效果等级提高140），[N] 后不留空格。
        # 魔盒 _SetData 的键是「档位_序号」(2_1/2_2/4_1/4_2…)，原来一个键一行，
        # 于是同档位被拆成多行、还多了空格，和本机对不上。这里按档位归并后输出。
        by_tier = {}
        for key in sorted(sd.keys(), key=lambda k: (_int(str(k).split("_")[0]), k)):
            v = sd.get(key)
            if not v:
                continue
            try:
                tier = int(str(key).split("_")[0])
            except (TypeError, ValueError):
                continue
            body = ""
            if isinstance(v, dict):
                label = str(v.get("label") or "")
                tm = re.search(r'<[Tt]ext>text="((?:[^"\\]|\\.)*)"', label)
                if tm:
                    body = (tm.group(1).replace('\\"', '"')
                            .replace('\\n', '').replace('\n', ''))
                av = v.get("attr")
                if not body and isinstance(av, (list, tuple)) and len(av) >= 2:
                    cn2 = self._PZ_API_EN2CN.get(str(av[0])) or str(av[0])
                    val = _int(av[1]) or _int(av[2] if len(av) > 2 else 0)
                    if val:
                        body = "%s提高%d" % (cn2, val)
            else:
                body = str(v)
            if body:
                by_tier.setdefault(tier, []).append(body)
        for tier in sorted(by_tier):
            joined = "，".join(by_tier[tier])
            pieces.append(_text("[%d]%s" % (tier, joined), 108))

        # ⑩ 背景故事：魔盒 _SkillDesc（游戏原文富文本，font=100 黄诗句）
        if box.get("_SkillDesc"):
            story = str(box["_SkillDesc"])
            pieces.append(story)
            # 原文末尾 text 节点没有换行，紧跟的「品质等级」会粘到诗句末尾。
            # 单独补一个只含换行的节点，强制在此断行（最稳，不碰原文结构）。
            pieces.append('<text>text="\\\n"</text>')

        # ⑪ 品质等级 = 魔盒 Level(+精炼公式加成)；font=163 黄 + 192 绿加成
        lv = _int(box.get("Level"))
        if lv > 0:
            qnodes = [_node("品质等级%d" % lv, 163)]
            if _host_mod().jcl_calc and st_lv > 0:
                qb = _host_mod().jcl_calc.pz_attr_bonus(lv, st_lv)
                if qb > 0:
                    qnodes.append(_node(" (+%d)" % qb, 192))
            pieces.append(_line(*qnodes))

        # ⑫ 装备分数 = pz_base_score(装等,品质,部位) + (+精炼分+石头分)
        #    全部由配装器固定公式从真实字段算出（已逐项验证：1726/214/633）。
        if _host_mod().jcl_calc and lv > 0:
            bs = _host_mod().jcl_calc.pz_base_score(lv, _int(box.get("Quality")), idx)
            if bs > 0:
                rf = _host_mod().jcl_calc.pz_score_bonus(bs, st_lv)
                stones_core = 0.0
                for s in (e.get("mountDiamond") or []):
                    if isinstance(s, dict):
                        # 五行石等级从 iconId 反推：7530=八级，7529=七级…
                        iid = _int(s.get("iconId"))
                        lvl = iid - 7522 if 7523 <= iid <= 7532 else 0
                        stones_core += _host_mod().jcl_calc.pz_stone_score(lvl)
                cd_score = _int((cd or {}).get("itemScore"))
                ench_score = 0
                for key in ("minEnchant", "maxEnchant"):
                    en = e.get(key)
                    if isinstance(en, dict):
                        ench_score += _int(en.get("itemScore"))
                stone_total = int(stones_core + 0.5) + cd_score + ench_score
                snodes = [_node("装备分数%d" % bs, 101)]
                bp = []
                if rf > 0:
                    bp.append(str(rf))
                if stone_total > 0:
                    bp.append(str(stone_total))
                if bp:
                    snodes.append(_node(" (+%s)" % "+".join(bp), 192))
                pieces.append(_line(*snodes))

        # ⑬ 推荐心法：魔盒 BelongSchool（门派名）+ 该门派默认心法
        #    （游戏显示「唐门(惊羽诀)」，心法名由 jcl_calc 门派映射取，不写死）
        force = str(box.get("BelongSchool") or "").strip()
        # 12-13：BelongSchool 除真实门派外还有「精简」「——」「通用」这些
        # 标签值，原来只要非空就打印，出现「推荐心法：精简」。只认映射表里的
        # 门派名，其他一律不显示这行（本机也没有）。
        force_mid = (getattr(_host_mod().jcl_calc, "FORCE_NAME_MOUNT", {}).get(force)
                     if _host_mod().jcl_calc else None)
        if force_mid:
            mname = (getattr(_host_mod().jcl_calc, "MOUNT_NAMES", {}) or {}).get(force_mid)
            force_text = "%s(%s)" % (force, mname) if mname else force
            pieces.append(_text("推荐心法：%s" % force_text, 106))

        desc = "".join(pieces)
        q = _int(e.get("itemQuality")) or _int(box.get("Quality"))
        st, mx = st_lv, _int(e.get("maxStrengthLevel")) or _int(box.get("MaxStrengthLevel"))
        return {
            "name": str(e.get("itemName") or box.get("Name") or "在线装备"),
            "strength": st, "max_strength": mx,
            "desc": desc,
            "quality": q,
            "stones": [{"icon": i} for i in stone_icons],
            "small_ench": [], "big_ench": [],
        }

    def _pz_api_detail_html(self, e, box_eq=None):
        """在线装备详情（游戏同款）：把在线记录合成 desc → 走本机同一渲染函数。

        这样排版/配色/图标/文案格式与本机详情完全一致；点谁显示谁，
        不读 pz_cur，不额外联网、不花 JX3API 额度。
        """
        # 套装段做成游戏同款：标题「套装名(已穿/5)」，下面固定 5 行，每行
        # 「低档名 / 高档名」成对，穿了任一件那行黄、没穿灰；分母 5 = 套装部位数
        #（冠/衣/腰带/护腕/鞋），不是 _SetData 的键号(6)，也不是效果档位(2/4)。
        # set_def 由 PzBoxEquipWorker 从魔盒整套数据配出；没回来就降级只列已穿件。
        sid = str(e.get("setId") or "")
        set_ctx = None
        if sid and sid != "0":
            detail = getattr(self, "pz_api_detail", {}) or {}
            same = [v for v in detail.values() if isinstance(v, dict)
                    and str(v.get("setId") or "") == sid]
            names = [str(v.get("itemName") or v.get("name") or "")
                     for v in same]
            names = [n for n in names if n]
            sdef = (getattr(self, "pz_api_set_defs", {}) or {}).get(int(sid))
            if sdef and sdef.get("slots"):
                # 游戏本机格式：每个部位一行「低档 / 高档」；只一档就单行。
                members = []
                for sl in sdef["slots"]:
                    lo, hi = sl.get("low") or "", sl.get("high") or ""
                    members.append("%s / %s" % (lo, hi) if hi else lo)
                set_ctx = {
                    "count": len(same), "total": len(members),
                    "name": sdef.get("name") or "套装", "members": members,
                }
            elif names:
                # 降级：套装定义没取到时，仍按旧逻辑列已穿件（不编造未穿部位）。
                pref_count = {}
                for n in names:
                    for L in range(2, len(n) + 1):
                        p = n[:L]
                        pref_count[p] = pref_count.get(p, 0) + 1
                pref = max((p for p, c in pref_count.items() if c >= 2),
                           key=len, default="")
                set_ctx = {"count": len(same), "total": 5,
                           "name": pref or "套装", "members": names}
        s = self._pz_api_as_show(e, box_eq, set_ctx)
        # 在线记录的字段是 itemName（本机 show 才是 name），两种都收，
        # 否则套装成员行全被当成未穿染灰、件数也会算成 0。
        equipped = {v.get("itemName") or v.get("name")
                    for v in (getattr(self, "pz_api_detail", {}) or {}).values()
                    if isinstance(v, dict) and (v.get("itemName") or v.get("name"))}
        return self._pz_detail_html(s, equipped)

    def _pz_detail_html(self, s, equipped_names):
        """单件装备 → 游戏同款详情 HTML（QTextBrowser 富文本子集）。"""
        C = self._PZ_DT

        def esc(t):
            return (str(t).replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;"))

        _BLANK = "__blank__"   # 图标被去重隐藏时用等宽空位撑住缩进

        def _icon_html(icon):
            if icon == _BLANK:
                return '<span style="display:inline-block;width:16px;height:16px;"></span>'
            return ('<img src="%s" width="16" height="16">' % icon) if icon else ""

        def row(color, text, size=13, icon="", lh=150):
            # 12-08：连续同图标只显示第一枚时，后续行用等宽透明占位撑住，
            # 否则文字会顶到最左边、和第一行对不齐（用户截图反馈）。
            ic = _icon_html(icon)
            return ('<div style="margin:0;line-height:{lh}%;">'
                    '<span style="color:{c};font-size:{s}px;">{ic}{t}</span></div>'
                    .format(lh=lh, c=color, s=size, ic=ic, t=text))

        def row2(segs, size=13, icon="", lh=150):
            """一行多色（基础属性白字+绿加成、品质等级、装备分数）。"""
            ic = _icon_html(icon)
            inner = "".join('<span style="color:{c};">{t}</span>'.format(c=c, t=t)
                            for c, t in segs)
            return ('<div style="margin:0;line-height:{lh}%;font-size:{s}px;">{i}{j}</div>'
                    .format(lh=lh, s=size, i=ic, j=inner))

        def attr_row(ln, icon="", lh=150):
            """属性行着色：战斗属性整行绿；基础属性（防御/体质/力道…）白字，
            只有 (+xx) 强化加成是绿的——和游戏内 tooltip 一致。"""
            m2 = re.match(r"^(.*?)(\(\+[\d+]+\))$", ln)
            if any(k in ln for k in self._PZ_BASE_ATTR):
                if m2:
                    return row2([(C["white"], esc(m2.group(1))),
                                 (C["green"], esc(m2.group(2)))], icon=icon, lh=lh)
                return row(C["white"], esc(ln), 13, icon, lh)
            return row(C["attr"], esc(ln), 13, icon, lh)

        def _hex(rgb):
            return "#%02x%02x%02x" % (rgb[0], rgb[1], rgb[2])

        def font_color(font, rgb):
            """一个 text 节点该显示什么颜色：有 rgb 就用游戏给的 rgb，
            否则查 font 号表。这是本函数唯一的取色入口。"""
            if rgb:
                return _hex(rgb)
            key = self._PZ_FONT.get(font, "white")
            if key == "name":                 # 装备名：无 rgb 时用标题米色
                return C["title"]
            if key in ("set", "context"):     # 套装成员 / 品质等级
                return C["yellow"]
            return C.get(key, C["white"])

        def seg_row(segs, icon="", size=13, lh=150, override=None):
            """按片段逐段上色（一行里可能混着 105 绿 + 192 绿加成等多段）。"""
            ic = _icon_html(icon)
            body = []
            for t, font, rgb in segs:
                if not t:
                    continue
                c = override or font_color(font, rgb)
                body.append('<span style="color:%s;">%s</span>' % (
                    c, re.sub(r" {2,}", lambda m: "&nbsp;" * len(m.group(0)), esc(t))))
            return ('<div style="margin:0;line-height:%d%%;font-size:%dpx;">%s%s</div>'
                    % (lh, size, ic, "".join(body)))

        name = s.get("name") or ""
        st = int(s.get("strength") or 0)
        mx = int(s.get("max_strength") or 0)
        # 游戏规则：稀世(品质5)满精炼 8，其余满精炼 6。
        # 本机/在线数据没带 MaxStrengthLevel 时按品质兜底，不统一写死 8。
        if mx <= 0:
            mx = 8 if int(s.get("quality") or 0) >= 5 else 6
        mx = max(mx, st)
        # 实心星=已精炼，空心星=未精炼；空心用灰色，和游戏 tooltip 一致。
        stars = ('<span style="color:%s;">%s</span><span style="color:%s;">%s</span>'
                 % (C["star"], "★" * min(st, mx), C["gray"], "☆" * max(mx - st, 0)))
        # 装备名颜色：本机详情用游戏原文 font=60 的 rgb；在线详情没有名字
        # 节点时按品质取色（橙色 5 = 游戏 tooltip 金黄 #FFD25F）。
        lines = self._pz_desc_items(s.get("desc") or "")
        name_rgb = next((rgb for _ln, _ic, segs in lines
                         for _t, f, rgb in segs if f == 60 and rgb), None)
        name_color = (_hex(name_rgb) if name_rgb else
                      self._PZ_QUALITY_TEXT.get(int(s.get("quality") or 0), C["title"]))
        out = [
            # 标题行用表格排版：左＝名字+星级，右＝装备栏精炼（Qt 富文本没有
            # float:right，表格是唯一稳的左右分栏写法）
            '<table width="100%" cellspacing="0" cellpadding="0"><tr>'
            '<td align="left"><span style="color:{tc};font-size:15px;">{nm}</span>'
            '<span style="color:{sc};font-size:12px;">{stx}</span></td>'
            '<td align="right"><span style="color:{wc};font-size:12px;">'
            '装备栏精炼 {st}/{mx}</span></td></tr></table>'.format(
                tc=name_color, nm=esc(name), sc=C["star"], stx=stars,
                wc=C["white"], st=st, mx=mx),
            '<div style="margin:3px 0 4px 0;"></div>',
        ]

        stones = s.get("stones") or []
        ench = (s.get("small_ench") or []) + (s.get("big_ench") or [])
        ench_icon = self._pz_icon_url((ench[0] or {}).get("icon")) if ench else ""
        # 12-08：当前装备实际装的大/小附魔属性文案（如「无双等级提高12」）。
        # 命中这些文案的属性行=附魔属性，统一用特效紫；五行石属性不在其中，
        # 保持绿色。这样不再靠「无双」之类的硬编码，也不误伤五行石词条。
        ench_attrs = [(e or {}).get("attr", "").strip() for e in ench
                      if not (e or {}).get("is_stone_item")]
        ench_attrs = [a for a in ench_attrs if a]

        def is_ench_attr(ln):
            # attr 可能带部位前缀（「上衣无双等级提高264」），desc 行是
            # 「无双等级提高12」这种纯属性，故用双向包含；要求足够长避免误命中。
            for a in ench_attrs:
                if ln == a or (len(a) >= 6 and len(ln) >= 6 and (a in ln or ln in a)):
                    # 「力道提高36」这类五行石也会被某附魔 attr 命中，需确认该
                    # 附魔不是五行石（stone 标记），否则不能算附魔属性。
                    return True
            return False

        def is_ench_icon(ic):
            # FEPanel 41 → ench_small（小附魔绿眼）、44 → ench_big（大附魔红眼）
            # 都是附魔说明行标记，都要带图标。颜色由 segs 的 font=113 决定，
            # 不要在这里 override，否则小附魔紫色会被改掉。
            # 12-13：原来只认 ench_big，导致「全攻击提升90点」这类用「提升」
            # （非「提高」）的小附魔既进不了 phase==2 分支、也不匹配词条分支，
            # 掉到兜底后图标丢失。现在小/大附魔图标都认。
            return bool(ic) and ("ench_big" in str(ic) or "ench_small" in str(ic))

        si = 0
        phase = 0            # 0头部 1词条 2熔嵌孔/附魔 3需要等级 4特效 5套装
        after_hint = False   # Shift 提示之后只剩诗句
        # 12-08：同一次附魔/五行石拆出的多条属性共用一枚图标，游戏里只在
        # 第一条显示。连续属性行若图标相同，只保留第一枚，其余隐去。
        last_attr_icon = [""]

        def attr_icon(ic):
            # 有图标且与上一行相同 → 不重复显示，但用 _BLANK 撑住缩进对齐
            shown = ic if (ic and ic != last_attr_icon[0]) else (_BLANK if ic else "")
            last_attr_icon[0] = ic
            return shown

        # 12-07：desc 里的套装「(n/m)」是茗伊抓 tooltip 那一刻的快照，换装后
        # 会和当前这身装备脱节。这里按当前已穿装备重算件数。
        # 「A / B」是同一部位的两件装备（不同赛季/来源，名字可能都不带套装名，
        # 例：苍饮·欢饮腰带 / 元元·酣漪腰带），穿任意一件都激活这一格，
        # 所以两半都算，不能只认以套装名开头的那半边。
        set_idx, set_name, set_total, set_count = -1, "", 0, 0
        set_rows = set()          # 真正的套装成员行（A / B 装备行）的下标
        for i, (ln, _, _) in enumerate(lines):
            m = re.match(r"^(.+)\((\d+)/(\d+)\)$", ln)
            if m and set_idx < 0:
                set_idx, set_name, set_total = i, m.group(1), int(m.group(3))
                continue
            if set_idx < 0:
                continue
            # 12-09：套装成员行一定排在第一条 [N] 效果之前，所以扫到 [N] 就该停。
            # 原来只靠 <Shift> 提示行截断，而部分装备（如宴春指环）desc 里没有
            # 这一行，扫描就会一路吃到诗句「三两买春酒…」，把它登记成套装成员，
            # 渲染时按"未穿"染成灰色——同一句诗因此一半黄一半灰。
            if re.match(r"^\[\d+\]", ln):
                break
            if ln.startswith("套装属性效果"):
                continue
            if ln.startswith("<Shift") or ln.startswith("品质等级") or ln.startswith("装备分数"):
                break
            parts = [x.strip() for x in ln.split("/") if x.strip()]
            # 12-08：套装成员既有「A / B」双名行，也有单行部件名
            # （如「九幽阎罗·浪酬腰带」「宴戏浮犀·宴春链」）。原来只认
            # 含斜杠的行，单行全被跳过 → 既不算件数（0/5），也不登记为
            # 套装行，渲染时掉进兜底被染黄。这里两种都要登记。
            if not parts:
                continue
            set_rows.add(i)
            if any(p in equipped_names for p in parts):
                set_count += 1

        for idx, (ln, ln_icon, segs) in enumerate(lines):
            # 非属性行会打断「同图标连续属性」的分组，重置去重基准
            if not re.search(r"(提高|增加)\d+", ln):
                last_attr_icon[0] = ""
            # 背包页复用本模板时，茗伊快照首行可能只有「物品名 + 精炼等级：x / y」，
            # 标题栏已渲染名字与当前精炼，这类首行跳过，避免名称在正文重复一行。
            if idx == 0 and s.get("name") and ln.startswith(str(s["name"])):
                _rest = ln[len(str(s["name"])):].strip(" ：:\t")
                if (not _rest or _rest.startswith(("精炼等级", "装备栏精炼",
                                                   "未收集"))):
                    continue
            # ── 用户要求不显示的行 ──
            if ln in ("不可交易",) or ln.startswith("总数："):
                continue
            # 游戏 tooltip 的操作提示行，两种写法都见过：
            #   <Shift+鼠标右键打开装备操作菜单>（本机茗伊 desc）
            #   <按住Shift键固定Tips，点击途径快速获取>（魔盒/线上详情）
            # 原来只 startswith("<Shift")，后一种整行漏出来。按内容特征过滤，
            # 不依赖具体前缀，免得游戏再加第三种写法又糊弄过去。
            if ("Shift" in ln and ("固定Tips" in ln or "快速获取" in ln
                                   or "打开装备操作菜单" in ln)) \
                    or ln.startswith("<Shift"):
                continue
            # 顶部标题栏已经用「当前强化值」画了「装备栏精炼 N/M」；desc 里这行
            # 是抓取那一刻的快照，数值常和当前不一致（截图里 0/6 与 6/8 并存），
            # 重复且互相打架，直接跳过。
            if "装备栏精炼" in ln:
                continue
            if ln.startswith("外观名称") or ln.startswith("外观："):
                continue
            # ── 头部 ──
            if ln.startswith("秘境挑战") or ln.startswith("竞技对抗") \
                    or ln.startswith("休闲"):
                _lab = next((x for x in ("秘境挑战", "竞技对抗", "休闲")
                             if ln.startswith(x)), "")
                ic = ln_icon or self._pz_ui_icon(self._PZ_LABEL_ICON.get(_lab, ""))
                # 三种用途标签都自带原文 rgb（秘境挑战 154,200,204 等），以 rgb 为准
                out.append(seg_row(segs, ic, 12))
                continue
            # 部位行（帽子 / 武器·短棒 / 戒指 …）：desc 里紧跟「总数」那行，
            # 位置固定，直接按 phase 判，不靠 POS_CN 文本匹配（武器/戒指对不上）
            if phase == 0:
                phase = 1
                out.append(seg_row(segs))
                continue
            # ── 熔嵌孔 / 附魔 ──
            if ln.startswith("熔嵌孔"):
                ic = ln_icon
                if not ic and si < len(stones):
                    ic = self._pz_icon_url(stones[si].get("icon"), stone=True)
                si += 1
                phase = 2
                out.append(seg_row(segs, ic, 13))
                continue
            if phase == 2 and ench_icon and len(ln) <= 40 \
                    and re.search(r"提高\d+", ln):
                # 附魔/五彩石词条：desc 自带 font（附魔 113 紫、五彩石 105 绿），
                # 颜色直接跟着 font 走；同一行拆成多个属性时各配一次图标。
                parts = [x for x in re.split(r"\s{2,}", ln) if x.strip()]
                if len(parts) > 1 and all(len(s[0]) <= len(ln) for s in segs):
                    for pg in parts:
                        out.append(seg_row([(pg, segs[0][1], segs[0][2])],
                                           attr_icon(ln_icon or ench_icon), lh=120))
                else:
                    out.append(seg_row(segs, attr_icon(ln_icon or ench_icon), lh=120))
                continue
            # ── 需要等级 / 未强化 ──
            if ln.startswith("需要等级"):
                phase = 3
                out.append(seg_row(segs))
                continue
            if ln.startswith("未强化"):
                # font=161 同时用于「熔嵌孔」(绿) 和「未强化」(灰)，靠结构区分
                out.append(seg_row(segs, ln_icon, 13, override=C["gray"]))
                continue
            # ── 套装 ──
            if ln.startswith("能激活套装属性"):
                phase = 5
                out.append(seg_row(segs, override=C["yellow"]))
                continue
            if ln.startswith("套装属性效果"):
                ic = ln_icon or self._pz_ui_icon(
                    self._PZ_LABEL_ICON.get("套装属性效果", ""))
                out.append(seg_row(segs, ic, 13, override=C["yellow"]))
                continue
            m_bonus = re.match(r"^\[(\d+)\]", ln)
            if m_bonus:
                # [N] 是「穿满 N 件才激活」的套装效果：当前件数不够按未激活灰，
                # 达标用游戏 tooltip 的套装绿 #00c648（从游戏实拍逐像素取的），
                # 不能拿 font=108 的黄、也不能用 (+xx) 的青绿。
                need = int(m_bonus.group(1))
                out.append(seg_row(
                    segs, override=C["attr"] if set_count >= need else C["gray"]))
                continue
            if re.match(r"^.+\(\d+/\d+\)$", ln):        # 元元·酣暮(4/5)
                phase = 5
                if idx == set_idx and set_total:
                    f0 = segs[0][1] if segs else 0
                    r0 = segs[0][2] if segs else None
                    segs = [("%s(%d/%d)" % (set_name, set_count, set_total), f0, r0)]
                out.append(seg_row(segs, override=C["yellow"]))
                continue
            # 只认重算时登记的套装成员行（「A / B」两件穿任一即黄，与计数一致）
            if idx in set_rows:
                parts = [x.strip() for x in ln.split("/") if x.strip()]
                on = any(n in equipped_names for n in parts)
                out.append(seg_row(segs, override=C["yellow"] if on else C["gray"]))
                continue
            if " / " in ln:                              # 非套装段的「/」行
                on = any((n or "").strip() in equipped_names
                         for n in ln.split("/"))
                out.append(seg_row(segs, override=C["yellow"] if on else C["gray"]))
                continue
            # ── 尾部 ──
            if ln.startswith("<Shift"):
                # 用户要求不显示这行提示
                continue
            if ln.startswith("品质等级") or ln.startswith("装备分数") \
                    or ln.startswith("推荐心法"):
                # 品质等级 163→黄、(+83) 192→绿；装备分数 101→橙，均由 font 决定
                out.append(seg_row(segs))
                continue
            # 附魔属性 / 装备特效说明：font=113 紫，带红眼图标。
            # 必须在「伤害提高」判断之前——特效长句里常有「使最终伤害提高1%」，
            # 原来先命中伤害行分支，图标就被丢掉了（截图里那行缺图标）。
            if is_ench_icon(ln_icon):
                out.append(seg_row(segs, ln_icon, 13, lh=120))
                continue
            # 武器/暗器伤害行（「近身伤害提高488-813  速度1.5」）：font=106 白
            if "伤害提高" in ln:
                out.append(seg_row(segs))
                continue
            # ── 词条（颜色由 font=105 绿 / 106 白 / 192 加成绿决定）──
            if re.search(r"(提高|增加)\d+", ln):
                phase = 1
                out.append(seg_row(segs, attr_icon(ln_icon), lh=120))
                continue
            # ── 其余：诗句 font=100 黄；无 font 的纯文本兜底白字 ──
            out.append(seg_row(segs))
        return "".join(out)

    def _pz_row_of(self, w):
        """控件 → 所属装备行的部位 key；不是装备行返回 None。

        行内是 QLabel，鼠标事件不会冒泡到 QFrame，所以沿父链往上找。
        """
        idx = getattr(self, "pz_row_index", None) or {}
        if not idx or not isinstance(w, QWidget):
            return None
        for _ in range(4):
            if w is None:
                return None
            k = idx.get(w)
            if k:
                return k
            w = w.parentWidget()
        return None

    def _pz_detail_close(self):
        pop = getattr(self, "_pz_pop", None)
        if pop is not None:
            pop.hide()

    def _pz_detail_open(self, pos_key):
        """点击装备行 → 页面内弹出游戏同款装备详情。

        用页面内浮层而不是 Qt.Popup：Popup 会抢鼠标，点另一件装备得点两次
        才能换；浮层只靠 eventFilter 里「点到别处就收」关闭，单击即可换件。
        """
        self._pz_pop_key = pos_key   # 魔盒详情异步到达后，用它刷新当前浮层
        page = getattr(self, "pz_page", None)
        if page is None:
            return
        # 在线模式：详情只认当前在线装备自己那条记录，绝不读 pz_cur ——
        # pz_cur 是上一次本机角色的 show，点在线"拂照"会弹出本机"饮欢"。
        if getattr(self, "pz_src", "local") == "api":
            e = (getattr(self, "pz_api_detail", None) or {}).get(pos_key)
            if not e:
                return
            # 套装效果富文本在魔盒 box_eq 里，按 tabIndex 取；没有就只显示 JX3API 字段
            try:
                _tab = int(e.get("tabIndex") or 0)
            except (TypeError, ValueError):
                _tab = 0
            _box_eq = (getattr(self, "pz_api_box_eq", None) or {}).get(_tab)
            html = self._pz_api_detail_html(e, _box_eq)
            pop = getattr(self, "_pz_pop", None)
            if pop is None:
                pop = QFrame(page)
                pop.setObjectName("pzDetailPop")
                pop.setStyleSheet(
                    "QFrame#pzDetailPop{background:#0b0c10;"
                    "border:1px solid rgba(255,255,255,0.14);}")
                lay = QVBoxLayout(pop)
                lay.setContentsMargins(12, 10, 12, 10)
                lay.setSpacing(0)
                br = QTextBrowser(pop)
                br.setFrameShape(QFrame.NoFrame)
                br.setOpenExternalLinks(False)
                br.setStyleSheet("QTextBrowser{background:transparent;border:none;}")
                br.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                br.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
                br.document().setDocumentMargin(0)
                f = QFont("Microsoft YaHei")
                f.setPixelSize(13)
                br.document().setDefaultFont(f)
                lay.addWidget(br)
                self._pz_pop = pop
                self._pz_pop_txt = br
            br = self._pz_pop_txt
            W = 420
            br.setHtml(html)
            br.document().setTextWidth(W - 26)
            need_h = int(br.document().size().height()) + 24
            H = max(140, min(need_h, max(160, page.height() - 24)))
            pop.resize(W, H)
            self._pz_pop_place(pop, pos_key, W, H, page)
            pop.show()          # 2026-12-11：在线分支创建后一直漏了 show，点装备行浮层从不出现
            pop.raise_()
            br.verticalScrollBar().setValue(0)
            return
        res = getattr(self, "pz_cur", None) or {}
        show = res.get("show") or []
        s = next((x for x in show if x.get("pos") == pos_key), None)
        if not s or not (s.get("desc") or ""):
            return          # 本机数据没有 desc：宁可不弹，也不弹错
        equipped = {x.get("name") for x in show if x.get("name")}
        pop = getattr(self, "_pz_pop", None)
        if pop is None:
            pop = QFrame(page)
            pop.setObjectName("pzDetailPop")
            pop.setStyleSheet(
                "QFrame#pzDetailPop{background:#0b0c10;"
                "border:1px solid rgba(255,255,255,0.14);}")
            lay = QVBoxLayout(pop)
            lay.setContentsMargins(12, 10, 12, 10)
            lay.setSpacing(0)
            br = QTextBrowser(pop)
            br.setFrameShape(QFrame.NoFrame)
            br.setOpenExternalLinks(False)
            br.setStyleSheet("QTextBrowser{background:transparent;border:none;}")
            br.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            br.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            br.document().setDocumentMargin(0)
            f = QFont("Microsoft YaHei")
            f.setPixelSize(13)
            br.document().setDefaultFont(f)
            lay.addWidget(br)
            self._pz_pop = pop
            self._pz_pop_txt = br
        br = self._pz_pop_txt
        W = 420
        br.setHtml(self._pz_detail_html(s, equipped))
        br.document().setTextWidth(W - 26)
        need_h = int(br.document().size().height()) + 24
        H = max(140, min(need_h, max(160, page.height() - 24)))
        pop.resize(W, H)

        # 位置：贴在装备行右侧；右边放不下就翻到左侧；纵向不越出页面
        self._pz_pop_place(pop, pos_key, W, H, page)
        pop.show()
        pop.raise_()
        br.verticalScrollBar().setValue(0)

    def _pz_pop_place(self, pop, pos_key, W, H, page):
        """详情浮层定位：贴在装备行右侧，右边不够翻到左侧，越界收回页内。"""
        row = next((w for w, k in getattr(self, "pz_row_index", {}).items()
                    if k == pos_key), None)
        if row is not None:
            tl = row.mapTo(page, QPoint(row.width() + 10, 0))
            x = tl.x()
            if x + W > page.width() - 8:
                x = row.mapTo(page, QPoint(0, 0)).x() - W - 10
            y = tl.y()
        else:
            x, y = 120, 90
        x = max(8, min(x, max(8, page.width() - W - 8)))
        y = max(8, min(y, max(8, page.height() - H - 8)))
        pop.move(x, y)

    def _pz_fill_ench(self, icon_lb, text_lb, tag, items):
        """小附魔 / 五彩石 / 大附魔：优先用条目自己的物品图标，没有才退回
        类别图标；不弹 tooltip。"""
        # 用户要求取消附魔悬停弹窗：这里连设置 tooltip 都不做，QSS 里那层
        # 全局 QToolTip 不会触发。
        icon_lb.setToolTip("")
        text_lb.setToolTip("")
        if not items:
            icon_lb.clear()
            icon_lb.setVisible(False)
            text_lb.setText("")
            text_lb.setFixedWidth(0)
            return
        text_lb.setFixedWidth(96)
        e = items[0]
        # 12-09：条目自带 IconID（附魔表/魔盒接口都给了），先用自己的图标——
        # 原来一律画成"小/大附魔"类别图标，远风·腰、五彩石、镇渊石、河清砂
        # 全长得一模一样（用户三个红框圈的就是这个）。
        own = self._pz_icon_url((e or {}).get("icon"))
        pm = QPixmap(own) if own else None
        if pm is None or pm.isNull():
            pm = self._pz_ench_pixmap(tag, 18)
        if pm is not None and not pm.isNull():
            # 2026-12-15：内置/在线图标源普遍 48×48，而附魔格是 18×18。
            # QLabel setPixmap 不缩放，大图只露左上角一块 → 图标底部被「挡住」。
            # 第二次修（用户：「图标底下被截断了 刚才也没改成」）：18×18 的
            # label 自己带 1px QSS 边框，真正画 pixmap 的内容区只有 16×16
            # （contentsRect=(1,1,16,16)），按 18 缩放照样右下被裁 2px。
            # 这里一律按 **内容区** 尺寸 × DPR 缩放，整枚图标才落在框内。
            icon_lb.ensurePolished()
            _cr = icon_lb.contentsRect()
            _sz = int(icon_lb.width() or 18)
            _cw = _cr.width() if 0 < _cr.width() < _sz else max(1, _sz - 2)
            _ch = _cr.height() if 0 < _cr.height() < (icon_lb.height() or 18) \
                else max(1, int(icon_lb.height() or 18) - 2)
            _dpr = 1.0
            _scr = QGuiApplication.primaryScreen()
            if _scr:
                _dpr = _scr.devicePixelRatio() or 1.0
            _scaled = pm.scaled(max(1, int(round(_cw * _dpr))),
                                max(1, int(round(_ch * _dpr))),
                                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            _scaled.setDevicePixelRatio(_dpr)
            _scaled = self._pz_round_icon(_scaled, 3)
            icon_lb.setAlignment(Qt.AlignCenter)
            icon_lb.setPixmap(_scaled)
            icon_lb.setVisible(True)
        else:
            icon_lb.clear()
            icon_lb.setVisible(False)
        name = e.get("name") or ""
        short = name if len(name) <= 10 else name[:10] + "…"
        text_lb.setText(short)

    def _pz_calc(self):
        """按数据来源分派：本机＝茗伊快照，在线＝JX3API。"""
        if self.pz_src == "api":
            self._pz_calc_api()
        else:
            self._pz_calc_local()

    def _pz_calc_local(self):
        if not _host_mod().jcl_calc or not getattr(self, "pz_ownerkey", None):
            return
        suit = int(str(self.pz_sel_suit.value).lstrip("s") or 1)
        mount = int(self.pz_sel_mount.value or 0)
        role = next((r for r in self.pz_roles if r["ownerkey"] == self.pz_ownerkey), None)
        role = role or {}
        # 2026-12-09：装备详情没有内置库了，全走魔盒 → 必须后台读，别卡窗口。
        w = getattr(self, "_pz_snap_worker", None)
        if w is not None and w.isRunning():
            # 上一个角色的读取还没回来：记一笔，等它结束再按最新选择重算；
            # 同时把 req 改成最新选择，让在途结果被判过期，不闪旧角色的属性。
            self._pz_pending = True
            self._pz_local_req = (self.pz_ownerkey, suit, mount)
            return
        self._pz_local_req = (self.pz_ownerkey, suit, mount)
        w = _host_mod().PzLocalSnapWorker(self.pz_ownerkey, suit, getattr(self, "pz_db", ""),
                              mount, self)
        w.done.connect(self._pz_local_done)
        self._pz_snap_worker = w
        self.pz_lb_state.setText("读取装备详情…")
        w.start()

    def _pz_local_done(self, payload):
        self._pz_snap_worker = None
        # 2026-12-10 竞态守卫：主页点角色→先按本机进页（起了本 worker），
        # 本机没这个角色又切到在线。本 worker 在途结果回来时 pz_src 已是 api，
        # 若照常回填会把在线右侧（点点回忆）覆盖成本机上一个角色（斩咎·苍云）。
        # 来源已不是本机就直接丢弃，绝不碰右侧面板。
        if getattr(self, "pz_src", "local") != "local":
            return
        req = getattr(self, "_pz_local_req", None)
        if payload.get("req") != req:
            # 过期结果：如果期间用户又切了角色/套装，按最新选择重来一次
            if getattr(self, "_pz_pending", False):
                self._pz_pending = False
                self._pz_calc()
            return                          # 用户已切角色/套装，丢掉过期结果
        if payload.get("err"):
            self.pz_lb_state.setText(("读取失败：" + payload["err"])[:44])
            if getattr(self, "_pz_pending", False):
                self._pz_pending = False
                self._pz_calc()
            return
        ownerkey, suit, mount = req
        role = next((r for r in getattr(self, "pz_roles", [])
                     if r["ownerkey"] == ownerkey), None) or {}
        if not mount:
            mount = _host_mod().jcl_calc.FORCE_MOUNT.get(role.get("force", 0), 10268)
        try:
            raw, err = _host_mod().jcl_calc.calc_attributes(
                payload.get("snap") or {}, mount=mount, engine=self.pz_eng)
        except Exception as e:               # noqa: BLE001
            raw, err = {}, "%s: %s" % (type(e).__name__, e)
        res = {
            "ok": not err, "err": err,
            "show": payload.get("show") or [], "raw": raw,
            "formatted": _host_mod().jcl_calc.format_attrs(raw, mount=mount) if not err else [],
            "missing": payload.get("missing") or [], "mount": mount,
            "mount_name": _host_mod().jcl_calc.MOUNT_NAMES.get(mount, "心法%s" % mount),
        }
        self.pz_cur = res

        qcolor = {1: "#C8C8C8", 2: "#4CD964", 3: "#3E9BFF", 4: "#A855F7", 5: "#FF9F0A"}
        # 部位固定槽位：两列顺序写死在版式里，这里只按 pos 回填内容。
        bypos = {s.get("pos"): s for s in (res.get("show") or [])}
        for key, rw in self.pz_rows.items():
            s = bypos.get(key)
            rw["row"].setVisible(True)
            if not s:                       # 该部位没装备：留空槽，避免两列错行
                rw["icon"].clear()
                rw["icon"].setText("")
                rw["icon"].setToolTip("")
                rw["icon"].setStyleSheet("")
                rw["rare"].hide()
                rw["name"].setText("—")
                rw["stars"].setText("")
                rw["q"].setText("")
                rw["score"].setText("")
                rw["props"].setText("")
                rw["hole"].setText("")
                for k in ("ei_s", "ei_b"):
                    rw[k].clear()
                    rw[k].setToolTip("")
                rw["et_s"].setText("")
                rw["et_b"].setText("")
                self._pz_clear_stones(rw["sbox"])
                continue
            # 魔盒口径：精炼到「这件装备自己的上限」才加游戏内金色包角。
            # 装备详情里的 MaxStrengthLevel 有 6 满也有 8 满，不能统一按 8 判。
            try:
                _cap = int(s.get("max_strength") or 0)
            except (TypeError, ValueError):
                _cap = 0
            _full_refine = _cap > 0 and int(s.get("strength") or 0) >= _cap
            pm = self._pz_pixmap(s.get("icon_id"), 34, gold=_full_refine)
            # 2026-11-29：装备图标也不再弹装备名（用户要求悬停框全清）
            if pm is not None:
                rw["icon"].setPixmap(pm)
                rw["icon"].setToolTip("")
            else:
                # 没有本地图标就留一个干净的圆角空槽，不再画「◇」菱形占位
                rw["icon"].clear()
                rw["icon"].setText("")
                rw["icon"].setToolTip("")
            qc = qcolor.get(int(s.get("quality") or 0), "#8A8A8A")
            rw["icon"].setStyleSheet(
                "QLabel#pzEqIcon{border:1px solid %s;border-radius:6px;"
                "background:transparent;}" % qc)
            rw["rare"].setVisible(bool(s.get("special")))
            nm = s["name"] or "—"
            rw["name"].setText(nm if len(nm) <= 9 else nm[:9] + "…")
            # 2026-11-29：用户要求删掉装备行的悬停框，保持界面干净。
            rw["name"].setToolTip("")
            st = int(s.get("strength") or 0)
            rw["stars"].setText(("★" * st) if st else "")
            rw["q"].setText("+%d" % st if st else "")
            # ② 装分 + 词条（“3119 体质 力道 外攻 破防 无双”）
            rw["score"].setText(str(int(s.get("score") or 0)) if s.get("score") else "")
            props = [p for p in (s.get("props") or [])
                     if p[0] not in ("外防", "内防", "防御")]
            ptxt = " ".join(p[0] for p in props[:5])
            rw["props"].setText(ptxt)
            rw["props"].setMinimumWidth(rw["props"].fontMetrics().horizontalAdvance(ptxt) + 3)
            rw["props"].setToolTip("")
            # ③ 五行石图标 + 孔属性（会效/会心 这种）
            holes = s.get("holes") or []
            htxt = "/".join(holes[:4])
            rw["hole"].setText(htxt)
            rw["hole"].setMinimumWidth(rw["hole"].fontMetrics().horizontalAdvance(htxt) + 3)
            rw["hole"].setToolTip("")
            self._pz_clear_stones(rw["sbox"])
            for stone in (s.get("stones") or [])[:3]:
                sm = self._pz_stone_pixmap(stone.get("icon"), 14,
                                          level=stone.get("level") or 0)
                sl = QLabel()
                sl.setFixedSize(14, 14)
                if sm is not None:
                    sl.setPixmap(sm)
                else:
                    sl.setText("·")
                sl.setToolTip("")
                rw["sbox"].addWidget(sl)
            # ④ 小附魔 / 五彩石·大附魔（图标用条目自己的，名称前带 小·/石·/大· 区分）
            sm_e = (s.get("small_ench") or [])
            bg_e = (s.get("big_ench") or [])
            st_e = (s.get("stone_ench") or [])
            self._pz_fill_ench(rw["ei_s"], rw["et_s"], "小", sm_e)
            # 右侧槽位：五彩石优先（只有武器/暗器有），没有五彩石才显示大附魔
            self._pz_fill_ench(rw["ei_b"], rw["et_b"],
                               "石" if st_e else "大", st_e or bg_e)
        pass
        self.pz_lb_score.setText(str(int(role.get("score", 0) or 0)))
        self.pz_lb_role.setText("%s · %s" % (role.get("name", ""), role.get("force_cn", "")))
        mount_name = res.get("mount_name", "") or "—"
        self.pz_lb_mount.setText(mount_name)
        self.pz_lb_force.setText("%s · 第%d套" % (role.get("force_cn", ""), suit))
        force_cn = role.get("force_cn", "")
        # 属性卡头部写的是心法名 → 优先配心法图标（10698=孤锋诀），
        # 找不到该心法图标才退回门派徽标，最后退回 emoji。
        mount_id = int(res.get("mount") or 0)
        pm_m = self._pz_school_pixmap(mount_id, 40, kind="xinfa")
        if pm_m is None and force_cn:
            pm_m = self._pz_school_pixmap(force_cn, 40, kind="school")
        if pm_m is not None:
            self.pz_mount_icon.setText("")
            self.pz_mount_icon.setPixmap(pm_m)
            self.pz_mount_icon.setToolTip(mount_name)
        else:
            self.pz_mount_icon.setPixmap(QPixmap())
            self.pz_mount_icon.setText(_host_mod().FORCE_ICON.get(force_cn, "◆"))
            self.pz_mount_icon.setToolTip(mount_name)
        self.pz_lb_meta.setText("Lv.%s · %d 件装备" % (
            role.get("level", "") or "-", len(res.get("show") or [])))
        # 快照时间：本机数据来自茗伊 OwnerInfo.time（unix 秒），与快照页同口径
        self.pz_lb_snap.setText(self._snap_stamp(role.get("time")))
        # 行名随职业变（治疗量 / 根骨…），按位置同步标签再填值
        fm = res.get("formatted") if (res.get("ok") and res.get("formatted")) else []
        for i, (r, nl, vl) in enumerate(self.pz_attr_rows):
            if i < len(fm):
                nl.setText(fm[i][0])
                vl.setText(fm[i][1])
                r.setVisible(True)
            else:
                vl.setText("—")
                r.setVisible(False)
        # 工具条上不再重复角色/心法（属性卡头部已有），只在缺失或出错时提示
        if res.get("missing"):
            self.pz_lb_state.setText("缺装备详情：%s" % "、".join(
                res["missing"][:4]))
        else:
            self.pz_lb_state.setText("")
        if res.get("err"):
            self.pz_lb_state.setText(res["err"][:44])
        # 期间用户又切了角色/套装 → 用最新选择再跑一次
        if getattr(self, "_pz_pending", False):
            self._pz_pending = False
            self._pz_calc()

    def _pz_sync_src_ui(self):
        """在线模式下套装/心法/导出配装码都没有意义，禁掉避免误操作。"""
        api = (self.pz_src == "api")
        for w in (getattr(self, "pz_sel_suit", None),
                  getattr(self, "pz_sel_mount", None)):
            if w is not None:
                w.setEnabled(not api)
        btn = getattr(self, "pz_btn_export", None)
        if btn is not None:
            # 禁用态在这个自绘按钮上看不出区别，直接隐藏更清楚
            btn.setVisible(not api)
            btn.setEnabled(not api)
            btn.setToolTip("在线数据没有本地装备库，导不出配装码")

    def _pz_set_src(self, key, persist=True):
        key = key if key in ("local", "api") else "local"
        self.pz_src = key
        self.pz_sel_src.set_value(key)
        if persist:
            self.cfg["pz_src"] = key
            self._save_cfg()
        self._pz_sync_src_ui()

    def _pz_on_src(self, key):
        if key not in ("local", "api") or key == self.pz_src:
            return
        self._pz_set_src(key)
        if key == "api":
            if not self.pz_api_role:
                role = next((r for r in (self.pz_roles or [])
                             if r["ownerkey"] == getattr(self, "pz_ownerkey", None)), None)
                if role:
                    self.pz_api_role = {
                        "name": str(role.get("name") or ""),
                        "server": _host_mod().BoxApi.jx3api_server_hint(role.get("server") or ""),
                    }
            if not (self.pz_api_role or {}).get("name"):
                self.pz_lb_state.setText("先选一个角色")
                return
            self._pz_calc()
            return
        # 切回本机：在线项失效，把选择落回一个真实角色
        self.pz_api_role = None
        keys = [r["ownerkey"] for r in (self.pz_roles or [])]
        if keys and getattr(self, "pz_ownerkey", None) not in keys:
            self.pz_sel_role.set_value(keys[0], notify=False)
            self.pz_ownerkey = keys[0]
        self._pz_load_suits()

    def _pz_api_key(self):
        t = self.pz_api_role or {}
        if not t.get("name"):
            return ""
        return "api:%s|%s" % (t.get("name") or "", t.get("server") or "")

    def _pz_calc_api(self, force=False):
        """在线取整身装备。命中缓存就不发请求——一次请求 = 1 次令牌额度。"""
        if not _host_mod().jcl_calc:
            return
        t = self.pz_api_role or {}
        name, server = str(t.get("name") or ""), str(t.get("server") or "")
        if not name or not server:
            self.pz_lb_state.setText("缺角色名或区服，查不了在线数据")
            return
        hit = self.pz_api_cache.get((name, server))
        if hit and not force:
            self._pz_render_api(hit[0], cached=True)
            return
        tok = str(self.cfg.get("jx3api_token") or "").strip()
        if not tok:
            self._pz_api_fail("还没有填 JX3API 令牌")
            return
        if self.pz_api_worker is not None:
            return
        self.pz_lb_state.setText("在线查询中…")
        # 套装/心法位立刻换成在线语义，别再挂着本机角色的「第1套 / 某心法」；
        # 查询回来后 _pz_render_api 会填成接口给的真实类型（秘境挑战/PVP 等）
        self.pz_sel_suit.set_items([("pending", "当前配装", None)], "pending")
        self.pz_sel_mount.set_items([], None)
        w = _host_mod().PzEquipWorker(name, server, tok, self)
        self.pz_api_worker = w
        key = (name, server)
        w.done.connect(lambda r, k=key: self._pz_api_done(r, k))
        w.finished.connect(self._pz_api_worker_done)
        w.start()

    def _pz_api_worker_done(self):
        _host_mod()._retire_slot(self, "pz_api_worker", self.sender())

    def _pz_api_box_worker_done(self):
        _host_mod()._retire_slot(self, "pz_api_box_worker", self.sender())

    def _pz_api_done(self, r, key):
        # 对称守卫：在线查询在途时用户切回本机，结果回来不能盖掉本机右侧。
        if getattr(self, "pz_src", "local") != "api":
            return
        if r.get("ok"):
            data = r.get("data") or {}
            self.pz_api_cache[key] = (data, time.time())
            self._pz_api_fill_box(data)
            self._pz_render_api(data)
            return
        self._pz_api_fail(str(r.get("err") or "在线查询失败"))

    def _pz_api_fill_box(self, data, force=False):
        """按在线装备的 tabIndex 去魔盒拿权威详情（图标 ID / tooltip 原文）。

        魔盒接口免费、不计 JX3API 额度；fetch_equip_online 自带磁盘缓存，
        同一件装备只联网一次。缺失的装备留空，图标照常走 CDN 下载器。
        """
        if not _host_mod().jcl_calc:
            return
        tabs = []
        set_groups = {}      # setId -> [同套装备名]（取套装 5 部位定义用）
        for e in data.get("equipList") or []:
            if not isinstance(e, dict):
                continue
            try:
                tab = int(e.get("tabIndex") or 0)
            except (TypeError, ValueError):
                continue
            nm = str(e.get("itemName") or "")
            try:
                sid = int(e.get("setId") or 0)
            except (TypeError, ValueError):
                sid = 0
            if sid > 0 and nm:
                set_groups.setdefault(sid, []).append(nm)
            if tab > 0 and (force or tab not in self.pz_api_box_eq):
                # 带装备名，避免魔盒三分类撞号（同 id 不同装备）
                tabs.append((tab, nm))
        if not tabs:
            return
        if self.pz_api_box_worker is not None:
            return
        w = _host_mod().PzBoxEquipWorker(tabs, set_groups, self)
        # 渲染要用的在线装备数据挂在 worker 上：回调里用 sender() 认回自己，
        # 不用闭包捕获 w（闭包挂在 w 自己的信号上会形成 w→回调→w 的循环垃圾）
        w._render_data = data
        w.done.connect(self._pz_api_box_eq_done)
        w.finished.connect(self._pz_api_box_worker_done)
        self.pz_api_box_worker = w
        w.start()

    def _pz_api_box_eq_done(self, out):
        """魔盒装备详情回来了：合并并重画在线那套（sender() 即发出信号的 worker）"""
        w = self.sender()
        if w is None or getattr(self, "pz_src", "local") != "api":
            return   # 魔盒详情在途期间已切回本机：丢弃，别重画在线数据
        self.pz_api_box_eq.update(out or {})
        if getattr(w, "set_defs", None):
            self.pz_api_set_defs.update(w.set_defs)
        _host_mod().MainWindow._PZ_PM_CACHE.clear()
        data = getattr(w, "_render_data", None)
        if data is None:
            return
        self._pz_render_api(data, cached=True)
        # 12-11 用户截图发现：魔盒详情还没回来时点装备，浮层只显示 API
        # 那半截（无特效/品质/装分），之后 box 数据到了也不会自动补。
        # 这里把当前开着的浮层重开一次，用刚到的 box_eq 补齐完整详情。
        key = getattr(self, "_pz_pop_key", None)
        pop = getattr(self, "_pz_pop", None)
        if key and pop is not None and pop.isVisible():
            self._pz_detail_open(key)

    def _pz_api_fail(self, msg):
        """在线查不到：清空页面 + 一行原因；从首页跳过来的再补一个说明。"""
        self._pz_show_empty()
        self.pz_lb_state.setText("在线查不到：%s" % msg[:40])
        self.pz_lb_meta.setText("")
        if self._pz_api_from_jump:
            self._pz_api_from_jump = False
            _host_mod().MessageDialog(
                self, "查不到这个角色的装备",
                "本机茗伊库里没有它的装备快照，在线也没查到。\n\n"
                "%s\n\n"
                "请用这个角色在本机进一次游戏（本地快照才会更新并显示装备），"
                "或在设置页填好 JX3API 令牌后再查。" % msg, "warn").exec()

    def _pz_render_api(self, d, cached=False):
        """把 /calcd/attribute 的结果铺到现有版式上（字段口径与茗伊一致）。"""
        qcolor = {1: "#C8C8C8", 2: "#4CD964", 3: "#3E9BFF", 4: "#A855F7", 5: "#FF9F0A"}
        items = {}
        for e in d.get("equipList") or []:
            if not isinstance(e, dict):
                continue
            try:
                items[int(e.get("itemIndex"))] = e
            except (TypeError, ValueError):
                continue
        rev = {v: k for k, v in (_host_mod().jcl_calc.POS or {}).items()}
        # 2026-12-08：在线详情源，按部位 key 存当前在线装备自己那条记录。
        # 详情浮层只读这里，绝不再读 pz_cur（那是上一次本机角色的装备，
        # 点"拂照"弹出"饮欢"的根因）。
        self.pz_api_detail = {}
        for key, rw in self.pz_rows.items():
            e = items.get(rev.get(key, -1))
            if e:
                self.pz_api_detail[key] = e
            rw["row"].setVisible(True)
            if not e:                       # 该部位没装备：留空槽，别错行
                rw["icon"].clear()
                rw["icon"].setText("")
                rw["icon"].setToolTip("")
                rw["icon"].setStyleSheet("")
                rw["rare"].hide()
                rw["name"].setText("—")
                rw["stars"].setText("")
                rw["q"].setText("")
                rw["score"].setText("")
                rw["props"].setText("")
                rw["hole"].setText("")
                for k in ("ei_s", "ei_b"):
                    rw[k].clear()
                    rw[k].setToolTip("")
                rw["et_s"].setText("")
                rw["et_b"].setText("")
                self._pz_clear_stones(rw["sbox"])
                continue
            def _int(v):
                try:
                    return int(v or 0)
                except (TypeError, ValueError):
                    return 0
            cap, st = _int(e.get("maxStrengthLevel")), _int(e.get("strengthLevel"))
            icon_id = _int(e.get("iconId"))
            # 2026-12-08：在线装备不再查本机茗伊库。本机库装的是另一个角色的
            # 数据（如本机"饮欢"套 vs 在线"拂照"套），按 tabIndex 兜底必然串号。
            # 图标 ID 一律以魔盒按 tabIndex 拿到的权威详情为准，再走 CDN 下载。
            box_eq = self.pz_api_box_eq.get(_int(e.get("tabIndex"))) or {}
            icon_id = _int(box_eq.get("_IconID")) or icon_id
            pm = self._pz_pixmap(icon_id, 34, gold=(cap > 0 and st >= cap))
            if pm is not None:
                rw["icon"].setPixmap(pm)
            else:
                rw["icon"].clear()
            rw["icon"].setText("")
            rw["icon"].setToolTip("")
            qc = qcolor.get(_int(e.get("itemQuality")), "#8A8A8A")
            rw["icon"].setStyleSheet(
                "QLabel#pzEqIcon{border:1px solid %s;border-radius:6px;"
                "background:transparent;}" % qc)
            # 稀角标按魔盒详情判（精简 / 套装 / 技能触发），字段都在 box_eq 里
            rw["rare"].setVisible(bool(
                _host_mod().jcl_calc.is_special_equip(box_eq) if (_host_mod().jcl_calc and box_eq) else False))
            nm = str(e.get("itemName") or "—")
            rw["name"].setText(nm if len(nm) <= 9 else nm[:9] + "…")
            rw["name"].setToolTip("")
            rw["stars"].setText(("★" * st) if st else "")
            rw["q"].setText("+%d" % st if st else "")
            rw["score"].setText("")         # 在线接口不给单件装分，留空不编数
            props = [str(a.get("name")) for a in (e.get("itemAttrib") or [])
                     if isinstance(a, dict) and a.get("name")
                     and a.get("name") not in ("外防", "内防", "防御")]
            ptxt = " ".join(props[:5])
            rw["props"].setText(ptxt)
            rw["props"].setMinimumWidth(
                rw["props"].fontMetrics().horizontalAdvance(ptxt) + 3)
            rw["hole"].setText("")
            rw["hole"].setMinimumWidth(0)
            self._pz_clear_stones(rw["sbox"])
            for stone in (e.get("mountDiamond") or [])[:3]:
                if not isinstance(stone, dict):
                    continue
                _slv = _int(stone.get("level") or stone.get("Level")
                            or stone.get("stoneLevel"))
                sm = self._pz_stone_pixmap(
                    _int(stone.get("iconId") or stone.get("IconID")
                         or stone.get("icon")), 14, level=_slv)
                sl = QLabel()
                sl.setFixedSize(14, 14)
                if sm is not None:
                    sl.setPixmap(sm)
                else:
                    sl.setText("·")
                sl.setToolTip("")
                rw["sbox"].addWidget(sl)
            small = [{"name": (e.get("minEnchant") or {}).get("itemName")}]
            small = [x for x in small if x["name"]]
            big = [{"name": (e.get("maxEnchant") or {}).get("itemName")}]
            big = [x for x in big if x["name"]]
            # colorDiamond 是五彩石，不能塞进"大附魔"（12-09 修）
            cd = (e.get("colorDiamond") or {}).get("itemName")
            stone = [{"name": cd}] if cd else []
            self._pz_fill_ench(rw["ei_s"], rw["et_s"], "小", small)
            self._pz_fill_ench(rw["ei_b"], rw["et_b"],
                               "石" if stone else "大", stone or big)

        # 右侧属性面板：直接用接口算好的 panelList，不再本地重算（会缺套装/心法加成）
        panel = {}
        for p in d.get("panelList") or []:
            if isinstance(p, dict) and p.get("name"):
                panel[str(p["name"])] = p

        def pick(*names):
            """先精确匹配，再按包含关系兜底（接口对内外功/治疗的字段名不统一）。"""
            for n in names:
                if n in panel:
                    return panel[n]
            for k, p in panel.items():
                if any(n in k for n in names):
                    return p
            return {}

        def fmt(p):
            v, pc = (p.get("value"), p.get("percent")) if p else (None, None)
            try:
                if pc is None:
                    return "%d" % int(v or 0)
                if v:
                    return "%d / %.2f%%" % (int(v), float(pc))
                return "%.2f%%" % float(pc)
            except (TypeError, ValueError):
                return "—"

        # 内功职业接口给「内功攻击」，治疗给「治疗量」，主属性按心法给单项
        atk = pick("面板攻击", "内功攻击", "外功攻击", "攻击量")
        heal = bool(pick("治疗量", "面板治疗")) and not pick("面板攻击", "内功攻击", "外功攻击")
        main = next((n for n in ("力道", "身法", "元气", "根骨") if n in panel), "力道")
        vals = [
            ("治疗量" if heal else "面板攻击",
             fmt(pick("治疗量", "面板治疗") if heal else atk)),
            ("基础治疗量" if heal else "基础攻击",
             fmt(pick("基础治疗量", "基础治疗") if heal
                 else pick("基础攻击", "基础内功攻击", "基础外功攻击"))),
            ("会心", fmt(pick("会心等级", "会心"))),
            ("会心效果", fmt(pick("会心效果等级", "会心效果"))),
            ("加速", fmt(pick("加速等级", "加速"))),
            (main, fmt(panel.get(main) or {})),
            ("破防", fmt(pick("破防等级", "破防"))),
            ("无双", fmt(pick("无双等级", "无双"))),
            ("最大气血值", fmt(pick("气血上限", "气血", "气血最大值"))),
            ("御劲", fmt(pick("御劲等级", "御劲"))),
            ("化劲", fmt(pick("化劲等级", "化劲"))),
        ]
        for i, (r, nl, vl) in enumerate(self.pz_attr_rows):
            if i < len(vals):
                nl.setText(vals[i][0])
                vl.setText(vals[i][1])
                r.setVisible(True)
            else:
                vl.setText("—")
                r.setVisible(False)
        try:
            score = int(d.get("equipScore") or 0)
        except (TypeError, ValueError):
            score = 0
        self.pz_lb_score.setText(str(score) if score else "—")
        force = str(d.get("forceName") or "")
        self.pz_lb_role.setText("%s · %s" % (d.get("roleName") or "", force))
        kf_name = str(d.get("kungfuName") or "—")
        self.pz_lb_mount.setText(kf_name)
        self.pz_lb_force.setText("%s · %s" % (force, d.get("equipType") or ""))
        n_eq = sum(1 for i in items if 0 <= i <= 12)   # 只数 13 个装备槽，坐骑不算
        self.pz_lb_meta.setText("%s · %d 件装备" % (
            d.get("seasonName") or "-", n_eq))
        # 在线是实时拉取，没有本机快照时间；留空避免误导
        self.pz_lb_snap.setText("")
        # 套装/心法下拉跟着在线数据走，别留着上一个本机角色的「第1套 / 毒经」
        try:
            kf_id = int(d.get("kungfuId") or 0)
        except (TypeError, ValueError):
            kf_id = 0
        # 套装/心法下拉跟着在线数据走，别留着上一个本机角色的「第1套 / 毒经」
        _suit_txt = str(d.get("equipType") or "当前配装")
        self.pz_sel_suit.set_items([("api", _suit_txt, None)], "api")
        self.pz_sel_mount.set_items([(kf_id or 0, kf_name, None)], kf_id or 0)
        pm_m = self._pz_school_pixmap(kf_id, 40, kind="xinfa") if kf_id else None
        if pm_m is None and force:
            pm_m = self._pz_school_pixmap(force, 40, kind="school")
        if pm_m is not None:
            self.pz_mount_icon.setText("")
            self.pz_mount_icon.setPixmap(pm_m)
        else:
            self.pz_mount_icon.setPixmap(QPixmap())
            self.pz_mount_icon.setText(_host_mod().FORCE_ICON.get(force, "◆"))
        self.pz_mount_icon.setToolTip(kf_name)
        stamp = ""
        try:
            ct = int(d.get("cacheTime") or 0)
            if ct:
                stamp = time.strftime("%m-%d %H:%M", time.localtime(ct))
        except (TypeError, ValueError):
            pass
        bits = ["在线 %s" % stamp if stamp else "在线"]
        if cached:
            bits.append("未重复请求")
        self.pz_lb_state.setText(" · ".join(bits))

    def _pz_refresh_api_list(self, force=False):
        """在线模式：本地角色照旧读（方便随时切回本机），额外补一条在线项。"""
        # 同 _pz_refresh：用设置里的客户端路径，game_dir 是幽灵键。
        db = _host_mod().jcl_calc.find_equip_db(os.path.dirname(self._money_root()))
        self.pz_db = db or ""
        self.pz_roles = (sorted(_host_mod().jcl_calc.list_roles(db),
                                key=lambda r: r.get("time", 0), reverse=True)
                         if db else [])
        items = [(r["ownerkey"], "%s · %s" % (r["name"], r["force_cn"] or r["server"]),
                  None) for r in self.pz_roles]
        t = self.pz_api_role or {}
        if t.get("name"):
            k = self._pz_api_key()
            if k not in [x[0] for x in items]:
                items.insert(0, (k, "%s（在线）" % t["name"], None))
            self.pz_sel_role.set_items(items, k)
            self.pz_ownerkey = k
            self._pz_sync_src_ui()
            self._pz_calc_api(force=force)
            return
        self.pz_sel_role.set_items(items, items[0][0] if items else None)
        self.pz_ownerkey = items[0][0] if items else None
        self._pz_sync_src_ui()

    def _pz_load_suits(self):
        if not _host_mod().jcl_calc or not getattr(self, "pz_ownerkey", None):
            return
        self.pz_suits = _host_mod().jcl_calc.list_suits(self.pz_ownerkey, getattr(self, "pz_db", ""))
        role = next((r for r in self.pz_roles if r["ownerkey"] == self.pz_ownerkey), None)
        items = [("s%d" % s, "第%d套" % s, None) for s in self.pz_suits]
        default_suit = "s%d" % (role["suit"] if role and role["suit"] in self.pz_suits
                                else (self.pz_suits[0] if self.pz_suits else 1))
        self.pz_sel_suit.set_items(items, default_suit)
        # 心法跟着角色门派走：只列该门派的心法，不再把 30 个心法全摊开。
        force = int(role.get("force") or 0) if role else 0
        mount_ids = list(_host_mod().jcl_calc.FORCE_MOUNTS.get(force) or ())
        # 2026-12-10：优先用武器 desc 反推的真实心法（如斩咎=铁骨衣非分山劲、
        # 风戾=铁牢律非傲血战意），只在反推不出时才回退门派输出心法。
        default_mount = int((role or {}).get("mount") or 0) or _host_mod().jcl_calc.FORCE_MOUNT.get(force)
        if not mount_ids and role:
            fname = str(role.get("force_cn") or "")
            default_mount = _host_mod().jcl_calc.FORCE_NAME_MOUNT.get(fname, default_mount)
            if default_mount:
                mount_ids = [default_mount]
        if not mount_ids:
            mount_ids = sorted(_host_mod().jcl_calc.MOUNT_NAMES)
        if default_mount not in mount_ids:
            default_mount = mount_ids[0]
        mitems = [(k, _host_mod().jcl_calc.MOUNT_NAMES.get(k, "x"), None) for k in mount_ids]
        self.pz_sel_mount.set_items(mitems, default_mount)
        self.pz_sel_mount.set_value(default_mount)
        self._pz_calc()

    def _pz_on_role(self, key):
        self.pz_ownerkey = key
        if isinstance(key, str) and key.startswith("api:"):
            name, _, srv = key[4:].partition("|")
            self.pz_api_role = {"name": name, "server": srv}
            self._pz_set_src("api")
            self._pz_calc()
            return
        if self.pz_src == "api":
            # 在线模式下点回本机角色：来源也跟着切回本机
            self._pz_set_src("local")
            self.pz_api_role = None
        self._pz_load_suits()

    def _pz_on_suit(self, key):
        self._pz_calc()

    def _pz_on_mount(self, key):
        self._pz_calc()

    def _pz_open_online(self, name, server, jump=False):
        """把配装页切到「在线查询」并查这个角色。"""
        self._ensure_page(14)
        self.pz_api_role = {"name": str(name), "server": str(server)}
        self._pz_api_from_jump = bool(jump)
        self._pz_set_src("api")
        k = self._pz_api_key()
        items = [(x[0], x[1], x[2]) for x in (self.pz_sel_role.items or [])]
        if k not in [x[0] for x in items]:
            items.insert(0, (k, "%s（在线）" % name, None))
        self.pz_sel_role.set_items(items, k)
        self.pz_ownerkey = k
        self._pz_sync_src_ui()
        self._pz_calc()
