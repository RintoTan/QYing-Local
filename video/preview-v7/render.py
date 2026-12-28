#!/usr/bin/env python3
"""把 index.html 的每一帧用无头 Chrome 渲染出来（3840x2160，60fps 逐帧截图，CDP 驱动）。

用法: python3 render.py [起始帧] [结束帧]
输出: frames/f00000.jpg ...
依赖: websocket-client（已装在 /tmp/pyws）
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
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PORT = 9376
W, H, FPS, DUR, DSF = 1080, 1920, 60, 42.9, 2
TOTAL = int(round(FPS * DUR))
FRAMES = os.path.join(HERE, "frames")
os.makedirs(FRAMES, exist_ok=True)

start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
end = int(sys.argv[2]) if len(sys.argv) > 2 else TOTAL

prof = "/tmp/qy_chrome_prof_v6"
subprocess.Popen(
    [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={prof}",
     "--hide-scrollbars", "--force-device-scale-factor=2", "--window-size=1080,1920",
     "--allow-file-access-from-files", "--disable-extensions", "--no-first-run",
     "--disable-features=Translate", f"file://{HERE}/index.html?render=1#t=0"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)

ws_url = None
for _ in range(60):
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


cdp("Page.enable")
cdp("Emulation.setDeviceMetricsOverride", {"width": W, "height": H, "deviceScaleFactor": DSF, "mobile": False})
cdp("Runtime.evaluate", {"expression": "document.fonts && document.fonts.ready"})
time.sleep(0.8)

t0 = time.time()
for i in range(start, end):
    t = i / FPS
    cdp("Runtime.evaluate", {"expression": f"setTime({t:.5f})"})
    shot = cdp("Page.captureScreenshot", {"format": "jpeg", "quality": 95, "fromSurface": True})
    with open(os.path.join(FRAMES, f"f{i:05d}.jpg"), "wb") as f:
        f.write(base64.b64decode(shot["data"]))
    if i % 180 == 0:
        el = time.time() - t0
        print(f"frame {i}/{end}  t={t:.2f}s  已用 {el:.0f}s  ({el / max(1, i - start + 1):.2f} s/帧)", flush=True)

print(f"完成 {start}..{end}，用时 {time.time() - t0:.0f}s", flush=True)
ws.close()
try:
    subprocess.run(["pkill", "-f", f"remote-debugging-port={PORT}"], timeout=10)
except Exception:
    pass
