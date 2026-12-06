"""演示：打开界面 → 只读扫描 → 勾上零风险项（仅截图用，不清理）。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner.ui.app import App


def main() -> None:
    app = App()
    app.attributes("-topmost", True)
    if os.environ.get("DEMO_EXPERT") == "1":
        app.var_simple.set(False)
        app._on_mode_change()
    app.after(400, app._start_scan)

    def pick() -> None:
        app._select_safe_items()
        kids = app.tree.get_children("")
        if kids:
            app.tree.selection_set(kids[0])
            app.tree.see(kids[0])

    app.after(6000, pick)
    app.after(60000, app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
