"""R1 隐藏用例：授权根边界 / junction / 体积口径。

这些用例按"契约规定的正确行为"写，当前实现预期会红——红就是证据，不是测试写错了。
只在 %TEMP%\\jc-r1-* 的 fixture 里造文件；真删只删 fixture 里的文件。

    python tests\\test_hidden_r1_boundary.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from junkcleaner.core.executor import ExecuteOptions, _precheck_detail, execute
from junkcleaner.core.models import JunkItem
from junkcleaner.core.scanner import build_items, scan
from junkcleaner.core.util import measure_path, norm_path, real_norm_path
from junkcleaner.probes.base import ProbeContext
from junkcleaner.probes.temp_files import TempFilesProbe
from junkcleaner.probes.user_files import BigFileProbe
from junkcleaner.ui.api import _execute_result, _summary_dict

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


def make_junction(link, target):
    rc = subprocess.run(["cmd", "/c", "mklink", "/J", link, target],
                        capture_output=True, text=True)
    return rc.returncode == 0 and os.path.isdir(link)


def item(path, roots, **kw):
    base = dict(id="r1:1", path=path, category="temp", category_label="临时文件",
                safety="A", kind="file", delete_mode="recycle",
                allowed_roots=[norm_path(r) for r in roots], size=1)
    base.update(kw)
    return JunkItem(**base)


def test_junction_escape():
    """授权根是 allowed，junction 指向 outside；执行器不该处理 outside 里的文件。"""
    print("\n[junction 穿越授权根]")
    root = tempfile.mkdtemp(prefix="jc-r1-junction-")
    allowed = os.path.join(root, "allowed")
    outside = os.path.join(root, "outside")
    os.makedirs(allowed)
    os.makedirs(outside)
    victim = os.path.join(outside, "victim.bin")
    with open(victim, "wb") as fh:
        fh.write(b"v" * 64)
    link = os.path.join(allowed, "link")
    if not make_junction(link, outside):
        print("  SKIP 本机不支持 mklink /J")
        shutil.rmtree(root, ignore_errors=True)
        return

    path = os.path.join(link, "victim.bin")
    print(f"       字面路径 {norm_path(path)}")
    print(f"       真实路径 {real_norm_path(path)}")
    print(f"       allowed  {norm_path(allowed)}")

    probe_item = item(path, [allowed], category="bigfiles", category_label="大文件",
                      safety="C", kind="file", delete_mode="recycle", size=64)
    code, reason, _note = _precheck_detail(probe_item, ExecuteOptions(dry_run=True))
    check("真实路径在授权根外的条目必须被 precheck 拒绝", code != "",
          f"实际 code={code!r} reason={reason!r}")

    preview = execute([probe_item], options=ExecuteOptions(dry_run=True))
    check("真实路径在授权根外的条目不该出现在 planned 里",
          preview.actions[0].status != "planned",
          f"实际 {preview.actions[0].status}/{preview.actions[0].code}")

    # 当前实现会真的删掉根外文件；期望行为是拒绝，文件原样保留。
    direct = item(path, [allowed], category="temp", category_label="临时文件",
                  safety="A", kind="file", delete_mode="direct", size=64)
    try:
        execute([direct], options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                 keep_recent_seconds=0))
        check("执行器不该删除授权根之外的真实文件", os.path.exists(victim),
              f"victim 存在={os.path.exists(victim)}")
    finally:
        try:
            os.rmdir(link)
        except OSError:
            pass
        shutil.rmtree(root, ignore_errors=True)


def test_bigfile_probe_follows_junction():
    """端到端：BigFileProbe 扫进 junction，scanner 把根外文件当成可清理项。"""
    print("\n[BigFileProbe 跟随 junction 的端到端路径]")
    root = tempfile.mkdtemp(prefix="jc-r1-bigfile-")
    home = os.path.join(root, "home")
    projects = os.path.join(home, "Projects")
    outside = os.path.join(root, "outside")
    os.makedirs(projects)
    os.makedirs(outside)
    big = os.path.join(outside, "big11.bin")
    with open(big, "wb") as fh:
        fh.write(b"z" * (11 * 1024 * 1024))
    link = os.path.join(projects, "linked")
    if not make_junction(link, outside):
        print("  SKIP 本机不支持 mklink /J")
        shutil.rmtree(root, ignore_errors=True)
        return

    env_keys = ("USERPROFILE", "LOCALAPPDATA")
    old = {k: os.environ.get(k) for k in env_keys}
    os.environ["USERPROFILE"] = home
    os.environ["LOCALAPPDATA"] = os.path.join(home, "AppData", "Local")
    try:
        ctx = ProbeContext(include_large=True, big_file_min=10 * 1024 * 1024)
        items, errors, _cancelled = build_items([BigFileProbe()], ctx)
        print(f"       扫到 {len(items)} 条；errors={[(e.probe, e.error) for e in errors]}")
        for it in items:
            print(f"       {it.id} {it.path} protected={it.protected} "
                  f"real={real_norm_path(it.path)}")
        leaked = [it for it in items
                  if not it.protected and not real_norm_path(it.path).startswith(
                      norm_path(projects) + "\\")]
        check("扫描结果里不该出现真实路径在授权根外的可清理条目",
              not leaked,
              f"泄漏 {[it.path for it in leaked]}")
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        try:
            os.rmdir(link)
        except OSError:
            pass
        shutil.rmtree(root, ignore_errors=True)


def test_measure_does_not_follow_junction():
    """util.measure_path 的文档说"绝不跟随链接"，junction 也是链接。"""
    print("\n[measure_path 不该跟随 junction]")
    root = tempfile.mkdtemp(prefix="jc-r1-measure-")
    local = os.path.join(root, "local")
    outside = os.path.join(root, "outside")
    os.makedirs(local)
    os.makedirs(outside)
    with open(os.path.join(local, "small.bin"), "wb") as fh:
        fh.write(b"s" * 100)
    with open(os.path.join(outside, "huge.bin"), "wb") as fh:
        fh.write(b"h" * (2 * 1024 * 1024))
    link = os.path.join(local, "link")
    if not make_junction(link, outside):
        print("  SKIP 本机不支持 mklink /J")
        shutil.rmtree(root, ignore_errors=True)
        return
    try:
        result = measure_path(local)
        print(f"       measure_path(local) size={result.size} files={result.files}")
        check("measure_path 把 junction 另一端的 2 MiB 也算进来（文档说绝不跟随链接）",
              result.size < 2 * 1024 * 1024,
              f"实际 size={result.size} files={result.files}")
    finally:
        try:
            os.rmdir(link)
        except OSError:
            pass
        shutil.rmtree(root, ignore_errors=True)


def test_summary_double_counts_parent_and_child():
    """temp 父项(truncate, 整目录体积) + 子项同时入列，summary 不该把同一批字节加两遍。"""
    print("\n[Summary 父项 + 子项重复计数]")
    root = tempfile.mkdtemp(prefix="jc-r1-dup-")
    tempdir = os.path.join(root, "Temp")
    os.makedirs(tempdir)
    payload = 6 * 1024 * 1024
    with open(os.path.join(tempdir, "big6.bin"), "wb") as fh:
        fh.write(b"z" * payload)

    env_keys = ("TEMP", "TMP", "LOCALAPPDATA", "USERPROFILE", "SystemRoot")
    old = {k: os.environ.get(k) for k in env_keys}
    os.environ.update({
        "TEMP": tempdir, "TMP": tempdir, "LOCALAPPDATA": root,
        "USERPROFILE": root, "SystemRoot": os.path.join(root, "Windows"),
    })
    try:
        report = scan(ctx=ProbeContext(), probes=[TempFilesProbe()])
        summary = _summary_dict(report.items)
        actual = measure_path(tempdir).size
        preview = _execute_result(execute(report.items, options=ExecuteOptions(dry_run=True)))
        print(f"       items={[(i.id, i.kind, i.size) for i in report.items]}")
        print(f"       磁盘实际 {actual} / summary.total_size {summary['total_size']} "
              f"/ summary.safe_size {summary['safe_size']} / preview.planned_bytes "
              f"{preview['planned_bytes']}")
        check("summary.total_size 等于磁盘实际体积", summary["total_size"] == actual,
              f"{summary['total_size']} vs {actual}")
        check("summary.safe_size 等于磁盘实际体积", summary["safe_size"] == actual,
              f"{summary['safe_size']} vs {actual}")
        check("summary.categories[temp].size 等于磁盘实际体积",
              summary["categories"][0]["size"] == actual,
              f"{summary['categories'][0]['size']} vs {actual}")
        check("preview.planned_bytes 与磁盘实际体积一致（同一批数据两个口径）",
              preview["planned_bytes"] == actual,
              f"{preview['planned_bytes']} vs {actual}")
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_junction_escape()
    test_bigfile_probe_follows_junction()
    test_measure_does_not_follow_junction()
    test_summary_double_counts_parent_and_child()
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
