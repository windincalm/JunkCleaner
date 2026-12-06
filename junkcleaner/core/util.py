"""底层工具：路径规范化、体积统计、占用检测。全部只读。"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from typing import Iterable, List, Tuple

INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
FILE_ATTRIBUTE_NORMAL = 0x00000080
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
OPEN_EXISTING = 3
DELETE_ACCESS = 0x00010000
FILE_SHARE_ALL = 0x00000007
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33

# 回收站接口不可靠的路径长度门槛（Win32 MAX_PATH）
MAX_PATH_LEN = 260

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetFileAttributesW.restype = wintypes.DWORD
_kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
_kernel32.CreateFileW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL
_kernel32.GetLongPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
_kernel32.GetLongPathNameW.restype = wintypes.DWORD

_INVALID_ATTRS = 0xFFFFFFFF


def human_size(n: float) -> str:
    n = float(n or 0)
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n < 1024:
        return f"{sign}{int(n)} B"
    units = ("KB", "MB", "GB", "TB", "PB")
    idx = -1
    while n >= 1024 and idx < len(units) - 1:
        n /= 1024.0
        idx += 1
    if n < 10:
        return f"{sign}{n:.2f} {units[idx]}"
    if n < 100:
        return f"{sign}{n:.1f} {units[idx]}"
    return f"{sign}{n:.0f} {units[idx]}"


def long_path(path: str) -> str:
    """把 8.3 短名（ADMINI~1）还原成长名。"""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = _kernel32.GetLongPathNameW(str(path), buf, 32768)
        if n and 0 < n < 32768:
            return buf.value
    except Exception:
        pass
    return str(path)


def norm_path(p: str) -> str:
    s = str(p).strip().strip('"')
    s = os.path.expandvars(os.path.expanduser(s))
    # 去掉 Win32 长路径前缀，否则 "\\?\C:\Windows\System32" 与白名单规则对不上
    if s.startswith("\\\\?\\"):
        s = s[4:]
        if s[:4].upper() == "UNC\\":
            s = "\\\\" + s[4:]
    try:
        s = os.path.abspath(s)
    except (OSError, ValueError):
        s = os.path.normpath(s)
    return os.path.normcase(s.replace("/", "\\"))


def real_norm_path(p: str) -> str:
    try:
        return norm_path(os.path.realpath(str(p)))
    except (OSError, ValueError):
        return norm_path(p)


def is_under(path: str, roots: Iterable[str]) -> bool:
    p = norm_path(path)
    for r in roots:
        if not r:
            continue
        rr = norm_path(r).rstrip("\\")
        if p == rr or p.startswith(rr + "\\"):
            return True
    return False


def is_drive_root(path: str) -> bool:
    p = norm_path(path).rstrip("\\")
    return len(p) == 2 and p[1] == ":"


def get_attributes(path: str) -> int:
    try:
        return int(_kernel32.GetFileAttributesW(str(path)))
    except Exception:
        return _INVALID_ATTRS


def exists(path: str) -> bool:
    try:
        return os.path.lexists(str(path))
    except (OSError, ValueError):
        return False


def is_reparse_point(path: str) -> bool:
    attrs = get_attributes(path)
    return False if attrs == _INVALID_ATTRS else bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def is_dir(path: str) -> bool:
    try:
        return os.path.isdir(str(path)) and not is_reparse_point(path)
    except (OSError, ValueError):
        return False


def is_locked(path: str) -> bool:
    """能不能**现在删**：申请 DELETE 权限探一下，不真删。

    老实现用 dwDesiredAccess=0 打开，那是"只查属性"的打开方式，不参与共享模式冲突
    检查——句柄被独占着也永远返回 False，等于没查。改成申请 DELETE 权限：
    别的进程没给 FILE_SHARE_DELETE 就会拿到 ERROR_SHARING_VIOLATION，
    这正好等于"删除会不会失败"。

    只有共享/锁冲突算"被占用"；权限不足不算（那是另一类问题，留给 _force_writable
    和真实失败去暴露），否则只读属性的文件会被误报成占用。
    """
    try:
        is_directory = os.path.isdir(str(path))
    except (OSError, ValueError):
        is_directory = False
    flags = FILE_FLAG_BACKUP_SEMANTICS if is_directory else FILE_ATTRIBUTE_NORMAL
    handle = _kernel32.CreateFileW(str(path), DELETE_ACCESS, FILE_SHARE_ALL, None,
                                   OPEN_EXISTING, flags, None)
    if handle == INVALID_HANDLE_VALUE or handle is None:
        return ctypes.get_last_error() in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION)
    _kernel32.CloseHandle(handle)
    return False


def safe_mtime(path: str) -> float:
    try:
        return os.lstat(str(path)).st_mtime if is_reparse_point(path) else os.stat(str(path)).st_mtime
    except (OSError, ValueError):
        return 0.0


def _long_prefix(path: str) -> str:
    if path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def _strip_long_prefix(path: str) -> str:
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


def has_long_descendant(path: str, budget_seconds: float = 2.0) -> Tuple[bool, bool]:
    """目录里有没有超过 MAX_PATH 的子孙路径。返回 (found, complete)。

    为什么要有这个：`SHFileOperation` 遇到"目录本身不长、里面塞着 >260 字符路径"时
    返回成功，但内容进不了回收站——实测是**永久删除**。所以执行前必须先看一眼。

    - found=True  → 这个目录不能整体移入回收站；
    - complete=False（预算用尽）→ 没查完，不能当成"没问题"，调用方要留个说明。

    只读、不跟随链接/重解析点；遍历本身用 `\\\\?\\` 前缀，长路径才扫得进去。
    读不动的子目录跳过（权限问题不算"发现超长路径"），这一点不影响 found，但会让结论
    只能代表"扫得到的部分"。
    """
    try:
        start_path = os.path.abspath(str(path))
    except (OSError, ValueError):
        return (False, False)
    if len(start_path) >= MAX_PATH_LEN:
        return (True, True)
    try:
        if not os.path.isdir(start_path):
            return (False, True)
    except (OSError, ValueError):
        return (False, False)

    started = time.monotonic()
    stack = [_long_prefix(start_path)]
    seen = 0
    while stack:
        # 用 >= 而不是 >：budget=0 时必须立刻收手。用 > 的话，整个遍历可能落在一个
        # 单调时钟 tick（~100ns）里跑完，调用方会拿到"查完了"的假结论。
        if time.monotonic() - started >= budget_seconds:
            return (False, False)
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    seen += 1
                    if (seen & 0x1FF) == 0 and time.monotonic() - started >= budget_seconds:
                        return (False, False)
                    child = current + "\\" + entry.name
                    if len(_strip_long_prefix(child)) >= MAX_PATH_LEN:
                        return (True, True)
                    try:
                        attrs = entry.stat(follow_symlinks=False).st_file_attributes
                    except (OSError, ValueError):
                        continue
                    if attrs & FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(child)
                    except (OSError, ValueError):
                        continue
        except (OSError, ValueError):
            continue
    return (False, True)


class MeasureResult:
    __slots__ = ("size", "files", "dirs", "errors", "truncated", "cancelled")

    def __init__(self) -> None:
        self.size = 0
        self.files = 0
        self.dirs = 0
        self.errors = 0
        self.truncated = False
        self.cancelled = False


def _cancel_requested(cancel) -> bool:
    """鸭子类型：有 .cancelled() -> bool 就行，不 import scanner。

    取消对象自己出毛病（抛异常）时当作"没取消"，别让测量因为一个坏对象整个炸掉。
    """
    if cancel is None:
        return False
    try:
        return bool(cancel.cancelled())
    except Exception:
        return False


def measure_path(path: str, budget_seconds: float = 6.0, max_entries: int = 400_000,
                 cancel=None) -> MeasureResult:
    """统计体积。绝不跟随链接，带时间与条目上限。

    `cancel` 是可选令牌：有 `.cancelled() -> bool` 即可（scanner 的 ScanCancel 就长这样）。
    取消不抛异常——把 `res.cancelled` 设成 True 立刻返回，半截结果照样可用。
    不传 `cancel` 时行为与老版本完全一致。
    """
    res = MeasureResult()
    p = str(path)
    if not exists(p):
        return res
    if is_reparse_point(p) or os.path.isfile(p):
        try:
            res.size = os.stat(p).st_size
            res.files = 1
        except (OSError, ValueError):
            res.errors += 1
        return res

    start = time.monotonic()
    stack: List[str] = [p]
    seen = 0
    while stack:
        # 检查点一：每轮目录循环开头
        if _cancel_requested(cancel):
            res.cancelled = True
            return res
        if time.monotonic() - start > budget_seconds or seen > max_entries:
            res.truncated = True
            break
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except (OSError, ValueError):
            res.errors += 1
            continue
        for entry in entries:
            seen += 1
            # 检查点二：条目计数每 2048 个一次（大目录里也能及时收手）
            if (seen & 0x7FF) == 0 and _cancel_requested(cancel):
                res.cancelled = True
                return res
            try:
                st = entry.stat(follow_symlinks=False)
            except (OSError, ValueError):
                res.errors += 1
                continue
            # 符号链接、junction、挂载点一律不跟、不计：只看 is_symlink() 会漏掉 junction，
            # 结果把链接目标的内容按两遍算进体积
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    res.dirs += 1
                    stack.append(entry.path)
                else:
                    res.files += 1
                    res.size += st.st_size
            except (OSError, ValueError):
                res.errors += 1
    return res


def list_children(path: str, limit: int = 400) -> List[os.DirEntry]:
    out: List[os.DirEntry] = []
    try:
        with os.scandir(str(path)) as it:
            for i, entry in enumerate(it):
                if i >= limit:
                    break
                out.append(entry)
    except (OSError, ValueError):
        return []
    return out
