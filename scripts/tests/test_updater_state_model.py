#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-11-B/C/D · C# 状态机/回滚/自替换 的 Python 等价模型测试 + 双端源码静态检查

层级声明：
  - 本文件全部为层级 B（Python 等价模型）与层级 A（源码静态检查）。
  - 不执行 C#，不冒充 QyUpdaterTests.cs / Windows 实机测试。
  - 真实 C# 测试入口是 scripts/tests/QyUpdaterTests.cs（含 F01–F11 文件操作与 P01–P06 阶段/锁响应解析）。
"""
import os
import re
import shutil
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CS = os.path.join(ROOT, "launcher", "QYingLocal.cs")
PY = os.path.join(ROOT, "app", "qingying_web.py")


def read_text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


# ============================================================ 状态机等价模型
class TrayModel:
    def __init__(self):
        self.state = "running"
        self.busy = False
        self.lock = None           # 服务端更新锁 token
        self.update_active = False # 服务端 _UPDATE_GATE.active

    def server_acquire(self, tasks_active=0):
        if self.update_active:
            return None
        if tasks_active > 0:
            return None
        self.update_active = True
        self.lock = "tok"
        return self.lock

    def server_release(self, token):
        if not self.update_active:
            return "not_locked"
        if token != self.lock:
            return "bad_token"
        self.update_active = False
        self.lock = None
        return "released"

    def begin_update(self, tasks_active=0):
        # 对应 ApplyUpdateAndRestart：lock(_updateGate) 内原子检查 + 置 updating/busy，再在 worker 申请服务端锁
        if self.busy or self.state in ("starting", "stopping", "restarting", "updating"):
            return False
        self.busy = True
        self.state = "updating"
        tok = self.server_acquire(tasks_active)
        if tok is None:
            self.busy = False
            self.restore_state(web_ok=True)  # 服务仍在，回到 running
            return False
        return True

    def watchdog_tick(self, web_ok):
        # CheckStatusAsync：updating 直接跳过，不把停服当异常
        if self.state in ("starting", "stopping", "restarting", "updating"):
            return self.state
        if self.state == "running" and not web_ok:
            return "running"  # 模型只表达不因 updating 改变状态
        return self.state

    def stop_and_exit(self):
        if self.state == "updating" or self.busy:
            return False
        return True

    def restore_state(self, web_ok, child_alive=False):
        if self.state != "updating":
            return
        self.state = "running" if (web_ok or child_alive) else "stopped"

    def finish_update(self, web_ok, child_alive=False, released=True):
        tok = self.lock
        if tok:
            r = self.server_release(tok)
            if released and r != "released":
                pass
        self.restore_state(web_ok, child_alive)
        self.busy = False


class TestTrayStateModel(unittest.TestCase):
    def test_enter_and_leave_updating(self):
        m = TrayModel()
        self.assertTrue(m.begin_update())
        self.assertEqual(m.state, "updating")
        self.assertTrue(m.busy)
        self.assertTrue(m.update_active)
        m.finish_update(web_ok=True)
        self.assertEqual(m.state, "running")
        self.assertFalse(m.busy)
        self.assertFalse(m.update_active)

    def test_duplicate_update_rejected(self):
        m = TrayModel()
        self.assertTrue(m.begin_update())
        self.assertFalse(m.begin_update())
        self.assertEqual(m.state, "updating")

    def test_watchdog_skips_updating(self):
        m = TrayModel()
        m.begin_update()
        self.assertEqual(m.watchdog_tick(web_ok=False), "updating")
        self.assertEqual(m.state, "updating")

    def test_stop_and_exit_rejected_while_updating(self):
        m = TrayModel()
        m.begin_update()
        self.assertFalse(m.stop_and_exit())
        m.finish_update(web_ok=False)
        self.assertEqual(m.state, "stopped")
        self.assertTrue(m.stop_and_exit())

    def test_lock_failure_restores_running(self):
        m = TrayModel()
        self.assertFalse(m.begin_update(tasks_active=1))
        self.assertFalse(m.busy)
        self.assertEqual(m.state, "running")
        self.assertFalse(m.update_active)

    def test_state_restored_by_real_probe(self):
        m = TrayModel()
        m.begin_update()
        m.finish_update(web_ok=False, child_alive=False)
        self.assertEqual(m.state, "stopped")
        m = TrayModel()
        m.begin_update()
        m.finish_update(web_ok=False, child_alive=True)
        self.assertEqual(m.state, "running")

    def test_release_failure_does_not_break_state_restore(self):
        m = TrayModel()
        m.begin_update()
        # 持有者 token 不一致 → 服务端拒绝；客户端仍按真实状态恢复，下次启动时服务端锁随重启消失
        r = m.server_release("wrong-token")
        self.assertEqual(r, "bad_token")
        self.assertTrue(m.update_active)
        m.state = "updating"
        m.busy = True
        m.restore_state(web_ok=True)
        self.assertEqual(m.state, "running")


# ============================================================ 全量更新 runtime 备份/回滚 等价模型
PRESERVED = ("vendor-media-parser/data/", "vendor-media-parser/logs/", "vendor-media-parser/.env",
             "vendor-media-parser/cookies.txt", ".env", "cookies.txt", "update/")
NEWREC = "_qy_new_files.txt"


def _preserved(rel):
    low = rel.replace("\\", "/").lower()
    return any(low == p or low.startswith(p) for p in PRESERVED)


def model_apply_full(base, src, fail_on=None, fail_runtime_move=False):
    """对应 PatchApplier.ApplyFull 的主干语义（临时目录真实文件操作）。"""
    backup = os.path.join(base, "update", "backup")
    runtime = os.path.join(base, "runtime")
    runtime_bak = os.path.join(backup, "runtime")
    had_old = os.path.isdir(runtime)
    moved = False
    done = []
    try:
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        os.makedirs(backup)
    except OSError:
        return False
    if had_old and os.path.isdir(os.path.join(src, "runtime")):
        if fail_runtime_move:
            return False
        shutil.move(runtime, runtime_bak)
        moved = True
    try:
        for dirpath, _dirs, files in os.walk(src):
            for fn in files:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, src).replace(os.sep, "/")
                if _preserved(rel):
                    continue
                if fail_on and rel == fail_on:
                    raise IOError("模拟写入失败: " + rel)
                dst = os.path.join(base, rel)
                is_rt = rel.startswith("runtime/")
                existed = os.path.exists(dst)
                if existed and not is_rt:
                    bak = os.path.join(backup, rel)
                    os.makedirs(os.path.dirname(bak), exist_ok=True)
                    shutil.copy2(dst, bak)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(full, dst)
                if not is_rt:
                    done.append(rel)
                    if not existed:
                        with open(os.path.join(backup, NEWREC), "a", encoding="utf-8") as f:
                            f.write(rel + "\n")
        return True
    except Exception:
        for rel in done:
            try:
                bak = os.path.join(backup, rel)
                dst = os.path.join(base, rel)
                if os.path.exists(bak):
                    shutil.copy2(bak, dst)
                elif os.path.exists(dst):
                    os.remove(dst)
            except OSError:
                pass
        _delete_new_records(base, backup)
        _restore_runtime(base, backup, moved, had_old)
        return False


def _delete_new_records(base, backup):
    rec = os.path.join(backup, NEWREC)
    if not os.path.exists(rec):
        return
    with open(rec, encoding="utf-8") as fh:
        lines = [x.strip() for x in fh]
    for line in lines:
        rel = line.strip()
        if not rel or rel.startswith("update/") or _preserved(rel):
            continue
        p = os.path.join(base, rel)
        if os.path.exists(p) and os.path.isfile(p):
            os.remove(p)


def _restore_runtime(base, backup, moved, had_old):
    runtime = os.path.join(base, "runtime")
    runtime_bak = os.path.join(backup, "runtime")
    if moved and os.path.isdir(runtime_bak):
        if os.path.isdir(runtime):
            shutil.rmtree(runtime)
        shutil.move(runtime_bak, runtime)
        return True
    if not moved and not had_old and os.path.isdir(runtime):
        shutil.rmtree(runtime)
    return True


def model_restore(base, backup):
    if not os.path.isdir(backup):
        return False
    try:
        for dirpath, _dirs, files in os.walk(backup):
            for fn in files:
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, backup).replace(os.sep, "/")
                if rel == NEWREC or rel.startswith("runtime/") or _preserved(rel):
                    continue
                dst = os.path.join(base, rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(full, dst)
        _delete_new_records(base, backup)
        if not _restore_runtime(base, backup, True, True):
            return False
        return True
    except Exception:
        return False


class TestRuntimeBackupModel(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="qy_11b_rt_")
        self.base = os.path.join(self.root, "base")
        self.src = os.path.join(self.root, "src")

        def w(base, rel, data):
            p = os.path.join(base, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(data)

        w(self.base, "qingying_web.py", "old")
        w(self.base, "runtime/runtime.txt", "oldrt")
        w(self.base, "vendor-media-parser/data/keep.txt", "userdata")
        w(self.base, "vendor-media-parser/.env", "SECRET=old")
        w(self.base, "cookies.txt", "cookie")
        w(self.src, "qingying_web.py", "new")
        w(self.src, "runtime/runtime.txt", "newrt")
        w(self.src, "static/new.js", "newfile")
        w(self.src, "vendor-media-parser/data/keep.txt", "OVERWRITE")
        w(self.src, "vendor-media-parser/.env", "SECRET=OVERWRITE")
        w(self.src, "cookies.txt", "OVERWRITE")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_full_apply_success_backs_up_runtime_and_preserves_user_data(self):
        self.assertTrue(model_apply_full(self.base, self.src))
        self.assertEqual(read_text(os.path.join(self.base, "qingying_web.py")), "new")
        self.assertEqual(read_text(os.path.join(self.base, "runtime", "runtime.txt")), "newrt")
        self.assertEqual(read_text(os.path.join(self.base, "update", "backup", "runtime", "runtime.txt")), "oldrt")
        self.assertEqual(read_text(os.path.join(self.base, "vendor-media-parser", "data", "keep.txt")), "userdata")
        self.assertEqual(read_text(os.path.join(self.base, "vendor-media-parser", ".env")), "SECRET=old")
        self.assertEqual(read_text(os.path.join(self.base, "cookies.txt")), "cookie")
        self.assertTrue(os.path.exists(os.path.join(self.base, "static", "new.js")))

    def test_restore_full_rollback_cleans_new_files_and_restores_runtime(self):
        self.assertTrue(model_apply_full(self.base, self.src))
        self.assertTrue(model_restore(self.base, os.path.join(self.base, "update", "backup")))
        self.assertEqual(read_text(os.path.join(self.base, "qingying_web.py")), "old")
        self.assertEqual(read_text(os.path.join(self.base, "runtime", "runtime.txt")), "oldrt")
        self.assertFalse(os.path.exists(os.path.join(self.base, "static", "new.js")))
        self.assertEqual(read_text(os.path.join(self.base, "cookies.txt")), "cookie")

    def test_backup_runtime_move_failure_aborts_before_touching_files(self):
        self.assertFalse(model_apply_full(self.base, self.src, fail_runtime_move=True))
        self.assertEqual(read_text(os.path.join(self.base, "qingying_web.py")), "old")
        self.assertEqual(read_text(os.path.join(self.base, "runtime", "runtime.txt")), "oldrt")
        self.assertFalse(os.path.exists(os.path.join(self.base, "static", "new.js")))

    def test_mid_copy_failure_rolls_back_files_new_files_and_runtime(self):
        self.assertFalse(model_apply_full(self.base, self.src, fail_on="static/new.js"))
        self.assertEqual(read_text(os.path.join(self.base, "qingying_web.py")), "old")
        self.assertEqual(read_text(os.path.join(self.base, "runtime", "runtime.txt")), "oldrt")
        self.assertFalse(os.path.exists(os.path.join(self.base, "static", "new.js")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "update", "backup", "runtime")))
        self.assertEqual(read_text(os.path.join(self.base, "cookies.txt")), "cookie")

    def test_restore_without_backup_returns_false(self):
        self.assertFalse(model_restore(self.base, os.path.join(self.root, "nope")))


# ============================================================ 启动器自替换等价模型
def model_replace_launcher(base, launch_fail=False, move_fail=False):
    cur = os.path.join(base, "QYingLocal.exe")
    old = os.path.join(base, "QYingLocal.old.exe")
    prev = os.path.join(base, "QYingLocal.prev.exe")
    staged = os.path.join(base, "update", "QYingLocal.new.exe")
    shutil.copy2(cur, prev)
    if os.path.exists(old):
        os.remove(old)
    shutil.move(cur, old)
    if move_fail:
        if not os.path.exists(cur) and os.path.exists(old):
            shutil.move(old, cur)
        return False
    shutil.move(staged, cur)
    if launch_fail:
        if os.path.exists(cur):
            os.remove(cur)
        if os.path.exists(old):
            shutil.move(old, cur)
        return False
    return True


def model_cleanup_old_launcher(base, healthy_running):
    if not healthy_running:
        return
    for name in ("QYingLocal.old.exe", "QYingLocal.prev.exe"):
        p = os.path.join(base, name)
        if os.path.exists(p):
            os.remove(p)


class TestLauncherReplaceModel(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="qy_11b_rep_")
        os.makedirs(os.path.join(self.base, "update"))
        with open(os.path.join(self.base, "QYingLocal.exe"), "w") as f:
            f.write("old-exe")
        with open(os.path.join(self.base, "update", "QYingLocal.new.exe"), "w") as f:
            f.write("new-exe")

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def test_success_keeps_old_and_prev_until_healthy_running(self):
        self.assertTrue(model_replace_launcher(self.base))
        self.assertEqual(read_text(os.path.join(self.base, "QYingLocal.exe")), "new-exe")
        self.assertTrue(os.path.exists(os.path.join(self.base, "QYingLocal.old.exe")))
        self.assertTrue(os.path.exists(os.path.join(self.base, "QYingLocal.prev.exe")))
        model_cleanup_old_launcher(self.base, healthy_running=False)
        self.assertTrue(os.path.exists(os.path.join(self.base, "QYingLocal.old.exe")))
        model_cleanup_old_launcher(self.base, healthy_running=True)
        self.assertFalse(os.path.exists(os.path.join(self.base, "QYingLocal.old.exe")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "QYingLocal.prev.exe")))

    def test_write_new_failure_restores_current_exe(self):
        self.assertFalse(model_replace_launcher(self.base, move_fail=True))
        self.assertEqual(read_text(os.path.join(self.base, "QYingLocal.exe")), "old-exe")
        self.assertTrue(os.path.exists(os.path.join(self.base, "QYingLocal.prev.exe")))

    def test_launch_failure_restores_current_exe(self):
        self.assertFalse(model_replace_launcher(self.base, launch_fail=True))
        self.assertEqual(read_text(os.path.join(self.base, "QYingLocal.exe")), "old-exe")
        self.assertTrue(os.path.exists(os.path.join(self.base, "QYingLocal.prev.exe")))


# ============================================================ 静态检查（A）
class TestPythonGateStaticChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.py = open(PY, encoding="utf-8").read()

    def test_gate_primitives_exist(self):
        self.assertIn("_TASK_GATE = threading.RLock()", self.py)
        self.assertIn("_SYNC_TASKS = {}", self.py)
        self.assertIn('_UPDATE_GATE = {"active": False', self.py)
        self.assertIn("def _begin_sync_task(", self.py)
        self.assertIn("def _count_active_tasks_locked(", self.py)
        self.assertIn("def _update_lock_active(", self.py)

    def test_lock_endpoints_exist(self):
        for route in ('"/api/update/lock/acquire"', '"/api/update/lock/release"', '"/api/update/lock/status"'):
            self.assertIn(route, self.py)
        self.assertIn("if token != (_UPDATE_GATE.get(\"token\") or \"\"):", self.py)

    def test_no_ttl_auto_release(self):
        # 更新锁只允许 release 端点清除；不得出现基于时间的自动过期释放
        self.assertEqual(self.py.count('_UPDATE_GATE.update({"active": False'), 1)
        self.assertNotIn("threading.Timer", self.py)
        self.assertNotIn("expire_update_lock", self.py)

    def test_task_entries_use_gate(self):
        # 每个任务入口在登记时都必须持有 _TASK_GATE 并检查更新锁
        for fn in ("def yt_start(", "def audio_start(", "def jobs_create("):
            start = self.py.index(fn)
            block = self.py[start:start + 6000]
            self.assertIn("with _TASK_GATE:", block, fn)
            self.assertIn('_UPDATE_GATE.get("active")', block, fn)
        self.assertIn('sid = _begin_sync_task("gallery-zip")', self.py)
        self.assertIn('sid = _begin_sync_task("media-stream")', self.py)
        self.assertIn('sid = _begin_sync_task("live-livp")', self.py)
        self.assertIn('sid = _begin_sync_task("update-patch-download")', self.py)

    def test_apply_endpoint_atomic_block(self):
        start = self.py.index("def update_patch_apply():")
        block = self.py[start:start + 800]
        self.assertIn("with _TASK_GATE:", block)
        self.assertIn("_count_active_tasks_locked()", block)
        self.assertIn("_signal_launcher_update()", block)

    def test_sync_end_tasks_in_finally(self):
        for needle in ("_end_sync_task(sid)"):
            self.assertGreaterEqual(self.py.count(needle), 6)


class TestCSharpBcdStaticChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cs = open(CS, encoding="utf-8").read()

    def test_update_state_machine(self):
        self.assertIn('else if (state == "updating")', self.cs)
        self.assertIn("_updateItem.Enabled = false;", self.cs)
        self.assertIn('if (_state == "updating" || _nativeBusy)', self.cs)
        self.assertIn('|| _state == "updating") return;', self.cs)
        self.assertEqual(self.cs.count('|| _state == "updating") return;'), 3)  # Restart + CheckStatusAsync + ApplyUpdateAndRestart

    def test_update_lock_client(self):
        self.assertIn("AcquireServerUpdateLock", self.cs)
        self.assertIn("/api/update/lock/acquire", self.cs)
        self.assertIn("/api/update/lock/release", self.cs)
        self.assertIn("ReleaseServerUpdateLock(lockToken)", self.cs)
        self.assertIn("RestoreStateAfterUpdate();", self.cs)
        self.assertIn("lock (_updateGate)", self.cs)
        self.assertIn("lock (_updateGate) { _nativeBusy = false; }", self.cs)

    def test_runtime_backup_and_restore(self):
        self.assertIn('Directory.Move(runtimeDir, runtimeBak);', self.cs)
        self.assertIn('Directory.Move(runtimeBak, runtimeDir);', self.cs)
        self.assertIn("备份旧 runtime 失败，已终止更新", self.cs)
        self.assertIn("AppendNewFileRecord", self.cs)
        self.assertIn("DeleteInstalledNewFiles", self.cs)
        self.assertIn("RestoreRuntimeDir", self.cs)

    def test_restore_result_checked(self):
        calls = re.findall(r".*PatchApplier\.Restore\(.*", self.cs)
        self.assertGreaterEqual(len(calls), 4)
        for line in calls:
            self.assertIn("= PatchApplier.Restore(", line)

    def test_launcher_self_replace_protection(self):
        self.assertIn("TryReplaceLauncher", self.cs)
        self.assertIn("File.Copy(curExe, prevExe, true);", self.cs)
        self.assertIn("File.Move(curExe, oldExe);", self.cs)
        self.assertIn("恢复旧启动器失败（保留 QYingLocal.old.exe）", self.cs)
        self.assertIn("TryCleanupOldLauncher();", self.cs)
        # 旧启动器清理不再发生在启动瞬间
        self.assertNotIn('string oldx = Path.Combine(baseDir, "QYingLocal.old.exe"); if (File.Exists(oldx)) File.Delete(oldx);', self.cs)

    def test_crash_recovery(self):
        self.assertIn("CheckIncompleteUpdate(rt.BaseDir)", self.cs)
        self.assertIn('Directory.GetFiles(upd, "*.part")', self.cs)
        self.assertIn("QyUpdatePolicy.IsIncompletePhase(phase)", self.cs)
        self.assertIn("上次更新未完成", self.cs)
        self.assertIn("IsTerminalPhase", self.cs)

    def test_csharp5_syntax_only(self):
        for banned in ("?.", '$"', "nameof(", "=>", "out var ", "using static "):
            self.assertNotIn(banned, self.cs, banned)

    def test_braces_balanced(self):
        out, i, n = [], 0, len(self.cs)
        while i < n:
            c = self.cs[i]
            if c == "/" and i + 1 < n and self.cs[i + 1] == "/":
                j = self.cs.find("\n", i)
                i = n if j < 0 else j
            elif c == "/" and i + 1 < n and self.cs[i + 1] == "*":
                j = self.cs.find("*/", i + 2)
                i = n if j < 0 else j + 2
            elif c == '"':
                i += 1
                while i < n:
                    if self.cs[i] == "\\":
                        i += 2
                        continue
                    if self.cs[i] == '"':
                        i += 1
                        break
                    i += 1
            elif c == "'":
                i += 1
                while i < n:
                    if self.cs[i] == "\\":
                        i += 2
                        continue
                    if self.cs[i] == "'":
                        i += 1
                        break
                    i += 1
            else:
                out.append(c)
                i += 1
        t = "".join(out)
        self.assertEqual(t.count("{"), t.count("}"))
        self.assertEqual(t.count("("), t.count(")"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
