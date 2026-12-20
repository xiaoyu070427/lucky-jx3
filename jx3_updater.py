# -*- coding: utf-8 -*-
"""剑网三小工具 —— 在线更新

三件事分开做，互不依赖：
    fetch_manifest()   拉 latest.json（几 KB）
    download()         流式下载 + sha256 校验 + 重试
    apply_update()     写一个 detached 的 bat，等本进程退出后替换 exe 并重启

几个约束都是实测踩出来的，别随手改：
  * 新发布的 release 资产第一次下载会被拖到 0.1MB/s（GitHub CDN 未预热），
    所以不按总时长判死，而是按「多久没收到数据」判死（idle_timeout）。
  * exe 正在运行时不能被覆盖，但可以被改名 —— 替换只能交给外部进程。
  * Nuitka onefile 下 sys.executable 指向临时解压出来的副本，
    真正的 exe 得从 NUITKA_ONEFILE_BINARY / argv[0] 取。
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

# GitHub 的 latest release 可能指向 ocr-models 这种只有模型文件的 tag，
# 直接拼 /releases/latest/download/latest.json 会 404（实测弹过「检查更新失败」）。
# 改为列 releases，挑「tag 是 v数字 且资产里有 latest.json」的那条，取其资产直链。
RELEASES_API = (
    "https://api.github.com/repos/xiaoyu070427/lucky-jx3"
    "/releases?per_page=100"
)
_REL = "https://github.com/xiaoyu070427/lucky-jx3/releases"
# 兜底顺序（2026-12-06 修正）：API 偶发超时/限流时，原来第一条兜底是写死的
# v1.6 直链 —— 明明线上已发 v1.7，用户却看到「更新服务器上也是 v1.6」，
# 以为没传。改为先用 GitHub 的 latest/download（永远指向最新 release），
# 再退回写死版本，最后 v1.0。版本比较仍由 is_newer 把关，不会误降级。
MANIFEST_FALLBACK = _REL + "/latest/download/latest.json"
FALLBACK_URLS = [
    MANIFEST_FALLBACK,
]
# 保留旧常量名给自检 / 旧调用；fetch_manifest 优先走 releases API。
CHECK_URL = RELEASES_API

UA = "lucky-jx3-updater/1.0"
CHUNK = 64 * 1024

# 2026-12-07：发布 / 更新后的统一程序名。从任何旧名字（lucky-jx3.exe、
# 开心大侠.exe、开心大侠v1.7.exe）在线更新上来，替换后都叫「开心大侠v<版本>.exe」，
# 和本地打包产物保持一致。以前只做「去掉版本号」，旧名会被原样保留。
RELEASE_BASENAME = "开心大侠"


# ── 版本比较 ────────────────────────────────────────
def ver_tuple(s):
    """'1.67' / 'v1.67' / '1.67.2' → (1, 67) / (1, 67, 2)，非数字一律当 0"""
    out = []
    for part in str(s or "").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    while len(out) > 1 and out[-1] == 0:
        out.pop()
    return tuple(out) or (0,)


def is_newer(remote, local):
    """远端版本是否比本地新（相等或更旧都返回 False）"""
    return ver_tuple(remote) > ver_tuple(local)


# ── 网络 ────────────────────────────────────────────
_UPD_OPENERS = None


def _openers():
    """先按系统代理走，失败再试直连。

    有些机器上 HTTPS_PROXY 指着一个已经关掉的代理，urllib 会一直报错，
    但浏览器直连是好的 —— 所以直连要留一路兜底。
    两个 opener 只建一次并复用（build_opener 每次新建 SSLContext 还会造环垃圾）。
    """
    global _UPD_OPENERS
    if _UPD_OPENERS is None:
        _UPD_OPENERS = (
            urllib.request.build_opener(),
            urllib.request.build_opener(urllib.request.ProxyHandler({})),
        )
    return _UPD_OPENERS


def _get(url, timeout=20):
    last = None
    for op in _openers():
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "Cache-Control": "no-cache",
            })
            with op.open(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:            # noqa: BLE001 网络异常种类太多，统一兜
            last = e
    raise last


def _manifest_urls_from_releases(raw):
    """从 GitHub releases 列表里挑出带 latest.json 的软件版本资产直链。"""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:                      # noqa: BLE001
        return []
    if not isinstance(data, list):
        return []
    urls = []
    for rel in data:
        if not isinstance(rel, dict):
            continue
        tag = str(rel.get("tag_name") or "")
        # ocr-models 这类资源 release 没有版本号，也没有 latest.json，跳过。
        if not re.match(r"^v\d+(?:\.\d+)*$", tag, re.I):
            continue
        if rel.get("draft") or rel.get("prerelease"):
            continue
        for a in rel.get("assets") or []:
            if (isinstance(a, dict)
                    and str(a.get("name") or "").lower() == "latest.json"):
                u = str(a.get("browser_download_url") or "")
                if u:
                    urls.append(u)
                break
    return urls


def _as_manifest(raw, url):
    man = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(man, dict) or not man.get("ver"):
        raise ValueError("清单格式不对")
    return man, url


def fetch_manifest(timeout=20):
    """返回 (manifest_dict, 实际用的 url)"""
    last = None
    for url in [CHECK_URL] + list(FALLBACK_URLS):
        try:
            raw = _get(url, timeout=timeout)
            if "api.github.com" in url:
                inner = None
                for manifest_url in _manifest_urls_from_releases(raw):
                    try:
                        return _as_manifest(
                            _get(manifest_url, timeout=timeout), manifest_url)
                    except Exception as e:  # noqa: BLE001
                        inner = e
                if inner is not None:
                    last = inner
                continue
            return _as_manifest(raw, url)
        except Exception as e:            # noqa: BLE001
            last = e
    raise last or RuntimeError("没有可用的更新源")


def _fetch_to(op, url, tmp, size, on_progress, idle_timeout, total_timeout=900):
    """用给定的 opener 把 url 流式写进 tmp，返回 (sha256, 已收字节, 总长度)

    idle_timeout  多久没收到一个字节就判死（应对连接被挂起）
    total_timeout 总时长兜底（应对「一直很慢但一直在收」的限速，28MB 给 15 分钟）
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept-Encoding": "identity",   # 别让 gzip 打乱总长度
    })
    h = hashlib.sha256()
    done = 0
    t0 = time.time()
    with op.open(req, timeout=idle_timeout) as r:
        total = int(r.headers.get("Content-Length") or 0) or int(size or 0)
        with open(tmp, "wb") as f:
            while True:
                chunk = r.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if on_progress:
                    on_progress(done, total)
                if total_timeout and time.time() - t0 > total_timeout:
                    raise TimeoutError("下载超过 %d 秒，已收取 %s"
                                       % (total_timeout, done))
    return h.hexdigest(), done, total


def _drop(path):
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def download(url, dst, size=0, on_progress=None, idle_timeout=25,
             retries=3, expect_sha="", total_timeout=900):
    """流式下载到 dst，返回路径。失败抛 RuntimeError（带最后一次原因）。"""
    folder = os.path.dirname(dst)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = dst + ".part"
    reason = ""
    for attempt in range(max(1, retries)):
        digest, done, total, err = "", 0, 0, None
        # 两个 opener 依次试：系统代理 → 直连。成功一个就跳出，绝不能都跑一遍。
        for op in _openers():
            try:
                digest, done, total = _fetch_to(op, url, tmp, size,
                                                on_progress, idle_timeout,
                                                total_timeout)
                err = None
                break
            except Exception as e:            # noqa: BLE001
                err = e
                _drop(tmp)
        if err is not None:
            reason = "%s: %s" % (type(err).__name__, err)
        else:
            try:
                if expect_sha and digest.lower() != str(expect_sha).strip().lower():
                    raise ValueError("sha256 不匹配：%s" % digest[:12])
                if total and done < total:
                    raise ValueError("只收到 %d / %d 字节" % (done, total))
                os.replace(tmp, dst)
                return dst
            except Exception as e:            # noqa: BLE001
                reason = "%s: %s" % (type(e).__name__, e)
                _drop(tmp)
        if attempt < retries - 1:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(reason or "下载失败")


# ── 替换 ────────────────────────────────────────────
def is_frozen():
    """是否打包程序。Nuitka 与 PyInstaller 的标志不同，两者都要认。

    Nuitka 只注入 ``__compiled__``、不设 ``sys.frozen``；PyInstaller 相反，
    只设 ``sys.frozen=True``、没有 ``__compiled__``。旧版只判前者，导致
    PyInstaller 版被当成源码模式，重启时拿 ``sys.executable`` 当 Python
    解释器 + 临时目录里的 .py 启动 → "Failed to start embedded python
    interpreter!"。
    """
    return ("__compiled__" in globals()
            or bool(getattr(sys, "frozen", False)))


def exe_path():
    """当前真正的 exe 路径（onefile 下不是 sys.executable）"""
    if is_frozen():
        # Nuitka onefile：sys.executable 是临时解压副本，真实 exe 在环境变量里
        env = os.environ.get("NUITKA_ONEFILE_BINARY") or ""
        if env and os.path.isfile(env):
            return os.path.abspath(env)
        # PyInstaller：sys.executable 就是真实 exe 本身
        if getattr(sys, "frozen", False):
            return os.path.abspath(sys.executable)
    return os.path.abspath(sys.argv[0] or "")


def updates_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "JX3KeyMover", "updates")
    os.makedirs(d, exist_ok=True)
    return d


def _quote(p):
    return '"' + str(p).replace('"', "") + '"'


def _psq(p):
    """PowerShell 单引号字面量"""
    return "'" + str(p).replace("'", "''") + "'"


_VER_TAIL = re.compile(r"(?:[\s_\-]*v?\d+(?:\.\d+)+)\s*(?:\(\d+\))?$", re.I)


def release_target(target, ver=""):
    """在线更新 / 安装后的统一文件名：开心大侠v<新版本>.exe

    2026-12-07 用户要求：从旧版本更新上来的也显示同一个文件名。
    旧实现只做「去掉版本号」，结果三种旧名给出三种名字：
        lucky-jx3.exe        → lucky-jx3.exe
        开心大侠v1.7.exe     → 开心大侠.exe
        开心大侠.exe         → 开心大侠.exe
    现在一律按新版本号生成，和打包产物（spec 的 name）完全一致。
    ver 为空时退回从当前文件名里抠旧版本，保证历史调用点不会得到空名字。
    """
    d, _fn = os.path.split(str(target or ""))
    v = str(ver or "").strip().lstrip("vV")
    if not v:
        v = version_of_name(target)
    name = RELEASE_BASENAME + ("v" + v if v else "") + ".exe"
    return os.path.join(d, name)


def plain_target(target, ver=""):
    """旧调用名保留：语义已改为 release_target（统一发布名）"""
    return release_target(target, ver)


def versioned_target(target, ver=""):
    """旧调用名保留：和 plain_target 一样返回统一发布名"""
    return release_target(target, ver)


def version_of_name(path):
    """从文件名里抠出旧版本号（没有就返回空串）

    主程序要拿它算备份文件名，所以是公开 API（以前叫 _ver_of_name，
    跨模块调私有函数，改名就会静默失效）。
    """
    stem = os.path.splitext(os.path.basename(str(path or "")))[0]
    m = _VER_TAIL.search(stem)
    if not m:
        return ""
    return m.group(0).strip(" _-").lstrip("vV")


def _write_shortcut_fixer(old, new):
    """桌面 / 开始菜单里指向旧 exe 的快捷方式，改指到新文件名

    文件名带版本号后，快捷方式会断；这里在替换完成后顺手修一遍。
    """
    ps = os.path.join(updates_dir(), "fix_shortcut.ps1")
    body = (
        "$ErrorActionPreference='SilentlyContinue'\r\n"
        "$old=%s\r\n"
        "$new=%s\r\n"
        "$dirs=@(\"$env:USERPROFILE\\Desktop\",\"$env:PUBLIC\\Desktop\","
        "\"$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\","
        "\"$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\")\r\n"
        "$ws=New-Object -ComObject WScript.Shell\r\n"
        "foreach($d in $dirs){\r\n"
        "  if(-not (Test-Path $d)){ continue }\r\n"
        "  Get-ChildItem -Path $d -Filter *.lnk -Recurse | ForEach-Object {\r\n"
        "    try{\r\n"
        "      $s=$ws.CreateShortcut($_.FullName)\r\n"
        "      if($s.TargetPath -and ($s.TargetPath -ieq $old)){\r\n"
        "        $s.TargetPath=$new\r\n"
        "        $s.WorkingDirectory=(Split-Path $new)\r\n"
        "        $s.Save()\r\n"
        "      }\r\n"
        "    }catch{}\r\n"
        "  }\r\n"
        "}\r\n"
    ) % (_psq(old), _psq(new))
    try:
        with open(ps, "w", encoding="utf-8-sig", newline="") as f:
            f.write(body)
        return ps
    except OSError:
        return ""


def apply_update(new_exe, target=None, ver="", old_ver="", wait=2, run=True):
    """写 ps1：等本进程退出 → 旧程序改名成带版本号的备份 → 换上统一发布名的新 exe

    target 是当前运行中的 exe；ver 是新版本号，决定替换后的文件名
    （开心大侠v<ver>.exe，不再沿用旧名）；old_ver 是当前版本号，用来给备份命名
    （target 名里带了版本号时以名字为准）。
    改用 UTF-8 BOM 的 PowerShell 脚本代替 .bat（cmd.exe 在 .bat 内切 chcp 65001
    会错位文件指针，导致中文路径与标签被截断），全系统语言稳定支持中文文件名。
    run=False 只生成脚本不执行，给测试用。返回脚本路径，调用方随后退出程序。
    """
    target = os.path.normpath(target or exe_path())
    new_exe = os.path.normpath(new_exe)
    if not target or not os.path.isfile(target):
        raise RuntimeError("找不到当前程序位置")
    if not os.path.isfile(new_exe):
        raise RuntimeError("更新包不见了")

    dst = plain_target(target, ver)
    d, _fn = os.path.split(dst)
    # 备份按【当前这一份】的原名来起，否则从 lucky-jx3 更新上来会叫出
    # 「开心大侠v1.8_v1.7_backup.exe」这种重复版本号的怪名字。
    tstem, text = os.path.splitext(os.path.basename(target))
    ov = version_of_name(target) or str(old_ver or "").strip().lstrip("vV") or "old"
    bak = os.path.join(d, "%s_v%s_backup%s"
                       % (tstem.strip(" _-") or RELEASE_BASENAME, ov, text or ".exe"))
    ps1 = os.path.join(updates_dir(), "apply_update.ps1")

    pid = os.getpid()
    wait_sec = max(1, int(wait or 2))
    wait_max = max(15, wait_sec + 12)
    fix_lnk = (os.path.normcase(target) != os.path.normcase(dst))
    body = (
        "$ErrorActionPreference = 'SilentlyContinue'\r\n"
        "$oldPid = %d\r\n"
        "$target = %s\r\n"
        "$bak    = %s\r\n"
        "$newExe = %s\r\n"
        "$dst    = %s\r\n"
        # 等旧进程彻底退出
        "for ($i = 0; $i -lt %d; $i++) {\r\n"
        "  if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { break }\r\n"
        "  Start-Sleep -Seconds 1\r\n"
        "}\r\n"
        "Start-Sleep -Seconds %d\r\n"
        # ① 当前程序先改名留底（带重试，等 PyInstaller onefile 父进程释放文件锁）
        "$moved = $false\r\n"
        "for ($m = 0; $m -lt 15; $m++) {\r\n"
        "  if (-not (Test-Path -LiteralPath $target)) { $moved = $true; break }\r\n"
        "  try {\r\n"
        "    Move-Item -LiteralPath $target -Destination $bak -Force -ErrorAction Stop\r\n"
        "    $moved = $true; break\r\n"
        "  } catch {\r\n"
        "    Start-Sleep -Seconds 1\r\n"
        "  }\r\n"
        "}\r\n"
        "if (-not $moved) {\r\n"
        "  if (Test-Path -LiteralPath $target) {\r\n"
        "    Start-Process -FilePath $target\r\n"
        "  }\r\n"
        "  Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue\r\n"
        "  exit 1\r\n"
        "}\r\n"
        # ② 新包放到位（统一发布名：开心大侠v<新版本>.exe）
        "$placed = $false\r\n"
        "try {\r\n"
        "  Move-Item -LiteralPath $newExe -Destination $dst -Force -ErrorAction Stop\r\n"
        "  $placed = $true\r\n"
        "} catch {\r\n"
        "  try {\r\n"
        "    Copy-Item -LiteralPath $newExe -Destination $dst -Force -ErrorAction Stop\r\n"
        "    Remove-Item -LiteralPath $newExe -Force -ErrorAction SilentlyContinue\r\n"
        "    $placed = $true\r\n"
        "  } catch {}\r\n"
        "}\r\n"
        "if ($placed -and (Test-Path -LiteralPath $dst)) {\r\n"
        "  Start-Process -FilePath $dst\r\n"
    ) % (pid, _psq(target), _psq(bak), _psq(new_exe), _psq(dst), wait_max, wait_sec)

    if fix_lnk:
        body += (
            "  $dirs = @(\"$env:USERPROFILE\\Desktop\",\"$env:PUBLIC\\Desktop\","
            "\"$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs\","
            "\"$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\")\r\n"
            "  $ws = New-Object -ComObject WScript.Shell\r\n"
            "  foreach ($d in $dirs) {\r\n"
            "    if (-not (Test-Path $d)) { continue }\r\n"
            "    Get-ChildItem -Path $d -Filter *.lnk -Recurse | ForEach-Object {\r\n"
            "      try {\r\n"
            "        $s = $ws.CreateShortcut($_.FullName)\r\n"
            "        if ($s.TargetPath -and ($s.TargetPath -ieq $target)) {\r\n"
            "          $s.TargetPath = $dst\r\n"
            "          $s.WorkingDirectory = (Split-Path $dst)\r\n"
            "          $s.Save()\r\n"
            "        }\r\n"
            "      } catch {}\r\n"
            "    }\r\n"
            "  }\r\n"
        )

    body += (
        "} else {\r\n"
        "  if ((-not (Test-Path -LiteralPath $target)) -and (Test-Path -LiteralPath $bak)) {\r\n"
        "    Move-Item -LiteralPath $bak -Destination $target -Force -ErrorAction SilentlyContinue\r\n"
        "  }\r\n"
        "  if (Test-Path -LiteralPath $target) {\r\n"
        "    Start-Process -FilePath $target\r\n"
        "  }\r\n"
        "}\r\n"
        "Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue\r\n"
    )

    with open(ps1, "w", encoding="utf-8-sig", newline="") as f:
        f.write(body)

    CREATE_NO_WINDOW = 0x08000000
    if run:
        # 清掉 Nuitka / PyInstaller 的父进程环境变量，让新 exe 按全新进程启动
        env = dict(os.environ)
        for k in ("NUITKA_ONEFILE_PARENT", "NUITKA_ONEFILE_BINARY",
                  "NUITKA_ONEFILE_TEMP", "NUITKA_ONEFILE_START",
                  "NUITKA_ONEFILE_TIME_US", "NUITKA_ONEFILE_RANDOM",
                  "_MEIPASS2"):
            env.pop(k, None)
        subprocess.Popen(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", ps1],
            creationflags=CREATE_NO_WINDOW,
            close_fds=True, env=env,
        )
    return ps1


def human_size(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    if n >= 1048576:
        return "%.1f MB" % (n / 1048576)
    if n >= 1024:
        return "%.0f KB" % (n / 1024)
    return "%d B" % n
