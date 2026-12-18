"""推栏 App 原生「资历排行榜」接口（2026-11-29 抓包逆向）。

签名：X-Sk = HMAC-SHA256(SIGN_KEY, body + SIGN_SALT)
  SIGN_KEY / SIGN_SALT 出自 libkey_provider.so 的
  Java_..._getSignatureKey / getSignatureSalt 两个 JNI 函数。
ts 格式：UTC 的 yyyyMMddHHmmssSSS（17 位），不是 Unix 毫秒。
凭据：榜单只依赖 token。其他用户没抓过包也能用——token 取自软件已有的
      config.json(jx3api_ticket)，或启动时从作者 GitHub 仓库拉的默认 ticket，
      与角色页「用默认 ticket」是同一份凭据；抓包文件仅作离线兜底。
网络：统一走标准 HTTPS 直连（无任何 SNI 伪造/绕过分支）。
"""

import base64
import gzip
import hashlib
import hmac
import json
import os
import urllib.request
from datetime import datetime, timezone

SIGN_KEY = 'MaYoaMQ3zpWJFWtN9mqJqKpHrkdFwLd9DDlFWk2NnVR1mChVRI6THVe6KsCnhpoR'
SIGN_SALT = '@#?.#@'
HOST = 'm.pvp.xoyo.com'
BASE = 'https://' + HOST
_HEADERS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'jcl_data', 'tuilan_headers.json')

RANK_PATH = '/user/list-jx3-topn-roles-info'
SELF_PATH = '/user/get-jx3-topn-self-info'
FORCE_PATH = '/force/list'
SERVER_PATH = '/msgr-http/get-jx3-server-list'
VERSION_PATH = '/force/game-versions'

def make_ts():
    return datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')[:17]


def sign_body(body):
    """body: str。返回 X-Sk。"""
    return hmac.new(SIGN_KEY.encode('utf-8'),
                    (body + SIGN_SALT).encode('utf-8'),
                    hashlib.sha256).hexdigest()


# ── 凭据：默认 ticket（和角色页共用的那份） ──────────────────
DEFAULT_TICKET_URLS = (
    'https://raw.githubusercontent.com/xiaoyu070427/lucky-jx3/main/ticket.txt',
    'https://cdn.jsdelivr.net/gh/xiaoyu070427/lucky-jx3@main/ticket.txt',
)
_TICKET_PASS = '7dcgLE3Uu3TgJkqlhaOgXYklJSkBRMq3'
_TICKET_MAGIC = 'JX3E1.'
_TICKET_SALT = b'jx3-toolbox/ticket/v1'
_TICKET_ITER = 200000
_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
       '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')
_token_cache = {'v': None}          # None=未取；''=取过但没有
_DIRECT_OPENER = None
_TICKET_OPENERS = None
_HEADERS_CACHE = {}                 # path -> (mtime_ns, size, extra_dict)


def _direct_opener():
    """m.pvp.xoyo.com 统一走标准 HTTPS 直连（绕过系统代理，与 jjc_rank / 主程序一致）。"""
    global _DIRECT_OPENER
    if _DIRECT_OPENER is None:
        _DIRECT_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _DIRECT_OPENER


def _ticket_openers():
    """拉 GitHub / jsDelivr 默认票：系统代理优先，失败回退直连，模块级复用。"""
    global _TICKET_OPENERS
    if _TICKET_OPENERS is None:
        _TICKET_OPENERS = (
            urllib.request.build_opener(),
            _direct_opener(),
        )
    return _TICKET_OPENERS


def _ticket_decrypt(text):
    t = str(text or '').strip()
    if not t.startswith(_TICKET_MAGIC):
        return t
    body = t[len(_TICKET_MAGIC):]
    body += '=' * (-len(body) % 4)
    blob = base64.urlsafe_b64decode(body)
    if len(blob) < 48:
        raise RuntimeError('ticket 密文长度不对')
    nonce, ct, tag = blob[:16], blob[16:-32], blob[-32:]
    dk = hashlib.pbkdf2_hmac('sha256', _TICKET_PASS.encode(),
                             _TICKET_SALT, _TICKET_ITER, dklen=64)
    k_enc, k_mac = dk[:32], dk[32:]
    if not hmac.compare_digest(hmac.new(k_mac, nonce + ct, hashlib.sha256).digest(), tag):
        raise RuntimeError('ticket 解密失败：口令与服务端不一致')
    out = bytearray()
    i = 0
    while len(out) < len(ct):
        out += hmac.new(k_enc, nonce + i.to_bytes(4, 'big'), hashlib.sha256).digest()
        i += 1
    return bytes(a ^ b for a, b in zip(ct, out)).decode('utf-8')


def _default_ticket():
    """从作者 GitHub 拉默认 ticket（密文解密），失败返回 ''。"""
    for url in DEFAULT_TICKET_URLS:
        for op in _ticket_openers():
            try:
                req = urllib.request.Request(
                    url, headers={'User-Agent': _UA, 'Cache-Control': 'no-cache'})
                with op.open(req, timeout=12) as r:
                    txt = r.read().decode('utf-8', 'replace').strip()
                tk = _ticket_decrypt(txt).splitlines()[0].strip() if txt else ''
                if len(tk) >= 20:
                    return tk
            except Exception:
                continue
    return ''


def resolve_token():
    """token 优先级：config.json → 作者默认票 → 抓包文件兜底。带缓存。"""
    if _token_cache['v'] is not None:
        return _token_cache['v']
    token = ''
    # 1) 软件自己的配置（角色页存下来的 ticket，用户可换成自己的）
    try:
        cfg = os.path.join(os.environ.get('APPDATA', ''), 'JX3KeyMover', 'config.json')
        with open(cfg, encoding='utf-8') as f:
            token = str((json.load(f) or {}).get('jx3api_ticket') or '').strip()
    except Exception:
        pass
    # 2) 作者 GitHub 默认票（没抓过包的新用户走这条）
    if len(token) < 20:
        token = _default_ticket()
    # 3) 抓包文件兜底（离线且没配置时）
    if len(token) < 20:
        try:
            with open(_HEADERS_FILE, encoding='utf-8') as f:
                token = str((json.load(f) or {}).get('token') or '').strip()
        except Exception:
            pass
    _token_cache['v'] = token
    return token


def reset_token_cache():
    """换票后手动失效，下次请求重新取。"""
    _token_cache['v'] = None


def load_headers(path=None):
    """基础请求头 + 注入 token。榜单只认 token，其余字段是伪装成 App 用的。"""
    h = {
        'accept': 'application/json', 'platform': 'android', 'gamename': 'jx3',
        'fromsys': 'APP', 'clientkey': '1', 'cache-control': 'no-cache',
        'apiversion': '3', 'sign': 'true',
        'Content-Type': 'application/json', 'Accept-Encoding': 'gzip',
        'User-Agent': 'okhttp/3.12.2',
    }
    p = path or _HEADERS_FILE
    try:                              # 抓包文件里的非凭据字段（deviceid 等）按 mtime 缓存
        st = os.stat(p)
        sig = (st.st_mtime_ns, st.st_size)
        cached = _HEADERS_CACHE.get(p)
        if cached and cached[0] == sig:
            extra = cached[1]
        else:
            with open(p, encoding='utf-8') as f:
                extra = json.load(f) or {}
            if not isinstance(extra, dict):
                extra = {}
            _HEADERS_CACHE[p] = (sig, extra)
        for k in ('deviceid',):
            if extra.get(k):
                h[k] = extra[k]
    except Exception:
        pass
    h['token'] = resolve_token()
    return h


def _post(path, params, headers=None, timeout=20):
    """推栏 JSON POST：标准直连（模块级直连 opener，与 jjc_rank 策略一致）。"""
    payload = dict(params or {})
    payload.setdefault('ts', make_ts())
    body = json.dumps(payload, ensure_ascii=False,
                      separators=(',', ':')).encode('utf-8')
    hdrs = dict(headers if headers is not None else load_headers())
    hdrs.pop('Content-Length', None)
    hdrs['X-Sk'] = sign_body(body.decode('utf-8'))
    req = urllib.request.Request(BASE + path, data=body, headers=hdrs,
                                 method='POST')
    with _direct_opener().open(req, timeout=timeout) as resp:
        raw = resp.read()
    if raw[:2] == b'\x1f\x8b':
        raw = gzip.decompress(raw)
    return json.loads(raw.decode('utf-8', 'replace'))


def fetch_rank(cursor=0, size=50, game_version=0, zone_name='', server_name='',
               force_id=-1, headers=None, ts=None, timeout=12):
    """返回 (roles, next_cursor)。roles 每项含 Value(资历)/roleName/forceId 等。"""
    p = dict(cursor=cursor, size=size, gameVersion=game_version,
             zoneName=zone_name, serverName=server_name, forceId=force_id)
    if ts is not None:
        p['ts'] = ts
    j = _post(RANK_PATH, p, headers, timeout=timeout)
    code = j.get('code')
    # -100 = 没有更多了（cursor 越过榜单末尾 1000），当空页处理
    if code == -100:
        return [], None
    if code != 0:
        raise RuntimeError('%s: %s' % (code, j.get('msg')))
    data = j.get('data') or {}
    return data.get('roles') or [], data.get('cursor')


def self_rank(game_version=0, zone_name='', server_name='', force_id=-1, headers=None):
    """查自己在该榜单的名次；未上榜时服务端返回 code=-101303。"""
    return _post(SELF_PATH, dict(gameVersion=game_version, zoneName=zone_name,
                                 serverName=server_name, forceId=force_id), headers)


def force_list(headers=None):
    return _post(FORCE_PATH, {}, headers).get('data') or []


def server_list(headers=None):
    return _post(SERVER_PATH, {}, headers).get('data') or []


def game_versions(headers=None):
    return _post(VERSION_PATH, {}, headers).get('data') or []


if __name__ == '__main__':
    for label, kw in [
        ('全服', {}),
        ('段氏', dict(force_id=22)),
        ('梦江南', dict(zone_name='电信区', server_name='梦江南')),
    ]:
        roles, cur = fetch_rank(size=5, **kw)
        print(label, 'cursor=', cur,
              [(r.get('roleName'), r.get('Value')) for r in roles[:5]])
