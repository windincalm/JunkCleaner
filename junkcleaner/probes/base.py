"""探针基类与上下文。

契约 v2 §2：探针只声明 targets()，roots() / collect() / validate() 都从基类派生。
v1 每个探针各写一份 roots()，再在 collect() 里把同一批路径重算一遍——这是 T3 的根因，v2 不允许。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from ..core import catalog, whitelist
from ..core.util import (
    exists, is_dir, is_drive_root, is_reparse_point, is_under, norm_path, real_norm_path,
)


def resolve_target_path(path: str) -> str:
    """字面路径的真实路径（跟随 junction / 符号链接），保留磁盘上的大小写。

    与 real_norm_path 只差一步：这里不做 normcase。返回值既当展示路径又当授权根，
    小写化会把用户认得的 `D:\\moved\\pip` 改成 `d:\\moved\\pip`。需要比较的地方
    （is_under / whitelist / scanner）各自还会 norm_path，不依赖这里的写法。
    """
    if not path:
        return path
    try:
        real = os.path.realpath(str(path))
    except (OSError, ValueError):
        return path
    return real or path


@dataclass(frozen=True)
class Target:
    """一个可删除目标。字段由契约冻结，不许加临时键。"""

    path: str
    kind: str = "dir"          # dir / file / special
    delete_mode: str = ""      # 空 = 用 catalog 默认
    note: str = ""
    safety: str = ""           # 空 = 用 catalog；非空只允许更保守（A→B→C 单向）
    # resolve=True：允许这个目标解析到真实路径，并把**真实路径**当作授权根
    # （本机 %LOCALAPPDATA%\\pip 是指向 D:\\moved\\pip 的 junction）。
    # 解析在构造时一次做完（见 __post_init__）：一个 Target 只有一份 path，
    # roots() 就不可能和真实路径漂成两个值，scanner 拿到的根一定是真实路径。
    # 默认 False：不显式声明就照旧不认链接/穿越。
    resolve: bool = False

    def __post_init__(self) -> None:
        if self.resolve and self.path:
            object.__setattr__(self, "path", resolve_target_path(self.path))


@dataclass
class ProbeContext:
    budget_seconds: float = 6.0
    include_large: bool = False
    big_file_min: int = 200 * 1024 * 1024
    big_file_count: int = 30
    old_installer_days: int = 30
    keep_recent_seconds: int = 900
    max_children: int = 40
    # 子项体积下限：目前只有 temp 用。默认取 catalog，别在两处各写一个 5 MiB。
    child_min_bytes: int = catalog.child_min_bytes("temp")
    notes: List[str] = field(default_factory=list)

    def note(self, text: str) -> None:
        if text and text not in self.notes:
            self.notes.append(text)


@dataclass
class Candidate:
    path: str
    kind: str = "dir"
    note: str = ""
    safety: str = ""
    delete_mode: str = ""
    size_hint: int = 0
    parent: str = ""           # 父目录条目的 path，前端用来折叠；不参与删除判断


class Probe:
    """探针基类。

    label / safety / delete_mode 只当文档：scanner 一律从 catalog 取，
    validate() 断言这三个值和 catalog 一致（契约 §2 规则 3）。
    """

    id: str = ""
    label: str = ""
    safety: str = ""
    delete_mode: str = ""
    description: str = ""

    def __init_subclass__(cls, **kwargs) -> None:
        super().__init_subclass__(**kwargs)
        # 契约 §2 规则 1：探针出现 def roots 即违规，在类创建时就拦下来
        if "roots" in cls.__dict__:
            raise TypeError(
                f"{cls.__name__} 不许重写 roots()：目标只在 targets() 里声明（契约 v2 §2）"
            )

    # ---------------------------------------------------------------- 声明

    def targets(self) -> Sequence[Target]:
        """唯一声明点。动态目标（浏览器 profile、日志聚合目录）也在这里算。"""
        return ()

    def _cached_targets(self) -> Tuple[Target, ...]:
        """一次扫描里 roots()/collect()/validate() 读同一份，避免重复枚举路径（T3 根因）。"""
        cached = self.__dict__.get("_targets_cache")
        if cached is None:
            cached = tuple(t for t in self.targets() if t is not None and t.path)
            self.__dict__["_targets_cache"] = cached
        return cached

    def roots(self) -> Sequence[str]:
        """授权根 = 每个目标的 path。

        resolve=True 的目标在 Target 构造时 path 就已经换成真实路径，所以这里取到的
        天然是真实路径——不需要（也不能）在派生阶段再算一次，否则同一个目标会有
        "字面路径"和"授权根"两份真相。
        """
        return tuple(t.path for t in self._cached_targets() if t.path)

    # ---------------------------------------------------------------- 产出

    def collect(self, ctx: ProbeContext) -> Iterable[Candidate]:
        """默认实现：遍历 targets，跳过不存在 / 链接 / 空目标，产出 Candidate。"""
        targets = self._cached_targets()
        parents = self._parent_map(targets)
        for target in targets:
            candidate = self._candidate_for(target, parents)
            if candidate is not None:
                yield candidate

    def _candidate_for(self, target: Target, parents: Dict[str, str]) -> Optional[Candidate]:
        path = target.path
        if not path or not exists(path) or is_reparse_point(path):
            return None
        if is_dir(path):
            if not self._has_any_entry(path):
                return None                     # 空目录 = 0 字节条目，不许产出
            kind, size = "dir", 0
        else:
            try:
                size = os.stat(path).st_size
            except OSError:
                return None
            if size <= 0:
                return None                     # 0 字节条目任何探针都不许产出
            kind = "file"
        if target.kind == "special":
            kind = "special"
        if target.safety:
            base = catalog.safety(self.id)
            if target.safety not in catalog.SAFETY_ORDER or not catalog.compare_safety(
                target.safety, base
            ):
                raise ValueError(
                    f"{self.id}: {path} 的 Target.safety={target.safety!r} 比 catalog {base} 更激进"
                )
        return Candidate(
            path=path,
            kind=kind,
            note=target.note,
            safety=target.safety,
            delete_mode=target.delete_mode,
            size_hint=size,
            parent=self._parent_of(path, parents),
        )

    @staticmethod
    def _parent_map(targets: Sequence[Target]) -> Dict[str, str]:
        return {norm_path(t.path): t.path for t in targets if t.path}

    @staticmethod
    def _parent_of(path: str, parents: Dict[str, str]) -> str:
        """同一张表里最近的祖先目录才是父条目；找不到就是顶层项。"""
        current = os.path.dirname(norm_path(path))
        while current:
            if current in parents:
                return parents[current]
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        return ""

    @staticmethod
    def _has_any_entry(path: str) -> bool:
        """空目录不值得列。读不到就当没有——反正也清不了。"""
        try:
            with os.scandir(path) as it:
                return next(iter(it), None) is not None
        except OSError:
            return False

    @staticmethod
    def target_ok(path: str, want_dir: bool = True, resolve: bool = False) -> bool:
        """目标能不能声明：存在、本身不是链接、真实路径仍在自己的字面路径内。

        祖先目录是 junction 时（本机 %LOCALAPPDATA%\\pip 就指向 D:\\moved\\pip），
        字面看着在用户目录，真实文件在别的盘。默认不许声明：删下去就是穿越授权根。

        这类目标如果**本来就在预期位置**（pip / npm / pnpm 的缓存确实爱放别处），
        探针可以显式写 resolve=True：目标本身（以及它的祖先）允许被解析，
        授权根就是解析后的真实路径。放行不等于不设防——解析后落在磁盘根或
        白名单里的一律继续拒绝，validate() 也会再报一次。
        """
        if not path or not exists(path):
            return False
        if want_dir and not os.path.isdir(path):
            return False
        if resolve:
            real = resolve_target_path(path)
            if not real or is_drive_root(real):
                return False
            return not whitelist.protected_reason(real)
        if is_reparse_point(path):
            return False
        return is_under(real_norm_path(path), [path])

    # ---------------------------------------------------------------- 自检

    def validate(self) -> List[str]:
        """加载期自检，返回问题列表。目标不存在不算错（§2 规则 3）。"""
        issues: List[str] = []
        probe_id = str(self.id or "")
        if probe_id not in catalog.CATALOG:
            issues.append(f"{type(self).__name__}: id={probe_id!r} 不在 CATALOG 里（契约 §1）")
        else:
            expected = {
                "label": catalog.label(probe_id),
                "safety": catalog.safety(probe_id),
                "delete_mode": catalog.default_mode(probe_id),
            }
            for name, want in expected.items():
                got = str(getattr(self, name, "") or "")
                if got and got != want:
                    issues.append(
                        f"{probe_id}: 类属性 {name}={got!r} 与 catalog {want!r} 不一致（§2 规则 3）"
                    )

        base_safety = catalog.safety(probe_id)
        for target in self._cached_targets():
            path = target.path
            if not exists(path):
                continue                        # 目标不存在不是配置错误
            reparse = is_reparse_point(path)
            if reparse:
                issues.append(f"{probe_id}: {path} 是 reparse point（junction/符号链接），不递归处理")
            real = real_norm_path(path)
            if target.resolve:
                # 根就是真实路径（构造时已解析），不查"在字面根内"——那正是要放行的情况。
                # 但磁盘根和白名单不跟着放行：resolve 不是免死金牌。
                if is_drive_root(real):
                    issues.append(
                        f"{probe_id}: {path} 的真实路径 {real} 是磁盘根，不许整体声明"
                    )
                reason = whitelist.protected_reason(real)
                if reason:
                    issues.append(
                        f"{probe_id}: {path} 的真实路径 {real} 必然命中白名单（{reason}）"
                    )
            else:
                # 字面路径在目标自身里不算数：junction 可能把真实路径带到别处
                if not is_under(real, [path]):
                    issues.append(
                        f"{probe_id}: {path} 的真实路径 {real} 不在字面根内（疑似链接穿越）"
                    )
                if reparse:
                    continue
                reason = whitelist.protected_reason(path)
                if reason:
                    issues.append(
                        f"{probe_id}: {path} 必然命中白名单（{reason}），这种目标要删掉，不是让它显示成灰条"
                    )
            if target.safety:
                if target.safety not in catalog.SAFETY_ORDER:
                    issues.append(f"{probe_id}: {path} 的 Target.safety={target.safety!r} 不是 A/B/C")
                elif not catalog.compare_safety(target.safety, base_safety):
                    issues.append(
                        f"{probe_id}: {path} 的 Target.safety={target.safety} "
                        f"比 catalog {base_safety} 更激进，只许更保守"
                    )
            if target.delete_mode and target.delete_mode not in catalog.MODE_LABEL:
                issues.append(
                    f"{probe_id}: {path} 的 Target.delete_mode={target.delete_mode!r} 不在已知取值里"
                )
        return issues

    # ---------------------------------------------------------------- 工具

    @staticmethod
    def children(path: str, limit: int = 400) -> List[os.DirEntry]:
        from ..core.util import list_children

        return list_children(path, limit)

    def dedupe(self, paths: Iterable[str]) -> List[str]:
        from ..core.util import long_path as _long_path

        seen = set()
        out: List[str] = []
        for p in paths:
            if not p:
                continue
            try:
                full = _long_path(os.path.abspath(p))
            except (OSError, ValueError):
                full = p
            key = os.path.normcase(os.path.realpath(full))
            if key in seen:
                continue
            seen.add(key)
            out.append(full)
        return out
