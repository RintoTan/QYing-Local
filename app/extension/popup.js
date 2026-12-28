/* 清影 Cookie 助手：读取当前浏览器已登录平台的 Cookie → 发送给本机清影 */
const API = 'http://127.0.0.1:8070';

const go = document.getElementById('go');
const msg = document.getElementById('msg');
const list = document.getElementById('list');
const conn = document.getElementById('conn');

function say(text, cls) {
  msg.textContent = text || '';
  msg.className = cls || '';
}

function row(name, text, cls) {
  const el = document.createElement('div');
  el.className = 'row ' + (cls || '');
  const a = document.createElement('span');
  a.className = 'name';
  a.textContent = name;
  const b = document.createElement('span');
  b.className = 'st';
  b.textContent = text;
  el.appendChild(a);
  el.appendChild(b);
  return el;
}

async function checkConn() {
  try {
    const r = await fetch(API + '/api/ping', { cache: 'no-store' });
    const j = await r.json();
    conn.textContent = j.ok ? '清影运行中' : '';
    conn.style.color = j.ok ? 'var(--green)' : '';
    return !!j.ok;
  } catch (e) {
    conn.textContent = '清影未启动';
    conn.style.color = 'var(--red)';
    return false;
  }
}

go.addEventListener('click', async () => {
  go.disabled = true;
  list.textContent = '';
  say('正在读取当前浏览器的 Cookie…');
  try {
    if (!chrome.cookies || !chrome.cookies.getAll) throw new Error('当前浏览器不支持 cookies 权限接口');
    const cookies = await chrome.cookies.getAll({});
    if (!cookies || !cookies.length) {
      say('没有读到任何受支持平台的 Cookie：请先在当前浏览器登录对应网站，再点一次。', 'warn');
      return;
    }
    say(`读到 ${cookies.length} 项 Cookie，正在发送给清影…`);
    const res = await fetch(API + '/api/cookie/from_browser', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cookies }),
    });
    const data = await res.json();
    if (!data.ok) throw new Error(data.error || '清影返回失败');
    const results = data.results || [];
    for (const r of results) {
      if (r.saved) {
        list.appendChild(row(r.name, '已保存 · ' + r.count + ' 项' + (r.warn ? '（' + r.warn + '）' : ''), 'ok'));
      } else if (/未登录|缺少登录/.test(r.reason || '')) {
        list.appendChild(row(r.name, '跳过：未登录或缺少登录字段', 'skip'));
      } else {
        list.appendChild(row(r.name, r.reason || '失败', 'bad'));
      }
    }
    if (data.saved && data.saved.length) {
      say('已保存：' + data.saved.join('、') + '。回清影「登录态」里查看即可使用。', 'ok');
    } else if (!results.length) {
      say('浏览器里没有受支持平台的 Cookie：请先登录对应网站再试。', 'warn');
    } else {
      say(data.message || '没有检测到已登录的受支持平台', 'warn');
    }
  } catch (e) {
    const text = String((e && e.message) || e);
    if (/Failed to fetch|NetworkError|Load failed/i.test(text)) {
      say('连不上清影（127.0.0.1:8070）：请先启动清影，再点一次。', 'bad');
      conn.textContent = '清影未启动'; conn.style.color = 'var(--red)';
    } else {
      say('获取失败：' + text, 'bad');
    }
  } finally {
    go.disabled = false;
  }
});

checkConn();
