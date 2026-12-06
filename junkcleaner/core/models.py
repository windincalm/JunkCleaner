"""数据模型：条目、扫描报告、执行结果。"""

from __future__ import annotations

import getpass
import os
import platform
import socket
import time
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Dict, List, Optional

from .. import paths
from .catalog import MODE_LABEL, SAFETY_LABEL, SAFETY_ORDER  # noqa: F401  (对外仍是 models.MODE_LABEL)


@dataclass
class JunkItem:
    id: str
    path: str
    category: str
    category_label: str
    safety: str = "A"
    kind: str = "dir"
    size: int = 0
    files: int = 0
    mtime: float = 0.0
    delete_mode: str = "recycle"
    allowed_roots: List[str] = field(default_factory=list)
    protected: bool = False
    protect_reason: str = ""
    protect_code: str = ""
    parent: str = ""
    locked: bool = False
    note: str = ""
    truncated: bool = False

    @property
    def safety_rank(self) -> int:
        return SAFETY_ORDER.get(self.safety, 9)

    @property
    def selectable(self) -> bool:
        # 能否勾选只看策略：受保护 / 只能手动处理的不可选（契约 §1 / §4）
        return not self.protected and self.delete_mode != "manual"

    @property
    def display_name(self) -> str:
        return os.path.basename(self.path.rstrip("\\")) or self.path

    def to_dict(self) -> Dict[str, Any]:
        from .util import human_size

        d = asdict(self)
        d["selectable"] = self.selectable
        d["size_human"] = human_size(self.size)
        d["mode_label"] = MODE_LABEL.get(self.delete_mode, self.delete_mode)
        d["safety_label"] = SAFETY_LABEL.get(self.safety, self.safety)
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "JunkItem":
        # fields() 只给真正的数据字段（ClassVar / InitVar 不算），旧 json 多出来的键在这里丢掉
        allowed = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in allowed})


@dataclass
class ProbeError:
    probe: str
    label: str
    error: str


@dataclass
class ScanReport:
    version: str = paths.VERSION
    started_at: float = 0.0
    finished_at: float = 0.0
    host: str = ""
    user: str = ""
    platform: str = ""
    python: str = ""
    items: List[JunkItem] = field(default_factory=list)
    errors: List[ProbeError] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    options: Dict[str, Any] = field(default_factory=dict)

    @property
    def top_items(self) -> List["JunkItem"]:
        """去掉被同批父项覆盖的子项，避免体积重复相加。"""
        return top_level_items(self.items)

    @property
    def total_size(self) -> int:
        # 场景：temp 探针同时给出目录和它的子项，两个都算会让"能清多少"翻倍。
        # 数数（len(items)）仍然是行数，只有体积去重。
        return sum(i.size for i in self.top_items)

    @property
    def selectable_items(self) -> List[JunkItem]:
        return [i for i in self.items if i.selectable]

    def find(self, item_id: str) -> Optional[JunkItem]:
        for item in self.items:
            if item.id == item_id:
                return item
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_sec": round(self.finished_at - self.started_at, 3),
            "host": self.host,
            "user": self.user,
            "platform": self.platform,
            "python": self.python,
            "options": self.options,
            "notes": self.notes,
            "errors": [asdict(e) for e in self.errors],
            "summary": {
                "items": len(self.items),
                "selectable_items": len(self.selectable_items),
                "total_size": self.total_size,
            },
            "items": [i.to_dict() for i in self.items],
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "ScanReport":
        rep = cls(
            version=d.get("version", paths.VERSION),
            started_at=d.get("started_at", 0.0),
            finished_at=d.get("finished_at", 0.0),
            host=d.get("host", ""),
            user=d.get("user", ""),
            platform=d.get("platform", ""),
            python=d.get("python", ""),
            notes=list(d.get("notes") or []),
            options=dict(d.get("options") or {}),
        )
        rep.items = [JunkItem.from_dict(x) for x in d.get("items", [])]
        rep.errors = [
            ProbeError(e.get("probe", ""), e.get("label", ""), e.get("error", ""))
            for e in d.get("errors", [])
        ]
        return rep


def top_level_items(items: List["JunkItem"]) -> List["JunkItem"]:
    """只保留"不被同批父项覆盖"的条目，体积类统计一律走这里。

    父项在场且它本身会被整体处理（truncate/recycle/direct 且未被保护）时，
    删父项就把子项一并带走了，再算一遍子项的体积是重复计数。
    计数（多少项）不走这个函数——那是行数，用户展开分类能数出来。
    """
    by_path = {i.path: i for i in items}
    out: List[JunkItem] = []
    for item in items:
        parent = by_path.get(item.parent) if getattr(item, "parent", "") else None
        if (
            parent is not None
            and not parent.protected
            and parent.delete_mode in ("truncate", "recycle", "direct")
        ):
            continue
        out.append(item)
    return out


@dataclass
class ActionResult:
    item_id: str
    path: str
    category: str
    safety: str
    mode: str
    size: int
    status: str
    error: str = ""
    code: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def host_info() -> Dict[str, str]:
    try:
        user = getpass.getuser()
    except Exception:
        user = os.environ.get("USERNAME", "")
    try:
        host = socket.gethostname()
    except Exception:
        host = ""
    return {
        "host": host,
        "user": user,
        "platform": platform.platform(),
        "python": platform.python_version(),
    }


def now() -> float:
    return time.time()
