'use strict';

/* ------------------------------------------------------------------ 状态 */

const S = {
  account: {},
  settings: {},
  sets: [],
  expansions: {},
  draft: null,
  deck: null,        // {main:Set<uuid>, pool:[...]}
  busy: false,
  focus: 0,
  screen: 'login',
};

const $ = (id) => document.getElementById(id);

const CARD_STEPS = [110, 130, 150, 175, 200, 230, 260];
S.cardW = +(localStorage.getItem('cardW') || 150);

function zoomStep(dir) {
  const i = CARD_STEPS.indexOf(S.cardW);
  const base = i < 0 ? 2 : i;
  const next = CARD_STEPS[Math.max(0, Math.min(CARD_STEPS.length - 1, base + dir))];
  if (next === S.cardW) return;
  S.cardW = next;
  localStorage.setItem('cardW', String(next));
  hideInspector();
  $('pack').style.setProperty('--card-w', next + 'px');
}

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({ ok: false, error: '响应不是 JSON' }));
  if (!r.ok || data.ok === false) {
    if (data.kind === 'NotLoggedIn' && S.screen !== 'login') {
      showLogin('登录已失效：请重新粘贴 17Lands Cookie。');
    }
    throw new Error(data.error || `HTTP ${r.status}`);
  }
  return data;
}

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

/* ------------------------------------------------------------------ 启动 */

async function boot() {
  show('login');
  $('login-msg').textContent = '正在检查登录状态，也可直接查看本机回放。';
  const st = await api('/api/state');
  S.account = st.account || {};
  S.settings = st.settings || {};
  S.sets = st.sets || [];

  if (S.screen !== 'login') return;
  if (!S.account.has_password && !S.account.has_cookie) {
    return showLogin('第一次使用，填一次 17Lands 账号，或用浏览器 Cookie。');
  }

  if (!S.account.logged_in) {
    try {
      await api('/api/login', {});
      S.account.logged_in = true;
    } catch (e) {
      if (S.screen !== 'login') return;
      return showLogin(`自动登录失败：${e.message}`);
    }
  }
  if (S.screen === "login") await showHome();
}

function show(screen) {
  hideInspector();
  S.screen = screen;
  for (const el of document.querySelectorAll('.screen')) el.classList.remove('active');
  $(`screen-${screen}`).classList.add('active');
}

function showLogin(msg) {
  S.account.logged_in = false;
  show('login');
  $('email').value = S.account.email || '';
  $('login-msg').textContent = msg || '';
  $('login-msg').className = 'msg';
  $('password').focus();
}

/* ------------------------------------------------------------------ 登录 */

$('btn-login').addEventListener('click', async () => {
  const email = $('email').value.trim();
  const password = $('password').value;
  const msg = $('login-msg');
  msg.className = 'msg';
  if (!email || !password) { msg.textContent = '邮箱和密码都要填。'; return; }
  $('btn-login').disabled = true;
  msg.textContent = '登录中…';
  try {
    await api('/api/login', { email, password });
    S.account = { email, has_password: true, logged_in: true };
    msg.textContent = '登录成功。';
    msg.className = 'msg ok';
    await showHome();
  } catch (e) {
    msg.textContent = e.message;
  } finally {
    $('btn-login').disabled = false;
  }
});

$('password').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('btn-login').click(); });

$('btn-demo').addEventListener('click', async () => {
  const msg = $('login-msg');
  msg.className = 'msg';
  const set = (S.sets[0] && S.sets[0].code) || S.settings.last_set || 'TRK';
  try {
    const r = await api('/api/draft/demo', { set });
    S.draft = r.draft;
    enterDraft();
  } catch (e) {
    msg.textContent = e.message;
  }
});

$('btn-cookie').addEventListener('click', async () => {
  const cookie = $('cookie').value.trim();
  const msg = $('login-msg');
  msg.className = 'msg';
  if (!cookie) { msg.textContent = '先把 Cookie 粘进来。'; return; }
  $('btn-cookie').disabled = true;
  msg.textContent = '验证中…';
  try {
    await api('/api/login', { cookie });
    S.account = { ...S.account, has_cookie: true, logged_in: true };
    msg.textContent = 'Cookie 有效，已保存。';
    msg.className = 'msg ok';
    await showHome();
  } catch (e) {
    msg.textContent = e.message;
  } finally {
    $('btn-cookie').disabled = false;
  }
});

/* ------------------------------------------------------------------ 开局 */

async function showHome() {
  show('home');
  $('btn-start').disabled = true;
  loadHistory(false);
  $('account').textContent = S.account.email ? `${S.account.email} · 已登录` : '';
  const st = await api('/api/state');
  S.sets = st.sets || [];

  try {
    const ex = await api('/api/expansions');
    S.expansions = ex.expansions || {};
  } catch (e) { S.expansions = {}; }

  const sel = $('set-select');
  const local = new Set(S.sets.map((s) => s.code));
  const codes = [...new Set([...local, ...Object.keys(S.expansions)])];
  const last = S.settings.last_set || 'TRK';
  sel.innerHTML = codes.map((code) => {
    const label = (S.expansions[code] && S.expansions[code].label) || code;
    const mark = local.has(code) ? '✓ ' : '· ';
    return `<option value="${esc(code)}" ${code === last ? 'selected' : ''}>${mark}${esc(code)}${label !== code ? ' · ' + esc(label) : ''}</option>`;
  }).join('');

  $('format-select').value = S.settings.format || 'QuickDraft';
  renderSetInfo();
  $('btn-start').disabled = S.busy;
  renderRecent();

}

async function resumeDraft(draftId, setCode, btn) {
  if (btn) { btn.disabled = true; btn.textContent = '读取中…'; }
  try {
    const r = await api('/api/draft/resume', { draft_id: draftId, set: setCode, format: btn.dataset.format });
    S.draft = r.draft;
    enterDraft();
  } catch (e) {
    toast('恢复失败：' + e.message);
    if (btn) { btn.disabled = false; btn.textContent = '继续'; }
  }
}

function renderSetInfo() {
  const code = $('set-select').value;
  const s = S.sets.find((x) => x.code === code);
  const box = $('set-info');
  if (!s) {
    box.textContent = `${code} 还没导入（卡面会是 17Lands 英文图）。点「导入这个系列」后可用中文卡面。`;
    return;
  }
  box.textContent = `${s.name} · ${s.card_count} 张 · 导入于 ${(s.imported_at || '').slice(0, 16).replace('T', ' ')}`;
}

$('set-select').addEventListener('change', renderSetInfo);

$('btn-import').addEventListener('click', async () => {
  const code = $('set-select').value;
  const msg = $('home-msg');
  msg.className = 'msg';
  msg.textContent = '开始导入…';
  try {
    await api('/api/import', { set: code });
    pollImport(code, msg);
  } catch (e) { msg.textContent = e.message; }
});

async function pollImport(code, msg) {
  while (true) {
    await new Promise((r) => setTimeout(r, 700));
    let st;
    try { st = (await api(`/api/import/status?set=${code}`)).status; } catch { continue; }
    msg.textContent = `${st.stage || ''} ${st.total ? `${st.done}/${st.total}` : ''}`;
    if (!st.running) {
      msg.textContent = st.stage || '完成';
      msg.className = 'msg ok';
      await showHome();
      return;
    }
  }
}

async function renderRecent() {
  const box = $('recent');
  try {
    const d = await api('/api/drafts');
    const rows = d.drafts || [];
    box.innerHTML = rows.length
      ? rows.map((r) => `<div class="recent-item"><span>${esc(r.set_code)} · ${esc(r.format)}</span>
          <span class="muted">${esc((r.started_at || '').slice(0, 16).replace('T', ' '))}${r.finished_at ? '' : ' · 未完成'}</span></div>`).join('')
      : '<div class="muted small">还没有记录。</div>';
  } catch { box.innerHTML = ''; }
}

$('btn-start').addEventListener('click', async () => {
  const set = $('set-select').value;
  const format = $('format-select').value;
  const msg = $('home-msg');
  msg.className = 'msg';
  msg.textContent = '建局中…';
  S.busy = $('btn-start').disabled = true;
  try {
    const r = await api('/api/draft/new', { set, format });
    S.draft = r.draft;
    S.settings.format = format;
    msg.textContent = '';
    enterDraft();
  } catch (e) {
    msg.textContent = e.message;
  } finally {
    S.busy = $('btn-start').disabled = false;
  }
});

/* ------------------------------------------------------------------ 抓牌 */

const CARD_BACKS = ['arcane', 'ember', 'starfield', 'jade', 'obsidian', 'sapphire'];

function enterDraft() {
  show('draft');
  S.focus = 0;
  if (!S.cardBack) {
    const pick = CARD_BACKS[Math.floor(Math.random() * CARD_BACKS.length)];
    S.cardBack = `/static/cardbacks/back-${pick}.webp`;
  }
  document.documentElement.style.setProperty('--cardback', `url("${S.cardBack}")`);
  renderDraft();
}

function cardImg(card, cls = '') {
  const src = card.image || card.image_remote || '';
  const fb = card.image_remote && card.image_remote !== src ? ` onerror="this.onerror=null;this.src='${esc(card.image_remote)}'"` : '';
  return `<img class="${cls}" src="${esc(src)}" loading="eager" alt="${esc(card.name_zh || card.name)}"${fb}>`;
}

function wrClass(v) {
  if (v == null) return 'none';
  if (v >= 0.58) return 'g1';
  if (v >= 0.55) return 'g2';
  if (v >= 0.52) return 'g3';
  if (v >= 0.49) return 'g4';
  return 'g5';
}

function cardHTML(c, i) {
  const wr = (c.stats || {}).gihwr;
  return `<div class="card${i === S.focus ? ' focus' : ''}" data-i="${i}"
    tabindex="0" style="animation-delay:${Math.min(i, 14) * 10}ms">
    <div class="art"><div class="flipwrap">
      <div class="face front">${cardImg(c)}</div>
      <div class="face back"></div>
    </div></div>
    <div class="foot"><span class="wr ${wrClass(wr)}">${wr == null ? '—' : (wr * 100).toFixed(1) + '%'}</span></div>
  </div>`;
}

function renderDraft() {
  const d = S.draft;
  if (!d) return;
  renderHeading(d);
  const pack = $('pack');
  pack.style.setProperty('--card-w', S.cardW + 'px');
  pack.innerHTML = d.pack.map((c, i) => cardHTML(c, i)).join('');
  bindCards();

  renderSide();
  renderFooter();
}

function renderHeading(d) {
  const packNo = (d.pack_number ?? 0) + 1;
  const pickNo = (d.pick_number ?? 0) + 1;
  $('draft-title').textContent = `${d.set} · 第 ${packNo} 包 · 第 ${pickNo} 抓`;
  $('draft-sub').textContent = d.pack.length ? `包内 ${d.pack.length} 张` : '';

}

function bindCards() {
  const pack = $('pack');
  for (const el of pack.querySelectorAll('.card:not(.bound)')) {
    el.classList.add('bound');
    const idx = +el.dataset.i;
    el.addEventListener('mouseenter', () => {
      if (S.dragging) return;
      clearTimeout(S._insp);
      S._insp = setTimeout(() => showInspector(S.draft.pack[idx], el), 170);
    });
    el.addEventListener('mouseleave', hideInspector);
    el.onfocus = () => {
      if (!S.review) {
        S.focus = idx;
        pack.querySelector('.focus')?.classList.remove('focus');
        el.classList.add('focus');
      }
      if (el.matches(':focus-visible')) showInspector(S.draft.pack[idx], el);
    };
    el.onblur = hideInspector;
    if (!S.review) bindDrag(el, idx);
  }
}

function overPool(x, y) {
  const r = $('pool').getBoundingClientRect();
  return x >= r.left - 24 && x <= r.right + 24 && y >= r.top - 10 && y <= r.bottom + 10;
}

function bindDrag(el, idx) {
  let sx = 0;
  let sy = 0;
  let pid = null;
  let dragging = false;

  const reset = () => {
    el.classList.remove('dragging', 'grabbable');
    el.style.transform = '';
    el.style.zIndex = '';
    $('pool').classList.remove('drop');
    dragging = false;
    pid = null;
    S.dragging = false;
  };

  el.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || S.busy) return;
    sx = e.clientX;
    sy = e.clientY;
    pid = e.pointerId;
    dragging = false;
    try { el.setPointerCapture(pid); } catch { /* 忽略 */ }
    el.classList.add('grabbable');
  });

  el.addEventListener('pointermove', (e) => {
    if (pid === null) return;
    const dx = e.clientX - sx;
    const dy = e.clientY - sy;
    if (!dragging && Math.hypot(dx, dy) > 16) {
      dragging = true;
      S.dragging = true;
      el.classList.add('dragging');
      hideInspector();
    }
    if (dragging) {
      el.style.transform = `translate(${dx}px, ${dy}px) scale(1.05)`;
      el.style.zIndex = '30';
      $('pool').classList.toggle('drop', overPool(e.clientX, e.clientY));
    }
  });

  el.addEventListener('pointerup', (e) => {
    if (pid === null) return;
    const wasDrag = dragging;
    const hit = wasDrag && overPool(e.clientX, e.clientY);
    try { el.releasePointerCapture(pid); } catch { /* 忽略 */ }
    reset();
    if (!wasDrag || hit) pickAt(idx);
  });

  el.addEventListener('pointercancel', reset);
}

const pct = (v) => (v == null ? '—' : (v * 100).toFixed(1) + '%');
const num2 = (v) => (v == null ? '—' : v.toFixed(2));
const pp = (v) => (v == null ? '—' : (v >= 0 ? '+' : '') + (v * 100).toFixed(1) + 'pp');

function showInspector(card, el) {
  if (!card || !el || !el.isConnected) return;
  const st = card.stats || {};
  const box = $('inspector');
  box.innerHTML = `
    ${cardImg(card)}
    <div class="ttl">${esc(card.name_zh || card.name)}</div>
    <div class="sub">${esc(card.type_zh || (card.types || []).join(' '))} · ${esc(card.rarity || '')}</div>
    <div class="rules">${esc(card.oracle_zh || card.oracle_text)}</div>
    <table>
      <tr><td class="k">上手胜率 GIHWR</td><td class="v ${wrClass(st.gihwr)}">${pct(st.gihwr)}</td></tr>
      <tr><td class="k">起手胜率 OH WR</td><td class="v">${pct(st.ohwr)}</td></tr>
      <tr><td class="k">抓到后胜率 GD WR</td><td class="v">${pct(st.gdwr)}</td></tr>
      <tr><td class="k">改善值 IWD</td><td class="v">${pp(st.iwd)}</td></tr>
      <tr><td class="k">平均抓位 ATA</td><td class="v">${num2(st.ata)}</td></tr>
      <tr><td class="k">平均看到 ALSA</td><td class="v">${num2(st.alsa)}</td></tr>
      <tr><td class="k">上场率</td><td class="v">${pct(st.play_rate)}</td></tr>
      <tr><td class="k">样本场次</td><td class="v">${st.games == null ? '—' : st.games}</td></tr>
    </table>`;
  box.classList.remove('hidden');

  const r = el.getBoundingClientRect();
  const w = box.offsetWidth;
  const h = box.offsetHeight;
  let left = r.right + 14;
  if (left + w > window.innerWidth - 8) left = r.left - w - 14;
  if (left < 8) left = Math.max(8, (window.innerWidth - w) / 2);
  const top = Math.min(Math.max(8, r.top - 20), Math.max(8, window.innerHeight - h - 8));
  box.style.left = `${left}px`;
  box.style.top = `${top}px`;
}

function hideInspector() {
  clearTimeout(S._insp);
  $('inspector').classList.add('hidden');
}

const COLOR_VAR = { W: 'w', U: 'u', B: 'b', R: 'r', G: 'g' };

function renderSide() {
  const d = S.draft;
  const pool = d.pool || [];
  $('pool-count').textContent = `${pool.length} 张`;

  const buckets = [0, 0, 0, 0, 0, 0, 0, 0];
  for (const c of pool) {
    const b = Math.min(7, Math.floor(c.cmc ?? 0));
    buckets[b] += 1;
  }
  const max = Math.max(1, ...buckets);
  $('curve').innerHTML = buckets.map((n, i) =>
    `<div class="bar-col${n >= max && n > 0 ? ' over' : ''}" style="height:${Math.round((n / max) * 38)}px" title="${i === 7 ? '7+' : i} 费：${n} 张"></div>`).join('');

  const cc = { W: 0, U: 0, B: 0, R: 0, G: 0 };
  for (const c of pool) for (const ch of (c.colors || '')) if (cc[ch] != null) cc[ch] += 1;
  const top = Math.max(1, ...Object.values(cc));
  $('colors').innerHTML = Object.entries(cc).map(([k, v]) =>
    `<span class="${v >= top * 0.6 && v > 0 ? 'on' : ''}" style="color:var(--${k.toLowerCase()})">${k} ${v}</span>`).join('');

  const sorted = pool.map((c, i) => ({ c, i })).sort((a, b) => {
    const ca = a.c.cmc ?? 0, cb = b.c.cmc ?? 0;
    return ca - cb || (a.c.name_zh || a.c.name).localeCompare(b.c.name_zh || b.c.name);
  });
  $('pool').innerHTML = sorted.map(({ c, i }) => {
    const colors = c.colors || '';
    const col = colors.length === 1 ? `var(--${COLOR_VAR[colors] || 'muted'})`
      : (colors.length > 1 ? 'var(--gold)' : 'var(--line)');
    return `<div class="prow" tabindex="0" data-pi="${i}" style="--c:${col}">
      ${cardImg(c, "thumb")}
      <span class="cmc">${c.cmc ?? '–'}</span>
      <span class="nm">${esc(c.name_zh || c.name)}</span>
    </div>`;
  }).join('');
  for (const el of $('pool').querySelectorAll('.prow')) {
    const card = pool[+el.dataset.pi];
    el.onmouseenter = el.onfocus = () => showInspector(card, el);
    el.onmouseleave = el.onblur = hideInspector;
  }
}

function renderFooter() {
  const pool = (S.draft && S.draft.pool) || [];
  const n = { 生物: 0, 法术: 0, 瞬间: 0, 其他: 0, 地: 0 };
  for (const c of pool) {
    const t = `${c.type_zh || ''} ${(c.types || []).join(' ')}`;
    if (/生物|Creature/i.test(t)) n.生物 += 1;
    else if (/地|Land/i.test(t)) n.地 += 1;
    else if (/法术|Sorcery/i.test(t)) n.法术 += 1;
    else if (/瞬间|Instant/i.test(t)) n.瞬间 += 1;
    else n.其他 += 1;
  }
  const buckets = [0, 0, 0, 0, 0, 0, 0, 0];
  for (const c of pool) buckets[Math.min(7, Math.floor(c.cmc ?? 0))] += 1;
  const max = Math.max(1, ...buckets);

  $('log').innerHTML = `
    <div class="comp">
      ${Object.entries(n).map(([k, v]) => `<div class="t"><b>${v}</b>${k}</div>`).join('')}
    </div>
    <div class="footcurve" title="费用曲线">
      ${buckets.map((v, i) => `<i class="${v === max && v > 0 ? 'hot' : ''}"
        style="height:${Math.max(3, Math.round((v / max) * 34))}px"
        title="${i === 7 ? '7+' : i} 费：${v} 张"></i>`).join('')}
    </div>`;
}

const reduced = matchMedia('(prefers-reduced-motion: reduce)');

/** 新包到达：先摆 n 张卡背，等数据回来再一张张翻面 */
function renderBacks(n) {
  const pack = $('pack');
  pack.style.setProperty('--card-w', S.cardW + 'px');
  pack.innerHTML = Array.from({ length: n }, (_, i) => `
    <div class="card facedown" data-i="${i}" style="animation-delay:${i * 10}ms">
      <div class="art"><div class="flipwrap">
        <div class="face front"></div>
        <div class="face back"></div>
      </div></div>
      <div class="foot"></div>
    </div>`).join('');
}

function revealPack(cards) {
  const nodes = [...$('pack').querySelectorAll('.card.facedown')];
  cards.forEach((c, i) => {
    const el = nodes[i];
    if (!el) return;
    const wr = (c.stats || {}).gihwr;
    el.querySelector('.face.front').innerHTML = cardImg(c);
    el.querySelector('.foot').innerHTML =
      `<span class="wr ${wrClass(wr)}">${wr == null ? '—' : (wr * 100).toFixed(1) + '%'}</span>`;
    el.tabIndex = 0;
    el.querySelector('.flipwrap').style.transitionDelay = reduced.matches ? '0ms' : i * 6 + 'ms';
    el.classList.remove('facedown');
  });
  nodes[0]?.classList.add("focus");
  bindCards();
}

function flyToPool(source, target) {
  if (!source || !target || reduced.matches) return;
  const a = source.getBoundingClientRect();
  const b = target.getBoundingClientRect();
  const ghost = source.cloneNode();
  Object.assign(ghost.style, {position:'fixed', pointerEvents:'none', zIndex:50,
    left:a.left+'px', top:a.top+'px', width:a.width+'px', height:a.height+'px',
    transformOrigin:'top left', borderRadius:'6px'});
  document.body.append(ghost);
  const end = `translate(${b.left-a.left}px,${b.top-a.top}px) scale(${b.width/a.width},${b.height/a.height})`;
  ghost.animate([{transform:'none'}, {transform:end, opacity:.4}],
    {duration:240, easing:'ease-out'}).onfinish = () => ghost.remove();
}

async function pickAt(i) {
  if (S.busy || S.review || !S.draft?.pack[i]) return;
  S.busy = true;
  hideInspector();
  const snapshot = S.draft;
  const card = snapshot.pack[i];
  const pack = $('pack');
  const source = pack.querySelector(`[data-i="${i}"] img`);
  const count = snapshot.pack.length - 1;
  $('btn-quit').disabled = true;
  try {
    const request = api('/api/draft/pick', { card });
    S.draft = {...snapshot, pool:[...snapshot.pool, card]};
    renderSide();
    renderFooter();
    const row = $('pool').querySelector(`[data-pi="${snapshot.pool.length}"]`);
    row.classList.add('latest');
    row.scrollIntoView({block:'nearest'});
    flyToPool(source, row.querySelector('img'));
    pack.scrollTop = 0;
    renderBacks(count);
    $('draft-sub').textContent = '正在传包…';
    const result = await request;
    S.draft = result.draft;
    S.focus = 0;
    if (S.draft.finished) return enterDeck();
    if (S.draft.pack.length !== count || reduced.matches) return renderDraft();
    renderHeading(S.draft);
    revealPack(S.draft.pack);
  } catch (e) {
    S.draft = snapshot;
    renderDraft();
    toast('选牌失败：' + e.message);
  } finally {
    S.busy = $('btn-quit').disabled = false;
  }
}

function toast(msg) {
  const box = $('toast');
  box.textContent = msg;
  box.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => box.classList.add('hidden'), 3200);
}

document.addEventListener('keydown', (e) => {
  if (S.screen !== 'draft' || S.review || S.busy || !S.draft || e.ctrlKey || e.altKey || e.metaKey) return;
  if (e.key === 'Enter' && e.target.closest('button,.prow')) return;
  if (e.repeat && !e.key.startsWith('Arrow')) return;
  const n = S.draft.pack.length;
  if (!n) return;
  if (e.key >= '1' && e.key <= '9') { pickAt(+e.key - 1); e.preventDefault(); return; }
  if (e.key === '0') { pickAt(9); e.preventDefault(); return; }
  if (e.key === '-') { pickAt(10); e.preventDefault(); return; }
  if (e.key === '=') { pickAt(11); e.preventDefault(); return; }
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { S.focus = (S.focus + 1) % n; $('pack').children[S.focus].focus(); e.preventDefault(); }
  if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { S.focus = (S.focus - 1 + n) % n; $('pack').children[S.focus].focus(); e.preventDefault(); }
  if (e.key === 'Enter') { pickAt(S.focus); e.preventDefault(); }
});

$('btn-quit').addEventListener('click', async () => {
  if (S.review) return closeReview();
  if (S.busy || !confirm(S.draft.demo ? '退出本地预览？' : '退出本局？之后可从历史继续。')) return;
  await api('/api/draft/abandon', {}).catch(() => {});
  S.draft = null;
  await showHome();
});

$('btn-zin').addEventListener('click', () => zoomStep(1));
$('btn-zout').addEventListener('click', () => zoomStep(-1));
$('pack').addEventListener('wheel', (e) => {
  if (!e.ctrlKey) return;
  e.preventDefault();
  zoomStep(e.deltaY > 0 ? -1 : 1);
}, { passive: false });

/* ------------------------------------------------------------------ 构筑 */

function isLand(c) {
  const t = (c.type_zh || '') + ' ' + ((c.types || []).join(' '));
  return /地|Land/i.test(t) && !/生物|Creature/i.test(t);
}

function enterDeck() {
  const pool = S.draft.pool || [];
  S.deck = { pool, main: new Set() };
  autoBuild();
  show('deck');
  renderDeck();
}

function autoBuild() {
  const { pool } = S.deck;
  const lands = pool.filter(isLand);
  const spells = pool.filter((c) => !isLand(c));
  if (!spells.length) return;

  const wrs = spells.map((c) => (c.stats && c.stats.gihwr != null ? c.stats.gihwr : 0.5));
  const mean = wrs.reduce((a, b) => a + b, 0) / wrs.length;
  const sd = Math.sqrt(wrs.reduce((a, b) => a + (b - mean) ** 2, 0) / wrs.length) || 1;
  const score = (c) => {
    const wr = c.stats && c.stats.gihwr != null ? c.stats.gihwr : 0.5;
    return (wr - mean) / sd;
  };

  const bucket = (c) => Math.min(7, Math.floor(c.cmc ?? 0));
  const targets = { 0: 0, 1: 1, 2: 5, 3: 5, 4: 4, 5: 4, 6: 2, 7: 2 };
  const byBucket = new Map();
  for (const c of spells) {
    const b = bucket(c);
    if (!byBucket.has(b)) byBucket.set(b, []);
    byBucket.get(b).push(c);
  }

  const chosen = new Set();
  for (const [b, list] of byBucket) {
    list.sort((x, y) => score(y) - score(x));
    for (const c of list.slice(0, targets[b] || 0)) chosen.add(c.uuid || c.name);
  }
  if (chosen.size < 23) {
    const rest = spells.filter((c) => !chosen.has(c.uuid || c.name)).sort((x, y) => score(y) - score(x));
    for (const c of rest) {
      if (chosen.size >= 23) break;
      chosen.add(c.uuid || c.name);
    }
  }
  // 抓到的非基本地直接进主牌（最多 17 张地）
  for (const c of lands.slice(0, 17)) chosen.add(c.uuid || c.name);
  S.deck.main = chosen;
}

function landSplit() {
  const mainCards = S.deck.pool.filter((c) => S.deck.main.has(c.uuid || c.name));
  const draftedLands = mainCards.filter(isLand);
  const spells = mainCards.filter((c) => !isLand(c));
  const basicsNeeded = Math.max(0, 17 - draftedLands.length);
  const cc = { W: 0, U: 0, B: 0, R: 0, G: 0 };
  for (const c of spells) for (const ch of (c.colors || '')) if (cc[ch] != null) cc[ch] += 1;
  const total = Object.values(cc).reduce((a, b) => a + b, 0);
  if (!total || !basicsNeeded) return { basics: [], draftedLands, basicsNeeded };
  const basics = [];
  let assigned = 0;
  const entries = Object.entries(cc).filter(([, v]) => v > 0);
  entries.forEach(([k, v], i) => {
    const n = i === entries.length - 1 ? basicsNeeded - assigned : Math.round((v / total) * basicsNeeded);
    assigned += n;
    if (n > 0) basics.push([k, n]);
  });
  return { basics, draftedLands, basicsNeeded };
}

function renderDeck() {
  const { pool, main } = S.deck;
  const mainCards = pool.filter((c) => main.has(c.uuid || c.name));
  const sideCards = pool.filter((c) => !main.has(c.uuid || c.name));
  const { basics, draftedLands } = landSplit();
  const basicTotal = basics.reduce((a, [, n]) => a + n, 0);
  const mainSpells = mainCards.filter((c) => !isLand(c));
  const landTotal = draftedLands.length + basicTotal;

  $('deck-sub').textContent =
    `主牌 ${mainSpells.length} 咒语 + ${landTotal} 地 = ${mainSpells.length + landTotal} 张 · 备牌 ${sideCards.length}`;

  const piles = [];
  for (let b = 0; b < 8; b++) {
    const list = mainSpells.filter((c) => Math.min(7, Math.floor(c.cmc ?? 0)) === b)
      .sort((x, y) => ((y.stats?.gihwr ?? 0) - (x.stats?.gihwr ?? 0)));
    piles.push(`<div class="pile"><h3>${b === 7 ? '7+' : b} 费 · ${list.length}</h3>
      <div class="stack">${list.map((c) => deckCard(c, false)).join('')}</div></div>`);
  }

  const landChips = [
    ...draftedLands.map((c) => `<span class="chip" data-key="${esc(c.uuid || c.name)}" title="${esc(c.name_zh || c.name)}">${esc(c.name_zh || c.name)}</span>`),
    ...basics.map(([k, n]) => `<span class="chip">${k} 地 × ${n}</span>`),
  ].join('');

  $('deck-piles').innerHTML = piles.join('') + `
    <div class="pile" style="grid-column: span 8; margin-top: 12px">
      <h3 style="text-align:left">地 · 共 ${landTotal} 张（抓到的 ${draftedLands.length} + 补基本地 ${basicTotal}）</h3>
      <div class="stack" style="flex-direction:row;flex-wrap:wrap;gap:6px">${landChips || '<span class="muted small">没有地</span>'}</div>
    </div>
    <div class="pile" style="grid-column: span 8; margin-top: 10px">
      <h3 style="text-align:left">备牌 · ${sideCards.length}（点一下加回主牌）</h3>
      <div class="stack" style="display:grid;grid-template-columns:repeat(8,1fr);gap:6px">${sideCards.map((c) => deckCard(c, true)).join('')}</div>
    </div>`;

  for (const el of $('deck-piles').querySelectorAll('.card')) {
    el.addEventListener('click', () => {
      const key = el.dataset.key;
      if (main.has(key)) main.delete(key); else main.add(key);
      renderDeck();
    });
    const card = pool.find((c) => (c.uuid || c.name) === el.dataset.key);
    el.addEventListener('mouseenter', () => zoom(card));
    el.addEventListener('mouseleave', unzoom);
  }
  for (const el of $('deck-piles').querySelectorAll('.chip[data-key]')) {
    el.addEventListener('click', () => {
      const key = el.dataset.key;
      if (main.has(key)) main.delete(key); else main.add(key);
      renderDeck();
    });
  }
}

function deckCard(c, inSide) {
  const key = c.uuid || c.name;
  return `<div class="card${inSide ? ' sb' : ''}" data-key="${esc(key)}" style="aspect-ratio:488/680">
    ${cardImg(c)}</div>`;
}

$('btn-auto').addEventListener('click', () => { autoBuild(); renderDeck(); });
$('btn-home').addEventListener('click', async () => {
  S.draft = null;
  await showHome();
});

/* ------------------------------------------------------------------ 放大 */

let zoomTimer = null;
function zoom(card) {
  if (!card) return;
  clearTimeout(zoomTimer);
  zoomTimer = setTimeout(() => {
    const src = card.image || card.image_remote;
    if (!src) return;
    $('zoom-img').src = src;
    $('zoom').classList.remove('hidden');
  }, 320);
}
function unzoom() {
  clearTimeout(zoomTimer);
  $('zoom').classList.add('hidden');
}

/* ------------------------------------------------------------------ 启动 */

window.addEventListener('DOMContentLoaded', () => boot().catch((e) => {
  if (S.screen === 'login') showLogin('启动失败：' + e.message);
}));

// 窗口关闭时浏览器会释放连接。
let windowStream;
window.addEventListener('pageshow', () => { windowStream = new EventSource('/api/window'); });
window.addEventListener('pagehide', () => windowStream?.close());
