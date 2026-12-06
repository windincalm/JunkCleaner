# -*- coding: utf-8 -*-
"""R2 隐藏用例：Tk 界面的口径 / 卡死 / 线程规矩，以及 .pyw 的回退链。

    python tests\\test_hidden_r2_ui.py

原则同 tests/test_tk.py：真建窗口但不起 mainloop，弹窗全换成记录器。
"""

from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from junkcleaner import paths
from junkcleaner.core import catalog, plain
from junkcleaner.core.executor import ExecuteReport
from junkcleaner.core.models import JunkItem, ScanReport
from junkcleaner.core.util import human_size
from junkcleaner.ui import app as app_mod
from junkcleaner.ui import api as api_mod

PASSED = 0
FAILED = 0


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


# ---------------------------------------------------------------- 替身

POPUPS = []          # 所有 messagebox 调用：(kind, title, message)


class Popups:
    def __init__(self):
        self.log = POPUPS

    def showinfo(self, title, message, **kw):
        POPUPS.append(("info", str(title), str(message)))
        return "ok"

    def showwarning(self, title, message, **kw):
        POPUPS.append(("warning", str(title), str(message)))
        return "ok"

    def showerror(self, title, message, **kw):
        POPUPS.append(("error", str(title), str(message)))
        return "ok"

    def asksaveasfilename(self, **kw):
        POPUPS.append(("save", "", ""))
        return ""


class FakeConfirm:
    """ConfirmDialog 替身：结果固定为 True，不弹窗。"""

    result = True

    def __init__(self, master, items, direct, note):
        self.items = list(items)
        self.direct = bool(direct)
        self.note = note


class FakeTextDialog:
    """TextDialog 替身：只记账 (title, [(line, tag), ...])。"""

    opened = []

    def __init__(self, master, title, content):
        self.title = str(title)
        self.content = content
        FakeTextDialog.opened.append(self)

    @property
    def text(self) -> str:
        if isinstance(self.content, str):
            return self.content
        return "\n".join(line for line, _tag in self.content)


class FakeSession:
    """ScanSession 替身：慢速跑到 cancelled，用来验"扫描中关窗口"。"""

    def __init__(self, ctx=None, probes=None, progress=None):
        self.scan_id = "fake0001"
        self._state = "running"

    def start(self):
        return self.scan_id

    def status(self):
        return {"state": self._state, "done": 0, "total": 8, "label": "造数据",
                "error": "", "result": None, "started_at": 1.0, "finished_at": 0.0}

    def wait(self, timeout=None):
        time.sleep(0.2)
        return self.status()

    def cancel(self):
        self._state = "cancelled"


# ---------------------------------------------------------------- 造数据

def truncate_parent_child():
    """temp 根下一个 6 MiB 文件：探针会给父项（truncate）+ 子项各一条。"""
    parent = JunkItem(
        id="temp:0001", path=r"C:\jc-fixture\temp", category="temp",
        category_label=catalog.label("temp"), safety="A", kind="dir", size=6291456,
        files=1, delete_mode="truncate",
    )
    child = JunkItem(
        id="temp:0002", path=r"C:\jc-fixture\temp\a.bin", category="temp",
        category_label=catalog.label("temp"), safety="A", kind="file", size=6291456,
        files=1, delete_mode="recycle", parent=r"C:\jc-fixture\temp",
    )
    report = ScanReport(items=[parent, child], started_at=1.0, finished_at=1.75)
    return report, [parent, child]


# ---------------------------------------------------------------- 用例

def test_summary_parity(app):
    print("\n[Tk 与 api 的汇总口径（父项 truncate + 子项）]")
    report, items = truncate_parent_child()
    summary = api_mod._summary_dict(items)
    disk = 6291456
    check("api 摘要按顶层去重（基线）", summary["total_size"] == disk,
          f'{summary["total_size"]} vs {disk}')

    app.report = report
    app.model.load(report.items)
    app.var_simple.set(False)
    app._populate()
    app._refresh_footer()
    app.update_idletasks()

    footer = app.stats_var.get()
    cat_text = app.tree.item("cat::temp", "text")
    scanned = getattr(report, "total_size", 0)
    print(f"       footer={footer!r}")
    print(f"       cat   ={cat_text!r}")
    print(f"       report.total_size={scanned} api={summary['total_size']} disk={disk}")

    check("报告级 total_size 与 api 摘要同口径", scanned == summary["total_size"],
          f"{scanned} vs {summary['total_size']}")
    check("Tk 底栏「清单共 … 项 / 体积」与 api 摘要同口径",
          human_size(summary['total_size']) in footer,
          f"footer 里找不到 {human_size(summary['total_size'])}")
    check("Tk 分类节点体积与 api 分类口径同口径",
          human_size(summary['categories'][0]['size']) in cat_text,
          f"{cat_text!r} 里找不到 {human_size(summary['categories'][0]['size'])}")

    # 简单模式：Web 首页大数字用 summary.safe_size，Tk 底栏用 sum(is_safe)
    app.var_simple.set(True)
    app._populate()
    app._refresh_footer()
    simple_footer = app.stats_var.get()
    print(f"       simple footer={simple_footer!r}")
    check("简单模式「可放心清」的体积与 api safe_size 同口径",
          human_size(summary["safe_size"]) in simple_footer,
          f"{simple_footer!r} 里找不到 {human_size(summary['safe_size'])}")
    app.var_simple.set(True)
    app._on_mode_change()


def test_clean_journal_failure_keeps_going(app):
    """建库失败 ≠ 清理作废：journal 传 None 继续跑，busy 保持到 clean_done。

    语义来自 20:23 的指令「记账失败不阻断业务」：
      _open_journal() 失败 → 弹「审计库不可用」、复位一次按钮 → 重新置 busy=True 继续清理
      → clean_done 后才复位 busy / 复原按钮。
    """
    print("\n[建库失败：不阻断清理，busy 保持到 clean_done]")
    report, items = truncate_parent_child()
    app.report = report
    app.model.load(report.items)
    app.var_simple.set(True)
    app._populate()
    app.model.set_selected("temp:0001", True)
    app._refresh_footer()

    saved_confirm = app_mod.ConfirmDialog
    saved_text = app_mod.TextDialog
    saved_ensure = paths.ensure_data_dir
    saved_wait = app.wait_window
    saved_session = app_mod.ScanSession
    POPUPS.clear()
    FakeTextDialog.opened.clear()
    raised = None
    app_mod.ConfirmDialog = FakeConfirm
    app_mod.TextDialog = FakeTextDialog
    app.wait_window = lambda *a, **k: None

    def boom():
        raise OSError("LocalAppData 只读")

    paths.ensure_data_dir = boom
    try:
        try:
            app._clean()
        except Exception as exc:  # noqa: BLE001 —— 回调里的异常先记下
            raised = exc
            traceback.print_exc()

        status = app.status_var.get()
        btn_state = str(app.btn_clean.cget("state"))
        btn_text = app.btn_clean.cget("text")
        popup_titles = [t for _k, t, _m in POPUPS]
        print(f"       raised={raised!r} busy={app.busy} btn={btn_state}/{btn_text!r}")
        print(f"       status={status!r}")
        print(f"       popups={popup_titles}")

        check("建库失败不抛到 Tk 回调（清理继续跑）", raised is None, repr(raised))
        check("建库失败后 busy 仍为 True（清理在跑）", app.busy is True, str(app.busy))
        check("状态栏写清「审计库不可用 / 不记账」",
              "审计库不可用" in status and "不记账" in status, status)
        check("弹出了「审计库不可用」的说明", "审计库不可用" in popup_titles, str(popup_titles))

        # 喂一条假的 clean_done（模拟 execute 跑完回主线程）
        app._on_clean_done(ExecuteReport(dry_run=False, started_at=1.0, finished_at=1.2))
        result_text = FakeTextDialog.opened[-1].text if FakeTextDialog.opened else ""
        print(f"       结果对话框={result_text[:160]!r}")
        check("结果对话框里写明未记账（不是「审计日志：…」）",
              "审计库不可用" in result_text and "未记账" in result_text, result_text[:160])
        check("clean_done 后 busy 复位、按钮回到 normal",
              app.busy is False and str(app.btn_clean.cget("state")) == "normal",
              f"busy={app.busy} btn={app.btn_clean.cget('state')}")

        # clean_done 之后必须能重新起扫描
        app_mod.ScanSession = FakeSession
        app._start_scan()
        check("clean_done 后「只读扫描」能被触发", app.scan_session is not None,
              f"scan_session={app.scan_session!r}（busy={app.busy}）")
        app._finish_scan("cancelled", {"result": None})
    finally:
        app_mod.ConfirmDialog = saved_confirm
        app_mod.TextDialog = saved_text
        paths.ensure_data_dir = saved_ensure
        app.wait_window = saved_wait
        app_mod.ScanSession = saved_session
    app.busy = False
    app.model.clear()
    app._refresh_footer()


def test_thread_discipline(app):
    print("\n[线程规矩：worker 不碰 Tk]")
    clean_src = inspect.getsource(app_mod.App._clean)
    scan_src = inspect.getsource(app_mod.App._start_scan)
    worker = clean_src.split("def worker()", 1)[1] if "def worker()" in clean_src else ""
    bad = [w for w in ("configure(", "self.tree", "self.detail", "messagebox", "self.after") if w in worker]
    print(f"       worker 里出现的 Tk 调用：{bad}")
    check("清理 worker 线程里没有任何 Tk 控件调用", not bad, str(bad))
    check("清理 worker 只往队列里塞结果", "self.queue.put" in worker)
    check("扫描的旁路线程跑的是 session.wait（不是 Tk 调用）",
          "threading.Thread(target=session.wait" in scan_src, scan_src[:200])

    # 扫描途中关窗口：不能抛 TclError
    saved = app_mod.ScanSession
    app_mod.ScanSession = FakeSession
    errors = []
    old_hook = app.report_callback_exception
    app.report_callback_exception = lambda exc, val, tb: errors.append((exc.__name__, str(val)))
    try:
        app._start_scan()
        for _ in range(6):
            app.update()
            time.sleep(0.05)
        app.destroy()
        app.update() if False else None
    except Exception as exc:  # noqa: BLE001
        errors.append((type(exc).__name__, str(exc)))
    finally:
        app_mod.ScanSession = saved
        app.report_callback_exception = old_hook
    print(f"       errors={errors}")
    check("扫描途中关窗口不抛异常（含 TclError）", not errors, str(errors))


def test_entry_fallback():
    print("\n[JunkCleaner.pyw：ensure_data_dir 抛异常时还能不能起 Tk]")
    loader = importlib.machinery.SourceFileLoader("jc_entry_pyw", os.path.join(ROOT, "JunkCleaner.pyw"))
    spec = importlib.util.spec_from_loader("jc_entry_pyw", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)

    saved_ensure = paths.ensure_data_dir
    called = {"tk": 0, "web": 0}

    def boom():
        raise OSError("LocalAppData 只读")

    paths.ensure_data_dir = boom
    mod._run_tk = lambda: called.__setitem__("tk", called["tk"] + 1)
    mod._try_webui = lambda: (called.__setitem__("web", called["web"] + 1), False)[1]
    try:
        mod.main()
    except Exception as exc:  # noqa: BLE001
        called["exc"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        paths.ensure_data_dir = saved_ensure
    print(f"       called={called}")
    check("ensure_data_dir 失败不拦启动", "exc" not in called, called.get("exc", ""))
    check("ensure_data_dir 失败后仍然进 Tk 界面", called["tk"] == 1, str(called))


def main() -> int:
    saved_messagebox, saved_filedialog = app_mod.messagebox, app_mod.filedialog
    popups = Popups()
    app_mod.messagebox = popups
    app_mod.filedialog = popups
    app = None
    try:
        app = app_mod.App()
        app.update_idletasks()
        test_summary_parity(app)
        test_clean_journal_failure_keeps_going(app)
        test_thread_discipline(app)     # 内部会 destroy(app)
        app = None
    finally:
        app_mod.messagebox = saved_messagebox
        app_mod.filedialog = saved_filedialog
        if app is not None:
            try:
                app.destroy()
            except Exception:
                pass
    test_entry_fallback()
    print(f"\n通过 {PASSED} / 失败 {FAILED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
