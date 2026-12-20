# -*- mode: python ; coding: utf-8 -*-
#
# v1.3 slim spec: keep only the PySide6 binaries actually used by the app.
# 完整 PySide6 hook 会收 WebEngine/Quick3D/Pdf/Qml 等无用 DLL（压缩后约 132MB，
# 其中 Qt6WebEngineCore.dll 单独就 83MB），包会膨胀到 186MB。
#
# 路径全部按 SPEC 所在目录推导，换机器不用改（原版写死 xiao'yu 机器的绝对路径）：
#   <repo>/jx3_v204/build_pyi_v13_slim_20261130/lucky-jx3-slim.spec
#   _APP = <repo>/jx3_v204

import glob
import os
import re

_APP = os.path.abspath(os.path.join(SPECPATH, os.pardir))


def _p(*parts):
    return os.path.join(_APP, *parts)


def _read_app_ver():
    v = os.environ.get("JX3_APP_VER", "").strip()
    if v:
        return v
    try:
        src = open(_p("jx3_keymover.py"), encoding="utf-8").read(20000)
        m = re.search(r'^APP_VER\s*=\s*["\']([^"\']+)["\']', src, re.M)
        if m:
            return m.group(1).strip()
    except Exception:
        pass
    return "1.15"


_APP_VER = _read_app_ver()


# Qt 内置字符串（输入框右键菜单 Undo/Cut/Copy、文件对话框按钮等）默认英文，
# 主程序 _install_qt_zh_translator 会从 _MEIPASS/translations/ 加载这个 qm，
# 所以打包时必须把它带进去（PySide6 完整 hook 不带 translations，这里显式加）。
try:
    import PySide6
    _QT_ZH_QM = os.path.join(os.path.dirname(PySide6.__file__),
                             "translations", "qtbase_zh_CN.qm")
except Exception:
    _QT_ZH_QM = ""
_QT_ZH_DATAS = [(_QT_ZH_QM, 'translations')] if _QT_ZH_QM and os.path.isfile(_QT_ZH_QM) else []


# 2026-12-03：jcl_data 里混着「运行期私密文件」，以前整目录打包（(_p("jcl_data"), 'jcl_data')）
# 把 21 个真实角色的金币快照、真实推栏会话 Cookie、反馈令牌一起塞进了 v1.3~v1.9 的 exe。
# 现在改成逐文件展开 + 排除名单：目录里新增的资源照打，但下面这几类永远不进包。
#   role_money_snapshot.json  21 个角色名/区服/精确金币（个人隐私，无对外功能价值）
#   tuilan_headers.json       真实抓包会话（Cookie/X-Sk/token）
# 2026-12-05：feedback_config.json 从排除名单移回包内。12-03 排除它导致 v1.7 所有用户
# 点反馈报「尚未配置好」（用户目录又没有该文件）——feedback_mail.py 本就设计成
# 「内置配置为底 + %APPDATA% 用户配置覆盖」，内置文件才是它的正常工作路径。
# 地址+令牌是自建反馈服务的公开入口（服务端有 429 限流、只放行 feedback 接口），
# 随包公开风险可控；真正私密的两项仍排除。用户目录配置依然优先覆盖。
_JCL_SKIP = {
    "role_money_snapshot.json",
    "tuilan_headers.json",
    # 2026-12-09 jcl_calc.py 已废弃本地装备快照（2.53 MB），排除打包可显著减重
    "equip_details.json",
}

# jcl_data/donate/ 是收款码目录。开源分发的包里只带「微信赞赏码」：
#   赞赏码专为公开打赏场景设计（只显示昵称/头像，可随时在微信里停用），
#   而普通收款码会露出脱敏实名、指向主收款入口，且解包即可被他人拿去冒充收费。
# 作者/用户自己换码不需要重打包：%APPDATA%\JX3KeyMover\donate\ 是 donate_image_paths()
# 的第一优先级，放进去立即生效，且不受这里的白名单限制。
_JCL_DONATE_KEEP = {
    "wechat.jpg",
}


def _jcl_datas():
    out = []
    root = _p("jcl_data")
    for dirpath, _dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        rel_key = rel.replace(os.sep, "/")
        for fn in sorted(files):
            if fn in _JCL_SKIP or fn.startswith("_bak") or ".bak" in fn:
                continue
            if rel_key == "donate" and fn not in _JCL_DONATE_KEEP:
                continue
            dest = "jcl_data" if rel == "." else ("jcl_data/" + rel_key)
            out.append((os.path.join(dirpath, fn), dest))
    return out


_KEEP_PYSIDE6 = {
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "Qt6Network.dll",
    "Qt6Svg.dll",
    "Qt6SvgWidgets.dll",
    "opengl32sw.dll",
    "MSVCP140.dll",
    "MSVCP140_1.dll",
    "MSVCP140_2.dll",
    "VCRUNTIME140.dll",
    "VCRUNTIME140_1.dll",
    "pyside6.abi3.dll",
    "pyside6qml.abi3.dll",
    "QtCore.pyd",
    "QtGui.pyd",
    "QtWidgets.pyd",
    "QtNetwork.pyd",
    "QtSvg.pyd",
    # jcl_calc.py 用 PySide6.QtQml.QJSEngine 算配装，缺这三个就 DLL load failed
    "Qt6Qml.dll",
    "QtQml.pyd",
}


def _slim_binaries(binaries):
    out = []
    for item in binaries:
        name = item[0].replace("/", "\\")
        if not name.startswith("PySide6\\"):
            out.append(item)
            continue
        rel = name.split("\\", 1)[1]
        if rel.startswith("plugins\\") or rel in _KEEP_PYSIDE6:
            out.append(item)
    return out


a = Analysis(
    [_p("jx3_keymover.py")],
    pathex=[_APP],
    binaries=[(_p("winrt", "_winrt.cp313-win_amd64.pyd"), 'winrt')],
    datas=[
        (_p("icon_art.png"), '.'),
        (_p("exam_bank.json"), '.'),
        (_p("qiyu_data.json"), '.'),
        (_p("qiyu_detail.json"), '.'),
        (_p("pet_data.json"), '.'),        # 宠物大全离线元数据（含羁绊/成就映射/福缘表）
        (_p("pzlib_seed.json"), '.'),      # 自建角色库内置快照（离线可搜）
        (_p("icons"), 'icons'),
        (_p("qiyu_img"), 'qiyu_img'),
        (_p("pet_icons"), 'pet_icons'),    # 宠物大全内置小图标（513 张，1.75MB）
        (_p("piano_midi"), 'piano_midi'),
        (_p("char_default"), 'char_default'),
        (_p("gen_img"), 'gen_img'),
        (_p("school_icons"), 'school_icons'),
        (_p("school_vector"), 'school_vector'),
        (_p("sect_bg"), 'sect_bg'),
        # v1.15 排行榜官方素材：资历奖牌 / 名剑奖牌 / 头像右下角门派角标
        (_p("rank_medals"), 'rank_medals'),
        (_p("jjc_medals"), 'jjc_medals'),
        (_p("force_icons"), 'force_icons'),
        *_jcl_datas(),
        (_p("xinfa_icons"), 'xinfa_icons'),
        (_p("dd_driver"), 'dd_driver'),
        (_p("drv"), 'drv'),
        *_QT_ZH_DATAS,
    ] + [
        (f, 'winrt/' + os.path.relpath(os.path.dirname(f), _p('winrt')).replace(os.sep, '/'))
        for f in glob.glob(_p('winrt', '**', '_table.pywinrt'), recursive=True)
    ],
    # winrt 是 namespace 包 + 动态 pyd，PyInstaller 自动发现不了；
    # 科举页「本机 OCR」走 Windows.Media.Ocr，必须显式列进来（否则打包版 HAS_OCR=False）
    hiddenimports=[
        # winrt 的 pyc 是从旧包抽出来的，PyInstaller 不会顺着它分析依赖，必须显式列全：
        # typing_extensions / winrt.runtime.interop 缺任意一个，本机 OCR 都会导入失败。
        'typing_extensions',
        'winrt.runtime.interop',
        '_taskbar_icon_data',
        'winrt',
        'winrt.windows.foundation',
        'winrt.windows.foundation.collections',
        'winrt.windows.globalization',
        'winrt.windows.graphics',
        'winrt.windows.graphics.imaging',
        'winrt.windows.storage',
        'winrt.windows.storage.streams',
        'winrt.windows.media',
        'winrt.windows.media.ocr',
        'pet_ocr',
        'money_source_infer',
        'bag_stat',
        'task_stat',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'cv2', 'onnxruntime'],
    noarchive=False,
    optimize=0,
)
a.binaries = _slim_binaries(a.binaries)
a.datas = [d for d in a.datas if not str(d[0]).replace('/', '\\').startswith('PySide6\\qml\\')]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    # 2026-12-07：发布名统一为「开心大侠v<版本>.exe」，自动跟随 APP_VER。
    name='开心大侠v' + _APP_VER,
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
    icon=[_p("icon.ico")],
    version=os.path.join(SPECPATH, "version_info.txt"),
)
