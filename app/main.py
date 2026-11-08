# -*- coding: utf-8 -*-
"""main.py —— 程序入口。"""

from __future__ import annotations

import os
import sys
import traceback

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.gui.main_window import MainWindow          # noqa: E402
from app.server import ServerManager               # noqa: E402
from app.store import Store, seed_if_empty         # noqa: E402


def main() -> int:
    data_dir = os.path.join(BASE_DIR, "data")
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, "tools.db")

    store = Store(db_path)
    seed_if_empty(store)

    # 启动时清理过期日志
    try:
        keep = int(store.get_setting("log_keep_days", 30) or 0)
        if keep > 0:
            store.purge_old_logs(keep)
    except Exception:
        pass

    manager = ServerManager(store)

    win = MainWindow(store, manager)

    # 自动启动
    if store.get_setting("auto_start", False):
        ok, msg = manager.start()
        win.set_service_state(manager.running, manager.port)
        if not ok:
            from tkinter import messagebox
            messagebox.showwarning("自动启动失败", msg, parent=win)

    win.mainloop()

    # 退出时确保服务停止
    try:
        if manager.running:
            manager.stop()
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        # 崩溃时写日志并弹窗，方便用户反馈
        err = traceback.format_exc()
        try:
            with open(os.path.join(BASE_DIR, "data", "crash.log"),
                      "a", encoding="utf-8") as f:
                from datetime import datetime
                f.write(f"\n===== {datetime.now()} =====\n{err}\n")
        except Exception:
            pass
        try:
            import tkinter.messagebox as mb
            import tkinter as tk
            r = tk.Tk()
            r.withdraw()
            mb.showerror("程序启动失败",
                         "启动时出现错误，详细信息已写入 data/crash.log\n\n"
                         + err[-1200:])
        except Exception:
            print(err)
        sys.exit(1)
