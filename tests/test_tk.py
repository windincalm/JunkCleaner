"""Tk 界面自检：控件齐不齐、路径常量有没有收口、空清单禁用态、假报告能不能灌进树。

原则：
1. 真建窗口（本机有桌面），但**不 mainloop()**，跑完 destroy()；
2. 任何 messagebox / filedialog / TextDialog 都换成记录器——弹窗会卡住测试；
3. 不断言像素，只断言行为与结构。

跑法：python tests\\test_tk.py
"""

from __future__ import annotations

import inspect
import os
import queue
import re
import sys
import time
import traceback
from typing import List, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner import paths
from junkcleaner.core import catalog
from junkcleaner.core.executor import ExecuteReport
from junkcleaner.core.models import ActionResult, JunkItem, ScanReport
from junkcleaner.core.util import human_size
from junkcleaner.ui import app as app_mod

PASSED = FAILED = 0
POPUPS: List[Tuple[str, str, str]] = []


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


# ---------------------------------------------------------------- 替身

class PopupCatcher:
    """把 messagebox / filedialog 全接下来，记下调用，不真弹。"""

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


class FakeDialog:
    """TextDialog 的替身：只把 (行, tag) 列表留下来，不开窗口。"""

    opened: List["FakeDialog"] = []

    def __init__(self, master, title, content):
        self.title = str(title)
        self.content = content
        FakeDialog.opened.append(self)

    @property
    def texts(self) -> List[str]:
        if isinstance(self.content, str):
            return self.content.splitlines()
        return [line for line, _tag in self.content]

    def tagged(self, prefix: str) -> str:
        if isinstance(self.content, str):
            return ""
        for line, tag in self.content:
            if line.startswith(prefix):
                return tag
        return "<missing>"


# ---------------------------------------------------------------- 造数据

def make_item(cat: str, suffix: str, size: int, **kw) -> JunkItem:
    """按 catalog 默认值造一条，别在测试里手写 safety/tier。"""
    base = dict(
        id=f"{cat}:{suffix}",
        path=rf"C:\jc-fixture\{cat}\{suffix}",
        category=cat,
        category_label=catalog.label(cat),
        safety=catalog.safety(cat),
        size=size,
        delete_mode="recycle",
    )
    base.update(kw)
    return JunkItem(**base)


def make_report() -> ScanReport:
    report = ScanReport(started_at=1.0, finished_at=2.5, host="fixture", user="tester")
    report.items = [
        make_item("browser", "0001", 1024 * 1024, files=12),
        make_item("browser", "0002", 512 * 1024, files=3),
        make_item("dumps", "0001", 4096, kind="file", files=1),
    ]
    return report


def make_action(item_id: str, status: str, size: int = 1024,
                code: str = "", error: str = "", path: str = "") -> ActionResult:
    return ActionResult(
        item_id=item_id, path=path or rf"C:\jc-fixture\{item_id}",
        category="browser", safety="A", mode="recycle", size=size,
        status=status, error=error, code=code,
    )


# ---------------------------------------------------------------- 用例

def test_widgets(app) -> None:
    print("\n[窗口与关键控件]")
    checks = [
        ("btn_scan", "扫描按钮"),
        ("btn_cancel_scan", "取消扫描按钮"),
        ("progress", "进度条"),
        ("btn_preview", "预览按钮"),
        ("btn_clean", "清理所选按钮"),
        ("btn_export", "导出清单按钮"),
        ("filter_entry", "过滤框"),
        ("radio_simple", "简单模式单选"),
        ("radio_expert", "专家模式单选"),
        ("tree", "结果树"),
        ("detail", "详情面板"),
        ("btn_reveal", "reveal 按钮"),
    ]
    for attr, label in checks:
        widget = getattr(app, attr, None)
        alive = bool(widget is not None and widget.winfo_exists())
        check(f"{label}存在", alive, f"({attr} 缺失)")
    check("过滤框绑的是 var_filter", app.filter_entry.cget("textvariable") == str(app.var_filter))
    check("默认简单模式", bool(app.var_simple.get()) is True)
    check("默认没有扫描会话", app.scan_session is None)
    check("空闲时点取消不炸", _no_raise(app._cancel_scan), "抛异常了")


def _no_raise(fn) -> bool:
    try:
        fn()
        return True
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return False


def test_single_source(app) -> None:
    print("\n[路径常量收口]")
    for name in ("ROOT_DIR", "DATA_DIR", "DB_PATH"):
        check(f"app.py 没有 {name} 属性", not hasattr(app_mod, name))
    check("app.py 用的是 junkcleaner.paths", getattr(app_mod, "paths", None) is paths)
    source = inspect.getsource(app_mod)
    for name in ("ROOT_DIR", "DATA_DIR", "DB_PATH"):
        # paths.DB_PATH 这种引用允许，自算的常量不允许
        found = re.search(rf"(?<!paths\.)\b{name}\b", source)
        check(f"app.py 源码不再自算 {name}", found is None, f"(命中 {found.group(0) if found else ''})")
    check("图标目录取 paths.ASSETS_DIR", "paths.ASSETS_DIR" in source)
    check("审计库取 paths.DB_PATH", "paths.DB_PATH" in source)
    check("app.py 没有本地 safety 文案表", not hasattr(app_mod, "SAFETY_TEXT"))
    check("app.py 没有本地分类表", not hasattr(app_mod, "CATALOG"))
    check("级别文案取 catalog.SAFETY_LABEL", "catalog.SAFETY_LABEL" in source)
    check("删除方式文案取 catalog.MODE_LABEL", "catalog.MODE_LABEL" in source)
    check("分类说明取 catalog.entry", "catalog.entry(" in source)


def test_empty_state(app) -> None:
    print("\n[空清单禁用态]")
    check("空清单：清理所选 disabled", str(app.btn_clean.cget("state")) == "disabled",
          str(app.btn_clean.cget("state")))
    check("空清单：帮我勾上全部零风险项 disabled",
          str(app.btn_pick_safe.cget("state")) == "disabled",
          str(app.btn_pick_safe.cget("state")))
    check("空清单：导出 disabled", str(app.btn_export.cget("state")) == "disabled")
    check("非扫描态：取消按钮 disabled", str(app.btn_cancel_scan.cget("state")) == "disabled")
    check("非扫描态：扫描按钮 normal", str(app.btn_scan.cget("state")) == "normal")


def test_scan_report(app) -> None:
    print("\n[假 ScanReport 灌进树]")
    report = make_report()
    app._on_scan_done(report)
    app.update_idletasks()
    roots = app.tree.get_children("")
    check("分类节点 browser 出现", "cat::browser" in roots, str(roots))
    check("分类节点 dumps 出现", "cat::dumps" in roots, str(roots))
    check("条目节点挂在分类下",
          list(app.tree.get_children("cat::browser")) == ["browser:0001", "browser:0002"],
          str(app.tree.get_children("cat::browser")))
    check("状态栏含条目数", f"共 {len(report.items)} 项候选" in app.status_var.get(),
          app.status_var.get())
    check("类别节点标了 cat_safe", "cat_safe" in app.tree.item("cat::browser", "tags"),
          str(app.tree.item("cat::browser", "tags")))

    app._on_scan_done(report, cancelled=True)
    app.update_idletasks()
    check("取消收尾文案", "扫描已取消，结果不完整" in app.status_var.get(),
          app.status_var.get())
    check("取消后按钮回到正常态", str(app.btn_scan.cget("state")) == "normal")

    # 灌回一份正常结果给后面的用例用
    app._on_scan_done(make_report())
    app.update_idletasks()


def test_category_tier(app) -> None:
    print("\n[类别 tier 取 catalog，不取组内第一条]")
    browser = app._cat_text("browser", "浏览器缓存", 1, 1, True)
    logs = app._cat_text("logs", "系统日志与诊断", 1, 1, True)
    check("browser 类别 = catalog.tier=safe（●）", browser.startswith("●"), browser)
    check("logs 类别 = catalog.tier=careful（○）", logs.startswith("○"), logs)
    populate_src = inspect.getsource(app_mod.App._populate)
    cat_src = inspect.getsource(app_mod.App._cat_text)
    check("_populate 用 catalog.tier(cat_id)", "catalog.tier(cat_id)" in populate_src)
    check("_populate 不再 plain.tier_of(items[0])", "tier_of(items[0])" not in populate_src)
    check("_cat_text 用 catalog.tier(cat_id)", "catalog.tier(cat_id)" in cat_src)
    check("_cat_text 不再取组内第一条", "tier_of(rows[0])" not in cat_src)
    check("条目级仍走 plain（in_simple_view）",
          "plain.in_simple_view" in inspect.getsource(app_mod.App._visible_items))


def test_detail_fields(app) -> None:
    print("\n[详情面板：protect_code / parent / reveal]")
    item = JunkItem(
        id="logs:0009", path=r"C:\jc-fixture\logs\Windows\Logs",
        category="logs", category_label=catalog.label("logs"), safety="B", size=2048,
        protected=True, protect_reason="命中保护规则：系统日志", protect_code="PROTECTED",
        parent=r"C:\jc-fixture\logs",
    )
    app._show_item(item)
    text = app.detail.get("1.0", "end")
    check("详情含保护原因", "命中保护规则：系统日志" in text, text)
    check("保护原因后面带 code", "（PROTECTED）" in text, text)
    check("详情有独立保护码字段", "保护码：PROTECTED" in text, text)
    check("详情有父项", "父项：" in text and r"C:\jc-fixture\logs" in text, text)
    check("reveal 对本条可用", str(app.btn_reveal.cget("state")) == "normal")

    plain_item = make_item("browser", "0003", 10)
    app._show_item(plain_item)
    text2 = app.detail.get("1.0", "end")
    check("无父项就不显示父项行", "父项：" not in text2, text2)
    check("非保护条目没有保护码字段", "保护码：" not in text2, text2)
    check("删除方式文案来自 catalog", catalog.MODE_LABEL["recycle"] in text2, text2)

    app._set_detail_item(None)
    check("详情清空后 reveal 禁用", str(app.btn_reveal.cget("state")) == "disabled")


def test_preview_ledger(app) -> None:
    print("\n[预览：失败 / 拒绝 / 跳过分账]")
    for item_id in ("browser:0001", "dumps:0001"):
        app.model.set_selected(item_id, True)
    check("选择模型里已有勾选", app.model.selected_count() == 2, str(app.model.selected_count()))
    FakeDialog.opened.clear()
    saved = app_mod.TextDialog
    app_mod.TextDialog = FakeDialog
    try:
        app._preview()
    finally:
        app_mod.TextDialog = saved
    check("预览开了对话框", len(FakeDialog.opened) == 1)
    dialog = FakeDialog.opened[-1]
    texts = dialog.texts
    check("预览有「失败 N 项」行", any(t.startswith("失败 ") for t in texts), str(texts))
    check("预览有「拒绝 N 项」行", any(t.startswith("拒绝 ") for t in texts), str(texts))
    check("预览有「跳过 N 项」行", any(t.startswith("跳过 ") for t in texts), str(texts))
    check("预览不再合并成「失败/拒绝」", not any("失败/拒绝" in t for t in texts))
    check("拒绝行是灰的", dialog.tagged("拒绝 ") == "refused", dialog.tagged("拒绝 "))
    check("假路径被拒而不是被删", any("OUT_OF_ROOT" in t for t in texts), str(texts))


def test_clean_done_ledger(app) -> None:
    print("\n[清理结果：failed / refused 分开 + ActionResult.code]")
    report = ExecuteReport(dry_run=False, started_at=1.0, finished_at=2.0)
    report.actions = [
        make_action("browser:0001", "deleted", 1024, error="已移入回收站"),
        make_action("browser:0002", "failed", 2048, code="RECYCLE_ERR", error="回收站返回错误"),
        make_action("dumps:0001", "refused", 4096, code="OUT_OF_ROOT", error="路径不在授权范围内"),
        make_action("dumps:0002", "skipped", 10, code="LOCKED", error="文件正被占用"),
    ]
    check("ExecuteReport.refused 只有 refused",
          [a.status for a in report.refused] == ["refused"], str([a.status for a in report.refused]))
    check("counts 单独计 refused", report.counts()["refused"] == 1 and report.counts()["failed"] == 1,
          str(report.counts()))

    FakeDialog.opened.clear()
    saved = app_mod.TextDialog
    app_mod.TextDialog = FakeDialog
    try:
        app._on_clean_done(report)
    finally:
        app_mod.TextDialog = saved
    check("清理结果开了对话框", len(FakeDialog.opened) == 1)
    dialog = FakeDialog.opened[-1]
    texts = dialog.texts
    check("失败行 = 失败 1 项（红）", dialog.tagged("失败 ") == "failed", dialog.tagged("失败 "))
    check("拒绝行 = 拒绝 1 项（灰）", dialog.tagged("拒绝 ") == "refused", dialog.tagged("拒绝 "))
    check("跳过行单独一行", any(t == "跳过 1 项" for t in texts), str(texts))
    check("拒绝行带最常见原因与 code",
          any(t.startswith("拒绝 1 项，最常见的原因") and "OUT_OF_ROOT" in t for t in texts), str(texts))
    check("不再出现「失败/拒绝」", not any("失败/拒绝" in t for t in texts), str(texts))
    check("动作行带 ActionResult.code",
          any("（RECYCLE_ERR）" in t for t in texts) and any("（OUT_OF_ROOT）" in t for t in texts),
          str(texts))
    status = app.status_var.get()
    check("状态栏失败与拒绝分开", "失败 1 项" in status and "拒绝 1 项" in status and "跳过 1 项" in status,
          status)


# ---------------------------------------------------------------- R2 回归

def test_size_dedup(app) -> None:
    print("\n[R2 / 体积去重：父项在场时子项不加第二遍]")
    parent = JunkItem(
        id="temp:0001", path=r"C:\jc-fixture\temp\Cache", category="temp",
        category_label=catalog.label("temp"), safety="A", size=600000,
        files=10, delete_mode="recycle",
    )
    child = JunkItem(
        id="temp:0002", path=r"C:\jc-fixture\temp\Cache\sub", category="temp",
        category_label=catalog.label("temp"), safety="A", size=600000,
        files=5, delete_mode="recycle", parent=parent.path,
    )
    report = ScanReport(started_at=1.0, finished_at=2.5)
    report.items = [parent, child]

    kept = [i.id for i in app_mod.top_level_items([parent, child])]
    check("top_level_items 去掉被父项覆盖的子项", kept == ["temp:0001"], str(kept))
    check("total_size_of 只算父项", app_mod.total_size_of([parent, child]) == 600000,
          str(app_mod.total_size_of([parent, child])))
    check("report.total_size 同口径", report.total_size == 600000, str(report.total_size))
    check("数数不走 top_level_items（行数仍是 2）", len(report.items) == 2, str(len(report.items)))

    app._on_scan_done(report)
    app.update_idletasks()
    cat_text = app.tree.item("cat::temp", "text")
    check("分类行体积不含子项",
          human_size(600000) in cat_text and human_size(1200000) not in cat_text, cat_text)
    footer = app.stats_var.get()
    check("底部体积去重", human_size(600000) in footer and human_size(1200000) not in footer, footer)
    check("底部项数仍是行数（2 项）", "2 项" in footer, footer)
    status = app.status_var.get()
    check("状态栏总体积去重",
          human_size(600000) in status and human_size(1200000) not in status, status)

    check("ConfirmDialog 合计也走 total_size_of",
          "total_size_of(items)" in inspect.getsource(app_mod.ConfirmDialog))
    source = inspect.getsource(app_mod)
    check("app.py 只剩 helper 里一处 sum(i.size ...)",
          source.count("sum(i.size for i") == 1, str(source.count("sum(i.size for i")))


def test_journal_failure_does_not_block(app) -> None:
    print("\n[R2 / 审计库失败不阻断清理]")
    check("模型里有可清理条目", app.model.set_selected("temp:0001", True) is True)

    fake_report = ExecuteReport(dry_run=False, started_at=1.0, finished_at=2.0)
    fake_report.actions = [make_action("temp:0001", "deleted", 600000, error="已移入回收站")]
    calls = []

    def fake_execute(items, options=None, journal=None):
        calls.append({"items": list(items), "options": options, "journal": journal})
        return fake_report

    class BoomJournal:
        def __init__(self, *a, **kw):
            raise OSError("LocalAppData 只读")

    class FakeConfirm:
        def __init__(self, *a, **kw):
            self.result = True

    saved = (app_mod.Journal, app_mod.execute, app_mod.ConfirmDialog,
             app_mod.TextDialog, app.wait_window, app.queue)
    app_mod.Journal = BoomJournal
    app_mod.execute = fake_execute
    app_mod.ConfirmDialog = FakeConfirm
    app_mod.TextDialog = FakeDialog
    app.wait_window = lambda _w: None
    app.queue = queue.Queue()
    try:
        FakeDialog.opened.clear()
        POPUPS.clear()
        app._clean()

        deadline = time.time() + 3
        while app.queue.empty() and time.time() < deadline:
            time.sleep(0.01)
        check("清理没被审计库失败挡住（worker 回了 clean_done）", not app.queue.empty())
        kind, payload = app.queue.get_nowait() if not app.queue.empty() else ("", None)
        check("worker 回的是 clean_done", kind == "clean_done", kind)
        check("execute 照常被调用", bool(calls))
        check("journal 传 None", bool(calls) and calls[-1]["journal"] is None, str(calls))
        check("执行选项仍是真清理", bool(calls) and calls[-1]["options"].dry_run is False)
        check("弹了「审计库不可用」",
              any(p[0] == "error" and p[1] == "审计库不可用" for p in POPUPS), str(POPUPS))
        check("状态栏说明不记账",
              "审计库不可用" in app.status_var.get() or "不记账" in app.status_var.get(),
              app.status_var.get())
        check("清理期间 busy 仍为 True（没有卡死也没有半途放弃）", app.busy is True)

        if payload is not None:
            app._on_clean_done(payload)
        check("收尾后 busy 归零", app.busy is False)
        check("收尾后按钮文字复原", str(app.btn_clean.cget("text")) == "清理所选…",
              str(app.btn_clean.cget("text")))
        if FakeDialog.opened:
            texts = FakeDialog.opened[-1].texts
            check("结果对话框照实写「审计库不可用」",
                  any("审计库不可用" in t for t in texts), str(texts[:5]))
    finally:
        (app_mod.Journal, app_mod.execute, app_mod.ConfirmDialog,
         app_mod.TextDialog, app.wait_window, app.queue) = saved


# ---------------------------------------------------------------- 扫描会话接线

class FakeSession:
    """ScanSession 的替身：不碰磁盘，只把 running → cancelled 的状态机走一遍。"""

    def __init__(self, ctx=None):
        self.ctx = ctx
        self.cancelled_flag = False
        self.state = "running"
        self.result = None
        self.started = False

    def start(self) -> str:
        self.started = True
        return "fake-scan-id"

    def status(self) -> dict:
        return {"state": self.state, "done": 1, "total": 3, "label": "浏览器缓存",
                "started_at": 1.0, "finished_at": 2.0, "error": "", "result": self.result}

    def cancel(self) -> None:
        self.cancelled_flag = True
        self.state = "cancelled"
        partial = make_report()
        partial.notes = list(partial.notes) + ["扫描被取消，结果不完整"]
        self.result = partial

    def wait(self, timeout=None) -> dict:
        return self.status()


def test_scan_session_wiring(app) -> None:
    print("\n[扫描会话：进度 + 取消接线]")
    fake = FakeSession()
    saved = app_mod.ScanSession
    app_mod.ScanSession = lambda ctx=None, probes=None, progress=None: fake
    try:
        app._start_scan()
        app.update_idletasks()
        check("ScanSession 被 start()", fake.started is True)
        check("扫描中 busy=True", app.busy is True)
        check("扫描中：扫描按钮禁用", str(app.btn_scan.cget("state")) == "disabled")
        check("扫描中：取消按钮可点", str(app.btn_cancel_scan.cget("state")) == "normal")

        app._poll_scan()          # 第一拍：running，刷进度
        check("进度条吃到 done/total", float(app.progress.cget("value")) == 1.0,
              str(app.progress.cget("value")))
        check("进度条最大值取自 total", float(app.progress.cget("maximum")) == 3.0,
              str(app.progress.cget("maximum")))
        check("扫描中状态栏带分类名与计数", "浏览器缓存" in app.status_var.get()
              and "1/3" in app.status_var.get(), app.status_var.get())

        # 手动推进，先把 after 句柄收掉，别让它在测试结束后乱跑
        if app._scan_poll is not None:
            try:
                app.after_cancel(app._scan_poll)
            except Exception:  # noqa: BLE001
                pass
            app._scan_poll = None
        app._cancel_scan()
        check("取消按钮调到了 session.cancel()", fake.cancelled_flag is True)
        check("取消后按钮显示正在取消", "取消" in str(app.btn_cancel_scan.cget("text")))

        app._poll_scan()          # 第二拍：cancelled → 收尾
        app.update_idletasks()
        check("收尾后 busy 归零", app.busy is False)
        check("收尾状态栏写「扫描已取消，结果不完整」",
              "扫描已取消，结果不完整" in app.status_var.get(), app.status_var.get())
        check("收尾后释放会话", app.scan_session is None)
        check("收尾后取消按钮禁用", str(app.btn_cancel_scan.cget("state")) == "disabled")
        check("收尾后扫描按钮恢复", str(app.btn_scan.cget("state")) == "normal")
    finally:
        app_mod.ScanSession = saved


# ---------------------------------------------------------------- 入口

def main() -> int:
    saved_messagebox = app_mod.messagebox
    saved_filedialog = app_mod.filedialog
    catcher = PopupCatcher()
    app_mod.messagebox = catcher        # 不弹真窗，只记账
    app_mod.filedialog = catcher
    app = None
    try:
        app = app_mod.App()
        app.update_idletasks()
        for fn in (test_widgets, test_single_source, test_empty_state, test_scan_report,
                   test_category_tier, test_detail_fields, test_preview_ledger,
                   test_clean_done_ledger, test_size_dedup, test_journal_failure_does_not_block,
                   test_scan_session_wiring):
            try:
                fn(app)
            except Exception:  # noqa: BLE001 —— 一个用例炸了也要把后面的跑完
                traceback.print_exc()
                globals()["FAILED"] += 1
    finally:
        if app is not None:
            try:
                app.destroy()
                print("\n  ok   窗口已 destroy()")
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                globals()["FAILED"] += 1
        app_mod.messagebox = saved_messagebox
        app_mod.filedialog = saved_filedialog

    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
