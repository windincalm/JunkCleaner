# -*- mode: python ; coding: utf-8 -*-
"""JunkCleaner 的 PyInstaller 打包描述（可重复构建，不手工改生成物）。

用法（一般不用直接调，走 scripts/build-exe.ps1）：
    默认单文件：python -m PyInstaller packaging\\JunkCleaner.spec
    目录模式：  set JC_ONEDIR=1 & python -m PyInstaller packaging\\JunkCleaner.spec
    控制台版：  set JC_CONSOLE=1 & python -m PyInstaller packaging\\JunkCleaner.spec

三种开关只影响最后 EXE/COLLECT 怎么组装，Analysis 完全一致，保证各包内容相同。
控制台版专门用来在 cmd 里看 traceback：窗口版（console=False）一旦有异常，
PyInstaller 会在用户桌面弹一个英文模态框，验收和排错都不该用它。

打进去的东西：
  junkcleaner/web/**      前端（index.html / app.js / styles.css / motion.css），缺了就是白屏
  assets/junkcleaner.ico  Tk 回退界面画窗口图标用（冻结时 paths.ASSETS_DIR 指向解包目录）
  pythonnet / clr_loader  Python.Runtime.dll 是数据文件不是扩展模块，PyInstaller 不会自己带
  webview 的 lib/ 与 js/  由 pywebview 自带的 hook（webview.__pyinstaller）负责收集
"""

import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))   # 项目根
ONEDIR = os.environ.get("JC_ONEDIR") == "1"
CONSOLE = os.environ.get("JC_CONSOLE") == "1"

# ---------------------------------------------------------------- 数据与二进制
datas = [
    (os.path.join(ROOT, "junkcleaner", "web"), "junkcleaner/web"),
    (os.path.join(ROOT, "assets", "junkcleaner.ico"), "assets"),
]
binaries = []
hiddenimports = [
    "cli",                              # 入口按参数分流时才 import，静态分析在函数里也能看到，列出来更稳
    "webview.platforms.winforms",       # pywebview 在 Windows 上的动态 import
    "webview.platforms.edgechromium",   # WebView2 后端
    "webview.platforms.mshtml",         # WebView2 缺失时的老 IE 后端
    "webview.guilib",
    "webview.http",
    "webview.util",
    "clr",                              # pythonnet 的兼容入口（clr.py：load() 后注入 .NET）
    "pythonnet",
    "clr_loader",
]

# pythonnet 的 runtime/Python.Runtime.dll 与 clr_loader 的各个加载器都靠运行时拼路径找文件，
# PyInstaller 的静态分析看不见，整包收集（datas + binaries + 子模块）。
for _pkg in ("pythonnet", "clr_loader"):
    _d, _b, _h = collect_all(_pkg)
    datas += _d
    binaries += _b
    hiddenimports += _h


# ---------------------------------------------------------------- 分析与组装
a = Analysis(
    [os.path.join(ROOT, "JunkCleaner.pyw")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "IPython", "notebook"],
    noarchive=False,
)

pyz = PYZ(a.pure)

_common = dict(
    name="JunkCleaner",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,               # 不压：省得杀软把自解压壳当可疑样本，启动也能快一点
    console=CONSOLE,         # 默认 --noconsole：双击只出窗口；JC_CONSOLE=1 换成控制台版排错
    icon=os.path.join(ROOT, "assets", "junkcleaner.ico"),
    version=os.path.join(SPECPATH, "version_info.txt"),
)

if ONEDIR:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        **_common,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="JunkCleaner",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        runtime_tmpdir=None,
        **_common,
    )
