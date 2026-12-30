/* 清影 Cookie 助手 1.2 · 后台：右键解析 / 加入批量列表（支持 X、微博列表页自动找视频帖子）/ 红点 */
const API = 'http://127.0.0.1:8070';

async function ping() {
  try {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), 1500);
    const r = await fetch(API + '/api/ping', { cache: 'no-store', signal: ctl.signal });
    clearTimeout(timer);
    const j = await r.json();
    return !!(j && j.ok);
  } catch (e) {
    return false;
  }
}

async function refreshBadge() {
  const up = await ping();
  try {
    if (up) {
      await chrome.action.setBadgeText({ text: '' });
      await chrome.action.setTitle({ title: '清影 QYing Local · Cookie 助手（清影运行中）' });
    } else {
      await chrome.action.setBadgeText({ text: '●' });
      await chrome.action.setBadgeBackgroundColor({ color: '#E5484D' });
      if (chrome.action.setBadgeTextColor) chrome.action.setBadgeTextColor({ color: '#FFFFFF' });
      await chrome.action.setTitle({ title: '清影 QYing Local · Cookie 助手（清影未启动）' });
    }
  } catch (e) { /* 忽略 */ }
  return up;
}

function openPage(dir) {
  chrome.tabs.create({ url: API + dir });
}

function openParse(url) {
  if (!url || !/^https?:\/\//i.test(url)) return;
  chrome.tabs.create({ url: API + '/?url=' + encodeURIComponent(url) });
}

/* v1.30 INT-04-03：右键菜单明确反馈
   - 非网页（chrome://、file://、空白页等）不能解析：在页面上弹一个轻提示，并在清影已启动时打开首页显示同一原因
   - 加入批量列表成功 / 失败都给出提示，不再「点了没反应」
   - 轻提示只注入当前标签页，不改页面内容；注入失败（浏览器内部页）时静默忽略 */
function isWebUrl(u) { return /^https?:\/\//i.test(u || ''); }

function toastTab(tabId, text) {
  if (!tabId) return;
  try {
    chrome.scripting.executeScript({
      target: { tabId: tabId },
      args: [text],
      func: function (msg) {
        try {
          var id = '__qy_toast';
          var old = document.getElementById(id);
          if (old) old.remove();
          var d = document.createElement('div');
          d.id = id; d.textContent = msg;
          d.style.cssText = 'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:2147483647;max-width:80vw;padding:10px 16px;border-radius:12px;background:rgba(23,24,28,.94);color:#fff;font:600 13px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;box-shadow:0 12px 30px rgba(0,0,0,.35);pointer-events:none;opacity:0;transition:opacity .2s;text-align:center';
          document.documentElement.appendChild(d);
          requestAnimationFrame(function () { d.style.opacity = '1'; });
          setTimeout(function () { d.style.opacity = '0'; setTimeout(function () { d.remove(); }, 250); }, 2800);
        } catch (e) {}
      },
    }).catch(function () {});
  } catch (e) {}
}

async function openNotice(text) {
  if (!(await ping())) return;
  chrome.tabs.create({ url: API + '/?notice=' + encodeURIComponent(text) });
}

async function postInbox(url, title) {
  if (!url || !/^https?:\/\//i.test(url)) return { ok: false };
  try {
    const r = await fetch(API + '/api/batch/inbox', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: url, title: title || '' }),
    });
    return await r.json();
  } catch (e) {
    return { ok: false, error: '清影没有启动' };
  }
}

/* 注入到页面里执行：X / 微博 的时间线、搜索页里没有「当前页」可解析，找一条带视频的帖子链接 */
function pickVideoTarget() {
  var host = location.hostname || '';
  function first(sel) { var e = document.querySelector(sel); return e ? e.href : ''; }
  if (/(^|\.)x\.com$/.test(host) || /(^|\.)twitter\.com$/.test(host)) {
    var arts = document.querySelectorAll('article');
    for (var i = 0; i < arts.length; i++) {
      if (arts[i].querySelector('video, [data-testid="videoComponent"], [data-testid="playButton"]')) {
        var a = arts[i].querySelector('a[href*="/status/"]');
        if (a) return a.href;
      }
    }
    return first('a[href*="/status/"]') || location.href;
  }
  if (/weibo\.(com|cn)$/.test(host)) {
    var items = document.querySelectorAll('article, .wb-item, [action-type="feed_list_item"]');
    for (var j = 0; j < items.length; j++) {
      if (items[j].querySelector('video, .wb-video, [action-type="feed_list_item"] video')) {
        var l = items[j].querySelector('a[href*="/detail/"], a[href*="/status/"]');
        if (l) return l.href;
      }
    }
    return first('a[href*="/detail/"]') || location.href;
  }
  return location.href;
}

async function resolveTarget(tab) {
  if (!tab || !tab.id) return (tab && tab.url) || '';
  var host = '';
  try { host = new URL(tab.url).hostname; } catch (e) { return tab.url || ''; }
  if (/(^|\.)x\.com$/.test(host) || /(^|\.)twitter\.com$/.test(host) || /weibo\.(com|cn)$/.test(host)) {
    try {
      var res = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: pickVideoTarget });
      var u = res && res[0] && res[0].result;
      if (u && /^https?:\/\//.test(u)) return u;
    } catch (e) { /* 页面可能不允许注入，退回当前页链接 */ }
  }
  return tab.url || '';
}

function setupMenu() {
  /* v1.30 INT-04-03：分两个父菜单，避免「解析」和「加入批量列表」被误看成同一件事；
     子项只说对象（链接 / 当前页面），平台范围与识别逻辑保持不变。 */
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: 'qy-m-parse', title: '用清影解析并下载', contexts: ['link', 'page', 'video', 'image'] });
    chrome.contextMenus.create({ id: 'qy-parse-link', parentId: 'qy-m-parse', title: '解析这个链接', contexts: ['link'] });
    chrome.contextMenus.create({ id: 'qy-parse-page', parentId: 'qy-m-parse', title: '解析当前页面', contexts: ['page', 'video', 'image'] });
    chrome.contextMenus.create({ id: 'qy-m-batch', title: '加入清影批量列表', contexts: ['link', 'page', 'video', 'image'] });
    chrome.contextMenus.create({ id: 'qy-batch-link', parentId: 'qy-m-batch', title: '加入这个链接', contexts: ['link'] });
    chrome.contextMenus.create({ id: 'qy-batch-page', parentId: 'qy-m-batch', title: '加入当前页面', contexts: ['page', 'video', 'image'] });
  });
}

chrome.runtime.onInstalled.addListener(() => {
  setupMenu();
  chrome.alarms.create('qy-ping', { periodInMinutes: 1 });
  refreshBadge();
});
chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create('qy-ping', { periodInMinutes: 1 });
  refreshBadge();
});
chrome.alarms.onAlarm.addListener((a) => {
  if (a && a.name === 'qy-ping') refreshBadge();
});
chrome.tabs.onActivated.addListener(() => { refreshBadge(); });
chrome.windows.onFocusChanged.addListener(() => { refreshBadge(); });

function isFeedSite(u) {
  try {
    const h = new URL(u).hostname;
    return /(^|\.)x\.com$/.test(h) || /(^|\.)twitter\.com$/.test(h) || /weibo\.(com|cn)$/.test(h);
  } catch (e) { return false; }
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const id = info.menuItemId;
  const tabId = tab && tab.id;
  const title = (tab && tab.title) || '';
  try {
    if (id === 'qy-parse-link' || id === 'qy-parse-page') {
      let u = id === 'qy-parse-link' ? (info.linkUrl || (tab && tab.url)) : (tab && tab.url);
      if (id === 'qy-parse-page') {
        const r = await resolveTarget(tab);
        if (r && r !== u && isFeedSite(u)) toastTab(tabId, '清影：当前页面没有识别到视频帖子，将解析这个页面链接');
        u = r || u;
      }
      if (!isWebUrl(u)) {
        toastTab(tabId, '清影：这个页面不支持解析，仅支持 http / https 网页链接');
        openNotice('这个页面不支持解析，仅支持打开 http / https 网页后使用清影。');
        return;
      }
      openParse(u);
      return;
    }
    if (id === 'qy-batch-link' || id === 'qy-batch-page') {
      let u = id === 'qy-batch-link' ? (info.linkUrl || (tab && tab.url)) : (tab && tab.url);
      if (id === 'qy-batch-page') {
        const r = await resolveTarget(tab);
        if (r && r !== u && isFeedSite(u)) toastTab(tabId, '清影：当前页面没有识别到视频帖子，将加入这个页面链接');
        u = r || u;
      }
      if (!isWebUrl(u)) {
        toastTab(tabId, '清影：这个页面不能加入批量列表，仅支持 http / https 网页链接');
        return;
      }
      const r = await postInbox(u, title);
      if (r && r.ok) toastTab(tabId, '已加入清影批量列表（共 ' + (r.count || 1) + ' 条），打开「批量解析」即可看到');
      else toastTab(tabId, '加入批量列表失败：' + ((r && r.error) || '清影没有启动，请先打开清影'));
      return;
    }
  } catch (e) { /* 忽略 */ }
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === 'qy-ping') { refreshBadge().then((up) => sendResponse({ up: up })); return true; }
  if (msg && msg.type === 'qy-refresh-badge') { refreshBadge(); }
  if (msg && msg.type === 'qy-add-current') {
    (async () => {
      try {
        const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
        const t = tabs && tabs[0];
        if (!t) { sendResponse({ ok: false, error: '没有当前标签页' }); return; }
        const u = await resolveTarget(t);
        const r = await postInbox(u, t.title || '');
        sendResponse({ ok: !!(r && r.ok), count: r && r.count, url: u });
      } catch (e) { sendResponse({ ok: false, error: String(e) }); }
    })();
    return true;
  }
  if (msg && msg.type === 'qy-open-batch') { openPage('/batch'); sendResponse({ ok: true }); return false; }
  return false;
});

/* v1.3：清影页面（http://127.0.0.1:8070）经 externally_connectable 直接叫醒扩展。
   qy-hello → 探活（页面据此判断「装没装」）；qy-open → 由扩展自己开 popup 窗口（?auto=1 会自动发送），
   比网页 window.open('chrome-extension://…') 可靠（后者会被 Chrome 以 ERR_BLOCKED_BY_CLIENT 拦掉）。 */
function openWakePopup() {
  return new Promise((resolve) => {
    try {
      chrome.windows.create({
        url: chrome.runtime.getURL('popup.html?auto=1'),
        type: 'popup', width: 400, height: 700, focused: true,
      }, (w) => {
        const err = chrome.runtime.lastError;
        resolve({ ok: !!w && !err, error: err ? err.message : '' });
      });
    } catch (e) { resolve({ ok: false, error: String(e) }); }
  });
}

chrome.runtime.onMessageExternal.addListener((msg, sender, sendResponse) => {
  const t = msg && msg.type;
  if (t === 'qy-hello') {
    let version = '';
    try { version = chrome.runtime.getManifest().version; } catch (e) {}
    sendResponse({ ok: true, version: version });
    return false;
  }
  if (t === 'qy-open') {
    openWakePopup().then((r) => sendResponse(r));
    return true;
  }
  return false;
});
