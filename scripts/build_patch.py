# -*- coding: utf-8 -*-
"""清影增量补丁：从免安装 zip 生成清单、对比上一版、打出只含改动文件的补丁包。

用法（在项目根目录）：
    python scripts/build_patch.py snapshot 1.17           # 把当前 release zip 记成基线清单
    python scripts/build_patch.py make 1.21 --from 1.18 --from 1.19 --from 1.20  # 多基线：每份 from 各出一个补丁 + index-<to>.json

只收录白名单里的源码/前端/扩展/文档；runtime、用户数据（data/ .env cookies.txt）、缓存、
QYingLocal.exe（启动器更新走完整包）永不进补丁。
"""
import hashlib
import json
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP_PATH = os.path.join(ROOT, "release", "清影-Windows-免安装.zip")
PKG = "清影-Windows-免安装/"
MANI_DIR = os.path.join(ROOT, "release", "manifests")
PATCH_DIR = os.path.join(ROOT, "release", "patches")
ALLOW_FILES = ("qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat", "QYingLocal.exe")
ALLOW_DIRS = ("static/", "extension/", "tools/", "vendor-media-parser/")
DENY_PARTS = ("vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
              "vendor-media-parser/cookies.txt", "__pycache__/", ".env", "/.git/")
PATCH_EXCLUDE = ()   # v1.22 起启动器 exe 也进补丁（由 v1.8+ 启动器改名让位自替换；旧启动器会自动跳过 exe）


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def allowed(rel):
    if rel in PATCH_EXCLUDE:
        return False
    if not (rel in ALLOW_FILES or any(rel.startswith(d) for d in ALLOW_DIRS)):
        return False
    low = rel.lower()
    return not any(x in low for x in DENY_PARTS)


def read_pkg():
    """读当前 zip，返回 {rel: bytes}（只含白名单文件）。"""
    out = {}
    with zipfile.ZipFile(ZIP_PATH) as z:
        for it in z.infolist():
            n = it.filename.replace("\\", "/")
            if not n.startswith(PKG) or n.endswith("/"):
                continue
            rel = n[len(PKG):]
            if allowed(rel):
                out[rel] = z.read(n)
    return out


def manifest_of(files):
    return {"files": [{"path": k, "size": len(v), "sha256": sha(v)} for k, v in sorted(files.items())]}


def cmd_snapshot(ver):
    files = read_pkg()
    os.makedirs(MANI_DIR, exist_ok=True)
    m = manifest_of(files)
    m["version"] = ver
    m["at"] = int(time.time())
    p = os.path.join(MANI_DIR, ver + ".json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    print("snapshot %s -> %s（%d 个文件）" % (ver, p, len(files)))


def cmd_make(to_ver, from_list):
    files = read_pkg()
    new = {x["path"]: x for x in manifest_of(files)["files"]}
    os.makedirs(MANI_DIR, exist_ok=True)
    os.makedirs(PATCH_DIR, exist_ok=True)
    nm = manifest_of(files)
    nm["version"] = to_ver
    nm["at"] = int(time.time())
    with open(os.path.join(MANI_DIR, to_ver + ".json"), "w", encoding="utf-8") as f:
        json.dump(nm, f, ensure_ascii=False, indent=1)

    results = []
    for from_ver in from_list:
        base_path = os.path.join(MANI_DIR, from_ver + ".json")
        if not os.path.isfile(base_path):
            print("跳过 from %s：没有该版本的基线清单 %s" % (from_ver, base_path))
            continue
        with open(base_path, encoding="utf-8") as f:
            base = json.load(f)
        old = {x["path"]: x for x in base["files"]}
        changed = sorted(k for k in new if k not in old or old[k]["sha256"] != new[k]["sha256"])
        removed = sorted(k for k in old if k not in new)
        if not changed and not removed:
            print("from %s 没有变化，不需要补丁" % from_ver)
            continue
        patch_json = {
            "version": to_ver, "from": from_ver, "date": time.strftime("%Y-%m-%d"),
            "notes": "增量补丁（from %s → %s）：只含改动过的文件，校验后由启动器在停服务状态下覆盖" % (from_ver, to_ver),
            "files": [{"path": k, "size": new[k]["size"], "sha256": new[k]["sha256"]} for k in changed],
            "remove": removed,
        }
        fname = ("QYing-Local-v%s-patch.zip" % to_ver) if len(from_list) == 1 else ("QYing-Local-v%s-from-%s-patch.zip" % (to_ver, from_ver))
        ppath = os.path.join(PATCH_DIR, fname)
        with zipfile.ZipFile(ppath, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("patch.json", json.dumps(patch_json, ensure_ascii=False, indent=1))
            for k in changed:
                z.writestr(k, files[k])
        blob = open(ppath, "rb").read()
        rec = {"from": from_ver, "file": fname, "size": len(blob), "sha256": sha(blob), "changed": changed, "removed": removed}
        results.append(rec)
        print("补丁 from %s：%s（%d 字节），改动 %d 个文件：%s" % (from_ver, fname, len(blob), len(changed), ", ".join(changed)))
        if removed:
            print("  删除文件 %d 个：%s" % (len(removed), ", ".join(removed)))
    if results:
        idx = os.path.join(PATCH_DIR, "index-%s.json" % to_ver)
        with open(idx, "w", encoding="utf-8") as f:
            json.dump({"version": to_ver, "patches": results}, f, ensure_ascii=False, indent=1)
        print("索引：%s" % idx)
        for r in results:
            print("  from %s  size=%d  sha256=%s" % (r["from"], r["size"], r["sha256"]))
    return 0 if results else 1


def main():
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "snapshot":
        cmd_snapshot(a[1])
    elif len(a) >= 2 and a[0] == "make":
        to_ver = a[1]
        froms = [a[i + 1] for i in range(len(a) - 1) if a[i] == "--from"]
        if not froms:
            print("需要至少一个 --from <版本>")
            sys.exit(2)
        sys.exit(cmd_make(to_ver, froms))
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
