# -*- coding: utf-8 -*-
"""
theme.py —— 外观与通用控件

设计原则：**纯系统默认**。

- 不切换 ttk 主题（保持 Windows 原生的 vista 外观）
- 不自定义配色，颜色全部交给系统色名解析
  （SystemButtonFace / SystemWindowText / SystemHighlight ...）
- 不使用第三方字体，正文用微软雅黑，等宽处用 Consolas
- 分区分组用经典 Tk 的 relief="groove" 边框，不做圆角、不做卡片阴影

对外接口保持不变，页面代码无需改动：
    theme.c           取当前色板字典
    theme["card"]     取单个颜色
    theme.switch()    兼容保留（已无实际作用）
    apply_theme()     应用（现在只校正 ttk 主题，不覆盖任何样式）
    Card / CopyField / StatCard  通用控件
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ---------------------------------------------------------------- 色板

# 全部使用 Tk 系统色名，由系统解析成当前主题（浅色/高对比/深色）下
# 对应的实际颜色。这样在 Windows 里切换系统主题时，程序会跟着变。
SYSTEM = {
    "bg":        "SystemButtonFace",     # 窗口底色（系统灰）
    "card":      "SystemButtonFace",     # 分组区域用同一个底
    "card2":     "SystemWindow",         # 输入框、表格的底（白）
    "line":      "System3dDarkShadow",   # 边框线
    "fg":        "SystemButtonText",     # 正文
    "dim":       "SystemGrayText",       # 次要说明
    "accent":    "SystemHighlight",      # 强调色（系统选中蓝）
    "accent_fg": "SystemHighlightText",  # 强调色上的文字
    "hover":     "SystemButtonFace",
    "sel":       "SystemHighlight",
    # 语义色：仅用于区分成功/失败/警告，保持朴素，不做调色
    "ok":        "#008000",
    "err":       "#c00000",
    "warn":      "#806000",
}


class Theme:
    """
    色板容器。

    曾经支持深色/浅色切换，现在统一按系统默认处理，
    保留 switch() 只是为了不让旧调用点报错。
    """

    def __init__(self, name: str = "system"):
        self.name = "system"
        self.c = SYSTEM

    def switch(self, name: str) -> None:
        # 只有一个"主题"，切换不做任何事
        self.name = "system"
        self.c = SYSTEM

    def __getitem__(self, key: str) -> str:
        return self.c.get(key, "SystemButtonText")


# ---------------------------------------------------------------- 字体

# 界面字体：微软雅黑（Win7 起为系统标配），比 Tk 默认的宋体清晰
FONT_UI = "Microsoft YaHei UI"
# 等宽字体：Consolas 显示 Key、网址、日志更整齐；中文会自动回退到雅黑
FONT_MONO = "Consolas"


def pick_font(root: tk.Misc, size: int = 9, bold: bool = False) -> tuple:
    """界面正文字体。size 为字号（正数=磅值）。"""
    return (FONT_UI, size, "bold" if bold else "normal")


def pick_mono(root: tk.Misc, size: int = 9) -> tuple:
    """等宽字体，用于 Key、网址、日志、数字。"""
    return (FONT_MONO, size)


# ---------------------------------------------------------------- 样式

def apply_theme(root: tk.Misc, theme: Theme) -> None:
    """
    校正 ttk 主题。

    不做任何自定义配置——所有 ttk 控件保持系统原生外观。
    只需确保我们没有被之前的代码切成 clam 之类的第三方主题。
    """
    style = ttk.Style(root)
    try:
        # Windows 上依次尝试原生主题；其他平台退回默认可用项
        for name in ("vista", "xpnative", "winnative", "aqua", "default"):
            if name in style.theme_names():
                style.theme_use(name)
                break
    except tk.TclError:
        pass

    # 表格行高稍作调整，保证中文不被裁切（这不是配色，是可用性问题）
    try:
        style.configure("Treeview", rowheight=22)
        style.configure("Treeview.Heading", padding=(4, 3))
    except tk.TclError:
        pass


# ---------------------------------------------------------------- 小部件

class Card(tk.Frame):
    """
    分组框。

    用经典 Tk 的 groove 边框圈出一块区域，颜色全部继承系统默认，
    不再做圆角、投影、高亮描边。
    """

    def __init__(self, master, theme: Theme, padding: int = 10, **kw):
        kw.setdefault("relief", "groove")
        kw.setdefault("bd", 1)
        super().__init__(master, **kw)
        self.theme = theme
        self.body = tk.Frame(self)
        self.body.pack(fill="both", expand=True, padx=padding, pady=padding)


class CopyField(tk.Frame):
    """只读文本框 + 复制按钮。全部用 Tk 默认外观。"""

    def __init__(self, master, theme: Theme, label: str, value: str = "",
                 mono: bool = True, width: int = 46, on_copy=None):
        super().__init__(master)
        self.theme = theme
        self._on_copy = on_copy

        if label:
            tk.Label(self, text=label, anchor="w",
                     font=pick_font(self, 8)).pack(fill="x")

        row = tk.Frame(self)
        row.pack(fill="x", pady=(2, 0))

        self.var = tk.StringVar(value=value)
        entry = tk.Entry(
            row, textvariable=self.var, state="readonly",
            font=pick_mono(self, 9) if mono else pick_font(self, 9),
            width=width,
        )
        entry.pack(side="left", fill="x", expand=True, padx=(0, 4))

        ttk.Button(row, text="复制", width=6,
                   command=self._copy).pack(side="left")

    def set(self, value: str) -> None:
        self.var.set(value)

    def get(self) -> str:
        return self.var.get()

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.var.get())
        self.update()
        if self._on_copy:
            self._on_copy(self.var.get())


class StatCard(tk.Frame):
    """统计数字小方块。groove 边框 + 默认字体，数字用等宽加粗。"""

    def __init__(self, master, theme: Theme, title: str, value: str = "0",
                 color_key: str = "fg"):
        super().__init__(master, relief="groove", bd=1)
        self.theme = theme
        inner = tk.Frame(self)
        inner.pack(fill="both", expand=True, padx=8, pady=5)

        tk.Label(inner, text=title, anchor="w",
                 font=pick_font(self, 8)).pack(fill="x")
        self.value_lbl = tk.Label(inner, text=value, anchor="w",
                                  font=pick_mono(self, 15),
                                  fg=theme[color_key])
        self.value_lbl.pack(fill="x")

    def set(self, value) -> None:
        self.value_lbl.config(text=str(value))
