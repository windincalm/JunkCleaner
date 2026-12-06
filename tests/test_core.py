"""核心自检：白名单、选择模型、dry-run 不落盘、越界拒绝。只删自己造的 fixture。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner.core import plain, whitelist
from junkcleaner.core.executor import ExecuteOptions, execute, precheck
from junkcleaner.core.models import JunkItem
from junkcleaner.core.util import human_size, is_under, norm_path
from junkcleaner.ui.selection import SelectionModel

PASSED = FAILED = 0


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


def make_item(path, roots, **kw):
    base = dict(id="t:1", path=path, category="test", category_label="测试",
                safety="A", kind="file", delete_mode="recycle",
                allowed_roots=[norm_path(r) for r in roots])
    base.update(kw)
    return JunkItem(**base)


def test_whitelist():
    print("\n[白名单]")
    user = os.environ.get("USERPROFILE", r"C:\Users\Default")
    cases = [
        (r"C:\Windows\System32\kernel32.dll", True),
        (r"C:\Windows\WinSxS\x", True),
        (r"C:\Windows\Temp\a.tmp", False),
        (r"C:\Windows\SoftwareDistribution\Download\x", False),
        (os.path.join(user, "Documents", "a.docx"), True),
        (os.path.join(user, "AppData", "Local", "Temp", "x"), False),
        (os.path.join(user, "AppData", "Roaming", "Slack", "Cache", "1"), True),
        (r"D:\code\node_modules\p", True),
        (r"C:\Program Files\App\a.dll", True),
        ("C:/", True),
        (r"C:\ProgramData\Microsoft\Windows\WER\ReportQueue", False),
    ]
    for path, should in cases:
        reason = whitelist.protected_reason(path)
        check(f"{path} -> {'保护' if should else '放行'}", bool(reason) == should, f"({reason or '放行'})")


def test_precheck():
    print("\n[执行前校验]")
    opts = ExecuteOptions(dry_run=True)
    root = os.environ.get("TEMP", tempfile.gettempdir())
    check("不存在 -> 拒绝", precheck(make_item(os.path.join(root, "no-such-jc.tmp"), [root]), opts) == "路径已不存在")
    check("系统文件 -> 拒绝", precheck(make_item(r"C:\Windows\System32\kernel32.dll", [r"C:\Windows\System32"]), opts) != "")
    check("越界 -> 拒绝", precheck(make_item(r"C:\Windows\Temp\x.tmp", [r"C:\Users"]), opts) != "")
    check("无授权根 -> 拒绝", precheck(make_item(r"C:\Windows\Temp\x.tmp", []), opts) != "")
    check("manual -> 拒绝", precheck(make_item(r"C:\some\p", [r"C:\some"], delete_mode="manual"), opts) != "")


def test_executor():
    print("\n[执行器 / fixture]")
    root = tempfile.mkdtemp(prefix="jc-fixture-")
    try:
        a = os.path.join(root, "a.log")
        keep = os.path.join(root, "keep.txt")
        sub = os.path.join(root, "cache")
        os.makedirs(sub)
        for p, n in ((a, 1024), (keep, 10)):
            open(p, "wb").write(b"x" * n)
        open(os.path.join(sub, "c.bin"), "wb").write(b"y" * 4096)

        items = [make_item(a, [root], id="f:a", size=1024),
                 make_item(sub, [root], id="f:d", kind="dir", size=4096)]
        # fixture 是刚建出来的，保留窗口会把它们全判成 RECENT。
        # 这里测的是删除机制本身，不是保留窗口，所以显式关掉（库默认仍是 900 秒）。
        no_keep = dict(keep_recent_seconds=0)
        r = execute(items, options=ExecuteOptions(dry_run=True, **no_keep))
        check("dry-run 计划 2 项", len(r.planned) == 2)
        check("dry-run 后文件仍在", os.path.exists(a) and os.path.exists(sub))

        r = execute(items, options=ExecuteOptions(dry_run=False, allow_direct_delete=True, **no_keep))
        check("真删 2 项", len(r.deleted) == 2, str([x.status for x in r.actions]))
        check("keep.txt 未受波及", os.path.exists(keep))

        evil = make_item(keep, [r"C:\Windows"], id="f:e")
        r = execute([evil], options=ExecuteOptions(dry_run=False, allow_direct_delete=True, **no_keep))
        check("越界请求被拒绝", r.actions[0].status == "refused" and os.path.exists(keep))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_selection():
    print("\n[选择模型]")
    items = [
        make_item(r"C:\x\a", [r"C:\x"], id="i1", category="c1", size=100),
        make_item(r"C:\x\b", [r"C:\x"], id="i2", category="c1", size=200),
        make_item(r"C:\y\c", [r"C:\y"], id="i3", category="c2", size=300),
        make_item(r"C:\z\d", [r"C:\z"], id="i4", category="c2", size=400,
                  protected=True, protect_reason="测试"),
    ]
    m = SelectionModel()
    m.load(items)
    check("初始为空", m.selected_count() == 0)
    check("受保护项不可选", m.set_selected("i4", True) is False)
    m.toggle("i1")
    check("选中一项", m.selected_count() == 1 and m.selected_size() == 100)
    check("部分选中", m.category_state("c1") == "partial")
    m.toggle_category("c1")
    check("整类全选", m.category_state("c1") == "all" and m.selected_count() == 2)
    m.clear()
    check("清空", m.selected_count() == 0)


def test_plain():
    print("\n[简单模式判定]")
    browser = make_item(r"C:\x\b", [r"C:\x"], category="browser", safety="A")
    old = make_item(r"C:\x\o", [r"C:\x"], category="windows_old", safety="C")
    dumps_b = make_item(r"C:\x\d", [r"C:\x"], category="dumps", safety="B")
    check("浏览器缓存=零风险", plain.is_safe(browser))
    check("旧系统备份=需判断", not plain.is_safe(old))
    check("非 A 级不算零风险", plain.tier_of(dumps_b) == plain.TIER_CAREFUL)
    check("rebuild 进简单视图", plain.in_simple_view(make_item(r"C:\x\f", [r"C:\x"], category="devcache")))
    check("每类有通俗说明", bool(plain.what_is(browser)) and bool(plain.impact_of(browser)))


def test_util():
    print("\n[工具]")
    check("0 B", human_size(0) == "0 B")
    check("1 MB", human_size(1024 * 1024) == "1.00 MB")
    check("授权根", is_under(r"C:\a\b", [r"C:\a"]))
    check("前缀相似不算", not is_under(r"C:\ab", [r"C:\a"]))


def main():
    for fn in (test_util, test_whitelist, test_precheck, test_executor, test_selection, test_plain):
        try:
            fn()
        except Exception:
            traceback.print_exc()
            globals()["FAILED"] += 1
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
