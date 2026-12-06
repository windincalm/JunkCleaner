"""P2 执行器自检：状态分账 / 覆盖裁剪 / TOO_LONG / T6 校验 / 超长子孙拦截。

只在自己造的 fixture（%TEMP%\\jc-fixture-*）里真删，跑完清理。
本机 TEMP = D:\\Temp，所以 fixture 落在 D 盘；换机器不用改代码，tempfile 自己找。

    python tests\\test_executor.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

try:  # 控制台是 cp936 时也别输出乱码
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from junkcleaner.core import executor
from junkcleaner.core.executor import ExecuteOptions, execute
from junkcleaner.core.journal import Journal
from junkcleaner.core.models import JunkItem
from junkcleaner.core.util import has_long_descendant, is_reparse_point, norm_path

PASSED = 0
FAILED = 0
LONG_PREFIX = "\\\\?\\"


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


def by_id(report):
    return {a.item_id: a for a in report.actions}


def all_codes_ok(report):
    """refused 必须落在八个码里，skipped 落在五个码里。"""
    refused_ok = {"PROTECTED", "OUT_OF_ROOT", "GONE", "LOCKED", "COVERED_BY_PARENT",
                  "TOO_LONG", "MANUAL", "REPARSE"}
    skipped_ok = {"LOCKED", "RECENT", "COVERED_BY_PARENT", "BUSY", "EMPTY"}
    bad = []
    for action in report.actions:
        if action.status == "refused" and action.code not in refused_ok:
            bad.append(f"refused:{action.item_id}:{action.code!r}")
        if action.status == "skipped" and action.code not in skipped_ok:
            bad.append(f"skipped:{action.item_id}:{action.code!r}")
    return bad


def make_junction(link, target):
    rc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                        capture_output=True, text=True)
    return rc.returncode == 0 and os.path.isdir(link)


def exists_long(path):
    """>260 字符的路径不走前缀根本查不到，os.path.exists 会直接骗你说没有。"""
    return os.path.exists(LONG_PREFIX + path)


def remove_long_tree(path):
    """用长路径前缀删掉长路径树（executor 拒掉的那类目录，测试自己收尾）。"""
    subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", LONG_PREFIX + path], capture_output=True)


def make_long_leaf(base_dir, min_len=265):
    """在 base_dir 下造一条 >260 字符的路径（用长路径前缀造出来）。"""
    cur = base_dir
    index = 0
    while len(os.path.join(cur, "leaf.txt")) < min_len:
        cur = os.path.join(cur, f"seg{index:02d}" + "y" * 55)
        index += 1
    os.makedirs(LONG_PREFIX + cur)
    leaf = os.path.join(cur, "leaf.txt")
    with open(LONG_PREFIX + leaf, "wb") as fh:
        fh.write(b"z" * 64)
    return leaf


def build_fixture():
    root = tempfile.mkdtemp(prefix="jc-fixture-")
    fx = {"root": root}

    fx["keep"] = os.path.join(root, "keep.txt")
    with open(fx["keep"], "wb") as fh:
        fh.write(b"keep-me")  # 这个文件从头到尾不该被碰

    fx["locked"] = os.path.join(root, "locked.bin")
    fh = open(fx["locked"], "wb+")
    fh.write(b"locked-content")
    fh.flush()
    fx["locked_handle"] = fh  # 句柄不关，文件就是"被占用"

    fx["junk1"] = os.path.join(root, "junk1.log")
    fx["junk2"] = os.path.join(root, "junk2.log")
    for path, payload in ((fx["junk1"], b"a" * 2048), (fx["junk2"], b"b" * 1024)):
        with open(path, "wb") as fh2:
            fh2.write(payload)

    bulk = os.path.join(root, "bulk")
    os.makedirs(os.path.join(bulk, "sub"))
    for i in range(200):
        with open(os.path.join(bulk, f"f{i:03d}.tmp"), "wb") as fh2:
            fh2.write(b"x" * 32)
    with open(os.path.join(bulk, "sub", "c.bin"), "wb") as fh2:
        fh2.write(b"y" * 4096)
    fx["bulk"] = bulk
    fx["child"] = os.path.join(bulk, "f000.tmp")

    deep = os.path.join(root, "deep")
    fx["deep"] = deep
    fx["long_leaf"] = make_long_leaf(deep)

    pkg = os.path.join(root, "pkg")
    os.makedirs(os.path.join(pkg, "sub"))
    with open(os.path.join(pkg, "sub", "p.txt"), "wb") as fh2:
        fh2.write(b"p")
    fx["pkg"] = pkg
    fx["link"] = os.path.join(pkg, "link")
    fx["junction_ok"] = make_junction(fx["link"], os.path.join(pkg, "sub"))
    return fx


def remove_fixture(root, deep):
    if deep and os.path.exists(deep):
        remove_long_tree(deep)
    shutil.rmtree(root, ignore_errors=True)
    if os.path.exists(root):
        remove_long_tree(root)


def test_dry_run(fx, journal_dir):
    print("\n[dry-run：计划 / 裁剪 / TOO_LONG / 拒绝]")
    root = fx["root"]
    items = [
        # 子项故意排在父项前面：裁剪是整批算的，跟顺序无关
        make_item(os.path.join(fx["bulk"], "sub", "c.bin"), [root], id="p:grand", size=4096),
        make_item(fx["child"], [root], id="p:child", size=1),
        make_item(fx["bulk"], [root], id="p:bulk", kind="dir", delete_mode="truncate", size=1),
        make_item(fx["junk1"], [root], id="p:j1", size=1),
        make_item(fx["locked"], [root], id="p:locked", size=1),
        make_item(fx["long_leaf"], [root], id="p:long", size=1),
        make_item(fx["link"], [root], id="p:link", kind="dir", size=1),
        make_item(os.path.join(root, "outside.txt"), [r"C:\Windows"], id="p:out", size=1),
        # 前缀相似但不是子孙：bulkish 不能被 bulk 裁掉
        make_item(os.path.join(root, "bulkish", "a.tmp"), [root], id="p:sibling", size=1),
    ]
    journal = Journal(os.path.join(journal_dir, "journal.db"))
    report = execute(items, options=ExecuteOptions(dry_run=True, keep_recent_seconds=0), journal=journal)
    acts = by_id(report)

    check("dry_run 标记", report.dry_run is True)
    check("dry_run 时 verification 为 None", report.verification is None, str(report.verification))
    check("父项计划处理", acts["p:bulk"].status == "planned", acts["p:bulk"].status)
    check("子项被父项覆盖 -> skipped", acts["p:child"].status == "skipped", acts["p:child"].status)
    check("子项 code=COVERED_BY_PARENT", acts["p:child"].code == "COVERED_BY_PARENT", acts["p:child"].code)
    check("子项 error 指明父项", fx["bulk"] in acts["p:child"].error, acts["p:child"].error)
    check("孙项也被裁（子项排在父项前面也一样）",
          acts["p:grand"].status == "skipped" and acts["p:grand"].code == "COVERED_BY_PARENT",
          f"{acts['p:grand'].status}/{acts['p:grand'].code}")
    check("前缀相似不算子孙（bulkish 不裁）",
          acts["p:sibling"].status == "refused" and acts["p:sibling"].code == "GONE",
          f"{acts['p:sibling'].status}/{acts['p:sibling'].code}")
    check("被占用 -> skipped/LOCKED",
          acts["p:locked"].status == "skipped" and acts["p:locked"].code == "LOCKED",
          f"{acts['p:locked'].status}/{acts['p:locked'].code}")
    check("超长路径 -> refused/TOO_LONG",
          acts["p:long"].status == "refused" and acts["p:long"].code == "TOO_LONG",
          f"{acts['p:long'].status}/{acts['p:long'].code}")
    check("TOO_LONG 人话文案", "路径过长" in acts["p:long"].error, acts["p:long"].error)
    check("junction -> refused/REPARSE",
          acts["p:link"].status == "refused" and acts["p:link"].code == "REPARSE",
          f"{acts['p:link'].status}/{acts['p:link'].code}")
    check("越界 -> refused/OUT_OF_ROOT",
          acts["p:out"].status == "refused" and acts["p:out"].code == "OUT_OF_ROOT",
          f"{acts['p:out'].status}/{acts['p:out'].code}")
    check("refused 4 项", len(report.refused) == 4, [a.item_id for a in report.refused])
    check("failed 不含 refused", len(report.failed) == 0, [a.item_id for a in report.failed])
    check("skipped 3 项（覆盖 ×2 + 占用）", len(report.skipped) == 3,
          [a.item_id for a in report.skipped])
    check("计划 2 项", len(report.planned) == 2, [a.item_id for a in report.planned])
    check("所有 code 合规", not all_codes_ok(report), all_codes_ok(report))
    check("dry-run 不动文件", os.path.exists(fx["junk1"]) and os.path.exists(fx["bulk"]))
    check("dry-run 不写 journal", journal.recent_runs() == [] and journal.deleted_count() == 0)


def test_real_run(fx, journal_dir):
    print("\n[真删：裁剪生效 / 分账 / T6 校验 / fixture 收尾]")
    root = fx["root"]
    keep_before = open(fx["keep"], "rb").read()
    keep_mtime = os.stat(fx["keep"]).st_mtime_ns

    items = [
        make_item(fx["bulk"], [root], id="r:bulk", kind="dir", delete_mode="truncate", size=1),
        make_item(fx["child"], [root], id="r:child", size=1),
        make_item(fx["junk1"], [root], id="r:j1", size=2048),
        make_item(fx["junk2"], [root], id="r:j2", size=1024),
        make_item(fx["deep"], [root], id="r:deep", kind="dir", size=64),
        make_item(fx["pkg"], [root], id="r:pkg", kind="dir", size=16),
        make_item(fx["locked"], [root], id="r:locked", size=14),
        make_item(fx["long_leaf"], [root], id="r:long", size=64),
        make_item(fx["link"], [root], id="r:link", kind="dir", size=0),
    ]
    journal = Journal(os.path.join(journal_dir, "journal.db"))
    options = ExecuteOptions(dry_run=False, allow_direct_delete=True, keep_recent_seconds=0)
    report = execute(items, options=options, journal=journal)
    acts = by_id(report)

    check("bulk(truncate) 已处理", acts["r:bulk"].status == "deleted", acts["r:bulk"].status)
    check("truncate 清空内容、保留目录本体",
          os.path.isdir(fx["bulk"]) and os.listdir(fx["bulk"]) == [],
          str(os.listdir(fx["bulk"]) if os.path.isdir(fx["bulk"]) else "目录已被删"))
    check("同批子项没被重复执行 -> skipped",
          acts["r:child"].status == "skipped" and acts["r:child"].code == "COVERED_BY_PARENT",
          f"{acts['r:child'].status}/{acts['r:child'].code}")
    check("普通文件进回收站", acts["r:j1"].status == "deleted" and acts["r:j2"].status == "deleted",
          f"{acts['r:j1'].status}/{acts['r:j2'].status}")
    check("含长路径的目录 -> refused/TOO_LONG（否则会变永久删除）",
          acts["r:deep"].status == "refused" and acts["r:deep"].code == "TOO_LONG",
          f"{acts['r:deep'].status}/{acts['r:deep'].code}")
    check("被拒的目录原封不动",
          os.path.isdir(fx["deep"]) and exists_long(fx["long_leaf"]),
          acts["r:deep"].error)
    check("含 junction 的目录已移除",
          acts["r:pkg"].status == "deleted" and not os.path.exists(fx["pkg"]),
          f"{acts['r:pkg'].status}/{acts['r:pkg'].error}")
    check("被占用文件 -> skipped/LOCKED",
          acts["r:locked"].status == "skipped" and acts["r:locked"].code == "LOCKED",
          f"{acts['r:locked'].status}/{acts['r:locked'].code}")
    check("被占用文件仍在", os.path.exists(fx["locked"]))
    check("超长路径仍是 refused",
          acts["r:long"].status == "refused" and acts["r:long"].code == "TOO_LONG",
          f"{acts['r:long'].status}/{acts['r:long'].code}")
    check("junction 仍是 refused/REPARSE",
          acts["r:link"].status == "refused" and acts["r:link"].code == "REPARSE",
          f"{acts['r:link'].status}/{acts['r:link'].code}")
    check("failed 不含 refused（分账）",
          len(report.failed) == 0 and len(report.refused) == 3,
          f"failed={[a.item_id for a in report.failed]} refused={[a.item_id for a in report.refused]}")
    check("所有 code 合规", not all_codes_ok(report), all_codes_ok(report))

    verification = report.verification or {}
    check("verification 存在", isinstance(report.verification, dict), type(report.verification).__name__)
    check("verification 五个必需键齐全",
          {"before_items", "after_items", "delta_items", "deleted", "ok"} <= set(verification),
          sorted(verification))
    check("verification.deleted 与 deleted 数一致",
          verification.get("deleted") == len(report.deleted),
          f"{verification.get('deleted')} vs {len(report.deleted)}")
    check("verification.ok 与差值自洽",
          bool(verification.get("ok")) == (verification.get("delta_items") == verification.get("recycled")),
          str(verification))
    print(f"       verification={verification}")

    # 清空后的空目录本体再走一遍真删，收尾才干净（真实流程就是"先清内容、再删目录"）
    tail = execute([make_item(fx["bulk"], [root], id="r:bulk2", kind="dir",
                              delete_mode="direct", size=0)],
                   options=options)
    check("空目录本体已删",
          tail.actions[0].status == "deleted" and not os.path.exists(fx["bulk"]),
          f"{tail.actions[0].status}/{tail.actions[0].error}")

    remaining = sorted(os.listdir(root))
    check("executor 能删的都删了，只剩 keep.txt / 被占用文件 / 被拒的长路径目录",
          remaining == ["deep", "keep.txt", "locked.bin"], remaining)

    # deep 是 executor 按 TOO_LONG 拒绝处理的，测试自己用长路径前缀收尾（真实用户也是手动删）
    remove_long_tree(fx["deep"])
    remaining = sorted(os.listdir(root))
    check("fixture 只剩 keep.txt 和被占用文件",
          remaining == ["keep.txt", "locked.bin"], remaining)
    check("keep.txt 内容未变", open(fx["keep"], "rb").read() == keep_before)
    check("keep.txt mtime 未变", os.stat(fx["keep"]).st_mtime_ns == keep_mtime)
    check("真删写 journal", len(journal.recent_runs()) == 1 and journal.deleted_count() >= 1,
          f"runs={len(journal.recent_runs())} deleted={journal.deleted_count()}")


def test_parent_refused_no_trim(fx):
    print("\n[父项被拒 -> 子项不裁剪]")
    root = fx["root"]
    parent = os.path.join(root, "manualdir")
    os.makedirs(parent)
    child = os.path.join(parent, "c1.txt")
    sibling = os.path.join(parent, "c2.txt")
    for path in (child, sibling):
        with open(path, "wb") as fh:
            fh.write(b"c")

    items = [
        make_item(parent, [root], id="m:parent", kind="dir", delete_mode="manual", size=1),
        make_item(child, [root], id="m:child", size=1),
    ]
    report = execute(items, options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                  keep_recent_seconds=0))
    acts = by_id(report)
    check("父项 refused", acts["m:parent"].status == "refused", acts["m:parent"].status)
    check("父项 refused/MANUAL", acts["m:parent"].code == "MANUAL", acts["m:parent"].code)
    check("子项没被裁掉，照常执行",
          acts["m:child"].status == "deleted", f"{acts['m:child'].status}/{acts['m:child'].code}")
    check("子项文件已删", not os.path.exists(child))
    check("兄弟文件未被波及", os.path.exists(sibling))


def test_failed_vs_refused(fx):
    print("\n[失败与拒绝分账]")
    root = fx["root"]
    fail1 = os.path.join(root, "fail1.log")
    with open(fail1, "wb") as fh:
        fh.write(b"f")

    original = executor.move_to_recycle_bin
    executor.move_to_recycle_bin = lambda paths: {str(p): "错误码 0x0000000B" for p in paths}
    try:
        items = [
            make_item(fail1, [root], id="x:fail", size=1),
            make_item(fx["long_leaf"], [root], id="x:long", size=64),
            make_item(os.path.join(root, "outside2.txt"), [r"C:\Windows"], id="x:out", size=1),
        ]
        report = execute(items, options=ExecuteOptions(dry_run=False, keep_recent_seconds=0))
    finally:
        executor.move_to_recycle_bin = original

    acts = by_id(report)
    check("回收站报错 -> failed", acts["x:fail"].status == "failed", acts["x:fail"].status)
    check("failed 带 code", acts["x:fail"].code in ("RECYCLE_ERR", "IO"), acts["x:fail"].code)
    check("failed 只有 1 项", len(report.failed) == 1, [a.item_id for a in report.failed])
    check("refused 只有 2 项", len(report.refused) == 2, [a.item_id for a in report.refused])
    check("两账不相交",
          not ({a.item_id for a in report.failed} & {a.item_id for a in report.refused}))
    check("失败文件仍在地", os.path.exists(fail1))


def test_verification_mismatch(fx):
    print("\n[T6 校验不一致时留痕、不改状态]")
    root = fx["root"]
    target = os.path.join(root, "v1.log")
    with open(target, "wb") as fh:
        fh.write(b"v")

    original = executor.query_recycle_bin
    sequence = iter([(0, 10), (0, 99)])
    executor.query_recycle_bin = lambda drive="": next(sequence, (0, 99))
    try:
        report = execute([make_item(target, [root], id="v:1", size=1)],
                         options=ExecuteOptions(dry_run=False, keep_recent_seconds=0))
    finally:
        executor.query_recycle_bin = original

    act = report.actions[0]
    check("状态不受校验影响 -> deleted", act.status == "deleted", act.status)
    check("verification.ok=False", bool(report.verification and not report.verification["ok"]),
          str(report.verification))
    check("delta 如实记录", report.verification and report.verification["delta_items"] == 89,
          str(report.verification))
    check("error 末尾追加校验说明", "校验不一致" in act.error, act.error)


def test_empty_truncate(fx):
    print("\n[空目录 truncate -> skipped/EMPTY]")
    root = fx["root"]
    empty = os.path.join(root, "emptydir")
    os.makedirs(empty, exist_ok=True)
    report = execute([make_item(empty, [root], id="e:1", kind="dir",
                                delete_mode="truncate", size=0)],
                     options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                            keep_recent_seconds=0))
    act = report.actions[0]
    check("skipped/EMPTY", act.status == "skipped" and act.code == "EMPTY",
          f"{act.status}/{act.code}")
    check("空目录还在", os.path.isdir(empty))
    try:
        os.rmdir(empty)
    except OSError:
        pass


def test_long_descendant(fx):
    print("\n[目录内含超长子孙 -> refused/TOO_LONG，真删后文件还在]")
    root = fx["root"]
    holder = os.path.join(root, "holder")
    leaf = make_long_leaf(holder)  # holder 自己路径不长，里面才超长
    check("holder 自身路径不长", len(norm_path(holder)) < 260, str(len(norm_path(holder))))
    check("holder 内含超长路径", has_long_descendant(holder) == (True, True),
          str(has_long_descendant(holder)))

    # 预算 0 这条原先直接吃真实时钟：整个遍历可能在一个 monotonic tick（~100ns）里跑完，
    # "预算用尽"那条分支偶发不触发——本机实测 8 次里 7 次返回 (True, True)，测试自己会抖。
    # 这里把 util 里的单调时钟换成每次 +1s 的假钟，让"预算用尽"确定发生；断言原样不动。
    # （根因是 util.has_long_descendant 用 `elapsed > budget` 判预算，0 预算时它靠运气；
    #   util.py 不在本次改动范围，留给它的 owner。）
    from junkcleaner.core import util as util_mod

    real_monotonic = util_mod.time.monotonic
    ticks = {"t": 0.0}

    def fake_monotonic():
        ticks["t"] += 1.0
        return ticks["t"]

    util_mod.time.monotonic = fake_monotonic  # type: ignore[assignment]
    try:
        exhausted = has_long_descendant(holder, budget_seconds=0)
    finally:
        util_mod.time.monotonic = real_monotonic  # type: ignore[assignment]
    check("预算 0 -> 没查完", exhausted == (False, False), str(exhausted))

    items = [make_item(holder, [root], id="l:holder", kind="dir", size=64)]
    preview = execute(items, options=ExecuteOptions(dry_run=True, keep_recent_seconds=0))
    check("dry-run 就拦住", preview.actions[0].status == "refused"
          and preview.actions[0].code == "TOO_LONG",
          f"{preview.actions[0].status}/{preview.actions[0].code}")

    report = execute(items, options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                   keep_recent_seconds=0))
    act = report.actions[0]
    check("真删也 refused/TOO_LONG", act.status == "refused" and act.code == "TOO_LONG",
          f"{act.status}/{act.code}")
    check("文案点明会变永久删除", "永久删除" in act.error, act.error)
    check("真删后目录和长路径文件都在", os.path.isdir(holder) and exists_long(leaf))
    remove_long_tree(holder)


def test_long_budget_note(fx):
    print("\n[预算用尽 -> 放行但留说明]")
    root = fx["root"]
    target = os.path.join(root, "budgetdir")
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, "a.txt"), "wb") as fh:
        fh.write(b"a")

    original = executor.has_long_descendant
    executor.has_long_descendant = lambda path, budget_seconds=2.0: (False, False)
    try:
        report = execute([make_item(target, [root], id="b:1", kind="dir", size=1)],
                         options=ExecuteOptions(dry_run=True, keep_recent_seconds=0))
    finally:
        executor.has_long_descendant = original

    act = report.actions[0]
    check("预算用尽不拦（planned）", act.status == "planned", act.status)
    check("error 写明未完整检查", "未完整检查超长路径（预算用尽）" in act.error, act.error)
    check("dry-run 没动文件", os.path.isdir(target))
    shutil.rmtree(target, ignore_errors=True)


def test_ifileoperation():
    print("\n[IFileOperation 备用路径：开关默认关]")
    from junkcleaner.core import recycle

    folder = tempfile.mkdtemp(prefix="jc-fixture-ifo-")
    path = os.path.join(folder, "ifo.txt")
    with open(path, "wb") as fh:
        fh.write(b"i")
    check("开关默认关闭", recycle.use_ifileoperation is False)

    recycle.use_ifileoperation = True
    try:
        result = recycle.move_to_recycle_bin([path])
        codes = recycle.last_error_codes()
    finally:
        recycle.use_ifileoperation = False

    check("IFileOperation 移入回收站成功",
          result.get(path) == "" and not os.path.exists(path), str(result))
    check("last_error_codes 可查", codes.get(path) == "", str(codes))
    check("开关已复位", recycle.use_ifileoperation is False)
    shutil.rmtree(folder, ignore_errors=True)


def test_thread_local_codes():
    print("\n[last_error_codes 线程本地：两个线程各删各的，不串味]")
    import threading

    from junkcleaner.core import recycle

    folder = tempfile.mkdtemp(prefix="jc-fixture-tls-")
    ok_path = os.path.join(folder, "ok.txt")
    locked_path = os.path.join(folder, "locked.txt")
    with open(ok_path, "wb") as fh:
        fh.write(b"o")
    handle = open(locked_path, "wb+")
    handle.write(b"l")
    handle.flush()          # 句柄不关：这个文件一定"被占用" → LOCKED

    barrier = threading.Barrier(2, timeout=20)
    seen = {}
    errors = {}

    def worker(tag, target):
        try:
            recycle.reset_last_codes()
            result = recycle.move_to_recycle_bin([target])
            barrier.wait()          # 两边都写完才允许读：共享 dict 在这里一定串味
            seen[tag] = (dict(result), recycle.last_error_codes())
        except BaseException as exc:  # noqa: BLE001 —— 线程里的异常要带回主线程
            errors[tag] = f"{type(exc).__name__}: {exc}"
            try:
                barrier.abort()
            except Exception:
                pass

    try:
        threads = [threading.Thread(target=worker, args=("ok", ok_path), daemon=True),
                   threading.Thread(target=worker, args=("locked", locked_path), daemon=True)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)

        check("两个线程都跑完、没卡在 barrier",
              not errors and not any(t.is_alive() for t in threads), str(errors))
        if not errors:
            ok_result, ok_codes = seen["ok"]
            locked_result, locked_codes = seen["locked"]
            check("成功线程只看到自己的结果", ok_codes == {ok_path: ""}, str(ok_codes))
            check("占用线程只看到自己的 LOCKED",
                  locked_codes == {locked_path: "LOCKED"}, str(locked_codes))
            check("成功线程的结果里没有别人的路径", locked_path not in ok_codes, str(ok_codes))
            check("占用线程的结果里没有别人的路径", ok_path not in locked_codes, str(locked_codes))
            check("成功线程真把文件删了",
                  not os.path.exists(ok_path) and ok_result.get(ok_path) == "", str(ok_result))
            check("占用线程的文件没被删、原因是被占用",
                  os.path.exists(locked_path) and "占用" in locked_result.get(locked_path, ""),
                  str(locked_result))

        # 单线程行为与改之前完全一致：一批一次调用，表里只有这一批的路径
        single = os.path.join(folder, "single.txt")
        with open(single, "wb") as fh:
            fh.write(b"s")
        recycle.reset_last_codes()
        recycle.move_to_recycle_bin([single])
        check("单线程：成功一条 → {path: 空串}", recycle.last_error_codes() == {single: ""},
              str(recycle.last_error_codes()))
        recycle.move_to_recycle_bin([])
        check("空批次也清表（与旧行为一致）", recycle.last_error_codes() == {},
              str(recycle.last_error_codes()))

        copy = recycle.last_error_codes()
        copy["伪造"] = "LOCKED"
        check("last_error_codes 返回的是副本", recycle.last_error_codes() == {},
              str(recycle.last_error_codes()))

        recycle.reset_last_codes()
        check("reset_last_codes 能清当前线程", recycle.last_error_codes() == {},
              str(recycle.last_error_codes()))
        check("线程本地表不影响 recycle 的模块开关", recycle.use_ifileoperation is False)
        check("_LAST_CODES 已不存在（不再是模块级 dict）",
              not hasattr(recycle, "_LAST_CODES"), "还有 _LAST_CODES")
    finally:
        try:
            handle.close()
        except Exception:
            pass
        shutil.rmtree(folder, ignore_errors=True)


def test_cli_io_switch():
    print("\n[CLI --io：显式打开 IFileOperation，真删一次并打印结果]")
    import contextlib
    import io as _io
    import json
    import types

    import cli
    from junkcleaner.core import recycle
    from junkcleaner.core.models import ScanReport

    folder = tempfile.mkdtemp(prefix="jc-fixture-cli-io-")
    try:
        target = os.path.join(folder, "io-cli.txt")
        with open(target, "wb") as fh:
            fh.write(b"i" * 32)
        report = ScanReport(items=[make_item(target, [folder], id="io:1", size=32)])
        repfile = os.path.join(folder, "report.json")
        with open(repfile, "w", encoding="utf-8") as fh:
            json.dump(report.to_dict(), fh, ensure_ascii=False)

        args = types.SimpleNamespace(report=repfile, ids=["io:1"], ids_file=None,
                                     dry_run=False, yes=True, direct=False, keep_recent=0,
                                     db=None, no_journal=True, json=None, io=True)
        buf = _io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.cmd_clean(args)
        out_text = buf.getvalue()

        check("--io 跑完把全局开关复位", recycle.use_ifileoperation is False)
        check("--io 在输出里点明走了 COM 路径", "IFileOperation" in out_text, out_text[-300:])

        if not os.path.exists(target):
            check("--io 完成了一次真实删除（fixture 内）", code == 0, f"exit={code}")
            check("--io 输出写明进了回收站", "已移入回收站" in out_text, out_text[-400:])
        else:
            lines = [ln for ln in out_text.splitlines() if "io:1" in ln]
            readable = bool(lines) and any(
                ("RECYCLE_ERR" in ln or "错误码" in ln or "占用" in ln or "拒绝访问" in ln)
                for ln in lines
            )
            check("--io 没删成，但给出了可读原因（不是空串/不是裸异常）", readable, str(lines))
            print("       --io 失败原因：")
            for line in lines:
                print(f"       | {line}")

        print("       --io 输出末尾：")
        for line in out_text.strip().splitlines()[-7:]:
            print(f"       | {line}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


class _FakeCancel:
    """鸭子类型的取消令牌：只有 .cancelled()，不依赖 scanner。"""
    def __init__(self, after=0):
        self.calls = 0
        self.after = after

    def cancelled(self):
        self.calls += 1
        return self.calls > self.after


def test_measure_cancel():
    print("\n[measure_path 取消 / 默认行为不变]")
    from junkcleaner.core.util import measure_path

    folder = tempfile.mkdtemp(prefix="jc-fixture-measure-")
    flat = os.path.join(folder, "flat")
    os.makedirs(flat)
    total = 2100  # 过 2048 才能碰到条目级检查点
    for i in range(total):
        with open(os.path.join(flat, f"m{i:04d}.bin"), "wb") as fh:
            fh.write(b"1234")
    try:
        first = measure_path(flat, cancel=_FakeCancel(after=0))
        check("第一次就取消 -> cancelled", first.cancelled is True, str(first.cancelled))
        check("第一次就取消 -> 几乎没量", first.files == 0 and first.size == 0,
              f"files={first.files} size={first.size}")
        check("第一次就取消 -> 不抛异常、不误报截断", first.truncated is False, str(first.truncated))

        late = measure_path(flat, cancel=_FakeCancel(after=1))
        check("第 N 次取消 -> cancelled", late.cancelled is True, str(late.cancelled))
        check("第 N 次取消 -> 提前返回（只量了一部分）",
              0 < late.files < total, f"files={late.files}/{total}")
        check("第 N 次取消 -> truncated 语义不炸", late.truncated is False, str(late.truncated))

        full = measure_path(flat)
        check("不传 cancel -> 行为不变",
              full.cancelled is False and full.files == total and full.size == total * 4
              and full.truncated is False,
              f"cancelled={full.cancelled} files={full.files} size={full.size}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def test_changed_snapshot():
    print("\n[扫描后文件变了 -> skipped/CHANGED]")
    root = tempfile.mkdtemp(prefix="jc-fixture-changed-")
    try:
        path = os.path.join(root, "installer.exe")
        with open(path, "wb") as fh:
            fh.write(b"n" * 4096)
        stale = make_item(path, [root], id="c:stale", delete_mode="direct", size=1, mtime=1.0)
        report = execute([stale], options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                         keep_recent_seconds=0))
        act = report.actions[0]
        check("size/mtime 对不上 -> skipped", act.status == "skipped", f"{act.status}/{act.code}")
        check("code=CHANGED", act.code == "CHANGED", act.code)
        check("新文件保留", os.path.exists(path))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_junction_escape_refused():
    print("\n[真实路径越界（junction 穿越）-> refused/OUT_OF_ROOT]")
    root = tempfile.mkdtemp(prefix="jc-fixture-escape-")
    try:
        allowed = os.path.join(root, "allowed")
        outside = os.path.join(root, "outside")
        os.makedirs(allowed)
        os.makedirs(outside)
        victim = os.path.join(outside, "victim.bin")
        with open(victim, "wb") as fh:
            fh.write(b"v" * 64)
        link = os.path.join(allowed, "link")
        if not make_junction(link, outside):
            print("       SKIP 本机不支持 mklink /J")
            return
        path = os.path.join(link, "victim.bin")
        target = make_item(path, [allowed], id="j:1", delete_mode="direct", size=64)
        report = execute([target], options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                          keep_recent_seconds=0))
        act = report.actions[0]
        check("字面在根内、真实在根外 -> refused",
              act.status == "refused", f"{act.status}/{act.code}")
        check("code=OUT_OF_ROOT", act.code == "OUT_OF_ROOT", act.code)
        check("error 点明链接穿越", "真实路径在授权根外" in act.error, act.error)
        check("根外文件没被删", os.path.exists(victim))
    finally:
        try:
            os.rmdir(os.path.join(root, "allowed", "link"))
        except OSError:
            pass
        shutil.rmtree(root, ignore_errors=True)


def test_journal_failure_keeps_result():
    print("\n[审计写失败 -> 结果照常返回 + notes 留痕]")
    import sqlite3 as _sqlite3

    class BoomJournal:
        def start_run(self, *args, **kwargs):
            return 1

        def record_actions(self, run_id, actions):
            raise _sqlite3.OperationalError("database is locked")

        def finish_run(self, *args, **kwargs):
            raise _sqlite3.OperationalError("database is locked")

    root = tempfile.mkdtemp(prefix="jc-fixture-jfail-")
    try:
        path = os.path.join(root, "one.bin")
        with open(path, "wb") as fh:
            fh.write(b"x" * 16)
        report = execute([make_item(path, [root], id="jf:1", delete_mode="direct", size=16)],
                         options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                keep_recent_seconds=0),
                         journal=BoomJournal())
        check("不抛异常、删除照常", len(report.deleted) == 1 and not os.path.exists(path),
              [a.status for a in report.actions])
        check("notes 记了审计失败", any("审计写入失败" in n for n in report.notes), str(report.notes))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_truncate_freed_not_overstated():
    print("\n[truncate 释放量按真正删掉的字节算]")
    root = tempfile.mkdtemp(prefix="jc-fixture-freed-")
    try:
        trunc = os.path.join(root, "trunc")
        os.makedirs(trunc)
        old = os.path.join(trunc, "old.bin")
        recent = os.path.join(trunc, "recent.bin")
        with open(old, "wb") as fh:
            fh.write(b"a" * (1024 * 1024))
        with open(recent, "wb") as fh:
            fh.write(b"b" * (2 * 1024 * 1024))
        past = __import__("time").time() - 3600
        os.utime(old, (past, past))
        os.utime(trunc, (past, past))  # 父目录本身也得是"旧"的，否则 RECENT 会先拦它
        parent = make_item(trunc, [root], id="f:parent", kind="dir", delete_mode="truncate",
                           size=3 * 1024 * 1024)
        report = execute([parent], options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                          keep_recent_seconds=900))
        act = report.actions[0]
        check("freed 不含被保留窗口跳过的字节",
              report.freed_bytes <= 1024 * 1024 + 8192, f"freed={report.freed_bytes}")
        check("action.size 与 freed 一致", act.size == report.freed_bytes, str(act.size))
        check("近期文件还在", os.path.exists(recent))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_coverage_decided_by_real_state():
    print("\n[父项没删掉的子项不报 COVERED_BY_PARENT]")
    root = tempfile.mkdtemp(prefix="jc-fixture-cover-")
    try:
        trunc = os.path.join(root, "trunc")
        os.makedirs(trunc)
        old = os.path.join(trunc, "old.bin")
        recent = os.path.join(trunc, "recent.bin")
        with open(old, "wb") as fh:
            fh.write(b"a" * 1024)
        with open(recent, "wb") as fh:
            fh.write(b"b" * 2048)
        past = __import__("time").time() - 3600
        os.utime(old, (past, past))
        os.utime(trunc, (past, past))
        items = [
            make_item(trunc, [root], id="cv:parent", kind="dir", delete_mode="truncate", size=3072),
            make_item(recent, [root], id="cv:child", size=2048),
        ]
        report = execute(items, options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                       keep_recent_seconds=900))
        child = by_id(report)["cv:child"]
        check("父项跳过的子项不报覆盖",
              not (child.code == "COVERED_BY_PARENT" and os.path.exists(recent)),
              f"{child.status}/{child.code}，recent 存在={os.path.exists(recent)}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_long_scan_count():
    print("\n[只有真正要处理的目录才扫超长子孙]")
    root = tempfile.mkdtemp(prefix="jc-fixture-count-")
    try:
        parent = os.path.join(root, "parent")
        os.makedirs(parent)
        items = [make_item(parent, [root], id="s:parent", kind="dir", delete_mode="truncate", size=1)]
        for i in range(3):
            sub = os.path.join(parent, f"sub{i}")
            os.makedirs(sub)
            with open(os.path.join(sub, "f.bin"), "wb") as fh:
                fh.write(b"x" * 32)
            items.append(make_item(sub, [root], id=f"s:{i}", kind="dir", size=32))
            grand = os.path.join(sub, "grand")
            os.makedirs(grand)
            items.append(make_item(grand, [root], id=f"g:{i}", kind="dir", size=0))

        calls = []
        original = executor.has_long_descendant

        def counted(path, budget_seconds=2.0):
            calls.append(path)
            return original(path, budget_seconds)

        executor.has_long_descendant = counted
        try:
            report = execute(items, options=ExecuteOptions(dry_run=True, keep_recent_seconds=0))
        finally:
            executor.has_long_descendant = original
        covered = [a.item_id for a in report.actions if a.code == "COVERED_BY_PARENT"]
        check("被覆盖的子项不扫子树（只扫 1 次）", len(calls) == 1, f"实际 {len(calls)} 次")
        check("6 个子项都被判覆盖", len(covered) == 6, str(covered))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_journal_schema():
    print("\n[审计库带上 code / verification]")
    import sqlite3

    root = tempfile.mkdtemp(prefix="jc-fixture-schema-")
    try:
        path = os.path.join(root, "s.bin")
        with open(path, "wb") as fh:
            fh.write(b"s" * 8)
        db = os.path.join(root, "journal.db")
        journal = Journal(db)
        execute([make_item(path, [root], id="js:1", delete_mode="direct", size=8)],
                options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                       keep_recent_seconds=0),
                journal=journal)
        conn = sqlite3.connect(db)
        try:
            action_cols = [r[1] for r in conn.execute("PRAGMA table_info(actions)")]
            run_cols = [r[1] for r in conn.execute("PRAGMA table_info(runs)")]
            row = conn.execute("SELECT status, code FROM actions ORDER BY id DESC LIMIT 1").fetchone()
            run = conn.execute("SELECT verification FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            conn.close()
        check("actions 有 code 列", "code" in action_cols, str(action_cols))
        check("runs 有 verification 列", "verification" in run_cols, str(run_cols))
        check("deleted 记录带空 code", row is not None and row[0] == "deleted" and row[1] == "",
              str(row))
        check("verification 落库成 JSON", bool(run and run[0] and "delta_items" in run[0]),
              str(run))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_recent_global():
    print("\n[保留窗口对普通条目全局生效]")
    root = tempfile.mkdtemp(prefix="jc-fixture-recent-")
    try:
        fresh = os.path.join(root, "fresh.bin")
        old = os.path.join(root, "old.bin")
        for path in (fresh, old):
            with open(path, "wb") as fh:
                fh.write(b"x" * 32)
        past = time.time() - 3600
        os.utime(old, (past, past))

        report = execute([make_item(fresh, [root], id="rc:fresh", size=32),
                          make_item(old, [root], id="rc:old", size=32)],
                         options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                keep_recent_seconds=900))
        acts = by_id(report)
        check("刚改过的 -> skipped/RECENT",
              acts["rc:fresh"].status == "skipped" and acts["rc:fresh"].code == "RECENT",
              f"{acts['rc:fresh'].status}/{acts['rc:fresh'].code}")
        check("error 说清是保留窗口",
              "最近" in acts["rc:fresh"].error and "改动过" in acts["rc:fresh"].error,
              acts["rc:fresh"].error)
        check("刚改过的没被删、旧文件照删",
              os.path.exists(fresh) and acts["rc:old"].status == "deleted"
              and not os.path.exists(old),
              f"{acts['rc:old'].status}")

        zero = execute([make_item(fresh, [root], id="rc:zero", size=32)],
                       options=ExecuteOptions(dry_run=True, keep_recent_seconds=0))
        check("keep_recent_seconds=0 -> 不拦（预览 planned）",
              zero.actions[0].status == "planned", zero.actions[0].status)
        check("dry-run 也走同一条路（文件没动）", os.path.exists(fresh))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    fixture = build_fixture()
    journal_dir = tempfile.mkdtemp(prefix="jc-fixture-journal-")
    root = fixture["root"]
    deep = fixture["deep"]
    try:
        check("fixture 有 200 个文件",
              len([n for n in os.listdir(fixture["bulk"]) if n.startswith("f")]) == 200)
        check("fixture 有 junction", fixture["junction_ok"] and is_reparse_point(fixture["link"]))
        check("fixture 有 >260 字符路径", len(norm_path(fixture["long_leaf"])) >= 260,
              str(len(norm_path(fixture["long_leaf"]))))
        check("普通目录没有超长子孙", has_long_descendant(fixture["bulk"]) == (False, True),
              str(has_long_descendant(fixture["bulk"])))

        test_dry_run(fixture, journal_dir)
        test_real_run(fixture, journal_dir)
        test_parent_refused_no_trim(fixture)
        test_failed_vs_refused(fixture)
        test_verification_mismatch(fixture)
        test_empty_truncate(fixture)
        test_long_descendant(fixture)
        test_long_budget_note(fixture)
        test_ifileoperation()
        test_thread_local_codes()
        test_cli_io_switch()
        test_measure_cancel()
        test_changed_snapshot()
        test_recent_global()
        test_junction_escape_refused()
        test_journal_failure_keeps_result()
        test_truncate_freed_not_overstated()
        test_coverage_decided_by_real_state()
        test_long_scan_count()
        test_journal_schema()
    except Exception:
        traceback.print_exc()
        globals()["FAILED"] += 1
    finally:
        try:
            fixture["locked_handle"].close()
        except Exception:
            pass
        remove_fixture(root, deep)
        shutil.rmtree(journal_dir, ignore_errors=True)

    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
