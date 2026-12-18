"""推栏 App 原生「名剑大会战绩」接口（2026-11-29 抓包 + JS bundle 逆向）。

接口（POST / JSON，签名与凭据复用 tuilan_rank）：
  /{prefix}/mine/performance/indicator  {role_id,zone,server}        → 场次/胜率/评分/13 项战斗指标
  /{prefix}/mine/performance/kungfu     {global_role_id}             → 关键技能（图标/次数/准确率）
  /{prefix}/mine/match/history          {global_role_id,size,cursor} → 最近比赛（胜负/段位/MMR 变化）
  /{prefix}/mine/performance/home-page  {person_id}                  → 总览（可选，返回当前绑定角色）

prefix 由 zone + pvpType 经 /conf/server-mapping 查表得到：
  双线区 3V3 = https://m.pvp.xoyo.com/3d；电信区 = /3c；5V5 = /5d …
global_role_id（SK01-…）从 indicator 的 role_info 里拿。
"""

import gzip
import http.client
import json
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import tuilan_rank as T

# 保护 /conf/server-mapping 首次拉取：避免并发线程读到未填完的空表
_PREFIX_LOCK = threading.Lock()

# 名剑大会接口：统一走标准 HTTPS 直连（无任何 SNI 伪造/绕过分支）。
_DIRECT_OPENER = None
_SSL_CTX = None
_SSL_LOCK = threading.Lock()
_TLS_CONNS = threading.local()


def _ssl_ctx():
    """模块级复用唯一 SSLContext，避免每次请求重复枚举 Windows 根证书库。"""
    global _SSL_CTX
    if _SSL_CTX is None:
        with _SSL_LOCK:
            if _SSL_CTX is None:
                _SSL_CTX = ssl.create_default_context()
    return _SSL_CTX


def _direct_opener():
    """复用直连 opener：build_opener 每次新建 SSLContext+枚举根证书，还造环垃圾。"""
    global _DIRECT_OPENER
    if _DIRECT_OPENER is None:
        _DIRECT_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _DIRECT_OPENER


def _keepalive_post(url, raw, hdrs, timeout=12):
    """线程本地 HTTPS Keep-Alive 复用：连续翻几十页只做一次 TCP+TLS 握手。"""
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'https' or not u.hostname:
        return None
    host = u.hostname
    port = u.port or 443
    req_path = u.path + (('?' + u.query) if u.query else '')
    conns = getattr(_TLS_CONNS, 'map', None)
    if conns is None:
        conns = {}
        _TLS_CONNS.map = conns
    key = (host, port)
    post_hdrs = dict(hdrs)
    post_hdrs['Connection'] = 'keep-alive'
    post_hdrs['Content-Length'] = str(len(raw))

    for attempt in range(2):
        conn = conns.get(key)
        if conn is None:
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout, context=_ssl_ctx())
            conns[key] = conn
        else:
            conn.timeout = timeout
            if conn.sock is not None:
                try:
                    conn.sock.settimeout(timeout)
                except OSError:
                    pass
        try:
            conn.request('POST', req_path, body=raw, headers=post_hdrs)
            resp = conn.getresponse()
            data = resp.read()
            if 300 <= resp.status < 400:
                # 重定向交回 urllib 处理
                try:
                    conn.close()
                except Exception:
                    pass
                conns.pop(key, None)
                return None
            if resp.status >= 400:
                raise urllib.error.HTTPError(
                    url, resp.status, resp.reason, resp.headers, None)
            if (resp.getheader('Connection') or '').lower() == 'close':
                try:
                    conn.close()
                except Exception:
                    pass
                conns.pop(key, None)
            return data
        except (http.client.HTTPException, ConnectionResetError,
                BrokenPipeError, ConnectionAbortedError):
            try:
                conn.close()
            except Exception:
                pass
            conns.pop(key, None)
            if attempt == 0:
                continue
            raise
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            conns.pop(key, None)
            raise
    return None


def _post_json(url, params, timeout=12):
    """推栏 JSON POST：标准直连 + 线程内 Keep-Alive 复用（显式绕过系统代理）。"""
    payload = dict(params or {})
    payload.setdefault('ts', T.make_ts())
    body = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    raw = body.encode('utf-8')
    hdrs = T.load_headers()
    hdrs.pop('Content-Length', None)
    hdrs['X-Sk'] = T.sign_body(body)

    def unzip(data):
        if data[:2] == b'\x1f\x8b':
            return gzip.decompress(data)
        return data

    data = _keepalive_post(url, raw, hdrs, timeout=timeout)
    if data is None:
        req = urllib.request.Request(url, data=raw, headers=hdrs, method='POST')
        with _direct_opener().open(req, timeout=timeout) as resp:
            data = resp.read()
    txt = unzip(data).decode('utf-8', 'replace')
    return json.loads(txt)


def fetch_bytes(url, timeout=8):
    """抓名剑大会静态资源（技能图标）：标准直连。"""
    def _unzip(data):
        return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with _direct_opener().open(req, timeout=timeout) as resp:
        return _unzip(resp.read())


def _prefix_cache_data():
    cached = getattr(T, '_jjc_prefix_cache', None)
    if cached and cached[0]:
        return cached[0]
    with _PREFIX_LOCK:
        cached = getattr(T, '_jjc_prefix_cache', None)
        if cached and cached[0]:
            return cached[0]
        m = {}
        try:
            j = _post_json(T.BASE + '/conf/server-mapping', {}, timeout=15)
            for x in ((j.get('data') or {}).get('mine') or []):
                try:
                    pt = int(x.get('MatchType'))
                except (TypeError, ValueError):
                    continue
                m[(str(x.get('Name') or ''), pt)] = str(x.get('Value') or '').rstrip('/')
        except Exception:
            pass
        # 仅当拉到非空映射时才缓存；首次偶发网络失败不锁死成空表，下次调用可自动重试
        if m:
            T._jjc_prefix_cache = [m]
        return m


def prefix_for(zone, pvp_type=3):
    """返回带协议的前缀，如 https://m.pvp.xoyo.com/3d。"""
    m = _prefix_cache_data()
    for key in ((zone, pvp_type), ('双线区', pvp_type), ('电信区', pvp_type)):
        if key in m:
            return m[key]
    # 兜底：双线区 3V3 = /3d
    z = (pvp_type if pvp_type in (2, 3, 5) else 3)
    side = 'd' if not zone or '双线' in zone or '无界' in zone else 'c'
    return '%s/%d%s' % (T.BASE, z, side)


def _post(prefix, path, params, timeout=12):
    """完整 URL POST；沿用 tuilan_rank 的 X-Sk 签名与 token。"""
    return _post_json(prefix + path, params, timeout=timeout)


def indicator(role_id, zone, server, pvp_type=3):
    """总览 + 13 项战斗指标。返回 data dict（metrics/performance/role_info）。"""
    j = _post(prefix_for(zone, pvp_type), '/mine/performance/indicator',
              dict(role_id=str(role_id), zone=zone, server=server))
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    return j.get('data') or {}


def kungfu(global_role_id, zone, pvp_type=3):
    """关键技能列表：[{name,kungfu,skills:[{name,icon,times,accuracy,...}]}]"""
    j = _post(prefix_for(zone, pvp_type), '/mine/performance/kungfu',
              dict(global_role_id=global_role_id))
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    return j.get('data') or []


def match_history(global_role_id, zone, pvp_type=3, size=10, cursor=0):
    """最近比赛：{cursor,size,total,more,data:[{won,mvp,mmr,total_mmr,...}]}"""
    j = _post(prefix_for(zone, pvp_type), '/mine/match/history',
              dict(global_role_id=global_role_id, size=size, cursor=cursor))
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    d = j.get('data')
    if isinstance(d, list):           # 服务端有时直接给列表
        return dict(data=d, total=len(d), cursor=0, more=False)
    return d or {}


def iter_pages(path, base_params, page_size=20, max_pages=100, stop_check=None):
    """按 cursor 逐页流式产出比赛批次（每页去重后立刻 yield），支持外部随时中断。

    实测 /mine/match/history 与 /mine/match/person-history 都是 cursor 语义：
    cursor=0/20/40… 每次给 page_size 条；末尾不足 page_size 或 more=False 即到底。
    若首页即返回错误码（如 token 失效），不再静默吞掉而是抛 RuntimeError。
    """
    seen = set()
    got_any = False
    ps = max(1, int(page_size))
    cursor = int(base_params.get('cursor') or 0)
    misses = 0
    last_err = ''
    for _ in range(max(1, int(max_pages))):
        if stop_check is not None and stop_check():
            return
        p = dict(base_params)
        p['size'] = ps
        p['cursor'] = int(cursor)
        j = _post_json(path, p, timeout=20)
        if stop_check is not None and stop_check():
            return
        if j.get('code') != 0:
            last_err = '%s: %s' % (j.get('code'), j.get('msg'))
            misses += 1
            if not got_any:
                if misses >= 2:
                    raise RuntimeError(last_err)
                time.sleep(0.2)
                continue
            cursor += ps
            if misses >= 3:
                break
            time.sleep(0.15)
            continue
        d = j.get('data')
        rows = d if isinstance(d, list) else ((d or {}).get('data') or [])
        if not isinstance(rows, list) or not rows:
            if not got_any:
                break
            if isinstance(d, dict) and d.get('more') is False:
                break
            misses += 1
            cursor += ps
            if misses >= 2:
                break
            time.sleep(0.1)
            continue
        misses = 0
        batch = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            mid = r.get('match_id') or r.get('id')
            key = str(mid) if mid else ('%s-%s' % (cursor, len(seen)))
            if key in seen:
                continue
            seen.add(key)
            batch.append(r)
        if batch:
            got_any = True
            yield batch
        if isinstance(d, dict) and d.get('more') is False:
            break
        if len(rows) < ps and not (isinstance(d, dict) and d.get('more') is True):
            break
        nxt = (d or {}).get('cursor') if isinstance(d, dict) else None
        try:
            next_cur = int(nxt) if nxt is not None else cursor + len(rows)
        except (TypeError, ValueError):
            next_cur = cursor + len(rows)
        if next_cur <= cursor:
            if not batch:
                break
            next_cur = cursor + len(rows)
        cursor = next_cur


def _all_pages(path, base_params, page_size=20, max_pages=100, stop_check=None):
    """按 cursor 翻页取全量比赛列表（复用 iter_pages）。"""
    out = []
    for batch in iter_pages(path, base_params, page_size=page_size,
                            max_pages=max_pages, stop_check=stop_check):
        out.extend(batch)
    return out


def match_history_all(global_role_id, zone='双线区', pvp_type=3, page_size=20):
    """自己的全部最近比赛（推栏 App 就是按 cursor 一页页拉完后展示）。"""
    gid = str(global_role_id or '').strip()
    if not gid:
        return []
    return _all_pages(prefix_for(zone, pvp_type) + '/mine/match/history',
                      {'global_role_id': gid}, page_size=page_size)


def person_home(person_id):
    """他人主页：拿 role_id / zone / server，才能再取全量战绩指标。"""
    j = T._post('/mine/performance/home-page',
                {'person_id': str(person_id or '')}, timeout=15)
    if j.get('code') != 0:
        return {}
    return j.get('data') or {}


def role_indicator(role_id, zone, server):
    """他人全量战绩指标：{indicator:[{metrics:[{win_count,total_count,...}],
    performance:{mmr,win_count,total_count,...}}]}。推栏「他的战绩」统计卡就是它。"""
    j = T._post('/role/indicator',
                {'role_id': str(role_id or ''), 'zone': zone, 'server': server},
                timeout=15)
    if j.get('code') != 0:
        return {}
    return j.get('data') or {}


def person_summary(person_id, pvp_type=3):
    """他人完整场次/胜场/胜率/MMR：优先 /role/indicator，按模式匹配。"""
    home = person_home(person_id)
    ri = home.get('role_info') or {}
    data = role_indicator(ri.get('role_id'), ri.get('zone') or '',
                          ri.get('server') or '') if ri else {}
    want = int(pvp_type or 3)
    picked = None
    for blk in (data.get('indicator') or []):
        for mt in (blk.get('metrics') or []):
            pt = mt.get('pvp_type')
            try:
                pt = int(pt)
            except (TypeError, ValueError):
                pt = 0
            if pt == want:
                picked = mt
                break
        if picked is not None:
            break
    if picked is None:
        # 没精确匹配就取总场次最多的那项，至少不会把 20 场当全部
        cands = [m for b in (data.get('indicator') or [])
                 for m in (b.get('metrics') or [])]
        if cands:
            picked = max(cands, key=lambda m: int(m.get('total_count') or 0))
    perf = (picked or {}).get('performance') or {}
    total = int(perf.get('total_count') or (picked or {}).get('total_count') or 0)
    wins = int(perf.get('win_count') or (picked or {}).get('win_count') or 0)
    rate = int(round(wins * 100.0 / total)) if total else 0
    return {'home': home, 'role_info': ri, 'indicator': picked,
            'total': total, 'wins': wins, 'rate': rate,
            'mmr': int(perf.get('mmr') or 0),
            'grade': perf.get('grade') or 0,
            'ranking': perf.get('ranking') or ''}


def match_detail(match_id, zone='双线区', pvp_type=3):
    """单场详情（推栏「综合统计」页数据源）。

    2026-12-02 从 mumu 推栏 App 的 RN bundle 逆向确认：
      接口 /mine/match/detail，参数名必须是 match_id（**整数**，不是 matchId！
      用 matchId 服务端会把错参当时间解析，报 `unknown time zone Asia/Shanghai`）。
    返回 data：{match_id, match_time, basic_info:{start_time,duration,map,type,grade},
                team1:{won,team_name,players_info:[...]}, team2:{...}, videos, Hidden}
    players_info 每项含 role_name/kungfu/total_count/win_count/win_rate/score/
                ranking(周排名百分比)/equip_score/metrics(13项)/armors 等。
    """
    j = _post(prefix_for(zone, pvp_type), '/mine/match/detail',
              dict(match_id=int(match_id)), timeout=15)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    return j.get('data') or {}


def match_replay(match_id, zone='双线区', pvp_type=3):
    """单场回放数据（推栏「图文回放」页数据源）。

    参数同 match_detail（match_id 整数）。返回 data：
      {match_duration, replay:[{ts(ms),skillId,skillName,casterId,targetId},...],
       skill_cate:[[类别名,"技能id,技能id,..."],...],
       players:[{role_id,global_role_id,role_name,kungfu_name,team,
                 attack_trend:[30点],treat_trend:[30点]},...]}
    replay 是技能事件流，players 的 trend 是伤害/治疗累计曲线（画图用）。
    """
    j = _post(prefix_for(zone, pvp_type), '/mine/match/replay',
              dict(match_id=int(match_id)), timeout=15)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    return j.get('data') or {}


def person_history(person_id, zone='双线区', pvp_type=3, size=10, cursor=0):
    """查看其他玩家的比赛记录（推栏「点进对手 → 他的战绩」）。

    参数 person_id（比赛详情 players_info 里拿到的 32 位 hex）。
    cursor 必须显式传：服务端靠它翻页，不传永远只有第一页 20 场。
    """
    j = _post(prefix_for(zone, pvp_type), '/mine/match/person-history',
              dict(person_id=str(person_id), size=int(size), cursor=int(cursor)),
              timeout=15)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    d = j.get('data')
    if isinstance(d, list):
        return dict(data=d, total=len(d), cursor=0, more=False)
    return d or {}


def person_history_iter(person_id, zone='双线区', pvp_type=3, page_size=20,
                        stop_check=None):
    """流式逐页产出他人比赛（首屏 0.3s 出前 20 场，后续后台增量补全，支持关窗即停）。"""
    pid = str(person_id or '').strip()
    if not pid:
        return
    for batch in iter_pages(prefix_for(zone, pvp_type) + '/mine/match/person-history',
                            {'person_id': pid}, page_size=page_size,
                            stop_check=stop_check):
        yield batch


def person_history_all(person_id, zone='双线区', pvp_type=3, page_size=20,
                       stop_check=None):
    """他人全部比赛（推栏能翻到几百场，旧版只取首页 20 场）。"""
    pid = str(person_id or '').strip()
    if not pid:
        return []
    return _all_pages(prefix_for(zone, pvp_type) + '/mine/match/person-history',
                      {'person_id': pid}, page_size=page_size,
                      stop_check=stop_check)


def badge_rank(global_role_id, role_id, zone, server):
    """徽章接口取 3V3 段位名（零段/十二段…），失败返回 ''。"""
    try:
        j = T._post('/badge/get-role-badge-data',
                    dict(zone=zone, server=server, game_role_id=str(role_id),
                         game_global_role_id=global_role_id), timeout=10)
        for x in ((j.get('data') or {}).get('badge_data') or []):
            if '段位' in str(x.get('name') or ''):
                return str(x.get('value') or '')
    except Exception:
        pass
    return ''


def fetch_all(role_id, zone, server, pvp_type=3, matches=10):
    """一次拿全：总览/指标/技能/最近比赛。角色没数据时 metrics 为空。"""
    ind = indicator(role_id, zone, server, pvp_type)
    info = ind.get('role_info') or {}
    gid = info.get('global_role_id') or ''
    if gid:
        # 拿到 global_role_id 后，技能 / 全部最近比赛 / 徽章段位互不依赖，并发拉取缩短等待
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_skills = pool.submit(kungfu, gid, zone, pvp_type)
            f_hist = pool.submit(match_history_all, gid, zone, pvp_type, 20)
            f_rank = pool.submit(badge_rank, gid, role_id, zone, server)
            skills = f_skills.result()
            hist_rows = f_hist.result()
            rank_name = f_rank.result()
    else:
        skills, hist_rows, rank_name = [], [], ''
    hist = {'data': hist_rows, 'total': len(hist_rows), 'cursor': len(hist_rows),
            'more': False}
    return dict(role_info=info, indicator=ind, skills=skills,
                history=hist, rank_name=rank_name)


# ── 名剑大会排行榜（2026-12-16 从推栏 RN bundle 逆向）──────────────────
# bundle 模块 4301（接口封装）/ 4300（上分榜）/ 4310（个人榜）/ 4311（战队榜）：
#   /mine/arena/time-tag            {type:'role'|'corp'}  → {week,month,defaultWeek}
#   /mine/arena/top200              {typeName,tag,heiMaBang} → 个人榜 / 上分榜
#   /mine/arena/top200corp          {typeName,tag}        → 战队榜
#   /mine/arena/find-role-gid       {...,globalId}        → 我的个人名次
#   /mine/arena/find-self-corp-info {typeName,tag,globalId} → 我的战队名次
# 全部复用 tuilan_rank 的 X-Sk 签名 + 标准 HTTPS 直连，不花 JX3API 额度。


def arena_time_tag(zone, pvp_type=3, kind='role'):
    """周/月可选标签：{week:[50,51], month:[11,12], defaultWeek:51}。"""
    j = _post(prefix_for(zone, pvp_type), '/mine/arena/time-tag',
              {'type': 'corp' if kind == 'corp' else 'role'}, timeout=15)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    return j.get('data') or {}


def arena_top(zone, pvp_type=3, tab='person', type_name='week', tag=51, limit=1000):
    """榜单列表。tab: heima(上分) / person(个人) / team(战队)。

    每项字段：个人榜 rankNum/score/winRate/upNum/personInfo{force,forceIcon,
    server,zone,roleName,person{avatarUrl,medalUrl,nickName}}；
    战队榜 corpsId/corpName/zone/server/score/rankNum/upNum/winRate/
    win_count/total_count。
    """
    team = (tab == 'team')
    path = '/mine/arena/top200corp' if team else '/mine/arena/top200'
    p = {'typeName': 'month' if type_name == 'month' else 'week', 'tag': int(tag)}
    if not team:
        p['heiMaBang'] = (tab == 'heima')
    j = _post(prefix_for(zone, pvp_type), path, p, timeout=20)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    data = j.get('data') or []
    # 抓包实测：这个接口一次就给 1000 名（个人榜 / 上分榜 / 战队榜都一样，
    # 额外传 size/page/cursor 也不改变结果），不是 endpoint 名字里的 200。
    return list(data)[:max(1, int(limit))] if isinstance(data, list) else []


def arena_my_rank(zone, pvp_type=3, tab='person', type_name='week', tag=51,
                  global_id=''):
    """我的名次；没打过/未上榜时服务端返回空 data（或 code 非 0）→ None。"""
    gid = str(global_id or '').strip()
    if not gid:
        return None
    team = (tab == 'team')
    path = ('/mine/arena/find-self-corp-info' if team
            else '/mine/arena/find-role-gid')
    p = {'typeName': 'month' if type_name == 'month' else 'week',
         'tag': int(tag), 'globalId': gid}
    if not team:
        p['heiMaBang'] = (tab == 'heima')
    j = _post(prefix_for(zone, pvp_type), path, p, timeout=15)
    if j.get('code') != 0:
        return None
    d = j.get('data')
    return d if isinstance(d, dict) and d else None


if __name__ == '__main__':
    r = fetch_all('5213677', '双线区', '破阵子', 3)
    info = r['role_info']
    print('角色', info.get('name'), info.get('force'), info.get('zone'), info.get('server'))
    for m in (r['indicator'].get('metrics') or []):
        p = r['indicator'].get('performance') or {}
        print('总览 场次=%s 胜=%s MMR=%s MVP=%s' %
              (m.get('total_count'), m.get('win_count'), p.get('mmr'), m.get('mvp_count')))
        print('指标', [(x.get('name'), round(float(x.get('value') or 0), 2), x.get('grade'))
                       for x in (m.get('items') or [])[:5]])
    print('技能条目', len(r['skills']), '比赛', len((r['history'].get('data') or [])))
    # 单场详情 / 回放 / 对手战绩（2026-12-02 新增）
    hist = (r['history'].get('data') or [])
    if hist:
        mid = hist[0].get('match_id')
        try:
            det = match_detail(mid)
            print('详情', mid, '队伍',
                  [(det.get(t) or {}).get('team_name') for t in ('team1', 'team2')])
            rep = match_replay(mid)
            print('回放 技能事件', len(rep.get('replay') or []),
                  '角色曲线', len(rep.get('players') or []))
            pl = ((det.get('team2') or {}).get('players_info') or [None])[0]
            if pl:
                ph = person_history(pl.get('person_id'), size=5)
                print('对手战绩', pl.get('role_name'), '共', ph.get('total'))
        except Exception as e:
            print('详情接口:', type(e).__name__, str(e)[:80])
