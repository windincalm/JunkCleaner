"""系统级垃圾探针：崩溃转储、日志、更新残留、旧系统、回收站、休眠文件。

v2：能声明成 Target 的全部在 targets() 里声明；roots() 由基类派生。
"""

from __future__ import annotations

import glob
import os
from typing import Iterable, List, Sequence

from ..core.recycle import query_recycle_bin
from ..core.util import human_size
from .base import Candidate, Probe, ProbeContext, Target

LOG_MIN_FILE_BYTES = 64 * 1024      # 几十字节的占位日志没有清理价值，跳过
LOG_GROUP_THRESHOLD = 20            # 超过这个数逐文件列会把清单冲爆（CBS 常态 100+），合并成目录一条


def _windir() -> str:
    return os.environ.get("SystemRoot", r"C:\Windows")


def _local(*parts: str) -> str:
    base = os.environ.get("LOCALAPPDATA", "")
    return os.path.join(base, *parts) if base else ""


def _pd(*parts: str) -> str:
    return os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), *parts)


class DumpProbe(Probe):
    id = "dumps"
    label = "崩溃转储"
    safety = "A"
    delete_mode = "recycle"
    description = "蓝屏内存转储、应用崩溃 minidump 与错误报告。"

    def targets(self) -> Sequence[Target]:
        out: List[Target] = []
        seen = set()

        def add(path: str, kind: str, note: str) -> None:
            key = os.path.normcase(os.path.abspath(path))
            if key in seen or not self.target_ok(path, want_dir=(kind == "dir")):
                return
            seen.add(key)
            out.append(Target(path=path, kind=kind, note=note))

        # 只授权到具体转储文件，不能把整个 C:\Windows 当成授权根
        for name in ("MEMORY.DMP", "memory.dmp"):
            add(os.path.join(_windir(), name), "file", "完整内存转储")

        for pattern, note in (
            (os.path.join(_windir(), "Minidump", "*.dmp"), "蓝屏 minidump"),
            (os.path.join(_windir(), "LiveKernelReports", "**", "*.dmp"), "内核实时转储"),
        ):
            for path in glob.glob(pattern, recursive=True):
                add(path, "file", note)

        for entry in self.children(_local("CrashDumps"), 200):
            try:
                if entry.is_file(follow_symlinks=False):
                    add(entry.path, "file", "应用崩溃转储")
            except OSError:
                continue

        for sub in ("ReportArchive", "ReportQueue", "Temp"):
            path = os.path.join(_pd("Microsoft", "Windows", "WER"), sub)
            if self.target_ok(path):
                add(path, "dir", "Windows 错误报告缓存")

        return tuple(out)


class LogProbe(Probe):
    id = "logs"
    label = "系统日志与诊断"
    safety = "B"
    delete_mode = "recycle"
    description = "CBS/DISM/Setup 日志与 Windows Update 跟踪文件。"

    def _patterns(self) -> List[tuple]:
        w = _windir()
        return [
            (os.path.join(w, "Logs", "CBS", "*.log"), "组件安装日志"),
            (os.path.join(w, "Logs", "DISM", "*.log"), "DISM 日志"),
            (os.path.join(w, "Logs", "WindowsUpdate", "*.etl"), "Windows Update 跟踪"),
            (os.path.join(w, "Logs", "MoSetup", "*.log"), "系统升级日志"),
            (os.path.join(w, "Panther", "*.log"), "安装阶段日志"),
            (os.path.join(w, "INF", "setupapi.dev.log"), "驱动安装日志"),
            (os.path.join(w, "winupdate_error.log"), "更新错误日志"),
        ]

    def targets(self) -> Sequence[Target]:
        out: List[Target] = []
        for pattern, note in self._patterns():
            files: List[tuple] = []
            for path in glob.glob(pattern):
                if not self.target_ok(path, want_dir=False):
                    continue
                try:
                    size = os.stat(path).st_size
                except OSError:
                    continue
                if size < LOG_MIN_FILE_BYTES:
                    continue
                files.append((path, size))
            if not files:
                continue
            if len(files) > LOG_GROUP_THRESHOLD:
                directory = os.path.dirname(pattern)
                if not self.target_ok(directory):
                    continue
                total = sum(size for _path, size in files)
                out.append(Target(
                    path=directory,
                    kind="dir",
                    note=f"目录内 {len(files)} 个文件，合计 {human_size(total)}（{note}）",
                ))
            else:
                out.extend(Target(path=path, kind="file", note=note) for path, _size in files)
        return tuple(out)


class WindowsUpdateProbe(Probe):
    id = "winupdate"
    label = "Windows 更新残留"
    safety = "C"
    delete_mode = "recycle"
    description = "已安装更新的下载包。需要管理员权限。"

    def targets(self) -> Sequence[Target]:
        out: List[Target] = []
        download = os.path.join(_windir(), "SoftwareDistribution", "Download")
        if self.target_ok(download):
            out.append(Target(
                path=download,
                kind="dir",
                note="更新下载缓存。建议先停止 wuauserv 与 bits 服务",
            ))
        delivery = _pd("Microsoft", "Network", "Downloader")
        if self.target_ok(delivery):
            out.append(Target(path=delivery, kind="dir", note="传递优化缓存"))
        return tuple(out)


class OldWindowsProbe(Probe):
    id = "windows_old"
    label = "旧系统备份"
    safety = "C"
    delete_mode = "recycle"
    description = "升级后留下的 Windows.old，删除后无法回退版本。"

    def targets(self) -> Sequence[Target]:
        path = os.environ.get("SystemDrive", "C:") + "\\Windows.old"
        if not self.target_ok(path):
            return ()
        return (Target(path=path, kind="dir", note="旧系统备份，删除后无法一键回退"),)


class RecycleBinProbe(Probe):
    id = "recyclebin"
    label = "回收站"
    safety = "C"
    delete_mode = "manual"
    description = "回收站占用。本工具不代劳清空。"

    def targets(self) -> Sequence[Target]:
        # 回收站没有可授权的真实路径，只报告占用，不产出 Target
        return ()

    def collect(self, ctx: ProbeContext) -> Iterable[Candidate]:
        size, count = query_recycle_bin("")
        if size <= 0 and count <= 0:
            return ()
        return (Candidate(
            path="[回收站]", kind="special",
            size_hint=size,
            note=(f"回收站当前占用 {human_size(size)}，共 {count} 项。"
                  "本工具不直接清空回收站，请在资源管理器中右键回收站 → 清空。"),
        ),)


class HibernationProbe(Probe):
    id = "hiberfil"
    label = "系统保留文件"
    safety = "C"
    delete_mode = "manual"
    description = "休眠文件、页面文件、交换文件，只报告不删。"

    def targets(self) -> Sequence[Target]:
        out: List[Target] = []
        drive = os.environ.get("SystemDrive", "C:")
        for name, note in (
            ("hiberfil.sys", "休眠文件。关闭休眠（powercfg /h off）会自动释放"),
            ("pagefile.sys", "虚拟内存页面文件，请在系统属性里调整"),
            ("swapfile.sys", "UWP 交换文件，随页面文件设置变化"),
        ):
            path = os.path.join(drive + "\\", name)
            if not self.target_ok(path, want_dir=False):
                continue
            try:
                size = os.stat(path).st_size
            except OSError:
                continue
            if size <= 0:
                continue
            out.append(Target(
                path=path, kind="special", delete_mode="manual",
                note=f"{note}（当前约 {human_size(size)}）",
            ))
        return tuple(out)
