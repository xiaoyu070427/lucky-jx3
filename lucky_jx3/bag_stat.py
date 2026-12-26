"""茗伊背包统计：本机 bag_stat.v4.db 直读 + 魔盒物品图标懒加载。

数据源（只读、不加密）：
  <客户端>/interface/my#data/!all-users@zhcn_hd/userdata/role_statistics/bag_stat.v4.db
  表 OwnerInfo(ownerkey, ownername, servername, time)
     ItemInfo (tabtype, tabindex, tabsubindex, name, genre, quality, exist_type, desc)
     BagItems (ownerkey, ..., tabtype, tabindex, tabsubindex, bagcount, bankcount)
  由游戏内茗伊插件扫描角色背包/仓库后写入，游戏里更新过就是最新的。

物品图标（魔盒）：
  物品 sid = "{tabtype}_{tabindex}"（tabsubindex>=0 时补第三段）
  查 https://node.jx3box.com/item/{sid}?client=std 取 IconID
  图标 https://icon.jx3box.com/icon/{IconID}.png
  IconID 映射缓存在 %APPDATA%/JX3KeyMover/bag_meta.json，PNG 缓存在 bag_icons/ 下。
  其余逻辑全部本地，不花 JX3API 额度。
"""

import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QImage, QPixmap

try:
    from jcl_calc import _GAME_HINTS, data_rel, live_client_roots, server_tag
except Exception:                                   # noqa: BLE001
    _GAME_HINTS = []

    def server_tag(_s=""):
        return "@zhcn_hd"

    def data_rel(source="", filename="equip_stat.v4.db"):
        return os.path.join("interface", "my#data", "!all-users" + server_tag(source),
                            "userdata", "role_statistics", filename)

    def live_client_roots():
        return []


# ── 路径 ─────────────────────────────────────────────────────────────────────
def appdata_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JX3KeyMover")


def find_db(override=""):
    """定位茗伊全角色背包统计库 bag_stat.v4.db；找不到返回空串。

    override 允许是 .db 文件本身、游戏根、bin/zhcn_hd 或 ...\\zhcn_hd\\userdata，
    与 mingyi_money.find_role_stat 一样逐级上溯，并补相反服别兜底。
    """
    src = str(override or "")
    cands = []
    if override:
        if override.lower().endswith(".db"):
            cands.append(override)
        else:
            p = str(override)
            for _ in range(5):
                cands.append(os.path.join(p, data_rel(src, "bag_stat.v4.db")))
                nxt = os.path.dirname(p.rstrip("\\/"))
                if not nxt or nxt == p:
                    break
                p = nxt
            alt = "@zhcn_exp" if server_tag(src) == "@zhcn_hd" else "@zhcn_hd"
            cands.append(os.path.join(str(override), data_rel(alt, "bag_stat.v4.db")))
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, data_rel(hint, "bag_stat.v4.db")))
    for root in live_client_roots():
        cands.append(os.path.join(root, data_rel(root, "bag_stat.v4.db")))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


# ── 分类 ─────────────────────────────────────────────────────────────────────
CATS = ("全部", "任务", "装备", "药品", "材料", "书籍", "家具", "灰色", "限时")

GENRE_CN = {
    0: "装备", 1: "药品", 2: "任务/书卷", 3: "杂项/兑换", 4: "书籍", 5: "称号",
    7: "装备", 8: "礼盒/五彩石", 9: "钥匙", 10: "五行石", 11: "五彩石",
    12: "跟宠/坐骑", 13: "鱼类", 14: "食物", 15: "表情包", 17: "兵甲图谱",
    18: "外观/礼盒", 19: "表情动作书", 20: "家具", 21: "家具/摆件",
    22: "头顶表情", 24: "书卷/匣子", 27: "坐骑",
}

QUALITY_CN = {0: "灰色", 1: "白色", 2: "绿色", 3: "蓝色", 4: "紫色", 5: "橙色", 6: "红色"}


def item_cats(meta):
    """物品所属的快捷分类集合（与界面分类按钮对应）。"""
    try:
        g = int(meta.get("genre") or 0)
        q = int(meta.get("quality") or 0)
        e = int(meta.get("exist") or 0)
    except (TypeError, ValueError):
        g = q = e = 0
    cats = set()
    if g == 2 or e == 3:
        cats.add("任务")
    if g in (0, 7):
        cats.add("装备")
    if g in (1, 14):
        cats.add("药品")
    if g in (3, 8, 9, 10, 11, 13, 17, 18, 24):
        cats.add("材料")
    if g in (4, 19):
        cats.add("书籍")
    if g in (20, 21):
        cats.add("家具")
    if q == 0:
        cats.add("灰色")
    if e == 4:
        cats.add("限时")
    return cats


def sid_of(key):
    """茗伊 ItemInfo 主键 → 魔盒物品 id（两段/三段）。"""
    tt, ti, ts = key
    if ts is not None and int(ts) >= 0:
        return "%d_%d_%d" % (int(tt), int(ti), int(ts))
    return "%d_%d" % (int(tt), int(ti))


# ── 读库 ─────────────────────────────────────────────────────────────────────
def _ro_uri(path):
    p = os.path.abspath(path).replace("\\", "/")
    return "file:" + urllib.parse.quote(p, safe="/:") + "?mode=ro"


def load_db(path):
    """读取 bag_stat.v4.db → {ok, error, path, mtime, owners, items, hold, wear, strength}。

    hold[owner][key] = (背包数, 仓库数)——背包只算 2xx 容器，仓库算 3xx/4xx；
    wear[owner][key] = 身上装备数（boxtype 100~103，4 套装备方案）单独放，
    由界面「隐藏身上装备」/「全部·背包·仓库」决定是否计入。
    """
    out = {"ok": False, "error": "", "path": str(path or ""), "mtime": 0.0,
           "owners": [], "items": {}, "hold": {}, "wear": {}, "strength": {}}
    if not path or not os.path.isfile(path):
        out["error"] = "未找到茗伊背包统计库 bag_stat.v4.db（先在游戏里打开茗伊并扫描背包）"
        return out
    try:
        out["mtime"] = os.path.getmtime(path)
        con = sqlite3.connect(_ro_uri(path), uri=True, timeout=4.0)
        try:
            cur = con.cursor()
            owners = []
            for key, nm, srv, tm in cur.execute(
                    "select ownerkey, ownername, servername, time from OwnerInfo"):
                owners.append({"key": str(key), "name": str(nm or ""),
                               "server": str(srv or ""), "time": int(tm or 0)})
            owners.sort(key=lambda o: (-o["time"], o["name"]))
            items = {}
            for tt, ti, ts, nm, genre, q, et in cur.execute(
                    "select tabtype, tabindex, tabsubindex, name, genre, quality,"
                    " exist_type from ItemInfo"):
                items[(int(tt), int(ti), int(ts))] = {
                    "name": str(nm or ""), "genre": int(genre or 0),
                    "quality": int(q or 0), "exist": int(et or 0)}
            hold = {}
            wear = {}
            strength = {}
            for ok, tt, ti, ts, wr, bg, bk, st in cur.execute(
                    "select ownerkey, tabtype, tabindex, tabsubindex,"
                    " sum(case when boxtype<200 then bagcount else 0 end),"
                    " sum(case when boxtype>=200 and boxtype<300 then bagcount else 0 end),"
                    " sum(case when boxtype>=300 then bankcount else 0 end),"
                    " max(strength) from BagItems"
                    " group by ownerkey, tabtype, tabindex, tabsubindex"):
                key = (int(tt), int(ti), int(ts))
                ok = str(ok)
                wr, bg, bk = int(wr or 0), int(bg or 0), int(bk or 0)
                if bg or bk:
                    hold.setdefault(ok, {})[key] = (bg, bk)
                if wr:
                    wear.setdefault(ok, {})[key] = wr
                if st:
                    strength.setdefault(ok, {})[key] = int(st)
        finally:
            con.close()
        out.update(ok=True, owners=owners, items=items, hold=hold,
                   wear=wear, strength=strength)
    except Exception as e:                          # noqa: BLE001
        out["error"] = "读取茗伊背包统计失败：%s" % e
    return out


# 游戏物品描述是伪 XML：<Text>text="…" font=60 r=255 g=165 b=0 </Text><image …>；
# text= 在标签的 > 之后；换行在标记里写成「反斜杠 + 换行」或字面 \n，统一反转义。
_TEXT_TAG_RE = re.compile(
    r'(?is)<text[^>]*?>\s*text="((?:\\.|[^"\\])*)"([^>]*?)</text>')
_RGB_RE = re.compile(r'\br=(\d+)\s+g=(\d+)\s+b=(\d+)')
_FONT_RE = re.compile(r'\bfont=(\d+)')


def _unescape_desc(s):
    s = str(s or "")
    s = s.replace("\\\r\n", "\n").replace("\\\n", "\n")
    s = s.replace("\\\t", " ").replace("\\\r", "\r")
    s = s.replace("\\n", "\n").replace("\\t", " ").replace('\\"', '"')
    s = s.replace("\\\\", "\\")
    return s


def desc_plain(s):
    """把游戏物品描述标记（<Text>text="...">）转成普通文本。"""
    s = str(s or "")
    if not s:
        return ""
    if "<" in s and "text=" in s.lower():
        parts = [_unescape_desc(m.group(1)) for m in _TEXT_TAG_RE.finditer(s)]
        if parts:
            s = "".join(parts)
        else:
            s = re.sub(r"(?is)<[^>]*>", "", _unescape_desc(s))
    else:
        s = _unescape_desc(s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{2,}", "\n", s)
    return s.strip()


def rich_lines(raw):
    """解析物品详情 → [[(text, rgb, font), ...], ...]（每行若干着色片段）。

    rgb 为 (r, g, b) 或 None（无显式颜色，按 font 语义上色）；font 为 int 或 None。
    支持 <Text>text="…" font=.. r=.. g=.. b=..> 标记，也兼容 ItemInfo.desc 纯文本。
    """
    s = str(raw or "")
    if not s.strip():
        return []
    lines = [[]]
    found = False
    if "<" in s and "text=" in s.lower():
        for m in _TEXT_TAG_RE.finditer(s):
            found = True
            txt = _unescape_desc(m.group(1))
            attrs = m.group(2) or ""
            col = _RGB_RE.search(attrs)
            rgb = ((int(col.group(1)), int(col.group(2)), int(col.group(3)))
                   if col else None)
            f = _FONT_RE.search(attrs)
            font = int(f.group(1)) if f else None
            for j, part in enumerate(txt.split("\n")):
                if j > 0:
                    lines.append([])
                if part.strip():
                    lines[-1].append((part, rgb, font))
    if not found:
        for ln in _unescape_desc(s).split("\n"):
            if ln.strip():
                lines.append([(ln, None, None)])
    return [ln for ln in lines if ln and "".join(x[0] for x in ln).strip()]


def read_rich(path, key, timeout=3.0):
    """取物品详情原文：优先带颜色标记的 BagItems.desc，兜底 ItemInfo.desc。"""
    try:
        con = sqlite3.connect(_ro_uri(path), uri=True, timeout=timeout)
        try:
            k = tuple(key)
            row = con.execute(
                "select desc from BagItems where tabtype=? and tabindex=?"
                " and tabsubindex=? and desc<>'' order by length(desc) desc limit 1",
                k).fetchone()
            if row and str(row[0] or "").strip():
                return str(row[0])
            row = con.execute(
                "select desc from ItemInfo where tabtype=? and tabindex=?"
                " and tabsubindex=?", k).fetchone()
            return str(row[0] or "") if row else ""
        finally:
            con.close()
    except Exception:                               # noqa: BLE001
        return ""


SCOPES = ("all", "bag", "bank")


def aggregate(data, owner_keys, *, cat="全部", query="", scope="all",
              hide_wear=True):
    """合并所选角色的数量，按位置口径/分类/搜索过滤，返回排序后的条目列表。

    scope: all=全部（背包+仓库，hide_wear=False 时再加身上装备）
           bag=只算背包  bank=只算仓库
    hide_wear: True 时身上装备完全不计入（也不出现在「全部」里）。
    返回条目的 bag/bank/wear 是当前口径下的有效数量，total 为其和。
    """
    items = data.get("items") or {}
    hold = data.get("hold") or {}
    wear_map = data.get("wear") or {}
    scope = str(scope or "all").lower()
    if scope not in SCOPES:
        scope = "all"
    hide_wear = bool(hide_wear)
    agg = {}
    for ok in list(owner_keys or ()):
        h = hold.get(ok) or {}
        w = wear_map.get(ok) or {}
        keys = set(h)
        if scope == "all" and not hide_wear:
            keys |= set(w)
        for k in keys:
            rec = h.get(k) or (0, 0)
            bg = int(rec[0] or 0)
            bk = int(rec[1] or 0)
            if scope == "bag":
                eb, ek, ew = bg, 0, 0
            elif scope == "bank":
                eb, ek, ew = 0, bk, 0
            else:
                eb, ek = bg, bk
                ew = 0 if hide_wear else int(w.get(k) or 0)
            n = eb + ek + ew
            if n <= 0:
                continue
            cur = agg.get(k)
            if cur is None:
                agg[k] = [eb, ek, ew]
            else:
                cur[0] += eb
                cur[1] += ek
                cur[2] += ew
    q = str(query or "").strip().lower()
    out = []
    for k, (eb, ek, ew) in agg.items():
        meta = items.get(k)
        if meta is None:
            meta = {"name": "未知物品(%s)" % sid_of(k), "genre": 0,
                    "quality": 0, "exist": 0}
        nm = meta.get("name") or ""
        if q and q not in nm.lower():
            continue
        if cat and cat != "全部" and cat not in item_cats(meta):
            continue
        out.append({
            "key": k, "sid": sid_of(k), "name": nm,
            "bag": eb, "bank": ek, "wear": ew, "total": eb + ek + ew,
            "quality": int(meta.get("quality") or 0),
            "genre": int(meta.get("genre") or 0),
            "exist": int(meta.get("exist") or 0),
        })
    # 品质高的在前；同品质数量多的在前；再按名称稳定排序
    out.sort(key=lambda e: (-e["quality"], -e["total"], e["name"]))
    return out


# ── 魔盒图标懒加载 ───────────────────────────────────────────────────────────
_ITEM_API = "https://node.jx3box.com/item/%s?client=std"
_ICON_CDN = "https://icon.jx3box.com/icon/%d.png"
_OPENER = None
_OPENER_LOCK = threading.Lock()


def _opener():
    """模块级 opener 单例（别每请求 build_opener）。"""
    global _OPENER
    if _OPENER is None:
        with _OPENER_LOCK:
            if _OPENER is None:
                _OPENER = urllib.request.build_opener()
    return _OPENER


def _http_get(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with _opener().open(req, timeout=timeout) as resp:
        return resp.read()


class _IconQueue:
    """后进先出队列（最后请求的可见格优先），带停止标记。"""

    def __init__(self):
        self._items = []
        self._seen = set()
        self._cv = threading.Condition()
        self._stop = False

    def push(self, sid):
        with self._cv:
            if self._stop or sid in self._seen:
                return
            self._seen.add(sid)
            self._items.append(sid)
            self._cv.notify()

    def pop(self, timeout=0.4):
        with self._cv:
            if not self._items and not self._stop:
                self._cv.wait(timeout)
            if self._items:
                sid = self._items.pop()
                self._seen.discard(sid)
                return sid
            return ""

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify_all()


class _BagIconWorker(QThread):
    """后台下载线程：解析魔盒 IconID → 下载 PNG（磁盘缓存）。只回传 PNG 字节，
    QImage/QPixmap 转换全部留在 GUI 线程，避免跨线程碰 Qt 图像对象。"""

    def __init__(self, loader, parent=None):
        super().__init__(parent)
        self._loader = loader
        self._stop_evt = threading.Event()

    def stop(self):
        self._stop_evt.set()

    def run(self):
        ld = self._loader
        while not self._stop_evt.is_set() and not self.isInterruptionRequested():
            sid = ld._queue.pop(0.4)
            if not sid:
                continue
            try:
                blob = ld._load_one(sid)
            except Exception:                       # noqa: BLE001
                blob = b""
            if self._stop_evt.is_set() or self.isInterruptionRequested():
                break
            ld._finish(sid, blob)


class BagIconLoader(QObject):
    """背包物品图标加载器：4 并发 + LIFO 可见优先 + 内存/磁盘缓存。"""

    got = Signal(str)          # sid 的图标已就绪（或确认无图标）
    WORKERS = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        base = appdata_dir()
        self._meta_path = os.path.join(base, "bag_meta.json")
        self._icon_dir = os.path.join(base, "bag_icons")
        self._meta = {}
        try:
            with open(self._meta_path, encoding="utf-8") as f:
                self._meta = json.load(f) or {}
        except Exception:                           # noqa: BLE001
            self._meta = {}
        self._lock = threading.Lock()
        self._queue = _IconQueue()
        self._blobs = {}       # sid -> PNG bytes（等 GUI 线程转 QPixmap）
        self._pix = {}         # sid -> QPixmap（仅 GUI 线程读写）
        self._failed = set()
        self._busy = set()
        self._workers = []
        self._stopped = False
        for _ in range(self.WORKERS):
            w = _BagIconWorker(self, self)
            w.start()
            self._workers.append(w)

    # ── 后台线程侧 ──
    def _save_meta_locked(self):
        try:
            os.makedirs(os.path.dirname(self._meta_path), exist_ok=True)
            tmp = self._meta_path + ".%d.tmp" % threading.get_ident()
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._meta, f, ensure_ascii=False)
            os.replace(tmp, self._meta_path)
        except OSError:
            pass

    def _load_one(self, sid):
        with self._lock:
            m = self._meta.get(sid)
        ic = 0
        fresh = False
        if isinstance(m, dict):
            ic = int(m.get("ic") or 0)
            t = float(m.get("t") or 0)
            fresh = bool(ic) or (time.time() - t < 86400)
        if not fresh:
            ic = 0
            fail = False
            try:
                raw = _http_get(_ITEM_API % sid, timeout=8)
                j = json.loads(raw.decode("utf-8", "ignore"))
                it = (j.get("data") or {}).get("item") or {}
                ic = int(it.get("IconID") or 0)
            except Exception:                       # noqa: BLE001
                fail = True
            with self._lock:
                if not fail:    # 网络成功即落盘（含「查无此物」的 ic=0，24 小时后重试）
                    self._meta[sid] = {"ic": ic, "t": int(time.time())}
                    self._save_meta_locked()
        if ic <= 0:
            return b""
        p = os.path.join(self._icon_dir, "%d.png" % ic)
        try:
            with open(p, "rb") as f:
                b = f.read()
            if b[:4] == b"\x89PNG":
                return b
        except OSError:
            pass
        try:
            b = _http_get(_ICON_CDN % ic, timeout=10)
        except Exception:                           # noqa: BLE001
            return b""
        if b[:4] == b"\x89PNG":
            try:
                os.makedirs(self._icon_dir, exist_ok=True)
                tmp = p + ".%d.tmp" % threading.get_ident()
                with open(tmp, "wb") as f:
                    f.write(b)
                os.replace(tmp, p)
            except OSError:
                pass
            return b
        return b""

    def _finish(self, sid, blob):
        with self._lock:
            self._busy.discard(sid)
            if blob:
                self._blobs[sid] = blob
            else:
                self._failed.add(sid)
        try:
            self.got.emit(sid)
        except RuntimeError:
            pass

    # ── GUI 线程侧 ──
    def request(self, sid):
        sid = str(sid or "")
        if not sid or self._stopped:
            return
        with self._lock:
            if (sid in self._pix or sid in self._blobs
                    or sid in self._failed or sid in self._busy):
                return
            self._busy.add(sid)
        self._queue.push(sid)

    def get_pixmap(self, sid):
        """取图标 QPixmap；未就绪返回 None 并自动排队下载（仅 GUI 线程调用）。"""
        sid = str(sid or "")
        if not sid:
            return None
        pm = self._pix.get(sid)
        if pm is not None:
            return pm if not pm.isNull() else None
        with self._lock:
            if sid in self._failed:
                return None
            blob = self._blobs.pop(sid, None)
        if blob:
            img = QImage()
            if img.loadFromData(blob) and not img.isNull():
                pm = QPixmap.fromImage(img)
                self._pix[sid] = pm
                return pm
            with self._lock:
                self._failed.add(sid)
            return None
        self.request(sid)
        return None

    def stop_async(self):
        self._stopped = True
        try:
            self._queue.stop()
        except Exception:                           # noqa: BLE001
            pass
        for w in list(getattr(self, "_workers", None) or []):
            try:
                w.stop()
            except Exception:                       # noqa: BLE001
                pass


_LOADER = None
_LOADER_LOCK = threading.Lock()


def get_loader():
    global _LOADER
    if _LOADER is None:
        with _LOADER_LOCK:
            if _LOADER is None:
                _LOADER = BagIconLoader()
    return _LOADER


def stop_loader_async():
    """退出前通知图标下载线程停止（配合 _wait_live_threads）。"""
    ld = _LOADER
    if ld is not None:
        try:
            ld.stop_async()
        except Exception:                           # noqa: BLE001
            pass
