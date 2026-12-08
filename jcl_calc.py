# -*- coding: utf-8 -*-
"""开心大侠 · 本地角色装备快照 + JCL 属性计算（纯标准库 + PySide6 QJSEngine）。

数据通路（A 阶段，全离线）：
    游戏目录 equip_stat.v4.db（明文 SQLite，读角色/装备/强化/石头/附魔 ID）
  + jcl_data/（内置：pz_core.js / pz_data.json / equip_details.json 装备详情快照）
  → 构造 JCL snapshot → QJSEngine 执行 → 属性字典

B 阶段（预留，不实现）：装备详情缺件时按 tabindex 在线补，写回本地缓存。
  接口见 fetch_equip_online() / DETAIL_SOURCE。

设计要点：
- 只读：所有 SQLite 先 copy2 到临时目录再打开（茗伊独占写）。
- 无全局 Qt：QJSEngine 由调用方传入或在此惰性创建，避免拖垮启动。
- 门派/体型 ID → 名称、装分 Lua 表解析都在此收口。
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
import urllib.error

# 游戏客户端常见安装根（用于自动找 equip_stat.v4.db）。用户可在设置里覆盖。
_GAME_HINTS = [
    r"E:\Game\剑网三\JX3\bin\zhcn_hd",
    r"D:\Game\剑网三\JX3\bin\zhcn_hd",
    r"C:\Game\剑网三\JX3\bin\zhcn_hd",
    r"E:\JX3\bin\zhcn_hd",
    r"D:\JX3\bin\zhcn_hd",
]
_DB_REL = os.path.join(
    "interface", "my#data", "!all-users@zhcn_hd", "userdata",
    "role_statistics", "equip_stat.v4.db")

DETAIL_SOURCE = "bundled"  # bundled 快照优先；缺件自动走魔盒在线补（fetch_equip_online）

# 魔盒官方装备详情接口（权威、最新，运行时不依赖 MiCan）。
_BOX_EQUIP_API = "https://node.jx3box.com/equip/%s?id=%d"
_BOX_UA = "JX3Toolbox/2.04"
_EQUIP_SUBS = ("armor", "weapon", "trinket")
# 茗伊 tabtype → 魔盒分类。同一 ID 在三分类会撞号，必须按 tabtype 指定分类。
_TABTYPE_SUB = {6: "weapon", 7: "armor", 8: "trinket"}


def _sub_of_tabtype(tabtype):
    try:
        return _TABTYPE_SUB.get(int(tabtype))
    except (TypeError, ValueError):
        return None

# 部位 boxindex → JCL 部位名
# 注意 1/2 两个武器槽的命名，两个体系是错位的：
#   茗伊 boxindex 1 = 副武器（藏剑的重兵），2 = 暗器；
#   魔盒核心 TERTIARY_WEAPON = 重兵，SECONDARY_WEAPON = 暗器。
# 核心在 useHeavy=False 时会直接跳过 TERTIARY_WEAPON（那是藏剑重剑槽），
# 所以暗器必须落在 SECONDARY_WEAPON，否则整件暗器的属性会被静默丢掉。
# 这里必须与下方 BOX_TO_POS（导出配装码用）保持一致。
POS = {
    0: "PRIMARY_WEAPON", 1: "TERTIARY_WEAPON", 2: "SECONDARY_WEAPON",
    3: "JACKET", 4: "HAT", 5: "NECKLACE", 6: "RING_1", 7: "RING_2",
    8: "BELT", 9: "PENDANT", 10: "BOTTOMS", 11: "SHOES", 12: "WRIST",
}
POS_CN = {
    0: "主武器", 1: "副武器", 2: "暗器", 3: "上衣", 4: "帽子", 5: "项链",
    6: "戒指①", 7: "戒指②", 8: "腰带", 9: "腰坠", 10: "下装", 11: "鞋子", 12: "护腕",
}
# 门派 ID → 名称（OwnerInfo.ownerforce）
# 2026-11-26 修正：ownerforce 里同时存在三套编号——
#   1..20   标准 ForceID（1 天策 2 纯阳 3 万花 4 七秀 5 少林 6 五毒 7 唐门
#            8 明教 9 丐帮 10 苍云 11 长歌 12 霸刀 13 蓬莱 14 凌雪阁
#            15 衍天宗 16 药宗 17 刀宗 18 万灵山庄 19 段氏）
#   21..25  这批 = 标准 ID + 11（21→苍云 22→长歌 25→凌雪，均经套装内功验证）
#   211..216= 标准 ID + 196（211→衍天 213→刀宗 215→段氏，同上）
# 旧表把 9 当藏剑、13 当丐帮，导致「萤惑守心」（丐帮）被算成藏剑心法。
FORCE_CN = {
    1: "天策", 2: "纯阳", 3: "万花", 4: "七秀", 5: "少林", 6: "五毒",
    7: "唐门", 8: "明教", 9: "丐帮", 10: "苍云", 11: "长歌", 12: "霸刀",
    13: "蓬莱", 14: "凌雪阁", 15: "衍天宗", 16: "北天药宗", 17: "刀宗",
    18: "万灵山庄", 19: "段氏", 20: "无相楼",
}


def force_norm(raw):
    """把 ownerforce 的三套编号归一到标准 ForceID；认不出来原样返回。"""
    try:
        v = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    if 21 <= v <= 25:
        return v - 11
    if 211 <= v <= 216:
        return v - 196
    return v
# 体型 ID → 名称（OwnerInfo.ownerrole）
ROLE_CN = {1: "成男", 2: "成女", 5: "正太", 6: "萝莉"}
# 五行石模板 ID → 等级。内置详情快照只覆盖了 6224，其余常见 ID 给兜底。
STONE_LEVEL = {
    6221: 5, 6222: 6, 6223: 6, 6224: 7, 6225: 7, 6226: 8, 6227: 8, 6228: 8,
}

# ── 装备 desc（茗伊存的 tooltip 富文本）解析 ─────────────
# 里面同时带着「装备分数」「属性词条」「熔嵌孔：xxx」和套装效果，
# 比内置详情表更全（详情表缺 Score，也没有词条数值）。
_RE_DESC_TEXT = re.compile(r'text="((?:[^"\\]|\\.)*)"')
_RE_PROP = re.compile(r"^([\u4e00-\u9fa5]{2,8}?)(?:等级)?提高(\d+)$")
_RE_SCORE = re.compile(r"装备分数(\d+)")
_RE_QUALITY = re.compile(r"品质等级(\d+)")


def _equip_name_from_desc(desc):
    """从茗伊 desc 的「武器\\t短棒 / 暗器\\t投掷」读出不被分类撞号污染的名字。"""
    for t in _RE_DESC_TEXT.findall(desc or ""):
        t = t.replace("\\n", "").strip()
        if "\t" not in t:
            continue
        parts = [p.strip() for p in t.split("\t") if p.strip()]
        if len(parts) >= 2 and parts[0] in ("武器", "副武器", "暗器"):
            return "%s·%s" % (parts[0], parts[1])
    return ""


# 中文长属性名 → JCL 内部槽位。用于给「内置详情快照缺失」的新装备兜底：
# 茗伊 desc 里带着完整词条，高品级(965/1260)装备的展示值 == JCL 基础值（实测 1:1），
# 可直接据此构造 _Magic，避免新装备一律显示「详情缺失」、属性算不进面板。
# 低品级装备的展示值带品级系数（desc/base 不是整数比），不在此构造，仍走快照。
_ATTR_SLOT = {
    "体质": "atVitalityBase", "力道": "atStrengthBase", "身法": "atAgilityBase",
    "元气": "atSpunkBase", "根骨": "atSpiritBase",
    "外功攻击": "atPhysicsAttackPowerBase", "内功攻击": "atMagicAttackPowerBase",
    "全攻击": "atPhysicsAttackPowerBase", "攻击": "atPhysicsAttackPowerBase",
    "外功防御": "atPhysicsShieldBase", "内功防御": "atMagicShield",
    "外功会心": "atPhysicsCriticalStrike", "内功会心": "atMagicCriticalStrike",
    "全会心": "atPhysicsCriticalStrike", "会心": "atPhysicsCriticalStrike",
    "外功破防": "atPhysicsOvercomeBase", "内功破防": "atMagicOvercome",
    "全破防": "atPhysicsOvercomeBase", "破防": "atPhysicsOvercomeBase",
    "御劲": "atToughnessBase", "化劲": "atDecriticalDamagePowerBase",
    "无双": "atStrainBase", "加速": "atHasteBase", "急速": "atHasteBase",
    "气血": "atMaxLifeBase", "气血上限": "atMaxLifeBase",
    "治疗": "atTherapyPowerBase", "治疗量": "atTherapyPowerBase",
}
# 这些品级的装备 desc 展示值 == JCL 基础值（1:1，实测校验过）
_DESC_1TO1_QUALITY = (965, 1260)

# 属性长名 → 两个字的简称（面板/tooltip 用长名，配装器只用简称）
_ATTR_SHORT = (
    ("外功会心效果", "会效"), ("内功会心效果", "会效"), ("全会心效果", "会效"),
    ("会心效果", "会效"), ("外功会心", "会心"), ("内功会心", "会心"),
    ("全会心", "会心"), ("会心", "会心"),
    ("外功破防", "破防"), ("内功破防", "破防"), ("破防", "破防"),
    ("外功攻击", "外攻"), ("内功攻击", "内攻"), ("全攻击", "攻击"), ("攻击", "攻击"),
    ("外功防御", "外防"), ("内功防御", "内防"), ("防御", "防御"),
    ("治疗", "治疗"), ("加速", "加速"), ("急速", "加速"), ("御劲", "御劲"),
    ("化劲", "化劲"), ("无双", "无双"), ("体质", "体质"), ("力道", "力道"),
    ("身法", "身法"), ("根骨", "根骨"), ("元气", "元气"), ("气血", "气血"),
)


def attr_short(name):
    """'外功破防等级' → '破防'；认不出就原样返回。"""
    n = str(name or "").replace("等级", "").strip()
    for k, v in _ATTR_SHORT:
        if n.startswith(k):
            return v
    return n


def parse_desc(desc):
    """茗伊 desc 富文本 → {score, props[(简称,值)], holes[简称]}。

    desc 段落顺序：装备词条 → [熔嵌孔] → [附魔效果] → 需要等级 → 特技/套装
    → 品质等级 → 装备分数(+强化+石头)。装分要把括号里的加成累加，
    否则显示的是未强化基础分（角色总分对不上）。

    孔属性只认「熔嵌孔：」条目（一条 = 一个孔，与石头数对得上）；
    戒指这类没有该条目的装备，孔加成直接列在「需要等级」之后，取第一条补齐。
    套装属性、装备特技文字不算孔，遇到即停。
    """
    out = {"score": 0, "props": [], "holes": []}
    if not desc:
        return out
    m = re.search(r"装备分数(\d+)", desc)
    if m:
        out["score"] = int(m.group(1))
        # 强化/石头的加成是紧跟其后的独立 text「 (+180+541)」
        mm = re.search(r"\(\s*(\+\d+(?:\s*\+\s*\d+)*)\s*\)", desc[m.end():m.end() + 300])
        if mm:
            out["score"] += sum(int(x) for x in re.findall(r"\d+", mm.group(1)))
    phase = 0          # 0=找词条 1=词条段 2=孔/附魔段 3=需要等级之后
    post = []          # 需要等级之后的属性（附魔效果 / 无熔嵌孔装备的孔加成）
    for raw in _RE_DESC_TEXT.findall(desc):
        t = raw.replace("\\n", "").replace("\\", "").strip()
        if not t:
            continue
        if "品质等级" in t or "装备分数" in t:
            break
        if "套装属性效果" in t or "能激活套装属性" in t:
            break               # 套装属性不是装备自身词条，后面也不会再有孔
        if re.match(r"^\(\s*\+[\d+\s]*\)$", t):
            continue            # 「(+52)」是上一条属性的强化加成，不打断分段
        if "需要等级" in t:
            phase = 3
            continue
        if "熔嵌孔" in t:
            phase = 2
            mm = _RE_PROP.match(t.split("：", 1)[-1].split(":")[-1])
            if mm:
                out["holes"].append(attr_short(mm.group(1)))
            continue
        mm = _RE_PROP.match(t)
        if phase == 0:
            if mm:
                phase = 1
                out["props"].append((attr_short(mm.group(1)), int(mm.group(2))))
            continue
        if phase == 1:
            if mm and len(out["props"]) < 8:
                out["props"].append((attr_short(mm.group(1)), int(mm.group(2))))
            else:
                phase = 2
            continue
        if phase == 3 and mm and len(post) < 2:
            post.append((attr_short(mm.group(1)), int(mm.group(2))))
    if not out["holes"] and post:
        out["holes"].append(post[0][0])
    return out


def _quality_from_desc(desc):
    """从茗伊 desc 取品质等级；取不到返回 0。"""
    m = _RE_QUALITY.search(desc or "")
    return int(m.group(1)) if m else 0


def build_equip_from_desc(desc, itemid=0, tabindex=0, pos_cn=""):
    """内置详情快照缺这件装备时，从茗伊 desc 自包含构造一份 JCL 详情。

    只在品质 965/1260 的装备上生效——这批装备的 tooltip 展示值与
    JCL `_Magic.attr` 基础值是 1:1（用快照里同品质装备逐条校验过）。
    低品级装备展示值带品级缩放，构造会算错，返回 None 继续走「详情缺失」。

    词条段只取「需要等级 / 熔嵌孔 / 套装 / 品质等级」之前的装备自身属性，
    避免把套装加成、熔嵌孔属性误算进装备本体。
    """
    q = _quality_from_desc(desc)
    if q not in _DESC_1TO1_QUALITY:
        return None
    texts = [x.replace("\\n", "").replace("\\", "").strip()
             for x in _RE_DESC_TEXT.findall(desc or "")]
    attrs = []
    seen = set()
    for t in texts:
        if not t:
            continue
        if ("需要等级" in t or "熔嵌孔" in t or "套装" in t
                or "品质等级" in t or "装备分数" in t
                or "激活套装" in t or t.startswith("[")):
            break
        m = _RE_PROP.match(t)
        if not m:
            continue
        key = m.group(1).replace("等级", "").strip()
        slot = _ATTR_SLOT.get(key)
        if slot and slot not in seen:
            seen.add(slot)
            attrs.append((slot, int(m.group(2))))
    if not attrs:
        return None
    eq = {
        "ID": int(itemid or tabindex or 0),
        "Name": "%s（本地解析）" % (pos_cn or "装备"),
        "Quality": 5, "Level": q, "_Attrs": [],
        "Base1Type": "atInvalid", "Base1Max": 0,
        "Base2Type": "atInvalid", "Base2Max": 0,
        "Base3Type": "atInvalid", "Base3Max": 0,
        "_FromDesc": True,
    }
    for i, (slot, val) in enumerate(attrs[:16], 1):
        eq["_Magic%dType" % i] = {
            "attr": [slot, str(val), str(val), None, None], "label": ""}
    for i in range(len(attrs) + 1, 17):
        eq["_Magic%dType" % i] = None
    return eq

# 门派 ID → 常用心法（技能ID，来自 pz_data.json 的 LE 表）。
# 一个门派可能有多心法，取输出心法为默认；UI 上允许用户切换。
FORCE_MOUNT = {
    1: 10026,                  # 天策·傲血战意
    2: 10015,                  # 纯阳·太虚剑意
    3: 10021,                  # 万花·花间游
    4: 10081,                  # 七秀·冰心诀
    5: 10003,                  # 少林·易筋经
    6: 10175,                  # 五毒·毒经
    7: 10224,                  # 唐门
    8: 10242,                  # 明教·焚影圣诀
    9: 10268,                  # 丐帮
    10: 10390,                 # 苍云·分山劲
    11: 10447,                 # 长歌·莫问
    12: 10464,                 # 霸刀
    13: 10533,                 # 蓬莱
    14: 10585,                 # 凌雪阁
    15: 10615,                 # 衍天宗·太玄经
    16: 10627,                 # 北天药宗·无方
    17: 10698,                 # 刀宗
    18: 10756,                 # 万灵山庄
    19: 10786,                 # 段氏
    20: 10821,                 # 无相楼
}
# 门派 ID → 该门派全部心法。配装页顶部的心法下拉只列这里，不再把所有心法
# 摊给用户选（用户 2026-11-29 要求：选完门派后心法要跟着收窄）。
# 顺序按游戏内常见「输出在前、治疗/防御在后」，默认值仍取 FORCE_MOUNT。
FORCE_MOUNTS = {
    1: (10026, 10062),                              # 天策：傲血战意 / 铁牢律
    2: (10015, 10014),                              # 纯阳：太虚剑意 / 紫霞功
    3: (10021, 10028),                              # 万花：花间游 / 离经易道
    4: (10081, 10080),                              # 七秀：冰心诀 / 云裳心经
    5: (10003, 10002),                              # 少林：易筋经 / 洗髓经
    6: (10175, 10176),                              # 五毒：毒经 / 补天诀
    7: (10224, 10225),                              # 唐门：箭弩 / 机关
    8: (10242, 10243),                              # 明教：焚影圣诀 / 明尊琉璃体
    9: (10268,),                                    # 丐帮：笑尘诀
    10: (10390, 10389),                             # 苍云：分山劲 / 铁骨衣
    11: (10447, 10448),                             # 长歌：莫问 / 相知
    12: (10464,), 13: (10533,), 14: (10585,),
    15: (10615,), 16: (10627, 10626), 17: (10698,),
    18: (10756,), 19: (10786,), 20: (10821,),
}
# 门派名 → 默认心法（force_norm 认不出来的编号，用套装检测到的门派名兜底）
FORCE_NAME_MOUNT = {
    "天策": 10026, "纯阳": 10015, "万花": 10021, "七秀": 10081,
    "少林": 10003, "五毒": 10175, "唐门": 10224, "明教": 10242,
    "丐帮": 10268, "苍云": 10390, "长歌": 10447, "霸刀": 10464,
    "蓬莱": 10533, "凌雪": 10585, "凌雪阁": 10585, "衍天": 10615,
    "衍天宗": 10615, "药宗": 10626, "北天药宗": 10627, "刀宗": 10698,
    "万灵": 10756, "万灵山庄": 10756, "段氏": 10786, "无相楼": 10821,
}
MOUNT_NAMES = {
    10002: "洗髓经", 10003: "易筋经", 10014: "紫霞功", 10015: "太虚剑意",
    10021: "花间游", 10026: "傲血战意", 10028: "离经易道", 10062: "铁牢律",
    10080: "云裳心经", 10081: "冰心诀", 10144: "问水诀", 10145: "山居剑意",
    10175: "毒经", 10176: "补天诀", 10224: "惊羽诀", 10225: "天罗诡道",
    10242: "焚影圣诀", 10243: "明尊琉璃体", 10268: "笑尘诀",
    10389: "铁骨衣", 10390: "分山劲", 10447: "莫问", 10448: "相知",
    10464: "北傲诀", 10533: "凌海诀", 10585: "隐龙诀", 10615: "太玄经",
    10626: "灵素", 10627: "无方", 10698: "孤锋诀", 10756: "山海心诀",
    10786: "周天功", 10821: "幽罗引",
}


def data_dir():
    """内置数据目录：源码 / 打包（Nuitka onefile 解压后的 __data__）都能找到。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, "jcl_data"),
              os.path.join(getattr(sys, "_MEIPASS", ""), "jcl_data"),
              os.path.join(here, "..", "jcl_data")):
        if p and os.path.isfile(os.path.join(p, "pz_core.js")):
            return p
    return os.path.join(here, "jcl_data")


def icon_path(icon_id):
    """装备/五行石/附魔图标的本地文件路径（内置 jcl_data/icons/{id}.png）。"""
    try:
        icon_id = int(icon_id or 0)
    except (TypeError, ValueError):
        return ""
    if icon_id <= 0:
        return ""
    p = os.path.join(data_dir(), "icons", "%d.png" % icon_id)
    return p if os.path.isfile(p) else ""


def find_equip_db(override=""):
    """自动找 equip_stat.v4.db；override 为设置里手动指定的客户端根目录。"""
    cands = []
    if override:
        cands.append(os.path.join(override, _DB_REL))
        cands.append(override if override.lower().endswith(".db") else "")
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, _DB_REL))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ""


def _copy_db(path, tag):
    tmp = os.path.join(tempfile.gettempdir(), "jx3_jcl_%s_%d.db" % (tag, os.getpid()))
    shutil.copy2(path, tmp)
    return tmp


def _parse_score(text):
    """装分是 Lua 表文本：{[2]=204669} 取 key=2；{207006,...} 取 key=1。"""
    if not text:
        return 0
    m = re.search(r"\[2\]\s*=\s*(\d+)", text)
    if m:
        return int(m.group(1))
    m = re.match(r"\{\s*(\d+)", text)
    if m:
        return int(m.group(1))
    return 0


# ── 内置装备详情快照 + 魔盒在线补 ──────────────────
_RES = None


def _online_cache_path():
    """在线补详情的本地缓存（用户数据目录，可写；内置快照只读）。"""
    root = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(root, "JX3KeyMover", "jcl_online_cache.json")


def _load_online_cache():
    try:
        with open(_online_cache_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_online_cache(cache):
    path = _online_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        pass


def load_resources():
    """内置快照 + 用户目录里的在线补详情缓存。

    2026-11-29：用户缓存曾大面积污染（同一 ID 被按错分类写成别的装备，
    如 46280 存成「弃捐带」而真名「峻决刀」），覆盖内置好数据后名字/图标
    双双错乱。现在内置快照已按 tabtype 重建为权威数据，缓存只做「补缺」，
    不再覆盖内置已有条目；且只认 ID 与 key 一致、字段完整的条目。
    """
    global _RES
    if _RES is None:
        path = os.path.join(data_dir(), "equip_details.json")
        with open(path, encoding="utf-8") as f:
            _RES = json.load(f)
        cache = _load_online_cache()
        for kind in _EQUIP_SUBS:
            bucket = _RES.setdefault(kind, {})
            for key, eq in (cache.get(kind) or {}).items():
                # 只补内置缺失的 ID；ID 必须和 key 一致，且带名字/属性
                if key in bucket or not isinstance(eq, dict):
                    continue
                try:
                    if int(eq.get("ID") or 0) != int(key):
                        continue
                except (TypeError, ValueError):
                    continue
                if not eq.get("Name") or not any(
                        eq.get("_Magic%dType" % i) for i in range(1, 17)):
                    continue
                bucket[key] = eq
    return _RES


def find_equip(tab, res=None, kind=None):
    """按装备 ID 查详情。kind 给定时只查该分类，避免跨分类 ID 撞号。"""
    res = res or load_resources()
    kinds = (kind,) if kind in _EQUIP_SUBS else ("weapon", "armor", "trinket")
    for k in kinds:
        hit = res.get(k, {}).get(str(tab))
        if hit:
            return hit
    return None


_ONLINE_DISABLED = False  # 网络不可达时本次进程停止重试，避免离线用户每次卡 30s


def fetch_equip_online(tabindex, subtype=None):
    """按 tabindex 从魔盒官方接口在线补装备详情。

    魔盒 node.jx3box.com/equip/{armor|weapon|trinket}?id=<id> 返回的装备对象与
    内置快照同构（自带 _Magic/_IconID/_SetData），是权威最新数据源。拉到后写入
    用户目录缓存并合并进当前资源，后续离线也能用。失败返回 None。

    不指定 subtype 时依次探测 armor/weapon/trinket（tabindex 与魔盒 ID 同一套）。
    """
    global _ONLINE_DISABLED
    if _ONLINE_DISABLED:
        return None
    try:
        tabindex = int(tabindex)
    except (TypeError, ValueError):
        return None
    if tabindex <= 0:
        return None
    # 缓存/快照里已有就不联网（指定分类时只认该分类，避免撞号）
    hit = find_equip(tabindex, kind=subtype if subtype in _EQUIP_SUBS else None)
    if hit:
        return hit

    order = ([subtype] if subtype in _EQUIP_SUBS else []) + [
        s for s in _EQUIP_SUBS if s != subtype]
    eq = None
    found_sub = None
    for sub in order:
        url = _BOX_EQUIP_API % (sub, tabindex)
        req = urllib.request.Request(url, headers={"User-Agent": _BOX_UA})
        # 本机环境有干扰代理，显式绕过（与 jx3box_api 的既有做法一致）
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with op.open(req, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8"))
            lst = data.get("list") or []
            if lst and int(lst[0].get("ID") or 0) == tabindex:
                eq, found_sub = lst[0], sub
                break
        except urllib.error.HTTPError:
            # 该 subtype 下没有这个 ID（404）→ 继续试下一个 subtype
            continue
        except Exception:
            # 网络不可达（超时/DNS/连接拒绝）→ 本次进程不再尝试，避免离线卡顿
            _ONLINE_DISABLED = True
            break
        time.sleep(0.1)
    if not eq:
        return None

    eq.pop("_fullResource", None)  # 大字段，JCL 不消费
    cache = _load_online_cache()
    cache.setdefault(found_sub, {})[str(tabindex)] = eq
    _save_online_cache(cache)
    # 合并进当前进程资源，立即生效
    res = load_resources()
    res.setdefault(found_sub, {})[str(tabindex)] = eq
    return eq


# ── 角色 / 装备读取 ────────────────────────────────
def list_roles(db_path=""):
    """返回 [{ownerkey,name,server,force,force_cn,role,role_cn,level,score,suit,time}, ...]"""
    db_path = db_path or find_equip_db()
    if not db_path:
        return []
    tmp = _copy_db(db_path, "roles")
    try:
        con = sqlite3.connect(tmp)
        con.row_factory = sqlite3.Row
        out = []
        for r in con.execute(
                "SELECT ownerkey,ownername,servername,ownerforce,ownerrole,"
                "ownerlevel,ownerscore,ownersuitindex,time FROM OwnerInfo"):
            force_raw = int(r["ownerforce"] or 0)
            force = force_norm(force_raw)
            role = int(r["ownerrole"] or 0)
            out.append({
                "ownerkey": r["ownerkey"],
                "name": r["ownername"] or "",
                "server": r["servername"] or "",
                "force_raw": force_raw,
                "force": force,
                "force_cn": FORCE_CN.get(force, ""),
                "role": role,
                "role_cn": ROLE_CN.get(role, ""),
                "level": int(r["ownerlevel"] or 0),
                "score": _parse_score(r["ownerscore"]),
                "suit": int(r["ownersuitindex"] or 1),
                "time": int(r["time"] or 0),
            })
        con.close()
        return out
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def equip_counts(db_path=""):
    """一次性统计每个角色每套的装备件数 → {(ownerkey, suitindex): count}。"""
    db_path = db_path or find_equip_db()
    if not db_path:
        return {}
    tmp = _copy_db(db_path, "counts")
    try:
        con = sqlite3.connect(tmp)
        out = {}
        for key, suit, n in con.execute(
                "SELECT ownerkey,suitindex,count(*) FROM EquipItems "
                "WHERE tabindex>0 AND boxindex BETWEEN 0 AND 12 GROUP BY ownerkey,suitindex"):
            out[(key, int(suit))] = int(n)
        con.close()
        return out
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def suit_detail_count(ownerkey, suit, db_path="", res=None):
    """该套装里有多少件装备能匹配到内置详情（用于判断"这身能不能算属性"）。"""
    db_path = db_path or find_equip_db()
    res = res or load_resources()
    if not db_path:
        return 0
    tmp = _copy_db(db_path, "dcount")
    try:
        con = sqlite3.connect(tmp)
        rows = con.execute(
            "SELECT tabindex,itemid,desc,boxindex FROM EquipItems WHERE ownerkey=? "
            "AND suitindex=? AND boxindex BETWEEN 0 AND 12 AND tabindex>0",
            (ownerkey, suit)).fetchall()
        con.close()
        n = 0
        for t, itemid, desc, bi in rows:
            if find_equip(int(t), res):
                n += 1
            elif build_equip_from_desc(desc, itemid, int(t), POS_CN.get(int(bi), "")):
                n += 1   # 高品级装备可从 desc 自包含解析，同样算「详情齐全」
        return n
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def list_suits(ownerkey, db_path=""):
    """该角色有哪些套装（suitindex 列表）。"""
    db_path = db_path or find_equip_db()
    if not db_path:
        return []
    tmp = _copy_db(db_path, "suits")
    try:
        con = sqlite3.connect(tmp)
        rows = [r[0] for r in con.execute(
            "SELECT DISTINCT suitindex FROM EquipItems WHERE ownerkey=? ORDER BY suitindex",
            (ownerkey,))]
        con.close()
        return rows
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _parse_stones(raw, res, equip=None):
    out = []
    if not raw or raw in ("0.0", "[]"):
        return out
    try:
        ids = json.loads(raw) if str(raw).startswith("[") else [int(float(raw))]
    except Exception:
        return out
    for i, sid in enumerate(ids):
        sid = int(sid)
        if sid <= 0:
            continue
        stone = res.get("enchant", {}).get(str(sid))
        lvl = STONE_LEVEL.get(sid)
        if stone:
            lvl = lvl or stone.get("stone_level")
        slot_raw = (equip or {}).get("_DiamondAttributeID%d" % (i + 1)) or \
                   ["atStrengthBase", "304", "304", "0", "0"]
        icon = int((stone or {}).get("icon") or (stone or {}).get("IconID") or 0)
        if not icon_path(icon):
            icon = sid if icon_path(sid) else 0
        out.append({
            "id": sid,
            "name": (stone or {}).get("Name", "五行石"),
            "level": int(lvl or 0),
            "icon": icon,
            "raw": list(slot_raw),
        })
    return out


def _enchant_brief(eid, res):
    """附魔 ID → {name, icon, stone}（展示用；查不到返回 None）。"""
    try:
        eid = int(eid or 0)
    except (TypeError, ValueError):
        return None
    if eid <= 0:
        return None
    e = res.get("enchant", {}).get(str(eid))
    if not e:
        return None
    icon = int(e.get("icon") or e.get("IconID") or 0)
    # 只认附魔表里真正的 IconID。以前「没有 icon 就拿附魔 ID 当图标 ID」，
    # 会把 16678 这类大附魔画成完全不相干的物品图标；宁可没图标也别画错。
    if not icon or not icon_path(icon):
        icon = 0
    return {
        "name": e.get("Name") or "",
        "icon": icon,
        "stone": bool(e.get("is_stone")),
        # 12-08：附魔属性文案（如「无双等级提高12」），详情渲染据此把
        # 大/小附魔属性行染成特效紫，与五行石属性词条（绿）区分开。
        "attr": (e.get("AttriName") or "").strip(),
        # 五行石 DestItemSubType 为 8/9/10；附魔是 0-7。用它排除五行石，
        # 避免「云冈石·裤(力道) 力道提高36」被误判成附魔而染紫。
        "is_stone_item": int(e.get("DestItemSubType") or 0) in (8, 9, 10),
    }


def _merge_enchants(eids, res):
    """多个附魔 ID → pz_core 期望的 {enchant, enhance}。"""
    attrs, singles = [], {}
    for eid in eids:
        if not eid or int(eid or 0) <= 0:
            continue
        ench = res.get("enchant", {}).get(str(int(eid)))
        if not ench:
            continue
        if ench.get("_Attrs"):
            for slot in ench["_Attrs"]:
                for n in (1, 2, 3, 4):
                    if ench.get("Attribute%dID" % n) == slot:
                        val = int(ench.get("Attribute%dValue1" % n) or
                                  ench.get("Attribute%dValue2" % n) or 0)
                        if val:
                            attrs.append([slot, val, val])
                        break
        else:
            slot = ench.get("Attribute1ID")
            val = int(ench.get("Attribute1Value1") or ench.get("Attribute1Value2") or 0)
            if slot and val:
                singles[slot] = singles.get(slot, 0) + val
    enchant = {"_Attrs": attrs} if attrs else {}
    enhance = None
    if singles:
        first = next(iter(singles.items()))
        enhance = {"Attribute1ID": first[0], "Attribute1Value1": first[1]}
        for k, v in list(singles.items())[1:]:
            attrs.append([k, v, v])
        if attrs:
            enchant = {"_Attrs": attrs}
    return enchant, enhance


def read_suit(ownerkey, suit, db_path="", res=None, verbose=False):
    """读一套装备：返回 (snapshot, 展示用装备列表)。

    snapshot 交给 JCL；展示列表每项含 部位/名称/tabindex/强化/石头/附魔/套装名。
    """
    db_path = db_path or find_equip_db()
    res = res or load_resources()
    if not db_path:
        return {}, []
    tmp = _copy_db(db_path, "equip")
    try:
        con = sqlite3.connect(tmp)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT boxindex,tabindex,tabtype,itemid,strength,diamond_enchant,"
            "fea_enchant,permanent_enchant,temporary_enchant,desc "
            "FROM EquipItems WHERE ownerkey=? AND suitindex=? ORDER BY boxindex",
            (ownerkey, suit)).fetchall()
        con.close()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass

    snap, show = {}, []
    # JCL 的 nT() 固定读 snapshot[PRIMARY_WEAPON/TERTIARY_WEAPON].stone，
    # 缺槽会抛 "stone of undefined"。先把这两个武器槽补成空占位。
    for k in ("PRIMARY_WEAPON", "TERTIARY_WEAPON", "SECONDARY_WEAPON"):
        snap[k] = {
            "equip": {"ID": 0, "Name": "", "_Attrs": [], "Quality": 0},
            "strength": 0, "embedding": [], "enchant": {}, "enhance": None,
            "magic_change": None, "stone": None,
        }
    for r in rows:
        bi = r["boxindex"]
        if bi not in POS or not r["desc"]:
            continue
        tab = int(r["tabindex"] or 0)
        sub = _sub_of_tabtype(r["tabtype"])
        eq = find_equip(tab, res, kind=sub)
        if not eq:
            # 内置快照缺件 → 优先从魔盒官方接口在线补。必须带分类（tabtype），
            # 否则同一 ID 在 armor/weapon/trinket 撞号会拿到别的装备。
            eq = fetch_equip_online(tab, subtype=sub)
        if not eq:
            # 魔盒也拿不到时，从茗伊 desc 自包含构造（仅高品级 1:1 可靠）。
            eq = build_equip_from_desc(
                r["desc"], r["itemid"], tab, POS_CN.get(bi, "")) or eq
        if not eq:
            if verbose:
                print("缺装备详情 tabindex=%s pos=%s" % (tab, POS[bi]))
            # 快照里没有这件新装备的详情（官方 CDN 未收录）。名字拿不到，但不能
            # 把裸 tabindex 甩到界面上，用部位名 + 明确标注兜底。
            eq = {"ID": tab, "_Attrs": [],
                  "Name": "%s·详情缺失" % POS_CN.get(bi, "装备")}
        stones = _parse_stones(r["diamond_enchant"], res, eq)
        enchant, enhance = _merge_enchants(
            [r["fea_enchant"], r["permanent_enchant"], r["temporary_enchant"]], res)
        snap[POS[bi]] = {
            "equip": eq,
            "strength": int(r["strength"] or 0),
            "embedding": [{"level": s["level"], "raw": s["raw"]} for s in stones],
            "enchant": enchant,
            "enhance": enhance,
            "magic_change": None,
            "stone": None,
        }
        try:
            icon_id = int(eq.get("_IconID") or 0)
        except (TypeError, ValueError):
            icon_id = 0
        # 大/小附魔分开：permanent_enchant=小附魔（写明属性，如「远风·腰·无双」），
        # temporary_enchant=大附魔（限时大附魔/血石），fea_enchant 归小附魔。
        small = [x for x in (_enchant_brief(r["permanent_enchant"], res),
                             _enchant_brief(r["fea_enchant"], res)) if x]
        big = [x for x in (_enchant_brief(r["temporary_enchant"], res),) if x]
        parsed = parse_desc(r["desc"])
        show.append({
            "pos": POS[bi], "pos_cn": POS_CN.get(bi, ""), "boxindex": bi,
            "name": eq.get("Name", ""), "tabindex": tab,
            "quality": int(eq.get("Quality") or 0),
            "icon_id": icon_id,
            "strength": int(r["strength"] or 0),
            # 6 满 / 8 满按装备自己的 MaxStrengthLevel 判定，不能统一写死 8
            "max_strength": int(eq.get("MaxStrengthLevel") or 0),
            # 茗伊 desc 原样带出去：它就是游戏 tooltip 的逐行原文（词条/熔嵌孔/
            # 附魔/套装/[2][4]/品质等级/装备分数 全在里面），装备详情面板直接
            # 按行渲染，不必再从 _Magic 反推，也不会和游戏显示值有偏差。
            "desc": r["desc"] or "",
            "score": parsed["score"],
            "props": parsed["props"],
            "holes": parsed["holes"],
            "stones": [{"name": s["name"], "level": s["level"], "icon": s.get("icon", 0)}
                       for s in stones],
            "small_ench": [{"name": x["name"], "icon": x["icon"], "attr": x.get("attr", ""),
                            "is_stone_item": x.get("is_stone_item", False)} for x in small],
            "big_ench": [{"name": x["name"], "icon": x["icon"], "attr": x.get("attr", ""),
                          "is_stone_item": x.get("is_stone_item", False)} for x in big],
            "enchants": [{"name": x["name"], "icon": x["icon"], "stone": x["stone"],
                          "attr": x.get("attr", "")}
                         for x in (small + big)],
        })
    show.sort(key=lambda x: x["boxindex"])
    return snap, show


# ── JCL 属性计算 ──────────────────────────────────
_ATTR_MAP = [
    # (显示名, 主属性 key, 百分比 key 或 None, 数值格式)
    ("面板攻击", "PhysicsAttackPower", None, "int"),
    ("基础攻击", "PhysicsAttackPowerBase", None, "int"),
    ("会心", "PhysicsCriticalStrike", "PhysicsCriticalStrikeRate", "both"),
    ("会心效果", "PhysicsCriticalDamagePower", "PhysicsCriticalDamagePowerPercent", "both2"),
    ("加速", "Haste", "HastePercent", "both"),
    ("力道", "Strength", None, "int"),
    ("破防", "PhysicsOvercome", "PhysicsOvercomePercent", "both"),
    ("无双", "Strain", "StrainPercent", "both"),
    ("最大气血值", "MaxHealth", None, "int"),
    ("御劲", "Toughness", "ToughnessDefCriticalPercent", "both"),
    ("化劲", "DecriticalDamage", "DecriticalDamagePercent", "both"),
]


def _fmt_val(v):
    if isinstance(v, float):
        return int(round(v))
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def format_attrs(raw):
    """JCL 原始属性字典 → [(显示名, 显示值文本), ...]（按 MiCan 顺序）。"""
    out = []
    for label, k1, k2, kind in _ATTR_MAP:
        v1 = raw.get(k1, 0) or 0
        if kind == "int":
            val = "%d" % round(_fmt_val(v1))
        elif kind in ("both", "both2"):
            v2 = raw.get(k2, 0) or 0
            n = int(round(_fmt_val(v1)))
            # 数值为 0 时只留百分比，避免 "0 / 9.96%" 这种别扭写法
            val = "%d / %.2f%%" % (n, v2 * 100) if n else "%.2f%%" % (v2 * 100)
        else:
            val = str(v1)
        out.append((label, val))
    return out


def game_attrs(raw):
    """游戏内「属性」面板的 11 项显示值（第一页6项 + 第二页6项，加速去重）。

    顺序照截图：力道/攻击力/命中/会心/会心效果/加速/破防/无双/御劲/化劲/跑速。
    命中、跑速是角色基础常量，JCL 无对应字段，按游戏显示固定值。
    返回 [(名称, 显示文本), ...]。
    """
    def num(k):
        return "%d" % round(_fmt_val(raw.get(k, 0) or 0))

    def pct(k, scale=100.0):
        v = (raw.get(k, 0) or 0) * scale
        if abs(v - round(v)) < 1e-6:
            return "%d%%" % round(v)
        return "%.2f%%" % v

    return [
        ("力道", num("Strength")),
        ("攻击力", num("PhysicsAttackPower")),
        ("命中", "100%"),
        ("会心", pct("PhysicsCriticalStrikeRate")),
        ("会心效果", pct("PhysicsCriticalDamagePowerPercent")),
        ("加速", pct("HastePercent")),
        ("破防", pct("PhysicsOvercomePercent")),
        ("无双", pct("StrainPercent")),
        ("御劲", pct("ToughnessDefCriticalPercent")),
        ("化劲", pct("DecriticalDamagePercent")),
        ("跑速", "24"),
    ]


_ENG = None


def build_set_collection(snapshot):
    """按 SetID 统计已装备件数，生成魔盒核心要的 setCollection。

    核心的 sT() 只在 count>=2 时套用 [2] 效果、>=4 时套用 [4] 效果，
    件数不够它会自己忽略，所以这里不必预先过滤。setData 直接用装备自带
    的 _SetData（就是 [2][4] 那几行的原始数值），不做任何换算。
    """
    groups = {}
    for v in (snapshot or {}).values():
        eq = (v or {}).get("equip") or {}
        sid = eq.get("SetID") or 0
        sd = eq.get("_SetData")
        if not sid or not sd:
            continue
        g = groups.get(str(sid))
        if g is None:
            g = groups[str(sid)] = {"count": 0, "setData": sd}
        g["count"] += 1
    return list(groups.values())


def calc_attributes(snapshot, mount=0, use_heavy=False, engine=None):
    """跑 JCL 计算。返回 (raw_dict, err)。err 为空表示成功。"""
    global _ENG
    eng = engine
    if eng is None:
        try:
            from PySide6.QtQml import QJSEngine
            if _ENG is None:
                _ENG = QJSEngine()
            eng = _ENG
        except Exception as e:
            return {}, "QJSEngine 不可用: %s" % e
    dd = data_dir()
    try:
        if not hasattr(eng, "_jcl_ready"):
            data = json.load(open(os.path.join(dd, "pz_data.json"), encoding="utf-8"))
            core = open(os.path.join(dd, "pz_core.js"), encoding="utf-8").read()
            calc = open(os.path.join(dd, "pz_calculator.js"), encoding="utf-8").read()
            eng.evaluate("var JX3BOX_DATA = %s;" % json.dumps(data, ensure_ascii=False))
            eng.evaluate(core)
            eng.evaluate(calc)
            eng._jcl_ready = True
        payload = {
            "snapshot": snapshot, "mount": mount,
            "setCollection": build_set_collection(snapshot),
            "useHeavy": bool(use_heavy), "talentCode": [], "bodyType": 0, "level": 0,
        }
        ret = eng.evaluate("calculateJx3boxAttributes(%s)" %
                           json.dumps(json.dumps(payload, ensure_ascii=False)))
        if ret.isError():
            return {}, "JS 错误: %s" % ret.toString()
        raw = json.loads(ret.toString())["raw"]
        return raw, ""
    except Exception as e:
        return {}, str(e)


def analyze_role(ownerkey, suit, db_path="", mount=0, force=0, engine=None):
    """一步到位：读装备 + 算属性。返回 dict：
    {ok, err, show, attrs(raw), formatted, missing:[部位名...], mount, mount_name}
    """
    res = load_resources()
    snap, show = read_suit(ownerkey, suit, db_path, res)
    missing = [s["pos_cn"] for s in show if "详情缺失" in (s["name"] or "")]
    if not mount:
        mount = FORCE_MOUNT.get(force, 10268)
    raw, err = calc_attributes(snap, mount=mount, engine=engine)
    return {
        "ok": not err, "err": err, "show": show, "raw": raw,
        "formatted": format_attrs(raw) if not err else [],
        "missing": missing, "mount": mount,
        "mount_name": MOUNT_NAMES.get(mount, "心法%s" % mount),
    }


# ── 魔盒配装器「数据版」导出 ────────────────────────
# 配装器前端 displaycode() 的格式：EquipList 每格 id = "{tab_type}_{装备ID}"，
# tab_type 由部位类别决定（武器 6 / 防具 7 / 饰品 8）。
# 导入端（De/Ae）会逐条校验，这些边界必须踩准：
#   · id 必须匹配 ^([678])_([1-9]\d*)$ 且首段 == 该部位 tab_type
#   · strength 0~8 整数；GrowthLevel 0~30 且必须是 10 的倍数
#   · embedding 长度必须等于该装备孔数，每项 0~8（0 = 空孔）
#   · stone（五彩石）只有 PRIMARY/TERTIARY_WEAPON 能非空
BOX_TAB_TYPE = {
    "PRIMARY_WEAPON": 6, "TERTIARY_WEAPON": 6, "SECONDARY_WEAPON": 6,
    "HAT": 7, "JACKET": 7, "BELT": 7, "WRIST": 7, "BOTTOMS": 7, "SHOES": 7,
    "NECKLACE": 8, "PENDANT": 8, "RING_1": 8, "RING_2": 8,
}
# 茗伊 boxindex → 魔盒部位键。注意两个体系的武器命名是错位的：
# 茗伊 0=主武器 1=副武器(重兵) 2=暗器；魔盒 PRIMARY=武器 TERTIARY=重兵 SECONDARY=暗器。
BOX_TO_POS = {
    0: "PRIMARY_WEAPON", 1: "TERTIARY_WEAPON", 2: "SECONDARY_WEAPON",
    3: "JACKET", 4: "HAT", 5: "NECKLACE", 6: "RING_1", 7: "RING_2",
    8: "BELT", 9: "PENDANT", 10: "BOTTOMS", 11: "SHOES", 12: "WRIST",
}


def _stone_ids(raw):
    """diamond_enchant → 按孔序的石头 ID 列表（0 = 该孔空着）。"""
    if raw in (None, "", 0, "0", "0.0", "[]"):
        return []
    try:
        if str(raw).startswith("["):
            return [int(float(x)) for x in json.loads(raw)]
        return [int(float(raw))]
    except (TypeError, ValueError):
        return []


def _stone_level_of(sid, res):
    sid = int(sid or 0)
    if sid <= 0:
        return 0
    lvl = STONE_LEVEL.get(sid)
    if not lvl:
        e = res.get("enchant", {}).get(str(sid)) or {}
        lvl = e.get("stone_level") or 0
    try:
        return max(0, min(8, int(lvl or 0)))
    except (TypeError, ValueError):
        return 0


def export_box_code(ownerkey, suit, mount=0, db_path="", title="", res=None):
    """生成魔盒配装器「数据版」JSON（整段粘贴进配装器「导入」即可）。

    只带装备 ID / 精炼 / 五行石 / 附魔——不猜五彩石和奇穴，避免导不进去。
    返回 (json_text, meta)；读不到数据时 json_text 为 ""。
    """
    db_path = db_path or find_equip_db()
    res = res or load_resources()
    if not db_path:
        return "", {"err": "找不到本机茗伊装备库"}
    role = next((r for r in list_roles(db_path) if r["ownerkey"] == ownerkey), None)
    if not role:
        return "", {"err": "本地没有该角色"}
    tmp = _copy_db(db_path, "pzexp")
    try:
        con = sqlite3.connect(tmp)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT boxindex,tabtype,tabindex,strength,diamond_enchant,"
            "fea_enchant,permanent_enchant,temporary_enchant,desc "
            "FROM EquipItems WHERE ownerkey=? AND suitindex=? ORDER BY boxindex",
            (ownerkey, suit)).fetchall()
        con.close()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass

    equip_list, skipped = {}, []
    for r in rows:
        bi = int(r["boxindex"])
        pos = BOX_TO_POS.get(bi)
        if not pos:
            continue
        eid = int(r["tabindex"] or 0)
        if eid <= 0:
            continue
        # 按 tabtype 指定分类，避免撞号拿到别的装备（孔数/附魔都会错）。
        sub = _sub_of_tabtype(r["tabtype"])
        eq = find_equip(eid, res, kind=sub) or {}
        if not eq:
            eq = fetch_equip_online(eid, subtype=sub) or {}
        holes = [i for i in (1, 2, 3) if eq.get("_DiamondAttributeID%d" % i)]
        ids = _stone_ids(r["diamond_enchant"])
        if not holes:
            # 详情快照没有孔数据时，孔数只能按「实际镶嵌的石头数」推：
            # 有 N 颗石头 = 至少 N 个孔；没石头 = 空孔数组。
            # 不能用 parse_desc()["holes"]——那是属性计算用的「孔加成词条」
            # （戒指没有熔嵌孔条目时会把「需要等级」后的第一条属性补成孔），
            # 拿它当孔数会让无孔戒指导出 embedding=[0]，魔盒报
            # 「镶嵌数量与装备孔数不一致：RING_1.embedding」。
            holes = list(range(len(ids)))
        emb = [_stone_level_of(ids[i], res) if i < len(ids) else 0
               for i in range(len(holes))]
        item = {
            "id": "%d_%d" % (BOX_TAB_TYPE.get(pos, 7), eid),
            "strength": max(0, min(8, int(r["strength"] or 0))),
            "GrowthLevel": 0,
            "embedding": emb,
        }
        # 附魔：小附魔（自选/部位附魔）→ enhance，大附魔（限时血石）→ enchant
        small = [int(r["permanent_enchant"] or 0), int(r["fea_enchant"] or 0)]
        small = [x for x in small if x > 0]
        big = int(r["temporary_enchant"] or 0)
        if small:
            item["enhance"] = int(small[0])
        if big > 0:
            item["enchant"] = int(big)
        if not eq:
            skipped.append(POS_CN.get(bi, str(pos)))
        equip_list[pos] = item

    mount = int(mount or 0) or FORCE_MOUNT.get(role.get("force") or 0, 10145)
    body = int(role.get("role") or 1)
    data = {
        "client": "std",
        "Mount": mount,
        "BodyType": body if body in (1, 2, 5, 6) else 1,
        "EquipList": equip_list,
    }
    if title:
        data["Title"] = title
    return json.dumps(data, ensure_ascii=False), {
        "count": len(equip_list), "skipped": skipped,
        "mount": mount, "mount_name": MOUNT_NAMES.get(mount, str(mount)),
        "role": role,
    }


if __name__ == "__main__":
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication(sys.argv)
    roles = list_roles()
    print("角色数:", len(roles))
    for r in roles[:5]:
        print(" ", r["name"], r["server"], r["force_cn"], r["role_cn"],
              r["level"], r["score"])
    if roles:
        r = roles[0]
        print("\n=== 分析 %s 套装 %s ===" % (r["name"], r["suit"]))
        res = analyze_role(r["ownerkey"], r["suit"])
        print("err:", res["err"], "缺件:", res["missing"])
        for x in res["show"]:
            print("  %-6s %-24s 强%s %s" % (
                x["pos_cn"], x["name"], x["strength"],
                ",".join("%s·%s" % (s["name"], s["level"]) for s in x["stones"])))
        for k, v in res["formatted"]:
            print("  %-8s %s" % (k, v))
