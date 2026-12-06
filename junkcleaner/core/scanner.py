"""扫描器：驱动探针产出条目，统一测量体积、判定占用、做安全裁决。严格只读。

契约 v2：
- §2 规则 3：分类元数据一律取 catalog，不信探针类上的 label / safety / delete_mode。
- §3：扫描可取消（ScanCancel），后台会话 ScanSession 供 api 层持有。
"""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Sequence

from ..probes import Candidate, Probe, ProbeContext, load_probes
from . import catalog, whitelist
from .models import JunkItem, ProbeError, ScanReport, host_info, now
from .util import (
    exists, is_locked, is_reparse_point, is_under, measure_path, norm_path,
    real_norm_path, safe_mtime,
)

ProgressFn = Callable[[str, str, int, int], None]


class ScanCancel:
    """扫描取消开关。后台线程和 UI 线程共用，threading.Event 保证可见。"""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    def cancelled(self) -> bool:
        return self._event.is_set()


class _Cancelled(Exception):
    """内部信号：测量途中发现已取消，立刻放手。"""


def _measure_into(item: JunkItem, budget_seconds: float, cancel: Optional[ScanCancel] = None) -> JunkItem:
    if cancel is not None and cancel.cancelled():
        raise _Cancelled()
    if item.kind == "special" or not exists(item.path):
        return item
    if os.path.isdir(item.path) and not is_reparse_point(item.path):
        res = measure_path(item.path, budget_seconds=budget_seconds, cancel=cancel)
        if res.cancelled:
            raise _Cancelled()
        item.size = res.size
        item.files = res.files
        item.truncated = res.truncated
        item.kind = "dir"
    else:
        try:
            item.size = os.stat(item.path).st_size
        except OSError:
            item.size = 0
        item.files = 1
        item.kind = "file"
    item.mtime = safe_mtime(item.path)
    return item


def _effective_safety(declared: str, base: str) -> str:
    """探针只能把 safety 声明得更保守（A→B→C 单向），更激进的一律按 catalog。"""
    if not declared or declared not in catalog.SAFETY_ORDER:
        return base
    return declared if catalog.compare_safety(declared, base) else base


def build_items(
    probes: Sequence[Probe],
    ctx: ProbeContext,
    progress: Optional[ProgressFn] = None,
    cancel: Optional[ScanCancel] = None,
) -> tuple[List[JunkItem], List[ProbeError], bool]:
    """跑探针 + 测量。第三个返回值表示是否被取消。"""
    items: List[JunkItem] = []
    errors: List[ProbeError] = []
    seen_paths: Dict[str, str] = {}
    total = len(probes)
    cancelled = False

    for index, probe in enumerate(probes, start=1):
        if cancel is not None and cancel.cancelled():
            cancelled = True
            break

        category = str(probe.id or "")
        label = catalog.label(category)                     # UI 文案唯一来源是 catalog
        base_safety = catalog.safety(category)
        base_mode = catalog.default_mode(category)
        if progress:
            progress(category, label, index, total)
        roots = tuple(probe.roots())
        seq = 0
        try:
            for cand in probe.collect(ctx) or ():
                if cancel is not None and cancel.cancelled():
                    cancelled = True
                    break
                if not isinstance(cand, Candidate):
                    continue
                seq += 1
                path = str(cand.path or "")
                if not path:
                    continue
                item = JunkItem(
                    id=f"{category}:{seq:04d}",
                    path=path,
                    category=category,
                    category_label=label,
                    safety=_effective_safety(cand.safety, base_safety),
                    kind=cand.kind or "dir",
                    delete_mode=cand.delete_mode or base_mode,
                    parent=str(cand.parent or ""),
                    allowed_roots=[norm_path(r) for r in roots if r],
                    note=cand.note,
                )

                if item.kind == "special" or item.delete_mode == "manual":
                    item.protected = True
                    item.protect_reason = "仅报告，不代劳（请按说明用系统功能处理）"
                    item.protect_code = "MANUAL"
                    item.size = int(cand.size_hint or 0)
                    items.append(item)
                    continue

                if not exists(path):
                    continue

                if not item.allowed_roots:
                    item.protected = True
                    item.protect_reason = "探针未声明授权根"
                    item.protect_code = "OUT_OF_ROOT"
                elif not whitelist.is_within_roots(path, item.allowed_roots):
                    item.protected = True
                    # 两种原因分开记：命中白名单是 PROTECTED，跑出授权根才是 OUT_OF_ROOT
                    hit = whitelist.protected_reason(path)
                    item.protect_reason = hit or "路径不在探针授权范围内"
                    item.protect_code = "PROTECTED" if hit else "OUT_OF_ROOT"
                else:
                    # 字面路径在根内不算数：junction/符号链接可能把它指到根外，真实路径也要查
                    real = real_norm_path(path)
                    if not is_under(real, item.allowed_roots):
                        item.protected = True
                        item.protect_code = "OUT_OF_ROOT"
                        item.protect_reason = "真实路径在授权根外（疑似链接穿越）"
                    else:
                        hit = whitelist.protected_reason(real)
                        if hit:
                            item.protected = True
                            item.protect_code = "PROTECTED"
                            item.protect_reason = f"真实路径命中白名单（{hit}）"

                key = norm_path(path)
                if key in seen_paths:
                    continue
                seen_paths[key] = item.id

                if item.kind == "dir" and os.path.isdir(path) and is_reparse_point(path):
                    item.protected = True
                    item.protect_reason = "目录链接（junction/符号链接），不递归处理"
                    item.protect_code = "REPARSE"

                items.append(item)
        except Exception as exc:
            errors.append(ProbeError(category, label, f"{type(exc).__name__}: {exc}"))
            continue
        if cancelled:
            break

    if items and not cancelled:
        budget = max(0.5, ctx.budget_seconds)
        workers = min(8, max(2, (os.cpu_count() or 4)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_measure_into, it, budget, cancel) for it in items]
            for future in futures:
                try:
                    future.result()
                except _Cancelled:
                    cancelled = True
                except Exception:
                    continue            # 单个条目测量失败不影响整次扫描
        if cancel is not None and cancel.cancelled():
            cancelled = True

    if not cancelled:
        # 0 字节条目：探针层已经拦过一遍，这里兜底（测量后才知道真实体积）
        items = [it for it in items if it.kind == "special" or it.size > 0]

        for item in items:
            if item.protected or item.kind == "special":
                continue
            item.locked = is_locked(item.path)

    return items, errors, cancelled


def sort_items(items: List[JunkItem]) -> List[JunkItem]:
    return sorted(items, key=lambda i: (i.safety_rank, i.category, -i.size, i.path.lower()))


def scan(
    ctx: Optional[ProbeContext] = None,
    probes: Optional[Sequence[Probe]] = None,
    progress: Optional[ProgressFn] = None,
    cancel: Optional[ScanCancel] = None,
) -> ScanReport:
    """旧的三参调用（ctx, probes, progress）保持原样可用；cancel 是可选加速器。"""
    ctx = ctx or ProbeContext()
    probes = list(probes) if probes is not None else load_probes()
    info = host_info()
    report = ScanReport(
        started_at=now(),
        host=info["host"], user=info["user"],
        platform=info["platform"], python=info["python"],
        options={
            "include_large": ctx.include_large,
            "big_file_min": ctx.big_file_min,
            "old_installer_days": ctx.old_installer_days,
            "keep_recent_seconds": ctx.keep_recent_seconds,
        },
    )
    items, errors, cancelled = build_items(probes, ctx, progress=progress, cancel=cancel)
    report.items = sort_items(items)
    report.errors = errors
    report.notes = list(ctx.notes)
    if cancelled:
        report.notes.append("扫描被取消，结果不完整")
    report.finished_at = now()
    return report


class ScanSession:
    """一次扫描的后台执行体，api 层持有。

    契约 §3：status()["result"] 必须是 ScanReport 对象，不许压成 JSON——
    api 的 execute 要靠对象里的 allowed_roots 过授权根校验。
    """

    def __init__(
        self,
        ctx: Optional[ProbeContext] = None,
        probes: Optional[Sequence[Probe]] = None,
        progress: Optional[ProgressFn] = None,
    ) -> None:
        self.scan_id = uuid.uuid4().hex[:12]
        self._ctx = ctx or ProbeContext()
        self._probes: Optional[List[Probe]] = list(probes) if probes is not None else None
        self._progress = progress
        self._cancel = ScanCancel()
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._state = "running"
        self._done = 0
        self._total = len(self._probes) if self._probes is not None else 0
        self._label = ""
        self._started_at = 0.0
        self._finished_at = 0.0
        self._error = ""
        self._result: Optional[ScanReport] = None

    def start(self) -> str:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.scan_id
            if self._probes is None:
                self._probes = load_probes()
            self._total = len(self._probes)
            self._state = "running"
            self._done = 0
            self._label = ""
            self._started_at = now()
            self._finished_at = 0.0
            self._error = ""
            self._result = None
            thread = threading.Thread(
                target=self._run, daemon=True, name=f"junkcleaner-scan-{self.scan_id}"
            )
            self._thread = thread
        thread.start()
        return self.scan_id

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self._state,
                "done": self._done,
                "total": self._total,
                "label": self._label,
                "started_at": self._started_at,
                "finished_at": self._finished_at,
                "error": self._error,
                "result": self._result,
            }

    def wait(self, timeout: Optional[float] = None) -> dict:
        """等后台线程结束，返回 status()。超时只返回当前状态，不抛。

        scan() 的阻塞兼容接口（api 层）用这个，别在 api 里轮询 status()。
        """
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self.status()

    def cancel(self) -> None:
        self._cancel.cancel()

    # ---------- 内部 ----------

    def _run(self) -> None:
        probes = self._probes or []

        def progress(probe_id: str, label: str, index: int, total: int) -> None:
            with self._lock:
                self._label = label
                self._done = max(0, index - 1)
            if self._progress is not None:
                try:
                    self._progress(probe_id, label, index, total)
                except Exception:
                    pass

        state, error, result = "done", "", None
        try:
            result = scan(ctx=self._ctx, probes=probes, progress=progress, cancel=self._cancel)
            if self._cancel.cancelled():
                state = "cancelled"
        except Exception as exc:  # noqa: BLE001 —— 后台线程不能把异常抛给 UI
            state, error = "error", f"{type(exc).__name__}: {exc}"
        with self._lock:
            self._result = result
            self._error = error
            self._state = state
            self._finished_at = now()
            if state in ("done", "cancelled"):
                self._done = self._total
