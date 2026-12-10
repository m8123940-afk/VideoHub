(() => {
  const tg = window.Telegram?.WebApp;
  if (tg) {
    tg.ready();
    tg.expand();
    try { tg.setHeaderColor('#090b16'); tg.setBackgroundColor('#090b16'); } catch (_) {}
  }

  const $ = (id) => document.getElementById(id);
  const state = {
    view: 'home', library: 'favorites', accountData: 'subscriptions', authMode: 'login',
    query: '', nextPageToken: null, currentVideo: null, favoriteIds: new Set(),
    accountNextPageToken: null, shortsQuery: '#Shorts', searchKind: 'videos',
  };
  const initData = tg?.initData || '';
  const POLICY_VERSION = '2026-12-03';
  const apiHeaders = { 'Content-Type': 'application/json', 'X-Telegram-Init-Data': initData };

  function toast(message) {
    const node = $('toast');
    node.textContent = message;
    node.classList.add('show');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => node.classList.remove('show'), 3200);
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      credentials: 'same-origin', ...options,
      headers: { ...apiHeaders, 'X-VideoHub-Policy': localStorage.getItem('videohub-policy') || '', ...(options.headers || {}) },
    });
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (!response.ok) throw new Error(data.detail || 'Не удалось выполнить запрос.');
    return data;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
  }

  function setNav(view) {
    state.view = view;
    document.querySelectorAll('.nav-item').forEach((button) => button.classList.toggle('active', button.dataset.view === view));
    const homeLike = view === 'home' || view === 'search';
    $('homeView').classList.toggle('hidden', !homeLike);
    $('categoriesBlock').classList.toggle('hidden', view !== 'home');
    $('resultsSection').classList.toggle('hidden', view !== 'search');
    $('shortsSection').classList.toggle('hidden', view !== 'shorts');
    $('librarySection').classList.toggle('hidden', view !== 'library');
    $('accountSection').classList.toggle('hidden', view !== 'account');
    $('emptyState').classList.toggle('hidden', view !== 'home');
    if (view === 'search') {
      $('searchInput').focus();
      $('homeView').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    if (view === 'library') loadLibrary(state.library);
    if (view === 'account') refreshAccount();
    if (view === 'shorts' && !$('shortsGrid').children.length) runSearch('#Shorts', false, 'shorts');
  }
  document.querySelectorAll('.nav-item').forEach((button) => button.addEventListener('click', () => setNav(button.dataset.view)));

  function renderCards(items, target, emptyText) {
    target.innerHTML = '';
    if (!items?.length) {
      target.innerHTML = `<div class="empty-state"><div class="empty-icon">✦</div><b>${escapeHtml(emptyText)}</b></div>`;
      return;
    }
    items.forEach((video) => {
      const card = document.createElement('article');
      card.className = 'video-card';
      const image = video.thumbnail || `https://i.ytimg.com/vi/${encodeURIComponent(video.videoId)}/hqdefault.jpg`;
      card.innerHTML = `
        <div class="thumb-wrap"><img loading="lazy" src="${escapeHtml(image)}" alt="Обложка видео"><span class="play-badge">▶</span></div>
        <div class="video-copy"><p class="video-title">${escapeHtml(video.title)}</p><div class="video-channel">${escapeHtml(video.channelTitle)}</div></div>`;
      card.addEventListener('click', () => openPlayer(video));
      target.appendChild(card);
    });
  }

  async function runSearch(query, append = false, kind = 'videos') {
    const clean = query.trim();
    if (clean.length < 2) { toast('Введи хотя бы 2 символа.'); return; }
    state.query = clean;
    state.searchKind = kind;
    if (!append) {
      state.nextPageToken = null;
      if (kind === 'shorts') {
        $('shortsGrid').innerHTML = '<div class="empty-state"><b>Ищем короткие видео…</b><span>Используется фильтр короткой длительности YouTube.</span></div>';
        $('shortsMoreButton').classList.add('hidden');
        $('shortsQueryNotice')?.remove();
        setNav('shorts');
      } else {
        $('resultsGrid').innerHTML = '<div class="empty-state"><b>Ищем видео…</b><span>Подключаемся к поиску YouTube.</span></div>';
        $('resultsSection').classList.remove('hidden');
        $('emptyState').classList.add('hidden');
        $('resultsTitle').textContent = `Поиск: ${clean}`;
        $('resultCount').textContent = '';
        setNav('search');
      }
    }
    const target = kind === 'shorts' ? $('shortsGrid') : $('resultsGrid');
    const moreButton = kind === 'shorts' ? $('shortsMoreButton') : $('loadMoreButton');
    moreButton.disabled = true;
    moreButton.textContent = 'Загрузка…';
    try {
      const page = append && state.nextPageToken ? `&pageToken=${encodeURIComponent(state.nextPageToken)}` : '';
      const data = await api(`/api/search?q=${encodeURIComponent(clean)}&kind=${kind}${page}`);
      if (!append) target.innerHTML = '';
      const oldCount = target.querySelectorAll('.video-card').length;
      if (data.items?.length) {
        const holder = document.createElement('div');
        renderCards(data.items, holder, 'Видео не найдены. Попробуй другой запрос.');
        while (holder.firstChild) target.appendChild(holder.firstChild);
      } else if (!append) {
        renderCards([], target, 'Видео не найдены. Попробуй другой запрос.');
      }
      state.nextPageToken = data.nextPageToken || null;
      moreButton.classList.toggle('hidden', !state.nextPageToken);
      if (kind === 'videos') $('resultCount').textContent = `${oldCount + (data.items?.length || 0)} видео`;
      if (data.cached) toast('Показаны сохранённые результаты поиска.');
      if (data.notice && kind === 'shorts') toast(data.notice);
    } catch (error) {
      if (!append) target.innerHTML = `<div class="empty-state"><b>Не получилось выполнить поиск</b><span>${escapeHtml(error.message)}</span></div>`;
      else toast(error.message);
    } finally {
      moreButton.disabled = false;
      moreButton.textContent = 'Показать ещё';
    }
  }

  $('searchForm').addEventListener('submit', (event) => {
    event.preventDefault();
    runSearch($('searchInput').value);
  });
  document.querySelectorAll('.category-card').forEach((button) => button.addEventListener('click', () => {
    $('searchInput').value = button.dataset.query;
    runSearch(button.dataset.query);
  }));
  $('loadMoreButton').addEventListener('click', () => runSearch(state.query, true, 'videos'));
  $('shortsSearchForm').addEventListener('submit', (event) => {
    event.preventDefault();
    state.shortsQuery = $('shortsSearchInput').value || '#Shorts';
    runSearch(state.shortsQuery, false, 'shorts');
  });
  $('shortsMoreButton').addEventListener('click', () => runSearch(state.query, true, 'shorts'));

  async function openPlayer(video) {
    state.currentVideo = video;
    $('playerTitle').textContent = video.title || 'Видео';
    $('playerChannel').textContent = video.channelTitle || 'YouTube';
    $('youtubeLink').href = `https://www.youtube.com/watch?v=${encodeURIComponent(video.videoId)}`;
    $('playerFrame').innerHTML = '';
    $('playerFrame').classList.toggle('shorts-frame', video.kind === 'shorts');
    const iframe = document.createElement('iframe');
    const origin = encodeURIComponent(window.location.origin);
    iframe.src = `https://www.youtube.com/embed/${encodeURIComponent(video.videoId)}?enablejsapi=1&playsinline=1&origin=${origin}`;
    iframe.title = video.title || 'YouTube video player';
    iframe.allow = 'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share';
    iframe.allowFullscreen = true;
    iframe.referrerPolicy = 'strict-origin-when-cross-origin';
    $('playerFrame').appendChild(iframe);
    updateFavoriteButton();
    $('videoNote').value = '';
    $('playerOverlay').classList.remove('hidden');
    try {
      await api('/api/history', { method: 'POST', body: JSON.stringify(video) });
      const savedNote = await api(`/api/notes/${encodeURIComponent(video.videoId)}`);
      $('videoNote').value = savedNote.note || '';
    } catch (_) {}
  }

  function closePlayer() {
    $('playerOverlay').classList.add('hidden');
    $('playerFrame').innerHTML = '';
    $('playerFrame').classList.remove('shorts-frame');
    state.currentVideo = null;
  }
  $('closePlayer').addEventListener('click', closePlayer);
  $('playerOverlay').addEventListener('click', (event) => { if (event.target === $('playerOverlay')) closePlayer(); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closePlayer(); });

  function updateFavoriteButton() {
    const video = state.currentVideo;
    if (!video) return;
    $('favoriteButton').textContent = state.favoriteIds.has(video.videoId) ? '★ В избранном' : '☆ В избранное';
  }

  $('saveNoteButton').addEventListener('click', async () => {
    const video = state.currentVideo;
    if (!video) return;
    try {
      await api(`/api/notes/${encodeURIComponent(video.videoId)}`, { method: 'PUT', body: JSON.stringify({ note: $('videoNote').value }) });
      toast('Заметка сохранена.');
    } catch (error) { toast(error.message); }
  });

  $('favoriteButton').addEventListener('click', async () => {
    const video = state.currentVideo;
    if (!video) return;
    try {
      if (state.favoriteIds.has(video.videoId)) {
        await api(`/api/favorites/${encodeURIComponent(video.videoId)}`, { method: 'DELETE' });
        state.favoriteIds.delete(video.videoId);
        toast('Удалено из избранного.');
      } else {
        await api('/api/favorites', { method: 'POST', body: JSON.stringify(video) });
        state.favoriteIds.add(video.videoId);
        toast('Добавлено в избранное.');
      }
      updateFavoriteButton();
    } catch (error) { toast(error.message); }
  });

  async function loadLibrary(kind) {
    state.library = kind;
    document.querySelectorAll('.library-tab[data-library]').forEach((button) => button.classList.toggle('active', button.dataset.library === kind));
    try {
      const data = await api(kind === 'favorites' ? '/api/favorites' : '/api/history');
      if (kind === 'favorites') state.favoriteIds = new Set((data.items || []).map((item) => item.videoId));
      renderCards(data.items || [], $('libraryGrid'), kind === 'favorites' ? 'Здесь пока пусто. Сохраняй понравившиеся видео.' : 'История просмотров пока пустая.');
    } catch (error) { renderCards([], $('libraryGrid'), error.message); }
  }
  document.querySelectorAll('.library-tab[data-library]').forEach((button) => button.addEventListener('click', () => loadLibrary(button.dataset.library)));

  function setAuthMode(mode) {
    state.authMode = mode;
    document.querySelectorAll('.auth-tab').forEach((button) => button.classList.toggle('active', button.dataset.authMode === mode));
    $('accountSubmit').textContent = mode === 'register' ? 'Создать аккаунт' : 'Войти';
    $('accountPassword').autocomplete = mode === 'register' ? 'new-password' : 'current-password';
  }
  document.querySelectorAll('.auth-tab').forEach((button) => button.addEventListener('click', () => setAuthMode(button.dataset.authMode)));

  $('accountForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = { username: $('accountUsername').value.trim(), password: $('accountPassword').value };
    const endpoint = state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
    $('accountSubmit').disabled = true;
    try {
      await api(endpoint, { method: 'POST', body: JSON.stringify(payload) });
      $('accountPassword').value = '';
      toast(state.authMode === 'register' ? 'Аккаунт VideoHub создан.' : 'Вход выполнен.');
      await refreshAccount();
    } catch (error) { toast(error.message); }
    finally { $('accountSubmit').disabled = false; }
  });

  async function startOAuth(provider) {
    const button = provider === 'google' ? $('googleLoginButton') : $('appleLoginButton');
    const connectButton = $('googleConnectButton');
    if (button) button.disabled = true;
    if (connectButton) connectButton.disabled = true;
    try {
      const data = await api(`/api/auth/${provider}/start`, { method: 'POST', body: '{}' });
      window.location.href = data.authUrl;
    } catch (error) { toast(error.message); }
    finally {
      if (button) button.disabled = false;
      if (connectButton) connectButton.disabled = false;
    }
  }
  $('googleLoginButton').addEventListener('click', () => startOAuth('google'));
  $('appleLoginButton').addEventListener('click', () => startOAuth('apple'));
  $('googleConnectButton').addEventListener('click', () => startOAuth('google'));

  async function refreshAccount() {
    try {
      const data = await api('/api/account');
      $('accountSignedOut').classList.toggle('hidden', data.authenticated);
      $('accountSignedIn').classList.toggle('hidden', !data.authenticated);
      if (!data.authenticated) return;
      const account = data.account || {};
      $('profileName').textContent = account.username ? `@${account.username}` : (account.display_name || 'Аккаунт VideoHub');
      $('profileEmail').textContent = account.email || 'Аккаунт VideoHub · синхронизация включена';
      const connected = data.connections || [];
      $('connectionList').innerHTML = connected.length ? connected.map((item) => `
        <div class="connection-row"><span class="connection-dot"></span><span><b>${escapeHtml(item.provider === 'google' ? 'Google / YouTube' : 'Apple')}</b><small>${escapeHtml(item.email || item.display_name || 'Подключено')}</small></span><em>Подключено</em></div>`).join('') : '<p class="form-hint">Пока не подключено ни одного внешнего аккаунта.</p>';
      const googleConnected = connected.some((item) => item.provider === 'google');
      $('googleConnectButton').textContent = googleConnected ? '↻ Переподключить Google / YouTube' : 'G  Подключить Google / YouTube';
      $('disconnectGoogleButton').classList.toggle('hidden', !googleConnected);
      if (state.view === 'account') {
        if (googleConnected) loadAccountData(state.accountData, false);
        else {
          $('accountDataGrid').innerHTML = '<div class="empty-state"><b>Подключи Google / YouTube</b><span>После разрешения Google здесь появятся твои подписки и понравившиеся видео.</span></div>';
          $('accountMoreButton').classList.add('hidden');
        }
      }
    } catch (error) { toast(error.message); }
  }

  function renderAccountData(items, kind, append = false) {
    const grid = $('accountDataGrid');
    if (!append) grid.innerHTML = '';
    if (!items?.length) {
      if (!append) grid.innerHTML = `<div class="empty-state"><b>${kind === 'subscriptions' ? 'Подписок пока не найдено' : 'Понравившихся видео не найдено'}</b><span>Проверь подключённый Google / YouTube аккаунт.</span></div>`;
      return;
    }
    if (kind === 'liked') {
      const holder = document.createElement('div');
      renderCards(items, holder, 'Пока пусто.');
      while (holder.firstChild) grid.appendChild(holder.firstChild);
      return;
    }
    items.forEach((channel) => {
      const row = document.createElement('a');
      row.className = 'channel-row';
      row.href = `https://www.youtube.com/channel/${encodeURIComponent(channel.channelId || '')}`;
      row.target = '_blank'; row.rel = 'noopener noreferrer';
      row.innerHTML = `<img src="${escapeHtml(channel.thumbnail || '')}" alt=""><span><b>${escapeHtml(channel.title)}</b><small>Канал YouTube</small></span><em>↗</em>`;
      grid.appendChild(row);
    });
  }

  async function loadAccountData(kind, append = false) {
    state.accountData = kind;
    if (!append) state.accountNextPageToken = null;
    document.querySelectorAll('[data-account-data]').forEach((button) => button.classList.toggle('active', button.dataset.accountData === kind));
    if (!append) $('accountDataGrid').innerHTML = '<div class="empty-state"><b>Загружаем данные YouTube…</b></div>';
    try {
      const path = kind === 'subscriptions' ? '/api/youtube/subscriptions' : '/api/youtube/liked';
      const page = append && state.accountNextPageToken ? `?page_token=${encodeURIComponent(state.accountNextPageToken)}` : '';
      const data = await api(path + page);
      state.accountNextPageToken = data.nextPageToken || null;
      renderAccountData(data.items || [], kind, append);
      $('accountMoreButton').classList.toggle('hidden', !state.accountNextPageToken);
    } catch (error) {
      $('accountDataGrid').innerHTML = `<div class="empty-state"><b>Не удалось загрузить</b><span>${escapeHtml(error.message)}</span></div>`;
      $('accountMoreButton').classList.add('hidden');
    }
  }
  document.querySelectorAll('[data-account-data]').forEach((button) => button.addEventListener('click', () => loadAccountData(button.dataset.accountData)));
  $('accountMoreButton').addEventListener('click', () => loadAccountData(state.accountData, true));

  $('logoutButton').addEventListener('click', async () => {
    try { await api('/api/auth/logout', { method: 'POST', body: '{}' }); toast('Вы вышли из аккаунта.'); await refreshAccount(); }
    catch (error) { toast(error.message); }
  });
  $('disconnectGoogleButton').addEventListener('click', async () => {
    try { await api('/api/youtube/disconnect', { method: 'POST', body: '{}' }); toast('Google / YouTube отключён.'); await refreshAccount(); }
    catch (error) { toast(error.message); }
  });
  $('deleteAccountButton').addEventListener('click', async () => {
    if (!window.confirm('Удалить аккаунт VideoHub, избранное, историю и заметки? Это действие нельзя отменить.')) return;
    try { await api('/api/account', { method: 'DELETE' }); toast('Аккаунт и данные VideoHub удалены.'); await refreshAccount(); }
    catch (error) { toast(error.message); }
  });

  async function init() {
    try {
      const status = await api('/api/status');
      $('statusText').textContent = status.ready ? `Поиск подключён · лимит ${status.searchLimit} запросов/24 ч.` : status.message;
      $('statusDot').classList.toggle('ok', status.ready);
    } catch (error) { $('statusText').textContent = error.message; }
    try {
      const favorites = await api('/api/favorites');
      state.favoriteIds = new Set((favorites.items || []).map((item) => item.videoId));
    } catch (_) {}
    await refreshAccount();
  }
  function setupPolicyGate() {
    const gate = $('policyGate');
    const checkbox = $('policyCheck');
    const accept = $('policyAccept');
    const accepted = localStorage.getItem('videohub-policy') === POLICY_VERSION;
    gate.classList.toggle('hidden', accepted);
    accept.disabled = !checkbox.checked;
    checkbox.addEventListener('change', () => { accept.disabled = !checkbox.checked; });
    accept.addEventListener('click', () => {
      if (!checkbox.checked) return;
      localStorage.setItem('videohub-policy', POLICY_VERSION);
      gate.classList.add('hidden');
      init();
    });
    if (accepted) init();
  }
  setupPolicyGate();
})();
