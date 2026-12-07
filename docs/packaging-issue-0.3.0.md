# 0.3.0 故障：exe 显示 Tk 界面（已定位，非打包缺陷）

> **状态**：已定位并修复。**不是打包缺陷，是 Windows 的 Mark-of-the-Web（网络来源标记）。**
> **0.3.1 起程序启动时自动清除标记**，用户不需要再手动「解除锁定」。本文保留原始排查过程。
> **影响**：从 Release 下载 zip → 解压 → 双击 exe，可能打开 Tkinter 界面而不是 WebView2 界面。
> **不影响**：扫描、判定、删除、审计全部正常，数据与源码版一致。

## 一句话结论

浏览器下载的 zip 会给里面每个文件打上 `Zone.Identifier` 标记（Mark-of-the-Web）。解压时这个标记跟着文件走，于是 `Python.Runtime.dll` 被 .NET 当作"来自 Internet 的程序集"，加载后它的依赖 `netstandard` 解析不到，`clr_loader` 报 `Failed to resolve Python.Runtime.Loader.Initialize`，WebView2 后端起不来，程序按设计回落到 Tk。

**解除锁定就好，一行命令：**

```powershell
Get-ChildItem "<解压目录>\JunkCleaner" -Recurse -File | Unblock-File
```

或者图形界面：右键 zip → 属性 → 底部勾选「解除锁定」→ 确定，**然后再解压**。

## 怎么验证的

同一份 exe（SHA256 完全一致）、同一份 `_internal`（逐文件哈希一致），两个目录：

| 目录 | 文件带 `Zone.Identifier` | 结果 |
|---|---|---|
| `D:\JunkCleaner\JunkCleaner-0.3.0`（我本地拷贝的构建产物） | 否 | WebView2 起来，`msedgewebview2.exe` 子进程 1 个 + 5 个孙进程 |
| `<下载后解压的目录>` | 是（138 字节） | 回落 Tk，日志 3071 字节 |

把第二个目录 `Unblock-File` 之后**立刻正常**：子进程起来、日志零新增。

```powershell
# 复查有没有残留标记
Get-ChildItem "<目录>" -Recurse -File |
  ForEach-Object { Get-Item $_.FullName -Stream * } |
  Where-Object Stream -eq 'Zone.Identifier'
```

有任何输出，就是这个问题。

## 症状对照

| 你看到的 | 说明 |
|---|---|
| 方框复选框 + 树形缩进 + 系统下拉框 | Tkinter 界面（回落了） |
| 圆角卡片 + 彩色圆形图标 + 44px 大数字 | WebView2 界面（正常） |
| `%LOCALAPPDATA%\JunkCleaner\data\webui-error.log` 里有 `Failed to resolve Python.Runtime.Loader.Initialize` | 本文描述的问题 |

## 日志原文

```
File "webview\platforms\winforms.py", line 17, in <module>
  → import clr
      → pythonnet.load()
          → clr_loader/netfx.py line 47, in _get_callable
RuntimeError: Failed to resolve Python.Runtime.Loader.Initialize
from <解压目录>\_internal\pythonnet\runtime\Python.Runtime.dll
```

错误信息里带的是**加载路径**，不是"类型不存在"，所以很容易误判成 DLL 有问题。

## 为什么之前的排查走了弯路

之前有六种修补被逐一试过，全部无效：复制 `Python.Runtime.dll` 到 exe 根目录、补 `netstandard.dll` 到 runtime 目录、`PYTHONNET_RUNTIME=coreclr`、coreclr + `runtimeconfig.json`、加 `JunkCleaner.exe.config`、比对 DLL 哈希。

**方向错了**：文件本身没坏、没漏、没被改。触发条件是文件上的网络来源标记，不看内容看"来源"。所以只要标记还在，补什么文件都没用。

## 为什么会这样

.NET Framework 的 `Assembly.LoadFrom` 遇到带 `Zone.Identifier` 的程序集，会把它归入受限区域加载；解析它依赖的 `netstandard` 这类 facade 时，探测范围被限制在同一个区域内，GAC 里的那份不算。

源码环境没有这个标记（`pip install` 装的文件不带 MOTW），所以一切正常——这也是"源码好、exe 坏"的原因。

## 对发布流程的影响

- **zip 本身没问题**，不需要重新打包
- 用户侧的解法就是"解除锁定"或 `Unblock-File`
- 下一版可以让程序自己检查：启动时若发现 `_internal` 里的文件带 `Zone.Identifier`，直接提示"请右键压缩包 → 属性 → 解除锁定后重新解压"，而不是静默回落 Tk

## 顺带确认

- `_internal` 里 `junkcleaner\web`、`webview`、`pythonnet`、`clr_loader`、`Python.Runtime.dll` 全在
- `Python.Runtime.dll` 与源码副本 SHA256 一致
- 两个目录 1160 个文件逐字节一致（差异只有一个我自己测试生成的 `scan-check.json`）
