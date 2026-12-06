# JunkCleaner 架构整改 v2 ｜ R1 第二轮 findings（Web / Tk / 部署 / 入口）

> 审查范围：`junkcleaner/web/**`（app.js / index.html / styles.css / motion.css）、
> `junkcleaner/ui/app.py`、`junkcleaner/ui/webui.py`、`scripts/sync-to-install.ps1`、
> `JunkCleaner.pyw`、`README.md`
> 首轮快照：2026-12-05 20:15；复验：20:30（本文件里的行号是复验后的）
> 上一轮：`findings.md`（core/probes/api/cli，1×P0 + 5×P1，已修）
> 只写 P0/P1；P2 不列。

## 复验结果

| # | 条目 | 状态 | 复验用例 |
|---|---|---|---|
| P1-1 | Web 预览不带保留窗口/直删 | **已修，转绿** | `test_hidden_r2_web.py` 的 4 条 + 真 executor 下游用例 |
| P1-2 | Tk 合计父子双计 | **已修，转绿** | `test_hidden_r2_ui.py` 的 4 条 |
| P1-3 | Tk 建库失败卡「处理中…」 | **语义按 20:23 指令改，断言也改了，转绿** | `test_hidden_r2_ui.py` 的 6 条（见下） |
| P1-4 | 干跑仍写盘并递归删目录 | **已修，转绿** | 命令：干跑现在打印「语法检查：干跑跳过」 |

```bat
python tests\test_hidden_r2_web.py    :: 通过 31 / 失败 0
python tests\test_hidden_r2_ui.py     :: 通过 18 / 失败 0
```

P0：**0 条**。

`test_hidden_r2_web.py` 把 `junkcleaner/web/` 复制到 `%TEMP%`，前面插一段假 `window.pywebview.api`，
用无头 Edge + CDP 驱动真页面。`test_hidden_r2_ui.py` 真建 Tk 窗口但不 `mainloop()`，弹窗全换记录器。
落盘只发生在 `%TEMP%\jc-r1b-*`；没有改产品代码、没碰安装目录、没 commit。

---

## P1-1 ｜ Web「预览」不带保留窗口和直删开关（已修）

- 原位置：`app.js` 的 `preview()` 只发 `{ids}`；`api.py` 的 `_keep_seconds` 缺省 15 分钟。
- 原现象：页面把保留窗口改成 0、打开直删，预览按后端默认值算，一个 5 分钟前改过的文件
  预览给 `skipped / RECENT`「计划处理 0 项」，确认层写「将处理 1 项」，点下去真删。
- 现在：`app.js:1373 dryRunPayload()` 是唯一出口，`preview()`（`:1591`）和 `openConfirm()`（`:1395`）
  都走它，`{ids, direct, keep_minutes}` 一个不落；确认层在弹出来之前先跑一遍 dry_run，预览就是确认。
- 复验证据：
  ```
  dry_run={"ids":["temp:0001"],"direct":true,"keep_minutes":0}
  execute={"ids":["temp:0001"],"direct":true,"keep_minutes":0}
  同参数下：预览 planned=1 / 执行 deleted=1
  ```

## P1-2 ｜ Tk 的合计父子各加一遍（已修）

- 原位置：`ui/app.py` 的 `_refresh_footer` / `_cat_text` / `_on_scan_done` 直接裸 sum；
  根在 `core/models.py` 的 `ScanReport.total_size`。
- 原现象：temp 根下 6 MiB 文件 → 父项（truncate）+ 子项各一条，Tk 说 12.0 MB，Web 说 6.00 MB。
- 现在：`models.py:95 total_size` 与 Tk 三处展示统一到顶层去重口径。
- 复验证据（`test_hidden_r2_ui.py`）：
  ```
  footer='已勾选 0 项 / 0 B ｜ 清单共 2 项 / 6.00 MB'
  cat   ='☐ 临时文件 （2 项 · 6.00 MB）'
  report.total_size=6291456 api=6291456 disk=6291456
  simple footer='… 可放心清 2 项 / 6.00 MB'
  ```

## P1-3 ｜ Tk 建库失败：从「卡死」到「不记账照跑」（语义已按指令改，我的断言也改了）

- 位置：`ui/app.py:904 _clean()`、`:920 journal = self._open_journal()`、`:924 if journal is None`、`:937 _open_journal()`
- 冲突点：我 20:20 写的三条断言假设「建库失败 = 这次清理作废」，要求 `_clean()` 回来时
  `busy=False`、按钮可用。20:23 的指令是「记账失败不阻断业务」——清理必须照跑，那 `busy`
  就得保持到 `clean_done`，否则清理期间用户能再点清理或扫描，变成并发执行。指令优先，断言改了。
- 现在的实现（复验确认）：`_open_journal()` 失败 → 返回 None、复位一次按钮、弹「审计库不可用」、
  状态栏写「本次清理不记账，但会照常执行」→ `_clean()` 重新置 `busy=True` 继续跑 →
  `_on_clean_done` 复位 busy / 按钮。
- 复验证据（`test_hidden_r2_ui.py` 的 `[建库失败：不阻断清理，busy 保持到 clean_done]`，6 条全绿）：
  ```
  raised=None busy=True btn=disabled/'处理中…'
  status='正在处理 1 项（审计库不可用，本次不记账）…'
  popups=['审计库不可用']
  结果对话框='处理完成 … 审计库不可用（OSError），本次未记账'
  clean_done 后：busy=False / btn=normal / _start_scan 能起来（scan_session 非 None）
  ```
- 剩下没有边角：`_journal_note` 在 `_open_journal()` 成功分支（`app.py:954`）会清空，
  所以下一次成功的清理不会带着"未记账"；只有本次真的没记账时才写进结果对话框。

## P1-4 ｜ 同步脚本「干跑」仍写盘（已修）

- 原位置：`scripts/sync-to-install.ps1:55 Test-Syntax` 在 `if ($isDryRun)` 之前无条件执行，
  收尾 `Directory.Delete($cache,$true)`；和脚本头「默认干跑，只打印计划」、README:79「没有递归删除」冲突。
- 现在：`ps1:95` 起是 `if ($isDryRun) { 跳过 } else { Test-Syntax }`。
- 复验证据：
  ```
  干跑：[1/4] 语法检查：干跑跳过（-Force 时才跑 compileall），本次不写盘
        [4/4] 结束，退出码 0；安装目录 entries=0
  -Force：[1/4] 语法检查（compileall）→ [OK] 通过 → 35 个文件逐字节一致
  ```

---

## 已证实并修复：Web 导出在 WebView2 里被静默拦（上一轮留的悬案）

- 上一轮只到「`<a download>` 被拦时不会抛异常，代码只会走到『已导出』toast」这一步，没在真机验证。
- lead 实测：WebView2 确实静默拦下载 → 现在改成 `callApi('export', { payload })`（`app.js:1657`）
  由 Python 落盘（`api.py:607 export()`：先写 `%USERPROFILE%\Downloads`，不存在/写不进再退到
  `%LOCALAPPDATA%\JunkCleaner\data`，超过 20 MiB 拒写）。实测落到
  `~/Downloads/junkcleaner-20261205-202627.json`，56 KB，`source: live`。
- 结论：这条从"未验证"转"已证实 + 已修复"，我这轮不复述为新 finding。

---

# 核查后判定「不是 bug」的四条（附证据）

1. **Web 的 XSS 面是干净的**。`esc()` 覆盖了所有进 `innerHTML` 的字段。证据：把
   `item.name / path / category_label / note / protect_reason / protect_code / mode_label`、
   `cat.label / short / what / impact / tier_label`、`errors[].label|error`、`notes[]`、
   `rules[].kind|path|reason`、`version.app`、execute 结果的 `path` 全塞成
   `<img src=x onerror="window.__XSS.push(...)">`，依次走 列表→明细→抽屉→专家规则→关于→确认层→结果面板：
   `canary=[] injected_nodes=0 literal_text=17`，一次没执行。Windows 文件名本来也不允许 `< > "`。
2. **确认链没有绕过口**。弹层后焦点落「取消」；空选时按钮 disabled、点了不弹层；焦点在取消上回车=取消、
   `execute` 0 次；取消后勾选保留；勾选框上按回车只切勾选；双击「确认清理」第二次落到 `#dock`、
   `execute` 只发 1 次；开直删后文案变「直接删除，不进回收站 / 不可还原 / 确认直接删除」+ danger。
3. **Tk 线程规矩守住了，扫描途中关窗口不炸**。`_clean` 的 worker 只做 `execute` + `queue.put`
   （静态断言「worker 里出现的 Tk 调用：[]」），扫描旁路线程只跑 `session.wait`；起假会话跑 6 个
   `update()` 再 `destroy()`，`report_callback_exception` 捕获到 `[]`。
4. **部署白名单没漏、干跑不碰安装目录**。`-InstallPath` 指到 `%TEMP%` 真跑：干跑 0 写 0 删；
   `-Force` 落地 35 个文件、SHA256 逐字节一致、`bad_count=0`（无 `tests/ data/ docs/ __pycache__ dev/ _shots/ *.pyc`）；
   缺目录退出码 2；`.ps1` 带 BOM（`EF BB BF`）。README 挑的三条也对：`ui/api.py` 公有方法正好 9 个；
   `scan-report.json` 194 项 / 11.96 GB；6 条 CLI 命令的参数在 `--help` 里都有。

---

# 这轮仍然没覆盖

- **真 pywebview + WebView2 窗口**：Web 结论来自无头 Chromium 加载同一份 `app.js` + 假桥接。
  桥接的真实序列化（`Tuple` / `frozenset` / 异常 → JS）没在本机跑过——导出这条是 lead 在真机上验的，
  其它 8 个方法没有对等验证。
- `motion.css` 的入场门控只在 `?demo=selftest` 的 `styleHasRule` 里被间接断言过，
  `prefers-reduced-motion` 下的实际视觉没截图核对。
- Tk 在 150%/200% 缩放下的窗口尺寸没实测。
- `启动.bat` 是 UTF-8 无 BOM，cmd 按 936 读中文注释会乱码（命令完整、能跑），按 P2 没列。
- 多实例：GUI 和 CLI 同时 `execute` 时 `_LAST_CODES`、`journal.db` 的锁竞争（上一轮也留着）。
