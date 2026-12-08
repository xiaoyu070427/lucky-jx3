# -*- coding: utf-8 -*-
"""剑网三「逻辑帧 / 帧率上限解锁」核心逻辑（纯标准库，无 Qt 依赖）

移植自用户提供的 36002_6700247.bat 内嵌的 PowerShell v3 脚本，
魔盒原帖：https://www.jx3box.com/tool/111265

三层串联限制（JX3ClientX64.exe）：
  (1) cap    硬上限 120fps          NOP 掉 jge，超过 120 的 MaxFPS 原值透传
  (2) mul3   VSync 关闭时下限 *3    NOP 掉 lea
  (3) lower  帧间隔下限初值 10ms    改成 1ms
再用 config.ini 的 MaxFPS 决定目标帧间隔：interval = floor(1000 / MaxFPS)。
MaxFPS=1000 时若未补丁：截断成 120 → 1000/120=8ms → 1000/8=125fps。

本模块只负责「读 / 校验 / 打补丁 / 还原」，不弹任何窗口、不依赖 PowerShell，
方便被 PySide6 界面放进后台线程调用；所有危险动作都先备份并逐站点校验。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat
import string
import sys
import time
from pathlib import Path

EXE_NAME = "JX3ClientX64.exe"
INI_NAME = "config.ini"
LATIN1 = "latin-1"          # 字节 <-> 字符一一对应，保证偏移不漂移
POST_URL = "https://www.jx3box.com/tool/111265"

# Pre + [Wild 通配字节] + Post 定位；PatchAt 是相对命中点的偏移。
# 通配设计保证「打过补丁之后仍能重新定位」，check 可以反复运行。
SITES = [
    dict(key="cap", title="硬上限 120fps", rva=0xDA9B3,
         pre=b"\xFF\xCA\x83\xFA\x78", wild=2,
         post=b"\x83\xFA\x14\x7F", patch_at=5,
         orig=b"\x7D\x1B", patched=b"\x90\x90",
         note="NOP 掉 jge，超过 120 的 MaxFPS 原值透传"),
    dict(key="mul3", title="VSync 关闭时下限 *3", rva=0xDA74D,
         pre=b"\x8B\x80\xF8\x0D\x00\x00", wild=4,
         post=b"\x85\xC0", patch_at=6,
         orig=b"\x47\x8D\x04\x40", patched=b"\x90\x90\x90\x90",
         note="NOP 掉 lea，VSync 关闭时下限不再被放大 3 倍"),
    dict(key="lower", title="帧间隔下限初值 10ms", rva=0xDA730,
         pre=b"\x8B\x51\x34\x41\xB9", wild=4,
         post=b"\x83\xB8\xF4\x0D\x00\x00", patch_at=5,
         orig=b"\x0A\x00\x00\x00", patched=b"\x01\x00\x00\x00",
         note="下限降到 1ms，任何 FPS 下都不再挡路"),
]

_INI_RE = re.compile(rb"(?im)^([ \t]*MaxFPS[ \t]*=[ \t]*)([0-9]+)")
_FREE_RE = re.compile(rb"(?im)^[ \t]*freeframe[ \t]*=.*(?:\r?\n|$)")

_SKIP_DIRS = {
    "windows", "windows.old", "$recycle.bin", "system volume information",
    "program files", "program files (x86)", "programdata", "appdata",
    "node_modules", ".git", "recovery", "perflogs", "msocache",
    "config.msi", "$winreagent",
}
_DIR_HINT = re.compile(r"^(bin|game|jx3|seasungame|kingsoft|zhcn|zhcn_hd|enus)", re.I)


# ── 字节定位 / 校验 ────────────────────────────────────────────────
def find_sites(data: bytes) -> dict:
    """返回 {key: [命中偏移...]}；Post 必须紧跟在 Pre + Wild 之后"""
    hay = data.decode(LATIN1)
    out = {}
    for s in SITES:
        needle = s["pre"].decode(LATIN1)
        post = s["post"]
        step = len(s["pre"]) + s["wild"]
        hits = []
        idx = hay.find(needle)
        while idx >= 0:
            p = idx + step
            if p + len(post) <= len(data) and data[p:p + len(post)] == post:
                hits.append(idx)
            idx = hay.find(needle, idx + 1)
        out[s["key"]] = hits
    return out


def site_state(data: bytes, hit: int, s: dict) -> dict:
    off = hit + s["patch_at"]
    cur = data[off:off + len(s["orig"])]
    return {"offset": off, "cur": cur,
            "is_orig": cur == s["orig"],
            "is_patched": cur == s["patched"]}


def md5_file(path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_file(path) -> dict:
    """读一次 exe，给出三站点的命中与当前字节状态"""
    data = Path(path).read_bytes()
    hits = find_sites(data)
    states, bad = {}, 0
    for s in SITES:
        h = hits[s["key"]]
        if len(h) == 1:
            states[s["key"]] = site_state(data, h[0], s)
        else:
            states[s["key"]] = None
            bad += 1
    return {"data": data, "size": len(data), "md5": md5_file(path),
            "hits": hits, "states": states, "bad": bad}


def hexs(b: bytes) -> str:
    return " ".join("%02X" % x for x in b)


def all_orig(info: dict) -> bool:
    if info.get("bad"):
        return False
    return all(info["states"][s["key"]] and
               info["states"][s["key"]]["is_orig"] for s in SITES)


# ── config.ini ──────────────────────────────────────────────────────
def get_ini_maxfps(path):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    m = _INI_RE.search(data)
    if not m:
        return None
    return {"value": int(m.group(2)), "start": m.start(2), "end": m.end(2)}


def set_ini_maxfps(path, value: int):
    """只替换数字那几个字节，其余字节原样保留（Latin-1 字节 <-> 字符一一对应）"""
    data = Path(path).read_bytes()
    m = _INI_RE.search(data)
    if not m:
        raise RuntimeError("config.ini 里找不到 MaxFPS 这一行，未做修改。")
    old = int(m.group(2))
    if old != value:
        Path(path).write_bytes(data[:m.start(2)] +
                              str(int(value)).encode("ascii") +
                              data[m.end(2):])
    return old, int(value)


def freeframe_count(path) -> int:
    try:
        return len(_FREE_RE.findall(Path(path).read_bytes()))
    except OSError:
        return 0


def remove_freeframe(path) -> int:
    """魔盒原帖第 1 步：如果之前用 freeframe=1 解过帧，先删掉这一行"""
    data = Path(path).read_bytes()
    new, n = _FREE_RE.subn(b"", data)
    if n:
        Path(path).write_bytes(new)
    return n


def effective_fps(max_fps: int):
    if max_fps <= 0:
        return 0, 0
    iv = max(1, int(math.floor(1000.0 / max_fps)))
    return iv, round(1000.0 / iv, 2)


# ── 进程检测（Windows，纯 ctypes，不依赖 tasklist / psutil） ─────────
def _process_names():
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]

    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
    invalid = ctypes.c_void_p(-1).value
    if not snap or snap == invalid:
        return []
    out = []
    ent = PROCESSENTRY32W()
    ent.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(ent))
        while ok:
            nm = ent.szExeFile.split(".")[0]
            out.append((nm, int(ent.th32ProcessID)))
            ok = k32.Process32NextW(snap, ctypes.byref(ent))
    finally:
        k32.CloseHandle(snap)
    return out


def game_processes():
    want = {"jx3clientx64", "jx3client"}
    return [(n, p) for n, p in _process_names() if n.lower() in want]


def launcher_processes():
    want = {"seasungame", "jx3launcher", "seasunlauncher"}
    return [(n, p) for n, p in _process_names() if n.lower() in want]


def proc_text(items):
    return "、".join("%s (PID %d)" % (n, p) for n, p in items)


# ── 状态文件（按机器 + exe 路径分开记录） ───────────────────────────
def state_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / "JX3KeyMover"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path.home()
    return d / "fps_state.json"


def read_state():
    try:
        o = json.loads(state_path().read_text("utf-8"))
        if not isinstance(o, dict):
            raise ValueError
        o.setdefault("hosts", {})
        o.setdefault("lastExe", "")
        return o
    except Exception:
        return {"version": 3, "hosts": {}, "lastExe": ""}


def write_state(st):
    try:
        state_path().write_text(json.dumps(st, ensure_ascii=False, indent=2), "utf-8")
    except OSError:
        pass


def state_key(exe_path):
    return "%s|%s" % (os.environ.get("COMPUTERNAME", ""), str(exe_path).lower())


def save_last_exe(exe_path):
    st = read_state()
    st["lastExe"] = str(exe_path)
    write_state(st)


def host_record(exe_path):
    return (read_state().get("hosts") or {}).get(state_key(exe_path)) or {}


# ── 游戏目录定位 ────────────────────────────────────────────────────
def test_game_root(d):
    """有效的游戏根：能找到 bin64/JX3ClientX64.exe（或根目录直接是 exe），并且同层有 config.ini"""
    if not d or not os.path.isdir(d):
        return None
    cands = [os.path.join(d, "bin64", EXE_NAME), os.path.join(d, EXE_NAME)]
    for e in cands:
        if not os.path.isfile(e):
            continue
        e = os.path.abspath(e)
        root = os.path.dirname(os.path.dirname(e))
        # config.ini 常规在 <root>；也兼容放在 exe 同层 / 上一层的情况
        ini = ""
        for guess in (os.path.join(root, INI_NAME),
                      os.path.join(os.path.dirname(e), INI_NAME),
                      os.path.join(os.path.dirname(os.path.dirname(e)), INI_NAME)):
            if os.path.isfile(guess):
                ini = guess
                break
        return {"exe": e, "ini": ini, "root": root}
    return None


def _explicit(exe, ini):
    if not exe:
        return None
    if not os.path.isfile(exe):
        raise RuntimeError("指定的主程序不存在：%s" % exe)
    e = os.path.abspath(exe)
    root = os.path.dirname(os.path.dirname(e))
    i = ini or os.path.join(root, INI_NAME)
    if not os.path.isfile(i):
        i = os.path.join(os.path.dirname(e), INI_NAME)
    if not os.path.isfile(i):
        raise RuntimeError("找不到 config.ini，请用「浏览」手动指定。根目录：%s" % root)
    return {"exe": e, "ini": os.path.abspath(i), "root": root}


def _registry_candidates():
    out = []
    if sys.platform != "win32":
        return out
    import winreg
    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hk, sub in roots:
        try:
            k = winreg.OpenKey(hk, sub)
        except OSError:
            continue
        with k:
            n = winreg.QueryInfoKey(k)[0]
            for idx in range(n):
                try:
                    name = winreg.EnumKey(k, idx)
                    with winreg.OpenKey(k, name) as sk:
                        disp = str(winreg.QueryValueEx(sk, "DisplayName")[0])
                    if not re.search(r"JX3|剑网|剑侠|Seasun|西山居", disp, re.I):
                        continue
                    for f in ("InstallLocation", "DisplayIcon", "UninstallString"):
                        try:
                            val = str(winreg.QueryValueEx(sk, f)[0]).strip('"')
                        except OSError:
                            continue
                        if re.match(r"^[A-Za-z]:[\\/]", val):
                            if f != "InstallLocation":
                                val = os.path.dirname(val)
                            out.append(val)
                except OSError:
                    continue
    for hk, sub in (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Kingsoft\JX3"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Kingsoft\JX3"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Seasun\JX3"),
        (winreg.HKEY_CURRENT_USER, r"Software\Seasun\JX3"),
    ):
        try:
            with winreg.OpenKey(hk, sub) as k:
                for f in ("InstallPath", "InstallDir", "Path", "GamePath"):
                    try:
                        val = str(winreg.QueryValueEx(k, f)[0]).strip('"')
                    except OSError:
                        continue
                    if re.match(r"^[A-Za-z]:[\\/]", val):
                        out.append(val)
        except OSError:
            continue
    return out


def _expand_roots(base):
    out = []
    if not base or not os.path.isdir(base):
        return out
    base = base.rstrip("\\/")
    dirs = [base,
            os.path.join(base, "Game", "JX3", "bin"),
            os.path.join(base, "Game", "JX3"),
            os.path.join(base, "JX3", "bin"),
            os.path.join(base, "bin")]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        out.append(d)
        try:
            for sub in os.scandir(d):
                if sub.is_dir():
                    out.append(sub.path)
        except OSError:
            pass
    return out


def _drives():
    return ["%s:\\" % c for c in string.ascii_uppercase
            if os.path.exists("%s:\\" % c)]


def _scan_game(progress=None, max_depth=5, limit=4000):
    roots = _drives()
    for root in roots:
        if progress:
            progress("正在搜索 %s …" % root)
        queue = [(root, 0)]
        cnt = 0
        while queue:
            d, depth = queue.pop(0)
            if depth > max_depth or cnt > limit:
                break
            cnt += 1
            hit = test_game_root(d)
            if hit and hit["ini"]:
                return hit
            if depth >= max_depth:
                continue
            try:
                for sub in os.scandir(d):
                    if not sub.is_dir():
                        continue
                    nm = sub.name.lower()
                    if nm in _SKIP_DIRS:
                        continue
                    if _DIR_HINT.match(sub.name) or depth < 2:
                        queue.append((sub.path, depth + 1))
            except OSError:
                pass
    return None


def resolve_paths(exe="", ini="", do_scan=True, progress=None):
    """查找顺序：显式路径 > 程序目录 > 上次记录 > 注册表 > 常见路径 > 有限深度扫描"""
    p = _explicit(exe, ini)
    if p:
        return p

    for d in (os.path.dirname(os.path.abspath(sys.argv[0])),
              os.path.dirname(os.path.abspath(getattr(sys, "executable", sys.argv[0])))):
        p = test_game_root(d)
        if p and p["ini"]:
            if progress:
                progress("已定位（程序所在目录）：%s" % p["exe"])
            return p

    st = read_state()
    last = st.get("lastExe") or ""
    if last and os.path.isfile(last):
        p = test_game_root(os.path.dirname(os.path.dirname(os.path.abspath(last))))
        if p and p["exe"] and os.path.isfile(p["exe"]) and p["ini"]:
            if progress:
                progress("已定位（上次记录）：%s" % p["exe"])
            return p

    if progress:
        progress("正在查找游戏安装位置…（注册表）")
    for rp in _registry_candidates():
        for d in _expand_roots(rp):
            p = test_game_root(d)
            if p and p["ini"]:
                if progress:
                    progress("已定位（注册表）：%s" % p["exe"])
                return p

    common = ("SeasunGame", "Games\\SeasunGame", "Program Files\\SeasunGame",
              "Program Files (x86)\\SeasunGame", "Game\\SeasunGame", "剑网3", "JX3")
    for dr in _drives():
        for b in common:
            for d in _expand_roots(os.path.join(dr, b)):
                p = test_game_root(d)
                if p and p["ini"]:
                    if progress:
                        progress("已定位（常见路径）：%s" % p["exe"])
                    return p

    if do_scan:
        p = _scan_game(progress)
        if p and p["ini"]:
            if progress:
                progress("已定位（扫描）：%s" % p["exe"])
            return p

    raise RuntimeError(
        "没能自动找到 %s。\n"
        "  请点「浏览」手动选中游戏目录里的 %s，\n"
        "  或把本软件放到含 config.ini 的那一层目录再打开。" % (EXE_NAME, EXE_NAME))


# ── 权限 / 备份 ────────────────────────────────────────────────────
def writable(path):
    try:
        with open(path, "r+b"):
            pass
        return True
    except OSError:
        return False


def clear_readonly(path):
    """只读属性会直接导致写入失败，apply / revert 前统一去掉"""
    try:
        os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    except OSError:
        pass


def _recheck(p, patched=True):
    chk = scan_file(p)
    bad = 0
    for s in SITES:
        st = chk["states"][s["key"]]
        if st is None or not (st["is_patched"] if patched else st["is_orig"]):
            bad += 1
    return chk, bad


# ── 检查 ────────────────────────────────────────────────────────────
def check(paths: dict) -> dict:
    exe, ini = paths["exe"], paths["ini"]
    info = scan_file(exe)
    rows = []
    n_orig = n_patched = n_bad = 0
    for s in SITES:
        h = info["hits"][s["key"]]
        row = {"key": s["key"], "title": s["title"], "note": s["note"],
               "orig": s["orig"], "patched": s["patched"]}
        if len(h) == 0:
            row.update(status="missing", label="未找到特征")
        elif len(h) > 1:
            row.update(status="multi", label="命中 %d 处，不唯一" % len(h))
            n_bad += 1
        else:
            st = info["states"][s["key"]]
            row.update(offset=st["offset"], cur=st["cur"])
            if st["is_orig"]:
                row.update(status="orig", label="原版")
                n_orig += 1
            elif st["is_patched"]:
                row.update(status="patched", label="已解除")
                n_patched += 1
            else:
                row.update(status="bad", label="字节异常")
                n_bad += 1
        rows.append(row)

    bak_exe, bak_ini = exe + ".fpsbak", ini + ".fpsbak"
    bak_exe_state = "none"
    if os.path.isfile(bak_exe):
        b = scan_file(bak_exe)
        bak_exe_state = "ok" if all_orig(b) else "suspect"

    ini_val = get_ini_maxfps(ini)
    iv, fps = effective_fps(ini_val["value"]) if ini_val else (0, 0)
    if n_bad:
        conclusion = "特征异常，客户端可能已更新，本工具不适用。"
    elif n_patched == len(SITES):
        conclusion = "三处限制已全部解除。"
    elif n_orig == len(SITES):
        conclusion = "原版状态（三层限制齐全，MaxFPS 超 120 会被截断）。"
    else:
        conclusion = "部分解除（%d/%d 已解除），建议重新点「解除限制」补齐。" % (
            n_patched, len(SITES))

    return {
        "exe": exe, "ini": ini, "root": paths.get("root", ""),
        "size": info["size"], "md5": info["md5"], "rows": rows,
        "n_orig": n_orig, "n_patched": n_patched, "n_bad": n_bad,
        "conclusion": conclusion,
        "bak_exe": bak_exe_state, "bak_ini": os.path.isfile(bak_ini),
        "bak_exe_path": bak_exe, "bak_ini_path": bak_ini,
        "ini_max": ini_val["value"] if ini_val else None,
        "interval": iv, "fps": fps,
        "game_procs": game_processes(), "launcher_procs": launcher_processes(),
        "writable": writable(exe) and (not ini or writable(ini)),
        "freeframe": freeframe_count(ini) if ini else 0,
        "record": host_record(exe),
    }


def format_check(c: dict):
    """把检查结果转成日志文本（对齐原 bat 的输出）"""
    L = ["─" * 34 + " 检查结果 " + "─" * 34,
         " 主程序   : %s" % c["exe"],
         " 配置文件 : %s" % (c["ini"] or "（未找到）")]
    if c["game_procs"]:
        L.append(" 游戏进程 : 正在运行 -> %s   ⚠ 请先完全退出游戏" % proc_text(c["game_procs"]))
    else:
        L.append(" 游戏进程 : 未运行（可以安全修改）")
    if c["launcher_procs"]:
        L += [" 启动器   : 正在运行 -> %s" % proc_text(c["launcher_procs"]),
              "            启动器退出时会把 config.ini 的 [ENGINEOPTION] 整段写回，",
              "            MaxFPS 会被重置成启动器预设值（本机实测 67）。改完请直接进游戏。"]
    else:
        L.append(" 启动器   : 未运行")
    L += [" 文件大小 : %d 字节   MD5 %s" % (c["size"], c["md5"]), ""]
    for r in c["rows"]:
        tail = ""
        if "offset" in r:
            tail = "  @0x%X  [%s]" % (r["offset"], hexs(r["cur"]))
        L.append("  [%s] %s —— %s%s" % (r["key"].ljust(5), r["title"], r["label"], tail))
        L.append("          %s" % r["note"])
    L += ["", " 结论：%s" % c["conclusion"]]
    L.append(" exe 备份 : " + {"ok": "存在且为原版 -> " + c["bak_exe_path"],
                              "suspect": "存在但内容可疑，还原时改用逐站点写回",
                              "none": "尚未创建（打补丁时自动创建）"}[c["bak_exe"]])
    L.append(" ini 备份 : " + ("存在 -> " + c["bak_ini_path"] if c["bak_ini"]
                            else "尚未创建（打补丁时自动创建）"))
    if c["ini_max"] is None:
        L.append(" MaxFPS   : 未找到该行 ⚠")
    else:
        line = " MaxFPS   : %d  => %dms => 约 %sfps" % (
            c["ini_max"], c["interval"], c["fps"])
        if c["ini_max"] > 120 and c["n_orig"] > 0:
            cap_iv, cap_fps = effective_fps(120)
            line += "   （未解除 cap 时会被压到 120 => %dms => %sfps）" % (cap_iv, cap_fps)
        L.append(line)
    if c["freeframe"]:
        L.append(" freeframe: config.ini 里还有 %d 行，魔盒原帖建议先删掉" % c["freeframe"])
    L.append(" 写权限   : " + ("可写" if c["writable"] else "不可写，请以管理员身份运行本软件"))
    L.append("─" * 78)
    return L


# ── 打补丁 ──────────────────────────────────────────────────────────
def do_apply(paths: dict, new_max: int, log=print):
    if new_max < 20 or new_max > 1000:
        raise RuntimeError("MaxFPS 取值需在 20~1000 之间。")
    exe, ini = paths["exe"], paths["ini"]
    if not ini or not os.path.isfile(ini):
        raise RuntimeError("找不到 config.ini，请用「浏览」手动指定。")

    gp = game_processes()
    if gp:
        raise RuntimeError("游戏正在运行（%s），请先完全退出游戏。" % proc_text(gp))

    for f in (exe, ini):
        clear_readonly(f)
    if not writable(exe) or not writable(ini):
        raise RuntimeError("没有写入权限，请右键以管理员身份运行本软件。")

    lp = launcher_processes()
    if lp:
        log("注意：启动器正在运行（%s）。" % proc_text(lp))
        log("      它退出时会重写 config.ini 的 MaxFPS；建议改完立刻进游戏，或先关启动器。")

    info = scan_file(exe)
    for s in SITES:
        h = info["hits"][s["key"]]
        if len(h) == 0:
            raise RuntimeError("未找到特征 [%s] %s，客户端可能已更新。" % (s["key"], s["title"]))
        if len(h) > 1:
            raise RuntimeError("特征 [%s] 命中 %d 处，不唯一，安全起见终止。" % (s["key"], len(h)))
        st = info["states"][s["key"]]
        if not st["is_orig"] and not st["is_patched"]:
            raise RuntimeError("站点 [%s] 当前字节 [%s] 不是预期状态，请先「还原原版」。" % (
                s["key"], hexs(st["cur"])))

    log("─" * 34 + " 开始打补丁 " + "─" * 33)
    bak_exe, bak_ini = exe + ".fpsbak", ini + ".fpsbak"
    st = read_state()
    rec = (st.get("hosts") or {}).get(state_key(exe)) or {}

    # ① exe 备份：只有当前三站点全是原版时才是可信备份
    if not os.path.isfile(bak_exe):
        if all_orig(info):
            shutil.copyfile(exe, bak_exe)
            log(" [1/4] 已备份 exe -> %s" % bak_exe)
        else:
            log(" [1/4] 当前 exe 已不是原版，且没有可用备份，无法建立可信备份。")
            log("       还原时将以「逐站点写回原字节」为准（不依赖备份）。")
    else:
        b = scan_file(bak_exe)
        if all_orig(b):
            log(" [1/4] exe 备份已存在且为原版，沿用")
        else:
            moved = bak_exe + "." + time.strftime("%H%M%S")
            shutil.move(bak_exe, moved)
            log(" [1/4] exe 备份内容不是原版，已另存为 %s" % moved)
            if all_orig(info):
                shutil.copyfile(exe, bak_exe)
                log("       新的 exe 备份已建立")
    # ② ini 备份
    if not os.path.isfile(bak_ini):
        shutil.copyfile(ini, bak_ini)
        log(" [2/4] 已备份 config.ini -> %s" % bak_ini)
    else:
        bk = get_ini_maxfps(bak_ini)
        log(" [2/4] config.ini 备份已存在（其中 MaxFPS=%s），沿用" %
            (bk["value"] if bk else "读不到"))

    cur_ini = get_ini_maxfps(ini)
    if cur_ini is None:
        raise RuntimeError("config.ini 里找不到 MaxFPS 行。")
    bak_ini_max = get_ini_maxfps(bak_ini)
    rec.update({
        "exe": exe, "ini": ini,
        "exeMd5Orig": md5_file(bak_exe) if os.path.isfile(bak_exe) else "",
        "iniMd5Orig": md5_file(bak_ini) if os.path.isfile(bak_ini) else "",
        "iniMaxFpsOrig": bak_ini_max["value"] if bak_ini_max else 0,
        "appliedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "maxFpsApplied": int(new_max),
    })
    st.setdefault("hosts", {})[state_key(exe)] = rec
    st["lastExe"] = exe
    write_state(st)

    # ③ 逐站点写入
    with open(exe, "r+b") as f:
        for s in SITES:
            ss = info["states"][s["key"]]
            if ss["is_patched"]:
                log("       [%s] 已是补丁状态，跳过" % s["key"].ljust(5))
                continue
            f.seek(ss["offset"])
            f.write(s["patched"])
            f.flush()
            log("       [%s] 0x%X  %s -> %s   %s" % (
                s["key"].ljust(5), ss["offset"], hexs(ss["cur"]),
                hexs(s["patched"]), s["title"]))
    _, bad = _recheck(exe, patched=True)
    if bad:
        raise RuntimeError("有 %d 处写入后校验失败，请执行「还原原版」。" % bad)
    log(" [3/4] 三处写入并校验通过")

    # ④ 改 MaxFPS
    old, new = set_ini_maxfps(ini, new_max)
    log(" [4/4] config.ini：MaxFPS %d -> %d" % (old, new))
    iv, fps = effective_fps(new_max)
    log("完成。MaxFPS=%d => 帧间隔 %dms => 实际约 %sfps" % (new_max, iv, fps))
    log("进游戏看帧数；游戏内改画质/特效会把 MaxFPS 写回，改完画质要复查。")
    log("提示：按魔盒原帖，渲染帧建议用显卡驱动面板限帧，别让逻辑帧无上限跑。")
    return {"max": new_max, "interval": iv, "fps": fps}


# ── 还原 ────────────────────────────────────────────────────────────
def do_revert(paths: dict, force_max: int = -1, log=print):
    exe, ini = paths["exe"], paths["ini"]
    gp = game_processes()
    if gp:
        raise RuntimeError("游戏正在运行（%s），请先退出游戏。" % proc_text(gp))
    for f in (exe, ini):
        if f and os.path.isfile(f):
            clear_readonly(f)
    if not writable(exe):
        raise RuntimeError("没有写入权限，请右键以管理员身份运行本软件。")

    log("─" * 34 + " 开始还原 " + "─" * 35)
    bak_exe, bak_ini = exe + ".fpsbak", ini + ".fpsbak"
    restored = False
    if os.path.isfile(bak_exe):
        b = scan_file(bak_exe)
        if all_orig(b):
            shutil.copyfile(bak_exe, exe)
            log(" [1/2] 已整文件还原 exe（备份校验为原版）-> %s" % bak_exe)
            restored = True
        else:
            log("       备份内容不是原版（可能存的是已打补丁的文件），改为逐站点写回")
    if not restored:
        info = scan_file(exe)
        if info["bad"]:
            raise RuntimeError("特征定位失败，无法安全还原。请用启动器「游戏修复」重下 %s。" % EXE_NAME)
        with open(exe, "r+b") as f:
            for s in SITES:
                ss = info["states"][s["key"]]
                if ss is None or ss["is_orig"]:
                    continue
                f.seek(ss["offset"])
                f.write(s["orig"])
                f.flush()
                log("       [%s] 0x%X  %s -> %s" % (
                    s["key"].ljust(5), ss["offset"], hexs(ss["cur"]), hexs(s["orig"])))
        log(" [1/2] 已逐站点写回原字节（无可用备份）")

    done_ini = False
    if os.path.isfile(bak_ini):
        bk = get_ini_maxfps(bak_ini)
        if bk:
            shutil.copyfile(bak_ini, ini)
            log(" [2/2] 已整文件还原 config.ini（原 MaxFPS=%d）" % bk["value"])
            done_ini = True
    if not done_ini:
        target = int(force_max) if force_max and int(force_max) > 0 else 0
        if not target:
            rec = host_record(exe)
            try:
                target = int(rec.get("iniMaxFpsOrig") or 0)
            except (TypeError, ValueError):
                target = 0
        cur = get_ini_maxfps(ini)
        if target > 0:
            old, new = set_ini_maxfps(ini, target)
            log(" [2/2] config.ini：MaxFPS %d -> %d（来自备份记录）" % (old, new))
        else:
            log(" [2/2] 没有 config.ini 备份，也没有历史记录。")
            log("       当前 MaxFPS = %s，未做修改。" % (cur["value"] if cur else "未知"))
            log("       可在「还原时写回的 MaxFPS」里手动指定一个值再还原。")

    lp = launcher_processes()
    if lp:
        log("       提醒：启动器正在运行（%s），它退出时会重写 config.ini。" % proc_text(lp))

    try:
        st = read_state()
        k = state_key(exe)
        if k in (st.get("hosts") or {}):
            st["hosts"][k]["revertedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
            st["hosts"][k]["maxFpsApplied"] = 0
            write_state(st)
    except Exception:
        pass

    chk = scan_file(exe)
    n = sum(1 for s in SITES if chk["states"][s["key"]] and
            chk["states"][s["key"]]["is_orig"])
    if n == len(SITES):
        log("已恢复原状（三处站点均为原版字节）。")
    else:
        log("还原后仍有 %d 处不是原版，请点「刷新检查」复核。" % (len(SITES) - n))
    return {"n_orig": n}


# ── 合成数据自检：验证字节定位与状态判定与原脚本一致 ──────────────────
def selftest():
    """不碰任何真实游戏文件，用合成字节流验证三站点定位 / 判定 / ini 读写"""
    out = []

    def build(patched=False):
        buf = bytearray(b"\xCC" * 32)
        for s in SITES:
            buf += s["pre"]
            buf += s["patched"] if patched else s["orig"]
            buf += s["post"]
            buf += b"\xCC" * 8
        return bytes(buf)

    for flag in (False, True):
        data = build(flag)
        info_hits = find_sites(data)
        for s in SITES:
            hits = info_hits[s["key"]]
            assert len(hits) == 1, "%s patched=%s 命中 %d 处" % (s["key"], flag, len(hits))
            st = site_state(data, hits[0], s)
            assert st["offset"] == hits[0] + s["patch_at"]
            assert st["is_orig"] == (not flag), "%s orig 判定错误" % s["key"]
            assert st["is_patched"] == flag, "%s patched 判定错误" % s["key"]
        out.append("synth patched=%s: 3/3 站点唯一命中且状态正确" % flag)

    # 通配字节设计：把 Pre/Post 之外的无关字节全改掉，仍能重新定位
    data = bytearray(build(True))
    for i, b in enumerate(data):
        if b == 0xCC:
            data[i] = (i * 7) % 251
    data = bytes(data)
    assert all(len(find_sites(data)[s["key"]]) == 1 for s in SITES)
    out.append("通配字节重定位：OK")

    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ini = os.path.join(td, "config.ini")
        Path(ini).write_bytes(b"[ENGINEOPTION]\r\nMaxFPS=67\r\nfreeframe=1\r\n")
        assert get_ini_maxfps(ini)["value"] == 67
        assert freeframe_count(ini) == 1
        assert remove_freeframe(ini) == 1
        assert freeframe_count(ini) == 0
        assert set_ini_maxfps(ini, 500) == (67, 500)
        assert get_ini_maxfps(ini)["value"] == 500
        assert Path(ini).read_bytes().count(b"\r\n") == 2   # 换行未被改成 \n
        out.append("config.ini Latin-1 读改 / freeframe 删除：OK")

    assert effective_fps(1000) == (1, 1000.0)
    assert effective_fps(500) == (2, 500.0)
    assert effective_fps(120) == (8, 125.0)
    assert effective_fps(67) == (14, 71.43)
    out.append("帧间隔换算 1000/500/120/67：OK")
    out.append("进程枚举：%d 个进程（游戏 %d / 启动器 %d）" % (
        len(_process_names()), len(game_processes()), len(launcher_processes())))
    return "\n".join(out)


if __name__ == "__main__":
    print(selftest())
