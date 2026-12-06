"""回收站交互：只读查询 + 移入回收站。

关键点：

1. `SHFileOperationW` 是**批量**调用，只要批次里有一个文件被占用，整批会返回
   同一个错误码（通常是 0x20 ERROR_SHARING_VIOLATION），调用方就会误以为全部失败。
   所以批量没成之后逐个重试，把真正的原因一项项掰开。
2. `paths` 只有一条时不再"先整批再逐条"——那是对 shell 的两次无谓调用，结果还一样。
3. 移入回收站有两条路：默认走 `SHFileOperationW`（`_move_via_shfileop`）；
   COM 的 `IFileOperation` 已经实现，但默认关闭——理由见下面的决策记录。

对外入口：`query_recycle_bin` / `move_to_recycle_bin` / `last_error_codes` / `reset_last_codes`。
`move_to_recycle_bin` 的返回形状（`{path: 中文错误串}`）保持 v1 原样，没有改。
"""

from __future__ import annotations

import ctypes
import threading
import uuid
from ctypes import wintypes
from typing import Dict, Iterable, List, Optional, Tuple

_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)

# ==========================================================================
# 决策记录（P10）：IFileOperation 已经能跑，默认仍然关闭
#
# 这段不是 TODO，是"实现了、验证过、决定不当默认"的结论。想把它改成默认之前
# 先把三条读完，别当成"没做完"去补齐——它现在就能工作，只是不适合当默认路径。
#
# 1) 一批只回一个 HRESULT，定位不到具体是哪一条
#    IFileOperation 是"DeleteItem 排队、PerformOperations 一次提交"的模型。一批里
#    第 3 个文件被占用，PerformOperations 只给一个 HRESULT，调用方拿不到"谁失败了"。
#    SHFileOperationW 走的是"整批失败 → 逐条重试"，能给到逐项原因。
#
# 2) DeleteItem 要求调用线程先 CoInitializeEx，而两个宿主的线程模型不一样
#    COM 规定调用线程必须做过 CoInitializeEx（STA / MTA 都行，未初始化就是
#    CO_E_NOTINITIALIZED）。本模块的 _co_init() 自己兜了一层，但线程的单元类型是宿主
#    决定的：Tk 版的主线程跑 Tcl/Tk 事件循环，pywebview 的 js_api 线程由 WebView2 /
#    WinForms 那侧决定。同一个进程里两边对 STA / MTA 的期望不同，混用会撞
#    RPC_E_CHANGED_MODE（0x80010106）——属于"换个宿主就复现不了"的隐性约束。
#    SHFileOperationW 没有这个前提，UI 线程和清理线程都能直接调。
#
# 3) 要拿到"哪一个文件被占用"的逐项错误，只能一条一次提交，批量优势归零
#    产品要的不是"这批失败了"，而是逐条告诉用户"锁住的是这个文件，关掉它再试"。
#    IFileOperation 的 DeleteItems 批量提交只给一个 HRESULT（理由 1）；想拿逐项原因就得
#    **一条一个 DeleteItem + 一次 PerformOperations**（本模块现在就是这么做的），于是它
#    相对 SHFileOperationW 的唯一优势（整批一次提交）消失了，剩下的只有多背一条 COM
#    线程约束（理由 2）。而没有逐项原因，ActionResult 的 error / code 就落不下去，
#    界面只能显示一条笼统的失败。
#
# 现状与实测（Windows 11 + Python 3.12 / 3.13，ctypes 手搓 vtable，不引 pywin32）：
#   单文件删除 +1 回收站条目；目录（含 junction、含 >260 字符的子路径）也能整体移入
#    回收站。开关打开即生效；`python cli.py clean 报告.json --ids <ID> --no-dry-run --yes --io`
#    可以显式跑一次验证，不用改代码。
# ==========================================================================
use_ifileoperation: bool = False

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
FOF_NOCONFIRMMKDIR = 0x0200

# 这些错误表示"文件正被别的程序占着"，不是故障，属于正常跳过
BUSY_MARKERS = ("被占用", "拒绝访问")

ERROR_SHARING_VIOLATION = 0x00000020
ERROR_LOCK_VIOLATION = 0x00000021
ERROR_ACCESS_DENIED = 0x00000005
ERROR_FILE_NOT_FOUND = 0x00000002
ERROR_PATH_NOT_FOUND = 0x00000003

# 错误码（与契约 §5 对齐）：成功为 ""，占用类是 LOCKED，其余失败是 RECYCLE_ERR
CODE_OK = ""
CODE_LOCKED = "LOCKED"
CODE_RECYCLE_ERR = "RECYCLE_ERR"

# 最近一次 move_to_recycle_bin 的机器可读结果，供执行器区分"跳过"和"失败"。
#
# 按线程存放，不用模块级 dict：GUI 主线程和清理线程会同时读，共享一个 dict 时
# 后跑的那次 clear() 会把前一次的结论抹掉，排查时看到的是别人的结果——金额不大，
# 但会骗人。线程本地首次访问自动建，调用方不用初始化，也不用在 finally 里清。
_local = threading.local()


def _codes() -> Dict[str, str]:
    """当前线程的结果表。没有就建一个，调用方不用管初始化。"""
    table = getattr(_local, "codes", None)
    if table is None:
        table = {}
        _local.codes = table
    return table


def reset_last_codes() -> None:
    """清空**当前线程**的结果表。线程开始处理一批之前调一次即可，不调也不会串味。"""
    _codes().clear()


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


_shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
_shell32.SHFileOperationW.restype = ctypes.c_int
_shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SHQUERYRBINFO)]
_shell32.SHQueryRecycleBinW.restype = ctypes.c_long


def query_recycle_bin(drive: str = "") -> Tuple[int, int]:
    """返回 (字节数, 条目数)。只读。"""
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
    try:
        if _shell32.SHQueryRecycleBinW(drive or None, ctypes.byref(info)) != 0:
            return (0, 0)
    except Exception:
        return (0, 0)
    return (int(info.i64Size), int(info.i64NumItems))


def _classify_error(rc: int) -> str:
    """把一个失败码翻译成人话。占用类会被调用方识别并计入「跳过」。"""
    if rc in (ERROR_SHARING_VIOLATION,):
        return "被占用"
    if rc in (ERROR_LOCK_VIOLATION,):
        return "被锁定"
    if rc == ERROR_ACCESS_DENIED:
        return "拒绝访问"
    if rc in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND):
        return ""  # 已经不存在了，算成功
    return f"错误码 0x{rc & 0xFFFFFFFF:08X}"


def _code_of_message(message: str) -> str:
    if not message:
        return CODE_OK
    if message in BUSY_MARKERS or message == "被锁定":
        return CODE_LOCKED
    return CODE_RECYCLE_ERR


def _move_via_shfileop(paths: List[str]) -> Tuple[int, bool]:
    """调一次 SHFileOperationW。返回 (错误码, 是否被中止)。0 表示成功。"""
    if not paths:
        return (0, False)
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = "\0".join(paths) + "\0\0"
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None
    try:
        rc = _shell32.SHFileOperationW(ctypes.byref(op))
    except Exception:
        return (-1, False)
    return (rc, bool(op.fAnyOperationsAborted))


# ---------------------------------------------------------------------------
# IFileOperation（COM）—— 可选路径，默认关闭（三条理由见文件头「决策记录」）
#
# 只用 ctypes 手搓 vtable，不引入 pywin32。vtable 顺序取自 shobjidl.h：
#   0-2 IUnknown(QueryInterface/AddRef/Release)
#   3   Advise                          4  Unadvise
#   5   SetOperationFlags               6  SetProgressMessage
#   7   SetProgressDialog               8  SetProperties
#   9   SetOwnerWindow                 10  ApplyPropertiesToItem
#   11  ApplyPropertiesToItems         12  RenameItem
#   13  RenameItems                    14  MoveItem
#   15  MoveItems                      16  CopyItem
#   17  CopyItems                      18  DeleteItem
#   19  DeleteItems                    20  NewItem
#   21  PerformOperations              22  GetAnyOperationsAborted
# ---------------------------------------------------------------------------

CLSID_FileOperation = "3AD05575-8857-4850-9277-11B85BDB8E09"
IID_IFileOperation = "947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8"
IID_IShellItem = "43826D1E-E718-42EE-BC55-A1E261C37BFE"

CLSCTX_INPROC_SERVER = 0x00000001
COINIT_APARTMENTTHREADED = 0x00000002
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106

FOF_ALLOWUNDO_IFO = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
FOFX_RECYCLEONDELETE = 0x00080000  # 明确"进回收站"，不落成永久删除

_IFO_SETOPERATIONFLAGS = 5
_IFO_DELETEITEM = 18
_IFO_PERFORMOPERATIONS = 21
_IFO_GETANYOPERATIONSABORTED = 22
_IUNKNOWN_RELEASE = 2

_HRESULT = ctypes.c_long
_HRESULT_FROM_WIN32 = lambda code: ctypes.c_long((code & 0xFFFF) | 0x80070000).value  # noqa: E731


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> "_GUID":
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
    return g


def _vt_call(interface: ctypes.c_void_p, index: int, restype, *argtypes):
    """取 COM 接口 vtable 上第 index 个方法，返回可直接调用的函数（已绑定 this）。"""
    vtable = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    func = proto(vtable[index])
    return lambda *args: func(interface, *args)


def _hresult(rc: int) -> int:
    return rc & 0xFFFFFFFF


def _co_init() -> bool:
    """COM 初始化。返回 True 表示本次调用自己初始化了，需要配对 CoUninitialize。"""
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = _HRESULT
    try:
        rc = _ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    except Exception:
        return False
    # S_OK(0) / S_FALSE(1) 由我们初始化；RPC_E_CHANGED_MODE 说明线程已经初始化过，直接用
    return _hresult(rc) in (0, 1)


def _move_via_ifileoperation(path: str) -> Tuple[int, bool]:
    """用 IFileOperation 把**单个**路径移入回收站。返回 (HRESULT, 是否被中止)。

    单条提交是为了错误能落到具体路径上：一批里只回一个 HRESULT 就没法知道是谁失败了。
    """
    if not path:
        return (0, False)

    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    _ole32.CoCreateInstance.restype = _HRESULT
    _shell32.SHCreateItemFromParsingName.argtypes = [
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p),
    ]
    _shell32.SHCreateItemFromParsingName.restype = _HRESULT

    owned = _co_init()
    pfo = ctypes.c_void_p()
    shell_item = ctypes.c_void_p()
    try:
        rc = _ole32.CoCreateInstance(
            ctypes.byref(_guid(CLSID_FileOperation)), None, CLSCTX_INPROC_SERVER,
            ctypes.byref(_guid(IID_IFileOperation)), ctypes.byref(pfo),
        )
        if _hresult(rc) != 0 or not pfo.value:
            return (rc, False)

        _vt_call(pfo, _IFO_SETOPERATIONFLAGS, _HRESULT, wintypes.DWORD)(
            FOF_ALLOWUNDO_IFO | FOFX_RECYCLEONDELETE
        )

        rc = _shell32.SHCreateItemFromParsingName(
            str(path), None, ctypes.byref(_guid(IID_IShellItem)), ctypes.byref(shell_item),
        )
        if _hresult(rc) != 0 or not shell_item.value:
            # 文件已经不在了 = 本来就没有了，按成功处理（与 SHFileOperation 的语义一致）
            if _hresult(rc) in (
                _hresult(_HRESULT_FROM_WIN32(ERROR_FILE_NOT_FOUND)),
                _hresult(_HRESULT_FROM_WIN32(ERROR_PATH_NOT_FOUND)),
            ):
                return (0, False)
            return (rc, False)

        _vt_call(pfo, _IFO_DELETEITEM, _HRESULT, ctypes.c_void_p, ctypes.c_void_p)(shell_item, None)
        rc = _vt_call(pfo, _IFO_PERFORMOPERATIONS, _HRESULT)()
        flag = wintypes.BOOL(False)
        _vt_call(pfo, _IFO_GETANYOPERATIONSABORTED, _HRESULT, ctypes.POINTER(wintypes.BOOL))(
            ctypes.byref(flag)
        )
        return (rc, bool(flag.value))
    except Exception:
        return (-1, False)
    finally:
        for ptr in (shell_item, pfo):
            if ptr.value:
                try:
                    _vt_call(ptr, _IUNKNOWN_RELEASE, ctypes.c_ulong)()
                except Exception:
                    pass
        if owned:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass


def _record(result: Dict[str, str], path: str, outcome: Tuple[int, bool]) -> None:
    """把一次调用结果写进 {path: 中文}，同时记下机器可读的错误码。"""
    codes = _codes()  # 只写当前线程的表
    rc, aborted = outcome
    if rc == 0 and not aborted:
        result[path] = ""
        codes[path] = CODE_OK
        return
    if aborted:
        message = "操作被中止"
    else:
        message = _classify_error(rc)
    result[path] = message
    codes[path] = _code_of_message(message)


def move_to_recycle_bin(paths: Iterable[str]) -> Dict[str, str]:
    """把一批路径移入回收站。

    返回 {path: error}：空字符串表示成功；"被占用"/"拒绝访问" 属于正常跳过；
    其余是真正的失败原因。文件已不存在也算成功（本来就没有了）。

    机器可读的结果用 `last_error_codes()` 取，返回形状保持 v1 不变；
    那份结果按线程存放，只有本线程读得到。
    """
    codes = _codes()
    result: Dict[str, str] = {}
    for p in paths:
        if p:
            result[str(p)] = ""
    if not result:
        codes.clear()
        return result

    codes.clear()
    batch = list(result)

    if use_ifileoperation:
        for path in batch:
            _record(result, path, _move_via_ifileoperation(path))
        return result

    # 单条：一次调用就是全部，没有"整批失败再逐条"的必要
    if len(batch) == 1:
        path = batch[0]
        _record(result, path, _move_via_shfileop([path]))
        return result

    # 多条：先整批一次过，省得逐个调；整批没成再逐个定位
    rc, aborted = _move_via_shfileop(batch)
    if rc == 0 and not aborted:
        for path in batch:
            codes[path] = CODE_OK
        return result

    for path in batch:
        _record(result, path, _move_via_shfileop([path]))
    return result


def last_error_codes() -> Dict[str, str]:
    """**当前线程**最近一次 move_to_recycle_bin 的结果：{path: "" | LOCKED | RECYCLE_ERR}。

    别的线程的结果不会出现在这里；返回的是副本，改它不影响内部状态。
    """
    return dict(_codes())


def summarize(results: Dict[str, str]) -> Tuple[int, int, Dict[str, int]]:
    """把一次批量结果分成：成功 / 占用跳过 / 其它失败。

    返回 (成功数, 跳过数, {错误原因: 次数})。
    """
    ok = 0
    busy = 0
    others: Dict[str, int] = {}
    for err in results.values():
        if not err:
            ok += 1
        elif err in BUSY_MARKERS or err in ("被锁定",):
            busy += 1
        else:
            others[err] = others.get(err, 0) + 1
    return ok, busy, others
