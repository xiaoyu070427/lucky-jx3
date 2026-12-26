# -*- coding: utf-8 -*-
"""
自动副本记账（本地茗伊聊天日志 → 场次账本）
============================================
数据源：%GAME%/interface/my#data/<角色GUID>@zhcn_hd/userdata/chat_log/chatlog_*.db

关键事实（2026-12-05 实测）：
  · ChatLog(type, time, talker, text, msg)，text 是纯文本，msg 是带昵称的富文本
  · MSG_MONEY 的 text 把「金+银+铜」直接拼成一串数字（如 411200 = 4112金），
    真值必须从 msg 里的 <text text="N" ... name="Text_Gold/Silver/Copper"> 解析
  · MSG_ITEM 里「XXX获得：[秘境宝藏·普通洛阳之战]」= 通关锚点，可据此识别副本名
  · MSG_ROOM 里有拍卖叫价 / 成交记录，第一版只做参考不计入收支

账本落 %APPDATA%\\JX3KeyMover\\dungeon_ledger.db，幂等：文件未变就跳过，
场次 id = guid + 锚点时间，重扫只覆盖自动字段，用户改过的副本名/备注保留。
纯本地、只读游戏数据、不联网、不碰 JX3API 额度。
"""
import os
import re
import csv
import time
import shutil
import sqlite3
import tempfile
import glob
from collections import Counter

__all__ = ["scan", "load_sessions", "summary", "export_csv", "set_dungeon",
           "set_note", "delete_session", "last_error", "COPPER_PER_GOLD"]

COPPER_PER_GOLD = 10000          # 1 金 = 100 银 = 10000 铜（客户端 msg 里的单位）
_AGE_DAYS = 90                   # 只扫近 90 天有写入的库，老库不浪费时间

_err = ""
_db_path = None


def last_error():
    return _err


def _app_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "JX3KeyMover")
    os.makedirs(d, exist_ok=True)
    return d


def db_path():
    return os.path.join(_app_dir(), "dungeon_ledger.db")


def _conn():
    c = sqlite3.connect(db_path(), timeout=10)
    c.execute("""CREATE TABLE IF NOT EXISTS sessions(
        id TEXT PRIMARY KEY, guid TEXT, role TEXT, server TEXT,
        dungeon TEXT, start_ts INTEGER, end_ts INTEGER,
        income INTEGER, expense INTEGER, items TEXT, bid INTEGER,
        user_dungeon TEXT, user_note TEXT, created INTEGER)""")
    c.execute("""CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)""")
    return c


# ── 事件解析 ─────────────────────────────────────────────────────────
# 富文本里的金额片段：<text>text="4112" ... name="Text_Gold" ...</text>
_MONEY_PART = re.compile(r'<text>text="(\d+)"[^>]*name="Text_(GoldB|Gold|Silver|Copper)"')
_TREASURE = re.compile(r'秘境宝藏·([^\]】]+)')
_BID = re.compile(r'以\[(\d+)金[^\]]*\]叫价\[([^\]]+)\]')
_DEAL = re.compile(r'将\[([^\]]+)\]以\[(\d+)金[^\]]*\](?:重新分配|记录)给了\[([^\]]+)\]')
_BUY = re.compile(r'^你花费\[(\d+)金[^\]]*\]购买了\[([^\]]+)\]')
_GET = re.compile(r'^你获得：\[([^\]]+)\](?:\s*×\s*(\d+))?')
_MONEY_GET = re.compile(r'^你获得：([\d]+)。')


def _money_copper(msg):
    """从 MSG_MONEY 的 msg 富文本还原铜币数；失败返回 0。"""
    total = 0
    for num, unit in _MONEY_PART.findall(msg or ""):
        n = int(num)
        if unit == "GoldB":          # 金砖：1 金砖 = 10000 金
            total += n * 10000 * COPPER_PER_GOLD
        elif unit == "Gold":
            total += n * COPPER_PER_GOLD
        elif unit == "Silver":
            total += n * 100
        else:
            total += n
    return total


def _parse_row(row):
    """按文本模式识别事件，不依赖 type/channel 列名——老库用 channel，新库用 type。"""
    ts, text, msg = row
    text = (text or "").strip()
    if not ts:
        return None
    e = {"ts": int(ts), "kind": "", "copper": 0, "name": "", "count": 1, "who": ""}
    if "【团队倒计时】战斗开始！" in text:
        e["kind"] = "battle"
        return e
    if _MONEY_GET.match(text):
        e["kind"] = "money"
        e["copper"] = _money_copper(msg)
        return e if e["copper"] > 0 else None
    m = _TREASURE.search(text)
    if m and "获得" in text:
        e["kind"] = "anchor"
        e["name"] = m.group(1).strip()
        return e
    m = _GET.match(text)
    if m:
        e["kind"] = "item"
        e["name"] = m.group(1).strip()
        e["count"] = int(m.group(2) or 1)
        return e
    m = _BUY.search(text)
    if m:
        e["kind"] = "expense"
        e["copper"] = int(m.group(1)) * COPPER_PER_GOLD
        e["name"] = m.group(2).strip()
        return e
    m = _DEAL.search(text)
    if m:
        e["kind"] = "deal"
        e["copper"] = int(m.group(2)) * COPPER_PER_GOLD
        e["name"] = m.group(1).strip()
        e["who"] = m.group(3).strip()
        return e
    m = _BID.search(text)
    if m:
        e["kind"] = "bid"
        e["copper"] = int(m.group(1)) * COPPER_PER_GOLD
        e["name"] = m.group(2).strip()
        return e
    return None


def _read_events(path):
    """复制一份再读：茗伊独占写原库，直接 sqlite 连接会失败。"""
    tmp = os.path.join(tempfile.gettempdir(),
                       "ledger_%s_%d.db" % (os.path.basename(path), os.getpid()))
    try:
        shutil.copy2(path, tmp)
        c = sqlite3.connect(tmp)
        rows = c.execute(
            "SELECT time,text,msg FROM ChatLog WHERE time>? ORDER BY time",
            (int(time.time()) - _AGE_DAYS * 86400,)).fetchall()
        c.close()
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    out = []
    for r in rows:
        e = _parse_row(r)
        if e:
            out.append(e)
    return out


def _role_names():
    """guid → (角色名, 服务器)；复用现有的茗伊直读，失败就空。"""
    try:
        import mingyi_money
        rows = mingyi_money.load_role_money() or {}
    except Exception:
        return {}
    out = {}
    for guid, r in rows.items():
        out[str(guid)] = (str(r.get("name") or ""), str(r.get("server") or ""))
    return out


_FAKE_DUNGEONS = {"通关宝箱", "武林通鉴", "秘境宝藏", "宝藏"}


def _sessions_from_events(guid, events, names):
    """按「秘境宝藏」锚点聚合：15 分钟内的锚点算一场，窗口前 35 后 10 分钟。

    同一场里会混进「武林通鉴 / 通关宝箱」这类成就物品，按时间聚类后只取
    真正的副本名当场次名，避免一场被拆成三四行。
    """
    # 多个分片合在一起后必须按时间排序，否则聚类窗口会错乱漏场
    events = sorted(events, key=lambda e: e["ts"])
    anchors = [e for e in events if e["kind"] == "anchor"]
    if not anchors:
        return []
    merged = []
    for a in anchors:
        if merged and a["ts"] - merged[-1]["end"] <= 15 * 60:
            merged[-1]["end"] = a["ts"]
            merged[-1]["names"].append(a["name"])
        else:
            merged.append({"name": a["name"], "start": a["ts"], "end": a["ts"],
                           "names": [a["name"]]})
    for m in merged:
        real = [n for n in m["names"] if n not in _FAKE_DUNGEONS]
        if real:
            # 优先带「之战/岛/谷…」的正式副本名；同等取最长的
            m["name"] = max(real, key=len)
        else:
            m["name"] = m["names"][0]
    name, server = names.get(guid, ("", ""))
    out = []
    for i, m in enumerate(merged):
        # 前一场的尾巴不能和这一场的窗口重叠
        win_start = m["start"] - 35 * 60
        if i > 0:
            win_start = max(win_start, merged[i - 1]["end"] + 60)
        win_end = m["end"] + 10 * 60
        if i + 1 < len(merged):
            win_end = min(win_end, merged[i + 1]["start"] - 30 * 60)
        if win_end <= win_start:
            win_end = m["end"] + 60
        ev = [e for e in events if win_start <= e["ts"] <= win_end]
        items = Counter()
        income = expense = 0
        bid = 0
        for e in ev:
            if e["kind"] == "money":
                income += e["copper"]
            elif e["kind"] == "expense":
                expense += e["copper"]
            elif e["kind"] == "item":
                items[e["name"]] += e["count"]
            elif e["kind"] == "bid":
                bid = max(bid, e["copper"])
        # 只保留真有收支 / 掉落 / 拍卖的场次，纯宝藏刷屏不算
        if not (income or expense or bid or items):
            continue
        sid = "%s_%d" % (guid, m["start"])
        # 展示用开始时间：优先取本场最早的「团队倒计时·战斗开始」，
        # 否则退回通关前 30 分钟；不能只拿宝藏时间，那样每场都是 1 分钟。
        battles = [e["ts"] for e in ev
                   if e["kind"] == "battle" and win_start <= e["ts"] <= m["end"]]
        display_start = min(battles) if battles else max(win_start, m["start"] - 30 * 60)
        out.append({
            "id": sid, "guid": guid, "role": name, "server": server,
            "dungeon": m["name"], "start_ts": display_start, "end_ts": m["end"],
            "income": income, "expense": expense, "bid": bid,
            "items": ", ".join("%s×%d" % (k, v) for k, v in items.most_common(12)),
        })
    return out


def scan(root="", progress=None):
    """扫描本机茗伊聊天日志，增量入库。返回 (新增场次, 扫描库数)。"""
    global _err
    _err = ""
    if not root:
        cfg = os.path.join(os.environ.get("APPDATA") or "", "JX3KeyMover", "config.json")
        try:
            import json
            d = json.load(open(cfg, encoding="utf-8"))
            live = str(d.get("client_path_live") or "")
            if live:
                root = os.path.normpath(os.path.join(live, "..", "interface", "my#data"))
        except Exception as e:
            _err = "读游戏路径失败：%s" % e
    if not root or not os.path.isdir(root):
        _err = _err or "找不到游戏目录 interface/my#data"
        return 0, 0
    files = []
    for d in os.listdir(root):
        pat = os.path.join(root, d, "userdata", "chat_log", "chatlog_*.db*")
        for f in glob.glob(pat):
            if f.endswith(".db") and os.path.getmtime(f) > time.time() - _AGE_DAYS * 86400:
                files.append(f)
    files.sort(key=os.path.getmtime, reverse=True)
    names = _role_names()
    # 同一角色可能有多个 chatlog 分片，必须合在一起再去重 / 聚类，
    # 否则同一场团本会被算成好几笔账。
    by_guid = {}
    for f in files:
        guid = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(f)))).split("@", 1)[0]
        by_guid.setdefault(guid, []).append(f)

    c = _conn()
    added = 0
    total = 0
    for guid, group in by_guid.items():
        changed = []
        for f in group:
            sig = "%d_%d" % (int(os.path.getmtime(f)), os.path.getsize(f))
            k = "sig_" + os.path.basename(f)
            old = c.execute("SELECT value FROM meta WHERE key=?", (k,)).fetchone()
            if not old or old[0] != sig:
                changed.append((f, k, sig))
        if not changed:
            continue
        try:
            events = {}
            for f in group:
                for e in _read_events(f):
                    events[(e["ts"], e["kind"], e["name"], e["copper"], e["count"])] = e
            sessions = _sessions_from_events(guid, list(events.values()), names)
            for s in sessions:
                cur = c.execute("""INSERT OR IGNORE INTO sessions
                    (id,guid,role,server,dungeon,start_ts,end_ts,income,expense,items,bid,created)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (s["id"], guid, s["role"], s["server"], s["dungeon"],
                     s["start_ts"], s["end_ts"], s["income"], s["expense"],
                     s["items"], s["bid"], int(time.time())))
                added += 1 if cur.rowcount > 0 else 0
            for f, k, sig in changed:
                c.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (k, sig))
            c.commit()
            total += len(changed)
        except Exception as e:
            _err = "读取 %s 失败：%s" % (os.path.basename(group[0]), e)
        if progress:
            progress(total, len(files))
    c.close()
    return added, total


def load_sessions(limit=300):
    c = _conn()
    rows = c.execute("""SELECT id,guid,role,server,dungeon,start_ts,end_ts,
        income,expense,items,bid,user_dungeon,user_note FROM sessions
        ORDER BY start_ts DESC LIMIT ?""", (limit,)).fetchall()
    c.close()
    out = []
    for r in rows:
        out.append({
            "id": r[0], "guid": r[1], "role": r[2], "server": r[3],
            "dungeon": r[11] or r[4], "auto_dungeon": r[4],
            "start_ts": r[5], "end_ts": r[6], "income": r[7], "expense": r[8],
            "items": r[9], "bid": r[10], "note": r[12] or "",
        })
    return out


def summary(rows=None):
    rows = rows if rows is not None else load_sessions()
    now = time.time()
    week = now - 7 * 86400
    month = now - 30 * 86400
    def agg(seq):
        return (len(seq), sum(r["income"] for r in seq),
                sum(r["expense"] for r in seq))
    return {
        "all": agg(rows),
        "week": agg([r for r in rows if r["start_ts"] >= week]),
        "month": agg([r for r in rows if r["start_ts"] >= month]),
    }


def set_dungeon(sid, name):
    c = _conn()
    c.execute("UPDATE sessions SET user_dungeon=? WHERE id=?", (name, sid))
    c.commit(); c.close()


def set_note(sid, text):
    c = _conn()
    c.execute("UPDATE sessions SET user_note=? WHERE id=?", (text, sid))
    c.commit(); c.close()


def delete_session(sid):
    c = _conn()
    c.execute("DELETE FROM sessions WHERE id=?", (sid,))
    c.commit(); c.close()


def fmt_gold(copper):
    """铜 → 「X金Y银」。"""
    g = int(copper or 0) // COPPER_PER_GOLD
    s = (int(copper or 0) % COPPER_PER_GOLD) // 100
    if g >= 10000:
        return "%.1f万金" % (g / 10000.0)
    return ("%d金%d银" % (g, s)) if s else ("%d金" % g)


def export_csv(path, rows=None):
    rows = rows if rows is not None else load_sessions()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["角色", "服务器", "副本", "开始时间", "结束时间", "时长(分)",
                    "收入(金)", "支出(金)", "净收益(金)", "最高叫价(金)", "掉落", "备注"])
        for r in rows:
            try:
                start = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["start_ts"]))
                end = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["end_ts"]))
                mins = int((r["end_ts"] - r["start_ts"]) / 60)
            except Exception:
                start = end = ""; mins = 0
            w.writerow([r["role"], r["server"], r["dungeon"], start, end, mins,
                        round(r["income"] / COPPER_PER_GOLD, 2),
                        round(r["expense"] / COPPER_PER_GOLD, 2),
                        round((r["income"] - r["expense"]) / COPPER_PER_GOLD, 2),
                        round(r["bid"] / COPPER_PER_GOLD, 2), r["items"], r["note"]])
