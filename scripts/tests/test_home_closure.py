#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-03-04 · 主页下载闭环 / 父任务 partial 状态 / 历史记录 测试

真实 Flask test_client + 真实 JOBS 执行与历史写入；仅 mock 外部 HTTP 与系统「打开位置」调用。
不联网、不真实下载。
"""
import glob
import os
import sys
import tempfile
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


class Resp(object):
    def __init__(self, content=b"DATA", status=200, ctype="video/mp4"):
        self.status_code = status
        self.headers = {"Content-Type": ctype}
        self.content = content

    def iter_content(self, n):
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


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_hc04_")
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


class TestHomeJobs(Base):
    def test_home_vendor_job_from_download_saves_file_history_and_open(self):
        def fake_get(url, **kw):
            return Resp(b"VIDEO-DATA" * 64, ctype="video/mp4")
        with mock.patch.object(q.requests, "get", fake_get), \
             mock.patch.object(q, "_reveal_path", lambda p: True) as rv:
            code, d = self.create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                   "filename": "旅行日记.mp4", "title": "旅行日记", "platform": "抖音",
                                   "media_kind": "video", "selected_variant": "1080P",
                                   "source_url": "https://v.douyin.com/abc/"})
            self.assertEqual(code, 200)
            jid = d["job"]["id"]
            j = wait_job(jid)
            self.assertEqual(j["status"], "done")
            out = os.path.join(self.dl, "旅行日记.mp4")
            self.assertTrue(os.path.isfile(out), "应按带扩展名的文件名直接保存，不出现 .mp4.mp4")
            self.assertFalse(os.path.exists(out + ".mp4"))
            self.assertEqual(j["path"], out)
            self.assertEqual(j["selected_variant"], "1080P")
            # 任务单个视图
            g = self.c.get("/api/jobs/" + jid).get_json()
            self.assertTrue(g["ok"])
            self.assertEqual(g["job"]["status"], "done")
            self.assertEqual(g["children"], [])
            # 历史记录可定位到真实文件，并按 ID 打开
            items = q._hist_load()
            self.assertEqual(len(items), 1)
            h = items[0]
            self.assertEqual(h["id"], jid)
            self.assertEqual(h["kind"], "video")
            self.assertEqual(h["path"], out)
            self.assertEqual(h["source_url"], "https://v.douyin.com/abc/")
            self.assertTrue(os.path.isfile(h["path"]))
            r = self.c.post("/api/history/open", json={"id": h["id"]})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.get_json()["ok"])
            r2 = self.c.post("/api/jobs/" + jid + "/open", json={})
            self.assertEqual(r2.status_code, 200)
            self.assertTrue(r2.get_json()["ok"])

    def test_home_vendor_job_image_kind_history(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"JPG", ctype="image/jpeg")):
            code, d = self.create({"kind": "vendor", "url": "https://cdn.example.com/c.jpg",
                                   "filename": "封面.jpg", "title": "封面", "platform": "小红书",
                                   "media_kind": "image"})
            self.assertEqual(code, 200)
            j = wait_job(d["job"]["id"])
            self.assertEqual(j["status"], "done")
            self.assertTrue(os.path.isfile(os.path.join(self.dl, "封面.jpg")))
            h = q._hist_load()[0]
            self.assertEqual(h["kind"], "image")
            self.assertEqual(h["path"], j["path"])

    def test_home_images_files_job_creates_folder_and_history(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"IMG", ctype="image/jpeg")):
            code, d = self.create({"kind": "images", "mode": "files", "title": "秋日图集", "platform": "微博",
                                   "urls": ["https://img.example.com/1.jpg", "https://img.example.com/2.jpg"]})
            self.assertEqual(code, 200)
            j = wait_job(d["job"]["id"])
            self.assertEqual(j["status"], "done")
            folder = os.path.join(self.dl, "秋日图集")
            self.assertTrue(os.path.isdir(folder))
            self.assertEqual(sorted(os.listdir(folder)), ["01.jpg", "02.jpg"])
            h = q._hist_load()[0]
            self.assertEqual(h["kind"], "images")
            self.assertEqual(h["path"], folder)
            # /api/history 识别目录并给出文件数；目录记录不允许直接「重新下载」
            lst = self.c.get("/api/history").get_json()["items"]
            rec = [x for x in lst if x["id"] == h["id"]][0]
            self.assertTrue(rec["is_dir"])
            self.assertEqual(rec["file_count"], 2)
            r = self.c.get("/api/history/download?id=" + h["id"])
            self.assertEqual(r.status_code, 409)

    def test_home_images_zip_job_saves_zip_and_history(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"IMG", ctype="image/png")):
            code, d = self.create({"kind": "images", "mode": "zip", "title": "图集 图集", "platform": "微博",
                                   "urls": ["https://img.example.com/1.png", "https://img.example.com/2.png"]})
            self.assertEqual(code, 200)
            j = wait_job(d["job"]["id"])
            self.assertEqual(j["status"], "done")
            zp = os.path.join(self.dl, "图集 图集.zip")
            self.assertTrue(os.path.isfile(zp))
            h = q._hist_load()[0]
            self.assertEqual(h["kind"], "zip")
            self.assertEqual(h["path"], zp)


class TestPartialStatus(Base):
    def test_partial_parent_exposes_counts_and_is_not_failed(self):
        def fake_get(url, **kw):
            if "bad" in str(url):
                return Resp(b"", status=500)
            return Resp(b"OK" * 200, ctype="video/mp4")
        with mock.patch.object(q.requests, "get", fake_get):
            code, d = self.create({"kind": "group", "title": "合集", "platform": "抖音", "children": [
                {"kind": "vendor", "title": "视频1", "url": "https://cdn.example.com/1.mp4", "filename": "v1"},
                {"kind": "vendor", "title": "视频2", "url": "https://cdn.example.com/2.mp4", "filename": "v2"},
                {"kind": "vendor", "title": "视频3", "url": "https://cdn.example.com/bad.mp4", "filename": "v3"},
            ]})
            self.assertEqual(code, 200)
            gid = d["job"]["id"]
            p = wait_job(gid)
            self.assertEqual(p["status"], "partial")
            # 对外 API 不把 partial 映射成 failed
            g = self.c.get("/api/jobs/" + gid).get_json()
            j = g["job"]
            self.assertEqual(j["status"], "partial")
            self.assertEqual(j["done"], 2)
            self.assertEqual(j["failed"], 1)
            self.assertEqual(j["cancelled"], 0)
            self.assertEqual(j["total"], 3)
            self.assertEqual(len(g["children"]), 3)
            self.assertLess(j["progress"], 100)
            self.assertIn("完成 2 / 3", j["message"])
            self.assertIn("失败 1", j["message"])
            # 列表接口同样是 partial，且附带子任务的真实状态
            lst = self.c.get("/api/jobs").get_json()["items"]
            me = [x for x in lst if x["id"] == gid][0]
            self.assertEqual(me["status"], "partial")
            sts = sorted(x["status"] for x in lst if x.get("parent_id") == gid)
            self.assertEqual(sts, ["done", "done", "failed"])

    def test_tasks_view_keeps_partial(self):
        def fake_get(url, **kw):
            return Resp(b"", status=500) if "bad" in str(url) else Resp(b"OK", ctype="video/mp4")
        with mock.patch.object(q.requests, "get", fake_get):
            code, d = self.create({"kind": "group", "title": "合集", "children": [
                {"kind": "vendor", "title": "a", "url": "https://cdn.example.com/a.mp4", "filename": "a"},
                {"kind": "vendor", "title": "b", "url": "https://cdn.example.com/bad.mp4", "filename": "b"},
            ]})
            self.assertEqual(code, 200)
            gid = d["job"]["id"]
            wait_job(gid)
            t = self.c.get("/api/tasks").get_json()
            me = [x for x in t["jobs"] if x["id"] == gid][0]
            self.assertEqual(me["status"], "partial")
            self.assertEqual(me["done"], 1)
            self.assertEqual(me["failed"], 1)

    def test_job_view_missing_returns_404(self):
        r = self.c.get("/api/jobs/nope")
        self.assertEqual(r.status_code, 404)
        self.assertFalse(r.get_json()["ok"])


class TestYtCancelEndpoint(Base):
    def test_yt_cancel_running_done_and_missing(self):
        with q.YT_LOCK:
            q.YT_TASKS["t1"] = {"id": "t1", "state": "running", "percent": 10}
            q.YT_TASKS["t2"] = {"id": "t2", "state": "done", "percent": 100}
        r = self.c.post("/api/yt/task/t1/cancel")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertTrue(d["canceled"])
        with q.YT_LOCK:
            self.assertTrue(q.YT_TASKS["t1"]["cancel"])
        r2 = self.c.post("/api/yt/task/t2/cancel")
        d2 = r2.get_json()
        self.assertTrue(d2["ok"])
        self.assertFalse(d2["canceled"])
        with q.YT_LOCK:
            self.assertNotIn("cancel", q.YT_TASKS["t2"])
        self.assertEqual(self.c.post("/api/yt/task/none/cancel").status_code, 404)


class TestFrontendContracts(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(APP_DIR, "static", name), encoding="utf-8") as f:
            return f.read()

    def test_index_home_task_contract(self):
        s = self.read("index.html")
        for needle in ("id=\"homeJobs\"", "id=\"homeJobsList\"", "/api/jobs",
                       "qyHomeJobFromDownload", "data-hj=\"retry\"", "data-hj=\"open\"",
                       "部分完成", "已取消"):
            self.assertIn(needle, s)
        # 直链下载统一走 JOBS 任务；预览 / 已缓存文件仍保持流式
        self.assertIn("url.indexOf('/api/download?') === 0 && qyHomeJobFromDownload(url)", s)
        self.assertNotIn("url.indexOf('/api/media')", s)
        # 主页任务使用服务端 ID 打开位置，不传路径
        self.assertIn("'/api/jobs/' + jid + '/open'", s)
        # 主页 yt / 音频提取都有取消入口，走统一的 yt 任务取消接口
        self.assertIn("'/api/yt/task/' + taskId + '/cancel'", s)
        self.assertGreaterEqual(s.count("'/api/yt/task/' + taskId + '/cancel'"), 2)
        # 图集打包改走 images 任务，不再让主页同步打包
        self.assertIn("mode: 'zip'", s)

    def test_batch_partial_display_contract(self):
        s = self.read("batch.html")
        self.assertIn("st === 'partial'", s)
        self.assertIn("部分完成", s)
        self.assertIn("重试失败项", s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
