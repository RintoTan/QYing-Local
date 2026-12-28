#!/usr/bin/env python3
"""对 index.html?render=1 在指定时刻逐帧自查截图（CDP，1080x1920，DSF 可调）。

用法: python3 frame_check.py <输出目录> <dsf> t1 t2 t3 ...
同时打印每个时刻的 DOM 自检信息（文字溢出/空屏/关键元素可见性）。
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, "/tmp/pyws")
import websocket  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
V6 = os.path.dirname(HERE)
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9391
W, H = 1080, 1920

out = os.path.abspath(sys.argv[1])
dsf = float(sys.argv[2])
times = [float(x) for x in sys.argv[3:]]
os.makedirs(out, exist_ok=True)

prof = "/tmp/qy_fc_prof"
subprocess.run(["rm", "-rf", prof], timeout=60)
subprocess.Popen(
    [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
     "--hide-scrollbars", f"--force-device-scale-factor={dsf}", f"--window-size={W},{H}",
     "--allow-file-access-from-files", "--disable-extensions", "--no-first-run",
     "--disable-features=Translate", f"file://{V6}/index.html?render=1#t=0"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)

ws_url = None
for _ in range(80):
    try:
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2))
        for t in tabs:
            if t.get("type") == "page" and "index.html" in t.get("url", ""):
                ws_url = t["webSocketDebuggerUrl"]
        if ws_url:
            break
    except Exception:
        pass
    time.sleep(0.5)
if not ws_url:
    raise SystemExit("no chrome page")

ws = websocket.create_connection(ws_url, timeout=180, max_size=None)
_id = 0


def cdp(method, params=None):
    global _id
    _id += 1
    ws.send(json.dumps({"id": _id, "method": method, "params": params or {}}))
    while True:
        m = json.loads(ws.recv())
        if m.get("id") == _id:
            if "error" in m:
                raise RuntimeError(str(m["error"]))
            return m.get("result", {})


def ev(expr):
    r = cdp("Runtime.evaluate", {"expression": expr, "returnByValue": True})
    if "exceptionDetails" in r:
        raise RuntimeError(str(r["exceptionDetails"])[:600])
    return r.get("result", {}).get("value")


cdp("Page.enable")
cdp("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": dsf, "mobile": False})
time.sleep(1.2)
for _ in range(80):
    if ev("window.__READY === true"):
        break
    time.sleep(0.3)
ev("document.fonts && document.fonts.ready")
time.sleep(0.8)

CHECK = r"""
(() => {
  const out = {t: window.__t, wraps: [], over: [], vis: {}};
  const stage = document.querySelector('#stage').getBoundingClientRect();
  // 1) 文字折行/溢出：对主要文本节点比较 scrollHeight/clientHeight 与 scrollWidth
  const sels = ['.h1', '#sub1', '.fnote', '.cap span', '.cap b', '#f6e', '#f6h', '#f6t', '.fcell b', '.fcell .fd',
                '#f6note', '#addr span', '#s7a', '#s7b', '#s7c', '#s7sub', '#s7note', '.endword b', '.endword em'];
  for (const s of sels) {
    document.querySelectorAll(s).forEach(e => {
      if (e.closest('#txtD')) return;                        /* 深色文字层是 #txt 的镜像，不重复计 */
      const cs = getComputedStyle(e);
      let hid = false; for (let n = e; n; n = n.parentElement) { if (parseFloat(getComputedStyle(n).opacity) < 0.05) { hid = true; break; } }
      if (hid) return;
      const lh = parseFloat(cs.lineHeight) || parseFloat(cs.fontSize) * 1.2;
      const txt = (e.textContent || '').trim();
      if (e.scrollWidth > e.clientWidth + 2) out.over.push([s, txt.slice(0, 24), e.scrollWidth, e.clientWidth]);
      /* 换行判断改用布局量（不受 3D 变换后的 bbox 影响）：inline → 行盒数量；block → scrollHeight */
      const isInline = cs.display === 'inline';
      const wrapped = isInline ? (e.getClientRects().length > 1) : (e.scrollHeight > lh * 1.5);
      if (wrapped && !e.closest('#f6') && !e.closest('#addr') && s !== '.h1') out.wraps.push([s, txt.slice(0, 24), isInline ? e.getClientRects().length : Math.round(e.scrollHeight / lh)]);
    });
  }
  // 2) 关键层不透明度
  for (const s of ['#logoOpen', '#h1a', '#h1b', '#card', '#pg', '#pgX', '#pgY', '#lCov', '#lDark', '#f6', '#s7a', '#addr', '#logoEnd', '#c1', '#c2', '#c3', '#c4', '#c5', '#c6', '#c7']) {
    const e = document.querySelector(s);
    if (e) out.vis[s] = +(+getComputedStyle(e).opacity).toFixed(2);
  }
  // 3) v7 应用窗口内部：文字溢出 / 进度区与按钮的文档流先后（不遮盖）
  const app = document.querySelector('#app');
  out.app = { pageW: app.querySelector('#page').scrollWidth, over: [], flow: [] };
  const vis = e => { let n = e; while (n) { if (parseFloat(getComputedStyle(n).opacity) < 0.05) return false; n = n.parentElement; } return true; };
  app.querySelectorAll('.btn, .qchip, .ptxt b, .ptxt span, .title, .mtitle, .lbsz, .lb-dl, .qlabel, .htitle, .qmeta, .hsub').forEach(e => {
    if (!vis(e)) return;
    if (e.scrollWidth > e.clientWidth + 1) out.app.over.push([(e.className || '').slice(0, 22), (e.textContent || '').trim().slice(0, 16), e.scrollWidth, e.clientWidth]);
  });
  const topA = el => { let y = 0, n = el; while (n && n !== app) { y += n.offsetTop; n = n.offsetParent; } return y; };
  app.querySelectorAll('.result').forEach(sec => {
    if (getComputedStyle(sec).display === 'none') return;
    const acts = [...sec.querySelectorAll('.actions')].map(a => topA(a));
    sec.querySelectorAll('.prog').forEach(pg => {
      if (!pg.offsetHeight) return;
      const b = topA(pg) + pg.offsetHeight;
      const nxt = acts.filter(y => y >= b - pg.offsetHeight - 1).sort((x, y) => x - y)[0];
      if (nxt !== undefined && b > nxt + 0.5) out.app.flow.push(['prog', Math.round(b), Math.round(nxt)]);
    });
  });
  // 4) 文字底边 ↔ 窗口顶边 间距（两者同时可见时才量）
  out.gap = {};
  const camOp = parseFloat(getComputedStyle(document.querySelector('#cam')).opacity);
  if (camOp > 0.05) {
    const wt = document.querySelector('#win').getBoundingClientRect().top;
    [['#sub1', 36], ['#hnote', 20], ['#inote', 20], ['#xnote', 28], ['#ynote', 28], ['#c1', 20], ['#c2', 20], ['#c3', 20], ['#c4', 20], ['#c5', 20], ['#c6', 20], ['#c7', 20]].forEach(([s, min]) => {
      const e = document.querySelector(s); if (!e || !vis(e)) return;
      const g = Math.round(wt - e.getBoundingClientRect().bottom);
      out.gap[s] = g;
    });
  }
  // 5) 满幅左右安全边：可见文字/按钮/芯片 rect 距画面左右 ≥24px（转场窗口内不判；垂直出画的不算）
  out.edge = {};
  {
    const T = window.__t || 0;
    const inTrans = (T > 3.50 && T < 4.14) || (T > 19.10 && T < 19.78) || (T > 26.76 && T < 27.42) || (T > 33.20 && T < 33.90);
    if (!inTrans && parseFloat(getComputedStyle(document.querySelector('#cam')).opacity) > 0.98) {
      const vp = document.querySelector('#viewport').getBoundingClientRect(), kk = vp.width / 1080 || 1;
      const eapp = document.querySelector('#app');
      let mL = 999, mR = 999; const bad = [];
      eapp.querySelectorAll('h1,h2,h3,p,span,b,em,button,.qchip,.title,.mtitle,.ptxt,.lbsz,.lb-dl,.htitle,.hsub,.qmeta,.qlabel,.hint,.desc').forEach(e => {
        if (!vis(e)) return;
        const r = e.getBoundingClientRect(); if (r.width < 2 || r.height < 2) return;
        if (r.bottom < 200 || r.top > 1916) return;
        const L = (r.left - vp.left) / kk, R = (vp.right - r.right) / kk;
        if (L < mL) mL = L; if (R < mR) mR = R;
        if (L < 24 || R < 24) bad.push([(e.className || e.tagName).toString().slice(0, 16), (e.textContent || '').trim().slice(0, 10), Math.round(L), Math.round(R)]);
      });
      out.edge = { minL: Math.round(mL), minR: Math.round(mR), bad: bad.slice(0, 6) };
      if (bad.length) out.over.push(['EDGE<24', bad[0][0], bad[0][2], bad[0][3]]);
    }
  }
  return JSON.stringify(out);
})()
"""

for t in times:
    ev(f"setTime({t:.4f})")
    time.sleep(0.14)
    info = ev(CHECK)
    shot = cdp("Page.captureScreenshot", {"format": "jpeg", "quality": 90, "fromSurface": True})
    name = f"t{t:06.2f}.jpg"
    with open(os.path.join(out, name), "wb") as f:
        f.write(base64.b64decode(shot["data"]))
    print(name, info, flush=True)

ws.close()
try:
    subprocess.run(["pkill", "-f", f"remote-debugging-port={PORT}"], timeout=10)
except Exception:
    pass
