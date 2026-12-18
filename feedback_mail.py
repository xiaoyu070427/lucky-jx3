"""问题反馈：把用户填写的内容 POST 到自建收件服务（飞牛 NAS）。

配置文件 jcl_data/feedback_config.json（随程序打包），也可被
%APPDATA%\\JX3KeyMover\\feedback_config.json 覆盖，便于打包后免重编译改地址。

只保留一个公开的 endpoint + token；邮箱授权码等密钥只在服务端，
exe 里不再带任何密钥，从根本上避开异地登录验证码问题。

纯标准库实现：urllib + json，不依赖第三方 SDK / SMTP。
（模块名沿用 feedback_mail，保持调用方接口不变。）
"""

import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

_DEFAULTS = {
    "enabled": False,
    "endpoint": "",
    "token": "",
    "insecure": False,
}

# 默认启用标准 TLS 证书校验（*.20070427.com 已配正规通配证书）；
# 若用户自建了自签证书的反代，可在 %APPDATA% 覆盖配置里显式设 "insecure": true。
_SSL_CTX = ssl.create_default_context()
_SSL_CTX_INSECURE = None
_TIMEOUT = 15
_FEEDBACK_OPENER = None
_FEEDBACK_OPENER_INSECURE = None


def _feedback_opener(insecure=False):
    """反馈发送复用同一个 opener（避免每发一次就新建 SSLContext/Handler 环垃圾）。"""
    global _FEEDBACK_OPENER, _FEEDBACK_OPENER_INSECURE, _SSL_CTX_INSECURE
    if insecure:
        if _FEEDBACK_OPENER_INSECURE is None:
            _SSL_CTX_INSECURE = ssl.create_default_context()
            _SSL_CTX_INSECURE.check_hostname = False
            _SSL_CTX_INSECURE.verify_mode = ssl.CERT_NONE
            _FEEDBACK_OPENER_INSECURE = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=_SSL_CTX_INSECURE))
        return _FEEDBACK_OPENER_INSECURE
    if _FEEDBACK_OPENER is None:
        _FEEDBACK_OPENER = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=_SSL_CTX))
    return _FEEDBACK_OPENER


def _candidate_dirs():
    """源码 / Nuitka onefile 解压目录 / exe 目录，全部作为查找起点。"""
    dirs = [Path(__file__).resolve().parent]
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        dirs.append(Path(meipass))
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).resolve().parent)
    return dirs


def builtin_config_path():
    """与 jcl_calc.data_dir() 同口径：onefile 下数据实际在 _MEIPASS/jcl_data。"""
    dirs = _candidate_dirs()
    for d in dirs:
        for p in (d / "jcl_data" / "feedback_config.json",
                  d / "feedback_config.json"):
            if p.is_file():
                return p
    return dirs[0] / "jcl_data" / "feedback_config.json"


def user_config_path():
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "JX3KeyMover" / "feedback_config.json"


def load_config():
    """内置配置为底，用户目录配置覆盖；文件缺失/损坏都退回默认值。"""
    cfg = dict(_DEFAULTS)
    for path in (builtin_config_path(), user_config_path()):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in _DEFAULTS})
        except Exception:
            continue
    return cfg


def is_ready(cfg=None):
    """配置是否完整可用（不暴露 token）。"""
    cfg = cfg or load_config()
    return bool(cfg.get("enabled") and cfg.get("endpoint") and cfg.get("token"))


def send_feedback(text, contact="", meta=None, cfg=None):
    """发送反馈。返回 (成功与否, 给用户看的提示)。异常信息不泄露 token。"""
    cfg = cfg or load_config()
    if not is_ready(cfg):
        return False, "反馈功能尚未配置好，请稍后再试。"
    body = (text or "").strip()
    if len(body) < 4:
        return False, "请多写几个字，方便定位问题。"

    endpoint = str(cfg["endpoint"]).strip()
    token = str(cfg["token"]).strip()
    payload = json.dumps(
        {"text": body, "contact": (contact or "").strip(), "meta": meta or {}},
        ensure_ascii=False,
    ).encode("utf-8")

    # 有人可能配置了不走代理的内网地址；让 urllib 按实际情况处理，
    # 这里不做强制 no_proxy，交给系统环境变量（用户目录配置可自行调整）。
    # opener 模块级复用一次：每次 build_opener 都会建 SSLContext/Handler 环垃圾。
    opener = _feedback_opener(insecure=bool(cfg.get("insecure")))
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8",
                 "X-App-Token": token},
        method="POST",
    )
    try:
        with opener.open(req, timeout=_TIMEOUT) as resp:
            raw = resp.read(4096)
        try:
            result = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            result = {}
        if result.get("ok"):
            return True, "已发送，感谢反馈！"
        return False, "发送失败，请稍后重试。"
    except urllib.error.HTTPError as e:
        if e.code == 429:
            return False, "反馈太频繁，请稍后再试。"
        if e.code in (401, 403):
            return False, "反馈功能尚未配置好，请稍后再试。"
        return False, "发送失败，请检查网络连接后重试。"
    except (urllib.error.URLError, OSError):
        return False, "发送失败，请检查网络连接后重试。"
    except Exception:
        return False, "发送失败，请稍后重试。"
