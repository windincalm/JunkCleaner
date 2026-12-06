# JunkCleaner Web UI 接口契约 v2

> 冻结人：lead ｜ 版本 0.3.0 ｜ 与 `docs/CONTRACT-v2.md` 同一套约定，冲突以内部契约为准。
> **本文件只有 lead 能改。前端实现与本文件不符，以本文件为准。**

## 0. 三条硬约定

1. **`execute` 只能由前端在用户点「确认清理」后调用**，Python 侧不得自动触发。
2. **前端不做安全判断**：路径校验、白名单、授权根全部在 `executor.precheck`。
3. **前端不自己算 tier、不自己存规则表、不自己造分类**。tier 取后端 `tier` 字段，规则取 `get_rules`。

---

## 1. API 方法表

`window.pywebview.api.*`，全部返回 Promise。

| 方法 | 参数 | 返回 | 说明 |
|---|---|---|---|
| `scan_start` | `{include_large?: bool, budget_seconds?: int}` | `{ok, scan_id}` | 立即返回，扫描在后台线程跑 |
| `scan_status` | `{scan_id}` | `ScanStatus` | 前端每 250ms 轮询一次，直到 `state != "running"` |
| `scan_cancel` | `{scan_id}` | `{ok}` | 取消当前扫描，已扫到的部分保留 |
| `scan` | 同 `scan_start` | `ScanResult` | 兼容接口：内部 start + 阻塞等待。CLI / 测试用，Web 不用 |
| `dry_run` | `{ids: [str]}` | `ExecuteResult` | 预演，绝不落盘 |
| `execute` | `{ids: [str], direct?: bool, keep_minutes?: int}` | `ExecuteResult` | **真执行**，只在用户点确认后调用 |
| `get_rules` | `{}` | `[Rule]` | 65 条保护规则，专家模式展示 |
| `reveal` | `{path: str}` | `{ok, path?, code?, error?}` | 在资源管理器里定位 |
| `version` | `{}` | `{app, python, core, webview, ui}` | 版本信息 |
| `export` | `{payload: object}` | `{ok, path?, bytes?, code?, error?}` | 导出清单到下载目录；WebView2 里 `<a download>` 会被静默拦掉 |

`item_ids` 是属性不是方法，已从 js_api 移除（不对外）。原有 `get_rules` / `reveal` / `version` 必须在 UI 里真正用上，否则视为未完成。

### ScanStatus

```json
{"ok": true, "state": "running|done|error|cancelled",
 "done": 3, "total": 12, "label": "浏览器缓存",
 "duration_sec": 0.4, "code": "", "error": "", "result": null}
```

`state == "done"` 时 `result` 是完整的 `ScanResult`；`cancelled` 时 `result` 里是部分结果 + 一条 `notes`；`error` 时带 `code`（取值见 `docs/CONTRACT-v2.md` §5）。

---

## 2. 数据结构

### Item

```json
{
  "id": "temp:0042", "category": "temp", "category_label": "临时文件",
  "name": "Temp", "path": "C:\\Users\\...\\AppData\\Local\\Temp",
  "size": 2201519, "size_text": "2.10 MB",
  "safety": "A", "tier": "safe", "tier_label": "零风险",
  "what": "...", "impact": "...", "short": "...",
  "selectable": true, "protected": false, "protect_reason": "",
  "protect_code": "PROTECTED",
  "locked": false, "note": "...",
  "delete_mode": "recycle", "mode_label": "移入回收站",
  "files": 128, "kind": "dir", "truncated": false, "mtime": 1764850000.0,
  "parent": "" 
}
```

`parent` 是父目录条目的 path（无则空串），前端用它把"父项 + 子项"折叠展示，别做删除判断。

### Summary

```json
{
  "total_items": 194, "total_size": 12839341766, "total_size_text": "12.0 GB",
  "safe_items": 126, "safe_size": 2630000000, "safe_size_text": "2.45 GB",
  "selectable_items": 189, "selectable_size": 3524618710, "selectable_size_text": "3.28 GB",
  "report_items": 5, "report_size": 9310000000, "report_size_text": "8.67 GB",
  "categories": [
    {"id": "browser", "label": "浏览器缓存", "count": 22, "size": 1857000000,
     "size_text": "1.73 GB", "tier": "safe", "tier_label": "零风险",
     "what": "...", "impact": "...", "short": "...",
     "selectable_count": 22, "selectable_size": 1857000000, "report_count": 0}
  ]
}
```

**三个口径必须分开显示**，不许互相替代：`total_size`（扫到多少，含不能删的）、`selectable_size`（能清的）、`safe_size`（零风险的）。

**数数用行数，算体积去掉父子重复**：

- `total_items` / `categories[].count` / `selectable_count` = **条目行数**（含子项，展开分类后能看到的行数）
- `total_size` / `selectable_size` / `safe_size` / `report_size` / `categories[].size` = **顶层体积**（父项已经覆盖的子项不重复相加）

理由：temp 探针会同时给出父目录（truncate）和它的子项，两者都算体积会让首页数字翻倍；但卡片写"1 项"、展开却有 19 行，同样让人困惑。所以体积去重、行数照实。

### Action

```json
{"item_id": "temp:0042", "path": "...", "status": "planned|deleted|skipped|failed|refused",
 "code": "", "size": 2201519, "size_text": "2.10 MB",
 "error": "已移入回收站", "mode": "recycle", "category": "temp", "safety": "A"}
```

### ExecuteResult

```json
{"ok": true, "dry_run": true, "actions": [Action...],
 "deleted_count": 26, "freed_bytes": 2591113727, "freed_text": "2.41 GB",
 "failed_count": 0, "refused_count": 2, "skipped_count": 3,
 "planned_count": 0, "planned_bytes": 0, "planned_text": "0 B",
 "total_actions": 31, "duration_sec": 0.8}
```

`failed_count` 只数 `failed`，`refused_count` 单独给。前端文案必须分开：失败是红条，拒绝是灰条+原因。

### 错误返回

`{"ok": false, "code": "NO_SCAN", "error": "还没有扫描结果，请先扫描"}`。前端按 `code` 分支，不许匹配中文串。

---

## 3. 前端必须有的元素

1. 简单 / 专家模式切换（默认简单）
2. 「帮我勾上全部零风险项」——只勾 `tier == "safe" && selectable`，不触发删除
3. 逐项勾选 + 分类全选
4. 「预览」→ `dry_run`
5. 「清理所选」→ **先弹自定义确认层**（条数、总大小、去向、是否直删），确认后才 `execute`
6. 底部固定操作栏
7. 扫描中 loading + **进度**（`done/total` + 当前分类名）+ **取消按钮**
8. 空状态（「很干净」）
9. **过滤框**（按路径/分类名/说明）
10. **条目详情面板**（路径、体积、文件数、最后修改、保护原因、`reveal` 按钮）
11. **保留窗口设置**（分钟，默认 15，范围 0–1440）→ 传给 `execute.keep_minutes`
12. **直接删除开关**（默认关，仅 A 级生效，打开时确认层文案要变红）
13. **导出清单**（JSON：当前结果 + 当前勾选）
14. 专家模式：`get_rules` 拉真实的 65 条规则展示，**不许写死假规则**
15. `version` 显示在关于/页脚

---

## 4. 视觉规范（Instagram 语言）

| 用途 | 值 |
|---|---|
| 页面底 / 分区底 | `#FFFFFF` / `#FAFAFA` |
| 主文字 / 次文字 | `#262626` / `#8E8E8E` |
| 分隔 | `#EFEFEF` |
| 强调蓝 | `#0095F6` |
| 零风险 / 会重建 / 需要判断 / 仅报告 | `#00C853` / `#FF9500` / `#ED4956` / `#8E8E8E` |
| 卡片圆角 / 按钮圆角 | 16px / 8px（胶囊 999px） |
| 大数字 | 52px，字距 -2px |
| 行高 | 64px 列表行，左右 18~20px |
| 内容区宽度 | `min(1040px, 100% - 64px)` |
| 两列断点 | `@media (min-width: 1000px)` |
| 字体栈 | `-apple-system, "Segoe UI Variable", "Microsoft YaHei UI", sans-serif` |

tier 四档配色固定，四档之外不许新增颜色。

---

## 5. 首页信息架构

1. 顶部「可以清理」+ 大数字 `safe_size` + `safe_items` 项 + 占比条
2. 占比条下方一行小字：`共扫到 total_size · 其中可清理 selectable_size`（三个口径都在）
3. 分类卡片列表（简单模式只显示 safe / rebuild）
4. 每张卡：左侧圆形渐变图标 + 名称 16px + 人话副标题 13px 灰 + 右侧大小与勾选圆点；`report_count > 0` 时角标显示「N 项仅报告」
5. 点卡片展开明细；父项下列出子项，子项默认折叠
6. 底部固定栏：左「已选 X 项 / Y GB」+ 右「预览」「清理所选」

---

## 6. 离线预览

`mock.json` 从 `web/` 移到 `dev/mock.json`，**不进生产目录**。加载条件只有一个：**没有 pywebview 桥接**，且满足（`file:` 协议 / 本机回环地址 / URL 带 `?mock=1`）之一。加载后在页面顶部挂一条明显的「离线预览，数据是假的」横幅。

> 为什么不是只认 `file:`：`webui.py` 用 `http_server=True`，生产环境页面跑在 `http://127.0.0.1:<port>`，`file:` 那条永远不成立——旧文档写的条件不可达。

生产路径（有 pywebview）一律不碰 mock。

---

## 7. 回退策略

`JunkCleaner.pyw`：`import webview` → `webui.available()` → `webui.main()`，任一步失败回落 `ui.app.main()`，traceback 写 `DATA_DIR/webui-error.log`。两套界面共用同一套 core / probes / executor / catalog。
