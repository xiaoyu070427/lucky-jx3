# -*- coding: utf-8 -*-
"""宠物大全数据层：离线元数据、内置图标、成就反推拥有状态、按角色手动覆盖与立绘异步缓存。

设计原则：
- 元数据（pet_data.json）与 513 张小图标（pet_icons/）随包内置，离线秒开；
- 拥有状态 = 角色在魔盒已同步的成就（box_role_done）反推 + 按角色独立保存的手动覆盖（pet_owned.json）；
  * 有成就但未触发的宠物也可手动标记，无成就宠物必须靠手动标记；
  * 支持对任意宠物手动「标记已拥有」或「取消手动标记」。
- 弹窗立绘按需从 https://img.jx3box.com/pet/pets/std/<bg>.png 拉取并永久缓存到
  %APPDATA%/JX3KeyMover/pet_card/（不撑大 exe 体积，且走直连+回退，不经 JX3API）。
"""

import datetime
import json
import os
import pathlib
import time
import urllib.parse
import urllib.request

_DATA_CACHE = None
_DIRECT_OPENER = None
_FALLBACK_OPENER = None

# 品质色（贴合游戏内绿/蓝/紫/橙/金边）
QUALITY_COLORS = {
    1: "#A8B0BC",
    2: "#41B86A",
    3: "#4A9BFF",
    4: "#B066FF",
    5: "#F0A838",
}

# 宠物积分称号分档（仿游戏内宠物秘鉴左侧徽章）
SCORE_TITLES = (
    (16000, "宠上无双"),
    (13000, "宠冠江湖"),
    (10000, "灵宠宗师"),
    (6500, "万灵之友"),
    (3500, "百兽通灵"),
    (1200, "萌宠同行"),
    (0, "初涉宠道"),
)

MEDAL_TIER_NAMES = {
    1: "稀有羁绊",
    2: "珍贵羁绊",
    3: "经典羁绊",
}


def _res_root():
    meipass = getattr(__import__("sys"), "_MEIPASS", None)
    if meipass:
        p = pathlib.Path(meipass)
        if (p / "pet_data.json").is_file():
            return p
    return pathlib.Path(__file__).resolve().parent


def _app_data_dir():
    base = os.environ.get("APPDATA") or str(pathlib.Path.home())
    return pathlib.Path(base) / "JX3KeyMover"


def pet_owned_path():
    return _app_data_dir() / "pet_owned.json"


def pet_card_cache_dir():
    return _app_data_dir() / "pet_card"


def pet_icon_path(icon_id):
    if not icon_id:
        return ""
    p = _res_root() / "pet_icons" / f"{int(icon_id)}.png"
    return str(p) if p.is_file() else ""


def load_data():
    """读取内置 pet_data.json（带进程内单例缓存）。"""
    global _DATA_CACHE
    if _DATA_CACHE is not None:
        return _DATA_CACHE
    p = _res_root() / "pet_data.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        d = {"classes": [], "sources": [], "pets": [], "medals": [], "lucky": {}}
    pets = list(d.get("pets") or [])
    medals = list(d.get("medals") or [])
    pet_by_id = {int(x["id"]): x for x in pets if x.get("id") is not None}
    medal_by_id = {int(x["id"]): x for x in medals if x.get("id") is not None}
    # 识别「门派专属稀有羁绊」（所有成员都是门派专属 9 的 type=1 羁绊）
    for m in medals:
        pids = m.get("pets") or []
        m["is_sect"] = bool(
            m.get("type") == 1
            and pids
            and all("9" in ((pet_by_id.get(int(pid)) or {}).get("src_ids") or ()) for pid in pids)
        )
    # 奇遇宠物判定：途径含「宠物奇缘(5)」或「世界奇遇(6)」
    for pt in pets:
        sids = pt.get("src_ids") or []
        pt["is_adv"] = ("5" in sids) or ("6" in sids)
    d["pet_by_id"] = pet_by_id
    d["medal_by_id"] = medal_by_id
    _DATA_CACHE = d
    return d


def today_lucky_ids(date_obj=None):
    """返回今日「福缘」宠物 ID 集合（来自内置 366 天福缘表，零联网）。"""
    d = load_data()
    lucky = d.get("lucky") or {}
    dt = date_obj or datetime.date.today()
    # pet_std_lucky.json 键格式为无前导零月份+两位日（如 101 / 1217）
    key = f"{dt.month}{dt.day:02d}"
    raw = lucky.get(key) or lucky.get(f"{dt.month:02d}{dt.day:02d}") or []
    out = set()
    for x in raw:
        try:
            out.add(int(x))
        except (TypeError, ValueError):
            pass
    return out


def score_title(score):
    sc = int(score or 0)
    for th, title in SCORE_TITLES:
        if sc >= th:
            return title
    return "初涉宠道"


def load_manual_all():
    """按角色读取手动拥有覆盖：{role_key: {"add": set(int), "del": set(int)}}。"""
    try:
        raw = json.loads(pet_owned_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get("v") == 1 and isinstance(raw.get("roles"), dict):
            out = {}
            for rk, ent in raw["roles"].items():
                if not str(rk) or not isinstance(ent, dict):
                    continue
                add_s = {int(x) for x in (ent.get("add") or []) if str(x).isdigit()}
                del_s = {int(x) for x in (ent.get("del") or []) if str(x).isdigit()}
                if add_s or del_s:
                    out[str(rk)] = {"add": add_s, "del": del_s}
            return out
    except Exception:
        pass
    return {}


def pet_ocr_history_path():
    """秘鉴识别写入历史（供「重置 / 撤销上次识别」使用）。"""
    return _app_data_dir() / "pet_ocr_history.json"


def load_ocr_history():
    """读取秘鉴识别写入历史（旧→新），容错返回 []。"""
    try:
        raw = json.loads(pet_ocr_history_path().read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            items = raw["items"]
        elif isinstance(raw, list):
            items = raw
        else:
            return []
        return [x for x in items if isinstance(x, dict)]
    except Exception:
        return []


def save_ocr_history(items):
    """原子落盘秘鉴识别写入历史（最多保留最近 40 条）。"""
    f = pet_ocr_history_path()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        payload = {"v": 1, "at": int(time.time()), "items": list(items or [])[-40:]}
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
        return True
    except Exception:
        return False


def save_manual_all(roles_map):
    """原子落盘按角色手动覆盖记录。"""
    f = pet_owned_path()
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        roles_out = {}
        for rk, ent in (roles_map or {}).items():
            if not str(rk) or not isinstance(ent, dict):
                continue
            a = sorted(int(x) for x in (ent.get("add") or ()))
            dl = sorted(int(x) for x in (ent.get("del") or ()))
            if a or dl:
                roles_out[str(rk)] = {"add": a, "del": dl}
        payload = {"v": 1, "at": int(time.time()), "roles": roles_out}
        tmp = f.with_name(f.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(f)
    except Exception:
        pass


SECT_MEDAL_BY_SCHOOL = {
    "万花": 14, "天策": 15, "纯阳": 16, "七秀": 17, "五毒": 18,
    "唐门": 19, "藏剑": 20, "丐帮": 21, "苍云": 22, "长歌": 23,
    "明教": 25, "少林": 26, "霸刀": 37, "蓬莱": 38, "凌雪阁": 39,
    "衍天宗": 50, "药宗": 51, "刀宗": 52, "万灵山庄": 53, "段氏": 60,
}
_SCHOOL_ALIAS = {
    "凌雪": "凌雪阁", "衍天": "衍天宗", "北天药宗": "药宗", "万灵": "万灵山庄",
}
_FORCE_ID_SCHOOL = {
    1: "少林", 2: "万花", 3: "天策", 4: "纯阳", 5: "七秀",
    6: "五毒", 7: "唐门", 8: "藏剑", 9: "丐帮", 10: "明教",
    21: "苍云", 22: "长歌", 23: "霸刀", 24: "蓬莱", 25: "凌雪阁",
    211: "衍天宗", 212: "药宗", 213: "刀宗", 214: "万灵山庄", 215: "段氏",
}


def norm_school(school_or_force):
    """把门派名 / 别名 / 茗伊 force 编号统一收敛为标准门派名。"""
    if school_or_force is None:
        return ""
    if isinstance(school_or_force, int) or str(school_or_force).strip().isdigit():
        return _FORCE_ID_SCHOOL.get(int(str(school_or_force).strip()), "")
    s = str(school_or_force).strip()
    return _SCHOOL_ALIAS.get(s, s)


def compute_ownership(done_achs, manual_entry=None, role_school=""):
    """结合角色已完成成就 + 手动覆盖，算每只宠物的拥有状态与来源。

    返回 (owned_ids: set[int], ach_owned_ids: set[int], manual_add_ids: set[int])
    """
    d = load_data()
    done = {int(x) for x in (done_achs or ()) if str(x).isdigit()}
    manual = manual_entry if isinstance(manual_entry, dict) else {}
    add_s = {int(x) for x in (manual.get("add") or ())}
    del_s = {int(x) for x in (manual.get("del") or ())}
    ach_owned = set()
    for p in d.get("pets") or ():
        achs = p.get("achs") or ()
        if achs and any(int(a) in done for a in achs):
            ach_owned.add(int(p["id"]))
    # 5448「宠物奇缘·兽王佩」为全门派共用成就：只归属当前角色本门派的 6 只跟宠，
    # 绝不把另外 19 个门派的 114 只跟宠一起标成已拥有。
    if 5448 in done:
        sch = norm_school(role_school)
        mid = SECT_MEDAL_BY_SCHOOL.get(sch)
        m = (d.get("medal_by_id") or {}).get(mid) if mid else None
        if m:
            for pid in (m.get("pets") or ()):
                ach_owned.add(int(pid))
    owned = (ach_owned - del_s) | add_s
    return owned, ach_owned, add_s


def compute_summary(owned_ids, role_school="", real_score=None):
    """计算左侧统计面板数据：总分、称号、拥有数、奇遇/探索宠物与三档羁绊进度。

    若传入本地茗伊直读的真实 ``real_score``（>0），总分与称号优先采用真实值。
    """
    d = load_data()
    owned = set(int(x) for x in (owned_ids or ()))
    pets = d.get("pets") or ()
    medals = d.get("medals") or ()

    pet_score = sum(int(p.get("score") or 0) for p in pets if int(p["id"]) in owned)
    adv_all = [p for p in pets if p.get("is_adv")]
    adv_got = sum(1 for p in adv_all if int(p["id"]) in owned)
    exp_all = [p for p in pets if "7" in (p.get("src_ids") or ())]
    exp_got = sum(1 for p in exp_all if int(p["id"]) in owned)

    sch = norm_school(role_school)
    own_sect_mid = SECT_MEDAL_BY_SCHOOL.get(sch)

    # 羁绊：已集齐该羁绊全部成员宠物即激活；门派稀有羁绊单角色只计 1 个（13 通用 + 1 本门派 = 14/14）
    medal_score = 0
    rare_got = rare_tot = 0
    prec_got = prec_tot = 0
    clas_got = clas_tot = 0
    sect_rare_got = 0
    sect_medal_score = 0

    for m in medals:
        mid = int(m.get("id") or 0)
        pids = [int(x) for x in (m.get("pets") or ())]
        if not pids or mid == 24:
            # 24「门派专属」为旧版 3 宠跨门派占位羁绊，不计入 14/14 稀有羁绊口径
            continue
        full = all(pid in owned for pid in pids)
        mt = int(m.get("type") or 0)
        if mt == 1:
            if m.get("is_sect"):
                if full:
                    if own_sect_mid:
                        if mid == own_sect_mid:
                            sect_rare_got = 1
                            sect_medal_score = int(m.get("score") or 0)
                    elif not sect_rare_got:
                        sect_rare_got = 1
                        sect_medal_score = int(m.get("score") or 0)
            else:
                rare_tot += 1
                if full:
                    rare_got += 1
                    medal_score += int(m.get("score") or 0)
        elif mt == 2:
            prec_tot += 1
            if full:
                prec_got += 1
                medal_score += int(m.get("score") or 0)
        elif mt == 3:
            clas_tot += 1
            if full:
                clas_got += 1
                medal_score += int(m.get("score") or 0)

    medal_score += sect_medal_score
    rare_tot_show = rare_tot + 1
    rare_got_show = rare_got + sect_rare_got

    calc_score = pet_score + medal_score
    use_mingyi = isinstance(real_score, (int, float)) and int(real_score) > 0
    total_score = int(real_score) if use_mingyi else None
    return {
        "score": total_score,
        "calc_score": calc_score,
        "score_source": "mingyi" if use_mingyi else "none",
        "pet_score": pet_score,
        "medal_score": medal_score,
        "title": score_title(total_score) if use_mingyi else "无茗伊数据",
        "owned": len(owned),
        "total": len(pets),
        "adv": (adv_got, len(adv_all)),
        "exp": (exp_got, len(exp_all)),
        "rare": (rare_got_show, rare_tot_show),
        "precious": (prec_got, prec_tot),
        "classic": (clas_got, clas_tot),
    }


def portrait_cache_path(bg_name):
    if not bg_name:
        return None
    safe = "".join(ch for ch in str(bg_name) if ch not in '\\/:*?"<>|')
    if not safe:
        return None
    return pet_card_cache_dir() / f"{safe}.png"


def fetch_portrait(bg_name, timeout=12):
    """下载并缓存宠物立绘卡图（返回本地 png 路径，失败返回空串）。"""
    dst = portrait_cache_path(bg_name)
    if dst is None:
        return ""
    if dst.is_file() and dst.stat().st_size > 200:
        return str(dst)
    global _DIRECT_OPENER, _FALLBACK_OPENER
    if _DIRECT_OPENER is None:
        _DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    if _FALLBACK_OPENER is None:
        _FALLBACK_OPENER = urllib.request.build_opener()
    url = "https://img.jx3box.com/pet/pets/std/" + urllib.parse.quote(str(bg_name)) + ".png"
    for op in (_DIRECT_OPENER, _FALLBACK_OPENER):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with op.open(req, timeout=timeout) as r:
                raw = r.read()
            if raw and len(raw) > 200:
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".tmp")
                tmp.write_bytes(raw)
                tmp.replace(dst)
                return str(dst)
        except Exception:
            continue
    return ""
