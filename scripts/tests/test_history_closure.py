#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-03-03 · 下载历史与文件闭环测试（真实 Flask 路由 + 真实历史读写 + 临时文件）

仅 mock 外部依赖（vendor HTTP / Popen）。不联网、不真实下载。
"""
import glob
import os
import shutil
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


class Resp:
    def __init__(self, content=b"VIDEO", status=200, ctype="video/mp4"):
        self.status_code = status
        self.headers = {"Content-Type": ctype}
        self.content = content

    def iter_content(self, n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class HistoryBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_hc_")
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
        with q.JOBS_LOCK:
            q.JOBS.clear()
            q.JOBS_ORDER.clear()
        with q.YT_LOCK:
            q.YT_TASKS.clear()
        with q.HIST_LOCK:
            q._hist_save([])

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data=b"x"):
        p = os.path.join(self.dl, rel) if not os.path.isabs(rel) else rel
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        return p

    def add(self, **rec):
        return q._hist_add(rec)

    def list_hist(self):
        return {x["id"]: x for x in self.c.get("/api/history").get_json()["items"]}


class TestJobsHistoryById(HistoryBase):
    def _run_vendor(self, name="测试", url="https://cdn.example/v.mp4"):
        def get(u, **kw):
            return Resp(b"VIDEOCONTENT")
        with mock.patch.object(q.requests, "get", get):
            r = self.c.post("/api/jobs", json={"kind": "vendor", "title": name, "platform": "抖音", "url": url,
                                                "filename": name, "quality": "1080P"})
            jid = r.get_json()["job"]["id"]
            end = time.time() + 8
            while time.time() < end:
                if (q.JOBS.get(jid) or {}).get("status") in ("done", "error"):
                    break
                time.sleep(0.04)
        return jid

    def test_jobs_video_history_open_and_download_by_id(self):
        jid = self._run_vendor("抖音视频")
        self.assertEqual(q.JOBS[jid]["status"], "done")
        rows = self.list_hist()
        self.assertEqual(len(rows), 1)
        rec = rows[jid]
        self.assertTrue(rec["exists"])
        self.assertEqual(rec["kind"], "video")
        self.assertEqual(rec["size"], len(b"VIDEOCONTENT"))
        # 打开位置：按 ID 查服务端记录
        calls = []
        with mock.patch.object(q.subprocess, "Popen", lambda args: calls.append(args)):
            r = self.c.post("/api/history/open", json={"id": jid})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(len(calls), 1)
        self.assertIn(q.JOBS[jid]["path"], calls[0])
        # 重新下载：按 ID 返回真实文件
        d = self.c.get("/api/history/download?id=" + jid)
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.data, b"VIDEOCONTENT")
        # 只传 path 不传 id 不被接受
        r0 = self.c.post("/api/history/open", json={"path": "/etc/passwd"})
        self.assertEqual(r0.status_code, 404)
        d0 = self.c.get("/api/history/download?path=/etc/passwd")
        self.assertEqual(d0.status_code, 404)

    def test_job_open_endpoint_by_id(self):
        jid = self._run_vendor("打开测试")
        calls = []
        with mock.patch.object(q.subprocess, "Popen", lambda args: calls.append(args)):
            r = self.c.post("/api/jobs/%s/open" % jid)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(calls), 1)
        # 非允许目录的 job.path 不打开
        with q.JOBS_LOCK:
            q.JOBS["evil"] = {"id": "evil", "kind": "vendor", "status": "done", "path": "/etc/passwd", "title": "x"}
        r2 = self.c.post("/api/jobs/evil/open")
        self.assertEqual(r2.status_code, 400)

    def test_legacy_cache_file_record_by_id(self):
        with open(os.path.join(self.cache, "oldfile.mp4"), "wb") as f:
            f.write(b"OLD")
        self.add(id="legacy1", file="oldfile.mp4", name="旧视频.mp4", title="旧视频", platform="YouTube",
                 size=3, at=1700000000, kind="video")
        rows = self.list_hist()
        self.assertTrue(rows["legacy1"]["exists"])
        d = self.c.get("/api/history/download?id=legacy1")
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.data, b"OLD")
        with mock.patch.object(q.subprocess, "Popen", lambda args: None):
            r = self.c.post("/api/history/open", json={"id": "legacy1"})
        self.assertTrue(r.get_json()["ok"])

    def test_missing_file_explicit_reason_and_source_url(self):
        self.add(id="gone1", path=os.path.join(self.dl, "gone.mp4"), name="gone.mp4", title="gone",
                 platform="抖音", source_url="https://v.douyin.com/abc/", at=int(time.time()), kind="video")
        rows = self.list_hist()
        self.assertFalse(rows["gone1"]["exists"])
        self.assertEqual(rows["gone1"]["missing_reason"], "文件已清理")
        r = self.c.post("/api/history/open", json={"id": "gone1"})
        self.assertEqual(r.status_code, 404)
        d = self.c.get("/api/history/download?id=gone1")
        self.assertEqual(d.status_code, 404)
        j = d.get_json()
        self.assertFalse(j["ok"])
        self.assertIn("重新解析", j["error"])
        self.assertEqual(j["source_url"], "https://v.douyin.com/abc/")

    def test_old_record_without_source_explains(self):
        self.add(id="gone2", path=os.path.join(self.dl, "gone2.mp4"), name="g.mp4", kind="video")
        d = self.c.get("/api/history/download?id=gone2")
        self.assertEqual(d.status_code, 404)
        self.assertIn("重新解析", d.get_json()["error"])


class TestImagesDirHistory(HistoryBase):
    def test_dir_record_exists_download_rejected_and_safe_delete(self):
        folder = os.path.join(self.dl, "我的图集")
        os.makedirs(folder)
        for fn, data in (("01.jpg", b"A"), ("02.png", b"BB")):
            with open(os.path.join(folder, fn), "wb") as f:
                f.write(data)
        with open(os.path.join(folder, "note.txt"), "wb") as f:
            f.write(b"user note")
        self.add(id="imgs1", path=folder, name="我的图集/", title="我的图集", platform="小红书",
                 at=int(time.time()), kind="images")
        rows = self.list_hist()
        r0 = rows["imgs1"]
        self.assertTrue(r0["exists"])
        self.assertTrue(r0["is_dir"])
        self.assertEqual(r0["file_count"], 3)
        # 目录不能作为单文件重新下载，但给出明确原因
        d = self.c.get("/api/history/download?id=imgs1")
        self.assertEqual(d.status_code, 409)
        self.assertIn("图集文件夹", d.get_json()["error"])
        with mock.patch.object(q.subprocess, "Popen", lambda args: None):
            self.assertEqual(self.c.post("/api/history/open", json={"id": "imgs1"}).status_code, 200)
        # 删除：只删图片，保留用户文件，目录保留并提示
        with mock.patch.object(q.subprocess, "Popen", lambda args: None):
            r = self.c.post("/api/history/delete", json={"id": "imgs1"})
        self.assertEqual(r.status_code, 200)
        out = r.get_json()
        self.assertEqual(out["removed"], 2)
        self.assertEqual(out["kept"], 1)
        self.assertIn("非图集文件", out["note"])
        self.assertTrue(os.path.isdir(folder))
        self.assertEqual(os.listdir(folder), ["note.txt"])
        self.assertEqual(self.list_hist(), {})

    def test_dir_with_only_images_deleted_and_folder_removed(self):
        folder = os.path.join(self.dl, "纯图集")
        os.makedirs(folder)
        with open(os.path.join(folder, "01.jpg"), "wb") as f:
            f.write(b"A")
        self.add(id="imgs2", path=folder, name="纯图集/", kind="images", at=int(time.time()))
        r = self.c.post("/api/history/delete", json={"id": "imgs2"})
        self.assertTrue(r.get_json()["ok"])
        self.assertFalse(os.path.exists(folder))


class TestPathSecurity(HistoryBase):
    def test_path_outside_allowed_roots_not_accessible_or_deletable(self):
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "wb") as f:
            f.write(b"secret")
        self.add(id="out1", path=outside, name="outside.txt", kind="video", at=int(time.time()))
        rows = self.list_hist()
        self.assertFalse(rows["out1"]["exists"])
        self.assertIn("不在当前下载目录或缓存中", rows["out1"]["missing_reason"])
        self.assertEqual(self.c.post("/api/history/open", json={"id": "out1"}).status_code, 400)
        self.assertEqual(self.c.get("/api/history/download?id=out1").status_code, 400)
        r = self.c.post("/api/history/delete", json={"id": "out1"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(os.path.exists(outside), "不能删允许目录外的文件")
        # 旧 /api/reveal 对任意路径同样拒绝
        r2 = self.c.post("/api/reveal", json={"path": outside})
        self.assertEqual(r2.status_code, 400)

    def test_traversal_path_rejected(self):
        evil = os.path.join(self.dl, "..", "..", "etc", "passwd")
        self.add(id="trav1", path=evil, name="passwd", kind="video", at=int(time.time()))
        rows = self.list_hist()
        self.assertFalse(rows["trav1"]["exists"])
        self.assertIn("不在当前下载目录", rows["trav1"]["missing_reason"])
        self.assertEqual(self.c.post("/api/history/open", json={"id": "trav1"}).status_code, 400)
        self.assertEqual(self.c.get("/api/history/download?id=trav1").status_code, 400)
        # file 字段只取 basename，不能借 file 穿越
        self.add(id="trav2", file="../../etc/passwd", name="passwd", kind="video")
        rows = self.list_hist()
        self.assertFalse(rows["trav2"]["exists"])
        self.assertEqual(rows["trav2"]["missing_reason"], "文件已清理")

    def test_delete_only_recorded_file(self):
        f1 = self.write("keep.mp4", b"1")
        f2 = self.write("other.mp4", b"2")
        self.add(id="df1", path=f1, name="keep.mp4", kind="video", at=int(time.time()))
        r = self.c.post("/api/history/delete", json={"id": "df1"})
        self.assertTrue(r.get_json()["ok"])
        self.assertFalse(os.path.exists(f1))
        self.assertTrue(os.path.exists(f2))


class TestDuplicateProtection(HistoryBase):
    def test_hist_add_dedupe_same_task_and_path(self):
        p = self.write("a.mp4")
        self.add(id="same1", path=p, name="a.mp4", kind="video")
        self.add(id="same1", path=p, name="a.mp4", kind="video")
        self.add(id="same1", path=p, name="a.mp4", kind="video")
        self.assertEqual(len(q._hist_load()), 1)

    def test_same_task_different_paths_get_unique_record_ids(self):
        p1 = self.write("p1.mp4")
        p2 = self.write("p2.mp4")
        r1 = self.add(id="jidX", task_id="jidX", path=p1, name="p1.mp4", kind="video")
        r2 = self.add(id="jidX", task_id="jidX", path=p2, name="p2.mp4", kind="video")
        self.assertEqual(r1["id"], "jidX")
        self.assertEqual(r2["id"], "jidX-2")
        self.assertEqual(r2["task_id"], "jidX")
        rows = self.list_hist()
        self.assertEqual(len(rows), 2)
        # 删除其中一个记录不影响另一个
        self.c.post("/api/history/delete", json={"id": "jidX-2"})
        rows2 = self.list_hist()
        self.assertIn("jidX", rows2)
        self.assertNotIn("jidX-2", rows2)
        self.assertTrue(os.path.exists(p1))
        self.assertFalse(os.path.exists(p2))

    def test_finish_job_ok_twice_no_duplicate_history(self):
        p = self.write("x.mp4", b"123")
        with q.JOBS_LOCK:
            q.JOBS["j1"] = {"id": "j1", "kind": "vendor", "status": "running", "parent_id": "", "item_id": "video-0",
                            "source_url": "https://x", "selected_variant": "1080P"}
        q._finish_job_ok("j1", p, "x.mp4", "抖音", "标题", "video", 3)
        q._finish_job_ok("j1", p, "x.mp4", "抖音", "标题", "video", 3)
        hist = q._hist_load()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["selected_variant"], "1080P")
        self.assertEqual(hist[0]["task_id"], "j1")


class TestMainHistoryStatic(unittest.TestCase):
    def test_records_page_no_unsafe_file_params(self):
        with open(os.path.join(ROOT, "app", "static", "records.html"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("data-id=", src)
        self.assertIn("/api/history/open", src)
        self.assertIn("/api/history/download?id=", src)
        self.assertNotIn("data-f=", src)
        self.assertNotIn("/api/local?", src)
        self.assertNotIn("/api/reveal", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
