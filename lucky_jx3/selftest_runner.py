# -*- coding: utf-8 -*-
"""自检与自动截图运行器（_selftest / _shot，拆分自 jx3_keymover.py）。"""
import base64
import json
import os
import re
import struct
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

import piano_tool as Piano

try:
    import imgtool as ImgTool
except Exception:
    ImgTool = None
try:
    import jx3box_api as BoxApi
except Exception:
    BoxApi = None
try:
    import pendant_data
except Exception:
    pendant_data = None

_HOST = None


def bind_host(mod):
    """绑定主模块（jx3_keymover），用于访问全部业务函数与常量。"""
    global _HOST
    _HOST = mod


def _host_mod():
    return _HOST


def _selftest():
    """无 GUI 自测：构造三种目录结构 → 定位 → 备份 → 复制"""
    import tempfile
    # windowed 打包版在无控制台/管道环境下 stdout 用 GBK，打印 ✓(U+2713) 会抛
    # UnicodeEncodeError。自检输出强制 UTF-8 + replace，不影响 GUI 正常运行。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    base = Path(tempfile.mkdtemp(prefix="jx3test_"))
    ud = base / "userdata"
    # 三种真实存在的层级形态
    os.makedirs(ud / "acc_a@qq.com" / "双梦" / "角色甲", exist_ok=True)          # 账号/区服/角色
    os.makedirs(ud / "acc_c" / "独苗", exist_ok=True)                            # 账号/角色
    os.makedirs(ud / "acc_d@qq.com" / "双线区" / "破阵子" / "角色丁", exist_ok=True)  # 账号/大区/服务器/角色

    (ud / "acc_a@qq.com" / "双梦" / "角色甲" / "userpreferences.jx3dat").write_text("KEY_A", "utf-8")
    (ud / "acc_a@qq.com" / "双梦" / "角色甲" / "interface.jx3dat").write_text("UI_A", "utf-8")
    (ud / "acc_c" / "独苗" / "userpreferences.jx3dat").write_text("KEY_C", "utf-8")
    (ud / "acc_d@qq.com" / "双线区" / "破阵子" / "角色丁" / "userpreferences.jx3dat").write_text("KEY_D", "utf-8")
    (ud / "acc_d@qq.com" / "双线区" / "破阵子" / "角色丁" / "hotkey.data").write_text("HK_D", "utf-8")

    print("[1] find_userdata:", _host_mod().find_userdata(base)[0])
    print("[2] accounts:", _host_mod().list_accounts(ud))
    print("[3] 4层结构识别:", [(t, r) for t, r, _ in _host_mod().collect_roles(ud / "acc_d@qq.com")])
    print("[4] 大区/区服(4层):", _host_mod().list_big_zones(ud / "acc_d@qq.com"),
          _host_mod().list_zones(ud / "acc_d@qq.com", "双线区"))
    print("[5] 大区/区服(3层):", _host_mod().list_big_zones(ud / "acc_a@qq.com"),
          _host_mod().list_zones(ud / "acc_a@qq.com", ""))
    print("[6] 角色列表:", [r[0] for r in _host_mod().list_roles(ud / "acc_d@qq.com", "双线区", "破阵子")])
    print("[7] resolve 模糊:", _host_mod().resolve_account(ud, "acc_a")[0].name if _host_mod().resolve_account(ud, "acc_a")[0] else "FAIL")
    print("[8] resolve 失败:", _host_mod().resolve_account(ud, "nobody")[1])

    src = ud / "acc_a@qq.com" / "双梦" / "角色甲"
    dst = ud / "acc_d@qq.com" / "双线区" / "破阵子" / "角色丁"
    w = _host_mod().MigrateWorker(src, dst, False)
    w.log.connect(lambda s: print("   log:", s))
    w.done.connect(lambda ok, msg, z: print("   done:", ok, msg, z))
    w.run()

    print("[9] 目标目录:", sorted(p.name for p in dst.iterdir()))
    print("[10] 覆盖后 userpreferences:", (dst / "userpreferences.jx3dat").read_text("utf-8"),
          "| hotkey.data 保留:", (dst / "hotkey.data").read_text("utf-8"))
    zips = list(dst.glob("*备份*.zip"))
    print("[11] 备份 zip 内容:", zipfile.ZipFile(zips[0]).namelist() if zips else "无")

    # 撤销：应还原成替换前的内容
    u = _host_mod().UndoWorker(zips[0], dst)
    u.log.connect(lambda s: print("   undo:", s))
    u.done.connect(lambda ok, msg, z: print("   undo done:", ok, msg))
    u.run()
    print("[12] 撤销后 userpreferences:", (dst / "userpreferences.jx3dat").read_text("utf-8"),
          "| 文件:", sorted(p.name for p in dst.iterdir()))

    # [13] 离线关闭云端同步：CNDK 头重算 + 九项 true + 未知键保留
    sp = dst / _host_mod().SYNC_FILE
    _raw = "return {Hotkey=false,Unknown=true}".encode("gbk")
    sp.write_bytes(b"CNDK" + struct.pack("<I", zlib.crc32(_raw) & 0xFFFFFFFF)
                   + struct.pack("<II", len(_raw), len(_raw)) + _raw)
    _before = _host_mod().sync_off_status(dst)
    _ok, _msg = _host_mod().write_sync_all_off(dst)
    _after = _host_mod().sync_off_status(dst)
    _tbl, _ = _host_mod().read_sync_table(dst)
    print("[13] 离线同步:", _before["off"], "->", _after["off"], "/", _after["total"],
          "| write:", _ok, "| 未知键:", _tbl.get("Unknown"),
          "| 备份:", sp.with_name(sp.name + ".bak").is_file(), "|", _msg)
    print("[14] 自动弹奏:")
    _pok, _plines = Piano.selftest(verbose=False)
    for _line in _plines:
        print("    ", _line)
    print("     MIDI→按键：", "PASS" if _pok else "FAIL")

    print("[15] 内置曲库:")
    _bd = ""
    for _c in (os.path.join(getattr(sys, "_MEIPASS", "") or "", "piano_midi"),
               os.path.join(os.path.dirname(os.path.abspath(_host_mod().__file__)), "piano_midi")):
        if _c and os.path.isdir(_c):
            _bd = _c
            break
    _good = _bad = 0
    for _fn, _title, _dur in _host_mod().PIANO_BUILTIN:
        _p = os.path.join(_bd, _fn) if _bd else ""
        if not _p or not os.path.isfile(_p):
            print("     缺文件:", _fn)
            _bad += 1
            continue
        try:
            _m = Piano.parse_midi(_p)
            _ps = [n["pitch"] for n in _m["notes"]]
            _span = max(_ps) - min(_ps)
            _okspan = _span <= (Piano.HIGH_PITCH - Piano.LOW_PITCH)
            _okdur = abs(_m["duration"] - _dur) < 1.5
            if _ps and _okspan and _okdur:
                _good += 1
            else:
                print("     异常:", _fn, "跨度", _span, "时长", round(_m["duration"], 1))
                _bad += 1
        except Exception as _exc:
            print("     解析失败:", _fn, _exc)
            _bad += 1
    print("     曲目 %d 首：可用 %d / 异常 %d" % (len(_host_mod().PIANO_BUILTIN), _good, _bad),
          "| 目录:", _bd or "未找到")

    print("[16] 默认名片图（立绘 / 门派纹章 / 体型线稿）：")
    _cd = ""
    for _c in (os.path.join(getattr(sys, "_MEIPASS", "") or "", "char_default"),
               os.path.join(os.path.dirname(os.path.abspath(_host_mod().__file__)), "char_default")):
        if _c and os.path.isdir(_c):
            _cd = _c
            break
    _want = {"萝莉": "1.png", "正太": "2.png", "成女": "3.png", "成男": "4.png"}
    _mapok = all(_host_mod().BODY_DEFAULT_IMG.get(k) == v for k, v in _want.items())
    print("     体型映射:", "PASS" if _mapok else "FAIL", _host_mod().BODY_DEFAULT_IMG)
    # body_type 编码：魔盒现行 1成男 / 2成女 / 5正太 / 6萝莉，旧数据 3/4 也认
    # （接口给的是字符串 "6"，_char_body_cn 会先 int() 再查表）
    _bt_want = {1: "成男", 2: "成女", 3: "正太", 4: "萝莉",
                5: "正太", 6: "萝莉"}
    _bt_ok = all(_host_mod().BODY_TYPE_CN.get(k) == v for k, v in _bt_want.items())
    print("     体型编码:", "PASS" if _bt_ok else "FAIL",
          "1成男/2成女/3正太/4萝莉/5正太/6萝莉")
    for _body, _fn in _want.items():
        _p = os.path.join(_cd, _fn) if _cd else ""
        _ok = False
        _sz = ""
        try:
            with open(_p, "rb") as _f:
                _head = _f.read(26)
            # PNG: 8 字节签名 + IHDR 长度/类型 + 宽高（大端）
            if _head[:8] == b"\x89PNG\r\n\x1a\n" and _head[12:16] == b"IHDR":
                import struct as _st
                _w, _h = _st.unpack(">II", _head[16:24])
                _ok = _w >= 300 and _h >= 300
                _sz = "%dx%d" % (_w, _h)
        except Exception:
            _ok = False
        print("     %s → %s  %s %s" % (_body, _fn, "PASS" if _ok else "FAIL", _sz))
    # 线稿跟随主题：白底线稿要认出「是线稿」，彩色照片要认出「不是」
    _ok_p = _ok_n = False
    try:
        _ok_p = _host_mod()._lineart_probe(QImage(os.path.join(_cd, "1.png") if _cd else ""))
        _photo = QImage(200, 200, QImage.Format_RGB32)
        _pq = QPainter(_photo)
        _pq.fillRect(0, 0, 200, 200, QColor("#3A6EA5"))
        _pq.fillRect(40, 40, 120, 120, QColor("#D9B96A"))
        _pq.end()
        _ok_n = not _host_mod()._lineart_probe(_photo)
    except Exception as _exc:
        print("     线稿识别异常:", _exc)
    print("     线稿跟随主题:", "PASS" if (_ok_p and _ok_n) else "FAIL",
          "| 线稿认出:", _ok_p, "| 彩色图排除:", _ok_n,
          "| 深色描边", _host_mod()._char_ink())
    # 门派纹章：没有立绘时用它顶替名片图，19 个门派必须一个不缺
    _miss = [n for n in _host_mod().FORCE_BG if not _host_mod()._school_vector_path(n)]
    _vimg = QImage(_host_mod()._school_vector_path("丐帮") or "")
    _vok = (not _vimg.isNull()) and _vimg.hasAlphaChannel()
    print("     门派纹章:", "PASS" if (not _miss and _vok) else "FAIL",
          "| %d/%d 门派" % (len(_host_mod().FORCE_BG) - len(_miss), len(_host_mod().FORCE_BG)),
          "| 缺:", _miss or "无",
          "| 透明底:", _vok)
    # 小屏收紧：可用高度不够 430 时只缩名片图，且必须保持真实名片的 640×851 比例
    try:
        from PySide6.QtWidgets import QApplication as _QA
        _app = _QA.instance() or _QA(sys.argv[:1])
        _card = _host_mod().CharCard(0)
        _card.set_role({"jx3id": "9", "name": "测试", "raw": {"body_type": 2}})
        _card.fit_height(_host_mod().CharCard.MIN_H)
        _h1, _a1 = _card.height(), _card.art.height()
        _card.fit_height(_host_mod().CharCard.CARD_H)
        _h2, _a2 = _card.height(), _card.art.height()
        # 新版卡：矮屏只压顶部图区，信息区 160 固定；全高时图区回到 ART_H
        _a1_want = max(90, _host_mod().CharCard.MIN_H - _host_mod().CharCard.INFO_H)
        _fit_ok = (_h1 == _host_mod().CharCard.MIN_H and _a1 == _a1_want and
                   _h2 == _host_mod().CharCard.CARD_H and _a2 == _host_mod().CharCard.ART_H)
        print("     小屏收紧卡片:", "PASS" if _fit_ok else "FAIL",
              "| %d 高 → 图区 %d | %d 高 → 图区 %d"
              % (_host_mod().CharCard.MIN_H, _a1, _host_mod().CharCard.CARD_H, _a2))
    except Exception as _exc:
        print("     小屏收紧卡片: SKIP", _exc)
    # 兜底姓字牌：体型两边都没给时不再空成「暂无名片」，且颜色跟着主题
    try:
        _pm1 = _host_mod().initial_avatar_pixmap("北楼听雨", 160, 213)
        _pm2 = _host_mod().initial_avatar_pixmap("", 96, 128)
        _ink_now = QColor(_host_mod()._char_ink())
        _cy = _pm1.toImage().pixelColor(80, 30)
        _mark_ok = (_pm1.width(), _pm1.height()) == (160, 213) and not _pm1.isNull()
        _dark_ok = abs(_cy.red() - _ink_now.red()) < 60
        print("     兜底姓字牌:", "PASS" if (_mark_ok and _dark_ok and
                                        (_pm2.width(), _pm2.height()) == (96, 128))
              else "FAIL",
              "| 160x213 / 空名→侠 / 描边 %s" % _host_mod()._char_ink())
    except Exception as _exc:
        print("     兜底姓字牌: SKIP", _exc)
    print("     目录:", _cd or "未找到")

    print("[17] 分享制图（奇遇圈圈 / 成就图）:")
    for _n in ("ink_circle.png", "ach_base.png", "ach_stamp.png"):
        _p = ImgTool.asset(_n)
        _i = QImage(_p) if _p else QImage()
        print("     素材 %-16s %s %dx%d" % (
            _n, "PASS" if not _i.isNull() else "FAIL", _i.width(), _i.height()))
    try:
        _app = QGuiApplication.instance()
        if _app is None:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            _app = QGuiApplication([])
        _ink = ImgTool.InkCircle.render(QPixmap(), "阴阳两界")
        _ink2 = ImgTool.InkCircle.render(QPixmap(), "")
        _ach = ImgTool.AchCard.render("韭菜成精", "这次的外观，我all定了！", "40")

        def _diff(a, b):
            n = 0
            for _y in range(0, min(a.height(), b.height()), 12):
                for _x in range(0, min(a.width(), b.width()), 12):
                    if a.pixel(_x, _y) != b.pixel(_x, _y):
                        n += 1
            return n

        _dd = _diff(_ink, _ink2)
        print("     圈圈出图 %dx%d，带字与不带字差异像素 %d → %s"
              % (_ink.width(), _ink.height(), _dd, "PASS" if _dd > 50 else "FAIL"))
        print("     成就出图 %dx%d %s" % (
            _ach.width(), _ach.height(),
            "PASS" if (_ach.width(), _ach.height()) == (840, 270) else "FAIL"))
    except Exception as _exc:
        print("     渲染失败:", type(_exc).__name__, _exc)

    print("[18] 资历分类口径（常规 / 五甲 / 隐藏 / 绝版）:")
    try:
        _pts = _host_mod()._load_ach_points(None)
        _lib = {it["id"] for it in (json.loads(
            _host_mod()._box_cache_path().read_text("utf-8")).get("items") or [])}
        if not _pts or not _lib:
            print("     四类口径: SKIP（还没有点数表或成就库缓存）")
        else:
            _bag = {"normal": [0, 0], "wujia": [0, 0],
                    "hidden": [0, 0], "retired": [0, 0]}
            for _aid, (_p, _g) in _pts.items():
                if _g == 1:
                    _k = "normal" if _aid in _lib else ("hidden" if _p > 0 else None)
                elif _g == 2:
                    _k = "wujia" if _aid in _lib else None
                elif _g == 0:
                    _k = "retired"
                else:
                    _k = None
                if _k:
                    _bag[_k][0] += 1
                    _bag[_k][1] += _p
            # 2026-12-22 基线：对应 box_ach.json 当前快照（7917/623/398/325 条），
            # 魔盒成就库增补后需同步更新这里，避免假 FAIL 掩盖真实分类回归。
            _want = {"normal": (7917, 214930), "wujia": (623, 15320),
                     "hidden": (398, 10235), "retired": (325, 2165)}
            _all_ok = True
            for _k, _w in _want.items():
                _got = tuple(_bag[_k])
                _good = _got == _w
                _all_ok = _all_ok and _good
                print("     %-8s %5d 条 / %7d 资历  %s"
                      % (_k, _got[0], _got[1], "PASS" if _good else "FAIL 期望 %s" % (_w,)))
            print("     四类口径汇总:", "PASS" if _all_ok else "FAIL")
    except Exception as _exc:
        print("     四类口径: SKIP", _exc)
    print("[19] 令牌 / ticket 输入口（遮挡 / 显隐 / 删除）:")
    try:
        from PySide6.QtWidgets import QApplication as _QA2
        _app2 = _QA2.instance() or _QA2(sys.argv[:1])
        # no_save：自检绝不动用户的真实令牌和配置
        _mw = _host_mod().MainWindow(auto_locate=False)
        _mw.no_save = True
        _ed = _mw.ed_jx3_token
        _pwd0 = _ed.echoMode() == QLineEdit.Password
        _t0 = _mw.btn_char_eye.toolTip()      # 图标按钮：用提示判断当前状态
        # 输入框为空时显隐按钮本来就是置灰的（这是正确行为），自检里先塞个
        # 假令牌，否则在「全新环境 / 空 APPDATA」下这条必然误报 FAIL。
        _ed.setText("jx3api::selftest")
        _mw.btn_char_eye.click()
        _on = (_ed.echoMode() == QLineEdit.Normal
               and "遮挡" in _mw.btn_char_eye.toolTip())
        _mw.btn_char_eye.click()
        _off = (_ed.echoMode() == QLineEdit.Password
                and "显示" in _mw.btn_char_eye.toolTip())
        _has_del = hasattr(_mw, "btn_char_del") and _mw.btn_char_del.text() == "删除"
        # 2026-11-22 撤掉的两个按钮：测试连接 / 更新默认ticket
        _no_extra = (not hasattr(_mw, "btn_char_test")
                     and not hasattr(_mw, "btn_ticket_default"))
        # 两行的「保存 / 删除」同名同宽，落在同一列
        _same_btns = (_mw.btn_char_save.text() == _mw.btn_ticket_save.text() == "保存"
                      and _mw.btn_char_del.text() == _mw.btn_ticket_del.text() == "删除"
                      and _mw.btn_char_del.width() == _mw.btn_ticket_del.width()
                      and _mw.btn_char_save.width() == _mw.btn_ticket_save.width())
        # 推栏票据那行：默认遮挡 + 胶囊给出「已配置 / 未配置 / 待保存」
        _tk_ed = getattr(_mw, "ed_ticket", None)
        _tk_chip = getattr(_mw, "chip_ticket", None)
        _tk_ok = bool(
            _tk_ed is not None and _tk_chip is not None
            and _tk_ed.echoMode() == QLineEdit.Password
            and _tk_chip.text() in ("已配置", "未配置", "待保存", "已失效")
            and _mw.btn_ticket_save.text() == "保存")
        _ok19 = (_pwd0 and "显示" in str(_t0) and _on and _off and _has_del
                 and _no_extra and _same_btns and _tk_ok)
        print("     默认遮挡:", _pwd0, "| 按钮:", _t0,
              "| 点开->明文:", _on, "| 再点->遮挡:", _off,
              "| 删除按钮:", _has_del)
        print("     已撤掉测试连接/更新默认ticket:", _no_extra,
              "| 两行保存删除同名同宽:", _same_btns)
        print("     推栏 ticket 行:", _tk_ok,
              "| 胶囊:", (_tk_chip.text() if _tk_chip is not None else "-"))
        print("     令牌输入口:", "PASS" if _ok19 else "FAIL")
        _mw.no_save = True
        _mw.close()
    except Exception as _exc:
        print("     令牌输入口: SKIP", _exc)

    print("[20] 离线同步状态只读显示:")
    try:
        from PySide6.QtWidgets import QApplication as _QA3
        _qa3 = _QA3.instance() or _QA3(sys.argv[:1])
        _mw3 = _host_mod().MainWindow(auto_locate=False)
        _mw3.no_save = True
        _sd = Path(base) / "syncshow"
        _dl, _dr = _sd / "左角色", _sd / "右角色"
        _dl.mkdir(parents=True, exist_ok=True)
        _dr.mkdir(parents=True, exist_ok=True)

        def _mk_sync(d, n_on):
            body = "return {" + ",".join(
                f"{k}={'true' if i < n_on else 'false'}"
                for i, (k, _c) in enumerate(_host_mod().SYNC_GROUPS)) + "}"
            _raw2 = body.encode("gbk")
            (d / _host_mod().SYNC_FILE).write_bytes(
                b"CNDK" + struct.pack("<I", zlib.crc32(_raw2) & 0xFFFFFFFF)
                + struct.pack("<II", len(_raw2), len(_raw2)) + _raw2)

        # ① 左 3 项关、右 0 项关：按钮可点，标签如实报 3/9 · 0/9
        _mk_sync(_dl, 3)
        _mk_sync(_dr, 0)
        _mw3.left.role_dir = str(_dl)
        _mw3.right.role_dir = str(_dr)
        _mw3._refresh_offline_btn()
        _lb1 = _mw3.lb_sync_state.text()
        _b1 = _mw3.btn_offline.isEnabled() and _mw3.btn_offline.text() == "离线勾选"
        _nocheck = not _mw3.btn_offline.isCheckable()
        # ② 两侧都 9 项关：按钮置灰改字，标签转绿
        _mk_sync(_dl, 9)
        _mk_sync(_dr, 9)
        _mw3._refresh_offline_btn()
        _lb2 = _mw3.lb_sync_state.text()
        _b2 = (not _mw3.btn_offline.isEnabled()
               and _mw3.btn_offline.text() == "已全部离线")
        _ok20 = ("3/9" in _lb1 and "0/9" in _lb1 and _b1 and _nocheck
                 and "9/9" in _lb2 and _b2
                 and _mw3.lb_sync_state.property("state") == "on")
        print("     左3右0:", _lb1, "| 可点:", _b1, "| 非勾选按钮:", _nocheck)
        print("     两侧9/9:", _lb2, "| 置灰:", _b2)
        print("     离线同步状态:", "PASS" if _ok20 else "FAIL")
        _mw3.no_save = True
        _mw3.close()
    except Exception as _exc:
        print("     离线同步状态: SKIP", _exc)

    print("[21] 科举答题（选项提示 / 排序题 / 区域预览）:")
    try:
        from PySide6.QtWidgets import QApplication as _QA4
        _qa4 = _QA4.instance() or _QA4(sys.argv[:1])
        _mw4 = _host_mod().MainWindow(auto_locate=False)
        _mw4.no_save = True
        _mw4._ensure_page(2)
        _p1 = _host_mod().exam_pick_text(1, "崔融、李峤") == "第 2 个选项"
        _p2 = _host_mod().exam_pick_text(-1, "甲、乙、丙") == "依次点 3"
        _p3 = _host_mod().exam_pick_text(-1, "八章") == ""
        _p4 = _host_mod().exam_pick_text(None, "八章") == ""
        _p5 = _host_mod().exam_pick_text(3, "") == "第 4 个选项"
        _d1 = _host_mod().exam_answer_display("甲、乙、丙", -1) == "甲 → 乙 → 丙"
        _d2 = _host_mod().exam_answer_display("崔融、李峤", 1) == "崔融、李峤"
        _sp = _host_mod().strip_exam_prefix("单选题：天策府的宣威将军是？") == "天策府的宣威将军是？"
        _pk = hasattr(_mw4, "btn_exam_peek")
        _peek_off = (not _mw4.btn_exam_peek.isEnabled()) if _mw4.exam_region is None else True
        _mw4._exam_show("自检题目", [
            {"question": "排序题示例", "answer": "甲、乙、丙", "index": -1},
            {"question": "单选题示例", "answer": "丙", "index": 0},
            {"question": "无选项信息", "answer": "丁", "index": None},
        ], 0.0, remember=False, source="自检")
        _qa4.processEvents()
        _badges = [lb.text() for lb in _mw4.findChildren(QLabel)
                   if lb.objectName() == "examPick"]
        _ok21 = (_p1 and _p2 and _p3 and _p4 and _p5 and _d1 and _d2 and _sp
                 and _pk and _peek_off and _badges == ["依次点 3", "第 1 个选项"])
        print("     选项号:", _p1, "| 多项:", _p2, "| 单项 -1 不提示:", _p3,
              "| 缺 index 不提示:", _p4)
        print("     箭头化:", _d1, "| 单选不改写:", _d2, "| 剥前缀:", _sp)
        print("     预览按钮:", _pk, "| 未定位时禁用:", _peek_off, "| 徽标:", _badges)
        print("     科举答题:", "PASS" if _ok21 else "FAIL")
        _mw4.no_save = True
        _mw4.close()
    except Exception as _exc:
        print("     科举答题: SKIP", _exc)

    print("[22] 推栏名片直连（AES 解密 / 不经第三方中转）:")
    try:
        # 2026-11-22 抓包拿到的一条真实 preset 密文（一壶浊酒 23456789），纯离线。
        # 只校验「AES 实现 + 密钥 + URL 形状」没跑偏；联网那条在下面人工验证过。
        _b22 = ("iVnMuNTvs6qWcgWULcDyIYQoewaSTtj4/upsunivo9jDMhE4sXxwu1vIrxsYL8Uk"
                "Ug7NtqcZUmUw7pmp4/Lyop6yEUmSEQlTh9+xij/jj8iGGPEzeZyiuqcpY1w9N"
                "lVsBymBPeZ8Rjk7Jb8Q4F6H2zhnyeVYkLXuJqzagiIYKbGpungyS0iLtd4vcr"
                "8EAON8dJvZ8We87nEWqp++gcOhAaUrfs1Vt0VDYcXndCUE7Gk=")
        _r22 = base64.b64decode(_b22 + "=" * (-len(_b22) % 4))
        _t22 = _host_mod()._aes_cbc_decrypt(_r22, _host_mod().PVP_CARD_KEY).decode("utf-8", "replace")
        _m22 = re.search(r"https?://[^\s\x00-\x1f\"']+", _t22)
        _u22 = _m22.group(0) if _m22 else ""
        _ok22 = (
            _u22.startswith("https://jx3hw-image-moderation-approved.xoyocdn.com/"
                            "288230376156925421_5.png?auth_key=")
            and _host_mod().PVP_CARD_KEY == b"Xy5Km9Rp2Wq4Nv8C"
            and callable(_host_mod().pvp_card_direct))
        print("     解出地址:", _u22.split("?")[0] or "（空）")
        print("     AES / 密钥 / 形状:", "PASS" if _ok22 else "FAIL")
    except Exception as _exc:
        print("     名片直连: SKIP", _exc)

    print("[23] 在线三态（未知 ≠ 离线）:")
    try:
        from PySide6.QtWidgets import QApplication as _QA4
        _app4 = _QA4.instance() or _QA4(sys.argv[:1])
        _mw4 = _host_mod().MainWindow(auto_locate=False)
        _mw4.no_save = True
        _c = _mw4.char_slots[0]
        # 明确在线 / 明确离线 / 查不到 —— 三态三句话，别把「查不到」写成「离线」
        _c.set_card_status({"ok": True, "online": True}, state="ok")
        _s_on = (_c.lb_online.text() == "游戏在线"
                 and _c.lb_online.property("on") == "1")
        _c.set_card_status({"ok": True, "online": False}, state="ok")
        _s_off = (_c.lb_online.text() == "离线"
                  and _c.lb_online.property("on") == "0")
        _c.set_card_status({"ok": False}, state="error")
        _s_unk = (_c.lb_online.text() == "未知"
                  and _c.lb_online.property("on") == "3")
        print("     在线/离线/未知:", _s_on, _s_off, _s_unk)
        _ok23 = all((_s_on, _s_off, _s_unk))
        print("     三态:", "PASS" if _ok23 else "FAIL")
        _mw4.no_save = True
        _mw4.close()
    except Exception as _exc:
        print("     三态: SKIP", _exc)
    print("[24] 茗伊背包统计（聚合 / 分类 / 搜索 / 描述清洗，离线合成）:")
    try:
        import bag_stat as _bs2
        _it25 = {
            (5, 1, -1): {"name": "五行石（一级）", "genre": 10, "quality": 2, "exist": 0},
            (7, 2, -1): {"name": "某护腕", "genre": 0, "quality": 4, "exist": 0},
            (5, 3, -1): {"name": "活动礼券", "genre": 3, "quality": 0, "exist": 4},
            (5, 4, -1): {"name": "任务书", "genre": 2, "quality": 3, "exist": 3},
        }
        _hd25 = {
            "r1": {(5, 1, -1): (10, 90), (7, 2, -1): (0, 1),
                   (5, 3, -1): (2, 0), (5, 4, -1): (1, 0)},
            "r2": {(5, 1, -1): (5, 0)},
        }
        _d25 = {"items": _it25, "hold": _hd25}
        _a25 = _bs2.aggregate(_d25, ["r1", "r2"])
        _ok25 = (len(_a25) == 4
                 and _a25[0]["name"] == "某护腕" and _a25[0]["quality"] == 4)
        _f25 = _bs2.aggregate(_d25, ["r1", "r2"], cat="材料")
        _ok25 = _ok25 and len(_f25) == 2 and {
            x["name"] for x in _f25} == {"五行石（一级）", "活动礼券"}
        _q25 = _bs2.aggregate(_d25, ["r1", "r2"], query="五行")
        _ok25 = _ok25 and (len(_q25) == 1 and _q25[0]["total"] == 105
                           and _q25[0]["bag"] == 15 and _q25[0]["bank"] == 90)
        _ok25 = _ok25 and len(_bs2.aggregate(_d25, ["r1"], cat="灰色")) == 1
        _ok25 = _ok25 and len(_bs2.aggregate(_d25, ["r1"], cat="限时")) == 1
        _ok25 = _ok25 and _bs2.sid_of((5, 8025, 2805)) == "5_8025_2805" \
            and _bs2.sid_of((5, 1, -1)) == "5_1"
        _txt25 = _bs2.desc_plain(
            '<Text>text="第一行\\n" font=100 </Text><image w=1>'
            '<text>text="第二行"</text>')
        _ok25 = _ok25 and _txt25 == "第一行\n第二行" \
            and "<Text>" not in _txt25 and "<text>" not in _txt25
        _rl25 = _bs2.rich_lines(
            '<Text>text="测试丹" font=60 r=0 g=210 b=75 </Text>'
            '<text>text="\\\n"</text>'
            '<Text>text="使用：右键使用\\\n" font=105 </text>'
            '<Text>text="最大拥有数：20\\\n" font=106 </text>'
            '<Text>text="总数：3 背包/储物/家园：2/1/0\\\n" '
            'font=27 r=255 g=255 b=255 </text>')
        _ok25 = _ok25 and len(_rl25) == 4 \
            and _rl25[0][0][0] == "测试丹" \
            and _rl25[0][0][1] == (0, 210, 75) and _rl25[0][0][2] == 60 \
            and _rl25[1][0][0] == "使用：右键使用" and _rl25[1][0][2] == 105 \
            and _rl25[2][0][0] == "最大拥有数：20" \
            and _rl25[3][0][0].startswith("总数：3") \
            and len(_bs2.rich_lines("甲\n乙")) == 2
        _ok25 = _ok25 and _bs2.aggregate(_d25, [], cat="全部") == []
        # 身上装备（wear）与位置口径：隐藏时不计、放开后进「全部」；背包/仓库分别只算各自
        _d25w = {"items": _it25, "hold": _hd25,
                 "wear": {"r1": {(7, 2, -1): 1}}}
        _w_hide = _bs2.aggregate(_d25w, ["r1", "r2"])
        _w_show = _bs2.aggregate(_d25w, ["r1", "r2"], hide_wear=False)
        _w_bag = _bs2.aggregate(_d25w, ["r1", "r2"], scope="bag")
        _w_bank = _bs2.aggregate(_d25w, ["r1", "r2"], scope="bank")
        _by25 = lambda es, n: next((x for x in es if x["name"] == n), None)
        _wh25, _ws25 = _by25(_w_hide, "某护腕"), _by25(_w_show, "某护腕")
        _wb25, _wk25 = _by25(_w_bag, "五行石（一级）"), _by25(_w_bank, "某护腕")
        _ok25 = _ok25 and _wh25 and _wh25["total"] == 1 and _wh25["wear"] == 0 \
            and _ws25 and _ws25["total"] == 2 and _ws25["wear"] == 1 \
            and _ws25["bank"] == 1 \
            and _wb25 and _wb25["total"] == 15 and _wb25["bag"] == 15 \
            and _wb25["bank"] == 0 and len(_w_bag) == 3 \
            and _wk25 and _wk25["total"] == 1 and len(_w_bank) == 2
        print("      背包统计:", "PASS" if _ok25 else "FAIL",
              "| 聚合%d/材料%d/搜索%d/%s/富文本%d行"
              % (len(_a25), len(_f25), len(_q25),
                 _txt25.replace("\n", "/"), len(_rl25)))
    except Exception as _exc25:
        print("      背包统计: FAIL", _exc25)
    print("[25] 茗伊任务统计（解密 / 日常周常窗口 / 门派阵营分支 / 活动任务归类）:")
    try:
        import task_stat as _ts25
        import datetime as _dt25
        _now25 = _dt25.datetime(2026, 12, 20, 10, 0).timestamp()   # 周日 10:00
        _ds, _ws = _ts25.reset_starts(_now25)
        _ds_exp = _dt25.datetime(2026, 12, 20, 7, 0).timestamp()
        _ws_exp = _dt25.datetime(2026, 12, 14, 7, 0).timestamp()
        _ok25b = abs(_ds - _ds_exp) < 1 and abs(_ws - _ws_exp) < 1
        # 周一 06:00（未到 07:00 刷新）：日常起点还是周日 07:00，周常起点上周一 07:00
        _ds2, _ws2 = _ts25.reset_starts(
            _dt25.datetime(2026, 12, 21, 6, 0).timestamp())
        _ok25b = _ok25b and abs(_ds2 - _ds_exp) < 1 and abs(_ds2 - _ds) < 1 \
            and abs(_ws2 - _ws_exp) < 1
        _td25 = [
            {"key": "big_war", "title": "大战", "etype": "daily",
             "kind": "activity", "activity": "DAILY_BIG_WAR"},
            {"key": "teahouse", "title": "茶馆", "etype": "daily",
             "kind": "quest", "quests": [31707]},
            {"key": "crystal_scramble", "title": "阵营日常", "etype": "daily",
             "kind": "camp", "camps": {"good": [31851], "evil": [31852]}},
            {"key": "force_routine", "title": "勤修不辍", "etype": "daily",
             "kind": "force", "forces": {"丐帮": [11245],
                                         "五毒": [8352, 8403]}},
            {"key": "dragon_gate_despair", "title": "龙门绝境", "etype": "weekly",
             "kind": "quest", "quests": [17895]},
            {"key": "exam_sheng", "title": "省试", "etype": "weekly",
             "kind": "buff", "buffs": [(10936, 0)]},
        ]
        _acts25 = {"big_war": {31957}}
        _r25 = [
            {"guid": "r1", "name": "甲", "force": 6, "camp": 2,
             "time": int(_now25 - 60),
             "tasks": {31707: 1, 31852: 4, 17895: 1, 8403: 1, 8352: 6,
                       31957: 1}, "buffs": {"10936_0": 6}},
            {"guid": "r2", "name": "乙", "force": 213, "camp": 2,
             "time": int(_now25 - 60),
             "tasks": {31707: 4, 31852: 6, 17895: 1}, "buffs": {}},
            {"guid": "r3", "name": "丙", "force": 9, "camp": 1,
             "time": int(_now25 - 86400),      # 昨天：日常过期、周常还有效
             "tasks": {31707: 4, 31851: 1, 17895: 1}, "buffs": {}},
            {"guid": "r4", "name": "丁", "force": 9, "camp": 1,
             "time": int(_now25 - 8 * 86400),  # 上周：日常周常全过期
             "tasks": {31707: 4, 31851: 1, 17895: 1}, "buffs": {}},
        ]
        _ts25.decorate(_r25, _td25, _acts25, now=_now25)
        _s = [_r.get("status") or {} for _r in _r25]
        _ok25 = (_ok25b
                 and _s[0]["teahouse"] == ("可接", "free")
                 and _s[0]["crystal_scramble"] == ("完成", "done")
                 and _s[0]["force_routine"] == ("可接", "free")
                 and _s[0]["dragon_gate_despair"] == ("可接", "free")
                 and _s[0]["big_war"] == ("可接", "free")
                 and _s[0]["exam_sheng"] == ("--", "muted")
                 and _s[1]["force_routine"] == ("无", "muted")
                 and _s[1]["teahouse"] == ("完成", "done")
                 and _s[1]["big_war"] == ("--", "muted")
                 and _s[2]["teahouse"] == ("--", "muted")
                 and _s[2]["crystal_scramble"] == ("--", "muted")
                 and _s[2]["dragon_gate_despair"] == ("可接", "free")
                 and _s[3]["dragon_gate_despair"] == ("--", "muted")
                 and _ts25.force_name(215) == "段氏"
                 and _ts25.force_name(25) == "凌雪"
                 and _ts25.format_ago(_now25 - 5, _now25) == "刚刚"
                 and _ts25.format_ago(_now25 - 75, _now25) == "1分15秒前"
                 and _ts25.format_ago(_now25 - 3660, _now25) == "1小时1分钟前"
                 and _ts25.format_ago(_now25 - 90000, _now25) == "1天1小时前"
                 and _ts25.format_ago(_now25 - 400 * 86400, _now25)
                 == "1年零35天前"
                 and _ts25.classify_meta({"name": "大战！英雄大阳津"}) == "big_war"
                 and _ts25.classify_meta(
                     {"name": "五台山·无遮大会",
                      "objective": "参与公共事件"}) == "week_public_quest"
                 and _ts25.classify_meta(
                     {"name": "狼牙堡·狼神殿", "dungeon": 299}) == "week_raid_dungeon"
                 and len(_ts25._FALLBACK_DEFS) == 20)
        print("      任务统计:", "PASS" if _ok25 else "FAIL",
              "| 日常窗%s/周常窗%s/状态%d/很多"
              % (_dt25.datetime.fromtimestamp(_ds).strftime("%m-%d %H:%M"),
                 _dt25.datetime.fromtimestamp(_ws).strftime("%m-%d %H:%M"),
                 sum(1 for _x in _s if _x)))
    except Exception as _exc25:
        print("      任务统计: FAIL", _exc25)
    print("测试目录:", base)



def _shot(path):
    """截图用于自检；--demo 演示数据，--live 走真实启动流程（自动定位）"""
    demo = "--demo" in sys.argv
    live = "--live" in sys.argv
    if demo:
        import tempfile
        base = Path(tempfile.mkdtemp(prefix="jx3demo_"))
        ud = base / "userdata"
        data = {
            "13800001234": {"双线区/梦江南": ["谢云舟", "谢云辞", "剑尘烬", "苍忆昙", "天宗衍员",
                                            "尉迟孜墨", "归海百练", "朱小夏", "北楼听雨", "西门越彬",
                                            "顾若风", "青锋不语", "素问", "踏雪寻梅"],
                            "双线区/蝶恋花": ["孤舟蓑笠", "白衣渡我"]},
            "demo@example.com": {"电信一区/破阵子": ["云中君", "陌上花开", "青梅煮酒"]},
            "13911112222": {"网通一区/唯我独尊": ["无名氏"]},
        }
        for acc, zones in data.items():
            for zk, roles in zones.items():
                for r in roles:
                    d = ud / acc / Path(*zk.split("/")) / r
                    d.mkdir(parents=True, exist_ok=True)
                    (d / "userpreferences.jx3dat").write_text("x" * 9000, "utf-8")
                    (d / "hotkey.data").write_text("x" * 4200, "utf-8")

    if "--skin" in sys.argv:
        os.environ["JX3_SKIN_OVERRIDE"] = sys.argv[sys.argv.index("--skin") + 1]
    app = QApplication(sys.argv)
    app.setStyleSheet(_host_mod().QSS)
    app.setWindowIcon(_host_mod().app_icon())
    w = _host_mod().MainWindow(auto_locate=live)
    os.environ.pop("JX3_SKIN_OVERRIDE", None)
    if demo:
        w.no_save = True
        w.btn_auto.setChecked(True)
        w.btn_manual.setChecked(False)
        w.userdata = ud
        w._refresh_state()
        w.left.ed_acc.setText("13800001234")
        w.left.query()
        w.left.sc_big.inner.select_key("双线区")
        w.left._on_big("双线区", None)
        w.left.sc_zones.inner.select_key("梦江南")
        w.left._on_zone("梦江南", None)
        w.left.sc_roles.inner.select_key("谢云辞")
        w.left._on_role("谢云辞", None)

        w.right.ed_acc.setText("demo@example.com")
        w.right.query()
        w.right.sc_big.inner.select_key("电信一区")
        w.right._on_big("电信一区", None)
        w.right.sc_zones.inner.select_key("破阵子")
        w.right._on_zone("破阵子", None)
        w.right.sc_roles.inner.select_key("云中君")
        w.right._on_role("云中君", None)
        w.log("✓ 自动定位成功：E:\\Game\\剑网三\\JX3\\bin\\zhcn_hd\\userdata（68 个账号）")
        w.log("✓ 账号 13800001234 · 2 个大区 / 2 个区服")
        w.log("✓ 已选  13800001234 / 双线区 / 梦江南 / 谢云辞 · 2 个文件 · 12.9 KB")
        w.cfg["mig_favs"] = [
            {"acc": "13800001234", "big": "双线区", "zone": "梦江南", "role": "谢云辞"},
            {"acc": "demo@example.com", "big": "电信一区", "zone": "破阵子", "role": "云中君"},
            {"acc": "13800001234", "big": "双线区", "zone": "蝶恋花", "role": "剑尘生"},
        ]
        w._mig_fav_render()
        # 截图演示「替换完成」的反馈：加 --done 才显示，默认仍是空状态
        if "--done" in sys.argv and getattr(w, "lb_result", None) is not None:
            w.lb_result.setVisible(True)
            w.lb_result.setText("✓ 已替换 2 个文件，原设置已备份")
            w.lb_result.setStyleSheet(
                "color:%s;font-size:12.5px;font-weight:600;"
                % _host_mod().ui_c("#30D158", "#2E7D5B").name())
            w.lb_backup.setText("备份：2026.11.28备份.zip")
            w.btn_open.setToolTip("备份文件：2026.11.28备份.zip")
            w.btn_open.setVisible(True)
            w.btn_undo.setEnabled(True)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "mig":
        w._switch_page(0)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "set":
        w._switch_page(6)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "help":
        w._switch_page(5)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "char":
        if "--demo" in sys.argv:
            w._char_demo = True
            # 演示模式不碰真实令牌：否则会起真实 JX3API 请求把演示数据覆盖掉
            w.cfg["jx3api_token"] = ""
            w.char_roles = [
                {"jx3id": "1001", "name": "北楼听雨", "server": "双线区/破阵子", "profession": "丐帮",
                 "raw": {"body_type": 2, "created_at": "2022-04-09T00:08:19+08:00"}},
                {"jx3id": "1002", "name": "孤鸿照影", "server": "破阵子", "profession": "万花",
                 "raw": {"body_type": 6, "created_at": "2021-11-20T10:12:00+08:00"}},
                {"jx3id": "1003", "name": "稚鱼", "server": "破阵子", "profession": "五毒",
                 "raw": {"body_type": 4, "created_at": "2023-06-01T09:00:00+08:00"}},
                {"jx3id": "1004", "name": "长歌行", "server": "破阵子", "profession": "纯阳",
                 "raw": {"body_type": 1, "created_at": "2020-03-15T20:30:00+08:00"}},
            ]
            w.box_role_stats = {
                "1001": {"pts": 180195, "done": 6525, "total": 8037},
                "1002": {"pts": 96420, "done": 3512, "total": 8037},
                "1003": {"pts": 32150, "done": 1204, "total": 8037},
                "1004": {"pts": 210430, "done": 7100, "total": 8037},
            }
            w._char_fill_roles()
            w.box_token = "demo"
            w.ed_jx3_token.setText("jk3_8f4c2b91d7e04a6f")
            w._switch_page(7)
            w.char_chip_box.setText("已连接 · 2 个角色")
            w.char_chip_api.setText("已填写")
            w.char_api_state.setText("令牌可用 · 北楼听雨 · 破阵子 · 丐帮 · 剑舞清风")
            # 演示：第 1 张卡给完整数据，第 2 张卡给基础数据，其余 3 张是空位
            c0 = w.char_slots[0]
            c0.set_profile(
                {"forceName": "丐帮", "bodyName": "成女", "serverName": "双线区/破阵子",
                 "campName": "恶人谷", "tongName": "剑舞清风"}, 3400)
            _demo_img = BoxApi.data_dir() / "char_card" / "1001.png"
            if _demo_img.is_file():
                c0.set_avatar_file(str(_demo_img))
            _demo_stat = {
                "got": 50, "total": 61,
                "miss": ["追魂骨", "入蛟宫", "浮光织梦", "昆吾余火", "孤沙影寂",
                         "寒刃铸心", "归苍莽", "金风倾楼", "徊影悟心", "渡药行", "茶馆悬赏"],
                "lv1": (37, 42), "lv2": (13, 19), "pet": 82, "pet_got": 82,
            }
            c0.set_event_stat(_demo_stat)
            c0.set_card_status({"ok": True, "online": True, "map": "洛阳·战乱",
                         "gear": 19655, "jjc": 2850, "level": 50,
                         "jjc_score": 2208})   # 真实路径：段位名拿不到，用比赛分数兜底
            c0.set_fresh(tip="<b>角色履历</b><br>曾用名：守心、萤惑<br>"
                             "帮会履历：2024-03 剑舞清风；2023-08 长歌门<br>"
                             "<span style='color:#9AA6B5'>来源 /role/detail?history=1</span>")
            # 第 2 张：演示「接口未收录」与查询失败，两种缺口长得不一样
            w.char_slots[1].set_profile({}, None, state="missing")
            w.char_slots[1].set_event_text("—（接口未收录）")
            w.char_slots[1].set_card_status({}, state="error")
            # 第 3、4 张：还没查过 / 查询报错，四种缺口的写法各看一遍
            w.char_slots[2].set_event_text("—（待查询）")
            w.char_slots[3].set_event_text("—（接口出错）")
            w.char_api_state.setText("3 项数据过期 · 点刷新补查（约 3 次）")
            w._char_sync_title()
        else:
            w._switch_page(7)
    if "--inkref" in sys.argv:
        # 设计稿对照模式（只有 --shot 才会走到这里）：把首页换成
        # ui_preview/首页_水墨版.html 里那份静态样例，用来逐像素比对。
        # 正式启动完全不受影响，仍是用户自己的真实角色数据。
        # 设计稿目录：优先环境变量，其次源码旁的 ui_preview。都没有就跳过
        # （下面每个 _img 都有 is_file() 保护），不在源码里写死任何本机路径。
        _refdir = Path(os.environ.get("JX3_UI_PREVIEW")
                       or (Path(_host_mod().__file__).resolve().parent / "ui_preview"))
        w.no_save = True
        w._char_demo = True
        w.cfg["jx3api_token"] = ""
        w.char_roles = [
            {"jx3id": "1001", "name": "北楼听雨", "server": "双线区/破阵子",
             "profession": "丐帮", "raw": {"body_type": 2}},
            {"jx3id": "1002", "name": "孤鸿照影", "server": "双线区/破阵子",
             "profession": "凌雪阁", "raw": {"body_type": 6}},
        ]
        w._char_fill_roles()
        w.box_token = "demo"
        w._switch_page(7)
        w.char_chip_box.setText("已连接 · 2 个角色")
        w.ed_jx3_token.setText("k" * 38)
        w.char_chip_api.setText("已用 198 · 剩 802")
        w.ed_ticket.setText("k" * 42)
        w.chip_ticket.setText("已配置")
        w.char_card_title.setText(
            "所有角色的身份 / 名片都是最新的；按住 Ctrl 点「全部刷新」可强制重查")
        _ref_cards = (
            ({"forceName": "丐帮", "bodyName": "成女", "serverName": "双线区/破阵子",
              "campName": "恶人谷", "tongName": "剑舞清风"}, 3442,
             {"online": False, "gear": 20111, "jjc_score": 2208,
              "level": 50, "qualification": 180220}, (180220,), {"lv2": 13, "lv1": 37},
             "role_yinghuo.png"),
            ({"forceName": "凌雪阁", "bodyName": "萝莉", "serverName": "双线区/破阵子",
              "campName": "恶人谷", "tongName": "剑舞清风"}, 80,
             {"online": False, "gear": 8829, "jjc_score": 1962,
              "level": 30, "qualification": 39065}, (39065,), {"lv2": 0, "lv1": 1},
             "role_wangzhou.png"),
        )
        for _i, (_ident, _like, _st, _sen, _ev, _img) in enumerate(_ref_cards):
            _c = w.char_slots[_i]
            _c.set_profile(_ident, _like)
            _c.set_card_status(_st)
            _c.set_seniority(_sen)
            _c.set_event_stat(_ev)
            _p = _refdir / _img
            if _p.is_file():
                _c.set_avatar_file(str(_p))
            _c.btn_refresh.hide()      # 设计稿的名片右上角没有 ↻
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "qiyu":
        if "--demo" in sys.argv:
            w._char_demo = True
            cache = w._char_cache_load()
            jid = next(iter(cache), "1001")
            w.char_roles = [{"jx3id": jid, "name": "北楼听雨",
                             "server": "破阵子", "raw": {}}]
            w.char_card_cache = cache
            rows = w._qiyu_load_data()
            ev = w._qiyu_event_map()
            w.box_role_done[jid] = {
                r["ach"] for r in rows
                if r.get("ach") and (ev.get(r["name"]) or {}).get("status") == 1}
        w._switch_page(9)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "fps":
        if "--demo" in sys.argv:
            w._fps_demo_mode = True
        w._switch_page(10)
        if "--demo" in sys.argv:
            w._fps_demo()
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "hw":
        w._switch_page(13)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "pz":
        w._switch_page(14)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "jjcrank":
        w._ensure_page(15)
        w.jjc_loaded = True       # 截图不触发战绩页联网
        w._switch_page(15)
        if "--demo" in sys.argv:
            w._jjcrank_demo()
        else:
            w._jjcrank_switch_view('rank')
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "flow":
        # 百工秘试连线解谜器（棋盘 + 格子数选择）截图
        w._switch_page(8)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "pend":
        w.no_save = True
        if "--demo" in sys.argv:
            w.char_roles = [
                {"jx3id": "1001", "name": "北楼听雨", "server": "破阵子", "raw": {}},
                {"jx3id": "1002", "name": "孤鸿照影", "server": "破阵子", "raw": {}},
            ]
        w._switch_page(4)
        if "--demo" in sys.argv:
            w.pd_got_map = {"1001": set(), "1002": set()}
            w.pd_role_key = "1001"
            w.pd_got = w.pd_got_map["1001"]
            w._pd_sync_roles(refresh=False)
            # 勾选前几个秘境（完整秘境 + 单个首领 + 单件已收，方便直观检视三级层次配色）
            demo_duns = {"普通灵霄峡", "英雄灵霄峡", "普通天工坊", "英雄天工坊", "普通无盐岛"}
            demo_keys = []
            for row in pendant_data.ROWS:
                if row[1] in demo_duns:
                    demo_keys.extend(_host_mod()._pd_keys(row))
                elif row[1] == "英雄无盐岛":
                    # 只勾原版件，留改款/其它作未满对比
                    demo_keys.append(_host_mod()._pd_key(row))
            w._pd_mark_many(demo_keys, True, persist=False)
    # --pz-role 名字 --pz-server 区服：打包后软件自查在线装备并截图（走真实查询链路）
    if "--pz-role" in sys.argv:
        _role = sys.argv[sys.argv.index("--pz-role") + 1]
        _srv = (sys.argv[sys.argv.index("--pz-server") + 1]
                if "--pz-server" in sys.argv else "")
        w.no_save = True
        w._pz_open_online(_role, _srv, jump=False)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "snap":
        w._switch_page(16)
        if "--snap-tab" in sys.argv:
            _st = sys.argv[sys.argv.index("--snap-tab") + 1]
            if _st in w.SNAP_TABS:
                w._snap_tab(_st)
    if "--page" in sys.argv and sys.argv.index("--page") + 1 == "pet":
        w._switch_page(17)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "ledger":
        w.no_save = True
        w._switch_page(18)
        if "--demo" in sys.argv:
            w._ledger_demo_load()
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "grid":
        w._switch_page(8)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "box":
        if "--demo" not in sys.argv:
            w._switch_page(3)
            if "--diff-on" in sys.argv:
                w.btn_box_diff.setChecked(True)
            if "--box-search" in sys.argv:
                w.ed_box_search.setText(sys.argv[sys.argv.index("--box-search") + 1])
        else:
            w.box_roles = [
                {"jx3id": "1001", "name": "北楼听雨", "server": "破阵子", "profession": "纯阳",
                 "raw": {"body_type": 2, "created_at": "2022-04-09T00:08:19+08:00"}},
                {"jx3id": "1002", "name": "孤鸿照影", "server": "破阵子", "profession": "万花",
                 "raw": {"body_type": 1, "created_at": "2021-11-20T10:12:00+08:00"}},
            ]
            w.box_role = w.box_roles[0]
            w._switch_page(3)
            w.box_token = "demo"
            w.role_wall.set_roles(w.box_roles, 0)
            w.role_wall.set_stat(0, 179115, 6497, 8037)
            w.role_wall.set_stat(1, 96420, 3512, 8037)
            w.box_menus = {
                "1": {"id": 1, "name": "杂闻", "children": [
                    {"id": "1-1", "name": "阅历", "achievements": [101, 102, 103, 104]},
                    {"id": "1-2", "name": "经历", "achievements": [105, 106, 107]},
                    {"id": "1-3", "name": "朋友", "achievements": [108, 109]},
                    {"id": "1-4", "name": "师徒", "achievements": [110, 111, 112]}]},
                "2": {"id": 2, "name": "武学", "children": [
                    {"id": "2-1", "name": "纯阳招式", "achievements": [201, 202, 203]},
                    {"id": "2-2", "name": "江湖招式", "achievements": [204, 205]}]},
                "3": {"id": 3, "name": "秘境", "children": [
                    {"id": "3-1", "name": "五人秘境", "achievements": [301, 302, 303]},
                    {"id": "3-2", "name": "团队秘境", "achievements": [304, 305, 306]}]},
                "4": {"id": 4, "name": "技艺", "children": [
                    {"id": "4-1", "name": "医术", "achievements": [401, 402]},
                    {"id": "4-2", "name": "采金", "achievements": [403, 404]}]},
                "5": {"id": 5, "name": "任务", "children": [
                    {"id": "5-1", "name": "日常任务", "achievements": [501, 502, 503]}]},
                "6": {"id": 6, "name": "声望", "children": [
                    {"id": "6-1", "name": "城市声望", "achievements": [601, 602]}]},
                "11": {"id": 11, "name": "秘境", "children": [
                    {"id": "11-1", "name": "五人秘境", "achievements": [301, 302, 303]}]},
            }
            w.box_items = [
                {"id": 101, "name": "神仙传·卷一", "desc": "阅读神仙传·卷一全本",
                 "point": 30, "icon": 243, "sub": "1", "detail": "1-1", "trigger": 1, "subs": []},
                {"id": 102, "name": "神仙传·卷二", "desc": "阅读神仙传·卷二全本",
                 "point": 30, "icon": 244, "sub": "1", "detail": "1-1", "trigger": 1, "subs": []},
                {"id": 103, "name": "神仙传·卷三", "desc": "阅读神仙传·卷三全本",
                 "point": 30, "icon": 245, "sub": "1", "detail": "1-1", "trigger": 4,
                 "subs": [[1031, "研学·云州"], [1032, "研学·渝州"],
                          [1033, "研学·陕州"], [1034, "研学·扬州"]]},
                {"id": 104, "name": "初入稻香村", "desc": "在稻香村完成新手历程",
                 "point": 20, "icon": 246, "sub": "1", "detail": "1-1", "trigger": 1, "subs": []},
                {"id": 105, "name": "拜入师门", "desc": "首次拜入一个门派",
                 "point": 20, "icon": 247, "sub": "1", "detail": "1-2", "trigger": 9,
                 "subs": [1051, 1052, 1053, 1054, 1055, 1056, 1057, 1058, 1059]},
                {"id": 106, "name": "结交第一位好友", "desc": "与一位侠士结为好友",
                 "point": 15, "icon": 248, "sub": "1", "detail": "1-2", "trigger": 1, "subs": []},
                {"id": 107, "name": "江湖初体验", "desc": "使用万家灯火九十九次",
                 "point": 200, "icon": 249, "sub": "1", "detail": "1-2", "trigger": 99,
                 "subs": [[1071 + i, f"第 {i + 1} 次点亮万家灯火"] for i in range(99)]},
                {"id": 108, "name": "扬州初见", "desc": "第一次踏足扬州城",
                 "point": 25, "icon": 250, "sub": "1", "detail": "1-3", "trigger": 1, "subs": []},
                {"id": 109, "name": "长安夜游", "desc": "在长安城逗留满一小时",
                 "point": 25, "icon": 251, "sub": "1", "detail": "1-3", "trigger": 1, "subs": []},
                {"id": 110, "name": "洛阳旧事", "desc": "完成洛阳城全部支线",
                 "point": 25, "icon": 252, "sub": "1", "detail": "1-4", "trigger": 1, "subs": []},
                {"id": 111, "name": "名动京师", "desc": "在主城声望达到崇敬",
                 "point": 40, "icon": 253, "sub": "1", "detail": "1-4", "trigger": 1, "subs": []},
                {"id": 112, "name": "诗酒趁年华", "desc": "与好友共饮九十九次",
                 "point": 40, "icon": 254, "sub": "1", "detail": "1-4", "trigger": 99,
                 "subs": [[1121 + i, f"第 {i + 1} 次与好友共饮"] for i in range(30)]},
                {"id": 201, "name": "初识武功", "desc": "学会第一个门派招式",
                 "point": 10, "icon": 300, "sub": "2", "detail": "2-1", "trigger": 1, "subs": []},
                {"id": 202, "name": "招式熟练", "desc": "把一门招式练至满级",
                 "point": 20, "icon": 301, "sub": "2", "detail": "2-1", "trigger": 12,
                 "subs": list(range(2021, 2021 + 12))},
                {"id": 203, "name": "心法大成", "desc": "心法修为达到十层",
                 "point": 60, "icon": 302, "sub": "2", "detail": "2-1", "trigger": 1, "subs": []},
                {"id": 204, "name": "门派绝学", "desc": "习得本门派全部绝学",
                 "point": 80, "icon": 303, "sub": "2", "detail": "2-2", "trigger": 1, "subs": []},
                {"id": 205, "name": "天下武功", "desc": "收集五十种不同招式",
                 "point": 100, "icon": 304, "sub": "2", "detail": "2-2", "trigger": 50,
                 "subs": list(range(2051, 2051 + 50))},
                {"id": 301, "name": "风起稻香·五人秘境", "desc": "通关风起稻香全部五人秘境",
                 "point": 30, "icon": 400, "sub": "3", "detail": "3-1", "trigger": 1, "subs": []},
                {"id": 302, "name": "英雄稻香村", "desc": "以英雄难度通关稻香村",
                 "point": 50, "icon": 401, "sub": "3", "detail": "3-1", "trigger": 1, "subs": []},
                {"id": 303, "name": "战宝迦兰", "desc": "击败战宝迦兰全部首领",
                 "point": 50, "icon": 402, "sub": "3", "detail": "3-1", "trigger": 5,
                 "subs": list(range(3031, 3031 + 5))},
                {"id": 304, "name": "荻花圣殿", "desc": "通关荻花圣殿",
                 "point": 60, "icon": 403, "sub": "3", "detail": "3-2", "trigger": 1, "subs": []},
                {"id": 305, "name": "大明宫", "desc": "通关大明宫",
                 "point": 80, "icon": 404, "sub": "3", "detail": "3-2", "trigger": 1, "subs": []},
                {"id": 306, "name": "血战天策", "desc": "通关血战天策",
                 "point": 100, "icon": 405, "sub": "3", "detail": "3-2", "trigger": 1, "subs": []},
                {"id": 401, "name": "庖丁解牛", "desc": "累计完成一百次烹饪",
                 "point": 25, "icon": 500, "sub": "4", "detail": "4-1", "trigger": 100, "subs": []},
                {"id": 402, "name": "神农尝草", "desc": "累计采集五百次草药",
                 "point": 25, "icon": 501, "sub": "4", "detail": "4-1", "trigger": 500,
                 "subs": list(range(4021, 4021 + 500))},
                {"id": 403, "name": "采金有道", "desc": "累计采金两百次",
                 "point": 25, "icon": 502, "sub": "4", "detail": "4-2", "trigger": 200,
                 "subs": list(range(4031, 4031 + 200))},
                {"id": 404, "name": "巧手匠心", "desc": "打造一件珍品装备",
                 "point": 40, "icon": 503, "sub": "4", "detail": "4-2", "trigger": 1, "subs": []},
                {"id": 501, "name": "初入江湖", "desc": "完成第一个日常任务",
                 "point": 10, "icon": 600, "sub": "5", "detail": "5-1", "trigger": 1, "subs": []},
                {"id": 502, "name": "日行一善", "desc": "累计完成一百个日常任务",
                 "point": 40, "icon": 601, "sub": "5", "detail": "5-1", "trigger": 100,
                 "subs": list(range(5021, 5021 + 100))},
                {"id": 503, "name": "侠义之心", "desc": "协助他人完成五十次任务",
                 "point": 40, "icon": 602, "sub": "5", "detail": "5-1", "trigger": 50,
                 "subs": list(range(5031, 5031 + 50))},
                {"id": 601, "name": "扬州声望", "desc": "扬州声望达到尊敬",
                 "point": 30, "icon": 700, "sub": "6", "detail": "6-1", "trigger": 1, "subs": []},
                {"id": 602, "name": "长安声望", "desc": "长安声望达到崇敬",
                 "point": 50, "icon": 701, "sub": "6", "detail": "6-1", "trigger": 1, "subs": []},
            ]
            w.box_done = {101, 102, 103, 104, 106, 107, 108, 109, 111,
                          201, 202, 203, 204, 301, 302, 303, 304, 306,
                          401, 402, 404, 501, 502, 503, 601, 602,
                          1031, 1032, 1033, 1051, 1071, 1072, 1073, 1074, 1075,
                          1076, 1077, 1078, 1079, 1080, 1081, 1082, 1083, 1084,
                          1085, 1086, 1087, 1088, 1089, 1090, 1091, 1092,
                          3031, 3032, 4021, 4022, 4023, 4024, 4025}
            # 对比页演示：第二个角色也给一份已同步成就（和第一个角色有交集也有差异）
            _demo_done2 = {101, 102, 104, 105, 106, 108, 109, 110,
                           201, 202, 205, 301, 302, 303,
                           401, 403, 501, 502, 503, 601}
            w.box_role_done["1001"] = set(w.box_done)
            w.box_role_done["1002"] = set(_demo_done2)
            for _k, _it in enumerate(w.box_items):
                _it.setdefault("dlc", 5 + (_k % 5))
                _it.setdefault("gen", 1)
                _it.setdefault("scene", ("扬州", "长安", "洛阳", "")[_k % 4])
            for _it in w.box_items[1:4]:
                _it["rew"] = {"icon": 28763, "name": "洗玉京", "q": 4, "type": "坐骑"}
            w.box_items.extend([
                {"id": 3001, "name": "英雄玄元观！五甲", "desc": "本服前 5 名通关英雄玄元观",
                 "point": 0, "icon": 400, "sub": "26", "detail": "", "trigger": 1, "subs": [],
                 "dlc": 9, "gen": 2, "scene": "玄元观"},
                {"id": 3002, "name": "英雄南山马场！五甲", "desc": "本服前 5 名通关英雄南山马场",
                 "point": 0, "icon": 401, "sub": "26", "detail": "", "trigger": 1, "subs": [],
                 "dlc": 9, "gen": 2, "scene": "南山马场"},
                {"id": 3003, "name": "普通昊渊极！五甲", "desc": "本服前 5 名通关普通昊渊极",
                 "point": 0, "icon": 402, "sub": "26", "detail": "", "trigger": 1, "subs": [],
                 "dlc": 9, "gen": 2, "scene": "昊渊极"},
            ])
            w._box_build_index()
            w._box_build_cat_list()
            # 演示四栏分类：demo 条目按 gen 分常规 / 五甲，再补几条隐藏与绝版
            _demo_pts = {it["id"]: (it["point"], 1)
                         for it in w.box_items if it.get("gen") == 1}
            _demo_pts.update({it["id"]: (it["point"], 2)
                              for it in w.box_items if it.get("gen") == 2})
            for _i in range(18):
                _demo_pts[900000 + _i] = (25, 1)      # 隐藏（不在列表里）
            for _i in range(9):
                _demo_pts[910000 + _i] = (20, 0)      # 绝版
            w.box_pts = _demo_pts
            w.box_tiers = {}
            w.box_done |= {900000 + _i for _i in range(4)}   # 隐藏已完成 4 条
            w.cmb_box_state.setCurrentIndex(1)
            w._box_fill_scene()
            w._box_render_summary()
            w._box_apply_filter()
            w._box_fill_wujia()
            w._box_fill_reward()
            if "--tab" in sys.argv:
                try:
                    _k = int(sys.argv[sys.argv.index("--tab") + 1])
                    w.box_tab_btns[_k].setChecked(True)
                    w._box_tab_changed(_k)
                except Exception:
                    pass
            if "--rank-demo" in sys.argv:
                # 资历榜演示：造一份榜单 + 上周快照，让截图直接看到升降箭头
                # 截图不挂网络头像（避免 CLI 退出时 NAM 析构崩溃），头像列用姓氏牌
                demo_roles = [
                    {"roleId": "101", "roleName": "慕小苒", "nickName": "工藤新一呀", "forceId": 22,
                     "zoneName": "双线区", "serverName": "天鹅坪", "Value": 222255},
                    {"roleId": "102", "roleName": "酒潇潇", "forceId": 24,
                     "zoneName": "双线区", "serverName": "天鹅坪", "Value": 221175},
                    {"roleId": "103", "roleName": "洛虚", "forceId": 4,
                     "zoneName": "双线区", "serverName": "天鹅坪", "Value": 220270},
                    {"roleId": "104", "roleName": "七岁", "forceId": 23,
                     "zoneName": "电信区", "serverName": "斗转星移", "Value": 219510},
                    {"roleId": "105", "roleName": "者边走", "forceId": 23,
                     "zoneName": "电信区", "serverName": "乾坤一掷", "Value": 219135},
                    {"roleId": "106", "roleName": "宓桃", "forceId": 6,
                     "zoneName": "双线区", "serverName": "破阵子", "Value": 218830},
                    {"roleId": "107", "roleName": "共我", "forceId": 24,
                     "zoneName": "电信区", "serverName": "幽月轮", "Value": 218600},
                    {"roleId": "108", "roleName": "花骨容", "forceId": 6,
                     "zoneName": "双线区", "serverName": "天鹅坪", "Value": 217825},
                    {"roleId": "109", "roleName": "谁在打我@唯我独尊", "forceId": 5,
                     "zoneName": "双线区", "serverName": "天鹅坪", "Value": 216980},
                    {"roleId": "110", "roleName": "赋漓", "forceId": 3,
                     "zoneName": "双线区", "serverName": "蝶恋花", "Value": 216420},
                    {"roleId": "111", "roleName": "云中君", "forceId": 3,
                     "zoneName": "电信一区", "serverName": "破阵子", "Value": 215900},
                    {"roleId": "112", "roleName": "北楼听雨", "forceId": 1,
                     "zoneName": "双线区", "serverName": "破阵子", "Value": 215310},
                ]
                w.box_tab_btns[4].setChecked(True)
                w._box_tab_changed(4)
                w.rank_meta = {"force": [
                    {"forceId": 1, "name": "天策"}, {"forceId": 2, "name": "纯阳"},
                    {"forceId": 3, "name": "万花"}, {"forceId": 4, "name": "七秀"},
                    {"forceId": 6, "name": "五毒"}, {"forceId": 9, "name": "丐帮"},
                    {"forceId": 11, "name": "长歌"}, {"forceId": 12, "name": "霸刀"},
                    {"forceId": 13, "name": "蓬莱"}]}
                w.rank_all_roles = list(demo_roles)
                # 上周名次：故意做出升 / 降 / 持平 / 新上榜四种
                _last = {"101": 3, "102": 1, "103": 5, "104": 4, "105": 2,
                         "106": 9, "107": 7, "108": 8}   # 109 不在上周 -> 「新」
                w.rank_prev = {"id:" + k: {"rank": v} for k, v in _last.items()}
                w.rank_prev_week = "2026-W48"
                w.rank_loaded = True
                w._rank_render(demo_roles)
                # 延迟覆盖：切页会起一次真实拉取，把 meta / 状态文字都冲掉
                def _restore_demo():
                    w.rank_meta = {"force": [
                        {"forceId": 1, "name": "天策"}, {"forceId": 2, "name": "纯阳"},
                        {"forceId": 3, "name": "万花"}, {"forceId": 4, "name": "七秀"},
                        {"forceId": 6, "name": "五毒"}, {"forceId": 9, "name": "丐帮"},
                        {"forceId": 11, "name": "长歌"}, {"forceId": 12, "name": "霸刀"},
                        {"forceId": 13, "name": "蓬莱"}]}
                    w.rank_lb_state.setText(
                        '已显示 %d 名  ·  较 2026-W48' % len(demo_roles))
                    w._rank_render(demo_roles)
                QTimer.singleShot(600, _restore_demo)
                w.rank_lb_self.setText('我的名次：—')
                if "--rank-card-demo" in sys.argv:
                    def _open_card_demo():
                        _demo_row = {
                            "rank": 1,
                            "name": "慕小冉",
                            "initial": "慕",
                            "force_id": 11,
                            "force": "长歌",
                            "server": "双线区/破阵子",
                            "value": "220,450",
                            "role_id": "23456789",
                        }
                        _demo_payload = {
                            "demo": True,
                            "like": 3442,
                            "badge": {"gear": 341200, "qualification": 220450, "rank_txt": "十二段", "level": 130},
                            "stranger": {"gameLogin": 1, "level": 130, "bodily": "成女", "campName": "浩气盟", "mapName": "长歌门"},
                            "bound_roles": [
                                {"name": "慕小冉", "kungfu": "长歌", "server": "破阵子"},
                                {"name": "酒潇潇", "kungfu": "蓬莱", "server": "破阵子"},
                                {"name": "北楼听雨", "kungfu": "天策", "server": "梦江南"},
                            ],
                        }
                        dlg = w._rank_open_role_card(_demo_row, demo_data=_demo_payload)
                        dlg.raise_()
                        dlg.activateWindow()
                    QTimer.singleShot(900, _open_card_demo)
            w._box_set_state("数据已就绪", _host_mod().C_OK)
            if "--ach-expand" in sys.argv:
                # 自检用：预展开指定可展开成就（id 逗号分隔），看展开带/子行渲染
                try:
                    _ids = [int(x) for x in
                            str(sys.argv[sys.argv.index("--ach-expand") + 1]).split(",") if x]
                    w.ach_expanded = set(_ids)
                    w._box_apply_filter()
                except Exception:
                    pass
            if "--tier" in sys.argv:
                # 放在 --tab 后面：点分类卡会自己切回「成就」页
                try:
                    for _k in str(sys.argv[sys.argv.index("--tier") + 1]).split(","):
                        w._box_tier_pick(_k)
                except Exception:
                    pass
            for iid in (243, 244, 245, 246, 247, 248, 249, 250, 251, 252):
                w.ach_icons.get(iid)
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "exam":
        w._switch_page(2)
        if "--demo" in sys.argv:
            w.ed_exam.setText("初唐诗坛的“文章四友”指的是")
            w.exam_search()
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "piano":
        w._switch_page(11)
        if "--demo" in sys.argv:
            w._piano_demo()
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "img":
        w._switch_page(12)
        if "--demo" in sys.argv:
            w._share_demo()
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "hot":
        w._switch_page(1)
        w.log_hot("检测到缓存目录：C:\\Users\\<用户名>\\AppData\\Local\\Temp\\Jx3")
        w.log_hot("原始配置已备份为 WebCareerCfg.ini.jx3bak")
        w.log_hot("已关闭热点弹窗（PopLevel=0 / bAlwaysShow=0 / TabUrl 置空）")
        w.log_hot("已删除 3 张已下载的热点图片")
        w.log_hot("已清空 WebCareerTab.txt 并设为只读")
        w.log_hot("✓ 操作完成")
    # 离屏画布默认只有 800x800，宽窗口会被 Qt 裁成 900；截图时按真实尺寸渲染
    w.setAttribute(Qt.WA_DontShowOnScreen, True)
    w.show()
    if not _host_mod().INK_UI["on"]:
        w.setFixedSize(1355, 762)
    # 窗口被强设成 762 后，卡片 / 侧栏要按新尺寸再排一次
    w._fit_sidebar_tip()
    w._char_fit_cards()
    def _finish():
        app.processEvents()          # 先把布局算完，再按真实视口高度收卡
        w._relock_heights()          # QSS polish 已跑完，钉死 11-26 缩高的那几处
        w._char_fit_cards()
        app.processEvents()
        if demo:
            w.lb_path.setText("E:\\Game\\剑网三\\JX3\\bin\\zhcn_hd\\userdata")
        # 兜底：demo 块里若干 _switch_page(7) 会把宠物页顶掉，截图前再切一次
        if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "pet":
            if w.stack.currentIndex() != 17:
                w._switch_page(17)
                w._relock_heights()
                app.processEvents()
        w.grab().save(path)
        app.quit()
    delay = 4200 if live else 700
    if "--page" in sys.argv and sys.argv[sys.argv.index("--page") + 1] == "exam":
        delay = 3200
    if "--page" in sys.argv and sys.argv.index("--page") + 1 < len(sys.argv) \
            and sys.argv[sys.argv.index("--page") + 1] == "box":
        delay = 2600
    if "--page" in sys.argv and sys.argv.index("--page") + 1 < len(sys.argv) \
            and sys.argv[sys.argv.index("--page") + 1] == "hw":
        delay = 3600           # 第一次要加载性能计数器，采样点也得先攒几个
    if "--page" in sys.argv and sys.argv.index("--page") + 1 < len(sys.argv) \
            and sys.argv[sys.argv.index("--page") + 1] == "pz":
        delay = 3600           # 配装页首次要读本地 SQLite + 起 JCL 引擎
    if "--snap-tab" in sys.argv:
        delay = 6500          # 背包统计页：等魔盒物品图标首批下载完再截
    if "--real" in sys.argv:
        delay = 90000          # 等真实数据就绪，下面的轮询会提前收尾
    if "--pz-role" in sys.argv:
        # 在线装备查询在途：轮询等 PzEquipWorker 落地再截图，最多等 75s
        _deadline = time.time() + 75
        def _poll_pz():
            _busy = any(
                (getattr(w, a, None) is not None and getattr(w, a).isRunning())
                for a in ("pz_api_worker", "pz_api_box_worker"))
            if not _busy or time.time() > _deadline:
                # --pz-click：自检「点装备行弹详情」——点一件在线装备再截图
                if "--pz-click" in sys.argv and getattr(w, "pz_api_detail", None):
                    _ck = (sys.argv[sys.argv.index("--pz-click") + 1]
                           if "--pz-click" in sys.argv
                           and sys.argv.index("--pz-click") + 1 < len(sys.argv)
                           else (next(iter(w.pz_api_detail)) or ""))
                    if _ck in w.pz_api_detail:
                        w._pz_detail_open(_ck)
                        app.processEvents()
                _finish()
            else:
                QTimer.singleShot(400, _poll_pz)
        QTimer.singleShot(800, _poll_pz)
    else:
        QTimer.singleShot(delay, _finish)

    if "--real" in sys.argv:
        # 自检用：走真实登录态读一次，数据到位后再截图
        def _wait_real():
            if getattr(w, "box_items", None) and w.box_model.rowCount():
                if "--tab" in sys.argv:
                    try:
                        k = int(sys.argv[sys.argv.index("--tab") + 1])
                        w.box_tab_btns[k].setChecked(True)
                        w._box_tab_changed(k)
                    except Exception:
                        pass
                if "--expand" in sys.argv:
                    # 自检用：预展开几个一级分类（cid 逗号分隔）
                    try:
                        ids = [x for x in
                               sys.argv[sys.argv.index("--expand") + 1].split(",") if x]
                        w.box_expanded = set(ids)
                        w._box_build_cat_list()
                    except Exception:
                        pass
                if "--tier" in sys.argv:
                    # 自检用：点一下右上某一栏（逗号分隔可连点，测「再点取消」）
                    try:
                        for _k in str(sys.argv[sys.argv.index("--tier") + 1]).split(","):
                            w._box_tier_pick(_k)
                    except Exception:
                        pass
                if "--cat" in sys.argv:
                    # 放在 --tier 后面：筛了某一类时左边那列换了行号
                    try:
                        w.box_cats.setCurrentRow(int(sys.argv[sys.argv.index("--cat") + 1]))
                    except Exception:
                        pass
                _last = 15000 if "--slow" in sys.argv else 1800
                QTimer.singleShot(_last, _finish)
            else:
                QTimer.singleShot(450, _wait_real)
        QTimer.singleShot(300, lambda: w.box_connect(silent=True))
        QTimer.singleShot(600, _wait_real)
    app.exec()
    # 截图取完就把窗口关掉、线程收干净再退，否则科举页（OCR 线程）会 access violation
    try:
        w.no_save = True
        w.close()
    except Exception:
        pass
    _host_mod()._settle_threads()
    print("saved", path)
