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
    python scripts/build_patch.py snapshot 1.27
    python scripts/build_patch.py snapshot 1.30 --zip release/QYing-Local-v1.30-windows-portable.zip
    python scripts/build_patch.py make 1.30 --recent 5
    python scripts/build_patch.py make 1.30 --from 1.27 --from 1.28
    python scripts/build_patch.py make 1.30 --recent 5 --require-full
输出 release/manifests/<ver>.json 与 release/patches/index-<ver>.json
（index：version / zip{size,sha256} / patches[] / rejected[]，patches[] 每条带 runtime）。

输入 ZIP 的约定（INT-02B-08-02 起）：
  * --zip 不指定时只认 release/QYing-Local-v<ver>-windows-portable.zip（按目标版本号推导），
    不扫描目录、不做模糊匹配；找不到就报错并列出目录内现有 zip，由人明确指定。
  * 打开后必须通过 ZIP 完整性检查、顶层目录为「清影-Windows-免安装/」、含 qingying_web.py，
    且包内 qingying_web.py 的 VERSION 必须等于目标版本；否则拒绝生成 Manifest / 补丁。
  * 环境变量 QY_RELEASE_DIR 可覆盖 release/ 目录（测试用）；也可用全局参数 --release-dir。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE_DIR = os.environ.get("QY_RELEASE_DIR") or os.path.join(ROOT, "release")
ZIP_PATH = os.path.join(RELEASE_DIR, "QYing-Local-v0.0-windows-portable.zip")  # 由 resolve_zip 设置
PKG = "清影-Windows-免安装/"
ZIP_NAME_PATTERN = "QYing-Local-v%s-windows-portable.zip"
MANI_DIR = os.path.join(RELEASE_DIR, "manifests")
PATCH_DIR = os.path.join(RELEASE_DIR, "patches")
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


class BuildError(Exception):
    """输入 / 环境不满足约定：直接拒绝，不做猜测。"""


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


# --------------------------------------------------------------------------- ZIP 解析与校验


def resolve_zip(ver, zip_arg=None):
    """确定要读的 Windows 安装包：--zip 优先；否则按目标版本推导唯一默认路径，绝不模糊选包。"""
    if zip_arg:
        p = os.path.abspath(zip_arg)
        if not os.path.isfile(p):
            raise BuildError("Windows 安装包不存在：%s" % p)
        return p
    p = os.path.join(RELEASE_DIR, ZIP_NAME_PATTERN % ver)
    if os.path.isfile(p):
        return p
    others = sorted(f for f in os.listdir(RELEASE_DIR) if f.lower().endswith(".zip")) if os.path.isdir(RELEASE_DIR) else []
    hint = "；目录内现有 zip：%s（脚本不会自动猜测，请用 --zip 明确指定）" % ", ".join(others[:8]) if others else ""
    raise BuildError("找不到版本 %s 的 Windows 安装包：%s%s" % (ver, p, hint))


def validate_pkg(zip_path, expect_ver):
    """校验 ZIP 完整性与包内版本，返回包内 qingying_web.py 的 VERSION。"""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as e:
        raise BuildError("Windows 安装包不是合法的 ZIP：%s（%s）" % (zip_path, e))
    with zf:
        bad = zf.testzip()
        if bad is not None:
            raise BuildError("Windows 安装包压缩数据损坏（%s）：%s" % (bad, zip_path))
        names = [i.filename.replace("\\", "/") for i in zf.infolist()]
        if not any(n.startswith(PKG) for n in names):
            raise BuildError("Windows 安装包目录结构不符合预期：没有以 %s 开头的条目（%s）" % (PKG, zip_path))
        entry = PKG + "qingying_web.py"
        found = entry if entry in names else None
        if found is None:
            raise BuildError("Windows 安装包缺少 %s（%s）" % (entry, zip_path))
        text = zf.read(found).decode("utf-8", "replace")
    m = re.search(r"^VERSION\s*=\s*[\"']([^\"']+)[\"']", text, re.M)
    if not m:
        raise BuildError("包内 %s 没有 VERSION 定义，无法确认版本：%s" % (entry, zip_path))
    inner = m.group(1).strip()
    if str(expect_ver).strip() and inner != str(expect_ver).strip():
        raise BuildError("包内版本 %s 与目标版本 %s 不一致，拒绝生成 Manifest / 补丁：%s" % (inner, expect_ver, zip_path))
    return inner


def read_pkg(zip_path=None):
    """读当前 zip，返回 {rel: bytes}（只含允许进补丁的白名单文件）。"""
    path = zip_path or ZIP_PATH
    out = {}
    with zipfile.ZipFile(path) as z:
        for it in z.infolist():
            n = it.filename.replace("\\", "/")
            if not n.startswith(PKG) or n.endswith("/"):
                continue
            rel = n[len(PKG):]
            if allowed(rel):
                out[rel] = z.read(n)
    return out


def read_runtime_tag(zip_path=None):
    """runtime 指纹 = 包内 runtime/ 目录所有条目的 name:crc:size 摘要（不解压，几毫秒）。
    换了 Python / 依赖 / ffmpeg / qjs 任一文件指纹就会变，规则 B 据此自动改走全量。"""
    path = zip_path or ZIP_PATH
    with zipfile.ZipFile(path) as z:
        parts = []
        for it in z.infolist():
            n = it.filename.replace("\\", "/")
            if n.startswith(PKG + "runtime/") and not n.endswith("/"):
                parts.append("%s:%08x:%d" % (n[len(PKG):], it.CRC, it.file_size))
    if not parts:
        raise BuildError("Windows 安装包内没有 runtime/ 目录，无法计算 runtime 指纹：%s" % path)
    parts.sort()
    return "rt-" + hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:12]


def manifest_of(files):
    return {"files": [{"path": k, "size": len(v), "sha256": sha(v)} for k, v in sorted(files.items())]}


def new_meta(ver, files, zip_path=None):
    maj, mn = vparse(ver)
    m = manifest_of(files)
    m.update({"version": ver, "major": maj, "minor": mn, "runtime": read_runtime_tag(zip_path),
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


def _write_json(path, obj):
    """原子写 JSON：tempfile.mkstemp 生成进程/线程唯一临时名 → 完整写入 + fsync → os.replace。
    只清理自己创建的临时文件；失败时原目标文件保持原样。"""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def cmd_snapshot(ver, zip_arg=None):
    zp = resolve_zip(ver, zip_arg)
    inner = validate_pkg(zp, ver)
    files = read_pkg(zp)
    if not files:
        raise BuildError("包内没有任何允许进补丁的文件：%s" % zp)
    os.makedirs(MANI_DIR, exist_ok=True)
    m = new_meta(ver, files, zp)
    out = os.path.join(MANI_DIR, ver + ".json")
    _write_json(out, m)
    print("snapshot %s（包内 VERSION=%s）-> %s" % (ver, inner, out))
    print("  %d 个文件，runtime=%r，launcher=%s，proto=%s" % (len(files), m["runtime"], m["launcher"], m["proto"]))
    print("  zip size=%d sha256=%s" % (os.path.getsize(zp), file_sha256(zp)))
    print("  manifest sha256=%s" % file_sha256(out))
    return out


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


def cmd_make(to_ver, from_list, require_full=False, zip_arg=None):
    zp = resolve_zip(to_ver, zip_arg)
    validate_pkg(zp, to_ver)
    files = read_pkg(zp)
    new = new_meta(to_ver, files, zp)
    new_map = {x["path"]: x for x in new["files"]}
    os.makedirs(MANI_DIR, exist_ok=True)
    os.makedirs(PATCH_DIR, exist_ok=True)
    _write_json(os.path.join(MANI_DIR, to_ver + ".json"), new)
    zip_blob = open(zp, "rb").read()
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
        fd_t, ptmp = tempfile.mkstemp(prefix=os.path.basename(ppath) + ".", suffix=".tmp", dir=PATCH_DIR)
        os.close(fd_t)
        try:
            with zipfile.ZipFile(ptmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                z.writestr("patch.json", json.dumps(patch_json, ensure_ascii=False, indent=1))
                for k in changed:
                    z.writestr(k, files[k])
            blob = open(ptmp, "rb").read()
        except Exception:
            if os.path.exists(ptmp):
                os.remove(ptmp)
            raise
        # 规则 E：补丁不能臃肿
        if len(blob) > MAX_PATCH_BYTES or (zip_size and len(blob) / float(zip_size) > MAX_PATCH_RATIO):
            os.remove(ptmp)
            reason = "补丁 %d 字节，超过上限（≤ %d 字节且 ≤ 全量的 %.0f%%）" % (len(blob), MAX_PATCH_BYTES, MAX_PATCH_RATIO * 100)
            rejected.append({"from": from_ver, "reasons": [reason]})
            print("✗ from %s：%s" % (from_ver, reason))
            continue
        os.replace(ptmp, ppath)   # 原子落盘：中断不会留下半成品 patch zip
        # runtime 取自目标包实际复算（规则 B 已保证与基线相等），供 version.json 的 patches[].runtime 直接引用
        rec = {"from": from_ver, "file": fname, "size": len(blob), "sha256": sha(blob),
               "runtime": new["runtime"], "changed": changed, "removed": removed}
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
    _write_json(ip, idx)
    print("索引：%s（%d 份可用补丁 / %d 份被拒）" % (ip, len(accepted), len(rejected)))
    print("zip size=%d sha256=%s" % (zip_size, zip_sha))
    return 0


def _set_release_dir(d):
    global RELEASE_DIR, MANI_DIR, PATCH_DIR, ZIP_PATH
    RELEASE_DIR = os.path.abspath(d)
    MANI_DIR = os.path.join(RELEASE_DIR, "manifests")
    PATCH_DIR = os.path.join(RELEASE_DIR, "patches")
    ZIP_PATH = os.path.join(RELEASE_DIR, "QYing-Local-v0.0-windows-portable.zip")


def build_parser():
    p = argparse.ArgumentParser(prog="build_patch.py", description="清影增量补丁与 Manifest 生成")
    p.add_argument("--release-dir", default=None, help="release 目录（默认 <repo>/release，或环境变量 QY_RELEASE_DIR）")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("snapshot", help="把指定 Windows 包的清单写成 release/manifests/<ver>.json")
    sp.add_argument("version")
    sp.add_argument("--zip", dest="zip_path", default=None, help="Windows 安装包路径（默认 release/QYing-Local-v<ver>-windows-portable.zip）")

    mp = sub.add_parser("make", help="生成补丁与 index-<ver>.json")
    mp.add_argument("version")
    mp.add_argument("--zip", dest="zip_path", default=None, help="Windows 安装包路径（默认 release/QYing-Local-v<ver>-windows-portable.zip）")
    mp.add_argument("--from", dest="froms", action="append", default=[], help="基线版本（可多次）")
    mp.add_argument("--recent", type=int, default=None, help="自动选最近 N 个同主版本基线")
    mp.add_argument("--require-full", action="store_true", help="强制全量：所有基线都拒绝出补丁")
    return p


def main(argv=None):
    parser = build_parser()
    a = parser.parse_args(argv)
    if not a.cmd:
        parser.print_help()
        return 2
    if a.release_dir:
        _set_release_dir(a.release_dir)
    try:
        if a.cmd == "snapshot":
            cmd_snapshot(a.version, a.zip_path)
            return 0
        if a.cmd == "make":
            froms = list(a.froms)
            if a.recent is not None:
                froms = recent_versions(a.version, a.recent)
                print("--recent %d → 候选基线：%s" % (a.recent, ", ".join(froms) or "（无）"))
            if not froms:
                print("需要至少一个 --from <版本> 或 --recent N", file=sys.stderr)
                return 2
            return cmd_make(a.version, froms, require_full=a.require_full, zip_arg=a.zip_path)
    except BuildError as e:
        print("错误：%s" % e, file=sys.stderr)
        return 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
