"""浏览器缓存探针。只碰缓存目录，不碰书签/密码/历史/扩展。

v2：缓存目录在 targets() 里动态发现；roots() 由基类派生，不再单独写一份。
"""

from __future__ import annotations

import os
from typing import List, Sequence

from .base import Probe, Target

CHROMIUM_CACHE_SUBDIRS = [
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GrShaderCache",
    "ShaderCache",
    "Media Cache",
    os.path.join("Service Worker", "CacheStorage"),
    os.path.join("Service Worker", "ScriptCache"),
    "Application Cache",
    "CacheStorage",
    "component_crx_cache",
    "extensions_crx_cache",
]

CHROMIUM_BROWSERS = [
    ("Chrome", "Google\\Chrome\\User Data"),
    ("Edge", "Microsoft\\Edge\\User Data"),
    ("Brave", "BraveSoftware\\Brave-Browser\\User Data"),
    ("Chromium", "Chromium\\User Data"),
    ("Vivaldi", "Vivaldi\\User Data"),
    ("360极速", "360Chrome\\Chrome\\User Data"),
    ("QQ浏览器", "Tencent\\QQBrowser\\User Data"),
]

FIREFOX_PROFILE_ROOT = "Mozilla\\Firefox\\Profiles"
FIREFOX_CACHE_SUBDIRS = ["cache2", "startupCache", "shader-cache", "thumbnails", "OfflineCache"]

FORBIDDEN_TOKENS = (
    "login data", "web data", "cookies", "history", "bookmarks", "extensions",
    "local storage", "indexeddb", "session storage", "preferences", "passwords",
    "key4.db", "logins.json",
)


class BrowserCacheProbe(Probe):
    id = "browser"
    label = "浏览器缓存"
    safety = "A"
    delete_mode = "recycle"
    description = "各浏览器 profile 的缓存目录。不含账号、书签、历史。"

    def _bases(self) -> List[tuple]:
        local = os.environ.get("LOCALAPPDATA", "")
        if not local:
            return []
        out = []
        for label, rel in CHROMIUM_BROWSERS:
            path = os.path.join(local, rel)
            if self.target_ok(path):
                out.append((label, path))
        return out

    def targets(self) -> Sequence[Target]:
        seen = set()
        out: List[Target] = []

        def add(path: str, note: str) -> None:
            key = os.path.normcase(os.path.abspath(path))
            if key in seen or not self.target_ok(path) or not self._usable(path):
                return
            seen.add(key)
            out.append(Target(path=path, kind="dir", note=note))

        for label, base in self._bases():
            profile_dirs = [base]
            for entry in self.children(base, 80):
                if self.target_ok(entry.path):
                    profile_dirs.append(entry.path)
            for profile in profile_dirs:
                for sub in CHROMIUM_CACHE_SUBDIRS:
                    add(os.path.join(profile, sub), f"{label}：{os.path.basename(sub) or sub}")

        local = os.environ.get("LOCALAPPDATA", "")
        firefox_root = os.path.join(local, FIREFOX_PROFILE_ROOT) if local else ""
        if firefox_root and self.target_ok(firefox_root):
            for entry in self.children(firefox_root, 100):
                if not self.target_ok(entry.path):
                    continue
                for sub in FIREFOX_CACHE_SUBDIRS:
                    add(os.path.join(entry.path, sub), f"Firefox：{sub}")

        return tuple(out)

    @staticmethod
    def _usable(path: str) -> bool:
        """缓存目录名里出现账号类字样就整条跳过，宁可少扫。"""
        return not any(token in path.lower() for token in FORBIDDEN_TOKENS)
