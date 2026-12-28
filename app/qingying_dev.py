#!/usr/bin/env python3
"""清影 · 开发热重载启动器（只用于源码开发，不随 Windows 发布包分发）

和 qingying_run.py 一样负责「停旧服务 → 起解析服务 8051 → 起页面服务 8070 → 开浏览器」，
在此之上多了开发期的热重载：

  1. 改 app/qingying_web.py（或 app 下其它后端 .py）→ 自动重启页面服务，浏览器自动刷新；
  2. 改 app/static/index.html → 不重启服务，已打开的页面自动刷新（样式/脚本/模板全部生效）；
  3. 改 app/vendor-media-parser 下的解析器源码 → 自动重启解析服务（8051）；
  4. 后端改出语法错误时进程会退出，页面右下角提示「服务重启中 · 等待恢复…」，修好保存即自动恢复。

页面端的热重载探针由 qingying_web.py 在 QINGYING_DEV=1 时注入，发布包和普通启动（qingying_run.py）完全没有这段逻辑。
停止：Ctrl+C，或 stop.bat / `qingying_run.py --stop`（会连同本进程一起结束）。
"""
import functools
import os
import signal
import subprocess
import sys
import time
import webbrowser

import qingying_run as qr

print = functools.partial(print, flush=True)  # 输出重定向到文件时也别憋在缓冲里

BASE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(BASE, "vendor-media-parser")
PY = sys.executable
PARSER_PORT = int(os.environ.get("PARSER_PORT", "8051"))
WEB_PORT = int(os.environ.get("WEB_PORT", "8070"))
IS_WIN = os.name == "nt"
PID_FILE = os.path.join(BASE, ".qingying-dev.pid")
DEBOUNCE = 0.30          # 文件保存后等 300ms 再重启，避免编辑器分多次写入时半截重启
POLL_INTERVAL = 0.30
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "data", "logs", "tests", "node_modules", "cache"}
RESTART_WEB_TIMEOUT = 12
RESTART_PARSER_TIMEOUT = 20


def log(msg: str) -> None:
    print(time.strftime("[%H:%M:%S] ") + msg)


def _kill_pid_tree(pid: int) -> None:
    if not pid or pid == os.getpid():
        return
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=15)
        else:
            os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def _kill_old_dev() -> None:
    """双击 start.bat 重开时，把上一次的热重载守护进程一起送走，避免两个守护互相重启。"""
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            pid = int(f.read().strip())
    except Exception:
        return
    _kill_pid_tree(pid)
    try:
        os.remove(PID_FILE)
    except OSError:
        pass


def _write_pid() -> None:
    try:
        with open(PID_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass


def _remove_pid() -> None:
    try:
        with open(PID_FILE, encoding="utf-8") as f:
            if f.read().strip() == str(os.getpid()):
                os.remove(PID_FILE)
    except Exception:
        pass


def _snapshot(root: str, top_level_only: bool = False):
    """收集需要监视的文件的 (相对路径, mtime_ns, size)，按路径排序。"""
    items = []
    root = os.path.abspath(root)
    if top_level_only:
        try:
            names = os.listdir(root)
        except OSError:
            return ()
        for fn in names:
            p = os.path.join(root, fn)
            if not os.path.isfile(p):
                continue
            if not fn.endswith(".py"):
                continue
            if fn in ("qingying_run.py", "qingying_dev.py"):
                continue
            try:
                st = os.stat(p)
                items.append((fn, st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        return tuple(sorted(items))
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            if not (fn.endswith((".py", ".json", ".html")) or fn == ".env"):
                continue
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
                items.append((os.path.relpath(p, root), st.st_mtime_ns, st.st_size))
            except OSError:
                pass
    return tuple(sorted(items))


def _start_parser():
    env = os.environ.copy()
    env["PYTHONPATH"] = VENDOR + os.pathsep + env.get("PYTHONPATH", "")
    env["API_ONLY"] = "true"
    env["WEB_PORT"] = str(PARSER_PORT)
    env.pop("FLASK_ENV", None)
    lf = open(os.path.join(BASE, "parser.log"), "ab")
    p = subprocess.Popen([PY, "app.py"], cwd=VENDOR, env=env, stdout=lf, stderr=subprocess.STDOUT)
    return p, lf


def _start_web():
    env = os.environ.copy()
    env["WEB_PORT"] = str(WEB_PORT)
    env["QINGYING_DEV"] = "1"
    lf = open(os.path.join(BASE, "web.log"), "ab")
    p = subprocess.Popen([PY, os.path.join(BASE, "qingying_web.py")], cwd=BASE, env=env,
                         stdout=lf, stderr=subprocess.STDOUT)
    return p, lf


def _stop_child(p, lf) -> None:
    if p is not None and p.poll() is None:
        _kill_pid_tree(p.pid)
        try:
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
    if lf is not None:
        try:
            lf.close()
        except Exception:
            pass


def main() -> int:
    os.environ.setdefault("PYTHONUTF8", "1")
    try:
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    except Exception:
        pass
    os.chdir(BASE)
    log("清影 · 开发模式（热重载）")
    log("-" * 52)
    if not os.path.isdir(VENDOR):
        log("找不到 vendor-media-parser 文件夹：请把整个文件夹一起拷过来。")
        return 1

    _kill_old_dev()
    log("1/3 停掉上一次的服务（如果还在跑）...")
    qr.kill_port(PARSER_PORT)
    qr.kill_port(WEB_PORT)
    _write_pid()

    p_parser = p_web = None
    lf_parser = lf_web = None
    rc = 0
    try:
        log("2/3 启动解析服务（127.0.0.1:%d）..." % PARSER_PORT)
        p_parser, lf_parser = _start_parser()
        if not qr.wait_http(PARSER_PORT, "/api/health", 45):
            log("解析服务没起来，看一下 parser.log 最后几行（常见原因：8051 被占用 / 依赖没装全）。")
            return 1
        log("    解析服务就绪")

        log("3/3 启动页面服务（127.0.0.1:%d）..." % WEB_PORT)
        p_web, lf_web = _start_web()
        if not qr.wait_http(WEB_PORT, "/api/ping", 20):
            log("页面服务没起来，看一下 web.log 最后几行。")
            return 1
        log("    页面服务就绪")
        log("-" * 52)
        log("清影已启动（开发热重载）：http://127.0.0.1:%d" % WEB_PORT)
        log("  · 保存 app/qingying_web.py 等后端代码 → 自动重启页面服务并刷新浏览器")
        log("  · 保存 app/static/index.html → 浏览器自动刷新（不重启服务）")
        log("  · 保存 app/vendor-media-parser 下源码 → 自动重启解析服务")
        log("按 Ctrl+C 或关掉本窗口即停止（也可双击 stop.bat）。")
        if os.environ.get("QINGYING_NO_BROWSER") != "1":
            try:
                webbrowser.open("http://127.0.0.1:%d" % WEB_PORT)
            except Exception:
                pass

        web_sig = _snapshot(BASE, top_level_only=True)
        parser_sig = _snapshot(VENDOR)
        web_cand, parser_cand = web_sig, parser_sig
        web_cand_at = parser_cand_at = time.time()
        dead_noticed = set()

        while True:
            time.sleep(POLL_INTERVAL)
            now = time.time()

            # 子进程意外退出（多数是刚改出语法错误）：只提示，不自动重启；等文件保存触发重启
            for name, p in (("页面服务", p_web), ("解析服务", p_parser)):
                if p is not None and p.poll() is not None and name not in dead_noticed:
                    dead_noticed.add(name)
                    log("！%s已退出（退出码 %s），看一下 %s 的最后几行；修好并保存文件后会自动重启。"
                        % (name, p.returncode, "web.log" if name == "页面服务" else "parser.log"))
                if p is not None and p.poll() is None:
                    dead_noticed.discard(name)

            # 后端 Python 代码变更 → 重启页面服务
            s = _snapshot(BASE, top_level_only=True)
            if s != web_sig:
                if s != web_cand:
                    web_cand, web_cand_at = s, now
                elif now - web_cand_at >= DEBOUNCE:
                    log("检测到页面后端代码变更 → 重启页面服务（127.0.0.1:%d）..." % WEB_PORT)
                    _stop_child(p_web, lf_web)
                    p_web, lf_web = _start_web()
                    if qr.wait_http(WEB_PORT, "/api/ping", RESTART_WEB_TIMEOUT):
                        web_sig = s
                        log("    页面服务已重启，浏览器会自动刷新")
                    else:
                        web_sig = s
                        log("    页面服务没起来（多半是语法错误），看 web.log；修好保存后会再次重启")
            else:
                web_cand = web_sig

            # 解析器源码变更 → 重启解析服务
            s = _snapshot(VENDOR)
            if s != parser_sig:
                if s != parser_cand:
                    parser_cand, parser_cand_at = s, now
                elif now - parser_cand_at >= DEBOUNCE:
                    log("检测到解析服务源码变更 → 重启解析服务（127.0.0.1:%d）..." % PARSER_PORT)
                    _stop_child(p_parser, lf_parser)
                    p_parser, lf_parser = _start_parser()
                    if qr.wait_http(PARSER_PORT, "/api/health", RESTART_PARSER_TIMEOUT):
                        log("    解析服务已重启")
                    else:
                        log("    解析服务没起来（多半是语法错误），看 parser.log；修好保存后会再次重启")
                    parser_sig = s
            else:
                parser_cand = parser_sig
    except KeyboardInterrupt:
        log("收到停止，正在关闭...")
    finally:
        for p, lf in ((p_web, lf_web), (p_parser, lf_parser)):
            _stop_child(p, lf)
        _remove_pid()
        log("已停止。")
    return rc


if __name__ == "__main__":
    sys.exit(main())
