/* 清影 Cookie 助手 1.1
 * - 只按受支持平台的域名逐个读取 Cookie（chrome.cookies.getAll({domain})），不再整库读取
 * - 弹窗列出清影里的登录态概览；高亮当前站点所属平台；点某一行的「发送」只发那个平台
 * - 「用清影解析当前链接」：打开 http://127.0.0.1:8070/?url=…
 * - 「清除清影里已保存的登录态」：点两次确认后调 /api/cookie/clear_all
 */
const API = 'http://127.0.0.1:8070';
const $ = (s) => document.querySelector(s);

const go = $('#go'), msg = $('#msg'), list = $('#list'), conn = $('#conn');
const curHost = $('#curHost'), curPlat = $('#curPlat'), parseCur = $('#parseCur');
const ovSum = $('#ovSum'), clearBtn = $('#clearAll');

let STATUS = null;
let CUR = { url: '', host: '', key: '' };
let CLEAR_ARMED = false, CLEAR_TIMER = null;

function say(text, cls) { msg.textContent = text || ''; msg.className = cls || ''; }

function hostMatch(host, domains) {
  host = (host || '').toLowerCase();
  return (domains || []).some((d) => {
    d = String(d).toLowerCase();
    return host === d || host.endsWith('.' + d);
  });
}

async function getStatus() {
  const r = await fetch(API + '/api/cookie/status', { cache: 'no-store' });
  const j = await r.json();
  if (!j.ok) throw new Error('status');
  STATUS = j;
  return j;
}

/* 只取这些平台对应域名的 Cookie（v1.1 起不再用 getAll({}) 读整个浏览器） */
async function collectFor(platforms) {
  const out = [], seen = new Set();
  for (const p of platforms) {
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
  if (data.platforms) { STATUS = STATUS || {}; STATUS.platforms = data.platforms; renderOverview(); }
  const saved = data.saved || [];
  const skipped = (data.results || []).filter((r) => !r.saved).map((r) => r.name + '：' + (r.reason || '跳过'));
  let text = saved.length ? ('已保存：' + saved.join('、') + '。回清影「登录态」里查看即可使用。')
                          : (data.message || '没有检测到已登录的受支持平台');
  if (skipped.length) text += '（未保存：' + skipped.join('；') + '）';
  say(text, saved.length ? 'ok' : 'warn');
}

function renderOverview() {
  if (!STATUS || !STATUS.platforms) return;
  const ps = STATUS.platforms;
  const on = ps.filter((p) => p.configured).length;
  ovSum.textContent = '已配置 ' + on + ' / ' + ps.length;
  list.textContent = '';
  ps.slice().sort((a, b) => ((b.key === CUR.key) - (a.key === CUR.key)) || ((b.configured ? 1 : 0) - (a.configured ? 1 : 0)))
    .forEach((p) => {
      const el = document.createElement('div');
      el.className = 'row' + (p.configured ? ' ok' : '') + (p.key === CUR.key ? ' cur' : '');
      const nm = document.createElement('span'); nm.className = 'name'; nm.textContent = p.name;
      const st = document.createElement('span'); st.className = 'st';
      st.textContent = p.configured ? ('已配置 · ' + p.count + ' 项') : '未配置';
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'send'; b.textContent = '发送';
      b.title = '只读取并发送 ' + p.name + ' 的 Cookie';
      b.addEventListener('click', async () => {
        list.querySelectorAll('.send').forEach((x) => { x.disabled = true; });
        try { await sendCookies([p], p.name); }
        catch (e) { say('发送失败：' + String((e && e.message) || e), 'bad'); }
        list.querySelectorAll('.send').forEach((x) => { x.disabled = false; });
      });
      el.appendChild(nm); el.appendChild(st); el.appendChild(b);
      list.appendChild(el);
    });
}

async function initCurrent() {
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const t = tabs && tabs[0];
    if (!t || !t.url || !/^https?:\/\//i.test(t.url)) { curHost.textContent = '不是网页'; return; }
    const u = new URL(t.url);
    CUR.url = t.url; CUR.host = u.hostname;
    curHost.textContent = u.hostname + (u.pathname && u.pathname !== '/' ? '…' : '');
    curHost.title = t.url;
    parseCur.disabled = false;
    const p = (STATUS && STATUS.platforms || []).find((x) => hostMatch(CUR.host, x.domains));
    if (p) { CUR.key = p.key; curPlat.hidden = false; curPlat.textContent = '当前 · ' + p.name; }
  } catch (e) { /* 读不到当前标签页就保持禁用 */ }
}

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
      conn.textContent = '清影未启动'; conn.style.color = 'var(--red)';
    } else { say('获取失败：' + text, 'bad'); }
  }
  go.disabled = false;
});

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
    if (j.ok) { try { await getStatus(); renderOverview(); } catch (e) {} }
  } catch (e) { say('连不上清影（127.0.0.1:8070）', 'bad'); }
  clearBtn.disabled = false;
  clearBtn.textContent = '清除清影里已保存的登录态';
});

function tellBackground() {
  try { chrome.runtime.sendMessage({ type: 'qy-refresh-badge' }, () => void chrome.runtime.lastError); } catch (e) {}
}

(async function boot() {
  let up = false, ver = '';
  try {
    const r = await fetch(API + '/api/ping', { cache: 'no-store' });
    const j = await r.json();
    up = !!(j && j.ok); ver = (j && j.version) || '';
  } catch (e) { up = false; }
  tellBackground();
  if (!up) {
    conn.textContent = '清影未启动'; conn.style.color = 'var(--red)';
    say('清影没有启动：先双击 QYingLocal.exe 启动，再重新打开这个弹窗。', 'bad');
    go.disabled = true;
    return;
  }
  conn.textContent = '清影运行中' + (ver ? ' · v' + ver : '');
  conn.style.color = 'var(--green)';
  try { await getStatus(); } catch (e) {}
  await initCurrent();
  renderOverview();
})();
