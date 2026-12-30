#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-03-03 · 统一任务编排 / 多内容执行 / 取消 / 重试 测试

真实 Flask test_client + 真实 JOBS 编排线程（_run_group_job / _run_job / 各 runner）与历史写入；
仅 mock 外部依赖：vendor requests、yt start/post、ffmpeg、bili 下载器/网络。不联网、不真实下载。
"""
import glob
import os
import sys
import tempfile
import threading
import time
import types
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


class Resp(object):
    def __init__(self, content=b"DATA", status=200, ctype="video/mp4", slow=False):
        self.status_code = status
        self.headers = {"Content-Type": ctype}
        self.content = content
        self._slow = slow

    def iter_content(self, n):
        if self._slow:
            for i in range(200):
                time.sleep(0.03)
                yield b"x" * 16
        else:
            yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def wait_job(jid, timeout=10.0):
    end = time.time() + timeout
    j = {}
    while time.time() < end:
        with q.JOBS_LOCK:
            jj = q.JOBS.get(jid)
            j = dict(jj) if jj else {}
        if j.get("status") in ("done", "error", "canceled", "partial"):
            return j
        time.sleep(0.04)
    return j


def wait_terminal(jid, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        with q.JOBS_LOCK:
            j = dict(q.JOBS.get(jid) or {})
        if j.get("status") in ("done", "error", "canceled", "partial"):
            return j
        time.sleep(0.04)
    return j


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_oc_")
        self.dl = os.path.join(self.tmp, "dl")
        self.cache = os.path.join(self.tmp, "cache")
        os.makedirs(self.dl)
        os.makedirs(self.cache)
        self.hist = os.path.join(self.cache, "downloads.json")
        self.c = q.app.test_client()
        self._patches = [
            mock.patch.object(q, "_dl_dir", lambda: self.dl),
            mock.patch.object(q, "YT_CACHE", self.cache),
            mock.patch.object(q, "CACHE_DIR", self.cache),
            mock.patch.object(q, "HIST_FILE", self.hist),
        ]
        for p in self._patches:
            p.start()
        with q._TASK_GATE:
            q._UPDATE_GATE.update({"active": False, "token": "", "owner": "", "pid": 0, "acquired_at": 0.0})
            q._SYNC_TASKS.clear()
        with q.JOBS_LOCK:
            q.JOBS.clear()
            q.JOBS_ORDER.clear()
        with q.YT_LOCK:
            q.YT_TASKS.clear()
            q.YT_SESSIONS.clear()
        with q.HIST_LOCK:
            q._hist_save([])

    def tearDown(self):
        # 等残留线程收尾
        end = time.time() + 3
        while time.time() < end:
            with q.JOBS_LOCK:
                if not any(j.get("status") in ("queued", "running") for j in q.JOBS.values()):
                    break
            time.sleep(0.05)
        for p in reversed(self._patches):
            p.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def create(self, body):
        r = self.c.post("/api/jobs", json=body)
        return r.status_code, r.get_json()

    def hist_items(self):
        return q._hist_load()


class TestGroupModel(Base):
    def vendor_get(self, fail_urls=(), slow_urls=()):
        def f(url, **kw):
            u = str(url)
            for bad in fail_urls:
                if bad in u:
                    return Resp(b"", status=500)
            return Resp(b"VIDEO-" + u.encode()[:8], slow=(any(s in u for s in slow_urls)))
        return f

    def test_single_video_group_parent_child_relation(self):
        with mock.patch.object(q.requests, "get", self.vendor_get()):
            code, d = self.create({"kind": "group", "title": "单视频", "platform": "抖音",
                                   "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "单视频", "platform": "抖音", "quality": "1080P",
                                                 "selected_variant": "1080P", "url": "https://cdn.example/v.mp4",
                                                 "filename": "单视频-1080P", "media_kind": "video",
                                                 "item_id": "video-0"}]})
            self.assertEqual(code, 200, d)
            parent = d["job"]
            self.assertEqual(parent["kind"], "group")
            self.assertEqual(len(parent["children"]), 1)
            cid = parent["children"][0]
            tp = wait_terminal(parent["id"])
            tc = wait_job(cid)
        self.assertEqual(tp["status"], "done")
        self.assertEqual(tc["status"], "done")
        self.assertEqual(tc["parent_id"], parent["id"])
        self.assertEqual(tc["item_id"], "video-0")
        self.assertIn("selected_variant", tc)
        self.assertTrue(tc["output_files"])
        hist = self.hist_items()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["parent_id"], parent["id"])
        self.assertEqual(hist[0]["selected_variant"], "1080P")
        # 父任务不重复写历史
        self.assertEqual(sum(1 for h in hist if h["task_id"] == parent["id"]), 0)

    def test_multi_video_group_splits_children(self):
        with mock.patch.object(q.requests, "get", self.vendor_get()):
            code, d = self.create({"kind": "group", "title": "多视频", "platform": "抖音", "group_type": "general",
                                   "children": [
                                       {"kind": "vendor", "title": "视频1", "url": "https://cdn.example/v1.mp4", "filename": "v1", "item_id": "video-0"},
                                       {"kind": "vendor", "title": "视频2", "url": "https://cdn.example/v2.mp4", "filename": "v2", "item_id": "video-1"},
                                   ]})
            parent = d["job"]
            self.assertEqual(len(parent["children"]), 2)
            tp = wait_terminal(parent["id"])
            for cid in parent["children"]:
                self.assertEqual(wait_job(cid)["status"], "done")
        self.assertEqual(tp["status"], "done")
        self.assertEqual(tp["progress"], 100)
        self.assertEqual(len(self.hist_items()), 2)

    def test_variants_do_not_create_duplicate_tasks(self):
        # 同一视频的两个档位不应重复创建任务：group 只按 items 选择后的 1 个子任务
        with mock.patch.object(q.requests, "get", self.vendor_get()):
            code, d = self.create({"kind": "group", "title": "单视频", "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "单视频", "quality": "720P",
                                                 "url": "https://cdn.example/v.mp4", "filename": "v-720P"}]})
            parent = d["job"]
            self.assertEqual(len(parent["children"]), 1)
            wait_terminal(parent["id"])
        self.assertEqual(len(self.hist_items()), 1)

    def test_partial_failure_then_independent_retry(self):
        state = {"fail": {"v2"}}

        def get(url, **kw):
            if any(f in str(url) for f in state["fail"]):
                return Resp(b"", status=500)
            return Resp(b"OK")

        with mock.patch.object(q.requests, "get", get):
            code, d = self.create({"kind": "group", "title": "混合", "platform": "抖音", "group_type": "general",
                                   "children": [
                                       {"kind": "vendor", "title": "视频1", "url": "https://cdn.example/v1.mp4", "filename": "v1"},
                                       {"kind": "vendor", "title": "视频2", "url": "https://cdn.example/v2.mp4", "filename": "v2"},
                                   ]})
            parent = d["job"]
            c1, c2 = parent["children"]
            tp = wait_terminal(parent["id"])
            self.assertEqual(tp["status"], "partial")
            self.assertEqual(wait_job(c1)["status"], "done")
            self.assertEqual(wait_job(c2)["status"], "error")
            self.assertEqual(len(self.hist_items()), 1)
            # 已成功的子任务不能再次重试
            r0 = self.c.post("/api/jobs/%s/retry" % c1, json={})
            self.assertEqual(r0.status_code, 400)
            # 失败子任务独立重试
            state["fail"].clear()
            r1 = self.c.post("/api/jobs/%s/retry" % c2, json={})
            self.assertEqual(r1.status_code, 200, r1.get_json())
            new_child = r1.get_json()["job"]
            self.assertNotEqual(new_child["id"], c2)
            self.assertEqual(new_child["parent_id"], parent["id"])
            self.assertEqual(new_child["retry_of"], c2)
            self.assertEqual(new_child["attempt"], 1)
            self.assertEqual(wait_job(new_child["id"])["status"], "done")
            tp2 = wait_terminal(parent["id"])
            self.assertEqual(tp2["status"], "done")
            self.assertEqual(tp2["progress"], 100)
            hist = self.hist_items()
            self.assertEqual(len(hist), 2)
            self.assertEqual(sorted(h["title"] for h in hist), ["视频1", "视频2"])
            # 父任务整体重试入口：没有失败项时拒绝
            r2 = self.c.post("/api/jobs/%s/retry" % parent["id"], json={})
            self.assertEqual(r2.status_code, 400)

    def test_all_failed_group_status(self):
        with mock.patch.object(q.requests, "get", lambda *a, **k: Resp(b"", status=500)):
            code, d = self.create({"kind": "group", "title": "全失败", "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "a", "url": "https://cdn.example/a", "filename": "a"}]})
            tp = wait_terminal(d["job"]["id"])
        self.assertEqual(tp["status"], "error")
        self.assertEqual(tp["error_code"], "ALL_FAILED")
        self.assertEqual(self.hist_items(), [])

    def test_cancel_group_all_cancelled(self):
        def slow(url, **kw):
            return Resp(b"x" * 100, slow=True)

        with mock.patch.object(q.requests, "get", slow):
            code, d = self.create({"kind": "group", "title": "取消", "group_type": "general",
                                   "children": [
                                       {"kind": "vendor", "title": "a", "url": "https://cdn.example/a", "filename": "a"},
                                       {"kind": "vendor", "title": "b", "url": "https://cdn.example/b", "filename": "b"},
                                   ]})
            parent = d["job"]
            time.sleep(0.15)
            r = self.c.post("/api/jobs/%s/cancel" % parent["id"])
            self.assertEqual(r.status_code, 200)
            tp = wait_terminal(parent["id"], timeout=12)
            for cid in parent["children"]:
                self.assertEqual(wait_job(cid)["status"], "canceled")
        self.assertEqual(tp["status"], "canceled")
        self.assertEqual(self.hist_items(), [])

    def test_completed_child_not_overridden_by_cancel(self):
        with mock.patch.object(q.requests, "get", self.vendor_get()):
            code, d = self.create({"kind": "group", "title": "完成不覆盖", "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "a", "url": "https://cdn.example/a", "filename": "a"}]})
            parent = d["job"]
            cid = parent["children"][0]
            wait_terminal(parent["id"])
            r = self.c.post("/api/jobs/%s/cancel" % cid)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json().get("already_finished"))
            self.assertEqual(wait_job(cid)["status"], "done")
            self.assertEqual(len(self.hist_items()), 1)

    def test_audio_extract_job_success_writes_history(self):
        def fake_ffmpeg(tid, src, codec, out):
            with open(out, "wb") as f:
                f.write(b"MP3DATA" * 100)
            return out

        with mock.patch.object(q.requests, "get", lambda *a, **k: Resp(b"VIDEODATA", ctype="video/mp4")), \
             mock.patch.object(q, "_ffmpeg_audio", fake_ffmpeg):
            code, d = self.create({"kind": "audio", "title": "抽音轨", "platform": "抖音", "url": "https://cdn.example/v.mp4",
                                   "codec": "mp3"})
            j = wait_job(d["job"]["id"], timeout=12)
        self.assertEqual(j["status"], "done")
        hist = self.hist_items()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["kind"], "audio")
        self.assertIn(".mp3", hist[0]["path"])

    def test_bili_group_splits_per_part_children(self):
        created = []

        def fake_bili(jid):
            created.append(jid)
            with q.JOBS_LOCK:
                j = dict(q.JOBS.get(jid) or {})
            p = os.path.join(self.dl, (j.get("title") or "bili") + ".mp4")
            with open(p, "wb") as f:
                f.write(b"BILI")
            q._finish_job_ok(jid, p, os.path.basename(p), "哔哩哔哩", j.get("title"), "audio" if j.get("audio_only") else "video")

        with mock.patch.object(q, "_run_bili_batch_job", fake_bili):
            code, d = self.create({"kind": "group", "title": "B站多P", "platform": "哔哩哔哩", "group_type": "general",
                                   "children": [
                                       {"kind": "bili", "title": "P1", "bvid": "BV1xx411c7mD", "pages": [{"i": 1, "cid": 1001, "title": "P1"}],
                                        "quality": "720p", "codec": "avc", "audio": "m4a", "item_id": "bili-p1"},
                                       {"kind": "bili", "title": "P2", "bvid": "BV1xx411c7mD", "pages": [{"i": 2, "cid": 1002, "title": "P2"}],
                                        "quality": "1080p", "codec": "avc", "audio": "m4a", "item_id": "bili-p2"},
                                   ]})
            parent = d["job"]
            self.assertEqual(len(parent["children"]), 2)
            with q.JOBS_LOCK:
                kids = [dict(q.JOBS[c]) for c in parent["children"]]
            self.assertEqual([k["items"][0]["cid"] for k in kids], [1001, 1002])
            self.assertEqual([k["quality"] for k in kids], ["720p", "1080p"])
            tp = wait_terminal(parent["id"])
        self.assertEqual(tp["status"], "done")
        self.assertEqual(len(self.hist_items()), 2)

    def test_global_concurrency_limit(self):
        cur = {"now": 0, "max": 0}
        lock = threading.Lock()

        def get(url, **kw):
            with lock:
                cur["now"] += 1
                cur["max"] = max(cur["max"], cur["now"])
            time.sleep(0.2)
            with lock:
                cur["now"] -= 1
            return Resp(b"OK")

        sem = threading.BoundedSemaphore(2)
        with mock.patch.object(q, "_JOB_SEM", sem), mock.patch.object(q.requests, "get", get):
            ids = []
            for k in range(4):
                code, d = self.create({"kind": "group", "title": "并发%d" % k, "group_type": "general",
                                       "children": [{"kind": "vendor", "title": "v%d" % k,
                                                     "url": "https://cdn.example/%d" % k, "filename": "v%d" % k}]})
                ids.append(d["job"]["id"])
            for pid in ids:
                wait_terminal(pid, timeout=12)
        self.assertLessEqual(cur["max"], 2)

    def test_update_lock_blocks_group_creation(self):
        with q._TASK_GATE:
            q._UPDATE_GATE.update({"active": True, "token": "t", "owner": "x"})
        try:
            code, d = self.create({"kind": "group", "title": "x", "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "a", "url": "https://x/a", "filename": "a"}]})
            self.assertEqual(code, 409)
            self.assertFalse(d["ok"])
        finally:
            with q._TASK_GATE:
                q._UPDATE_GATE.update({"active": False, "token": ""})

    def test_single_audio_item_group_history_no_duplicate(self):
        with mock.patch.object(q.requests, "get", lambda *a, **k: Resp(b"MP3", ctype="audio/mpeg")):
            code, d = self.create({"kind": "group", "title": "音频", "group_type": "general",
                                   "children": [{"kind": "vendor", "title": "音乐", "url": "/api/download?url=https%3A%2F%2Fx%2Fa.mp3",
                                                 "filename": "音乐", "media_kind": "audio", "quality": "音频"}]})
            parent = d["job"]
            tp = wait_terminal(parent["id"])
        self.assertEqual(tp["status"], "done")
        hist = self.hist_items()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["kind"], "audio")


class TestImageGroups(Base):
    def _get(self, fail=()):
        def get(url, **kw):
            if any(f in str(url) for f in fail):
                return Resp(b"", status=404)
            return Resp(b"IMG-" + str(url)[-8:].encode(), ctype="image/jpeg")
        return get

    def test_images_files_group_history_folder(self):
        with mock.patch.object(q.requests, "get", self._get()):
            code, d = self.create({"kind": "group", "title": "我的图集", "platform": "小红书", "group_type": "images",
                                   "group_mode": "files",
                                   "children": [{"kind": "image", "title": "图1", "url": "https://cdn.example/1.jpg"},
                                                {"kind": "image", "title": "图2", "url": "https://cdn.example/2.jpg"}]})
            parent = d["job"]
            tp = wait_terminal(parent["id"])
            for cid in parent["children"]:
                self.assertEqual(wait_job(cid)["status"], "done")
        self.assertEqual(tp["status"], "done")
        folder = tp["path"]
        self.assertTrue(os.path.isdir(folder))
        self.assertEqual(sorted(os.listdir(folder)), ["01.jpg", "02.jpg"])
        hist = self.hist_items()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["kind"], "images")
        self.assertEqual(hist[0]["path"], folder)
        # 子任务不单独写历史
        self.assertEqual(sum(1 for h in hist if h.get("parent_id") == parent["id"]), 0)
        r = self.c.get("/api/history")
        row = r.get_json()["items"][0]
        self.assertTrue(row["exists"])
        self.assertTrue(row["is_dir"])
        self.assertEqual(row["file_count"], 2)

    def test_images_zip_group_and_partial_retry_no_duplicate_history(self):
        state = {"fail": {"2.jpg"}}
        with mock.patch.object(q.requests, "get", lambda u, **k: self._get(fail=state["fail"])(u, **k)):
            code, d = self.create({"kind": "group", "title": "压缩图集", "group_type": "images", "group_mode": "zip",
                                   "children": [{"kind": "image", "title": "图1", "url": "https://cdn.example/1.jpg"},
                                                {"kind": "image", "title": "图2", "url": "https://cdn.example/2.jpg"}]})
            parent = d["job"]
            c1, c2 = parent["children"]
            tp = wait_terminal(parent["id"])
            self.assertEqual(tp["status"], "partial")
            self.assertTrue(tp["path"].endswith(".zip"))
            zip_path = tp["path"]
            self.assertTrue(os.path.isfile(zip_path))
            self.assertEqual(len(self.hist_items()), 1)
            # 重试失败的图2
            state["fail"].clear()
            r = self.c.post("/api/jobs/%s/retry" % c2, json={})
            self.assertEqual(r.status_code, 200, r.get_json())
            newc = r.get_json()["job"]["id"]
            self.assertEqual(wait_job(newc)["status"], "done")
            tp2 = wait_terminal(parent["id"])
            self.assertEqual(tp2["status"], "done")
            self.assertEqual(tp2["path"], zip_path)      # 复用同一 ZIP
            hist = self.hist_items()
            self.assertEqual(len(hist), 1)               # 重试成功不重复生成历史
            self.assertEqual(hist[0]["path"], zip_path)
            import zipfile
            with zipfile.ZipFile(zip_path) as z:
                self.assertEqual(sorted(z.namelist()), ["01.jpg", "02.jpg"])
            # 成功后清掉临时工作目录
            self.assertFalse(os.path.isdir(os.path.join(self.cache, "zip_work_" + parent["id"])))

    def test_image_cancel_keeps_completed_not_delete(self):
        # 第一张成功，第二张慢速；取消父任务：第一张已保存文件保留，第二张未完成清理
        def get(url, **kw):
            if "2.jpg" in str(url):
                return Resp(b"slow", slow=True)
            return Resp(b"IMG1", ctype="image/jpeg")

        with mock.patch.object(q.requests, "get", get):
            code, d = self.create({"kind": "group", "title": "取消图集", "group_type": "images", "group_mode": "files",
                                   "children": [{"kind": "image", "title": "图1", "url": "https://cdn.example/1.jpg"},
                                                {"kind": "image", "title": "图2", "url": "https://cdn.example/2.jpg"}]})
            parent = d["job"]
            c1, c2 = parent["children"]
            # 等第一张完成
            end = time.time() + 5
            while time.time() < end and wait_job.__name__ and (q.JOBS.get(c1) or {}).get("status") != "done":
                time.sleep(0.04)
            self.assertEqual((q.JOBS.get(c1) or {}).get("status"), "done")
            self.c.post("/api/jobs/%s/cancel" % parent["id"])
            tp = wait_terminal(parent["id"], timeout=12)
            self.assertEqual(wait_job(c2)["status"], "canceled")
        self.assertEqual(tp["status"], "partial")   # 有已完成文件 + 被取消子任务
        folder = tp["path"]
        self.assertEqual(os.listdir(folder), ["01.jpg"])
        # 取消的图2不留下 .part
        self.assertFalse(any(f.endswith(".part") for f in os.listdir(folder)))


class TestYtCancel(Base):
    def _fake_post(self, holder, state="running"):
        def post(url, json=None, **kw):
            tid = "yt_" + str(len(holder) + 1)
            stem = "qy_" + tid
            task = {"id": tid, "state": state, "phase": "downloading", "percent": 10, "got": 0, "total": 100,
                    "speed": 0, "eta": 0, "stem": stem, "out_name": "video.mp4", "title": "YT视频",
                    "platform": "YouTube", "t0": time.time(), "error": "", "mode": (json or {}).get("mode") or "video",
                    "url": "https://www.youtube.com/watch?v=x", "cancel": False}
            with q.YT_LOCK:
                q.YT_TASKS[tid] = task
            holder.append({"tid": tid, "stem": stem})
            resp = mock.Mock()
            resp.json.return_value = {"ok": True, "taskId": tid}
            return resp
        return post

    def test_group_cancel_propagates_to_yt_task(self):
        holder = []
        with mock.patch.object(q.requests, "post", self._fake_post(holder)):
            code, d = self.create({"kind": "group", "title": "YT列表", "platform": "YouTube", "group_type": "general",
                                   "children": [{"kind": "yt", "title": "YT视频", "platform": "YouTube",
                                                 "body": {"sid": "s1", "item": 0, "index": 0},
                                                 "item_index": 0, "variant_index": 0}]})
            parent = d["job"]
            cid = parent["children"][0]
            end = time.time() + 5
            while time.time() < end and not holder:
                time.sleep(0.04)
            self.assertTrue(holder)
            tid = holder[0]["tid"]
            self.c.post("/api/jobs/%s/cancel" % parent["id"])
            end = time.time() + 6
            while time.time() < end and not (q.YT_TASKS.get(tid) or {}).get("cancel"):
                time.sleep(0.04)
            self.assertTrue((q.YT_TASKS.get(tid) or {}).get("cancel"), "取消信号未传给 YT_TASKS")
            self.assertNotEqual((q.JOBS.get(cid) or {}).get("status"), "done")
            # 模拟 yt worker 收到取消并清理完成
            with q.YT_LOCK:
                q.YT_TASKS[tid]["state"] = "canceled"
            tp = wait_terminal(parent["id"], timeout=8)
            self.assertEqual(tp["status"], "canceled")
            self.assertEqual(wait_job(cid)["status"], "canceled")
            self.assertEqual(self.hist_items(), [])
            self.assertEqual(wait_job(cid)["error"], "")

    def test_yt_hook_raises_download_cancelled(self):
        class DC(Exception):
            pass
        mod = types.ModuleType("yt_dlp")
        utils = types.SimpleNamespace(DownloadCancelled=DC)
        mod.utils = utils
        with q.YT_LOCK:
            q.YT_TASKS["h1"] = {"id": "h1", "cancel": True}
        try:
            with mock.patch.dict(sys.modules, {"yt_dlp": mod}):
                with self.assertRaises(DC):
                    q._yt_hook("h1", {"status": "downloading"})
        finally:
            with q.YT_LOCK:
                q.YT_TASKS.pop("h1", None)

    def test_yt_worker_cancel_cleans_partial_files(self):
        stem = "qy_cancelme"
        part = os.path.join(self.cache, stem + ".mp4.part")
        with open(part, "wb") as f:
            f.write(b"partial")
        with q.YT_LOCK:
            q.YT_TASKS["w1"] = {"id": "w1", "state": "running", "phase": "download", "percent": 5, "got": 0,
                                "total": 0, "speed": 0, "eta": 0, "url": "https://www.youtube.com/watch?v=x",
                                "stem": stem, "out_name": "video.mp4", "title": "t", "t0": time.time(),
                                "error": "", "mode": "video", "spec": "best", "cancel": True}

        class YDL:
            def __init__(self, opts): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def extract_info(self, url, download=False):
                raise RuntimeError("cancelled")

        mod = types.ModuleType("yt_dlp")
        mod.YoutubeDL = YDL
        mod.utils = types.SimpleNamespace(DownloadCancelled=type("DC", (Exception,), {}))
        with mock.patch.object(q, "_yt_base_opts", lambda: {}), mock.patch.dict(sys.modules, {"yt_dlp": mod}):
            q._yt_worker("w1")
        t = q.YT_TASKS["w1"]
        self.assertEqual(t["state"], "canceled")
        self.assertFalse(os.path.exists(part))
        self.assertEqual(self.hist_items(), [])

    def test_yt_task_cancel_endpoint_terminal(self):
        with q.YT_LOCK:
            q.YT_TASKS["d1"] = {"id": "d1", "state": "done", "percent": 100}
            q.YT_TASKS["r1"] = {"id": "r1", "state": "running", "percent": 10}
        r = self.c.post("/api/yt/task/d1/cancel")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["canceled"])
        self.assertFalse(q.YT_TASKS["d1"].get("cancel"))
        r2 = self.c.post("/api/yt/task/r1/cancel")
        self.assertTrue(r2.get_json()["canceled"])
        self.assertTrue(q.YT_TASKS["r1"]["cancel"])
        r3 = self.c.post("/api/yt/task/nope/cancel")
        self.assertEqual(r3.status_code, 404)

    def test_yt_job_retry_refreshes_expired_session(self):
        # 旧任务：sid 已过期、无 source_url → 明确不可重试；有 source_url 时可重新解析获取新 sid
        with q.JOBS_LOCK:
            q.JOBS["old1"] = {"id": "old1", "kind": "yt", "status": "error", "error": "清晰度信息已过期",
                              "title": "YT", "platform": "YouTube", "body": {"sid": "expired", "item": 0, "index": 0},
                              "source_url": "https://www.youtube.com/watch?v=abc", "item_index": 0, "variant_index": 0,
                              "parent_id": "", "attempt": 0, "cancel": False, "progress": 0}
            q.JOBS_ORDER.insert(0, "old1")
            q.JOBS["old2"] = dict(q.JOBS["old1"], id="old2", source_url="")
            q.JOBS_ORDER.insert(0, "old2")
        fake_res = {"ok": True, "yt": {"sid": "newsid"}, "platform": "YouTube"}
        with mock.patch.object(q, "yt_parse", lambda u: fake_res), \
             mock.patch.object(q.requests, "post", self._fake_post([])):
            r2 = self.c.post("/api/jobs/old2/retry", json={})
            self.assertEqual(r2.status_code, 400)
            self.assertIn("过期", r2.get_json()["error"])
            r1 = self.c.post("/api/jobs/old1/retry", json={})
            self.assertEqual(r1.status_code, 200, r1.get_json())
            nj = r1.get_json()["job"]
            with q.JOBS_LOCK:
                nj_raw = dict(q.JOBS[nj["id"]])
            self.assertEqual(nj_raw["body"]["sid"], "newsid")
            self.assertEqual(nj["attempt"], 1)
            self.assertEqual(nj["retry_of"], "old1")


class TestBatchContractStatic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app", "static", "batch.html"), encoding="utf-8") as f:
            cls.batch = f.read()
        with open(os.path.join(ROOT, "app", "static", "records.html"), encoding="utf-8") as f:
            cls.records = f.read()
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as f:
            cls.index = f.read()

    def test_batch_uses_group_submission_and_item_choice(self):
        b = self.batch
        self.assertIn("kind: 'group'", b)
        self.assertIn("group_type: g.group_type", b)
        self.assertIn("data-act=\"pick\"", b)
        self.assertIn("function buildGroup(it)", b)
        self.assertIn("if (!isRowSupported(it)) { skipped++; return; }", b)
        self.assertIn("请选择画质", b)
        self.assertIn("请先点「读取所选画质」", b)
        self.assertIn("biliFetchOptions", b)
        self.assertIn("data-j=\"retry\"", b)
        self.assertIn("/api/jobs/' + jid + '/retry", b)
        self.assertIn("/api/jobs/' + jid + '/open", b)
        self.assertNotIn("data-jpath", b)

    def test_batch_audio_extract_kind_and_quality_placeholder(self):
        b = self.batch
        self.assertIn("kind: 'audio'", b)
        self.assertIn("请选择画质</option>", b)

    def test_records_use_id_only_endpoints(self):
        r = self.records
        self.assertIn("/api/history/open", r)
        self.assertIn("/api/history/download?id=", r)
        self.assertIn("data-id=", r)
        self.assertNotIn("data-f=", r)
        self.assertNotIn("/api/reveal", r)
        self.assertNotIn("/api/local?", r)

    def test_index_about_history_uses_id_endpoints(self):
        i = self.index
        self.assertIn("/api/history/open", i)
        self.assertIn("/api/history/download?id=", i)
        self.assertIn("data-hid=", i)


if __name__ == "__main__":
    unittest.main(verbosity=2)
