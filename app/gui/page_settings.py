# -*- coding: utf-8 -*-
"""page_settings.py —— 设置：端口、访问范围、安全开关、防火墙、日志保留、预留公网。"""

from __future__ import annotations

import os
import subprocess
import tkinter as tk
from tkinter import messagebox, ttk

from .. import netinfo
from ..store import RESERVED_PUBLIC_NOTE
from . import theme as th


class SettingsPage(tk.Frame):
    title_text = "设置"

    def __init__(self, master, app):
        self.app = app
        self.store = app.store
        self.theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])
        self._vars: dict[str, tk.Variable] = {}
        self._build()
        self.reload()

    # ------------------------------------------------ 构建

    def _build(self) -> None:
        c = self.theme.c

        canvas = tk.Canvas(self, bg=c["bg"], highlightthickness=0, bd=0)
        canvas.pack(side="left", fill="both", expand=True)
        vsb = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        vsb.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=vsb.set)

        form = tk.Frame(canvas, bg=c["bg"])
        win = canvas.create_window((0, 0), window=form, anchor="nw", width=900)
        form.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        def _on_wheel(e):
            # 页面被销毁（切主题重建）后这条绑定仍在，必须先确认控件还活着
            try:
                if not self.winfo_ismapped():
                    return
                canvas.yview_scroll(int(-e.delta / 120), "units")
            except tk.TclError:
                pass

        canvas.bind_all("<MouseWheel>", _on_wheel, add="+")

        wrap = tk.Frame(form, bg=c["bg"])
        wrap.pack(fill="both", expand=True, padx=14, pady=(6, 20))

        # ---- 服务 ----
        s1 = self._section(wrap, "服务设置")
        self._row_port(s1)
        self._row_check(s1, "bind_lan", "允许局域网访问",
                        "关闭后只有这台电脑（127.0.0.1）能访问，最安全。")
        self._row_check(s1, "auto_start", "打开程序时自动启动服务",
                        "开机后不用手动点启动。")

        # ---- 安全 ----
        s2 = self._section(wrap, "安全设置")
        self._row_check(s2, "require_key", "必须携带 API Key",
                        "强烈建议保持开启。关闭后任何能连上的人都能调用你的工具。")
        self._row_check(s2, "allow_script", "允许运行脚本（user 及以上）",
                        "脚本是你自己配置的固定文件，风险相对可控。")
        self._row_check(s2, "allow_cmd", "允许执行命令（危险）",
                        "开启后，admin 密钥可以执行任意系统命令。\n"
                        "除非你明确知道在做什么，否则保持关闭。")
        self._row_rate(s2)
        self._row_timeout(s2)

        # ---- IP 过滤 ----
        s3 = self._section(wrap, "IP 黑白名单")
        self._row_text(s3, "ip_whitelist", "只允许这些 IP（白名单）",
                       "留空表示不限制。支持 192.168.1.* 和 192.168.1.0/24，"
                       "多个用逗号或换行分隔。")
        self._row_text(s3, "ip_blacklist", "拒绝这些 IP（黑名单）",
                       "优先于白名单判断。")

        # ---- 日志 ----
        s4 = self._section(wrap, "日志设置")
        self._row_check(s4, "log_enabled", "记录访问日志",
                        "关闭后不写库，也就看不到谁调用了什么。")
        self._row_keep(s4)

        # ---- 给 Agent 的调用教程 ----
        s6 = self._section(wrap, "给 AI Agent 的调用教程")
        self._build_agent_block(s6)

        # ---- 预留 ----
        s7 = self._section(wrap, "预留功能：公网访问")
        tip = tk.Frame(s7, bg=c["card2"])
        tip.pack(fill="x", padx=18, pady=(0, 12))
        tk.Label(tip, text="⚠ 已预留接口，但本项目不实现",
                 bg=c["card2"], fg=c["warn"],
                 font=(th.FONT_UI, 10, "bold")).pack(
                     anchor="w", padx=12, pady=(10, 2))
        tk.Label(tip, text=RESERVED_PUBLIC_NOTE, bg=c["card2"], fg=c["dim"],
                 font=(th.FONT_UI, 10), justify="left",
                 wraplength=780).pack(anchor="w", padx=12, pady=(0, 10))

        row = tk.Frame(s7, bg=c["card"])
        row.pack(fill="x", padx=18, pady=(0, 14))
        self.v_public = tk.BooleanVar(value=False)
        cb = ttk.Checkbutton(row, text="启用公网访问（当前版本未实现，勾选无效）",
                             variable=self.v_public, style="Card.TCheckbutton")
        cb.pack(side="left")
        cb.state(["disabled"])
        ttk.Button(row, text="查看预留说明", style="Ghost.TButton",
                   command=self._show_reserved).pack(side="left", padx=(14, 0))

        # ---- 底部按钮 ----
        foot = tk.Frame(wrap, bg=c["bg"])
        foot.pack(fill="x", pady=(14, 0))

        ttk.Button(foot, text="保存设置", style="Accent.TButton",
                   command=self._save).pack(side="left")
        ttk.Button(foot, text="恢复默认", style="Ghost.TButton",
                   command=self._reset).pack(side="left", padx=(8, 0))
        ttk.Button(foot, text="放行防火墙端口", style="Ghost.TButton",
                   command=self._firewall).pack(side="left", padx=(8, 0))
        ttk.Button(foot, text="打开数据目录", style="Ghost.TButton",
                   command=self._open_data).pack(side="left", padx=(8, 0))

        self.lbl_save = tk.Label(foot, text="", bg=c["bg"], fg=c["ok"],
                                 font=(th.FONT_UI, 10))
        self.lbl_save.pack(side="left", padx=(12, 0))

    # ------------------------------------------------ 给 Agent 的教程

    def _build_agent_block(self, parent) -> None:
        """
        一键复制给 AI Agent 的调用教程。

        为什么不只放一个按钮：用户复制前得能看见里面到底写了什么，
        尤其要能自己判断"这段带了我的 Key，能不能转发出去"。
        """
        c = self.theme.c

        tk.Label(parent,
                 text="把这整段复制给 AI Agent（ChatGPT / Claude / Cursor 等），"
                      "它就知道怎么调用你的接口、缺信息时该问你要什么、不该乱猜地址。",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 10),
                 justify="left", wraplength=760).pack(anchor="w", pady=(0, 8))

        opt = tk.Frame(parent, bg=c["card"])
        opt.pack(fill="x", pady=(0, 6))

        self.v_agent_key = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="包含我的 API Key（agent 拿到即可直接执行）",
                        variable=self.v_agent_key,
                        command=self._refresh_agent_preview,
                        style="Card.TCheckbutton").pack(side="left")

        tk.Label(opt, text="　转发给他人前请取消勾选",
                 bg=c["card"], fg=c["warn"],
                 font=(th.FONT_UI, 9)).pack(side="left")

        btns = tk.Frame(parent, bg=c["card"])
        btns.pack(fill="x", pady=(0, 8))

        ttk.Button(btns, text="复制教程给 Agent", style="Accent.TButton",
                   command=self._copy_agent_guide).pack(side="left")
        ttk.Button(btns, text="刷新预览", style="Ghost.TButton",
                   command=self._refresh_agent_preview).pack(side="left", padx=(8, 0))
        ttk.Button(btns, text="另存为 .md", style="Ghost.TButton",
                   command=self._save_agent_md).pack(side="left", padx=(8, 0))

        self.lbl_agent = tk.Label(btns, text="", bg=c["card"], fg=c["ok"],
                                  font=(th.FONT_UI, 10))
        self.lbl_agent.pack(side="left", padx=(12, 0))

        # 预览区
        box = tk.Frame(parent, bg=c["card2"], highlightthickness=1,
                       highlightbackground=c["line"])
        box.pack(fill="x")

        self.agent_text = tk.Text(
            box, height=14, bg=c["card2"], fg=c["fg"],
            font=(th.FONT_MONO, 9), wrap="word", padx=8, pady=6,
            relief="flat", bd=0, highlightthickness=0)
        vsb = ttk.Scrollbar(box, orient="vertical", command=self.agent_text.yview)
        self.agent_text.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.agent_text.pack(side="left", fill="both", expand=True)
        self.agent_text.config(state="disabled")

        tk.Label(parent, text="上面就是将会被复制的全部内容，可直接用鼠标选中局部复制。",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 9),
                 anchor="w").pack(fill="x", pady=(4, 0))

    def _agent_base_url(self) -> str:
        """优先用真正在监听的端口，没启动时用设置里的端口。"""
        from .. import netinfo
        mgr = self.app.manager
        port = mgr.port if mgr.running else int(self.store.get_setting("port", 8000))
        return f"http://{netinfo.primary_ip()}:{port}"

    def _agent_api_key(self) -> str:
        if not self.v_agent_key.get():
            return ""
        keys = self.store.list_keys()
        admin = next((k for k in keys if k["role"] == "admin" and k["enabled"]), None)
        target = admin or (keys[0] if keys else None)
        return target["value"] if target else ""

    def _build_agent_text(self) -> str:
        from ..agent_doc import build_guide
        # 不再把工具清单写进教程：让 agent 自己调 /api/tools 去查，
        # 否则工具一改教程就过期，而且越写越长。
        return build_guide(
            base_url=self._agent_base_url(),
            api_key=self._agent_api_key(),
            include_key=bool(self.v_agent_key.get()),
        )

    def _refresh_agent_preview(self) -> None:
        try:
            text = self._build_agent_text()
        except Exception as e:  # noqa: BLE001
            text = f"（生成教程失败：{e}）"
        t = self.agent_text
        t.config(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", text)
        t.config(state="disabled")

    def _copy_agent_guide(self) -> None:
        try:
            text = self._build_agent_text()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("生成失败", str(e), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()
        n = len(text)
        self.lbl_agent.configure(
            text=f"✓ 已复制 {n} 字符，直接粘贴给 agent 即可", fg=self.theme["ok"])
        self.after(4000, lambda: self.lbl_agent.configure(text=""))

    def _save_agent_md(self) -> None:
        from tkinter import filedialog
        try:
            text = self._build_agent_text()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("生成失败", str(e), parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="保存教程", defaultextension=".md",
            initialfile="给Agent的调用教程.md",
            filetypes=[("Markdown", "*.md"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.lbl_agent.configure(text="✓ 已保存", fg=self.theme["ok"])
        self.after(4000, lambda: self.lbl_agent.configure(text=""))

    def _section(self, parent, title: str) -> tk.Frame:
        c = self.theme.c
        card = tk.Frame(parent, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1)
        card.pack(fill="x", pady=(0, 14))

        head = tk.Frame(card, bg=c["card"])
        head.pack(fill="x", padx=18, pady=(14, 8))
        tk.Label(head, text=title, bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(side="left")

        body = tk.Frame(card, bg=c["card"])
        body.pack(fill="x", padx=18, pady=(0, 10))
        return body

    def _check(self, parent, key, text, hint) -> None:
        c = self.theme.c
        var = tk.BooleanVar()
        self._vars[key] = var
        row = tk.Frame(parent, bg=c["card"])
        row.pack(fill="x", pady=3)
        ttk.Checkbutton(row, text=text, variable=var,
                        style="Card.TCheckbutton").pack(anchor="w")
        if hint:
            tk.Label(row, text=hint, bg=c["card"], fg=c["dim"],
                     font=(th.FONT_UI, 10), justify="left",
                     wraplength=760).pack(anchor="w", padx=(24, 0))

    # 兼容旧名
    def _row_check(self, parent, key, text, hint) -> None:
        self._check(parent, key, text, hint)

    def _row_port(self, parent) -> None:
        c = self.theme.c
        row = tk.Frame(parent, bg=c["card"])
        row.pack(fill="x", pady=(0, 10))
        tk.Label(row, text="监听端口", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10), width=16, anchor="w").pack(side="left")
        var = tk.StringVar()
        self._vars["port"] = var
        ttk.Spinbox(row, from_=1024, to=65535, textvariable=var,
                    width=10).pack(side="left")
        tk.Label(row, text="改完保存后，需要重启服务才生效（建议 1024~65535）",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left", padx=(12, 0))

    def _row_rate(self, parent) -> None:
        c = self.theme.c
        row = tk.Frame(parent, bg=c["card"])
        row.pack(fill="x", pady=(6, 4))
        tk.Label(row, text="频率限制", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10), width=16, anchor="w").pack(side="left")
        var = tk.StringVar()
        self._vars["rate_limit_per_min"] = var
        ttk.Spinbox(row, from_=0, to=100000, textvariable=var,
                    width=10).pack(side="left")
        tk.Label(row, text="每 IP 每分钟最多请求数，填 0 表示不限制",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left", padx=(12, 0))
    def _row_timeout(self, parent) -> None:
        c = self.theme.c
        row = tk.Frame(parent, bg=c["card"])
        row.pack(fill="x", pady=(4, 4))
        tk.Label(row, text="执行超时", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10), width=16, anchor="w").pack(side="left")
        var = tk.StringVar()
        self._vars["exec_timeout"] = var
        ttk.Spinbox(row, from_=1, to=3600, textvariable=var,
                    width=10).pack(side="left")
        tk.Label(row, text="命令 / 脚本最长运行秒数，超时自动终止",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left", padx=(12, 0))

    def _row_keep(self, parent) -> None:
        c = self.theme.c
        row = tk.Frame(parent, bg=c["card"])
        row.pack(fill="x", pady=(6, 4))
        tk.Label(row, text="日志保留", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10), width=16, anchor="w").pack(side="left")
        var = tk.StringVar()
        self._vars["log_keep_days"] = var
        ttk.Spinbox(row, from_=1, to=3650, textvariable=var,
                    width=10).pack(side="left")
        tk.Label(row, text="天，启动时自动清理更早的记录（0 = 永久保留）",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left", padx=(12, 0))

    def _row_text(self, parent, key, title, hint) -> None:
        c = self.theme.c
        tk.Label(parent, text=title, bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10)).pack(anchor="w", pady=(6, 2))
        txt = tk.Text(parent, height=2, bg=c["card2"], fg=c["fg"],
                      insertbackground=c["fg"], relief="flat", bd=0,
                      font=(th.FONT_MONO, 10), padx=8, pady=6,
                      highlightthickness=1, highlightbackground=c["line"])
        txt.pack(fill="x")
        self._vars[key] = txt  # type: ignore
        tk.Label(parent, text=hint, bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10), justify="left",
                 wraplength=760).pack(anchor="w", pady=(3, 6))

    # ------------------------------------------------ 读写

    def reload(self) -> None:
        s = self.store.all_settings()
        for key, var in self._vars.items():
            val = s.get(key)
            if isinstance(var, tk.Text):
                var.delete("1.0", "end")
                var.insert("1.0", str(val or ""))
            elif isinstance(var, tk.BooleanVar):
                var.set(bool(val))
            else:
                var.set("" if val is None else str(val))

    def _save(self) -> None:
        # 校验
        try:
            port = int(str(self._vars["port"].get()).strip())
            if not (1 <= port <= 65535):
                raise ValueError
        except Exception:
            messagebox.showwarning("端口不合法", "端口要是 1~65535 之间的整数。", parent=self)
            return

        nums = {}
        for k in ("rate_limit_per_min", "exec_timeout", "log_keep_days"):
            try:
                nums[k] = int(str(self._vars[k].get()).strip())
            except Exception:
                messagebox.showwarning("数值不合法",
                                       f"{k} 必须填整数。", parent=self)
                return
        # 负数写进去会让脚本/命令一律立刻超时，这里直接拒掉
        if nums["exec_timeout"] < 1:
            messagebox.showwarning("数值不合法",
                                   "执行超时至少 1 秒。", parent=self)
            return

        was_running = self.app.manager.running
        old_port = self.store.get_setting("port", 8000)
        old_lan = self.store.get_setting("bind_lan", True)

        self.store.set_setting("port", port)
        self.store.set_setting("bind_lan", bool(self._vars["bind_lan"].get()))
        self.store.set_setting("auto_start", bool(self._vars["auto_start"].get()))
        self.store.set_setting("require_key", bool(self._vars["require_key"].get()))
        self.store.set_setting("allow_script", bool(self._vars["allow_script"].get()))
        self.store.set_setting("allow_cmd", bool(self._vars["allow_cmd"].get()))
        self.store.set_setting("log_enabled", bool(self._vars["log_enabled"].get()))
        for k, v in nums.items():
            self.store.set_setting(k, v)
        for k in ("ip_whitelist", "ip_blacklist"):
            self.store.set_setting(k, self._vars[k].get("1.0", "end-1c").strip())

        self.lbl_save.configure(text="✓ 已保存", fg=self.theme["ok"])
        self.after(2500, lambda: self.lbl_save.configure(text=""))

        if was_running and (port != old_port or
                            bool(self._vars["bind_lan"].get()) != old_lan):
            ans = messagebox.askyesno(
                "需要重启服务",
                "端口或访问范围改了，要现在重启服务才能生效吗？\n"
                "重启期间会中断 1~2 秒。", parent=self)
            if ans:
                ok, msg = self.app.manager.restart(
                    port, bool(self._vars["bind_lan"].get()))
                self.app.set_service_state(self.app.manager.running,
                                           self.app.manager.port)
                if not ok:
                    messagebox.showerror("重启失败", msg, parent=self)
                else:
                    self.lbl_save.configure(text="✓ 服务已重启", fg=self.theme["ok"])

    def _reset(self) -> None:
        if not messagebox.askyesno(
                "恢复默认",
                "把所有设置恢复到出厂值？\n（工具和密钥不会被动）", parent=self):
            return
        from ..store import DEFAULT_SETTINGS
        for k, v in DEFAULT_SETTINGS.items():
            if k == "public_enabled":
                continue
            self.store.set_setting(k, v)
        self.reload()
        self.lbl_save.configure(text="✓ 已恢复默认", fg=self.theme["ok"])

    # ------------------------------------------------ 工具按钮

    def _firewall(self) -> None:
        port = self.store.get_setting("port", 8000)
        script = (
            f'netsh advfirewall firewall delete rule name="LocalToolAPI-{port}" >nul 2>&1 & '
            f'netsh advfirewall firewall add rule name="LocalToolAPI-{port}" '
            f'dir=in action=allow protocol=TCP localport={port} profile=private,domain'
        )
        try:
            ret = subprocess.run(
                ["cmd", "/c", script], capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (ret.stdout or b"").decode("gbk", errors="replace")
            if ret.returncode == 0:
                messagebox.showinfo(
                    "已放行",
                    f"已为端口 {port} 添加防火墙入站规则（专用/域网络）。\n\n"
                    "如果其他设备仍然连不上，请检查：\n"
                    "1. 两台设备是否同一个 wifi / 路由器\n"
                    "2. 路由器是否开启了「AP 隔离」\n"
                    "3. 当前网络是否被识别为「公用网络」（公用网络默认阻止）\n\n"
                    + (out.strip()[:300] if out.strip() else ""), parent=self)
            else:
                messagebox.showwarning(
                    "需要管理员权限",
                    "添加防火墙规则失败，通常是权限不足。\n\n"
                    "解决办法：右键本程序 →「以管理员身份运行」，再点一次。\n\n"
                    + out.strip()[:300], parent=self)
        except Exception as e:
            messagebox.showerror("执行失败", str(e), parent=self)

    def _open_data(self) -> None:
        base = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        path = os.path.join(base, "data")
        os.makedirs(path, exist_ok=True)
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception:
            messagebox.showinfo("数据目录", path, parent=self)

    def _show_reserved(self) -> None:
        messagebox.showinfo("预留接口说明", RESERVED_PUBLIC_NOTE, parent=self)

    def on_show(self) -> None:
        self.reload()
        # 端口可能刚改过，进来时重新生成一次教程预览
        self.after(50, self._refresh_agent_preview)
