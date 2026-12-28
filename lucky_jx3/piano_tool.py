"""自动弹奏（南音三弦 / 朝晖琴）—— MIDI → 按键序列 → 前台按键注入

思路与魔盒原帖 /tool/111178（LoveAndHope-dev/jx3_piano）一致：
  ① 解析 .mid，取出音符（音高 / 起始 / 时长）
  ② 按游戏 28 键映射把音高换成按键，升降号用「+ / -」切换，并记住当前升降状态
  ③ 把按键打进前台游戏窗口：优先走 DD 虚拟键鼠驱动（内核级虚拟 HID 键盘，
     游戏看不出是注入的），没装驱动才退回 SendInput（会被游戏过滤）

纯标准库，不引第三方包；界面在 jx3_keymover.py 的「自动弹奏」页。
"""

import ctypes
import os
import struct
import sys
import threading
import time
from bisect import bisect_right

POST_URL = "https://www.jx3box.com/tool/111178"
GITHUB_URL = "https://github.com/LoveAndHope-dev/jx3_piano"

# ── 音高 → 按键（4 个八度 28 键，与游戏「高级弹奏」完全一致） ──────────
#   倍低 1-7 = Z X C V B N M    低 1-7 = A S D F G H J
#   中 1-7   = Q W E R T Y U    高 1-7 = 1 2 3 4 5 6 7
KEY_MAP = {
    36: "Z", 38: "X", 40: "C", 41: "V", 43: "B", 45: "N", 47: "M",
    48: "A", 50: "S", 52: "D", 53: "F", 55: "G", 57: "H", 59: "J",
    60: "Q", 62: "W", 64: "E", 65: "R", 67: "T", 69: "Y", 71: "U",
    72: "1", 74: "2", 76: "3", 77: "4", 79: "5", 81: "6", 83: "7",
}
# 升号音（黑键）：本身没有实体键，靠「+」把整个键盘升半音后按左侧白键
SHARP_BASE = {
    37: 36, 39: 38, 42: 41, 44: 43, 46: 45,
    49: 48, 51: 50, 54: 53, 56: 55, 58: 57,
    61: 60, 63: 62, 66: 65, 68: 67, 70: 69,
    73: 72, 75: 74, 78: 77, 80: 79, 82: 81,
    84: 83,   # 音域框上边界外扩一个半音时可达
}
# 降号音同理：靠「-」把键盘降半音后按右侧白键（音高+1 的白键，即按下 p 得到 p-1）
FLAT_BASE = {p - 1: p for p in KEY_MAP if p - 1 >= 36}

LOW_PITCH, HIGH_PITCH = 36, 84
_KEY_NAME_LIST = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def note_name(pitch):
    """MIDI 音高 → 标准音名（C4 = 60）"""
    return "%s%d" % (_KEY_NAME_LIST[pitch % 12], pitch // 12 - 1)


def note_keys(pitch, state):
    """音高 → 该按的键（含必要的 + / -），返回 (keys, 新状态)

    state = {"sharp": bool, "flat": bool}，与游戏里「升 / 降」两个按钮的
    累积状态一致：按一次 + 整键盘升半音，按一次 - 降半音。
    """
    st = dict(state)
    keys = []
    if pitch in KEY_MAP:
        if st["sharp"]:
            keys.append("-")
            st["sharp"] = False
        elif st["flat"]:
            keys.append("+")
            st["flat"] = False
        keys.append(KEY_MAP[pitch])
        return keys, st
    if pitch in SHARP_BASE:
        if st["flat"]:
            keys.extend(["+", "+"])
            st["flat"] = False
            st["sharp"] = True
        elif not st["sharp"]:
            keys.append("+")
            st["sharp"] = True
        keys.append(KEY_MAP[SHARP_BASE[pitch]])
        return keys, st
    if pitch in FLAT_BASE:
        if st["sharp"]:
            keys.extend(["-", "-"])
            st["sharp"] = False
            st["flat"] = True
        elif not st["flat"]:
            keys.append("-")
            st["flat"] = True
        keys.append(KEY_MAP[FLAT_BASE[pitch]])
        return keys, st
    return [], st


# ════════════════════════════════════════════════════════════════
#  MIDI 解析（标准库实现，只取 note_on / note_off / set_tempo）
# ════════════════════════════════════════════════════════════════
class MidiError(Exception):
    pass


def _varint(buf, i):
    v = 0
    for _ in range(4):
        b = buf[i]
        i += 1
        v = (v << 7) | (b & 0x7F)
        if not b & 0x80:
            return v, i
    raise MidiError("变长整数过长")


def _parse_track(buf, pos, end):
    """返回 (events, name)；events = [(tick, kind, pitch, ch, vel)]"""
    events = []
    tick = 0
    status = None
    name = ""
    while pos < end:
        delta, pos = _varint(buf, pos)
        tick += delta
        if pos >= end:
            break
        b = buf[pos]
        if b == 0xFF:                     # 元事件
            meta = buf[pos + 1]
            pos += 2
            ln, pos = _varint(buf, pos)
            payload = buf[pos:pos + ln]
            pos += ln
            if meta == 0x51 and ln == 3:
                us = (payload[0] << 16) | (payload[1] << 8) | payload[2]
                events.append((tick, "tempo", us, 0, 0))
            elif meta == 0x03 and not name:
                try:
                    name = payload.decode("utf-8", "replace").strip("\x00")
                except Exception:
                    name = ""
            elif meta == 0x2F:
                break
            status = None
            continue
        if b in (0xF0, 0xF7):             # sysex
            ln, pos = _varint(buf, pos + 1)
            pos += ln
            status = None
            continue
        if b & 0x80:
            status = b
            pos += 1
        if status is None:
            raise MidiError("事件状态缺失")
        hi = status & 0xF0
        ch = status & 0x0F
        if hi in (0x80, 0x90):            # note_off / note_on
            pitch = buf[pos]
            vel = buf[pos + 1]
            pos += 2
            kind = "on" if (hi == 0x90 and vel > 0) else "off"
            events.append((tick, kind, pitch, ch, vel))
        elif hi in (0xA0, 0xB0, 0xE0):     # 两个数据字节
            pos += 2
        elif hi in (0xC0, 0xD0):          # 一个数据字节
            pos += 1
        else:
            raise MidiError("未知事件 %02X" % status)
    return events, name


def parse_midi(path):
    """解析 .mid，返回 {notes, duration, tracks, bpm, name}

    notes: [{start, dur, pitch, track, ch}]，start/dur 单位秒
    """
    with open(path, "rb") as f:
        buf = f.read()
    if len(buf) < 14 or buf[:4] != b"MThd":
        raise MidiError("不是标准 MIDI 文件")
    hlen = struct.unpack(">I", buf[4:8])[0]
    fmt, ntrks, division = struct.unpack(">HHH", buf[8:14])
    if division & 0x8000:
        raise MidiError("不支持 SMPTE 时基的 MIDI")
    pos = 8 + hlen

    raw_tracks = []
    for _ in range(ntrks):
        if pos + 8 > len(buf) or buf[pos:pos + 4] != b"MTrk":
            break
        ln = struct.unpack(">I", buf[pos + 4:pos + 8])[0]
        start = pos + 8
        events, name = _parse_track(buf, start, min(start + ln, len(buf)))
        raw_tracks.append((events, name))
        pos = start + ln
    if not raw_tracks:
        raise MidiError("没有音轨")

    # 速度表：tick → 秒
    tempos = [(0, 500000)]
    for events, _ in raw_tracks:
        tempos.extend((t, us) for (t, kind, us, _c, _v) in events if kind == "tempo")
    tempos.sort()
    seg = [(0, 0.0, 500000)]              # (tick, 起始秒, 每拍微秒)
    for t, us in tempos:
        last_tick, last_sec, last_us = seg[-1]
        if t == last_tick:
            seg[-1] = (t, last_sec, us)
            continue
        seg.append((t, last_sec + (t - last_tick) * last_us / 1e6 / division, us))

    tick_list = [s[0] for s in seg]

    def tick_to_sec(tick):
        i = bisect_right(tick_list, tick) - 1
        base_tick, base_sec, us = seg[i]
        return base_sec + (tick - base_tick) * us / 1e6 / division

    notes = []
    tracks = []
    for idx, (events, name) in enumerate(raw_tracks):
        active = {}
        count = 0
        for (tick, kind, pitch, ch, vel) in events:
            if kind == "on":
                active.setdefault((ch, pitch), []).append(tick)
            elif kind == "off":
                stack = active.get((ch, pitch))
                if stack:
                    on = stack.pop(0)
                    end = tick if tick > on else on + max(1, division // 8)
                    notes.append({
                        "start": round(tick_to_sec(on), 4),
                        "dur": round(max(tick_to_sec(end) - tick_to_sec(on), 0.02), 4),
                        "pitch": pitch, "track": idx, "ch": ch,
                    })
                    count += 1
        end_tick = max([e[0] for e in events], default=0)
        for (ch, pitch), stack in active.items():
            for on in stack:
                notes.append({
                    "start": round(tick_to_sec(on), 4),
                    "dur": round(max(tick_to_sec(end_tick) - tick_to_sec(on), 0.02), 4),
                    "pitch": pitch, "track": idx, "ch": ch,
                })
                count += 1
        tracks.append({"index": idx, "name": name or "音轨 %d" % idx, "notes": count})

    notes.sort(key=lambda n: (n["start"], n["pitch"]))
    duration = max([n["start"] + n["dur"] for n in notes], default=0.0)
    first_us = min([us for _t, us in tempos])
    return {
        "notes": notes,
        "duration": round(duration, 3),
        "tracks": tracks,
        "bpm": round(60_000_000 / first_us, 1) if first_us else 120.0,
        "name": os.path.splitext(os.path.basename(path))[0],
    }


# ════════════════════════════════════════════════════════════════
#  按键时间轴
# ════════════════════════════════════════════════════════════════
def auto_octave_shift(notes, transpose=0):
    """自动挑一个整八度偏移，让落在 28 键里的音最多（0 / ±12 / ±24）"""
    best, best_hit = 0, -1
    for shift in (0, -12, 12, -24, 24, -36, 36):
        hit = sum(1 for n in notes
                  if LOW_PITCH <= n["pitch"] + transpose + shift <= HIGH_PITCH)
        if hit > best_hit:
            best, best_hit = shift, hit
    return best


def build_events(notes, transpose=0, speed=1.0, tracks=None, chord_gap_ms=10,
                 min_gap_ms=14, auto_octave=False):
    """音符 → [(秒, [键...])]

    返回 {"events", "duration", "presses", "skipped", "notes", "shift"}
    """
    speed = max(0.25, min(4.0, float(speed or 1.0)))
    chord_gap = max(0, chord_gap_ms) / 1000.0
    min_gap = max(0, min_gap_ms) / 1000.0

    pick = [n for n in notes if (not tracks or n["track"] in tracks)]
    shift = auto_octave_shift(pick, transpose) if auto_octave else 0
    total = transpose + shift

    groups = {}
    state = {"sharp": False, "flat": False}
    skipped = 0
    used = 0
    for n in sorted(pick, key=lambda x: (x["start"], x["pitch"])):
        pitch = n["pitch"] + total
        keys, state = note_keys(pitch, state)
        if not keys:
            skipped += 1
            continue
        used += 1
        slot = int(round(n["start"] * 1000))
        groups.setdefault(slot, []).extend(keys)

    events = []
    prev_end = -1e9
    last_t = 0.0
    presses = 0
    for slot in sorted(groups):
        t = slot / 1000.0 / speed
        if events and t - prev_end < min_gap:
            t = prev_end + min_gap
        keys = groups[slot]
        events.append((round(t, 3), keys))
        presses += len(keys)
        prev_end = t + max(0, len(keys) - 1) * chord_gap
        last_t = prev_end

    return {
        "events": events,
        "duration": round(last_t, 3) if events else 0.0,
        "presses": presses,
        "skipped": skipped,
        "notes": used,
        "shift": shift,
    }


def instrument_span(events):
    """时间轴里实际用到的音高并不留存，这里给铺面预览用：返回 (lo, hi) 默认音域"""
    return LOW_PITCH, HIGH_PITCH


# ════════════════════════════════════════════════════════════════
#  前台按键注入（SendInput / 扫描码）
# ════════════════════════════════════════════════════════════════
class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort),
                ("wParamH", ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008

_VK = {
    "+": 0xBB,        # OEM_PLUS（要配合 Shift 才是「+」）
    "-": 0xBD,        # OEM_MINUS
}
_VK_SHIFT = 0x10
_VK_ESCAPE = 0x1B

_scan_cache = {}


def _scan_code(vk):
    if vk not in _scan_cache:
        _scan_cache[vk] = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    return _scan_cache[vk]


def _vk_for(key):
    if key in _VK:
        return _VK[key]
    if len(key) == 1:
        return ord(key.upper())
    raise ValueError("不认识的按键 %r" % key)


def _key_event(vk, up=False):
    sc = _scan_code(vk)
    ev = _KEYBDINPUT(0, sc, _KEYEVENTF_SCANCODE | (_KEYEVENTF_KEYUP if up else 0), 0, None)
    inp = _INPUT(_INPUT_KEYBOARD, _INPUTUNION(ki=ev))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


class Injector:
    """把按键打进前台窗口（扫描码方式，DirectInput 系游戏也认）"""

    def __init__(self, hold_ms=8):
        self.hold = max(0, hold_ms) / 1000.0

    def tap(self, key, hold=None):
        hold = self.hold if hold is None else hold
        vk = _vk_for(key)
        shift = key == "+"
        if shift:
            _key_event(_VK_SHIFT)
        _key_event(vk)
        if hold > 0:
            time.sleep(hold)
        _key_event(vk, up=True)
        if shift:
            _key_event(_VK_SHIFT, up=True)

    def combo(self, keys, gap_ms=10):
        for k in keys:
            self.tap(k)
            if gap_ms > 0:
                time.sleep(gap_ms / 1000.0)


# ════════════════════════════════════════════════════════════════
#  DD 驱动（HID 模式）—— 内核级注入
#  游戏会过滤带 LLKHF_INJECTED 标记的合成按键，SendInput 就进不去；
#  DD 是装一个虚拟 HID 键盘设备，按键在系统看来是真键盘发的。
#  官方把 simple（dd.xxxxx.dll）和 HID（hid.xxxxx.dll）两种模式分开发布，
#  HID 模式只依赖 Windows 的 HidD_* 接口，体积小、配 ddhid*.sys 用。
# ════════════════════════════════════════════════════════════════
DD_DLL_NAME = "hid.72000.dll"
DD_DRIVER_SERVICES = ("ddhid72000", "ddhid63340")


def base_dir():
    """程序根目录；onefile 打包后是解包出来的临时目录"""
    d = getattr(sys, "_MEIPASS", None)
    if d:
        return d
    return os.path.dirname(os.path.abspath(__file__))


def dd_driver_dir():
    return os.path.join(base_dir(), "dd_driver")


def dd_dll_path():
    """按顺序找 HID 模式的 DD DLL，找不到返回空串"""
    for p in (os.path.join(dd_driver_dir(), DD_DLL_NAME),
              os.path.join(base_dir(), DD_DLL_NAME),
              os.path.join(os.environ.get("APPDATA", ""), "JX3KeyMover", DD_DLL_NAME)):
        if os.path.isfile(p):
            return p
    return ""


class _SERVICE_STATUS(ctypes.Structure):
    _fields_ = [("dwServiceType", ctypes.c_ulong), ("dwCurrentState", ctypes.c_ulong),
                ("dwControlsAccepted", ctypes.c_ulong), ("dwWin32ExitCode", ctypes.c_ulong),
                ("dwServiceSpecificExitCode", ctypes.c_ulong), ("dwCheckPoint", ctypes.c_ulong),
                ("dwWaitHint", ctypes.c_ulong)]


def dd_driver_service_state():
    """检查 DD 内核驱动服务状态：True=运行中，False=确认未装/未运行，None=权限不足无法判定。"""
    try:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.OpenSCManagerW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
        adv.OpenSCManagerW.restype = ctypes.c_void_p
        adv.OpenServiceW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
        adv.OpenServiceW.restype = ctypes.c_void_p
        adv.QueryServiceStatus.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        adv.QueryServiceStatus.restype = ctypes.c_int
        adv.CloseServiceHandle.argtypes = [ctypes.c_void_p]
        adv.CloseServiceHandle.restype = ctypes.c_int
        scm = adv.OpenSCManagerW(None, None, 0x0001)
        if not scm:
            return None
        saw_denied = False
        try:
            for name in DD_DRIVER_SERVICES:
                ctypes.set_last_error(0)
                h = adv.OpenServiceW(scm, name, 0x0004)
                if not h:
                    if ctypes.get_last_error() == 5:  # ERROR_ACCESS_DENIED
                        saw_denied = True
                    continue
                try:
                    st = _SERVICE_STATUS()
                    ctypes.set_last_error(0)
                    if adv.QueryServiceStatus(h, ctypes.byref(st)):
                        if st.dwCurrentState == 4:
                            return True
                    elif ctypes.get_last_error() == 5:
                        saw_denied = True
                finally:
                    adv.CloseServiceHandle(h)
            return None if saw_denied else False
        finally:
            adv.CloseServiceHandle(scm)
    except Exception:
        return None


def dd_driver_running():
    """DD 的内核驱动服务是否在运行（直接用 advapi32，不依赖 sc.exe）"""
    return dd_driver_service_state() is True


class _DDBackend:
    """进程级单例：DD 的 HID DLL 在一个进程里只能成功初始化一次"""

    _dll = None
    _ok = False
    _err = ""
    _path = ""
    _tried = False
    _inited = False

    @classmethod
    def ensure_active(cls):
        """真正发送按键前激活 DD 驱动（进程内只调用一次 DD_btn(0)）。

        2026-12-26 实测确认：不调 DD_btn(0) 时，DD_key() 虽然返回 1，
        但不会往系统送出任何真实 HID 按键事件；必须在发键前调一次 DD_btn(0)
        初始化内部状态。probe() 仍保持无副作用，避免打开页面就弹开始菜单。
        """
        ok, msg = cls.probe()
        if not ok:
            raise RuntimeError(msg)
        if cls._inited:
            return
        dll = cls._dll
        dll.DD_btn.restype = ctypes.c_int
        dll.DD_btn.argtypes = [ctypes.c_int]
        rc = dll.DD_btn(0)
        if rc != 1:
            raise RuntimeError("DD 驱动激活失败（DD_btn=%s）" % rc)
        cls._inited = True

    @classmethod
    def probe(cls, fresh=False):
        """返回 (可用?, 说明)。fresh=True 时只在「上次失败」的情况下重试一次。

        12-07 根因修复：原来这里调 DD_btn(0) 当「驱动是否就绪」的探测，
        实测该调用每次都会误触一次右键 Win（RWin 按下+抬起）——切到弹奏页
        触发 dd_ready() 时就按，而那时还没开始演奏、PlayGuard 根本没装，
        于是「装完驱动第一次点开自动弹奏就弹开始菜单」。

        DD_btn(0) 对发键并非必需：实测不调它，DD_todc/DD_key 照常工作。
        所以探测改成无按键副作用的判断：DLL 能加载 + DD_todc 返回有效键码。
        也不查服务名——装了驱动但服务名不同/权限查不到时会误判成没装。
        """
        if fresh and not cls._ok:
            cls._tried = False
        if cls._tried:
            return cls._ok, cls._err
        cls._tried = True
        p = dd_dll_path()
        cls._path = p
        if not p:
            cls._err = "没找到 %s" % DD_DLL_NAME
            return False, cls._err
        try:
            add = getattr(os, "add_dll_directory", None)
            if add:
                try:
                    add(os.path.dirname(p))
                except Exception:
                    pass
            dll = ctypes.WinDLL(p)
            dll.DD_todc.restype = ctypes.c_int
            dll.DD_todc.argtypes = [ctypes.c_int]
            dll.DD_key.restype = ctypes.c_int
            dll.DD_key.argtypes = [ctypes.c_int, ctypes.c_int]
            # 先用无副作用的键码表验证 DLL 可用，再结合内核服务状态避免
            # 新电脑只带了 DLL 却没装驱动时被误判为「已就绪」。
            if dll.DD_todc(0x41) <= 0:            # A 键应有有效 DD 码
                cls._err = "虚拟键鼠驱动 DLL 未就绪"
                return False, cls._err
            svc_state = dd_driver_service_state()
            if svc_state is False:
                cls._err = "未检测到 DD 虚拟键鼠驱动服务，请先安装驱动"
                return False, cls._err
            cls._dll = dll
            cls._ok = True
            cls._err = ""
            return True, p
        except OSError as exc:
            cls._err = "驱动 DLL 加载失败：%s" % exc
            return False, cls._err


def dd_ready(fresh=False):
    """DD 是否可用 (可用?, 说明)；fresh=True 丢掉上次结果重测"""
    return _DDBackend.probe(fresh=fresh)


class DDInjector:
    """走 DD 虚拟 HID 键盘发键：游戏看到的是真实键盘事件"""

    def __init__(self, hold_ms=45):
        _DDBackend.ensure_active()
        self.dll = _DDBackend._dll
        self.hold = max(0, hold_ms) / 1000.0
        self._codes = {}

    def _code(self, vk):
        c = self._codes.get(vk)
        if c is None:
            c = self.dll.DD_todc(vk)
            self._codes[vk] = c
        return c

    def tap(self, key, hold=None):
        hold = self.hold if hold is None else hold
        vk = _vk_for(key)
        shift = key == "+"
        sc = self._code(_VK_SHIFT) if shift else 0
        if shift:
            self.dll.DD_key(sc, 1)
        c = self._code(vk)
        self.dll.DD_key(c, 1)
        if hold > 0:
            time.sleep(hold)
        self.dll.DD_key(c, 2)
        if shift:
            self.dll.DD_key(sc, 2)

    def combo(self, keys, gap_ms=10):
        for k in keys:
            self.tap(k)
            if gap_ms > 0:
                time.sleep(gap_ms / 1000.0)


class DDMouse:
    """走 DD 虚拟 HID 驱动发送鼠标移动与点击，可穿透管理员权限游戏窗口。"""

    def __init__(self):
        _DDBackend.ensure_active()
        self.dll = _DDBackend._dll
        self.dll.DD_mov.restype = ctypes.c_int
        self.dll.DD_mov.argtypes = [ctypes.c_int, ctypes.c_int]
        self.dll.DD_movR.restype = ctypes.c_int
        self.dll.DD_movR.argtypes = [ctypes.c_int, ctypes.c_int]
        self.dll.DD_btn.restype = ctypes.c_int
        self.dll.DD_btn.argtypes = [ctypes.c_int]

    @staticmethod
    def _cursor():
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def move(self, px, py):
        tx, ty = int(round(px)), int(round(py))
        self.dll.DD_mov(tx, ty)
        time.sleep(0.02)
        for _ in range(2):
            ax, ay = self._cursor()
            dx, dy = tx - ax, ty - ay
            if abs(dx) <= 6 and abs(dy) <= 6:
                break
            self.dll.DD_movR(int(dx), int(dy))
            time.sleep(0.02)

    def click(self, px, py, hold_ms=45):
        self.move(px, py)
        time.sleep(0.02)
        self.dll.DD_btn(1)
        if hold_ms > 0:
            time.sleep(hold_ms / 1000.0)
        self.dll.DD_btn(2)


def prewarm_dd(log=None):
    """在普通权限前台（本软件窗口）安全预热 DD 驱动，吞掉首次激活的 RWin。

    返回 (是否成功, 错误信息)。
    """
    if _DDBackend._inited:
        return True, ""
    try:
        with PlayGuard(log=log):
            _DDBackend.ensure_active()
        return True, ""
    except Exception as exc:
        return False, str(exc)


def make_injector(hold_ms=45, force=None):
    """选注入后端，返回 (注入器, 后端名, 给人看的说明)

    force: None=自动（有 DD 用 DD）、'dd'=强制 DD、'sendinput'=强制系统按键
    """
    if force != "sendinput":
        try:
            return DDInjector(hold_ms), "dd", "DD 虚拟键鼠驱动"
        except Exception as exc:
            if force == "dd":
                raise
            fallback_note = str(exc)
    else:
        fallback_note = ""
    return Injector(hold_ms), "sendinput", fallback_note or "系统按键"


def install_dd_driver():
    """提权运行官方 ddc.exe 装 HID 驱动；返回 (是否已启动, 说明)

    先把驱动包复制到 %APPDATA%\\JX3KeyMover\\dd_driver 再装：
    onefile 打包时 dd_driver 在临时解包目录里，软件一退出就被删，
    安装程序还在跑就会读不到 inf/sys。
    """
    import shutil
    src = dd_driver_dir()
    if not os.path.isfile(os.path.join(src, "ddc.exe")) or \
            not os.path.isfile(os.path.join(src, "ddhid72000.inf")):
        return False, "驱动安装包不完整（缺 dd_driver\\ddc.exe）"
    dst = os.path.join(os.environ.get("APPDATA", ""), "JX3KeyMover", "dd_driver")
    try:
        if os.path.abspath(src) != os.path.abspath(dst):
            os.makedirs(dst, exist_ok=True)
            for fn in ("ddc.exe", "ddhid72000.inf", "ddhid72000.sys", "ddhid72000.cat"):
                p = os.path.join(src, fn)
                if os.path.isfile(p):
                    shutil.copy2(p, os.path.join(dst, fn))
    except Exception as exc:
        return False, "复制驱动包失败：%s" % exc
    exe = os.path.join(dst, "ddc.exe")
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, None, dst, 1)
    except Exception as exc:
        return False, "启动安装程序失败：%s" % exc
    if rc <= 32:
        return False, "没有拿到管理员权限（UAC 被取消了）"
    return True, "驱动安装已启动，装完请重启本软件"


def dd_old_driver_present():
    """是否装过别的版本 DD 驱动（ddhid63340 之类），残留设备会让新驱动不生效"""
    try:
        adv = ctypes.windll.advapi32
        scm = adv.OpenSCManagerW(None, None, 0x0001)
        if not scm:
            return False
        try:
            for name in ("ddhid63340", "ddhid40616"):
                h = adv.OpenServiceW(scm, name, 0x0004)
                if h:
                    adv.CloseServiceHandle(h)
                    return True
        finally:
            adv.CloseServiceHandle(scm)
    except Exception:
        pass
    return False


def esc_pressed():
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(_VK_ESCAPE) & 0x8000)
    except Exception:
        return False


def foreground_info():
    """当前前台窗口 (hwnd, pid, 标题)"""
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    pid = ctypes.c_ulong(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return hwnd, pid.value, buf.value


def jx3_pids():
    """返回所有正在运行的剑三客户端 PID 集合（兼容多开）。"""
    import subprocess
    pids = set()
    for exe in ("JX3ClientX64.exe", "JX3Client.exe"):
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq " + exe, "/FO", "CSV", "/NH"],
                capture_output=True, text=True, encoding="mbcs", errors="replace", timeout=4,
                creationflags=0x08000000).stdout or ""
        except Exception:
            continue
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower().startswith("jx3client"):
                try:
                    pids.add(int(parts[1]))
                except ValueError:
                    pass
    return pids


def jx3_process():
    """剑三客户端进程 (pid, exe) 或 (0, "")"""
    import subprocess
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq JX3ClientX64.exe", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=4,
            creationflags=0x08000000).stdout
    except Exception:
        return 0, ""
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower().startswith("jx3client"):
            try:
                return int(parts[1]), parts[0]
            except ValueError:
                return 0, parts[0]
    return 0, ""


def is_elevated():
    """本进程是否管理员提权（GetTokenInformation TokenElevation）。"""
    try:
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        from ctypes import wintypes
        h = kernel32.OpenProcess(0x1000, False, os.getpid())
        if not h:
            return False
        tok = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
            kernel32.CloseHandle(h)
            return False
        el = ctypes.c_int(0)
        ln = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(tok, 20, ctypes.byref(el), 4,
                                          ctypes.byref(ln))
        advapi32.CloseHandle(tok)
        kernel32.CloseHandle(h)
        return bool(ok and el.value)
    except Exception:
        return False


def target_elevated(pid):
    """目标进程是否管理员提权。
    打不开它的 token（拒绝访问）也说明对方权限比本进程高 = 已提权。
    """
    if not pid:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        from ctypes import wintypes
        h = kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        tok = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(tok)):
            kernel32.CloseHandle(h)
            # 拒绝访问：对方完整性级别更高（提权），普通进程读不到它的 token
            return True
        el = ctypes.c_int(0)
        ln = wintypes.DWORD(0)
        ok = advapi32.GetTokenInformation(tok, 20, ctypes.byref(el), 4,
                                          ctypes.byref(ln))
        advapi32.CloseHandle(tok)
        kernel32.CloseHandle(h)
        return bool(ok and el.value)
    except Exception:
        return False


def input_blocked_by_uipI():
    """UIPI：游戏提权、本进程未提权时，SendInput 会被系统静默丢弃。"""
    pid, _ = jx3_process()
    return bool(pid and target_elevated(pid) and not is_elevated())


# ════════════════════════════════════════════════════════════════
#  弹奏防护（2026-12-01）：演奏期间屏蔽 Win 键 + 守护鼠标位置
#  背景：DD 虚拟 HID 驱动 / SendInput 偶发误触 Win 键，或把鼠标归零到
#  屏幕左上角。这里在演奏期间装一个低级键盘钩子过滤 LWin/RWin，并在
#  守护线程里盯住鼠标位置，一旦跑到左上角就还原。仅在播放线程内生效，
#  播放结束/异常/ESC 都会可靠卸载，不影响平时用键。
# ════════════════════════════════════════════════════════════════
_VK_LWIN, _VK_RWIN = 0x5B, 0x5C
_WH_KEYBOARD_LL = 13
_LLKHF_INJECTED = 0x10


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", ctypes.c_ulong), ("scanCode", ctypes.c_ulong),
                ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class PlayGuard:
    """演奏期防护上下文：进入时安装钩子+记鼠标位置，退出时全部还原。"""

    def __init__(self, log=None):
        self.log = log or (lambda s: None)
        self._hook = None
        self._proc = None          # 保住回调引用，防 GC
        self._hook_thread = None
        self._hook_tid = 0
        self._thread = None
        self._stop = None
        self._origin = None
        self._win_blocked = 0
        self._mouse_fixed = 0

    @staticmethod
    def _cursor():
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def __enter__(self):
        import threading
        from ctypes import wintypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        try:
            self._origin = self._cursor()
        except Exception:
            self._origin = None

        ready_ev = threading.Event()

        def hook_loop():
            # 低级键盘钩子必须安装在带 GetMessageW 消息循环的线程上，
            # 否则 Windows 无法向钩子回调分发键盘事件。
            self._hook_tid = k.GetCurrentThreadId()
            HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                                          ctypes.c_uint, ctypes.POINTER(_KBDLLHOOKSTRUCT))

            def hook_proc(nCode, wParam, lParam):
                if nCode >= 0:
                    vk = lParam.contents.vkCode
                    if vk in (_VK_LWIN, _VK_RWIN):
                        self._win_blocked += 1
                        return 1
                return u.CallNextHookEx(self._hook, nCode, wParam, lParam)

            # 先触发一次消息队列创建
            msg = wintypes.MSG()
            u.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 0)
            try:
                self._proc = HOOKPROC(hook_proc)
                self._hook = u.SetWindowsHookExW(
                    _WH_KEYBOARD_LL, self._proc, 0, 0)
            except Exception:
                self._hook = None
            ready_ev.set()
            if not self._hook:
                return
            while u.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            try:
                u.UnhookWindowsHookEx(self._hook)
            except Exception:
                pass
            self._hook = None
            self._proc = None

        try:
            self._hook_thread = threading.Thread(target=hook_loop, daemon=True,
                                                 name="jx3-playguard-hook")
            self._hook_thread.start()
            ready_ev.wait(timeout=0.3)
        except Exception:
            self._hook_thread = None

        # 守护线程：SpinLock 式低频轮询，鼠标若跳到左上角就还原
        self._stop = threading.Event()

        def watch():
            while not self._stop.wait(0.12):
                try:
                    x, y = self._cursor()
                    if self._origin and x <= 2 and y <= 2 and (x, y) != self._origin:
                        u.SetCursorPos(self._origin[0], self._origin[1])
                        self._mouse_fixed += 1
                except Exception:
                    pass

        try:
            self._thread = threading.Thread(target=watch, daemon=True,
                                            name="jx3-playguard")
            self._thread.start()
        except Exception:
            self._thread = None
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._stop is not None:
            self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
        if self._hook_tid and self._hook_thread is not None and self._hook_thread.is_alive():
            try:
                ctypes.windll.user32.PostThreadMessageW(self._hook_tid, 0x0012, 0, 0)
            except Exception:
                pass
            self._hook_thread.join(timeout=0.5)
        self._hook_thread = None
        self._hook_tid = 0
        if self._hook:
            try:
                ctypes.windll.user32.UnhookWindowsHookEx(self._hook)
            except Exception:
                pass
            self._hook = None
        self._proc = None
        if self._win_blocked or self._mouse_fixed:
            self.log("🛡 防护：拦截 Win 键 %d 次，鼠标归位 %d 次"
                     % (self._win_blocked, self._mouse_fixed))
        return False


# ════════════════════════════════════════════════════════════════
#  播放引擎（在工作线程里跑）
# ════════════════════════════════════════════════════════════════
class Player:
    """按绝对时间轴注入按键

    - countdown: 开始前倒计时秒数（给用户切窗口的时间）
    - guard_pid: 倒计时结束时若前台是本进程，直接中止（防止把按键打进本工具）
    - require_pid: 只允许给这个进程发按键（一般是剑三客户端），前台不是它就中止，
      免得「切晚了」把一堆按键打到浏览器 / 记事本里
    - stop_on_esc: 播放中按 ESC 立即停止
    """

    def __init__(self, events, countdown=3.0, chord_gap_ms=10, hold_ms=8,
                 guard_pid=0, require_pid=0, stop_on_esc=True, log=None, tick=None,
                 backend=None):
        self.events = events
        self.countdown = max(0.0, float(countdown))
        self.chord_gap_ms = chord_gap_ms
        self.hold_ms = hold_ms
        self.guard_pid = guard_pid
        self.require_pid = require_pid
        self.stop_on_esc = stop_on_esc
        self.backend = backend
        self.log = log or (lambda s: None)
        self.tick = tick or (lambda s: None)
        self.should_stop = False

    def stop(self):
        self.should_stop = True

    def _abort_reason(self):
        if self.should_stop:
            return "已停止"
        if self.stop_on_esc and esc_pressed():
            return "按了 ESC，停止演奏"
        return ""

    def run(self):
        """阻塞执行；返回 (是否正常跑完, 说明)"""
        # 2026-12-26 根因修复：剑三客户端以管理员权限运行时，普通进程的
        # PlayGuard 低级钩子在切入游戏后会被 Windows UIPI 跳过，拦不住
        # DD_btn(0) 首次激活附带的 RWin。所以在 3 秒倒计时开始之前
        # （前台仍是普通权限的本软件窗口）就提前预热并吞掉那一下 RWin。
        if self.backend != "sendinput" and not _DDBackend._inited:
            ok, err = prewarm_dd(log=self.log)
            if not ok and self.backend == "dd":
                return False, "DD 驱动不可用：%s" % err

        reason = self._countdown()
        if reason:
            return False, reason

        if self.guard_pid or self.require_pid:
            _hwnd, pid, title = foreground_info()
            if self.guard_pid and pid == self.guard_pid:
                return False, "前台是本工具窗口，请先切到游戏再点开始"
            if self.require_pid and pid != self.require_pid and pid not in jx3_pids():
                return False, "前台不是游戏窗口（当前：%s），没有发送按键" % (
                    (title or "未知窗口")[:18])

        # 先进入 PlayGuard（带 GetMessageW 线程的低级钩子），再初始化注入器，
        # 这样 DD_btn(0) 首次激活可能产生的 RWin 会被安全拦截。
        with PlayGuard(log=self.log) as _guard:
            try:
                inj, backend, note = make_injector(self.hold_ms, force=self.backend)
            except Exception as exc:
                return False, "DD 驱动不可用：%s" % exc
            if backend == "dd":
                self.log("🔧 注入方式：DD 虚拟键鼠驱动（内核级）")
            else:
                self.log("⚠ 注入方式：系统按键（%s），游戏可能拦截这类按键" % note)
            t0 = time.monotonic()
            total = self.events[-1][0] if self.events else 0.0
            done = 0
            last_tick = -1.0
            self.log("▶ 开始演奏，共 %d 组按键，约 %.1f 秒（ESC 可停）"
                     % (len(self.events), total))
            for t, keys in self.events:
                target = t0 + t
                while True:
                    why = self._abort_reason()
                    if why:
                        self.log("⏹ " + why)
                        return False, why
                    left = target - time.monotonic()
                    if left <= 0:
                        break
                    time.sleep(0.002 if left < 0.02 else min(0.02, left))
                try:
                    inj.combo(keys, self.chord_gap_ms)
                except Exception as exc:      # 输入被系统拒绝时不至于整段崩掉
                    self.log("⚠ 按键 %s 失败：%s" % ("".join(keys), exc))
                done += 1
                elapsed = time.monotonic() - t0
                if elapsed - last_tick >= 0.25 or done == len(self.events):
                    last_tick = elapsed
                    self.tick(round(elapsed, 2))
            # 收尾：等最后一个音按完
            time.sleep(self.chord_gap_ms / 1000.0 + 0.05)
            self.tick(total)
        self.log("✅ 演奏完成，用时 %.1f 秒" % (time.monotonic() - t0))
        return True, "完成"

    def _countdown(self):
        left = self.countdown
        while left > 0:
            if self.should_stop:
                return "已取消"
            self.log("⏰ %.0f 秒后开始，请切到游戏窗口…" % max(1, int(round(left))))
            step = min(1.0, left)
            end = time.monotonic() + step
            while time.monotonic() < end:
                if self.should_stop:
                    return "已取消"
                time.sleep(0.02)
            left -= step
        return ""


# ════════════════════════════════════════════════════════════════
#  自检
# ════════════════════════════════════════════════════════════════
def _write_test_midi(path, notes, division=480, tempo_us=500000):
    """写一个最小 format-0 MIDI：notes = [(pitch, start_beat, dur_beats)]"""
    def vlq(v):
        out = [v & 0x7F]
        v >>= 7
        while v:
            out.insert(0, (v & 0x7F) | 0x80)
            v >>= 7
        return bytes(out)

    evs = []
    evs.append((0, b"\xff\x51\x03" + struct.pack(">I", tempo_us)[1:]))
    evs.append((0, b"\xff\x03\x04pian"))
    for pitch, start, dur in notes:
        evs.append((int(start * division), bytes([0x90, pitch, 100])))
        evs.append((int((start + dur) * division), bytes([0x80, pitch, 0])))
    evs.sort(key=lambda e: e[0])
    body = b""
    last = 0
    for tick, data in evs:
        body += vlq(tick - last) + data
        last = tick
    body += b"\x00\xff\x2f\x00"
    track = b"MTrk" + struct.pack(">I", len(body)) + body
    head = b"MThd" + struct.pack(">I", 6) + struct.pack(">HHH", 0, 1, division)
    with open(path, "wb") as f:
        f.write(head + track)


def selftest(verbose=True):
    """不碰游戏、不弹窗，只验解析 / 映射 / 时间轴"""
    import tempfile
    ok = True
    out = []

    def check(name, cond, extra=""):
        nonlocal ok
        ok = ok and bool(cond)
        out.append("%s %s%s" % ("✓" if cond else "✗", name, ("  " + extra) if extra else ""))

    # ① 音高映射：自然音 / 升号 / 降号 / 越界
    k, st = note_keys(60, {"sharp": False, "flat": False})
    check("C4 → Q", k == ["Q"], str(k))
    k, st = note_keys(61, {"sharp": False, "flat": False})
    check("C#4 → +Q 且记住升号", k == ["+", "Q"] and st["sharp"], str(k))
    k, st = note_keys(62, st)
    check("升号后回自然音要按 -", k == ["-", "W"], str(k))
    k, st = note_keys(61, {"sharp": False, "flat": True})
    check("降号状态下弹 C#4 要连按两次 +", k == ["+", "+", "Q"], str(k))
    check("越界音丢弃", note_keys(30, {"sharp": False, "flat": False})[0] == [], "")
    check("最高边界 84 可弹", note_keys(84, {"sharp": False, "flat": False})[0] == ["+", "7"], "")

    d = tempfile.mkdtemp(prefix="jx3piano_")
    mid = os.path.join(d, "t.mid")
    _write_test_midi(mid, [(60, 0, 0.5), (64, 0, 0.5), (67, 0, 0.5), (72, 1, 0.5)])

    # ② 解析
    try:
        song = parse_midi(mid)
        check("解析出 4 个音符", len(song["notes"]) == 4, str(len(song["notes"])))
        check("时长 ≈0.75 秒（120BPM）", abs(song["duration"] - 0.75) < 0.05,
              "%.3f" % song["duration"])
        check("BPM = 120", abs(song["bpm"] - 120) < 0.5, str(song["bpm"]))
    except Exception as exc:
        check("解析 MIDI", False, "%s: %s" % (type(exc).__name__, exc))
        song = {"notes": []}

    # ③ 时间轴
    ev = build_events(song["notes"], speed=2.0, chord_gap_ms=10, min_gap_ms=14)
    check("和弦合成一组", len(ev["events"]) == 2, str(len(ev["events"])))
    check("第一组三个键", ev["events"] and ev["events"][0][1] == ["Q", "E", "T"],
          str(ev["events"][:1]))
    slow = build_events(song["notes"], speed=1.0, chord_gap_ms=10, min_gap_ms=14)
    check("速度 2x 后时轴减半", abs(ev["duration"] * 2 - slow["duration"]) < 0.06,
          "%.3f / %.3f" % (ev["duration"], slow["duration"]))
    check("越界音被跳过可统计", ev["skipped"] == 0, str(ev["skipped"]))

    # ④ 自动八度 + 移调
    high = [{"start": 0.0, "dur": 0.5, "pitch": 96, "track": 0, "ch": 0}]
    ev2 = build_events(high, auto_octave=True)
    check("高八度音自动落回音域", ev2["shift"] == -12 and ev2["notes"] == 1,
          "shift=%s" % ev2["shift"])
    ev3 = build_events(song["notes"], transpose=12)
    check("移调 12 半音后仍可弹", ev3["skipped"] == 0, str(ev3["skipped"]))

    # ⑤ 按键表完整性
    check("28 个白键齐全", len(KEY_MAP) == 28, str(len(KEY_MAP)))
    check("键位无重复", len(set(KEY_MAP.values())) == 28, "")
    check("升号表 21 条", len(SHARP_BASE) == 21, str(len(SHARP_BASE)))

    if verbose:
        for line in out:
            print("  " + line)
    return ok, out


if __name__ == "__main__":
    import sys
    if "--selftest" in sys.argv:
        good, _ = selftest()
        print("piano_tool selftest:", "PASS" if good else "FAIL")
        sys.exit(0 if good else 1)
    print(__doc__)
