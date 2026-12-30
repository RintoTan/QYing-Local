#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-03-05 · 主页任务统一展示（JOBS + YT_TASKS 去重）、缩略图字段、逐项取消 测试

真实 Flask test_client；不联网、不真实下载。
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


def wait_job(jid, timeout=8.0):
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
        self.tmp = tempfile.mkdtemp(prefix="qy_ux05_")
        self.dl = os.path.join(self.tmp, "dl")
        self.cache = os.path.join(self.tmp, "cache")
        os.makedirs(self.dl)
        os.makedirs(self.cache)
        self.c = q.app.test_client()
        self._patches = [
            mock.patch.object(q, "_dl_dir", lambda: self.dl),
            mock.patch.object(q, "YT_CACHE", self.cache),
            mock.patch.object(q, "CACHE_DIR", self.cache),
            mock.patch.object(q, "HIST_FILE", os.path.join(self.cache, "downloads.json")),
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


class TestThumbField(Base):
    def test_safe_thumb_whitelist(self):
        self.assertEqual(q._safe_thumb("https://i.example.com/a.jpg"), "https://i.example.com/a.jpg")
        self.assertEqual(q._safe_thumb("http://x/a.jpg"), "http://x/a.jpg")
        self.assertEqual(q._safe_thumb("/api/media?inline=1&url=x"), "/api/media?inline=1&url=x")
        for bad in ("javascript:alert(1)", "data:image/png;base64,AAA", "/etc/passwd", "relative/a.jpg",
                    " //evil", "", None, "ftp://x/a.jpg"):
            self.assertEqual(q._safe_thumb(bad), "", repr(bad))
        self.assertEqual(q._safe_thumb("https://x/" + "a" * 2000), "")

    def test_job_thumb_roundtrip_and_group(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"OK", ctype="video/mp4")):
            code, d = self.create({"kind": "group", "title": "合集", "platform": "抖音",
                                   "thumb": "https://i.example.com/cover.jpg", "children": [
                {"kind": "vendor", "title": "a", "url": "https://cdn.example.com/a.mp4", "filename": "a",
                 "thumb": "https://i.example.com/a.jpg"},
                {"kind": "vendor", "title": "b", "url": "https://cdn.example.com/b.mp4", "filename": "b",
                 "thumb": "javascript:alert(1)"},
            ]})
            self.assertEqual(code, 200)
            gid = d["job"]["id"]
            self.assertEqual(d["job"]["thumb"], "https://i.example.com/cover.jpg")
            wait_job(gid)
            g = self.c.get("/api/jobs/" + gid).get_json()["job"]
            self.assertEqual(g["thumb"], "https://i.example.com/cover.jpg")
            ths = sorted(c["thumb"] for c in self.c.get("/api/jobs/" + gid).get_json()["children"])
            self.assertEqual(ths, ["", "https://i.example.com/a.jpg"])
            lst = self.c.get("/api/jobs").get_json()["items"]
            me = [x for x in lst if x["id"] == gid][0]
            self.assertEqual(me["thumb"], "https://i.example.com/cover.jpg")

    def test_job_without_thumb_is_empty_string(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"OK", ctype="video/mp4")):
            code, d = self.create({"kind": "vendor", "url": "https://cdn.example.com/x.mp4", "title": "无封面"})
            self.assertEqual(code, 200)
            jid = d["job"]["id"]
            self.assertEqual(wait_job(jid)["status"], "done")
            self.assertEqual(self.c.get("/api/jobs/" + jid).get_json()["job"]["thumb"], "")

    def create(self, body):
        r = self.c.post("/api/jobs", json=body)
        return r.status_code, r.get_json()


class TestUnifiedTaskView(Base):
    def test_yt_tasks_dedupe_and_fields(self):
        with q.YT_LOCK:
            q.YT_TASKS["ytA"] = {"id": "ytA", "state": "running", "percent": 33.4, "title": "主页单条",
                                 "url": "https://youtu.be/x", "mode": "video", "label": "1080P",
                                 "thumb": "https://i.example.com/yt.jpg", "t0": 1000.0}
            q.YT_TASKS["ytB"] = {"id": "ytB", "state": "done", "percent": 100, "title": "已完成的",
                                 "mode": "audio", "codec": "mp3", "t0": 1100.0,
                                 "file": {"f": "已完成的-音频.mp3", "size": 10, "download": "/api/local?f=x"}}
            # 由 JOBS(kind=yt) 派生的执行任务：有 job_id，必须被排除
            q.YT_TASKS["ytC"] = {"id": "ytC", "state": "running", "percent": 5, "title": "批量子任务",
                                 "job_id": "j_abc", "t0": 1200.0}
            # JOBS(kind=audio) 包装的远程任务：aud_ 前缀必须被排除
            q.YT_TASKS["aud_j1"] = {"id": "aud_j1", "state": "running", "percent": 5, "title": "包装任务"}
        t = self.c.get("/api/tasks").get_json()
        ids = [x["id"] for x in t["yt_tasks"]]
        self.assertEqual(sorted(ids), ["ytA", "ytB"])
        a = [x for x in t["yt_tasks"] if x["id"] == "ytA"][0]
        self.assertEqual(a["status"], "running")
        self.assertEqual(a["kind"], "yt")
        self.assertEqual(a["progress"], 33)
        self.assertEqual(a["thumb"], "https://i.example.com/yt.jpg")
        self.assertEqual(a["title"], "主页单条")
        b = [x for x in t["yt_tasks"] if x["id"] == "ytB"][0]
        self.assertEqual(b["status"], "done")
        self.assertEqual(b["kind"], "audio")
        self.assertEqual(b["file"], "已完成的-音频.mp3")
        self.assertEqual(b["done"], 1)

    def test_yt_task_cancel_keeps_others(self):
        with q.YT_LOCK:
            q.YT_TASKS["t1"] = {"id": "t1", "state": "running", "percent": 10}
            q.YT_TASKS["t2"] = {"id": "t2", "state": "running", "percent": 20}
        self.c.post("/api/yt/task/t1/cancel")
        with q.YT_LOCK:
            self.assertTrue(q.YT_TASKS["t1"]["cancel"])
            self.assertNotIn("cancel", q.YT_TASKS["t2"])


class TestRetrySupersede(Base):
    def test_retry_old_child_hidden_from_queue(self):
        def fake_get(url, **kw):
            return Resp(b"", status=500) if "bad" in str(url) else Resp(b"OK", ctype="video/mp4")
        with mock.patch.object(q.requests, "get", fake_get):
            r = self.c.post("/api/jobs", json={"kind": "group", "title": "合集", "children": [
                {"kind": "vendor", "title": "好1", "url": "https://cdn.example.com/1.mp4", "filename": "v1"},
                {"kind": "vendor", "title": "坏", "url": "https://cdn.example.com/bad.mp4", "filename": "v2"},
                {"kind": "vendor", "title": "好2", "url": "https://cdn.example.com/2.mp4", "filename": "v3"},
            ]})
            gid = r.get_json()["job"]["id"]
            wait_job(gid)
            g = self.c.get("/api/jobs/" + gid).get_json()
            self.assertEqual(g["job"]["status"], "partial")
            bad_id = [c["id"] for c in g["children"] if c["status"] == "failed"][0]
            # 重试失败子任务：新执行代次
            rr = self.c.post("/api/jobs/" + bad_id + "/retry", json={}).get_json()
            self.assertTrue(rr["ok"])
            new_id = rr["job"]["id"]
            self.assertNotEqual(new_id, bad_id)
            self.assertEqual(rr["job"]["attempt"], 1)
            wait_job(new_id)
            # 等父任务监控线程汇总完
            end = time.time() + 5
            while time.time() < end:
                with q.JOBS_LOCK:
                    pj = dict(q.JOBS.get(gid) or {})
                if pj.get("status") in ("partial", "done", "error", "canceled") and pj.get("finishedAt"):
                    break
                time.sleep(0.05)
            # 旧执行代次保留在 JOBS 但标记 superseded，队列/统一视图不再列出
            with q.JOBS_LOCK:
                self.assertTrue(q.JOBS[bad_id].get("superseded"))
            lst = self.c.get("/api/jobs").get_json()["items"]
            ids = [x["id"] for x in lst]
            self.assertNotIn(bad_id, ids)
            self.assertIn(new_id, ids)
            g2 = self.c.get("/api/jobs/" + gid).get_json()
            self.assertEqual(len(g2["children"]), 3)
            self.assertEqual(sorted(c["status"] for c in g2["children"]), ["done", "done", "failed"])
            self.assertEqual(g2["job"]["done"], 2)
            self.assertEqual(g2["job"]["failed"], 1)
            self.assertEqual(g2["job"]["total"], 3)
            t = self.c.get("/api/tasks").get_json()
            self.assertNotIn(bad_id, [x["id"] for x in t["jobs"]])
            # 已完成子任务没有被重跑、历史没有重复（只有 2 条成功文件）
            self.assertEqual(len(q._hist_load()), 2)


class TestFrontendContracts(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(APP_DIR, "static", name), encoding="utf-8") as f:
            return f.read()

    def test_index_unified_dock_and_thumb(self):
        s = self.read("index.html")
        # 统一展示数据源：/api/tasks（jobs + yt_tasks），以及 yt 任务的取消 / 打开位置
        self.assertIn("fetch('/api/tasks'", s)
        self.assertIn("d.yt_tasks", s)
        self.assertIn("data-hj=\"${isYt ? 'cancel-yt' : 'cancel'}\"", s)
        self.assertIn("'/api/yt/task/' + jid + '/cancel'", s)
        self.assertIn("data-hjf=", s)
        # 缩略图：16:9、96–112 区间宽度、加载失败回退默认图标、白名单校验
        self.assertIn("aspect-ratio:16/9", s)
        self.assertIn(".hjthumb{flex:none;position:relative;width:104px", s)
        self.assertIn("onerror=\"this.parentNode.classList.add('noimg');this.remove()\"", s)
        self.assertIn(".hjthumb.noimg .hjico{display:block}", s)
        self.assertIn("/^(https?:\\/\\/|\\/api\\/)/i.test(j.thumb)", s)
        # 逐项取消：分P/合集条目、预览灯箱、yt 单条、音频
        self.assertIn("cab.className = 'mini-btn pdl-cancel'", s)
        self.assertIn("cab.className = 'mini-btn ml-cancel'", s)
        self.assertIn("' · 点此取消'", s)
        self.assertIn("if (t.state === 'canceled') { const ce = new Error('已取消'); ce.canceled = true; return reject(ce); }", s)
        self.assertIn("btn.textContent = '已取消'", s)
        self.assertIn("ptxt.textContent = '已取消'", s)
        # 空闲时也持续低频轮询；自动纳入的主页 yt / 音频任务完成后保留结果卡片；内容不变不重建 DOM
        self.assertIn("HJ.timer = setTimeout(hjTick, show.some(j => j.status === 'queued' || j.status === 'running') ? 600 : 2500)", s)
        self.assertIn("if (HJ.ids.indexOf(j.id) < 0) HJ.ids.unshift(j.id);", s)
        self.assertIn("if (html !== HJ_HTML) { HJ_HTML = html; host.innerHTML = html; }", s)
        self.assertIn("hjKick(); poll();", s)
        self.assertGreaterEqual(s.count("hjKick(); poll();"), 2)

    def test_batch_queue_thumb_contract(self):
        s = self.read("batch.html")
        self.assertIn("class=\"qth\"", s)
        self.assertIn("qth.noimg", s)
        self.assertIn("thumb: item.thumbnail || r.cover || ''", s)
        self.assertIn("thumb: (g.children[0] && g.children[0].thumb)", s)
        # 已勾选内容缺少必要选择时给出明确原因，不静默丢弃
        self.assertIn("if (g.errors && g.errors.length) { fail++; if (!firstErr) firstErr = g.errors.join('；'); continue; }", s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
