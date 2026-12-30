#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-04-02 · 边界验证与小问题收束测试
- A：B站分P 任务单 P 取消（其他 P 继续、计数/历史正确）
- B：文件与下载故障注入（目录不可写、同名冲突、超长文件名、写入失败/磁盘满模拟、合并失败残件清理、已有文件不被误删）
- 交互：ZIP 父任务文案、入队后不可切换下载方式
真实 Flask test_client + 真实 JOBS 执行；仅 mock 外部 HTTP / bili 流 / ffmpeg 子进程。
"""
import glob
import os
import sys
import tempfile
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
        self.tmp = tempfile.mkdtemp(prefix="qy_0402_")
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
        try:
            os.chmod(self.dl, 0o755)
        except OSError:
            pass
        for p in reversed(self._patches):
            p.stop()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)


# --------------------------- A. B站分P 单 P 取消 ---------------------------
class TestBiliPerPageCancel(Base):
    def _fake_env(self, delay=0.03, steps=12):
        class Cancelled(Exception):
            pass

        def fake_streams(bvid, cid, fresh=False):
            return {"videos": [{"id": 80}], "audios": []}

        def fake_pick(s, quality, codec, strict=True):
            return {"video": {"url": "http://x/v", "backups": []}, "audio": None, "durl": True,
                    "audio_aac": False, "label": "1080P", "codec": "AVC", "qn": 80, "codec_id": 7}

        def fake_dl(urls, path, cb=None, should_stop=None):
            with open(path, "wb") as f:
                for k in range(steps):
                    if should_stop and should_stop():
                        raise q._BiliCancelled("cancelled")
                    f.write(b"D" * 512)
                    if cb:
                        cb(k + 1, steps)
                    time.sleep(delay)

        def fake_run(cmd, **kw):
            with open(cmd[-1], "wb") as f:
                f.write(b"OUT" * 64)
            return types.SimpleNamespace(returncode=0, stderr=b"")

        return fake_streams, fake_pick, fake_dl, fake_run

    def _start(self, n=2, kind_body=None):
        r = self.c.post("/api/jobs", json=kind_body or {
            "kind": "bili", "bvid": "BV1xx411c7mD", "title": "分P测试", "platform": "哔哩哔哩",
            "quality": "1080p", "codec": "avc", "audio": "m4a",
            "pages": [{"i": i + 1, "cid": 1000 + i, "title": "P%d" % (i + 1)} for i in range(n)]})
        self.assertEqual(r.status_code, 200)
        return r.get_json()["job"]["id"]

    def _wait_items(self, jid, n, timeout=6):
        end = time.time() + timeout
        while time.time() < end:
            with q.JOBS_LOCK:
                j = dict(q.JOBS.get(jid) or {})
            items = list(j.get("items") or [])
            if len(items) >= n:
                return items
            time.sleep(0.03)
        return []

    def test_cancel_one_part_others_finish(self):
        fs, fp, fd, fr = self._fake_env()
        with mock.patch.object(q, "_bili_streams", fs), \
             mock.patch.object(q, "_bili_pick", fp), \
             mock.patch.object(q, "_bili_dl_stream", fd), \
             mock.patch.object(q, "_ffmpeg_bin", lambda: "ffmpeg"), \
             mock.patch.object(q.subprocess, "run", fr):
            jid = self._start(3)
            items = self._wait_items(jid, 3)
            self.assertEqual(len(items), 3)
            time.sleep(0.12)
            # 单独取消 P2（item i=2）
            r = self.c.post("/api/jobs/" + jid + "/cancel", json={"item": 2})
            d = r.get_json()
            self.assertTrue(d.get("ok"))
            self.assertTrue(d.get("canceling"))
            self.assertEqual(d.get("item"), 2)
            with q.JOBS_LOCK:
                jj = q.JOBS[jid]
                self.assertFalse(jj.get("cancel"), "单 P 取消不应把整任务标为取消")
                self.assertTrue([x for x in jj["items"] if x["i"] == 2][0].get("cancel"))
                self.assertFalse([x for x in jj["items"] if x["i"] == 1][0].get("cancel"))
            j = wait_job(jid)
            by = {x["i"]: x for x in j["items"]}
            self.assertEqual(by[1]["state"], "done")
            self.assertEqual(by[2]["state"], "cancelled")
            self.assertEqual(by[3]["state"], "done")
            self.assertEqual((j.get("done"), j.get("failed")), (2, 0))
            # 只取消部分分 P、其余都成功：父任务按「已完成」收尾并标明取消数（不把整组误报为已取消）
            self.assertEqual(j.get("status"), "done")
            self.assertIn("完成 2 / 3（取消 1）", j.get("message") or "")
            # 视图计数
            g = self.c.get("/api/bili/batch/" + jid).get_json()
            self.assertEqual(g["done"], 2)
            self.assertEqual(g["cancelled"], 1)
            self.assertEqual(g["failed"], 0)
            # 历史只有 2 条（取消的分P不写历史）
            hist = q._hist_load()
            self.assertEqual(len(hist), 2)

    def test_whole_job_cancel_still_canceled(self):
        fs, fp, fd, fr = self._fake_env(delay=0.05, steps=20)
        with mock.patch.object(q, "_bili_streams", fs), \
             mock.patch.object(q, "_bili_pick", fp), \
             mock.patch.object(q, "_bili_dl_stream", fd), \
             mock.patch.object(q, "_ffmpeg_bin", lambda: "ffmpeg"), \
             mock.patch.object(q.subprocess, "run", fr):
            jid = self._start(2)
            self._wait_items(jid, 2)
            time.sleep(0.1)
            r = self.c.post("/api/jobs/" + jid + "/cancel", json={})
            self.assertTrue(r.get_json().get("canceling"))
            j = wait_job(jid)
            self.assertEqual(j.get("status"), "canceled")
            self.assertIn("已取消", j.get("message") or "")
            self.assertEqual(q._hist_load(), [])

    def test_cancel_item_validation(self):
        fs, fp, fd, fr = self._fake_env(delay=0.01, steps=4)
        with mock.patch.object(q, "_bili_streams", fs), \
             mock.patch.object(q, "_bili_pick", fp), \
             mock.patch.object(q, "_bili_dl_stream", fd), \
             mock.patch.object(q, "_ffmpeg_bin", lambda: "ffmpeg"), \
             mock.patch.object(q.subprocess, "run", fr):
            jid = self._start(2)
            self._wait_items(jid, 2)
            r = self.c.post("/api/jobs/" + jid + "/cancel", json={"item": 99})
            self.assertEqual(r.status_code, 404)
            r2 = self.c.post("/api/jobs/" + jid + "/cancel", json={"item": "abc"})
            self.assertEqual(r2.status_code, 400)
            j = wait_job(jid)
            self.assertEqual(j["status"], "done")
            # 完成后再取消返回 already_finished，不覆盖
            r3 = self.c.post("/api/jobs/" + jid + "/cancel", json={"item": 1})
            self.assertTrue(r3.get_json().get("already_finished"))
            with q.JOBS_LOCK:
                self.assertEqual(q.JOBS[jid]["status"], "done")


# --------------------------- B. 文件 / 下载故障注入 ---------------------------
class TestFaultInjection(Base):
    def _create(self, body):
        r = self.c.post("/api/jobs", json=body)
        return r.status_code, r.get_json()

    def test_download_dir_not_writable(self):
        keep = os.path.join(self.dl, "已有文件.mp4")
        with open(keep, "wb") as f:
            f.write(b"KEEP")
        os.chmod(self.dl, 0o555)
        try:
            with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"NEW" * 100)):
                code, d = self._create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                        "filename": "v.mp4", "title": "v"})
                self.assertEqual(code, 200)
                j = wait_job(d["job"]["id"])
                pub = self.c.get("/api/jobs/" + d["job"]["id"]).get_json()["job"]
                self.assertEqual(pub["status"], "failed")
                self.assertTrue(pub["error"])
                self.assertIn("下载目录", pub["error"])
                self.assertEqual(q._hist_load(), [])
                with open(keep, "rb") as f:
                    self.assertEqual(f.read(), b"KEEP")
        finally:
            os.chmod(self.dl, 0o755)

    def test_disk_full_during_write_cleans_partial(self):
        # 写入阶段抛 ENOSPC：任务失败、无半成品残留、已有文件不受影响
        keep = os.path.join(self.dl, "保留.mp4")
        with open(keep, "wb") as f:
            f.write(b"KEEP")

        class BigResp(Resp):
            def iter_content(self, n):
                yield b"A" * (128 * 1024)

        real_fdopen = os.fdopen

        class FullFile(object):
            def __init__(self, f):
                self._f = f

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self._f.close()

            def write(self, b):
                raise OSError(28, "No space left on device")

            def close(self):
                self._f.close()

        def fake_fdopen(fd, mode):
            return FullFile(real_fdopen(fd, mode))

        with mock.patch.object(q.requests, "get", lambda url, **kw: BigResp(b"")), \
             mock.patch.object(q.os, "fdopen", fake_fdopen):
            code, d = self._create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                    "filename": "diskfull.mp4", "title": "diskfull"})
            self.assertEqual(code, 200)
            j = wait_job(d["job"]["id"])
            pub = self.c.get("/api/jobs/" + d["job"]["id"]).get_json()["job"]
            self.assertEqual(pub["status"], "failed")
            self.assertIn("磁盘空间不足", pub["error"])
            self.assertEqual(q._hist_load(), [])
            leftovers = [x for x in os.listdir(self.dl) if x.startswith("diskfull")]
            self.assertEqual(leftovers, [], "失败后不应留下半成品")
            with open(keep, "rb") as f:
                self.assertEqual(f.read(), b"KEEP")

    def test_same_name_conflict_keeps_both_files(self):
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"ONE")):
            _, d1 = self._create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                  "filename": "同名.mp4", "title": "同名"})
            wait_job(d1["job"]["id"])
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"TWO")):
            _, d2 = self._create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                  "filename": "同名.mp4", "title": "同名"})
            wait_job(d2["job"]["id"])
        names = sorted(os.listdir(self.dl))
        self.assertEqual(names, ["同名 (2).mp4", "同名.mp4"])
        with open(os.path.join(self.dl, "同名.mp4"), "rb") as f:
            self.assertEqual(f.read(), b"ONE")
        with open(os.path.join(self.dl, "同名 (2).mp4"), "rb") as f:
            self.assertEqual(f.read(), b"TWO")

    def test_very_long_filename_saved_safely(self):
        long_name = ("超长标题" * 60) + ".mp4"
        with mock.patch.object(q.requests, "get", lambda url, **kw: Resp(b"LONG")):
            code, d = self._create({"kind": "vendor", "url": "https://cdn.example.com/v.mp4",
                                    "filename": long_name, "title": "超长标题"})
            self.assertEqual(code, 200)
            j = wait_job(d["job"]["id"])
            self.assertEqual(j["status"], "done")
            files = os.listdir(self.dl)
            self.assertEqual(len(files), 1)
            self.assertLessEqual(len(files[0].encode("utf-8")), 255)
            self.assertTrue(files[0].endswith(".mp4"))
            self.assertEqual(len(q._hist_load()), 1)

    def test_bili_merge_failure_cleans_partial_output(self):
        class Cancelled(Exception):
            pass

        def fake_streams(bvid, cid, fresh=False):
            return {"videos": [{"id": 80}], "audios": []}

        def fake_pick(s, quality, codec, strict=True):
            return {"video": {"url": "http://x/v", "backups": []}, "audio": None, "durl": True,
                    "audio_aac": False, "label": "1080P", "codec": "AVC", "qn": 80, "codec_id": 7}

        def fake_dl(urls, path, cb=None, should_stop=None):
            with open(path, "wb") as f:
                f.write(b"D" * 1024)
            if cb:
                cb(1, 1)

        def bad_run(cmd, **kw):
            with open(cmd[-1], "wb") as f:
                f.write(b"PARTIAL")      # ffmpeg 写了半成品后失败
            return types.SimpleNamespace(returncode=1, stderr=b"merge failed")

        keep = os.path.join(self.dl, "keep.mp4")
        with open(keep, "wb") as f:
            f.write(b"KEEP")
        with mock.patch.object(q, "_bili_streams", fake_streams), \
             mock.patch.object(q, "_bili_pick", fake_pick), \
             mock.patch.object(q, "_bili_dl_stream", fake_dl), \
             mock.patch.object(q, "_ffmpeg_bin", lambda: "ffmpeg"), \
             mock.patch.object(q.subprocess, "run", bad_run):
            r = self.c.post("/api/jobs", json={"kind": "bili", "bvid": "BV1xx411c7mD", "title": "合并失败",
                                               "quality": "1080p", "codec": "avc", "audio": "m4a",
                                               "pages": [{"i": 1, "cid": 1001, "title": "P1"}]})
            self.assertEqual(r.status_code, 200)
            jid = r.get_json()["job"]["id"]
            j = wait_job(jid)
            it = (j.get("items") or [{}])[0]
            self.assertEqual(it.get("state"), "failed")
            self.assertEqual(it.get("error_code"), "MERGE_FAILED")
            self.assertTrue(it.get("error"))
            self.assertEqual(j.get("status"), "error")
            self.assertEqual(q._hist_load(), [], "合并失败不应写历史")
            self.assertEqual(sorted(os.listdir(self.dl)), ["keep.mp4"], "半成品应被清理，已有文件保留")
            # 工作目录（分片）已清理
            wd = os.path.join(self.cache, "bili_batch", jid)
            self.assertFalse(os.path.exists(wd))

    def test_parallel_jobs_isolated_on_failure(self):
        def fake_get(url, **kw):
            if "bad" in str(url):
                raise OSError(28, "No space left on device")
            return Resp(b"OK" * 100)
        with mock.patch.object(q.requests, "get", fake_get):
            code, d = self._create({"kind": "group", "title": "隔离", "children": [
                {"kind": "vendor", "title": "好", "url": "https://cdn.example.com/good.mp4", "filename": "好"},
                {"kind": "vendor", "title": "坏", "url": "https://cdn.example.com/bad.mp4", "filename": "坏"},
            ]})
            self.assertEqual(code, 200)
            gid = d["job"]["id"]
            time.sleep(0.05)
            p = wait_job(gid)
            self.assertEqual(p["status"], "partial")
            g = self.c.get("/api/jobs/" + gid).get_json()
            sts = sorted(c["status"] for c in g["children"])
            self.assertEqual(sts, ["done", "failed"])
            self.assertEqual(len(q._hist_load()), 1)


# --------------------------- 交互 / 文案契约 ---------------------------
class TestInteractionContracts(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(APP_DIR, "static", name), encoding="utf-8") as f:
            return f.read()

    def test_zip_parent_text_contract(self):
        b = self.read("batch.html")
        self.assertIn("ZIP 已生成", b)
        self.assertIn("j.group_mode === 'zip'", b)
        self.assertIn("j.mode === 'zip'", b)
        s = self.read("index.html")
        self.assertIn("ZIP 已生成", s)
        # 后端 _job_pub 暴露 group_mode / mode
        with open(os.path.join(APP_DIR, "qingying_web.py"), encoding="utf-8") as f:
            qs = f.read()
        self.assertIn('out["group_mode"] = j.get("group_mode") or ""', qs)
        self.assertIn('out["mode"] = j.get("mode") or ""', qs)

    def test_queued_gallery_hint_contract(self):
        b = self.read("batch.html")
        self.assertIn("任务已加入队列。如需更改下载方式，请重新解析。", b)
        self.assertIn("if (it.queued) { toast('任务已加入队列。如需更改下载方式，请重新解析。'); return; }", b)

    def test_bili_plan_per_part_cancel_contract(self):
        s = self.read("index.html")
        self.assertIn('data-bci="${it.i}"', s)
        self.assertIn("jpost('/api/jobs/' + jid + '/cancel', {item: +cb.dataset.bci})", s)
        self.assertIn("取消 ' + b.cancelled", s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
