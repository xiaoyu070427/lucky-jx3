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

import tuilan_rank as T

# zoneName → {pvp_type: url prefix}，抓包时 /conf/server-mapping 的 mine 表
_PREFIX_CACHE = {}

# 名剑大会接口：统一走标准 HTTPS 直连（无任何 SNI 伪造/绕过分支）。
_DIRECT_OPENER = None


def _direct_opener():
    """复用直连 opener：build_opener 每次新建 SSLContext+枚举根证书，还造环垃圾。"""
    global _DIRECT_OPENER
    if _DIRECT_OPENER is None:
        import urllib.request
        _DIRECT_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _DIRECT_OPENER


def _post_json(url, params, timeout=12):
    """推栏 JSON POST：标准直连（显式绕过系统代理，和 pvp_badge 一致）。"""
    import gzip
    import json
    import urllib.request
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
    req = urllib.request.Request(url, data=raw, headers=hdrs, method='POST')
    with _direct_opener().open(req, timeout=timeout) as resp:
        txt = unzip(resp.read()).decode('utf-8', 'replace')
    return json.loads(txt)


def fetch_bytes(url, timeout=8):
    """抓名剑大会静态资源（技能图标）：标准直连。"""
    import gzip
    import urllib.request
    def _unzip(data):
        return gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with _direct_opener().open(req, timeout=timeout) as resp:
        return _unzip(resp.read())


def _prefix_cache_data():
    if not hasattr(T, '_jjc_prefix_cache'):
        T._jjc_prefix_cache = [None]
    if T._jjc_prefix_cache[0] is None:
        T._jjc_prefix_cache[0] = {}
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
        T._jjc_prefix_cache[0] = m
    return T._jjc_prefix_cache[0]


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


def person_history(person_id, zone='双线区', pvp_type=3, size=10):
    """查看其他玩家的比赛记录（推栏「点进对手 → 他的战绩」）。

    参数 person_id（比赛详情 players_info 里拿到的 32 位 hex）。
    返回结构同 match_history（{data:[...],total,cursor,more}），size 控制条数。
    """
    j = _post(prefix_for(zone, pvp_type), '/mine/match/person-history',
              dict(person_id=str(person_id), size=int(size)), timeout=15)
    if j.get('code') != 0:
        raise RuntimeError('%s: %s' % (j.get('code'), j.get('msg')))
    d = j.get('data')
    if isinstance(d, list):
        return dict(data=d, total=len(d), cursor=0, more=False)
    return d or {}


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
    skills = kungfu(gid, zone, pvp_type) if gid else []
    hist = match_history(gid, zone, pvp_type, size=matches) if gid else {}
    rank_name = badge_rank(gid, role_id, zone, server) if gid else ''
    return dict(role_info=info, indicator=ind, skills=skills,
                history=hist, rank_name=rank_name)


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
