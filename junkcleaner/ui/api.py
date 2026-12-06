"""Python ↔ JS 桥接层（pywebview 的 js_api）。

零业务逻辑：扫描、白名单、占用检测、dry-run/回收站/直接删除的判断与进度
全部留在 core/ 与 probes/ 里，这里只做三件事：

1. 调用现有入口（scanner.scan / ScanSession / executor.execute / whitelist.describe_rules）；
2. 把 dataclass 压平成 web/CONTRACT.md 约定的 JSON 形状；
3. 任何异常都转成 {"ok": false, "code": "...", "error": "..."}，JS 侧拿不到裸异常。

id → JunkItem 的索引是"最近一次扫描"的快照。重新扫描时整体替换，
不会把新结果和旧结果混在一起。扫描进行中的 dry_run / execute 一律回 SCANNING：
那个窗口里快照还是上一轮的，照着它清理等于让用户删旧清单。
路径常量与版本号一律向 junkcleaner.paths 要。
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import threading
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .. import __version__ as APP_VERSION
from .. import paths
from ..core import catalog, plain, whitelist
from ..core.executor import ExecuteOptions, ExecuteReport, execute
from ..core.journal import Journal
from ..core.models import MODE_LABEL, ActionResult, JunkItem, ScanReport, now
from ..core.scanner import scan as scan_now, sort_items
from ..core.util import human_size
from ..probes import ProbeContext

# P1 正在写 core/scanner.py 的 ScanSession（docs/CONTRACT-v2.md §3）。
# 还没落地时不能让整个桥接层 import 失败：CLI 和 tests 还在用同步 scan()。
try:  # pragma: no cover —— 取决于 P1 的落地时间
    from ..core.scanner import ScanSession  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover
    # TODO(P1): ScanSession 落地后删掉这段兜底，scan_start/scan_status/scan_cancel 直接用它。
    ScanSession = None  # type: ignore[assignment]

DEFAULT_KEEP_MINUTES = 15          # 与 Tk 版 _keep_minutes() 的默认值一致
MAX_KEEP_MINUTES = 7 * 24 * 60     # 保留窗口最多一周，防止前端传进离谱数值
MAX_EXPORT_BYTES = 20 * 1024 * 1024  # 导出清单上限：内容来自前端，不能无限大
SCAN_WAIT_SECONDS = 300            # 兼容接口 scan() 阻塞等待的上限
SCAN_POLL_SECONDS = 0.05           # 只是等 ScanSession 跑完，不拥有线程
TIER_RANK = catalog.TIER_ORDER     # tier 排序的唯一来源

UNKNOWN_ID_REASON = "条目不在最近一次扫描结果里（可能已重新扫描或已处理）"
CORE_VERSION_FALLBACK = ScanReport().version

# 契约 §5：机器可读错误码
CODE_NO_SCAN = "NO_SCAN"
CODE_BAD_IDS = "BAD_IDS"
CODE_UNKNOWN_ID = "UNKNOWN_ID"
CODE_SCANNING = "SCANNING"
CODE_CANCELLED = "CANCELLED"
CODE_PROTECTED = "PROTECTED"
CODE_OUT_OF_ROOT = "OUT_OF_ROOT"
CODE_GONE = "GONE"
CODE_IO = "IO"
CODE_INTERNAL = "INTERNAL"

# 扫描进行中拒绝执行/预览时给用户看的原文（前端按 code 分支，文案兜底用这句）
SCANNING_MESSAGE = "正在扫描，请等扫描结束后再操作"


# ---------------------------------------------------------------- 参数清洗

def _truthy(value: Any) -> bool:
    """JS 传过来的 true/false 有时是字符串，统一收成 bool。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "y")
    return False


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _payload(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_ids(value: Any) -> List[str]:
    """接受 {"ids": [...]} 或 {"ids": "单个id"} 或裸列表，过滤空值与重复。"""
    if isinstance(value, dict):
        raw = value.get("ids")
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        raw = None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, Iterable):
        return []
    out: List[str] = []
    seen = set()
    for item in raw:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(text)
    return out


# ---------------------------------------------------------------- 错误

def _err(code: str, message: str) -> Dict[str, Any]:
    """契约 §5：所有失败返回都带机器人可读的 code，前端按 code 分支。"""
    return {"ok": False, "code": str(code), "error": str(message)}


def _err_from(exc: BaseException, action: str) -> Dict[str, Any]:
    """异常 → 错误码。FileNotFoundError 必须先判，它是 OSError 的子类。"""
    detail = f"{action}：{type(exc).__name__}: {exc}"
    if isinstance(exc, FileNotFoundError):
        return _err(CODE_GONE, detail)
    if isinstance(exc, OSError):
        return _err(CODE_IO, detail)
    return _err(CODE_INTERNAL, detail)


# ---------------------------------------------------------------- 形状转换

def _item_dict(item: JunkItem) -> Dict[str, Any]:
    """JunkItem → CONTRACT.md 的 Item。tier 一律取 plain.tier_of，不重算。"""
    tier = plain.tier_of(item)
    protect_code = str(getattr(item, "protect_code", "") or "")
    if not protect_code and item.protected:
        # 形状兜底：受保护但没写具体码的条目，至少给前端一个 PROTECTED，别让灰条没文案
        protect_code = CODE_PROTECTED
    return {
        "id": item.id,
        "category": item.category,
        "category_label": item.category_label,
        "name": item.display_name,
        "path": item.path,
        "size": int(item.size or 0),
        "size_text": human_size(item.size),
        "safety": item.safety,
        "tier": tier,
        "tier_label": plain.TIER_LABEL.get(tier, ""),
        "what": plain.what_is(item),
        "impact": plain.impact_of(item),
        "short": plain.short_of(item),
        "selectable": bool(item.selectable),
        "protected": bool(item.protected),
        "protect_reason": item.protect_reason,
        "protect_code": protect_code,
        "locked": bool(item.locked),
        "note": item.note or item.protect_reason or "",
        "delete_mode": item.delete_mode,
        "mode_label": MODE_LABEL.get(item.delete_mode, item.delete_mode),
        "files": int(item.files or 0),
        "kind": item.kind,
        "truncated": bool(item.truncated),
        "mtime": float(item.mtime or 0.0),
        "parent": str(getattr(item, "parent", "") or ""),
    }


def _is_report_item(item: JunkItem) -> bool:
    """只报告、不代劳的条目：protected 或 delete_mode=="manual"（契约 §1 / §2）。"""
    return bool(item.protected) or item.delete_mode == "manual"


def _top_level_items(items: Sequence[JunkItem]) -> List[JunkItem]:
    """汇总口径：父项（truncate）已在同一批里时，子项的字节数不能重复计。

    temp 探针会同时产出「父目录（清空内容）」和它的子项：两条都在 items 里，
    但磁盘上只有一份字节。摘要/分类/三个口径只统计"不被同批父项覆盖"的条目；
    `ScanResult.items` 仍原样全给前端，父子折叠要用。
    """
    by_path: Dict[str, JunkItem] = {}
    for item in items:
        if item.path:
            by_path.setdefault(_path_key(item.path), item)

    top: List[JunkItem] = []
    for item in items:
        covered = False
        seen = set()
        parent_path = str(getattr(item, "parent", "") or "")
        while parent_path:
            key = _path_key(parent_path)
            if key in seen:
                break
            seen.add(key)
            parent = by_path.get(key)
            if parent is None:
                break
            if parent.delete_mode == "truncate":
                covered = True
                break
            parent_path = str(getattr(parent, "parent", "") or "")
        if not covered:
            top.append(item)
    return top


def _category_dict(category: str, items: Sequence[JunkItem],
                   top_items: Sequence[JunkItem]) -> Dict[str, Any]:
    """类别级 tier 取 catalog.tier(category)，不取组内第一条（契约 §1）。

    口径见 web/CONTRACT.md §2：count 用行数（含子项），体积用顶层（去父子重复）。
    """
    head = items[0]
    entry = catalog.entry(category)
    tier = catalog.tier(category)
    size = sum(int(i.size or 0) for i in top_items)
    selectable = [i for i in items if i.selectable]
    selectable_top = [i for i in top_items if i.selectable]
    report = [i for i in items if _is_report_item(i)]
    return {
        "id": category,
        "label": str(entry["label"]) or head.category_label,
        "count": len(items),
        "size": size,
        "size_text": human_size(size),
        "tier": tier,
        "tier_label": plain.TIER_LABEL.get(tier, ""),
        "what": str(entry["what"]),
        "impact": str(entry["impact"]),
        "short": str(entry["short"]),
        "selectable_count": len(selectable),
        "selectable_size": sum(int(i.size or 0) for i in selectable_top),
        "report_count": len(report),
    }


def _summary_dict(items: Sequence[JunkItem]) -> Dict[str, Any]:
    """三个口径分开给：total / selectable / safe，另外单独给"仅报告"的 report_*。

    口径固定（web/CONTRACT.md §2）：数数用行数，算体积用顶层去重。
    temp 探针会同时给出父目录（truncate）和子项：行数照实，字节只算一份。
    """
    top = _top_level_items(items)
    top_groups: Dict[str, List[JunkItem]] = {}
    for item in top:
        top_groups.setdefault(item.category, []).append(item)
    all_groups: Dict[str, List[JunkItem]] = {}
    for item in items:
        all_groups.setdefault(item.category, []).append(item)

    categories = [_category_dict(cat, group, top_groups.get(cat, []))
                  for cat, group in all_groups.items()]
    categories.sort(key=lambda c: (TIER_RANK.get(c["tier"], 9), -c["size"], c["label"]))

    total = sum(int(i.size or 0) for i in top)
    safe = [i for i in items if plain.is_safe(i)]
    safe_top = [i for i in top if plain.is_safe(i)]
    safe_size = sum(int(i.size or 0) for i in safe_top)
    selectable = [i for i in items if i.selectable]
    selectable_top = [i for i in top if i.selectable]
    selectable_size = sum(int(i.size or 0) for i in selectable_top)
    report = [i for i in items if _is_report_item(i)]
    report_top = [i for i in top if _is_report_item(i)]
    report_size = sum(int(i.size or 0) for i in report_top)
    return {
        "total_items": len(items),
        "total_size": total,
        "total_size_text": human_size(total),
        "safe_items": len(safe),
        "safe_size": safe_size,
        "safe_size_text": human_size(safe_size),
        "selectable_items": len(selectable),
        "selectable_size": selectable_size,
        "selectable_size_text": human_size(selectable_size),
        "report_items": len(report),
        "report_size": report_size,
        "report_size_text": human_size(report_size),
        "categories": categories,
    }


def _action_dict(action: ActionResult) -> Dict[str, Any]:
    return {
        "item_id": action.item_id,
        "path": action.path,
        "status": action.status,
        "code": str(getattr(action, "code", "") or ""),
        "size": int(action.size or 0),
        "size_text": human_size(action.size),
        "error": action.error or "",
        "mode": action.mode,
        "mode_label": MODE_LABEL.get(action.mode, action.mode),
        "category": action.category,
        "safety": action.safety,
    }


def _unknown_actions(ids: Sequence[str]) -> List[ActionResult]:
    return [
        ActionResult(item_id=item_id, path="", category="", safety="", mode="", size=0,
                     status="refused", error=UNKNOWN_ID_REASON, code=CODE_UNKNOWN_ID)
        for item_id in ids
    ]


def _refused_count(report: ExecuteReport) -> int:
    """refused 单独计数。P2 已给 ExecuteReport.refused；没落地时退回遍历。"""
    try:
        return len(report.refused)
    except AttributeError:  # pragma: no cover —— P2 未落地时的兜底
        return sum(1 for a in report.actions if a.status == "refused")


def _execute_result(report: ExecuteReport, unknown: Sequence[str] = ()) -> Dict[str, Any]:
    actions = [_action_dict(a) for a in report.actions]
    total = len(actions)
    refused = _refused_count(report)
    if unknown:
        actions.extend(_action_dict(a) for a in _unknown_actions(unknown))
        refused += len(unknown)
        total += len(unknown)
    planned_size = sum(int(a.size or 0) for a in report.planned)
    return {
        "ok": True,
        "dry_run": bool(report.dry_run),
        "actions": actions,
        "deleted_count": len(report.deleted),
        "freed_bytes": int(report.freed_bytes),
        "freed_text": human_size(report.freed_bytes),
        "failed_count": len(report.failed),   # 只数 failed，refused 单列（契约 §4）
        "refused_count": refused,
        "skipped_count": len(report.skipped),
        "planned_count": len(report.planned),
        "planned_bytes": planned_size,
        "planned_text": human_size(planned_size),
        "total_actions": total,
        "duration_sec": round(max(0.0, report.finished_at - report.started_at), 3),
    }


# ---------------------------------------------------------------- 扫描会话

def _make_session(ctx: ProbeContext) -> Any:
    """ScanSession 的构造签名契约没冻结，按最可能的三种顺序试，全失败就抛。"""
    try:
        return ScanSession(ctx)
    except TypeError:
        pass
    try:
        return ScanSession(ctx=ctx)
    except TypeError:
        pass
    return ScanSession()


def _state_of(raw: Any) -> str:
    return str((raw or {}).get("state") if isinstance(raw, dict) else "")


# ScanSession.error 是 "TypeName: message" 字符串（异常对象留在 core 线程里），
# 桥接层按 _err_from 的同一套规则反推 code：FileNotFoundError→GONE、OSError→IO、其余→INTERNAL。
_OSERROR_NAMES = {
    "OSError", "IOError", "EnvironmentError", "PermissionError", "FileExistsError",
    "NotADirectoryError", "IsADirectoryError", "BlockingIOError", "TimeoutError",
    "ConnectionError", "ConnectionResetError", "ConnectionAbortedError",
    "ConnectionRefusedError", "BrokenPipeError", "InterruptedError",
    "ChildProcessError", "ProcessLookupError",
}


def _code_for_error_text(message: Any) -> str:
    name = str(message or "").strip().split(":", 1)[0].strip()
    if name == "FileNotFoundError":
        return CODE_GONE
    if name in _OSERROR_NAMES:
        return CODE_IO
    return CODE_INTERNAL


def _wait_session(session: Any, timeout: float) -> Dict[str, Any]:
    """阻塞等 ScanSession 出结果：优先 wait()，没有才退回 status() 轮询。"""
    waiter = getattr(session, "wait", None)
    if callable(waiter):
        try:
            raw = waiter(timeout)
        except TypeError:  # 老签名没有 timeout 参数
            raw = waiter()
        return raw if isinstance(raw, dict) else (session.status() or {})
    # TODO(P1): ScanSession.wait() 已落地（core/scanner.py），这段兜底只剩兼容旧包。
    deadline = time.time() + timeout
    while True:
        raw = session.status() or {}
        if _state_of(raw) != "running" or time.time() > deadline:
            return raw
        time.sleep(SCAN_POLL_SECONDS)


# ---------------------------------------------------------------- Api

class Api:
    """js_api 宿主。方法名与 CONTRACT.md 一一对应，返回值全部 JSON 可序列化。"""

    def __init__(self) -> None:
        self._items: Dict[str, JunkItem] = {}
        self._scan_result: Optional[Dict[str, Any]] = None
        self._reveal_keys: frozenset = frozenset()
        self._lock = threading.RLock()
        self._session: Any = None
        self._session_id: str = ""
        self._session_ctx: Optional[ProbeContext] = None
        self._session_committed = False
        self._data_ready = False

    # ---------- 扫描会话（契约 §3） ----------

    def scan_start(self, options: Any = None) -> Dict[str, Any]:
        """立即返回 scan_id，真正的扫描在 ScanSession 的后台线程里跑。"""
        try:
            if ScanSession is None:
                # TODO(P1): ScanSession 落地后删掉这段，改为直接构造。
                return _err(CODE_INTERNAL, "扫描会话未就绪")
            if self._session_running():
                return _err(CODE_SCANNING, "已有扫描在进行中，请等它结束或先取消")
            ctx = self._context(options)
            session = _make_session(ctx)
            scan_id = str(session.start())
            with self._lock:
                self._session = session
                self._session_id = scan_id
                self._session_ctx = ctx
                self._session_committed = False
            return {"ok": True, "scan_id": scan_id}
        except Exception as exc:  # noqa: BLE001 —— 桥接层必须吞掉一切
            return _err_from(exc, "启动扫描失败")

    def scan_status(self, payload: Any = None) -> Dict[str, Any]:
        """返回 ScanStatus；state 不再是 running 时把完整结果提交为当前快照。"""
        try:
            scan_id = str(_payload(payload).get("scan_id") or "").strip()
            session, _sid, ctx = self._current_session(scan_id)
            if session is None:
                return _err(CODE_NO_SCAN, "没有这个扫描会话，请先调用 scan_start()")
            raw = session.status()
            status = self._status_dict(raw, session, ctx)
            if _state_of(status) != "running":
                self._commit_session(session, raw, status, ctx)
            return status
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "读取扫描状态失败")

    def scan_cancel(self, payload: Any = None) -> Dict[str, Any]:
        try:
            scan_id = str(_payload(payload).get("scan_id") or "").strip()
            session, _sid, _ctx = self._current_session(scan_id)
            if session is None:
                return _err(CODE_NO_SCAN, "没有正在进行的扫描")
            try:
                state = _state_of(session.status())
            except Exception:  # noqa: BLE001 —— 状态读不出来也不该让取消失败
                state = ""
            if state and state != "running":
                return {"ok": True, "state": state, "cancelled": False}
            session.cancel()
            return {"ok": True, "state": "cancelling", "cancelled": True}
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "取消扫描失败")

    # ---------- 兼容接口：同步扫描 ----------

    def scan(self, options: Any = None) -> Dict[str, Any]:
        """内部 start + 阻塞等结果。CLI / 测试用，Web 不用（Web 用 scan_start）。"""
        try:
            ctx = self._context(options)
            if ScanSession is None:
                # P1 未落地：直接走 core 的同步扫描，CLI 与 test_core 照旧可用
                return self._publish(scan_now(ctx), ctx)

            if self._session_running():
                return _err(CODE_SCANNING, "已有扫描在进行中，请等它结束或先取消")
            session = _make_session(ctx)
            scan_id = str(session.start())
            with self._lock:
                self._session = session
                self._session_id = scan_id
                self._session_ctx = ctx
                self._session_committed = False

            # 兼容接口必须阻塞到出结果。P1 给了 ScanSession.wait()，一次等到位；
            # 老版本没有 wait() 才退回等 status()。两条路都不拥有线程、不建线程池。
            raw = _wait_session(session, SCAN_WAIT_SECONDS)
            state = _state_of(raw)
            if state == "running":
                try:
                    session.cancel()
                except Exception:  # noqa: BLE001
                    pass
                return _err(CODE_INTERNAL, "扫描超时，请重试或调小 budget_seconds")

            if state == "cancelled":
                return _err(CODE_CANCELLED, "扫描已被取消")
            if state == "error":
                message = str(raw.get("error") or "扫描失败")
                return _err(_code_for_error_text(message), f"扫描失败：{message}")
            status = self._status_dict(raw, session, ctx)
            self._commit_session(session, raw, status, ctx)
            result = status.get("result")
            if not isinstance(result, dict):
                return _err(CODE_INTERNAL, "扫描会话没有返回结果")
            return result
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "扫描失败")

    # ---------- 预演 / 执行 ----------

    def dry_run(self, payload: Any = None) -> Dict[str, Any]:
        try:
            ids = _extract_ids(payload)
            if not ids:
                return _err(CODE_BAD_IDS, "没有传入任何条目 id")
            blocked = self._gate_scan()
            if blocked is not None:
                return blocked
            with self._lock:
                empty = not self._items
            if empty:
                return _err(CODE_NO_SCAN, "还没有扫描结果，请先扫描")

            items, unknown = self._resolve(ids)
            opts_payload = _payload(payload)
            options = ExecuteOptions(
                dry_run=True,
                allow_direct_delete=_truthy(opts_payload.get("direct", False)),
                keep_recent_seconds=self._keep_seconds(opts_payload),
            )
            report = execute(items, options=options) if items else self._empty_report(True)
            return _execute_result(report, unknown)
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "预览失败")

    def execute(self, payload: Any = None, direct: Any = False,
                keep_minutes: Any = None) -> Dict[str, Any]:
        """真执行。只会被前端在用户点「确认清理」之后调用。"""
        try:
            opts = _payload(payload)
            ids = _extract_ids(opts if opts else payload)
            if not ids:
                return _err(CODE_BAD_IDS, "没有传入任何条目 id")
            blocked = self._gate_scan()
            if blocked is not None:
                return blocked
            with self._lock:
                empty = not self._items
            if empty:
                return _err(CODE_NO_SCAN, "还没有扫描结果，请先扫描")

            use_direct = _truthy(opts.get("direct", direct) if opts else direct)
            # 与 dry_run 共用同一个保留窗口解析：keep_recent_seconds（别名）优先，
            # keep_minutes 为主；旧的位置参数 keep_minutes 只在 payload 没给时兜底。
            keep_payload = dict(opts)
            if keep_minutes is not None and "keep_minutes" not in keep_payload:
                keep_payload["keep_minutes"] = keep_minutes
            options = ExecuteOptions(
                dry_run=False,
                allow_direct_delete=use_direct,
                keep_recent_seconds=self._keep_seconds(keep_payload),
            )
            items, unknown = self._resolve(ids)
            if not items:
                return _execute_result(self._empty_report(False), unknown)
            report = execute(items, options=options, journal=self._journal())
            return _execute_result(report, unknown)
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "清理失败")

    # ---------- 只读信息 ----------

    def get_rules(self, payload: Any = None) -> Any:
        try:
            return [{"kind": kind, "path": path, "reason": reason}
                    for kind, path, reason in whitelist.describe_rules()]
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "读取保护规则失败")

    def reveal(self, payload: Any = None) -> Dict[str, Any]:
        """只允许定位"最近一次扫描结果里出现过的路径或其父目录"。安全项。"""
        try:
            path = str(_payload(payload).get("path") or "").strip()
            if not path:
                return _err(CODE_OUT_OF_ROOT, "缺少 path")
            target = os.path.normpath(path)
            with self._lock:
                scanned = bool(self._items)
                keys = self._reveal_keys
            if not scanned:
                return _err(CODE_NO_SCAN, "还没有扫描结果，请先扫描")
            if _path_key(target) not in keys:
                return _err(CODE_OUT_OF_ROOT, f"路径不在最近一次扫描结果里，拒绝打开：{path}")
            if os.path.exists(target):
                args = ["explorer", "/select,", target]
            else:
                # 用户清理完再点 reveal：路径没了但仍在允许集里——退到父目录打开，
                # 绝不报 OUT_OF_ROOT（那是安全拒绝的语义，会让人以为被策略拦了）。
                parent = os.path.dirname(target)
                if not parent or not os.path.isdir(parent):
                    return _err(CODE_GONE, f"路径和它的父目录都不存在了：{path}")
                args = ["explorer", parent]
            subprocess.Popen(args, close_fds=True)
            return {"ok": True, "path": target}
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "定位失败")

    def export(self, payload: Any = None) -> Dict[str, Any]:
        """把前端给的 JSON 写到用户下载目录，返回真实路径。

        WebView2 会静默拦掉 <a download>（不抛异常，用户以为导出成功），所以
        导出必须走 Python 侧落盘。不弹对话框、不 import webview。
        """
        try:
            doc = _payload(payload).get("payload")
            if not isinstance(doc, dict):
                return _err(CODE_BAD_IDS, "导出内容必须是 JSON 对象（payload）")
            try:
                text = json.dumps(doc, ensure_ascii=False, indent=2)
                data = text.encode("utf-8")
            except (TypeError, ValueError) as exc:
                return _err(CODE_BAD_IDS, f"导出内容无法序列化：{type(exc).__name__}: {exc}")
            if len(data) > MAX_EXPORT_BYTES:
                return _err(CODE_BAD_IDS,
                            f"导出内容 {len(data)} 字节，超过 20 MiB 上限，拒绝写入")

            name = f"junkcleaner-{time.strftime('%Y%m%d-%H%M%S')}.json"
            profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
            downloads = os.path.join(profile, "Downloads")
            last_error: Optional[BaseException] = None

            # 首选下载目录：不存在就退，不替用户新建（契约要求）
            try:
                if not os.path.isdir(downloads):
                    raise FileNotFoundError(f"下载目录不存在：{downloads}")
                target = os.path.abspath(os.path.join(downloads, name))
                with open(target, "wb") as fh:
                    fh.write(data)
                return {"ok": True, "path": target, "bytes": len(data)}
            except OSError as exc:
                last_error = exc

            # 退路：程序自己的数据目录（这里允许创建）
            try:
                paths.ensure_data_dir()
                target = os.path.abspath(os.path.join(paths.DATA_DIR, name))
                with open(target, "wb") as fh:
                    fh.write(data)
                return {"ok": True, "path": target, "bytes": len(data)}
            except OSError as exc:
                last_error = exc

            return _err(CODE_IO,
                        f"下载目录和数据目录都写不进：{type(last_error).__name__}: {last_error}")
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "导出失败")

    def version(self, payload: Any = None) -> Dict[str, Any]:
        try:
            info = {
                "app": str(APP_VERSION),
                "python": platform.python_version(),
                "core": str(CORE_VERSION_FALLBACK),
                "webview": "",
                "ui": "web",
            }
            try:
                import webview  # noqa: PLC0415 —— 仅用于展示

                ver = getattr(webview, "__version__", "")
                if not ver:
                    try:
                        from importlib.metadata import version as dist_version  # noqa: PLC0415

                        ver = dist_version("pywebview")
                    except Exception:
                        ver = ""
                info["webview"] = str(ver)
            except Exception:
                info["webview"] = ""
            return info
        except Exception as exc:  # noqa: BLE001
            return _err_from(exc, "读取版本失败")

    # ---------- 内部：参数 ----------

    @staticmethod
    def _context(options: Any) -> ProbeContext:
        opts = _payload(options)
        ctx = ProbeContext(include_large=_truthy(opts.get("include_large", False)))
        if "budget_seconds" in opts:
            ctx.budget_seconds = _clamp_int(opts.get("budget_seconds"),
                                            int(ctx.budget_seconds), 1, 120)
        if "big_file_min" in opts:
            ctx.big_file_min = _clamp_int(opts.get("big_file_min"), ctx.big_file_min,
                                          1024 * 1024, 1024 ** 4)
        if "old_installer_days" in opts:
            ctx.old_installer_days = _clamp_int(opts.get("old_installer_days"),
                                                ctx.old_installer_days, 1, 3650)
        if "keep_recent_seconds" in opts:
            ctx.keep_recent_seconds = _clamp_int(opts.get("keep_recent_seconds"),
                                                 ctx.keep_recent_seconds, 0,
                                                 MAX_KEEP_MINUTES * 60)
        return ctx

    # ---------- 内部：结果形状 ----------

    @staticmethod
    def _result_dict(report: ScanReport, ctx: ProbeContext) -> Dict[str, Any]:
        return {
            "ok": True,
            "items": [_item_dict(i) for i in report.items],
            "summary": _summary_dict(report.items),
            "errors": [{"probe": e.probe, "label": e.label, "error": e.error}
                       for e in report.errors],
            "notes": list(report.notes),
            "duration_sec": round(max(0.0, report.finished_at - report.started_at), 3),
            "scanned_at": float(report.finished_at or now()),
            "options": {
                "include_large": bool(ctx.include_large),
                "big_file_min": int(ctx.big_file_min),
                "old_installer_days": int(ctx.old_installer_days),
                "keep_recent_seconds": int(ctx.keep_recent_seconds),
            },
        }

    def _publish(self, report: ScanReport, ctx: ProbeContext) -> Dict[str, Any]:
        """把一次完整扫描提交成当前快照（执行 / reveal 都读这份）。"""
        result = self._result_dict(report, ctx)
        with self._lock:
            self._items = {i.id: i for i in report.items}
            self._reveal_keys = _reveal_keys(report.items)
            self._scan_result = result
        return result

    @staticmethod
    def _status_dict(raw: Any, session: Any, ctx: Optional[ProbeContext]) -> Dict[str, Any]:
        """ScanSession.status() → web/CONTRACT.md 的 ScanStatus（只补 ok 与结果形状）。"""
        src = dict(raw) if isinstance(raw, dict) else {}
        result = src.get("result")
        report = _coerce_report(session, result)
        if report is not None and ctx is not None:
            result = Api._result_dict(report, ctx)
        elif isinstance(result, dict):
            result = dict(result)
            result.setdefault("ok", True)
        elif result is not None:
            result = None
        out = {"ok": True}
        out.update(src)
        out["state"] = str(src.get("state") or "error")
        out["result"] = result
        # ScanStatus.code：默认空串；error 按异常类型映射，cancelled 给 CANCELLED（契约 §5）
        out["code"] = ""
        if out["state"] == "error":
            out["code"] = _code_for_error_text(src.get("error"))
        elif out["state"] == "cancelled":
            out["code"] = CODE_CANCELLED
        # 前端 ScanStatus 要 duration_sec；ScanSession 只给两个时间戳，桥接层补上
        try:
            started = float(src.get("started_at") or 0.0)
            finished = float(src.get("finished_at") or 0.0)
            if started and not finished and out["state"] == "running":
                finished = time.time()
            out["duration_sec"] = round(max(0.0, finished - started), 3) if started else 0.0
        except (TypeError, ValueError):
            out["duration_sec"] = 0.0
        return out

    def _commit_session(self, session: Any, raw: Any, status: Dict[str, Any],
                        ctx: Optional[ProbeContext]) -> None:
        # raw 是 ScanSession.status() 的原始返回，result 里是 ScanReport 对象；
        # status["result"] 已经压成 JSON，拿它反推不回 JunkItem（会丢 allowed_roots）。
        raw_result = (raw or {}).get("result") if isinstance(raw, dict) else None
        report = _coerce_report(session, raw_result)
        result = status.get("result")
        with self._lock:  # 提交与查询同一把锁：前端看到 done 时快照一定已经换好
            if self._session_committed or self._session is not session:
                return
            self._session_committed = True
            if report is not None and ctx is not None:
                self._items = {i.id: i for i in report.items}
                self._reveal_keys = _reveal_keys(report.items)
                self._scan_result = result
            elif isinstance(result, dict):
                # ScanSession 只回 JSON 时没有 allowed_roots，没法安全地重建 JunkItem；
                # 保留结果供前端展示，执行侧仍等 P1 把 ScanReport 一并交出来。
                self._scan_result = result

    def _current_session(self, scan_id: str) -> Tuple[Any, str, Optional[ProbeContext]]:
        with self._lock:
            session = self._session
            sid = self._session_id
            ctx = self._session_ctx
        if session is None:
            return None, "", None
        if scan_id and sid and scan_id != sid:
            return None, "", None
        return session, sid, ctx

    def _session_running(self) -> bool:
        with self._lock:
            session = self._session
        if session is None:
            return False
        try:
            return _state_of(session.status()) == "running"
        except Exception:  # noqa: BLE001
            return False

    def _gate_scan(self) -> Optional[Dict[str, Any]]:
        """执行/预览前的扫描闸门。

        扫描在跑的时候 `self._items` 还是上一轮的快照：用户点「重新扫描」，扫描要跑
        0.3~2 秒，这期间点确认清理，删掉的是一整屏旧路径。所以 running 一律回 SCANNING，
        并且绝对不碰快照。返回 None 表示可以继续。

        顺手补一件事：会话已经收尾但前端还没轮询到终态时，快照同样还没换。这里先把它
        提交，免得"扫描刚结束就点清理"又拿旧清单执行。
        """
        with self._lock:
            session = self._session
            ctx = self._session_ctx
            committed = self._session_committed
        if session is None or committed:
            return None
        try:
            raw = session.status()
        except Exception:  # noqa: BLE001 —— 状态读不出来不该把用户挡在门外
            return None
        if _state_of(raw) == "running":
            return _err(CODE_SCANNING, SCANNING_MESSAGE)
        if ctx is not None:
            try:
                status = self._status_dict(raw, session, ctx)
                self._commit_session(session, raw, status, ctx)
            except Exception:  # noqa: BLE001 —— 提交失败只影响新鲜度，不该拦住执行
                pass
        return None

    # ---------- 内部：执行 ----------

    def _journal(self) -> Journal:
        """首次建 Journal 前把数据目录备好（幂等，含旧库迁移）。"""
        with self._lock:
            if not self._data_ready:
                paths.ensure_data_dir()
                self._data_ready = True
        return Journal(paths.DB_PATH)

    def _resolve(self, ids: Sequence[str]) -> Tuple[List[JunkItem], List[str]]:
        """id → JunkItem。顺序沿用 scanner 的排序（安全等级优先），与 Tk 版一致。"""
        found: List[JunkItem] = []
        unknown: List[str] = []
        with self._lock:
            for item_id in ids:
                item = self._items.get(item_id)
                if item is None:
                    unknown.append(item_id)
                else:
                    found.append(item)
        return sort_items(found), unknown

    @staticmethod
    def _keep_seconds(payload: Dict[str, Any]) -> int:
        """保留窗口的唯一解析点：dry_run 与 execute 都走这里。

        keep_recent_seconds 是给 CLI / 测试用的别名，出现就以它为准；
        否则按 keep_minutes（web/CONTRACT.md §1 声明的正式字段），缺省 15 分钟。
        """
        if "keep_recent_seconds" in payload:
            return _clamp_int(payload.get("keep_recent_seconds"),
                              DEFAULT_KEEP_MINUTES * 60, 0, MAX_KEEP_MINUTES * 60)
        minutes = _clamp_int(payload.get("keep_minutes"), DEFAULT_KEEP_MINUTES,
                             0, MAX_KEEP_MINUTES)
        return minutes * 60

    @staticmethod
    def _empty_report(dry_run: bool) -> ExecuteReport:
        stamp = now()
        return ExecuteReport(dry_run=dry_run, started_at=stamp, finished_at=stamp)


# ---------------------------------------------------------------- 模块级工具

def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(str(path or "")))


def _reveal_keys(items: Sequence[JunkItem]) -> frozenset:
    """reveal 的允许集：扫描结果里每条路径本身 + 它的父目录（契约外的安全加固）。"""
    keys = set()
    for item in items:
        if not item.path:
            continue
        key = _path_key(item.path)
        keys.add(key)
        parent = os.path.dirname(key)
        if parent and parent != key:
            keys.add(parent)
    return frozenset(keys)


def _coerce_report(session: Any, result: Any) -> Optional[ScanReport]:
    """从 ScanSession 手里拿到完整 ScanReport（有 items/allowed_roots 才能执行）。"""
    if isinstance(result, ScanReport):
        return result
    for attr in ("report", "scan_report", "last_report"):
        value = getattr(session, attr, None)
        if isinstance(value, ScanReport):
            return value
    return None
