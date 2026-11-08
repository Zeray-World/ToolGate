# -*- coding: utf-8 -*-
"""page_keys.py —— 密钥管理：给不同设备发不同 Key，控制权限。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from ..store import ROLE_LABEL
from . import theme as th


def _write_key_value(store, kid: str, value: str) -> None:
    """store.save_key() 的更新分支不写 value，改 Key 时需要单独落库。"""
    with store._lock, store._conn() as conn:
        conn.execute("UPDATE keys SET value=? WHERE id=?", (value, kid))


class KeysPage(tk.Frame):
    title_text = "密钥管理"

    def __init__(self, master, app):
        self.app = app
        self.store = app.store
        self.theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])

        self._show_value = tk.BooleanVar(value=False)
        self._build()
        self.refresh()

    # ------------------------------------------------ 布局

    def _build(self) -> None:
        c = self.theme.c

        bar = tk.Frame(self, bg=c["bg"])
        bar.pack(fill="x", padx=14, pady=(6, 8))

        ttk.Button(bar, text="＋ 新建密钥", style="Accent.TButton",
                   command=self._new).pack(side="left")
        ttk.Button(bar, text="复制选中", style="Ghost.TButton",
                   command=self._copy_sel).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="删除选中", style="Ghost.TButton",
                   command=self._delete).pack(side="left", padx=(8, 0))

        tk.Checkbutton(bar, text="显示完整 Key", variable=self._show_value,
                       command=self.refresh, bg=c["bg"], fg=c["dim"],
                       selectcolor=c["card2"], activebackground=c["bg"],
                       font=(th.FONT_UI, 10), bd=0,
                       highlightthickness=0).pack(side="right")

        tk.Label(bar, text="给每台设备发一个 Key，日志里就能分清是谁调的",
                 bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="right", padx=(0, 16))

        # 权限说明
        tip = tk.Frame(self, bg=c["card"], highlightbackground=c["line"],
                       highlightthickness=1)
        tip.pack(fill="x", padx=14, pady=(0, 10))
        tb = tk.Frame(tip, bg=c["card"])
        tb.pack(fill="x", padx=16, pady=10)
        tk.Label(tb, text="权限等级说明", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(anchor="w")
        tk.Label(tb,
                 text="访客 guest：只能调用“返回文本 / 返回 JSON”这类只读工具，最安全，适合手机看板。\n"
                      "普通 user：可以启动程序、运行脚本、HTTP 转发。\n"
                      "管理员 admin：可以执行任意命令（还需设置页打开“执行命令”总开关）。",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 10),
                 justify="left").pack(anchor="w", pady=(4, 0))

        # 表格
        wrap = tk.Frame(self, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        cols = [("name", "用途 / 设备名", 170, "w"),
                ("role", "权限", 90, "center"),
                ("value", "API Key", 400, "w"),
                ("enabled", "状态", 70, "center"),
                ("last", "最后使用", 140, "w"),
                ("created", "创建时间", 140, "w")]

        style = ttk.Style(self)
        style.configure("Key.Treeview", rowheight=32,
                        font=(th.FONT_MONO, 10))

        self.tree = ttk.Treeview(wrap, columns=[x[0] for x in cols],
                                 show="headings", style="Key.Treeview")
        for key, title, width, anchor in cols:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key == "value"))
        self.tree.pack(side="left", fill="both", expand=True)

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        vsb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.bind("<Double-1>", lambda _e: self._edit())

        self.tree.tag_configure("off", foreground=self.theme["dim"])

        # 底部
        foot = tk.Frame(self, bg=c["bg"])
        foot.pack(fill="x", padx=14, pady=(0, 16))
        ttk.Button(foot, text="编辑选中", style="Ghost.TButton",
                   command=self._edit).pack(side="left")
        ttk.Button(foot, text="启用 / 停用", style="Ghost.TButton",
                   command=self._toggle).pack(side="left", padx=(8, 0))
        ttk.Button(foot, text="重新生成 Key", style="Ghost.TButton",
                   command=self._regen).pack(side="left", padx=(8, 0))

    # ------------------------------------------------ 数据

    def refresh(self) -> None:
        sel = self.tree.selection()
        sel_id = sel[0] if sel else None

        self.tree.delete(*self.tree.get_children())
        for k in self.store.list_keys():
            val = k["value"]
            shown = val if self._show_value.get() else f"{val[:12]}••••••••{val[-6:]}"
            role_cn = {"admin": "管理员", "user": "普通", "guest": "访客"}.get(
                k["role"], "访客")
            self.tree.insert(
                "", "end", iid=k["id"],
                values=(k["name"], role_cn, shown,
                        "启用" if k["enabled"] else "停用",
                        (k["last_used_at"] or "—"), k["created_at"]),
                tags=() if k["enabled"] else ("off",))

        if sel_id and self.tree.exists(sel_id):
            self.tree.selection_set(sel_id)
            self.tree.see(sel_id)

    def _sel(self) -> dict | None:
        s = self.tree.selection()
        if not s:
            messagebox.showinfo("提示", "先在表格里选一条密钥。", parent=self)
            return None
        for k in self.store.list_keys():
            if k["id"] == s[0]:
                return k
        return None

    # ------------------------------------------------ 操作

    def _new(self) -> None:
        KeyDialog(self, self.theme, self.store, None, self.refresh)

    def _edit(self) -> None:
        k = self._sel()
        if k:
            KeyDialog(self, self.theme, self.store, k, self.refresh)

    def _toggle(self) -> None:
        k = self._sel()
        if not k:
            return
        if k["role"] == "admin" and k["enabled"]:
            others = [x for x in self.store.list_keys()
                      if x["role"] == "admin" and x["enabled"] and x["id"] != k["id"]]
            if not others and not messagebox.askyesno(
                    "确认停用",
                    "这是最后一个可用的管理员密钥，停用后你就无法调用管理员级工具了。\n"
                    "（但桌面程序本身仍可正常使用）\n\n继续吗？", parent=self):
                return
        k = dict(k)
        k["enabled"] = not k["enabled"]
        self.store.save_key(k)
        self.refresh()

    def _regen(self) -> None:
        k = self._sel()
        if not k:
            return
        if not messagebox.askyesno(
                "重新生成",
                f"将给「{k['name']}」换一个新 Key，旧的立即失效。\n"
                "已配置旧 Key 的设备需要重新填写。继续吗？", parent=self):
            return
        k = dict(k)
        k["value"] = self.store.new_key_value()
        self.store.save_key(k)
        _write_key_value(self.store, k["id"], k["value"])
        self.refresh()
        messagebox.showinfo("已生成", f"新 Key：\n\n{k['value']}", parent=self)

    def _copy_sel(self) -> None:
        k = self._sel()
        if not k:
            return
        self.clipboard_clear()
        self.clipboard_append(k["value"])
        messagebox.showinfo("已复制", f"「{k['name']}」的 Key 已复制到剪贴板。",
                            parent=self)

    def _delete(self) -> None:
        k = self._sel()
        if not k:
            return
        if k["role"] == "admin":
            admins = [x for x in self.store.list_keys()
                      if x["role"] == "admin" and x["enabled"] and x["id"] != k["id"]]
            if not admins:
                messagebox.showwarning(
                    "不能删除",
                    "这是最后一个可用的管理员密钥。\n"
                    "请先新建一个已启用的管理员密钥，再删除这个。", parent=self)
                return
        if not messagebox.askyesno(
                "确认删除",
                f"删除「{k['name']}」的密钥？\n用这个 Key 的设备会立刻失去访问权限。",
                parent=self):
            return
        self.store.delete_key(k["id"])
        self.refresh()

    def on_show(self) -> None:
        self.refresh()


# ---------------------------------------------------------------- 弹窗

class KeyDialog(tk.Toplevel):
    def __init__(self, parent, theme: th.Theme, store, key: dict | None, on_done):
        super().__init__(parent)
        self.theme = theme
        self.store = store
        self.key = key
        self.on_done = on_done

        c = theme.c
        self.title("编辑密钥" if key else "新建密钥")
        self.configure(bg=c["bg"])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        body = tk.Frame(self, bg=c["bg"])
        body.pack(fill="both", expand=True, padx=22, pady=18)

        tk.Label(body, text="用途 / 设备名", bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        self.v_name = tk.StringVar(value=(key or {}).get("name", ""))
        ttk.Entry(body, textvariable=self.v_name, width=42).pack(fill="x", pady=(4, 12))
        tk.Label(body, text="例如：我的手机、客厅笔记本、自动化脚本",
                 bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w", pady=(0, 10))

        tk.Label(body, text="权限等级", bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        cur_role = (key or {}).get("role", "guest")
        self.v_role = tk.StringVar(value=ROLE_LABEL.get(cur_role, ROLE_LABEL["guest"]))
        cb = ttk.Combobox(body, textvariable=self.v_role,
                          values=[ROLE_LABEL["guest"], ROLE_LABEL["user"],
                                  ROLE_LABEL["admin"]],
                          state="readonly")
        cb.pack(fill="x", pady=(4, 4))

        self.role_hint = tk.Label(body, text="", bg=c["bg"], fg=c["dim"],
                                  font=(th.FONT_UI, 10), justify="left")
        self.role_hint.pack(anchor="w", pady=(0, 12))

        def _on_role(_e=None):
            r = self._role_key()
            tips = {
                "guest": "只能调用只读工具（返回文本 / JSON），看不到也调不了执行类工具。",
                "user": "可以启动程序、运行脚本。适合自己信任的电脑。",
                "admin": "全权限，包括执行命令。只发给你完全信任的设备。",
            }
            self.role_hint.configure(text=tips.get(r, ""))

        cb.bind("<<ComboboxSelected>>", _on_role)
        _on_role()

        tk.Label(body, text="API Key", bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        self.v_val = tk.StringVar(
            value=(key or {}).get("value") or self.store.new_key_value())
        kr = tk.Frame(body, bg=c["bg"])
        kr.pack(fill="x", pady=(4, 12))
        ttk.Entry(kr, textvariable=self.v_val, width=36).pack(
            side="left", fill="x", expand=True)
        ttk.Button(kr, text="换一个", style="Ghost.TButton",
                   command=lambda: self.v_val.set(self.store.new_key_value())
                   ).pack(side="left", padx=(6, 0))

        self.v_enabled = tk.BooleanVar(value=(key or {}).get("enabled", True))
        ttk.Checkbutton(body, text="启用此密钥",
                        variable=self.v_enabled).pack(anchor="w", pady=(0, 16))

        btns = tk.Frame(body, bg=c["bg"])
        btns.pack(fill="x")
        ttk.Button(btns, text="取消", style="Ghost.TButton",
                   command=self.destroy).pack(side="right")
        ttk.Button(btns, text="保存", style="Accent.TButton",
                   command=self._save).pack(side="right", padx=(0, 8))

        self._center(parent)

    def _role_key(self) -> str:
        for k, v in ROLE_LABEL.items():
            if v == self.v_role.get():
                return k
        return "guest"

    def _center(self, parent) -> None:
        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        w, h = self.winfo_width(), self.winfo_height()
        self.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 3}")

    def _save(self) -> None:
        name = self.v_name.get().strip()
        if not name:
            messagebox.showwarning("缺少名称", "给这个密钥起个名字，方便以后分辨。",
                                   parent=self)
            return
        data = {
            "id": (self.key or {}).get("id"),
            "name": name,
            "role": self._role_key(),
            "value": self.v_val.get().strip(),
            "enabled": bool(self.v_enabled.get()),
        }
        if not data["value"]:
            messagebox.showwarning("缺少 Key", "Key 不能为空。", parent=self)
            return
        # 停用或降级最后一个可用管理员会让 admin 级工具彻底调不通
        old = self.key or {}
        if (old.get("role") == "admin" and old.get("enabled")
                and (data["role"] != "admin" or not data["enabled"])):
            others = [k for k in self.store.list_keys()
                      if k["role"] == "admin" and k["enabled"]
                      and k["id"] != data["id"]]
            if not others and not messagebox.askyesno(
                    "确认降级",
                    "这是最后一个可用的管理员密钥。\n"
                    "停用或降低权限后，所有管理员级工具都将无法调用。\n\n继续吗？",
                    parent=self):
                return
        dup = [k for k in self.store.list_keys()
               if k["value"] == data["value"] and k["id"] != data["id"]]
        if dup:
            messagebox.showwarning("重复", "这个 Key 已经存在了，换一个。", parent=self)
            return
        try:
            self.store.save_key(data)
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        # 编辑已有密钥时，save_key() 不会更新 value，这里补一次
        if data["id"]:
            try:
                _write_key_value(self.store, data["id"], data["value"])
            except Exception as e:
                messagebox.showerror("保存失败", str(e), parent=self)
                return
        self.on_done()
        self.destroy()
