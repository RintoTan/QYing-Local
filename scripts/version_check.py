#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""版本一致性校验（INT-02B-08-03）。

两种模式（都从「指定提交」读文件，不读工作区）：
  * 开发检查（默认，不带 --version）：只报告各来源现值与结构问题；开发期 `VERSION=1.28` / `version.json=1.27`
    属正常状态，不算失败（只有文件缺失或字段格式错误才失败）。
  * 正式发布检查（带 --version 1.30）：所有正式字段必须与目标版本一致，任何缺失/格式错误/不一致都失败；
    `publish_public.py plan` 在生成公开候选前强制调用本检查。

版本来源：
  app/qingying_web.py   VERSION / VERSION_DATE
  version.json           version / date
  README.md             shields.io 徽章 `badge/version-v<ver>`
  CHANGELOG             CHANGELOG.md 顶部版本标题；无该文件时取 app/static/index.html 关于面板（aboutVer + 首个 logv 标题）

用法：
    python3 scripts/version_check.py                        # 开发检查（读 HEAD）
    python3 scripts/version_check.py --source <sha|ref>
    python3 scripts/version_check.py --version 1.30         # 正式发布检查（严格）
    python3 scripts/version_check.py --version 1.30 --json
退出码：0 通过；1 失败（缺失 / 格式错 / 严格模式下不一致）。
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

VERSION_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
README_BADGE_RE = re.compile(r"badge/version-v?(\d+\.\d+(?:\.\d+)?)")
ABOUT_VER_RE = re.compile(r'id="aboutVer"[^>]*>\s*v?(\d+\.\d+(?:\.\d+)?)\s*<')
LOGV_FIRST_RE = re.compile(r'class="logv-h"[^>]*>\s*<b>\s*v?(\d+\.\d+(?:\.\d+)?)\s*</b>')

SOURCES = (
    ("app", "app/qingying_web.py", "VERSION"),
    ("manifest", "version.json", "version"),
    ("readme", "README.md", "version 徽章"),
    ("changelog", "CHANGELOG / app/static/index.html 关于面板", "版本条目"),
)


class CheckError(Exception):
    pass


def git_show(repo, source, path):
    """返回 <source>:<path> 的文本；文件不存在返回 None。"""
    p = subprocess.run(["git", "-C", repo, "show", "%s:%s" % (source, path)],
                       capture_output=True)
    if p.returncode != 0:
        return None
    return p.stdout.decode("utf-8", "replace")


def _valid_date(s):
    if not DATE_RE.match(s or ""):
        return False
    try:
        datetime.datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _parse_app(text):
    out = {"version": None, "date": None, "problems": []}
    m = re.search(r"^VERSION\s*=\s*[\"']([^\"']*)[\"']", text or "", re.M)
    if not m:
        out["problems"].append("app/qingying_web.py 缺少 VERSION 定义")
    else:
        out["version"] = m.group(1).strip()
    m2 = re.search(r"^VERSION_DATE\s*=\s*[\"']([^\"']*)[\"']", text or "", re.M)
    if not m2:
        out["problems"].append("app/qingying_web.py 缺少 VERSION_DATE 定义")
    else:
        out["date"] = m2.group(1).strip()
    if out["version"] is not None and not VERSION_RE.match(out["version"]):
        out["problems"].append("app/qingying_web.py VERSION 格式错误：%r（应为 1.30 / 1.30.1）" % out["version"])
    if out["date"] is not None and not _valid_date(out["date"]):
        out["problems"].append("app/qingying_web.py VERSION_DATE 格式错误：%r（应为 YYYY-MM-DD 的真实日期）" % out["date"])
    return out


def _parse_manifest(text):
    out = {"version": None, "date": None, "problems": []}
    if text is None:
        out["problems"].append("version.json 不存在")
        return out
    try:
        d = json.loads(text)
    except ValueError as e:
        out["problems"].append("version.json 不是合法 JSON：%s" % e)
        return out
    if not isinstance(d, dict):
        out["problems"].append("version.json 顶层不是对象")
        return out
    out["version"] = str(d.get("version") or "").strip()
    out["date"] = str(d.get("date") or "").strip()
    if not out["version"]:
        out["problems"].append("version.json 缺少 version")
    elif not VERSION_RE.match(out["version"]):
        out["problems"].append("version.json version 格式错误：%r" % out["version"])
    if not out["date"]:
        out["problems"].append("version.json 缺少 date")
    elif not _valid_date(out["date"]):
        out["problems"].append("version.json date 格式错误：%r（应为 YYYY-MM-DD 的真实日期）" % out["date"])
    return out


def _parse_readme(text):
    out = {"version": None, "problems": []}
    if text is None:
        out["problems"].append("README.md 不存在")
        return out
    hits = README_BADGE_RE.findall(text)
    if not hits:
        out["problems"].append("README.md 未找到可识别的版本徽章（期望形如 badge/version-v1.30-…）")
        return out
    if len(set(hits)) != 1:
        out["problems"].append("README.md 版本徽章不唯一：%s" % ", ".join(sorted(set(hits))))
        return out
    out["version"] = hits[0]
    return out


def _parse_changelog(repo, source, index_html):
    out = {"version": None, "where": None, "problems": []}
    md = git_show(repo, source, "CHANGELOG.md")
    if md is not None:
        for line in md.splitlines():
            m = re.match(r"^#{1,4}\s*(?:\[v?(\d+\.\d+(?:\.\d+)?)\]?|v?(\d+\.\d+(?:\.\d+)?))", line.strip())
            if m:
                out["version"] = m.group(1) or m.group(2)
                out["where"] = "CHANGELOG.md"
                return out
        out["problems"].append("CHANGELOG.md 顶部找不到版本标题（形如 ## v1.30）")
        return out
    if index_html is None:
        out["problems"].append("既没有 CHANGELOG.md，也没有 app/static/index.html，无法读取更新日志版本")
        return out
    a = ABOUT_VER_RE.search(index_html)
    b = LOGV_FIRST_RE.search(index_html)
    if not a:
        out["problems"].append("app/static/index.html 找不到关于面板版本号（id=\"aboutVer\"）")
    if not b:
        out["problems"].append("app/static/index.html 找不到更新日志首条（class=\"logv-h\" <b>v…</b>）")
    if a and b:
        if a.group(1) != b.group(1):
            out["problems"].append("app/static/index.html 关于面板版本 %s 与更新日志首条 %s 不一致" % (a.group(1), b.group(1)))
            return out
        out["version"] = a.group(1)
        out["where"] = "app/static/index.html 关于面板"
    return out


def collect(repo, source):
    app_text = git_show(repo, source, "app/qingying_web.py")
    man_text = git_show(repo, source, "version.json")
    readme_text = git_show(repo, source, "README.md")
    html_text = git_show(repo, source, "app/static/index.html")
    res = {"source": source, "sources": {}, "problems": [], "structural_problems": []}
    app = _parse_app(app_text)
    if app_text is None:
        app["problems"].append("app/qingying_web.py 不存在")
    man = _parse_manifest(man_text)
    readme = _parse_readme(readme_text)
    chlog = _parse_changelog(repo, source, html_text)
    res["sources"] = {
        "app/qingying_web.py": {"version": app["version"], "date": app["date"]},
        "version.json": {"version": man["version"], "date": man["date"]},
        "README.md": {"version": readme["version"]},
        "changelog": {"where": chlog.get("where"), "version": chlog["version"]},
    }
    res["structural_problems"] = app["problems"] + man["problems"] + readme["problems"] + chlog["problems"]
    return res


def check(repo, source, expect=None, strict=None):
    """strict=None → 有 expect 就严格；显式 False 可强制开发模式。返回结果 dict（ok / problems）。"""
    if strict is None:
        strict = bool(expect)
    res = collect(repo, source)
    problems = list(res["structural_problems"])
    s = res["sources"]
    av, ad = s["app/qingying_web.py"]["version"], s["app/qingying_web.py"]["date"]
    mv, md = s["version.json"]["version"], s["version.json"]["date"]
    rv = s["README.md"]["version"]
    cv = s["changelog"]["version"]

    # 跨来源一致性（正式发布必须全等；开发模式只记录在 info，不判失败）
    cross = []
    if av and mv and av != mv:
        cross.append("app/qingying_web.py VERSION=%s ≠ version.json version=%s" % (av, mv))
    if ad and md and ad != md:
        cross.append("app/qingying_web.py VERSION_DATE=%s ≠ version.json date=%s" % (ad, md))
    if rv and mv and rv != mv:
        cross.append("README.md 版本徽章=%s ≠ version.json version=%s" % (rv, mv))
    if cv and mv and cv != mv:
        cross.append("更新日志版本=%s ≠ version.json version=%s" % (cv, mv))

    if strict:
        if not expect:
            problems.append("严格模式必须给出目标版本（--version）")
        else:
            table = [
                ("app/qingying_web.py", "VERSION", av),
                ("version.json", "version", mv),
                ("README.md", "version 徽章", rv),
                ("更新日志（%s）" % (res["sources"]["changelog"].get("where") or "?"), "版本条目", cv),
            ]
            for label, field, val in table:
                if val is None:
                    continue    # 结构性缺失已在 problems 里
                if val != expect:
                    problems.append("%s 的 %s=%s，与目标版本 %s 不一致" % (label, field, val, expect))
            problems.extend(cross)
    res["cross_issues"] = cross
    res["problems"] = problems
    res["strict"] = strict
    res["expect"] = expect
    res["ok"] = (not problems)
    return res


def render(res):
    s = res["sources"]
    lines = ["来源提交 %s（%s 模式）" % (res["source"][:12], "正式发布检查，目标 %s" % res["expect"] if res["strict"] else "开发检查")]
    lines.append("  %-28s version=%-8s date=%s" % ("app/qingying_web.py", s["app/qingying_web.py"]["version"] or "-",
                                                    s["app/qingying_web.py"]["date"] or "-"))
    lines.append("  %-28s version=%-8s date=%s" % ("version.json", s["version.json"]["version"] or "-",
                                                    s["version.json"]["date"] or "-"))
    lines.append("  %-28s version=%s" % ("README.md", s["README.md"]["version"] or "-"))
    lines.append("  %-28s version=%s（%s）" % ("changelog", s["changelog"]["version"] or "-",
                                               s["changelog"]["where"] or "-"))
    if res["cross_issues"]:
        lines.append("  开发期差异：" if not res["strict"] else "  一致性差异：")
        for c in res["cross_issues"]:
            lines.append("    - " + c)
    if res["problems"]:
        lines.append("  问题（%d）：" % len(res["problems"]))
        for p in res["problems"]:
            lines.append("    ✗ " + p)
        lines.append("  结论：失败")
    else:
        lines.append("  结论：通过" + ("" if res["strict"] else "（开发检查只校验结构；带 --version 才要求全部一致）"))
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(prog="version_check.py", description="版本一致性校验（读取指定提交，不读工作区）")
    p.add_argument("--repo", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    p.add_argument("--source", default="HEAD", help="要检查的提交（默认 HEAD）")
    p.add_argument("--version", dest="expect", default=None, help="目标版本：给出即进入正式发布严格模式")
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if a.expect and not VERSION_RE.match(a.expect):
        print("错误：--version 必须是 1.30 这种格式：%r" % a.expect, file=sys.stderr)
        return 1
    res = check(a.repo, a.source, expect=a.expect)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(render(res))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
