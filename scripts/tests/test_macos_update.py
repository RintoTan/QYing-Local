#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MAC-03-B · macOS 原生更新系统测试（本机 macOS 真实执行）

分三层（全部为真实执行，不用 mock 代替文件操作）：
  A. scripts/mac_patch.py：白名单与 Swift 核心交叉校验、确定性补丁构建、verify、非法输入拒绝
  B. scripts/manifest_check.py：patches_macos / macos_launcher 新字段校验与字段顺序
  C. 更新核心（Swift QyUpdateCore.swift，经 cli/main.swift 编译成无界面 qyupdate-cli）：
     在 /tmp 沙箱里真实执行 补丁更新 / 完整包更新 / 校验失败 / 路径穿越 / 符号链接 / 受保护路径 /
     健康检查失败回滚 / 闸门占用 / 锁占用与陈旧锁接管 / 崩溃恢复（两方向）/ 连续升级

依赖：本机 swiftc（编译一次，缓存在 /tmp/qy_mac_cli_cache）。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import mac_patch  # noqa: E402
import manifest_check  # noqa: E402

LAUNCHER_DIR = os.path.join(ROOT, "launcher", "macos")
CLI_CACHE = "/tmp/qy_mac_cli_cache"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def build_cli():
    """编译 qyupdate-cli（QyUpdateCore.swift + cli/main.swift），已存在且比源码新则复用。"""
    os.makedirs(CLI_CACHE, exist_ok=True)
    out = os.path.join(CLI_CACHE, "qyupdate-cli")
    srcs = [os.path.join(LAUNCHER_DIR, "QyUpdateCore.swift"),
            os.path.join(LAUNCHER_DIR, "cli", "main.swift")]
    if os.path.exists(out) and all(os.path.getmtime(out) >= os.path.getmtime(s) for s in srcs):
        return out
    r = subprocess.run(["swiftc", "-O", "-swift-version", "5", "-o", out] + srcs,
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError("swiftc 编译 qyupdate-cli 失败：\n" + r.stderr[-3000:])
    return out


def write_tree(root, version, extra=None, drop=()):
    """造一棵 app 树（安装根目录=root，app 目录=root/app）。返回 root。"""
    app = os.path.join(root, "app")
    files = {
        "qingying_web.py": 'VERSION = "%s"\nVERSION_DATE = "2027-01-01"\n# v%s\n' % (version, version),
        "qingying_run.py": "# runner %s\n" % version,
        "static/index.html": "<html><body>v%s</body></html>\n" % version,
        "static/app.js": "console.log('%s');\n" % version,
        "static/old-page.html": "<p>legacy %s</p>\n" % version,
        "vendor-media-parser/app.py": "# parser %s\n" % version,
        "README-macOS.txt": "清影 macOS 源码包 v%s\n" % version,
    }
    if extra:
        files.update(extra)
    for rel, text in files.items():
        if rel in drop:
            continue
        p = os.path.join(app, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    # 用户数据 / 缓存 / 虚拟环境 / 启动器（必须永远不被补丁或完整包改动）
    data = {
        "cache/downloads.json": json.dumps({"records": [{"id": "sentinel-1", "title": "哨兵记录"}]}, ensure_ascii=False),
        "cache/settings.json": json.dumps({"download_dir": "/Users/x/Downloads"}, ensure_ascii=False),
        "cookies.txt": "SENTINEL-COOKIE",
        "vendor-media-parser/cookies.txt": "SENTINEL-PARSER-COOKIE",
        "vendor-media-parser/.env": "QINGYING_PROXY=http://127.0.0.1:7890\n",
        "vendor-media-parser/data/history.db": "SENTINEL-DB",
        ".venv/pyvenv.cfg": "home = /usr/bin\n",
        "QYingLocal.app/Contents/Info.plist": "<plist>launcher</plist>\n",
    }
    for rel, text in data.items():
        p = os.path.join(app, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    return root


def snapshot(root):
    """{相对路径: sha256}（整棵树）"""
    out = {}
    for dp, _dn, fns in os.walk(root):
        for n in fns:
            full = os.path.join(dp, n)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            with open(full, "rb") as f:
                out[rel] = _sha(f.read())
    return out


def make_full_zip(root, out_zip, top="清影-macOS-源码"):
    """把一棵 app 树打成 macOS 完整包 zip（结构同正式资产：<top>/app/...）"""
    app = os.path.join(root, "app")
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for dp, _dn, fns in os.walk(app):
            for n in fns:
                full = os.path.join(dp, n)
                rel = os.path.relpath(full, app).replace(os.sep, "/")
                zf.write(full, "%s/app/%s" % (top, rel))
    return out_zip


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = build_cli()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_mac_test_")
        self.sb = os.path.join(self.tmp, "sb")
        os.makedirs(self.sb)
        self.install = os.path.join(self.sb, "install")
        self.app_dir = os.path.join(self.install, "app")
        self.state = os.path.join(self.sb, "state")
        self.backups = os.path.join(self.sb, "backups")
        os.makedirs(self.state)
        os.makedirs(self.backups)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, *args, timeout=60):
        env = dict(os.environ, QYING_UPDATE_TEST_ALLOW_LOCAL="1")
        r = subprocess.run([self.cli] + list(args), capture_output=True, text=True, timeout=timeout, env=env)
        out = None
        for line in r.stdout.splitlines():
            if line.startswith("{") and line.strip().endswith("}"):
                try:
                    out = json.loads(line)
                except ValueError:
                    pass
        return r.returncode, out, r.stdout + r.stderr

    def update(self, manifest_path, current, launcher="1.9.0", extra=()):
        return self.run_cli("update", "--manifest", manifest_path, "--install-root", self.install,
                            "--app-dir", self.app_dir, "--state-dir", self.state,
                            "--backup-root", self.backups, "--current", current,
                            "--launcher", launcher, "--health-timeout", "2", *extra)

    def make_manifest(self, version, full_zip=None, patches=None, launcher=None, name="manifest.json"):
        d = {"version": version, "date": "2027-01-01", "notes": "test", "patches": [], "require_full": True}
        if full_zip:
            d["macos"] = {"url": "file://" + full_zip, "url_gitee": "file://" + full_zip,
                          "size": os.path.getsize(full_zip), "sha256": _sha(open(full_zip, "rb").read())}
        if patches:
            d["patches_macos"] = patches
        if launcher:
            d["macos_launcher"] = launcher
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
        return p

    def patch_entry(self, zip_path, frm, to, min_launcher=None):
        e = {"from": frm, "to": to, "url": "file://" + zip_path, "url_gitee": "file://" + zip_path,
             "size": os.path.getsize(zip_path), "sha256": _sha(open(zip_path, "rb").read())}
        if min_launcher:
            e["min_launcher"] = min_launcher
        return e


# ---------------------------------------------------------------- A. 构建器与白名单

class TestWhitelistParity(Base):
    PATHS = [
        "app/qingying_web.py", "app/static/index.html", "app/static/app.js", "app/start.command",
        "app/vendor-media-parser/app.py", "app/README-macOS.txt", "app/x.png", "app/x.icns",
        "app/cache/downloads.json", "app/cache/settings.json", "app/data/a.json", "app/logs/a.txt",
        "app/vendor-media-parser/data/history.db", "app/vendor-media-parser/cookies.txt",
        "app/vendor-media-parser/.env", "app/cookies.txt", "app/.env", "app/.venv/pyvenv.cfg",
        "app/update/state.json", "app/QYingLocal.app/Contents/Info.plist", "app/QYingLocal.app",
        "../evil.py", "app/../x.py", "/etc/passwd", "app\\x.py", "app/./x.py", "app//x.py",
        "app/__pycache__/x.pyc", "app/.DS_Store", "app/noext", "app/x.exe", "app/x.dylib",
        "app/sub/dir/deep/file.py", "script.py", "app/a b.py", "app/中文.py", "app/x.PY",
    ]

    def test_swift_and_python_agree(self):
        rc, out, raw = self.run_cli("path-check", *self.PATHS)
        self.assertEqual(rc, 0, raw)
        swift = {p: bool(v) for p, v in out["results"]}
        for p in self.PATHS:
            self.assertEqual(mac_patch.path_allowed(p), swift[p], "白名单判定不一致：%r" % p)
        # 关键断言（不只看一致性）
        self.assertTrue(swift["app/qingying_web.py"])
        self.assertTrue(swift["app/start.command"])
        self.assertFalse(swift["app/cache/downloads.json"])
        self.assertFalse(swift["app/vendor-media-parser/data/history.db"])
        self.assertFalse(swift["app/QYingLocal.app/Contents/Info.plist"])
        self.assertFalse(swift["app/../x.py"])
        self.assertFalse(swift["../evil.py"])
        self.assertFalse(swift["app/a b.py"])
        self.assertFalse(swift["app/x.exe"])


class TestPatchBuilder(Base):
    def setUp(self):
        super().setUp()
        self.old = write_tree(os.path.join(self.tmp, "old"), "1.30.90")
        # 新树：改 2 个文件、加 1 个、删 1 个
        self.new = write_tree(os.path.join(self.tmp, "new"), "1.30.91")
        for rel in ("static/old-page.html",):
            os.remove(os.path.join(self.new, "app", rel))
        with open(os.path.join(self.new, "app", "static", "brand-new.js"), "w", encoding="utf-8") as f:
            f.write("export const x = 1;\n")

    def test_build_verify_and_determinism(self):
        z1 = os.path.join(self.tmp, "p1.zip")
        z2 = os.path.join(self.tmp, "p2.zip")
        r1 = mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=z1)
        r2 = mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=z2)
        self.assertEqual(r1["sha256"], r2["sha256"], "同输入两次构建应完全一致（确定性 zip）")
        self.assertEqual(r1["from"], "1.30.90")
        self.assertEqual(r1["to"], "1.30.91")
        # 夹具里每个文件都带版本号 → 除被删的 old-page.html 外 6 个文件都变，再加新增的 brand-new.js
        self.assertEqual(r1["files"], 7)
        self.assertEqual(r1["deleted"], 1)
        v = mac_patch.verify_patch(z1)
        self.assertTrue(v["ok"])
        self.assertEqual(v["files"], 7)
        self.assertEqual(v["delete"], 1)
        with zipfile.ZipFile(z1) as zf:
            names = zf.namelist()
            self.assertEqual(names[0], "meta/patch_macos.json")
            meta = json.loads(zf.read("meta/patch_macos.json"))
            self.assertEqual(meta["schema"], 1)
            self.assertEqual(meta["platform"], "macos")
            self.assertEqual(meta["delete"], ["app/static/old-page.html"])
            # 用户数据 / 启动器 / 缓存绝不进补丁
            for n in names:
                for bad in ("cache", "cookie", ".venv", "QYingLocal.app", "data/", ".env"):
                    self.assertNotIn(bad, n.replace("meta/patch_macos.json", ""), "补丁不应包含 %s" % n)
        # 补丁体积应远小于完整树
        self.assertLess(v["size"], 10 * 1024)

    def test_rejects_bad_versions(self):
        with self.assertRaises(mac_patch.PatchError):
            mac_patch.build_patch(self.old, self.new, "1.30.99", out_path=os.path.join(self.tmp, "x.zip"))
        with self.assertRaises(mac_patch.PatchError):
            mac_patch.build_patch(self.old, self.new, "1.30.90", out_path=os.path.join(self.tmp, "x.zip"))
        with self.assertRaises(mac_patch.PatchError):
            mac_patch.build_patch(self.old, self.old, "1.30.90", out_path=os.path.join(self.tmp, "x.zip"))

    def test_rejects_uncovered_launcher_change(self):
        with open(os.path.join(self.new, "app", "QYingLocal.app", "Contents", "Info.plist"), "w") as f:
            f.write("<plist>NEW LAUNCHER</plist>\n")
        with self.assertRaises(mac_patch.PatchError) as cm:
            mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=os.path.join(self.tmp, "x.zip"))
        self.assertIn("QYingLocal.app", str(cm.exception))

    def test_verify_detects_tamper(self):
        z = os.path.join(self.tmp, "p.zip")
        mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=z)
        # 改写 zip 里某个文件的内容（保留元数据）
        bad = os.path.join(self.tmp, "bad.zip")
        with zipfile.ZipFile(z) as zin, zipfile.ZipFile(bad, "w", zipfile.ZIP_DEFLATED) as zout:
            for it in zin.infolist():
                data = zin.read(it.filename)
                if it.filename == "files/app/static/brand-new.js":
                    data = b"export const x = 666;\n"
                zout.writestr(it, data)
        with self.assertRaises(mac_patch.PatchError) as cm:
            mac_patch.verify_patch(bad)
        self.assertIn("校验失败", str(cm.exception))

    def test_accepts_release_style_zip_inputs(self):
        old_zip = make_full_zip(self.old, os.path.join(self.tmp, "old.zip"))
        new_zip = make_full_zip(self.new, os.path.join(self.tmp, "new.zip"))
        z = os.path.join(self.tmp, "fromzips.zip")
        r = mac_patch.build_patch(old_zip, new_zip, "1.30.91", out_path=z)
        self.assertEqual((r["files"], r["deleted"]), (7, 1))
        self.assertTrue(mac_patch.verify_patch(z)["ok"])


# ---------------------------------------------------------------- B. 清单校验

class TestManifestCheckFields(unittest.TestCase):
    def _base(self, **kw):
        d = {
            "version": "1.32", "date": "2027-01-05", "notes": "测试说明",
            "url": "https://github.com/RintoTan/QYing-Local/releases/tag/v1.32",
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/tag/v1.32",
            "patches": [], "require_full": True,
            "zip": {"url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.32/QYing-Local-v1.32-windows-portable.zip",
                    "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.32/QYing-Local-v1.32-windows-portable.zip",
                    "size": 123, "sha256": "a" * 64},
            "macos": {"file": "QYing-Local-v1.32-macos.zip",
                      "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.32/QYing-Local-v1.32-macos.zip",
                      "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.32/QYing-Local-v1.32-macos.zip",
                      "size": 3456789, "sha256": "b" * 64},
        }
        d.update(kw)
        return d

    def test_existing_manifest_without_new_fields_unchanged(self):
        res = manifest_check.check_manifest(self._base())
        self.assertEqual(res["errors"], [], res["errors"])
        self.assertEqual(res["todos"], [])

    def test_patches_macos_and_launcher_accepted(self):
        d = self._base()
        d["macos"]["launcher_version"] = "1.10.0"
        d["patches_macos"] = [{
            "from": "1.31", "to": "1.32",
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.32/QYing-Local-v1.32-macos-from-1.31-patch.zip",
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.32/QYing-Local-v1.32-macos-from-1.31-patch.zip",
            "size": 187654, "sha256": "c" * 64, "min_launcher": "1.9.0",
        }]
        d["macos_launcher"] = {"version": "1.10.0",
                               "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.32/QYing-Local-v1.32-macos-launcher.zip",
                               "size": 412345, "sha256": "d" * 64}
        res = manifest_check.check_manifest(d)
        self.assertEqual(res["errors"], [], res["errors"])
        self.assertTrue(res["ok"])

    def test_rejects_bad_patches_macos(self):
        cases = []
        ok_entry = {"from": "1.31", "to": "1.32", "url": "https://github.com/x/y/releases/download/v1.32/p.zip",
                    "size": 1, "sha256": "c" * 64}
        bad = dict(ok_entry, to="1.33"); cases.append(([bad], "to=1.33"))
        bad = dict(ok_entry, sha256="zz"); cases.append(([bad], "sha256"))
        bad = dict(ok_entry, url="http://insecure/p.zip"); cases.append(([bad], "url"))
        bad = dict(ok_entry, size=-5); cases.append(([bad], "size"))
        bad = dict(ok_entry, min_launcher="v1.9"); cases.append(([bad], "min_launcher"))
        cases.append(([ok_entry, dict(ok_entry)], "重复"))
        for entries, needle in cases:
            d = self._base(version="1.32")
            d["patches_macos"] = entries
            res = manifest_check.check_manifest(d)
            self.assertFalse(res["ok"], "应拒绝：%s" % needle)
            self.assertTrue(any(needle in e for e in res["errors"]), (needle, res["errors"]))

    def test_rejects_bad_launcher_asset(self):
        d = self._base()
        d["macos_launcher"] = {"version": "1.10", "url": "https://github.com/x/y/releases/download/v1.32/l.zip",
                               "sha256": "short"}
        res = manifest_check.check_manifest(d)
        self.assertFalse(res["ok"])
        self.assertTrue(any("macos_launcher.sha256" in e for e in res["errors"]), res["errors"])

    def test_rejects_wrong_field_order(self):
        d = self._base()
        d["patches_macos"] = []
        # 把 patches_macos 挪到 macos 之前
        reordered = {}
        for k in ("version", "date", "notes", "url", "url_gitee", "patches", "require_full", "zip",
                  "patches_macos", "macos"):
            reordered[k] = d[k]
        res = manifest_check.check_manifest(reordered)
        self.assertFalse(res["ok"])
        self.assertTrue(any("patches_macos 必须写在 macos 之后" in e for e in res["errors"]), res["errors"])


# ---------------------------------------------------------------- C. 更新核心（真实文件操作）

class TestUpdateEngine(Base):
    def setUp(self):
        super().setUp()
        self.old = write_tree(os.path.join(self.tmp, "src_old"), "1.30.90")
        self.new = write_tree(os.path.join(self.tmp, "src_new"), "1.30.91")
        os.remove(os.path.join(self.new, "app", "static", "old-page.html"))
        with open(os.path.join(self.new, "app", "static", "brand-new.js"), "w") as f:
            f.write("export const x = 1;\n")
        # 安装当前版本
        shutil.copytree(self.old, self.install, dirs_exist_ok=True)
        self.patch = os.path.join(self.tmp, "patch.zip")
        mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=self.patch)
        self.full = make_full_zip(self.new, os.path.join(self.tmp, "full.zip"))
        self.sentinels = {
            "app/cache/downloads.json", "app/cache/settings.json", "app/cookies.txt",
            "app/vendor-media-parser/cookies.txt", "app/vendor-media-parser/.env",
            "app/vendor-media-parser/data/history.db", "app/.venv/pyvenv.cfg",
            "app/QYingLocal.app/Contents/Info.plist",
        }

    def _assert_sentinels(self, before):
        after = snapshot(self.install)
        for rel in self.sentinels:
            self.assertEqual(before.get(rel), after.get(rel), "用户数据被改动：%s" % rel)

    def _read(self, rel):
        with open(os.path.join(self.install, rel), encoding="utf-8") as f:
            return f.read()

    def test_patch_update_success(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertEqual(rc, 0, raw)
        self.assertTrue(out["ok"], raw)
        self.assertEqual(out["mode"], "patch")
        self.assertFalse(out["rolledBack"])
        self.assertIn('VERSION = "1.30.91"', self._read("app/qingying_web.py"))
        self.assertIn("app/static/brand-new.js", snapshot(self.install))
        self.assertFalse(os.path.exists(os.path.join(self.install, "app/static/old-page.html")))
        self._assert_sentinels(before)
        st = json.load(open(os.path.join(self.state, "state.json")))
        self.assertEqual(st["phase"], "COMMITTED")
        self.assertEqual((st["from"], st["to"], st["mode"]), ("1.30.90", "1.30.91", "patch"))
        self.assertTrue(os.path.isdir(st["backupDir"]))
        self.assertFalse(os.path.exists(os.path.join(self.state, "lock")), "结束后应释放本地锁")
        self.assertIn("gate-released", raw)

    def test_full_package_update_when_no_patch(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertEqual(rc, 0, raw)
        self.assertEqual(out["mode"], "full")
        self.assertIn('VERSION = "1.30.91"', self._read("app/qingying_web.py"))
        self._assert_sentinels(before)
        self.assertEqual(json.load(open(os.path.join(self.state, "state.json")))["phase"], "COMMITTED")

    def test_patch_sha_mismatch_rejected(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        d = json.load(open(mp))
        d["patches_macos"][0]["sha256"] = "0" * 64
        json.dump(d, open(mp, "w"))
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertNotEqual(rc, 0)
        self.assertFalse(out["ok"])
        self.assertIn("SHA-256", out["message"])
        self.assertEqual(before, snapshot(self.install), "校验失败不得改动任何文件")
        self.assertEqual(json.load(open(os.path.join(self.state, "state.json")))["phase"], "FAILED")

    def test_patch_size_mismatch_rejected(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        d = json.load(open(mp))
        d["patches_macos"][0]["size"] = d["patches_macos"][0]["size"] + 7
        json.dump(d, open(mp, "w"))
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("大小不符", out["message"])
        self.assertEqual(before, snapshot(self.install))
        # 若同一清单里还有完整包，也不会被误用（size 错的是补丁，完整包 sha 正确时仍可能成功）——
        # 这里显式去掉完整包，确认失败路径
        d.pop("macos", None)
        json.dump(d, open(mp, "w"))
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertEqual(before, snapshot(self.install))

    def test_from_version_mismatch(self):
        mp = self.make_manifest("1.30.91", full_zip=None, patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.29.5")
        self.assertFalse(out["ok"])
        self.assertIn("没有适用于当前版本", out["message"])

    def test_to_version_mismatch_between_meta_and_manifest(self):
        # 补丁 meta.to=1.30.91，但清单 version=1.30.92（把补丁条目 to 也写成 1.30.92）
        entry = self.patch_entry(self.patch, "1.30.90", "1.30.92")
        mp = self.make_manifest("1.30.92", patches=[entry])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("目标版本与清单不一致", out["message"])

    def test_min_launcher_blocks_old_launcher(self):
        entry = self.patch_entry(self.patch, "1.30.90", "1.30.91", min_launcher="1.12.0")
        mp = self.make_manifest("1.30.91", patches=[entry])
        rc, out, raw = self.update(mp, "1.30.90", launcher="1.9.0")
        self.assertFalse(out["ok"])
        self.assertIn("需要启动器", out["message"])
        # 版本足够时可用
        rc, out, raw = self.update(mp, "1.30.90", launcher="1.12.0")
        self.assertTrue(out["ok"], raw)

    def test_zip_traversal_rejected(self):
        before = snapshot(self.install)
        evil = os.path.join(self.tmp, "evil.zip")
        meta = {"schema": 1, "platform": "macos", "from": "1.30.90", "to": "1.30.91",
                "files": [{"path": "app/static/app.js", "sha256": _sha(b"pwn\n"), "size": 4}], "delete": []}
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("meta/patch_macos.json", json.dumps(meta))
            zf.writestr("files/app/static/app.js", "pwn\n")
            zf.writestr("../../escaped.txt", "evil\n")
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(evil, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("不安全条目", out["message"])
        self.assertEqual(before, snapshot(self.install))
        self.assertFalse(os.path.exists(os.path.join(self.sb, "escaped.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escaped.txt")))

    def test_protected_path_in_patch_rejected(self):
        before = snapshot(self.install)
        bad = os.path.join(self.tmp, "badpatch.zip")
        meta = {"schema": 1, "platform": "macos", "from": "1.30.90", "to": "1.30.91",
                "files": [{"path": "app/cache/downloads.json", "sha256": _sha(b"{}"), "size": 2}], "delete": []}
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("meta/patch_macos.json", json.dumps(meta))
            zf.writestr("files/app/cache/downloads.json", "{}")
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(bad, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("不在允许范围", out["message"])
        self.assertEqual(before, snapshot(self.install))

    def test_delete_protected_path_rejected(self):
        before = snapshot(self.install)
        bad = os.path.join(self.tmp, "baddel.zip")
        meta = {"schema": 1, "platform": "macos", "from": "1.30.90", "to": "1.30.91",
                "files": [{"path": "app/static/app.js", "sha256": _sha(b"x"), "size": 1}],
                "delete": ["app/cache/downloads.json"]}
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("meta/patch_macos.json", json.dumps(meta))
            zf.writestr("files/app/static/app.js", "x")
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(bad, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("delete[0]", out["message"])
        self.assertEqual(before, snapshot(self.install))

    def test_readonly_app_dir_rejected_without_changes(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        os.chmod(self.app_dir, 0o555)
        try:
            rc, out, raw = self.update(mp, "1.30.90")
        finally:
            os.chmod(self.app_dir, 0o755)
        self.assertFalse(out["ok"], raw)
        self.assertIn("不可写", out["message"])
        self.assertEqual(before, snapshot(self.install))

    def test_truncated_download_rejected(self):
        before = snapshot(self.install)
        trunc = os.path.join(self.tmp, "trunc.zip")
        with open(self.patch, "rb") as f:
            data = f.read()
        with open(trunc, "wb") as f:
            f.write(data[: len(data) // 2])
        entry = self.patch_entry(self.patch, "1.30.90", "1.30.91")   # 清单登记的是完整包的大小/sha
        entry["url"] = "file://" + trunc
        entry["url_gitee"] = "file://" + trunc
        mp = self.make_manifest("1.30.91", patches=[entry])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"], raw)
        self.assertTrue(("大小不符" in out["message"]) or ("SHA-256" in out["message"]), out["message"])
        self.assertEqual(before, snapshot(self.install))

    def test_symlink_entry_rejected(self):
        before = snapshot(self.install)
        sym = os.path.join(self.tmp, "sym.zip")
        meta = {"schema": 1, "platform": "macos", "from": "1.30.90", "to": "1.30.91",
                "files": [{"path": "app/static/app.js", "sha256": _sha(b"x"), "size": 1}], "delete": []}
        with zipfile.ZipFile(sym, "w") as zf:
            zf.writestr("meta/patch_macos.json", json.dumps(meta))
            zi = zipfile.ZipInfo("files/app/static/app.js")
            zi.create_system = 3
            zi.external_attr = (0o120777 << 16)
            zf.writestr(zi, "/etc/passwd")
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(sym, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"], raw)
        self.assertEqual(before, snapshot(self.install))

    def test_health_failure_rolls_back(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90", extra=["--fail-health"])
        self.assertNotEqual(rc, 0)
        self.assertFalse(out["ok"])
        self.assertTrue(out["rolledBack"], raw)
        self.assertIn("回滚", out["message"])
        after = snapshot(self.install)
        self.assertEqual(before, after, "回滚后程序文件与用户数据都应完全一致")
        st = json.load(open(os.path.join(self.state, "state.json")))
        self.assertEqual(st["phase"], "FAILED")
        self.assertIn("回滚", st["error"])

    def test_gate_busy_no_changes(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        rc, out, raw = self.update(mp, "1.30.90", extra=["--gate-busy"])
        self.assertFalse(out["ok"])
        self.assertIn("还有下载", out["message"])
        self.assertEqual(before, snapshot(self.install))
        self.assertNotIn("gate-released", raw)

    def test_lock_blocks_concurrent_and_takes_over_stale(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        with open(os.path.join(self.state, "lock"), "w") as f:
            f.write("1\n")     # 存活进程（launchd）
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertFalse(out["ok"])
        self.assertIn("另一个更新正在进行", out["message"])
        self.assertEqual(before, snapshot(self.install))
        with open(os.path.join(self.state, "lock"), "w") as f:
            f.write("999999\n")   # 已退出的进程 → 陈旧锁应被接管
        rc, out, raw = self.update(mp, "1.30.90")
        self.assertTrue(out["ok"], raw)

    def test_crash_recovery_rolls_back_unfinished(self):
        # 模拟：更新在 APPLYING 阶段被强杀（文件已改成新版本的一部分），下次启动应回滚
        bak = os.path.join(self.backups, "app-v1.30.90-to-1.30.91-1")
        shutil.copytree(self.app_dir, bak)   # 备份保存的是 app 目录内容（rsync appDir/ → dest/）
        with open(os.path.join(self.app_dir, "qingying_web.py"), "w") as f:
            f.write('VERSION = "half-applied"\n')
        st = {"phase": "APPLYING", "from": "1.30.90", "to": "1.30.91", "mode": "patch", "assetSha": "x",
              "assetSize": 1, "backupDir": bak, "stagingDir": os.path.join(self.state, "staging", "dead"),
              "startedAt": 1, "updatedAt": 1, "pid": 1, "error": "", "attempt": 1}
        json.dump(st, open(os.path.join(self.state, "state.json"), "w"))
        rc, out, raw = self.run_cli("recover", "--app-dir", self.app_dir, "--state-dir", self.state)
        self.assertEqual(rc, 0, raw)
        self.assertIn("已从备份恢复", out["note"])
        self.assertIn('VERSION = "1.30.90"', self._read("app/qingying_web.py"))
        self.assertEqual(json.load(open(os.path.join(self.state, "state.json")))["phase"], "FAILED")

    def test_crash_recovery_commits_when_new_version_is_live(self):
        st = {"phase": "HEALTH_CHECK", "from": "1.30.90", "to": "1.30.91", "mode": "patch", "assetSha": "x",
              "assetSize": 1, "backupDir": "", "stagingDir": "", "startedAt": 1, "updatedAt": 1,
              "pid": 1, "error": "", "attempt": 1}
        json.dump(st, open(os.path.join(self.state, "state.json"), "w"))
        shutil.copytree(self.new, self.install, dirs_exist_ok=True)
        rc, out, raw = self.run_cli("recover", "--app-dir", self.app_dir, "--state-dir", self.state)
        self.assertIn("已确认提交", out["note"])
        self.assertEqual(json.load(open(os.path.join(self.state, "state.json")))["phase"], "COMMITTED")

    def test_pre_apply_crash_marks_failed_without_touching_files(self):
        before = snapshot(self.install)
        st = {"phase": "DOWNLOADING", "from": "1.30.90", "to": "1.30.91", "mode": "patch", "assetSha": "x",
              "assetSize": 1, "backupDir": "", "stagingDir": os.path.join(self.state, "staging", "dead"),
              "startedAt": 1, "updatedAt": 1, "pid": 1, "error": "", "attempt": 1}
        json.dump(st, open(os.path.join(self.state, "state.json"), "w"))
        rc, out, raw = self.run_cli("recover", "--app-dir", self.app_dir, "--state-dir", self.state)
        self.assertIn("DOWNLOADING", out["note"])
        self.assertEqual(before, snapshot(self.install))
        self.assertEqual(json.load(open(os.path.join(self.state, "state.json")))["phase"], "FAILED")

    def test_second_update_after_first_commit(self):
        mp1 = self.make_manifest("1.30.91", patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")],
                                 name="m1.json")
        rc, out, raw = self.update(mp1, "1.30.90")
        self.assertTrue(out["ok"], raw)
        # 再做一次 1.30.91 -> 1.30.92
        newer = write_tree(os.path.join(self.tmp, "src_92"), "1.30.92")
        p2 = os.path.join(self.tmp, "patch92.zip")
        mac_patch.build_patch(self.new, newer, "1.30.92", out_path=p2)
        mp2 = self.make_manifest("1.30.92", patches=[self.patch_entry(p2, "1.30.91", "1.30.92")], name="m2.json")
        rc, out, raw = self.update(mp2, "1.30.91")
        self.assertTrue(out["ok"], raw)
        self.assertEqual(out["mode"], "patch")
        self.assertIn('VERSION = "1.30.92"', self._read("app/qingying_web.py"))
        st = json.load(open(os.path.join(self.state, "state.json")))
        self.assertEqual((st["from"], st["to"]), ("1.30.91", "1.30.92"))

    def test_parse_manifest_cli_reports_plan(self):
        mp = self.make_manifest("1.30.91", full_zip=self.full,
                                patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")], name="m.json")
        rc, out, raw = self.run_cli("parse-manifest", mp, "--current", "1.30.90", "--launcher", "1.9.0")
        self.assertEqual(rc, 0, raw)
        self.assertEqual(out["plan"], "patch")
        rc, out, raw = self.run_cli("parse-manifest", mp, "--current", "1.30.89", "--launcher", "1.9.0")
        self.assertEqual(out["plan"], "full")
        self.assertEqual(out["patch_count"], 1)


# ---------------------------------------------------------------- E. GUI 整链路（真实启动器二进制 + 真实服务 + 真实闸门）

GUI_CACHE = "/tmp/qy_mac_gui_cache"
FAKE_RUNNER = os.path.join(HERE, "fixtures", "fake_mac_runner.py")


def build_gui_binary():
    """编译完整的 QYingLocal（AppKit + 更新核心），缓存复用。"""
    os.makedirs(GUI_CACHE, exist_ok=True)
    out = os.path.join(GUI_CACHE, "QYingLocal-arm64")
    srcs = [os.path.join(LAUNCHER_DIR, f) for f in ("QyUpdateCore.swift", "QYingLocal.swift", "main.swift")]
    if os.path.exists(out) and all(os.path.getmtime(out) >= os.path.getmtime(s) for s in srcs):
        return out
    r = subprocess.run(["swiftc", "-O", "-swift-version", "5", "-target", "arm64-apple-macos12.0",
                        "-framework", "Cocoa", "-o", out] + srcs,
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError("swiftc 编译 QYingLocal 失败：\n" + r.stderr[-3000:])
    return out


class TestGuiFullChain(Base):
    """启动器 GUI 二进制真实走一遍：起服务 → /api/ping → 检查 → 下载校验 → 闸门 → 停服务 → 应用 → 重启 → 健康检查 → 提交。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.gui = build_gui_binary()
        cls.port = 18070 + (os.getpid() % 200)

    def setUp(self):
        super().setUp()
        self.fake = open(FAKE_RUNNER, encoding="utf-8").read()
        self.old = write_tree(os.path.join(self.tmp, "src_old"), "1.30.90")
        self.new = write_tree(os.path.join(self.tmp, "src_new"), "1.30.91")
        for root in (self.old, self.new):
            with open(os.path.join(root, "app", "qingying_run.py"), "w", encoding="utf-8") as f:
                f.write(self.fake)
        shutil.copytree(self.old, self.install, dirs_exist_ok=True)
        os.makedirs(os.path.join(self.app_dir, ".venv", "bin"), exist_ok=True)
        wrapper = os.path.join(self.app_dir, ".venv", "bin", "python")
        with open(wrapper, "w") as f:
            f.write('#!/bin/sh\nexec /usr/bin/python3 "$@"\n')
        os.chmod(wrapper, 0o755)
        self.patch = os.path.join(self.tmp, "p.zip")
        mac_patch.build_patch(self.old, self.new, "1.30.91", out_path=self.patch)
        self.full = make_full_zip(self.new, os.path.join(self.tmp, "full.zip"))

    def _run_gui(self, manifest_path, timeout=90):
        env = dict(os.environ, QYING_APP_DIR=self.app_dir, QYING_STATE_DIR=self.state,
                   QYING_UPDATE_TEST_ALLOW_LOCAL="1", QYING_AUTOSTART="1",
                   QYING_WEB_PORT=str(self.port), QYING_PARSER_PORT=str(self.port + 1))
        r = subprocess.run([self.gui, "--selftest-update", manifest_path],
                           capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, r.stdout + r.stderr

    def _read(self, rel):
        with open(os.path.join(self.install, rel), encoding="utf-8") as f:
            return f.read()

    def test_gui_patch_update_end_to_end(self):
        before = snapshot(self.install)
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[self.patch_entry(self.patch, "1.30.90", "1.30.91")])
        rc, raw = self._run_gui(mp)
        self.assertIn("SELFTEST_UPDATE ok=true mode=patch", raw, raw[-800:])
        self.assertEqual(rc, 0, raw[-800:])
        self.assertIn('VERSION = "1.30.91"', self._read("app/qingying_web.py"))
        st = json.load(open(os.path.join(self.state, "state.json")))
        self.assertEqual(st["phase"], "COMMITTED")
        self.assertEqual(st["mode"], "patch")
        gate = open(os.path.join(self.app_dir, "gate.log")).read()
        self.assertIn("acquire macos-launcher", gate)
        # 重启服务后闸门随旧进程消失：release 会返回 released=false（与 Windows 设计一致，视为正常）
        self.assertIn("release ", gate)
        after = snapshot(self.install)
        for rel in ("app/cache/downloads.json", "app/cache/settings.json", "app/cookies.txt",
                    "app/vendor-media-parser/data/history.db", "app/vendor-media-parser/.env"):
            self.assertEqual(before[rel], after[rel], "哨兵被改动：%s" % rel)
        self.assertFalse(os.path.exists(os.path.join(self.state, "lock")), "更新结束后应释放本地锁")

    def test_gui_full_package_update_end_to_end(self):
        mp = self.make_manifest("1.30.91", full_zip=self.full, patches=[])
        rc, raw = self._run_gui(mp)
        self.assertIn("SELFTEST_UPDATE ok=true mode=full", raw, raw[-800:])
        self.assertIn('VERSION = "1.30.91"', self._read("app/qingying_web.py"))


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------- D. 启动器自更新（替换助手）

def make_launcher_bundle(path, tag, marker_path=None):
    """造一个最小 QYingLocal.app（Info.plist + 可执行脚本）。tag 用于区分新旧。"""
    os.makedirs(os.path.join(path, "Contents", "MacOS"), exist_ok=True)
    with open(os.path.join(path, "Contents", "Info.plist"), "w", encoding="utf-8") as f:
        f.write("""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>local.qying.launcher</string>
<key>CFBundleShortVersionString</key><string>%s</string>
<key>CFBundleExecutable</key><string>QYingLocal</string>
</dict></plist>
""" % tag)
    exe = os.path.join(path, "Contents", "MacOS", "QYingLocal")
    body = "#!/bin/sh\n"
    if marker_path:
        body += 'touch "%s"\n' % marker_path
    body += "exit 0\n"
    with open(exe, "w", encoding="utf-8") as f:
        f.write(body)
    os.chmod(exe, 0o755)
    return path


class TestLauncherSelfUpdate(Base):
    def setUp(self):
        super().setUp()
        self.old_bundle = make_launcher_bundle(os.path.join(self.install, "QYingLocal.app"), "1.9.0")
        self.extract = os.path.join(self.tmp, "extract")
        os.makedirs(self.extract)
        self.opener = os.path.join(self.tmp, "opener.sh")
        with open(self.opener, "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = "-n" ]; then "$2/Contents/MacOS/QYingLocal"; fi\n')
        os.chmod(self.opener, 0o755)
        self.marker = os.path.join(self.state, "launcher_ok")

    def _stage(self, new_tag, with_marker):
        new_bundle = make_launcher_bundle(os.path.join(self.extract, "QYingLocal.app"), new_tag,
                                          marker_path=self.marker if with_marker else None)
        rc, out, raw = self.run_cli("stage-launcher", "--install-root", self.install, "--extract-dir", self.extract,
                                    "--state-dir", self.state, "--pid", "999999")
        self.assertTrue(out and out["ok"], raw)
        self.assertTrue(os.path.isdir(os.path.join(self.install, "QYingLocal.new.app")))
        return new_bundle

    def _run_swap(self):
        env = dict(os.environ, QYING_OPEN_CMD=self.opener, QYING_SWAP_WAIT_TICKS="6")
        r = subprocess.run(["/bin/sh", os.path.join(self.state, "launcher-swap.sh")],
                           capture_output=True, text=True, timeout=60, env=env)
        return r.returncode, r.stdout + r.stderr

    def _installed_version(self):
        with open(os.path.join(self.install, "QYingLocal.app", "Contents", "Info.plist")) as f:
            t = f.read()
        return "1.9.0" if "<string>1.9.0</string>" in t else ("2.0.0" if "<string>2.0.0</string>" in t else "?")

    def test_swap_success(self):
        self._stage("2.0.0", with_marker=True)
        rc, raw = self._run_swap()
        self.assertEqual(rc, 0, raw)
        self.assertEqual(self._installed_version(), "2.0.0")
        self.assertTrue(os.path.exists(self.marker))
        self.assertFalse(os.path.exists(os.path.join(self.install, "QYingLocal.old.app")), "成功后应清理旧启动器")
        self.assertFalse(os.path.exists(os.path.join(self.install, "QYingLocal.new.app")))

    def test_swap_rolls_back_when_new_launcher_never_reports_ok(self):
        self._stage("2.0.0", with_marker=False)
        rc, raw = self._run_swap()
        self.assertEqual(rc, 13, raw)
        self.assertEqual(self._installed_version(), "1.9.0", "新启动器未写 ok 标记时必须回滚到旧包")
        self.assertFalse(os.path.exists(os.path.join(self.install, "QYingLocal.old.app")))

    def test_invalid_bundle_rejected(self):
        os.makedirs(os.path.join(self.extract, "QYingLocal.app", "Contents"), exist_ok=True)
        rc, out, raw = self.run_cli("stage-launcher", "--install-root", self.install, "--extract-dir", self.extract,
                                    "--state-dir", self.state, "--pid", "999999")
        self.assertNotEqual(rc, 0)
        self.assertIn("没有找到合法", out["error"])
