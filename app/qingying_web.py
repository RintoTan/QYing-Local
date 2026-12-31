"""清影 · 本地去水印解析 H5 的薄后端

职责只有三件：
1. 把 H5 提交的分享文案/链接转发给本机 media-parser（127.0.0.1:8051）
2. 把返回结果归一化成前端好用的结构
3. 代理下载（补 Referer / UA，支持 Range，直接以附件流式落盘）
"""
import atexit
import errno
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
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
VERSION = "1.31"
VERSION_DATE = "2026-12-31"
# v1.17：公开仓库里的更新源（仓库根目录 version.json）。想换成自己的镜像 / 私有源，
# 在环境变量或 vendor-media-parser/.env 里写 QINGYING_UPDATE_URL 覆盖即可。
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/RintoTan/QYing-Local/refs/heads/main/version.json"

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


@app.get("/batch")
def batch_page():
    resp = send_from_directory(os.path.join(BASE, "static"), "batch.html")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/records")
def records_page():
    resp = send_from_directory(os.path.join(BASE, "static"), "records.html")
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
    return jsonify(ok=True, version=VERSION, date=VERSION_DATE)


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
    if ("小红书" in msg or "快手" in msg) and "Cookie" in msg:
        who = "小红书" if "小红书" in msg else "快手"
        return (f"{who}这条需要登录态：打开清影右上角「关于清影 → 登录态」，把 {who} 的 Cookie 粘进去点保存，"
                "即刻生效，不用改文件、不用重启。")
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


def _safe_thumb(v) -> str:
    """v1.30 INT-03-05：任务缩略图地址白名单 —— 只接受 http(s) 或本机 /api/ 代理地址，
    data:/javascript:/相对任意路径一律丢弃；只保存 URL 字符串，不缓存图片。"""
    s = str(v or "").strip()
    if not s or len(s) > 1500:
        return ""
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://") or s.startswith("/api/"):
        return s
    return ""


# ---------- 文件大小探测（v1.26：部分平台解析结果不带 size 时补探） ----------

_SIZE_CACHE = {}   # url -> (size, ts)
_SIZE_LOCK = threading.Lock()
_SIZE_TTL = 1800


# ---------- v1.28 INT-02B-11-B：更新任务原子闸门 ----------
# 唯一互斥点：任何“任务登记”（JOBS / YT_TASKS / 同步长任务）和“更新锁申请”都必须先持有 _TASK_GATE。
# 锁顺序固定：_TASK_GATE → JOBS_LOCK / YT_LOCK；禁止在持有 JOBS_LOCK / YT_LOCK 时再申请 _TASK_GATE（防死锁）。
# 更新锁只存在内存中（服务重启即清除；更新器会停服务，由启动器在重启后确认释放结果）。
# 不设 TTL 自动释放：更新下载/安装可能超过任意固定时长，自动过期会在更新仍在进行时放行新任务。
_TASK_GATE = threading.RLock()
_UPDATE_GATE = {"active": False, "token": "", "owner": "", "pid": 0, "acquired_at": 0.0}
_SYNC_TASKS = {}   # sid -> label：图集 ZIP / 直链代理 / .livp / 补丁下载等同步长任务


def _update_lock_active():
    with _TASK_GATE:
        return bool(_UPDATE_GATE.get("active"))


def _update_blocked_error():
    return jsonify(ok=False, error="正在更新，暂时不能开始新的下载 / 打包任务，等更新完成后再试"), 409


def _begin_sync_task(label):
    """登记一个同步长任务；返回 sid，若更新锁生效则返回 None（调用方必须回 409）。"""
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return None
        sid = uuid.uuid4().hex[:10]
        _SYNC_TASKS[sid] = str(label or "sync")
        return sid


def _end_sync_task(sid):
    if not sid:
        return
    with _TASK_GATE:
        _SYNC_TASKS.pop(sid, None)


def _count_active_tasks_locked():
    """调用方必须已持有 _TASK_GATE。统计 JOBS / YT_TASKS 活跃任务 + 同步长任务。"""
    n = len(_SYNC_TASKS)
    with JOBS_LOCK:
        n += sum(1 for j in JOBS.values()
                 if isinstance(j, dict) and (j.get("status") or "") in ("queued", "running"))
    with YT_LOCK:
        n += sum(1 for t in YT_TASKS.values()
                 if isinstance(t, dict) and (t.get("state") or "") in ("queued", "running"))
    return n


def _size_text(n) -> str:
    """字节数格式化成前端展示文本；0 / 无效返回空字符串。"""
    try:
        n = int(n or 0)
    except Exception:
        n = 0
    if n <= 0:
        return ""
    if n >= 1024 ** 3:
        return "%.2f GB" % (n / 1024 ** 3)
    if n >= 1024 ** 2:
        return "%.1f MB" % (n / 1024 ** 2)
    if n >= 1024:
        return "%d KB" % max(1, round(n / 1024))
    return "%d B" % n


def _probe_size(url, referer=None, timeout=4) -> int:
    """探测远端文件大小（字节）：HEAD Content-Length → GET Range bytes=0-0 的 Content-Range → Content-Length。
    m3u8 / 分片 / 非 http 直接返回 0；同 URL 进程内缓存，避免重复请求。"""
    u = str(url or "").strip()
    low = u.lower()
    if not low.startswith(("http://", "https://")):
        return 0
    path = (urllib.parse.urlparse(u).path or "").lower()
    if ".m3u8" in low or path.endswith((".ts", ".m4s", ".mp4v", ".m4f", ".cmfv")):
        return 0
    now = time.time()
    with _SIZE_LOCK:
        hit = _SIZE_CACHE.get(u)
        if hit and now - hit[1] < _SIZE_TTL:
            return hit[0]
    headers = {"User-Agent": UA, "Accept": "*/*"}
    try:
        headers["Referer"] = referer or referer_for(u)
    except Exception:
        pass
    size = 0
    try:
        r = requests.head(u, headers=headers, timeout=timeout, allow_redirects=True)
        try:
            if r.status_code < 400:
                cl = (r.headers.get("Content-Length") or "").strip()
                if cl.isdigit() and int(cl) > 0:
                    size = int(cl)
        finally:
            r.close()
    except Exception:
        pass
    if size <= 0:
        try:
            h2 = dict(headers)
            h2["Range"] = "bytes=0-0"
            r = requests.get(u, headers=h2, timeout=timeout, stream=True, allow_redirects=True)
            try:
                cr = r.headers.get("Content-Range") or ""
                m = re.search(r"/\s*(\d+)\s*$", cr)
                if m:
                    size = int(m.group(1))
                elif r.status_code == 200:
                    cl = (r.headers.get("Content-Length") or "").strip()
                    if cl.isdigit():
                        size = int(cl)
            finally:
                r.close()
        except Exception:
            pass
    size = int(size or 0)
    with _SIZE_LOCK:
        _SIZE_CACHE[u] = (size, now)
    return size


def _fill_sizes(items, limit=6, timeout=4):
    """给 items（含 url / size 的 dict 列表）补齐缺失的 size，并统一写入 size_text。
    同 URL 只探测一次并回填到所有同 URL 项；最多探测 limit 个 URL（4 线程并发），
    总耗时受控（每 URL timeout 秒）；探测失败记为 0。"""
    from concurrent.futures import ThreadPoolExecutor, wait
    dicts = [it for it in items if isinstance(it, dict)]
    for it in dicts:
        try:
            it["size"] = int(it.get("size") or 0)
        except Exception:
            it["size"] = 0
    need = []
    for it in dicts:
        u = str(it.get("url") or "")
        if it["size"] <= 0 and u and u not in need:
            need.append(u)
    need = need[:limit]
    if need:
        ex = ThreadPoolExecutor(max_workers=4)
        try:
            futs = {ex.submit(_probe_size, u, None, timeout): u for u in need}
            done, _ = wait(futs.keys(), timeout=timeout + 1)
            for f in done:
                u = futs[f]
                try:
                    sz = int(f.result() or 0)
                except Exception:
                    sz = 0
                if sz > 0:
                    for it in dicts:
                        if str(it.get("url") or "") == u and it["size"] <= 0:
                            it["size"] = sz
        finally:
            ex.shutdown(wait=False, cancel_futures=True)
    for it in dicts:
        it["size_text"] = _size_text(it["size"])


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
    if any(h in host for h in ("bilibili", "b23.tv", "bili2233", "bili22", "bili23", "bili33")):
        return "哔哩哔哩"
    return "X"


# 哔哩哔哩（v1.15）：有登录 Cookie 时改走 yt-dlp（DASH 音视频分离 + 本机 ffmpeg 合并），
# 因为 B 站单文件 durl 接口（html5 / 普通平台都一样，实测）最高只给 720P；DASH 才给 1080P，
# 1080P+ / 1080P60 / 4K 还要大会员账号的 Cookie。yt-dlp 失败（风控 / 解析异常）再回退老解析器。
BILI_HOSTS = ("bilibili.com", "b23.tv", "bili2233.cn", "bili22.cn", "bili23.cn", "bili33.cn", "bilibili.tv")


def _is_bili(url: str) -> bool:
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in BILI_HOSTS)


def _bili_cookie() -> str:
    v = ""
    try:
        v = _cookie_db_get("cookie_bilibili") or ""
    except Exception:
        v = ""
    if not v:
        try:
            v = (os.environ.get("BILIBILI_COOKIE") or "").strip() or _env_value("BILIBILI_COOKIE")
        except Exception:
            v = ""
    return (v or "").strip()


def _bili_headers(url: str):
    """给 yt-dlp 的 B 站请求加登录 Cookie（yt-dlp 的 cookie 走 headers，不需要写 cookiefile）。"""
    if not _is_bili(url):
        return {}
    ck = _bili_cookie()
    if not ck:
        return {}
    return {"Cookie": ck, "Referer": "https://www.bilibili.com/"}


# ---------- v1.28：B 站分P 列表（标题 / 时长 / 当前 P / 每 P 直链） ----------

BILI_VIEW_API = "https://api.bilibili.com/x/web-interface/view"


def _bili_bvid(url: str) -> str:
    m = re.search(r"(BV[0-9A-Za-z]{10})", url or "")
    return m.group(1) if m else ""


def _bili_page_no(url: str) -> int:
    """链接里的 ?p=N（没写就是 1）。"""
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url or "").query)
        n = int((q.get("p") or ["1"])[0])
        return n if n > 0 else 1
    except Exception:
        return 1


def _bili_meta(url: str):
    """B 站 view 接口：视频主标题 + 每个 P 的标题/时长。用 okhttp UA（浏览器 UA 在部分网络会 412）。"""
    bv = _bili_bvid(url)
    if not bv:
        return {}
    try:
        r = requests.get(BILI_VIEW_API, params={"bvid": bv}, timeout=6, headers={
            "User-Agent": "okhttp/4.9.3", "Referer": "https://www.bilibili.com/"})
        d = r.json() or {}
        if d.get("code") != 0 or not isinstance(d.get("data"), dict):
            return {}
        data = d["data"]
        pages = []
        for it in data.get("pages") or []:
            try:
                pages.append({"page": int(it.get("page") or 0),
                              "part": str(it.get("part") or "").strip(),
                              "cid": int(it.get("cid") or 0),
                              "duration": int(it.get("duration") or 0)})
            except Exception:
                continue
        pages.sort(key=lambda x: x["page"])
        owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}
        return {"title": str(data.get("title") or "").strip(), "pages": pages,
                "owner": str(owner.get("name") or "").strip(), "cover": str(data.get("pic") or ""),
                "desc": str(data.get("desc") or "").strip()}
    except Exception:
        return {}


def _vendor_parse_data(url: str):
    """直接问本机解析引擎（vendor）要一份 data（B 站多 P 时只为拿每 P 的单文件直链）。失败返回 {}。"""
    try:
        r = requests.get(f"{PARSER_BASE}/api/v1/parse", params={"url": url}, timeout=90)
        d = r.json() or {}
        if d.get("succ") and isinstance(d.get("data"), dict):
            return d["data"]
    except Exception:
        pass
    return {}


def _bili_attach_parts(payload, url: str, dd: dict = None, meta: dict = None, fallback: bool = False):
    """B 站结果统一收尾（v1.29 / Sprint1A）：补 bvid/owner/total/current；多 P 再挂 parts。

    - meta：调用方已取到的 view 元数据（**同一次解析最多请求一次 view**）；传 None 才会自己取（旧调用方式兼容）。
    - 解析阶段不再为每个 P 请求播放流；每 P 的播放流由下载任务按 cid 取（_bili_streams）。
    - dd 只在 vendor 回退通道里传：仍按旧逻辑在数量对上时给 parts[].download（旧字段保留）。
    - fallback=True 表示走的是 vendor 回退（vendor 只认 pages[0] 当主视频）：若链接带了 ?p>1，
      不伪造数据 —— 把 current 标回 1，并写入 p_requested / parts_fallback 供前端/排查使用。
    """
    if meta is None:
        meta = _bili_meta(url)
    if not isinstance(meta, dict):
        meta = {}
    pages = meta.get("pages") or []
    payload["bvid"] = _bili_bvid(url)
    if meta.get("owner"):
        payload["owner"] = meta["owner"]
    if pages:
        payload["total"] = len(pages)
        payload["current"] = _bili_page_no(url) if len(pages) > 1 else 1
    if len(pages) < 2:
        return payload
    cur = _bili_page_no(url)
    if fallback and cur > 1:
        payload["p_requested"] = cur
        payload["parts_fallback"] = True
        cur = 1
    main_title = str(payload.get("title") or "").strip()
    if meta.get("title"):
        # yt 通道多 P 的标题会带 "p01 分P名" 前缀，统一换成视频主标题
        main_title = meta["title"]
        payload["title"] = main_title
    base = safe_name(main_title)
    urls = []
    if isinstance(dd, dict) and dd:
        first = dd.get("video_url") or ""
        urls = [first] + [u for u in (dd.get("video_list") or []) if u and u != first]
    ok_map = len(urls) == len(pages)
    parts = []
    for i, pg in enumerate(pages):
        n = pg["page"] or (i + 1)
        item = {
            "i": n,
            "label": "P%d" % n,
            "cid": pg.get("cid") or 0,
            "title": pg.get("part") or ("P%d" % n),
            "duration": pg.get("duration") or 0,
            "current": n == cur,
            "url": "https://www.bilibili.com/video/%s?p=%d" % (_bili_bvid(url), n),
            "download": "",
        }
        if ok_map and urls[i]:
            item["download"] = proxied(urls[i]) + "&name=" + urllib.parse.quote("%s P%d.mp4" % (base, n))
        parts.append(item)
    payload["parts"] = parts
    payload["parts_kind"] = "bili"
    payload["current"] = cur
    return payload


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
                    "打开清影右上角「关于清影 → 登录态」，重新粘贴 X 的 Cookie 或导入新的 cookies.txt 后再试。")
        return ("这条 X 推文没解析到视频：成人 / 敏感内容、受保护或已删除的推文需要登录才能查看。"
                "解决办法：在已登录 X 的浏览器里复制 Cookie（需包含 auth_token 和 ct0），"
                "粘贴到清影右上角「关于清影 → 登录态 → X」点保存即可，不用重启。")
    if any(k in low for k in ("sign in", "login", "cookies", "not a bot")):
        if platform == "YouTube":
            return ("YouTube 需要登录验证：先确认代理可用；仍不行就在能登录 YouTube 的浏览器里复制 Cookie，"
                    "粘贴到清影右上角「关于清影 → 登录态 → YouTube」保存（或导入导出的 cookies.txt），不用重启。")
        return (f"{platform} 这条内容需要登录：在已登录的浏览器里复制 Cookie，"
                "粘贴到清影右上角「关于清影 → 登录态」对应平台保存即可，不用重启。")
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
        # v1.28：每一档都给「可预览地址」——分轨档预览只有画面轨（无声），一体流有声
        pu = str(f.get("url") or "")
        proto = str(f.get("protocol") or "")
        pv = proxied(pu, inline=True) if (pu.startswith("http") and "m3u8" not in proto
                                         and (f.get("ext") or "") in ("mp4", "webm", "mov", "m4v")) else ""
        opts.append({
            "label": label, "height": h, "fps": round(f.get("fps") or 0),
            "codec": codec_name(f), "size": size, "vsize": vs, "asize": as_, "spec": spec,
            "note": "音视频本机合并" if "+" in spec else "原片直下",
            "preview": pv, "preview_mute": ("+" in spec),
        })
    if not opts:
        # 兜底：没有分辨率元数据的单流（X / Twitter 的动图 GIF 与部分短视频）
        cands = [f for f in fmts if f.get("url") and f.get("vcodec") != "none"
                 and (f.get("vcodec") or (f.get("ext") or "") in ("mp4", "webm", "mov", "m4v"))]
        if cands:
            f = sorted(cands, key=lambda x: -fsize(x))[0]
            ext = (f.get("ext") or "mp4").upper()
            pu2 = str(f.get("url") or "")
            proto2 = str(f.get("protocol") or "")
            pv2 = proxied(pu2, inline=True) if (pu2.startswith("http") and "m3u8" not in proto2
                                               and (f.get("ext") or "") in ("mp4", "webm", "mov", "m4v")) else ""
            opts.append({
                "label": "原片", "height": 0, "fps": round(f.get("fps") or 0), "codec": ext,
                "size": fsize(f), "vsize": fsize(f), "asize": 0, "spec": f["format_id"], "note": "原视频",
                "preview": pv2, "preview_mute": False,
            })
    return opts[:6]


def _yt_preview_url(info, options, default_idx):
    """给默认清晰度挑一条可直接内联播放的地址（v1.26）。
    优先 default format 本身是一体流（spec 无 + 且 mp4/webm）；否则在 info.formats 里找
    vcodec/acodec 都有的 http 渐进流（如 YouTube 的 18=360p mp4），取高度最接近的一档。"""
    raw = (info or {}).get("formats") or []
    if not options:
        return ""
    # v1.28：预览默认用「最高档」的预览地址（options 按清晰度从高到低）
    for _o in options:
        if _o.get("preview"):
            return _o["preview"]
    try:
        opt = options[default_idx] if 0 <= default_idx < len(options) else options[0]
    except Exception:
        opt = {}
    spec = str(opt.get("spec") or "")

    def _ok_stream(f):
        if not isinstance(f, dict) or not f.get("url"):
            return False
        v, a = f.get("vcodec"), f.get("acodec")
        if v in (None, "none") or a in (None, "none"):
            return False
        if not str(f.get("protocol") or "").startswith("http"):
            return False
        return (f.get("ext") or "").lower() in ("mp4", "webm", "mov", "m4v")

    if spec and "+" not in spec:
        for f in raw:
            if str(f.get("format_id") or "") == spec and _ok_stream(f):
                return proxied(f["url"], inline=True)
    cands = [f for f in raw if _ok_stream(f) and f.get("height")]
    if not cands:
        cands = [f for f in raw if _ok_stream(f)]
    if not cands:
        return ""
    target = int(opt.get("height") or 0)
    if target > 0:
        cands.sort(key=lambda f: (abs(int(f.get("height") or 0) - target),
                                  -int(f.get("height") or 0),
                                  0 if (f.get("ext") or "") == "mp4" else 1))
    else:
        cands.sort(key=lambda f: (-int(f.get("height") or 0),
                                  0 if (f.get("ext") or "") == "mp4" else 1))
    return proxied(cands[0]["url"], inline=True)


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
        _opts = _yt_base_opts()
        _bh = _bili_headers(url)
        if _bh:
            _opts["http_headers"] = _bh
        with yt_dlp.YoutubeDL(_opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as e:
        err = _yt_err_msg(e, url)
        res = {"ok": False, "error": err}
        if any(k in err for k in ("cookies.txt", "登录", "Cookie", "cookies")):
            key = {"YouTube": "youtube", "X": "x", "TikTok": "tiktok"}.get(_yt_platform(url), "")
            if key:
                res["cookie_platform"] = key
        return res

    raw_entries = info.get("entries") if isinstance(info.get("entries"), list) else None
    raw_entry_count = len([e for e in raw_entries if isinstance(e, dict)]) if raw_entries is not None else 1
    entries = [e for e in raw_entries if isinstance(e, dict)] if raw_entries else [info]
    entries = entries[:12]
    platform = _yt_platform(url)
    items = []
    for pos, e in enumerate(entries):
        fmts = _pick_yt_formats(e)
        if not fmts:
            continue
        tb = " ".join([str(e.get("thumbnail") or "")] + [str(t.get("url") or "") for t in (e.get("thumbnails") or [])])
        def_idx = next((k for k, f in enumerate(fmts) if f["codec"] == "H.264" and 0 < f["height"] <= 1080), 0)
        items.append({
            "i": len(items), "entry": pos,
            "title": str(e.get("title") or e.get("id") or ("媒体 %d" % (len(items) + 1))).strip(),
            "duration": int(e.get("duration") or 0),
            "xgif": "tweet_video_thumb" in tb,
            "gif": platform == "X",
            "formats": fmts,
            "default": def_idx,
            "preview": _yt_preview_url(e, fmts, def_idx),
            "cover_raw": e.get("thumbnail") or "",
            # v1.28：合集/播放列表里每条的原始链接（点「解析这条」用）
            "url": str(e.get("webpage_url") or "").strip() or (
                ("https://www.youtube.com/watch?v=" + str(e.get("id")))
                if platform == "YouTube" and e.get("id") else ""),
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
        "preview": it.get("preview") or "",
        "cover": proxied(it["cover_raw"], inline=True) if it["cover_raw"] else "",
        "url": it.get("url") or "",
    } for it in items]

    preview = _yt_preview_url(primary_info, formats, default)

    res = {
        "ok": True,
        "platform": platform,
        "title": title,
        "desc": (info.get("description") or "").strip(),
        "author": {"name": info.get("uploader") or info.get("channel") or (primary_info.get("uploader") or ""), "avatar": ""},
        "cover": cover,
        "cover_dl": cover_dl,
        "covers": covers,
        "cover_default": cov_def,
        "videos": [{"label": "", "quality": "", "url": "", "download": "", "preview": preview}],
        "images": [],
        "music": "",
        "kind": "video",
        "elapsed": 0,
        # v1.30 INT-03-02：明确告知是否被截断（不再静默截断）
        "items_total": raw_entry_count,
        "items_loaded": len(items),
        "items_truncated": raw_entry_count > len(items),
        # v1.17：解析结果里的登录态弱提醒（B 站配了 Cookie 却只到 720P 时也会提示刷新）
        "cookie_tip": _cookie_tip(platform, max([f.get("height") or 0 for f in formats] or [0])),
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
    # v1.28：YouTube 播放列表（一条链接多个条目）→ 与 B 站分P 共用的「列表」模型（按顺序编号，带时长/链接/默认档）
    if raw_entry_count > len(items):
        if platform == "YouTube":
            tw = {"code": "items_truncated", "loaded": len(items), "total": raw_entry_count, "can_continue": True,
                  "message": "共 %d 条内容，当前仅加载前 %d 条；可点「合集 / 分P」继续加载其余条目。" % (raw_entry_count, len(items))}
        else:
            tw = {"code": "items_truncated", "loaded": len(items), "total": raw_entry_count, "can_continue": False,
                  "message": "共 %d 个独立内容，当前仅加载前 %d 个（该平台暂不支持继续加载其余内容）。" % (raw_entry_count, len(items))}
        res["warnings"] = [tw]
    else:
        res["warnings"] = []
    if multi and platform == "YouTube":
        parts = []
        for k, it in enumerate(items):
            fmt = (it.get("formats") or [{}])[it.get("default") or 0] or {}
            parts.append({
                "i": k + 1, "label": str(k + 1), "title": it["title"], "duration": it["duration"],
                "current": k == 0, "url": it.get("url") or "", "download": "",
                "yt_item": k, "fmt": it["default"], "hint": fmt.get("label") or "",
            })
        res["parts"] = parts
        res["parts_kind"] = "yt"
        res["parts_truncated"] = raw_entry_count > len(items)
    return res


def _yt_hook(tid, d):
    task = YT_TASKS.get(tid)
    if not task:
        return
    if task.get("cancel"):
        # v1.30 INT-03-03：取消信号传递到 yt-dlp 下载循环（progress hook 抛 DownloadCancelled 中止）
        try:
            import yt_dlp as _ytmod
            _dc = getattr(getattr(_ytmod, "utils", None), "DownloadCancelled", None)
        except Exception:
            _dc = None
        if _dc is not None:
            raise _dc("cancelled")
        raise RuntimeError("cancelled")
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
                    if task.get("cancel"):
                        raise RuntimeError("cancelled")
                    f.write(chunk)
                    got += len(chunk)
                    task["got"] = got
                    if total > 0:
                        task["percent"] = max(task.get("percent", 0.0), min(69.0, got / total * 69.0))
                    else:
                        task["percent"] = max(task.get("percent", 0.0), 20.0)
        task["phase"] = "converting"
        task["percent"] = max(task.get("percent", 0.0), 70.0)
        if task.get("cancel"):
            raise RuntimeError("cancelled")
        _ffmpeg_audio(tid, src, codec, out)
        if task.get("cancel"):
            try:
                os.remove(out)
            except OSError:
                pass
            raise RuntimeError("cancelled")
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
        if not task.get("_no_hist"):
            try:
                _hist_add({"id": tid, "task_id": tid, "file": fname, "name": task.get("out_name") or fname,
                           "title": task.get("title") or task.get("out_name") or fname,
                           "platform": task.get("platform") or "", "size": size,
                           "thumb": _safe_thumb(task.get("thumb") or ""),
                           "at": int(time.time()), "kind": "audio"})
            except Exception:
                pass
    except Exception as e:
        if task.get("cancel") or str(e) == "cancelled":
            try:
                os.remove(out)
            except OSError:
                pass
            task.update(state="canceled", phase="canceled", error="", elapsed=round(time.time() - t0, 1))
        else:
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
        if task.get("state") != "done":
            try:
                os.remove(out)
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
        _bh = _bili_headers(task.get("url") or "")
        if _bh:
            opts["http_headers"] = _bh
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
        if task.get("cancel"):
            raise RuntimeError("cancelled")
        if task.get("mode") == "gif":
            task["phase"] = "gif"
            task["speed"] = 0
            path = _ffmpeg_gif(tid, path)
        if task.get("cancel"):
            raise RuntimeError("cancelled")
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
        if not task.get("_no_hist"):
            try:
                _hist_add({"id": tid, "task_id": tid, "file": fname, "name": task.get("out_name") or fname,
                           "title": task.get("title") or task.get("out_name") or fname,
                           "platform": task.get("platform") or "", "size": size,
                           "thumb": _safe_thumb(task.get("thumb") or ""),
                           "at": int(time.time()), "kind": task.get("mode") or "video"})
            except Exception:
                pass
    except Exception as e:
        if task.get("cancel") or "cancelled" in str(e).lower() or "DownloadCancelled" in type(e).__name__:
            # 取消：清理本次未完成的临时片段，绝不留下残件；已完成文件不受影响
            try:
                for fn in os.listdir(YT_CACHE):
                    if fn.startswith(task.get("stem") or "__qy_no_stem__"):
                        try:
                            os.remove(os.path.join(YT_CACHE, fn))
                        except OSError:
                            pass
            except OSError:
                pass
            task.update(state="canceled", phase="canceled", error="", speed=0, elapsed=round(time.time() - t0, 1))
            return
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
    task = {
        "id": tid, "state": "running", "phase": "queued", "percent": 0.0, "got": 0,
        "total": 0 if is_audio else int(f.get("size") or 0),
        "vsize": 0 if is_audio else int(f.get("vsize") or 0), "asize": 0 if is_audio else int(f.get("asize") or 0),
        "speed": 0, "eta": 0, "spec": f.get("spec"), "url": sess["url"], "stem": stem,
        "label": f.get("label") or "", "height": f.get("height") or 0, "out_name": out_name,
        "title": call_title, "t0": time.time(), "error": "",
        "mode": "audio" if is_audio else ("gif" if gifq else "video"), "gif": gifq, "codec": acodec, "entry": entry,
        "_no_hist": body.get("_no_history") is True,   # v1.28 F3-04：仅本次批量任务的子任务为 True
        "job_id": str(body.get("_job_id") or ""),      # v1.30 INT-03-05：由 JOBS 任务派生时记录父任务 ID（统一视图去重）
        "thumb": _safe_thumb(body.get("thumb")),
    }
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return jsonify(ok=False, error="正在更新，暂时不能开始新的下载任务，等更新完成后再试"), 409
        with YT_LOCK:
            YT_TASKS[tid] = task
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
    task = {
        "id": tid, "state": "running", "phase": "remote", "percent": 0.0, "got": 0, "total": 0,
        "speed": 0, "eta": 0, "url": url, "stem": "qy_%s_audio" % tid,
        "out_name": "%s-音频.%s" % (safe_name(title), codec), "title": title, "t0": time.time(),
        "error": "", "mode": "audio", "codec": codec,
        "job_id": str(body.get("_job_id") or ""), "thumb": _safe_thumb(body.get("thumb")),
    }
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return jsonify(ok=False, error="正在更新，暂时不能开始新的下载任务，等更新完成后再试"), 409
        with YT_LOCK:
            YT_TASKS[tid] = task
    threading.Thread(target=_audio_remote_worker, args=(tid,), daemon=True).start()
    return jsonify(ok=True, taskId=tid)


@app.post("/api/reveal")
def reveal():
    body = request.get_json(silent=True) or {}
    raw_p = str(body.get("path") or "")
    f = os.path.basename(str(body.get("f") or ""))
    p = os.path.join(YT_CACHE, f)
    if raw_p:
        ap = os.path.abspath(raw_p)
        if not (ap.startswith(os.path.abspath(_dl_dir()) + os.sep) or ap.startswith(os.path.abspath(YT_CACHE) + os.sep)):
            return jsonify(ok=False, error="只能打开下载目录里的文件"), 400
        p = ap
    if (not f and not raw_p) or not (os.path.isfile(p) or os.path.isdir(p)):
        return jsonify(ok=False, error="文件不存在，可能已被清理"), 404
    try:
        _reveal_path(p)
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e)[:120])


def _yt_cancel_task(tid):
    """向 YT_TASKS 任务发出取消信号（progress hook 会抛 DownloadCancelled 中止底层下载）。
    已 done/error/canceled 的任务不会被取消覆盖。返回当前 state。"""
    with YT_LOCK:
        t = YT_TASKS.get(tid)
        if not t:
            return ""
        st = t.get("state")
        if st in ("done", "error", "canceled"):
            return st
        t["cancel"] = True
        return st


@app.post("/api/yt/task/<tid>/cancel")
def yt_task_cancel(tid):
    st = _yt_cancel_task(tid)
    if not st:
        return jsonify(ok=False, error="任务不存在或已过期"), 404
    return jsonify(ok=True, state=st, canceled=st not in ("done", "error", "canceled"))


@app.get("/api/yt/task/<tid>")
def yt_task(tid):
    task = YT_TASKS.get(tid)
    if not task:
        return jsonify(ok=False, error="任务不存在或已过期"), 404
    keys = ("state", "phase", "percent", "got", "total", "speed", "eta", "error", "file", "label", "title", "elapsed", "canceled")
    out = {k: task.get(k) for k in keys}
    out["ok"] = True
    out["taskId"] = tid
    out["elapsed"] = round(time.time() - task.get("t0", time.time()), 1)
    return jsonify(out)


# ---------- 解析 ----------

# ---------- v1.30 INT-03-02：统一内容模型（items / variants / capabilities / warnings） ----------
def _vendor_variant(v, i, default=False):
    v = v if isinstance(v, dict) else {}
    label = v.get("label") or v.get("quality") or ("原片" if i == 0 else ("档位 %d" % (i + 1)))
    out = {
        "id": "v%d" % i,
        "label": str(label),
        "codec": str(v.get("codec") or ""),
        "size": v.get("size") or 0,
        "size_text": str(v.get("size_text") or ""),
        "url": v.get("url") or "",
        "download": v.get("download") or "",
        "default": bool(default),
    }
    if v.get("quality"):
        out["quality"] = str(v.get("quality"))
    return out


def _yt_variant(f, i, default=False):
    f = f if isinstance(f, dict) else {}
    return {
        "id": "y%d" % i,
        "label": str(f.get("label") or ("档位 %d" % (i + 1))),
        "codec": str(f.get("codec") or ""),
        "height": int(f.get("height") or 0),
        "fps": int(round(f.get("fps") or 0)),
        "size": f.get("size") or 0,
        "size_text": str(f.get("size_text") or ""),
        "index": i,
        "download": "",
        "default": bool(default),
    }


def _finalize_parse(payload, url=""):
    """在统一解析出口补齐 v1.30 内容模型，同时保留全部旧字段（不修改 50 个 vendor parser）。"""
    if not isinstance(payload, dict) or not payload.get("ok"):
        return payload
    platform = str(payload.get("platform") or "")
    title = str(payload.get("title") or "未命名作品")
    base = safe_name(title)
    yt = payload.get("yt") if isinstance(payload.get("yt"), dict) else None
    parts = payload.get("parts") or []
    parts_kind = payload.get("parts_kind") or ""
    videos = payload.get("videos") or []
    qualities = payload.get("qualities") or []
    images = payload.get("images") or []
    music = payload.get("music") or ""

    video_items = []
    # 1) B 站多 P（yt 通道或 vendor 回退）：parts 就是独立视频内容
    if parts and parts_kind == "bili":
        for k, p in enumerate(parts):
            is_cur = bool(p.get("current"))
            variants = []
            vsrc = "bili_options"
            if is_cur and yt and (yt.get("formats") or []):
                yfmts = yt.get("formats") or []
                ydef = int(yt.get("default") or 0)
                variants = [_yt_variant(f, j, j == ydef) for j, f in enumerate(yfmts)]
                vsrc = "yt"
            elif is_cur and len(qualities) > 1:
                variants = [_vendor_variant(q, j, j == 0) for j, q in enumerate(qualities)]
                vsrc = "vendor"
            elif is_cur and videos and videos[0].get("url"):
                variants = [_vendor_variant(videos[0], 0, True)]
                vsrc = "vendor"
            meta = {
                "page": int(p.get("i") or (k + 1)),
                "cid": p.get("cid") or 0,
                "duration": int(p.get("duration") or 0),
                "url": p.get("url") or "",
                "current": is_cur,
                "variants_source": vsrc,
                "variants_deferred": (not variants),
                "audio_extract": True,
                "exec": {"kind": "bili-part", "page": int(p.get("i") or (k + 1)), "cid": p.get("cid") or 0},
            }
            if p.get("download"):
                meta["legacy_download"] = p.get("download")
            video_items.append({
                "id": "bili-p%d" % int(p.get("i") or (k + 1)),
                "type": "video",
                "title": str(p.get("title") or ("P%d" % (k + 1))),
                "url": p.get("url") or "",
                "thumbnail": "",
                "platform": platform,
                "index": k,
                "variants": variants,
                "metadata": meta,
            })
    # 2) yt 通道（YouTube 单条/播放列表、X 单条/多视频、TikTok）
    elif yt:
        yitems = [x for x in (yt.get("items") or []) if isinstance(x, dict)]
        src = yitems if len(yitems) > 1 else [None]
        for k, yi in enumerate(src):
            if yi is None:
                fmts = yt.get("formats") or []
                default = int(yt.get("default") or 0)
                it_title = title
                it_url = url
                thumb = payload.get("cover") or ""
                duration = int(yt.get("duration") or 0)
                xgif = bool(yt.get("xgif"))
                gif = bool(yt.get("gif"))
            else:
                fmts = yi.get("formats") or []
                default = int(yi.get("default") or 0)
                it_title = str(yi.get("title") or title)
                it_url = yi.get("url") or ""
                thumb = yi.get("cover") or ""
                duration = int(yi.get("duration") or 0)
                xgif = bool(yi.get("xgif"))
                gif = bool(yi.get("gif"))
            variants = [_yt_variant(f, j, j == default) for j, f in enumerate(fmts)]
            meta = {
                "duration": duration,
                "xgif": xgif,
                "gif": gif,
                "preview": (yi or {}).get("preview") or "",
                "audio_extract": True,
                "exec": {"kind": "yt", "sid": yt.get("sid") or "", "item": k},
            }
            video_items.append({
                "id": "yt-%d" % k,
                "type": "video",
                "title": it_title,
                "url": it_url,
                "thumbnail": thumb,
                "platform": platform,
                "index": k,
                "variants": variants,
                "metadata": meta,
            })
    # 3) vendor：videos[0] 主视频（qualities 是它的 variants），videos[1:] 是 video_list 独立视频
    elif videos or (qualities and any(isinstance(q, dict) and q.get("url") for q in qualities)):
        if videos:
            main = videos[0]
            if len(qualities) > 1:
                main_variants = [_vendor_variant(q, j, j == 0) for j, q in enumerate(qualities)]
            else:
                main_variants = [_vendor_variant(main, 0, True)]
            video_items.append({
                "id": "video-0", "type": "video", "title": title,
                "url": main.get("url") or "", "thumbnail": payload.get("cover") or "",
                "platform": platform, "index": 0, "variants": main_variants,
                "metadata": {"quality": str(main.get("quality") or ""), "audio_extract": True,
                             "exec": {"kind": "vendor", "url": main.get("url") or "", "download": main.get("download") or ""}},
            })
            for k, v in enumerate(videos[1:], start=1):
                vv = _vendor_variant(v, 0, True)
                video_items.append({
                    "id": "video-%d" % k, "type": "video",
                    "title": str(v.get("label") or ("视频 %d" % k)),
                    "url": v.get("url") or "", "thumbnail": "",
                    "platform": platform, "index": k, "variants": [vv],
                    "metadata": {"is_video_list": True, "audio_extract": True,
                                 "exec": {"kind": "vendor", "url": v.get("url") or "", "download": v.get("download") or ""}},
                })
        else:
            q0 = next((q for q in qualities if isinstance(q, dict) and q.get("url")), None)
            if q0:
                video_items.append({
                    "id": "video-0", "type": "video", "title": title,
                    "url": q0.get("url") or "", "thumbnail": payload.get("cover") or "",
                    "platform": platform, "index": 0,
                    "variants": [_vendor_variant(q0, 0, True)],
                    "metadata": {"audio_extract": True,
                                 "exec": {"kind": "vendor", "url": q0.get("url") or "", "download": q0.get("download") or ""}},
                })

    # 4) 图片（独立内容；GIF / 实况信息保留在 metadata）
    image_items = []
    for k, im in enumerate(images):
        if not isinstance(im, dict) or not im.get("src"):
            continue
        is_gif = bool(im.get("gif"))
        vlabel = "GIF" if is_gif else ("实况照片原图" if im.get("live") else "原图")
        image_items.append({
            "id": "image-%d" % k, "type": "image", "title": "图片 %d" % (k + 1),
            "url": im.get("raw") or "", "thumbnail": im.get("src") or "",
            "platform": platform, "index": k,
            "variants": [{"id": "orig", "label": vlabel, "codec": "", "size": 0, "size_text": "",
                          "url": im.get("raw") or "", "download": im.get("download") or "", "default": True}],
            "metadata": {"src": im.get("src") or "", "raw": im.get("raw") or "", "gif": is_gif,
                         "live": im.get("live") or "", "live_raw": im.get("live_raw") or "",
                         "has_live": bool(im.get("live"))},
        })

    # 5) 音频：独立音频内容（music 直链）；视频抽音轨是视频能力（audio_extract），不算独立内容
    audio_items = []
    if music:
        audio_items.append({
            "id": "audio-0", "type": "audio", "title": title + " 音频",
            "url": music, "thumbnail": payload.get("cover") or "",
            "platform": platform, "index": 0,
            "variants": [{"id": "a0", "label": "原始音频", "codec": "", "size": 0, "size_text": "",
                          "url": music, "download": music, "default": True}],
            "metadata": {"attached": bool(videos), "exec": {"kind": "vendor", "url": music}},
        })

    items = video_items + image_items + audio_items
    has_video = bool(video_items)
    has_images = bool(image_items)
    has_audio = bool(audio_items)
    groups = int(has_video) + int(has_images) + int(has_audio)
    if groups == 0:
        kind = "empty"
    elif groups > 1:
        kind = "mixed"
    elif has_video:
        kind = "video"
    elif has_images:
        kind = "images"
    else:
        kind = "audio"

    warnings = []
    for w in (payload.get("warnings") or []):
        if isinstance(w, dict):
            warnings.append(w)
    if payload.get("parts_fallback"):
        req = payload.get("p_requested") or 0
        warnings.append({
            "code": "parts_fallback", "requested": req, "current": payload.get("current") or 1,
            "message": "你请求的是 P%s，但这次只能按 vendor 回退解析到 P1；当前显示 P1。请在下方「分P列表」里手动选择其它分P后再下载，避免下错分P。" % req,
        })
    items_total = payload.get("items_total") or len(items) or 0
    try:
        items_total = int(items_total)
    except Exception:
        items_total = len(items)
    items_loaded = int(payload.get("items_loaded") or len(items))
    truncated = bool(payload.get("items_truncated")) or items_total > items_loaded
    if truncated and not any(w.get("code") == "items_truncated" for w in warnings):
        warnings.append({
            "code": "items_truncated", "loaded": items_loaded, "total": items_total, "can_continue": False,
            "message": "共 %d 个内容，当前仅加载 %d 个。" % (items_total, items_loaded),
        })

    audio_extract = any(bool((v.get("metadata") or {}).get("audio_extract")) for v in video_items)
    gif_cap = bool((yt or {}).get("gif") or (yt or {}).get("xgif")) or any(
        bool((v.get("metadata") or {}).get("gif") or (v.get("metadata") or {}).get("xgif")) for v in video_items)
    live_cap = any(bool((im.get("metadata") or {}).get("has_live")) for im in image_items)
    deferred = any(bool((v.get("metadata") or {}).get("variants_deferred")) for v in video_items)

    payload["kind"] = kind
    payload["items"] = items
    payload["capabilities"] = {
        "video": has_video,
        "images": has_images,
        "audio": has_audio,
        "audio_extract": audio_extract,
        "gif": gif_cap,
        "live": live_cap,
        "livp": live_cap,
        "cover": bool(payload.get("cover") or payload.get("covers")),
        "subtitles": False,
        "collections": bool((parts_kind == "bili" and len(parts) > 1) or (yt and len(yt.get("items") or []) > 1) or len(video_items) > 1),
        "variants_deferred": deferred,
    }
    payload["warnings"] = warnings
    payload["limits"] = {"items_loaded": items_loaded, "items_total": items_total, "truncated": truncated}
    return payload


@app.post("/api/parse")
def api_parse():
    body = request.get_json(silent=True) or {}
    text = (body.get("text") or "").strip()
    url = first_url(text)
    if not url:
        return jsonify(ok=False, error="没找到链接：把分享链接或整段文案贴进来就行。")

    if _is_yt(url):
        res = yt_parse(url)
        return jsonify(_finalize_parse(res, url) if res.get("ok") else res)
    bili_meta = None
    if _is_bili(url):
        # v1.29 / Sprint1A：B 站统一入口 ——
        #   ① 合集元数据（view）只取这一次，之后复用（不再在 attach_parts 里二次请求）；
        #   ② 先走 yt-dlp（只解析「当前 P」的清晰度/DASH；带不带 Cookie 都先试，yt-dlp 认 ?p=N）；
        #   ③ yt 不行（如彻底无 Cookie 被 412）才回退 vendor；回退时不再重复取 view、也不再用 vendor 预取全部分P直链。
        bili_meta = _bili_meta(url)
        try:
            r_yt = yt_parse(url)
            if r_yt.get("ok"):
                try:
                    r_yt = _bili_attach_parts(r_yt, url, None, bili_meta)
                except Exception:
                    pass
                return jsonify(_finalize_parse(r_yt, url))
        except Exception:
            pass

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
        code = str(d.get("error_code") or "")
        res = {"ok": False, "error": friendly(msg), "code": code}
        hint = COOKIE_ERROR_HINTS.get(code.upper())
        if hint:
            key, who = hint
            res["error"] = (f"{who}这条需要登录态：打开清影右上角「关于清影 → 登录态」，把 {who} 的 Cookie 粘进去点保存，"
                            "即刻生效，不用改文件、不用重启。")
            res["cookie_platform"] = key
        return jsonify(res)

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
            "live_raw": live or "",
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

    # v1.26：部分平台（如 B 站 720P）解析结果不带 size —— 补探测并统一 size / size_text
    _fill_sizes(videos + qualities)

    platform = dd.get("platform") or ""
    # 这次解析能达到的最高档（给 B 站判断「配了登录态却只到 720P」用）
    top_h = 0
    for lab in [q.get("label") for q in qualities] + [v.get("quality") for v in videos]:
        s = str(lab or "")
        m = re.search(r"(\d{3,4})\s*[Pp]", s)
        if m:
            top_h = max(top_h, int(m.group(1)))
        elif re.search(r"4K|2160", s, re.I):
            top_h = max(top_h, 2160)
    payload = dict(
        ok=True,
        platform=platform,
        cookie_tip=_cookie_tip(platform, top_h),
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
    # v1.28：图集的「封面」往往就是第一张图 —— 标记出来，前端不再多放一个重复的「下载封面」按钮
    try:
        payload["cover_same"] = bool(cover_raw) and any((im.get("raw") or "") == cover_raw for im in images)
    except Exception:
        payload["cover_same"] = False
    # v1.29：B 站 → 用解析入口那一次 view 元数据收尾（不重复请求 view）；此处是 vendor 回退通道
    if _is_bili(url):
        try:
            payload = _bili_attach_parts(payload, url, dd, bili_meta if bili_meta is not None else {}, fallback=True)
        except Exception:
            pass
    return jsonify(_finalize_parse(payload, url))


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


# ---------- v1.20：下载记录（本地文件留档，可重新下载 / 打开位置 / 删除） ----------
HIST_FILE = os.path.join(CACHE_DIR, "downloads.json")
HIST_LOCK = threading.Lock()


def _hist_load():
    try:
        with open(HIST_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _hist_save(items):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = HIST_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items[:300], f, ensure_ascii=False)
        os.replace(tmp, HIST_FILE)
    except Exception:
        pass


def _hist_thumb_of(src):
    """v1.31：下载记录缩略图来源。优先任务自带的 thumb；图片类任务取第一张原图链接
    （记录仍按原始链接/图集记为一条，不拆成单张图片记录）。只接受 http(s) 或本机 /api/ 地址。"""
    if not isinstance(src, dict):
        return ""
    t = _safe_thumb(src.get("thumb") or "")
    if t:
        return t
    urls = src.get("urls") if isinstance(src.get("urls"), list) else []
    for u in urls:
        t = _safe_thumb(u)
        if t:
            return t
    return _safe_thumb(src.get("url") or "") if src.get("media_kind") == "image" else ""


def _hist_add(rec):
    """v1.30 INT-03-03：写入下载记录。
    - 同一任务+同一文件路径不重复写入（父/子/重试不会产生重复记录）；
    - 相同 id 的不同文件（如 B 站多 P 同一父 job）自动分配稳定唯一记录 id（jid-2…），并保留 task_id。"""
    with HIST_LOCK:
        items = _hist_load()
        rid = str(rec.get("id") or "")
        rpath = rec.get("path") or rec.get("file") or ""
        key = (rid, rpath)
        for it in items:
            if (str(it.get("id") or ""), it.get("path") or it.get("file") or "") == key and rid:
                return it
        rec = dict(rec)
        if not rec.get("task_id"):
            rec["task_id"] = rid
        used = set(str(it.get("id") or "") for it in items)
        if rid in used or not rid:
            base = rid or uuid.uuid4().hex[:10]
            n = 2
            while "%s-%d" % (base, n) in used:
                n += 1
            rec["id"] = "%s-%d" % (base, n)
        rec.setdefault("at", int(time.time()))
        items.insert(0, rec)
        _hist_save(items)
        return rec


def _hist_find(hid):
    hid = str(hid or "")
    if not hid:
        return None
    for it in _hist_load():
        if str(it.get("id") or "") == hid:
            return it
    return None


def _hist_target(it):
    p = str(it.get("path") or "")
    if not p and it.get("file"):
        p = os.path.join(YT_CACHE, os.path.basename(str(it.get("file") or "")))
    return p


def _path_root(p):
    """返回 p 所属的允许根目录；不在下载目录/缓存目录内则返回空（防止路径穿越/任意文件读取）。"""
    if not p:
        return ""
    try:
        ap = os.path.abspath(p)
        for r in (os.path.abspath(_dl_dir()), os.path.abspath(YT_CACHE)):
            try:
                if os.path.commonpath([ap, r]) == r:
                    return r
            except ValueError:
                continue
    except Exception:
        pass
    return ""


def _reveal_path(p):
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", p])
    elif os.name == "nt":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(p)]) if os.path.isfile(p) else subprocess.Popen(["explorer", os.path.normpath(p)])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(p) if os.path.isfile(p) else p])


def _dir_stats(p):
    cnt = 0
    size = 0
    try:
        for fn in os.listdir(p):
            fp = os.path.join(p, fn)
            if os.path.isfile(fp):
                cnt += 1
                try:
                    size += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        pass
    return cnt, size


_HIST_IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp")


def _hist_first_image(p):
    """v1.31：记录对应本机文件里的首张图片（文件本身就是图片 / 图集目录里的第一张图）。"""
    try:
        if os.path.isfile(p) and p.lower().endswith(_HIST_IMG_EXT):
            return p
        if os.path.isdir(p):
            for fn in sorted(os.listdir(p)):
                fp = os.path.join(p, fn)
                if os.path.isfile(fp) and fn.lower().endswith(_HIST_IMG_EXT):
                    return fp
    except OSError:
        pass
    return ""


def _hist_thumb_src(row, p, root):
    """v1.31：下载记录缩略图地址。优先记录里的资源链接（走本机图片代理），其次本机已下载的图片文件；
    都没有（音频、已清理、视频无封面）返回空串，由前端显示默认图标。"""
    t = _safe_thumb(row.get("thumb") or "")
    if t:
        return proxied(t, inline=True) if t.lower().startswith("http") else t
    if p and root and row.get("exists") and _hist_first_image(p):
        return "/api/history/thumb?" + urllib.parse.urlencode({"id": str(row.get("id") or "")})
    return ""


@app.get("/api/history/thumb")
def history_thumb():
    """只读本机下载目录/缓存里的图片文件（不接受外部地址，防止被当作任意文件读取）。"""
    rec = _hist_find(request.args.get("id"))
    if not rec:
        return ("", 404)
    p = _hist_target(rec)
    fp = _hist_first_image(p) if (p and _path_root(p)) else ""
    if not fp or not _path_root(fp):
        return ("", 404)
    try:
        return send_from_directory(os.path.dirname(fp), os.path.basename(fp), conditional=True, max_age=3600)
    except Exception:
        return ("", 404)


@app.get("/api/history")
def history_list():
    items = []
    for it in _hist_load():
        row = dict(it)
        p = _hist_target(row)
        root = _path_root(p)
        if p and root and not row.get("path"):
            # WIN-05-FIX D6：缓存型产物（yt 单条 / gallery ZIP）的历史记录里只有 file（缓存内文件名）、path 为空。
            # 这里把解析后的真实路径回填到响应的 path，使 exists / size / path 三者指向同一个文件（不改存储格式）。
            row["path"] = p
        row["is_dir"] = False
        row["missing_reason"] = ""
        if not p:
            row["exists"] = False
            row["missing_reason"] = "记录缺少文件信息"
        elif not root:
            # 旧记录可能指向已切换的下载目录：不暴露/不访问，明确提示
            row["exists"] = False
            row["missing_reason"] = "文件不在当前下载目录或缓存中"
        elif os.path.isdir(p):
            row["exists"] = True
            row["is_dir"] = True
            row["file_count"], sz = _dir_stats(p)
            row["size"] = sz
        elif os.path.isfile(p):
            row["exists"] = True
            try:
                row["size"] = os.path.getsize(p)
            except OSError:
                pass
        else:
            row["exists"] = False
            row["missing_reason"] = "文件已清理"
        try:
            row["thumb_src"] = _hist_thumb_src(row, p, root)
        except Exception:
            row["thumb_src"] = ""
        items.append(row)
    return jsonify(ok=True, items=items)


def _hist_delete_target(rec):
    """按记录删除真实文件；图集目录只删除其中的图片文件，不碰用户额外放入的文件。返回 (removed, kept, err)。"""
    p = _hist_target(rec)
    if not p or not _path_root(p):
        return 0, 0, "路径不在允许目录"
    try:
        if os.path.isdir(p):
            if rec.get("kind") != "images":
                return 0, 0, "目录类型记录不允许整目录删除"
            removed = kept = 0
            img_ext = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".heic", ".mp4", ".mov")
            for fn in list(os.listdir(p)):
                fp = os.path.join(p, fn)
                if os.path.isfile(fp) and fn.lower().endswith(img_ext):
                    try:
                        os.remove(fp)
                        removed += 1
                    except OSError:
                        kept += 1
                else:
                    kept += 1
            try:
                if not os.listdir(p):
                    os.rmdir(p)
            except OSError:
                pass
            return removed, kept, ""
        if os.path.isfile(p):
            os.remove(p)
            return 1, 0, ""
        return 0, 0, ""
    except OSError as e:
        return 0, 0, str(e)[:80]


@app.post("/api/history/delete")
def history_delete():
    body = request.get_json(silent=True) or {}
    hid = str(body.get("id") or "")
    if not hid:
        return jsonify(ok=False, error="缺少记录 ID"), 400
    target = None
    with HIST_LOCK:
        keep = []
        for it in _hist_load():
            if str(it.get("id") or "") == hid:
                target = it
            else:
                keep.append(it)
        if target is not None:
            _hist_save(keep)
    if target is None:
        return jsonify(ok=False, error="记录不存在"), 404
    # WIN-05-FIX D6：删除记录前确认没有别的记录还指向同一个真实文件（例如同一条 yt 任务产生的多个视图）；
    # 有引用时只删记录、保留文件，绝不误删其他任务仍在用的产物。
    try:
        tp = os.path.abspath(_hist_target(target)) if _hist_target(target) else ""
    except Exception:
        tp = ""
    shared = 0
    if tp:
        for it in keep:
            try:
                op = _hist_target(it)
                if op and os.path.abspath(op) == tp:
                    shared += 1
            except Exception:
                pass
    if shared:
        return jsonify(ok=True, removed=0, kept=1,
                       note="文件仍被其他 %d 条历史记录引用，已保留不删除" % shared)
    removed, kept, err = _hist_delete_target(target)
    out = {"ok": True, "removed": removed, "kept": kept}
    if err:
        out["note"] = "文件未删除：" + err
    elif kept:
        out["note"] = "目录内还有 %d 个非图集文件，已保留" % kept
    return jsonify(out)


@app.post("/api/history/open")
def history_open():
    """按历史记录 ID 打开文件位置（前端不得传任意路径）。"""
    body = request.get_json(silent=True) or {}
    hid = str(body.get("id") or "")
    rec = _hist_find(hid)
    if not rec:
        return jsonify(ok=False, error="记录不存在"), 404
    p = _hist_target(rec)
    if not p or not _path_root(p):
        return jsonify(ok=False, error="文件不在当前下载目录或缓存中，无法打开"), 400
    if not (os.path.isfile(p) or os.path.isdir(p)):
        return jsonify(ok=False, error="文件不存在，可能已被清理"), 404
    try:
        _reveal_path(p)
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e)[:120])


@app.get("/api/history/download")
def history_download():
    """按历史记录 ID 重新下载（只信任服务端记录中的路径，不接受前端路径）。"""
    hid = str(request.args.get("id") or "")
    rec = _hist_find(hid)
    if not rec:
        return jsonify(ok=False, error="记录不存在"), 404
    p = _hist_target(rec)
    if not p or not _path_root(p):
        return jsonify(ok=False, error="文件不在当前下载目录或缓存中，无法重新下载"), 400
    if os.path.isdir(p):
        return jsonify(ok=False, error="这是图集文件夹，不能作为单文件重新下载；请点「打开位置」查看（或重新打包 ZIP）"), 409
    if not os.path.isfile(p):
        src = rec.get("source_url") or ""
        msg = "原文件已清理，无法直接重新下载" + ("；可回到主页重新解析原链接" if src else "（旧记录没有保存原链接，请重新解析）")
        return jsonify(ok=False, error=msg, source_url=src), 404
    name = str(rec.get("name") or os.path.basename(p))
    if not os.path.splitext(name)[1]:
        name += os.path.splitext(p)[1]
    try:
        return send_from_directory(os.path.dirname(p), os.path.basename(p), as_attachment=True, download_name=name, max_age=0)
    except Exception as e:
        return jsonify(ok=False, error="读取文件失败：" + str(e)[:80]), 500


@app.post("/api/gallery/zip")
def gallery_zip():
    """把图集（或封面候选）在本机打包成 ZIP 放进缓存目录，返回 /api/local 下载地址。"""
    import zipfile
    body = request.get_json(silent=True) or {}
    raw = [u for u in (body.get("urls") or []) if isinstance(u, str) and u][:60]
    base = safe_name(body.get("name") or "清影图集", "gallery")
    urls = []
    for u in raw:
        if u.startswith("/api/media") or u.startswith("/api/download"):
            try:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
                u = (q.get("url") or [""])[0]
            except Exception:
                continue
        if u.startswith("http"):
            urls.append(u)
    if not urls:
        return jsonify(ok=False, error="没有可打包的图片"), 400
    sid = _begin_sync_task("gallery-zip")
    if sid is None:
        return _update_blocked_error()
    try:
        return _gallery_zip_run(zipfile, body, base, urls)
    finally:
        _end_sync_task(sid)


def _gallery_zip_run(zipfile, body, base, urls):
    os.makedirs(YT_CACHE, exist_ok=True)
    tid = uuid.uuid4().hex[:8]
    fname = "qy_zip_%s.zip" % tid
    out = os.path.join(YT_CACHE, fname)
    okn = 0
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            for i, u in enumerate(urls):
                try:
                    r = requests.get(u, timeout=20, headers={"User-Agent": UA, "Referer": referer_for(u)})
                    if r.status_code != 200 or not r.content:
                        continue
                    ct = (r.headers.get("Content-Type") or "").lower()
                    ext = ".png" if "png" in ct else (".webp" if "webp" in ct else (".gif" if "gif" in ct else ".jpg"))
                    z.writestr("%s/%02d%s" % (base, i + 1, ext), r.content)
                    okn += 1
                except Exception:
                    continue
    except Exception as e:
        try:
            os.remove(out)
        except OSError:
            pass
        return jsonify(ok=False, error="打包失败：%s" % str(e)[:80]), 500
    if okn == 0:
        try:
            os.remove(out)
        except OSError:
            pass
        return jsonify(ok=False, error="图片都没下载下来（可能已过期或需要登录态）"), 502
    size = os.path.getsize(out)
    dl_name = base + ".zip"
    _hist_add({"id": tid, "file": fname, "name": dl_name, "title": base,
               "platform": str(body.get("platform") or ""), "size": size,
               "thumb": _safe_thumb(urls[0] if urls else ""),
               "at": int(time.time()), "kind": "zip"})
    return jsonify(ok=True, count=okn, size=size, file=fname,
                   download="/api/local?" + urllib.parse.urlencode({"f": fname, "name": dl_name}))


@app.post("/api/bili/part")
def bili_part():
    """v1.28：分P 里单独拿某一 P 的清晰度（yt-dlp 按 ?p=N 解析），返回 sid + formats，供 /api/yt/start 下载。"""
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    if not _is_bili(url):
        return jsonify(ok=False, error="不是 B 站链接"), 400
    try:
        r = yt_parse(url)
    except Exception as e:
        return jsonify(ok=False, error="解析失败：%s" % str(e)[:60]), 500
    if not r.get("ok"):
        return jsonify(ok=False, error=r.get("error") or "这一 P 解析失败"), 502
    y = r.get("yt") or {}
    fmts = [{k: f.get(k) for k in ("label", "codec", "size", "size_text", "spec", "note", "height",
                                    "preview", "preview_mute")}
            for f in (y.get("formats") or [])]
    return jsonify(ok=True, sid=y.get("sid") or "", formats=fmts,
                   default=int(y.get("default") or 0),
                   title=r.get("title") or "", duration=y.get("duration") or 0)


@app.get("/api/live/livp")
def live_livp():
    """v1.28：把实况照片打成 .livp（ZIP：主图 + 动轨 .mov），给 iPhone「文件」/ 相册识别用。"""
    import io
    import zipfile
    img = (request.args.get("img") or "").strip()
    live = (request.args.get("live") or "").strip()
    name = safe_name(request.args.get("name") or "清影实况", "实况")
    idx = re.sub(r"[^0-9A-Za-z_-]", "", (request.args.get("i") or ""))[:6]
    if not (img.startswith("http") and live.startswith("http")):
        return jsonify(ok=False, error="缺少图片或实况地址"), 400
    sid = _begin_sync_task("live-livp")
    if sid is None:
        return _update_blocked_error()
    try:
        try:
            ra = requests.get(img, timeout=30, headers={"User-Agent": UA, "Referer": referer_for(img)})
            rb = requests.get(live, timeout=60, headers={"User-Agent": UA, "Referer": referer_for(live)})
        except Exception as e:
            return jsonify(ok=False, error="下载源文件失败：%s" % str(e)[:60]), 502
        if ra.status_code != 200 or rb.status_code != 200 or not ra.content or not rb.content:
            return jsonify(ok=False, error="源文件获取失败（图片 %s / 视频 %s）" % (ra.status_code, rb.status_code)), 502
        ct = (ra.headers.get("Content-Type") or "").lower()
        img_ext = ".heic" if ("heic" in ct or img.lower().split("?")[0].endswith((".heic", ".heif"))) else ".jpg"
        inner = "IMG_%04d" % (int(idx) if idx.isdigit() else 1)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
            z.writestr(inner + img_ext, ra.content)
            z.writestr(inner + ".mov", rb.content)
        data = buf.getvalue()
        fname = "%s%s.livp" % (name, ("-" + idx) if idx else "")
        return Response(data, mimetype="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + urllib.parse.quote(fname),
            "Content-Length": str(len(data)),
            "Cache-Control": "no-store",
        })
    finally:
        _end_sync_task(sid)


@app.post("/api/yt/playlist")
def yt_playlist():
    """合集 / 分P / 播放列表：用 yt-dlp 只抓列表（不下载），返回前 limit 条 {title,url,duration}。"""
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    try:
        limit = max(1, min(50, int(body.get("limit") or 20)))
    except Exception:
        limit = 20
    try:
        offset = max(0, int(body.get("offset") or 0))
    except Exception:
        offset = 0
    if not url or not re.match(r"^https?://", url):
        return jsonify(ok=False, error="链接不对"), 400
    try:
        import yt_dlp
    except Exception:
        return jsonify(ok=False, error="没有安装 yt-dlp"), 500
    opts = _yt_base_opts()
    opts["noplaylist"] = False
    opts["playliststart"] = offset + 1
    opts["playlistend"] = offset + limit
    opts["extract_flat"] = "in_playlist"
    opts["skip_download"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as e:
        return jsonify(ok=False, error=_yt_err_msg(e, url)), 502
    raw = (info.get("entries") or [])[:limit]
    consumed = len(raw)
    entries = []
    for e in raw:
        if not e:
            continue
        eurl = e.get("webpage_url") or e.get("url") or ""
        if eurl and not eurl.startswith("http") and e.get("id"):
            eurl = ("https://www.youtube.com/watch?v=" + str(e.get("id"))) if "youtube" in url else eurl
        if not eurl:
            continue
        entries.append({"title": (e.get("title") or "")[:120], "url": eurl,
                        "duration": int(e.get("duration") or 0)})
    if not entries and offset == 0 and info.get("webpage_url"):
        entries = [{"title": (info.get("title") or "")[:120], "url": info.get("webpage_url"),
                    "duration": int(info.get("duration") or 0)}]
    try:
        total = int(info.get("playlist_count") or 0)
    except Exception:
        total = 0
    next_offset = offset + consumed
    if total:
        has_more = total > next_offset
    elif info.get("entries"):
        has_more = consumed >= limit
    else:
        has_more = False
        if total == 0 and offset == 0:
            total = len(entries)
    return jsonify(ok=True, title=(info.get("title") or "")[:120], count=len(entries),
                   entries=entries, is_playlist=bool(info.get("entries")),
                   offset=offset, limit=limit, next_offset=next_offset,
                   has_more=bool(has_more), total=total)


# ---------- v1.23：下载目录设置 + 批量下载任务表（/api/jobs） ----------
SETTINGS_FILE = os.path.join(CACHE_DIR, "settings.json")
JOBS = {}
JOBS_ORDER = []
JOBS_LOCK = threading.Lock()
JOBS_MAX = 300
# v1.30 INT-03-03：统一任务编排
JOB_CONC_DEFAULT = 3
_JOB_SEM = threading.BoundedSemaphore(max(1, int(os.environ.get("QINGYING_JOB_CONC") or JOB_CONC_DEFAULT)))
_IMG_DIR_LOCK = threading.Lock()
# B 站三级并发改为模块级共享信号量：无论单任务多 P 还是批量页拆分的单 P 子任务，都受同一组上限约束（4/2/1）
_BILI_SEM_RES = threading.Semaphore(4)
_BILI_SEM_DL = threading.Semaphore(2)
_BILI_SEM_MIX = threading.Semaphore(1)


class _JobCancelled(Exception):
    pass


def _job_dest_allowed(p):
    """image 子任务目标目录必须位于下载目录、缓存 yt 目录或 CACHE_DIR/zip_work_* 内。"""
    if not p:
        return False
    try:
        ap = os.path.abspath(p)
        roots = [os.path.abspath(_dl_dir()), os.path.abspath(YT_CACHE)]
        for r in roots:
            try:
                if os.path.commonpath([ap, r]) == r:
                    return True
            except ValueError:
                pass
        cache = os.path.abspath(CACHE_DIR)
        try:
            if os.path.commonpath([ap, cache]) == cache:
                rel = os.path.relpath(ap, cache)
                return rel.split(os.sep)[0].startswith("zip_work_")
        except ValueError:
            pass
    except Exception:
        pass
    return False


def _default_dl_dir():
    base = ""
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                v, _t = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")
                base = os.path.expandvars(v)
        except Exception:
            base = ""
    if not base:
        base = os.path.join(os.path.expanduser("~"), "Downloads")
    if not os.path.isdir(base):
        base = os.path.expanduser("~")
    return base


def _read_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _dl_dir():
    s = _read_settings()
    p = (s.get("download_dir") or "").strip() or _default_dl_dir()
    return p


def _ensure_dir(p):
    try:
        os.makedirs(p, exist_ok=True)
        # v1.30 INT-04-02：已存在的目录也要确认真的可写（只读目录 os.makedirs 不会报错）
        return os.access(p, os.W_OK | os.X_OK)
    except OSError:
        return False


def _io_err_text(e):
    """把常见文件系统异常转成用户能看懂的原因（下载目录不可写 / 磁盘空间不足），其它异常返回空串。"""
    en = getattr(e, "errno", None)
    if isinstance(e, PermissionError) or en in (errno.EACCES, errno.EPERM, errno.EROFS):
        return "下载目录不可写（无写入权限）"
    if en == errno.ENOSPC:
        return "磁盘空间不足"
    return ""


@app.get("/api/settings")
def settings_get():
    s = _read_settings()
    return jsonify(ok=True, download_dir=_dl_dir(), default_download_dir=_default_dl_dir(), exists=os.path.isdir(_dl_dir()))


@app.post("/api/settings")
def settings_set():
    body = request.get_json(silent=True) or {}
    s = _read_settings()
    if "download_dir" in body:
        p = str(body.get("download_dir") or "").strip()
        if not p:
            s.pop("download_dir", None)
        else:
            if not os.path.isabs(p):
                return jsonify(ok=False, error="请填绝对路径，例如 D:\\下载\\清影"), 400
            if not _ensure_dir(p):
                return jsonify(ok=False, error="这个目录建不了 / 没有写权限"), 400
            s["download_dir"] = p
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False)
    except OSError as e:
        return jsonify(ok=False, error="保存设置失败：%s" % str(e)[:60]), 500
    return jsonify(ok=True, download_dir=_dl_dir(), default_download_dir=_default_dl_dir())


# WIN-05-FIX D5：任务状态「对外口径」的唯一映射点。
# 内部记录仍用 queued / running / done / error / canceled / partial（取消是 canceled，一个 l）；
# 对外 API（/api/jobs、/api/jobs/<id>、/api/jobs/<id>/retry|cancel 的返回、/api/bili/batch、/api/tasks 的 jobs）
# 统一发布 queued / running / done / failed / cancelled / partial（failed、cancelled 双写、两个 l）。
# 分 P / 子任务项自己的 state 本来就按对外口径记（done / failed / cancelled），不受此映射影响。
JOB_STATUS_PUBLIC = {"error": "failed", "canceled": "cancelled"}


def _pub_status(st):
    s = str(st or "queued")
    return JOB_STATUS_PUBLIC.get(s, s)


def _job_pub(j):
    keep = ("id", "kind", "title", "platform", "quality", "progress", "message", "error",
            "name", "path", "dir", "size", "createdAt", "finishedAt")
    st = _pub_status(j.get("status"))
    out = {k: j.get(k) for k in keep}
    out["status"] = st
    out["parent_id"] = j.get("parent_id") or ""
    out["item_id"] = j.get("item_id") or ""
    out["error_code"] = j.get("error_code") or ""
    out["selected_variant"] = j.get("selected_variant") or j.get("quality") or ""
    out["output_files"] = list(j.get("output_files") or ([j.get("path")] if j.get("path") else []))
    out["created_at"] = j.get("created_at") or j.get("createdAt") or 0
    out["started_at"] = j.get("started_at") or 0
    out["finished_at"] = j.get("finished_at") or j.get("finishedAt") or 0
    out["attempt"] = int(j.get("attempt") or 0)
    out["retry_of"] = j.get("retry_of") or ""
    out["children"] = list(j.get("children") or [])
    out["total"] = len(out["children"]) if j.get("kind") == "group" else 1
    out["thumb"] = j.get("thumb") or ""
    out["superseded"] = bool(j.get("superseded"))
    # WIN-05-FIX 补充（D1 幂等）：对外的「这个任务现在还能不能重试」。旧代次 / 分 P 已被重试接替的任务为 false，
    # 前端据此不显示重试按钮（后端在 _retry_single 里同样会拒绝，双保险）。
    try:
        out["retryable"] = bool(_job_retryable(j))
    except Exception:
        out["retryable"] = False
    out["group_type"] = j.get("group_type") or ""
    out["group_mode"] = j.get("group_mode") or ""
    out["mode"] = j.get("mode") or ""
    out["done"] = j.get("done")
    out["failed"] = j.get("failed")
    out["cancelled"] = j.get("cancelled")
    return out


def _job_update(jid, **kw):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return None
        j.update(kw)
        return j


def _job_canceled(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        return bool(j and j.get("cancel"))


def _unwrap_url(u):
    u = str(u or "")
    if u.startswith("/api/media") or u.startswith("/api/download") or u.startswith("/api/local"):
        try:
            q = urllib.parse.parse_qs(urllib.parse.urlparse(u).query)
            if q.get("url"):
                return q["url"][0]
        except Exception:
            pass
    return u


def _ext_from(u, ct):
    path = urllib.parse.urlparse(u).path.lower()
    for e in (".mp4", ".mov", ".webm", ".mkv", ".m4v", ".mp3", ".m4a", ".flac", ".gif", ".jpg", ".jpeg", ".png", ".webp"):
        if path.endswith(e):
            return e
    ct = (ct or "").lower()
    if "video/mp4" in ct: return ".mp4"
    if "audio/mpeg" in ct: return ".mp3"
    if "audio/mp4" in ct or "audio/x-m4a" in ct: return ".m4a"
    if "gif" in ct: return ".gif"
    if "webp" in ct: return ".webp"
    if "png" in ct: return ".png"
    if "jpeg" in ct or "jpg" in ct: return ".jpg"
    return ".mp4"


def _unique_path(folder, name):
    base, ext = os.path.splitext(name)
    p = os.path.join(folder, name)
    i = 2
    while os.path.exists(p):
        p = os.path.join(folder, "%s (%d)%s" % (base, i, ext))
        i += 1
    return p


def _finish_job_ok(jid, path, name, platform, title, kind, size=None):
    try:
        sz = size if size is not None else os.path.getsize(path)
    except OSError:
        sz = 0
    try:
        with JOBS_LOCK:
            jj = dict(JOBS.get(jid) or {})
        _hist_add({"id": jid, "task_id": jid, "parent_id": jj.get("parent_id") or "",
                   "item_id": jj.get("item_id") or "", "file": "", "path": path, "name": name,
                   "title": title or name, "platform": platform or "", "size": sz,
                   "at": int(time.time()), "kind": kind,
                   "source_url": jj.get("source_url") or "",
                   "thumb": _hist_thumb_of(jj),
                   "selected_variant": jj.get("selected_variant") or jj.get("quality") or ""})
    except Exception:
        pass
    _job_update(jid, status="done", progress=100, message="已完成", path=path, name=name,
                size=sz, finishedAt=int(time.time()), finished_at=int(time.time()), error="",
                output_files=[path], error_code="")


def _run_vendor_job(jid):
    with JOBS_LOCK:
        j = dict(JOBS[jid])
    folder = _dl_dir()
    if not _ensure_dir(folder):
        _job_update(jid, status="error", error="下载目录不可写：" + folder, message="下载目录不可写", finishedAt=int(time.time()))
        return
    url = _unwrap_url(j.get("url") or "")
    title = j.get("title") or "video"
    want_ext = os.path.splitext(j.get("filename") or "")[1]
    out = None
    out_id = None
    out_fd = None
    out_fd_handed = False     # v1.28 F3-05-R3：fd 是否已交给 os.fdopen（一旦交给它，失败后的归属就不再确定）
    done_ok = False

    def _close_out_fd():
        # v1.28 F3-05-R3：返回 True=已确认本任务不再持有/无需再关 FD；False=无法安全确认，调用方不得删除文件。
        # fd 先从状态里清零再处理 → 同一个编号最多操作一次。
        nonlocal out_fd
        fd, out_fd = out_fd, None
        if fd is None:
            return True
        if not out_fd_handed:
            # 创建阶段（尚未交给 fdopen）：fd 只可能在 fstat 失败后留给清理，删除/关闭权仍在本次调用
            try:
                os.close(fd)
                return True
            except OSError as ce:
                return getattr(ce, "errno", None) == errno.EBADF
        # fd 已交给 os.fdopen 且它抛了异常：可能已被它关闭，随后同编号被其它线程/资源复用。
        # 因此不能仅凭编号 os.close —— 先用 fstat 核对这个编号是否仍指向本次创建的那个文件。
        if out_id is None:
            return False
        try:
            st = os.fstat(fd)
        except OSError as fe:
            if getattr(fe, "errno", None) == errno.EBADF:
                return True              # fd 已关闭（无 fd 需要释放），也绝不再次按编号 close
            return False
        if (st.st_dev, st.st_ino) != out_id:
            return False                 # 编号已被复用为其它资源：绝不关闭它
        try:
            os.close(fd)
            return True
        except OSError as ce:
            return getattr(ce, "errno", None) == errno.EBADF   # EBADF=已关闭；其它错误=无法确认，交调用方按清理失败处理

    def _drop_partial_out():
        # v1.28 F3-05：只清理本次以 O_EXCL 独占创建、且身份仍属于本任务的文件；
        # 写入全程使用最初创建的 fd（不再按路径重开），身份以创建时 fstat 的 (st_dev, st_ino) 为准；
        # 路径不存在 → 视为已无残件；身份不符 / 未知 / FD 未确认关闭 → 不删，返回 False 让调用方记录残件诊断。
        if not _close_out_fd():
            return False
        if not out:
            return True
        if out_id is None:
            # v1.28 F3-05-R2：创建后 fstat 失败 → 无法证明清理时路径仍指向本任务的文件，绝不按路径删除。
            return False
        try:
            st = os.lstat(out)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if (st.st_dev, st.st_ino) != out_id:
            return True
        try:
            os.unlink(out)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    try:
        with requests.get(url, stream=True, timeout=30, headers={"User-Agent": UA, "Referer": referer_for(url)}) as r:
            if r.status_code != 200:
                _job_update(jid, status="error", error="HTTP %s" % r.status_code, message="下载失败", finishedAt=int(time.time()))
                return
            ext = want_ext or _ext_from(url, r.headers.get("Content-Type"))
            _base = safe_name(j.get("filename") or title)
            # v1.30 INT-03-04：filename 已带同名扩展名时不再重复拼接（避免「标题.mp4.mp4」）
            name = _base if (want_ext and _base.lower().endswith(want_ext.lower())) else (_base + ext)
            # v1.28 F3-05：原子独占创建（O_CREAT|O_EXCL）占位，证明输出文件归本任务所有；
            # 命名序列与 _unique_path 完全一致（name、name (2)、…），不改全局 _unique_path。
            vbase, vext = os.path.splitext(name)
            vn = 1
            while out is None:
                cand = os.path.join(folder, name if vn == 1 else "%s (%d)%s" % (vbase, vn, vext))
                try:
                    fd = os.open(cand, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    vn += 1
                    continue
                out = cand          # 立即登记：后续 fstat / fdopen 异常也能关闭 fd 并安全清理占位文件
                out_fd = fd
                ost = os.fstat(fd)
                out_id = (ost.st_dev, ost.st_ino)

            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            out_fd_handed = True             # v1.28 F3-05-R3：交给 fdopen 后归属不再确定（失败时由 _close_out_fd 核对身份）
            f = os.fdopen(out_fd, "wb")      # v1.28 F3-05-R1：保留最初 fd 直接写入，不再 open(out,"wb") 重开路径
            out_fd = None                    # fd 所有权移交给 f
            with f:
                for chunk in r.iter_content(256 * 1024):
                    if not chunk:
                        continue
                    if _job_canceled(jid):
                        f.close()
                        cleaned = _drop_partial_out()
                        _job_update(jid, status="canceled", message="已取消",
                                    error="" if cleaned else "残件清理失败，下载目录可能残留：%s" % os.path.basename(out),
                                    finishedAt=int(time.time()))
                        return
                    f.write(chunk)
                    got += len(chunk)
                    pct = (got * 100 // total) if total else 0
                    _job_update(jid, progress=pct, message=("正在下载 %d%%" % pct) if total else ("已下载 %.1f MB" % (got / 1048576)))
        done_ok = True
        _finish_job_ok(jid, out, os.path.basename(out), j.get("platform"), title,
                       j.get("media_kind") or "video", got)
    except Exception as e:
        _friendly = _io_err_text(e)
        if out is not None and not done_ok and not _drop_partial_out():
            # 清理失败：保留原始错误，同时留下可诊断信息（不伪装成清理成功）
            _job_update(jid, status="error", error=((_friendly or str(e)[:100]) + "（残件未清理：%s）" % os.path.basename(out))[:200],
                        message="下载失败", finishedAt=int(time.time()))
            return
        _job_update(jid, status="error", error=(_friendly or str(e)[:120]), message="下载失败", finishedAt=int(time.time()))


def _run_images_job(jid):
    import zipfile
    with JOBS_LOCK:
        j = dict(JOBS[jid])
    folder = _dl_dir()
    if not _ensure_dir(folder):
        _job_update(jid, status="error", error="下载目录不可写", message="下载目录不可写", finishedAt=int(time.time()))
        return
    urls = [u for u in (j.get("urls") or []) if isinstance(u, str)]
    urls = [_unwrap_url(u) for u in urls if _unwrap_url(u).startswith("http")]
    title = safe_name(j.get("title") or "图集")
    mode = "zip" if j.get("mode") == "zip" else "files"
    n = len(urls)
    if not n:
        _job_update(jid, status="error", error="没有图片地址", message="没有图片地址", finishedAt=int(time.time()))
        return
    done = 0
    try:
        if mode == "zip":
            out = _unique_path(folder, title + ".zip")
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                for i, u in enumerate(urls):
                    if _job_canceled(jid):
                        z.close()
                        try:
                            os.remove(out)
                        except OSError:
                            pass
                        _job_update(jid, status="canceled", message="已取消", finishedAt=int(time.time()))
                        return
                    try:
                        r = requests.get(u, timeout=25, headers={"User-Agent": UA, "Referer": referer_for(u)})
                        if r.status_code == 200 and r.content:
                            ext = _ext_from(u, r.headers.get("Content-Type"))
                            z.writestr("%02d%s" % (i + 1, ext), r.content)
                            done += 1
                    except Exception:
                        pass
                    _job_update(jid, progress=int((i + 1) * 100 / n), message="正在打包 %d / %d" % (i + 1, n))
            if done == 0:
                try:
                    os.remove(out)
                except OSError:
                    pass
                _job_update(jid, status="error", error="图片都没有下载下来（可能已过期或需要登录态）", message="打包失败", finishedAt=int(time.time()))
                return
            _finish_job_ok(jid, out, os.path.basename(out), j.get("platform"), title, "zip")
        else:
            sub = _unique_path(folder, title)
            os.makedirs(sub, exist_ok=True)
            for i, u in enumerate(urls):
                if _job_canceled(jid):
                    _job_update(jid, status="canceled", message="已取消", finishedAt=int(time.time()))
                    return
                try:
                    r = requests.get(u, timeout=25, headers={"User-Agent": UA, "Referer": referer_for(u)})
                    if r.status_code == 200 and r.content:
                        ext = _ext_from(u, r.headers.get("Content-Type"))
                        with open(_unique_path(sub, "%02d%s" % (i + 1, ext)), "wb") as f:
                            f.write(r.content)
                        done += 1
                except Exception:
                    pass
                _job_update(jid, progress=int((i + 1) * 100 / n), message="正在下载 %d / %d" % (i + 1, n))
            if done == 0:
                _job_update(jid, status="error", error="图片都没有下载下来", message="下载失败", finishedAt=int(time.time()))
                return
            _job_update(jid, status="done", progress=100, message="已完成（%d 张）" % done, path=sub, name=title,
                        size=sum(os.path.getsize(os.path.join(sub, x)) for x in os.listdir(sub) if os.path.isfile(os.path.join(sub, x))),
                        finishedAt=int(time.time()), error="")
            try:
                _hist_add({"id": jid, "file": "", "path": sub, "name": title + "/", "title": title,
                           "platform": j.get("platform") or "", "size": 0, "at": int(time.time()), "kind": "images",
                           "thumb": _hist_thumb_of(j)})
            except Exception:
                pass
    except Exception as e:
        _job_update(jid, status="error", error=str(e)[:120], message="下载失败", finishedAt=int(time.time()))


def _run_yt_job(jid):
    with JOBS_LOCK:
        j = dict(JOBS[jid])
    folder = _dl_dir()
    if not _ensure_dir(folder):
        _job_update(jid, status="error", error="下载目录不可写", message="下载目录不可写",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="DL_DIR")
        return
    body = dict(j.get("body") or {})
    body["_no_history"] = True
    body["_job_id"] = jid
    tid = uuid.uuid4().hex[:12]
    try:
        rr = requests.post("http://127.0.0.1:8070/api/yt/start", json=body, timeout=15)
        data = rr.json()
        if not data.get("ok"):
            _job_update(jid, status="error", error=data.get("error") or "启动下载任务失败", message="下载失败",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="YT_START")
            return
        tid = data.get("taskId") or tid
    except Exception as e:
        _job_update(jid, status="error", error="启动下载任务失败：%s" % str(e)[:80], message="下载失败",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="YT_START")
        return
    mode = body.get("mode") or "video"
    while True:
        with JOBS_LOCK:
            jj = JOBS.get(jid) or {}
            jc = bool(jj.get("cancel"))
            jst = jj.get("status")
        with YT_LOCK:
            t = dict(YT_TASKS.get(tid) or {})
        if not t:
            _job_update(jid, status="error", error="下载任务丢失", message="下载失败",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="YT_LOST")
            return
        st = t.get("state")
        if st == "done":
            # 已完成的子任务：即便取消请求稍后到达也按完成收尾，绝不误删/改成取消
            stem = t.get("stem") or ""
            out_name = t.get("out_name") or ("video" + ".mp4")
            src = None
            try:
                for fn in os.listdir(YT_CACHE):
                    if fn.startswith(stem) and os.path.isfile(os.path.join(YT_CACHE, fn)):
                        src = os.path.join(YT_CACHE, fn)
                        break
            except OSError:
                pass
            if not src:
                _job_update(jid, status="error", error="下载完成但没找到成品文件", message="下载失败",
                            finishedAt=int(time.time()), finished_at=int(time.time()), error_code="YT_NOFILE")
                return
            dst = _unique_path(folder, safe_name(out_name if os.path.splitext(out_name)[1] else out_name + os.path.splitext(src)[1]))
            try:
                shutil.move(src, dst)
            except Exception:
                shutil.copy2(src, dst)
                try:
                    os.remove(src)
                except OSError:
                    pass
            _finish_job_ok(jid, dst, os.path.basename(dst), j.get("platform"), t.get("title") or out_name,
                           "audio" if mode == "audio" else "video")
            return
        if st == "error":
            _job_update(jid, status="error", error=t.get("error") or "下载失败", message="下载失败",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="YT_FAILED")
            return
        if st == "canceled":
            _job_update(jid, status="canceled", message="已取消", error="", finishedAt=int(time.time()),
                        finished_at=int(time.time()), error_code="")
            return
        # running / queued
        if jc and jst not in ("done", "error", "canceled"):
            with YT_LOCK:
                tt = YT_TASKS.get(tid)
                if tt and tt.get("state") not in ("done", "error", "canceled"):
                    tt["cancel"] = True
            _job_update(jid, message="正在取消…")
            time.sleep(0.35)
            continue
        pct = int(float(t.get("percent") or 0))
        _job_update(jid, progress=max(0, min(99, pct)), message="正在下载 %d%%" % pct)
        time.sleep(0.45)


def _run_image_job(jid):
    """图集单张子任务：下载到父任务指定的目录；不单独写历史（由父任务统一写一条图集/ ZIP 记录）。"""
    with JOBS_LOCK:
        j = dict(JOBS[jid])
    folder = _dl_dir()
    if not _ensure_dir(folder):
        _job_update(jid, status="error", error="下载目录不可写", message="下载目录不可写",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="DL_DIR")
        return
    dest_dir = str(j.get("dest_dir") or "")
    if not _job_dest_allowed(dest_dir):
        _job_update(jid, status="error", error="目标目录不在允许范围", message="下载失败",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="BAD_DEST")
        return
    idx = int(j.get("index") or 0) or 1
    url = _unwrap_url(j.get("url") or "")
    tmp = None
    try:
        os.makedirs(dest_dir, exist_ok=True)
        with requests.get(url, stream=True, timeout=30, headers={"User-Agent": UA, "Referer": referer_for(url)}) as r:
            if r.status_code != 200:
                raise RuntimeError("HTTP %s" % r.status_code)
            ext = _ext_from(url, r.headers.get("Content-Type"))
            out = _unique_path(dest_dir, "%02d%s" % (idx, ext))
            tmp = out + ".part"
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(128 * 1024):
                    if not chunk:
                        continue
                    if _job_canceled(jid):
                        raise _JobCancelled("cancelled")
                    f.write(chunk)
                    got += len(chunk)
                    pct = int(got * 100 / total) if total else 0
                    _job_update(jid, progress=max(0, min(99, pct)), message="正在下载 %d%%" % pct if total else "下载中…")
            if _job_canceled(jid):
                raise _JobCancelled("cancelled")
            os.replace(tmp, out)
            tmp = None
            sz = os.path.getsize(out)
            _job_update(jid, status="done", progress=100, message="已完成", path=out, name=os.path.basename(out),
                        size=sz, finishedAt=int(time.time()), finished_at=int(time.time()), output_files=[out], error="")
    except _JobCancelled:
        try:
            if tmp:
                os.remove(tmp)
        except OSError:
            pass
        _job_update(jid, status="canceled", message="已取消", error="", finishedAt=int(time.time()),
                    finished_at=int(time.time()), error_code="")
    except Exception as e:
        try:
            if tmp:
                os.remove(tmp)
        except OSError:
            pass
        _job_update(jid, status="error", error=str(e)[:120], message="下载失败",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="IMAGE_FAILED")


def _run_audio_job(jid):
    """从视频抽取音轨的任务（MP3/M4A）：内部复用 YT_TASKS 的 _audio_remote_worker，最终移入下载目录并写一条音频历史。"""
    with JOBS_LOCK:
        j = dict(JOBS[jid])
    folder = _dl_dir()
    if not _ensure_dir(folder):
        _job_update(jid, status="error", error="下载目录不可写", message="下载目录不可写",
                    finishedAt=int(time.time()), finished_at=int(time.time()), error_code="DL_DIR")
        return
    url = _unwrap_url(j.get("url") or "")
    title = j.get("title") or "audio"
    codec = j.get("codec") or "mp3"
    if codec not in ("mp3", "m4a"):
        codec = "mp3"
    tid = "aud_" + jid
    task = {"id": tid, "state": "running", "phase": "remote", "percent": 0.0, "got": 0, "total": 0,
            "speed": 0, "eta": 0, "url": url, "stem": "qy_%s_audio" % tid,
            "out_name": safe_name(title) + "-音频." + codec, "title": title, "t0": time.time(),
            "error": "", "mode": "audio", "codec": codec, "_no_hist": True,
            "platform": j.get("platform") or ""}
    with YT_LOCK:
        YT_TASKS[tid] = task
    threading.Thread(target=_audio_remote_worker, args=(tid,), daemon=True).start()
    while True:
        with JOBS_LOCK:
            jj = JOBS.get(jid) or {}
            jc = bool(jj.get("cancel"))
        with YT_LOCK:
            t = dict(YT_TASKS.get(tid) or {})
        if not t:
            _job_update(jid, status="error", error="音频任务丢失", message="下载失败",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="AUDIO_LOST")
            return
        st = t.get("state")
        if st == "done":
            fname = (t.get("file") or {}).get("f") or ""
            src = os.path.join(YT_CACHE, fname)
            if not fname or not os.path.isfile(src):
                _job_update(jid, status="error", error="音频完成但没找到成品文件", message="下载失败",
                            finishedAt=int(time.time()), finished_at=int(time.time()), error_code="AUDIO_NOFILE")
                return
            dst = _unique_path(folder, safe_name(t.get("out_name") or fname))
            try:
                shutil.move(src, dst)
            except Exception:
                shutil.copy2(src, dst)
                try:
                    os.remove(src)
                except OSError:
                    pass
            _finish_job_ok(jid, dst, os.path.basename(dst), j.get("platform"), title, "audio")
            return
        if st == "error":
            _job_update(jid, status="error", error=t.get("error") or "音频提取失败", message="提取失败",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="AUDIO_FAILED")
            return
        if st == "canceled":
            _job_update(jid, status="canceled", message="已取消", error="", finishedAt=int(time.time()),
                        finished_at=int(time.time()), error_code="")
            return
        if jc:
            with YT_LOCK:
                tt = YT_TASKS.get(tid)
                if tt and tt.get("state") not in ("done", "error", "canceled"):
                    tt["cancel"] = True
            _job_update(jid, message="正在取消…")
            time.sleep(0.3)
            continue
        pct = int(float(t.get("percent") or 0))
        _job_update(jid, progress=max(0, min(99, pct)),
                    message=(t.get("phase") == "converting" and "正在转换音频…") or ("正在提取音频 %d%%" % pct))
        time.sleep(0.3)


def _run_group_job(gid):
    """父任务：准备子任务资源 → 启动子任务线程 → 汇总进度/失败/取消/部分完成；images 组负责文件夹或 ZIP 落盘与历史。
    重试时再次进入本函数：只启动新排队子任务，已完成子任务不重复执行；ZIP 组复用同一 zip 路径重打包，历史自动去重。"""
    import zipfile
    with JOBS_LOCK:
        pg = JOBS.get(gid)
        if not pg:
            return
        pg["_monitoring"] = True
        cids = list(pg.get("children") or [])
        gtype = pg.get("group_type") or "general"
        gmode = pg.get("group_mode") or "files"
        title = pg.get("title") or "图集"
        platform = pg.get("platform") or ""
        folder = pg.get("img_folder") or ""
        work = pg.get("work_dir") or ""
        zip_path = pg.get("zip_path") or ""
    _job_update(gid, status="running", started_at=int(time.time()), message="准备子任务…")
    if gtype == "images":
        if not _ensure_dir(_dl_dir()):
            with JOBS_LOCK:
                for cid in cids:
                    cc = JOBS.get(cid)
                    if cc and any(cc.get(k) for k in ("url",)):
                        cc.update(status="error", error="下载目录不可写", error_code="DL_DIR",
                                  finishedAt=int(time.time()), finished_at=int(time.time()))
            _job_update(gid, status="error", error="下载目录不可写", message="下载目录不可写",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="DL_DIR", _monitoring=False)
            return
        if gmode == "zip":
            if not work or not os.path.isdir(work):
                work = os.path.join(CACHE_DIR, "zip_work_" + gid)
                os.makedirs(work, exist_ok=True)
            for idx, cid in enumerate(cids):
                _job_update(cid, dest_dir=work, index=idx + 1)
            _job_update(gid, work_dir=work)
        else:
            if not folder or not os.path.isdir(folder):
                with _IMG_DIR_LOCK:
                    folder = _unique_path(_dl_dir(), safe_name(title))
                os.makedirs(folder, exist_ok=True)
            for idx, cid in enumerate(cids):
                _job_update(cid, dest_dir=folder, index=idx + 1)
            _job_update(gid, img_folder=folder, path=folder, dir=_dl_dir())
    if gtype != "images":
        has_img = False
        with JOBS_LOCK:
            for cid in cids:
                cc = JOBS.get(cid) or {}
                if cc.get("kind") == "image":
                    has_img = True
                    break
        if has_img and _ensure_dir(_dl_dir()):
            if not folder or not os.path.isdir(folder):
                with _IMG_DIR_LOCK:
                    folder = _unique_path(_dl_dir(), safe_name(title) + "-图片")
                try:
                    os.makedirs(folder, exist_ok=True)
                except OSError:
                    folder = ""
            if folder:
                k = 0
                for cid in cids:
                    with JOBS_LOCK:
                        cc = JOBS.get(cid)
                        if cc and cc.get("kind") == "image":
                            k += 1
                            cc["dest_dir"] = folder
                            cc["index"] = k
                _job_update(gid, img_folder=folder)

    # 启动尚未启动的子任务
    for cid in cids:
        with JOBS_LOCK:
            c = JOBS.get(cid)
            if not c:
                continue
            if c.get("_started"):
                continue
            c["_started"] = True
            cancel_now = bool(c.get("cancel") or (JOBS.get(gid) or {}).get("cancel"))
            if cancel_now:
                c.update(status="canceled", message="已取消", error="", finishedAt=int(time.time()), finished_at=int(time.time()))
                continue
        threading.Thread(target=_run_job, args=(cid,), daemon=True).start()
    # 监控（每轮重新读取 children，支持运行中替换/重试子任务）
    while True:
        pending = []
        with JOBS_LOCK:
            pgo = JOBS.get(gid) or {}
            cids = list(pgo.get("children") or cids)
            if pgo.get("cancel"):
                for c in cids:
                    cc = JOBS.get(c)
                    if cc and cc.get("status") in ("queued", "running"):
                        cc["cancel"] = True
            for c in cids:
                cc = JOBS.get(c)
                if cc and not cc.get("_started"):
                    pending.append(c)
            rows = [JOBS.get(c) or {} for c in cids]
            sts = [r.get("status") for r in rows]
            active = any(s in ("queued", "running") for s in sts)
            done = sum(1 for s in sts if s == "done")
            failed = sum(1 for s in sts if s == "error")
            canc = sum(1 for s in sts if s == "canceled")
            prog = int(sum(float(r.get("progress") or (100 if r.get("status") == "done" else 0)) for r in rows) / max(1, len(rows)))
        for cid in pending:
            with JOBS_LOCK:
                cc = JOBS.get(cid)
                if not cc or cc.get("_started"):
                    continue
                cc["_started"] = True
                if cc.get("cancel") or (JOBS.get(gid) or {}).get("cancel"):
                    cc.update(status="canceled", message="已取消", error="",
                              finishedAt=int(time.time()), finished_at=int(time.time()))
                    continue
            threading.Thread(target=_run_job, args=(cid,), daemon=True).start()
        if pending:
            active = True
        if not active:
            break
        _job_update(gid, progress=min(99, prog),
                    message="完成 %d / %d（失败 %d · 取消 %d）" % (done, len(rows), failed, canc),
                    done=done, failed=failed, cancelled=canc)
        time.sleep(0.25)
    with JOBS_LOCK:
        pgo = dict(JOBS.get(gid) or {})
        cids = list(pgo.get("children") or cids)
        rows = [dict(JOBS.get(c) or {}) for c in cids]
        sts = [r.get("status") for r in rows]
        done = sum(1 for s in sts if s == "done")
        failed = sum(1 for s in sts if s == "error")
        canc = sum(1 for s in sts if s == "canceled")
        cancel_req = bool(pgo.get("cancel"))
        prog = int(sum(float(r.get("progress") or (100 if r.get("status") == "done" else 0)) for r in rows) / max(1, len(rows)))
        work = pgo.get("work_dir") or work
        folder = pgo.get("img_folder") or folder
        zip_path = pgo.get("zip_path") or zip_path
    now = int(time.time())
    upd = dict(progress=prog, done=done, failed=failed, cancelled=canc, finishedAt=now, finished_at=now, speed=0)
    if gtype == "images":
        if gmode == "zip":
            if done > 0 and not cancel_req:
                tmp = None
                try:
                    if not zip_path:
                        with _IMG_DIR_LOCK:
                            zip_path = _unique_path(_dl_dir(), safe_name(title) + ".zip")
                    tmp = zip_path + ".part"
                    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                        for r in sorted(rows, key=lambda x: int(x.get("index") or 0)):
                            if r.get("status") != "done":
                                continue
                            rp = r.get("path") or ""
                            if not rp or not os.path.isfile(rp):
                                continue
                            arc = "%02d%s" % (int(r.get("index") or 0), os.path.splitext(rp)[1] or ".jpg")
                            z.write(rp, arc)
                    os.replace(tmp, zip_path)
                    tmp = None
                    sz = os.path.getsize(zip_path)
                    all_done = (failed == 0 and canc == 0 and done == len(rows))
                    upd.update(path=zip_path, zip_path=zip_path, name=os.path.basename(zip_path), size=sz,
                               output_files=[zip_path], error="", error_code="")
                    if all_done:
                        upd.update(status="done", message="全部完成（%d 张）" % done, progress=100)
                        try:
                            if work and os.path.isdir(work):
                                shutil.rmtree(work, ignore_errors=True)
                        except Exception:
                            pass
                    else:
                        upd.update(status="partial", message="完成 %d / %d（失败 %d · 取消 %d）" % (done, len(rows), failed, canc))
                    try:
                        _hist_add({"id": gid, "task_id": gid, "parent_id": "", "item_id": "", "file": "",
                                   "path": zip_path, "name": os.path.basename(zip_path), "title": title,
                                   "platform": platform, "size": sz, "at": now, "kind": "zip",
                                   "thumb": _hist_thumb_of(pg)})
                    except Exception:
                        pass
                    _job_update(gid, **upd)
                except Exception as e:
                    try:
                        if tmp and os.path.exists(tmp):
                            os.remove(tmp)
                    except OSError:
                        pass
                    _job_update(gid, status="error", error=str(e)[:120], message="打包失败",
                                finishedAt=now, finished_at=now, error_code="ZIP_FAILED")
            elif cancel_req or (canc > 0 and failed == 0):
                if done > 0 and not cancel_req and failed > 0:
                    upd.update(status="partial", message="完成 %d / %d（失败 %d · 取消 %d）" % (done, len(rows), failed, canc),
                               error="", error_code="PARTIAL_FAILED")
                elif done > 0 and cancel_req:
                    # 取消时已下载完成的图片保留（工作目录保留），允许后续重试失败/取消的子任务重新打包
                    upd.update(status="partial", message="已取消（完成 %d / %d）" % (done, len(rows)),
                               error="", error_code="PARTIAL_FAILED")
                else:
                    if work:
                        shutil.rmtree(work, ignore_errors=True)
                    upd.update(status="canceled", message="已取消", error="", error_code="")
                _job_update(gid, **upd)
            else:
                try:
                    if work:
                        shutil.rmtree(work, ignore_errors=True)
                except Exception:
                    pass
                upd.update(status="error", message="全部失败", error="%d 张图片全部下载失败" % failed, error_code="ALL_FAILED")
                _job_update(gid, **upd)
        else:
            if done > 0:
                sz = 0
                if folder and os.path.isdir(folder):
                    for fn in os.listdir(folder):
                        fp = os.path.join(folder, fn)
                        if os.path.isfile(fp):
                            try:
                                sz += os.path.getsize(fp)
                            except OSError:
                                pass
                all_done = (failed == 0 and canc == 0 and not cancel_req and done == len(rows))
                upd.update(status=("done" if all_done else "partial"),
                           message=("全部完成（%d 张）" % done if all_done else "完成 %d / %d（失败 %d · 取消 %d）" % (done, len(rows), failed, canc)),
                           path=folder, name=title + "/", size=sz, output_files=[folder], error="", error_code="")
                if all_done:
                    upd["progress"] = 100
                try:
                    _hist_add({"id": gid, "task_id": gid, "parent_id": "", "item_id": "", "file": "",
                               "path": folder, "name": title + "/", "title": title, "platform": platform,
                               "size": sz, "at": now, "kind": "images", "thumb": _hist_thumb_of(pg)})
                except Exception:
                    pass
                _job_update(gid, **upd)
            elif cancel_req or (canc > 0 and failed == 0):
                try:
                    if folder and os.path.isdir(folder) and not os.listdir(folder):
                        os.rmdir(folder)
                except OSError:
                    pass
                upd.update(status="canceled", message="已取消", error="", error_code="")
                _job_update(gid, **upd)
            else:
                try:
                    if folder and os.path.isdir(folder) and not os.listdir(folder):
                        os.rmdir(folder)
                except OSError:
                    pass
                upd.update(status="error", message="全部失败", error="%d 张图片全部下载失败" % failed, error_code="ALL_FAILED")
                _job_update(gid, **upd)
    else:
        if cancel_req and done == 0 and canc > 0 and failed == 0:
            upd.update(status="canceled", message="已取消", error="", error_code="")
        elif done == len(rows) and done > 0:
            upd.update(status="done", message="全部完成（%d 项）" % done, progress=100, error="", error_code="")
        elif done > 0:
            upd.update(status="partial", message="完成 %d / %d（失败 %d · 取消 %d）" % (done, len(rows), failed, canc),
                       error="", error_code="PARTIAL_FAILED")
        elif canc > 0 and failed == 0:
            upd.update(status="canceled", message="已取消", error="", error_code="")
        else:
            upd.update(status="error", message="全部失败", error="全部子任务失败（%d 个）" % failed, error_code="ALL_FAILED")
        img_done = [r for r in rows if r.get("kind") == "image" and r.get("status") == "done" and r.get("path")]
        if img_done and folder and os.path.isdir(folder):
            sz = 0
            for fn in os.listdir(folder):
                fp = os.path.join(folder, fn)
                if os.path.isfile(fp):
                    try:
                        sz += os.path.getsize(fp)
                    except OSError:
                        pass
            outs = list(upd.get("output_files") or [])
            outs.append(folder)
            upd["output_files"] = outs
            try:
                _hist_add({"id": gid, "task_id": gid, "parent_id": "", "item_id": "", "file": "",
                           "path": folder, "name": title + "-图片/", "title": title, "platform": platform,
                           "size": sz, "at": now, "kind": "images", "thumb": _hist_thumb_of(pg)})
            except Exception:
                pass
            _job_update(gid, **upd)
        elif folder and os.path.isdir(folder) and not os.listdir(folder):
            try:
                os.rmdir(folder)
            except OSError:
                pass
            _job_update(gid, **upd)
        else:
            _job_update(gid, **upd)
    with JOBS_LOCK:
        pgo = JOBS.get(gid)
        if pgo is not None:
            pgo["_monitoring"] = False


def _run_job(jid):
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return
        kind = j.get("kind")
    if kind == "group":
        _run_group_job(jid)
        return
    # 统一全局并发上限（默认 3）：排队等待期间可响应取消；B 站三级并发仍由 _BILI_SEM_* 控制
    while True:
        if _JOB_SEM.acquire(timeout=0.2):
            break
        if _job_canceled(jid):
            _job_update(jid, status="canceled", message="已取消", error="", finishedAt=int(time.time()),
                        finished_at=int(time.time()), error_code="")
            return
    try:
        with JOBS_LOCK:
            jj = JOBS.get(jid)
            if not jj:
                return
            if jj.get("cancel"):
                jj.update(status="canceled", message="已取消", error="", finishedAt=int(time.time()),
                          finished_at=int(time.time()), error_code="")
                return
        _job_update(jid, status="running", message="准备中…", started_at=int(time.time()),
                    startedAt=int(time.time()))
        try:
            if kind == "vendor":
                _run_vendor_job(jid)
            elif kind == "images":
                _run_images_job(jid)
            elif kind == "yt":
                _run_yt_job(jid)
            elif kind == "bili":
                _run_bili_batch_job(jid)
            elif kind == "audio":
                _run_audio_job(jid)
            elif kind == "image":
                _run_image_job(jid)
            else:
                _job_update(jid, status="error", error="未知任务类型", message="任务类型不对",
                            finishedAt=int(time.time()), finished_at=int(time.time()), error_code="UNKNOWN_KIND")
        except Exception as e:
            _job_update(jid, status="error", error=str(e)[:120], message="任务异常",
                        finishedAt=int(time.time()), finished_at=int(time.time()), error_code="EXCEPTION")
    finally:
        try:
            _JOB_SEM.release()
        except ValueError:
            pass


# ---------- v1.28：B 站多 P 下载任务（父任务 + 子任务队列；合集只解析一次，播放流按需并发获取） ----------

BILI_QN = {"4k": 120, "1080p+": 112, "1080p": 80, "720p": 64, "480p": 32, "360p": 16}
BILI_QN_LABEL = {127: "8K", 126: "杜比视界", 125: "HDR", 120: "4K", 116: "1080P60", 112: "1080P+",
                 80: "1080P", 64: "720P", 32: "480P", 16: "360P", 6: "240P"}
BILI_CODEC = {"avc": 7, "hevc": 12, "av1": 13}
BILI_CODEC_LABEL = {7: "H.264", 12: "H.265", 13: "AV1"}
BILI_BATCH_CONC = {"resolve": 4, "download": 2, "merge": 1}   # 建议初始值：取流 3~5 / 下载 2~3 / 合并 1~2


def _bili_api_get(path, params, timeout=10):
    h = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    ck = _bili_cookie()
    if ck:
        h["Cookie"] = ck
    r = requests.get("https://api.bilibili.com" + path, params=params, headers=h, timeout=timeout)
    return r.json() or {}


# v1.28 / Sprint1B-1：playurl 结果短期缓存（/api/bili/options、下载任务、查看实际画质共用，避免重复请求）
BILI_STREAM_TTL = 240
_BILI_STREAMS = {}          # (bvid, cid, 登录态指纹) -> (时间戳, streams)
_BILI_STREAMS_LOCK = threading.Lock()


def _bili_cookie_fp() -> str:
    """缓存键的一部分：登录态不同，同一 P 能拿到的档位/编码也可能不同，不能共用缓存。"""
    try:
        ck = _bili_cookie() or ""
    except Exception:
        ck = ""
    if not ck:
        return "-"
    try:
        return hashlib.md5(ck.encode("utf-8")).hexdigest()[:10]
    except Exception:
        return "ck"


def _bili_streams(bvid, cid, fresh: bool = False):
    """按 CID 取这一 P 的播放流（DASH：video 列表 + audio 列表，含直链）。失败返回 {}。
    v1.28 / Sprint1B-1：成功结果按 TTL 做进程内缓存；失败**不**缓存，且绝不返回伪造数据。"""
    if not bvid or not cid:
        return {}
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        return {}
    key = (str(bvid), cid, _bili_cookie_fp())
    now = time.time()
    if not fresh:
        with _BILI_STREAMS_LOCK:
            hit = _BILI_STREAMS.get(key)
            if hit and now - hit[0] < BILI_STREAM_TTL:
                return hit[1]
            if hit:
                _BILI_STREAMS.pop(key, None)
    try:
        d = _bili_api_get("/x/player/playurl",
                          {"bvid": bvid, "cid": cid, "qn": 127, "fnval": 4048, "fnver": 0, "fourk": 1}, timeout=12)
        if d.get("code") != 0:
            return {}
        data = d.get("data") or {}
        dash = data.get("dash") or {}
        vids = []
        for v in dash.get("video") or []:
            vids.append({
                "qn": int(v.get("id") or 0), "codecid": int(v.get("codecid") or 0),
                "codecs": str(v.get("codecs") or ""),
                "width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
                "bandwidth": int(v.get("bandwidth") or 0), "fps": str(v.get("frameRate") or ""),
                "url": v.get("baseUrl") or v.get("base_url") or "",
                "backups": v.get("backupUrl") or v.get("backup_url") or [],
            })
        auds = []
        for a in dash.get("audio") or []:
            auds.append({"id": int(a.get("id") or 0), "bandwidth": int(a.get("bandwidth") or 0),
                         "codecs": str(a.get("codecs") or ""),
                         "mime": str(a.get("mimeType") or a.get("mime_type") or ""),
                         "url": a.get("baseUrl") or a.get("base_url") or "",
                         "backups": a.get("backupUrl") or a.get("backup_url") or []})
        if not vids:
            # 老视频 / 没有 DASH：回退 durl（单文件，带音轨）
            for du in data.get("durl") or []:
                if du.get("url"):
                    vids.append({"qn": int(data.get("quality") or 0), "codecid": 7, "codecs": "durl",
                                 "width": 0, "height": 0, "bandwidth": 0, "fps": "",
                                 "url": du.get("url"), "backups": du.get("backup_url") or []})
                    break
        if not vids:
            return {}
        res = {"videos": vids, "audios": auds, "durl": not dash}
        with _BILI_STREAMS_LOCK:
            _BILI_STREAMS[key] = (time.time(), res)
            if len(_BILI_STREAMS) > 400:
                for k in [k for k, v in _BILI_STREAMS.items() if time.time() - v[0] > BILI_STREAM_TTL]:
                    _BILI_STREAMS.pop(k, None)
        return res
    except Exception:
        return {}


class _BiliItemError(RuntimeError):
    """B 站子任务的可识别失败（带 error_code，供任务面板区分原因，而不是一律「下载失败」）。"""

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


class _BiliCancelled(RuntimeError):
    """用户取消被下载循环直接观察到（必须穿透备用地址与宽泛 except，不能被当成普通下载错误）。"""


# v1.28 F3-03：B 站任务层可接受的错误码白名单（只认已定义码；缺失/未知/非法一律兜底，
# 不允许把解析层或外部的任意字符串直接写进任务状态）。
BILI_TASK_ERR_CODES = frozenset({
    "INVALID_CID", "STREAM_UNAVAILABLE", "QUALITY_MISMATCH", "CODEC_MISMATCH",
    "AUDIO_UNAVAILABLE", "DOWNLOAD_FAILED", "MERGE_FAILED", "UNKNOWN",
})


def _bili_v_label(v):
    return BILI_QN_LABEL.get(v.get("qn")) or ("%dP" % v["height"] if v.get("height") else "原画")


def _bili_aac(a):
    """DASH 音轨是否 AAC（mp4a.*）：只有 AAC 才能 -c:a copy 无损封装成 .m4a / .mp4。"""
    return str((a or {}).get("codecs") or "").lower().startswith("mp4a")


def _bili_avail_labels(vids):
    out = []
    for v in sorted(vids, key=lambda x: -int(x.get("qn") or 0)):
        lb = _bili_v_label(v)
        if lb not in out:
            out.append(lb)
    return out


def _bili_avail_codecs(vids):
    out = []
    for v in vids:
        lb = BILI_CODEC_LABEL.get(v.get("codecid")) or str(v.get("codecs") or v.get("codecid") or "")
        if lb and lb not in out:
            out.append(lb)
    return out


def _bili_pick(streams, quality="auto", codec="any", strict=False):
    """按全局配置挑一条视频流 + 一条音频流。

    v1.28 / Sprint1B-1：
    - strict=True（下载任务用）：用户明确指定的画质 / 编码必须**精确命中**，否则返回
      {"error_code": "QUALITY_MISMATCH" | "CODEC_MISMATCH", "error": ..., "available": [...]}，
      **不再静默降级**。
    - strict=False（/api/bili/stream 的「查看实际画质 / 单独播放」诊断用）：保持原「最近档位」策略
      （精确 → 最高的较低档 → 最近的较高档 → 最高），并在返回值里标注 degraded / degrade_reason，
      绝不假装命中所选配置。
    quality="auto" = 自动最高（按这一 P 真实可用资源取最高档）；codec="any" = 不限制编码。
    """
    vids = streams.get("videos") or []
    if not vids:
        return {"error_code": "STREAM_UNAVAILABLE", "error": "没有拿到这一 P 的播放流（可能受限 / 需要登录态）"}

    want_q = str(quality or "auto").lower()
    qn = BILI_QN.get(want_q) or 0
    want_codec = str(codec or "any").lower()
    want_cc = BILI_CODEC.get(want_codec) or 0

    def best(xs):
        return max(xs, key=lambda v: (v["qn"], v["bandwidth"]))

    # Sprint1B-1-R：strict=False 恢复 v1.28 之前的「最近档位」诊断策略（先编码偏好，再画质：
    # 精确 → 最高的较低档 → 最近的较高档 → 最高）；strict=True 仍是精确命中，不命中报错。
    if not strict:
        cand = vids
        if want_cc:
            cand = [v for v in vids if v["codecid"] == want_cc] or vids
        if not qn:
            chosen = best(cand)
        else:
            exact = [v for v in cand if v["qn"] == qn]
            lower = [v for v in cand if v["qn"] < qn]
            higher = [v for v in cand if v["qn"] > qn]
            if exact:
                chosen = best(exact)
            elif lower:
                chosen = best(lower)
            elif higher:
                chosen = min(higher, key=lambda v: v["qn"])
            else:
                chosen = best(cand)
    else:
        # 1) 画质（严格）
        if not qn:
            qpool = vids
        else:
            exact = [v for v in vids if v["qn"] == qn]
            if exact:
                qpool = exact
            else:
                avail = _bili_avail_labels(vids)
                return {"error_code": "QUALITY_MISMATCH",
                        "error": "这一 P 没有 %s（实际可用：%s）" % (
                            BILI_QN_LABEL.get(qn, str(qn)), " / ".join(avail) or "无"),
                        "available": avail}
        # 2) 编码（只在已确定画质的候选里挑）
        if not want_cc:
            chosen = best(qpool)
        else:
            cc = [v for v in qpool if v["codecid"] == want_cc]
            if cc:
                chosen = best(cc)
            else:
                avail_c = _bili_avail_codecs(qpool)
                return {"error_code": "CODEC_MISMATCH",
                        "error": "这一 P 所选画质没有 %s 编码（可用：%s）" % (
                            BILI_CODEC_LABEL.get(want_cc, str(want_cc)), " / ".join(avail_c) or "无"),
                        "available_codecs": avail_c}

    auds = streams.get("audios") or []
    # M4A 原声 = AAC 无损封装：优先挑 AAC 音轨（若有），并在结果里标出 audio_aac 供严格校验
    aacs = [x for x in auds if _bili_aac(x)]
    apool = aacs or auds
    aud = max(apool, key=lambda a: a["bandwidth"]) if apool else None
    label = _bili_v_label(chosen)
    reasons = []
    if qn and chosen["qn"] != qn:
        reasons.append("画质 %s → %s" % (BILI_QN_LABEL.get(qn, str(qn)), label))
    if want_cc and chosen["codecid"] != want_cc:
        reasons.append("编码 %s → %s" % (
            BILI_CODEC_LABEL.get(want_cc, str(want_cc)),
            BILI_CODEC_LABEL.get(chosen["codecid"], str(chosen.get("codecid")))))
    return {"video": chosen, "audio": aud, "qn": chosen["qn"], "label": label,
            "codec": BILI_CODEC_LABEL.get(chosen["codecid"], chosen.get("codecs") or ""),
            "codec_id": chosen["codecid"], "durl": bool(streams.get("durl")),
            "has_dash_audio": bool(auds), "audio_aac": bool(aud and _bili_aac(aud)),
            "audio_kbps": int(round((aud or {}).get("bandwidth", 0) / 1000.0)) if aud else 0,
            "degraded": bool(reasons), "degrade_reason": "；".join(reasons)}


def _bili_dl_stream(urls, dest, on_progress=None, timeout=25, should_stop=None):
    """下载一个流（候选地址依次尝试）。on_progress(got, total)。返回字节数。
    should_stop：可选回调，返回 True 表示所属任务已取消 —— 立即抛 _BiliCancelled，
    不再继续读流、不再尝试后续备用地址；不传时行为与原实现完全一致。"""
    last = "下载失败"
    sig_expired = None      # v1.28 F3-02：本次调用中真实出现过的 HTTP 403/410（不被后续地址的失败覆盖）
    for u in urls:
        if should_stop and should_stop():
            raise _BiliCancelled("cancelled")
        if not u:
            continue
        try:
            with requests.get(u, stream=True, timeout=timeout, headers={
                    "User-Agent": UA, "Referer": "https://www.bilibili.com/video/",
                    "Origin": "https://www.bilibili.com", "Accept": "*/*",
                    "Accept-Language": "zh-CN,zh;q=0.9", "Range": "bytes=0-"}) as r:
                if r.status_code not in (200, 206):
                    last = "HTTP %s" % r.status_code
                    if r.status_code in (403, 410) and sig_expired is None:
                        sig_expired = last
                    continue
                total = int(r.headers.get("Content-Length") or 0)
                cr = str(r.headers.get("Content-Range") or "")
                if "/" in cr:
                    try:
                        total = int(cr.rsplit("/", 1)[1])
                    except Exception:
                        pass
                got = 0
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(chunk_size=256 * 1024):
                        if not chunk:
                            continue
                        if (should_stop and should_stop()) or _stop_dl[0]:
                            raise _BiliCancelled("cancelled")
                        f.write(chunk)
                        got += len(chunk)
                        if on_progress:
                            on_progress(got, total)
                if got > 0:
                    return got
                last = "空文件"
        except _BiliCancelled:
            raise
        except Exception as e:
            last = str(e)[:60]
            continue
    if sig_expired:
        # 既有刷新判定按 "HTTP 403|410" 识别；把真实出现过的 403/410 放在消息开头，末次错误保留在括号里便于诊断
        raise RuntimeError(sig_expired if last == sig_expired else "%s（末次错误：%s）" % (sig_expired, last))
    raise RuntimeError(last)


_stop_dl = [False]


# v1.28 / Sprint1B-1：把一页的 playurl 结果整理成「真实可用资源」（供前端生成全局配置选项）
def _bili_page_options(pg, st):
    vids = st.get("videos") or []
    qmap = {}
    for v in vids:
        qn = int(v.get("qn") or 0)
        lb = _bili_v_label(v)
        item = qmap.setdefault(qn, {"qn": qn, "label": lb, "codecs": []})
        cc = int(v.get("codecid") or 0)
        if cc not in item["codecs"]:
            item["codecs"].append(cc)
    qualities = sorted(qmap.values(), key=lambda x: -x["qn"])
    for q in qualities:
        q["codecs"].sort()
        q["codec_labels"] = [BILI_CODEC_LABEL.get(c) or ("#%d" % c) for c in q["codecs"]]
    auds = st.get("audios") or []
    aacs = [a for a in auds if _bili_aac(a)]
    durl = bool(st.get("durl"))
    modes = []
    if aacs:
        modes.append("m4a")           # 只有真实 AAC 音轨才声明 M4A 原声（-c:a copy 无损封装）
    if auds or durl:
        modes.append("mp3")           # 有任何独立音轨、或单文件流内嵌音轨，都能转码 MP3
    best = max([int(a.get("bandwidth") or 0) for a in auds] or [0])
    return {"i": pg["i"], "cid": pg["cid"], "ok": True,
            "qualities": qualities, "max_qn": qualities[0]["qn"] if qualities else 0,
            "audio": {"ok": bool(modes), "modes": modes, "streams": len(auds), "aac_streams": len(aacs),
                      "best_kbps": int(round(best / 1000.0)) if best else 0, "durl": durl}}


@app.post("/api/bili/options")
def bili_options():
    """v1.28 / Sprint1B-1：查询这些 P 各自**真实**可用的清晰度 / 编码 / 音频（playurl，带 240s 缓存）。
    入参 {bvid, pages:[{i, cid}]}；每页返回 ok / error_code，绝不用默认值填充失败页。"""
    body = request.get_json(silent=True) or {}
    bvid = _bili_bvid(str(body.get("bvid") or body.get("url") or ""))
    if not bvid:
        return jsonify(ok=False, error="缺少 bvid"), 400
    pages = body.get("pages")
    if not isinstance(pages, list) or not pages:
        return jsonify(ok=False, error="缺少 pages"), 400
    # Sprint1B-1-R：输入的每一页都必须有结果 —— 无效 CID 不再跳过，而是返回 INVALID_CID；
    # 否则前端按原始 parts 索引等待，会把这一页永远当成「还在读取」，下载按钮一直不可用。
    reqs = []
    for k, pg in enumerate(pages[:200]):
        raw_i = pg.get("i") if isinstance(pg, dict) else None
        try:
            idx = int(raw_i) if raw_i is not None else (k + 1)
        except (TypeError, ValueError):
            idx = k + 1
        cid = 0
        if isinstance(pg, dict):
            try:
                cid = int(pg.get("cid") or 0)
            except (TypeError, ValueError):
                cid = 0
        reqs.append({"i": idx, "cid": cid})

    from concurrent.futures import ThreadPoolExecutor

    def one(pg):
        if pg["cid"] <= 0:
            return {"i": pg["i"], "cid": 0, "ok": False, "error_code": "INVALID_CID", "error": "分 P 缺少有效 CID"}
        st = _bili_streams(bvid, pg["cid"])
        if not st.get("videos"):
            return {"i": pg["i"], "cid": pg["cid"], "ok": False, "error_code": "STREAM_UNAVAILABLE",
                    "error": "没拿到播放流（可能受限 / 需要登录态）"}
        return _bili_page_options(pg, st)

    workers = max(1, int(BILI_BATCH_CONC.get("resolve") or 4))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        out = list(ex.map(one, reqs))
    okn = sum(1 for x in out if x.get("ok"))
    return jsonify(ok=True, bvid=bvid, count=len(out), ok_count=okn,
                   partial=(okn != len(out)), pages=out)


@app.post("/api/bili/stream")
def bili_stream_info():
    """给「查看实际画质」「单独播放」用：按全局配置解析这一 P 的真实播放流（不下载）。
    诊断用途：按最接近档位取值，并在 degraded / degrade_reason 里说明是否偏离了所选配置。"""
    body = request.get_json(silent=True) or {}
    bvid = _bili_bvid(str(body.get("bvid") or body.get("url") or ""))
    cid = int(body.get("cid") or 0)
    if not bvid or not cid:
        return jsonify(ok=False, error="缺少 bvid / cid"), 400
    st = _bili_streams(bvid, cid)
    if not st.get("videos"):
        return jsonify(ok=False, error="没拿到播放流（可能需要登录态，或这一 P 受限）"), 502
    pk = _bili_pick(st, body.get("quality") or "auto", body.get("codec") or "any")
    if pk.get("error_code"):
        return jsonify(ok=False, error=pk.get("error") or "没拿到播放流"), 502
    return jsonify(ok=True, actual=pk["label"], qn=pk["qn"], codec=pk["codec"],
                   available=_bili_avail_labels(st["videos"]),
                   available_codecs=_bili_avail_codecs(st["videos"]), audio_kbps=pk["audio_kbps"],
                   degraded=bool(pk.get("degraded")), degrade_reason=pk.get("degrade_reason") or "",
                   preview=proxied(pk["video"]["url"], inline=True) if pk["video"].get("url") else "",
                   width=pk["video"].get("width") or 0, height=pk["video"].get("height") or 0)


def _run_bili_batch_job(jid):
    """父任务：对每个子任务（P）并发取流 → 限流下载 → 限流合并；汇总进度写回 JOBS[jid]。"""
    with JOBS_LOCK:
        j = dict(JOBS[jid])
        items = j.get("items") or []          # 同一个 list 对象，改元素即改 JOBS[jid]["items"]
    folder = _dl_dir()
    if not _ensure_dir(folder):
        msg = "下载目录不可写（请检查目录权限或磁盘空间）"
        with JOBS_LOCK:
            for it in items:
                it.update(state="failed", error=msg, error_code="UNKNOWN", speed=0)
            jj = JOBS.get(jid)
            if jj is not None:
                jj.update(status="error", error="下载目录不可写", message="下载目录不可写",
                          progress=100, done=0, failed=len(items), speed=0,
                          finishedAt=int(time.time()))
        return
    bvid = j.get("bvid") or ""
    title = safe_name(j.get("title") or "B站视频")
    quality = j.get("quality") or "auto"
    codec = j.get("codec") or "any"
    audio_fmt = j.get("audio") or "m4a"
    audio_only = bool(j.get("audio_only"))
    sem_res = _BILI_SEM_RES
    sem_dl = _BILI_SEM_DL
    sem_mix = _BILI_SEM_MIX
    job_fresh = bool(j.get("fresh_streams"))
    work_dir = os.path.join(CACHE_DIR, "bili_batch", jid)
    try:
        os.makedirs(work_dir, exist_ok=True)
    except OSError:
        pass

    def upd(it, **kw):
        with JOBS_LOCK:
            it.update(kw)

    def prog(it, lo, hi):
        st = {"t": time.time(), "b": 0}

        def cb(got, total):
            now = time.time()
            dt = now - st["t"]
            if dt >= 0.4:
                sp = (got - st["b"]) / dt
                st["t"], st["b"] = now, got
                upd(it, speed=int(max(0, sp)))
            if total:
                upd(it, percent=int(lo + (hi - lo) * min(1.0, got / float(total))))
        return cb

    def work(it):
        idx = it.get("i")
        part = it.get("title") or ""
        try:
            def stopped():
                """整任务取消 或 本分 P 单独取消（v1.30 INT-04-02）"""
                return _job_canceled(jid) or bool(it.get("cancel"))
            if stopped():
                upd(it, state="cancelled")
                return
            def resolve(fresh=False):
                """取这一 P 的播放流并按全局配置严格选流（fresh=True 只用于签名失效后重新取一次）。"""
                cid_ = it.get("cid") or 0
                if not cid_ or cid_ <= 0:
                    # v1.28 F3-03：无效 CID 在解析层就是 INVALID_CID，任务层保留原码与原文案
                    raise _BiliItemError("INVALID_CID", "分 P 缺少有效 CID")
                with sem_res:
                    s = _bili_streams(bvid, cid_, fresh=fresh)
                if not s.get("videos"):
                    # v1.28 F3-03：解析层已给出的具体错误码（白名单内）原样传递，不与错误文本错配；
                    # 缺失 / 未知 / 非法码 → 统一兜底 STREAM_UNAVAILABLE（不把外部字符串当内部错误码）
                    code = s.get("error_code")
                    code = code if isinstance(code, str) and code in BILI_TASK_ERR_CODES else ""
                    if code:
                        msg = str(s.get("error") or "").strip() or "拿不到这一 P 的播放流（可能受限 / 需要登录态）"
                        raise _BiliItemError(code, msg)
                    raise _BiliItemError("STREAM_UNAVAILABLE", "拿不到这一 P 的播放流（可能受限 / 需要登录态）")
                p = _bili_pick(s, quality, codec, strict=True)
                if p.get("error_code"):
                    raise _BiliItemError(p["error_code"], p.get("error") or "所选配置这一 P 不可用")
                return p

            # Sprint1B-1-R：直链 403/410（可能只是 240s 缓存里的签名过期）时，最多强制刷新一次 playurl 再试；
            # 刷新后仍走同一套严格匹配（不改用户配置），仍失败就明确报错，不做无限重试。
            for attempt in (0, 1):
                upd(it, state="resolving", percent=0, speed=0)
                pk = resolve(fresh=(attempt == 1) or job_fresh)
                if stopped():
                    upd(it, state="cancelled")
                    return
                v = pk["video"]
                a = pk["audio"]
                durl = bool(pk.get("durl"))
                if not a and not durl:
                    raise _BiliItemError("AUDIO_UNAVAILABLE", "这一 P 没有可用音轨")
                if audio_only and audio_fmt == "m4a" and not a:
                    raise _BiliItemError("AUDIO_UNAVAILABLE", "这一 P 只有单文件流，导不出 M4A 原声（可改用 MP3）")
                if audio_fmt == "m4a" and a and not pk.get("audio_aac"):
                    raise _BiliItemError("AUDIO_UNAVAILABLE", "这一 P 的音轨不是 AAC，无法无损封装为 M4A 原声（请改用 MP3）")
                audio_mode = ("仅音频 " if audio_only else "") + ("MP3 192k" if audio_fmt == "mp3" else "M4A 原声")
                upd(it, actual=("" if audio_only else pk["label"]), codec_label=("" if audio_only else pk["codec"]),
                    actual_qn=(0 if audio_only else pk["qn"]), actual_codec_id=(0 if audio_only else pk["codec_id"]),
                    audio_mode=audio_mode, error_code="", error="")
                vsrc = os.path.join(work_dir, "%s.v.m4s" % idx)
                asrc = os.path.join(work_dir, "%s.a.m4s" % idx)
                upd(it, state="downloading", percent=1)
                try:
                    with sem_dl:
                        if stopped():
                            raise _BiliCancelled("cancelled")
                        if audio_only:
                            if a:
                                _bili_dl_stream([a["url"]] + list(a.get("backups") or []), asrc, prog(it, 1, 94), should_stop=lambda: stopped())
                            else:
                                _bili_dl_stream([v["url"]] + list(v.get("backups") or []), vsrc, prog(it, 1, 94), should_stop=lambda: stopped())
                        else:
                            _bili_dl_stream([v["url"]] + list(v.get("backups") or []), vsrc, prog(it, 1, 86), should_stop=lambda: stopped())
                            if a:
                                _bili_dl_stream([a["url"]] + list(a.get("backups") or []), asrc, prog(it, 86, 95), should_stop=lambda: stopped())
                except Exception as de:
                    if isinstance(de, _BiliCancelled) or str(de) == "cancelled":
                        raise
                    msg = str(de)[:140] or "下载中断"
                    if attempt == 0 and re.search(r"HTTP (403|410)\b", msg) and not stopped():
                        continue      # 直链可能过期：刷新一次 playurl 后再试（只此一次）
                    raise _BiliItemError("DOWNLOAD_FAILED", msg)
                break

            if stopped():
                upd(it, state="cancelled")
                return
            upd(it, state="merging", percent=96, speed=0)
            with sem_mix:
                if audio_only:
                    ext = ".mp3" if audio_fmt == "mp3" else ".m4a"
                else:
                    ext = ".mp4"
                # v1.28 F3-01-R1：原子占位（O_CREAT|O_EXCL）证明输出文件归属本任务 ——
                # 命名序列与 _unique_path 完全一致（name、name (2)、…）；并发任务不会拿到同一个新名；
                # 清理时再核对 (st_dev, st_ino) 仍是本次占位的那个文件，路径被替换则不删。
                want = safe_name("%s P%d %s" % (title, idx, part)) + ext
                wbase, wext = os.path.splitext(want)
                out = None
                n = 1
                while out is None:
                    cand = os.path.join(folder, want if n == 1 else "%s (%d)%s" % (wbase, n, wext))
                    try:
                        fd = os.open(cand, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    except FileExistsError:
                        n += 1
                        continue
                    try:
                        ost = os.fstat(fd)
                        out_id = (ost.st_dev, ost.st_ino)
                    finally:
                        os.close(fd)
                    out = cand

                def _drop_partial_out():
                    # v1.28 F3-01：只清理本次合并以 O_EXCL 占位、且 inode 仍属于本任务的无效产物；
                    # 无法确认归属时不删；清理失败不得覆盖原始错误。
                    try:
                        st = os.lstat(out)
                    except OSError:
                        return
                    if (st.st_dev, st.st_ino) != out_id:
                        return
                    try:
                        os.remove(out)
                    except OSError:
                        pass

                try:
                    ff = _ffmpeg_bin()
                    if audio_only:
                        src = asrc if os.path.exists(asrc) else vsrc
                        if audio_fmt == "mp3":
                            cmd = [ff, "-y", "-loglevel", "error", "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", out]
                        else:
                            cmd = [ff, "-y", "-loglevel", "error", "-i", src, "-vn", "-c:a", "copy", out]
                    else:
                        cmd = [ff, "-y", "-loglevel", "error", "-i", vsrc]
                        if os.path.exists(asrc):
                            if audio_fmt == "mp3":
                                cmd += ["-i", asrc, "-c:v", "copy", "-c:a", "libmp3lame", "-b:a", "192k"]
                            else:
                                cmd += ["-i", asrc, "-c:v", "copy", "-c:a", "copy"]
                        elif audio_fmt == "mp3":
                            # 单文件流（durl）没有独立音轨：音轨内嵌在 vsrc 里，也要真的转成 MP3 才算兑现配置
                            cmd += ["-c:v", "copy", "-c:a", "libmp3lame", "-b:a", "192k"]
                        cmd += ["-movflags", "+faststart", out]
                    rr = subprocess.run(cmd, capture_output=True, timeout=1800)
                    if rr.returncode != 0 or not os.path.exists(out):
                        err = "合并失败：%s" % ((rr.stderr or b"")[:80].decode("utf-8", "replace") or "ffmpeg 出错")
                        raise _BiliItemError("MERGE_FAILED", err)
                    # v1.28 F3-01-R2：输出存在性/大小校验也在清理保护内（getsize 等 OSError 同样清理本任务产物，原异常照常上抛）
                    sz = os.path.getsize(out) if os.path.exists(out) else 0
                    if sz <= 0:
                        raise _BiliItemError("MERGE_FAILED", "合并完成但产物为空")
                except BaseException:
                    _drop_partial_out()
                    raise
            upd(it, state="done", percent=100, speed=0, file=out, size=sz)
            try:
                _hist_add({"id": jid, "file": "", "path": out, "name": os.path.basename(out),
                           "title": "%s P%d" % (title, idx), "platform": "哔哩哔哩", "size": sz,
                           "at": int(time.time()), "kind": "audio" if audio_only else "video"})
            except Exception:
                pass
        except Exception as e:
            # 归类口径（非时间排序）：不看错误实际发生的时间，只看进入本分支时的取消标志。
            # 因此：取消请求可能让「错误已发生、但尚未完成状态归类的运行期错误」最终记为 cancelled。
            # 已写入终态（done/failed）的子项不会再进入本分支，保持原状。
            if isinstance(e, _BiliCancelled):
                upd(it, state="cancelled", speed=0)
            elif isinstance(e, _BiliItemError) and e.code in (
                    "QUALITY_MISMATCH", "CODEC_MISMATCH", "AUDIO_UNAVAILABLE"):
                upd(it, state="failed", error=str(e)[:140], speed=0, error_code=e.code)
            elif stopped():
                upd(it, state="cancelled", speed=0, error=str(e)[:140],
                    error_code=getattr(e, "code", "") or "")
            elif isinstance(e, _BiliItemError):
                upd(it, state="failed", error=str(e)[:140], speed=0, error_code=e.code)
            else:
                upd(it, state="failed", error=str(e)[:140], speed=0, error_code="UNKNOWN")

    ths = [threading.Thread(target=work, args=(it,), daemon=True) for it in items]
    for t in ths:
        t.start()
    total = len(items)
    while any(t.is_alive() for t in ths):
        with JOBS_LOCK:
            done = sum(1 for x in items if x.get("state") == "done")
            failed = sum(1 for x in items if x.get("state") == "failed")
            pcts = [float(x.get("percent") or 0) for x in items]
            spd = sum(int(x.get("speed") or 0) for x in items if x.get("state") == "downloading")
        _job_update(jid, progress=min(99, int(sum(pcts) / max(1, total))),
                    message="%d / %d 已完成" % (done, total), done=done, failed=failed, speed=spd)
        time.sleep(0.6)
    with JOBS_LOCK:
        # 收尾归一化：子线程若异常退出（BaseException / 被杀）没写结果，不能让父任务把它算成「未完成」
        for x in items:
            if x.get("state") not in ("done", "failed", "cancelled"):
                x["state"] = "failed"
                x["error"] = "子任务异常结束（未写入结果）"
                x["error_code"] = "UNKNOWN"
                x["speed"] = 0
        states = [x.get("state") for x in items]
        done = sum(1 for s in states if s == "done")
        failed = sum(1 for s in states if s == "failed")
        cancelled_n = sum(1 for s in states if s == "cancelled")
        cancelled = cancelled_n > 0
    upd_j = {"progress": 100, "done": done, "failed": failed, "speed": 0, "finishedAt": int(time.time())}
    if _job_canceled(jid):
        # 整任务取消：用户主动停掉全部，按已取消收尾（保留已完成数量）
        upd_j.update(status="canceled", message="已取消（完成 %d / %d）" % (done, total))
    elif cancelled and done > 0 and failed == 0 and done + cancelled_n == total:
        # v1.30 INT-04-02：只取消了部分分 P、其余全部成功 → 父任务按「已完成」收尾并标明取消数（不再把整组显示为已取消）
        upd_j.update(status="done", message="完成 %d / %d（取消 %d）" % (done, total, cancelled_n))
    elif cancelled:
        upd_j.update(status="canceled", message="已取消（完成 %d / %d）" % (done, total))
    elif failed == 0 and done == total:
        upd_j.update(status="done", message="全部完成（%d / %d）" % (done, total))
    elif done > 0:
        upd_j.update(status="done", message="完成 %d / %d，失败 %d" % (done, total, failed))
    else:
        upd_j.update(status="error", message="全部失败", error="%d 个分 P 下载失败" % failed)
    # WIN-05-FIX D6（关联信息）：把本任务实际落盘的产物写回任务记录（output_files / path / size），
    # 否则 /api/jobs/<id> 看到的是 output_files=[]、path=""、size=0，而 /api/bili/batch/<id> 与历史里却有文件。
    outs = []
    for x in items:
        if x.get("state") == "done" and x.get("file"):
            f = str(x.get("file"))
            outs.append(f if os.path.isabs(f) else os.path.join(_dl_dir(), f))
    if outs:
        upd_j["output_files"] = outs
        if len(outs) == 1:
            sz1 = 0
            try:
                sz1 = os.path.getsize(outs[0])
            except OSError:
                sz1 = int([x for x in items if x.get("state") == "done"][0].get("size") or 0)
            upd_j.update(path=outs[0], name=os.path.basename(outs[0]), size=sz1)
        else:
            upd_j["size"] = sum(int(x.get("size") or 0) for x in items if x.get("state") == "done")
    _job_update(jid, **upd_j)
    shutil.rmtree(work_dir, ignore_errors=True)


@app.get("/api/bili/batch/<jid>")
def bili_batch_get(jid):
    """父任务进度（含每个子任务 P 的状态 / 进度 / 实际画质 / 文件）。"""
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return jsonify(ok=False, error="任务不存在"), 404
        items = [dict(x) for x in (j.get("items") or [])]
        out = {"ok": True, "id": jid, "status": _pub_status(j.get("status")), "title": j.get("title") or "",
               "message": j.get("message") or "", "progress": j.get("progress") or 0,
               "total": len(items), "done": sum(1 for x in items if x.get("state") == "done"),
               "failed": sum(1 for x in items if x.get("state") == "failed"),
               "cancelled": sum(1 for x in items if x.get("state") == "cancelled"),
               "speed": j.get("speed") or 0, "dir": _dl_dir(), "error": j.get("error") or "",
               "audio_only": bool(j.get("audio_only")), "quality": j.get("quality") or "auto",
               "codec": j.get("codec") or "any", "audio": j.get("audio") or "m4a"}
        out["items"] = items
    for it in items:
        it["file"] = os.path.basename(it.get("file") or "")
    return jsonify(out)

def _new_job_record(kind, body, now=None):
    """创建统一任务记录（不启动线程）。kind ∈ vendor/images/yt/bili/audio/image/group。"""
    now = int(now or time.time())
    j = {"id": uuid.uuid4().hex[:10], "kind": kind,
         "parent_id": str(body.get("parent_id") or ""), "item_id": str(body.get("item_id") or ""),
         "attempt": int(body.get("attempt") or 0), "retry_of": str(body.get("retry_of") or ""),
         "source_url": str(body.get("source_url") or ""),
         "item_index": body.get("item_index"), "variant_index": body.get("variant_index"),
         "refresh": body.get("refresh") if isinstance(body.get("refresh"), dict) else None,
         "title": str(body.get("title") or "")[:160], "platform": str(body.get("platform") or ""),
         "quality": str(body.get("quality") or ""),
         "selected_variant": str(body.get("selected_variant") or body.get("quality") or ""),
         "status": "queued", "progress": 0, "message": "排队中", "error": "", "error_code": "",
         "name": "", "path": "", "dir": "", "size": 0, "output_files": [],
         "createdAt": now, "created_at": now, "startedAt": 0, "started_at": 0,
         "finishedAt": 0, "finished_at": 0, "cancel": False, "_started": False,
         "thumb": _safe_thumb(body.get("thumb"))}
    if kind == "vendor":
        j["url"] = body.get("url") or ""
        j["filename"] = body.get("filename") or body.get("title") or "video"
        _mk = str(body.get("media_kind") or "")
        j["media_kind"] = _mk if _mk in ("audio", "image") else "video"
    elif kind == "images":
        j["urls"] = body.get("urls") or []
        j["mode"] = body.get("mode") or "files"
    elif kind == "yt":
        if not isinstance(body.get("body"), dict):
            raise ValueError("yt 任务缺少 body")
        j["body"] = body.get("body")
    elif kind == "bili":
        j["bvid"] = _bili_bvid(str(body.get("bvid") or body.get("url") or ""))
        j["title"] = str(body.get("title") or "")[:160]
        j["quality"] = str(body.get("quality") or "auto")
        j["codec"] = str(body.get("codec") or "any")
        j["audio"] = str(body.get("audio") or "m4a")
        j["audio_only"] = bool(body.get("audio_only"))
        j["fresh_streams"] = bool(body.get("fresh_streams"))
        j["done"] = 0
        j["failed"] = 0
        j["speed"] = 0
        items_ = []
        for k, pg in enumerate(body.get("pages") or []):
            items_.append({"i": int(pg.get("i") or (k + 1)), "cid": int(pg.get("cid") or 0),
                           "title": str(pg.get("title") or "")[:200],
                           "duration": int(pg.get("duration") or 0),
                           "state": "pending", "percent": 0, "speed": 0, "error": "",
                           "file": "", "size": 0, "actual": "", "codec_label": "",
                           "error_code": "", "audio_mode": "", "actual_qn": 0, "actual_codec_id": 0})
        if not items_:
            raise ValueError("bili 任务缺少 pages")
        j["items"] = items_
    elif kind == "audio":
        j["url"] = body.get("url") or ""
        j["codec"] = "m4a" if body.get("codec") == "m4a" else "mp3"
        j["filename"] = body.get("filename") or body.get("title") or "audio"
    elif kind == "image":
        j["url"] = body.get("url") or ""
        j["dest_dir"] = str(body.get("dest_dir") or "")
        j["index"] = int(body.get("index") or 0)
    elif kind == "group":
        j["group_type"] = str(body.get("group_type") or "general")
        j["group_mode"] = "zip" if body.get("group_mode") == "zip" else "files"
        j["children"] = []
        j["img_folder"] = ""
        j["work_dir"] = ""
        j["zip_path"] = ""
        j["_monitoring"] = False
        j["done"] = 0
        j["failed"] = 0
        j["cancelled"] = 0
    else:
        raise ValueError("kind 只能是 vendor / yt / images / bili / audio / image / group")
    return j


@app.post("/api/jobs")
def jobs_create():
    body = request.get_json(silent=True) or {}
    kind = str(body.get("kind") or "")
    if kind not in ("vendor", "yt", "images", "bili", "audio", "image", "group"):
        return jsonify(ok=False, error="kind 只能是 vendor / yt / images / bili / audio / image / group"), 400
    now = int(time.time())
    if kind == "group":
        specs = body.get("children")
        if not isinstance(specs, list) or not specs:
            return jsonify(ok=False, error="group 任务需要非空 children"), 400
        if len(specs) > 200:
            return jsonify(ok=False, error="一次提交的子任务不能超过 200 个"), 400
        try:
            parent = _new_job_record("group", body, now)
            if body.get("group_type") not in (None, "", "general", "images"):
                raise ValueError("group_type 只能是 general / images")
            if not body.get("group_type"):
                parent["group_type"] = "images" if all(isinstance(c, dict) and c.get("kind") == "image" for c in specs) else "general"
            child_jobs = []
            for sp in specs:
                if not isinstance(sp, dict):
                    raise ValueError("children 的每一项必须是对象")
                ck = str(sp.get("kind") or "")
                if ck == "group" or ck not in ("vendor", "yt", "images", "bili", "audio", "image"):
                    raise ValueError("不支持的子任务类型: " + (ck or "空"))
                sb = dict(sp)
                sb["parent_id"] = parent["id"]
                child_jobs.append(_new_job_record(ck, sb, now))
            parent["children"] = [c["id"] for c in child_jobs]
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        with _TASK_GATE:
            if _UPDATE_GATE.get("active"):
                return jsonify(ok=False, error="正在更新，暂时不能开始新的下载任务，等更新完成后再试"), 409
            with JOBS_LOCK:
                for c in reversed(child_jobs):
                    JOBS[c["id"]] = c
                    JOBS_ORDER.insert(0, c["id"])
                JOBS[parent["id"]] = parent
                JOBS_ORDER.insert(0, parent["id"])
                while len(JOBS_ORDER) > JOBS_MAX:
                    old = JOBS_ORDER.pop()
                    JOBS.pop(old, None)
        threading.Thread(target=_run_job, args=(parent["id"],), daemon=True).start()
        out = _job_pub(parent)
        out["child_jobs"] = [_job_pub(c) for c in child_jobs]
        return jsonify(ok=True, job=out, children=out["child_jobs"])
    try:
        j = _new_job_record(kind, body, now)
    except ValueError as e:
        return jsonify(ok=False, error=str(e)), 400
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return jsonify(ok=False, error="正在更新，暂时不能开始新的下载任务，等更新完成后再试"), 409
        with JOBS_LOCK:
            JOBS[j["id"]] = j
            JOBS_ORDER.insert(0, j["id"])
            if len(JOBS_ORDER) > JOBS_MAX:
                old = JOBS_ORDER.pop()
                JOBS.pop(old, None)
    threading.Thread(target=_run_job, args=(j["id"],), daemon=True).start()
    return jsonify(ok=True, job=_job_pub(j))


@app.get("/api/jobs")
def jobs_list():
    with JOBS_LOCK:
        # v1.30 INT-03-05：被重试替换掉的旧执行代次（superseded）不再出现在队列列表里
        raw = [JOBS[i] for i in JOBS_ORDER if i in JOBS and not JOBS[i].get("superseded")]
    items = [_job_pub(x) for x in raw]
    active = sum(1 for x in raw if x.get("status") in ("queued", "running"))
    vis = list(items[:80])
    seen = set(x["id"] for x in vis)
    for x in vis:
        if x.get("kind") == "group":
            for cid in x.get("children") or []:
                if cid in seen:
                    continue
                with JOBS_LOCK:
                    cj = JOBS.get(cid)
                if cj:
                    seen.add(cid)
                    vis.append(_job_pub(cj))
    vis.sort(key=lambda x: (-(x.get("createdAt") or 0),))
    return jsonify(ok=True, items=vis, total=len(items), active=active)


@app.get("/api/jobs/<jid>")
def job_get(jid):
    """v1.30 INT-03-04：单个任务视图（主页/批量页轮询用），含子任务与汇总计数。"""
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return jsonify(ok=False, error="任务不存在或已被清理"), 404
        out = _job_pub(j)
        ch = []
        for cid in (j.get("children") or []):
            cj = JOBS.get(cid)
            if cj:
                ch.append(_job_pub(cj))
    out["child_jobs"] = ch
    return jsonify(ok=True, job=out, children=ch)


@app.get("/api/tasks")
def tasks_list():
    """统一任务视图（JOBS 父子任务 + 主页直连的 YT_TASKS 根任务），供排查与测试；不改变现有任务接口。"""
    with JOBS_LOCK:
        raw = [JOBS[i] for i in JOBS_ORDER if i in JOBS and not JOBS[i].get("superseded")]
    jobs = [_job_pub(x) for x in raw]
    yts = []
    with YT_LOCK:
        for t in list(YT_TASKS.values()):
            tid_ = str(t.get("id") or "")
            if tid_.startswith("aud_"):
                continue   # 由 JOBS(kind=audio) 包装，避免重复
            if t.get("job_id"):
                continue   # v1.30 INT-03-05：由 JOBS(kind=yt) 派生的执行任务已在 jobs 里，避免重复显示
            st = {"running": "running", "done": "done", "error": "failed", "canceled": "cancelled"}.get(t.get("state"), "running")
            mode = str(t.get("mode") or "video")
            fname = ""
            if st == "done":
                fobj = t.get("file") if isinstance(t.get("file"), dict) else {}
                fname = str(fobj.get("f") or "")
            yts.append({"id": tid_, "kind": ("audio" if mode == "audio" else ("gif" if mode == "gif" else "yt")),
                        "parent_id": "", "title": t.get("title") or "",
                        "platform": t.get("platform") or "", "status": st,
                        "progress": int(float(t.get("percent") or 0)), "error": t.get("error") or "",
                        "selected_variant": t.get("label") or ("音频 " + str(t.get("codec") or "").upper() if mode == "audio" else ""),
                        "source_url": t.get("url") or "", "thumb": _safe_thumb(t.get("thumb")),
                        "file": fname, "createdAt": int(t.get("t0") or 0), "created_at": int(t.get("t0") or 0),
                        "total": 1, "done": 1 if st == "done" else 0, "failed": 1 if st == "failed" else 0,
                        "cancelled": 1 if st == "cancelled" else 0})
    return jsonify(ok=True, jobs=jobs, yt_tasks=yts)


@app.post("/api/jobs/<jid>/cancel")
def jobs_cancel(jid):
    body = request.get_json(silent=True) or {}
    item_i = body.get("item") if isinstance(body, dict) else None
    with JOBS_LOCK:
        j = JOBS.get(jid)
        if not j:
            return jsonify(ok=False, error="任务不存在"), 404
        st = j.get("status")
        if st in ("done", "error", "canceled"):
            # 终态任务不能被取消覆盖
            return jsonify(ok=True, already_finished=True, status=_job_pub(j)["status"])
        if item_i is not None and j.get("kind") == "bili":
            # v1.30 INT-04-02：B站分P 任务支持单独取消某一个分 P（其他分 P 继续执行）
            try:
                want = int(item_i)
            except (TypeError, ValueError):
                return jsonify(ok=False, error="分 P 编号无效"), 400
            hit = None
            for x in (j.get("items") or []):
                try:
                    if int(x.get("i") or 0) == want:
                        hit = x
                        break
                except (TypeError, ValueError):
                    continue
            if hit is None:
                return jsonify(ok=False, error="没有这个分 P"), 404
            if hit.get("state") in ("done", "failed", "cancelled"):
                return jsonify(ok=True, already_finished=True, item=want)
            hit["cancel"] = True
            return jsonify(ok=True, canceling=True, item=want)
        j["cancel"] = True
        if j.get("kind") == "group":
            for cid in j.get("children") or []:
                c = JOBS.get(cid)
                if c and c.get("status") in ("queued", "running"):
                    c["cancel"] = True
    return jsonify(ok=True, canceling=True)


@app.post("/api/jobs/<jid>/open")
def jobs_open(jid):
    """按任务 ID 打开产物位置（前端不传路径）。"""
    with JOBS_LOCK:
        j = dict(JOBS.get(jid) or {})
    if not j:
        return jsonify(ok=False, error="任务不存在"), 404
    p = j.get("path") or ""
    if not p or not _path_root(p):
        return jsonify(ok=False, error="任务没有可打开的文件或路径不在允许目录"), 400
    if not (os.path.isfile(p) or os.path.isdir(p)):
        return jsonify(ok=False, error="文件不存在，可能已被清理"), 404
    try:
        _reveal_path(p)
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e)[:120])


def _looks_expired(err):
    s = str(err or "")
    return any(t in s for t in ("HTTP 403", "HTTP 401", "HTTP 410", "403", "410", "过期", "expired"))


def _refresh_vendor_url(ref):
    try:
        src = (ref or {}).get("source_url") or ""
        if not src:
            return ""
        dd = _vendor_parse_data(src)
        if not isinstance(dd, dict) or not dd:
            return ""
        ik = ref.get("item_kind") or "video"
        ii = int(ref.get("item_index") or 0)
        vi = int(ref.get("variant_index") or 0)
        if ik == "image":
            imgs = dd.get("image_list") or []
            if 0 <= ii < len(imgs):
                im = imgs[ii]
                return im.get("url") if isinstance(im, dict) else str(im or "")
            return ""
        if ik == "audio":
            return dd.get("audio_url") or ""
        qs = dd.get("qualities") or []
        if ii == 0:
            if len(qs) > 1:
                if 0 <= vi < len(qs):
                    q = qs[vi]
                    return q.get("url") if isinstance(q, dict) else ""
                return ""
            return dd.get("video_url") or ""
        vl = dd.get("video_list") or []
        k = ii - 1
        if 0 <= k < len(vl):
            v = vl[k]
            return v if isinstance(v, str) else (v.get("url") if isinstance(v, dict) else "")
    except Exception:
        pass
    return ""


def _build_retry_spec(old):
    kind = old.get("kind")
    base = {"kind": kind, "title": old.get("title") or "", "platform": old.get("platform") or "",
            "quality": old.get("quality") or "", "selected_variant": old.get("selected_variant") or "",
            "item_id": old.get("item_id") or "", "parent_id": old.get("parent_id") or "",
            "source_url": old.get("source_url") or "", "item_index": old.get("item_index"),
            "variant_index": old.get("variant_index"),
            "attempt": int(old.get("attempt") or 0) + 1, "retry_of": old.get("id") or ""}
    if kind == "vendor":
        base.update({"url": old.get("url") or "", "filename": old.get("filename") or old.get("title") or "video",
                     "media_kind": old.get("media_kind") or "video", "refresh": old.get("refresh")})
        if old.get("refresh") and _looks_expired(old.get("error")):
            nu = _refresh_vendor_url(old.get("refresh"))
            if not nu:
                return None, "直链可能已过期且无法自动刷新，请回到主页重新解析原链接后再下载"
            base["url"] = nu
        return base, ""
    if kind == "audio":
        base.update({"url": old.get("url") or "", "codec": old.get("codec") or "mp3",
                     "filename": old.get("filename") or old.get("title") or "audio", "refresh": old.get("refresh")})
        if old.get("refresh") and _looks_expired(old.get("error")):
            nu = _refresh_vendor_url(old.get("refresh"))
            if not nu:
                return None, "直链可能已过期且无法自动刷新，请回到主页重新解析原链接后再下载"
            base["url"] = nu
        return base, ""
    if kind == "yt":
        body = dict(old.get("body") or {})
        sid = body.get("sid") or ""
        valid = bool(sid) and sid in YT_SESSIONS
        if not valid and old.get("source_url"):
            try:
                res = yt_parse(old.get("source_url"))
            except Exception as e:
                res = {"ok": False, "error": str(e)[:80]}
            if not res.get("ok"):
                return None, "资源会话已过期且重新解析失败：" + str(res.get("error") or "未知原因")
            nsid = (res.get("yt") or {}).get("sid") or ""
            if not nsid:
                return None, "重新解析没有产生下载会话"
            body["sid"] = nsid
            if old.get("item_index") is not None:
                body["item"] = int(old.get("item_index") or 0)
            if old.get("variant_index") is not None:
                body["index"] = int(old.get("variant_index") or 0)
        elif not valid:
            return None, "清晰度会话已过期，请回到主页重新解析原链接后再下载"
        base["body"] = body
        return base, ""
    if kind == "bili":
        # WIN-05-FIX D1：bili 任务的记录里保存的是 items（每个分 P 一条），没有 pages 字段；
        # 旧代码直接取 old["pages"] → []，重试时 _new_job_record 抛「bili 任务缺少 pages」（HTTP 400）。
        # 现在按分 P 状态重建 pages：只重跑「失败 / 已取消」的分 P，成功的分 P 不重复下载。
        pages = []
        items_old = [x for x in (old.get("items") or []) if isinstance(x, dict)]
        if items_old:
            for x in items_old:
                if x.get("state") not in ("failed", "cancelled"):
                    continue
                # D1 边界（WIN-05-FIX 补充）：已被某个重试任务接替过的分 P 不再重复下单
                if x.get("retried_by"):
                    continue
                try:
                    pages.append({"i": int(x.get("i") or 0), "cid": int(x.get("cid") or 0),
                                  "title": str(x.get("title") or ""), "duration": int(x.get("duration") or 0)})
                except (TypeError, ValueError):
                    continue
        else:
            # 兼容历史上只有 pages 的形状（防御性，不依赖它）
            for pg in (old.get("pages") or []):
                if not isinstance(pg, dict):
                    continue
                try:
                    pages.append({"i": int(pg.get("i") or 0), "cid": int(pg.get("cid") or 0),
                                  "title": str(pg.get("title") or ""), "duration": int(pg.get("duration") or 0)})
                except (TypeError, ValueError):
                    continue
        if not pages:
            took = False
            for x in items_old:
                if x.get("state") in ("failed", "cancelled") and x.get("retried_by"):
                    took = True
                    break
            if took:
                return None, "失败 / 取消的分 P 已由重试任务接替，请到新的任务里重试"
            return None, "没有需要重试的分 P（失败 0 · 取消 0）"
        base.update({"bvid": old.get("bvid") or "", "pages": pages,
                     "quality": old.get("quality") or "auto", "codec": old.get("codec") or "any",
                     "audio": old.get("audio") or "m4a", "audio_only": bool(old.get("audio_only")),
                     "fresh_streams": True})
        return base, ""
    if kind == "images":
        base.update({"urls": old.get("urls") or [], "mode": old.get("mode") or "files"})
        return base, ""
    if kind == "image":
        base.update({"url": old.get("url") or "", "dest_dir": old.get("dest_dir") or "",
                     "index": old.get("index") or 0})
        return base, ""
    return None, "该任务类型不支持重试"


def _job_retryable(old):
    """WIN-05-FIX D1：能否重试。

    - 状态终态为失败 / 已取消（group 另外允许 partial）；
    - 已被重试代次替换的旧任务（superseded）不再可重试 —— 重试只发生在新一代任务上，避免同一分 P 反复生成代次；
    - bili 任务按分 P 判断：只有「失败 / 已取消 且 还没有被重试接替（retried_by 为空）」的分 P 才算可重试；
      父任务整体按「完成 x / y，失败 z」收尾（status=done）时，只要还有这样的分 P 也允许重试。
    注意：本函数会在持有 JOBS_LOCK 时被 _job_pub 调用，内部不得再取任何锁。"""
    if not isinstance(old, dict):
        return False
    if old.get("superseded"):
        return False
    st = old.get("status")
    kind = old.get("kind")
    if kind == "group":
        return st in ("error", "partial", "canceled")
    if kind == "bili":
        items_old = [x for x in (old.get("items") or []) if isinstance(x, dict)]
        if items_old:
            for x in items_old:
                if x.get("state") in ("failed", "cancelled") and not x.get("retried_by"):
                    return True
            return False
        return st in ("error", "canceled")
    return st in ("error", "canceled")


def _retry_single(old_jid):
    """为失败/取消的子任务创建新的执行代次（新任务 ID），保留原父任务与内容关联；不重复执行已完成任务。"""
    with JOBS_LOCK:
        old = dict(JOBS.get(old_jid) or {})
    if not old:
        return {"ok": False, "error": "任务不存在"}
    if not _job_retryable(old):
        return {"ok": False, "error": "只有失败或已取消的任务可以重试"}
    spec, err = _build_retry_spec(old)
    if err:
        return {"ok": False, "error": err}
    kind = spec.pop("kind")
    try:
        nj = _new_job_record(kind, spec)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    nj["attempt"] = int(old.get("attempt") or 0) + 1
    nj["retry_of"] = old_jid
    parent_id = old.get("parent_id") or ""
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return {"ok": False, "error": "正在更新，暂时不能重试"}
        with JOBS_LOCK:
            JOBS[nj["id"]] = nj
            JOBS_ORDER.insert(0, nj["id"])
            oj = JOBS.get(old_jid)
            if oj is not None:
                # WIN-05-FIX D1：bili 任务重试只重建「失败 / 取消」的分 P；旧任务里还有成功分 P 时，
                # 旧记录继续留在队列/任务视图里（已完成的分 P 与历史仍可查看），只有整代被替换才标 superseded。
                keep_old = False
                if old.get("kind") == "bili":
                    keep_old = any((isinstance(x, dict) and x.get("state") == "done")
                                   for x in (old.get("items") or []))
                if not keep_old:
                    oj["superseded"] = True   # v1.30 INT-03-05：旧执行代次保留但不再出现在队列/任务视图
                # WIN-05-FIX 补充（D1 幂等）：给被本次重试接手的旧分 P 记上 retried_by，
                # 之后再点旧任务的「重试」不会给同一个分 P 再生成一份代次（成功过的分 P 本来就不在内）。
                if old.get("kind") == "bili":
                    try:
                        _newkeys = set((int(y.get("i") or 0), int(y.get("cid") or 0))
                                       for y in (nj.get("items") or []) if isinstance(y, dict))
                        for x in (oj.get("items") or []):
                            if not isinstance(x, dict) or x.get("retried_by"):
                                continue
                            if (int(x.get("i") or 0), int(x.get("cid") or 0)) in _newkeys:
                                x["retried_by"] = nj["id"]
                    except Exception:
                        pass
            if parent_id and parent_id in JOBS:
                pj = JOBS[parent_id]
                ch = list(pj.get("children") or [])
                if old_jid in ch:
                    ch[ch.index(old_jid)] = nj["id"]
                else:
                    ch.append(nj["id"])
                pj["children"] = ch
            while len(JOBS_ORDER) > JOBS_MAX:
                oldid = JOBS_ORDER.pop()
                JOBS.pop(oldid, None)
    if parent_id and parent_id in JOBS:
        need_monitor = False
        with JOBS_LOCK:
            pj = JOBS.get(parent_id)
            if pj:
                if pj.get("_monitoring"):
                    need_monitor = False
                elif pj.get("status") in ("done", "error", "partial", "canceled"):
                    pj.update(status="queued", progress=0, message="重试排队中…", error="", error_code="",
                              finishedAt=0, finished_at=0, cancel=False, speed=0)
                    need_monitor = True
                elif pj.get("status") in ("queued", "running"):
                    need_monitor = True
        if need_monitor:
            threading.Thread(target=_run_group_job, args=(parent_id,), daemon=True).start()
    else:
        threading.Thread(target=_run_job, args=(nj["id"],), daemon=True).start()
    return {"ok": True, "job": _job_pub(nj), "parent_id": parent_id}


@app.post("/api/jobs/<jid>/retry")
def jobs_retry(jid):
    with JOBS_LOCK:
        old = dict(JOBS.get(jid) or {})
    if not old:
        return jsonify(ok=False, error="任务不存在"), 404
    if old.get("kind") == "group":
        if old.get("status") not in ("error", "partial", "canceled"):
            return jsonify(ok=False, error="只有失败、部分完成或已取消的父任务可以重试"), 400
        with JOBS_LOCK:
            targets = [cid for cid in (old.get("children") or [])
                       if (JOBS.get(cid) or {}).get("status") in ("error", "canceled")]
        if not targets:
            return jsonify(ok=False, error="没有需要重试的失败子任务"), 400
        created = []
        errs = []
        for cid in targets:
            r = _retry_single(cid)
            if r.get("ok"):
                created.append(r["job"]["id"])
            else:
                errs.append(r.get("error") or "")
        if not created:
            return jsonify(ok=False, error="无法重试：" + "；".join([e for e in errs if e])[:300]), 400
        with JOBS_LOCK:
            pj = JOBS.get(jid)
            if pj and not pj.get("_monitoring"):
                pj.update(status="queued", progress=0, message="重试排队中…", error="", error_code="",
                          finishedAt=0, finished_at=0, cancel=False, speed=0)
                need_mon = True
            else:
                need_mon = False
        if need_mon:
            threading.Thread(target=_run_group_job, args=(jid,), daemon=True).start()
        with JOBS_LOCK:
            pub = _job_pub(JOBS.get(jid) or {})
        return jsonify(ok=True, job=pub, retried=created, errors=errs)
    if old.get("superseded"):
        return jsonify(ok=False, error="该任务已被重试任务替换，请到新的任务里操作"), 400
    if old.get("kind") == "bili":
        # 先把「为什么不能重试」说准：没有失败分 P / 分 P 已被重试任务接替 等
        _spec, _err = _build_retry_spec(old)
        if _err:
            return jsonify(ok=False, error=_err), 400
    elif not _job_retryable(old):
        return jsonify(ok=False, error="只有失败或已取消的任务可以重试"), 400
    r = _retry_single(jid)
    if not r.get("ok"):
        return jsonify(ok=False, error=r.get("error") or "重试失败"), 400
    return jsonify(ok=True, job=r["job"])


@app.post("/api/jobs/clear")
def jobs_clear():
    removed = []
    with JOBS_LOCK:
        for i in list(JOBS_ORDER):
            j = JOBS.get(i)
            if j and j.get("status") in ("done", "error", "canceled", "partial"):
                if j.get("kind") == "group":
                    wd = j.get("work_dir") or ""
                    if wd and os.path.isdir(wd):
                        try:
                            shutil.rmtree(wd, ignore_errors=True)
                        except Exception:
                            pass
                JOBS.pop(i, None)
                JOBS_ORDER.remove(i)
                removed.append(i)
    return jsonify(ok=True, removed=len(removed))


# ---------- v1.24：扩展「加入批量列表」收件箱（batch.html 打开时自动取走） ----------
INBOX_FILE = os.path.join(CACHE_DIR, "batch_inbox.json")
INBOX_LOCK = threading.Lock()


def _inbox_load():
    try:
        with open(INBOX_FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except Exception:
        return []


def _inbox_save(items):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(INBOX_FILE, "w", encoding="utf-8") as f:
            json.dump(items[:200], f, ensure_ascii=False)
    except Exception:
        pass


@app.get("/api/batch/inbox")
def batch_inbox_get():
    return jsonify(ok=True, items=_inbox_load())


@app.post("/api/batch/inbox")
def batch_inbox_add():
    body = request.get_json(silent=True) or {}
    url = str(body.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        return jsonify(ok=False, error="链接不对"), 400
    title = str(body.get("title") or "")[:120]
    with INBOX_LOCK:
        items = _inbox_load()
        if not any(x.get("url") == url for x in items if isinstance(x, dict)):
            items.insert(0, {"url": url, "title": title, "at": int(time.time())})
            _inbox_save(items)
        n = len(items)
    return jsonify(ok=True, count=n)


@app.post("/api/batch/inbox/clear")
def batch_inbox_clear():
    with INBOX_LOCK:
        _inbox_save([])
    return jsonify(ok=True)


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


# ---------- 登录态（Cookie）管理 ----------
# 设计目标：浏览器里复制的 Cookie 粘进来保存就生效，不用手改 .env、不用重启。
# - 国内平台（kind=vendor）：写入解析引擎自己的 SQLite（system_settings.cookie_*），
#   vendor 每次解析都会重新读取（get_platform_cookie 优先读数据库），所以即时生效。
# - 海外平台（kind=yt）：解析引擎不参与，yt-dlp 读 cookies.txt；这里按平台把 Cookie
#   转成 Netscape 格式并合并进同一个 cookies.txt，下次解析/下载就是新登录态。

VENDOR_DIR = os.path.join(BASE, "vendor-media-parser")
PARSER_DB = os.path.join(VENDOR_DIR, "data", "media_parser.db")
YT_COOKIE_HEADER = (
    "# Netscape HTTP Cookie File\n"
    "# 由清影「关于清影 → 登录态」维护，yt-dlp / curl 可直接读取\n\n"
)

COOKIE_PLATFORMS = [
    {
        "key": "youtube", "name": "YouTube", "group": "yt", "kind": "yt",
        "domains": ("youtube.com", "youtu.be", "google.com"),
        "raw_domains": (".youtube.com",),
        "required": (), "expect": ("SAPISID", "__Secure-3PAPISID", "SID", "LOGIN_INFO"),
        "hint": "在已登录 YouTube 的浏览器里登录 youtube.com → F12 → Network → 任一请求 → 复制 Request Headers 的 Cookie 整段；或用上方「导入 cookies.txt」。",
    },
    {
        "key": "x", "name": "X（Twitter）", "group": "yt", "kind": "yt",
        "domains": ("x.com", "twitter.com"),
        "raw_domains": (".x.com", ".twitter.com"),
        "required": ("auth_token", "ct0"), "expect": (),
        "hint": "登录 x.com → F12 → Network → 任一请求 → 复制 Cookie 整段；必须包含 auth_token 和 ct0（成人 / 敏感推文、多视频推文需要登录态）。",
    },
    {
        "key": "tiktok", "name": "TikTok", "group": "yt", "kind": "yt",
        "domains": ("tiktok.com",),
        "raw_domains": (".tiktok.com",),
        "required": (), "expect": ("sessionid", "sessionid_ss"),
        "hint": "登录 tiktok.com → F12 → Network → 任一请求 → 复制 Cookie 整段（通常含 sessionid / sessionid_ss）。",
    },
    {
        "key": "xiaohongshu", "name": "小红书", "group": "vendor", "kind": "vendor",
        "db": "cookie_xiaohongshu", "env": "XIAOHONGSHU_COOKIE",
        "domains": ("xiaohongshu.com", "xhslink.com"),
        "required": (), "expect": ("a1", "web_session"),
        "hint": "登录 xiaohongshu.com → 随便点开一条笔记 → F12 → Network → 任一请求 → 复制 Cookie 整段（至少含 a1，登录后含 web_session）。",
    },
    {
        "key": "kuaishou", "name": "快手", "group": "vendor", "kind": "vendor",
        "db": "cookie_kuaishou", "env": "KUAISHOU_COOKIE",
        "domains": ("kuaishou.com", "gifshow.com"),
        "required": (), "expect": ("did", "kpf", "kpn"),
        "hint": "登录 kuaishou.com → F12 → Network → 任一请求 → 复制 Cookie 整段；触发「安全校验」时通常带 did / kpf / kpn 即可。",
    },
    {
        "key": "bilibili", "name": "哔哩哔哩", "group": "vendor", "kind": "vendor",
        "db": "cookie_bilibili", "env": "BILIBILI_COOKIE",
        "domains": ("bilibili.com", "biliapi.net", "bilivideo.com"),
        "required": ("SESSDATA",), "expect": ("bili_jct", "DedeUserID"),
        "hint": "登录 bilibili.com → F12 → Network → 任一请求 → 复制 Cookie 整段；至少含 SESSDATA，带 bili_jct / DedeUserID 更稳（1080P+ / 4K 需要登录）。",
    },
    {
        "key": "douyin", "name": "抖音", "group": "vendor", "kind": "vendor",
        "db": "cookie_douyin", "env": "DOUYIN_COOKIE",
        "domains": ("douyin.com", "iesdouyin.com"),
        "required": (), "expect": ("sessionid", "sessionid_ss", "passport_csrf_token", "odin_tt"),
        "hint": "登录 douyin.com → F12 → Network → 任一请求 → 复制 Cookie 整段；实况动轨 / 短剧需要 UIFID。",
    },
    {
        "key": "weibo", "name": "微博", "group": "vendor", "kind": "vendor",
        "db": "cookie_weibo", "env": "WEIBO_COOKIE",
        "domains": ("weibo.com", "weibo.cn", "sina.com.cn"),
        "required": ("SUB",), "expect": ("SUBP",),
        "hint": "登录 weibo.com → F12 → Network → 任一请求 → 复制 Cookie 整段；核心字段是 SUB。",
    },
    {
        "key": "yuanbao", "name": "微信视频号", "group": "vendor", "kind": "vendor",
        "db": "cookie_yuanbao", "env": "YUANBAO_COOKIE",
        "domains": ("yuanbao.tencent.com", "channels.weixin.qq.com", "weixin.qq.com"),
        "required": ("hy_user", "hy_token"), "expect": (),
        "hint": "登录 yuanbao.tencent.com 后复制 Cookie 整段，需包含 hy_user 与 hy_token；视频号无水印能力依赖它（建议用闲置小号）。",
    },
    {
        "key": "pinduoduo", "name": "拼多多", "group": "vendor", "kind": "vendor",
        "db": "cookie_pinduoduo", "env": "PINDUODUO_COOKIE",
        "domains": ("pinduoduo.com", "yangkeduo.com"),
        "required": ("PDDAccessToken",), "expect": (),
        "hint": "登录 pinduoduo.com → F12 → Network → 任一请求 → 复制 Cookie 整段；多多视频需要 PDDAccessToken。",
    },
    {
        "key": "zhihu", "name": "知乎", "group": "vendor", "kind": "vendor",
        "db": "cookie_zhihu", "env": "ZHIHU_COOKIE",
        "domains": ("zhihu.com",),
        "required": (), "expect": ("z_c0", "d_c0"),
        "hint": "登录 zhihu.com → F12 → Network → 任一请求 → 复制 Cookie 整段（推荐含 z_c0 / d_c0），用于绕过反爬风控。",
    },
    {
        "key": "doubao", "name": "豆包", "group": "vendor", "kind": "vendor",
        "db": "cookie_doubao", "env": "DOUBAO_COOKIE",
        "domains": ("doubao.com",),
        "required": ("sessionid_ss",), "expect": (),
        "hint": "登录 doubao.com → F12 → Network → 任一请求 → 复制 Cookie 整段；需含 sessionid_ss，未配置时视频降级为带水印预览。",
    },
    {
        "key": "jimeng", "name": "即梦 AI", "group": "vendor", "kind": "vendor",
        "db": "cookie_jimeng", "env": "JIMENG_COOKIE",
        "domains": ("jianying.com", "jimeng.jianying.com"),
        "required": (), "expect": ("sessionid",),
        "hint": "登录 jimeng.jianying.com → F12 → Network → 任一请求 → 复制 Cookie 整段；可选增强凭据。",
    },
]

COOKIE_ERROR_HINTS = {
    "XIAOHONGSHU_COOKIE_REQUIRED": ("xiaohongshu", "小红书"),
    "KUAISHOU_COOKIE_REQUIRED": ("kuaishou", "快手"),
    "WECHAT_CHANNELS_COOKIE_REQUIRED": ("yuanbao", "微信视频号"),
    "PINDUODUO_COOKIE_REQUIRED": ("pinduoduo", "拼多多"),
}

# 内置登录浏览器打开的平台入口（登录页优先，拿不准的用首页，用户在里面点登录即可）
COOKIE_LOGIN_URLS = {
    "youtube": "https://accounts.google.com/ServiceLogin?service=youtube&uilel=3&continue=https%3A%2F%2Fwww.youtube.com%2F",
    "x": "https://x.com/i/flow/login",
    "tiktok": "https://www.tiktok.com/login",
    "xiaohongshu": "https://www.xiaohongshu.com/explore",
    "kuaishou": "https://www.kuaishou.com/",
    "bilibili": "https://passport.bilibili.com/login",
    "douyin": "https://www.douyin.com/",
    "weibo": "https://weibo.com/login.php",
    "yuanbao": "https://yuanbao.tencent.com/",
    "pinduoduo": "https://mobile.yangkeduo.com/login.html",
    "zhihu": "https://www.zhihu.com/signin",
    "doubao": "https://www.doubao.com/chat/",
    "jimeng": "https://jimeng.jianying.com/",
}

# 判断「已经登录」的字段（任一命中即可）。不填时退回 required + expect 的并集。
COOKIE_FETCH_FIELDS = {
    "xiaohongshu": ("web_session",),
    "kuaishou": ("passToken", "userId", "kuaishou.server.web_st"),
    "zhihu": ("z_c0",),
}


def _cookie_platform(key):
    for p in COOKIE_PLATFORMS:
        if p["key"] == key:
            return p
    return None


def _cookie_db_get(key):
    try:
        if not os.path.isfile(PARSER_DB):
            return ""
        con = sqlite3.connect(PARSER_DB, timeout=5)
        try:
            row = con.execute("SELECT value FROM system_settings WHERE key = ?", (key,)).fetchone()
            return str(row[0]).strip() if row and row[0] else ""
        finally:
            con.close()
    except sqlite3.Error:
        return ""


def _cookie_db_set(key, value):
    os.makedirs(os.path.dirname(PARSER_DB), exist_ok=True)
    con = sqlite3.connect(PARSER_DB, timeout=10)
    try:
        con.execute("PRAGMA busy_timeout = 10000")
        con.execute("CREATE TABLE IF NOT EXISTS system_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute(
            "INSERT INTO system_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        con.commit()
    finally:
        con.close()


def _cookie_db_del(key):
    try:
        if not os.path.isfile(PARSER_DB):
            return
        con = sqlite3.connect(PARSER_DB, timeout=10)
        try:
            con.execute("DELETE FROM system_settings WHERE key = ?", (key,))
            con.commit()
        finally:
            con.close()
    except sqlite3.Error:
        pass


def _cookie_txt_path():
    """cookies.txt 的读写位置：已有文件就沿用（vendor 优先），没有就新建在 vendor 目录。"""
    return _yt_cookies_file() or os.path.join(VENDOR_DIR, "cookies.txt")


def _domain_hit(domain, patterns):
    d = (domain or "").strip().lower().lstrip(".").split(":")[0]
    if not d:
        return False
    for pat in patterns:
        pat = pat.lower().lstrip(".")
        if d == pat or d.endswith("." + pat):
            return True
    return False


def _parse_netscape_cookies(text):
    rows = []
    for raw in (text or "").splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, flag, path, secure, expiry, name, value = parts
        if not name.strip():
            continue
        rows.append({
            "domain": domain.strip(), "flag": (flag or "TRUE").strip().upper(),
            "path": (path or "/").strip() or "/", "secure": (secure or "TRUE").strip().upper(),
            "expiry": (expiry or "2147483647").strip(), "name": name.strip(), "value": value.strip(),
        })
    return rows


def _parse_cookie_header(text):
    s = re.sub(r"(?i)^\s*(?:set-)?cookie\s*:\s*", "", (text or "").strip())
    pairs = {}
    for chunk in re.split(r"[;\r\n]+", s):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        k = k.strip().strip("'\"")
        v = v.strip().strip("'\"")
        if k:
            pairs[k] = v
    return pairs


def _parse_cookie_input(text):
    """统一解析三种常见格式：Cookie 头整段 / 浏览器扩展 JSON / Netscape cookies.txt。"""
    t = (text or "").strip().lstrip("\ufeff")
    if not t:
        return [], ""
    if t[0] in "[{":
        try:
            obj = json.loads(t)
        except ValueError:
            obj = None
        if obj is not None:
            items = None
            if isinstance(obj, dict) and isinstance(obj.get("cookies"), list):
                items = obj["cookies"]
            elif isinstance(obj, list):
                items = obj
            elif isinstance(obj, dict):
                out = [{"name": str(k).strip(), "value": str(v)} for k, v in obj.items() if str(k).strip()]
                return out, "json"
            if isinstance(items, list):
                out = []
                for it in items:
                    if isinstance(it, dict) and it.get("name") not in (None, "") and it.get("value") is not None:
                        row = {"name": str(it.get("name")).strip(), "value": str(it.get("value"))}
                        if it.get("domain"):
                            row["domain"] = str(it.get("domain"))
                        out.append(row)
                return out, "json"
    lines = [l for l in t.splitlines() if l.strip()]
    if any(l.startswith("#HttpOnly_") or len(l.split("\t")) == 7 for l in lines):
        rows = _parse_netscape_cookies(t)
        if rows:
            return rows, "netscape"
    pairs = _parse_cookie_header(t)
    return [{"name": k, "value": v} for k, v in pairs.items()], "header"


def _select_platform_entries(entries, plat):
    """带域名信息（cookies.txt / JSON）时按平台域名过滤；纯 name=value 整段则全部采用。"""
    with_domain = [e for e in entries if e.get("domain")]
    if not with_domain:
        return entries, False, []
    picked = [e for e in entries if e.get("domain") and _domain_hit(e["domain"], plat["domains"])]
    others = sorted({str(e["domain"]).lstrip(".") for e in with_domain if not _domain_hit(e["domain"], plat["domains"])})
    return picked, True, others


def _yt_file_rows():
    p = _yt_cookies_file()
    if not p:
        return [], ""
    try:
        with open(p, encoding="utf-8", errors="ignore") as f:
            return _parse_netscape_cookies(f.read()), p
    except OSError:
        return [], p


def _platform_status(p, file_rows=None):
    names = set()
    configured = False
    source = ""
    count = 0
    if p["kind"] == "vendor":
        val = _cookie_db_get(p["db"])
        if val:
            configured, source = True, "panel"
        else:
            env = (os.environ.get(p["env"]) or "").strip() or _env_value(p["env"])
            if env:
                configured, source = True, "env"
                val = env
        if configured:
            names = set(_parse_cookie_header(val).keys())
            count = len(names)
    else:
        rows = [r for r in (file_rows or []) if _domain_hit(r["domain"], p["domains"])]
        count = len(rows)
        names = {r["name"] for r in rows}
        configured = bool(rows)
        source = "file" if rows else ""
    required = list(p.get("required", ()))
    missing = [f for f in required if f not in names] if configured else required
    warn = ""
    if configured and missing:
        warn = "缺少必需字段：%s" % "、".join(missing)
    elif configured and p.get("expect") and not any(f in names for f in p["expect"]):
        warn = "没看到 %s 之类的登录字段，可能不是登录后的 Cookie" % " / ".join(list(p["expect"])[:3])
    return {
        "key": p["key"], "name": p["name"], "group": p["group"], "kind": p["kind"],
        "configured": configured, "source": source, "count": count,
        "missing": missing, "warn": warn, "hint": p["hint"],
    }


# ---------- v1.17：解析结果里的「登录态弱提醒」 ----------
# 只在「该平台还没配登录态」时轻轻提一句，并且按各平台实际情况写能拿到什么：
# 有的平台登录能提清晰度（B 站 720P → 1080P，大会员再到 4K），有的只是能过登录 / 风控（画质不变），
# 都不夸大。文案里的能力描述与 COOKIE_PLATFORMS 的 hint、解析器实现保持一致。
COOKIE_TIPS = {
    "bilibili": {
        "name": "哔哩哔哩",
        "missing": "登录 B 站后重新解析可拿到 1080P 原画（未登录一般最高 720P）；大会员账号的 Cookie 还能解锁 1080P+ / 1080P60 / 4K 与更高码率。",
        "low": "已配置 B 站 Cookie，但这次最高只到 {q}：Cookie 可能已过期，可在「登录态」里重新获取；1080P+ / 1080P60 / 4K 还需要大会员账号的 Cookie。",
        "action": "获取 B 站登录态",
    },
    "douyin": {
        "name": "抖音",
        "missing": "登录抖音后可拿到更多内容：实况照片的动态轨（实况）、短剧等需要登录态（UIFID）；清晰度档位以解析结果为准，不因登录变化。",
        "action": "获取抖音登录态",
    },
    "xiaohongshu": {
        "name": "小红书",
        "missing": "小红书部分笔记未登录会直接报 Cookie 错误；配上 Cookie（至少含 a1，登录后带 web_session）即可解析，保存的仍是原图 / 原片，画质不因登录变化。",
        "action": "获取小红书登录态",
    },
    "kuaishou": {
        "name": "快手",
        "missing": "登录快手后可过「安全校验」（did / kpf / kpn），避免部分视频解析被拦；清晰度不因登录提高。",
        "action": "获取快手登录态",
    },
    "weibo": {
        "name": "微博",
        "missing": "登录微博后可下载需要登录的微博视频（Cookie 核心字段 SUB）；清晰度不因登录提高。",
        "action": "获取微博登录态",
    },
    "yuanbao": {
        "name": "微信视频号",
        "missing": "视频号的无水印能力依赖登录态（hy_user / hy_token）；未配置时通常只能拿到带水印结果或解析失败。",
        "action": "获取视频号登录态",
    },
    "youtube": {
        "name": "YouTube",
        "missing": "YouTube 未登录时常被要求「确认不是机器人」；年龄限制、会员专属等视频必须带登录态。普通视频的清晰度上限由视频本身决定，不因登录提高。",
        "action": "获取 YouTube 登录态",
    },
    "x": {
        "name": "X",
        "missing": "成人 / 敏感内容、受保护推文和多视频推文需要登录态（auth_token + ct0）；清晰度不因登录提高。",
        "action": "获取 X 登录态",
    },
    "tiktok": {
        "name": "TikTok",
        "missing": "TikTok 部分视频受登录 / 地区限制，带登录态更容易解析；清晰度不因登录提高。",
        "action": "获取 TikTok 登录态",
    },
    "pinduoduo": {
        "name": "拼多多",
        "missing": "多多视频需要登录态（PDDAccessToken）才能解析。",
        "action": "获取拼多多登录态",
    },
    "zhihu": {
        "name": "知乎",
        "missing": "知乎配置 Cookie（z_c0 / d_c0）用于通过反爬风控、提高解析成功率；不改变清晰度。",
        "action": "获取知乎登录态",
    },
    "doubao": {
        "name": "豆包",
        "missing": "豆包登录后（sessionid_ss）可直接拿到无水印视频；未配置时降级为带水印预览。",
        "action": "获取豆包登录态",
    },
    "jimeng": {
        "name": "即梦",
        "missing": "即梦配置 Cookie（sessionid）是可选增强凭据，用于部分需要登录的生成结果。",
        "action": "获取即梦登录态",
    },
}

# 解析结果里的平台名 → COOKIE_TIPS 的 key
COOKIE_TIP_PLATFORM = {
    "哔哩哔哩": "bilibili", "B站": "bilibili", "bilibili": "bilibili",
    "抖音": "douyin", "小红书": "xiaohongshu", "快手": "kuaishou", "微博": "weibo",
    "微信视频号": "yuanbao", "视频号": "yuanbao",
    "YouTube": "youtube", "youtube": "youtube",
    "X": "x", "Twitter": "x", "X（Twitter）": "x",
    "TikTok": "tiktok", "tiktok": "tiktok",
    "拼多多": "pinduoduo", "知乎": "zhihu", "豆包": "doubao",
    "即梦": "jimeng", "即梦AI": "jimeng", "即梦 AI": "jimeng",
}


def _cookie_configured(key):
    p = _cookie_platform(key)
    if not p:
        return False
    try:
        rows, _ = _yt_file_rows()
        return bool(_platform_status(p, rows).get("configured"))
    except Exception:
        return False


def _cookie_tip(platform, top_height=0):
    """解析成功后的登录态弱提醒；不需要提醒时返回 None（不打扰已配好登录态的人）。"""
    key = COOKIE_TIP_PLATFORM.get((platform or "").strip())
    if not key:
        return None
    tip = COOKIE_TIPS.get(key)
    if not tip:
        return None
    if _cookie_configured(key):
        # B 站：配了登录态却只拿到 720P 及以下，多半是 Cookie 失效 / 回退了老解析器，才提醒一句
        if key == "bilibili" and 0 < (top_height or 0) <= 720:
            return {"key": key, "name": tip["name"], "text": tip["low"].format(q="%dP" % top_height),
                    "action": tip["action"], "state": "stale"}
        return None
    return {"key": key, "name": tip["name"], "text": tip["missing"], "action": tip["action"], "state": "missing"}


def _save_yt_cookies(plat, entries):
    """把某个海外平台的 Cookie 合并进 cookies.txt（保留其它平台的条目）。"""
    path = _cookie_txt_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    keep_lines = []
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                old = f.read()
            for raw in old.splitlines():
                if raw.startswith("# Netscape HTTP Cookie File") or raw.startswith("# 由清影"):
                    continue
                if not raw.strip():
                    continue
                if raw.startswith("#HttpOnly_"):
                    probe = raw[len("#HttpOnly_"):]
                elif raw.lstrip().startswith("#"):
                    keep_lines.append(raw)
                    continue
                else:
                    probe = raw
                parts = probe.split("\t")
                if len(parts) == 7 and _domain_hit(parts[0], plat["domains"]):
                    continue
                keep_lines.append(raw)
        except OSError:
            pass
    new_rows = {}
    for e in entries:
        doms = [e["domain"]] if e.get("domain") else list(plat["raw_domains"])
        for dom in doms:
            dom = str(dom).strip()
            if not dom:
                continue
            row = {
                "domain": dom, "flag": (e.get("flag") or "TRUE"), "path": (e.get("path") or "/"),
                "secure": (e.get("secure") or "TRUE"), "expiry": str(e.get("expiry") or "2147483647"),
                "name": e["name"], "value": e["value"],
            }
            new_rows[(dom.lower(), e["name"])] = row
    cookie_lines = [
        "\t".join([r["domain"], r["flag"], r["path"], r["secure"], r["expiry"], r["name"], r["value"]])
        for r in new_rows.values()
    ]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(YT_COOKIE_HEADER + "\n".join(cookie_lines + keep_lines) + "\n")
    os.replace(tmp, path)


def _clear_yt_cookies(plat):
    path = _yt_cookies_file()
    if not path:
        return
    kept = []
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            old = f.read()
    except OSError:
        return
    for raw in old.splitlines():
        if raw.startswith("# Netscape HTTP Cookie File") or raw.startswith("# 由清影") or not raw.strip():
            continue
        if raw.startswith("#HttpOnly_"):
            probe = raw[len("#HttpOnly_"):]
        elif raw.lstrip().startswith("#"):
            kept.append(raw)
            continue
        else:
            probe = raw
        parts = probe.split("\t")
        if len(parts) == 7 and _domain_hit(parts[0], plat["domains"]):
            continue
        kept.append(raw)
    remaining = [l for l in kept if not l.lstrip().startswith("#") or l.startswith("#HttpOnly_")]
    if remaining:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(YT_COOKIE_HEADER + "\n".join(kept) + "\n")
    else:
        try:
            os.remove(path)
        except OSError:
            pass


@app.get("/api/cookie/status")
def cookie_status():
    rows, path = _yt_file_rows()
    return jsonify(
        ok=True,
        platforms=[dict(_platform_status(p, rows), domains=list(p["domains"])) for p in COOKIE_PLATFORMS],
        file={"path": os.path.relpath(path, BASE) if path else "", "entries": len(rows)},
    )


@app.post("/api/cookie/save")
def cookie_save():
    body = request.get_json(silent=True) or {}
    p = _cookie_platform((body.get("platform") or "").strip())
    if not p:
        return jsonify(ok=False, error="未知平台"), 400
    entries, _fmt = _parse_cookie_input(body.get("text") or "")
    if not entries:
        return jsonify(ok=False, error="没识别到 Cookie：请粘贴 name=value; name2=value2 这样的整段 Cookie，或扩展导出的 JSON"), 400
    picked, _had_domain, others = _select_platform_entries(entries, p)
    if not picked:
        sample = "、".join(others[:3])
        return jsonify(ok=False, error="这份内容里没有 %s 的 Cookie%s" % (p["name"], ("（只看到 %s 等域名）" % sample) if sample else "")), 400
    if p["kind"] == "vendor":
        header = "; ".join("%s=%s" % (e["name"], e["value"]) for e in picked)
        try:
            _cookie_db_set(p["db"], header)
        except sqlite3.Error as e:
            return jsonify(ok=False, error="写入本机配置失败：%s" % str(e)[:80]), 500
    else:
        try:
            _save_yt_cookies(p, picked)
        except OSError as e:
            return jsonify(ok=False, error="写入 cookies.txt 失败：%s" % str(e)[:80]), 500
    rows, _ = _yt_file_rows()
    st = _platform_status(p, rows)
    msg = "%s 已保存并立即生效（%d 项）" % (p["name"], st["count"])
    if st["warn"]:
        msg += " · " + st["warn"]
    return jsonify(ok=True, platform=st, message=msg)


@app.post("/api/cookie/clear")
def cookie_clear():
    body = request.get_json(silent=True) or {}
    p = _cookie_platform((body.get("platform") or "").strip())
    if not p:
        return jsonify(ok=False, error="未知平台"), 400
    if p["kind"] == "vendor":
        _cookie_db_del(p["db"])
    else:
        _clear_yt_cookies(p)
    rows, _ = _yt_file_rows()
    st = _platform_status(p, rows)
    msg = "%s 已清除" % p["name"]
    if st["configured"]:
        msg = "%s 的面板记录已清除；但 %s 里仍有配置，重启前仍会生效，需要的话去 .env 删掉那一行" % (p["name"], p.get("env", ".env"))
    return jsonify(ok=True, platform=st, message=msg)


@app.post("/api/cookie/clear_all")
def cookie_clear_all():
    """一键清除（v1.16）：独立登录浏览器数据 + 所有平台已保存的 Cookie（面板 DB 与 cookies.txt）。

    逐平台复用 cookie_clear 的清理方式；仍被 .env / 其它文件配置着的平台会在提示里点名。
    """
    _browser_close()
    time.sleep(0.4)  # 等 Edge/Chrome 子进程释放登录浏览器目录里的文件句柄
    profile = _browser_profile_dir()
    removed = False
    try:
        if os.path.isdir(profile):
            shutil.rmtree(profile, ignore_errors=True)
            removed = True
    except OSError:
        pass
    for p in COOKIE_PLATFORMS:
        try:
            if p["kind"] == "vendor":
                _cookie_db_del(p["db"])
            else:
                _clear_yt_cookies(p)
        except Exception:
            pass
    # cookies.txt 里可能混有手动导入的国内平台行（导入时整份合并进来的），一并清成只剩表头
    try:
        yt_path = _yt_cookies_file()
        if yt_path:
            with open(yt_path, "w", encoding="utf-8", newline="\n") as f:
                f.write(YT_COOKIE_HEADER if YT_COOKIE_HEADER.endswith("\n") else YT_COOKIE_HEADER + "\n")
    except OSError:
        pass
    rows, _ = _yt_file_rows()
    plats = [_platform_status(p, rows) for p in COOKIE_PLATFORMS]
    left = [s["name"] for s in plats if s.get("configured")]
    msg = "已一键清除：登录浏览器数据 + %d 个平台的登录态" % len(COOKIE_PLATFORMS)
    if not removed:
        msg = "登录浏览器没有残留数据；已清除 %d 个平台的登录态" % len(COOKIE_PLATFORMS)
    if left:
        msg += "；这些平台仍有 .env 等文件配置在生效：%s" % "、".join(left)
    return jsonify(ok=True, removed=removed, platforms=plats, message=msg)


@app.post("/api/cookie/import")
def cookie_import():
    body = request.get_json(silent=True) or {}
    entries, fmt = _parse_cookie_input(body.get("text") or "")
    if not entries:
        return jsonify(ok=False, error="没识别到 Cookie 内容"), 400
    if fmt == "header" or not any(e.get("domain") for e in entries):
        return jsonify(ok=False, error="这份内容没有域名信息，没法自动分配平台：请按平台卡片粘贴，或导入浏览器扩展导出的 cookies.txt / JSON"), 400
    done = []
    used = set()
    for p in COOKIE_PLATFORMS:
        picked = [e for e in entries if e.get("domain") and _domain_hit(e["domain"], p["domains"])]
        if not picked:
            continue
        if p["kind"] == "vendor":
            header = "; ".join("%s=%s" % (e["name"], e["value"]) for e in picked)
            try:
                _cookie_db_set(p["db"], header)
            except sqlite3.Error as e:
                return jsonify(ok=False, error="写入本机配置失败：%s" % str(e)[:80]), 500
        else:
            try:
                _save_yt_cookies(p, picked)
            except OSError as e:
                return jsonify(ok=False, error="写入 cookies.txt 失败：%s" % str(e)[:80]), 500
        done.append("%s %d 项" % (p["name"], len(picked)))
        used.update(id(e) for e in picked)
    if not done:
        return jsonify(ok=False, error="没有识别到受支持平台的 Cookie（支持：%s）" % "、".join(p["name"] for p in COOKIE_PLATFORMS)), 400
    rows, _ = _yt_file_rows()
    msg = "已导入并立即生效：" + "、".join(done)
    skipped = len(entries) - len(used)
    if skipped > 0:
        msg += "；另有 %d 项不属于这些平台，已忽略" % skipped
    return jsonify(ok=True, platforms=[_platform_status(p, rows) for p in COOKIE_PLATFORMS], message=msg)


@app.post("/api/cookie/from_browser")
def cookie_from_browser():
    """浏览器扩展（清影 Cookie 助手）把当前浏览器里已登录平台的 Cookie 发过来。

    请求：{cookies: [{name, value, domain, path, secure, expirationDate}, ...]}
    逻辑与内置登录浏览器一致：按平台域名过滤 → 校验登录字段 → 只保存已登录的平台，
    未登录/缺字段的平台跳过（不覆盖面板里已有的配置）。
    """
    body = request.get_json(silent=True) or {}
    raw = body.get("cookies")
    if not isinstance(raw, list) or not raw:
        return jsonify(ok=False, error="没有收到 Cookie 数据"), 400
    entries = _cdp_entries(raw)
    if not entries:
        return jsonify(ok=False, error="Cookie 数据里没有可用的字段"), 400
    results = []
    saved = []
    for p in COOKIE_PLATFORMS:
        picked, _had, _others = _select_platform_entries(entries, p)
        if not picked:
            continue
        names = {e["name"] for e in picked}
        fields = _login_fields(p)
        if fields and not any(f in names for f in fields):
            results.append({"key": p["key"], "name": p["name"], "saved": False,
                            "reason": "未登录或缺少登录字段", "count": len(picked)})
            continue
        try:
            _save_platform_entries(p, picked)
        except (sqlite3.Error, OSError) as e:
            results.append({"key": p["key"], "name": p["name"], "saved": False,
                            "reason": "保存失败：%s" % str(e)[:60], "count": len(picked)})
            continue
        rows, _ = _yt_file_rows()
        st = _platform_status(p, rows)
        saved.append(p["name"])
        results.append({"key": p["key"], "name": p["name"], "saved": True,
                        "count": st["count"], "warn": st.get("warn") or ""})
    rows, _ = _yt_file_rows()
    if not saved:
        return jsonify(ok=True, saved=saved, results=results,
                       platforms=[_platform_status(p, rows) for p in COOKIE_PLATFORMS],
                       message="没有检测到已登录的受支持平台：请先在当前浏览器登录对应网站，再点一次")
    msg = "已从当前浏览器读取并保存：" + "、".join(saved)
    return jsonify(ok=True, saved=saved, results=results,
                   platforms=[_platform_status(p, rows) for p in COOKIE_PLATFORMS], message=msg)


# ---------- 内置登录浏览器（Cookie 获取器，v1.8） ----------
# 用本机已装的 Edge / Chrome 起一个「独立用户目录」的浏览器窗口，只给清影登录用：
# - 不读你日常浏览器的 Cookie（Chrome 127+ 的 app-bound 加密不可靠），也不碰日常登录态；
# - 用户在弹出的窗口里正常登录平台，清影通过 Chromium DevTools Protocol 的
#   Storage.getCookies 读取这个窗口里的 Cookie，按平台域名过滤、校验登录字段后
#   写到和面板一样的位置（vendor → SQLite；yt → cookies.txt），读完自动关闭窗口。
# - 需要 websocket-client（纯 Python，已加入 requirements.txt）。

BROWSER_SESSION = {"proc": None, "port": 0, "platform": "", "started": 0.0}
BROWSER_LOCK = threading.Lock()


def _find_browser_exe():
    cands = []
    if os.name == "nt":
        for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            root = os.environ.get(env_key) or ""
            if root:
                cands.append(os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"))
                cands.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
    elif sys.platform == "darwin":
        cands += [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ]
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                cands.append(found)
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ""


def _browser_profile_dir():
    return os.path.join(CACHE_DIR, "login-browser")


def _browser_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _browser_alive():
    p = BROWSER_SESSION.get("proc")
    return p is not None and p.poll() is None


def _browser_close_locked():
    p = BROWSER_SESSION.get("proc")
    if p is not None and p.poll() is None:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=10)
            else:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except Exception:
                    p.kill()
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    BROWSER_SESSION.update(proc=None, port=0, platform="", started=0.0)


def _browser_close():
    with BROWSER_LOCK:
        _browser_close_locked()


atexit.register(_browser_close)


def _browser_launch(platform_key):
    """启动（或复用）独立的登录浏览器窗口；返回 (ok, info_or_error)。"""
    exe = _find_browser_exe()
    if not exe:
        return False, "没找到 Edge / Chrome：请先安装其中一个，或用卡片上的「设置」手工粘贴 Cookie"
    p = _cookie_platform(platform_key)
    url = COOKIE_LOGIN_URLS.get(platform_key) or ("https://" + p["domains"][0])
    with BROWSER_LOCK:
        if _browser_alive():
            if BROWSER_SESSION.get("platform") == platform_key:
                return True, {"port": BROWSER_SESSION["port"], "reused": True}
            _browser_close_locked()
        port = _browser_free_port()
        profile = _browser_profile_dir()
        os.makedirs(profile, exist_ok=True)
        args = [
            exe,
            "--user-data-dir=" + profile,
            "--remote-debugging-port=%d" % port,
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-features=msEdgeFirstRunExperience,msEdgeOnRampFRE",
            "--window-size=1180,860",
            "--new-window",
            url,
        ]
        try:
            proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            return False, "启动浏览器失败：%s" % str(e)[:100]
        BROWSER_SESSION.update(proc=proc, port=port, platform=platform_key, started=time.time())
    deadline = time.time() + 25
    while time.time() < deadline:
        if proc.poll() is not None:
            with BROWSER_LOCK:
                BROWSER_SESSION.update(proc=None, port=0, platform="", started=0.0)
            return False, "登录浏览器启动后立刻退出了（可能被安全软件拦截，或浏览器被策略禁用）"
        try:
            r = requests.get("http://127.0.0.1:%d/json/version" % port, timeout=1.5)
            if r.status_code == 200 and r.json().get("webSocketDebuggerUrl"):
                return True, {"port": port, "reused": False}
        except Exception:
            pass
        time.sleep(0.4)
    _browser_close()
    return False, "登录浏览器没有就绪（等待 DevTools 超时），请重试"


def _cdp_call(ws_url, method, params=None, timeout=12):
    import websocket  # websocket-client
    ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            raw = ws.recv()
            if not raw:
                break
            msg = json.loads(raw)
            if msg.get("id") == 1:
                if "error" in msg:
                    err = msg["error"]
                    raise RuntimeError(err.get("message") if isinstance(err, dict) else str(err))
                return msg.get("result") or {}
        raise TimeoutError("DevTools 没有响应")
    finally:
        try:
            ws.close()
        except Exception:
            pass


def _cdp_get_cookies(port):
    info = requests.get("http://127.0.0.1:%d/json/version" % port, timeout=3).json()
    try:
        res = _cdp_call(info["webSocketDebuggerUrl"], "Storage.getCookies")
        return res.get("cookies") or []
    except Exception:
        # 少数 Chromium 版本只在页面 target 上开放 Network.getAllCookies
        pages = requests.get("http://127.0.0.1:%d/json/list" % port, timeout=3).json()
        page = next((t for t in pages if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
        if not page:
            raise
        res = _cdp_call(page["webSocketDebuggerUrl"], "Network.getAllCookies")
        return res.get("cookies") or []


def _cdp_entries(cookies):
    entries = []
    for c in cookies or []:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        try:
            exp = float(c.get("expires") or c.get("expirationDate") or 0)
        except (TypeError, ValueError):
            exp = 0
        entries.append({
            "name": name,
            "value": str(c.get("value") or ""),
            "domain": str(c.get("domain") or ""),
            "path": str(c.get("path") or "/") or "/",
            "secure": "TRUE" if c.get("secure") else "FALSE",
            "expiry": str(int(exp) if exp > 0 else 2147483647),
            "flag": "TRUE" if str(c.get("domain") or "").startswith(".") else "FALSE",
        })
    return entries


def _login_fields(p):
    f = COOKIE_FETCH_FIELDS.get(p["key"])
    if f:
        return tuple(f)
    return tuple(p.get("required", ())) + tuple(p.get("expect", ()))


def _entries_header(entries):
    pairs = {}
    for e in entries:
        pairs[e["name"]] = e["value"]
    return "; ".join("%s=%s" % (k, v) for k, v in pairs.items())


def _save_platform_entries(p, entries):
    if p["kind"] == "vendor":
        _cookie_db_set(p["db"], _entries_header(entries))
    else:
        _save_yt_cookies(p, entries)


@app.post("/api/cookie/browser/open")
def cookie_browser_open():
    body = request.get_json(silent=True) or {}
    p = _cookie_platform((body.get("platform") or "").strip())
    if not p:
        return jsonify(ok=False, error="未知平台"), 400
    ok, info = _browser_launch(p["key"])
    if not ok:
        return jsonify(ok=False, error=info), 500
    return jsonify(
        ok=True, platform=p["key"], name=p["name"], reused=bool(info.get("reused")),
        url=COOKIE_LOGIN_URLS.get(p["key"], ""), browser=os.path.basename(_find_browser_exe()),
    )


@app.get("/api/cookie/browser/status")
def cookie_browser_status():
    running = _browser_alive()
    return jsonify(ok=True, running=running, platform=(BROWSER_SESSION.get("platform") or "") if running else "")


@app.post("/api/cookie/browser/fetch")
def cookie_browser_fetch():
    body = request.get_json(silent=True) or {}
    p = _cookie_platform((body.get("platform") or "").strip())
    if not p:
        return jsonify(ok=False, error="未知平台"), 400
    if not _browser_alive():
        return jsonify(ok=False, error="登录窗口已经关闭：请重新点「登录获取」打开窗口并完成登录"), 400
    if BROWSER_SESSION.get("platform") != p["key"]:
        return jsonify(ok=False, error="当前登录窗口是给别的平台用的：请先关闭它，再为「%s」重新打开" % p["name"]), 400
    try:
        raw = _cdp_get_cookies(BROWSER_SESSION["port"])
    except Exception as e:
        return jsonify(ok=False, error="读取登录窗口的 Cookie 失败：%s" % str(e)[:100]), 500
    picked, _had, _others = _select_platform_entries(_cdp_entries(raw), p)
    if not picked:
        return jsonify(ok=False, error="还没检测到 %s 的 Cookie：请在弹出的窗口里打开该网站并完成登录，再点一次「读取并保存」" % p["name"]), 400
    names = {e["name"] for e in picked}
    fields = _login_fields(p)
    if fields and not any(f in names for f in fields):
        return jsonify(ok=False, error="还没检测到登录成功的字段（%s）：请确认已在窗口里登录 %s，再点一次「读取并保存」" % (" / ".join(fields[:4]), p["name"])), 400
    try:
        _save_platform_entries(p, picked)
    except (sqlite3.Error, OSError) as e:
        return jsonify(ok=False, error="保存失败：%s" % str(e)[:80]), 500
    _browser_close()
    rows, _ = _yt_file_rows()
    st = _platform_status(p, rows)
    msg = "已从登录窗口读取并保存 %s 的 Cookie（%d 项），登录窗口已自动关闭" % (p["name"], st["count"])
    if st["warn"]:
        msg += " · " + st["warn"]
    return jsonify(ok=True, platform=st, message=msg)


@app.post("/api/cookie/browser/close")
def cookie_browser_close():
    _browser_close()
    return jsonify(ok=True)


@app.post("/api/cookie/browser/reset")
def cookie_browser_reset():
    _browser_close()
    time.sleep(0.4)  # 等 Edge/Chrome 子进程释放用户目录里的文件句柄
    profile = _browser_profile_dir()
    removed = False
    try:
        if os.path.isdir(profile):
            shutil.rmtree(profile, ignore_errors=True)
            removed = True
    except OSError:
        pass
    return jsonify(ok=True, removed=removed, message="登录浏览器数据已清除" if removed else "登录浏览器没有残留数据")


# ---------- 浏览器扩展（清影 Cookie 助手）管理（v1.9）----------
# 为什么不做「静默安装」：Chrome 137+ 已移除 --load-extension，Windows 上也不允许用本地
# CRX 做外部安装（见 Chrome 官方「使用其他安装方法」），任何外部程序都没法在不碰用户浏览器
# 配置的前提下把扩展塞进日常浏览器；直接改用户配置目录又有弄坏登录态/被浏览器回滚的风险。
# 所以这里做「问询式安装」：清影只负责准备条件 + 自动检测，最后一步由用户在浏览器里亲自确认。
#   · 安装：把 extension 目录路径放进剪贴板 → 打开 edge://extensions / chrome://extensions
#           → 用户在扩展页打开「开发人员模式」→「加载解压缩的扩展」→ 粘贴路径选中目录；
#   · 卸载：打开扩展详情页（edge://extensions/?id=<id>）→ 用户点「删除 / 移除」；
#   · 检测：manifest.json 里写了公钥（key），加载目录和装 CRX 的扩展 ID 一致，读每个浏览器
#           配置目录的 Secure Preferences（extensions.settings.<id>）就能知道装没装、启没启用。
# 扩展 ID = 公钥 SHA-256 前 16 字节按 a-p 映射（与 webstore 规则一致），改私钥会变。
EXT_ID = "hfafbgpmiekmcbiedfneedlmlfhnofep"
EXT_NAME = "清影 Cookie 助手"

BROWSERS = (
    {
        "key": "edge", "name": "Microsoft Edge", "scheme": "edge",
        "win_vendor": "Microsoft\\Edge", "exe": "msedge.exe", "mac_app": "Microsoft Edge", "mac_data": "Microsoft Edge",
    },
    {
        "key": "chrome", "name": "Google Chrome", "scheme": "chrome",
        "win_vendor": "Google\\Chrome", "exe": "chrome.exe", "mac_app": "Google Chrome", "mac_data": "Google/Chrome",
    },
)


def _browser_meta(key):
    for b in BROWSERS:
        if b["key"] == key:
            return b
    return None


def _ext_dir():
    d = os.path.join(BASE, "extension")
    return d if os.path.isfile(os.path.join(d, "manifest.json")) else ""


def _ext_manifest():
    d = _ext_dir()
    if not d:
        return {}
    try:
        with open(os.path.join(d, "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {}


def _ext_browser_exe(b):
    cands = []
    if os.name == "nt":
        for env_key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            root = os.environ.get(env_key) or ""
            if root:
                cands.append(os.path.join(root, b["win_vendor"], "Application", b["exe"]))
    elif sys.platform == "darwin":
        cands.append("/Applications/%s.app/Contents/MacOS/%s" % (b["mac_app"], b["mac_app"]))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return ""


def _ext_user_data(b):
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or ""
        if not root:
            return ""
        d = os.path.join(root, b["win_vendor"], "User Data")
        return d if os.path.isdir(d) else ""
    if sys.platform == "darwin":
        # macOS 上 Chrome 的用户数据在 Google/Chrome（不是 app 名 "Google Chrome"），Edge 则是 Microsoft Edge
        d = os.path.expanduser("~/Library/Application Support/" + (b.get("mac_data") or b["mac_app"]))
        return d if os.path.isdir(d) else ""
    return ""


def _ext_profile_name(pdir, dirname):
    if dirname == "Default":
        return "默认配置"
    try:
        with open(os.path.join(pdir, "Preferences"), encoding="utf-8", errors="ignore") as f:
            data = json.load(f)
        nm = ((data.get("profile") or {}).get("name") or "").strip()
        if nm:
            return str(nm)[:40]
    except (OSError, ValueError, AttributeError):
        pass
    if dirname.startswith("Profile "):
        return "用户 " + dirname.split(" ", 1)[1]
    return dirname


def _ext_profile_state(pdir):
    """返回 (已安装且启用, 状态说明)。以浏览器 Preferences 里的真实记录为准（v1.24）：
    - settings 里没有这个扩展 id → 视为没装（哪怕 Extensions/<id> 旧目录还在，那是卸载/禁用后的残留）；
    - state == 0 或 disable_reasons 非空 → 已装但被停用（常见于更新后「加载解压缩的扩展」失效 / 路径变了）；
    - location == 4（加载解压缩的扩展）或 settings 里给了 path → 检查目录还在不在，目录没了就是「已掉」。"""
    for fn in ("Secure Preferences", "Preferences"):
        fp = os.path.join(pdir, fn)
        if not os.path.isfile(fp):
            continue
        try:
            with open(fp, encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            continue
        if EXT_ID not in txt:
            continue
        try:
            data = json.loads(txt)
        except ValueError:
            continue
        st = ((data.get("extensions") or {}).get("settings") or {}).get(EXT_ID)
        if not isinstance(st, dict):
            return False, "missing"
        if st.get("state") == 0 or st.get("disable_reasons"):
            return False, "disabled"
        p = st.get("path") or ""
        if p:
            cand = p if os.path.isabs(p) else os.path.join(pdir, "Extensions", p)
            if not os.path.exists(cand):
                return False, "path_missing"
        elif st.get("location") == 4:
            # 解压加载但没记录路径：无法确认文件还在，按不可用处理
            return False, "path_missing"
        return True, "enabled"
    return False, "missing"


def _ext_status():
    m = _ext_manifest()
    browsers = []
    for b in BROWSERS:
        exe = _ext_browser_exe(b)
        ud = _ext_user_data(b)
        if not exe and not ud:
            continue
        installed_profiles = []
        total = 0
        cant_read = False
        if ud:
            try:
                names = sorted(os.listdir(ud))
            except PermissionError:
                # macOS TCC：没给「完全磁盘访问权限」时列不了 ~/Library/Application Support/Google/Chrome
                names = []
                cant_read = True
            except OSError:
                names = []
            for n in names:
                pdir = os.path.join(ud, n)
                if not os.path.isfile(os.path.join(pdir, "Preferences")):
                    continue
                total += 1
                inst, st_note = _ext_profile_state(pdir)
                if inst:
                    installed_profiles.append({"dir": n, "name": _ext_profile_name(pdir, n), "enabled": True})
                else:
                    # 记录一下「旧残留」：prefs 里还有它但状态不可用（disabled / path_missing）时不显示已安装
                    pass
        browsers.append({
            "key": b["key"], "name": b["name"], "exe": exe, "available": bool(exe),
            "installed": bool(installed_profiles), "count": len(installed_profiles),
            "profile_count": total, "profiles": installed_profiles,
            "cant_read": cant_read,
        })
    return {
        "ok": True,
        "name": str(m.get("name") or EXT_NAME),
        "id": EXT_ID,
        "version": str(m.get("version") or ""),
        "path": _ext_dir(),
        "exists": bool(_ext_dir()),
        "installed": any(b["installed"] for b in browsers),
        "browsers": browsers,
    }


_WIN32_API = None


def _win32_api():
    """惰性声明 user32 / kernel32 的原型（不设 argtypes 时 64 位句柄会被截断成 32 位）。"""
    global _WIN32_API
    if _WIN32_API is not None:
        return _WIN32_API
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    u32.IsWindowVisible.argtypes = [wintypes.HWND]
    u32.IsWindowVisible.restype = wintypes.BOOL
    u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.SetForegroundWindow.argtypes = [wintypes.HWND]
    u32.SetForegroundWindow.restype = wintypes.BOOL
    u32.BringWindowToTop.argtypes = [wintypes.HWND]
    u32.BringWindowToTop.restype = wintypes.BOOL
    u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u32.ShowWindow.restype = wintypes.BOOL
    u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    u32.AttachThreadInput.restype = wintypes.BOOL
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    u32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p]
    k32.GetCurrentThreadId.restype = wintypes.DWORD
    _WIN32_API = {"u32": u32, "k32": k32, "wintypes": wintypes}
    return _WIN32_API


def _win_browser_windows():
    """当前可见、有标题的浏览器顶层窗口句柄集合（Edge / Chrome 的窗口类都是 Chrome_WidgetWin_1）。"""
    res = set()
    try:
        import ctypes
        api = _win32_api()
        u32 = api["u32"]
        from ctypes import wintypes
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, _):
            try:
                if u32.IsWindowVisible(h):
                    cls = ctypes.create_unicode_buffer(128)
                    u32.GetClassNameW(h, cls, 128)
                    if cls.value == "Chrome_WidgetWin_1":
                        title = ctypes.create_unicode_buffer(256)
                        u32.GetWindowTextW(h, title, 256)
                        if title.value:
                            res.add(int(h))
            except Exception:
                pass
            return True

        u32.EnumWindows(proc(cb), 0)
    except Exception:
        pass
    return res


def _win_to_foreground(hwnd):
    """确认 hwnd 是前台窗口；不是就试着拉一次，再复核。返回最终是否前台。"""
    try:
        api = _win32_api()
        u32, k32 = api["u32"], api["k32"]
        if int(u32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        cur = k32.GetCurrentThreadId()
        tgt = u32.GetWindowThreadProcessId(hwnd, None)
        u32.AttachThreadInput(cur, tgt, True)
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
        u32.BringWindowToTop(hwnd)
        u32.AttachThreadInput(cur, tgt, False)
        time.sleep(0.3)
        return int(u32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def _win_key(vk):
    u32 = _win32_api()["u32"]
    u32.keybd_event(vk, 0, 0, None)
    time.sleep(0.02)
    u32.keybd_event(vk, 0, 2, None)
    time.sleep(0.02)


def _win_type_ascii(text):
    u32 = _win32_api()["u32"]
    for ch in text:
        code = ord(ch)
        if code > 127:
            continue
        u32.keybd_event(0, code, 4, None)  # KEYEVENTF_UNICODE
        time.sleep(0.012)
        u32.keybd_event(0, code, 6, None)  # KEYEVENTF_UNICODE | KEYEVENTF_KEYUP
        time.sleep(0.012)


def _ext_open_url(exe, url):
    """启动浏览器并让它打开内部页面（edge://extensions/ 之类）。

    实测 Edge 159：已有实例在跑时，命令行里的 edge:// 地址会被丢掉，只弹一个「新建标签页」
    （用户反馈的截图就是这样）。所以 Windows 上改为：启动浏览器的空白新窗口 → 确认新窗口
    在前台 → 模拟 Ctrl+L、输入地址、回车。任何一步对不上（没等到新窗口 / 没到前台）就放弃
    按键并返回失败，绝不往别的窗口里盲打；失败时前端会提示用户手动在地址栏打开。
    """
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW，不闪黑窗
    try:
        if sys.platform == "darwin":
            # macOS：Chrome / Edge 会忽略命令行里的 chrome://、edge:// 地址（实测 2026-12-29：执行完 active tab 不是扩展页），
            # 用 AppleScript 在现有窗口新建一个标签并激活；失败再退回 open -a（至少把浏览器带到前台）。
            m = re.search(r"/([^/]+)\.app/", exe or "")
            app = m.group(1) if m else ("Microsoft Edge" if "edge" in (exe or "").lower() else "Google Chrome")
            u_esc = url.replace("\\", "\\\\").replace('"', '\\"')
            scr = (
                'tell application "%s"\n'
                '  if (count of windows) = 0 then make new window\n'
                '  set w to window 1\n'
                '  set t to make new tab at end of tabs of w with properties {URL:"%s"}\n'
                '  set active tab index of w to (count of tabs of w)\n'
                '  activate\n'
                'end tell' % (app, u_esc)
            )
            try:
                r = subprocess.run(["/usr/bin/osascript", "-e", scr], capture_output=True, text=True, timeout=20)
                if r.returncode == 0:
                    return True, ""
            except Exception:
                pass
            subprocess.Popen(["/usr/bin/open", "-a", app, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        if os.name != "nt":
            subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, ""
        before = _win_browser_windows()
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        hwnd = 0
        t0 = time.time()
        while time.time() - t0 < 8.0:
            time.sleep(0.12)
            fresh = [h for h in _win_browser_windows() if h not in before]
            if fresh:
                hwnd = fresh[0]
                break
        if not hwnd:
            return False, "浏览器起来了，但没等到新窗口，请手动在地址栏打开 " + url
        time.sleep(0.55)  # 等新窗口把地址栏渲染出来
        if not _win_to_foreground(hwnd):
            return False, "浏览器窗口没有到前台，已放弃自动输入，请手动在地址栏打开 " + url
        u32 = _win32_api()["u32"]
        u32.keybd_event(0x11, 0, 0, None)  # Ctrl
        time.sleep(0.02)
        _win_key(0x4C)                     # L
        u32.keybd_event(0x11, 0, 2, None)
        time.sleep(0.32)
        _win_type_ascii(url)
        time.sleep(0.32)
        _win_key(0x0D)                     # Enter
        return True, ""
    except OSError as e:
        return False, "打开浏览器失败：%s" % str(e)[:100]
    except Exception as e:
        return False, "打开浏览器失败：%s" % str(e)[:100]


def _set_clipboard_text(text):
    """把文本写进系统剪贴板（问询式安装向导：在「加载解压缩的扩展」选目录时直接粘贴路径）。
    Windows 走 ctypes，macOS 走 pbcopy，Linux 尝试 wl-copy / xclip。"""
    if sys.platform == "darwin":
        try:
            r = subprocess.run(["/usr/bin/pbcopy"], input=(text or "").encode("utf-8"), timeout=3)
            return r.returncode == 0
        except Exception:
            return False
    if os.name != "nt":
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            try:
                r = subprocess.run(cmd, input=(text or "").encode("utf-8"), timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if r.returncode == 0:
                    return True
            except Exception:
                continue
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.EmptyClipboard.restype = wintypes.BOOL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL
        kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
        kernel32.GlobalFree.restype = ctypes.c_void_p
        user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        user32.SetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.restype = wintypes.BOOL
        opened = False
        for _ in range(6):
            if user32.OpenClipboard(None):
                opened = True
                break
            time.sleep(0.06)
        if not opened:
            return False
        try:
            user32.EmptyClipboard()
            data = ctypes.create_unicode_buffer(text)
            size = ctypes.sizeof(data)
            h = kernel32.GlobalAlloc(0x0042, size)  # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not h:
                return False
            ptr = kernel32.GlobalLock(h)
            if not ptr:
                kernel32.GlobalFree(h)
                return False
            ctypes.memmove(ptr, data, size)
            kernel32.GlobalUnlock(h)
            if not user32.SetClipboardData(13, h):  # CF_UNICODETEXT
                kernel32.GlobalFree(h)
                return False
            return True
        finally:
            user32.CloseClipboard()
    except Exception:
        return False


@app.get("/api/extension/status")
def extension_status():
    return jsonify(_ext_status())


def _ext_stable_dir():
    r"""扩展的固定安装目录（不随清影更新 / 换解压目录变化）：%LOCALAPPDATA%\QYingLocal\extension 等。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "QYingLocal", "extension")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/QYingLocal/extension")
    return os.path.expanduser("~/.local/share/QYingLocal/extension")


def _ext_sync_stable():
    """把程序自带的 extension/ 同步到固定目录；扩展从固定目录加载后，清影怎么更新都不会「掉」。
    返回 (稳定目录, 这次是否有文件变化)。"""
    src = _ext_dir()
    if not src:
        return "", False
    dst = _ext_stable_dir()
    try:
        os.makedirs(dst, exist_ok=True)
    except OSError:
        return "", False
    changed = False
    for dp, dns, fns in os.walk(src):
        dns[:] = [x for x in dns if x != "__pycache__"]
        rel = os.path.relpath(dp, src)
        td = dst if rel == "." else os.path.join(dst, rel)
        try:
            os.makedirs(td, exist_ok=True)
        except OSError:
            continue
        for fn in fns:
            s = os.path.join(dp, fn)
            t = os.path.join(td, fn)
            try:
                same = False
                if os.path.isfile(t) and os.path.getsize(t) == os.path.getsize(s):
                    with open(s, "rb") as f1, open(t, "rb") as f2:
                        same = f1.read() == f2.read()
                if not same:
                    shutil.copyfile(s, t)
                    changed = True
            except OSError:
                pass
    return dst, changed


@app.post("/api/extension/sync")
def extension_sync():
    """把自带扩展同步到固定目录（更新后调用；返回目录与是否有变化）。"""
    d, changed = _ext_sync_stable()
    if not d:
        return jsonify(ok=False, error="没找到扩展目录"), 404
    return jsonify(ok=True, path=d, changed=changed)


@app.post("/api/settings/pick_dir")
def settings_pick_dir():
    """弹出系统原生「选择文件夹」对话框并保存为下载目录（Win: WinForms FolderBrowserDialog；mac: osascript choose folder）。"""
    cur = _dl_dir()
    try:
        if os.name == "nt":
            ps = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8;"
                  "Add-Type -AssemblyName System.Windows.Forms;"
                  "$f = New-Object System.Windows.Forms.Form; $f.TopMost = $true; $f.StartPosition = 'CenterScreen';"
                  "$f.ShowInTaskbar = $false; $f.WindowState = 'Minimized'; $f.Show(); $f.Activate();"
                  "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
                  "$d.Description = '选择清影的下载文件夹'; $d.ShowNewFolderButton = $true;"
                  "if ($env:QY_PICK_CUR -and (Test-Path -LiteralPath $env:QY_PICK_CUR)) { $d.SelectedPath = $env:QY_PICK_CUR };"
                  "if ($d.ShowDialog($f) -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::Out.Write($d.SelectedPath) };"
                  "$f.Close()")
            env = dict(os.environ)
            env["QY_PICK_CUR"] = cur or ""
            r = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", ps],
                               capture_output=True, timeout=240, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            raw = r.stdout or b""
            try:
                path = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                path = raw.decode("mbcs", "ignore").strip()
            if not path:
                return jsonify(ok=False, error="已取消")
        elif sys.platform == "darwin":
            scr = 'POSIX path of (choose folder with prompt "选择清影的下载文件夹" default location POSIX file "%s")' % cur.replace('"', '\\"')
            r = subprocess.run(["osascript", "-e", scr], capture_output=True, timeout=240)
            if r.returncode != 0:
                return jsonify(ok=False, error="已取消")
            path = (r.stdout or b"").decode("utf-8", "ignore").strip().rstrip("/")
        else:
            return jsonify(ok=False, error="当前系统不支持弹出文件夹选择框"), 400
    except Exception as e:
        return jsonify(ok=False, error="弹出选择框失败：%s" % str(e)[:60]), 500
    if not path or not os.path.isdir(path):
        return jsonify(ok=False, error="选择的目录不存在")
    s = _read_settings()
    s["download_dir"] = path
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False)
    except OSError:
        return jsonify(ok=False, error="保存设置失败"), 500
    return jsonify(ok=True, download_dir=_dl_dir(), default_download_dir=_default_dl_dir())


@app.post("/api/extension/install")
def extension_install():
    """问询式安装：复制扩展目录路径到剪贴板 + 打开浏览器扩展管理页；
    真正点「加载解压缩的扩展」由用户亲自确认（浏览器不允许外部静默安装）。"""
    body = request.get_json(silent=True) or {}
    b = _browser_meta(str(body.get("browser") or ""))
    if not b:
        return jsonify(ok=False, error="浏览器参数不对（只支持 Edge / Chrome）"), 400
    d = _ext_dir()
    if not d:
        return jsonify(ok=False, error="没找到扩展目录（extension/manifest.json）"), 404
    # v1.25：先把扩展同步到固定安装目录（不随清影更新/换目录变化），再引导用户加载这个固定目录
    stable, _chg = _ext_sync_stable()
    if stable:
        d = stable
    exe = _ext_browser_exe(b)
    if not exe:
        return jsonify(ok=False, error="这台电脑上没有检测到 %s，请先安装它" % b["name"]), 400
    url = b["scheme"] + "://extensions/"
    copied = _set_clipboard_text(d)
    ok_open, msg = _ext_open_url(exe, url)
    if not ok_open:
        return jsonify(ok=False, error=msg, copied=copied, path=d), 500
    return jsonify(ok=True, browser=b["key"], name=b["name"], url=url, path=d, copied=copied)


@app.post("/api/extension/uninstall")
def extension_uninstall():
    """问询式卸载：打开该浏览器的扩展详情页，由用户点「删除 / 移除」，清影只负责检测结果。"""
    body = request.get_json(silent=True) or {}
    b = _browser_meta(str(body.get("browser") or ""))
    if not b:
        return jsonify(ok=False, error="浏览器参数不对（只支持 Edge / Chrome）"), 400
    exe = _ext_browser_exe(b)
    if not exe:
        return jsonify(ok=False, error="这台电脑上没有检测到 %s" % b["name"]), 400
    url = b["scheme"] + "://extensions/?id=" + EXT_ID
    ok_open, msg = _ext_open_url(exe, url)
    if not ok_open:
        return jsonify(ok=False, error=msg), 500
    return jsonify(ok=True, browser=b["key"], name=b["name"], url=url)


@app.post("/api/extension/reveal")
def extension_reveal():
    d = _ext_dir()
    if not d:
        return jsonify(ok=False, error="没找到扩展目录（extension/manifest.json）"), 404
    try:
        if os.name == "nt":
            subprocess.Popen('explorer /select,"%s"' % d)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", d])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(d)])
    except OSError as e:
        return jsonify(ok=False, error="打开文件夹失败：%s" % str(e)[:100]), 500
    return jsonify(ok=True, path=d)


def _ver_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:3]) or (0,)


GITHUB_API_VERSION_URL = "https://api.github.com/repos/RintoTan/QYing-Local/contents/version.json"
# v1.27.1：备用更新源（Gitee 镜像仓库，与 GitHub 同一份 version.json）；GitHub 不通时自动切换
MIRROR_VERSION_URLS = ("https://gitee.com/rinto-tan/qying-local/raw/main/version.json",)
GITEE_API_VERSION_URL = "https://gitee.com/api/v5/repos/rinto-tan/qying-local/contents/version.json?ref=main"
MIRROR_ASSET_HOSTS = ("gitee.com", "gitee.io")


def _get_json_quiet(u, headers=None, timeout=6):
    """GET 一个 JSON；失败返回 (None, 简短原因)。"""
    try:
        r = requests.get(u, timeout=timeout, headers=headers or {})
        if r.status_code != 200:
            return None, "HTTP %s" % r.status_code
        return r.json(), None
    except ValueError:
        return None, "不是合法 JSON"
    except Exception as e:
        return None, str(e)[:80]


def _update_fetch(url, cur):
    """更新清单双源：自定义源只用它；本仓库默认源先 raw，若拿到的版本不比当前新就再查 GitHub API（raw 有 CDN 缓存，
    API 不经过 raw CDN），两者取版本更高的。彻底避开「raw 缓存旧 version.json → 显示已是最新」的问题。"""
    m1, e1 = _get_json_quiet(url, {"Cache-Control": "no-cache"})
    best = m1
    if "RintoTan/QYing-Local" in (url or ""):
        v1 = str((m1 or {}).get("version") or "").strip()
        if (not m1) or _ver_tuple(v1) <= _ver_tuple(cur):
            m2, e2 = _get_json_quiet(GITHUB_API_VERSION_URL,
                                     {"Accept": "application/vnd.github.raw", "User-Agent": "QYingLocal",
                                      "Cache-Control": "no-cache"})
            if m2 and (not best or _ver_tuple(str(m2.get("version") or "")) > _ver_tuple(str((best or {}).get("version") or ""))):
                best = m2
    # v1.27.1：GitHub（raw / API）都拿不到或版本不比当前新时，自动切 Gitee 镜像再试一次
    vbest = _ver_tuple(str((best or {}).get("version") or "")) if best else (0,)
    if (not best) or vbest <= _ver_tuple(cur):
        for mu in MIRROR_VERSION_URLS:
            mm, me = _get_json_quiet(mu, {"Cache-Control": "no-cache", "User-Agent": "QYingLocal"})
            if (not mm) or not (isinstance(mm, dict) and (mm.get("url_gitee") or (mm.get("zip") or {}).get("url_gitee"))):
                # raw 还没刷新鲜（CDN 缓存）：Gitee API contents 不走 raw 缓存，拿最新的一份
                # Gitee raw 有 CDN 缓存时，再走 Gitee API（contents 接口不走 raw 缓存）
                try:
                    r = requests.get(GITEE_API_VERSION_URL, timeout=6, headers={"User-Agent": "QYingLocal", "Cache-Control": "no-cache"})
                    if r.status_code == 200:
                        import base64 as _b64
                        c = (r.json() or {}).get("content") or ""
                        mm = json.loads(_b64.b64decode(c).decode("utf-8"))
                except Exception:
                    mm = None
            if mm:
                vm = _ver_tuple(str(mm.get("version") or ""))
                fresher = vm > vbest
                richer = (vm == vbest) and bool(mm.get("url_gitee")) and not (best or {}).get("url_gitee")
                if fresher or richer:
                    best, e1 = mm, None
                    vbest = vm
    if not best:
        return None, (e1 or "未知错误")
    return best, None


@app.get("/api/update/check")
def update_check():
    cur = VERSION
    url = os.environ.get("QINGYING_UPDATE_URL") or _env_value("QINGYING_UPDATE_URL") or DEFAULT_UPDATE_URL
    if not url:
        return jsonify(ok=True, configured=False, current=cur, latest=cur, has_update=False)
    # v1.22：先读 version.json；如果 raw 的 CDN 缓存给的是旧版本（<= 当前），再问 GitHub API（不走 raw 缓存），取更高的那份
    m, uerr = _update_fetch(url, cur)
    if m is None:
        msg = str(uerr or "")
        if msg.startswith("HTTP "):
            return jsonify(ok=False, configured=True, current=cur,
                           error="更新源返回 %s（仓库里可能还没有 version.json）" % msg)
        return jsonify(ok=False, configured=True, current=cur, error="连不上更新源：%s" % msg[:80])
    latest = str(m.get("version") or "").strip()
    if not latest:
        return jsonify(ok=False, configured=True, current=cur, error="更新源内容格式不对（需要 {\"version\":\"1.9\"}）")
    has_update = _ver_tuple(latest) > _ver_tuple(cur)
    # v1.18：增量补丁信息（只有「来源版本一致 + 免安装包 + 运行时标记一致」才放行）
    # v1.21：优先从多基线 patches[] 里挑「from == 当前版本」那份；没有匹配再退回旧的单个 patch
    pinfo = None
    plist = m.get("patches") if isinstance(m.get("patches"), list) else []
    for it in plist:
        if isinstance(it, dict) and str(it.get("from") or "") == cur:
            pinfo = it
            break
    if pinfo is None:
        pinfo = m.get("patch") if isinstance(m.get("patch"), dict) else None
    zinfo = m.get("zip") if isinstance(m.get("zip"), dict) else None
    can_patch = bool(has_update and pinfo and pinfo.get("url") and _is_packaged()
                     and str(pinfo.get("from") or "") == cur
                     and (not pinfo.get("runtime") or str(pinfo.get("runtime")) == _runtime_tag()))
    # v1.26：更新规则 A–F 由发版脚本决定 patches[]；客户端只做「有匹配补丁走补丁，没有则看启动器能不能全量」
    caps = _launcher_caps()
    can_full = bool(has_update and _is_packaged() and caps.get("full_update") and zinfo and zinfo.get("url") and zinfo.get("sha256"))
    native_update = bool(has_update and _is_packaged() and caps.get("native_update") and ((can_patch and pinfo) or can_full))
    return jsonify(ok=True, configured=True, current=cur, latest=latest, has_update=has_update,
                   notes=str(m.get("notes") or "")[:300], url=str(m.get("url") or ""),
                   can_patch=can_patch, can_full=can_full, native_update=native_update, packaged=_is_packaged(),
                   patch=(pinfo if can_patch else None), zip=zinfo,
                   alt_url=str(m.get("url_gitee") or ""), mirror=str(m.get("mirror") or ""),
                   patch_count=len(plist), require_full=bool(m.get("require_full")))


# ---------- v1.18：一键升级（增量补丁：后端只下载校验，替换交给启动器在服务停止后做） ----------
UPDATE_DIR = os.path.join(BASE, "update")
PATCH_ALLOW = ("qingying_web.py", "qingying_run.py", "使用说明.txt", "start.bat", "stop.bat",
               "static/", "extension/", "tools/", "vendor-media-parser/")
PATCH_ALLOW_EXACT = ("QYingLocal.exe",)
PATCH_DENY_PARTS = ("vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
                    "vendor-media-parser/cookies.txt", "__pycache__/", ".env", "update/")


def _is_packaged():
    """是不是免安装包形态：包根目录同时有 QYingLocal.exe 与 runtime\\python\\python.exe。"""
    return (os.path.isfile(os.path.join(BASE, "QYingLocal.exe"))
            and os.path.isfile(os.path.join(BASE, "runtime", "python", "python.exe")))


def _runtime_tag():
    try:
        with open(os.path.join(BASE, "runtime", "runtime_version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _patch_path_ok(rel):
    rel = rel.replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return False
    if rel == "patch.json":
        return True
    if any(rel == x for x in PATCH_ALLOW_EXACT):
        return True
    if not any(rel.startswith(x) for x in PATCH_ALLOW):
        return False
    low = rel.lower()
    return not any(d in low for d in PATCH_DENY_PARTS)


def _patch_state():
    """读取 update/pending.json（如果有且 stage 还在），给前端显示「已下载待安装」。"""
    try:
        with open(os.path.join(UPDATE_DIR, "pending.json"), encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and os.path.isdir(os.path.join(UPDATE_DIR, "stage")):
            return d
    except Exception:
        pass
    return None


def _launcher_caps():
    """启动器 v1.7 启动时写的 update\\launcher.json：{"version":"v1.7","native_update":true}。"""
    try:
        with open(os.path.join(BASE, "update", "launcher.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _launcher_state():
    """启动器原生更新的进度（update\\state.json）：phase / percent / version / message。"""
    try:
        with open(os.path.join(UPDATE_DIR, "state.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


@app.post("/api/update/patch/download")
def update_patch_download():
    if _update_lock_active():
        return jsonify(ok=False, error="更新正在进行，暂时不能下载补丁"), 409
    sid = _begin_sync_task("update-patch-download")
    if sid is None:
        return _update_blocked_error()
    try:
        return _update_patch_download_impl()
    finally:
        _end_sync_task(sid)


def _update_patch_download_impl():
    """下载并校验增量补丁，解到 update/stage，写 pending.json / pending.txt；不碰任何正在使用的文件。"""
    import hashlib
    body = request.get_json(silent=True) or {}
    url = (body.get("url") or "").strip()
    sha = (body.get("sha256") or "").strip().lower()
    ver = str(body.get("version") or "").strip()
    if len(sha) != 64:
        return jsonify(ok=False, error="缺少补丁校验值（sha256）"), 400
    p = urllib.parse.urlparse(url)
    host = (p.hostname or "").lower()
    _extra = (body.get("url_alt") or body.get("url_gitee") or "").strip()
    candidates = [url]
    if _extra and _extra != url:
        candidates.append(_extra)
    ok_hosts = ("github.com", "githubusercontent.com") + MIRROR_ASSET_HOSTS
    def _host_ok(u):
        pu = urllib.parse.urlparse(u)
        h = (pu.hostname or "").lower()
        return pu.scheme == "https" and any(h == x or h.endswith("." + x) for x in ok_hosts)
    if not _host_ok(url) or any(not _host_ok(u) for u in candidates):
        return jsonify(ok=False, error="补丁地址不受信任（只接受 GitHub / Gitee 的 https 地址）"), 400
    if not _is_packaged():
        return jsonify(ok=False, error="当前不是免安装包运行方式，请用完整包更新"), 400
    try:
        os.makedirs(UPDATE_DIR, exist_ok=True)
    except OSError as e:
        return jsonify(ok=False, error="安装目录不可写：%s" % str(e)[:60]), 400
    tmpzip = os.path.join(UPDATE_DIR, "patch.zip")
    stage = os.path.join(UPDATE_DIR, "stage")
    t0 = time.time()
    h = hashlib.sha256()
    n = 0
    last_err = None
    for _u in candidates:                     # v1.27.1：主地址（GitHub）失败或校验不过时，自动换 Gitee 镜像重试
        h = hashlib.sha256(); n = 0
        try:
            with requests.get(_u, timeout=30, stream=True, headers={"Cache-Control": "no-cache", "User-Agent": "QYingLocal"}) as r:
                if r.status_code != 200:
                    last_err = "HTTP %s" % r.status_code
                    continue
                with open(tmpzip, "wb") as f:
                    for chunk in r.iter_content(64 * 1024):
                        if not chunk:
                            continue
                        n += len(chunk)
                        if n > 64 * 1024 * 1024:
                            return jsonify(ok=False, error="补丁包超过 64 MB，已放弃")
                        h.update(chunk)
                        f.write(chunk)
        except Exception as e:
            last_err = str(e)[:80]
            continue
        if h.hexdigest() == sha and n > 0:
            break
        last_err = "sha256 不一致"
    else:
        try:
            os.remove(tmpzip)
        except OSError:
            pass
        return jsonify(ok=False, error="补丁下载失败（GitHub 与 Gitee 都试过）：%s" % (last_err or "未知")), 400
    if n == 0:
        return jsonify(ok=False, error="补丁是空文件")
    if n == 0:
        return jsonify(ok=False, error="补丁是空文件")
    try:
        shutil.rmtree(stage, ignore_errors=True)
        os.makedirs(stage)
        import zipfile
        files = []
        with zipfile.ZipFile(tmpzip) as z:
            for zi in z.infolist():
                if zi.is_dir():
                    continue
                name = zi.filename.replace("\\", "/")
                if not _patch_path_ok(name):
                    shutil.rmtree(stage, ignore_errors=True)
                    return jsonify(ok=False, error="补丁里包含不允许的路径：%s" % name[:80])
                z.extract(zi, stage)
                files.append(name)
        with open(os.path.join(stage, "patch.json"), encoding="utf-8") as f:
            man = json.load(f)
    except Exception as e:
        shutil.rmtree(stage, ignore_errors=True)
        return jsonify(ok=False, error="补丁解包失败：%s" % str(e)[:80])
    if str(man.get("version") or "") != ver or str(man.get("from") or "") != VERSION:
        shutil.rmtree(stage, ignore_errors=True)
        return jsonify(ok=False, error="补丁版本不匹配（补丁要求 %s → %s，当前 %s）" % (man.get("from"), man.get("version"), VERSION))
    expect = {str(x.get("path")): x for x in (man.get("files") or []) if isinstance(x, dict)}
    real = [x for x in files if x != "patch.json"]
    if set(expect) != set(real) or not expect:
        shutil.rmtree(stage, ignore_errors=True)
        return jsonify(ok=False, error="补丁清单与实际文件不一致")
    for rel, meta in expect.items():
        full = os.path.join(stage, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            shutil.rmtree(stage, ignore_errors=True)
            return jsonify(ok=False, error="补丁缺少文件：%s" % rel)
        hh = hashlib.sha256()
        with open(full, "rb") as f:
            for chunk in iter(lambda: f.read(64 * 1024), b""):
                hh.update(chunk)
        if hh.hexdigest() != str(meta.get("sha256") or "").lower():
            shutil.rmtree(stage, ignore_errors=True)
            return jsonify(ok=False, error="补丁文件校验不通过：%s" % rel)
    has_exe = any(rel == "QYingLocal.exe" for rel in expect)
    pending = {"version": ver, "from": VERSION, "files": sorted(expect), "has_exe": has_exe,
               "size": n, "at": int(time.time())}
    try:
        with open(os.path.join(UPDATE_DIR, "pending.json"), "w", encoding="utf-8") as f:
            json.dump(pending, f, ensure_ascii=False)
        # 给 C# 启动器读的纯文本清单（不用 JSON 解析器）
        with open(os.path.join(UPDATE_DIR, "pending.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("version=%s\nfrom=%s\nhas_exe=%s\n" % (ver, VERSION, "1" if has_exe else "0"))
            for rel in sorted(expect):
                f.write("file=%s\n" % rel)
    except OSError as e:
        return jsonify(ok=False, error="写待安装清单失败：%s" % str(e)[:60])
    return jsonify(ok=True, pending=pending, elapsed=round(time.time() - t0, 2))


@app.get("/api/update/patch/state")
def update_patch_state():
    caps = _launcher_caps()
    return jsonify(ok=True, pending=_patch_state(), can_apply=_is_packaged(),
                   native=bool(caps.get("native_update")), launcher=caps or None,
                   progress=_launcher_state())


def _signal_launcher_update():
    """Windows：发 Local\\QYingLocal_Update 事件给托盘启动器；没在跑启动器时返回 False。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenEventW.restype = ctypes.c_void_p
        k32.OpenEventW.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p]
        h = k32.OpenEventW(0x0002, 0, "Local\\QYingLocal_Update")   # EVENT_MODIFY_STATE
        if not h:
            return False
        k32.SetEvent.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        try:
            k32.SetEvent(h)
        finally:
            k32.CloseHandle(h)
        return True
    except Exception:
        return False


def _update_active_tasks():
    """v1.28 INT-02B-01/11-B：统计是否还有活跃下载/转码/打包任务（更新前保护）。
    JOBS：status 为 queued / running；YT_TASKS：state 为 queued / running；_SYNC_TASKS：图集 ZIP / 直链代理 / .livp / 补丁下载。
    在 _TASK_GATE 下与任务登记互斥读取，不缓存结果 —— 任务结束后下一次检查即视为空闲。"""
    with _TASK_GATE:
        return _count_active_tasks_locked()


LOCK_BUSY_HINT = ("请等待本次更新结束；若确认当前没有更新在运行（例如上次更新中断或异常退出后残留），"
                  "在托盘菜单点「退出（会停止服务）」后重新打开清影，再试一次")


@app.post("/api/update/lock/acquire")
def update_lock_acquire():
    """启动器在开始更新前申请更新锁：与任务登记共用 _TASK_GATE，保证“检查任务为空 + 占用锁”原子。"""
    body = request.get_json(silent=True) or {}
    owner = str(body.get("owner") or "unknown")[:64]
    try:
        pid = int(body.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            # WIN-05-FIX D4：error 保持稳定的机器可读文案；hint 给出恢复建议（谁占用 / 怎么恢复）。
            # 锁本身仍不设 TTL、不会自动释放他人持有的锁（安全边界不变）。
            return jsonify(ok=False, error="更新已在进行中", owner=_UPDATE_GATE.get("owner") or "",
                           since=_UPDATE_GATE.get("acquired_at") or 0,
                           hint=LOCK_BUSY_HINT), 409
        n = _count_active_tasks_locked()
        if n > 0:
            return jsonify(ok=False, error="还有下载 / 转码任务在进行，等它完成后再更新", active=n,
                           hint="等这些下载 / 转码任务结束后再试；也可以先在主页取消它们"), 409
        token = uuid.uuid4().hex
        _UPDATE_GATE.update({"active": True, "token": token, "owner": owner, "pid": pid, "acquired_at": time.time()})
        return jsonify(ok=True, token=token, owner=owner, pid=pid)


@app.post("/api/update/lock/release")
def update_lock_release():
    """释放更新锁：只有携带正确 token 的持有者能释放；服务重启后锁已不存在 → 返回 released=False（视为已释放）。"""
    body = request.get_json(silent=True) or {}
    token = str(body.get("token") or "")
    if not token:
        return jsonify(ok=False, error="缺少 token"), 400
    with _TASK_GATE:
        if not _UPDATE_GATE.get("active"):
            return jsonify(ok=True, released=False, reason="not_locked")
        if token != (_UPDATE_GATE.get("token") or ""):
            return jsonify(ok=False, error="更新锁令牌不匹配"), 403
        _UPDATE_GATE.update({"active": False, "token": "", "owner": "", "pid": 0, "acquired_at": 0.0})
        return jsonify(ok=True, released=True)


@app.get("/api/update/lock/status")
def update_lock_status():
    with _TASK_GATE:
        return jsonify(ok=True, active=bool(_UPDATE_GATE.get("active")),
                       owner=_UPDATE_GATE.get("owner") or "", pid=_UPDATE_GATE.get("pid") or 0,
                       since=_UPDATE_GATE.get("acquired_at") or 0,
                       active_tasks=_count_active_tasks_locked())


@app.post("/api/update/patch/apply")
def update_patch_apply():
    """请求应用已下载的补丁：托盘启动器在跑 → 发事件让它停服务、备份、覆盖、重启；否则写一个双击脚本兜底。"""
    # v1.28 INT-02B-01/11-B：锁占用 + 活跃任务检查 + 通知启动器 在同一个 _TASK_GATE 内完成，避免检查后被插入任务
    with _TASK_GATE:
        if _UPDATE_GATE.get("active"):
            return jsonify(ok=False, error="更新已在进行中"), 409
        if _count_active_tasks_locked():
            return jsonify(ok=False, error="还有下载 / 转码任务在进行，等它完成后再更新"), 409
        # v1.19：启动器原生更新 —— 叫醒它；启动器会自己申请更新锁（若期间有任务启动，申请会被拒绝）
        if _is_packaged() and _launcher_caps().get("native_update") and _signal_launcher_update():
            return jsonify(ok=True, native=True, restarting=True)
    pending = _patch_state()
    if not pending:
        return jsonify(ok=False, error="还没有下载好的补丁，请先点「下载更新」"), 400
    try:
        probe = os.path.join(BASE, ".qy_update_probe")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        return jsonify(ok=False, error="安装目录不可写（%s）：把清影移到有写权限的目录，或下载完整包手动覆盖" % str(e)[:60]), 400
    if _signal_launcher_update():
        return jsonify(ok=True, restarting=True, version=pending.get("version"))
    cmd = os.path.join(UPDATE_DIR, "apply_update.cmd")
    try:
        with open(cmd, "w", encoding="utf-8", newline="") as f:
            f.write("@echo off\r\ncd /d \"%~dp0..\"\r\nping -n 3 127.0.0.1 >nul\r\n"
                    "\"%~dp0..\\QYingLocal.exe\" --apply-patch \"%~dp0stage\"\r\n")
    except OSError as e:
        return jsonify(ok=False, error="写升级脚本失败：%s" % str(e)[:60]), 400
    return jsonify(ok=True, restarting=False, version=pending.get("version"), cmd=cmd,
                   message="已生成升级脚本：退出清影后双击 update\\apply_update.cmd，或重新打开 QYingLocal.exe")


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
    items = []   # v1.17：给诊断弹窗用的结构化条目（k / v / st，st: ok / warn / bad / 空）

    def add(k, v, st=""):
        lines.append("%s: %s" % (k, v))
        items.append({"k": k, "v": v, "st": st})

    add("清影版本", "v%s · %s" % (VERSION, VERSION_DATE))
    add("系统", "%s %s · %s" % (_pf.system(), _pf.release(), _pf.machine()))
    add("Python", "%s · %s" % (sys.version.split()[0], sys.executable))
    add("端口", "页面 127.0.0.1:%s · 解析服务 %s" % (os.environ.get("WEB_PORT", "8070"), PARSER_BASE))
    try:
        r = requests.get(PARSER_BASE + "/api/health", timeout=2)
        parser_state = "正常（HTTP %s）" % r.status_code
        add("解析服务", parser_state, "ok" if r.status_code == 200 else "bad")
    except Exception as e:
        parser_state = "连不上：%s" % str(e)[:60]
        add("解析服务", parser_state, "bad")
    px = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("ALL_PROXY") or ""
    add("代理", px or "未设置（YouTube 等海外平台需要）", "ok" if px else "warn")
    fp = _ffmpeg_bin() or ""
    ff_ok = bool(fp and os.path.isfile(fp))
    add("ffmpeg", "已就绪" if ff_ok else (fp or "未找到"), "ok" if ff_ok else "bad")
    try:
        import yt_dlp
        add("yt-dlp", getattr(yt_dlp.version, "__version__", "已安装"), "ok")
    except Exception:
        add("yt-dlp", "未安装", "bad")
    jr = list(_yt_js_runtimes().keys())
    add("JS 运行时", "、".join(jr) or "未找到（YouTube 会报 403）", "ok" if jr else "bad")
    try:
        ck_rows, _ck_path = _yt_file_rows()
        on = [p["name"] for p in COOKIE_PLATFORMS if _platform_status(p, ck_rows)["configured"]]
    except Exception:
        ck_rows, on = [], []
    add("登录态", ("已配置：" + "、".join(on)) if on else "未配置（需要登录的平台在「关于清影 → 登录态」粘贴 Cookie）", "ok" if on else "")
    add("cookies.txt", ("已放置 · %d 条" % len(ck_rows)) if ck_rows else "未放置（可在「登录态」里粘贴或导入）", "ok" if ck_rows else "")
    try:
        es = _ext_status()
        eb = [b["name"] for b in es["browsers"] if b.get("installed")]
        add("浏览器扩展", ("已安装（%s）" % "、".join(eb)) if eb
            else "未检测到（可在「关于清影 → 浏览器扩展」里一键安装）", "ok" if eb else "")
    except Exception:
        pass
    cs = _cache_stats()
    add("缓存目录", "%s（%s · %d 个文件 · %d 小时自动清理）" % (cs["path"], _fmt_bytes(cs["bytes"]), cs["files"], cs["ttl_hours"]))
    for name, path in (("web.log", os.path.join(BASE, "web.log")), ("parser.log", os.path.join(BASE, "parser.log"))):
        tail = _tail_lines(path)
        lines.append("")
        lines.append("—— %s 最后 %d 行 ——" % (name, len(tail)))
        lines.extend(_scrub(l) for l in tail)
    return jsonify(ok=True, version=VERSION, date=VERSION_DATE, text="\n".join(lines), items=items)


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
    sid = _begin_sync_task("media-stream")
    if sid is None:
        return _update_blocked_error()
    try:
        return _media_run(sid, inline, u, name)
    except Exception:
        _end_sync_task(sid)
        raise


def _media_run(sid, inline, u, name):
    headers = {"User-Agent": UA, "Referer": referer_for(u), "Accept": "*/*"}
    rng = request.headers.get("Range")
    if rng:
        headers["Range"] = rng

    try:
        up = requests.request(
            request.method, u, headers=headers, stream=True, timeout=60, allow_redirects=True
        )
    except requests.RequestException as e:
        _end_sync_task(sid)
        return jsonify(ok=False, error=f"拉取上游失败: {e}"), 502

    if up.status_code >= 400:
        code = up.status_code
        up.close()
        _end_sync_task(sid)
        return jsonify(ok=False, error=f"上游返回 {code}"), 502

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

    status = up.status_code
    if request.method == "HEAD":
        try:
            up.close()
        except Exception:
            pass
        _end_sync_task(sid)
        return Response(b"", status=status, headers=out_headers, direct_passthrough=True)

    def gen():
        try:
            for chunk in up.iter_content(CHUNK):
                if chunk:
                    yield chunk
        finally:
            up.close()
            _end_sync_task(sid)

    return Response(
        stream_with_context(gen()),
        status=status,
        headers=out_headers,
        direct_passthrough=True,
    )

_clean_yt_cache()

if __name__ == "__main__":
    port = int(os.environ.get("WEB_PORT", "8070"))
    app.run(host="127.0.0.1", port=port, threaded=True)
