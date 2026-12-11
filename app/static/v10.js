/* VideoHub v10 — SponsorBlock auto-skip, chapters, YouTube dislike estimate, subtitles,
   channel bell (bot notifications), hidden channels, quota panel, mini progress for chapters. */
(() => {
  'use strict';
  const VH = window.VH;
  if (!VH) return;
  const { $, qsa, esc, toast, api, state } = VH;
  const on = (k, def) => { const v = localStorage.getItem(k); return v === null ? def : v === '1'; };
  const clock = (s) => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60); return `${h ? `${h}:${String(m).padStart(2, '0')}` : m}:${String(s % 60).padStart(2, '0')}`; };
  const player = () => VH.player();
  const curVideo = () => state.watch?.video;

  // ------------------------------------------------------------------ SponsorBlock
  const SB_CATS = { sponsor: 'реклама спонсора', selfpromo: 'самореклама', interaction: 'просьба подписаться', intro: 'заставка', outro: 'концовка' };
  let sb = { vid: null, segs: [], skipped: new Set() };
  async function loadSegments(vid) {
    sb = { vid, segs: [], skipped: new Set() };
    if (!on('vh-sb', true)) return;
    const cats = on('vh-sb-intro', false) ? Object.keys(SB_CATS) : ['sponsor', 'selfpromo', 'interaction'];
    try {
      const r = await fetch(`https://sponsor.ajay.app/api/skipSegments?videoID=${encodeURIComponent(vid)}&categories=${encodeURIComponent(JSON.stringify(cats))}`);
      if (!r.ok || sb.vid !== vid) return;
      sb.segs = (await r.json()).filter((s) => s.actionType !== 'full' && s.segment?.[1] > s.segment?.[0]);
      if (sb.segs.length) markSegments();
    } catch (_) {}
  }
  function markSegments() {
    const box = document.querySelector('.v10-sb'); if (!box) return;
    box.innerHTML = `${VH.icon('skip')}Пропущу ${sb.segs.length} ${sb.segs.length === 1 ? 'рекламную вставку' : 'вставки'}: ${sb.segs.map((s) => `<a href="#" class="ts" data-seek="${Math.floor(s.segment[0])}">${clock(s.segment[0])}</a>`).join(', ')}`;
    box.classList.remove('hidden');
  }

  // ------------------------------------------------------------------ Chapters
  function parseChapters(desc) {
    const out = [];
    String(desc || '').split('\n').forEach((line) => {
      const m = line.match(/^\s*[-–•▶]?\s*\(?((?:\d{1,2}:)?\d{1,2}:\d{2})\)?\s*[-–—:|]?\s*(.+)$/) || line.match(/^\s*(.+?)\s*[-–—:|]?\s*\(?((?:\d{1,2}:)?\d{1,2}:\d{2})\)?\s*$/);
      if (!m) return;
      const [tsRaw, title] = /\d:\d{2}/.test(m[1]) ? [m[1], m[2]] : [m[2], m[1]];
      const t = tsRaw.split(':').map(Number).reduce((a, b) => a * 60 + b, 0);
      if (title && title.length < 120) out.push({ t, title: title.trim() });
    });
    out.sort((a, b) => a.t - b.t);
    return out.length >= 3 && out[0].t <= 15 ? out : [];
  }
  let chapters = [];
  function renderChapters() {
    document.querySelector('.v10-chapters')?.remove();
    chapters = parseChapters(curVideo()?.description);
    if (!chapters.length) return;
    const desc = $('descBox'); if (!desc) return;
    const box = document.createElement('section'); box.className = 'v10-chapters panel';
    box.innerHTML = `<div class="v10-ch-head"><b>${VH.icon('list')}Главы</b><small>${chapters.length}</small></div><div class="v10-ch-list">${chapters.map((c, i) => `<button class="v10-ch" data-i="${i}"><span>${clock(c.t)}</span>${esc(c.title)}</button>`).join('')}</div>`;
    desc.parentNode.insertBefore(box, desc);
    box.addEventListener('click', (e) => {
      const b = e.target.closest('.v10-ch'); if (!b) return;
      const p = player(); if (!p?.seekTo) return;
      p.seekTo(chapters[Number(b.dataset.i)].t, true); p.playVideo?.(); VH.haptic('light');
    });
  }

  // ------------------------------------------------------------------ Dislikes (Return YouTube Dislike estimate)
  async function loadDislikes(vid) {
    const el = $('dislikeCount'); if (!el || !on('vh-ryd', true)) return;
    try {
      const r = await fetch(`https://returnyoutubedislikeapi.com/votes?videoId=${encodeURIComponent(vid)}`);
      if (!r.ok || curVideo()?.videoId !== vid) return;
      const d = await r.json();
      if (d.dislikes > 0 && !el.textContent.trim()) { el.textContent = VH.compact(d.dislikes); el.title = 'Примерное число дизлайков на YouTube (Return YouTube Dislike)'; }
    } catch (_) {}
  }

  // ------------------------------------------------------------------ Watch page hook
  let lastVid = null;
  function onWatch() {
    const v = curVideo();
    if (!location.hash.startsWith('#/watch') || !v?.videoId) return;
    if (v.videoId === lastVid && document.querySelector('.v10-sb')) return;
    lastVid = v.videoId;
    document.querySelector('.v10-sb')?.remove();
    const sbBox = document.createElement('div'); sbBox.className = 'v10-sb hidden';
    const anchor = document.querySelector('.v9-tools') || $('watchActions');
    anchor?.parentNode.insertBefore(sbBox, anchor.nextSibling);
    loadSegments(v.videoId); renderChapters(); loadDislikes(v.videoId);
  }
  setInterval(() => {
    if (location.hash.startsWith('#/watch')) onWatch();
    const p = player(); if (!p?.getCurrentTime || !location.hash.startsWith('#/watch')) return;
    let t = 0; try { if (p.getPlayerState() !== 1) return; t = p.getCurrentTime(); } catch (_) { return; }
    for (const s of sb.segs) {
      const [a, b] = s.segment;
      if (t >= a && t < b - 0.5 && !sb.skipped.has(s.UUID)) {
        sb.skipped.add(s.UUID);
        try { p.seekTo(b, true); } catch (_) {}
        toast(`Пропущена ${SB_CATS[s.category] || 'вставка'} (${Math.round(b - a)} с)`);
        VH.haptic('light');
      }
    }
    if (chapters.length) {
      let cur = 0; chapters.forEach((c, i) => { if (t >= c.t) cur = i; });
      qsa('.v10-ch').forEach((b, i) => b.classList.toggle('on', i === cur));
    }
  }, 500);

  // ------------------------------------------------------------------ Channel page: bell + hide
  let alerts = null, blocked = null;
  async function loadLists(force) {
    if (alerts && !force) return;
    try { alerts = new Set(((await api('/api/channel-alerts')).items || []).map((x) => x.channelId)); } catch (_) { alerts = new Set(); }
    try { blocked = new Set(((await api('/api/blocked-channels')).items || []).map((x) => x.channelId)); } catch (_) { blocked = new Set(); }
  }
  async function addChannelTools() {
    const m = location.hash.match(/^#\/channel\/(UC[\w-]{22})/); if (!m) return;
    const top = document.querySelector('.channel-profile-top'); if (!top || top.querySelector('.v10-chtools')) return;
    const id = m[1];
    const box = document.createElement('div'); box.className = 'v10-chtools';
    top.appendChild(box);
    await loadLists();
    const title = () => VH.decodeEntities(state.channelPage?.profile?.title || '');
    const draw = () => {
      box.innerHTML = `<button class="btn ${alerts.has(id) ? 'btn-primary' : 'btn-tonal'} pill" data-c="bell">${VH.icon('bell')}${alerts.has(id) ? 'Уведомления вкл.' : 'Уведомлять'}</button>
        <button class="btn btn-outline pill" data-c="hide">${VH.icon('block')}${blocked.has(id) ? 'Показывать канал' : 'Скрыть канал'}</button>`;
    };
    draw();
    box.onclick = async (e) => {
      const b = e.target.closest('[data-c]'); if (!b) return;
      b.disabled = true;
      try {
        if (b.dataset.c === 'bell') {
          if (alerts.has(id)) { await api(`/api/channel-alerts/${id}`, { method: 'DELETE' }); alerts.delete(id); toast('Уведомления выключены'); }
          else { await api('/api/channel-alerts', { method: 'POST', body: JSON.stringify({ channelId: id, title: title() }) }); alerts.add(id); toast('Бот напишет, когда выйдет новое видео'); VH.haptic('medium'); }
        } else if (blocked.has(id)) { await api(`/api/blocked-channels/${id}`, { method: 'DELETE' }); blocked.delete(id); toast('Канал снова будет в рекомендациях'); }
        else { await api('/api/blocked-channels', { method: 'POST', body: JSON.stringify({ channelId: id, title: title() }) }); blocked.add(id); toast('Канал скрыт из рекомендаций, поиска и трендов'); }
      } catch (err) { toast(err.message); }
      draw();
    };
  }

  // ------------------------------------------------------------------ Settings section
  function fillSettings(host) {
    host.dataset.done = '1';
    const row = (key, label, sub, val) => `<label class="set-row"><span><b>${label}</b><small>${sub}</small></span><input type="checkbox" data-v10="${key}" ${val ? 'checked' : ''}><i></i></label>`;
    host.innerHTML = `
      <div class="set-group"><h4>Просмотр</h4>
        ${row('vh-cc', 'Субтитры', 'Включать субтитры сразу (рус., если есть)', on('vh-cc', false))}
        ${row('vh-sb', 'Пропускать рекламные вставки', 'Спонсорская реклама и просьбы подписаться внутри видео (SponsorBlock)', on('vh-sb', true))}
        ${row('vh-sb-intro', 'Пропускать заставки и концовки', 'Тоже по данным SponsorBlock', on('vh-sb-intro', false))}
        ${row('vh-ryd', 'Показывать дизлайки', 'Примерное число с YouTube (Return YouTube Dislike)', on('vh-ryd', true))}
      </div>
      <div class="set-group"><h4>Каналы</h4>
        <button class="menu-item" data-a10="alerts">${VH.icon('bell')}Уведомления о новых видео</button>
        <button class="menu-item" data-a10="blocked">${VH.icon('block')}Скрытые каналы</button>
      </div>
      <div class="set-group"><h4>Лимиты YouTube</h4><div id="v10Quota" class="v10-quota"><div class="spinner"></div></div></div>`;
    host.addEventListener('change', (e) => {
      const c = e.target.closest('[data-v10]'); if (!c) return;
      e.stopPropagation();
      localStorage.setItem(c.dataset.v10, c.checked ? '1' : '0');
      toast(c.dataset.v10 === 'vh-cc' ? 'Сохранено — применится к следующему видео' : 'Сохранено'); VH.haptic('light');
    }, true);
    host.addEventListener('click', (e) => {
      const a = e.target.closest('[data-a10]'); if (!a) return;
      e.stopPropagation();
      if (a.dataset.a10 === 'alerts') openList('alerts'); else openList('blocked');
    }, true);
    api('/api/quota').then((q) => {
      const bar = (used, total, label) => { const left = Math.max(0, total - used); const pct = Math.round((left / Math.max(1, total)) * 100); return `<div class="v10-qrow"><span>${label}</span><b>${left} из ${total}</b><i><em style="width:${pct}%" class="${pct < 15 ? 'low' : ''}"></em></i></div>`; };
      const h = Math.floor(q.resetInSeconds / 3600), m = Math.floor((q.resetInSeconds % 3600) / 60);
      $('v10Quota').innerHTML = bar(q.usedProjectSearches, q.projectSearchLimit, 'Осталось поисков сегодня') + bar(q.usedProjectSharedUnits, q.sharedUnitsLimit, 'Осталось единиц API') +
        `<p class="muted">Обнулится через ${h} ч ${m} мин. Одинаковые запросы берутся из кэша и квоту не тратят.</p>`;
    }).catch(() => { const el = $('v10Quota'); if (el) el.innerHTML = '<p class="muted">Нет данных</p>'; });
  }
  async function openList(kind) {
    const url = kind === 'alerts' ? '/api/channel-alerts' : '/api/blocked-channels';
    VH.openSheet(kind === 'alerts' ? 'Уведомления о новых видео' : 'Скрытые каналы', '<div class="spinner"></div>');
    try {
      const items = (await api(url)).items || [];
      const body = $('sheetBody');
      body.innerHTML = items.length ? items.map((c) => `<div class="v10-li"><a href="#/channel/${esc(c.channelId)}">${esc(VH.decodeEntities(c.title || c.channelId))}</a><button class="btn btn-outline pill" data-del="${esc(c.channelId)}">${kind === 'alerts' ? 'Выключить' : 'Вернуть'}</button></div>`).join('')
        : `<p class="muted">${kind === 'alerts' ? 'Открой канал и нажми «Уведомлять» — бот напишет в Telegram, когда выйдет новое видео.' : 'Скрытых каналов нет. Скрыть канал можно в меню ⋮ у видео или на странице канала.'}</p>`;
      body.onclick = async (e) => {
        const b = e.target.closest('[data-del]'); if (!b) return;
        try { await api(`${url}/${b.dataset.del}`, { method: 'DELETE' }); b.closest('.v10-li').remove(); alerts = null; toast('Готово'); } catch (err) { toast(err.message); }
      };
    } catch (err) { $('sheetBody').innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  }

  new MutationObserver(() => {
    const host = document.getElementById('v10Settings');
    if (host && !host.dataset.done) fillSettings(host);
    if (location.hash.startsWith('#/channel/')) addChannelTools();
  }).observe(document.body, { childList: true, subtree: true });
  addEventListener('hashchange', () => { if (!location.hash.startsWith('#/watch')) { lastVid = null; sb = { vid: null, segs: [], skipped: new Set() }; chapters = []; } });
})();
