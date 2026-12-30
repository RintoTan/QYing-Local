#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""macOS 源码包更新资产元数据生成（INT-02B-08-02）。

只做本地计算，不改任何文件、不联网、不写 version.json：
    python3 scripts/macos_meta.py release/QYing-Local-v1.30-macos-source.zip
    python3 scripts/macos_meta.py <zip> --version 1.30        # 顺便校验包内 VERSION
    python3 scripts/macos_meta.py <zip> --json                # 输出 JSON（含 version.json.macos 模板）

输出：文件名、字节数、SHA-256、包内 VERSION，以及可直接粘进 version.json 的 macos 字段模板；
模板里的 url / url_gitee 留空字符串 —— 下载地址由发布者按 Release 命名约定填写，本工具不伪造 Gitee 地址。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile


class MetaError(Exception):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def inspect_zip(path, expect_version=None):
    """校验 zip 完整性 + 结构 + 包内版本；返回 (size, sha256, inner_version, entry_name)。"""
    if not os.path.isfile(path):
        raise MetaError("macOS 源码包不存在：%s" % path)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise MetaError("macOS 源码包不是合法的 ZIP：%s（%s）" % (path, e))
    with zf:
        bad = zf.testzip()
        if bad is not None:
            raise MetaError("macOS 源码包压缩数据损坏（%s）：%s" % (bad, path))
        names = [i.filename.replace("\\", "/") for i in zf.infolist()]
        entry = None
        for n in names:
            if n.endswith("/app/qingying_web.py") and not n.endswith("/"):
                entry = n
                break
        if entry is None:
            raise MetaError("macOS 源码包目录结构不符合预期：找不到 app/qingying_web.py（%s）" % path)
        text = zf.read(entry).decode("utf-8", "replace")
    m = re.search(r"^VERSION\s*=\s*[\"']([^\"']+)[\"']", text, re.M)
    if not m:
        raise MetaError("源码包内 %s 没有 VERSION 定义：%s" % (entry, path))
    inner = m.group(1).strip()
    if expect_version and inner != str(expect_version).strip():
        raise MetaError("源码包内 VERSION=%s 与指定版本 %s 不一致：%s" % (inner, expect_version, path))
    return os.path.getsize(path), sha256_file(path), inner, entry


def build_meta(path, expect_version=None):
    size, digest, inner, entry = inspect_zip(path, expect_version)
    name = os.path.basename(path)
    return {
        "file": name,
        "size": size,
        "sha256": digest,
        "inner_version": inner,
        "entry": entry,
        "macos_template": {
            "file": name,
            "size": size,
            "sha256": digest,
            "url": "",
            "url_gitee": "",
        },
    }


def main(argv=None):
    p = argparse.ArgumentParser(prog="macos_meta.py", description="生成 macOS 源码包的更新元数据（本地计算）")
    p.add_argument("zip", help="macOS 源码包 zip 路径")
    p.add_argument("--version", dest="version", default=None, help="期望的版本号（校验包内 VERSION）")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    a = p.parse_args(argv)
    try:
        meta = build_meta(a.zip, a.version)
    except MetaError as e:
        print("错误：%s" % e, file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(meta, ensure_ascii=False, indent=2))
    else:
        print("file         : %s" % meta["file"])
        print("size         : %d" % meta["size"])
        print("sha256       : %s" % meta["sha256"])
        print("inner VERSION: %s" % meta["inner_version"])
        print("version.json.macos 模板（url / url_gitee 需发布时填写）：")
        print(json.dumps(meta["macos_template"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
