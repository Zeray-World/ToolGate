# -*- coding: utf-8 -*-
"""一键修复并自检：05 替换导入中途报错导致旧配置丢失。

放在项目根目录运行：python -B 一键修复.py
旧代码幂等补齐修复后自检；已修代码跳过修改直接自检。不写死盘符/用户名。
"""
import ast
import contextlib
import gc
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
STORE_FILE = ROOT / "app" / "store.py"

IMPORT_METHOD = '''    def import_config(self, data: dict, replace: bool = False) -> tuple[int, int]:
        """导入配置。返回 (工具数, 密钥数)。整次导入在一个 SQLite 事务内完成。"""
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
'''


def _one(text, old, new, label):
    if text.count(old) != 1:
        raise RuntimeError(f"{label} 锚点数量异常：{text.count(old)}")
    return text.replace(old, new, 1)


def apply_fixes():
    src = STORE_FILE.read_text(encoding="utf-8")
    changed = []

    if "import contextlib\n" not in src:
        src = _one(src, "import json\nimport os\n", "import contextlib\nimport json\nimport os\n", "contextlib 导入")
        changed.append("导入")

    if "self._local = threading.local()" not in src:
        old_init_conn = '''        self._lock = threading.RLock()
        self._init_schema()

    # -------------------------------------------------- 底层

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn
'''
        new_init_conn = '''        self._lock = threading.RLock()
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
'''
        src = _one(src, old_init_conn, new_init_conn, "线程事务连接")
        method_anchors = [
            ("    def set_setting(self, key: str, value: Any) -> None:\n        with self._lock, self._conn() as conn:\n",
             "    def set_setting(self, key: str, value: Any) -> None:\n        with self._session() as conn:\n"),
            ("    def list_tools(self, only_enabled: bool = False) -> list[dict]:\n        sql = \"SELECT * FROM tools\"\n        if only_enabled:\n            sql += \" WHERE enabled=1\"\n        sql += \" ORDER BY group_name, name\"\n        with self._lock, self._conn() as conn:\n",
             "    def list_tools(self, only_enabled: bool = False) -> list[dict]:\n        sql = \"SELECT * FROM tools\"\n        if only_enabled:\n            sql += \" WHERE enabled=1\"\n        sql += \" ORDER BY group_name, name\"\n        with self._session() as conn:\n"),
            ("        params = json.dumps(tool.get(\"params\") or [], ensure_ascii=False)\n        with self._lock, self._conn() as conn:\n",
             "        params = json.dumps(tool.get(\"params\") or [], ensure_ascii=False)\n        with self._session() as conn:\n"),
            ("    def list_keys(self) -> list[dict]:\n        with self._lock, self._conn() as conn:\n",
             "    def list_keys(self) -> list[dict]:\n        with self._session() as conn:\n"),
            ("    def save_key(self, key: dict) -> str:\n        kid = key.get(\"id\") or uuid.uuid4().hex[:12]\n        with self._lock, self._conn() as conn:\n",
             "    def save_key(self, key: dict) -> str:\n        kid = key.get(\"id\") or uuid.uuid4().hex[:12]\n        with self._session() as conn:\n"),
        ]
        for old, new in method_anchors:
            src = _one(src, old, new, "方法连接切换")
        changed.append("事务内共享连接接线")

    if "self._local.conn = conn" not in src:
        tree = ast.parse(src)
        nodes = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "import_config"]
        if len(nodes) != 1:
            raise RuntimeError(f"import_config 定位异常：{len(nodes)}")
        n = nodes[0]
        lines = src.splitlines(keepends=True)
        src = ("".join(lines[:n.lineno - 1]) + IMPORT_METHOD.rstrip("\n")
               + "\n\n" + "".join(lines[n.end_lineno:]))
        changed.append("import_config 单事务化")

    ast.parse(src)
    if changed:
        STORE_FILE.write_text(src, encoding="utf-8")
        print("[一键修复] 已应用：" + "、".join(changed))
    else:
        print("[一键修复] 问题 05 修复已存在，跳过修改")


def _load_store_module():
    spec = importlib.util.spec_from_file_location("_toolgate_store_check", str(STORE_FILE))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@contextlib.contextmanager
def _clean_tmpdir():
    td = tempfile.mkdtemp(prefix="toolgate_fix_check_")
    try:
        yield Path(td)
    finally:
        gc.collect()
        for _ in range(30):
            try:
                shutil.rmtree(td)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                gc.collect()
                time.sleep(0.1)
        if os.path.exists(td):
            raise RuntimeError(f"测试临时目录清理失败：{td}")


def run_checks():
    m = _load_store_module()
    Store = m.Store
    with _clean_tmpdir() as td:
        db_path = str(Path(td) / "tools.db")
        s = Store(db_path)
        s.save_tool({"name": "旧工具", "slug": "old", "body": "OLD_BODY"})
        s.save_key({"name": "旧密钥", "value": "key-old-secret", "role": "admin"})
        s.set_setting("theme", "light")

        def snapshot():
            tools = [(t["name"], t["slug"], t["body"]) for t in s.list_tools()]
            keys = [(k["name"], k["value"], k["role"]) for k in s.list_keys()]
            theme = s.get_setting("theme")
            return tools, keys, theme

        before = snapshot()

        # 1. 重复 slug（无 ID）替换导入 -> 必须抛错且旧工具/密钥/设置原样保留
        dup_data = {
            "tools": [{"name": "新1", "slug": "dup"}, {"name": "新2", "slug": "dup"}],
            "keys": [{"name": "新密钥", "value": "key-new-1"}],
        }
        try:
            s.import_config(dup_data, replace=True)
            raise AssertionError("重复 slug 未触发失败")
        except sqlite3.IntegrityError:
            pass
        assert snapshot() == before, f"重复 slug 失败后旧数据丢失或变化：{snapshot()}"

        # 2. settings 为非空数组 -> 报错且旧数据完全不动
        bad_settings = {
            "tools": [{"name": "新工具", "slug": "brand_new"}],
            "keys": [],
            "settings": ["not", "a", "dict"],
        }
        try:
            s.import_config(bad_settings, replace=True)
            raise AssertionError("错误 settings 类型未触发失败")
        except AttributeError:
            pass
        assert snapshot() == before, f"settings 类型错误后旧数据丢失：{snapshot()}"

        # 3. 公开 save_tool 在第二条时抛异常（模拟运行期写入失败）-> 整事务回滚
        orig_save_tool = s.save_tool
        calls = [0]
        def flaky_save(tool):
            calls[0] += 1
            if calls[0] == 2:
                raise RuntimeError("模拟第二条写入失败")
            return orig_save_tool(tool)
        s.save_tool = flaky_save
        try:
            s.import_config({
                "tools": [{"name": "A", "slug": "a"}, {"name": "B", "slug": "b"}],
                "keys": [{"name": "K1", "value": "k1"}],
            }, replace=True)
            raise AssertionError("第二条写入失败未抛出")
        except RuntimeError:
            pass
        finally:
            s.save_tool = orig_save_tool
        assert snapshot() == before, "第二条写入失败后未回滚到旧配置"
        assert getattr(s._local, "conn", None) is None, "事务连接未清理"

        # 4. 另开全新 Store 实例直接读磁盘库，确认磁盘上同样是完整旧数据（无未提交脏状态）
        fresh = Store(db_path)
        assert [(t["name"], t["slug"]) for t in fresh.list_tools()] == [("旧工具", "old")]
        assert [(k["name"], k["value"]) for k in fresh.list_keys()] == [("旧密钥", "key-old-secret")]

        # 5. 正常替换导入、合并导入在失败后仍正常工作，且设置正确写入
        ok_data = {
            "tools": [{"name": "正常工具", "slug": "ok"}],
            "keys": [{"name": "正常密钥", "value": "key-ok-123"}],
            "settings": {"theme": "dark"},
        }
        assert s.import_config(ok_data, replace=True) == (1, 1)
        assert [t["slug"] for t in s.list_tools()] == ["ok"]
        assert s.get_setting("theme") == "dark"
        s.import_config({"tools": [{"name": "合并工具", "slug": "merge"}], "keys": []}, replace=False)
        assert sorted(t["slug"] for t in s.list_tools()) == ["merge", "ok"]

        # 6. 合并模式同 slug 复用已有 id 仍生效
        before_id = s.get_tool("merge")["id"]
        s.import_config({"tools": [{"name": "合并改名", "slug": "merge"}], "keys": []}, replace=False)
        assert len(s.list_tools()) == 2 and s.get_tool("merge")["id"] == before_id

    print("[自检通过] 05 重复 slug / settings 错误 / 中途写入异常全部整体回滚，后续导入与合并正常")


if __name__ == "__main__":
    apply_fixes()
    run_checks()
