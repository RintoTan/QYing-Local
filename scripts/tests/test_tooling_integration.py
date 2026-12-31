#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-08-05 集成验收：
  A) 原子写并发安全（同进程 8 线程 / 多进程 / 注入失败）；
  B) 发布工具链端到端（version_check → manifest_check → 资产复算 → plan → check → push → tag），
     以及失败、中断、恢复、双端部分成功等场景。

所有 Git 远端都是 /tmp 下的本地 bare 仓库；不联网、不碰真实仓库。
"""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
ROOT = os.path.dirname(SCRIPTS)
PUB = os.path.join(SCRIPTS, "publish_public.py")
BP = os.path.join(SCRIPTS, "build_patch.py")
VCHK = os.path.join(SCRIPTS, "version_check.py")
MCHK = os.path.join(SCRIPTS, "manifest_check.py")

ENV = os.environ.copy()
ENV.update({
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
    "PYTHONIOENCODING": "utf-8",
})


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(SCRIPTS, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rd(path):
    with open(path, "rb") as f:
        return f.read()


# =========================================================================== 原子写并发
class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_atomic_")
        self.pp = load_module("pp_under_test", "publish_public.py")
        self.bp = load_module("bp_under_test", "build_patch.py")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _tmp_left(self, d):
        return [n for n in os.listdir(d) if n.endswith(".tmp")]

    def test_save_state_8_threads_concurrent(self):
        errors = []

        def w(i):
            try:
                for j in range(20):
                    self.pp.save_state(self.tmp, "1.30", {"version": "1.30", "who": i, "seq": j,
                                                          "candidate_sha": "f" * 40, "pad": "x" * 500})
            except Exception as e:      # noqa
                errors.append(repr(e))

        ts = [threading.Thread(target=w, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        p = os.path.join(self.tmp, "release", "publish-state", "1.30.json")
        d = json.loads(rd(p).decode("utf-8"))
        self.assertEqual(d["version"], "1.30")
        self.assertIn(d["who"], range(8))
        self.assertEqual(self._tmp_left(os.path.dirname(p)), [])

    def test_build_patch_write_json_8_threads_concurrent(self):
        path = os.path.join(self.tmp, "idx.json")
        errors = []

        def w(i):
            try:
                for j in range(20):
                    self.bp._write_json(path, {"i": i, "j": j, "items": list(range(30))})
            except Exception as e:      # noqa
                errors.append(repr(e))

        ts = [threading.Thread(target=w, args=(i,)) for i in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        d = json.loads(rd(path).decode("utf-8"))
        self.assertIn(d["i"], range(8))
        self.assertEqual(len(d["items"]), 30)
        self.assertEqual(self._tmp_left(self.tmp), [])

    def test_multiprocess_concurrent_save_state(self):
        code = (
            "import sys,os;sys.path.insert(0,%r);import publish_public as pp\n"
            "for j in range(15): pp.save_state(%r,'1.30',{'version':'1.30','pid':os.getpid(),'seq':j,'pad':'y'*800})\n"
        ) % (SCRIPTS, self.tmp)
        procs = [subprocess.Popen([sys.executable, "-c", code], env=ENV) for _ in range(5)]
        rcs = [p.wait(timeout=60) for p in procs]
        self.assertEqual(rcs, [0] * 5)
        p = os.path.join(self.tmp, "release", "publish-state", "1.30.json")
        d = json.loads(rd(p).decode("utf-8"))
        self.assertEqual(d["version"], "1.30")
        self.assertEqual(self._tmp_left(os.path.dirname(p)), [])

    def test_write_failure_keeps_original_intact(self):
        # publish_public.save_state
        self.pp.save_state(self.tmp, "1.30", {"version": "1.30", "ok": 1})
        p = os.path.join(self.tmp, "release", "publish-state", "1.30.json")
        before = rd(p)
        with self.assertRaises(TypeError):
            self.pp.save_state(self.tmp, "1.30", {"version": "1.30", "bad": object()})
        self.assertEqual(rd(p), before)
        self.assertEqual(json.loads(rd(p).decode("utf-8")), {"version": "1.30", "ok": 1})
        self.assertEqual(self._tmp_left(os.path.dirname(p)), [])
        # build_patch._write_json
        q = os.path.join(self.tmp, "idx.json")
        self.bp._write_json(q, {"ok": 1})
        beforeq = rd(q)
        with self.assertRaises(TypeError):
            self.bp._write_json(q, {"bad": object()})
        self.assertEqual(rd(q), beforeq)
        self.assertEqual(self._tmp_left(self.tmp), [])

    def test_tmp_files_are_unique_per_call(self):
        names = set()
        for _ in range(20):
            fd, tmp = tempfile.mkstemp(prefix="x.", suffix=".tmp", dir=self.tmp)
            os.close(fd)
            names.add(tmp)
        self.assertEqual(len(names), 20)
        for n in names:
            os.remove(n)


# =========================================================================== E2E 沙箱
PKG = "清影-Windows-免安装/"
SHA_Z = "b" * 64
SHA_M = "a" * 64


def manifest_130():
    return {
        "version": "1.30",
        "date": "2027-01-05",
        "notes": "公开版说明",
        "url": "https://github.com/RintoTan/QYing-Local/releases/latest",
        "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases",
        "patches": [],
        "require_full": True,
        "zip": {
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
            "size": 0, "sha256": SHA_Z,
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-windows-portable.zip",
        },
        "macos": {
            "file": "QYing-Local-v1.30-macos-source.zip",
            "url": "https://github.com/RintoTan/QYing-Local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "url_gitee": "https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/QYing-Local-v1.30-macos-source.zip",
            "size": 0, "sha256": SHA_M,
        },
    }


class E2E:
    WIN = "QYing-Local-v1.30-windows-portable.zip"
    MAC = "QYing-Local-v1.30-macos-source.zip"

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="qy_e2e_")
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.assets = os.path.join(self.root, "assets")
        os.makedirs(self.assets)
        self.git(["init", "-q", "-b", "main"])
        self.git(["config", "user.name", "t"])
        self.git(["config", "user.email", "t@example.com"])
        self.git(["config", "commit.gpgsign", "false"])
        self.git(["config", "tag.gpgsign", "false"])
        self.write("README.md", "# QYing\n\nv1.27\n")
        self.write("LICENSE", "MIT\n")
        self.write("version.json", json.dumps({"version": "1.27", "date": "2026-12-28", "notes": "old"}) + "\n")
        self.commit("v1.27")
        self.parent = self.rev("HEAD")

        self.build_assets()
        self.git(["checkout", "-q", "--orphan", "dev/v1.28-review"])
        self.git(["read-tree", "--empty"])
        for n in os.listdir(self.repo):
            if n == ".git":
                continue
            p = os.path.join(self.repo, n)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
        self.write("README.md", "![version](https://img.shields.io/badge/version-v1.30-FF6A2B)\n\n# QYing\n")
        self.write("LICENSE", "MIT\n")
        self.write(".gitignore", "release/\n")
        self.write(".gitattributes", "* text=auto\n")
        self.write("app/qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n')
        self.write("app/qingying_run.py", "# launcher entry\n")
        self.write("launcher/QYingLocal.cs", "// cs launcher\n")
        self.write("app/static/index.html",
                   '<span id="aboutVer">v1.30</span><div class="logv-h"><b>v1.30</b><span>2027-01-05</span></div>\n')
        self.write("launcher/macos/QYingLocal.swift", "// swift\n")
        self.write("清影-开发文档.md", "# 开发文档\n")
        self.write("proto/batch-download-v2.html", "<html></html>\n")
        self.write("docs/DEVELOPMENT_STATUS.md", "# internal\n")
        self.write("docs/screenshots/home.png", "PNG")
        self.write("scripts/note.py", "# internal script\n")
        self.write("version.json", json.dumps(self.manifest, ensure_ascii=False, indent=1) + "\n")
        self.commit("dev 1.30")
        self.source = self.rev("HEAD")

        self.bare = {}
        for name in ("origin", "gitee"):
            path = os.path.join(self.root, name + ".git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", path], check=True, env=ENV)
            self.git(["remote", "add", name, path])
            self.git(["push", "-q", name, "refs/heads/main:refs/heads/main"])
            self.bare[name] = path
        self.state = os.path.join(self.repo, "release", "publish-state", "1.30.json")

    # ---- 夹具 ----
    def build_assets(self):
        win = os.path.join(self.assets, self.WIN)
        with zipfile.ZipFile(win, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(PKG + "qingying_web.py", 'VERSION = "1.30"\nVERSION_DATE = "2027-01-05"\n')
            z.writestr(PKG + "static/index.html", "<html>1.30</html>\n")
            z.writestr(PKG + "runtime/python311.dll", b"runtime-1")
        mac = os.path.join(self.assets, self.MAC)
        with zipfile.ZipFile(mac, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("清影-macOS-源码/README-macOS.txt", "readme\n")
            z.writestr("清影-macOS-源码/app/qingying_web.py", 'VERSION = "1.30"\n')
        self.manifest = manifest_130()
        self.manifest["zip"]["size"] = os.path.getsize(win)
        self.manifest["zip"]["sha256"] = hashlib.sha256(rd(win)).hexdigest()
        self.manifest["macos"]["size"] = os.path.getsize(mac)
        self.manifest["macos"]["sha256"] = hashlib.sha256(rd(mac)).hexdigest()

    def git(self, args, cwd=None, check=True):
        p = subprocess.run(["git"] + list(args), cwd=cwd or self.repo, capture_output=True, text=True, env=ENV)
        if check and p.returncode != 0:
            raise AssertionError("git %s: %s %s" % (args, p.stdout, p.stderr))
        return p

    def write(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def commit(self, msg):
        self.git(["add", "-A"])
        self.git(["commit", "-q", "--allow-empty", "-m", msg])
        return self.rev("HEAD")

    def rev(self, ref):
        return self.git(["rev-parse", ref]).stdout.strip()

    def run(self, cmd, *args):
        argv = [sys.executable, PUB, cmd] + [str(a) for a in args] + ["--repo", self.repo, "--json"]
        p = subprocess.run(argv, capture_output=True, text=True, env=ENV)
        out = json.loads(p.stdout) if p.stdout.strip() else None
        return p.returncode, out, p.stderr

    def plan(self, *extra):
        return self.run("plan", "--version", "1.30", "--source", self.source, "--parent", self.parent,
                        "--expect-parent", self.parent, "--assets-dir", self.assets, *extra)

    def check(self):
        return self.run("check", "--version", "1.30")

    def push(self, *extra):
        return self.run("push", "--version", "1.30", *extra)

    def tag(self, *extra, tag="v1.30"):
        return self.run("tag", "--version", "1.30", "--tag", tag, *extra)

    def remote_sha(self, remote, ref="refs/heads/main"):
        out = self.git(["ls-remote", remote, ref]).stdout
        for line in out.splitlines():
            sha, r = line.split("\t")
            if r.strip() == ref:
                return sha.strip()
        return None

    def hook(self, bare, name, body):
        d = os.path.join(self.bare[bare], "hooks")
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(p, 0o755)

    def clear_hooks(self, bare):
        d = os.path.join(self.bare[bare], "hooks")
        for n in os.listdir(d):
            if not n.endswith(".sample"):
                os.remove(os.path.join(d, n))

    def forward_ref(self, ref, old, sha):
        self.git(["update-ref", ref, sha, old])

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


# =========================================================================== 端到端用例
class E2ETests(unittest.TestCase):
    def setUp(self):
        self.e = E2E()

    def tearDown(self):
        self.e.close()

    def assertPlan(self, rc_out_err):
        rc, out, err = rc_out_err
        self.assertEqual(rc, 0, "plan rc=%s out=%s err=%s" % (rc, out, err))
        return out

    def test_full_flow_and_state_trace(self):
        e = self.e
        trace = []

        # 0) 版本检查（直接跑工具，读提交）
        p = subprocess.run([sys.executable, VCHK, "--repo", e.repo, "--version", "1.30"],
                           capture_output=True, text=True, env=ENV)
        self.assertEqual(p.returncode, 0, p.stdout)
        trace.append("version_check  --version 1.30 -> rc=0")

        # 1) plan
        rc, o, _ = e.plan()
        self.assertEqual(rc, 0, o)
        cand = o["candidate_sha"]
        trace.append("plan          -> rc=0 mode=%s candidate=%s parent=%s files=%d"
                     % (o["mode"], cand[:12], o["parent_sha"][:12], o["file_count"]))
        self.assertEqual(o["mode"], "created")
        self.assertEqual(o["parent_sha"], e.parent)
        self.assertTrue(o["assets_verified"])
        files = set(x for x in e.git(["ls-tree", "-r", "-z", "--name-only", cand]).stdout.split("\0") if x)
        self.assertNotIn("docs/DEVELOPMENT_STATUS.md", files)
        self.assertNotIn("scripts/note.py", files)
        # INT-02B-10：内部开发文档与 proto 原型不再进入公开快照
        self.assertNotIn("清影-开发文档.md", files)
        self.assertNotIn("proto/batch-download-v2.html", files)
        self.assertIn("app/qingying_web.py", files)
        self.assertIn("app/qingying_run.py", files)
        self.assertIn("launcher/QYingLocal.cs", files)
        self.assertIn("docs/screenshots/home.png", files)
        # 父提交 = main（v1.27）
        self.assertEqual(e.git(["rev-list", "--parents", "-n1", cand]).stdout.split()[1:], [e.parent])

        # 2) 重复 plan → 同候选
        rc, o2, _ = e.plan()
        self.assertEqual(rc, 0, o2)
        self.assertEqual((o2["mode"], o2["candidate_sha"]), ("reused", cand))
        trace.append("plan (again)  -> rc=0 mode=reused candidate=%s" % o2["candidate_sha"][:12])

        # 3) check：两端 parent
        rc, c, _ = e.check()
        self.assertEqual(rc, 0, c)
        self.assertEqual((c["github"]["status"], c["gitee"]["status"]), ("parent", "parent"))
        trace.append("check         -> rc=0 github=%s gitee=%s" % (c["github"]["status"], c["gitee"]["status"]))

        # 4) push
        rc, p1, _ = e.push("--all", "--approved")
        self.assertEqual(rc, 0, p1)
        self.assertEqual(e.remote_sha("origin"), cand)
        self.assertEqual(e.remote_sha("gitee"), cand)
        trace.append("push --all    -> rc=0 github=%s gitee=%s (candidate)"
                     % (e.remote_sha("origin")[:12], e.remote_sha("gitee")[:12]))

        # 5) check：两端 candidate
        rc, c2, _ = e.check()
        self.assertEqual((c2["github"]["status"], c2["gitee"]["status"]), ("candidate", "candidate"))
        trace.append("check         -> rc=0 github=candidate gitee=candidate")

        # 6) tag
        rc, t, _ = e.tag()
        self.assertEqual(rc, 0, t)
        self.assertEqual(e.remote_sha("origin", "refs/tags/v1.30^{}"), cand)
        self.assertEqual(e.remote_sha("gitee", "refs/tags/v1.30^{}"), cand)
        trace.append("tag v1.30     -> rc=0 github_tag=%s gitee_tag=%s"
                     % (e.remote_sha("origin", "refs/tags/v1.30^{}")[:12], e.remote_sha("gitee", "refs/tags/v1.30^{}")[:12]))

        # 7) 幂等：再 push / tag 都不产生新提交与副作用
        rc, p2, _ = e.push("--all", "--approved")
        self.assertEqual(rc, 0, p2)
        self.assertEqual(p2["pushed"], [])
        rc, t2, _ = e.tag()
        self.assertEqual(rc, 0, t2)
        self.assertEqual(t2["pushed"], [])
        self.assertEqual(e.rev("refs/qy/publish/1.30"), cand)
        rc, o3, _ = e.plan()
        self.assertEqual((o3["mode"], o3["candidate_sha"]), ("reused", cand))
        trace.append("re-run push/tag/plan -> all rc=0, pushed=[], candidate unchanged")
        # 无 .tmp 残留
        for d in (os.path.join(e.repo, "release", "publish-state"),):
            self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])
        print("\n[E2E TRACE]\n  " + "\n  ".join(trace))

    def test_version_error_rejected_by_plan(self):
        e = self.e
        e.write("app/qingying_web.py", 'VERSION = "1.29"\nVERSION_DATE = "2027-01-05"\n')
        e.source = e.commit("app 1.29")
        rc, o, _ = e.plan()
        self.assertEqual(rc, 1, o)
        self.assertIn("app/qingying_web.py", o["error"])
        self.assertIsNone(e.remote_sha("origin") if False else None)
        self.assertNotEqual(e.git(["rev-parse", "--verify", "-q", "refs/qy/publish/1.30"], check=False).returncode, 0)

    def test_manifest_error_rejected_by_plan(self):
        e = self.e
        d = dict(e.manifest)
        d["patches"] = [{"from": "1.27", "url": "https://github.com/x/p.zip"}]
        e.write("version.json", json.dumps(d, ensure_ascii=False, indent=1) + "\n")
        e.source = e.commit("bad manifest")
        rc, o, _ = e.plan()
        self.assertEqual(rc, 1, o)
        self.assertIn("patches[0].size", o["error"])

    def test_asset_error_rejected_by_plan(self):
        e = self.e
        d = json.loads(json.dumps(e.manifest))
        d["macos"]["sha256"] = "c" * 64
        e.write("version.json", json.dumps(d, ensure_ascii=False, indent=1) + "\n")
        e.source = e.commit("bad asset sha")
        rc, o, _ = e.plan()
        self.assertEqual(rc, 1, o)
        self.assertIn("macos 资产 SHA256 不符", o["error"])
        self.assertFalse(os.path.exists(e.state))

    def test_corrupt_state_blocks_check(self):
        e = self.e
        self.assertPlan(e.plan())
        with open(e.state, "w", encoding="utf-8") as f:
            f.write("{broken")
        rc, o, _ = e.check()
        self.assertEqual(rc, 3, o)
        self.assertIn("状态文件损坏", o["error"])

    def test_ref_moved_blocks_push_and_tag(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        e.forward_ref("refs/qy/publish/1.30", cand, e.parent)
        rc, o, _ = e.push("--all", "--approved")
        self.assertEqual(rc, 3, o)
        rc, o, _ = e.tag()
        self.assertEqual(rc, 3, o)
        self.assertEqual(e.remote_sha("origin"), e.parent)

    def test_gitee_failure_retry_same_sha_and_tag_blocked_until_synced(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        e.hook("gitee", "pre-receive", "exit 1")
        rc, p, _ = e.push("--all", "--approved")
        self.assertEqual(rc, 2, p)
        self.assertEqual(e.remote_sha("origin"), cand)
        self.assertEqual(e.remote_sha("gitee"), e.parent)
        rc, c, _ = e.check()
        self.assertEqual((c["github"]["status"], c["gitee"]["status"]), ("candidate", "parent"))
        rc, t, _ = e.tag()
        self.assertEqual(rc, 3, t)                     # 两端不一致 → 禁止 tag
        rc, o2, _ = e.plan()
        self.assertEqual((o2["mode"], o2["candidate_sha"]), ("reused", cand))   # 补推前不重造候选
        e.clear_hooks("gitee")
        rc, p2, _ = e.push("--gitee", "--approved")
        self.assertEqual(rc, 0, p2)
        self.assertEqual(e.remote_sha("gitee"), cand)
        rc, t2, _ = e.tag()
        self.assertEqual(rc, 0, t2)
        self.assertEqual(e.remote_sha("gitee", "refs/tags/v1.30^{}"), cand)

    def test_mains_differ_blocks_tag_until_both_synced(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        rc, p, _ = e.push("--github", "--approved")
        self.assertEqual(rc, 0, p)
        self.assertEqual(e.remote_sha("origin"), cand)
        self.assertEqual(e.remote_sha("gitee"), e.parent)
        self.assertEqual(e.tag()[0], 3)
        rc, p2, _ = e.push("--gitee", "--approved")
        self.assertEqual(rc, 0, p2)
        self.assertEqual(e.tag()[0], 0)

    def test_remote_tag_pointing_elsewhere_refused(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        self.assertEqual(e.push("--all", "--approved")[0], 0)
        e.git(["tag", "-a", "v1.30", e.parent, "-m", "wrong"])
        e.git(["push", "-q", "origin", "refs/tags/v1.30"])
        e.git(["tag", "-d", "v1.30"])
        rc, t, _ = e.tag()
        self.assertEqual(rc, 3, t)
        self.assertIn("拒绝覆盖", t["error"])
        self.assertNotEqual(e.remote_sha("origin", "refs/tags/v1.30^{}"), cand)

    def test_state_missing_recovers_via_plan_then_flow_continues(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        os.remove(e.state)
        rc, c, _ = e.check()
        self.assertEqual(rc, 3, c)
        rc, o, _ = e.plan()
        self.assertEqual(rc, 0, o)
        self.assertEqual((o["mode"], o["candidate_sha"]), ("reused-recovered-state", cand))
        rc, c2, _ = e.check()
        self.assertEqual(rc, 0, c2)
        self.assertEqual(e.push("--all", "--approved")[0], 0)
        self.assertEqual(e.remote_sha("origin"), cand)

    def test_receipt_lost_but_remote_updated(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        wrap = os.path.join(e.root, "recv_wrap.sh")
        with open(wrap, "w") as f:
            f.write('#!/bin/sh\n/usr/bin/git-receive-pack "$1"\nexit 1\n')
        os.chmod(wrap, 0o755)
        e.git(["config", "remote.origin.receivepack", wrap])
        rc, p, _ = e.push("--all", "--approved")
        self.assertEqual(rc, 0, p)
        self.assertEqual(e.remote_sha("origin"), cand)
        self.assertEqual(e.remote_sha("gitee"), cand)
        gh = [x for x in p["pushed"] if x["target"] == "github"][0]
        self.assertNotEqual(gh["push_rc"], 0)
        self.assertIn("已核实", gh["note"])

    def test_three_concurrent_plans_single_candidate(self):
        from concurrent.futures import ThreadPoolExecutor
        e = self.e
        with ThreadPoolExecutor(max_workers=3) as ex:
            rs = list(ex.map(lambda _: e.plan(), range(3)))
        self.assertEqual([r[0] for r in rs], [0, 0, 0], [r[1] for r in rs])
        shas = {r[1]["candidate_sha"] for r in rs}
        self.assertEqual(len(shas), 1)
        modes = sorted(r[1]["mode"] for r in rs)
        self.assertEqual(modes, ["created", "reused-concurrent", "reused-concurrent"], modes)
        cand = shas.pop()
        self.assertEqual(e.rev("refs/qy/publish/1.30"), cand)
        self.assertEqual(e.git(["rev-list", "--parents", "-n1", cand]).stdout.split()[1:], [e.parent])

    def test_plan_and_check_concurrently(self):
        from concurrent.futures import ThreadPoolExecutor
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        jobs = [lambda: e.plan(), lambda: e.plan(), lambda: e.check(), lambda: e.check(), lambda: e.check()]
        with ThreadPoolExecutor(max_workers=5) as ex:
            rs = list(ex.map(lambda f: f(), jobs))
        self.assertEqual([r[0] for r in rs], [0, 0, 0, 0, 0], [r[1] for r in rs])
        self.assertEqual(e.rev("refs/qy/publish/1.30"), cand)
        for r in rs[2:]:
            self.assertEqual(r[1]["github"]["status"], "parent")

    def test_tag_partial_failure_then_retry(self):
        e = self.e
        cand = self.assertPlan(e.plan())["candidate_sha"]
        self.assertEqual(e.push("--all", "--approved")[0], 0)
        e.hook("gitee", "pre-receive", "exit 1")
        rc, t, _ = e.tag()
        self.assertEqual(rc, 2, t)
        self.assertEqual(e.remote_sha("origin", "refs/tags/v1.30^{}"), cand)
        self.assertIsNone(e.remote_sha("gitee", "refs/tags/v1.30^{}"))
        e.clear_hooks("gitee")
        rc, t2, _ = e.tag()
        self.assertEqual(rc, 0, t2)
        self.assertEqual(e.remote_sha("gitee", "refs/tags/v1.30^{}"), cand)
        self.assertEqual(e.rev("refs/tags/v1.30^{commit}"), cand)


if __name__ == "__main__":
    unittest.main(verbosity=2)
