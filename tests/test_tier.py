"""tier / 数据模型自检：catalog 12 行、tier 公式、版本号、selectable。

本文件是 docs/CONTRACT-v2.md §1 的可执行副本：下面那张 EXPECTED 表是从契约
手抄过来的，**不从 catalog 反推**，这样 catalog 改错时这里才会红。

跑法：python tests\\test_tier.py
"""

from __future__ import annotations

import dataclasses
import inspect
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner import paths
from junkcleaner.core import catalog, plain
from junkcleaner.core.models import JunkItem, ScanReport

PASSED = FAILED = 0


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


def item(category, safety=None, protected=False, delete_mode="recycle", **kw):
    """按 catalog 默认值造条目，safety=None 表示"探针没声明、用 catalog"。"""
    base = dict(
        id=f"t:{category}",
        path=rf"C:\x\{category}",
        category=category,
        category_label=catalog.label(category),
        safety=catalog.safety(category) if safety is None else safety,
        delete_mode=delete_mode,
        protected=protected,
    )
    base.update(kw)
    return JunkItem(**base)


# --- 契约 §1 表格，手抄 ------------------------------------------------
# id: (label, safety, tier, delete_mode, child_min_bytes)
EXPECTED = {
    "temp": ("临时文件", "A", "safe", "recycle", 5 * 1024 * 1024),
    "browser": ("浏览器缓存", "A", "safe", "recycle", 0),
    "shader": ("着色器缓存", "A", "safe", "recycle", 0),
    "dumps": ("崩溃转储", "A", "safe", "recycle", 0),
    "logs": ("系统日志与诊断", "B", "careful", "recycle", 0),
    "devcache": ("开发缓存", "B", "rebuild", "recycle", 0),
    "winupdate": ("Windows 更新残留", "C", "careful", "recycle", 0),
    "windows_old": ("旧系统备份", "C", "careful", "recycle", 0),
    "installers": ("旧安装包", "B", "careful", "recycle", 0),
    "bigfiles": ("大文件", "C", "careful", "recycle", 0),
    "hiberfil": ("系统保留文件", "C", "report", "manual", 0),
    "recyclebin": ("回收站", "C", "report", "manual", 0),
}

FIELDS = {"label", "safety", "tier", "delete_mode", "what", "impact", "short", "child_min_bytes"}


def test_catalog_rows():
    print("\n[catalog 12 行]")
    check("正好 12 类", len(catalog.CATALOG) == 12, f"({len(catalog.CATALOG)})")
    check("分类 id 与契约一致", set(catalog.CATALOG) == set(EXPECTED),
          str(set(catalog.CATALOG) ^ set(EXPECTED)))
    for cid, (label, safety, tier, mode, child_min) in EXPECTED.items():
        e = catalog.CATALOG.get(cid)
        if e is None:
            check(f"{cid} 存在", False)
            continue
        got = (e["label"], e["safety"], e["tier"], e["delete_mode"], e["child_min_bytes"])
        want = (label, safety, tier, mode, child_min)
        check(f"{cid}: label/safety/tier/delete_mode/child_min_bytes", got == want,
              f"got={got} want={want}")
        check(f"{cid}: 字段集与契约一致（不多键不少键）", set(e) == FIELDS,
              str(set(e) ^ FIELDS))
        check(f"{cid}: 三段文案非空", all(str(e[k]).strip() for k in ("what", "impact")))

    check("temp 子项阈值 = 5 MiB", catalog.child_min_bytes("temp") == 5 * 1024 * 1024)
    check("非 temp 的阈值都是 0",
          all(catalog.child_min_bytes(c) == 0 for c in EXPECTED if c != "temp"))
    check("entry('temp') 带 id", catalog.entry("temp")["id"] == "temp")


def test_defs_single_source():
    print("\n[常量单一来源]")
    check("plain.TIER_SAFE 来自 catalog", plain.TIER_SAFE == catalog.TIER_SAFE == "safe")
    check("plain.TIER_REBUILD 来自 catalog", plain.TIER_REBUILD == catalog.TIER_REBUILD == "rebuild")
    check("plain.TIER_CAREFUL 来自 catalog", plain.TIER_CAREFUL == catalog.TIER_CAREFUL == "careful")
    check("plain.TIER_REPORT 来自 catalog", plain.TIER_REPORT == catalog.TIER_REPORT == "report")
    check("plain.TIER_LABEL 就是 catalog.TIER_LABEL", plain.TIER_LABEL is catalog.TIER_LABEL)
    check("plain 不再自存 INFO 数据字典", not hasattr(plain, "INFO"))

    from junkcleaner.core import models

    check("models.MODE_LABEL 就是 catalog.MODE_LABEL", models.MODE_LABEL is catalog.MODE_LABEL)
    check("models.SAFETY_LABEL 就是 catalog.SAFETY_LABEL", models.SAFETY_LABEL is catalog.SAFETY_LABEL)


def test_tier_formula():
    print("\n[tier 公式]")
    check("protected -> report", plain.tier_of(item("browser", protected=True)) == plain.TIER_REPORT)
    check("protected 的 hiberfil -> report",
          plain.tier_of(item("hiberfil", protected=True)) == plain.TIER_REPORT)
    check("logs(B) -> careful", plain.tier_of(item("logs")) == plain.TIER_CAREFUL)
    check("winupdate(C) -> careful", plain.tier_of(item("winupdate")) == plain.TIER_CAREFUL)
    check("devcache(B) -> rebuild", plain.tier_of(item("devcache")) == plain.TIER_REBUILD)
    check("browser(A) -> safe", plain.tier_of(item("browser")) == plain.TIER_SAFE)

    # 单向安全阀：探针把 dumps 声明得更保守 -> 界面降成 careful
    dumps_b = item("dumps", safety="B")
    check("dumps 被 Target 声明 safety=B -> careful", plain.tier_of(dumps_b) == plain.TIER_CAREFUL)
    check("dumps 被声明 safety=B 后不算零风险", not plain.is_safe(dumps_b))
    check("dumps 被声明 safety=C -> careful", plain.tier_of(item("dumps", safety="C")) == plain.TIER_CAREFUL)
    check("browser 声明 safety=C -> careful", plain.tier_of(item("browser", safety="C")) == plain.TIER_CAREFUL)

    # 反方向不许被放宽：catalog 说 C，条目写 A 也不会变 safe
    check("bigfiles 自带 A 也不放宽（仍 careful）",
          plain.tier_of(item("bigfiles", safety="A")) == plain.TIER_CAREFUL)
    check("未知分类走兜底 careful",
          plain.tier_of(item("不存在的分类")) == plain.TIER_CAREFUL)

    check("label_of 给 tier 文案", plain.label_of(item("browser")) == "零风险")
    check("label_of 受保护项 = 只能手动处理",
          plain.label_of(item("browser", protected=True)) == "只能手动处理")


def test_category_tier_uniform():
    print("\n[同类别 tier 统一]")
    for cid, (_label, safety, tier, _mode, _cmb) in EXPECTED.items():
        rows = [item(cid, path=rf"C:\x\{cid}\a", size=1),
                item(cid, path=rf"C:\x\{cid}\b", size=999),
                item(cid, path=rf"C:\x\{cid}\c", size=0)]
        tiers = {plain.tier_of(r) for r in rows}
        check(f"{cid}: 同 category 的非 protected 条目 tier 相同 = {tier}",
              tiers == {tier}, str(tiers))
        check(f"{cid}: 类别级 tier 取 catalog", catalog.tier(cid) == tier)


def test_models():
    print("\n[数据模型]")
    check("ScanReport().version == paths.VERSION", ScanReport().version == paths.VERSION,
          f"({ScanReport().version} vs {paths.VERSION})")
    check("paths.VERSION 来自 __init__.__version__",
          ScanReport().version == __import__("junkcleaner").__version__)
    check("FromDict 缺 version 也用 paths.VERSION",
          ScanReport.from_dict({}).version == paths.VERSION)
    check("旧 json 里的 version 仍被尊重",
          ScanReport.from_dict({"version": "0.1.0"}).version == "0.1.0")

    normal = item("browser")
    check("普通 JunkItem.selectable is True", normal.selectable is True)
    check("JunkItem 字段表里没有 exists",
          "exists" not in {f.name for f in dataclasses.fields(JunkItem)})
    check("JunkItem 构造签名没有 exists",
          "exists" not in inspect.signature(JunkItem).parameters)
    check("to_dict 不再输出 exists", "exists" not in normal.to_dict())
    check("JunkItem 不再有 exists", not hasattr(JunkItem, "exists"))
    check("from_dict 丢掉多余键（旧 json 的 exists）",
          JunkItem.from_dict({"id": "a", "path": "p", "category": "browser",
                              "category_label": "浏览器缓存", "exists": False}).selectable is True)
    check("protected -> selectable False", item("browser", protected=True).selectable is False)
    check("manual -> selectable False",
          JunkItem(id="a", path="p", category="hiberfil", category_label="系统保留文件",
                   safety="C", delete_mode="manual").selectable is False)
    check("safety_rank B = 1", item("devcache").safety_rank == 1)

    d = normal.to_dict()
    check("to_dict 有 mode_label/safety_label",
          d.get("mode_label") == "移入回收站" and d.get("safety_label") == "A 安全缓存")


def test_fallback():
    print("\n[未知分类兜底]")
    try:
        e = catalog.entry("不存在的分类")
        ok = True
    except Exception as exc:  # noqa: BLE001
        e, ok = {}, False
        print(f"    raise: {type(exc).__name__}: {exc}")
    check("entry(不存在) 不抛", ok)
    check("catalog.entry 兜底 id 回填原 category", e.get("id") == "不存在的分类",
          f"({e.get('id')!r})")
    check("catalog.entry 兜底 safety=C", e.get("safety") == "C")
    check("catalog.entry 兜底 tier=careful", e.get("tier") == "careful")
    check("catalog.entry 兜底 delete_mode=recycle", e.get("delete_mode") == "recycle")
    check("catalog.entry 兜底文案非空", bool(e.get("what")) and bool(e.get("impact")))
    check("label(不存在) 是空串不抛", catalog.label("不存在的分类") == "")
    check("plain.info(不存在) 不抛", plain.info("不存在的分类")["tier"] == "careful")

    tmp = catalog.entry("temp")
    check("entry 返回副本，不是 CATALOG 里的对象", tmp is not catalog.CATALOG["temp"])
    tmp["label"] = "被改了"
    check("改 entry 的返回值不污染 CATALOG", catalog.label("temp") == "临时文件")


def main():
    for fn in (test_catalog_rows, test_defs_single_source, test_tier_formula,
               test_category_tier_uniform, test_models, test_fallback):
        try:
            fn()
        except Exception:
            traceback.print_exc()
            globals()["FAILED"] += 1
    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
