# 0.3.0 打包故障：exe 回落到 Tk 界面

> **状态**：已知问题，未修复。计划在 0.3.1 处理。
> **影响范围**：Release 里下载的 `JunkCleaner-0.3.0-win64.zip`。
> **不影响**：扫描、判定、删除、审计全部正常；数据与源码版完全一致。只是界面是 Tkinter 旧样式。

## 现象

从 Release 下载解压后双击 `JunkCleaner.exe`，打开的是 Tkinter 界面（方框复选框、树形缩进、系统 Spinbox）。从源码 `python JunkCleaner.pyw` 运行，出来的是 WebView2 界面（圆角卡片、彩色图标、大数字）。

**这不是发了旧版本。** 版本号、代码、`_internal` 里的前端文件都是 0.3.0 的。是 Web 界面在 exe 里没起来，程序按设计自动回落到了 Tk。

## 日志位置

0.3.0 起数据目录搬到了用户目录，**不在 exe 旁边**：

```
%LOCALAPPDATA%\JunkCleaner\data\webui-error.log
```

## 日志原文

```
Traceback (most recent call last):
  File "webview\platforms\winforms.py", line 14, in <module>
  File "clr.py", line 6, in <module>
  File "pythonnet\__init__.py", line 143, in load
    func = assembly.get_function("Python.Runtime.Loader.Initialize")
  File "clr_loader\types.py", line 95, in get_function
  File "clr_loader\types.py", line 59, in __init__
  File "clr_loader\netfx.py", line 47, in _get_callable
    raise RuntimeError(
        f"Failed to resolve {typename}.{function} from {assembly_path}"
    )
RuntimeError: Failed to resolve Python.Runtime.Loader.Initialize
from <解压目录>\_internal\pythonnet\runtime\Python.Runtime.dll
```

调用链：

```
JunkCleaner.pyw _run_gui
  └ _try_webui → webui.main
      └ webview.start()
          └ webview/guilib.py import_winforms     ← Windows 上唯一的 WebView2 后端
              └ webview/platforms/winforms.py import clr
                  └ pythonnet.load()
                      └ clr_loader/netfx.py _get_callable   ← .NET Framework 加载器
                          ✗ Assembly.LoadFrom 成功，GetType 返回 null
```

## 打包内容核查：文件都在

```
_internal\junkcleaner\web\index.html / app.js / styles.css / motion.css   在
_internal\webview\        （pywebview 6.2.1）                             在
_internal\pythonnet\      （3.2.1）                                       在
_internal\clr_loader\     （0.3.1）                                       在
_internal\pythonnet\runtime\Python.Runtime.dll   451,584 B               在
```

`Python.Runtime.dll` 与源码环境那份 **SHA256 完全一致**（`2EBD4492…`），不是文件损坏，也不是 PyInstaller 改写了它。

## 根因

`Python.Runtime.dll` 的目标框架是 **netstandard2.0**。在 .NET Framework 4.8 下要加载它，需要 `netstandard.dll` 这个 facade 参与类型解析。

- 源码环境：`python.exe` 所在目录与 `sys.prefix` 在 CLR 的探测路径里，facade 能被解析到 → 成功
- 冻结环境：托管 dll 被放进 `_internal\`，这个目录不在 CLR 的默认探测路径，exe 旁也没有 `.config` 提供绑定重定向 → `LoadFrom` 成功但类型解析失败

错误信息里带的是**加载路径**，不是"类型不存在"，所以很容易误判成 DLL 有问题。

## 已排除的方向

- ❌ 漏打文件（`_internal` 里全在）
- ❌ DLL 被改写（哈希一致）
- ❌ "源码走 coreclr、exe 走 netfx"（两边都是 .NET Framework）
- ❌ 缺 `netstandard.dll`（补了没用）
- ❌ 缺 binding redirect（加了 `exe.config` 没用）

## 已实测无效的六种方案

| # | 做法 | 结果 |
|---|---|---|
| 1 | 把 `Python.Runtime.dll/.deps.json/.xml` 复制到 exe 根目录 | 无效，clr_loader 仍从 `_internal\pythonnet\runtime\` 加载 |
| 2 | 把 `netstandard.dll` 补到 `_internal\pythonnet\runtime\` | 无效，同样的 `Failed to resolve` |
| 3 | `PYTHONNET_RUNTIME=coreclr` | `import clr`、`import webview` 成功，但 `edgechromium` 报 `FileNotFoundException: System.Windows.Forms` |
| 4 | coreclr + `Python.Runtime.runtimeconfig.json` 指定 `Microsoft.WindowsDesktop.App 10.0.1` | 仍卡在 `System.Windows.Forms` |
| 5 | 给 exe 加 `JunkCleaner.exe.config`（v4.8 + bindingRedirect） | 无效 |
| 6 | 比对 DLL SHA256 | 一致，排除损坏 |

## 怎么判断你遇到的是这个问题

| 你看到的 | 说明 |
|---|---|
| 方框复选框 + 树形缩进 + 系统下拉框 | Tkinter 界面（回落了，即本问题） |
| 圆角卡片 + 彩色圆形图标 + 44px 大数字 | WebView2 界面（正常） |
| 日志有 `Failed to resolve Python.Runtime.Loader.Initialize` | 本问题 |
| 日志有「前端入口缺失」 | 打包漏了 `web/`，不是本问题 |
| 日志为空且是 Tk 界面 | `import webview` 直接失败，不是本问题 |
| 完全没有 `%LOCALAPPDATA%\JunkCleaner\data\` | 程序没跑到写日志那步 |

## 临时办法

想要 Web 界面，从源码运行：

```bat
python JunkCleaner.pyw
```

依赖：`pip install pywebview`（会带上 pythonnet / clr_loader）。源码环境下 WebView2 后端正常。

## 后续方向

1. **Fusion Log 定位**（首选）：打开 .NET 程序集绑定日志，看它到底在找哪个程序集、从哪个路径找、为什么没找到。前面的六种都是盲试，这是唯一能给确定答案的方法。
2. **换 Qt 后端**：`webview.start(gui="qt")` + PySide6，彻底绕开 pythonnet/CLR。代价是打包体积从 11 MB 涨到约 120 MB。
3. **原生 WebView2 壳**：C# WinForms + WebView2 做外壳，Python 作为子进程。彻底摆脱 pythonnet，但要改架构。
4. **接受现状**：exe 用 Tk，文档写明。功能完整，只是界面不同。
