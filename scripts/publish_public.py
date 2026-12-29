"""把当前源码发布成一个干净的公开提交（本分支 public；推送为远端 main）并推送到 GitHub 与 Gitee。

公开仓库（GitHub: RintoTan/QYing-Local，Gitee 镜像: rinto-tan/qying-local）只放源码与文档：
成品 zip、介绍片工程、逐版本验收截图、本机工作说明都不进公开仓库，而是留在本地仓库的历史里。
每次发版执行一次即可：

    python scripts/publish_public.py            # 生成公开提交并推送（origin=GitHub，gitee=Gitee 镜像）
    python scripts/publish_public.py --no-push  # 只生成提交，不推送
    python scripts/publish_public.py --github   # 只推 GitHub
    python scripts/publish_public.py --gitee    # 只推 Gitee 镜像

凭据：GitHub 走 gh auth git-credential；Gitee 走 Windows 凭据管理器（git:https://gitee.com，
GCM generic）。某个远端推送失败不影响另一个，最后按远端分别报结果。
公开提交的父提交是上一次的 public 提交（第一次是根提交）。
"""
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_REF = "HEAD"
PUBLIC_BRANCH = "public"   # 本地公开分支；推到远端时映射成 main
REMOTE = "origin"          # GitHub
MIRROR = "gitee"           # Gitee 镜像（git remote add gitee https://gitee.com/rinto-tan/qying-local.git）

# 不进公开仓库的路径（前缀匹配；目录统一带 /）
EXCLUDE_PREFIXES = (
    "video/",
    "docs/screenshots-v",
    "docs/本地项目地图.md",
    "scripts/",
)


def git(*args, env=None, check=True):
    e = os.environ.copy()
    if env:
        e.update(env)
    r = subprocess.run(["git", *args], cwd=REPO, env=e, capture_output=True)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if check and r.returncode != 0:
        raise SystemExit("git %s 失败：\n%s\n%s" % (" ".join(args), out.strip(), err.strip()))
    return out


def main():
    no_push = "--no-push" in sys.argv
    with open(os.path.join(REPO, "version.json"), encoding="utf-8") as f:
        ver = json.load(f)
    version, date, notes = ver.get("version", ""), ver.get("date", ""), ver.get("notes", "")

    src = git("rev-parse", SOURCE_REF).strip()
    tmp = tempfile.NamedTemporaryFile(prefix="qy_public_index_", suffix=".idx", delete=False)
    tmp.close()
    os.remove(tmp.name)          # read-tree 会新建 index
    env = {"GIT_INDEX_FILE": tmp.name}
    try:
        git("read-tree", src, env=env)
        files = [p for p in git("ls-files", "-z", env=env).split("\0") if p]
        drop = [p for p in files if any(p.startswith(x) for x in EXCLUDE_PREFIXES)]
        if drop:
            # 分块 rm，避免命令行过长
            for i in range(0, len(drop), 120):
                git("rm", "--cached", "-q", "--", *drop[i:i + 120], env=env)
        tree = git("write-tree", env=env).strip()
        keep = [p for p in git("ls-files", "-z", env=env).split("\0") if p]
    finally:
        try:
            os.remove(tmp.name)
        except OSError:
            pass

    parent = git("rev-parse", "--verify", "-q", "refs/heads/" + PUBLIC_BRANCH, check=False).strip()
    msg = "v%s · 公开源码\n\n%s\n\n同步自开发仓库（%s），本次公开提交 %d 个文件。" % (
        version, notes, date, len(keep))
    args = ["commit-tree", tree, "-m", msg]
    if parent:
        args[1:1] = ["-p", parent]
    commit = git(*args).strip()
    git("update-ref", "refs/heads/" + PUBLIC_BRANCH, commit)
    print("公开提交 %s（%d 个文件，父提交 %s）" % (commit[:8], len(keep), parent[:8] or "无"))

    remotes = git("remote").split()
    if no_push:
        print("已跳过推送（--no-push）。可用 git ls-tree -r --name-only %s 查看内容。" % PUBLIC_BRANCH)
        return

    only_github = "--github" in sys.argv
    only_gitee = "--gitee" in sys.argv
    targets = []
    if not only_gitee:
        targets.append((REMOTE, "GitHub", [PUBLIC_BRANCH + ":refs/heads/main"]))
    if not only_github:
        targets.append((MIRROR, "Gitee", [PUBLIC_BRANCH + ":refs/heads/main", "--tags"]))

    failed = []
    for name, label, refspecs in targets:
        if name not in remotes:
            print("[%s] 没有名为 %s 的远程仓库，先 git remote add %s <地址>；已跳过。" % (label, name, name))
            failed.append(label)
            continue
        r = subprocess.run(["git", "push", name, *refspecs], cwd=REPO, capture_output=True)
        out = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
        if r.returncode == 0:
            print("[%s] 已推送 %s → %s/main（含标签）" % (label, PUBLIC_BRANCH, name))
        else:
            print("[%s] 推送失败：\n%s" % (label, out))
            failed.append(label)
    if failed:
        raise SystemExit("以下远端推送失败：%s。修好凭据/网络后单独重试：git push %s %s:refs/heads/main" % (
            "、".join(failed), "origin" if "GitHub" in failed else MIRROR, PUBLIC_BRANCH))


if __name__ == "__main__":
    main()
