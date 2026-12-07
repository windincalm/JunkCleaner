"""路径常量与版本号的唯一来源。

以前 ROOT_DIR / DATA_DIR / DB_PATH 在 api.py、app.py、webui.py、cli.py 各算了一遍，
版本号在 __init__.py 和 models.py 各写了一遍——改一处忘三处。全部收在这里。

数据目录规则：
  1. 优先 %LOCALAPPDATA%\\JunkCleaner\\data（程序目录可以整个只读，同步脚本不用再躲 journal.db）
  2. LOCALAPPDATA 不可用时回落 <APP_ROOT>\\data
  3. 首次启动若新目录为空、旧位置有 journal.db，复制一次并留迁移标记
"""

from __future__ import annotations

import os
import shutil
import sys

from . import __version__ as VERSION

# 打包（PyInstaller）后 __file__ 落在解包目录里：onefile 是 %TEMP%\_MEIxxxx，
# 程序和它一起退出即删；onedir 是 <exe目录>\_internal。所以冻结时两个根必须分开算：
#   PKG_ROOT 跟着解包目录（web/ 和代码一起被打进去）
#   APP_ROOT 是 exe 自己所在目录（用户双击的那个位置）
# 未冻结时保持原样：包目录的上一级就是程序根（JunkCleaner.pyw 所在）。
FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    _MEIPASS = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    PKG_ROOT = os.path.join(_MEIPASS, "junkcleaner")           # 解包目录里的包
    APP_ROOT = os.path.dirname(os.path.abspath(sys.executable))  # exe 所在目录
    ASSETS_DIR = os.path.join(_MEIPASS, "assets")              # 图标随包解包，不在 exe 旁边
else:
    PKG_ROOT = os.path.dirname(os.path.abspath(__file__))      # junkcleaner 包目录
    APP_ROOT = os.path.dirname(PKG_ROOT)                      # 程序根（JunkCleaner.pyw 所在）
    ASSETS_DIR = os.path.join(APP_ROOT, "assets")

WEB_DIR = os.path.join(PKG_ROOT, "web")

LEGACY_DATA_DIR = os.path.join(APP_ROOT, "data")


def _default_data_dir() -> str:
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        return os.path.join(local, "JunkCleaner", "data")
    return LEGACY_DATA_DIR


DATA_DIR = _default_data_dir()
DB_PATH = os.path.join(DATA_DIR, "journal.db")
WEBUI_ERROR_LOG = os.path.join(DATA_DIR, "webui-error.log")
MIGRATION_MARK = os.path.join(DATA_DIR, "migrated-from-legacy.txt")


def require_web_assets() -> str:
    """自检前端入口：冻结包里漏打 web/** 时，WebView2 只会给用户一片白屏。

    缺文件就抛 RuntimeError（带上 FROZEN / WEB_DIR），由入口记日志并明确报错，
    而不是把空窗口摆到用户面前。返回 index.html 的绝对路径。
    """
    index = os.path.join(WEB_DIR, "index.html")
    if not os.path.isfile(index):
        raise RuntimeError(
            f"前端入口缺失：{index}（FROZEN={FROZEN}，WEB_DIR={WEB_DIR}）；"
            "打包时请确认 junkcleaner/web/** 已写进 spec 的 datas"
        )
    return index


def ensure_data_dir() -> str:
    """建目录，并在第一次运行时把旧位置的 journal.db 迁过来。返回 DATA_DIR。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    legacy_db = os.path.join(LEGACY_DATA_DIR, "journal.db")
    if (
        not os.path.exists(DB_PATH)
        and os.path.exists(legacy_db)
        and os.path.abspath(LEGACY_DATA_DIR) != os.path.abspath(DATA_DIR)
    ):
        try:
            shutil.copy2(legacy_db, DB_PATH)
            with open(MIGRATION_MARK, "w", encoding="utf-8") as fh:
                fh.write(f"migrated from: {legacy_db}\n")
        except OSError:
            # 迁移失败不阻塞启动，journal 会在新位置重新建库
            pass
    return DATA_DIR


# ---------------------------------------------------------------- 网络来源标记

ZONE_STREAM = ":Zone.Identifier"


def strip_mark_of_the_web(root: str = "", budget_seconds: float = 2.0) -> int:
    """删掉程序目录里的「来自 Internet」标记（Zone.Identifier）。

    为什么要在启动时做：浏览器下载的 zip，里面每个文件都带这个标记，解压后跟着走。
    .NET 一看 `Python.Runtime.dll` 是"来自 Internet 的程序集"，就把它归到受限区域加载，
    解析不到它依赖的 netstandard，WebView2 后端起不来，程序只能回落 Tk。
    实测：同一份 exe，带标记回落 Tk，Unblock-File 之后立刻正常。

    这活儿本来该让用户手动做（右键 → 解除锁定），但十个人里九个不会。
    删的是自己目录里自己文件的附加流，不碰内容，进程内可做。

    返回删掉的标记个数；失败一律吞掉（这不是关键路径，删不掉也不能拦启动）。
    """
    import time

    base = root or APP_ROOT
    removed = 0
    deadline = time.monotonic() + max(0.2, budget_seconds)
    for dirpath, _dirnames, filenames in os.walk(base):
        for name in filenames:
            if time.monotonic() > deadline:
                return removed
            target = os.path.join(dirpath, name) + ZONE_STREAM
            try:
                os.remove(target)
                removed += 1
            except OSError:
                continue
    return removed
