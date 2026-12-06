"""分类目录：12 类垃圾的唯一元数据声明。

本文件是 safety / tier / 删除方式 / 人话文案的**唯一来源**（见 docs/CONTRACT-v2.md §1）。
探针不再声明 safety、label、delete_mode；UI 不再自己算 tier。

改这里的任何一行 = 改产品行为，要同步 tests/test_tier.py 与手册。
"""

from __future__ import annotations

from typing import Dict, List

SAFETY_ORDER = {"A": 0, "B": 1, "C": 2}
SAFETY_LABEL = {"A": "A 安全缓存", "B": "B 需判断", "C": "C 谨慎/系统级"}

TIER_SAFE = "safe"
TIER_REBUILD = "rebuild"
TIER_CAREFUL = "careful"
TIER_REPORT = "report"

TIER_LABEL = {
    TIER_SAFE: "零风险",
    TIER_REBUILD: "会重新生成",
    TIER_CAREFUL: "需要你判断",
    TIER_REPORT: "只能手动处理",
}

TIER_ORDER = {TIER_SAFE: 0, TIER_REBUILD: 1, TIER_CAREFUL: 2, TIER_REPORT: 3}

MODE_LABEL = {
    "recycle": "移入回收站",
    "direct": "直接删除",
    "truncate": "清空目录内容",
    "manual": "需手动处理",
}

# 每类一条，字段固定：id / label / safety / tier / delete_mode / child_min_bytes /
# what（是什么）/ impact（删了会怎样）/ short（一句话）
CATALOG: Dict[str, Dict[str, object]] = {
    "temp": {
        "label": "临时文件",
        "safety": "A",
        "tier": TIER_SAFE,
        "delete_mode": "recycle",
        "child_min_bytes": 5 * 1024 * 1024,
        "what": "软件运行时随手丢下的中间文件",
        "impact": "删了不影响任何软件，最坏是某个程序重新生成一遍；正在用的会自动跳过",
        "short": "程序用完就丢的临时文件",
    },
    "browser": {
        "label": "浏览器缓存",
        "safety": "A",
        "tier": TIER_SAFE,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "浏览器为了加速存下的网页副本（图片、脚本、样式）",
        "impact": "收藏、密码、历史都不受影响；只是下次打开常逛的网站会稍微慢一点",
        "short": "网页加速用的缓存副本",
    },
    "shader": {
        "label": "着色器缓存",
        "safety": "A",
        "tier": TIER_SAFE,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "显卡为游戏和程序预编译的图形缓存",
        "impact": "第一次进游戏可能多等几秒重新编译，之后完全一样",
        "short": "显卡/游戏图形缓存",
    },
    "dumps": {
        "label": "崩溃转储",
        "safety": "A",
        "tier": TIER_SAFE,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "程序崩溃时留下的错误记录文件",
        "impact": "删了不影响使用，只是以后真出问题时少一份现场记录",
        "short": "崩溃时留下的记录",
    },
    "logs": {
        "label": "系统日志与诊断",
        "safety": "B",
        "tier": TIER_CAREFUL,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "系统写下的运行日志",
        "impact": "删了不影响使用，只是排查问题时少一份日志",
        "short": "系统运行日志",
    },
    "devcache": {
        "label": "开发缓存",
        "safety": "B",
        "tier": TIER_REBUILD,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "开发工具的下载缓存",
        "impact": "删了以后装库要重新下载一次，已装好的项目和软件不受影响",
        "short": "开发工具的下载缓存",
    },
    "winupdate": {
        "label": "Windows 更新残留",
        "safety": "C",
        "tier": TIER_CAREFUL,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "已经装完的系统更新的安装包",
        "impact": "删了不影响系统，需要时会自动重新下载；正在更新时请先等它装完",
        "short": "已装完的系统更新包",
    },
    "windows_old": {
        "label": "旧系统备份",
        "safety": "C",
        "tier": TIER_CAREFUL,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "升级系统前留下的旧系统备份",
        "impact": "删了能省很多空间，但没法再退回到旧版本 Windows",
        "short": "旧系统备份",
    },
    "installers": {
        "label": "旧安装包",
        "safety": "B",
        "tier": TIER_CAREFUL,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "下载后放着一直没动的安装包",
        "impact": "可能是你以后还要用的安装文件，删了就得重新下",
        "short": "放久了没动的安装包",
    },
    "bigfiles": {
        "label": "大文件",
        "safety": "C",
        "tier": TIER_CAREFUL,
        "delete_mode": "recycle",
        "child_min_bytes": 0,
        "what": "占地方的大文件",
        "impact": "很可能是你的资料（视频、镜像、备份），删前务必自己确认",
        "short": "占地方的大文件",
    },
    "hiberfil": {
        "label": "系统保留文件",
        "safety": "C",
        "tier": TIER_REPORT,
        "delete_mode": "manual",
        "child_min_bytes": 0,
        "what": "休眠文件和虚拟内存文件",
        "impact": "这两个不能直接删，要用系统设置关闭休眠 / 调整虚拟内存来释放",
        "short": "休眠/虚拟内存文件",
    },
    "recyclebin": {
        "label": "回收站",
        "safety": "C",
        "tier": TIER_REPORT,
        "delete_mode": "manual",
        "child_min_bytes": 0,
        "what": "回收站里你删过的东西",
        "impact": "清空就真的找不回来了，所以本工具不代劳，请自己右键回收站清空",
        "short": "回收站里的东西",
    },
}

CATEGORY_IDS: List[str] = list(CATALOG)

_FALLBACK = {
    "label": "",
    "safety": "C",
    "tier": TIER_CAREFUL,
    "delete_mode": "recycle",
    "child_min_bytes": 0,
    "what": "这一类暂时没有通俗说明",
    "impact": "请展开看具体路径再决定",
    "short": "",
}


def entry(category: str) -> Dict[str, object]:
    """取一条分类元数据（含 id），未知分类返回保守兜底（不会抛，探针写错 id 也不至于炸）。

    每次返回新字典，调用方改了不会污染 CATALOG。
    """
    row = CATALOG.get(category)
    if row is None:
        return {"id": category, **_FALLBACK}
    return {"id": category, **row}


def label(category: str) -> str:
    return str(entry(category)["label"])


def safety(category: str) -> str:
    return str(entry(category)["safety"])


def tier(category: str) -> str:
    return str(entry(category)["tier"])


def default_mode(category: str) -> str:
    return str(entry(category)["delete_mode"])


def child_min_bytes(category: str) -> int:
    return int(entry(category)["child_min_bytes"])  # type: ignore[arg-type]


def compare_safety(a: str, b: str) -> bool:
    """a 是否不比 b 激进（A 最不激进）。用于校验探针不许擅自放宽。"""
    return SAFETY_ORDER.get(a, 9) >= SAFETY_ORDER.get(b, 9)


def all_categories() -> List[Dict[str, object]]:
    return [{"id": cid, **CATALOG[cid]} for cid in CATEGORY_IDS]
