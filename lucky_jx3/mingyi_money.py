# -*- coding: utf-8 -*-
"""本地茗伊角色金钱读取（纯后端，不碰 UI）。

数据源优先级：

1. 调用方显式传入的 ``plain_path``（已解密的 role_stat Lua 明文）；
2. 内置快照 ``jcl_data/role_money_snapshot.json``（按 role_stat.jx3dat 的 SHA256 命中）；
3. 用户目录缓存 ``%APPDATA%\\JX3KeyMover\\role_money_cache.json``（同样按 SHA256 命中）。

2026-12-04 起 role_stat.jx3dat 的 AES-128-CBC 密钥/IV 已实测为固定常量
（跨安装通用），这里用项目自带的纯 Python AES 直接解密 GBK Lua 明文，
新用户不进游戏也能读到全部角色金钱。老「哈希 → 快照」路保留作兜底，
拿到别的明文快照时仍可用 import_plain() 灌入，前端接口不用变。
"""
import ast
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import time

from jcl_calc import _GAME_HINTS, data_dir, live_client_roots, server_tag, data_rel

# ── 茗伊 role_stat.jx3dat 直读（2026-12-04 攻破）────────────────────────
# 从客户端编译模块实测：manifest / role_stat 的 derive_luadata_key 输出是固定常量，
# 所有安装一致，不必复刻 md5 / suffix 派生。AES 解出来就是 GBK Lua 明文，
# 没有 LZF 压缩，CNDKG 头里的长度按 total = orig_len + 16 精确裁剪。
_ROLE_STAT_KEY = bytes.fromhex("cc7e29b8550f0e3f22884dcc5bf2ac42")
_ROLE_STAT_IV = bytes.fromhex("661e94281124b529ef0c25d16609335f")

# ── 2026-12-10：密钥每台电脑不同，改为「先固定 key，失败再从 manifest 动态派生」──
# manifest.jx3dat 自身用标准版固定 key/iv（所有安装一致），解开后是一个 Lua 表，
# 其中 ["userdata/role_statistics/role_stat.jx3dat"] = 32 位 HEX seed（每台不同）。
# role_stat 的 key = md5(transform(seed) + SUFFIX_A)，transform 对 0x42..0x7F 字节 -2。
# 当初 12-04 写死的 _ROLE_STAT_KEY 就是本机 seed 的派生结果，只对本机有效。
_MANIFEST_KEY = bytes.fromhex("8fad3877acf81efe7b2723ba888814f1")
_MANIFEST_IV = bytes.fromhex("8fad4761d1fad165ca658dc159c7aef2")
_DERIVE_SUFFIX_A = b"2PQBEDEBQEF34QDQ"

_AES_SBOX = (
    0x63, 0x7c, 0x77, 0x7b, 0xf2, 0x6b, 0x6f, 0xc5, 0x30, 0x01, 0x67, 0x2b, 0xfe, 0xd7, 0xab, 0x76,
    0xca, 0x82, 0xc9, 0x7d, 0xfa, 0x59, 0x47, 0xf0, 0xad, 0xd4, 0xa2, 0xaf, 0x9c, 0xa4, 0x72, 0xc0,
    0xb7, 0xfd, 0x93, 0x26, 0x36, 0x3f, 0xf7, 0xcc, 0x34, 0xa5, 0xe5, 0xf1, 0x71, 0xd8, 0x31, 0x15,
    0x04, 0xc7, 0x23, 0xc3, 0x18, 0x96, 0x05, 0x9a, 0x07, 0x12, 0x80, 0xe2, 0xeb, 0x27, 0xb2, 0x75,
    0x09, 0x83, 0x2c, 0x1a, 0x1b, 0x6e, 0x5a, 0xa0, 0x52, 0x3b, 0xd6, 0xb3, 0x29, 0xe3, 0x2f, 0x84,
    0x53, 0xd1, 0x00, 0xed, 0x20, 0xfc, 0xb1, 0x5b, 0x6a, 0xcb, 0xbe, 0x39, 0x4a, 0x4c, 0x58, 0xcf,
    0xd0, 0xef, 0xaa, 0xfb, 0x43, 0x4d, 0x33, 0x85, 0x45, 0xf9, 0x02, 0x7f, 0x50, 0x3c, 0x9f, 0xa8,
    0x51, 0xa3, 0x40, 0x8f, 0x92, 0x9d, 0x38, 0xf5, 0xbc, 0xb6, 0xda, 0x21, 0x10, 0xff, 0xf3, 0xd2,
    0xcd, 0x0c, 0x13, 0xec, 0x5f, 0x97, 0x44, 0x17, 0xc4, 0xa7, 0x7e, 0x3d, 0x64, 0x5d, 0x19, 0x73,
    0x60, 0x81, 0x4f, 0xdc, 0x22, 0x2a, 0x90, 0x88, 0x46, 0xee, 0xb8, 0x14, 0xde, 0x5e, 0x0b, 0xdb,
    0xe0, 0x32, 0x3a, 0x0a, 0x49, 0x06, 0x24, 0x5c, 0xc2, 0xd3, 0xac, 0x62, 0x91, 0x95, 0xe4, 0x79,
    0xe7, 0xc8, 0x37, 0x6d, 0x8d, 0xd5, 0x4e, 0xa9, 0x6c, 0x56, 0xf4, 0xea, 0x65, 0x7a, 0xae, 0x08,
    0xba, 0x78, 0x25, 0x2e, 0x1c, 0xa6, 0xb4, 0xc6, 0xe8, 0xdd, 0x74, 0x1f, 0x4b, 0xbd, 0x8b, 0x8a,
    0x70, 0x3e, 0xb5, 0x66, 0x48, 0x03, 0xf6, 0x0e, 0x61, 0x35, 0x57, 0xb9, 0x86, 0xc1, 0x1d, 0x9e,
    0xe1, 0xf8, 0x98, 0x11, 0x69, 0xd9, 0x8e, 0x94, 0x9b, 0x1e, 0x87, 0xe9, 0xce, 0x55, 0x28, 0xdf,
    0x8c, 0xa1, 0x89, 0x0d, 0xbf, 0xe6, 0x42, 0x68, 0x41, 0x99, 0x2d, 0x0f, 0xb0, 0x54, 0xbb, 0x16,
)
_AES_ISBOX = [0] * 256
for _i, _v in enumerate(_AES_SBOX):
    _AES_ISBOX[_v] = _i
_AES_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _aes_mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1) & 0xFF
        b >>= 1
    return r


def _aes_expand(key):
    w = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [_AES_SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= _AES_RCON[i // 4 - 1]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return w


def _aes_dec_block(blk, w):
    s = [[blk[r + 4 * c] for c in range(4)] for r in range(4)]

    def add_rk(rk):
        for c in range(4):
            for r in range(4):
                s[r][c] ^= w[rk * 4 + c][r]

    add_rk(10)
    for rnd in range(9, 0, -1):
        for r in range(1, 4):
            s[r] = s[r][-r:] + s[r][:-r]
        for r in range(4):
            for c in range(4):
                s[r][c] = _AES_ISBOX[s[r][c]]
        add_rk(rnd)
        for c in range(4):
            a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
            s[0][c] = (_aes_mul(a0, 14) ^ _aes_mul(a1, 11)
                       ^ _aes_mul(a2, 13) ^ _aes_mul(a3, 9))
            s[1][c] = (_aes_mul(a0, 9) ^ _aes_mul(a1, 14)
                       ^ _aes_mul(a2, 11) ^ _aes_mul(a3, 13))
            s[2][c] = (_aes_mul(a0, 13) ^ _aes_mul(a1, 9)
                       ^ _aes_mul(a2, 14) ^ _aes_mul(a3, 11))
            s[3][c] = (_aes_mul(a0, 11) ^ _aes_mul(a1, 13)
                       ^ _aes_mul(a2, 9) ^ _aes_mul(a3, 14))
    for r in range(1, 4):
        s[r] = s[r][-r:] + s[r][:-r]
    for r in range(4):
        for c in range(4):
            s[r][c] = _AES_ISBOX[s[r][c]]
    add_rk(0)
    return bytes(s[r][c] for c in range(4) for r in range(4))


def _aes_cbc_decrypt_iv(raw, key, iv):
    """AES-128-CBC 解密，IV 单独传（茗伊的 key/iv 不是同一串）。不去填充。"""
    w = _aes_expand(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(raw) - len(raw) % 16, 16):
        blk = raw[i:i + 16]
        out += bytes(x ^ y for x, y in zip(_aes_dec_block(blk, w), prev))
        prev = blk
    return bytes(out)

_ROLE_STAT_REL = data_rel("", "role_stat.jx3dat")  # 默认正式服，实际按来源路径推断
_SNAPSHOT_NAME = "role_money_snapshot.json"
_USER_CACHE_NAME = "role_money_cache.json"
_LAST_ERROR = ""


def last_error():
    """返回最近一次读取失败原因，便于以后前端在异常时提示。"""
    return _LAST_ERROR


def _set_error(msg):
    global _LAST_ERROR
    _LAST_ERROR = str(msg or "")


def find_role_stat(override=""):
    """自动找茗伊全局 role_stat.jx3dat，也可传客户端根目录或文件本身。

    override 允许是游戏根、bin/zhcn_hd，或设置里存的 ...\\zhcn_hd\\userdata，
    所以逐级上溯，别因为多一层 userdata 就找不到。
    服别按来源路径推断（正式 @zhcn_hd / 体验服 @zhcn_exp），并补相反服别兜底。
    """
    src = str(override or "")
    cands = []
    if override:
        if override.lower().endswith(".jx3dat"):
            cands.append(override)
        else:
            p = str(override)
            for _ in range(5):
                cands.append(os.path.join(p, data_rel(src, "role_stat.jx3dat")))
                nxt = os.path.dirname(p.rstrip("\\/"))
                if not nxt or nxt == p:
                    break
                p = nxt
            alt = "@zhcn_exp" if server_tag(src) == "@zhcn_hd" else "@zhcn_hd"
            cands.append(os.path.join(str(override), data_rel(alt, "role_stat.jx3dat")))
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, data_rel(hint, "role_stat.jx3dat")))
    if not cands:
        # 没有 override、也没有任何线索时，问「真定位」（运行中进程 / 注册表），
        # 别再拿写死的盘符瞎猜——分享给别人时那套路径根本不存在。
        for root in live_client_roots():
            cands.append(os.path.join(root, data_rel(root, "role_stat.jx3dat")))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def total_copper(money):
    """把 {nGold,nSilver,nCopper} 折算成铜。"""
    if not money:
        return 0
    try:
        return (int(money.get("nGold") or 0) * 10000
                + int(money.get("nSilver") or 0) * 100
                + int(money.get("nCopper") or 0))
    except (TypeError, ValueError):
        return 0


def format_money(money):
    """游戏内显示格式：201548金70银48铜。"""
    if not money:
        return "0金0银0铜"
    try:
        g = int(money.get("nGold") or 0)
        s = int(money.get("nSilver") or 0)
        c = int(money.get("nCopper") or 0)
    except (TypeError, ValueError):
        return "0金0银0铜"
    return "%d金%d银%d铜" % (g, s, c)


def money_units(money):
    """游戏货币栏的四段显示：[(数字, 图标名), ...]，数字不加千位逗号。

    1 金 = 10000 铜，1 银 = 100 铜；整万金折到金条段（图标已表示单位，不加「万」字）。
    例：201548金70银48铜 → [('20', 'gold_brick'), ('1548', 'gold'),
                            ('70', 'silver'), ('48', 'copper')]
    恒返回 4 段里的后三段；只有万金为 0 时才省掉第一段。
    """
    total = total_copper(money)
    gold, rem = divmod(total, 10000)
    silver, copper = divmod(rem, 100)
    bricks, gold = divmod(gold, 10000)
    out = []
    if bricks:
        out.append(("%d" % bricks, "gold_brick"))
    out.extend((("%d" % gold, "gold"),
                ("%d" % silver, "silver"),
                ("%d" % copper, "copper")))
    return out


def money_icon_path(name):
    """货币图标本地路径（jcl_data/currency，打包时随 jcl_data 一起带）。"""
    return os.path.join(data_dir(), "currency", "%s.png" % name)


def format_money_compact(money):
    """纯文本版四段货币栏：20金条1548金70银48铜（不带图标、不加逗号）。"""
    # 金条段图标已表示单位，数字后不再挂「万」；纯文本版补「金条」免得读成普通金。
    unit_cn = {"gold_brick": "金条", "gold": "金", "silver": "银", "copper": "铜"}
    return "".join("%s%s" % (n, unit_cn.get(k, "")) for n, k in money_units(money))


def _num(v):
    """任意值 → int，转不了给 0（role_stat 的字段偶尔是 nil/字符串）。"""
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _normalize_row(guid, row):
    money = row.get("money") or {}
    if not isinstance(money, dict):
        money = {}
    clean = {}
    for k in ("nGold", "nSilver", "nCopper"):
        try:
            clean[k] = max(0, int(money.get(k) or 0))
        except (TypeError, ValueError):
            clean[k] = 0
    out = {
        "guid": str(guid),
        "name": row.get("name") or "",
        "server": row.get("server") or "",
        "region": row.get("region") or "",
        "force": row.get("force") or 0,
        "level": row.get("level") or 0,
        "time": row.get("time") or 0,
        "money": clean,
        "total": total_copper(clean),
        "text": format_money(clean),
        # ── 资产快照（2026-12-05 茗伊快照页）：role_stat 里有、客户端 userdata 没有，
        # 统一在这里带出来，缺字段给 0/空，调用方不用再判类型。
        "justice": _num(row.get("justice")),
        "justice_remain": _num(row.get("justice_remain")),
        "prestige": _num(row.get("prestige")),
        "prestige_remain": _num(row.get("prestige_remain")),
        "contribution": _num(row.get("contribution")),
        "contribution_remain": _num(row.get("contribution_remain")),
        "mentor_score": _num(row.get("mentor_score")),
        "camp_point": _num(row.get("camp_point")),
        "camp_level": row.get("camp_level") if isinstance(row.get("camp_level"), dict) else {},
        "pet_score": _num(row.get("pet_score")),
        "architecture": _num(row.get("architecture")),
        "architecture_remain": _num(row.get("architecture_remain")),
        "account_stamina": row.get("account_stamina") if isinstance(row.get("account_stamina"), dict) else {},
        "role_stamina": row.get("role_stamina") if isinstance(row.get("role_stamina"), dict) else {},
        "role_stamina_remain": _num(row.get("role_stamina_remain")),
        "starve": _num(row.get("starve")),
        "monster": row.get("monster") if isinstance(row.get("monster"), (list, tuple, dict)) else None,
    }
    return out


def parse_plain(text):
    """解析已解密的 role_stat Lua 明文（dict 字面量或 ``return {...}``）。"""
    s = (text or "").strip()
    if s.startswith("return"):
        s = s[len("return"):].lstrip()
    if s.startswith("\ufeff"):
        s = s[1:].lstrip()
    obj = ast.literal_eval(s)
    if not isinstance(obj, dict):
        raise ValueError("role_stat 明文不是 Lua 表字典")
    return {str(g): _normalize_row(g, r or {}) for g, r in obj.items() if isinstance(r, dict)}


def import_plain(plain_path, sha256=""):
    """把一个已解密的明文快照导入用户缓存，返回写入的缓存路径。"""
    text = open(plain_path, encoding="utf-8-sig").read()
    roles = parse_plain(text)
    if not sha256:
        stat = find_role_stat()
        sha256 = _sha256(stat) if stat else hashlib.sha256(
            text.encode("utf-8")).hexdigest()
    cache = _user_cache()
    data = {}
    if os.path.isfile(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f) or {}
        except Exception:
            data = {}
    data[sha256] = {"roles": roles}
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    tmp = cache + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, cache)
    return cache


def _user_cache():
    base = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(base, "JX3KeyMover", _USER_CACHE_NAME)


def _read_snapshot(sha, newest=False):
    """读内置快照。``newest=True`` 时忽略哈希（数据更新过也用最近一份兜底）。"""
    path = os.path.join(data_dir(), _SNAPSHOT_NAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f) or {}
    except Exception as e:
        _set_error("内置金钱快照读取失败: %s" % e)
        return None
    if not newest and obj.get("sha256") != sha:
        return None
    roles = obj.get("roles") or {}
    return {str(g): _normalize_row(g, r) for g, r in roles.items()}


def _read_user_cache(sha, newest=False):
    path = _user_cache()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f) or {}
    except Exception as e:
        _set_error("金钱缓存读取失败: %s" % e)
        return None
    if newest:
        entry = obj.get(sha) or (list(obj.values())[-1] if obj else {})
    else:
        entry = obj.get(sha) or {}
    roles = entry.get("roles") or {}
    return {str(g): _normalize_row(g, r) for g, r in roles.items()}


# ── 客户端明文金钱（游戏自己的 userdata.db，不加密，进过游戏就有）──────
# 茗伊的 role_stat.jx3dat 是 AES+LZF 容器，密钥没逆出来，只能靠「哈希 → 明文快照」；
# 但游戏客户端本身会把每个角色的名字/区服/金钱/装分/资历写进
#   interface/my#data/<ownerkey>@zhcn_hd/userdata/userdata.db（普通 SQLite，明文）
# 的 MY_RoleStatistics_RoleStat.tAlertTodayVal 里（Lua 表序列化）。这条路不用密钥、
# 不用内置快照、进过游戏就有数据，新用户第一次打开也能直接出金钱。

_CLIENT_STAT_KEY = "MY_RoleStatistics_RoleStat.tAlertTodayVal"


def _lua_table(buf, pos=0):
    """解析剑三 userdata.db 里的 Lua 表序列化，返回 (值, 新偏移)。

    标记：t=table（u16 成员数，键值交替）/ s=string（u16 长度，GBK）/
          n=number（8 字节 little-endian double）/ b=bool（1 字节）。
    """
    tag = chr(buf[pos])
    pos += 1
    if tag == "t":
        n = int.from_bytes(buf[pos:pos + 2], "little")
        pos += 2
        out = {}
        for _ in range(n):
            k, pos = _lua_table(buf, pos)
            v, pos = _lua_table(buf, pos)
            if isinstance(k, bytes):
                k = k.decode("gbk", "replace")
            out[k] = v
        return out, pos
    if tag == "s":
        n = int.from_bytes(buf[pos:pos + 2], "little")
        pos += 2
        return buf[pos:pos + n], pos + n
    if tag == "n":
        return struct.unpack("<d", buf[pos:pos + 8])[0], pos + 8
    if tag == "b":
        return bool(buf[pos]), pos + 1
    raise ValueError("不认识的标记 %r @%d" % (tag, pos - 1))


class _LuaTextTable:
    """极简 Lua 表扫描器：只认 role_stat 明文里实际出现的那几种值。

    明文是 GBK 的 ``return {["guid"]={name="...",money={nGold=1},...}}``，
    不是 Python 字面量（键没引号、数组末尾可能带逗号），ast.literal_eval 吃不下。
    """

    def __init__(self, text):
        self.s = text or ""
        self.i = 0

    def _ws(self):
        s, n = self.s, len(self.s)
        while self.i < n and s[self.i].isspace():
            self.i += 1

    def string(self):
        quote = self.s[self.i]
        self.i += 1
        out = []
        s, n = self.s, len(self.s)
        esc = {"n": "\n", "r": "\r", "t": "\t", "a": "\a", "b": "\b",
               "f": "\f", "v": "\v", "\\": "\\", '"': '"', "'": "'"}
        while self.i < n:
            c = s[self.i]
            self.i += 1
            if c == quote:
                break
            if c == "\\" and self.i < n:
                e = s[self.i]
                self.i += 1
                out.append(esc.get(e, e))
            else:
                out.append(c)
        return "".join(out)

    def value(self):
        self._ws()
        s, n = self.s, len(self.s)
        if self.i >= n:
            return None
        c = s[self.i]
        if c == "{":
            return self.table()
        if c in ('"', "'"):
            return self.string()
        m = re.match(r"-?\d+(?:\.\d+)?", s[self.i:])
        if m:
            self.i += m.end()
            txt = m.group(0)
            return float(txt) if "." in txt else int(txt)
        m = re.match(r"[A-Za-z_]\w*", s[self.i:])
        if m:
            self.i += m.end()
            word = m.group(0)
            return {"true": True, "false": False, "nil": None}.get(word, word)
        self.i += 1
        return None

    def table(self):
        self.i += 1                     # 吃掉 '{'
        out, idx = {}, 1
        s, n = self.s, len(self.s)
        while self.i < n:
            self._ws()
            c = s[self.i]
            if c == "}":
                self.i += 1
                break
            if c in (",", ";"):
                self.i += 1
                continue
            if c == "[":
                self.i += 1
                k = self.value()
                self._ws()
                if self.i < n and s[self.i] == "]":
                    self.i += 1
                self._ws()
                if self.i < n and s[self.i] == "=":
                    self.i += 1
                out[str(k)] = self.value()
                continue
            save = self.i
            m = re.match(r"[A-Za-z_]\w*", s[self.i:])
            if m:
                self.i += m.end()
                word = m.group(0)
                self._ws()
                if self.i < n and s[self.i] == "=":
                    self.i += 1
                    out[word] = self.value()
                    continue
                self.i = save            # 不是键值，退回当数组元素
            out[idx] = self.value()
            idx += 1
        return out


def parse_lua_plain(text):
    """把 GBK 解密明文里的 Lua 表解析成 dict（键统一为字符串）。"""
    s = text or ""
    pos = s.find("{")
    if pos < 0:
        raise ValueError("role_stat 明文里没有 Lua 表")
    obj = _LuaTextTable(s[pos:]).table()
    return {str(k): v for k, v in obj.items()}


def _derive_transform(data):
    """derive_luadata_key 的 transform：0x42..0x7F 字节减 2，其余不变。"""
    return bytes((b - 2 if 0x42 <= b <= 0x7F else b) for b in data)


def _derive_role_stat_key(seed):
    """从 manifest 里的 32 位 HEX seed 派生 role_stat 的 AES key（纯 Python）。

    实测客户端模块的 derive_luadata_key：round0 = md5(transform(seed)+SUFFIX_A)
    即 AES key；本机 seed D399033C... 算出的 key 与写死常量逐字节一致。
    """
    return hashlib.md5(_derive_transform(seed) + _DERIVE_SUFFIX_A).digest()


def _manifest_seed_for(stat_path):
    """从 role_stat.jx3dat 同域的 manifest.jx3dat 取出它的 seed（32 位 HEX）。"""
    d = os.path.dirname(os.path.abspath(stat_path))
    for _ in range(6):
        cand = os.path.join(d, "manifest.jx3dat")
        if os.path.isfile(cand):
            with open(cand, "rb") as f:
                raw = f.read()
            ct = raw[:-1] if len(raw) % 16 == 1 else raw
            txt = _aes_cbc_decrypt_iv(ct, _MANIFEST_KEY, _MANIFEST_IV).decode("gbk", "replace")
            m = re.search(
                r'\["[^"]*role_stat\.jx3dat"\]\s*=\s*"([0-9A-Fa-f]{32})"', txt)
            if m:
                return m.group(1)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return ""


def decrypt_role_stat(path):
    """解开 role_stat.jx3dat，返回 GBK 字节明文。

    优先用本机固定 key/iv（12-04 实测，最常见）；
    若头不符（别的电脑、seed 不同），从同域 manifest 取 seed 动态派生 key。
    动态派生只能拿到 key，IV 的 round10 尚未完全逆出——但 AES-CBC 第一块只是
    CNDK 容器头（16 字节），用零 IV 解出的第一块是废数据，从第二块起正文完整。
    这里把第一块替换为合法的 CNDK 头，正文原样返回，parse_lua_plain 从 '{' 找表。
    """
    with open(path, "rb") as f:
        raw = f.read()
    ct = raw[:-1] if len(raw) % 16 == 1 else raw

    # 路径 1：固定 key/iv（本机）
    dec = _aes_cbc_decrypt_iv(ct, _ROLE_STAT_KEY, _ROLE_STAT_IV)
    if dec[:4] == b"CNDK":
        if dec[:6] in (b"CNDKG\x8e", b"CNDK4\xa2"):
            total = struct.unpack("<I", dec[8:12])[0] + 16
            if 0 < total <= len(dec):
                return dec[:total]
        return dec

    # 路径 2：manifest seed → 动态派生 key，零 IV 解，重建第一块头
    seed = _manifest_seed_for(path)
    if seed:
        try:
            key = _derive_role_stat_key(seed.encode("ascii"))
            dec2 = _aes_cbc_decrypt_iv(ct, key, b"\0" * 16)
            if dec2[16:20] == b"retu" and dec2[16:24] == b"return {":
                # 用零 IV 解出的第 0 块是废字节；按原文长度造一个合法 CNDK 头补回去。
                # 头格式：[CNDK][4B 标记][4B orig_len][4B total]，共 16 字节。
                body_len = len(dec2) - 16
                header = (b"CNDK" + bytes(4) + struct.pack("<I", body_len)
                          + struct.pack("<I", len(raw)))
                assert len(header) == 16
                return header + dec2[16:]
        except Exception:
            pass
    return dec


def load_role_stat_direct(root=""):
    """直读加密的茗伊 role_stat.jx3dat，返回 {guid: record}；失败返回 {}。

    这条路不需要游戏登录、不需要外部助手、不联网，能拿到账号下全部角色。
    """
    stat = find_role_stat(root)
    if not stat:
        base = find_client_root(root)
        flat = os.path.join(base, "interface", "my#data", "role_stat.jx3dat") if base else ""
        if flat and os.path.isfile(flat):
            stat = flat
    if not stat:
        _set_error("未找到茗伊 role_stat.jx3dat")
        return {}
    try:
        text = decrypt_role_stat(stat).decode("gbk", "replace")
        obj = parse_lua_plain(text)
    except Exception as e:
        _set_error("role_stat 直读失败: %s" % e)
        return {}
    out = {}
    for guid, row in obj.items():
        g = str(guid)
        if not g.isdigit() or not isinstance(row, dict) or not row.get("money"):
            continue
        rec = _normalize_row(g, row)
        for k in ("equip_score", "achievement_score", "coin"):
            if k in row:
                rec[k] = row[k]
        out[g] = rec
    if not out:
        _set_error("role_stat.jx3dat 密钥不匹配或没有可用角色数据（非本机加密的文件解不开）")
    return out


def _row_time(row):
    try:
        return int(row.get("time") or 0)
    except (TypeError, ValueError):
        return 0


def find_client_root(override=""):
    """定位 zhcn_hd 根目录（其下有 interface/my#data）。

    override 可以是游戏根、bin/zhcn_hd，或设置里存的 ...\\zhcn_hd\\userdata。
    """
    cands = []
    o = str(override or "").strip()
    if o:
        p = o
        for _ in range(5):
            cands.append(p)
            nxt = os.path.dirname(p.rstrip("\\/"))
            if not nxt or nxt == p:
                break
            p = nxt
    cands.extend(_GAME_HINTS)
    for r in live_client_roots():
        if r and r not in cands:
            cands.append(r)
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "interface", "my#data")):
            return c
    return ""


def _read_client_row(db_path):
    """读单个角色 userdata.db 的统计行；游戏可能正占着库，先复制到临时文件再读。"""
    tag = "%d_%s" % (os.getpid(), abs(hash(db_path)) % 99999)
    tmp = os.path.join(tempfile.gettempdir(), "jx3_money_%s.db" % tag)
    try:
        shutil.copy2(db_path, tmp)
        conn = sqlite3.connect(tmp)
        try:
            row = conn.execute("select value from data where key=?",
                               (_CLIENT_STAT_KEY,)).fetchone()
        finally:
            conn.close()
        if not row or row[0] is None:
            return None
        raw = row[0]
        buf = (bytes(raw) if isinstance(raw, (bytes, bytearray))
               else str(raw).encode("latin-1", "replace"))
        obj, _ = _lua_table(buf)
        d = obj.get("d") if isinstance(obj, dict) else None
        if not isinstance(d, dict):
            return None

        def dec(v):
            return v.decode("gbk", "replace") if isinstance(v, bytes) else v

        coin = d.get("coin")
        return {
            "name": dec(d.get("name")) or "",
            "server": dec(d.get("server")) or "",
            "region": dec(d.get("region")) or "",
            "force": int(d.get("force") or 0),
            "level": int(d.get("level") or 0),
            "time": int(d.get("time") or 0),
            "money": d.get("money") if isinstance(d.get("money"), dict) else {},
            "equip_score": int(d.get("equip_score") or 0),
            "achievement_score": int(d.get("achievement_score") or 0),
            "coin": int(coin.get("value") or 0) if isinstance(coin, dict) else 0,
        }
    finally:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass


def load_client_money(root=""):
    """读本机每个角色在客户端 userdata.db 里的实时金钱（明文、无需密钥）。

    返回 {guid: record}，record 结构同 _normalize_row()；一个都读不到返回 {}。
    guid 就是目录名（= 魔盒 jx3id / 推栏 globalRoleId），添加角色时能直接对上。
    """
    base = find_client_root(root)
    if not base:
        _set_error("未找到游戏客户端 interface/my#data")
        return {}
    data_root = os.path.join(base, "interface", "my#data")
    try:
        entries = os.listdir(data_root)
    except OSError as e:
        _set_error("枚举角色目录失败: %s" % e)
        return {}
    # 2026-12-14 本地修复：服别按实际路径推断，只读当前服后缀避免两服串号；
    # 当前服一个都没读到再兜底另一服。
    want = server_tag(root or base)
    alt = "@zhcn_exp" if want == "@zhcn_hd" else "@zhcn_hd"

    def _read_by_tag(tag):
        got = {}
        for name in entries:
            if not name.endswith(tag):
                continue
            guid = name.split("@", 1)[0]
            if not guid.isdigit():
                continue      # !all-users / #双线区_破阵子 这些不是角色
            db = os.path.join(data_root, name, "userdata", "userdata.db")
            if not os.path.isfile(db):
                continue
            try:
                row = _read_client_row(db)
            except Exception:
                continue
            if row and row.get("name"):
                got[guid] = _normalize_row(guid, row)
        return got

    out = _read_by_tag(want)
    if not out:
        out = _read_by_tag(alt)
    if not out:
        _set_error("客户端 userdata.db 里没有角色统计（这个号还没进过游戏）")
    return out


def _load_from_role_stat(root=""):
    """老路：role_stat 哈希 → 内置快照 / 用户缓存。返回 (roles, 提示语)。"""
    stat = find_role_stat(root)
    if not stat:
        return {}, "未找到茗伊 role_stat.jx3dat"
    try:
        sha = _sha256(stat)
    except OSError as e:
        return {}, "role_stat.jx3dat 读取失败: %s" % e
    roles = _read_snapshot(sha) or _read_user_cache(sha)
    if roles:
        return roles, ""
    stale = _read_snapshot(sha, newest=True) or _read_user_cache(sha, newest=True)
    if stale:
        return stale, ("role_stat.jx3dat 已更新（SHA256=%s），金钱取自最近一次快照"
                       % sha[:12])
    return {}, "role_stat.jx3dat 未解密（SHA256=%s）" % sha[:12]


def load_role_money(root="", plain_path=""):
    """返回 {guid: {name, server, money, total, text, ...}}；失败返回空字典。

    优先级：① 直读加密的 role_stat（全角色、无需登录）→ ② 客户端明文
    userdata.db（本机实时数据，按 time 取新）→ ③ 老快照/缓存补缺。
    只读，不联网，不修改游戏数据。
    """
    _set_error("")
    if plain_path:
        try:
            return parse_plain(open(plain_path, encoding="utf-8-sig").read())
        except Exception as e:
            _set_error(str(e))
            return {}
    direct, direct_err = {}, ""
    try:
        direct = load_role_stat_direct(root)
    except Exception as e:
        direct_err = "role_stat 直读失败: %s" % e
    client, client_err = {}, ""
    try:
        client = load_client_money(root)
    except Exception as e:
        client = {}
        client_err = "客户端明文读取失败: %s" % e
    legacy, legacy_msg = {}, ""
    try:
        legacy, legacy_msg = _load_from_role_stat(root)
    except Exception as e:
        legacy, legacy_msg = {}, "快照兜底失败: %s" % e

    _ROLE_STAT_KEEP = (
        "monster", "justice", "justice_remain", "prestige", "prestige_remain",
        "contribution", "contribution_remain", "mentor_score", "camp_point",
        "camp_level", "pet_score", "architecture", "architecture_remain",
        "account_stamina", "role_stamina", "role_stamina_remain", "starve",
        "equip_score", "achievement_score", "coin",
    )
    out = dict(direct)
    for g, r in client.items():
        old = out.get(g)
        if old is None:
            out[g] = r
        elif _row_time(r) > _row_time(old):
            merged = dict(old)
            merged.update(r)
            for k in _ROLE_STAT_KEEP:
                nv = r.get(k)
                if (nv is None or nv == 0 or nv == {} or nv == []) and old.get(k) not in (None, 0, {}, []):
                    merged[k] = old[k]
            out[g] = merged
    for g, r in legacy.items():
        out.setdefault(g, r)
    if out:
        errs = [x for x in (direct_err, client_err) if x]
        _set_error("；".join(errs)[:200])
        return out
    _set_error(direct_err or client_err or legacy_msg or "没有可用的本地金钱数据")
    return {}


def load_warmed_cache(root=""):
    """只读启动预热写好的 client 缓存，绝不解密 role_stat / 读游戏目录。

    构建主界面那几十张名片卡是同步渲染的，走 load_role_money() 会把加密的
    role_stat 再解一遍（实测 0.24 秒、纯 AES 运算）。启动预热线程本来就会
    写这份缓存，构建期直接读它即可；没有缓存（首次启动、预热还没跑完）时
    返回空，卡片先显示「—」，等预热完成自然重试。

    2026-12-09：缓存条目现在记着写入时的客户端路径。传入 root 且与缓存来源
    不是同一份客户端（正式服 / 测试服各一套）时返回空，让调用方回退实时读，
    避免切服后拿另一服的金钱当本服结果（老缓存没有 root 字段，照旧信任）。
    """
    try:
        path = _user_cache()
        if not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8") as f:
            obj = json.load(f) or {}
        entry = obj.get("client") or {}
        src = str(entry.get("root") or "")
        if root and src:
            try:
                if os.path.normcase(os.path.abspath(src)) != \
                        os.path.normcase(os.path.abspath(str(root))):
                    return {}
            except Exception:
                return {}
        roles = entry.get("roles") or {}
        return {str(g): _normalize_row(str(g), r) for g, r in roles.items()}
    except Exception:
        return {}


def warm_cache(root=""):
    """启动预热：读一次本地明文并落盘，之后添加角色/重开都能直接拿到金钱。

    写入 %APPDATA%\\JX3KeyMover\\role_money_cache.json 的 "client" 条目，
    结构与其他条目一致（{"roles": {...}}），老读取路径不用改。
    返回写入的角色条数，失败返回 0。
    """
    roles = load_role_money(root=root)
    if not roles:
        return 0
    cache = _user_cache()
    obj = {}
    if os.path.isfile(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                obj = json.load(f) or {}
        except Exception:
            obj = {}
    obj.pop("client", None)          # 重新放到末尾，newest 兜底优先拿它
    obj["client"] = {"roles": roles, "ts": int(time.time()),
                     "root": str(root or "")}
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        tmp = cache + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, cache)
    except Exception as e:
        _set_error("金钱缓存写入失败: %s" % e)
        return 0
    return len(roles)


def get_role_money(guid, root="", plain_path=""):
    """按角色 GUID 取一条金钱记录，找不到返回 None。"""
    return load_role_money(root=root, plain_path=plain_path).get(str(guid))


# ── 茗伊秘境统计快照（dungeon_stat.v3.db / DungeonInfo）──────────────────
# 2026-12-13 实测：这是游戏内「茗伊快照 → 秘境统计」页的原始数据源。
# 路径固定在全局 my#data/!all-users@zhcn_hd/userdata/role_statistics/。
# progress_info 形如 {[836]={false,false,false,false,false},[835]={...}}，
# 每个地图 ID 后跟一段 bool 数组（该秘境的周常/进度格）；copy_info 形如 {[835]={2046}}。
# 地图 ID→名称来自魔盒 node.jx3box.com/map，缓存在 jcl_data/dungeon_map_names.json。
_DUNGEON_DB_REL = os.path.join(
    "interface", "my#data", "!all-users@zhcn_hd", "userdata",
    "role_statistics", "dungeon_stat.v3.db")
_DUNGEON_BLOCK = re.compile(r'\[(\d+)\]=\{([^}]*)\}')
_FORCE_CN = {
    1: "天策", 2: "纯阳", 3: "万花", 4: "七秀", 5: "少林", 6: "五毒",
    7: "唐门", 8: "明教", 9: "丐帮", 10: "苍云", 11: "长歌", 12: "霸刀",
    13: "蓬莱", 14: "凌雪阁", 15: "衍天宗", 16: "北天药宗", 17: "刀宗",
    18: "万灵山庄", 19: "段氏", 20: "无相楼",
}
# 茗伊 ownerforce 编码 → 标准 ForceID（与 jcl_calc._OWNERFORCE_TO_FORCE 同源）
_OWNER_FORCE = {
    2: 3, 3: 1, 4: 2, 5: 4, 6: 6, 9: 9, 10: 8, 21: 10, 22: 11, 25: 14,
    211: 15, 212: 16, 213: 17, 214: 18, 215: 19,
}


def _dungeon_db_path(root=""):
    """逐级上溯找 dungeon_stat.v3.db，兼容游戏根 / bin/zhcn_hd / .../userdata。"""
    cands = []
    if root:
        p = str(root)
        for _ in range(6):
            cands.append(os.path.join(p, _DUNGEON_DB_REL))
            cands.append(os.path.join(p, "dungeon_stat.v3.db"))
            nxt = os.path.dirname(p.rstrip("\\/"))
            if not nxt or nxt == p:
                break
            p = nxt
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, _DUNGEON_DB_REL))
    if not cands:
        for r in live_client_roots():
            cands.append(os.path.join(r, _DUNGEON_DB_REL))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


def _dungeon_map_names():
    try:
        p = os.path.join(data_dir(), "dungeon_map_names.json")
        with open(p, encoding="utf-8") as f:
            return {int(k): v for k, v in json.load(f).items()}
    except Exception:
        return {}


def _parse_dungeon_block(text):
    """把 {[836]={true,false},[835]={...}} 解析成 {836:[bool,...]}。"""
    out = {}
    for mid, body in _DUNGEON_BLOCK.findall(text or ""):
        vals = [v.strip().lower() == "true"
                for v in body.split(",") if v.strip()]
        out[int(mid)] = vals
    return out


def load_dungeon_stat(root=""):
    """读本机茗伊秘境统计快照，返回按快照时间倒序的角色列表。

    每条：{guid,account,region,server,name,force,force_cn,level,equip_score,
           time, copy:{id:[...]}, progress:{id:[bool,...]}, progresses:[{id,name,flags,done,total}]}
    只读、复制临时文件读，不联网、不碰任何 API 额度。
    """
    global _LAST_ERROR
    p = _dungeon_db_path(root)
    if not p:
        _set_error("找不到茗伊 dungeon_stat.v3.db")
        return []
    tmp = os.path.join(tempfile.gettempdir(),
                       "dungeon_stat_%d.db" % os.getpid())
    try:
        shutil.copy2(p, tmp)
        con = sqlite3.connect(tmp)
        raw = con.execute(
            "select guid,account,region,server,name,force,level,equip_score,"
            "copy_info,progress_info,time from DungeonInfo").fetchall()
        con.close()
    except Exception as e:
        _set_error("读秘境快照失败: %s" % e)
        return []
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    names = _dungeon_map_names()
    out = []
    for (guid, account, region, server, name, force, level, es,
         copy_info, progress_info, ts) in raw:
        try:
            fid = _OWNER_FORCE.get(int(force or 0), int(force or 0))
        except (TypeError, ValueError):
            fid = 0
        prog = _parse_dungeon_block(progress_info)
        progresses = []
        for mid, flags in sorted(prog.items()):
            progresses.append({
                "id": mid, "name": names.get(mid, "地图%d" % mid),
                "flags": flags, "done": sum(1 for x in flags if x),
                "total": len(flags),
            })
        out.append({
            "guid": str(guid or ""), "account": str(account or ""),
            "region": str(region or ""), "server": str(server or ""),
            "name": str(name or ""), "force": fid,
            "force_cn": _FORCE_CN.get(fid, "—"),
            "level": int(level or 0), "equip_score": int(es or 0),
            "time": int(ts or 0),
            "copy": _parse_dungeon_block(copy_info),
            "progress": prog, "progresses": progresses,
        })
    out.sort(key=lambda r: r["time"], reverse=True)
    _LAST_ERROR = ""
    return out


# ── 茗伊秘境统计「显示列」配置（settings.db / MY_RoleStatistics_DungeonStat.aColumn）
# 2026-12-13 实测：茗伊把用户勾选的显示列+顺序存在全局 config/settings.db，
# value 是 Lua 序列化 blob：{v="", d={1="name",2="force",...,5="dungeon_828",...}}。
# dungeon_<id> 是勾选的秘境列，其余是基础信息列。读它即可复刻「当年的默认显示列」。
_SETTINGS_DB_REL = os.path.join("interface", "my#data",
                                "!all-users@zhcn_hd", "config", "settings.db")
_DUNGEON_COL_KEY = "MY_RoleStatistics_DungeonStat.aColumn"


def _settings_db_path(root=""):
    """逐级上溯找全局 settings.db。"""
    cands = []
    if root:
        p = str(root)
        for _ in range(6):
            cands.append(os.path.join(p, _SETTINGS_DB_REL))
            cands.append(os.path.join(p, "config", "settings.db"))
            cands.append(os.path.join(p, "settings.db"))
            nxt = os.path.dirname(p.rstrip("\\/"))
            if not nxt or nxt == p:
                break
            p = nxt
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, _SETTINGS_DB_REL))
        cands.append(os.path.join(hint, "config", "settings.db"))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


def load_dungeon_columns(root=""):
    """读茗伊秘境统计页勾选的显示列（含顺序）。

    返回：
      {"cols": ["name","force",...,"dungeon_828",...],  # 按用户顺序
       "sort": "dungeon_587", "order": "asc"}
    cols 里 dungeon_<id> 表示秘境列；读不到返回 {"cols": [], ...}。
    只读、复制临时文件，不联网不碰 API。
    """
    out = {"cols": [], "sort": "", "order": ""}
    p = _settings_db_path(root)
    if not p:
        return out
    tmp = os.path.join(tempfile.gettempdir(),
                       "my_settings_%d.db" % os.getpid())
    try:
        shutil.copy2(p, tmp)
        con = sqlite3.connect(tmp)
        row = con.execute("select value from data where key=?",
                          (_DUNGEON_COL_KEY,)).fetchone()
        sort = con.execute(
            "select value from data where key='MY_RoleStatistics_DungeonStat.szSort'"
        ).fetchone()
        order = con.execute(
            "select value from data where key='MY_RoleStatistics_DungeonStat.szSortOrder'"
        ).fetchone()
        con.close()
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return out
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if row and row[0]:
        try:
            obj, _ = _lua_table(bytes(row[0]))
            d = obj.get("d") or {}
            cols = []
            for k in sorted(d.keys(), key=lambda x: float(x)):
                name = d[k]
                if isinstance(name, bytes):
                    name = name.decode("gbk", "replace")
                name = str(name).strip()
                if name:
                    cols.append(name)
            out["cols"] = cols
        except Exception:
            pass
    # szSort/szSortOrder 是纯字符串 blob（前面 15 字节头 + ASCII 值），取可打印尾部
    for key, r in (("sort", sort), ("order", order)):
        if r and r[0]:
            try:
                s = bytes(r[0]).decode("ascii", "replace")
                tail = "".join(c for c in s if c.isalnum() or c in "_-")
                # 头里含 v、vs、ds 等标记，取最后一段有意义的 token
                toks = [t for t in s.replace("\x00", " ").split() if t]
                if toks:
                    out[key] = toks[-1].strip()
            except Exception:
                pass
    return out
