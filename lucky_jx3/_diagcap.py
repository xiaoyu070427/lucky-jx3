# -*- coding: utf-8 -*-
"""诊断用（仅当环境变量 JX3_DIAGCAP 存在时启用）：崩溃现场采集 + 自动交互。

不参与正常功能；打包版里靠 JX3_DIAGCAP / JX3_DIAG_AUTO 环境变量激活。
"""
import ctypes, os, json, time, struct, sys, traceback
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_ucrt = ctypes.CDLL("ucrtbase.dll")

_REGS = ["Rax","Rcx","Rdx","Rbx","Rsp","Rbp","Rsi","Rdi","R8","R9","R10","R11","R12","R13","R14","R15","Rip"]
_SIGS = {"SIGILL": 4, "SIGFPE": 8, "SIGSEGV": 11, "SIGABRT": 22}
_veh_ref = None
_sig_ref = None
_out_dir = ""
_mods = []
_busy = [False]


class _EXCEPTION_RECORD(ctypes.Structure):
    _fields_ = [
        ("ExceptionCode", wintypes.DWORD),
        ("ExceptionFlags", wintypes.DWORD),
        ("ExceptionRecord", ctypes.c_void_p),
        ("ExceptionAddress", ctypes.c_void_p),
        ("NumberParameters", wintypes.DWORD),
        ("ExceptionInformation", ctypes.c_void_p * 15),
    ]


class _EXCEPTION_POINTERS(ctypes.Structure):
    _fields_ = [("ExceptionRecord", ctypes.POINTER(_EXCEPTION_RECORD)),
                ("ContextRecord", ctypes.c_void_p)]


class _MODULEINFO(ctypes.Structure):
    _fields_ = [("lpBaseOfDll", ctypes.c_void_p), ("SizeOfImage", wintypes.DWORD),
                ("lpEntryPoint", ctypes.c_void_p)]


class _MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD), ("__a1", wintypes.DWORD),
                ("RegionSize", ctypes.c_size_t), ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD), ("Type", wintypes.DWORD), ("__a2", wintypes.DWORD)]


_PROTO = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.POINTER(_EXCEPTION_POINTERS))
_SIGCB = ctypes.CFUNCTYPE(None, ctypes.c_int)
_k32.AddVectoredExceptionHandler.argtypes = [wintypes.ULONG, _PROTO]
_k32.AddVectoredExceptionHandler.restype = ctypes.c_void_p
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetCurrentProcessId.restype = wintypes.DWORD
_k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.ReadProcessMemory.restype = wintypes.BOOL
_psapi.EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_psapi.GetModuleBaseNameW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
_psapi.GetModuleInformation.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_MODULEINFO), wintypes.DWORD]
_psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]


def _snapshot_modules():
    arr = (ctypes.c_void_p * 1024)()
    need = wintypes.DWORD()
    h = _k32.GetCurrentProcess()
    out = []
    try:
        if _psapi.EnumProcessModules(h, arr, ctypes.sizeof(arr), ctypes.byref(need)):
            n = min(need.value // ctypes.sizeof(ctypes.c_void_p), 1024)
            for i in range(n):
                mi = _MODULEINFO()
                if _psapi.GetModuleInformation(h, arr[i], ctypes.byref(mi), ctypes.sizeof(mi)):
                    b1 = ctypes.create_unicode_buffer(260)
                    _psapi.GetModuleBaseNameW(h, arr[i], b1, 260)
                    b2 = ctypes.create_unicode_buffer(520)
                    _psapi.GetModuleFileNameExW(h, arr[i], b2, 520)
                    out.append({"base": arr[i] or 0, "size": mi.SizeOfImage, "name": b1.value, "path": b2.value})
    except Exception:
        pass
    return out


def _read_mem(addr, size):
    out = bytearray()
    buf = (ctypes.c_char * 0x10000)()
    got = ctypes.c_size_t(0)
    cur = addr
    end = addr + size
    try:
        while cur < end:
            mbi = _MBI()
            if not _k32.VirtualQuery(cur, ctypes.byref(mbi), ctypes.sizeof(mbi)):
                break
            if mbi.State != 0x1000 or (mbi.Protect & 0x301) or mbi.Protect == 0:
                cur = (mbi.BaseAddress or cur) + mbi.RegionSize
                if cur <= addr:
                    break
                continue
            reg_end = (mbi.BaseAddress or cur) + mbi.RegionSize
            chunk = min(end, reg_end) - cur
            while chunk > 0:
                n = min(chunk, 0x10000)
                ok = _k32.ReadProcessMemory(_k32.GetCurrentProcess(), ctypes.c_void_p(cur),
                                            ctypes.c_void_p(ctypes.addressof(buf)), n, ctypes.byref(got))
                if not ok or got.value == 0:
                    return bytes(out)
                out += ctypes.string_at(ctypes.addressof(buf), got.value)
                cur += got.value
                chunk -= got.value
    except Exception:
        pass
    return bytes(out)


def _write_snapshot(tag, code, addr, params, regs, rsp):
    try:
        stack = _read_mem(rsp, 0x20000)
        ts = time.strftime("%H%M%S")
        pid = os.getpid()
        base = os.path.join(_out_dir, "%s_%d_%s" % (tag, pid, ts))
        meta = {"code": code, "addr": addr, "nparam": len(params), "params": params,
                "regs": regs, "stack_base": rsp, "stack_len": len(stack),
                "modules": _mods, "ts": ts}
        with open(base + ".json", "w", encoding="utf-8") as f:
            json.dump(meta, f)
        with open(base + ".stack", "wb") as f:
            f.write(stack)
        _log("%s snapshot -> %s (stack %d)" % (tag, base, len(stack)))
    except Exception:
        pass


def _dump_py(tag):
    try:
        pf = os.path.join(_out_dir, "py_%d_%s_%s.txt" % (os.getpid(), time.strftime("%H%M%S"), tag))
        with open(pf, "w", encoding="utf-8") as f:
            f.write("diag %s\n" % tag)
            try:
                import faulthandler
                faulthandler.dump_traceback(file=f, all_threads=True)
            except Exception:
                traceback.print_stack(file=f)
    except Exception:
        pass


def _veh(pei):
    try:
        er = pei.contents.ExceptionRecord.contents
        code = er.ExceptionCode
        # 只接管真正的致命 SEH（AV/除零/栈溢出/非法指令等）；
        # C++ 异常 0xE06D7363 等正常控制流绝不能拦（会重入卡死）
        if code not in (0xC0000005, 0xC00000FD, 0xC0000094, 0xC000001D,
                        0xC000008C, 0xC0000095, 0xC0000096, 0xC0000006,
                        0xC0000025, 0xC0000026):
            return 0
        if _busy[0]:
            return 0
        _busy[0] = True
        ctx = pei.contents.ContextRecord
        vals = struct.unpack("<17Q", ctypes.string_at(ctx + 0x78, 17 * 8))
        regs = dict(zip(_REGS, vals))
        params = [er.ExceptionInformation[i] for i in range(er.NumberParameters)]
        _dump_py("veh_%08x" % code)
        _write_snapshot("veh_%08x" % code, code, er.ExceptionAddress, params, regs, regs["Rsp"])
    except Exception:
        pass
    return 0


def _sig(signum):
    try:
        if _busy[0]:
            return
        _busy[0] = True
        _dump_py("sig_%d" % signum)
        buf = (ctypes.c_ubyte * 0x500)()
        fn = getattr(_k32, "RtlCaptureContext", None)
        if fn is None:
            fn = ctypes.WinDLL("ntdll", use_last_error=True).RtlCaptureContext
        fn.argtypes = [ctypes.c_void_p]
        fn(ctypes.cast(buf, ctypes.c_void_p))
        vals = struct.unpack_from("<17Q", bytes(buf)[0x78:0x78 + 136])
        regs = dict(zip(_REGS, vals))
        _write_snapshot("sig_%d" % signum, 0x80000000 | signum, regs["Rip"], [], regs, regs["Rsp"])
    except Exception:
        pass
    finally:
        _busy[0] = False


def _log(msg):
    try:
        with open(os.path.join(_out_dir, "diag.log"), "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass


def install():
    global _veh_ref, _sig_ref, _out_dir, _mods
    try:
        _out_dir = os.environ.get("JX3_DIAG_DIR") or os.path.join(
            os.environ.get("APPDATA", os.path.expanduser("~")), "JX3KeyMover", "diag")
        os.makedirs(_out_dir, exist_ok=True)
        _mods = _snapshot_modules()
        # 注意：VEH 回调会进入 Python；Qt windows 平台启动期在非 Python 线程上会抛 C++ 异常，
        # 回调抢 GIL 会卡死。这里不装 VEH；abort() 由下面的 CRT 信号处理器抓。
        _veh_ref = None
        _sig_ref = _SIGCB(_sig)
        for _nm, _num in _SIGS.items():
            try:
                _ucrt.signal(_num, _sig_ref)
            except Exception:
                pass
        _log("diagcap installed pid=%d out=%s" % (os.getpid(), _out_dir))
        if os.environ.get("JX3_DIAG_GC"):
            import gc
            def _cb(phase, info):
                if phase == "start":
                    _log("gc start gen=%s" % info.get("generation"))
                else:
                    _log("gc stop gen=%s collected=%s uncollectable=%s" % (
                        info.get("generation"), info.get("collected"), info.get("uncollectable")))
            gc.callbacks.append(_cb)
        if os.environ.get("JX3_DIAG_SAVEALL"):
            import gc
            gc.set_debug(gc.DEBUG_SAVEALL)
    except Exception as e:
        _log("install err %r" % (e,))
    return _out_dir


def _dump_garbage(tag):
    try:
        import gc, shiboken6
        gc.collect()
        g = gc.garbage
        import collections
        c = collections.Counter(type(o).__name__ for o in g)
        _log("GARBAGE[%s] n=%d %s" % (tag, len(g), dict(c.most_common(20))))
        for o in g[:400]:
            t = type(o)
            mod = getattr(t, "__module__", "") or ""
            if mod.startswith(("PySide6", "shiboken6")):
                try:
                    valid = shiboken6.isValid(o)
                except Exception:
                    valid = "?"
                nm = ""
                try:
                    if hasattr(o, "objectName"):
                        nm = o.objectName()
                except Exception:
                    pass
                _log("  QT %s.%s name=%r valid=%s" % (mod, t.__name__, nm, valid))
    except Exception as e:
        _log("dump_garbage err %r" % (e,))


def run_auto(w):
    """环境变量 JX3_DIAG_AUTO 指定自动动作（诊断 exe 用）。"""
    try:
        mode = os.environ.get("JX3_DIAG_AUTO", "")
        if not mode:
            return
        from PySide6.QtWidgets import QPushButton
        from PySide6.QtCore import QTimer
        _log("auto start mode=%s" % mode)

        def _click_snap():
            try:
                w._switch_page(16)
                _log("switched page16")
                btns = [b for b in w.findChildren(QPushButton)
                        if b.text() == "秘境统计" and b.isVisible()]
                _log("snap buttons=%d" % len(btns))
                if btns:
                    b = btns[0]
                    try:
                        from PySide6.QtCore import QPoint
                        gp = b.mapToGlobal(QPoint(b.width() // 2, b.height() // 2))
                        _log("snap btn rect=(%d,%d %dx%d) center_global=(%d,%d)" % (
                            b.x(), b.y(), b.width(), b.height(), gp.x(), gp.y()))
                    except Exception:
                        pass
                    if os.environ.get("JX3_DIAG_MOUSE"):
                        try:
                            import ctypes
                            from PySide6.QtCore import QPoint
                            gp = b.mapToGlobal(QPoint(b.width() // 2, b.height() // 2))
                            u = ctypes.windll.user32
                            u.SetCursorPos(int(gp.x()), int(gp.y()))
                            import time as _t
                            _t.sleep(0.15)
                            u.mouse_event(2, 0, 0, 0, 0)   # left down
                            _t.sleep(0.05)
                            u.mouse_event(4, 0, 0, 0, 0)   # left up
                            _log("mouse clicked snap tab")
                        except Exception as _e:
                            _log("mouse click err %r" % (_e,))
                    else:
                        b.click()
                        _log("clicked snap tab")
            except Exception:
                _log("click_snap err %s" % traceback.format_exc(limit=4))
            if mode == "snapgc":
                def _force(i=[0]):
                    try:
                        import gc
                        n = gc.collect()
                        _log("forced gc %d -> %d" % (i[0], n))
                    except Exception as _e:
                        _log("gc err %r" % (_e,))
                    i[0] += 1
                    if i[0] < 4:
                        QTimer.singleShot(300, _force)
                    elif os.environ.get("JX3_DIAG_QUIT"):
                        QTimer.singleShot(300, _quit)
                QTimer.singleShot(600, _force)
                return
            if os.environ.get("JX3_DIAG_SAVEALL") or os.environ.get("JX3_DIAG_GARBAGE"):
                QTimer.singleShot(800, lambda: _dump_garbage("after_snap"))
            if os.environ.get("JX3_DIAG_QUIT"):
                QTimer.singleShot(1500, _quit)

        def _quit():
            _log("auto quit")
            try:
                w._real_quit = True
                w.no_save = True
                w.close()
            except Exception:
                pass
            QTimer.singleShot(300, lambda: os._exit(0))

        if mode in ("snap", "snapgc", "snap_garbage", "snap_saveall"):
            QTimer.singleShot(3000, _click_snap)
        elif mode == "tour":
            steps = []
            def _mk(fn):
                return fn
            def s1():
                try:
                    w._switch_page(16)
                except Exception:
                    pass
            def s2():
                try:
                    w._switch_page(4)
                    for pb in w.findChildren(__import__("jx3_keymover").PickButton)[:3]:
                        pb._popup()
                        pb._popup()
                        if pb._pop:
                            pb._pop.hide()
                except Exception as e:
                    _log("tour pick err %r" % (e,))
            def s3():
                try:
                    w._switch_page(16)
                    btns = [b for b in w.findChildren(QPushButton)
                            if b.text() == "秘境统计" and b.isVisible()]
                    if btns:
                        btns[0].click()
                except Exception as e:
                    _log("tour snap err %r" % (e,))
            seq = [s1, s2, s3]
            def run_idx(i=[0]):
                try:
                    if i[0] < len(seq):
                        _log("tour step %d" % i[0])
                        seq[i[0]]()
                        i[0] += 1
                        QTimer.singleShot(1200, run_idx)
                    else:
                        if os.environ.get("JX3_DIAG_GARBAGE"):
                            _dump_garbage("tour_end")
                        _log("tour done")
                        if os.environ.get("JX3_DIAG_QUIT", "1") == "1":
                            QTimer.singleShot(500, _quit)
                except Exception as e:
                    _log("tour err %r" % (e,))
            QTimer.singleShot(3500, run_idx)
    except Exception:
        _log("run_auto err %s" % traceback.format_exc(limit=4))
