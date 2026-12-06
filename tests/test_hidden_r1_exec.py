"""R1 隐藏用例：执行器账目 / 审计 / 覆盖裁剪 / 保留窗口 / 错误码。

按契约应该成立的行为；当前实现预期会红，红就是证据。

    python tests\\test_hidden_r1_exec.py
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from junkcleaner.core import executor
from junkcleaner.core.executor import ExecuteOptions, _precheck_detail, execute
from junkcleaner.core.journal import Journal
from junkcleaner.core.models import JunkItem
from junkcleaner.core.scanner import ScanSession, build_items
from junkcleaner.core.util import norm_path
from junkcleaner.probes.base import Probe, ProbeContext
from junkcleaner.probes.system_junk import HibernationProbe
from junkcleaner.ui import api as api_mod
from junkcleaner.ui.api import Api, _item_dict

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


def item(path, roots, **kw):
    base = dict(id="r1:1", path=path, category="temp", category_label="临时文件",
                safety="A", kind="file", delete_mode="recycle",
                allowed_roots=[norm_path(r) for r in roots], size=1)
    base.update(kw)
    return JunkItem(**base)


class BoomJournal:
    """模拟写审计时数据库被锁 / 磁盘满：删除动作已经完成，记账才失败。"""

    def start_run(self, *args, **kwargs):
        return 1

    def record_actions(self, run_id, actions):
        raise sqlite3.OperationalError("database is locked")

    def finish_run(self, *args, **kwargs):
        pass


def test_journal_failure_hides_result():
    print("\n[审计写失败发生在删除之后]")
    root = tempfile.mkdtemp(prefix="jc-r1-journal-")
    try:
        first = os.path.join(root, "first.bin")
        with open(first, "wb") as fh:
            fh.write(b"f" * 32)
        try:
            execute([item(first, [root], delete_mode="direct", size=32)],
                    options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                           keep_recent_seconds=0),
                    journal=BoomJournal())
            raised = False
        except Exception:
            raised = True
        check("execute 不该把审计失败抛给调用方（结果已经产生）", raised is False,
              "实际抛了 OperationalError")
        check("文件确实已被删除（问题在于结果被吞）", not os.path.exists(first),
              f"first 存在={os.path.exists(first)}")

        second = os.path.join(root, "second.bin")
        with open(second, "wb") as fh:
            fh.write(b"s" * 32)
        target = item(second, [root], id="r1:2", delete_mode="direct", size=32)
        api = Api()
        api._items = {target.id: target}
        api._journal = lambda: BoomJournal()
        out = api.execute({"ids": [target.id], "direct": True, "keep_minutes": 0})
        print(f"       api.execute -> ok={out.get('ok')} code={out.get('code')} "
              f"deleted_count={out.get('deleted_count')} actions={len(out.get('actions') or [])}")
        check("api.execute 在记账失败时仍应返回已完成的删除结果", out.get("ok") is True,
              str(out)[:200])
        check("deleted_count 不该因为记账失败变成 0/None", out.get("deleted_count") == 1,
              f"实际 {out.get('deleted_count')}")
        check("second 文件已被删除（问题在于结果被吞）", not os.path.exists(second),
              f"second 存在={os.path.exists(second)}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_keep_recent_ignored_for_plain_items():
    print("\n[保留窗口：普通条目完全不看 mtime]")
    root = tempfile.mkdtemp(prefix="jc-r1-recent-")
    try:
        path = os.path.join(root, "recent.bin")
        with open(path, "wb") as fh:
            fh.write(b"r" * 64)
        calls = []
        original = executor.move_to_recycle_bin

        def fake(paths):
            paths = list(paths)
            calls.extend(paths)
            return {str(p): "" for p in paths}

        executor.move_to_recycle_bin = fake
        try:
            report = execute([item(path, [root], size=64)],
                             options=ExecuteOptions(dry_run=False, keep_recent_seconds=900))
        finally:
            executor.move_to_recycle_bin = original
        action = report.actions[0]
        print(f"       mtime age=0s, keep_recent=900 -> {action.status}/{action.code} "
              f"calls={calls}")
        check("刚修改过的文件应被保留窗口跳过", action.status == "skipped",
              f"实际 {action.status}/{action.code}")
        check("刚修改过的文件不该被交给回收站", not calls, f"calls={calls}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_stale_report_item_deletes_new_file():
    print("\n[旧报告按路径删到后来出现的新文件]")
    root = tempfile.mkdtemp(prefix="jc-r1-stale-")
    try:
        path = os.path.join(root, "installer.exe")
        with open(path, "wb") as fh:
            fh.write(b"n" * 4096)
        disk_size = os.path.getsize(path)
        disk_mtime = int(os.path.getmtime(path))
        stale = item(path, [root], delete_mode="direct", size=1, mtime=1.0)
        report = execute([stale], options=ExecuteOptions(dry_run=False,
                                                         allow_direct_delete=True,
                                                         keep_recent_seconds=0))
        action = report.actions[0]
        print(f"       报告里 size=1 mtime=1.0；磁盘上 size={disk_size} mtime={disk_mtime} "
              f"-> {action.status}/{action.code}")
        check("mtime/size 与扫描时对不上的条目应视为过期，不该直接删",
              action.status != "deleted",
              f"实际 {action.status}/{action.code}，文件存在={os.path.exists(path)}")
        check("过期条目对应的新文件应保留", os.path.exists(path),
              f"文件存在={os.path.exists(path)}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_truncate_freed_accounting():
    print("\n[truncate 的 freed_bytes 把跳过的子项也算成已释放]")
    root = tempfile.mkdtemp(prefix="jc-r1-freed-")
    try:
        trunc = os.path.join(root, "trunc")
        os.makedirs(trunc)
        old = os.path.join(trunc, "old.bin")
        recent = os.path.join(trunc, "recent.bin")
        with open(old, "wb") as fh:
            fh.write(b"a" * (1024 * 1024))
        with open(recent, "wb") as fh:
            fh.write(b"b" * (2 * 1024 * 1024))
        past = time.time() - 3600
        os.utime(old, (past, past))
        parent = item(trunc, [root], id="r1:parent", kind="dir", delete_mode="truncate",
                      size=3 * 1024 * 1024)
        preview = execute([parent], options=ExecuteOptions(dry_run=True))
        report = execute([parent], options=ExecuteOptions(dry_run=False,
                                                          allow_direct_delete=True,
                                                          keep_recent_seconds=900))
        action = report.actions[0]
        print(f"       预览 planned={[a.size for a in preview.planned]} "
              f"（整目录 3 MiB）")
        print(f"       {action.status}/{action.code} size={action.size} "
              f"freed_bytes={report.freed_bytes} 最近文件还在={os.path.exists(recent)}")
        check("truncate 的 freed_bytes 应约等于真正删掉的字节",
              report.freed_bytes <= 1024 * 1024 + 4096,
              f"预览 {preview.planned[0].size if preview.planned else '?'} / "
              f"实际 freed={report.freed_bytes}，真实删除约 1048576")
        check("被保留窗口跳过的 recent.bin 必须还在", os.path.exists(recent))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_coverage_claim_when_parent_skips_child():
    print("\n[父项 truncate 跳过的子项被报成 COVERED_BY_PARENT]")
    root = tempfile.mkdtemp(prefix="jc-r1-cover-")
    try:
        trunc = os.path.join(root, "trunc")
        os.makedirs(trunc)
        old = os.path.join(trunc, "old.bin")
        recent = os.path.join(trunc, "recent.bin")
        with open(old, "wb") as fh:
            fh.write(b"a" * (1024 * 1024))
        with open(recent, "wb") as fh:
            fh.write(b"b" * (2 * 1024 * 1024))
        past = time.time() - 3600
        os.utime(old, (past, past))
        items = [
            item(trunc, [root], id="r1:parent", kind="dir", delete_mode="truncate",
                 size=3 * 1024 * 1024),
            item(recent, [root], id="r1:child", size=2 * 1024 * 1024),
        ]
        for round_no in (1, 2):
            report = execute(items, options=ExecuteOptions(dry_run=False,
                                                           allow_direct_delete=True,
                                                           keep_recent_seconds=900))
            child = [a for a in report.actions if a.item_id == "r1:child"][0]
            parent = [a for a in report.actions if a.item_id == "r1:parent"][0]
            print(f"       第 {round_no} 次：parent={parent.status}/{parent.code} "
                  f"child={child.status}/{child.code} err={child.error!r} "
                  f"recent 还在={os.path.exists(recent)}")
            check(f"第 {round_no} 次：父项没处理掉的子项不该报 COVERED_BY_PARENT",
                  not (child.code == "COVERED_BY_PARENT" and os.path.exists(recent)),
                  f"{child.status}/{child.code}，recent 存在={os.path.exists(recent)}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_has_long_descendant_call_count():
    print("\n[has_long_descendant 为会被裁掉的子项也各扫一遍]")
    root = tempfile.mkdtemp(prefix="jc-r1-long-")
    try:
        parent = os.path.join(root, "parent")
        os.makedirs(parent)
        items = [item(parent, [root], id="r1:parent", kind="dir", delete_mode="truncate", size=1)]
        for i in range(3):
            sub = os.path.join(parent, f"sub{i}")
            os.makedirs(sub)
            with open(os.path.join(sub, "f.bin"), "wb") as fh:
                fh.write(b"x" * 32)
            items.append(item(sub, [root], id=f"r1:s{i}", kind="dir", size=32))
            grand = os.path.join(sub, "grand")
            os.makedirs(grand)
            with open(os.path.join(grand, "g.bin"), "wb") as fh:
                fh.write(b"y" * 16)
            items.append(item(grand, [root], id=f"r1:g{i}", kind="dir", size=16))

        calls = []
        original = executor.has_long_descendant

        def counted(path, budget_seconds=2.0):
            calls.append(path)
            return original(path, budget_seconds)

        executor.has_long_descendant = counted
        try:
            report = execute(items, options=ExecuteOptions(dry_run=True))
        finally:
            executor.has_long_descendant = original
        covered = [a.item_id for a in report.actions if a.code == "COVERED_BY_PARENT"]
        print(f"       dir items={sum(1 for i in items if i.kind == 'dir')} "
              f"calls={len(calls)} covered={covered}")
        check("只有真正要处理的目录才该做超长子孙检查", len(calls) == 1,
              f"实际调用 {len(calls)} 次：{[os.path.basename(p) for p in calls]}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_manual_code_unreachable():
    print("\n[MANUAL 错误码对 hiberfil / 回收站不可达]")
    root = tempfile.mkdtemp(prefix="jc-r1-manual-")
    try:
        path = os.path.join(root, "hiberfil.sys")
        with open(path, "wb") as fh:
            fh.write(b"h" * 16)
        synthetic = item(path, [root], category="hiberfil", category_label="系统保留文件",
                         safety="C", kind="special", delete_mode="manual")
        code, reason, _note = _precheck_detail(synthetic, ExecuteOptions(dry_run=True))
        print(f"       synthetic manual（protected=False）-> {code}/{reason!r}")
        check("manual 条目本身能走到 MANUAL 分支", code == "MANUAL",
              f"实际 {code!r}/{reason!r}")

        items, errors, _cancelled = build_items([HibernationProbe()], ProbeContext())
        if not items:
            print("       SKIP 本机没有 hiberfil/pagefile/swapfile")
        for it in items:
            code, reason, _note = _precheck_detail(it, ExecuteOptions(dry_run=True))
            dict_code = _item_dict(it)["protect_code"]
            print(f"       {it.id}: item.protect_code={dict_code!r} "
                  f"precheck={code!r}/{reason!r}")
            check(f"{it.id}：Item.protect_code 应是 MANUAL", dict_code == "MANUAL",
                  f"实际 {dict_code!r}")
            check(f"{it.id}：executor 拒绝时也该是 MANUAL（与 Item 同一口径）",
                  code == "MANUAL", f"实际 {code!r}/{reason!r}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_journal_cannot_restore_code_or_verification():
    print("\n[审计库还原不了 code / verification]")
    root = tempfile.mkdtemp(prefix="jc-r1-audit-")
    try:
        target = os.path.join(root, "v.bin")
        with open(target, "wb") as fh:
            fh.write(b"v" * 32)
        db = os.path.join(root, "journal.db")
        journal = Journal(db)
        report = execute([item(target, [root], delete_mode="direct", size=32)],
                         options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                keep_recent_seconds=0),
                         journal=journal)
        conn = sqlite3.connect(db)
        try:
            action_cols = [r[1] for r in conn.execute("PRAGMA table_info(actions)")]
            run_cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            print(f"       actions={action_cols}")
            print(f"       runs={run_cols} tables={tables}")
            print(f"       report.verification={report.verification}")
        finally:
            conn.close()
        check("actions 表应能存机器可读的 code（前端/审计都按 code 分支）",
              "code" in action_cols, f"实际列 {action_cols}")
        blob = " ".join(action_cols + run_cols + tables).lower()
        check("审计库应能还原 T6 校验结果（verification）",
              "verification" in blob, f"实际 schema {action_cols} / {run_cols} / {tables}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_error_code_order():
    print("\n[异常 → code 的映射顺序（FileNotFoundError 是 OSError 子类）]")
    check("FileNotFoundError -> GONE",
          api_mod._err_from(FileNotFoundError("x"), "t")["code"] == "GONE")
    check("PermissionError -> IO",
          api_mod._err_from(PermissionError("x"), "t")["code"] == "IO")
    check("ValueError -> INTERNAL",
          api_mod._err_from(ValueError("x"), "t")["code"] == "INTERNAL")


def test_double_scan_start_and_cancel_wait():
    print("\n[连续 scan_start / cancel 后 wait]")
    original = api_mod.ScanSession

    class FakeSession:
        def __init__(self, ctx=None):
            self.scan_id = "fake-1"

        def start(self):
            return self.scan_id

        def status(self):
            return {"state": "running", "done": 0, "total": 1, "label": "",
                    "started_at": time.time(), "finished_at": 0.0,
                    "error": "", "result": None}

        def cancel(self):
            return None

    api_mod.ScanSession = lambda ctx=None: FakeSession(ctx)
    try:
        api = Api()
        first = api.scan_start({})
        second = api.scan_start({})
        check("第一次 scan_start ok", first.get("ok") is True, str(first))
        check("第二次 scan_start 应返回 SCANNING", second.get("code") == "SCANNING",
              str(second))
        cancelled = api.scan_cancel({"scan_id": "fake-1"})
        check("scan_cancel 返回 ok", cancelled.get("ok") is True and
              cancelled.get("cancelled") is True, str(cancelled))
    finally:
        api_mod.ScanSession = original

    class SlowProbe(Probe):
        id = "temp"
        label = "临时文件"
        safety = "A"
        delete_mode = "recycle"

        def targets(self):
            return ()

        def collect(self, ctx):
            time.sleep(0.5)
            return ()

    session = ScanSession(probes=[SlowProbe()])
    session.start()
    session.cancel()
    started = time.monotonic()
    status = session.wait(3.0)
    elapsed = time.monotonic() - started
    print(f"       cancel 后 wait -> state={status.get('state')} {elapsed:.3f}s")
    check("cancel 后 wait 不该卡住", elapsed < 2.0, f"{elapsed:.3f}s")
    check("cancel 后 state=cancelled", status.get("state") == "cancelled",
          str(status.get("state")))


def main():
    test_journal_failure_hides_result()
    test_keep_recent_ignored_for_plain_items()
    test_stale_report_item_deletes_new_file()
    test_truncate_freed_accounting()
    test_coverage_claim_when_parent_skips_child()
    test_has_long_descendant_call_count()
    test_manual_code_unreachable()
    test_journal_cannot_restore_code_or_verification()
    test_error_code_order()
    test_double_scan_start_and_cancel_wait()
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
