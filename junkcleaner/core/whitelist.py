"""硬保护规则：命中即拒绝删除。

prefix  —— 该目录及其下全部保护
exact   —— 仅该路径本身保护（子目录仍可被具体探针瞄准）
segment —— 路径片段保护，如任何位置的 \\node_modules\\
"""

from __future__ import annotations

import os
from typing import Iterable, List, Tuple

from .util import is_drive_root, norm_path, real_norm_path

Rule = Tuple[str, str, str]


def _build_rules() -> List[Rule]:
    user = os.environ.get("USERPROFILE", r"C:\Users\Default")
    local = os.environ.get("LOCALAPPDATA", os.path.join(user, "AppData", "Local"))
    roaming = os.environ.get("APPDATA", os.path.join(user, "AppData", "Roaming"))
    windir = os.environ.get("SystemRoot", r"C:\Windows")
    programdata = os.environ.get("ProgramData", r"C:\ProgramData")
    rules: List[Rule] = []

    def add(path: str, reason: str, kind: str = "prefix") -> None:
        if path:
            rules.append((kind, norm_path(path), reason))

    def seg(name: str, reason: str) -> None:
        rules.append(("segment", "\\" + name.lower().strip("\\") + "\\", reason))

    # 系统本体
    for sub in ("System32", "SysWOW64", "WinSxS", "drivers", "Fonts", "assembly",
                "servicing", "Boot", "Microsoft.NET", "Installer", "Globalization",
                "SystemResources", "PolicyDefinitions", "System32\\config",
                "System32\\winevt", "System32\\LogFiles"):
        add(os.path.join(windir, sub), "系统目录")
    add(windir, "Windows 目录本身不可整体删除", kind="exact")

    # 程序安装
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        add(os.environ.get(env, ""), "程序安装目录")
    add(programdata, "ProgramData 根目录", kind="exact")
    add(os.path.join(programdata, "Microsoft", "Windows", "Start Menu"), "开始菜单")

    # 用户资料
    for name in ("Documents", "Desktop", "Pictures", "Videos", "Music", "Favorites",
                 "Links", "Saved Games", "Searches", "Contacts", "3D Objects",
                 "OneDrive", "Dropbox"):
        add(os.path.join(user, name), "用户资料目录")
    add(user, "用户主目录", kind="exact")
    add(os.path.dirname(user), "用户根目录", kind="exact")
    add(os.path.join(user, "AppData"), "AppData 根目录", kind="exact")
    add(roaming, "Roaming 应用数据（业务数据）")
    add(os.path.join(roaming, "Microsoft", "Signatures"), "邮件签名")
    add(os.path.join(roaming, "Microsoft", "Templates"), "Office 模板")
    add(os.path.join(local, "Programs"), "用户级程序安装目录")
    add(os.path.join(local, "Microsoft", "WindowsApps"), "应用商店应用")
    add(os.path.join(local, "Packages"), "UWP 应用数据")
    add(os.environ.get("PUBLIC", r"C:\Users\Public"), "公共目录", kind="exact")

    # 凭据与配置
    for name in (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker",
                 ".git-credentials", ".dsh", ".codex", ".claude", ".cursor"):
        add(os.path.join(user, name), "凭据/配置目录")

    # 代码与依赖
    for name in (".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__"):
        seg(name, f"代码/依赖目录 ({name})")
    seg("$recycle.bin", "回收站目录本身")
    seg("system volume information", "系统卷信息")
    seg("winsxs", "组件存储")

    # 去重：ProgramFiles / ProgramW6432 等环境变量可能指向同一目录
    seen = set()
    unique: List[Rule] = []
    for rule in rules:
        if rule in seen:
            continue
        seen.add(rule)
        unique.append(rule)
    return unique


_RULES: List[Rule] = _build_rules()


def protected_reason(path: str) -> str:
    if not path:
        return "空路径"
    p = norm_path(path)
    if is_drive_root(p):
        return "磁盘根目录"

    candidates = {p}
    try:
        rp = real_norm_path(path)
        if rp and rp != p:
            candidates.add(rp)
    except Exception:
        pass

    for cand in candidates:
        stripped = cand.rstrip("\\")
        padded = "\\" + cand.strip("\\") + "\\"
        for kind, value, reason in _RULES:
            if kind == "segment":
                if value in padded:
                    return reason
            elif kind == "exact":
                if cand == value or stripped == value.rstrip("\\"):
                    return reason
            else:
                if cand == value or stripped == value.rstrip("\\"):
                    return reason
                if cand.startswith(value.rstrip("\\") + "\\"):
                    return reason
    return ""


def is_protected(path: str) -> bool:
    return bool(protected_reason(path))


def is_within_roots(path: str, roots: Iterable[str]) -> bool:
    from .util import is_under

    clean = [r for r in roots if r]
    if not clean or protected_reason(path):
        return False
    return is_under(path, clean)


def describe_rules() -> List[Rule]:
    return sorted(_RULES, key=lambda r: (r[0], r[1]))
