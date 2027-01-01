# -*- coding: utf-8 -*-
"""
engine.py —— 动作执行引擎

职责：
1. 校验调用者权限是否够调用该工具（角色等级 + 全局开关双重校验）。
2. 渲染模板（把 {{参数}} 替换成实际值），并做安全转义。
3. 执行 6 种动作，统一返回 (是否成功, 返回内容, 错误信息)。

安全声明：
- 一切执行都受 tools 表里的 slug 白名单约束，URL 里无法拼接任意命令。
- 命令使用参数列表(shlex/列表)方式传入，不经过 shell，避免注入。
- 命令/脚本执行前检查 min_role 与 allow_cmd / allow_script 总开关。
"""

from __future__ import annotations

import json
import os
import platform
import re
import shlex
import socket
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime

from .store import ACTION_MIN_ROLE, ROLE_LEVEL


# ---------------------------------------------------------------- 模板渲染

_PLACEHOLDER = re.compile(r"\{\{\s*([^\W\d]\w*)\s*\}\}")


class TemplateError(Exception):
    pass


def build_context(params: dict, extra: dict | None = None) -> dict:
    """构造模板上下文：内置变量 + 调用方参数。"""
    ctx = {
        "_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "_date": datetime.now().strftime("%Y-%m-%d"),
        "_host": socket.gethostname(),
        "_os": platform.platform(),
    }
    if extra:
        ctx.update(extra)
    ctx.update(params or {})
    return ctx


def render(template: str, ctx: dict) -> str:
    """
    替换 {{key}}。未提供的占位符保持原样，避免误伤 JSON 里的普通花括号。
    """
    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key in ctx:
            val = ctx[key]
            return str(val) if val is not None else ""
        return m.group(0)

    return _PLACEHOLDER.sub(_sub, template or "")


def render_json(template: str, ctx: dict) -> dict:
    """渲染后解析成 JSON；失败则抛 TemplateError 并带上原文方便排查。"""
    def _sub(m: re.Match) -> str:
        key = m.group(1)
        if key not in ctx:
            return m.group(0)
        val = ctx[key]
        if val is None:
            return ""
        if isinstance(val, str):
            # JSON 字符串内部必须转义引号、反斜杠和换行，否则含这些字符的参数会炸掉模板
            return json.dumps(val, ensure_ascii=False)[1:-1]
        return str(val)

    text = _PLACEHOLDER.sub(_sub, template or "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise TemplateError(f"JSON 模板渲染后不是合法 JSON：{e}\n渲染结果：{text[:300]}") from e


# ---------------------------------------------------------------- 权限

def check_permission(tool: dict, role: str, settings: dict) -> tuple[bool, str]:
    """
    返回 (是否允许, 拒绝原因)。
    双重校验：调用者角色 >= 工具要求的角色，且 >= 该动作的固有最低角色。
    """
    role = role if role in ROLE_LEVEL else "guest"
    caller_lv = ROLE_LEVEL[role]

    need_role = tool.get("min_role") or "guest"
    # 未识别的 min_role 按 admin 处理：配置写错时不能变成谁都能调
    need_lv = ROLE_LEVEL.get(need_role, ROLE_LEVEL["admin"])
    action = tool.get("action", "text")
    action_role = ACTION_MIN_ROLE.get(action, "admin")
    action_lv = ROLE_LEVEL.get(action_role, ROLE_LEVEL["admin"])

    required_lv = max(need_lv, action_lv)
    if caller_lv < required_lv:
        need_name = "admin" if required_lv >= 3 else ("user" if required_lv == 2 else "guest")
        return False, (
            f"权限不足：该工具需要 {need_name} 角色，当前密钥角色是 {role}。"
            f"（工具要求 {need_role}，动作“{action}”固有要求 {action_role}）"
        )

    # 全局开关
    if action == "cmd" and not settings.get("allow_cmd", False):
        return False, "管理员已关闭“执行命令”总开关，该工具无法运行。"
    if action == "script" and not settings.get("allow_script", True):
        return False, "管理员已关闭“运行脚本”总开关，该工具无法运行。"

    return True, ""


# ---------------------------------------------------------------- 动作执行

def to_args(raw: str) -> list[str]:
    """
    把命令行字符串拆成参数列表。
    Windows 上 posix=False 更符合直觉；解析失败就整串当第一参数。
    """
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        return shlex.split(raw, posix=(os.name != "nt"))
    except ValueError:
        return [raw]


def strip_quotes(parts: list[str]) -> list[str]:
    """
    去掉每个参数两端成对的引号。
    Windows 上 shlex(posix=False) 会把引号原样留在参数里，而 Popen 不经过
    shell 时引号会被当成文件名的一部分，导致 "C:\\Program Files\\x.exe" 找不到。
    """
    out = []
    for p in parts:
        if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"'):
            p = p[1:-1]
        out.append(p)
    return out


def split_program(target: str) -> tuple[str, list[str]]:
    """
    把「程序路径 + 参数」拆成 (程序, [参数...])。

    比单纯 shlex 多做两件事：
    1. 整串本身就是一个存在的文件时，原样当路径（用户没加引号但路径含空格）。
    2. 第一个 token 不存在而「前两个 token 拼起来」存在时，按后者拆
       （应对 `C:\\my tools\\a.exe` 这种忘了加引号的写法）。
    """
    raw = (target or "").strip()
    if not raw:
        return "", []

    if os.path.exists(raw):
        return raw, []

    parts = strip_quotes(to_args(raw))
    if not parts:
        return "", []
    if len(parts) == 1:
        return parts[0], []

    if not os.path.exists(parts[0]):
        merged = parts[0] + " " + parts[1]
        if os.path.exists(merged):
            return merged, parts[2:]

    return parts[0], parts[1:]


def _run_process(args: list[str], timeout: int) -> tuple[bool, str, str]:
    """执行子进程，返回 (成功, 标准输出, 错误)。不经过 shell。"""
    try:
        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
        )
        # 某些 Windows 程序用 GBK 输出，先 UTF-8 严格解码，失败再按 GBK
        out_b, err_b = proc.stdout or b"", proc.stderr or b""

        def _dec(b: bytes) -> str:
            if not b:
                return ""
            try:
                return b.decode("utf-8")
            except UnicodeDecodeError:
                return b.decode("gbk", errors="replace")

        out, err = _dec(out_b), _dec(err_b)
        if proc.returncode == 0:
            return True, out.strip(), ""
        return False, out.strip(), (err.strip() or f"退出码 {proc.returncode}")
    except FileNotFoundError:
        return False, "", f"找不到可执行文件：{args[0]}"
    except subprocess.TimeoutExpired:
        return False, "", f"执行超时（超过 {timeout} 秒），已终止。"
    except Exception as e:  # noqa: BLE001
        return False, "", f"执行失败：{e}"


def _run_process_cmd(cmdline: str, timeout: int) -> tuple[bool, str, str]:
    """执行一条完整的 cmd 命令行字符串（Windows CreateProcess 原样接收，不再自动加反斜杠）。"""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            "cmd /c \"" + cmdline + "\"",
            capture_output=True, timeout=timeout, creationflags=flags,
            stdin=subprocess.DEVNULL,
        )

        def _dec(b: bytes) -> str:
            if not b:
                return ""
            try:
                return b.decode("utf-8")
            except UnicodeDecodeError:
                return b.decode("gbk", errors="replace")

        out, err = _dec(proc.stdout or b""), _dec(proc.stderr or b"")
        if proc.returncode == 0:
            return True, out.strip(), ""
        return False, out.strip(), (err.strip() or f"退出码 {proc.returncode}")
    except subprocess.TimeoutExpired:
        return False, "", f"执行超时（超过 {timeout} 秒），已终止。"
    except Exception as e:  # noqa: BLE001
        return False, "", f"执行失败：{e}"


def execute(tool: dict, params: dict, settings: dict) -> tuple[bool, str, str]:
    """
    执行工具动作。
    返回 (是否成功, 返回内容文本, 错误信息)。
    """
    action = tool.get("action", "text")
    ctx = build_context(params)
    timeout = int(settings.get("exec_timeout", 30) or 30)
    if action == "text":
        return True, render(tool.get("body", ""), ctx), ""

    if action == "json":
        try:
            return True, json.dumps(
                render_json(tool.get("body", "{}"), ctx),
                ensure_ascii=False, indent=2), ""
        except TemplateError as e:
            return False, "", str(e)

    if action == "http":
        # 参数值做 URL 编码：普通值保留 : 和 /、编码 & = ? # 避免拆外层参数；
        # 若参数值本身是完整 URL（http/https 开头），则同时保留 ? & = 使其自带查询串完整可用
        def _encode_param(v):
            if v is None:
                return ""
            s = str(v)
            safe = ":/?&=" if s.lower().startswith(("http://", "https://")) else ":/"
            return urllib.parse.quote(s, safe=safe)

        url_ctx = {k: _encode_param(v) for k, v in ctx.items()}
        url = render(tool.get("body", ""), url_ctx).strip()
        if not url.lower().startswith(("http://", "https://")):
            return False, "", f"转发地址不合法：{url}"
        # 保留 URL 结构与已编码的 %XX，不被二次编码
        url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LocalToolAPI/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(200_000).decode("utf-8", errors="replace")
            return True, body, ""
        except Exception as e:  # noqa: BLE001
            return False, "", f"转发失败：{e}"

    if action == "open":
        target = render(tool.get("body", ""), ctx).strip()
        if not target:
            return False, "", "未配置要启动的程序"
        prog, extra = split_program(target)
        extra = [a for a in extra if a != ""]
        if not prog:
            return False, "", "未配置要启动的程序"
        try:
            flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
            subprocess.Popen(
                [prog] + extra,
                shell=False,
                creationflags=flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # 允许用户自定义"启动成功"时回给调用方的话；没填就用默认文案
            reply = render(tool.get("reply", "") or "", ctx).strip()
            return True, reply or f"已在服务器上启动：{prog}", ""
        except FileNotFoundError:
            return False, "", f"找不到程序：{prog}"
        except Exception as e:  # noqa: BLE001
            return False, "", f"启动失败：{e}"

    if action == "script":
        target = render(tool.get("body", ""), ctx).strip()
        if not target:
            return False, "", "未配置脚本路径"

        # 支持"路径 + 参数"，这样程序能收到调用方传来的值
        prog, extra = split_program(target)
        if not prog:
            return False, "", "未配置脚本路径"

        script_path = prog
        if not os.path.isabs(script_path):
            script_path = os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), script_path)
        if not os.path.exists(script_path):
            return False, "", f"脚本不存在：{script_path}"

        ext = os.path.splitext(script_path)[1].lower()
        if ext == ".py":
            args = [sys.executable, script_path] + extra
        elif ext == ".ps1":
            args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", script_path] + extra
        elif ext in (".bat", ".cmd"):
            # cmd /c 会剥掉最外层一对引号导致带空格的路径被截断；
            # 直接把整串命令（首尾各加一层保护引号）交给 CreateProcess，不经过参数列表二次转义。
            def _q(s: str) -> str:
                s = s.strip()
                return s if (len(s) >= 2 and s[0] == '"' and s[-1] == '"') else f'"{s}"'
            line = " ".join([_q(script_path)] + [_q(x) for x in extra])
            ok, out, err = _run_process_cmd(line, timeout)
            return ok, out or ("脚本执行完成（无输出）" if ok else ""), err
        else:
            args = [script_path] + extra

        ok, out, err = _run_process(args, timeout)
        return ok, out or ("脚本执行完成（无输出）" if ok else ""), err

    if action == "cmd":
        raw = render(tool.get("body", ""), ctx).strip()
        if not raw:
            return False, "", "未配置要执行的命令"
        # 与 open 动作保持一致：Windows 下 shlex(posix=False) 会把引号留在参数里，
        # 而这里不经过 shell，引号会被当成文件名/代码的一部分，必须剥掉。
        args = strip_quotes(to_args(raw))
        ok, out, err = _run_process(args, timeout)
        return ok, out or ("命令执行完成（无输出）" if ok else ""), err

    return False, "", f"未知的动作类型：{action}"


# ---------------------------------------------------------------- 参数校验

def validate_params(tool: dict, given: dict) -> tuple[dict, str]:
    """
    按工具定义校验并补全参数。
    返回 (最终参数字典, 错误信息)。错误信息为空表示通过。
    参数定义本身损坏（不是数组 / 数组里不是对象）时抛 ValueError。
    """
    defs = tool.get("params") or []
    if not isinstance(defs, (list, tuple)):
        raise ValueError(f"工具的参数定义损坏：params 应为数组，实际是 {type(defs).__name__}")
    result: dict[str, str] = {}

    for d in defs:
        if not isinstance(d, dict):
            raise ValueError(f"工具的参数定义损坏：{d!r} 不是参数对象")
        name = d.get("name", "").strip()
        if not name:
            continue
        val = given.get(name, "")
        if isinstance(val, (list, tuple)):
            val = val[0] if val else ""
        val = "" if val is None else str(val)

        if val == "":
            if d.get("required"):
                return {}, f"缺少必填参数：{name}" + (
                    f"（{d.get('desc')}）" if d.get("desc") else "")
            val = str(d.get("default", ""))

        # 类型检查
        ptype = d.get("type", "text")
        if ptype == "number" and val != "":
            try:
                float(val)
            except ValueError:
                return {}, f"参数 {name} 应该是数字，收到的是：{val}"
        if ptype == "select" and val != "":
            opts = d.get("options") or []
            if isinstance(opts, str):
                opts = [o.strip() for o in opts.split(",") if o.strip()]
            if opts and val not in opts:
                return {}, f"参数 {name} 只能是 {'/'.join(opts)} 之一，收到的是：{val}"
        if ptype == "bool" and val != "":
            val = "1" if val.lower() in ("1", "true", "yes", "on", "是") else "0"

        result[name] = val

    # 未在定义里的参数也保留，模板里能用到（方便临时调试）
    for k, v in given.items():
        if k not in result:
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            result[k] = "" if v is None else str(v)

    return result, ""
