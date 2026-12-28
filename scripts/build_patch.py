# -*- coding: utf-8 -*-
"""清影增量补丁 v3 · 按「更新规则」决定哪些基线可以出补丁。

规则（A–F，全部满足才出增量补丁，否则只给完整包）：
  A 同主版本（1.x → 1.x；跨主版本一律全量）
  B runtime 标记一致（改 Python / 依赖 / ffmpeg / qjs 就换 runtime 标记 → 自动全量）
  C 基线自带的启动器版本 ≥ LAUNCHER_MIN（v1.8，能自替换 exe），否则全量
  D 窗口：基线在最近 MAX_GAP(=5) 个正式版之内
  E 补丁不臃肿：≤ 全量 zip 的 20% 且 ≤ 5 MB
  F 本次没有 --require-full（发版时遇到数据格式迁移 / 扩展权限变化 / 结构大改时手动打开）

用法（项目根目录）：
    python scripts/build_patch.py snapshot 1.26
    python scripts/build_patch.py make 1.26 --recent 5            # 自动挑最近 5 个同主版本基线
    python scripts/build_patch.py make 1.26 --from 1.24 --from 1.25
    python scripts/build_patch.py make 1.26 --recent 5 --require-full
输出 release/patches/index-<ver>.json（version / zip{size,sha256} / patches[] / rejected[]）。
"""
import hashlib
import json
import os
import re
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIP_PATH = os.path.join(ROOT, "release", "清影-Windows-免安装.zip")
PKG = "清影-Windows-免安装/"
MANI_DIR = os.path.join(ROOT, "release", "manifests")
PATCH_DIR = os.path.join(ROOT, "release", "patches")
CS_PATH = os.path.join(ROOT, "launcher", "QYingLocal.cs")

ALLOW_FILES = ("qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat", "QYingLocal.exe")
ALLOW_DIRS = ("static/", "extension/", "tools/", "vendor-media-parser/")
DENY_PARTS = ("vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
              "vendor-media-parser/cookies.txt", "__pycache__/", ".env", "/.git/")
PATCH_EXCLUDE = ()

MAX_GAP = 5
MAX_PATCH_RATIO = 0.20
MAX_PATCH_BYTES = 5 * 1024 * 1024
PATCH_PROTO = 2
LAUNCHER_MIN = "v1.8"
LAUNCHER_BY_VERSION = {
    "1.17": "v1.6", "1.18": "v1.6", "1.19": "v1.7", "1.20": "v1.7", "1.21": "v1.8",
    "1.22": "v1.9", "1.23": "v1.10", "1.24": "v1.11", "1.25": "v1.11",
}


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def vparse(v):
    m = re.match(r"^v?(\d+)\.(\d+)", str(v or "").strip())
    if not m:
        return (0, 0)
    return (int(m.group(1)), int(m.group(2)))


def vcmp(a, b):
    pa, pb = vparse(a), vparse(b)
    return (pa > pb) - (pa < pb)


def launcher_version_from_source():
    try:
        with open(CS_PATH, encoding="utf-8", errors="ignore") as f:
            m = re.search(r'LauncherVersion\s*=\s*"([^"]+)"', f.read())
        if m:
            return m.group(1)
    except OSError:
        pass
    return ""


def allowed(rel):
    if rel in PATCH_EXCLUDE:
        return False
    if not (rel in ALLOW_FILES or any(rel.startswith(d) for d in ALLOW_DIRS)):
        return False
    low = rel.lower()
    return not any(x in low for x in DENY_PARTS)


def read_pkg():
    """读当前 zip，返回 {rel: bytes}（只含允许进补丁的白名单文件）。"""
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


def read_runtime_tag():
    """runtime 指纹 = 包内 runtime/ 目录所有条目的 name:crc:size 摘要（不解压，几毫秒）。
    换了 Python / 依赖 / ffmpeg / qjs 任一文件指纹就会变，规则 B 据此自动改走全量。"""
    try:
        with zipfile.ZipFile(ZIP_PATH) as z:
            parts = []
            for it in z.infolist():
                n = it.filename.replace("\\", "/")
                if n.startswith(PKG + "runtime/") and not n.endswith("/"):
                    parts.append("%s:%08x:%d" % (n[len(PKG):], it.CRC, it.file_size))
        if not parts:
            return ""
        parts.sort()
        return "rt-" + hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:12]
    except Exception:
        return ""


def manifest_of(files):
    return {"files": [{"path": k, "size": len(v), "sha256": sha(v)} for k, v in sorted(files.items())]}


def new_meta(ver, files):
    maj, mn = vparse(ver)
    m = manifest_of(files)
    m.update({"version": ver, "major": maj, "minor": mn, "runtime": read_runtime_tag(),
              "launcher": launcher_version_from_source() or LAUNCHER_BY_VERSION.get(ver, ""),
              "proto": PATCH_PROTO, "at": int(time.time())})
    return m


def load_meta(ver):
    with open(os.path.join(MANI_DIR, ver + ".json"), encoding="utf-8") as f:
        m = json.load(f)
    maj, mn = vparse(ver)
    m.setdefault("major", maj)
    m.setdefault("minor", mn)
    m.setdefault("runtime", "")
    m.setdefault("launcher", LAUNCHER_BY_VERSION.get(ver, ""))
    m.setdefault("proto", PATCH_PROTO)
    return m


def cmd_snapshot(ver):
    files = read_pkg()
    os.makedirs(MANI_DIR, exist_ok=True)
    m = new_meta(ver, files)
    with open(os.path.join(MANI_DIR, ver + ".json"), "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    print("snapshot %s -> %s（%d 个文件，runtime=%r，launcher=%s）" % (
        ver, os.path.join(MANI_DIR, ver + ".json"), len(files), m["runtime"], m["launcher"]))


def eligible_reasons(base, new, require_full):
    r = []
    if require_full:
        r.append("本次标记 require_full（强制全量）")
        return r
    bmaj, bmin = vparse(base["version"])
    nmaj, nmin = vparse(new["version"])
    if bmaj != nmaj:
        r.append("跨主版本 %d.x → %d.x" % (bmaj, nmaj))
    if (base.get("runtime") or "") != (new.get("runtime") or ""):
        r.append("runtime 不同（%r → %r）" % (base.get("runtime") or "", new.get("runtime") or ""))
    if vcmp(base.get("launcher") or "", LAUNCHER_MIN) < 0:
        r.append("基线启动器 %s < %s（不能自更新 exe）" % (base.get("launcher") or "?", LAUNCHER_MIN))
    if nmin - bmin > MAX_GAP:
        r.append("落后 %d 个版本，超过窗口 %d" % (nmin - bmin, MAX_GAP))
    if int(base.get("proto") or 0) != PATCH_PROTO:
        r.append("补丁协议不同（%s ≠ %s）" % (base.get("proto"), PATCH_PROTO))
    return r


def recent_versions(to_ver, n):
    """列出所有已有基线里、版本低于 to_ver、同主版本的最近 n 个版本（按 minor 降序）。"""
    tmaj, tmin = vparse(to_ver)
    cands = []
    if os.path.isdir(MANI_DIR):
        for fn in os.listdir(MANI_DIR):
            if not fn.endswith(".json"):
                continue
            v = fn[:-5]
            maj, mn = vparse(v)
            if maj == tmaj and mn < tmin:
                cands.append((mn, v))
    cands.sort(reverse=True)
    return [v for _, v in cands[:n]]


def cmd_make(to_ver, from_list, require_full=False):
    files = read_pkg()
    new = new_meta(to_ver, files)
    new_map = {x["path"]: x for x in new["files"]}
    os.makedirs(MANI_DIR, exist_ok=True)
    os.makedirs(PATCH_DIR, exist_ok=True)
    with open(os.path.join(MANI_DIR, to_ver + ".json"), "w", encoding="utf-8") as f:
        json.dump(new, f, ensure_ascii=False, indent=1)
    zip_blob = open(ZIP_PATH, "rb").read()
    zip_sha, zip_size = sha(zip_blob), len(zip_blob)

    accepted, rejected = [], []
    for from_ver in from_list:
        bp = os.path.join(MANI_DIR, from_ver + ".json")
        if not os.path.isfile(bp):
            rejected.append({"from": from_ver, "reasons": ["没有该版本的基线清单"]})
            print("✗ from %s：没有基线清单，跳过" % from_ver)
            continue
        base = load_meta(from_ver)
        reasons = eligible_reasons(base, new, require_full)
        if reasons:
            rejected.append({"from": from_ver, "reasons": reasons})
            print("✗ from %s：%s" % (from_ver, "；".join(reasons)))
            continue
        old = {x["path"]: x for x in base["files"]}
        changed = sorted(k for k in new_map if k not in old or old[k]["sha256"] != new_map[k]["sha256"])
        removed = sorted(k for k in old if k not in new_map)
        if not changed and not removed:
            rejected.append({"from": from_ver, "reasons": ["与目标版本内容完全一致"]})
            print("· from %s：没有差异，跳过" % from_ver)
            continue
        patch_json = {
            "version": to_ver, "from": from_ver, "date": time.strftime("%Y-%m-%d"),
            "proto": PATCH_PROTO,
            "notes": "增量补丁（%s → %s）：只含改动过的文件，校验后由启动器在停服务状态下覆盖" % (from_ver, to_ver),
            "files": [{"path": k, "size": new_map[k]["size"], "sha256": new_map[k]["sha256"]} for k in changed],
            "remove": removed,
        }
        fname = "QYing-Local-v%s-from-%s-patch.zip" % (to_ver, from_ver)
        ppath = os.path.join(PATCH_DIR, fname)
        with zipfile.ZipFile(ppath, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            z.writestr("patch.json", json.dumps(patch_json, ensure_ascii=False, indent=1))
            for k in changed:
                z.writestr(k, files[k])
        blob = open(ppath, "rb").read()
        # 规则 E：补丁不能臃肿
        if len(blob) > MAX_PATCH_BYTES or (zip_size and len(blob) / float(zip_size) > MAX_PATCH_RATIO):
            os.remove(ppath)
            reason = "补丁 %d 字节，超过上限（≤ %d 字节且 ≤ 全量的 %.0f%%）" % (len(blob), MAX_PATCH_BYTES, MAX_PATCH_RATIO * 100)
            rejected.append({"from": from_ver, "reasons": [reason]})
            print("✗ from %s：%s" % (from_ver, reason))
            continue
        rec = {"from": from_ver, "file": fname, "size": len(blob), "sha256": sha(blob), "changed": changed, "removed": removed}
        accepted.append(rec)
        print("✓ from %s：%s（%d 字节，%d 个文件：%s）" % (from_ver, fname, len(blob), len(changed), ", ".join(changed)))

    idx = {
        "version": to_ver, "major": new["major"], "minor": new["minor"],
        "runtime": new["runtime"], "launcher": new["launcher"], "proto": PATCH_PROTO,
        "max_gap": MAX_GAP, "require_full": bool(require_full),
        "zip": {"size": zip_size, "sha256": zip_sha},
        "patches": accepted, "rejected": rejected,
    }
    ip = os.path.join(PATCH_DIR, "index-%s.json" % to_ver)
    with open(ip, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=1)
    print("索引：%s（%d 份可用补丁 / %d 份被拒）" % (ip, len(accepted), len(rejected)))
    print("zip size=%d sha256=%s" % (zip_size, zip_sha))
    return 0


def main():
    a = sys.argv[1:]
    if len(a) >= 2 and a[0] == "snapshot":
        cmd_snapshot(a[1])
        return
    if len(a) >= 2 and a[0] == "make":
        to_ver = a[1]
        froms = [a[i + 1] for i in range(len(a) - 1) if a[i] == "--from"]
        if "--recent" in a:
            n = int(a[a.index("--recent") + 1])
            froms = recent_versions(to_ver, n)
            print("--recent %d → 候选基线：%s" % (n, ", ".join(froms) or "（无）"))
        if not froms:
            print("需要至少一个 --from <版本> 或 --recent N")
            sys.exit(2)
        sys.exit(cmd_make(to_ver, froms, require_full=("--require-full" in a)))
    print(__doc__)
    sys.exit(2)


if __name__ == "__main__":
    main()
