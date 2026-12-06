"""契约层自检（P4）：桥接形状、错误码、扫描会话、reveal 加固、路径单一来源。

真正的业务判定在 core，这里只验 api 层"形状 + 会话托管 + 安全边界"：
  - scan() 兼容接口能真跑（只读，<60s）
  - scan_start → scan_status 轮询到 done/cancelled（P1 的 ScanSession 未落地则 SKIP，计入待复验）
  - dry_run 不传 id → BAD_IDS；没扫描过 → NO_SCAN
  - 扫描进行中 dry_run / execute → SCANNING，且不动上一轮快照（债 1）
  - execute 传未知 id → 该条 refused + UNKNOWN_ID，refused_count 计到
  - reveal 传扫描结果外的路径（C:\\Windows\\System32）→ 被拒
  - 字段齐全：键表直接 import acceptance_matrix，不抄第二份

用法：python tests\\test_contract.py（也兼容 pytest 收集）
"""

from __future__ import annotations

import inspect
import os
import shutil
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import acceptance_matrix as matrix  # noqa: E402  —— 键表唯一来源

PASSED = FAILED = SKIPPED = 0
SKIPPED_ITEMS: list[str] = []

try:  # pytest 可选：没装也照样能当脚本跑
    import pytest  # noqa: F401
except ImportError:  # pragma: no cover
    pytest = None


class SkipCheck(Exception):
    pass


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


def skip(name: str, reason: str) -> None:
    """P1 未落地的能力：不算失败，记进"待复验"。pytest 下走 pytest.skip。"""
    global SKIPPED
    SKIPPED += 1
    SKIPPED_ITEMS.append(f"{name}：{reason}")
    print(f"  SKIP {name} — {reason}")
    if os.environ.get("PYTEST_CURRENT_TEST") and pytest is not None:
        pytest.skip(reason)
    raise SkipCheck(reason)


def _lack(got, keys) -> list[str]:
    return [k for k in keys if k not in got]


# ---------------------------------------------------------------- 形状（不扫描）

def test_api_methods() -> None:
    from junkcleaner.ui.api import Api

    exposed = {
        n for n, _ in inspect.getmembers(Api, predicate=inspect.isfunction)
        if not n.startswith("_")
    }
    check("Api 公开方法恰好是契约的 9 个", exposed == set(matrix.CONTRACT_METHODS),
          str(sorted(exposed ^ set(matrix.CONTRACT_METHODS))))
    check("item_ids 已从公开面移除", not hasattr(Api, "item_ids"))


def test_shapes() -> None:
    from junkcleaner.core.catalog import tier as catalog_tier
    from junkcleaner.core.executor import ExecuteReport
    from junkcleaner.core.models import ActionResult, JunkItem
    from junkcleaner.ui import api as api_mod

    item = JunkItem(id="temp:0001", path=r"C:\Windows\Temp\x", category="temp",
                    category_label="临时文件", size=1024, protected=True,
                    parent=r"C:\Windows\Temp")
    d = api_mod._item_dict(item)
    check("Item 字段齐全", not _lack(d, matrix.ITEM_KEYS), str(_lack(d, matrix.ITEM_KEYS)))
    check("protect_code 给受保护条目兜底值", d.get("protect_code") == "PROTECTED", str(d.get("protect_code")))
    check("parent 透传", d.get("parent") == r"C:\Windows\Temp", str(d.get("parent")))
    check("tier 走 plain.tier_of（protected → report）", d.get("tier") == "report", str(d.get("tier")))

    summary = api_mod._summary_dict([item])
    check("Summary 字段齐全", not _lack(summary, matrix.SUMMARY_KEYS), str(_lack(summary, matrix.SUMMARY_KEYS)))
    check("report_items/report_size 计到", summary.get("report_items") == 1
          and summary.get("report_size") == 1024, str(summary.get("report_items")))
    check("report_size_text 有人话", bool(summary.get("report_size_text")))

    cat = (summary.get("categories") or [{}])[0]
    check("categories[] 字段齐全", not _lack(cat, matrix.CATEGORY_KEYS), str(_lack(cat, matrix.CATEGORY_KEYS)))
    check("类别 tier 取 catalog.tier(category)", cat.get("tier") == catalog_tier("temp"),
          f"{cat.get('tier')} != {catalog_tier('temp')}")
    check("类别 report_count 单列", cat.get("report_count") == 1, str(cat.get("report_count")))

    action = ActionResult("temp:0001", r"C:\x", "temp", "A", "recycle", 10,
                          "refused", "越界", "OUT_OF_ROOT")
    a = api_mod._action_dict(action)
    check("Action 字段齐全", not _lack(a, matrix.ACTION_KEYS), str(_lack(a, matrix.ACTION_KEYS)))
    check("Action.code 透传", a.get("code") == "OUT_OF_ROOT", str(a.get("code")))

    out = api_mod._execute_result(ExecuteReport())
    check("ExecuteResult 字段齐全", not _lack(out, matrix.EXECUTE_KEYS), str(_lack(out, matrix.EXECUTE_KEYS)))
    check("空报告 refused_count=0", out.get("refused_count") == 0)

    out = api_mod._execute_result(ExecuteReport(), ["ghost:1"])
    unknown = out["actions"][0]
    check("未知 id 记 refused 而非 failed",
          unknown.get("status") == "refused" and out.get("failed_count") == 0,
          f"{unknown.get('status')} failed={out.get('failed_count')}")
    check("未知 id 带 UNKNOWN_ID", unknown.get("code") == "UNKNOWN_ID", str(unknown.get("code")))
    check("refused_count 计到未知 id", out.get("refused_count") == 1, str(out.get("refused_count")))


def test_version() -> None:
    from junkcleaner.core.models import ScanReport
    from junkcleaner.ui.api import Api

    info = Api().version()
    for key in ("app", "python", "core", "webview", "ui"):
        check(f"version.{key} 存在", key in info, str(info))
    check("version.core 取 ScanReport().version", info.get("core") == ScanReport().version,
          f"{info.get('core')} != {ScanReport().version}")


def test_paths() -> None:
    import cli
    from junkcleaner import paths
    from junkcleaner.ui import api as api_mod
    from junkcleaner.ui import webui

    for name in ("ROOT_DIR", "DATA_DIR", "DB_PATH"):
        check(f"api.py 不再自算 {name}", not hasattr(api_mod, name))
    for name in ("ROOT_DIR", "DATA_DIR", "WEB_DIR"):
        check(f"webui.py 不再自算 {name}", not hasattr(webui, name))
    check("cli.py 不再自算 DEFAULT_DB", not hasattr(cli, "DEFAULT_DB"))
    check("webui 错误日志走 paths", webui.error_log_path() == paths.WEBUI_ERROR_LOG,
          webui.error_log_path())

    first = paths.ensure_data_dir()
    second = paths.ensure_data_dir()
    check("ensure_data_dir 幂等且返回 DATA_DIR", first == second == paths.DATA_DIR,
          f"{first} / {second}")


# ---------------------------------------------------------------- 错误码

def test_error_codes() -> None:
    from junkcleaner.ui.api import Api

    fresh = Api()
    out = fresh.dry_run({})
    check("dry_run 不传 id → BAD_IDS", out.get("code") == "BAD_IDS", str(out))
    out = fresh.dry_run({"ids": ["x:1"]})
    check("dry_run 没扫描过 → NO_SCAN", out.get("code") == "NO_SCAN", str(out))
    out = fresh.execute({"ids": ["x:1"]})
    check("execute 没扫描过 → NO_SCAN", out.get("code") == "NO_SCAN", str(out))


# ---------------------------------------------------------------- 扫描闸门（债 1）

def test_execute_while_scanning() -> None:
    """扫描进行中 execute / dry_run 一律 SCANNING，且一个字都不许动上一轮快照。

    这个闸门防的是：用户点「重新扫描」，扫描要跑 0.3~2 秒，这期间点确认清理，
    删掉的其实是上一轮的旧路径。
    """
    from junkcleaner.core.models import JunkItem, ScanReport
    from junkcleaner.probes import ProbeContext
    from junkcleaner.ui import api as api_mod

    class SlowSession:
        """慢会话：state 由测试手动翻，卡住"扫描中"那个窗口。"""

        def __init__(self) -> None:
            self.state = "running"
            self.report = None
            self.result = None

        def start(self) -> str:
            return "sid-slow"

        def status(self) -> dict:
            return {"state": self.state, "result": self.result}

        def wait(self, timeout=None) -> dict:
            return self.status()

        def cancel(self) -> None:
            self.state = "cancelled"

    api = api_mod.Api()
    old = JunkItem(id="temp:0001", path=r"C:\T\old.tmp", category="temp",
                   category_label="临时文件", size=1, kind="file")
    api._publish(ScanReport(items=[old]), ProbeContext())
    snapshot = api._items                  # 上一轮快照的 dict 本体（要看是不是同一个对象）
    check("闸门前已有上一轮快照", list(snapshot) == ["temp:0001"], str(list(snapshot)))

    session = SlowSession()
    api._session = session
    api._session_id = "sid-slow"
    api._session_ctx = ProbeContext()
    api._session_committed = False

    out = api.execute({"ids": ["temp:0001"]})
    check("扫描中 execute → SCANNING", out.get("code") == "SCANNING", str(out))
    check("SCANNING 时 ok=false", out.get("ok") is False, str(out))
    check("SCANNING 文案是给人看的", out.get("error") == api_mod.SCANNING_MESSAGE,
          str(out.get("error")))

    out = api.dry_run({"ids": ["temp:0001"]})
    check("扫描中 dry_run → SCANNING", out.get("code") == "SCANNING", str(out))

    check("扫描中快照没被换掉（同一个 dict 对象）", api._items is snapshot,
          f"{id(api._items)} vs {id(snapshot)}")
    check("扫描中快照内容一个字没动", list(api._items) == ["temp:0001"], str(list(api._items)))

    # 扫描收尾（done）后恢复正常：dry_run 走正常分支，不再报 SCANNING
    session.state = "done"
    out = api.dry_run({"ids": ["temp:0001"]})
    check("扫描结束后 dry_run 恢复正常",
          out.get("ok") is True and out.get("total_actions") == 1, str(out)[:300])
    after_exec = api.execute({"ids": ["ghost:9999"]})
    check("扫描结束后 execute 不再报 SCANNING", after_exec.get("code") != "SCANNING",
          str(after_exec)[:200])

    # cancelled / error 也算"结束"，同样放行
    for state in ("cancelled", "error"):
        session.state = state
        api._session_committed = False
        out = api.dry_run({"ids": ["temp:0001"]})
        check(f"扫描 {state} 后 dry_run 也恢复", out.get("ok") is True, str(out)[:200])

    # 会话还在跑（新建的一次）时，快照依旧归上一轮：再确认一遍闸门是活的
    api._session_committed = False
    session.state = "running"
    check("闸门可重复生效", api.dry_run({"ids": ["temp:0001"]}).get("code") == "SCANNING")
    session.state = "done"


# ---------------------------------------------------------------- 真扫描（只读）

_SCAN: dict = {}

def _scanned():
    if _SCAN:
        return _SCAN["api"], _SCAN["result"], _SCAN["elapsed"]
    from junkcleaner.ui.api import Api

    api = Api()
    started = time.time()
    result = api.scan({"budget_seconds": 2})
    elapsed = time.time() - started
    _SCAN.update(api=api, result=result, elapsed=elapsed)
    return api, result, elapsed


def test_scan_compat() -> None:
    _api, result, elapsed = _scanned()
    check("scan() 真跑通", result.get("ok") is True, str(result)[:300])
    check("scan() 耗时 <60s", elapsed < 60, f"{elapsed:.1f}s")
    check("ScanResult 有 items/summary", isinstance(result.get("items"), list)
          and isinstance(result.get("summary"), dict))
    summary = result.get("summary") or {}
    check("summary 三个口径都在",
          all(k in summary for k in ("total_size", "selectable_size", "safe_size")))
    items = result.get("items") or []
    if items:
        check("每条 item 字段齐全", all(not _lack(i, matrix.ITEM_KEYS) for i in items),
              "存在缺字段的条目")


def test_execute_unknown_id() -> None:
    api, result, _ = _scanned()
    if not result.get("ok"):
        skip("execute 未知 id", "扫描没跑起来，无快照可测")
    if not (result.get("summary") or {}).get("total_items"):
        skip("execute 未知 id", "本机没扫到条目，快照为空")
    out = api.execute({"ids": ["ghost:9999"]})
    check("未知 id 的 execute 整体 ok=true", out.get("ok") is True, str(out)[:300])
    actions = out.get("actions") or []
    check("未知 id 有一条 action", len(actions) == 1, str(len(actions)))
    if actions:
        check("未知 id 记 refused", actions[0].get("status") == "refused", str(actions[0]))
        check("未知 id 带 UNKNOWN_ID", actions[0].get("code") == "UNKNOWN_ID",
              str(actions[0].get("code")))
    check("refused_count 计到 1", out.get("refused_count") == 1, str(out.get("refused_count")))
    check("failed_count 不被 unknown 污染", out.get("failed_count") == 0,
          str(out.get("failed_count")))


def test_reveal() -> None:
    from junkcleaner.ui.api import Api

    api, result, _ = _scanned()
    if not result.get("ok"):
        skip("reveal 拒绝越界路径", "扫描没跑起来，无快照可测")
    out = api.reveal({"path": r"C:\Windows\System32"})
    check("reveal 扫描结果外的路径被拒", out.get("ok") is False, str(out))
    check("reveal 拒绝码是 OUT_OF_ROOT", out.get("code") == "OUT_OF_ROOT", str(out.get("code")))
    out = api.reveal({"path": ""})
    check("reveal 缺 path 被拒", out.get("ok") is False, str(out))
    out = Api().reveal({"path": r"C:\Windows\System32"})
    check("没扫描过则 reveal 报 NO_SCAN", out.get("code") == "NO_SCAN", str(out.get("code")))

    keys = api._reveal_keys
    first = (result.get("items") or [{}])[0].get("path") if result.get("items") else ""
    if first:
        import os as _os

        check("扫描结果里的路径在 reveal 允许集内",
              _os.path.normcase(_os.path.normpath(first)) in keys,
              first)


def test_cli_result_payload() -> None:
    """cli clean --json 的口径：failed 与 refused 分开，refused_count 一定在。"""
    import cli
    from junkcleaner.core.executor import ExecuteReport
    from junkcleaner.core.models import ActionResult

    actions = [
        ActionResult("a:1", r"C:\x\a", "temp", "A", "recycle", 10, "deleted"),
        ActionResult("a:2", r"C:\x\b", "temp", "C", "recycle", 10, "failed", "IO 错误", "IO"),
        ActionResult("a:3", r"C:\x\c", "temp", "C", "recycle", 10, "refused", "越界", "OUT_OF_ROOT"),
        ActionResult("a:4", r"C:\x\d", "temp", "C", "recycle", 10, "refused", "白名单", "OUT_OF_ROOT"),
        ActionResult("a:5", r"C:\x\e", "temp", "C", "recycle", 10, "skipped", "占用", "LOCKED"),
    ]
    payload = cli._result_payload(ExecuteReport(dry_run=False, actions=actions))
    check("cli --json 带 refused_count", payload.get("refused_count") == 2, str(payload.get("refused_count")))
    check("cli --json failed 只数 failed", payload.get("failed_count") == 1, str(payload.get("failed_count")))
    check("cli --json 跳过/成功分开", payload.get("skipped_count") == 1
          and payload.get("deleted_count") == 1, str(payload))
    check("最常见拒绝 code", cli._top_refused_code(ExecuteReport(actions=actions)) == "OUT_OF_ROOT",
          cli._top_refused_code(ExecuteReport(actions=actions)))


def test_summary_top_level() -> None:
    """同批父项（truncate）已在结果里时，子项不再进汇总口径；items 数组仍全给。"""
    from junkcleaner.core.models import JunkItem, ScanReport
    from junkcleaner.probes import ProbeContext
    from junkcleaner.ui import api as api_mod

    payload = 6 * 1024 * 1024
    parent = JunkItem(id="temp:0001", path=r"C:\T\Temp", category="temp",
                      category_label="临时文件", size=payload, delete_mode="truncate", kind="dir")
    child = JunkItem(id="temp:0002", path=r"C:\T\Temp\big6.bin", category="temp",
                     category_label="临时文件", size=payload, delete_mode="recycle",
                     kind="file", parent=parent.path)
    summary = api_mod._summary_dict([parent, child])
    check("父+子 total_size 不重复", summary["total_size"] == payload, str(summary["total_size"]))
    check("父+子 safe_size 不重复", summary["safe_size"] == payload, str(summary["safe_size"]))
    check("父+子 selectable_size 不重复", summary["selectable_size"] == payload,
          str(summary["selectable_size"]))
    check("父+子 total_items 用行数", summary["total_items"] == 2, str(summary["total_items"]))
    cat = summary["categories"][0]
    check("categories[].size 不重复", cat["size"] == payload, str(cat["size"]))
    check("categories[].count 用行数", cat["count"] == 2, str(cat["count"]))
    check("selectable_count 用行数", cat["selectable_count"] == 2, str(cat["selectable_count"]))
    check("report_count 用行数", cat["report_count"] == 0, str(cat["report_count"]))

    report = ScanReport(items=[parent, child])
    result = api_mod.Api._result_dict(report, ProbeContext())
    check("items 数组仍给父子两条", len(result["items"]) == 2, str(len(result["items"])))
    check("结果里的 summary 也已去重", result["summary"]["total_size"] == payload,
          str(result["summary"]["total_size"]))

    # 父项不是 truncate（比如整目录回收）时不按父项裁剪，保持原口径
    recycle_parent = JunkItem(id="temp:0003", path=parent.path, category="temp",
                              category_label="临时文件", size=payload, delete_mode="recycle",
                              kind="dir")
    child2 = JunkItem(id="temp:0004", path=child.path, category="temp",
                      category_label="临时文件", size=payload, delete_mode="recycle",
                      kind="file", parent=recycle_parent.path)
    other = api_mod._summary_dict([recycle_parent, child2])
    check("非 truncate 父项不触发去重", other["total_size"] == payload * 2, str(other["total_size"]))


def test_export() -> None:
    """export 落盘：Downloads 优先，不存在退 DATA_DIR，两边都不行给 IO。"""
    import json
    import re

    from junkcleaner import paths
    from junkcleaner.ui import api as api_mod

    check("导出上限是 20 MiB", api_mod.MAX_EXPORT_BYTES == 20 * 1024 * 1024,
          str(api_mod.MAX_EXPORT_BYTES))
    api = api_mod.Api()
    old_profile = os.environ.get("USERPROFILE")
    home = tempfile.mkdtemp(prefix="jc-export-")
    downloads = os.path.join(home, "Downloads")
    os.makedirs(downloads)
    doc = {"exported_at": "2026-12-05T00:00:00Z", "items": [{"id": "temp:0001"}], "中文": "测试"}
    try:
        os.environ["USERPROFILE"] = home
        out = api.export({"payload": doc})
        path = str(out.get("path") or "")
        check("export 返回 ok", out.get("ok") is True, str(out))
        check("export 落在 Downloads", os.path.normcase(os.path.dirname(path))
              == os.path.normcase(downloads), path)
        check("export 文件名格式", bool(re.fullmatch(r"junkcleaner-\d{8}-\d{6}\.json",
                                                    os.path.basename(path))), path)
        if path and os.path.isfile(path):
            check("export bytes 与文件一致", os.path.getsize(path) == out.get("bytes"),
                  f"{os.path.getsize(path)} vs {out.get('bytes')}")
            with open(path, encoding="utf-8") as fh:
                check("export 内容一致", json.load(fh) == doc)
        else:
            check("export 文件真的存在", False, path)

        check("export 非 dict → BAD_IDS", api.export({"payload": []}).get("code") == "BAD_IDS")
        check("export 缺 payload → BAD_IDS", api.export({}).get("code") == "BAD_IDS")
        check("export 无法序列化 → BAD_IDS",
              api.export({"payload": {"x": object()}}).get("code") == "BAD_IDS")

        old_limit = api_mod.MAX_EXPORT_BYTES
        api_mod.MAX_EXPORT_BYTES = 64
        try:
            big = api.export({"payload": {"x": "a" * 100}})
        finally:
            api_mod.MAX_EXPORT_BYTES = old_limit
        check("export 超上限拒绝", big.get("code") == "BAD_IDS", str(big))

        # 下载目录不存在 → 退 DATA_DIR（这里允许创建）
        no_dl = tempfile.mkdtemp(prefix="jc-export-nodl-")
        try:
            os.environ["USERPROFILE"] = no_dl
            out = api.export({"payload": {"a": 1}})
            data_path = str(out.get("path") or "")
            check("无下载目录退 DATA_DIR",
                  out.get("ok") is True and os.path.normcase(os.path.dirname(data_path))
                  == os.path.normcase(os.path.abspath(paths.DATA_DIR)), str(out))
            if os.path.isfile(data_path):
                os.remove(data_path)

            # 两边都写不进 → IO
            blocker = os.path.join(no_dl, "blocker")
            with open(blocker, "w", encoding="utf-8") as fh:
                fh.write("x")
            old_data = paths.DATA_DIR
            paths.DATA_DIR = os.path.join(blocker, "data")
            try:
                out = api.export({"payload": {"a": 1}})
            finally:
                paths.DATA_DIR = old_data
            check("两边都写不进 → IO", out.get("code") == "IO", str(out))
        finally:
            shutil.rmtree(no_dl, ignore_errors=True)
    finally:
        if old_profile is None:
            os.environ.pop("USERPROFILE", None)
        else:
            os.environ["USERPROFILE"] = old_profile
        shutil.rmtree(home, ignore_errors=True)


def test_keep_window_shared() -> None:
    """dry_run 与 execute 共用同一个保留窗口解析：别名优先，主字段兜底。"""
    from junkcleaner.core.models import JunkItem, ScanReport
    from junkcleaner.probes import ProbeContext
    from junkcleaner.ui import api as api_mod

    api = api_mod.Api()
    item = JunkItem(id="temp:0001", path=r"C:\T\x.tmp", category="temp",
                    category_label="临时文件", size=1, kind="file")
    api._publish(ScanReport(items=[item]), ProbeContext())

    check("keep_minutes → 秒", api._keep_seconds({"keep_minutes": 5}) == 300,
          str(api._keep_seconds({"keep_minutes": 5})))
    check("keep_recent_seconds 优先", api._keep_seconds(
        {"keep_minutes": 5, "keep_recent_seconds": 61}) == 61,
        str(api._keep_seconds({"keep_minutes": 5, "keep_recent_seconds": 61})))
    check("缺省 15 分钟", api._keep_seconds({}) == 900, str(api._keep_seconds({})))

    captured: list = []
    original_execute = api_mod.execute
    original_journal = api._journal

    def fake_execute(items, options=None, journal=None, progress=None):
        captured.append(options.keep_recent_seconds)
        return api_mod.ExecuteReport(dry_run=bool(options.dry_run))

    api_mod.execute = fake_execute  # type: ignore[assignment]
    api._journal = lambda: None  # type: ignore[assignment]
    try:
        api.dry_run({"ids": ["temp:0001"], "keep_minutes": 5})
        api.execute({"ids": ["temp:0001"], "keep_minutes": 5})
        api.dry_run({"ids": ["temp:0001"], "keep_minutes": 5, "keep_recent_seconds": 61})
        api.execute({"ids": ["temp:0001"], "keep_minutes": 5, "keep_recent_seconds": 61})
    finally:
        api_mod.execute = original_execute  # type: ignore[assignment]
        api._journal = original_journal  # type: ignore[assignment]
    check("dry_run / execute 同一 payload 得到同一窗口", captured == [300, 300, 61, 61], str(captured))


def test_cli_exit_codes() -> None:
    """未知 id / 拒绝 / 缺 --yes 降级 → 退出码 2，JSON 的 refused_count 如实。"""
    import contextlib
    import io
    import json
    import types

    import cli
    from junkcleaner.core.models import JunkItem, ScanReport

    root = tempfile.mkdtemp(prefix="jc-cli-")
    try:
        known = os.path.join(root, "known.tmp")
        with open(known, "wb") as fh:
            fh.write(b"x" * 32)
        report = ScanReport(items=[JunkItem(id="temp:0001", path=known, category="temp",
                                            category_label="临时文件", size=32, kind="file",
                                            allowed_roots=[root])])
        repfile = os.path.join(root, "report.json")
        with open(repfile, "w", encoding="utf-8") as fh:
            json.dump(report.to_dict(), fh, ensure_ascii=False)

        def args(**kw):
            base = dict(report=repfile, ids=["ghost:9999"], ids_file=None, dry_run=True,
                        yes=False, direct=False, keep_recent=900, db=None, no_journal=True,
                        json=None)
            base.update(kw)
            return types.SimpleNamespace(**base)

        out_json = os.path.join(root, "out.json")
        with contextlib.redirect_stdout(io.StringIO()):
            code = cli.cmd_clean(args(json=out_json))
        payload = json.load(open(out_json, encoding="utf-8"))
        check("未知 id 退出码 2", code == 2, str(code))
        check("未知 id 计入 refused_count", payload.get("refused_count") == 1,
              str(payload.get("refused_count")))
        check("未知 id 在 actions 里标 UNKNOWN_ID",
              payload["actions"][0].get("code") == "UNKNOWN_ID", str(payload["actions"]))

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.cmd_clean(args(ids=["temp:0001"], dry_run=False, yes=False))
        check("缺 --yes 降级也回退出码 2", code == 2, str(code))
        check("降级时不真删", os.path.exists(known))
        check("缺 --yes 的说明文案", "缺少 --yes" in buf.getvalue(), buf.getvalue()[-200:])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_reveal_deleted_path() -> None:
    """清理完再点 reveal：路径已在允许集里但不存在 → 退父目录，不是 OUT_OF_ROOT。"""
    from junkcleaner.core.models import JunkItem, ScanReport
    from junkcleaner.probes import ProbeContext
    from junkcleaner.ui import api as api_mod

    root = tempfile.mkdtemp(prefix="jc-reveal-")
    gone = os.path.join(root, "gone.tmp")
    try:
        api = api_mod.Api()
        report = ScanReport(items=[JunkItem(id="temp:9001", path=gone, category="temp",
                                            category_label="临时文件", size=1)])
        api._publish(report, ProbeContext())
        calls: list = []
        original = api_mod.subprocess.Popen
        api_mod.subprocess.Popen = lambda args, **kwargs: calls.append(args)  # type: ignore[assignment]
        try:
            out = api.reveal({"path": gone})
        finally:
            api_mod.subprocess.Popen = original  # type: ignore[assignment]
        check("已删路径 reveal 成功（不报 OUT_OF_ROOT）", out.get("ok") is True, str(out))
        check("已删路径退回父目录", bool(calls) and calls[0][-1] == root, str(calls))
        check("已删路径不带安全拒绝码", out.get("code") in (None, ""), str(out.get("code")))
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_wait_prefers_wait() -> None:
    """api 等 ScanSession 时优先 wait()，不许再自己轮询 status()。"""
    from junkcleaner.ui import api as api_mod

    class FakeSession:
        def __init__(self) -> None:
            self.calls = 0

        def wait(self, timeout=None):
            self.calls += 1
            return {"state": "done", "result": None}

        def status(self):
            raise AssertionError("有 wait() 就不该轮询 status()")

    fake = FakeSession()
    raw = api_mod._wait_session(fake, 1)
    check("api 等会话优先用 wait()", raw.get("state") == "done" and fake.calls == 1, str(raw))


def test_status_code() -> None:
    """ScanStatus 必须永远带 code：默认空串，error 映射，cancelled 给 CANCELLED。"""
    from junkcleaner.probes import ProbeContext
    from junkcleaner.ui.api import Api

    class FakeSession:
        def __init__(self, raw: dict) -> None:
            self._raw = raw

        def status(self) -> dict:
            return dict(self._raw)

    cases = [
        ({"state": "running"}, ""),
        ({"state": "done"}, ""),
        ({"state": "error", "error": "OSError: [Errno 5] boom"}, "IO"),
        ({"state": "error", "error": "PermissionError: [Errno 13] denied"}, "IO"),
        ({"state": "error", "error": "FileNotFoundError: [Errno 2] gone"}, "GONE"),
        ({"state": "error", "error": "RuntimeError: boom"}, "INTERNAL"),
        ({"state": "error", "error": ""}, "INTERNAL"),
        ({"state": "cancelled", "error": ""}, "CANCELLED"),
    ]
    for raw, want in cases:
        api = Api()
        api._session = FakeSession(raw)
        api._session_id = "sid"
        api._session_ctx = ProbeContext()
        status = api.scan_status({"scan_id": "sid"})
        check(f"ScanStatus code（{raw['state']} / {raw.get('error') or '无'}）= {want or '空串'}",
              status.get("code") == want, str(status.get("code")))


def test_scan_session() -> None:
    from junkcleaner.ui.api import Api, ScanSession

    if ScanSession is None:
        skip("scan_start/scan_status", "P1 core.scanner.ScanSession 未落地（scan_start 返回 INTERNAL），待复验")
    check("ScanSession 提供 wait()（api 用一次等待，不轮询）",
          callable(getattr(ScanSession, "wait", None)))
    api = Api()
    started = api.scan_start({"budget_seconds": 2})
    if not started.get("ok"):
        if started.get("code") == "INTERNAL":
            skip("scan_start/scan_status", f"扫描会话未就绪：{started.get('error')}")
        check("scan_start 返回 ok", False, str(started))
        return
    scan_id = started.get("scan_id")
    check("scan_start 返回 scan_id", bool(scan_id), str(started))

    deadline = time.time() + 90
    state = "running"
    status: dict = {}
    while time.time() < deadline:
        status = api.scan_status({"scan_id": scan_id})
        if not status.get("ok"):
            break
        state = str(status.get("state") or "")
        if state != "running":
            break
        time.sleep(0.1)
    check("scan_status 轮询到终态", state in ("done", "cancelled"), str(status)[:300])
    check("ScanStatus 有 duration_sec", isinstance(status.get("duration_sec"), (int, float)),
          str(status.get("duration_sec")))
    if state == "done":
        check("done 时带完整 result", isinstance(status.get("result"), dict), str(status)[:200])
    if state == "cancelled":
        check("cancelled 时 result 是部分结果", isinstance(status.get("result"), dict), str(status)[:200])

    # 会话跑完后快照必须换好，否则前端"扫完再 preview/execute"会报 NO_SCAN
    if state == "done" and isinstance(status.get("result"), dict):
        items = status["result"].get("items") or []
        check("会话结果提交成当前快照", bool(api._items), f"快照 {len(api._items)} 条 / 结果 {len(items)} 条")
        if items:
            rid = items[0].get("id")
            out = api.dry_run({"ids": [rid]})
            check("scan_start 之后 dry_run 认得条目（非 NO_SCAN）",
                  out.get("ok") is True and out.get("total_actions") == 1, str(out)[:300])

    out = api.scan_cancel({"scan_id": scan_id})
    check("scan_cancel 已结束后也返回 ok", out.get("ok") is True, str(out))


def test_scan_cancel() -> None:
    from junkcleaner.ui.api import Api, ScanSession

    if ScanSession is None:
        skip("scan_cancel", "P1 ScanSession 未落地，待复验")
    api = Api()
    started = api.scan_start({"budget_seconds": 2})
    if not started.get("ok"):
        if started.get("code") == "INTERNAL":
            skip("scan_cancel", f"扫描会话未就绪：{started.get('error')}")
        check("取消前 scan_start 返回 ok", False, str(started))
        return
    scan_id = started["scan_id"]
    out = api.scan_cancel({"scan_id": scan_id})
    check("scan_cancel 返回 ok", out.get("ok") is True, str(out))

    deadline = time.time() + 30
    state = "running"
    status: dict = {}
    while time.time() < deadline:
        status = api.scan_status({"scan_id": scan_id})
        if not status.get("ok"):
            break
        state = str(status.get("state") or "")
        if state != "running":
            break
        time.sleep(0.02)
    check("取消后状态收敛到 cancelled/done", state in ("cancelled", "done"), str(status)[:200])
    if state == "cancelled":
        notes = (status.get("result") or {}).get("notes") or []
        check("取消结果带'结果不完整'说明", any("取消" in str(n) for n in notes), str(notes))
    out = Api().scan_cancel({"scan_id": "no-such-session"})
    check("未知会话 scan_cancel → NO_SCAN", out.get("code") == "NO_SCAN", str(out))


# ---------------------------------------------------------------- runner

def main() -> int:
    tests = (
        test_api_methods,
        test_shapes,
        test_version,
        test_paths,
        test_error_codes,
        test_execute_while_scanning,
        test_cli_result_payload,
        test_cli_exit_codes,
        test_export,
        test_keep_window_shared,
        test_summary_top_level,
        test_scan_compat,
        test_execute_unknown_id,
        test_reveal,
        test_reveal_deleted_path,
        test_wait_prefers_wait,
        test_status_code,
        test_scan_session,
        test_scan_cancel,
    )
    for fn in tests:
        print(f"\n[{fn.__name__}]")
        try:
            fn()
        except SkipCheck:
            pass
        except Exception:
            globals()["FAILED"] += 1
            traceback.print_exc()
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项，跳过 {SKIPPED} 项")
    if SKIPPED_ITEMS:
        print("待复验：")
        for line in SKIPPED_ITEMS:
            print(f"  - {line}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
