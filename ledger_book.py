# -*- coding: utf-8 -*-
"""记账小本：本地账本读写（纯标准库，不依赖 Qt / 网络）。

文件：%APPDATA%\\JX3KeyMover\\ledger_book.json
结构：
{
  "v": 1,
  "books": {
    "<角色 guid>": {
      "name": "萤惑守心", "server": "破阵子",
      "entries": [
        {"id": "a1b2c3d4e5f6", "date": "2026-12-18", "kind": "in",
         "copper": 32000000, "note": "卖出六级五彩石", "ts": 1797500000.0}
      ]
    }
  }
}

金额统一按铜存（1 金 = 10000 铜，1 银 = 100 铜）。
"""
import calendar
import datetime
import json
import os
import re
import time
import uuid

BOOK_NAME = "ledger_book.json"


def book_path():
    """账本文件路径：%APPDATA%\\JX3KeyMover\\ledger_book.json"""
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "JX3KeyMover", BOOK_NAME)


def _empty():
    return {"v": 1, "books": {}}


def _clean_entry(e):
    """把磁盘/内存里的记录规整成统一字段，坏数据直接丢掉返回 None。"""
    if not isinstance(e, dict):
        return None
    date = str(e.get("date") or "").strip()
    pd = parse_date(date)
    if pd is None:
        return None
    date = "%04d-%02d-%02d" % pd
    kind = str(e.get("kind") or "in").lower()
    if kind not in ("in", "out"):
        kind = "in"
    try:
        copper = int(e.get("copper") or 0)
    except (TypeError, ValueError):
        copper = 0
    if copper <= 0:
        return None
    try:
        ts = float(e.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0.0
    eid = str(e.get("id") or "") or uuid.uuid4().hex[:12]
    return {"id": eid, "date": date, "kind": kind, "copper": copper,
            "note": str(e.get("note") or ""), "ts": ts}


def _clean_book(b):
    out = {"name": str(b.get("name") or ""), "server": str(b.get("server") or ""),
           "entries": []}
    for e in (b.get("entries") or []):
        ce = _clean_entry(e)
        if ce is not None:
            out["entries"].append(ce)
    out["entries"].sort(key=lambda x: (x["date"], x["ts"], x["id"]))
    snaps = b.get("snapshots")
    if isinstance(snaps, dict):
        clean_snaps = {}
        for d, v in snaps.items():
            pd = parse_date(d)
            if pd is None:
                continue
            try:
                clean_snaps["%04d-%02d-%02d" % pd] = int(v)
            except (TypeError, ValueError):
                continue
        if clean_snaps:
            out["snapshots"] = clean_snaps
    ov = b.get("sys_overrides")
    if isinstance(ov, dict) and ov:
        out["sys_overrides"] = {str(k): str(v) for k, v in ov.items() if str(k).strip()}
    hd = b.get("sys_hidden")
    if isinstance(hd, list) and hd:
        out["sys_hidden"] = sorted({str(x).strip() for x in hd if str(x).strip()})
    return out


def load_book(path=None):
    """读账本；文件不存在/损坏时返回空账本，绝不抛异常。"""
    p = path or book_path()
    data = _empty()
    try:
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return data
    if not isinstance(raw, dict):
        return data
    books = raw.get("books")
    if isinstance(books, dict):
        for key, b in books.items():
            if isinstance(b, dict):
                data["books"][str(key)] = _clean_book(b)
    return data


def save_book(data, path=None):
    """原子写盘：先写 .tmp 再替换，避免中途断电把账本写坏。"""
    p = path or book_path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
        return True
    except Exception:
        return False


def entries_of(data, role_key):
    """取某角色的全部记录（按日期、时间升序）。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return []
    return list(book.get("entries") or [])


def snapshots_of(data, role_key):
    """取某角色的每日茗伊真实快照余额：{YYYY-MM-DD: 铜}。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return {}
    snaps = book.get("snapshots")
    if not isinstance(snaps, dict):
        return {}
    out = {}
    for d, v in snaps.items():
        pd = parse_date(d)
        if pd is None:
            continue
        try:
            out["%04d-%02d-%02d" % pd] = int(v)
        except (TypeError, ValueError):
            continue
    return out


def record_snapshot(data, role_key, date, copper, name="", server=""):
    """记录某角色当日最后的茗伊真实余额；有变化返回 True。"""
    pd = parse_date(date)
    if pd is None or not str(role_key or "").strip():
        return False
    ds = "%04d-%02d-%02d" % pd
    val = int(copper or 0)
    book = ensure_role(data, role_key, name=name, server=server)
    snaps = book.setdefault("snapshots", {})
    if snaps.get(ds) == val:
        return False
    snaps[ds] = val
    return True


def sys_meta_of(data, role_key):
    """取某角色的系统记录覆写备注与隐藏集合。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return {}, set()
    ov = book.get("sys_overrides")
    hd = book.get("sys_hidden")
    return (dict(ov) if isinstance(ov, dict) else {}), (set(str(x) for x in hd) if isinstance(hd, list) else set())


def set_sys_note(data, role_key, sys_id, note, name="", server=""):
    """覆写某条系统记录的备注。"""
    sid = str(sys_id or "").strip()
    if not sid:
        return False
    book = ensure_role(data, role_key, name=name, server=server)
    ov = book.setdefault("sys_overrides", {})
    ov[sid] = str(note or "").strip()
    return True


def hide_sys_entries(data, role_key, sys_ids, name="", server=""):
    """隐藏（逻辑删除）若干条系统记录，不修改游戏原文件。"""
    ids = [str(x).strip() for x in (sys_ids or []) if str(x).strip()]
    if not ids:
        return 0
    book = ensure_role(data, role_key, name=name, server=server)
    hd = set(str(x) for x in (book.get("sys_hidden") or []))
    before = len(hd)
    hd.update(ids)
    book["sys_hidden"] = sorted(hd)
    return len(hd) - before


def restore_sys_hidden(data, role_key):
    """恢复该角色所有已隐藏的系统记录。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return 0
    n = len(book.get("sys_hidden") or [])
    book["sys_hidden"] = []
    return n


def snapshot_points(data, role_key, start, end):
    """返回 [start, end] 内实际有茗伊快照的日期余额点，不倒推无记录日期。"""
    s, e = str(start or ""), str(end or "")
    if parse_date(s) is None or parse_date(e) is None:
        return []
    snaps = snapshots_of(data, role_key)
    return [(d, snaps[d]) for d in sorted(snaps) if s <= d <= e]


def auto_comp_entries(data, role_key, base_entries, start, end):
    """当相邻两天茗伊实际余额差值与当日明细净变动对不上时，自动生成「差值补偿」记录。"""
    s, e = str(start or ""), str(end or "")
    if parse_date(s) is None or parse_date(e) is None:
        return []
    snaps = snapshots_of(data, role_key)
    dates = sorted(snaps)
    if len(dates) < 2:
        return []
    net_by_day = {}
    for row in (base_entries or []):
        d = str(row.get("date") or "")
        net_by_day[d] = net_by_day.get(d, 0) + signed_copper(row)
    out = []
    for i in range(1, len(dates)):
        d_prev, d_cur = dates[i - 1], dates[i]
        if not (s <= d_cur <= e):
            continue
        p_prev, p_cur = parse_date(d_prev), parse_date(d_cur)
        if p_prev is None or p_cur is None:
            continue
        # 严格只补偿相邻两天（如 15 号 → 16 号）都有茗伊真实余额快照的情况
        if (datetime.date(*p_cur) - datetime.date(*p_prev)).days != 1:
            continue
        actual_diff = int(snaps[d_cur]) - int(snaps[d_prev])
        recorded_net = int(net_by_day.get(d_cur, 0))
        delta = actual_diff - recorded_net
        if delta == 0:
            continue
        kind = "in" if delta > 0 else "out"
        tip = "自动差值补偿：%s(%d金) → %s(%d金) 实际差值与当日明细相差" % (
            d_prev, snaps[d_prev] // 10000,
            d_cur, snaps[d_cur] // 10000)
        out.append({
            "id": "comp:%s" % d_cur,
            "date": d_cur,
            "kind": kind,
            "copper": abs(delta),
            "note": "差值补偿",
            "tip": tip,
            "ts": 0.0,
            "system": True,
            "comp": True,
        })
    return out


def ensure_role(data, role_key, name="", server=""):
    """确保账本里有这个角色槽位；返回该角色 book。"""
    books = data.setdefault("books", {})
    book = books.setdefault(str(role_key), {"name": "", "server": "", "entries": []})
    if name:
        book["name"] = str(name)
    if server:
        book["server"] = str(server)
    book.setdefault("entries", [])
    return book


def add_entry(data, role_key, date, kind, copper, note="", ts=None,
              name="", server=""):
    """记一笔；返回新记录（参数不合法返回 None）。"""
    pd = parse_date(date)
    if pd is None or int(copper or 0) <= 0:
        return None
    date_norm = "%04d-%02d-%02d" % pd
    kind = "out" if str(kind).lower() == "out" else "in"
    book = ensure_role(data, role_key, name=name, server=server)
    entry = {"id": uuid.uuid4().hex[:12], "date": date_norm, "kind": kind,
             "copper": int(copper), "note": str(note or ""),
             "ts": float(ts if ts is not None else time.time())}
    book["entries"].append(entry)
    book["entries"].sort(key=lambda x: (x["date"], x["ts"], x["id"]))
    return entry


def update_entry(data, role_key, entry_id, date=None, kind=None,
                 copper=None, note=None, ts=None):
    """改一笔（只改传入的字段）；找不到返回 False。"""
    book = (data.get("books") or {}).get(str(role_key))
    if not isinstance(book, dict):
        return False
    for e in book.get("entries") or []:
        if str(e.get("id")) != str(entry_id):
            continue
        if date is not None:
            pd = parse_date(date)
            if pd is None:
                return False
            e["date"] = "%04d-%02d-%02d" % pd
        if kind is not None:
            e["kind"] = "out" if str(kind).lower() == "out" else "in"
        if copper is not None:
            try:
                c = int(copper)
            except (TypeError, ValueError):
                return False
            if c <= 0:
                return False
            e["copper"] = c
        if note is not None:
            e["note"] = str(note)
        if ts is not None:
            e["ts"] = float(ts)
        book["entries"].sort(key=lambda x: (x["date"], x["ts"], x["id"]))
        return True
    return False


def delete_entry(data, role_key, entry_id):
    """删一笔；找不到返回 False。"""
    book = (data.get("books") or {}).get(str(role_key))
    if not isinstance(book, dict):
        return False
    arr = book.get("entries") or []
    for i, e in enumerate(arr):
        if str(e.get("id")) == str(entry_id):
            del arr[i]
            return True
    return False


def parse_date(s):
    """校验 YYYY-MM-DD，返回 (年, 月, 日) 或 None。"""
    t = str(s or "").strip()
    parts = t.split("-")
    if len(parts) != 3:
        return None
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
    except (TypeError, ValueError):
        return None
    if y < 1970 or y > 2999 or m < 1 or m > 12:
        return None
    if d < 1 or d > calendar.monthrange(y, m)[1]:
        return None
    return y, m, d


def month_entries(entries, year, month):
    """筛出某年某月的记录。"""
    pre = "%04d-%02d-" % (int(year), int(month))
    return [e for e in (entries or []) if str(e.get("date") or "").startswith(pre)]


def signed_copper(entry):
    """收入为正、支出为负。"""
    c = int(entry.get("copper") or 0)
    return -c if str(entry.get("kind")) == "out" else c


def month_summary(entries, year, month):
    """某月汇总：收入、支出、净变动（都按铜）、笔数。"""
    inc = exp = inc_n = out_n = 0
    for e in month_entries(entries, year, month):
        c = int(e.get("copper") or 0)
        if str(e.get("kind")) == "out":
            exp += c
            out_n += 1
        else:
            inc += c
            inc_n += 1
    return {"income": inc, "expense": exp, "net": inc - exp,
            "in_count": inc_n, "out_count": out_n, "count": inc_n + out_n}


def daily_nets(entries, year, month, until_day=None):
    """每日净变动（铜）：[(日, 净额), ...]；until_day 默认整月。"""
    ndays = calendar.monthrange(int(year), int(month))[1]
    if until_day is not None:
        ndays = max(0, min(ndays, int(until_day)))
    nets = [0] * ndays
    pre = "%04d-%02d-" % (int(year), int(month))
    for e in (entries or []):
        d = str(e.get("date") or "")
        if not d.startswith(pre):
            continue
        try:
            day = int(d[8:10])
        except (TypeError, ValueError):
            continue
        if 1 <= day <= ndays:
            nets[day - 1] += signed_copper(e)
    return [(i + 1, nets[i]) for i in range(ndays)]


def start_copper(entries, current_copper):
    """倒推「记账前」的起始金币：当前金币 − 全部记录净变动。"""
    return int(current_copper or 0) - sum(signed_copper(e) for e in (entries or []))


def range_entries(entries, start, end):
    """筛出 start <= 日期 <= end 的记录（YYYY-MM-DD，含两端）。"""
    s, e = str(start or ""), str(end or "")
    if parse_date(s) is None or parse_date(e) is None:
        return []
    return [x for x in (entries or []) if s <= str(x.get("date") or "") <= e]


def range_summary(entries, start, end):
    """任意日期区间汇总：收入、支出、净变动（都按铜）、笔数。"""
    inc = exp = inc_n = out_n = 0
    for e in range_entries(entries, start, end):
        c = int(e.get("copper") or 0)
        if str(e.get("kind")) == "out":
            exp += c
            out_n += 1
        else:
            inc += c
            inc_n += 1
    return {"income": inc, "expense": exp, "net": inc - exp,
            "in_count": inc_n, "out_count": out_n, "count": inc_n + out_n}


def daily_balances(entries, start, end, current_copper):
    """[start, end] 每天结束时的推算余额：[(YYYY-MM-DD, 铜), ...]（无记录的日照抄前一日）。"""
    s, e = str(start or ""), str(end or "")
    p0, p1 = parse_date(s), parse_date(e)
    if p0 is None or p1 is None:
        return []
    all_e = list(entries or [])
    start_bal = start_copper(all_e, current_copper)
    pre = sum(signed_copper(x) for x in all_e if str(x.get("date") or "") < s)
    bals = running_balances(all_e, start_bal)
    acc = start_bal + pre
    cur, last = datetime.date(*p0), datetime.date(*p1)
    out = []
    while cur <= last:
        ds = cur.isoformat()
        if ds in bals:
            acc = bals[ds]
        out.append((ds, acc))
        cur += datetime.timedelta(days=1)
    return out


def running_balances(entries, start):
    """每天结束时的推算余额：{YYYY-MM-DD: 铜}（按全部记录累计）。"""
    by_day = {}
    for e in sorted(entries or [], key=lambda x: (str(x.get("date") or ""),
                                                  float(x.get("ts") or 0))):
        d = str(e.get("date") or "")
        by_day[d] = by_day.get(d, 0) + signed_copper(e)
    out = {}
    bal = int(start or 0)
    for d in sorted(by_day):
        bal += by_day[d]
        out[d] = bal
    return out


# ── 本地茗伊聊天库 MSG_MONEY 系统入账读取（只读，不改游戏文件）──

_SYS_MONEY_PART = re.compile(
    r'<text>text="(\d+)"[^>]*name="Text_(GoldB|Gold|Silver|Copper)"'
)


def _sys_money_copper(msg):
    total = 0
    for num, unit in _SYS_MONEY_PART.findall(msg or ""):
        n = int(num)
        if unit == "GoldB":
            total += n * 10000 * COPPER_PER_GOLD
        elif unit == "Gold":
            total += n * COPPER_PER_GOLD
        elif unit == "Silver":
            total += n * 100
        else:
            total += n
    return total


def _resolve_mydata_root(client_root=""):
    """动态解析 <游戏>/interface/my#data，不写死路径；支持跨电脑自动探测。"""
    bases = []
    if client_root:
        bases.append(os.path.normpath(str(client_root)))
    try:
        import mingyi_money
        found = mingyi_money.find_client_root(client_root or "")
        if found:
            bases.append(os.path.normpath(str(found)))
    except Exception:
        pass
    seen = set()
    for base in bases:
        for c in (
            base,
            os.path.join(base, "interface", "my#data"),
            os.path.normpath(os.path.join(base, "..", "interface", "my#data")),
            os.path.join(base, "bin", "zhcn_hd", "interface", "my#data"),
            os.path.join(base, "Game", "JX3", "bin", "zhcn_hd", "interface", "my#data"),
        ):
            nc = os.path.normcase(os.path.normpath(c))
            if nc in seen:
                continue
            seen.add(nc)
            if os.path.isdir(c) and os.path.basename(c).lower() == "my#data":
                return c
    return ""


def load_system_entries(guid, start, end, client_root="", overrides=None, hidden=None):
    """读取本机茗伊聊天库 [start, end] 区间内的 MSG_MONEY 系统入账并推测来源。"""
    import hashlib
    import money_source_infer

    guid = str(guid or "").strip()
    p0, p1 = parse_date(start), parse_date(end)
    if not guid or p0 is None or p1 is None:
        return []
    data_root = _resolve_mydata_root(client_root)
    if not data_root:
        return []
    lo = int(time.mktime((p0[0], p0[1], p0[2], 0, 0, 0, 0, 0, -1)))
    hi = int(time.mktime((p1[0], p1[1], p1[2], 0, 0, 0, 0, 0, -1))) + 86400
    events, ctx_rows, _ = money_source_infer.collect(data_root, [guid], lo, hi, window=8)
    if not events:
        return []
    inferred = money_source_infer.infer_all(events, ctx_rows, window=8, gap=20)
    ov_map = overrides if isinstance(overrides, dict) else {}
    hd_set = set(hidden) if hidden else set()
    out = []
    seen_seq = {}
    for item in inferred:
        ev = item["event"]
        res = item["result"]
        if ev.copper <= 0:
            continue
        base_sig = "%d|%d|%s" % (ev.time, int(ev.copper), ev.text)
        seq = seen_seq.get(base_sig, 0)
        seen_seq[base_sig] = seq + 1
        sid = "sys:" + hashlib.md5(("%s|%d" % (base_sig, seq)).encode("utf-8")).hexdigest()[:12]
        if sid in hd_set:
            continue
        ds = time.strftime("%Y-%m-%d", time.localtime(ev.time))
        hm = time.strftime("%H:%M", time.localtime(ev.time))
        if sid in ov_map and str(ov_map[sid]).strip():
            note = str(ov_map[sid]).strip()
        elif not res.get("fallback") and res.get("channel"):
            note = "%s 推测：%s" % (hm, res["channel"])
        else:
            note = "%s 推测：静默入账（待确认）" % hm
        evid = "；".join(res.get("evidence") or [])
        tip = "来源推测（置信度：%s）\n证据：%s" % (res.get("confidence") or "低", evid or "无同期系统消息")
        out.append({
            "id": sid,
            "date": ds,
            "kind": "in",
            "copper": int(ev.copper),
            "note": note,
            "tip": tip,
            "ts": float(ev.time),
            "system": True,
        })
    return out



def split_copper(copper):
    """铜 → (金砖, 金, 银, 铜) 四段（不带符号，按绝对值拆）。"""
    v = abs(int(round(copper or 0)))
    g, rem = divmod(v, 10000)
    s, c = divmod(rem, 100)
    b, g = divmod(g, 10000)
    return b, g, s, c
