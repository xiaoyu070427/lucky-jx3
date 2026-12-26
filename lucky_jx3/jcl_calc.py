# -*- coding: utf-8 -*-
"""开心大侠 · 本地角色装备快照 + JCL 属性计算（纯标准库 + PySide6 QJSEngine）。

数据通路：
    游戏目录 equip_stat.v4.db（明文 SQLite，读角色/装备/强化/石头/附魔 ID）
  + 装备详情：**全部来自魔盒官方接口**（node.jx3box.com/equip/{分类}?id=），
    按 tabtype 指定分类（同一 ID 在 armor/weapon/trinket 是三套独立 ID 空间，
    不指定分类必然串号）。拉到的结果写用户目录缓存，下次直接命中不联网。
  + jcl_data/（内置：pz_core.js / pz_data.json / enchant_details.json 附魔名表）
  → 构造 JCL snapshot → QJSEngine 执行 → 属性字典

2026-12-09：内置装备详情快照（equip_details.json，作者本机的 642 条）已删除。
  它是「开发机见过的装备」子集，别的用户记录里的 ID 不在表里 → 识别成缺失；
  更糟的是当年建库把分类混了，同一 ID 在错分类下命中就显示成别的装备（串号）。
  现在没有任何本地装备库，一件都走魔盒，谁用都对；离线首次会缺名字，联网后永久缓存。
  接口见 fetch_equip_online() / prefetch_equips()。

设计要点：
- 只读：所有 SQLite 先 copy2 到临时目录再打开（茗伊独占写）。
- 无全局 Qt：QJSEngine 由调用方传入或在此惰性创建，避免拖垮启动。
- 门派/体型 ID → 名称、装分 Lua 表解析都在此收口。
"""
import json
import os
from contextlib import closing
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
import urllib.parse

_DIRECT_OPENER = None


def _direct_opener():
    """全模块复用同一个「不走系统代理」的 opener。

    每次 urllib.request.build_opener 都新建 SSLContext → 枚举 Windows 根证书库，
    并产生 OpenerDirector↔Handler 循环垃圾（靠自动 GC 收）；魔盒装备接口属于高
    频调用，统一复用后既快（省一次证书枚举）也不再持续产垃圾。
    """
    global _DIRECT_OPENER
    if _DIRECT_OPENER is None:
        _DIRECT_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _DIRECT_OPENER


_PE32W = None


def _pe32w_class():
    """进程快照结构体只建一次类（函数内每次建会新造一批 CField 类型垃圾）。"""
    global _PE32W
    if _PE32W is None:
        import ctypes
        from ctypes import wintypes

        class PE32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t),
                        ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD),
                        ("szExeFile", wintypes.WCHAR * 260)]
        _PE32W = PE32W
    return _PE32W

# 游戏客户端安装根：**不再硬编码任何具体盘符/目录**。
#
# 以前的 E:\Game\剑网三\JX3\bin\zhcn_hd 这类写死路径只对开发机有效，
# 分享给别人时别人的游戏装在哪根本不知道，属于无效兜底。现在一律靠
# 调用方传入实际定位到的路径（设置里定位 / 运行时自动定位 / 运行中的
# 游戏进程反推）。传空就表示「还没定位」，上层应提示用户去定位，而不是
# 拿一个别人的路径瞎猜。保留变量名只为兼容 mingyi_money 的 import。
_GAME_HINTS = []
# 2026-12-14 合并本地修复：茗伊数据目录按服别分（正式 @zhcn_hd / 体验服 @zhcn_exp）。
# 上游 v1.12 仍写死 @zhcn_hd，定位到测试服后配装库永远读不到，这里按来源路径推断。
def server_tag(source=""):
    """从客户端路径 / 模式串推断茗伊数据目录的服别后缀。"""
    s = str(source or "").lower().replace("/", "\\")
    if any(k in s for k in ("zhcn_exp", "jx3_exp", "zhcn_test",
                            "体验服", "体服", "test")):
        return "@zhcn_exp"
    return "@zhcn_hd"


def data_rel(source="", filename="equip_stat.v4.db"):
    """按来源路径推断服别，构造 interface/my#data/... 相对路径。"""
    return os.path.join("interface", "my#data", "!all-users" + server_tag(source),
                        "userdata", "role_statistics", filename)


_DB_REL = data_rel("", "equip_stat.v4.db")   # 默认正式服，兼容旧调用

DETAIL_SOURCE = "online"  # 2026-12-09 起只有魔盒在线（+ 用户目录缓存），无内置库

# 魔盒官方装备详情接口（权威、最新，运行时不依赖外部助手程序）。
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
# 门派 ID → 名称（标准 ForceID，来自魔盒/游戏内编号）
FORCE_CN = {
    1: "天策", 2: "纯阳", 3: "万花", 4: "七秀", 5: "少林", 6: "五毒",
    7: "唐门", 8: "明教", 9: "丐帮", 10: "苍云", 11: "长歌", 12: "霸刀",
    13: "蓬莱", 14: "凌雪阁", 15: "衍天宗", 16: "北天药宗", 17: "刀宗",
    18: "万灵山庄", 19: "段氏", 20: "无相楼",
}

# 茗伊 OwnerInfo.ownerforce 的编码 → 标准 ForceID。
# 2026-12-10 用每个角色真实主武器的魔盒 BelongSchool 逐项实测反推：
#   2→万花 3→天策 4→纯阳 5→七秀 6→五毒 9→丐帮 10→明教
#   21→苍云 22→长歌 25→凌雪；211→衍天 212→药宗 213→刀宗 214→万灵 215→段氏
# 关键：1..10 段**不是**标准 ForceID，也不是简单 +1 偏移（3 是天策不是万花），
# 是茗伊自己的门派顺序号，只能逐项查表。旧代码把 ownerforce 直接当标准 ID，
# 导致「风戾」(3=天策) 被显示成万花、心法显示「花间游」，属性也按内功职业算。
# 未实测的编号不猜、保持原样（返回 0 让上层显示「—」），别再按头涂色。
_OWNERFORCE_TO_FORCE = {
    2: 3,    # 万花
    3: 1,    # 天策
    4: 2,    # 纯阳
    5: 4,    # 七秀
    6: 6,    # 五毒
    9: 9,    # 丐帮
    10: 8,   # 明教
    21: 10,  # 苍云
    22: 11,  # 长歌
    25: 14,  # 凌雪阁
    211: 15, # 衍天宗
    212: 16, # 北天药宗
    213: 17, # 刀宗
    214: 18, # 万灵山庄
    215: 19, # 段氏
}


def force_norm(raw):
    """把茗伊 ownerforce 编码归一到标准 ForceID；未实测编号返回原值。"""
    try:
        v = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return _OWNERFORCE_TO_FORCE.get(v, v)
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
    ("身法", "身法"), ("根骨", "根骨"), ("元气", "元气"),
    # 「额外提高气血上限」这类：动词在名字前面，先剥动词再走表
    ("气血上限", "气血"), ("气血最大值", "气血"), ("气血", "气血"),
    ("招式产生威胁", "威胁"), ("招式产生的威胁", "威胁"),
    ("招式产生的威胁变化", "威胁"),
    ("破招值", "破招"), ("拆招值", "拆招"),
    ("闪避", "闪避"), ("招架", "招架"), ("全能", "全能"),
)

# 内功分阴阳/毒性/混元性，简称统一去掉前缀（配装器格子窄，按主属性归类）
_INNER_PREFIX = ("阴性内功", "毒性内功", "混元性内功", "阴阳内功", "混元内功")


def attr_short(name):
    """'外功破防等级' → '破防'；'额外提高气血上限' → '气血'；认不出原样返回。

    词序有三种，都要能认：
      · 属性在前：体质提高 / 外功破防等级提高
      · 动词在前：额外提高气血上限（游戏里「额外」= 装备附加属性）
      · 内功带前缀：阴性内功会心等级 → 会心
    """
    n = str(name or "").replace("等级", "").strip()
    # 剥掉「额外提高 / 额外增加 / 提高 / 增加」这类前后动词
    n = re.sub(r"^额外(?:提高|增加)\s*", "", n)
    n = re.sub(r"(?:提高|增加|变化)\s*$", "", n).strip()
    # 动词前的「额外」：外功防御等级额外 → 外功防御等级
    n = re.sub(r"额外$", "", n).strip()
    # 内功流派前缀统一去掉
    for p in _INNER_PREFIX:
        if n.startswith(p):
            n = "内功" + n[len(p):]
            break
    for k, v in _ATTR_SHORT:
        if n.startswith(k):
            return v
    return n


def hole_attr_name(seg):
    """从「熔嵌孔：XXX」的原始片段里取出属性名。

    游戏原文动词位置不固定，两种都要认：
      额外提高气血上限389  → 气血上限  （动词「提高」夹在中间）
      外功防御等级提高？    → 外功防御等级
      外功防御等级额外提高？ → 外功防御等级
    seg 是「熔嵌孔：」之后到下一个引号/标签之前的文本。
    """
    s = str(seg or "").strip()
    head = re.split(r'\d|？|\?|"|\\|<', s)[0].strip()
    parts = re.split(r'(提高|增加|变化)', head)
    if head.startswith("额外") and len(parts[0]) <= 2:
        # 「额外提高气血上限」：动词在属性名前面，取动词后面的部分
        return (parts[2] if len(parts) > 2 else head[2:]).strip()
    name = parts[0].strip()
    return re.sub(r'额外$', '', name).strip() or head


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
    # 熔嵌孔属性：不能靠「提高+数字」的属性正则——没嵌石头或表里是「身法提高？」，
    # 数值缺失就整条丢掉，列表里 2 颗石头只显示 1 个属性。这里按行直接取
    # 「熔嵌孔：<属性>提高」里的属性名，一孔一条，和石头图标数对得上。
    holes = []
    # 捕获「熔嵌孔：」后的一整段（到数字/引号为止），再由 hole_attr_name 解析。
    # 不能直接用「(名字)(?:提高|增加)」——「额外提高气血上限」会把「额外」当名字。
    for hm in re.finditer(r'熔嵌孔[：:]\s*([^"\\<\d]{2,24})', desc or ""):
        hs = attr_short(hole_attr_name(hm.group(1)))
        if hs and hs not in holes:
            holes.append(hs)
    if holes:
        out["holes"] = holes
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
# 心法名 → 技能 ID（detect_mount 用；与 MOUNT_NAMES 互逆）。
_MOUNT_ID_BY_NAME = {v: k for k, v in {
    10002: "洗髓经", 10003: "易筋经", 10014: "紫霞功", 10015: "太虚剑意",
    10021: "花间游", 10026: "傲血战意", 10028: "离经易道", 10062: "铁牢律",
    10080: "云裳心经", 10081: "冰心诀", 10144: "问水诀", 10145: "山居剑意",
    10175: "毒经", 10176: "补天诀", 10224: "惊羽诀", 10225: "天罗诡道",
    10242: "焚影圣诀", 10243: "明尊琉璃体", 10268: "笑尘诀",
    10389: "铁骨衣", 10390: "分山劲", 10447: "莫问", 10448: "相知",
    10464: "北傲诀", 10533: "凌海诀", 10585: "隐龙诀", 10615: "太玄经",
    10626: "灵素", 10627: "无方", 10698: "孤锋诀", 10756: "山海心诀",
    10786: "周天功", 10821: "幽罗引",
}.items()}

# 2026-12-11：搜索候选的 kungfu 可能给门派名、心法名或推栏拼音。
# 统一在这里归一到标准中文门派名：心法名 → 技能 ID → 门派 ID → 门派名，
# 全部复用上表，不另抄一份映射（避免两处维护再对不上）。
_MOUNT_FORCE_ID = {}
for _fid, _mids in FORCE_MOUNTS.items():
    for _mid in _mids:
        _MOUNT_FORCE_ID[_mid] = _fid
# FORCE_CN / FORCE_MOUNTS 没有藏剑（门派编号不在这张标准表里），但
# 10144 问水诀 / 10145 山居剑意确实是藏剑心法，单独补齐，避免反推为空。
_MOUNT_FORCE_EXTRA = {10144: "藏剑", 10145: "藏剑"}
# 门派别名（凌雪/衍天/药宗/万灵…）用默认心法反查标准门派名
_FORCE_NAME_ALIAS = {}
for _alias, _mid in FORCE_NAME_MOUNT.items():
    _fname = _MOUNT_FORCE_EXTRA.get(_mid) or FORCE_CN.get(
        _MOUNT_FORCE_ID.get(_mid, 0), "")
    if _fname:
        _FORCE_NAME_ALIAS[_alias] = _fname


def force_from_kungfu(name):
    """心法名 / 门派名 / 门派别名 → 标准中文门派名；认不出返回 ''。

    只认中文名。推栏拼音 slug（yijin / huajian…）由主程序的
    _JjcDialogBase.KUNGFU_CN 先转成中文门派名再传进来。
    """
    s = str(name or "").strip()
    if not s:
        return ""
    if s in FORCE_CN.values():
        return s
    if s in _FORCE_NAME_ALIAS:
        return _FORCE_NAME_ALIAS[s]
    mid = _MOUNT_ID_BY_NAME.get(s)
    if mid:
        return _MOUNT_FORCE_EXTRA.get(mid) or FORCE_CN.get(
            _MOUNT_FORCE_ID.get(mid, 0), "")
    return ""


def mount_from_descs(descs, force):
    """纯逻辑：从主武器 desc 列表（已按 tabindex 降序）反推心法 ID。"""
    f = int(force or 0)
    fc = FORCE_CN.get(f, "")
    if not fc:
        return 0
    mine = set(_MOUNT_ID_BY_NAME[k] for k in
               (MOUNT_NAMES.get(i, "") for i in FORCE_MOUNTS.get(f, ()))
               if k in _MOUNT_ID_BY_NAME)
    if not mine:
        return 0
    for desc in descs:
        m = re.search(r'推荐心法[：:]\s*([^"\\<]{2,160})', desc or "")
        if not m:
            continue
        # 只取「门派(心法名)」里本门派的那几个
        found = set()
        for school, kname in re.findall(r'([\u4e00-\u9fa5]{2,6})\(([^)]{1,8})\)', m.group(1)):
            if school != fc:
                continue
            mid = _MOUNT_ID_BY_NAME.get(kname)
            if mid in mine:
                found.add(mid)
        if len(found) == 1:
            return next(iter(found))
        # 通用武器写了多个门派 → 不定，继续看下一把（同套装可能有多把武器）
    return 0


def detect_mount(ownerkey, suit, force, db_path=""):
    """从当前套装主武器的 desc「推荐心法」反推角色真实心法 ID。

    茗伊库不存「当前心法」字段（ownerrole 是体型不是心法）。但每件武器 desc
    都带「推荐心法：门派(心法)」，专用心法武器只写一个心法，可信；通用武器写
    多个门派心法，无法确定。规则：取当前套装 tabindex 最高的主武器，若推荐
    心法里**只出现本门派且唯一一个心法**就采用，否则回退 0 由 UI 用默认心法。

    实测覆盖：斩咎套1=铁骨衣、风戾套1=铁牢律、你丑你说的对套2=云裳心经、
    萤惑守心套1=笑尘诀、涧寻套2=相知、相宁套1=毒经。
    """
    db_path = db_path or find_equip_db()
    if not db_path:
        return 0
    tmp = _copy_db(db_path, "mount")
    try:
        with closing(sqlite3.connect(tmp)) as con:
            rows = con.execute(
                "SELECT desc FROM EquipItems WHERE ownerkey=? AND suitindex=? "
                "AND tabtype=6 AND tabindex>1000 ORDER BY tabindex DESC",
                (ownerkey, int(suit or 1))).fetchall()
    except sqlite3.Error:
        return 0
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return mount_from_descs([r[0] for r in rows], force)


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


# 2026-12-09：本会话「已定位到的客户端根」登记处。
# 主程序定位成功（配置里的旧路径 / 自动扫描 / 手动选择）后调 set_client_root()，
# 之后所有无参调用（find_equip_db() / live_client_roots() / 茗伊那几条线）都直接
# 拿它，不再退到「枚举进程 + 注册表」——那两层在游戏没开、机器没卸载条目时是空的
# （作者本机就是这种情况），会导致明明定位成功却读不到金钱/角色库。
_SESSION_CLIENT_ROOTS = []


def set_client_root(path):
    """登记本会话的客户端根。传 ...\\zhcn_hd、...\\zhcn_hd\\userdata 或游戏根都行。

    内部统一上溯成「其下真有 interface/my#data 的那个目录」，与 live_client_roots
    的收口条件一致；没有这个结构的路径直接忽略，避免把错路径带进后续读取。
    返回实际登记的根（空串表示没登记）。
    """
    p = str(path or "").strip()
    if not p:
        return ""
    try:
        p = os.path.abspath(p)
    except Exception:
        return ""
    for _ in range(6):
        if p and os.path.isdir(os.path.join(p, "interface", "my#data")):
            low = p.lower()
            # 插到最前：切服（正式↔测试）后，无参调用必须优先拿到「最近一次定位」
            # 的那份客户端，否则 find_equip_db() 会按列表顺序拿到上一个服的库。
            _SESSION_CLIENT_ROOTS[:] = [x for x in _SESSION_CLIENT_ROOTS
                                        if x.lower() != low]
            _SESSION_CLIENT_ROOTS.insert(0, p)
            return p
        nxt = os.path.dirname(p.rstrip("\\/"))
        if not nxt or nxt == p:
            break
        p = nxt
    return ""


def session_client_roots():
    """本会话已登记的客户端根（仍是目录的才算，用户中途改目录也不会用到死路径）。"""
    out = []
    for p in list(_SESSION_CLIENT_ROOTS):
        try:
            if os.path.isdir(os.path.join(p, "interface", "my#data")):
                out.append(p)
        except OSError:
            pass
    return out


def live_client_roots():
    """不靠硬编码，靠「真实可靠的线索」找出可能的客户端根目录（给无参调用兜底）。

    优先级：⓪ 本会话已定位到的根（主程序登记，最准且不用扫）；
            ① 正在运行的游戏进程 exe 反推上级目录（挪到哪都行）；
            ② 卸载注册表里的 InstallLocation / DisplayIcon。
    纯标准库 + ctypes，不依赖 jx3_keymover（避免循环导入）。拿不到返回 []。
    """
    out, seen = [], set()

    for _p in session_client_roots():      # ⓪ 会话定位优先，命中就不必枚举进程
        try:
            out.append(_p)
            seen.add(_p.lower())
        except Exception:
            pass
    if out:
        return out

    def add(p):
        """只收「真的是客户端目录」的：必须是目录，且其下有 interface/my#data。

        不做过头上溯（以前会把 E:\\ 这种盘根也当候选），也不收空壳目录。
        """
        try:
            p = os.path.abspath(str(p))
        except Exception:
            return
        if not p or p.lower() in seen:
            return
        # 盘根（"E:\\"）或过浅目录直接扔
        drive, tail = os.path.splitdrive(p)
        if not tail.strip("\\/"):
            return
        if not os.path.isdir(os.path.join(p, "interface", "my#data")):
            return
        seen.add(p.lower())
        out.append(p)

    # ① 运行中的游戏进程
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            snap = k32.CreateToolhelp32Snapshot(0x2, 0)

            PE32W = _pe32w_class()
            want = {"jx3clientx64", "jx3client"}
            ent = PE32W()
            ent.dwSize = ctypes.sizeof(PE32W)
            try:
                ok = k32.Process32FirstW(snap, ctypes.byref(ent))
                while ok:
                    if ent.szExeFile.lower().rsplit(".", 1)[0] in want:
                        h = k32.OpenProcess(0x1000, False, int(ent.th32ProcessID))
                        if h:
                            try:
                                buf = ctypes.create_unicode_buffer(1024)
                                sz = wintypes.DWORD(len(buf))
                                if k32.QueryFullProcessImageNameW(
                                        h, 0, buf, ctypes.byref(sz)) and buf.value:
                                    d = os.path.dirname(buf.value)
                                    # bin/zhcn_hd → bin → 客户端根，逐级上溯，命中即可
                                    for _ in range(6):
                                        add(d)
                                        d = os.path.dirname(d)
                                        if not d or d.rstrip("\\/") == os.path.dirname(d):
                                            break
                            finally:
                                k32.CloseHandle(h)
                    ok = k32.Process32NextW(snap, ctypes.byref(ent))
            finally:
                k32.CloseHandle(snap)
    except Exception:
        pass

    # ② 卸载注册表
    try:
        import winreg
        import re as _re
        pat = _re.compile(r"剑网\s*3|剑网三|剑侠情缘|JX3", _re.I)
        hives = (
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER,
             r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        )
        for hive, sub in hives:
            try:
                with winreg.OpenKey(hive, sub) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sk:
                                dn = ""
                                try:
                                    dn = winreg.QueryValueEx(sk, "DisplayName")[0]
                                except OSError:
                                    continue
                                if not pat.search(str(dn)):
                                    continue
                                for field in ("InstallLocation", "DisplayIcon"):
                                    try:
                                        v = str(winreg.QueryValueEx(sk, field)[0])
                                    except OSError:
                                        continue
                                    raw = v.strip().strip('"').split(",")[0].strip('"')
                                    d = raw if os.path.isdir(raw) else os.path.dirname(raw)
                                    for _ in range(5):
                                        add(d)
                                        d = os.path.dirname(d)
                                        if not d or d.rstrip("\\/") == os.path.dirname(d):
                                            break
                        except OSError:
                            continue
            except OSError:
                continue
    except Exception:
        pass
    return out


def find_equip_db(override=""):
    """自动找 equip_stat.v4.db；override 为设置里手动指定的客户端根目录。

    没有 override 时不再瞎猜写死的盘符，而是问 live_client_roots()
    （运行中的游戏进程 / 注册表），找不到就返回空，让上层提示去定位。
    服别按 override / hint 自身路径推断，并补相反服别兜底（2026-12-14 本地修复）。
    """
    cands = []
    if override:
        cands.append(os.path.join(override, data_rel(override)))
        cands.append(override if override.lower().endswith(".db") else "")
    for hint in _GAME_HINTS:
        cands.append(os.path.join(hint, data_rel(hint)))
    if not cands:
        # 无任何线索时才去问「真定位」，避免每次调用都枚举进程
        for root in live_client_roots():
            cands.append(os.path.join(root, data_rel(root)))
    alt = "@zhcn_exp" if server_tag(override) == "@zhcn_hd" else "@zhcn_hd"
    if override:
        cands.append(os.path.join(override, data_rel(alt, "equip_stat.v4.db")))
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
    """魔盒装备详情的本地缓存（用户数据目录，可写）。"""
    root = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(root, "JX3KeyMover", "jcl_online_cache.json")


_CACHE_EPOCH = 2      # 见 _load_online_cache()：版本不符即整份丢弃


def _load_online_cache():
    try:
        with open(_online_cache_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    # 2026-12-09：缓存改版。老版本写进去的条目可能自带「分类写错」的脏数据
    # （11-29 那次污染：同一 ID 被塞进错分类，显示成别的装备）。版本不符整份
    # 丢弃，下次用时重新从魔盒拉，避免脏数据跨版本传染。
    if not isinstance(data, dict) or int(data.get("_v") or 0) != _CACHE_EPOCH:
        return {}
    data.pop("_v", None)
    return data


def _save_online_cache(cache):
    path = _online_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        out = dict(cache)
        out["_v"] = _CACHE_EPOCH
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        pass


def _enchant_seed_path():
    """附魔名表（内置，只有 ID→名字/文案，与角色、赛季无关）。"""
    return os.path.join(data_dir(), "enchant_details.json")


def load_resources():
    """装备详情 = 用户目录的在线缓存；附魔名表 = 内置 enchant_details.json。

    2026-12-09（用户要求）：**删掉内置装备库，装备一律走魔盒**。
      旧版把作者本机的 642 条详情当「内置权威」，别人的角色记录里 ID 不在表里
      → 大片「详情缺失」；更糟的是当年建库把分类混了，同一 ID 在错分类命中就
      显示成另一件装备，看着就是「识别本地全是错的」。
    现在这里没有任何内置装备数据，只有：
      ① 在线缓存（jcl_online_cache.json）——同一件装备只联网一次；
      ② 附魔名表（附魔没有公开接口，只能静态；它只是 ID→中文名，不存在串号）。
    缓存照样做严格校验：ID 必须等于 key、必须有名字和属性，防止旧版写坏的
    条目继续传染。
    """
    global _RES
    if _RES is None:
        _RES = {"armor": {}, "weapon": {}, "trinket": {}, "enchant": {}}
        try:
            with open(_enchant_seed_path(), encoding="utf-8") as f:
                seed = json.load(f)
            ench = seed.get("enchant") if isinstance(seed, dict) else None
            if isinstance(ench, dict):
                _RES["enchant"] = ench
        except (OSError, ValueError):
            pass
        cache = _load_online_cache()
        for kind in _EQUIP_SUBS:
            bucket = _RES.setdefault(kind, {})
            for key, eq in (cache.get(kind) or {}).items():
                if not isinstance(eq, dict):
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


def is_special_equip(eq):
    """魔盒配装器的「稀」角标规则：精简 或 带套装/技能触发效果。

    来自魔盒前端 c226/c5902：`is_special = BelongSchool === "精简" || hasEffect(e)`，
    hasEffect = SkillID 非 0 / _AttrType 含 atSetEquipmentRecipe / atSkillEventHandler。
    只看详情字典，不联网、不猜装备名。
    """
    if not isinstance(eq, dict):
        return False
    if str(eq.get("BelongSchool") or "") == "精简":
        return True
    try:
        if int(eq.get("SkillID") or 0):
            return True
    except (TypeError, ValueError):
        pass
    attrs = eq.get("_AttrType") or []
    if isinstance(attrs, str):
        attrs = [attrs]
    for a in attrs:
        if "atSetEquipmentRecipe" in str(a) or "atSkillEventHandler" in str(a):
            return True
    return False


# ── 魔盒配装器装分/加成公式（国服 std）────────────────────────────────
# 来源：魔盒配装器前端 chunk 8581.js 模块 32878（Ce），2026-12-11 逐项核对。
# 用途：在线装备详情没有游戏 desc 原文，用魔盒基础词条 + 配装器公式算出
#       「属性(+精炼加成)」「品质等级(+加成)」「装备分数(+加成)」，
#       和本机 tooltip 同款。用户明确要求公式按配装器来，不自己编。
_PZ_QUALITY_R = {1: 0.8, 2: 1.4, 3: 1.6, 4: 1.8, 5: 2.0}   # R(品质)
_PZ_POS_S = {0: 1.2, 1: 0.6, 2: 1.0, 3: 0.9, 4: 0.5,
             5: 0.5, 6: 0.7, 7: 0.5, 8: 1.0, 9: 0.7, 10: 0.7}  # S(部位)
_PZ_STONE_TAB = [0, .009, .0234, .0432, .0684, .10971, .15831,
                 .2142, .27738, .34785, .42561]


def pz_refine_factor(strength):
    """精炼加成系数 = 精炼×(0.7+0.3×精炼)/200（配装器 gQ/Md 共用）。"""
    try:
        st = int(strength or 0)
    except (TypeError, ValueError):
        return 0.0
    return st * (0.7 + 0.3 * st) / 200.0 if st > 0 else 0.0


def pz_attr_bonus(base, strength):
    """属性词条精炼加成 = round(基础值 × 精炼系数)。实测体质/会心/加速吻合。"""
    try:
        return round(float(base) * pz_refine_factor(strength))
    except (TypeError, ValueError):
        return 0


def pz_base_score(level, quality, pos):
    """基础装分 Jm = round(装等 × R(品质) × S(部位))。"""
    try:
        lv = float(level or 0)
    except (TypeError, ValueError):
        return 0
    r = _PZ_QUALITY_R.get(int(quality or 0), 0)
    s = _PZ_POS_S.get(int(pos or 0), 0.7)
    return round(lv * r * s)


def pz_score_bonus(base_score, strength):
    """精炼装分加成 gQ = round(基础装分 × 精炼系数)。"""
    try:
        return round(float(base_score) * pz_refine_factor(strength))
    except (TypeError, ValueError):
        return 0


def pz_stone_score(stone_level):
    """镶嵌五行石单颗装分 Cz（配装器，国服 std）。"""
    try:
        t = int(stone_level or 0)
    except (TypeError, ValueError):
        return 0
    if t <= 0:
        return 0
    if t > 6:
        v = 1.3 * (0.65 * t - 3.2) * 8.8 * 32 * 1355 / 27800
    else:
        v = 1.3 * t * 0.15 * 8.8 * 32 * 1355 / 27800
    return v


def pz_color_stone_score(stone_level):
    """五彩石装分 MQ（配装器，国服 std）。"""
    try:
        t = int(stone_level or 0)
    except (TypeError, ValueError):
        return 0
    return t * 8.8 * 10 * 3.5 * (35.0 / 138)


def find_equip(tab, res=None, kind=None):
    """按装备 ID 查详情（只查在线缓存，没有内置库了）。

    kind 给定时只查该分类：同一 ID 在 armor/weapon/trinket 是三套独立 ID
    空间（实测 11189 = 剑试天下·紫极衣 / 太平琴 / 静嘉戒），不给分类就会串号。
    """
    res = res or load_resources()
    kinds = (kind,) if kind in _EQUIP_SUBS else ("weapon", "armor", "trinket")
    for k in kinds:
        hit = res.get(k, {}).get(str(tab))
        if hit:
            return hit
    return None


# ── 套装定义：按套装名前缀从魔盒搜整套，配成游戏同款的「部位→两档品级名」 ──
# 游戏本机 tooltip 的套装段是客户端内置数据（元元·酣暮(4/5) + 5 行成对）
# API / 魔盒单件接口都不直接给；魔盒装备搜索 ?name=<套装前缀> 能一次拿回
# 同一 setId 的同档 5 件（带 Name/SetID/Level/ID），按部位配对即得完整清单。
_BOX_SET_SEARCH = "https://node.jx3box.com/equip/armor?name=%s"
# 套装 5 个部位；游戏详情的显示顺序就是冠→衣→腰带→护腕→鞋。
_SET_SLOTS = ("冠", "衣", "腰带", "护腕", "鞋")
_SET_SLOT_ALIAS = {
    "头盔": "冠", "帽子": "冠", "头": "冠", "冠": "冠", "帽": "冠",
    "上衣": "衣", "衣服": "衣", "衣": "衣",
    "腰带": "腰带", "腰": "腰带",
    "护腕": "护腕", "护手": "护腕", "手腕": "护腕", "袖": "护腕",
    "鞋": "鞋", "鞋子": "鞋", "靴": "鞋", "靴子": "鞋",
    # 首饰套（PVP 威望/竞技）：链/佩/指环，与防具套分开计数。
    "项链": "链", "链": "链",
    "腰坠": "佩", "佩": "佩", "坠": "佩",
    "指环": "指环", "戒指": "指环",
}
_SETDEF_CACHE = "jcl_setdef_cache.json"   # 存用户目录，跨进程复用
# 魔盒套装接口：按 setId 直接拿整套部位清单。防具套 5 部位、首饰套
#（如妄戏浮屠·问岁 7153）只有链/佩/指环 3 部位，按 AucSubType 去重。
_SET_BY_ID = "https://node.jx3box.com/equip/set/%d"


def _setdef_cache_path():
    root = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(root, "JX3KeyMover", _SETDEF_CACHE)


def _slot_of_name(name):
    """'元元·酣暮护腕' → '护腕'。取名字末尾能匹配上的部位词。

    2026-12-12：遍历别名表全量 key（按长度倒序，避免「腰」抢在「腰带」前）。
    魔盒对部分套装用「护手 / 靴」而不是「护腕 / 鞋」（如九幽阎罗·无天），
    旧版只认四个字面词 → 只配出 3 个部位，套装段就少显示未穿的两行。
    """
    n = str(name or "").strip()
    for raw in sorted(_SET_SLOT_ALIAS, key=len, reverse=True):
        if n.endswith(raw):
            return _SET_SLOT_ALIAS[raw]
    return ""


def fetch_set_def_by_id(set_id, timeout=6):
    """按 setId 从魔盒套装接口取完整部位清单（防具套 5 部位、首饰套 3 部位）。

    优先走这个接口：它直接给出同 setId 的所有装备，不受「冠/衣/腰带/护腕/鞋」
    5 部位白名单限制，首饰套（链/佩/指环）也能配齐。list 里同一 AucSubType
    是同一部位的不同品级/属性档，按品级分 low/high。
    返回与 fetch_set_def 相同的 {"slots":[...], "setid", "name", "tier"}；
    失败返回 None。
    """
    global _ONLINE_DISABLED
    if _ONLINE_DISABLED:
        return None
    set_id = _int_safe(set_id)
    if set_id <= 0:
        return None
    # 磁盘缓存：套装定义几乎不变，命中就不联网。
    try:
        with open(_setdef_cache_path(), encoding="utf-8") as f:
            _cached = json.load(f)
        if isinstance(_cached, dict) and isinstance(_cached.get(str(set_id)), dict):
            return _cached[str(set_id)]
    except (OSError, ValueError):
        pass
    req = urllib.request.Request(_SET_BY_ID % set_id,
                                 headers={"User-Agent": _BOX_UA})
    try:
        with _direct_opener().open(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError:
        return None
    except Exception:
        _ONLINE_DISABLED = True
        return None
    rows = data.get("list") or []
    info = data.get("info") or {}
    by_slot = {}          # 归一部位 -> {level: name}
    for it in rows:
        if not isinstance(it, dict):
            continue
        nm = str(it.get("Name") or "").strip()
        sl = _slot_of_name(nm)
        if not nm or not sl:
            continue
        lv = _int_safe(it.get("Level"))
        by_slot.setdefault(sl, {})[lv] = nm
    if not by_slot:
        return None
    slots = []
    tier = 0
    for sl in _SET_SLOTS + ("链", "佩", "指环"):
        d = by_slot.get(sl) or {}
        if not d:
            continue
        lv_sorted = sorted(d)
        low = d[lv_sorted[0]]
        high = d[lv_sorted[-1]] if len(lv_sorted) > 1 and d[lv_sorted[-1]] != low else ""
        slots.append({"slot": sl, "low": low, "high": high,
                      "tier": max(lv_sorted)})
        tier = max(tier, max(lv_sorted))
    if not slots:
        return None
    out = {"slots": slots, "setid": set_id,
           "name": str(info.get("Name") or "").strip(), "tier": tier}
    try:
        with open(_setdef_cache_path(), encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    cache[str(set_id)] = out
    try:
        os.makedirs(os.path.dirname(_setdef_cache_path()), exist_ok=True)
        with open(_setdef_cache_path(), "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except OSError:
        pass
    return out


def fetch_set_def(names, set_id, timeout=6):
    """按同套装备名 + setId 取整套 5 部位定义，配成 {slot:{low,high,tier}}。

    names 是当前身上同 setId 的所有装备名（如「元元·穿暮衣」「苍黎·缄影护腕」）。
    同 setId 有相邻两个品级档，档名不同（元元·穿暮 1280 / 苍黎·缄影 1110），
    但部位后缀一致。做法：从每个名字去掉部位后缀得到「档前缀」，逐个档前缀搜
    魔盒拿回该档 5 件，两档按部位合并成 low/high。
    返回 {"slots": [{"slot", "low", "high", "tier"}...], "setid", "name"}；
    失败/离线返回 None（渲染降级只列已穿件）。
    """
    global _ONLINE_DISABLED
    if _ONLINE_DISABLED:
        return None
    set_id = _int_safe(set_id)
    if set_id <= 0:
        return None
    # 12-13：优先走 setId 直查接口。防具套 5 部位、首饰套 3 部位都能配齐，
    # 不再受「冠/衣/腰带/护腕/鞋」白名单限制（首饰套截图只显示已穿 1 件
    # 就是因为这里返回 None，渲染降级成只列已穿件）。
    by_id = fetch_set_def_by_id(set_id, timeout=timeout)
    if by_id and by_id.get("slots"):
        return by_id
    if isinstance(names, str):
        names = [names]
    names = [str(x).strip() for x in (names or []) if str(x).strip()]
    if not names:
        return None

    # 磁盘缓存（整套定义几乎不变；换赛季 setId 也变，不会陈旧串档）
    try:
        with open(_setdef_cache_path(), encoding="utf-8") as f:
            cache = json.load(f)
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    if str(set_id) in cache:
        cached = cache[str(set_id)]
        # 2026-12-12：旧缓存可能只存了 3 个部位（当时「护手/靴」没被识别）。
        # 少于 5 个部位视为不完整，丢弃重抓，别让残缺定义一直显示少行。
        if isinstance(cached, dict) and len(cached.get("slots") or []) >= len(_SET_SLOTS):
            return cached

    def _prefix(nm):
        sl = _slot_of_name(nm)
        return nm[: -len(sl)] if sl else nm

    prefixes = []
    for nm in names:
        p = _prefix(nm)
        if p and p != nm and p not in prefixes:
            prefixes.append(p)
    if not prefixes:
        return None
    first_pre = prefixes[0]

    op = _direct_opener()
    items = []           # [(name, level, id)]
    seen_pre = set()

    def _search(pre):
        if not pre or pre in seen_pre:
            return
        seen_pre.add(pre)
        url = _BOX_SET_SEARCH % urllib.parse.quote(pre)
        req = urllib.request.Request(url, headers={"User-Agent": _BOX_UA})
        try:
            with op.open(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError:
            return
        except Exception:
            _ONLINE_DISABLED = True
            return
        for it in (data.get("list") or []):
            if _int_safe(it.get("SetID")) != set_id:
                continue
            nm = str(it.get("Name") or "").strip()
            if nm and _slot_of_name(nm):
                items.append((nm, _int_safe(it.get("Level")), _int_safe(it.get("ID"))))

    for pre in prefixes:
        _search(pre)
    if not items:
        return None

    # 按部位合并。每个部位可能有两档（低品级/高品级），level 高的作 high。
    by_slot = {}
    for nm, lv, iid in items:
        sl = _slot_of_name(nm)
        by_slot.setdefault(sl, {})[lv] = nm
    slots = []
    tier = 0
    high_name = ""       # 标题用最高品级那档的前缀（游戏显示高档套名）
    high_lv = -1
    for sl in _SET_SLOTS:
        d = by_slot.get(sl) or {}
        if not d:
            # 魔盒这套确实缺该部位：也占一行（名字按「套装前缀 + 部位词」补），
            # 这样游戏同款的 5 行永远齐全，没穿的那行渲染成灰色。
            guess = "%s%s" % (first_pre, sl)
            slots.append({"slot": sl, "low": guess, "high": "", "tier": 0})
            continue
        lv_sorted = sorted(d)
        low = d[lv_sorted[0]]
        high = d[lv_sorted[-1]] if len(lv_sorted) > 1 else ""
        slots.append({"slot": sl, "low": low, "high": high,
                      "tier": max(lv_sorted)})
        tier = max(tier, max(lv_sorted))
        if lv_sorted[-1] > high_lv:
            high_lv = lv_sorted[-1]
            high_name = _prefix(high or low)
    if not slots:
        return None
    out = {"slots": slots, "setid": set_id,
           "name": high_name or first_pre, "tier": tier}
    try:
        os.makedirs(os.path.dirname(_setdef_cache_path()), exist_ok=True)
        cache[str(set_id)] = out
        with open(_setdef_cache_path(), "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except OSError:
        pass
    return out


def _int_safe(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


_ONLINE_DISABLED = False  # 网络不可达时本次进程停止重试，避免离线用户每次卡 30s
_CACHE_LOCK = threading.Lock()   # 并发补详情时保护缓存文件的读-改-写


def fetch_equip_online(tabindex, subtype=None, force=False, expect_name=None):
    """按 tabindex 从魔盒官方接口取装备详情（这是唯一的装备数据源）。

    force=True：跳过磁盘缓存强制联网（用户 2026-12-11 要求在线详情全走魔盒
    实时数据；旧缓存 jcl_online_cache.json 有串号条目，不能当权威）。

    expect_name：期望的装备名。魔盒三个分类(armor/weapon/trinket)各自独立编号，
    同一个 id 在三类下是三件不同装备（例 45314：armor=寻踪觅宝·宿世带、
    weapon=银羽雪辉、trinket=天风霄汉·断水坠），只判断 ID==tabindex 会串号。
    传入 API 的 itemName 后，必须 Name 也一致才收，确保取到正确分类那件。

    魔盒 node.jx3box.com/equip/{armor|weapon|trinket}?id=<id> 返回的对象带
    _Magic/_IconID/_SetData 等全套字段，直接喂 JCL。拉到后写用户目录缓存并
    合并进当前进程资源，之后同一件装备不再联网。失败返回 None。

    不指定 subtype 时依次探测 armor/weapon/trinket（tabindex 与魔盒 ID 同一套，
    但三个分类各自独立编号，所以能从 tabtype 拿到分类时务必传进来）。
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
    # 在线缓存里已有就不联网（指定分类时只认该分类，避免撞号）
    # force=True 时完全绕过旧缓存——用户要求在线详情一律实时查魔盒，
    # 旧缓存串号（同 ID 命中另一件装备）会直接污染详情。
    if not force:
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
        op = _direct_opener()
        try:
            with op.open(req, timeout=6) as r:
                data = json.loads(r.read().decode("utf-8"))
            lst = data.get("list") or []
            if lst and int(lst[0].get("ID") or 0) == tabindex:
                cand = lst[0]
                # 三类撞号：必须装备名也吻合才收（expect_name 来自 API 快照）。
                if expect_name and str(cand.get("Name") or "").strip() != str(expect_name).strip():
                    continue
                eq, found_sub = cand, sub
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
    with _CACHE_LOCK:
        cache = _load_online_cache()
        cache.setdefault(found_sub, {})[str(tabindex)] = eq
        _save_online_cache(cache)
    # 合并进当前进程资源，立即生效
    res = load_resources()
    res.setdefault(found_sub, {})[str(tabindex)] = eq
    return eq


def prefetch_equips(pairs, workers=6):
    """并发预热一批装备详情，供 read_suit 在后台线程里一次拉完。

    pairs = [(tabindex, subtype), ...]。已经在缓存里的直接跳过，只对缺的联网；
    并发是为了让 12~13 件装备从「串行 4~5 秒」变成「1 秒左右」。
    返回本次实际联网的件数。
    """
    res = load_resources()
    todo, seen = [], set()
    for tab, sub in pairs or []:
        try:
            tab = int(tab or 0)
        except (TypeError, ValueError):
            continue
        if tab <= 0:
            continue
        sub = sub if sub in _EQUIP_SUBS else None
        key = (tab, sub)
        if key in seen:
            continue
        seen.add(key)
        if find_equip(tab, res, kind=sub):
            continue
        todo.append((tab, sub))
    if not todo:
        return 0
    from concurrent.futures import ThreadPoolExecutor
    try:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(todo)))) as ex:
            list(ex.map(lambda p: fetch_equip_online(p[0], subtype=p[1]), todo))
    except Exception:
        return 0
    return len(todo)


# ── 角色 / 装备读取 ────────────────────────────────
def list_roles(db_path=""):
    """返回 [{ownerkey,name,server,force,force_cn,role,role_cn,level,score,suit,time}, ...]"""
    db_path = db_path or find_equip_db()
    if not db_path:
        return []
    tmp = _copy_db(db_path, "roles")
    try:
        with closing(sqlite3.connect(tmp)) as con:
            con.row_factory = sqlite3.Row
            # 2026-12-10：一次性取每个角色的主武器 desc，反推真实心法。
            # 库不存「当前心法」字段，靠武器 desc 的「推荐心法」反推（单门派唯一心法才认）。
            # 心法是角色属性、不随套装变：优先当前套装，反推不出再用全部套装兜底。
            weapon_desc = {}          # (ownerkey, suit) -> [desc,...]  当前套装优先
            weapon_desc_all = {}      # ownerkey -> [desc,...]          全部套装兜底
            try:
                for wk, ws, wd in con.execute(
                        "SELECT ownerkey,suitindex,desc FROM EquipItems "
                        "WHERE tabtype=6 AND tabindex>1000 ORDER BY tabindex DESC"):
                    weapon_desc.setdefault((wk, int(ws or 1)), []).append(wd)
                    weapon_desc_all.setdefault(wk, []).append(wd)
            except sqlite3.Error:
                pass
            out = []
            for r in con.execute(
                    "SELECT ownerkey,ownername,servername,ownerforce,ownerrole,"
                    "ownerlevel,ownerscore,ownersuitindex,time FROM OwnerInfo"):
                force_raw = int(r["ownerforce"] or 0)
                force = force_norm(force_raw)
                role = int(r["ownerrole"] or 0)
                suit = int(r["ownersuitindex"] or 1)
                mount = mount_from_descs(weapon_desc.get((r["ownerkey"], suit), []), force)
                if not mount:
                    mount = mount_from_descs(weapon_desc_all.get(r["ownerkey"], []), force)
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
                    "suit": suit,
                    "time": int(r["time"] or 0),
                    "mount": mount,             # 0 = 反推不出，UI 回退门派默认心法
                })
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
        with closing(sqlite3.connect(tmp)) as con:
            out = {}
            for key, suit, n in con.execute(
                    "SELECT ownerkey,suitindex,count(*) FROM EquipItems "
                    "WHERE tabindex>0 AND boxindex BETWEEN 0 AND 12 GROUP BY ownerkey,suitindex"):
                out[(key, int(suit))] = int(n)
            return out
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def suit_detail_count(ownerkey, suit, db_path="", res=None):
    """该套装实际有几件装备（用于挑默认角色，不再看「详情是否命中」）。

    2026-12-09：内置装备库删掉后，「详情命中数」在离线首次必然偏低，用它挑
    角色会把所有人过滤成不合格。这里改成纯看茗伊记录里的装备件数。
    """
    db_path = db_path or find_equip_db()
    if not db_path:
        return 0
    tmp = _copy_db(db_path, "dcount")
    try:
        with closing(sqlite3.connect(tmp)) as con:
            n = con.execute(
                "SELECT count(*) FROM EquipItems WHERE ownerkey=? AND suitindex=? "
                "AND boxindex BETWEEN 0 AND 12 AND tabindex>0",
                (ownerkey, suit)).fetchone()[0]
            return int(n or 0)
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
        with closing(sqlite3.connect(tmp)) as con:
            rows = [r[0] for r in con.execute(
                "SELECT DISTINCT suitindex FROM EquipItems WHERE ownerkey=? ORDER BY suitindex",
                (ownerkey,))]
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


def _icon_from_desc(desc, attr):
    """从 desc 里找「这条属性」所在行前面的 fromiconid 帧号，作为物品图标。

    附魔表（尤其五彩石）大多只有属性文案、没有 IconID；但游戏 tooltip 原文
    在每个属性行前都写了它自己的图标帧号（如五彩石 2341.png、附魔 28030.png，
    本地 icons 目录都有）。这样列表不用再统一画成"小/大附魔"的类别图标。
    """
    if not desc or not attr:
        return 0
    # 用完整的第一段属性文案（含数值）匹配：只取前几个字会误命中熔嵌孔行
    # （「熔嵌孔：阴性内功会心等级提高282」也含「阴性内功会心等级」）。
    key = re.split(r"[，,]", attr)[0].strip()
    if not key:
        return 0
    last = 0
    for m in re.finditer(r'<image>[^<]*?path="fromiconid"[^<]*?frame=(\d+)</image>'
                         r'|<[Tt]ext>text="((?:[^"\\]|\\.)*)"', desc, re.S):
        if m.group(1):
            last = int(m.group(1))
        else:
            t = (m.group(2) or "").replace("\\", "")
            if key in t:
                return last
    return 0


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
        with closing(sqlite3.connect(tmp)) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT boxindex,tabindex,tabtype,itemid,strength,diamond_enchant,"
                "fea_enchant,permanent_enchant,temporary_enchant,desc "
                "FROM EquipItems WHERE ownerkey=? AND suitindex=? ORDER BY boxindex",
                (ownerkey, suit)).fetchall()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass

    snap, show = {}, []
    # 2026-12-09：没有内置装备库了，先把这一身缺的详情并发拉一遍（每件只联网
    # 一次、拉到就进缓存），再逐件组装。串行做的话 13 件要 4~5 秒，用户会以为
    # 程序卡死；并发后通常 1 秒内完成，第二次起全命中缓存、不发请求。
    try:
        prefetch_equips([
            (int(r["tabindex"] or 0), _sub_of_tabtype(r["tabtype"]))
            for r in rows if r["desc"] and int(r["tabindex"] or 0) > 0])
    except Exception:
        pass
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
        # 12-09：按魔盒口径拆三类，不能再混：
        #   permanent_enchant = 小附魔（部位附魔，写明属性）
        #   fea_enchant      = 五彩石（只有武器/暗器有，魔盒字段是 stone）
        #   temporary_enchant= 大附魔（限时大附魔/血石）
        # 之前 fea_enchant 被并进 small，导致五彩石在列表里顶着"小"标签、
        # 详情里被当附魔染紫、导出写成 enhance（魔盒读不出）。
        small = [x for x in (_enchant_brief(r["permanent_enchant"], res),) if x]
        big = [x for x in (_enchant_brief(r["temporary_enchant"], res),) if x]
        stone_item = [x for x in (_enchant_brief(r["fea_enchant"], res),) if x]
        # 五彩石/附魔的图标一律以 desc 属性行前的 fromiconid 帧号为准——
        # 那是游戏 tooltip 真正画的那枚。附魔表里的 IconID 有时是另一张图
        # （同一颗五彩石在列表 2350、详情 2320，两处不一致），所以覆盖而不是补充。
        for _lst in (small, big, stone_item):
            for _x in _lst:
                _ic = _icon_from_desc(r["desc"], _x.get("attr") or "")
                if _ic and icon_path(_ic):
                    _x["icon"] = _ic
        parsed = parse_desc(r["desc"])
        show.append({
            "pos": POS[bi], "pos_cn": POS_CN.get(bi, ""), "boxindex": bi,
            "name": eq.get("Name", ""), "tabindex": tab,
            "quality": int(eq.get("Quality") or 0),
            "icon_id": icon_id,
            # 魔盒「稀」角标：精简 / 套装效果 / 技能触发，规则见 is_special_equip
            "special": is_special_equip(eq),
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
            "stone_ench": [{"name": x["name"], "icon": x["icon"], "attr": x.get("attr", ""),
                            "is_stone_item": x.get("is_stone_item", True)}
                           for x in stone_item],
            "enchants": [{"name": x["name"], "icon": x["icon"], "stone": x["stone"],
                          "attr": x.get("attr", "")}
                         for x in (small + big + stone_item)],
        })
    show.sort(key=lambda x: x["boxindex"])
    return snap, show


# ── JCL 属性计算 ──────────────────────────────────
# 面板固定 11 行（UI 按这个顺序预建控件）。前两行与第六行是「随职业变」的：
#   前两行  外功/内功 DPS → 面板攻击 / 基础攻击；治疗心法 → 治疗量 / 基础治疗量
#   第六行  主属性只显示本职业那一项（力道/身法/元气/根骨）
# 这里只留作行模板与清空时复位标签，真正取值由 format_attrs() 动态拼。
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

# 四主属性：装备只会堆本职业那一项，其余三项是 17/18 的固定底噪。
MAIN_ATTRS = (("力道", "Strength"), ("身法", "Agility"),
              ("元气", "Spunk"), ("根骨", "Spirit"))
# 伤害/会心/破防的分系前缀：外功 Physics，内功分混元/阴/阳/毒。
INNER_SERIES = ("Neutral", "Lunar", "Solar", "Poison")


def attr_profile(raw):
    """由 JCL 算出的属性值反推本职业特征，不依赖门派/心法表。

    返回 {main 主属性名, main_key, series 伤害系前缀, heal 是否治疗}。
    依据（2026-12-09 本机 22 角色实测）：
      · 主属性：四值里只有本职业那项远高于 17/18 底噪（丐帮 2448 / 苍云身法 359）。
      · 伤害系：外功 Physics 有值、内功四系全 3；内功职业主修那系攻击高于其余。
      · 治疗：治疗心法 TherapyPower 远大于各系攻击（云裳 9378 vs 1080）；
        DPS 心法该字段恒为 0。
    """
    raw = raw or {}

    def f(k):
        try:
            return float(raw.get(k) or 0)
        except (TypeError, ValueError):
            return 0.0

    main_name, main_key, main_val = "力道", "Strength", 0.0
    for name, key in MAIN_ATTRS:
        v = f(key)
        if v > main_val:
            main_name, main_key, main_val = name, key, v
    if main_val <= 60:            # 空配装/低等级：四值都是底噪，按力道兜底
        main_name, main_key = "力道", "Strength"

    series, best_atk = "Physics", f("PhysicsAttackPower")
    for s in INNER_SERIES:
        v = f(s + "AttackPower")
        if v > best_atk:
            series, best_atk = s, v

    therapy = f("TherapyPower")
    heal = therapy > 0 and therapy >= best_atk
    if heal and series == "Physics":   # 治疗心法一定是内功
        series = "Neutral"
    return {"main": main_name, "main_key": main_key,
            "series": series, "heal": heal}


def _fmt_val(v):
    if isinstance(v, float):
        return int(round(v))
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


# 心法 ID → 显示类型（照魔盒配装器：疗伤/防御心法用专用属性行）。
# 来源：魔盒前端 137.js 的 c(mount, kind) 分类表；tank=防御、heal=疗伤、其余 dps。
TANK_MOUNTS = frozenset((10002, 10062, 10243, 10389))   # 洗髓经/铁牢律/明尊琉璃体/铁骨衣
HEAL_MOUNTS = frozenset((10028, 10080, 10176, 10448, 10626))  # 离经/云裳/补天/相知/灵素


def mount_kind(mount):
    """心法 ID → 'tank' / 'heal' / 'dps'。"""
    m = int(mount or 0)
    if m in TANK_MOUNTS:
        return "tank"
    if m in HEAL_MOUNTS:
        return "heal"
    return "dps"


# 魔盒配装器三套属性显示行（2026-12-10 照 137.js 逐项核对；用户要求全部移除"破招"）。
# 每项 (显示名, 主字段key, 百分比key或None, 格式)；主字段可为函数 pf→key：
#   s('AttackPower') 按职业伤害系取前缀；'main' 主属性；'fixed100' 命中恒 100%。
# 内防按职业伤害系取对应系 ShieldPercent（与魔盒 magicShield 同源）。
def _skey(pf, suffix):
    return pf["series"] + suffix


def _magic_shield_key(pf):
    return pf["series"] + "ShieldPercent" if pf["series"] != "Physics" else "NeutralShieldPercent"


# 每套行的工厂：给 pf 返回 [(label, k1, k2, kind), ...]
def _rows_dps(pf):
    s = pf["series"]
    return [
        ("面板攻击", s + "AttackPower", None, "int"),
        ("基础攻击", s + "AttackPowerBase", None, "int"),
        ("会心", s + "CriticalStrike", s + "CriticalStrikeRate", "both"),
        ("会心效果", s + "CriticalDamagePower", s + "CriticalDamagePowerPercent", "both2"),
        ("加速", "Haste", "HastePercent", "both"),
        (pf["main"], pf["main_key"], None, "int"),
        ("破防", s + "Overcome", s + "OvercomePercent", "both"),
        ("无双", "Strain", "StrainPercent", "both"),
        ("命中", "fixed100", None, "fixed"),
        ("最大气血值", "MaxHealth", None, "int"),
        ("御劲", "Toughness", "ToughnessDefCriticalPercent", "both"),
        ("化劲", "DecriticalDamage", "DecriticalDamagePercent", "both"),
    ]


def _rows_heal(pf):
    s = pf["series"]
    return [
        ("面板治疗量", "TherapyPower", None, "int"),
        ("基础治疗量", "TherapyPowerBase", None, "int"),
        ("会心", s + "CriticalStrike", s + "CriticalStrikeRate", "both"),
        ("会心效果", s + "CriticalDamagePower", s + "CriticalDamagePowerPercent", "both2"),
        ("加速", "Haste", "HastePercent", "both"),
        (pf["main"], pf["main_key"], None, "int"),
        ("外防", "PhysicsShield", "PhysicsShieldPercent", "both"),
        ("内防", _magic_shield_key(pf), None, "pct"),
        ("最大气血值", "MaxHealth", None, "int"),
        ("御劲", "Toughness", "ToughnessDefCriticalPercent", "both"),
        ("化劲", "DecriticalDamage", "DecriticalDamagePercent", "both"),
    ]


def _rows_tank(pf):
    return [
        ("体质", "Vitality", None, "int"),
        ("最大气血值", "MaxHealth", None, "int"),
        ("外防", "PhysicsShield", "PhysicsShieldPercent", "both"),
        ("内防", _magic_shield_key(pf), None, "pct"),
        ("御劲", "Toughness", "ToughnessDefCriticalPercent", "both"),
        ("化劲", "DecriticalDamage", "DecriticalDamagePercent", "both"),
        ("命中", "fixed100", None, "fixed"),
        ("无双", "Strain", "StrainPercent", "both"),
        ("闪避", "Dodge", "DodgePercent", "both"),
        ("招架", "Parry", "ParryPercent", "both"),
        ("拆招", "ParryValue", None, "int"),
        ("加速", "Haste", "HastePercent", "both"),
    ]


_ROW_FACTORY = {"dps": _rows_dps, "heal": _rows_heal, "tank": _rows_tank}


def format_attrs(raw, profile=None, mount=0):
    """JCL 原始属性字典 → [(显示名, 显示值文本), ...]。

    按心法类型套魔盒三套属性行（已移除破招）；行名/顺序与魔盒一致。
    mount 省略时按属性值反推 heal（兼容旧调用）。
    """
    raw = raw or {}
    pf = profile or attr_profile(raw)
    if mount:
        kind = mount_kind(mount)
    else:
        kind = "heal" if pf["heal"] else "dps"
    rows = _ROW_FACTORY[kind](pf)
    out = []
    for label, k1, k2, fmt in rows:
        if fmt == "fixed":
            val = "100%"
        else:
            v1 = raw.get(k1, 0) or 0
            if fmt == "int":
                val = "%d" % round(_fmt_val(v1))
            elif fmt == "pct":
                val = "%.2f%%" % ((v1 or 0) * 100)
            elif fmt in ("both", "both2"):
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
    raw = raw or {}
    pf = attr_profile(raw)
    s = pf["series"]

    def num(k):
        return "%d" % round(_fmt_val(raw.get(k, 0) or 0))

    def pct(k, scale=100.0):
        v = (raw.get(k, 0) or 0) * scale
        if abs(v - round(v)) < 1e-6:
            return "%d%%" % round(v)
        return "%.2f%%" % v

    return [
        (pf["main"], num(pf["main_key"])),
        ("治疗量" if pf["heal"] else "攻击力",
         num("TherapyPower") if pf["heal"] else num(s + "AttackPower")),
        ("命中", "100%"),
        ("会心", pct(s + "CriticalStrikeRate")),
        ("会心效果", pct(s + "CriticalDamagePowerPercent")),
        ("加速", pct("HastePercent")),
        ("破防", pct(s + "OvercomePercent")),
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
        "formatted": format_attrs(raw, mount=mount) if not err else [],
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
        with closing(sqlite3.connect(tmp)) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT boxindex,tabtype,tabindex,strength,diamond_enchant,"
                "fea_enchant,permanent_enchant,temporary_enchant,desc "
                "FROM EquipItems WHERE ownerkey=? AND suitindex=? ORDER BY boxindex",
                (ownerkey, suit)).fetchall()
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
        # 附魔三分：permanent→enhance、temporary→enchant、fea(五彩石)→stone。
        # 12-10 修正：魔盒《导入配装》开发文档规定 enhance/enchant/stone 一律填
        # **正整数资源 ID**，不是资源对象，也不是背包物品 ID；stone 只允许主武器/
        # 藏剑重剑。昨天把 pz_core 内部快照的 stone 对象整包塞进导入 JSON，魔盒
        # 前端直接报「字段无效: PRIMARY_WEAPON.stone」。这里改回资源 ID 数字。
        # ID 来源：node.jx3box.com/resource/std/enchant（魔盒自己的附魔资源接口），
        # 和文档示例 stone:867 同源，可直接填，不做猜测映射。
        small_id = int(r["permanent_enchant"] or 0)
        stone_id = int(r["fea_enchant"] or 0)
        big_id = int(r["temporary_enchant"] or 0)
        if small_id > 0:
            item["enhance"] = small_id
        if big_id > 0:
            item["enchant"] = big_id
        if stone_id > 0 and pos in ("PRIMARY_WEAPON", "TERTIARY_WEAPON"):
            item["stone"] = stone_id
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
