# -*- coding: utf-8 -*-
"""云端同步：把个人设置 / 手动标记 加密上传到自建同步服务（飞牛 NAS），换机输入同步码即可恢复。

纯标准库实现，零第三方依赖：
  · 身份：同步码（8–32 位，用户自定或随机生成）→ uid = sha256(同步码)
  · 加密：scrypt(同步码) 派生 enc_key + mac_key；SHAKE256 生成密钥流异或明文，
          HMAC-SHA256 做认证（encrypt-then-MAC，先加密再校验）
  · 服务端只存 base64 密文 blob，看不到任何明文；同步码本身即密钥，不落服务端日志

数据模型（加密前的明文 payload）：
  {"v": 1, "device": "ab12cd34", "entries": {
      "pref:skin": {"t": 1730000000.0, "v": "ink"},
      "pet_owned": {"t": ..., "v": {...}},
      ...
  }}
合并规则：按 key 的 last-write-wins（t 大者胜，相等取本地）。
基线（baseline）记录上次同步时每个 key 的 t 与内容哈希：本地值没变就沿用旧 t，
这样两台机器各自改不同的 key 不会互相覆盖。
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_ENDPOINT = "https://api.luckyjx3.com/api/sync"
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # 去掉 I/L/O/0/1 等易混字符
CODE_LEN = 16
CODE_MIN = 8
CODE_MAX = 32
_MAGIC = b"JXS1"
_TIMEOUT = 25
_MAX_RESP = 12 * 1024 * 1024          # 角色设置包（zip）可能到几 MB

# 参与同步的 config.json 键（白名单：凭据、机器路径、缓存一律不同步）
PREF_KEYS = (
    # 外观 / 皮肤
    "skin", "theme_mode", "dark_skin", "bg_skin",
    # 左侧功能栏
    "nav_order", "nav_collapsed", "nav_group_fold", "nav_compact",
    # 硬件监控
    "hw_items", "hw_osd", "hw_osd_pos", "hw_taskbar", "hw_tb_scale",
    "hud_on", "hud_pos",
    # 通用行为
    "close_action", "auto_locate", "auto_update",
    "acc_left", "acc_right",
    # 秘境 / 快照页的列与排序
    "dg_visible", "dg_base_vis", "dg_order", "dg_sort_key", "dg_sort_desc", "dg_checked", "dg_all_checked",
    "snap_visible", "snap_sort_key", "snap_sort_desc", "snap_checked", "snap_all_checked",
    # 科举 / 跨服迁移
    "exam_history", "exam_region", "exam_auto", "mig_favs",
    # 角色列表与隐藏（不含任何 token）
    "char_box_roles", "char_extra_roles", "char_hidden_roles", "char_role_order",
    "box_hide_roles", "box_role", "qiyu_jid", "pet_role_key",
    # 数据来源偏好
    "pz_src", "relay_free", "ticket_src", "ocr_channel",
    # 自动弹奏
    "piano", "piano_builtin",
    # 首次提示类
    "pd_hint_off", "tray_tip_done", "skin_mig_202",
    # 记账小本偏好（系统记录、时间范围、自动补偿、自动购买监控/提示/音效）
    "ledger_sys_log", "ledger_sys_range", "ledger_sys_start", "ledger_sys_end", "ledger_auto_comp",
    "ledger_buy_mon", "ledger_buy_hud", "ledger_buy_sound",
    # 百战助手自定义多号总览技能列
    "bz_overview_skills",
)

# 整文件同步的数据（文件名 → key）
FILE_KEYS = (
    ("pet_owned", "pet_owned.json"),        # 宠物手动拥有标记
    ("ach_hidden", "box_ach_hidden.json"),  # 隐元秘鉴手动隐藏
    ("pendant", "pendant_got.json"),        # 挂件已获得标记
    ("ledger", "ledger_book.json"),         # 记账小本账本（自动同步）
    ("baizhan_roles", "baizhan_roles_sync.json"),  # 百战助手角色进度
)


class SyncError(Exception):
    """同步过程中的可预期错误（给用户看的提示）。"""


class SyncConflict(Exception):
    """云端已被其他设备更新：带上云端当前版本，调用方合并后重试。"""

    def __init__(self, rev, blob, updated_at=0.0):
        super().__init__("conflict")
        self.rev = int(rev or 0)
        self.blob = str(blob or "")
        self.updated_at = float(updated_at or 0)


# ── 同步码 ────────────────────────────────────────────────
# 自设同步码硬门槛（2026-12-18）：最短 8 位，拒绝纯数字 / 连续 / 重复 / 常见词。
# 不联网查重（查重会变成探测他人是否用过某个码的 oracle）。
_WEAK_WORDS = (
    "password", "passwd", "admin", "root", "qwerty", "asdfgh", "zxcvbn",
    "abc123", "123456", "000000", "111111", "888888", "666666", "999999",
    "iloveyou", "woaini", "5201314", "letmein", "welcome", "monkey",
    "dragon", "football", "baseball", "superman", "master", "login",
    "sync123", "jx3sync", "keymover", "lucky", "jianwang",
)


def _has_run(code, min_len=4):
    """是否含长度 >= min_len 的连续递增/递减序列（如 1234、ABCD、8765）。"""
    run = 1
    step = 0
    for i in range(1, len(code)):
        d = ord(code[i]) - ord(code[i - 1])
        if d in (1, -1):
            if step == d:
                run += 1
            else:
                run = 2
                step = d
            if run >= min_len:
                return True
        else:
            run = 1
            step = 0
    return False


def _is_repeat(code):
    """是否重复型：全同字符 / 周期重复（abababab、abcabcabc）/ 同字符成段（11223344、aaaabbbb）。"""
    n = len(code)
    if len(set(code)) == 1:
        return True
    for p in range(1, n // 2 + 1):
        if n % p == 0 and code == code[:p] * (n // p):
            return True
    run = 1
    for i in range(1, n):
        if code[i] == code[i - 1]:
            run += 1
            if run >= 4:
                return True
        else:
            run = 1
    for k in range(2, n // 2 + 1):
        if n % k:
            continue
        if all(len(set(code[i:i + k])) == 1 for i in range(0, n, k)):
            return True
    return False


def _code_is_simple(code):
    """弱码判定：纯数字 / 常见词 / 连续序列 / 重复模式。"""
    if code.isdigit():
        return True
    low = code.lower()
    if any(w in low for w in _WEAK_WORDS):
        return True
    if _has_run(code):
        return True
    if _is_repeat(code):
        return True
    return False


def make_code():
    for _ in range(100):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        if not _code_is_simple(code):
            return code
    return code


def normalize_code(s):
    """去空白/横线并转大写：用户手抄带空格、小写也能用。"""
    return "".join(ch for ch in str(s or "").strip().upper()
                   if ch.isalnum())


def validate_code(s):
    """校验用户自设的同步码：返回 (规范化后的码, 错误提示)；通过时错误为空串。"""
    code = normalize_code(s)
    if not code:
        return "", "同步码不能为空"
    if len(code) < CODE_MIN:
        return "", "同步码至少 %d 位（字母/数字）" % CODE_MIN
    if len(code) > CODE_MAX:
        return "", "同步码最多 %d 位" % CODE_MAX
    if _code_is_simple(code):
        return "", "尽量使用复杂码"
    return code, ""


def uid_of(code):
    return hashlib.sha256(normalize_code(code).encode("utf-8")).hexdigest()


_MIG_NS = b"|role-settings|v1"


def mig_uid(code):
    """设置迁移页「云端」用的独立命名空间：与软件设置同步互不覆盖。"""
    return hashlib.sha256(normalize_code(code).encode("utf-8") + _MIG_NS).hexdigest()


_MIG_SLOT_NS = b"|role-settings|slot|v1"


def mig_role_key(role):
    """角色备份的槽位键：同一个角色重复备份覆盖自己的槽，不同角色各占一格。"""
    s = str(role or "").strip()
    if not s:
        return "default"
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:32]


def mig_slot_uid(code, slot):
    """单个角色设置备份的存储 uid（和索引/软件设置同步分开）。"""
    raw = (normalize_code(code).encode("utf-8") + _MIG_SLOT_NS
           + str(slot or "").encode("utf-8"))
    return hashlib.sha256(raw).hexdigest()


# ── 加密 ──────────────────────────────────────────────────
def _keys(code):
    raw = normalize_code(code).encode("utf-8")
    dk = hashlib.scrypt(raw, salt=b"jx3-sync-v1|" + hashlib.sha256(raw).digest()[:16],
                        n=2 ** 14, r=8, p=1, dklen=64, maxmem=64 * 1024 * 1024)
    return dk[:32], dk[32:]


def _xor(a, b):
    n = len(a)
    if n == 0:
        return b""
    x = int.from_bytes(a, "big") ^ int.from_bytes(b, "big")
    return x.to_bytes(n, "big")


def encrypt_obj(code, obj):
    pt = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                    separators=(",", ":")).encode("utf-8")
    enc_key, mac_key = _keys(code)
    nonce = os.urandom(16)
    ks = hashlib.shake_256(enc_key + nonce).digest(len(pt))
    ct = _xor(pt, ks)
    tag = hmac.new(mac_key, _MAGIC + nonce + ct, hashlib.sha256).digest()
    return base64.b64encode(_MAGIC + nonce + tag + ct).decode("ascii")


def decrypt_obj(code, blob):
    try:
        raw = base64.b64decode(str(blob or "").encode("ascii"), validate=True)
    except Exception:
        raise SyncError("云端数据损坏，无法解密")
    if len(raw) < 4 + 16 + 32 or raw[:4] != _MAGIC:
        raise SyncError("云端数据格式不对")
    nonce, tag, ct = raw[4:20], raw[20:52], raw[52:]
    enc_key, mac_key = _keys(code)
    want = hmac.new(mac_key, _MAGIC + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise SyncError("同步码不正确，或云端数据已损坏")
    ks = hashlib.shake_256(enc_key + nonce).digest(len(ct))
    try:
        return json.loads(_xor(ct, ks).decode("utf-8"))
    except Exception:
        raise SyncError("云端数据损坏，无法解密")


# ── 服务配置（与问题反馈共用同一台飞牛服务，地址/公开 token 取 jcl_data 配置） ──
def _candidate_dirs():
    dirs = [Path(__file__).resolve().parent]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        dirs.append(Path(meipass))
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).resolve().parent)
    return dirs


def _appdata_dir():
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "JX3KeyMover"


def load_service_config():
    """内置配置为底、用户目录覆盖；没有 sync_config.json 时从 feedback_config.json 推导。"""
    cfg = {"endpoint": DEFAULT_ENDPOINT, "token": "", "insecure": False}
    paths = []
    for d in _candidate_dirs():
        for name in ("feedback_config.json", "sync_config.json"):
            p = d / "jcl_data" / name
            if p.is_file():
                paths.append(p)
            p = d / name
            if p.is_file():
                paths.append(p)
    ud = _appdata_dir()
    for name in ("feedback_config.json", "sync_config.json"):
        p = ud / name
        if p.is_file():
            paths.append(p)
    for p in paths:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        ep = str(data.get("endpoint") or "").strip()
        if ep:
            if ep.endswith("/api/feedback"):
                ep = ep[:-len("/api/feedback")] + "/api/sync"
            cfg["endpoint"] = ep
        if data.get("token"):
            cfg["token"] = str(data["token"]).strip()
        if p.name == "sync_config.json" and "insecure" in data:
            cfg["insecure"] = bool(data.get("insecure"))
    return cfg


# ── HTTP ──────────────────────────────────────────────────
_OPENERS = {}


def _opener(insecure=False):
    key = bool(insecure)
    op = _OPENERS.get(key)
    if op is None:
        if key:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        else:
            ctx = ssl.create_default_context()
        op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ctx))
        _OPENERS[key] = op
    return op


def _request(method, url, payload=None, cfg=None, timeout=_TIMEOUT):
    cfg = cfg or load_service_config()
    headers = {"User-Agent": "JX3KeyMover-Sync/1", "Accept": "application/json"}
    if cfg.get("token"):
        headers["X-App-Token"] = str(cfg["token"])
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener(bool(cfg.get("insecure"))).open(req, timeout=timeout) as resp:
            body = resp.read(_MAX_RESP)
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
        try:
            body = e.read(_MAX_RESP)
        except Exception:
            body = b""
    except (urllib.error.URLError, OSError, TimeoutError):
        raise SyncError("连不上同步服务，请检查网络后重试")
    try:
        obj = json.loads(body.decode("utf-8", "replace") or "{}")
    except Exception:
        obj = {}
    if not isinstance(obj, dict):
        obj = {}
    return code, obj


def fetch(uid, cfg=None):
    """读取云端当前版本：返回 {exists, rev, blob, updated_at}。"""
    cfg = cfg or load_service_config()
    url = cfg["endpoint"].rstrip("/") + "/" + uid
    code, body = _request("GET", url, cfg=cfg)
    if code in (401, 403):
        raise SyncError("同步服务未配置好（401）")
    if code != 200 or not body.get("ok"):
        raise SyncError("云端读取失败（%s）" % code)
    if not body.get("exists"):
        return {"exists": False, "rev": 0, "blob": "", "updated_at": 0.0}
    return {
        "exists": True,
        "rev": int(body.get("rev") or 0),
        "blob": str(body.get("blob") or ""),
        "updated_at": float(body.get("updated_at") or 0.0),
    }


def push(uid, base_rev, blob, device="", cfg=None):
    """上传新版本（base_rev 乐观锁）。成功返回新 rev；被抢先则抛 SyncConflict。"""
    cfg = cfg or load_service_config()
    url = cfg["endpoint"].rstrip("/") + "/" + uid
    code, body = _request("POST", url, {
        "base_rev": int(base_rev or 0),
        "blob": str(blob or ""),
        "device": str(device or "")[:32],
    }, cfg=cfg)
    if code == 409 or body.get("conflict"):
        raise SyncConflict(body.get("rev"), body.get("blob"), body.get("updated_at"))
    if code in (401, 403):
        raise SyncError("同步服务未配置好（401）")
    if code == 413:
        raise SyncError("数据太大，云端拒绝保存")
    if code != 200 or not body.get("ok"):
        raise SyncError("云端保存失败（%s）" % code)
    return int(body.get("rev") or (int(base_rev or 0) + 1))


def delete(uid, cfg=None):
    """删除云端某个命名空间的全部数据。返回是否真的删掉了文件。"""
    cfg = cfg or load_service_config()
    url = cfg["endpoint"].rstrip("/") + "/" + uid
    code, body = _request("DELETE", url, cfg=cfg)
    if code in (401, 403):
        raise SyncError("同步服务未配置好（401）")
    if code != 200 or not body.get("ok"):
        raise SyncError("云端删除失败（%s）" % code)
    return bool(body.get("deleted"))


# ── 本地条目 / 合并 ───────────────────────────────────────
def _canon(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _hash(v):
    return hashlib.sha1(_canon(v)).hexdigest()[:16]


def _entry(key, value, baseline, now):
    b = baseline.get(key) if isinstance(baseline, dict) else None
    if isinstance(b, dict) and b.get("h") == _hash(value) and isinstance(b.get("t"), (int, float)):
        return {"t": float(b["t"]), "v": value}
    return {"t": float(now), "v": value}


def baseline_of(entries):
    out = {}
    for k, e in (entries or {}).items():
        if isinstance(e, dict):
            out[k] = {"t": float(e.get("t") or 0), "h": _hash(e.get("v"))}
    return out


def _is_tombstoned(key, value, deleted):
    """本地值没变且云端该条被用户手动删除过 → 不再上传（改了值就自动解除）。"""
    d = (deleted or {}).get(key)
    return isinstance(d, dict) and d.get("h") == _hash(value)


def build_local_entries(appdata_dir, baseline, now=None, deleted=None):
    """从本机 config.json + 数据文件构造当前条目（读磁盘，保证拿到最新值）。

    deleted: 管理云端数据里删掉的 key 墓碑 {key: {"t": ts, "h": 本地值哈希}}；
             本地值未变时跳过，避免自动同步把用户刚删的云端记录又传回去。
    """
    now = time.time() if now is None else float(now)
    appdata_dir = Path(appdata_dir)
    out = {}
    try:
        cfg = json.loads((appdata_dir / "config.json").read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    for k in PREF_KEYS:
        if k not in cfg:
            continue
        key = "pref:" + k
        if _is_tombstoned(key, cfg[k], deleted):
            continue
        out[key] = _entry(key, cfg[k], baseline, now)
    for key, fname in FILE_KEYS:
        p = appdata_dir / fname
        if not p.is_file():
            continue
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if _is_tombstoned(key, v, deleted):
            continue
        out[key] = _entry(key, v, baseline, now)
    return out


def _local_value(appdata_dir, key):
    """读本地某个条目的当前值；没有/读不到返回 (False, None)。"""
    appdata_dir = Path(appdata_dir)
    if str(key).startswith("pref:"):
        name = str(key)[5:]
        if name not in PREF_KEYS:
            return False, None
        try:
            cfg = json.loads((appdata_dir / "config.json").read_text(encoding="utf-8"))
        except Exception:
            return False, None
        if isinstance(cfg, dict) and name in cfg:
            return True, cfg[name]
        return False, None
    for fk, fname in FILE_KEYS:
        if fk != key:
            continue
        p = appdata_dir / fname
        if not p.is_file():
            return False, None
        try:
            return True, json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return False, None
    return False, None


def tombstones_for(appdata_dir, keys, now=None):
    """为刚被删掉的云端 key 生成墓碑（本地还有该值才需要，记下当前值哈希）。"""
    now = time.time() if now is None else float(now)
    out = {}
    for key in (keys or ()):
        ok, v = _local_value(appdata_dir, key)
        if ok:
            out[str(key)] = {"t": float(now), "h": _hash(v)}
    return out


def prune_deleted(appdata_dir, deleted):
    """丢掉已经失效的墓碑（本地值被改过，或本地已没有该值）。"""
    if not isinstance(deleted, dict) or not deleted:
        return {}
    out = {}
    for key, d in deleted.items():
        if not isinstance(d, dict):
            continue
        ok, v = _local_value(appdata_dir, key)
        if ok and d.get("h") == _hash(v):
            out[str(key)] = d
    return out


def _entry_mtime(e):
    if not isinstance(e, dict):
        return 0.0
    try:
        t1 = float(e.get("updated_at") or 0)
    except (TypeError, ValueError):
        t1 = 0.0
    try:
        t2 = float(e.get("ts") or 0)
    except (TypeError, ValueError):
        t2 = 0.0
    return max(t1, t2)


def merge_ledger_data(local_doc, remote_doc, remote_newer=True):
    """记账小本按角色与记录 ID 合并，支持删除墓碑（deleted_ids），防止双机互盖或已删记录复活。"""
    lb = local_doc.get("books") if isinstance(local_doc, dict) else {}
    rb = remote_doc.get("books") if isinstance(remote_doc, dict) else {}
    lb = lb if isinstance(lb, dict) else {}
    rb = rb if isinstance(rb, dict) else {}
    out_books = {}
    for rk in sorted(set(lb) | set(rb)):
        lbook = lb.get(rk) if isinstance(lb.get(rk), dict) else None
        rbook = rb.get(rk) if isinstance(rb.get(rk), dict) else None
        if lbook is None:
            out_books[rk] = rbook
            continue
        if rbook is None:
            out_books[rk] = lbook
            continue
        first, second = (lbook, rbook) if remote_newer else (rbook, lbook)
        name = str(second.get("name") or first.get("name") or "")
        server = str(second.get("server") or first.get("server") or "")
        # 1) 合并删除墓碑：同一 id 取更大的删除时间戳
        dels = {}
        for src in (first.get("deleted_ids"), second.get("deleted_ids")):
            if isinstance(src, dict):
                for dk, dv in src.items():
                    sk = str(dk).strip()
                    if not sk:
                        continue
                    try:
                        tv = float(dv)
                    except (TypeError, ValueError):
                        continue
                    if tv > dels.get(sk, 0.0):
                        dels[sk] = tv
        # 2) 按记录 id 合并；同 id 取修改时间更新的一条，同时间取较新端
        by_id = {}
        for idx, src in enumerate((first.get("entries") or [], second.get("entries") or [])):
            if not isinstance(src, list):
                continue
            for e in src:
                if not isinstance(e, dict):
                    continue
                eid = str(e.get("id") or "").strip()
                if not eid:
                    continue
                prev = by_id.get(eid)
                if prev is None:
                    by_id[eid] = e
                else:
                    pt = _entry_mtime(prev)
                    et = _entry_mtime(e)
                    if et > pt or (et == pt and idx == 1):
                        by_id[eid] = e
        # 3) 应用删除墓碑：若删除时间 >= 记录修改时间则丢弃；否则清除过期墓碑
        kept = []
        for eid, e in by_id.items():
            dt = dels.get(eid, 0.0)
            if dt > 0 and dt >= _entry_mtime(e):
                continue
            if dt > 0:
                dels.pop(eid, None)
            kept.append(e)
        entries = sorted(kept, key=lambda x: (str(x.get("date") or ""), float(x.get("ts") or 0), str(x.get("id") or "")))
        merged_book = {"name": name, "server": server, "entries": entries}
        # 合并已采集的系统记录缓存（按 id 取并集，较新端覆盖同 id）
        sys_by_id = {}
        for src in (first.get("sys_entries") or [], second.get("sys_entries") or []):
            if not isinstance(src, list):
                continue
            for se in src:
                if not isinstance(se, dict):
                    continue
                sid = str(se.get("id") or "").strip()
                if sid:
                    sys_by_id[sid] = se
        if sys_by_id:
            merged_book["sys_entries"] = sorted(
                sys_by_id.values(),
                key=lambda x: (str(x.get("date") or ""), float(x.get("ts") or 0), str(x.get("id") or "")),
            )[-1500:]
        # 合并每日快照余额（优先按 snapshot_ts 较新胜出，缺失/相等时回退较新端）
        first_snaps = first.get("snapshots") if isinstance(first.get("snapshots"), dict) else {}
        second_snaps = second.get("snapshots") if isinstance(second.get("snapshots"), dict) else {}
        first_ts = first.get("snapshot_ts") if isinstance(first.get("snapshot_ts"), dict) else {}
        second_ts = second.get("snapshot_ts") if isinstance(second.get("snapshot_ts"), dict) else {}
        snaps = {}
        merged_ts = {}
        for d in sorted({str(x) for x in (set(first_snaps) | set(second_snaps))}):
            in_first = d in first_snaps
            in_second = d in second_snaps
            try:
                t1 = float(first_ts.get(d) or 0) if in_first else 0.0
            except (TypeError, ValueError):
                t1 = 0.0
            try:
                t2 = float(second_ts.get(d) or 0) if in_second else 0.0
            except (TypeError, ValueError):
                t2 = 0.0
            if in_first and in_second:
                if t1 > t2:
                    snaps[d] = first_snaps[d]
                    if t1 > 0:
                        merged_ts[d] = t1
                else:
                    snaps[d] = second_snaps[d]
                    best_t = t2 if t2 > 0 else t1
                    if best_t > 0:
                        merged_ts[d] = best_t
            elif in_first:
                snaps[d] = first_snaps[d]
                if t1 > 0:
                    merged_ts[d] = t1
            else:
                snaps[d] = second_snaps[d]
                if t2 > 0:
                    merged_ts[d] = t2
        if snaps:
            merged_book["snapshots"] = snaps
            if merged_ts:
                merged_book["snapshot_ts"] = merged_ts
        # 合并系统流水覆盖备注/分类
        ov = {}
        for src in (first.get("sys_overrides"), second.get("sys_overrides")):
            if isinstance(src, dict):
                for ok, ov_v in src.items():
                    if str(ok).strip():
                        ov[str(ok)] = str(ov_v)
        if ov:
            merged_book["sys_overrides"] = ov
        # 合并系统流水隐藏集合（带时间戳，防止一端恢复已隐藏记录后被云端旧并集重新藏回）
        cleared_at = 0.0
        for src in (first, second):
            try:
                ct = float(src.get("sys_hidden_cleared_at") or 0)
            except (TypeError, ValueError):
                ct = 0.0
            if ct > cleared_at:
                cleared_at = ct
        hd_at = {}
        for src in (first.get("sys_hidden_at"), second.get("sys_hidden_at")):
            if isinstance(src, dict):
                for hk, hv in src.items():
                    sk = str(hk).strip()
                    if not sk:
                        continue
                    try:
                        tv = float(hv)
                    except (TypeError, ValueError):
                        continue
                    if tv > hd_at.get(sk, 0.0):
                        hd_at[sk] = tv
        raw_hd = set()
        for src in (first.get("sys_hidden"), second.get("sys_hidden")):
            if isinstance(src, list):
                for hx in src:
                    s = str(hx).strip()
                    if s:
                        raw_hd.add(s)
        hd = set()
        for s in raw_hd:
            ht = hd_at.get(s, 0.0)
            if cleared_at > 0 and ht <= cleared_at:
                hd_at.pop(s, None)
                continue
            hd.add(s)
        if hd:
            merged_book["sys_hidden"] = sorted(hd)
            kept_at = {k: v for k, v in hd_at.items() if k in hd}
            if kept_at:
                merged_book["sys_hidden_at"] = kept_at
        if cleared_at > 0:
            merged_book["sys_hidden_cleared_at"] = cleared_at
        if dels:
            if len(dels) > 2000:
                dels = dict(sorted(dels.items(), key=lambda kv: kv[1], reverse=True)[:2000])
            merged_book["deleted_ids"] = dels
        out_books[rk] = merged_book
    return {"v": 1, "books": out_books}


def merge_pet_owned_data(local_doc, remote_doc, remote_newer=True):
    """宠物手动拥有记录按角色合并（add/del 冲突时以较新端为准）。"""
    lr = local_doc.get("roles") if isinstance(local_doc, dict) else {}
    rr = remote_doc.get("roles") if isinstance(remote_doc, dict) else {}
    lr = lr if isinstance(lr, dict) else {}
    rr = rr if isinstance(rr, dict) else {}
    out_roles = {}
    for rk in sorted(set(lr) | set(rr)):
        le = lr.get(rk) if isinstance(lr.get(rk), dict) else {}
        re_ = rr.get(rk) if isinstance(rr.get(rk), dict) else {}
        first, second = (le, re_) if remote_newer else (re_, le)
        f_add = {int(x) for x in (first.get("add") or []) if str(x).isdigit()}
        f_del = {int(x) for x in (first.get("del") or []) if str(x).isdigit()}
        s_add = {int(x) for x in (second.get("add") or []) if str(x).isdigit()}
        s_del = {int(x) for x in (second.get("del") or []) if str(x).isdigit()}
        add_s = (f_add - s_del) | s_add
        del_s = (f_del - s_add) | s_del
        if add_s or del_s:
            out_roles[str(rk)] = {"add": sorted(add_s), "del": sorted(del_s)}
    return {"v": 1, "at": int(time.time()), "roles": out_roles}


def merge_pendant_data(local_doc, remote_doc):
    """挂件已收集记录按角色取并集。"""
    lr = local_doc.get("roles") if isinstance(local_doc, dict) else {}
    rr = remote_doc.get("roles") if isinstance(remote_doc, dict) else {}
    lr = lr if isinstance(lr, dict) else {}
    rr = rr if isinstance(rr, dict) else {}
    out_roles = {}
    for rk in sorted(set(lr) | set(rr)):
        s = set()
        for src in (lr.get(rk), rr.get(rk)):
            if isinstance(src, list):
                for x in src:
                    if str(x).strip():
                        s.add(str(x).strip())
        if s:
            out_roles[str(rk)] = sorted(s)
    return {"v": 2, "at": int(time.time()), "roles": out_roles}


def merge_baizhan_roles_data(local_doc, remote_doc, remote_newer=True):
    """百战角色进度按 guid 合并，同一角色取快照时间戳 time 较大的一方。"""
    lr = local_doc.get("roles") if isinstance(local_doc, dict) else {}
    rr = remote_doc.get("roles") if isinstance(remote_doc, dict) else {}
    lr = lr if isinstance(lr, dict) else {}
    rr = rr if isinstance(rr, dict) else {}
    out_roles = {}
    for guid in sorted(set(lr) | set(rr)):
        lv = lr.get(guid) if isinstance(lr.get(guid), dict) else None
        rv = rr.get(guid) if isinstance(rr.get(guid), dict) else None
        if lv is None:
            out_roles[str(guid)] = rv
            continue
        if rv is None:
            out_roles[str(guid)] = lv
            continue
        try:
            lt = float(lv.get("time") or 0)
        except (TypeError, ValueError):
            lt = 0.0
        try:
            rt = float(rv.get("time") or 0)
        except (TypeError, ValueError):
            rt = 0.0
        if rt > lt or (rt == lt and remote_newer):
            out_roles[str(guid)] = rv
        else:
            out_roles[str(guid)] = lv
    return {"v": 1, "roles": out_roles}


def has_meaningful_local_data(entries):
    """判断本机是否存在实质用户数据（用于首次接入云端时决定静默拉取还是弹窗询问）。"""
    if not isinstance(entries, dict):
        return False
    led = (entries.get("ledger") or {}).get("v")
    if isinstance(led, dict) and isinstance(led.get("books"), dict):
        for bk in led["books"].values():
            if isinstance(bk, dict) and (bk.get("entries") or bk.get("snapshots") or bk.get("sys_entries")):
                return True
    pet = (entries.get("pet_owned") or {}).get("v")
    if isinstance(pet, dict) and isinstance(pet.get("roles"), dict) and any(pet["roles"].values()):
        return True
    pd = (entries.get("pendant") or {}).get("v")
    if isinstance(pd, dict) and isinstance(pd.get("roles"), dict) and any(pd["roles"].values()):
        return True
    ach = (entries.get("ach_hidden") or {}).get("v")
    if ach:
        return True
    bz = (entries.get("baizhan_roles") or {}).get("v")
    if isinstance(bz, dict) and isinstance(bz.get("roles"), dict) and bz["roles"]:
        return True
    return False


def summarize_entries(entries):
    """生成简明的人类可读摘要，供首次同步冲突弹窗展示。"""
    if not isinstance(entries, dict):
        return "无数据"
    parts = []
    led = (entries.get("ledger") or {}).get("v")
    if isinstance(led, dict) and isinstance(led.get("books"), dict):
        n_roles = len(led["books"])
        n_ent = sum(len(b.get("entries") or []) for b in led["books"].values() if isinstance(b, dict))
        n_sys = sum(len(b.get("sys_entries") or []) for b in led["books"].values() if isinstance(b, dict))
        if n_ent > 0 and n_sys > 0:
            parts.append("记账 %d 笔 + 系统记录 %d 条（%d 个角色）" % (n_ent, n_sys, n_roles))
        elif n_ent > 0:
            parts.append("记账 %d 笔（%d 个角色）" % (n_ent, n_roles))
        elif n_sys > 0:
            parts.append("系统记账 %d 条（%d 个角色）" % (n_sys, n_roles))
        elif n_roles > 0:
            parts.append("记账角色 %d 个" % n_roles)
    pet = (entries.get("pet_owned") or {}).get("v")
    if isinstance(pet, dict) and isinstance(pet.get("roles"), dict):
        n_pet = sum(len(e.get("add") or []) + len(e.get("del") or [])
                    for e in pet["roles"].values() if isinstance(e, dict))
        if n_pet > 0:
            parts.append("宠物标记 %d 条" % n_pet)
    pd = (entries.get("pendant") or {}).get("v")
    if isinstance(pd, dict) and isinstance(pd.get("roles"), dict):
        n_pd = sum(len(v or []) for v in pd["roles"].values() if isinstance(v, list))
        if n_pd > 0:
            parts.append("挂件标记 %d 条" % n_pd)
    bz = (entries.get("baizhan_roles") or {}).get("v")
    if isinstance(bz, dict) and isinstance(bz.get("roles"), dict) and bz["roles"]:
        parts.append("百战角色 %d 个" % len(bz["roles"]))
    if not parts:
        return "仅软件偏好设置"
    return "、".join(parts)


def merge_first_sync(local, remote):
    """首次接入已有云端数据的同步码且用户选择「合并」：
    偏好设置以云端为主（保留本地独有），记账/宠物/挂件做无损合并。
    """
    merged = {}
    for k in set(local or {}) | set(remote or {}):
        l = (local or {}).get(k)
        r = (remote or {}).get(k)
        if r is None:
            merged[k] = l
        elif l is None:
            merged[k] = r
        else:
            lt = float(l.get("t") or 0)
            rt = float(r.get("t") or 0)
            t_max = max(lt, rt, time.time())
            if k == "ledger" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                merged[k] = {"t": t_max, "v": merge_ledger_data(l.get("v"), r.get("v"), remote_newer=True)}
            elif k == "pet_owned" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                merged[k] = {"t": t_max, "v": merge_pet_owned_data(l.get("v"), r.get("v"), remote_newer=True)}
            elif k == "pendant" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                merged[k] = {"t": t_max, "v": merge_pendant_data(l.get("v"), r.get("v"))}
            elif k == "baizhan_roles" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                merged[k] = {"t": t_max, "v": merge_baizhan_roles_data(l.get("v"), r.get("v"), remote_newer=True)}
            else:
                merged[k] = r
    return merged


def merge_entries(local, remote):
    """按 key 合并：t 大者胜，相等/缺失取本地；记账本 ledger 与百战角色 baizhan_roles 做角色级无损合并。"""
    merged = {}
    for k in set(local or {}) | set(remote or {}):
        l = (local or {}).get(k)
        r = (remote or {}).get(k)
        if r is None:
            merged[k] = l
        elif l is None:
            merged[k] = r
        else:
            lt = float(l.get("t") or 0)
            rt = float(r.get("t") or 0)
            if k == "ledger" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                mv = merge_ledger_data(l.get("v"), r.get("v"), remote_newer=(rt > lt))
                merged[k] = {"t": max(lt, rt), "v": mv}
            elif k == "baizhan_roles" and isinstance(l.get("v"), dict) and isinstance(r.get("v"), dict):
                mv = merge_baizhan_roles_data(l.get("v"), r.get("v"), remote_newer=(rt > lt))
                merged[k] = {"t": max(lt, rt), "v": mv}
            elif rt > lt:
                merged[k] = r
            else:
                merged[k] = l
    return merged


def _atomic_write_text(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, "utf-8")
    os.replace(tmp, path)


def apply_pref_entries(appdata_dir, entries):
    """把 pref:* 写进 config.json，返回实际改动的 config 键列表。"""
    p = Path(appdata_dir) / "config.json"
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            cfg = {}
    except Exception:
        cfg = {}
    changed = []
    for k, e in (entries or {}).items():
        if not isinstance(e, dict) or not str(k).startswith("pref:"):
            continue
        name = str(k)[5:]
        if name not in PREF_KEYS:
            continue
        v = e.get("v")
        if cfg.get(name) != v:
            cfg[name] = v
            changed.append(name)
    if changed:
        _atomic_write_text(p, json.dumps(cfg, ensure_ascii=False, indent=2))
    return changed


def apply_file_entries(appdata_dir, entries):
    """把整文件条目写回本地数据文件，返回实际改动的 key 列表。"""
    appdata_dir = Path(appdata_dir)
    changed = []
    for key, fname in FILE_KEYS:
        e = (entries or {}).get(key)
        if not isinstance(e, dict):
            continue
        v = e.get("v")
        p = appdata_dir / fname
        try:
            cur = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
        except Exception:
            cur = None
        if cur != v:
            _atomic_write_text(p, json.dumps(v, ensure_ascii=False, indent=1))
            changed.append(key)
    return changed
