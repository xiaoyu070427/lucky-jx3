# -*- coding: utf-8 -*-
"""奇遇触发时间的社区补源（jx3mm.net）。

只在用户主动点「同步触发时间」且本机没有 JX3API 令牌时调用：
按角色名 + 区服 + 奇遇名查公开的奇遇事件流水，补本机缺失的 time。

设计约束（2026-12-05 实测）：
  · 接口 GET /home/qyinfo，参数 m=1,R=区,S=服,t=分类,u=奇遇名,n=角色名,csrf=时间戳
  · 单次最多返回 40 条；t/u 过滤生效；同名跨服必须带 R+S，否则串号
  · 短时连续查询会被限流超时，所以内置 1.5s 间隔 + 失败退避
  · 结果是众包上报（report_name 恒为空），只作兜底，不覆盖 JX3API 值

纯标准库，可在 QThread 里直接调用，不碰 Qt。
"""

import json
import os
import time
import urllib.parse
import urllib.request

BASE = "https://www.jx3mm.net/home/qyinfo"
CACHE_NAME = "qiyu_time_community.json"
MIN_INTERVAL = 1.5          # 两次请求的最小间隔（秒），低于此值实测会超时
MAX_LOOKUP = 40             # 单次同步最多精确查询多少个奇遇，防止跑太久
TIMEOUT = 12

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

# 首页 JS 里硬编码的区服表，用来把「破阵子」反查成「双线区」
REGION_SERVERS = {
    "电信区": ("长安城", "龙争虎斗", "蝶恋花", "剑胆琴心", "幽月轮",
             "乾坤一掷", "斗转星移", "唯我独尊", "梦江南", "绝代天骄", "九天"),
    "双线区": ("破阵子", "天鹅坪", "飞龙在天", "青梅煮酒"),
    "无界区": ("万象长安", "山海相逢", "有人赴约", "眉间雪"),
}


def server_region(server):
    """服务器名 → (区, 服)。已是「区/服」或从属关系不明的原样返回。"""
    s = str(server or "").strip()
    for region, servers in REGION_SERVERS.items():
        if s == region:
            return region, ""
        if s in servers:
            return region, s
    if "/" in s:
        a, b = s.split("/", 1)
        return a.strip(), b.strip()
    return "", s


def _cache_path():
    d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"),
                     "JX3KeyMover")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, CACHE_NAME)


def load_cache():
    try:
        with open(_cache_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_cache(cache):
    try:
        with open(_cache_path(), "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass


def _key(region, server, role, name):
    return "|".join((region or "", server or "", role or "", name or ""))


class Lookup:
    """一次同步会话。线程内 new 一个，用完读 result/errors/calls。"""

    def __init__(self, progress=None, max_lookup=MAX_LOOKUP):
        self.progress = progress
        self.max_lookup = max_lookup   # 0 = 只拉一次流水，不做逐个精确查
        self.result = {}       # 奇遇名 → {time, server, region}
        self.errors = []
        self.calls = 0
        self.cache = load_cache()
        self._dirty = False
        self._last = 0.0
        self._stop = False

    def stop(self):
        self._stop = True

    def _get(self, params):
        """带限频的 GET，返回 result 列表；失败返回 None 并记录。"""
        if self._stop:
            return None
        gap = time.time() - self._last
        if gap < MIN_INTERVAL:
            time.sleep(MIN_INTERVAL - gap)
        payload = {"m": 1, "csrf": int(time.time() * 1000)}
        payload.update(params)
        url = BASE + "?" + urllib.parse.urlencode(payload)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            self.calls += 1
            self._last = time.time()
            rows = data.get("result") or []
            return rows if isinstance(rows, list) else []
        except Exception as e:
            self.calls += 1
            self._last = time.time()
            self.errors.append("%s：%s" % (params.get("u") or "流水", e))
            # 被限流时退避，避免后续请求全部失败
            time.sleep(MIN_INTERVAL * 2)
            return None

    def _accept(self, row, region, server, role, want):
        """只认角色名、区服都精确一致的记录，防止同名跨服串号。"""
        if str(row.get("name") or "") != role:
            return False
        if server and str(row.get("server") or "") != server:
            return False
        if region and str(row.get("region") or "") != region:
            return False
        nm = str(row.get("serendipity") or "")
        if nm not in want:
            return False
        try:
            ts = int(row.get("time") or 0)
        except (TypeError, ValueError):
            return False
        return ts > 0

    def run(self, role, server, names):
        """补时间。names 为缺时间的奇遇名列表。

        先按角色名拉一次流水（命中大部分，且只花 1 次请求），
        剩下的按奇遇名精确查，每个最多 MAX_LOOKUP 个。
        返回 {奇遇名: 时间戳}（只含本次新查到的）。
        """
        role = str(role or "").strip()
        region, srv = server_region(server)
        want = set(str(x or "").strip() for x in names if str(x or "").strip())
        if not role or not want:
            return {}

        # 1) 缓存先摘出来：命中就不发请求
        todo = set()
        for nm in want:
            c = self.cache.get(_key(region, srv, role, nm))
            if isinstance(c, dict) and int(c.get("time") or 0) > 0:
                self.result[nm] = {"time": int(c["time"]),
                                   "server": c.get("server") or srv,
                                   "region": c.get("region") or region}
            else:
                todo.add(nm)
        if not todo:
            return {}

        def report(done, total, note=""):
            if self.progress:
                try:
                    self.progress(done, total, note)
                except Exception:
                    pass

        report(0, len(todo), "读取社区事件流水…")

        # 2) 一次拉角色流水（最多 40 条，时间倒序）
        rows = self._get({"n": role, "R": region, "S": srv})
        if rows is not None:
            for r in rows:
                if not self._accept(r, region, srv, role, todo):
                    continue
                nm = r["serendipity"]
                ts = int(r["time"])
                prev = self.result.get(nm)
                if prev and prev["time"] >= ts:
                    continue
                self.result[nm] = {"time": ts, "server": r.get("server") or srv,
                                   "region": r.get("region") or region}
                todo.discard(nm)

        # 3) 剩余精确的按奇遇名查（u 过滤生效，可绕过 40 条上限）
        ordered = sorted(todo)[:self.max_lookup]
        for i, nm in enumerate(ordered, 1):
            rows = self._get({"n": role, "R": region, "S": srv, "u": nm})
            if rows is None:
                continue
            best = None
            for r in rows:
                if not self._accept(r, region, srv, role, {nm}):
                    continue
                ts = int(r["time"])
                if best is None or ts > best[0]:
                    best = (ts, r.get("server") or srv, r.get("region") or region)
            if best:
                self.result[nm] = {"time": best[0], "server": best[1],
                                   "region": best[2]}
                todo.discard(nm)
            report(i, len(ordered), "查询 %s" % nm)
            if self._stop:
                break

        # 4) 新的写回缓存
        for nm, v in self.result.items():
            if _key(region, srv, role, nm) not in self.cache:
                self.cache[_key(region, srv, role, nm)] = {
                    "time": v["time"], "server": v["server"],
                    "region": v["region"], "at": int(time.time())}
                self._dirty = True
        if self._dirty:
            save_cache(self.cache)

        return dict((nm, v["time"]) for nm, v in self.result.items())
