#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-08-03 回归测试：version_check.py / manifest_check.py / 旧客户端兼容性静态模拟。

全部在 /tmp 沙箱里跑（临时 git 仓库 + 临时清单文件），不联网、不写真实 version.json / release/。
只有两个用例只读检查真实仓库 HEAD 的版本状态。
"""
import copy
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
VCHECK = os.path.join(SCRIPTS, "version_check.py")
MCHECK = os.path.join(SCRIPTS, "manifest_check.py")

ENV = os.environ.copy()
ENV["PYTHONIOENCODING"] = "utf-8"


def run(script, *args, cwd=None):
    return subprocess.run([sys.executable, script] + [str(a) for a in args],
                          capture_output=True, text=True, env=ENV, cwd=cwd)


# --------------------------------------------------------------------------- 小工具
def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


class VersionRepo:
    """临时 git 仓库：只放版本校验要读的 4 个文件。"""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="qy_ver_")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        self.write_defaults()
        self.commit("init")

    def git(self, *args):
        p = subprocess.run(["git"] + list(args), cwd=self.dir, capture_output=True, text=True, env=ENV)
        if p.returncode != 0:
            raise AssertionError("git %s: %s%s" % (args, p.stdout, p.stderr))
        return p

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)

    def write_defaults(self, app_ver="1.30", app_date="2027-01-05", man_ver="1.30", man_date="2027-01-05",
                       badge="1.30", about="1.30", logv="1.30", with_badge=True, with_html=True,
                       changelog_md=None):
        p = os.path.join(self.dir, "app")
        app = 'VERSION = "%s"\nVERSION_DATE = "%s"\n' % (app_ver, app_date) if app_ver else 'VERSION_DATE = "%s"\n' % app_date
        write(os.path.join(p, "qingying_web.py"), app)
        write(os.path.join(self.dir, "version.json"),
              json.dumps({"version": man_ver, "date": man_date, "notes": "x"}, ensure_ascii=False) + "\n")
        readme = "# demo\n"
        if with_badge:
            readme = "![version](https://img.shields.io/badge/version-v%s-FF6A2B)\n\n# demo\n" % badge
        write(os.path.join(self.dir, "README.md"), readme)
        if with_html:
            html = ('<span class="about-ver" id="aboutVer">v%s</span>\n' % about
                    if about is not None else "<span>no ver</span>\n")
            if logv is not None:
                html += '<div class="logv-h"><b>v%s</b><span>d</span></div>\n' % logv
            write(os.path.join(p, "static", "index.html"), html)
        elif os.path.exists(os.path.join(p, "static", "index.html")):
            os.remove(os.path.join(p, "static", "index.html"))
        md_path = os.path.join(self.dir, "CHANGELOG.md")
        if changelog_md is None:
            if os.path.exists(md_path):
                os.remove(md_path)
        else:
            write(md_path, changelog_md)

    def check(self, *args):
        return run(VCHECK, "--repo", self.dir, *args)


# --------------------------------------------------------------------------- version_check
class VersionCheckTests(unittest.TestCase):
    def setUp(self):
        self.r = VersionRepo()

    def tearDown(self):
        shutil.rmtree(self.r.dir, ignore_errors=True)

    def test_dev_check_consistent_passes(self):
        p = self.r.check()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("结论：通过", p.stdout)

    def test_dev_check_allows_128_vs_127(self):
        self.r.write_defaults(app_ver="1.28", app_date="2026-12-30", man_ver="1.27", man_date="2026-12-30",
                              badge="1.27", about="1.28", logv="1.28")
        self.r.commit("dev state")
        p = self.r.check()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)   # 开发期不一致不失败
        self.assertIn("开发期差异", p.stdout)
        self.assertIn("1.28", p.stdout)
        self.assertIn("1.27", p.stdout)

    def test_release_check_consistent_passes(self):
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("结论：通过", p.stdout)

    def test_release_check_rejects_app_version(self):
        self.r.write_defaults(app_ver="1.28")
        self.r.commit("app 1.28")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("app/qingying_web.py", p.stdout)
        self.assertIn("1.28", p.stdout)

    def test_release_check_rejects_manifest_version(self):
        self.r.write_defaults(man_ver="1.29")
        self.r.commit("manifest 1.29")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("version.json", p.stdout)
        self.assertIn("1.29", p.stdout)

    def test_release_check_rejects_date_mismatch(self):
        self.r.write_defaults(app_date="2027-01-06")
        self.r.commit("date mismatch")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("VERSION_DATE", p.stdout)
        self.assertIn("2027-01-06", p.stdout)

    def test_release_check_rejects_bad_date_format(self):
        self.r.write_defaults(man_date="2027/01/05")
        self.r.commit("bad date")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("date 格式错误", p.stdout)

    def test_release_check_rejects_missing_version_date(self):
        self.r.write_defaults(app_ver="1.30", app_date="")
        # 手工去掉 VERSION_DATE
        write(os.path.join(self.r.dir, "app", "qingying_web.py"), 'VERSION = "1.30"\n')
        self.r.commit("no date")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("缺少 VERSION_DATE", p.stdout)

    def test_release_check_rejects_stale_readme_badge(self):
        self.r.write_defaults(badge="1.27")
        self.r.commit("readme")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("README.md", p.stdout)
        self.assertIn("1.27", p.stdout)

    def test_release_check_rejects_missing_readme_badge(self):
        self.r.write_defaults(with_badge=False)
        self.r.commit("no badge")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("未找到可识别的版本徽章", p.stdout)

    def test_release_check_rejects_stale_changelog(self):
        self.r.write_defaults(about="1.28", logv="1.28")
        self.r.commit("old log")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("关于面板", p.stdout)
        self.assertIn("1.28", p.stdout)

    def test_release_check_rejects_missing_changelog_markers(self):
        self.r.write_defaults(about=None, logv=None)
        self.r.commit("no markers")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("aboutVer", p.stdout)

    def test_changelog_md_takes_priority(self):
        self.r.write_defaults(about=None, logv=None, changelog_md="# 更新日志\n\n## v1.30\n- 第一版\n")
        self.r.commit("changelog md")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("CHANGELOG.md", p.stdout)

    def test_changelog_md_wrong_top_version_rejected(self):
        self.r.write_defaults(about=None, logv=None, changelog_md="# 更新日志\n\n## v1.29\n- 旧\n")
        self.r.commit("old changelog md")
        p = self.r.check("--version", "1.30")
        self.assertEqual(p.returncode, 1)
        self.assertIn("CHANGELOG.md", p.stdout)

    # ---- 真实仓库只读（按仓库当前版本动态断言，不再写死历史版本号）----
    def _repo_version(self):
        import re, os
        here = os.path.dirname(os.path.abspath(__file__))
        root = os.path.dirname(os.path.dirname(here))
        t = open(os.path.join(root, "app", "qingying_web.py"), encoding="utf-8").read()
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"', t, re.M)
        self.assertTrue(m, "qingying_web.py 里找不到 VERSION")
        return m.group(1)

    def test_real_repo_dev_state_passes_dev_check(self):
        p = run(VCHECK)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(self._repo_version(), p.stdout)
        self.assertIn("通过", p.stdout)

    def test_real_repo_version_flag_covers_all_sources(self):
        v = self._repo_version()
        p = run(VCHECK, "--version", v)
        for name in ("app/qingying_web.py", "version.json", "README.md", "关于面板"):
            self.assertIn(name, p.stdout)
        # 允许的已知差异只有「开发版 VERSION_DATE 与清单 date 不同」；其余任何文件级不一致都视为失败
        bad = [ln for ln in p.stdout.splitlines() if ln.strip().startswith("✗") and "VERSION_DATE" not in ln]
        self.assertEqual(bad, [], "版本一致性存在非 VERSION_DATE 的问题：%s" % bad)


# --------------------------------------------------------------------------- manifest_check
GOOD_SHA_M = "a" * 64
GOOD_SHA_Z = "b" * 64


def good_manifest(**over):
    d = {
        "version": "1.30",
        "date": "2027-01-05",
        "notes": "本版更新了更新器与若干稳定性问题。",
        "url": "https://github.com/RintoTan/QYing-Local/releases/latest",
        "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases",
        "patches": [],
        "require_full": True,
        "zip": {
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
            "size": 78100000,
            "sha256": GOOD_SHA_Z,
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
        },
        "macos": {
            "file": "QYing-Local-v1.30-macos-source.zip",
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "size": 3400000,
            "sha256": GOOD_SHA_M,
        },
    }
    d.update(over)
    return d


class ManifestCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_man_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def save(self, data, name="version.json"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return p

    def check(self, path, *extra):
        p = run(MCHECK, "check", path, *extra)
        return p

    def test_valid_manifest_passes(self):
        p = self.check(self.save(good_manifest()), "--expect-version", "1.30")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("通过", p.stdout)

    def test_expect_version_mismatch(self):
        p = self.check(self.save(good_manifest()), "--expect-version", "1.31")
        self.assertEqual(p.returncode, 1)
        self.assertIn("1.31", p.stdout)

    def test_template_generation_and_modes(self):
        out = os.path.join(self.tmp, "tpl.json")
        p = run(MCHECK, "template", "--version", "1.30", "--out", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        t = json.load(open(out, encoding="utf-8"))
        self.assertEqual(list(t.keys()), ["version", "date", "notes", "url", "url_gitee", "patches",
                                          "require_full", "zip", "macos"])
        self.assertEqual(t["patches"], [])
        self.assertIs(t["require_full"], True)
        for k in ("url", "size", "sha256", "url_gitee"):
            self.assertIn(k, t["zip"])
            self.assertIn(k, t["macos"])
        self.assertEqual(t["zip"]["url"], "")
        self.assertEqual(t["zip"]["size"], 0)
        self.assertEqual(t["zip"]["sha256"], "")
        self.assertEqual(t["macos"]["url"], "")
        self.assertEqual(t["macos"]["size"], 0)
        self.assertEqual(t["macos"]["sha256"], "")
        self.assertTrue(t["url"].startswith("https://github.com/"))   # 发布页地址可复制真实值
        # 模板模式：结构正确但资产未填 → rc=2
        p2 = self.check(out, "--template")
        self.assertEqual(p2.returncode, 2, p2.stdout)
        self.assertIn("模板未填资产信息", p2.stdout)
        self.assertIn("不可用于发布", p2.stdout)
        # 正式模式：仍算失败
        p3 = self.check(out)
        self.assertEqual(p3.returncode, 1, p3.stdout)
        self.assertIn("模板未填资产信息", p3.stdout)

    def test_template_refuses_to_overwrite_real_version_json(self):
        p = run(MCHECK, "template", "--version", "1.30", "--out", os.path.join(ROOT, "version.json"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("拒绝覆盖", p.stderr)

    def test_bad_json(self):
        p = os.path.join(self.tmp, "bad.json")
        write(p, '{"version": "1.30", ')
        r = self.check(p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不是合法 JSON", r.stderr)

    def test_duplicate_key_rejected(self):
        p = os.path.join(self.tmp, "dup.json")
        write(p, '{"version": "1.30", "version": "1.30"}')
        r = self.check(p)
        self.assertEqual(r.returncode, 1)

    def test_missing_required_fields(self):
        d = good_manifest()
        d.pop("macos")
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("缺少顶层字段：macos", r.stdout)

    def test_bad_version_format(self):
        r = self.check(self.save(good_manifest(version="v1.30")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("version 格式错误", r.stdout)

    def test_bad_date(self):
        r = self.check(self.save(good_manifest(date="2027-13-40")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("date 格式错误", r.stdout)

    def test_patches_scheme_b_validated(self):
        # 方案 B（v1.20–v1.30 已发布版式）：patches 非空时逐条校验 from/url/size/sha256；
        # 缺字段的补丁条目必须被拒（不再要求 patches 必须为空）
        d = good_manifest()
        d["patches"] = [{"from": "1.27", "url": "https://github.com/x/p.zip"}]
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("patches[0].size", r.stdout)
        self.assertIn("patches[0].sha256", r.stdout)
        ok = good_manifest()
        ok["patches"] = [{"from": "1.27", "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-from-1.27-patch.zip",
                          "size": 123, "sha256": "a" * 64}]
        ok["require_full"] = False
        r2 = self.check(self.save(ok))
        self.assertEqual(r2.returncode, 0, r2.stdout)

    def test_require_full_must_be_true(self):
        r = self.check(self.save(good_manifest(require_full=False)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("require_full 必须为 true", r.stdout)

    def test_legacy_patch_field_rejected(self):
        r = self.check(self.save(good_manifest(patch={"from": "1.27", "url": "https://github.com/x/p.zip"})))
        self.assertEqual(r.returncode, 1)
        self.assertIn("旧版顶层 patch", r.stdout)

    def test_macos_must_be_after_zip(self):
        d = good_manifest()
        order = ["version", "date", "notes", "url", "url_gitee", "patches", "require_full", "macos", "zip"]
        d = {k: d[k] for k in order}
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("macos 必须写在 zip 之后", r.stdout)

    def test_macos_nested_zip_rejected(self):
        d = good_manifest()
        d["macos"]["zip"] = {"url": "https://github.com/x/m.zip"}
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("不得嵌套 zip", r.stdout)

    def test_macos_must_be_flat(self):
        d = good_manifest()
        d["macos"]["extra"] = {"a": 1}
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("扁平", r.stdout)

    def test_macos_url_rules(self):
        for bad in ("http://github.com/a.zip", "https://evil.example.com/a.zip", "ftp://github.com/a.zip"):
            d = good_manifest()
            d["macos"]["url"] = bad
            r = self.check(self.save(d))
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("macos.url", r.stdout)
        d = good_manifest()
        d["macos"]["url"] = "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/x.zip"
        self.assertEqual(self.check(self.save(d)).returncode, 0)

    def test_macos_url_gitee_optional_but_validated_when_present(self):
        d = good_manifest()
        d["macos"]["url_gitee"] = ""
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("macos.url_gitee 为空", r.stdout)
        d["macos"]["url_gitee"] = "https://gitee.com.evil.example/a.zip"
        r2 = self.check(self.save(d))
        self.assertEqual(r2.returncode, 1)
        self.assertIn("macos.url_gitee", r2.stdout)

    def test_macos_field_formats(self):
        d = good_manifest()
        d["macos"]["sha256"] = "xyz"
        self.assertEqual(self.check(self.save(d)).returncode, 1)
        d = good_manifest()
        d["macos"]["size"] = "3400000"
        self.assertEqual(self.check(self.save(d)).returncode, 1)
        d = good_manifest()
        d["macos"].pop("size")
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("macos 缺少字段：size", r.stdout)
        d = good_manifest()
        d["macos"]["file"] = "dir/x.zip"
        self.assertEqual(self.check(self.save(d)).returncode, 1)

    def test_zip_field_formats(self):
        d = good_manifest()
        d["zip"]["url"] = "http://github.com/x.zip"
        self.assertEqual(self.check(self.save(d)).returncode, 1)
        d = good_manifest()
        d["zip"].pop("sha256")
        r = self.check(self.save(d))
        self.assertEqual(r.returncode, 1)
        self.assertIn("zip 缺少字段：sha256", r.stdout)

    def test_notes_with_quoted_key_text_rejected(self):
        for bad in ('示例 :"zip": 说明', '示例 {"patches":[]} 说明', '含英文"引号"'):
            r = self.check(self.save(good_manifest(notes=bad)))
            self.assertEqual(r.returncode, 1, bad)
            self.assertIn("notes", r.stdout)
        # 中文引号正常
        r = self.check(self.save(good_manifest(notes="修复了“更新器”与“清单”相关问题。")))
        self.assertEqual(r.returncode, 0, r.stdout)

    def _real_assets(self):
        import zipfile
        mac = os.path.join(self.tmp, "QYing-Local-v1.30-macos-source.zip")
        win = os.path.join(self.tmp, "QYing-Local-v1.30-windows-portable.zip")
        with zipfile.ZipFile(mac, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-macOS-源码/app/qingying_web.py", 'VERSION = "1.30"\n')
        with zipfile.ZipFile(win, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-Windows-免安装/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n')
            z.writestr("清影-Windows-免安装/static/index.html", "<html></html>\n")
        d = good_manifest()
        d["macos"]["size"] = os.path.getsize(mac)
        d["macos"]["sha256"] = sha256_bytes(open(mac, "rb").read())
        d["zip"]["size"] = os.path.getsize(win)
        d["zip"]["sha256"] = sha256_bytes(open(win, "rb").read())
        return d

    def test_assets_dir_recompute(self):
        d = self._real_assets()
        r = self.check(self.save(d), "--assets-dir", self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("macos 资产已复算", r.stdout)
        self.assertIn("zip 资产已复算", r.stdout)
        d["macos"]["sha256"] = "c" * 64     # 抄错 / 旧版本残留
        r2 = self.check(self.save(d), "--assets-dir", self.tmp)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("macos 资产 SHA256 不符", r2.stdout)
        d = good_manifest()
        d["macos"]["file"] = "missing.zip"
        r3 = self.check(self.save(d), "--assets-dir", self.tmp)
        self.assertEqual(r3.returncode, 1)
        self.assertIn("macos 对应资产不存在", r3.stdout)

    def test_assets_dir_symlink_and_same_file(self):
        d = self._real_assets()
        outside = os.path.join(self.tmp, "..", os.path.basename(self.tmp) + "_outside")
        os.makedirs(outside, exist_ok=True)
        real = os.path.join(outside, "mac.zip")
        shutil.copyfile(os.path.join(self.tmp, d["macos"]["file"]), real)
        alt = os.path.join(self.tmp, "alt")
        os.makedirs(alt, exist_ok=True)
        shutil.copyfile(os.path.join(self.tmp, d["zip"]["url"].rsplit("/", 1)[-1]), os.path.join(alt, d["zip"]["url"].rsplit("/", 1)[-1]))
        os.symlink(real, os.path.join(alt, d["macos"]["file"]))
        try:
            r = self.check(self.save(d), "--assets-dir", alt)
        finally:
            shutil.rmtree(outside, ignore_errors=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("不能是符号链接", r.stdout)
        d2 = self._real_assets()
        d2["macos"]["file"] = d2["zip"]["url"].rsplit("/", 1)[-1]
        d2["macos"]["size"] = d2["zip"]["size"]
        d2["macos"]["sha256"] = d2["zip"]["sha256"]
        r2 = self.check(self.save(d2), "--assets-dir", self.tmp)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("指向同一个资产文件", r2.stdout)

    def test_json_mode(self):
        r = self.check(self.save(good_manifest()), "--json")
        self.assertEqual(r.returncode, 0)
        out = json.loads(r.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["errors"], [])


# --------------------------------------------------------------------------- 旧客户端兼容性（静态模拟）
class LegacyCompatTests(unittest.TestCase):
    """注意：这里只是 Python 侧字段语义 + C# 字符串定位算法的移植模拟，不是 .NET 编译执行，也不是 Windows 实机。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_leg_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_python_v127_ignores_macos_and_keeps_full_update_fields(self):
        raw = json.dumps(good_manifest(), ensure_ascii=False, indent=2)
        m = json.loads(raw)
        # 旧 Python 客户端读的键仍齐全且类型不变
        self.assertEqual(m["version"], "1.30")
        self.assertIsInstance(m["zip"], dict)
        self.assertTrue(m["zip"]["url"].startswith("https://github.com/"))
        self.assertEqual(len(m["zip"]["sha256"]), 64)
        # patches 为空 + 无顶层 patch → 不会走增量，can_patch=False，只剩全量
        pinfo = None
        for it in (m.get("patches") or []):
            if isinstance(it, dict) and str(it.get("from") or "") == "1.27":
                pinfo = it
        if pinfo is None:
            pinfo = m.get("patch") if isinstance(m.get("patch"), dict) else None
        self.assertIsNone(pinfo)
        self.assertEqual(m["patches"], [])
        self.assertIs(m["require_full"], True)

    def test_csharp_string_locator_reads_zip_not_macos(self):
        """按 QYingLocal.cs 的 IndexOf/正则逻辑逐行移植（Python re），对最终清单文本模拟取值。"""
        raw = json.dumps(good_manifest(), ensure_ascii=False, indent=2)

        def jstr(s, key):
            mm = re.search(r'"' + re.escape(key) + r'"\s*:\s*"([^"]*)"', s)
            return mm.group(1) if mm else None

        zi = raw.find('"zip"')
        self.assertGreater(zi, 0)
        self.assertLess(zi, raw.find('"macos"'))          # macos 在 zip 之后
        zblock = raw[zi:]
        zurl = jstr(zblock, "url")
        zsha = jstr(zblock, "sha256")
        self.assertTrue(zurl.endswith("windows-portable.zip"))
        self.assertEqual(zsha, GOOD_SHA_Z)
        self.assertNotIn("macos-source", zurl)
        self.assertNotEqual(zsha, GOOD_SHA_M)
        # patches 为空 → 找不到基线块，回落整包
        ai = raw.find('"patches"')
        ab = raw.find("[", ai)
        ae = raw.find("]", ab)
        arr = raw[ab:ae + 1]
        self.assertEqual(arr.replace(" ", ""), "[]")
        self.assertEqual(re.findall(r"\{[^{}]*\}", arr), [])
        # notes 不含带引号键名 → IndexOf 不会误定位
        notes = jstr(raw, "notes")
        self.assertNotIn('"', notes)
        for key in ("zip", "patches", "macos"):
            self.assertNotIn('"%s"' % key, notes)

    def _locate(self, raw):
        """QYingLocal.cs:2467-2475 的移植：zi = IndexOf("\"zip\"") → zblock 取 url/sha256。"""
        def jstr(seg, key):
            mm = re.search(r'"' + re.escape(key) + r'"\s*:\s*"([^"]*)"', seg)
            return mm.group(1) if mm else None
        zi = raw.find('"zip"')
        seg = raw[zi:] if zi >= 0 else ""
        return zi, jstr(seg, "url"), jstr(seg, "sha256")

    def test_escaped_quote_in_notes_does_not_break_old_locator(self):
        """与 INT-02B-05 C17 一致：notes 里嵌 JSON 示例（引号被转义为 \"）时，旧解析器仍取到真正的 zip。"""
        d = good_manifest()
        d["notes"] = '示例 {"zip":{"url":"https://example.com/evil.zip","sha256":"' + "e" * 64 + '"}}'
        raw = json.dumps(d, ensure_ascii=False, indent=2)
        zi, zurl, zsha = self._locate(raw)
        self.assertGreater(zi, raw.find('"notes"'))
        self.assertTrue(zurl.endswith("windows-portable.zip"), zurl)
        self.assertEqual(zsha, GOOD_SHA_Z)

    def test_notes_ending_with_quoted_key_does_break_old_locator(self):
        """INT-02B-05 X1：notes 以 \"zip 结尾时原文出现 "zip"，旧定位跑进 notes，取到顶层 url 与别的 sha。"""
        d = good_manifest()
        d["notes"] = '本次修复 "zip'
        raw = json.dumps(d, ensure_ascii=False, indent=2)
        zi, zurl, zsha = self._locate(raw)
        self.assertLess(zi, raw.find('"patches"'))          # 定位点落在 notes 内
        self.assertNotEqual(zurl, d["zip"]["url"])          # 取到的不是 zip.url
        self.assertTrue(zurl.endswith("/releases/latest"), zurl)
        # zblock 从 notes 内开始，sha256 仍会取到后面 zip 的那一个（解析结果 = 错误 url + 正确 sha），
        # 结果必然是下载一个 HTML 页面后 sha 校验失败 —— 更新失败而非成功，但属于解析被污染。
        self.assertEqual(zsha, GOOD_SHA_Z)

    def test_validator_blocks_any_english_quote_in_notes(self):
        r = run(MCHECK, "check", self._write(good_manifest(notes='本次修复 "zip')))
        self.assertEqual(r.returncode, 1)
        self.assertIn("notes 含英文双引号", r.stdout)

    def _write(self, data):
        p = os.path.join(self.tmp, "m.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return p

if __name__ == "__main__":
    unittest.main(verbosity=2)
