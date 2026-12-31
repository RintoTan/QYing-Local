import json, os, sys, uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
PORT = int(os.environ.get("QYING_WEB_PORT", "8070"))
BASE = os.path.dirname(os.path.abspath(__file__))
STATE = {"active": False, "token": ""}
def ver():
    for line in open(os.path.join(BASE, "qingying_web.py"), encoding="utf-8"):
        if line.startswith("VERSION = "):
            return line.split("=",1)[1].strip().strip('"')
    return "?"
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/api/ping"): return self._send(200, {"ok": True, "version": ver(), "date": "2027-01-01"})
        return self._send(404, {"ok": False})
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0); body = {}
        if n:
            try: body = json.loads(self.rfile.read(n).decode())
            except Exception: body = {}
        if self.path.startswith("/api/update/lock/acquire"):
            if STATE["active"]: return self._send(409, {"ok": False, "error": "更新已在进行中"})
            STATE.update(active=True, token=uuid.uuid4().hex)
            open(os.path.join(BASE, "gate.log"), "a").write("acquire %s\n" % body.get("owner"))
            return self._send(200, {"ok": True, "token": STATE["token"]})
        if self.path.startswith("/api/update/lock/release"):
            ok = STATE["active"] and body.get("token") == STATE["token"]
            STATE.update(active=False, token="")
            open(os.path.join(BASE, "gate.log"), "a").write("release %s\n" % ok)
            return self._send(200 if ok else 403, {"ok": ok, "released": ok})
        return self._send(404, {"ok": False})
HTTPServer(("127.0.0.1", PORT), H).serve_forever()
