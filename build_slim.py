# -*- coding: utf-8 -*-
"""一条命令打 slim 包（PyInstaller + build_pyi_v13_slim_20261130/lucky-jx3-slim.spec）。

用法（在 jx3_v204 目录下）：
    python build_slim.py                  # 输出到 <repo>/dist_pyi_<日期>/开心大侠v1.10.exe
    python build_slim.py --out D:/xxx     # 指定输出目录
    python build_slim.py --no-clean       # 复用上次的 build 缓存（快，但可能带旧文件）

约定：
- 必须用装了 PySide6 6.12.0 + PyInstaller 6.22.3 的解释器（本机 envs/default）。
- 打包 python 不要用 versions/*，那套没装 PySide6。
- 打完会打印体积 + SHA256；EVEX 扫描用
  versions/3.13.12/python.exe probe脚本/_check_exe_isa.py <exe>（需 pefile + capstone）。
"""
import argparse
import datetime
import hashlib
import os
import subprocess
import sys

# 2026-12-07：与 spec 的 name=、jx3_updater 更新后的文件名保持一致
_EXE_NAME = "开心大侠v1.10.exe"

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.dirname(_HERE)
_SPEC = os.path.join(_HERE, "build_pyi_v13_slim_20261130", "lucky-jx3-slim.spec")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="dist 输出目录")
    ap.add_argument("--work", default="", help="work 中间目录")
    ap.add_argument("--no-clean", action="store_true", help="不加 --clean")
    args = ap.parse_args()

    stamp = datetime.date.today().strftime("%Y%m%d")
    dist = args.out or os.path.join(_REPO, "dist_pyi_slim_%s" % stamp)
    work = args.work or os.path.join(_REPO, "build_pyi_slim_%s" % stamp)

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--distpath", dist, "--workpath", work]
    if not args.no_clean:
        cmd.append("--clean")
    cmd.append(_SPEC)

    print("构建:", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=_HERE)
    if rc != 0:
        print("BUILD_EXIT=%d（失败，换个 --out/--work 目录再试）" % rc)
        return rc

    exe = os.path.join(dist, _EXE_NAME)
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
