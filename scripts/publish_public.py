#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QYing Local 公开快照发布：候选提交 + GitHub/Gitee 双端同步（INT-02B-08-01）。

四个子命令（都只操作本地 Git 对象；只有 push / tag 会访问远端，且必须显式批准）：

    python scripts/publish_public.py plan  --version 1.30 --source <sha|ref> --parent <sha> --expect-parent <sha>
    python scripts/publish_public.py check --version 1.30
    python scripts/publish_public.py push  --version 1.30 --all --approved
    python scripts/publish_public.py tag   --version 1.30 --tag v1.30

安全约束（源自 INT-02B-06 / INT-02B-07 门禁设计）：
  * 不再使用隐式 HEAD，也不再使用本地 public 分支；--source / --parent / --expect-parent 必须显式给出，
    且 parent 与 expect-parent 必须完全一致；绝不生成无父的根提交。
  * 公开文件按白名单过滤，过滤对象是「源提交的 Git tree」，不读工作区、不看 .gitignore。
  * 一个版本只生成一次候选提交（refs/qy/publish/<version>），状态存于 release/publish-state/<version>.json；
    之后所有命令都复用同一个候选 SHA，永不重新 commit-tree（除非 --new-candidate 且两端都未指向旧候选）。
  * 推送前必须先检查 GitHub 与 Gitee 的 refs/heads/main：只接受 parent 或 candidate，
    其余（other / UNKNOWN / 缺少 remote）一律 STOP，任何一端都不推。
  * 推送只用非强制 refspec：<candidate_sha>:refs/heads/main；禁止 --force、+、--tags。
  * 推送失败后重新 ls-remote 判定真实结果：远端已是候选 = 成功（可能只是回执丢失）；仍是父 = 可重试；
    变成 other / UNKNOWN = STOP。重试永远复用同一候选 SHA。
  * Tag 只能指向候选提交；只推显式 refs/tags/<tag>；远端已存在且指向不同提交则拒绝，绝不覆盖。

退出码：0 成功；1 参数/校验失败（未改动任何引用）；2 部分同步（候选安全保留，可用同一 SHA 补推）；
        3 需人工处理（other / UNKNOWN / 缺少 remote / 候选与状态冲突）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
import manifest_check  # noqa: E402  同目录：更新清单结构校验（INT-02B-08-04 接入）
import version_check  # noqa: E402  同目录：版本一致性校验（INT-02B-08-03）

DEFAULT_GITHUB = "origin"
DEFAULT_GITEE = "gitee"
CAND_REF_PREFIX = "refs/qy/publish/"
STATE_SUBDIR = ("release", "publish-state")
ZERO_OID = "0" * 40

# ---- 公开文件白名单（默认不公开任何未命中项；INT-02B-10 收紧）----
# 根目录精确文件
ALLOW_EXACT = (
    "README.md",
    "LICENSE",
    ".gitignore",
    ".gitattributes",
    "version.json",
)
# 目录前缀放行（运行代码 + 启动器）；内侧有“异常文件护栏”（见 FORBID/TREE_*），不是无条件放行
ALLOW_PREFIX = (
    "app/",
    "launcher/",
)
SHOT_PREFIX = "docs/screenshots/"

# 必含：缺任一即拒绝生成候选（覆盖运行入口与两平台启动器源码）
MUST_HAVE = (
    "README.md",
    "LICENSE",
    "version.json",
    "app/qingying_web.py",
    "app/qingying_run.py",
    "app/static/index.html",
    "launcher/QYingLocal.cs",
    "launcher/macos/QYingLocal.swift",
)

# 明确排除的目录（优先于 app/ 前缀放行；INT-02B-10 产品决策）
EXCLUDE_PREFIX = (
    "scripts/",
    "video/",
    "release/",
    "docs/screenshots-v",
    "app/vendor-media-parser/tests/",
    "app/vendor-media-parser/docs/",
)
FORBID_EXACT = (
    "docs/SPRINT_HISTORY.md",
    "docs/FEATURE_PROTECTION.md",
    "docs/本地项目地图.md",
    "清影-开发文档.md",                 # INT-02B-10：内部开发/发布/换机手册，不再公开
)
FORBID_SUFFIX = (".patch", ".zip")

# ---- app/、launcher/ 宽前缀的内侧护栏（避免新增文件被静默公开）----
# 明确禁止的扩展名 / 文件名 / 目录段（命中即直接排除）
TREE_FORBID_EXT = (".md", ".log", ".tmp", ".bak", ".patch", ".zip", ".pyc", ".pyo",
                   ".orig", ".swp", ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12")
TREE_FORBID_NAMES = (".DS_Store", "Thumbs.db")
TREE_FORBID_SEGMENTS = ("__pycache__/", "/tests/", "/test/", ".pytest_cache/", "/node_modules/")
TREE_FORBID_NAME_RE = (r"^test_.*\.py$", r"^.*\.env$", r"^\.env\..+$")   # .env / .env.* （.env.example 显式例外）
# 已确认可公开的少数“看似异常”文件（精确路径）
EXCEPT_EXACT = {
    "app/vendor-media-parser/README.md",        # 第三方上游说明（保留版权与依赖说明）
    "app/vendor-media-parser/SECURITY.md",
    "app/vendor-media-parser/.env.example",     # 配置模板，无真实密钥
}
# app/、launcher/ 内允许的顶层项与扩展名；不在其中 → 列入“未确认”，plan 拒绝
APP_TOP_DIRS = {"static", "extension", "tools", "vendor-media-parser", "QYingLocal.app"}
APP_TOP_FILES = {"qingying_web.py", "qingying_run.py", "qingying_dev.py", "requirements.txt",
                 "start.bat", "stop.bat", "start.command", "使用说明.txt", "QYingLocal.exe"}
LAUNCHER_TOP = {"QYingLocal.cs", "app.ico", "app.manifest", "build.ps1", "macos"}
KNOWN_EXT = {".py", ".html", ".js", ".json", ".css", ".svg", ".png", ".jpg", ".ico", ".icns",
             ".plist", ".exe", ".bat", ".command", ".sh", ".txt", ".md", ".cs", ".manifest",
             ".ps1", ".swift", ".yml"}
NO_EXT_OK = {
    "app/QYingLocal.app/Contents/MacOS/QYingLocal",
    "app/QYingLocal.app/Contents/_CodeSignature/CodeResources",
    "app/tools/qjs/qjs",
    "app/vendor-media-parser/.dockerignore",
    "app/vendor-media-parser/.gitattributes",
    "app/vendor-media-parser/.gitignore",
    "app/vendor-media-parser/Dockerfile",
    "app/vendor-media-parser/LICENSE",
}
# 人工确认清单：只接受确切路径（不得用通配/扩展名批量放行）；目前为空
CONFIRMED_EXTRA = frozenset()


class Fail(Exception):
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


# --------------------------------------------------------------------------- git 基础


def git(repo, args, *, input=None, check=True, env=None):
    e = os.environ.copy()
    if env:
        e.update(env)
    p = subprocess.run(["git", "-C", repo] + list(args), input=input, capture_output=True, text=True, env=e)
    if check and p.returncode != 0:
        raise Fail("git %s 失败（rc=%d）：%s" % (" ".join(args[:3]), p.returncode, (p.stderr or p.stdout).strip()[:400]))
    return p


def git_out(repo, args, **kw):
    return git(repo, args, **kw).stdout.strip()


def resolve_repo(arg):
    r = os.path.abspath(arg or os.environ.get("QY_PUBLISH_REPO") or DEFAULT_REPO)
    p = git(r, ["rev-parse", "--git-dir"], check=False)
    if p.returncode != 0:
        raise Fail("不是 Git 仓库：%s" % r)
    return r


def resolve_commit(repo, spec, what):
    if not spec or not str(spec).strip():
        raise Fail("缺少参数 %s" % what)
    p = git(repo, ["rev-parse", "--verify", "--quiet", str(spec).strip() + "^{commit}"], check=False)
    sha = p.stdout.strip()
    if p.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Fail("%s 无法解析为提交：%r" % (what, spec))
    return sha


def rev_parse_commit(repo, ref):
    p = git(repo, ["rev-parse", "--verify", "--quiet", ref + "^{commit}"], check=False)
    sha = p.stdout.strip()
    return sha if p.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def check_version_arg(v):
    if not v or not re.fullmatch(r"\d+(?:\.\d+)*", str(v).strip()):
        raise Fail("--version 必须是 1.30 这种数字点分格式：%r" % v)
    return str(v).strip()


# --------------------------------------------------------------------------- 白名单与树


def is_whitelisted(path):
    if path in ALLOW_EXACT:
        return True
    if path.startswith(ALLOW_PREFIX):
        return True
    if path.startswith(SHOT_PREFIX):
        rest = path[len(SHOT_PREFIX):]
        if "/" not in rest and rest.lower().endswith(".png"):
            return True
    return False


def is_forbidden_path(path):
    """明确禁止进入公开快照的路径（含 app/、launcher/ 内侧护栏）。"""
    if path.startswith(EXCLUDE_PREFIX):
        return True
    if path in FORBID_EXACT:
        return True
    if re.match(r"^docs/DEVELOPMENT_[^/]*\.md$", path):
        return True
    if path.lower().endswith(FORBID_SUFFIX):
        return True
    if path.startswith(ALLOW_PREFIX) and path not in EXCEPT_EXACT:
        low = path.lower()
        if any(low.endswith(e) for e in TREE_FORBID_EXT):
            return True
        base = path.rsplit("/", 1)[-1]
        if base in TREE_FORBID_NAMES:
            return True
        if any(seg in path for seg in TREE_FORBID_SEGMENTS):
            return True
        if any(re.match(rx, base) for rx in TREE_FORBID_NAME_RE):
            return True
    return False


def is_confirmed_tree_path(path):
    """app/、launcher/ 前缀内的文件是否属于已知结构；未知项返回 False（进入人工确认）。"""
    if not path.startswith(ALLOW_PREFIX):
        return True
    if path in CONFIRMED_EXTRA or path in EXCEPT_EXACT:
        return True
    parts = path.split("/")
    if path.startswith("app/"):
        if parts[1] not in APP_TOP_DIRS and not (len(parts) == 2 and parts[1] in APP_TOP_FILES):
            return False
    else:
        if parts[1] not in LAUNCHER_TOP:
            return False
    ext = os.path.splitext(path)[1].lower()
    if ext == "":
        return path in NO_EXT_OK
    return ext in KNOWN_EXT


def is_public_path(path):
    return is_whitelisted(path) and not is_forbidden_path(path)


def list_symlinks(repo, commit):
    """返回 commit tree 中所有符号链接（mode 120000）路径。"""
    out = git(repo, ["ls-tree", "-r", "-z", commit]).stdout
    links = []
    for ent in out.split("\0"):
        if not ent.strip():
            continue
        meta, path = ent.split("\t", 1)
        if meta.split()[0] == "120000":
            links.append(path)
    return sorted(links)


def list_paths(repo, commit):
    out = git(repo, ["ls-tree", "-r", "-z", "--name-only", commit]).stdout
    return [p for p in out.split("\0") if p]


def build_filtered_tree(repo, source, drop_paths):
    """在临时 index 上从 source 的 tree 删掉 drop_paths，返回新 tree SHA。不读工作区。"""
    with tempfile.TemporaryDirectory(prefix="qy_pubidx_") as td:
        env = {"GIT_INDEX_FILE": os.path.join(td, "index")}
        git(repo, ["read-tree", source], env=env)
        if drop_paths:
            payload = "\0".join(drop_paths) + "\0"
            git(repo, ["update-index", "--force-remove", "-z", "--stdin"], input=payload, env=env)
        return git_out(repo, ["write-tree"], env=env)


def read_source_meta(repo, source, version, warnings):
    pj = git(repo, ["show", "%s:version.json" % source], check=False)
    if pj.returncode != 0:
        raise Fail("源提交 %s 缺少 version.json" % source[:12])
    try:
        data = json.loads(pj.stdout)
    except ValueError:
        raise Fail("源提交的 version.json 不是合法 JSON")
    mv = str(data.get("version") or "").strip()
    if mv != version:
        raise Fail("--version=%s 与源提交 version.json 的 version=%r 不一致，拒绝生成候选" % (version, mv))
    date = str(data.get("date") or "").strip()
    notes = str(data.get("notes") or "").strip()
    return date, notes


# --------------------------------------------------------------------------- 状态与候选


def state_path(repo, version):
    return os.path.join(repo, *STATE_SUBDIR, "%s.json" % version)


def load_state(repo, version):
    p = state_path(repo, version)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except ValueError:
        raise Fail("状态文件损坏：%s（请人工检查，不会自动重建候选）" % p, 3)


def save_state(repo, version, state):
    p = state_path(repo, version)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    d = os.path.dirname(p) or "."
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(p) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.remove(tmp)          # 只清理本次 mkstemp 自己创建的临时文件
        except OSError:
            pass
        raise


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def cand_ref(version):
    return CAND_REF_PREFIX + version


def new_state(version, source, parent, candidate, tree, included, recovered=False):
    return {
        "version": version,
        "source_sha": source,
        "parent_sha": parent,
        "candidate_sha": candidate,
        "tree_sha": tree,
        "file_count": len(included),
        "file_list_sha256": file_list_sha(included),
        "created_at": now_iso(),
        "recovered_from_ref": bool(recovered),
        "github": None,
        "gitee": None,
    }


def file_list_sha(included):
    return hashlib.sha256(("\n".join(sorted(included)) + "\n").encode("utf-8")).hexdigest()


def commit_message(version, source, parent, date, notes, count):
    body = "v%s · 公开源码\n\nsource: %s\nparent: %s\ndate: %s\nfiles: %d\n" % (version, source, parent, date or "-", count)
    if notes:
        body += "\n%s\n" % notes
    return body


def create_candidate_commit(repo, tree, parent, msg):
    p = git(repo, ["commit-tree", tree, "-p", parent, "-F", "-"], input=msg, check=False)
    sha = p.stdout.strip()
    if p.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise Fail("commit-tree 失败：%s（检查 git user.name/user.email 是否已配置）"
                   % (p.stderr or p.stdout).strip()[:300])
    # 防御性校验：绝不允许无父提交或父提交不是指定 parent
    parents = git_out(repo, ["rev-list", "--parents", "-n1", sha]).split()[1:]
    if parents != [parent]:
        raise Fail("候选提交父提交异常（期望 %s，实际 %s），已中止" % (parent[:12], ",".join(p[:12] for p in parents) or "无"), 3)
    if git_out(repo, ["rev-parse", sha + "^{tree}"]) != tree:
        raise Fail("候选提交 tree 与过滤结果不一致，已中止", 3)
    return sha


# --------------------------------------------------------------------------- 远端查询


def classify(repo, remote, parent, candidate, ref="refs/heads/main"):
    """查询远端 ref，返回 (status, sha, detail)。status ∈ parent/candidate/other/unknown/missing。"""
    u = git(repo, ["remote", "get-url", remote], check=False)
    if u.returncode != 0:
        return "missing", None, "没有名为 %s 的 remote" % remote
    p = git(repo, ["ls-remote", remote, ref], check=False)
    if p.returncode != 0:
        return "unknown", None, (p.stderr or p.stdout).strip()[:200] or "ls-remote 失败"
    found = None
    for line in p.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].strip() == ref:
            found = parts[0].strip()
            break
    if not found:
        return "other", None, "远端没有 %s" % ref
    if found == parent:
        return "parent", found, ""
    if found == candidate:
        return "candidate", found, ""
    return "other", found, "远端 %s=%s 既不是父提交也不是候选" % (ref, found[:12])


def query_tag(repo, remote, tag):
    """查询远端 tag 指向的 commit。返回 (status, commit_sha, detail)；status ∈ missing/ok/other/unknown/no-remote。"""
    u = git(repo, ["remote", "get-url", remote], check=False)
    if u.returncode != 0:
        return "no-remote", None, "没有名为 %s 的 remote" % remote
    p = git(repo, ["ls-remote", remote, "refs/tags/%s" % tag, "refs/tags/%s^{}" % tag], check=False)
    if p.returncode != 0:
        return "unknown", None, (p.stderr or p.stdout).strip()[:200] or "ls-remote 失败"
    direct = peeled = None
    for line in p.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        sha, name = parts[0].strip(), parts[1].strip()
        if name == "refs/tags/%s" % tag:
            direct = sha
        elif name == "refs/tags/%s^{}" % tag:
            peeled = sha
    if not direct and not peeled:
        return "missing", None, ""
    return "ok", peeled or direct, ""


def remote_names(a):
    return {"github": a.github_remote, "gitee": a.gitee_remote}


# --------------------------------------------------------------------------- plan


def do_plan(a):
    repo = resolve_repo(a.repo)
    version = check_version_arg(a.version)
    src = resolve_commit(repo, a.source, "--source")
    par = resolve_commit(repo, a.parent, "--parent")
    exp = resolve_commit(repo, a.expect_parent, "--expect-parent")
    if par != exp:
        raise Fail("--parent（%s）与 --expect-parent（%s）不一致，拒绝生成候选" % (par[:12], exp[:12]))
    if not a.assets_dir:
        raise Fail("正式候选必须提供 --assets-dir：需要用实际文件复算 Windows 与 macOS 资产的 size / sha256；"
                   "未提供则拒绝生成候选", 1)
    if git(repo, ["cat-file", "-t", par], check=False).stdout.strip() != "commit":
        raise Fail("--parent 不是提交对象：%s" % par)

    # 符号链接硬门禁（INT-02B-10）：Git tree 中出现 mode 120000 一律拒绝
    links = list_symlinks(repo, src)
    if links:
        raise Fail("源提交 %s 的 Git tree 中存在符号链接（mode 120000），拒绝生成公开候选：\n    - %s"
                   % (src[:12], "\n    - ".join(links)), 1)

    paths = list_paths(repo, src)
    whitelisted = [p for p in paths if is_whitelisted(p)]
    dropped_forbidden = [p for p in whitelisted if is_forbidden_path(p)]     # 禁止规则优先，直接排除
    remain = [p for p in whitelisted if not is_forbidden_path(p)]
    unconfirmed = [p for p in remain if not is_confirmed_tree_path(p)]       # 未确认的新增/异常结构
    included = [p for p in remain if p not in set(unconfirmed)]
    kept_set = set(included)
    excluded = [p for p in paths if p not in kept_set]
    forbidden_hits = [p for p in excluded if is_forbidden_path(p)]
    unmapped = [p for p in excluded if not is_forbidden_path(p)]

    if unconfirmed:
        raise Fail("app/、launcher/ 下发现未确认的新增文件，拒绝生成公开候选（不得被目录前缀静默公开）：\n    - %s\n"
                   "确认属于正式公开内容后，请把确切路径加入 scripts/publish_public.py 的 CONFIRMED_EXTRA，并更新 golden 测试。"
                   % ("\n    - ".join(unconfirmed)), 1)

    problems = []
    for need in MUST_HAVE:
        if need not in included:
            problems.append("缺少必含文件：%s" % need)
    for p in included:
        if is_forbidden_path(p):
            problems.append("禁止文件进入候选：%s" % p)
    if problems:
        raise Fail("；".join(problems), 1)

    warnings = []
    date, notes = read_source_meta(repo, src, version, warnings)

    # 版本一致性硬门禁（INT-02B-08-03）：VERSION / VERSION_DATE / version.json.version / date /
    # README 徽章 / 更新日志首条 —— 任一缺失、格式错误或不等于 --version，直接拒绝生成候选。
    vc = version_check.check(repo, src, expect=version)
    if not vc["ok"]:
        raise Fail("版本一致性检查未通过，拒绝生成公开候选：\n    - " + "\n    - ".join(vc["problems"]), 1)

    # 更新清单结构硬门禁（INT-02B-08-04）：源提交的 version.json 必须按正式模式通过 manifest_check
    mp = git(repo, ["show", "%s:version.json" % src], check=False)
    if mp.returncode != 0:
        raise Fail("源提交缺少 version.json", 1)
    try:
        mdata = manifest_check.load_ordered(mp.stdout)
    except ValueError as e:
        raise Fail("更新清单不是合法 JSON：%s" % e, 1)
    assets_dir = a.assets_dir
    if assets_dir and not os.path.isabs(assets_dir):
        assets_dir = os.path.join(repo, assets_dir)
    mc = manifest_check.check_manifest(mdata, expect_version=version, assets_dir=assets_dir, allow_template=False)
    if mc["rc"] != 0:
        raise Fail("更新清单校验未通过，拒绝生成公开候选：\n    - "
                   + "\n    - ".join(mc["errors"] + [("（未填）" + t) for t in mc["todos"]]), 1)

    tree = build_filtered_tree(repo, src, excluded)

    ref = cand_ref(version)
    existing = rev_parse_commit(repo, ref)
    st = load_state(repo, version)
    detail = []
    mode = None
    cand = None

    if existing:
        parents = git_out(repo, ["rev-list", "--parents", "-n1", existing]).split()
        ctree = git_out(repo, ["rev-parse", existing + "^{tree}"])
        conflicts = []
        if len(parents) != 2:
            conflicts.append("候选提交不是单父提交（parents=%d）" % (len(parents) - 1))
        elif parents[1] != par:
            conflicts.append("候选父提交 %s ≠ --parent %s" % (parents[1][:12], par[:12]))
        if ctree != tree:
            conflicts.append("候选 tree %s ≠ 本次过滤后的 tree %s" % (ctree[:12], tree[:12]))
        if st is not None:
            if st.get("candidate_sha") != existing:
                conflicts.append("状态文件 candidate_sha 与候选引用不一致")
            if st.get("source_sha") != src:
                conflicts.append("状态文件 source_sha ≠ --source")
            if st.get("parent_sha") != par:
                conflicts.append("状态文件 parent_sha ≠ --parent")
            if st.get("tree_sha") != tree:
                conflicts.append("状态文件 tree_sha ≠ 当前 tree")

        if conflicts and not a.new_candidate:
            raise Fail("已有候选 %s 与本次参数不一致（%s）。候选只能生成一次；如确需重建，"
                       "请显式加 --new-candidate（要求两端都未指向旧候选）" % (existing[:12], "；".join(conflicts)), 3)

        if conflicts and a.new_candidate:
            # 只有两端都不是 candidate 时才允许重建
            names = remote_names(a)
            seen = {}
            for label in ("github", "gitee"):
                s, sha, d = classify(repo, names[label], par, existing)
                if s == "candidate":
                    raise Fail("远端 %s 已指向旧候选 %s，禁止替换候选（%s）" % (label, existing[:12], d or "已同步"), 3)
                if s in ("unknown", "missing"):
                    raise Fail("无法确认远端 %s 状态（%s），禁止重建候选" % (label, d), 3)
                seen[label] = {"status": s, "sha": sha, "checked_at": now_iso()}
            msg = commit_message(version, src, par, date, notes, len(included))
            cand = create_candidate_commit(repo, tree, par, msg)
            p_cas = git(repo, ["update-ref", ref, cand, existing], check=False)
            if p_cas.returncode != 0:
                now_ref = rev_parse_commit(repo, ref)
                if now_ref != cand:
                    raise Fail("重建候选时引用被并发修改（当前 %s，本次 %s），STOP 请人工检查"
                               % ((now_ref or "无")[:12], cand[:12]), 3)
            st = new_state(version, src, par, cand, tree, included)
            st["github"], st["gitee"] = seen.get("github"), seen.get("gitee")
            save_state(repo, version, st)
            mode = "rebuilt"
            detail.append("按 --new-candidate 重建候选：%s → %s" % (existing[:12], cand[:12]))
        else:
            cand = existing
            if st is None:
                st = new_state(version, src, par, cand, tree, included, recovered=True)
                save_state(repo, version, st)
                mode = "reused-recovered-state"
                detail.append("候选引用存在但状态文件缺失：已从候选提交恢复状态（未重新生成候选）")
            else:
                mode = "reused"
                detail.append("复用既有候选（未重新 commit-tree）")
    else:
        if st is not None:
            raise Fail("状态文件存在但候选引用 %s 缺失：请人工确认（不会自动重建候选）" % ref, 3)
        msg = commit_message(version, src, par, date, notes, len(included))
        cand = create_candidate_commit(repo, tree, par, msg)
        p_cas = git(repo, ["update-ref", ref, cand, ZERO_OID], check=False)
        if p_cas.returncode != 0:
            # CAS 失败：可能是另一个 plan 同时创建了候选（并发），必须按现有候选重新判定，不能当成新建
            won = rev_parse_commit(repo, ref)
            if not won:
                raise Fail("创建候选引用失败：%s" % (p_cas.stderr or p_cas.stdout).strip()[:200], 3)
            wparents = git_out(repo, ["rev-list", "--parents", "-n1", won]).split()
            wtree = git_out(repo, ["rev-parse", won + "^{tree}"])
            if len(wparents) != 2 or wparents[1] != par or wtree != tree:
                raise Fail("并发创建候选时发现引用 %s 与本次参数不一致（父/tree 不同），STOP 请人工检查"
                           % won[:12], 3)
            cand = won
            st = load_state(repo, version)
            if st is None:
                st = new_state(version, src, par, cand, tree, included, recovered=True)
                save_state(repo, version, st)
                mode = "reused-concurrent-recovered-state"
            else:
                mode = "reused-concurrent"
            detail.append("引用已被并发进程创建，复用同一候选（未覆盖）")
        else:
            st = new_state(version, src, par, cand, tree, included)
            save_state(repo, version, st)
            mode = "created"

    out = {
        "command": "plan",
        "mode": mode,
        "version": version,
        "source_sha": src,
        "parent_sha": par,
        "expect_parent_sha": exp,
        "candidate_sha": cand,
        "candidate_ref": ref,
        "tree_sha": tree,
        "file_count": len(included),
        "excluded_count": len(excluded),
        "forbidden_count": len(forbidden_hits),
        "dropped_forbidden": dropped_forbidden,
        "unconfirmed": unconfirmed,
        "unmapped_count": len(unmapped),
        "included": included,
        "excluded": excluded,
        "forbidden": forbidden_hits,
        "unmapped": unmapped,
        "must_have_ok": True,
        "warnings": warnings,
        "version_check": {"ok": True, "expect": version,
                          "app_version": vc["sources"]["app/qingying_web.py"]["version"],
                          "manifest_version": vc["sources"]["version.json"]["version"],
                          "readme_version": vc["sources"]["README.md"]["version"],
                          "changelog_version": vc["sources"]["changelog"]["version"]},
        "manifest_check": {"ok": True, "errors": 0, "todos": 0},
        "assets_dir": assets_dir,
        "assets_verified": True,
        "detail": detail,
        "state_file": state_path(repo, version),
    }
    return out


# --------------------------------------------------------------------------- check


REQUIRED_STATE = ("version", "source_sha", "parent_sha", "candidate_sha", "tree_sha", "file_count")


def _load_candidate_state(repo, version):
    """读取状态文件 + 候选引用，并交叉校验「状态 ↔ 引用 ↔ 提交内容（父 / tree）」，不只相信本地 JSON。"""
    st = load_state(repo, version)
    if st is None:
        raise Fail("没有候选状态文件 release/publish-state/%s.json：先执行 plan" % version, 3)
    if not isinstance(st, dict):
        raise Fail("状态文件格式错误（不是对象）：请人工检查，不会自动重建候选", 3)
    missing = [k for k in REQUIRED_STATE if st.get(k) in (None, "")]
    if missing:
        raise Fail("状态文件缺少字段：%s（请人工检查，不会自动重建候选）" % ", ".join(missing), 3)
    if st.get("version") != version:
        raise Fail("状态文件 version=%r 与 --version=%s 不一致" % (st.get("version"), version), 3)
    cand = rev_parse_commit(repo, cand_ref(version))
    if not cand:
        raise Fail("候选引用 %s 不存在，但状态文件存在：请人工检查" % cand_ref(version), 3)
    if cand != st.get("candidate_sha"):
        raise Fail("候选引用 %s 与状态文件 candidate_sha 不一致：请人工检查" % cand[:12], 3)
    parents = git_out(repo, ["rev-list", "--parents", "-n1", cand]).split()
    if len(parents) != 2 or parents[1] != st.get("parent_sha"):
        raise Fail("候选提交 %s 的父提交与状态文件 parent_sha 不一致（状态可能被篡改）：请人工检查" % cand[:12], 3)
    if git_out(repo, ["rev-parse", cand + "^{tree}"]) != st.get("tree_sha"):
        raise Fail("候选提交 %s 的 tree 与状态文件 tree_sha 不一致（状态可能被篡改）：请人工检查" % cand[:12], 3)
    if not rev_parse_commit(repo, st.get("parent_sha")):
        raise Fail("状态文件 parent_sha 不是本仓库中的提交：%s" % str(st.get("parent_sha"))[:12], 3)
    return st, cand


def do_check(a):
    repo = resolve_repo(a.repo)
    version = check_version_arg(a.version)
    st, cand = _load_candidate_state(repo, version)
    parent = st.get("parent_sha")
    names = remote_names(a)
    res = {}
    for label in ("github", "gitee"):
        s, sha, d = classify(repo, names[label], parent, cand)
        res[label] = {"remote": names[label], "status": s, "sha": sha, "detail": d}
        st[label] = {"status": s, "sha": sha, "checked_at": now_iso()}
    save_state(repo, version, st)

    bad = [k for k, v in res.items() if v["status"] in ("other", "unknown", "missing")]
    out = {"command": "check", "version": version, "candidate_sha": cand, "parent_sha": parent,
           "github": res["github"], "gitee": res["gitee"],
           "code": 3 if bad else 0}
    return out, (3 if bad else 0)


# --------------------------------------------------------------------------- push


def do_push(a):
    if not a.approved:
        raise Fail("push 需要人工批准：请确认候选已审阅后加 --approved", 1)
    repo = resolve_repo(a.repo)
    version = check_version_arg(a.version)
    st, cand = _load_candidate_state(repo, version)
    parent = st.get("parent_sha")
    names = remote_names(a)
    want = ["github", "gitee"] if a.all or (not a.github and not a.gitee) else (["github"] if a.github else ["gitee"])

    # 1) 双端预检：两端都必须可读且 ∈ {parent, candidate}
    cur = {}
    for label in ("github", "gitee"):
        s, sha, d = classify(repo, names[label], parent, cand)
        cur[label] = {"remote": names[label], "status": s, "sha": sha, "detail": d}
        st[label] = {"status": s, "sha": sha, "checked_at": now_iso()}
    save_state(repo, version, st)
    for label in ("github", "gitee"):
        if cur[label]["status"] in ("other", "unknown", "missing"):
            out = {"command": "push", "version": version, "candidate_sha": cand, "pushed": [], "results": cur,
                   "code": 3,
                   "message": "预检未通过：%s 状态为 %s（%s）。已 STOP，任何一端都未推送；候选 %s 保持不变。"
                              % (label, cur[label]["status"], cur[label]["detail"] or "无", cand[:12])}
            return out, 3

    # 2) 只推仍在 parent 的目标
    todo = [t for t in want if cur[t]["status"] == "parent"]
    pushed = []
    for t in todo:
        remote = names[t]
        p = git(repo, ["push", remote, "%s:refs/heads/main" % cand], check=False)
        raw = (p.stdout + p.stderr).strip()
        s2, sha2, d2 = classify(repo, remote, parent, cand)
        st[t] = {"status": s2, "sha": sha2, "checked_at": now_iso()}
        save_state(repo, version, st)
        note = ""
        if p.returncode != 0 and s2 == "candidate":
            note = "推送回执失败，但远端已是候选（已核实）"
        pushed.append({"target": t, "remote": remote, "push_rc": p.returncode, "status": s2,
                       "sha": sha2, "detail": d2, "note": note, "output": raw[-400:]})
        if s2 in ("other", "unknown", "missing"):
            out = {"command": "push", "version": version, "candidate_sha": cand, "pushed": pushed,
                   "results": {k: {"remote": names[k], "status": st[k]["status"], "sha": st[k]["sha"]}
                               for k in ("github", "gitee")},
                   "code": 3,
                   "message": "推送后复查：%s 状态为 %s（%s）。STOP，需人工处理；未重新生成候选。" % (t, s2, d2 or "无")}
            return out, 3

    # 3) 终态复查（两端都查，记录真实状态）
    final = {}
    for label in ("github", "gitee"):
        s, sha, d = classify(repo, names[label], parent, cand)
        final[label] = {"remote": names[label], "status": s, "sha": sha, "detail": d}
        st[label] = {"status": s, "sha": sha, "checked_at": now_iso()}
    save_state(repo, version, st)

    if any(v["status"] in ("other", "unknown", "missing") for v in final.values()):
        out = {"command": "push", "version": version, "candidate_sha": cand, "pushed": pushed, "results": final,
               "code": 3, "message": "终态复查发现异常状态，STOP 并需人工处理；候选 %s 保持不变。" % cand[:12]}
        return out, 3

    targets_ok = all(final[t]["status"] == "candidate" for t in want)
    if targets_ok:
        msg = "目标端已全部指向候选 %s。" % cand[:12]
        code = 0
        if any(final[k]["status"] != "candidate" for k in ("github", "gitee")):
            msg += " 注意：另一端尚未同步（仍为 %s），发布前需补推同一 SHA。" % \
                   ",".join("%s=%s" % (k, final[k]["status"]) for k in ("github", "gitee") if final[k]["status"] != "candidate")
        else:
            msg += " GitHub 与 Gitee main 完全一致。"
    else:
        missing = [k for k in want if final[k]["status"] != "candidate"]
        msg = "部分同步：%s 尚未到达候选 %s。候选与已成功的远端保持不变；修好后用同一 SHA 补推：" % (
            "、".join("%s(%s)" % (k, final[k]["status"]) for k in missing), cand[:12])
        for k in missing:
            flag = "--github" if k == "github" else "--gitee"
            msg += "\n    python scripts/publish_public.py push --version %s %s --approved" % (version, flag)
        code = 2
    out = {"command": "push", "version": version, "candidate_sha": cand, "pushed": pushed,
           "results": final, "code": code, "message": msg}
    return out, code


# --------------------------------------------------------------------------- tag


def do_tag(a):
    repo = resolve_repo(a.repo)
    version = check_version_arg(a.version)
    tag = (a.tag or "").strip()
    if not tag:
        raise Fail("缺少 --tag（例如 --tag v1.30）")
    if git(repo, ["check-ref-format", "refs/tags/" + tag], check=False).returncode != 0:
        raise Fail("非法 tag 名：%r" % tag)
    st, cand = _load_candidate_state(repo, version)
    names = remote_names(a)
    want = ["github", "gitee"] if a.all or (not a.github and not a.gitee) else (["github"] if a.github else ["gitee"])

    # 1) 两端 main 必须都在候选上
    mains = {}
    for label in ("github", "gitee"):
        s, sha, d = classify(repo, names[label], st.get("parent_sha"), cand)
        mains[label] = {"status": s, "sha": sha, "detail": d}
        st[label] = {"status": s, "sha": sha, "checked_at": now_iso()}
    save_state(repo, version, st)
    if any(v["status"] != "candidate" for v in mains.values()):
        out = {"command": "tag", "version": version, "candidate_sha": cand, "tag": tag, "code": 3,
               "message": "两端 main 尚未都指向候选（%s），拒绝进入 Tag 阶段。" % (
                   "，".join("%s=%s" % (k, v["status"]) for k, v in mains.items()))}
        return out, 3
    for label in want:
        if mains[label]["status"] != "candidate":
            raise Fail("目标端 %s 不可用（%s），拒绝推送 tag" % (label, mains[label]["detail"] or mains[label]["status"]), 3)

    # 2) 本地 tag：存在则必须指向候选；不存在则创建（annotated）
    local = rev_parse_commit(repo, "refs/tags/" + tag)
    created_local = False
    if local and local != cand:
        raise Fail("本地 tag %s 已存在且指向 %s（≠ 候选 %s），拒绝覆盖" % (tag, local[:12], cand[:12]), 3)
    if not local:
        p_tag = git(repo, ["tag", "-a", tag, cand, "-m", tag], check=False)
        local = rev_parse_commit(repo, "refs/tags/" + tag)
        if p_tag.returncode != 0 and local is None:
            raise Fail("创建本地 tag %s 失败：%s" % (tag, (p_tag.stderr or p_tag.stdout).strip()[:200]), 3)
        created_local = local == cand
        if local != cand:
            raise Fail("创建 tag 后校验失败：%s → %s" % (tag, local), 3)

    # 3) 远端 tag：存在且指向不同 → 拒绝
    rtags = {}
    for label in ("github", "gitee"):
        s, sha, d = query_tag(repo, names[label], tag)
        if s == "ok" and sha != cand:
            raise Fail("远端 %s 的 tag %s 已存在且指向 %s（≠ 候选 %s），拒绝覆盖" % (label, tag, (sha or "?")[:12], cand[:12]), 3)
        if s == "unknown":
            raise Fail("无法查询远端 %s 的 tag 状态（%s），STOP" % (label, d), 3)
        if s == "no-remote":
            rtags[label] = {"status": "missing", "sha": None, "detail": d, "remote_missing": True}
        else:
            rtags[label] = {"status": "candidate" if s == "ok" else "missing", "sha": sha, "detail": d,
                            "remote_missing": False}

    # 4) 只推指定 tag 的显式 refspec（先确认目标端都存在 remote，避免推一半才失败）
    for label in want:
        if rtags[label].get("remote_missing"):
            raise Fail("目标端 %s 缺少 remote，拒绝推送 tag（任何一端都未推）" % label, 3)
    pushed = []
    for label in want:
        remote = names[label]
        if rtags[label]["status"] == "candidate":
            continue
        p = git(repo, ["push", remote, "refs/tags/%s" % tag], check=False)
        raw = (p.stdout + p.stderr).strip()
        s2, sha2, d2 = query_tag(repo, remote, tag)
        note = ""
        if p.returncode != 0 and s2 == "ok" and sha2 == cand:
            note = "推送回执失败，但远端 tag 已指向候选（已核实）"
        pushed.append({"target": label, "remote": remote, "push_rc": p.returncode, "status": s2,
                       "sha": sha2, "note": note, "output": raw[-400:]})
        if s2 == "ok" and sha2 != cand:
            raise Fail("推送后远端 %s 的 tag 指向 %s（≠ 候选），STOP" % (label, (sha2 or "?")[:12]), 3)
        if s2 in ("unknown", "no-remote"):
            out = {"command": "tag", "version": version, "candidate_sha": cand, "tag": tag, "pushed": pushed,
                   "code": 3, "message": "tag 推送后状态无法确认（%s：%s），STOP" % (label, d2 or "无")}
            return out, 3

    # 5) 终态复查
    final = {}
    for label in ("github", "gitee"):
        s, sha, d = query_tag(repo, names[label], tag)
        final[label] = {"status": "candidate" if (s == "ok" and sha == cand) else ("missing" if s == "missing" else s),
                        "sha": sha if s == "ok" else None, "detail": d}
    if any(v["status"] != "candidate" for v in final.values()):
        miss = [k for k in want if final[k]["status"] != "candidate"]
        out = {"command": "tag", "version": version, "candidate_sha": cand, "tag": tag, "pushed": pushed,
               "results": final, "code": 2,
               "message": "部分同步：%s 的 tag 未到位；用同一 tag/候选补推：python scripts/publish_public.py tag "
                          "--version %s --tag %s %s" % ("、".join(miss), version, tag,
                                                         " ".join("--" + k for k in miss))}
        return out, 2
    out = {"command": "tag", "version": version, "candidate_sha": cand, "tag": tag, "pushed": pushed,
           "results": final, "created_local": created_local, "code": 0,
           "message": "tag %s 已在 GitHub 与 Gitee 指向候选 %s。" % (tag, cand[:12])}
    return out, 0


# --------------------------------------------------------------------------- 输出与 CLI


def print_human(out):
    cmd = out.get("command")
    if cmd == "plan":
        print("候选提交 %s（%s）" % (out["candidate_sha"], out["candidate_ref"]))
        print("  版本 %s ｜ 源 %s ｜ 父 %s ｜ tree %s" % (out["version"], out["source_sha"][:12],
                                                          out["parent_sha"][:12], out["tree_sha"][:12]))
        print("  纳入 %d 个文件；排除 %d 个（其中已登记禁止项 %d，未映射 %d）"
              % (out["file_count"], out["excluded_count"], out["forbidden_count"], out["unmapped_count"]))
        print("  必含文件检查：%s ｜ 必不含检查：%s" % ("通过" if out["must_have_ok"] else "失败",
                                                    "通过" if not any(is_forbidden_path(p) for p in out["included"]) else "失败"))
        for d in out["detail"]:
            print("  - " + d)
        print("  排除清单：")
        for p in out["excluded"]:
            print("    - " + p)
        if out["unmapped"]:
            print("  未映射（建议确认）：")
            for p in out["unmapped"]:
                print("    ? " + p)
        for w in out["warnings"]:
            print("  ! " + w, file=sys.stderr)
    elif cmd == "check":
        print("候选 %s ｜ 父 %s" % (out["candidate_sha"][:12], out["parent_sha"][:12]))
        for label in ("github", "gitee"):
            v = out[label]
            print("  %-7s %-10s %s %s" % (label, v["status"], (v["sha"] or "-")[:12], v["detail"] or ""))
        if out["code"]:
            print("存在非 parent/candidate 状态：STOP，需人工处理。")
    else:
        print(out.get("message", ""))
        for p in out.get("pushed", []):
            print("  push %s(%s): rc=%d → %s %s" % (p["target"], p["remote"], p["push_rc"],
                                                     p["status"], p.get("note", "")))
    return out.get("code", 0)


def build_parser():
    p = argparse.ArgumentParser(prog="publish_public.py",
                                description="QYing Local 公开快照发布（候选提交 + 双端同步）")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("--repo", default=None, help="仓库路径（默认脚本所在仓库）")
        sp.add_argument("--version", required=True, help="发布版本，例如 1.30")
        sp.add_argument("--github-remote", default=DEFAULT_GITHUB, help="GitHub 远端名（默认 origin）")
        sp.add_argument("--gitee-remote", default=DEFAULT_GITEE, help="Gitee 远端名（默认 gitee）")
        sp.add_argument("--json", action="store_true", help="输出 JSON")

    sp = sub.add_parser("plan", help="生成或复用候选提交（不推送）")
    common(sp)
    sp.add_argument("--source", required=True, help="快照源提交（SHA 或 ref）")
    sp.add_argument("--parent", required=True, help="候选父提交（应等于预期 GitHub main）")
    sp.add_argument("--expect-parent", required=True, help="预期父提交 SHA，必须与 --parent 一致")
    sp.add_argument("--new-candidate", action="store_true", help="允许在两端都未指向旧候选时重建候选")
    sp.add_argument("--assets-dir", default=None, help="按该目录的实际 zip 复算清单里的 size/sha256 比对（可选）")

    sp = sub.add_parser("check", help="检查 GitHub/Gitee main 相对候选的状态（不推送）")
    common(sp)

    sp = sub.add_parser("push", help="按状态机推送候选（必须 --approved）")
    common(sp)
    sp.add_argument("--approved", action="store_true", help="人工确认已审阅候选，允许推送")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--all", action="store_true", help="两端（默认）")
    g.add_argument("--github", action="store_true", help="只推 GitHub")
    g.add_argument("--gitee", action="store_true", help="只推 Gitee")

    sp = sub.add_parser("tag", help="两端 main 同步后，创建/推送指向候选的指定 Tag")
    common(sp)
    sp.add_argument("--tag", required=True, help="正式 tag 名，例如 v1.30")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--all", action="store_true", help="两端（默认）")
    g.add_argument("--github", action="store_true")
    g.add_argument("--gitee", action="store_true")
    return p


def main(argv=None):
    parser = build_parser()
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] in ("-h", "--help"):
        parser.print_help()
        return 0 if argv else 1
    a = parser.parse_args(argv)
    if not a.cmd:
        parser.print_help()
        return 1
    try:
        if a.cmd == "plan":
            out = do_plan(a)
            code = 0
        elif a.cmd == "check":
            out, code = do_check(a)
        elif a.cmd == "push":
            out, code = do_push(a)
        else:
            out, code = do_tag(a)
    except Fail as e:
        if getattr(a, "json", False):
            print(json.dumps({"ok": False, "error": str(e), "code": e.code}, ensure_ascii=False, indent=2))
        else:
            print("错误：%s" % e, file=sys.stderr)
        return e.code
    if getattr(a, "json", False):
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print_human(out)
    return code


if __name__ == "__main__":
    sys.exit(main())
