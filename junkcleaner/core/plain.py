"""人话查询层：把分类翻译成"是什么 / 删了会怎样"。

本文件**不存数据**——所有分类文案、safety、tier 一律向 `core.catalog` 要
（见 docs/CONTRACT-v2.md §0 / §1）。这里只剩查询函数，删掉一个分类的文案
不需要动 plain.py。

tier 推导全系统只有一条公式，实现在 `tier_of()`：
    protected                     -> report
    item.safety 比 catalog 更保守 -> careful（单向安全阀，探针只能收紧）
    其余                          -> catalog 里这一类的 tier

只影响显示与筛选，不参与任何删除裁决；也**不要** import models（会造成循环 import），
item 一律按鸭子类型读属性。
"""

from __future__ import annotations

from typing import Dict

from . import catalog

# 常量保留在这里：cli / ui / tests 都在 import 这些名字，值以 catalog 为准。
TIER_SAFE = catalog.TIER_SAFE
TIER_REBUILD = catalog.TIER_REBUILD
TIER_CAREFUL = catalog.TIER_CAREFUL
TIER_REPORT = catalog.TIER_REPORT
TIER_LABEL = catalog.TIER_LABEL


def info(category: str) -> Dict[str, str]:
    """某一类的通俗说明（旧接口形状：tier / what / impact / short）。"""
    entry = catalog.entry(category)
    return {
        "tier": str(entry["tier"]),
        "what": str(entry["what"]),
        "impact": str(entry["impact"]),
        "short": str(entry["short"]),
    }


def tier_of(item) -> str:
    """条目级 tier：契约 §1 的唯一公式。"""
    if getattr(item, "protected", False):
        return TIER_REPORT

    category = str(getattr(item, "category", "") or "")
    base = catalog.tier(category)
    cat_safety = catalog.safety(category)
    item_safety = str(getattr(item, "safety", "") or cat_safety)
    if catalog.SAFETY_ORDER.get(item_safety, 9) > catalog.SAFETY_ORDER.get(cat_safety, 9):
        # 单向安全阀：探针把条目声明得更保守时，界面不许比它乐观
        return TIER_CAREFUL
    return base


def is_safe(item) -> bool:
    return tier_of(item) == TIER_SAFE and bool(getattr(item, "selectable", False))


def in_simple_view(item) -> bool:
    return tier_of(item) in (TIER_SAFE, TIER_REBUILD) and bool(getattr(item, "selectable", False))


def what_is(item) -> str:
    return str(catalog.entry(getattr(item, "category", "") or "")["what"])


def impact_of(item) -> str:
    return str(catalog.entry(getattr(item, "category", "") or "")["impact"])


def short_of(item) -> str:
    entry = catalog.entry(getattr(item, "category", "") or "")
    return str(entry["short"]) or str(entry["what"])


def label_of(item) -> str:
    return TIER_LABEL.get(tier_of(item), "")
