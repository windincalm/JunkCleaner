"""pywebview 宿主：把 junkcleaner/web/index.html 装进 WebView2 窗口。

界面换成 HTML，逻辑一行没动：窗口只负责显示，所有能力都经 Api（js_api）
转给 core/ 与 probes/。这个模块本身不碰扫描和删除。

回退责任在 JunkCleaner.pyw：这里的任何异常（pywebview 没装、WebView2
运行时缺失、index.html 不在）都会被抛出去，由入口决定换 Tk 界面。
"""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from typing import Optional, Sequence

from .. import paths

APP_TITLE = "JunkCleaner — 垃圾清单 · 只读扫描 · 逐项选择"
INDEX_FILE = "index.html"

WINDOW_WIDTH = 1180
WINDOW_HEIGHT = 820
MIN_WIDTH = 980
MIN_HEIGHT = 620
BACKGROUND = "#FFFFFF"

_WINDOW = None  # type: ignore[var-annotated]  # 窗口存活期内的引用


def index_path() -> str:
    return os.path.join(paths.WEB_DIR, INDEX_FILE)


def has_index() -> bool:
    try:
        return os.path.isfile(index_path())
    except OSError:
        return False


def pywebview_available() -> bool:
    """只判断 pywebview 能不能 import，不判断 WebView2 运行时是否健康。"""
    try:
        import webview  # noqa: F401, PLC0415
    except Exception:
        return False
    return True


def available() -> bool:
    """入口用：pywebview 可导入 且 前端入口文件存在，才算能用 Web UI。"""
    return pywebview_available() and has_index()


def _setup_dpi() -> None:
    """让窗口用真实像素坐标，避免高 DPI 下布局溢出（与 Tk 版同逻辑）。"""
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def error_log_path() -> str:
    return paths.WEBUI_ERROR_LOG


def log_error(stage: str, exc: BaseException) -> str:
    """把异常追加进 paths.WEBUI_ERROR_LOG，返回日志路径（写失败也不抛）。"""
    path = error_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        import datetime  # noqa: PLC0415

        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n===== {stamp} [{stage}] =====\n")
            fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except Exception:
        pass
    return path


def _debug_requested(argv: Optional[Sequence[str]] = None) -> bool:
    args = list(sys.argv[1:] if argv is None else argv)
    return "--debug" in args or "-d" in args


def main(debug: Optional[bool] = None, argv: Optional[Sequence[str]] = None) -> None:
    """启动 Web UI。pywebview 不可用时抛 ImportError，由入口回退 Tk。"""
    try:
        import webview  # noqa: PLC0415
    except Exception as exc:  # pragma: no cover —— 取决于运行环境
        raise ImportError(f"pywebview 不可用：{type(exc).__name__}: {exc}") from exc

    if debug is None:
        debug = _debug_requested(argv)

    _setup_dpi()

    index = index_path()
    if not os.path.isfile(index):
        raise FileNotFoundError(f"前端入口缺失：{index}")

    from .api import Api  # noqa: PLC0415 —— 放在 webview 之后，缺少依赖也不影响回退

    # 窗口对象留在模块级引用里，避免某些实现下窗口被回收
    global _WINDOW
    _WINDOW = webview.create_window(
        APP_TITLE,
        index,
        js_api=Api(),
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=(MIN_WIDTH, MIN_HEIGHT),
        resizable=True,
        background_color=BACKGROUND,
        text_select=False,
    )
    try:
        # http_server=True：用本地 HTTP 供页面，ES module / fetch 都不受 file:// 限制
        webview.start(debug=bool(debug), http_server=True)
    except TypeError:
        # 老版本 pywebview 不认 http_server，去掉再起一次
        webview.start(debug=bool(debug))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pragma: no cover
        log_error("__main__", exc)
        raise
