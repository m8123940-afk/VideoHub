/* VideoHub v11 — swipe back, content language/region, "My interests", kids mode,
   paused history, history search, channel-visit signal, YouTube-like polish. */
(() => {
  'use strict';
  const VH = window.VH;
  if (!VH) return;
  const { $, qsa, esc, toast, api, state } = VH;
  const ls = (k, d) => { const v = localStorage.getItem(k); return v === null ? d : v; };

  // ------------------------------------------------------------------ Swipe from the left edge = back
  let sx = 0, sy = 0, tracking = false, edge = null;
  const canGoBack = () => location.hash && location.hash !== '#/' && location.hash !== '#';
  addEventListener('touchstart', (e) => {
    const t = e.touches[0];
    tracking = t.clientX < 28 && canGoBack() && !document.body.classList.contains('sheet-open');
    if (!tracking) return;
    sx = t.clientX; sy = t.clientY;
    edge = edge || Object.assign(document.createElement('div'), { className: 'v11-edge' });
    if (!edge.isConnected) document.body.appendChild(edge);
    edge.innerHTML = VH.icon('back');
  }, { passive: true });
  addEventListener('touchmove', (e) => {
    if (!tracking) return;
    const t = e.touches[0], dx = t.clientX - sx, dy = Math.abs(t.clientY - sy);
    if (dy > 60 && dy > dx) { tracking = false; edge.style.transform = ''; return; }
    const p = Math.max(0, Math.min(1, dx / 110));
    edge.style.transform = `translate(${-48 + p * 64}px, ${t.clientY - 22}px) scale(${0.6 + p * 0.4})`;
    edge.classList.toggle('ready', p >= 1);
  }, { passive: true });
  addEventListener('touchend', (e) => {
    if (!tracking) return;
    tracking = false;
    const dx = (e.changedTouches[0]?.clientX || 0) - sx;
    edge.style.transform = ''; edge.classList.remove('ready');
    if (dx > 110) { VH.haptic('light'); if (history.length > 1) history.back(); else location.hash = '#/'; }
  });

  // ------------------------------------------------------------------ Channel visit = interest signal
  addEventListener('hashchange', visit); visit();
  function visit() {
    const m = location.hash.match(/^#\/channel\/(UC[\w-]{22})/); if (!m) return;
    setTimeout(() => {
      const title = VH.decodeEntities(state.channelPage?.profile?.title || '');
      api('/api/channel-visit', { method: 'POST', body: JSON.stringify({ channelId: m[1], channelTitle: title }) }).catch(() => {});
    }, 2500);
  }

  // ------------------------------------------------------------------ History search
  function historySearch() {
    document.querySelector('.v11-hsearch')?.remove();
    if (!location.hash.startsWith('#/feed/history')) return;
    const head = document.querySelector('#view-feed .page-head'); if (!head) return;
    const box = document.createElement('label'); box.className = 'v11-hsearch';
    box.innerHTML = `${VH.icon('search')}<input type="search" placeholder="Искать в истории просмотра">`;
    head.after(box);
    box.querySelector('input').addEventListener('input', (e) => {
      const q = e.target.value.trim().toLowerCase();
      qsa('#feedBody [data-vid]').forEach((n) => {
        const v = VH.registry.get(n.dataset.vid) || {};
        n.style.display = !q || `${v.title} ${v.channelTitle}`.toLowerCase().includes(q) ? '' : 'none';
      });
    });
  }
  addEventListener('hashchange', () => setTimeout(historySearch, 80)); setTimeout(historySearch, 300);

  // ------------------------------------------------------------------ My interests
  async function openInterests() {
    VH.openSheet('Мои интересы', '<div class="spinner"></div>');
    try {
      const d = await api('/api/interests');
      const pct = (x) => `${Math.round(x * 100)}%`;
      const bars = (rows, label, value) => rows.map((r) => `<div class="v11-bar"><span>${esc(label(r))}</span><b>${pct(value(r))}</b><i><em style="width:${pct(value(r))}"></em></i></div>`).join('');
      $('sheetBody').innerHTML = `
        <p class="muted">Так алгоритм видит твои вкусы: по просмотрам, времени просмотра, лайкам, подпискам, поиску и заходам на каналы. Нажми на тему, чтобы её больше не рекомендовали.</p>
        <div class="v11-sig"><div><b>${d.signals.events}</b><small>действий</small></div><div><b>${d.signals.likes}</b><small>лайков</small></div><div><b>${d.signals.subscriptions}</b><small>подписок</small></div><div><b>${d.signals.searches}</b><small>поисков</small></div></div>
        ${d.terms.length ? `<h3 class="v11-h">Темы</h3><div class="v11-chips">${d.terms.map((t) => `<button class="chip" data-mute="${esc(t.term)}">${esc(t.term)}${VH.icon('close')}</button>`).join('')}</div>` : '<p class="muted">Пока мало данных — посмотри несколько видео.</p>'}
        ${d.channels.length ? `<h3 class="v11-h">Любимые каналы</h3>${d.channels.map((c) => `<a class="v11-ch" href="#/channel/${esc(c.channelId)}">${esc(VH.decodeEntities(c.title || 'Канал'))}<small>${c.score.toFixed(1)}</small></a>`).join('')}` : ''}
        ${d.categories.length ? `<h3 class="v11-h">Категории</h3>${bars(d.categories, (r) => r.title, (r) => r.share)}` : ''}
        ${d.languages.length ? `<h3 class="v11-h">Языки, которые ты смотришь</h3>${bars(d.languages, (r) => r.title, (r) => r.share)}` : ''}
        ${d.muted.length ? `<h3 class="v11-h">Не рекомендовать</h3><div class="v11-chips">${d.muted.map((t) => `<button class="chip muted-chip" data-unmute="${esc(t)}">${esc(t)}<span>вернуть</span></button>`).join('')}</div>` : ''}
        <form class="v11-addmute"><input placeholder="Тема, которую не показывать (например: майнкрафт)" maxlength="60"><button class="btn btn-tonal">Скрыть</button></form>`;
      const body = $('sheetBody');
      body.onclick = async (e) => {
        const m = e.target.closest('[data-mute]'), u = e.target.closest('[data-unmute]');
        if (m) { await api('/api/interests/mute', { method: 'POST', body: JSON.stringify({ term: m.dataset.mute }) }); toast(`Тема «${m.dataset.mute}» больше не будет рекомендоваться`); openInterests(); }
        if (u) { await api(`/api/interests/mute/${encodeURIComponent(u.dataset.unmute)}`, { method: 'DELETE' }); toast('Тема возвращена'); openInterests(); }
      };
      body.querySelector('.v11-addmute').onsubmit = async (e) => {
        e.preventDefault(); const v = e.target.querySelector('input').value.trim(); if (v.length < 2) return;
        await api('/api/interests/mute', { method: 'POST', body: JSON.stringify({ term: v }) }); toast('Готово'); openInterests();
      };
    } catch (err) { $('sheetBody').innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  }
  VH.openInterests = openInterests;

  // ------------------------------------------------------------------ Settings: content
  const LANGS = [['ru', 'Русский'], ['uz', 'O‘zbek'], ['en', 'English'], ['any', 'Любой']];
  const REGIONS = [['RU', 'Россия'], ['UZ', 'Узбекистан'], ['KZ', 'Казахстан'], ['US', 'США']];
  function fill(host) {
    host.dataset.done = '1';
    const seg = (key, list, cur) => `<div class="seg small" data-seg="${key}">${list.map(([v, l]) => `<button data-v="${v}" class="${v === cur ? 'on' : ''}">${l}</button>`).join('')}</div>`;
    const row = (key, label, sub) => `<label class="set-row"><span><b>${label}</b><small>${sub}</small></span><input type="checkbox" data-v11="${key}" ${ls(key, '0') === '1' ? 'checked' : ''}><i></i></label>`;
    host.innerHTML = `
      <div class="set-group"><h4>Контент</h4>
        <div class="set-line col"><span><b>Язык видео</b><small>Рекомендации и поиск на этом языке, чужие алфавиты скрываются</small></span>${seg('vh-lang', LANGS, ls('vh-lang', 'ru'))}</div>
        <div class="set-line col"><span><b>Страна трендов</b><small>Откуда брать популярное на главной</small></span>${seg('vh-region', REGIONS, ls('vh-region', 'RU'))}</div>
        <button class="menu-item" data-a11="interests">${VH.icon('spark')}Мои интересы</button>
        ${row('vh-hide-home-shorts', 'Без Shorts на главной', 'Убрать полку Shorts с главной страницы')}
      </div>
      <div class="set-group"><h4>Семья и приватность</h4>
        ${row('vh-kids', 'Детский режим', 'Строгий фильтр YouTube в поиске и рекомендациях')}
        ${row('vh-pause-history', 'Приостановить историю', 'Просмотры не записываются и не влияют на рекомендации')}
      </div>`;
    host.addEventListener('click', (e) => {
      const b = e.target.closest('[data-seg] [data-v]');
      if (b) {
        e.stopPropagation();
        const key = b.closest('[data-seg]').dataset.seg; localStorage.setItem(key, b.dataset.v);
        qsa('button', b.parentNode).forEach((x) => x.classList.toggle('on', x === b));
        toast('Сохранено — обнови главную'); VH.haptic('light'); return;
      }
      if (e.target.closest('[data-a11="interests"]')) { e.stopPropagation(); openInterests(); }
    }, true);
    host.addEventListener('change', (e) => {
      const c = e.target.closest('[data-v11]'); if (!c) return;
      e.stopPropagation(); localStorage.setItem(c.dataset.v11, c.checked ? '1' : '0'); toast('Сохранено'); VH.haptic('light');
    }, true);
  }
  new MutationObserver(() => {
    const host = document.getElementById('v11Settings');
    if (host && !host.dataset.done) fill(host);
  }).observe(document.body, { childList: true, subtree: true });

  // account menu entry
  const settingsBtn = $('menuSettings');
  if (settingsBtn) {
    const b = document.createElement('button'); b.className = 'menu-item'; b.id = 'menuInterests';
    b.innerHTML = `${VH.icon('spark')}<span>Мои интересы</span>`;
    b.addEventListener('click', () => { $('accountPopover')?.classList.add('hidden'); openInterests(); });
    settingsBtn.after(b);
  }

  // Kids mode badge in the header so a parent sees it is on.
  function kidsBadge() {
    const on = ls('vh-kids', '0') === '1', el = document.querySelector('.v11-kids');
    if (on === !!el) return;
    el?.remove();
    if (!on) return;
    const logo = document.querySelector('.topbar .logo'); if (!logo) return;
    logo.insertAdjacentHTML('afterend', '<span class="v11-kids">Дети</span>');
  }
  kidsBadge(); addEventListener('storage', kidsBadge); setInterval(kidsBadge, 3000);
})();
