# -*- coding: utf-8 -*-
"""page_stats.py —— 数据统计：数字卡片 + 柱状图 + 排行榜（纯 Canvas 绘制）。"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import theme as th


class StatsPage(tk.Frame):
    title_text = "数据统计"

    def __init__(self, master, app):
        self.app = app
        self.store = app.store
        self.theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])
        self._build()
        self.refresh()

    # ------------------------------------------------ 布局

    def _build(self) -> None:
        c = self.theme.c

        # 卡片行
        cards = tk.Frame(self, bg=c["bg"])
        cards.pack(fill="x", padx=14, pady=(6, 14))

        self.card_total = self._stat_card(cards, "累计调用", "0", "accent")
        self.card_today = self._stat_card(cards, "今日调用", "0", "accent")
        self.card_ok = self._stat_card(cards, "今日成功", "0", "ok")
        self.card_fail = self._stat_card(cards, "今日失败", "0", "err")
        self.card_tools = self._stat_card(cards, "启用工具", "0", "fg")
        self.card_keys = self._stat_card(cards, "密钥数量", "0", "fg")

        # 图表区
        charts = tk.Frame(self, bg=c["bg"])
        charts.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        # 左：7 日趋势
        left = tk.Frame(charts, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1)
        left.pack(side="left", fill="both", expand=True, padx=(0, 12))

        lh = tk.Frame(left, bg=c["card"])
        lh.pack(fill="x", padx=18, pady=(14, 4))
        tk.Label(lh, text="最近 7 天调用量", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(side="left")
        self.lbl_trend_sum = tk.Label(lh, text="", bg=c["card"], fg=c["dim"],
                                      font=(th.FONT_UI, 10))
        self.lbl_trend_sum.pack(side="right")

        self.trend_canvas = tk.Canvas(left, bg=c["card"], highlightthickness=0,
                                      bd=0, height=230)
        self.trend_canvas.pack(fill="both", expand=True, padx=18, pady=(6, 16))
        self.trend_canvas.bind("<Configure>", lambda _e: self._draw_trend())

        # 右：排行榜
        right = tk.Frame(charts, bg=c["card"], highlightbackground=c["line"],
                         highlightthickness=1, width=300)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)

        rh = tk.Frame(right, bg=c["card"])
        rh.pack(fill="x", padx=18, pady=(14, 8))
        tk.Label(rh, text="今日工具排行", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 11, "bold")).pack(side="left")

        self.rank_canvas = tk.Canvas(right, bg=c["card"], highlightthickness=0,
                                     bd=0)
        self.rank_canvas.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        self.rank_canvas.bind("<Configure>", lambda _e: self._draw_rank())

        # 底部：来源
        bottom = tk.Frame(self, bg=c["bg"])
        bottom.pack(fill="x", padx=14, pady=(0, 12))

        ipc = tk.Frame(bottom, bg=c["card"], highlightbackground=c["line"],
                       highlightthickness=1)
        ipc.pack(side="left", fill="both", expand=True, padx=(0, 12))
        ih = tk.Frame(ipc, bg=c["card"])
        ih.pack(fill="x", padx=18, pady=(12, 4))
        tk.Label(ih, text="今日访问来源 IP", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        self.ip_canvas = tk.Canvas(ipc, bg=c["card"], highlightthickness=0,
                                   bd=0, height=120)
        self.ip_canvas.pack(fill="x", padx=18, pady=(2, 10))
        self.ip_canvas.bind("<Configure>", lambda _e: self._draw_ips())

        clc = tk.Frame(bottom, bg=c["card"], highlightbackground=c["line"],
                       highlightthickness=1)
        clc.pack(side="right", fill="both", expand=True)
        ch = tk.Frame(clc, bg=c["card"])
        ch.pack(fill="x", padx=18, pady=(12, 4))
        tk.Label(ch, text="今日客户端类型", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        self.cl_canvas = tk.Canvas(clc, bg=c["card"], highlightthickness=0,
                                   bd=0, height=120)
        self.cl_canvas.pack(fill="x", padx=18, pady=(2, 10))
        self.cl_canvas.bind("<Configure>", lambda _e: self._draw_clients())

        self._data = None

    def _stat_card(self, parent, title, value, color_key) -> th.StatCard:
        card = th.StatCard(parent, self.theme, title, value, color_key)
        card.pack(side="left", fill="x", expand=True, padx=(0, 10))
        return card

    # ------------------------------------------------ 刷新

    def refresh(self) -> None:
        st = self.store.stats()
        self._data = st

        self.card_total.set(st["total"])
        self.card_today.set(st["today"])
        self.card_ok.set(st["today_ok"])
        self.card_fail.set(st["today_fail"])
        self.card_tools.set(len(self.store.list_tools(only_enabled=True)))
        self.card_keys.set(len(self.store.list_keys()))

        total7 = sum(v for _d, v in st["trend"])
        self.lbl_trend_sum.configure(text=f"7 天合计 {total7} 次")

        self._draw_trend()
        self._draw_rank()
        self._draw_ips()
        self._draw_clients()

    def on_show(self) -> None:
        self.refresh()

    # ------------------------------------------------ 绘���

    def _draw_trend(self) -> None:
        cv = self.trend_canvas
        cv.delete("all")
        if not self._data:
            return
        c = self.theme.c
        trend = self._data["trend"]

        w = cv.winfo_width() or 600
        h = cv.winfo_height() or 230
        pad_l, pad_r, pad_t, pad_b = 40, 16, 18, 34
        plot_w = max(60, w - pad_l - pad_r)
        plot_h = max(40, h - pad_t - pad_b)

        max_v = max([v for _d, v in trend] + [1])
        # 取整刻度
        step = max(1, (max_v + 4) // 5)
        top = step * 5 if max_v > 0 else 5

        # 网格 + Y 轴刻度
        for i in range(6):
            y = pad_t + plot_h - plot_h * i / 5
            cv.create_line(pad_l, y, pad_l + plot_w, y,
                           fill=c["line"], width=1)
            cv.create_text(pad_l - 8, y, text=str(int(top * i / 5)),
                           anchor="e", fill=c["dim"],
                           font=(th.FONT_UI, 10))

        n = len(trend)
        bw = plot_w / max(n, 1)
        bar_w = min(46, bw * 0.52)

        for i, (day, val) in enumerate(trend):
            cx = pad_l + bw * (i + 0.5)
            bh = plot_h * (val / top) if top else 0
            y0 = pad_t + plot_h - bh

            if bh > 0.5:
                # 渐变感：用两层矩形模拟
                cv.create_rectangle(cx - bar_w / 2, y0, cx + bar_w / 2,
                                    pad_t + plot_h, fill=c["accent"],
                                    outline="")
                cv.create_rectangle(cx - bar_w / 2, y0,
                                    cx - bar_w / 2 + bar_w * 0.35,
                                    pad_t + plot_h, fill=c["sel"],
                                    outline="")
            else:
                cv.create_line(cx - bar_w / 2, pad_t + plot_h - 1,
                               cx + bar_w / 2, pad_t + plot_h - 1,
                               fill=c["line"], width=2)

            if val > 0:
                cv.create_text(cx, y0 - 9, text=str(val), fill=c["fg"],
                               font=(th.FONT_UI, 10, "bold"))

            cv.create_text(cx, pad_t + plot_h + 14, text=day, fill=c["dim"],
                           font=(th.FONT_UI, 10))

    def _draw_rank(self) -> None:
        cv = self.rank_canvas
        cv.delete("all")
        if not self._data:
            return
        c = self.theme.c
        rows = self._data["top_tools"]

        w = cv.winfo_width() or 340
        if not rows:
            cv.create_text(w / 2, 60, text="今天还没有调用记录",
                           fill=c["dim"], font=(th.FONT_UI, 10))
            return

        max_v = max(v for _t, v in rows) or 1
        y = 6
        for i, (name, val) in enumerate(rows):
            # 名次
            color = [c["warn"], c["dim"], c["warn"]][i] if i < 3 else c["dim"]
            cv.create_text(12, y + 11, text=f"{i + 1}", anchor="center",
                           fill=color, font=(th.FONT_MONO, 10, "bold"))
            cv.create_text(30, y + 11, text=(name[:16] or "-"), anchor="w",
                           fill=c["fg"], font=(th.FONT_UI, 10))
            cv.create_text(w - 8, y + 11, text=str(val), anchor="e",
                           fill=c["accent"], font=(th.FONT_MONO, 10, "bold"))
            # 进度条
            bw = (w - 130) * (val / max_v)
            cv.create_rectangle(30, y + 20, w - 8, y + 24,
                                fill=c["card2"], outline="")
            cv.create_rectangle(30, y + 20, 30 + max(3, bw), y + 24,
                                fill=c["accent"], outline="")
            y += 38

    def _draw_ips(self) -> None:
        cv = self.ip_canvas
        cv.delete("all")
        if not self._data:
            return
        c = self.theme.c
        rows = self._data["top_ips"]
        w = cv.winfo_width() or 400

        if not rows:
            cv.create_text(w / 2, 40, text="暂无数据", fill=c["dim"],
                           font=(th.FONT_UI, 10))
            return

        max_v = max(v for _i, v in rows) or 1
        y = 4
        for ip, val in rows[:4]:
            cv.create_text(6, y + 10, text=ip, anchor="w", fill=c["fg"],
                           font=(th.FONT_MONO, 10))
            cv.create_text(w - 8, y + 10, text=f"{val} 次", anchor="e",
                           fill=c["dim"], font=(th.FONT_UI, 10))
            bw = (w - 110) * (val / max_v)
            cv.create_rectangle(100, y + 5, 100 + max(2, bw), y + 15,
                                fill=c["ok"], outline="")
            y += 27

    def _draw_clients(self) -> None:
        cv = self.cl_canvas
        cv.delete("all")
        if not self._data:
            return
        c = self.theme.c
        rows = self._data["clients"]
        w = cv.winfo_width() or 400

        if not rows:
            cv.create_text(w / 2, 40, text="暂无数据", fill=c["dim"],
                           font=(th.FONT_UI, 10))
            return

        total = sum(v for _n, v in rows) or 1
        y = 4
        for name, val in rows[:4]:
            pct = val / total * 100
            cv.create_text(6, y + 10, text=name[:20], anchor="w", fill=c["fg"],
                           font=(th.FONT_UI, 10))
            cv.create_text(w - 8, y + 10, text=f"{val} ({pct:.0f}%)", anchor="e",
                           fill=c["dim"], font=(th.FONT_UI, 10))
            bw = (w - 160) * (val / total)
            cv.create_rectangle(120, y + 5, 120 + max(2, bw), y + 15,
                                fill=c["accent"], outline="")
            y += 27
