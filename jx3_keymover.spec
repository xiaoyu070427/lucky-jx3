# -*- mode: python ; coding: utf-8 -*-
#
# ⚠️ 已废弃（2026-12-01 标注）：这个 spec 没有 datas、没有 icon、产物名也不对，
# 打出来是个没有资源、跑起来到处缺图的空壳。
# 实际发布用的是：build_pyi_v13_slim_20261130/lucky-jx3-slim.spec
# 一条命令打包：python build_slim.py
# 本文件留着只是因为历史上被误拿去打过包，别再用它。


a = Analysis(
    ['jx3_keymover.py'],
    pathex=['.'],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='jx3_keymover',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
