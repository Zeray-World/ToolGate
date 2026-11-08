# -*- coding: utf-8 -*-
"""page_logs.py —— 访问日志：实时列表 + 筛选 + 详情 + 导出。"""

from __future__ import annotations

import csv
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

from . import theme as th


COLUMNS = [
    ("ts", "时间", 138, "w"),
    ("ip", "来源 IP", 118, "w"),
    ("device", "设备名", 128, "w"),
    ("client", "客户端", 148, "w"),
    ("tool", "工具", 118, "w"),
    ("params", "参数", 190, "w"),
    ("status", "状态", 58, "center"),
    ("ms", "耗时", 62, "e"),
]


class LogsPage(tk.Frame):
    title_text = "访问日志"

    def __init__(self, master, app):
        self.app = app
        self.store = app.store
        self.theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])

        self._auto = tk.BooleanVar(value=True)
        self._last_id = 0
        self._paused = False

        self._build()
        self.refresh()
        self._auto_tick()

    # ------------------------------------------------ 布局

    def _build(self) -> None:
        c = self.theme.c

        # 筛选条
        bar = tk.Frame(self, bg=c["bg"])
        bar.pack(fill="x", padx=14, pady=(6, 8))

        tk.Label(bar, text="搜索", bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left")

        self.v_kw = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.v_kw, width=22)
        e.pack(side="left", padx=(6, 12))
        e.bind("<Return>", lambda _e: self.refresh())

        tk.Label(bar, text="工具", bg=c["bg"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left")
        self.v_tool = tk.StringVar(value="全部")
        self.cb_tool = ttk.Combobox(bar, textvariable=self.v_tool, width=16,
                                    state="readonly")
        self.cb_tool.pack(side="left", padx=(6, 12))
        self.cb_tool.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        self.v_result = tk.StringVar(value="全部")
        ttk.Combobox(bar, textvariable=self.v_result, width=8, state="readonly",
                     values=["全部", "成功", "失败"]).pack(side="left", padx=(0, 12))
        bar.winfo_children()[-1].bind("<<ComboboxSelected>>",
                                     lambda _e: self.refresh())

        ttk.Button(bar, text="查询", style="Accent.TButton",
                   command=self.refresh).pack(side="left")
        ttk.Button(bar, text="清空筛选", style="Ghost.TButton",
                   command=self._reset).pack(side="left", padx=(8, 0))

        # 右侧操作
        self.lbl_count = tk.Label(bar, text="", bg=c["bg"], fg=c["dim"],
                                  font=(th.FONT_UI, 10))
        self.lbl_count.pack(side="right", padx=(10, 0))

        ttk.Button(bar, text="导出 CSV", style="Ghost.TButton",
                   command=self._export).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text="清空日志", style="Ghost.TButton",
                   command=self._clear).pack(side="right", padx=(8, 0))
        tk.Checkbutton(bar, text="实时刷新", variable=self._auto,
                       bg=c["bg"], fg=c["dim"], selectcolor=c["card2"],
                       activebackground=c["bg"], activeforeground=c["fg"],
                       font=(th.FONT_UI, 10), bd=0,
                       highlightthickness=0).pack(side="right", padx=(0, 12))

        # 表格
        wrap = tk.Frame(self, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        style = ttk.Style(self)
        style.configure("Log.Treeview", rowheight=28,
                        font=(th.FONT_UI, 10))
        style.configure("Log.Treeview.Heading",
                        font=(th.FONT_UI, 10, "bold"))

        self.tree = ttk.Treeview(wrap, columns=[c0[0] for c0 in COLUMNS],
                                 show="headings", style="Log.Treeview")
        for key, title, width, anchor in COLUMNS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key in ("params", "client")))
        self.tree.pack(side="left", fill="both", expand=True)

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        vsb.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=vsb.set)

        self.tree.tag_configure("ok", foreground=self.theme["fg"])
        self.tree.tag_configure("fail", foreground=self.theme["err"])
        self.tree.tag_configure("deny", foreground=self.theme["warn"])
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        # 详情
        det = tk.Frame(self, bg=c["card"], highlightbackground=c["line"],
                       highlightthickness=1, height=118)
        det.pack(fill="x", padx=14, pady=(0, 12))
        det.pack_propagate(False)

        dh = tk.Frame(det, bg=c["card"])
        dh.pack(fill="x", padx=14, pady=(8, 2))
        tk.Label(dh, text="调用详情", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        self.lbl_detail_meta = tk.Label(dh, text="", bg=c["card"], fg=c["dim"],
                                        font=(th.FONT_UI, 10))
        self.lbl_detail_meta.pack(side="left", padx=(10, 0))

        self.txt_detail = tk.Text(det, height=4, bg=c["card"], fg=c["dim"],
                                  relief="flat", bd=0, font=(th.FONT_MONO, 10),
                                  wrap="word", padx=14, pady=0,
                                  highlightthickness=0)
        self.txt_detail.pack(fill="both", expand=True, padx=0, pady=(0, 8))
        self.txt_detail.insert("1.0", "选中一行查看完整参数与返回内容")
        self.txt_detail.config(state="disabled")

    # ------------------------------------------------ 数据

    def _tool_choices(self) -> list[str]:
        slugs = [t["slug"] for t in self.store.list_tools()]
        return ["全部"] + sorted(set(slugs))

    def refresh(self) -> None:
        self.cb_tool.configure(values=self._tool_choices())

        ok_only = None
        if self.v_result.get() == "成功":
            ok_only = True
        elif self.v_result.get() == "失败":
            ok_only = False

        tool = "" if self.v_tool.get() == "全部" else self.v_tool.get()
        logs = self.store.query_logs(
            limit=300, tool=tool, ok_only=ok_only, keyword=self.v_kw.get().strip())

        # 保留选中
        sel = self.tree.selection()
        sel_id = sel[0] if sel else None

        self.tree.delete(*self.tree.get_children())
        for l in logs:
            tag = "ok" if l["ok"] else ("deny" if l["status"] in (401, 403, 429) else "fail")
            mark = "✓" if l["ok"] else ("⊘" if tag == "deny" else "✗")
            self.tree.insert(
                "", "end", iid=str(l["id"]),
                values=(
                    l["ts"], l["ip"] or "-", l["device"] or "-",
                    l["client"] or "-", l["tool"] or "-",
                    (l["params"] or "")[:60],
                    f"{mark} {l['status']}", f"{l['ms']} ms",
                ), tags=(tag,))

        self.lbl_count.configure(text=f"显示 {len(logs)} 条 / 共 {self.store.count_logs()} 条")

        # 恢复选中
        if sel_id and self.tree.exists(sel_id):
            self.tree.selection_set(sel_id)
            self.tree.see(sel_id)

    def _reset(self) -> None:
        self.v_kw.set("")
        self.v_tool.set("全部")
        self.v_result.set("全部")
        self.refresh()

    def _on_select(self, _evt=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        log_id = int(sel[0])
        rows = self.store.query_logs(limit=1, offset=0)
        # 直接按 id 查一次
        with self.store._lock, self.store._conn() as conn:
            row = conn.execute("SELECT * FROM logs WHERE id=?", (log_id,)).fetchone()
        if not row:
            return
        d = dict(row)

        self.lbl_detail_meta.configure(
            text=f"{d['ts']} · {d['ip']} · {d['method']} {d['path']} · "
                 f"{d['ms']}ms · HTTP {d['status']} · Key: {d['key_name'] or '无'}")

        parts = []
        parts.append(f"参数：{d['params'] or '（无）'}")
        if d["result"]:
            parts.append(f"返回：{d['result']}")
        if d["error"]:
            parts.append(f"错误：{d['error']}")

        self.txt_detail.config(state="normal")
        self.txt_detail.delete("1.0", "end")
        self.txt_detail.insert("1.0", "\n".join(parts))
        self.txt_detail.config(state="disabled")

    # ------------------------------------------------ 自动刷新

    def _auto_tick(self) -> None:
        try:
            if self._auto.get() and self.current_page():
                total = self.store.count_logs()
                if total != self._last_id:
                    self._last_id = total
                    keep = self.tree.selection()
                    self.refresh()
                    if keep and self.tree.exists(keep[0]):
                        self.tree.selection_set(keep[0])
        except Exception:
            pass
        self.after(2500, self._auto_tick)

    def current_page(self) -> bool:
        try:
            return self.app.current == "logs" and self.winfo_ismapped()
        except Exception:
            return False

    # ------------------------------------------------ 导出 / 清空

    def _export(self) -> None:
        logs = self.store.query_logs(limit=100000)
        if not logs:
            messagebox.showinfo("没有数据", "当前没有日志可导出。", parent=self)
            return
        default = f"访问日志_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
        path = filedialog.asksaveasfilename(
            parent=self, title="导出日志", defaultextension=".csv",
            initialfile=default, filetypes=[("CSV 文件", "*.csv")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["时间", "来源IP", "设备名", "客户端", "方法", "路径",
                            "工具", "参数", "状态码", "结果", "返回内容", "错误",
                            "耗时ms", "使用的Key"])
                for l in logs:
                    w.writerow([l["ts"], l["ip"], l["device"], l["client"],
                                l["method"], l["path"], l["tool"], l["params"],
                                l["status"], "成功" if l["ok"] else "失败",
                                l["result"], l["error"], l["ms"], l["key_name"]])
            messagebox.showinfo("导出成功", f"已导出 {len(logs)} 条日志。\n\n{path}",
                                parent=self)
        except PermissionError:
            messagebox.showerror("导出失败",
                                 "文件被占用（可能正在 Excel 里打开）。\n关掉再试。",
                                 parent=self)
        except Exception as e:
            messagebox.showerror("导出失败", str(e), parent=self)

    def _clear(self) -> None:
        n = self.store.count_logs()
        if n == 0:
            messagebox.showinfo("没有日志", "日志已经是空的。", parent=self)
            return
        if not messagebox.askyesno(
                "确认清空",
                f"将删除全部 {n} 条日志，无法恢复。\n\n建议先导出 CSV 备份。继续吗？",
                parent=self):
            return
        self.store.clear_logs()
        self._last_id = 0        # 不清零的话，之后新增到同样条数时不再刷新
        self.refresh()
        # 日志已清空，详情区不能再留着刚删掉那条的内容
        self.lbl_detail_meta.configure(text="")
        self.txt_detail.config(state="normal")
        self.txt_detail.delete("1.0", "end")
        self.txt_detail.insert("1.0", "选中一行查看完整参数与返回内容")
        self.txt_detail.config(state="disabled")

    def on_show(self) -> None:
        self.refresh()