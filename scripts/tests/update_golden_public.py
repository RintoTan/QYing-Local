#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""更新 scripts/tests/golden_public_files.txt（公开路径 Golden 基准）。

只有在“公开文件集合有意变化”时才运行；变更应出现在代码评审里：
    python3 scripts/tests/update_golden_public.py
"""
import importlib.util
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
GOLDEN = os.path.join(HERE, "golden_public_files.txt")


def main():
    spec = importlib.util.spec_from_file_location("pp", os.path.join(SCRIPTS, "publish_public.py"))
    pp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pp)
    out = subprocess.run(["git", "-C", ROOT, "ls-tree", "-r", "-z", "--name-only", "HEAD"],
                         capture_output=True, text=True, check=True)
    paths = [p for p in out.stdout.split("\0") if p]
    inc = sorted(p for p in paths
                 if pp.is_whitelisted(p) and not pp.is_forbidden_path(p) and pp.is_confirmed_tree_path(p))
    with open(GOLDEN, "w", encoding="utf-8") as f:
        f.write("\n".join(inc) + "\n")
    print("golden 已更新：%s（%d 个文件）" % (GOLDEN, len(inc)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
