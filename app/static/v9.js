/* VideoHub v9 — feature module: animations, settings, queue, speed, sleep timer, stats,
   break reminder, history tools, shortcuts help, offline banner, back-to-top, haptics. */
(() => {
  'use strict';
  const VH = window.VH;
  if (!VH) return;
  const { $, qsa, esc, toast, api, state } = VH;
  const LS = {
    get: (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } },
    set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) {} },
  };
  const fmt = (s) => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60); return h ? `${h} ч ${m} мин` : `${m} мин`; };
  const clock = (s) => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return `${m}:${String(s % 60).padStart(2, '0')}`; };

  // ------------------------------------------------------------------ Animations
  const reduce = () => LS.get('vh-anim', true) === false || matchMedia('(prefers-reduced-motion: reduce)').matches;
  document.documentElement.classList.toggle('no-anim', reduce());
  const revealIO = new IntersectionObserver((entries) => {
    entries.forEach((e) => { if (e.isIntersecting) { e.target.classList.add('in'); revealIO.unobserve(e.target); } });
  }, { rootMargin: '0px 0px -5% 0px' });
  let stagger = 0, staggerReset = null;
  function watchReveal(root) {
    qsa('.card, .row, .reco-item, .shelf-short, .channel-card, .playlist-card, .comment', root).forEach((n) => {
      if (n.dataset.rv) return;
      n.dataset.rv = '1';
      if (reduce()) { n.classList.add('rv', 'in'); return; }
      n.classList.add('rv');
      n.style.setProperty('--d', `${Math.min(stagger++, 12) * 35}ms`);
      revealIO.observe(n);
    });
    clearTimeout(staggerReset); staggerReset = setTimeout(() => { stagger = 0; }, 120);
  }
  new MutationObserver((muts) => { if (muts.some((m) => m.addedNodes.length)) watchReveal(document); })
    .observe(document.getElementById('app') || document.body, { childList: true, subtree: true });
  watchReveal(document);

  // Material ripple + haptic on press
  document.addEventListener('pointerdown', (e) => {
    const b = e.target.closest('.btn, .chip, .icon-btn, .rail-btn > span:first-child, .menu-item, .bn-item, .side-link, .seg button');
    if (!b) return;
    if (b.closest('.rail-btn, .bn-item, .chip')) VH.haptic('light');
    if (reduce()) return;
    const r = b.getBoundingClientRect(); const d = Math.max(r.width, r.height) * 2;
    const s = document.createElement('span'); s.className = 'ripple';
    Object.assign(s.style, { width: `${d}px`, height: `${d}px`, left: `${e.clientX - r.left - d / 2}px`, top: `${e.clientY - r.top - d / 2}px` });
    if (getComputedStyle(b).position === 'static') b.style.position = 'relative';
    b.classList.add('has-ripple'); b.appendChild(s); setTimeout(() => s.remove(), 600);
  }, { passive: true });

  // Page transition direction + top progress bar on route change
  const bar = document.createElement('div'); bar.className = 'route-bar'; document.body.appendChild(bar);
  window.addEventListener('hashchange', () => {
    if (reduce()) return;
    bar.classList.remove('go'); void bar.offsetWidth; bar.classList.add('go');
  });

  // Back to top
  const topBtn = document.createElement('button');
  topBtn.className = 'to-top'; topBtn.setAttribute('aria-label', 'Наверх'); topBtn.innerHTML = VH.icon('up');
  document.body.appendChild(topBtn);
  topBtn.addEventListener('click', () => window.scrollTo({ top: 0, behavior: reduce() ? 'auto' : 'smooth' }));
  addEventListener('scroll', () => topBtn.classList.toggle('show', scrollY > 900 && !document.body.classList.contains('route-shorts')), { passive: true });

  // Offline banner
  const offline = document.createElement('div'); offline.className = 'offline-banner'; offline.textContent = 'Нет подключения к интернету';
  document.body.appendChild(offline);
  const net = () => offline.classList.toggle('show', !navigator.onLine);
  addEventListener('online', () => { net(); toast('Снова в сети'); }); addEventListener('offline', net); net();

  // ------------------------------------------------------------------ Queue ("Воспроизвести следующим")
  let queue = LS.get('vh-queue', []);
  const saveQueue = () => { LS.set('vh-queue', queue); paintQueueBadge(); };
  VH.queueAdd = (v) => {
    if (queue.some((x) => x.videoId === v.videoId)) { toast('Уже в очереди'); return; }
    queue.push({ videoId: v.videoId, title: v.title, channelTitle: v.channelTitle, channelId: v.channelId, thumbnail: v.thumbnail, duration: v.duration });
    saveQueue(); VH.haptic('medium'); toast(`В очереди: ${queue.length}`);
  };
  VH.queueNext = () => { const v = queue.shift(); saveQueue(); return v || null; };
  const queueBtn = document.createElement('button');
  queueBtn.className = 'queue-fab hidden'; queueBtn.innerHTML = `${VH.icon('playlist')}<b></b>`;
  queueBtn.setAttribute('aria-label', 'Очередь');
  document.body.appendChild(queueBtn);
  function paintQueueBadge() { queueBtn.classList.toggle('hidden', !queue.length); queueBtn.querySelector('b').textContent = queue.length; }
  paintQueueBadge();
  function openQueue() {
    const html = queue.length ? queue.map((v, i) => `<div class="q-row" data-i="${i}"><img src="${esc(VH.thumbFor(v))}" alt=""><div><b>${esc(VH.decodeEntities(v.title || ''))}</b><small>${esc(VH.decodeEntities(v.channelTitle || ''))}</small></div><button class="icon-btn" data-q="up" aria-label="Выше">${VH.icon('up')}</button><button class="icon-btn" data-q="del" aria-label="Убрать">${VH.icon('close')}</button></div>`).join('')
      + '<div class="q-actions"><button class="btn btn-primary" data-q="play">Смотреть по очереди</button><button class="btn btn-tonal" data-q="clear">Очистить</button></div>'
      : '<p class="muted">Очередь пуста. В меню «⋮» у любого видео выбери «Воспроизвести следующим».</p>';
    VH.openSheet(`Очередь · ${queue.length}`, html);
    $('sheetBody').onclick = (e) => {
      const b = e.target.closest('[data-q]'); const row = e.target.closest('.q-row');
      if (!b && row) { const v = queue.splice(Number(row.dataset.i), 1)[0]; saveQueue(); VH.closeSheet(); VH.openVideo(v); return; }
      if (!b) return;
      if (b.dataset.q === 'play') { const v = VH.queueNext(); VH.closeSheet(); if (v) VH.openVideo(v); return; }
      if (b.dataset.q === 'clear') { queue = []; saveQueue(); VH.closeSheet(); return; }
      const i = Number(row.dataset.i);
      if (b.dataset.q === 'del') queue.splice(i, 1);
      if (b.dataset.q === 'up' && i > 0) [queue[i - 1], queue[i]] = [queue[i], queue[i - 1]];
      saveQueue(); openQueue();
    };
  }
  queueBtn.addEventListener('click', openQueue);

  // ------------------------------------------------------------------ Watch page tools
  const player = () => VH.player();
  let sleepTimer = null, sleepUntil = 0, loopOn = false;
  function addWatchTools() {
    const actions = $('watchActions'); if (!actions || document.querySelector('.v9-tools')) return;
    const box = document.createElement('div'); box.className = 'v9-tools';
    box.innerHTML = `
      <button class="btn btn-tonal pill" data-t="speed">${VH.icon('speed')}<span>${LS.get('vh-speed', 1)}x</span></button>
      <button class="btn btn-tonal pill" data-t="sleep">${VH.icon('timer')}<span>Таймер</span></button>
      <button class="btn btn-tonal pill" data-t="loop">${VH.icon('repeat')}<span>Повтор</span></button>
      <button class="btn btn-tonal pill" data-t="share-time">${VH.icon('link')}<span>Ссылка с моментом</span></button>
      <button class="btn btn-tonal pill" data-t="queue">${VH.icon('playlist')}<span>Следующим</span></button>`;
    actions.parentNode.insertBefore(box, actions.nextSibling);
    box.addEventListener('click', (e) => {
      const b = e.target.closest('[data-t]'); if (!b) return;
      const p = player();
      if (b.dataset.t === 'speed') {
        const speeds = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
        VH.openSheet('Скорость воспроизведения', `<div class="seg speeds">${speeds.map((x) => `<button data-s="${x}" class="${x === (LS.get('vh-speed', 1)) ? 'on' : ''}">${x}x</button>`).join('')}</div><p class="muted">Запоминается для следующих видео.</p>`);
        $('sheetBody').onclick = (ev) => {
          const sb = ev.target.closest('[data-s]'); if (!sb) return;
          const v = Number(sb.dataset.s); LS.set('vh-speed', v);
          try { p?.setPlaybackRate?.(v); } catch (_) {}
          b.querySelector('span').textContent = `${v}x`; VH.closeSheet(); toast(`Скорость ${v}x`);
        };
      }
      if (b.dataset.t === 'sleep') {
        const opts = [[0, 'Выключить'], [10, '10 минут'], [15, '15 минут'], [30, '30 минут'], [45, '45 минут'], [60, '1 час'], [-1, 'Конец видео']];
        VH.openSheet('Таймер сна', `<div class="seg col">${opts.map(([m, l]) => `<button data-m="${m}">${l}</button>`).join('')}</div>${sleepUntil ? `<p class="muted">Сработает в ${new Date(sleepUntil).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</p>` : ''}`);
        $('sheetBody').onclick = (ev) => {
          const mb = ev.target.closest('[data-m]'); if (!mb) return;
          const m = Number(mb.dataset.m); clearTimeout(sleepTimer); sleepUntil = 0;
          const label = b.querySelector('span');
          if (m === 0) { label.textContent = 'Таймер'; b.classList.remove('on'); toast('Таймер сна выключен'); }
          else {
            let ms = m * 60000;
            if (m === -1) { try { ms = (p.getDuration() - p.getCurrentTime()) * 1000; } catch (_) { ms = 0; } }
            sleepUntil = Date.now() + ms;
            sleepTimer = setTimeout(() => { try { player()?.pauseVideo(); VH.shortsPlayer()?.pauseVideo(); } catch (_) {} sleepUntil = 0; label.textContent = 'Таймер'; b.classList.remove('on'); toast('Таймер сна: воспроизведение остановлено'); }, ms);
            label.textContent = clock(ms / 1000); b.classList.add('on'); toast(`Пауза через ${clock(ms / 1000)}`);
          }
          VH.closeSheet();
        };
      }
      if (b.dataset.t === 'loop') { loopOn = !loopOn; b.classList.toggle('on', loopOn); toast(loopOn ? 'Повтор видео включён' : 'Повтор выключен'); }
      if (b.dataset.t === 'share-time') {
        const v = state.watch.video; if (!v) return;
        let t = 0; try { t = Math.floor(p.getCurrentTime()); } catch (_) {}
        const url = `https://youtu.be/${v.videoId}${t ? `?t=${t}` : ''}`;
        navigator.clipboard?.writeText(url).then(() => toast(`Ссылка на ${clock(t)} скопирована`), () => toast(url));
      }
      if (b.dataset.t === 'queue' && state.watch.video) VH.queueAdd(state.watch.video);
    });
  }
  // keep the sleep label counting down, apply loop and default speed
  setInterval(() => {
    const b = document.querySelector('.v9-tools [data-t="sleep"] span');
    if (b && sleepUntil) b.textContent = clock((sleepUntil - Date.now()) / 1000);
    const p = player();
    if (!p?.getPlayerState) return;
    try {
      const st = p.getPlayerState();
      if (loopOn && st === 0) { p.seekTo(0, true); p.playVideo(); }
      if (st === 1) { const want = LS.get('vh-speed', 1); if (p.getPlaybackRate?.() !== want) p.setPlaybackRate(want); }
    } catch (_) {}
  }, 1000);

  // Clickable timestamps in descriptions and comments
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a.ts[data-seek]'); if (!a) return;
    e.preventDefault();
    const p = player(); if (!p?.seekTo) return;
    p.seekTo(Number(a.dataset.seek), true); p.playVideo?.();
    VH.closeSheet(); window.scrollTo({ top: 0, behavior: 'smooth' }); VH.haptic('light');
  });

  // ------------------------------------------------------------------ History tools
  function addHistoryTools() {
    const head = document.querySelector('#view-feed .page-head'); if (!head) return;
    head.querySelector('.v9-hist')?.remove();
    if (!location.hash.startsWith('#/feed/history')) return;
    const box = document.createElement('div'); box.className = 'v9-hist';
    box.innerHTML = `<button class="btn btn-tonal pill" data-h="stats">${VH.icon('chart')}Моя статистика</button><button class="btn btn-outline pill" data-h="clear">${VH.icon('trash')}Очистить историю</button>`;
    head.appendChild(box);
    box.onclick = async (e) => {
      const b = e.target.closest('[data-h]'); if (!b) return;
      if (b.dataset.h === 'stats') openStats();
      if (b.dataset.h === 'clear' && confirm('Очистить всю историю просмотров VideoHub?')) {
        try { await api('/api/history', { method: 'DELETE' }); $('feedBody').innerHTML = '<div class="empty"><b>История очищена</b></div>'; toast('История очищена'); } catch (err) { toast(err.message); }
      }
    };
  }

  // ------------------------------------------------------------------ Statistics
  async function openStats() {
    VH.openSheet('Моя статистика', '<div class="spinner"></div>');
    try {
      const s = await api('/api/stats');
      const max = Math.max(60, ...s.days.map((d) => d.seconds));
      const days = s.days.map((d) => {
        const wd = new Date(`${d.date}T12:00:00`).toLocaleDateString('ru-RU', { weekday: 'short' });
        return `<div class="st-day"><i style="--h:${Math.round((d.seconds / max) * 100)}%"><em>${d.seconds >= 60 ? Math.round(d.seconds / 60) : ''}</em></i><small>${wd}</small></div>`;
      }).join('');
      $('sheetBody').innerHTML = `
        <div class="st-tiles">
          <div><small>Сегодня</small><b>${fmt(s.totals.today)}</b></div>
          <div><small>7 дней</small><b>${fmt(s.totals.week)}</b></div>
          <div><small>30 дней</small><b>${fmt(s.totals.month)}</b></div>
        </div>
        <h3 class="st-h">Минуты по дням</h3><div class="st-chart">${days}</div>
        <div class="st-tiles small"><div><small>Открыто видео</small><b>${s.videosOpened}</b></div><div><small>Досмотрено</small><b>${s.completed}</b></div><div><small>Поисков</small><b>${s.searches}</b></div></div>
        ${s.topChannels.length ? `<h3 class="st-h">Любимые каналы</h3>${s.topChannels.map((c, i) => `<a class="st-ch" href="#/channel/${esc(c.channelId)}"><span>${i + 1}</span><b>${esc(VH.decodeEntities(c.title))}</b><small>${fmt(c.seconds)}</small></a>`).join('')}` : ''}
        <p class="muted">Считается только время в VideoHub.</p>`;
    } catch (err) { $('sheetBody').innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
  }

  // ------------------------------------------------------------------ Break reminder
  let activeSec = 0;
  setInterval(() => {
    if (document.hidden) return;
    const playing = [player(), VH.shortsPlayer()].some((p) => { try { return p?.getPlayerState?.() === 1; } catch (_) { return false; } });
    if (!playing) return;
    activeSec += 10;
    const limit = Number(LS.get('vh-break', 0)) * 60;
    if (limit && activeSec >= limit) {
      activeSec = 0;
      try { player()?.pauseVideo(); VH.shortsPlayer()?.pauseVideo(); } catch (_) {}
      VH.haptic('heavy');
      VH.openSheet('Пора сделать перерыв ', `<p>Ты смотришь уже ${LS.get('vh-break', 0)} минут. Разомнись, попей воды и дай глазам отдохнуть.</p><button class="btn btn-primary" onclick="window.VH.closeSheet()">Продолжить</button>`);
    }
  }, 10000);

  // ------------------------------------------------------------------ Settings
  function openSettings() {
    const theme = document.documentElement.dataset.theme || 'dark';
    const row = (key, label, sub, on) => `<label class="set-row"><span><b>${label}</b><small>${sub}</small></span><input type="checkbox" data-set="${key}" ${on ? 'checked' : ''}><i></i></label>`;
    VH.openSheet('Настройки', `
      <div class="set-group"><h4>Внешний вид</h4>
        <div class="seg" data-theme-seg><button data-th="dark" class="${theme === 'dark' ? 'on' : ''}">Тёмная</button><button data-th="light" class="${theme === 'light' ? 'on' : ''}">Светлая</button></div>
        ${row('vh-anim', 'Анимации', 'Плавные переходы и появление карточек', LS.get('vh-anim', true) !== false)}
      </div>
      <div class="set-group"><h4>Воспроизведение</h4>
        ${row('vh-autoplay', 'Автовоспроизведение', 'Следующее видео после окончания', localStorage.getItem('vh-autoplay') !== '0')}
        ${row('vh-shorts-sound', 'Звук в Shorts', 'Включать звук сразу', localStorage.getItem('vh-shorts-sound') === '1')}
        ${row('vh-shorts-auto', 'Автопрокрутка Shorts', 'После конца ролика — следующий', localStorage.getItem('vh-shorts-auto') === '1')}
        <div class="set-line"><span><b>Скорость по умолчанию</b></span><div class="seg small">${[1, 1.25, 1.5, 2].map((x) => `<button data-sp="${x}" class="${LS.get('vh-speed', 1) === x ? 'on' : ''}">${x}x</button>`).join('')}</div></div>
      </div>
      <div class="set-group"><h4>Забота о себе</h4>
        <div class="set-line"><span><b>Напоминать о перерыве</b><small>Пауза и напоминание после…</small></span><div class="seg small">${[0, 30, 60, 90].map((x) => `<button data-br="${x}" class="${Number(LS.get('vh-break', 0)) === x ? 'on' : ''}">${x ? `${x} мин` : 'Выкл'}</button>`).join('')}</div></div>
      </div>
      <div class="set-group"><h4>Данные</h4>
        <button class="menu-item" data-act9="stats">${VH.icon('chart')}Моя статистика</button>
        <button class="menu-item" data-act9="queue">${VH.icon('playlist')}Очередь просмотра</button>
        <button class="menu-item" data-act9="keys">${VH.icon('keyboard')}Горячие клавиши</button>
        <button class="menu-item" data-act9="clear-search">${VH.icon('search')}Очистить историю поиска</button>
        <button class="menu-item" data-act9="clear-resume">${VH.icon('clock')}Сбросить «Продолжить просмотр»</button>
        <button class="menu-item danger" data-act9="clear-history">${VH.icon('trash')}Очистить историю просмотров</button>
      </div>
      <div id="v11Settings"></div><div id="v10Settings"></div><p class="muted center">VideoHub v11</p>`);
    const body = $('sheetBody');
    body.onchange = (e) => {
      const c = e.target.closest('[data-set]'); if (!c) return;
      const k = c.dataset.set;
      if (k.startsWith('v10:')) return;
      if (k === 'vh-anim') { LS.set(k, c.checked); document.documentElement.classList.toggle('no-anim', reduce()); }
      else localStorage.setItem(k, c.checked ? '1' : '0');
      VH.haptic('light'); toast('Сохранено');
    };
    body.onclick = async (e) => {
      const th = e.target.closest('[data-th]');
      if (th && th.dataset.th !== document.documentElement.dataset.theme) { $('menuTheme')?.click(); qsa('[data-th]', body).forEach((b) => b.classList.toggle('on', b === th)); }
      const sp = e.target.closest('[data-sp]');
      if (sp) { LS.set('vh-speed', Number(sp.dataset.sp)); qsa('[data-sp]', body).forEach((b) => b.classList.toggle('on', b === sp)); }
      const br = e.target.closest('[data-br]');
      if (br) { LS.set('vh-break', Number(br.dataset.br)); activeSec = 0; qsa('[data-br]', body).forEach((b) => b.classList.toggle('on', b === br)); }
      const a = e.target.closest('[data-act9]'); if (!a) return;
      const act = a.dataset.act9;
      if (act === 'stats') openStats();
      if (act === 'queue') openQueue();
      if (act === 'keys') openKeys();
      if (act === 'clear-search') { localStorage.removeItem('vh-search-history'); toast('История поиска очищена'); }
      if (act === 'clear-resume') { localStorage.removeItem('vh-resume'); toast('Сброшено'); }
      if (act === 'clear-history' && confirm('Очистить историю просмотров?')) { try { await api('/api/history', { method: 'DELETE' }); toast('История очищена'); } catch (err) { toast(err.message); } }
    };
  }
  function openKeys() {
    const k = [['K / Пробел', 'Пауза / продолжить'], ['J / L', '−10 / +10 секунд'], ['← / →', '−5 / +5 секунд'], ['M', 'Звук'], ['0–9', 'Перейти к 0–90%'], ['Shift + N', 'Следующее видео'], ['/', 'Поиск'], ['↑ / ↓', 'Shorts: предыдущий / следующий'], ['?', 'Эта подсказка']];
    VH.openSheet('Горячие клавиши', `<div class="keys">${k.map(([a, b]) => `<div><kbd>${a}</kbd><span>${b}</span></div>`).join('')}</div>`);
  }
  document.addEventListener('keydown', (e) => { if (e.key === '?' && !e.target.closest('input, textarea')) openKeys(); });

  // entry points in the account menu
  const menu = $('accountPopover');
  if (menu) {
    const anchor = $('menuTheme');
    const add = (id, emoji, label, fn) => {
      const b = document.createElement('button'); b.className = 'menu-item'; b.id = id;
      b.innerHTML = `${VH.icon(emoji)}<span>${label}</span>`;
      b.addEventListener('click', () => { menu.classList.add('hidden'); fn(); });
      anchor.parentNode.insertBefore(b, anchor);
    };
    add('menuSettings', 'gear', 'Настройки', openSettings);
    add('menuStats', 'chart', 'Моя статистика', openStats);
    add('menuQueue', 'playlist', 'Очередь просмотра', openQueue);
  }
  VH.openSettings = openSettings; VH.LS = LS; VH.openStats = openStats;

  // react to route changes
  function onRoute() {
    setTimeout(() => {
      if (location.hash.startsWith('#/watch')) addWatchTools();
      addHistoryTools();
      topBtn.classList.remove('show');
    }, 60);
  }
  addEventListener('hashchange', onRoute); onRoute();
})();
