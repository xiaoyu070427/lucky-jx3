# -*- coding: utf-8 -*-
"""硬件监控采集（纯标准库 + ctypes，不引入 psutil / WMI / pywin32）

为什么不用现成的库：
  psutil 要额外装包（打包变大、火绒偶尔会拦），WMI 在部分机器上还要求管理员。
  这里全部走 Windows 自带 DLL，打包版不会多一个依赖。

各项口径（都跟任务管理器和 iGame Center 的 OSD 条对过数）：
  内存      GlobalMemoryStatusEx                iGame「24.6GB 77%」= 已用/物理总量
  CPU 占用  GetSystemTimes 增量                 与任务管理器一致
  CPU 频率  PDH `% Processor Performance` × 基准  注册表 ~MHz 是基准（2112MHz）
  GPU       NVML（nvml.dll，显卡驱动自带）       1935MHz / 75°C / 93%
            没有 NVML 才退 nvidia-smi，且 2 秒才起一次进程
  CPU 温度  两条路，都要过 ring0：
            ① 自家 WinRing0 驱动（跟 iGame Center 同款）直读 MSR 0x1B1
            ② 没装就跟 HWiNFO / Afterburner 的传感器共享内存搭便车
            ACPI 热区（MSAcpi_ThermalZoneTemperature）是主板温区不是核心，本机恒 28℃，不用
  网速      GetIfTable2 里 HardwareInterface 的收发字节增量
            必须只算硬件网卡：Hyper-V / WFP / QoS 这些虚拟接口会把同一份流量
            重复上报好几遍（实测同一网卡会同时出现 3 条记录，加起来正好 3 倍）

MIB_IF_ROW2 在 x64 上是 1352 字节，字段太多手写容易错位，这里按实测偏移读。
"""
import ctypes
import ctypes.wintypes as wt
import os
import re
import subprocess
import time

__all__ = ["Monitor", "fmt_ghz", "fmt_speed", "fmt_gb", "cpu_name",
           "short_cpu", "short_gpu", "CPU_TEMP_NOTE",
           "Ring0", "ring0_state", "ring0_driver_file", "install_ring0"]

CPU_TEMP_NOTE = "核心温度要 ring0 驱动，点「安装驱动」装一次就行"

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_pdh = ctypes.WinDLL("pdh", use_last_error=True)
_iphlp = ctypes.WinDLL("iphlpapi")

# 共享内存那几个 API：x64 下句柄和指针都是 64 位，不声明 restype 会被截成 32 位，
# 表面看打开成功，一 MapViewOfFile 就崩。
_k32.OpenFileMappingW.restype = wt.HANDLE
_k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
_k32.MapViewOfFile.restype = ctypes.c_void_p
_k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
_k32.UnmapViewOfFile.restype = wt.BOOL
_k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
_k32.CloseHandle.argtypes = [wt.HANDLE]


class _MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wt.DWORD), ("alignment1", wt.DWORD),
                ("RegionSize", ctypes.c_size_t), ("State", wt.DWORD),
                ("Protect", wt.DWORD), ("Type", wt.DWORD), ("alignment2", wt.DWORD)]


def _view_size(addr):
    """共享内存视图的可读长度（用来挡住越界读）"""
    mbi = _MBI()
    if _k32.VirtualQuery(ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi)):
        return int(mbi.RegionSize or 0)
    return 0


PDH_FMT_DOUBLE = 0x00000200
IF_ROW_STRIDE = 1352
IF_ROW_CNT_OFF = 8          # MIB_IF_TABLE2.Table 相对结构体起始的偏移
IF_ALIAS_OFF = 28
IF_TYPE_OFF = 1128
IF_FLAGS_OFF = 1152         # InterfaceAndOperStatusFlags（bit0 = HardwareInterface）
IF_MTU_OFF = 1124
IF_IN_OCTETS_OFF = 1208
IF_OUT_OCTETS_OFF = 1216
IF_TYPE_SOFTWARE_LOOPBACK = 24


# ── 内存 ────────────────────────────────────────────
class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def read_memory():
    """返回 (总量GB, 已用GB, 百分比)"""
    m = _MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    if not _k32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return 0.0, 0.0, 0
    total = m.ullTotalPhys / 1073741824.0
    used = (m.ullTotalPhys - m.ullAvailPhys) / 1073741824.0
    return total, used, int(m.dwMemoryLoad)


# ── 温度：接管本机已有监控软件的共享内存 ──────────────
#
# 为什么必须绕：Intel / AMD 的核心温度在 MSR 里（Intel 是 0x1A2 的
# IA32_PACKAGE_THERM_STATUS），只有 ring0 能读，所以 HWiNFO、AIDA64、HWMonitor、
# 鲁大师、iGame Center 这些软件全都往系统里装一个签名内核驱动。普通进程不装驱动
# 就永远拿不到核心温度 —— 这不是权限没提够，是硬件层面就没这个用户态接口
# （ACPI 那条 MSAcpi_ThermalZoneTemperature 是主板温区，不是核心，本机恒 28℃）。
#
# 所以走「搭便车」：HWiNFO / Afterburner 都把自己采好的传感器挂在一块全局共享内存
# 上，结构是公开的，任何进程都能只读打开。装了其中任何一个，这里就能拿到温度，
# 不需要额外权限、不需要再装东西。

class HwInfoSm:
    """HWiNFO 传感器共享内存（HWiNFO 里勾了「Settings → 共享内存」才存在）

    结构体是官方 SDK 头文件里的 HWiNFO_SENSORS_SHARED_MEM2：
        40 来字节的头 + 传感器数组 + 读数数组
    每个元素的步长由头里的 dwSizeOf*Element 给出 —— 按步长走，就不用去赌
    结构体的对齐方式（x64 下 time_t 是 8 字节，头里的字段偏移会跟着变）。
    """

    SIG = 0x53695748                # 'HWiS'
    MAP_READ = 0x0004
    TYPE_TEMP = 1                   # SENSOR_READING_TYPE_TEMPERATURE
    NAMES = ("Global\\HWiNFO_SENS_SM2", "Global\\HWiNFO_SENS_SM",
             "Local\\HWiNFO_SENS_SM2", "Local\\HWiNFO_SENS_SM")

    def __init__(self):
        self._h = None
        self._p = None
        self._size = 0
        self._layout = None         # (sensor_off, sensor_sz, n_sensor, read_off, read_sz, n_read)
        self._name = ""
        self.source = ""
        self._stamp = 0.0
        self._hot = None            # 上次命中的 (读数基址, 数值偏移)，省掉重复遍历

    # ── 映射 ──
    def _close(self):
        try:
            if self._p:
                _k32.UnmapViewOfFile(self._p)
        except Exception:
            pass
        try:
            if self._h:
                _k32.CloseHandle(self._h)
        except Exception:
            pass
        self._h = self._p = None
        self._size = 0
        self._layout = None

    def _open(self):
        self._close()
        for name in self.NAMES:
            h = _k32.OpenFileMappingW(self.MAP_READ, False, name)
            if not h:
                continue
            p = _k32.MapViewOfFile(h, self.MAP_READ, 0, 0, 0)
            if not p:
                _k32.CloseHandle(h)
                continue
            self._h, self._p, self._name = h, p, name
            self._size = _view_size(p)
            self._layout = self._parse_header()
            if self._layout:
                self.source = "HWiNFO"
                return True
            self._close()
        return False

    def _u32(self, off):
        return ctypes.cast(self._p + off, ctypes.POINTER(ctypes.c_uint32))[0]

    def _parse_header(self):
        """头里的字段位置取决于 time_t 的对齐，两套偏移都试一遍，用合理性校验挑一个"""
        if self._size < 48 or self._u32(0) != self.SIG:
            return None
        for pad in (0, 8):          # pack=1（无填充） / 自然对齐（time_t 后补 8）
            s_off = self._u32(16 + pad)
            s_sz = self._u32(20 + pad)
            n_s = self._u32(24 + pad)
            r_off = self._u32(28 + pad)
            r_sz = self._u32(32 + pad)
            n_r = self._u32(36 + pad)
            ok = (40 <= s_off < self._size and 64 <= s_sz <= 1024 and 0 < n_s <= 512
                  and s_off <= r_off < self._size and 200 <= r_sz <= 2048
                  and 0 < n_r <= 20000
                  and r_off + r_sz * n_r <= self._size + r_sz)
            if ok:
                return (s_off, s_sz, n_s, r_off, r_sz, n_r)
        return None

    def _str(self, off, n):
        raw = ctypes.string_at(self._p + off, n)
        return raw.split(b"\x00", 1)[0].decode("utf-8", "ignore").strip()

    def _sensor_name(self, sid):
        """传感器（芯片）名，例如「CPU [#0]: Intel Core i7-12700」"""
        s_off, s_sz, n_s = self._layout[0], self._layout[1], self._layout[2]
        for i in range(min(n_s, 512)):
            base = s_off + i * s_sz
            if self._u32(base) != sid:
                continue
            # dwSensorID / dwSensorInst 各 4 字节，后面是两个 128 字节的名字
            user = self._str(base + 8 + 128, 128)
            return user or self._str(base + 8, 128)
        return ""

    def value(self):
        """返回 CPU 温度（摄氏度）或 None。每秒调一次，命中缓存后只有几微秒"""
        now = time.time()
        if self._p is None or not self._layout or now - self._stamp > 5.0:
            self._stamp = now
            self._hot = None
            if not self._open():
                return None
        r_sz = self._layout[4]
        # 命中上次那条读数就直接读，省掉遍历两万条的功夫
        if self._hot is not None:
            base, voff = self._hot
            if base + r_sz <= self._size and voff + 8 <= self._size:
                v = ctypes.cast(self._p + voff, ctypes.POINTER(ctypes.c_double))[0]
                if 0.0 < v < 130.0:
                    return v
            self._hot = None
        r_off, n_r = self._layout[3], self._layout[5]
        best = None
        best_rank = 99
        best_hot = None
        for i in range(min(n_r, 20000)):
            base = r_off + i * r_sz
            if self._u32(base + 8) != self.TYPE_TEMP:
                continue
            val_off = base + 288          # 12 + 128 + 128 + 16，再按 8 字节对齐
            if val_off + 8 > self._size:
                continue
            v = ctypes.cast(self._p + val_off, ctypes.POINTER(ctypes.c_double))[0]
            if not (0.0 < v < 130.0):
                continue
            label = self._str(base + 140, 128) or self._str(base + 12, 128)
            low = label.lower()
            if "gpu" in low or "显存" in label:
                continue
            # 优先级：CPU Package > Tctl/Tdie > 任意 CPU 温度 > 芯片名带 CPU
            if "package" in low and ("cpu" in low or "core" in low):
                rank = 0
            elif "tctl" in low or "tdie" in low:
                rank = 1
            elif "cpu" in low:
                rank = 2
            elif "cpu" in self._sensor_name(self._u32(base + 4)).lower():
                rank = 3
            else:
                continue
            if rank < best_rank:
                best_rank, best, best_hot = rank, v, (base, val_off)
        self._stamp = now
        self._hot = best_hot
        return best


class MahmSm:
    """MSI Afterburner 的硬件监控共享内存（装了 Afterburner 才有）

    头是 MAHM_SHARED_MEMORY_HEADER，里面按条目走，每条 szSrcName 是数据源名
    （"CPU" / "GPU1" ...）、szSrcUnits 是单位（"°C"），data 是放大 1000 倍的值。
    """

    SIG = 0x4D41484D                # 'MAHM'
    MAP_READ = 0x0004
    NAMES = ("Global\\MAHMSharedMemory", "Local\\MAHMSharedMemory")
    ENTRY_STRIDE = 4 * 260 + 8      # 5 个 char[MAX_PATH=260] + float data，实测 1048

    def __init__(self):
        self._h = None
        self._p = None
        self._size = 0
        self.source = ""
        self._stamp = 0.0

    def _close(self):
        try:
            if self._p:
                _k32.UnmapViewOfFile(self._p)
        except Exception:
            pass
        try:
            if self._h:
                _k32.CloseHandle(self._h)
        except Exception:
            pass
        self._h = self._p = None

    def _open(self):
        self._close()
        for name in self.NAMES:
            h = _k32.OpenFileMappingW(self.MAP_READ, False, name)
            if not h:
                continue
            p = _k32.MapViewOfFile(h, self.MAP_READ, 0, 0, 0)
            if not p:
                _k32.CloseHandle(h)
                continue
            self._h, self._p = h, p
            self._size = _view_size(p)
            if self._u32(0) == self.SIG:
                self.source = "Afterburner"
                return True
            self._close()
        return False

    def _u32(self, off):
        try:
            return ctypes.cast(self._p + off, ctypes.POINTER(ctypes.c_uint32))[0]
        except Exception:
            return 0

    def _str(self, off, n):
        try:
            raw = ctypes.string_at(self._p + off, n)
        except Exception:
            return ""
        return raw.split(b"\x00", 1)[0].decode("utf-8", "ignore").strip()

    def value(self):
        now = time.time()
        if self._p is None:
            if now - self._stamp < 10.0:      # 没装 Afterburner 就别每秒去敲一次
                return None
            self._stamp = now
            if not self._open():
                return None
        self._stamp = now
        # 头里分两段：先是 GPU 条目，再是风扇/电源（FPU）条目 —— CPU 温度在第二段
        header = self._u32(8)
        segs = ((self._u32(12), self._u32(16)), (self._u32(20), self._u32(24)))
        if not (60 < header < self._size):
            return None
        off = header
        for num, stride in segs:
            if not (0 < num <= 256) or not (200 <= stride <= 4096):
                continue
            for i in range(num):
                base = off + i * stride
                if base + 1310 > self._size:
                    break
                src = self._str(base, 260)
                unit = self._str(base + 260, 260)
                if src.upper() != "CPU" or "°C" not in unit:
                    continue
                data = ctypes.cast(self._p + base + 1300,
                                   ctypes.POINTER(ctypes.c_float))[0]
                v = data / 1000.0 if abs(data) > 200 else data
                if 0.0 < v < 130.0:
                    return v
            off += num * stride
        return None


# ── 温度：装 WinRing0 自己读 MSR（iGame Center 用的就是它）──────
#
# iGame 能显示 CPU 温度不是它自己算的：安装目录里躺着
#   iGameCenter\iGameCenter\WinRing0x64.sys
# （OpenLibSys 1.2.0.5，签名者 Noriyuki MIYAZAKI —— CrystalDiskInfo 的作者）。
# 这是个 ring0 驱动，装起来后设备名固定 \\.\WinRing0_1_2_0，用户态发
# IOCTL_OLS_READ_MSR 就能读任意 MSR：
#   0x1A2 IA32_TEMPERATURE_TARGET    bits 23:16 = TjMax（本机 100）
#   0x1B1 IA32_PACKAGE_THERM_STATUS  bits 22:16 = 距 TjMax 的读数
#   → 核心温度 = TjMax - 读数
# 设备默认 DACL 只放行管理员，普通进程 open 直接报 5(ACCESS_DENIED)；
# 所以安装那一步顺手用 SDDL 把设备 DACL 改成 Everyone 可读写，之后普通权限就能
# 读，不用每次开机都 UAC。

RING0_DEV = "\\\\.\\WinRing0_1_2_0"
RING0_SVC = "JX3Ring0"
_IOCTL_READ_MSR = 0x9C402084        # CTL_CODE(40000, 0x821, METHOD_BUFFERED, ANY)
_MSR_TEMPERATURE_TARGET = 0x1A2
_MSR_PACKAGE_THERM_STATUS = 0x1B1

_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                             wt.DWORD, wt.DWORD, wt.HANDLE]
_k32.DeviceIoControl.restype = wt.BOOL
_k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                 ctypes.c_void_p, wt.DWORD,
                                 ctypes.POINTER(wt.DWORD), ctypes.c_void_p]


class _MsrIn(ctypes.Structure):
    _fields_ = [("Register", wt.DWORD)]


class _MsrOut(ctypes.Structure):
    # WinRing0 的 OLS_READ_MSR 回的是 {eax, edx}：**先低 32 位，再高 32 位**。
    # 早先按 {high, low} 理解，拼出来的 64 位高低错位，0x1B1 的读数被移没了，
    # 算出来的温度恒等于 TjMax（本机 100°C）。字段名保持低/高，顺序别动。
    _fields_ = [("Low", wt.DWORD), ("High", wt.DWORD)]


class Ring0:
    """WinRing0 通道。open() 失败就记下错误码，等下轮再试（别每秒刷一遍）"""

    def __init__(self):
        self.h = None
        self.err = 0
        self.tjmax = None
        self.source = "WinRing0 驱动"
        self._cool = 0.0

    def reset(self):
        if self.h:
            try:
                _k32.CloseHandle(self.h)
            except Exception:
                pass
        self.h = None
        self.tjmax = None

    def open(self):
        if self.h:
            return True
        if time.time() < self._cool:        # 失败了先冷 5 秒，别每秒都撞一次
            return False
        h = _k32.CreateFileW(RING0_DEV, 0xC0000000, 0, None, 3, 0, None)
        if not h or h == wt.HANDLE(-1).value:
            self.err = ctypes.get_last_error()
            self.h = None
            self._cool = time.time() + 5.0
            return False
        self.h = h
        self.err = 0
        return True

    def read_msr(self, reg):
        if not self.open():
            return None
        i, o, got = _MsrIn(reg), _MsrOut(), wt.DWORD(0)
        if not _k32.DeviceIoControl(self.h, _IOCTL_READ_MSR, ctypes.byref(i), 4,
                                    ctypes.byref(o), 8, ctypes.byref(got), None):
            return None
        return (o.High << 32) | o.Low

    def temp(self):
        """包温度；读不到返回 None"""
        if not self.open():
            return None
        if self.tjmax is None:
            v = self.read_msr(_MSR_TEMPERATURE_TARGET)
            if v is None:
                return None
            t = (v >> 16) & 0xFF
            self.tjmax = t if 50 <= t <= 120 else 100
        v = self.read_msr(_MSR_PACKAGE_THERM_STATUS)
        if v is None:
            return None
        d = (v >> 16) & 0x7F
        t = float(self.tjmax - d)
        return t if 0.0 < t < 130.0 else None


def ring0_driver_file():
    """驱动文件：包内 drv 目录优先，其次本机 iGame 目录（装了 iGame 就有现成的）"""
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [os.path.join(here, "drv", "WinRing0x64.sys"),
             os.path.join(here, "WinRing0x64.sys")]
    for root in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramW6432", r"C:\Program Files"),
                 r"E:\Program Files", r"D:\Program Files"):
        cands.append(os.path.join(root, "iGameCenter", "iGameCenter",
                                  "WinRing0x64.sys"))
    for p in cands:
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 8000:
                return p
        except OSError:
            pass
    return ""


def ring0_state():
    """(是否已可读, 温度或 None) —— 不装驱动也能用来判断当前状态"""
    r = Ring0()
    ok = r.open()
    v = r.temp() if ok else None
    r.reset()
    return ok, v


_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.DWORD)]
_adv.GetSecurityDescriptorDacl.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(wt.BOOL),
    ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.BOOL)]
_adv.SetSecurityInfo.argtypes = [
    wt.HANDLE, ctypes.c_int, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    ctypes.c_void_p, ctypes.c_void_p]
_k32.LocalFree.argtypes = [ctypes.c_void_p]
_k32.GetLastError.restype = wt.DWORD

SE_KERNEL_OBJECT = 6
DACL_SECURITY_INFORMATION = 0x00000004
GENERIC_ALL = 0x10000000


def _relax_device_acl():
    """把设备 DACL 改成 Everyone 可读写 → 以后普通权限也能读 MSR（只做一次）"""
    h = _k32.CreateFileW(RING0_DEV, GENERIC_ALL, 0, None, 3, 0, None)
    if not h or h == wt.HANDLE(-1).value:
        return False
    try:
        sd = ctypes.c_void_p()
        if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                "D:(A;;GA;;;WD)", 1, ctypes.byref(sd), None):
            return False
        try:
            present, dacl, defaulted = wt.BOOL(), ctypes.c_void_p(), wt.BOOL()
            if not _adv.GetSecurityDescriptorDacl(
                    sd, ctypes.byref(present), ctypes.byref(dacl),
                    ctypes.byref(defaulted)):
                return False
            return bool(_adv.SetSecurityInfo(h, SE_KERNEL_OBJECT,
                                             DACL_SECURITY_INFORMATION,
                                             None, None, dacl, None) == 0)
        finally:
            _k32.LocalFree(sd)
    finally:
        _k32.CloseHandle(h)


def _is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def install_ring0(path=""):
    """装 WinRing0 驱动并放通设备权限 —— 必须管理员。

    返回 (ok, 说明)。装完 Ring0().temp() 能直接出数才算成功。
    """
    if not _is_admin():
        return False, "需要管理员权限"
    # 已经有 WinRing0 在跑（iGame / HWiNFO 装的都算）就不用再装一份：
    # 设备名是驱动内部固定的，再加载一份反而会撞名。放通 DACL 就够了。
    r = Ring0()
    if r.open():
        v = r.temp()
        r.reset()
        if v is not None:
            _relax_device_acl()
            return True, "%.0f°C" % v
    src = path or ring0_driver_file()
    if not src:
        return False, "找不到 WinRing0x64.sys"
    drv_dir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "drivers")
    dst = os.path.join(drv_dir, RING0_SVC + ".sys")
    try:
        with open(src, "rb") as f:
            data = f.read()
        with open(dst, "wb") as f:
            f.write(data)
    except OSError as e:
        return False, "复制驱动失败：%s" % e

    def _sc(*args):
        try:
            return subprocess.run(["sc"] + list(args), capture_output=True,
                                  text=True, timeout=20,
                                  creationflags=0x08000000)
        except Exception:
            return None

    bin_path = "\\SystemRoot\\System32\\drivers\\" + RING0_SVC + ".sys"
    # 以前是「有服务就只 start、没有才 create」。上一版留在系统里的服务可能停在
    # 坏状态（STOPPED + WIN32_EXIT_CODE 1450 那种），这时再 start 一次照样失败，
    # 用户看到的就是「点了安装驱动没反应」。这里干脆清掉重建，服务名是我们自己的。
    _sc("stop", RING0_SVC)
    _sc("delete", RING0_SVC)
    cr = None
    for i in range(3):
        # 刚 stop/delete 时服务对象可能还没释放，create 会报「已标记删除」，
        # 隔一秒再试，最多三次
        cr = _sc("create", RING0_SVC, "type=", "kernel", "start=", "auto",
                 "binPath=", bin_path, "DisplayName=", "JX3 Sensor Ring0")
        if cr is not None and cr.returncode == 0:
            break
        time.sleep(1.0 + i)
    st = _sc("start", RING0_SVC)
    for _ in range(20):
        time.sleep(0.15)
        if Ring0().open():
            break
    if not _relax_device_acl():
        pass                                # 管理员下本来就能读，放权失败不影响自己用
    r = Ring0()
    v = r.temp()
    r.reset()
    if v is not None:
        return True, "%.0f°C" % v
    lines = []
    for q in (st, _sc("query", RING0_SVC)):
        if q is not None:
            lines += [ln.strip() for ln in ((q.stdout or "") + (q.stderr or "")).splitlines()
                      if ln.strip()]
    tail = "；".join(lines[-3:])
    return False, ("驱动没跑起来，可能被杀软或系统拦了" + ("（%s）" % tail if tail else ""))


# ── CPU 占用 ────────────────────────────────────────
class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]


def _ft(v):
    return (v.hi << 32) | v.lo


class CpuUsage:
    """GetSystemTimes 增量：idle / kernel / user 三个累计值相减"""

    def __init__(self):
        self._last = None

    def read(self):
        idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
        if not _k32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern),
                                   ctypes.byref(user)):
            return None
        cur = (_ft(idle), _ft(kern), _ft(user))
        old, self._last = self._last, cur
        if old is None:
            return None
        d_idle = cur[0] - old[0]
        d_total = (cur[1] - old[1]) + (cur[2] - old[2])
        if d_total <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - d_idle / float(d_total)) * 100.0))


# ── CPU 频率（PDH） ─────────────────────────────────
class _PDH_VALUE(ctypes.Structure):
    _fields_ = [("CStatus", wt.DWORD), ("doubleValue", ctypes.c_double)]


class CpuClock:
    """当前频率 = 基准频率 × % Processor Performance / 100

    基准优先取 PDH 的 `Processor Frequency`（本机 2100），拿不到再用注册表 ~MHz。
    """

    def __init__(self, base_mhz=0):
        self.base = float(base_mhz or 0)
        self.performance = None
        self.query = wt.HANDLE()
        self.perf_h = wt.HANDLE()
        self.base_h = wt.HANDLE()
        try:
            if _pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query)) != 0:
                return
            if _pdh.PdhAddEnglishCounterW(
                    self.query, "\\Processor Information(_Total)"
                                "\\% Processor Performance",
                    0, ctypes.byref(self.perf_h)) != 0:
                return
            _pdh.PdhAddEnglishCounterW(
                self.query, "\\Processor Information(_Total)\\Processor Frequency",
                0, ctypes.byref(self.base_h))
            self.performance = True
            _pdh.PdhCollectQueryData(self.query)
        except Exception:                       # noqa: BLE001 老系统缺计数名
            self.performance = None

    def _fmt(self, handle):
        v = _PDH_VALUE()
        if _pdh.PdhGetFormattedCounterValue(handle, PDH_FMT_DOUBLE, None,
                                            ctypes.byref(v)) != 0:
            return None
        return v.doubleValue

    def read(self):
        """返回当前 MHz（拿不到返回 0）"""
        if not self.performance:
            return 0.0
        if _pdh.PdhCollectQueryData(self.query) != 0:
            return 0.0
        perf = self._fmt(self.perf_h)
        base = self.base
        if self.base_h:
            raw = self._fmt(self.base_h)
            if raw and raw > 100:
                base = raw
        if not base or perf is None:
            return 0.0
        return base * perf / 100.0


# ── GPU（NVML，退 nvidia-smi） ──────────────────────
class _NVML_UTIL(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _NVML_MEM(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong)]


NVML_CLOCK_GRAPHICS = 0
NVML_TEMPERATURE_GPU = 0

# nvml.dll 只加载一次并全进程复用：ctypes.WinDLL 每次实例化都会新造一套
# _FuncPtr 类型对象（CDLL.__init__.<locals>._FuncPtr），面板反复开关会不断
# 制造只能等 GC 回收的 ctypes 类型垃圾。
_NVML_DLL = None
_NVML_TRIED = False


def _nvml_dll():
    global _NVML_DLL, _NVML_TRIED
    if not _NVML_TRIED:
        _NVML_TRIED = True
        try:
            _NVML_DLL = ctypes.WinDLL("nvml.dll")
        except Exception:                       # noqa: BLE001 没装 N 卡 / 老驱动
            _NVML_DLL = None
    return _NVML_DLL


class Gpu:
    """NVIDIA 显卡：核心频率 / 温度 / 占用 / 显存"""

    def __init__(self):
        self.name = ""
        self.ok = False
        self._nvml = None
        self._handle = ctypes.c_void_p()
        self._smi_next = 0.0
        self._smi_cache = {}
        self._open_nvml()

    def _open_nvml(self):
        try:
            d = _nvml_dll()
            if d is None:
                return
            if d.nvmlInit_v2() != 0:
                return
            n = ctypes.c_uint()
            if d.nvmlDeviceGetCount_v2(ctypes.byref(n)) != 0 or n.value < 1:
                return
            if d.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(self._handle)) != 0:
                return
            buf = ctypes.create_string_buffer(96)
            if d.nvmlDeviceGetName(self._handle, buf, 96) == 0:
                self.name = buf.value.decode("utf-8", "replace")
            self._nvml = d
            self.ok = True
        except Exception:                       # noqa: BLE001 没装 N 卡 / 老驱动
            self._nvml = None

    def _read_nvml(self):
        d, h = self._nvml, self._handle
        out = {}
        v = ctypes.c_uint()
        if d.nvmlDeviceGetClockInfo(h, NVML_CLOCK_GRAPHICS, ctypes.byref(v)) == 0:
            out["clock"] = v.value
        if d.nvmlDeviceGetTemperature(h, NVML_TEMPERATURE_GPU,
                                      ctypes.byref(v)) == 0:
            out["temp"] = v.value
        u = _NVML_UTIL()
        if d.nvmlDeviceGetUtilizationRates(h, ctypes.byref(u)) == 0:
            out["util"] = u.gpu
        m = _NVML_MEM()
        if d.nvmlDeviceGetMemoryInfo(h, ctypes.byref(m)) == 0:
            out["vram_used"] = m.used / 1048576.0
            out["vram_total"] = m.total / 1048576.0
        return out

    def _read_smi(self):
        """没有 NVML 时的兜底：nvidia-smi 起进程要 40~60ms，缓存 2 秒"""
        now = time.time()
        if now < self._smi_next:
            return self._smi_cache
        self._smi_next = now + 2.0
        exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "nvidia-smi.exe")
        if not os.path.isfile(exe):
            exe = "nvidia-smi"
        try:
            flags = 0x08000000                       # CREATE_NO_WINDOW
            r = subprocess.run(
                [exe, "--query-gpu=name,clocks.gr,temperature.gpu,"
                      "utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, timeout=4, creationflags=flags)
            line = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
            if not line:
                return self._smi_cache
            parts = [x.strip() for x in line[0].split(",")]
            out = {}
            if len(parts) >= 6:
                self.name = parts[0]
                for key, val in (("clock", parts[1]), ("temp", parts[2]),
                                 ("util", parts[3]), ("vram_used", parts[4]),
                                 ("vram_total", parts[5])):
                    try:
                        out[key] = float(val)
                    except ValueError:
                        pass
                self.ok = True
                self._smi_cache = out
        except Exception:                            # noqa: BLE001
            pass
        return self._smi_cache

    def read(self):
        if self._nvml is not None:
            try:
                return self._read_nvml()
            except Exception:                        # noqa: BLE001 驱动更新会短暂失败
                return {}
        return self._read_smi()


# ── 网速（GetIfTable2，只算硬件网卡） ───────────────
def _read_if_counters():
    """返回 (收字节, 发字节, 网卡名)；读不到返回 (0, 0, "")"""
    ptr = ctypes.c_void_p()
    _iphlp.GetIfTable2.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    _iphlp.GetIfTable2.restype = wt.ULONG
    _iphlp.FreeMibTable.argtypes = [ctypes.c_void_p]
    if _iphlp.GetIfTable2(ctypes.byref(ptr)) != 0 or not ptr.value:
        return 0, 0, ""
    try:
        num = ctypes.cast(ptr, ctypes.POINTER(wt.ULONG))[0]
        if not num or num > 4096:
            return 0, 0, ""
        size = IF_ROW_CNT_OFF + num * IF_ROW_STRIDE
        raw = ctypes.string_at(ptr, size)
        total_in = total_out = 0
        names = []
        for i in range(num):
            off = IF_ROW_CNT_OFF + i * IF_ROW_STRIDE
            if raw[off + IF_FLAGS_OFF] & 1 == 0:        # 不是硬件网卡
                continue
            typ = int.from_bytes(raw[off + IF_TYPE_OFF: off + IF_TYPE_OFF + 4],
                                 "little")
            if typ == IF_TYPE_SOFTWARE_LOOPBACK:
                continue
            total_in += int.from_bytes(
                raw[off + IF_IN_OCTETS_OFF: off + IF_IN_OCTETS_OFF + 8], "little")
            total_out += int.from_bytes(
                raw[off + IF_OUT_OCTETS_OFF: off + IF_OUT_OCTETS_OFF + 8], "little")
            alias = raw[off + IF_ALIAS_OFF: off + IF_ALIAS_OFF + 514].decode(
                "utf-16-le", "replace").split("\x00")[0]
            if alias:
                names.append(alias)
        return total_in, total_out, " / ".join(names[:2])
    finally:
        _iphlp.FreeMibTable(ptr)


# ── 注册表里的 CPU 型号 / 基准频率 ──────────────────
def _cpu_key(index=0):
    import winreg
    return winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE,
        r"HARDWARE\DESCRIPTION\System\CentralProcessor\%d" % index)


def cpu_name():
    try:
        with _cpu_key() as k:
            import winreg
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except OSError:
        return "处理器"


def _cpu_base_mhz():
    try:
        with _cpu_key() as k:
            import winreg
            return int(winreg.QueryValueEx(k, "~MHz")[0])
    except (OSError, ValueError, TypeError):
        return 0


# ── 系统信息（iGame 信息页那七行） ──────────────────
# 只有 WMI 那部分要起一次 PowerShell：系统版本 / CPU 型号 / P-E 核数都能在
# 注册表和 kernel32 里直接拿，剩下的主板 / 内存条 / 硬盘 / 显示器才问 WMI。
# 一次调用把要的字段全捞回来 —— 走 -EncodedCommand（base64），中文和引号都不用转义。

_PS_INFO = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$os   = Get-CimInstance Win32_OperatingSystem
$cpu  = Get-CimInstance Win32_Processor | Select-Object -First 1
$bb   = Get-CimInstance Win32_BaseBoard
$bios = Get-CimInstance Win32_BIOS
# 显卡名由调用方从 NVML 传入：实测 Win32_VideoController 在本机要 12.7 秒，
# 是整段脚本的瓶颈；Get-Disk 首次加载 Storage 模块还要 2 秒，一并省掉。
$mem  = @(Get-CimInstance Win32_PhysicalMemory)
$dsk  = Get-CimInstance Win32_DiskDrive | Select-Object -First 1
$mon  = Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | Select-Object -First 1
$mdp  = Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorBasicDisplayParams |
        Select-Object -First 1
$bdate = ''
if ($bios.ReleaseDate) { $bdate = $bios.ReleaseDate.ToString('yyyy-MM-dd') }
$mname = ''
if ($mon) { $mname = ($mon.UserFriendlyName | Where-Object { $_ -gt 0 } |
                      ForEach-Object { [char]$_ }) -join '' }
$dmodel = ''; $dsize = 0
if ($dsk) { $dmodel = $dsk.Model; $dsize = $dsk.Size }
if (-not $dmodel -and $dsk) { $dmodel = $dsk.FriendlyName }
@{
  osCaption = $os.Caption; osBuild = $os.BuildNumber;
  cpuName   = $cpu.Name; cpuCores = $cpu.NumberOfCores;
  cpuThreads= $cpu.NumberOfLogicalProcessors; cpuMax = $cpu.MaxClockSpeed;
  cpuVolt   = $cpu.CurrentVoltage;
  boardMfg  = $bb.Manufacturer; boardProduct = $bb.Product;
  biosVer   = $bios.SMBIOSBIOSVersion; biosDate = $bdate;
  gpuName   = ''; gpuDrv = '';   # 显卡名走 NVML，不查 WMI
  memTotal  = ($mem | Measure-Object -Property Capacity -Sum).Sum;
  memMfg    = $mem[0].Manufacturer; memSpeed = $mem[0].ConfiguredClockSpeed;
  memType   = $mem[0].SMBIOSMemoryType;
  diskModel = $dmodel; diskSize = $dsize;
  monName   = $mname; monH = $mdp.MaxHorizontalImageSize; monV = $mdp.MaxVerticalImageSize
} | ConvertTo-Json -Compress
"""


def _ps_json(script, timeout=30):
    """跑一段 PowerShell 拿 JSON（失败一律给空 dict，界面按缺省值显示）"""
    import base64
    import json
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", enc],
            capture_output=True, timeout=timeout, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return {}
    raw = r.stdout or b""
    txt = raw.decode("utf-8", "ignore").strip()
    if not txt.startswith("{"):
        try:
            txt = raw.decode("mbcs", "ignore").strip()     # 有些机器不吃 OutputEncoding
        except LookupError:
            pass
    try:
        v = json.loads(txt)
    except (ValueError, TypeError):
        return {}
    return v if isinstance(v, dict) else {}


def _os_version():
    """('Windows 11 专业版', '10.0.26300.9974(26H2)')

    注册表里 Win11 的 ProductName 仍写着 "Windows 10 Pro"，只能靠 build 号判版本；
    尾部那串 UBR 是补丁号，括号里是 26H2 这种功能版本。
    """
    try:
        import sys as _sys
        import winreg
        v = _sys.getwindowsversion()
        major = 11 if v.build >= 22000 else (10 if v.build >= 10200 else v.major)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            def _q(name):
                try:
                    return winreg.QueryValueEx(k, name)[0]
                except OSError:
                    return None
            ubr = _q("UBR")
            disp = str(_q("DisplayVersion") or "")
            edition = str(_q("EditionID") or "")
    except Exception:                       # noqa: BLE001 读不到就只给个 Windows
        return "Windows", ""
    name = {"Professional": "专业版", "ProfessionalN": "专业版",
            "Core": "家庭版", "CoreSingleLanguage": "家庭版",
            "Enterprise": "企业版", "Education": "教育版",
            "ProfessionalEducation": "专业教育版"}.get(edition, edition)
    label = ("Windows %d %s" % (major, name)).strip()
    ver = "%d.%d.%d" % (v.major, v.minor, v.build)
    if isinstance(ubr, int) and ubr > 0:
        ver += ".%d" % ubr
    if disp:
        ver += "(%s)" % disp
    return label, ver


def cpu_topology():
    """(核心数, P核, E核) —— 只查物理核，线程数直接用 os.cpu_count()

    异构靠 GetLogicalProcessorInformationEx 的 EfficiencyClass：同一颗 U 上
    效率等级更高的那一类就是 P 核（Intel 12 代起才有两种；AMD 全是一类）。
    """
    try:
        ln = wt.DWORD(0)
        _k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(ln))
        if not ln.value:
            return None
        buf = ctypes.create_string_buffer(ln.value)
        if not _k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(ln)):
            return None
        data = buf.raw[:ln.value]
        cores, off = [], 0
        while off + 26 <= len(data):
            size = int.from_bytes(data[off + 4:off + 8], "little")
            if size <= 0:
                break
            flags = data[off + 8]
            eff = data[off + 9]
            cores.append((eff, bool(flags & 1)))
            off += size
        if not cores:
            return None
        nodes = [c for c in cores if c[0] >= 0]
        if len({e for e, _ in nodes}) <= 1:
            p = len(nodes)
            e = 0
            tp = sum(2 if s else 1 for _, s in nodes)
            te = 0
        else:
            hi = max(e for e, _ in nodes)
            p_cores = [c for c in nodes if c[0] == hi]
            e_cores = [c for c in nodes if c[0] != hi]
            p, e = len(p_cores), len(e_cores)
            tp = sum(2 if s else 1 for _, s in p_cores)
            te = sum(2 if s else 1 for _, s in e_cores)
        return {"cores": len(nodes), "p": p, "e": e,
                "threads": os.cpu_count() or 0, "tp": tp, "te": te}
    except Exception:                       # noqa: BLE001
        return None


# 常见独显的 CUDA 核心数（NVML 不给这个数，只能按型号查）
_CUDA = {
    "RTX 5090": 21760, "RTX 5080": 10752, "RTX 5070 TI": 8960, "RTX 5070": 6144,
    "RTX 5060 TI": 4608, "RTX 5060": 3840,
    "RTX 4090": 16384, "RTX 4080 SUPER": 10240, "RTX 4080": 9728,
    "RTX 4070 TI SUPER": 8448, "RTX 4070 TI": 7680, "RTX 4070 SUPER": 7168,
    "RTX 4070": 5888, "RTX 4060 TI": 4352, "RTX 4060": 3072,
    "RTX 3090 TI": 10752, "RTX 3090": 10496, "RTX 3080 TI": 10240,
    "RTX 3080": 8704, "RTX 3070 TI": 6144, "RTX 3070": 5888,
    "RTX 3060 TI": 4864, "RTX 3060": 3584, "RTX 3050": 2560,
    "RTX 2080 TI": 4352, "RTX 2080 SUPER": 3072, "RTX 2080": 2944,
    "RTX 2070 SUPER": 2560, "RTX 2070": 2304, "RTX 2060 SUPER": 2176,
    "RTX 2060": 1920, "GTX 1660 SUPER": 1408, "GTX 1660": 1408,
    "GTX 1650 SUPER": 1280, "GTX 1650": 896, "GTX 1080 TI": 3584, "GTX 1080": 2560,
}


def cuda_cores(name, vram_mb=0):
    """按型号查 CUDA 核心数；RTX 3080 12G 是唯一跟 10G 版面积不同的常见卡"""
    key = re.sub(r"\s+", " ", (name or "").upper())
    key = key.replace("NVIDIA ", "").replace("GEFORCE ", "")
    for k in sorted(_CUDA, key=len, reverse=True):
        if k in key:
            n = _CUDA[k]
            if k == "RTX 3080" and vram_mb and vram_mb >= 11264:
                n = 8960                      # 12GB 版才有的 GA102 残血核心
            return n
    return 0


_SMBIOS_MEM = {20: "DDR", 21: "DDR2", 22: "DDR2", 24: "DDR3", 26: "DDR4", 34: "DDR5"}


def _reg_board():
    """主板型号兜底：注册表 SMBIOS 直读，不用 PowerShell（WMI 偶尔给不出板名）"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"HARDWARE\DESCRIPTION\System\BIOS") as k:
            def q(n):
                try:
                    return str(winreg.QueryValueEx(k, n)[0]).strip()
                except OSError:
                    return ""
            return q("BaseBoardProduct"), q("BaseBoardManufacturer")
    except OSError:
        return "", ""


def _display_device_name():
    """显示器名兜底：WmiMonitorID 常返回空（内屏 / 虚拟机），改问 EnumDisplayDevices

    第一层传 NULL 枚举到的是「显示适配器」（显卡），要拿它的 DeviceName 再枚举
    一层才是「显示器」，别把显卡名当显示器名显示。
    """
    try:
        class _DD(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32),
                        ("DeviceString", wt.WCHAR * 128), ("StateFlags", wt.DWORD),
                        ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128)]
        u32 = ctypes.windll.user32
        adapter = _DD()
        adapter.cb = ctypes.sizeof(adapter)
        first = ""
        for i in range(8):
            if not u32.EnumDisplayDevicesW(None, i, ctypes.byref(adapter), 0):
                break
            mon = _DD()
            mon.cb = ctypes.sizeof(mon)
            for j in range(8):
                if not u32.EnumDisplayDevicesW(adapter.DeviceName, j,
                                               ctypes.byref(mon), 0):
                    break
                s = str(mon.DeviceString).strip()
                if not s:
                    continue
                first = first or s
                if s.lower() not in ("generic pnp monitor", "default monitor"):
                    return s
        return first
    except Exception:                       # noqa: BLE001
        return ""


def _brand(s):
    """'Micro-Star International Co., Ltd.' → 'Micro-Star'；WMI 那串法定全称太长"""
    s = str(s or "").strip()
    if s.lower() in ("unknown", "0000", "none", "default string"):
        return ""
    return s.split(",")[0].split(" ")[0]


def _gb(bytes_, nd=0):
    try:
        return ("%." + str(nd) + "f") % (float(bytes_) / 1073741824.0)
    except (TypeError, ValueError):
        return ""


def system_info(gpu_name_="", gpu_vram_mb=0):
    """信息页要的全部字段；拿不到就给空串，UI 那边空值整项不显示"""
    d = {}
    label, ver = _os_version()
    d["os_name"] = label
    d["os_ver"] = ver

    info = _ps_json(_PS_INFO)
    cpu = re.sub(r"\s+", " ", str(info.get("cpuName") or cpu_name() or "")).strip()
    d["cpu_name"] = cpu
    topo = cpu_topology() or {}
    d["cpu_cores"] = topo.get("cores") or int(info.get("cpuCores") or 0)
    d["cpu_p"] = topo.get("p") or 0
    d["cpu_e"] = topo.get("e") or 0
    d["cpu_threads"] = topo.get("threads") or os.cpu_count() or 0
    d["cpu_tp"] = topo.get("tp") or 0
    d["cpu_te"] = topo.get("te") or 0
    # CurrentVoltage 在多数机器上是 0 或 1（SMBIOS 不给），当没有
    volt = info.get("cpuVolt")
    d["cpu_volt"] = round(float(volt) / 1000.0, 3) if isinstance(volt, (int, float)) and volt > 100 else None

    board = re.sub(r"\s+", " ", str(info.get("boardProduct") or "")).strip()
    board = re.sub(r"\s*\((?:MS|To be filled)[^)]*\)\s*$", "", board)   # 板厂内部料号没用
    reg_board, reg_mfg = _reg_board()
    board = board or reg_board
    d["board"] = board
    d["board_mfg"] = _brand(info.get("boardMfg")) or _brand(reg_mfg)
    # 芯片组：板名里基本都带（B660 / Z790 / X670…），比去 PnP 里翻设备稳
    chip = re.search(r"\b([ABHXZ]\d{3})M?\b", board.upper())
    d["chipset"] = (("AMD " if d["cpu_name"].upper().startswith(("AMD", "RYZEN"))
                     else "Intel ") + chip.group(1)) if chip else ""
    bios = str(info.get("biosVer") or "").strip()
    bdate = str(info.get("biosDate") or "").strip()
    d["bios"] = (bios + " " + bdate).strip()

    gname = gpu_name_ or str(info.get("gpuName") or "")
    d["gpu_name"] = re.sub(r"\s+", " ", gname).strip()
    d["gpu_cuda"] = cuda_cores(d["gpu_name"], gpu_vram_mb)
    d["gpu_vram_gb"] = int(round((gpu_vram_mb or 0) / 1024.0))
    d["gpu_drv"] = str(info.get("gpuDrv") or "").strip()

    total = info.get("memTotal") or 0
    if not total:                           # WMI 没给就用 GlobalMemoryStatusEx 兜底
        try:
            total = read_memory()[0] * 1073741824.0
        except Exception:                   # noqa: BLE001
            pass
    d["mem_total_gb"] = int(round(float(total) / 1073741824.0)) if total else 0
    mfg = _brand(info.get("memMfg"))
    d["mem_brand"] = mfg
    d["mem_mhz"] = int(info.get("memSpeed") or 0)
    d["mem_type"] = _SMBIOS_MEM.get(info.get("memType") or 0, "")

    d["disk"] = re.sub(r"\s+", " ", str(info.get("diskModel") or "")).strip()
    dsize = info.get("diskSize") or 0
    d["disk_gb"] = int(round(float(dsize) / 1073741824.0)) if dsize else 0

    d["monitor"] = str(info.get("monName") or "").strip() or _display_device_name()
    h = info.get("monH") or 0
    v = info.get("monV") or 0
    if h and v:
        d["monitor_inch"] = round(((h * h + v * v) ** 0.5) / 2.54, 1)
    else:
        d["monitor_inch"] = 0
    return d


# ── 格式化 ──────────────────────────────────────────
def fmt_ghz(mhz):
    """4490 → '4.49GHz'；拿不到返回 '—'"""
    try:
        v = float(mhz)
    except (TypeError, ValueError):
        return "—"
    if v <= 0:
        return "—"
    return "%.2fGHz" % (v / 1000.0)


def fmt_speed(bps):
    """字节/秒 → iGame 那种 '↓0KB' 口径"""
    try:
        v = float(bps)
    except (TypeError, ValueError):
        v = 0.0
    if v < 1024:
        return "0KB"
    if v < 1048576:
        return "%dKB" % int(v / 1024)
    if v < 1073741824:
        return "%.1fMB" % (v / 1048576)
    return "%.1fGB" % (v / 1073741824)


def fmt_gb(v):
    try:
        return "%.1fGB" % float(v)
    except (TypeError, ValueError):
        return "—"


_CPU_SHORT = re.compile(r"(i[3579]-\d{4,5}[A-Z]{0,2}|Ryzen\s+\d\s+\d{4}[A-Z]{0,2}"
                        r"|Threadripper\s+\d{4}[A-Z]{0,2})", re.I)
_GPU_SHORT = re.compile(r"((?:RTX|GTX|RX|Arc)\s?\d{3,4}\s?(?:Ti|SUPER|XT|GRE)?)", re.I)


def short_cpu(name):
    """'12th Gen Intel(R) Core(TM) i7-12700' → 'i7-12700'（认不出来就原样返回）"""
    m = _CPU_SHORT.search(name or "")
    return m.group(1) if m else (name or "—")


def short_gpu(name):
    """'NVIDIA GeForce RTX 3080' → 'RTX 3080'"""
    m = _GPU_SHORT.search(name or "")
    return m.group(1).upper() if m else (name or "—")


def clean_cpu_name(name):
    """'12th Gen Intel(R) Core(TM) i7-12700' → 'Intel Core i7-12700'

    信息页那行要的是正经型号名，Gen / (R)(TM) / Processor 这些包装词全去掉。
    """
    s = re.sub(r"\((?:R|TM|r|tm)\)", "", name or "")
    s = re.sub(r"\b\d+(?:st|nd|rd|th)\s+Gen\s+", "", s, flags=re.I)
    s = re.sub(r"\b(?:CPU|Processor|\d+-Core)\b", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


# ── 汇总 ────────────────────────────────────────────
class Monitor:
    """一个实例缓存上一次的计数器，sample() 每秒调一次即可"""

    def __init__(self):
        self.cpu_name = cpu_name()
        self.cpu_threads = os.cpu_count() or 0
        self._base_mhz = _cpu_base_mhz()
        # PDH 第一次初始化要加载 perflib，冷启动能到 0.5~2 秒；所以先不建，
        # 等第一帧（内存 / 显卡 / 网速）上了屏再 warm_clock()，界面不会空等。
        self.clock = None
        self.usage = CpuUsage()
        self.gpu = Gpu()
        self.hwinfo = HwInfoSm()
        self.mahm = MahmSm()
        self.ring0 = Ring0()
        self._last_net = None
        self._last_net_t = 0.0
        self.warmup()

    def warm_clock(self):
        """准备 CPU 频率计数器（耗时的那一步）"""
        if self.clock is None:
            clock = CpuClock(self._base_mhz)
            clock.read()
            self.clock = clock
        return self.clock

    def warmup(self):
        """先采一次，免得第一秒的网速变成一个巨大的假值"""
        self.usage.read()
        self._read_net(time.time())

    def _read_net(self, now):
        got = _read_if_counters()
        prev = self._last_net
        dt = now - self._last_net_t
        self._last_net = got
        self._last_net_t = now
        if prev is None or dt <= 0.05:
            return 0.0, 0.0
        return ((got[0] - prev[0]) / dt, (got[1] - prev[1]) / dt)

    def _cpu_temp(self):
        """CPU 核心温度：自家驱动直读 MSR 优先，其次 HWiNFO，最后 Afterburner"""
        try:
            v = self.ring0.temp()
            if v is not None:
                return v, self.ring0.source
        except Exception:
            pass
        try:
            v = self.hwinfo.value()
            if v is not None:
                return v, self.hwinfo.source
        except Exception:
            pass
        try:
            v = self.mahm.value()
            if v is not None:
                return v, self.mahm.source
        except Exception:
            pass
        return None, ""

    def sample(self):
        now = time.time()
        mhz = self.clock.read() if self.clock is not None else 0.0
        use = self.usage.read()
        down, up = self._read_net(now)
        g = self.gpu.read()
        total, used, pct = read_memory()
        temp, temp_src = self._cpu_temp()
        return {
            "cpu_name": self.cpu_name,
            "cpu_threads": self.cpu_threads,
            "cpu_mhz": mhz,
            "cpu_usage": use,
            "cpu_temp": temp,
            "cpu_temp_src": temp_src,
            "gpu_name": self.gpu.name,
            "gpu_ok": bool(self.gpu.ok and g),
            "gpu_clock": g.get("clock"),
            "gpu_temp": g.get("temp"),
            "gpu_util": g.get("util"),
            "gpu_vram_used": g.get("vram_used"),
            "gpu_vram_total": g.get("vram_total"),
            "mem_total": total,
            "mem_used": used,
            "mem_percent": pct,
            "net_down": down,
            "net_up": up,
            "net_iface": self._last_net[2] if self._last_net else "",
            "t": now,
        }


if __name__ == "__main__":
    mon = Monitor()
    print("CPU:", mon.cpu_name, "| 线程", mon.cpu_threads,
          "| 基准", _cpu_base_mhz(), "MHz")
    for i in range(3):
        s = mon.sample()
        print("[%d] %s %s%% 显卡 %s %s°C %s%% 显存 %s/%s 内存 %.1f/%.1fGB %d%% "
              "网速 ↓%s ↑%s  (%s)"
              % (i, fmt_ghz(s["cpu_mhz"]),
                 "—" if s["cpu_usage"] is None else "%.0f" % s["cpu_usage"],
                 s["gpu_clock"], s["gpu_temp"], s["gpu_util"],
                 s["gpu_vram_used"] and int(s["gpu_vram_used"]),
                 s["gpu_vram_total"] and int(s["gpu_vram_total"]),
                 s["mem_total"], s["mem_used"], s["mem_percent"],
                 fmt_speed(s["net_down"]), fmt_speed(s["net_up"]),
                 s["net_iface"]))
        time.sleep(1)
