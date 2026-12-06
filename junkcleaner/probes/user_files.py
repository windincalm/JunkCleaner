"""用户目录探针：旧安装包、大文件、着色器缓存。

v2：每条路径只声明一次。旧安装包/大文件把「扫描范围」写成 Target，
候选文件在 collect() 里按 ctx 过滤（文件本身不预先声明，避免又算一遍路径）。
"""

from __future__ import annotations

import os
import time
from typing import Iterable, List, Sequence

from ..core import whitelist
from ..core.util import human_size, is_reparse_point
from .base import Candidate, Probe, ProbeContext, Target

INSTALLER_EXTS = {".exe", ".msi", ".zip", ".7z", ".rar", ".iso", ".msix", ".appx", ".cab", ".dmg"}
LARGE_SKIP_DIRS = {
    "appdata", "windows", "program files", "program files (x86)", "programdata",
    "$recycle.bin", "system volume information", "node_modules", ".git",
}


class OldInstallerProbe(Probe):
    id = "installers"
    label = "旧安装包"
    safety = "B"
    delete_mode = "recycle"
    description = "下载目录里放了一阵子没动过的安装包。"

    def targets(self) -> Sequence[Target]:
        home = os.environ.get("USERPROFILE", "")
        downloads = os.path.join(home, "Downloads") if home else ""
        # Desktop 是白名单里的用户资料目录，声明了也只会是灰条，v2 不再声明
        if not downloads or not self.target_ok(downloads):
            return ()
        return (Target(path=downloads, kind="dir", note="下载目录"),)

    def collect(self, ctx: ProbeContext) -> Iterable[Candidate]:
        cutoff = time.time() - ctx.old_installer_days * 86400
        count = 0
        for base in self.roots():
            for entry in self.children(base, 1500):
                if count >= 120:
                    ctx.note("旧安装包超过 120 个，仅列出前 120 个。")
                    return
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if os.path.splitext(entry.name)[1].lower() not in INSTALLER_EXTS:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_size <= 0 or st.st_mtime > cutoff:
                        continue
                except OSError:
                    continue
                age = max(0, int((time.time() - st.st_mtime) // 86400))
                yield Candidate(path=entry.path, kind="file",
                                note=f"安装包，已 {age} 天未修改（{human_size(st.st_size)}）")
                count += 1


class BigFileProbe(Probe):
    id = "bigfiles"
    label = "大文件"
    safety = "C"
    delete_mode = "recycle"
    description = "扫描用户目录里的大文件，仅作线索。默认关闭。"

    def targets(self) -> Sequence[Target]:
        """扫描范围：用户目录下未被白名单挡住的顶层目录。

        白名单里的目录（Documents/Desktop/AppData…）就算扫出来也只能显示灰条，
        直接不进范围，省得列表里全是不能删的东西。
        """
        home = os.environ.get("USERPROFILE", "")
        if not home:
            return ()
        out: List[Target] = []
        for entry in self.children(home, 200):
            # target_ok 排除 junction/符号链接与真实路径跑出字面根的目录：
            # 家里常有一堆（Cookies、Local Settings…）
            if not self.target_ok(entry.path):
                continue
            if entry.name.lower() in LARGE_SKIP_DIRS:
                continue
            if whitelist.protected_reason(entry.path):
                continue
            out.append(Target(path=entry.path, kind="dir", note="大文件扫描范围"))
        return tuple(out)

    def collect(self, ctx: ProbeContext) -> Iterable[Candidate]:
        if not ctx.include_large:
            return ()
        threshold = max(10 * 1024 * 1024, int(ctx.big_file_min))
        found: List[tuple] = []
        budget = time.monotonic() + max(5.0, ctx.budget_seconds * 3)
        for root in self.roots():
            stack = [root]
            while stack and time.monotonic() < budget:
                current = stack.pop()
                try:
                    entries = list(os.scandir(current))
                except OSError:
                    continue
                for entry in entries:
                    try:
                        # junction 在 Windows 上也是"目录"，只看 is_dir 会走进根外
                        if is_reparse_point(entry.path):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() not in LARGE_SKIP_DIRS:
                                stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        size = entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
                    if size >= threshold:
                        found.append((entry.path, size))
        found.sort(key=lambda r: r[1], reverse=True)
        for path, size in found[: ctx.big_file_count]:
            yield Candidate(path=path, kind="file",
                            note=f"大文件 {human_size(size)}，请自行确认")
        if len(found) > ctx.big_file_count:
            ctx.note(f"另有 {len(found) - ctx.big_file_count} 个大文件未列出。")


class ShaderCacheProbe(Probe):
    id = "shader"
    label = "着色器缓存"
    safety = "A"
    delete_mode = "recycle"
    description = "显卡与游戏引擎的着色器编译缓存。"

    def _entries(self) -> List[tuple]:
        local = os.environ.get("LOCALAPPDATA", "")
        if not local:
            return []
        return [
            (os.path.join(local, "D3DSCache"), "DirectX 着色器缓存"),
            (os.path.join(local, "NVIDIA", "DXCache"), "NVIDIA DX 缓存"),
            (os.path.join(local, "NVIDIA", "GLCache"), "NVIDIA OpenGL 缓存"),
            (os.path.join(local, "NVIDIA", "ComputeCache"), "NVIDIA 计算缓存"),
            (os.path.join(local, "NVIDIA", "OptixCache"), "NVIDIA OptiX 缓存"),
            (os.path.join(local, "AMD", "DxCache"), "AMD DX 缓存"),
            (os.path.join(local, "AMD", "GLCache"), "AMD OpenGL 缓存"),
            (os.path.join(local, "AMD", "Dx9Cache"), "AMD DX9 缓存"),
            (os.path.join(local, "Intel", "ShaderCache"), "Intel 着色器缓存"),
            (os.path.join(local, "UnrealEngine", "Common"), "UE 引擎公共缓存"),
        ]

    def targets(self) -> Sequence[Target]:
        return tuple(
            Target(path=path, kind="dir", note=note)
            for path, note in self._entries()
            if path and self.target_ok(path)
        )
