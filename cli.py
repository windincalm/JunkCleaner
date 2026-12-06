#!/usr/bin/env python
"""JunkCleaner 命令行入口。

    python cli.py scan  --json report.json          只读扫描
    python cli.py show  report.json [--simple]      看清单
    python cli.py clean report.json --ids A,B --dry-run
    python cli.py clean report.json --ids A,B --no-dry-run --yes --io
                                                    # --io：回收站走 IFileOperation 跑一次验证
    python cli.py rules                            看保护规则
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from typing import Iterable, List, Optional

from junkcleaner import paths
from junkcleaner.core import plain, recycle
from junkcleaner.core.executor import ExecuteOptions, execute
from junkcleaner.core.journal import Journal
from junkcleaner.core.models import ActionResult, JunkItem, ScanReport
from junkcleaner.core.scanner import scan
from junkcleaner.core.whitelist import describe_rules
from junkcleaner.core.util import human_size
from junkcleaner.probes import ProbeContext


def cmd_scan(args: argparse.Namespace) -> int:
    ctx = ProbeContext(
        budget_seconds=args.budget,
        include_large=args.big,
        big_file_min=int(args.big_min * 1024 * 1024),
        old_installer_days=args.installer_days,
        keep_recent_seconds=args.keep_recent,
    )

    def progress(pid: str, label: str, index: int, total: int) -> None:
        print(f"  [{index}/{total}] 扫描 {label} ...", flush=True)

    print("开始只读扫描（不会修改任何文件）")
    report = scan(ctx=ctx, progress=progress if args.verbose else None)
    print()
    print(f"扫描完成，耗时 {report.finished_at - report.started_at:.1f}s")
    print(f"候选项 {len(report.items)} 个，合计 {human_size(report.total_size)}")
    safe = [i for i in report.items if plain.is_safe(i)]
    print(f"其中零风险 {len(safe)} 项 / {human_size(sum(i.size for i in safe))}")
    for level in ("A", "B", "C"):
        group = [i for i in report.items if i.safety == level]
        if group:
            print(f"  {level} 级：{len(group)} 项 / {human_size(sum(i.size for i in group))}")
    for note in report.notes:
        print(f"  提示：{note}")
    for err in report.errors:
        print(f"  探针异常：{err.label} -> {err.error}")

    out = args.json or "scan-report.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report.to_dict(), fh, ensure_ascii=False, indent=2)
    print(f"\n报告已写入：{os.path.abspath(out)}")
    print("下一步：python cli.py show 报告.json --simple")
    return 0


def _load_report(path: str) -> ScanReport:
    with open(path, "r", encoding="utf-8") as fh:
        return ScanReport.from_dict(json.load(fh))


def cmd_show(args: argparse.Namespace) -> int:
    report = _load_report(args.report)
    rows = report.items
    if args.only_selectable:
        rows = [i for i in rows if i.selectable]
    if args.simple:
        rows = [i for i in rows if plain.in_simple_view(i)]
    rows.sort(key=lambda i: (-i.size, i.path.lower()))

    if args.simple:
        print("简单模式：只列「删了不会影响系统和你的文件」的条目\n")
        print(f"{'ID':<14}{'大小':>10}  风险      删了会怎样")
        print("-" * 118)
        for item in rows[: args.limit]:
            print(f"{item.id:<14}{human_size(item.size):>10}  {plain.label_of(item):<8}"
                  f"{plain.what_is(item)} —— {plain.impact_of(item)}")
        print()
        print(f"合计 {len(rows)} 项 / {human_size(sum(i.size for i in rows))}")
        print("下一步：python cli.py clean 报告.json --ids <挑中的ID> --dry-run")
        return 0

    print(f"{'ID':<14}{'大小':>10}  {'级':<3}{'类别':<12}{'状态':<10}路径")
    print("-" * 110)
    for item in rows[: args.limit]:
        state = "受保护" if item.protected else ("占用中" if item.locked else "可清理")
        print(f"{item.id:<14}{human_size(item.size):>10}  {item.safety:<3}"
              f"{item.category_label[:10]:<12}{state:<10}{item.path}")
        if args.verbose and item.note:
            print(f"{'':<14}{'':>10}   ↳ {item.note}")
    print()
    print(f"合计 {len(rows)} 项 / {human_size(sum(i.size for i in rows))}")
    return 0


def _parse_ids(values: Iterable[str]) -> List[str]:
    out: List[str] = []
    for chunk in values:
        for piece in str(chunk).replace("，", ",").split(","):
            if piece.strip():
                out.append(piece.strip())
    return out


def _top_refused_code(result, unknown=()) -> str:
    """拒绝原因里最常见的 code，给 CLI 一行摘要用（前端按条展示，不靠这个）。"""
    codes = [a.code for a in result.refused if a.code]
    codes += [a.code for a in unknown if a.code]
    if not codes:
        return ""
    return Counter(codes).most_common(1)[0][0]


def _unknown_actions(ids) -> List[ActionResult]:
    """报告里找不到的 id 也如实记成 refused，用户脚本才数得到。"""
    return [
        ActionResult(item_id=str(item_id), path="", category="", safety="", mode="", size=0,
                     status="refused", error="条目不在报告里（id 写错或报告已过期）",
                     code="UNKNOWN_ID")
        for item_id in ids
    ]


def _result_payload(result, unknown=()) -> dict:
    """clean --json 的输出：状态分账与 api 的 ExecuteResult 同一口径。"""
    counts = result.counts()
    counts["refused"] += len(unknown)
    actions = [a.to_dict() for a in result.actions] + [a.to_dict() for a in unknown]
    return {
        "ok": True,
        "dry_run": bool(result.dry_run),
        "deleted_count": counts["deleted"],
        "freed_bytes": int(result.freed_bytes),
        "failed_count": counts["failed"],
        "refused_count": counts["refused"],
        "skipped_count": counts["skipped"],
        "planned_count": counts["planned"],
        "total_actions": len(actions),
        "actions": actions,
    }


def _print_io_result(picked: List[JunkItem], result) -> None:
    """--io 的实测结果：逐条状态 + 机器码，末尾给一份回收站接口的原始返回。

    executor 每条调用一次 move_to_recycle_bin，所以 last_error_codes() 只剩最后一次
    调用的原始返回——逐条的结论以 action 为准，原始返回只用来对账。
    """
    actions = {a.item_id: a for a in result.actions}
    print("\nIFileOperation 实测结果：")
    ok = 0
    for item in picked:
        action = actions.get(item.id)
        if action is None:
            print(f"  {item.id:<14}未执行")
            continue
        if action.status == "deleted":
            ok += 1
        code = action.code or ("OK" if action.status == "deleted" else "")
        print(f"  {item.id:<14}{action.status:<9}{code:<13}"
              f"{action.error or '已移入回收站'}")
    codes = recycle.last_error_codes()
    if codes:
        shown = ", ".join(f"{os.path.basename(p)}={c or 'OK'}" for p, c in list(codes.items())[:5])
        print(f"  回收站接口原始返回（最后一次调用）：{shown}")
    print(f"  小计：成功 {ok} / 共 {len(picked)} 项")


def cmd_clean(args: argparse.Namespace) -> int:
    report = _load_report(args.report)
    ids = _parse_ids(args.ids or [])
    if args.ids_file:
        with open(args.ids_file, "r", encoding="utf-8") as fh:
            ids.extend(_parse_ids([ln for ln in fh if ln.strip() and not ln.startswith("#")]))
    if not ids:
        print("没有指定任何条目，本次不处理任何东西。")
        return 2

    picked: List[JunkItem] = []
    missing = []
    for item_id in ids:
        item = report.find(item_id)
        (picked if item else missing).append(item if item else item_id)  # type: ignore[arg-type]
    if missing:
        print(f"报告中找不到这些 ID：{', '.join(str(m) for m in missing)}")
    unknown_actions = _unknown_actions(missing)

    total = sum(i.size for i in picked)
    print(f"已选 {len(picked)} 项，约 {human_size(total)}")
    for item in picked:
        print(f"  {item.id:<14}{human_size(item.size):>10}  {item.path}")

    degraded = False
    if not args.dry_run and not args.yes:
        print("\n缺少 --yes，本次按 dry-run 处理。")
        args.dry_run = True
        degraded = True

    options = ExecuteOptions(dry_run=args.dry_run, allow_direct_delete=args.direct,
                             keep_recent_seconds=args.keep_recent)
    journal = None
    if not args.no_journal:
        paths.ensure_data_dir()
        journal = Journal(args.db or paths.DB_PATH)

    # --io：显式把回收站这条腿切到 IFileOperation（COM）。默认关，理由见 recycle.py
    # 顶部「决策记录」。这里只在真执行时打开，跑完必须复位——全局开关不能带出去。
    io_enabled = False
    if getattr(args, "io", False):
        if args.dry_run:
            print("\n--io 只在真执行时生效：本次是 dry-run，IFileOperation 路径没有跑。")
        else:
            recycle.reset_last_codes()
            recycle.use_ifileoperation = True
            io_enabled = True
            print("\nIFileOperation：已启用（COM 路径，逐条 DeleteItem → PerformOperations）")
            if args.direct:
                print("  注意：direct 模式的条目仍走直接删除，不经过回收站接口。")

    try:
        result = execute(picked, options=options, journal=journal,
                         progress=lambda a, i, t: print(f"  [{i}/{t}] {a.status:<8}{a.path} {a.error}"))
    finally:
        if io_enabled:
            recycle.use_ifileoperation = False
    counts = result.counts()
    counts["refused"] += len(unknown_actions)   # 未知 id 也如实计入拒绝

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(_result_payload(result, unknown_actions), fh, ensure_ascii=False, indent=2)
        print(f"结果已写入：{os.path.abspath(args.json)}")

    print()
    if result.dry_run:
        print(f"DRY-RUN 完成：{counts['planned']} 项将被处理，预计释放 {human_size(total)}")
        if counts["refused"] or counts["skipped"]:
            print(f"  拒绝 {counts['refused']} 项；跳过 {counts['skipped']} 项")
        if not degraded:
            print("确认无误后加 --no-dry-run --yes 再执行一次。")
    else:
        # 契约 §4：failed 只数真出错，refused 是策略拒绝，分开写
        top_code = _top_refused_code(result, unknown_actions)
        print(f"完成：成功 {counts['deleted']} 项，释放 {human_size(result.freed_bytes)}")
        print(f"  失败（红） {counts['failed']} 项")
        print(f"  拒绝（灰） {counts['refused']} 项" + (f" · 最常见 {top_code}" if top_code else ""))
        print(f"  跳过 {counts['skipped']} 项")
        if io_enabled:
            _print_io_result(picked, result)

    # 有拒绝 / 失败 / 被降级成 dry-run → 退出码 2，脚本能区分"跑完了但有东西没处理"
    if counts["refused"] or counts["failed"] or degraded:
        return 2
    return 0


def cmd_rules(args: argparse.Namespace) -> int:
    print("硬保护规则（命中即拒绝删除）：")
    for kind, value, reason in describe_rules():
        tag = {"prefix": "目录及以下", "exact": "仅本身", "segment": "任意位置片段"}[kind]
        print(f"  [{tag}] {value}   —— {reason}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="junkcleaner",
                                     description="Windows 垃圾扫描与清理（只读扫描 + 用户自选 + 回收站可还原）")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", help="只读扫描并生成报告")
    p_scan.add_argument("--json", default="scan-report.json")
    p_scan.add_argument("--big", action="store_true")
    p_scan.add_argument("--big-min", type=float, default=200)
    p_scan.add_argument("--installer-days", type=int, default=30)
    p_scan.add_argument("--keep-recent", type=int, default=900)
    p_scan.add_argument("--budget", type=float, default=6.0)
    p_scan.add_argument("--verbose", action="store_true")
    p_scan.set_defaults(func=cmd_scan)

    p_show = sub.add_parser("show", help="打印报告清单")
    p_show.add_argument("report")
    p_show.add_argument("--limit", type=int, default=200)
    p_show.add_argument("--only-selectable", action="store_true")
    p_show.add_argument("--simple", action="store_true")
    p_show.add_argument("--verbose", action="store_true")
    p_show.set_defaults(func=cmd_show)

    p_clean = sub.add_parser("clean", help="处理你明确指定的条目")
    p_clean.add_argument("report")
    p_clean.add_argument("--ids", action="append")
    p_clean.add_argument("--ids-file")
    p_clean.add_argument("--dry-run", action="store_true", default=True)
    p_clean.add_argument("--no-dry-run", dest="dry_run", action="store_false")
    p_clean.add_argument("--yes", action="store_true")
    p_clean.add_argument("--direct", action="store_true")
    p_clean.add_argument("--io", action="store_true",
                         help="回收站改走 IFileOperation（COM）路径，跑一次验证；"
                              "默认走 SHFileOperationW（理由见 recycle.py 决策记录）")
    p_clean.add_argument("--keep-recent", type=int, default=900)
    p_clean.add_argument("--db", default=None, help="审计库路径（默认取 paths.DB_PATH）")
    p_clean.add_argument("--json", default=None, help="把执行结果写成 JSON（含 refused_count）")
    p_clean.add_argument("--no-journal", action="store_true")
    p_clean.set_defaults(func=cmd_clean)

    p_rules = sub.add_parser("rules", help="查看硬保护规则")
    p_rules.set_defaults(func=cmd_rules)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
