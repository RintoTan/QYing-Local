#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WIN-05-FIX · 集中修复回归（D1 B站重试 / D4 锁冲突提示 / D5 状态口径 / D6 历史路径与删除范围）

真实 Flask test_client + 真实 JOBS / 历史 / 锁逻辑；只 mock 外部执行线程（_run_job / _run_group_job）与网络。
D2/D3（更新窗口文案与换行）属于 C# 启动器 UI，这里只做源码契约核对；真实界面证据见 WIN-05-FIX 报告。
"""
import glob
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APP_DIR = os.path.join(ROOT, "app")
try:
    import flask  # noqa: F401
    import requests  # noqa: F401
except ImportError:
    _sp = glob.glob(os.path.join(APP_DIR, ".venv", "Lib", "site-packages")) + \
          glob.glob(os.path.join(APP_DIR, ".venv", "lib", "python*", "site-packages"))
    if _sp:
        sys.path.insert(0, _sp[0])
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import qingying_web as q  # noqa: E402


class FixBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="qy_fix_")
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
        with q._TASK_GATE:
            q._UPDATE_GATE.update({"active": False, "token": "", "owner": "", "pid": 0, "acquired_at": 0.0})
            q._SYNC_TASKS.clear()
        with q.HIST_LOCK:
            q._hist_save([])

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add_job(self, j):
        with q.JOBS_LOCK:
            q.JOBS[j["id"]] = j
            q.JOBS_ORDER.insert(0, j["id"])
        return j

    def bili_old(self, jid="oldbili01", status="error", states=("failed", "failed", "done"), attempt=0):
        items = []
        for n, st in enumerate(states, start=1):
            items.append({"i": n, "cid": 1000 + n, "title": "P%d 标题" % n, "duration": 60 * n,
                          "state": st, "percent": 100 if st == "done" else 0,
                          "error": "这一 P 没有 1080P" if st == "failed" else "",
                          "error_code": "QUALITY_MISMATCH" if st == "failed" else ""})
        j = {"id": jid, "kind": "bili", "title": "测试合集", "bvid": "BV14u41147YH", "platform": "哔哩哔哩",
             "quality": "480p", "codec": "avc", "audio": "m4a", "audio_only": False,
             "status": status, "progress": 100, "message": "", "error": "", "error_code": "",
             "items": items, "attempt": attempt, "retry_of": "", "parent_id": "", "item_id": "",
             "createdAt": 1, "created_at": 1, "finishedAt": 2, "finished_at": 2, "cancel": False,
             "superseded": False, "source_url": "", "selected_variant": ""}
        return j


# ----------------------------- FIX-01 / D1：B站任务重试 -----------------------------
class TestD1BiliRetry(FixBase):
    def test_build_retry_spec_uses_items_not_pages(self):
        old = self.bili_old(states=("failed", "failed", "done"))
        spec, err = q._build_retry_spec(dict(old))
        self.assertEqual(err, "")
        self.assertEqual(spec["kind"], "bili")
        self.assertNotIn("items", spec)
        self.assertEqual([p["i"] for p in spec["pages"]], [1, 2], "只重试失败 / 取消的分 P，成功的不重复下载")
        self.assertEqual([p["cid"] for p in spec["pages"]], [1001, 1002])
        self.assertEqual(spec["pages"][0]["title"], "P1 标题")
        self.assertEqual(spec["quality"], "480p")
        self.assertEqual(spec["codec"], "avc")
        self.assertEqual(spec["audio"], "m4a")
        self.assertTrue(spec["fresh_streams"])
        kind = spec.pop("kind")
        nj = q._new_job_record(kind, spec)
        self.assertEqual(len(nj["items"]), 2)
        self.assertEqual([x["state"] for x in nj["items"]], ["pending", "pending"])
        self.assertEqual([x["cid"] for x in nj["items"]], [1001, 1002])

    def test_build_retry_spec_canceled_items(self):
        old = self.bili_old(status="canceled", states=("done", "cancelled", "cancelled"))
        spec, err = q._build_retry_spec(dict(old))
        self.assertEqual(err, "")
        self.assertEqual([p["i"] for p in spec["pages"]], [2, 3])

    def test_build_retry_spec_nothing_to_retry(self):
        old = self.bili_old(status="done", states=("done", "done"))
        spec, err = q._build_retry_spec(dict(old))
        self.assertIsNone(spec)
        self.assertIn("没有需要重试的分 P", err)

    def test_retry_api_on_failed_bili_job(self):
        old = self.bili_old(states=("failed", "failed"))
        self.add_job(old)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        d = r.get_json()
        self.assertTrue(d["ok"])
        nj = d["job"]
        self.assertEqual(nj["retry_of"], "oldbili01")
        self.assertEqual(nj["attempt"], 1)
        self.assertEqual(nj["status"], "queued")
        with q.JOBS_LOCK:
            newrec = q.JOBS[nj["id"]]
            oldrec = q.JOBS["oldbili01"]
        self.assertEqual([x["cid"] for x in newrec["items"]], [1001, 1002])
        self.assertTrue(oldrec.get("superseded"), "全部失败 / 取消的旧任务被整代替换 → superseded")
        # 新任务还能看到 retry_of 指向旧任务
        g = self.c.get("/api/jobs/" + nj["id"]).get_json()["job"]
        self.assertEqual(g["retry_of"], "oldbili01")
        self.assertEqual(g["attempt"], 1)

    def test_retry_api_partial_done_keeps_old_generation_visible(self):
        old = self.bili_old(status="done", states=("done", "failed", "done"))
        old["message"] = "完成 2 / 3，失败 1"
        self.add_job(old)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        nj = r.get_json()["job"]
        with q.JOBS_LOCK:
            newrec = q.JOBS[nj["id"]]
            oldrec = q.JOBS["oldbili01"]
        self.assertEqual([x["i"] for x in newrec["items"]], [2], "只重建失败的那个分 P")
        self.assertFalse(oldrec.get("superseded"), "旧任务还有成功分 P → 不隐藏旧记录")
        lst = self.c.get("/api/jobs").get_json()["items"]
        ids = [x["id"] for x in lst]
        self.assertIn("oldbili01", ids)
        self.assertIn(nj["id"], ids)

    def test_retry_api_rejects_done_bili_without_failures(self):
        self.add_job(self.bili_old(status="done", states=("done", "done")))
        r = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r.status_code, 400)
        self.assertIn("没有需要重试的分 P", r.get_json()["error"])

    def test_retry_of_group_with_bili_child(self):
        pg = {"id": "grp01", "kind": "group", "title": "批量", "status": "partial", "progress": 100,
              "children": ["childb", "childv"], "group_type": "general", "group_mode": "files",
              "attempt": 0, "retry_of": "", "superseded": False, "createdAt": 1}
        cb = self.bili_old(jid="childb", status="error", states=("failed",))
        cb["parent_id"] = "grp01"
        cv = {"id": "childv", "kind": "vendor", "title": "v", "status": "done", "url": "https://x/v.mp4",
              "parent_id": "grp01", "attempt": 0, "retry_of": "", "superseded": False, "createdAt": 1}
        self.add_job(pg)
        self.add_job(cb)
        self.add_job(cv)
        with mock.patch.object(q, "_run_job", lambda jid: None), \
             mock.patch.object(q, "_run_group_job", lambda gid: None):
            r = self.c.post("/api/jobs/grp01/retry", json={})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        d = r.get_json()
        self.assertEqual(len(d["retried"]), 1)
        with q.JOBS_LOCK:
            newrec = q.JOBS[d["retried"][0]]
        self.assertEqual(newrec["kind"], "bili")
        self.assertEqual(newrec["retry_of"], "childb")
        self.assertEqual([x["cid"] for x in newrec["items"]], [1001])


# ----------------------------- D1 补充：重复重试的幂等边界 -----------------------------
class TestD1RetryIdempotency(FixBase):
    def test_partial_bili_second_retry_on_old_is_blocked(self):
        old = self.bili_old(status="done", states=("done", "cancelled"))
        self.add_job(old)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r1 = self.c.post("/api/jobs/oldbili01/retry", json={})
            self.assertEqual(r1.status_code, 200, r1.get_data(as_text=True))
            new_id = r1.get_json()["job"]["id"]
            n_after_first = len(q.JOBS)
            # 旧任务再次重试：不得再给同一个分 P 生成代次
            r2 = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r2.status_code, 400)
        self.assertIn("已由重试任务接替", r2.get_json()["error"])
        self.assertEqual(len(q.JOBS), n_after_first, "第二次重试不得创建任何新任务")
        with q.JOBS_LOCK:
            oi = q.JOBS["oldbili01"]["items"]
            p2 = [x for x in oi if x["i"] == 2][0]
            self.assertEqual(p2.get("retried_by"), new_id)
            self.assertEqual(p2.get("state"), "cancelled", "旧记录保持原状态，仅加 retried_by 关联")
        self.assertFalse(self.c.get("/api/jobs/oldbili01").get_json()["job"]["retryable"])
        self.assertFalse(self.c.get("/api/jobs").get_json()["items"][-1]["retryable"])
        # 新的重试任务（正在跑）也不可重试
        self.assertFalse(self.c.get("/api/jobs/" + new_id).get_json()["job"]["retryable"])

    def test_superseded_generation_cannot_be_retried_again(self):
        old = self.bili_old(states=("failed",))
        self.add_job(old)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r1 = self.c.post("/api/jobs/oldbili01/retry", json={})
            self.assertEqual(r1.status_code, 200)
            with q.JOBS_LOCK:
                self.assertTrue(q.JOBS["oldbili01"]["superseded"])
            n = len(q.JOBS)
            r2 = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r2.status_code, 400)
        self.assertEqual(len(q.JOBS), n)
        self.assertFalse(self.c.get("/api/jobs/oldbili01").get_json()["job"]["retryable"])

    def test_retry_chain_stays_on_new_generation(self):
        old = self.bili_old(states=("failed",))
        self.add_job(old)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r1 = self.c.post("/api/jobs/oldbili01/retry", json={})
            j1 = r1.get_json()["job"]["id"]
            # 模拟新代次也失败：重试只在新代次上继续
            with q.JOBS_LOCK:
                q.JOBS[j1]["status"] = "error"
                q.JOBS[j1]["items"][0]["state"] = "failed"
            r2 = self.c.post("/api/jobs/%s/retry" % j1, json={})
            self.assertEqual(r2.status_code, 200, r2.get_data(as_text=True))
            j2 = r2.get_json()["job"]
            self.assertEqual(j2["retry_of"], j1)
            self.assertEqual(j2["attempt"], 2)
            r3 = self.c.post("/api/jobs/oldbili01/retry", json={})
        self.assertEqual(r3.status_code, 400, "旧代次永久不可再重试")

    def test_vendor_retry_still_works_and_old_locked(self):
        v = {"id": "v01", "kind": "vendor", "title": "v", "status": "error", "error": "x",
             "url": "https://example.invalid/a.mp4", "filename": "a", "media_kind": "video",
             "attempt": 0, "retry_of": "", "parent_id": "", "superseded": False,
             "createdAt": 1, "created_at": 1, "finishedAt": 2, "finished_at": 2}
        self.add_job(v)
        with mock.patch.object(q, "_run_job", lambda jid: None):
            r1 = self.c.post("/api/jobs/v01/retry", json={})
            self.assertEqual(r1.status_code, 200, r1.get_data(as_text=True))
            self.assertEqual(r1.get_json()["job"]["retry_of"], "v01")
            self.assertEqual(r1.get_json()["job"]["attempt"], 1)
            r2 = self.c.post("/api/jobs/v01/retry", json={})
        self.assertEqual(r2.status_code, 400, "被替换的旧 vendor 任务不能再重试")

    def test_retryable_flag_for_group_and_done(self):
        g = {"id": "g01", "kind": "group", "status": "partial", "children": [], "attempt": 0,
             "retry_of": "", "superseded": False, "createdAt": 1}
        self.add_job(g)
        self.assertTrue(self.c.get("/api/jobs/g01").get_json()["job"]["retryable"])
        with q.JOBS_LOCK:
            q.JOBS["g01"]["status"] = "done"
        self.assertFalse(self.c.get("/api/jobs/g01").get_json()["job"]["retryable"])
        self.add_job(self.bili_old(jid="bdone", status="done", states=("done", "done")))
        self.assertFalse(self.c.get("/api/jobs/bdone").get_json()["job"]["retryable"])

    def test_frontends_respect_retryable(self):
        with open(os.path.join(APP_DIR, "static", "index.html"), encoding="utf-8") as f:
            s1 = f.read()
        with open(os.path.join(APP_DIR, "static", "batch.html"), encoding="utf-8") as f:
            s2 = f.read()
        self.assertIn("j.retryable !== false", s1)
        self.assertIn("&& j.retryable !== false", s2)


# ----------------------------- FIX-06 / D5：状态口径 -----------------------------
class TestD5StatusContract(FixBase):
    def test_pub_status_mapping(self):
        for raw, pub in (("error", "failed"), ("canceled", "cancelled"), ("done", "done"),
                         ("partial", "partial"), ("queued", "queued"), ("running", "running"),
                         ("failed", "failed"), ("cancelled", "cancelled"), ("", "queued"), (None, "queued")):
            self.assertEqual(q._pub_status(raw), pub, raw)

    def test_bili_batch_endpoint_uses_public_words(self):
        for internal, pub in (("canceled", "cancelled"), ("error", "failed"), ("done", "done")):
            j = self.bili_old(jid="b_" + internal, status=internal, states=("done",))
            self.add_job(j)
            g = self.c.get("/api/bili/batch/b_" + internal).get_json()
            self.assertEqual(g["status"], pub)
            jj = self.c.get("/api/jobs/b_" + internal).get_json()["job"]
            self.assertEqual(jj["status"], pub)

    def test_index_bili_watcher_contract(self):
        with open(os.path.join(APP_DIR, "static", "index.html"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn("failed: '失败', cancelled: '已取消'", s)
        self.assertIn("b.status === 'failed' || b.status === 'cancelled'", s)
        self.assertNotIn("b.status === 'error' || b.status === 'canceled'", s)


# ----------------------------- FIX-07 / D6：历史路径与删除 -----------------------------
class TestD6HistoryPath(FixBase):
    def test_cache_record_path_is_resolved(self):
        p = os.path.join(self.cache, "qy_demo_360.mp4")
        with open(p, "wb") as f:
            f.write(b"V" * 1234)
        q._hist_add({"id": "ytrec1", "file": "qy_demo_360.mp4", "path": "", "name": "demo.mp4",
                     "title": "demo", "kind": "video", "size": 0, "platform": "YouTube"})
        rows = {x["id"]: x for x in self.c.get("/api/history").get_json()["items"]}
        rec = rows["ytrec1"]
        self.assertTrue(rec["exists"])
        self.assertEqual(rec["size"], 1234)
        self.assertEqual(os.path.abspath(rec["path"]), os.path.abspath(p))
        # 存储格式不变：记录里仍只有 file
        with q.HIST_LOCK:
            raw = q._hist_load()[0]
        self.assertEqual(raw.get("path"), "")
        self.assertEqual(raw.get("file"), "qy_demo_360.mp4")

    def test_delete_unique_cache_record_removes_file(self):
        p = os.path.join(self.cache, "qy_zip_only.zip")
        with open(p, "wb") as f:
            f.write(b"PK")
        q._hist_add({"id": "zip1", "file": "qy_zip_only.zip", "path": "", "name": "a.zip",
                     "title": "a", "kind": "zip"})
        r = self.c.post("/api/history/delete", json={"id": "zip1"}).get_json()
        self.assertTrue(r["ok"])
        self.assertEqual(r["removed"], 1)
        self.assertFalse(os.path.exists(p))
        self.assertEqual(self.c.get("/api/history").get_json()["items"], [])

    def test_delete_keeps_file_shared_with_other_record(self):
        shared = os.path.join(self.dl, "共用.mp4")
        with open(shared, "wb") as f:
            f.write(b"S")
        q._hist_add({"id": "r1", "path": shared, "name": "共用.mp4", "title": "共用", "kind": "video"})
        q._hist_add({"id": "r2", "path": shared, "name": "共用.mp4", "title": "共用", "kind": "video"})
        r = self.c.post("/api/history/delete", json={"id": "r1"}).get_json()
        self.assertTrue(r["ok"])
        self.assertEqual(r["removed"], 0)
        self.assertEqual(r["kept"], 1)
        self.assertIn("保留", r.get("note") or "")
        self.assertTrue(os.path.isfile(shared), "其他记录还在引用 → 文件不得删除")
        left = [x["id"] for x in self.c.get("/api/history").get_json()["items"]]
        self.assertEqual(left, ["r2"])

    def test_delete_dl_record_still_removes_its_file(self):
        p = os.path.join(self.dl, "单独的.mp4")
        with open(p, "wb") as f:
            f.write(b"D")
        q._hist_add({"id": "r3", "path": p, "name": "单独的.mp4", "title": "单独的", "kind": "video"})
        r = self.c.post("/api/history/delete", json={"id": "r3"}).get_json()
        self.assertEqual(r["removed"], 1)
        self.assertFalse(os.path.exists(p))


# ----------------------------- FIX-05 / D4：锁冲突提示（服务端部分） -----------------------------
class TestD4LockHint(FixBase):
    def test_conflict_returns_error_and_hint(self):
        r1 = self.c.post("/api/update/lock/acquire", json={"owner": "a", "pid": 1})
        self.assertEqual(r1.status_code, 200)
        tok = r1.get_json()["token"]
        r2 = self.c.post("/api/update/lock/acquire", json={"owner": "b", "pid": 2})
        self.assertEqual(r2.status_code, 409)
        d2 = r2.get_json()
        self.assertEqual(d2["error"], "更新已在进行中", "机器可读 error 文案保持不变")
        self.assertIn("重新打开清影", d2.get("hint") or "")
        self.assertEqual(d2.get("owner"), "a")
        # 错 token 释放被拒，锁仍在
        self.assertEqual(self.c.post("/api/update/lock/release", json={"token": "bad"}).status_code, 403)
        self.assertTrue(self.c.get("/api/update/lock/status").get_json()["active"])
        self.assertTrue(self.c.post("/api/update/lock/release", json={"token": tok}).get_json()["released"])
        self.assertEqual(self.c.post("/api/update/lock/acquire", json={"owner": "c"}).status_code, 200)


# ----------------------------- FIX-03 / FIX-04：启动器窗口（源码契约） -----------------------------
class TestLauncherUpdFormContract(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "launcher", "QYingLocal.cs"), encoding="utf-8") as f:
            self.s = f.read()

    def test_failed_footer_no_longer_claims_background(self):
        self.assertIn("更新失败 · 窗口稍后自动关闭；完整记录见托盘菜单「查看日志」", self.s)
        self.assertIn("更新完成 · 窗口稍后自动关闭", self.s)
        self.assertIn("可以关掉这个窗口，更新会在后台继续", self.s)
        # 旧实现：无条件拼接同一句底部文案（已移除）
        self.assertNotIn('string txt = (_percent >= 0 ? (_percent + "%") : "") + "  ·  可以关掉这个窗口，更新会在后台继续";', self.s)

    def test_failed_message_wraps_and_window_grows(self):
        self.assertIn("sf.FormatFlags = IsFailPhase ? 0 : StringFormatFlags.NoWrap;", self.s)
        self.assertIn("private const int MsgMaxLines = 8;", self.s)
        self.assertIn("g.MeasureString(_message, fs, Math.Max(40, Width - pad * 2))", self.s)
        self.assertIn("Height = need;", self.s)
        # 失败阶段不再画 12% 假进度
        self.assertIn("(IsFailPhase ? 0 : 12)", self.s)

    def test_launcher_reads_lock_hint(self):
        self.assertIn('hint = QyJson.OptStr(d, "hint")', self.s)
        self.assertIn('if (hint.Length > 0) error = error + "。" + hint;', self.s)


class TestLauncherF1Finalize(unittest.TestCase):
    """WIN-05E F1：自替换成功后由新启动器接管收尾（代码契约；真实收尾见 WIN-05E 报告 fixture 验证）。"""

    def setUp(self):
        with open(os.path.join(ROOT, "launcher", "QYingLocal.cs"), encoding="utf-8") as f:
            self.s = f.read()

    def test_finalize_called_on_running_and_guarded_by_restart_phase(self):
        self.assertIn("TryCleanupOldLauncher();\n                TryFinishSwappedUpdate();", self.s)
        self.assertIn("private void TryFinishSwappedUpdate()", self.s)
        self.assertIn('txt.IndexOf("\\"phase\\":\\"restart\\"", StringComparison.Ordinal) < 0', self.s)
        self.assertIn("if (!ServiceControl.PingWeb())", self.s)

    def test_cleanup_then_done_and_never_silent_failure(self):
        i = self.s.find("private void TryFinishSwappedUpdate()")
        j = self.s.find("private void WriteUpdateState(", i)
        body = self.s[i:j]
        for name in ("full.zip", "patch.zip", "QYingLocal.new.exe", "backup", "full", "stage", "patch"):
            self.assertIn('"' + name + '"', body)
        # 清理在写 done 之前（中途崩溃保留 restart → 下次再收尾）
        self.assertLess(body.find("Directory.Delete"), body.find('WriteUpdateState("done", 100, ver'))
        self.assertIn("if (failed > 0)", body)
        self.assertIn("失败（保留现场）", body)
        self.assertIn("更新完成：状态已推进到 done", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
