#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-08-02 回归测试：build_patch.py / macos_meta.py。

全部在 /tmp 沙箱里跑（manifest / patches 输出目录用 QY_RELEASE_DIR 指向临时目录），不联网、不写真实 release/。
只有 manifest 重建用例会只读打开真实的 release/QYing-Local-v1.27-windows-portable.zip。
"""
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
BUILD = os.path.join(SCRIPTS, "build_patch.py")
MACMETA = os.path.join(SCRIPTS, "macos_meta.py")

PKG = "清影-Windows-免安装/"
REAL_WIN_127 = os.path.join(ROOT, "release", "QYing-Local-v1.27-windows-portable.zip")
REAL_MAC_127 = os.path.join(ROOT, "release", "QYing-Local-v1.27-macos-source.zip")
KNOWN_SHA = {
    "win127": "19f33d50f12723968a0d3c04328c2d914e95665a73b9e256ddffd694dd609cd0",
    "mac127": "16f8568e29e9692f57c5c583b76644e135dbc1bd81224f424b019147a15e4c2f",
}

ENV = os.environ.copy()
ENV["PYTHONIOENCODING"] = "utf-8"


_BIG = bytes(random.Random(7).randbytes(300000))   # 不可压缩的大文件：保证补丁占比规则（≤20% 全量）能被正常评估


def rd(path):
    with open(path, "rb") as f:
        return f.read()


def make_win_zip(path, version="1.30", runtime=b"rt-python-3.11", extra=None, pkg=PKG,
                 include_version=True, include_py=True):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(pkg + "static/blob.bin", _BIG)
        if include_py:
            py = ('VERSION = "%s"\nVERSION_DATE = "2027-01-05"\n' % version) if include_version else "# no version here\n"
            z.writestr(pkg + "qingying_web.py", py)
        z.writestr(pkg + "qingying_run.py", "run\n")
        z.writestr(pkg + "static/index.html", "<html>%s</html>\n" % version)
        z.writestr(pkg + "runtime/python311.dll", runtime)
        z.writestr(pkg + "runtime/lib/site.pyd", b"site" + runtime)
        z.writestr(pkg + "QYingLocal.exe", b"MZ-fake-exe")
        z.writestr(pkg + "vendor-media-parser/app.py", "p\n")
        z.writestr(pkg + "vendor-media-parser/data/media_parser.db", b"db")   # 应被 DENY_PARTS 排除
        for k, v in (extra or {}).items():
            z.writestr(pkg + k, v)
    return path


def make_mac_zip(path, version="1.30"):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("清影-macOS-源码/README-macOS.txt", "readme\n")
        z.writestr("清影-macOS-源码/app/qingying_web.py", 'VERSION = "%s"\n' % version)
        z.writestr("清影-macOS-源码/app/static/index.html", "<html></html>\n")
    return path


def run(script, *args, env=None):
    e = ENV.copy()
    e.update(env or {})
    p = subprocess.run([sys.executable, script] + [str(a) for a in args], capture_output=True, text=True, env=e)
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_bp_")
        self.rel = os.path.join(self.tmp, "release")
        os.makedirs(self.rel, exist_ok=True)
        self.env = {"QY_RELEASE_DIR": self.rel}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def bp(self, *args):
        return run(BUILD, *args, env=self.env)

    def meta(self, *args):
        return run(MACMETA, *args, env=self.env)

    def load(self, rel_path):
        with open(os.path.join(self.rel, rel_path), encoding="utf-8") as f:
            return json.load(f)


class WinZipInputTests(Base):
    def test_snapshot_explicit_zip_ok(self):
        zp = make_win_zip(os.path.join(self.tmp, "any-name.zip"), "1.30")
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 0, p.stderr)
        m = self.load("manifests/1.30.json")
        paths = {x["path"] for x in m["files"]}
        # runtime/ 不在补丁白名单里（runtime 变了走全量，靠 runtime 指纹判定）
        self.assertEqual(paths, {"qingying_web.py", "qingying_run.py", "static/index.html", "static/blob.bin",
                                 "QYingLocal.exe", "vendor-media-parser/app.py"})
        self.assertNotIn("vendor-media-parser/data/media_parser.db", paths)
        self.assertFalse(any(x.startswith("runtime/") for x in paths))
        self.assertEqual(m["version"], "1.30")
        self.assertEqual(m["major"], 1)
        self.assertEqual(m["minor"], 30)
        self.assertTrue(m["runtime"].startswith("rt-"))
        self.assertEqual(m["proto"], 2)
        self.assertEqual(m["launcher"], "v1.12")   # 来自 launcher/QYingLocal.cs 的 LauncherVersion
        self.assertIn("manifest sha256=", p.stdout)

    def test_snapshot_missing_zip_errors(self):
        p = self.bp("snapshot", "1.30", "--zip", os.path.join(self.tmp, "nope.zip"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("不存在", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.rel, "manifests", "1.30.json")))

    def test_default_zip_name_derived_from_version(self):
        make_win_zip(os.path.join(self.rel, "QYing-Local-v1.30-windows-portable.zip"), "1.30")
        p = self.bp("snapshot", "1.30")           # 不传 --zip：只认按版本号推导的默认名
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.rel, "manifests", "1.30.json")))

    def test_no_fuzzy_pick_of_other_zips(self):
        # 目录里只有别的名字的 zip（旧命名 / 其它版本）：不得自动挑一个用
        make_win_zip(os.path.join(self.rel, "清影-Windows-免安装.zip"), "1.30")
        make_win_zip(os.path.join(self.rel, "QYing-Local-v1.29-windows-portable.zip"), "1.29")
        p = self.bp("snapshot", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("找不到版本 1.30", p.stderr)
        self.assertIn("不会自动猜测", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.rel, "manifests", "1.30.json")))

    def test_corrupt_zip_rejected(self):
        zp = os.path.join(self.tmp, "bad.zip")
        with open(zp, "wb") as f:
            f.write(b"this is not a zip file")
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("ZIP", p.stderr)

    def test_truncated_zip_crc_error_rejected(self):
        zp = make_win_zip(os.path.join(self.tmp, "trunc.zip"), "1.30")
        blob = rd(zp)
        with open(zp, "wb") as f:                # 砍掉后半：结构在，但压缩数据不完整
            f.write(blob[:len(blob) // 2])
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("ZIP", p.stderr)

    def test_inner_version_mismatch_rejected(self):
        zp = make_win_zip(os.path.join(self.tmp, "v129.zip"), "1.29")
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("不一致", p.stderr)
        self.assertIn("1.29", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.rel, "manifests", "1.30.json")))

    def test_make_also_rejects_version_mismatch(self):
        base = make_win_zip(os.path.join(self.tmp, "base.zip"), "1.29")
        target = make_win_zip(os.path.join(self.tmp, "target.zip"), "1.29")
        self.assertEqual(self.bp("snapshot", "1.29", "--zip", base).returncode, 0)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29")
        self.assertEqual(p.returncode, 1)
        self.assertIn("不一致", p.stderr)

    def test_bad_package_layout_rejected(self):
        zp = make_win_zip(os.path.join(self.tmp, "other.zip"), "1.30", pkg="别的目录/")
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("目录结构", p.stderr)

    def test_package_without_version_definition_rejected(self):
        zp = make_win_zip(os.path.join(self.tmp, "nover.zip"), "1.30", include_version=False)
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("VERSION", p.stderr)

    def test_snapshot_reports_zip_sha_and_size(self):
        zp = make_win_zip(os.path.join(self.tmp, "z.zip"), "1.30")
        p = self.bp("snapshot", "1.30", "--zip", zp)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("zip size=%d" % os.path.getsize(zp), p.stdout)
        self.assertIn(hashlib.sha256(rd(zp)).hexdigest(), p.stdout)


class RealV127ManifestTests(Base):
    @unittest.skipUnless(os.path.isfile(REAL_WIN_127), "缺少真实 v1.27 完整包")
    def test_rebuild_v127_matches_known_assets(self):
        p = self.bp("snapshot", "1.27", "--zip", REAL_WIN_127)
        self.assertEqual(p.returncode, 0, p.stderr)
        m = self.load("manifests/1.27.json")
        self.assertEqual(m["version"], "1.27")
        self.assertEqual(len(m["files"]), 283)
        self.assertEqual(m["runtime"], "rt-b0c42796a19f")
        self.assertEqual(m["proto"], 2)
        self.assertEqual(m["launcher"], "v1.12")
        self.assertEqual(m["major"], 1)
        self.assertEqual(m["minor"], 27)

        # 与已知资产交叉验证
        self.assertEqual(hashlib.sha256(rd(REAL_WIN_127)).hexdigest(), KNOWN_SHA["win127"])
        self.assertEqual(os.path.getsize(REAL_WIN_127), 77932404)

        # 逐个文件与 zip 复算一致（直接读 zip，不经过被测脚本的 read_pkg）
        expect = {}
        with zipfile.ZipFile(REAL_WIN_127) as z:
            for it in z.infolist():
                n = it.filename.replace("\\", "/")
                if not n.startswith(PKG) or n.endswith("/"):
                    continue
                rel = n[len(PKG):]
                if any(x in rel.lower() for x in ("vendor-media-parser/data/", "vendor-media-parser/logs/",
                                                  "vendor-media-parser/.env", "vendor-media-parser/cookies.txt",
                                                  "__pycache__/", ".env", "/.git/")):
                    continue
                if rel in ("qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat", "QYingLocal.exe") \
                        or rel.startswith(("static/", "extension/", "tools/", "vendor-media-parser/")):
                    expect[rel] = hashlib.sha256(z.read(n)).hexdigest()
        got = {x["path"]: x["sha256"] for x in m["files"]}
        self.assertEqual(got, expect)
        for x in m["files"]:
            if x["path"] in ("qingying_web.py", "QYingLocal.exe", "static/index.html", "使用说明.txt"):
                self.assertGreater(x["size"], 0)
        self.assertIn("qingying_web.py", got)
        self.assertIn("QYingLocal.exe", got)

    @unittest.skipUnless(os.path.isfile(REAL_WIN_127), "缺少真实 v1.27 完整包")
    def test_rebuild_reports_manifest_sha_and_is_deterministic(self):
        p1 = self.bp("snapshot", "1.27", "--zip", REAL_WIN_127)
        self.assertEqual(p1.returncode, 0, p1.stderr)
        path = os.path.join(self.rel, "manifests", "1.27.json")
        h1 = hashlib.sha256(rd(path)).hexdigest()
        self.assertIn("manifest sha256=%s" % h1, p1.stdout)
        m1 = self.load("manifests/1.27.json")
        p2 = self.bp("snapshot", "1.27", "--zip", REAL_WIN_127)
        self.assertEqual(p2.returncode, 0, p2.stderr)
        m2 = self.load("manifests/1.27.json")
        m1.pop("at", None)
        m2.pop("at", None)
        self.assertEqual(m1, m2)


class RuntimeRuleTests(Base):
    def _base_and_target(self, same_runtime=True):
        base = make_win_zip(os.path.join(self.tmp, "v129.zip"), "1.29", runtime=b"rt-same")
        target = make_win_zip(os.path.join(self.tmp, "v130.zip"), "1.30",
                              runtime=b"rt-same" if same_runtime else b"rt-CHANGED",
                              extra={"static/new.txt": "new\n"})
        self.assertEqual(self.bp("snapshot", "1.29", "--zip", base).returncode, 0)
        return target

    def test_same_runtime_patch_carries_runtime_field(self):
        target = self._base_and_target(same_runtime=True)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29")
        self.assertEqual(p.returncode, 0, p.stderr)
        idx = self.load("patches/index-1.30.json")
        man = self.load("manifests/1.30.json")
        self.assertEqual(len(idx["patches"]), 1)
        rec = idx["patches"][0]
        self.assertEqual(rec["runtime"], man["runtime"])
        self.assertEqual(idx["runtime"], man["runtime"])
        self.assertNotEqual(rec["runtime"], "rt-same")          # 必须是复算的指纹，不是原始字节
        self.assertTrue(rec["runtime"].startswith("rt-"))
        self.assertIn("qingying_web.py", rec["changed"])
        self.assertIn("static/new.txt", rec["changed"])
        # 补丁包内 patch.json 仍是旧结构（不新增协议字段），文件与 index 一致
        with zipfile.ZipFile(os.path.join(self.rel, "patches", rec["file"])) as z:
            pj = json.loads(z.read("patch.json").decode("utf-8"))
        self.assertEqual(set(pj.keys()), {"version", "from", "date", "proto", "notes", "files", "remove"})
        self.assertEqual(pj["files"][0]["path"], rec["changed"][0])

    def test_different_runtime_is_rejected(self):
        target = self._base_and_target(same_runtime=False)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29")
        self.assertEqual(p.returncode, 0, p.stderr)
        idx = self.load("patches/index-1.30.json")
        self.assertEqual(idx["patches"], [])
        self.assertTrue(any("runtime 不同" in r for r in idx["rejected"][0]["reasons"]), idx["rejected"])
        self.assertFalse(any(f.endswith(".zip") for f in os.listdir(os.path.join(self.rel, "patches"))))

    def test_legacy_manifest_without_runtime_field(self):
        target = self._base_and_target(same_runtime=True)
        mp = os.path.join(self.rel, "manifests", "1.29.json")
        m = json.load(open(mp, encoding="utf-8"))
        m.pop("runtime", None)                     # 模拟旧 Manifest
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29")
        self.assertEqual(p.returncode, 0, p.stderr)     # 不崩
        idx = self.load("patches/index-1.30.json")
        self.assertEqual(idx["patches"], [])
        self.assertTrue(any("runtime 不同" in r for r in idx["rejected"][0]["reasons"]), idx["rejected"])
        self.assertIn("''", " ".join(idx["rejected"][0]["reasons"]))

    def test_require_full_rejects_everything(self):
        target = self._base_and_target(same_runtime=True)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29", "--require-full")
        self.assertEqual(p.returncode, 0, p.stderr)
        idx = self.load("patches/index-1.30.json")
        self.assertEqual(idx["patches"], [])
        self.assertTrue(idx["require_full"])
        self.assertTrue(any("require_full" in r for r in idx["rejected"][0]["reasons"]))

    def test_patches_and_index_written_atomically_no_tmp_left(self):
        target = self._base_and_target(same_runtime=True)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.29")
        self.assertEqual(p.returncode, 0, p.stderr)
        pd = os.path.join(self.rel, "patches")
        names = os.listdir(pd)
        self.assertTrue(any(n.endswith(".zip") for n in names))
        self.assertFalse([n for n in names if n.endswith(".tmp")], names)
        self.assertFalse([n for n in os.listdir(os.path.join(self.rel, "manifests")) if n.endswith(".tmp")])

    def test_missing_baseline_manifest(self):
        target = self._base_and_target(same_runtime=True)
        p = self.bp("make", "1.30", "--zip", target, "--from", "1.21")
        self.assertEqual(p.returncode, 0, p.stderr)
        idx = self.load("patches/index-1.30.json")
        self.assertEqual(idx["patches"], [])
        self.assertIn("没有该版本的基线清单", idx["rejected"][0]["reasons"])


class MacMetaTests(Base):
    @unittest.skipUnless(os.path.isfile(REAL_MAC_127), "缺少真实 v1.27 macOS 源码包")
    def test_real_v127_mac_zip(self):
        p = self.meta(REAL_MAC_127, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["file"], "QYing-Local-v1.27-macos-source.zip")
        self.assertEqual(d["size"], 3325548)
        self.assertEqual(d["sha256"], KNOWN_SHA["mac127"])
        self.assertEqual(d["inner_version"], "1.27")
        t = d["macos_template"]
        self.assertEqual(t["size"], 3325548)
        self.assertEqual(t["sha256"], KNOWN_SHA["mac127"])
        self.assertEqual(t["url"], "")
        self.assertEqual(t["url_gitee"], "")
        self.assertNotIn("http", json.dumps(t))

    def test_missing_file(self):
        p = self.meta(os.path.join(self.tmp, "nope.zip"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("不存在", p.stderr)

    def test_corrupt_zip(self):
        zp = os.path.join(self.tmp, "badmac.zip")
        open(zp, "wb").write(b"not a zip")
        p = self.meta(zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("ZIP", p.stderr)

    def test_size_and_sha_match_stdlib(self):
        zp = make_mac_zip(os.path.join(self.tmp, "QYing-Local-v1.30-macos-source.zip"), "1.30")
        p = self.meta(zp, "--version", "1.30", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        d = json.loads(p.stdout)
        self.assertEqual(d["size"], os.path.getsize(zp))
        self.assertEqual(d["sha256"], hashlib.sha256(rd(zp)).hexdigest())
        self.assertEqual(d["inner_version"], "1.30")
        self.assertEqual(d["macos_template"]["file"], os.path.basename(zp))

    def test_version_mismatch(self):
        zp = make_mac_zip(os.path.join(self.tmp, "mac129.zip"), "1.29")
        p = self.meta(zp, "--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("不一致", p.stderr)

    def test_bad_structure(self):
        zp = os.path.join(self.tmp, "nomac.zip")
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("readme.txt", "no app here\n")
        p = self.meta(zp)
        self.assertEqual(p.returncode, 1)
        self.assertIn("结构", p.stderr)

    def test_human_output_contains_fields(self):
        zp = make_mac_zip(os.path.join(self.tmp, "QYing-Local-v1.30-macos-source.zip"), "1.30")
        p = self.meta(zp)
        self.assertEqual(p.returncode, 0, p.stderr)
        for key in ("file", "size", "sha256", "inner VERSION", "url_gitee"):
            self.assertIn(key, p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
