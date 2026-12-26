# -*- coding: utf-8 -*-
"""奇遇触发时间的社区补源（jx3mm.net）。

只在用户主动点「同步触发时间」且本机没有 JX3API 令牌时调用：
按服务器 + 角色名查社区公开流水，出来哪些奇遇就补哪些时间。

设计约束（2026-12-10 实测修正）：
  · 接口 GET /home/qyinfo，参数 m=1,R=区,S=服,n=角色名,t=奇遇名,csrf=时间戳
  · 前端 isearch.js 的 m 恒为 1，不是页码；按角色名一次就返回该角色全部记录
    （实测「萤惑守心/破阵子」一次返回 33 条，含 2017 年的老奇遇）
  · 所以**不要逐个奇遇再查一遍**：那只会制造几十次请求，且受 40 条上限拖累
  · 同名跨服必须带 R+S；但老记录 region 用历史别名「双线一区」，要归一化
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


def region_norm(s):
    """区名归一化：双线一区/双线区 → 双线区，电信二区 → 电信区。

    社区库里 2023 年以前的记录用「双线一区」，现在下拉选的是「双线区」，
    精确字符串比较会把老奇遇全部漏掉（2026-12-10 实测漏 17 条）。
    """
    s = str(s or "").strip()
    for d in "一二三四五六七八九":
        s = s.replace(d, "")
    return s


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

    def __init__(self, progress=None, max_lookup=None):
        self.progress = progress
        self.max_lookup = max_lookup   # 兼容旧调用；现在不再逐个奇遇查，忽略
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

    def _accept(self, row, region, server, role):
        """只认角色名、服务器都精确一致的记录，防止同名跨服串号。

        区名做归一化比较：社区老数据里的「双线一区」等价于现在的「双线区」。
        """
        if str(row.get("name") or "") != role:
            return False
        if server and str(row.get("server") or "") != server:
            return False
        r = str(row.get("region") or "")
        if region and r and region_norm(r) != region_norm(region):
            return False
        try:
            ts = int(row.get("time") or 0)
        except (TypeError, ValueError):
            return False
        return ts > 0

    def run(self, role, server, names=None):
        """按服务器 + 角色名查一次流水，出来哪些奇遇就补哪些时间。

        names 只用于命中缓存和进度提示，**不再**用来逐个奇遇发请求。
        返回 {奇遇名: 时间戳}（只含本次新取到的）。
        """
        role = str(role or "").strip()
        region, srv = server_region(server)
        want = set(str(x or "").strip() for x in (names or []) if str(x or "").strip())
        if not role:
            return {}

        def report(done, total, note=""):
            if self.progress:
                try:
                    self.progress(done, total, note)
                except Exception:
                    pass

        # 1) 缓存先摘出来：这些奇遇不必再等网络
        for nm in want:
            c = self.cache.get(_key(region, srv, role, nm))
            if isinstance(c, dict) and int(c.get("time") or 0) > 0:
                self.result[nm] = {"time": int(c["time"]),
                                   "server": c.get("server") or srv,
                                   "region": c.get("region") or region}

        report(0, 1, "读取社区事件流水…")

        # 2) 一次角色流水就够了：社区前端 m 恒为 1，没有分页。
        #    老奇遇（2017~2023）也在同一批返回里，别再逐奇遇精确查。
        rows = self._get({"n": role, "R": region, "S": srv})
        if rows is not None:
            for r in rows:
                if not self._accept(r, region, srv, role):
                    continue
                nm = str(r.get("serendipity") or "")
                ts = int(r["time"])
                prev = self.result.get(nm)
                if prev and prev["time"] >= ts:
                    continue
                self.result[nm] = {"time": ts, "server": r.get("server") or srv,
                                   "region": r.get("region") or region}

        report(1, 1, "社区返回 %d 个触发时间" % len(self.result))

        # 3) 新的写回缓存
        for nm, v in self.result.items():
            k = _key(region, srv, role, nm)
            if k not in self.cache:
                self.cache[k] = {
                    "time": v["time"], "server": v["server"],
                    "region": v["region"], "at": int(time.time())}
                self._dirty = True
        if self._dirty:
            save_cache(self.cache)

        return dict((nm, v["time"]) for nm, v in self.result.items())
