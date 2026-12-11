/* VideoHub front-end. Vanilla JS, no build step.
   Backend contracts: /api/* (FastAPI). Player: YouTube IFrame Player API. */
(() => {
  'use strict';

  // ---------------------------------------------------------------- Telegram
  const tg = window.Telegram?.WebApp;
  const inTelegram = !!(tg && tg.initData);
  if (tg) { try { tg.ready(); tg.expand(); } catch (_) {} }

  // Full-screen + safe areas (Telegram Bot API 8.0+). Older clients simply ignore these calls.
  function applySafeAreas() {
    if (!tg) return;
    const sa = tg.safeAreaInset || {}, csa = tg.contentSafeAreaInset || {};
    const root = document.documentElement.style;
    const mobile = /android|iphone|ipad|ios/i.test(tg.platform || '');
    const full = !!tg.isFullscreen || (mobile && (csa.top || 0) > 0);
    let top = (sa.top || 0) + (csa.top || 0);
    // Some clients report zeros right after entering full screen: keep the header out
    // from under Telegram's "Close" / "..." buttons anyway.
    if (full && top < 40) top = /iphone|ipad|ios/i.test(tg.platform || '') ? 100 : 80;
    root.setProperty('--tg-top', full ? `${top}px` : '0px');
    root.setProperty('--tg-bottom', full ? `${(sa.bottom || 0) + (csa.bottom || 0)}px` : '0px');
    document.body?.classList.toggle('tg-full', full);
    const label = document.getElementById('menuFullscreenLabel');
    if (label) label.textContent = full ? 'Выйти из полноэкранного режима' : 'Полный экран';
  }
  function canFullscreen() { return !!(tg && tg.requestFullscreen && tg.isVersionAtLeast?.('8.0')); }
  function enterFullscreen() {
    if (canFullscreen()) { try { tg.requestFullscreen(); } catch (_) {} return; }
    if (!tg && document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
  }
  function toggleFullscreen() {
    if (tg && canFullscreen()) { try { tg.isFullscreen ? tg.exitFullscreen() : tg.requestFullscreen(); } catch (_) {} return; }
    if (document.fullscreenElement) document.exitFullscreen?.(); else document.documentElement.requestFullscreen?.().catch(() => {});
  }
  if (tg) {
    try { if (tg.isVersionAtLeast?.('7.7')) tg.disableVerticalSwipes(); } catch (_) {}
    ['fullscreenChanged', 'safeAreaChanged', 'contentSafeAreaChanged', 'viewportChanged'].forEach((ev) => { try { tg.onEvent(ev, applySafeAreas); } catch (_) {} });
    try { tg.onEvent('fullscreenFailed', () => {}); } catch (_) {}
    [0, 300, 1000, 2500].forEach((ms) => setTimeout(applySafeAreas, ms));
    // Open in full screen on phones by default (user can leave it from the account menu).
    if (/android|iphone|ipad|ios/i.test(tg.platform || '') && localStorage.getItem('videohub-fullscreen') !== 'off') enterFullscreen();
    applySafeAreas();
  }

  // ---------------------------------------------------------------- Basics
  const $ = (id) => document.getElementById(id);
  const GOOGLE_SVG = '<svg class="brand-ic" viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>';
  const APPLE_SVG = '<svg class="brand-ic apple-ic" viewBox="0 0 814 1000" aria-hidden="true"><path fill="currentColor" d="M788.1 340.9c-5.8 4.5-108.2 62.2-108.2 190.5 0 148.4 130.3 200.9 134.2 202.2-.6 3.2-20.7 71.9-68.7 141.9-42.8 61.6-87.5 123.1-155.5 123.1s-85.5-39.5-164-39.5c-76.5 0-103.7 40.8-165.9 40.8s-105.6-57-155.5-127C46.7 790.7 0 663 0 541.8c0-194.4 126.4-297.5 250.8-297.5 66.1 0 121.2 43.4 162.7 43.4 39.5 0 101.1-46 176.3-46 28.5 0 130.9 2.6 198.3 99.2zm-234-181.5c31.1-36.9 53.1-88.1 53.1-139.3 0-7.1-.6-14.3-1.9-20.1-50.6 1.9-110.8 33.7-147.1 75.8-28.5 32.4-55.1 83.6-55.1 135.5 0 7.8 1.3 15.6 1.9 18.1 3.2.6 8.4 1.3 13.6 1.3 45.4 0 102.5-30.4 135.5-71.3z"/></svg>';
  const qsa = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const POLICY_VERSION = '2026-12-10';
  const initData = tg?.initData || '';
  const mqMobile = window.matchMedia('(max-width: 791px)');
  const mqTablet = window.matchMedia('(min-width: 792px) and (max-width: 1311px)');

  const state = {
    route: null,
    account: null, connections: [], googleConnected: false, googleWriteEnabled: false,
    status: null,
    favoriteIds: new Set(), laterIds: new Set(),
    home: { cat: '', q: '', token: null, loading: false, mode: 'trending', items: [], reloadAfter: false },
    results: { q: '', token: null, loading: false, items: [], channel: '', filters: { order: 'relevance', published: 'any', live: 'any', duration: 'any' } },
    lastFeed: [],
    watch: { video: null, commentsToken: null, commentsOrder: 'relevance', rating: 'none', localRating: 'none', youtubeRating: 'none', reactions: { likes: 0, dislikes: 0 }, subscribed: null },
    shorts: { items: [], token: null, loading: false, query: '#Shorts', active: -1, player: null, loaded: false, ratings: {}, youtubeRatings: {}, reactions: {} },
    feed: { kind: '', token: null, params: {} },
    channelPage: { channelId: null, profile: null, subscribed: null, loading: false, tab: 'videos' },
    youtubeProfile: null,
    authMode: 'login',
    subs: null,
  };
  const channelCache = new Map(); // channelId -> {thumbnail, subscriberCount, title, handle}
  const videoCache = new Map();   // videoId -> enriched video

  function toast(message) {
    const node = $('toast');
    node.textContent = message;
    node.classList.add('show');
    clearTimeout(toast.t);
    toast.t = setTimeout(() => node.classList.remove('show'), 3200);
  }

  async function api(path, options = {}) {
    if (/^\/api\/(recommendations|trending|search)\b/.test(path)) {
      const lang = localStorage.getItem('vh-lang') || 'ru', region = localStorage.getItem('vh-region') || 'RU';
      const safe = localStorage.getItem('vh-kids') === '1' ? 'strict' : 'moderate';
      path += `${path.includes('?') ? '&' : '?'}lang=${lang}&region=${region}${path.startsWith('/api/trending') ? '' : `&safe=${safe}`}`;
    }
    // "Pause history": nothing about watching is recorded on the server.
    if (localStorage.getItem('vh-pause-history') === '1' && (options.method || 'GET') === 'POST'
        && /^\/api\/(history|events|channel-visit)\b/.test(path)) return { ok: true, paused: true };
    const response = await fetch(path, {
      credentials: 'same-origin', ...options,
      headers: {
        'Content-Type': 'application/json',
        'X-Telegram-Init-Data': initData,
        'X-VideoHub-Policy': localStorage.getItem('videohub-policy') || '',
        ...(options.headers || {}),
      },
    });
    let data = {};
    try { data = await response.json(); } catch (_) {}
    if (response.status === 429 && !options._retried && /Подожди/.test(data.detail || '')) {
      // Backend enforces a 2-second pause between real search calls — wait and retry once.
      await new Promise((r) => setTimeout(r, 2200));
      return api(path, { ...options, _retried: true });
    }
    if (!response.ok) {
      const err = new Error(typeof data.detail === 'string' ? data.detail : 'Не удалось выполнить запрос.');
      err.status = response.status;
      throw err;
    }
    return data;
  }

  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const decodeEntities = (s) => { const t = document.createElement('textarea'); t.innerHTML = s ?? ''; return t.value; };
  const icon = (name, cls = '') => `<svg class="ic ${cls}"><use href="#i-${name}"/></svg>`;

  // ---------------------------------------------------------------- Formatters (ru)
  function plural(n, one, few, many) {
    const m10 = n % 10, m100 = n % 100;
    if (m10 === 1 && m100 !== 11) return one;
    if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
    return many;
  }
  function compact(n) {
    n = Number(n);
    if (!Number.isFinite(n)) return '';
    const f = (x) => x.toLocaleString('ru-RU', { maximumFractionDigits: x < 10 ? 1 : 0 });
    if (n >= 1e9) return `${f(n / 1e9)} млрд`;
    if (n >= 1e6) return `${f(n / 1e6)} млн`;
    if (n >= 1e3) return `${f(n / 1e3)} тыс.`;
    return String(n);
  }
  function viewsText(n) {
    if (n === undefined || n === null || n === '') return '';
    n = Number(n);
    if (n < 1000) return `${n} ${plural(n, 'просмотр', 'просмотра', 'просмотров')}`;
    return `${compact(n)} просмотров`;
  }
  function timeAgo(iso) {
    if (!iso) return '';
    const d = new Date(iso); const s = (Date.now() - d.getTime()) / 1000;
    if (!Number.isFinite(s)) return '';
    const u = [[31536000, 'год', 'года', 'лет'], [2592000, 'месяц', 'месяца', 'месяцев'], [604800, 'неделю', 'недели', 'недель'],
      [86400, 'день', 'дня', 'дней'], [3600, 'час', 'часа', 'часов'], [60, 'минуту', 'минуты', 'минут']];
    for (const [sec, a, b, c] of u) {
      if (s >= sec) { const n = Math.floor(s / sec); return `${n} ${plural(n, a, b, c)} назад`; }
    }
    return 'только что';
  }
  function fullDate(iso) {
    if (!iso) return '';
    try { return new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' }); } catch (_) { return ''; }
  }
  function isoDuration(iso) {
    const m = /^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/.exec(iso || '');
    if (!m) return '';
    const h = (+m[1] || 0) * 24 + (+m[2] || 0), mi = +m[3] || 0, se = +m[4] || 0;
    if (!h && !mi && !se) return '';
    const pad = (x) => String(x).padStart(2, '0');
    return h ? `${h}:${pad(mi)}:${pad(se)}` : `${mi}:${pad(se)}`;
  }
  function linkify(text) {
    return esc(text).replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/(^|[\s(\[])((?:\d{1,2}:)?\d{1,2}:\d{2})(?=$|[\s)\].,])/gm, (m, pre, ts) => {
        const sec = ts.split(':').reduce((a, x) => a * 60 + Number(x), 0);
        return `${pre}<a href="#" class="ts" data-seek="${sec}">${ts}</a>`;
      });
  }
  const ytWatchUrl = (id) => `https://www.youtube.com/watch?v=${encodeURIComponent(id)}`;
  const ytChannelUrl = (id) => id ? `https://www.youtube.com/channel/${encodeURIComponent(id)}` : 'https://www.youtube.com';
  const appChannelUrl = (id) => `#/channel/${encodeURIComponent(id || '')}`;
  const CHANNEL_ID_RE = /^UC[A-Za-z0-9_-]{22}$/;
  const thumbFor = (v) => v.thumbnail || `https://i.ytimg.com/vi/${encodeURIComponent(v.videoId)}/hqdefault.jpg`;
  // ISO 8601 duration (PT#H#M#S) -> seconds
  function durationSec(iso) {
    const m = /^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/.exec(iso || '');
    if (!m) return 0;
    return (+m[1] || 0) * 86400 + (+m[2] || 0) * 3600 + (+m[3] || 0) * 60 + (+m[4] || 0);
  }
  // Shorts are vertical clips up to 3 minutes; keep them out of the long-form grid.
  const isShortVideo = (v) => { const s = durationSec(v.duration); return s > 0 && s <= 180; };

  // Payload accepted by the backend VideoPayload model
  function toPayload(v, kind) {
    return {
      videoId: v.videoId,
      title: decodeEntities(v.title || 'Видео').slice(0, 300),
      description: (v.description || '').slice(0, 1000),
      channelTitle: decodeEntities(v.channelTitle || 'Канал YouTube').slice(0, 200),
      channelId: String(v.channelId || '').slice(0, 30),
      categoryId: String(v.categoryId || '').slice(0, 3),
      publishedAt: (v.publishedAt || '').slice(0, 40),
      thumbnail: (v.thumbnail || '').slice(0, 1000),
      kind: kind || (v.kind === 'shorts' ? 'shorts' : 'videos'),
      duration: String(v.duration || '').slice(0, 20),
    };
  }

  // ---------------------------------------------------------------- Data enrichment (real YouTube data)
  async function enrichVideos(items) {
    const missing = items.filter((v) => v.videoId && v.viewCount === undefined && !videoCache.has(v.videoId)).map((v) => v.videoId);
    for (let i = 0; i < missing.length; i += 50) {
      try {
        const data = await api(`/api/videos?ids=${missing.slice(i, i + 50).join(',')}`);
        (data.items || []).forEach((d) => videoCache.set(d.videoId, d));
      } catch (_) { break; }
    }
    return items.map((v) => {
      const d = videoCache.get(v.videoId);
      if (!d) return v;
      return { ...d, ...v, viewCount: d.viewCount, likeCount: d.likeCount, commentCount: d.commentCount,
        duration: d.duration, channelId: v.channelId || d.channelId, categoryId: v.categoryId || d.categoryId,
        description: d.description || v.description, liveBroadcastContent: d.liveBroadcastContent };
    });
  }
  async function loadChannels(ids) {
    const need = [...new Set(ids.filter((id) => id && !channelCache.has(id)))];
    for (let i = 0; i < need.length; i += 50) {
      const chunk = need.slice(i, i + 50);
      chunk.forEach((id) => channelCache.set(id, null));
      try {
        const data = await api(`/api/channels?ids=${chunk.join(',')}`);
        (data.items || []).forEach((c) => channelCache.set(c.channelId, c));
      } catch (_) { chunk.forEach((id) => channelCache.delete(id)); }
    }
    paintAvatars();
  }
  function avatarHtml(channelId, name, cls = '') {
    const c = channelId ? channelCache.get(channelId) : null;
    const letter = esc((decodeEntities(name || '?').trim()[0] || '?'));
    if (c?.thumbnail) return `<span class="avatar ${cls}" data-ch="${esc(channelId)}"><img src="${esc(c.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer"></span>`;
    return `<span class="avatar lettered ${cls}" data-ch="${esc(channelId || '')}" data-letter="${letter}">${letter}</span>`;
  }
  function paintAvatars() {
    qsa('.avatar[data-ch]').forEach((node) => {
      const c = channelCache.get(node.dataset.ch);
      if (c?.thumbnail && !node.querySelector('img')) {
        node.classList.remove('lettered');
        node.innerHTML = `<img src="${esc(c.thumbnail)}" alt="" loading="lazy" referrerpolicy="no-referrer">`;
      }
    });
  }

  // ---------------------------------------------------------------- Renderers
  // ---- Continue watching (like YouTube): remember the position of long videos
  const RESUME_KEY = 'vh-resume';
  let resumeMap = {};
  try { resumeMap = JSON.parse(localStorage.getItem(RESUME_KEY) || '{}') || {}; } catch (_) { resumeMap = {}; }
  function saveResume(videoId, t, d) {
    if (!videoId || !d || d < 120) return;
    if (t < 15 || t > d - 20) delete resumeMap[videoId];
    else resumeMap[videoId] = { t: Math.round(t), d: Math.round(d), at: Date.now() };
    const keys = Object.keys(resumeMap);
    if (keys.length > 300) keys.sort((a, b) => resumeMap[a].at - resumeMap[b].at).slice(0, keys.length - 300).forEach((k) => delete resumeMap[k]);
    try { localStorage.setItem(RESUME_KEY, JSON.stringify(resumeMap)); } catch (_) {}
  }
  function resumeBar(v) {
    const r = resumeMap[v.videoId];
    return r && r.d ? `<span class="resume-bar"><i style="width:${Math.min(100, Math.max(3, (r.t / r.d) * 100)).toFixed(1)}%"></i></span>` : '';
  }
  function durationBadge(v) {
    if (v.liveBroadcastContent === 'live') return '<span class="duration live">В ЭФИРЕ</span>';
    const d = isoDuration(v.duration);
    return d ? `<span class="duration">${d}</span>` : '';
  }
  function metaLines(v, { channel = true } = {}) {
    const parts = [viewsText(v.viewCount), timeAgo(v.publishedAt)].filter(Boolean).join(' · ');
    return `${channel ? `<span class="line"><a class="channel-inline-link" href="${appChannelUrl(v.channelId)}">${esc(decodeEntities(v.channelTitle || ''))}</a></span>` : ''}${parts ? `<span class="line">${parts}</span>` : ''}`;
  }
  function cardHtml(v) {
    return `<article class="card" data-vid="${esc(v.videoId)}" tabindex="0">
      <div class="thumb"><img src="${esc(thumbFor(v))}" alt="" loading="lazy">${durationBadge(v)}${resumeBar(v)}</div>
      <div class="card-body">
        <a class="channel-avatar-link" href="${appChannelUrl(v.channelId)}" aria-label="Открыть канал ${esc(decodeEntities(v.channelTitle || ''))}">${avatarHtml(v.channelId, v.channelTitle)}</a>
        <div class="card-copy"><h3 class="card-title" title="${esc(decodeEntities(v.title))}">${esc(decodeEntities(v.title))}</h3><div class="card-meta">${metaLines(v)}</div></div>
        <button class="icon-btn card-menu-btn" data-menu="${esc(v.videoId)}" aria-label="Действия">${icon('more')}</button>
      </div></article>`;
  }
  function rowHtml(v) {
    return `<article class="row" data-vid="${esc(v.videoId)}" tabindex="0">
      <div class="thumb"><img src="${esc(thumbFor(v))}" alt="" loading="lazy">${durationBadge(v)}${resumeBar(v)}</div>
      <div class="card-copy">
        <h3 class="card-title">${esc(decodeEntities(v.title))}</h3>
        <div class="card-meta">${[viewsText(v.viewCount), timeAgo(v.publishedAt)].filter(Boolean).join(' · ')}</div>
        <a class="row-channel channel-inline-link" href="${appChannelUrl(v.channelId)}">${avatarHtml(v.channelId, v.channelTitle)}<span>${esc(decodeEntities(v.channelTitle || ''))}</span></a>
        <div class="row-desc">${esc(decodeEntities(v.description || ''))}</div>
      </div>
      <button class="icon-btn card-menu-btn" data-menu="${esc(v.videoId)}" aria-label="Действия">${icon('more')}</button>
    </article>`;
  }
  function recoHtml(v) {
    return `<article class="reco-item" data-vid="${esc(v.videoId)}" tabindex="0">
      <div class="thumb"><img src="${esc(thumbFor(v))}" alt="" loading="lazy">${durationBadge(v)}${resumeBar(v)}</div>
      <div class="card-copy" style="padding-right:28px"><h3 class="card-title">${esc(decodeEntities(v.title))}</h3><div class="card-meta">${metaLines(v)}</div></div>
      <button class="icon-btn card-menu-btn" data-menu="${esc(v.videoId)}" aria-label="Действия">${icon('more')}</button>
    </article>`;
  }
  const skeletonCards = (n) => Array.from({ length: n }, () => `<div class="card"><div class="sk sk-thumb"></div><div class="card-body"><div class="sk sk-circle"></div><div class="card-copy"><div class="sk sk-line w90"></div><div class="sk sk-line w60"></div></div></div></div>`).join('');
  const skeletonRows = (n) => Array.from({ length: n }, () => `<div class="row"><div class="sk sk-thumb" style="width:min(360px,100%)"></div><div class="card-copy" style="flex:1"><div class="sk sk-line w90"></div><div class="sk sk-line w60"></div></div></div>`).join('');
  const emptyHtml = (ic, title, text = '', action = '') => `<div class="empty">${icon(ic)}<b>${esc(title)}</b>${text ? `<span>${esc(text)}</span>` : ''}${action}</div>`;

  // Registry: data-vid → video object (for clicks, menus)
  const registry = new Map();
  function register(items) { items.forEach((v) => v?.videoId && registry.set(v.videoId, { ...(registry.get(v.videoId) || {}), ...v })); }

  // Delegated click handling for any video tile
  document.addEventListener('click', (e) => {
    const menuBtn = e.target.closest('[data-menu]');
    if (menuBtn) { e.preventDefault(); e.stopPropagation(); openCardMenu(menuBtn.dataset.menu, menuBtn); return; }
    const tile = e.target.closest('[data-vid]');
    if (tile && !e.target.closest('a')) {
      const v = registry.get(tile.dataset.vid);
      if (v) openVideo(v);
    }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target.matches?.('[data-vid]')) e.target.click();
  });

  function openVideo(v) {
    register([v]);
    if (v.kind === 'shorts' && state.route?.name !== 'shorts') { location.hash = `#/shorts/${v.videoId}`; return; }
    location.hash = `#/watch?v=${encodeURIComponent(v.videoId)}`;
  }

  // ---------------------------------------------------------------- Card menu
  function menuItems(v) {
    const later = state.laterIds.has(v.videoId), fav = state.favoriteIds.has(v.videoId);
    return [
      ['later', 'clock', later ? 'Убрать из «Смотреть позже»' : 'Смотреть позже'],
      ['fav', 'star', fav ? 'Убрать из избранного' : 'Добавить в избранное'],
      ['share', 'share', 'Поделиться'],
      ['queue', 'playlist', 'Воспроизвести следующим'],
      ['not-interested', 'close', 'Не интересно'],
      ...(v.channelId ? [['channel-not-interested', 'close', 'Не рекомендовать канал']] : []),
      ['yt', 'external', 'Открыть на YouTube'],
    ];
  }
  function openCardMenu(videoId, anchor) {
    const v = registry.get(videoId);
    if (!v) return;
    const html = menuItems(v).map(([act, ic, label]) => `<button class="menu-item" data-act="${act}">${icon(ic)}${esc(label)}</button>`).join('');
    const run = async (act) => {
      closeCardMenu(); closeSheet();
      if (act === 'later') await toggleLater(v);
      if (act === 'fav') await toggleFavorite(v);
      if (act === 'queue') window.VH?.queueAdd?.(v);
      if (act === 'share') shareVideo(v);
      if (act === 'not-interested') {
        try {
          await api('/api/events', { method: 'POST', body: JSON.stringify({ eventType: 'not_interested', video: toPayload(v) }) });
          qsa('[data-vid]').find((node) => node.dataset.vid === v.videoId)?.remove();
          toast('Понял. Будем реже рекомендовать похожие видео.');
        } catch (err) { toast(err.message); }
      }
      if (act === 'channel-not-interested') {
        try {
          await api('/api/events', { method: 'POST', body: JSON.stringify({ eventType: 'channel_not_interested', video: toPayload(v) }) });
          qsa('[data-vid]').filter((node) => registry.get(node.dataset.vid)?.channelId === v.channelId).forEach((node) => node.remove());
          toast('Этот канал больше не будет попадать в рекомендации.');
        } catch (err) { toast(err.message); }
      }
      if (act === 'yt') window.open(v.kind === 'shorts' ? `https://www.youtube.com/shorts/${encodeURIComponent(v.videoId)}` : ytWatchUrl(v.videoId), '_blank', 'noopener');
      if ((act === 'not-interested' || act === 'channel-not-interested') && state.route?.name === 'shorts') scrollToShort(state.shorts.active + 1);
    };
    if (mqMobile.matches) {
      openSheet(decodeEntities(v.title), html);
      qsa('[data-act]', $('sheetBody')).forEach((b) => b.addEventListener('click', () => run(b.dataset.act)));
      return;
    }
    const menu = $('cardMenu');
    menu.innerHTML = html;
    menu.classList.remove('hidden');
    const r = anchor.getBoundingClientRect();
    const w = menu.offsetWidth, h = menu.offsetHeight;
    menu.style.left = `${Math.max(8, Math.min(r.right - w, innerWidth - w - 8))}px`;
    menu.style.top = `${r.bottom + h + 8 > innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4}px`;
    qsa('[data-act]', menu).forEach((b) => b.addEventListener('click', () => run(b.dataset.act)));
  }
  function closeCardMenu() { $('cardMenu').classList.add('hidden'); }

  // ---------------------------------------------------------------- Library actions
  async function toggleFavorite(v) {
    try {
      if (state.favoriteIds.has(v.videoId)) {
        await api(`/api/favorites/${encodeURIComponent(v.videoId)}`, { method: 'DELETE' });
        state.favoriteIds.delete(v.videoId); toast('Удалено из избранного');
      } else {
        await api('/api/favorites', { method: 'POST', body: JSON.stringify(toPayload(v)) });
        state.favoriteIds.add(v.videoId); toast('Добавлено в избранное');
      }
      syncWatchButtons(); syncShortsRail();
      if (state.route?.name === 'feed' && state.feed.kind === 'favorites') renderFeed('favorites');
    } catch (err) { toast(err.message); }
  }
  async function toggleLater(v) {
    try {
      if (state.laterIds.has(v.videoId)) {
        await api(`/api/watch-later/${encodeURIComponent(v.videoId)}`, { method: 'DELETE' });
        state.laterIds.delete(v.videoId); toast('Удалено из «Смотреть позже»');
      } else {
        await api('/api/watch-later', { method: 'POST', body: JSON.stringify(toPayload(v)) });
        state.laterIds.add(v.videoId); toast('Сохранено в «Смотреть позже»');
      }
      syncWatchButtons();
      if (state.route?.name === 'feed' && state.feed.kind === 'watch-later') renderFeed('watch-later');
    } catch (err) { toast(err.message); }
  }
  async function shareVideo(v) {
    const url = v.kind === 'shorts' ? `https://www.youtube.com/shorts/${v.videoId}` : ytWatchUrl(v.videoId);
    const title = decodeEntities(v.title || 'Видео');
    if (inTelegram && tg.openTelegramLink) {
      try { tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(title)}`); return; } catch (_) {}
    }
    if (navigator.share) { try { await navigator.share({ title, url }); return; } catch (e) { if (e.name === 'AbortError') return; } }
    try { await navigator.clipboard.writeText(url); toast('Ссылка скопирована'); }
    catch (_) { window.prompt('Скопируй ссылку', url); }
  }

  // ---------------------------------------------------------------- Bottom sheet
  function openSheet(title, html, { side = false } = {}) {
    $('sheetTitle').textContent = title;
    $('sheetBody').innerHTML = html;
    $('sheetWrap').classList.toggle('side', side);
    $('sheetWrap').classList.remove('hidden');
    $('sheetWrap').setAttribute('aria-hidden', 'false');
  }
  function closeSheet() { $('sheetWrap').classList.add('hidden'); $('sheetWrap').setAttribute('aria-hidden', 'true'); }
  $('sheetClose').addEventListener('click', closeSheet);
  $('sheetWrap').addEventListener('click', (e) => { if (e.target === $('sheetWrap')) closeSheet(); });

  // ---------------------------------------------------------------- Theme
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('videohub-theme', theme); } catch (_) {}
    const bg = theme === 'light' ? '#ffffff' : '#0f0f11';
    applySafeAreas();
    document.querySelector('meta[name="theme-color"]').setAttribute('content', bg);
    $('menuThemeLabel').textContent = `Тема: ${theme === 'light' ? 'светлая' : 'тёмная'}`;
    if (tg) { try { tg.setHeaderColor(bg); tg.setBackgroundColor(bg); tg.setBottomBarColor?.(bg); } catch (_) {} }
  }
  const toggleTheme = () => applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
  $('themeToggle').addEventListener('click', toggleTheme);
  $('menuTheme').addEventListener('click', toggleTheme);
  $('menuFullscreen').addEventListener('click', () => {
    $('accountPopover').classList.add('hidden');
    if (tg) localStorage.setItem('videohub-fullscreen', tg.isFullscreen ? 'off' : 'on');
    toggleFullscreen();
  });
  if (!localStorage.getItem('videohub-theme') && tg?.colorScheme) applyTheme(tg.colorScheme);
  else applyTheme(document.documentElement.dataset.theme || 'dark');

  // ---------------------------------------------------------------- Popovers
  function togglePopover(id, force) {
    ['notifPopover', 'accountPopover'].forEach((p) => { if (p !== id) $(p).classList.add('hidden'); });
    const node = $(id); const show = force ?? node.classList.contains('hidden');
    node.classList.toggle('hidden', !show);
  }
  $('notifButton').addEventListener('click', (e) => { e.stopPropagation(); renderNotifications(); togglePopover('notifPopover'); $('notifDot').classList.add('hidden'); });
  $('avatarButton').addEventListener('click', (e) => { e.stopPropagation(); togglePopover('accountPopover'); });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.popover') && !e.target.closest('#notifButton') && !e.target.closest('#avatarButton')) {
      $('notifPopover').classList.add('hidden'); $('accountPopover').classList.add('hidden');
    }
    if (!e.target.closest('#cardMenu') && !e.target.closest('[data-menu]')) closeCardMenu();
  });
  qsa('#accountPopover a').forEach((a) => a.addEventListener('click', () => $('accountPopover').classList.add('hidden')));
  window.addEventListener('scroll', closeCardMenu, { passive: true });

  function renderNotifications() {
    const list = [];
    if (state.status) {
      list.push({ ic: 'search', title: state.status.ready ? 'Поиск YouTube подключён' : 'Поиск не настроен', text: state.status.ready ? `${state.status.requestsPerUser} API-запросов в сутки на аккаунт; поиск: ${state.status.projectSearchLimit} вызовов/сутки на весь проект Google` : state.status.message });
    }
    if (!state.account) list.push({ ic: 'user', title: 'Войди в VideoHub', text: 'Синхронизируй историю, избранное и заметки между устройствами', href: '#/account' });
    else if (!state.googleConnected) list.push({ ic: 'subs', title: 'Подключи Google / YouTube', text: 'Чтобы видеть подписки, плейлисты и понравившиеся видео', href: '#/account' });
    $('notifList').innerHTML = list.length ? list.map((n) => `<${n.href ? `a href="${n.href}"` : 'div'} class="notif">${icon(n.ic)}<div><b>${esc(n.title)}</b><small>${esc(n.text)}</small></div></${n.href ? 'a' : 'div'}>`).join('')
      : '<div class="notif-empty">Новых уведомлений нет</div>';
    qsa('#notifList a').forEach((a) => a.addEventListener('click', () => $('notifPopover').classList.add('hidden')));
  }

  // ---------------------------------------------------------------- Sidebar behaviour
  function sidebarMode() {
    document.body.classList.toggle('side-auto-mini', mqTablet.matches);
    document.body.classList.toggle('side-mini', !mqTablet.matches && !mqMobile.matches && localStorage.getItem('videohub-side') === 'mini');
  }
  function closeDrawer() { document.body.classList.remove('side-drawer'); $('scrim').classList.add('hidden'); }
  $('sidebarToggle').addEventListener('click', () => {
    const drawerMode = mqMobile.matches || mqTablet.matches || document.body.classList.contains('route-watch');
    if (drawerMode) {
      const open = !document.body.classList.contains('side-drawer');
      document.body.classList.toggle('side-drawer', open);
      $('scrim').classList.toggle('hidden', !open);
    } else {
      localStorage.setItem('videohub-side', localStorage.getItem('videohub-side') === 'mini' ? 'full' : 'mini');
      sidebarMode();
    }
  });
  $('scrim').addEventListener('click', closeDrawer);
  qsa('.sidebar a').forEach((a) => a.addEventListener('click', closeDrawer));
  mqTablet.addEventListener('change', sidebarMode); mqMobile.addEventListener('change', sidebarMode);
  sidebarMode();

  // ---------------------------------------------------------------- Search bar
  const searchInput = $('searchInput');
  searchInput.addEventListener('input', () => $('searchClear').classList.toggle('hidden', !searchInput.value));
  $('searchClear').addEventListener('click', () => { searchInput.value = ''; $('searchClear').classList.add('hidden'); searchInput.focus(); });
  // A pasted YouTube link opens the video / Short / channel / playlist directly.
  function parseYouTubeLink(text) {
    let u; try { u = new URL(text.trim()); } catch (_) { return null; }
    if (!/(^|\.)(youtube\.com|youtu\.be)$/.test(u.hostname)) return null;
    const id = (x) => (/^[A-Za-z0-9_-]{11}$/.test(x || '') ? x : null);
    if (u.hostname.endsWith('youtu.be')) { const v = id(u.pathname.slice(1)); return v ? `#/watch?v=${v}` : null; }
    const parts = u.pathname.split('/').filter(Boolean);
    if (parts[0] === 'shorts' && id(parts[1])) return `#/shorts/${parts[1]}`;
    if (parts[0] === 'live' && id(parts[1])) return `#/watch?v=${parts[1]}`;
    if (u.searchParams.get('v') && id(u.searchParams.get('v'))) return `#/watch?v=${u.searchParams.get('v')}`;
    if (u.searchParams.get('list')) return `#/playlist?list=${encodeURIComponent(u.searchParams.get('list'))}&title=${encodeURIComponent('Плейлист')}`;
    if (parts[0] === 'channel' && /^UC[\w-]{22}$/.test(parts[1] || '')) return `#/channel/${parts[1]}`;
    return null;
  }

  // Search history suggestions (stored only on this device), like YouTube's dropdown.
  const SEARCH_HIST_KEY = 'vh-search-history';
  const suggestEl = document.createElement('div');
  suggestEl.className = 'search-suggest hidden'; suggestEl.setAttribute('role', 'listbox');
  $('searchForm').appendChild(suggestEl);
  const readSearchHistory = () => { try { return JSON.parse(localStorage.getItem(SEARCH_HIST_KEY) || '[]'); } catch (_) { return []; } };
  function pushSearchHistory(q) {
    const list = readSearchHistory().filter((x) => x.toLowerCase() !== q.toLowerCase());
    list.unshift(q); try { localStorage.setItem(SEARCH_HIST_KEY, JSON.stringify(list.slice(0, 20))); } catch (_) {}
  }
  let remoteSuggest = { q: '', items: [] }, suggestTimer = null;
  function renderSuggest() {
    const q = searchInput.value.trim().toLowerCase();
    const hist = readSearchHistory().filter((x) => !q || x.toLowerCase().includes(q)).slice(0, q ? 4 : 8);
    const remote = q && remoteSuggest.q === q ? remoteSuggest.items.filter((x) => !hist.some((h) => h.toLowerCase() === x.toLowerCase())).slice(0, 8) : [];
    if (q && remoteSuggest.q !== q) {
      clearTimeout(suggestTimer);
      suggestTimer = setTimeout(async () => {
        try { const d = await api(`/api/suggest?q=${encodeURIComponent(q)}`); remoteSuggest = { q, items: d.items || [] }; if (searchInput.value.trim().toLowerCase() === q) renderSuggest(); } catch (_) {}
      }, 180);
    }
    if ((!hist.length && !remote.length) || document.activeElement !== searchInput) { suggestEl.classList.add('hidden'); return; }
    suggestEl.innerHTML = hist.map((x) => `<button type="button" data-q="${esc(x)}">${icon('history')}<span>${esc(x)}</span><span class="del" data-del="${esc(x)}" title="Удалить">×</span></button>`).join('')
      + remote.map((x) => `<button type="button" data-q="${esc(x)}">${icon('search')}<span>${esc(x)}</span><span class="fill" data-fill="${esc(x)}" title="Подставить">↖</span></button>`).join('');
    suggestEl.classList.remove('hidden');
  }
  searchInput.addEventListener('focus', renderSuggest);
  searchInput.addEventListener('input', renderSuggest);
  searchInput.addEventListener('blur', () => setTimeout(() => suggestEl.classList.add('hidden'), 180));
  suggestEl.addEventListener('mousedown', (e) => e.preventDefault());
  suggestEl.addEventListener('click', (e) => {
    const del = e.target.closest('[data-del]');
    if (del) {
      const list = readSearchHistory().filter((x) => x !== del.dataset.del);
      localStorage.setItem(SEARCH_HIST_KEY, JSON.stringify(list)); renderSuggest(); return;
    }
    const fill = e.target.closest('[data-fill]');
    if (fill) { searchInput.value = fill.dataset.fill + ' '; searchInput.focus(); renderSuggest(); return; }
    const b = e.target.closest('[data-q]'); if (!b) return;
    searchInput.value = b.dataset.q; suggestEl.classList.add('hidden');
    $('searchForm').requestSubmit();
  });
  $('searchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const q = searchInput.value.trim();
    if (q.length < 2) { toast('Введи хотя бы 2 символа'); return; }
    pushSearchHistory(q); suggestEl.classList.add('hidden');
    const link = parseYouTubeLink(q);
    if (link) { searchInput.blur(); document.body.classList.remove('search-active'); location.hash = link; return; }
    searchInput.blur();
    document.body.classList.remove('search-active');
    location.hash = `#/results?q=${encodeURIComponent(q)}`;
  });
  $('searchOpen').addEventListener('click', () => { document.body.classList.add('search-active'); setTimeout(() => searchInput.focus(), 30); });
  $('searchBack').addEventListener('click', () => document.body.classList.remove('search-active'));
  document.addEventListener('keydown', (e) => {
    if (e.key === '/' && !e.target.closest('input, textarea')) { e.preventDefault(); if (mqMobile.matches) document.body.classList.add('search-active'); searchInput.focus(); }
    if (e.key === 'Escape') { closeSheet(); closeCardMenu(); closeDrawer(); stopVoice(); document.body.classList.remove('search-active'); }
  });

  // Voice search (Web Speech API, where the browser supports it)
  let recognition = null;
  function stopVoice() { try { recognition?.abort(); } catch (_) {} $('voiceOverlay').classList.add('hidden'); }
  $('micButton').addEventListener('click', () => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) { toast('Голосовой поиск не поддерживается этим браузером'); return; }
    recognition = new SR();
    recognition.lang = 'ru-RU'; recognition.interimResults = true; recognition.maxAlternatives = 1;
    $('voiceText').textContent = 'Говорите…';
    $('voiceOverlay').classList.remove('hidden');
    let finalText = '';
    recognition.onresult = (ev) => {
      const text = Array.from(ev.results).map((r) => r[0].transcript).join('');
      $('voiceText').textContent = text;
      if (ev.results[ev.results.length - 1].isFinal) finalText = text;
    };
    recognition.onerror = (ev) => { $('voiceText').textContent = ev.error === 'not-allowed' ? 'Нет доступа к микрофону' : 'Не удалось распознать речь'; setTimeout(stopVoice, 1400); };
    recognition.onend = () => {
      if (finalText.trim().length >= 2) {
        searchInput.value = finalText.trim(); $('voiceOverlay').classList.add('hidden');
        location.hash = `#/results?q=${encodeURIComponent(finalText.trim())}`;
      } else if (!$('voiceOverlay').classList.contains('hidden')) setTimeout(stopVoice, 900);
    };
    try { recognition.start(); } catch (_) { stopVoice(); }
  });
  $('voiceClose').addEventListener('click', stopVoice);

  // ---------------------------------------------------------------- Infinite scroll
  function observeSentinel(id, cb) {
    const io = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) cb(); }, { rootMargin: '800px' });
    io.observe($(id));
  }

  // ---------------------------------------------------------------- Home
  qsa('#chips .chip').forEach((chip) => chip.addEventListener('click', () => {
    qsa('#chips .chip').forEach((c) => c.classList.toggle('active', c === chip));
    chip.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' });
    loadHome(chip.dataset.cat, chip.dataset.q || '');
  }));

  // Horizontal Shorts shelf at the top of Home; keeps clips out of the long-form grid.
  function shelfShortHtml(v) {
    return `<a class="shelf-short" href="#/shorts/${esc(v.videoId)}"><span class="shelf-thumb"><img src="${esc(thumbFor(v))}" alt="" loading="lazy" referrerpolicy="no-referrer"></span><span class="shelf-title">${esc(decodeEntities(v.title || ''))}</span><small>${esc(viewsText(v.viewCount))}</small></a>`;
  }
  function renderHomeShorts(list, append) {
    const shelf = $('homeShorts');
    if (!append) shelf.innerHTML = '<div class="shelf-head"><h2>Shorts</h2></div><div class="shelf-row"></div>';
    // Only real Shorts: up to 60 s, or explicitly tagged #shorts (trailers of 2-3 min are not Shorts).
    list = (list || []).filter((v) => { const d = durationSec(v.duration); return (d > 0 && d <= 60) || (d <= 180 && /#shorts?\b/i.test(`${v.title} ${v.description || ''}`)); });
    if (localStorage.getItem('vh-hide-home-shorts') === '1') list = [];
    if (!list.length) { if (!append) shelf.classList.add('hidden'); return; }
    register(list);
    shelf.classList.remove('hidden');
    shelf.querySelector('.shelf-row').insertAdjacentHTML('beforeend', list.map(shelfShortHtml).join(''));
  }

  async function loadHome(cat = '', fallbackQ = '', append = false) {
    const h = state.home;
    if (h.loading) { if (!append) h.reloadAfter = true; return; }
    if (!append) {
      const personalized = !!state.account;
      Object.assign(h, { cat, q: fallbackQ, token: null, mode: personalized ? 'recommendations' : 'trending', items: [] });
      $('homeGrid').innerHTML = skeletonCards(12);
      $('homeShorts').classList.add('hidden'); $('homeShorts').innerHTML = '';
      $('homeNote').classList.add('hidden');
      window.scrollTo({ top: 0 });
    } else if (!h.token) return;
    h.loading = true;
    const reqCat = h.cat;
    try {
      let data;
      if (h.mode === 'recommendations') {
        const params = new URLSearchParams();
        if (h.q) params.set('topic', h.q);
        if (append && h.token) params.set('pageToken', h.token);
        data = await api(`/api/recommendations?${params.toString()}`);
        data.items = await enrichVideos(data.items || []);
      } else if (h.mode === 'trending') {
        data = await api(`/api/trending?${h.cat ? `category=${h.cat}&` : ''}${append ? `pageToken=${encodeURIComponent(h.token)}` : ''}`);
        if (!append && data.unavailable && h.q) {
          h.mode = 'search';
          $('homeNote').textContent = 'Для этой категории нет отдельной подборки. Показываем видео по теме.';
          $('homeNote').classList.remove('hidden');
        }
      }
      if (h.mode === 'search') {
        data = await api(`/api/search?q=${encodeURIComponent(h.q)}&kind=videos${append ? `&pageToken=${encodeURIComponent(h.token)}` : ''}`);
        data.items = await enrichVideos(data.items || []);
      }
      if (reqCat !== h.cat) return;
      const incoming = data.items || [];
      register(incoming);
      const shortItems = incoming.filter(isShortVideo).map((v) => ({ ...v, kind: 'shorts' }));
      const items = incoming.filter((v) => !isShortVideo(v));
      renderHomeShorts(shortItems, append);
      h.items = append ? h.items.concat(items) : items;
      state.lastFeed = h.items;
      if (!append) $('homeGrid').innerHTML = '';
      if (!h.items.length && $('homeShorts').classList.contains('hidden')) {
        $('homeGrid').innerHTML = emptyHtml('home', 'Здесь пока пусто', 'Попробуй другую тему или воспользуйся поиском.');
      } else if (items.length) $('homeGrid').insertAdjacentHTML('beforeend', items.map(cardHtml).join(''));
      h.token = data.nextPageToken || null;
      loadChannels(incoming.map((v) => v.channelId));
    } catch (err) {
      if (!append) $('homeGrid').innerHTML = emptyHtml('home', 'Не удалось загрузить видео', err.message, '<button class="btn btn-tonal" onclick="location.reload()">Повторить</button>');
      else toast(err.message);
    } finally {
      h.loading = false;
      if (h.reloadAfter && state.route?.name === 'home') {
        h.reloadAfter = false;
        loadHome(h.cat, h.q, false);
      }
    }
  }
  observeSentinel('homeSentinel', () => { if (state.route?.name === 'home' && state.home.items.length) loadHome(state.home.cat, state.home.q, true); });

  // ---------------------------------------------------------------- Search results
  function searchQueryString(q, pageToken) {
    const f = state.results.filters;
    const p = new URLSearchParams({ q, kind: 'videos', order: f.order, published: f.published, live: f.live, duration: f.duration });
    if (state.results.channel) p.set('channelId', state.results.channel);
    if (pageToken) p.set('pageToken', pageToken);
    return p.toString();
  }
  // Filter bar: changing any control re-runs the current query from the first page.
  document.querySelectorAll('#resultFilters select').forEach((sel) => sel.addEventListener('change', () => {
    state.results.filters[sel.dataset.filter] = sel.value;
    if (state.results.q) runSearch(state.results.q);
  }));
  let searchSeq = 0;
  async function runSearch(q, append = false) {
    const r = state.results;
    // A new query must never be dropped because the previous one is still loading
    // (that was the "search sometimes does nothing" bug). Only paging waits.
    if (append && r.loading) return;
    const seq = ++searchSeq;
    if (!append) {
      Object.assign(r, { q, token: null, items: [] });
      $('resultsTitle').textContent = state.results.channel ? `«${q}» в канале` : `Результаты: «${q}»`;
      $('resultCount').textContent = '';
      $('resultsList').innerHTML = skeletonRows(6);
      searchInput.value = q; $('searchClear').classList.remove('hidden');
    } else if (!r.token) return;
    r.loading = true;
    try {
      const data = await api(`/api/search?${searchQueryString(q, append ? r.token : '')}`);
      if (seq !== searchSeq || q !== r.q) return;
      if (data.notice) toast(data.notice);
      const items = await enrichVideos(data.items || []);
      if (seq !== searchSeq) return;
      register(items);
      r.items = append ? r.items.concat(items) : items;
      state.lastFeed = r.items;
      if (!append) $('resultsList').innerHTML = '';
      if (!r.items.length) $('resultsList').innerHTML = emptyHtml('search', 'Ничего не найдено', 'Попробуй другие ключевые слова.');
      else $('resultsList').insertAdjacentHTML('beforeend', items.map(rowHtml).join(''));
      r.token = data.nextPageToken || null;
      $('resultCount').textContent = r.items.length ? `${r.items.length} ${plural(r.items.length, 'видео', 'видео', 'видео')}${data.cached ? ' · из кэша' : ''}` : '';
      loadChannels(items.map((v) => v.channelId));
      if (typeof data.remainingAppSearches === 'number' && data.remainingAppSearches <= 10) toast(`Осталось поисковых запросов на сутки: ${data.remainingAppSearches}`);
    } catch (err) {
      if (seq !== searchSeq) return;
      if (!append) $('resultsList').innerHTML = emptyHtml('search', 'Не получилось выполнить поиск', err.message, '<button class="btn btn-tonal" id="searchRetry">Повторить</button>');
      else toast(err.message);
      $('searchRetry')?.addEventListener('click', () => runSearch(q));
    } finally { if (seq === searchSeq) r.loading = false; }
  }
  observeSentinel('resultsSentinel', () => { if (state.route?.name === 'results' && state.results.items.length) runSearch(state.results.q, true); });

  // ---------------------------------------------------------------- YouTube IFrame Player API
  let ytReady = null;
  function loadYT() {
    if (ytReady) return ytReady;
    ytReady = new Promise((resolve, reject) => {
      if (window.YT?.Player) { resolve(window.YT); return; }
      const prev = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => { prev?.(); resolve(window.YT); };
      const s = document.createElement('script');
      s.src = 'https://www.youtube.com/iframe_api'; s.async = true;
      s.onerror = () => { ytReady = null; reject(new Error('YouTube IFrame API недоступен')); };
      document.head.appendChild(s);
    });
    return ytReady;
  }
  const playerVars = { playsinline: 1, rel: 0, origin: location.origin, hl: 'ru',
    ...(localStorage.getItem('vh-cc') === '1' ? { cc_load_policy: 1, cc_lang_pref: localStorage.getItem('vh-cc-lang') || 'ru' } : {}) };
  let mainPlayer = null;
  let playbackTimer = null;
  let playbackVideoId = null;
  let playbackItem = null;
  let playbackLastPosition = null;
  let playbackPendingSeconds = 0;
  let playbackTotalSeconds = 0;
  let playbackLastSentAt = 0;

  function recordVideoEvent(eventType, video, watchSeconds = 0, durationSeconds = 0) {
    if (!video?.videoId) return Promise.resolve();
    return api('/api/events', {
      method: 'POST',
      body: JSON.stringify({ eventType, video: toPayload(video), watchSeconds, durationSeconds }),
    }).catch(() => {});
  }

  function flushWatchProgress() {
    if (!playbackItem || playbackPendingSeconds < 1) return;
    const delta = playbackPendingSeconds;
    playbackPendingSeconds = 0;
    playbackLastSentAt = Date.now();
    const duration = Number(mainPlayer?.getDuration?.() || 0);
    recordVideoEvent('watch_progress', playbackItem, delta, duration);
  }

  function stopWatchTracking() {
    if (playbackTimer) clearInterval(playbackTimer);
    playbackTimer = null;
    flushWatchProgress();
    playbackLastPosition = null;
  }

  function onMainPlayerStateChange(event) {
    const YT = window.YT;
    if (!YT || !playbackItem) return;
    if (event.data === YT.PlayerState.PLAYING) {
      if (playbackTimer) return;
      try { playbackLastPosition = Number(mainPlayer.getCurrentTime?.() || 0); } catch (_) { playbackLastPosition = null; }
      playbackTimer = setInterval(() => {
        if (!mainPlayer || mainPlayer.getPlayerState?.() !== YT.PlayerState.PLAYING) return;
        let position = 0;
        try { position = Number(mainPlayer.getCurrentTime?.() || 0); } catch (_) { return; }
        if (playbackLastPosition !== null) {
          const delta = position - playbackLastPosition;
          // Ignore seeks and timeline jumps; only count plausible real playback time.
          if (delta > 0 && delta <= 20) {
            playbackPendingSeconds += delta;
            playbackTotalSeconds += delta;
          }
        }
        playbackLastPosition = position;
        try { saveResume(playbackVideoId, position, Number(mainPlayer.getDuration?.() || 0)); } catch (_) {}
        if (Date.now() - playbackLastSentAt >= 15000) flushWatchProgress();
      }, 5000);
      return;
    }
    if ([YT.PlayerState.PAUSED, YT.PlayerState.ENDED, YT.PlayerState.CUED].includes(event.data)) {
      stopWatchTracking();
      if (event.data === YT.PlayerState.PAUSED) {
        try { saveResume(playbackVideoId, Number(mainPlayer.getCurrentTime?.() || 0), Number(mainPlayer.getDuration?.() || 0)); } catch (_) {}
      }
      if (event.data === YT.PlayerState.ENDED) {
        if (localStorage.getItem('vh-autoplay') !== '0' && state.route?.name === 'watch') {
          const endedId = playbackVideoId;
          toast('Следующее видео через 3 секунды…');
          setTimeout(() => {
            if (state.route?.name !== 'watch' || playbackVideoId !== endedId) return;
            const queued = window.VH?.queueNext?.();
            if (queued) { openVideo(queued); return; }
            const next = qsa('#recoList [data-vid]').find((n) => n.dataset.vid !== endedId && !resumeMap[n.dataset.vid]);
            next?.click();
          }, 3000);
        }
        delete resumeMap[playbackVideoId];
        try { localStorage.setItem(RESUME_KEY, JSON.stringify(resumeMap)); } catch (_) {}
        const duration = Number(mainPlayer?.getDuration?.() || 0);
        if (!duration || playbackTotalSeconds >= duration * 0.65) {
          recordVideoEvent('completed', playbackItem, 0, duration);
        }
      }
    }
  }

  function resetWatchTracking(video) {
    stopWatchTracking();
    playbackVideoId = video?.videoId || null;
    playbackItem = video || null;
    playbackLastPosition = null;
    playbackPendingSeconds = 0;
    playbackTotalSeconds = 0;
    playbackLastSentAt = Date.now();
  }

  async function playMain(videoId) {
    if (playbackVideoId !== videoId) {
      stopWatchTracking();
      playbackVideoId = videoId;
      playbackItem = registry.get(videoId) || videoCache.get(videoId) || { videoId };
      playbackPendingSeconds = 0;
      playbackTotalSeconds = 0;
      playbackLastPosition = null;
      playbackLastSentAt = Date.now();
    }
    const resume = resumeMap[videoId];
    const start = resume && resume.t > 15 ? resume.t : 0;
    if (start) toast(`Продолжаем с ${Math.floor(start / 60)}:${String(start % 60).padStart(2, '0')}`);
    try {
      const YT = await loadYT();
      if (mainPlayer?.loadVideoById && document.getElementById('ytPlayer')?.tagName === 'IFRAME') {
        mainPlayer.loadVideoById({ videoId, startSeconds: start });
        return;
      }
      mainPlayer = new YT.Player('ytPlayer', {
        videoId, host: 'https://www.youtube.com', playerVars: { ...playerVars, autoplay: 1, start },
        events: {
          onStateChange: onMainPlayerStateChange,
          onError: (e) => { if ([101, 150, 100].includes(e.data)) toast('Автор запретил встраивание этого видео — открой его на YouTube.'); },
        },
      });
    } catch (_) {
      // Fallback: plain embed (same official player)
      const box = document.querySelector('#view-watch .player-ratio');
      box.innerHTML = `<iframe id="ytPlayer" src="https://www.youtube.com/embed/${encodeURIComponent(videoId)}?enablejsapi=1&playsinline=1&autoplay=1&origin=${encodeURIComponent(location.origin)}" title="YouTube video player" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
      mainPlayer = null;
    }
  }
  function stopMain() {
    const duration = Number(mainPlayer?.getDuration?.() || 0);
    if (playbackItem && playbackTotalSeconds >= 3 && playbackTotalSeconds < 20 && (!duration || playbackTotalSeconds / duration < 0.15)) {
      recordVideoEvent('skipped', playbackItem, playbackTotalSeconds, duration);
    }
    try { mainPlayer?.pauseVideo?.(); } catch (_) {}
  }

  // Autoplay switch above the recommendations (YouTube's "Автовоспроизведение").
  (() => {
    const chips = $('recoChips'); if (!chips) return;
    const row = document.createElement('label');
    row.className = 'autoplay-switch';
    row.innerHTML = '<span>Автовоспроизведение</span><input type="checkbox" role="switch"><i></i>';
    const box = row.querySelector('input');
    box.checked = localStorage.getItem('vh-autoplay') !== '0';
    box.addEventListener('change', () => { localStorage.setItem('vh-autoplay', box.checked ? '1' : '0'); toast(box.checked ? 'Автовоспроизведение включено' : 'Автовоспроизведение выключено'); });
    chips.parentNode.insertBefore(row, chips);
  })();

  // YouTube-style keyboard shortcuts on the watch page: K/space pause, J/L ±10 s, ←/→ ±5 s, M mute, 0–9 jump, Shift+N next.
  document.addEventListener('keydown', (e) => {
    if (state.route?.name !== 'watch' || !mainPlayer?.getCurrentTime || e.target.closest('input, textarea, [contenteditable]') || e.ctrlKey || e.metaKey || e.altKey) return;
    const t = Number(mainPlayer.getCurrentTime() || 0), d = Number(mainPlayer.getDuration?.() || 0);
    const key = e.key.toLowerCase();
    if (key === 'k' || key === ' ') { e.preventDefault(); mainPlayer.getPlayerState() === 1 ? mainPlayer.pauseVideo() : mainPlayer.playVideo(); }
    else if (key === 'j') { e.preventDefault(); mainPlayer.seekTo(Math.max(0, t - 10), true); }
    else if (key === 'l') { e.preventDefault(); mainPlayer.seekTo(t + 10, true); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); mainPlayer.seekTo(Math.max(0, t - 5), true); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); mainPlayer.seekTo(t + 5, true); }
    else if (key === 'm') { e.preventDefault(); mainPlayer.isMuted() ? mainPlayer.unMute() : mainPlayer.mute(); }
    else if (/^[0-9]$/.test(e.key) && d) { e.preventDefault(); mainPlayer.seekTo(d * Number(e.key) / 10, true); }
    else if (key === 'n' && e.shiftKey) { e.preventDefault(); document.querySelector('#recoList [data-vid]')?.click(); }
  });

  // ---------------------------------------------------------------- Watch page
  function paintRatingButtons() {
    const rating = state.watch.localRating !== 'none'
      ? state.watch.localRating
      : (state.watch.youtubeRating || 'none');
    state.watch.rating = rating;
    $('likeBtn').classList.toggle('on', rating === 'like');
    $('dislikeBtn').classList.toggle('on', rating === 'dislike');
    $('likeBtn').setAttribute('aria-pressed', String(rating === 'like'));
    $('dislikeBtn').setAttribute('aria-pressed', String(rating === 'dislike'));
    const counts = state.watch.reactions || { likes: 0, dislikes: 0 };
    $('likeCount').textContent = counts.likes ? compact(counts.likes) : 'Нравится';
    const dislikeCount = $('dislikeCount');
    if (dislikeCount) dislikeCount.textContent = counts.dislikes ? compact(counts.dislikes) : '';
  }

  async function refreshWatchYouTubeState(video) {
    if (!video?.videoId) return;
    const currentId = video.videoId;
    const tasks = [api(`/api/reactions?ids=${encodeURIComponent(currentId)}`).then((data) => {
      if (state.watch.video?.videoId !== currentId) return;
      const summary = data.items?.[currentId] || { likes: 0, dislikes: 0, rating: 'none' };
      state.watch.reactions = summary;
      state.watch.localRating = summary.rating || 'none';
      paintRatingButtons();
    }).catch(() => {})];

    if (state.googleConnected && state.googleWriteEnabled) {
      tasks.push(api(`/api/youtube/rating?video_id=${encodeURIComponent(currentId)}`).then((data) => {
        if (state.watch.video?.videoId === currentId) {
          state.watch.youtubeRating = data.rating || 'none';
          paintRatingButtons();
        }
      }).catch(() => {}));
    }
    if (video.channelId && state.googleConnected) {
      tasks.push(api(`/api/youtube/subscription-status?channel_id=${encodeURIComponent(video.channelId)}`).then((data) => {
        if (state.watch.video?.videoId === currentId) {
          state.watch.subscribed = !!data.subscribed;
          if (data.subscription) {
            state.subs = state.subs || [];
            if (!state.subs.some((item) => item.channelId === video.channelId)) state.subs.push(data.subscription);
          } else if (state.subs) {
            state.subs = state.subs.filter((item) => item.channelId !== video.channelId);
          }
          paintOwner(video);
          renderSideSubs();
        }
      }).catch(() => {
        if (state.watch.video?.videoId === currentId && state.watch.subscribed === null) {
          state.watch.subscribed = !!state.subs?.some((item) => item.channelId === video.channelId);
          paintOwner(video);
        }
      }));
    } else {
      state.watch.subscribed = state.subs?.some((item) => item.channelId === video.channelId) || false;
      paintOwner(video);
    }
    await Promise.all(tasks);
  }

  async function setVideoRating(targetRating) {
    const video = state.watch.video;
    if (!video?.videoId) return;
    const current = state.watch.localRating !== 'none'
      ? state.watch.localRating
      : (state.watch.youtubeRating || 'none');
    const nextRating = current === targetRating ? 'none' : targetRating;
    const buttons = [$('likeBtn'), $('dislikeBtn')];
    buttons.forEach((button) => { button.disabled = true; });
    try {
      const data = await api('/api/reactions', {
        method: 'POST',
        body: JSON.stringify({ videoId: video.videoId, rating: nextRating, video: toPayload(video) }),
      });
      state.watch.localRating = data.rating || nextRating;
      state.watch.reactions = { likes: data.likes || 0, dislikes: data.dislikes || 0 };
      paintRatingButtons();

      let synced = false;
      if (state.googleConnected && state.googleWriteEnabled) {
        try {
          const remote = await api('/api/youtube/rating', {
            method: 'POST',
            body: JSON.stringify({ videoId: video.videoId, rating: nextRating, video: toPayload(video) }),
          });
          state.watch.youtubeRating = remote.rating || nextRating;
          synced = true;
          paintRatingButtons();
        } catch (syncError) {
          toast(`Оценка сохранена в VideoHub, но YouTube не обновлён: ${syncError.message}`);
          return;
        }
      }
      toast(nextRating === 'none' ? 'Оценка удалена в VideoHub' : `Оценка сохранена в VideoHub${synced ? ' и YouTube' : ''}`);
    } catch (err) {
      toast(err.message);
    } finally {
      buttons.forEach((button) => { button.disabled = false; });
    }
  }

  async function toggleChannelSubscription() {
    const video = state.watch.video;
    if (!video?.channelId) return;
    if (!state.googleConnected) {
      toast('Сначала подключи Google / YouTube в разделе «Аккаунт».');
      location.hash = '#/account';
      return;
    }
    if (!state.googleWriteEnabled) {
      toast('Переподключи Google / YouTube и разреши управление подписками.');
      startOAuth('google');
      return;
    }
    const wasSubscribed = state.watch.subscribed === null ? !!state.subs?.some((item) => item.channelId === video.channelId) : !!state.watch.subscribed;
    const button = $('subscribeBtn');
    button.disabled = true;
    try {
      const data = wasSubscribed
        ? await api(`/api/youtube/subscriptions/${encodeURIComponent(video.channelId)}`, { method: 'DELETE' })
        : await api('/api/youtube/subscriptions', {
          method: 'POST', body: JSON.stringify({ channelId: video.channelId, channelTitle: video.channelTitle }),
        });
      state.watch.subscribed = !!data.subscribed;
      state.subs = state.subs || [];
      if (state.watch.subscribed) {
        if (!state.subs.some((item) => item.channelId === video.channelId)) {
          state.subs.push(data.subscription || { channelId: video.channelId, title: video.channelTitle, thumbnail: '' });
        }
      } else {
        state.subs = state.subs.filter((item) => item.channelId !== video.channelId);
      }
      paintOwner(video);
      renderSideSubs();
      toast(state.watch.subscribed ? 'Ты подписался на канал' : 'Подписка отменена');
    } catch (err) {
      toast(err.message);
      if (err.status === 403) state.googleWriteEnabled = false;
    } finally { button.disabled = false; }
  }

  $('channelSearchForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const q = $('channelSearchInput').value.trim();
    const channel = state.channelPage.channelId;
    if (q.length < 2 || !CHANNEL_ID_RE.test(channel || '')) return;
    location.hash = `#/results?${new URLSearchParams({ q, channel })}`;
  });

  // Live broadcasts: show YouTube's official live chat embed instead of the comment list.
  function renderLiveChat(v) {
    const box = $('liveChatBox'), frame = $('liveChatFrame'), comments = $('comments');
    const live = !!v && v.liveBroadcastContent === 'live' && /^[A-Za-z0-9_-]{11}$/.test(v.videoId || '');
    comments.classList.toggle('hidden', live);
    if (!live) { box.classList.add('hidden'); frame.removeAttribute('src'); return; }
    frame.src = `https://www.youtube.com/live_chat?v=${encodeURIComponent(v.videoId)}&embed_domain=${encodeURIComponent(location.hostname)}`;
    box.classList.remove('hidden');
  }

  async function openWatch(videoId) {
    let v = registry.get(videoId) || videoCache.get(videoId) || { videoId };
    state.watch.video = v;
    state.watch.rating = 'none';
    state.watch.localRating = 'none';
    state.watch.youtubeRating = 'none';
    state.watch.reactions = { likes: 0, dislikes: 0 };
    state.watch.subscribed = null;
    paintRatingButtons();
    $('watchTitle').textContent = decodeEntities(v.title || '');
    $('descMeta').textContent = ''; $('descText').textContent = '';
    $('descBox').classList.remove('open'); $('descToggle').textContent = 'ещё';
    $('commentsList').innerHTML = '<div class="spinner"></div>';
    $('noteCard').open = false; $('videoNote').value = ''; $('noteState').textContent = '';
    window.scrollTo({ top: 0 });
    playMain(videoId);

    if (v.viewCount === undefined) {
      try { [v] = await enrichVideos([v]); } catch (_) {}
      if (!v.title && videoCache.get(videoId)) v = { ...videoCache.get(videoId), ...v };
    }
    if (state.watch.video?.videoId !== videoId) return;
    v = { ...v, kind: v.kind || 'videos' };
    renderLiveChat(v);
    state.watch.video = v; register([v]);
    playbackItem = v;
    paintWatch(v);
    loadChannels([v.channelId]).then(() => paintOwner(v));

    // History is recorded only once the real metadata is known
    if (v.title) {
      api('/api/history', { method: 'POST', body: JSON.stringify(toPayload(v)) }).catch(() => {});
      recordVideoEvent('open', v);
    }
    refreshWatchYouTubeState(v);
    api(`/api/notes/${encodeURIComponent(videoId)}`).then((d) => {
      if (state.watch.video?.videoId !== videoId) return;
      $('videoNote').value = d.note || '';
      $('noteState').textContent = d.note ? 'есть заметка' : '';
      if (d.note) $('noteCard').open = true;
    }).catch(() => {});
    state.watch.commentsToken = null;
    loadComments(videoId);
    loadReco(v);
  }
  function paintWatch(v) {
    $('watchTitle').textContent = decodeEntities(v.title || 'Видео');
    document.title = `${decodeEntities(v.title || 'Видео')} — VideoHub`;
    const views = v.viewCount !== undefined && v.viewCount !== null ? `${Number(v.viewCount).toLocaleString('ru-RU')} ${plural(Number(v.viewCount), 'просмотр', 'просмотра', 'просмотров')}` : '';
    $('descMeta').textContent = [views, fullDate(v.publishedAt)].filter(Boolean).join('  ·  ');
    $('descText').innerHTML = linkify(v.description || 'Описание отсутствует.');
    $('likeCount').textContent = state.watch.reactions.likes ? compact(state.watch.reactions.likes) : 'Нравится';
    if ($('reactionCaption')) $('reactionCaption').textContent = 'реакции VideoHub';
    $('ytOpenBtn').href = ytWatchUrl(v.videoId);
    paintRatingButtons();
    paintOwner(v);
    syncWatchButtons();
  }
  function paintOwner(v) {
    const c = channelCache.get(v.channelId);
    $('ownerAvatar').outerHTML = `<a class="avatar avatar-md ${c?.thumbnail ? '' : 'lettered'}" id="ownerAvatar" href="${appChannelUrl(v.channelId)}">${c?.thumbnail ? `<img src="${esc(c.thumbnail)}" alt="" referrerpolicy="no-referrer">` : esc((decodeEntities(v.channelTitle || '?')[0] || '?'))}</a>`;
    $('ownerName').textContent = decodeEntities(v.channelTitle || '');
    $('ownerName').href = appChannelUrl(v.channelId);
    $('ownerSubs').textContent = c?.subscriberCount ? `${compact(c.subscriberCount)} ${plural(Number(c.subscriberCount) < 1000 ? Number(c.subscriberCount) : 5, 'подписчик', 'подписчика', 'подписчиков')}` : '';
    const localSubscription = state.subs?.some((s) => s.channelId === v.channelId) || false;
    const subscribed = state.watch.subscribed === null ? localSubscription : !!state.watch.subscribed;
    $('subscribeBtn').textContent = subscribed ? 'Вы подписаны' : 'Подписаться';
    $('subscribeBtn').title = subscribed ? 'Нажми, чтобы отменить подписку YouTube' : 'Подписаться на YouTube-канал';
    $('subscribeBtn').disabled = !v.channelId || (state.googleConnected && state.watch.subscribed === null && !Array.isArray(state.subs));
    $('subscribeBtn').classList.toggle('btn-tonal', !!subscribed);
    $('subscribeBtn').classList.toggle('btn-primary', !subscribed);
  }
  function syncWatchButtons() {
    const v = state.watch.video; if (!v) return;
    const fav = state.favoriteIds.has(v.videoId), later = state.laterIds.has(v.videoId);
    $('saveBtn').classList.toggle('on', fav); $('saveLabel').textContent = fav ? 'В избранном' : 'В избранное';
    $('laterBtn').classList.toggle('on', later); $('laterLabel').textContent = later ? 'В списке' : 'Смотреть позже';
  }
  $('saveBtn').addEventListener('click', () => state.watch.video && toggleFavorite(state.watch.video));
  $('laterBtn').addEventListener('click', () => state.watch.video && toggleLater(state.watch.video));
  $('shareBtn').addEventListener('click', () => state.watch.video && shareVideo(state.watch.video));
  $('likeBtn').addEventListener('click', () => setVideoRating('like'));
  $('dislikeBtn').addEventListener('click', () => setVideoRating('dislike'));
  $('subscribeBtn').addEventListener('click', toggleChannelSubscription);
  $('descBox').addEventListener('click', (e) => {
    if (e.target.closest('a')) return;
    const box = $('descBox');
    if (e.target === $('descToggle') && box.classList.contains('open')) { box.classList.remove('open'); $('descToggle').textContent = 'ещё'; return; }
    box.classList.add('open'); $('descToggle').textContent = 'Свернуть';
  });
  $('saveNoteButton').addEventListener('click', async () => {
    const v = state.watch.video; if (!v) return;
    try {
      await api(`/api/notes/${encodeURIComponent(v.videoId)}`, { method: 'PUT', body: JSON.stringify({ note: $('videoNote').value }) });
      $('noteState').textContent = $('videoNote').value.trim() ? 'сохранено' : '';
      toast('Заметка сохранена');
    } catch (err) { toast(err.message); }
  });

  function commentHtml(c) {
    return `<div class="comment">
      <a class="avatar" href="${esc(c.authorChannelUrl || '#')}" target="_blank" rel="noopener">${c.authorAvatar ? `<img src="${esc(c.authorAvatar)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : esc((c.author || '?').replace('@', '')[0] || '?')}</a>
      <div><div class="comment-head"><b>${esc(c.author)}</b><span>${timeAgo(c.publishedAt)}</span></div>
      <div class="comment-text">${linkify(c.text)}</div>
      <div class="comment-foot"><span>${icon('like')}${c.likeCount ? compact(c.likeCount) : ''}</span>${c.replyCount ? `<span>${c.replyCount} ${plural(c.replyCount, 'ответ', 'ответа', 'ответов')}</span>` : ''}</div></div></div>`;
  }
  async function fetchComments(videoId, token, order) {
    return api(`/api/comments/${encodeURIComponent(videoId)}?order=${order}${token ? `&pageToken=${encodeURIComponent(token)}` : ''}`);
  }
  async function loadComments(videoId, append = false) {
    const w = state.watch;
    try {
      const data = await fetchComments(videoId, append ? w.commentsToken : null, w.commentsOrder);
      if (w.video?.videoId !== videoId) return;
      const count = w.video.commentCount ? Number(w.video.commentCount).toLocaleString('ru-RU') : '';
      $('commentsTitle').textContent = count ? `${count} ${plural(Number(w.video.commentCount), 'комментарий', 'комментария', 'комментариев')}` : 'Комментарии';
      const html = (data.items || []).map(commentHtml).join('');
      if (!append) $('commentsList').innerHTML = html || `<p class="muted">${data.disabled ? 'Комментарии к этому видео отключены.' : 'Комментариев пока нет.'}</p>`;
      else $('commentsList').insertAdjacentHTML('beforeend', html);
      w.commentsToken = data.nextPageToken || null;
      $('commentsMore').classList.toggle('hidden', !w.commentsToken);
    } catch (err) {
      if (!append) $('commentsList').innerHTML = `<p class="muted">Не удалось загрузить комментарии: ${esc(err.message)}</p>`;
      $('commentsMore').classList.add('hidden');
    }
  }
  $('commentsMore').addEventListener('click', () => state.watch.video && loadComments(state.watch.video.videoId, true));
  $('commentsSort').addEventListener('click', () => {
    const w = state.watch; if (!w.video) return;
    w.commentsOrder = w.commentsOrder === 'relevance' ? 'time' : 'relevance';
    $('commentsSortLabel').textContent = w.commentsOrder === 'relevance' ? 'Популярные' : 'Новые';
    $('commentsList').innerHTML = '<div class="spinner"></div>';
    loadComments(w.video.videoId);
  });

  // Recommendations: real items from the current feed context, then trending
  const recoSources = { feed: [], trending: [], channel: [] };
  async function loadReco(v) {
    const exclude = (arr) => arr.filter((x) => x.videoId !== v.videoId && x.kind !== 'shorts');
    recoSources.feed = exclude(state.lastFeed);
    recoSources.channel = recoSources.feed.filter((x) => x.channelId && x.channelId === v.channelId);
    if (recoSources.trending.length < 10) {
      try {
        const data = await api('/api/trending');
        recoSources.trending = data.items || []; register(recoSources.trending);
      } catch (_) {}
    }
    if (state.watch.video?.videoId !== v.videoId) return;
    const chips = [['all', 'Все'], ...(recoSources.channel.length ? [['channel', `От ${decodeEntities(v.channelTitle)}`]] : []), ['trending', 'Популярное']];
    $('recoChips').innerHTML = chips.map(([k, l], i) => `<button class="chip ${i === 0 ? 'active' : ''}" data-reco="${k}">${esc(l)}</button>`).join('');
    qsa('[data-reco]').forEach((b) => b.addEventListener('click', () => {
      qsa('[data-reco]').forEach((c) => c.classList.toggle('active', c === b));
      paintReco(v, b.dataset.reco);
    }));
    paintReco(v, 'all');
  }
  async function paintReco(v, key) {
    let list = key === 'channel' ? recoSources.channel : key === 'trending' ? recoSources.trending : recoSources.feed.concat(recoSources.trending);
    const seen = new Set([v.videoId]);
    list = list.filter((x) => !seen.has(x.videoId) && seen.add(x.videoId)).slice(0, 24);
    list = await enrichVideos(list);
    register(list);
    $('recoList').innerHTML = list.length ? list.map(recoHtml).join('') : '<p class="muted">Рекомендаций пока нет — попробуй поиск.</p>';
  }

  // Intro animation with the VideoHub mark, played when an account signs in.
  function playIntro() {
    const el = $('intro');
    if (!el) return;
    el.classList.remove('play'); void el.offsetWidth; el.classList.add('play');
    clearTimeout(playIntro.timer);
    playIntro.timer = setTimeout(() => el.classList.remove('play'), 2600);
  }

  // Pull down on Home (touch) to refresh the feed.
  let pullStartY = null, pullReady = false;
  window.addEventListener('touchstart', (e) => {
    if (state.route?.name !== 'home' || window.scrollY > 0) { pullStartY = null; return; }
    pullStartY = e.touches[0].clientY; pullReady = false;
  }, { passive: true });
  window.addEventListener('touchmove', (e) => {
    if (pullStartY !== null) pullReady = e.touches[0].clientY - pullStartY > 90;
  }, { passive: true });
  window.addEventListener('touchend', () => {
    if (pullReady && state.route?.name === 'home' && !state.home.loading) {
      toast('Обновляем ленту…');
      state.home.items = []; state.home.token = null;
      loadHome(state.home.cat, state.home.q);
    }
    pullStartY = null; pullReady = false;
  });

  // ---------------------------------------------------------------- Shorts
  // One persistent YouTube player is reused for every Short (loadVideoById). Once the user has
  // touched the feed, the same iframe keeps its permission to play, so every next Short starts
  // by itself — no tapping "play" on each clip. The player sits inside the scroll container,
  // positioned over the active card, so it scrolls together with the feed.
  const feedEl = $('shortsFeed');
  feedEl.innerHTML = '<div class="shorts-list" id="shortsList"></div>';
  const listEl = $('shortsList');
  const SP = {
    yt: null, ready: null, host: null, vid: null, video: null,
    sound: localStorage.getItem('vh-shorts-sound') === '1',
    auto: localStorage.getItem('vh-shorts-auto') === '1',
    timer: null, watched: 0, lastT: null, loops: 0, dur: 0, userPaused: false, fallback: false, tapTimer: null,
  };
  const ICON_SOUND_ON = '<svg viewBox="0 0 24 24"><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z"/><path d="M15.5 9a4.5 4.5 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/></svg>';
  const ICON_SOUND_OFF = '<svg viewBox="0 0 24 24"><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4Z"/><path d="m16 9.5 5 5M21 9.5l-5 5"/></svg>';

  function shortHtml(v, i) {
    const reaction = state.shorts.reactions[v.videoId] || { likes: 0, dislikes: 0, rating: 'none' };
    const rating = reaction.rating && reaction.rating !== 'none'
      ? reaction.rating : (state.shorts.youtubeRatings[v.videoId] || 'none');
    return `<div class="short" data-idx="${i}">
      <div class="short-stage" id="short-${i}">
        <img class="short-poster" src="${esc(`https://i.ytimg.com/vi/${encodeURIComponent(v.videoId)}/hq720.jpg`)}" onerror="this.onerror=null;this.src='${esc(thumbFor(v))}'" alt="" loading="${i < 3 ? 'eager' : 'lazy'}">
        <div class="short-tap" aria-hidden="true"></div>
        <button class="short-play" aria-label="Воспроизвести"><span><svg viewBox="0 0 24 24"><path d="M8 5v14l11-7Z"/></svg></span></button>
        <button class="short-mute ${SP.sound ? '' : 'muted'}" aria-label="Звук">${SP.sound ? ICON_SOUND_ON : ICON_SOUND_OFF}<span class="short-mute-hint">Нажми для звука</span></button>
        <span class="short-heart" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 20.5s-7.5-4.6-9.2-9.4C1.6 7.6 4 4.5 7.3 4.5c2 0 3.6 1.1 4.7 2.7 1.1-1.6 2.7-2.7 4.7-2.7 3.3 0 5.7 3.1 4.5 6.6-1.7 4.8-9.2 9.4-9.2 9.4Z"/></svg></span>
        <div class="short-info"><a class="short-channel channel-inline-link" href="${appChannelUrl(v.channelId)}">${avatarHtml(v.channelId, v.channelTitle)}<span>${esc(decodeEntities(v.channelTitle || ''))}</span></a><p>${esc(decodeEntities(v.title))}</p><small class="short-views">${esc(viewsText(v.viewCount))}</small></div>
        <div class="short-progress" role="slider" aria-label="Позиция"><i></i></div>
      </div>
      <div class="short-rail">
        <button type="button" class="rail-btn ${rating === 'like' ? 'on' : ''}" data-rating="like" aria-pressed="${rating === 'like'}" title="Нравится"><span>${icon('like')}</span><span class="like-n">${reaction.likes ? compact(reaction.likes) : (v.likeCount ? compact(v.likeCount) : 'Нравится')}</span></button>
        <button type="button" class="rail-btn ${rating === 'dislike' ? 'on' : ''}" data-rating="dislike" aria-pressed="${rating === 'dislike'}" title="Не нравится"><span>${icon('dislike')}</span><span class="dislike-n">${reaction.dislikes ? compact(reaction.dislikes) : 'Не нрав.'}</span></button>
        <button class="rail-btn" data-rail="comments"><span>${icon('comment')}</span><span class="cm-n">${v.commentCount ? compact(v.commentCount) : 'Комм.'}</span></button>
        <button class="rail-btn" data-rail="share"><span>${icon('share')}</span><span>Поделиться</span></button>
        <button class="rail-btn ${state.favoriteIds.has(v.videoId) ? 'on' : ''}" data-rail="save"><span>${icon('star')}</span><span>Сохранить</span></button>
        <button class="rail-btn ${SP.auto ? 'on' : ''}" data-rail="auto" title="Автопрокрутка: после конца ролика сразу следующий"><span>${icon('down')}</span><span>Авто</span></button>
        <button class="rail-btn" data-rail="more"><span>${icon('more')}</span><span>Ещё</span></button>
      </div></div>`;
  }
  async function setShortRating(video, targetRating, button) {
    const localRating = state.shorts.reactions[video.videoId]?.rating || 'none';
    const current = localRating !== 'none' ? localRating : (state.shorts.youtubeRatings[video.videoId] || 'none');
    const next = current === targetRating ? 'none' : targetRating;
    if (button) button.disabled = true;
    try {
      const data = await api('/api/reactions', {
        method: 'POST',
        body: JSON.stringify({ videoId: video.videoId, rating: next, video: toPayload(video, 'shorts') }),
      });
      state.shorts.reactions[video.videoId] = { likes: data.likes || 0, dislikes: data.dislikes || 0, rating: data.rating || next };
      state.shorts.ratings[video.videoId] = data.rating || next;
      const row = feedEl.querySelector(`.short[data-idx="${state.shorts.items.findIndex((v) => v.videoId === video.videoId)}"]`);
      if (row) {
        row.querySelectorAll('[data-rating]').forEach((node) => {
          const active = node.dataset.rating === state.shorts.ratings[video.videoId];
          node.classList.toggle('on', active);
          node.setAttribute('aria-pressed', String(active));
        });
        const summary = state.shorts.reactions[video.videoId];
        const likeNode = row.querySelector('.like-n');
        const dislikeNode = row.querySelector('.dislike-n');
        if (likeNode) likeNode.textContent = summary.likes ? compact(summary.likes) : 'Нравится';
        if (dislikeNode) dislikeNode.textContent = summary.dislikes ? compact(summary.dislikes) : 'Не нравится';
      }
      if (state.googleConnected && state.googleWriteEnabled) {
        try {
          const remote = await api('/api/youtube/rating', {
            method: 'POST',
            body: JSON.stringify({ videoId: video.videoId, rating: next, video: toPayload(video, 'shorts') }),
          });
          state.shorts.youtubeRatings[video.videoId] = remote.rating || next;
          toast(next === 'none' ? 'Оценка удалена в VideoHub и YouTube' : 'Оценка сохранена в VideoHub и YouTube');
          return;
        } catch (err) {
          toast(`Оценка сохранена в VideoHub, но YouTube не обновлён: ${err.message}`);
          return;
        }
      }
      toast(next === 'none' ? 'Оценка удалена в VideoHub' : 'Оценка сохранена в VideoHub');
    } catch (err) {
      toast(err.message);
    } finally { if (button) button.disabled = false; }
  }

  async function loadShorts(append = false) {
    const s = state.shorts;
    if (s.loading) return;
    if (append && !s.token) return;
    s.loading = true;
    if (!append) { deactivateShort(); listEl.innerHTML = '<div class="short"><div class="short-stage sk"></div></div>'; }
    try {
      const data = await api(`/api/recommendations?kind=shorts${append ? `&pageToken=${encodeURIComponent(s.token)}` : ''}`);
      let items = (data.items || []).map((v) => ({ ...v, kind: 'shorts' }));
      items = await enrichVideos(items);
      const durationSeconds = (value) => {
        const match = /^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/.exec(String(value || ''));
        return match ? Number(match[1] || 0) * 3600 + Number(match[2] || 0) * 60 + Number(match[3] || 0) : 0;
      };
      items = items.filter((v) => !v.duration || (durationSeconds(v.duration) > 0 && durationSeconds(v.duration) <= 180));
      items = items.map((v) => ({ ...v, kind: 'shorts' }));
      if (items.length) {
        try {
          const reactionData = await api(`/api/reactions?ids=${items.map((v) => encodeURIComponent(v.videoId)).join(',')}`);
          const incoming = reactionData.items || {};
          s.reactions = append ? { ...s.reactions, ...incoming } : incoming;
          for (const [id, summary] of Object.entries(incoming)) {
            if (summary.rating && summary.rating !== 'none') s.ratings[id] = summary.rating;
          }
        } catch (_) {}
      }
      if (state.googleConnected && state.googleWriteEnabled && items.length) {
        try {
          const ratingData = await api(`/api/youtube/ratings?ids=${items.map((v) => encodeURIComponent(v.videoId)).join(',')}`);
          s.youtubeRatings = append ? { ...s.youtubeRatings, ...(ratingData.ratings || {}) } : { ...(ratingData.ratings || {}) };
          for (const item of items) {
            if (!s.ratings[item.videoId] || s.ratings[item.videoId] === 'none') {
              s.ratings[item.videoId] = s.youtubeRatings[item.videoId] || 'none';
            }
          }
        } catch (_) {}
      }
      register(items);
      const start = s.items.length;
      s.items = append ? s.items.concat(items) : items;
      if (!append) listEl.innerHTML = '';
      if (!s.items.length) { listEl.innerHTML = emptyHtml('shorts', 'Shorts не найдены', 'Попробуй позже.'); return; }
      listEl.insertAdjacentHTML('beforeend', items.map((v, i) => shortHtml(v, start + i)).join(''));
      qsa('.short', feedEl).slice(start).forEach((n) => shortObserver.observe(n));
      s.token = data.nextPageToken || null;
      s.loaded = true;
      loadChannels(items.map((v) => v.channelId));
      if (!append && state.route?.name === 'shorts' && !state.route.params?.id && s.items.length) {
        requestAnimationFrame(() => { scrollToShort(0, false); activateShort(0); });
      }
    } catch (err) {
      if (!append) listEl.innerHTML = emptyHtml('shorts', 'Не удалось загрузить Shorts', err.message);
      else toast(err.message);
    } finally { s.loading = false; }
  }
  async function insertShortFirst(videoId) {
    // Deep link: #/shorts/<id>
    let v = registry.get(videoId) || { videoId, kind: 'shorts' };
    if (!v.title) { [v] = await enrichVideos([v]); }
    v = { ...v, kind: 'shorts' };
    register([v]);
    const s = state.shorts;
    const existing = s.items.findIndex((x) => x.videoId === videoId);
    if (existing >= 0) { scrollToShort(existing, false); setTimeout(() => activateShort(existing), 120); return; }
    deactivateShort();
    s.items.unshift(v);
    listEl.innerHTML = s.items.map(shortHtml).join('');
    qsa('.short', feedEl).forEach((n) => shortObserver.observe(n));
    scrollToShort(0, false);
    setTimeout(() => activateShort(0), 120);
  }
  const shortObserver = new IntersectionObserver((entries) => {
    entries.forEach((e) => { if (e.isIntersecting && e.intersectionRatio > .6) activateShort(Number(e.target.dataset.idx)); });
  }, { root: feedEl, threshold: [.6] });

  function placeShortsHost(stage) {
    if (!SP.host || !stage) return;
    const f = feedEl.getBoundingClientRect(), r = stage.getBoundingClientRect();
    Object.assign(SP.host.style, {
      top: `${r.top - f.top + feedEl.scrollTop}px`, left: `${r.left - f.left + feedEl.scrollLeft}px`,
      width: `${r.width}px`, height: `${r.height}px`, borderRadius: getComputedStyle(stage).borderRadius,
    });
  }
  new ResizeObserver(() => { if (state.shorts.active >= 0) placeShortsHost($(`short-${state.shorts.active}`)); }).observe(feedEl);

  function ensureShortsPlayer(videoId) {
    if (SP.ready) return SP.ready;
    SP.host = document.createElement('div');
    SP.host.className = 'shorts-player-host';
    SP.host.innerHTML = '<div id="shortsYT"></div>';
    feedEl.appendChild(SP.host);
    SP.ready = loadYT().then((YT) => new Promise((resolve) => {
      SP.vid = videoId;
      SP.yt = new YT.Player('shortsYT', {
        videoId, host: 'https://www.youtube.com',
        playerVars: { ...playerVars, autoplay: 1, mute: 1, controls: 0, disablekb: 1, fs: 0, iv_load_policy: 3, modestbranding: 1, rel: 0, playsinline: 1 },
        events: {
          onReady: () => resolve(SP.yt),
          onStateChange: onShortState,
          onError: onShortError,
        },
      });
    })).catch((err) => { SP.ready = null; SP.host?.remove(); SP.host = null; throw err; });
    return SP.ready;
  }
  function activeStage() { return $(`short-${state.shorts.active}`); }
  function paintMute() {
    qsa('.short-mute', listEl).forEach((b) => { b.classList.toggle('muted', !SP.sound); b.innerHTML = (SP.sound ? ICON_SOUND_ON : ICON_SOUND_OFF) + '<span class="short-mute-hint">Нажми для звука</span>'; });
  }
  function applySound() {
    if (!SP.yt) return;
    try { if (SP.sound) { SP.yt.unMute(); SP.yt.setVolume?.(100); } else SP.yt.mute(); } catch (_) {}
  }
  function setSound(on) {
    SP.sound = !!on; localStorage.setItem('vh-shorts-sound', SP.sound ? '1' : '0');
    applySound(); paintMute();
    if (SP.sound) { try { SP.yt?.playVideo(); } catch (_) {} }
  }
  function onShortState(e) {
    const YT = window.YT; const stage = activeStage();
    if (!YT || !stage) return;
    if (e.data === YT.PlayerState.PLAYING) {
      SP.host?.classList.add('visible');
      stage.classList.remove('loading', 'blocked', 'paused');
      SP.userPaused = false;
      try { SP.dur = Number(SP.yt.getDuration() || SP.dur); } catch (_) {}
    } else if (e.data === YT.PlayerState.PAUSED) {
      if (SP.userPaused) stage.classList.add('paused');
    } else if (e.data === YT.PlayerState.ENDED) {
      SP.loops += 1;
      if (SP.video && SP.loops <= 3) recordVideoEvent('loop', SP.video, 0, SP.dur);
      if (SP.auto) { scrollToShort(state.shorts.active + 1); return; }
      try { SP.yt.seekTo(0, true); SP.yt.playVideo(); } catch (_) {}
    }
  }
  function onShortError() {
    toast('Этот Short нельзя воспроизвести во встроенном плеере — переходим к следующему');
    const i = state.shorts.active;
    setTimeout(() => { if (state.shorts.active === i && state.route?.name === 'shorts') scrollToShort(i + 1); }, 1400);
  }
  function startShortTracking(v) {
    finishShortTracking();
    SP.video = v; SP.watched = 0; SP.lastT = null; SP.loops = 0; SP.dur = durationSec(v.duration) || 0;
    SP.timer = setInterval(() => {
      if (!SP.yt?.getCurrentTime) return;
      let t = 0, d = 0;
      try { t = Number(SP.yt.getCurrentTime() || 0); d = Number(SP.yt.getDuration() || SP.dur || 0); } catch (_) { return; }
      if (d) SP.dur = d;
      if (SP.lastT !== null) { const delta = t - SP.lastT; if (delta > 0 && delta <= 1.5) SP.watched += delta; }
      SP.lastT = t;
      const bar = activeStage()?.querySelector('.short-progress i');
      if (bar && d) bar.style.width = `${Math.min(100, (t / d) * 100)}%`;
    }, 250);
  }
  function finishShortTracking() {
    if (SP.timer) clearInterval(SP.timer);
    SP.timer = null;
    const v = SP.video; if (!v) return;
    const watched = Math.round(SP.watched), dur = Math.round(SP.dur || 0);
    if (watched >= 1) recordVideoEvent('watch_progress', v, watched, dur);
    if (SP.loops > 0 || (dur && watched >= dur * 0.85)) recordVideoEvent('completed', v, watched, dur);
    else if (watched < 3 && dur > 8) recordVideoEvent('skipped', v, watched, dur);
    SP.video = null;
  }
  async function activateShort(i) {
    const s = state.shorts;
    if (state.route?.name !== 'shorts') return;
    const v = s.items[i]; const stage = $(`short-${i}`);
    if (!v || !stage) return;
    if (s.active === i && SP.video?.videoId === v.videoId) return;
    if (s.active >= 0 && s.active !== i) $(`short-${s.active}`)?.classList.remove('playing', 'loading', 'paused', 'blocked');
    s.active = i;
    stage.classList.add('playing', 'loading');
    stage.querySelector('.short-progress i')?.style.setProperty('width', '0%');
    startShortTracking(v);
    try {
      const yt = await ensureShortsPlayer(v.videoId);
      if (s.active !== i) return;
      placeShortsHost(stage);
      if (SP.vid !== v.videoId) {
        SP.host.classList.remove('visible');
        SP.vid = v.videoId;
        yt.loadVideoById({ videoId: v.videoId });
      }
      applySound();
      try { yt.playVideo(); } catch (_) {}
      // Autoplay guard: if the browser blocked sound, fall back to muted; if even that
      // is blocked (first open, no gesture yet), show the play button.
      setTimeout(() => {
        if (s.active !== i || !SP.yt) return;
        const st = SP.yt.getPlayerState?.();
        if (st === 1 || st === 3) return;
        if (SP.sound && !SP.yt.isMuted?.()) { try { SP.yt.mute(); SP.yt.playVideo(); } catch (_) {} SP.sound = false; paintMute(); }
        setTimeout(() => {
          const st2 = SP.yt?.getPlayerState?.();
          if (s.active === i && st2 !== 1 && st2 !== 3) stage.classList.add('blocked');
        }, 1200);
      }, 1800);
    } catch (_) {
      // IFrame API unavailable: plain embed in the card (still the official player).
      stage.querySelectorAll('iframe').forEach((n) => n.remove());
      stage.insertAdjacentHTML('beforeend', `<iframe class="short-player" src="https://www.youtube.com/embed/${encodeURIComponent(v.videoId)}?playsinline=1&autoplay=1&mute=1&loop=1&playlist=${encodeURIComponent(v.videoId)}" allow="autoplay; encrypted-media; picture-in-picture; web-share" allowfullscreen></iframe>`);
      stage.classList.remove('loading');
    }
    if (v.title) { api('/api/history', { method: 'POST', body: JSON.stringify(toPayload(v, 'shorts')) }).catch(() => {}); recordVideoEvent('open', v); }
    if (i >= s.items.length - 4) loadShorts(true);
    if (location.hash !== `#/shorts/${v.videoId}`) history.replaceState(null, '', `#/shorts/${v.videoId}`);
  }
  function deactivateShort() {
    const s = state.shorts;
    finishShortTracking();
    try { SP.yt?.pauseVideo?.(); } catch (_) {}
    SP.host?.classList.remove('visible');
    if (s.active >= 0) {
      const stage = $(`short-${s.active}`);
      stage?.classList.remove('playing', 'loading', 'paused', 'blocked');
      stage?.querySelectorAll('iframe').forEach((n) => n.remove());
    }
    s.active = -1;
  }
  function toggleShortPause() {
    const stage = activeStage(); if (!SP.yt || !stage) return;
    const st = SP.yt.getPlayerState?.();
    if (st === 1) { SP.userPaused = true; SP.yt.pauseVideo(); stage.classList.add('paused'); }
    else { SP.userPaused = false; stage.classList.remove('paused', 'blocked'); applySound(); SP.yt.playVideo(); }
  }
  function heartBurst(stage) {
    const h = stage?.querySelector('.short-heart'); if (!h) return;
    h.classList.remove('pop'); void h.offsetWidth; h.classList.add('pop');
  }
  function scrollToShort(i, smooth = true) {
    const node = feedEl.querySelector(`.short[data-idx="${i}"]`);
    // Scroll only the feed: scrollIntoView also scrolled the whole page and hid the top
    // of the video under the header.
    if (node) feedEl.scrollTo({ top: node.offsetTop, behavior: smooth ? 'smooth' : 'auto' });
  }
  const currentShortIndex = () => {
    const top = feedEl.scrollTop; const h = feedEl.clientHeight || 1;
    return Math.round(top / h);
  };
  $('shortsPrev').addEventListener('click', () => scrollToShort(Math.max(0, currentShortIndex() - 1)));
  $('shortsNext').addEventListener('click', () => scrollToShort(currentShortIndex() + 1));
  document.addEventListener('keydown', (e) => {
    if (state.route?.name !== 'shorts' || e.target.closest('input, textarea')) return;
    if (e.key === 'ArrowDown') { e.preventDefault(); scrollToShort(currentShortIndex() + 1); }
    if (e.key === 'ArrowUp') { e.preventDefault(); scrollToShort(Math.max(0, currentShortIndex() - 1)); }
    if (e.key === ' ' || e.key === 'k') { e.preventDefault(); toggleShortPause(); }
    if (e.key === 'm') { e.preventDefault(); setSound(!SP.sound); }
  });
  feedEl.addEventListener('click', async (e) => {
    const play = e.target.closest('.short-play');
    if (play) {
      const idx = Number(play.closest('.short').dataset.idx);
      if (idx === state.shorts.active && SP.yt) { play.closest('.short-stage').classList.remove('blocked', 'paused'); SP.userPaused = false; applySound(); SP.yt.playVideo(); }
      else activateShort(idx);
      return;
    }
    const mute = e.target.closest('.short-mute');
    if (mute) { setSound(!SP.sound); return; }
    const bar = e.target.closest('.short-progress');
    if (bar && SP.yt?.seekTo) {
      const r = bar.getBoundingClientRect(); const d = Number(SP.yt.getDuration?.() || SP.dur || 0);
      if (d) { SP.yt.seekTo(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * d, true); SP.lastT = null; }
      return;
    }
    const tap = e.target.closest('.short-tap');
    if (tap) {
      // Single tap = pause/play, double tap = like (as in YouTube Shorts).
      const stage = tap.closest('.short-stage');
      const idx = Number(tap.closest('.short').dataset.idx);
      if (idx !== state.shorts.active) { activateShort(idx); return; }
      if (SP.tapTimer) {
        clearTimeout(SP.tapTimer); SP.tapTimer = null;
        heartBurst(stage);
        const video = state.shorts.items[idx];
        const current = state.shorts.ratings[video?.videoId] || 'none';
        if (video && current !== 'like') setShortRating(video, 'like', stage.closest('.short').querySelector('[data-rating="like"]'));
        return;
      }
      SP.tapTimer = setTimeout(() => { SP.tapTimer = null; toggleShortPause(); }, 260);
      return;
    }
    const ratingButton = e.target.closest('[data-rating]');
    if (ratingButton) {
      const video = state.shorts.items[Number(ratingButton.closest('.short').dataset.idx)];
      if (video) await setShortRating(video, ratingButton.dataset.rating, ratingButton);
      return;
    }
    const btn = e.target.closest('[data-rail]'); if (!btn) return;
    const v = state.shorts.items[Number(btn.closest('.short').dataset.idx)]; if (!v) return;
    if (btn.dataset.rail === 'share') shareVideo(v);
    if (btn.dataset.rail === 'save') { await toggleFavorite(v); }
    if (btn.dataset.rail === 'comments') openShortComments(v);
    if (btn.dataset.rail === 'auto') {
      SP.auto = !SP.auto; localStorage.setItem('vh-shorts-auto', SP.auto ? '1' : '0');
      qsa('[data-rail="auto"]', listEl).forEach((n) => n.classList.toggle('on', SP.auto));
      toast(SP.auto ? 'Автопрокрутка включена: после конца ролика — следующий' : 'Автопрокрутка выключена: ролик повторяется');
    }
    if (btn.dataset.rail === 'more') openCardMenu(v.videoId, btn);
  });
  function syncShortsRail() {
    qsa('.short', feedEl).forEach((n) => {
      const v = state.shorts.items[Number(n.dataset.idx)];
      n.querySelector('[data-rail="save"]')?.classList.toggle('on', !!v && state.favoriteIds.has(v.videoId));
    });
  }
  async function openShortComments(v) {
    openSheet(v.commentCount ? `Комментарии · ${compact(v.commentCount)}` : 'Комментарии', '<div class="spinner"></div>', { side: true });
    let token = null;
    const load = async (append) => {
      try {
        const data = await fetchComments(v.videoId, token, 'relevance');
        token = data.nextPageToken || null;
        const html = (data.items || []).map(commentHtml).join('');
        const body = $('sheetBody');
        body.querySelector('.spinner')?.remove(); body.querySelector('.sheet-more')?.remove();
        if (!append && !html) body.innerHTML = `<p class="muted">${data.disabled ? 'Комментарии отключены.' : 'Комментариев пока нет.'}</p>`;
        else body.insertAdjacentHTML('beforeend', html);
        if (token) {
          body.insertAdjacentHTML('beforeend', '<button class="btn btn-tonal more-btn sheet-more">Показать ещё</button>');
          body.querySelector('.sheet-more').addEventListener('click', () => load(true));
        }
      } catch (err) { $('sheetBody').innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
    };
    load(false);
  }

  // ---------------------------------------------------------------- Library feeds
  const FEEDS = {
    history: { title: 'История', sub: 'Видео, которые ты открывал в VideoHub', icon: 'history', path: '/api/history', layout: 'list', empty: 'История просмотров пуста' },
    'watch-later': { title: 'Смотреть позже', sub: 'Твой список VideoHub', icon: 'clock', path: '/api/watch-later', layout: 'grid', empty: 'Список «Смотреть позже» пуст' },
    favorites: { title: 'Избранное', sub: 'Сохранённые видео VideoHub', icon: 'star', path: '/api/favorites', layout: 'grid', empty: 'В избранном пока ничего нет' },
    liked: { title: 'Понравившиеся на YouTube', sub: 'Видео, которым ты поставил лайк на YouTube', icon: 'like', path: '/api/youtube/liked', layout: 'grid', oauth: true, empty: 'Понравившихся видео не найдено' },
    'liked-videohub': { title: 'Понравившиеся в VideoHub', sub: 'Твои оценки внутри VideoHub', icon: 'like', path: '/api/reactions/liked', layout: 'grid', empty: 'Пока нет лайков в VideoHub' },
    subscriptions: { title: 'Подписки', sub: 'Каналы, на которые ты подписан на YouTube', icon: 'subs', oauth: true },
    playlists: { title: 'Плейлисты', sub: 'Коллекции VideoHub и плейлисты YouTube', icon: 'playlist' },
    'my-videos': { title: 'Мои видео', sub: 'Ролики, опубликованные на твоём YouTube-канале · только чтение', icon: 'library', path: '/api/youtube/my-videos', layout: 'grid', oauth: true, empty: 'На канале пока нет опубликованных видео' },
  };
  function connectPrompt(f) {
    if (!state.account) return emptyHtml(f.icon, 'Войди в аккаунт', 'Войди через Google, чтобы видеть данные YouTube.', '<a class="btn btn-accent" href="#/account">Войти</a>');
    return emptyHtml(f.icon, 'Подключи Google / YouTube', 'После подключения Google здесь появятся твои данные YouTube. Лайки и подписки выполняются только по твоему явному нажатию и с разрешения Google.', '<a class="btn btn-accent" href="#/account">Подключить</a>');
  }
  async function renderFeed(kind, params = {}) {
    state.feed = { kind, token: null, params };
    const f = FEEDS[kind] || {};
    $('feedTitle').textContent = f.title || '';
    $('feedSubtitle').textContent = f.sub || '';
    $('feedChips').classList.add('hidden');
    $('feedMore').classList.add('hidden');
    const body = $('feedBody');
    if (kind === 'playlist') return renderPlaylist(params.list, params.title);
    if (f.oauth && !state.googleConnected) { body.innerHTML = connectPrompt(f); return; }
    if (kind === 'subscriptions') return renderSubscriptions();
    if (kind === 'playlists') return renderPlaylists();
    body.innerHTML = f.layout === 'list' ? `<div class="list">${skeletonRows(5)}</div>` : `<div class="grid">${skeletonCards(8)}</div>`;
    await loadFeedPage(kind, false);
  }
  async function loadFeedPage(kind, append) {
    const f = FEEDS[kind]; const body = $('feedBody');
    try {
      const tokenParam = append && state.feed.token ? `?page_token=${encodeURIComponent(state.feed.token)}` : '';
      const data = await api(f.path + tokenParam);
      if (state.feed.kind !== kind) return;
      let items = await enrichVideos(data.items || []);
      register(items);
      if (kind === 'favorites') state.favoriteIds = new Set(items.map((x) => x.videoId));
      if (kind === 'watch-later') state.laterIds = new Set(items.map((x) => x.videoId));
      if (!append) state.lastFeed = items; else state.lastFeed = state.lastFeed.concat(items);
      const html = items.map(f.layout === 'list' ? rowHtml : cardHtml).join('');
      if (!append) body.innerHTML = items.length ? `<div class="${f.layout === 'list' ? 'list' : 'grid'}">${html}</div>` : emptyHtml(f.icon, f.empty, '', '<a class="btn btn-tonal" href="#/">На главную</a>');
      else body.firstElementChild?.insertAdjacentHTML('beforeend', html);
      state.feed.token = data.nextPageToken || null;
      $('feedMore').classList.toggle('hidden', !state.feed.token);
      loadChannels(items.map((v) => v.channelId));
    } catch (err) {
      if (!append) body.innerHTML = emptyHtml(f.icon, 'Не удалось загрузить', err.message);
      else toast(err.message);
    }
  }
  $('feedMore').addEventListener('click', () => {
    const k = state.feed.kind;
    if (k === 'subscriptions') renderSubscriptions(true);
    else if (k === 'channel') renderChannel(state.feed.params.channelId, true, state.feed.params.tab || 'videos');
    else if (k === 'playlist') renderPlaylist(state.feed.params.list, state.feed.params.title, true);
    else if (k === 'playlists') renderPlaylists(true);
    else loadFeedPage(k, true);
  });

  async function renderChannel(channelId, append = false, tab = 'videos') {
    if (!CHANNEL_ID_RE.test(String(channelId || ''))) { location.hash = '#/'; return; }
    if (!['videos', 'shorts', 'playlists'].includes(tab)) tab = 'videos';
    if (append && state.channelPage.loading) return;
    if (!append && state.channelPage.loading && state.channelPage.channelId === channelId && state.channelPage.tab === tab) return;
    if (!append) {
      state.feed = { kind: 'channel', token: null, params: { channelId, tab } };
      state.channelPage = { channelId, profile: null, subscribed: null, loading: false, tab };
      $('feedTitle').textContent = 'Канал';
      $('feedSubtitle').textContent = '';
      $('feedChips').classList.add('hidden');
      $('feedMore').classList.add('hidden');
      $('feedBody').innerHTML = '<div class="spinner"></div>';
      window.scrollTo({ top: 0 });
    } else if (!state.feed.token) return;
    state.channelPage.loading = true;
    try {
      const token = append ? state.feed.token : null;
      const query = new URLSearchParams({ tab });
      if (token) query.set('pageToken', token);
      const data = await api(`/api/channel/${encodeURIComponent(channelId)}?${query.toString()}`);
      if (state.route?.name !== 'channel' || state.route.params.id !== channelId || state.channelPage.tab !== tab) return;
      const profile = data.channel || {};
      state.channelPage.profile = profile;
      if (state.googleConnected && !state.youtubeProfile) {
        try { state.youtubeProfile = (await api('/api/youtube/me')).channel || null; } catch (_) {}
      }
      const ownChannel = !!state.youtubeProfile?.channelId && state.youtubeProfile.channelId === channelId;
      $('feedTitle').textContent = decodeEntities(profile.title || 'Канал');
      $('feedSubtitle').textContent = profile.subscriberCount
        ? `${Number(profile.subscriberCount).toLocaleString('ru-RU')} подписчиков` : 'Канал YouTube';
      const items = data.items || [];
      if (tab !== 'playlists') register(items);
      const tabBar = `<nav class="channel-tabs" aria-label="Разделы канала">
        <button type="button" data-channel-tab="videos" class="${tab === 'videos' ? 'active' : ''}">Видео</button>
        <button type="button" data-channel-tab="shorts" class="${tab === 'shorts' ? 'active' : ''}">Shorts</button>
        <button type="button" data-channel-tab="playlists" class="${tab === 'playlists' ? 'active' : ''}">Плейлисты</button>
      </nav>`;
      const header = append ? '' : `<section class="channel-profile panel">
        <div class="channel-profile-top">
          ${profile.thumbnail ? `<img class="channel-profile-avatar" src="${esc(profile.thumbnail)}" alt="" referrerpolicy="no-referrer">` : `<div class="channel-profile-avatar lettered">${esc((profile.title || '?').trim()[0] || '?')}</div>`}
          <div class="channel-profile-copy"><h1>${esc(decodeEntities(profile.title || 'Канал'))}</h1>
            <p>${profile.subscriberCount ? `${Number(profile.subscriberCount).toLocaleString('ru-RU')} подписчиков` : 'Канал YouTube'}</p>
            ${profile.handle ? `<small>${esc(profile.handle.startsWith('@') ? profile.handle : `@${profile.handle}`)}</small>` : ''}
          </div>
          <button class="btn ${ownChannel ? 'btn-tonal' : 'btn-primary'}" id="channelSubscribeBtn" type="button" ${ownChannel || state.googleConnected ? 'disabled' : ''}>${ownChannel ? 'Мой канал' : state.googleConnected ? 'Проверяем подписку…' : 'Подписаться'}</button>
        </div>
        ${profile.description ? `<p class="channel-profile-description">${esc(decodeEntities(profile.description))}</p>` : ''}
        <a class="channel-external" href="${ytChannelUrl(channelId)}" target="_blank" rel="noopener noreferrer">Открыть на YouTube ↗</a>
      </section>${tabBar}`;
      const body = $('feedBody');
      let content = data.notice ? `<div class="feed-note channel-data-notice">${esc(data.notice)}</div>` : '';
      if (tab === 'playlists') {
        content += items.length || data.nextPageToken
          ? `<div class="playlist-grid channel-playlist-grid">${items.map((item) => playlistCard({
              href: `#/playlist?list=${encodeURIComponent(item.playlistId)}&title=${encodeURIComponent(item.title || 'Плейлист')}`,
              title: decodeEntities(item.title || 'Плейлист'), sub: `${decodeEntities(profile.title || 'Канал')} · ${item.itemCount || 0} видео`,
              thumb: item.thumbnail, count: item.itemCount || 0,
            })).join('')}</div>${!items.length ? '<p class="muted">На этой странице плейлисты не найдены. Загрузи следующую.</p>' : ''}`
          : `<p class="muted">На канале нет общедоступных плейлистов.</p>`;
      } else {
        content += items.length || data.nextPageToken
          ? `<div class="grid channel-video-grid">${items.map(cardHtml).join('')}</div>${!items.length ? '<p class="muted">На этой странице подходящих видео нет. Загрузи следующую.</p>' : ''}`
          : `<p class="muted">${tab === 'shorts' ? 'Shorts на этом канале не найдены. YouTube Data API не предоставляет отдельный признак Shorts, поэтому VideoHub отбирает ролики длительностью до 3 минут.' : 'На канале пока нет доступных видео.'}</p>`;
      }
      if (!append) body.innerHTML = header + content;
      else {
        const selector = tab === 'playlists' ? '.channel-playlist-grid' : '.channel-video-grid';
        const html = tab === 'playlists'
          ? items.map((item) => playlistCard({
              href: `#/playlist?list=${encodeURIComponent(item.playlistId)}&title=${encodeURIComponent(item.title || 'Плейлист')}`,
              title: decodeEntities(item.title || 'Плейлист'), sub: `${decodeEntities(profile.title || 'Канал')} · ${item.itemCount || 0} видео`,
              thumb: item.thumbnail, count: item.itemCount || 0,
            })).join('')
          : items.map(cardHtml).join('');
        body.querySelector(selector)?.insertAdjacentHTML('beforeend', html);
      }
      if (!append) body.querySelectorAll('[data-channel-tab]').forEach((button) => {
        button.addEventListener('click', () => {
          location.hash = `#/channel/${encodeURIComponent(channelId)}?tab=${encodeURIComponent(button.dataset.channelTab)}`;
        });
      });
      state.feed.token = data.nextPageToken || null;
      $('feedMore').classList.toggle('hidden', !state.feed.token);
      if (tab !== 'playlists') loadChannels(items.map((item) => item.channelId));
      if (!append) {
        const button = $('channelSubscribeBtn');
        if (ownChannel) {
          if (button) { button.textContent = 'Мой канал'; button.disabled = true; button.classList.add('btn-tonal'); }
        } else if (state.googleConnected) {
          try {
            const status = await api(`/api/youtube/subscription-status?channel_id=${encodeURIComponent(channelId)}`);
            if (state.route?.name === 'channel' && state.route.params.id === channelId) {
              state.channelPage.subscribed = !!status.subscribed;
              if (status.subscription) {
                state.subs = state.subs || [];
                if (!state.subs.some((item) => item.channelId === channelId)) state.subs.push(status.subscription);
              } else if (state.subs) state.subs = state.subs.filter((item) => item.channelId !== channelId);
              if (button) {
                button.textContent = status.subscribed ? 'Вы подписаны' : 'Подписаться';
                button.classList.toggle('btn-tonal', !!status.subscribed);
                button.classList.toggle('btn-primary', !status.subscribed);
                button.disabled = false;
              }
              renderSideSubs();
            }
          } catch (_) {
            if (button) { button.textContent = state.subs?.some((item) => item.channelId === channelId) ? 'Вы подписаны' : 'Подписаться'; button.disabled = false; }
          }
        } else if (button) {
          button.textContent = 'Подписаться';
          button.disabled = false;
        }
        button?.addEventListener('click', toggleChannelPageSubscription);
      }
    } catch (err) {
      if (!append) $('feedBody').innerHTML = emptyHtml('subs', 'Не удалось открыть канал', err.message, '<a class="btn btn-tonal" href="#/">На главную</a>');
      else toast(err.message);
    } finally {
      if (state.channelPage.channelId === channelId && state.channelPage.tab === tab) state.channelPage.loading = false;
    }
  }

  async function toggleChannelPageSubscription(event) {
    const button = event.currentTarget;
    const channelId = state.channelPage.channelId;
    const profile = state.channelPage.profile || {};
    if (!CHANNEL_ID_RE.test(String(channelId || ''))) return;
    if (!state.googleConnected) {
      toast('Сначала подключи Google / YouTube в разделе «Аккаунт».');
      location.hash = '#/account';
      return;
    }
    if (!state.googleWriteEnabled) {
      toast('Переподключи Google / YouTube и разреши управление подписками.');
      startOAuth('google');
      return;
    }
    button.disabled = true;
    try {
      let current = state.channelPage.subscribed;
      if (current === null) {
        const status = await api(`/api/youtube/subscription-status?channel_id=${encodeURIComponent(channelId)}`);
        current = !!status.subscribed;
      }
      const data = current
        ? await api(`/api/youtube/subscriptions/${encodeURIComponent(channelId)}`, { method: 'DELETE' })
        : await api('/api/youtube/subscriptions', { method: 'POST', body: JSON.stringify({ channelId, channelTitle: profile.title || 'Канал' }) });
      state.channelPage.subscribed = !!data.subscribed;
      state.subs = state.subs || [];
      if (state.channelPage.subscribed) {
        if (!state.subs.some((item) => item.channelId === channelId)) state.subs.push(data.subscription || { channelId, title: profile.title || 'Канал', thumbnail: profile.thumbnail || '' });
      } else state.subs = state.subs.filter((item) => item.channelId !== channelId);
      button.textContent = state.channelPage.subscribed ? 'Вы подписаны' : 'Подписаться';
      button.classList.toggle('btn-tonal', state.channelPage.subscribed);
      button.classList.toggle('btn-primary', !state.channelPage.subscribed);
      if (state.watch.video?.channelId === channelId) {
        state.watch.subscribed = state.channelPage.subscribed;
        paintOwner(state.watch.video);
      }
      renderSideSubs();
      toast(state.channelPage.subscribed ? 'Ты подписался на канал' : 'Подписка отменена');
    } catch (err) {
      toast(err.message);
      if (err.status === 403) state.googleWriteEnabled = false;
    } finally { button.disabled = false; }
  }

  async function fetchSubscriptions(append = false) {
    const data = await api(`/api/youtube/subscriptions${append && state.feed.token ? `?page_token=${encodeURIComponent(state.feed.token)}` : ''}`);
    const items = data.items || [];
    state.subs = append ? (state.subs || []).concat(items) : items;
    items.forEach((c) => { if (c.channelId && !channelCache.get(c.channelId)) channelCache.set(c.channelId, { channelId: c.channelId, title: c.title, thumbnail: c.thumbnail }); });
    if (state.watch.video) paintOwner(state.watch.video);
    return data;
  }
  async function renderSubscriptions(append = false) {
    const body = $('feedBody');
    if (!append) body.innerHTML = '<div class="spinner"></div>';
    try {
      const data = await fetchSubscriptions(append);
      if (state.feed.kind !== 'subscriptions') return;
      const html = (data.items || []).map((c) => `<a class="channel-card" href="${appChannelUrl(c.channelId)}">${avatarHtml(c.channelId, c.title)}<b>${esc(decodeEntities(c.title))}</b><small>Открыть канал</small></a>`).join('');
      if (!append) body.innerHTML = html ? `<div class="channels">${html}</div>` : emptyHtml('subs', 'Подписок пока нет');
      else body.querySelector('.channels')?.insertAdjacentHTML('beforeend', html);
      state.feed.token = data.nextPageToken || null;
      $('feedMore').classList.toggle('hidden', !state.feed.token);
      renderSideSubs();
    } catch (err) { if (!append) body.innerHTML = emptyHtml('subs', 'Не удалось загрузить подписки', err.message); else toast(err.message); }
  }
  function renderSideSubs() {
    const node = $('sideSubs');
    if (!state.googleConnected) { node.innerHTML = '<p class="side-hint">Подключи Google / YouTube, чтобы видеть подписки.</p>'; return; }
    if (!state.subs) { node.innerHTML = ''; return; }
    node.innerHTML = state.subs.slice(0, 7).map((c) => `<a class="side-link" href="${appChannelUrl(c.channelId)}">${avatarHtml(c.channelId, c.title)}<span style="overflow:hidden;text-overflow:ellipsis">${esc(decodeEntities(c.title))}</span></a>`).join('')
      + (state.subs.length > 7 ? '<a class="side-link" href="#/feed/subscriptions"><svg class="ic"><use href="#i-down"/></svg><span>Все подписки</span></a>' : '');
  }

  function playlistCard({ href, title, sub, thumb, count }) {
    return `<a class="playlist-card" href="${href}"><div class="thumb">${thumb ? `<img src="${esc(thumb)}" alt="" loading="lazy">` : ''}<span class="pl-count">${icon('playlist')}${count ?? ''}</span></div><b>${esc(title)}</b><small>${esc(sub)}</small></a>`;
  }
  async function renderPlaylists(append = false) {
    const body = $('feedBody');
    if (!append) body.innerHTML = '<div class="spinner"></div>';
    const local = [];
    if (!append) {
      try {
        const [later, fav] = await Promise.all([api('/api/watch-later'), api('/api/favorites')]);
        state.laterIds = new Set((later.items || []).map((x) => x.videoId));
        state.favoriteIds = new Set((fav.items || []).map((x) => x.videoId));
        local.push(playlistCard({ href: '#/feed/watch-later', title: 'Смотреть позже', sub: 'VideoHub · личный список', thumb: later.items?.[0] && thumbFor(later.items[0]), count: later.items?.length || 0 }));
        local.push(playlistCard({ href: '#/feed/favorites', title: 'Избранное', sub: 'VideoHub · личный список', thumb: fav.items?.[0] && thumbFor(fav.items[0]), count: fav.items?.length || 0 }));
      } catch (_) {}
    }
    let yt = '', ytNote = '';
    if (state.googleConnected) {
      try {
        const data = await api(`/api/youtube/playlists${append && state.feed.token ? `?page_token=${encodeURIComponent(state.feed.token)}` : ''}`);
        yt = (data.items || []).map((p) => playlistCard({ href: `#/playlist?list=${encodeURIComponent(p.playlistId)}&title=${encodeURIComponent(p.title)}`, title: decodeEntities(p.title), sub: 'YouTube · плейлист', thumb: p.thumbnail, count: p.itemCount })).join('');
        state.feed.token = data.nextPageToken || null;
        $('feedMore').classList.toggle('hidden', !state.feed.token);
      } catch (err) { ytNote = `<p class="muted">Плейлисты YouTube: ${esc(err.message)}</p>`; }
    } else if (!append) {
      ytNote = `<div class="feed-note">Подключи Google / YouTube в <a href="#/account" style="color:var(--accent)">аккаунте</a>, чтобы видеть свои плейлисты YouTube.</div>`;
    }
    if (state.feed.kind !== 'playlists') return;
    if (append) { body.querySelector('.playlist-grid')?.insertAdjacentHTML('beforeend', yt); return; }
    body.innerHTML = `${ytNote}<div class="playlist-grid">${local.join('')}${yt}</div>`;
  }
  async function renderPlaylist(listId, title, append = false) {
    const body = $('feedBody');
    $('feedTitle').textContent = title || 'Плейлист';
    $('feedSubtitle').textContent = 'Плейлист YouTube';
    if (!append) body.innerHTML = `<div class="list compact">${skeletonRows(6)}</div>`;
    try {
      const tokenParam = append && state.feed.token ? `?pageToken=${encodeURIComponent(state.feed.token)}` : '';
      let data;
      try {
        data = await api(`/api/public/playlist/${encodeURIComponent(listId)}${tokenParam}`);
      } catch (publicError) {
        if (!state.googleConnected) throw publicError;
        data = await api(`/api/youtube/playlist-items?playlist_id=${encodeURIComponent(listId)}${append && state.feed.token ? `&page_token=${encodeURIComponent(state.feed.token)}` : ''}`);
      }
      const items = await enrichVideos(data.items || []);
      register(items);
      state.lastFeed = append ? state.lastFeed.concat(items) : items;
      const html = items.map(rowHtml).join('');
      if (!append) body.innerHTML = html ? `<div class="list compact">${html}</div>` : emptyHtml('playlist', 'Плейлист пуст');
      else body.querySelector('.list')?.insertAdjacentHTML('beforeend', html);
      state.feed.token = data.nextPageToken || null;
      $('feedMore').classList.toggle('hidden', !state.feed.token);
      loadChannels(items.map((v) => v.channelId));
    } catch (err) { body.innerHTML = emptyHtml('playlist', 'Не удалось загрузить плейлист', err.message); }
  }

  // "You" hub (mobile library)
  async function renderYou() {
    const a = state.account;
    let youtubeChannel = null;
    if (state.googleConnected) {
      try {
        const profileData = await api('/api/youtube/me');
        youtubeChannel = profileData.channel || null;
        state.youtubeProfile = youtubeChannel;
      } catch (_) {
        youtubeChannel = state.youtubeProfile;
      }
    }
    $('youHead').innerHTML = youtubeChannel
      ? `${youtubeChannel.thumbnail ? `<img class="avatar avatar-xl" src="${esc(youtubeChannel.thumbnail)}" alt="" referrerpolicy="no-referrer">` : `<span class="avatar avatar-xl lettered">${esc((youtubeChannel.title || '?').trim()[0] || '?')}</span>`}<div><h1>${esc(decodeEntities(youtubeChannel.title || 'Мой канал'))}</h1><span class="muted">${esc(youtubeChannel.handle ? (youtubeChannel.handle.startsWith('@') ? youtubeChannel.handle : `@${youtubeChannel.handle}`) : 'Твой YouTube-канал')}</span><br><a class="btn btn-tonal" href="${appChannelUrl(youtubeChannel.channelId)}">Открыть мой канал</a> <a class="btn btn-outline" href="#/account">Аккаунт VideoHub</a></div>`
      : state.googleConnected
        ? `<span class="avatar avatar-xl">${icon('user')}</span><div><h1>Профиль YouTube недоступен</h1><span class="muted">Не удалось получить название и аватар канала. Данные Google не подставляются вместо YouTube.</span><br><a class="btn btn-tonal" href="#/account">Настройки подключения</a></div>`
        : a
          ? `${accountAvatarMarkup(a, 'avatar avatar-xl')}<div><h1>${esc(a.display_name || a.username || 'Аккаунт')}</h1><span class="muted">${esc(a.username ? '@' + a.username : a.email || '')}</span><br><a class="btn btn-tonal" href="#/account">Управление аккаунтом</a></div>`
          : `<span class="avatar avatar-xl">${icon('user')}</span><div><h1>Гость</h1><span class="muted">Войди, чтобы синхронизировать библиотеку</span><br><a class="btn btn-accent" href="#/account">Войти</a></div>`;
    const shelves = [['history', '/api/history'], ['watch-later', '/api/watch-later'], ['favorites', '/api/favorites'], ['liked-videohub', '/api/reactions/liked']];
    $('youShelves').innerHTML = shelves.map(([k]) => `<section class="shelf"><div class="shelf-head"><h2>${icon(FEEDS[k].icon)}${FEEDS[k].title}</h2><a class="btn btn-outline" href="#/feed/${k}">Все</a></div><div class="shelf-row" id="shelf-${k}"><div class="sk sk-thumb"></div><div class="sk sk-thumb"></div></div></section>`).join('')
      + `<section class="shelf"><div class="shelf-head"><h2>${icon('library')}Мои видео</h2><a class="btn btn-outline" href="#/feed/my-videos">Открыть</a></div><p class="muted">Твои опубликованные ролики на YouTube · только просмотр</p></section>`
      + `<section class="shelf"><div class="shelf-head"><h2>${icon('playlist')}Плейлисты</h2><a class="btn btn-outline" href="#/feed/playlists">Все</a></div></section>`
      + `<section class="shelf"><div class="shelf-head"><h2>${icon('like')}Понравившиеся на YouTube</h2><a class="btn btn-outline" href="#/feed/liked">Открыть</a></div></section>`;
    await Promise.all(shelves.map(async ([k, path]) => {
      try {
        const data = await api(path);
        const items = await enrichVideos((data.items || []).slice(0, 12));
        register(items);
        if (k === 'favorites') state.favoriteIds = new Set((data.items || []).map((x) => x.videoId));
        if (k === 'watch-later') state.laterIds = new Set((data.items || []).map((x) => x.videoId));
        $(`shelf-${k}`).innerHTML = items.length ? items.map(cardHtml).join('') : `<p class="muted">${FEEDS[k].empty}</p>`;
      } catch (err) { const n = $(`shelf-${k}`); if (n) n.innerHTML = `<p class="muted">${esc(err.message)}</p>`; }
    }));
  }

  // ---------------------------------------------------------------- Account
  function setAuthMode(mode) {
    state.authMode = mode;
    qsa('[data-auth-mode]').forEach((b) => b.classList.toggle('active', b.dataset.authMode === mode));
    $('accountSubmit').textContent = mode === 'register' ? 'Создать аккаунт' : 'Войти';
    $('accountPassword').autocomplete = mode === 'register' ? 'new-password' : 'current-password';
  }
  qsa('[data-auth-mode]').forEach((b) => b.addEventListener('click', () => setAuthMode(b.dataset.authMode)));
  $('accountForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const payload = { username: $('accountUsername').value.trim(), password: $('accountPassword').value };
    $('accountSubmit').disabled = true;
    try {
      await api(state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login', { method: 'POST', body: JSON.stringify(payload) });
      $('accountPassword').value = '';
      toast(state.authMode === 'register' ? 'Аккаунт VideoHub создан' : 'Вход выполнен');
      await refreshAccount();
      await loadLibraryIds();
    } catch (err) { toast(err.message); }
    finally { $('accountSubmit').disabled = false; }
  });
  let oauthPoll = null;
  async function startOAuth(provider) {
    const buttons = [$('googleLoginButton'), $('appleLoginButton'), $('googleConnectButton')];
    buttons.forEach((b) => { b.disabled = true; });
    try {
      // Google refuses sign-in inside embedded web views (Telegram), so in Telegram the
      // sign-in runs in the system browser and the Mini App picks up the session afterwards.
      const handoff = inTelegram;
      const data = await api(`/api/auth/${provider}/start`, { method: 'POST', body: JSON.stringify({ handoff }) });
      if (!handoff) { window.location.href = data.authUrl; return; }
      try { tg.openLink(data.authUrl, { try_instant_view: false }); } catch (_) { window.open(data.authUrl, '_blank'); }
      toast('Заверши вход в браузере и вернись в Telegram');
      clearInterval(oauthPoll);
      const started = Date.now();
      oauthPoll = setInterval(async () => {
        if (Date.now() - started > 10 * 60 * 1000) { clearInterval(oauthPoll); return; }
        try {
          const st = await api(`/api/auth/handoff/${encodeURIComponent(data.state)}`);
          if (st.status === 'done') {
            clearInterval(oauthPoll);
            toast(provider === 'google' ? 'Google подключён' : 'Вход через Apple выполнен');
            state.subs = null;
            await refreshAccount(); await loadLibraryIds();
          } else if (st.status === 'expired') clearInterval(oauthPoll);
        } catch (_) {}
      }, 2500);
    } catch (err) { toast(err.message); }
    finally { buttons.forEach((b) => { b.disabled = false; }); }
  }
  $('googleLoginButton').addEventListener('click', () => startOAuth('google'));
  $('appleLoginButton').addEventListener('click', () => startOAuth('apple'));
  $('googleConnectButton').addEventListener('click', () => startOAuth('google'));

  // ---------------------------------------------------------------- Session backup
  // Free Render has no persistent disk: a restart wipes SQLite and every login with it.
  // The server gives us an encrypted snapshot (account, Google link, likes, favourites…);
  // we keep it in Telegram CloudStorage (stored by Telegram, per user) or localStorage,
  // and hand it back if the server forgot us. The client cannot read or forge it.
  const Backup = {
    cloud() { try { return tg?.CloudStorage && tg.isVersionAtLeast?.('6.9') ? tg.CloudStorage : null; } catch (_) { return null; } },
    call(method, ...args) {
      const cs = this.cloud();
      return new Promise((resolve) => {
        if (!cs) { resolve(null); return; }
        const timer = setTimeout(() => resolve(null), 4000);
        try { cs[method](...args, (err, value) => { clearTimeout(timer); resolve(err ? null : value); }); }
        catch (_) { clearTimeout(timer); resolve(null); }
      });
    },
    async read() {
      const n = Number(await this.call('getItem', 'vh_bk_n')) || 0;
      if (n > 0 && n <= 10) {
        const keys = Array.from({ length: n }, (_, i) => `vh_bk_${i}`);
        const values = await this.call('getItems', keys);
        if (values && keys.every((k) => values[k])) return keys.map((k) => values[k]).join('');
      }
      try { return localStorage.getItem('vh-bk') || null; } catch (_) { return null; }
    },
    async write(blob) {
      try { localStorage.setItem('vh-bk', blob); } catch (_) {}
      if (!this.cloud()) return;
      const parts = blob.match(/.{1,4000}/gs) || [];
      if (parts.length > 10) return;
      for (let i = 0; i < parts.length; i += 1) await this.call('setItem', `vh_bk_${i}`, parts[i]);
      await this.call('setItem', 'vh_bk_n', String(parts.length));
    },
    async clear() {
      try { localStorage.removeItem('vh-bk'); } catch (_) {}
      if (!this.cloud()) return;
      await this.call('setItem', 'vh_bk_n', '0');
      await this.call('removeItems', Array.from({ length: 10 }, (_, i) => `vh_bk_${i}`));
    },
    lastSave: 0, restoring: null, restoreTried: false,
    async save(force = false) {
      if (!force && Date.now() - this.lastSave < 120000) return;
      this.lastSave = Date.now();
      try { const data = await api('/api/auth/backup'); if (data.blob) await this.write(data.blob); } catch (_) {}
    },
    async restore() {
      if (this.restoreTried) return false;
      this.restoreTried = true;
      const blob = await this.read();
      if (!blob) return false;
      try {
        const res = await api('/api/auth/restore', { method: 'POST', body: JSON.stringify({ blob }) });
        return !!res.ok && !!res.account;
      } catch (_) { return false; }
    },
  };
  setInterval(() => { if (localStorage.getItem('videohub-policy') === POLICY_VERSION) Backup.save(); }, 10 * 60 * 1000);
  document.addEventListener('visibilitychange', () => { if (document.hidden && localStorage.getItem('videohub-policy') === POLICY_VERSION) Backup.save(true); });

  async function refreshAccount() {
    const previousAccountId = state.account?.id || null;
    const previousGoogleConnected = state.googleConnected;
    try {
      let data = await api('/api/account');
      if (!data.authenticated && !previousAccountId && await Backup.restore()) {
        data = await api('/api/account');
        if (data.authenticated) toast('Вход восстановлен автоматически');
      }
      if (data.authenticated || initData) Backup.save(previousAccountId !== (data.account?.id || null));
      state.account = data.authenticated ? data.account : null;
      state.connections = data.connections || [];
      const googleConnection = state.connections.find((c) => c.provider === 'google');
      state.googleConnected = !!googleConnection;
      state.googleWriteEnabled = !!googleConnection?.youtube_write_enabled;
    } catch (err) {
      state.account = null; state.connections = []; state.googleConnected = false; state.googleWriteEnabled = false;
    }
    if (previousAccountId !== (state.account?.id || null) || previousGoogleConnected !== state.googleConnected) {
      state.subs = null;
      state.youtubeProfile = null;
      state.shorts.ratings = {};
      state.shorts.youtubeRatings = {};
      state.shorts.reactions = {};
    }
    if (!state.googleConnected) { state.subs = null; state.youtubeProfile = null; }
    if (state.googleConnected && !state.youtubeProfile) {
      try { state.youtubeProfile = (await api('/api/youtube/me')).channel || null; } catch (_) {}
    }
    if (!previousAccountId && state.account) playIntro();
    paintAccount();
    if (state.route?.name === 'you') renderYou();
    if (previousAccountId !== (state.account?.id || null)) {
      state.home.items = []; state.home.token = null;
      if (state.route?.name === 'home') {
        if (state.home.loading) state.home.reloadAfter = true;
        else loadHome('', '', false);
      }
    }
    if (state.googleConnected && !state.subs) fetchSubscriptions().then(renderSideSubs).catch(() => {});
    else renderSideSubs();
    if (state.googleConnected && state.watch.video) refreshWatchYouTubeState(state.watch.video);
    if (state.googleConnected && state.route?.name === 'channel' && state.channelPage.channelId) {
      const channelId = state.channelPage.channelId;
      api(`/api/youtube/subscription-status?channel_id=${encodeURIComponent(channelId)}`).then((status) => {
        if (state.route?.name !== 'channel' || state.channelPage.channelId !== channelId) return;
        state.channelPage.subscribed = !!status.subscribed;
        const button = $('channelSubscribeBtn');
        if (button) { button.textContent = status.subscribed ? 'Вы подписаны' : 'Подписаться'; button.classList.toggle('btn-tonal', !!status.subscribed); button.classList.toggle('btn-primary', !status.subscribed); button.disabled = false; }
      }).catch(() => {});
    }
  }
  function accountAvatarMarkup(account, classes = 'avatar') {
    if (!account) return `<span class="${classes}">${icon('user')}</span>`;
    const name = account.display_name || account.username || 'Аккаунт';
    const image = typeof account.avatar_url === 'string' && account.avatar_url.startsWith('https://')
      ? `<img src="${esc(account.avatar_url)}" alt="" referrerpolicy="no-referrer">`
      : esc((name[0] || '?').toUpperCase());
    return `<span class="${classes}${image.startsWith('<img') ? '' : ' lettered'}">${image}</span>`;
  }
  // Name and avatar shown in the top bar, menu and profile. When a YouTube channel is
  // connected, use that channel. The Google/Gmail profile is never shown here.
  function identityOf(a) {
    const yt = state.googleConnected ? state.youtubeProfile : null;
    if (yt?.title) {
      const title = decodeEntities(yt.title);
      const handle = yt.handle ? (yt.handle.startsWith('@') ? yt.handle : `@${yt.handle}`) : '';
      return { name: title, sub: handle, avatarSource: { display_name: title, avatar_url: yt.thumbnail || '' } };
    }
    const handle = a.username || '';
    return { name: handle || 'Аккаунт', sub: handle ? `@${handle}` : '', avatarSource: { display_name: handle || 'Аккаунт', avatar_url: '' } };
  }
  function paintAccount() {
    const a = state.account;
    $('accountSignedOut').classList.toggle('hidden', !!a);
    $('accountSignedIn').classList.toggle('hidden', !a);
    $('menuLogout').classList.toggle('hidden', !a);
    const who = a ? identityOf(a) : { name: 'Гость', sub: 'Войди, чтобы синхронизировать', avatarSource: null };
    $('topAvatar').outerHTML = accountAvatarMarkup(who.avatarSource, 'avatar').replace('class="avatar', 'id="topAvatar" class="avatar');
    $('menuAvatar').outerHTML = accountAvatarMarkup(who.avatarSource, 'avatar avatar-lg').replace('class="avatar', 'id="menuAvatar" class="avatar');
    $('menuName').textContent = who.name;
    $('menuSub').textContent = who.sub;
    if (!a) return;
    $('profileAvatar').outerHTML = accountAvatarMarkup(who.avatarSource, 'avatar avatar-xl').replace('class="avatar', 'id="profileAvatar" class="avatar');
    $('profileName').textContent = who.name;
    $('profileUsername').textContent = a.username ? `Имя пользователя: @${a.username}` : 'Имя пользователя не задано';
    $('profileEmail').textContent = who.sub || 'Аккаунт VideoHub · синхронизация включена';
    $('connectionList').innerHTML = state.connections.length ? state.connections.map((c) => `
      <div class="conn">${c.provider === 'google' ? GOOGLE_SVG : APPLE_SVG}
      <span><b>${c.provider === 'google' ? 'Google / YouTube' : 'Apple'}</b><small>${esc(c.email || c.display_name || 'Подключено')}</small></span>
      <em>${icon('check')}Подключено</em></div>`).join('') : '<p class="hint">Пока не подключено ни одного внешнего аккаунта.</p>';
    $('googleConnectLabel').textContent = state.googleConnected ? 'Переподключить Google / YouTube' : 'Подключить Google / YouTube';
    $('disconnectGoogleButton').classList.toggle('hidden', !state.googleConnected);
  }
  async function logout() {
    try {
      await api('/api/auth/logout', { method: 'POST', body: '{}' });
      await Backup.clear(); Backup.restoreTried = true;
      toast('Вы вышли из аккаунта'); state.subs = null;
      await refreshAccount(); await loadLibraryIds();
    } catch (err) { toast(err.message); }
  }
  $('logoutButton').addEventListener('click', logout);
  $('menuLogout').addEventListener('click', () => { $('accountPopover').classList.add('hidden'); logout(); });
  $('disconnectGoogleButton').addEventListener('click', async () => {
    try { await api('/api/youtube/disconnect', { method: 'POST', body: '{}' }); toast('Google / YouTube отключён'); state.subs = null; await refreshAccount(); Backup.save(true); }
    catch (err) { toast(err.message); }
  });
  $('deleteAccountButton').addEventListener('click', async () => {
    if (!window.confirm('Удалить аккаунт VideoHub, избранное, «Смотреть позже», историю и заметки? Это действие нельзя отменить.')) return;
    try { await api('/api/account', { method: 'DELETE' }); await Backup.clear(); Backup.restoreTried = true; toast('Аккаунт и данные VideoHub удалены'); state.subs = null; await refreshAccount(); await loadLibraryIds(); }
    catch (err) { toast(err.message); }
  });

  async function loadLibraryIds() {
    try { const f = await api('/api/favorites'); state.favoriteIds = new Set((f.items || []).map((x) => x.videoId)); } catch (_) {}
    try { const l = await api('/api/watch-later'); state.laterIds = new Set((l.items || []).map((x) => x.videoId)); } catch (_) {}
  }

  // ---------------------------------------------------------------- Router
  function parseRoute() {
    const raw = location.hash.replace(/^#/, '') || '/';
    const [path, query = ''] = raw.split('?');
    const params = Object.fromEntries(new URLSearchParams(query));
    const parts = path.split('/').filter(Boolean);
    if (!parts.length) return { name: 'home', params };
    if (parts[0] === 'results') return { name: 'results', params };
    if (parts[0] === 'watch') return { name: 'watch', params };
    if (parts[0] === 'channel') return { name: 'channel', params: { ...params, id: parts[1] || '' } };
    if (parts[0] === 'shorts') return { name: 'shorts', params: { ...params, id: parts[1] } };
    if (parts[0] === 'account') return { name: 'account', params };
    if (parts[0] === 'playlist') return { name: 'feed', params: { ...params, kind: 'playlist' } };
    if (parts[0] === 'feed' && parts[1] === 'you') return { name: 'you', params };
    if (parts[0] === 'feed' && FEEDS[parts[1]]) return { name: 'feed', params: { ...params, kind: parts[1] } };
    return { name: 'home', params };
  }
  function navKey(route) {
    if (route.name === 'feed') return route.params.kind === 'playlist' ? 'playlists' : route.params.kind;
    return route.name;
  }
  let lastRouteName = null;
  function handleRoute() {
    const route = parseRoute();
    const prev = state.route;
    state.route = route;
    closeSheet(); closeCardMenu(); closeDrawer();
    document.body.classList.remove('search-active');

    // leaving pages that own players
    if (prev?.name === 'watch' && route.name !== 'watch') { stopWatchTracking(); stopMain(); renderLiveChat(null); }
    $('channelSearchForm').classList.toggle('hidden', route.name !== 'channel');
    if (prev?.name === 'shorts' && route.name !== 'shorts') deactivateShort();

    const visibleView = route.name === 'channel' ? 'feed' : route.name;
    qsa('.view').forEach((v) => v.classList.toggle('active', v.dataset.view === visibleView));
    document.body.classList.toggle('route-watch', route.name === 'watch');
    document.body.classList.toggle('route-shorts', route.name === 'shorts');
    const key = navKey(route);
    const mobileYou = ['history', 'watch-later', 'favorites', 'liked', 'liked-videohub', 'playlists', 'my-videos', 'account', 'you'].includes(key);
    qsa('[data-route]').forEach((a) => a.classList.toggle('active', a.dataset.route === key || (a.classList.contains('bn-item') && a.dataset.route === 'you' && mobileYou)));
    if (route.name !== 'watch') document.title = 'VideoHub';

    // Telegram back button
    if (tg?.BackButton) { try { route.name === 'home' ? tg.BackButton.hide() : tg.BackButton.show(); } catch (_) {} }

    switch (route.name) {
      case 'home':
        if (!state.home.items.length && !state.home.loading) loadHome('', '');
        else state.lastFeed = state.home.items;
        break;
      case 'results': {
        const channel = CHANNEL_ID_RE.test(route.params.channel || '') ? route.params.channel : '';
        const scopeChanged = channel !== (state.results.channel || '');
        state.results.channel = channel;
        if (route.params.q && (route.params.q !== state.results.q || scopeChanged || !state.results.items.length)) runSearch(route.params.q);
        else state.lastFeed = state.results.items;
        break;
      }
      case 'watch':
        if (route.params.v && /^[A-Za-z0-9_-]{11}$/.test(route.params.v)) {
          if (state.watch.video?.videoId !== route.params.v || prev?.name !== 'watch') openWatch(route.params.v);
        } else location.hash = '#/';
        break;
      case 'shorts': {
        const id = route.params.id && /^[A-Za-z0-9_-]{11}$/.test(route.params.id) ? route.params.id : null;
        const fromSelf = prev?.name === 'shorts';
        if (fromSelf) break; // URL updated by the feed itself
        if (!state.shorts.loaded) loadShorts(false).then(() => {
          if (id && !state.shorts.items.some((x) => x.videoId === id)) insertShortFirst(id);
          else if (id) { const idx = state.shorts.items.findIndex((x) => x.videoId === id); scrollToShort(idx, false); setTimeout(() => activateShort(idx), 120); }
          else if (state.shorts.items.length) { scrollToShort(0, false); setTimeout(() => activateShort(0), 120); }
        });
        else if (id) insertShortFirst(id);
        else { const idx = Math.max(0, currentShortIndex()); scrollToShort(idx, false); setTimeout(() => activateShort(idx), 120); }
        setTimeout(() => feedEl.focus({ preventScroll: true }), 50);
        break;
      }
      case 'feed': renderFeed(route.params.kind, route.params); window.scrollTo({ top: 0 }); break;
      case 'channel': renderChannel(route.params.id, false, route.params.tab || 'videos'); break;
      case 'you': if (!mqMobile.matches) { location.replace('#/feed/history'); return; } renderYou(); break;
      case 'account': refreshAccount(); window.scrollTo({ top: 0 }); break;
      default: break;
    }
    lastRouteName = route.name;
  }
  window.addEventListener('hashchange', handleRoute);
  if (tg?.BackButton) { try { tg.BackButton.onClick(() => { if (history.length > 1) history.back(); else location.hash = '#/'; }); } catch (_) {} }

  // Hooks for the v9 feature module (static/v9.js).
  window.VH = Object.assign(window.VH || {}, {
    api, toast, state, registry, register, openVideo, openSheet, closeSheet, esc, icon, compact, viewsText,
    timeAgo, decodeEntities, thumbFor, rowHtml, cardHtml, enrichVideos, loadChannels, toPayload, $, qsa, tg,
    player: () => mainPlayer, shortsPlayer: () => SP.yt, haptic: (t = 'light') => { try { tg?.HapticFeedback?.impactOccurred(t); } catch (_) {} },
  });

  // ---------------------------------------------------------------- Boot
  async function init() {
    handleRoute();
    try {
      const status = await api('/api/status');
      state.status = status;
      $('statusText').textContent = status.ready ? `YouTube API · ${status.requestsPerUser} запросов/сутки на аккаунт · search.list: ${status.projectSearchLimit}/сутки на проект` : status.message;
      $('statusDot').classList.toggle('ok', !!status.ready);
      if (!status.ready) $('notifDot').classList.remove('hidden');
    } catch (err) { $('statusText').textContent = err.message; }
    await Promise.all([loadLibraryIds(), refreshAccount()]);
    if (!state.account || !state.googleConnected) $('notifDot').classList.remove('hidden');
    syncWatchButtons();
  }
  function setupPolicyGate() {
    const gate = $('policyGate'), checkbox = $('policyCheck'), accept = $('policyAccept');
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
