# JunkCleaner 架构整改 v2 ｜ R1 独立审查 findings

> 审查范围：`junkcleaner/core/**`、`junkcleaner/probes/**`、`junkcleaner/ui/api.py`、`cli.py`、`tests/**`
> 快照时间：2026-12-05 20:0x（工作区仍在被 P1/P4 修改，行号以该快照为准；scanner/api 在 19:53–19:58 有变动，已复跑）
> 标准：`docs/CONTRACT-v2.md`（下称"契约"）、`junkcleaner/web/CONTRACT.md`（下称"前端契约"）
> 隐藏用例是**按契约应该成立的行为**写的，当前红是证据，不是测试写错：
>
> ```bat
> python tests\test_hidden_r1_boundary.py   :: 1 通过 / 8 失败
> python tests\test_hidden_r1_exec.py       :: 15 通过 / 16 失败
> python tests\test_hidden_r1_cli.py        :: 3 通过 / 2 失败
> ```
>
> 所有真删都只发生在 `%TEMP%\jc-r1-*` fixture 内；没有碰安装目录、没有改产品代码、没有 commit。

---

## P0 ｜ 授权根只做字面路径比较，junction 可让执行器删到根外

- 位置：`junkcleaner/core/executor.py:154`（`is_under`）、`junkcleaner/core/util.py:92`（`is_under` 只做 `startswith`）、`junkcleaner/probes/user_files.py:105`（BigFileProbe 递归时不判重解析点）、`junkcleaner/core/scanner.py:137`（`whitelist.is_within_roots` 同样走字面路径）
- 现象：`allowed_roots=[D:\...\allowed]`，`allowed\link` 是指向 `D:\...\outside` 的 junction。条目路径 `allowed\link\victim.bin` 的字面路径在根内、真实路径在根外；`_precheck_detail` 返回 `('', '', '')`，dry-run 标 `planned`，真删会把 `outside\victim.bin` 删掉。端到端也成立：`BigFileProbe` 会递归进 junction，把根外 11 MiB 文件当成 home 里的可清理大文件，`scanner` 不拦（`protected=False`），执行器 precheck 放行。
- 复现：
  - `python tests\test_hidden_r1_boundary.py::test_junction_escape` → 实际 `code='' / planned / victim 不存在=False`
  - `python tests\test_hidden_r1_boundary.py::test_bigfile_probe_follows_junction` → 实际 `leak=['...\home\Projects\linked\big11.bin']`，`real=...\outside\big11.bin`
- 期望 vs 实际：真实路径不在授权根内 → `refused / OUT_OF_ROOT`；实际通过并执行。白名单用 `real_norm_path` 能挡住 `C:\Windows` 这类受保护目录，所以不是系统文件事故；但"根外文件"这一条安全边界已经失效。当前唯一端到端可达的是 `bigfiles`（C 级、默认回收站，可还原），如果以后有探针从 junction 产出 A 级/direct 条目，就是不可还原的删除。
- 建议：`is_under` 或 precheck 增加一次 `real_norm_path` 比较（字面路径和真实路径都必须落在授权根内）；`BigFileProbe.collect` 遇到 `is_reparse_point(entry.path)` 的目录直接跳过（与 `temp_files.py:205` 的处理保持一致）；`measure_path` 同理（见 P2 第 11 条）。改 precheck 时注意别把 junction 条目本身误判——它应该在 REPARSE 之前就被拒。

---

## P1 ｜ Summary 把 temp 父项与子项重复相加，首页 safe_size 是实际体积的 2 倍

- 位置：`junkcleaner/ui/api.py:177`（category size）、`:206-212`（total / safe / selectable / report 全部直接 sum）、`junkcleaner/probes/temp_files.py:74-89`（先产出 truncate 父项、再产出子项）、`junkcleaner/core/scanner.py:47-52`（父项按整棵子树测量）
- 现象：temp 根下有一个 6 MiB 文件时，扫描产出 `temp:0001`（父目录，size=6 MiB）和 `temp:0002`（子文件，size=6 MiB）。`Summary.total_size` / `safe_size` / `categories[temp].size` 都是 12 MiB，磁盘实际 6 MiB；同一批条目的 `preview.planned_bytes` 是 6 MiB（父子被覆盖裁剪，只算父项）。首页大数字与预览对不上。
- 复现：`python tests\test_hidden_r1_boundary.py::test_summary_double_counts_parent_and_child`
  - 实际输出：`实际 6291456 / summary.total_size 12582912 / summary.safe_size 12582912 / preview.planned_bytes 6291456`
- 期望 vs 实际：`total_size == safe_size == 磁盘实际 6291456`；实际是 2 倍。`cmd_show` 的合计、`cmd_clean` 的"已选 N 项，约 X"也会同样虚高。
- 建议：在 `_summary_dict` / `_category_dict` 里先做一次覆盖去重——若某条目的祖先也在本次结果里、且祖先的 `delete_mode in (truncate, recycle, direct)` 且祖先 `selectable`，汇总时不再计子项（条目本身仍保留给前端折叠展示，`count` 可以保留，size 不重复加）。`selectable_items` 的数量口径另定，别把"条目数"和"字节数"混在一起改。

---

## P1 ｜ 审计写失败发生在删除之后，异常冒到 api 变成 INTERNAL，用户看到"清理失败"但文件已经删了

- 位置：`junkcleaner/core/executor.py:475-478`（`record_actions` / `finish_run` 在全部动作之后，无 try）、`junkcleaner/ui/api.py:508-511`（`except Exception` → `_err_from`）、`junkcleaner/ui/api.py:118-125`（`sqlite3.OperationalError` 不是 OSError → INTERNAL）
- 现象：真删完成后 `journal.record_actions` 抛 `sqlite3.OperationalError`（数据库被另一个实例锁住/磁盘满），`execute` 直接把异常抛给 api；api 返回 `{"ok": false, "code": "INTERNAL", "error": "清理失败：OperationalError: database is locked"}`，`actions=[]`、`deleted_count=None`。文件已经在回收站/已直删，用户却被告知失败，也没有任何"删了什么"的清单。
- 复现：`python tests\test_hidden_r1_exec.py::test_journal_failure_hides_result`
  - 实际输出：`api.execute -> ok=False code=INTERNAL deleted_count=None actions=0`；同一用例已验证 `second 文件已被删除`
- 期望 vs 实际：记账失败不能吞掉已经产生的 `ExecuteReport`；至少返回 `ok=true` + 完整 actions + 一条 `journal_error` 警告（或 `ok=false` 但保留 actions）。实际是整体失败。
- 建议：`execute` 里把 `record_actions` / `finish_run` 包 try/except，把错误挂到 `report`（例如 `ExecuteReport.journal_error`），状态不改；api 侧优先返回 report，JSON 里加 `journal_error`。不要靠 api 的 `except Exception` 兜底，那一层分不清"删除失败"和"记账失败"。

---

## P1 ｜ keep_recent / keep_minutes 只对 truncate 生效；普通条目和旧报告完全不校验新鲜度

- 位置：`junkcleaner/core/executor.py:302`（`keep_recent_seconds` 只传给 `_expand_truncate`）、`:356-392`（`_run_item` 不读 mtime/size）、`junkcleaner/ui/api.py:478` 与 `:503`（dry_run / execute 都把 keep 参数传进 `ExecuteOptions`）、`junkcleaner/web/CONTRACT.md:122`（保留窗口 → `execute.keep_minutes`）、`docs/CONTRACT-v2.md:146`（`skipped` 含"近期修改"）
- 现象：两条：
  1. 一个 mtime 为"刚刚"的普通文件（`delete_mode=recycle`，A 级），`keep_recent_seconds=900` 仍然被交给 `move_to_recycle_bin` 并标 `deleted`（真跑就会进回收站）；
  2. 旧报告里 `size=1, mtime=1.0` 的条目，路径上后来出现了一个 4096 字节的新文件，执行器按路径直接删掉新文件，没有任何"条目过期"判断（direct 路径实测；recycle 分支在同一个 `_run_item` 里，同样不看 mtime/size）。
- 复现：`python tests\test_hidden_r1_exec.py::test_keep_recent_ignored_for_plain_items`（实际 `deleted/`，`calls=[...recent.bin]`）、`::test_stale_report_item_deletes_new_file`（实际 `deleted/`，文件存在=False）
- 期望 vs 实际：普通条目也应遵守保留窗口（`skipped / RECENT`）；mtime/size 与扫描时对不上的条目应拒绝（契约 §4 明写"条目过期"属于 refused）。实际两条都没有。
- 建议：`_run_item` 在 `_delete_direct` / `move_to_recycle_bin` 之前统一做一次新鲜度检查：`abs(now - item.mtime) < keep_recent_seconds` → `skipped / RECENT`；`item.mtime` 或 `item.size` 与磁盘明显不符 → `refused`（需要 lead 在契约 §5 增加 `STALE` 或复用现有码，`GONE` 语义不对）。`_expand_truncate` 的逻辑保留。若产品意图是"保留窗口只对清空目录生效"，则 web 的保留窗口文案和 `ExecuteOptions` 的命名必须改，否则用户会以为它是全局的。顺带：`dry_run` 认 `keep_recent_seconds`（`api.py:478`），`execute` 只认 `keep_minutes`（`api.py:503`），同一 payload 两个入口解释不同；web 契约只声明了 `keep_minutes`，这是潜在坑，建议统一成一套参数。

---

## P1 ｜ truncate 的 freed_bytes / freed_text / journal.total_bytes 把跳过的子项也算成已释放

- 位置：`junkcleaner/core/executor.py:350-352`（`action.size = item.size if removed else 0`，`item.size` 是整目录扫描体积）、`:111-113`（`freed_bytes` 只 sum `deleted` 的 size）、`:477-478`（journal `total_bytes` 同一口径）、`cli.py:190`（"释放 X"直接用它）
- 现象：目录里 1 MiB 旧文件 + 2 MiB 近期文件，`item.size=3 MiB`，`allow_direct_delete=True, keep_recent=900`。执行后旧文件被删、近期文件保留，但 action `size=3145728`、`freed_bytes=3145728`、CLI 打印"释放 3.00 MB"；实际只释放 1 MiB。dry-run 也提前告诉用户"整目录 3 MiB 将被处理"，与执行结果不一致。
- 复现：`python tests\test_hidden_r1_exec.py::test_truncate_freed_accounting`
  - 实际输出：`预览 planned=[3145728]`；`deleted/ size=3145728 freed_bytes=3145728 最近文件还在=True`
- 期望 vs 实际：`freed_bytes` 应约等于真正删掉的字节（本例 1 MiB）；实际是整目录体积。
- 建议：`_run_truncate` 在展开 targets 时累计每个将被处理的子项体积（目录用 `measure_path`，文件用 stat），`ActionResult.size` 用累计值；`_expand_truncate` 返回的 skipped 项单独给出"跳过体积"。dry-run 要么模拟同样的展开（会慢），要么在 `planned_text` 里明确写"按整目录估算，实际以执行结果为准"——不能两个数都叫"释放"。

---

## P2 ｜ 父项 truncate 跳过的子项仍报 COVERED_BY_PARENT/"父项已一并处理"，文件其实还在

- 位置：`junkcleaner/core/executor.py:252-265`（覆盖判断只看父项 precheck 通过 + `delete_mode`）、`:197-216`（truncate 展开时会因 mtime/白名单跳过子项）、`:427-428`（统一写"父项 X 已一并处理"）
- 现象：父项 truncate 因"近期修改"跳过 `recent.bin`，同批的 `child` 条目仍然 `skipped / COVERED_BY_PARENT`，error 写"父项 ... 已一并处理"；`recent.bin` 仍在磁盘上。第二次 execute 同一批 id，父项变 `skipped/RECENT`（"已处理 0 项"），子项还是同一句"父项已一并处理"。
- 复现：`python tests\test_hidden_r1_exec.py::test_coverage_claim_when_parent_skips_child`（两轮都 FAIL：`child=skipped/COVERED_BY_PARENT`，`recent 还在=True`）
- 期望 vs 实际：父项没有处理掉的子项，至少不能声称"已一并处理"；应为 `skipped/RECENT`（或 `BUSY`/`EMPTY`，取决于父项的实际跳过原因）。实际文案是假的。
- 建议：`_run_truncate` 返回"实际处理/跳过的子路径集合"，覆盖裁剪在父项执行完之后再给子项定性；或者最简单的：父项 `status` 不是 `deleted` 时，不把子项标 `COVERED_BY_PARENT`，让子项自己走 precheck/执行。代价是可能多跑一次，但文案是真的。

---

## P2 ｜ has_long_descendant 为马上会被裁掉的子项也各扫一遍；读不动的子树被当成"查全"

- 位置：`junkcleaner/core/executor.py:417`（先对全批做 `_precheck_detail`）、`:165-170`（每个 dir 条目一次 `has_long_descendant`，默认 2 秒预算）、`junkcleaner/core/util.py:233-235`（读不动的子目录 `continue`，最后仍返回 `(False, True)`）
- 现象：7 个 dir 条目（1 父 + 3 子 + 3 孙，子/孙都会被覆盖裁掉）的 dry-run，`has_long_descendant` 被调用 7 次，其中 6 次是马上要标 `COVERED_BY_PARENT` 的条目。每个调用最多 2 秒，40 个 temp 子目录的 dry-run 最坏 82 秒；目录链越深越接近 O(深度×树)。
- 复现：`python tests\test_hidden_r1_exec.py::test_has_long_descendant_call_count`
  - 实际输出：`dir items=7 calls=7 covered=['r1:s0', ...]`
- 期望 vs 实际：只有真正会执行的整体删除项才需要做这个检查（本例 1 次）。另外 `except (OSError, ValueError): continue` 会让无权限子树静默漏检，但函数仍返回 `complete=True`，契约要求的"未完整检查"note 不会出现——`TOO_LONG` 守卫在这一点上是自信地不完整。
- 建议：先按路径算出候选 owner（便宜），只对 owner 做 `has_long_descendant`；同一 owner 的子树只扫一次。读不动的子目录应计入"不完整"，返回 `complete=False`（或单独一个 `unreadable` 标志），让执行器追加 note，而不是当成查全。

---

## P2 ｜ MANUAL 码在 executor 侧不可达：Item.protect_code=MANUAL，但 precheck 返回 PROTECTED

- 位置：`junkcleaner/core/scanner.py:122-125`（scanner 给 manual/special 条目写 `protect_code="MANUAL"`）、`junkcleaner/core/executor.py:145-148`（先判 `item.protected`，再判 `delete_mode=="manual"`）、`junkcleaner/ui/api.py:133-136`（Item 用 `protect_code`）
- 现象：hiberfil / recyclebin 的扫描条目 `Item.protect_code` 是 `MANUAL`（这条已经修好），但 `_precheck_detail` 仍返回 `PROTECTED`；`execute` 的 ActionResult.code 也是 `PROTECTED`。同一个"只能手动处理"的概念，列表里一个码、执行/审计里另一个码，契约 §5 的 `MANUAL` 对扫描产出条目不可达。
- 复现：`python tests\test_hidden_r1_exec.py::test_manual_code_unreachable`
  - 实际输出：`hiberfil:0001: item.protect_code='MANUAL' precheck='PROTECTED'`
- 期望 vs 实际：`precheck` 对 manual 条目应返回 `MANUAL`（契约 §5）；实际被 `protected` 分支截胡。
- 建议：契约 §8.1 冻结了 precheck 顺序，别直接调换；更稳的改法是 scanner 对 manual 条目不置 `protected=True`（`delete_mode=="manual"` 已经让 `selectable=False`，`_is_report_item` 也认 manual，`tier_of` 对 hiberfil/recyclebin 仍是 report），这样 precheck 自然走到 `MANUAL`。或者让 `_refuse` 在 `item.protect_code` 存在时优先用它，但执行器的裁决码就不是唯一来源了，不如前者干净。

---

## P2 ｜ 审计库不存 code，也不存 verification；还原不了"拒绝的机器码 / 校验过没有"

- 位置：`junkcleaner/core/journal.py:13-32`（schema 无 `code`、无 verification 列/表）、`:67-80`（`record_actions` 只写 status/error）、`junkcleaner/core/executor.py:456-467`（verification 只在内存）
- 现象：真删一次后查库：`actions` 列是 `id, run_id, item_id, path, category, safety, size, mode, status, error, created_at`，没有 `code`；`runs` 没有 verification 相关列/表。`refused` 条目只能看到中文 error（"路径已不存在"），机器码 `GONE`、`TOO_LONG`、`COVERED_BY_PARENT` 全部丢失；T6 的 `before_items/after_items/delta/ok` 也无法事后复核。
- 复现：`python tests\test_hidden_r1_exec.py::test_journal_cannot_restore_code_or_verification`
  - 实际输出：`actions=[... 无 code ...] tables=['runs','sqlite_sequence','actions']`；`report.verification={'before_items':182,...,'ok':True}`
- 期望 vs 实际：审计应能回答"这次删了什么、哪些被拒/为什么、T6 校验过没有"；实际只能回答前一半的一半。
- 建议：`actions` 加 `code TEXT`；`runs` 加 `verification_json TEXT`（或单独 `verifications` 表），`execute` 结束时把 `report.verification` 写进去。注意 schema 迁移要兼容旧库（`ALTER TABLE ... ADD COLUMN` 幂等）。

---

## P2 ｜ CLI 把 unknown id 丢掉：退出码 0、JSON refused_count=0，与 api 的 UNKNOWN_ID 口径不一致

- 位置：`cli.py:149-156`（`missing` 只 print）、`:172`（只把 `picked` 传给 execute）、`:182-194`（无论结果都 `return 0`）、`:122-136`（`_result_payload` 自称与 api 同口径）
- 现象：`clean report --ids ghost:9999 --no-dry-run --yes --no-journal --json out.json` 输出"找不到 ghost:9999"、"已选 0 项"、"完成：成功 0 项"，退出码 0；`out.json` 里 `refused_count=0, total_actions=0, actions=[]`。api 对同样的 unknown id 会产出 `refused / UNKNOWN_ID` 并计入 `refused_count`（已有 test_contract 断言）。
- 复现：`python tests\test_hidden_r1_cli.py::test_cli_unknown_ids`
  - 实际输出：`rc=0`；`json: refused_count=0 total_actions=0 actions=[]`
- 期望 vs 实际：全部 id 都不存在时应非 0 退出；`--json` 至少应把 missing 记成 `refused / UNKNOWN_ID`。实际两者都没有。
- 建议：`cmd_clean` 把 `missing` 转成 `api._unknown_actions` 同形状的 ActionResult 合并进结果（或直接复用 api 的 `_execute_result`），`return 2`（与"没有指定任何条目"一致）在有 missing 时；`--json` 的 refused_count 才会对。混合 id 是否非 0 可以再定，至少"全部 missing"要报错。

---

## P2 ｜ measure_path 声称"绝不跟随链接"，但会跟随 junction，体积把链接另一端算进来

- 位置：`junkcleaner/core/util.py:265`（docstring "绝不跟随链接"）、`:306-311`（只 `entry.is_symlink()` 判断，junction 的 `is_dir(follow_symlinks=False)` 为真，会被压栈）
- 现象：`local\small.bin` 100 B + `local\link` → `outside`（2 MiB 文件），`measure_path(local)` 返回 `size=2097252 files=2`，把 junction 另一端的 2 MiB 算进了 local。temp 父项/子项的体积、`has_long_descendant` 的预算、首页大数字都会受这个影响。
- 复现：`python tests\test_hidden_r1_boundary.py::test_measure_does_not_follow_junction`
  - 实际输出：`measure_path(local) size=2097252 files=2`
- 期望 vs 实际：与 docstring/契约一致，junction 不应被跟随（至少 scanner 的授权根内统计不应包含根外字节）；实际跟随。
- 建议：`measure_path` 的 `if entry.is_symlink()` 改成 `if entry.is_symlink() or is_reparse_point(entry.path)`；`files/dirs` 计数也跳过。改完注意 `has_long_descendant`、`scanner._measure_into` 的现有测试。

---

# 设计取舍 / 已核查、判定不是 bug

1. **`--no-dry-run` 但没有 `--yes` 会降级成 dry-run**：`cli.py:162-164` 明确打印"真删需要 --yes 明确确认。本次按 dry-run 处理。"，文件未被删。不是静默降级；代价是退出码仍是 0，脚本可能误判成功，但 CLI 已经把话说清楚。`tests/test_hidden_r1_cli.py::test_cli_no_yes_degrades` 已把这条固化成绿色。
2. **第二次 execute 同一批 truncate id**：父项变 `skipped/RECENT` 或 `skipped/EMPTY`，已被父项删掉的子项变 `refused/GONE`，仍在的子项 `skipped/COVERED_BY_PARENT`。没有重复删除，也没有数据丢失；只是 GONE/COVERED 的区分对用户有点吵。`test_coverage_claim_when_parent_skips_child` 的第二轮输出是证据。
3. **类别级 tier 取 catalog，不取组内第一条**：这是契约 §1 明文规定。当前 12 个探针没有任何 `Target.safety` 声明，所以"类别卡片说零风险、里面某条是 careful"只是潜在形态；条目级 tier 是对的。代价是前端如果只看 category.tier 会把保守条目一起渲染成 safe，需要条目级 tier 兜底。
4. **TOO_LONG 对 direct / direct-truncate 也拒绝**：`precheck` 不区分删除方式，direct 不使用 `SHFileOperation`，理论上可以删；但契约 §4 写"这条规则优先于能删就删，宁可错拒"，所以是安全方向的取舍。代价是一些本来能直删的长路径目录被挡。
5. **`has_long_descendant` 预算用尽仍允许执行 + note**：契约 §4 明确允许。代价是理论上仍可能永久删除，产品选择了"不因检查超时卡死用户"。
6. **dry-run 不写 journal**：`executor.py:405-406` 明确跳过；实测 `test_executor.py` 断言 dry-run 不写 run。代价是审计里没有"用户预览过什么"，但这是 v2 的既定行为。
7. **`api._err_from` 的顺序**：`FileNotFoundError` 先于 `OSError` 判断，实测 `GONE / IO / INTERNAL` 三类都对（`test_error_code_order` 绿）。这一条不是 bug。
8. **ScanSession 的并发/生命周期**：`status()` 的读写都在同一把 `RLock` 里（`scanner.py:273-284`、`:321-327`），progress 回调在锁外；连续 `scan_start` 第二次返回 `SCANNING`；`cancel()` 后 `wait(3)` 0.1 秒返回 `cancelled`；线程 target 是绑定方法，GC 不会把 `self` 提前收走。`test_double_scan_start_and_cancel_wait` 全绿。没有发现卡死/竞态（但 `execute` 在扫描进行中不返回 SCANNING，见"没覆盖"）。
9. **REPARSE 排在 LOCKED 之后**：`executor.py:160-163` 先 `is_locked` 再判 reparse。junction 目标被独占时，条目会报 `skipped / LOCKED` 而不是 `refused / REPARSE`。结果都是"不处理"，不影响安全；契约 §8.1 又冻结了顺序，所以只记现象，不算缺陷。
10. **cancel 之后立刻重新 scan_start 会先得到 SCANNING**：`_session_running()` 看的是 `state == "running"`，后台线程还没退出时新会话起不来。等到 `state=cancelled` 再重扫即可；不是卡死，是状态机语义。UI 若要"取消即重扫"，需要等前一个线程收尾。

---

# 这一轮没覆盖 / 留给下一轮

- **界面（`web/**`、`ui/app.py`）与部署（`scripts/**`、`JunkCleaner.pyw`）**：按任务范围没看。保留窗口的文案如果只对 truncate 生效，需要界面同步改，否则 P1 第 4 条会更刺眼。
- **`api.execute` 在扫描进行中不设 SCANNING 守卫**：`_items` 还是上一轮快照，扫描线程只在 commit 时整体替换。UI 正常流程会禁用按钮，但桥接层没有硬保护；值得下一轮用 fake session 写一个并发用例。
- **id 是 `category:序号` 不是身份**：重新扫描后 `temp:0001` 可能指向另一条路径，`_resolve` 只查当前字典，没有 scan generation 校验。前端如果保留旧勾选，旧 id 会静默命中新条目。契约只写了"id 不在最近一次扫描里 → UNKNOWN_ID"，没有覆盖"同 id 换了路径"。需要 lead 决定是否加 `scan_id` 到 execute 参数。
- **`_LAST_CODES` 是模块级 dict**（`recycle.py:62`）：两个 execute 并发（GUI + CLI）会互相清空，`_run_item` 可能读到空码后回退 RECYCLE_ERR。影响主要是错误码精度，没做并发压测。
- **`has_long_descendant` 的无权限子树**：只做了代码推理，没有用真实 ACL 造"读不动的子目录 + >260 子孙"的场景；也没测网络盘/UNC。
- **真实回收站跨卷行为**：为了避免往用户回收站里塞测试文件，大部分真删用例走 `allow_direct_delete=True`；跨卷 junction、UNC 路径的 `SHFileOperation` 行为没实测。
- **`paths.py` 迁移 / `journal.db` 旧库兼容**：不在本轮范围（P4），没看。
- **`ui/selection.py`**（Tk 用的选择模型）不在本轮范围；如果它自己算 tier/size，可能重复 P1 第 2 条的账。
