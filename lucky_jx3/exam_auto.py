# -*- coding: utf-8 -*-
"""全自动科举答题模块：解析科举面板、匹配答案选项坐标、DD 虚拟鼠标点击并翻页。

设计原则：
1. 纯解析函数（_clean_opt_text / _merge_same_row / parse_exam_panel /
   detect_panel_rect / match_answer_options）不依赖 UI 或驱动，方便离线单测。
2. ExamAutoWorker 在后台线程执行：先倒计时让用户切到游戏窗口，再循环抓屏识别、
   查题库、点击选项、点击「下一题」。
3. 安全红线：绝不自动点击「交卷」；查不到题、匹配不到选项、切离游戏或按 ESC
   时立刻停止并提示用户。
"""

import difflib
import re
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

import piano_tool

_OPT_PREFIX_RE = re.compile(r"^[0oOQ◎◉◯〇●○•·．.\s]+")
_OPT_LETTER_RE = re.compile(r"^[A-Da-d][.．、:：\s]+")
_OPT_CJK_NOISE_RE = re.compile(r"^[Cc689@()（）\[\]【】\-—_]+(?=[\u4e00-\u9fff])")
_Q_TYPE_RE = re.compile(r"(单项选择题|多项选择题|单选题|多选题|判断题|选择题|填空题)")
_SKIP_OPT_WORDS = ("剩余时间", "题目选择", "上一题", "下一题", "交卷", "科举考试")
_BTN_OCR_CACHE = {"tried": False, "rec": None}


def _verify_button_text(img, bx0, by0, bx1, by1):
    """用项目内置离线 ONNX 识别模型（pet_ocr.OcrRec）2ms 核验按钮文字。

    仅在需要区分「下一题」与「交卷」时调用；模型不可用时安全返回空串不崩溃。
    """
    if not _BTN_OCR_CACHE["tried"]:
        _BTN_OCR_CACHE["tried"] = True
        try:
            import pet_ocr
            model_path = pet_ocr.find_model()
            if model_path:
                _BTN_OCR_CACHE["rec"] = pet_ocr.OcrRec(model_path)
        except Exception:
            _BTN_OCR_CACHE["rec"] = None
    rec = _BTN_OCR_CACHE.get("rec")
    if rec is None or img is None or img.isNull():
        return ""
    try:
        import numpy as np
        rgb = img.convertToFormat(QImage.Format_RGB888)
        w, h = rgb.width(), rgb.height()
        x0 = max(0, int(bx0) - 6)
        y0 = max(0, int(by0) - 4)
        x1 = min(w, int(bx1) + 6)
        y1 = min(h, int(by1) + 4)
        if x1 - x0 < 20 or y1 - y0 < 12:
            return ""
        crop = rgb.copy(x0, y0, x1 - x0, y1 - y0)
        cw, ch = crop.width(), crop.height()
        bpl = crop.bytesPerLine()
        arr = np.frombuffer(crop.constBits(), dtype=np.uint8).reshape(ch, bpl)[:, :cw * 3].reshape(ch, cw, 3)
        bgr = arr[:, :, ::-1].copy()
        txt, _conf = rec._rec_one(bgr)
        return str(txt or "").strip()
    except Exception:
        return ""


def locate_exam_panel_visual(img):
    """~1ms 纯视觉自动锁科举框（利用「固定浅米灰大底板 + 深青灰标题条」特征）。

    返回原图像素坐标 (x, y, w, h) 或 None。
    """
    if img is None or img.isNull():
        return None
    try:
        import numpy as np
    except Exception:
        return None

    rgb = img.convertToFormat(QImage.Format_RGB888)
    W, H = rgb.width(), rgb.height()
    if W < 300 or H < 250:
        return None
    bpl = rgb.bytesPerLine()
    arr = np.frombuffer(rgb.constBits(), dtype=np.uint8).reshape(H, bpl)[:, :W * 3].reshape(H, W, 3)

    step = 4 if W >= 1000 else 2
    x_lim = max(1, int(W * 0.60))
    y_min = int(H * 0.03)
    y_max = int(H * 0.85)
    sub = arr[y_min:y_max:step, 0:x_lim:step, :]
    if sub.shape[0] < 20 or sub.shape[1] < 20:
        return None

    r = sub[:, :, 0].astype(np.int16)
    g = sub[:, :, 1].astype(np.int16)
    b = sub[:, :, 2].astype(np.int16)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    mask = (
        (r >= 162) & (r <= 236)
        & (g >= 158) & (g <= 232)
        & (b >= 145) & (b <= 224)
        & ((mx - mn) <= 28)
        & (r >= b - 5)
    )

    # 找最大连续高密度行段（科举大米灰底板）
    min_row_px = max(10, int(sub.shape[1] * 0.30))
    row_ok = mask.sum(axis=1) >= min_row_px
    best_band = None
    s = None
    for i, flag in enumerate(row_ok):
        if flag and s is None:
            s = i
        elif not flag and s is not None:
            if best_band is None or (i - s) > (best_band[1] - best_band[0]):
                best_band = (s, i)
            s = None
    if s is not None:
        if best_band is None or (len(row_ok) - s) > (best_band[1] - best_band[0]):
            best_band = (s, len(row_ok))
    if best_band is None:
        return None
    ry0, ry1 = best_band
    if (ry1 - ry0) * step < int(H * 0.18):
        return None

    # 在该行段内找最大连续高密度列段
    min_col_px = max(8, int((ry1 - ry0) * 0.45))
    col_ok = mask[ry0:ry1, :].sum(axis=0) >= min_col_px
    best_col = None
    s = None
    for i, flag in enumerate(col_ok):
        if flag and s is None:
            s = i
        elif not flag and s is not None:
            if best_col is None or (i - s) > (best_col[1] - best_col[0]):
                best_col = (s, i)
            s = None
    if s is not None:
        if best_col is None or (len(col_ok) - s) > (best_col[1] - best_col[0]):
            best_col = (s, len(col_ok))
    if best_col is None:
        return None
    rx0, rx1 = best_col

    bx0 = rx0 * step
    bx1 = rx1 * step
    by0 = y_min + ry0 * step
    by1 = y_min + ry1 * step
    bw = bx1 - bx0
    bh = by1 - by0
    if bw < int(W * 0.18) or bh < int(H * 0.18):
        return None
    # 校验密度与宽高比（防止误锁游戏内浅色背景墙/地面）
    fill_ratio = float(mask[ry0:ry1, rx0:rx1].mean())
    if fill_ratio < 0.65:
        return None
    aspect = bw / max(1.0, float(bh))
    if not (1.05 <= aspect <= 2.35):
        return None

    # 向上补齐深青灰标题栏，底部补齐深青灰边框，左右微扩 6px
    pad_top = max(24, int(bh * 0.088))
    pad_bot = max(10, int(bh * 0.032))
    fx0 = max(0, bx0 - 6)
    fy0 = max(0, by0 - pad_top)
    fx1 = min(W, bx1 + 6)
    fy1 = min(H, by1 + pad_bot)
    return (int(fx0), int(fy0), int(fx1 - fx0), int(fy1 - fy0))


def locate_radio_circle_centers(img, opts):
    """视觉定位每个选项文字左侧的单选圆圈中心坐标（纯 numpy + QImage，< 2ms）。

    无论 OCR 文本框是否把左侧单选圆圈框进去，都能锁定真实圆盘中心并做同列中位数对齐。
    返回 {opt_text: (cx, cy)}。
    """
    out = {}
    if not opts:
        return out
    arr = None
    if img is not None and not img.isNull():
        try:
            import numpy as np
            gimg = img.convertToFormat(QImage.Format_Grayscale8)
            gw, gh = gimg.width(), gimg.height()
            bpl = gimg.bytesPerLine()
            arr = np.frombuffer(gimg.constBits(), dtype=np.uint8).reshape(gh, bpl)[:, :gw].copy()
        except Exception:
            arr = None
    if arr is None or arr.ndim != 2:
        for o in opts:
            h = float(o.get("h") or 24.0)
            out[o["text"]] = (float(o.get("x") or 0.0) - h * 0.95, float(o.get("y") or 0.0) + h * 0.5)
        return out
    import numpy as np

    H, W = arr.shape[:2]
    found_cx = {}
    found_cy = {}
    for o in opts:
        txt = o.get("text")
        if txt is None:
            continue
        ox = float(o.get("x") or 0.0)
        oy = float(o.get("y") or 0.0)
        oh = max(12.0, float(o.get("h") or 24.0))
        cy_est = oy + oh * 0.5
        x0 = max(0, int(round(ox - oh * 2.5)))
        x1 = min(W, int(round(ox + oh * 1.1)))
        y0 = max(0, int(round(cy_est - oh * 0.85)))
        y1 = min(H, int(round(cy_est + oh * 0.85)))
        if x1 - x0 < 12 or y1 - y0 < 12:
            continue
        roi = arr[y0:y1, x0:x1].astype(np.float32)
        bg = float(np.percentile(roi, 85))
        dark = (bg - roi) > 22.0
        col_cnt = dark.sum(axis=0)
        active = np.flatnonzero(col_cnt >= max(3, int(oh * 0.25)))
        if active.size == 0:
            continue
        # 合并间隔 <= 2px 的连续暗列段
        segs = []
        s0 = int(active[0])
        sp = s0
        for idx in active[1:]:
            ii = int(idx)
            if ii - sp <= 2:
                sp = ii
            else:
                segs.append((s0, sp + 1))
                s0 = ii
                sp = ii
        segs.append((s0, sp + 1))

        # 从左到右找第一个形状像单选圆盘的团块
        for sx0, sx1 in segs:
            sw = sx1 - sx0
            if not (0.55 * oh <= sw <= 1.85 * oh):
                continue
            ys = np.flatnonzero(dark[:, sx0:sx1].any(axis=1))
            if ys.size == 0:
                continue
            sy0, sy1 = int(ys[0]), int(ys[-1]) + 1
            sh = sy1 - sy0
            if not (0.50 * oh <= sh <= 1.85 * oh):
                continue
            ratio = sh / float(max(1, sw))
            if not (0.62 <= ratio <= 1.60):
                continue
            found_cx[txt] = x0 + (sx0 + sx1) * 0.5
            found_cy[txt] = y0 + (sy0 + sy1) * 0.5
            break

    cxs = list(found_cx.values())
    unified_cx = float(np.median(cxs)) if cxs else None
    for o in opts:
        txt = o.get("text")
        if txt is None:
            continue
        oh = max(12.0, float(o.get("h") or 24.0))
        cy_val = found_cy.get(txt, float(o.get("y") or 0.0) + oh * 0.5)
        cx_val = unified_cx if unified_cx is not None else (float(o.get("x") or 0.0) - oh * 0.95)
        out[txt] = (cx_val, cy_val)
    return out


class ExamArrowOverlay(QWidget):
    """开心大侠原创国风鼠标穿透悬浮层：鎏金细边 + 四角朱砂印章角标 + 朱砂大圆圈圈住答案圆圈。"""

    PAD = 24

    def __init__(self, parent=None):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self._panel = None
        self._arrows = []

    def _apply_win32_passthrough(self):
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            u = ctypes.windll.user32
            ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u.SetWindowLongW(
                hwnd,
                GWL_EXSTYLE,
                ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            )
            # HWND_TOPMOST = -1, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE|SWP_SHOWWINDOW
            u.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
        except Exception:
            pass

    def show_marks(self, panel_rect_logical, arrows_logical):
        """panel_rect_logical=(x,y,w,h), arrows_logical=[(opt_left_x, opt_cy, order_idx), ...]"""
        if not panel_rect_logical or len(panel_rect_logical) != 4:
            self.hide_now()
            return
        px, py, pw, ph = [int(round(v)) for v in panel_rect_logical]
        if pw < 80 or ph < 80:
            self.hide_now()
            return
        pad = self.PAD
        self._panel = QRectF(pad, pad, pw, ph)
        self._arrows = [
            (float(ax) - px + pad, float(ay) - py + pad, int(idx))
            for ax, ay, idx in (arrows_logical or ())
        ]
        self.setGeometry(px - pad, py - pad, pw + pad * 2, ph + pad * 2)
        if not self.isVisible():
            self.show()
        self._apply_win32_passthrough()
        self.update()

    def hide_now(self):
        self._panel = None
        self._arrows = []
        if self.isVisible():
            self.hide()

    def paintEvent(self, e):
        if self._panel is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self._panel

        # 1. 国风鎏金细边外框
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(198, 166, 108, 215), 1.6))
        p.drawRoundedRect(r, 8, 8)

        # 2. 四角朱砂红 L 形印章角标
        arm = 18.0
        x0, y0, x1, y1 = r.left(), r.top(), r.right(), r.bottom()
        pen_corner = QPen(QColor(200, 75, 60, 245), 3.0)
        pen_corner.setCapStyle(Qt.RoundCap)
        pen_corner.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen_corner)
        p.drawLine(QPointF(x0, y0 + arm), QPointF(x0, y0))
        p.drawLine(QPointF(x0, y0), QPointF(x0 + arm, y0))
        p.drawLine(QPointF(x1 - arm, y0), QPointF(x1, y0))
        p.drawLine(QPointF(x1, y0), QPointF(x1, y0 + arm))
        p.drawLine(QPointF(x0, y1 - arm), QPointF(x0, y1))
        p.drawLine(QPointF(x0, y1), QPointF(x0 + arm, y1))
        p.drawLine(QPointF(x1 - arm, y1), QPointF(x1, y1))
        p.drawLine(QPointF(x1, y1), QPointF(x1, y1 - arm))

        # 3. 朱砂红大圆圈整颗圈住正确答案圆圈（外白描边 + 淡内染，任何底色都清晰）
        rad = 16.0
        for cx, cy, order_idx in self._arrows:
            p.setPen(QPen(QColor(255, 252, 245, 210), 4.6))
            p.setBrush(QColor(217, 67, 54, 30))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            p.setPen(QPen(QColor(217, 67, 54, 248), 3.0))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            if order_idx > 0:
                bx, by = cx - rad * 0.85, cy - rad * 0.85
                p.setPen(QPen(QColor(255, 252, 245, 235), 1.4))
                p.setBrush(QColor(217, 67, 54, 250))
                p.drawEllipse(QPointF(bx, by), 8.5, 8.5)
                f = QFont(p.font())
                f.setPixelSize(11)
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(255, 255, 255))
                p.drawText(QRectF(bx - 8.5, by - 8.5, 17, 17), Qt.AlignCenter, str(order_idx))
        p.end()


def _clean_opt_text(s: str) -> str:
    """去掉 OCR 误把单选圆圈识别出的前缀字符及 A./B. 编号。"""
    t = re.sub(r"\s+", "", str(s or "")).strip()
    if not t:
        return ""
    # 连续剥离圆圈伪影和字母编号，避免 "0 A. 天文仪器" / "6气" / "◎气" 残留
    for _ in range(3):
        nt = _OPT_PREFIX_RE.sub("", t)
        nt = _OPT_LETTER_RE.sub("", nt)
        nt = _OPT_CJK_NOISE_RE.sub("", nt)
        if not nt or nt == t:
            break
        t = nt
    return t.strip()


def _clean_question_text(raw: str) -> str:
    """清洗识别出的题干文本，去掉题型前缀与按钮尾缀。"""
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", str(raw or ""))
    s = s.replace("\n", " ")
    m = _Q_TYPE_RE.search(s)
    if m and m.start() > 0:
        s = s[m.start():]
    else:
        s = re.sub(r"^.*?题目选择[^\u4e00-\u9fff]*", "", s)
    m = re.search(r"[？?]", s)
    if m:
        s = s[:m.end()]
    s = re.split(r"剩余时间|科举[\s·]|第\s*\d+\s*题|上一题|下一题|交卷", s)[0]
    s = re.sub(
        r"^[（(]?\s*(单选题|多选题|判断题|选择题|单项选择题|多项选择题)\s*[)）]?\s*[:：、.．]?\s*",
        "",
        s.strip(),
    )
    s = re.sub(r"\s+(?=[^\w\u4e00-\u9fff])", "", s)
    s = re.sub(r"(?<=[^\w\u4e00-\u9fff])\s+", "", s)
    return s.strip()


def _merge_same_row(lines):
    """把 y 中心差小于 min(h1, h2) * 0.55 的同一行文字碎片按 x 排序合并。"""
    items = []
    for ln in lines or ():
        txt = str(ln.get("text") or "").strip()
        if not txt:
            continue
        x = float(ln.get("x", 0.0))
        y = float(ln.get("y", 0.0))
        w = float(ln.get("w", 0.0))
        h = max(1.0, float(ln.get("h", 1.0)))
        items.append({"x": x, "y": y, "w": w, "h": h, "text": txt})
    if not items:
        return []
    items.sort(key=lambda r: (r["y"] + r["h"] * 0.5, r["x"]))

    rows = []
    for it in items:
        cy = it["y"] + it["h"] * 0.5
        placed = False
        for row in rows:
            rcy = row["y"] + row["h"] * 0.5
            if abs(cy - rcy) < 0.55 * min(it["h"], row["h"]):
                row["parts"].append(it)
                nx0 = min(row["x"], it["x"])
                ny0 = min(row["y"], it["y"])
                nx1 = max(row["x"] + row["w"], it["x"] + it["w"])
                ny1 = max(row["y"] + row["h"], it["y"] + it["h"])
                row["x"], row["y"], row["w"], row["h"] = nx0, ny0, nx1 - nx0, ny1 - ny0
                placed = True
                break
        if not placed:
            rows.append({
                "x": it["x"], "y": it["y"], "w": it["w"], "h": it["h"],
                "parts": [it],
            })

    out = []
    for row in rows:
        row["parts"].sort(key=lambda p: p["x"])
        out.append({
            "x": row["x"],
            "y": row["y"],
            "w": row["w"],
            "h": row["h"],
            "text": " ".join(p["text"] for p in row["parts"]).strip(),
            "parts": row["parts"],
        })
    out.sort(key=lambda r: r["y"])
    return out


def _find_btn_center(row, keyword):
    """在合并行里定位包含 keyword 的按钮中心坐标。"""
    for p in row.get("parts") or ():
        if keyword in re.sub(r"\s+", "", p["text"]):
            return (int(round(p["x"] + p["w"] * 0.5)), int(round(p["y"] + p["h"] * 0.5)))
    compact = re.sub(r"\s+", "", row.get("text") or "")
    idx = compact.find(keyword)
    if idx < 0:
        return None
    frac = (idx + len(keyword) * 0.5) / max(1, len(compact))
    return (
        int(round(row["x"] + row["w"] * frac)),
        int(round(row["y"] + row["h"] * 0.5)),
    )


def parse_exam_panel(lines, img_w, img_h):
    """解析科举面板 OCR 行，提取题干、选项列表、下一题按钮与交卷标志。

    返回 dict:
      {
        "question": str,
        "options": [{"text", "raw", "cx", "cy", "x", "y", "w", "h"}, ...],
        "next_btn": (cx, cy) | None,
        "has_submit": bool,
        "q_rect": (x, y, w, h) | None,
      }
    """
    rows = _merge_same_row(lines)
    if not rows:
        return {
            "question": "", "options": [], "next_btn": None,
            "has_submit": False, "q_rect": None,
        }

    top_limit = 0.0
    next_btn = None
    has_submit = False
    is_last_question = False
    opt_bottom = float(img_h)

    for row in rows:
        compact = re.sub(r"\s+", "", row["text"])
        if "题目选择" in compact or "剩余时间" in compact:
            top_limit = max(top_limit, row["y"] + row["h"])
        if "上一题" in compact or "下一题" in compact:
            opt_bottom = min(opt_bottom, row["y"])
        if "下一题" in compact and next_btn is None:
            next_btn = _find_btn_center(row, "下一题")
        if "交卷" in compact:
            has_submit = True
            opt_bottom = min(opt_bottom, row["y"])
        if any(k in compact for k in ("第一十题", "第十题", "第10题")):
            is_last_question = True

    # 选出题干锚点行
    scored = []
    for i, row in enumerate(rows):
        if top_limit and row["y"] < top_limit - 2:
            continue
        if row["y"] >= opt_bottom - 2:
            continue
        compact = re.sub(r"\s+", "", row["text"])
        if len(compact) < 4:
            continue
        if any(w in compact for w in _SKIP_OPT_WORDS):
            continue
        has_q = ("？" in compact) or ("?" in compact)
        has_type = bool(_Q_TYPE_RE.search(compact))
        long_cn = len(compact) >= 12 and bool(re.search(r"[\u4e00-\u9fff]", compact))
        if not (has_q or has_type or long_cn):
            continue
        s = 0.0
        if has_type:
            s += 8.0
        if has_q:
            s += 6.0
        s += min(len(compact), 40) / 8.0
        cy_ratio = (row["y"] + row["h"] * 0.5) / max(1.0, float(img_h))
        if 0.05 <= cy_ratio <= 0.72:
            s += 2.5
        s -= cy_ratio * 2.0
        scored.append((s, i))

    if not scored:
        return {
            "question": "", "options": [], "next_btn": next_btn,
            "has_submit": has_submit, "q_rect": None,
        }

    scored.sort(key=lambda t: -t[0])
    anchor_idx = scored[0][1]
    anchor = rows[anchor_idx]
    q_rows = [anchor]
    used_idx = {anchor_idx}
    qh = max(8.0, anchor["h"])
    qx0, qy0 = anchor["x"], anchor["y"]
    qx1, qy1 = anchor["x"] + anchor["w"], anchor["y"] + anchor["h"]

    # 合并紧邻的题干折行（如长题干换到第二行）
    for i in range(anchor_idx + 1, len(rows)):
        r = rows[i]
        if r["y"] >= opt_bottom - 2:
            break
        compact = re.sub(r"\s+", "", r["text"])
        if any(w in compact for w in _SKIP_OPT_WORDS):
            continue
        gap = r["y"] - qy1
        if gap > qh * 1.15:
            break
        # 选项通常是左对齐短行，且不含题干常见标点；折行题干往往与锚点左沿接近或更宽
        anchor_has_end = ("？" in anchor["text"]) or ("?" in anchor["text"]) or ("。" in anchor["text"])
        if anchor_has_end and len(compact) <= 14:
            break
        q_rows.append(r)
        used_idx.add(i)
        qx0 = min(qx0, r["x"])
        qx1 = max(qx1, r["x"] + r["w"])
        qy1 = max(qy1, r["y"] + r["h"])
        if ("？" in r["text"]) or ("?" in r["text"]) or ("。" in r["text"]):
            break

    q_raw = " ".join(r["text"] for r in q_rows)
    question = _clean_question_text(q_raw)
    q_rect = (int(qx0), int(qy0), int(qx1 - qx0), int(qy1 - qy0))

    options = []
    for i, r in enumerate(rows):
        if i in used_idx:
            continue
        if r["y"] < qy1 - 2 or r["y"] >= opt_bottom - 2:
            continue
        # 科举选项都与题干左对齐（略右偏圆圈宽度）；过滤面板右侧游戏场景里的玩家名/NPC名
        if r["x"] > qx0 + max(180.0, qh * 10.0) or r["x"] < qx0 - max(80.0, qh * 4.0):
            continue
        compact = re.sub(r"\s+", "", r["text"])
        if any(w in compact for w in _SKIP_OPT_WORDS):
            continue
        clean = _clean_opt_text(r["text"])
        if not clean:
            continue
        # 避免把纯标点或单数字噪点当成选项
        if re.fullmatch(r"[\d\W_]+", clean):
            continue
        if options:
            prev_o = options[-1]
            # 防止把面板底边外面的聊天栏乱码（如「综合/最近/目标列表」）误收进选项
            if (r["y"] - (prev_o["y"] + prev_o["h"])) > max(120.0, qh * 6.0):
                break
        options.append({
            "text": clean,
            "raw": r["text"],
            "cx": int(round(r["x"] + r["w"] * 0.5)),
            "cy": int(round(r["y"] + r["h"] * 0.5)),
            "x": int(round(r["x"])),
            "y": int(round(r["y"])),
            "w": int(round(r["w"])),
            "h": int(round(r["h"])),
        })

    return {
        "question": question,
        "options": options,
        "next_btn": next_btn,
        "has_submit": has_submit,
        "is_last_question": is_last_question,
        "q_rect": q_rect,
    }


def find_next_button_by_color(img, q_rect=None, options=None):
    """青绿按钮色块定位兜底：当 OCR 没认出底栏白字「上一题 / 下一题」时使用。

    仅在同时检测到 >= 2 个等高并排青绿按钮时返回最右侧按钮中心（下一题）；
    否则返回 None（绝不误点单个「交卷」按钮）。
    """
    if img is None or img.isNull():
        return None
    try:
        import numpy as np
    except Exception:
        return None

    rgb = img.convertToFormat(QImage.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    if w < 160 or h < 160:
        return None
    bpl = rgb.bytesPerLine()
    ptr = rgb.constBits()
    arr = np.frombuffer(ptr, dtype=np.uint8).reshape(h, bpl)[:, :w * 3].reshape(h, w, 3)

    # 直接从题干下方开始扫青绿按钮带（选项区无青绿大按钮，避免底部杂字推偏 y_start）
    if q_rect:
        y_start = int(q_rect[1] + q_rect[3]) + 20
    elif options:
        y_start = max(int(o["y"] + o["h"]) for o in options) + 12
    else:
        y_start = int(h * 0.4)
    y_start = max(0, min(y_start, h - 10))

    # 输入图已是科举面板或左半 ROI，不再用短题干 q_rect 截断右侧「下一题」按钮
    x_start = 0
    x_end = w

    sub = arr[y_start:h, x_start:x_end, :]
    r = sub[:, :, 0].astype(np.int16)
    g = sub[:, :, 1].astype(np.int16)
    b = sub[:, :, 2].astype(np.int16)
    # 收紧青绿按钮掩码，彻底分离面板深青灰底边
    mask = (
        (g > r + 24) & (b > r + 20)
        & (g >= 90) & (g <= 155)
        & (b >= 90) & (b <= 155)
        & (r >= 40) & (r <= 105)
    )

    # 行投影找连续青绿按钮带（取最上方一条清晰按钮带，避开底栏杂色）
    row_cnt = mask.sum(axis=1)
    active = row_cnt >= 60
    bands = []
    start = None
    for y, flag in enumerate(active):
        if flag and start is None:
            start = y
        elif not flag and start is not None:
            bh = y - start
            if 14 <= bh <= 120:
                bands.append((start, y))
            start = None
    if start is not None:
        bh = len(active) - start
        if 14 <= bh <= 120:
            bands.append((start, len(active)))

    for by0, by1 in bands:
        bh = by1 - by0
        col_cnt = mask[by0:by1, :].sum(axis=0)
        col_on = col_cnt >= max(4, int(bh * 0.4))
        segs = []
        s = None
        for x, flag in enumerate(col_on):
            if flag and s is None:
                s = x
            elif not flag and s is not None:
                segs.append((s, x))
                s = None
        if s is not None:
            segs.append((s, len(col_on)))
        # 合并间隔 <= 18px 的列段（跨越按钮内白色文字笔画）
        merged = []
        for x0, x1 in segs:
            if merged and x0 - merged[-1][1] <= 18:
                merged[-1] = (merged[-1][0], x1)
            else:
                merged.append((x0, x1))
        btns = [(x0, x1) for x0, x1 in merged if (x1 - x0) >= 55]
        if len(btns) >= 2:
            rx0, rx1 = btns[-1]
            abs_x0 = x_start + rx0
            abs_x1 = x_start + rx1
            abs_y0 = y_start + by0
            abs_y1 = y_start + by1
            # 双保险：离线 OcrRec 2ms 核验右侧青绿按钮文字，见到「交卷」绝不返回坐标
            btn_txt = _verify_button_text(img, abs_x0, abs_y0, abs_x1, abs_y1)
            if "交卷" in btn_txt or "提交" in btn_txt:
                return None
            cx = int(round((abs_x0 + abs_x1) * 0.5))
            cy = int(round((abs_y0 + abs_y1) * 0.5))
            return (cx, cy)
    return None


def detect_panel_rect(lines, img_w, img_h, next_btn=None):
    """根据题干行、抬头与上一题/下一题按钮行，估算整个科举面板包围盒。"""
    parsed = parse_exam_panel(lines, img_w, img_h)
    q_rect = parsed.get("q_rect")
    if not q_rect:
        return None
    x0, y0, qw, qh = q_rect
    x1 = x0 + qw
    y1 = y0 + qh

    rows = _merge_same_row(lines)
    for row in rows:
        compact = re.sub(r"\s+", "", row["text"])
        if any(k in compact for k in ("题目选择", "剩余时间", "上一题", "下一题", "交卷")):
            x0 = min(x0, row["x"])
            y0 = min(y0, row["y"])
            x1 = max(x1, row["x"] + row["w"])
            y1 = max(y1, row["y"] + row["h"])
    for opt in parsed.get("options") or ():
        x0 = min(x0, opt["x"])
        x1 = max(x1, opt["x"] + opt["w"])
        y1 = max(y1, opt["y"] + opt["h"])

    if next_btn is not None:
        nx, ny = next_btn
        x1 = max(x1, nx + 110)
        y1 = max(y1, ny + 45)

    pad_x = max(60, int((x1 - x0) * 0.12))
    pad_top = max(36, int(qh * 1.4))
    has_btn_row = (next_btn is not None) or any(
        any(k in re.sub(r"\s+", "", row["text"]) for k in ("上一题", "下一题", "交卷"))
        for row in rows
    )
    pad_bot = max(48, int(qh * 1.6)) if has_btn_row else max(220, int((y1 - y0) * 0.55))
    rx0 = max(0, int(x0 - pad_x))
    ry0 = max(0, int(y0 - pad_top))
    rx1 = min(int(img_w), int(x1 + pad_x))
    ry1 = min(int(img_h), int(y1 + pad_bot))
    # 防止短题干+短选项（如「是/否」）把右侧「下一题」按钮裁出面板外
    min_w = int((ry1 - ry0) * 1.15)
    if rx1 - rx0 < min_w:
        rx1 = min(int(img_w), rx0 + min_w)
    if rx1 - rx0 < 120 or ry1 - ry0 < 120:
        return None
    return (rx0, ry0, rx1 - rx0, ry1 - ry0)


def _norm_cmp(s: str) -> str:
    return re.sub(r"[\s，。、；：！？\"'“”‘’（）()·.,!?;:]", "", str(s or "")).lower()


def _match_single(options, target, used=None):
    """在 options 中匹配单个目标答案文本，返回选项下标或 None。"""
    used = used or set()
    tn = _norm_cmp(target)
    if not tn:
        return None

    # 1. 完全相等
    for i, opt in enumerate(options):
        if i in used:
            continue
        if _norm_cmp(opt.get("text")) == tn:
            return i

    # 2a. 单字答案容错：OCR 把单选圆圈连带认出 1~2 个噪点字时，
    # 仅在短选项（<=3字）中**唯一**包含该单字时命中，避免多选项误点。
    if len(tn) == 1:
        single_hits = []
        for i, opt in enumerate(options):
            if i in used:
                continue
            on = _norm_cmp(opt.get("text"))
            if on and len(on) <= 3 and tn in on:
                single_hits.append(i)
        if len(single_hits) == 1:
            return single_hits[0]

    # 2b. 子串包含（2 字及以上）
    if len(tn) >= 2:
        sub_hits = []
        for i, opt in enumerate(options):
            if i in used:
                continue
            on = _norm_cmp(opt.get("text"))
            if not on:
                continue
            if tn in on or (len(on) >= 2 and on in tn):
                diff = abs(len(on) - len(tn))
                sub_hits.append((diff, i))
        if sub_hits:
            sub_hits.sort(key=lambda t: t[0])
            return sub_hits[0][1]

    # 3. 相似度 >= 0.72
    best_score, best_idx = 0.0, None
    for i, opt in enumerate(options):
        if i in used:
            continue
        on = _norm_cmp(opt.get("text"))
        if not on:
            continue
        sc = difflib.SequenceMatcher(None, tn, on).ratio()
        if sc > best_score:
            best_score, best_idx = sc, i
    if best_idx is not None and best_score >= 0.72:
        return best_idx
    return None


def match_answer_options(options, answer, index=None):
    """将题库答案匹配为待点击坐标列表 [(cx, cy, opt_text), ...]。

    无法可靠匹配时返回 []，绝不乱点。
    """
    if not options:
        return []
    ans = str(answer or "").strip()

    # 判断是否多选 / 排序题
    parts = [p.strip() for p in re.split(r"[、，,→]+", ans) if p.strip()]
    if (index == -1 or len(parts) >= 2) and len(parts) >= 2:
        used = set()
        hits = []
        for part in parts:
            idx = _match_single(options, part, used=used)
            if idx is not None:
                used.add(idx)
                o = options[idx]
                hits.append((o["cx"], o["cy"], o["text"]))
        if len(hits) >= 2:
            return hits
        # 若只是答案本身带顿号但选项是合并在一起的整体文本，回落到单答案匹配

    # 单答案匹配
    idx = _match_single(options, ans)
    if idx is not None:
        o = options[idx]
        return [(o["cx"], o["cy"], o["text"])]

    # 单选索引兜底
    if index is not None and isinstance(index, int) and 0 <= index < len(options):
        o = options[index]
        return [(o["cx"], o["cy"], o["text"])]
    return []


def rescan_options_zoomed(img, q_rect, next_btn, ocr_lines_fn, zoom=2.5):
    """单字/小字选项首次未匹配时，裁剪题干下方选项区放大 2.5 倍二次 OCR。"""
    if img is None or img.isNull() or not q_rect or ocr_lines_fn is None:
        return []
    iw, ih = img.width(), img.height()
    qx, qy, qw, qh = q_rect
    qh = max(10, int(qh))
    cx0 = max(0, int(qx - qh * 1.5))
    cy0 = max(0, int(qy + qh + 2))
    cx1 = min(iw, int(qx + max(qw, qh * 22)))  # 覆盖短/长选项文本宽度
    if next_btn is not None:
        cy1 = min(ih, int(next_btn[1] - max(14, qh * 1.1)))
    else:
        cy1 = min(ih, int(cy0 + max(220, qh * 15)))
    cw, ch = cx1 - cx0, cy1 - cy0
    if cw < 40 or ch < 30:
        return []
    crop = img.copy(cx0, cy0, cw, ch)
    zw = max(1, int(round(cw * zoom)))
    zh = max(1, int(round(ch * zoom)))
    zoomed = crop.scaled(zw, zh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    try:
        z_lines = ocr_lines_fn(zoomed) or []
    except Exception:
        return []
    mapped = []
    for ln in z_lines:
        if not isinstance(ln, dict):
            continue
        txt = str(ln.get("text") or "").strip()
        if not txt:
            continue
        mapped.append({
            "text": txt,
            "x": cx0 + float(ln.get("x") or 0.0) / zoom,
            "y": cy0 + float(ln.get("y") or 0.0) / zoom,
            "w": float(ln.get("w") or 0.0) / zoom,
            "h": float(ln.get("h") or 0.0) / zoom,
        })
    rows = _merge_same_row(mapped)
    opts = []
    for r in rows:
        compact = re.sub(r"\s+", "", r["text"])
        if any(w in compact for w in _SKIP_OPT_WORDS):
            continue
        clean = _clean_opt_text(r["text"])
        if not clean or re.fullmatch(r"[\d\W_]+", clean):
            continue
        opts.append({
            "text": clean,
            "raw": r["text"],
            "cx": int(round(r["x"] + r["w"] * 0.5)),
            "cy": int(round(r["y"] + r["h"] * 0.5)),
            "x": int(round(r["x"])),
            "y": int(round(r["y"])),
            "w": int(round(r["w"])),
            "h": int(round(r["h"])),
        })
    return opts


class ExamAutoWorker(QThread):
    """后台自动科举答题线程：识别题目 → 查题库 → DD 虚拟鼠标点击选项 → 点下一题。"""

    progress = Signal(str)
    answered = Signal(str, list, str)
    overlay_marks = Signal(object, object)
    finished_run = Signal(bool, str)

    def __init__(
        self,
        lookup_fn,
        ocr_lines_fn,
        grab_screen_fn,
        delay_click=0.35,
        delay_next=0.55,
        max_questions=30,
        parent=None,
    ):
        super().__init__(parent)
        self.lookup_fn = lookup_fn
        self.ocr_lines_fn = ocr_lines_fn
        self.grab_screen_fn = grab_screen_fn
        self.delay_click = max(0.1, float(delay_click))
        self.delay_next = max(0.2, float(delay_next))
        self.max_questions = max(1, int(max_questions))
        self.should_stop = False

    def stop(self):
        self.should_stop = True

    def _aborted(self):
        if self.should_stop:
            return "已手动停止"
        if piano_tool.esc_pressed():
            return "按了 ESC，已停止自动答题"
        return ""

    def _sleep_check(self, sec):
        end = time.monotonic() + max(0.0, sec)
        while time.monotonic() < end:
            why = self._aborted()
            if why:
                return why
            time.sleep(0.04)
        return ""

    def _fg_is_jx3(self):
        _hwnd, pid, _title = piano_tool.foreground_info()
        return pid in piano_tool.jx3_pids()

    def run(self):
        try:
            # 1. 3 秒倒计时让用户切回游戏窗口
            for left in (3, 2, 1):
                why = self._aborted()
                if why:
                    self.finished_run.emit(False, why)
                    return
                self.progress.emit(f"⏰ {left} 秒后开始自动答题，请切到游戏科举窗口（ESC 可停）…")
                why = self._sleep_check(1.0)
                if why:
                    self.finished_run.emit(False, why)
                    return

            if not self._fg_is_jx3():
                self.finished_run.emit(False, "前台不是剑三游戏窗口，已取消自动答题")
                return

            try:
                mouse = piano_tool.DDMouse()
            except Exception as exc:
                self.finished_run.emit(False, f"DD 虚拟鼠标不可用：{exc}")
                return

            panel_rect = None
            last_norm = ""
            done_count = 0

            for _step in range(self.max_questions):
                why = self._aborted()
                if why:
                    self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                    return
                if not self._fg_is_jx3():
                    self.finished_run.emit(False, f"已切离游戏窗口，自动停止（已答 {done_count} 题）")
                    return

                # 翻页后可能还在刷新文字：若题干未变则最多重试 2.5 秒
                parsed = None
                cur_norm = ""
                ox = oy = 0
                scale = 1.0
                retry_deadline = time.monotonic() + 2.5
                while True:
                    why = self._aborted()
                    if why:
                        self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                        return
                    img, ox, oy, scale = self.grab_screen_fn(panel_rect)
                    if img is None or img.isNull():
                        self.finished_run.emit(False, "抓不到游戏画面，请检查是否全屏独占")
                        return
                    if panel_rect is None:
                        # 1) 优先用 ~1ms 纯视觉色块精准锁定整个科举框
                        vis = locate_exam_panel_visual(img)
                        if vis is not None:
                            vx, vy, vw, vh = vis
                            roi_img = img.copy(vx, vy, vw, vh)
                            try:
                                roi_lines = self.ocr_lines_fn(roi_img)
                            except Exception:
                                roi_lines = []
                            roi_parsed = parse_exam_panel(roi_lines, roi_img.width(), roi_img.height())
                            if roi_parsed.get("question"):
                                img = roi_img
                                ox = ox + vx * scale
                                oy = oy + vy * scale
                                lines = roi_lines
                                parsed = roi_parsed
                                panel_rect = vis
                        # 2) 纯视觉未命中时，优先扫左侧固定区域避开右侧干扰
                        if panel_rect is None:
                            fw, fh = img.width(), img.height()
                            rx = 0
                            ry = int(fh * 0.08)
                            rw = int(fw * 0.46)
                            rh = int(fh * 0.56)
                            roi_img = img.copy(rx, ry, rw, rh)
                            try:
                                roi_lines = self.ocr_lines_fn(roi_img)
                            except Exception:
                                roi_lines = []
                            roi_parsed = parse_exam_panel(roi_lines, roi_img.width(), roi_img.height())
                            if roi_parsed.get("question"):
                                img = roi_img
                                ox = ox + rx * scale
                                oy = oy + ry * scale
                                lines = roi_lines
                                parsed = roi_parsed
                                nb = parsed.get("next_btn") or find_next_button_by_color(
                                    roi_img, parsed.get("q_rect"), parsed.get("options")
                                )
                                det = detect_panel_rect(roi_lines, roi_img.width(), roi_img.height(), next_btn=nb)
                                if det is not None:
                                    dx, dy, dw, dh = det
                                    panel_rect = (rx + dx, ry + dy, dw, dh)
                                else:
                                    panel_rect = (rx, ry, rw, rh)
                            else:
                                # 3) 异常分辨率或非全屏窗口回退全屏 OCR
                                try:
                                    lines = self.ocr_lines_fn(img)
                                except Exception as exc:
                                    self.finished_run.emit(False, f"识别失败：{exc}")
                                    return
                                parsed = parse_exam_panel(lines, img.width(), img.height())
                                nb = parsed.get("next_btn") or find_next_button_by_color(
                                    img, parsed.get("q_rect"), parsed.get("options")
                                )
                                det = detect_panel_rect(lines, img.width(), img.height(), next_btn=nb)
                                if det is not None:
                                    panel_rect = det
                    else:
                        try:
                            lines = self.ocr_lines_fn(img)
                        except Exception as exc:
                            self.finished_run.emit(False, f"识别失败：{exc}")
                            return
                        parsed = parse_exam_panel(lines, img.width(), img.height())
                    qtext = parsed.get("question") or ""
                    cur_norm = _norm_cmp(qtext)
                    if cur_norm and cur_norm != last_norm:
                        break
                    if last_norm == "" and not cur_norm:
                        self.finished_run.emit(False, "未在屏幕上识别到科举题目，请确认已打开科举界面")
                        return
                    if time.monotonic() >= retry_deadline:
                        if last_norm and cur_norm == last_norm:
                            self.finished_run.emit(True, f"已到最后一题或未翻页（共答 {done_count} 题），请检查后自行交卷")
                        else:
                            self.finished_run.emit(False, f"未识别到下一题（已答 {done_count} 题），请手动操作")
                        return
                    why = self._sleep_check(0.3)
                    if why:
                        self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                        return

                qtext = parsed["question"]
                self.progress.emit(f"正在查询第 {done_count + 1} 题…")
                items, source = self.lookup_fn(qtext)
                self.answered.emit(qtext, items or [], source or "题库")

                if not items:
                    self.finished_run.emit(False, f"题库未查到本题，已暂停请手动选择（已答 {done_count} 题）")
                    return

                first = items[0]
                hits = match_answer_options(
                    parsed.get("options") or [],
                    first.get("answer") or "",
                    first.get("index"),
                )
                if not hits and parsed.get("q_rect"):
                    # 单字/小字选项易被 1x OCR 漏认，局部裁剪选项区放大 2.5 倍重扫一次
                    retry_opts = rescan_options_zoomed(
                        img, parsed.get("q_rect"), parsed.get("next_btn"), self.ocr_lines_fn
                    )
                    if retry_opts:
                        hits = match_answer_options(
                            retry_opts,
                            first.get("answer") or "",
                            first.get("index"),
                        )
                        if hits:
                            parsed["options"] = retry_opts
                if not hits:
                    self.finished_run.emit(False, f"屏幕选项中未匹配到答案「{first.get('answer', '')}」，已暂停请手动选择")
                    return

                # 换算为物理屏幕坐标点击，并发射红框+红箭头叠加层信号
                def _to_px(lx, ly):
                    return (ox + lx * scale, oy + ly * scale)

                try:
                    opts_all = parsed.get("options") or []
                    opt_map = {o["text"]: o for o in opts_all}
                    radio_map = locate_radio_circle_centers(img, opts_all)
                    circles = []
                    for ai, (hx, hy, htxt) in enumerate(hits):
                        if htxt in radio_map:
                            circle_lx, circle_ly = radio_map[htxt]
                        else:
                            o = opt_map.get(htxt)
                            circle_lx = (o["x"] - o["h"] * 0.95) if o else (hx - 24)
                            circle_ly = hy
                        cx, cy = _to_px(circle_lx, circle_ly)
                        circles.append((cx, cy, ai + 1 if len(hits) > 1 else 0))
                    if panel_rect is not None:
                        pr = (ox, oy, img.width() * scale, img.height() * scale)
                        self.overlay_marks.emit(pr, circles)
                except Exception:
                    pass

                for hi, (hx, hy, htxt) in enumerate(hits):
                    why = self._aborted()
                    if why:
                        self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                        return
                    if not self._fg_is_jx3():
                        self.finished_run.emit(False, f"已切离游戏窗口，自动停止（已答 {done_count} 题）")
                        return
                    px, py = _to_px(hx, hy)
                    self.progress.emit(f"点击选项：{htxt}")
                    mouse.click(px, py)
                    if hi + 1 < len(hits):
                        why = self._sleep_check(0.18)
                        if why:
                            self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                            return

                done_count += 1
                last_norm = cur_norm

                why = self._sleep_check(self.delay_click)
                if why:
                    self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                    return

                if parsed.get("has_submit") or parsed.get("is_last_question"):
                    self.finished_run.emit(True, f"已到最后一题（共答 {done_count} 题），请核对后自行交卷")
                    return
                next_btn = parsed.get("next_btn")
                if not next_btn:
                    next_btn = find_next_button_by_color(
                        img, parsed.get("q_rect"), parsed.get("options")
                    )
                if not next_btn:
                    self.finished_run.emit(True, f"已完成本题（未见下一题按钮，共答 {done_count} 题），请核对后自行交卷")
                    return
                if not self._fg_is_jx3():
                    self.finished_run.emit(False, f"已切离游戏窗口，自动停止（已答 {done_count} 题）")
                    return
                nx, ny = _to_px(next_btn[0], next_btn[1])
                self.progress.emit(f"已答 {done_count} 题，切换下一题…")
                mouse.click(nx, ny)
                why = self._sleep_check(self.delay_next)
                if why:
                    self.finished_run.emit(False, f"{why}（已答 {done_count} 题）")
                    return

            self.finished_run.emit(True, f"已连续作答 {done_count} 题，已到达上限，请检查后自行交卷")
        except Exception as exc:
            self.finished_run.emit(False, f"自动答题异常：{type(exc).__name__}: {exc}")
