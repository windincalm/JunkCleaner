"""契约矩阵自检（lead 的验收工具，不属于任何 agent 的交付）。

对照 web/CONTRACT.md v2 检查三件事：
  1. 前端声明要调的方法，api.py 里真的有
  2. api.py 暴露的方法，前端至少调用一次（不然就是死接口）
  3. Item / Summary / ExecuteResult 的字段，后端实际吐出来的有没有少

用法：python tests\\acceptance_matrix.py
退出码：0 全过，1 有缺口（只报缺口，不修）
"""

from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

CONTRACT = os.path.join(ROOT, "junkcleaner", "web", "CONTRACT.md")
API_PY = os.path.join(ROOT, "junkcleaner", "ui", "api.py")
APP_JS = os.path.join(ROOT, "junkcleaner", "web", "app.js")

# 契约 §1 表格里声明的 9 个方法（写死，改契约要同时改这里）
CONTRACT_METHODS = [
    "scan_start", "scan_status", "scan_cancel", "scan",
    "dry_run", "execute", "get_rules", "reveal", "version", "export",
]

ITEM_KEYS = [
    "id", "category", "category_label", "name", "path", "size", "size_text",
    "safety", "tier", "tier_label", "what", "impact", "short",
    "selectable", "protected", "protect_reason", "protect_code",
    "locked", "note", "delete_mode", "mode_label",
    "files", "kind", "truncated", "mtime", "parent",
]

SUMMARY_KEYS = [
    "total_items", "total_size", "total_size_text",
    "safe_items", "safe_size", "safe_size_text",
    "selectable_items", "selectable_size", "selectable_size_text",
    "report_items", "report_size", "report_size_text", "categories",
]

CATEGORY_KEYS = [
    "id", "label", "count", "size", "size_text", "tier", "tier_label",
    "what", "impact", "short", "selectable_count", "selectable_size", "report_count",
]

EXECUTE_KEYS = [
    "ok", "dry_run", "actions", "deleted_count", "freed_bytes", "freed_text",
    "failed_count", "refused_count", "skipped_count", "planned_count",
    "planned_bytes", "planned_text", "total_actions", "duration_sec",
]

ACTION_KEYS = [
    "item_id", "path", "status", "code", "size", "size_text",
    "error", "mode", "mode_label", "category", "safety",
]

problems: list[str] = []


def missing(name: str, got, want) -> None:
    lack = [k for k in want if k not in got]
    if lack:
        problems.append(f"{name} 缺字段：{', '.join(lack)}")


def check_methods() -> None:
    import inspect

    from junkcleaner.ui.api import Api

    exposed = {
        n for n, _ in inspect.getmembers(Api, predicate=inspect.isfunction)
        if not n.startswith("_")
    }
    for m in CONTRACT_METHODS:
        if m not in exposed:
            problems.append(f"api.Api 缺方法：{m}")
    for m in sorted(exposed - set(CONTRACT_METHODS)):
        problems.append(f"api.Api 多出契约外的方法：{m}")

    src = open(APP_JS, encoding="utf-8").read()
    called = set(re.findall(r"callApi\(\s*['\"]([a-z_]+)['\"]", src))
    called |= set(re.findall(r"api\.([a-z_]+)\(", src))
    for m in CONTRACT_METHODS:
        if m in ("scan",):        # 兼容接口，Web 用 scan_start/status/cancel，不强制调用
            continue
        if m not in called:
            problems.append(f"前端一次都没调用：{m}")


def check_shapes() -> None:
    from junkcleaner.core.models import ActionResult, JunkItem, ScanReport
    from junkcleaner.ui import api as api_mod

    item = JunkItem(id="temp:0001", path=r"C:\Windows\Temp\x", category="temp",
                    category_label="临时文件", size=1024)
    missing("_item_dict", api_mod._item_dict(item), ITEM_KEYS)
    summary = api_mod._summary_dict([item])
    missing("_summary_dict", summary, SUMMARY_KEYS)
    if summary.get("categories"):
        missing("_summary_dict.categories[]", summary["categories"][0], CATEGORY_KEYS)

    report_cls = ScanReport()
    if not str(report_cls.version):
        problems.append("ScanReport.version 是空的")

    action = ActionResult("temp:0001", r"C:\x", "temp", "A", "recycle", 10, "deleted")
    missing("_action_dict", api_mod._action_dict(action), ACTION_KEYS)

    from junkcleaner.core.executor import ExecuteReport

    missing("_execute_result", api_mod._execute_result(ExecuteReport()), EXECUTE_KEYS)


def check_contract_doc() -> None:
    doc = open(CONTRACT, encoding="utf-8").read()
    declared = set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", doc, re.M))
    lack = [m for m in CONTRACT_METHODS if m not in declared]
    if lack:
        problems.append(f"CONTRACT.md 没写这些方法：{', '.join(lack)}")


def check_protect_codes() -> None:
    """受保护条目必须带 §5 的错误码，不能全靠 api 兜底成 PROTECTED。"""
    from junkcleaner.core.scanner import scan

    allowed = {"MANUAL", "PROTECTED", "OUT_OF_ROOT", "REPARSE"}
    report = scan()
    bad = [i.id for i in report.items if i.protected and i.protect_code not in allowed]
    if bad:
        problems.append(f"受保护条目缺 protect_code：{', '.join(bad[:5])}")


def main() -> int:
    check_contract_doc()
    check_methods()
    try:
        check_shapes()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"字段自检跑不起来：{type(exc).__name__}: {exc}")

    try:
        check_protect_codes()
    except Exception as exc:  # noqa: BLE001
        problems.append(f"protect_code 自检跑不起来：{type(exc).__name__}: {exc}")

    if not problems:
        print("契约矩阵：全过")
        return 0
    print(f"契约矩阵：{len(problems)} 处缺口")
    for p in problems:
        print("  -", p)
    return 1


if __name__ == "__main__":
    sys.exit(main())
