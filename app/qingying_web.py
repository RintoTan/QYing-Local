"""清影 · 本地去水印解析 H5 的薄后端

职责只有三件：
1. 把 H5 提交的分享文案/链接转发给本机 media-parser（127.0.0.1:8051）
2. 把返回结果归一化成前端好用的结构
3. 代理下载（补 Referer / UA，支持 Range，直接以附件流式落盘）
"""
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid

import requests
from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

def _res_base():
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.dirname(os.path.abspath(__file__))


BASE = _res_base()
PARSER_BASE = os.environ.get("PARSER_BASE", "http://127.0.0.1:8051").rstrip("/")
def _default_cache_dir():
    """冻结成 exe 时的缓存位置：按系统放对地方（Windows / macOS / 其它）。"""
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(root, "QingYing", "Cache")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~/Library/Caches"), "QingYing")
    return os.path.join(os.path.expanduser("~/.cache"), "QingYing")


if getattr(sys, "frozen", False):
    CACHE_DIR = _default_cache_dir()
else:
    CACHE_DIR = os.path.join(BASE, "cache")
YT_CACHE = os.path.join(CACHE_DIR, "yt")
YT_HOSTS = ("tiktok.com", "x.com", "twitter.com", "youtube.com", "youtu.be", "youtube-nocookie.com")
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
URL_RE = re.compile(r"https?://[^\s<>\"'，。；、）)】\]]+")
CHUNK = 64 * 1024
VERSION = "1.7"
VERSION_DATE = "2026-12-26"

# 开发热重载：只有 qingying_dev.py 启动时才会设置 QINGYING_DEV=1，发布包/普通启动不受影响
DEV_MODE = os.environ.get("QINGYING_DEV") == "1"
DEV_INSTANCE = uuid.uuid4().hex

app = Flask(__name__)


# ---------- 基础 ----------

def _static_sig() -> str:
    """static/index.html 的修改指纹；开发模式下前端轮询它来自动刷新。"""
    try:
        st = os.stat(os.path.join(BASE, "static", "index.html"))
        return "%x-%x" % (st.st_mtime_ns, st.st_size)
    except OSError:
        return "0"


DEV_RELOAD_JS = r"""
(() => {
  if (window.__qyDevReload) return;
  window.__qyDevReload = true;
  const pill = document.createElement('div');
  pill.id = 'qyDevPill';
  pill.textContent = 'DEV · 热重载';
  pill.style.cssText = 'position:fixed;right:14px;bottom:14px;z-index:99999;font:600 11px/1 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;letter-spacing:.04em;color:#fff;background:rgba(20,20,24,.72);padding:7px 10px;border-radius:999px;pointer-events:none;backdrop-filter:blur(6px);opacity:.8;transition:background .2s';
  const mount = () => document.documentElement.appendChild(pill);
  if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);
  let token = null, fails = 0;
  async function tick() {
    try {
      const r = await fetch('/api/dev/state?ts=' + Date.now(), { cache: 'no-store' });
      if (!r.ok) throw new Error('state ' + r.status);
      const j = await r.json();
      fails = 0;
      if (!token) {
        token = j.token;
      } else if (j.token !== token) {
        pill.textContent = '已更新 · 刷新中…';
        location.reload();
        return;
      }
      pill.textContent = 'DEV · 热重载';
      pill.style.background = 'rgba(20,20,24,.72)';
      setTimeout(tick, 700);
    } catch (e) {
      fails++;
      pill.textContent = fails > 1 ? '服务重启中 · 等待恢复…' : 'DEV · 热重载';
      pill.style.background = 'rgba(217,72,15,.86)';
      setTimeout(tick, 700);
    }
  }
  tick();
})();
"""


@app.get("/")
def index():
    if not DEV_MODE:
        return send_from_directory(os.path.join(BASE, "static"), "index.html")
    # 开发模式：在页面末尾注入热重载探针（静态文件本身不改动）
    with open(os.path.join(BASE, "static", "index.html"), encoding="utf-8") as f:
        html = f.read()
    tag = '<script src="/api/dev/reload.js" defer></script>\n'
    html = html.replace("</body>", tag + "</body>", 1) if "</body>" in html else html + tag
    resp = Response(html, mimetype="text/html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/dev/state")
def dev_state():
    if not DEV_MODE:
        return jsonify(ok=False, error="not in dev mode"), 404
    sig = _static_sig()
    return jsonify(ok=True, token="%s:%s" % (DEV_INSTANCE, sig), pid=os.getpid(), html=sig)


@app.get("/api/dev/reload.js")
def dev_reload_js():
    if not DEV_MODE:
        return ("", 404)
    resp = Response(DEV_RELOAD_JS, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ping")
def ping():
    return jsonify(ok=True)


def first_url(text: str):
    m = URL_RE.search(text or "")
    if not m:
        return None
    return m.group(0).rstrip(".,;:!?)）】")


def _start_hint() -> str:
    """告诉用户该双击哪个启动文件（Windows 是 start.bat，其它是 start.command）。"""
    return "start.bat" if os.name == "nt" else "start.command"


def _env_hint() -> str:
    """配置文件在界面上的写法（按系统换分隔符）。"""
    return os.path.join("vendor-media-parser", ".env")


def friendly(msg: str) -> str:
    env = _env_hint()
    st = _start_hint()
    if ("小红书" in msg or "快手" in msg) and "Cookie" in msg:
        who = "小红书" if "小红书" in msg else "快手"
        return f"{who}这条需要登录态：在「清影」配置文件（{env}）里填写对应 Cookie，保存后重新双击 {st}。"
    return msg or "解析失败，换个链接再试试"


def safe_name(s: str, fallback: str = "media") -> str:
    s = re.sub(r"[\\/:*?\"<>|\r\n\t#]+", " ", s or "")
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s or fallback)[:70]


def referer_for(u: str) -> str:
    host = (urllib.parse.urlparse(u).hostname or "").lower()
    rules = [
        (("hdslb", "bilibili", "bilivideo", "akamaized"), "https://www.bilibili.com/"),
        (("douyin", "amemv", "iesdouyin", "douyinpic", "douyinstatic"), "https://www.douyin.com/"),
        (("xiaohongshu", "xhscdn", "xhslink"), "https://www.xiaohongshu.com/"),
        (("kuaishou", "yximgs", "wsukwai", "kwai"), "https://www.kuaishou.com/"),
        (("weibo", "sinaimg", "weibocdn"), "https://weibo.com/"),
        (("weixin", "qpic", "qq.com"), "https://mp.weixin.qq.com/"),
    ]
    for keys, ref in rules:
        if any(k in host for k in keys):
            return ref
    p = urllib.parse.urlparse(u)
    return f"{p.scheme}://{p.netloc}/"


def proxied(u: str, inline: bool = False) -> str:
    if not u:
        return ""
    prefix = "/api/media?inline=1&" if inline else "/api/download?"
    return prefix + urllib.parse.urlencode({"url": u})


# ---------- yt-dlp 通道：TikTok / X / YouTube ----------

YT_SESSIONS = {}   # sid -> 解析结果（清晰度列表等），供稍后开始下载
YT_TASKS = {}      # tid -> 下载/合并任务
YT_LOCK = threading.Lock()
YT_SESSION_TTL = 1800
YT_TASK_TTL = 6 * 3600


def _ffmpeg_bin():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def _is_yt(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in YT_HOSTS)


def _yt_platform(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if "youtube" in host or host.endswith("youtu.be"):
        return "YouTube"
    if "tiktok" in host:
        return "TikTok"
    return "X"


def _load_proxy_from_dotenv():
    """可选：在 vendor-media-parser/.env 里写 QINGYING_PROXY=http://127.0.0.1:7890 自动给 yt-dlp / requests 用。"""
    for d in (os.path.join(BASE, "vendor-media-parser"), BASE):
        p = os.path.join(d, ".env")
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip().upper() in ("QINGYING_PROXY", "HTTPS_PROXY", "ALL_PROXY") and v.strip():
                        v = v.strip().strip('"').strip("'")
                        for kk in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
                            os.environ.setdefault(kk, v)
        except OSError:
            pass


_load_proxy_from_dotenv()


def _yt_cookies_file():
    """可选：把浏览器导出的 cookies.txt 放到 vendor-media-parser/cookies.txt 自动使用。"""
    for d in (os.path.join(BASE, "vendor-media-parser"), BASE):
        p = os.path.join(d, "cookies.txt")
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return p
    return None


def _yt_js_runtimes():
    """YouTube 的播放地址需要 JS 运行时解挑战：优先用随包的 quickjs-ng（约 1.4–2 MB），
    其次本机的 node / deno。"""
    base = os.path.join(BASE, "tools", "qjs")
    names = ("qjs.exe", "qjs") if os.name == "nt" else ("qjs", "qjs.exe")
    for name in names:
        p = os.path.join(base, name)
        if os.path.isfile(p):
            return {"quickjs": {"path": p}}
    node = shutil.which("node")
    if not node:
        for cand in (r"C:\Program Files\nodejs\node.exe", "/opt/homebrew/bin/node", "/usr/local/bin/node", "/opt/local/bin/node"):
            if os.path.isfile(cand):
                node = cand
                break
    if node:
        return {"node": {"path": node}}
    if shutil.which("deno"):
        return {"deno": {}}
    return {}


def _yt_base_opts():
    o = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
        "noplaylist": True,
        "retries": 3,
        "socket_timeout": 30,
    }
    fp = _ffmpeg_bin()
    if fp:
        o["ffmpeg_location"] = fp
    ck = _yt_cookies_file()
    if ck:
        o["cookiefile"] = ck
    o["js_runtimes"] = _yt_js_runtimes()
    return o


def _yt_err_msg(e, url: str = "") -> str:
    msg = str(e) or ""
    low = msg.lower()
    first = msg.splitlines()[0] if msg else "未知错误"
    platform = _yt_platform(url) if url else "YouTube"
    # X 的 TweetTombstone / 成人或敏感内容：未登录访客只能看到 "Video #N is unavailable" / "No video could be found"
    if platform == "X" and any(k in low for k in (
            "video #", "no video could be found", "tombstone", "unavailable",
            "nsfw", "sensitive", "adult", "age-restricted", "age restricted",
            "login required", "requires authentication", "not authorized")):
        if _yt_cookies_file():
            return ("这条 X 推文没解析到视频：成人 / 敏感内容需要登录，或者推文已删除、受保护。"
                    "已检测到 cookies.txt，但登录态可能失效或缺少 auth_token / ct0 —— "
                    "请在已登录 X 的浏览器里重新导出 cookies.txt，覆盖 vendor-media-parser/cookies.txt 后重启清影再试。")
        return ("这条 X 推文没解析到视频：成人 / 敏感内容、受保护或已删除的推文需要登录才能查看。"
                "解决办法：在已登录 X 的浏览器里导出 cookies.txt（需包含 auth_token 和 ct0），"
                "放到 vendor-media-parser/cookies.txt 后重启清影再解析。")
    if any(k in low for k in ("sign in", "login", "cookies", "not a bot")):
        if platform == "YouTube":
            return ("YouTube 需要登录验证：先确认代理可用；仍不行就在能登录 YouTube 的浏览器里导出 "
                    "cookies.txt，放到 vendor-media-parser/cookies.txt 后重启清影。")
        return (f"{platform} 这条内容需要登录：在已登录的浏览器里导出 cookies.txt，"
                "放到 vendor-media-parser/cookies.txt 后重启清影再试。")
    if any(k in low for k in ("proxy", "timed out", "timeout", "connection", "getaddrinfo",
                              "unable to download webpage", "failed to resolve", "network", "ssl")):
        return f"连不上 {platform}：本机需要可用的网络代理（在 vendor-media-parser/.env 设置 QINGYING_PROXY 后重启清影）。"
    return "解析失败：" + first[:140]


def _fmt_size(f):
    return f.get("filesize") or f.get("filesize_approx") or 0


def _pick_yt_formats(info):
    """把 yt-dlp 的 formats 整理成「清晰度」选项。
    - 分轨视频（YouTube）：优先 H.264（avc1, mp4，≤1080P 通用），高分辨率只有 VP9 / AV1；
    - 一体流（TikTok / X）：直接可下。"""
    fmts = info.get("formats") or []
    dur = float(info.get("duration") or 0)

    def fsize(f):
        n = _fmt_size(f)
        if not n and dur and f.get("tbr"):
            n = f["tbr"] * 1000 / 8 * dur
        return int(n or 0)

    audio = [f for f in fmts if (f.get("acodec") or "").startswith("mp4a")
             and f.get("vcodec") in (None, "none") and fsize(f)]
    if not audio:
        audio = [f for f in fmts if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none") and fsize(f)]
    audio.sort(key=lambda f: (-(f.get("abr") or 0), 1 if "drc" in (f.get("format_id") or "") else 0))
    afmt = audio[0] if audio else None

    def codec_name(f):
        v = f.get("vcodec") or ""
        if v.startswith("avc1"):
            return "H.264"
        if v.startswith(("vp9", "vp09")):
            return "VP9"
        if v.startswith(("av01", "av1")):
            return "AV1"
        return (v.split(".")[0] or "视频").upper()

    def rank(f):
        v = f.get("vcodec") or ""
        c = 0 if v.startswith("avc1") else (1 if v.startswith(("vp9", "vp09")) else (2 if v.startswith(("av01", "av1")) else 3))
        direct = 0 if (f.get("protocol") or "").startswith("http") else 1   # 直连 https 优先于 m3u8 分片
        return (c, direct, 0 if (f.get("ext") or "") == "mp4" else 1, -(f.get("fps") or 0), -(f.get("tbr") or 0))

    dash, prog = {}, {}
    for f in fmts:
        if f.get("ext") in ("mhtml",):
            continue
        h = f.get("height")
        if not h:
            continue
        v, a = f.get("vcodec"), f.get("acodec")
        if v in (None, "none"):
            continue
        if a in (None, "none"):
            dash.setdefault(h, []).append(f)
        else:
            prog.setdefault(h, []).append(f)

    opts, seen = [], set()
    for h in sorted(set(dash) | set(prog), reverse=True):
        if h in dash:
            f = sorted(dash[h], key=rank)[0]
            vs, as_ = fsize(f), fsize(afmt) if afmt else 0
            if not afmt:
                continue
            spec = f'{f["format_id"]}+{afmt["format_id"]}'
            size = vs + as_
        else:
            f = sorted(prog[h], key=lambda x: -(x.get("tbr") or 0))[0]
            vs, as_ = fsize(f), 0
            spec = f["format_id"]
            size = vs
        w = f.get("width") or 0
        label = f"{w}×{h}" if (w and w > h) else f"{h}P"
        if label in seen:
            continue
        seen.add(label)
        opts.append({
            "label": label, "height": h, "fps": round(f.get("fps") or 0),
            "codec": codec_name(f), "size": size, "vsize": vs, "asize": as_, "spec": spec,
            "note": "音视频本机合并" if "+" in spec else "原片直下",
        })
    if not opts:
        # 兜底：没有分辨率元数据的单流（X / Twitter 的动图 GIF 与部分短视频）
        cands = [f for f in fmts if f.get("url") and f.get("vcodec") != "none"
                 and (f.get("vcodec") or (f.get("ext") or "") in ("mp4", "webm", "mov", "m4v"))]
        if cands:
            f = sorted(cands, key=lambda x: -fsize(x))[0]
            ext = (f.get("ext") or "mp4").upper()
            opts.append({
                "label": "原片", "height": 0, "fps": round(f.get("fps") or 0), "codec": ext,
                "size": fsize(f), "vsize": fsize(f), "asize": 0, "spec": f["format_id"], "note": "原视频",
            })
    return opts[:6]


def _img_dims(b):
    """从 JPEG / WebP / PNG 头部读真实像素尺寸（yt-dlp 给的缩略图元数据不可靠）。"""
    try:
        if b[:2] == b"\xff\xd8":
            i = 2
            while i < len(b) - 9:
                if b[i] != 0xFF:
                    i += 1
                    continue
                m = b[i + 1]
                if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h = (b[i + 5] << 8) + b[i + 6]
                    w = (b[i + 7] << 8) + b[i + 8]
                    return w, h
                if m in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7:
                    i += 2
                else:
                    ln = (b[i + 2] << 8) + b[i + 3]
                    i += 2 + max(ln, 2)
            return None
        if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
            tag = b[12:16]
            if tag == b"VP8X":
                w = 1 + (b[24] | (b[25] << 8) | (b[26] << 16))
                h = 1 + (b[27] | (b[28] << 8) | (b[29] << 16))
                return w, h
            if tag == b"VP8 ":
                w = ((b[26] | (b[27] << 8)) & 0x3FFF); h = ((b[28] | (b[29] << 8)) & 0x3FFF)
                return w, h
            if tag == b"VP8L":
                v = int.from_bytes(b[21:25], "little")
                return (v & 0x3FFF) + 1, ((v >> 14) & 0x3FFF) + 1
            return None
        if b[:8] == b"\x89PNG\r\n\x1a\n":
            return int.from_bytes(b[16:20], "big"), int.from_bytes(b[20:24], "big")
    except Exception:
        return None
    return None


def _probe_img(url):
    import urllib.request
    req = urllib.request.Request(url, headers={"Range": "bytes=0-65535", "User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            b = r.read(65536)
        return _img_dims(b)
    except Exception:
        return None


def _yt_covers(info, base):
    """封面尺寸：实测每个候选缩略图的真实像素，只保留原生 16:9 / 9:16 且宽度≥300 的版本。"""
    from concurrent.futures import ThreadPoolExecutor
    cands, seen_url = [], set()
    prefer = ("maxresdefault", "hq720", "hqdefault", "mqdefault", "default")
    thumbs = info.get("thumbnails") or []
    # 按名字优先级排序（YouTube），其余平台保持原顺序
    def pkey(t):
        u = t.get("url") or ""
        for i, k in enumerate(prefer):
            if k in u:
                return (i, 0 if (".jpg" in u or ".webp" not in u.split("?")[0]) else 1)
        return (len(prefer), 0)
    seen_var = set()
    for t in sorted(thumbs, key=pkey):
        u = (t.get("url") or "").strip()
        if not u or "sqp=" in u or u in seen_url:
            continue
        var = u.split("?")[0].rsplit("/", 1)[-1].rsplit(".", 1)[0]
        if var in seen_var:      # 同名变体（jpg/webp）只取一个
            continue
        seen_var.add(var)
        seen_url.add(u)
        cands.append(u)
    cands = cands[:5]
    if not cands:
        return [], 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        dims = list(ex.map(_probe_img, cands))
    items = []
    for u, d in zip(cands, dims):
        if not d:
            continue
        w, h = d
        if w < 300 or h < 150:
            continue
        ratio = w / h
        if not (1.5 <= ratio <= 1.95 or 0.5 <= ratio <= 0.7):
            continue
        ext = "webp" if (".webp" in u.split("?")[0]) else "jpg"
        items.append({"w": w, "h": h, "ext": ext, "src": u})
    # 大的在前；同尺寸 JPG 优先；面积相近（±2%）只留一个
    items.sort(key=lambda x: (-(x["w"] * x["h"]), 0 if x["ext"] == "jpg" else 1))
    picked = []
    for it in items:
        if any(abs(it["w"] * it["h"] - p["w"] * p["h"]) <= 0.02 * p["w"] * p["h"] for p in picked):
            continue
        picked.append(it)
    covers = []
    for it in picked[:4]:
        covers.append({
            "label": "%d×%d %s" % (it["w"], it["h"], it["ext"].upper()),
            "w": it["w"], "h": it["h"], "ext": it["ext"],
            "url": proxied(it["src"], inline=True),
            "download": proxied(it["src"]) + "&name=" + urllib.parse.quote(
                "%s-封面-%dx%d.%s" % (base, it["w"], it["h"], it["ext"])),
        })
    default = 0
    return covers, default


def _build_covers(urls, base, limit=4):
    """非 YouTube 平台的封面候选：实测每个候选图的真实尺寸，去重后给前端做封面预览/尺寸切换。"""
    cands = []
    for u in urls or []:
        if not isinstance(u, str):
            continue
        u = u.strip()
        if u.startswith("//"):
            u = "https:" + u
        if not u.lower().startswith("http") or u in cands:
            continue
        cands.append(u)
    cands = cands[:6]
    if not cands:
        return []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as ex:
        dims = list(ex.map(_probe_img, cands))
    items = []
    for u, d in zip(cands, dims):
        if not d:
            continue
        w, h = d
        if w < 120 or h < 120:
            continue
        path = u.split("?")[0].lower()
        ext = "png" if path.endswith(".png") else ("webp" if path.endswith(".webp") else "jpg")
        items.append({"w": w, "h": h, "ext": ext, "src": u})
    items.sort(key=lambda x: (-(x["w"] * x["h"]), 0 if x["ext"] == "jpg" else 1))
    picked = []
    for it in items:
        if any(abs(it["w"] * it["h"] - p["w"] * p["h"]) <= 0.02 * p["w"] * p["h"] for p in picked):
            continue
        picked.append(it)
    out = []
    for it in picked[:limit]:
        out.append({
            "label": "%d×%d %s" % (it["w"], it["h"], it["ext"].upper()),
            "w": it["w"], "h": it["h"], "ext": it["ext"],
            "url": proxied(it["src"], inline=True),
            "download": proxied(it["src"]) + "&name=" + urllib.parse.quote(
                "%s-封面-%dx%d.%s" % (base, it["w"], it["h"], it["ext"])),
        })
    return out


def yt_parse(url: str):
    """只取元数据 + 清晰度列表（不下载）；多图/多视频推文会返回 items 列表。"""
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL(_yt_base_opts()) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as e:
        return {"ok": False, "error": _yt_err_msg(e, url)}

    raw_entries = info.get("entries") if isinstance(info.get("entries"), list) else None
    entries = [e for e in raw_entries if isinstance(e, dict)] if raw_entries else [info]
    entries = entries[:12]
    platform = _yt_platform(url)
    items = []
    for pos, e in enumerate(entries):
        fmts = _pick_yt_formats(e)
        if not fmts:
            continue
        tb = " ".join([str(e.get("thumbnail") or "")] + [str(t.get("url") or "") for t in (e.get("thumbnails") or [])])
        items.append({
            "i": len(items), "entry": pos,
            "title": str(e.get("title") or e.get("id") or ("媒体 %d" % (len(items) + 1))).strip(),
            "duration": int(e.get("duration") or 0),
            "xgif": "tweet_video_thumb" in tb,
            "gif": platform == "X",
            "formats": fmts,
            "default": next((k for k, f in enumerate(fmts) if f["codec"] == "H.264" and 0 < f["height"] <= 1080), 0),
            "cover_raw": e.get("thumbnail") or "",
        })
    if not items:
        return {"ok": False, "error": "这个链接没有可下载的视频画面，换一条试试。"}

    first = items[0]
    primary_info = entries[first["entry"]] if first["entry"] < len(entries) else {}
    formats, default, is_xgif = first["formats"], first["default"], first["xgif"]
    multi = len(items) > 1
    title = str(info.get("title") or first["title"] or "未命名作品").strip() or "未命名作品"
    base = safe_name(title)

    now = time.time()
    sid = uuid.uuid4().hex[:12]
    with YT_LOCK:
        for k in [k for k, v in YT_SESSIONS.items() if now - v["t"] > YT_SESSION_TTL]:
            YT_SESSIONS.pop(k, None)
        YT_SESSIONS[sid] = {"url": url, "t": now, "formats": formats, "title": title, "items": items}

    covers, cov_def = _yt_covers(primary_info, base)
    cover_raw = primary_info.get("thumbnail") or ""
    cover = covers[cov_def]["url"] if covers else (proxied(cover_raw, inline=True) if cover_raw else "")
    cover_dl = covers[cov_def]["download"] if covers else (
        (proxied(cover_raw) + "&name=" + urllib.parse.quote(base + "-封面.jpg")) if cover_raw else "")

    pub_items = [{
        "i": it["i"], "title": it["title"], "duration": it["duration"], "xgif": it["xgif"],
        "gif": it["gif"], "formats": it["formats"], "default": it["default"],
        "cover": proxied(it["cover_raw"], inline=True) if it["cover_raw"] else "",
    } for it in items]

    return {
        "ok": True,
        "platform": platform,
        "title": title,
        "desc": (info.get("description") or "").strip(),
        "author": {"name": info.get("uploader") or info.get("channel") or (primary_info.get("uploader") or ""), "avatar": ""},
        "cover": cover,
        "cover_dl": cover_dl,
        "covers": covers,
        "cover_default": cov_def,
        "videos": [{"label": "", "quality": "", "url": "", "download": "", "preview": ""}],
        "images": [],
        "music": "",
        "kind": "video",
        "elapsed": 0,
        "yt": {
            "sid": sid,
            "duration": int(primary_info.get("duration") or 0),
            "formats": formats,
            "default": default,
            "gif": platform == "X",
            "xgif": is_xgif,
            "items": pub_items if multi else [],
            "hint": "点清晰度，再点下载：视频轨和音频轨在本机下载后用内置 ffmpeg 合并成 MP4，进度实时显示。",
        },
    }


def _yt_hook(tid, d):
    task = YT_TASKS.get(tid)
    if not task:
        return
    fd = d.get("info_dict") or {}
    is_audio = (fd.get("vcodec") in (None, "none")) and (fd.get("acodec") not in (None, "none"))
    try:
        if d.get("status") == "downloading":
            got = d.get("downloaded_bytes") or 0
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if is_audio:
                task["phase"] = "audio"
                if tot:
                    task["a_total"] = max(task.get("a_total") or 0, tot)
                base = task.get("v_total") or task.get("vsize") or 0
                task["got"] = base + got
            else:
                task["phase"] = "video"
                if tot:
                    task["v_total"] = max(task.get("v_total") or 0, tot)
                task["got"] = got
            vt = task.get("v_total") or task.get("vsize") or 0
            at = task.get("a_total") or task.get("asize") or 0
            total = vt + at
            if total > 0:
                task["total"] = total
                task["percent"] = max(task.get("percent", 0.0), min(99.0, task["got"] / total * 100))
            elif tot:
                task["total"] = tot
                task["percent"] = max(task.get("percent", 0.0), min(99.0, got / tot * 100))
            task["speed"] = d.get("speed") or 0
            task["eta"] = d.get("eta") or 0
        elif d.get("status") == "finished":
            task["speed"] = 0
            if task.get("mode") == "audio":
                task["phase"] = "converting"
                task["percent"] = max(task.get("percent", 0.0), 99.0)
                return
            if is_audio:
                task["a_total"] = max(task.get("a_total") or 0, task.get("got", 0) - (task.get("v_total") or task.get("vsize") or 0))
            if "+" in (task.get("spec") or ""):
                if is_audio or task.get("phase") == "audio":
                    task["phase"] = "merging"
                    task["percent"] = max(task.get("percent", 0.0), 99.0)
            else:
                task["phase"] = "finalizing"
                task["percent"] = 99.5
    except Exception:
        pass


GIF_PRESETS = {
    "orig": {"label": "原画", "edge": 0, "fps": 24},
    "720": {"label": "高清 720P", "edge": 720, "fps": 20},
    "540": {"label": "中等 540P", "edge": 540, "fps": 15},
    "480": {"label": "轻量 480P", "edge": 480, "fps": 12},
}


def _media_duration(path):
    try:
        r = subprocess.run([_ffmpeg_bin() or "ffmpeg", "-hide_banner", "-i", path],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return 0.0


def _ffmpeg_gif(tid, src):
    """把下载好的 MP4 转成真正的循环 GIF（单命令：调色板 + 抖动）。"""
    task = YT_TASKS.get(tid) or {}
    preset = GIF_PRESETS.get(task.get("gif") or "orig", GIF_PRESETS["orig"])
    ff = _ffmpeg_bin() or "ffmpeg"
    out = os.path.splitext(src)[0] + ".gif"
    fps, edge = preset["fps"], preset["edge"]
    vf = "fps=%d," % fps
    if edge:
        vf += ("scale=w='if(gte(iw,ih),min(iw,%d),-2)':h='if(gte(iw,ih),-2,min(ih,%d))':flags=lanczos," % (edge, edge))
    vf += "split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle"
    dur = _media_duration(src)
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", src,
           "-filter_complex", vf, "-loop", "0", out]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    tail = []
    for line in p.stdout:
        line = line.strip()
        if line.startswith("out_time_us="):
            if dur > 0:
                try:
                    sec = int(line.split("=", 1)[1]) / 1e6
                    task["percent"] = max(task.get("percent", 0.0), min(97.0, 2.0 + 95.0 * sec / dur))
                except ValueError:
                    pass
        elif line and "=" not in line:
            tail.append(line)
    rc = p.wait()
    if rc != 0 or not os.path.isfile(out):
        raise RuntimeError("GIF 生成失败：" + (tail[-1] if tail else "ffmpeg 出错"))
    task["percent"] = max(task.get("percent", 0.0), 98.0)
    return out


def _run_ffmpeg_progress(tid, cmd, dur, lo, hi):
    task = YT_TASKS.get(tid) or {}
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    except Exception as e:
        task["_fferr"] = str(e)[:140]
        return 1
    tail = []
    for line in p.stdout:
        line = line.strip()
        if line.startswith("out_time_us="):
            if dur > 0:
                try:
                    sec = int(line.split("=", 1)[1]) / 1e6
                    task["percent"] = max(task.get("percent", 0.0),
                                          min(hi - 0.5, lo + (hi - lo - 0.5) * max(0.0, min(1.0, sec / dur))))
                except ValueError:
                    pass
        elif line and "=" not in line:
            tail.append(line)
    rc = p.wait()
    if rc != 0:
        task["_fferr"] = tail[-1][:140] if tail else ("ffmpeg 退出码 %d" % rc)
    return rc


def _ffmpeg_audio(tid, src, codec, out):
    """从视频里抽出音轨：MP3 转 192k 码率；M4A 优先直接复制 AAC（不重编码、更快），不行再转 AAC。"""
    ff = _ffmpeg_bin() or "ffmpeg"
    dur = _media_duration(src)
    head = [ff, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-i", src, "-vn"]
    task = YT_TASKS.get(tid) or {}
    if codec == "mp3":
        cmds = [head + ["-c:a", "libmp3lame", "-b:a", "192k", "-id3v2_version", "3", "-f", "mp3", out]]
    else:
        cmds = [head + ["-c:a", "copy", "-movflags", "+faststart", "-f", "mp4", out],
                head + ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-f", "mp4", out]]
    for cmd in cmds:
        task.pop("_fferr", None)
        rc = _run_ffmpeg_progress(tid, cmd, dur, 70.0, 99.0)
        if rc == 0 and os.path.isfile(out) and os.path.getsize(out) > 1024:
            return out
    raise RuntimeError("音频转换失败" + ("：" + task["_fferr"] if task.get("_fferr") else "（这条视频的音轨 ffmpeg 处理不了）"))


def _audio_remote_worker(tid):
    """非 yt 平台（抖音 / B站 / 小红书…）的音频提取：先把源视频落到本机缓存，再抽音轨。"""
    task = YT_TASKS.get(tid)
    if not task:
        return
    t0 = time.time()
    codec = task.get("codec") or "mp3"
    src = os.path.join(YT_CACHE, task["stem"] + "._src")
    out = os.path.join(YT_CACHE, task["stem"] + "." + codec)
    try:
        os.makedirs(YT_CACHE, exist_ok=True)
        url = task["url"]
        headers = {"User-Agent": UA, "Referer": referer_for(url), "Accept": "*/*"}
        with requests.get(url, headers=headers, stream=True, timeout=(15, 90)) as r:
            if r.status_code >= 400:
                raise RuntimeError("视频地址返回 %d，直链可能已过期：重新解析一次再试" % r.status_code)
            total = int(r.headers.get("Content-Length") or 0)
            task["total"] = total
            got = 0
            with open(src, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    if not chunk:
                        continue
                    f.write(chunk)
                    got += len(chunk)
                    task["got"] = got
                    if total > 0:
                        task["percent"] = max(task.get("percent", 0.0), min(69.0, got / total * 69.0))
                    else:
                        task["percent"] = max(task.get("percent", 0.0), 20.0)
        task["phase"] = "converting"
        task["percent"] = max(task.get("percent", 0.0), 70.0)
        _ffmpeg_audio(tid, src, codec, out)
        fname = os.path.basename(out)
        size = os.path.getsize(out)
        task.update(
            state="done", phase="done", percent=100, size=size,
            file={
                "f": fname, "size": size, "name": task["out_name"],
                "inline": "/api/local?" + urllib.parse.urlencode({"f": fname, "inline": "1"}),
                "download": "/api/local?" + urllib.parse.urlencode({"f": fname, "name": task["out_name"]}),
            },
            elapsed=round(time.time() - t0, 1),
        )
    except Exception as e:
        msg = str(e) or "音频提取失败"
        low = msg.lower()
        if any(k in low for k in ("timed out", "timeout", "connection", "getaddrinfo", "ssl", "proxy")):
            msg = "下载源视频超时：检查网络后重试"
        task.update(state="error", error=msg.splitlines()[0][:160], elapsed=round(time.time() - t0, 1))
    finally:
        try:
            os.remove(src)
        except OSError:
            pass


def _yt_worker(tid):
    task = YT_TASKS.get(tid)
    if not task:
        return
    t0 = time.time()
    try:
        import yt_dlp
        os.makedirs(YT_CACHE, exist_ok=True)
        opts = _yt_base_opts()
        opts.update({
            "outtmpl": os.path.join(YT_CACHE, task["stem"] + ".%(ext)s"),
            "progress_hooks": [lambda d: _yt_hook(tid, d)],
        })
        is_audio_task = task.get("mode") == "audio"
        if is_audio_task:
            codec = task.get("codec") or "mp3"
            opts.update({
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": codec,
                    "preferredquality": "192" if codec == "mp3" else "0",
                }],
            })
        else:
            opts.update({"format": task["spec"], "merge_output_format": "mp4"})
        if task.get("entry") is not None:
            opts.pop("noplaylist", None)
            opts["playlist_items"] = str(int(task["entry"]) + 1)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(task["url"], download=True) or {}
        _ent = info.get("entries")
        if isinstance(_ent, list) and _ent:
            rd = ((_ent[0].get("requested_downloads") or [{}])[0]) if isinstance(_ent[0], dict) else {}
        else:
            rd = (info.get("requested_downloads") or [{}])[0]
        path = rd.get("filepath") or ""
        if not path or not os.path.exists(path):
            path = info.get("_filename") or ""
        if not path or not os.path.exists(path):
            for ext in (("mp3", "m4a", "aac", "opus", "ogg") if is_audio_task else ("mp4", "mkv", "webm")):
                cand = os.path.join(YT_CACHE, task["stem"] + "." + ext)
                if os.path.exists(cand):
                    path = cand
                    break
        if not path or not os.path.exists(path):
            raise RuntimeError("合并完成但没找到输出文件")
        if task.get("mode") == "gif":
            task["phase"] = "gif"
            task["speed"] = 0
            path = _ffmpeg_gif(tid, path)
        fname = os.path.basename(path)
        size = os.path.getsize(path)
        task.update(
            state="done", phase="done", percent=100, size=size,
            file={
                "f": fname, "size": size, "name": task["out_name"],
                "inline": "/api/local?" + urllib.parse.urlencode({"f": fname, "inline": "1"}),
                "download": "/api/local?" + urllib.parse.urlencode({"f": fname, "name": task["out_name"]}),
            },
            elapsed=round(time.time() - t0, 1),
        )
    except Exception as e:
        msg = str(e) or ""
        low = msg.lower()
        if any(k in low for k in ("sign in", "login", "cookies", "not a bot")):
            msg = "YouTube 需要登录验证：确认代理可用，或把 cookies.txt 放到 vendor-media-parser/cookies.txt 后重试。"
        elif any(k in low for k in ("proxy", "timed out", "timeout", "connection", "getaddrinfo",
                                    "unable to download webpage", "failed to resolve", "network", "ssl")):
            msg = "下载中断：YouTube 需要可用的网络代理（HTTPS_PROXY）。"
        task.update(state="error", error=(msg.splitlines()[0] if msg else "下载失败")[:160],
                    elapsed=round(time.time() - t0, 1))


def _yt_cleanup():
    now = time.time()
    with YT_LOCK:
        for k in [k for k, v in YT_SESSIONS.items() if now - v["t"] > YT_SESSION_TTL]:
            YT_SESSIONS.pop(k, None)
        for k in [k for k, v in YT_TASKS.items() if now - v.get("t0", now) > YT_TASK_TTL]:
            YT_TASKS.pop(k, None)
    try:
        for n in os.listdir(YT_CACHE):
            p = os.path.join(YT_CACHE, n)
            if os.path.isfile(p) and now - os.path.getmtime(p) > 24 * 3600:
                os.remove(p)
    except OSError:
        pass


@app.post("/api/yt/start")
def yt_start():
    body = request.get_json(silent=True) or {}
    sid = body.get("sid") or ""
    try:
        idx = int(body.get("index", 0))
    except (TypeError, ValueError):
        idx = 0
    with YT_LOCK:
        sess = YT_SESSIONS.get(sid)
    if not sess:
        return jsonify(ok=False, error="清晰度信息已过期，重新点一次「解析」。")
    items = sess.get("items") or []
    try:
        item_i = int(body.get("item", 0))
    except (TypeError, ValueError):
        item_i = 0
    item = None
    if items and 0 <= item_i < len(items):
        item = items[item_i]
        formats = item.get("formats") or []
        call_title = item.get("title") or sess.get("title") or "video"
        entry = item.get("entry") if len(items) > 1 else None
    else:
        formats = sess.get("formats") or []
        call_title = sess.get("title") or "video"
        entry = None
    if idx < 0 or idx >= len(formats):
        return jsonify(ok=False, error="没有这个清晰度，重新解析一次。")
    f = formats[idx]
    gifq = str(body.get("gif") or "").strip().lower()
    if gifq not in GIF_PRESETS:
        gifq = ""
    acodec = str(body.get("codec") or "").strip().lower()
    if acodec not in ("mp3", "m4a"):
        acodec = ""
    is_audio = bool(acodec) and str(body.get("mode") or "").strip().lower() == "audio"
    _yt_cleanup()
    tid = uuid.uuid4().hex[:12]
    if is_audio:
        stem = "qy_%s_audio" % tid
        out_name = "%s-音频.%s" % (safe_name(call_title), acodec)
    elif gifq:
        stem = "qy_%s_gif" % tid
        out_name = "%s-动图.gif" % safe_name(call_title)
    else:
        stem = "qy_%s_%s" % (tid, f.get("height") or "x")
        out_name = "%s-%s.mp4" % (safe_name(call_title), f.get("label") or "video")
    out_name = re.sub(r"\s+", " ", out_name).strip()
    YT_TASKS[tid] = {
        "id": tid, "state": "running", "phase": "queued", "percent": 0.0, "got": 0,
        "total": 0 if is_audio else int(f.get("size") or 0),
        "vsize": 0 if is_audio else int(f.get("vsize") or 0), "asize": 0 if is_audio else int(f.get("asize") or 0),
        "speed": 0, "eta": 0, "spec": f.get("spec"), "url": sess["url"], "stem": stem,
        "label": f.get("label") or "", "height": f.get("height") or 0, "out_name": out_name,
        "title": call_title, "t0": time.time(), "error": "",
        "mode": "audio" if is_audio else ("gif" if gifq else "video"), "gif": gifq, "codec": acodec, "entry": entry,
    }
    threading.Thread(target=_yt_worker, args=(tid,), daemon=True).start()
    return jsonify(ok=True, taskId=tid)


@app.post("/api/audio/start")
def audio_start():
    """非 yt 平台（抖音 / B站 / 小红书等直链视频）：本机缓存源视频后抽音轨。"""
    body = request.get_json(silent=True) or {}
    url = str(body.get("url") or "").strip()
    codec = str(body.get("codec") or "mp3").strip().lower()
    if codec not in ("mp3", "m4a"):
        codec = "mp3"
    if not url.lower().startswith("http"):
        return jsonify(ok=False, error="这条视频没有可用的直链，重新解析一次再试。")
    title = str(body.get("title") or "video")
    _yt_cleanup()
    tid = uuid.uuid4().hex[:12]
    YT_TASKS[tid] = {
        "id": tid, "state": "running", "phase": "remote", "percent": 0.0, "got": 0, "total": 0,
        "speed": 0, "eta": 0, "url": url, "stem": "qy_%s_audio" % tid,
        "out_name": "%s-音频.%s" % (safe_name(title), codec), "title": title, "t0": time.time(),
        "error": "", "mode": "audio", "codec": codec,
    }
    threading.Thread(target=_audio_remote_worker, args=(tid,), daemon=True).start()
    return jsonify(ok=True, taskId=tid)


@app.post("/api/reveal")
def reveal():
    body = request.get_json(silent=True) or {}
    f = os.path.basename(str(body.get("f") or ""))
    p = os.path.join(YT_CACHE, f)
    if not f or not os.path.isfile(p):
        return jsonify(ok=False, error="文件不存在，可能已被清理"), 404
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", "-R", p])
        elif os.name == "nt":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(p)])
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e)[:120])


@app.get("/api/yt/task/<tid>")
def yt_task(tid):
    task = YT_TASKS.get(tid)
    if not task:
        return jsonify(ok=False, error="任务不存在或已过期"), 404
    keys = ("state", "phase", "percent", "got", "total", "speed", "eta", "error", "file", "label", "title", "elapsed")
    out = {k: task.get(k) for k in keys}
    out["ok"] = True
    out["taskId"] = tid
    out["elapsed"] = round(time.time() - task.get("t0", time.time()), 1)
    return jsonify(out)


# ---------- 解析 ----------

@app.post("/api/parse")
def api_parse():
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    url = first_url(text)
    if not url:
        return jsonify(ok=False, error="没找到链接：把分享链接或整段文案贴进来就行。")

    if _is_yt(url):
        return jsonify(yt_parse(url))

    t0 = time.time()
    try:
        r = requests.get(f"{PARSER_BASE}/api/v1/parse", params={"url": url}, timeout=90)
    except requests.RequestException:
        return jsonify(ok=False, error=f"本机解析服务没在跑：双击 {_start_hint()} 启动后再试。")
    try:
        d = r.json()
    except ValueError:
        return jsonify(ok=False, error="解析服务返回了异常内容，稍后再试。")

    if not d.get("succ") or not d.get("data"):
        msg = d.get("retdesc") or "解析失败，换个链接再试试"
        return jsonify(ok=False, error=friendly(msg), code=d.get("error_code"))

    dd = d["data"]
    title = (dd.get("title") or "").strip() or "未命名作品"
    base = safe_name(title)

    # 视频 / 多视频
    videos = []
    if dd.get("video_url"):
        videos.append({
            "label": "无水印原片",
            "quality": dd.get("quality") or "",
            "url": dd["video_url"],
            "preview": proxied(dd["video_url"], inline=True),
            "download": proxied(dd["video_url"]) + "&name=" + urllib.parse.quote(base + ".mp4"),
        })
    for i, vu in enumerate(dd.get("video_list") or [], start=1):
        if isinstance(vu, str) and vu and vu != dd.get("video_url"):
            videos.append({
                "label": f"视频 {i}",
                "url": vu,
                "preview": proxied(vu, inline=True),
                "download": proxied(vu) + "&name=" + urllib.parse.quote(f"{base}-{i}.mp4"),
            })

    # 多档清晰度（解析引擎支持时提供）
    qualities = []
    for q in dd.get("qualities") or []:
        if not isinstance(q, dict) or not q.get("url"):
            continue
        label = q.get("label") or ((str(q.get("height")) + "P") if q.get("height") else "原片")
        qualities.append({
            "label": label,
            "codec": q.get("codec") or "MP4",
            "size": q.get("size") or 0,
            "url": q["url"],
            "preview": proxied(q["url"], inline=True),
            "download": proxied(q["url"]) + "&name=" + urllib.parse.quote(f"{base}-{label}.mp4"),
        })
    qualities = qualities[:6]

    # 图集 / 实况
    images = []
    for i, it in enumerate(dd.get("image_list") or [], start=1):
        is_gif = False
        if isinstance(it, dict):
            img, live = it.get("url"), it.get("live_photo_url")
            is_gif = bool(it.get("is_gif"))
        else:
            img, live = it, None
        if not img:
            continue
        ext = ".gif" if (is_gif or str(img).lower().split("?")[0].endswith(".gif")) else ".jpg"
        images.append({
            "src": proxied(img, inline=True),
            "raw": img,
            "gif": ext == ".gif",
            "download": proxied(img) + "&name=" + urllib.parse.quote(f"{base}-{i}{ext}"),
            "live": (proxied(live) + "&name=" + urllib.parse.quote(f"{base}-{i}-live.mp4")) if live else "",
        })

    cover_raw = dd.get("cover_url") or (images[0]["raw"] if images else "")
    cover_ext = ".jpg"
    author = dd.get("author") or {}

    # 封面：实测候选图的真实尺寸，交给前端做「封面预览 + 尺寸/版本切换」（抖音 / B站 / 小红书 / 其它平台通用）
    covers = _build_covers([cover_raw] + list(dd.get("cover_list") or []), base)
    cover = covers[0]["url"] if covers else (proxied(cover_raw, inline=True) if cover_raw else "")
    cover_dl = covers[0]["download"] if covers else (
        (proxied(cover_raw) + "&name=" + urllib.parse.quote(base + "-封面" + cover_ext)) if cover_raw else "")

    music = ""
    if dd.get("audio_url"):
        music = proxied(dd["audio_url"]) + "&name=" + urllib.parse.quote(base + "-audio.mp3")

    return jsonify(
        ok=True,
        platform=dd.get("platform") or "",
        title=title,
        desc=(dd.get("desc") or "").strip(),
        author={
            "name": author.get("nickname") or author.get("name") or "",
            "avatar": proxied(author.get("avatar"), inline=True) if author.get("avatar") else "",
        },
        cover=cover,
        cover_dl=cover_dl,
        covers=covers,
        cover_default=0,
        videos=videos,
        qualities=qualities,
        images=images,
        music=music,
        kind="video" if videos else ("images" if images else "empty"),
        elapsed=round(time.time() - t0, 2),
    )


# ---------- 代理下载 / 图片中转 ----------

@app.get("/api/local")
def local_file():
    """读取 yt-dlp 已下载到本机缓存的文件（TikTok / X 走这里）。"""
    f = os.path.basename(request.args.get("f") or "")
    if not f:
        return jsonify(ok=False, error="missing file"), 400
    path = os.path.join(YT_CACHE, f)
    if not os.path.isfile(path):
        return jsonify(ok=False, error="文件已过期，重新解析一次即可"), 404
    if request.args.get("inline") == "1":
        # 预览用：直接内联返回，支持 Range 拖动进度条
        return send_from_directory(YT_CACHE, f, max_age=3600, conditional=True)

    name = request.args.get("name") or f
    ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "download"
    resp = send_from_directory(
        YT_CACHE, f, as_attachment=True, download_name=name, max_age=3600
    )
    resp.headers["Content-Disposition"] = (
        f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'
    )
    return resp


# ---------- 缓存可视 / 更新检查 / 一键诊断 ----------

def _fmt_bytes(n):
    n = float(n or 0)
    if n >= 1 << 30:
        return "%.2f GB" % (n / (1 << 30))
    if n >= 1 << 20:
        return "%.1f MB" % (n / (1 << 20))
    if n >= 1 << 10:
        return "%.0f KB" % (n / (1 << 10))
    return "%d B" % int(n)


def _cache_stats():
    total, files = 0, 0
    try:
        for n in os.listdir(YT_CACHE):
            p = os.path.join(YT_CACHE, n)
            if os.path.isfile(p):
                files += 1
                total += os.path.getsize(p)
    except OSError:
        pass
    return {"bytes": total, "files": files, "path": YT_CACHE, "ttl_hours": 24}


@app.get("/api/cache")
def cache_info():
    return jsonify(ok=True, **_cache_stats())


@app.post("/api/cache/clear")
def cache_clear():
    active = {t.get("stem") for t in list(YT_TASKS.values()) if t.get("state") == "running" and t.get("stem")}
    freed, removed, skipped = 0, 0, 0
    try:
        for n in os.listdir(YT_CACHE):
            p = os.path.join(YT_CACHE, n)
            if not os.path.isfile(p):
                continue
            if any(n.startswith(st) for st in active):
                skipped += 1
                continue
            try:
                sz = os.path.getsize(p)
                os.remove(p)
                freed += sz
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return jsonify(ok=True, freed=freed, removed=removed, skipped=skipped, **_cache_stats())


def _env_value(key):
    for d in (os.path.join(BASE, "vendor-media-parser"), BASE):
        p = os.path.join(d, ".env")
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="ignore") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == key and v.strip():
                        return v.strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def _ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


@app.get("/api/update/check")
def update_check():
    cur = VERSION
    url = os.environ.get("QINGYING_UPDATE_URL") or _env_value("QINGYING_UPDATE_URL")
    if not url:
        return jsonify(ok=True, configured=False, current=cur, latest=cur, has_update=False)
    try:
        m = requests.get(url, timeout=6, headers={"Cache-Control": "no-cache"}).json()
    except Exception as e:
        return jsonify(ok=False, configured=True, current=cur, error="连不上更新源：%s" % str(e)[:80])
    latest = str(m.get("version") or "").strip()
    if not latest:
        return jsonify(ok=False, configured=True, current=cur, error="更新源内容格式不对（需要 {\"version\":\"1.8\"}）")
    return jsonify(ok=True, configured=True, current=cur, latest=latest,
                   has_update=_ver_tuple(latest) > _ver_tuple(cur),
                   notes=str(m.get("notes") or "")[:300], url=str(m.get("url") or ""))


def _tail_lines(path, n=14):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 8000))
            data = f.read().decode("utf-8", "ignore")
        lines = [l for l in data.splitlines() if l.strip()]
        return lines[-n:]
    except Exception:
        return []


def _scrub(line):
    line = re.sub(r"(?i)(cookie\s*[:=]\s*)[^\s,;]+", r"\1<已隐藏>", line)
    return line[:240]


@app.get("/api/diag")
def diag():
    import platform as _pf
    lines = []

    def add(k, v):
        lines.append("%s: %s" % (k, v))

    add("清影版本", "%s (%s)" % (VERSION, VERSION_DATE))
    add("系统", "%s %s · %s" % (_pf.system(), _pf.release(), _pf.machine()))
    add("Python", "%s · %s" % (sys.version.split()[0], sys.executable))
    add("端口", "页面 127.0.0.1:%s · 解析服务 %s" % (os.environ.get("WEB_PORT", "8070"), PARSER_BASE))
    try:
        r = requests.get(PARSER_BASE + "/api/health", timeout=2)
        parser_state = "正常（HTTP %s）" % r.status_code
    except Exception as e:
        parser_state = "连不上：%s" % str(e)[:60]
    add("解析服务", parser_state)
    px = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("ALL_PROXY") or ""
    add("代理", px or "未设置（YouTube 等海外平台需要）")
    fp = _ffmpeg_bin() or ""
    add("ffmpeg", "已就绪" if (fp and os.path.isfile(fp)) else (fp or "未找到"))
    try:
        import yt_dlp
        add("yt-dlp", getattr(yt_dlp.version, "__version__", "已安装"))
    except Exception:
        add("yt-dlp", "未安装")
    add("JS 运行时", "、".join(_yt_js_runtimes().keys()) or "未找到（YouTube 会报 403）")
    add("YouTube cookies.txt", "已放置" if _yt_cookies_file() else "未放置（可选）")
    cs = _cache_stats()
    add("缓存目录", "%s（%s · %d 个文件 · %d 小时自动清理）" % (cs["path"], _fmt_bytes(cs["bytes"]), cs["files"], cs["ttl_hours"]))
    for name, path in (("web.log", os.path.join(BASE, "web.log")), ("parser.log", os.path.join(BASE, "parser.log"))):
        tail = _tail_lines(path)
        lines.append("")
        lines.append("—— %s 最后 %d 行 ——" % (name, len(tail)))
        lines.extend(_scrub(l) for l in tail)
    return jsonify(ok=True, version=VERSION, text="\n".join(lines))


def _clean_yt_cache(max_age_hours: int = 24):
    try:
        now = time.time()
        for n in os.listdir(YT_CACHE):
            p = os.path.join(YT_CACHE, n)
            if os.path.isfile(p) and now - os.path.getmtime(p) > max_age_hours * 3600:
                os.remove(p)
    except OSError:
        pass


@app.route("/api/media", methods=["GET", "HEAD"])
@app.route("/api/download", methods=["GET", "HEAD"])
def media():
    inline = request.args.get("inline") == "1"
    u = request.args.get("url") or ""
    name = request.args.get("name") or ""
    if not u.lower().startswith("http"):
        return jsonify(ok=False, error="bad url"), 400

    headers = {"User-Agent": UA, "Referer": referer_for(u), "Accept": "*/*"}
    rng = request.headers.get("Range")
    if rng:
        headers["Range"] = rng

    try:
        up = requests.request(
            request.method, u, headers=headers, stream=True, timeout=60, allow_redirects=True
        )
    except requests.RequestException as e:
        return jsonify(ok=False, error=f"拉取上游失败: {e}"), 502

    if up.status_code >= 400:
        up.close()
        return jsonify(ok=False, error=f"上游返回 {up.status_code}"), 502

    ctype = up.headers.get("Content-Type", "application/octet-stream")
    if ctype.startswith("text/html"):
        ctype = "application/octet-stream"

    out_headers = {"Content-Type": ctype, "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    for h in ("Content-Length", "Content-Range"):
        if up.headers.get(h):
            out_headers[h] = up.headers[h]

    if not inline:
        if not name:
            ext = {"video/mp4": ".mp4", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
                   "audio/mpeg": ".mp3"}.get(ctype.split(";")[0], "")
            name = "download" + ext
        if not os.path.splitext(name)[1]:
            ext = {"video/mp4": ".mp4", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
                   "audio/mpeg": ".mp3"}.get(ctype.split(";")[0], "")
            name += ext
        ascii_name = re.sub(r"[^A-Za-z0-9._-]+", "_", name) or "download"
        out_headers["Content-Disposition"] = (
            f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}'
        )

    def gen():
        try:
            for chunk in up.iter_content(CHUNK):
                if chunk:
                    yield chunk
        finally:
            up.close()

    return Response(
        stream_with_context(gen()),
        status=up.status_code,
        headers=out_headers,
        direct_passthrough=True,
    )


_clean_yt_cache()

if __name__ == "__main__":
    port = int(os.environ.get("WEB_PORT", "8070"))
    app.run(host="127.0.0.1", port=port, threaded=True)
