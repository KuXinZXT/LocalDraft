'use strict';

const library = { rows: [], page: 0, offline: false, version: 0 };
const formats = { QuickDraft: '快速轮抓', PremierDraft: '竞技轮抓', TradDraft: '传统轮抓' };
const filters = [...$('filters').querySelectorAll('select,input')];

async function loadHistory(offline) {
  const version = ++library.version;
  library.offline = offline;
  library.rows = [];
  $('setup').hidden = $('recent-title').hidden = $('recent').hidden = offline;
  $('source').textContent = offline ? '本机回放 · 所有本机账号' : '17Lands · 模拟轮抓';
  $('local-history').textContent = offline ? '返回' : '本机回放';
  $('resume').textContent = '正在读取记录…';
  $('prev').disabled = $('next').disabled = true;
  $('total').textContent = '';
  try {
    const data = await api('/api/history' + (offline ? '?offline=1' : ''));
    if (version !== library.version) return;
    library.rows = data.history;
    for (const [id, key, label] of [['series','set','全部系列'], ['event','format','全部赛制']]) {
      const values = new Set(library.rows.map(r => r[key] || '未知'));
      $(id).replaceChildren(new Option(label, ''), ...Array.from(values, v => new Option(formats[v] || v, v)));
    }
    $('reset').click();
  } catch (e) {
    if (version === library.version) $('resume').textContent = '读取失败，请刷新重试。' + e.message;
  }
}

function listPage(page = 0) {
  const [series, event, status, from, to] = filters.map(f => f.value);
  const rows = library.rows.filter(r => {
    const date = r.created_at.slice(0,10);
    return (!series || series === r.set) && (!event || event === (r.format || '未知'))
      && (!status || status === (r.completed ? 'done' : 'open'))
      && (!from || date >= from) && (!to || (date && date <= to));
  });
  const size = 8;
  const pages = Math.max(1, Math.ceil(rows.length / size));
  library.page = page;
  $('total').textContent = `共 ${rows.length} 局 · 第 ${page + 1} / ${pages} 页`;
  $('prev').disabled = page === 0;
  $('next').disabled = page + 1 >= pages;
  const visible = rows.slice(page * size, (page + 1) * size);
  $('resume').innerHTML = visible.map(r => `
    <div class="recent-item">
      <strong>${esc(r.set)}</strong><span>${esc(formats[r.format] || r.format || '未知')}</span>
      <time class="muted">${esc(r.created_at.slice(0,16).replace('T',' ') || '时间未知')}</time>
      <span class="${r.completed ? 'muted' : 'pending'}">${r.completed ? '已完成' : '未完成'}${r.cached ? ' · 已缓存' : ''}</span>
      <button class="small" data-format="${esc(r.format)}">${r.completed ? '逐抓回放' : '继续轮抓'}</button>
    </div>`).join('') || '<p class="muted">没有符合条件的记录。</p>';
  $('resume').querySelectorAll('button').forEach((btn, i) => {
    const row = visible[i];
    btn.onclick = async () => {
      if (S.busy) return;
      S.busy = true;
      $('btn-start').disabled = btn.disabled = true;
      try {
        if (!row.completed) return await resumeDraft(row.draft_id, row.set, btn);
        btn.textContent = '读取中…';
        const params = new URLSearchParams({ created: row.created_at, format: row.format || '' });
        if (library.offline) params.set('offline', '1');
        const data = await api('/api/draft/' + encodeURIComponent(row.draft_id) + '/replay?' + params);
        row.cached = true;
        if (btn.isConnected && S.screen === 'home') openReview(data.replay);
      } catch (e) {
        toast('回放加载失败，请重试。' + e.message);
      } finally {
        $('btn-start').disabled = S.busy = btn.disabled = false;
        btn.textContent = row.completed ? '逐抓回放' : '继续轮抓';
      }
    };
  });
}

filters.forEach(f => f.onchange = () => listPage());
$('reset').onclick = () => { filters.forEach(f => f.value = ''); listPage(); };
$('prev').onclick = () => listPage(library.page - 1);
$('next').onclick = () => listPage(library.page + 1);
$('refresh').onclick = () => loadHistory(library.offline);
$('offline').onclick = () => { show('home'); loadHistory(true); };
$('local-history').onclick = () => {
  if (!library.offline) loadHistory(true);
  else if (S.account.logged_in) showHome();
  else show('login');
};

function openReview(review) {
  S.review = review;
  show('draft');
  $('screen-draft').classList.add('review');
  $('timeline').hidden = false;
  $('btn-quit').textContent = '返回列表';
  $('seek').max = review.steps.length - 1;
  $('jump').replaceChildren();
  review.steps.forEach((step, i) => {
    if (step.pack_number !== review.steps[i-1]?.pack_number)
      $('jump').add(new Option('第 ' + (step.pack_number + 1) + ' 包', i));
  });
  moveToPick(0);
}

function moveToPick(i) {
  const { cards, steps, set } = S.review;
  const step = steps[i];
  if (!step) return;
  hideInspector();
  S.position = i;
  S.focus = step.available.indexOf(step.pick);
  S.draft = { ...step, set, pack: step.available.map(k => cards[k]),
    pool: steps.slice(0, i + 1).map(p => cards[p.pick]) };
  renderDraft();
  $('progress').textContent = `${i+1} / ${steps.length}`;
  $('seek').value = i;
  $('jump').value = steps.findIndex(p => p.pack_number === step.pack_number);
  $('back').disabled = i === 0;
  $('forward').disabled = i === steps.length - 1;
  const chosen = cards[step.pick];
  $('draft-sub').textContent = `包内 ${step.available.length} 张 · 已选 ${chosen.name_zh || chosen.name}`;
  $('pack').scrollTop = 0;
  $('pack').querySelector('.focus')?.scrollIntoView({block:'nearest'});
  const row = $('pool').querySelector(`[data-pi="${i}"]`);
  row.classList.add('latest');
  row.scrollIntoView({block:'nearest'});
  $('missing').hidden = false;
  $('missing').textContent = step.missing.length ? '其他座位已拿走 · 座次未知' : '这一抓没有其他座位的已知选牌';
  for (const k of step.missing) {
    const btn = document.createElement('button');
    btn.className = 'small';
    btn.textContent = cards[k].name_zh || cards[k].name;
    btn.onfocus = btn.onmouseenter = () => showInspector(cards[k], btn);
    btn.onblur = btn.onmouseleave = hideInspector;
    $('missing').append(btn);
  }
}

function closeReview() {
  S.review = S.draft = null;
  $('screen-draft').classList.remove('review');
  $('timeline').hidden = $('missing').hidden = true;
  $('btn-quit').textContent = '退出本局';
  show('home');
  listPage(library.page);
}

$('jump').onchange = e => moveToPick(+e.target.value);
$('seek').oninput = e => moveToPick(+e.target.value);
$('forward').onclick = () => moveToPick(S.position + 1);
$('back').onclick = () => moveToPick(S.position - 1);
document.addEventListener('keydown', e => {
  if (!S.review) return;
  if (e.key === 'Escape') return closeReview();
  if (e.target.matches('select,input')) return;
  const target = { ArrowLeft: S.position - 1, ArrowRight: S.position + 1,
    Home: 0, End: S.review.steps.length - 1 }[e.key];
  if (target !== undefined) { e.preventDefault(); moveToPick(target); }
});
