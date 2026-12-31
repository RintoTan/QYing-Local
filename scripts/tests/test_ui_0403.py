#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""INT-04-03 · UI/UX 集中优化契约测试
- 扩展右键菜单：分组、命名、非网页 / 批量失败 / 成功反馈（用 node 加载 background.js 跑真实监听器，chrome.* 全部打桩）
- Cookie 助手：三段结构、三种状态（已就绪 / 未配置 / 未登录）、引导入口
- 主页：移动端导航图标、标题语义词组换行、封面高度上限、B站下载配置分组与结果说明、分P 行徽标 / 常用操作外提 / 折叠入口、
  以及 YT_TASKS 失败提示（不新增假的「重试」按钮）
"""
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APP = os.path.join(ROOT, "app")
EXT = os.path.join(APP, "extension")


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


class TestExtensionMenuAndFeedback(unittest.TestCase):
    """真实执行 background.js：捕获 contextMenus.create 与 onClicked 行为。"""

    @classmethod
    def setUpClass(cls):
        import shutil
        import subprocess
        cls.node = shutil.which("node")
        cls.bg = read(os.path.join(EXT, "background.js"))
        cls.script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[2], 'utf8');
const created = [];
const calls = { toast: [], tabs: [], inbox: [], fetch: [] };
let onClicked = null, onInstalled = null, onMessage = null;
const chrome = {
  contextMenus: {
    removeAll(cb) { cb && cb(); },
    create(o) { created.push(o); },
    onClicked: { addListener(fn) { onClicked = fn; } },
  },
  runtime: {
    onInstalled: { addListener(fn) { onInstalled = fn; } },
    onStartup: { addListener() {} },
    onMessage: { addListener(fn) { onMessage = fn; } },
    onMessageExternal: { addListener() {} },
    getManifest() { return { version: '1.3.0' }; },
    getURL(p) { return 'chrome-extension://x/' + p; },
    lastError: null,
  },
  alarms: { create() {}, onAlarm: { addListener() {} } },
  action: { setBadgeText() {}, setBadgeBackgroundColor() {}, setTitle() {}, setBadgeTextColor() {} },
  tabs: {
    onActivated: { addListener() {} },
    create(o) { calls.tabs.push(o.url); },
    query(q, cb) { cb && cb([{ id: 7, url: 'https://www.youtube.com/watch?v=1', title: 'T' }]); },
  },
  windows: { onFocusChanged: { addListener() {} }, create(o, cb) { cb && cb({ id: 1 }); } },
  scripting: {
    executeScript(opts) {
      if (opts && typeof opts.func === 'function' && opts.args && opts.args[0] && opts.func.name === '') {
        // toast 注入
        let text = '';
        const fakeDoc = {
          getElementById() { return null; },
          createElement() { return { style: {}, remove() {}, appendChild() {}, textContent: '', innerHTML: '' }; },
          documentElement: { appendChild() {} },
        };
        try {
          const fn = opts.func;
          const sandboxDoc = fakeDoc;
          const wrapped = new Function('document', 'requestAnimationFrame', 'setTimeout', '$' + '$', 'return (' + fn.toString() + ')(arguments[0])');
          // 直接调用，document 在 vm 里通过全局注入
        } catch (e) {}
      }
      if (opts && opts.func && opts.func.name === 'toastFunc') { calls.toast.push(opts.args[0]); }
      return Promise.resolve([{ result: opts && opts.func && opts.func.name === 'pickVideoTarget' ? 'https://x.com/a/status/1' : '' }]);
    },
  },
};
// toastTab 注入的函数没有名字，这里通过拦截 executeScript 捕获文本
chrome.scripting.executeScript = function (opts) {
  if (opts && opts.args && typeof opts.args[0] === 'string' && opts.target && opts.target.tabId) calls.toast.push(opts.args[0]);
  return Promise.resolve([{ result: '' }]);
};
const store = {};
const sandbox = {
  chrome, console, setTimeout, clearTimeout, URL, AbortController, Promise,
  fetch(url, opts) {
    calls.fetch.push(String(url));
    if (String(url).includes('/api/ping')) return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
    if (String(url).includes('/api/batch/inbox')) {
      calls.inbox.push(opts && opts.body);
      const body = JSON.parse((opts && opts.body) || '{}');
      if (String(body.url).includes('failinbox')) return Promise.resolve({ json: () => Promise.resolve({ ok: false, error: '清影没有启动' }) });
      return Promise.resolve({ json: () => Promise.resolve({ ok: true, count: 2 }) });
    }
    return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
  },
};
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
module.exports = { created, calls, get onClicked() { return onClicked; }, get onInstalled() { return onInstalled; } };
(async () => {
  if (onInstalled) onInstalled();
  const out = { menus: created, toast: calls.toast, tabs: calls.tabs, inbox: calls.inbox };
  const wait = () => new Promise(r => setTimeout(r, 30));
  // 1) 解析：非网页链接 → 不打开解析页，弹提示（提示文本通过 toast 的 args）
  await onClicked({ menuItemId: 'qy-parse-link', linkUrl: 'chrome://extensions/' }, { id: 3, url: 'chrome://extensions/', title: 'ext' });
  await wait();
  out.afterBadParse = { toast: calls.toast.slice(), tabs: calls.tabs.slice() };
  // 2) 解析链接（正常）
  await onClicked({ menuItemId: 'qy-parse-link', linkUrl: 'https://v.douyin.com/abc/' }, { id: 3, url: 'https://www.douyin.com/', title: 'dy' });
  await wait();
  out.afterGoodParse = { tabs: calls.tabs.slice() };
  // 3) 批量链接成功
  await onClicked({ menuItemId: 'qy-batch-link', linkUrl: 'https://v.douyin.com/abc/' }, { id: 3, url: 'https://www.douyin.com/', title: 'dy' });
  await wait();
  out.afterBatchOk = { toast: calls.toast.slice() };
  // 4) 批量失败
  await onClicked({ menuItemId: 'qy-batch-link', linkUrl: 'https://v.douyin.com/failinbox/' }, { id: 3, url: 'https://www.douyin.com/', title: 'dy' });
  await wait();
  out.afterBatchFail = { toast: calls.toast.slice() };
  // 5) 批量非网页
  await onClicked({ menuItemId: 'qy-batch-page' }, { id: 3, url: 'file:///Users/x/a.html', title: 'file' });
  await wait();
  out.afterBatchBad = { toast: calls.toast.slice() };
  console.log(JSON.stringify(out));
})();
"""
        cls.tmp_js = os.path.join(HERE, "_tmp_bg_probe.js")
        cls.tmp_bg = os.path.join(HERE, "_tmp_bg_src.js")
        with open(cls.tmp_js, "w", encoding="utf-8") as f:
            f.write(cls.script)
        with open(cls.tmp_bg, "w", encoding="utf-8") as f:
            f.write(cls.bg)
        r = subprocess.run([cls.node, cls.tmp_js, cls.tmp_bg], capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            raise AssertionError("node probe failed: " + r.stderr[:800])
        import json
        cls.out = json.loads(r.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        for p in (getattr(cls, "tmp_js", None), getattr(cls, "tmp_bg", None)):
            try:
                os.remove(p)
            except OSError:
                pass

    def test_menu_is_single_level(self):
        """v1.31：右键菜单精简为一级 —— 不再有父菜单，链接与页面各自只出现对应的一层菜单项。"""
        menus = {m["id"]: m for m in self.out["menus"]}
        self.assertNotIn("qy-m-parse", menus)
        self.assertNotIn("qy-m-batch", menus)
        for mid in ("qy-parse-link", "qy-parse-page", "qy-batch-link", "qy-batch-page"):
            self.assertIn(mid, menus)
            self.assertNotIn("parentId", menus[mid], mid)
        self.assertEqual(menus["qy-parse-link"]["contexts"], ["link"])
        self.assertEqual(menus["qy-batch-link"]["contexts"], ["link"])
        self.assertEqual(menus["qy-parse-page"]["contexts"], ["page", "video", "image"])
        self.assertEqual(menus["qy-batch-page"]["contexts"], ["page", "video", "image"])
        self.assertEqual(menus["qy-parse-link"]["title"], "用清影解析这个链接")
        self.assertEqual(menus["qy-batch-link"]["title"], "把这个链接加入清影批量列表")
        # 平台范围提示不再塞在括号里（避免误读）
        for m in menus.values():
            if "title" in m:
                self.assertNotIn("自动找视频帖子", m["title"])

    def test_unsupported_page_parse_feedback(self):
        t = self.out["afterBadParse"]["toast"]
        self.assertTrue(any("不支持解析" in x for x in t), t)
        # 没有把 chrome:// 链接塞进 /?url=
        self.assertFalse(any("chrome" in u for u in self.out["afterBadParse"]["tabs"]), self.out["afterBadParse"]["tabs"])

    def test_good_parse_opens_parse_url(self):
        tabs = self.out["afterGoodParse"]["tabs"]
        self.assertTrue(any(u.startswith("http://127.0.0.1:8070/?url=") and "douyin" in u for u in tabs), tabs)

    def test_batch_success_and_failure_feedback(self):
        ok = self.out["afterBatchOk"]["toast"][-1]
        self.assertIn("已加入清影批量列表（共 2 条）", ok)
        bad = self.out["afterBatchFail"]["toast"][-1]
        self.assertIn("加入批量列表失败", bad)
        self.assertIn("清影没有启动", bad)

    def test_batch_non_web_url_feedback(self):
        last = self.out["afterBatchBad"]["toast"][-1]
        self.assertIn("不能加入批量列表", last)


class TestPopupContracts(unittest.TestCase):
    def setUp(self):
        self.html = read(os.path.join(EXT, "popup.html"))
        self.js = read(os.path.join(EXT, "popup.js"))

    def test_three_sections(self):
        h = self.html
        self.assertIn("本浏览器登录态", h)
        self.assertIn("当前页面", h)
        self.assertIn("清影已保存的 Cookie", h)
        # 主操作只有一个（一键获取并发送）
        self.assertEqual(h.count('class="btn primary"'), 1)
        # 详情可折叠
        self.assertIn("<details class=\"fold\"", h)
        # 状态与保存分开表达
        self.assertIn("已登录平台", h)
        self.assertIn("清影已保存", h)

    def test_three_states_and_guidance(self):
        j = self.js
        self.assertIn("已就绪", j)
        self.assertIn("未配置", j)
        self.assertIn("未登录", j)
        self.assertIn("canSend: b > 0", j)       # 只有本浏览器有 Cookie 才能发送
        self.assertIn("gologin", j)              # 未登录 → 去登录引导
        self.assertIn("去登录", j)
        self.assertIn("未探测到已登录的受支持平台", j)
        # 没有改动既有接口调用
        for api in ("/api/ping", "/api/cookie/status", "/api/cookie/from_browser", "/api/cookie/clear_all"):
            self.assertIn(api, j)

    def test_js_syntax_ok(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        for f in ("popup.js", "background.js"):
            r = subprocess.run([node, "--check", os.path.join(EXT, f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[:300])


class TestHomepageUiContracts(unittest.TestCase):
    def setUp(self):
        self.s = read(os.path.join(APP, "static", "index.html"))

    def test_mobile_nav_title_cover(self):
        s = self.s
        # 导航：记录 / 批量解析 带图标 + 文字，窄屏由既有规则隐藏文字只留图标
        self.assertIn('id="recordsBtn"', s)
        self.assertIn('aria-label="下载记录"', s)
        self.assertIn('aria-label="批量解析"', s)
        # 标题语义词组不拆开（避免出现孤立的「片。」）
        self.assertIn(".hero h1 span{color:var(--accent); display:inline-block}", s)
        # 窄屏封面高度上限
        self.assertIn(".media{max-height:176px}", s)

    def test_bili_config_groups_and_explanations(self):
        s = self.s
        for t in ("视频画质", "视频编码", "音频格式", "bcfg-hint", "决定输出视频的清晰度",
                  "M4A 原声 = 原音频轨直接封装", "只保存声音", "输出 MP4 视频"):
            self.assertIn(t, s)
        # 选中态更明显（勾号）
        self.assertIn(".bchip.on::before{content:'✓'", s)
        # 不改变真实选项集合
        self.assertIn("var BQ = [['auto', '自动最高'], ['4k', '4K'], ['1080p+', '1080P+'], ['1080p', '1080P'], ['720p', '720P'], ['480p', '480P'], ['360p', '360P']];", s)
        self.assertIn("var BA = [['m4a', 'M4A 原声'], ['mp3', 'MP3 192k']];", s)

    def test_bili_parts_list_improvements(self):
        s = self.s
        self.assertIn('class="bpq" data-bpq="${i}"', s)          # 每 P 画质徽标
        self.assertIn('data-bact="preview" title="单独播放这一 P"', s)  # 常用操作外提
        self.assertIn('data-bact="one" title="单独下载这一 P"', s)
        # 菜单只留非常用操作「查看实际画质」
        self.assertEqual(s.count('<button type="button" data-bact="look">查看实际画质</button>'), 1)
        self.assertNotIn('<button type="button" data-bact="preview">${svg.play} 单独播放</button>', s)
        # 展开入口增强 + 汇总区
        self.assertIn(".bpmorebtn::after{content:'▾'", s)
        self.assertIn(".bfoot .bgo{flex:none;white-space:nowrap}", s)
        # 默认全选 / 画质校验逻辑保持不变
        self.assertIn("if (!d._bsel) d._bsel = new Set(P.map((_, i) => i));", s)
        self.assertIn("const prob = bpCfgProblem(d, bpCommonAvail(d));", s)

    def test_yt_task_hint_without_fake_retry(self):
        s = self.s
        self.assertIn("回到上面的结果卡重新点下载即可", s)
        self.assertIn("const canRetry = !isYt &&", s)   # YT 任务仍不提供重试按钮
        self.assertIn("notice", s)
        self.assertIn("sp.get('notice')", s)


if __name__ == "__main__":
    unittest.main(verbosity=2)
