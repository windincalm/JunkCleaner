# JunkCleaner

Windows 垃圾扫描与清理。**扫描只读，删什么由你勾，默认进回收站。**

界面用 HTML/CSS 写在 WebView2 里跑（对标 Instagram 的排版与配色），Python 侧只负责扫描与执行。
`JunkCleaner.pyw` 启动时优先用 Web UI；pywebview 没装、WebView2 挂了或页面缺失时，自动回落到原来的 Tkinter 界面，功能完全一致。

```
JunkCleaner.pyw
  ├─ 正常：junkcleaner/ui/webui.py → web/index.html（WebView2）
  └─ 回退：junkcleaner/ui/app.py（Tkinter）
```

桥接层 `ui/api.py` 暴露 9 个方法：`scan_start / scan_status / scan_cancel / scan / dry_run / execute / get_rules / reveal / version`（扫描可取消、可看进度）。
接口契约见 [junkcleaner/web/CONTRACT.md](junkcleaner/web/CONTRACT.md)。

![简单模式](shot-simple.png)

本机实测：**约 194 项、约 12.0 GB、扫描 0.75 秒**（只读扫描，不删任何东西；数字随机器变化）。

## 两种模式

| 模式 | 给谁用 | 看到什么 |
|---|---|---|
| **简单模式**（默认） | 不想研究细节的人 | 只列「删了不会影响系统和你的文件」的项，每一类用人话写清"删了会怎样" |
| **专家模式** | 想看全部细节的人 | 全部条目、A/B/C 级别、原始路径与说明、受保护项、占用状态 |

「帮我勾上全部零风险项」只是**替你打勾**，之后仍要经过确认框逐条列出来，点取消就什么都不发生。

## 三条铁律

1. **扫描不写盘**：只读文件名、大小、修改时间。
2. **没有一键清理**：只处理你亲手勾选的条目；一个都没勾时按钮是灰的。
3. **默认可还原**：删除走回收站；「直接删除」默认关闭，且只对 A 级缓存生效。

## 什么算「零风险」

四条全满足：A 级缓存类（临时文件 / 浏览器缓存 / 着色器缓存 / 崩溃转储 / 系统日志）、不在保护名单、路径在探针授权根内、当前未被占用。执行时被占用的会自动跳过，不会删。

判定在 [plain.py](junkcleaner/core/plain.py)，白名单在 [whitelist.py](junkcleaner/core/whitelist.py)，都可读。

## 用法

```bat
启动.bat                      :: 启动"本文件所在目录"里的副本
python JunkCleaner.pyw        :: 直接跑
```

`启动.bat` 不认固定安装路径，它开的就是自己身边的 `JunkCleaner.pyw`：放在开发目录就是开发副本（改代码立刻生效），被同步到安装目录就是安装副本。

命令行：

```bat
python cli.py scan --json scan-report.json      :: 只读扫描
python cli.py show scan-report.json --simple    :: 简单模式清单
python cli.py show scan-report.json --verbose   :: 全部条目
python cli.py clean report.json --ids temp:0042 --dry-run
python cli.py clean report.json --ids temp:0042 --no-dry-run --yes
python cli.py rules                             :: 看保护规则
```

`clean` 不带 `--ids` 一条不动；不带 `--yes` 自动降级为 dry-run。

## 部署与同步

只有一份代码：**开发副本就是这个目录**，安装目录 `%LOCALAPPDATA%\Programs\JunkCleaner` 是它的发布副本。改完代码跑一次 [scripts/sync-to-install.ps1](scripts/sync-to-install.ps1)，不要手工复制文件。

```powershell
# 干跑：只打印计划，不写、不覆盖、不删（不带 -Force 时就是干跑）
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1

# 确认计划没问题，再真同步
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1 -Force
```

- **白名单同步**：`JunkCleaner.pyw`、`cli.py`、`README.md`、`启动.bat`、`scripts\make_icon.py`、`junkcleaner\**`、`assets\**`。排除项按规则走，不点名文件：`__pycache__` / `*.pyc`、`junkcleaner\dev\`（mock 数据）、`junkcleaner\web\_shots\`（验收截图）、`junkcleaner\web\` 根下的预览 PNG；另外 `data\`、`tests\`、`docs\`、根目录的开发产物（`shot-*.png`、`scan-report.json`、`*.bak`）一律不过去。
- 干跑不跑 compileall、不写盘、不删任何东西；只有 `-Force` 才先跑 `python -m compileall`（pyc 写 `%TEMP%` 临时目录），不过就退出 3。
- 写之后逐文件 SHA256 比对，不一致退出 5。
- 脚本里没有 `robocopy /MIR`、没有 `/PURGE`，安装目录里不存在删除路径：只会新增和覆盖，清单外的文件原样留着。`-Force` 唯一删的是它自己刚建的 `%TEMP%\jc-syntax-<guid>`。
- 退出码：0 成功 / 2 缺目录或源文件 / 3 语法检查失败 / 4 复制失败 / 5 哈希不一致。

**数据不在程序目录**：`journal.db` 和 `webui-error.log` 都落在 `%LOCALAPPDATA%\JunkCleaner\data`，路径只由 [junkcleaner/paths.py](junkcleaner/paths.py) 决定（`LOCALAPPDATA` 不可用时才回落 `<程序目录>\data`）。所以同步脚本不用再绕开 journal.db，两份副本也不会互相盖掉审计日志。

旧版本把库放在程序目录。第一次用新版本启动时，如果新位置还没有 `journal.db`、旧位置 `<程序目录>\data\journal.db` 在，会复制一次并写 `migrated-from-legacy.txt`；之后只认新位置。

## 快捷方式 / 图标

```powershell
powershell -ExecutionPolicy Bypass -File scripts\make_shortcut.ps1   # 重建桌面 + 任务栏快捷方式（开发机工具，不同步）
python scripts\make_icon.py                                          # 重画图标
```

图标副本放 `%LOCALAPPDATA%\JunkCleaner\junkcleaner.ico`——实测本工作区路径下资源管理器解析 `IconLocation` 会失败、退回白纸图标。

## 目录

```
junkcleaner/
├─ JunkCleaner.pyw        界面入口（优先 Web UI，异常回落 Tk）
├─ cli.py                 命令行
├─ 启动.bat               启动本目录的副本
├─ assets/junkcleaner.ico
├─ junkcleaner/
│  ├─ paths.py            路径与版本号的唯一来源
│  ├─ core/  catalog util models whitelist plain scanner executor recycle journal
│  ├─ probes/ temp browsers shader dumps logs devcache winupdate windows_old installers bigfiles
│  └─ ui/    api webui app selection
├─ packaging/ JunkCleaner.spec version_info.txt
├─ scripts/  build-exe.ps1 sync-to-install.ps1 make_icon.py make_shortcut.ps1 demo_shot.py
└─ docs/     CONTRACT-v2.md
```

数据不在上面这棵树里：`%LOCALAPPDATA%\JunkCleaner\data\`（`journal.db`、`webui-error.log`、迁移标记）。程序目录因此可以整个只读、整份覆盖同步。

## 打包

PyInstaller 6.22.3，spec 在 [packaging/JunkCleaner.spec](packaging/JunkCleaner.spec)，一条命令出包：

```powershell
# 目录模式（当前交付形态）：dist\JunkCleaner\JunkCleaner.exe
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -OneDir

# 单文件模式：dist\JunkCleaner.exe
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1

# 控制台版，只在 cmd 里排错用：dist\JunkCleaner-console.exe
powershell -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -Console
```

脚本固定五步：清 `build\pyinstaller-*` 和目标产物 → `compileall` 语法检查（pyc 写 `build\pycache`，不落源码目录）→ PyInstaller → 复制到 `dist\` → 打印体积、SHA256、耗时。退出码：0 成功 / 2 缺文件 / 3 语法检查失败 / 4 PyInstaller 失败 / 5 产物缺失。

### 为什么交付目录版（onedir）

| 形态 | 体积 | 冷启动到窗口 | 结果 |
|---|---|---|---|
| onefile | 43.4 MB | 2.26 秒（TEMP 可写时） | 每次启动都要往 `%TEMP%` 解 45 MB；TEMP 被重定向或收紧的机器上 bootloader 直接失败，0.02 秒退出 |
| **onedir** | exe 11.1 MB / 整目录 91.8 MB | **0.83 秒** | 不解包，pythonnet 的 `Python.Runtime.dll` 和 WebView2Loader 原地加载 |

onefile 失败时控制台只有一行 `[PYI-xxxx:ERROR] Could not create temporary directory!`，外加 PyInstaller 的英文模态框。onedir 绕开整个临时解包环节，启动快一倍多，也少一层被杀软当自解压壳误报的理由——所以默认交付目录版，`dist\JunkCleaner\` 整个文件夹一起分发，双击里面的 `JunkCleaner.exe`。

### 产物

```
dist\JunkCleaner\
├─ JunkCleaner.exe        11.1 MB，版本信息 0.3.0（公司名留空）
└─ _internal\             其余约 80 MB：Python 运行时、webview/lib、pythonnet/runtime、web 前端
```

窗口和 CLI 是同一个 exe：带参数走 `cli.main`（不开窗口），不带参数才起界面。

```powershell
.\dist\JunkCleaner\JunkCleaner.exe rules
.\dist\JunkCleaner\JunkCleaner.exe scan --json scan-report.json
```

打进去的东西：`junkcleaner/web/**`（缺了就是白屏，入口会自检并报错）、`assets/junkcleaner.ico`、`junkcleaner` 全部代码、pywebview 的 `lib/` 与 `js/`（走它自带的 hook）、pythonnet + clr_loader 整包。

### 已知限制

- **下载的 exe 打开是 Tk 界面**：Windows 给下载文件打了 Mark-of-the-Web，.NET 无法解析 `Python.Runtime` 的依赖，Web 后端起不来。解压后跑 `Get-ChildItem <目录> -Recurse -File | Unblock-File` 即可。详见 [docs/packaging-issue-0.3.0.md](docs/packaging-issue-0.3.0.md)
- 目标机要有 **WebView2 Runtime**（Win11 自带，Win10 可能没有）。缺了自动回落 Tk 界面，功能不变。
- pythonnet 走 .NET Framework（Win10/11 自带），不需要装 .NET Core。
- 窗口版是 `--noconsole`：CLI 输出接不回父控制台时写 `%LOCALAPPDATA%\JunkCleaner\data\cli-console.log`，退出码照常返回；异常只进 `webui-error.log`，不弹 PyInstaller 的英文模态框。
- 未签名的 exe 首次运行可能被 SmartScreen 或杀软拦一次。onefile 的自解压壳更容易被误报，这也是选 onedir 的原因之一。
- 数据不随程序走：仍是 `%LOCALAPPDATA%\JunkCleaner\data`，打包产物里不带 `data\`。
- 冻结后 `paths.PKG_ROOT` 指向解包目录、`APP_ROOT` 指向 exe 所在目录；`paths.require_web_assets()` 启动时确认 `index.html` 在，不在就记日志并回落 Tk，不会给用户一片白屏。

## 明确不做

不碰注册表、不跑 DISM/ResetBase、不清空回收站、不删还原点、不常驻、不联网。这些只报告大小和处置建议。
