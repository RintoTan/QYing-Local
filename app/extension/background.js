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
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: 'qy-parse-link', title: '用清影解析此链接', contexts: ['link'] });
    chrome.contextMenus.create({ id: 'qy-parse-page', title: '用清影解析当前页面（X / 微博自动找视频帖子）', contexts: ['page', 'video', 'image'] });
    chrome.contextMenus.create({ id: 'qy-batch-link', title: '加入清影批量列表（此链接）', contexts: ['link'] });
    chrome.contextMenus.create({ id: 'qy-batch-page', title: '加入清影批量列表（当前页 / 视频帖子）', contexts: ['page', 'video', 'image'] });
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

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  const id = info.menuItemId;
  try {
    if (id === 'qy-parse-link') { openParse(info.linkUrl || (tab && tab.url)); return; }
    if (id === 'qy-batch-link') { await postInbox(info.linkUrl || (tab && tab.url), (tab && tab.title) || ''); return; }
    if (id === 'qy-parse-page') { const u = await resolveTarget(tab); openParse(u); return; }
    if (id === 'qy-batch-page') { const u = await resolveTarget(tab); await postInbox(u, (tab && tab.title) || ''); return; }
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
