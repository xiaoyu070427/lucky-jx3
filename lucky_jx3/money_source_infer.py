# -*- coding: utf-8 -*-
"""金钱来源推理（茗伊聊天库 MSG_MONEY + 上下文规则引擎，纯标准库只读）。"""
import bisect
import glob
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import quote

COPPER_PER_GOLD = 10000
GOLD_BRICK_COPPER = 10000 * COPPER_PER_GOLD
G = COPPER_PER_GOLD

C1, C2, C3, C5, C10, C15, C30 = 1 * G, 2 * G, 3 * G, 5 * G, 10 * G, 15 * G, 30 * G
C32, C50, C64, C75, C80, C100 = 32 * G, 50 * G, 64 * G, 75 * G, 80 * G, 100 * G
C105, C150, C200, C225, C250 = 105 * G, 150 * G, 200 * G, 225 * G, 250 * G
C285, C300, C1000 = 285 * G, 300 * G, 1000 * G

_MONEY_PART = re.compile(r'<text>text="(\d+)"[^>]*name="Text_(GoldB|Gold|Silver|Copper)"')
_ITEM_GAIN = re.compile(r"^你获得：\[(.+?)\](?:\s*[×xX]\s*(\d+))?")
_LEGACY_TYPE = re.compile(r"/MSG_([A-Z_]+)/")

AUCTION_KW = ("拍卖", "叫价", "成交", "工资", "分红", "拍团", "追加", "补贴", "补助")
WORK_KW = ("工资", "拍团", "追加了", "补贴", "补助", "金团", "分红", "团费")
TRADE_KW = ("交易", "出售", "邮寄", "红包", "代付")

CHAT_TYPES = {"MSG_TEAM", "MSG_WHISPER", "MSG_FRIEND", "MSG_PARTY",
              "MSG_MY_MONITOR", "MSG_GUILD_ALLIANCE"}
COMBAT_TYPES = {"MSG_PARTY_DEATH", "MSG_PARTY_KILL", "MSG_SELF_KILL",
                "MSG_SELF_DEATH", "MSG_ATTRACTION"}


def _legacy_type(msg):
    m = _LEGACY_TYPE.search(msg or "")
    return "MSG_" + m.group(1) if m else ""


def _uri(path):
    return "file:" + quote(path.replace("\\", "/"), safe="/:") + "?mode=ro"


def _open_ro(path):
    tmp = None
    con = None
    try:
        con = sqlite3.connect(_uri(path), uri=True, timeout=2)
        con.execute("SELECT 1 FROM sqlite_master LIMIT 1")
        return con, None
    except Exception:
        # 2026-12-22：SELECT 1 失败时连接已打开，先关掉再回退拷临时库，
        # 避免 Windows 下残留未释放的句柄。
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
        try:
            tmp = os.path.join(tempfile.gettempdir(),
                               "jxm_%s_%d.db" % (os.path.basename(path), os.getpid()))
            shutil.copy2(path, tmp)
            con = sqlite3.connect(tmp, timeout=2)
            return con, tmp
        except Exception:
            return None, None


def _merge_intervals(intervals):
    if not intervals:
        return []
    intervals = sorted(intervals)
    out = [list(intervals[0])]
    for a, b in intervals[1:]:
        if a <= out[-1][1] + 1:
            if b > out[-1][1]:
                out[-1][1] = b
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def load_shard(path, lo, hi, window):
    con, tmp = _open_ro(path)
    if con is None:
        return [], []
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(ChatLog)")]
        modern = "type" in cols
        if modern:
            mrows = con.execute(
                "SELECT hash,time,COALESCE(text,''),COALESCE(msg,'') FROM ChatLog "
                "WHERE type='MSG_MONEY' AND time>=? AND time<? ORDER BY time",
                (lo, hi)).fetchall()
        else:
            rows = con.execute(
                "SELECT hash,time,COALESCE(text,''),COALESCE(msg,'') FROM ChatLog "
                "WHERE time>=? AND time<? ORDER BY time", (lo, hi)).fetchall()
            mrows = [(h, t, tx, mg) for h, t, tx, mg in rows if _legacy_type(mg) == "MSG_MONEY"]
        times = sorted({t for _, t, _, _ in mrows})
        intervals = _merge_intervals([(t - window, t + window) for t in times])
        ctx = []
        for a, b in intervals:
            if modern:
                rs = con.execute(
                    "SELECT hash,time,type,talker,COALESCE(text,'') FROM ChatLog "
                    "WHERE time>=? AND time<=? ORDER BY time", (a, b)).fetchall()
                ctx.extend(rs)
            else:
                rs = con.execute(
                    "SELECT hash,time,talker,COALESCE(text,''),COALESCE(msg,'') "
                    "FROM ChatLog WHERE time>=? AND time<=? ORDER BY time",
                    (a, b)).fetchall()
                for h, t, tk, tx, mg in rs:
                    ctx.append((h, t, _legacy_type(mg), tk, tx))
        return mrows, ctx
    except Exception:
        return [], []
    finally:
        try:
            con.close()
        except Exception:
            pass
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def files_for_range(pat, lo, hi, all_shards=False):
    out = []
    for f in glob.glob(pat):
        try:
            if not all_shards and os.path.getmtime(f) < lo - 86400:
                continue
        except OSError:
            continue
        out.append(f)
    return sorted(out)


def parse_money_copper(msg):
    total = 0
    for num, unit in _MONEY_PART.findall(msg or ""):
        n = int(num)
        if unit == "GoldB":
            total += n * GOLD_BRICK_COPPER
        elif unit == "Gold":
            total += n * COPPER_PER_GOLD
        elif unit == "Silver":
            total += n * 100
        else:
            total += n
    return total


@dataclass
class Event:
    guid: str
    time: int
    text: str
    msg: str = ""
    copper: int = 0
    kind: str = "income"
    db: str = field(default="", compare=False)


def make_event(guid, h, tm, text, msg, db=""):
    text = (text or "").strip()
    copper = parse_money_copper(msg)
    if "修理装备花费" in text:
        kind = "expense"
    elif text.startswith("你获得：") and copper > 0:
        kind = "income"
    else:
        kind = "other"
    return Event(guid=guid, time=tm, text=text, msg=msg or "",
                 copper=copper, kind=kind, db=db)


class Feature:
    def __init__(self, rows):
        self.rows = rows
        self.item_list = []
        self.items_other = 0
        self.alloc_count = 0
        self.arch_gain = []
        self.arch_spend = []
        self.mentor = []
        self.rep_gain = []
        self.fame_gain = []
        self.tong = []
        self.xiaxing = []
        self.contrib = []
        self.prestige = []
        self.weiming = []
        self.weiwang = []
        self.stamina_gain = []
        self.stamina_spend = []
        self.train = []
        self.exp_vals = []
        self.ach_self = []
        self.auction_rows = []
        self.chat_work = []
        self.chat_trade = []
        self.guild_parts = []
        self.sys_parts = []
        self.self_kills = 0
        self.party_kills = 0
        self._parse()
        self.sys_text = "\n".join(self.sys_parts)
        self.guild_text = "\n".join(self.guild_parts)
        self.item_names = " ".join(n for n, _ in self.item_list)
        self.quiet = self._is_quiet()

    def _parse(self):
        for dt, typ, talker, raw in self.rows:
            s = (raw or "").strip()
            if not s or typ == "MSG_MONEY":
                continue
            if typ == "MSG_ITEM":
                if s.startswith("你获得：["):
                    m = _ITEM_GAIN.match(s)
                    if m:
                        self.item_list.append((m.group(1).strip(), int(m.group(2) or 1)))
                elif ("参与分配" in s) or ("放弃了" in s) or ("摇出了" in s):
                    self.alloc_count += 1
                else:
                    self.items_other += 1
                continue
            if typ == "MSG_ARCHITECTURE":
                m = re.search(r"你获得了园宅币：(\d+)", s)
                if m:
                    self.arch_gain.append(int(m.group(1)))
                m = re.search(r"你消耗园宅币：(\d+)", s)
                if m:
                    self.arch_spend.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_MENTOR_VALUE":
                m = (re.search(r"你获得了(\d+)点桃李值", s) or
                     re.search(r"你获得了桃李值：(\d+)", s))
                if m:
                    self.mentor.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_REPUTATION":
                m = re.search(r"你在\[?(.+?)\]?的声望增加了(\d+)", s)
                if m:
                    self.rep_gain.append((m.group(1), int(m.group(2))))
                m = re.search(r"你在\[?(.+?)\]?的名望增加了(\d+)", s)
                if m:
                    self.fame_gain.append((m.group(1), int(m.group(2))))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_TONG_FUND":
                m = re.search(r"获得帮会资金：(\d+)", s)
                if m:
                    self.tong.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_XIAXING":
                m = re.search(r"你获得了侠行点：(\d+)", s)
                if m:
                    self.xiaxing.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_CONTRIBUTE":
                m = re.search(r"你获得了休闲点：(\d+)", s)
                if m:
                    self.contrib.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_PRESTIGE":
                m = re.search(r"你获得了(\d+)点战阶积分", s)
                if m:
                    self.prestige.append(int(m.group(1)))
                m = re.search(r"你获得了威名点：(\d+)", s)
                if m:
                    self.weiming.append(int(m.group(1)))
                m = re.search(r"你获得了威望：(\d+)", s)
                if m:
                    self.weiwang.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_THEW_STAMINA":
                m = re.search(r"增加精力(\d+)点", s)
                if m:
                    self.stamina_gain.append(int(m.group(1)))
                m = re.search(r"消耗精力(\d+)点", s)
                if m:
                    self.stamina_spend.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_TRAIN":
                m = re.search(r"你获得修为：(\d+)", s)
                if m:
                    self.train.append(int(m.group(1)))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_EXP":
                m = re.search(r"你获得：(\d+)点阅历", s)
                if m:
                    self.exp_vals.append(int(m.group(1)))
                if "驯养" in s or "成长经验" in s:
                    self.sys_parts.append(s)
                continue
            if typ == "MSG_ACHIEVEMENT":
                m = re.search(r"你完成了隐元秘鉴\[(.+?)\]", s)
                if m:
                    self.ach_self.append(m.group(1))
                self.sys_parts.append(s)
                continue
            if typ == "MSG_SELF_KILL":
                if "你打伤了" in s:
                    self.self_kills += 1
                continue
            if typ == "MSG_PARTY_KILL":
                self.party_kills += 1
                continue
            if typ in COMBAT_TYPES:
                continue
            if typ == "MSG_DESGNATION":
                self.sys_parts.append(s)
                continue
            if typ == "MSG_ROOM":
                if any(k in s for k in AUCTION_KW):
                    self.auction_rows.append((dt, s))
                elif any(k in s for k in WORK_KW):
                    self.chat_work.append(s)
                self.sys_parts.append(s)
                continue
            if typ == "MSG_GUILD":
                self.guild_parts.append(s)
                if any(k in s for k in WORK_KW):
                    self.chat_work.append(s)
                continue
            if typ in CHAT_TYPES:
                if typ != "MSG_MY_MONITOR":
                    if any(k in s for k in WORK_KW):
                        self.chat_work.append(s)
                    if any(k in s for k in TRADE_KW):
                        self.chat_trade.append(s)
                continue
            self.sys_parts.append(s)

    def _is_quiet(self):
        if any((self.arch_gain, self.arch_spend, self.mentor, self.rep_gain,
                self.fame_gain, self.tong, self.xiaxing, self.contrib,
                self.prestige, self.weiming, self.weiwang, self.train,
                self.exp_vals, self.item_list, self.ach_self,
                self.auction_rows, self.chat_work, self.chat_trade,
                self.self_kills, self.party_kills)):
            return False
        if "阴山商路" in self.guild_text:
            return False
        if any(k in self.sys_text for k in ("矿车", "瀚漠", "云从", "披风会", "名望")):
            return False
        return True

    def has_item(self, *names):
        return any(n in self.item_names for n in names)

    def ev_list(self, ev=None):
        out = []

        def _uniq(seq, n=5):
            seen = []
            for x in seq:
                if x not in seen:
                    seen.append(x)
                if len(seen) >= n:
                    break
            return seen

        if self.arch_gain:
            out.append("园宅币+" + "/".join(map(str, _uniq(self.arch_gain))))
        if self.arch_spend:
            out.append("消耗园宅币" + "/".join(map(str, _uniq(self.arch_spend, 3))))
        if self.mentor:
            out.append("桃李值+" + "/".join(map(str, _uniq(self.mentor, 3))))
        if self.xiaxing:
            out.append("侠行点+" + "/".join(map(str, _uniq(self.xiaxing, 3))))
        if self.tong:
            out.append("帮会资金+" + "/".join(map(str, _uniq(self.tong, 3))))
        if self.rep_gain:
            out.append("声望" + ",".join(f"{k}+{v}" for k, v in self.rep_gain[:2]))
        if self.fame_gain:
            out.append("名望" + ",".join(f"{k}+{v}" for k, v in self.fame_gain[:2]))
        if self.prestige:
            out.append("战阶+" + "/".join(map(str, _uniq(self.prestige, 3))))
        if self.weiming:
            out.append("威名点+" + "/".join(map(str, _uniq(self.weiming, 3))))
        if self.weiwang:
            out.append("威望+" + "/".join(map(str, _uniq(self.weiwang, 3))))
        if self.contrib:
            out.append("休闲点+" + "/".join(map(str, _uniq(self.contrib, 3))))
        if self.train:
            out.append("修为+" + "/".join(map(str, _uniq(self.train, 3))))
        if self.item_list:
            names = ",".join(f"{n}×{c}" if c > 1 else n for n, c in self.item_list[:3])
            out.append("得[" + names + "]")
        if self.auction_rows:
            out.append("房间拍卖:" + self.auction_rows[0][1][:34])
        if self.chat_work:
            out.append("聊天:" + self.chat_work[0].strip()[:30])
        if "阴山商路" in self.guild_text:
            out.append("帮会公告:阴山商路")
        if self.self_kills or self.party_kills:
            out.append(f"击杀×{self.self_kills + self.party_kills}")
        if self.ach_self:
            out.append("成就[" + self.ach_self[0][:16] + "]")
        return out[:5] or ["无同期系统消息"]


@dataclass
class Rule:
    rid: str
    name: str
    category: str
    score: int
    cond: object
    desc: str
    knowledge: bool = False


RULES = []


def _rule(rid, name, cat, score, cond, desc, knowledge=False):
    RULES.append(Rule(rid, name, cat, score, cond, desc, knowledge))


def _c_jiayuan_order(f, e):
    if e.copper not in (C32, C64, C100):
        return False
    need = {C32: 1000, C64: 2000, C100: 3000}[e.copper]
    return need in f.arch_gain or any(x in (1000, 2000, 3000) for x in f.arch_gain)


_rule("jiayuan_order", "家园·大掌柜订单", "家园", 95, _c_jiayuan_order,
      "32/64/100金与园宅币+1000/+2000/+3000成对出现。")


def _c_jiayuan_daily(f, e):
    if e.copper <= 0 or e.copper > C3:
        return False
    if f.has_item("九花玉露散", "兽王器谱箧", "奇境·"):
        return False
    home_items = f.has_item("家园包裹", "遗失的尊敬", "迟来的钦佩", "五行石",
                            "灵菇菌床", "郁金香种子", "玫瑰种子", "园宅币·辰",
                            "绣球花种子", "铃兰香露", "家园")
    if not (f.arch_gain or f.arch_spend or home_items):
        return False
    return bool(f.arch_gain or f.arch_spend or
                f.has_item("家园包裹", "园宅币·辰", "种子", "菌床", "灵菇", "铃兰", "绣球", "家园"))


_rule("jiayuan_daily", "家园·日常/周常结算", "家园", 86, _c_jiayuan_daily,
      "小额入账伴随园宅币或家园日常道具。")


def _c_home_cook(f, e):
    if e.copper <= 0 or e.copper > 2000:
        return False
    foods = ("糯米", "香油", "豆腐", "粮谷", "高粱", "薄荷叶", "鸡蛋", "肉", "老姜", "土豆", "白菜")
    return f.has_item(*foods) and (bool(f.arch_spend) or bool(f.arch_gain))


_rule("home_cook", "家园·烹饪/种植微收益", "家园", 72, _c_home_cook, "烹饪/种植微收益。")


def _c_home_pet(f, e):
    if e.copper <= 0 or e.copper > C15:
        return False
    if not (f.has_item("园宅币·辰", "宠物") or "驯养" in f.sys_text or "出行" in f.sys_text):
        return False
    return bool(f.arch_gain or f.arch_spend or f.item_list)


_rule("home_pet", "家园·宠物/萌宠相关", "家园", 55, _c_home_pet, "宠物出行/驯养相关。", True)


def _c_mentor(f, e):
    if f.rep_gain or f.alloc_count or f.tong or f.has_item("九花玉露散", "秘境宝藏"):
        return False
    return bool(f.mentor) and 0 < e.copper <= C5


_rule("mentor", "师徒·同行桃李值相关", "师徒", 46, _c_mentor, "师徒同行桃李值相关。", True)


def _c_shitu(f, e):
    return bool(f.train or f.mentor) and (("出师" in f.sys_text) or ("传功" in f.sys_text))


_rule("shitu", "师徒·出师/传功奖励", "师徒", 40, _c_shitu, "出师/传功奖励。", True)


def _c_boss_gold(f, e):
    if e.copper != C5 or f.arch_gain or f.arch_spend:
        return False
    dungeon_sig = bool(f.rep_gain or f.alloc_count or f.tong or
                       f.has_item("九花玉露散", "秘境宝藏"))
    return dungeon_sig and bool(f.mentor or f.rep_gain or f.item_list or f.alloc_count)


_rule("dungeon_boss", "大战秘境·BOSS击杀金币", "秘境/PVE", 92, _c_boss_gold,
      "5金档大战秘境 BOSS 击杀金币。")


def _c_dungeon250(f, e):
    if e.copper != C250:
        return False
    return bool(f.xiaxing or f.tong or f.mentor or f.rep_gain or f.alloc_count or
                f.has_item("九花玉露散", "秘境宝藏"))


_rule("dungeon250", "大战·通关任务奖励", "秘境/PVE", 93, _c_dungeon250,
      "250金档大战秘境通关任务奖励。")


def _c_dungeon10(f, e):
    if e.copper != C10 or f.auction_rows:
        return False
    return bool(f.xiaxing or f.has_item("匡义符·月", "秘境宝藏") or
                (f.rep_gain and (f.contrib or f.train)))


_rule("dungeon10", "秘境·日常结算", "秘境/PVE", 84, _c_dungeon10, "10金档秘境日常结算。")


def _c_paiduan(f, e):
    return e.copper >= C100 and bool(f.auction_rows or f.chat_work)


_rule("paiduan", "团队·拍团/拍卖工资", "秘境/PVE", 80, _c_paiduan, "高额拍团/拍卖工资。")


def _c_paiduan10(f, e):
    return e.copper == C10 and bool(f.auction_rows)


_rule("paiduan10", "团队拍团·补贴/分红", "秘境/PVE", 70, _c_paiduan10, "10金档拍团补贴。")


def _c_battle(f, e):
    if e.copper <= 0 or e.copper > C250:
        return False
    if f.has_item("九花玉露散", "兽王器谱箧", "奇境·"):
        return True
    if f.arch_gain or f.arch_spend or f.has_item("家园包裹", "园宅币·辰", "种子", "菌床", "灵菇", "铃兰", "绣球"):
        return False
    if not f.has_item("迟来的钦佩", "遗失的尊敬", "五行石（三级）", "五行石(三级)"):
        return False
    return e.copper in (C1, 8800, 16800, 18888, C2, C15, C100) or e.copper <= C2


_rule("zhanchang", "百战/浪客行·周常结算", "秘境/PVE", 80, _c_battle, "周常宝箱道具同现金币。")


def _c_feisha(f, e):
    return 0 < e.copper <= 1200 * G and (f.has_item("飞沙令", "飞沙令碎片") or "绝境战场" in f.sys_text)


_rule("feisha", "绝境战场（吃鸡）结算", "秘境/PVE", 83, _c_feisha, "绝境战场结算。")


def _c_mingjian(f, e):
    return e.copper >= 50 * G and (f.has_item("名剑币", "名剑·保锋帖", "名剑币·星") or "名剑" in f.sys_text)


_rule("mingjian", "名剑大会/JJC结算", "秘境/PVE", 78, _c_mingjian, "名剑大会结算。", True)


def _c_pvp(f, e):
    return e.copper >= C10 and bool(f.prestige or f.weiming)


_rule("pvp_generic", "阵营/PVP玩法结算", "秘境/PVE", 55, _c_pvp, "战阶/威名点兜底。")


def _c_trade(f, e):
    if e.copper not in (C50, C75, C100, C150) or f.arch_gain:
        return False
    if "阴山" in f.guild_text or "矿车" in f.sys_text:
        return False
    return f.has_item("贸易手册", "阵营物资") or bool(f.prestige or f.weiming)


_rule("trade", "阵营·据点贸易/日常", "阵营/PVP", 87, _c_trade, "据点贸易/阵营日常。")


def _c_kuangche(f, e):
    if e.copper <= 0 or e.copper > C250 or f.has_item("贸易手册") or "阴山" in f.guild_text:
        return False
    if "矿车" in f.sys_text or f.has_item("矿车"):
        return bool(f.prestige or f.weiming or f.item_list)
    return e.copper in (C50, C200) and bool(f.prestige or f.weiming)


_rule("kuangche", "阵营·矿车/日常", "阵营/PVP", 82, _c_kuangche, "矿车日常结算。")


def _c_yinshan(f, e):
    if "阴山商路" in f.guild_text or "阴山商路" in f.sys_text:
        return C100 <= e.copper <= 350 * G
    return e.copper in (C105, C225, C285, C300) and f.has_item("神威宝箱") and bool(f.prestige or f.weiwang)


_rule("yinshan", "帮会·阴山商路奖励", "阵营/PVP", 93, _c_yinshan, "阴山商路个人奖励。")


def _c_gongfang(f, e):
    return any(k in f.sys_text for k in ("攻防", "帮会联赛", "逐鹿", "大攻防"))


_rule("gongfang", "阵营攻防/帮会联赛奖励", "阵营/PVP", 40, _c_gongfang, "攻防/联赛奖励。", True)


def _c_zhanchang_pvp(f, e):
    return "战场" in f.sys_text and e.copper >= 0 and bool(f.prestige or f.weiming or f.has_item("神威宝箱", "飞沙令"))


_rule("zhanchang_pvp", "战场结算", "阵营/PVP", 52, _c_zhanchang_pvp, "战场结算。", True)


def _c_mingwang(f, e):
    if e.copper != C15:
        return False
    return ("云从" in f.sys_text or "披风会" in f.sys_text or bool(f.fame_gain)
            or f.has_item("云从四合令", "断浪宝箱"))


_rule("mingwang", "名望·披风会/云从社日常", "任务/活动", 88, _c_mingwang, "名望日常结算。")


def _c_hanmo(f, e):
    return ("瀚漠" in f.sys_text or f.has_item("瀚漠钥匙", "淘沙令")) and 0 < e.copper <= C50


_rule("hanmo", "瀚漠淘沙任务", "任务/活动", 89, _c_hanmo, "瀚漠淘沙任务。")


def _c_redpacket(f, e):
    if not f.has_item("红包", "吉祥红包", "新年红包"):
        return False
    if e.copper in (C32, C64, C100) and f.arch_gain:
        return False
    return e.copper > 0


_rule("redpacket", "红包开启/活动红包", "任务/活动", 68, _c_redpacket, "红包开启。")


def _c_quest(f, e):
    return "任务完成" in f.sys_text or "完成任务" in f.sys_text or "你完成了任务" in f.sys_text


_rule("quest", "任务奖励", "任务/活动", 48, _c_quest, "任务完成奖励。", True)


def _c_qiyu(f, e):
    return "奇遇" in f.sys_text and ("触发" in f.sys_text or "完成" in f.sys_text)


_rule("qiyu", "奇遇触发/完成奖励", "任务/活动", 38, _c_qiyu, "奇遇奖励。", True)


def _c_keju(f, e):
    return any(k in f.sys_text for k in ("会试", "殿试", "乡试", "科举"))


_rule("keju", "科举考试奖励", "任务/活动", 42, _c_keju, "科举奖励。", True)


def _c_life(f, e):
    kws = ("钓鱼", "挖宝", "寻宝", "庖丁", "采金", "神农", "制药", "缝纫", "烹饪")
    return e.copper <= C100 and any(k in f.sys_text for k in kws)


_rule("life_skill", "生活技能/钓鱼/挖宝收益", "任务/活动", 35, _c_life, "生活技能收益。", True)


def _c_event(f, e):
    return any(k in f.sys_text for k in ("节日", "签到", "补偿", "活动奖励", "回归"))


_rule("event", "节日活动/签到/补偿", "任务/活动", 30, _c_event, "节日/签到/补偿。", True)


def _c_rep_small(f, e):
    return 0 < e.copper <= C5 and not (f.mentor or f.arch_gain or f.arch_spend) and bool(f.rep_gain)


_rule("rep_small", "任务/副本小额结算", "秘境/PVE", 60, _c_rep_small, "声望小额结算。")


def _c_alloc(f, e):
    return C2 <= e.copper <= C50 and not (f.mentor or f.arch_gain or f.arch_spend) and f.alloc_count > 0


_rule("alloc", "队伍分配/副本掉落金币", "秘境/PVE", 58, _c_alloc, "队伍分配金币。")


def _c_drop(f, e):
    return 0 < e.copper <= C2 and (f.self_kills + f.party_kills) > 0 and bool(f.items_other or f.item_list)


_rule("drop", "野外/副本打怪掉落金币", "掉落", 55, _c_drop, "打怪掉落金币。")


def _c_daily_generic(f, e):
    return 0 < e.copper <= C10 and bool(f.xiaxing or f.contrib or f.train or f.item_list or f.ach_self)


_rule("daily_generic", "日常/玩法小额结算", "任务/活动", 45, _c_daily_generic, "日常小额兜底。")


def conf_label(score):
    if score >= 85:
        return "高"
    if score >= 70:
        return "中高"
    if score >= 55:
        return "中"
    if score >= 40:
        return "低中"
    return "低"


def classify_event(ev, feat):
    matched = []
    for r in RULES:
        try:
            if r.cond(feat, ev):
                matched.append((r, r.score))
        except Exception:
            continue
    matched.sort(key=lambda x: -x[1])
    evid = feat.ev_list(ev)
    if matched:
        top_rule, top_score = matched[0]
        return {
            "channel": top_rule.name,
            "category": top_rule.category,
            "score": top_score,
            "confidence": conf_label(top_score),
            "evidence": evid,
            "fallback": False,
        }
    return {
        "channel": "静默入账（待确认）" if feat.quiet else "未细分入账（待确认）",
        "category": "待确认",
        "score": 25,
        "confidence": "低",
        "evidence": evid,
        "fallback": True,
    }


def collect(data_root, guids, lo, hi, window=8):
    events = {}
    rows = {}
    shards = []
    for guid in guids:
        pat = os.path.join(data_root, f"{guid}@zhcn_hd", "userdata", "chat_log", "chatlog_*.db")
        for f in files_for_range(pat, lo, hi):
            mrows, crows = load_shard(f, lo, hi, window)
            if mrows or crows:
                shards.append(f)
            for h, tm, tx, mg in mrows:
                events[(guid, tm, h)] = make_event(guid, h, tm, tx, mg, os.path.basename(f))
            for h, tm, typ, tk, tx in crows:
                rows.setdefault(guid, {})[(h, tm)] = (tm, typ, tk, tx)
    return list(events.values()), rows, shards


def cluster_events(evs, gap=20):
    evs = sorted(evs, key=lambda e: e.time)
    out = []
    for e in evs:
        if out and e.time - out[-1][-1].time <= gap:
            out[-1].append(e)
        else:
            out.append([e])
    return out


def infer_all(events, ctx_rows, window=8, gap=20):
    incomes = [e for e in events if e.kind == "income"]
    by_guid = defaultdict(list)
    for e in incomes:
        by_guid[e.guid].append(e)
    results = []
    for guid, evs in by_guid.items():
        all_rows = ctx_rows.get(guid, {})
        rows_list = sorted(all_rows.values(), key=lambda r: r[0])
        row_times = [r[0] for r in rows_list]
        for cl in cluster_events(evs, gap):
            c_first, c_last = cl[0].time, cl[-1].time
            i0 = bisect.bisect_left(row_times, c_first - window)
            i1 = bisect.bisect_right(row_times, c_last + window)
            rows = [(t - c_first, typ, tk, tx) for t, typ, tk, tx in rows_list[i0:i1]]
            feat = Feature(rows)
            for e in cl:
                results.append({"event": e, "result": classify_event(e, feat)})
    results.sort(key=lambda x: (x["event"].guid, x["event"].time))
    return results
