"""执行器：只处理用户明确勾选的条目。默认 dry-run，默认进回收站。

契约 v2 §4 的三件事在这里落地：

1. **状态分账**：`failed` 只含真出错，策略拒绝走 `refused`；两者都带机器可读的 `code`。
2. **覆盖裁剪**：同一批里父项会被整体处理时，子项直接标 `skipped / COVERED_BY_PARENT`，
   不必再去 shell 里白跑一趟。裁剪在 precheck 结果已知之后做，父项自己被拒就不裁子项。
3. **T6 校验**：真删前后各读一次回收站条目数，差值对不上就在结果里留痕（不改状态）。
4. **超长子孙拦截**（契约 §4）：目录本身路径不长、但里面塞着 >260 字符的子孙时，
   `SHFileOperation` 会"成功"返回却把内容**永久删除**（实测回收站条目 +0）。
   所以目录在真正处理前先扫一眼，命中就 refused / TOO_LONG，dry-run 也照样查。
"""

from __future__ import annotations

import os
import shutil
import stat
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import whitelist
from .journal import Journal
from .models import ActionResult, JunkItem
from .recycle import (
    BUSY_MARKERS,
    last_error_codes,
    move_to_recycle_bin,
    query_recycle_bin,
    summarize,
)
from .util import (
    MAX_PATH_LEN,
    exists,
    has_long_descendant,
    is_locked,
    is_reparse_point,
    is_under,
    measure_path,
    norm_path,
    real_norm_path,
)

ProgressFn = Callable[[ActionResult, int, int], None]

# 契约 §5 的错误码（只列执行器会用到的）
CODE_PROTECTED = "PROTECTED"
CODE_OUT_OF_ROOT = "OUT_OF_ROOT"
CODE_GONE = "GONE"
CODE_LOCKED = "LOCKED"
CODE_COVERED_BY_PARENT = "COVERED_BY_PARENT"
CODE_TOO_LONG = "TOO_LONG"
CODE_RECYCLE_ERR = "RECYCLE_ERR"
CODE_IO = "IO"
CODE_RECENT = "RECENT"
CODE_BUSY = "BUSY"
CODE_MANUAL = "MANUAL"
CODE_REPARSE = "REPARSE"
CODE_EMPTY = "EMPTY"
CODE_CHANGED = "CHANGED"

# 归一化后路径长度达到这个值就判 TOO_LONG：回收站接口（SHFileOperation / IFileOperation）
# 对超过 MAX_PATH 的路径不可靠，宁可让用户手动处理，也不假装删成功。
MAX_SUPPORTED_PATH = MAX_PATH_LEN

# 目录内含超长路径时的拒绝文案（契约 §4）
LONG_DESCENDANT_REASON = "目录内含超长路径文件，移入回收站会变成永久删除，已拒绝，请手动处理"
LONG_DESCENDANT_BUDGET_NOTE = "未完整检查超长路径（预算用尽）"


def _recent_window_text(seconds: float) -> str:
    minutes = max(1, int(round(float(seconds) / 60.0)))
    return f"{minutes} 分钟"

# 这些删除方式会把条目**整体**处理掉，因此可以裁掉同批里它下面的子项
WHOLE_DELETE_MODES = ("truncate", "recycle", "direct")


@dataclass
class ExecuteOptions:
    dry_run: bool = True
    allow_direct_delete: bool = False
    # 安全默认：不传参数的 execute(items) 是"最近 15 分钟动过的别碰"，不是"什么都删"。
    # 用户可在 api / cli / Tk 里把窗口调小或设 0（0 = 不保留，连 stat 都不做）。
    keep_recent_seconds: int = 900
    stop_on_error: bool = False


@dataclass
class ExecuteReport:
    dry_run: bool = True
    started_at: float = 0.0
    finished_at: float = 0.0
    actions: List[ActionResult] = field(default_factory=list)
    # T6 校验结果；dry_run 时不查，保持 None
    verification: Optional[Dict[str, object]] = None
    # 结果之外的说明（审计写失败等），不影响 status / 计数
    notes: List[str] = field(default_factory=list)

    @property
    def deleted(self) -> List[ActionResult]:
        return [a for a in self.actions if a.status == "deleted"]

    @property
    def failed(self) -> List[ActionResult]:
        """只含真出错。策略拒绝在 `refused` 里，别再混进来（契约 §4）。"""
        return [a for a in self.actions if a.status == "failed"]

    @property
    def refused(self) -> List[ActionResult]:
        return [a for a in self.actions if a.status == "refused"]

    @property
    def skipped(self) -> List[ActionResult]:
        return [a for a in self.actions if a.status == "skipped"]

    @property
    def planned(self) -> List[ActionResult]:
        return [a for a in self.actions if a.status == "planned"]

    @property
    def freed_bytes(self) -> int:
        return sum(a.size for a in self.deleted)

    def counts(self) -> Dict[str, int]:
        """五个状态各多少条，给 api / UI 直接取，别各自遍历。"""
        out = {"planned": 0, "deleted": 0, "skipped": 0, "refused": 0, "failed": 0}
        for action in self.actions:
            if action.status in out:
                out[action.status] += 1
        return out


def _refuse(item: JunkItem, reason: str, code: str) -> ActionResult:
    return ActionResult(item.id, item.path, item.category, item.safety,
                        item.delete_mode, item.size, "refused", reason, code)


def _skip(item: JunkItem, reason: str, code: str) -> ActionResult:
    return ActionResult(item.id, item.path, item.category, item.safety,
                        item.delete_mode, item.size, "skipped", reason, code)


def _precheck_detail(
    item: JunkItem,
    options: ExecuteOptions,
    cache: Optional[Dict[str, Tuple[bool, bool]]] = None,
    scan_dirs: bool = True,
) -> Tuple[str, str, str]:
    """返回 (code, 人话原因, 附加说明)。code 为空表示通过。

    六项检查的顺序是契约 §8 冻结的，只许加强不许调换：
    受保护 → 手动 → 授权根 → 白名单 → 授权范围 → 存在性 → 占用 → 链接。
    TOO_LONG 插在"白名单 / 授权根之后、存在性之前"：越界的超长路径该报 OUT_OF_ROOT，
    而已经不存在又超长的路径，先报 TOO_LONG 才有意义（存在性那一项本来就查不准）。
    CHANGED 紧跟在存在性之后：扫描后文件被换掉了（size / mtime 对不上），就不能删。
    最后是"目录里有没有超长子孙"（契约 §4）：只对目录做，放在最末尾——前面的拒绝理由
    比它更精确，没必要白扫一遍子树。查不完（预算用尽）不拒绝，但要把"没查全"带出去。

    `cache` / `scan_dirs` 是给 `execute()` 用的：子项先做便宜的判断，确定要被父项覆盖就
    别再扫子树；同一个祖先一次 execute 只扫一遍。
    """
    if item.protected:
        # 条目自己带了 code（如 hiberfil 的 MANUAL）就跟着它，别一律报 PROTECTED
        return (item.protect_code or CODE_PROTECTED), item.protect_reason or "条目受保护", ""
    if item.delete_mode == "manual":
        return CODE_MANUAL, "该条目只能手动处理", ""
    if not item.path or not item.allowed_roots:
        return CODE_OUT_OF_ROOT, "缺少授权根", ""
    reason = whitelist.protected_reason(item.path)
    if reason:
        return CODE_PROTECTED, f"命中保护规则：{reason}", ""
    if not is_under(item.path, item.allowed_roots):
        return CODE_OUT_OF_ROOT, "路径不在授权范围内", ""
    # 字面路径在根内不等于真在根内：allowed\link 是 junction 时，字面前缀过了、真实路径在根外。
    # 两边都用 real_norm_path 归一——根自己也可能是 junction，拿真实路径去比字面根同样会错。
    # 目录链接本身留给后面的 REPARSE 拦，别在这里抢它的结论。
    is_dir_link = item.kind == "dir" and os.path.isdir(item.path) and is_reparse_point(item.path)
    if not is_dir_link:
        real = real_norm_path(item.path)
        real_roots = [real_norm_path(r) for r in item.allowed_roots if r]
        if not is_under(real, real_roots):
            return CODE_OUT_OF_ROOT, f"真实路径在授权根外（疑似链接穿越）：{real}", ""
    if len(norm_path(item.path)) >= MAX_SUPPORTED_PATH:
        return CODE_TOO_LONG, "路径过长，回收站接口不支持（>260 字符），请手动处理", ""
    if not exists(item.path):
        return CODE_GONE, "路径已不存在", ""
    # 保留窗口：界面上写的是"最近 N 分钟内改过的文件跳过；0 = 不保留"，所以对普通条目
    # 全局生效，不是只管 truncate 的子项。0 表示不保留，连 stat 都不做。
    # 只管文件：目录的 mtime 是"最近一次增删子项"的时间，忙的缓存目录永远是"刚改过"，
    # 拿它判会让"清空目录"整体失效；目录里每一项自己的新鲜度由 _expand_truncate 逐条把关。
    if options.keep_recent_seconds > 0 and item.kind == "file":
        try:
            current_mtime = float(os.stat(item.path).st_mtime)
        except (OSError, ValueError):
            current_mtime = float(item.mtime)
        if current_mtime > 0 and (time.time() - current_mtime) < options.keep_recent_seconds:
            return (CODE_RECENT,
                    f"最近 {_recent_window_text(options.keep_recent_seconds)}内改动过，本次跳过", "")
    if item.kind == "file" and item.mtime > 0:
        # 只有带扫描快照的条目才比：mtime=0 表示这条没有快照，比了就是误杀
        try:
            st = os.stat(item.path)
        except (OSError, ValueError):
            st = None
        if st is not None and (
            int(st.st_size) != int(item.size) or abs(float(st.st_mtime) - float(item.mtime)) > 1e-3
        ):
            return CODE_CHANGED, "扫描后文件已变化，本次跳过", ""
    if is_locked(item.path):
        return CODE_LOCKED, "文件正被占用", ""
    if item.kind == "dir" and os.path.isdir(item.path) and is_reparse_point(item.path):
        return CODE_REPARSE, "目录链接不处理", ""

    if scan_dirs and item.kind == "dir" and os.path.isdir(item.path):
        key = norm_path(item.path)
        if cache is not None and key in cache:
            found, complete = cache[key]
        else:
            found, complete = has_long_descendant(item.path)
            if cache is not None:
                cache[key] = (found, complete)
        if found:
            return CODE_TOO_LONG, LONG_DESCENDANT_REASON, ""
        if not complete:
            return "", "", LONG_DESCENDANT_BUDGET_NOTE
    return "", "", ""


def precheck(item: JunkItem, options: ExecuteOptions) -> str:
    """兼容旧调用：只要人话原因，空串表示通过。"""
    return _precheck_detail(item, options)[1]


def _force_writable(path: str) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def _delete_direct(path: str) -> None:
    if os.path.isdir(path) and not is_reparse_point(path):
        shutil.rmtree(path, onerror=lambda f, p, e: (_force_writable(p), f(p)))
    else:
        try:
            os.remove(path)
        except PermissionError:
            _force_writable(path)
            os.remove(path)


def _expand_truncate(item: JunkItem, keep_recent_seconds: int) -> tuple[List[str], List[str]]:
    targets: List[str] = []
    notes: List[str] = []
    cutoff = time.time() - max(0, keep_recent_seconds)
    try:
        with os.scandir(item.path) as it:
            for entry in it:
                try:
                    if entry.is_symlink() or is_reparse_point(entry.path):
                        continue
                    mtime = entry.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
                if mtime > cutoff:
                    notes.append(entry.name)
                    continue
                if whitelist.protected_reason(entry.path):
                    notes.append(entry.name)
                    continue
                targets.append(entry.path)
    except OSError as exc:
        notes.append(str(exc))
    return targets, notes


def _whole_owner_map(items: Sequence[JunkItem], checks: Sequence[Tuple[str, str, str]]) -> Dict[str, str]:
    """可以直接裁掉子项的父项：{归一化路径: 原始路径}。

    条件两条：它自己 precheck 通过（没被拒），且删除方式会整体处理它。
    """
    owners: Dict[str, str] = {}
    for item, (code, _reason, _note) in zip(items, checks):
        if code or not item.path:
            continue
        if item.delete_mode not in WHOLE_DELETE_MODES:
            continue
        key = norm_path(item.path).rstrip("\\")
        if key:
            owners[key] = item.path
    return owners


def _covered_by_parent(
    items: Sequence[JunkItem],
    checks: Sequence[Tuple[str, str, str]],
    owners: Dict[str, str],
) -> Dict[int, str]:
    """O(n × 路径深度)：找出被同批父项覆盖的条目，返回 {下标: 父项原始路径}。

    只裁"自己 precheck 也通过"的条目——自己被拒的照旧报拒绝原因，
    父项自己被拒的不会进 owners，所以也就裁不到子项。
    """
    covered: Dict[int, str] = {}
    if not owners:
        return covered
    for index, (item, (code, _reason, _note)) in enumerate(zip(items, checks)):
        if code or not item.path:
            continue
        key = norm_path(item.path).rstrip("\\")
        parent = key
        while True:
            cut = parent.rfind("\\")
            if cut <= 1:  # "d:" 或 "\\\\server" 到头了
                break
            parent = parent[:cut]
            if parent in owners and parent != key:
                covered[index] = owners[parent]
                break
    return covered


def _resolve_owner_chain(
    items: Sequence[JunkItem],
    covered: Dict[int, str],
) -> Dict[int, str]:
    """父项自己被更上一层覆盖时，把"父项 X"指到真正会执行的那条。

    否则会出现"父项 X 已一并处理"，而 X 自己其实也被裁掉了，用户看日志会以为 X 被删了。
    """
    if not covered:
        return covered
    index_by_key: Dict[str, int] = {}
    for index, item in enumerate(items):
        if item.path:
            index_by_key[norm_path(item.path).rstrip("\\")] = index

    resolved: Dict[int, str] = {}
    for index, owner_path in covered.items():
        seen = set()
        current = owner_path
        while True:
            key = norm_path(current).rstrip("\\")
            if key in seen:
                break
            seen.add(key)
            upper_index = index_by_key.get(key)
            if upper_index is None or upper_index not in covered:
                break
            current = covered[upper_index]
        resolved[index] = current
    return resolved


def _target_size(path: str) -> int:
    """删之前量一下这一个 target 到底多大。目录得走 measure_path，st_size 只是目录项本身。"""
    try:
        if os.path.isdir(path) and not is_reparse_point(path):
            return int(measure_path(path, budget_seconds=1.0).size)
        return int(os.stat(path).st_size)
    except (OSError, ValueError):
        return 0


def _run_truncate(item: JunkItem, options: ExecuteOptions) -> Tuple[ActionResult, int]:
    """清空目录内容。返回 (action, 实际进回收站的条目数)。"""
    targets, skipped = _expand_truncate(item, options.keep_recent_seconds)
    # 释放量按**真正删掉**的 target 来算：preview 里 item.size 是整目录，
    # 但近期文件会被保留窗口跳过，那些字节根本没释放
    sizes = {path: _target_size(path) for path in targets}
    removed = 0
    freed = 0
    busy = 0
    moved_to_bin = 0
    error_code = ""
    errors: List[str] = []

    if options.allow_direct_delete and item.safety == "A":
        for path in targets:
            try:
                _delete_direct(path)
                removed += 1
                freed += sizes.get(path, 0)
            except PermissionError:
                busy += 1
            except OSError as exc:
                errors.append(f"{os.path.basename(path)}: {exc}")
                error_code = CODE_IO
    else:
        results = move_to_recycle_bin(targets)
        ok_count, busy_count, others = summarize(results)
        removed += ok_count
        busy += busy_count
        moved_to_bin += ok_count
        for path, err in results.items():
            if not err:
                freed += sizes.get(path, 0)
        for reason, count in others.items():
            errors.append(f"{count} 项 {reason}")
            error_code = CODE_RECYCLE_ERR

    parts = [f"已处理 {removed} 项"]
    if busy:
        parts.append(f"{busy} 项正在使用，已跳过")
    if skipped:
        parts.append(f"{len(skipped)} 项近期用过或受保护，已跳过")
    detail = "；".join(parts)
    if errors:
        detail += "；失败 " + "，".join(errors[:3])

    if removed:
        status, code = "deleted", ""
    elif errors:
        status, code = "failed", error_code or CODE_RECYCLE_ERR
    elif busy:
        status, code = "skipped", CODE_BUSY
    elif skipped:
        status, code = "skipped", CODE_RECENT
    else:
        # 目录本来就是空的：没有可做的动作，单独一个 EMPTY，不算跳过、更不算成功
        status, code = "skipped", CODE_EMPTY

    action = ActionResult(item.id, item.path, item.category, item.safety,
                          item.delete_mode, freed if removed else 0,
                          status, detail, code)
    return action, moved_to_bin


def _run_item(item: JunkItem, options: ExecuteOptions) -> Tuple[ActionResult, int]:
    """真正处理一条。返回 (action, 实际进回收站的条目数)。"""
    if item.delete_mode == "truncate":
        return _run_truncate(item, options)

    try:
        if options.allow_direct_delete and item.delete_mode == "direct" and item.safety == "A":
            _delete_direct(item.path)
            action = ActionResult(item.id, item.path, item.category, item.safety,
                                  "direct", item.size, "deleted", "直接删除", "")
            return action, 0

        err = move_to_recycle_bin([item.path]).get(item.path, "")
        code = last_error_codes().get(item.path, "")
        if not err:
            status, detail, code = "deleted", "已移入回收站", ""
            moved = 1
        elif code == CODE_LOCKED or err in BUSY_MARKERS or err == "被锁定":
            status, detail, code = "skipped", f"正在使用（{err}），已跳过", CODE_LOCKED
            moved = 0
        else:
            status, detail = "failed", err
            code = code or CODE_RECYCLE_ERR
            moved = 0
        action = ActionResult(item.id, item.path, item.category, item.safety,
                              "recycle", item.size, status, detail, code)
        return action, moved
    except PermissionError as exc:
        action = ActionResult(item.id, item.path, item.category, item.safety,
                              item.delete_mode, item.size, "skipped",
                              f"正在使用（{type(exc).__name__}: {exc}），已跳过", CODE_LOCKED)
        return action, 0
    except OSError as exc:
        action = ActionResult(item.id, item.path, item.category, item.safety,
                              item.delete_mode, item.size, "failed",
                              f"{type(exc).__name__}: {exc}", CODE_IO)
        return action, 0


def _journal_note(report: ExecuteReport, exc: BaseException) -> None:
    """审计写失败只记一笔说明，绝不吞掉已经产生的结果（契约：删除是既成事实）。"""
    report.notes.append(f"审计写入失败：{type(exc).__name__}: {exc}")


def execute(
    items: Sequence[JunkItem],
    options: Optional[ExecuteOptions] = None,
    journal: Optional[Journal] = None,
    progress: Optional[ProgressFn] = None,
) -> ExecuteReport:
    options = options or ExecuteOptions()
    report = ExecuteReport(dry_run=options.dry_run, started_at=time.time())
    items = list(items)
    total = len(items)
    dir_cache: Dict[str, Tuple[bool, bool]] = {}

    # dry-run 只做计划，不写审计日志（否则 "还没删" 也在库里留一条 run）
    write_journal = journal is not None and not options.dry_run
    run_id: Optional[int] = None
    if write_journal:
        try:
            run_id = journal.start_run(
                "clean", dry_run=options.dry_run,
                host=os.environ.get("COMPUTERNAME", ""),
                user=os.environ.get("USERNAME", ""),
                note=f"items={len(items)}",
            )
        except Exception as exc:  # noqa: BLE001  审计坏了不能拖垮执行
            _journal_note(report, exc)

    # 覆盖候选：先做便宜判断，谁被谁盖住。这里刻意**不扫子树**——
    # 子项马上要被裁掉的话，扫它的 has_long_descendant 是白花钱。
    cheap = [_precheck_detail(item, options, dir_cache, scan_dirs=False) for item in items]
    owners = _whole_owner_map(items, cheap)
    covered = _resolve_owner_chain(items, _covered_by_parent(items, cheap, owners))

    before_items = int(query_recycle_bin()[1]) if not options.dry_run else 0
    moved_to_bin = 0
    processed: Dict[str, ActionResult] = {}

    def full_check(item: JunkItem) -> Tuple[str, str, str]:
        return _precheck_detail(item, options, dir_cache, scan_dirs=True)

    def act(item: JunkItem, code: str, reason: str, note: str) -> ActionResult:
        nonlocal moved_to_bin
        if code in (CODE_LOCKED, CODE_CHANGED, CODE_RECENT):
            # 占用 / 扫描后变了 / 刚改过：不是策略拒绝，是"这次先不动"（契约 §4）
            action = _skip(item, reason, code)
        elif code:
            action = _refuse(item, reason, code)
        elif options.dry_run:
            action = ActionResult(item.id, item.path, item.category, item.safety,
                                  item.delete_mode, item.size, "planned", "", "")
        else:
            action, moved = _run_item(item, options)
            moved_to_bin += moved
        if note and action.status in ("planned", "deleted", "skipped"):
            # 预算用尽：照常执行，但"没查全"这件事必须让用户看见（dry-run 也要）
            action.error = f"{action.error}；{note}" if action.error else note
        return action

    def emit(index: int, action: ActionResult) -> None:
        report.actions.append(action)
        if progress:
            progress(action, index + 1, total)

    # 第一遍：没被覆盖的条目，按原顺序处理（父项在这一遍里落地）
    stopped = False
    for index, item in enumerate(items):
        if index in covered:
            continue
        # 便宜的判断已经在批次开头算过，那时还没开始删；有结论就直接用（例如 junction 是
        # REPARSE，不该因为父项先被移走就变成 GONE）。没结论才补一次带子树扫描的完整判断。
        decision = cheap[index] if cheap[index][0] else full_check(item)
        action = act(item, *decision)
        if item.path:
            processed[norm_path(item.path).rstrip("\\")] = action
        emit(index, action)
        if options.stop_on_error and action.status in ("failed", "refused"):
            stopped = True
            break

    # 第二遍：候选条目。判断依据是"父项处理完之后这个路径还在不在"——
    # 父项 truncate 跳过了它（近期文件）或者父项自己失败/被拒，就照常走它自己的 precheck。
    if not stopped:
        for index, item in enumerate(items):
            if index not in covered:
                continue
            owner_path = covered[index]
            if options.dry_run:
                owner_action = processed.get(norm_path(owner_path).rstrip("\\"))
                if owner_action is not None and owner_action.status != "planned":
                    action = act(item, *full_check(item))
                else:
                    action = _skip(item, f"父项 {owner_path} 已一并处理", CODE_COVERED_BY_PARENT)
            elif exists(item.path):
                action = act(item, *full_check(item))
            else:
                action = _skip(item, f"父项 {owner_path} 已一并处理", CODE_COVERED_BY_PARENT)
            emit(index, action)

    report.finished_at = time.time()

    # T6：真删前后各读一次回收站条目数。差值与"真正进了回收站的条目数"对不上就留痕，
    # 但不改状态——校验是复核，不是第二次判定。
    if not options.dry_run:
        after_items = int(query_recycle_bin()[1])
        delta_items = after_items - before_items
        verification: Dict[str, object] = {
            "before_items": before_items,
            "after_items": after_items,
            "delta_items": delta_items,
            "deleted": len(report.deleted),
            "recycled": moved_to_bin,
            "ok": delta_items == moved_to_bin,
        }
        report.verification = verification
        if not verification["ok"]:
            note = (f"；回收站条目数校验不一致（删前 {before_items} / 删后 {after_items} / "
                    f"对应新增 {delta_items} / 预期新增 {moved_to_bin}），请以回收站实际内容为准")
            for action in report.actions:
                if action.status == "deleted":
                    action.error = (action.error + note) if action.error else note.lstrip("；")

    # 审计：任何一步失败都只留说明，结果照常返回
    if run_id is not None:
        try:
            journal.record_actions(run_id, report.actions)
        except Exception as exc:  # noqa: BLE001
            _journal_note(report, exc)
        try:
            journal.finish_run(run_id, len(report.actions),
                               sum(a.size for a in report.actions if a.status == "deleted"),
                               report.verification)
        except Exception as exc:  # noqa: BLE001
            _journal_note(report, exc)
    return report
