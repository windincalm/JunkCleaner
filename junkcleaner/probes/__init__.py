"""探针注册表。新增一类垃圾 = 新增一个 Probe 子类并在这里登记。"""

from __future__ import annotations

from typing import Dict, List, Type

from .base import Candidate, Probe, ProbeContext, Target
from .browsers import BrowserCacheProbe
from .dev_caches import DevCacheProbe
from .system_junk import (
    DumpProbe, HibernationProbe, LogProbe, OldWindowsProbe, RecycleBinProbe, WindowsUpdateProbe,
)
from .temp_files import TempFilesProbe
from .user_files import BigFileProbe, OldInstallerProbe, ShaderCacheProbe

PROBE_CLASSES: List[Type[Probe]] = [
    TempFilesProbe,
    BrowserCacheProbe,
    ShaderCacheProbe,
    DumpProbe,
    LogProbe,
    DevCacheProbe,
    WindowsUpdateProbe,
    OldWindowsProbe,
    OldInstallerProbe,
    BigFileProbe,
    HibernationProbe,
    RecycleBinProbe,
]


def load_probes(validate: bool = False) -> List[Probe]:
    """实例化全部探针。validate=True 时跑一遍 validate() 并把问题打出来（契约 §2 规则 3）。"""
    probes: List[Probe] = []
    for cls in PROBE_CLASSES:
        try:
            probes.append(cls())
        except Exception as exc:
            if validate:
                print(f"[probes] {cls.__name__} 实例化失败：{type(exc).__name__}: {exc}")
            continue
    if validate:
        for probe in probes:
            for issue in probe.validate():
                print(f"[probes] {issue}")
    return probes


def probe_map() -> Dict[str, Probe]:
    return {p.id: p for p in load_probes()}


__all__ = [
    "Candidate", "Probe", "ProbeContext", "Target", "PROBE_CLASSES", "load_probes", "probe_map",
]
