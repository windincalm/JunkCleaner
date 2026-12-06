#!/usr/bin/env python
"""重新生成 junkcleaner/dev/mock.json 的 offline.rules（保护规则快照）。

为什么要有这个脚本（债 2）：
    offline.rules 是给离线预览用的保护规则快照。以前它是一份手抄的 JSON，whitelist.py
    一改，快照不会跟着变，而且没有任何东西会发现——离线预览里显示的规则表是旧表，
    用户照着它判断"这条为什么没被删"，结论就是错的。

什么时候必须跑：
    1. 改了 junkcleaner/core/whitelist.py 的 _build_rules()——增删规则、改文案、改 kind、
       改去重顺序，任何一条都算；
    2. 规则里用到的环境变量变了：USERPROFILE / LOCALAPPDATA / APPDATA / SystemRoot /
       ProgramData / ProgramFiles* / PUBLIC。快照存的是绝对路径，换机器、改用户目录、
       挪 AppData 都要重生成；
    3. tests/test_probes.py 里 MockRulesSnapshotTest 红着提示"跑 tools\\gen_mock_rules.py"；
    4. 有人手改过 mock.json 的 offline.rules（别手改，改 whitelist 再来跑这个）。

不跑会怎样：
    测试红（MockRulesSnapshotTest 逐条比对 kind/path/reason），离线预览显示过期规则。

用法：
    python tools\\gen_mock_rules.py            # 就地重写 offline.rules
    python tools\\gen_mock_rules.py --check    # 只比对不写，退出码 1 = 需要重生成

    --mock PATH  指定别的 mock.json（默认 junkcleaner/dev/mock.json）
    --check      需要重生成时退出码 1；一致时退出码 0；读不了文件退出码 2

写入规则：
    只替换 offline.rules；items / summary / notes / offline.plan / offline.version 等
    其余字段一律原样保留。ensure_ascii=False（中文别转成 \\uXXXX），缩进 2，LF 换行。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_MOCK = os.path.join(ROOT, "junkcleaner", "dev", "mock.json")
INDENT = 2


def build_rules() -> List[Dict[str, str]]:
    """规则快照的唯一来源：core/whitelist.describe_rules()。这里不许手写规则。

    形状跟 ui/api.py 的 get_rules() 一模一样（kind / path / reason），
    web/app.js 离线预览直接拿它渲染，两条路径不下发两套格式。
    """
    from junkcleaner.core.whitelist import describe_rules

    return [
        {"kind": kind, "path": path, "reason": reason}
        for kind, path, reason in describe_rules()
    ]


def render(doc: Dict[str, Any]) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=INDENT) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="把 whitelist 的保护规则写进 dev/mock.json 的 offline.rules")
    parser.add_argument("--mock", default=DEFAULT_MOCK, help="mock.json 路径（默认 junkcleaner/dev/mock.json）")
    parser.add_argument("--check", action="store_true", help="只比对不写；需要重生成时退出码 1")
    args = parser.parse_args(argv)

    path = os.path.abspath(args.mock)
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        with open(path, encoding="utf-8", newline="") as fh:
            current = fh.read()
    except (OSError, ValueError) as exc:
        print(f"读不了 {path}：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    offline = doc.get("offline")
    if not isinstance(offline, dict):
        print(f"{path} 里没有 offline 对象，不肯瞎写", file=sys.stderr)
        return 2

    before = offline.get("rules") if isinstance(offline.get("rules"), list) else []
    offline["rules"] = build_rules()
    text = render(doc)

    if args.check:
        if current == text:
            print(f"offline.rules 与 whitelist 一致（{len(offline['rules'])} 条）：{path}")
            return 0
        print(
            f"offline.rules 需要重新生成（快照 {len(before)} 条 / whitelist {len(offline['rules'])} 条）：{path}",
            file=sys.stderr,
        )
        return 1

    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)

    changed = current != text
    print(
        f"offline.rules: {len(before)} 条 -> {len(offline['rules'])} 条，"
        f"{'已重写' if changed else '内容本来就一致（仍按本次格式写回）'}：{path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
