# JunkCleaner 技术手册

> 面向「接下来要继续改这个软件的人或 AI」。读完这份文档，你应该能直接动手改，不用再翻代码猜。
>
> 版本 **0.3.1** ｜ 35 个源文件 / 11,120 行 + 13 个测试文件 / 5,338 行（647 项断言）｜ Python 3.13 + WebView2
> 上一次大改：2026-12-05（v2 架构整改，见第 3 节）

---

## 0. 三十秒认识它

一个 Windows 垃圾清理工具。**扫描只读，删什么由用户勾，删了进回收站。**

全部设计都围绕一件事：不让程序自己决定删东西。

- 扫描阶段零写入
- 清理必须经过：用户勾选 → 前端确认层 → 后端二次校验
- 默认全部不勾选，切分类也不会自动全选
- 所有删除走 Windows 回收站（`SHFileOperationW` + `FOF_ALLOWUNDO`），只有 A 级缓存且用户显式打开「直接删除」时才绕过

界面是 HTML/CSS 跑在 WebView2 里（pywebview）；`pywebview` 挂了回落 Tkinter，两套界面跑同一套 core。

**本机实测**（不是估算）：扫到约 35 项 / 9.9 GB / 0.3~0.4 秒（临时目录一直在变，每次略有出入）。其中约 8.7 GB 是 `hiberfil.sys`、`pagefile.sys`、`swapfile.sys`——只报告不能删；真正能清的约 1 GB。

> 上一版手册写「39 个文件 / 17,791 行 / 本机 120~170 条 / 12~13 GB」。那三个数字分别是：把 `mock.json` 和 `scan-report.json` 当代码数、以及**照着别人机器的报告抄的**。这版全部按本机实测。

---

## 1. 跑起来

```bat
:: 开发副本（改代码在这里改）
cd C:\Users\<user>\Documents\deepseek-harness\default-workspace\junkcleaner
python JunkCleaner.pyw

:: 命令行
python cli.py scan --json scan-report.json
python cli.py show scan-report.json --simple
python cli.py clean scan-report.json --ids temp:0001 --dry-run

:: 打包好的 exe（最终用户用法，构建见第 10 节）
JunkCleaner.exe                     :: 双击起界面
JunkCleaner.exe scan --json out.json
JunkCleaner.exe rules

:: 测试（全部可独立跑）
python tests\test_core.py         :: 36 项，基线，不许改
python tests\test_probes.py       :: 36 项
python tests\test_executor.py     :: 126 项
python tests\test_tier.py         :: 111 项
python tests\test_contract.py     :: 126 项
python tests\test_tk.py           :: 112 项（会真建一个窗口再 destroy）
python tests\test_unblock.py      :: 6 项，网络来源标记清理
python tests\test_hidden_r1_*.py  :: 45 项，第一轮独立审查留下的对抗用例
python tests\test_hidden_r2_*.py  :: 49 项，第二轮（界面/部署）的对抗用例，真 Chromium + 真 Tk
python tests\acceptance_matrix.py :: 契约矩阵，形状+语义，退出码 0 才算过
```

三种运行形态，别混：

| 形态 | 怎么跑 | 界面 |
|---|---|---|
| 源码 | `python JunkCleaner.pyw` | WebView2（依赖已装好的 pywebview） |
| 安装副本 | `%LOCALAPPDATA%\Programs\JunkCleaner\JunkCleaner.pyw` | 同上 |
| 打包 exe | `JunkCleaner.exe`（必须和 `_internal\` 同目录） | WebView2，起不来回落 Tk |

开发副本与安装副本是两份拷贝，同步见第 10 节——**改代码只改开发副本**。

---

## 2. 架构总图

```
JunkCleaner.pyw（入口）
   ├─ 优先 webui.main() → WebView2 里跑 junkcleaner/web/index.html
   └─ 任何异常 → ui.app.main()（Tk），traceback 写 %LOCALAPPDATA%\JunkCleaner\data\webui-error.log
                     │
        ┌────────────┴─────────────┐
        │ Web：window.pywebview.api │   Tk：直接调 core
        │      → ui/api.py（9 方法）│
        └────────────┬─────────────┘
                     ▼
┌───────────────────────────────────────────────────────────┐
│ core/                                                     │
│   catalog.py   12 类垃圾的唯一元数据（label/safety/tier/模式/文案）
│   paths.py     路径与版本号唯一来源
│   scanner.py   驱动探针 + 安全裁决 + 体积测量 + ScanSession（可取消/带进度）
│   executor.py  二次校验 + 覆盖裁剪 + 超长路径拦截 + 删除 + T6 校验
│   whitelist.py 65 条硬保护规则（只许加，不许减）
│   recycle.py   SHFileOperationW 封装（IFileOperation 备选，默认关）
│   plain.py     tier 推导 + 人话查询（不存数据）
│   models.py    JunkItem / ScanReport / ActionResult
│   journal.py   SQLite 审计
│   util.py      路径规范化、体积统计、占用探测、长路径检查
└───────────────┬───────────────────────────────────────────┘
                ▼
┌───────────────────────────────────────────────────────────┐
│ probes/  12 个探针，每个只声明一张 Target 表               │
│ temp browser shader dumps logs devcache winupdate          │
│ windows_old installers bigfiles hiberfil recyclebin        │
└───────────────────────────────────────────────────────────┘
```

**三条铁律：**

1. 探针只能产出「候选」，能不能删由 `scanner` 裁决；裁决完还要在 `executor` 再验一遍。
2. 界面只负责展示和收集意图，不做任何安全判断，也算不出 tier。
3. 分类元数据只有 `core/catalog.py` 一份，谁想加字段就改那里，别在 UI 里再存一份。

---

## 3. v2 整改做了什么（为什么要这么设计）

0.2.0 的毛病不是代码量，是**同一件事有两个真相**：

| 现象 | 后果 |
|---|---|
| 探针 `roots()` 与 `collect()` 各自推导路径 | 4 个目标永远被白名单挡住，还有 junction 混在里面 |
| 探针声明 `safety`，`plain.INFO` 声明 `tier` | `logs` 那一类的 tier 从来没生效过；58 个条目显示的和标注的不一致 |
| 两套 UI 各写一遍分组/排序/文案 | 743 行 Tk + 966 行 JS 做同一件事，Web 版还少了直删和保留窗口 |
| `ROOT_DIR`/`DATA_DIR`/`DB_PATH` 四份，版本号两份 | 改一处忘三处；数据目录在程序目录里，同步脚本要绕 652 行 |
| 手册里的数字是编的 | 接手的人按错误基线判断问题 |

v2 的解法是**每个概念只留一个来源**：

| 概念 | 唯一来源 |
|---|---|
| 分类元数据（12 行） | `core/catalog.py` |
| 路径、版本号 | `junkcleaner/paths.py` |
| tier 推导 | `core/plain.py::tier_of()` |
| 保护规则 | `core/whitelist.py` |
| 删除结果状态 | `core/executor.py::ActionResult.status` |
| 扫描进度与取消 | `core/scanner.py::ScanSession` |

---

## 4. 数据模型

### JunkItem

```python
@dataclass
class JunkItem:
    id: str                 # "temp:0001"，前缀是探针 id
    path: str
    category: str
    category_label: str
    safety: str = "A"       # 来自 catalog，探针不许覆盖
    kind: str = "dir"       # dir / file / special
    size: int = 0
    files: int = 0
    mtime: float = 0.0
    delete_mode: str = "recycle"   # recycle / direct / truncate / manual
    allowed_roots: List[str]       # ★ 执行前要复验
    protected: bool = False
    protect_reason: str = ""
    protect_code: str = ""         # MANUAL / PROTECTED / OUT_OF_ROOT / REPARSE
    parent: str = ""               # 父目录条目的 path，UI 用来折叠
    locked: bool = False
    note: str = ""
    truncated: bool = False
```

派生属性：`selectable`（`not protected and delete_mode != "manual"`）、`display_name`、`safety_rank`。

> `exists` 字段在 v2 删掉了。它以前永远是 True（不存在的条目在扫描阶段就过滤了），留着只会让人以为存在一种"条目还在但被标不存在"的状态。

### tier 推导：全系统只有这一条

```
item.tier = "report"   if item.protected
          = "careful"  elif safety_rank(item.safety) > safety_rank(catalog.safety)
          = catalog.tier   其余
```

中间那行是**单向安全阀**：探针通过 `Target.safety` 只能把某一条声明得更保守，界面不许比它更乐观。

### ActionResult

`status` 只有五个值，语义不许合并：

| status | 含义 | 计数 |
|---|---|---|
| `planned` | dry-run 计划 | `planned_count` |
| `deleted` | 真删成功 | `deleted_count` |
| `skipped` | 本来能删，这次跳过（占用 / 被父项覆盖 / 近期修改） | `skipped_count` |
| `refused` | 策略拒绝（白名单 / 越界 / 过期 / 超长） | `refused_count` |
| `failed` | 真出错（IO / 回收站拒绝 / 未知错误码） | `failed_count` |

0.2.0 把 `refused` 并进 `failed`，用户一次全选会看到"失败 30 项"——其实一件错事没有。现在分开，且每条都带 `code`。

---

## 5. 核心链路

### 5.1 扫描

```
ScanSession.start()
  └─ 后台线程 scan(cancel=...)
       └─ build_items()
            ├─ 逐探针调 targets() → Candidate
            ├─ 标 protected（manual / 无授权根 / 白名单 / 出根 / 链接）
            ├─ 按规范化路径去重
            ├─ 线程池测量体积（8 线程，单目录预算 6s，40 万条上限）
            └─ 0 字节条目丢弃、占用探测
  └─ status(): {state, done, total, label, result}
```

**取消检查点**（契约里定死的三处）：探针循环开头、`measure_path` 每 2048 个条目、线程池每个任务开头。取消后 `state="cancelled"`，`result` 保留已扫到的部分，`notes` 追加「扫描被取消，结果不完整」。

`status()["result"]` **是 `ScanReport` 对象，不是 JSON**。api 层要靠它拿回 `allowed_roots`，压成 JSON 再反推是回不来的——反推出来的条目 `allowed_roots` 是空的，后面 `execute` 会一路 `OUT_OF_ROOT`。转 JSON 只发生在 `scan_status` 返回给 JS 的那一层。

### 5.2 执行

```
execute(items, options, journal, progress)
  ├─ 覆盖裁剪：A 是 B 的祖先且 A 会被整体处理 → B 标 skipped/COVERED_BY_PARENT
  ├─ 逐条 precheck，顺序固定：
  │    受保护 → manual → 授权根（字面 + 真实）→ 白名单 → 路径长度 →
  │    存在 → 保留窗口(RECENT) → 扫描后是否变过(CHANGED) → 占用 → 链接
  ├─ dry_run → planned，到此为止
  ├─ 超长路径拦截：目录里含 >260 字符后代 → refused/TOO_LONG
  └─ 真删：truncate 展开子项 / direct（仅 A 级）/ recycle
       └─ T6：前后各查一次回收站条目数，比对 deleted 数
```

**保留窗口（RECENT）**：`现在 - 文件 mtime < keep_recent_seconds` 就跳过。默认 900 秒（15 分钟），界面上可调 0–1440，0 = 不启用。只对文件生效——目录的 mtime 是"最近增删过子项"，忙的缓存目录永远算刚改过，拦住目录等于把"清空目录"废掉；目录内每条的新鲜度由 `_expand_truncate` 逐条把关。

**CHANGED**：扫描时记下的 size/mtime 与执行时对不上，说明扫描之后文件被换过，直接跳过。这条防的是"扫完过一会儿再点删除，删掉的其实是另一个文件"。

### 5.3 前后端桥接

10 个方法：`scan_start` / `scan_status` / `scan_cancel` / `scan`（兼容阻塞版）/ `dry_run` / `execute` / `get_rules` / `reveal` / `export` / `version`。

返回值全部 JSON 可序列化；异常一律 `{"ok": false, "code": "...", "error": "..."}`。

> `export` 是 Python 写盘，不是浏览器下载。`<a download>` 在 WebView2 里被静默拦掉、不抛异常，页面会以为导出成功——实测点了按钮 `~/Downloads` 里一个文件都没有。现在由 api 写 `%USERPROFILE%\Downloads\junkcleaner-<时间戳>.json`，返回真实路径，前端照路径显示。

> **`execute` 只能由前端在用户点「确认清理」后调用。** 这条是硬约束。

---

## 6. 安全模型

一条路径要能真的被删，必须同时过五关：

### 第一关：白名单（65 条）

三种粒度：`prefix`（目录及以下）、`exact`（仅本身）、`segment`（出现在任何位置都拦，如 `\node_modules\`）。

`\\?\` 长路径前缀在 `norm_path` 里剥掉——早先版本 `\\?\C:\Windows\System32\x.dll` 能绕过白名单，这个洞已堵。

**只许加，不许减，不许放宽。** 有人想为几个缓存目录松绑，答案是不松；从探针侧把那些目标删掉。

### 第二关：授权根

每个探针的 `roots()` 由 `targets()` 自动派生，探针不许自己重写（子类写 `def roots` 会直接 `TypeError`）。`scanner` 校验 `item.path` 必须落在其中。

**而且要比两次**：字面路径在根内、`real_norm_path` 解析出来的真实路径也必须在根内（根本身也取真实路径）。`allowed\link` 指向 `outside` 时，字面路径看着在根里，真实路径在外面——只比一次字面路径，这条边界就是漏的。这是 R1 审出来的 P0。

### 第三关：执行前复验

`executor.precheck()` 不信任扫描阶段的结论，白名单与授权根重算一遍。

### 第四关：占用与链接

- `is_locked()` 用 `CreateFileW(DELETE, share=全共享)` 探测：只有共享冲突才算占用。
  > 0.2.0 用的是 `access=0, share=0`，那个调用不参与共享冲突检查，文件被独占也返回 False——所以"占用中"标记从来没准过。
- `is_reparse_point()` 识别 junction / 符号链接，不递归、不进删除列表。

### 第五关：超长路径（v2 新增）

**目录本身不长、里面藏着 >260 字符的后代时，`SHFileOperationW` 会返回成功，但内容进不了回收站——实测是永久删除。** T6 校验抓到的原话是 `delta 3 / recycled 4 / ok False`：界面说已处理，实际一个进了回收站、三个没了。

所以执行前必须调一次 `has_long_descendant(path, budget_seconds=2.0)`：

- 找到 → `refused / TOO_LONG`，告诉用户"进去会变永久删除，请手动处理"
- 预算用尽没找到 → 放行，但在结果里注明"未完整检查"
- dry-run 也查

宁可错拒，不能错删。

---

## 7. 探针系统

### 加一类垃圾

```python
# junkcleaner/probes/my_probe.py
from .base import Probe, Target

class MyProbe(Probe):
    id = "mine"
    description = "一句话说明"          # 只给开发者看，不进 UI

    def targets(self):
        return (
            Target(path=r"C:\Users\Me\AppData\Local\MineCache", note="说明文字"),
            # 要单条更保守就写 safety="B"；不许比 catalog 更激进
        )
```

三步：新建类 → `probes/__init__.py` 的 `PROBE_CLASSES` 加一行 → `core/catalog.py` 加一行元数据。

`roots()` 不用写，基类从 `targets()` 派生；`collect()` 也不用写，基类会遍历 targets、跳过不存在与链接、跳过 0 字节。

`load_probes(validate=True)` 会做加载期自检，三类问题直接报：目标必然命中白名单、目标是 reparse point、探针类上的 safety/label 与 catalog 不一致。

### 现有 12 个

| id | 名称 | safety | tier | 模式 | 说明 |
|---|---|---|---|---|---|
| temp | 临时文件 | A | safe | recycle + truncate | 子项只列 ≥5 MiB 的，最多 40 个 |
| browser | 浏览器缓存 | A | safe | recycle | 只碰缓存目录，不碰书签/密码/历史 |
| shader | 着色器缓存 | A | safe | recycle | D3D/NVIDIA/AMD/Intel/UE |
| dumps | 崩溃转储 | A | safe | recycle | |
| logs | 系统日志与诊断 | B | careful | recycle | 同目录 >20 个文件合并成一条 |
| devcache | 开发缓存 | B | rebuild | recycle | |
| winupdate | Windows 更新残留 | C | careful | recycle | |
| windows_old | 旧系统备份 | C | careful | recycle | |
| installers | 旧安装包 | B | careful | recycle | 只扫 Downloads（Desktop 被白名单挡，扫了也是废行） |
| bigfiles | 大文件 | C | careful | recycle | 默认关闭 |
| hiberfil | 系统保留文件 | C | report | manual | 只报告 |
| recyclebin | 回收站 | C | report | manual | 只报告 |

---

## 8. 界面层

| | Web（默认） | Tk（fallback） |
|---|---|---|
| 入口 | `ui/webui.py` | `ui/app.py` |
| 何时用 | pywebview 可用 + index.html 存在 | 上面任一不满足，或运行期抛异常 |
| 扫描 | `scan_start` + 250ms 轮询 `scan_status` | `ScanSession` + 120ms `after` 轮询 |
| 取消 | 「取消」按钮 | 「取消扫描」按钮 |

**两套界面能力对等**：过滤、条目详情、在资源管理器定位、导出清单、保留窗口、直接删除开关、失败/拒绝/跳过分开显示、扫描进度与取消。

Web 侧的 15 个元素和视觉规范见 `junkcleaner/web/CONTRACT.md`。

### 视觉规范

| 用途 | 值 |
|---|---|
| 页面底 / 分区底 | `#FFFFFF` / `#FAFAFA` |
| 主文字 / 次文字 | `#262626` / `#8E8E8E` |
| 强调蓝 | `#0095F6` |
| 四档 tier | safe `#00C853` / rebuild `#FF9500` / careful `#ED4956` / report `#8E8E8E` |
| 卡片 / 按钮圆角 | 16px / 8px（胶囊 999px） |
| 大数字 | 52px，字距 -2px |
| 内容区 | `min(1040px, 100% - 64px)`，两列断点 1000px |

动效全部包在 `@media (prefers-reduced-motion: no-preference)`；`reduce` 分支保留轻量反馈。本机系统动画是关的（`MinAnimate=0`），实际跑 reduce 分支。

---

## 9. 审计

`%LOCALAPPDATA%\JunkCleaner\data\journal.db`，两张表：`runs` / `actions`。

- `actions` 存每条的状态、`code`、体积、模式、错误
- `runs` 存整次清理的 `verification`（前后回收站条目数差值的 JSON）
- `dry_run` 也写库（`status=planned`），能追溯"用户预览了什么"

**记账失败不影响结果返回**：`record_actions` / `finish_run` 各自包了 try/except，写不进去就在 `report.notes` 里记一条"审计写入失败"，删除结果照常返回。0.3.0 之前这里会直接抛异常，api 兜成 `INTERNAL`，用户看到"清理失败"——但文件已经删了。

---

## 10. 部署与打包

### 10.1 数据与程序分家

```
程序：%LOCALAPPDATA%\Programs\JunkCleaner\        源码副本
    或 <任意目录>\JunkCleaner\                    打包产物
数据：%LOCALAPPDATA%\JunkCleaner\data\           journal.db、webui-error.log、迁移标记
```

数据目录不在程序目录里，所以程序目录可以整个只读、可以整个替换，同步脚本也不用再躲 `journal.db`——它从 652 行降到了 150 行。

### 10.2 源码副本：同步到安装目录

```powershell
# 默认 dry-run，只打印计划
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1
# 真同步
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\sync-to-install.ps1 -Force
```

白名单逐文件复制（35 个文件）→ 复制前 `compileall` 语法检查 → 复制后逐文件 SHA256 比对 → 不一致退 5。不删任何东西，没有 `/MIR`、没有 `/PURGE`。

排除：`__pycache__`、`data/`、`tests/`、`docs/`、`junkcleaner/dev/`、`junkcleaner/web/_shots/`、`web/` 根下的预览 PNG。

### 10.3 打包成 exe

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-exe.ps1 -OneDir
```

流程：清 `build\pyinstaller-*` → `compileall`（pyc 写 `build\pycache`）→ PyInstaller → 产物落 `dist\JunkCleaner\` → 打印体积与 SHA256。

产物结构（**onedir，不是单文件**）：

```
dist\JunkCleaner\
├─ JunkCleaner.exe        11.1 MB
└─ _internal\             约 80 MB，运行库 + 前端 + pythonnet
   ├─ junkcleaner\web\    index.html / app.js / styles.css / motion.css
   ├─ pythonnet\runtime\  Python.Runtime.dll
   └─ webview\lib\        WebView2Loader.dll
```

**`_internal` 必须和 exe 待在一起**，不能只拷 exe。

为什么不是单文件：onefile 每次启动要把 43 MB 解到 `%TEMP%`，在部分机器上建临时目录直接失败（`Could not create temporary directory!`），而且失败发生在我们的代码之前，兜底兜不住。onedir 不解包，冷启动 0.74 秒到窗口。

### 10.4 下载来的包有个坑：Mark-of-the-Web

浏览器下载的 zip，里面**每个文件**都会带 `Zone.Identifier` 标记。解压后标记跟着走，.NET 会把 `Python.Runtime.dll` 当成"来自 Internet 的程序集"，它依赖的 `netstandard` 解析不到 → WebView2 起不来 → 回落 Tk。

0.3.1 起程序启动时自己清（`paths.strip_mark_of_the_web()`，2 秒预算，删不掉也不拦启动）。手动排查：

```powershell
Get-ChildItem "<目录>" -Recurse -File | ForEach-Object { Get-Item $_.FullName -Stream * } |
  Where-Object Stream -eq 'Zone.Identifier'      # 有输出就是带标记
Get-ChildItem "<目录>" -Recurse -File | Unblock-File   # 手动清除
```

完整排查记录：`docs/packaging-issue-0.3.0.md`。

---

## 11. 已知问题与技术债

| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| T1 | 指向 junction 的目标要显式写 `resolve=True` 才会被收 | 忘了写就被 `target_ok()` 筛掉，界面里凭空少一类（本机 pip 缓存踩过） | 新增这类目标时顺手标上；`validate()` 会报出来 |
| T2 | 离线预览的保护规则是快照 | whitelist 改了要重跑 `tools/gen_mock_rules.py` | 已有测试盯着漂移，跑脚本即可 |
| T3 | `logs` 超 20 个就整目录进回收站 | 粒度粗，但可还原 | 可接受 |
| T4 | `bigfiles` 只扫非白名单目录 | Documents/Desktop 里的大文件看不到 | 要看得加"仅报告"探针类型，不能靠放宽白名单 |
| T5 | `IFileOperation` 默认关 | 长路径批量删除仍是 SHFileOperation | 决策记录在 `recycle.py` 顶部；`cli.py clean --io` 可显式启用 |
| T6 | Tk 专家模式的级别文案少了中点（「A 安全缓存」vs「A · 安全缓存」） | 纯观感 | 要补就在 catalog 层加展示格式 |
| T7 | `mock.json` 与真实结构一致但内容是编的 | 离线预览数字对不上真机 | 只用于调试，别当数据源 |
| T8 | 没有代码签名、没有安装包 | 分发会被 SmartScreen 拦一下（未签名）；安装包推迟到下一版本 | Inno Setup 出一条 `setup.exe`，能建快捷方式、写卸载项 |
| T9 | 测试会把 fixture 送进真实回收站 | 反复跑会累积条目 | 可接受；想要干净就给测试加 `--no-recycle` 开关 |
| T10 | 单文件 exe 不可用 | onefile 解包到 `%TEMP%` 会在部分机器上失败，且失败早于我们的代码 | 保持 onedir；真要单文件得换自解压方案 |

---

## 12. 修改禁区

1. `executor.precheck` 的六项检查——只许加强，不许减少或调换顺序
2. `whitelist` 的 65 条规则——只能加，不能删、不能放宽
3. 「扫描 → 用户勾选 → 确认层 → 执行」——中间任何一步不许自动跳过
4. `api.execute` 的调用时机——只能来自用户点击
5. `recycle` 的默认模式——默认必须走回收站
6. `ui/app.py`——Tk 是 fallback，删了用户遇到 WebView2 问题时就没界面了
7. `catalog.py` 的 tier 公式——单向安全阀不能去掉

---

## 13. 测试与验收

| 文件 | 项数 | 管什么 |
|---|---:|---|
| `test_core.py` | 36 | 基线：工具函数、白名单、precheck、fixture 真删、选择模型、人话分档 |
| `test_probes.py` | 36 | Target 表、roots 派生、阈值、聚合、取消、validate |
| `test_executor.py` | 126 | 分账、覆盖裁剪、TOO_LONG、RECENT、CHANGED、T6、junction、审计失败、线程本地 codes、fixture 真删 |
| `test_tier.py` | 111 | catalog 12 行、tier 公式、版本号、selectable |
| `test_contract.py` | 126 | api 十方法、字段形状、错误码、reveal 边界、export 落盘、会话、SCANNING 闸门 |
| `test_tk.py` | 112 | 控件存在、空态禁用、假报告渲染、体积去重、建库失败不卡死、生命周期 |
| `test_unblock.py` | 6 | 网络来源标记：写入、清除、文件仍在、重复调用安全、目录不存在不抛 |
| `test_hidden_r1_*.py` | 45 | 第一轮审查写的对抗用例：junction 越界、父子重复计数、审计失败、保留窗口、CLI 退出码 |
| `test_hidden_r2_*.py` | 49 | 第二轮审查：真 Chromium 跑 XSS/确认链/预览参数对齐，真 Tk 跑体积口径/建库失败 |
| `acceptance_matrix.py` | — | 契约矩阵：方法表 / 字段 / protect_code |

改完必做：`compileall` → 上面十二个测试 → `acceptance_matrix` → 起一次窗口（Web 和 Tk 各一次）。改了打包相关的，再加一次：解压 `dist\JunkCleaner` 双击确认界面是 WebView2。

---

## 14. 踩过的坑

| 坑 | 现象 | 结论 |
|---|---|---|
| 长路径子孙 | 文件夹里藏着 >260 字符路径时，`SHFileOperation` 返回成功但**永久删除** | 执行前 `has_long_descendant` 拒绝，dry-run 也查 |
| 占用探测是假的 | `CreateFileW(access=0, share=0)` 不参与共享冲突检查 | 必须申请 DELETE 权限 |
| 父项与子项同时选中 | 父项先删，子项后到报"路径已不存在"，被算成失败 | 覆盖裁剪 + refused/failed 分账 |
| 探针两套路径推导 | 4 个目标永远被白名单挡住，只显示灰条 | 一个 `targets()`，roots 派生 |
| 两份 tier 声明 | `logs` 那类的 tier 从来没生效 | 只留 catalog 一份 |
| 批量删除遇到占用 | 报「失败 381 项」，实际只是几个文件被占 | 批量失败要逐个重试，占用算 skipped |
| `pythonw` 静默失败 | 双击没反应，连报错都没有 | `.pyw` 里所有 print 要包 `if sys.stdout is not None` |
| DPI 缩放 | 布局溢出，底部按钮被挤出窗口 | 启动时 `SetProcessDpiAwarenessContext(-4)`，布局用 grid 不用 pack |
| 图标放项目目录 | 桌面显示白纸图标 | 图标必须放 `%LOCALAPPDATA%\JunkCleaner\` |
| PowerShell 5.1 中文 | `.ps1` 里的中文按 GBK 解码报语法错 | 脚本存 UTF-8 **带 BOM** |
| 下载的 exe 打开是旧界面 | `Zone.Identifier` 让 .NET 把 `Python.Runtime.dll` 当 Internet 程序集，依赖解析失败，WebView2 起不来 | 0.3.1 起启动时自动清；手动排查见 `docs/packaging-issue-0.3.0.md` |
| 单文件 exe 起不来 | `Could not create temporary directory!`，失败早于我们的代码，兜底兜不住 | 用 onedir；别在 `%TEMP%` 上赌 |
| 版本号两处 | exe 属性还是旧号，因为 `packaging/version_info.txt` 是第二个来源 | 改版本要同时改 `__init__.py` 和 `version_info.txt` |

---

## 15. 下一步

1. **扫描结果稳定 id**（现在 `temp:0042` 重扫后指向不同对象，只能用一次）
2. **`verification` 落库**（T1）
3. **首次使用引导**：三句话说明"只读扫描 / 你来勾 / 进回收站"
4. **周报卡片**：journal 里已经有权据
5. **打包 exe**（T8）

---

## 附录：关键常量

```
版本            0.3.0
分类            12 类（core/catalog.py）
探针            12 个
白名单          65 条
Api 方法        10 个：scan_start scan_status scan_cancel scan
                  dry_run execute get_rules reveal export version
风险档位        safe / rebuild / careful / report
ActionResult    planned / deleted / skipped / failed / refused
删除模式        recycle / direct / truncate / manual
扫描预算        单目录 6s、40 万条上限、8 线程；取消每 2048 条查一次
超长路径        执行前预算 2s 检查，找到即拒
```
