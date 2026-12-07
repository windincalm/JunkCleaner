"""回归：从浏览器下载的 zip 解压后，文件带 Zone.Identifier（来自 Internet）。

这个标记会让 .NET 把 Python.Runtime.dll 当受限程序集，依赖解析不到，WebView2 起不来。
0.3.1 起程序启动时自己清掉，用户不用手动"解除锁定"。这里锁住那个函数的行为。
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from junkcleaner import paths

PASSED = FAILED = 0
STREAM = ":Zone.Identifier"
MOTW = "[ZoneTransfer]\r\nZoneId=3\r\n"


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


def main() -> int:
    root = tempfile.mkdtemp(prefix="jc-motw-")
    try:
        plain = os.path.join(root, "plain.txt")
        marked = os.path.join(root, "marked.dll")
        for p in (plain, marked):
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("x")
        with open(marked + STREAM, "w", encoding="utf-8") as fh:
            fh.write(MOTW)

        check("标记确实写进去了", os.path.exists(marked + STREAM))
        removed = paths.strip_mark_of_the_web(root, budget_seconds=2.0)
        check("函数返回删掉的个数", removed >= 1, str(removed))
        check("标记已清除", not os.path.exists(marked + STREAM))
        check("文件本身还在", os.path.exists(marked) and os.path.exists(plain))

        # 没有标记时不该报错、也不该误删文件
        again = paths.strip_mark_of_the_web(root, budget_seconds=2.0)
        check("重复调用安全", again == 0 and os.path.exists(marked))

        # 目录不存在时静默返回 0，不抛
        ghost = os.path.join(root, "no-such-dir")
        check("目录不存在不抛", paths.strip_mark_of_the_web(ghost, budget_seconds=0.3) == 0)
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)

    print(f"\n通过 {PASSED} 项，失败 {FAILED} 项")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
