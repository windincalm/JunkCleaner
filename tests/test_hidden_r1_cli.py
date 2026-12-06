"""R1 隐藏用例：CLI 的 unknown id / 退出码 / --yes 降级。

    python tests\\test_hidden_r1_cli.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from junkcleaner.core.models import JunkItem, ScanReport
from junkcleaner.core.util import norm_path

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


def run(args, cwd=ROOT):
    proc = subprocess.run([sys.executable, "cli.py"] + args, cwd=cwd,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")
    return proc


def test_cli_unknown_ids():
    print("\n[CLI unknown id：打印 / 退出码 / JSON refused]")
    root = tempfile.mkdtemp(prefix="jc-r1-cli-")
    try:
        path = os.path.join(root, "v.bin")
        with open(path, "wb") as fh:
            fh.write(b"v" * 32)
        report = ScanReport(items=[
            JunkItem(id="temp:0001", path=path, category="temp",
                     category_label="临时文件", safety="A", kind="file",
                     delete_mode="recycle", allowed_roots=[norm_path(root)], size=32)
        ], started_at=1.0, finished_at=2.0)
        report_path = os.path.join(root, "report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(report.to_dict(), fh, ensure_ascii=False)

        out_json = os.path.join(root, "out.json")
        proc = run(["clean", report_path, "--ids", "ghost:9999", "--no-dry-run",
                    "--yes", "--no-journal", "--json", out_json])
        print(f"       rc={proc.returncode}")
        print("       " + "\n       ".join(proc.stdout.strip().splitlines()))
        payload = {}
        if os.path.exists(out_json):
            with open(out_json, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
        print(f"       json: refused_count={payload.get('refused_count')} "
              f"total_actions={payload.get('total_actions')} "
              f"actions={payload.get('actions')}")
        check("全部 id 都不存在时退出码应为非 0", proc.returncode != 0,
              f"实际 rc={proc.returncode}")
        check("全部 id 都不存在时 JSON 应记 refused（与 api 的 UNKNOWN_ID 同口径）",
              payload.get("refused_count") == 1,
              f"实际 refused_count={payload.get('refused_count')}")

        proc = run(["clean", report_path, "--ids", "ghost:9999,temp:0001",
                    "--dry-run", "--no-journal"])
        check("混合 id 时 missing 会被打印出来", "ghost:9999" in proc.stdout,
              proc.stdout[-200:])
        print(f"       混合 id rc={proc.returncode}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_cli_no_yes_degrades():
    print("\n[--no-dry-run 但没有 --yes：静默降级？]")
    root = tempfile.mkdtemp(prefix="jc-r1-cli-yes-")
    try:
        path = os.path.join(root, "keep.bin")
        with open(path, "wb") as fh:
            fh.write(b"k" * 32)
        report = ScanReport(items=[
            JunkItem(id="temp:0001", path=path, category="temp",
                     category_label="临时文件", safety="A", kind="file",
                     delete_mode="recycle", allowed_roots=[norm_path(root)], size=32)
        ], started_at=1.0, finished_at=2.0)
        report_path = os.path.join(root, "report.json")
        with open(report_path, "w", encoding="utf-8") as fh:
            json.dump(report.to_dict(), fh, ensure_ascii=False)

        proc = run(["clean", report_path, "--ids", "temp:0001", "--no-dry-run",
                    "--no-journal"])
        print("       " + "\n       ".join(proc.stdout.strip().splitlines()))
        check("没有 --yes 时输出仍明确写着 DRY-RUN", "DRY-RUN" in proc.stdout,
              proc.stdout[-300:])
        check("没有 --yes 时不应该真删", os.path.exists(path),
              f"文件存在={os.path.exists(path)}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    test_cli_unknown_ids()
    test_cli_no_yes_degrades()
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
