# -*- coding: utf-8 -*-
"""游戏内「购买物品」弹窗实时识别与记账模块（纯本地画面读取，不注入不读内存）。

设计要点
- 复用 pet_ocr 的 OcrRec._rec_one()、grab_frame_gdi()、find_model() 与
  mingyi_money.money_icon_path()（jcl_data/currency/{gold_brick,gold,silver,copper}.png），
  不依赖 OpenCV / PIL，不新增任何第三方包。
- 不调用浅底暗字专用的 OcrRec.recognize()，直接调用 _rec_one() 识别深灰底亮色/彩色字。
- 弹窗位置不固定：在游戏前台客户区按 step=4 降采样，用双按钮色块行带定位
  （避免把左上角金色装备图标误拼进「确定」按钮），再按按钮宽度比例归一化裁切 ROI。
- 只记金钱支出：第 1 行未匹配到金砖/金/银/铜图标时（纯代币购买）返回 copper=0 并跳过。
- 成交判定以「弹窗消失前最后一次点击落在『确定』热区 / 按下 Enter 或 Space」为主，
  并排除点「取消」热区或按 Esc；茗伊 ChatLog 仅作可选 MSG_ITEM 软补证（不硬丢弃）。
"""

import ctypes
import glob
import os
import re
import threading
import time

try:
    import numpy as np
except ImportError:
    np = None
from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QImage

import mingyi_money
try:
    import pet_ocr
except ImportError:
    pet_ocr = None

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
UNIT_COPPER = {
    "gold_brick": 100_000_000,  # 1 金砖 = 10000 金 = 1e8 铜
    "gold": 10_000,
    "silver": 100,
    "copper": 1,
}
UNIT_ORDER = {"gold_brick": 0, "gold": 1, "silver": 2, "copper": 3}

# 实测 1x 基准按钮尺寸（4 张实图一致）：确定 146x40，间距 26，取消 146x40
BASE_BTN_W = 146.0
BASE_BTN_H = 40.0
BASE_BTN_GAP = 26.0

# 弹窗相对「确定」按钮左上角 (ox0, oy0) 的基准偏移（按 s = bw / 146.0 缩放）
ROI_TITLE = (80, -350, 240, -312)
ROI_NAME = (22, -280, 345, -225)
ROI_QTY = (15, -188, 225, -142)     # 右界 225 避开「^ 10」快捷按钮
ROI_COST1 = (24, -118, 360, -76)    # 仅第 1 行花费，忽略第 2 行代币
ROI_POPUP = (-135, -365, 450, 55)

_GAME_EXE_NAMES = ("jx3clientx64.exe", "jx3client.exe")

# Win32 常量
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SRCCOPY = 0x00CC0020  # 仅 SRCCOPY，去掉 CAPTUREBLT(0x40000000) 防鼠标闪烁
_VK_LBUTTON = 0x01
_VK_RBUTTON = 0x02
_VK_RETURN = 0x0D
_VK_ESCAPE = 0x1B
_VK_SPACE = 0x20

_TMPL_CACHE = {}


# ---------------------------------------------------------------------------
# 颜色掩码与双按钮定位
# ---------------------------------------------------------------------------
def _button_masks(bgr):
    """返回 (gold_ok_mask, teal_cancel_mask)，兼容鼠标悬停高亮态。"""
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)
    m_ok = (
        (r >= 150) & (r <= 255)
        & (g >= 120) & (g <= 235)
        & (b >= 50) & (b <= 165)
        & ((r - b) >= 50)
    )
    m_cc = (
        (r >= 35) & (r <= 135)
        & (g >= 85) & (g <= 185)
        & (b >= 80) & (b <= 180)
        & ((g - r) >= 25)
        & (np.abs(g - b) <= 28)
    )
    return m_ok, m_cc


def _row_runs_1d(arr, min_len=1):
    """返回一维 bool 数组中长度 >= min_len 的连续 True 段 [(x0, x1), ...]。"""
    if arr.size == 0:
        return []
    p = np.concatenate(([False], arr, [False]))
    diff = np.diff(p.astype(np.int8))
    starts = np.flatnonzero(diff == 1)
    ends = np.flatnonzero(diff == -1)
    out = []
    for s, e in zip(starts, ends):
        if e - s >= min_len:
            out.append((int(s), int(e)))
    return out


def _group_bands(indices, max_gap=2):
    """把排序后的行索引合并成连续行带 [(y0, y1), ...]。"""
    if len(indices) == 0:
        return []
    bands = []
    s = e = int(indices[0])
    for v in indices[1:]:
        iv = int(v)
        if iv <= e + max_gap:
            e = iv
        else:
            bands.append((s, e + 1))
            s = e = iv
    bands.append((s, e + 1))
    return bands


def _find_pair_in_band(m_ok, m_cc, y0, y1, full_scale=1.0):
    """在指定行带 [y0, y1) 内寻找合法的 (ok_rect, cc_rect)。"""
    bh_band = y1 - y0
    if bh_band < max(10, int(14 * full_scale)):
        return None
    # 用行带内竖向覆盖 >= 45% 的列提取水平连续按钮块（排除文字笔画缺口影响）
    ok_cols = m_ok[y0:y1].sum(axis=0) >= max(2, bh_band * 0.40)
    cc_cols = m_cc[y0:y1].sum(axis=0) >= max(2, bh_band * 0.40)
    min_bw = max(12, int(60 * full_scale))
    # 按钮中间有文字（白色）会切断竖向连续性，允许小范围闭运算合并
    def _bridge_1d(mask, gap):
        if gap <= 0 or mask.size == 0:
            return mask
        runs = _row_runs_1d(mask, 1)
        if len(runs) <= 1:
            return mask
        out = mask.copy()
        for (_, e0), (s1, _) in zip(runs, runs[1:]):
            if s1 - e0 <= gap:
                out[e0:s1] = True
        return out

    # 文字宽约按钮宽的 30%，在降采样或原图上按高度比例桥接
    bridge_px = max(2, int(round(bh_band * 1.4)))
    ok_runs = _row_runs_1d(_bridge_1d(ok_cols, bridge_px), min_bw)
    cc_runs = _row_runs_1d(_bridge_1d(cc_cols, bridge_px), min_bw)
    if not ok_runs or not cc_runs:
        return None

    best = None
    for ox0, ox1 in ok_runs:
        bw = ox1 - ox0
        for cx0, cx1 in cc_runs:
            if cx0 <= ox1:
                continue
            bw_cc = cx1 - cx0
            gap = cx0 - ox1
            if abs(bw_cc - bw) / float(bw) > 0.16:
                continue
            gap_r = gap / float(bw)
            if not (0.09 <= gap_r <= 0.30):
                continue
            # 精修上下边界：仅在各自水平区间内取有足够像素的行
            ok_rows = np.flatnonzero(m_ok[y0:y1, ox0:ox1].sum(axis=1) >= bw * 0.35)
            cc_rows = np.flatnonzero(m_cc[y0:y1, cx0:cx1].sum(axis=1) >= bw_cc * 0.35)
            if ok_rows.size == 0 or cc_rows.size == 0:
                continue
            oy0 = y0 + int(ok_rows[0])
            oy1 = y0 + int(ok_rows[-1]) + 1
            cy0 = y0 + int(cc_rows[0])
            cy1 = y0 + int(cc_rows[-1]) + 1
            bh = oy1 - oy0
            bh_r = bh / float(bw)
            if not (0.19 <= bh_r <= 0.38):
                continue
            if abs(oy0 - cy0) > max(4, int(round(0.18 * bh))):
                continue
            # 与理想比例 1 : 0.274 : 0.178 的偏差越小越优
            err = abs(bh_r - 0.274) + abs(gap_r - 0.178) + abs(bw_cc - bw) / float(bw)
            if best is None or err < best[0]:
                best = (err, (ox0, oy0, ox1, oy1), (cx0, cy0, cx1, cy1))
    return None if best is None else (best[1], best[2])


def _popup_rect_from_ok(ok_rect, img_w, img_h):
    ox0, oy0, ox1, _oy1 = ok_rect
    s = (ox1 - ox0) / BASE_BTN_W
    dx0, dy0, dx1, dy1 = ROI_POPUP
    x0 = max(0, int(round(ox0 + dx0 * s)))
    y0 = max(0, int(round(oy0 + dy0 * s)))
    x1 = min(img_w, int(round(ox0 + dx1 * s)))
    y1 = min(img_h, int(round(oy0 + dy1 * s)))
    return (x0, y0, x1, y1)


def _refine_pair_local(bgr, ox0_d, ox1_d, cx0_d, cx1_d, y_d, st):
    """在原图局部小窗内精修双按钮坐标并做严格比例与填充率校验。"""
    h, w = bgr.shape[:2]
    bw_est = max(60.0, (ox1_d - ox0_d) * st)
    pad_y = int(round(bw_est * 0.45)) + 16
    pad_x = 20
    rx0 = max(0, ox0_d * st - pad_x)
    rx1 = min(w, cx1_d * st + pad_x)
    ry0 = max(0, y_d * st - pad_y)
    ry1 = min(h, y_d * st + pad_y)
    if rx1 - rx0 < 120 or ry1 - ry0 < 20:
        return None

    sub_ok, sub_cc = _button_masks(bgr[ry0:ry1, rx0:rx1])
    ok_lx0 = max(0, ox0_d * st - rx0 - 10)
    ok_lx1 = min(sub_ok.shape[1], ox1_d * st - rx0 + 10)
    cc_lx0 = max(0, cx0_d * st - rx0 - 10)
    cc_lx1 = min(sub_cc.shape[1], cx1_d * st - rx0 + 10)

    # 先沿竖向确定确定按钮和取消按钮各自的主行区间
    ok_band_rows = np.flatnonzero(sub_ok[:, ok_lx0:ok_lx1].sum(axis=1) >= bw_est * 0.40)
    cc_band_rows = np.flatnonzero(sub_cc[:, cc_lx0:cc_lx1].sum(axis=1) >= bw_est * 0.40)
    if ok_band_rows.size < 8 or cc_band_rows.size < 8:
        return None

    # 找到包含 y_d*st - ry0 的连续行带（避免小窗上下碰到别的 UI 条）
    y_ref = y_d * st - ry0

    def _pick_band(rows, ref):
        bands = _group_bands(rows, max_gap=3)
        for by0, by1 in bands:
            if by0 - 4 <= ref <= by1 + 4:
                return by0, by1
        return max(bands, key=lambda b: b[1] - b[0]) if bands else None

    ob = _pick_band(ok_band_rows, y_ref)
    cb = _pick_band(cc_band_rows, y_ref)
    if ob is None or cb is None:
        return None

    oy0, oy1 = ob
    cy0, cy1 = cb
    bh = oy1 - oy0
    bh_cc = cy1 - cy0
    if bh < 14 or bh_cc < 14:
        return None

    # 在各自连续行带内精修左右边界（要求至少 45% 竖向覆盖）
    ok_cols = np.flatnonzero(sub_ok[oy0:oy1, ok_lx0:ok_lx1].sum(axis=0) >= bh * 0.45)
    cc_cols = np.flatnonzero(sub_cc[cy0:cy1, cc_lx0:cc_lx1].sum(axis=0) >= bh_cc * 0.45)
    if ok_cols.size < 30 or cc_cols.size < 30:
        return None

    fx0 = ok_lx0 + int(ok_cols[0])
    fx1 = ok_lx0 + int(ok_cols[-1]) + 1
    gx0 = cc_lx0 + int(cc_cols[0])
    gx1 = cc_lx0 + int(cc_cols[-1]) + 1

    bw = fx1 - fx0
    bw_cc = gx1 - gx0
    gap = gx0 - fx1
    if bw < 60 or bw_cc < 60 or gap <= 0:
        return None
    if abs(bw_cc - bw) / float(bw) > 0.16:
        return None
    gap_r = gap / float(bw)
    if not (0.03 <= gap_r <= 0.32):
        return None
    bh_r = bh / float(bw)
    if not (0.19 <= bh_r <= 0.38):
        return None
    if abs(oy0 - cy0) > max(4, int(round(0.18 * bh))):
        return None

    # 填充率校验（排除空心框或零星噪点）
    ok_fill = float(sub_ok[oy0:oy1, fx0:fx1].mean())
    cc_fill = float(sub_cc[cy0:cy1, gx0:gx1].mean())
    if ok_fill < 0.50 or cc_fill < 0.50:
        return None

    gap_err = min(abs(gap_r - 0.178), abs(gap_r - 0.050))
    err = abs(bh_r - 0.274) + gap_err + abs(bw_cc - bw) / float(bw)
    ok_rect = (rx0 + fx0, ry0 + oy0, rx0 + fx1, ry0 + oy1)
    cc_rect = (rx0 + gx0, ry0 + cy0, rx0 + gx1, ry0 + cy1)
    return err, ok_rect, cc_rect


def find_buy_buttons(bgr, step=4):
    """定位「购买物品」弹窗底部双按钮，返回 (ok_rect, cc_rect, popup_rect) 或 None。

    采用「同行局部连续水平段配对 + 局部小窗精修」：
    利用按钮顶部/底部实心无文字连续色条特征，不受画面其他区域 3D 场景颜色干扰。
    """
    if bgr is None or bgr.ndim != 3 or bgr.shape[2] < 3:
        return None
    h, w = bgr.shape[:2]
    if h < 120 or w < 200:
        return None
    st = int(step) if (step and step > 1 and min(h, w) >= 600) else 1

    ds = bgr[::st, ::st] if st > 1 else bgr
    m_ok_d, m_cc_d = _button_masks(ds)
    min_bw_d = max(12, int(60 // st)) if st > 1 else 60
    min_row_px = min_bw_d

    # 仅遍历同时具备足够金色与青色像素的行
    cand_rows = np.flatnonzero(
        (m_ok_d.sum(axis=1) >= min_row_px) & (m_cc_d.sum(axis=1) >= min_row_px)
    )
    if cand_rows.size == 0:
        return None

    tested = set()
    best = None
    for y_d in cand_rows:
        ok_runs = _row_runs_1d(m_ok_d[y_d], min_bw_d)
        if not ok_runs:
            continue
        cc_runs = _row_runs_1d(m_cc_d[y_d], min_bw_d)
        if not cc_runs:
            continue
        for ox0, ox1 in ok_runs:
            bw_d = ox1 - ox0
            for cx0, cx1 in cc_runs:
                if cx0 <= ox1:
                    continue
                gap_d = cx0 - ox1
                bw_cc_d = cx1 - cx0
                if abs(bw_cc_d - bw_d) / float(bw_d) > 0.22:
                    continue
                gap_r = gap_d / float(bw_d)
                if not (0.03 <= gap_r <= 0.32):
                    continue
                # 空间去重：同一对按钮的顶/底连续行只精修一次
                bucket = (ox0 // 8, cx1 // 8, int(y_d) // max(4, 24 // st))
                if bucket in tested:
                    continue
                tested.add(bucket)
                res = _refine_pair_local(bgr, ox0, ox1, cx0, cx1, int(y_d), st)
                if res is not None:
                    if best is None or res[0] < best[0]:
                        best = res
                    if res[0] < 0.08:
                        ok_r, cc_r = res[1], res[2]
                        return ok_r, cc_r, _popup_rect_from_ok(ok_r, w, h)

    if best is None:
        return None
    ok_r, cc_r = best[1], best[2]
    return ok_r, cc_r, _popup_rect_from_ok(ok_r, w, h)


# ---------------------------------------------------------------------------
# ROI 裁切
# ---------------------------------------------------------------------------
def _crop_rel(bgr, ok_rect, rel):
    h, w = bgr.shape[:2]
    ox0, oy0, ox1, _oy1 = ok_rect
    s = (ox1 - ox0) / BASE_BTN_W
    dx0, dy0, dx1, dy1 = rel
    x0 = max(0, int(round(ox0 + dx0 * s)))
    y0 = max(0, int(round(oy0 + dy0 * s)))
    x1 = min(w, int(round(ox0 + dx1 * s)))
    y1 = min(h, int(round(oy0 + dy1 * s)))
    if x1 <= x0 or y1 <= y0:
        return None
    return bgr[y0:y1, x0:x1]


def crop_popup_rois(bgr, ok_rect):
    """按确定按钮左上角相对偏移裁切 title / name / qty / cost1 四个小图。"""
    return {
        "title": _crop_rel(bgr, ok_rect, ROI_TITLE),
        "name": _crop_rel(bgr, ok_rect, ROI_NAME),
        "qty": _crop_rel(bgr, ok_rect, ROI_QTY),
        "cost1": _crop_rel(bgr, ok_rect, ROI_COST1),
    }


# ---------------------------------------------------------------------------
# 货币图标模板匹配与花费第 1 行解析
# ---------------------------------------------------------------------------
def _load_currency_template(name, scale=1.0):
    key = (name, round(float(scale), 2))
    cached = _TMPL_CACHE.get(key)
    if cached is not None:
        return cached
    path = mingyi_money.money_icon_path(name)
    qi = QImage(path)
    if qi.isNull():
        return None
    qi = qi.convertToFormat(QImage.Format_RGBA8888)
    w, h = qi.width(), qi.height()
    tw = max(8, int(round(w * scale)))
    th = max(8, int(round(h * scale)))
    if tw != w or th != h:
        qi = qi.scaled(tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    bpl = qi.bytesPerLine()
    raw = bytes(qi.constBits())
    rgba = np.frombuffer(raw, dtype=np.uint8).reshape(th, bpl)[:, :tw * 4].reshape(th, tw, 4).copy()
    bgr = rgba[:, :, [2, 1, 0]].astype(np.float32)
    mask = rgba[:, :, 3] >= 128
    if int(mask.sum()) < 16:
        return None
    t_vals = bgr[mask]
    t_zm = t_vals - t_vals.mean(axis=0)
    t_norm = float(np.sqrt((t_zm * t_zm).sum())) + 1e-6
    val = (bgr, mask, t_zm, t_norm)
    _TMPL_CACHE[key] = val
    return val


def _color_ok(unit, patch_bgr, mask):
    """按图标平均色差过滤串认（如银元宝与金元宝形状一致）。"""
    vals = patch_bgr[mask]
    mean_b, mean_g, mean_r = float(vals[:, 0].mean()), float(vals[:, 1].mean()), float(vals[:, 2].mean())
    rb = mean_r - mean_b
    lum = 0.114 * mean_b + 0.587 * mean_g + 0.299 * mean_r
    if unit in ("gold", "gold_brick"):
        return rb >= 28.0 and mean_g >= 80.0 and lum >= 95.0
    if unit == "silver":
        return abs(rb) <= 28.0 and lum >= 100.0
    if unit == "copper":
        return 12.0 <= rb <= 75.0 and lum < 155.0
    return False


def _match_currency_icons(cost1_bgr, scale=1.0, min_ncc=0.55):
    """在花费第 1 行里匹配 gold_brick / gold / silver / copper 四个固定图标。

    返回按 x 升序排列的命中列表：[(x0, x1, unit, score), ...]。
    """
    if cost1_bgr is None or cost1_bgr.ndim != 3:
        return []
    ih, iw = cost1_bgr.shape[:2]
    im = cost1_bgr.astype(np.float32)

    # 先收集每一类在每个水平位置上的最高 NCC 候选（过滤颜色不符的位置）
    raw_hits = []
    for unit in ("gold_brick", "gold", "silver", "copper"):
        tinfo = _load_currency_template(unit, scale=scale)
        if tinfo is None:
            continue
        tmpl, mask, t_zm, t_norm = tinfo
        th, tw = tmpl.shape[:2]
        if ih < th or iw < tw:
            continue
        # 预先计算像素亮度，避免在纯深灰背景上反复算均值
        lum_map = (
            0.114 * im[:, :, 0] + 0.587 * im[:, :, 1] + 0.299 * im[:, :, 2]
        )
        # y 方向通常集中在行中段，全扫描高度仅十几像素
        for x in range(0, iw - tw + 1):
            col_max = float(lum_map[:, x:x + tw].max())
            if col_max < 110.0:
                continue
            best_s = -1.0
            for y in range(0, ih - th + 1):
                if float(lum_map[y:y + th, x:x + tw].max()) < 110.0:
                    continue
                patch_full = im[y:y + th, x:x + tw]
                # 快速背景跳过：深灰框平均亮度低，货币图标区域均值偏亮
                if not _color_ok(unit, patch_full, mask):
                    continue
                pv = patch_full[mask]
                p_zm = pv - pv.mean(axis=0)
                p_norm = float(np.sqrt((p_zm * p_zm).sum())) + 1e-6
                s = float((p_zm * t_zm).sum()) / (p_norm * t_norm)
                if s > best_s:
                    best_s = s
            if best_s >= min_ncc:
                # 稍微偏好常见金/银/铜，避免金砖在仅金元宝时抢占
                adj = best_s - (0.04 if unit == "gold_brick" else 0.0)
                raw_hits.append((adj, best_s, x, x + tw, unit))

    if not raw_hits:
        return []

    # 跨 4 类联合水平 NMS
    min_sep = max(12, int(round(16 * scale)))
    raw_hits.sort(key=lambda t: t[0], reverse=True)
    kept = []
    for _adj, sc, x0, x1, unit in raw_hits:
        xc = 0.5 * (x0 + x1)
        if any(abs(xc - 0.5 * (kx0 + kx1)) < min_sep for kx0, kx1, _ku, _ks in kept):
            continue
        kept.append((x0, x1, unit, sc))

    kept.sort(key=lambda t: t[0])

    # 校验单位顺序合法（金砖 > 金 > 银 > 铜，且同单位最多出现 1 次）
    valid = []
    seen = set()
    last_ord = -1
    for item in kept:
        u = item[2]
        o = UNIT_ORDER[u]
        if u in seen or o < last_ord:
            continue
        seen.add(u)
        last_ord = o
        valid.append(item)
    return valid


def _extract_digits(text):
    """提取 OCR 文本中的整数；无有效数字返回 None。"""
    s = re.sub(r"[^\d]", "", str(text or ""))
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def parse_cost_line(cost1_bgr, rec, scale=1.0, min_ncc=0.55):
    """解析花费第 1 行的金钱消耗，返回 (total_copper, units_dict, avg_conf)。

    纯代币购买（未匹配到金砖/金/银/铜任何图标）返回 (0, {}, 0.0)。
    """
    hits = _match_currency_icons(cost1_bgr, scale=scale, min_ncc=min_ncc)
    if not hits:
        return 0, {}, 0.0

    iw = cost1_bgr.shape[1]
    prev_x1 = 0
    total = 0
    units = {}
    confs = []
    for ix0, ix1, unit, _sc in hits:
        lx0 = max(0, prev_x1)
        lx1 = min(iw, ix0 + 2)
        if lx1 - lx0 >= 4:
            sub = cost1_bgr[:, lx0:lx1]
            txt, cf = rec._rec_one(sub)
            val = _extract_digits(txt)
            if val is not None:
                units[unit] = val
                total += val * UNIT_COPPER[unit]
                confs.append(float(cf))
        prev_x1 = ix1 - 1
    avg_cf = float(np.mean(confs)) if confs else 0.0
    return total, units, avg_cf


# ---------------------------------------------------------------------------
# 整张截图 / 弹窗解析入口
# ---------------------------------------------------------------------------
def _clean_item_name(text):
    s = str(text or "").strip()
    s = s.replace(" ", "").replace("\u3000", "")
    return s


def _parse_qty(text):
    m = re.search(r"\d+", str(text or ""))
    if not m:
        return 1
    try:
        v = int(m.group(0))
        return v if v > 0 else 1
    except ValueError:
        return 1


# ---------------------------------------------------------------------------
# 交易行「确认购买」弹窗常量与解析
# ---------------------------------------------------------------------------
_AUCTION_POPUP_REL = (-700.0, -365.0, 340.0, 110.0)
_AUCTION_TITLE_REL = (-340.0, -360.0, -40.0, -290.0)
_AUCTION_BODY1_REL = (-660.0, -245.0, 300.0, -165.0)
_AUCTION_BODY2_REL = (-660.0, -172.0, 300.0, -108.0)
_AUCTION_BUY_RE = re.compile(r"购买\s*(\d+)\s*件\s*[【\[]([^】\]]+)[】\]]")


def _auction_popup_rect_from_ok(ok_rect, w, h):
    ox0, oy0, ox1, _oy1 = ok_rect
    s = (ox1 - ox0) / BASE_BTN_W
    dx0, dy0, dx1, dy1 = _AUCTION_POPUP_REL
    return (
        max(0, int(round(ox0 + dx0 * s))),
        max(0, int(round(oy0 + dy0 * s))),
        min(w, int(round(ox0 + dx1 * s))),
        min(h, int(round(oy0 + dy1 * s))),
    )


def _parse_auction_confirm_popup(bgr, rec, ok_rect, cc_rect, scale):
    """解析交易行「确认购买」弹窗；非交易行确认框返回 None。"""
    h, w = bgr.shape[:2]
    title_roi = _crop_rel(bgr, ok_rect, _AUCTION_TITLE_REL)
    body1_roi = _crop_rel(bgr, ok_rect, _AUCTION_BODY1_REL)
    if title_roi is None or body1_roi is None:
        return None
    title_txt, title_cf = rec._rec_one(title_roi)
    if "确认购买" not in str(title_txt or ""):
        return None
    body1_txt, body1_cf = rec._rec_one(body1_roi)
    combined = str(body1_txt or "")
    m = _AUCTION_BUY_RE.search(combined)
    if not m:
        body2_roi = _crop_rel(bgr, ok_rect, _AUCTION_BODY2_REL)
        if body2_roi is not None:
            body2_txt, _b2_cf = rec._rec_one(body2_roi)
            combined = combined + str(body2_txt or "")
            m = _AUCTION_BUY_RE.search(combined)
    if not m:
        return None
    try:
        qty = max(1, int(m.group(1)))
    except ValueError:
        qty = 1
    item_name = _clean_item_name(m.group(2))
    if not item_name:
        return None

    copper, units, cost_cf = 0, {}, 0.0
    for sc_mul in (0.85, 0.92, 0.78):
        c, u, cf = parse_cost_line(body1_roi, rec, scale=scale * sc_mul, min_ncc=0.50)
        if c > 0:
            copper, units, cost_cf = c, u, cf
            break
    confs = [c for c in (title_cf, body1_cf, cost_cf) if c > 0]
    avg_cf = float(np.mean(confs)) if confs else 0.0
    note = ("交易行：%s" % item_name) if qty <= 1 else ("交易行：%s×%d" % (item_name, qty))
    return {
        "title": str(title_txt or ""),
        "name": item_name,
        "name_conf": float(body1_cf),
        "qty": qty,
        "copper": int(copper),
        "units": units,
        "ok_rect": ok_rect,
        "cc_rect": cc_rect,
        "popup_rect": _auction_popup_rect_from_ok(ok_rect, w, h),
        "scale": float(scale),
        "conf": avg_cf,
        "popup_kind": "auction",
        "note": note,
    }


def parse_popup_image(bgr, rec, allow_downsample=True):
    """检测并解析单帧画面中的「购买物品」或交易行「确认购买」弹窗。

    未命中按钮、标题不含「购买」或 OCR 异常时返回 None；
    纯代币购买也会返回 dict，但 copper==0（上层据此跳过入账）。
    """
    step = 4 if allow_downsample else 1
    found = find_buy_buttons(bgr, step=step)
    if found is None:
        return None
    ok_rect, cc_rect, popup_rect = found
    bw = ok_rect[2] - ok_rect[0]
    scale = bw / BASE_BTN_W
    gap_r = (cc_rect[0] - ok_rect[2]) / float(max(1, bw))

    if gap_r < 0.09:
        auc = _parse_auction_confirm_popup(bgr, rec, ok_rect, cc_rect, scale)
        if auc is not None:
            return auc

    rois = crop_popup_rois(bgr, ok_rect)
    if rois["title"] is None or rois["name"] is None or rois["cost1"] is None:
        if gap_r >= 0.09:
            return _parse_auction_confirm_popup(bgr, rec, ok_rect, cc_rect, scale)
        return None

    title_txt, title_cf = rec._rec_one(rois["title"])
    if "购买" not in (title_txt or ""):
        if gap_r >= 0.09:
            return _parse_auction_confirm_popup(bgr, rec, ok_rect, cc_rect, scale)
        return None

    name_txt, name_cf = rec._rec_one(rois["name"])
    item_name = _clean_item_name(name_txt)
    if not item_name:
        return None

    qty = 1
    qty_cf = 1.0
    if rois["qty"] is not None:
        qty_txt, qty_cf = rec._rec_one(rois["qty"])
        qty = _parse_qty(qty_txt)

    copper, units, cost_cf = parse_cost_line(rois["cost1"], rec, scale=scale)
    confs = [c for c in (title_cf, name_cf, qty_cf, cost_cf) if c > 0]
    avg_cf = float(np.mean(confs)) if confs else 0.0

    return {
        "title": title_txt,
        "name": item_name,
        "name_conf": float(name_cf),
        "qty": qty,
        "copper": int(copper),
        "units": units,
        "ok_rect": ok_rect,
        "cc_rect": cc_rect,
        "popup_rect": popup_rect,
        "scale": float(scale),
        "conf": avg_cf,
    }


# ---------------------------------------------------------------------------
# 成交判定与可选 ChatLog 软补证
# ---------------------------------------------------------------------------
def _point_in_rect(pt, rect, pad=10):
    if pt is None or rect is None:
        return False
    x, y = pt
    l, t, r, b = rect
    return (l - pad) <= x <= (r + pad) and (t - pad) <= y <= (b + pad)


def is_purchase_confirmed(last_click_pos, ok_rect, cc_rect,
                          pressed_confirm=False, pressed_cancel=False,
                          pad=12, last_down_pos=None, cursor_on_close=None,
                          saw_lbtn_press=False, recent_cancel_hover=False):
    """根据最后一次交互判定弹窗消失是否视为「确定购买」。

    采用「排除取消模式」：当剑三以管理员运行而本程序为普通权限时，受 Windows UIPI
    限制 GetAsyncKeyState 恒返回 0，按键盘回车确认时光标仍停在商品上（不在按钮内）。
    因此只要未按 Esc、且点击/消失瞬间/消失前短窗内未落在「取消」热区内，即视为确认购买。
    （Alt+Tab 切出游戏时 crect is None 会重置 tracking，单帧抖动由 miss_count>=2 过滤。）
    """
    if pressed_cancel:
        return False
    # 明确点到或停在取消热区则直接否决
    if _point_in_rect(last_click_pos, cc_rect, pad=pad):
        return False
    if _point_in_rect(last_down_pos, cc_rect, pad=pad):
        return False
    if _point_in_rect(cursor_on_close, cc_rect, pad=pad):
        return False
    # UIPI 拿不到左键坐标时，若消失前 450ms 内最后悬停在「取消」上且未按确定键/点确定按钮，也否决
    if (recent_cancel_hover and not pressed_confirm
            and not _point_in_rect(last_click_pos, ok_rect, pad=pad)
            and not _point_in_rect(last_down_pos, ok_rect, pad=pad)):
        return False
    return True


def check_chat_item_hint(item_name, client_root="", window_sec=6.0, min_ts=None):
    """可选软补证：查最新茗伊 ChatLog 分片近期是否有 MSG_ITEM 你获得：[物品名]。

    只读、失败静默返回 False，绝不阻塞或硬丢弃入账。
    """
    if not item_name:
        return False
    try:
        import ledger_book
        import money_source_infer

        data_root = ledger_book._resolve_mydata_root(client_root or "")
        if not data_root:
            return False
        pat = os.path.join(data_root, "*@zhcn_hd", "userdata", "chat_log", "chatlog_*.db")
        dbs = sorted(glob.glob(pat), key=os.path.getmtime, reverse=True)
        if not dbs:
            return False
        now = time.time()
        lo = int(now - float(window_sec))
        if min_ts is not None:
            lo = max(lo, int(min_ts))
        target = "[%s]" % item_name
        for db in dbs[:2]:
            con, tmp = money_source_infer._open_ro(db)
            if con is None:
                continue
            try:
                cols = [r[1] for r in con.execute("PRAGMA table_info(ChatLog)")]
                if "type" in cols:
                    rows = con.execute(
                        "SELECT text FROM ChatLog WHERE type='MSG_ITEM' AND time>=? "
                        "ORDER BY time DESC LIMIT 40",
                        (lo,),
                    ).fetchall()
                else:
                    rows = con.execute(
                        "SELECT text FROM ChatLog WHERE time>=? ORDER BY time DESC LIMIT 60",
                        (lo,),
                    ).fetchall()
                for (tx,) in rows:
                    s = str(tx or "")
                    if "你获得" in s and target in s:
                        return True
            finally:
                try:
                    con.close()
                except Exception:
                    pass
                if tmp and os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
    except Exception:
        return False
    return False


# ---------------------------------------------------------------------------
# Win32 前台窗口与轻量按键轮询（不用 WH_MOUSE_LL 全局钩子）
# ---------------------------------------------------------------------------
class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long), ("top", ctypes.c_long),
        ("right", ctypes.c_long), ("bottom", ctypes.c_long),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


_WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def _process_creation_time(pid):
    """返回进程启动时间戳（Unix 秒，失败返回 0.0）。"""
    k = ctypes.windll.kernel32
    hproc = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not hproc:
        return 0.0
    try:
        ct = _FILETIME()
        et = _FILETIME()
        kt = _FILETIME()
        ut = _FILETIME()
        if not k.GetProcessTimes(hproc, ctypes.byref(ct), ctypes.byref(et),
                                 ctypes.byref(kt), ctypes.byref(ut)):
            return 0.0
        ft = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
        if ft <= 116444736000000000:
            return 0.0
        return (ft - 116444736000000000) / 10000000.0
    finally:
        k.CloseHandle(hproc)


def list_game_processes():
    """枚举当前运行中的剑三顶层可见窗口进程，按启动时间升序返回。"""
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    seen = {}

    def _cb(hwnd, _lp):
        if not hwnd or not u.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        p = int(pid.value)
        if not p or p in seen:
            return True
        hproc = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, p)
        if not hproc:
            return True
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint32(512)
            if not k.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
                return True
            exe = os.path.basename(buf.value).lower()
            if exe not in _GAME_EXE_NAMES:
                return True
        finally:
            k.CloseHandle(hproc)
        tlen = u.GetWindowTextLengthW(hwnd)
        title = ""
        if tlen > 0:
            tbuf = ctypes.create_unicode_buffer(tlen + 1)
            u.GetWindowTextW(hwnd, tbuf, tlen + 1)
            title = tbuf.value
        seen[p] = {
            "pid": p,
            "created_ts": _process_creation_time(p),
            "title": title,
        }
        return True

    proc = _WNDENUMPROC(_cb)
    u.EnumWindows(proc, 0)
    out = list(seen.values())
    out.sort(key=lambda item: (item["created_ts"], item["pid"]))
    return out


def parse_window_server(title):
    """解析剑三窗口标题（如 '剑网3 - 破阵子 @ 双线区'）返回 (server, region)。"""
    s = str(title or "").strip()
    m = re.search(r"-\s*([^\s@]+)\s*@\s*([^\s]+)", s)
    if not m:
        return "", ""
    return m.group(1).strip(), m.group(2).strip()


def parse_my_info_file(path):
    """解析茗伊 <uid>@zhcn_hd/info.jx3dat，返回 {uid, name, server, region, time}。"""
    text = ""
    for enc in ("gbk", "utf-8"):
        try:
            with open(path, "r", encoding=enc, errors="strict") as f:
                text = f.read()
            break
        except UnicodeDecodeError:
            continue
        except OSError:
            return None
    if not text:
        try:
            with open(path, "r", encoding="gbk", errors="replace") as f:
                text = f.read()
        except OSError:
            return None
    if not text:
        return None

    def _str_field(key):
        m = re.search(r'\b%s\s*=\s*"([^"]*)"' % re.escape(key), text)
        return m.group(1).strip() if m else ""

    def _int_field(key):
        m = re.search(r'\b%s\s*=\s*(\d+)' % re.escape(key), text)
        return int(m.group(1)) if m else 0

    uid = _str_field("uid")
    name = _str_field("name")
    server = _str_field("server")
    region = _str_field("region")
    info_time = _int_field("time")
    if not uid and not name:
        return None
    return {
        "uid": uid,
        "name": name,
        "server": server,
        "region": region,
        "time": info_time,
    }


def _role_activity_ts(role_dir, info_path, info_time):
    """以 info.jx3dat 的登录时间戳为准，避免旧角色下线刷盘 userdata.db / logs 反超当前在线角色。"""
    t = float(info_time or 0)
    if t > 0:
        return t
    try:
        if os.path.isfile(info_path):
            return float(os.path.getmtime(info_path))
    except OSError:
        pass
    return 0.0


def scan_all_roles(client_root=""):
    """扫描茗伊 my#data/<uid>@zhcn_hd/ 下所有角色，按 activity_ts 降序返回列表。"""
    try:
        import ledger_book
        data_root = ledger_book._resolve_mydata_root(client_root or "")
    except Exception:
        return []
    if not data_root or not os.path.isdir(data_root):
        return []

    cands = []
    try:
        entries = os.listdir(data_root)
    except OSError:
        return []

    for entry in entries:
        low = entry.lower()
        if not low.endswith("@zhcn_hd") or low.startswith("!all-users"):
            continue
        role_dir = os.path.join(data_root, entry)
        if not os.path.isdir(role_dir):
            continue
        info_path = os.path.join(role_dir, "info.jx3dat")
        if not os.path.isfile(info_path):
            continue
        parsed = parse_my_info_file(info_path)
        if not parsed:
            continue
        uid = parsed["uid"] or entry.split("@", 1)[0]
        parsed["uid"] = uid
        parsed["activity_ts"] = float(_role_activity_ts(role_dir, info_path, parsed.get("time", 0)))
        cands.append({
            "uid": uid,
            "name": parsed["name"],
            "server": parsed["server"],
            "region": parsed["region"],
            "activity_ts": float(parsed["activity_ts"]),
        })

    cands.sort(key=lambda c: c.get("activity_ts", 0.0), reverse=True)
    return cands


def match_title_role(window_title, roles):
    """若窗口标题直接包含某个已知角色名（长名优先），返回该角色字典。"""
    title = str(window_title or "").strip()
    if not title or not roles:
        return None
    ordered = sorted(
        (r for r in roles if r.get("name")),
        key=lambda r: len(str(r.get("name") or "")),
        reverse=True,
    )
    for r in ordered:
        nm = str(r.get("name") or "").strip()
        if nm and nm in title:
            return dict(r)
    return None


_MY_LOG_RE = re.compile(r"^JX3_MY_[A-Za-z0-9_.-]+\.log$")
_RELEASE_MARKER = b"OnUserSettingsRelease"
_MAX_MY_LOG_BYTES = 2 * 1024 * 1024


def _probe_role_log_session(role_dir, min_ts=0.0):
    """参考 JX3TNT：探测角色最新茗伊运行日志及 OnUserSettingsRelease 退出标记。"""
    log_root = os.path.join(role_dir, "logs")
    if not os.path.isdir(log_root):
        return {"has_log": False, "released": False, "session_started_ts": 0.0, "last_active_ts": 0.0}
    cands = []
    min_ct = (float(min_ts) - 10.0) if min_ts > 0 else 0.0
    try:
        for dirpath, _dirnames, filenames in os.walk(log_root):
            for fn in filenames:
                if not _MY_LOG_RE.match(fn):
                    continue
                fp = os.path.join(dirpath, fn)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                if st.st_size <= 0:
                    continue
                ct_f = float(st.st_ctime)
                mt_f = float(st.st_mtime)
                # 茗伊按天复用日志文件：同日二次登录时 ctime 仍停在第一次建文件时刻，
                # 必须以 mtime 判断本次进程是否写入过日志，避免漏判当前在线角色。
                if min_ct > 0 and max(ct_f, mt_f) < min_ct:
                    continue
                cands.append((max(ct_f, mt_f), ct_f, mt_f, fp))
    except OSError:
        return {"has_log": False, "released": False, "session_started_ts": 0.0, "last_active_ts": 0.0}
    if not cands:
        return {"has_log": False, "released": False, "session_started_ts": 0.0, "last_active_ts": 0.0}
    cands.sort(key=lambda t: t[0], reverse=True)
    _latest, ct, mt, fp = cands[0]
    released = False
    try:
        with open(fp, "rb") as f:
            f.seek(0, os.SEEK_END)
            sz = f.tell()
            if sz > _MAX_MY_LOG_BYTES:
                f.seek(sz - _MAX_MY_LOG_BYTES)
            else:
                f.seek(0)
            data = f.read(_MAX_MY_LOG_BYTES)
        last_rel = data.rfind(_RELEASE_MARKER)
        if last_rel != -1:
            # 仅当退出标记位于日志末尾（其后无新一轮登录写入）才判定已下线
            tail = data[last_rel + len(_RELEASE_MARKER):]
            tail_lines = [ln for ln in tail.splitlines() if ln.strip()]
            released = (len(tail) <= 512 and len(tail_lines) <= 5)
    except OSError:
        released = False
    gkp_mt = 0.0
    gkp_path = os.path.join(role_dir, "userdata", "gkp", "current.gkp.jx3dat")
    try:
        if os.path.isfile(gkp_path):
            gkp_mt = float(os.path.getmtime(gkp_path))
    except OSError:
        gkp_mt = 0.0
    return {
        "has_log": True,
        "released": bool(released),
        "session_started_ts": ct,
        "last_active_ts": max(ct, mt, gkp_mt),
    }


def enrich_roles_with_session(roles, client_root="", min_proc_ts=0.0):
    """为候选角色补充茗伊日志在线/退出证据（仅探测最近活跃角色，避免扫描全部历史号）。"""
    if not roles:
        return []
    try:
        import ledger_book
        data_root = ledger_book._resolve_mydata_root(client_root or "")
    except Exception:
        data_root = ""
    if not data_root or not os.path.isdir(data_root):
        return [dict(r) for r in roles]
    cutoff = (float(min_proc_ts) - 3600.0) if min_proc_ts > 0 else 0.0
    out = []
    for r in roles:
        nr = dict(r)
        act_ts = float(nr.get("activity_ts") or 0.0)
        uid = str(nr.get("uid") or "").strip()
        if uid and (cutoff <= 0 or act_ts >= cutoff):
            role_dir = os.path.join(data_root, "%s@zhcn_hd" % uid)
            if os.path.isdir(role_dir):
                ev = _probe_role_log_session(role_dir, min_ts=min_proc_ts)
                nr["has_log"] = ev["has_log"]
                nr["released"] = ev["released"]
                nr["last_active_ts"] = ev["last_active_ts"] if ev["last_active_ts"] > 0 else act_ts
            else:
                nr.setdefault("has_log", False)
                nr.setdefault("released", False)
                nr.setdefault("last_active_ts", act_ts)
        else:
            nr.setdefault("has_log", False)
            nr.setdefault("released", False)
            nr.setdefault("last_active_ts", act_ts)
        out.append(nr)
    return out


def match_pids_to_roles(procs, roles):
    """将多开游戏进程列表与角色登录证据一对一配对，返回 {pid: role_dict}。

    参考 JX3TNT：
    - 优先剔除日志含 OnUserSettingsRelease（已正常小退/退出）的角色；
    - 未释放日志数多于存活进程数时（Alt+F4/崩溃残留），按最近活跃时间取前 N 个；
    - 在每个进程的启动时间区间 [created_ts - 10, next_created_ts) 内取最新匹配角色。
    """
    if not procs or not roles:
        return {}
    sorted_procs = sorted(procs, key=lambda p: (float(p.get("created_ts") or 0.0), int(p.get("pid") or 0)))
    result = {}
    taken_uids = set()

    # Pass 1: 窗口标题直接命中角色名（零误差）
    for p in sorted_procs:
        hit = match_title_role(p.get("title", ""), roles)
        if hit and hit.get("uid") not in taken_uids:
            result[int(p["pid"])] = hit
            taken_uids.add(hit["uid"])

    rem_procs = [p for p in sorted_procs if int(p["pid"]) not in result]
    if not rem_procs:
        return result

    # Pass 2 候选过滤：若存在日志证据，剔除已正常释放(OnUserSettingsRelease)的角色
    cand_roles = [r for r in roles if r.get("uid") not in taken_uids]
    has_any_log = any(bool(r.get("has_log")) for r in cand_roles)
    if has_any_log:
        online = [r for r in cand_roles if r.get("has_log") and not r.get("released")]
        if online:
            # 存活进程数上限裁剪：若残留未释放日志 > 剩余进程数，只保留最近活跃的前 N 个
            need = len(rem_procs)
            if len(online) > need:
                online.sort(
                    key=lambda r: max(float(r.get("last_active_ts") or 0.0), float(r.get("activity_ts") or 0.0)),
                    reverse=True,
                )
                online = online[:need]
            cand_roles = online
        else:
            non_released = [r for r in cand_roles if not r.get("released")]
            if non_released:
                cand_roles = non_released

    # Pass 2: 剩余进程按启动时间区间 [created_ts - 10, next_created_ts) 配对
    for i, p in enumerate(sorted_procs):
        pid = int(p["pid"])
        if pid in result:
            continue
        t_created = float(p.get("created_ts") or 0.0)
        t_lo = (t_created - 10.0) if t_created > 0 else 0.0
        t_hi = float("inf")
        if t_created > 0:
            for q in sorted_procs[i + 1:]:
                qt = float(q.get("created_ts") or 0.0)
                if qt > t_created:
                    t_hi = qt
                    break
        avail = [r for r in cand_roles if r.get("uid") not in taken_uids]
        if not avail:
            break
        win_server, _win_region = parse_window_server(p.get("title", ""))
        pool = avail
        if win_server:
            same_srv = [r for r in avail if r.get("server") == win_server]
            if same_srv:
                pool = same_srv
        in_win = [r for r in pool if t_lo <= float(r.get("activity_ts") or 0.0) < t_hi]
        chosen = None
        if in_win:
            # 同一进程区间 [t_lo, t_hi) 内取最新登录记录（兼容单窗口内小退换号）
            chosen = max(in_win, key=lambda r: float(r.get("activity_ts") or 0.0))
        else:
            after = [r for r in pool if float(r.get("activity_ts") or 0.0) >= t_lo]
            if after:
                chosen = max(after, key=lambda r: float(r.get("activity_ts") or 0.0))
            elif t_created <= 0:
                chosen = max(pool, key=lambda r: float(r.get("activity_ts") or 0.0))
        if chosen is not None:
            result[pid] = dict(chosen)
            taken_uids.add(chosen["uid"])
    return result


class PidRoleBinder:
    """维护多开剑三窗口的 PID -> 角色 绑定表，支持切换跟随、小退换号与手动纠偏。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._pid_map = {}
        self._uid_ts = {}
        self._last_fg_pid = 0
        self._initialized_ts = False

    def _assign_locked(self, pid, role):
        uid = str(role.get("uid") or "")
        if uid:
            stale = [p for p, r in self._pid_map.items() if p != pid and str(r.get("uid") or "") == uid]
            for p in stale:
                self._pid_map.pop(p, None)
        self._pid_map[int(pid)] = dict(role)

    def resolve(self, fg_pid, window_title, roles, procs_provider=list_game_processes, client_root=""):
        with self._lock:
            pid = int(fg_pid or 0)
            if pid > 0:
                self._last_fg_pid = pid
            if not roles:
                return dict(self._pid_map[pid]) if pid in self._pid_map else None

            # 1) 窗口标题直接命中角色名
            if pid > 0:
                title_hit = match_title_role(window_title, roles)
                if title_hit is not None:
                    self._assign_locked(pid, title_hit)
                    for r in roles:
                        u = str(r.get("uid") or "")
                        if u:
                            self._uid_ts[u] = float(r.get("activity_ts") or 0.0)
                    self._initialized_ts = True
                    return dict(title_hit)

            # 2) 运行中某个角色 info.jx3dat 时间戳变新（含后台切出 pid=0 场景）
            #    - 前台窗口：仅在当前前台角色未保持在线时改绑（避免窗口 B 后台登录误覆盖窗口 A）
            #    - 后台(pid=0)：绑定到未绑定新进程，或单进程场景下改绑该唯一进程
            if self._initialized_ts:
                fresh = [
                    r for r in roles
                    if float(r.get("activity_ts") or 0.0) > self._uid_ts.get(str(r.get("uid") or ""), 0.0) + 0.5
                ]
                if fresh:
                    newest = max(fresh, key=lambda r: float(r.get("activity_ts") or 0.0))
                    if pid > 0:
                        cur_bound = self._pid_map.get(pid)
                        cur_still_online = False
                        if cur_bound is not None:
                            cur_uid = str(cur_bound.get("uid") or "")
                            cur_r = next((r for r in roles if str(r.get("uid") or "") == cur_uid), None)
                            if cur_r is not None and cur_r.get("has_log") and not cur_r.get("released"):
                                cur_still_online = True
                        if not cur_still_online:
                            self._assign_locked(pid, newest)
                    else:
                        try:
                            bg_procs = procs_provider() or []
                        except Exception:
                            bg_procs = []
                        if bg_procs:
                            bg_live = {int(p.get("pid") or 0) for p in bg_procs if int(p.get("pid") or 0) > 0}
                            dead = [p for p in list(self._pid_map.keys()) if p not in bg_live]
                            for p in dead:
                                self._pid_map.pop(p, None)
                            unbound = [p for p in bg_procs if int(p.get("pid") or 0) not in self._pid_map]
                            if unbound:
                                self._assign_locked(int(unbound[-1]["pid"]), newest)
                            elif len(bg_procs) == 1:
                                self._assign_locked(int(bg_procs[0]["pid"]), newest)
            for r in roles:
                u = str(r.get("uid") or "")
                if u:
                    self._uid_ts[u] = float(r.get("activity_ts") or 0.0)
            self._initialized_ts = True

            # 3) 前台 PID 尚未绑定，或当前前台非游戏(pid=0) -> 枚举后台运行中剑三进程配对
            if (pid > 0 and pid not in self._pid_map) or pid == 0:
                try:
                    procs = procs_provider() or []
                except Exception:
                    procs = []
                live_pids = {int(p.get("pid") or 0) for p in procs if int(p.get("pid") or 0) > 0}
                if pid > 0:
                    live_pids.add(pid)
                if live_pids:
                    dead = [p for p in list(self._pid_map.keys()) if p not in live_pids]
                    for p in dead:
                        self._pid_map.pop(p, None)
                    match_roles = roles
                    if client_root and not any("has_log" in r for r in roles):
                        cts = [float(p.get("created_ts") or 0.0) for p in procs if float(p.get("created_ts") or 0.0) > 0]
                        min_pt = min(cts) if cts else 0.0
                        match_roles = enrich_roles_with_session(roles, client_root=client_root, min_proc_ts=min_pt)
                    matched = match_pids_to_roles(procs, match_roles)
                    bound_uids = {str(r.get("uid") or "") for r in self._pid_map.values()}
                    for mp, mr in matched.items():
                        if mp not in self._pid_map and str(mr.get("uid") or "") not in bound_uids:
                            self._pid_map[mp] = dict(mr)
                            bound_uids.add(str(mr.get("uid") or ""))
                if pid == 0 and procs:
                    last_p = int(self._last_fg_pid or 0)
                    if last_p > 0 and last_p in self._pid_map:
                        return dict(self._pid_map[last_p])
                    latest_p = int(procs[-1].get("pid") or 0)
                    if latest_p > 0 and latest_p in self._pid_map:
                        return dict(self._pid_map[latest_p])

            # 4) 返回当前 PID 绑定角色；未命中则按区服兜底最新角色
            if pid > 0 and pid in self._pid_map:
                return dict(self._pid_map[pid])
            win_server, _win_region = parse_window_server(window_title)
            pool = roles
            if win_server:
                same_srv = [r for r in roles if r.get("server") == win_server]
                if same_srv:
                    pool = same_srv
            return dict(pool[0]) if pool else None

    def bind_manual(self, uid, name="", server="", region=""):
        with self._lock:
            pid = int(self._last_fg_pid or 0)
            if pid <= 0 and self._pid_map:
                pid = int(list(self._pid_map.keys())[-1] or 0)
            if pid <= 0 or not uid:
                return 0, None
            role = {
                "uid": str(uid),
                "name": str(name or ""),
                "server": str(server or ""),
                "region": str(region or ""),
                "activity_ts": time.time(),
            }
            self._assign_locked(pid, role)
            return pid, dict(role)


def detect_active_role(client_root="", window_title=""):
    """基于茗伊 my#data/<uid>@zhcn_hd/ 实时文件信号 + 窗口标题识别当前登录角色。

    返回 {"uid", "name", "server", "region", "activity_ts"} 或 None。
    """
    cands = scan_all_roles(client_root)
    if not cands:
        return None
    title_hit = match_title_role(window_title, cands)
    if title_hit is not None:
        return title_hit
    win_server, _win_region = parse_window_server(window_title)
    if win_server:
        same_srv = [c for c in cands if c.get("server") == win_server]
        if same_srv:
            cands = same_srv
    return dict(cands[0])


def detect_running_role(client_root="", window_title="", procs_provider=list_game_processes):
    """结合运行中的剑三进程启动时间与 info.jx3dat 配对，返回当前最可能在线的角色。"""
    roles = scan_all_roles(client_root)
    if not roles:
        return None
    title_hit = match_title_role(window_title, roles)
    if title_hit is not None:
        return title_hit
    try:
        procs = procs_provider() or []
    except Exception:
        procs = []
    if procs:
        cts = [float(p.get("created_ts") or 0.0) for p in procs if float(p.get("created_ts") or 0.0) > 0]
        min_pt = min(cts) if cts else 0.0
        roles = enrich_roles_with_session(roles, client_root=client_root, min_proc_ts=min_pt)
        matched = match_pids_to_roles(procs, roles)
        latest_pid = int(procs[-1].get("pid") or 0)
        if latest_pid in matched:
            return dict(matched[latest_pid])
        if matched:
            return dict(next(iter(matched.values())))
    return detect_active_role(client_root, window_title=window_title)


def _foreground_game_info_with_pid():
    """若当前前台窗口是剑三客户端，返回 ((l, t, r, b), window_title, pid)；否则 (None, "", 0)。"""
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None, "", 0
    pid = ctypes.c_ulong(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None, "", 0
    hproc = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return None, "", 0
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_uint32(512)
        if not k.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return None, "", 0
        exe = os.path.basename(buf.value).lower()
        if exe not in _GAME_EXE_NAMES:
            return None, "", 0
    finally:
        k.CloseHandle(hproc)

    rc = _RECT()
    if not u.GetClientRect(hwnd, ctypes.byref(rc)):
        return None, "", 0
    tl = _POINT(rc.left, rc.top)
    br = _POINT(rc.right, rc.bottom)
    u.ClientToScreen(hwnd, ctypes.byref(tl))
    u.ClientToScreen(hwnd, ctypes.byref(br))
    if br.x <= tl.x or br.y <= tl.y:
        return None, "", 0
    tlen = u.GetWindowTextLengthW(hwnd)
    title = ""
    if tlen > 0:
        tbuf = ctypes.create_unicode_buffer(tlen + 1)
        u.GetWindowTextW(hwnd, tbuf, tlen + 1)
        title = tbuf.value
    return (int(tl.x), int(tl.y), int(br.x), int(br.y)), title, int(pid.value)


def _foreground_game_info():
    """若当前前台窗口是剑三客户端，返回 ((l, t, r, b), window_title)；否则 (None, "")。"""
    crect, title, _pid = _foreground_game_info_with_pid()
    return crect, title


def _foreground_game_client_rect():
    """若当前前台窗口是剑三客户端，返回其物理屏幕客户区 (l, t, r, b)；否则 None。"""
    crect, _title = _foreground_game_info()
    return crect


def _cursor_phys():
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return (int(pt.x), int(pt.y))
    return None


def grab_frame_srccopy(bbox):
    """GDI BitBlt 仅使用 SRCCOPY（不带 CAPTUREBLT）抓屏，避免 Windows 光标闪烁。"""
    l, t, r, b = [int(v) for v in bbox]
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid bbox: {bbox!r}")
    api = pet_ocr._gdi_api()
    u, g = api["u"], api["g"]
    hdc = u.GetDC(None)
    if not hdc:
        raise OSError("GetDC failed")
    mem = bmp = old = None
    try:
        mem = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, w, h)
        if not mem or not bmp:
            raise OSError("CreateCompatibleDC/Bitmap failed")
        old = g.SelectObject(mem, bmp)
        if not g.BitBlt(mem, 0, 0, w, h, hdc, l, t, _SRCCOPY):
            raise OSError("BitBlt failed")
        g.SelectObject(mem, old)
        old = None
        bmi = pet_ocr._BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(pet_ocr._BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        arr = np.empty((h, w, 4), dtype=np.uint8)
        lines = g.GetDIBits(mem, bmp, 0, h, ctypes.c_void_p(arr.ctypes.data),
                            ctypes.byref(bmi), 0)
        if lines != h:
            raise OSError(f"GetDIBits lines={lines}")
        return arr[:, :, :3].copy()
    finally:
        if old:
            g.SelectObject(mem, old)
        if bmp:
            g.DeleteObject(bmp)
        if mem:
            g.DeleteDC(mem)
        u.ReleaseDC(None, hdc)


def _key_state(vk):
    """返回 (is_down, was_pressed_since_last_call)。"""
    st = ctypes.windll.user32.GetAsyncKeyState(vk)
    return bool(st & 0x8000), bool(st & 0x0001)


def _roi_sig(bgr, ok_rect):
    """截取数量+花费区域缩略灰度图，用于追踪态判断数值是否变化。"""
    q = _crop_rel(bgr, ok_rect, ROI_QTY)
    c = _crop_rel(bgr, ok_rect, ROI_COST1)
    parts = []
    for sub in (q, c):
        if sub is not None and sub.size > 0:
            g = sub.mean(axis=2, dtype=np.float32)
            parts.append(g[::2, ::2].ravel())
    if not parts:
        return None
    return np.concatenate(parts)


def _roi_sig_changed(sig_a, sig_b, thresh=3.0):
    if sig_a is None or sig_b is None or sig_a.shape != sig_b.shape:
        return True
    return float(np.abs(sig_a - sig_b).mean()) > thresh


def _name_sig(bgr, ok_rect):
    """截取物品名区域缩略灰度图，用于追踪态判断 Tooltip 遮挡是否变化。"""
    sub = _crop_rel(bgr, ok_rect, ROI_NAME)
    if sub is None or sub.size == 0:
        return None
    g = sub.mean(axis=2, dtype=np.float32)
    return g[::2, ::2].ravel()


def _is_suspect_item_name(name, conf=1.0):
    """判断识别出的物品名是否疑似被浮窗(Tooltip)遮挡污染。"""
    s = str(name or "").strip()
    if not s or float(conf or 0.0) < 0.85:
        return True
    return bool(re.search(r"[,，:：;；]|\d{2,}", s))


def _should_replace_name(old_name, old_conf, new_name, new_conf):
    """决定追踪态重扫出的候选名称是否应覆盖当前名称（防止后来浮窗污染好名字）。"""
    cand = str(new_name or "").strip()
    if not cand:
        return False
    old_bad = _is_suspect_item_name(old_name, old_conf)
    new_bad = _is_suspect_item_name(cand, new_conf)
    if old_bad and not new_bad:
        return True
    if not old_bad and new_bad:
        return False
    return float(new_conf or 0.0) > float(old_conf or 0.0) + 0.01


def _is_distinct_item_switch(old_name, old_conf, new_name, new_conf):
    """连续快速购买时两单间弹窗几乎无间隙，判断是否从旧物品切换成了全新物品。"""
    old_s = str(old_name or "").strip()
    new_s = str(new_name or "").strip()
    if not old_s or not new_s or old_s == new_s:
        return False
    if _is_suspect_item_name(old_s, old_conf) or _is_suspect_item_name(new_s, new_conf):
        return False
    if float(new_conf or 0.0) < 0.88:
        return False
    if old_s in new_s or new_s in old_s:
        return False
    return True


# ---------------------------------------------------------------------------
# 后台监控线程
# ---------------------------------------------------------------------------
class BuyPopupMonitor(QThread):
    """低开销后台监控剑三「购买物品」弹窗。

    休眠态：非剑三前台每 400ms 检查一次，不抓图。
    空闲态：每 450ms 粗扫客户区（step=4）；左键或右键触发后 120ms 补扫一次。
    追踪态：每 90ms 仅做双按钮检测（~1-2ms），仅在数量/花费像素变化时增量重跑 OCR，
            不阻塞 25ms 按键/鼠标轮询。
    """

    purchase_detected = Signal(dict)
    status_changed = Signal(str)
    active_role_changed = Signal(dict)

    def __init__(self, rec=None, client_root="", parent=None):
        super().__init__(parent)
        self._rec = rec
        self._client_root = str(client_root or "")
        self._stop_ev = threading.Event()
        self._dedup = {}  # (name, qty, copper) -> timestamp
        self._active_role = None
        self._last_role_check = 0.0
        self._last_refreshed_pid = 0
        self._binder = PidRoleBinder()
        self._room_since = 0
        self._room_last_poll = 0.0
        self._room_db_stat = {}
        self._room_seen = set()

    def _idle_status_text(self):
        role = self._active_role
        if role and role.get("name"):
            return "监控：%s" % role["name"]
        return "购买监控运行中"

    def _log(self, tag, msg=""):
        """写入轻量诊断日志到 %TEMP%\\jx3_buy_mon.log（限 300 行，无敏感信息）。"""
        if not hasattr(self, "_log_lines"):
            self._log_lines = 0
        if self._log_lines >= 300:
            return
        try:
            import tempfile
            p = os.path.join(tempfile.gettempdir(), "jx3_buy_mon.log")
            ts = time.strftime("%H:%M:%S")
            mode = "w" if self._log_lines == 0 else "a"
            with open(p, mode, encoding="utf-8") as f:
                f.write("%s [%s] %s\n" % (ts, tag, msg))
            self._log_lines += 1
        except Exception:
            pass

    def bind_manual_role(self, uid, name="", server=""):
        """用户在记账页手动切换角色时，把最近活跃的剑三窗口 PID 改绑到该角色。"""
        pid, role = self._binder.bind_manual(uid, name=name, server=server)
        if role is not None:
            self._active_role = role
            self._log("MANUAL_BIND", "pid=%d %s (%s)" % (pid, role.get("name", ""), role.get("server", "")))
            self.status_changed.emit(self._idle_status_text())
        return role

    def _refresh_active_role(self, window_title="", fg_pid=0, force=False):
        now = time.monotonic()
        pid = int(fg_pid or 0)
        if pid > 0 and pid != self._last_refreshed_pid:
            force = True
        if not force and (now - self._last_role_check) < 3.0:
            return self._active_role
        self._last_role_check = now
        if pid > 0:
            self._last_refreshed_pid = pid
        roles = scan_all_roles(self._client_root)
        role = self._binder.resolve(pid, window_title, roles, client_root=self._client_root)
        old_uid = (self._active_role or {}).get("uid") if self._active_role else None
        new_uid = (role or {}).get("uid") if role else None
        self._active_role = role
        if new_uid != old_uid:
            self._log("ROLE", "pid=%d %s (%s)" % (
                pid,
                role.get("name", "") if role else "None",
                role.get("server", "") if role else ""))
            if role is not None:
                self.active_role_changed.emit(dict(role))
            self.status_changed.emit(self._idle_status_text())
        return role

    def set_client_root(self, root):
        self._client_root = str(root or "")

    def stop(self):
        self._stop_ev.set()

    def _is_dup(self, name, qty, copper, now, ttl=0.9):
        key = (name, int(qty), int(copper))
        # 顺手清理过期项
        expired = [k for k, ts in self._dedup.items() if now - ts > ttl]
        for k in expired:
            self._dedup.pop(k, None)
        if key in self._dedup:
            return True
        self._dedup[key] = now
        return False

    def _ensure_rec(self):
        if self._rec is not None:
            return self._rec
        model_path = pet_ocr.find_model()
        self._rec = pet_ocr.OcrRec(model_path)
        return self._rec

    def _poll_room_auctions(self, crect=None):
        """轻量轮询茗伊 MSG_ROOM 聊天库，实时捕获自己拍装备成交并触发记账与悬浮提示。"""
        now = time.monotonic()
        if self._room_since <= 0 or (now - self._room_last_poll) < 2.5:
            return
        self._room_last_poll = now
        try:
            import glob
            import ledger_book
            import money_source_infer
        except Exception:
            return
        data_root = ledger_book._resolve_mydata_root(self._client_root)
        if not data_root:
            return
        role_map = {}
        try:
            for r in (scan_all_roles(self._client_root) or []):
                uid = str(r.get("uid") or "").strip()
                nm = str(r.get("name") or "").strip()
                if uid and nm:
                    role_map[uid] = (nm, str(r.get("server") or "").strip())
        except Exception:
            pass
        ar = self._active_role if isinstance(self._active_role, dict) else None
        if ar and ar.get("uid") and ar.get("name"):
            role_map[str(ar["uid"]).strip()] = (
                str(ar["name"]).strip(), str(ar.get("server") or "").strip()
            )
        if not role_map:
            return
        since = int(self._room_since)
        for uid, (rname, rsrv) in role_map.items():
            pat = os.path.join(data_root, "%s@*" % uid, "userdata", "chat_log", "chatlog*.db")
            for db_path in glob.glob(pat):
                try:
                    st = os.stat(db_path)
                except OSError:
                    continue
                if st.st_mtime < since - 5:
                    continue
                sig = (st.st_mtime_ns, st.st_size)
                if self._room_db_stat.get(db_path) == sig:
                    continue
                self._room_db_stat[db_path] = sig
                con, tmp = money_source_infer._open_ro(db_path)
                if con is None:
                    continue
                try:
                    cols = [r[1] for r in con.execute("PRAGMA table_info(ChatLog)")]
                    if "type" in cols:
                        rows = con.execute(
                            "SELECT time, COALESCE(text,''), COALESCE(msg,'') FROM ChatLog "
                            "WHERE type='MSG_ROOM' AND time>=? "
                            "AND text LIKE '%花费[%' AND text LIKE '%购买了[%' "
                            "ORDER BY time",
                            (since,),
                        ).fetchall()
                    else:
                        raw_rows = con.execute(
                            "SELECT time, COALESCE(text,''), COALESCE(msg,'') FROM ChatLog "
                            "WHERE time>=? "
                            "AND text LIKE '%花费[%' AND text LIKE '%购买了[%' "
                            "ORDER BY time",
                            (since,),
                        ).fetchall()
                        rows = [
                            (t, tx, mg) for t, tx, mg in raw_rows
                            if money_source_infer._legacy_type(mg) == "MSG_ROOM"
                        ]
                except Exception:
                    rows = []
                finally:
                    try:
                        con.close()
                    except Exception:
                        pass
                    if tmp:
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                seq_map = {}
                for t, tx, _mg in rows:
                    parsed = ledger_book.parse_room_auction_text(tx)
                    if not parsed:
                        continue
                    buyer, copper, target, item_name = parsed
                    if not ledger_book.room_buyer_matches_role(buyer, rname, rsrv):
                        continue
                    base_k = (uid, int(t), int(copper), item_name)
                    seq = seq_map.get(base_k, 0)
                    seq_map[base_k] = seq + 1
                    seen_k = (uid, int(t), int(copper), item_name, seq)
                    if seen_k in self._room_seen:
                        continue
                    self._room_seen.add(seen_k)
                    note = ("拍团(代拍)：%s" % item_name) if target else ("拍团：%s" % item_name)
                    out = {
                        "name": item_name,
                        "qty": 1,
                        "copper": int(copper),
                        "ts": float(t),
                        "note": note,
                        "role": {"uid": uid, "name": rname, "server": rsrv},
                        "chat_verified": True,
                        "win_rect": tuple(crect) if crect is not None else None,
                        "source": "room_auction",
                    }
                    self._log("ROOM_EMIT", "name=%s copper=%d role=%s" % (item_name, copper, rname))
                    self.purchase_detected.emit(out)

    def _reset_tracking_state(self):
        return None, None, None, False, False, False, 0

    def run(self):
        try:
            rec = self._ensure_rec()
        except Exception as e:
            self.status_changed.emit("购买监控启动失败：%s" % e)
            return

        self._log_lines = 0
        self._log("START", "client_root=%s" % self._client_root)
        self._room_since = int(time.time()) - 2
        self._room_last_poll = 0.0
        self._room_db_stat = {}
        self._room_seen = set()
        self._refresh_active_role(force=True)
        self.status_changed.emit(self._idle_status_text())

        tracking = None       # dict: latest parse_popup_image result + origin
        track_sig = None
        name_sig = None
        last_scan_ts = 0.0
        extra_scan_at = 0.0
        prev_lbtn = False
        prev_rbtn = False
        prev_ret = False
        prev_spc = False
        prev_esc = False
        last_click_rel = None
        last_down_rel = None
        saw_lbtn_press = False
        pressed_confirm = False
        pressed_cancel = False
        miss_count = 0
        first_miss_cur = None
        first_miss_ts = 0.0
        last_on_ok_ts = 0.0
        last_on_cc_ts = 0.0
        popup_found_wall = 0.0
        prev_fg_pid = 0
        last_popup_rect = None
        last_emit_ts = 0.0
        last_fast_scan_ts = 0.0

        while not self._stop_ev.is_set():
            now = time.monotonic()
            crect, fg_title, fg_pid = _foreground_game_info_with_pid()
            if fg_pid != prev_fg_pid and tracking is not None:
                (tracking, last_click_rel, last_down_rel,
                 saw_lbtn_press, pressed_confirm, pressed_cancel, miss_count) = self._reset_tracking_state()
                track_sig = None
                name_sig = None
                first_miss_cur = None
                first_miss_ts = 0.0
                last_on_ok_ts = 0.0
                last_on_cc_ts = 0.0
                last_popup_rect = None
            elif fg_pid != prev_fg_pid:
                last_popup_rect = None
            prev_fg_pid = fg_pid
            in_burst = (tracking is not None) or (last_emit_ts > 0 and (now - last_emit_ts) < 5.0)
            if not in_burst or self._active_role is None:
                self._refresh_active_role(window_title=fg_title, fg_pid=fg_pid, force=False)
            if not in_burst:
                self._poll_room_auctions(crect)
            if crect is None:
                (tracking, last_click_rel, last_down_rel,
                 saw_lbtn_press, pressed_confirm, pressed_cancel, miss_count) = self._reset_tracking_state()
                track_sig = None
                name_sig = None
                first_miss_cur = None
                first_miss_ts = 0.0
                last_on_ok_ts = 0.0
                last_on_cc_ts = 0.0
                last_popup_rect = None
                self._stop_ev.wait(0.40)
                continue

            cl, ct, cr, cb = crect
            lbtn, lbtn_was = _key_state(_VK_LBUTTON)
            rbtn, rbtn_was = _key_state(_VK_RBUTTON)
            ret, ret_was = _key_state(_VK_RETURN)
            spc, spc_was = _key_state(_VK_SPACE)
            esc, esc_was = _key_state(_VK_ESCAPE)

            cur = _cursor_phys()
            cur_rel = (cur[0] - cl, cur[1] - ct) if cur is not None else None

            # 记录左键按下（含 0x0001 短按防漏采）
            lbtn_pressed = (lbtn and not prev_lbtn) or (lbtn_was and not prev_lbtn)
            lbtn_released = prev_lbtn and not lbtn
            rbtn_event = (rbtn and not prev_rbtn) or rbtn_was or (prev_rbtn and not rbtn)

            if tracking is not None:
                if _point_in_rect(cur_rel, tracking["ok_rect"], pad=12):
                    last_on_ok_ts = now
                if _point_in_rect(cur_rel, tracking["cc_rect"], pad=12):
                    last_on_cc_ts = now
                if lbtn_pressed:
                    saw_lbtn_press = True
                    if cur_rel is not None:
                        last_down_rel = cur_rel
                if lbtn_released and cur_rel is not None:
                    last_click_rel = cur_rel
                elif lbtn_was and not lbtn and cur_rel is not None and last_click_rel is None:
                    last_click_rel = cur_rel
                if (ret and not prev_ret) or ret_was or (spc and not prev_spc) or spc_was:
                    pressed_confirm = True
                if (esc and not prev_esc) or esc_was:
                    pressed_cancel = True
            else:
                if lbtn_released or rbtn_event:
                    extra_scan_at = now + 0.12

            prev_lbtn, prev_rbtn, prev_ret, prev_spc, prev_esc = lbtn, rbtn, ret, spc, esc

            if tracking is None:
                hot = (last_popup_rect is not None and last_emit_ts > 0 and (now - last_emit_ts) < 15.0)
                due_full = (now - last_scan_ts >= 0.45) or (extra_scan_at > 0 and now >= extra_scan_at)
                info = None
                frame = None
                sig_ok_rect = None
                if (not due_full) and hot and (now - last_fast_scan_ts >= 0.08):
                    last_fast_scan_ts = now
                    px0, py0, px1, py1 = last_popup_rect
                    pad = 48
                    rx0 = max(0, px0 - pad)
                    ry0 = max(0, py0 - pad)
                    rx1 = min(cr - cl, px1 + pad)
                    ry1 = min(cb - ct, py1 + pad)
                    if rx1 > rx0 and ry1 > ry0:
                        try:
                            roi = grab_frame_srccopy((cl + rx0, ct + ry0, cl + rx1, ct + ry1))
                            info = parse_popup_image(roi, rec, allow_downsample=False)
                        except Exception:
                            info = None
                        if info is not None:
                            frame = roi
                            sig_ok_rect = info["ok_rect"]
                            ok_r = info["ok_rect"]
                            cc_r = info["cc_rect"]
                            pp_r = info["popup_rect"]
                            info["ok_rect"] = (ok_r[0] + rx0, ok_r[1] + ry0, ok_r[2] + rx0, ok_r[3] + ry0)
                            info["cc_rect"] = (cc_r[0] + rx0, cc_r[1] + ry0, cc_r[2] + rx0, cc_r[3] + ry0)
                            info["popup_rect"] = (pp_r[0] + rx0, pp_r[1] + ry0, pp_r[2] + rx0, pp_r[3] + ry0)
                elif due_full:
                    last_scan_ts = now
                    extra_scan_at = 0.0
                    try:
                        frame = grab_frame_srccopy(crect)
                        info = parse_popup_image(frame, rec, allow_downsample=True)
                    except Exception:
                        info = None
                    if info is not None:
                        sig_ok_rect = info["ok_rect"]
                if info is not None:
                    tracking = info
                    last_popup_rect = info["popup_rect"]
                    track_sig = _roi_sig(frame, sig_ok_rect)
                    name_sig = _name_sig(frame, sig_ok_rect)
                    last_click_rel = None
                    last_down_rel = None
                    saw_lbtn_press = False
                    pressed_confirm = False
                    pressed_cancel = False
                    miss_count = 0
                    first_miss_cur = None
                    first_miss_ts = 0.0
                    popup_found_wall = time.time()
                    last_on_ok_ts = now if _point_in_rect(cur_rel, info["ok_rect"], pad=12) else 0.0
                    last_on_cc_ts = now if _point_in_rect(cur_rel, info["cc_rect"], pad=12) else 0.0
                    last_scan_ts = now
                    self._log("POPUP_FOUND", "name=%s qty=%d copper=%d ok=%s" % (
                        info["name"], info["qty"], info["copper"], info["ok_rect"]))
                    self.status_changed.emit("监控到购买弹窗：%s" % info["name"])
                    continue
                self._stop_ev.wait(0.025)
            else:
                # 追踪态：每 50ms 只跑轻量双按钮定位（~1-2ms），避免漏掉连续快速购买的关闭间隙
                if now - last_scan_ts >= 0.05:
                    last_scan_ts = now
                    px0, py0, px1, py1 = tracking["popup_rect"]
                    pad = 24
                    rx0 = max(0, px0 - pad)
                    ry0 = max(0, py0 - pad)
                    rx1 = min(cr - cl, px1 + pad)
                    ry1 = min(cb - ct, py1 + pad)
                    found = None
                    roi = None
                    try:
                        roi = grab_frame_srccopy((cl + rx0, ct + ry0, cl + rx1, ct + ry1))
                        found = find_buy_buttons(roi, step=1)
                    except Exception:
                        found = None
                    if found is not None:
                        miss_count = 0
                        first_miss_cur = None
                        ok_r, cc_r, pp_r = found
                        tracking["ok_rect"] = (ok_r[0] + rx0, ok_r[1] + ry0, ok_r[2] + rx0, ok_r[3] + ry0)
                        tracking["cc_rect"] = (cc_r[0] + rx0, cc_r[1] + ry0, cc_r[2] + rx0, cc_r[3] + ry0)
                        tracking["popup_rect"] = (
                            _auction_popup_rect_from_ok(tracking["ok_rect"], cr - cl, cb - ct)
                            if tracking.get("popup_kind") == "auction"
                            else (pp_r[0] + rx0, pp_r[1] + ry0, pp_r[2] + rx0, pp_r[3] + ry0)
                        )
                        last_popup_rect = tracking["popup_rect"]
                        if tracking.get("popup_kind") == "auction":
                            continue
                        # 仅当物品名区域像素变化或首帧名字可疑时，重跑 name OCR（防鼠标浮窗遮挡 & 支持无缝换品结算）
                        switched_item = False
                        new_name_sig = _name_sig(roi, ok_r)
                        if (_roi_sig_changed(name_sig, new_name_sig, thresh=3.0)
                                or _is_suspect_item_name(tracking.get("name"), tracking.get("name_conf", 0.0))):
                            name_sig = new_name_sig
                            try:
                                name_roi = _crop_rel(roi, ok_r, ROI_NAME)
                                if name_roi is not None:
                                    nt, nc = rec._rec_one(name_roi)
                                    cand = _clean_item_name(nt)
                                    old_n = tracking.get("name", "")
                                    old_cf = float(tracking.get("name_conf", 0.0))
                                    if _is_distinct_item_switch(old_n, old_cf, cand, nc):
                                        # 连续购买未抓到弹窗消失帧：先结算上一笔，再原地切换为新物品
                                        ref_ts = now
                                        recent_cancel_hover = (
                                            (last_on_cc_ts > 0)
                                            and ((ref_ts - last_on_cc_ts) <= 0.45)
                                            and (last_on_cc_ts >= last_on_ok_ts)
                                        )
                                        prev_ok = is_purchase_confirmed(
                                            last_click_rel,
                                            tracking["ok_rect"],
                                            tracking["cc_rect"],
                                            pressed_confirm=pressed_confirm,
                                            pressed_cancel=pressed_cancel,
                                            pad=10,
                                            last_down_pos=last_down_rel,
                                            cursor_on_close=cur_rel,
                                            saw_lbtn_press=saw_lbtn_press,
                                            recent_cancel_hover=recent_cancel_hover,
                                        )
                                        if prev_ok and tracking["copper"] > 0 and old_n:
                                            if not self._is_dup(old_n, tracking["qty"], tracking["copper"], now):
                                                active = self._active_role
                                                if active is None:
                                                    active = self._refresh_active_role(window_title=fg_title, fg_pid=fg_pid, force=True)
                                                out_prev = dict(tracking)
                                                out_prev["ts"] = time.time()
                                                if active:
                                                    out_prev["role"] = dict(active)
                                                out_prev["chat_verified"] = False
                                                out_prev["win_rect"] = tuple(crect)
                                                last_emit_ts = time.monotonic()
                                                self._log("SWITCH_EMIT", "name=%s copper=%d role=%s" % (
                                                    out_prev["name"], out_prev["copper"], (active or {}).get("name", "")))
                                                self.purchase_detected.emit(out_prev)
                                        else:
                                            self._log("SWITCH_CANCEL", "name=%s copper=%d" % (old_n, tracking["copper"]))
                                        # 切换为新物品并重读数量与花费
                                        tracking["name"] = cand
                                        tracking["name_conf"] = float(nc)
                                        scale = (ok_r[2] - ok_r[0]) / BASE_BTN_W
                                        rois = crop_popup_rois(roi, ok_r)
                                        if rois["qty"] is not None:
                                            qt, _qc = rec._rec_one(rois["qty"])
                                            tracking["qty"] = _parse_qty(qt)
                                        else:
                                            tracking["qty"] = 1
                                        if rois["cost1"] is not None:
                                            copper, units, _cc = parse_cost_line(rois["cost1"], rec, scale=scale)
                                            tracking["copper"] = int(copper)
                                            tracking["units"] = units
                                        else:
                                            tracking["copper"] = 0
                                            tracking["units"] = {}
                                        track_sig = _roi_sig(roi, ok_r)
                                        last_click_rel = None
                                        last_down_rel = None
                                        saw_lbtn_press = False
                                        pressed_confirm = False
                                        pressed_cancel = False
                                        first_miss_cur = None
                                        first_miss_ts = 0.0
                                        popup_found_wall = time.time()
                                        last_on_ok_ts = now if _point_in_rect(cur_rel, tracking["ok_rect"], pad=12) else 0.0
                                        last_on_cc_ts = now if _point_in_rect(cur_rel, tracking["cc_rect"], pad=12) else 0.0
                                        switched_item = True
                                        self._log("POPUP_SWITCH", "%s -> %s qty=%d copper=%d (conf=%.3f)" % (
                                            old_n, cand, tracking["qty"], tracking["copper"], float(nc)))
                                        self.status_changed.emit("监控到购买弹窗：%s" % cand)
                                    elif _should_replace_name(old_n, old_cf, cand, nc):
                                        tracking["name"] = cand
                                        tracking["name_conf"] = float(nc)
                                        if cand != old_n:
                                            self._log("NAME_FIX", "%s -> %s (conf=%.3f)" % (old_n, cand, float(nc)))
                                            self.status_changed.emit("监控到购买弹窗：%s" % cand)
                            except Exception:
                                pass
                        if switched_item:
                            continue
                        # 仅当数量/花费像素明显变化时才增量重跑 qty + cost1 OCR
                        new_sig = _roi_sig(roi, ok_r)
                        if _roi_sig_changed(track_sig, new_sig, thresh=3.0):
                            track_sig = new_sig
                            try:
                                scale = (ok_r[2] - ok_r[0]) / BASE_BTN_W
                                rois = crop_popup_rois(roi, ok_r)
                                if rois["qty"] is not None:
                                    qt, _qc = rec._rec_one(rois["qty"])
                                    tracking["qty"] = _parse_qty(qt)
                                if rois["cost1"] is not None:
                                    copper, units, _cc = parse_cost_line(rois["cost1"], rec, scale=scale)
                                    if copper > 0 or not units:
                                        tracking["copper"] = int(copper)
                                        tracking["units"] = units
                            except Exception:
                                pass
                    else:
                        miss_count += 1
                        if miss_count == 1:
                            first_miss_cur = cur_rel
                            first_miss_ts = now
                        close_cur = first_miss_cur if first_miss_cur is not None else cur_rel
                        cur_on_btn = (
                            _point_in_rect(close_cur, tracking["ok_rect"], pad=10)
                            or _point_in_rect(close_cur, tracking["cc_rect"], pad=10)
                        )
                        has_action = (
                            last_click_rel is not None
                            or last_down_rel is not None
                            or saw_lbtn_press
                            or pressed_confirm
                            or pressed_cancel
                            or cur_on_btn
                        )
                        if miss_count >= 2 or has_action:
                            # 弹窗消失 → 结算是否确定购买
                            ref_ts = first_miss_ts if first_miss_ts > 0 else now
                            recent_cancel_hover = (
                                (last_on_cc_ts > 0)
                                and ((ref_ts - last_on_cc_ts) <= 0.45)
                                and (last_on_cc_ts >= last_on_ok_ts)
                            )
                            cc_age_ms = int((ref_ts - last_on_cc_ts) * 1000) if last_on_cc_ts > 0 else -1
                            ok_age_ms = int((ref_ts - last_on_ok_ts) * 1000) if last_on_ok_ts > 0 else -1
                            rescue_why = ""
                            confirmed = is_purchase_confirmed(
                                last_click_rel,
                                tracking["ok_rect"],
                                tracking["cc_rect"],
                                pressed_confirm=pressed_confirm,
                                pressed_cancel=pressed_cancel,
                                pad=10,
                                last_down_pos=last_down_rel,
                                cursor_on_close=close_cur,
                                saw_lbtn_press=saw_lbtn_press,
                                recent_cancel_hover=recent_cancel_hover,
                            )
                            if (not confirmed and not pressed_cancel
                                    and tracking["copper"] > 0 and tracking["name"]):
                                if check_chat_item_hint(
                                    tracking["name"], self._client_root,
                                    window_sec=4.0, min_ts=popup_found_wall - 1.0,
                                ):
                                    rescue_why = "chat_item"
                                    confirmed = True
                                    self._log("RESCUE", "name=%s copper=%d why=%s cur=%s" % (
                                        tracking["name"], tracking["copper"], rescue_why, close_cur))
                            self._log("POPUP_GONE", "name=%s copper=%d confirmed=%s click=%s down=%s cur=%s press=%s ret=%s esc=%s cc_age=%d ok_age=%d" % (
                                tracking["name"], tracking["copper"], confirmed,
                                last_click_rel, last_down_rel, close_cur,
                                saw_lbtn_press, pressed_confirm, pressed_cancel,
                                cc_age_ms, ok_age_ms))
                            if confirmed and tracking["copper"] > 0 and tracking["name"]:
                                wall_ts = time.time()
                                if not self._is_dup(tracking["name"], tracking["qty"], tracking["copper"], now):
                                    active = self._active_role
                                    if active is None:
                                        active = self._refresh_active_role(window_title=fg_title, fg_pid=fg_pid, force=True)
                                    out = dict(tracking)
                                    out["ts"] = wall_ts
                                    if active:
                                        out["role"] = dict(active)
                                    out["chat_verified"] = (rescue_why == "chat_item")
                                    out["win_rect"] = tuple(crect)
                                    last_emit_ts = time.monotonic()
                                    self._log("EMIT", "name=%s copper=%d role=%s" % (
                                        out["name"], out["copper"], (active or {}).get("name", "")))
                                    self.purchase_detected.emit(out)
                            else:
                                self.status_changed.emit(self._idle_status_text())
                            (tracking, last_click_rel, last_down_rel,
                             saw_lbtn_press, pressed_confirm, pressed_cancel, miss_count) = self._reset_tracking_state()
                            track_sig = None
                            name_sig = None
                            first_miss_cur = None
                            first_miss_ts = 0.0
                            last_on_ok_ts = 0.0
                            last_on_cc_ts = 0.0
                            popup_found_wall = 0.0
                            last_scan_ts = 0.0
                            last_fast_scan_ts = 0.0
                            extra_scan_at = time.monotonic() + 0.08
                            continue
                self._stop_ev.wait(0.025)
