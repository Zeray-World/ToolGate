# -*- coding: utf-8 -*-
"""page_status.py —— 服务状态页：地址、Key、二维码、启停控制。"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .. import netinfo
from ..store import Store
from . import theme as th


class StatusPage(tk.Frame):
    title_text = "服务状态"

    def __init__(self, master, app):
        self.app = app
        self.store: Store = app.store
        self.manager = app.manager
        self.theme: th.Theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])

        self._qr_img = None
        self._build()

    # ------------------------------------------------ 构建

    def _build(self) -> None:
        c = self.theme.c
        wrap = tk.Frame(self, bg=c["bg"])
        wrap.pack(fill="both", expand=True, padx=14, pady=(8, 20))

        # ---- 顶部：服务开关 ----
        top = tk.Frame(wrap, bg=c["card"], highlightbackground=c["line"],
                       highlightthickness=1)
        top.pack(fill="x", pady=(0, 14))
        inner = tk.Frame(top, bg=c["card"])
        inner.pack(fill="x", padx=14, pady=10)

        left = tk.Frame(inner, bg=c["card"])
        left.pack(side="left")

        self.state_dot = tk.Label(left, text="●", bg=c["card"], fg=c["dim"],
                                  font=(th.FONT_UI, 14))
        self.state_dot.pack(side="left")
        self.state_lbl = tk.Label(left, text="服务未启动", bg=c["card"], fg=c["fg"],
                                  font=(th.FONT_UI, 13, "bold"))
        self.state_lbl.pack(side="left", padx=(8, 0))
        self.state_hint = tk.Label(left, text="启动后局域网设备即可访问",
                                   bg=c["card"], fg=c["dim"],
                                   font=(th.FONT_UI, 10))
        self.state_hint.pack(side="left", padx=(12, 0), pady=(4, 0))

        right = tk.Frame(inner, bg=c["card"])
        right.pack(side="right")

        self.btn_start = ttk.Button(right, text="启动服务", style="Accent.TButton",
                                    command=self._toggle)
        self.btn_start.pack(side="left")

        ttk.Button(right, text="复制调用示例", style="Ghost.TButton",
                   command=self._copy_example).pack(side="left", padx=(8, 0))

        # ---- 中间两列 ----
        mid = tk.Frame(wrap, bg=c["bg"])
        mid.pack(fill="both", expand=True)

        # 左列：地址与密钥
        left_col = tk.Frame(mid, bg=c["bg"])
        left_col.pack(side="left", fill="both", expand=True, padx=(0, 7))

        addr_card = tk.Frame(left_col, bg=c["card"], highlightbackground=c["line"],
                             highlightthickness=1)
        addr_card.pack(fill="x", pady=(0, 14))
        ab = tk.Frame(addr_card, bg=c["card"])
        ab.pack(fill="x", padx=20, pady=18)

        tk.Label(ab, text="访问地址", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(anchor="w")

        self.f_lan = th.CopyField(ab, self.theme, "局域网地址（其他电脑 / 手机用这个）",
                                  "—", width=44, on_copy=self._toast)
        self.f_lan.pack(fill="x", pady=(10, 8))

        self.f_local = th.CopyField(ab, self.theme, "本机地址（只在这台电脑上用）",
                                    "—", width=44, on_copy=self._toast)
        self.f_local.pack(fill="x", pady=(0, 8))

        self.f_panel = th.CopyField(ab, self.theme, "手机控制面板")
        self.f_panel.pack(fill="x", pady=(0, 0))

        # 密钥
        key_card = tk.Frame(left_col, bg=c["card"], highlightbackground=c["line"],
                            highlightthickness=1)
        key_card.pack(fill="x")
        kb = tk.Frame(key_card, bg=c["card"])
        kb.pack(fill="x", padx=20, pady=18)

        hdr = tk.Frame(kb, bg=c["card"])
        hdr.pack(fill="x")
        tk.Label(hdr, text="当前 API Key", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(side="left")
        self.key_role = tk.Label(hdr, text="", bg=c["card"], fg=c["accent"],
                                 font=(th.FONT_UI, 10))
        self.key_role.pack(side="left", padx=(8, 0))

        self.f_key = th.CopyField(kb, self.theme, "", "—", width=44,
                                  on_copy=self._toast)
        self.f_key.pack(fill="x", pady=(10, 8))

        btnrow = tk.Frame(kb, bg=c["card"])
        btnrow.pack(fill="x")
        ttk.Button(btnrow, text="新建密钥", style="Ghost.TButton",
                   command=self._new_key).pack(side="left")
        ttk.Button(btnrow, text="到密钥管理页", style="Ghost.TButton",
                   command=lambda: self.app._nav_to("keys")).pack(side="left", padx=(8, 0))

        tk.Label(kb, text="提示：其他设备调用时，把 Key 放在请求头 X-API-Key，"
                          "或直接写在链接里 ?key=xxx",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 10),
                 justify="left", wraplength=470).pack(anchor="w", pady=(10, 0))

        # 右列：二维码 + 快速统计（宽度自适应，但设置上限避免拉太宽）
        right_col = tk.Frame(mid, bg=c["bg"])
        right_col.pack(side="right", fill="both", padx=(7, 0))

        qr_card = tk.Frame(right_col, bg=c["card"], highlightbackground=c["line"],
                           highlightthickness=1)
        qr_card.pack(fill="x", pady=(0, 8))
        qb = tk.Frame(qr_card, bg=c["card"])
        qb.pack(fill="x", padx=12, pady=10)

        tk.Label(qb, text="手机扫码直达控制面板", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(anchor="w")

        self.qr_holder = tk.Frame(qb, bg=c["card"], height=156)
        self.qr_holder.pack(fill="both", expand=True, pady=(6, 4))
        self.qr_holder.pack_propagate(False)
        # 窗口尺寸变化后按新的可用空间重画二维码
        self.qr_holder.bind("<Configure>", self._on_qr_resize)
        self.qr_lbl = tk.Label(self.qr_holder, text="启动服务后显示二维码",
                               bg=c["card"], fg=c["dim"],
                               font=(th.FONT_UI, 10))
        self.qr_lbl.pack(expand=True)

        tk.Label(qb, text="手机需与本机连同一个 wifi", bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")

        # 今日统计
        stat_card = tk.Frame(right_col, bg=c["card"], highlightbackground=c["line"],
                             highlightthickness=1)
        stat_card.pack(fill="both", expand=True)
        sb = tk.Frame(stat_card, bg=c["card"])
        sb.pack(fill="both", expand=True, padx=12, pady=10)

        tk.Label(sb, text="今日概况", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(anchor="w")

        grid = tk.Frame(sb, bg=c["card"])
        grid.pack(fill="x", pady=(8, 0))

        self.m_today = self._metric(grid, "调用次数", "0", c["accent"])
        self.m_ok = self._metric(grid, "成功", "0", c["ok"])
        self.m_fail = self._metric(grid, "失败", "0", c["err"])
        self.m_tools = self._metric(grid, "启用工具", "0", c["dim"])

        # 最近调用：给足空间但不无限撑高，超出滚动
        recent_box = tk.Frame(sb, bg=c["card"])
        recent_box.pack(fill="both", expand=True, pady=(8, 0))

        tk.Label(recent_box, text="最近调用", bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w", pady=(0, 4))

        text_wrap = tk.Frame(recent_box, bg=c["card2"], highlightthickness=1,
                             highlightbackground=c["line"])
        text_wrap.pack(fill="both", expand=True)

        self.recent = tk.Text(text_wrap, height=4, bg=c["card2"], fg=c["dim"],
                              relief="flat", bd=0, font=(th.FONT_MONO, 9),
                              wrap="none", padx=6, pady=6,
                              highlightthickness=0)
        rsb = ttk.Scrollbar(text_wrap, orient="vertical", command=self.recent.yview)
        self.recent.configure(yscrollcommand=rsb.set)
        rsb.pack(side="right", fill="y")
        self.recent.pack(side="left", fill="both", expand=True)
        self.recent.config(state="disabled")

        # 底部：网卡信息
        self.netinfo_lbl = tk.Label(wrap, text="", bg=c["bg"], fg=c["dim"],
                                    font=(th.FONT_UI, 10), anchor="w")
        self.netinfo_lbl.pack(fill="x", pady=(8, 0))

        self.refresh()

    def _metric(self, parent, title, value, color) -> tk.Label:
        c = self.theme.c
        box = tk.Frame(parent, bg=c["card"])
        box.pack(fill="x", pady=3)
        tk.Label(box, text=title, bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10), width=9, anchor="w").pack(side="left")
        lbl = tk.Label(box, text=value, bg=c["card"], fg=color,
                       font=(th.FONT_MONO, 12, "bold"))
        lbl.pack(side="right")
        return lbl

    # ------------------------------------------------ 逻辑

    def start_service(self) -> tuple[bool, str]:
        port = int(self.store.get_setting("port", 8000))
        bind_lan = bool(self.store.get_setting("bind_lan", True))
        ok, msg = self.manager.start(port, bind_lan)
        if ok:
            self.app.set_service_state(True, self.manager.port)
        self.refresh()
        return ok, msg

    def _toggle(self) -> None:
        if self.manager.running:
            ok, msg = self.manager.stop()
            self.app.set_service_state(False)
        else:
            ok, msg = self.start_service()
            if not ok:
                messagebox.showerror("启动失败", msg, parent=self)
                return
        self.refresh()

    def _new_key(self) -> None:
        from ..store import Store as S
        self.store.save_key({
            "name": "临时密钥",
            "role": "guest",
            "value": S.new_key_value(),
        })
        self.refresh()
        self._toast("已新建一个访客密钥，可在密钥管理页调整")

    def _copy_example(self) -> None:
        port = self.manager.port if self.manager.running else \
            self.store.get_setting("port", 8000)
        ip = netinfo.primary_ip()
        tools = self.store.list_tools(only_enabled=True)
        slug = tools[0]["slug"] if tools else "hello"
        key = self.f_key.get()
        url = f"http://{ip}:{port}/api/tool/{slug}?key={key}"
        self.clipboard_clear()
        self.clipboard_append(url)
        self._toast("调用示例已复制到剪贴板")

    def _toast(self, msg: str = "已复制") -> None:
        try:
            self.app.side_text.configure(text=msg)
            self.app.after(1800, lambda: self.app.set_service_state(
                self.manager.running, self.manager.port))
        except Exception:
            pass

    # ------------------------------------------------ 刷新

    def on_show(self) -> None:
        self.refresh()
        # 布局完成后容器尺寸才是真实值，此时按实际可用空间重画一次二维码
        self.after(120, self._redraw_qr_after_layout)

    def _redraw_qr_after_layout(self) -> None:
        try:
            if not self.winfo_exists():
                return
            running = self.manager.running
            port = self.manager.port if running else int(
                self.store.get_setting("port", 8000))
            ip = netinfo.primary_ip()
            url = f"http://{ip}:{port}/dashboard" if running else ""
            self._render_qr(url)
        except Exception:
            pass

    def _on_qr_resize(self, event) -> None:
        """容器尺寸变了就重画，避免二维码被裁或留大片空白。"""
        size = (event.width, event.height)
        if getattr(self, "_qr_size", None) == size:
            return
        self._qr_size = size
        if getattr(self, "_qr_job", None):
            try:
                self.after_cancel(self._qr_job)
            except Exception:
                pass
        self._qr_job = self.after(150, self._redraw_qr_after_layout)

    def refresh(self) -> None:
        c = self.theme.c
        settings = self.store.all_settings()
        # 运行中要以真正监听的端口为准：设置里改了端口但没重启时，
        # 显示的地址必须还是当前能连上的那个
        running = self.manager.running
        port = self.manager.port if running else int(settings.get("port", 8000))
        bind_lan = bool(settings.get("bind_lan", True))

        # 状态
        if running:
            self.state_dot.configure(fg=c["ok"])
            scope = "局域网可访问" if bind_lan else "仅本机可访问"
            self.state_lbl.configure(text=f"服务运行中 · 端口 {self.manager.port}")
            self.state_hint.configure(text=scope)
            self.btn_start.configure(text="停止服务", style="Danger.TButton")
        else:
            self.state_dot.configure(fg=c["dim"])
            self.state_lbl.configure(text="服务未启动")
            self.state_hint.configure(text="点右侧按钮开始监听")
            self.btn_start.configure(text="启动服务", style="Accent.TButton")
        self.app.set_service_state(running, self.manager.port if running else 0)

        # 地址
        ip = netinfo.primary_ip()
        lan = f"http://{ip}:{port}"
        self.f_lan.set(lan)
        self.f_local.set(f"http://127.0.0.1:{port}")
        self.f_panel.set(f"{lan}/dashboard")

        # 密钥（显示管理员那条）
        keys = self.store.list_keys()
        admin = next((k for k in keys if k["role"] == "admin" and k["enabled"]), None)
        show = admin or (keys[0] if keys else None)
        if show:
            self.f_key.set(show["value"])
            role_cn = {"admin": "管理员", "user": "普通", "guest": "访客"}.get(
                show.get("role"), "访客")
            self.key_role.configure(text=f"（{role_cn} · {show['name']}）")
        else:
            self.f_key.set("—")
            self.key_role.configure(text="（尚未创建）")

        # 统计
        st = self.store.stats()
        self.m_today.configure(text=st["today"])
        self.m_ok.configure(text=st["today_ok"])
        self.m_fail.configure(text=st["today_fail"])
        self.m_tools.configure(text=len(self.store.list_tools(only_enabled=True)))

        # 最近调用
        logs = self.store.query_logs(limit=5)
        self.recent.config(state="normal")
        self.recent.delete("1.0", "end")
        if logs:
            for l in logs:
                mark = "✓" if l["ok"] else "✗"
                cls = "ok" if l["ok"] else "err"
                self.recent.insert("end", f"{mark} {l['ts'][11:]}  ")
                self.recent.insert("end", f"{l['tool'] or l['path'][:18]}", cls)
                self.recent.insert("end", f"  {l['ip']}\n")
            self.recent.tag_configure("ok", foreground=c["ok"])
            self.recent.tag_configure("err", foreground=c["err"])
        else:
            self.recent.insert("end", "暂无调用记录")
        self.recent.config(state="disabled")

        # 网卡
        ips = netinfo.local_ips(refresh=True)
        if ips:
            txt = " · ".join(f"{ip_}({name})" for ip_, name in ips)
            self.netinfo_lbl.configure(text=f"本机网卡：{txt}")
        else:
            self.netinfo_lbl.configure(text="未检测到局域网地址，请检查网络连接")

        # 二维码
        self._render_qr(lan + "/dashboard" if running else "")

    def _render_qr(self, url: str) -> None:
        if not url:
            self.qr_lbl.configure(image="", text="启动服务后显示二维码",
                                  font=(th.FONT_UI, 10), justify="center")
            self._qr_img = None
            return

        # 先看容器实际能给多大，再决定二维码画多大。
        # 只按宽度算会被容器高度裁掉，必须同时受高度约束。
        holder_w = self.qr_holder.winfo_width()
        holder_h = self.qr_holder.winfo_height()
        if holder_w <= 1:                      # 首次布局还没完成
            holder_w = 220
        if holder_h <= 1:
            holder_h = 130
        # 取宽高中较小者，留 4px 余量，保证整张图都露出来
        avail = max(60, min(holder_w, holder_h) - 4)

        try:
            from .. import qr as qr_mod
            matrix = qr_mod.make_matrix(url)
            n = len(matrix)
            border = 4                         # QR 标准静区，至少 4 个模块
            unit = n + border * 2              # scale=1 时的像素边长
            scale = max(1, avail // unit)

            if not hasattr(self, "_qr_path") or not self._qr_path:
                self._qr_path = os.path.join(
                    os.path.dirname(os.path.dirname(os.path.dirname(
                        os.path.abspath(__file__)))), "data", "qr.png")
            qr_mod.save_png(self._qr_path, matrix, scale=scale, border=border)

            img = tk.PhotoImage(file=self._qr_path)
            # 兜底：万一还是超出容器，按整数倍缩小
            if img.width() > holder_w - 2 or img.height() > holder_h - 2:
                f = max(2, -(-max(img.width(), img.height()) // max(1, avail)))
                img = img.subsample(f, f)
            self._qr_img = img
            self.qr_lbl.configure(image=img, text="")
        except Exception:
            self.qr_lbl.configure(
                image="",
                text="二维码生成失败\n请手动在手机浏览器输入：\n" +
                     url.replace("http://", ""),
                font=(th.FONT_MONO, 9), justify="left")
