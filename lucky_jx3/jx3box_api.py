# -*- coding: utf-8 -*-
"""
魔盒（jx3box）数据通路 —— 自研实现，纯标准库，不引入任何第三方依赖。

    ┌──────────────────┐  CDP(WebSocket)   ┌──────────────┐
    │ 本机 Edge / Chrome│ ◄───────────────► │   _WS 客户端  │
    └──────────────────┘ Storage.getCookies └──────────────┘
                                                     │ token
                                                     ▼
                                 team / next2 / node 三个接口域名

为什么不去读浏览器的 Cookies 数据库：Chromium 127+ 给 Cookie 加了 App-Bound
加密，解密要调用浏览器自己的 COM 服务，比走 CDP 麻烦得多。CDP 只要浏览器开着
调试端口，一条 Storage.getCookies 就能拿到 HttpOnly 的 token（document.cookie
和油猴脚本都读不到它）。

两个必须注意的坑：
1. 调试端口一定要配独立的 --user-data-dir。Chromium 136+ 在复用已有用户目录时
   会直接丢弃 --remote-debugging-port，表现为端口永远连不上。
2. 同一个域名下可能残留多条同名 token（换账号、重复登录都会产生）。只取"最长
   的那条"会拿到已作废的旧 token，必须按过期时间优先排序。

Token 只保存在本机 %APPDATA%\\JX3KeyMover\\box_token.json，不上传任何服务器。
"""

from __future__ import annotations

import base64
import html as _html
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# ── 接口地址 ────────────────────────────────────────
BOX_HOME = "https://www.jx3box.com/"
BOX_LOGIN = "https://www.jx3box.com/account/login"
# 成就百科（游戏里点成就的「攻略」就跳这里）
# 常规：/cj/{一级分类 Sub}/{分组 Detail}
# 五甲：/cj/top_five/{Sub}/{Detail}
WIKI_ACH = "https://www.jx3box.com/cj/{path}"
API_ROLES = "https://team.jx3box.com/api/team/my-game-roles"
API_DONE = "https://next2.jx3box.com/api/next2/user-achievements"
API_MENUS = "https://node.jx3box.com/achievement/menus"
API_LIST = "https://node.jx3box.com/achievement/list"
# 全量点数表（13020 条，比 /achievement/list 的 8498 条多）：value 是
# [点数, general, ?]，general 0=绝版 1=常规 2=五甲 3=特殊。
# 资历宝典「分类总览」的四张卡就是按这个表的 general 分的：
#   常规 = general 1 且在列表里，隐藏 = general 1 但不在列表里且点数>0，
#   五甲 = general 2 且在列表里，绝版 = general 0
API_POINTS = "https://node.jx3box.com/v2/achievement/points"
# 单条成就明细。列表接口只吐 Visible=true 的 8498 条，隐藏成就（含计数型子成就）
# 一条都不在里面，但这些成就的点数游戏里算进资历，只能靠这条接口补
API_ACH_ONE = "https://node.jx3box.com/achievement/{aid}"
# 成就攻略（玩家写的 wiki 正文）。按 (Sub, Detail) 分组返回，组里每条成就带 post
API_HELPER = "https://cms.jx3box.com/api/cms/helper/achievements/{sub}/{detail}"
# 按成就 ID 直接取攻略。分组接口只覆盖有 Detail 的成就，剩下约 1000 条
# （Detail 为空，客户端归类到「其它」）只能走这个，网页 /cj/view/{id} 用的就是它
API_WIKI_POST = "https://cms.jx3box.com/api/cms/wiki/post/type/achievement/source/{aid}"
# 资历宝典（/pvx/achievements）的成就难度评分：独立的 CMS 库，免登录、不花 JX3API 额度
API_DIFF_DIMS = "https://cms.jx3box.com/api/cms/pvx/wiki_achievement_difficulty/dimensions"
API_DIFF_LIST = "https://cms.jx3box.com/api/cms/pvx/wiki_achievement_difficulty/achievements"

# 魔盒桌面端固定的授权后缀，与网页端 JWT 直接当 Bearer 不同
AUTH_SUFFIX = ":next common request"
USER_AGENT = "JX3BoxViewer/1.0"

BROWSER_CANDIDATES = [
    (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "Edge"),
    (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe", "Edge"),
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "Chrome"),
    (r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe", "Chrome"),
    (os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"), "Chrome"),
]


class BoxError(Exception):
    """数据通路上的任何可预期失败（浏览器没起来 / 没登录 / 接口异常）"""


# ════════════════════════════════════════════════════
#  本机路径
# ════════════════════════════════════════════════════
def data_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / "JX3KeyMover"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path.home()
    return d


def token_file() -> Path:
    return data_dir() / "box_token.json"


def _profile_name_file() -> Path:
    return data_dir() / "box_profile_name.txt"


def _cleanup_old_profiles(keep_name: str):
    """顺手清理之前被锁住而轮换留下的旧 box_profile_* 目录（删不掉就跳过）。"""
    root = data_dir()
    try:
        for p in root.iterdir():
            if p.is_dir() and p.name != keep_name and (
                p.name == "box_profile" or p.name.startswith("box_profile_")
            ):
                try:
                    shutil.rmtree(p)
                except OSError:
                    pass
    except OSError:
        pass


def profile_dir() -> Path:
    name = "box_profile"
    try:
        nf = _profile_name_file()
        if nf.is_file():
            s = nf.read_text(encoding="utf-8").strip()
            if s and "/" not in s and "\\" not in s and ".." not in s:
                name = s
    except OSError:
        pass
    d = data_dir() / name
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def session_file() -> Path:
    """记录浏览器调试端口，让多个进程（界面/命令行）复用同一个窗口"""
    return data_dir() / "box_session.json"


def _save_session(port: int):
    try:
        session_file().write_text(json.dumps({"port": int(port), "at": int(time.time())}), "utf-8")
    except Exception:
        pass


def _load_session() -> int:
    try:
        obj = json.loads(session_file().read_text("utf-8"))
        return int(obj.get("port") or 0)
    except Exception:
        return 0


def load_token() -> str:
    try:
        obj = json.loads(token_file().read_text("utf-8"))
        return str(obj.get("token") or "")
    except Exception:
        return ""


def save_token(token: str):
    try:
        token_file().write_text(
            json.dumps({"token": token, "saved_at": int(time.time())}, ensure_ascii=False),
            "utf-8")
    except Exception:
        pass


def role_token_file() -> Path:
    """角色 → 它们所属魔盒账号的 token（多账号切号后仍能补各自的成就）"""
    return data_dir() / "box_role_tokens.json"


def load_role_tokens() -> dict:
    """{jx3id: token}：每个角色记住自己账号的登录态。

    魔盒的已同步成就接口是按 token 账号隔离的，角色墙却会合并多个账号的角色；
    只留最后一个账号的 token 会让旧账号角色查成空。这里为每个角色单独存一份，
    切换账号时 reset_for_switch 只清当前 token，不动这张表。
    """
    try:
        obj = json.loads(role_token_file().read_text("utf-8"))
        return {str(k): str(v) for k, v in (obj or {}).items()
                if str(k) and str(v)}
    except Exception:
        return {}


def save_role_token(jx3id: str, token: str):
    """记下某个角色属于哪个账号；token 为空则删除该条"""
    jid = str(jx3id or "")
    if not jid:
        return
    m = load_role_tokens()
    if token:
        m[jid] = str(token)
    else:
        m.pop(jid, None)
    try:
        role_token_file().write_text(
            json.dumps(m, ensure_ascii=False), "utf-8")
    except Exception:
        pass


# ════════════════════════════════════════════════════
#  浏览器
# ════════════════════════════════════════════════════
def find_browser():
    """返回 (可执行文件路径, 名称)；找不到就抛 BoxError"""
    for path, name in BROWSER_CANDIDATES:
        if path and os.path.isfile(path):
            return path, name
    raise BoxError("没找到 Edge 或 Chrome，无法自动获取登录状态")


def _free_port(start=9222, tries=40) -> int:
    for p in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise BoxError("本机没有可用的调试端口")


def _local_opener():
    """本地 CDP 请求复用同一个直连 opener（别每请求 build_opener 造 SSL 上下文和环）。"""
    global _LOCAL_OPENER
    if _LOCAL_OPENER is None:
        _LOCAL_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler({}))
    return _LOCAL_OPENER


_LOCAL_OPENER = None


def _local_json(port: int, path: str, timeout=4.0):
    """访问 CDP 的 HTTP 端点（/json/version、/json/list）。本地地址禁用系统代理"""
    opener = _local_opener()
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with opener.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        raise BoxError(f"调试端口未就绪：{e}")


class Browser:
    """拉起一个带调试端口的独立配置浏览器"""

    def __init__(self, port: int = 0):
        self.port = port or _free_port()
        self.proc = None
        self.name = ""

    def start(self, url: str = BOX_HOME, wait=20.0):
        exe, self.name = find_browser()
        args = [
            exe,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={profile_dir()}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
            url,
        ]
        # 必须脱离父进程：否则本程序一退出，浏览器跟着被杀，登录态就白等了
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            self.proc = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=flags)
        except OSError as e:
            raise BoxError(f"浏览器启动失败：{e}")
        _save_session(self.port)

        t0 = time.time()
        while time.time() - t0 < wait:
            try:
                info = _local_json(self.port, "/json/version", timeout=2.0)
                if info.get("webSocketDebuggerUrl"):
                    return self
            except BoxError:
                pass
            time.sleep(0.35)
        raise BoxError("浏览器没有打开调试端口（可能被安全软件拦了）")

    def version(self):
        return _local_json(self.port, "/json/version")

    def targets(self):
        try:
            return _local_json(self.port, "/json/list", timeout=3.0)
        except BoxError:
            return []

    def alive(self) -> bool:
        try:
            self.version()
            return True
        except BoxError:
            return False

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass


def attach(port: int) -> "Browser":
    """复用已经在跑的调试端口（用户自己开着的浏览器）"""
    b = Browser(port)
    info = b.version()
    if not info.get("webSocketDebuggerUrl"):
        raise BoxError("调试端口没有可用的 WebSocket 地址")
    return b


def ensure_browser(url: str = BOX_HOME):
    """有活着的调试端口就复用，没有才新开一个。
    返回 (Browser, 是否本次新开)。"""
    port = _load_session()
    if port:
        try:
            return attach(port), False
        except BoxError:
            pass
    b = Browser()
    b.start(url)
    return b, True


def reset_for_switch():
    """切换账号：彻底清掉旧登录态，避免浏览器已登录魔盒或文件锁把旧账号带回来。

    1) 若当前调试浏览器仍在运行，先通过 CDP 主动清空全部 Cookie 与 jx3box.com
       的本地存储（localStorage / IndexedDB / Cache），再发送 Browser.close 退出；
    2) 删除整个独立 profile 目录；若 Windows 上仍有残留浏览器进程锁住目录导致删不掉，
       自动轮换到一个全新的 box_profile_<ts> 目录，100% 保证不会复用旧登录态；
    3) 删掉 token 与 session 文件（不动 box_role_tokens.json，旧角色各自令牌保留）。
    """
    port = _load_session()
    if port:
        try:
            info = _local_json(port, "/json/version", timeout=3.0)
            ws = _ws_connect(info["webSocketDebuggerUrl"], timeout=5.0)
            try:
                # 1) 主动清 Cookie 和魔盒站点存储，防止浏览器没退干净时旧登录态残留
                for method, params in (
                    ("Storage.clearCookies", {}),
                    ("Network.clearBrowserCookies", {}),
                    ("Storage.clearDataForOrigin",
                     {"origin": "https://www.jx3box.com", "storageTypes": "all"}),
                ):
                    try:
                        ws.call(method, params, timeout=3.0)
                    except Exception:
                        pass
                ws.call("Browser.close", {}, timeout=5.0)
            except Exception:
                pass
            try:
                ws.sock.close()
            except Exception:
                pass
        except Exception:
            pass
        # 等浏览器进程退出，Windows 上要放开 profile 里的文件锁
        time.sleep(1.2)
    # 尝试删掉旧 profile；若仍被进程锁住，直接轮换到全新空目录，绝不复用脏目录
    d = profile_dir()
    removed = False
    for _ in range(3):
        try:
            if d.exists():
                shutil.rmtree(d)
            removed = not d.exists()
            if removed:
                break
        except OSError:
            time.sleep(0.5)
    if not removed:
        fresh_name = f"box_profile_{int(time.time() * 1000)}"
        try:
            _profile_name_file().write_text(fresh_name, encoding="utf-8")
        except OSError:
            pass
        _cleanup_old_profiles(fresh_name)
    else:
        _cleanup_old_profiles(d.name)
    try:
        token_file().unlink(missing_ok=True)
    except OSError:
        pass
    try:
        session_file().unlink(missing_ok=True)
    except OSError:
        pass


# ════════════════════════════════════════════════════
#  手写 WebSocket（RFC 6455 客户端，只做 CDP 需要的最小集）
# ════════════════════════════════════════════════════
class _WS:
    def __init__(self, sock: socket.socket, leftover: bytes = b""):
        self.sock = sock
        self.buf = leftover
        self._id = 0

    # ── 底层收发 ──
    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            try:
                chunk = self.sock.recv(max(8192, n - len(self.buf)))
            except socket.timeout:
                raise BoxError("CDP 响应超时")
            if not chunk:
                raise BoxError("CDP 连接被关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _frame(self, opcode: int, payload: bytes):
        head = bytearray([0x80 | opcode])
        n = len(payload)
        if n < 126:
            head.append(0x80 | n)
        elif n < 65536:
            head.append(0x80 | 126)
            head += struct.pack(">H", n)
        else:
            head.append(0x80 | 127)
            head += struct.pack(">Q", n)
        mask = os.urandom(4)
        head += mask
        # 客户端发出的帧必须加掩码，否则服务端按协议直接断开
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(head) + masked)

    def _read_frame(self):
        b0, b1 = self._take(2)
        fin, opcode = bool(b0 & 0x80), b0 & 0x0F
        masked = bool(b1 & 0x80)
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._take(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._take(8))[0]
        key = self._take(4) if masked else b""
        data = self._take(n) if n else b""
        if masked and data:
            data = bytes(x ^ key[i & 3] for i, x in enumerate(data))
        return fin, opcode, data

    def send_text(self, text: str):
        self._frame(0x1, text.encode("utf-8"))

    def recv_text(self) -> str:
        chunks = []
        while True:
            fin, op, data = self._read_frame()
            if op == 0x9:                       # ping → 立刻回 pong
                self._frame(0xA, data)
                continue
            if op == 0xA:                       # pong，忽略
                continue
            if op == 0x8:                       # close
                raise BoxError("CDP 会话已关闭")
            chunks.append(data)
            if fin:
                break
        return b"".join(chunks).decode("utf-8", "replace")

    def call(self, method: str, params=None, timeout=8.0) -> dict:
        self._id += 1
        mid = self._id
        self.sock.settimeout(timeout)
        self.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            obj = json.loads(self.recv_text())
            if obj.get("id") != mid:
                continue                        # 事件通知，跳过
            if "error" in obj:
                raise BoxError(f"{method} 失败：{obj['error'].get('message')}")
            return obj.get("result") or {}
        raise BoxError(f"{method} 没有返回")


def _ws_connect(ws_url: str, timeout=10.0) -> _WS:
    """ws://127.0.0.1:port/devtools/page/XXX → 握手后的 _WS"""
    parsed = urllib.parse.urlsplit(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path + (("?" + parsed.query) if parsed.query else "")

    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode())

    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise BoxError("WebSocket 握手被拒绝")
        buf += chunk
        if len(buf) > 65536:
            raise BoxError("WebSocket 握手响应异常")
    head, _, rest = buf.partition(b"\r\n\r\n")
    if b" 101 " not in head.split(b"\r\n")[0] + b" ":
        raise BoxError("调试端口拒绝了 WebSocket 握手")
    return _WS(sock, rest)


def _cookies_via_browser(port: int) -> list:
    """browser 级 target：一次拿到全部 Cookie"""
    info = _local_json(port, "/json/version")
    ws = _ws_connect(info["webSocketDebuggerUrl"])
    try:
        res = ws.call("Storage.getCookies", {}, timeout=8.0)
        return res.get("cookies") or []
    finally:
        try:
            ws.sock.close()
        except Exception:
            pass


def _cookies_via_page(port: int) -> list:
    """退化路径：page 级 target 只能按 URL 取"""
    for t in _local_json(port, "/json/list"):
        if not isinstance(t, dict):
            continue
        if t.get("type") != "page" or not t.get("webSocketDebuggerUrl"):
            continue
        try:
            ws = _ws_connect(t["webSocketDebuggerUrl"])
        except BoxError:
            continue
        try:
            ws.call("Network.enable", {}, timeout=6.0)
            res = ws.call("Network.getCookies",
                          {"urls": [BOX_HOME, "https://next2.jx3box.com/"]}, timeout=6.0)
            return res.get("cookies") or []
        except BoxError:
            continue
        finally:
            try:
                ws.sock.close()
            except Exception:
                pass
    return []


def read_cookies(port: int) -> list:
    try:
        cookies = _cookies_via_browser(port)
    except BoxError:
        cookies = []
    if not cookies:
        cookies = _cookies_via_page(port)
    if not cookies:
        raise BoxError("读不到浏览器 Cookie，确认浏览器已打开魔盒页面")
    return cookies


def pick_token(cookies: list) -> str:
    """同名 token 可能有多条，按 过期时间 → 值长度 排序取第一条"""
    items = []
    for c in cookies:
        if not isinstance(c, dict):
            continue
        if c.get("name") != "token":
            continue
        if "jx3box.com" not in str(c.get("domain") or ""):
            continue
        val = str(c.get("value") or "")
        if not val:
            continue
        exp = c.get("expires")
        try:
            exp = float(exp) if exp is not None else 0.0
        except (TypeError, ValueError):
            exp = 0.0
        if exp < 0:                 # -1 = 会话 Cookie，排最后
            exp = 0.0
        items.append((exp, len(val), val))
    if not items:
        return ""
    items.sort(reverse=True)
    return items[0][2]


def wait_token(port: int, timeout=180.0, on_tick=None, should_stop=None,
               dead_after=6.0, on_closed=None) -> str:
    """轮询直到拿到 token（等用户在浏览器里登录）

    dead_after：连续多少秒读不到调试端口就认定「浏览器被关了」。原来是数 40 次
    （约 48 秒），用户关窗口后要干等一下才被告知失败；现在两次连接失败（约 10 秒）
    就判定，并交给 on_closed 自动重开。

    on_closed：判定窗口没了之后的补救回调，返回新的调试端口就接着等（用同一份
    配置目录重新拉起浏览器时，Cookie 还在，往往一秒就读到 token）。返回 0 或者
    不传这个回调，就照旧抛错。
    """
    t0 = time.time()
    t_dead = 0.0
    while time.time() - t0 < timeout:
        if should_stop and should_stop():
            return ""
        try:
            tok = pick_token(read_cookies(port))
            t_dead = 0.0
        except BoxError:
            tok = ""
            now = time.time()
            if not t_dead:
                t_dead = now
            elif now - t_dead >= dead_after:
                if on_closed is None:
                    raise BoxError("浏览器窗口已关闭，点「重试连接」再来一次")
                new_port = int(on_closed() or 0)
                if not new_port or new_port == port:
                    # 拿不到新的可用端口（或还是那个死端口）就收手，否则会在这里
                    # 一直重试到超时，用户看到的就是「卡住不动」
                    raise BoxError("浏览器窗口已关闭，点「重试连接」再来一次")
                port, t_dead = new_port, 0.0
        if tok:
            return tok
        if on_tick:
            try:
                on_tick(time.time() - t0)
            except Exception:
                pass
        time.sleep(1.2)
    return ""


# ════════════════════════════════════════════════════
#  业务接口
# ════════════════════════════════════════════════════
def auth_header(token: str) -> str:
    raw = (token + AUTH_SUFFIX).encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode()


def api_get(url: str, token: str, params=None, timeout=25.0, retries=2):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    headers = {
        "User-Agent": USER_AGENT,
        "Authorization": auth_header(token),
        "Accept": "application/json",
    }
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            obj = json.loads(raw.decode("utf-8", "replace"))
            # 这几个接口未登录时也返回 HTTP 200，只能看业务码
            code = obj.get("code") if isinstance(obj, dict) else None
            if code in (401, 403):
                raise BoxError("魔盒登录已失效，需要重新登录")
            if code not in (None, 0, 200):
                raise BoxError(f"接口返回异常：{obj.get('msg') or code}")
            return obj
        except BoxError:
            raise
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (401, 403):
                raise BoxError("魔盒登录已失效，需要重新登录")
            if i >= retries:
                break
        except Exception as e:
            last = e
            if i >= retries:
                break
        time.sleep(0.6 * (i + 1))
    raise BoxError(f"请求失败：{last}")


def my_roles(token: str) -> list:
    """账号下绑定的角色：[{jx3id, name, server, profession, ...}]"""
    obj = api_get(API_ROLES, token, {"page": 1})
    data = obj.get("data") or {}
    roles = data.get("list") if isinstance(data, dict) else data
    if isinstance(roles, dict):
        roles = roles.get("list") or []
    out = []
    for r in roles or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("jx3id") or r.get("id") or "").strip()
        if not rid:
            continue
        out.append({
            "jx3id": rid,
            "name": str(r.get("name") or "").strip(),
            "server": str(r.get("server") or "").strip(),
            "profession": _profession(r),
            # player_id 就是推栏 badge 要的 7~8 位数字 roleId（如 5213677）。
            # 之前只认 JX3API 的 roleId，没填令牌的用户永远拿不到装分/资历；
            # 魔盒在绑定角色时就存了它，免费且随 my_roles 一起回来。
            "roleId": str(r.get("player_id") or r.get("role_id") or "").strip(),
            "raw": r,
        })
    return out


# 魔盒 team/my-game-roles 返回的 `mount` 其实是「门派 School ID」，不是心法 id
# （剑三心法 id 是 10003 这种五位数）。对照表来自魔盒公共数据
# jx3box-data/data/xf/schoolid.json —— 有了它，「只连魔盒、没填票据」的用户
# 也能直接显示门派标签和门派纹章，不用等推栏接口。
SCHOOL_ID_CN = {
    "0": "江湖", "1": "天策", "2": "万花", "3": "纯阳", "4": "七秀",
    "5": "少林", "6": "藏剑", "7": "丐帮", "8": "明教", "9": "五毒",
    "10": "唐门", "18": "苍云", "19": "长歌", "20": "霸刀", "21": "蓬莱",
    "22": "凌雪", "23": "衍天", "24": "药宗", "26": "刀宗", "29": "万灵",
    "38": "段氏", "39": "无相",
}
# 竖版纹章 / 背景图用的是全称
SCHOOL_ALIAS = {"凌雪": "凌雪阁", "衍天": "衍天宗", "万灵": "万灵山庄",
                "江湖": ""}


def _school_cn(sid: str) -> str:
    """门派编号 → 中文名；「江湖」(0) 不算门派，返回空"""
    name = SCHOOL_ID_CN.get(str(sid).strip(), "")
    return SCHOOL_ALIAS.get(name, name)


def _profession(role: dict) -> str:
    # 优先用接口直接给的门派名；没有就拿 mount（门派编号）翻译。
    for k in ("forceName", "profession", "force_name", "school"):
        v = role.get(k)
        if isinstance(v, str) and v.strip():
            v = v.strip()
            return _school_cn(v) if v.isdigit() else v
    for k in ("mount", "school_id", "schoolId"):
        v = role.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, int):
            return _school_cn(str(v))
        if isinstance(v, str) and v.strip().isdigit():
            return _school_cn(v.strip())
    return ""


def done_achievements(token: str, jx3id: str) -> list:
    """该角色已同步到魔盒的成就 id 列表"""
    obj = api_get(API_DONE, token, {"jx3id": str(jx3id)})
    data = obj.get("data") or {}
    raw = data.get("achievements") if isinstance(data, dict) else None
    if not raw:
        return []
    if isinstance(raw, str):
        return [x.strip() for x in raw.split(",") if x.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return []


def achievement_menus(token: str = "", general: int = 1) -> dict:
    """成就分类树（客户端版本）。公开接口，token 可空

    general=1 常规成就那棵树（18 个一级分类，id 1~17/40/41），
    general=2 五甲成就自己另有一棵（10 个一级分类，id 18~28），
    绝版（general=0）没有分类树。
    """
    params = {"client": "std"}
    try:
        g = int(general)
    except (TypeError, ValueError):
        g = 1
    if g != 1:
        params["general"] = g
    obj = api_get(API_MENUS, token, params)
    data = obj.get("data") or {}
    return (data.get("menus") if isinstance(data, dict) else {}) or {}


def achievement_points(token: str = "", client: str = "std") -> dict:
    """全量点数表 → {成就ID: (点数, general)}

    /achievement/list 只吐 8498 条可见成就，绝版（general 0）和隐藏
    （general 1 但不在列表里、点数>0）这两类只能从这张表里认。
    """
    obj = api_get(API_POINTS, token, {"client": client})
    data = obj.get("data") or {}
    raw = data.get("points") if isinstance(data, dict) else {}
    out = {}
    for k, v in (raw or {}).items():
        try:
            aid = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, (list, tuple)):
            try:
                point = int(v[0] or 0)
            except (TypeError, ValueError):
                point = 0
            try:
                gen = int(v[1]) if len(v) > 1 and v[1] is not None else 1
            except (TypeError, ValueError):
                gen = 1
        else:
            try:
                point, gen = int(v or 0), 1
            except (TypeError, ValueError):
                point, gen = 0, 1
        out[aid] = (point, gen)
    return out


def achievement_page(page=1, per=50, token: str = ""):
    """一页成就百科数据，返回 (总数, 列表)

    注意：服务端每页硬上限 50 条，per 传大了也只回 50 条——早先按 per=500
    循环 40 页，只拿到 2000 条就停了，进度会算出个偏低的假数字。
    """
    obj = api_get(API_LIST, token, {"client": "std", "per": per, "page": page})
    data = obj.get("data") or {}
    total = data.get("total")
    items = data.get("achievements") or []
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = 0
    return total, items


PAGE_SIZE = 50


def achievement_all(token: str = "", on_progress=None, stop=None, workers=12):
    """把全部成就拉下来（8498 条约 170 页，串行要一分钟，并发十几秒）

    on_progress(已拿条数, 总数)；stop() 返回 True 时尽快收手。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    total, first = achievement_page(1, PAGE_SIZE, token)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    got = {1: first}
    done_n = [len(first)]
    if on_progress:
        on_progress(done_n[0], total or len(first))

    if pages > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(achievement_page, p, PAGE_SIZE, token): p
                    for p in range(2, pages + 1)}
            for f in as_completed(futs):
                if stop and stop():
                    for x in futs:
                        x.cancel()
                    break
                p = futs[f]
                try:
                    got[p] = f.result()[1]
                except Exception:
                    got[p] = []
                done_n[0] += len(got[p])
                if on_progress:
                    on_progress(done_n[0], total or done_n[0])

    items = []
    for p in range(1, pages + 1):
        items.extend(got.get(p) or [])
    return items


def achievement_detail(aid, token: str = "", timeout: float = 15.0) -> dict:
    """单条成就明细（含隐藏成就 / 计数型子成就）"""
    obj = api_get(API_ACH_ONE.format(aid=aid), token, {"client": "std"},
                  timeout=timeout, retries=1)
    data = obj.get("data") or {}
    return (data.get("achievement") or {}) if isinstance(data, dict) else {}


def _cms_json(url: str, body=None, params=None, timeout=20.0, retries=2):
    """魔盒资历宝典 CMS 接口：GET/POST JSON，无需登录，不带 Authorization"""
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
        "Origin": BOX_HOME.rstrip("/"),
        "Referer": BOX_HOME + "pvx/achievements",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                obj = json.loads(r.read().decode("utf-8", "replace"))
            if isinstance(obj, dict) and obj.get("code") not in (None, 0, 200, "0"):
                raise BoxError(f"CMS 接口返回异常：{obj.get('msg') or obj.get('code')}")
            return obj
        except BoxError:
            raise
        except Exception as e:
            last = e
            if i >= retries:
                break
            time.sleep(0.5 * (i + 1))
    raise BoxError(f"CMS 请求失败：{last}")


def achievement_difficulty_dimensions() -> list:
    """资历宝典的难度维度定义（5 个维度 + 每个分档的中文标签）"""
    obj = _cms_json(API_DIFF_DIMS)
    return (obj.get("data") or []) if isinstance(obj, dict) else []


def achievement_difficulty_page(page=1, per=100) -> dict:
    """一页成就难度评分：返回 {total, per, pages, list}"""
    obj = _cms_json(API_DIFF_LIST, {},
                    {"page": page, "per": per, "client": "std"})
    return (obj.get("data") or {}) if isinstance(obj, dict) else {}


def achievement_difficulty_all(on_progress=None, stop=None, workers=8) -> dict:
    """全量成就难度评分 → {成就ID: {money, time, luck, cost_effectiveness, overall}}

    分页接口每页上限 100 条（7900+ 条约 80 页），并发拉取；个别页失败跳过，
    不影响其余数据。难度分 10~50，配合 dimensions() 的 score_labels 映射成
    「免费 / 白给 / 划算 / 1.0 星」这类文案。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    first = achievement_difficulty_page(1, 100)
    pages = max(1, int(first.get("pages") or 1))
    total = int(first.get("total") or 0)
    got = {1: (first.get("list") or [])}
    done = 1
    if pages > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(achievement_difficulty_page, p, 100): p
                    for p in range(2, pages + 1)}
            done = 1
            for f in as_completed(futs):
                if stop and stop():
                    for x in futs:
                        x.cancel()
                    break
                p = futs[f]
                try:
                    got[p] = f.result().get("list") or []
                except Exception:
                    got[p] = []
                done += 1
                if on_progress:
                    on_progress(done, pages)
    if on_progress:
        on_progress(min(done, pages) if pages > 1 else 1, pages)

    out = {}
    for p in range(1, pages + 1):
        for it in got.get(p) or []:
            df = (it.get("difficulty") or {}) if isinstance(it, dict) else {}
            dims = df.get("dimensions") or {}
            if not isinstance(dims, dict) or not dims:
                continue
            try:
                aid = int(it.get("ID") or it.get("id") or 0)
            except (TypeError, ValueError):
                continue
            if aid <= 0:
                continue
            rec = {}
            for k in ("money", "time", "luck", "cost_effectiveness", "overall"):
                try:
                    rec[k] = int(dims.get(k))
                except (TypeError, ValueError):
                    rec[k] = None
            if any(v is not None for v in rec.values()):
                out[aid] = rec
    return out


def hidden_points(aids, token: str = "", on_progress=None, stop=None,
                  workers: int = 8) -> dict:
    """已完成、但成就百科列表里查不到的成就，逐条补点数

    /achievement/list 只返回 8498 条可见成就。玩家的隐藏成就（绝版、计数型子成就
    等）一条都不在列表里，可游戏内资历照样算它们的点数——实测差 1655 点。
    返回 {成就ID(int): 点数(int)}，点数取不到的条目不返回。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    ids = []
    for a in aids or []:
        try:
            ids.append(int(a))
        except (TypeError, ValueError):
            pass
    out = {}
    if not ids:
        return out
    n = [0]

    def one(aid):
        try:
            a = achievement_detail(aid, token)
        except Exception:
            return aid, 0
        try:
            return aid, int(a.get("Point") or 0)
        except (TypeError, ValueError):
            return aid, 0

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, a) for a in ids]
        for f in as_completed(futs):
            if stop and stop():
                for x in futs:
                    x.cancel()
                break
            aid, pt = f.result()
            if pt > 0:
                out[aid] = pt
            n[0] += 1
            if on_progress and n[0] % 20 == 0:
                on_progress(n[0], len(ids))
    if on_progress:
        on_progress(n[0], len(ids))
    return out


def achievement_url(sub=0, detail=0, general=1, name="", aid=0) -> str:
    """成就对应的魔盒成就百科页

    传了成就 ID 就用单条成就页 /cj/view/{ID}（最准，页面上直接是这条成就的攻略）；
    没传就退到分组页：
        /cj/{Sub}/{Detail}          常规成就
        /cj/top_five/{Sub}/{Detail} 五甲成就
    再缺退搜索页，最后退一级分类页。
    """
    def _n(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return 0

    a = _n(aid)
    if a > 0:
        return WIKI_ACH.format(path=f"view/{a}")
    s, d = _n(sub), _n(detail)
    try:
        g = int(general)
    except (TypeError, ValueError):
        g = 1
    if d > 0 and s > 0:
        head = "top_five/" if g == 2 else ""
        return WIKI_ACH.format(path=f"{head}{s}/{d}")
    nm = str(name or "").strip()
    if nm:
        return WIKI_ACH.format(path="search/" + urllib.parse.quote(nm))
    if s > 0:
        return WIKI_ACH.format(path=("top_five/" if g == 2 else "") + str(s))
    return BOX_HOME


def post_text(raw) -> str:
    """魔盒攻略正文是 HTML 片段，转成能直接显示的纯文本

    原样保留换行和 ◆ ★ 这类符号（玩家按模板写的：难度 / 时长 / 花费 / 攻略），
    只把标签和 &nbsp; 这类实体清掉。
    """
    s = str(raw or "")
    if not s:
        return ""
    import re

    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "· ", s)
    s = re.sub(r"(?i)</(div|p|li|tr|h[1-6]|blockquote)>", "\n", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = _html.unescape(s).replace("\xa0", " ").replace("\r", "")
    # 玩家习惯一个 div 一行，div 边界会留下成对空行，全部压平成紧凑的逐行文本
    lines = [ln.strip() for ln in s.split("\n")]
    return "\n".join([ln for ln in lines if ln]).strip()


def wiki_group(sub, detail, token: str = "", timeout=20.0):
    """某个 (Sub, Detail) 分组里所有成就的攻略

    返回 {成就ID: [正文纯文本, 作者, 更新时间戳]}，没有攻略的成就不会出现。
    这是公开接口，不带 token 也能拿。
    """
    try:
        s, d = int(sub), int(detail)
    except (TypeError, ValueError):
        return {}
    if s <= 0:
        return {}
    url = API_HELPER.format(sub=s, detail=max(0, d)) + "?client=std"
    obj = api_get(url, token, timeout=timeout, retries=1)
    data = obj.get("data") or {}
    arr = data.get("achievements") if isinstance(data, dict) else None
    out = {}
    for it in arr or []:
        try:
            aid = int(it.get("ID"))
        except (TypeError, ValueError):
            continue
        p = it.get("post")
        if isinstance(p, list):
            p = p[0] if p else None
        if not isinstance(p, dict):
            continue
        txt = post_text(p.get("content"))
        if not txt:
            continue
        try:
            at = int(p.get("updated") or p.get("created") or 0)
        except (TypeError, ValueError):
            at = 0
        out[aid] = [txt, str(p.get("user_nickname") or ""), at]
    return out


def wiki_post(aid, token: str = "", timeout=15.0):
    """按成就 ID 直接取攻略，返回 [正文, 作者, 更新时间戳]；没有攻略返回 None

    分组接口（wiki_group）只覆盖菜单里挂了 Detail 的成就，Detail 为空的那批
    （客户端菜单里的「其它」，约 1000 条）在分组接口里根本查不到，
    但网页 /cj/view/{ID} 能显示 —— 走的就是这个接口。
    """
    try:
        a = int(aid)
    except (TypeError, ValueError):
        return None
    if a <= 0:
        return None
    url = API_WIKI_POST.format(aid=a) + "?client=std"
    obj = api_get(url, token, timeout=timeout, retries=1)
    data = obj.get("data") or {}
    p = data.get("post") if isinstance(data, dict) else None
    if isinstance(p, list):
        p = p[0] if p else None
    if not isinstance(p, dict):
        return None
    txt = post_text(p.get("content"))
    if not txt:
        return None
    try:
        at = int(p.get("updated") or p.get("created") or 0)
    except (TypeError, ValueError):
        at = 0
    return [txt, str(p.get("user_nickname") or ""), at]


def wiki_posts(aids, token: str = "", on_progress=None, stop=None, workers=16):
    """批量按 ID 取攻略，返回 {成就ID: [正文, 作者, 时间]}（没攻略的不出现）

    用来补分组接口漏掉的那批。每条一个请求，16 线程下 1000 条约 1~2 分钟。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    ids = []
    for a in aids or []:
        try:
            ids.append(int(a))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    out = {}
    if not ids:
        return out
    done = [0]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(wiki_post, a, token): a for a in ids}
        for f in as_completed(futs):
            if stop and stop():
                for x in futs:
                    x.cancel()
                break
            a = futs[f]
            try:
                r = f.result()
            except Exception:
                r = None
            if r:
                out[a] = r
            done[0] += 1
            if on_progress and (done[0] % 10 == 0 or done[0] == len(ids)):
                on_progress(done[0], len(ids))
    return out


def wiki_all(combos, token: str = "", on_progress=None, stop=None, workers=16):
    """批量拉多个分组的攻略，返回 {"sub/detail": {成就ID: [...]}}

    combos 是 [(sub, detail), ...]。全部 366 个分组，16 线程约 40 秒。
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    keys = []
    for c in combos:
        try:
            s, d = int(c[0]), int(c[1])
        except (TypeError, ValueError, IndexError):
            continue
        if s > 0:
            keys.append((s, max(0, d)))
    keys = list(dict.fromkeys(keys))

    out = {}
    done = [0]
    if not keys:
        return out
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(wiki_group, s, d, token): f"{s}/{d}" for s, d in keys}
        for f in as_completed(futs):
            if stop and stop():
                for x in futs:
                    x.cancel()
                break
            k = futs[f]
            try:
                g = f.result()
            except Exception:
                g = {}
            if g:
                out[k] = g
            done[0] += 1
            if on_progress:
                on_progress(done[0], len(keys))
    return out


def icon_url(icon_id) -> str:
    """成就图标的图片地址（魔盒图标库，按游戏内 IconID 取）"""
    try:
        n = int(icon_id)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    return f"https://icon.jx3box.com/icon/{n}.png"


# ════════════════════════════════════════════════════
#  命令行自检（便于在没有界面的情况下验通路）
# ════════════════════════════════════════════════════
def _cli_login(port=0, timeout=180):
    b = Browser(port)
    print(f"[1/3] 启动 {browser_name_safe()} …端口 {b.port}")
    b.start()
    print(f"[2/3] 已打开魔盒首页，请在弹出的浏览器里登录（这一步只需做一次）")
    print(f"      等待登录中，最多 {timeout} 秒 …")
    tok = wait_token(b.port, timeout=timeout,
                     on_tick=lambda t: print(f"      {int(t)}s 还没读到 token", end="\r"))
    print()
    if not tok:
        print("[3/3] 超时，没有读到登录态")
        b.close()
        return 1
    save_token(tok)
    print(f"[3/3] 已获取 token（{len(tok)} 字符），保存在 {token_file()}")
    _cli_test(tok)
    return 0


def browser_name_safe() -> str:
    try:
        return find_browser()[1]
    except BoxError:
        return "浏览器"


# ── JX3API（第三方付费聚合接口）──────────────────────
# 令牌在 jx3api.com 买（10 元起，分 LV.1 / LV.2），走请求头 token 传递。
# 角色类的「奇遇 / 成就 / 副本进度」多数还要推栏 ticket —— 那是用户自己登录推栏
# 抓到的凭据，会随重新登录失效，所以这里只当可选参数，不替用户去搞。
JX3API_BASE = "https://www.jx3api.com"


def _api_audit(path: str, charged: bool = True) -> None:
    """把每一次 JX3API 请求写到本机日志，方便核对「额度到底是谁花掉的」。

    只在真正准备发请求时记一行；写失败静默忽略，绝不影响正常查询。
    日志不含令牌，只有时间 / 路径 / 是否计费 / 触发它的调用点。
    """
    try:
        import datetime
        import traceback
        src = ""
        frames = list(reversed(traceback.extract_stack()[:-1]))
        # 优先记真正发起调用的那一层（软件代码），跳过本文件内部的包装函数
        for fr in frames:
            if "jx3_keymover.py" in str(fr.filename or ""):
                src = "%s:%d" % (os.path.basename(fr.filename), fr.lineno)
                break
        if not src:
            for fr in frames:
                fn = str(fr.filename or "")
                if "jx3box_api.py" not in fn:
                    src = "%s:%d" % (os.path.basename(fn), fr.lineno)
                    break
        if not src:
            fr = frames[-1] if frames else None
            if fr is not None:
                src = "%s:%d" % (os.path.basename(fr.filename), fr.lineno)
        line = "%s\t%s\t%s\t%s\n" % (
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            path, "计费" if charged else "查账不计次", src)
        with open(data_dir() / "jx3api_calls.log", "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


# ── 免费查询通道：公共 JX3API 中转，L1 接口免令牌 ──────────────────────
# 2026-12-15 接入：公共 JX3API 中转服务，客户端只带一个共享的客户端令牌
# （不是官网 JX3API 令牌），中转服务端用自己的令牌向上游查询。
# 默认常开；调用时放在直连 JX3API 之前尝试，任何失败（不支持 / 需要 VIP /
# 网络 / 令牌失效）都静默回退直连。
# 中转支持的 operation 与参数都是白名单（多传一个字段就 422），所以按接口裁剪。
RELAY_API_BASE = "https://jx3mican.jiuyou.work/mican-api"
RELAY_API_QUERY = "/v1/jx3api/query"
RELAY_API_TOKEN = "NffrwfnExwwhEN01JOmetb-xODo-ZBmr7XlhUuGPE4A"
RELAY_API_VERSION = "9.9.9"        # 服务端校验 body.client_version ∈ x.y.z
_RELAY_STATE = {"on": False, "cid": ""}
_TLS = threading.local()             # 记「本次调用是否真的走了中转」给调用方记账
_RELAY_OPS = {
    "/role/detail": "role_detail",
    "/event/records": "event_records",
    "/card/record": "card_record",
}
# 各接口允许带给中转的参数名（role_detail 的 history 可选；event_records
# 直连时的 full 中转不认，必须丢掉）
_RELAY_PARAMS = {
    "/role/detail": ("server", "name", "history"),
    "/event/records": ("server", "name"),
    "/card/record": ("server", "name"),
}


def set_jx3_relay(enabled: bool, client_id: str = ""):
    """打开 / 关闭免费查询通道；client_id 留空则沿用本机已生成的 UUID"""
    _RELAY_STATE["on"] = bool(enabled)
    if client_id:
        _RELAY_STATE["cid"] = str(client_id).strip()


def jx3_relay_enabled() -> bool:
    return bool(_RELAY_STATE["on"])


def relay_used() -> bool:
    """当前线程最近一次 jx3api_* 调用是否走了中转（给额度记账用）"""
    return bool(getattr(_TLS, "relay_used", False))


def _relay_cid() -> str:
    """中转要求的客户端标识：任意合法 UUID 都能用（实测 2026-12-15）。

    首次使用时生成并落盘，之后固定复用，不借用外部客户端的设备 ID。
    """
    cid = _RELAY_STATE.get("cid") or ""
    if cid:
        return cid
    try:
        p = data_dir() / "relay_cid.txt"
        if p.is_file():
            cid = p.read_text("utf-8").strip()
        if not cid:
            import uuid
            cid = str(uuid.uuid4())
            p.write_text(cid, "utf-8")
    except Exception:
        if not cid:
            import uuid
            cid = str(uuid.uuid4())
    _RELAY_STATE["cid"] = cid
    return cid


def _relay_query(operation: str, params: dict, timeout: float = 15.0):
    """调一次中转：成功返回 detail / data，失败抛 BoxError"""
    body = {
        "client_version": RELAY_API_VERSION,
        "operation": operation,
        "params": {k: v for k, v in (params or {}).items()
                   if v not in (None, "")},
    }
    headers = {
        "X-MiCan-Token": RELAY_API_TOKEN,
        "X-MiCan-Client-ID": _relay_cid(),
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    req = urllib.request.Request(
        RELAY_API_BASE + RELAY_API_QUERY,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        msg = ""
        try:
            raw = json.loads(e.read().decode("utf-8", "replace"))
            if isinstance(raw, dict):
                msg = str(raw.get("msg") or raw.get("detail") or "")
        except Exception:
            pass
        raise BoxError("免费中转：%s" % (msg or ("HTTP %s" % e.code)))
    except Exception as e:
        raise BoxError("连不上免费中转：%s" % e)
    if not isinstance(obj, dict):
        raise BoxError("免费中转返回格式不认识")
    st = obj.get("status", obj.get("code"))
    if st not in (None, 200):
        msg = obj.get("detail") if isinstance(obj.get("detail"), str) else ""
        msg = msg or obj.get("msg") or st
        raise BoxError("免费中转：%s" % msg)
    return obj.get("detail") if "detail" in obj else obj.get("data")


def _relay_get(path: str, params, timeout: float):
    allow = _RELAY_PARAMS.get(path)
    p = {k: v for k, v in (params or {}).items()
         if (allow is None or k in allow) and v not in (None, "")}
    return _relay_query(_RELAY_OPS[path], p, timeout)


def jx3api_get(path: str, token: str = "", ticket: str = "", params=None,
               timeout: float = 15.0, skip_relay: bool = False):
    """调一次 JX3API，成功返回 detail 字段，失败抛 BoxError

    新版（2026-11 Go 重写）响应信封是 {"status": 200, "detail": ...}，
    查不到人时 HTTP 依然 200、只是 body 里 status=404 且 detail 是一句话，
    所以不能只看 HTTP 码，也不能读 code / data。

    2026-12-15：免费查询通道可用且该接口支持中转时，先走中转（免令牌），
    中转失败静默回退到直连 JX3API（需要自带令牌）。
    """
    _TLS.relay_used = False
    if not skip_relay and jx3_relay_enabled() and path in _RELAY_OPS:
        try:
            d = _relay_get(path, params, timeout)
            _TLS.relay_used = True
            return d
        except Exception:
            if not token:
                raise
    if not token:
        raise BoxError("还没有填 JX3API 令牌")
    _api_audit(path)
    url = JX3API_BASE + path
    q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    # ticket 必须走 query。2026-11 实测：只放请求头时服务端收不到，
    # 会直接返回「未收到 ticket」；放 query 才会转给上游推栏接口。
    if ticket:
        q["ticket"] = ticket
    if q:
        url += "?" + urllib.parse.urlencode(q)
    headers = {"User-Agent": USER_AGENT, "token": token, "Accept": "application/json"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise BoxError("令牌无效或已过期（JX3API 拒绝访问）")
        if e.code == 404:
            raise BoxError("接口路径不存在，或角色没查到（HTTP 404）")
        raise BoxError(f"JX3API 返回 HTTP {e.code}")
    except Exception as e:
        raise BoxError(f"连不上 JX3API：{e}")
    if not isinstance(obj, dict):
        return obj
    st = obj.get("status", obj.get("code"))
    if st not in (None, 200):
        msg = obj.get("detail") or obj.get("msg") or st
        if st == 404:
            raise BoxError(f"没收录这个角色（{msg}）")
        raise BoxError(f"JX3API：{msg}")
    return obj.get("detail") if "detail" in obj else obj.get("data")


def jx3api_role_detail(server: str, name: str, token: str = "", ticket: str = "",
                       history: bool = False, skip_relay: bool = False) -> dict:
    """角色信息：区服 / 门派 / 阵营 / 帮会 / 角色 ID

    history=True 时多带一个 history=1：服务端会附上曾用名与帮会履历。
    同一路径、同一次调用，不多花额度。
    """
    params = {"server": server, "name": name}
    if history:
        params["history"] = 1
    return jx3api_get("/role/detail", token, ticket, params, skip_relay=skip_relay) or {}


def jx3api_role_detail_relay(server: str, name: str, history: bool = False,
                             timeout: float = 12.0) -> dict:
    """只走免费中转的 /role/detail（添加角色后补帮会用）

    和 jx3api_role_detail 不同：这里**只走中转、不回落直连**，
    中转没开或失败直接抛 BoxError，绝不消耗用户自己的 JX3API 令牌额度。
    """
    if not jx3_relay_enabled():
        raise BoxError("免费查询通道未开启")
    params = {"server": server, "name": name}
    if history:
        params["history"] = 1
    d = _relay_query("role_detail", params, timeout)
    return d if isinstance(d, dict) else {}


def _relay_flag(v):
    if isinstance(v, bool):
        return v
    try:
        return bool(int(v))
    except (TypeError, ValueError):
        return bool(v)


def _relay_online_rows(detail, q):
    """中转 role_online 返回（推栏字段）→ 直连 /role/online/status 的行结构"""
    items = detail.get("roles") if isinstance(detail, dict) else detail
    if isinstance(items, dict):
        items = [items]
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        nm = str(it.get("name") or "").strip()
        if q.get("name") and nm and nm != q["name"]:
            continue
        gl = _relay_flag(it.get("gameLogin"))
        app = _relay_flag(it.get("appLogin"))
        out.append({
            "serverName": str(it.get("server") or q.get("server") or "").strip(),
            "roleName": nm or q.get("name") or "",
            "forceName": str(it.get("forceName") or "").strip(),
            "bodyName": str(it.get("bodily") or "").strip(),
            "campName": str(it.get("camp") or "").strip(),
            "tongName": "",
            "gameLogin": gl,
            "appLogin": app,
            "onlineStatus": gl,
            "mapName": str(it.get("mapName") or ""),
        })
    return out


def jx3api_role_online(roles, token: str = "", ticket: str = "", node: str = "",
                       timeout: float = 20.0):
    """批量查「游戏在线状态」：一次请求查多个角色，只花 1 次额度

    POST /role/online/status，body = {"query":[{"server","name"}], "ticket": …}
    这张票是**推栏登录标识**（形如 `32位hex:账号:kingsoft::签名`），不是 JX3API
    令牌；没有票服务端直接 401「请提交 JSON 和推栏登录标识」。

    实测（2026-11-20，破阵子·某角色）：返回里 onlineStatus / gameLogin /
    appLogin 三个布尔，另外带门派、体型、阵营、帮会 —— 一张票能查任意角色，
    不是只能查自己的号。

    2026-12-15：免费查询通道可用时先走中转 role_online（单角色、不要票），
    结果映射成同样字段；中转没返回或失败再回退直连（需要令牌 + ticket）。

    返回 list[dict]；查不到的角色不会出现在结果里。
    """
    ticket = str(ticket or "").strip()
    query = []
    for r in roles or []:
        srv = str((r or {}).get("server") or "").strip()
        name = str((r or {}).get("name") or "").strip()
        if srv and name:
            query.append({"server": srv, "name": name})
    if not query:
        return []
    _TLS.relay_used = False
    relay_err = None
    if jx3_relay_enabled():
        try:
            rows = []
            for q in query:
                rows.extend(_relay_online_rows(
                    _relay_query("role_online", q, timeout), q))
            if rows:
                _TLS.relay_used = True
                return rows
        except Exception as e:                    # noqa: BLE001 静默回退直连
            relay_err = e
    if not token:
        if relay_err is not None:
            raise (relay_err if isinstance(relay_err, BoxError)
                   else BoxError(str(relay_err)))
        raise BoxError("还没有填 JX3API 令牌")
    if not ticket:
        raise BoxError("还没有填推栏 ticket")
    _api_audit("/role/online/status")
    body = {"query": query, "ticket": ticket}
    if node:
        body["node"] = node
    headers = {"User-Agent": USER_AGENT, "token": token,
               "Content-Type": "application/json", "Accept": "application/json"}
    req = urllib.request.Request(
        JX3API_BASE + "/role/online/status",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        if "推栏" in raw:
            raise BoxError("推栏 ticket 无效或已过期，请在推栏里重新登录后再取一次")
        if e.code in (401, 403):
            raise BoxError("令牌无效或已过期（JX3API 拒绝访问）")
        raise BoxError(f"JX3API 返回 HTTP {e.code}")
    except Exception as e:
        raise BoxError(f"连不上 JX3API：{e}")
    if not isinstance(obj, dict):
        return []
    st = obj.get("status", obj.get("code"))
    if st not in (None, 200):
        msg = str(obj.get("detail") or obj.get("msg") or st)
        if "推栏" in msg:
            raise BoxError("推栏 ticket 无效或已过期，请在推栏里重新登录后再取一次")
        raise BoxError(f"JX3API：{msg}")
    detail = obj.get("detail") if "detail" in obj else obj.get("data")
    return detail if isinstance(detail, list) else []


def jx3api_token_stats(token: str = "", timeout: float = 15.0) -> dict:
    """令牌额度：档位 / 已用 / 剩余 / 有效期 / 状态 / 变更记录

    官网「统计」页调的就是这个接口（路径写在 openapi 的 x-token.stats 里）：
    POST /token/stats，令牌放在 JSON body 而非请求头，响应仍是 {status, detail}。
    返回 {"level", "used", "remaining", "expireAt", "valid", "history"}；
    LV.2 才有 remaining，LV.1 是永久、remaining 为 null。

    这个请求只查账不计次（2026-11 实测：连查多次 used 不变），
    所以界面上可以自动刷新，不用担心把额度查没了。
    """
    token = (token or "").strip()
    if not token:
        raise BoxError("还没有填 JX3API 令牌")
    _api_audit("/token/stats", charged=False)
    req = urllib.request.Request(
        JX3API_BASE + "/token/stats",
        data=json.dumps({"token": token}).encode("utf-8"),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            obj = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise BoxError("令牌无效或已过期（JX3API 拒绝访问）")
        raise BoxError(f"JX3API 返回 HTTP {e.code}")
    except Exception as e:
        raise BoxError(f"连不上 JX3API：{e}")
    if not isinstance(obj, dict):
        raise BoxError("额度接口返回格式不认识")
    st = obj.get("status", obj.get("code"))
    if st not in (None, 200):
        msg = obj.get("detail") or obj.get("msg") or st
        raise BoxError(f"JX3API：{msg}")
    d = obj.get("detail") if "detail" in obj else obj.get("data")
    if not isinstance(d, dict):
        raise BoxError("额度接口返回格式不认识")
    return d


def jx3api_event_records(server: str, name: str, token: str = "") -> list:
    """角色奇遇：返回奇遇记录列表，每条带 time（已触发）或 status=0（未触发）"""
    return jx3api_get("/event/records", token, "",
                      {"server": server, "name": name, "full": 1}) or []


def jx3api_card_record(server: str, name: str, token: str = "") -> dict:
    """角色名片：showAvatar（名片图）+ showLike（获赞数），只需 token 不需 ticket"""
    return jx3api_get("/card/record", token, "",
                      {"server": server, "name": name}) or {}


def jx3api_server_hint(server: str) -> str:
    """魔盒的 server 常写成「电信一区/破阵子」，JX3API 要纯区服名，取最后一段"""
    s = str(server or "").strip()
    for sep in ("/", "\\", "·", " "):
        if sep in s:
            s = s.split(sep)[-1]
    return s.strip()


def _cli_test(token=None):
    token = token or load_token()
    if not token:
        print("本机还没有保存的 token，先跑：python jx3box_api.py login")
        return 1
    print("角色列表 …")
    roles = my_roles(token)
    if not roles:
        print("  该账号下没有绑定角色")
        return 1
    for r in roles:
        print(f"  · {r['name']}（{r['server']}）{r['profession']}  jx3id={r['jx3id']}")

    r0 = roles[0]
    print(f"已完成成就（{r0['name']}）…")
    done = done_achievements(token, r0["jx3id"])
    print(f"  已同步 {len(done)} 条，前 8 个 id：{done[:8]}")

    print("成就百科 …")
    total, items = achievement_page(1, 500, token)
    print(f"  总数 {total}，本页 {len(items)} 条")
    if items:
        it = items[0]
        print(f"  字段样例：{list(it.keys())[:12]}")
        print(f"  首条：{json.dumps(it, ensure_ascii=False)[:300]}")

    print("分类菜单 …")
    menus = achievement_menus(token)
    print(f"  顶层 {len(menus)} 个：{list(menus)[:8]}")
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    cmd = argv[0] if argv else "test"
    try:
        if cmd == "login":
            return _cli_login()
        if cmd == "test":
            return _cli_test()
    except BoxError as e:
        print(f"失败：{e}")
        return 1
    print("用法：python jx3box_api.py [login|test]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
