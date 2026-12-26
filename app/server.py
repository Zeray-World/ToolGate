# -*- coding: utf-8 -*-
"""
server.py —— HTTP 服务（全部用 Python 标准库，零第三方依赖）

路由：
    GET  /                          服务信息页（无需鉴权）
    GET  /dashboard                浏览器看板（手机用，页面内输 Key）
    GET  /api/health               健康检查（无需鉴权）
    GET  /api/tools                列出可用工具（需鉴权，供看板渲染）
    GET|POST /api/tool/<slug>      调用工具（需鉴权，核心入口）
    *    /api/_reserved/public      【预留】公网服务入口 —— 未实现，直接 501

鉴权顺序：IP 黑白名单 -> 频率限制 -> API Key -> 角色权限 -> 参数校验 -> 执行
"""

from __future__ import annotations

import json
import mimetypes
import os
import socket
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import engine, netinfo
from .store import ACTION_LABEL, RESERVED_PUBLIC_NOTE, Store, now_str

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(BASE_DIR, "web")

# 请求体上限：超过直接 413，避免声明超大 Content-Length 的请求占住线程
MAX_BODY_BYTES = 8 * 1024 * 1024

# 设备名反查放到后台线程，避免拖慢响应
_name_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="devname")


# ---------------------------------------------------------------- 频率限制

class RateLimiter:
    """简单的滑动窗口：每个 IP 每分钟最多 N 次。"""

    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, ip: str, per_min: int) -> bool:
        if per_min <= 0:
            return True
        now = time.time()
        with self._lock:
            arr = self._hits.setdefault(ip, [])
            arr[:] = [t for t in arr if now - t < 60]
            if len(arr) >= per_min:
                return False
            arr.append(now)
            return True

    def clear(self, ip: str = "") -> None:
        with self._lock:
            if ip:
                self._hits.pop(ip, None)
            else:
                self._hits.clear()


_limiter = RateLimiter()


# ---------------------------------------------------------------- 工具函数

def ip_matches(ip: str, rules: str) -> bool:
    """
    rules 支持：完整 IP、前缀写法 192.168.1.*、单行/逗号/空格分隔。
    返回 True 表示命中。
    """
    if not rules or not rules.strip():
        return False
    for raw in rules.replace(",", "\n").replace(" ", "\n").splitlines():
        rule = raw.strip()
        if not rule:
            continue
        if rule == ip:
            return True
        if rule.endswith("*") and ip.startswith(rule[:-1]):
            return True
        if "/" in rule:
            try:
                import ipaddress
                if ipaddress.ip_address(ip) in ipaddress.ip_network(rule, strict=False):
                    return True
            except Exception:
                pass
    return False


def extract_key(handler: BaseHTTPRequestHandler, query: dict) -> str:
    """从 Header / Query / Authorization 中取 API Key。"""
    key = handler.headers.get("X-API-Key", "") or ""
    if not key:
        key = (query.get("key") or [""])[0]
    if not key:
        auth = handler.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            key = auth[7:].strip()
    return key.strip()


# ---------------------------------------------------------------- 请求处理

class Handler(BaseHTTPRequestHandler):
    server_version = "LocalToolAPI/1.0"
    protocol_version = "HTTP/1.1"

    # 由 ServerManager 注入
    store: Store = None      # type: ignore
    manager = None           # type: ignore

    # 每个请求开始时重置（见 _handle）
    _body_params: dict | None = None
    _body_error: tuple[int, str] | None = None

    # ------------------------------------------------ 基础响应

    def log_message(self, fmt, *args):  # 关掉默认的 stderr 噪音
        pass

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-API-Key, Authorization")

    def send_json(self, code: int, payload, extra_headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def send_text(self, code: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def send_file(self, path: str) -> None:
        if not os.path.isfile(path):
            self.send_text(404, "文件不存在")
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            self.wfile.write(body)
        except Exception:
            pass

    # ------------------------------------------------ 请求入口

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_HEAD(self):  # noqa: N802
        # HEAD 与 GET 同样的头部，但不发 body（监控/探活工具常用）
        # 注意：HEAD 绝不能真的执行工具，否则探活/爬虫的自动重试
        # 会把「开程序、跑脚本、执行命令」这类动作重复触发一遍。
        self._head_only = True
        self._handle("GET")

    def do_GET(self):  # noqa: N802
        self._handle("GET")

    def do_POST(self):  # noqa: N802
        self._handle("POST")

    def do_PUT(self):  # noqa: N802
        self._handle("PUT")

    def do_DELETE(self):  # noqa: N802
        self._handle("DELETE")

    # ------------------------------------------------ 核心分发

    def _read_body_params(self) -> dict:
        """取当前请求的 body 参数（同一请求内多次调用复用，不会重复读流）。"""
        if self._body_params is None:
            self._body_params = self._load_body_params()
        return self._body_params

    def _load_body_params(self) -> dict:
        self._body_error = None
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            # 长度都解析不出来，后面还有多少字节无法定位，只能拒绝并断开
            self._body_error = (400, "Content-Length 不是合法数字。")
            self.close_connection = True
            return {}
        if length < 0:
            self._body_error = (400, "Content-Length 不能为负数。")
            self.close_connection = True
            return {}
        if length == 0:
            return {}
        if length > MAX_BODY_BYTES:
            self._body_error = (
                413, f"请求体过大：{length} 字节，上限 {MAX_BODY_BYTES} 字节。")
            self.close_connection = True
            return {}
        try:
            raw = self.rfile.read(length)
        except Exception:
            self.close_connection = True
            return {}
        if len(raw) < length:
            # 客户端提前断开，body 不完整
            self.close_connection = True
            return {}
        ctype = (self.headers.get("Content-Type") or "").lower()
        text = raw.decode("utf-8", errors="replace")
        if "application/json" in ctype:
            try:
                data = json.loads(text)
            except Exception as e:
                # 声明是 JSON 却解析不了：不能静默当成空参数，否则调用方
                # 会收到 200 和一份没渲染的模板，误以为成功。
                self._body_error = (400, f"请求体不是合法 JSON：{e}")
                self.close_connection = True
                return {}
            if not isinstance(data, dict):
                self._body_error = (400, "请求体 JSON 顶层必须是对象（{...}）。")
                self.close_connection = True
                return {}
            return data
        return {k: v for k, v in parse_qs(text, keep_blank_values=True).items()}

    def _handle(self, method: str) -> None:
        t0 = time.time()
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query, keep_blank_values=True)

        # 每个请求重置一次：Handler 实例会在 keep-alive 连接上复用
        self._body_params = None
        self._body_error = None
        # 用真实请求方法判断：do_HEAD 内部是以 GET 语义分发的，
        # 不能用 method 参数判断，否则刚设置的标记会被立刻清掉。
        self._head_only = (self.command or "").upper() == "HEAD"

        # 先把请求体读干净：HTTP/1.1 keep-alive 下漏读会把 body 当成下一个请求
        self._read_body_params()
        if self._body_error:
            code, msg = self._body_error
            self.send_json(code, {"ok": False, "error": "bad_request", "message": msg})
            return

        ip = self.client_address[0]
        st = self.store
        settings = st.all_settings()

        # ---------- 无需鉴权的静态入口 ----------

        if path in ("/", "/index.html"):
            self._serve_home()
            return

        if path in ("/dashboard", "/dashboard/", "/panel"):
            self.send_file(os.path.join(WEB_DIR, "dashboard.html"))
            return

        if path == "/api/health":
            self.send_json(200, {
                "ok": True, "service": "API接口封装", "time": now_str(),
                "version": "1.0",
            })
            return

        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        # ---------- 预留：公网服务（不实现） ----------
        if path.startswith("/api/_reserved/public"):
            self._log_simple(ip, method, path, "预留-公网", 501, False,
                             "预留接口未实现", t0)
            self.send_json(501, {
                "ok": False,
                "error": "reserved_not_implemented",
                "message": "该接口为公网访问能力预留，本项目暂未实现。",
                "detail": RESERVED_PUBLIC_NOTE,
            })
            return

        # ---------- 以下均需鉴权 ----------

        # 1) IP 黑白名单
        if ip_matches(ip, settings.get("ip_blacklist", "")):
            self._deny(ip, method, path, 403, "该 IP 在黑名单中", t0)
            return
        whitelist = settings.get("ip_whitelist", "")
        if whitelist.strip() and not ip_matches(ip, whitelist) and not ip.startswith("127."):
            self._deny(ip, method, path, 403, "该 IP 不在白名单中", t0)
            return

        # 2) 频率限制
        if not _limiter.allow(ip, int(settings.get("rate_limit_per_min", 120) or 0)):
            self._deny(ip, method, path, 429,
                       f"请求过于频繁（每分钟上限 {settings.get('rate_limit_per_min')} 次）", t0)
            return

        # 3) API Key
        role = "admin"          # 关闭鉴权时默认最高权限（仅本机使用场景）
        key_name = ""
        if settings.get("require_key", True):
            key = extract_key(self, query)
            if not key:
                self._deny(ip, method, path, 401,
                           "缺少 API Key。请通过 Header『X-API-Key』或参数『?key=』提供。", t0)
                return
            rec = st.get_key(key)
            if not rec:
                self._deny(ip, method, path, 401, "API Key 无效或已被禁用。", t0)
                return
            role = rec.get("role", "guest")
            key_name = rec.get("name", "")
            st.touch_key(rec["id"])

        # 4) 列工具（供看板用）
        if path in ("/api/tools", "/api/tools/"):
            tools = []
            for t in st.list_tools(only_enabled=True):
                ok, _ = engine.check_permission(t, role, settings)
                tools.append({
                    "slug": t["slug"], "name": t["name"],
                    "method": t["method"], "action": t["action"],
                    "action_label": ACTION_LABEL.get(t["action"], t["action"]),
                    "group": t["group_name"], "desc": t["description"],
                    "description": t["description"],
                    "min_role": t["min_role"],
                    "allowed": ok,
                    "params": t["params"],
                })
            self.send_json(200, {"ok": True, "role": role, "key_name": key_name,
                                 "tools": tools})
            self._write_log(ip, method, path, "(列出工具)", "", 200, True,
                            f"{len(tools)} 个工具", "", t0, key_name)
            return

        # 5) 调用工具
        if path.startswith("/api/tool/"):
            slug = path[len("/api/tool/"):].strip("/")
            self._call_tool(ip, method, path, slug, query, role, key_name, t0, settings)
            return

        self.send_text(404, "未知路径。可用：/api/health、/api/tools、/api/tool/<名称>、/dashboard")

    # ------------------------------------------------ 调用工具

    def _call_tool(self, ip, method, path, slug, query, role, key_name, t0, settings):
        st = self.store
        tool = st.get_tool(slug)
        if not tool:
            self._deny(ip, method, path, 404, f"工具不存在：{slug}", t0, slug, key_name)
            return
        if not tool.get("enabled"):
            self._deny(ip, method, path, 403, f"工具已停用：{tool['name']}", t0, slug,
                       key_name)
            return

        # 权限
        ok, reason = engine.check_permission(tool, role, settings)
        if not ok:
            self.send_json(403, {"ok": False, "error": "forbidden", "message": reason})
            self._write_log(ip, method, path, slug, "", 403, False, "", reason, t0, key_name)
            return

        # 方法
        want = (tool.get("method") or "GET").upper()
        if method != want and not (want == "GET" and method == "POST"):
            msg = f"该工具要求 {want} 请求，当前是 {method}。"
            self.send_json(405, {"ok": False, "error": "method_not_allowed", "message": msg})
            self._write_log(ip, method, path, slug, "", 405, False, "", msg, t0, key_name)
            return

        # 参数合并：query 优先，body 补充
        flat_query = {k: (v[0] if isinstance(v, list) and v else v) for k, v in query.items()}
        flat_query.pop("key", None)
        body_params = self._read_body_params()
        merged = {**body_params, **flat_query}

        # HEAD 只做「鉴权 + 权限 + 方法」校验，不执行动作：
        # 监控/探活工具会自动重试 HEAD，执行一次就等于真的跑了一遍工具。
        if getattr(self, "_head_only", False):
            self.send_json(200, {
                "ok": True, "tool": tool["name"], "slug": slug,
                "head_only": True,
                "message": "HEAD 请求只返回头部，未实际执行工具。",
                "time": now_str(),
            })
            self._write_log(ip, method, path, slug, "", 200, True, "",
                            "HEAD 探活：未执行", t0, key_name)
            return

        try:
            final_params, err = engine.validate_params(tool, merged)
        except ValueError as e:
            msg = f"工具的参数定义损坏，无法调用：{e}"
            self.send_json(500, {"ok": False, "error": "bad_tool_config",
                                 "message": msg})
            self._write_log(ip, method, path, slug, "", 500, False, "", msg,
                            t0, key_name)
            return
        shown_params = json.dumps(
            {k: v for k, v in final_params.items() if not k.startswith("_")},
            ensure_ascii=False)
        if err:
            self.send_json(400, {"ok": False, "error": "bad_params", "message": err})
            self._write_log(ip, method, path, slug, shown_params, 400, False, "", err, t0, key_name)
            return

        # 执行
        try:
            success, out, error = engine.execute(tool, final_params, settings)
        except Exception as e:  # noqa: BLE001
            success, out, error = False, "", f"执行异常：{e}\n{traceback.format_exc()[:500]}"

        code = 200 if success else 500
        self.send_json(code, {
            "ok": success,
            "tool": tool["name"],
            "slug": slug,
            "time": now_str(),
            "params": {k: v for k, v in final_params.items() if not k.startswith("_")},
            "result": out if success else None,
            "error": error or None,
        })
        self._write_log(ip, method, path, slug, shown_params, code, success,
                        out, error, t0, key_name)

    # ------------------------------------------------ 首页

    def _serve_home(self) -> None:
        settings = self.store.all_settings()
        ip = netinfo.primary_ip()
        port = settings.get("port", 8000)
        lan = f"http://{ip}:{port}"
        tools = self.store.list_tools(only_enabled=True)
        rows = "".join(
            f"<tr><td><code>/api/tool/{html_escape(str(t['slug']))}</code></td>"
            f"<td>{html_escape(str(t['name']))}</td>"
            f"<td>{html_escape(str(t['method']))}</td>"
            f"<td>{html_escape(str(t['min_role']))}</td>"
            f"<td>{html_escape(str(t['description'] or '—'))}</td></tr>"
            for t in tools
        ) or "<tr><td colspan=5>还没有工具，请在桌面程序里添加</td></tr>"

        html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>API接口封装</title>
<style>
 body{{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#0f1419;color:#e6edf3;
      margin:0;padding:32px;line-height:1.7}}
 .card{{max-width:900px;margin:0 auto;background:#161b22;border:1px solid #30363d;
        border-radius:14px;padding:28px}}
 h1{{margin:0 0 6px;font-size:24px}}
 .sub{{color:#8b949e;margin-bottom:22px}}
 code{{background:#1f242c;padding:2px 7px;border-radius:5px;color:#79c0ff;
       font-family:Consolas,monospace;font-size:13px}}
 table{{width:100%;border-collapse:collapse;margin-top:14px;font-size:13px}}
 th,td{{text-align:left;padding:9px 10px;border-bottom:1px solid #21262d}}
 th{{color:#8b949e;font-weight:600;font-size:12px}}
 .big{{font-size:18px;font-weight:600;color:#58a6ff}}
 a{{color:#58a6ff}}
</style></head><body><div class="card">
<h1>API接口封装</h1>
<div class="sub">服务正在运行 · {now_str()}</div>
<p>本机访问：<span class="big">{lan}</span></p>
<p>手机/其他电脑：浏览器打开 <a href="/dashboard">{lan}/dashboard</a>，输入 API Key 即可点按钮调用。</p>
<p>调用格式：<code>{lan}/api/tool/工具名?key=你的KEY&amp;参数=值</code></p>
<h3 style="margin-top:26px">当前可用工具</h3>
<table><tr><th>地址</th><th>名称</th><th>方法</th><th>最低权限</th><th>说明</th></tr>
{rows}</table>
<p style="margin-top:22px;color:#8b949e;font-size:12px">
 提示：接口说明见 <a href="/api/tools?key=你的KEY">/api/tools</a>；
 公网服务为预留接口，当前不提供。</p>
</div></body></html>"""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "_head_only", False):
            return
        try:
            self.wfile.write(body)
        except Exception:
            pass

    # ------------------------------------------------ 日志写入

    def _deny(self, ip, method, path, code, msg, t0, tool="", key_name=""):
        self.send_json(code, {"ok": False, "error": "denied", "message": msg})
        self._write_log(ip, method, path, tool, "", code, False, "", msg, t0, key_name)

    def _log_simple(self, ip, method, path, tool, code, ok, detail, t0):
        self._write_log(ip, method, path, tool, "", code, ok, detail, "", t0, "")

    def _write_log(self, ip, method, path, tool, params, code, ok, result, error,
                   t0, key_name) -> None:
        try:
            st = self.store
            settings = st.all_settings()
            if not settings.get("log_enabled", True):
                return
            ua = self.headers.get("User-Agent", "") if self.headers else ""
            client, os_name, dev_kind = netinfo.parse_ua(ua)
            ms = int((time.time() - t0) * 1000)
            log_id = st.add_log(
                ts=now_str(), ip=ip, device="", client=f"{client} / {os_name}",
                method=method, path=path, tool=tool, params=params,
                status=code, ok=ok, result=result or "", error=error or "",
                ms=ms, key_name=key_name,
            )
            # 设备名反查较慢，放后台，查到后回填这条日志
            if ip and not ip.startswith("127.") and log_id:
                cached = self.__class__._dev_cache.get(ip)
                if cached:
                    st.update_log_device(log_id, cached)
                else:
                    _name_executor.submit(self._resolve_device_bg, log_id, ip)
        except Exception:
            pass

    _dev_cache: dict[str, str] = {}

    def _resolve_device_bg(self, log_id: int, ip: str) -> None:
        """后台线程：反查设备名并回填日志。"""
        try:
            name = netinfo.resolve_device(ip)
            if name:
                self.__class__._dev_cache[ip] = name
                self.store.update_log_device(log_id, name)
        except Exception:
            pass


# ---------------------------------------------------------------- 服务管理

class _StrictHTTPServer(ThreadingHTTPServer):
    """
    关闭 SO_REUSEADDR（仅 Windows）。
    默认的 ThreadingHTTPServer 在 Windows 上会设 allow_reuse_address=1，
    结果是端口已被别的程序占着也能 bind 成功，界面提示"启动成功"，
    但请求全被那个程序接走。
    Linux/macOS 下 SO_REUSEADDR 不会导致端口被抢占，保持默认值（否则
    停止后立即重启会撞上 TIME_WAIT）。
    """
    allow_reuse_address = (os.name != "nt")
    daemon_threads = True

    def handle_error(self, request, client_address):
        """
        客户端中途断开（手机切后台、探测脚本连上就关、网络抖动）时，
        socketserver 默认会把整段 traceback 打到 stderr，界面上看着像崩了。
        这类连接错误不影响服务，静默跳过即可；其他异常照常打印。
        """
        import sys as _sys
        exc = _sys.exc_info()[1]
        if isinstance(exc, (ConnectionAbortedError, ConnectionResetError,
                            ConnectionRefusedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class ServerManager:
    """负责服务的启动 / 停止 / 重启，供 GUI 调用。"""

    def __init__(self, store: Store):
        self.store = store
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last_error = ""

    @property
    def running(self) -> bool:
        return self._httpd is not None

    @property
    def port(self) -> int:
        return self._httpd.server_address[1] if self._httpd else 0

    def start(self, port: int | None = None, bind_lan: bool | None = None) -> tuple[bool, str]:
        with self._lock:
            if self._httpd is not None:
                return True, "服务已在运行"

            settings = self.store.all_settings()
            port = int(port if port is not None else settings.get("port", 8000))
            if bind_lan is None:
                bind_lan = bool(settings.get("bind_lan", True))
            host = "0.0.0.0" if bind_lan else "127.0.0.1"

            Handler.store = self.store
            Handler.manager = self

            try:
                httpd = _StrictHTTPServer((host, port), Handler)
            except OSError as e:
                self.last_error = (
                    f"端口 {port} 无法绑定：{e}。"
                    "可能被其他程序占用，或需要管理员权限。请换一个端口。"
                )
                return False, self.last_error

            httpd.daemon_threads = True
            self._httpd = httpd
            self._thread = threading.Thread(
                target=httpd.serve_forever, kwargs={"poll_interval": 0.3},
                daemon=True, name="http-server")
            self._thread.start()
            _limiter.clear()
            self.last_error = ""
            return True, f"服务已启动，监听 {host}:{port}"

    def stop(self) -> tuple[bool, str]:
        with self._lock:
            if self._httpd is None:
                return True, "服务未运行"
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception as e:  # noqa: BLE001
                return False, f"停止时出错：{e}"
            finally:
                self._httpd = None
                self._thread = None
                _limiter.clear()
            return True, "服务已停止"

    def restart(self, port: int | None = None, bind_lan: bool | None = None) -> tuple[bool, str]:
        self.stop()
        time.sleep(0.25)
        return self.start(port, bind_lan)
