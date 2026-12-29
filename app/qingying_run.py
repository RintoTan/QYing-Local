#!/usr/bin/env python3
"""清影 · 启动器（Windows / macOS 通用）

做四件事：
1. 停掉上一次跑着的服务（保证改过 .env 后重启生效）
2. 起解析服务 media-parser（127.0.0.1:8051）
3. 起 H5 薄后端 qingying_web.py（127.0.0.1:8070）
4. 打开浏览器；窗口里按 Ctrl+C（或直接关窗口）就全部停掉

通过 start.bat（Windows）或 python qingying_run.py 运行。
"""
import functools
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

print = functools.partial(print, flush=True)  # 输出重定向到文件时也别憋在缓冲里

BASE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(BASE, "vendor-media-parser")
PY = sys.executable
PARSER_PORT = int(os.environ.get("PARSER_PORT", "8051"))
WEB_PORT = int(os.environ.get("WEB_PORT", "8070"))
IS_WIN = os.name == "nt"


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _pids_on_port(port: int):
    """找出占用端口的进程号（Windows 用 netstat，macOS/Linux 用 lsof）。"""
    pids = set()
    if IS_WIN:
        try:
            out = subprocess.run(
                ["netstat", "-ano"], capture_output=True, text=True, errors="ignore", timeout=15
            ).stdout
        except Exception:
            return pids
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
                if parts[1].endswith(":%d" % port):
                    pids.add(parts[4])
    else:
        try:
            out = subprocess.run(
                ["lsof", "-ti", f":{port}"], capture_output=True, text=True, timeout=15
            ).stdout
            pids = {x.strip() for x in out.split() if x.strip()}
        except Exception:
            pass
    return pids


def kill_port(port: int) -> None:
    if not port_open(port):
        return
    for pid in _pids_on_port(port):
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True, timeout=15)
            else:
                os.kill(int(pid), signal.SIGTERM)
        except Exception:
            pass
    for _ in range(24):
        if not port_open(port):
            return
        time.sleep(0.25)


def wait_http(port: int, path: str, timeout: float = 40.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def main() -> int:
    os.environ.setdefault("PYTHONUTF8", "1")  # Windows 上中文日志/文件名不按 GBK 乱码
    # 被 kill（SIGTERM）时也走正常收尾：停掉两个子服务再退出
    try:
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    except Exception:
        pass
    os.chdir(BASE)

    # v1.26.1：生命周期绑定 —— --parent-pid <pid> 传入启动器（或终端 shell）的 PID；
    # 父进程一旦消失（被强杀/被关终端），本进程立即停掉两个子服务并退出，避免留下孤儿端口。
    parent_pid = 0
    _argv = sys.argv[1:]
    if "--parent-pid" in _argv:
        try:
            parent_pid = int(_argv[_argv.index("--parent-pid") + 1])
        except Exception:
            parent_pid = 0
    _ppid0 = os.getppid()

    def _parent_gone() -> bool:
        if not parent_pid:
            return False
        try:
            if os.getppid() == 1 or os.getppid() != _ppid0:
                return True
        except Exception:
            pass
        if os.getppid() != parent_pid:
            return True
        try:
            os.kill(parent_pid, 0)
            return False
        except OSError:
            return True

    print("清影 · 本地去水印解析")
    print("-" * 44)

    if not os.path.isdir(VENDOR):
        print("找不到 vendor-media-parser 文件夹：请把整个文件夹一起拷过来（不要只拷这个脚本）。")
        return 1

    print("1/3 停掉上一次的服务（如果还在跑）...")
    kill_port(PARSER_PORT)
    kill_port(WEB_PORT)

    env_parser = os.environ.copy()
    env_parser["PYTHONPATH"] = VENDOR + os.pathsep + env_parser.get("PYTHONPATH", "")
    env_parser["API_ONLY"] = "true"
    env_parser["WEB_PORT"] = str(PARSER_PORT)
    env_parser.pop("FLASK_ENV", None)

    print("2/3 启动解析服务（127.0.0.1:%d）..." % PARSER_PORT)
    parser_log = open(os.path.join(BASE, "parser.log"), "ab")
    p_parser = subprocess.Popen(
        [PY, "app.py"],
        cwd=VENDOR,
        env=env_parser,
        stdout=parser_log,
        stderr=subprocess.STDOUT,
    )
    if not wait_http(PARSER_PORT, "/api/health", 45):
        print("解析服务没起来。看一下 parser.log 最后几行（常见原因：8051 被占用 / 依赖没装全）。")
        p_parser.terminate()
        return 1
    print("    解析服务就绪")

    print("3/3 启动页面服务（127.0.0.1:%d）..." % WEB_PORT)
    env_web = os.environ.copy()
    env_web["WEB_PORT"] = str(WEB_PORT)
    web_log = open(os.path.join(BASE, "web.log"), "ab")
    p_web = subprocess.Popen(
        [PY, os.path.join(BASE, "qingying_web.py")],
        cwd=BASE,
        env=env_web,
        stdout=web_log,
        stderr=subprocess.STDOUT,
    )
    if not wait_http(WEB_PORT, "/api/ping", 20):
        print("页面服务没起来。看一下 web.log 最后几行。")
        p_web.terminate()
        p_parser.terminate()
        return 1
    print("    页面服务就绪")

    url = "http://127.0.0.1:%d" % WEB_PORT
    print("-" * 44)
    print("清影已启动：" + url)
    print("浏览器没自动打开的话，把上面这行地址粘到浏览器里。")
    print("按 Ctrl+C 或直接关掉本窗口即停止。")
    if os.environ.get("QINGYING_NO_BROWSER") != "1":
        try:
            webbrowser.open(url)
        except Exception:
            pass

    rc = 0
    try:
        while True:
            time.sleep(0.6)
            if p_web.poll() is not None:
                print("页面服务退出了（看 web.log）。")
                rc = p_web.returncode or 1
                break
            if p_parser.poll() is not None:
                print("解析服务退出了（看 parser.log）。")
                rc = p_parser.returncode or 1
                break
            if _parent_gone():
                print("启动器 / 终端已退出，清影服务随之停止。")
                rc = 0
                break
    except KeyboardInterrupt:
        print("\n收到停止，正在关闭...")
    finally:
        for p in (p_web, p_parser):
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
        for p in (p_web, p_parser):
            try:
                p.wait(timeout=6)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        parser_log.close()
        web_log.close()
        print("已停止。")
    return rc


def kill_dev_supervisor() -> None:
    """--stop 时顺带停掉开发热重载守护进程（app/.qingying-dev.pid），否则它会把子服务又拉起来。"""
    p = os.path.join(BASE, ".qingying-dev.pid")
    try:
        with open(p, encoding="utf-8") as f:
            pid = int(f.read().strip())
    except Exception:
        return
    if pid and pid != os.getpid():
        try:
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=15)
            else:
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    try:
        os.remove(p)
    except OSError:
        pass


if __name__ == "__main__":
    if "--stop" in sys.argv:
        # stop.bat 用：只停服务就退出
        kill_dev_supervisor()
        kill_port(PARSER_PORT)
        kill_port(WEB_PORT)
        print("清影已停止。")
        sys.exit(0)
    sys.exit(main())
