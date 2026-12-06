"""临时文件探针：%TEMP%、LocalAppData\\Temp、Windows\\Temp。

v2：根目录来自 targets()；子项受 ctx.child_min_bytes 约束（默认 5 MiB），
最多列 ctx.max_children 个（默认 40），并且必须带上父目录 path。
"""

from __future__ import annotations

import os
import time
from typing import Iterable, List, Sequence

from ..core.util import human_size, is_reparse_point, measure_path
from .base import Candidate, Probe, ProbeContext, Target

CHILD_SCAN_LIMIT = 800          # 单个 temp 目录最多看 800 个顶层项，防巨型目录拖死扫描
CHILD_MEASURE_SECONDS = 0.15    # 每个子项的体积摸底预算；量不完的按"可能很大"处理


class TempFilesProbe(Probe):
    id = "temp"
    label = "临时文件"
    safety = "A"
    delete_mode = "recycle"
    description = "系统与用户临时目录。程序运行中可能正在使用，占用中的会被跳过。"

    def _roots(self) -> List[str]:
        user = os.environ.get("USERPROFILE", "")
        local = os.environ.get("LOCALAPPDATA", "")
        windir = os.environ.get("SystemRoot", r"C:\Windows")
        paths = [
            os.environ.get("TEMP", ""),
            os.environ.get("TMP", ""),
            os.path.join(local, "Temp") if local else "",
            os.path.join(user, "AppData", "Local", "Temp") if user else "",
            os.path.join(windir, "Temp"),
        ]
        # target_ok 顺带排掉 junction/符号链接，以及祖先目录是链接、真实路径跑出字面根的目录
        return [p for p in self.dedupe([p for p in paths if p]) if self.target_ok(p)]

    def targets(self) -> Sequence[Target]:
        return tuple(
            Target(path=root, kind="dir", delete_mode="truncate") for root in self._roots()
        )

    def collect(self, ctx: ProbeContext) -> Iterable[Candidate]:
        threshold = max(0, int(ctx.child_min_bytes))
        limit = max(1, int(ctx.max_children))
        minutes = max(1, ctx.keep_recent_seconds // 60)
        # 子项摸底是额外开销，按整轮扫描的时间上限切一刀，别让 temp 独占预算
        deadline = time.monotonic() + max(0.5, min(2.0, float(ctx.budget_seconds) / 3))

        for root in self.roots():
            listed: List[Candidate] = []
            checked = 0
            for entry in self.children(root, CHILD_SCAN_LIMIT):
                if time.monotonic() > deadline:
                    ctx.note(
                        f"{root} 子项太多，只检查了前 {checked} 个；"
                        f"其余请勾选该目录的「清空目录内容」。"
                    )
                    break
                checked += 1
                candidate = self._child_candidate(entry, root, threshold)
                if candidate is not None:
                    listed.append(candidate)

            if checked >= CHILD_SCAN_LIMIT:
                ctx.note(
                    f"{root} 顶层项达到 {CHILD_SCAN_LIMIT} 个上限，只检查了前 {checked} 个；"
                    f"其余请勾选该目录的「清空目录内容」。"
                )

            # 父项本身是 targets 里的 truncate 条目；子项照样列（用户可能只挑单个），
            # parent 指回父项 path，汇总层（api/_summary_dict）据此去重，别把同一批字节加两遍
            if listed or checked:
                yield Candidate(
                    path=root,
                    kind="dir",
                    delete_mode="truncate",
                    note=f"清空该目录内容，保留目录本身；最近 {minutes} 分钟内修改过的、"
                         f"以及被占用的会自动跳过",
                )
            listed.sort(key=lambda c: c.size_hint, reverse=True)
            if len(listed) > limit:
                ctx.note(
                    f"{root} 有 {len(listed)} 个 ≥ {human_size(threshold)} 的子项，只列前 {limit} 个；"
                    f"整体处理请勾选该目录的「清空目录内容」。"
                )
            yield from listed[:limit]

    @staticmethod
    def _child_candidate(entry: os.DirEntry, root: str, threshold: int) -> Candidate | None:
        try:
            if entry.is_symlink() or is_reparse_point(entry.path):
                return None
            is_directory = entry.is_dir(follow_symlinks=False)
            if is_directory:
                res = measure_path(
                    entry.path, budget_seconds=CHILD_MEASURE_SECONDS, max_entries=20_000
                )
                size = res.size
                if size <= 0:
                    return None
                # 没量完的不敢判小，宁可列出来交给 scanner 精确测量
                if size < threshold and not res.truncated:
                    return None
            else:
                size = entry.stat(follow_symlinks=False).st_size
                if size <= 0 or size < threshold:
                    return None
        except OSError:
            return None
        return Candidate(
            path=entry.path,
            kind="dir" if is_directory else "file",
            size_hint=size,
            parent=root,
            note="临时目录顶层项",
        )
