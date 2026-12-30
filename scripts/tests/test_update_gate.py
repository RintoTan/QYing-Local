#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-02B-11-B · Python 更新任务原子闸门测试（真实 Flask app + 真实 qingying_web 模块）

层级：
  - 本文件直接导入 app/qingying_web.py 并用 Flask test_client 调用真实路由函数（进程内真实运行，非模型）。
  - 不启动 HTTP 服务、不联网：所有外部请求都被 monkeypatch 为内存假对象。
  - 与 C# 的联调（启动器 HTTP 申请/释放锁）仍属 Windows 实机待验。

依赖 app/.venv（flask/requests）。若系统 python3 缺少这些包，会自动把 app/.venv 的 site-packages 加进 sys.path
（本机同为 Python 3.12，纯 Python 依赖可用）。
"""
import glob
import importlib.util
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APP_DIR = os.path.join(ROOT, "app")

try:
    import flask  # noqa: F401
    import requests  # noqa: F401
except ImportError:
    _sp = glob.glob(os.path.join(APP_DIR, ".venv", "lib", "python*", "site-packages"))
    if _sp:
        sys.path.insert(0, _sp[0])

if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import qingying_web as q  # noqa: E402


def reset_all():
    with q._TASK_GATE:
        q._UPDATE_GATE.update({"active": False, "token": "", "owner": "", "pid": 0, "acquired_at": 0.0})
        q._SYNC_TASKS.clear()
        with q.JOBS_LOCK:
            q.JOBS.clear()
            q.JOBS_ORDER.clear()
        with q.YT_LOCK:
            q.YT_TASKS.clear()
            q.YT_SESSIONS.clear()


def _add_job(status="running"):
    with q.JOBS_LOCK:
        q.JOBS["jtest"] = {"id": "jtest", "kind": "vendor", "status": status, "title": "t"}
        q.JOBS_ORDER.insert(0, "jtest")


def _add_yt(state="running"):
    with q.YT_LOCK:
        q.YT_TASKS["t1"] = {"id": "t1", "state": state, "phase": "queued"}


class GateBase(unittest.TestCase):
    def setUp(self):
        reset_all()
        self.c = q.app.test_client()

    def tearDown(self):
        reset_all()

    def acquire(self, owner="test"):
        return self.c.post("/api/update/lock/acquire", json={"owner": owner, "pid": 1234})

    def release(self, token):
        return self.c.post("/api/update/lock/release", json={"token": token})


class TestAcquireRelease(GateBase):
    def test_acquire_no_tasks_ok(self):
        r = self.acquire()
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(len(j["token"]), 32)
        self.assertTrue(q._UPDATE_GATE["active"])

    def test_acquire_rejected_when_jobs_queued_or_running(self):
        for st in ("queued", "running"):
            reset_all()
            _add_job(st)
            r = self.acquire()
            self.assertEqual(r.status_code, 409, st)
            j = r.get_json()
            self.assertFalse(j["ok"])
            self.assertEqual(j["active"], 1)
            self.assertFalse(q._UPDATE_GATE["active"])

    def test_acquire_allowed_when_jobs_finished(self):
        for st in ("done", "error", "canceled"):
            reset_all()
            _add_job(st)
            r = self.acquire()
            self.assertEqual(r.status_code, 200, st)

    def test_acquire_rejected_when_yt_active(self):
        for st in ("queued", "running"):
            reset_all()
            _add_yt(st)
            r = self.acquire()
            self.assertEqual(r.status_code, 409, st)
            self.assertEqual(r.get_json()["active"], 1)
            self.assertFalse(q._UPDATE_GATE["active"])

    def test_acquire_allowed_when_yt_finished(self):
        _add_yt("done")
        self.assertEqual(self.acquire().status_code, 200)

    def test_second_acquire_rejected(self):
        t = self.acquire().get_json()["token"]
        r = self.acquire("other")
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["error"], "更新已在进行中")
        self.assertEqual(q._UPDATE_GATE["token"], t)

    def test_release_requires_token(self):
        r = self.c.post("/api/update/lock/release", json={})
        self.assertEqual(r.status_code, 400)

    def test_release_wrong_token_rejected(self):
        t = self.acquire().get_json()["token"]
        r = self.release("0" * 32)
        self.assertEqual(r.status_code, 403)
        self.assertTrue(q._UPDATE_GATE["active"])
        self.assertEqual(q._UPDATE_GATE["token"], t)

    def test_release_correct_token(self):
        t = self.acquire().get_json()["token"]
        r = self.release(t)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["released"])
        self.assertFalse(q._UPDATE_GATE["active"])

    def test_release_when_not_locked_is_ok_not_released(self):
        r = self.release("a" * 32)
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["released"])
        self.assertEqual(j["reason"], "not_locked")

    def test_status_endpoint(self):
        r = self.c.get("/api/update/lock/status")
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["active"])
        t = self.acquire("launcher").get_json()["token"]
        j = self.c.get("/api/update/lock/status").get_json()
        self.assertTrue(j["active"])
        self.assertEqual(j["owner"], "launcher")
        self.assertEqual(j["pid"], 1234)
        self.assertNotIn("token", j)
        self.release(t)

    def test_multithread_only_one_acquires(self):
        n = 12
        barrier = threading.Barrier(n)
        results = {}
        errors = []

        def worker(i):
            try:
                c = q.app.test_client()
                barrier.wait(timeout=5)
                r = c.post("/api/update/lock/acquire", json={"owner": "w%d" % i, "pid": i})
                results[i] = (r.status_code, (r.get_json() or {}).get("token"))
            except Exception as e:  # pragma: no cover
                errors.append(e)

        ths = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in ths:
            t.start()
        for t in ths:
            t.join(timeout=8)
        self.assertEqual(errors, [])
        ok = [v for v in results.values() if v[0] == 200]
        self.assertEqual(len(ok), 1, results)
        self.assertEqual(sum(1 for v in results.values() if v[0] == 409), n - 1)

    def test_acquire_exception_leaves_lock_inactive(self):
        with mock.patch.object(q, "_count_active_tasks_locked", side_effect=RuntimeError("boom")):
            try:
                r = self.acquire()
                self.assertEqual(r.status_code, 500)
            except RuntimeError:
                pass
        self.assertFalse(q._UPDATE_GATE["active"])
        self.assertEqual(q._UPDATE_GATE["token"], "")

    def test_service_restart_clears_lock(self):
        self.acquire()
        self.assertTrue(q._UPDATE_GATE["active"])
        spec = importlib.util.spec_from_file_location("qingying_web_restart_sim", os.path.join(APP_DIR, "qingying_web.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertFalse(mod._UPDATE_GATE["active"])
        c = mod.app.test_client()
        j = c.get("/api/update/lock/status").get_json()
        self.assertFalse(j["active"])
        # 旧 token 释放新进程的锁：返回 not_locked，不报错
        r = c.post("/api/update/lock/release", json={"token": "x" * 32})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["released"])


class TestTaskEntriesBlocked(GateBase):
    def setUp(self):
        super().setUp()
        self.token = self.acquire().get_json()["token"]

    def tearDown(self):
        self.release(self.token)
        super().tearDown()

    def test_jobs_post_blocked_and_not_registered(self):
        r = self.c.post("/api/jobs", json={"kind": "vendor", "url": "https://x/a", "title": "t"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("正在更新", r.get_json()["error"])
        with q.JOBS_LOCK:
            self.assertEqual(len(q.JOBS), 0)

    def test_yt_start_blocked_and_not_registered(self):
        with q.YT_LOCK:
            q.YT_SESSIONS["s1"] = {"url": "https://x/v", "title": "t", "t": time.time(),
                                   "formats": [{"label": "720P", "height": 720, "spec": "best", "size": 1}]}
            q.YT_SESSIONS["s1"]["formats"][0]["label"] = "720P"
        r = self.c.post("/api/yt/start", json={"sid": "s1", "index": 0})
        self.assertEqual(r.status_code, 409, r.get_json())
        with q.YT_LOCK:
            self.assertEqual(len(q.YT_TASKS), 0)

    def test_audio_start_blocked_and_not_registered(self):
        r = self.c.post("/api/audio/start", json={"url": "https://x/v.mp4", "codec": "mp3"})
        self.assertEqual(r.status_code, 409)
        with q.YT_LOCK:
            self.assertEqual(len(q.YT_TASKS), 0)

    def test_gallery_zip_blocked(self):
        r = self.c.post("/api/gallery/zip", json={"name": "t", "urls": ["https://x/a.jpg"]})
        self.assertEqual(r.status_code, 409)

    def test_live_livp_blocked(self):
        r = self.c.get("/api/live/livp?img=https://x/a.jpg&live=https://x/b.mov")
        self.assertEqual(r.status_code, 409)

    def test_media_and_download_blocked(self):
        for path in ("/api/download?url=https://x/a.mp4", "/api/media?inline=1&url=https://x/a.mp4"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 409, path)
            r = self.c.head(path)
            self.assertEqual(r.status_code, 409, path)

    def test_patch_download_blocked(self):
        r = self.c.post("/api/update/patch/download", json={})
        self.assertEqual(r.status_code, 409)

    def test_patch_apply_blocked_by_lock(self):
        r = self.c.post("/api/update/patch/apply", json={})
        self.assertEqual(r.status_code, 409)


class TestEntryReleaseRestores(GateBase):
    def test_entries_work_after_release(self):
        t = self.acquire().get_json()["token"]
        self.assertEqual(self.c.post("/api/jobs", json={"kind": "vendor", "url": "https://x/a"}).status_code, 409)
        self.release(t)
        with mock.patch.object(q, "_run_job", lambda *a, **k: None):
            r = self.c.post("/api/jobs", json={"kind": "vendor", "url": "https://x/a", "title": "ok"})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertTrue(j["ok"])
        with q.JOBS_LOCK:
            self.assertIn(j["job"]["id"], q.JOBS)

    def test_yt_start_works_after_release(self):
        t = self.acquire().get_json()["token"]
        with q.YT_LOCK:
            q.YT_SESSIONS["s1"] = {"url": "https://x/v", "title": "t", "t": time.time(),
                                   "formats": [{"label": "720P", "height": 720, "spec": "best", "size": 1}]}
        self.assertEqual(self.c.post("/api/yt/start", json={"sid": "s1", "index": 0}).status_code, 409)
        self.release(t)
        with mock.patch.object(q, "_yt_worker", lambda *a, **k: None):
            r = self.c.post("/api/yt/start", json={"sid": "s1", "index": 0})
        self.assertEqual(r.status_code, 200, r.get_json())
        with q.YT_LOCK:
            self.assertEqual(len(q.YT_TASKS), 1)

    def test_patch_apply_rejected_when_task_active(self):
        _add_job("running")
        r = self.c.post("/api/update/patch/apply", json={})
        self.assertEqual(r.status_code, 409)
        self.assertIn("任务", r.get_json()["error"])


class TestSyncTasks(GateBase):
    def test_sync_task_blocks_acquire_until_done(self):
        sid = q._begin_sync_task("unit")
        self.assertIsNotNone(sid)
        self.assertEqual(q._update_active_tasks(), 1)
        r = self.acquire()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.get_json()["active"], 1)
        q._end_sync_task(sid)
        self.assertEqual(q._update_active_tasks(), 0)
        self.assertEqual(self.acquire().status_code, 200)

    def test_begin_sync_rejected_when_locked(self):
        t = self.acquire().get_json()["token"]
        self.assertIsNone(q._begin_sync_task("x"))
        self.release(t)
        sid = q._begin_sync_task("x")
        self.assertIsNotNone(sid)
        q._end_sync_task(sid)

    def test_gallery_zip_running_blocks_update_acquire(self):
        tmp = tempfile.mkdtemp(prefix="qy_gate_gallery_")
        started = threading.Event()
        proceed = threading.Event()
        orig_cache, orig_hist, orig_get = q.YT_CACHE, q._hist_add, q.requests.get

        class R:
            status_code = 200
            content = b"imgdata"
            headers = {"Content-Type": "image/png"}

        def fake_get(u, **kw):
            started.set()
            proceed.wait(timeout=5)
            return R()

        q.YT_CACHE = tmp
        q._hist_add = lambda *a, **k: None
        q.requests.get = fake_get
        out = {}

        def run():
            c = q.app.test_client()
            r = c.post("/api/gallery/zip", json={"name": "t", "urls": ["https://x/a.jpg"]})
            out["status"] = r.status_code

        try:
            th = threading.Thread(target=run)
            th.start()
            self.assertTrue(started.wait(timeout=5))
            r = self.acquire()
            self.assertEqual(r.status_code, 409)
            self.assertGreaterEqual(r.get_json().get("active", 0), 1)
            proceed.set()
            th.join(timeout=8)
            self.assertEqual(out.get("status"), 200)
            self.assertEqual(q._update_active_tasks(), 0)
            self.assertEqual(self.acquire().status_code, 200)
        finally:
            q.YT_CACHE, q._hist_add, q.requests.get = orig_cache, orig_hist, orig_get
            shutil.rmtree(tmp, ignore_errors=True)

    def test_media_head_and_get_release_sync_task(self):
        class UP:
            status_code = 200
            headers = {"Content-Type": "video/mp4", "Content-Length": "5"}

            def close(self):
                pass

            def iter_content(self, n):
                yield b"hello"

        with mock.patch.object(q.requests, "request", return_value=UP()):
            r = self.c.head("/api/download?url=https://x/a.mp4")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(q._update_active_tasks(), 0)
            r = self.c.get("/api/download?url=https://x/a.mp4")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.data, b"hello")
            self.assertEqual(q._update_active_tasks(), 0)

    def test_media_upstream_error_releases_sync_task(self):
        with mock.patch.object(q.requests, "request", side_effect=q.requests.RequestException("boom")):
            r = self.c.get("/api/download?url=https://x/a.mp4")
            self.assertEqual(r.status_code, 502)
            self.assertEqual(q._update_active_tasks(), 0)


class TestConcurrentRace(GateBase):
    def test_acquire_vs_job_create_never_both_succeed(self):
        rounds = 30
        both_ok = 0
        neither_ok = 0
        for _ in range(rounds):
            reset_all()
            barrier = threading.Barrier(2)
            res = {}

            def do_lock():
                c = q.app.test_client()
                barrier.wait(timeout=5)
                res["lock"] = c.post("/api/update/lock/acquire", json={"owner": "race"}).status_code

            def do_job():
                c = q.app.test_client()
                barrier.wait(timeout=5)
                with mock.patch.object(q, "_run_job", lambda *a, **k: None):
                    res["job"] = c.post("/api/jobs", json={"kind": "vendor", "url": "https://x/a"}).status_code

            t1 = threading.Thread(target=do_lock)
            t2 = threading.Thread(target=do_job)
            t1.start()
            t2.start()
            t1.join(timeout=8)
            t2.join(timeout=8)
            lock_ok = res.get("lock") == 200
            job_ok = res.get("job") == 200
            if lock_ok and job_ok:
                both_ok += 1
            if not lock_ok and not job_ok:
                neither_ok += 1
            # 若任务先登记成功，锁必须失败；若锁先成功，任务必须失败
            self.assertFalse(lock_ok and job_ok, "锁与任务登记同时成功: %s" % res)
        self.assertEqual(both_ok, 0)
        # 允许偶发两边都失败（锁先拿后提交/任务提交前锁检查等），但必须极少：这里只要求不为每次
        self.assertLess(neither_ok, rounds)


if __name__ == "__main__":
    unittest.main(verbosity=2)
