/* 清影 Cookie 助手 1.1 · 后台：右键菜单「用清影解析此链接」+ 工具栏红点（清影是否在运行） */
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
      await chrome.action.setTitle({ title: '清影 Cookie 助手 · 清影运行中' });
    } else {
      await chrome.action.setBadgeText({ text: '●' });
      await chrome.action.setBadgeBackgroundColor({ color: '#E5484D' });
      if (chrome.action.setBadgeTextColor) chrome.action.setBadgeTextColor({ color: '#FFFFFF' });
      await chrome.action.setTitle({ title: '清影 Cookie 助手 · 清影未启动（红点）' });
    }
  } catch (e) { /* 忽略 */ }
  return up;
}

function openParse(url) {
  if (!url || !/^https?:\/\//i.test(url)) return;
  chrome.tabs.create({ url: API + '/?url=' + encodeURIComponent(url) });
}

function setupMenu() {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: 'qy-parse-link', title: '用清影解析此链接', contexts: ['link'] });
    chrome.contextMenus.create({ id: 'qy-parse-page', title: '用清影解析当前页面', contexts: ['page', 'video', 'image'] });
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

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'qy-parse-link') openParse(info.linkUrl || (tab && tab.url));
  else if (info.menuItemId === 'qy-parse-page') openParse((tab && tab.url) || info.pageUrl);
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === 'qy-ping') { refreshBadge().then((up) => sendResponse({ up: up })); return true; }
  if (msg && msg.type === 'qy-refresh-badge') { refreshBadge(); }
  return false;
});
