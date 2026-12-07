"""JunkCleaner 启动入口（双击运行，无控制台窗口）。

两条路：
  有命令行参数 → 交给 cli.main(argv)，不开窗口（冻结成 exe 后靠这个在无界面环境自检）
  没有参数     → 优先走 pywebview（WebView2 里的 HTML 界面）；任一条件不满足就回落 Tk 界面：
                 import 失败 / pywebview 没装 / index.html 不在 / 运行期抛出任何异常。
出异常时把 traceback 追加进 paths.WEBUI_ERROR_LOG，用户看到的仍是能用的 Tk 窗口。
数据目录与日志路径只由 junkcleaner/paths.py 决定，入口不再自己拼 ROOT/data。

冻结（PyInstaller --noconsole）后进程没有控制台，sys.stdout / sys.stderr 是 None：
CLI 分支先把输出接回父控制台，接不上就落到 data\\cli-console.log，print 不至于把进程打崩。
"""

from __future__ import annotations

import datetime
import os
import sys
import traceback

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from junkcleaner import paths  # noqa: E402  —— 必须在 sys.path 补好之后

ERROR_LOG = paths.WEBUI_ERROR_LOG


def _say(text: str) -> None:
    """.pyw 由 pythonw.exe 启动时 sys.stdout 是 None，打印必须容错。"""
    try:
        if sys.stdout is not None:
            print(text)
    except Exception:
        pass


def _log_error(stage: str, exc: BaseException) -> None:
    """记录 webui 的失败原因，方便排查；日志写不进去也不影响回退。"""
    try:
        os.makedirs(os.path.dirname(ERROR_LOG), exist_ok=True)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with open(ERROR_LOG, "a", encoding="utf-8") as fh:
            fh.write(f"\n===== {stamp} [{stage}] =====\n")
            fh.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except Exception:
        pass


def _stdio_encoding() -> str:
    """接回控制台时用控制台自己的代码页，中文不乱码。"""
    try:
        import ctypes  # noqa: PLC0415

        cp = int(ctypes.windll.kernel32.GetConsoleOutputCP())
        if cp == 65001:
            return "utf-8"
        if cp:
            return f"cp{cp}"
    except Exception:
        pass
    return "utf-8"


def _attach_console() -> bool:
    """冻结后的 GUI 进程默认没有控制台：从 cmd / PowerShell 调起时借父进程那个。"""
    if sys.stdout is not None and sys.stderr is not None:
        return True
    try:
        import ctypes  # noqa: PLC0415

        if not ctypes.windll.kernel32.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            return False
        stream = open("CONOUT$", "w", encoding=_stdio_encoding(), errors="replace", buffering=1)
    except Exception:
        return False
    sys.stdout = stream
    sys.stderr = stream
    return True


def _cli_streams() -> None:
    """CLI 分支的输出兜底：父控制台 → data\\cli-console.log → 直接丢弃。"""
    if _attach_console():
        return
    try:
        os.makedirs(paths.DATA_DIR, exist_ok=True)
        log = os.path.join(paths.DATA_DIR, "cli-console.log")
        sys.stdout = open(log, "a", encoding="utf-8", buffering=1)
    except Exception:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stdout


def _report_exception(stage: str, exc: BaseException) -> None:
    """记日志 + 能打印就打印。冻结环境里写不进去也不能再抛，否则又是一个模态框。"""
    try:
        _log_error(stage, exc)
    except Exception:
        pass
    _say(f"[JunkCleaner] {stage} 失败：{type(exc).__name__}: {exc}")
    _say(f"[JunkCleaner] 详情已写入 {ERROR_LOG}")


def _safe_flush() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass


def _run_cli(argv) -> int:
    """有参数就是命令行调用：不开窗口，退出码原样交给调用方。

    异常在这里收口：冻结后的 exe 没有控制台，异常一旦冒到 PyInstaller 的 handler，
    用户看到的就是一个英文 "Unhandled exception" 模态框。哪怕只是路径不可写，
    也要落日志、返回 1，让调用方从退出码看出来。
    """
    try:
        _cli_streams()
        from cli import main as cli_main  # noqa: PLC0415 —— 只有 CLI 分支需要

        return int(cli_main(list(argv)) or 0)
    except SystemExit as exc:  # argparse 的 --help / 参数错误
        return int(exc.code or 0)
    except BaseException as exc:  # noqa: BLE001 —— 兜底：CLI 的任何错都不上抛
        _report_exception("cli", exc)
        return 1
    finally:
        _safe_flush()


def _try_webui() -> bool:
    """Web UI 启动并正常关闭 → True；条件不满足 → False（不抛）。"""
    from junkcleaner.ui import webui

    if not webui.available():
        _say("[JunkCleaner] Web UI 不可用（pywebview 或 web/index.html 缺失），回落 Tk。")
        return False
    webui.main()
    return True


def _run_tk() -> None:
    from junkcleaner.ui.app import main as tk_main

    tk_main()


def _ensure_data_dir() -> None:
    """启动前建好数据目录，顺便完成旧位置 journal.db 的一次性迁移；失败不拦启动。"""
    try:
        paths.ensure_data_dir()
    except Exception as exc:  # 目录建不出来只影响日志和审计库，界面照起
        _log_error("ensure-data-dir", exc)


def _run_gui() -> None:
    """无参数时的正常启动：建数据目录 → 自检前端 → Web UI，失败回落 Tk。"""
    _ensure_data_dir()
    # 从浏览器下载的 zip 解压出来，每个文件都带「来自 Internet」标记。
    # .NET 见到标记会把 Python.Runtime.dll 当受限程序集，依赖解析不到 → WebView2 起不来。
    # 这里先清一遍，用户就不用记着"右键解除锁定"这一步。
    try:
        removed = paths.strip_mark_of_the_web()
        if removed:
            _say(f"[JunkCleaner] 已清除 {removed} 个网络来源标记")
    except Exception:
        pass
    # 自检：前端没打进包时，WebView2 只会给一片白。这里先确认 index.html 在，
    # 不在就记日志、说清楚原因，然后走 Tk，不把空窗口摆给用户。
    web_ready = True
    try:
        paths.require_web_assets()
    except Exception as exc:
        _log_error("web-assets", exc)
        _say(f"[JunkCleaner] {exc}")
        web_ready = False

    if web_ready:
        try:
            if _try_webui():
                return
        except Exception as exc:  # 含 pywebview/WebView2 运行期崩溃
            path = ""
            try:
                from junkcleaner.ui import webui

                path = webui.log_error("startup", exc)
            except Exception:
                _log_error("startup", exc)
                path = ERROR_LOG
            _say(f"[JunkCleaner] Web UI 启动失败，回落 Tk。详情：{path}")
            _say("".join(traceback.format_exception_only(type(exc), exc)).strip())
    _run_tk()


def main() -> None:
    """入口总闸：CLI 和 GUI 的所有异常都在这里收口，绝不上抛到冻结层。

    冻结后的 exe 一旦把异常交给 PyInstaller 的顶层 handler，弹出来的就是英文
    "Unhandled exception" 模态框——用户既看不懂也关不掉。所以统一落日志 + 退出码。
    """
    argv = sys.argv[1:]
    if argv:
        sys.exit(_run_cli(argv))
    try:
        _run_gui()
    except Exception as exc:  # noqa: BLE001 —— WebView2 / Tk 都起不来时也要留痕
        _report_exception("fatal", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
