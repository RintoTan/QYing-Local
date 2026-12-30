#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-03-02 · 解析业务收束与统一内容模型测试

方式：真实 Flask test_client 调 `/api/parse`、`/api/yt/parse`（真实路由与真实 yt_parse/_finalize_parse/api_parse 代码），
只 mock 外部依赖：yt_dlp.YoutubeDL、vendor requests.get、B 站 view 元数据、图片尺寸探测/封面探测（不联网）。
不执行真实下载、不访问真实平台。层级：PASS（本地自动化）；真实平台行为仍待 Windows/实网验收。
"""
import glob
import json
import os
import sys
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


# ---------------------------------------------------------------- 假外部依赖
def vf(h=1080, codec="avc1.640028", fid=None, size=None):
    return {
        "format_id": fid or ("v%d" % h), "height": h, "width": int(h * 16 / 9), "fps": 30,
        "vcodec": codec, "acodec": "none", "ext": "mp4",
        "filesize": size if size is not None else h * 1000,
        "url": "https://cdn.example.com/v%d.mp4" % h, "protocol": "https", "tbr": 2000,
    }


def af():
    return {
        "format_id": "a1", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a",
        "filesize": 100000, "url": "https://cdn.example.com/a.m4a", "protocol": "https", "abr": 128,
    }


def progressive(h=720, xgif=False, ext="mp4"):
    return {
        "format_id": "p%d" % h, "height": h, "width": int(h * 16 / 9), "fps": 30,
        "vcodec": "avc1.4d401f", "acodec": "mp4a.40.2", "ext": ext, "filesize": h * 2000,
        "url": "https://cdn.example.com/p%d.%s" % (h, ext), "protocol": "https", "tbr": 1500,
    }


def yt_entry(i, title=None, height=1080, xgif=False, url=None, formats=None, **kw):
    thumb = "https://pbs.twimg.com/tweet_video_thumb/%d.jpg" % i if xgif else "https://img.example/t%d.jpg" % i
    e = {
        "title": title or ("视频 %d" % i), "id": "id%d" % i, "duration": 60 + i,
        "thumbnail": thumb, "thumbnails": [],
        "formats": formats if formats is not None else [vf(1080), vf(720), af()],
        "webpage_url": url or ("https://www.youtube.com/watch?v=id%d" % i),
    }
    e.update(kw)
    return e


def yt_info(entries=None, url=None, **kw):
    d = {"title": "单条视频", "uploader": "测试UP", "duration": 125, "thumbnail": "https://img.example/c.jpg",
         "thumbnails": [], "formats": [vf(1080), vf(720), af()],
         "webpage_url": url or "https://www.youtube.com/watch?v=abc"}
    if entries is not None:
        d["entries"] = entries
        d["title"] = "合集标题"
    d.update(kw)
    return d


class FakeYDL:
    def __init__(self, opts=None):
        self.opts = opts or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        info = FakeYDL.INFO
        return info(self.opts) if callable(info) else info


def patch_yt(info):
    mod = types.ModuleType("yt_dlp")
    FakeYDL.INFO = info
    mod.YoutubeDL = FakeYDL
    return mock.patch.dict(sys.modules, {"yt_dlp": mod})


class FakeResp:
    def __init__(self, payload, status=200):
        self._p = payload
        self.status_code = status

    def json(self):
        return self._p


def patch_vendor(data):
    def fake_get(url, **kw):
        if "api/v1/parse" in url:
            return FakeResp({"succ": True, "data": data})
        raise AssertionError("unexpected network request: " + str(url))
    return mock.patch.object(q.requests, "get", fake_get)


class ParseTestBase(unittest.TestCase):
    def setUp(self):
        self.c = q.app.test_client()

    def parse(self, text, yt=None, vendor=None, bili_meta=None, yt_parse_result=None, yt_parse_obj=None):
        patches = [
            mock.patch.object(q, "_probe_img", lambda u: None),
            mock.patch.object(q, "_build_covers", lambda *a, **k: []),
            mock.patch.object(q, "_fill_sizes", lambda *a, **k: None),
        ]
        if yt is not None:
            patches.append(patch_yt(yt))
        if vendor is not None:
            patches.append(patch_vendor(vendor))
        else:
            def _no_net(url, **kw):
                raise AssertionError("unexpected real network request: " + str(url))
            patches.append(mock.patch.object(q.requests, "get", _no_net))
        if bili_meta is not None:
            patches.append(mock.patch.object(q, "_bili_meta", lambda url: bili_meta))
        if yt_parse_result is not None:
            patches.append(mock.patch.object(q, "yt_parse", lambda url: yt_parse_result))
        if yt_parse_obj is not None:
            patches.append(mock.patch.object(q, "yt_parse", lambda url: yt_parse_obj))
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        r = self.c.post("/api/parse", json={"text": text})
        self.assertEqual(r.status_code, 200)
        return r.get_json()

    @staticmethod
    def items_by_type(d, t):
        return [x for x in d.get("items", []) if x.get("type") == t]

    @staticmethod
    def legacy_keys(d):
        return set(d.keys())


class TestVendorSingleAndVariants(ParseTestBase):
    def base_data(self, **kw):
        d = {
            "platform": "抖音", "title": "测试视频", "video_url": "https://cdn.example.com/v.mp4",
            "quality": "1080P", "cover_url": "https://cdn.example.com/c.jpg",
            "author": {"nickname": "作者"}, "video_list": [], "qualities": [], "image_list": [],
        }
        d.update(kw)
        return d

    def test_01_single_video(self):
        d = self.parse("https://v.douyin.com/abc/", vendor=self.base_data())
        self.assertEqual(d["ok"], True)
        self.assertEqual(d["kind"], "video")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 1)
        v = vids[0]
        self.assertEqual(v["type"], "video")
        self.assertEqual(v["title"], "测试视频")
        self.assertEqual(v["platform"], "抖音")
        self.assertEqual(len(v["variants"]), 1)
        self.assertTrue(v["variants"][0]["default"])
        self.assertEqual(v["variants"][0]["label"], "无水印原片")
        self.assertEqual(v["variants"][0]["url"], "https://cdn.example.com/v.mp4")
        self.assertEqual(d["limits"]["truncated"], False)
        self.assertEqual(d["warnings"], [])
        # 旧字段兼容
        self.assertEqual(len(d["videos"]), 1)
        self.assertEqual(d["videos"][0]["download"], v["variants"][0]["download"])
        self.assertIn("music", d)
        self.assertIn("qualities", d)
        self.assertIn("images", d)

    def test_02_single_video_multi_quality(self):
        data = self.base_data(qualities=[
            {"label": "1080P", "codec": "H.264", "url": "https://cdn.example.com/q1080.mp4", "size": 1000},
            {"label": "720P", "codec": "H.264", "url": "https://cdn.example.com/q720.mp4", "size": 500},
        ])
        d = self.parse("https://v.douyin.com/q/", vendor=data)
        self.assertEqual(d["kind"], "video")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 1)
        vs = vids[0]["variants"]
        self.assertEqual([v["label"] for v in vs], ["1080P", "720P"])
        self.assertEqual(len(vids[0]["variants"]), 2)
        self.assertTrue(vs[0]["default"])
        self.assertFalse(vs[1]["default"])
        self.assertEqual(len(d["qualities"]), 2)     # 旧字段仍是资源变体，不是独立内容

    def test_03_multi_video_independent_items(self):
        data = self.base_data(video_list=["https://cdn.example.com/v2.mp4", "https://cdn.example.com/v3.mp4"])
        d = self.parse("https://v.douyin.com/m/", vendor=data)
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 3)
        self.assertEqual(vids[0]["id"], "video-0")
        self.assertEqual(vids[1]["id"], "video-1")
        self.assertEqual(vids[1]["url"], "https://cdn.example.com/v2.mp4")
        self.assertEqual(vids[2]["index"], 2)
        for v in vids:
            self.assertEqual(v["type"], "video")
            self.assertGreaterEqual(len(v["variants"]), 1)
        # 每个独立视频各自一个变体列表，而不是把 3 个视频塞进同一个 variants
        self.assertEqual(len(vids[0]["variants"]), 1)
        self.assertEqual(len(vids[1]["variants"]), 1)
        self.assertTrue(d["capabilities"]["collections"])
        # 旧字段兼容：videos 仍有 3 条、label 保持
        self.assertEqual(len(d["videos"]), 3)
        self.assertEqual(d["videos"][1]["label"], "视频 1")

    def test_09_audio_only(self):
        data = {"platform": "网易云音乐", "title": "歌曲", "audio_url": "https://cdn.example.com/a.mp3",
                "video_url": "", "video_list": [], "qualities": [], "image_list": [], "cover_url": "https://cdn.example.com/c.jpg"}
        d = self.parse("https://music.163.com/song?id=1", vendor=data)
        self.assertEqual(d["kind"], "audio")
        self.assertEqual(len(self.items_by_type(d, "audio")), 1)
        self.assertEqual(len(d["items"]), 1)
        a = d["items"][0]
        self.assertEqual(a["type"], "audio")
        self.assertEqual(a["variants"][0]["download"], d["music"])
        self.assertTrue(d["capabilities"]["audio"])
        self.assertFalse(d["capabilities"]["video"])
        self.assertNotEqual(d["kind"], "empty")

    def test_10_video_and_images_mixed(self):
        data = self.base_data(image_list=[
            {"url": "https://cdn.example.com/1.jpg"}, {"url": "https://cdn.example.com/2.jpg"}])
        d = self.parse("https://v.douyin.com/mix/", vendor=data)
        self.assertEqual(d["kind"], "mixed")
        self.assertEqual(len(self.items_by_type(d, "video")), 1)
        self.assertEqual(len(self.items_by_type(d, "image")), 2)
        self.assertTrue(d["capabilities"]["video"])
        self.assertTrue(d["capabilities"]["images"])
        # 旧字段兼容：images / videos 都保留
        self.assertEqual(len(d["images"]), 2)
        self.assertEqual(len(d["videos"]), 1)
        self.assertEqual(d["images"][0]["raw"], "https://cdn.example.com/1.jpg")

    def test_11_video_and_audio_mixed(self):
        data = self.base_data(audio_url="https://cdn.example.com/a.mp3")
        d = self.parse("https://v.douyin.com/va/", vendor=data)
        self.assertEqual(d["kind"], "mixed")
        self.assertEqual(len(self.items_by_type(d, "video")), 1)
        self.assertEqual(len(self.items_by_type(d, "audio")), 1)
        self.assertTrue(d["capabilities"]["audio"])
        self.assertTrue(d["capabilities"]["video"])
        self.assertTrue(d["music"])          # 旧字段保留

    def test_12_empty(self):
        data = {"platform": "未知", "title": "空结果", "video_url": "", "video_list": [], "qualities": [],
                "image_list": [], "audio_url": "", "cover_url": "", "author": {}}
        d = self.parse("https://v.douyin.com/empty/", vendor=data)
        self.assertEqual(d["kind"], "empty")
        self.assertEqual(d["items"], [])
        self.assertEqual(d["limits"]["items_total"], 0)
        self.assertFalse(d["capabilities"]["video"])
        self.assertFalse(d["capabilities"]["audio"])


class TestVendorImages(ParseTestBase):
    def test_07_gallery(self):
        data = {"platform": "小红书", "title": "图集", "video_url": "", "video_list": [], "qualities": [],
                "image_list": [{"url": "https://cdn.example.com/1.jpg"}, {"url": "https://cdn.example.com/2.jpg", "is_gif": True}],
                "audio_url": "", "cover_url": "https://cdn.example.com/1.jpg", "author": {"nickname": "A"}}
        d = self.parse("https://www.xiaohongshu.com/explore/1", vendor=data)
        self.assertEqual(d["kind"], "images")
        imgs = self.items_by_type(d, "image")
        self.assertEqual(len(imgs), 2)
        self.assertEqual(imgs[0]["index"], 0)
        self.assertEqual(imgs[0]["url"], "https://cdn.example.com/1.jpg")
        self.assertEqual(imgs[0]["variants"][0]["label"], "原图")
        self.assertEqual(imgs[1]["variants"][0]["label"], "GIF")
        self.assertFalse(d["capabilities"]["live"])
        self.assertFalse(d["capabilities"]["livp"])
        self.assertEqual(d["images"][1]["gif"], True)

    def test_08_gallery_live(self):
        data = {"platform": "小红书", "title": "实况", "video_url": "", "video_list": [], "qualities": [],
                "image_list": [{"url": "https://cdn.example.com/1.jpg", "live_photo_url": "https://cdn.example.com/1.mov"}],
                "audio_url": "", "cover_url": "", "author": {}}
        d = self.parse("https://www.xiaohongshu.com/explore/2", vendor=data)
        self.assertEqual(d["kind"], "images")
        im = self.items_by_type(d, "image")[0]
        self.assertEqual(im["metadata"]["has_live"], True)
        self.assertEqual(im["metadata"]["live_raw"], "https://cdn.example.com/1.mov")
        self.assertIn("live", im["metadata"]["live"])
        self.assertTrue(d["capabilities"]["live"])
        self.assertTrue(d["capabilities"]["livp"])
        # 旧字段 live/live_raw 保留
        self.assertIn("&name=", d["images"][0]["live"])
        self.assertEqual(d["images"][0]["live_raw"], "https://cdn.example.com/1.mov")


class TestYouTube(ParseTestBase):
    def test_04_yt_single(self):
        info = yt_info()
        d = self.parse("https://www.youtube.com/watch?v=abc", yt=info)
        self.assertEqual(d["kind"], "video")
        self.assertEqual(d["platform"], "YouTube")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 1)
        v = vids[0]
        self.assertEqual(v["metadata"]["exec"]["kind"], "yt")
        self.assertTrue(v["metadata"]["exec"]["sid"])
        self.assertEqual(v["metadata"]["exec"]["item"], 0)
        self.assertEqual(len(v["variants"]), 2)   # 1080P + 720P（vf+af 合并后的档位）
        self.assertEqual(v["variants"][0]["label"], "1920×1080")
        self.assertEqual(v["variants"][0]["index"], 0)
        self.assertTrue(v["variants"][0]["default"])
        self.assertTrue(d["capabilities"]["audio_extract"])
        self.assertFalse(d["capabilities"]["gif"])
        self.assertTrue(d["yt"]["sid"])
        self.assertEqual(d["yt"]["formats"][0]["label"], v["variants"][0]["label"])
        self.assertEqual(d["yt"]["items"], [])   # 单条时旧结构为空；多条目时 pub_items 带 url

    def test_05_youtube_playlist(self):
        entries = [yt_entry(i, title="分集 %d" % i, height=1080 if i % 2 else 720) for i in range(3)]
        info = yt_info(entries=entries)
        d = self.parse("https://www.youtube.com/playlist?list=PL1", yt=info)
        self.assertEqual(d["kind"], "video")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 3)
        self.assertEqual([v["title"] for v in vids], ["分集 0", "分集 1", "分集 2"])
        self.assertEqual(len(vids[0]["variants"]), 2)
        self.assertEqual(d["parts_kind"], "yt")
        self.assertEqual(len(d["parts"]), 3)
        self.assertFalse(d["parts_truncated"])
        self.assertEqual(d["warnings"], [])
        self.assertFalse(d["limits"]["truncated"])
        self.assertEqual(vids[1]["metadata"]["exec"]["item"], 1)
        self.assertEqual(vids[1]["url"], "https://www.youtube.com/watch?v=id1")
        self.assertEqual(d["yt"]["items"][1]["url"], "https://www.youtube.com/watch?v=id1")

    def test_06_x_multi_video(self):
        entries = [yt_entry(i, title="媒体 %d" % i, formats=[progressive(720)], xgif=(i == 1)) for i in range(3)]
        info = yt_info(entries=entries, title="推文", uploader="X作者")
        d = self.parse("https://x.com/user/status/123", yt=info)
        self.assertEqual(d["kind"], "video")
        self.assertEqual(d["platform"], "X")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 3)
        self.assertEqual(vids[0]["variants"][0]["label"], "1280×720")
        self.assertEqual(vids[1]["metadata"]["xgif"], True)
        self.assertTrue(d["capabilities"]["gif"])
        self.assertEqual(len(d["yt"]["items"]), 3)
        self.assertEqual(vids[2]["metadata"]["exec"]["item"], 2)

    def test_14_youtube_over_12_truncated(self):
        entries = [yt_entry(i, title="分集 %d" % i) for i in range(15)]
        info = yt_info(entries=entries)
        d = self.parse("https://www.youtube.com/playlist?list=PL1", yt=info)
        self.assertEqual(len(self.items_by_type(d, "video")), 12)
        self.assertEqual(d["items_total"], 15)
        self.assertEqual(d["items_loaded"], 12)
        self.assertTrue(d["items_truncated"])
        self.assertTrue(d["parts_truncated"])
        self.assertEqual(d["limits"]["truncated"], True)
        self.assertEqual(d["limits"]["items_total"], 15)
        w = [x for x in d["warnings"] if x["code"] == "items_truncated"]
        self.assertEqual(len(w), 1)
        self.assertEqual(w[0]["loaded"], 12)
        self.assertEqual(w[0]["total"], 15)
        self.assertTrue(w[0]["can_continue"])
        self.assertIn("共 15 条", w[0]["message"])
        self.assertEqual(len(d["parts"]), 12)

    def test_15_x_over_12_truncated(self):
        entries = [yt_entry(i, formats=[progressive(720)]) for i in range(14)]
        info = yt_info(entries=entries, title="多图推文")
        d = self.parse("https://x.com/user/status/999", yt=info)
        self.assertEqual(len(self.items_by_type(d, "video")), 12)
        w = [x for x in d["warnings"] if x["code"] == "items_truncated"]
        self.assertEqual(len(w), 1)
        self.assertFalse(w[0]["can_continue"])
        self.assertEqual(w[0]["total"], 14)
        self.assertIn("14", w[0]["message"])

    def test_yt_playlist_endpoint_offset_no_duplicates(self):
        all_entries = [{"title": "条目 %d" % i, "webpage_url": "https://www.youtube.com/watch?v=v%d" % i,
                        "duration": 10 + i} for i in range(25)]

        def info_from_opts(opts):
            start = int(opts.get("playliststart") or 1) - 1
            end = int(opts.get("playlistend") or 20)
            return {"title": "大合集", "entries": all_entries[start:end], "playlist_count": 25}

        with patch_yt(info_from_opts):
            r1 = self.c.post("/api/yt/playlist", json={"url": "https://www.youtube.com/playlist?list=PL1", "limit": 10, "offset": 0}).get_json()
            r2 = self.c.post("/api/yt/playlist", json={"url": "https://www.youtube.com/playlist?list=PL1", "limit": 10, "offset": 10}).get_json()
            r3 = self.c.post("/api/yt/playlist", json={"url": "https://www.youtube.com/playlist?list=PL1", "limit": 10, "offset": 20}).get_json()
        self.assertTrue(r1["ok"])
        self.assertEqual([e["title"] for e in r1["entries"]], ["条目 %d" % i for i in range(0, 10)])
        self.assertEqual(r1["offset"], 0)
        self.assertEqual(r1["next_offset"], 10)
        self.assertTrue(r1["has_more"])
        self.assertEqual(r1["total"], 25)
        self.assertEqual([e["title"] for e in r2["entries"]], ["条目 %d" % i for i in range(10, 20)])
        self.assertEqual(r2["next_offset"], 20)
        self.assertTrue(r2["has_more"])
        self.assertEqual([e["title"] for e in r3["entries"]], ["条目 %d" % i for i in range(20, 25)])
        self.assertEqual(r3["next_offset"], 25)
        self.assertFalse(r3["has_more"])
        # 三段无重复
        urls = [e["url"] for r in (r1, r2, r3) for e in r["entries"]]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertEqual(len(urls), 25)


class TestBilibili(ParseTestBase):
    def pages(self, n=3):
        return {"title": "B站合集", "owner": "UP", "pages": [
            {"page": i, "part": "第%dP" % i, "cid": 1000 + i, "duration": 100 + i} for i in range(1, n + 1)]}

    def test_bili_single_p(self):
        meta = {"title": "单P视频", "owner": "UP", "pages": [{"page": 1, "part": "正片", "cid": 1001, "duration": 90}]}
        info = yt_info(title="单P视频")
        d = self.parse("https://www.bilibili.com/video/BV1xx411c7mD", yt=info, bili_meta=meta)
        self.assertEqual(d["kind"], "video")
        self.assertEqual(d["platform"], "哔哩哔哩")
        self.assertEqual(len(self.items_by_type(d, "video")), 1)
        self.assertNotIn("parts", d)
        self.assertFalse(d["capabilities"]["collections"])

    def test_04_bili_multi_p(self):
        meta = self.pages(3)
        info = yt_info(title="第2P", webpage_url="https://www.bilibili.com/video/BV1xx411c7mD?p=2")
        d = self.parse("https://www.bilibili.com/video/BV1xx411c7mD?p=2", yt=info, bili_meta=meta)
        self.assertEqual(d["kind"], "video")
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 3)
        self.assertEqual([v["title"] for v in vids], ["第1P", "第2P", "第3P"])
        self.assertTrue(vids[1]["metadata"]["current"])
        self.assertFalse(vids[0]["metadata"]["current"])
        self.assertEqual(vids[0]["metadata"]["cid"], 1001)
        self.assertEqual(vids[1]["metadata"]["variants_source"], "yt")
        self.assertGreaterEqual(len(vids[1]["variants"]), 1)
        self.assertTrue(vids[0]["metadata"]["variants_deferred"])
        self.assertEqual(vids[0]["variants"], [])
        self.assertTrue(d["capabilities"]["collections"])
        self.assertTrue(d["capabilities"]["variants_deferred"])
        self.assertEqual(d["current"], 2)
        self.assertEqual(d["total"], 3)
        self.assertEqual(d["parts_kind"], "bili")
        self.assertEqual(len(d["parts"]), 3)

    def test_13_bili_vendor_fallback_warns_p1(self):
        meta = self.pages(3)
        vendor = {
            "platform": "哔哩哔哩", "title": "B站合集", "video_url": "https://cdn.example.com/p1.mp4",
            "video_list": ["https://cdn.example.com/p2.mp4", "https://cdn.example.com/p3.mp4"],
            "qualities": [{"label": "720P", "url": "https://cdn.example.com/p1-720.mp4", "size": 100}],
            "image_list": [], "audio_url": "", "cover_url": "https://cdn.example.com/c.jpg", "author": {"nickname": "UP"},
        }
        d = self.parse("https://www.bilibili.com/video/BV1xx411c7mD?p=3", vendor=vendor, bili_meta=meta,
                       yt_parse_result={"ok": False, "error": "yt-dlp failed"})
        self.assertTrue(d["parts_fallback"])
        self.assertEqual(d["p_requested"], 3)
        self.assertEqual(d["current"], 1)
        self.assertEqual(d["kind"], "video")
        ws = [x for x in d["warnings"] if x["code"] == "parts_fallback"]
        self.assertEqual(len(ws), 1)
        self.assertEqual(ws[0]["requested"], 3)
        self.assertEqual(ws[0]["current"], 1)
        self.assertIn("P3", ws[0]["message"])
        self.assertIn("P1", ws[0]["message"])
        vids = self.items_by_type(d, "video")
        self.assertEqual(len(vids), 3)
        self.assertTrue(vids[0]["metadata"]["current"])
        self.assertEqual(len(vids[0]["variants"]), 1)   # 只有 P1 有 legacy 主视频档位
        self.assertEqual(len(vids[1]["variants"]), 0)   # 其它 P 档位待 bili options
        self.assertTrue(vids[1]["metadata"]["variants_deferred"])
        # legacy parts[].download 保留（不未经证实地删除）
        self.assertIn("download", d["parts"][0])
        self.assertTrue(d["parts"][0]["download"])


class TestLegacyCompatibility(ParseTestBase):
    def test_16_legacy_fields_all_kinds(self):
        vendor = {"platform": "小红书", "title": "兼容", "video_url": "https://cdn.example.com/v.mp4",
                  "video_list": [], "qualities": [], "image_list": [{"url": "https://cdn.example.com/1.jpg"}],
                  "audio_url": "https://cdn.example.com/a.mp3", "cover_url": "https://cdn.example.com/c.jpg",
                  "author": {"nickname": "A"}}
        d = self.parse("https://www.xiaohongshu.com/explore/9", vendor=vendor)
        for k in ("ok", "platform", "title", "desc", "author", "cover", "cover_dl", "covers", "cover_default",
                  "videos", "qualities", "images", "music", "kind", "elapsed", "cover_same", "cookie_tip"):
            self.assertIn(k, d, k)
        self.assertEqual(d["kind"], "mixed")
        self.assertIsInstance(d["videos"], list)
        self.assertEqual(len(d["images"]), 1)
        self.assertTrue(d["music"])
        for k in ("items", "capabilities", "warnings", "limits"):
            self.assertIn(k, d, k)
        # 每个 item 必有 id/type/title/variants/metadata/index/platform
        for it in d["items"]:
            for k in ("id", "type", "title", "url", "thumbnail", "platform", "index", "variants", "metadata"):
                self.assertIn(k, it, (it.get("id"), k))
            self.assertIn(it["type"], ("video", "image", "audio"))
            self.assertIsInstance(it["variants"], list)

    def test_error_response_unchanged(self):
        r = self.c.post("/api/parse", json={"text": "没有链接"})
        d = r.get_json()
        self.assertFalse(d["ok"])
        self.assertIn("error", d)


class TestFrontendConsumptionStatic(unittest.TestCase):
    """校验前端实际消费统一模型（静态检查；无头浏览器不在本轮范围内）。"""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "app", "static", "batch.html"), encoding="utf-8") as f:
            cls.batch = f.read()
        with open(os.path.join(ROOT, "app", "static", "index.html"), encoding="utf-8") as f:
            cls.index = f.read()

    def test_batch_uses_items_and_variants_not_videos_as_quality(self):
        src = self.batch
        self.assertIn("function rowItems(it)", src)
        self.assertIn("rowItems(it).filter", src)
        self.assertIn("item.variants", src)
        self.assertIn('data-act="iv"', src)
        self.assertIn("function isRowSupported(it)", src)
        self.assertIn("function unsupportedReason(it)", src)
        self.assertIn("B站分P集合", src)
        self.assertIn("个独立视频内容", src)
        # 旧实现：把 res.videos 直接当清晰度下拉 + it.q 索引
        self.assertNotIn("r.videos.map(function(v, i){ return { label: v.label", src)
        self.assertNotIn("function qualLabels(it)", src)
        self.assertNotRegex(src, r"\bit\.q\b")

    def test_batch_lists_multi_contents_and_disables_combined_submit(self):
        src = self.batch
        self.assertIn("function itemsListHTML(it, i)", src)
        self.assertIn("items.length <= 1", src)
        self.assertIn("多内容批量提交下一阶段开放", src)
        # 批量提交不得把多视频行按第一条静默提交
        self.assertIn("if (!isRowSupported(it)) { skipped++; return; }", src)

    def test_index_handles_audio_and_mixed(self):
        src = self.index
        self.assertIn("function audioCardHTML(d)", src)
        self.assertIn("const showAudioCard = d.kind === 'audio' || (d.kind === 'mixed' && audioItems.length > 0);", src)
        self.assertIn("if (showAudioCard) { html += audioCardHTML(d); }", src)
        self.assertIn("if (hasVideo){", src)
        self.assertIn("if (hasImages){", src)
        self.assertIn("(d.kind === 'images' || d.kind === 'mixed')", src)
        self.assertIn("const hasVideo = !!(d.videos && d.videos.length) && (d.kind === 'video' || d.kind === 'mixed');", src)

    def test_index_warnings_and_continue_loading(self):
        src = self.index
        self.assertIn("function warnBlock(d)", src)
        self.assertIn("data-warn-more", src)
        self.assertIn("d.parts_truncated", src)
        self.assertIn("openListFromResult", src)
        self.assertIn("id=\"listMore\"", src)
        self.assertIn("offset: LIST_NEXT_OFFSET", src)
        self.assertIn("LIST_HAS_MORE", src)
        self.assertIn("JSON.stringify({url: LIST_URL, limit, offset: LIST_NEXT_OFFSET})", src)

    def test_index_fallback_warning_text_contract(self):
        # 后端 parts_fallback 提示文案键
        ver = self.index
        self.assertIn("w.message", ver)
        self.assertIn("w.can_continue", ver)


if __name__ == "__main__":
    unittest.main(verbosity=2)
