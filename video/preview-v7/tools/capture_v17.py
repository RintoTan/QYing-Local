#!/usr/bin/env python3
"""用 static/index.html（清影 v1.7 真界面）在无头 Chrome 里截出预演所需的界面状态图。

做法：
  · 起一个临时本地 HTTP 服务：/ → static/index.html，/demo/* → video/demo 里的真实封面/头像/视频
  · CDP Page.addScriptToEvaluateOnNewDocument 注入 fetch 拦截，伪造 /api/parse、/api/audio/start、
    /api/yt/task/<id>、/api/cookies/status、/api/cache、/api/diag 的返回（虚构但结构真实的抖音视频）
  · 视口 430×932（与预览里 #card 一致），deviceScaleFactor = 3.5（与旧 shot 的 1505×3262 同规格）
  · 产出：
      shot_home.jpg        首页（未解析，无历史）
      shot_page.jpg        结果页整页（430×1293，音频空闲态，供预览做真滚动）
      shot_audio_prog1/2/conv/done.jpg   只要声音区块的 4 个状态（430×420 条带，页面 y=726 起）
      shot_cover1/2.jpg    封面大图 + 两个尺寸芯片（受控视口）
      shot_dark0.jpg       深色模式首屏（音频已保存态）
      shot_about_*.jpg     关于面板（登录与 Cookie / 更新与诊断，备用）
      shot_x0..x3.jpg      X 多 GIF 帖子：初始 / 下载原视频 46% / 生成 GIF 68% / 已完成（再次保存 GIF + 图标点亮）
      shot_y0..y5.jpg      YouTube：初始（1080P）/ 切到 1440P VP9 / 下载视频轨 38% / 下载音频轨 63% / 合并画面与声音… / 已合并完成
      以上 X / YouTube 都是 430×932 单屏视口截图（与预览 #card 同尺寸）

用法: python3 capture_v17.py [输出目录]
"""
import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/tmp/pyws")
import websocket  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
V6 = os.path.dirname(HERE)
ROOT = os.path.dirname(os.path.dirname(V6))
STATIC = os.path.join(ROOT, "app", "static", "index.html")
DEMO = os.path.join(V6, "..", "demo")
OUT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.join(V6, "shots_tmp")
EXTRA = os.path.join(OUT, "_demo")           # 派生出来的第二张封面（真实像素）

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9388
HTTP_PORT = 8911
W, H = 430, 932
DSF = 3.5
SCROLL = 361                                  # 结果页最大滚动（1293 - 932）
BAND_Y, BAND_H = 726, 420                     # 「只要声音」条带的页面区间
LINK = "https://v.douyin.com/7Xk2QaB/"

os.makedirs(EXTRA, exist_ok=True)


def derive():
    """video/demo/cover.jpg(1280×720) → 派生：576×720 第二种封面 + X 推文封面/三张动图缩略 + YouTube 封面"""
    src = os.path.join(DEMO, "cover.jpg")
    jobs = [
        ("cover_576.jpg", ["-vf", "crop=576:720:(iw-576)/2:0"]),
        ("xcover.jpg", ["-vf", "scale=1200:-2,crop=1200:675"]),
        ("ytcover.jpg", ["-vf", "scale=1280:-2,crop=1280:720"]),
        ("x1.jpg", ["-vf", "crop=iw/2.4:ih:0:0,scale=552:368"]),
        ("x2.jpg", ["-vf", "crop=iw/2.4:ih:(iw-iw/2.4)/2:0,scale=552:368"]),
        ("x3.jpg", ["-vf", "crop=iw/2.4:ih:iw-iw/2.4:0,scale=552:368"]),
    ]
    missing = [(n, a) for n, a in jobs if not os.path.isfile(os.path.join(EXTRA, n))]
    if not missing:
        return
    try:
        sys.path.insert(0, os.path.join(ROOT, ".venv", "lib", "python3.12", "site-packages"))
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        for name, args in missing:
            subprocess.run([ff, "-y", "-v", "error", "-i", src] + args + ["-q:v", "2",
                           os.path.join(EXTRA, name)], check=True)
    except Exception:
        import shutil
        for name, _ in missing:
            shutil.copyfile(src, os.path.join(EXTRA, name))


derive()

# ---------------------------------------------------------------- 假数据
COVER1, COVER2 = "/demo/cover.jpg", "/demo/cover_576.jpg"
TITLE = "#日落前十分钟 #海面 #慢生活"
DESC = "今天海风很大，日落只给了十分钟。"

PARSE = {
    "ok": True, "platform": "抖音", "title": TITLE, "desc": DESC,
    "author": {"name": "晚风观测站", "avatar": "/demo/avatar.jpg"},
    "cover": COVER1, "cover_dl": "#x",
    "covers": [
        {"label": "1280×720 JPG", "w": 1280, "h": 720, "ext": "jpg", "url": COVER1, "download": "#x"},
        {"label": "576×720 JPG", "w": 576, "h": 720, "ext": "jpg", "url": COVER2, "download": "#x"},
    ],
    "cover_default": 0,
    "videos": [{"label": "无水印原片", "quality": "720P", "url": "/demo/video.mp4",
                "preview": "/demo/video.mp4", "download": "#x"}],
    "qualities": [], "images": [], "music": "", "kind": "video", "elapsed": 0.84,
}
COOKIES = {"ok": True, "platforms": [
    {"id": "bilibili", "name": "哔哩哔哩", "ok": True, "msg": "已读取", "count": 42, "when": "刚刚"},
    {"id": "douyin", "name": "抖音", "ok": True, "msg": "已读取", "count": 28, "when": "刚刚"},
    {"id": "xiaohongshu", "name": "小红书", "ok": False, "msg": "未读取", "count": 0, "when": ""},
    {"id": "kuaishou", "name": "快手", "ok": False, "msg": "未读取", "count": 0, "when": ""},
]}
CACHE = {"ok": True, "total": 1284000000, "size": 1284000000, "count": 37,
         "text": "已占用 1.20 GB · 37 个文件", "files": 37}
DIAG = {"ok": True, "text": "清影 v1.7 · Python 3.12 · 端口 8070\nffmpeg ✓ · yt-dlp ✓ · 代理 未使用", "lines": []}

# ---------------------------------------------------------------- X 多 GIF / YouTube 假数据
def _xf(size):
    return {"label": "原片", "height": 0, "fps": 30, "codec": "MP4", "size": size, "vsize": size,
            "asize": 0, "spec": "hls-1", "note": "原视频"}


X_ITEMS = [
    {"i": 0, "title": "三连拍 01 · 云缝里的光", "duration": 8, "xgif": True, "gif": True,
     "formats": [_xf(4820000)], "default": 0, "cover": "/demo/x1.jpg"},
    {"i": 1, "title": "三连拍 02 · 金色海面", "duration": 6, "xgif": True, "gif": True,
     "formats": [_xf(3480000)], "default": 0, "cover": "/demo/x2.jpg"},
    {"i": 2, "title": "三连拍 03 · 栈桥剪影", "duration": 12, "xgif": True, "gif": True,
     "formats": [_xf(6120000)], "default": 0, "cover": "/demo/x3.jpg"},
]
X_PARSE = {
    "ok": True, "platform": "X",
    "title": "晚风观测站 on X: 日落前三连拍，海风很大", "desc": "一条推文三张动图，一次全下来。",
    "author": {"name": "晚风观测站", "avatar": "/demo/avatar.jpg"},
    "cover": "/demo/xcover.jpg", "cover_dl": "#x",
    "covers": [{"label": "1200×675 JPG", "w": 1200, "h": 675, "ext": "jpg", "url": "/demo/xcover.jpg", "download": "#x"}],
    "cover_default": 0,
    "videos": [{"label": "", "quality": "", "url": "", "download": "", "preview": ""}],
    "images": [], "music": "", "kind": "video", "elapsed": 1.32,
    "yt": {"sid": "xdemo0001", "duration": 8, "formats": X_ITEMS[0]["formats"], "default": 0,
           "gif": True, "xgif": True, "items": X_ITEMS,
           "hint": "一条推文里的多条动图会逐条列出：点「生成 GIF」在本机还原成 .gif，四档清晰度可选。"},
}


def _yf(label, codec, size, vsize):
    return {"label": label, "height": int(label.replace("P", "")), "fps": 30, "codec": codec, "size": size,
            "vsize": vsize, "asize": size - vsize, "spec": "v+" + codec, "note": "音视频本机合并"}


YT_FORMATS = [
    _yf("2160P", "VP9", 357600000, 338600000),
    _yf("1440P", "VP9", 163500000, 144900000),
    _yf("1080P", "H.264", 90600000, 72000000),
    _yf("720P", "H.264", 46800000, 32400000),
]
YT_PARSE = {
    "ok": True, "platform": "YouTube",
    "title": "日落前十分钟｜4K 海面延时", "desc": "原片分轨下载，本机合并成 MP4，进度实时可见。",
    "author": {"name": "晚风观测站", "avatar": "/demo/avatar.jpg"},
    "cover": "/demo/ytcover.jpg", "cover_dl": "#x",
    "covers": [{"label": "1280×720 JPG", "w": 1280, "h": 720, "ext": "jpg", "url": "/demo/ytcover.jpg", "download": "#x"}],
    "cover_default": 0,
    "videos": [{"label": "", "quality": "", "url": "", "download": "", "preview": ""}],
    "images": [], "music": "", "kind": "video", "elapsed": 2.41,
    "yt": {"sid": "ytdemo0001", "duration": 184, "formats": YT_FORMATS, "default": 2,
           "gif": False, "xgif": False, "items": [],
           "hint": "点清晰度，再点下载：视频轨和音频轨在本机下载后用内置 ffmpeg 合并成 MP4，进度实时显示。"},
}

# 任务进度（抓帧时切 window.__qy.stage；/api/yt/task 按任务模式返回）
GIF_STATES = [
    {"ok": True, "state": "running", "phase": "video", "percent": 46, "speed": 3180000, "eta": 11, "elapsed": 0.6},
    {"ok": True, "state": "running", "phase": "gif", "percent": 68, "elapsed": 2.4},
    {"ok": True, "state": "done", "phase": "done", "percent": 100, "elapsed": 4.8,
     "file": {"name": "日落前三连拍-02.gif", "size": 8809038, "download": "#x", "f": ""}},
]
VID_STATES = [
    {"ok": True, "state": "running", "phase": "video", "percent": 38, "speed": 3420000, "eta": 16, "elapsed": 0.8},
    {"ok": True, "state": "running", "phase": "audio", "percent": 63, "speed": 1280000, "eta": 5, "elapsed": 3.1},
    {"ok": True, "state": "running", "phase": "merging", "percent": 99.5, "elapsed": 4.9},
    {"ok": True, "state": "done", "phase": "done", "percent": 100, "elapsed": 6.2,
     "file": {"name": "日落前十分钟-4K.mp4", "size": 163500000, "download": "#x", "f": ""}},
]


# ---------------------------------------------------------------- fetch 拦截
INJECT = r"""
(() => {
  const ORIG = window.fetch.bind(window);
  const q = o => new Response(JSON.stringify(o), {status: 200, headers: {'Content-Type': 'application/json'}});
  const D = window.__qy = window.__qy || {};
  D.parse = __PARSE__;
  D.cookies = __COOKIES__;
  D.cache = __CACHE__;
  D.diag = __DIAG__;
  D.audioT = 0; D.taskMode = 'audio'; D.stage = 0;
  D.gifStates = __GIFSTATES__; D.vidStates = __VIDSTATES__;
  window.fetch = function (input, init) {
    const raw = typeof input === 'string' ? input : (input && input.url) || '';
    let path = raw.replace(/^[a-z]+:\/\/[^/]+/i, '');
    if (!path.startsWith('/api/')) return ORIG(input, init);
    if (path === '/api/parse') return q(D.parse);
    if (path === '/api/yt/start') {
      try {
        const b = JSON.parse((init && init.body) || '{}');
        D.taskMode = b.mode === 'audio' ? 'audio' : (b.gif ? 'gif' : 'video');
        D.stage = 0;
      } catch (e) {}
      return q({ok: true, taskId: 'demo'});
    }
    if (path === '/api/audio/start') return q({ok: true, taskId: 'demo'});
    if (path.startsWith('/api/yt/task/')) {
      if (D.taskMode === 'gif') return q(D.gifStates[Math.min(D.stage, D.gifStates.length - 1)]);
      if (D.taskMode === 'video') return q(D.vidStates[Math.min(D.stage, D.vidStates.length - 1)]);
      const t = D.audioT || 0, pct = Math.max(0, Math.min(100, Math.round(t * 46)));
      if (t >= 2.05) return q({ok: true, state: 'done', percent: 100, elapsed: t,
        file: {name: '日落前十分钟-音频.mp3', size: 2411724, download: '#x', f: ''}});
      if (t >= 1.60) return q({ok: true, state: 'running', percent: 100, phase: 'converting', elapsed: t});
      return q({ok: true, state: 'running', percent: pct, phase: 'download', speed: 3400000, elapsed: t});
    }
    if (path === '/api/cookies/status') return q(D.cookies);
    if (path === '/api/cookies/import') return q({ok: true, results: [{ok: true, message: '已读取'}]});
    if (path === '/api/cache') return q(D.cache);
    if (path === '/api/diag') return q(D.diag);
    if (path === '/api/update/check') return q({ok: true, latest: '1.7', current: '1.7', hasUpdate: false, msg: '已是最新版本'});
    return q({ok: true});
  };
})();
""".replace("__PARSE__", json.dumps(PARSE, ensure_ascii=False)) \
   .replace("__COOKIES__", json.dumps(COOKIES, ensure_ascii=False)) \
   .replace("__CACHE__", json.dumps(CACHE, ensure_ascii=False)) \
   .replace("__DIAG__", json.dumps(DIAG, ensure_ascii=False)) \
   .replace("__GIFSTATES__", json.dumps(GIF_STATES, ensure_ascii=False)) \
   .replace("__VIDSTATES__", json.dumps(VID_STATES, ensure_ascii=False))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p in ("/", "/index.html"):
            with open(STATIC, "rb") as f:
                return self._send(f.read(), "text/html; charset=utf-8")
        if p.startswith("/demo/"):
            f = os.path.join(EXTRA, os.path.basename(p))
            if not os.path.isfile(f):
                f = os.path.join(DEMO, os.path.basename(p))
            if os.path.isfile(f):
                ct = {".jpg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4"}.get(os.path.splitext(f)[1], "application/octet-stream")
                with open(f, "rb") as fh:
                    return self._send(fh.read(), ct)
        return self._send(b"{}", "application/json")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        return self._send(b'{"ok":true}', "application/json")


srv = ThreadingHTTPServer(("127.0.0.1", HTTP_PORT), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

# ---------------------------------------------------------------- Chrome + CDP
prof = "/tmp/qy_shot_prof_v17"
subprocess.run(["rm", "-rf", prof], timeout=90)
subprocess.Popen(
    [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
     "--hide-scrollbars", f"--window-size={W},{H}", "--force-device-scale-factor=1",
     "--disable-extensions", "--no-first-run", "--disable-features=Translate", "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)

ws_url = None
for _ in range(60):
    try:
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2))
        for t in tabs:
            if t.get("type") == "page":
                ws_url = t["webSocketDebuggerUrl"]
                break
        if ws_url:
            break
    except Exception:
        pass
    time.sleep(0.5)
if not ws_url:
    raise SystemExit("找不到 Chrome 的调试页")

ws = websocket.create_connection(ws_url, timeout=120, max_size=None)
_id = 0


def cdp(method, params=None):
    global _id
    _id += 1
    ws.send(json.dumps({"id": _id, "method": method, "params": params or {}}))
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == _id:
            if "error" in m:
                raise RuntimeError(f"{method}: {m['error']}")
            return m.get("result", {})


def ev(expr):
    r = cdp("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    if "exceptionDetails" in r:
        raise RuntimeError(str(r["exceptionDetails"])[:500])
    return r.get("result", {}).get("value")


def shot(name, clip=None, quality=92):
    params = {"format": "jpeg", "quality": quality, "fromSurface": True}
    if clip:
        params["clip"] = dict(clip, scale=1)
        params["captureBeyondViewport"] = True
    r = cdp("Page.captureScreenshot", params)
    path = os.path.join(OUT, name + ".jpg")
    with open(path, "wb") as f:
        f.write(base64.b64decode(r["data"]))
    print("  ->", os.path.basename(path), os.path.getsize(path) // 1024, "KB", flush=True)


def rects(tag, sels):
    js = ("JSON.stringify({s:Math.round(scrollY),r:(()=>{const o={};%s.forEach(s=>{const e=document.querySelector(s);"
          "if(!e){o[s]=null;return;}const r=e.getBoundingClientRect();"
          "o[s]=[Math.round(r.left*10)/10,Math.round((r.top+scrollY)*10)/10,Math.round(r.width*10)/10,Math.round(r.height*10)/10];});return o;})()})"
          % json.dumps(sels))
    print("RECTS", tag, ev(js), flush=True)


cdp("Page.enable")
cdp("Runtime.enable")
cdp("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": DSF, "mobile": False})
cdp("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
# 无头 Chrome 默认 prefers-color-scheme: dark；钉成浅色，theme=auto 才是暖纸风
cdp("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": "light"}]})
cdp("Page.navigate", {"url": f"http://127.0.0.1:{HTTP_PORT}/"})
time.sleep(2.4)
ev("document.fonts && document.fonts.ready")
time.sleep(0.4)


def scroll(y, wait=0.3):
    ev(f"window.scrollTo(0,{y})")
    time.sleep(wait)


print("== 首页 ==", flush=True)
scroll(0)
shot("shot_home")
rects("home", ["#themeBtn", "#aboutBtn", "#input", "#parseBtn", ".box", ".hero h1", "#recent"])
print("INPUTSTYLE", ev("""JSON.stringify((()=>{const e=document.querySelector('#input'),c=getComputedStyle(e);
  const cv=document.createElement('canvas').getContext('2d');cv.font=c.fontWeight+' '+c.fontSize+' '+c.fontFamily;
  return {fs:c.fontSize,lh:c.lineHeight,pad:c.padding,phw:cv.measureText(e.placeholder).width};})())"""), flush=True)

print("== 解析 ==", flush=True)
ev(f"document.querySelector('#input').value = {json.dumps(LINK)}; 1")
ev("document.querySelector('#parseBtn').click(); 1")
for _ in range(40):
    if ev("!!document.querySelector('#result.show .card')"):
        break
    time.sleep(0.15)
time.sleep(1.0)
SH = int(ev("document.documentElement.scrollHeight"))
print("scrollHeight:", SH, "maxScroll:", SH - H, flush=True)
rects("result", ["#themeBtn", ".media", ".cover-btn", "#result .title", ".desc", "#audioq", "#achips",
                 "#achips .qchip:nth-child(1)", "#achips .qchip:nth-child(2)", "#audioGo", "#dlMain",
                 ".actions", "#result .card", "#recent"])

scroll(0)
shot("shot_page", clip={"x": 0, "y": 0, "width": W, "height": SH})

print("== 只要声音：进度 / 完成 ==", flush=True)
scroll(SCROLL)
ev("document.querySelector('#audioGo').click(); 1")
time.sleep(0.35)
band = {"x": 0, "y": BAND_Y, "width": W, "height": BAND_H}
for tag, t in [("shot_audio_prog1", 0.42), ("shot_audio_prog2", 1.15), ("shot_audio_conv", 1.80), ("shot_audio_done", 2.2)]:
    ev(f"window.__qy.audioT = {t}; 1")
    time.sleep(0.55)
    shot(tag, clip=band)
print("  done:", ev("document.querySelector('#ptxt').textContent"), "|", ev("document.querySelector('#audioGoTxt').textContent"), flush=True)
rects("audio_done", ["#audioq", "#prog", "#pbar", "#ptxt", "#audioGo", "#audioGoTxt", ".actions", "#recent"])

print("== 封面大图 + 尺寸芯片 ==", flush=True)
ev("document.querySelector('[data-cover-preview]').click(); 1")
time.sleep(0.75)
shot("shot_cover1")
rects("cover1", [".lb-stage img", "#lbSizes", ".lbsz:nth-child(1)", ".lbsz:nth-child(2)", "#lbDl", ".lb-close"])
ev("(document.querySelectorAll('.lbsz')[1]||{click(){}}).click(); 1")
time.sleep(0.7)
shot("shot_cover2")
rects("cover2", [".lb-stage img", ".lbsz:nth-child(1)", ".lbsz:nth-child(2)"])
ev("document.querySelector('.lb-close').click(); 1")
time.sleep(0.6)

print("== 深色模式 ==", flush=True)
scroll(0)
ev("document.querySelector('#themeBtn').click(); document.querySelector('#themeBtn').click(); 1")
time.sleep(0.8)
print("  theme:", ev("document.documentElement.dataset.theme + '/' + document.documentElement.dataset.themeMode"), flush=True)
shot("shot_dark0")
rects("dark0", ["#themeBtn", ".media", "#audioq", "#audioGo", "#recent"])

print("== 关于（备用） ==", flush=True)
ev("localStorage.setItem('qingying.theme','auto'); 1")
ev("document.querySelector('#aboutBtn').click(); 1")
time.sleep(0.6)
shot("shot_about_log")
ev("document.querySelector('.atab[data-tab=\"cookie\"]').click(); 1")
time.sleep(0.9)
shot("shot_about_cookie")
ev("document.querySelector('.atab[data-tab=\"maint\"]').click(); 1")
time.sleep(0.9)
shot("shot_about_maint")
ev("document.querySelector('#aboutClose').click(); 1")
time.sleep(0.5)


def view_shot(name, y):
    """430×932 单屏视口截图（先滚到 y，再截当前视口）"""
    scroll(y, 0.45)
    shot(name)


print("== X 多 GIF 帖子 ==", flush=True)
# 前面的深色演示把主题切到了 dark：切回浅色并重载，X / YouTube 都用暖纸浅色界面
ev("localStorage.setItem('qingying.theme','light'); 1")
cdp("Page.navigate", {"url": f"http://127.0.0.1:{HTTP_PORT}/"})
time.sleep(2.6)
ev("document.fonts && document.fonts.ready")
time.sleep(0.4)
print("  theme:", ev("document.documentElement.dataset.theme"), flush=True)
scroll(0)
ev("localStorage.removeItem('qingying.history.v1'); 1")
ev("window.__qy.parse = " + json.dumps(X_PARSE, ensure_ascii=False) + "; 1")
ev("document.querySelector('#input').value = 'https://x.com/wanfeng/status/1873542019771234567'; 1")
ev("document.querySelector('#parseBtn').click(); 1")
for _ in range(40):
    if ev("!!document.querySelector('#result.show .mlist')"):
        break
    time.sleep(0.15)
time.sleep(1.0)
print("  scrollHeight:", ev("document.documentElement.scrollHeight"), flush=True)
rects("x", [".mlist", ".mitem:nth-child(1)", ".mitem:nth-child(2)", ".mitem:nth-child(3)",
            ".mitem:nth-child(2) [data-act=\"gif\"]", ".mitem:nth-child(2) .mact",
            ".mitem:nth-child(2) [data-act=\"share\"]", ".mitem:nth-child(2) [data-act=\"reveal\"]",
            "#result .card", "#result .title"])
# 三张卡（含第 2 张进度条）一屏放下：让 .mlist 顶在 y≈150
x_top = float(ev("document.querySelector('.mlist').getBoundingClientRect().top + scrollY"))
X_SCROLL = int(max(0, min(ev("document.documentElement.scrollHeight") - H, round(x_top - 118))))
print("  X_SCROLL:", X_SCROLL, flush=True)
view_shot("shot_x0", X_SCROLL)
ev("document.querySelectorAll('.mitem')[1].querySelector('[data-act=\"gif\"]').click(); 1")
time.sleep(0.5)
ev("window.__qy.stage = 0; 1"); time.sleep(0.7); view_shot("shot_x1", X_SCROLL)
print("  gif1:", ev("document.querySelectorAll('.mitem')[1].querySelector('.ptxt b').textContent"), "|",
      ev("document.querySelectorAll('.mitem')[1].querySelector('.ptxt span').textContent"), "|",
      ev("document.querySelectorAll('.mitem')[1].querySelector('[data-lbl=\"gif\"]').textContent"), flush=True)
ev("window.__qy.stage = 1; 1"); time.sleep(0.7); view_shot("shot_x2", X_SCROLL)
print("  gif2:", ev("document.querySelectorAll('.mitem')[1].querySelector('.ptxt b').textContent"), "|",
      ev("document.querySelectorAll('.mitem')[1].querySelector('.ptxt span').textContent"), flush=True)
ev("window.__qy.stage = 2; 1"); time.sleep(0.8); view_shot("shot_x3", X_SCROLL)
print("  gif3:", ev("document.querySelectorAll('.mitem')[1].querySelector('.ptxt b').textContent"), "|",
      ev("document.querySelectorAll('.mitem')[1].querySelector('[data-lbl=\"gif\"]').textContent"), "|",
      "share disabled:", ev("document.querySelectorAll('.mitem')[1].querySelector('[data-act=\"share\"]').disabled"), "|",
      "reveal disabled:", ev("document.querySelectorAll('.mitem')[1].querySelector('[data-act=\"reveal\"]').disabled"), flush=True)
rects("x_done", [".mitem:nth-child(2) .prog", ".mitem:nth-child(2) [data-act=\"gif\"]",
                 ".mitem:nth-child(2) [data-act=\"share\"]", ".mitem:nth-child(3)"])

print("== YouTube 清晰度 + 本地合成 ==", flush=True)
scroll(0)
ev("window.__qy.parse = " + json.dumps(YT_PARSE, ensure_ascii=False) + "; 1")
ev("document.querySelector('#input').value = 'https://www.youtube.com/watch?v=8mQ2xT7dLpA'; 1")
ev("document.querySelector('#parseBtn').click(); 1")
for _ in range(40):
    if ev("!!document.querySelector('#result.show #qchips')"):
        break
    time.sleep(0.15)
time.sleep(1.0)
print("  scrollHeight:", ev("document.documentElement.scrollHeight"), flush=True)
rects("y", ["#result .card", ".media", "#qchips", "#qchips .qchip:nth-child(1)", "#qchips .qchip:nth-child(2)",
            "#qchips .qchip:nth-child(3)", "#qchips .qchip:nth-child(4)", ".qmeta", "#ytGo", "#ytGoTxt",
            "#gifGo", "#audioGo", "#prog"])
# 让清晰度芯片落在视口上半（y≈300 起），下载按钮与进度都在这一屏
q_top = float(ev("document.querySelector('#qchips').getBoundingClientRect().top + scrollY"))
Y_SCROLL = int(max(0, min(ev("document.documentElement.scrollHeight") - H, round(q_top - 300))))
print("  Y_SCROLL:", Y_SCROLL, flush=True)
view_shot("shot_y0", Y_SCROLL)
ev("[...document.querySelectorAll('#qchips .qchip')].find(c => c.textContent.indexOf('1440P') >= 0).click(); 1")
time.sleep(0.4)
view_shot("shot_y1", Y_SCROLL)
print("  y1 btn:", ev("document.querySelector('#ytGoTxt').textContent"), flush=True)
ev("document.querySelector('#ytGo').click(); 1")
time.sleep(0.5)
ev("window.__qy.stage = 0; 1"); time.sleep(0.7)
rects("y_prog", ["#qchips", "#ytGo", "#prog", "#ptxt", "#ppct", "#audioGo", "#gifGo"])
view_shot("shot_y2", Y_SCROLL)
print("  y2:", ev("document.querySelector('#ptxt').textContent"), "|", ev("document.querySelector('#ppct').textContent"), "|",
      ev("document.querySelector('#ytGoTxt').textContent"), flush=True)
ev("window.__qy.stage = 1; 1"); time.sleep(0.7); view_shot("shot_y3", Y_SCROLL)
print("  y3:", ev("document.querySelector('#ptxt').textContent"), "|", ev("document.querySelector('#ppct').textContent"), flush=True)
ev("window.__qy.stage = 2; 1"); time.sleep(0.7); view_shot("shot_y4", Y_SCROLL)
print("  y4:", ev("document.querySelector('#ptxt').textContent"), "| merge class:", ev("document.querySelector('#prog').className"), flush=True)
ev("window.__qy.stage = 3; 1"); time.sleep(0.8); view_shot("shot_y5", Y_SCROLL)
print("  y5:", ev("document.querySelector('#ptxt').textContent"), "|", ev("document.querySelector('#ppct').textContent"), "|",
      ev("document.querySelector('#ytGoTxt').textContent"), flush=True)
rects("y_done", ["#ytGo", "#prog", "#ptxt", "#audioGo", "#gifGo"])

ws.close()
srv.shutdown()
try:
    subprocess.run(["pkill", "-f", f"remote-debugging-port={PORT}"], timeout=10)
except Exception:
    pass
print("done ->", OUT)
