# -*- coding: utf-8 -*-
"""宠物秘鉴实时 OCR 识别（应用内集成版）。

流程：游戏内「宠物秘鉴」筛选为「已获得」→ 宠物大全页点「秘鉴识别」→
全屏半透明遮罩拖拽框选宠物卡片列表区域 → 置顶小浮窗实时显示识别数量 →
边滚动游戏列表边识别 → 右键浮窗/点「完成」结束 → 识别到的宠物自动写入
当前角色的手动拥有记录（pet_owned.json），宠物大全页即时刷新。

实现要点
- 图像处理只用 numpy + Qt(QImage)，不依赖 OpenCV；OCR 用 PP-OCRv6 ONNX 模型
  （onnxruntime CPU，模型随包内置在 pet_ocr_model/）。
- 卡片检测：半分辨率取暗色图标框（固定像素 34~320px，不随分辨率缩放），
  numpy 闭运算 + 游程连通域，结果与离线脚本的 cv2 版本一致。
- 名字识别：裁图标下方名字区域 → PP-OCRv6 → 与 pet_tool 宠物库模糊匹配；
  多个候选相似度接近时用截图图标与内置图标的灰度相关性消歧。
- 只统计「已拥有」卡片：亮度比 = 截图图标平均亮度 / 内置原图平均亮度
  （已拥有 ≈0.9~1.0，未拥有 ≈0.5~0.63，阈值 0.76 / 0.70）。
- 抓屏：Win32 GDI BitBlt 直取框选区域（约 15ms/帧），默认 0.12s 采一帧。
"""

import ctypes
import datetime
import difflib
import functools
import hashlib
import json
import os
import pathlib
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from PySide6.QtCore import QPoint, QRect, QRectF, QThread, QTimer, Qt
from PySide6.QtGui import (QColor, QCursor, QFont, QImage, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QApplication, QWidget

import pet_tool


# ---------------------------------------------------------------------------
# 常量 / 资源定位
# ---------------------------------------------------------------------------
OWNED_RATIO = 0.64       # 亮度比 ≥ 判已拥有（配合饱和度防误杀深色已拥有宠）
UNOWNED_RATIO = 0.60     # 亮度比 ≤ 直接判未拥有
UNOWNED_CF_RATIO = 0.55  # 亮度偏低且色彩度比 ≤ 判未拥有（灰化图标）
NAME_MATCH_MIN = 0.45    # OCR 名字与宠物库名字的最低相似度
MIN_OCR_CONF = 0.55      # OCR 文本行最低置信度
SCROLL_DIFF_MAX = 18.0   # 帧差超过此值视为快速滚动模糊帧，跳过
ICON_CORR_FUZZY_MIN = 0.22  # 模糊匹配时图标彩色相关性最低门槛
ICON_CORR_SHORT_MIN = 0.35  # 2 字短名模糊匹配时图标相关性门槛
ICON_CORR_STRONG = 0.42     # 图标强确认门槛（可单帧直接入库）

MODEL_REL = ("pet_ocr_model", "PP-OCRv6_rec_small.onnx")

_REF_VEC_CACHE = {}
_REF_BGR_CACHE = {}


def res_root():
    """资源根目录：打包版优先 _MEIPASS，源码运行取本文件目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = pathlib.Path(meipass)
        if (p / MODEL_REL[0]).is_dir():
            return p
    return pathlib.Path(__file__).resolve().parent


def find_model(explicit=None):
    cands = []
    if explicit:
        cands.append(pathlib.Path(explicit))
    env = os.environ.get("PET_OCR_MODEL")
    if env:
        cands.append(pathlib.Path(env))
    cands.append(res_root() / MODEL_REL[0] / MODEL_REL[1])
    appdata = os.environ.get("APPDATA") or ""
    if appdata:
        cands.append(pathlib.Path(appdata) / "JX3KeyMover" / "pet_ocr_pack" / MODEL_REL[0] / MODEL_REL[1])
    for p in cands:
        if p.is_file():
            return p
    raise FileNotFoundError(
        "找不到 PP-OCRv6_rec_small.onnx（应随包内置在 pet_ocr_model/）")


# ---------------------------------------------------------------------------
# 图像工具：numpy <-> QImage（不依赖 cv2 / PIL）
# ---------------------------------------------------------------------------
def bgr_to_qimage(bgr):
    h, w = bgr.shape[:2]
    rgb = np.ascontiguousarray(bgr[:, :, ::-1])
    return QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()


def qimage_to_bgr(qimg):
    if qimg is None or qimg.isNull():
        return None
    q = qimg.convertToFormat(QImage.Format_RGB888)
    w, h = q.width(), q.height()
    bpl = q.bytesPerLine()
    raw = np.frombuffer(q.constBits(), dtype=np.uint8)
    if raw.size < bpl * h:
        return None
    rgb = raw[:bpl * h].reshape(h, bpl)[:, :w * 3].reshape(h, w, 3)
    return np.ascontiguousarray(rgb[:, :, ::-1])


def imread_bgr(path):
    """读图（中文路径安全，走 Qt）。失败返回 None。"""
    if not path:
        return None
    try:
        q = QImage(str(path))
        if q.isNull():
            return None
        return qimage_to_bgr(q)
    except Exception:
        return None


def resize_bgr(bgr, w, h, smooth=True):
    if bgr is None or bgr.size == 0:
        return None
    w = max(1, int(w))
    h = max(1, int(h))
    q = bgr_to_qimage(bgr)
    mode = Qt.SmoothTransformation if smooth else Qt.FastTransformation
    q2 = q.scaled(w, h, Qt.IgnoreAspectRatio, mode)
    return qimage_to_bgr(q2)


def save_jpeg(path, bgr, max_width=0):
    """保存 jpg（中文路径安全）；max_width>0 时等比缩小。"""
    try:
        im = bgr
        if max_width and im.shape[1] > max_width:
            sc = max_width / float(im.shape[1])
            im = resize_bgr(im, int(max_width), max(1, int(round(im.shape[0] * sc))))
        q = bgr_to_qimage(im)
        pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
        return bool(q.save(str(path), "JPG", 88))
    except Exception:
        return False


def write_json_atomic(path, obj):
    p = pathlib.Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 卡片检测（numpy：半分辨率暗色框 → 闭运算 → 游程连通域）
# ---------------------------------------------------------------------------
def _dilate_low(a, r):
    if r <= 0:
        return a
    h, w = a.shape
    p = np.pad(a, ((r, r), (0, 0)), constant_values=False)
    out = np.zeros_like(a)
    for d in range(2 * r + 1):
        out |= p[d:d + h, :]
    p2 = np.pad(out, ((0, 0), (r, r)), constant_values=False)
    out2 = np.zeros_like(out)
    for d in range(2 * r + 1):
        out2 |= p2[:, d:d + w]
    return out2


def _erode_low(a, r):
    if r <= 0:
        return a
    h, w = a.shape
    p = np.pad(a, ((r, r), (0, 0)), constant_values=True)
    out = np.ones_like(a)
    for d in range(2 * r + 1):
        out &= p[d:d + h, :]
    p2 = np.pad(out, ((0, 0), (r, r)), constant_values=True)
    out2 = np.ones_like(out)
    for d in range(2 * r + 1):
        out2 &= p2[:, d:d + w]
    return out2


def _close_low(a, r):
    return _erode_low(_dilate_low(a, r), r)


def _row_runs(row):
    r = row.astype(np.int8)
    d = np.diff(np.concatenate(([0], r, [0])))
    return np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()


def _ccl_runs(mask):
    """二值图游程连通域，返回 [(x, y, w, h), ...]（低分辨率坐标）。"""
    h, w = mask.shape
    parent = []

    def find(a):
        r = a
        while parent[r] != r:
            r = parent[r]
        while parent[a] != r:
            parent[a], a = r, parent[a]
        return r

    prev_s = []
    prev_e = []
    prev_l = []
    rec = []
    for y in range(h):
        ss, ee = _row_runs(mask[y])
        cur_s = []
        cur_e = []
        cur_l = []
        j = 0
        npv = len(prev_s)
        for s, e in zip(ss, ee):
            lab = len(parent)
            parent.append(lab)
            while j < npv and prev_e[j] <= s:
                j += 1
            k = j
            while k < npv and prev_s[k] < e:
                a = lab
                while parent[a] != a:
                    parent[a] = parent[parent[a]]
                    a = parent[a]
                b = prev_l[k]
                while parent[b] != b:
                    parent[b] = parent[parent[b]]
                    b = parent[b]
                if a != b:
                    parent[b] = a
                k += 1
            cur_s.append(s)
            cur_e.append(e)
            cur_l.append(lab)
            rec.append((y, s, e, lab))
        prev_s, prev_e, prev_l = cur_s, cur_e, cur_l
    boxes = {}
    for y, s, e, lab in rec:
        a = lab
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        b = boxes.get(a)
        if b is None:
            boxes[a] = [s, y, e, y + 1]
        else:
            if s < b[0]:
                b[0] = s
            if e > b[2]:
                b[2] = e
            if y + 1 > b[3]:
                b[3] = y + 1
    return [(x0, y0, x1 - x0, y1 - y0) for x0, y0, x1, y1 in boxes.values()]


def detect_cards(img):
    """检测宠物图标框，返回按行、列排序的 [(x, y, w, h), ...]。

    剑网3 游戏界面是固定像素尺寸：宠物卡片图标框约 73px 见方，与屏幕分辨率无关。
    只在半分辨率取暗色像素（V<95）做两次闭运算再求连通域，兼顾速度与鲁棒性。
    """
    if img is None or img.size == 0:
        return []
    H, W = img.shape[:2]
    f = 2
    sub = img[::f, ::f]
    if sub.size == 0:
        return []
    dark = sub.max(axis=2) < 95
    raw = []
    for r in (1, 3):
        m = _close_low(dark, r)
        for x, y, w, h in _ccl_runs(m):
            x *= f
            y *= f
            w = min(w * f, W - x)
            h = min(h * f, H - y)
            if w < 34 or h < 34 or w > 320 or h > 320:
                continue
            if not (0.72 <= w / float(h) <= 1.38):
                continue
            raw.append((x, y, w, h))
    # 去掉高度重叠的重复框（保留面积大的）
    raw.sort(key=lambda b: -(b[2] * b[3]))
    kept = []
    for b in raw:
        dup = False
        for k2 in kept:
            ix = max(0, min(b[0] + b[2], k2[0] + k2[2]) - max(b[0], k2[0]))
            iy = max(0, min(b[1] + b[3], k2[1] + k2[3]) - max(b[1], k2[1]))
            if ix * iy > 0.5 * min(b[2] * b[3], k2[2] * k2[3]):
                dup = True
                break
        if not dup:
            kept.append(b)
    # 网格尺寸中位数过滤：去掉亮色碎框与上下边缘被裁切的半行卡片
    if len(kept) >= 3:
        med_w = float(np.median([b[2] for b in kept]))
        med_h = float(np.median([b[3] for b in kept]))
        kept = [b for b in kept
                if 0.72 * med_w <= b[2] <= 1.35 * med_w
                and 0.72 * med_h <= b[3] <= 1.35 * med_h]
    kept = [b for b in kept
            if b[1] > 1 and (b[1] + b[3] + int(b[3] * 0.32)) <= H]
    # 行聚类（中心 y 接近算同一行），行内按 x 排序
    kept.sort(key=lambda b: b[1] + b[3] / 2.0)
    rows = []
    for b in kept:
        cy = b[1] + b[3] / 2.0
        if rows and abs(cy - rows[-1]["cy"]) <= 0.45 * max(b[3], rows[-1]["h"]):
            rows[-1]["items"].append(b)
            n = len(rows[-1]["items"])
            rows[-1]["cy"] = (rows[-1]["cy"] * (n - 1) + cy) / n
            rows[-1]["h"] = max(rows[-1]["h"], b[3])
        else:
            rows.append({"cy": cy, "h": b[3], "items": [b]})
    out = []
    for r in rows:
        r["items"].sort(key=lambda b: b[0])
        out.extend(r["items"])
    return out


def find_next_row_top(boxes, box):
    """找到当前卡片正下方最近一行图标的顶部 y（忽略文字/小图标等碎框）。"""
    x, y, w, h = box
    next_top = None
    for b2 in boxes:
        if b2 == box:
            continue
        if b2[2] < w * 0.6 or b2[3] < h * 0.6:
            continue
        if b2[1] > y + h * 0.6 and b2[0] < x + w and b2[0] + b2[2] > x:
            next_top = b2[1] if next_top is None else min(next_top, b2[1])
    return next_top


def label_crop(img, box, next_row_top=None):
    """截取图标下方名字区域。"""
    x, y, w, h = box
    H, W = img.shape[:2]
    top = y + h + max(1, int(round(h * 0.03)))
    bottom = top + int(round(h * 0.66))
    if next_row_top is not None:
        bottom = min(bottom, next_row_top - max(1, int(round(h * 0.05))))
    bottom = min(bottom, H)
    if bottom - top < max(12, int(h * 0.28)):
        return None
    left = max(0, x - int(round(w * 0.18)))
    right = min(W, x + w + int(round(w * 0.18)))
    return img[top:bottom, left:right]


def label_ok(lab):
    """名字标签是否是「宠物秘鉴」浅色底（米色底 V≈220），挡掉世界场景/技能栏暗块。"""
    if lab is None or lab.size == 0:
        return False
    return float(np.median(lab.max(axis=2))) >= 160


def _icon_stats(bgr):
    v_ch = bgr.max(axis=2)
    sel = v_ch > 50
    if not sel.any():
        return 0.0, 0.0
    v = float(v_ch[sel].mean())
    b = bgr[:, :, 0].astype(np.float32)
    g = bgr[:, :, 1].astype(np.float32)
    r = bgr[:, :, 2].astype(np.float32)
    cf = float(np.std(r - g) + np.std(0.5 * (r + g) - b))
    return v, cf


def _norm_vec(bgr32):
    """32×32 彩色 RGB 归一化特征向量（保留已拥有图标的色彩信息，区分同模换色宠）。"""
    f = bgr32.astype(np.float32).ravel()
    f = f - f.mean()
    s = float(f.std())
    return f / s if s > 1e-6 else f


def _vec_corr(a, b):
    if a is None or b is None or a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b) / len(a))


def icon_vec(img, box):
    x, y, w, h = box
    inset = max(2, int(round(w * 0.135)))
    crop = img[y + inset:y + h - inset, x + inset:x + w - inset]
    if crop.size == 0:
        return None
    small = resize_bgr(crop, 32, 32, smooth=True)
    return _norm_vec(small) if small is not None else None


def _ref_bgr(icon_path):
    key = str(icon_path)
    if key in _REF_BGR_CACHE:
        return _REF_BGR_CACHE[key]
    img = imread_bgr(icon_path) if icon_path else None
    if len(_REF_BGR_CACHE) > 80:
        _REF_BGR_CACHE.clear()
    _REF_BGR_CACHE[key] = img
    return img


def _ref_vec(icon_path):
    key = str(icon_path)
    if key in _REF_VEC_CACHE:
        return _REF_VEC_CACHE[key]
    ref = _ref_bgr(icon_path)
    if ref is None:
        return None
    small = resize_bgr(ref, 32, 32, smooth=True)
    vec = _norm_vec(small) if small is not None else None
    if len(_REF_VEC_CACHE) > 300:
        _REF_VEC_CACHE.clear()
    _REF_VEC_CACHE[key] = vec
    return vec


_REF48_CACHE = {}


def _ref48(ref_bgr):
    """内置图标原图缩到 48×48 的缓存（同一张原图每帧只缩一次）。"""
    k = id(ref_bgr)
    hit = _REF48_CACHE.get(k)
    if hit is not None and hit[0] is ref_bgr:
        return hit[1]
    r = resize_bgr(ref_bgr, 48, 48, smooth=True)
    if len(_REF48_CACHE) > 600:
        _REF48_CACHE.clear()
    _REF48_CACHE[k] = (ref_bgr, r)
    return r


def judge_owned(img, box, ref_bgr):
    """对比截图图标与内置原图亮度+饱和度，返回 (状态, v_ratio, cf_ratio)。

    用户已在游戏内筛选「已获得」，此处作为防呆过滤：只挡掉明显灰化/极暗的未拥有图标，
    避免深色系已拥有宠物因亮度略低被误丢。
    """
    x, y, w, h = box
    inset = max(2, int(round(w * 0.135)))
    crop = img[y + inset:y + h - inset, x + inset:x + w - inset]
    if crop.size == 0:
        return "unknown", 0.0, 0.0
    if ref_bgr is None:
        return "owned", 1.0, 1.0
    shot = resize_bgr(crop, 48, 48, smooth=True)
    ref = _ref48(ref_bgr)
    if shot is None or ref is None:
        return "unknown", 0.0, 0.0
    sv, sc = _icon_stats(shot)
    rv, rc = _icon_stats(ref)
    v_ratio = sv / rv if rv > 1 else 0.0
    cf_ratio = sc / rc if rc > 1 else 1.0
    if v_ratio <= UNOWNED_RATIO or (v_ratio <= 0.68 and cf_ratio <= UNOWNED_CF_RATIO):
        return "unowned", v_ratio, cf_ratio
    if v_ratio >= OWNED_RATIO or cf_ratio >= 0.60:
        return "owned", v_ratio, cf_ratio
    return "unknown", v_ratio, cf_ratio


# ---------------------------------------------------------------------------
# OCR 模型 & 宠物库匹配
# ---------------------------------------------------------------------------
class OcrRec:
    """PP-OCRv6 文本行识别（onnxruntime CPU，字表内嵌在模型 metadata）。"""

    def __init__(self, model_path):
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            so.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
        except Exception:
            pass
        self.sess = ort.InferenceSession(
            str(model_path), so, providers=["CPUExecutionProvider"])
        self.chars = self.sess.get_modelmeta().custom_metadata_map["character"].splitlines()
        self.input_name = self.sess.get_inputs()[0].name

    @staticmethod
    def _prep_text_lines(bgr):
        """对名字标签做暗字紧裁切、轻量对比度增强，并在两行折行时切分为两行。"""
        h, w = bgr.shape[:2]
        if h < 4 or w < 4:
            return [bgr]
        f = bgr.astype(np.float32)
        gray = 0.114 * f[:, :, 0] + 0.587 * f[:, :, 1] + 0.299 * f[:, :, 2]
        bg = float(np.percentile(gray, 85))
        ink = gray < (bg - 28.0)
        if int(ink.sum()) < 6:
            return [bgr]
        ys = np.flatnonzero(ink.any(axis=1))
        xs = np.flatnonzero(ink.any(axis=0))
        if ys.size == 0 or xs.size == 0:
            return [bgr]
        y0, y1 = int(ys[0]), int(ys[-1]) + 1
        x0, x1 = int(xs[0]), int(xs[-1]) + 1
        pad_y, pad_x = 3, 4

        def _enhance(sub):
            lo = float(np.percentile(sub, 5))
            hi = float(np.percentile(sub, 95))
            if hi - lo >= 30.0:
                out = np.clip((sub.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255)
                return out.astype(np.uint8)
            return sub

        # 检测是否为两行折行长宠物名（紧裁切高度 ≥ 24 且中部存在明显空白行）
        tight_h = y1 - y0
        if tight_h >= 24:
            row_cnt = ink[y0:y1, x0:x1].sum(axis=1)
            mid_a = int(tight_h * 0.30)
            mid_b = int(tight_h * 0.70)
            gaps = np.flatnonzero(row_cnt[mid_a:mid_b] <= 1)
            if gaps.size >= 1:
                split_y = y0 + mid_a + int(gaps[len(gaps) // 2])
                top_ink = ink[y0:split_y, x0:x1]
                bot_ink = ink[split_y:y1, x0:x1]
                if int(top_ink.sum()) >= 6 and int(bot_ink.sum()) >= 6:
                    lines = []
                    for ya, yb in ((y0, split_y), (split_y, y1)):
                        sub_ink = ink[ya:yb, :]
                        sy = np.flatnonzero(sub_ink.any(axis=1))
                        sx = np.flatnonzero(sub_ink.any(axis=0))
                        if sy.size == 0 or sx.size == 0:
                            continue
                        ly0 = max(0, ya + int(sy[0]) - pad_y)
                        ly1 = min(h, ya + int(sy[-1]) + 1 + pad_y)
                        lx0 = max(0, int(sx[0]) - pad_x)
                        lx1 = min(w, int(sx[-1]) + 1 + pad_x)
                        lines.append(_enhance(bgr[ly0:ly1, lx0:lx1]))
                    if lines:
                        return lines

        cy0 = max(0, y0 - pad_y)
        cy1 = min(h, y1 + pad_y)
        cx0 = max(0, x0 - pad_x)
        cx1 = min(w, x1 + pad_x)
        return [_enhance(bgr[cy0:cy1, cx0:cx1])]

    def _rec_one(self, bgr):
        h, w = bgr.shape[:2]
        if h < 2 or w < 2:
            return "", 0.0
        tw = max(8, min(640, int(round(w * 48.0 / h))))
        small = resize_bgr(bgr, tw, 48, smooth=True)
        if small is None:
            return "", 0.0
        x = small.astype(np.float32) / 255.0
        x = (x - 0.5) / 0.5
        x = np.transpose(x, (2, 0, 1))[None, ...]
        out = self.sess.run(None, {self.input_name: x})[0][0]  # (T, C)
        idx = out.argmax(axis=1)
        prob = out.max(axis=1)
        chars, probs = [], []
        prev = -1
        for ci, p in zip(idx, prob):
            if ci != prev and ci != 0:
                chars.append(self.chars[ci - 1] if ci - 1 < len(self.chars) else "")
                probs.append(float(p))
            prev = ci
        return "".join(chars), (float(np.mean(probs)) if probs else 0.0)

    def recognize(self, bgr):
        """识别名字标签（自动紧裁切、对比度增强、兼容两行折行），返回 (文本, 平均置信度)。"""
        if bgr is None or bgr.size == 0:
            return "", 0.0
        lines = self._prep_text_lines(bgr)
        if len(lines) == 1:
            return self._rec_one(lines[0])
        texts, confs = [], []
        for ln in lines:
            t, c = self._rec_one(ln)
            if t:
                texts.append(t)
                confs.append(c)
        if not texts:
            return "", 0.0
        return "".join(texts), float(np.mean(confs))


class PetDB:
    """内置宠物库（来自 pet_tool.load_data）与模糊匹配。"""

    def __init__(self):
        raw = pet_tool.load_data() or {}
        self.pets = list(raw.get("pets") or [])
        self.by_name = {}
        self.by_name_all = {}
        self._icon_paths = {}
        for p in self.pets:
            n = str(p.get("name") or "").strip()
            if not n:
                continue
            self.by_name_all.setdefault(n, []).append(p)
            self.by_name.setdefault(n, p)
        self.names = list(self.by_name.keys())

    def icon_path(self, name):
        if name in self._icon_paths:
            return self._icon_paths[name]
        p = self.by_name.get(name)
        path = ""
        if p and p.get("icon"):
            try:
                path = pet_tool.pet_icon_path(p.get("icon")) or ""
            except Exception:
                path = ""
        self._icon_paths[name] = path or None
        return self._icon_paths[name]

    def match_with_corr(self, text, shot_vec=None, ocr_conf=1.0):
        """把 OCR 文本对齐到宠物库名字并做彩色图标强校验，返回 (库中名字, 相似度, 图标相关性)。"""
        t = re.sub(r"[\s·.,，。:：;；!！?？'\"“”‘’\[\]【】()（）]", "", text or "")
        if not t:
            return "", 0.0, 0.0
        if t in self.by_name:
            ip = self.icon_path(t)
            rv = _ref_vec(ip) if (shot_vec is not None and ip) else None
            corr = _vec_corr(shot_vec, rv) if rv is not None else 1.0
            # 精确命中但 OCR 置信度不高且图标完全不相关时，降级走候选消歧防误配
            if rv is None or corr >= 0.10 or ocr_conf >= 0.85:
                return t, 1.0, corr
        if len(t) == 1:
            # 单字不做模糊匹配（否则「一」会误配「一甲」）；库里单字宠只有 鸷/猹
            return "", 0.0, 0.0
        scored = []
        for n in self.names:
            if abs(len(n) - len(t)) > max(3, len(t)):
                continue
            r = difflib.SequenceMatcher(None, t, n).ratio()
            if r >= NAME_MATCH_MIN:
                scored.append((r, n))
        if not scored:
            return "", 0.0, 0.0
        scored.sort(reverse=True)
        best_r = scored[0][0]
        short = [(r, n) for r, n in scored[:10] if r >= max(NAME_MATCH_MIN, best_r - 0.25)]
        if shot_vec is not None:
            best = None
            for r, n in short:
                ip = self.icon_path(n)
                rv = _ref_vec(ip) if ip else None
                corr = _vec_corr(shot_vec, rv) if rv is not None else None
                is_short = (len(t) <= 2 or len(n) <= 2)
                if corr is not None:
                    # 模糊匹配必须过图标相关性底线，2 字短名更严
                    min_c = ICON_CORR_SHORT_MIN if (is_short and r < 0.80) else ICON_CORR_FUZZY_MIN
                    if corr < min_c:
                        continue
                    total = r + 0.50 * max(0.0, corr)
                else:
                    if is_short and r < 0.75:
                        continue
                    total = r
                if best is None or total > best[0]:
                    best = (total, r, n, (corr if corr is not None else 0.0))
            if best is None:
                return "", 0.0, 0.0
            return best[2], best[1], best[3]
        if (len(t) <= 2 or len(scored[0][1]) <= 2) and best_r < 0.75:
            return "", 0.0, 0.0
        return scored[0][1], best_r, 0.0

    def match(self, text, shot_vec=None, ocr_conf=1.0):
        """把 OCR 文本对齐到宠物库名字，返回 (库中名字, 相似度)。"""
        name, score, _corr = self.match_with_corr(text, shot_vec=shot_vec, ocr_conf=ocr_conf)
        return name, score

    def canonical_pet(self, name):
        """同名多条（宠物库历史重复条目）时选一条代表条目。

        优先 only_have=0（正常显示条目）→ 积分高 → id 小。
        """
        ps = self.by_name_all.get(name) or []
        if not ps:
            return None
        return sorted(ps, key=lambda p: (
            0 if int(p.get("only_have") or 0) == 0 else 1,
            -(int(p.get("score") or 0)),
            int(p.get("id") or 0),
        ))[0]


# ---------------------------------------------------------------------------
# 抓屏：Win32 GDI BitBlt 直取区域（约 15ms/帧）
# ---------------------------------------------------------------------------
class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32), ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", ctypes.c_uint32 * 3)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


_GDI = {}


def _gdi_api():
    if _GDI:
        return _GDI
    u = ctypes.windll.user32
    g = ctypes.windll.gdi32
    u.GetDC.restype = ctypes.c_void_p
    u.GetDC.argtypes = [ctypes.c_void_p]
    u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.CreateCompatibleDC.restype = ctypes.c_void_p
    g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    g.CreateCompatibleBitmap.restype = ctypes.c_void_p
    g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    g.SelectObject.restype = ctypes.c_void_p
    g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    g.BitBlt.restype = ctypes.c_int
    g.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                         ctypes.c_uint32]
    g.GetDIBits.restype = ctypes.c_int
    g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
    g.DeleteObject.argtypes = [ctypes.c_void_p]
    g.DeleteDC.argtypes = [ctypes.c_void_p]
    _GDI.update(u=u, g=g)
    return _GDI


def grab_frame_gdi(bbox):
    """GDI BitBlt 直抓屏幕区域，返回 BGR ndarray。"""
    l, t, r, b = [int(v) for v in bbox]
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        raise ValueError(f"invalid bbox: {bbox!r}")
    api = _gdi_api()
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
        if not g.BitBlt(mem, 0, 0, w, h, hdc, l, t, 0x00CC0020 | 0x40000000):
            raise OSError("BitBlt failed")
        g.SelectObject(mem, old)
        old = None
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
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


def _physical_cursor():
    """当前光标的物理屏幕坐标（与抓屏 bbox 同一坐标系）。"""
    try:
        pt = _POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
    except Exception:
        pass
    p = QCursor.pos()
    scr = QApplication.screenAt(p) or QApplication.primaryScreen()
    dpr = float(scr.devicePixelRatio()) if scr is not None else 1.0
    return (int(round(p.x() * dpr)), int(round(p.y() * dpr)))


def _window_phys_rect(widget):
    """控件窗口在屏幕上的物理像素矩形 (l, t, r, b)。"""
    try:
        rc = _RECT()
        if ctypes.windll.user32.GetWindowRect(
                ctypes.c_void_p(int(widget.winId())), ctypes.byref(rc)):
            return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        pass
    g = widget.frameGeometry()
    return (g.left(), g.top(), g.right(), g.bottom())


class SharedRect:
    """线程安全的物理像素矩形持有器（HUD 位置 → 抓帧排除区域）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._v = (0, 0, 0, 0)

    def set(self, r):
        try:
            v = tuple(int(x) for x in r)
        except Exception:
            return
        with self._lock:
            self._v = v

    def get(self):
        with self._lock:
            return self._v


# ---------------------------------------------------------------------------
# 实时扫描核心（只统计已获得）
# ---------------------------------------------------------------------------
def _frame_small(img):
    """缩略灰度（64x36 左右），用于帧差跳过静止画面。"""
    gray = (img[:, :, 0] >> 2) + (img[:, :, 1] >> 1) + (img[:, :, 2] >> 2)
    f = 16
    hh = (gray.shape[0] // f) * f
    ww = (gray.shape[1] // f) * f
    if hh < f or ww < f:
        return gray[::4, ::4].astype(np.int16)
    return (gray[:hh, :ww].reshape(hh // f, f, ww // f, f)
            .mean(axis=(1, 3), dtype=np.float32).astype(np.int16))


class RealtimeScanner:
    def __init__(self, rec, db, *, interval=0.12, match_min=0.45,
                 diff_thresh=1.5, min_ocr_conf=None, owned_only=True,
                 debug_dir=None):
        self.rec = rec
        self.db = db
        self.interval = float(interval)
        self.match_min = float(match_min)
        self.diff_thresh = float(diff_thresh)
        self.min_ocr_conf = float(MIN_OCR_CONF if min_ocr_conf is None else min_ocr_conf)
        self.owned_only = bool(owned_only)
        self.debug_dir = pathlib.Path(debug_dir) if debug_dir else None

        self.lock = threading.RLock()
        self.results = {}        # name -> 累计结果
        self.events = []         # 最近事件（新增 / 状态翻转）
        self.name_cache = {}     # 文字区域像素签名 -> (raw, name, score, conf)
        self.last_small = None
        self._dbg_saved = False
        self.exclude_rect_fn = None
        self.screen_origin = (0, 0)
        self.stats = {
            "frames": 0, "skipped": 0, "processed": 0,
            "cands": 0, "cards": 0, "non_owned": 0,
            "ocr_calls": 0, "ocr_empty": 0, "ocr_unmatched": 0, "ocr_lowconf": 0,
            "last_grab_ms": 0.0, "last_proc_ms": 0.0,
            "debug_saved": False,
        }
        self._ocr_pool = None
        self._proc_ms_avg = 0.0
        self._proc_ms_n = 0
        self.started_at = time.time()

    def close(self):
        pool = self._ocr_pool
        self._ocr_pool = None
        if pool is not None:
            try:
                pool.shutdown(wait=False)
            except Exception:
                pass

    def record_timing(self, grab_ms, proc_ms):
        with self.lock:
            self.stats["last_grab_ms"] = round(float(grab_ms), 1)
            self.stats["last_proc_ms"] = round(float(proc_ms), 1)
            self._proc_ms_n += 1
            self._proc_ms_avg += (float(proc_ms) - self._proc_ms_avg) / self._proc_ms_n

    def process_frame(self, img, now=None):
        """处理一帧截图，返回本帧产生的事件列表（新增或状态翻转）。"""
        if img is None or img.size == 0:
            return []
        t = time.time() if now is None else float(now)
        with self.lock:
            self.stats["frames"] += 1

        # 帧差过滤：静止帧不重复算；快速滚动模糊帧（帧差过大）直接跳过等滚稳
        small = _frame_small(img)
        with self.lock:
            if self.last_small is not None and small.shape == self.last_small.shape:
                diff = float(np.abs(small - self.last_small).mean())
                if self.diff_thresh > 0 and diff < self.diff_thresh:
                    self.stats["skipped"] += 1
                    return []
                if diff > SCROLL_DIFF_MAX:
                    self.last_small = small
                    self.stats["skipped"] += 1
                    return []
            self.last_small = small
            self.stats["processed"] += 1

        boxes = detect_cards(img)
        # 排除置顶浮窗覆盖的区域，避免把浮窗当成卡片
        excl = None
        if self.exclude_rect_fn is not None:
            try:
                sr = self.exclude_rect_fn()
            except Exception:
                sr = None
            if sr and sr[2] > sr[0] and sr[3] > sr[1]:
                ox, oy = self.screen_origin
                excl = (sr[0] - ox, sr[1] - oy, sr[2] - ox, sr[3] - oy)
        if excl:
            boxes = [b for b in boxes
                     if not (excl[0] <= b[0] + b[2] * 0.5 <= excl[2]
                             and excl[1] <= b[1] + b[3] * 0.5 <= excl[3])]
        events = []
        with self.lock:
            self.stats["cands"] += len(boxes)

        # 先把所有候选卡的名字标签裁出来并查缓存
        items = []
        for box in boxes:
            next_top = find_next_row_top(boxes, box)
            lab = label_crop(img, box, next_top)
            if lab is None or lab.size == 0 or not label_ok(lab):
                continue
            sig = self._label_sig(lab)
            with self.lock:
                cached = self.name_cache.get(sig)
            items.append((box, lab, sig, cached))

        # 缓存未命中的标签并发 OCR（单条 ~3ms，新滚入一屏 20 条串行 60ms+）
        todo = [(i, it[1]) for i, it in enumerate(items) if it[3] is None]
        ocr_res = {}
        if todo:
            if len(todo) > 1:
                if self._ocr_pool is None:
                    self._ocr_pool = ThreadPoolExecutor(
                        max_workers=min(4, max(2, os.cpu_count() or 2)),
                        thread_name_prefix="petocr")
                futs = {self._ocr_pool.submit(self.rec.recognize, lab): i for i, lab in todo}
                for f in as_completed(futs):
                    try:
                        ocr_res[futs[f]] = f.result()
                    except Exception:
                        ocr_res[futs[f]] = ("", 0.0)
            else:
                ocr_res[todo[0][0]] = self.rec.recognize(todo[0][1])

        for idx, (box, lab, sig, cached) in enumerate(items):
            if cached is not None:
                raw, name, score, conf, corr = cached
            else:
                raw, conf = ocr_res.get(idx, ("", 0.0))
                raw = raw.strip()
                name, score, corr = "", 0.0, 0.0
                with self.lock:
                    self.stats["ocr_calls"] += 1
                if not raw:
                    with self.lock:
                        self.stats["ocr_empty"] += 1
                elif conf < self.min_ocr_conf:
                    with self.lock:
                        self.stats["ocr_lowconf"] += 1
                else:
                    name, score, corr = self.db.match_with_corr(
                        raw, shot_vec=icon_vec(img, box), ocr_conf=conf)
                    if not name or score < self.match_min:
                        with self.lock:
                            self.stats["ocr_unmatched"] += 1
                        name = ""
                # 像素签名相同 → 结果必然相同：命中与未命中都缓存
                with self.lock:
                    self.name_cache[sig] = (raw, name, score, conf, corr)

            if not name:
                continue

            ref_p = self.db.icon_path(name)
            ref = _ref_bgr(ref_p) if ref_p else None
            state, v_ratio, _cf = judge_owned(img, box, ref)
            if self.owned_only and state != "owned":
                with self.lock:
                    self.stats["non_owned"] += 1
                continue
            with self.lock:
                self.stats["cards"] += 1
                ev = self._record(name, raw, state, v_ratio, score, t, conf=conf, corr=corr)
            if ev:
                events.append(ev)

        if not self._dbg_saved and self.debug_dir is not None:
            with self.lock:
                processed = self.stats["processed"]
                cards = self.stats["cards"]
            if processed == 1 and cards == 0:
                save_jpeg(self.debug_dir / "pet_ocr_first.jpg", img, max_width=1920)
            if processed >= 15 and cards == 0:
                self._dbg_saved = True
                with self.lock:
                    self.stats["debug_saved"] = bool(
                        save_jpeg(self.debug_dir / "pet_ocr_debug.jpg", img, max_width=1920))
        return events

    @staticmethod
    def _label_sig(lab):
        h, w = lab.shape[:2]
        hsh = hashlib.blake2b(lab.tobytes(), digest_size=12).digest()
        return (w, h, hsh)

    def _record(self, name, raw, state, v_ratio, score, t, *, conf=1.0, corr=0.0):
        ent = self.results.get(name)
        if ent is None:
            ent = self.results[name] = {
                "name": name,
                "state": "unknown",
                "votes": {"owned": 0, "unowned": 0, "unknown": 0},
                "occurrences": 0,
                "v_sum": 0.0,
                "v_n": 0,
                "best_score": 0.0,
                "best_corr": 0.0,
                "confirmed": False,
                "raws": set(),
                "first_seen": t,
                "last_seen": t,
            }
        was_confirmed = bool(ent["confirmed"])

        ent["occurrences"] += 1
        ent["last_seen"] = t
        ent["raws"].add(raw)
        if score > ent["best_score"]:
            ent["best_score"] = float(score)
        if corr > ent["best_corr"]:
            ent["best_corr"] = float(corr)
        if state in ("owned", "unowned"):
            ent["votes"][state] += 1
            ent["v_sum"] += float(v_ratio)
            ent["v_n"] += 1
        else:
            ent["votes"]["unknown"] += 1

        # 高置信精确命中或彩色图标强确认可单帧入库；弱模糊命中需至少 2 帧一致才确认
        if not ent["confirmed"]:
            if ((score >= 0.99 and conf >= 0.75)
                    or corr >= ICON_CORR_STRONG
                    or ent["occurrences"] >= 2):
                ent["confirmed"] = True

        old = ent["state"]
        o, u = ent["votes"]["owned"], ent["votes"]["unowned"]
        if o > u:
            new_state = "owned"
        elif u > o:
            new_state = "unowned"
        else:
            new_state = old if old in ("owned", "unowned") else "unknown"
        ent["state"] = new_state

        if not ent["confirmed"]:
            return None
        if not was_confirmed:
            kind = "new"
        elif new_state != old and new_state in ("owned", "unowned"):
            kind = "flip"
        else:
            return None
        ev = {
            "t": t,
            "name": name,
            "state": new_state,
            "kind": kind,
            "raw": raw,
            "score": round(float(score), 3),
            "v_ratio": round(float(v_ratio), 3),
        }
        self.events.append(ev)
        if len(self.events) > 120:
            del self.events[:-120]
        return ev

    def snapshot(self):
        with self.lock:
            pets = []
            for e in self.results.values():
                if not e.get("confirmed", True):
                    continue
                pets.append({
                    "name": e["name"],
                    "owned": e["state"] if e["state"] in ("owned", "unowned") else "unknown",
                    "occurrences": e["occurrences"],
                    "owned_votes": e["votes"]["owned"],
                    "unowned_votes": e["votes"]["unowned"],
                    "unknown_votes": e["votes"]["unknown"],
                    "avg_v_ratio": round(e["v_sum"] / e["v_n"], 3) if e["v_n"] else 0.0,
                    "match_score": round(e["best_score"], 3),
                    "raws": sorted(e["raws"]),
                    "first_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["first_seen"])),
                    "last_seen": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["last_seen"])),
                })
            order = {"owned": 0, "unowned": 1, "unknown": 2}
            pets.sort(key=lambda p: (order.get(p["owned"], 9), p["name"]))
            counts = {
                "total": len(pets),
                "owned": sum(1 for p in pets if p["owned"] == "owned"),
                "unowned": sum(1 for p in pets if p["owned"] == "unowned"),
                "unknown": sum(1 for p in pets if p["owned"] == "unknown"),
                "non_owned": int(self.stats.get("non_owned", 0)),
            }
            return {
                "counts": counts,
                "stats": dict(self.stats),
                "events": [dict(x) for x in self.events[-12:]],
                "pets": pets,
            }


# ---------------------------------------------------------------------------
# 后台识别线程（QThread；遵循应用 QThread 生命周期规则：不 deleteLater）
# ---------------------------------------------------------------------------
class PetOcrWorker(QThread):
    def __init__(self, bbox, *, exclude_fn=None, debug_dir=None,
                 interval=0.12, model=None):
        super().__init__()
        self.bbox = tuple(int(v) for v in bbox)
        self.exclude_fn = exclude_fn
        self.debug_dir = debug_dir
        self.interval = float(interval)
        self.model_path = model
        self._stop = threading.Event()
        self._paused = threading.Event()
        self.scanner = None
        self.error = ""
        self.frames = 0

    def stop(self):
        self._stop.set()

    def pause(self):
        self._paused.set()

    def resume(self):
        self._paused.clear()

    def is_paused(self):
        return self._paused.is_set()

    def set_bbox(self, bbox):
        """换框选区域（扫描线程每轮循环读取一次 bbox，元组赋值为原子操作）。"""
        self.bbox = tuple(int(v) for v in bbox)

    def run(self):
        try:
            model_path = find_model(self.model_path)
            rec = OcrRec(model_path)
            db = PetDB()
            sc = RealtimeScanner(rec, db, interval=self.interval, owned_only=True,
                                 debug_dir=self.debug_dir)
            sc.exclude_rect_fn = self.exclude_fn
            sc.screen_origin = (self.bbox[0], self.bbox[1])
            self.scanner = sc
            while not self._stop.is_set():
                if self._paused.is_set():
                    # 暂停：不抓屏不识别，等「开始/继续」或 stop
                    self._stop.wait(0.05)
                    continue
                bbox = self.bbox
                sc.screen_origin = (bbox[0], bbox[1])
                t0 = time.perf_counter()
                try:
                    img = grab_frame_gdi(bbox)
                except Exception as e:
                    self.error = f"抓屏失败：{e}"
                    self._stop.wait(0.4)
                    continue
                self.error = ""
                g_ms = (time.perf_counter() - t0) * 1000.0
                t1 = time.perf_counter()
                try:
                    sc.process_frame(img)
                except Exception as e:
                    self.error = f"识别异常：{e}"
                p_ms = (time.perf_counter() - t1) * 1000.0
                sc.record_timing(g_ms, p_ms)
                self.frames += 1
                rest = self.interval - (time.perf_counter() - t0)
                if rest > 0:
                    self._stop.wait(rest)
            sc.close()
        except Exception as e:
            self.error = f"识别启动失败：{e}"

    def collect(self):
        out = {
            "ok": not self.error,
            "error": self.error,
            "owned": [],
            "stats": {},
            "counts": {},
            "pets": {},
        }
        if self.scanner is not None:
            try:
                snap = self.scanner.snapshot()
                pets = snap["pets"]
                out["owned"] = [p["name"] for p in pets if p["owned"] == "owned"]
                out["stats"] = snap["stats"]
                out["counts"] = snap["counts"]
                out["pets"] = {p["name"]: p for p in pets}
            except Exception:
                pass
        return out


# ---------------------------------------------------------------------------
# 全屏鼠标框选区域遮罩
# ---------------------------------------------------------------------------
class RegionSelector(QWidget):
    def __init__(self, on_done, on_cancel):
        super().__init__()
        self._on_done = on_done
        self._on_cancel = on_cancel
        self._dragging = False
        self._finished = False
        self._p0 = None
        self._p1 = None
        self._l0 = None
        self._l1 = None
        # 不抢焦点：框选期间游戏仍是前台，框完直接滚轮即可滚动
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        scr = QApplication.primaryScreen()
        self._vg = scr.virtualGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
        self.setGeometry(self._vg)

    def start(self):
        self.show()
        self.setGeometry(self._vg)
        self.raise_()

    def _sel_rect(self):
        if self._l0 is None or self._l1 is None:
            return None
        return QRect(self._l0, self._l1).normalized()

    def _phys_size(self):
        if not self._p0 or not self._p1:
            return None
        return (abs(self._p1[0] - self._p0[0]), abs(self._p1[1] - self._p0[1]))

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        w, h = self.width(), self.height()
        sel = self._sel_rect()
        has_sel = sel is not None and sel.width() >= 2 and sel.height() >= 2

        path = QPainterPath()
        path.setFillRule(Qt.OddEvenFill)
        path.addRect(QRectF(0, 0, w, h))
        if has_sel:
            path.addRect(QRectF(sel))
        p.fillPath(path, QColor(0, 0, 0, 128))

        if has_sel:
            p.setPen(QPen(QColor(245, 185, 66), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(sel.adjusted(0, 0, -1, -1))
            p.setPen(QPen(QColor(245, 185, 66), 4))
            cx0, cy0, cx1, cy1 = sel.left(), sel.top(), sel.right(), sel.bottom()
            arm = 16
            for (ax, ay, dx, dy) in ((cx0, cy0, 1, 1), (cx1, cy0, -1, 1),
                                      (cx0, cy1, 1, -1), (cx1, cy1, -1, -1)):
                p.drawLine(QPoint(ax, ay), QPoint(ax + dx * arm, ay))
                p.drawLine(QPoint(ax, ay), QPoint(ax, ay + dy * arm))
            sz = self._phys_size()
            if sz:
                txt = f"{sz[0]} × {sz[1]} px"
                p.setFont(QFont("Microsoft YaHei", 10, QFont.DemiBold))
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(txt) + 18
                th = fm.height() + 8
                tx = min(max(0, sel.left()), max(0, w - tw))
                ty = sel.top() - th - 6
                if ty < 86:
                    ty = sel.top() + 6
                p.fillRect(QRectF(tx, ty, tw, th), QColor(16, 18, 24, 220))
                p.setPen(QPen(QColor(245, 185, 66), 1))
                p.drawRect(QRectF(tx + 0.5, ty + 0.5, tw - 1, th - 1))
                p.setPen(QColor(245, 185, 66))
                p.drawText(QRectF(tx, ty, tw, th), Qt.AlignCenter, txt)

        p.setFont(QFont("Microsoft YaHei", 14, QFont.Bold))
        p.setPen(QColor(246, 248, 252))
        p.drawText(QRectF(0, 30, w, 32), Qt.AlignCenter,
                   "用鼠标拖拽框选游戏内「宠物秘鉴」列表的中间部分（不要框选喜爱宠物）")
        p.setFont(QFont("Microsoft YaHei", 10))
        p.setPen(QColor(196, 204, 216))
        p.drawText(QRectF(0, 66, w, 24), Qt.AlignCenter,
                   "松开鼠标即设为识别区域 · 右键取消 · 选完在浮窗点「开始」边滚动边识别")
        p.end()

    def _cancel(self):
        if self._finished:
            return
        self._finished = True
        if self._on_cancel:
            self._on_cancel()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._cancel()
            return
        super().keyPressEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self._cancel()
            return
        if e.button() == Qt.LeftButton and not self._finished:
            self._dragging = True
            self._l0 = e.position().toPoint()
            self._l1 = self._l0
            self._p0 = _physical_cursor()
            self._p1 = self._p0
            self.update()

    def mouseMoveEvent(self, e):
        if self._dragging:
            self._l1 = e.position().toPoint()
            self._p1 = _physical_cursor()
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.RightButton:
            self._cancel()
            return
        if e.button() != Qt.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._l1 = e.position().toPoint()
        self._p1 = _physical_cursor()
        self.update()
        if not self._p0 or not self._p1:
            return
        x0, y0 = self._p0
        x1, y1 = self._p1
        l, t, r, b = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        if r - l < 60 or b - t < 60:
            # 太小当成误触，清空重新拖
            self._p0 = self._p1 = None
            self._l0 = self._l1 = None
            self.update()
            return
        if self._finished:
            return
        self._finished = True
        if self._on_done:
            self._on_done((l, t, r, b))


# ---------------------------------------------------------------------------
# 置顶半透明小浮窗（统计 + 完成按钮 + 拖动）
# ---------------------------------------------------------------------------
class PetOcrHud(QWidget):
    W, H = 344, 304
    _BTN_W, _BTN_H, _BTN_GAP = 70, 26, 8
    _GUIDE = ("① 游戏内打开宠物秘鉴，筛选「已获得」\n"
              "② 点击「框选」框住列表中间部分\n"
              "　（注意不要框选喜爱宠物）\n"
              "③ 点击「开始」，边滚动列表边识别")

    def __init__(self, on_finish, on_select=None, on_toggle_start=None):
        super().__init__()
        self._on_finish = on_finish
        self._on_select = on_select
        self._on_toggle_start = on_toggle_start
        self._snap = None
        self._status = ""
        self._drag = None
        self._allow_close = False
        self._has_region = False
        self._running = False
        self._hover = ""
        self.rect_hook = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setFixedSize(self.W, self.H)

    def _btn_layout_rects(self):
        pad = 18.0
        gap = 10.0
        bw = (self.width() - pad * 2 - gap * 2) / 3.0
        y = self.height() - 16.0 - self._BTN_H
        r_sel = QRectF(pad, y, bw, self._BTN_H)
        r_start = QRectF(pad + bw + gap, y, bw, self._BTN_H)
        r_fin = QRectF(pad + (bw + gap) * 2, y, bw, self._BTN_H)
        return r_sel, r_start, r_fin

    def _finish_rect(self):
        return self._btn_layout_rects()[2]

    def _start_rect(self):
        return self._btn_layout_rects()[1]

    def _select_rect(self):
        return self._btn_layout_rects()[0]

    def _hit_button(self, pos):
        if self._finish_rect().contains(pos):
            return "finish"
        if self._start_rect().contains(pos):
            return "start"
        if self._select_rect().contains(pos):
            return "select"
        return ""

    def set_snapshot(self, snap):
        self._snap = snap
        self.update()

    def set_status(self, text):
        self._status = str(text or "")
        self.update()

    def set_region(self, has_region):
        self._has_region = bool(has_region)
        self.update()

    def set_running(self, on):
        self._running = bool(on)
        self.update()

    def _report_rect(self):
        if self.rect_hook:
            try:
                self.rect_hook(_window_phys_rect(self))
            except Exception:
                pass

    def showEvent(self, e):
        super().showEvent(e)
        self._report_rect()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._report_rect()

    def force_close(self):
        self._allow_close = True
        try:
            self.hide()
            self.close()
        except Exception:
            pass

    def closeEvent(self, e):
        if not self._allow_close:
            e.ignore()
            return
        super().closeEvent(e)

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
        p.setBrush(QColor(16, 18, 24, 232))
        p.drawRoundedRect(r, 14, 14)

        x = 18
        p.setPen(QColor(242, 244, 248))
        p.setFont(QFont("Microsoft YaHei", 11, QFont.DemiBold))
        p.drawText(QPoint(x, 30), "宠物秘鉴 · 实时识别")
        p.setPen(QColor(150, 158, 172))
        p.setFont(QFont("Microsoft YaHei", 8))
        p.drawText(QPoint(x, 48), "只统计已获得 · 空白处拖动 · 右键结束")

        snap = self._snap
        if snap is None:
            txt = self._status or self._GUIDE
            p.setPen(QColor(222, 228, 238) if self._status else QColor(190, 198, 212))
            p.setFont(QFont("Microsoft YaHei", 9 if self._status else 10))
            p.drawText(QRectF(x, 60, self.width() - 36, 154), Qt.AlignCenter, txt)
        else:
            c = snap["counts"]
            st = snap["stats"]
            cols = [
                (str(c.get("owned", 0)), "已获得", QColor(245, 185, 66)),
                (str(st.get("non_owned", 0)), "跳过非已获得", QColor(140, 148, 162)),
                (str(st.get("cards", 0)), "命中次数", QColor(242, 244, 248)),
            ]
            cw = (self.width() - 36) / 3.0
            for i, (num, label, col) in enumerate(cols):
                cx = x + cw * i + cw / 2.0
                p.setPen(col)
                p.setFont(QFont("Microsoft YaHei", 19, QFont.Bold))
                p.drawText(QRectF(x + cw * i, 58, cw, 32), Qt.AlignCenter, num)
                p.setPen(QColor(150, 158, 172))
                p.setFont(QFont("Microsoft YaHei", 8))
                p.drawText(QRectF(x + cw * i, 90, cw, 16), Qt.AlignCenter, label)

            p.setPen(QPen(QColor(255, 255, 255, 22), 1.0))
            p.drawLine(x, 114, self.width() - 18, 114)

            p.setPen(QColor(150, 158, 172))
            p.setFont(QFont("Microsoft YaHei", 8))
            p.drawText(QPoint(x, 132), "最近识别")
            evs = (snap.get("events") or [])[-3:]
            yy = 152
            if not evs:
                p.setPen(QColor(120, 128, 142))
                p.setFont(QFont("Microsoft YaHei", 9))
                p.drawText(QPoint(x, yy), "等待画面中识别到宠物卡片…")
            else:
                for ev in evs:
                    ts = time.strftime("%H:%M:%S", time.localtime(ev.get("t", 0)))
                    p.setPen(QColor(120, 128, 142))
                    p.setFont(QFont("Consolas", 8))
                    p.drawText(QPoint(x, yy), ts)
                    p.setPen(QColor(245, 185, 66))
                    p.setFont(QFont("Microsoft YaHei", 9))
                    mark = "+" if ev.get("kind") == "new" else "~"
                    p.drawText(QPoint(x + 62, yy), f"{mark} {ev.get('name', '')}")
                    yy += 18

            gm, pm = st.get("last_grab_ms", 0.0), st.get("last_proc_ms", 0.0)
            p.setPen(QColor(120, 128, 142))
            p.setFont(QFont("Microsoft YaHei", 8))
            p.drawText(QPoint(x, 216),
                       f"处理 {st.get('processed', 0)} 帧 · 单帧 {gm + pm:.0f} ms"
                       f"（抓屏 {gm:.0f}+识别 {pm:.0f}）")

        # 按钮：框选 / 开始（暂停），下方完成
        self._draw_btn(p, self._select_rect(), "框选",
                       self._hover == "select", "ghost")
        self._draw_btn(p, self._start_rect(),
                       "暂停" if self._running else "开始",
                       self._hover == "start" and self._has_region,
                       "gold" if self._has_region else "dim")
        self._draw_btn(p, self._finish_rect(), "完成",
                       self._hover == "finish", "finish")
        p.end()

    def _draw_btn(self, p, rect, text, hovered, kind="gold"):
        if kind == "ghost":
            border = QColor(255, 255, 255, 84 if hovered else 48)
            fill = QColor(255, 255, 255, 46 if hovered else 18)
            col = QColor(232, 236, 244)
        elif kind == "dim":
            border = QColor(255, 255, 255, 26)
            fill = QColor(255, 255, 255, 10)
            col = QColor(126, 134, 148)
        elif kind == "finish":
            border = QColor(245, 185, 66)
            fill = QColor(245, 185, 66, 80 if hovered else 46)
            col = QColor(245, 185, 66)
        else:
            border = QColor(245, 185, 66, 224)
            fill = QColor(245, 185, 66, 62 if hovered else 24)
            col = QColor(255, 214, 130) if hovered else QColor(245, 185, 66)
        p.setPen(QPen(border, 1.0))
        p.setBrush(fill)
        p.drawRoundedRect(rect, 6, 6)
        p.setPen(col)
        p.setFont(QFont("Microsoft YaHei", 9, QFont.DemiBold))
        p.drawText(rect, Qt.AlignCenter, text)

    def leaveEvent(self, e):
        if self._hover:
            self._hover = ""
            self.setCursor(Qt.ArrowCursor)
            self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self._finish()
            return
        if e.button() == Qt.LeftButton:
            pos = e.position()
            if self._finish_rect().contains(pos):
                self._finish()
                return
            if self._start_rect().contains(pos):
                cb = self._on_toggle_start
                if cb:
                    cb()
                return
            if self._select_rect().contains(pos):
                cb = self._on_select
                if cb:
                    cb()
                return
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag)
            e.accept()
            return
        h = self._hit_button(e.position())
        if h != self._hover:
            self._hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        e.accept()

    def _finish(self):
        cb = self._on_finish
        if cb:
            cb()


# ---------------------------------------------------------------------------
# 可选：给打包版自检用的离线小测试（画一张假宠物卡 → 检测 → OCR → 匹配）
# ---------------------------------------------------------------------------
def offline_selftest(model=None):
    """生成一张合成宠物秘鉴截图并跑完整识别链路，返回结果 dict（不依赖外部截图）。"""
    out = {"ok": False, "steps": []}
    try:
        from PySide6.QtCore import Qt as _Qt
        from PySide6.QtGui import QPixmap

        W, H = 420, 220
        q = QImage(W, H, QImage.Format_RGB888)
        q.fill(QColor(238, 230, 214))
        p = QPainter(q)
        p.setRenderHint(QPainter.Antialiasing, True)
        names = ["天天", "花月小龟", "贵贵"]
        x0 = 30
        for i, nm in enumerate(names):
            ix = x0 + i * 120
            # 深色方形图标框（模拟暗色底图标，72×72）
            p.fillRect(ix, 12, 72, 72, QColor(28, 26, 24))
            p.fillRect(ix + 12, 24, 48, 48, QColor(90, 70, 120))
            p.setPen(QColor(40, 30, 24))
            p.setFont(QFont("Microsoft YaHei", 12))
            # 名字与框底留足间隙（> 闭运算半径，避免文字暗像素被并进图标框）
            p.drawText(QRectF(ix - 8, 104, 88, 22), _Qt.AlignCenter, nm)
        p.end()
        img = qimage_to_bgr(q)
        f = pathlib.Path(os.environ.get("TEMP") or ".") / "_pet_ocr_selftest.png"
        q.save(str(f), "PNG")

        t0 = time.time()
        boxes = detect_cards(img)
        out["steps"].append(f"detect_cards={len(boxes)}")
        rec = OcrRec(find_model(model))
        db = PetDB()
        raw_list = []
        names_out = []
        for b in boxes:
            nt = find_next_row_top(boxes, b)
            lab = label_crop(img, b, nt)
            if lab is None or not label_ok(lab):
                continue
            raw, conf = rec.recognize(lab)
            raw = raw.strip()
            raw_list.append((raw, round(conf, 2)))
            nm, sc = db.match(raw, shot_vec=icon_vec(img, b)) if raw and conf >= MIN_OCR_CONF else ("", 0.0)
            if nm:
                names_out.append(nm)
        out["steps"].append(f"ocr={raw_list}")
        out["ocr_names"] = names_out
        out["model"] = str(find_model(model))
        out["elapsed_ms"] = round((time.time() - t0) * 1000.0, 1)
        out["ok"] = all(n in names_out for n in ("天天", "花月小龟", "贵贵"))
        try:
            f.unlink()
        except Exception:
            pass
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
    return out
