#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v1.30 更新清单（version.json）模板生成与结构校验（INT-02B-08-03）。

方案 A（全量优先）：`patches=[]`、`require_full=true`。
方案 B（增量优先，v1.20–v1.30 已发布版式）：`patches[]` 非空，每条含 from/url/size/sha256。

用法：
    python3 scripts/manifest_check.py template --version 1.30 [--out PATH] [--base version.json]
    python3 scripts/manifest_check.py check release/templates/version-1.30.template.json --template
    python3 scripts/manifest_check.py check <version.json> [--expect-version 1.30] [--assets-dir DIR] [--json]

说明：
  * template 只从现有 version.json 复制非资产的发布页地址（url / url_gitee），资产字段一律留空（""/0），
    不伪造 size / sha256 / 下载地址，也不覆盖 version.json；默认写到 release/templates/。
  * check 把问题分成两类：errors（结构/格式/字段错误，任何情况都不能发布）与 todos（模板未填的资产信息，
    正式发布前必须补齐）。退出码：0 通过；1 有错误（或正式模式仍有未填项）；2 仅剩「模板未填」（配合 --template）。
  * --assets-dir DIR：目录里若有对应 zip，则按文件复算 size / sha256 与清单比对（防止抄旧版本的数值）。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import zipfile
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE_DIR = os.environ.get("QY_RELEASE_DIR") or os.path.join(ROOT, "release")
VERSION_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
QUOTED_IDENT_RE = re.compile(r'"[A-Za-z_][A-Za-z0-9_]*"')

REQUIRED_TOP = ("version", "date", "notes", "url", "url_gitee", "patches", "require_full", "zip", "macos")
REQUIRED_ZIP = ("url", "size", "sha256")
REQUIRED_MACOS = ("file", "url", "url_gitee", "size", "sha256")
ALLOWED_HOSTS = ("github.com", "githubusercontent.com", "gitee.com", "gitee.io")


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid_date(s):
    if not isinstance(s, str) or not DATE_RE.match(s):
        return False
    try:
        datetime.datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def url_ok(u):
    if not isinstance(u, str) or not u.strip():
        return False
    p = urlparse(u)
    if (p.scheme or "").lower() != "https":
        return False
    h = (p.hostname or "").lower()
    if not h:
        return False
    for base in ALLOWED_HOSTS:
        if h == base or h.endswith("." + base):
            return True
    return False


PKG = "清影-Windows-免安装/"


def _asset_path(assets_dir, name, label):
    """校验资产文件名 + 路径安全（无绝对路径、无 ..、无符号链接逃逸），返回 (path, errors)。"""
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\\" in name or os.path.isabs(name) or ".." in name:
        return None, ["%s 文件名不合法（必须是不含路径、不含 .. 的纯文件名）：%r" % (label, name)]
    base = os.path.realpath(assets_dir)
    p = os.path.join(assets_dir, name)
    if os.path.islink(p):
        return None, ["%s 不能是符号链接：%s" % (label, name)]
    real = os.path.realpath(p)
    if not (real == base or real.startswith(base + os.sep)):
        return None, ["%s 路径逃逸 assets-dir：%r" % (label, name)]
    if not os.path.isfile(p):
        return None, ["%s 对应资产不存在：%s（清单 %s）" % (label, name, label)]
    return p, []


def _inner_version(path, kind):
    """读 zip 内 qingying_web.py 的 VERSION；kind ∈ windows / macos。返回 (version, err)。"""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        return None, "不是合法的 ZIP（%s）" % e
    with zf:
        bad = zf.testzip()
        if bad is not None:
            return None, "压缩数据损坏（%s）" % bad
        names = [i.filename.replace("\\", "/") for i in zf.infolist()]
        if kind == "windows":
            entry = PKG + "qingying_web.py"
            if entry not in names:
                return None, "包内结构不符（缺少 %s）" % entry
        else:
            entry = None
            for n in names:
                if n.endswith("/app/qingying_web.py"):
                    entry = n
                    break
            if entry is None:
                return None, "包内结构不符（找不到 app/qingying_web.py）"
        text = zf.read(entry).decode("utf-8", "replace")
    mm = re.search(r"^VERSION\s*=\s*[\"']([^\"']+)[\"']", text, re.M)
    if not mm:
        return None, "包内 %s 没有 VERSION 定义" % entry
    return mm.group(1).strip(), None


def verify_assets(data, assets_dir, version=None):
    """正式资产真实性校验：两套资产都要「文件存在 + 大小一致 + SHA256 一致 + 文件名对应 + ZIP 完整 + 包内版本=清单版本」。"""
    errors, notes = [], []
    if not os.path.isdir(assets_dir):
        return ["资产目录不存在：%s" % assets_dir], notes
    m = data.get("macos") if isinstance(data.get("macos"), dict) else {}
    z = data.get("zip") if isinstance(data.get("zip"), dict) else {}

    zname = None
    zu = z.get("url")
    if isinstance(zu, str) and zu.lower().endswith(".zip"):
        zname = os.path.basename(urlparse(zu).path) or None
    mname = m.get("file") if isinstance(m.get("file"), str) and m.get("file") else None

    if not zname:
        errors.append("无法从 zip.url 得出 Windows 资产文件名（url 为空或不是 .zip）")
    if not mname:
        errors.append("macos.file 为空，无法定位 macOS 资产文件")
    if zname and mname and zname == mname:
        errors.append("zip 与 macos 指向同一个资产文件：%s（两个平台必须是不同文件）" % zname)

    for kind, label, name, size, digest in (
        ("windows", "zip", zname, z.get("size"), z.get("sha256")),
        ("macos", "macos", mname, m.get("size"), m.get("sha256")),
    ):
        if not name:
            continue
        path, errs = _asset_path(assets_dir, name, label)
        if errs:
            errors.extend(errs)
            continue
        real_size = os.path.getsize(path)
        real_sha = sha256_file(path)
        if is_int(size) and size > 0 and size != real_size:
            errors.append("%s 资产大小不符：清单 %d，实际 %d（%s）" % (label, size, real_size, name))
        if isinstance(digest, str) and HEX64_RE.match(digest) and digest.lower() != real_sha:
            errors.append("%s 资产 SHA256 不符：清单 %s，实际 %s（%s）" % (label, digest.lower(), real_sha, name))
        iv, ierr = _inner_version(path, kind)
        if ierr:
            errors.append("%s 资产 ZIP 校验失败：%s（%s）" % (label, ierr, name))
        elif version and iv != version:
            errors.append("%s 资产包内 VERSION=%s 与清单版本 %s 不一致（%s）" % (label, iv, version, name))
        else:
            notes.append("%s 资产已复算：%s size=%d sha256=%s… version=%s" % (label, name, real_size, real_sha[:12], iv))
    return errors, notes


def _no_dup_pairs(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError("重复的键：%s" % k)
        d[k] = v
    return d


def load_ordered(text):
    return json.loads(text, object_pairs_hook=_no_dup_pairs)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_manifest(data, expect_version=None, assets_dir=None, allow_template=False):
    """返回 {ok, errors[], todos[], notes[], rc}。"""
    errors, todos, notes = [], [], []

    def err(msg):
        errors.append(msg)

    def todo(msg):
        todos.append(msg)

    if not isinstance(data, dict):
        return {"ok": False, "errors": ["顶层不是 JSON 对象"], "todos": [], "notes": [], "rc": 1}

    keys = list(data.keys())
    for k in REQUIRED_TOP:
        if k not in data:
            err("缺少顶层字段：%s" % k)

    # version
    v = data.get("version")
    if not isinstance(v, str) or not VERSION_RE.match(v or ""):
        err("version 格式错误：%r（应为 1.30 / 1.30.1）" % (v,))
    elif expect_version and v != expect_version:
        err("version=%s 与期望的 %s 不一致" % (v, expect_version))

    # date
    d = data.get("date")
    if d == "" or d is None:
        todo("date 未填写（正式发布日期）")
    elif not valid_date(d):
        err("date 格式错误：%r（应为 YYYY-MM-DD 的真实日期）" % (d,))

    # notes
    n = data.get("notes")
    if not isinstance(n, str):
        err("notes 必须是字符串")
    else:
        if n == "":
            todo("notes 未填写（正式发布说明）")
        if '"' in n:
            err("notes 含英文双引号：旧 Windows C# 解析器用字符串定位键名，notes 中不得出现带引号的键名样文本")
        elif QUOTED_IDENT_RE.search(n):
            err("notes 含带引号的标识符样文本（如 \"zip\" / \"patches\"）")

    # url / url_gitee（发布页地址，非资产）
    for k in ("url", "url_gitee"):
        val = data.get(k)
        if not isinstance(val, str) or val == "":
            todo("%s 未填写" % k)
        elif not url_ok(val):
            err("%s 不是合法的 https GitHub/Gitee 地址：%r" % (k, val))

    # patches：支持两种发布形态
    #   方案 A（全量优先）：patches=[] 且 require_full=true
    #   方案 B（增量优先，v1.20–v1.30 已发布版式）：patches 非空，每条都要有 from/url/size/sha256
    ps = data.get("patches")
    scheme = "A"
    if not isinstance(ps, list):
        err("patches 必须是数组")
    else:
        scheme = "A" if len(ps) == 0 else "B"
        if scheme == "B":
            seen_from = set()
            for i, it in enumerate(ps):
                tag = "patches[%d]" % i
                if not isinstance(it, dict):
                    err("%s 必须是对象" % tag)
                    continue
                f = it.get("from")
                if not isinstance(f, str) or not VERSION_RE.match(f or ""):
                    err("%s.from 格式错误：%r" % (tag, f))
                elif f in seen_from:
                    err("%s.from=%s 重复" % (tag, f))
                else:
                    seen_from.add(f)
                if not isinstance(it.get("url"), str) or not url_ok(it.get("url")):
                    err("%s.url 不是合法的 https GitHub/Gitee 地址：%r" % (tag, it.get("url")))
                sz = it.get("size")
                if not is_int(sz) or sz <= 0:
                    err("%s.size 必须是正整数：%r" % (tag, sz))
                sh = it.get("sha256")
                if not isinstance(sh, str) or not HEX64_RE.match(sh or ""):
                    err("%s.sha256 不是 64 位十六进制：%r" % (tag, sh))

    # require_full：方案 A 必须为 true；方案 B 只要求是布尔值（v1.30 已发布版为 false + 逐版本补丁）
    rf = data.get("require_full")
    if scheme == "A":
        if rf is not True:
            err("require_full 必须为 true（方案 A 全量发布），当前 %r" % (rf,))
    elif not isinstance(rf, bool):
        err("require_full 必须是布尔值，当前 %r" % (rf,))

    # 旧单补丁字段
    if "patch" in data and data.get("patch") not in (None, "", {}, []):
        err("存在旧版顶层 patch 字段且非空（增量补丁应由 patches[] 承载）")

    # zip（Windows 完整包）
    z = data.get("zip")
    if z is not None and not isinstance(z, dict):
        err("zip 必须是对象")
    elif isinstance(z, dict):
        for k in REQUIRED_ZIP:
            if k not in z:
                err("zip 缺少字段：%s" % k)
        zu = z.get("url")
        if zu == "" or zu is None:
            todo("zip.url 未填写")
        elif not isinstance(zu, str) or not url_ok(zu):
            err("zip.url 不是合法的 https GitHub/Gitee 地址：%r" % (zu,))
        zs = z.get("size")
        if not is_int(zs):
            err("zip.size 必须是整数：%r" % (zs,))
        elif zs < 0:
            err("zip.size 不能为负：%r" % (zs,))
        elif zs == 0:
            todo("zip.size 未填写（0）")
        zh = z.get("sha256")
        if not isinstance(zh, str):
            err("zip.sha256 必须是字符串")
        elif zh == "":
            todo("zip.sha256 未填写")
        elif not HEX64_RE.match(zh):
            err("zip.sha256 不是 64 位十六进制：%r" % (zh,))
        zg = z.get("url_gitee")
        if zg in (None, ""):
            todo("zip.url_gitee 未填写（Gitee 完整包地址）")
        elif not isinstance(zg, str) or not url_ok(zg):
            err("zip.url_gitee 不是合法的 https GitHub/Gitee 地址：%r" % (zg,))

    # macos
    m = data.get("macos")
    if m is not None and not isinstance(m, dict):
        err("macos 必须是对象")
    elif isinstance(m, dict):
        if "zip" in m:
            err("macos 内不得嵌套 zip 对象（必须扁平，避免旧解析器误定位）")
        for k, val in m.items():
            if isinstance(val, (dict, list)):
                err("macos.%s 必须是标量（macos 必须为扁平对象）" % k)
        for k in REQUIRED_MACOS:
            if k not in m:
                err("macos 缺少字段：%s" % k)
        mf = m.get("file")
        if mf in (None, ""):
            todo("macos.file 未填写")
        elif not isinstance(mf, str) or "/" in mf or "\\" in mf or not mf.lower().endswith(".zip"):
            err("macos.file 必须是 zip 文件名（不含路径）：%r" % (mf,))
        mu = m.get("url")
        if mu in (None, ""):
            todo("macos.url 未填写")
        elif not isinstance(mu, str) or not url_ok(mu):
            err("macos.url 不是合法的 https GitHub/Gitee 地址：%r" % (mu,))
        mg = m.get("url_gitee")
        if mg in (None, ""):
            notes.append("macos.url_gitee 为空（允许：备用地址可选，但 Gitee 发布时应补齐）")
        elif not isinstance(mg, str) or not url_ok(mg):
            err("macos.url_gitee 不是合法的 https GitHub/Gitee 地址：%r" % (mg,))
        ms = m.get("size")
        if not is_int(ms):
            err("macos.size 必须是正整数：%r" % (ms,))
        elif ms < 0:
            err("macos.size 不能为负：%r" % (ms,))
        elif ms == 0:
            todo("macos.size 未填写（0）")
        mh = m.get("sha256")
        if not isinstance(mh, str):
            err("macos.sha256 必须是字符串")
        elif mh == "":
            todo("macos.sha256 未填写")
        elif not HEX64_RE.match(mh):
            err("macos.sha256 不是 64 位十六进制：%r" % (mh,))

    # patches_macos（MAC-03：macOS 增量补丁，可选出现；出现即严格校验）
    pm = data.get("patches_macos")
    if pm is not None:
        if not isinstance(pm, list):
            err("patches_macos 必须是数组")
        else:
            seen_from = set()
            for i, it in enumerate(pm):
                tag = "patches_macos[%d]" % i
                if not isinstance(it, dict):
                    err("%s 必须是对象" % tag)
                    continue
                f = it.get("from")
                t = it.get("to")
                if not isinstance(f, str) or not VERSION_RE.match(f or ""):
                    err("%s.from 格式错误：%r" % (tag, f))
                if not isinstance(t, str) or not VERSION_RE.match(t or ""):
                    err("%s.to 格式错误：%r" % (tag, t))
                elif isinstance(v, str) and t != v:
                    err("%s.to=%s 与清单 version=%s 不一致" % (tag, t, v))
                if isinstance(f, str) and isinstance(t, str) and f in seen_from:
                    err("%s.from=%s 重复" % (tag, f))
                if isinstance(f, str):
                    seen_from.add(f)
                if not isinstance(it.get("url"), str) or not url_ok(it.get("url")):
                    err("%s.url 不是合法的 https GitHub/Gitee 地址：%r" % (tag, it.get("url")))
                g = it.get("url_gitee")
                if g not in (None, "") and (not isinstance(g, str) or not url_ok(g)):
                    err("%s.url_gitee 不是合法的 https GitHub/Gitee 地址：%r" % (tag, g))
                sz = it.get("size")
                if sz is not None and (not is_int(sz) or sz <= 0):
                    err("%s.size 必须是正整数：%r" % (tag, sz))
                sh = it.get("sha256")
                if not isinstance(sh, str) or not HEX64_RE.match(sh or ""):
                    err("%s.sha256 不是 64 位十六进制：%r" % (tag, sh))
                ml = it.get("min_launcher")
                if ml is not None and (not isinstance(ml, str) or not VERSION_RE.match(ml)):
                    err("%s.min_launcher 格式错误：%r" % (tag, ml))

    # macos_launcher（MAC-03：启动器独立升级资产，可选出现）
    ml_obj = data.get("macos_launcher")
    if ml_obj is not None:
        if not isinstance(ml_obj, dict):
            err("macos_launcher 必须是对象")
        else:
            lv = ml_obj.get("version")
            if not isinstance(lv, str) or not VERSION_RE.match(lv or ""):
                err("macos_launcher.version 格式错误：%r" % (lv,))
            if not isinstance(ml_obj.get("url"), str) or not url_ok(ml_obj.get("url")):
                err("macos_launcher.url 不是合法的 https GitHub/Gitee 地址：%r" % (ml_obj.get("url"),))
            g = ml_obj.get("url_gitee")
            if g not in (None, "") and (not isinstance(g, str) or not url_ok(g)):
                err("macos_launcher.url_gitee 不是合法的 https GitHub/Gitee 地址：%r" % (g,))
            sz = ml_obj.get("size")
            if sz is not None and (not is_int(sz) or sz <= 0):
                err("macos_launcher.size 必须是正整数：%r" % (sz,))
            sh = ml_obj.get("sha256")
            if not isinstance(sh, str) or not HEX64_RE.match(sh or ""):
                err("macos_launcher.sha256 不是 64 位十六进制：%r" % (sh,))

    # 字段顺序：macos 必须位于 zip 之后；patches_macos / macos_launcher 必须位于 macos 之后
    for later in ("patches_macos", "macos_launcher"):
        if later in keys and "macos" in keys and keys.index(later) < keys.index("macos"):
            err("%s 必须写在 macos 之后（macOS 更新器按顺序读取清单）" % later)

    # 字段顺序：macos 必须位于 zip 之后
    if "zip" in keys and "macos" in keys and keys.index("macos") < keys.index("zip"):
        err("macos 必须写在 zip 之后（旧 Windows C# 解析器按文本顺序定位 zip 段）")

    # 资产真实性（传入 assets_dir 时执行；plan 正式候选强制传入）
    if assets_dir:
        eff_ver = expect_version if (isinstance(expect_version, str) and expect_version) else (v if isinstance(v, str) else None)
        aerrs, anotes = verify_assets(data, assets_dir, eff_ver)
        errors.extend(aerrs)
        notes.extend(anotes)

    ok = (not errors) and (allow_template or not todos)
    rc = 0
    if errors:
        rc = 1
    elif todos:
        rc = 2 if allow_template else 1
    return {"ok": ok, "errors": errors, "todos": todos, "notes": notes, "rc": rc}


def build_template(version, base_path):
    base = {}
    if base_path and os.path.isfile(base_path):
        with open(base_path, encoding="utf-8") as f:
            base = json.load(f)
    url = base.get("url") if isinstance(base.get("url"), str) and url_ok(base.get("url")) else ""
    url_g = base.get("url_gitee") if isinstance(base.get("url_gitee"), str) and url_ok(base.get("url_gitee")) else ""
    tpl = {
        "version": version,
        "date": "",
        "notes": "",
        "url": url,
        "url_gitee": url_g,
        "patches": [],
        "require_full": True,
        "zip": {"url": "", "size": 0, "sha256": "", "url_gitee": ""},
        "macos": {"file": "", "url": "", "url_gitee": "", "size": 0, "sha256": ""},
    }
    return tpl


def render(res, path):
    print("清单：%s" % path)
    if res["errors"]:
        print("  错误（%d）：" % len(res["errors"]))
        for e in res["errors"]:
            print("    ✗ " + e)
    if res["todos"]:
        print("  模板未填资产信息（%d）：" % len(res["todos"]))
        for t in res["todos"]:
            print("    ○ " + t)
    for n in res.get("notes", []):
        print("  · " + n)
    if res["rc"] == 0:
        print("  结论：通过（正式清单）")
    elif res["rc"] == 2:
        print("  结论：结构正确，但资产信息未填写 —— 模板，不可用于发布")
    else:
        print("  结论：失败")


def main(argv=None):
    p = argparse.ArgumentParser(prog="manifest_check.py", description="v1.30 更新清单模板与校验")
    sub = p.add_subparsers(dest="cmd")

    tp = sub.add_parser("template", help="生成 version.json 模板（不覆盖现有 version.json）")
    tp.add_argument("--version", required=True)
    tp.add_argument("--out", default=None, help="输出路径（默认 release/templates/version-<ver>.template.json）")
    tp.add_argument("--base", default=os.path.join(ROOT, "version.json"), help="复制发布页地址的参考清单")

    cp = sub.add_parser("check", help="校验一个 version.json（或模板）")
    cp.add_argument("path")
    cp.add_argument("--template", action="store_true", help="允许未填资产信息（仅检查结构）")
    cp.add_argument("--expect-version", default=None)
    cp.add_argument("--assets-dir", default=None, help="按目录里的实际 zip 复算 size / sha256 比对")
    cp.add_argument("--json", action="store_true")

    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    if a.cmd == "template":
        if not VERSION_RE.match(a.version):
            print("错误：--version 格式错误：%r" % a.version, file=sys.stderr)
            return 1
        tpl = build_template(a.version, a.base)
        out = a.out or os.path.join(RELEASE_DIR, "templates", "version-%s.template.json" % a.version)
        out = os.path.abspath(out)
        if os.path.abspath(out) == os.path.abspath(os.path.join(ROOT, "version.json")):
            print("错误：拒绝覆盖正式 version.json，请换 --out", file=sys.stderr)
            return 1
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(tpl, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("模板已写入：%s（资产字段留空，未填任何 size/sha256/下载地址）" % out)
        print("字段顺序：%s" % " → ".join(tpl.keys()))
        return 0
    if a.cmd == "check":
        if not os.path.isfile(a.path):
            print("错误：清单不存在：%s" % a.path, file=sys.stderr)
            return 1
        try:
            with open(a.path, encoding="utf-8") as f:
                data = load_ordered(f.read())
        except ValueError as e:
            print("错误：清单不是合法 JSON：%s" % e, file=sys.stderr)
            return 1
        res = check_manifest(data, expect_version=a.expect_version, assets_dir=a.assets_dir, allow_template=a.template)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            render(res, a.path)
        return res["rc"]
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
