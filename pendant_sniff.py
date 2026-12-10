# -*- coding: utf-8 -*-
"""剑网3「角色挂件列表」抓包监控（Windows pktmon，需管理员）

用法：
    python pendant_sniff.py            # 自提权 → 抓包 → 你按提示操作游戏 → 回车停止 → 分析
    python pendant_sniff.py --t 90     # 最多抓 90 秒后自动停止（防忘按回车）

原理：
    pktmon start --capture --pkt-size 0 抓全量原始包 → etl2pcap 转 pcapng
    → 本机解析 pcapng 的 TCP/UDP 载荷，找明文字符串 / 挂件名 / JSON / URL。
    注意：游戏主协议多半加密，能否看到挂件名取决于协议是否明文，抓到就有，抓不到如实报告。

输出目录：D:/WorkBuddy/workspace/辛启昌/jx3_v204/_sniff/
    capture.etl   原始 ETL
    capture.pcapng  Wireshark 可打开
    capture.txt   pktmon 文本
    report.txt    人话报告
    summary.json  结构化统计
"""
import ctypes
import json
import os
import re
import struct
import subprocess
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "_sniff"
PKTMON = "pktmon"
ETL = OUT / "capture.etl"
PCAP = OUT / "capture.pcapng"
TXT = OUT / "capture.txt"


def log(msg):
    print(msg, flush=True)
    try:
        OUT.mkdir(parents=True, exist_ok=True)
        with (OUT / "run.log").open("a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def ensure_admin():
    if is_admin():
        return True
    log("[提权] pktmon 需要管理员，正在弹 UAC …")
    params = " ".join('"%s"' % a for a in sys.argv[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, '"%s" %s' % (Path(__file__).resolve(), params), None, 1
    )
    if int(rc) <= 32:
        log("[错误] 提权失败 (rc=%s)，请右键本文件 → 以管理员身份运行。" % rc)
    else:
        log("[提权] 已发起提权请求，等待 UAC 确认 …（本进程退出）")
    return False


def run(cmd, capture=False):
    log("  $ " + " ".join(str(x) for x in cmd))
    if capture:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", shell=False)
        return r
    return subprocess.run(cmd, shell=False)


def game_connections():
    """记录游戏进程当前的外网连接，供报告对照。"""
    ps = r'''
$p=(Get-Process JX3ClientX64,SeasunGame -ErrorAction SilentlyContinue).Id
Get-NetTCPConnection -ErrorAction SilentlyContinue |
  Where-Object { $p -contains $_.OwningProcess -and $_.RemoteAddress -notmatch '^(127\.|0\.0\.0\.0|::|169\.254)' } |
  Select-Object OwningProcess,LocalPort,RemoteAddress,RemotePort,State |
  ConvertTo-Json -Compress
'''
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, errors="replace")
        data = json.loads(r.stdout.strip() or "[]")
        if isinstance(data, dict):
            data = [data]
        return data
    except Exception as e:
        log("  [警告] 读取游戏连接失败：%s" % e)
        return []


def load_pendant_names():
    """挂件名从 pendant_data.py 取，用于命中判断。"""
    names = set()
    try:
        sys.path.insert(0, str(HERE))
        import pendant_data
        for row in getattr(pendant_data, "ROWS", []):
            if len(row) >= 5:
                for item in (row[4], row[5] if len(row) > 5 else ""):
                    if item and isinstance(item, str) and len(item) >= 2:
                        names.add(item.strip())
    except Exception as e:
        log("  [警告] 读挂件名失败：%s" % e)
    return names


# ---------- pcapng 极简解析 ----------
def parse_pcapng(path):
    """返回 [(proto, src, sport, dst, dport, payload)]，proto 为 'TCP'/'UDP'。"""
    pkts = []
    if not path.exists():
        return pkts
    data = path.read_bytes()
    off = 0
    linktype = 1  # 默认 Ethernet
    while off + 12 <= len(data):
        btype, blen = struct.unpack_from("<II", data, off)
        if blen < 12 or off + blen > len(data):
            break
        body = data[off + 8: off + blen - 4]
        if btype == 0x0A0D0D0A:  # SHB
            pass
        elif btype == 1:  # IDB
            if len(body) >= 8:
                linktype = struct.unpack_from("<H", body, 0)[0]
        elif btype == 6:  # EPB
            # iface_id(4) ts_hi(4) ts_lo(4) cap_len(4) orig_len(4) packet...
            if len(body) >= 20:
                caplen = struct.unpack_from("<I", body, 12)[0]
                pkt = body[20:20 + caplen]
                parsed = parse_frame(pkt, linktype)
                if parsed:
                    pkts.append(parsed)
        off += blen
    return pkts


def parse_frame(pkt, linktype):
    try:
        if linktype == 1:
            if len(pkt) < 14:
                return None
            eth = struct.unpack_from(">H", pkt, 12)[0]
            if eth != 0x0800:
                return None
            ip = pkt[14:]
        elif linktype == 101:
            ip = pkt
        else:
            return None
        if len(ip) < 20:
            return None
        ver_ihl = ip[0]
        if (ver_ihl >> 4) != 4:
            return None
        ihl = (ver_ihl & 0x0F) * 4
        proto = ip[9]
        src = ".".join(str(b) for b in ip[12:16])
        dst = ".".join(str(b) for b in ip[16:20])
        total = struct.unpack_from(">H", ip, 2)[0]
        frag = struct.unpack_from(">H", ip, 6)[0] & 0x1FFF
        if frag:  # 只看首片
            return None
        l4 = ip[ihl:total]
        if proto == 6 and len(l4) >= 20:
            sport, dport = struct.unpack_from(">HH", l4, 0)
            doff = (l4[12] >> 4) * 4
            return ("TCP", src, sport, dst, dport, l4[doff:])
        if proto == 17 and len(l4) >= 8:
            sport, dport = struct.unpack_from(">HH", l4, 0)
            return ("UDP", src, sport, dst, dport, l4[8:])
    except Exception:
        pass
    return None


def payload_strings(payload, minlen=4):
    """尽量提取可读文本：UTF-8 / GBK / ASCII。"""
    out = []
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            s = payload.decode(enc, errors="ignore")
        except Exception:
            continue
        # 可打印片段（含中文）
        for m in re.finditer(r"[\x20-\x7e\u4e00-\u9fff]{%d,}" % minlen, s):
            t = m.group(0).strip()
            if t and t not in out:
                out.append(t)
            if len(out) > 40:
                break
        if out:
            break
    return out


def main():
    if not ensure_admin():
        return 1
    OUT.mkdir(parents=True, exist_ok=True)
    for f in (ETL, PCAP, TXT, OUT / "stop.flag", OUT / "done.flag"):
        if f.exists():
            f.unlink()

    limit = 0
    if "--t" in sys.argv:
        try:
            limit = int(sys.argv[sys.argv.index("--t") + 1])
        except Exception:
            pass
    auto = "--auto" in sys.argv   # 定时抓、定时停，不等人按回车（给我自己跑用）
    signal_mode = "--signal" in sys.argv  # 等 _sniff/stop.flag 出现才停（可控模式）
    STOP_FLAG = OUT / "stop.flag"

    log("=" * 66)
    log("剑网3 挂件列表抓包监控（pktmon）")
    log("=" * 66)
    conns = game_connections()
    log("[游戏当前外网连接] %d 条" % len(conns))
    for c in conns[:12]:
        log("  pid=%s  %s:%s -> %s:%s  %s" % (
            c.get("OwningProcess"), c.get("LocalAddress", ""), c.get("LocalPort"),
            c.get("RemoteAddress"), c.get("RemotePort"), c.get("State")))

    log("\n[1/4] 清空旧过滤器 …")
    run([PKTMON, "filter", "remove"])
    log("\n[2/4] 启动抓包（全量、完整包）…")
    r = run([PKTMON, "start", "--capture", "--pkt-size", "0",
             "--file-name", str(ETL), "--file-size", "256", "--log-mode", "circular"],
            capture=True)
    if r.returncode != 0:
        log("启动失败：\n" + (r.stdout or "") + (r.stderr or ""))
        return 2
    log(r.stdout.strip())

    log("\n" + "-" * 66)
    if auto:
        log(">>> 【自动模式】现在切到游戏，打开【挂件列表】并翻几页。")
        log(">>> 脚本将抓 %d 秒后自动停止，无须按回车。" % limit)
    else:
        log(">>> 现在切到游戏，打开【挂件列表】并翻几页。")
        log(">>> 操作完回到这里按【回车】停止抓包" + ("（%d 秒后自动停）" % limit if limit else "") + " …")
    log("-" * 66)
    t0 = time.time()
    try:
        if signal_mode:
            log(">>> 【信号模式】等待 stop.flag …（最多 %d 秒兜底）" % (limit or 300))
            deadline = t0 + (limit or 300)
            while time.time() < deadline:
                if STOP_FLAG.exists():
                    log(">>> 收到 stop.flag，停止抓包。")
                    break
                time.sleep(0.5)
        elif auto:
            time.sleep(limit)
        elif limit:
            # 定时等待，同时允许回车提前结束
            import threading
            done = threading.Event()
            th = threading.Thread(target=lambda: (input(), done.set()), daemon=True)
            th.start()
            while not done.wait(0.5) and time.time() - t0 < limit:
                pass
        else:
            input()
    except KeyboardInterrupt:
        pass
    dur = time.time() - t0
    log("\n[3/4] 停止抓包（%.1f 秒）…" % dur)
    run([PKTMON, "stop"])
    run([PKTMON, "filter", "remove"])

    log("\n[4/4] 转换并分析 …")
    r = run([PKTMON, "etl2pcap", str(ETL), str(PCAP)], capture=True)
    if r.returncode != 0:
        log("  etl2pcap 失败：" + (r.stdout or "") + (r.stderr or ""))
    r = run([PKTMON, "etl2txt", str(ETL), str(TXT)], capture=True)
    if r.returncode != 0:
        log("  etl2txt 失败：" + (r.stdout or "") + (r.stderr or ""))

    pkts = parse_pcapng(PCAP)
    log("  解析出 %d 个 IP 包" % len(pkts))
    names = load_pendant_names()
    log("  挂件名库 %d 条" % len(names))

    # 统计对话
    conv = Counter()
    payloads = []
    for proto, src, sport, dst, dport, pl in pkts:
        if not pl:
            continue
        key = "%s %s:%s -> %s:%s" % (proto, src, sport, dst, dport)
        conv[key] += len(pl)
        payloads.append((key, pl))

    # 命中挂件名 / 常见结构
    hits = defaultdict(set)
    url_hits = Counter()
    struct_hits = Counter()
    for key, pl in payloads:
        for s in payload_strings(pl):
            for n in names:
                if n in s and len(n) >= 3:
                    hits[key].add(n)
            if s.startswith(("http://", "https://", "GET ", "POST ", "HTTP/")):
                url_hits[s[:160]] += 1
            for tag in ("jx3box", "node.jx3box", "qingpei", "icon", "json", "PENDANT",
                        "pendant", "role", "item", "appearance", "collect"):
                if tag.lower() in s.lower():
                    struct_hits[tag] += 1

    # 出报告
    rep = OUT / "report.txt"
    lines = []
    lines.append("剑网3 挂件列表抓包报告")
    lines.append("时长 %.1f 秒 | IP 包 %d | 有载荷包 %d" % (dur, len(pkts), len(payloads)))
    lines.append("")
    lines.append("== 游戏外网连接（抓包前） ==")
    for c in conns:
        lines.append("  pid=%s %s:%s -> %s:%s %s" % (
            c.get("OwningProcess"), c.get("LocalAddress", ""), c.get("LocalPort"),
            c.get("RemoteAddress"), c.get("RemotePort"), c.get("State")))
    lines.append("")
    lines.append("== 载荷字节数 TOP 20 对话 ==")
    for k, v in conv.most_common(20):
        lines.append("  %10d B  %s" % (v, k))
    lines.append("")
    lines.append("== 命中挂件名 ==")
    if hits:
        for k, ns in hits.items():
            lines.append("  %s :: %s" % (k, ", ".join(sorted(ns))))
    else:
        lines.append("  （无命中：游戏协议多半加密，或挂件列表纯本地渲染）")
    lines.append("")
    lines.append("== URL / HTTP 片段 ==")
    for s, n in url_hits.most_common(20):
        lines.append("  x%d  %s" % (n, s))
    lines.append("")
    lines.append("== 结构关键词 ==")
    for t, n in struct_hits.most_common():
        lines.append("  %-14s %d" % (t, n))
    lines.append("")
    lines.append("== 前 30 个可读载荷片段 ==")
    for key, pl in payloads[:30]:
        ss = payload_strings(pl)
        if ss:
            lines.append("  [%s] %s" % (key, " | ".join(ss[:3])[:220]))
    rep.write_text("\n".join(lines), encoding="utf-8")

    summary = {
        "duration": round(dur, 2), "packets": len(pkts), "payload_packets": len(payloads),
        "connections_before": conns,
        "top_conversations": [{"k": k, "bytes": v} for k, v in conv.most_common(20)],
        "pendant_hits": {k: sorted(v) for k, v in hits.items()},
        "urls": dict(url_hits), "struct_keywords": dict(struct_hits),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    log("\n完成！产物在 %s" % OUT)
    log("  report.txt / summary.json / capture.pcapng（可用 Wireshark 打开）")
    log("\n关键结论：%s" % (
        "抓到挂件名明文，见 report.txt" if hits else
        "未抓到挂件名明文 —— 很可能协议加密或挂件列表纯本地渲染"))
    (OUT / "done.flag").write_text("done", encoding="utf-8")
    log("\n窗口 10 秒后关闭 …")
    time.sleep(10)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        tb = traceback.format_exc()
        log("[崩溃] " + tb)
        try:
            (OUT / "crash.txt").write_text(tb, encoding="utf-8")
        except Exception:
            pass
        sys.exit(99)
