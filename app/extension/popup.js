/* 清影 Cookie 助手 1.1.1
 * - 只按受支持平台的域名逐个读取 Cookie（chrome.cookies.getAll({domain})），不整库读取
 * - 状态卡：清影运行状态、本浏览器已登录探测、清影里已保存多少平台、最近刷新时间；可点「刷新 / 刷新状态」
 * - 弹窗列出各平台；高亮当前站点；点某一行的「发送」只发那个平台
 * - 「用清影解析当前链接」→ http://127.0.0.1:8070/?url=…
 * - 「清除清影里已保存的登录态」：点两次确认后调 /api/cookie/clear_all
 */
const API = 'http://127.0.0.1:8070';
const $ = (s) => document.querySelector(s);

const go = $('#go'), msg = $('#msg'), list = $('#list');
const conn = $('#conn'), connTxt = $('#connTxt');
const refreshBtn = $('#refresh'), refreshBtn2 = $('#refresh2');
const curHost = $('#curHost'), curPlat = $('#curPlat'), parseCur = $('#parseCur');
const ovSum = $('#ovSum'), clearBtn = $('#clearAll');
const stLocal = $('#stLocal'), stSaved = $('#stSaved'), stTime = $('#stTime');
const localChips = $('#localChips'), localFold = $('#localFold');

let STATUS = null;         // /api/cookie/status
let BROWSER = {};          // key -> 本浏览器探测到的 Cookie 项数
let CUR = { url: '', host: '', key: '' };
let UP = false, VER = '';
let CLEAR_ARMED = false, CLEAR_TIMER = null;
let REFRESHING = false;

function say(text, cls) { msg.textContent = text || ''; msg.className = cls || ''; }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

function hostMatch(host, domains) {
  host = (host || '').toLowerCase();
  return (domains || []).some((d) => {
    d = String(d).toLowerCase();
    return host === d || host.endsWith('.' + d);
  });
}

async function ping() {
  try {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 1500);
    const r = await fetch(API + '/api/ping', { cache: 'no-store', signal: ctl.signal });
    clearTimeout(t);
    const j = await r.json();
    UP = !!(j && j.ok);
    VER = (j && j.version) || '';
  } catch (e) { UP = false; VER = ''; }
  conn.className = 'conn ' + (UP ? 'on' : 'off');
  connTxt.textContent = UP ? '运行中' : '未启动';
  conn.title = UP ? ('清影运行中 · ' + (/^v/i.test(VER) ? VER : 'v' + VER) + '（127.0.0.1:8070）') : '清影未启动（127.0.0.1:8070）';
  return UP;
}

async function getStatus() {
  const r = await fetch(API + '/api/cookie/status', { cache: 'no-store' });
  const j = await r.json();
  if (!j.ok) throw new Error('status');
  STATUS = j;
  return j;
}

/* 只取某个平台域名下的 Cookie（v1.1 起不再用 getAll({}) 读整个浏览器）；返回去重后的 Cookie 数组 */
async function collectFor(platforms) {
  const out = [], seen = new Set();
  for (const p of (platforms || [])) {
    for (const d of (p.domains || [])) {
      let cs = [];
      try { cs = await chrome.cookies.getAll({ domain: d }); } catch (e) { cs = []; }
      for (const ck of (cs || [])) {
        const k = (ck.domain || '') + '|' + ck.name + '|' + (ck.path || '/');
        if (seen.has(k)) continue;
        seen.add(k);
        out.push({ name: ck.name, value: ck.value, domain: ck.domain, path: ck.path,
                   secure: ck.secure, expirationDate: ck.expirationDate });
      }
    }
  }
  return out;
}

/* 本浏览器登录探测：只数 Cookie 条数（不发送），用来在状态卡和列表里显示「本浏览器已登录」 */
async function probeBrowser() {
  const map = {};
  for (const p of ((STATUS && STATUS.platforms) || [])) {
    let n = 0;
    try {
      const cs = await collectFor([p]);
      n = cs.length;
    } catch (e) { n = 0; }
    map[p.key] = n;
  }
  BROWSER = map;
}

function renderConn() {}

function renderSummary() {
  const ps = (STATUS && STATUS.platforms) || [];
  const on = ps.filter((p) => p.configured).length;
  ovSum.textContent = `已保存 ${on} / ${ps.length}`;
  const savedTxt = ps.length ? `<b>${on}</b> / ${ps.length} 个平台` : '—';
  stSaved.innerHTML = savedTxt + (ps.length && !UP ? ' <span style="color:var(--red)">· 清影未启动</span>' : '');

  const hit = ps.filter((p) => (BROWSER[p.key] || 0) > 0);
  if (localChips) {
    localChips.innerHTML = hit.length
      ? hit.map((p) => `<span class="chip">${esc(p.name)}</span>`).join('')
      : '<span class="chip none">未探测到已登录的受支持平台</span>';
  }
  if (!UP && !hit.length) {
    stLocal.innerHTML = '<span style="color:var(--muted)">请先启动清影，再点刷新</span>';
  } else if (!hit.length) {
    stLocal.innerHTML = '<span style="color:var(--muted)">未探测到已登录的受支持平台</span>';
  } else {
    stLocal.innerHTML = `<b>已登录 ${hit.length} 个平台</b>`;
  }
  if (localFold) localFold.hidden = !hit.length;
  const now = new Date();
  stTime.textContent = now.toLocaleTimeString('zh-CN', { hour12: false }) + ' · 只读探测，不发送 Cookie';
}

/* 平台状态（v1.30 INT-04-03 统一三态）：
   - 已就绪：清影已保存该平台 Cookie（绿色点 + 绿色文字）
   - 未配置：清影还没保存，但本浏览器已登录，可以直接「发送」（琥珀色）
   - 未登录：两边都没有，给「去登录」引导（灰色）
   只有本浏览器确实探测到 Cookie 时「发送」才可用；数量作为次要信息显示。 */
function platformState(p) {
  const b = BROWSER[p.key] || 0;
  if (p.configured) return { cls: 'ready', label: '已就绪', sub: (p.count || 0) + ' 项', canSend: b > 0, hasBrowser: b > 0 };
  if (b > 0) return { cls: 'unset', label: '未配置', sub: '', canSend: true, hasBrowser: true };
  return { cls: 'nologin', label: '未登录', sub: '', canSend: false, hasBrowser: false };
}

function renderOverview() {
  if (!STATUS || !STATUS.platforms) return;
  const ps = STATUS.platforms;
  list.textContent = '';
  ps.slice().sort((a, b) => ((b.key === CUR.key) - (a.key === CUR.key)) || ((b.configured ? 1 : 0) - (a.configured ? 1 : 0)))
    .forEach((p) => {
      const S = platformState(p);
      const el = document.createElement('div');
      el.className = 'row' + (S.cls === 'ready' ? ' ok' : '') + (p.key === CUR.key ? ' cur' : '');
      const nm = document.createElement('span'); nm.className = 'name'; nm.textContent = p.name;
      const bd = document.createElement('span');
      bd.className = 'bdot ' + S.cls;
      bd.title = S.hasBrowser
        ? `本浏览器已登录（探测到 ${BROWSER[p.key]} 项 Cookie）` : '本浏览器未探测到登录 Cookie';
      const st = document.createElement('span'); st.className = 'st ' + S.cls;
      st.textContent = S.label;
      if (S.sub) {
        const em = document.createElement('em'); em.textContent = ' · ' + S.sub; st.appendChild(em);
      }
      el.appendChild(bd); el.appendChild(nm); el.appendChild(st);

      if (S.canSend) {
        const b = document.createElement('button');
        b.type = 'button'; b.className = 'send'; b.textContent = '发送';
        b.title = '只读取并发送 ' + p.name + ' 的 Cookie';
        b.addEventListener('click', async () => {
          list.querySelectorAll('.send').forEach((x) => { x.disabled = true; });
          try { await sendCookies([p], p.name); }
          catch (e) { say('发送失败：' + String((e && e.message) || e), 'bad'); }
          list.querySelectorAll('.send').forEach((x) => { x.disabled = false; });
        });
        el.appendChild(b);
      } else if (S.cls === 'ready') {
        const ns = document.createElement('span'); ns.className = 'nosend'; ns.textContent = '—';
        ns.title = '本浏览器未登录该平台，登录后可重新发送';
        el.appendChild(ns);
      } else {
        // 未登录：给「去登录」引导（打开该平台首个受支持域名）
        const dom = ((p.domains || [])[0] || '').replace(/^[.]+/, '');
        const go = document.createElement('button');
        go.type = 'button'; go.className = 'gologin'; go.textContent = '去登录';
        go.title = dom ? ('在新标签页打开 ' + dom + '，登录后再点刷新') : '请先在浏览器登录该平台';
        go.addEventListener('click', () => {
          if (!dom) { say('请先在浏览器登录 ' + p.name + '，再点刷新', 'warn'); return; }
          try { chrome.tabs.create({ url: 'https://' + dom }); } catch (e) { window.open('https://' + dom); }
        });
        el.appendChild(go);
      }
      list.appendChild(el);
    });
}

async function initCurrent() {
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const t = tabs && tabs[0];
    if (!t || !t.url || !/^https?:\/\//i.test(t.url)) { curHost.textContent = '不是网页'; parseCur.disabled = true; return; }
    const u = new URL(t.url);
    CUR.url = t.url; CUR.host = u.hostname;
    curHost.textContent = u.hostname + (u.pathname && u.pathname !== '/' ? '…' : '');
    curHost.title = t.url;
    parseCur.disabled = !UP;
    if (addBatch) addBatch.disabled = !UP;
    const p = ((STATUS && STATUS.platforms) || []).find((x) => hostMatch(CUR.host, x.domains));
    if (p) { CUR.key = p.key; curPlat.hidden = false; curPlat.textContent = '当前 · ' + p.name; }
  } catch (e) { /* 读不到当前标签页就保持禁用 */ }
}

async function refreshAll(manual) {
  if (REFRESHING) return;
  REFRESHING = true;
  refreshBtn.classList.add('spin');
  if (manual) say('正在刷新状态…');
  try {
    await ping();
    if (UP) {
      try { await getStatus(); } catch (e) { /* 状态接口失败保留旧数据 */ }
      await initCurrent();
      await probeBrowser();
    } else {
      curPlat.hidden = true;
      parseCur.disabled = true;
    }
    renderSummary();
    renderOverview();
    go.disabled = !UP || !STATUS;
    if (manual) {
      if (UP) { say('状态已刷新', 'ok'); }
      else { say('清影没有启动：先双击 QYingLocal.exe 启动，再点刷新。', 'bad'); }
    }
  } finally {
    REFRESHING = false;
    refreshBtn.classList.remove('spin');
  }
  try { chrome.runtime.sendMessage({ type: 'qy-refresh-badge' }, () => void chrome.runtime.lastError); } catch (e) {}
}

async function sendCookies(platforms, label) {
  say('正在读取' + (label || '受支持平台') + '的 Cookie…');
  const cookies = await collectFor(platforms || []);
  if (!cookies.length) {
    say('没有读到这些平台的 Cookie：请先在当前浏览器登录对应网站，再点一次。', 'warn');
    return;
  }
  say('读到 ' + cookies.length + ' 项 Cookie，正在发送给清影…');
  const res = await fetch(API + '/api/cookie/from_browser', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cookies }),
  });
  const data = await res.json();
  if (!data.ok) throw new Error(data.error || '清影返回失败');
  if (data.platforms) { STATUS = STATUS || {}; STATUS.platforms = data.platforms; }
  const saved = data.saved || [];
  const skipped = (data.results || []).filter((r) => !r.saved).map((r) => r.name + '：' + (r.reason || '跳过'));
  let text = saved.length ? ('已保存：' + saved.join('、') + '。回清影「登录态」里查看即可使用。')
                          : (data.message || '没有检测到已登录的受支持平台');
  if (skipped.length) text += '（未保存：' + skipped.join('；') + '）';
  say(text, saved.length ? 'ok' : 'warn');
  try { await probeBrowser(); } catch (e) {}
  renderSummary();
  renderOverview();
}

const addBatch = $('#addBatch'), openBatch = $('#openBatch');
if (addBatch) addBatch.addEventListener('click', () => {
  addBatch.disabled = true; say('正在加入批量列表…');
  chrome.runtime.sendMessage({ type: 'qy-add-current' }, (res) => {
    addBatch.disabled = false;
    if (chrome.runtime.lastError) { say('加入失败：' + chrome.runtime.lastError.message, 'bad'); return; }
    if (res && res.ok) { say('已加入批量列表（共 ' + res.count + ' 条），打开「批量解析」即可看到', 'ok'); if (openBatch) openBatch.textContent = '打开批量解析（' + res.count + ' 条待处理）'; }
    else say('加入失败：' + ((res && res.error) || '清影没有启动'), 'bad');
  });
});
if (openBatch) openBatch.addEventListener('click', () => { try { chrome.tabs.create({ url: API + '/batch' }); setTimeout(function(){ window.close(); }, 80); } catch (e) { window.open(API + '/batch'); } });

parseCur.addEventListener('click', () => {
  if (!CUR.url) return;
  chrome.tabs.create({ url: API + '/?url=' + encodeURIComponent(CUR.url) });
  window.close();
});

go.addEventListener('click', async () => {
  if (!STATUS || !STATUS.platforms) return;
  go.disabled = true;
  try { await sendCookies(STATUS.platforms, '受支持平台'); }
  catch (e) {
    const text = String((e && e.message) || e);
    if (/Failed to fetch|NetworkError|Load failed/i.test(text)) {
      say('连不上清影（127.0.0.1:8070）：请先启动清影，再点一次。', 'bad');
      await ping(); renderSummary();
    } else { say('获取失败：' + text, 'bad'); }
  }
  go.disabled = !UP;
});

refreshBtn.addEventListener('click', () => refreshAll(true));
refreshBtn2.addEventListener('click', () => refreshAll(true));

clearBtn.addEventListener('click', async () => {
  if (!CLEAR_ARMED) {
    CLEAR_ARMED = true;
    clearBtn.classList.add('armed');
    clearBtn.textContent = '再点一次：确认清除清影里全部登录态';
    CLEAR_TIMER = setTimeout(() => {
      CLEAR_ARMED = false;
      clearBtn.classList.remove('armed');
      clearBtn.textContent = '清除清影里已保存的登录态';
    }, 4000);
    return;
  }
  clearTimeout(CLEAR_TIMER); CLEAR_ARMED = false;
  clearBtn.classList.remove('armed'); clearBtn.disabled = true;
  try {
    const r = await fetch(API + '/api/cookie/clear_all', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
    });
    const j = await r.json();
    say(j.message || (j.ok ? '已清除清影里保存的登录态' : (j.error || '清除失败')), j.ok ? 'ok' : 'bad');
    if (j.ok) { try { await getStatus(); } catch (e) {} renderSummary(); renderOverview(); }
  } catch (e) { say('连不上清影（127.0.0.1:8070）', 'bad'); }
  clearBtn.disabled = false;
  clearBtn.textContent = '清除清影里已保存的登录态';
});

refreshAll(false);

/* v1.3：清影页面点「用扩展一键获取」时，由扩展打开 popup.html?auto=1 —— 这里等状态就绪后自动点一次
   「一键获取并发送到清影」，用户不用再点。工具栏打开的弹窗地址里没有 auto=1，不会自动发。 */
(function autoSendFromPage() {
  if (!/[?&]auto=1\b/.test(location.search)) return;
  if (location.protocol !== 'chrome-extension:') return;
  let tries = 0;
  const timer = setInterval(() => {
    tries++;
    if (UP && STATUS && STATUS.platforms && !go.disabled) {
      clearInterval(timer);
      if (!/正在/.test(msg.textContent || '')) go.click();
      return;
    }
    if (tries >= 25) {
      clearInterval(timer);
      say(UP ? '没读到平台列表：请点下面的「一键获取并发送到清影」。' : '清影没有启动：先打开清影，再点「一键获取并发送到清影」。', 'bad');
    }
  }, 300);
})();
