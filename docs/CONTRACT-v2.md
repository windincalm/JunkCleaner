# JunkCleaner 契约 v2（内部接口）

> 冻结人：lead ｜ 冻结时间：2026-12-05 ｜ 版本：0.3.0
> **P1–P7 按本文件实现。偏离必须先改本文件，改本文件只有 lead 能做。**
> 前端对外字段另见 `web/CONTRACT.md`（同一份冻结，同样只有 lead 能改）。

---

## 0. 一条原则：一个概念只有一个真相

上一版最大的毛病是同一件事有两个来源，改一边忘一边。v2 定死下表，任何新代码只能从"来源"取，不能自己算。

| 概念 | 唯一来源 | 谁读 |
|---|---|---|
| 分类元数据（名称 / safety / tier / 默认删除方式 / 人话文案） | `core/catalog.py` 的 `CATALOG` | probes、scanner、api、web、Tk |
| 路径常量与版本号 | `junkcleaner/paths.py` | 全部模块 |
| 保护规则（65 条） | `core/whitelist.py` | scanner、executor |
| 删除动作的结果 | `core/executor.py` 的 `ActionResult.status` | api、两套 UI、journal |
| 扫描进度与取消状态 | `core/scanner.py` 的 `ScanSession` | api、两套 UI |

推论（硬约束）：

- 探针**不再**声明 `safety` / `delete_mode` / 中文名，全部来自 `CATALOG[category]`。探针类只保留 `id` 和路径表。
- UI **不再**自己算 tier、不再有本地 tier 表、不再有本地规则列表。
- `JunkItem.safety` 由 scanner 从 catalog 填，探针不允许覆盖；`JunkItem.delete_mode` 只有 catalog 默认值和 Target 显式值两种情况。

---

## 1. CATALOG：12 行，唯一声明点

放在 `junkcleaner/core/catalog.py`。字段固定，不许加"临时用一下"的键。

```python
Category = {
  "id", "label", "safety", "tier", "delete_mode", "what", "impact", "short",
  "child_min_bytes"      # 仅 temp 用，列子项的体积下限；其余为 0
}
```

| id | label | safety | tier | delete_mode | child_min_bytes | 与 v1 的差异 |
|---|---|---|---|---|---|---|
| `temp` | 临时文件 | A | safe | recycle | 5 MiB | 新增子项阈值 |
| `browser` | 浏览器缓存 | A | safe | recycle | 0 | — |
| `shader` | 着色器缓存 | A | safe | recycle | 0 | — |
| `dumps` | 崩溃转储 | A | safe | recycle | 0 | — |
| `logs` | 系统日志与诊断 | B | **careful** | recycle | 0 | **v1 写的 safe，实际被降级；改为一致** |
| `devcache` | 开发缓存 | B | rebuild | recycle | 0 | 保留 rebuild |
| `winupdate` | Windows 更新残留 | C | **careful** | recycle | 0 | **v1 写的 rebuild，C 级不该说"会重新生成"** |
| `windows_old` | 旧系统备份 | C | careful | recycle | 0 | — |
| `installers` | 旧安装包 | B | careful | recycle | 0 | — |
| `bigfiles` | 大文件 | C | careful | recycle | 0 | — |
| `hiberfil` | 系统保留文件 | C | report | manual | 0 | — |
| `recyclebin` | 回收站 | C | report | manual | 0 | — |

**tier 推导规则（全系统只有这一条）：**

```
item.tier = "report"   if item.protected
          = "careful"  elif safety_rank(item.safety) > safety_rank(CATALOG[item.category].safety)
          = CATALOG[item.category].tier   其余
```

第二行是**单向安全阀**：探针通过 `Target.safety` 只能把某一条声明得更保守，这时界面上不许比它更乐观。探针不许往反方向写。

类别级 tier = `CATALOG[cat]["tier"]`，整类统一，不再"取组内第一条"。类别里有多少条 protected，用 `report_count` 单独给，不污染 tier。

`what` / `impact` / `short` 三段文案从 `core/plain.py` 迁到 catalog，`plain.py` 只保留查询函数（`tier_of` / `info` / `label_of` 等），不再存数据。

---

## 2. Target 表与 Probe 基类

`junkcleaner/probes/base.py`：

```python
@dataclass(frozen=True)
class Target:
    path: str
    kind: str = "dir"          # dir / file / special
    delete_mode: str = ""      # 空 = 用 catalog 默认
    note: str = ""
    safety: str = ""           # 空 = 用 catalog；非空只允许比 catalog 更保守，不许更激进

class Probe:
    id: str = ""
    def targets(self) -> Sequence[Target]: ...      # 唯一声明点
    def roots(self) -> Sequence[str]:               # 基类实现，禁止各探针重写
        return tuple(t.path for t in self.targets() if t.path)
    def collect(self, ctx) -> Iterable[Candidate]:  # 基类默认实现
        ...遍历 targets，过滤不存在/链接，产出 Candidate...
    def validate(self) -> List[str]:                # 加载期自检，返回问题列表
```

规则：

1. **只有 `targets()`**。探针可以重写 `targets()`（因为要动态发现 profile 目录），但 `roots()` 一律由基类派生，探针里出现 `def roots` 即视为违规。
2. `Target.safety` 只能比 catalog 更保守（A→B→C 单向），代码里断言，越权直接抛。
3. `validate()` 检查三类问题并在 `load_probes(validate=True)` 时打印：目标根本不存在（不算错，跳过）、目标必然命中白名单、目标是 reparse point。**必然被白名单挡掉的目标 = 配置错误，必须删掉，不是让它显示成灰条。**
4. `temp` 探针列子项时用 `ctx.child_min_bytes`（默认 5 MiB）过滤，0 字节条目任何探针都不许产出。
5. `logs` 探针按目录聚合：同一目录下同类文件超过 20 个，合并成一条目录级 Candidate，`note` 写明"目录内 N 个文件"。

---

## 3. 扫描会话：扫描可取消、可看进度

`core/scanner.py` 增加会话对象，**不改坏 `scan()`**（CLI 和测试仍用它）：

```python
class ScanCancel:
    def cancel(self) -> None: ...
    def cancelled(self) -> bool: ...

def scan(ctx=None, probes=None, progress=None, cancel: ScanCancel | None = None) -> ScanReport: ...

class ScanSession:
    """一次扫描的后台执行体，api 层持有。"""
    def start(self) -> str                       # 返回 scan_id
    def status(self) -> dict                     # 见下
    def cancel(self) -> None
```

`status()` 返回：

```json
{"state": "running|done|error|cancelled",
 "done": 3, "total": 12, "label": "浏览器缓存",
 "started_at": 0.0, "finished_at": 0.0,
 "error": "", "result": null}
```

取消的粒度：探针之间必查（每轮循环开头），`measure_path` 每 2048 个条目查一次，线程池里每个任务开头查一次。已取消时返回 `state="cancelled"` + 部分结果（`items` 保留已扫描部分，`notes` 追加一条"扫描被取消，结果不完整"）。

**`status()["result"]` 在 Python 侧必须是 `ScanReport` 对象，不是 JSON。** api 层要靠它拿回每条的 `allowed_roots`，压成 JSON 再反推是回不来的——P4 第一版就栽在这，`execute` 会一路 `OUT_OF_ROOT`。转 JSON 只发生在 `scan_status` 返回给 JS 的那一层。

---

## 4. 执行结果与状态分账

`ActionResult.status` 五个值不变：`planned / deleted / skipped / failed / refused`。**语义定死，不许合并：**

| 状态 | 含义 | 计入哪个计数 |
|---|---|---|
| `planned` | dry-run 计划的 | `planned_count` |
| `deleted` | 真删成功 | `deleted_count` |
| `skipped` | 本来能删，但这次跳过（占用、被父项覆盖、近期修改、回收站忙） | `skipped_count` |
| `refused` | 策略拒绝（不在授权根、命中白名单、条目过期、路径越界、参数非法） | **新增 `refused_count`** |
| `failed` | 真出错了（IO 错误、回收站拒绝、未知错误码） | `failed_count` |

`ExecuteReport` 增加 `refused` 属性，`failed` 只含 `failed`。`api._execute_result` 输出 `refused_count` 并保持 `failed_count` 独立。

`refused` 必须带 `code`（见第 5 节），UI 靠 code 决定文案，不靠中文串匹配。

**覆盖裁剪（P2）：** 同一批里如果 A 是 B 的祖先目录，且 A 的 `delete_mode` 是 `truncate` 或 A 本身要被回收，则 B 在执行前标 `skipped`，`code="COVERED_BY_PARENT"`，`error` 写"父项 XXX 已一并处理"。裁剪发生在 `execute()` 开头，一次 O(n) 扫描，按路径前缀判断。

**超长子路径目录（P2 实测后新增的硬规则）：** 目录本身的路径不超 260 字符、但里面存在超过 260 字符的后代时，`SHFileOperationW` 会**返回成功、却把文件永久删除而不进回收站**。这是"工具说已处理，实际不可还原"，属于最严重的一类事故。

执行层必须在真要处理某个目录前做一次有预算的检查（默认 2 秒）：

- 找到超长后代 → 该条目 `refused` / `TOO_LONG`，error 写明"目录内含超长路径文件，移入回收站会变成永久删除，已拒绝，请手动处理"
- 预算用尽仍没找到 → 允许执行，但 error/note 追加"未完整检查超长路径（预算用尽）"
- `dry_run` 同样要查，预览阶段就该告诉用户

这条规则优先于"能删就删"。宁可错拒，不能错删。

---

## 5. 错误码（`code` 字段，机器可读）

| code | 场景 |
|---|---|
| `NO_SCAN` | 还没有扫描结果 |
| `BAD_IDS` | 没传 id / id 非法 |
| `UNKNOWN_ID` | id 不在最近一次扫描里 |
| `SCANNING` | 已有扫描在跑；`execute` / `dry_run` 在扫描期间调用也回这个码 |
| `CANCELLED` | 用户取消 |
| `PROTECTED` | 命中白名单 |
| `OUT_OF_ROOT` | 不在授权根 |
| `GONE` | 路径已不存在 |
| `LOCKED` | 被占用 |
| `COVERED_BY_PARENT` | 被父项覆盖 |
| `TOO_LONG` | 路径超长，当前实现不支持 |
| `MANUAL` | 条目本身只能手动处理（hiberfil / recyclebin） |
| `REPARSE` | 目录是 junction / 符号链接，不递归处理 |
| `EMPTY` | 目录里没有可删内容（truncate 打空目录） |
| `RECENT` | 落在保留窗口内，本次跳过 |
| `CHANGED` | 扫描之后文件被改动过（体积或 mtime 变了），不删 |
| `RECYCLE_ERR` | 回收站返回错误 |
| `IO` / `INTERNAL` | 兜底 |

`api` 的失败返回统一为 `{"ok": false, "code": "...", "error": "人话"}`。**不许再所有异常都变成 `INTERNAL`**：`OSError` → `IO`，`FileNotFoundError` → `GONE`，其余 → `INTERNAL`。

---

## 6. 路径与版本

新建 `junkcleaner/paths.py`：

```python
APP_ROOT   # 程序根（JunkCleaner.pyw 所在）
PKG_ROOT   # junkcleaner 包目录
WEB_DIR    # PKG_ROOT/web
DATA_DIR   # %LOCALAPPDATA%\JunkCleaner\data，失败回落 APP_ROOT/data
DB_PATH    # DATA_DIR/journal.db
VERSION    # 唯一版本号，来自 junkcleaner/__init__.py
```

迁移：启动时若 `DATA_DIR` 不存在或为空，而 `APP_ROOT/data/journal.db` 存在，则复制一次并写 `data/migrated-from-legacy.txt`。`ScanReport.version` 不再写死字符串，从 `paths.VERSION` 取。

`sync-to-install.ps1` 从此**不再同步 `data/`**，也不需要为 journal.db 绕路。

---

## 7. 文件所有权（写权限）

| 编号 | 可写 | 只读 |
|---|---|---|
| P1 | `probes/**`、`core/scanner.py`、`tests/test_probes.py` | 其余全部 |
| P2 | `core/executor.py`、`core/recycle.py`、`core/util.py`、`tests/test_executor.py` | 其余全部 |
| P3 | `core/catalog.py`(新)、`core/plain.py`、`core/models.py`、`__init__.py`、`tests/test_tier.py` | 其余全部 |
| P4 | `paths.py`(新)、`ui/api.py`、`ui/webui.py`、`cli.py`、`tests/test_contract.py` | 其余全部 |
| P5 | `web/**`、`dev/mock.json`(移出 web) | 其余全部 |
| P6 | `ui/app.py` | 其余全部 |
| P7 | `scripts/**`、`启动.bat`、`README.md` | 其余全部 |
| R1 | `tests/test_hidden_*.py`、`findings.md` | 全部产品代码（不写） |
| lead | `docs/**`、`web/CONTRACT.md`、`tests/test_core.py`、`core/whitelist.py` | — |

**共用地雷**：`tests/test_core.py` 的 36 条基线、`core/whitelist.py` 的 65 条规则、`web/CONTRACT.md`、`docs/**`。谁改谁负责回滚，并且会以"擅自改共享文件"退回。

---

## 8. 禁区（沿用 v1，不放宽）

1. `executor.precheck` 的六项检查只许加强，不许减少或调换顺序。
2. 白名单 65 条只许加，不许删、不许放宽。T3 的四个 `%APPDATA%\Code\*` 目标从探针里删掉，不动白名单。
3. 「扫描 → 用户勾选 → 确认层 → 执行」不许有自动跳过。
4. `execute` 只能由用户点击触发。
5. 回收站仍是默认删除方式；`direct` 只在 A 级 + 用户显式勾选时走。
6. `ui/app.py` 不许删，Tk 是 fallback。

---

## 9. 验证方式（每个 agent 自证）

```bat
python -m compileall -q junkcleaner cli.py JunkCleaner.pyw
python tests\test_core.py            :: 必须 36 项全过
python tests\test_<你的>.py          :: 自己的
```

**真删除只允许在 fixture 目录里做**：`%TEMP%\jc-fixture-*`，跑完删掉。禁止对真实用户目录调 `execute(dry_run=False)` 或 `allow_direct_delete=True`。安装目录 `%LOCALAPPDATA%\Programs\JunkCleaner` 一律不许写。

不许 `git commit`、不许 `git push`、不许装新依赖（标准库 + 已在用的 pywebview 之外，一律不加）。
