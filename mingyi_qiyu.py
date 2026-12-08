# -*- coding: utf-8 -*-
"""本机茗伊「奇遇本日尝试次数」读取。

数据源：茗伊 MY_RoleStatistics 的奇遇统计（serendipity_stat.jx3dat）。
明文结构为 {guid: {"serendipity_<定义表ID>": {"count": n, ...}, ...}}，
分母来自定义表 data/serendipity/zhcn_hd.jx3dat 的 nMaxAttemptNum（绝大多数=3）。

由于 jx3dat 是 AES-CBC + CNDKG 加密、密钥派生在 MiCan 的编译模块里，
程序不内置解密算法，改用「已解出的明文快照」按文件哈希匹配：
  - jcl_data/qiyu_attempt_def.json      qiyu_id -> {max, def_id}
  - jcl_data/qiyu_attempt_snapshot.json guid -> {def_id: count}
快照可用 probe脚本/_probe_ser_decrypt.py 重新生成后替换。
读不到 / 无当天数据时一律返回 0，界面显示 0/N。
"""
import os
import sys
import json
from pathlib import Path

_DEF_CACHE = None
_SNAP_CACHE = None


def _data_dir():
    """数据文件目录：打包后 _MEIPASS，否则源码同目录。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "jcl_data"
    return Path(__file__).resolve().parent / "jcl_data"


def _load(name):
    p = _data_dir() / name
    try:
        return json.loads(p.read_text("utf-8"))
    except Exception:
        return {}


def load_def():
    """qiyu_id(str) -> {"max": n, "def_id": str|None}"""
    global _DEF_CACHE
    if _DEF_CACHE is None:
        _DEF_CACHE = _load("qiyu_attempt_def.json")
    return _DEF_CACHE


def load_snapshot():
    """guid(str) -> {def_id(str): count(int)}"""
    global _SNAP_CACHE
    if _SNAP_CACHE is None:
        _SNAP_CACHE = _load("qiyu_attempt_snapshot.json")
    return _SNAP_CACHE


def max_attempt(qiyu_id):
    """某奇遇的分母 N；无定义默认 3。"""
    d = load_def().get(str(qiyu_id)) or {}
    try:
        n = int(d.get("max") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else 3


def attempt(guid, qiyu_id):
    """某角色某奇遇的本日已尝试次数；无数据默认 0。

    guid: 本机茗伊 18 位 GUID（ownerkey），或低 32 位 roleId（自动兼容）。
    """
    if not guid:
        return 0
    g = str(guid).strip()
    snap = load_snapshot()
    # 精确 GUID 命中
    rec = snap.get(g)
    if rec is None:
        # roleId -> GUID 兜底：低 32 位相等
        for k, v in snap.items():
            try:
                if (int(k) & 0xFFFFFFFF) == (int(g) & 0xFFFFFFFF):
                    rec = v
                    break
            except (TypeError, ValueError):
                continue
    if not rec:
        return 0
    d = load_def().get(str(qiyu_id)) or {}
    did = str(d.get("def_id") or "")
    if not did:
        return 0
    try:
        return max(0, int(rec.get(did, 0)))
    except (TypeError, ValueError):
        return 0


def qiyu_guid_for_role(role):
    """从角色字典里取本机 GUID（ownerkey / guid），没有返回空。"""
    if not isinstance(role, dict):
        return ""
    for k in ("ownerkey", "guid", "local_guid", "jx3id"):
        v = role.get(k)
        if v:
            return str(v).strip()
    return ""


def reload():
    """快照文件被外部更新后强制重载。"""
    global _DEF_CACHE, _SNAP_CACHE
    _DEF_CACHE = None
    _SNAP_CACHE = None
