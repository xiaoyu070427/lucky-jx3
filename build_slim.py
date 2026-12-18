# -*- coding: utf-8 -*-
"""一条命令打 slim 包（PyInstaller + build_pyi_v13_slim_20261130/lucky-jx3-slim.spec）。

用法（在项目根目录下）：
    python build_slim.py                  # 输出到 <项目根>/dist_pyi_slim_<日期>/开心大侠v<APP_VER>.exe
    python build_slim.py --out D:/xxx     # 指定输出目录
    python build_slim.py --no-clean       # 复用上次的 build 缓存（快，但可能带旧文件）

约定：
- 版本号单一来源：自动读取 jx3_keymover.py 的 APP_VER，同步更新 version_info.txt
  （含 filevers/prodvers）并传给 spec，改版本只需改 APP_VER 一处。
- 必须用装了 PySide6 + PyInstaller 的 Python 3.13 解释器（与 winrt cp313 匹配）。
- 打完会打印体积 + SHA256。
"""
import argparse
import datetime
import hashlib
import os
import re
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_SPEC_DIR = os.path.join(_HERE, "build_pyi_v13_slim_20261130")
_SPEC = os.path.join(_SPEC_DIR, "lucky-jx3-slim.spec")
_VER_INFO = os.path.join(_SPEC_DIR, "version_info.txt")


def read_app_ver():
    """从 jx3_keymover.py 读取唯一的 APP_VER，避免多处版本号漂移。"""
    src = open(os.path.join(_HERE, "jx3_keymover.py"), encoding="utf-8").read(20000)
    m = re.search(r'^APP_VER\s*=\s*["\']([^"\']+)["\']', src, re.M)
    if not m:
        raise RuntimeError("在 jx3_keymover.py 中找不到 APP_VER")
    return m.group(1).strip()


def _ver_quad(ver):
    parts = [int(x) for x in re.findall(r"\d+", str(ver))[:4]]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def sync_version_info(ver):
    """按 APP_VER 同步 version_info.txt（含 FixedFileInfo 四元组与字符串表）。"""
    q = _ver_quad(ver)
    q_str = "%d.%d.%d.%d" % q
    exe_name = "开心大侠v%s.exe" % ver
    txt = open(_VER_INFO, encoding="utf-8").read()
    txt = re.sub(r"filevers=\([^)]*\)", "filevers=%s" % (q,), txt)
    txt = re.sub(r"prodvers=\([^)]*\)", "prodvers=%s" % (q,), txt)
    txt = re.sub(r"StringStruct\('FileVersion',\s*'[^']*'\)",
                 "StringStruct('FileVersion', '%s')" % q_str, txt)
    txt = re.sub(r"StringStruct\('ProductVersion',\s*'[^']*'\)",
                 "StringStruct('ProductVersion', '%s')" % q_str, txt)
    txt = re.sub(r"StringStruct\('OriginalFilename',\s*'[^']*'\)",
                 "StringStruct('OriginalFilename', '%s')" % exe_name, txt)
    with open(_VER_INFO, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(txt)
    return exe_name


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="dist 输出目录")
    ap.add_argument("--work", default="", help="work 中间目录")
    ap.add_argument("--no-clean", action="store_true", help="不加 --clean")
    args = ap.parse_args()

    ver = read_app_ver()
    exe_name = sync_version_info(ver)
    print("同步版本: v%s -> %s" % (ver, exe_name), flush=True)

    stamp = datetime.date.today().strftime("%Y%m%d")
    dist = args.out or os.path.join(_HERE, "dist_pyi_slim_%s" % stamp)
    work = args.work or os.path.join(_HERE, "build_pyi_slim_%s" % stamp)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--distpath", dist, "--workpath", work]
    if not args.no_clean:
        cmd.append("--clean")
    cmd.append(_SPEC)

    env = os.environ.copy()
    env["JX3_APP_VER"] = ver
    print("构建:", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=_HERE, env=env)
    if rc != 0:
        print("BUILD_EXIT=%d（失败，换个 --out/--work 目录再试）" % rc)
        return rc

    exe = os.path.join(dist, exe_name)
    if not os.path.isfile(exe):
        print("构建成功但没有产物:", exe)
        return 1
    size = os.path.getsize(exe)
    h = hashlib.sha256()
    with open(exe, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    print("产物:", exe)
    print("体积: %d 字节 (%.2f MB)" % (size, size / 1048576.0))
    print("SHA256:", h.hexdigest().upper())
    print("记得跑 EVEX 扫描再发布（EVEX 必须为 0）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
