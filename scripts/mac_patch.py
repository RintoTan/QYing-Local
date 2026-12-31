#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""macOS 增量补丁构建器（MAC-03 / MAC-05）。

只做本地计算，不联网、不改 version.json：
    python3 scripts/mac_patch.py build --old <旧树|旧 zip> --new <新树|新 zip> --to 1.32 \
        --out QYing-Local-v1.32-macos-from-1.31-patch.zip [--min-launcher 1.9.0] [--json]
    python3 scripts/mac_patch.py verify <patch.zip> [--json]

产物：确定性 zip（固定时间戳、路径排序、deflate 9）
    meta/patch_macos.json   {"schema":1,"platform":"macos","from","to","min_launcher","files":[{path,sha256,size,mode}],"delete":[]}
    files/<相对安装根目录的路径>   例如 files/app/qingying_web.py
路径白名单与 Swift 侧 QyUpdateCore.swift（qyPatchPathAllowed）逐条一致；两边都有测试交叉校验。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile

SCHEMA = 1
PLATFORM = "macos"

ALLOWED_EXTS = {
    "py", "html", "htm", "js", "mjs", "css", "json", "txt", "md", "png", "jpg", "jpeg", "svg", "ico", "icns",
    "sh", "command", "toml", "cfg", "ini", "map", "woff2",
}
PROTECTED = [
    "app/cache/", "app/data/", "app/logs/", "app/update/",
    "app/vendor-media-parser/data/", "app/vendor-media-parser/cookies.txt", "app/vendor-media-parser/.env",
    "app/vendor-media-parser/logs/",
    "app/cookies.txt", "app/.env", "app/.venv/", "app/QYingLocal.app/",
]
SEG_RE = re.compile(r"^[A-Za-z0-9._\-@+]+$")
VERSION_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?$")


class PatchError(Exception):
    pass


def _vtuple(s):
    return tuple(int(x) for x in str(s).split(".") if x != "")


def path_allowed(rel):
    """与 Swift qyPatchPathAllowed 同一规则（测试会交叉校验）。"""
    if not isinstance(rel, str) or not rel or len(rel) > 400:
        return False
    if rel.startswith("/") or "\\" in rel or "\x00" in rel or "//" in rel:
        return False
    segs = rel.split("/")
    if len(segs) < 2 or segs[0] != "app":
        return False
    for s in segs:
        if s in ("", ".", "..", "__pycache__", ".DS_Store"):
            return False
        if not SEG_RE.match(s):
            return False
    for p in PROTECTED:
        if p.endswith("/"):
            if rel.startswith(p):
                return False
        elif rel == p:
            return False
    last = segs[-1]
    if "." not in last:
        return False
    ext = last.rsplit(".", 1)[1].lower()
    return ext in ALLOWED_EXTS


def _sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def _read_source(src):
    """读取旧/新树：返回 {相对安装根目录的路径: bytes}；支持目录与 zip（自动剥掉单一顶层目录）。"""
    out = {}
    if os.path.isdir(src):
        root = os.path.abspath(src)
        for dp, _dn, fn in os.walk(root):
            for name in fn:
                full = os.path.join(dp, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                if not rel.startswith("app/"):
                    continue
                with open(full, "rb") as f:
                    out[rel] = f.read()
        return out
    if not os.path.isfile(src):
        raise PatchError("输入不存在：%s" % src)
    try:
        zf = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError) as e:
        raise PatchError("不是合法 ZIP：%s（%s）" % (src, e))
    with zf:
        names = [i.filename.replace("\\", "/") for i in zf.infolist() if not i.is_dir()]
        # 找 app/ 前缀（可能形如 "清影-macOS-源码/app/qingying_web.py"）
        idx = None
        for n in names:
            if n.endswith("/app/qingying_web.py"):
                idx = n[: -len("app/qingying_web.py")]
                break
        if idx is None:
            if any(n.startswith("app/qingying_web.py") for n in names):
                idx = ""
            else:
                raise PatchError("输入里找不到 app/qingying_web.py：%s" % src)
        for n in names:
            if not n.startswith(idx):
                continue
            rel = n[len(idx):]
            if not rel.startswith("app/"):
                continue
            out[rel] = zf.read(n)
        return out
    raise PatchError("无法读取：%s" % src)


def _version_of(files):
    t = files.get("app/qingying_web.py", b"").decode("utf-8", "replace")
    m = re.search(r'^VERSION\s*=\s*["\']([^"\']+)["\']', t, re.M)
    return m.group(1) if m else None


def build_patch(old_src, new_src, to_version, from_version=None, min_launcher=None, out_path=None):
    old = _read_source(old_src)
    new = _read_source(new_src)
    old_v = _version_of(old)
    new_v = _version_of(new)
    if new_v is None:
        raise PatchError("新树里没有 VERSION")
    if str(new_v) != str(to_version):
        raise PatchError("新树 VERSION=%s 与 --to %s 不一致" % (new_v, to_version))
    if from_version is None:
        if old_v is None:
            raise PatchError("旧树没有 VERSION，请用 --from 指定")
        from_version = old_v
    if str(from_version) != str(old_v):
        raise PatchError("旧树 VERSION=%s 与 --from %s 不一致" % (old_v, from_version))
    if from_version == to_version:
        raise PatchError("from 与 to 相同（%s），不需要补丁" % from_version)

    changed, added, deleted, uncovered = [], [], [], []
    for rel, data in sorted(new.items()):
        if not path_allowed(rel):
            if old.get(rel) != data:
                uncovered.append(rel)
            continue
        prev = old.get(rel)
        if prev is None:
            added.append(rel)
            changed.append(rel)
        elif prev != data:
            changed.append(rel)
    for rel in sorted(old):
        if rel not in new:
            if path_allowed(rel):
                deleted.append(rel)
            else:
                uncovered.append(rel)
    if uncovered:
        raise PatchError(
            "以下文件的变更不在 macOS 补丁白名单内（用户数据 / 启动器 / 非白名单文件），"
            "不能用 app 层补丁发布：%s" % ", ".join(uncovered[:8]))
    if not changed and not deleted:
        raise PatchError("新旧树在允许的文件范围内没有差异")

    meta = {
        "schema": SCHEMA,
        "platform": PLATFORM,
        "from": str(from_version),
        "to": str(to_version),
        "files": [
            {"path": rel, "sha256": _sha_bytes(new[rel]), "size": len(new[rel]),
             "mode": "755" if rel.endswith((".sh", ".command")) else "644"}
            for rel in changed
        ],
        "delete": deleted,
    }
    if min_launcher:
        if not VERSION_RE.match(str(min_launcher)):
            raise PatchError("min_launcher 格式错误：%s" % min_launcher)
        meta["min_launcher"] = str(min_launcher)

    if out_path is None:
        out_path = "QYing-Local-v%s-macos-from-%s-patch.zip" % (to_version, from_version)
    tmp = out_path + ".part"
    if os.path.exists(out_path):
        os.remove(out_path)
    fixed = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        def _info(name):
            zi = zipfile.ZipInfo(name, date_time=fixed)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (0o644 & 0xFFFF) << 16
            zi.create_system = 3
            return zi
        zf.writestr(_info("meta/patch_macos.json"),
                    json.dumps(meta, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8") + b"\n")
        for rel in changed:
            zf.writestr(_info("files/" + rel), new[rel])
    os.replace(tmp, out_path)
    size = os.path.getsize(out_path)
    digest = hashlib.sha256(open(out_path, "rb").read()).hexdigest()
    return {
        "file": os.path.basename(out_path),
        "path": os.path.abspath(out_path),
        "size": size,
        "sha256": digest,
        "from": str(from_version),
        "to": str(to_version),
        "min_launcher": str(min_launcher) if min_launcher else "",
        "files": len(changed),
        "added": len(added),
        "deleted": len(deleted),
        "items": changed,
        "delete": deleted,
    }


def verify_patch(path):
    """校验补丁 zip 的结构、元数据、每个文件的 sha256/size。返回字典摘要。"""
    if not os.path.isfile(path):
        raise PatchError("补丁不存在：%s" % path)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise PatchError("补丁不是合法 ZIP：%s（%s）" % (path, e))
    with zf:
        if zf.testzip() is not None:
            raise PatchError("补丁压缩数据损坏")
        names = zf.namelist()
        if "meta/patch_macos.json" not in names:
            raise PatchError("补丁缺少 meta/patch_macos.json")
        try:
            meta = json.loads(zf.read("meta/patch_macos.json").decode("utf-8"))
        except Exception as e:
            raise PatchError("补丁元数据不是合法 JSON：%s" % e)
        if meta.get("schema") != SCHEMA or meta.get("platform") != PLATFORM:
            raise PatchError("补丁元数据 schema/platform 不受支持")
        if not VERSION_RE.match(str(meta.get("from", ""))) or not VERSION_RE.match(str(meta.get("to", ""))):
            raise PatchError("补丁元数据 from/to 非法")
        if _vtuple(meta["to"]) <= _vtuple(meta["from"]):
            raise PatchError("补丁元数据 to 必须大于 from")
        seen = set()
        for f in meta.get("files", []):
            rel = f.get("path")
            if not path_allowed(rel):
                raise PatchError("补丁含非白名单路径：%r" % rel)
            if rel in seen:
                raise PatchError("补丁 files 重复路径：%s" % rel)
            seen.add(rel)
            inner = "files/" + rel
            if inner not in names:
                raise PatchError("补丁缺文件：%s" % inner)
            data = zf.read(inner)
            if len(data) != f.get("size") or _sha_bytes(data) != f.get("sha256"):
                raise PatchError("补丁文件校验失败：%s" % rel)
        for rel in meta.get("delete", []):
            if not path_allowed(rel):
                raise PatchError("补丁 delete 含非白名单路径：%r" % rel)
            if rel in seen:
                raise PatchError("补丁 delete 与 files 冲突：%s" % rel)
        return {
            "ok": True,
            "from": meta["from"],
            "to": meta["to"],
            "min_launcher": meta.get("min_launcher") or "",
            "files": len(meta.get("files", [])),
            "delete": len(meta.get("delete", [])),
            "size": os.path.getsize(path),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
            "entries": len(names),
        }


def main(argv=None):
    p = argparse.ArgumentParser(prog="mac_patch.py", description="macOS 增量补丁构建 / 校验")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="从旧/新两棵树构建补丁")
    b.add_argument("--old", required=True)
    b.add_argument("--new", required=True)
    b.add_argument("--to", required=True, dest="to_version")
    b.add_argument("--from", dest="from_version", default=None)
    b.add_argument("--min-launcher", default=None)
    b.add_argument("--out", default=None)
    b.add_argument("--json", action="store_true")
    v = sub.add_parser("verify", help="校验补丁 zip")
    v.add_argument("patch")
    v.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    try:
        if a.cmd == "build":
            res = build_patch(a.old, a.new, a.to_version, a.from_version, a.min_launcher, a.out)
        else:
            res = verify_patch(a.patch)
    except PatchError as e:
        if getattr(a, "json", False):
            print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        else:
            print("错误：%s" % e, file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        for k in ("file", "size", "sha256", "from", "to", "min_launcher", "files", "added", "deleted", "delete"):
            if k in res:
                print("%-12s: %s" % (k, res[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
