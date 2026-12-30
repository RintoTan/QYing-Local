#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-11-A 更新器协议测试（macOS 可执行部分）

层次声明（务必区分，勿混用结论）：
  A. C# 源码静态检查：本文件 TestStaticChecks，只检查 launcher/QYingLocal.cs 文本结构/关键字。
  B. Python 等价模型测试：本文件其余用例。Model* 是对 QyJson / QyUrl / QyManifest / QyHttp /
     ResolveManifest / DownloadAsset / 补丁降级流程的 Python 等价实现，使用内存假传输与本机临时文件，
     不联网、不访问真实 GitHub/Gitee。
  C. C# 真实运行测试：scripts/tests/QyUpdaterTests.cs（调用真实 QyJson/QyUrl/QyManifest），需 Windows csc 编译运行。
  D. Windows 编译测试：launcher/build.ps1，需 Windows。
  E. Windows 实机更新测试：需 Windows 与真实发布资产。

本文件通过 ≠ C# 可编译 ≠ Windows 实机通过。
"""
import base64
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from urllib.parse import urlsplit, urljoin

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CS = os.path.join(ROOT, "launcher", "QYingLocal.cs")
FIXTURES = os.path.join(HERE, "fixtures", "updater", "cases.json")

MANIFEST_HOSTS = {"raw.githubusercontent.com", "api.github.com", "gitee.com"}
ASSET_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com", "gitee.com"}
MAX_REDIRECTS = 3


class ModelError(Exception):
    pass


# ============================================================ B1. QyJson 的 Python 等价模型
class _P:
    def __init__(self, s):
        self.s = s
        self.i = 0
        self.depth = 0

    def ws(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\n\r":
            self.i += 1

    def root(self):
        self.ws()
        v = self.value()
        self.ws()
        if self.i != len(self.s):
            raise ModelError("JSON 末尾存在多余内容（位置 %d）" % self.i)
        return v

    def value(self):
        if self.i >= len(self.s):
            raise ModelError("JSON 意外结束")
        c = self.s[self.i]
        if c == "{":
            return self.obj()
        if c == "[":
            return self.arr()
        if c == '"':
            return self.string()
        if c == "t":
            return self.lit("true", True)
        if c == "f":
            return self.lit("false", False)
        if c == "n":
            return self.lit("null", None)
        if c == "-" or c.isdigit():
            return self.num()
        raise ModelError("JSON 出现非法字符 '%s'（位置 %d）" % (c, self.i))

    def lit(self, lit, val):
        if self.s[self.i:self.i + len(lit)] != lit:
            raise ModelError("非法字面量（位置 %d）" % self.i)
        self.i += len(lit)
        return val

    def obj(self):
        self.depth += 1
        if self.depth > 32:
            raise ModelError("JSON 嵌套层级过深")
        d = {}
        self.i += 1
        self.ws()
        if self.i < len(self.s) and self.s[self.i] == "}":
            self.i += 1
            self.depth -= 1
            return d
        while True:
            self.ws()
            if self.i >= len(self.s) or self.s[self.i] != '"':
                raise ModelError("对象的键必须是字符串（位置 %d）" % self.i)
            k = self.string()
            if k in d:
                raise ModelError("JSON 存在重复的键: " + k)
            self.ws()
            if self.i >= len(self.s) or self.s[self.i] != ":":
                raise ModelError("键后缺少冒号（位置 %d）" % self.i)
            self.i += 1
            self.ws()
            d[k] = self.value()
            self.ws()
            if self.i >= len(self.s):
                raise ModelError("JSON 对象未闭合")
            c = self.s[self.i]
            if c == ",":
                self.i += 1
                continue
            if c == "}":
                self.i += 1
                self.depth -= 1
                return d
            raise ModelError("JSON 对象中出现意外字符（位置 %d）" % self.i)

    def arr(self):
        self.depth += 1
        if self.depth > 32:
            raise ModelError("JSON 嵌套层级过深")
        a = []
        self.i += 1
        self.ws()
        if self.i < len(self.s) and self.s[self.i] == "]":
            self.i += 1
            self.depth -= 1
            return a
        while True:
            self.ws()
            a.append(self.value())
            self.ws()
            if self.i >= len(self.s):
                raise ModelError("JSON 数组未闭合")
            c = self.s[self.i]
            if c == ",":
                self.i += 1
                continue
            if c == "]":
                self.i += 1
                self.depth -= 1
                return a
            raise ModelError("JSON 数组中出现意外字符（位置 %d）" % self.i)

    def hex4(self):
        if self.i + 4 > len(self.s):
            raise ModelError("\\u 转义不完整")
        h = self.s[self.i:self.i + 4]
        for ch in h:
            if ch not in "0123456789abcdefABCDEF":
                raise ModelError("\\u 转义包含非法十六进制字符")
        self.i += 4
        return int(h, 16)

    def string(self):
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s):
                raise ModelError("JSON 字符串未闭合")
            c = self.s[self.i]
            self.i += 1
            if c == '"':
                return "".join(out)
            if ord(c) < 0x20:
                raise ModelError("字符串中包含未转义的控制字符")
            if c != "\\":
                out.append(c)
                continue
            if self.i >= len(self.s):
                raise ModelError("字符串转义不完整")
            e = self.s[self.i]
            self.i += 1
            m = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
            if e in m:
                out.append(m[e])
            elif e == "u":
                cp = self.hex4()
                if 0xD800 <= cp <= 0xDBFF:
                    if self.s[self.i:self.i + 2] != "\\u":
                        raise ModelError("字符串中存在未配对的高位代理项")
                    self.i += 2
                    lo = self.hex4()
                    if not (0xDC00 <= lo <= 0xDFFF):
                        raise ModelError("字符串中存在非法代理项对")
                    out.append(chr(0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00)))
                elif 0xDC00 <= cp <= 0xDFFF:
                    raise ModelError("字符串中存在孤立的低位代理项")
                else:
                    out.append(chr(cp))
            else:
                raise ModelError("字符串中存在非法转义")

    def num(self):
        start = self.i
        if self.s[self.i] == "-":
            self.i += 1
        if self.i >= len(self.s):
            raise ModelError("数字不完整")
        if self.s[self.i] == "0":
            self.i += 1
            if self.i < len(self.s) and self.s[self.i].isdigit():
                raise ModelError("数字存在前导零")
        elif self.s[self.i].isdigit():
            while self.i < len(self.s) and self.s[self.i].isdigit():
                self.i += 1
        else:
            raise ModelError("非法数字")
        is_float = False
        if self.i < len(self.s) and self.s[self.i] == ".":
            is_float = True
            self.i += 1
            ds = self.i
            while self.i < len(self.s) and self.s[self.i].isdigit():
                self.i += 1
            if self.i == ds:
                raise ModelError("小数点后缺少数字")
        if self.i < len(self.s) and self.s[self.i] in "eE":
            is_float = True
            self.i += 1
            if self.i < len(self.s) and self.s[self.i] in "+-":
                self.i += 1
            ds = self.i
            while self.i < len(self.s) and self.s[self.i].isdigit():
                self.i += 1
            if self.i == ds:
                raise ModelError("指数部分缺少数字")
        tok = self.s[start:self.i]
        if not is_float:
            iv = int(tok)
            if iv < -(2 ** 63) or iv > 2 ** 63 - 1:
                raise ModelError("整数超出可表示范围: " + tok)
            return iv
        fv = float(tok)
        if fv != fv or fv in (float("inf"), float("-inf")):
            raise ModelError("数字超出范围: " + tok)
        return fv


def model_parse(text):
    if text is None:
        raise ModelError("内容为空")
    if len(text) > 4 * 1024 * 1024:
        raise ModelError("JSON 内容过长")
    if text.startswith("\ufeff"):
        text = text[1:]
    return _P(text).root()


def model_optlong(d, key):
    if d is None or key not in d:
        return False, 0
    v = d[key]
    if isinstance(v, bool) or not isinstance(v, int):
        raise ModelError("字段 %s 必须是整数" % key)
    return True, v


def model_getstr(d, key):
    if not isinstance(d, dict):
        raise ModelError("对象为空")
    if key not in d:
        raise ModelError("缺少字段: " + key)
    v = d[key]
    if not isinstance(v, str):
        raise ModelError("字段 %s 必须是字符串" % key)
    return v


def model_optstr(d, key):
    if not isinstance(d, dict) or key not in d:
        return None
    v = d[key]
    if not isinstance(v, str):
        raise ModelError("字段 %s 必须是字符串" % key)
    return v


def model_optarr(d, key):
    if d is None or key not in d:
        return None
    v = d[key]
    if not isinstance(v, list):
        raise ModelError("字段 %s 必须是数组" % key)
    return v


def model_getbool(d, key):
    if key not in d:
        raise ModelError("缺少字段: " + key)
    v = d[key]
    if not isinstance(v, bool):
        raise ModelError("字段 %s 必须是布尔值" % key)
    return v


# ============================================================ B2. QyUrl 的 Python 等价模型
def model_validate_url(url, kind):
    def err(msg):
        raise ModelError(msg)
    if not url:
        err("URL 为空")
    if len(url) > 2048:
        err("URL 过长")
    for c in url:
        if ord(c) <= 32 or c in "\\\x7f":
            err("URL 包含空白、控制字符或反斜杠")
    p = urlsplit(url)
    if not p.scheme:
        err("URL 不是绝对地址")
    if p.scheme != "https":
        err("只允许 https 协议（实际为 %s）" % p.scheme)
    if not p.netloc:
        err("URL 不是绝对地址")
    if "@" in p.netloc:
        err("URL 不允许携带用户信息")
    try:
        port = p.port
    except ValueError:
        err("URL 端口非法")
    if port is not None and port != 443:
        err("URL 不允许使用非标准端口（%d）" % port)
    host = (p.hostname or "").lower()
    allow = MANIFEST_HOSTS if kind == "manifest" else ASSET_HOSTS
    if host not in allow:
        err("URL 主机不在允许列表: " + host)
    path = p.path or ""
    if "/../" in path or path.endswith("/.."):
        err("URL 路径包含上级目录跳转")
    return url


def model_validate_redirect(current, location, kind, redirects):
    if redirects >= MAX_REDIRECTS:
        raise ModelError("重定向次数超过 %d 次" % MAX_REDIRECTS)
    if not location:
        raise ModelError("重定向缺少 Location")
    nxt = urljoin(current, location)
    try:
        model_validate_url(nxt, kind)
    except ModelError as e:
        raise ModelError("重定向目标被拒绝: %s" % e)
    return nxt


# ============================================================ B3. QyManifest 的 Python 等价模型
def model_valid_version(s):
    if not isinstance(s, str) or not s or len(s) > 24:
        return False
    parts = s.split(".")
    if not (2 <= len(parts) <= 4):
        return False
    for p in parts:
        if not p or len(p) > 5 or not p.isdigit():
            return False
        if len(p) > 1 and p[0] == "0":
            return False
    return True


def model_valid_sha(s):
    return isinstance(s, str) and len(s) == 64 and all(c in "0123456789abcdefABCDEF" for c in s)


def _read_asset(obj, label, require_size):
    url = model_getstr(obj, "url")
    if not url:
        raise ModelError(label + ".url 为空")
    try:
        model_validate_url(url, "asset")
    except ModelError as e:
        raise ModelError("%s.url 不合法: %s" % (label, e))
    alt = model_optstr(obj, "url_gitee")
    alt = alt if alt else None
    if alt:
        try:
            model_validate_url(alt, "asset")
        except ModelError as e:
            raise ModelError("%s.url_gitee 不合法: %s" % (label, e))
    sha = model_getstr(obj, "sha256")
    if not model_valid_sha(sha):
        raise ModelError(label + ".sha256 不是 64 位十六进制")
    has, size = model_optlong(obj, "size")
    if has:
        if size <= 0:
            raise ModelError(label + ".size 必须是正整数")
    else:
        if require_size:
            raise ModelError(label + ".size 缺失")
        size = 0
    return {"url": url, "url_gitee": alt, "sha256": sha.lower(), "size": size}


def model_validate_manifest(root):
    if not isinstance(root, dict):
        raise ModelError("清单顶层必须是 JSON 对象")
    ver = model_getstr(root, "version")
    if not model_valid_version(ver):
        raise ModelError("清单 version 缺失或格式非法")
    model_optstr(root, "date")
    model_optstr(root, "notes")
    if "require_full" in root and not isinstance(root["require_full"], bool):
        raise ModelError("字段 require_full 必须是布尔值")
    if "zip" not in root:
        raise ModelError("缺少字段: zip")
    if not isinstance(root["zip"], dict):
        raise ModelError("字段 zip 必须是对象")
    z = _read_asset(root["zip"], "zip", True)
    patches = []
    arr = model_optarr(root, "patches")
    if arr is not None:
        for i, it in enumerate(arr):
            if not isinstance(it, dict):
                raise ModelError("patches[%d] 必须是对象" % i)
            frm = model_getstr(it, "from")
            if not model_valid_version(frm):
                raise ModelError("patches[%d].from 格式非法" % i)
            patches.append({"from": frm, "asset": _read_asset(it, "patches[%d]" % i, False)})
        seen = set()
        for p in patches:
            if p["from"] in seen:
                raise ModelError("patches 中存在重复的 from: " + p["from"])
            seen.add(p["from"])
    top = None
    if "patch" in root:
        if not isinstance(root["patch"], dict):
            raise ModelError("字段 patch 必须是对象")
        frm = model_getstr(root["patch"], "from")
        if not model_valid_version(frm):
            raise ModelError("patch.from 格式非法")
        top = {"from": frm, "asset": _read_asset(root["patch"], "patch", False)}
    return {"version": ver, "zip": z, "patches": patches, "top_patch": top}


def model_find_patch(info, cur):
    for p in info["patches"]:
        if p["from"] == cur:
            return p
    if info["top_patch"] and info["top_patch"]["from"] == cur:
        return info["top_patch"]
    return None


def model_decode_gitee(body):
    try:
        env = model_parse(body)
    except ModelError as e:
        raise ModelError("Gitee API 返回不是合法 JSON: %s" % e)
    if not isinstance(env, dict):
        raise ModelError("Gitee API 返回结构异常")
    try:
        enc = model_optstr(env, "encoding") or ""
        content = model_getstr(env, "content")
    except ModelError as e:
        raise ModelError("Gitee API 响应缺少 content: %s" % e)
    if enc.lower() != "base64":
        raise ModelError("Gitee API encoding 不是 base64")
    clean = "".join(c for c in content if c not in "\n\r \t")
    try:
        raw = base64.b64decode(clean, validate=True)
    except Exception:
        raise ModelError("Gitee API content 不是合法 base64")
    if len(raw) > 2 * 1024 * 1024:
        raise ModelError("Gitee 清单超过大小上限")
    t = raw.decode("utf-8", "replace")
    return t[1:] if t.startswith("\ufeff") else t


# ============================================================ B4. 协议流程的 Python 等价模型
class Resp(object):
    def __init__(self, status=200, headers=None, body=b"", fail=False):
        self.status = status
        self.headers = headers or {}
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.fail = fail


class FakeNet(object):
    """内存假传输：routes[url] = Resp，记录访问顺序。"""
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.log = []

    def get(self, url):
        self.log.append(url)
        r = self.routes.get(url)
        if r is None:
            return Resp(fail=True)
        if callable(r):
            return r(url)
        return r


class ModelHttp(object):
    @staticmethod
    def get_string(net, url, kind, max_bytes=2 * 1024 * 1024):
        cur = url
        try:
            model_validate_url(cur, kind)
        except ModelError as e:
            return None, "unsafe", str(e)
        for redirects in range(0, MAX_REDIRECTS + 1):
            r = net.get(cur)
            if r.fail:
                return None, "network", "网络错误: 模拟失败"
            if r.status in (301, 302, 303, 307, 308):
                loc = r.headers.get("Location", "")
                if redirects >= MAX_REDIRECTS:
                    return None, "redirect", "重定向次数超过 %d 次" % MAX_REDIRECTS
                try:
                    cur = model_validate_redirect(cur, loc, kind, redirects)
                except ModelError as e:
                    s = str(e)
                    return None, ("redirect" if s.startswith("重定向次数超过") else "unsafe"), s
                continue
            if r.status != 200:
                return None, "http", "HTTP %d（%s）" % (r.status, urlsplit(cur).hostname)
            if len(r.body) > max_bytes:
                return None, "toolarge", "响应内容超过大小上限"
            t = r.body.decode("utf-8", "replace")
            return (t[1:] if t.startswith("\ufeff") else t), "ok", ""
        return None, "redirect", "重定向次数超过 %d 次" % MAX_REDIRECTS


STATUS_OK, STATUS_NET, STATUS_HTTP, STATUS_SIZE, STATUS_SHA, STATUS_SEC, STATUS_IO = (
    "ok", "network", "http", "size", "sha", "security", "io")


def model_download(net, url, kind, dest, size, sha, chunk=64 * 1024):
    """对应 QyHttp.Download：.part 暂存 → size/sha 校验 → 改名；任何失败清理 .part。"""
    part = dest + ".part"
    if os.path.exists(part):
        os.remove(part)
    cur = url
    try:
        model_validate_url(cur, kind)
    except ModelError:
        return STATUS_SEC, "url 不安全"
    resp = None
    for redirects in range(0, MAX_REDIRECTS + 1):
        r = net.get(cur)
        if r.fail:
            return STATUS_NET, "网络错误"
        if r.status in (301, 302, 303, 307, 308):
            if redirects >= MAX_REDIRECTS:
                return STATUS_SEC, "重定向次数超过限制"
            try:
                cur = model_validate_redirect(cur, r.headers.get("Location", ""), kind, redirects)
            except ModelError as e:
                return STATUS_SEC, str(e)
            continue
        if r.status != 200:
            return STATUS_HTTP, "HTTP %d" % r.status
        resp = r
        break
    if resp is None:
        return STATUS_SEC, "重定向次数超过限制"
    try:
        with open(part, "wb") as f:
            got = 0
            for i in range(0, len(resp.body), chunk):
                piece = resp.body[i:i + chunk]
                got += len(piece)
                if size > 0 and got > size:
                    f.close()
                    os.remove(part)
                    return STATUS_SIZE, "下载内容超过清单声明的 size"
                f.write(piece)
    except OSError as e:
        if os.path.exists(part):
            os.remove(part)
        return STATUS_NET, "下载中断: %s" % e
    try:
        length = os.path.getsize(part)
        if size > 0 and length != size:
            os.remove(part)
            return STATUS_SIZE, "文件大小不一致"
        if not sha or len(sha) != 64:
            os.remove(part)
            return STATUS_SHA, "缺少有效 sha256"
        with open(part, "rb") as _f:
            h = hashlib.sha256(_f.read()).hexdigest()
        if h != sha.lower():
            os.remove(part)
            return STATUS_SHA, "sha256 不一致"
        if os.path.exists(dest):
            os.remove(dest)
        os.replace(part, dest)
        return STATUS_OK, ""
    except OSError as e:
        if os.path.exists(part):
            os.remove(part)
        return STATUS_IO, "保存失败: %s" % e


def model_download_asset(net, asset, dest):
    st, err = model_download(net, asset["url"], "asset", dest, asset["size"], asset["sha256"])
    if st == STATUS_OK:
        return st, err, False
    if st in (STATUS_SIZE, STATUS_SHA, STATUS_SEC):
        return st, err, False
    if not asset.get("url_gitee"):
        return st, err, False
    st2, err2 = model_download(net, asset["url_gitee"], "asset", dest, asset["size"], asset["sha256"])
    return st2, err2, True


SOURCES = [
    ("github-raw", "https://raw.githubusercontent.com/RintoTan/QYing-Local/refs/heads/main/version.json", None, False),
    ("github-api", "https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json", "application/vnd.github.raw", False),
    ("gitee-raw", "https://gitee.com/rinto-tan/qying-local/raw/main/version.json", None, False),
    ("gitee-api", "https://gitee.com/api/v5/repos/rinto-tan/qying-local/contents/version.json?ref=main", None, True),
]


def model_try_source(net, src):
    name, url, accept, envelope = src
    body, st, err = ModelHttp.get_string(net, url, "manifest")
    if body is None:
        return None, "unsafe" if st in ("unsafe", "redirect") else st, err or "请求失败（%s）" % st
    try:
        text = model_decode_gitee(body) if envelope else body
        root = model_parse(text)
        info = model_validate_manifest(root)
    except ModelError as e:
        return None, "bad", str(e)
    info["source"] = name
    return info, "ok", ""


def model_resolve_manifest(net, cur, sources=None):
    sources = sources or SOURCES
    best = None
    errs = []
    for src in sources:
        info, st, err = model_try_source(net, src)
        if info is None:
            if st == "unsafe":
                return None, "重定向安全校验失败（%s）" % err, ("fatal", src[0])
            errs.append("%s: %s" % (src[0], err))
            continue
        if best is None or _ver(info["version"]) > _ver(best["version"]):
            best = info
        if _ver(info["version"]) > _ver(cur):
            return info, "", ("ok", src[0])
    return best, "；".join(errs), ("none" if best is None else "stale", None)


def _ver(s):
    out = []
    for p in (s or "").split("."):
        try:
            out.append(int(p))
        except ValueError:
            out.append(0)
    return tuple(out)


def model_patch_download_decision(status):
    """补丁下载失败分类：security/integrity 终止；其他下载失败允许回退完整包。"""
    if status == STATUS_SEC:
        return "abort"
    if status in (STATUS_SIZE, STATUS_SHA):
        return "abort"
    if status != STATUS_OK:
        return "fallback_full"
    return "continue"


def model_patch_apply_decision(applied, rollback_verified):
    if applied:
        return "continue"
    return "fallback_full" if rollback_verified else "abort"


def model_patch_selfcheck_decision(healthy):
    return "continue" if healthy else "abort"


def _is_allowed(rel):
    rel = rel.replace("\\", "/")
    if not rel or rel.startswith("/"):
        return False
    if any(seg in ("..", ".") for seg in rel.split("/")):
        return False
    if rel.lower() == "qyinglocal.exe":
        return True
    allow_files = {x.lower() for x in ("qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat")}
    allow_dirs = ("static/", "extension/", "tools/", "vendor-media-parser/")
    low = rel.lower()
    if low not in allow_files and not any(low.startswith(d) for d in allow_dirs):
        return False
    deny = ("vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
            "vendor-media-parser/cookies.txt", "__pycache__/", ".env")
    return not any(b in low for b in deny)


def _sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            b = f.read(65536)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def model_verify_patch_rollback(base, stage):
    """对应 C# VerifyPatchRollback：仅校验白名单路径；备份存在须逐一相等，新增文件须已移除。"""
    if not os.path.isdir(stage):
        return False
    n = 0
    for dirpath, _dirs, files in os.walk(stage):
        for fn in files:
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, stage).replace("\\", "/")
            if rel.lower() == "patch.json":
                continue
            if not _is_allowed(rel):
                continue
            dst = os.path.join(base, rel)
            bak = os.path.join(base, "update", "backup", rel)
            if os.path.exists(bak):
                if not os.path.exists(dst) or _sha_file(dst) != _sha_file(bak):
                    return False
            else:
                if os.path.exists(dst):
                    os.remove(dst)
                if os.path.exists(dst):
                    return False
            n += 1
    if n == 0:
        return False
    staged = os.path.join(base, "update", "QYingLocal.new.exe")
    if os.path.exists(staged):
        os.remove(staged)
    return True


# ============================================================ 测试用例

def _get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _mk_manifest(version="1.30", zip_url="https://github.com/RintoTan/QYing-Local/releases/download/v1.30/win.zip",
                 zip_alt="https://gitee.com/rinto-tan/qying-local/releases/download/v1.30/win.zip",
                 size=100, sha=None, patches=None):
    sha = sha or ("a" * 64)
    m = {"version": version, "date": "2026-12-31", "notes": "t", "patches": patches or [], "require_full": True,
         "zip": {"url": zip_url, "size": size, "sha256": sha}}
    if zip_alt:
        m["zip"]["url_gitee"] = zip_alt
    return m


class TestFixturesEquivalence(unittest.TestCase):
    """B：Python 等价模型执行与 C# 测试共用的夹具（不连接网络）。"""

    @classmethod
    def setUpClass(cls):
        with open(FIXTURES, encoding="utf-8") as f:
            cls.cases = json.load(f)

    def test_json_cases(self):
        for c in self.cases["json_cases"]:
            with self.subTest(case=c["id"]):
                if c["parse"] == "error":
                    with self.assertRaises(ModelError) as cm:
                        model_parse(c["input"])
                    self.assertIn(c.get("contains", ""), str(cm.exception))
                else:
                    val = model_parse(c["input"])
                    for ch in c.get("checks", []):
                        got = _get_path(val, ch["path"])
                        t = ch["type"]
                        if t == "str":
                            self.assertIsInstance(got, str)
                            self.assertEqual(got, ch["value"])
                        elif t == "long":
                            self.assertIsInstance(got, int)
                            self.assertEqual(got, ch["value"])
                        elif t == "bool":
                            self.assertIs(got, ch["value"])
                        elif t == "null":
                            self.assertIsNone(got)
                        elif t == "arr":
                            self.assertIsInstance(got, list)
                        elif t == "obj":
                            self.assertIsInstance(got, dict)

    def test_accessor_cases(self):
        for c in self.cases["accessor_cases"]:
            with self.subTest(case=c["id"]):
                op, key, expect = c["op"], c["key"], c["expect"]
                if op == "parse":
                    with self.assertRaises(ModelError) as cm:
                        model_parse(c["input"])
                    self.assertIn(c.get("contains", ""), str(cm.exception))
                    continue
                root = model_parse(c["input"])
                if expect == "error":
                    with self.assertRaises(ModelError) as cm:
                        if op == "getstr":
                            model_getstr(root, key)
                        elif op in ("getlong", "optlong"):
                            model_optlong(root, key)
                        elif op == "getbool":
                            model_getbool(root, key)
                        elif op == "getobj":
                            if key not in root:
                                raise ModelError("缺少字段: " + key)
                            if not isinstance(root[key], dict):
                                raise ModelError("字段 %s 必须是对象" % key)
                        elif op == "optobj":
                            if key in root and not isinstance(root[key], dict):
                                raise ModelError("字段 %s 必须是对象" % key)
                        elif op == "optarr":
                            model_optarr(root, key)
                    self.assertIn(c.get("contains", ""), str(cm.exception))
                elif expect == "missing":
                    has, _ = model_optlong(root, key)
                    self.assertFalse(has)
                elif expect == "null":
                    self.assertIsNone(root.get(key))
                else:
                    if op == "getlong":
                        has, v = model_optlong(root, key)
                        self.assertTrue(has)
                        self.assertEqual(v, c["value"])
                    elif op == "optlong":
                        has, v = model_optlong(root, key)
                        self.assertTrue(has)
                        self.assertEqual(v, c["value"])
                    elif op == "getstr":
                        self.assertEqual(model_getstr(root, key), c["value"])

    def test_url_cases(self):
        for c in self.cases["url_cases"]:
            with self.subTest(case=c["id"]):
                if c["expect"] == "ok":
                    model_validate_url(c["url"], c["kind"])
                else:
                    with self.assertRaises(ModelError) as cm:
                        model_validate_url(c["url"], c["kind"])
                    self.assertIn(c.get("contains", ""), str(cm.exception))

    def test_redirect_cases(self):
        for c in self.cases["redirect_cases"]:
            with self.subTest(case=c["id"]):
                if c["expect"] == "ok":
                    nxt = model_validate_redirect(c["current"], c["location"], c["kind"], c["redirects"])
                    if c.get("next_host"):
                        self.assertEqual(urlsplit(nxt).hostname, c["next_host"])
                else:
                    with self.assertRaises(ModelError) as cm:
                        model_validate_redirect(c["current"], c["location"], c["kind"], c["redirects"])
                    self.assertIn(c.get("contains", ""), str(cm.exception))

    def test_manifest_cases(self):
        for c in self.cases["manifest_cases"]:
            with self.subTest(case=c["id"]):
                root = model_parse(c["input"])
                if c["expect"] == "error":
                    with self.assertRaises(ModelError) as cm:
                        model_validate_manifest(root)
                    self.assertIn(c.get("contains", ""), str(cm.exception))
                    continue
                info = model_validate_manifest(root)
                if "version" in c:
                    self.assertEqual(info["version"], c["version"])
                if "zip_sha" in c:
                    self.assertEqual(info["zip"]["sha256"], c["zip_sha"])
                if "zip_size" in c:
                    self.assertEqual(info["zip"]["size"], c["zip_size"])
                if "patch_count" in c:
                    self.assertEqual(len(info["patches"]), c["patch_count"])
                if "patch_from" in c:
                    p = model_find_patch(info, c["patch_from"])
                    self.assertIsNotNone(p)
                    if "patch_sha" in c:
                        self.assertEqual(p["asset"]["sha256"], c["patch_sha"])
                if "patch_missing" in c:
                    self.assertIsNone(model_find_patch(info, c["patch_missing"]))

    def test_envelope_cases(self):
        for c in self.cases["envelope_cases"]:
            with self.subTest(case=c["id"]):
                if c["expect"] == "error":
                    with self.assertRaises(ModelError) as cm:
                        model_decode_gitee(c["input"])
                    self.assertIn(c.get("contains", ""), str(cm.exception))
                else:
                    text = model_decode_gitee(c["input"])
                    info = model_validate_manifest(model_parse(text))
                    self.assertEqual(info["version"], c["version"])


class TestRedirectAndFetchModel(unittest.TestCase):
    """B：受控重定向（关闭自动跳转 → 逐跳校验 → 最多 3 跳）。"""

    def test_three_redirects_ok(self):
        net = FakeNet({
            "https://github.com/a.zip": Resp(302, {"Location": "https://github.com/b.zip"}),
            "https://github.com/b.zip": Resp(302, {"Location": "https://objects.githubusercontent.com/c.zip"}),
            "https://objects.githubusercontent.com/c.zip": Resp(302, {"Location": "https://release-assets.githubusercontent.com/d.zip"}),
            "https://release-assets.githubusercontent.com/d.zip": Resp(200, body=b"ok"),
        })
        body, st, _ = ModelHttp.get_string(net, "https://github.com/a.zip", "asset")
        self.assertEqual(st, "ok")
        self.assertEqual(body, "ok")
        self.assertEqual(len(net.log), 4)

    def test_fourth_redirect_rejected(self):
        net = FakeNet({
            "https://github.com/a.zip": Resp(302, {"Location": "https://github.com/b.zip"}),
            "https://github.com/b.zip": Resp(302, {"Location": "https://github.com/c.zip"}),
            "https://github.com/c.zip": Resp(302, {"Location": "https://github.com/d.zip"}),
            "https://github.com/d.zip": Resp(302, {"Location": "https://github.com/e.zip"}),
            "https://github.com/e.zip": Resp(200, body=b"should-not-reach"),
        })
        body, st, err = ModelHttp.get_string(net, "https://github.com/a.zip", "asset")
        self.assertIsNone(body)
        self.assertEqual(st, "redirect")
        self.assertNotIn("https://github.com/e.zip", net.log)
        self.assertEqual(len(net.log), 4)

    def test_redirect_to_evil_rejected(self):
        net = FakeNet({"https://github.com/a.zip": Resp(302, {"Location": "https://evil.example/a.zip"})})
        body, st, err = ModelHttp.get_string(net, "https://github.com/a.zip", "asset")
        self.assertIsNone(body)
        self.assertEqual(st, "unsafe")
        self.assertNotIn("evil", "".join(net.log))

    def test_https_downgrade_rejected(self):
        net = FakeNet({"https://github.com/a.zip": Resp(302, {"Location": "http://github.com/a.zip"})})
        body, st, err = ModelHttp.get_string(net, "https://github.com/a.zip", "asset")
        self.assertIsNone(body)
        self.assertEqual(st, "unsafe")

    def test_initial_url_also_validated(self):
        net = FakeNet({"http://github.com/a.zip": Resp(200, body=b"x")})
        body, st, err = ModelHttp.get_string(net, "http://github.com/a.zip", "asset")
        self.assertIsNone(body)
        self.assertEqual(st, "unsafe")
        self.assertEqual(net.log, [])

    def test_manifest_fetch_uses_manifest_whitelist(self):
        net = FakeNet({"https://github.com/version.json": Resp(200, body=b"{}")})
        body, st, err = ModelHttp.get_string(net, "https://github.com/version.json", "manifest")
        self.assertIsNone(body)
        self.assertEqual(st, "unsafe")

    def test_http_error_status(self):
        net = FakeNet({"https://api.github.com/x": Resp(403, body=b"rate limited")})
        body, st, err = ModelHttp.get_string(net, "https://api.github.com/x", "manifest")
        self.assertIsNone(body)
        self.assertEqual(st, "http")


class TestManifestFallbackModel(unittest.TestCase):
    """B：清单来源顺序 GitHub raw → GitHub API → Gitee raw → Gitee API。"""

    def test_github_raw_preferred_when_newer(self):
        m = json.dumps(_mk_manifest(version="1.31")).encode()
        net = FakeNet({
            SOURCES[0][1]: Resp(200, body=m),
            SOURCES[1][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.32")).encode()),
            SOURCES[2][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.33")).encode()),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertEqual(src, "github-raw")
        self.assertEqual(info["version"], "1.31")
        self.assertEqual(len(net.log), 1)

    def test_stale_raw_falls_through_to_github_api(self):
        net = FakeNet({
            SOURCES[0][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.30")).encode()),
            SOURCES[1][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.31")).encode()),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertEqual(src, "github-api")
        self.assertEqual(info["version"], "1.31")
        self.assertEqual(net.log, [SOURCES[0][1], SOURCES[1][1]])

    def test_http_200_but_invalid_manifest_not_adopted(self):
        bad = json.dumps(_mk_manifest(zip_url="https://evil.example/x.zip")).encode()
        mid = json.dumps(_mk_manifest(version="1.31")).encode()
        net = FakeNet({
            SOURCES[0][1]: Resp(200, body=bad),
            SOURCES[1][1]: Resp(200, body=b"<html>oops</html>"),
            SOURCES[2][1]: Resp(200, body=mid),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertEqual(src, "gitee-raw")
        self.assertEqual(info["version"], "1.31")
        self.assertEqual(net.log, [SOURCES[0][1], SOURCES[1][1], SOURCES[2][1]])

    def test_gitee_api_envelope_last_resort(self):
        inner = json.dumps(_mk_manifest(version="1.31")).encode()
        env = json.dumps({"encoding": "base64", "content": base64.b64encode(inner).decode()}).encode()
        net = FakeNet({
            SOURCES[0][1]: Resp(500),
            SOURCES[1][1]: Resp(fail=True),
            SOURCES[2][1]: Resp(404),
            SOURCES[3][1]: Resp(200, body=env),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertEqual(src, "gitee-api")
        self.assertEqual(info["version"], "1.31")
        self.assertEqual(len(net.log), 4)

    def test_all_sources_invalid_returns_none(self):
        net = FakeNet({
            SOURCES[0][1]: Resp(500),
            SOURCES[1][1]: Resp(200, body=b"{}"),
            SOURCES[2][1]: Resp(200, body=b"not json"),
            SOURCES[3][1]: Resp(fail=True),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertIsNone(info)
        self.assertEqual(state, "none")
        self.assertIn("github-raw", errs)
        self.assertEqual(len(net.log), 4)

    def test_unsafe_redirect_aborts_without_trying_other_sources(self):
        net = FakeNet({SOURCES[0][1]: Resp(302, {"Location": "https://evil.example/version.json"})})
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertIsNone(info)
        self.assertEqual(state, "fatal")
        self.assertEqual(len(net.log), 1)

    def test_all_stale_returns_highest_stale(self):
        net = FakeNet({
            SOURCES[0][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.29")).encode()),
            SOURCES[1][1]: Resp(200, body=json.dumps(_mk_manifest(version="1.30")).encode()),
            SOURCES[2][1]: Resp(fail=True),
            SOURCES[3][1]: Resp(fail=True),
        })
        info, errs, (state, src) = model_resolve_manifest(net, "1.30")
        self.assertEqual(state, "stale")
        self.assertEqual(info["version"], "1.30")
        self.assertEqual(len(net.log), 4)


class TestAssetDownloadModel(unittest.TestCase):
    """B：资产下载 size + SHA256 校验、备用地址、临时文件清理。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_11a_asset_")
        self.dest = os.path.join(self.tmp, "asset.zip")
        self.data = b"payload-" * 1000
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.asset = {"url": "https://github.com/x/a.zip", "url_gitee": "https://gitee.com/x/a.zip",
                      "size": len(self.data), "sha256": self.sha}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _files(self):
        return sorted(os.listdir(self.tmp))

    def test_primary_ok(self):
        net = FakeNet({self.asset["url"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_OK)
        self.assertFalse(used_alt)
        with open(self.dest, "rb") as _f:
            self.assertEqual(_f.read(), self.data)
        self.assertEqual(self._files(), ["asset.zip"])

    def test_primary_network_error_then_alt_ok(self):
        net = FakeNet({self.asset["url"]: Resp(fail=True), self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_OK)
        self.assertTrue(used_alt)
        self.assertEqual(net.log, [self.asset["url"], self.asset["url_gitee"]])
        self.assertEqual(self._files(), ["asset.zip"])

    def test_primary_http_500_then_alt_ok(self):
        net = FakeNet({self.asset["url"]: Resp(500), self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_OK)
        self.assertTrue(used_alt)
        self.assertEqual(self._files(), ["asset.zip"])

    def test_primary_sha_mismatch_terminates_without_alt(self):
        bad = Resp(200, body=b"X" + self.data[1:])
        net = FakeNet({self.asset["url"]: bad, self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_SHA)
        self.assertFalse(used_alt)
        self.assertEqual(net.log, [self.asset["url"]])
        self.assertEqual(self._files(), [])

    def test_primary_size_mismatch_terminates_without_alt(self):
        net = FakeNet({self.asset["url"]: Resp(200, body=self.data + b"extra"),
                       self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_SIZE)
        self.assertFalse(used_alt)
        self.assertEqual(net.log, [self.asset["url"]])
        self.assertEqual(self._files(), [])

    def test_primary_short_body_is_size_mismatch_terminal(self):
        # 传输“正常结束”但字节数不足 → size 不匹配 → 立即终止，不换备用源（与 C# 行为一致）
        net = FakeNet({self.asset["url"]: Resp(200, body=self.data[:10]),
                       self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_SIZE)
        self.assertFalse(used_alt)
        self.assertEqual(net.log, [self.asset["url"]])
        self.assertEqual(self._files(), [])

    def test_alt_sha_mismatch_fails_and_cleans(self):
        net = FakeNet({self.asset["url"]: Resp(fail=True),
                       self.asset["url_gitee"]: Resp(200, body=b"Z" + self.data[1:])})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_SHA)
        self.assertTrue(used_alt)
        self.assertEqual(self._files(), [])

    def test_no_alt_configured_fails_clean(self):
        net = FakeNet({self.asset["url"]: Resp(fail=True)})
        a = dict(self.asset, url_gitee=None)
        st, err, used_alt = model_download_asset(net, a, self.dest)
        self.assertNotEqual(st, STATUS_OK)
        self.assertFalse(used_alt)
        self.assertEqual(self._files(), [])

    def test_redirect_to_unauthorized_domain_not_retried_on_alt(self):
        net = FakeNet({self.asset["url"]: Resp(302, {"Location": "https://evil.example/a.zip"}),
                       self.asset["url_gitee"]: Resp(200, body=self.data)})
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_SEC)
        self.assertFalse(used_alt)
        self.assertEqual(self._files(), [])

    def test_github_release_redirect_hosts_allowed(self):
        net = FakeNet({
            self.asset["url"]: Resp(302, {"Location": "https://release-assets.githubusercontent.com/x?sig=1"}),
            "https://release-assets.githubusercontent.com/x?sig=1": Resp(200, body=self.data),
        })
        st, err, used_alt = model_download_asset(net, self.asset, self.dest)
        self.assertEqual(st, STATUS_OK)
        self.assertFalse(used_alt)


class TestPatchDegradeModel(unittest.TestCase):
    """B：补丁失败降级决策矩阵（A8）。"""

    def test_download_failures(self):
        self.assertEqual(model_patch_download_decision(STATUS_NET), "fallback_full")
        self.assertEqual(model_patch_download_decision(STATUS_HTTP), "fallback_full")
        self.assertEqual(model_patch_download_decision(STATUS_IO), "fallback_full")

    def test_integrity_failures_abort(self):
        self.assertEqual(model_patch_download_decision(STATUS_SHA), "abort")
        self.assertEqual(model_patch_download_decision(STATUS_SIZE), "abort")
        self.assertEqual(model_patch_download_decision(STATUS_SEC), "abort")

    def test_apply_failure_requires_verified_rollback(self):
        self.assertEqual(model_patch_apply_decision(False, True), "fallback_full")
        self.assertEqual(model_patch_apply_decision(False, False), "abort")
        self.assertEqual(model_patch_apply_decision(True, False), "continue")

    def test_selfcheck_failure_does_not_attempt_full(self):
        self.assertEqual(model_patch_selfcheck_decision(False), "abort")


class TestRollbackVerifyModel(unittest.TestCase):
    """B：补丁回滚完整性校验（不完整回滚禁止叠加完整包）。"""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="qy_11a_rb_")

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def _w(self, rel, data):
        p = os.path.join(self.base, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def _stage(self, rel, data):
        p = os.path.join(self.base, "update", "stage", rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)

    def test_clean_rollback_verified(self):
        self._w("qingying_web.py", b"old")
        self._w("update/backup/qingying_web.py", b"old")
        self._w("qingying_web.py", b"old")  # 已回滚回旧内容
        self._stage("qingying_web.py", b"new")
        self.assertTrue(model_verify_patch_rollback(self.base, os.path.join(self.base, "update", "stage")))

    def test_half_applied_detected(self):
        self._w("qingying_web.py", b"new")
        self._w("update/backup/qingying_web.py", b"old")
        self._stage("qingying_web.py", b"new")
        self.assertFalse(model_verify_patch_rollback(self.base, os.path.join(self.base, "update", "stage")))

    def test_new_file_left_behind_removed_and_verified(self):
        self._w("static/new.js", b"new")
        self._stage("static/new.js", b"new")
        self.assertTrue(model_verify_patch_rollback(self.base, os.path.join(self.base, "update", "stage")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "static", "new.js")))

    def test_disallowed_user_data_never_touched(self):
        self._w("cookies.txt", b"user-cookies")
        self._stage("cookies.txt", b"evil")
        # stage 只有非白名单文件 → 检查数为 0 → 不算校验通过，且用户文件不得被删
        self.assertFalse(model_verify_patch_rollback(self.base, os.path.join(self.base, "update", "stage")))
        self.assertTrue(os.path.exists(os.path.join(self.base, "cookies.txt")))

    def test_staged_exe_removed(self):
        self._w("qingying_web.py", b"old")
        self._w("update/backup/qingying_web.py", b"old")
        self._w("update/QYingLocal.new.exe", b"newexe")
        self._stage("qingying_web.py", b"new")
        self.assertTrue(model_verify_patch_rollback(self.base, os.path.join(self.base, "update", "stage")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "update", "QYingLocal.new.exe")))


class TestStaticChecks(unittest.TestCase):
    """A：C# 源码静态检查（不是编译，不是运行）。"""

    @classmethod
    def setUpClass(cls):
        with open(CS, encoding="utf-8") as f:
            cls.src = f.read()

    def test_new_protocol_classes_present(self):
        for name in ("class QyJson", "class QyUrl", "class QyHttp", "class QyManifest",
                     "class QyAsset", "class QyPatchInfo", "class QyManifestInfo", "class QyJsonException"):
            self.assertIn(name, self.src, name)

    def test_old_text_parsing_removed(self):
        for bad in ("JsonStr(", "JsonNum(", "HttpGetTextAccept", "DownloadPatch(",
                    'IndexOf("\\"zip\\"")', "IndexOf(\"\\\"patches\\\"\")", 'IndexOf("\\"patch\\":")',
                    "Regex.Match", "Regex.Matches", "System.Text.RegularExpressions"):
            self.assertNotIn(bad, self.src, bad)

    def test_no_new_dependencies(self):
        for banned in ("System.Web.Extensions", "JavaScriptSerializer", "Newtonsoft", "System.Text.Json"):
            self.assertNotIn(banned, self.src, banned)

    def test_controlled_redirect_and_limits(self):
        self.assertIn("AllowAutoRedirect = false", self.src)
        self.assertIn("MaxRedirects = 3", self.src)
        self.assertEqual(self.src.count("AllowAutoRedirect"), 1)

    def test_url_whitelist_is_explicit(self):
        self.assertIn('"raw.githubusercontent.com"', self.src)
        self.assertIn('"api.github.com"', self.src)
        self.assertIn('"objects.githubusercontent.com"', self.src)
        self.assertIn('"release-assets.githubusercontent.com"', self.src)
        self.assertNotIn('EndsWith(".githubusercontent.com"', self.src)
        self.assertIn("Uri.UriSchemeHttps", self.src)

    def test_env_override_validated(self):
        self.assertIn("QINGYING_UPDATE_URL", self.src)
        idx = self.src.index("QINGYING_UPDATE_URL", self.src.index("ResolveManifest"))
        self.assertIn("QyUrl.Validate(envUrl", self.src[idx:idx + 800])

    def test_manifest_source_order(self):
        order = ["github-raw", "github-api", "gitee-raw", "gitee-api"]
        positions = [self.src.index('Name = "%s"' % n) for n in order]
        self.assertEqual(positions, sorted(positions))

    def test_verify_patch_files_stage_boundary(self):
        self.assertIn("StartsWith(stageFull", self.src)
        self.assertIn("VerifyPatchRollback", self.src)
        self.assertIn("IsAllowed(rel)", self.src)

    def test_csharp5_syntax_only(self):
        stripped = self.src
        for banned in ("?.", '$"', "nameof(", "=>", "out var ", "using static "):
            self.assertNotIn(banned, stripped, banned)

    def test_braces_balanced(self):
        # 去掉字符串与注释后统计括号
        out, i, n = [], 0, len(self.src)
        while i < n:
            c = self.src[i]
            if c == "/" and i + 1 < n and self.src[i + 1] == "/":
                j = self.src.find("\n", i)
                i = n if j < 0 else j
            elif c == "/" and i + 1 < n and self.src[i + 1] == "*":
                j = self.src.find("*/", i + 2)
                i = n if j < 0 else j + 2
            elif c == '"':
                i += 1
                while i < n:
                    if self.src[i] == "\\":
                        i += 2
                        continue
                    if self.src[i] == '"':
                        i += 1
                        break
                    i += 1
            elif c == "'":
                i += 1
                while i < n:
                    if self.src[i] == "\\":
                        i += 2
                        continue
                    if self.src[i] == "'":
                        i += 1
                        break
                    i += 1
            else:
                out.append(c)
                i += 1
        t = "".join(out)
        self.assertEqual(t.count("{"), t.count("}"))
        self.assertEqual(t.count("("), t.count(")"))
        self.assertEqual(t.count("["), t.count("]"))

    def test_patch_fallback_has_no_persistent_skip_flag(self):
        for bad in ("skip_patch", "skipPatch", "SKIP_PATCH", "disable_patch", "no_patch_retry"):
            self.assertNotIn(bad, self.src, bad)


if __name__ == "__main__":
    unittest.main(verbosity=2)
