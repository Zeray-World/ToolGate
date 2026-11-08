# -*- coding: utf-8 -*-
"""
netinfo.py —— 网络与环境信息

用途：
1. 取本机局域网 IP（多网卡时优先选有默认网关的那张）。
2. 由 IP 反查设备名（NetBIOS / 反解 DNS，带缓存）。
3. 解析 User-Agent，判断是哪个程序/设备在调用。
4. 生成二维码（纯标准库没法画，这里提供一个可选的“文本二维码”降级方案，
   若安装了 qrcode 就用图片，没装就提示用户手动输入地址）。
"""

from __future__ import annotations

import ipaddress
import socket
import subprocess
import threading

# ---------------------------------------------------------------- IP

_cached_ips: list[tuple[str, str]] = []
_ip_lock = threading.Lock()


def local_ips(refresh: bool = False) -> list[tuple[str, str]]:
    """
    返回 [(IP, 网卡名), ...]，只包含 IPv4 私有地址。
    用 socket 探测默认出口 + 补充所有网卡。
    """
    global _cached_ips
    with _ip_lock:
        if _cached_ips and not refresh:
            return list(_cached_ips)

    ips: list[tuple[str, str]] = []
    seen: set[str] = set()

    # 1) 主出口：连一个外部地址（UDP，不发包），拿本机出口 IP
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            primary = s.getsockname()[0]
        finally:
            s.close()
        if primary and not primary.startswith("127."):
            ips.append((primary, "主网卡"))
            seen.add(primary)
    except Exception:
        pass

    # 2) 补充所有网卡地址
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip in seen or ip.startswith("127."):
                continue
            try:
                addr = ipaddress.ip_address(ip)
                if not addr.is_private:
                    continue
            except ValueError:
                continue
            ips.append((ip, hostname))
            seen.add(ip)
    except Exception:
        pass

    # 3) Windows 下用 ipconfig 兜底（能拿到网卡名）
    if not ips and hasattr(subprocess, "run"):
        try:
            out = subprocess.run(
                ["ipconfig"], capture_output=True, timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.decode("gbk", errors="replace")
            for line in out.splitlines():
                line = line.strip()
                if "IPv4" in line and ":" in line:
                    ip = line.split(":")[-1].strip()
                    try:
                        if ipaddress.ip_address(ip).is_private and ip not in seen:
                            ips.append((ip, "网卡"))
                            seen.add(ip)
                    except ValueError:
                        pass
        except Exception:
            pass

    with _ip_lock:
        _cached_ips = ips
    return list(ips)


def primary_ip() -> str:
    ips = local_ips()
    return ips[0][0] if ips else "127.0.0.1"


# ---------------------------------------------------------------- 设备名

_name_cache: dict[str, str] = {}
_name_lock = threading.Lock()
# setdefaulttimeout 改的是全进程默认值，反查期间要独占，否则并发线程会互相覆盖
_dns_lock = threading.Lock()


def resolve_device(ip: str, timeout: float = 0.6) -> str:
    """
    IP -> 设备名。依次尝试：缓存 / 反解 DNS / NetBIOS(nbtstat)。
    查不到就返回空字符串（界面显示为“未知设备”）。
    """
    if not ip or ip.startswith("127.") or ip in ("::1", ""):
        return "本机"

    with _name_lock:
        if ip in _name_cache:
            return _name_cache[ip]

    name = ""
    resolved = ""            # 非空表示真正查到了名字（可以缓存）
    cacheable = True         # False 表示这次是失败/超时，不能写进缓存

    # 1) 反向 DNS
    try:
        with _dns_lock:
            old_timeout = socket.getdefaulttimeout()
            socket.setdefaulttimeout(timeout)
            try:
                name = socket.gethostbyaddr(ip)[0]
            finally:
                socket.setdefaulttimeout(old_timeout)
    except Exception:
        name = ""

    # 反解经常返回 IP 本身，那不是设备名
    if name and name.strip() == ip:
        name = ""

    # 2) Windows: nbtstat -A
    if not name:
        try:
            out = subprocess.run(
                ["nbtstat", "-A", ip], capture_output=True, timeout=2,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.decode("gbk", errors="replace")
            if out.strip():
                for line in out.splitlines():
                    if "<00>" in line and "UNIQUE" in line.upper():
                        cand = line.split("<00>")[0].strip()
                        if cand and not cand.startswith("MAC"):
                            name = cand
                            break
            else:
                # 没有输出通常是超时/主机不在线，属于暂时性失败
                cacheable = False
        except subprocess.TimeoutExpired:
            cacheable = False
        except Exception:
            cacheable = False

    # 3) 清理后缀
    if name:
        name = name.split(".")[0].strip()
        resolved = name

    if cacheable:
        with _name_lock:
            _name_cache[ip] = resolved
    return resolved


# ---------------------------------------------------------------- UA 解析

_UA_RULES = [
    ("curl",           ["curl/"]),
    ("PowerShell",     ["windows powershell", "powershell"]),
    ("Python 脚本",     ["python-requests", "python-urllib", "aiohttp", "httpx"]),
    ("Postman",        ["postmanruntime"]),
    ("Insomnia",       ["insomnia"]),
    ("Apifox",         ["apifox"]),
    ("iOS 快捷指令",    ["shortcuts/", "workflow/"]),
    # 小程序 UA 里同时带 micromessenger，必须先判小程序
    ("微信小程序",      ["miniprogram"]),
    ("微信",           ["micromessenger"]),
    ("钉钉",           ["dingtalk"]),
    # 下面三条必须排在 "Android 工具" 之前：安卓上的微信/钉钉/浏览器 UA
    # 都带 android 字样，否则会被统一误判成 "Android 工具"
    ("Edge",           ["edg/", "edga/"]),
    ("Chrome",         ["chrome/", "crios/"]),
    ("Firefox",        ["firefox/"]),
    ("Safari",         ["safari/"]),
    ("Node.js",        ["node-fetch", "axios", "undici"]),
    ("Go",             ["go-http-client"]),
    ("Android 工具",    ["okhttp", "android"]),
    ("Java",           ["java/", "okhttp"]),
    ("本程序看板",      ["localtoolapi"]),
]

_OS_RULES = [
    ("Windows", ["windows nt"]),
    ("Android", ["android"]),
    ("iPhone",  ["iphone", "ipad", "ios"]),
    ("macOS",   ["macintosh", "mac os x"]),
    ("Linux",   ["linux", "ubuntu", "x11"]),
]


def parse_ua(ua: str) -> tuple[str, str, str]:
    """
    返回 (客户端名, 操作系统, 设备类型)。
    """
    if not ua:
        return "未知", "未知", "未知"
    low = ua.lower()

    client = "未知"
    for name, keys in _UA_RULES:
        if any(k in low for k in keys):
            client = name
            break

    os_name = "未知"
    for name, keys in _OS_RULES:
        if any(k in low for k in keys):
            os_name = name
            break

    if any(k in low for k in ("iphone", "android", "mobile", "ipad")):
        dev = "手机/平板"
    elif any(k in low for k in ("windows", "macintosh", "linux", "x11")):
        dev = "电脑"
    else:
        dev = "程序"

    return client, os_name, dev


# ---------------------------------------------------------------- 二维码

def make_qr_png(url: str, path: str = "") -> str:
    """
    生成二维码 PNG，返回文件路径；失败返回空字符串。
    不依赖任何第三方库（app/qr.py 是纯标准库实现）。
    """
    try:
        import os
        from . import qr as qr_mod

        if not path:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            path = os.path.join(base, "data", "qr.png")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return qr_mod.make_qr_png(url, path, scale=7, border=3)
    except Exception:
        return ""


# 兼容旧名字
def make_qr_text(url: str) -> str:
    return make_qr_png(url)


def ping_host(ip: str, timeout_ms: int = 500) -> bool:
    """探测对方是否在线（用于界面上的“在线设备”列表）。"""
    if not ip:
        return False
    try:
        if hasattr(socket, "create_connection"):
            pass
        out = subprocess.run(
            ["ping", "-n", "1", "-w", str(timeout_ms), ip],
            capture_output=True, timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        txt = out.stdout.decode("gbk", errors="replace")
        return ("TTL=" in txt.upper()) or ("ttl=" in txt)
    except Exception:
        return False
