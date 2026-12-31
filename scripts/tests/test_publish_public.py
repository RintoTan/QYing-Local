#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-08-01 回归测试：全部在 /tmp 的临时仓库 + bare 仓库里跑真实 git，不联网、不碰真实仓库。

运行：python3 scripts/tests/test_publish_public.py   （或 pytest）
"""
import copy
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
SCRIPT = os.path.abspath(os.path.join(HERE, "..", "publish_public.py"))
ROOT = os.path.dirname(os.path.dirname(HERE))

ENV = os.environ.copy()
ENV.update({
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
})

SHA_ZIP = "b" * 64
SHA_MAC = "a" * 64


def manifest_130(**over):
    """方案 A 的 v1.30 合法清单（供夹具与各用例改单字段用）。"""
    d = {
        "version": "1.30",
        "date": "2027-01-05",
        "notes": "公开版说明",
        "url": "https://github.com/RintoTan/QYing-Local/releases/latest",
        "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases",
        "patches": [],
        "require_full": True,
        "zip": {
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
            "size": 78100000,
            "sha256": SHA_ZIP,
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
        },
        "macos": {
            "file": "QYing-Local-v1.30-macos-source.zip",
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "size": 3400000,
            "sha256": SHA_MAC,
        },
    }
    d.update(over)
    return d


FIXTURE = {
    "README.md": "![version](https://img.shields.io/badge/version-v1.30-FF6A2B?style=flat-square)\n\n# QYing demo\n\nv1.30\n",
    "LICENSE": "MIT License\n",
    ".gitignore": "release/\napp/.venv/\n",
    ".gitattributes": "* text=auto\n",
    "version.json": json.dumps(manifest_130(), ensure_ascii=False, indent=1) + "\n",
    "app/qingying_web.py": 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n',
    "app/qingying_run.py": "# launcher entry\n",
    "app/vendor-media-parser/LICENSE": "MIT\n",
    "app/vendor-media-parser/README.md": "# vendor readme\n",
    "app/vendor-media-parser/SECURITY.md": "# vendor security\n",
    "app/vendor-media-parser/.env.example": "KEY=value\n",
    "app/vendor-media-parser/src/parser.py": "# vendor src\n",
    "app/vendor-media-parser/tests/test_parser.py": "# upstream test (should be excluded)\n",
    "app/vendor-media-parser/docs/api.md": "# upstream docs (should be excluded)\n",
    "app/static/index.html": ("<!doctype html><title>v1.30</title>\n"
                              "<span class=\"about-ver\" id=\"aboutVer\">v1.30</span>\n"
                              "<div class=\"logv-h\"><b>v1.30</b><span>2027-01-05</span></div>\n"),
    "app/requirements.txt": "flask\n",
    "launcher/macos/QYingLocal.swift": "// swift launcher\n",
    "launcher/QYingLocal.cs": "// cs launcher\n",
    "launcher/build.ps1": "# build\n",
    "proto/batch-download-v2.html": "<html>proto</html>\n",
    "docs/screenshots/home.png": "PNG",
    "docs/screenshots/notes.txt": "not a screenshot\n",
    "docs/screenshots-v1/home.png": "PNG",
    "docs/DEVELOPMENT_STATUS.md": "# internal status\n开发版 v1.28 未发布\n",
    "docs/DEVELOPMENT_HANDOFF.md": "# handoff\n",
    "docs/DEVELOPMENT_SETUP.md": "# setup\n",
    "docs/FEATURE_PROTECTION.md": "# internal\n",
    "docs/SPRINT_HISTORY.md": "# sprints\n",
    "docs/本地项目地图.md": "# map\n",
    "清影-开发文档.md": "# 开发文档（历史上已公开）\n",
    "scripts/publish_public.py": "# script\n",
    "scripts/build_patch.py": "# build patch\n",
    "video/demo/a.mp4": "mp4",
    "release/win.zip": "PK",
    "patch-old.patch": "diff",
    "NOTES.txt": "unmapped file\n",
    "notes/scratch.md": "# not whitelisted\n",
}
# .gitignore 会忽略 release/ 等，测试里显式强制加入，确保“被禁止的路径确实在源提交树里”
FORCE_ADD = ("video/demo/a.mp4", "release/win.zip", "patch-old.patch")

EXPECT_INCLUDED = {
    "README.md", "LICENSE", ".gitignore", ".gitattributes", "version.json",
    "app/qingying_web.py", "app/qingying_run.py", "app/static/index.html", "app/requirements.txt",
    "app/vendor-media-parser/LICENSE", "app/vendor-media-parser/README.md",
    "app/vendor-media-parser/SECURITY.md", "app/vendor-media-parser/.env.example",
    "app/vendor-media-parser/src/parser.py",
    "launcher/macos/QYingLocal.swift", "launcher/QYingLocal.cs", "launcher/build.ps1",
    "docs/screenshots/home.png",
}
EXPECT_EXCLUDED_NEW = ("清影-开发文档.md", "proto/batch-download-v2.html",
                       "app/vendor-media-parser/tests/test_parser.py",
                       "app/vendor-media-parser/docs/api.md")


class Sandbox:
    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="qy_pubtest_")
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.git(["init", "-q", "-b", "main"])
        self.git(["config", "user.name", "t"])
        self.git(["config", "user.email", "t@example.com"])
        self.git(["config", "commit.gpgsign", "false"])
        self.git(["config", "tag.gpgsign", "false"])
        self.git(["config", "core.autocrlf", "false"])

        # 父提交（模拟线上 v1.27 main，与开发线无共同祖先）
        self.write("README.md", "# QYing\n\nv1.27\n")
        self.write("LICENSE", "MIT License\n")
        self.write("version.json", json.dumps({"version": "1.27", "date": "2026-12-28", "notes": "old"}) + "\n")
        self.commit("v1.27")
        self.parent = self.rev("HEAD")

        # 孤儿开发线
        self.git(["checkout", "-q", "--orphan", "dev/v1.28-review"])
        self.git(["read-tree", "--empty"])
        for name in os.listdir(self.repo):
            if name == ".git":
                continue
            p = os.path.join(self.repo, name)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        for rel, content in FIXTURE.items():
            self.write(rel, content)
        self.assets = os.path.join(self.root, "assets")
        os.makedirs(self.assets, exist_ok=True)
        self.win_name = "QYing-Local-v1.30-windows-portable.zip"
        self.mac_name = "QYing-Local-v1.30-macos-source.zip"
        self._make_assets()
        self.write("version.json", json.dumps(self.manifest, ensure_ascii=False, indent=1) + "\n")
        self.git(["add", "-A"])
        self.git(["add", "-f", *FORCE_ADD])
        self.commit("dev work")
        self.source = self.rev("HEAD")

        self.bare = {}
        for name in ("origin", "gitee"):
            path = os.path.join(self.root, name + ".git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", path], check=True, env=ENV)
            self.git(["remote", "add", name, path])
            self.git(["push", "-q", name, "refs/heads/main:refs/heads/main"])
            self.bare[name] = path

    def _make_assets(self):
        win = os.path.join(self.assets, self.win_name)
        with zipfile.ZipFile(win, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-Windows-免安装/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n')
            z.writestr("清影-Windows-免安装/static/index.html", "<html>1.30</html>\n")
        mac = os.path.join(self.assets, self.mac_name)
        with zipfile.ZipFile(mac, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-macOS-源码/README-macOS.txt", "readme\n")
            z.writestr("清影-macOS-源码/app/qingying_web.py", 'VERSION = "1.30"\n')
        self.manifest = manifest_130()
        self.manifest["zip"]["size"] = os.path.getsize(win)
        self.manifest["zip"]["sha256"] = hashlib.sha256(self._rd(win)).hexdigest()
        self.manifest["macos"]["size"] = os.path.getsize(mac)
        self.manifest["macos"]["sha256"] = hashlib.sha256(self._rd(mac)).hexdigest()

    @staticmethod
    def _rd(path):
        with open(path, "rb") as f:
            return f.read()

    def manifest_with(self, **over):
        d = copy.deepcopy(self.manifest)
        d.update(over)
        return d

    # ---- 基础工具 ----
    def git(self, args, cwd=None, check=True, input=None):
        p = subprocess.run(["git"] + list(args), cwd=cwd or self.repo, env=ENV,
                           capture_output=True, text=True, input=input)
        if check and p.returncode != 0:
            raise AssertionError("git %s 失败：%s %s" % (args, p.stdout, p.stderr))
        return p

    def write(self, rel, content):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)

    def commit(self, msg, amend=False):
        self.git(["add", "-A"])
        args = ["commit", "-q", "--allow-empty"] + (["--amend"] if amend else []) + ["-m", msg]
        self.git(args)
        return self.rev("HEAD")

    def rev(self, ref):
        return self.git(["rev-parse", ref]).stdout.strip()

    def tree_of(self, ref):
        return self.git(["rev-parse", ref + "^{tree}"]).stdout.strip()

    def ls_tree(self, ref):
        out = self.git(["ls-tree", "-r", "-z", "--name-only", ref]).stdout
        return set(x for x in out.split("\0") if x)

    def parents_of(self, ref):
        return self.git(["rev-list", "--parents", "-n1", ref]).stdout.split()[1:]

    def remote_sha(self, name, ref="refs/heads/main"):
        out = self.git(["ls-remote", name, ref]).stdout
        for line in out.splitlines():
            sha, r = line.split("\t")
            if r.strip() == ref:
                return sha.strip()
        return None

    def remote_tags(self, name):
        out = self.git(["ls-remote", "--tags", name]).stdout
        tags = {}
        for line in out.splitlines():
            sha, ref = line.split("\t")
            tags[ref.strip()] = sha.strip()
        return tags

    def run(self, cmd, *args):
        argv = [sys.executable, SCRIPT, cmd] + list(args) + ["--repo", self.repo, "--json"]
        p = subprocess.run(argv, env=ENV, capture_output=True, text=True)
        out = None
        if p.stdout.strip():
            try:
                out = json.loads(p.stdout)
            except ValueError:
                out = {"raw": p.stdout}
        return p.returncode, out, p.stderr

    # ---- 命令快捷方式 ----
    def plan(self, *extra, source=None, parent=None, expect=None, version="1.30", assets=True):
        args = ["--version", version,
                "--source", self.source if source is None else source,
                "--parent", self.parent if parent is None else parent,
                "--expect-parent", self.parent if expect is None else expect]
        if assets:
            args += ["--assets-dir", self.assets]
        return self.run("plan", *(args + list(extra)))

    def check(self):
        return self.run("check", "--version", "1.30")

    def push(self, *extra):
        return self.run("push", "--version", "1.30", *extra)

    def tag(self, *extra, tag="v1.30"):
        return self.run("tag", "--version", "1.30", "--tag", tag, *extra)

    # ---- 故障注入 ----
    def add_hook(self, bare_name, hook, body):
        p = os.path.join(self.bare[bare_name], "hooks", hook)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)
        return p

    def reject_pushes(self, bare_name):
        self.add_hook(bare_name, "pre-receive", "exit 1")

    def clear_hooks(self, bare_name):
        d = os.path.join(self.bare[bare_name], "hooks")
        for name in os.listdir(d):
            if not name.endswith(".sample"):
                os.remove(os.path.join(d, name))

    def make_other_clone(self, remote="origin"):
        """克隆 bare 的 main，做一个新提交但先不推；返回 clone 路径。"""
        path = os.path.join(self.root, "other-" + remote)
        self.git(["clone", "-q", "-b", "main", self.bare[remote], path], cwd=self.root)
        self.git(["config", "user.name", "o"], cwd=path)
        self.git(["config", "user.email", "o@example.com"], cwd=path)
        self.write_in(path, "OTHER.txt", "someone else\n")
        self.git(["add", "-A"], cwd=path)
        self.git(["commit", "-qm", "other commit"], cwd=path)
        return path

    @staticmethod
    def write_in(path, rel, content):
        p = os.path.join(path, rel)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)


class Base(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        shutil.rmtree(self.sb.root, ignore_errors=True)

    # 常用断言
    def assertPlanOk(self, rc_out_err):
        rc, out, err = rc_out_err
        self.assertEqual(rc, 0, "plan 失败 rc=%s out=%s err=%s" % (rc, out, err))
        self.assertRegex(out["candidate_sha"], r"^[0-9a-f]{40}$")
        return out


# ===========================================================================
class CandidateTests(Base):
    def test_plan_creates_candidate_with_explicit_parent_no_root_commit(self):
        out = self.assertPlanOk(self.sb.plan())
        cand = out["candidate_sha"]
        self.assertEqual(out["mode"], "created")
        self.assertEqual(self.sb.parents_of(cand), [self.sb.parent])  # 单父 = 显式 parent，非根提交
        self.assertEqual(self.sb.tree_of(cand), out["tree_sha"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)
        self.assertEqual(out["file_count"], len(EXPECT_INCLUDED))
        self.assertEqual(out["parent_sha"], self.sb.parent)
        # 没有 public 分支也能工作；且不应创建 public 分支
        self.assertNotIn("public", self.sb.git(["branch", "--list", "public"]).stdout)
        self.assertTrue(os.path.exists(out["state_file"]))

    def test_plan_reuses_same_candidate_on_rerun(self):
        first = self.assertPlanOk(self.sb.plan())
        second = self.assertPlanOk(self.sb.plan())
        self.assertEqual(first["candidate_sha"], second["candidate_sha"])
        self.assertEqual(second["mode"], "reused")
        # 候选引用仍然只有一个提交，且父仍是 parent
        self.assertEqual(self.sb.parents_of(second["candidate_sha"]), [self.sb.parent])

    def test_plan_rejects_missing_parent(self):
        rc, out, _ = self.sb.plan(parent="")
        self.assertEqual(rc, 1)
        self.assertIn("parent", out["error"])
        self.assertNotEqual(self.sb.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)

    def test_plan_rejects_missing_source(self):
        rc, out, _ = self.sb.plan(source="")
        self.assertEqual(rc, 1)
        self.assertIn("source", out["error"])

    def test_plan_rejects_unresolvable_source(self):
        rc, out, _ = self.sb.plan(source="deadbeefdeadbeefdeadbeefdeadbeefdeadbeef")
        self.assertEqual(rc, 1)
        self.assertIn("无法解析", out["error"])

    def test_plan_rejects_parent_vs_expect_parent_mismatch(self):
        rc, out, _ = self.sb.plan(expect=self.sb.source)
        self.assertEqual(rc, 1)
        self.assertIn("不一致", out["error"])
        self.assertNotEqual(self.sb.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)

    def test_plan_rejects_changed_source_without_new_candidate(self):
        first = self.assertPlanOk(self.sb.plan())
        self.sb.write("app/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n# changed\n')
        self.sb.commit("change app")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 3)
        self.assertIn("--new-candidate", out["error"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), first["candidate_sha"])

    def test_plan_rejects_source_change_even_when_tree_identical(self):
        first = self.assertPlanOk(self.sb.plan())
        self.sb.write("scripts/only-internal.py", "# internal only\n")
        self.sb.git(["add", "-A"])
        self.sb.commit("internal only change")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 3)  # tree 相同但 source_sha 变了 → 必须拒绝复用
        self.assertIn("source_sha", out["error"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), first["candidate_sha"])

    def test_plan_recovers_state_when_file_missing_but_ref_exists(self):
        first = self.assertPlanOk(self.sb.plan())
        os.remove(first["state_file"])
        out = self.assertPlanOk(self.sb.plan())
        self.assertEqual(out["candidate_sha"], first["candidate_sha"])
        self.assertEqual(out["mode"], "reused-recovered-state")
        with open(out["state_file"], encoding="utf-8") as f:
            st = json.load(f)
        self.assertEqual(st["candidate_sha"], first["candidate_sha"])
        self.assertTrue(st["recovered_from_ref"])

    def test_plan_refuses_when_state_exists_but_ref_missing(self):
        first = self.assertPlanOk(self.sb.plan())
        self.sb.git(["update-ref", "-d", "refs/qy/publish/1.30"])
        # 提交对象还在，但引用没了；脚本不得重新生成候选
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 3)
        self.assertIn("候选引用", out["error"])
        self.assertTrue(os.path.exists(first["state_file"]))
        self.assertNotEqual(self.sb.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)

    def test_plan_new_candidate_allowed_when_remotes_not_candidate(self):
        first = self.assertPlanOk(self.sb.plan())
        self.sb.write("app/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n# rebuilt\n')
        self.sb.commit("change app")
        self.sb.source = self.sb.rev("HEAD")
        out = self.assertPlanOk(self.sb.plan("--new-candidate"))
        self.assertEqual(out["mode"], "rebuilt")
        self.assertNotEqual(out["candidate_sha"], first["candidate_sha"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), out["candidate_sha"])

    def test_plan_new_candidate_refused_when_remote_already_at_candidate(self):
        first = self.assertPlanOk(self.sb.plan())
        rc, out, _ = self.sb.push("--github", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_sha("origin"), first["candidate_sha"])
        self.sb.write("app/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n# rebuilt\n')
        self.sb.commit("change app")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan("--new-candidate")
        self.assertEqual(rc, 3)
        self.assertIn("禁止替换候选", out["error"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), first["candidate_sha"])

    def test_plan_version_must_match_version_json(self):
        rc, out, _ = self.sb.plan(version="1.31")
        self.assertEqual(rc, 1)
        self.assertIn("version.json", out["error"])

    def test_plan_rejects_app_version_mismatch(self):
        self.sb.write("app/qingying_web.py", 'VERSION = "1.28"\nVERSION_DATE = "2027-01-05"\n')
        self.sb.commit("downgrade app version", amend=True)
        self.sb.source = self.sb.rev("HEAD")
        rc, out, err = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("app/qingying_web.py", out["error"])
        self.assertIn("1.28", out["error"])
        self.assertIn("1.30", out["error"])
        self.assertNotEqual(self.sb.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)

    # ---- INT-02B-08-03：版本一致性硬门禁 ----
    def test_plan_rejects_manifest_version_mismatch(self):
        self.sb.write("version.json", json.dumps(self.sb.manifest_with(version="1.29"), ensure_ascii=False, indent=1) + "\n")
        self.sb.commit("manifest 1.29")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("version.json", out["error"])
        self.assertIn("1.29", out["error"])

    def test_plan_rejects_date_mismatch(self):
        self.sb.write("app/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-06"\n')
        self.sb.commit("date differs")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("VERSION_DATE", out["error"])
        self.assertIn("2027-01-06", out["error"])

    def test_plan_rejects_bad_date_format(self):
        self.sb.write("version.json", json.dumps(self.sb.manifest_with(date="2027/01/05"), ensure_ascii=False, indent=1) + "\n")
        self.sb.commit("bad date format")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("date 格式错误", out["error"])

    def test_plan_rejects_missing_date_field(self):
        d = self.sb.manifest_with()
        d.pop("date")
        self.sb.write("version.json", json.dumps(d, ensure_ascii=False, indent=1) + "\n")
        self.sb.commit("drop date")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("缺少 date", out["error"])

    def test_plan_rejects_stale_readme_badge(self):
        self.sb.write("README.md", "![version](https://img.shields.io/badge/version-v1.27-FF6A2B)\n\n# demo\n")
        self.sb.commit("stale readme")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("README.md", out["error"])
        self.assertIn("1.27", out["error"])

    def test_plan_rejects_missing_readme_badge(self):
        self.sb.write("README.md", "# demo without badge\n")
        self.sb.commit("no badge")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("未找到可识别的版本徽章", out["error"])

    def test_plan_rejects_stale_changelog(self):
        self.sb.write("app/static/index.html",
                      '<span id="aboutVer">v1.28</span><div class="logv-h"><b>v1.28</b><span>2026-12-30</span></div>\n')
        self.sb.commit("stale changelog")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("更新日志", out["error"])
        self.assertIn("1.28", out["error"])

    def test_plan_rejects_missing_changelog_markers(self):
        self.sb.write("app/static/index.html", "<html><body>no changelog markers</body></html>\n")
        self.sb.commit("no changelog")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("aboutVer", out["error"])

    def test_plan_reports_version_check_in_output(self):
        out = self.assertPlanOk(self.sb.plan())
        vc = out["version_check"]
        self.assertTrue(vc["ok"])
        self.assertEqual(vc["app_version"], "1.30")
        self.assertEqual(vc["manifest_version"], "1.30")
        self.assertEqual(vc["readme_version"], "1.30")
        self.assertEqual(vc["changelog_version"], "1.30")


    # ---- INT-02B-08-04：清单结构门禁接入 plan / 状态完整性 / 并发 ----
    def _put_manifest(self, data):
        self.sb.write("version.json", json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        self.sb.commit("manifest edit")
        self.sb.source = self.sb.rev("HEAD")

    def test_plan_reports_manifest_check(self):
        out = self.assertPlanOk(self.sb.plan())
        self.assertEqual(out["manifest_check"], {"ok": True, "errors": 0, "todos": 0})

    def test_plan_rejects_malformed_patches(self):
        # 方案 B 允许 patches 非空，但每条必须完整（from/url/size/sha256）；残缺条目必须被清单门禁拒绝
        self._put_manifest(self.sb.manifest_with(patches=[{"from": "1.27", "url": "https://github.com/x/p.zip"}]))
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("patches[0].size", out["error"])

    def test_plan_rejects_require_full_false(self):
        self._put_manifest(self.sb.manifest_with(require_full=False))
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("require_full", out["error"])

    def test_plan_rejects_macos_before_zip(self):
        d = self.sb.manifest_with()
        order = ["version", "date", "notes", "url", "url_gitee", "patches", "require_full", "macos", "zip"]
        self._put_manifest({k: d[k] for k in order})
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 必须写在 zip 之后", out["error"])

    def test_plan_rejects_http_macos_url(self):
        d = self.sb.manifest_with()
        d["macos"]["url"] = "http://github.com/x/m.zip"
        self._put_manifest(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos.url", out["error"])

    def test_plan_rejects_empty_macos_block(self):
        d = self.sb.manifest_with()
        d["macos"]["sha256"] = ""
        self._put_manifest(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos.sha256 未填写", out["error"])

    def test_plan_verifies_assets_and_rejects_sha_mismatch(self):
        out = self.assertPlanOk(self.sb.plan())
        self.assertTrue(out["assets_verified"])
        self.assertEqual(out["assets_dir"], self.sb.assets)
        before = self.sb.rev("refs/qy/publish/1.30")
        d = self.sb.manifest_with()
        d["macos"]["sha256"] = "c" * 64
        self._put_manifest(d)
        rc, out2, _ = self.sb.plan()
        self.assertEqual(rc, 1, out2)
        self.assertIn("macos 资产 SHA256 不符", out2["error"])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), before)

    def test_check_and_push_reject_tampered_state_parent(self):
        out = self.assertPlanOk(self.sb.plan())
        sp = out["state_file"]
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st["parent_sha"] = self.sb.source      # 篡改：把父指向别的提交
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        rc, o, _ = self.sb.check()
        self.assertEqual(rc, 3, o)
        self.assertIn("父提交", o["error"])
        rc, o, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, o)
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)

    def test_check_and_push_reject_tampered_state_tree(self):
        out = self.assertPlanOk(self.sb.plan())
        sp = out["state_file"]
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st["tree_sha"] = "0" * 40
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        rc, o, _ = self.sb.check()
        self.assertEqual(rc, 3, o)
        self.assertIn("tree", o["error"])
        rc, o, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, o)

    def test_check_rejects_state_missing_fields(self):
        out = self.assertPlanOk(self.sb.plan())
        sp = out["state_file"]
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st.pop("candidate_sha")
        st.pop("tree_sha")
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        rc, o, _ = self.sb.check()
        self.assertEqual(rc, 3, o)
        self.assertIn("缺少字段", o["error"])
        self.assertIn("candidate_sha", o["error"])

    def test_check_rejects_corrupt_state_json(self):
        out = self.assertPlanOk(self.sb.plan())
        with open(out["state_file"], "w", encoding="utf-8") as f:
            f.write("{not json")
        rc, o, _ = self.sb.check()
        self.assertEqual(rc, 3, o)
        self.assertIn("状态文件损坏", o["error"])

    def test_tag_rejects_tampered_state(self):
        out = self.assertPlanOk(self.sb.plan())
        self.assertEqual(self.sb.push("--all", "--approved")[0], 0)
        sp = out["state_file"]
        with open(sp, encoding="utf-8") as f:
            st = json.load(f)
        st["parent_sha"] = self.sb.source
        with open(sp, "w", encoding="utf-8") as f:
            json.dump(st, f)
        rc, o, _ = self.sb.tag()
        self.assertEqual(rc, 3, o)
        self.assertEqual(self.sb.git(["tag", "-l"], check=False).stdout.strip(), "")

    def test_no_tmp_state_left_behind(self):
        self.assertPlanOk(self.sb.plan())
        d = os.path.join(self.sb.repo, "release", "publish-state")
        self.assertEqual([f for f in os.listdir(d) if f.endswith(".tmp")], [])

    def test_concurrent_plan_yields_single_same_candidate(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:
            rs = list(ex.map(lambda _: self.sb.plan(), range(2)))
        codes = [r[0] for r in rs]
        self.assertEqual(codes, [0, 0], [r[1] for r in rs])
        cands = {r[1]["candidate_sha"] for r in rs}
        self.assertEqual(len(cands), 1)
        modes = sorted(r[1]["mode"] for r in rs)
        self.assertEqual(modes, ["created", "reused-concurrent"], modes)
        cand = cands.pop()
        self.assertEqual(self.sb.parents_of(cand), [self.sb.parent])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)


# ===========================================================================
class AssetsGateTests(Base):
    """INT-02B-08-05：正式候选必须按实际文件复算 Windows/macOS 两套资产。"""

    def _put(self, data):
        self.sb.write("version.json", json.dumps(data, ensure_ascii=False, indent=1) + "\n")
        self.sb.commit("manifest edit")
        self.sb.source = self.sb.rev("HEAD")

    def _no_candidate(self):
        self.assertNotEqual(self.sb.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(self.sb.repo, "release", "publish-state", "1.30.json")))

    def test_assets_dir_required(self):
        rc, out, _ = self.sb.plan(assets=False)
        self.assertEqual(rc, 1, out)
        self.assertIn("必须提供 --assets-dir", out["error"])
        self._no_candidate()

    def test_assets_dir_missing(self):
        rc, out, _ = self.sb.plan("--assets-dir", os.path.join(self.sb.root, "no-such-dir"))
        self.assertEqual(rc, 1, out)
        self.assertIn("资产目录不存在", out["error"])
        self._no_candidate()

    def test_windows_asset_missing(self):
        alt = os.path.join(self.sb.root, "alt1")
        os.makedirs(alt)
        shutil.copyfile(os.path.join(self.sb.assets, self.sb.mac_name), os.path.join(alt, self.sb.mac_name))
        rc, out, _ = self.sb.plan("--assets-dir", alt)
        self.assertEqual(rc, 1, out)
        self.assertIn("zip 对应资产不存在", out["error"])
        self._no_candidate()

    def test_macos_asset_missing(self):
        alt = os.path.join(self.sb.root, "alt2")
        os.makedirs(alt)
        shutil.copyfile(os.path.join(self.sb.assets, self.sb.win_name), os.path.join(alt, self.sb.win_name))
        rc, out, _ = self.sb.plan("--assets-dir", alt)
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 对应资产不存在", out["error"])
        self._no_candidate()

    def test_windows_sha_mismatch(self):
        d = self.sb.manifest_with()
        d["zip"]["sha256"] = "d" * 64
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("zip 资产 SHA256 不符", out["error"])
        self.assertIn("实际", out["error"])
        self._no_candidate()

    def test_macos_sha_mismatch_message_has_expected_and_actual(self):
        d = self.sb.manifest_with()
        d["macos"]["sha256"] = "e" * 64
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 资产 SHA256 不符", out["error"])
        self.assertIn("e" * 64, out["error"])
        self.assertIn(self.sb.manifest["macos"]["sha256"], out["error"])
        self._no_candidate()

    def test_windows_size_mismatch(self):
        d = self.sb.manifest_with()
        d["zip"]["size"] = d["zip"]["size"] + 1
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("zip 资产大小不符", out["error"])
        self._no_candidate()

    def test_macos_size_mismatch(self):
        d = self.sb.manifest_with()
        d["macos"]["size"] = d["macos"]["size"] - 1
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 资产大小不符", out["error"])
        self._no_candidate()

    def test_asset_filename_mismatch(self):
        d = self.sb.manifest_with()
        d["macos"]["file"] = "renamed-mac.zip"
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 对应资产不存在", out["error"])
        self.assertIn("renamed-mac.zip", out["error"])
        self._no_candidate()

    def test_symlink_outside_assets_dir_rejected(self):
        outside = os.path.join(self.sb.root, "outside")
        os.makedirs(outside)
        real = os.path.join(outside, self.sb.mac_name)
        shutil.copyfile(os.path.join(self.sb.assets, self.sb.mac_name), real)
        alt = os.path.join(self.sb.root, "alt3")
        os.makedirs(alt)
        shutil.copyfile(os.path.join(self.sb.assets, self.sb.win_name), os.path.join(alt, self.sb.win_name))
        os.symlink(real, os.path.join(alt, self.sb.mac_name))
        rc, out, _ = self.sb.plan("--assets-dir", alt)
        self.assertEqual(rc, 1, out)
        self.assertIn("不能是符号链接", out["error"])
        self._no_candidate()

    def test_path_traversal_in_manifest_rejected(self):
        # 在 assets 上一级放一个合法 zip，清单里用 ../ 指过去
        shutil.copyfile(os.path.join(self.sb.assets, self.sb.mac_name), os.path.join(self.sb.root, "evil.zip"))
        d = self.sb.manifest_with()
        d["macos"]["file"] = "../evil.zip"
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos", out["error"])
        self.assertIn("路径", out["error"])
        self._no_candidate()

    def test_both_assets_point_to_same_file_rejected(self):
        d = self.sb.manifest_with()
        d["macos"]["file"] = self.sb.win_name
        d["macos"]["size"] = self.sb.manifest["zip"]["size"]
        d["macos"]["sha256"] = self.sb.manifest["zip"]["sha256"]
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("指向同一个资产文件", out["error"])
        self._no_candidate()

    def test_corrupt_zip_rejected(self):
        p = os.path.join(self.sb.assets, self.sb.mac_name)
        with open(p, "wb") as f:
            f.write(b"not a zip at all")
        d = self.sb.manifest_with()
        d["macos"]["size"] = os.path.getsize(p)
        d["macos"]["sha256"] = hashlib.sha256(b"not a zip at all").hexdigest()
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("macos 资产 ZIP 校验失败", out["error"])
        self._no_candidate()

    def test_macos_inner_version_mismatch_rejected(self):
        p = os.path.join(self.sb.assets, self.sb.mac_name)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-macOS-源码/app/qingying_web.py", 'VERSION = "1.29"\n')
        d = self.sb.manifest_with()
        d["macos"]["size"] = os.path.getsize(p)
        d["macos"]["sha256"] = hashlib.sha256(self.sb._rd(p)).hexdigest()
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("包内 VERSION=1.29", out["error"])
        self._no_candidate()

    def test_windows_inner_version_mismatch_rejected(self):
        p = os.path.join(self.sb.assets, self.sb.win_name)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-Windows-免安装/qingying_web.py", 'VERSION = "1.29"\nVERSION_DATE = "2027-01-05"\n')
            z.writestr("清影-Windows-免安装/static/index.html", "<html></html>\n")
        d = self.sb.manifest_with()
        d["zip"]["size"] = os.path.getsize(p)
        d["zip"]["sha256"] = hashlib.sha256(self.sb._rd(p)).hexdigest()
        self._put(d)
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("zip 资产包内 VERSION=1.29", out["error"])
        self._no_candidate()

    def test_relative_assets_dir_resolved_from_repo(self):
        rel = os.path.join("release", "assets")
        dst = os.path.join(self.sb.repo, rel)
        os.makedirs(dst, exist_ok=True)
        for n in (self.sb.win_name, self.sb.mac_name):
            shutil.copyfile(os.path.join(self.sb.assets, n), os.path.join(dst, n))
        out = self.assertPlanOk(self.sb.plan("--assets-dir", rel))
        self.assertEqual(out["assets_dir"], dst)


# ===========================================================================
class FilterTests(Base):
    def test_internal_docs_and_forbidden_paths_excluded(self):
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertEqual(files, EXPECT_INCLUDED)
        for bad in ("docs/DEVELOPMENT_STATUS.md", "docs/DEVELOPMENT_HANDOFF.md", "docs/DEVELOPMENT_SETUP.md",
                    "docs/FEATURE_PROTECTION.md", "docs/SPRINT_HISTORY.md", "docs/本地项目地图.md",
                    "docs/screenshots-v1/home.png", "scripts/publish_public.py", "scripts/build_patch.py",
                    "video/demo/a.mp4", "release/win.zip", "patch-old.patch") + EXPECT_EXCLUDED_NEW:
            self.assertNotIn(bad, files)
            self.assertIn(bad, out["excluded"])
        # 未映射文件不公开，但必须出现在报告里
        for odd in ("NOTES.txt", "notes/scratch.md", "docs/screenshots/notes.txt"):
            self.assertNotIn(odd, files)
            self.assertIn(odd, out["unmapped"])
        # 必含文件
        for need in ("README.md", "LICENSE", "version.json", "app/qingying_web.py", "app/static/index.html"):
            self.assertIn(need, files)
        self.assertTrue(out["must_have_ok"])

    def test_snapshot_comes_from_source_commit_not_worktree(self):
        # 未提交修改 / 新文件 / 删除文件都不应进入快照
        self.sb.write("app/qingying_web.py", 'VERSION = "9.99"\nDIRTY = True\n')
        self.sb.write("app/brand_new_uncommitted.py", "# not committed\n")
        os.remove(os.path.join(self.sb.repo, "README.md"))
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertIn("README.md", files)
        self.assertNotIn("app/brand_new_uncommitted.py", files)
        blob = self.sb.git(["show", out["candidate_sha"] + ":app/qingying_web.py"]).stdout
        self.assertIn('VERSION = "1.30"', blob)
        self.assertNotIn("DIRTY", blob)

    def test_forbidden_suffix_under_app_is_excluded(self):
        # INT-02B-10：app/ 下 .zip 属于明确禁止，直接排除（而不是让候选停在未确认）
        self.sb.write("app/evil.zip", "PK")
        self.sb.git(["add", "-f", "app/evil.zip"])
        self.sb.commit("add zip inside app")
        self.sb.source = self.sb.rev("HEAD")
        out = self.assertPlanOk(self.sb.plan())
        self.assertNotIn("app/evil.zip", self.sb.ls_tree(out["candidate_sha"]))
        self.assertIn("app/evil.zip", out["dropped_forbidden"])

    def test_missing_must_have_file_blocks_plan(self):
        self.sb.git(["rm", "-q", "LICENSE"])
        self.sb.commit("drop license")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1)
        self.assertIn("LICENSE", out["error"])


# ===========================================================================
class SyncTests(Base):
    def test_push_both_when_both_at_parent(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.remote_sha("gitee"), cand)
        self.assertEqual(self.sb.parents_of(cand), [self.sb.parent])
        # 只推了这一个提交：候选的父就是 parent，没有新提交
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)

    def test_push_requires_approved_flag(self):
        self.assertPlanOk(self.sb.plan())
        rc, out, _ = self.sb.push("--all")
        self.assertEqual(rc, 1)
        self.assertIn("--approved", out["error"])
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)
        self.assertEqual(self.sb.remote_sha("gitee"), self.sb.parent)

    def test_partial_success_github_only_then_retry_gitee_same_sha(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        self.sb.reject_pushes("gitee")
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.remote_sha("gitee"), self.sb.parent)
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)  # 候选未被复位/重建
        self.assertIn("--gitee", out["message"])
        # 修好 Gitee 后只补推，仍然同一个 SHA
        self.sb.clear_hooks("gitee")
        rc, out, _ = self.sb.push("--gitee", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_sha("gitee"), cand)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)

    def test_partial_success_gitee_only_then_retry_github_same_sha(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        self.sb.reject_pushes("origin")
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)
        self.assertEqual(self.sb.remote_sha("gitee"), cand)
        self.sb.clear_hooks("origin")
        rc, out, _ = self.sb.push("--github", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)

    def test_missing_remote_blocks_everything(self):
        self.assertPlanOk(self.sb.plan())
        self.sb.git(["remote", "remove", "gitee"])
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)  # GitHub 也未被推
        self.assertIn("预检未通过", out["message"])

    def test_other_remote_state_stops_without_pushing(self):
        self.assertPlanOk(self.sb.plan())
        other = self.sb.make_other_clone("origin")
        self.sb.git(["push", "-q", "origin", "main:refs/heads/main"], cwd=other)
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, out)
        self.assertNotEqual(self.sb.remote_sha("origin"), self.sb.parent)
        self.assertEqual(self.sb.remote_sha("gitee"), self.sb.parent)  # 另一端也没推

    def test_unknown_remote_state_stops(self):
        self.assertPlanOk(self.sb.plan())
        self.sb.git(["remote", "set-url", "gitee", os.path.join(self.sb.root, "nope.git")])
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)

    def test_repeat_push_when_already_synced_creates_no_new_commit(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        self.assertEqual(self.sb.push("--all", "--approved")[0], 0)
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["pushed"], [])
        self.assertEqual(self.sb.rev("refs/qy/publish/1.30"), cand)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.remote_sha("gitee"), cand)
        refs = self.sb.git(["for-each-ref", "--format=%(refname)", "refs/qy"]).stdout.split()
        self.assertEqual(refs, ["refs/qy/publish/1.30"])

    def test_push_receipt_lost_but_remote_updated_counts_as_success(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        wrap = os.path.join(self.sb.root, "recv_wrap.sh")
        with open(wrap, "w") as f:
            f.write('#!/bin/sh\n/usr/bin/git-receive-pack "$1"\nexit 1\n')
        os.chmod(wrap, 0o755)
        self.sb.git(["config", "remote.origin.receivepack", wrap])
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_sha("origin"), cand)
        self.assertEqual(self.sb.remote_sha("gitee"), cand)
        note = [p for p in out["pushed"] if p["target"] == "github"][0]
        self.assertNotEqual(note["push_rc"], 0)
        self.assertEqual(note["status"], "candidate")
        self.assertIn("已核实", note["note"])

    def test_remote_moves_after_precheck_push_rejected_and_stops(self):
        self.assertPlanOk(self.sb.plan())
        other = self.sb.make_other_clone("origin")
        # 本地 pre-push 钩子：在我们推送前先把 origin main 推进到别人的提交
        with open(os.path.join(self.sb.repo, ".git", "hooks", "pre-push"), "w") as f:
            f.write("#!/bin/sh\ngit -C '%s' push -q '%s' main:refs/heads/main\nexit 0\n"
                    % (other, self.sb.bare["origin"]))
        os.chmod(os.path.join(self.sb.repo, ".git", "hooks", "pre-push"), 0o755)
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, out)
        self.assertNotEqual(self.sb.remote_sha("origin"), self.sb.parent)
        self.assertEqual(self.sb.remote_sha("gitee"), self.sb.parent)

    def test_state_ref_mismatch_stops(self):
        self.assertPlanOk(self.sb.plan())
        self.sb.git(["update-ref", "refs/qy/publish/1.30", self.sb.parent])
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.sb.remote_sha("origin"), self.sb.parent)

    def test_check_reports_statuses(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        rc, out, _ = self.sb.check()
        self.assertEqual(rc, 0)
        self.assertEqual(out["github"]["status"], "parent")
        self.assertEqual(out["gitee"]["status"], "parent")
        self.sb.push("--github", "--approved")
        rc, out, _ = self.sb.check()
        self.assertEqual(rc, 0)
        self.assertEqual(out["github"]["status"], "candidate")
        self.assertEqual(out["gitee"]["status"], "parent")
        self.assertEqual(out["github"]["sha"], cand)


# ===========================================================================
class TagTests(Base):
    def _sync(self):
        cand = self.assertPlanOk(self.sb.plan())["candidate_sha"]
        rc, out, _ = self.sb.push("--all", "--approved")
        self.assertEqual(rc, 0, out)
        return cand

    def test_tag_requires_both_mains_at_candidate(self):
        self.assertPlanOk(self.sb.plan())
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.sb.git(["tag", "-l"], check=False).stdout.strip(), "")

    def test_tag_created_and_pushed_to_both(self):
        cand = self._sync()
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.rev("refs/tags/v1.30^{commit}"), cand)
        for r in ("origin", "gitee"):
            tags = self.sb.remote_tags(r)
            self.assertIn("refs/tags/v1.30^{}", tags)
            self.assertEqual(tags["refs/tags/v1.30^{}"], cand)

    def test_tag_refuses_local_tag_on_other_commit(self):
        self._sync()
        self.sb.git(["tag", "-a", "v1.30", self.sb.parent, "-m", "wrong"])
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 3, out)
        self.assertIn("拒绝覆盖", out["error"])

    def test_tag_refuses_remote_tag_on_other_commit(self):
        cand = self._sync()
        self.sb.git(["tag", "-a", "v1.30", self.sb.parent, "-m", "wrong"])
        self.sb.git(["push", "-q", "origin", "refs/tags/v1.30"])
        self.sb.git(["tag", "-d", "v1.30"])
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 3, out)
        self.assertIn("拒绝覆盖", out["error"])
        self.assertNotEqual(self.sb.remote_sha("origin", "refs/tags/v1.30^{}"), cand)

    def test_tag_only_pushes_requested_tag(self):
        self._sync()
        self.sb.git(["tag", "-a", "v1.27", self.sb.parent, "-m", "old"])
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 0, out)
        for r in ("origin", "gitee"):
            names = list(self.sb.remote_tags(r).keys())
            self.assertTrue(all(n in ("refs/tags/v1.30", "refs/tags/v1.30^{}") for n in names), names)

    def test_tag_partial_then_retry_same_tag(self):
        cand = self._sync()
        self.sb.reject_pushes("gitee")
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 2, out)
        tags_o = self.sb.remote_tags("origin")
        self.assertEqual(tags_o.get("refs/tags/v1.30^{}"), cand)
        self.assertEqual(self.sb.remote_tags("gitee"), {})
        self.assertEqual(self.sb.rev("refs/tags/v1.30^{commit}"), cand)
        self.sb.clear_hooks("gitee")
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.sb.remote_tags("gitee").get("refs/tags/v1.30^{}"), cand)


    def test_tag_with_missing_remote_refuses_without_side_effects(self):
        self._sync()
        self.sb.git(["remote", "remove", "gitee"])
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 3, out)
        self.assertEqual(self.sb.remote_tags("origin"), {})
        self.assertEqual(self.sb.git(["tag", "-l"], check=False).stdout.strip(), "")

    def test_tag_existing_local_and_remote_reused(self):
        cand = self._sync()
        self.assertEqual(self.sb.tag()[0], 0)
        rc, out, _ = self.sb.tag()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["pushed"], [])
        self.assertEqual(self.sb.rev("refs/tags/v1.30^{commit}"), cand)



# ===========================================================================
def _has_ref(sb, ref="refs/qy/publish/1.30"):
    return sb.git(["rev-parse", "--verify", "-q", ref], check=False).returncode == 0


class SymlinkTests(Base):
    """INT-02B-10：源 Git tree 中任何符号链接（mode 120000）都拒绝生成候选。"""

    def test_normal_tree_without_symlink_passes(self):
        out = self.assertPlanOk(self.sb.plan())
        self.assertEqual(len(self.sb.ls_tree(out["candidate_sha"])), len(EXPECT_INCLUDED))

    def test_symlink_to_file_inside_repo_rejected(self):
        os.symlink("qingying_web.py", os.path.join(self.sb.repo, "app", "alias.py"))
        self.sb.commit("add symlink inside")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("符号链接", out["error"])
        self.assertIn("app/alias.py", out["error"])
        self.assertFalse(_has_ref(self.sb))
        self.assertFalse(os.path.exists(os.path.join(self.sb.repo, "release", "publish-state", "1.30.json")))

    def test_symlink_to_file_outside_repo_rejected(self):
        outside = os.path.join(self.sb.root, "outside_secret.txt")
        with open(outside, "w") as f:
            f.write("secret\n")
        os.symlink(outside, os.path.join(self.sb.repo, "app", "leak.py"))
        self.sb.commit("add symlink outside")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("符号链接", out["error"])
        self.assertIn("app/leak.py", out["error"])
        self.assertFalse(_has_ref(self.sb))

    def test_multiple_symlinks_all_listed(self):
        os.symlink("qingying_web.py", os.path.join(self.sb.repo, "app", "l1.py"))
        os.symlink("../README.md", os.path.join(self.sb.repo, "app", "static", "l2.md"))
        os.symlink("/etc/hosts", os.path.join(self.sb.repo, "launcher", "l3.txt"))
        self.sb.commit("three symlinks")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        for p in ("app/l1.py", "app/static/l2.md", "launcher/l3.txt"):
            self.assertIn(p, out["error"])
        self.assertFalse(_has_ref(self.sb))

    def test_symlink_rejected_before_any_state_or_ref(self):
        os.symlink("README.md", os.path.join(self.sb.repo, "app", "r.md"))
        self.sb.commit("symlink")
        self.sb.source = self.sb.rev("HEAD")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertEqual(self.sb.git(["for-each-ref", "refs/qy"], check=False).stdout.strip(), "")
        self.assertFalse(os.path.exists(os.path.join(self.sb.repo, "release", "publish-state")))


class UnknownFileTests(Base):
    """INT-02B-10：app/、launcher/ 宽前缀内的“异常文件”与“未知新增”处理。"""

    def _add(self, rel, content="x\n"):
        self.sb.write(rel, content)
        self.sb.commit("add " + rel)
        self.sb.source = self.sb.rev("HEAD")

    def _excluded_ok(self, rel):
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertNotIn(rel, files)
        self.assertIn(rel, out["excluded"])
        return out

    def test_markdown_under_app_excluded(self):
        self._add("app/NOTES.md", "# internal notes\n")
        out = self._excluded_ok("app/NOTES.md")
        self.assertIn("app/NOTES.md", out["dropped_forbidden"])

    def test_log_tmp_bak_excluded(self):
        for rel in ("app/static/debug.log", "app/x.tmp", "app/old.bak"):
            self.sb.write(rel, "x\n")
        self.sb.commit("add junk")
        self.sb.source = self.sb.rev("HEAD")
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        for rel in ("app/static/debug.log", "app/x.tmp", "app/old.bak"):
            self.assertNotIn(rel, files)
            self.assertIn(rel, out["dropped_forbidden"])

    def test_tests_dir_pycache_and_test_prefix_excluded(self):
        for rel in ("app/tests/test_a.py", "app/__pycache__/x.pyc", "app/static/test_m.py"):
            self.sb.write(rel, "x\n")
        self.sb.commit("add test-ish")
        self.sb.source = self.sb.rev("HEAD")
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        for rel in ("app/tests/test_a.py", "app/__pycache__/x.pyc", "app/static/test_m.py"):
            self.assertNotIn(rel, files)
            self.assertIn(rel, out["dropped_forbidden"])

    def test_env_files_excluded_except_example(self):
        self.sb.write("app/.env", "SECRET=1\n")
        self.sb.commit("add env")
        self.sb.source = self.sb.rev("HEAD")
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertNotIn("app/.env", files)
        self.assertIn("app/vendor-media-parser/.env.example", files)

    def test_new_top_level_python_requires_confirmation(self):
        self._add("app/newmodule.py", "# brand new module\n")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("未确认", out["error"])
        self.assertIn("app/newmodule.py", out["error"])
        self.assertIn("CONFIRMED_EXTRA", out["error"])
        self.assertFalse(_has_ref(self.sb))

    def test_new_launcher_top_file_requires_confirmation(self):
        self._add("launcher/notes.txt", "note\n")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("launcher/notes.txt", out["error"])

    def test_unknown_extension_requires_confirmation(self):
        self._add("app/static/data.xyz", "x\n")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("app/static/data.xyz", out["error"])

    def test_new_static_js_is_recognized(self):
        self._add("app/static/new-panel.js", "console.log(1)\n")
        out = self.assertPlanOk(self.sb.plan())
        self.assertIn("app/static/new-panel.js", self.sb.ls_tree(out["candidate_sha"]))

    def test_vendor_tests_and_docs_excluded_but_license_and_src_kept(self):
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertIn("app/vendor-media-parser/LICENSE", files)
        self.assertIn("app/vendor-media-parser/src/parser.py", files)
        self.assertIn("app/vendor-media-parser/README.md", files)
        self.assertIn("app/vendor-media-parser/.env.example", files)
        self.assertNotIn("app/vendor-media-parser/tests/test_parser.py", files)
        self.assertNotIn("app/vendor-media-parser/docs/api.md", files)


class MustHaveTests(Base):
    def _rm(self, rel):
        os.remove(os.path.join(self.sb.repo, rel))
        self.sb.commit("remove " + rel)
        self.sb.source = self.sb.rev("HEAD")

    def test_must_have_constant_covers_core_and_platform_artifacts(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("pp_const", os.path.join(os.path.dirname(HERE), "publish_public.py"))
        pp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pp)
        mh = set(pp.MUST_HAVE)
        self.assertEqual(mh, {"README.md", "LICENSE", "version.json", "app/qingying_web.py",
                              "app/qingying_run.py", "app/static/index.html",
                              "launcher/QYingLocal.cs", "launcher/macos/QYingLocal.swift"})
        # 预编译产物不列入必含（不同平台各自构建，不能互相强求）
        self.assertNotIn("app/QYingLocal.exe", mh)
        self.assertFalse(any(p.startswith("app/QYingLocal.app") for p in mh))

    def test_missing_qingying_run_rejected(self):
        self._rm("app/qingying_run.py")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("app/qingying_run.py", out["error"])
        self.assertIn("缺少必含文件", out["error"])

    def test_missing_launcher_cs_rejected(self):
        self._rm("launcher/QYingLocal.cs")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("launcher/QYingLocal.cs", out["error"])

    def test_missing_launcher_swift_rejected(self):
        self._rm("launcher/macos/QYingLocal.swift")
        rc, out, _ = self.sb.plan()
        self.assertEqual(rc, 1, out)
        self.assertIn("launcher/macos/QYingLocal.swift", out["error"])

    def test_prebuilt_binaries_are_optional_per_platform(self):
        # 夹具里本来就没有 QYingLocal.exe / QYingLocal.app —— 没有 Windows 预编译产物也能通过
        out = self.assertPlanOk(self.sb.plan())
        files = self.sb.ls_tree(out["candidate_sha"])
        self.assertNotIn("app/QYingLocal.exe", files)


# ===========================================================================
class GoldenTests(unittest.TestCase):
    """INT-02B-10：对真实仓库 HEAD 按当前白名单做 Golden 路径集合校验（只读，不写仓库）。

    维护方式：公开集合有意变化时，运行
        python3 scripts/tests/update_golden_public.py   （或手工修改 golden_public_files.txt）
    并让差异出现在评审里；测试通过“具体路径集合”比对，失败时打印 +/- 差异行。"""

    GOLDEN = os.path.join(HERE, "golden_public_files.txt")

    @staticmethod
    def _load_pp():
        import importlib.util
        spec = importlib.util.spec_from_file_location("pp_golden", os.path.join(os.path.dirname(HERE), "publish_public.py"))
        pp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pp)
        return pp

    @staticmethod
    def _head_public_set(pp):
        out = subprocess.run(["git", "-C", ROOT, "ls-tree", "-r", "-z", "--name-only", "HEAD"],
                             capture_output=True, text=True)
        assert out.returncode == 0, out.stderr
        paths = [p for p in out.stdout.split("\0") if p]
        inc = sorted(p for p in paths
                     if pp.is_whitelisted(p) and not pp.is_forbidden_path(p) and pp.is_confirmed_tree_path(p))
        return inc

    def test_golden_file_exists_and_matches_real_head(self):
        with open(self.GOLDEN, encoding="utf-8") as f:
            golden = sorted(x.strip() for x in f if x.strip())
        got = self._head_public_set(self._load_pp())
        missing = [p for p in golden if p not in set(got)]
        extra = [p for p in got if p not in set(golden)]
        if missing or extra:
            self.fail("公开文件集合与 golden 不一致：\n  - 从公开集合消失（%d）：%s\n  + 新增进入公开（%d）：%s"
                      % (len(missing), missing[:20], len(extra), extra[:20]))
        self.assertEqual(len(got), 190)

    def test_golden_set_excludes_and_keeps(self):
        with open(self.GOLDEN, encoding="utf-8") as f:
            golden = set(x.strip() for x in f if x.strip())
        for bad in ("清影-开发文档.md", "proto/batch-download-v2.html",
                    "app/vendor-media-parser/tests/test_api_contract.py",
                    "app/vendor-media-parser/docs/index.md",
                    "docs/DEVELOPMENT_STATUS.md", "docs/SPRINT_HISTORY.md",
                    "scripts/publish_public.py"):
            self.assertNotIn(bad, golden)
        for need in ("README.md", "LICENSE", "version.json", "app/qingying_web.py", "app/qingying_run.py",
                     "app/static/index.html", "app/static/batch.html", "app/static/records.html",
                     "app/vendor-media-parser/LICENSE", "app/vendor-media-parser/app.py",
                     "launcher/QYingLocal.cs", "launcher/macos/QYingLocal.swift",
                     "app/extension/manifest.json", "app/使用说明.txt", "docs/screenshots/home.png"):
            self.assertIn(need, golden)

    def test_real_repo_head_has_no_symlink(self):
        pp = self._load_pp()
        self.assertEqual(pp.list_symlinks(ROOT, "HEAD"), [])



if __name__ == "__main__":
    unittest.main(verbosity=2)
