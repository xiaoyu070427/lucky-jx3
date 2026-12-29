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
    out = {"id": eid, "date": date, "kind": kind, "copper": copper,
           "note": str(e.get("note") or ""), "ts": ts}
    src = str(e.get("src") or "").strip()
    if src:
        out["src"] = src
    try:
        upd = float(e.get("updated_at") or 0)
    except (TypeError, ValueError):
        upd = 0.0
    if upd > 0:
        out["updated_at"] = upd
    return out


SYS_ENTRIES_MAX = 1500


def _clean_sys_entry(e):
    """规整持久化/云同步的系统记录（MSG_MONEY / MSG_ROOM），坏数据返回 None。"""
    if not isinstance(e, dict):
        return None
    eid = str(e.get("id") or "").strip()
    if not eid:
        return None
    date = str(e.get("date") or "").strip()
    pd = parse_date(date)
    if pd is None:
        return None
    date = "%04d-%02d-%02d" % pd
    kind = "out" if str(e.get("kind") or "").lower() == "out" else "in"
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
    out = {
        "id": eid, "date": date, "kind": kind, "copper": copper,
        "note": str(e.get("note") or ""), "ts": ts, "system": True,
    }
    tip = str(e.get("tip") or "").strip()
    if tip:
        out["tip"] = tip
    return out


def _clean_book(b):
    out = {"name": str(b.get("name") or ""), "server": str(b.get("server") or ""),
           "entries": []}
    for e in (b.get("entries") or []):
        ce = _clean_entry(e)
        if ce is not None:
            out["entries"].append(ce)
    out["entries"].sort(key=lambda x: (x["date"], x["ts"], x["id"]))
    raw_sys = b.get("sys_entries")
    if isinstance(raw_sys, list) and raw_sys:
        by_sid = {}
        for se in raw_sys:
            cse = _clean_sys_entry(se)
            if cse is not None:
                by_sid[cse["id"]] = cse
        if by_sid:
            out["sys_entries"] = sorted(
                by_sid.values(), key=lambda x: (x["date"], x["ts"], x["id"])
            )[-SYS_ENTRIES_MAX:]
    snaps = b.get("snapshots")
    clean_snaps = {}
    if isinstance(snaps, dict):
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
    raw_snap_ts = b.get("snapshot_ts")
    if isinstance(raw_snap_ts, dict) and clean_snaps:
        clean_snap_ts = {}
        for d, v in raw_snap_ts.items():
            pd = parse_date(d)
            if pd is None:
                continue
            ds = "%04d-%02d-%02d" % pd
            if ds not in clean_snaps:
                continue
            try:
                tv = float(v)
            except (TypeError, ValueError):
                continue
            if tv > 0:
                clean_snap_ts[ds] = tv
        if clean_snap_ts:
            out["snapshot_ts"] = clean_snap_ts
    ov = b.get("sys_overrides")
    if isinstance(ov, dict) and ov:
        out["sys_overrides"] = {str(k): str(v) for k, v in ov.items() if str(k).strip()}
    hd = b.get("sys_hidden")
    if isinstance(hd, list) and hd:
        out["sys_hidden"] = sorted({str(x).strip() for x in hd if str(x).strip()})
    hd_at = b.get("sys_hidden_at")
    if isinstance(hd_at, dict) and hd_at:
        clean_at = {}
        for k, v in hd_at.items():
            sk = str(k).strip()
            if not sk:
                continue
            try:
                tv = float(v)
            except (TypeError, ValueError):
                continue
            if tv > 0:
                clean_at[sk] = tv
        if clean_at:
            out["sys_hidden_at"] = clean_at
    try:
        hc = float(b.get("sys_hidden_cleared_at") or 0)
    except (TypeError, ValueError):
        hc = 0.0
    if hc > 0:
        out["sys_hidden_cleared_at"] = hc
    dels = b.get("deleted_ids")
    if isinstance(dels, dict) and dels:
        clean_dels = {}
        for k, v in dels.items():
            sk = str(k).strip()
            if not sk:
                continue
            try:
                tv = float(v)
            except (TypeError, ValueError):
                continue
            if tv > 0:
                clean_dels[sk] = tv
        if len(clean_dels) > 2000:
            # 仅保留最近 2000 条墓碑，避免文件无限膨胀
            top = sorted(clean_dels.items(), key=lambda kv: kv[1], reverse=True)[:2000]
            clean_dels = dict(top)
        if clean_dels:
            out["deleted_ids"] = clean_dels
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


def snapshot_ts_of(data, role_key):
    """取某角色的每日快照秒级时间戳：{YYYY-MM-DD: float}。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return {}
    raw = book.get("snapshot_ts")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for d, v in raw.items():
        pd = parse_date(d)
        if pd is None:
            continue
        try:
            tv = float(v)
        except (TypeError, ValueError):
            continue
        if tv > 0:
            out["%04d-%02d-%02d" % pd] = tv
    return out


def record_snapshot(data, role_key, date, copper, name="", server="", ts=None):
    """记录某角色当日最后的茗伊真实余额；有变化返回 True。
    传入 ts（秒级时间戳）时，同日旧时间戳不会覆写新时间戳。
    """
    pd = parse_date(date)
    if pd is None or not str(role_key or "").strip():
        return False
    ds = "%04d-%02d-%02d" % pd
    val = int(copper or 0)
    book = ensure_role(data, role_key, name=name, server=server)
    snaps = book.setdefault("snapshots", {})
    try:
        ts_val = float(ts) if ts is not None else 0.0
    except (TypeError, ValueError):
        ts_val = 0.0
    snap_ts = book.get("snapshot_ts") if isinstance(book.get("snapshot_ts"), dict) else {}
    try:
        prev_ts = float(snap_ts.get(ds) or 0)
    except (TypeError, ValueError):
        prev_ts = 0.0
    if ts_val > 0 and prev_ts > 0 and ts_val < prev_ts:
        return False
    need_ts = ts_val > 0 and ts_val > prev_ts
    if snaps.get(ds) == val and not need_ts:
        return False
    snaps[ds] = val
    if need_ts:
        book.setdefault("snapshot_ts", {})[ds] = ts_val
    return True


def sys_entries_of(data, role_key):
    """取某角色已缓存/云同步的系统记录列表（按日期、时间升序）。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return []
    return [dict(x) for x in (book.get("sys_entries") or []) if isinstance(x, dict)]


def upsert_sys_entries(data, role_key, sys_rows, name="", server=""):
    """将本机新采集到的系统记录合并进账本 sys_entries（供云同步到其他电脑）；有新增/变更返回 True。"""
    if not str(role_key or "").strip() or not sys_rows:
        return False
    cleaned = []
    for r in sys_rows:
        cr = _clean_sys_entry(r)
        if cr is not None:
            cleaned.append(cr)
    if not cleaned:
        return False
    book = ensure_role(data, role_key, name=name, server=server)
    existing = book.get("sys_entries")
    by_id = {}
    if isinstance(existing, list):
        for e in existing:
            ce = _clean_sys_entry(e)
            if ce is not None:
                by_id[ce["id"]] = ce
    dirty = False
    for cr in cleaned:
        prev = by_id.get(cr["id"])
        if prev != cr:
            by_id[cr["id"]] = cr
            dirty = True
    if dirty:
        book["sys_entries"] = sorted(
            by_id.values(), key=lambda x: (x["date"], x["ts"], x["id"])
        )[-SYS_ENTRIES_MAX:]
    return dirty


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
    hd_at = book.setdefault("sys_hidden_at", {})
    now = time.time()
    before = len(hd)
    for sid in ids:
        hd.add(sid)
        if isinstance(hd_at, dict):
            hd_at[sid] = now
    book["sys_hidden"] = sorted(hd)
    return len(hd) - before


def restore_sys_hidden(data, role_key):
    """恢复该角色所有已隐藏的系统记录，并记录恢复时间戳供多端云同步解除旧隐藏。"""
    book = (data.get("books") or {}).get(str(role_key)) if isinstance(data, dict) else None
    if not isinstance(book, dict):
        return 0
    n = len(book.get("sys_hidden") or [])
    book["sys_hidden"] = []
    book["sys_hidden_at"] = {}
    book["sys_hidden_cleared_at"] = time.time()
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
              name="", server="", src=""):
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
    s = str(src or "").strip()
    if s:
        entry["src"] = s
    if isinstance(book.get("deleted_ids"), dict):
        book["deleted_ids"].pop(entry["id"], None)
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
        e["updated_at"] = time.time()
        if isinstance(book.get("deleted_ids"), dict):
            book["deleted_ids"].pop(str(entry_id), None)
        book["entries"].sort(key=lambda x: (x["date"], x["ts"], x["id"]))
        return True
    return False


def delete_entry(data, role_key, entry_id):
    """删一笔并记录删除墓碑（供多端云同步传播删除，防止旧记录复活）；找不到返回 False。"""
    book = (data.get("books") or {}).get(str(role_key))
    if not isinstance(book, dict):
        return False
    arr = book.get("entries") or []
    eid = str(entry_id)
    for i, e in enumerate(arr):
        if str(e.get("id")) == eid:
            del arr[i]
            dels = book.setdefault("deleted_ids", {})
            if isinstance(dels, dict):
                dels[eid] = time.time()
            return True
    return False


def restore_entry(data, role_key, entry):
    """撤销删除：按原 ID 恢复记录，并刷新 updated_at 以覆盖云端旧墓碑。"""
    ce = _clean_entry(entry)
    if ce is None:
        return None
    book = ensure_role(data, role_key)
    now = time.time()
    ce["updated_at"] = max(now, float(ce.get("updated_at") or 0) + 1e-3)
    arr = book.setdefault("entries", [])
    arr[:] = [x for x in arr if str(x.get("id")) != ce["id"]]
    arr.append(ce)
    arr.sort(key=lambda x: (x["date"], x["ts"], x["id"]))
    if isinstance(book.get("deleted_ids"), dict):
        book["deleted_ids"].pop(ce["id"], None)
    return ce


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


_ROOM_AUCTION_RE = re.compile(
    r"\[([^\[\]]+?)\]花费\[([^\[\]]+?)\](?:帮\[([^\[\]]+?)\])?购买了\[([^\[\]]+?)\]"
)
_ROOM_AMOUNT_RE = re.compile(r"(\d+)\s*(金砖|砖|金|银|铜)")


def parse_room_auction_copper(amount_text):
    """解析拍团金额文本（如 1000金 / 2金砖 / 1金砖8000金 / 500金50银20铜）为整型铜数。"""
    s = str(amount_text or "").strip()
    if not s:
        return 0
    total = 0
    found = False
    for num_s, unit in _ROOM_AMOUNT_RE.findall(s):
        n = int(num_s)
        found = True
        if unit in ("金砖", "砖"):
            total += n * 10000 * 10000
        elif unit == "金":
            total += n * 10000
        elif unit == "银":
            total += n * 100
        elif unit == "铜":
            total += n
    if not found or total <= 0:
        return 0
    return total


def parse_room_auction_text(text):
    """解析茗伊 MSG_ROOM 拍团成交文本，返回 (buyer_full, copper, target_full, item_name) 或 None。"""
    m = _ROOM_AUCTION_RE.search(str(text or ""))
    if not m:
        return None
    buyer = m.group(1).strip()
    copper = parse_room_auction_copper(m.group(2))
    target = (m.group(3) or "").strip()
    item_name = m.group(4).strip()
    if not buyer or not item_name or copper <= 0:
        return None
    return buyer, copper, target, item_name


def _split_role_name_server(raw):
    s = str(raw or "").strip()
    if not s:
        return "", ""
    if "·" in s:
        left, right = s.split("·", 1)
        return left.split("@", 1)[0].strip(), right.strip()
    return s.split("@", 1)[0].strip(), ""


def room_buyer_matches_role(buyer_full, role_name, role_server=""):
    """判断拍团购买者是否为指定角色（支持 `角色名·区服` 与 `名@原服·区服`）。"""
    b_base, b_srv = _split_role_name_server(buyer_full)
    r_base, r_srv = _split_role_name_server(role_name)
    if not r_base or b_base != r_base:
        return False
    srv_want = str(role_server or r_srv or "").strip()
    if srv_want and b_srv and b_srv != srv_want:
        return False
    return True


def load_room_auction_entries(
    guid, start, end, role_name="", role_server="",
    client_root="", overrides=None, hidden=None,
):
    """读取本机茗伊聊天库 [start, end] 区间内 MSG_ROOM 自己拍装备成交的支出记录。"""
    import glob
    import hashlib
    import money_source_infer

    guid = str(guid or "").strip()
    role_name = str(role_name or "").strip()
    p0, p1 = parse_date(start), parse_date(end)
    if not guid or not role_name or p0 is None or p1 is None:
        return []
    data_root = _resolve_mydata_root(client_root)
    if not data_root:
        return []
    lo = int(time.mktime((p0[0], p0[1], p0[2], 0, 0, 0, 0, 0, -1)))
    hi = int(time.mktime((p1[0], p1[1], p1[2], 0, 0, 0, 0, 0, -1))) + 86400
    pat = os.path.join(data_root, "%s@*" % guid, "userdata", "chat_log", "chatlog*.db")
    shards = money_source_infer.files_for_range(pat, lo, hi, all_shards=False)
    if not shards:
        return []
    ov_map = overrides if isinstance(overrides, dict) else {}
    hd_set = set(hidden) if hidden else set()
    out = []
    seen_seq = {}
    for db_path in shards:
        con, tmp = money_source_infer._open_ro(db_path)
        if con is None:
            continue
        try:
            cols = [r[1] for r in con.execute("PRAGMA table_info(ChatLog)")]
            if "type" in cols:
                rows = con.execute(
                    "SELECT time, COALESCE(text,''), COALESCE(msg,'') FROM ChatLog "
                    "WHERE type='MSG_ROOM' AND time>=? AND time<? "
                    "AND text LIKE '%花费[%' AND text LIKE '%购买了[%' "
                    "ORDER BY time",
                    (lo, hi),
                ).fetchall()
            else:
                raw_rows = con.execute(
                    "SELECT time, COALESCE(text,''), COALESCE(msg,'') FROM ChatLog "
                    "WHERE time>=? AND time<? "
                    "AND text LIKE '%花费[%' AND text LIKE '%购买了[%' "
                    "ORDER BY time",
                    (lo, hi),
                ).fetchall()
                rows = [
                    (t, tx, mg) for t, tx, mg in raw_rows
                    if money_source_infer._legacy_type(mg) == "MSG_ROOM"
                ]
        except Exception:
            rows = []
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
        for t, tx, _mg in rows:
            parsed = parse_room_auction_text(tx)
            if not parsed:
                continue
            buyer, copper, target, item_name = parsed
            if not room_buyer_matches_role(buyer, role_name, role_server):
                continue
            base_sig = "%d|%d|%s" % (int(t), int(copper), item_name)
            seq = seen_seq.get(base_sig, 0)
            seen_seq[base_sig] = seq + 1
            sid = "room:" + hashlib.md5(("%s|%d" % (base_sig, seq)).encode("utf-8")).hexdigest()[:12]
            if sid in hd_set:
                continue
            ds = time.strftime("%Y-%m-%d", time.localtime(int(t)))
            hm = time.strftime("%H:%M", time.localtime(int(t)))
            if sid in ov_map and str(ov_map[sid]).strip():
                note = str(ov_map[sid]).strip()
            elif target:
                note = "%s 拍团(代拍)：%s" % (hm, item_name)
            else:
                note = "%s 拍团：%s" % (hm, item_name)
            tip = "茗伊房间频道自动识别（%s）" % (
                ("帮[%s]代拍" % target) if target else "拍团成交"
            )
            out.append({
                "id": sid,
                "date": ds,
                "kind": "out",
                "copper": int(copper),
                "note": note,
                "tip": tip,
                "ts": float(t),
                "system": True,
            })
    return out


def load_system_entries(
    guid, start, end, client_root="", overrides=None, hidden=None,
    role_name="", role_server="",
):
    """读取本机茗伊聊天库 [start, end] 区间内的 MSG_MONEY 系统入账及 MSG_ROOM 拍团支出。"""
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
    out = []
    if events:
        inferred = money_source_infer.infer_all(events, ctx_rows, window=8, gap=20)
        ov_map = overrides if isinstance(overrides, dict) else {}
        hd_set = set(hidden) if hidden else set()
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
    if str(role_name or "").strip():
        out.extend(load_room_auction_entries(
            guid, start, end,
            role_name=role_name, role_server=role_server,
            client_root=client_root, overrides=overrides, hidden=hidden,
        ))
    return out


def dedup_system_entries(manual_entries, sys_entries, cross_day_sec=7200):
    """按同方向、同日/跨零点(±cross_day_sec)及精确/整金宽容规则，一对一剔除已被手动/监控记录覆盖的系统记录。"""
    if not manual_entries or not sys_entries:
        return list(sys_entries or [])
    manual_norm = []
    for m_idx, me in enumerate(manual_entries):
        m_kind = "out" if str(me.get("kind") or "") == "out" else "in"
        m_c = int(me.get("copper") or 0)
        if m_c <= 0:
            continue
        m_date = str(me.get("date") or "")
        try:
            m_ts = float(me.get("ts") or 0.0)
        except (TypeError, ValueError):
            m_ts = 0.0
        manual_norm.append((m_idx, m_kind, m_date, m_ts, m_c))
    if not manual_norm:
        return list(sys_entries)

    candidates = []
    for s_idx, se in enumerate(sys_entries):
        s_kind = "out" if str(se.get("kind") or "") == "out" else "in"
        s_c = int(se.get("copper") or 0)
        if s_c <= 0:
            continue
        s_date = str(se.get("date") or "")
        try:
            s_ts = float(se.get("ts") or 0.0)
        except (TypeError, ValueError):
            s_ts = 0.0
        for m_idx, m_kind, m_date, m_ts, m_c in manual_norm:
            if m_kind != s_kind:
                continue
            same_day = bool(m_date and s_date and m_date == s_date)
            has_ts = (m_ts > 0.0 and s_ts > 0.0)
            time_diff = abs(m_ts - s_ts) if has_ts else 86400.0
            if not same_day and not (has_ts and time_diff <= cross_day_sec):
                continue
            if m_c == s_c:
                tier = 0
            elif (
                m_c >= 10000
                and m_c % 10000 == 0
                and (
                    (s_c // 10000 == m_c // 10000)
                    or (abs(s_c - m_c) < 10000 and int(round(s_c / 10000.0)) * 10000 == m_c)
                )
            ):
                tier = 1
            else:
                continue
            same_day_pen = 0 if same_day else 1
            candidates.append((tier, same_day_pen, time_diff, abs(m_c - s_c), m_idx, s_idx))

    if not candidates:
        return list(sys_entries)

    candidates.sort()
    used_m = set()
    used_s = set()
    for _, _, _, _, m_idx, s_idx in candidates:
        if m_idx in used_m or s_idx in used_s:
            continue
        used_m.add(m_idx)
        used_s.add(s_idx)

    return [se for s_idx, se in enumerate(sys_entries) if s_idx not in used_s]



def split_copper(copper):
    """铜 → (金砖, 金, 银, 铜) 四段（不带符号，按绝对值拆）。"""
    v = abs(int(round(copper or 0)))
    g, rem = divmod(v, 10000)
    s, c = divmod(rem, 100)
    b, g = divmod(g, 10000)
    return b, g, s, c
