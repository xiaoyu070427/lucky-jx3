# -*- coding: utf-8 -*-
"""茗伊任务统计：直读本机 task_stat.jx3dat（全角色任务快照）。

数据源（只读、不联网取数据本身）：
  <客户端>/interface/my#data/!all-users@zhcn_hd/userdata/role_statistics/task_stat.jx3dat
  与 role_stat.jx3dat 同一套 AES-128-CBC + manifest seed 派生：
  同域 manifest.jx3dat（固定密钥解开）里 ["userdata/role_statistics/task_stat.jx3dat"]
  就是 32 位 HEX seed → key = md5(transform(seed) + SUFFIX_A)，零 IV 解密后跳过
  第一块（CNDK 容器头）即 GBK Lua 明文：
    { [guid] = { name, force, camp, level, region, server, time,
                 tTaskInfo = {[任务ID]=状态}, tBuffInfo = {["增益ID_参数"]=状态} } }

任务栏目定义（哪些任务ID归哪一列、日常/周常、门派/阵营分支）从
  <客户端>/interface/MY/MY_RoleStatistics/data/task/zhcn_hd.jx3dat
解析，文件缺失时用内置兜底（当前赛季）。
状态值：1=可接 2=已接 3=可交 4=完成，6/其它=不可/无 → 显示「--」。
日常/周常快照只在当前刷新周期内有效（每日 07:00、周一 07:00 刷新）。

大战 / 武林通鉴×3 四列由游戏活动接口动态给任务 ID，离线无法直接调用：
这里扫描各角色 tTaskInfo 里「非固定栏目」的活跃任务 ID，用魔盒免费任务接口
（node.jx3box.com/quest?id=…，只取名称/类型/秘境ID，结果缓存在
%APPDATA%/JX3KeyMover/task_quest_meta.json）按名称/目标/秘境分类归入这四列；
无网络时用当前赛季已知 ID 兜底，之前分类过的 ID 缓存也一直有效。
"""

import datetime
import json
import os
import re
import time
import urllib.request

try:
    from jcl_calc import _GAME_HINTS, data_rel, live_client_roots, server_tag
except Exception:                                   # noqa: BLE001
    _GAME_HINTS = []

    def server_tag(_s=""):
        return "@zhcn_hd"

    def data_rel(source="", filename="task_stat.jx3dat"):
        return os.path.join("interface", "my#data", "!all-users" + server_tag(source),
                            "userdata", "role_statistics", filename)

    def live_client_roots():
        return []

try:
    import mingyi_money as _mm
except Exception:                                   # noqa: BLE001
    _mm = None

try:
    from jcl_calc import FORCE_CN as _FORCE_CN, force_norm as _force_norm
except Exception:                                   # noqa: BLE001
    _FORCE_CN = {1: "天策", 2: "纯阳", 3: "万花", 4: "七秀", 5: "少林", 6: "五毒",
                 7: "唐门", 8: "明教", 9: "丐帮", 10: "苍云", 11: "长歌", 12: "霸刀",
                 13: "蓬莱", 14: "凌雪阁", 15: "衍天宗", 16: "北天药宗", 17: "刀宗",
                 18: "万灵山庄", 19: "段氏"}

    def _force_norm(raw):
        return int(raw or 0)


# ── 栏目（顺序与游戏内「显示列」菜单一致；前 12 列默认显示）────────────────
COLS = (
    ("name", "名字"),
    ("force", "门派"),
    ("big_war", "大战"),
    ("teahouse", "茶馆"),
    ("crystal_scramble", "阵营日常"),
    ("stronghold_trade", "据点贸易"),
    ("dragon_gate_despair", "龙门绝境"),
    ("public_routine", "公共日常"),
    ("force_routine", "勤修不辍"),
    ("exam_sheng", "省试"),
    ("exam_hui", "会试"),
    ("snap_ago", "快照计时"),
    ("region", "大区"),
    ("server", "服务器"),
    ("camp", "阵营"),
    ("level", "等级"),
    ("rookie_routine", "浪客行"),
    ("sauron_weekly", "千里伐逐"),
    ("lexus_reality", "列星虚境"),
    ("lidu_ghost_town", "李渡鬼域"),
    ("picking_fairy_grass", "采仙草"),
    ("find_dragon_veins", "寻龙脉"),
    ("illustration_routine", "美人图"),
    ("sneak_routine", "美人图潜行"),
    ("week_team_dungeon", "武林通鉴·秘境"),
    ("week_raid_dungeon", "武林通鉴·团队秘境"),
    ("week_public_quest", "武林通鉴·公共任务"),
    ("snap_time", "快照时间"),
)
COL_TITLE = dict(COLS)
TASK_KEYS = tuple(k for k, _ in COLS if k not in (
    "name", "force", "region", "server", "camp", "level", "snap_ago", "snap_time"))
DEFAULT_VISIBLE = ("name", "force", "big_war", "teahouse", "crystal_scramble",
                   "stronghold_trade", "dragon_gate_despair", "public_routine",
                   "force_routine", "exam_sheng", "exam_hui", "snap_ago")

STATUS_TEXT = {1: "可接", 2: "已接", 3: "可交", 4: "完成"}
STATUS_RANK = {4: 5, 3: 4, 2: 3, 1: 2}
STATUS_ROLE = {4: "done", 3: "gold", 2: "accent", 1: "free"}

_FORCE_TYPE_CN = {
    "TIAN_CE": "天策", "CHUN_YANG": "纯阳", "WAN_HUA": "万花", "SHAO_LIN": "少林",
    "QI_XIU": "七秀", "CANG_JIAN": "藏剑", "WU_DU": "五毒", "TANG_MEN": "唐门",
    "MING_JIAO": "明教", "GAI_BANG": "丐帮", "CANG_YUN": "苍云", "CHANG_GE": "长歌",
    "BA_DAO": "霸刀", "PENG_LAI": "蓬莱", "LING_XUE": "凌雪", "YAN_TIAN": "衍天",
}
_FORCE_ALIAS = {"凌雪阁": "凌雪", "衍天宗": "衍天", "北天药宗": "药宗",
                "万灵山庄": "万灵"}

# 定义表缺失时的内置兜底（2026-12 当前赛季，与 zhcn_hd.jx3dat 一致）
_FALLBACK_DEFS = [
    {"key": "big_war", "title": "大战", "etype": "daily", "kind": "activity",
     "activity": "DAILY_BIG_WAR"},
    {"key": "teahouse", "title": "茶馆", "etype": "daily", "kind": "quest",
     "quests": [31707]},
    {"key": "force_routine", "title": "勤修不辍", "etype": "daily", "kind": "force",
     "forces": {
         "天策": [8206, 11254, 11255], "纯阳": [8347, 8398],
         "万花": [8348, 8399, 22842, 22929], "少林": [8349, 8400, 22851, 22930],
         "七秀": [8350, 8401, 22757, 22758], "藏剑": [8351, 8402, 22766, 22767],
         "五毒": [8352, 8403], "唐门": [8353, 8404], "明教": [9796, 9797],
         "丐帮": [11245, 11246], "苍云": [12701, 12702], "长歌": [14731, 14732],
         "霸刀": [16205, 16206], "蓬莱": [19225, 19226], "凌雪": [21067, 21068],
         "衍天": [22775, 22776]}},
    {"key": "rookie_routine", "title": "浪客行", "etype": "weekly", "kind": "quest",
     "quests": [21433]},
    {"key": "crystal_scramble", "title": "阵营日常", "etype": "daily", "kind": "camp",
     "camps": {"good": [31851, 31847, 31848], "evil": [31852, 31849, 31850]}},
    {"key": "sauron_weekly", "title": "千里伐逐", "etype": "weekly", "kind": "camp",
     "camps": {"good": [25384], "evil": [25346]}},
    {"key": "stronghold_trade", "title": "据点贸易", "etype": "daily", "kind": "camp",
     "camps": {"good": [11864], "evil": [11991]}},
    {"key": "dragon_gate_despair", "title": "龙门绝境", "etype": "weekly",
     "kind": "quest", "quests": [17895]},
    {"key": "lexus_reality", "title": "列星虚境", "etype": "daily", "kind": "quest",
     "quests": [20220]},
    {"key": "lidu_ghost_town", "title": "李渡鬼域", "etype": "daily", "kind": "quest",
     "quests": [18317]},
    {"key": "public_routine", "title": "公共日常", "etype": "daily", "kind": "quest",
     "quests": [14831]},
    {"key": "picking_fairy_grass", "title": "采仙草", "etype": "daily", "kind": "quest",
     "quests": [8332]},
    {"key": "find_dragon_veins", "title": "寻龙脉", "etype": "daily", "kind": "quest",
     "quests": [13600]},
    {"key": "illustration_routine", "title": "美人图", "etype": "daily",
     "kind": "quest", "quests": [8440]},
    {"key": "sneak_routine", "title": "美人图潜行", "etype": "daily",
     "kind": "quest", "quests": [7669]},
    {"key": "exam_sheng", "title": "省试", "etype": "weekly", "kind": "buff",
     "buffs": [(10936, 0)]},
    {"key": "exam_hui", "title": "会试", "etype": "weekly", "kind": "buff",
     "buffs": [(4125, 0)]},
    {"key": "week_team_dungeon", "title": "武林通鉴·秘境", "etype": "weekly",
     "kind": "activity", "activity": "WEEK_TEAM_DUNGEON"},
    {"key": "week_raid_dungeon", "title": "武林通鉴·团队秘境", "etype": "weekly",
     "kind": "activity", "activity": "WEEK_RAID_DUNGEON"},
    {"key": "week_public_quest", "title": "武林通鉴·公共任务", "etype": "weekly",
     "kind": "activity", "activity": "WEEK_PUBLIC_QUEST"},
]

# 当前赛季四个活动栏目的已知任务 ID（无网络/无缓存时兜底；有缓存或联网时以识别结果为准）
_FALLBACK_ACTIVITY = {
    "big_war": {31956, 31957, 31958, 31959},
    "week_team_dungeon": set(),
    "week_raid_dungeon": {31955, 19300, 19662},
    "week_public_quest": {19425, 19429},
}


def appdata_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JX3KeyMover")


def find_stat(override=""):
    """定位茗伊全角色任务统计 task_stat.jx3dat；找不到返回空串。"""
    src = str(override or "")
    cands = []
    if override:
        if override.lower().endswith(".jx3dat"):
            cands.append(override)
        else:
            p = str(override)
            for _ in range(5):
                cands.append(os.path.join(p, data_rel(src, "task_stat.jx3dat")))
                nxt = os.path.dirname(p.rstrip("\\/"))
                if not nxt or nxt == p:
                    break
                p = nxt
            alt = "@zhcn_exp" if server_tag(src) == "@zhcn_hd" else "@zhcn_hd"
            cands.append(os.path.join(str(override),
                                      data_rel(alt, "task_stat.jx3dat")))
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, data_rel(hint, "task_stat.jx3dat")))
    for root in live_client_roots():
        cands.append(os.path.join(root, data_rel(root, "task_stat.jx3dat")))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


# ── 解密 ──────────────────────────────────────────────────────────────────
_FALLBACK_KEY = bytes.fromhex("24a186fa9782d3798a9e3b2a9ff8c8b8")


def _manifest_seed(path, keyname="task_stat.jx3dat"):
    """从同域 manifest.jx3dat 解出 task_stat.jx3dat 的 32 位 HEX seed。"""
    if _mm is None:
        return ""
    d = os.path.dirname(os.path.abspath(path))
    for _ in range(6):
        cand = os.path.join(d, "manifest.jx3dat")
        if os.path.isfile(cand):
            try:
                with open(cand, "rb") as f:
                    raw = f.read()
                ct = raw[:-1] if len(raw) % 16 == 1 else raw
                txt = _mm._aes_cbc_decrypt_iv(
                    ct, _mm._MANIFEST_KEY, _mm._MANIFEST_IV).decode("gbk", "replace")
                m = re.search(
                    r'\["[^"]*%s"\]\s*=\s*"([0-9A-Fa-f]{32})"'
                    % re.escape(keyname), txt)
                if m:
                    return m.group(1)
            except Exception:                       # noqa: BLE001
                pass
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return ""


def decrypt_stat(path):
    """解开 task_stat.jx3dat，返回 GBK Lua 明文字符串。"""
    if _mm is None:
        raise RuntimeError("缺少 mingyi_money 解密模块")
    with open(path, "rb") as f:
        raw = f.read()
    ct = raw[:-1] if len(raw) % 16 == 1 else raw
    keys = []
    seed = _manifest_seed(path)
    if seed:
        try:
            keys.append(_mm._derive_role_stat_key(seed.encode("ascii")))
        except Exception:                           # noqa: BLE001
            pass
    if _FALLBACK_KEY not in keys:
        keys.append(_FALLBACK_KEY)
    for key in keys:
        try:
            dec = _mm._aes_cbc_decrypt_iv(ct, key, b"\0" * 16)
        except Exception:                           # noqa: BLE001
            continue
        body = dec[16:]
        if b"return {" in body[:40]:
            return body.decode("gbk", "replace")
    raise ValueError("task_stat.jx3dat 解密失败（seed 不匹配）")


# ── 栏目定义解析 ──────────────────────────────────────────────────────────
def _strip_comment_lines(text):
    return "\n".join(l for l in text.splitlines()
                     if not l.lstrip().startswith("--"))


def _brace_block(s, start):
    """s[start] == '{'：返回 (内层文本, 结束括号后的下标)。"""
    depth = 0
    i = start
    n = len(s)
    while i < n:
        c = s[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start + 1:i], i + 1
        i += 1
    return s[start + 1:], n


def _pairs(inner):
    return [int(x) for x in re.findall(r"\{\s*(\d+)\s*,\s*(-?\d+)\s*\}", inner)]


def parse_defs(text):
    """把 zhcn_hd.jx3dat（Lua 定义表）解析成 [{key,title,etype,kind,...}]。"""
    text = _strip_comment_lines(text or "")
    out = []
    for m in re.finditer(r"szKey\s*=\s*'([^']+)'", text):
        key = m.group(1)
        b0 = text.rfind("\t\t{", 0, m.start())
        b1 = text.find("\t\t},", m.end())
        blk = text[b0:b1 + 4] if (b0 >= 0 and b1 >= 0) else \
            text[m.start():m.start() + 1800]
        tm = re.search(r"szTitle\s*=\s*'([^']*)'", blk)
        ty = re.search(r"TASK_TYPE\.(DAILY|WEEKLY)", blk)
        d = {"key": key, "title": tm.group(1) if tm else key,
             "etype": "weekly" if (ty and ty.group(1) == "WEEKLY") else "daily",
             "kind": "quest", "quests": [], "camps": {}, "forces": {},
             "buffs": [], "activity": ""}
        am = re.search(r"GetActivityQuest\('([^']+)'\)", blk)
        if am:
            d["kind"] = "activity"
            d["activity"] = am.group(1)
        qm = re.search(r"\baQuestInfo\s*=\s*\{", blk)
        if qm:
            inner, _ = _brace_block(blk, qm.end() - 1)
            d["quests"] = _pairs(inner)
        cm = re.search(r"tCampQuestInfo\s*=\s*\{", blk)
        if cm:
            inner, _ = _brace_block(blk, cm.end() - 1)
            d["kind"] = "camp"
            for cname, ckey in (("GOOD", "good"), ("EVIL", "evil")):
                p = inner.find("[env.CAMP.%s]" % cname)
                if p >= 0:
                    eq = inner.find("{", p)
                    if eq >= 0:
                        ci, _ = _brace_block(inner, eq)
                        d["camps"][ckey] = _pairs(ci)
        fm = re.search(r"tForceQuestInfo\s*=\s*\{", blk)
        if fm:
            inner, _ = _brace_block(blk, fm.end() - 1)
            d["kind"] = "force"
            fms = list(re.finditer(r"\[env\.FORCE_TYPE\.([A-Z_]+)\]", inner))
            for i, one in enumerate(fms):
                seg = inner[one.end():fms[i + 1].start() if i + 1 < len(fms)
                            else len(inner)]
                qi = seg.find("{")
                if qi < 0:
                    continue
                ci, _ = _brace_block(seg, qi)
                nm = _FORCE_TYPE_CN.get(one.group(1), one.group(1))
                d["forces"][nm] = _pairs(ci)
        bm = re.search(r"aBuffInfo\s*=\s*\{", blk)
        if bm:
            inner, _ = _brace_block(blk, bm.end() - 1)
            d["kind"] = "buff"
            d["buffs"] = [(int(a), int(b)) for a, b in
                          re.findall(r"\{\s*(\d+)\s*,\s*(-?\d+)\s*\}", inner)]
        out.append(d)
    return out


def _defs_path(root=""):
    try:
        base = _mm.find_client_root(root) if _mm is not None else ""
    except Exception:                               # noqa: BLE001
        base = ""
    if base:
        p = os.path.join(base, "interface", "MY", "MY_RoleStatistics",
                         "data", "task", "zhcn_hd.jx3dat")
        if os.path.isfile(p):
            return p
    return ""


def load_defs(root=""):
    """返回按界面顺序排好的栏目定义列表（包含 9 个固定信息列的占位不算）。"""
    defs = []
    p = _defs_path(root)
    if p:
        try:
            raw = open(p, "rb").read()
            try:
                txt = raw.decode("gbk")
            except Exception:                       # noqa: BLE001
                txt = raw.decode("utf-8", "replace")
            defs = parse_defs(txt)
        except Exception:                           # noqa: BLE001
            defs = []
    by_key = {d["key"]: d for d in defs}
    fb = {d["key"]: d for d in _FALLBACK_DEFS}
    out = []
    for key, title in COLS:
        if key not in TASK_KEYS:
            continue
        d = by_key.get(key) or fb.get(key)
        if not d:
            continue
        d = dict(d)
        d.setdefault("title", title)
        out.append(d)
    return out


# ── 活动任务识别（大战 / 武林通鉴）────────────────────────────────────────
def _quest_meta_path():
    return os.path.join(appdata_dir(), "task_quest_meta.json")


def _load_meta_cache():
    try:
        with open(_quest_meta_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:                               # noqa: BLE001
        pass
    return {}


def _save_meta_cache(cache):
    try:
        os.makedirs(appdata_dir(), exist_ok=True)
        with open(_quest_meta_path(), "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=0)
    except Exception:                               # noqa: BLE001
        pass


def _fetch_quest_meta(qid, timeout=3.0):
    url = "https://node.jx3box.com/quest?id=%d" % int(qid)
    req = urllib.request.Request(url, headers={"User-Agent": "JX3Toolbox/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode("utf-8", "replace"))
    d = j.get("desc") or {}
    return {"name": str(j.get("name") or d.get("QuestName") or ""),
            "difficulty": str(j.get("difficulty") or ""),
            "dungeon": d.get("dwDungeonID"),
            "objective": str(d.get("Objective") or "")}


def _dungeon_cats(did):
    """从随包 dungeon_groups.json 查秘境分类（team/small/weekly_*）。"""
    try:
        did = int(did)
    except Exception:                               # noqa: BLE001
        return set()
    for base in ((getattr(_mm, "data_dir", lambda: "")() if _mm else ""),):
        if not base:
            continue
        p = os.path.join(base, "dungeon_groups.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    g = json.load(f) or {}
                it = (g.get("items") or {}).get(str(did)) or {}
                return set(it.get("cats") or [])
            except Exception:                       # noqa: BLE001
                pass
    return set()


def classify_meta(meta):
    """根据任务名/类型/秘境分类判定属于哪个活动栏目；不认识返回空串。"""
    name = str((meta or {}).get("name") or "")
    obj = str((meta or {}).get("objective") or "")
    if name.startswith("大战") or "大战！" in name:
        return "big_war"
    if "公共事件" in obj:
        return "week_public_quest"
    did = (meta or {}).get("dungeon")
    if did:
        cats = _dungeon_cats(did)
        if "team" in cats:
            return "week_raid_dungeon"
        if "small" in cats:
            return "week_team_dungeon"
    return ""


def _fixed_ids(defs):
    ids = set()
    for d in defs:
        ids.update(int(x) for x in (d.get("quests") or []))
        ids.update(int(x) for x in (d.get("buffs") or []) for x in [x[0]])
        for lst in (d.get("camps") or {}).values():
            ids.update(int(x) for x in lst)
        for lst in (d.get("forces") or {}).values():
            ids.update(int(x) for x in lst)
    return ids


def detect_activity(rows, defs, allow_net=True):
    """识别活动任务集合 → {栏目key: set(任务ID)}。"""
    fixed = _fixed_ids(defs)
    cand = set()
    for r in rows:
        for qid, st in (r.get("tasks") or {}).items():
            if int(qid) not in fixed and int(st or 0) in STATUS_RANK:
                cand.add(int(qid))
    cache = _load_meta_cache()
    changed = False
    if allow_net:
        # 首次打开（缓存为空）时别把界面卡死：整个探测给 2 秒预算、单请求 1.5 秒；
        # 没查完的下次刷新/打开再补（成功的都进缓存，不再重复请求）。
        deadline = time.time() + 2.0
        for qid in sorted(cand):
            if time.time() >= deadline:
                break
            key = str(qid)
            if key in cache:
                continue
            try:
                meta = _fetch_quest_meta(qid, timeout=1.5)
            except Exception:                       # noqa: BLE001
                continue
            meta["kind"] = classify_meta(meta)
            meta["checked"] = int(time.time())
            cache[key] = meta
            changed = True
    if changed:
        _save_meta_cache(cache)
    sets = {k: set(_FALLBACK_ACTIVITY.get(k) or ()) for k in (
        "big_war", "week_team_dungeon", "week_raid_dungeon", "week_public_quest")}
    for key, meta in cache.items():
        if not str(key).isdigit():
            continue
        k = str((meta or {}).get("kind") or "")
        if k in sets:
            sets[k].add(int(key))
    return sets


# ── 时间口径与状态计算 ─────────────────────────────────────────────────────
def reset_starts(now=None):
    """(每日刷新起点, 每周刷新起点)：本地时间 07:00，周常周一 07:00。"""
    ts = time.time() if now is None else float(now)
    cur = datetime.datetime.fromtimestamp(ts)
    day = cur.replace(hour=7, minute=0, second=0, microsecond=0)
    if cur < day:
        day -= datetime.timedelta(days=1)
    week = day - datetime.timedelta(days=day.weekday())
    return day.timestamp(), week.timestamp()


def format_ago(ts, now=None):
    """与游戏内「快照计时」一致的口径：刚刚 / N分M秒前 / N小时M分钟前 / N天N小时前。"""
    try:
        ts = int(ts or 0)
    except Exception:                               # noqa: BLE001
        ts = 0
    if ts <= 0:
        return "—"
    now = time.time() if now is None else float(now)
    d = int(max(0, now - ts))
    if d < 10:
        return "刚刚"
    if d < 60:
        return "%d秒前" % d
    if d < 3600:
        return "%d分%d秒前" % (d // 60, d % 60)
    if d < 86400:
        return "%d小时%d分钟前" % (d // 3600, (d % 3600) // 60)
    if d < 86400 * 365:
        return "%d天%d小时前" % (d // 86400, (d % 86400) // 3600)
    y = d // (86400 * 365)
    rest = (d % (86400 * 365)) // 86400
    return "%d年零%d天前" % (y, rest)


def force_name(raw):
    """茗伊 ownerforce 编码 → 归一后的门派中文名（凌雪阁→凌雪，衍天宗→衍天）。"""
    try:
        fid = _force_norm(raw)
    except Exception:                               # noqa: BLE001
        fid = 0
    nm = _FORCE_CN.get(fid, "")
    return _FORCE_ALIAS.get(nm, nm)


def _best_status(values):
    best = 0
    for v in values:
        try:
            iv = int(v or 0)
        except Exception:                           # noqa: BLE001
            iv = 0
        if STATUS_RANK.get(iv, 0) > STATUS_RANK.get(best, 0):
            best = iv
    return best


def decorate(rows, defs, activity_sets=None, now=None):
    """给每行写入 status = {栏目key: (文本, 颜色角色)}。"""
    activity_sets = activity_sets or {}
    daily_start, weekly_start = reset_starts(now)
    defs_by_key = {d["key"]: d for d in defs}
    for r in rows:
        ts = int(r.get("time") or 0)
        tasks = r.get("tasks") or {}
        buffs = r.get("buffs") or {}
        fname = force_name(r.get("force"))
        camp = int(r.get("camp") or 0)
        st_out = {}
        for key, d in defs_by_key.items():
            ok = ts >= (weekly_start if d.get("etype") == "weekly" else daily_start)
            if not ok:
                st_out[key] = ("--", "muted")
                continue
            kind = d.get("kind")
            if kind == "force":
                fl = d.get("forces") or {}
                if fname not in fl:
                    st_out[key] = ("无", "muted")
                    continue
                qids = fl.get(fname) or []
                best = _best_status(tasks.get(int(q)) for q in qids)
            elif kind == "camp":
                ck = "good" if camp == 1 else ("evil" if camp == 2 else "")
                qids = (d.get("camps") or {}).get(ck) or []
                if not qids:
                    st_out[key] = ("--", "muted")
                    continue
                best = _best_status(tasks.get(int(q)) for q in qids)
            elif kind == "buff":
                vals = []
                for bid, arg in (d.get("buffs") or []):
                    vals.append(buffs.get("%d_%d" % (int(bid), int(arg))))
                best = _best_status(vals)
            elif kind == "activity":
                qids = activity_sets.get(key) or ()
                best = _best_status(tasks.get(int(q)) for q in qids)
            else:
                qids = d.get("quests") or []
                best = _best_status(tasks.get(int(q)) for q in qids)
            if best in STATUS_TEXT:
                st_out[key] = (STATUS_TEXT[best], STATUS_ROLE.get(best, "free"))
            else:
                st_out[key] = ("--", "muted")
        r["status"] = st_out
        r["force_cn"] = fname or "—"
        r["camp_cn"] = {1: "浩气盟", 2: "恶人谷", 0: "中立"}.get(camp, "—")
    return rows


# ── 主入口 ────────────────────────────────────────────────────────────────
def _norm_ints(d):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            try:
                out[int(k)] = int(v or 0)
            except Exception:                       # noqa: BLE001
                continue
    return out


def _norm_buffs(d):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            try:
                out[str(k)] = int(v or 0)
            except Exception:                       # noqa: BLE001
                continue
    return out


def load_stat(override="", allow_net=True, now=None):
    """读 + 解密 task_stat.jx3dat 并计算各栏目状态。"""
    out = {"ok": False, "error": "", "path": "", "mtime": 0.0, "rows": [],
           "defs": [], "activity": {}}
    path = find_stat(override)
    if not path:
        out["error"] = "未找到 task_stat.jx3dat"
        return out
    out["path"] = path
    try:
        out["mtime"] = os.path.getmtime(path)
    except Exception:                               # noqa: BLE001
        pass
    try:
        txt = decrypt_stat(path)
        obj = _mm.parse_lua_plain(txt)
    except Exception as e:                          # noqa: BLE001
        out["error"] = str(e)
        return out
    rows = []
    for guid, r in (obj or {}).items():
        if not isinstance(r, dict):
            continue
        try:
            rows.append({
                "guid": str(r.get("guid") or guid),
                "name": str(r.get("name") or ""),
                "force": int(r.get("force") or 0),
                "camp": int(r.get("camp") or 0),
                "level": int(r.get("level") or 0),
                "region": str(r.get("region") or ""),
                "server": str(r.get("server") or ""),
                "time": int(r.get("time") or 0),
                "tasks": _norm_ints(r.get("tTaskInfo")),
                "buffs": _norm_buffs(r.get("tBuffInfo")),
            })
        except Exception:                           # noqa: BLE001
            continue
    defs = load_defs(override)
    try:
        acts = detect_activity(rows, defs, allow_net=allow_net)
    except Exception:                               # noqa: BLE001
        acts = {}
    decorate(rows, defs, acts, now=now)
    rows.sort(key=lambda r: -int(r.get("time") or 0))
    out.update(ok=True, rows=rows, defs=defs, activity={k: sorted(v) for k, v in acts.items()})
    return out
