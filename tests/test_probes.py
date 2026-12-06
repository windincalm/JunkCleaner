"""探针契约自检：Target 唯一声明点、validate、0 字节过滤、聚合阈值、取消。

只写 jc-fixture-* 临时目录，跑完删干净；不碰真实用户目录，不执行删除。
"""

from __future__ import annotations

import contextlib
import inspect
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner.core.models import ScanReport
from junkcleaner.core.scanner import (
    ScanCancel, ScanSession, _effective_safety, build_items, scan,
)
from junkcleaner.probes import PROBE_CLASSES, dev_caches, load_probes
from junkcleaner.probes import system_junk, temp_files
from junkcleaner.probes.base import Candidate, Probe, ProbeContext, Target
from junkcleaner.probes.browsers import BrowserCacheProbe


# ---------------------------------------------------------------- fixture

ENV_KEYS = ("TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "SystemRoot", "ProgramData", "SystemDrive")


@contextlib.contextmanager
def fake_env():
    """把所有会被探针读到的环境变量指到 fixture，避免读到真实目录。"""
    root = tempfile.mkdtemp(prefix="jc-fixture-")
    env = {
        "TEMP": os.path.join(root, "Temp"),
        "TMP": os.path.join(root, "Temp"),
        "USERPROFILE": os.path.join(root, "user"),
        "LOCALAPPDATA": os.path.join(root, "user", "AppData", "Local"),
        "APPDATA": os.path.join(root, "user", "AppData", "Roaming"),
        "SystemRoot": os.path.join(root, "Windows"),
        "ProgramData": os.path.join(root, "ProgramData"),
        "SystemDrive": root,
    }
    for path in env.values():
        os.makedirs(path, exist_ok=True)
    old = {key: os.environ.get(key) for key in ENV_KEYS}
    os.environ.update(env)
    try:
        yield env
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(root, ignore_errors=True)


def make_file(path: str, size: int) -> None:
    """造一个指定 st_size 的文件；大文件用 seek 造稀疏文件，不真占磁盘。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        if size > 0:
            fh.seek(size - 1)
            fh.write(b"\0")


def same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def make_probe(probe_id: str = "temp", targets=()):
    """按需现造一个测试探针，避免碰到真实探针的数据库。"""

    class _Probe(Probe):
        id = probe_id

        def targets(self):
            return tuple(targets)

    return _Probe()


class SlowProbe(Probe):
    """每 10ms 产出一条候选，用来验证取消能不能真的打断扫描。"""

    id = "temp"

    def targets(self):
        return ()

    def collect(self, ctx):
        base = os.path.join(tempfile.gettempdir(), "jc-fixture-cancel")
        for i in range(400):
            time.sleep(0.01)
            yield Candidate(path=os.path.join(base, f"{i}.tmp"))


def wait_state(session: ScanSession, timeout: float = 2.0) -> dict:
    deadline = time.monotonic() + timeout
    status = session.status()
    while status["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.01)
        status = session.status()
    return status


# ---------------------------------------------------------------- 契约

class ProbeContractTest(unittest.TestCase):
    def test_target_is_frozen_dataclass(self):
        from dataclasses import FrozenInstanceError

        target = Target(path="C:\\jc-test")
        with self.assertRaises(FrozenInstanceError):
            target.path = "C:\\jc-other"

    def test_all_probes_validate_clean(self):
        probes = load_probes(validate=True)
        self.assertEqual(len(PROBE_CLASSES), len(probes))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            load_probes(validate=True)
        self.assertEqual("", buf.getvalue(), f"validate() 有问题：{buf.getvalue()}")
        for probe in probes:
            self.assertEqual([], probe.validate(), probe.__class__.__name__)

    def test_no_probe_overrides_roots(self):
        for cls in PROBE_CLASSES:
            self.assertNotIn("roots", cls.__dict__, f"{cls.__name__} 重写了 roots()")

    def test_roots_override_is_rejected_at_class_creation(self):
        with self.assertRaises(TypeError):
            class BadProbe(Probe):  # noqa: F811 —— 故意的违规样例
                id = "temp"

                def roots(self):
                    return ()

    def test_roots_derive_from_targets(self):
        for cls in PROBE_CLASSES:
            probe = cls()
            expected = tuple(t.path for t in probe.targets() if t.path)
            self.assertEqual(expected, tuple(probe.roots()), cls.__name__)

    def test_validate_reports_metadata_mismatch(self):
        class WrongMeta(Probe):
            id = "logs"                 # catalog: 系统日志与诊断 / B / recycle
            label = "随便写的"
            safety = "A"
            delete_mode = "manual"

            def targets(self):
                return ()

        issues = "\n".join(WrongMeta().validate())
        self.assertIn("label", issues)
        self.assertIn("safety", issues)
        self.assertIn("delete_mode", issues)

    def test_validate_reports_whitelisted_target(self):
        user = os.environ.get("USERPROFILE", "")

        class Blocked(Probe):
            id = "bigfiles"

            def targets(self):
                return (Target(path=user, kind="dir"),)

        issues = "\n".join(Blocked().validate())
        self.assertIn("白名单", issues)

    def test_validate_reports_unknown_id(self):
        class Unknown(Probe):
            id = "no-such-category"

        issues = "\n".join(Unknown().validate())
        self.assertIn("CATALOG", issues)

    def test_validate_reports_reparse_point(self):
        with fake_env() as env:
            real = os.path.join(env["USERPROFILE"], "real")
            link = os.path.join(env["USERPROFILE"], "link")
            os.makedirs(real)
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link, real],
                capture_output=True, text=True, check=False,
            )
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                probe = make_probe("temp", [Target(path=link, kind="dir")])
                issues = "\n".join(probe.validate())
                self.assertIn("reparse point", issues)
                self.assertIn("字面根内", issues, "junction 的真实路径在字面根外，必须报")
            finally:
                os.rmdir(link)


class CollectDefaultTest(unittest.TestCase):
    def test_skips_zero_byte_and_empty_dir(self):
        with fake_env() as env:
            empty_dir = os.path.join(env["TEMP"], "empty")
            zero_file = os.path.join(env["TEMP"], "zero.tmp")
            good_dir = os.path.join(env["TEMP"], "good")
            os.makedirs(empty_dir)
            os.makedirs(good_dir)
            make_file(zero_file, 0)
            make_file(os.path.join(good_dir, "a.bin"), 16)
            probe = make_probe("temp", [
                Target(path=empty_dir, kind="dir"),
                Target(path=zero_file, kind="file"),
                Target(path=good_dir, kind="dir"),
            ])
            cands = list(probe.collect(ProbeContext()))
            self.assertEqual([good_dir], [c.path for c in cands])

    def test_parent_is_nearest_declared_ancestor(self):
        with fake_env() as env:
            parent = os.path.join(env["TEMP"], "parent")
            child = os.path.join(parent, "child")
            make_file(os.path.join(child, "x.bin"), 8)
            probe = make_probe("temp", [
                Target(path=parent, kind="dir"),
                Target(path=child, kind="dir"),
            ])
            cands = {c.path: c for c in probe.collect(ProbeContext())}
            self.assertEqual(parent, cands[child].parent)


# ---------------------------------------------------------------- temp

class TempProbeTest(unittest.TestCase):
    def test_child_threshold_and_parent(self):
        with fake_env() as env:
            root = env["TEMP"]
            big_file = os.path.join(root, "big.bin")
            small_file = os.path.join(root, "small.bin")
            zero_file = os.path.join(root, "zero.bin")
            big_dir = os.path.join(root, "bigdir")
            small_dir = os.path.join(root, "smalldir")
            make_file(big_file, 6 * 1024 * 1024)
            make_file(small_file, 1024 * 1024)
            make_file(zero_file, 0)
            make_file(os.path.join(big_dir, "a.bin"), 6 * 1024 * 1024)
            make_file(os.path.join(small_dir, "a.bin"), 4096)

            probe = temp_files.TempFilesProbe()
            cands = list(probe.collect(ProbeContext()))
            paths = [c.path for c in cands]

            self.assertTrue(any(same_path(p, big_file) for p in paths), "≥5 MiB 的文件应列出")
            self.assertTrue(any(same_path(p, big_dir) for p in paths), "≥5 MiB 的目录应列出")
            self.assertFalse(any(same_path(p, small_file) for p in paths), "1 MiB 文件不该列")
            self.assertFalse(any(same_path(p, small_dir) for p in paths), "小目录不该列")
            self.assertFalse(any(same_path(p, zero_file) for p in paths), "0 字节条目任何探针都不许产出")

            child = next(c for c in cands if same_path(c.path, big_file))
            self.assertTrue(same_path(child.parent, root), "子项必须填 parent=父目录 path")

            parent_entry = next(
                c for c in cands
                if same_path(c.path, root) and c.kind == "dir" and not c.parent
            )
            self.assertEqual("truncate", parent_entry.delete_mode)

    def test_probe_never_yields_zero_size(self):
        with fake_env() as env:
            root = env["TEMP"]
            make_file(os.path.join(root, "zero.bin"), 0)
            os.makedirs(os.path.join(root, "empty-dir"))
            probe = temp_files.TempFilesProbe()
            for cand in probe.collect(ProbeContext()):
                if cand.parent:                 # 父项要等 scanner 量完才有体积，看子项就够
                    self.assertGreater(cand.size_hint, 0, cand.path)

    def test_child_min_bytes_is_configurable(self):
        with fake_env() as env:
            root = env["TEMP"]
            small = os.path.join(root, "small.bin")
            make_file(small, 1024 * 1024)
            probe = temp_files.TempFilesProbe()
            paths = [c.path for c in probe.collect(ProbeContext())]
            self.assertFalse(any(same_path(p, small) for p in paths))
            probe = temp_files.TempFilesProbe()          # 新实例，别吃上一轮的 targets 缓存
            paths = [c.path for c in probe.collect(ProbeContext(child_min_bytes=0))]
            self.assertTrue(any(same_path(p, small) for p in paths))

    def test_children_capped_by_context(self):
        with fake_env() as env:
            root = env["TEMP"]
            for i in range(8):
                make_file(os.path.join(root, f"big{i}.bin"), 6 * 1024 * 1024)
            probe = temp_files.TempFilesProbe()
            ctx = ProbeContext(max_children=5)
            children = [c for c in probe.collect(ctx) if c.parent]
            self.assertEqual(5, len(children))
            self.assertTrue(any("只列前 5 个" in note for note in ctx.notes))

    def test_targets_are_temp_roots(self):
        with fake_env() as env:
            probe = temp_files.TempFilesProbe()
            self.assertTrue(any(same_path(t.path, env["TEMP"]) for t in probe.targets()))

    def test_child_parent_points_to_a_real_parent_item(self):
        """父项 + 子项同时入列时，子项的 parent 必须指向真实存在的那条父项。"""
        with fake_env() as env:
            root = env["TEMP"]
            make_file(os.path.join(root, "big.bin"), 6 * 1024 * 1024)
            report = scan(ProbeContext(), [temp_files.TempFilesProbe()])
            by_path = {item.path: item for item in report.items}
            children = [item for item in report.items if item.parent]
            self.assertTrue(children, "≥5 MiB 的子项应该产出")
            for child in children:
                self.assertIn(child.parent, by_path, child.path)
                parent = by_path[child.parent]
                self.assertEqual("truncate", parent.delete_mode)
                self.assertEqual("", parent.parent, "父项是顶层条目")


# ---------------------------------------------------------------- browser / devcache

class BrowserProbeTest(unittest.TestCase):
    def test_profile_cache_targets_are_discovered_dynamically(self):
        with fake_env() as env:
            base = os.path.join(env["LOCALAPPDATA"], "Google", "Chrome", "User Data")
            cache = os.path.join(base, "Default", "Code Cache")
            make_file(os.path.join(cache, "js", "index"), 4096)
            probe = BrowserCacheProbe()
            paths = [t.path for t in probe.targets()]
            self.assertTrue(any(same_path(p, cache) for p in paths))
            self.assertTrue(any(same_path(r, cache) for r in probe.roots()), "roots 必须从 targets 派生")


class DevCacheConfigTest(unittest.TestCase):
    def test_blocked_and_junction_targets_removed(self):
        source = inspect.getsource(dev_caches)
        self.assertNotIn('_appdata("Code"', source, "Roaming 白名单永久拦截，不许再声明")
        self.assertNotIn('_local("go-build")', source, "这是 junction，不许再声明")


# ---------------------------------------------------------------- logs

class LogProbeTest(unittest.TestCase):
    def test_directory_aggregation_threshold(self):
        with fake_env() as env:
            logs = os.path.join(env["SystemRoot"], "Logs")
            cbs = os.path.join(logs, "CBS")
            dism = os.path.join(logs, "DISM")
            mosetup = os.path.join(logs, "MoSetup")
            for i in range(21):
                make_file(os.path.join(cbs, f"cbs{i:02d}.log"), 70 * 1024)
            for i in range(3):
                make_file(os.path.join(dism, f"dism{i}.log"), 70 * 1024)
            make_file(os.path.join(dism, "tiny.log"), 1024)          # 小于 64 KB，不进清单
            for i in range(20):
                make_file(os.path.join(mosetup, f"setup{i}.log"), 70 * 1024)

            probe = system_junk.LogProbe()
            targets = list(probe.targets())
            paths = [t.path for t in targets]

            self.assertTrue(any(same_path(p, cbs) for p in paths), "21 个文件应合并成目录一条")
            self.assertEqual(1, sum(1 for p in paths if same_path(p, cbs)))
            aggregated = next(t for t in targets if same_path(t.path, cbs))
            self.assertEqual("dir", aggregated.kind)
            self.assertIn("目录内 21 个文件", aggregated.note)

            self.assertEqual(3, sum(1 for p in paths
                                    if same_path(os.path.dirname(p), dism)), "3 个文件应逐条列")
            self.assertEqual(20, sum(1 for p in paths
                                     if same_path(os.path.dirname(p), mosetup)), "20 个不聚合")
            self.assertFalse(any(same_path(p, os.path.join(dism, "tiny.log")) for p in paths))

            # 聚合目录本身必须在授权根里，否则会被 scanner 判成越界
            self.assertTrue(any(same_path(r, cbs) for r in probe.roots()))


# ---------------------------------------------------------------- scanner

class ScannerCatalogTest(unittest.TestCase):
    def test_scanner_ignores_probe_metadata(self):
        with fake_env() as env:
            target = os.path.join(env["TEMP"], "fake.log")
            make_file(target, 4096)

            class FakeProbe(Probe):
                id = "logs"                 # catalog: 系统日志与诊断 / B / recycle
                label = "探针自己写的名字"
                safety = "A"
                delete_mode = "direct"

                def targets(self):
                    return (Target(path=target, kind="file"),)

            report = scan(ProbeContext(), [FakeProbe()])
            self.assertEqual(1, len(report.items))
            item = report.items[0]
            self.assertEqual("系统日志与诊断", item.category_label)
            self.assertEqual("B", item.safety)
            self.assertEqual("recycle", item.delete_mode)

    def test_safety_valve_only_more_conservative(self):
        self.assertEqual("B", _effective_safety("", "B"))
        self.assertEqual("C", _effective_safety("C", "B"))
        self.assertEqual("B", _effective_safety("A", "B"), "更激进的值必须被 catalog 压回去")

    def test_zero_measured_items_are_dropped(self):
        with fake_env() as env:
            empty_dir = os.path.join(env["TEMP"], "empty")
            os.makedirs(empty_dir)

            class EmptyProbe(Probe):
                id = "temp"

                def targets(self):
                    return (Target(path=empty_dir, kind="dir"),)

                def collect(self, ctx):
                    yield Candidate(path=empty_dir, kind="dir")

            report = scan(ProbeContext(), [EmptyProbe()])
            self.assertEqual([], report.items)


class JunctionEscapeTest(unittest.TestCase):
    def test_scanner_blocks_real_path_outside_roots(self):
        """字面路径在根内、真实路径在根外：必须 protected + OUT_OF_ROOT。"""
        with fake_env() as env:
            allowed = os.path.join(env["TEMP"], "allowed")
            outside = os.path.join(env["TEMP"], "outside")
            os.makedirs(allowed)
            os.makedirs(outside)
            make_file(os.path.join(outside, "victim.bin"), 64)
            link = os.path.join(allowed, "link")
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link, outside],
                capture_output=True, text=True, check=False,
            )
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                class LinkProbe(Probe):
                    id = "bigfiles"

                    def targets(self):
                        return (Target(path=allowed, kind="dir"),)

                    def collect(self, ctx):
                        yield Candidate(path=os.path.join(link, "victim.bin"), kind="file")

                items, errors, _cancelled = build_items([LinkProbe()], ProbeContext())
                self.assertEqual([], errors)
                self.assertEqual(1, len(items), [i.path for i in items])
                item = items[0]
                self.assertTrue(item.protected)
                self.assertEqual("OUT_OF_ROOT", item.protect_code)
                self.assertIn("真实路径", item.protect_reason)
            finally:
                os.rmdir(link)

    def test_probe_skips_target_behind_junction_ancestor(self):
        """祖先目录是 junction 的目标不许声明（本机 %LOCALAPPDATA%\\pip 就是这样）。"""
        with fake_env() as env:
            moved = os.path.join(env["TEMP"], "moved")
            os.makedirs(moved)
            link = os.path.join(env["LOCALAPPDATA"], "pip")
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link, moved],
                capture_output=True, text=True, check=False,
            )
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                cache = os.path.join(link, "Cache")
                make_file(os.path.join(cache, "wheel.bin"), 1024)
                probe = dev_caches.DevCacheProbe()
                paths = [t.path for t in probe.targets()]
                self.assertFalse(any(same_path(p, cache) for p in paths))
                self.assertEqual([], probe.validate(), "穿越目标要删掉，不是留给 validate 报错")
            finally:
                os.rmdir(link)


class ResolvedTargetTest(unittest.TestCase):
    """债 1：指向 junction 的目标照常列入，授权根换成真实路径。

    本机 `%LOCALAPPDATA%\\pip` 就是指向 `D:\\moved\\pip` 的 junction。以前 target_ok
    把它当"链接穿越"整条筛掉，pip 缓存在清单里直接消失；现在 pip / npm-cache /
    pnpm/store 显式写 resolve=True，默认行为（链接不声明）不变。
    """

    @staticmethod
    def _make_junction(link: str, target: str):
        return subprocess.run(
            ["cmd", "/c", "mklink", "/J", link, target],
            capture_output=True, text=True, check=False,
        )

    def test_target_behind_junction_is_listed_with_real_root(self):
        with fake_env() as env:
            moved = os.path.join(env["TEMP"], "moved")
            cache = os.path.join(moved, "Cache")
            make_file(os.path.join(cache, "wheel.bin"), 4096)
            link = os.path.join(env["LOCALAPPDATA"], "pip")
            created = self._make_junction(link, moved)
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                literal = os.path.join(link, "Cache")
                real = os.path.realpath(literal)
                probe = dev_caches.DevCacheProbe()
                targets = list(probe.targets())
                listed = [t for t in targets if same_path(t.path, real)]
                self.assertEqual(1, len(listed),
                                 f"junction 后面的目标必须照常宣布，实际 targets={[t.path for t in targets]}")
                self.assertTrue(listed[0].resolve)
                self.assertIn("原位置", listed[0].note, "真实路径顶替了字面路径，说明里要交代原位置")

                roots = list(probe.roots())
                self.assertTrue(any(same_path(r, real) for r in roots),
                                f"授权根必须是真实路径，实际 {roots}")
                self.assertFalse(any(same_path(r, literal) for r in roots),
                                 "授权根不许留着指向 junction 的字面路径")
                self.assertEqual(tuple(t.path for t in targets), tuple(roots),
                                 "roots 只能从 targets 派生（一份真相），别在派生阶段再解析一次")
                self.assertEqual([], probe.validate(), "真实路径不该再报字面根内/穿越")
            finally:
                os.rmdir(link)

    def test_without_resolve_junction_target_is_still_refused(self):
        with fake_env() as env:
            moved = os.path.join(env["TEMP"], "moved")
            make_file(os.path.join(moved, "Cache", "wheel.bin"), 1024)
            link = os.path.join(env["LOCALAPPDATA"], "pip")
            created = self._make_junction(link, moved)
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                literal = os.path.join(link, "Cache")
                self.assertFalse(Probe.target_ok(literal), "没写 resolve 的目标照旧不许穿过 junction")
                self.assertTrue(Probe.target_ok(literal, resolve=True), "写了 resolve 才放行")
            finally:
                os.rmdir(link)

    def test_validate_keeps_drive_root_and_whitelist_blocked_after_resolve(self):
        """resolve 不是免死金牌：解析结果是磁盘根或白名单，照样报错、照样不许声明。

        这里不拿 C:\\ 做 junction 目标——清理阶段万一遍历跟随一次就是灾难，
        直接替换解析函数，测的是 validate()/target_ok() 的判定本身。
        """
        with fake_env() as env:
            import junkcleaner.probes.base as base_mod
            from unittest import mock

            link = os.path.join(env["LOCALAPPDATA"], "pip")
            drive = os.path.splitdrive(os.path.abspath(env["TEMP"]))[0] + "\\"
            os.makedirs(link, exist_ok=True)

            with mock.patch.object(base_mod, "resolve_target_path", return_value=drive):
                self.assertFalse(base_mod.Probe.target_ok(link, resolve=True), "解析到磁盘根必须拒绝")
                probe = make_probe("devcache", [Target(path=link, kind="dir", resolve=True)])
                self.assertIn("磁盘根", "\n".join(probe.validate()))

            blocked = os.path.join(env["TEMP"], "proj", "node_modules", "pkg")
            os.makedirs(blocked, exist_ok=True)
            with mock.patch.object(base_mod, "resolve_target_path", return_value=blocked):
                self.assertFalse(base_mod.Probe.target_ok(link, resolve=True), "解析到白名单必须拒绝")
                probe = make_probe("devcache", [Target(path=link, kind="dir", resolve=True)])
                self.assertIn("白名单", "\n".join(probe.validate()))

    def test_scanner_accepts_real_path_as_root(self):
        """不许改 scanner：根换成真实路径之后它必须自己放过这一条。"""
        with fake_env() as env:
            moved = os.path.join(env["TEMP"], "moved")
            cache = os.path.join(moved, "Cache")
            make_file(os.path.join(cache, "wheel.bin"), 4096)
            link = os.path.join(env["LOCALAPPDATA"], "pip")
            created = self._make_junction(link, moved)
            if created.returncode != 0:
                self.skipTest(f"无法创建 junction：{created.stderr.strip()}")
            try:
                literal = os.path.join(link, "Cache")
                real = os.path.realpath(literal)
                items, errors, _cancelled = build_items([dev_caches.DevCacheProbe()], ProbeContext())
                self.assertEqual([], errors)
                item = next((it for it in items if same_path(it.path, real)), None)
                self.assertIsNotNone(item, f"scanner 没收到这条：{[it.path for it in items]}")
                self.assertFalse(item.protected, f"{item.protect_code}: {item.protect_reason}")
                self.assertTrue(any(same_path(r, real) for r in item.allowed_roots),
                                f"授权根要跟着真实路径走，实际 {item.allowed_roots}")
                self.assertGreater(item.size, 0)
            finally:
                os.rmdir(link)


class CancelTest(unittest.TestCase):
    def test_cancel_flag(self):
        flag = ScanCancel()
        self.assertFalse(flag.cancelled())
        flag.cancel()
        self.assertTrue(flag.cancelled())

    def test_scan_returns_within_200ms_after_cancel(self):
        flag = ScanCancel()
        holder = {}

        def run():
            holder["report"] = scan(ProbeContext(), [SlowProbe()], None, flag)

        thread = threading.Thread(target=run)
        thread.start()
        time.sleep(0.2)
        flag.cancel()
        stopped_at = time.monotonic()
        thread.join(2.0)
        elapsed = time.monotonic() - stopped_at

        self.assertFalse(thread.is_alive(), "取消后 scan 必须尽快返回")
        self.assertLess(elapsed, 0.2, f"取消后耗时 {elapsed:.3f}s")
        self.assertIsInstance(holder.get("report"), ScanReport)
        self.assertTrue(any("取消" in note for note in holder["report"].notes))

    def test_pre_cancelled_scan_returns_empty_with_note(self):
        flag = ScanCancel()
        flag.cancel()
        report = scan(ProbeContext(), [SlowProbe()], None, flag)
        self.assertEqual([], report.items)
        self.assertTrue(any("取消" in note for note in report.notes))

    def test_measure_into_raises_when_measure_reports_cancelled(self):
        from types import SimpleNamespace
        from unittest import mock

        import junkcleaner.core.scanner as scanner_mod
        from junkcleaner.core.models import JunkItem

        with fake_env() as env:
            target = os.path.join(env["TEMP"], "dir")
            make_file(os.path.join(target, "a.bin"), 16)
            item = JunkItem(id="t:1", path=target, category="temp", category_label="临时文件")
            fake = SimpleNamespace(size=0, files=0, truncated=False, cancelled=True)
            with mock.patch.object(scanner_mod, "measure_path", return_value=fake):
                with self.assertRaises(scanner_mod._Cancelled):
                    scanner_mod._measure_into(item, 1.0, ScanCancel())

    def test_scan_session_cancelled_state(self):
        session = ScanSession(ctx=ProbeContext(), probes=[SlowProbe()])
        scan_id = session.start()
        self.assertTrue(scan_id)
        time.sleep(0.2)
        session.cancel()

        status = wait_state(session)
        self.assertEqual("cancelled", status["state"])
        self.assertEqual(1, status["total"])
        self.assertIsNotNone(status["result"])
        self.assertTrue(any("取消" in note for note in status["result"].notes))

    def test_scan_session_done_state_shape(self):
        session = ScanSession(ctx=ProbeContext(), probes=[])
        session.start()
        status = wait_state(session)
        self.assertEqual("done", status["state"])
        self.assertEqual(
            {"state", "done", "total", "label", "started_at", "finished_at", "error", "result"},
            set(status),
        )
        self.assertIsInstance(status["result"], ScanReport)
        self.assertEqual("", status["error"])

    def test_wait_blocks_until_done_and_returns_status(self):
        session = ScanSession(ctx=ProbeContext(), probes=[])
        session.start()
        status = session.wait(2.0)
        self.assertEqual("done", status["state"])
        self.assertIsInstance(status["result"], ScanReport)
        self.assertGreaterEqual(status["finished_at"], status["started_at"])

    def test_wait_timeout_returns_running_status_without_raising(self):
        session = ScanSession(ctx=ProbeContext(), probes=[SlowProbe()])
        session.start()
        try:
            status = session.wait(0.05)
            self.assertEqual("running", status["state"])
            self.assertIsNone(status["result"])
        finally:
            session.cancel()
            status = session.wait(2.0)
        self.assertEqual("cancelled", status["state"])
        self.assertIsInstance(status["result"], ScanReport)
        self.assertTrue(any("取消" in note for note in status["result"].notes))


class LegacyScanTest(unittest.TestCase):
    def test_signature_keeps_old_parameters(self):
        params = list(inspect.signature(scan).parameters)
        self.assertEqual(["ctx", "probes", "progress", "cancel"], params)

    def test_old_three_argument_call_still_works(self):
        report = scan(ProbeContext(), [], None)
        self.assertIsInstance(report, ScanReport)
        self.assertEqual([], report.items)

    def test_old_call_with_none_probes(self):
        report = scan(ProbeContext(), None, None)
        self.assertIsInstance(report, ScanReport)
        self.assertGreaterEqual(report.finished_at, report.started_at)


class MockRulesSnapshotTest(unittest.TestCase):
    """债 2：离线预览的规则快照由 whitelist 生成，手抄一次就被这条测试抓住。"""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    MOCK = os.path.join(ROOT, "junkcleaner", "dev", "mock.json")
    HINT = "跑 python tools\\gen_mock_rules.py 重新生成，别手改 dev/mock.json"

    def test_offline_rules_match_whitelist(self):
        from junkcleaner.core import whitelist

        with open(self.MOCK, encoding="utf-8") as fh:
            raw = json.load(fh)
        snap = (raw.get("offline") or {}).get("rules") or []
        self.assertTrue(snap, f"dev/mock.json 里没有 offline.rules；{self.HINT}")

        got = [(r.get("kind"), r.get("path"), r.get("reason")) for r in snap]
        want = [(kind, path, reason) for kind, path, reason in whitelist.describe_rules()]

        self.assertEqual(len(want), len(got),
                         f"条数不一致（快照 {len(got)} / whitelist {len(want)}）；{self.HINT}")
        for index, (mine, live) in enumerate(zip(got, want)):
            if mine != live:
                self.fail(f"offline.rules 第 {index} 条与 whitelist 不一致："
                          f"mock={mine!r} whitelist={live!r}；{self.HINT}")
        self.assertEqual(want, got, self.HINT)
        self.assertEqual({"kind", "path", "reason"}, set(snap[0]),
                         "快照形状必须和 ui/api.py 的 get_rules() 一致")

    def test_generator_check_mode_agrees_with_mock(self):
        """脚本自己能跑、且 --check 判定为一致；否则光有测试没有修复手段。"""
        script = os.path.join(self.ROOT, "tools", "gen_mock_rules.py")
        self.assertTrue(os.path.isfile(script), f"缺少生成脚本：{script}")
        result = subprocess.run([sys.executable, script, "--check"],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", check=False)
        self.assertEqual(0, result.returncode,
                         f"gen_mock_rules --check 判定需要重生成：{(result.stderr or result.stdout).strip()}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
