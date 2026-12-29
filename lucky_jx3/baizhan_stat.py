# -*- coding: utf-8 -*-
"""百战助手后端数据层：

1. 本地直读枫影插件集 LM_Monster 数据库：
   ``...\\interface\\lm#data\\!all-users@zhcn_hd\\userdata\\monster_skills.db``
   标准明文 SQLite 3（只读打开 ``mode=ro&immutable=1``），表 ``data(key, value)``，
   ``value`` 为 Lua 二进制序列化表（``t/s/n`` 标签），无需密钥即可解析全量角色
   精神值、耐力值、快照时间及 ``levels``（技能 ID → 重数）。
2. 合并本地茗伊 ``role_stat.jx3dat`` 中的 ``monster`` 字段（每周剩余 12+6 次数）。
3. 魔盒百战地图 / 首领 / 技能详情公开接口拉取与本地磁盘缓存
   （``%APPDATA%\\JX3KeyMover\\baizhan_cache.json``），并内置常见首领掉落与
   推荐携带技能兜底，确保离线或接口波动时也能稳定浏览。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import struct
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from jcl_calc import _GAME_HINTS, live_client_roots, server_tag
except Exception:
    _GAME_HINTS = ()
    live_client_roots = lambda: []
    server_tag = lambda _p="": "@zhcn_hd"

try:
    import jx3box_api as _BoxApi
except Exception:
    _BoxApi = None

try:
    import mingyi_money as _mingyi_money
except Exception:
    _mingyi_money = None

USER_AGENT = "JX3BoxViewer/1.0"
BAIZHAN_BOX_URL = "https://www.jx3box.com/fb/baizhan"

# 性别限定百战招式（1=限男，2=限女；源自魔盒 nSex 字段，作旧缓存兜底）
SKILL_SEX_BY_ID: dict[int, int] = {
    30604: 1,  # 巨猿劈山
    30765: 1,  # 顽抗
    35136: 1,  # 蛮熊碎颅击
    30676: 2,  # 剑心通明
    30687: 2,  # 帝骖龙翔
}
SKILL_SEX_BY_NAME: dict[str, int] = {
    "巨猿劈山": 1,
    "顽抗": 1,
    "蛮熊碎颅击": 1,
    "剑心通明": 2,
    "帝骖龙翔": 2,
}


def skill_sex_limit(srec: dict | None = None, sid: int = 0, name: str = "") -> int:
    """返回技能的性别限制：0=不限，1=限男，2=限女。"""
    if isinstance(srec, dict):
        try:
            sx = int(srec.get("sex") or 0)
            if sx in (1, 2):
                return sx
        except (TypeError, ValueError):
            pass
        if not sid:
            try:
                sid = int(srec.get("id") or 0)
            except (TypeError, ValueError):
                sid = 0
        if not name:
            name = str(srec.get("name") or "").strip()
    if sid and int(sid) in SKILL_SEX_BY_ID:
        return SKILL_SEX_BY_ID[int(sid)]
    nm = str(name or "").strip()
    if nm and nm in SKILL_SEX_BY_NAME:
        return SKILL_SEX_BY_NAME[nm]
    return 0


def skill_sex_mismatch(srec: dict | None = None, role_sex: int = 0, sid: int = 0, name: str = "") -> int:
    """若角色性别与技能性别限制冲突，返回技能要求性别（1=限男/2=限女），否则返回 0。"""
    try:
        rs = int(role_sex or 0)
    except (TypeError, ValueError):
        rs = 0
    if rs not in (1, 2):
        return 0
    req = skill_sex_limit(srec=srec, sid=sid, name=name)
    return req if (req in (1, 2) and req != rs) else 0


def _origin_of(url: str) -> str:
    sp = urllib.parse.urlsplit(str(url or ""))
    return f"{sp.scheme}://{sp.netloc}" if sp.scheme and sp.netloc else ""


def _cms_origin() -> str:
    if _BoxApi is not None:
        return _origin_of(getattr(_BoxApi, "API_DIFF_LIST", "") or getattr(_BoxApi, "API_WIKI_POST", ""))
    return ""


def _node_origin() -> str:
    if _BoxApi is not None:
        return _origin_of(getattr(_BoxApi, "API_LIST", "") or getattr(_BoxApi, "API_MENUS", ""))
    return ""


def _build_endpoints(cms_path: str, node_path: str) -> list[str]:
    out = []
    co = _cms_origin()
    no = _node_origin()
    if co and cms_path:
        out.append(co + cms_path)
    if no and node_path:
        out.append(no + node_path)
    return out


_LAST_ERROR = ""


def last_error() -> str:
    return _LAST_ERROR


def _set_error(msg: str):
    global _LAST_ERROR
    _LAST_ERROR = str(msg or "")


def cache_dir() -> Path:
    if _BoxApi is not None and hasattr(_BoxApi, "data_dir"):
        try:
            return Path(_BoxApi.data_dir())
        except Exception:
            pass
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / "JX3KeyMover"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path.home()
    return d


def cache_file() -> Path:
    return cache_dir() / "baizhan_cache.json"


# ════════════════════════════════════════════════════════════════
#  ① 本地 LM_Monster (monster_skills.db) 路径探测与 Lua 二进制解码
# ════════════════════════════════════════════════════════════════
def _lm_rel(tag: str) -> str:
    t = tag if tag in ("@zhcn_hd", "@zhcn_exp") else "@zhcn_hd"
    return os.path.join("interface", "lm#data", "!all-users" + t, "userdata", "monster_skills.db")


def find_monster_db(override: str = "") -> str:
    """定位本机 ``lm#data\\!all-users@zhcn_hd\\userdata\\monster_skills.db``。"""
    src = str(override or "").strip()
    cands = []
    seen = set()

    def _add(path: str):
        if not path:
            return
        norm = os.path.normpath(path)
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            cands.append(norm)

    if src:
        if src.lower().endswith(".db") and os.path.isfile(src):
            _add(src)
        else:
            tag = server_tag(src)
            alt = "@zhcn_exp" if tag == "@zhcn_hd" else "@zhcn_hd"
            p = src
            for _ in range(6):
                _add(os.path.join(p, _lm_rel(tag)))
                _add(os.path.join(p, _lm_rel(alt)))
                _add(os.path.join(p, "lm#data", "!all-users" + tag, "userdata", "monster_skills.db"))
                _add(os.path.join(p, "lm#data", "!all-users" + alt, "userdata", "monster_skills.db"))
                nxt = os.path.dirname(p.rstrip("\\/"))
                if not nxt or nxt == p:
                    break
                p = nxt

    for hint in (_GAME_HINTS or ()):
        tag = server_tag(hint)
        _add(os.path.join(hint, _lm_rel(tag)))
        _add(os.path.join(hint, _lm_rel("@zhcn_exp" if tag == "@zhcn_hd" else "@zhcn_hd")))

    if _mingyi_money is not None and hasattr(_mingyi_money, "find_role_stat"):
        try:
            rs = _mingyi_money.find_role_stat(src)
            if rs:
                p = os.path.dirname(rs)
                for _ in range(5):
                    _add(os.path.join(p, "lm#data", "!all-users@zhcn_hd", "userdata", "monster_skills.db"))
                    _add(os.path.join(p, "lm#data", "!all-users@zhcn_exp", "userdata", "monster_skills.db"))
                    nxt = os.path.dirname(p.rstrip("\\/"))
                    if not nxt or nxt == p:
                        break
                    p = nxt
        except Exception:
            pass

    for p in cands:
        if os.path.isfile(p):
            return p

    try:
        for root in live_client_roots():
            tag = server_tag(root)
            for t in (tag, "@zhcn_exp" if tag == "@zhcn_hd" else "@zhcn_hd"):
                cand = os.path.join(root, _lm_rel(t))
                if os.path.isfile(cand):
                    return cand
    except Exception:
        pass
    return ""


def decode_lua_bin(blob: bytes):
    """解码 LM_Monster ``monster_skills.db`` 的 Lua 二进制序列化值。

    已实测格式：
    - ``b't'`` + uint16(LE) 键值对数量，随后依次为 key、val
    - ``b's'`` + uint16(LE) 字节长度 + GBK 字符串
    - ``b'n'`` + 8 字节 IEEE754 double(LE)
    - 兼容 ``b'b'``(1字节bool) / ``b'T'``(True) / ``b'F'``(False) / ``b'z'``(None)
    """
    if not blob:
        return None
    if isinstance(blob, memoryview):
        blob = bytes(blob)
    elif isinstance(blob, str):
        blob = blob.encode("latin1", "ignore")
    n = len(blob)

    def _read(pos: int):
        if pos >= n:
            return None, pos
        tag = blob[pos:pos + 1]
        pos += 1
        if tag == b"t":
            if pos + 2 > n:
                return {}, n
            cnt = struct.unpack_from("<H", blob, pos)[0]
            pos += 2
            d = {}
            for _ in range(cnt):
                if pos >= n:
                    break
                k, pos = _read(pos)
                v, pos = _read(pos)
                if k is not None:
                    d[k] = v
            return d, pos
        if tag == b"s":
            if pos + 2 > n:
                return "", n
            ln = struct.unpack_from("<H", blob, pos)[0]
            pos += 2
            raw = blob[pos:pos + ln]
            pos += ln
            try:
                return raw.decode("gb18030"), pos
            except Exception:
                return raw.decode("utf-8", "replace"), pos
        if tag == b"n":
            if pos + 8 > n:
                return 0, n
            val = struct.unpack_from("<d", blob, pos)[0]
            pos += 8
            if val == int(val) and abs(val) < (1 << 53):
                return int(val), pos
            return val, pos
        if tag == b"b":
            if pos + 1 > n:
                return False, n
            return bool(blob[pos]), pos + 1
        if tag == b"T":
            return True, pos
        if tag == b"F":
            return False, pos
        if tag == b"z":
            return None, pos
        return None, n

    val, _ = _read(0)
    return val


def parse_monster_times(raw) -> tuple[int, int] | None:
    """把茗伊 role_stat 的 ``monster`` 字段归一为 ``(随机次数, 定向次数)``。"""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)) and len(raw) >= 2:
        try:
            return int(raw[0] or 0), int(raw[1] or 0)
        except (TypeError, ValueError):
            return None
    if isinstance(raw, dict):
        a = raw.get(1, raw.get("1"))
        b = raw.get(2, raw.get("2"))
        if a is not None or b is not None:
            try:
                return int(a or 0), int(b or 0)
            except (TypeError, ValueError):
                return None
    return None


def format_monster_times(raw) -> str:
    pair = parse_monster_times(raw)
    if pair is None:
        return "—"
    return f"{pair[0]}+{pair[1]}"


def _load_role_stat_monster_map(root: str = "") -> dict[str, tuple[int, int]]:
    """按 guid 读取茗伊 role_stat 中的每周百战次数（12+6）。"""
    out: dict[str, tuple[int, int]] = {}
    if _mingyi_money is None:
        return out
    try:
        rows = (_mingyi_money.load_role_money(root=root)
                or _mingyi_money.load_role_stat_direct(root)
                or {})
    except Exception:
        rows = {}
    if not isinstance(rows, dict):
        return out
    for guid, rec in rows.items():
        if not isinstance(rec, dict):
            continue
        pair = parse_monster_times(rec.get("monster"))
        if pair is not None:
            out[str(guid)] = pair
    return out


def _open_sqlite_readonly(db_path: str):
    """以绝对只读方式打开 SQLite，避免游戏运行时锁库或写入副作用。"""
    norm = os.path.abspath(db_path).replace("\\", "/")
    if norm.startswith("//"):
        uri = "file:" + urllib.parse.quote(norm, safe="/:") + "?mode=ro&immutable=1"
    else:
        uri = "file:///" + urllib.parse.quote(norm.lstrip("/"), safe="/:") + "?mode=ro&immutable=1"
    try:
        return sqlite3.connect(uri, uri=True), ""
    except Exception:
        fd, tmp = tempfile.mkstemp(prefix="bz_ro_", suffix=".db")
        os.close(fd)
        shutil.copy2(db_path, tmp)
        return sqlite3.connect(tmp), tmp


def load_local_roles(root: str = "") -> tuple[list[dict], str]:
    """读取本机 ``monster_skills.db`` 全部角色百战数据，返回 ``(roles, db_path)``。"""
    _set_error("")
    db_path = find_monster_db(root)
    if not db_path:
        _set_error("未找到本机百战统计数据库（lm#data/.../monster_skills.db）")
        return [], ""

    monster_map = _load_role_stat_monster_map(root)
    roles: list[dict] = []
    con = None
    tmp_path = ""
    try:
        con, tmp_path = _open_sqlite_readonly(db_path)
        cur = con.execute("SELECT key, value FROM data")
        for key, val in cur.fetchall():
            obj = decode_lua_bin(val)
            if not isinstance(obj, dict):
                continue
            guid = str(obj.get("guid") or key or "").strip()
            name = str(obj.get("name") or guid or "未命名角色").strip()
            raw_levels = obj.get("levels")
            levels: dict[int, int] = {}
            if isinstance(raw_levels, dict):
                for sk, lv in raw_levels.items():
                    try:
                        sid = int(sk)
                        slv = int(lv)
                        if sid > 0 and slv > 0:
                            levels[sid] = slv
                    except (TypeError, ValueError):
                        continue
            mt = monster_map.get(guid)
            roles.append({
                "guid": guid,
                "name": name,
                "server": str(obj.get("server") or "").strip(),
                "region": str(obj.get("region") or "").strip(),
                "force": int(obj.get("force") or 0),
                "sex": int(obj.get("sex") or 0),
                "spirit": int(obj.get("spirit") or 0),
                "endurance": int(obj.get("endurance") or 0),
                "time": int(obj.get("time") or 0),
                "levels": levels,
                "monster_times": mt,
            })
    except Exception as e:
        _set_error(f"读取 monster_skills.db 失败：{e}")
        return [], db_path
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    roles.sort(key=lambda r: (int(r.get("time") or 0), int(r.get("spirit") or 0)), reverse=True)
    return roles, db_path


# ════════════════════════════════════════════════════════════════
#  ② 魔盒百战地图 / 首领 / 技能静态兜底 + 在线拉取与本地缓存
# ════════════════════════════════════════════════════════════════
BUILTIN_EFFECTS: dict[str, dict] = {
    "1": {"id": "1", "name": "因陀罗的胜机", "short": "+500", "color": "#C98A1A", "icon": 4533, "desc": "击败首领额外获取500个修罗之印。"},
    "2": {"id": "2", "name": "阿修罗的悟性", "short": "秒杀+100", "color": "#D65B7A", "icon": 13548, "desc": "直接获得100个修罗之印，并在下次与首领的战斗中直接击败首领。"},
    "3": {"id": "3", "name": "阿修罗的幸运", "short": "稀有+120", "color": "#D98A1C", "icon": 13547, "desc": "本层稀有招式要诀出现率提高，击败首领额外获得120个修罗之印。"},
    "4": {"id": "4", "name": "因陀罗的护佑", "short": "随机+100", "color": "#2E9A68", "icon": 3313, "desc": "获得一个随机前进次数，直接获得100个修罗之印。"},
    "5": {"id": "5", "name": "因陀罗的策略", "short": "退6翻倍", "color": "#9B7A14", "icon": 4577, "desc": "后跃六步，下一次随机前进上限翻倍，直接获得50个修罗之印。"},
    "6": {"id": "6", "name": "因陀罗的战术", "short": "进6减半", "color": "#2C82B5", "icon": 4543, "desc": "前跃六步，下一次随机前进上限减半，直接获得50个修罗之印。"},
    "7": {"id": "7", "name": "阿修罗的本性", "short": "+200", "color": "#C44D3D", "icon": 4558, "desc": "击败首领额外获得200个修罗之印。"},
    "8": {"id": "8", "name": "阿修罗的愤怒", "short": "退3+120", "color": "#B84752", "icon": 4576, "desc": "后跃三步，击败首领额外获得120个修罗之印。"},
    "9": {"id": "9", "name": "因陀罗的迂回", "short": "逆向前进", "color": "#2A8F6B", "icon": 4573, "desc": "获得逆向前进的机会。"},
}

# 魔盒实测官方效果图标 ID（0 为普通层蓝漩涡）
EFFECT_ICON_IDS: dict[str, int] = {
    "0": 18505,
    "1": 4533,
    "2": 13548,
    "3": 13547,
    "4": 3313,
    "5": 4577,
    "6": 4543,
    "7": 4558,
    "8": 4576,
    "9": 4573,
}

# 魔盒官方百战颜色与效果分类（源自 jx3box fb JS bundle）
SKILL_COLOR_MAP: dict[int, str] = {
    0: "无色",
    1: "无色",
    2: "黄",
    3: "蓝",
    4: "绿",
    5: "红",
    6: "紫",
    7: "黑",
}

SKILL_TYPE_NAMES: dict[int, str] = {
    1: "伤害",
    2: "精神值打击",
    3: "耐力值打击",
    4: "伤害增益技能",
    5: "打断",
    6: "驱散敌方增益",
    7: "驱散友军减益",
    8: "恢复精神值",
    9: "恢复耐力值",
    10: "控制效果技能",
    11: "生存技能",
    12: "召唤技能",
    13: "解除控制技能",
    14: "其他类型技能",
}

BUILTIN_SKILLS: dict[int, dict] = {
    30131: {"id": 30131, "name": "破裂", "color": "绿", "color_id": 4, "tier": 1, "types": [3], "cd": "10秒", "distance": "4尺",
            "cost": "精神", "desc": "对目标造成耐力打击并附加持续伤害效果“流血”。"},
    30535: {"id": 30535, "name": "空穴来风", "color": "紫", "color_id": 6, "tier": 1, "types": [2, 8], "cd": "10秒", "distance": "10尺",
            "cost": "精神", "desc": "精神打击技，释放一定次数后对敌方目标及其周围单位造成伤害和精神打击。"},
    30687: {"id": 30687, "name": "帝骖龙翔", "color": "蓝", "color_id": 3, "tier": 1, "types": [2, 10], "cd": "30秒", "distance": "",
            "cost": "精神/耐力", "desc": "以自身为中心对周围目标造成精神打击并击破蓝色破绽。"},
    30620: {"id": 30620, "name": "阴阳术退散", "color": "蓝", "color_id": 3, "tier": 1, "types": [2, 6, 11], "cd": "30秒", "distance": "100尺",
            "cost": "精神", "desc": "驱散目标增益并造成精神伤害，破蓝色破绽核心技能。"},
    30787: {"id": 30787, "name": "黑煞落贪狼", "color": "黄", "color_id": 2, "tier": 1, "types": [1, 3, 10], "cd": "60秒", "distance": "20尺",
            "cost": "耐力", "desc": "跃向目标砸下高额伤害与耐力打击，百战核心爆发输出技能。"},
    30550: {"id": 30550, "name": "仇恨咆哮", "color": "红", "color_id": 5, "tier": 1, "types": [1, 2], "cd": "30秒", "distance": "",
            "cost": "耐力", "desc": "强制目标攻击自身并击破红色破绽。"},
    30536: {"id": 30536, "name": "特制金创药", "color": "无色", "color_id": 0, "tier": 1, "types": [7, 9, 11], "cd": "10秒", "distance": "",
            "cost": "精神", "desc": "回复友方目标气血与耐力。"},
    30642: {"id": 30642, "name": "五灵加护", "color": "黑", "color_id": 7, "tier": 3, "types": [1, 2, 3, 4, 5, 6, 7, 10, 11], "cd": "无调息时间", "distance": "30尺",
            "cost": "精神", "desc": "为友方提供强力减伤与精神/耐力回复。"},
    39215: {"id": 39215, "name": "引燃", "color": "红", "color_id": 5, "tier": 1, "types": [1, 3], "cd": "60秒", "distance": "",
            "cost": "精神", "desc": "点燃目标并造成持续伤害与高额精神打击。"},
    30793: {"id": 30793, "name": "飞云回转刀", "color": "黄", "color_id": 2, "tier": 1, "types": [2, 4], "cd": "60秒", "distance": "",
            "cost": "耐力", "desc": "掷出回旋刀气多次命中目标并造成高额耐力打击。"},
    30592: {"id": 30592, "name": "一闪天诛", "color": "黄", "color_id": 2, "tier": 1, "types": [1, 3, 10], "cd": "30秒", "distance": "",
            "cost": "耐力", "desc": "蓄力后斩出强力剑气，高额伤害与耐力打击。"},
}

BUILTIN_BOSS_GUIDES: dict[str, dict] = {
    "秦雷": {
        "drops": ["黑煞落贪狼", "冲炎枪", "短歌一觞"],
        "recommend": ["黑煞落贪狼", "一闪天诛", "飞云回转刀", "阴阳术退散", "引燃"],
        "tip": "注意避开骑兵冲锋与范围红圈，破绽窗口集中爆发。",
    },
    "华鹤炎": {
        "drops": ["飞云回转刀", "枪法炎罗", "短歌万劫"],
        "recommend": ["黑煞落贪狼", "一闪天诛", "引燃", "帝骖龙翔", "阴阳术退散"],
        "tip": "注意驱散增益与规避火圈，红/蓝破绽阶段集中输出。",
    },
    "韦柔丝": {
        "drops": ["一闪天诛", "花钱消灾", "血涂风暴"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "阴阳术退散", "引燃", "特制金创药"],
        "tip": "留意血线与驱散时机，蓝破绽及时打断/驱散。",
    },
    "源明雅": {
        "drops": ["阴阳术退散", "尸鬼封烬", "厄毒爆发"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "一闪天诛", "帝骖龙翔", "特制金创药"],
        "tip": "及时处理式神与蓝破绽，精神消耗较高注意续航。",
    },
    "冯度": {
        "drops": ["花钱消灾", "飞云回转刀", "骰子戏法"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "引燃"],
        "tip": "注意躲避骰子与宝箱陷阱，黄/红破绽爆发带走。",
    },
    "谢云流·青年": {
        "drops": ["一闪天诛", "居合贯诚", "剑心通明"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "阴阳术退散", "帝骖龙翔", "五灵加护"],
        "tip": "高频剑气伤害较高，留减伤与回耐技能应对居合。",
    },
    "谢云流": {
        "drops": ["一闪天诛", "居合贯诚", "剑心通明"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "阴阳术退散", "五灵加护"],
        "tip": "注意躲避扇形剑气与气场爆发，及时击破破绽。",
    },
    "悉达罗摩": {
        "drops": ["厄毒爆发", "厄毒掌法", "毒指功"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "飞云回转刀", "特制金创药", "五灵加护"],
        "tip": "注意处理毒雾与驱散毒性增益，奶妈保持精耐健康。",
    },
    "鬼影小次郎": {
        "drops": ["一闪天诛", "孤傲战鳍", "横绝八荒"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "引燃", "帝骖龙翔"],
        "tip": "真假身与居合面向注意背对/躲开，破绽期集中打耐。",
    },
    "方宇谦": {
        "drops": ["帝骖龙翔", "定波式", "归潮长生法"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "阴阳术退散"],
        "tip": "紫/蓝破绽较多，留对应颜色技能打精耐。",
    },
    "陆寻": {
        "drops": ["黑煞落贪狼", "冲炎枪", "赤龙瞪目"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "仇恨咆哮", "特制金创药"],
        "tip": "冲锋点名注意分散，破绽期爆发压血。",
    },
    "罗翼": {
        "drops": ["破裂", "疯狂疾走", "暗狼袭爪"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "引燃", "破裂"],
        "tip": "经典低层/中层首领，留意点名追击与绿/红破绽。",
    },
    "钱宗龙": {
        "drops": ["仇恨咆哮", "兵犬丸", "俯阵熊突"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "引燃"],
        "tip": "双首领注意控好仇恨与站位，避免同时吃到高伤。",
    },
    "杜姬欣": {
        "drops": ["花钱消灾", "含笑半步颠", "特制金创药"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "飞云回转刀", "引燃"],
        "tip": "及时驱散增益并处理场中召唤物。",
    },
    "程沐华": {
        "drops": ["扁鹊推手", "特制金创药", "五灵加护"],
        "recommend": ["黑煞落贪狼", "一闪天诛", "阴阳术退散", "引燃"],
        "tip": "打断回血读条，控制好精神消耗。",
    },
    "上杉勇刀": {
        "drops": ["傲然刀势", "飞云回转刀", "横绝八荒"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "五灵加护"],
        "tip": "大范围刀气注意躲避或开减伤硬吃。",
    },
    "肖童": {
        "drops": ["毒刃重击", "厄毒掌法", "蝮蛇召唤"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "飞云回转刀", "引燃"],
        "tip": "异体首领肖红同源掉落，注意躲毒蛇与驱散。",
    },
    "肖红": {
        "drops": ["毒刃重击", "厄毒掌法", "蝮蛇召唤"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "飞云回转刀", "引燃"],
        "tip": "异体首领（对应肖童掉落），注意红圈与毒性 debuff。",
    },
    "提多罗吒": {
        "drops": ["短歌垂链", "短歌万劫", "五灵加护"],
        "recommend": ["黑煞落贪狼", "一闪天诛", "阴阳术退散", "帝骖龙翔"],
        "tip": "注意音波与木人机制，蓝/紫破绽期集火。",
    },
    "卫栖梧": {
        "drops": ["百步缠丝手", "飞云回转刀", "斗转金移"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "引燃"],
        "tip": "留意返首刀气与真气爆发，及时破绽。",
    },
    "牡丹": {
        "drops": ["红蝠掠影", "含笑半步颠", "阴阳术退散"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "一闪天诛", "特制金创药"],
        "tip": "注意红圈与魅惑点名，蓝破绽及时驱散。",
    },
    "萧沙": {
        "drops": ["黑煞落贪狼", "帝骖龙翔", "赤龙瞪目"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "一闪天诛", "五灵加护", "特制金创药"],
        "tip": "高层高压首领，注意龙吼范围伤害与团队精耐回复。",
    },
    "阿依努尔": {
        "drops": ["引燃", "暗龙火冲", "赤龙瞪目"],
        "recommend": ["黑煞落贪狼", "一闪天诛", "阴阳术退散", "特制金创药"],
        "tip": "火焰范围伤害高，躲好火圈并把握红/蓝破绽。",
    },
    "钱南撰": {
        "drops": ["花钱消灾", "兵犬丸", "冲炎枪"],
        "recommend": ["黑煞落贪狼", "飞云回转刀", "引燃", "一闪天诛"],
        "tip": "注意流星锤范围伤害，破绽期集中输出。",
    },
    "黑齿元祐": {
        "drops": ["厄毒爆发", "毒指功", "蝮蛇召唤"],
        "recommend": ["阴阳术退散", "黑煞落贪狼", "飞云回转刀", "特制金创药"],
        "tip": "留意蜘蛛与毒圈，及时驱散与解毒。",
    },
}


def _http_get_json(url: str, timeout: float = 10.0):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/plain, */*",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw)


def _unwrap_list(obj) -> list:
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for k in ("data", "list", "rows", "items", "result"):
            v = obj.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                for subk in ("data", "list", "rows", "items"):
                    sv = v.get(subk)
                    if isinstance(sv, list):
                        return sv
    return []


def _strip_html(text: str) -> str:
    if not text:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(text), flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def _pick(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


_EFFECT_STYLE: dict[str, tuple[str, str]] = {
    "1": ("+500", "#C98A1A"),
    "2": ("秒杀+100", "#D65B7A"),
    "3": ("稀有+120", "#D98A1C"),
    "4": ("随机+100", "#2E9A68"),
    "5": ("退6翻倍", "#9B7A14"),
    "6": ("进6减半", "#2C82B5"),
    "7": ("+200", "#C44D3D"),
    "8": ("退3+120", "#B84752"),
    "9": ("逆向前进", "#2A8F6B"),
}


def _normalize_effect(raw: dict) -> tuple[str, dict]:
    raw_id = _pick(raw, "nID", "id", "nEffectID", "effect_id", "key", default="")
    eid = str(raw_id).strip()
    name = str(_pick(raw, "szName", "name", "title", "reward", default="") or "").strip()
    if eid == "0" or name == "无":
        return "", {}
    desc = _strip_html(str(_pick(raw, "szDescription", "desc", "szDesc", "description", "buff", default="") or ""))
    try:
        icon = int(_pick(raw, "dwIconID", "nIconID", "icon_id", "icon", default=0) or 0)
    except (TypeError, ValueError):
        icon = 0
    if icon <= 0:
        icon = int(EFFECT_ICON_IDS.get(eid, 0) or 0)
    sty_short, sty_color = _EFFECT_STYLE.get(eid, (name[:4] if name else eid, "#C98A1A"))
    tag = str(_pick(raw, "tag", "short", "abbr", default="") or sty_short)
    color = str(_pick(raw, "color", default="") or sty_color)
    return eid or name, {"id": eid, "name": name or eid, "short": tag, "desc": desc, "color": color, "icon": icon}


def _normalize_skill(raw: dict) -> dict | None:
    skill_obj = raw.get("Skill") if isinstance(raw.get("Skill"), dict) else {}
    parsed = raw.get("ParsedSkill") if isinstance(raw.get("ParsedSkill"), dict) else {}
    # 优先取 dwOutSkillID：与本机 monster_skills.db 技能 ID 151/151 精确对应
    try:
        sid = int(_pick(raw, "dwOutSkillID", "dwSkillID", "nSkillID", "skill_id", default=0)
                  or _pick(skill_obj, "SkillID", "id", default=0)
                  or _pick(raw, "SkillID", "id", default=0) or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid <= 0:
        return None
    try:
        in_id = int(_pick(raw, "dwInSkillID", default=0) or 0)
    except (TypeError, ValueError):
        in_id = 0
    name = str(
        _pick(raw, "szSkillName", "szName", "Name", "name", default="")
        or _pick(skill_obj, "Name", "SkillName", default="")
        or ""
    ).strip()
    if not name:
        name = f"技能 #{sid}"
    try:
        icon = int(_pick(skill_obj, "IconID", "nIconID", "icon_id", default=0)
                   or _pick(raw, "nIconID", "IconID", "icon_id", "icon", default=0) or 0)
    except (TypeError, ValueError):
        icon = 0
    raw_color = _pick(raw, "nColor", "szColor", "color", "type_name", default="")
    color_id = 0
    if isinstance(raw_color, (int, float)) or (isinstance(raw_color, str) and raw_color.strip().isdigit()):
        color_id = int(raw_color)
        color = SKILL_COLOR_MAP.get(color_id, "无色")
    else:
        cs = str(raw_color if raw_color is not None else "").strip().lower()
        name_map = {
            "white": "无色", "none": "无色", "无色": "无色", "白": "无色",
            "yellow": "黄", "黄": "黄", "blue": "蓝", "蓝": "蓝",
            "green": "绿", "绿": "绿", "red": "红", "红": "红",
            "purple": "紫", "紫": "紫", "black": "黑", "黑": "黑",
        }
        color = name_map.get(cs, str(raw_color or "无色").strip() or "无色")
    types = []
    raw_types = raw.get("szType")
    if isinstance(raw_types, list):
        for t in raw_types:
            try:
                ti = int(t)
                if ti > 0 and ti not in types:
                    types.append(ti)
            except (TypeError, ValueError):
                continue
    try:
        tier = int(_pick(raw, "nCost", "tier", "level_req", "nLevel", default=0) or 0)
    except (TypeError, ValueError):
        tier = 0

    raw_desc = (
        _pick(parsed, "desc", default="")
        or _pick(skill_obj, "HelpDesc", "SimpleDesc", "Desc", default="")
        or _pick(raw, "szDesc", "Desc", "desc", "SimpleDesc", "SpecialDesc", "description", default="")
        or ""
    )
    desc = _strip_html(str(raw_desc).replace("\\n", "\n"))

    cd = str(_pick(raw, "szCD", "cd", "nCD", "cooldown", default="") or "").strip()
    if cd.isdigit():
        cd = f"{cd}秒"
    dist = str(_pick(raw, "szDistance", "distance", "nDistance", default="") or "").strip()
    if dist.isdigit():
        dist = f"{dist}尺"

    # 从 ParsedSkill.tooltip 二维 HTML 表格里提取距离与调息时间
    tooltip = parsed.get("tooltip")
    if isinstance(tooltip, list) and (not cd or not dist):
        cells = []
        for row in tooltip:
            if isinstance(row, list):
                for cell in row:
                    txt = _strip_html(str(cell or ""))
                    if txt:
                        cells.append(txt)
        for txt in cells:
            if not dist:
                md = re.search(r"距离[：:]\s*([^\s]+(?:\s*尺)?)", txt)
                if md:
                    val = md.group(1).replace(" ", "")
                    if val and val != "无":
                        dist = val
            if not cd:
                mc = re.search(r"(\d+\s*秒)调息|无调息时间", txt)
                if mc:
                    cd = mc.group(1).replace(" ", "") if mc.group(1) else "无调息时间"

    cost_parts = []
    sc = _pick(raw, "nSpiritCost", "spirit_cost", default=None)
    ec = _pick(raw, "nEnduranceCost", "endurance_cost", default=None)
    if sc:
        cost_parts.append(f"精神 {sc}")
    if ec:
        cost_parts.append(f"耐力 {ec}")
    cost = " / ".join(cost_parts) or str(_pick(raw, "cost", default="") or "")
    if not cost and desc:
        if "精神" in desc[:60] and "耐力" in desc[:60]:
            cost = "精神/耐力"
        elif "耐力" in desc[:40]:
            cost = "耐力"
        elif "精神" in desc[:40]:
            cost = "精神"

    bosses = []
    raw_bosses = _pick(raw, "szBossName", "bosses", "boss_names", "drop_bosses", "source", default=None)
    if isinstance(raw_bosses, list):
        for b in raw_bosses:
            bn = b.get("name") if isinstance(b, dict) else str(b or "")
            bn = str(bn or "").strip()
            if bn and bn not in bosses:
                bosses.append(bn)
    elif isinstance(raw_bosses, str) and raw_bosses.strip():
        for part in re.split(r"[,，、/|]", raw_bosses):
            part = part.strip()
            if part and part not in bosses:
                bosses.append(part)
    try:
        sex = int(_pick(raw, "nSex", "sex", default=0) or 0)
    except (TypeError, ValueError):
        sex = 0
    if sex not in (1, 2):
        sex = SKILL_SEX_BY_ID.get(sid, SKILL_SEX_BY_NAME.get(name, 0))
    return {
        "id": sid,
        "in_id": in_id,
        "name": name,
        "icon": icon,
        "color": color,
        "color_id": color_id,
        "types": types,
        "tier": tier,
        "sex": sex,
        "cd": cd,
        "distance": dist,
        "cost": cost,
        "desc": desc,
        "bosses": bosses,
    }


def _normalize_boss(raw: dict) -> dict | None:
    name = str(_pick(raw, "szName", "boss_name", "name", "Name", default="") or "").strip()
    try:
        bid = int(_pick(raw, "dwNpcID", "dwBossID", "nBossID", "boss_id", "id", default=0) or 0)
    except (TypeError, ValueError):
        bid = 0
    if not name and bid <= 0:
        return None
    if not name:
        return None
    avatar = str(_pick(raw, "avatar", "img", "image", "icon_url", "portrait", default="") or "").strip()
    if not avatar:
        img_path = str(raw.get("ImagePath") or "").strip()
        img_frame = raw.get("ImageFrame")
        m_img = re.search(r"\\([^\\]+)\.", img_path)
        if m_img and img_frame is not None and str(img_frame).strip() != "":
            try:
                avatar = f"https://img.jx3box.com/pve/baizhan/{m_img.group(1).lower()}_{int(img_frame)}.png"
            except (TypeError, ValueError):
                avatar = "https://img.jx3box.com/pve/baizhan/fbcdpanel02_51.png"
        else:
            avatar = "https://img.jx3box.com/pve/baizhan/fbcdpanel02_51.png"
    try:
        icon_id = int(_pick(raw, "icon", "icon_id", "nIconID", default=0) or 0)
    except (TypeError, ValueError):
        icon_id = 0
    in_skills = []
    if isinstance(raw.get("szSkill"), list):
        for s in raw["szSkill"]:
            try:
                si = int(s)
                if si > 0:
                    in_skills.append(si)
            except (TypeError, ValueError):
                continue
    drops = []
    for k in ("skills", "drop_skills", "drops", "skill_list"):
        v = raw.get(k)
        if isinstance(v, list) and v:
            for it in v:
                if isinstance(it, dict):
                    nm = str(_pick(it, "name", "szName", "skill_name", default="") or "").strip()
                    sid = _pick(it, "id", "dwSkillID", "skill_id", default=0)
                    if nm or sid:
                        drops.append({"id": int(sid or 0), "name": nm})
                elif isinstance(it, (int, float)):
                    drops.append({"id": int(it), "name": ""})
                elif isinstance(it, str) and it.strip():
                    drops.append({"id": 0, "name": it.strip()})
            break
    recommend = []
    for k in ("recommend", "recommend_skills", "suggest_skills", "carry_skills"):
        v = raw.get(k)
        if isinstance(v, list) and v:
            for it in v:
                if isinstance(it, dict):
                    nm = str(_pick(it, "name", "szName", "skill_name", default="") or "").strip()
                    sid = _pick(it, "id", "dwSkillID", "skill_id", default=0)
                    if nm or sid:
                        recommend.append({"id": int(sid or 0), "name": nm})
                elif isinstance(it, (int, float)):
                    recommend.append({"id": int(it), "name": ""})
                elif isinstance(it, str) and it.strip():
                    recommend.append({"id": 0, "name": it.strip()})
            break
    tip = _strip_html(str(_pick(raw, "tip", "desc", "strategy", "note", default="") or ""))
    return {
        "id": bid,
        "name": name,
        "avatar": avatar,
        "icon": icon_id,
        "in_skills": in_skills,
        "drops": drops,
        "recommend": recommend,
        "tip": tip,
    }


def _normalize_map_entry(raw: dict, idx: int, effects_map: dict, bosses_by_id: dict) -> dict:
    try:
        floor = int(_pick(raw, "level", "dwIndex", "index", "floor", "nIndex", default=idx + 1) or (idx + 1))
    except (TypeError, ValueError):
        floor = idx + 1
    try:
        bid = int(_pick(raw, "dwBossID", "boss_id", "nBossID", "bossId", default=0) or 0)
    except (TypeError, ValueError):
        bid = 0
    boss_name = str(_pick(raw, "bossName", "boss_name", "szName", "name", default="") or "").strip()
    if not boss_name and bid in bosses_by_id:
        boss_name = bosses_by_id[bid].get("name", "")
    if isinstance(raw.get("boss"), dict):
        bobj = raw["boss"]
        boss_name = boss_name or str(_pick(bobj, "name", "szName", default="") or "").strip()
        if not bid:
            try:
                bid = int(_pick(bobj, "id", "dwBossID", default=0) or 0)
            except (TypeError, ValueError):
                bid = 0
    elite = bool(_pick(raw, "bElite", "elite", "is_elite", "isElite", default=False))
    eff_raw_id = _pick(raw, "nEffectID", "dwEffectID", "effect_id", "effectId", default="")
    eff_id = str(eff_raw_id if eff_raw_id is not None else "").strip()
    eff_name = str(_pick(raw, "effect_name", "effectName", default="") or "").strip()
    eff_obj = None
    if isinstance(raw.get("effect"), dict):
        _, eff_obj = _normalize_effect(raw["effect"])
        if not eff_obj:
            eff_obj = None
    elif eff_id and eff_id != "0" and eff_id in effects_map:
        eff_obj = effects_map[eff_id]
    elif eff_name and eff_name != "无":
        eff_obj = effects_map.get(eff_name) or {
            "id": eff_id, "name": eff_name, "short": eff_name[:2], "desc": "", "color": "#E9C46A"
        }
    return {
        "floor": floor,
        "boss_id": bid,
        "boss_name": boss_name or "未知首领",
        "elite": elite,
        "effect": eff_obj,
    }


def load_cached_box_data() -> dict:
    """读取本地磁盘缓存的魔盒百战地图/首领/技能数据（不存在则返回干净内置结构）。"""
    base = {
        "updated_at": 0,
        "map_start": "",
        "source": "builtin",
        "map": [],
        "bosses": {},
        "skills": {str(k): dict(v) for k, v in BUILTIN_SKILLS.items()},
        "effects": dict(BUILTIN_EFFECTS),
    }
    p = cache_file()
    if p.is_file():
        try:
            raw = json.loads(p.read_text("utf-8"))
            if isinstance(raw, dict):
                base["updated_at"] = int(raw.get("updated_at") or 0)
                base["map_start"] = str(raw.get("map_start") or "")
                base["source"] = str(raw.get("source") or "cache")
                if isinstance(raw.get("map"), list):
                    base["map"] = raw["map"]
                if isinstance(raw.get("bosses"), dict):
                    base["bosses"].update(raw["bosses"])
                if isinstance(raw.get("skills"), dict):
                    base["skills"].update(raw["skills"])
                if isinstance(raw.get("effects"), dict):
                    base["effects"].update(raw["effects"])
        except Exception:
            pass
    _enrich_cross_refs(base)
    return base


def save_cached_box_data(data: dict):
    try:
        p = cache_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    except Exception:
        pass


def _enrich_cross_refs(data: dict):
    """把首领掉落、推荐携带、技能掉落来源互相补齐（在线优先，内置兜底）。"""
    skills: dict[str, dict] = data.setdefault("skills", {})
    bosses: dict[str, dict] = data.setdefault("bosses", {})
    name_to_sid: dict[str, int] = {}
    for sk, sv in skills.items():
        if not isinstance(sv, dict):
            continue
        nm = str(sv.get("name") or "").strip()
        try:
            sid = int(sv.get("id") or sk)
        except (TypeError, ValueError):
            continue
        if nm:
            name_to_sid[nm] = sid
        # 从技能自带的 szBossName（bosses）反向补全对应首领的掉落列表
        for bn in (sv.get("bosses") or ()):
            bn = str(bn or "").strip()
            if not bn:
                continue
            cur_b = bosses.setdefault(
                bn, {"id": 0, "name": bn, "avatar": "", "icon": 0, "drops": [], "recommend": [], "tip": ""}
            )
            dlist = cur_b.setdefault("drops", [])
            if not any((int(d.get("id") or 0) == sid and sid > 0) or str(d.get("name") or "").strip() == nm for d in dlist if isinstance(d, dict)):
                dlist.append({"id": sid, "name": nm})

    for bname, guide in BUILTIN_BOSS_GUIDES.items():
        cur = bosses.setdefault(
            bname, {"id": 0, "name": bname, "avatar": "", "icon": 0, "drops": [], "recommend": [], "tip": ""}
        )
        if not cur.get("drops"):
            cur["drops"] = [{"id": name_to_sid.get(nm, 0), "name": nm} for nm in guide.get("drops", ())]
        if not cur.get("recommend"):
            cur["recommend"] = [{"id": name_to_sid.get(nm, 0), "name": nm} for nm in guide.get("recommend", ())]
        if not cur.get("tip"):
            cur["tip"] = guide.get("tip", "")

    for bname, bobj in bosses.items():
        if not isinstance(bobj, dict):
            continue
        for it in (bobj.get("drops") or ()):
            if not isinstance(it, dict):
                continue
            sid = int(it.get("id") or 0)
            nm = str(it.get("name") or "").strip()
            if not sid and nm in name_to_sid:
                sid = name_to_sid[nm]
                it["id"] = sid
            if sid and str(sid) in skills:
                srec = skills[str(sid)]
                if not it.get("name"):
                    it["name"] = srec.get("name", "")
                blist = srec.setdefault("bosses", [])
                if bname not in blist:
                    blist.append(bname)
        for it in (bobj.get("recommend") or ()):
            if not isinstance(it, dict):
                continue
            sid = int(it.get("id") or 0)
            nm = str(it.get("name") or "").strip()
            if not sid and nm in name_to_sid:
                it["id"] = name_to_sid[nm]
            elif sid and not nm and str(sid) in skills:
                it["name"] = skills[str(sid)].get("name", "")


def fetch_box_baizhan_data(extra_skill_ids: list[int] | None = None, timeout: float = 10.0) -> tuple[dict, str]:
    """联网刷新魔盒百战地图、特殊效果、首领和技能数据并落盘缓存。"""
    data = load_cached_box_data()
    hits = []
    no = _node_origin()
    co = _cms_origin()

    # 1. 特殊效果（node /monster/effects?client=std）
    effects_map = dict(BUILTIN_EFFECTS)
    eff_urls = ([f"{no}/monster/effects?client=std"] if no else []) + ([f"{co}/api/cms/app/monster/effects"] if co else [])
    for url in eff_urls:
        try:
            raw = _http_get_json(url, timeout=timeout)
            lst = _unwrap_list(raw)
            if lst:
                fresh_eff = {}
                for it in lst:
                    if isinstance(it, dict):
                        ek, ev = _normalize_effect(it)
                        if ek:
                            fresh_eff[ek] = ev
                            if ev.get("name"):
                                fresh_eff[ev["name"]] = ev
                if fresh_eff:
                    effects_map = dict(BUILTIN_EFFECTS)
                    effects_map.update(fresh_eff)
                hits.append(f"效果({len(fresh_eff) // 2})")
                break
        except Exception:
            continue
    data["effects"] = effects_map

    # 2. 首领列表（node /monster/boss?client=std，以 dwNpcID 建索引供地图映射）
    bosses_by_id: dict[int, dict] = {}
    bosses: dict[str, dict] = {}
    boss_urls = ([f"{no}/monster/boss?client=std"] if no else []) + ([f"{co}/api/cms/app/monster/boss"] if co else [])
    for url in boss_urls:
        try:
            raw = _http_get_json(url, timeout=timeout)
            lst = _unwrap_list(raw)
            if lst:
                for it in lst:
                    if not isinstance(it, dict):
                        continue
                    nb = _normalize_boss(it)
                    if nb is None:
                        continue
                    old = bosses.get(nb["name"]) or {}
                    merged = dict(old)
                    for k, v in nb.items():
                        if v:
                            merged[k] = v
                    bosses[nb["name"]] = merged
                    if nb.get("id"):
                        bosses_by_id[int(nb["id"])] = merged
                hits.append(f"首领({len(bosses)})")
                break
        except Exception:
            continue
    if bosses:
        data["bosses"] = bosses

    # 3. 技能列表（node /monster/skills?client=std，用线上新鲜数据构建干净字典）
    skills: dict[str, dict] = {}
    skill_urls = ([f"{no}/monster/skills?client=std"] if no else []) + ([f"{co}/api/cms/app/monster/skills"] if co else [])
    for url in skill_urls:
        try:
            raw = _http_get_json(url, timeout=timeout)
            lst = _unwrap_list(raw)
            if lst:
                for it in lst:
                    if not isinstance(it, dict):
                        continue
                    ns = _normalize_skill(it)
                    if ns is None:
                        continue
                    skills[str(ns["id"])] = ns
                hits.append(f"技能({len(skills)})")
                break
        except Exception:
            continue
    if skills:
        # 仅补内置中线上缺失的条目，绝不用内置旧字段覆盖线上真实技能
        for k, v in BUILTIN_SKILLS.items():
            skills.setdefault(str(k), dict(v))
        data["skills"] = skills
    else:
        skills = dict(data.get("skills") or {})

    # 4. 本周地图（cms /api/cms/app/monster/map，1..130 层）
    map_urls = ([f"{co}/api/cms/app/monster/map"] if co else []) + ([f"{no}/monster/map?client=std"] if no else [])
    for url in map_urls:
        try:
            raw = _http_get_json(url, timeout=timeout)
            if isinstance(raw, dict) and isinstance(raw.get("data"), dict):
                ms = str(raw["data"].get("start") or "")
                if ms:
                    data["map_start"] = ms[:10]
            lst = _unwrap_list(raw)
            if lst:
                floors = [_normalize_map_entry(it, idx, effects_map, bosses_by_id)
                          for idx, it in enumerate(lst) if isinstance(it, dict)]
                floors.sort(key=lambda x: int(x.get("floor") or 0))
                if floors:
                    data["map"] = floors
                    hits.append(f"地图({len(floors)}层)")
                    break
        except Exception:
            continue

    _enrich_cross_refs(data)
    if hits:
        data["updated_at"] = int(time.time())
        data["source"] = "jx3box"
        save_cached_box_data(data)
        return data, "已同步魔盒数据：" + " · ".join(hits)
    return data, "在线同步暂不可用，已使用本地缓存/内置参考"


def fetch_single_skill_detail(skill_id: int, timeout: float = 8.0) -> dict | None:
    """按单个技能 ID 从魔盒 node 百战技能表补拉详情（名称/图标/描述/消耗/调息）。"""
    try:
        sid = int(skill_id)
    except (TypeError, ValueError):
        return None
    no = _node_origin()
    if sid <= 0 or not no:
        return None
    try:
        raw = _http_get_json(f"{no}/monster/skills?client=std", timeout=timeout)
        lst = _unwrap_list(raw)
        for it in lst:
            if not isinstance(it, dict):
                continue
            out_id = int(it.get("dwOutSkillID") or 0)
            in_id = int(it.get("dwInSkillID") or 0)
            if sid in (out_id, in_id):
                ns = _normalize_skill(it)
                if ns:
                    return ns
    except Exception:
        return None
    return None


# ════════════════════════════════════════════════════════════════
#  ③ 核心主流技能列表 & 多端云同步角色进度（baizhan_roles_sync.json）
# ════════════════════════════════════════════════════════════════
CORE_SKILL_NAMES: tuple[str, ...] = (
    "黑煞落贪狼", "一闪天诛", "皓莲望月", "灵虫召唤",
    "引燃", "万花金创药", "特制金创药", "阴阳术退散",
    "枪法炎罗", "五行术土遁", "花钱消灾", "漾剑式",
    "三阳穿心掌", "霞月长针", "帝骖龙翔", "飞云回转刀",
)

OVERVIEW_CORE_COLS: tuple[tuple[str, str], ...] = (
    ("黑煞落贪狼", "黑煞"),
    ("一闪天诛", "天诛"),
    ("皓莲望月", "皓莲"),
    ("灵虫召唤", "灵虫"),
    ("引燃", "引燃"),
    ("万花金创药", "万花"),
    ("特制金创药", "特制"),
    ("阴阳术退散", "阴阳"),
)


def sync_roles_path() -> str:
    base = os.environ.get("APPDATA") or str(Path.home())
    return os.path.join(base, "JX3KeyMover", "baizhan_roles_sync.json")


def _clean_sync_role(r: dict) -> dict | None:
    if not isinstance(r, dict):
        return None
    guid = str(r.get("guid") or "").strip()
    if not guid:
        return None
    raw_lv = r.get("levels") if isinstance(r.get("levels"), dict) else {}
    levels: dict[str, int] = {}
    for k, v in raw_lv.items():
        try:
            sk = str(int(k))
            iv = int(v or 0)
        except (TypeError, ValueError):
            continue
        if iv > 0:
            levels[sk] = iv
    mt = parse_monster_times(r.get("monster_times"))
    try:
        ts = float(r.get("time") or 0)
    except (TypeError, ValueError):
        ts = 0.0
    out = {
        "guid": guid,
        "name": str(r.get("name") or guid).strip(),
        "server": str(r.get("server") or "").strip(),
        "force": int(r.get("force") or 0),
        "spirit": int(r.get("spirit") or 0),
        "endurance": int(r.get("endurance") or 0),
        "time": int(ts) if ts > 0 else 0,
        "levels": levels,
    }
    if mt is not None:
        out["monster_times"] = [int(mt[0]), int(mt[1])]
    return out


def load_synced_roles(path: str = "") -> dict[str, dict]:
    p = path or sync_roles_path()
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    roles = raw.get("roles")
    if not isinstance(roles, dict):
        return {}
    out: dict[str, dict] = {}
    for guid, r in roles.items():
        cr = _clean_sync_role(r if isinstance(r, dict) else {})
        if cr is not None:
            out[cr["guid"]] = cr
    return out


def save_synced_roles(roles_list: list[dict], path: str = "") -> bool:
    p = path or sync_roles_path()
    existing = load_synced_roles(p)
    dirty = False
    for r in (roles_list or ()):
        cr = _clean_sync_role(r)
        if cr is None:
            continue
        prev = existing.get(cr["guid"])
        if prev is None:
            existing[cr["guid"]] = cr
            dirty = True
            continue
        if int(cr.get("time") or 0) > int(prev.get("time") or 0) or (
            int(cr.get("time") or 0) == int(prev.get("time") or 0) and cr != prev
        ):
            existing[cr["guid"]] = cr
            dirty = True
    if not dirty:
        return False
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": 1, "roles": existing}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def merge_local_and_synced_roles(local_roles: list[dict], synced_map: dict[str, dict]) -> list[dict]:
    by_guid: dict[str, dict] = {}
    for r in (local_roles or ()):
        if not isinstance(r, dict):
            continue
        guid = str(r.get("guid") or "").strip()
        if not guid:
            continue
        rc = dict(r)
        rc["source"] = "local"
        by_guid[guid] = rc
    for guid, sr in (synced_map or {}).items():
        if not isinstance(sr, dict):
            continue
        sg = str(sr.get("guid") or guid).strip()
        if not sg:
            continue
        levels_int: dict[int, int] = {}
        for k, v in (sr.get("levels") or {}).items():
            try:
                levels_int[int(k)] = int(v or 0)
            except (TypeError, ValueError):
                continue
        s_copy = {
            "guid": sg,
            "name": str(sr.get("name") or sg),
            "server": str(sr.get("server") or ""),
            "force": int(sr.get("force") or 0),
            "spirit": int(sr.get("spirit") or 0),
            "endurance": int(sr.get("endurance") or 0),
            "time": int(sr.get("time") or 0),
            "levels": levels_int,
            "monster_times": parse_monster_times(sr.get("monster_times")),
            "source": "cloud",
        }
        cur = by_guid.get(sg)
        if cur is None:
            by_guid[sg] = s_copy
        elif int(s_copy.get("time") or 0) > int(cur.get("time") or 0):
            s_copy["source"] = "cloud"
            by_guid[sg] = s_copy
    out = list(by_guid.values())
    out.sort(key=lambda r: (int(r.get("time") or 0), int(r.get("spirit") or 0)), reverse=True)
    return out
