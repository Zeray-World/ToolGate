# -*- coding: utf-8 -*-
"""page_tools.py —— 工具管理：列表 + 新建/编辑 + 测试运行。"""

from __future__ import annotations

import json
import os
import tkinter as tk
from tkinter import messagebox, ttk

from .. import engine, netinfo
from ..store import ACTION_LABEL, ACTION_MIN_ROLE, ROLE_LABEL, ROLE_LEVEL
from . import theme as th


# 动作类型的大白话解释（显示在选择框下面）
ACTION_HINT = {
    "text": "调用后返回一段文字。适合做「查一下状态」「回个固定消息」这类事。",
    "json": "调用后返回一段 JSON 数据。适合给程序或 AI 当接口用。",
    "open": "在电脑上打开一个程序，接口立刻返回。适合开播放器、开游戏、开记事本。",
    "script": "在电脑上跑一个脚本，等它跑完，把它打印的内容返回。适合做备份、清理、批量处理。",
    "cmd": "直接执行一条系统命令。危险操作，需要管理员密钥，且要在设置里打开总开关。",
    "http": "把请求转发到另一个网址，把对方返回的内容原样带回。适合做中转。",
}

# 文本面板的标题（随动作变化）
BODY_TITLE = {
    "text": "要返回的文字",
    "json": "要返回的 JSON",
    "cmd": "要执行的命令",
    "http": "要转发到的网址",
}

HELP_BY_ACTION = {
    "text": "可以用 {{参数名}} 把调用方传来的值拼进去。\n"
            "内置变量：{{_time}} 当前时间、{{_date}} 日期、{{_host}} 主机名。",
    "json": "写一个 JSON，可用 {{参数名}} 占位。\n"
            "例：{\"msg\": \"你好 {{name}}\", \"time\": \"{{_time}}\"}",
    "open": "点上方「浏览…」选择程序即可，程序会在后台启动。",
    "script": "点上方「浏览…」选择脚本，脚本打印的内容会作为返回值。",
    "cmd": "命令按空格拆成参数执行，不经过 shell，不支持管道和重定向。\n"
           "需要管道请写成 .bat 文件，改用「运行脚本」。",
    "http": "填对方完整地址，可带 {{参数}}。\n"
            "例：http://192.168.1.50:8080/api/xxx?p={{name}}",
}


class ToolsPage(tk.Frame):
    title_text = "工具管理"

    def __init__(self, master, app):
        self.app = app
        self.store = app.store
        self.theme = app.theme
        c = self.theme.c
        super().__init__(master, bg=c["bg"])

        self.cur_id: str | None = None
        self._build()
        self.refresh()
        self._new()          # 默认展示一个可编辑的新建表单

    # ================================================ 布局

    def _build(self) -> None:
        c = self.theme.c

        # 顶部工具条
        bar = tk.Frame(self, bg=c["bg"])
        bar.pack(fill="x", padx=14, pady=(6, 12))

        ttk.Button(bar, text="＋ 新建工具", style="Accent.TButton",
                   command=self._new).pack(side="left")
        ttk.Button(bar, text="复制选中", style="Ghost.TButton",
                   command=self._duplicate).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="删除选中", style="Ghost.TButton",
                   command=self._delete).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="导入配置", style="Ghost.TButton",
                   command=self._import).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="导出配置", style="Ghost.TButton",
                   command=self._export).pack(side="left", padx=(8, 0))

        self.count_lbl = tk.Label(bar, text="", bg=c["bg"], fg=c["dim"],
                                  font=(th.FONT_UI, 10))
        self.count_lbl.pack(side="right")

        # 主体：左列表 + 右编辑
        body = tk.Frame(self, bg=c["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        # ---- 左：列表 ----
        left = tk.Frame(body, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1, width=205)
        left.pack(side="left", fill="y", padx=(0, 12))
        left.pack_propagate(False)

        lh = tk.Frame(left, bg=c["card"])
        lh.pack(fill="x", padx=14, pady=(13, 6))
        tk.Label(lh, text="工具列表", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")

        # 滚动列表
        self.list_canvas = tk.Canvas(left, bg=c["card"], highlightthickness=0, bd=0)
        self.list_canvas.pack(fill="both", expand=True, padx=(6, 0), pady=(0, 8))
        vsb = ttk.Scrollbar(left, orient="vertical", command=self.list_canvas.yview)
        vsb.place(relx=1.0, rely=0, relheight=1.0, anchor="ne")
        self.list_canvas.configure(yscrollcommand=vsb.set)

        self.list_inner = tk.Frame(self.list_canvas, bg=c["card"])
        self._list_win = self.list_canvas.create_window(
            (0, 0), window=self.list_inner, anchor="nw")
        self.list_inner.bind(
            "<Configure>",
            lambda e: self.list_canvas.configure(scrollregion=self.list_canvas.bbox("all")))
        self.list_canvas.bind(
            "<Configure>",
            lambda e: self.list_canvas.itemconfig(self._list_win, width=e.width))
        self.list_canvas.bind_all("<MouseWheel>", self._on_wheel, add="+")

        # ---- 右：编辑器 ----
        right = tk.Frame(body, bg=c["bg"])
        right.pack(side="left", fill="both", expand=True)

        self.editor = tk.Frame(right, bg=c["bg"])
        self.editor.pack(fill="both", expand=True)

        self._build_editor()

    def _build_editor(self) -> None:
        c = self.theme.c

        card = tk.Frame(self.editor, bg=c["card"], highlightbackground=c["line"],
                        highlightthickness=1)
        card.pack(fill="both", expand=True)

        head = tk.Frame(card, bg=c["card"])
        head.pack(fill="x", padx=18, pady=(14, 6))
        self.ed_title = tk.Label(head, text="新建工具", bg=c["card"], fg=c["fg"],
                                 font=(th.FONT_UI, 12, "bold"))
        self.ed_title.pack(side="left")
        self.ed_sub = tk.Label(head, text="", bg=c["card"], fg=c["dim"],
                               font=(th.FONT_MONO, 10))
        self.ed_sub.pack(side="left", padx=(10, 0))

        tk.Frame(card, bg=c["line"], height=1).pack(fill="x", padx=18)

        # --- 底部按钮：先 pack 到底部，保证窗口再小也看得见 ---
        footer = tk.Frame(card, bg=c["card"])
        footer.pack(side="bottom", fill="x", padx=18, pady=(4, 10))

        tk.Frame(card, bg=c["line"], height=1).pack(side="bottom", fill="x", padx=18)

        self.test_result = tk.Label(footer, text="", bg=c["card"], fg=c["dim"],
                                    font=(th.FONT_UI, 9), anchor="w",
                                    justify="left", wraplength=430)
        self.test_result.pack(side="left", fill="x", expand=True)

        ttk.Button(footer, text="测试运行", style="Ghost.TButton",
                   command=self._test).pack(side="right", padx=(8, 0))
        ttk.Button(footer, text="保存", style="Accent.TButton",
                   command=self._save).pack(side="right")

        # 可滚动表单
        canvas = tk.Canvas(card, bg=c["card"], highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True, padx=(6, 0), pady=(6, 0))
        vsb = ttk.Scrollbar(card, orient="vertical", command=canvas.yview)
        vsb.place(relx=1.0, rely=0, relheight=1.0, anchor="ne")
        canvas.configure(yscrollcommand=vsb.set)
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")
                        if str(e.widget).startswith(str(canvas)) else None, add="+")

        form = tk.Frame(canvas, bg=c["card"])
        win = canvas.create_window((0, 0), window=form, anchor="nw")
        form.bind("<Configure>",
                  lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(win, width=e.width))

        pad = 18

        # --- 第一行：名称 ---
        r1 = tk.Frame(form, bg=c["card"])
        r1.pack(fill="x", padx=pad, pady=(10, 0))

        self.v_name = tk.StringVar()
        self._field(r1, "① 这个工具叫什么（随便起，中文也行）", self.v_name,
                    width=34, side="left")

        # --- 第二行：调用名 + 网址预览 ---
        r1b = tk.Frame(form, bg=c["card"])
        r1b.pack(fill="x", padx=pad, pady=(8, 0))

        slug_box = tk.Frame(r1b, bg=c["card"])
        slug_box.pack(side="left")
        head = tk.Frame(slug_box, bg=c["card"])
        head.pack(fill="x")
        tk.Label(head, text="② 网址里的名字（只能英文数字，不会填就点右边）",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left")
        ttk.Button(head, text="自动生成", style="Ghost.TButton",
                   command=self._auto_slug).pack(side="left", padx=(8, 0))

        self.v_slug = tk.StringVar()
        ttk.Entry(slug_box, textvariable=self.v_slug, width=34).pack(
            fill="x", pady=(2, 0))
        self.v_slug.trace_add("write", lambda *_: self._update_url_preview())

        # 网址预览：让小白一眼看到"这个工具最终长什么样"
        self.url_lbl = tk.Label(slug_box, text="", bg=c["card"], fg=c["accent"],
                                font=(th.FONT_MONO, 9), anchor="w")
        self.url_lbl.pack(fill="x", pady=(3, 0))

        # --- 第二行：方法 / 动作 / 权限 ---
        r2 = tk.Frame(form, bg=c["card"])
        r2.pack(fill="x", padx=pad, pady=(10, 0))

        self.v_method = tk.StringVar(value="GET")
        box = tk.Frame(r2, bg=c["card"])
        box.pack(side="left")
        tk.Label(box, text="请求方法", bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        ttk.Combobox(box, textvariable=self.v_method, values=["GET", "POST"],
                     state="readonly", width=8).pack()

        sp2 = tk.Frame(r2, bg=c["card"], width=16)
        sp2.pack(side="left")

        self.v_action = tk.StringVar(value="text")
        box2 = tk.Frame(r2, bg=c["card"])
        box2.pack(side="left")
        tk.Label(box2, text="③ 被调用时做什么", bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        self.action_combo = ttk.Combobox(
            box2, textvariable=self.v_action,
            values=[f"{k} · {v}" for k, v in ACTION_LABEL.items()],
            state="readonly", width=24)
        self.action_combo.pack()
        self.action_combo.bind("<<ComboboxSelected>>", self._on_action_change)

        sp3 = tk.Frame(r2, bg=c["card"], width=16)
        sp3.pack(side="left")

        self.v_role = tk.StringVar(value=ROLE_LABEL["guest"])
        box3 = tk.Frame(r2, bg=c["card"])
        box3.pack(side="left")
        tk.Label(box3, text="④ 谁可以调用", bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        self.role_combo = ttk.Combobox(
            box3, textvariable=self.v_role,
            values=[ROLE_LABEL["guest"], ROLE_LABEL["user"], ROLE_LABEL["admin"]],
            state="readonly", width=18)
        self.role_combo.pack()

        # 动作类型的白话解释，跟着选择实时变
        self.action_hint = tk.Label(form, text="", bg=c["card"], fg=c["dim"],
                                    font=(th.FONT_UI, 10), justify="left",
                                    anchor="w", wraplength=760)
        self.action_hint.pack(fill="x", padx=pad, pady=(4, 0))

        # --- 第三行：分组 / 启用 ---
        r3 = tk.Frame(form, bg=c["card"])
        r3.pack(fill="x", padx=pad, pady=(10, 0))

        self.v_group = tk.StringVar(value="默认")
        self._field(r3, "分组", self.v_group, width=18, side="left")

        self.v_enabled = tk.BooleanVar(value=True)
        chk = tk.Frame(r3, bg=c["card"])
        chk.pack(side="left", padx=(24, 0), pady=(14, 0))
        ttk.Checkbutton(chk, text="启用此工具", variable=self.v_enabled,
                        style="Card.TCheckbutton").pack()

        # --- 说明 ---
        r4 = tk.Frame(form, bg=c["card"])
        r4.pack(fill="x", padx=pad, pady=(10, 0))
        self.v_desc = tk.StringVar()
        self._field(r4, "工具说明（调用方能看到）", self.v_desc, width=74, side="left")

        # --- 动作内容：程序类 / 文本类两套面板，按动作类型切换 ---
        r5 = tk.Frame(form, bg=c["card"])
        r5.pack(fill="both", expand=True, padx=pad, pady=(10, 0))
        self.content_area = r5

        # ===== 面板 A：打开程序 / 运行脚本 =====
        self.panel_prog = tk.Frame(r5, bg=c["card"])

        prow = tk.Frame(self.panel_prog, bg=c["card"])
        prow.pack(fill="x")
        tk.Label(prow, text="程序或脚本", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        ttk.Button(prow, text="浏览… 选择程序", style="Ghost.TButton",
                   command=self._browse_program).pack(side="right")

        self.v_prog = tk.StringVar()
        ttk.Entry(self.panel_prog, textvariable=self.v_prog).pack(
            fill="x", pady=(4, 2))
        tk.Label(self.panel_prog,
                 text="点「浏览…」直接选一个 .exe / .py / .bat / .ps1，"
                      "也可以手动粘贴路径。",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 9),
                 anchor="w").pack(fill="x")

        # 返回方式
        ret = tk.Frame(self.panel_prog, bg=c["card"])
        ret.pack(fill="x", pady=(8, 0))
        tk.Label(ret, text="调用后返回什么", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(anchor="w")

        self.v_wait = tk.BooleanVar(value=False)
        ttk.Radiobutton(ret, text="① 立刻返回下面这句话（不等程序跑完，适合开程序）",
                        variable=self.v_wait, value=False,
                        command=self._on_return_mode).pack(anchor="w", pady=(3, 0))
        ttk.Radiobutton(ret, text="② 等程序跑完，把它打印的内容返回（适合跑脚本）",
                        variable=self.v_wait, value=True,
                        command=self._on_return_mode).pack(anchor="w")

        self.reply_box = tk.Frame(self.panel_prog, bg=c["card"])
        self.reply_box.pack(fill="x", pady=(6, 0))
        tk.Label(self.reply_box, text="返回给调用方的话（可用 {{参数名}} 占位）",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 9)).pack(anchor="w")
        self.v_reply = tk.StringVar()
        ttk.Entry(self.reply_box, textvariable=self.v_reply).pack(fill="x", pady=(2, 0))

        # 参数怎么传给程序
        argrow = tk.Frame(self.panel_prog, bg=c["card"])
        argrow.pack(fill="x", pady=(8, 0))
        self.argrow = argrow
        tk.Label(argrow, text="传给程序的参数", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        ttk.Button(argrow, text="把上面定义的参数填进来", style="Ghost.TButton",
                   command=self._fill_param_args).pack(side="right")

        self.v_args = tk.StringVar()
        ttk.Entry(self.panel_prog, textvariable=self.v_args).pack(
            fill="x", pady=(4, 2))
        tk.Label(self.panel_prog,
                 text="程序靠命令行参数接收用户输入。留空表示不传。\n"
                      "例子：{{file}} 会替换成调用方传来的 file；"
                      "写成 --name={{name}} 则是命名参数。",
                 bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 9),
                 justify="left", anchor="w").pack(fill="x")

        # ===== 面板 B：文本 / JSON / HTTP / 命令 =====
        self.panel_text = tk.Frame(r5, bg=c["card"])

        hdr = tk.Frame(self.panel_text, bg=c["card"])
        hdr.pack(fill="x")
        self.body_lbl = tk.Label(hdr, text="内容", bg=c["card"],
                                 fg=c["fg"], font=(th.FONT_UI, 10, "bold"))
        self.body_lbl.pack(side="left")
        self.body_hint = tk.Label(hdr, text="", bg=c["card"], fg=c["dim"],
                                  font=(th.FONT_UI, 9), justify="left",
                                  anchor="w", wraplength=620)
        self.body_hint.pack(side="left", padx=(10, 0))

        self.txt_body = tk.Text(
            self.panel_text, height=6, bg=c["card2"], fg=c["fg"],
            insertbackground=c["fg"], relief="flat", bd=0,
            font=(th.FONT_MONO, 10), wrap="word", padx=10, pady=8,
            highlightthickness=1, highlightbackground=c["line"],
            highlightcolor=c["accent"])
        self.txt_body.pack(fill="both", expand=True, pady=(6, 0))

        # --- 参数定义 ---
        r6 = tk.Frame(form, bg=c["card"])
        r6.pack(fill="both", expand=True, padx=pad, pady=(14, 18))

        ph = tk.Frame(r6, bg=c["card"])
        ph.pack(fill="x")
        tk.Label(ph, text="参数定义", bg=c["card"], fg=c["fg"],
                 font=(th.FONT_UI, 10, "bold")).pack(side="left")
        tk.Label(ph, text="⑤ 可留空。没有参数就是纯调用，点一下直接执行",
                 bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(side="left", padx=(10, 0))
        ttk.Button(ph, text="＋ 添加参数", style="Ghost.TButton",
                   command=self._add_param_row).pack(side="right")

        self.param_box = tk.Frame(r6, bg=c["card"])
        self.param_box.pack(fill="x", pady=(8, 0))

        # 参数为空时显示占位提示，避免用户对着空白发懵
        self.param_empty = tk.Label(
            self.param_box, text="（当前没有参数，这就是一个「纯调用」工具）",
            bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 9), anchor="w")
        self.param_empty.pack(fill="x", pady=(2, 0))

    def _refresh_param_hint(self) -> None:
        """
        有真实参数行就藏掉占位提示，没有就显示。

        注意只数带 _vars 的行：表头也是 param_box 的子控件，
        但它不是参数行，不能算进去。
        """
        try:
            rows = [w for w in self.param_box.winfo_children()
                    if getattr(w, "_vars", None) is not None]
            if rows:
                self.param_empty.pack_forget()
            else:
                self.param_empty.pack(fill="x", pady=(2, 0))
        except Exception:
            pass

    # ------------------------------------------------ 小工具

    def _field(self, parent, label, var, width=20, side="left"):
        c = self.theme.c
        box = tk.Frame(parent, bg=c["card"])
        box.pack(side=side)
        tk.Label(box, text=label, bg=c["card"], fg=c["dim"],
                 font=(th.FONT_UI, 10)).pack(anchor="w")
        e = ttk.Entry(box, textvariable=var, width=width)
        e.pack()
        return e

    def _on_wheel(self, event) -> None:
        try:
            w = event.widget
            if str(w).startswith(str(self.list_canvas)) or w is self.list_canvas:
                self.list_canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:
            pass

    def _on_action_change(self, _evt=None, raise_role=True) -> None:
        action = (self.v_action.get() or "").split(" · ")[0] or "text"
        prog_mode = action in ("open", "script")

        # 切换两套面板
        if prog_mode:
            self.panel_text.pack_forget()
            self.panel_prog.pack(fill="x")
            # 手动改动作类型时，返回方式也要跟着对齐，避免出现
            # “选了运行脚本、面板却还停在立刻返回”的矛盾状态
            self.v_wait.set(action == "script")
            self._on_return_mode_quiet()
        else:
            self.panel_prog.pack_forget()
            self.panel_text.pack(fill="both", expand=True)

        # 白话说明
        self.action_hint.configure(text=ACTION_HINT.get(action, ""))
        # 文本面板的标题和提示随动作变化
        if not prog_mode:
            self.body_lbl.configure(text=BODY_TITLE.get(action, "内容"))
            self.body_hint.configure(
                text=HELP_BY_ACTION.get(action, "").replace("\n", "  "))

        if not raise_role:
            return
        # 切换动作时自动抬升最低权限，避免保存后跑不通
        auto = ACTION_MIN_ROLE.get(action, "guest")
        if ROLE_LEVEL.get(self._role_key(), 1) < ROLE_LEVEL.get(auto, 1):
            self.v_role.set(ROLE_LABEL[auto])

    # ------------------------------------------------ 新增交互

    def _update_url_preview(self) -> None:
        try:
            slug = (self.v_slug.get() or "").strip() or "（未填）"
            port = int(self.store.get_setting("port", 8000))
            from .. import netinfo
            self.url_lbl.configure(
                text=f"→ http://{netinfo.primary_ip()}:{port}/api/tool/{slug}")
        except Exception:
            pass

    def _auto_slug(self) -> None:
        """按已有工具数量生成一个不冲突的英文名。"""
        existing = {t["slug"] for t in self.store.list_tools()}
        n = 1
        while f"tool{n}" in existing:
            n += 1
        self.v_slug.set(f"tool{n}")
        self._update_url_preview()

    def _browse_program(self) -> None:
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            parent=self, title="选择要运行的程序或脚本",
            filetypes=[
                ("程序和脚本", "*.exe *.py *.bat *.cmd *.ps1"),
                ("可执行文件", "*.exe"),
                ("Python 脚本", "*.py"),
                ("批处理", "*.bat *.cmd"),
                ("PowerShell", "*.ps1"),
                ("所有文件", "*.*"),
            ])
        if not path:
            return
        self.v_prog.set(path if " " not in path else f'"{path}"')

        # 根据扩展名给个合理的默认：脚本默认"等它跑完"，exe 默认"立刻返回"
        ext = os.path.splitext(path)[1].lower()
        if ext in (".py", ".ps1", ".bat", ".cmd"):
            self.v_wait.set(True)
            self.v_action.set(f"script · {ACTION_LABEL['script']}")
        else:
            self.v_wait.set(False)
            self.v_action.set(f"open · {ACTION_LABEL['open']}")
        self._on_return_mode()
        self._on_action_change()

    def _on_return_mode(self) -> None:
        """等输出 → script；立刻返回 → open；同时切换返回话术输入框。"""
        wait = bool(self.v_wait.get())
        if wait:
            self.v_action.set(f"script · {ACTION_LABEL['script']}")
        else:
            self.v_action.set(f"open · {ACTION_LABEL['open']}")
        self._on_return_mode_quiet()
        auto = ACTION_MIN_ROLE.get("open" if not wait else "script", "user")
        if ROLE_LEVEL.get(self._role_key(), 1) < ROLE_LEVEL.get(auto, 1):
            self.v_role.set(ROLE_LABEL[auto])

    def _on_return_mode_quiet(self) -> None:
        """
        按 v_wait 摆好「返回话术」输入框，但不改动作类型、不动权限。

        注意 re-pack 会把它挪到末尾，必须显式 before 参数区，
        否则顺序会变成「参数 → 返回话术」，读起来很别扭。
        """
        self.reply_box.pack_forget()
        if bool(self.v_wait.get()):
            return
        anchor = getattr(self, "argrow", None)
        if anchor is not None and anchor.winfo_exists():
            self.reply_box.pack(fill="x", pady=(6, 0), before=anchor)
        else:
            self.reply_box.pack(fill="x", pady=(6, 0))

    def _fill_param_args(self) -> None:
        """把已定义的参数按顺序拼成占位符，省得用户手打。"""
        names = [p.get("name", "").strip()
                 for p in self._collect_params() if p.get("name")]
        if not names:
            messagebox.showinfo(
                "还没有参数",
                "先在下面的「参数定义」里添加参数，再来点这个按钮。", parent=self)
            return
        placeholders = " ".join("{{%s}}" % n for n in names)
        cur = self.v_args.get().strip()
        self.v_args.set((cur + " " + placeholders).strip())
        self.test_result.configure(
            text="✓ 已按顺序填入参数占位符，程序会按这个顺序收到值",
            fg=self.theme["ok"])
        self.after(4000, lambda: self.test_result.configure(text=""))

    def _role_key(self) -> str:
        label = self.v_role.get()
        for k, v in ROLE_LABEL.items():
            if v == label:
                return k
        return "guest"

    # ================================================ 列表

    def _on_wheel_list(self, event) -> None:
        self.list_canvas.yview_scroll(int(-event.delta / 120), "units")

    def refresh(self) -> None:
        c = self.theme.c
        for w in self.list_inner.winfo_children():
            w.destroy()

        tools = self.store.list_tools()
        self.count_lbl.configure(
            text=f"共 {len(tools)} 个，启用 {sum(1 for t in tools if t['enabled'])} 个")

        if not tools:
            tk.Label(self.list_inner, text="还没有工具\n点左上角新建一个",
                     bg=c["card"], fg=c["dim"], font=(th.FONT_UI, 10),
                     justify="center").pack(pady=40)
            return

        last_group = None
        for t in tools:
            if t["group_name"] != last_group:
                last_group = t["group_name"]
                g = tk.Frame(self.list_inner, bg=c["card"])
                g.pack(fill="x", padx=10, pady=(10, 3))
                tk.Label(g, text=last_group, bg=c["card"], fg=c["dim"],
                         font=(th.FONT_UI, 10, "bold")).pack(anchor="w")

            sel = (t["id"] == self.cur_id)
            bg = c["card2"] if sel else c["card"]
            row = tk.Frame(self.list_inner, bg=bg, cursor="hand2")
            row.pack(fill="x", padx=6, pady=1)

            bar = tk.Frame(row, bg=c["accent"] if sel else bg, width=2)
            bar.pack(side="left", fill="y")

            inner = tk.Frame(row, bg=bg)
            inner.pack(side="left", fill="x", expand=True, padx=(9, 8), pady=7)

            line1 = tk.Frame(inner, bg=bg)
            line1.pack(fill="x")
            name_fg = c["fg"] if t["enabled"] else c["dim"]
            nm = tk.Label(line1, text=t["name"], bg=bg, fg=name_fg,
                          font=(th.FONT_UI, 10, "bold"), anchor="w")
            nm.pack(side="left")
            badge = None
            if not t["enabled"]:
                badge = tk.Label(line1, text="已停用", bg=bg, fg=c["warn"],
                                 font=(th.FONT_UI, 10))
                badge.pack(side="right")

            line2 = tk.Frame(inner, bg=bg)
            line2.pack(fill="x", pady=(1, 0))
            slug_lbl = tk.Label(line2, text=f"/{t['slug']}", bg=bg, fg=c["accent"],
                                font=(th.FONT_MONO, 10), anchor="w")
            slug_lbl.pack(side="left")
            role_cn = {"admin": "管理员", "user": "普通", "guest": "访客"}.get(
                t["min_role"], "访客")
            role_fg = {"admin": c["err"], "user": c["accent"]}.get(
                t["min_role"], c["ok"])
            role_lbl = tk.Label(line2, text=f" · {role_cn}", bg=bg, fg=role_fg,
                                font=(th.FONT_UI, 10))
            role_lbl.pack(side="left")

            # 行里每个可见控件都要能点中，否则点到 /slug 或权限标签就选不上
            clickable = [row, bar, inner, line1, nm, line2, slug_lbl, role_lbl]
            if badge is not None:
                clickable.append(badge)
            for w in clickable:
                w.bind("<Button-1>", lambda e, tid=t["id"]: self._select(tid))

            # 右键菜单
            row.bind("<Button-3>", lambda e, tid=t["id"]: self._ctx_menu(e, tid))

    def _ctx_menu(self, event, tid: str) -> None:
        c = self.theme.c
        m = tk.Menu(self, tearoff=0, bg=c["card"], fg=c["fg"],
                    activebackground=c["accent"], activeforeground=c["accent_fg"],
                    bd=0)
        t = self.store.get_tool_by_id(tid)
        if not t:
            return
        m.add_command(label="停用" if t["enabled"] else "启用",
                      command=lambda: self._ctx_toggle(tid, not t["enabled"]))
        m.add_command(label="复制", command=lambda: (self._select(tid), self._duplicate()))
        m.add_separator()
        m.add_command(label="删除", command=lambda: (self._select(tid), self._delete()))
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            m.grab_release()

    def _ctx_toggle(self, tid: str, enabled: bool) -> None:
        """右键启停后同步编辑器，否则下次保存会把旧状态写回去。"""
        self.store.toggle_tool(tid, enabled)
        self.refresh()
        if tid == self.cur_id:
            self._load(tid)

    def _select(self, tid: str) -> None:
        self.cur_id = tid
        self.refresh()
        self._load(tid)

    # ================================================ 编辑器载入

    def _new(self) -> None:
        self.cur_id = None
        self.refresh()
        self.ed_title.configure(text="新建工具")
        self.ed_sub.configure(text="")
        self.v_name.set("")
        self.v_slug.set("")
        self.v_method.set("GET")
        self.v_action.set(f"text · {ACTION_LABEL['text']}")
        self.v_role.set(ROLE_LABEL["guest"])
        self.v_group.set("默认")
        self.v_desc.set("")
        self.v_enabled.set(True)
        # 程序面板
        self.v_prog.set("")
        self.v_args.set("")
        self.v_reply.set("")
        self.v_wait.set(False)
        # 文本面板
        self.txt_body.delete("1.0", "end")
        self.txt_body.insert("1.0", "你好！这条消息来自局域网接口服务。\n"
                                    "当前时间：{{_time}}")
        for w in self.param_box.winfo_children():
            if w is not self.param_empty:
                w.destroy()
        self._param_hdr_shown = False
        # 新建默认不带参数：多数场景就是纯调用，需要时再点「＋ 添加参数」
        self._refresh_param_hint()
        self.test_result.configure(text="")
        self._on_action_change()
        self._auto_slug()
        self._update_url_preview()

    def _load(self, tid: str) -> None:
        t = self.store.get_tool_by_id(tid)
        if not t:
            return
        # 记住正在编辑谁，否则保存时的重名检查会把自己当成别人
        self.cur_id = tid
        self.ed_title.configure(text=t["name"])
        self.ed_sub.configure(text=f"/api/tool/{t['slug']}")
        self.v_name.set(t["name"])
        self.v_slug.set(t["slug"])
        self.v_method.set(t["method"])
        self.v_action.set(f"{t['action']} · {ACTION_LABEL.get(t['action'], t['action'])}")
        self.v_role.set(ROLE_LABEL.get(t["min_role"], ROLE_LABEL["guest"]))
        self.v_group.set(t["group_name"])
        self.v_desc.set(t["description"])
        self.v_enabled.set(t["enabled"])

        action = t["action"]
        if action in ("open", "script"):
            # 把 body 拆回「程序 + 参数」，让面板显示得干净
            prog, extra = engine.split_program(t.get("body", "") or "")
            self.v_prog.set(prog if " " not in prog else f'"{prog}"')
            # 含空格的参数重新拼回命令行时必须保留引号，否则保存后一个参数会被拆成多个
            import subprocess
            self.v_args.set(subprocess.list2cmdline(extra))
            self.v_reply.set(t.get("reply", "") or "")
            self.v_wait.set(action == "script")
        else:
            self.v_prog.set("")
            self.v_args.set("")
            self.v_reply.set("")
            self.v_wait.set(False)
            self.txt_body.delete("1.0", "end")
            self.txt_body.insert("1.0", t.get("body", "") or "")

        for w in self.param_box.winfo_children():
            if w is not self.param_empty:
                w.destroy()
        self._param_hdr_shown = False
        for p in t["params"]:
            if not isinstance(p, dict):
                continue
            self._add_param_row(
                name=p.get("name", ""), ptype=p.get("type", "text"),
                required=p.get("required", False),
                default=p.get("default", ""), desc=p.get("desc", ""),
                options=p.get("options", []))
        self._refresh_param_hint()
        self.test_result.configure(text="")
        self._on_action_change(raise_role=False)
        self._update_url_preview()

    # ================================================ 参数行

    def _add_param_row(self, name="", ptype="text", required=False,
                       default="", desc="", options=None) -> None:
        c = self.theme.c

        # 第一次加参数时，先显示一行列名，否则用户不知道这几个框填什么
        if not getattr(self, "_param_hdr_shown", False):
            hdr = tk.Frame(self.param_box)
            hdr.pack(fill="x", pady=(0, 2))
            specs = [("参数名", 10), ("类型", 10), ("必填", 4),
                     ("默认值", 8), ("说明", 0),
                     ("下拉选项（逗号分隔）", 9), ("", 3)]
            for text, w in specs:
                kw = {"text": text, "fg": c["dim"], "font": (th.FONT_UI, 10),
                      "anchor": "w"}
                if w:
                    kw["width"] = w
                else:
                    kw["width"] = 1
                lbl = tk.Label(hdr, **kw)
                if w == 0:
                    lbl.pack(side="left", fill="x", expand=True, padx=(0, 6))
                else:
                    lbl.pack(side="left", padx=(0, 6))
            self._param_hdr_shown = True

        row = tk.Frame(self.param_box)
        row.pack(fill="x", pady=1)

        inner = tk.Frame(row)
        inner.pack(fill="x", padx=2, pady=3)

        v_name = tk.StringVar(value=name)
        e1 = tk.Entry(inner, textvariable=v_name, width=13,
                      font=(th.FONT_MONO, 10))
        e1.pack(side="left", padx=(0, 6))

        v_type = tk.StringVar(value={"text": "文本 text", "number": "数字 number",
                                     "select": "下拉 select", "bool": "开关 bool"}.get(ptype, ptype))
        cb = ttk.Combobox(inner, textvariable=v_type, width=12, state="readonly",
                          values=["文本 text", "数字 number", "下拉 select", "开关 bool"])
        cb.pack(side="left", padx=(0, 6))

        v_req = tk.BooleanVar(value=bool(required))
        ttk.Checkbutton(inner, text="", variable=v_req,
                        style="Card.TCheckbutton").pack(side="left", padx=(0, 6))

        v_def = tk.StringVar(value=default)
        e2 = tk.Entry(inner, textvariable=v_def, width=11,
                      font=(th.FONT_UI, 10))
        e2.pack(side="left", padx=(0, 6))

        v_desc = tk.StringVar(value=desc)
        e3 = tk.Entry(inner, textvariable=v_desc, font=(th.FONT_UI, 10))
        e3.pack(side="left", fill="x", expand=True, padx=(0, 6))

        v_opts = tk.StringVar(
            value=",".join(options) if isinstance(options, (list, tuple)) else (options or ""))
        # 选项本身可能含逗号，记住原始值：用户没动就原样回写，避免被拆坏
        orig_opts = list(options) if isinstance(options, (list, tuple)) else None
        e4 = tk.Entry(inner, textvariable=v_opts, width=12,
                      font=(th.FONT_UI, 10))
        e4.pack(side="left", padx=(0, 6))

        ttk.Button(inner, text="删除", width=5,
                   command=lambda: (row.destroy(),
                                    self._refresh_param_hint())).pack(side="left")

        row._vars = (v_name, v_type, v_req, v_def, v_desc, v_opts)  # type: ignore
        row._orig_opts = orig_opts  # type: ignore
        self._refresh_param_hint()

    def _collect_params(self) -> list[dict]:
        out = []
        for row in self.param_box.winfo_children():
            vars_ = getattr(row, "_vars", None)
            if not vars_:
                continue
            v_name, v_type, v_req, v_def, v_desc, v_opts = vars_
            nm = v_name.get().strip()
            if not nm:
                continue
            ptype = v_type.get().split()[-1] if " " in v_type.get() else v_type.get()
            orig = getattr(row, "_orig_opts", None)
            if orig and ",".join(orig) == v_opts.get():
                opts = list(orig)       # 没改过，原样保留（含逗号的选项不被拆开）
            else:
                opts = [o.strip() for o in v_opts.get().split(",") if o.strip()]
            out.append({
                "name": nm, "type": ptype, "required": bool(v_req.get()),
                "default": v_def.get(), "desc": v_desc.get(), "options": opts,
            })
        return out

    # ================================================ 保存

    def _collect_tool(self) -> dict | None:
        name = self.v_name.get().strip()
        slug = self.v_slug.get().strip()
        if not name:
            messagebox.showwarning("还没起名字", "给这个工具起个名字，中文就行。",
                                   parent=self)
            return None
        if not slug:
            messagebox.showwarning("还差一个网址名",
                                   "点一下右边的「自动生成」就行。", parent=self)
            return None
        if not all(ch.isalnum() or ch in "_-" for ch in slug):
            messagebox.showwarning(
                "网址名只能用英文数字",
                "不能用中文、空格或符号。\n"
                "例如：hello、open_notepad、sys-info\n"
                "不想手动改就点「自动生成」。", parent=self)
            return None

        # 重名检查
        for t in self.store.list_tools():
            if t["slug"] == slug and t["id"] != self.cur_id:
                messagebox.showwarning(
                    "这个网址名被占用了",
                    f"/{slug} 已经有一个工具在用，换一个或点「自动生成」。",
                    parent=self)
                return None

        action = (self.v_action.get() or "").split(" · ")[0] or "text"
        reply = ""

        if action in ("open", "script"):
            prog = self.v_prog.get().strip()
            if not prog:
                messagebox.showwarning(
                    "还没选程序",
                    "点「浏览… 选择程序」挑一个程序或脚本。", parent=self)
                return None
            args = self.v_args.get().strip()
            body = f"{prog} {args}".strip() if args else prog
            if action == "open":
                reply = self.v_reply.get().strip()
        else:
            body = self.txt_body.get("1.0", "end-1c")

        if action == "json":
            try:
                json.loads(engine.render(body, engine.build_context(
                    {p["name"]: p.get("default", "") for p in self._collect_params()})))
            except json.JSONDecodeError:
                if not messagebox.askyesno(
                        "JSON 可能有误",
                        "返回内容不是合法 JSON（带 {{占位符}} 时可能误判）。\n"
                        "仍然保存吗？", parent=self):
                    return None
            except Exception:
                pass

        if action == "http" and not body.strip():
            messagebox.showwarning("还没填网址", "请填写要转发到的完整网址。",
                                   parent=self)
            return None

        return {
            "id": self.cur_id,
            "name": name,
            "slug": slug,
            "method": self.v_method.get(),
            "action": action,
            "body": body,
            "reply": reply,
            "params": self._collect_params(),
            "min_role": self._role_key(),
            "enabled": bool(self.v_enabled.get()),
            "description": self.v_desc.get().strip(),
            "group_name": self.v_group.get().strip() or "默认",
        }

    def _save(self) -> None:
        tool = self._collect_tool()
        if not tool:
            return
        try:
            tid = self.store.save_tool(tool)
        except Exception as e:
            messagebox.showerror("保存失败", str(e), parent=self)
            return
        self.cur_id = tid
        self.refresh()
        self._load(tid)
        self.test_result.configure(text="✓ 已保存", fg=self.theme["ok"])

    # ================================================ 测试

    def _test(self) -> None:
        tool = self._collect_tool()
        if not tool:
            return
        c = self.theme.c
        settings = self.store.all_settings()

        # 用默认参数模拟调用
        params = {p["name"]: p.get("default", "") for p in tool["params"]}
        # 必填但没默认值，让用户先填
        missing = [p["name"] for p in tool["params"]
                   if p.get("required") and not p.get("default")]
        if missing:
            self.test_result.configure(
                text=f"⚠ 测试前请给这些必填参数填个默认值：{', '.join(missing)}",
                fg=c["warn"])
            return

        ok, reason = engine.check_permission(tool, "admin", settings)
        if not ok:
            self.test_result.configure(text=f"✗ {reason}", fg=c["err"])
            return

        try:
            success, out, err = engine.execute(tool, params, settings)
        except Exception as e:
            self.test_result.configure(text=f"✗ 执行异常：{e}", fg=c["err"])
            return

        if success:
            preview = out if len(out) < 260 else out[:260] + " …"
            self.test_result.configure(text=f"✓ 返回：{preview}", fg=c["ok"])
        else:
            self.test_result.configure(text=f"✗ {err}"[:300], fg=c["err"])

    # ================================================ 增删

    def _duplicate(self) -> None:
        if not self.cur_id:
            messagebox.showinfo("提示", "先在左边选一个工具。", parent=self)
            return
        t = self.store.get_tool_by_id(self.cur_id)
        if not t:
            return
        base = t["slug"] + "_copy"
        slug = base
        i = 2
        exist = {x["slug"] for x in self.store.list_tools()}
        while slug in exist:
            slug = f"{base}{i}"
            i += 1
        t = dict(t)
        t.pop("id", None)
        t["name"] = t["name"] + " 副本"
        t["slug"] = slug
        tid = self.store.save_tool(t)
        self.cur_id = tid
        self.refresh()
        self._load(tid)

    def _delete(self) -> None:
        if not self.cur_id:
            messagebox.showinfo("提示", "先在左边选一个工具。", parent=self)
            return
        t = self.store.get_tool_by_id(self.cur_id)
        if not t:
            return
        if not messagebox.askyesno(
                "确认删除",
                f"确定删除工具「{t['name']}」吗？\n\n"
                f"删除后 /api/tool/{t['slug']} 将立即失效，其他设备再调用会返回 404。",
                parent=self):
            return
        self.store.delete_tool(self.cur_id)
        self.cur_id = None
        self.refresh()
        self._new()

    # ================================================ 导入导出

    def _export(self) -> None:
        from tkinter import filedialog
        import os
        from datetime import datetime
        data = self.store.export_config()
        default = f"工具配置_{datetime.now().strftime('%Y%m%d_%H%M')}.json"
        path = filedialog.asksaveasfilename(
            parent=self, title="导出配置", defaultextension=".json",
            initialfile=default,
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            messagebox.showinfo(
                "导出成功",
                f"已导出 {len(data['tools'])} 个工具、{len(data['keys'])} 个密钥。\n\n{path}",
                parent=self)
        except Exception as e:
            messagebox.showerror("导出失败", str(e), parent=self)

    def _import(self) -> None:
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            parent=self, title="导入配置",
            filetypes=[("JSON 文件", "*.json"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("读取失败", f"文件读不了或不是合法 JSON：\n{e}", parent=self)
            return
        if not isinstance(data, dict):
            messagebox.showerror(
                "格式不对",
                "配置文件的最外层应该是一个 JSON 对象（形如 {\"tools\": [...], "
                "\"keys\": [...]}）。", parent=self)
            return

        replace = messagebox.askyesno(
            "导入方式",
            "是否清空现有工具和密钥后再导入？\n\n"
            "是 = 完全替换（推荐换电脑时用）\n"
            "否 = 追加合并（同名会覆盖）", parent=self)

        try:
            n_tool, n_key = self.store.import_config(data, replace=replace)
        except Exception as e:
            messagebox.showerror("导入失败", f"配置文件格式不正确：\n{e}", parent=self)
            self.refresh()
            return
        self.cur_id = None
        self.refresh()
        self._new()
        messagebox.showinfo(
            "导入完成",
            f"成功导入 {n_tool} 个工具、{n_key} 个密钥。", parent=self)

    # ================================================ 生命周期

    def on_show(self) -> None:
        self.refresh()
