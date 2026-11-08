# -*- coding: utf-8 -*-
"""main_window.py —— 主窗口：左侧导航 + 右侧页面容器。"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ..server import ServerManager
from ..store import Store
from . import theme as th
from .page_keys import KeysPage
from .page_logs import LogsPage
from .page_settings import SettingsPage
from .page_stats import StatsPage
from .page_status import StatusPage
from .page_tools import ToolsPage

APP_TITLE = "本地工具 API · 局域网接口服务"


class MainWindow(tk.Tk):
    def __init__(self, store: Store, manager: ServerManager):
        super().__init__()
        self.store = store
        self.manager = manager
        self.theme = th.Theme()

        self.title(APP_TITLE)
        self.geometry("960x680")
        self.minsize(840, 580)
        self._set_icon()
        self._center()

        th.apply_theme(self, self.theme)

        self._build()
        self._nav_to("status")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._tick_clock()

    # ------------------------------------------------ 初始化

    def _set_icon(self) -> None:
        try:
            import os
            base = os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))))
            ico = os.path.join(base, "web", "icon.png")
            if os.path.exists(ico):
                img = tk.PhotoImage(file=ico)
                self.iconphoto(True, img)
                self._icon_ref = img
        except Exception:
            pass

    def _center(self) -> None:
        self.update_idletasks()
        w, h = 960, 680
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2 - 30)
        self.geometry(f"{w}x{h}+{x}+{y}")

    # ------------------------------------------------ 布局

    def _build(self) -> None:
        c = self.theme.c

        # 左侧导航
        self.sidebar = tk.Frame(self, bg=c["card"], width=150)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=c["card"])
        brand.pack(fill="x", padx=14, pady=(16, 12))
        tk.Label(brand, text="本地工具 API", bg=c["card"], fg=c["fg"],
                 font=th.pick_font(self, 11, True)).pack(anchor="w")
        tk.Label(brand, text="局域网接口服务", bg=c["card"], fg=c["dim"],
                 font=th.pick_font(self, 8)).pack(anchor="w")

        self.nav_items: dict[str, tk.Frame] = {}
        nav_defs = [
            ("status", "服务状态"),
            ("tools", "工具管理"),
            ("logs", "访问日志"),
            ("keys", "密钥管理"),
            ("stats", "数据统计"),
            ("settings", "设置"),
        ]
        self._nav_labels: dict[str, list[tk.Label]] = {}

        for key, label in nav_defs:
            row = tk.Frame(self.sidebar, bg=c["card"], cursor="hand2")
            row.pack(fill="x", padx=4, pady=0)
            inner = tk.Frame(row, bg=c["card"])
            inner.pack(fill="x", padx=(6, 4), pady=5)
            tx = tk.Label(inner, text=label, bg=c["card"], fg=c["fg"],
                          font=th.pick_font(self, 9), anchor="w")
            tx.pack(fill="x")
            self._nav_labels[key] = [tx, inner]
            self.nav_items[key] = row

            for w in (row, inner, tx):
                w.bind("<Button-1>", lambda e, k=key: self._nav_to(k))
                w.bind("<Enter>", lambda e, k=key: self._nav_hover(k, True))
                w.bind("<Leave>", lambda e, k=key: self._nav_hover(k, False))

        # 底部状态
        self.side_status = tk.Frame(self.sidebar, bg=c["card"])
        self.side_status.pack(side="bottom", fill="x", padx=10, pady=8)
        self.side_dot = tk.Label(self.side_status, text="●", bg=c["card"],
                                 fg=c["dim"], font=th.pick_font(self, 8))
        self.side_dot.pack(side="left")
        self.side_text = tk.Label(self.side_status, text="服务未启动", bg=c["card"],
                                  fg=c["dim"], font=th.pick_font(self, 8))
        self.side_text.pack(side="left", padx=(4, 0))

        # 分隔线
        tk.Frame(self, bg=c["line"], width=1).pack(side="left", fill="y")

        # 右侧容器
        right = tk.Frame(self, bg=c["bg"])
        right.pack(side="left", fill="both", expand=True)

        # 顶栏
        topbar = tk.Frame(right, bg=c["bg"], height=52)
        topbar.pack(fill="x")
        topbar.pack_propagate(False)

        self.page_title = tk.Label(topbar, text="", bg=c["bg"], fg=c["fg"],
                                   font=(th.FONT_UI, 12, "bold"))
        self.page_title.pack(side="left", padx=26, pady=14)

        self.clock = tk.Label(topbar, text="", bg=c["bg"], fg=c["dim"],
                              font=(th.FONT_UI, 10))
        self.clock.pack(side="right", padx=26)

        self.btn_quick = ttk.Button(topbar, text="启动服务", style="Accent.TButton",
                                    command=self._quick_toggle)
        self.btn_quick.pack(side="right", padx=(0, 12), pady=10)

        tk.Frame(right, bg=c["line"], height=1).pack(fill="x")

        # 页面区
        self.container = tk.Frame(right, bg=c["bg"])
        self.container.pack(fill="both", expand=True)

        self.pages: dict[str, tk.Frame] = {}
        page_map = {
            "status": (StatusPage, "服务状态"),
            "tools": (ToolsPage, "工具管理"),
            "logs": (LogsPage, "访问日志"),
            "keys": (KeysPage, "密钥管理"),
            "stats": (StatsPage, "数据统计"),
            "settings": (SettingsPage, "设置"),
        }
        for key, (cls, title) in page_map.items():
            page = cls(self.container, app=self)
            page.title_text = title
            self.pages[key] = page

        self.current = ""

    # ------------------------------------------------ 导航

    def _nav_hover(self, key: str, entering: bool) -> None:
        if key == self.current:
            return
        c = self.theme.c
        # 只用系统高亮色做选中，hover 仅把文字加深，背景不动
        color = c["fg"] if entering else c["dim"]
        self._nav_labels[key][0].configure(fg=color)

    def _nav_to(self, key: str) -> None:
        if key == self.current:
            return
        c = self.theme.c

        for k, row in self.nav_items.items():
            tx, inner = self._nav_labels[k]
            active = (k == key)
            bg = c["accent"] if active else c["card"]
            fg = c["accent_fg"] if active else c["dim"]
            for w in (row, inner, tx):
                w.configure(bg=bg)
            tx.configure(fg=fg,
                         font=th.pick_font(self, 9, active))

        for k, page in self.pages.items():
            if k == key:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()

        self.current = key
        self.page_title.config(text=getattr(self.pages[key], "title_text", ""))

        # 页面切进来时刷新
        page = self.pages[key]
        if hasattr(page, "on_show"):
            self.after(10, page.on_show)

    # ------------------------------------------------ 快捷操作

    def _quick_toggle(self) -> None:
        page = self.pages["status"]
        if self.manager.running:
            ok, msg = self.manager.stop()
            self.set_service_state(False)
        else:
            ok, msg = page.start_service()
            if not ok:
                messagebox.showerror("启动失败", msg, parent=self)
        if hasattr(page, "refresh"):
            page.refresh()

    def set_service_state(self, running: bool, port: int = 0) -> None:
        c = self.theme.c
        if running:
            self.side_dot.configure(fg=c["ok"])
            self.side_text.configure(text=f"运行中 :{port}" if port else "运行中")
            self.btn_quick.configure(text="停止服务", style="Danger.TButton")
        else:
            self.side_dot.configure(fg=c["dim"])
            self.side_text.configure(text="服务未启动")
            self.btn_quick.configure(text="启动服务", style="Accent.TButton")

    def _tick_clock(self) -> None:
        from datetime import datetime
        try:
            self.clock.config(text=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:
            return
        self.after(1000, self._tick_clock)

    # ------------------------------------------------ 关闭

    def _on_close(self) -> None:
        running = self.manager.running
        if running:
            ans = messagebox.askyesno(
                "退出确认",
                "HTTP 服务正在运行中。\n\n退出后，局域网内的设备将无法再访问。\n确定要退出吗？",
                parent=self)
            if not ans:
                return
            self.manager.stop()
        self.destroy()
