"""开发工具 / 包管理器缓存探针。

v2 删掉 5 个目标，原因写在这里，别再被"补回来"：
- `%APPDATA%\\Code\\*`（Cache / CachedData / CachedExtensionVSIXs / logs）：Roaming 整棵被白名单
  永久拦截，列出来只会变成灰条。白名单不动，探针不声明（契约 §8.2）。
- `%LOCALAPPDATA%\\go-build`：这是个 junction，v2 起不声明。现在有了 resolve=True 能把它
  收回来，但那是另一个取舍，别顺手加。

pip / npm / pnpm 的缓存目录**允许被挪到别的盘**（本机 `%LOCALAPPDATA%\\pip` 就是指向
`D:\\moved\\pip` 的 junction）。这几个目标标 `resolve=True`：照常列入，但授权根取真实路径。
以前它们被 target_ok 当成"链接穿越"整条筛掉，pip 缓存直接从清单里消失。
"""

from __future__ import annotations

import os
from typing import List, Sequence

from ..core.util import norm_path
from .base import Probe, Target, resolve_target_path


def _home(*parts: str) -> str:
    base = os.environ.get("USERPROFILE", "")
    return os.path.join(base, *parts) if base else ""


def _local(*parts: str) -> str:
    base = os.environ.get("LOCALAPPDATA", "")
    return os.path.join(base, *parts) if base else ""


class DevCacheProbe(Probe):
    id = "devcache"
    label = "开发缓存"
    safety = "B"
    delete_mode = "recycle"
    description = "pip / npm / pnpm / yarn / cargo / NuGet / Gradle / VS Code 的下载缓存。"

    def _entries(self) -> List[tuple]:
        """(路径, 说明, 是否允许解析到真实路径)。

        只有"用户/工具自己会把它挪走"的三个缓存开着 resolve；其余保持默认，
        链接一律不声明。
        """
        return [
            (_local("pip", "Cache"), "pip 下载缓存。wheel/sdist 压缩包缓存", True),
            (_local("npm-cache"), "npm 缓存。_cacache 内容寻址存储", True),
            (_local("pnpm", "store"), "pnpm 内容寻址存储。已装项目不受影响，重装需重新下载", True),
            (_local("Yarn", "Cache"), "Yarn 缓存", False),
            (_local("node-gyp", "Cache"), "node-gyp 头文件缓存", False),
            (_home(".cargo", "registry", "cache"), "Cargo 下载缓存", False),
            (_home(".cargo", "registry", "src"), "Cargo 解包源码", False),
            (_home(".nuget", "packages"), "NuGet 全局包。其它项目可能正在引用", False),
            (_home(".gradle", "caches"), "Gradle 缓存。首次构建会变慢", False),
            (_home(".gradle", "wrapper", "dists"), "Gradle wrapper 发行包", False),
            (_home(".m2", "repository"), "Maven 本地仓库", False),
            (_home(".cache", "go-build"), "Go 构建缓存", False),
            (_local("Microsoft", "vscode-cpptools", "ipch"), "VS Code C++ 预编译头", False),
            (_local("Temp", "chocolatey"), "Chocolatey 临时下载", False),
            (_local("NuGet", "v3-cache"), "NuGet HTTP 缓存", False),
        ]

    def targets(self) -> Sequence[Target]:
        out: List[Target] = []
        for path, note, resolve in self._entries():
            if not path or not self.target_ok(path, resolve=resolve):   # 见 base.target_ok
                continue
            if resolve:
                real = resolve_target_path(path)
                if norm_path(real) != norm_path(path):
                    # 声明的是真实路径，不把字面位置写进说明，用户认不出这还是 pip\Cache
                    note = f"{note}（原位置 {path}）"
            out.append(Target(path=path, kind="dir", note=note, resolve=resolve))
        return tuple(out)
