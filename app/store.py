# -*- coding: utf-8 -*-
"""
store.py —— 数据层（SQLite）

负责：工具(tools)、密钥(keys)、调用日志(logs)、全局设置(settings)

设计要点：
1. 只用标准库 sqlite3，零第三方依赖。
2. 使用 WAL 模式，允许 GUI 线程与服务线程同时读写。
3. 每个连接单独创建，用 check_same_thread=False + 互斥锁保证安全。
4. 所有时间统一存 ISO 字符串（本地时区），方便排序与筛选。
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from typing import Any


# ---------------------------------------------------------------- 常量

# 角色权限等级：数值越大权限越高
ROLE_LEVEL = {"guest": 1, "user": 2, "admin": 3}
ROLE_LABEL = {"guest": "访客（只读）", "user": "普通（可执行）", "admin": "管理员（全权限）"}

# 动作类型：每种动作要求的最低权限
ACTION_MIN_ROLE = {
    "text":  "guest",   # 返回固定文本
    "json":  "guest",   # 返回 JSON
    "http":  "user",    # HTTP 转发
    "open":  "user",    # 启动程序
    "script": "user",   # 运行脚本
    "cmd":   "admin",   # 执行命令
}

ACTION_LABEL = {
    "text":  "返回固定文本",
    "json":  "返回 JSON",
    "http":  "HTTP 转发",
    "open":  "启动程序",
    "script": "运行脚本",
    "cmd":   "执行命令",
}

DEFAULT_SETTINGS = {
    # 服务
    "port": 8000,
    "bind_lan": True,            # True=0.0.0.0 允许局域网；False=127.0.0.1 仅本机
    "auto_start": False,         # 程序启动时自动开启 HTTP 服务
    # 安全
    "require_key": True,         # 是否必须携带 API Key
    "allow_cmd": False,          # 危险动作总开关（执行命令）
    "allow_script": True,        # 运行脚本总开关
    "exec_timeout": 30,          # 命令/脚本执行超时（秒）
    "rate_limit_per_min": 120,   # 每 IP 每分钟最多请求数，0=不限
    "ip_whitelist": "",          # 逗号或换行分隔，空=不限
    "ip_blacklist": "",
    # 日志
    "log_enabled": True,
    "log_keep_days": 30,
    # 外观
    "theme": "dark",
    # 预留：公网服务（本项目不实现）
    "public_enabled": False,
}

# 预留功能说明（会在文档与界面里展示）
RESERVED_PUBLIC_NOTE = (
    "【预留接口 · 未实现】公网访问能力。\n"
    "本项目当前只支持本机与局域网访问。公网暴露需要反向代理、TLS、\n"
    "更强的鉴权与风控，风险较高，暂不实现。\n"
    "如需启用，请在 server.py 中实现 /api/_reserved/public 分支，\n"
    "并补齐 HTTPS、IP 频控、Key 轮换等配套能力。"
)


def now_str() -> str:
    """当前本地时间字符串，精确到秒。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 主体

class Store:
    """所有数据库操作的唯一入口。线程安全。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._init_schema()

    # -------------------------------------------------- 底层

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @contextlib.contextmanager
    def _session(self):
        """普通调用开独立连接并自动提交；事务导入期间复用当前线程的同一连接。"""
        tx_conn = getattr(self._local, "conn", None)
        if tx_conn is not None:
            yield tx_conn
            return
        with self._lock, self._conn() as conn:
            yield conn

    def _init_schema(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tools (
                    id           TEXT PRIMARY KEY,
                    name         TEXT NOT NULL,
                    slug         TEXT NOT NULL UNIQUE,
                    method       TEXT NOT NULL DEFAULT 'GET',
                    action       TEXT NOT NULL DEFAULT 'text',
                    body         TEXT NOT NULL DEFAULT '',
                    reply        TEXT NOT NULL DEFAULT '',
                    params       TEXT NOT NULL DEFAULT '[]',
                    min_role     TEXT NOT NULL DEFAULT 'guest',
                    enabled      INTEGER NOT NULL DEFAULT 1,
                    description  TEXT NOT NULL DEFAULT '',
                    group_name   TEXT NOT NULL DEFAULT '默认',
                    created_at   TEXT NOT NULL,
                    updated_at   TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS keys (
                    id           TEXT PRIMARY KEY,
                    name         TEXT NOT NULL,
                    value        TEXT NOT NULL UNIQUE,
                    role         TEXT NOT NULL DEFAULT 'guest',
                    enabled      INTEGER NOT NULL DEFAULT 1,
                    created_at   TEXT NOT NULL,
                    last_used_at TEXT
                );

                CREATE TABLE IF NOT EXISTS logs (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts           TEXT NOT NULL,
                    ip           TEXT NOT NULL DEFAULT '',
                    device       TEXT NOT NULL DEFAULT '',
                    client       TEXT NOT NULL DEFAULT '',
                    method       TEXT NOT NULL DEFAULT '',
                    path         TEXT NOT NULL DEFAULT '',
                    tool         TEXT NOT NULL DEFAULT '',
                    params       TEXT NOT NULL DEFAULT '',
                    status       INTEGER NOT NULL DEFAULT 0,
                    ok           INTEGER NOT NULL DEFAULT 0,
                    result       TEXT NOT NULL DEFAULT '',
                    error        TEXT NOT NULL DEFAULT '',
                    ms           INTEGER NOT NULL DEFAULT 0,
                    key_name     TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_logs_ts ON logs(ts);
                CREATE INDEX IF NOT EXISTS idx_logs_tool ON logs(tool);

                CREATE TABLE IF NOT EXISTS settings (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                """
            )
            self._migrate(conn)

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """
        老版本数据库缺列时补上。

        CREATE TABLE IF NOT EXISTS 只在表不存在时生效，已经建好的库不会
        自动加列，所以每次启动都要检查一遍。
        """
        try:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(tools)")}
        except Exception:
            return
        if "reply" not in cols:
            try:
                conn.execute(
                    "ALTER TABLE tools ADD COLUMN reply TEXT NOT NULL DEFAULT ''")
            except Exception:
                pass

    # -------------------------------------------------- 设置

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        try:
            return json.loads(row["v"])
        except Exception:
            return row["v"]

    def set_setting(self, key: str, value: Any) -> None:
        with self._session() as conn:
            conn.execute(
                "INSERT INTO settings(k,v) VALUES(?,?) "
                "ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def all_settings(self) -> dict:
        data = dict(DEFAULT_SETTINGS)
        with self._lock, self._conn() as conn:
            for row in conn.execute("SELECT k,v FROM settings"):
                try:
                    data[row["k"]] = json.loads(row["v"])
                except Exception:
                    data[row["k"]] = row["v"]
        return data

    # -------------------------------------------------- 工具

    def list_tools(self, only_enabled: bool = False) -> list[dict]:
        sql = "SELECT * FROM tools"
        if only_enabled:
            sql += " WHERE enabled=1"
        sql += " ORDER BY group_name, name"
        with self._session() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._tool_row(r) for r in rows]

    def get_tool(self, slug: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM tools WHERE slug=?", (slug,)).fetchone()
        return self._tool_row(row) if row else None

    def get_tool_by_id(self, tid: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM tools WHERE id=?", (tid,)).fetchone()
        return self._tool_row(row) if row else None

    @staticmethod
    def _tool_row(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["enabled"] = bool(d["enabled"])
        try:
            d["params"] = json.loads(d["params"])
        except Exception:
            d["params"] = []
        if not isinstance(d["params"], list):
            d["params"] = []
        return d

    def save_tool(self, tool: dict) -> str:
        """新增或更新工具。返回工具 id。"""
        tid = tool.get("id") or uuid.uuid4().hex[:12]
        ts = now_str()
        params = json.dumps(tool.get("params") or [], ensure_ascii=False)
        with self._session() as conn:
            exists = conn.execute("SELECT 1 FROM tools WHERE id=?", (tid,)).fetchone()
            if exists:
                conn.execute(
                    """UPDATE tools SET name=?, slug=?, method=?, action=?, body=?,
                       reply=?, params=?, min_role=?, enabled=?, description=?,
                       group_name=?, updated_at=? WHERE id=?""",
                    (
                        tool["name"], tool["slug"], tool.get("method", "GET"),
                        tool.get("action", "text"), tool.get("body", ""),
                        tool.get("reply", ""),
                        params, tool.get("min_role", "guest"),
                        1 if tool.get("enabled", True) else 0,
                        tool.get("description", ""), tool.get("group_name", "默认"),
                        ts, tid,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO tools(id,name,slug,method,action,body,reply,params,
                       min_role,enabled,description,group_name,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        tid, tool["name"], tool["slug"], tool.get("method", "GET"),
                        tool.get("action", "text"), tool.get("body", ""),
                        tool.get("reply", ""),
                        params, tool.get("min_role", "guest"),
                        1 if tool.get("enabled", True) else 0,
                        tool.get("description", ""), tool.get("group_name", "默认"),
                        ts, ts,
                    ),
                )
        return tid

    def delete_tool(self, tid: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM tools WHERE id=?", (tid,))

    def toggle_tool(self, tid: str, enabled: bool) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE tools SET enabled=?, updated_at=? WHERE id=?",
                (1 if enabled else 0, now_str(), tid),
            )

    # -------------------------------------------------- 密钥

    @staticmethod
    def new_key_value() -> str:
        return "tk_" + uuid.uuid4().hex + uuid.uuid4().hex[:8]

    def list_keys(self) -> list[dict]:
        with self._session() as conn:
            rows = conn.execute("SELECT * FROM keys ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enabled"] = bool(d["enabled"])
            out.append(d)
        return out

    def get_key(self, value: str) -> dict | None:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM keys WHERE value=? AND enabled=1", (value,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["enabled"] = True
        return d

    def save_key(self, key: dict) -> str:
        kid = key.get("id") or uuid.uuid4().hex[:12]
        with self._session() as conn:
            exists = conn.execute("SELECT 1 FROM keys WHERE id=?", (kid,)).fetchone()
            if exists:
                conn.execute(
                    "UPDATE keys SET name=?, role=?, enabled=? WHERE id=?",
                    (key["name"], key.get("role", "guest"),
                     1 if key.get("enabled", True) else 0, kid),
                )
                # 传了新的 value 才覆盖（GUI『重新生成 Key』依赖这一条）
                if key.get("value"):
                    conn.execute("UPDATE keys SET value=? WHERE id=?",
                                 (key["value"], kid))
            else:
                conn.execute(
                    "INSERT INTO keys(id,name,value,role,enabled,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (kid, key["name"], key.get("value") or self.new_key_value(),
                     key.get("role", "guest"),
                     1 if key.get("enabled", True) else 0, now_str()),
                )
        return kid

    def delete_key(self, kid: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM keys WHERE id=?", (kid,))

    def touch_key(self, kid: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("UPDATE keys SET last_used_at=? WHERE id=?", (now_str(), kid))

    # -------------------------------------------------- 日志

    def add_log(self, **kw) -> int:
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                """INSERT INTO logs(ts,ip,device,client,method,path,tool,params,
                   status,ok,result,error,ms,key_name)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    kw.get("ts") or now_str(),
                    kw.get("ip", ""), kw.get("device", ""), kw.get("client", ""),
                    kw.get("method", ""), kw.get("path", ""), kw.get("tool", ""),
                    kw.get("params", ""), kw.get("status", 0),
                    1 if kw.get("ok") else 0,
                    (kw.get("result") or "")[:2000],
                    kw.get("error", ""), kw.get("ms", 0),
                    kw.get("key_name", ""),
                ),
            )
            return cur.lastrowid or 0

    def update_log_device(self, log_id: int, device: str) -> None:
        """后台反查到设备名后回填日志。"""
        if not log_id or not device:
            return
        with self._lock, self._conn() as conn:
            conn.execute("UPDATE logs SET device=? WHERE id=?", (device, log_id))

    def query_logs(
        self,
        limit: int = 200,
        offset: int = 0,
        tool: str = "",
        ip: str = "",
        ok_only: bool | None = None,
        keyword: str = "",
        since: str = "",
    ) -> list[dict]:
        sql = "SELECT * FROM logs WHERE 1=1"
        args: list[Any] = []
        if tool:
            sql += " AND tool=?"
            args.append(tool)
        if ip:
            sql += " AND ip LIKE ?"
            args.append(f"%{ip}%")
        if ok_only is True:
            sql += " AND ok=1"
        elif ok_only is False:
            sql += " AND ok=0"
        if keyword:
            sql += " AND (tool LIKE ? OR params LIKE ? OR result LIKE ? OR ip LIKE ?)"
            args.extend([f"%{keyword}%"] * 4)
        if since:
            sql += " AND ts>=?"
            args.append(since)
        sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
        args.extend([limit, offset])
        with self._lock, self._conn() as conn:
            rows = conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["ok"] = bool(d["ok"])
            out.append(d)
        return out

    def get_log(self, log_id: int) -> dict | None:
        """按 id 取一条日志（页面不要直接碰 _lock/_conn 私有接口）。"""
        if not log_id:
            return None
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT * FROM logs WHERE id=?", (log_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["ok"] = bool(d["ok"])
        return d

    def count_logs(self) -> int:
        with self._lock, self._conn() as conn:
            return conn.execute("SELECT COUNT(*) c FROM logs").fetchone()["c"]

    def clear_logs(self) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM logs")

    def purge_old_logs(self, keep_days: int) -> int:
        if keep_days <= 0:
            return 0
        cutoff = (datetime.now() - timedelta(days=keep_days)).strftime("%Y-%m-%d %H:%M:%S")
        with self._lock, self._conn() as conn:
            cur = conn.execute("DELETE FROM logs WHERE ts<?", (cutoff,))
            return cur.rowcount or 0

    # -------------------------------------------------- 统计

    def stats(self) -> dict:
        today = datetime.now().strftime("%Y-%m-%d") + " 00:00:00"
        with self._lock, self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) c FROM logs").fetchone()["c"]
            today_cnt = conn.execute(
                "SELECT COUNT(*) c FROM logs WHERE ts>=?", (today,)
            ).fetchone()["c"]
            today_ok = conn.execute(
                "SELECT COUNT(*) c FROM logs WHERE ts>=? AND ok=1", (today,)
            ).fetchone()["c"]
            tools = conn.execute(
                "SELECT tool, COUNT(*) c FROM logs WHERE ts>=? AND tool<>'' "
                "GROUP BY tool ORDER BY c DESC LIMIT 10", (today,)
            ).fetchall()
            ips = conn.execute(
                "SELECT ip, COUNT(*) c FROM logs WHERE ts>=? AND ip<>'' "
                "GROUP BY ip ORDER BY c DESC LIMIT 10", (today,)
            ).fetchall()
            clients = conn.execute(
                "SELECT client, COUNT(*) c FROM logs WHERE ts>=? "
                "GROUP BY client ORDER BY c DESC LIMIT 8", (today,)
            ).fetchall()
            # 最近 7 天趋势
            trend = []
            for i in range(6, -1, -1):
                day = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
                c = conn.execute(
                    "SELECT COUNT(*) c FROM logs WHERE ts>=? AND ts<?",
                    (day + " 00:00:00", (datetime.strptime(day, "%Y-%m-%d")
                                         + timedelta(days=1)).strftime("%Y-%m-%d")
                     + " 00:00:00"),
                ).fetchone()["c"]
                trend.append((day[5:], c))
        return {
            "total": total,
            "today": today_cnt,
            "today_ok": today_ok,
            "today_fail": today_cnt - today_ok,
            "top_tools": [(r["tool"], r["c"]) for r in tools],
            "top_ips": [(r["ip"], r["c"]) for r in ips],
            "clients": [(r["client"] or "未知", r["c"]) for r in clients],
            "trend": trend,
        }

    # -------------------------------------------------- 导入导出

    def export_config(self) -> dict:
        return {
            "version": 1,
            "exported_at": now_str(),
            "tools": self.list_tools(),
            "keys": [{k: v for k, v in d.items() if k != "last_used_at"}
                     for d in self.list_keys()],
            "settings": {k: v for k, v in self.all_settings().items()
                         if k not in ("port",)},
        }

    def import_config(self, data: dict, replace: bool = False) -> tuple[int, int]:
        """导入配置。返回 (工具数, 密钥数)。"""
        if not isinstance(data, dict):
            raise ValueError("配置文件格式不对：顶层应该是一个 JSON 对象。")
        for field in ("tools", "keys"):
            if field in data and not isinstance(data[field], list):
                raise ValueError(f"配置文件格式不对：{field} 应该是数组。")
        # 先校验/准备导入项（含 settings 类型与 .items() 可调用性），全部通过后才动数据库
        tools_in = data.get("tools", []) or []
        keys_in = data.get("keys", []) or []
        for t in tools_in:
            if not isinstance(t, dict) or not t.get("name") or not t.get("slug"):
                raise ValueError("配置文件里有缺少 name 或 slug 的工具。")
        for k in keys_in:
            if not isinstance(k, dict) or not k.get("name"):
                raise ValueError("配置文件里有缺少 name 的密钥。")
        settings_items = list((data.get("settings") or {}).items())

        # 单连接单事务执行：删除、写入、设置任何一步失败都整体回滚，绝不丢旧数据或留半份导入
        with self._lock:
            conn = self._conn()
            self._local.conn = conn
            try:
                conn.execute("BEGIN IMMEDIATE")
                if replace:
                    conn.execute("DELETE FROM tools")
                    conn.execute("DELETE FROM keys")
                n_tool = n_key = 0
                existing_tools = {t["slug"]: t["id"] for t in self.list_tools()}
                for t in tools_in:
                    t = dict(t)
                    t.pop("created_at", None)
                    t.pop("updated_at", None)
                    # 合并模式：同 slug 但 id 不同时复用已有 id，否则 UNIQUE 冲突被吞掉
                    if t.get("slug") in existing_tools:
                        t["id"] = existing_tools[t["slug"]]
                    self.save_tool(t)
                    n_tool += 1
                existing_keys = {k["value"]: k["id"] for k in self.list_keys()}
                for k in keys_in:
                    k = dict(k)
                    k.pop("last_used_at", None)
                    if k.get("value") in existing_keys:
                        k["id"] = existing_keys[k["value"]]
                    self.save_key(k)
                    n_key += 1
                for key, val in settings_items:
                    if key in DEFAULT_SETTINGS:
                        self.set_setting(key, val)
                conn.commit()
                return n_tool, n_key
            except Exception:
                conn.rollback()
                raise
            finally:
                self._local.conn = None
                conn.close()


# ---------------------------------------------------------------- 初始化

def seed_if_empty(store: Store) -> None:
    """首次运行时写入示例工具和一个管理员密钥，让程序开箱可用。"""
    if store.list_keys():
        pass
    else:
        store.save_key({
            "name": "本机管理员",
            "role": "admin",
            "value": Store.new_key_value(),
            "enabled": True,
        })

    existing_tools = store.list_tools()
    by_slug = {t["slug"]: t for t in existing_tools}

    samples = [
        {
            "name": "打招呼",
            "slug": "hello",
            "method": "GET",
            "action": "text",
            "body": "你好，{{name}}！这条消息来自本机工具 API。\n"
                    "当前时间：{{_time}}",
            "params": [
                {"name": "name", "type": "text", "required": False,
                 "default": "朋友", "desc": "要打招呼的人"},
            ],
            "min_role": "guest",
            "description": "最简单的示例：传 A 回 A，传 B 回 B。",
            "group_name": "示例",
        },
        {
            "name": "系统信息",
            "slug": "sysinfo",
            "method": "GET",
            "action": "json",
            "body": '{\n  "host": "{{_host}}",\n  "time": "{{_time}}",\n'
                    '  "note": "{{note}}"\n}',
            "params": [
                {"name": "note", "type": "text", "required": False,
                 "default": "来自调用方", "desc": "随便传点什么"},
            ],
            "min_role": "guest",
            "description": "返回一段 JSON，用来测试结构化输出。",
            "group_name": "示例",
        },
        {
            "name": "打开记事本",
            "slug": "notepad",
            "method": "GET",
            "action": "open",
            "body": "notepad.exe \"{{file}}\"",
            "params": [
                {"name": "file", "type": "text", "required": False,
                 "default": "", "desc": "可选，要打开的 txt 路径"},
            ],
            "min_role": "user",
            "description": "在服务器这台电脑上打开记事本。",
            "group_name": "示例",
        },
    ]
    for s in samples:
        if s["slug"] in by_slug:
            # 老用户数据库中已存在的内置示例：默认内容有更新时同步刷新（保留 id 与启用状态）
            old = by_slug[s["slug"]]
            if (old.get("body") != s["body"] or old.get("params") != s["params"]
                    or old.get("action") != s["action"]):
                updated = dict(s, id=old["id"], enabled=old.get("enabled", True))
                store.save_tool(updated)
        elif not existing_tools:
            # 仅首次空库时补齐全部示例；用户主动删掉过的示例不强行加回
            store.save_tool(s)
