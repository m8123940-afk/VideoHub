"""Per-user recommendation ranking for VideoHub (v8).

Candidate videos come from the YouTube Data API (search, popular charts,
channel uploads). This module only builds a user profile from local signals and
ranks those candidates. It makes no network calls.

The design follows what YouTube publicly says about its own system: it is a
two-stage pipeline (candidate generation, then ranking) and it optimises for
viewer *satisfaction*, not raw clicks or minutes. The named signals are watch
history, search history, subscriptions, likes, dislikes, "Not interested",
"Don't recommend channel", and session context. For Shorts the strongest
signals are completion, re-watch (loops) and fast swipe-aways.

What this ranker does:

* Satisfaction score per watched video: watch ratio, completion, loops,
  likes, saves, minus skips, dislikes and "not interested".
* Long-term interests (slow decay) and short-term session interests (last
  ~3 hours, strong weight) are kept separately, so the feed reacts to what the
  user is watching *now* without forgetting stable interests.
* Ignored impressions: a video shown several times and never opened is pushed
  down, and a channel whose videos are repeatedly ignored loses affinity
  (an implicit "click-through rate" signal).
* Channel affinity with Bayesian smoothing (few signals = small effect).
* Preferred video length learnt from satisfied watches.
* Term matching is TF-IDF weighted over the candidate pool, so generic words
  that appear in every title do not dominate.
* Quality prior: smoothed like/view and comment/view rates plus popularity.
* Freshness with a soft half-life.
* Re-ranking with MMR diversity, a per-channel cap, and exploration slots
  (epsilon-greedy) so the feed keeps discovering new topics.
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from collections import Counter, defaultdict

_SCRIPTS = (
    ("cyr", re.compile(r"[\u0400-\u04FF]")),
    ("cjk", re.compile(r"[\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF]")),
    ("deva", re.compile(r"[\u0900-\u0DFF]")),
    ("arab", re.compile(r"[\u0600-\u06FF\u0750-\u077F]")),
    ("thai", re.compile(r"[\u0E00-\u0E7F]")),
    ("lat", re.compile(r"[A-Za-z]")),
)


def script_of(text: Any) -> str:
    """Dominant writing system of a title: cyr / lat / cjk / deva / arab / thai / other."""
    t = str(text or "")
    best, n_best = "other", 0
    for name, rx in _SCRIPTS:
        n = len(rx.findall(t))
        if name == "lat":
            n = n // 3  # latin letters appear in almost every title (brands, #shorts)
        if n > n_best:
            best, n_best = name, n
    return best
from datetime import datetime
from typing import Any

TOKEN_RE = re.compile(r"[a-zа-яёўқғҳ0-9]{2,}", re.IGNORECASE)
STOP_WORDS = {
    "the", "and", "for", "with", "this", "that", "from", "your", "you", "are", "was", "how", "what", "why", "who",
    "will", "can", "all", "new", "best", "top", "official", "video", "full", "part", "episode", "live", "shorts",
    "short", "vs", "my", "our", "his", "her", "its", "not", "but", "out", "get", "got", "one", "two", "day",
    "что", "как", "это", "для", "или", "при", "над", "под", "про", "видео", "новый", "новая", "новое", "новые",
    "лучший", "лучшие", "официальный", "официальная", "смотреть", "полная", "версия", "часть", "серия",
    "выпуск", "на", "по", "из", "за", "от", "до", "без", "все", "всё", "мой", "моя", "его", "ее", "её", "они",
    "мы", "ты", "он", "она", "этот", "эта", "так", "уже", "еще", "ещё", "когда", "где", "кто", "почему", "если",
    "только", "очень", "просто", "тут", "там", "вот", "бу", "ва", "учун", "билан", "uchun", "bilan", "va",
}
SESSION_WINDOW = 3 * 3600


def tokens(value: Any) -> list[str]:
    if not value:
        return []
    out = []
    for word in TOKEN_RE.findall(str(value)):
        w = word.casefold()
        if w not in STOP_WORDS and not w.isdigit():
            out.append(w)
    return out


# Backward-compatible private name used by older code/tests.
_tokens = tokens


def _decay(created_at: float, half_life_days: float = 30.0, now: float | None = None) -> float:
    now = now or time.time()
    age_days = max(0.0, (now - float(created_at or 0)) / 86400.0)
    return math.exp(-math.log(2) * age_days / half_life_days)


def _item(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(row.get("item_json") or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def duration_seconds(value: Any) -> int:
    match = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if not match:
        return 0
    d, h, m, s = (int(x or 0) for x in match.groups())
    return d * 86400 + h * 3600 + m * 60 + s


def duration_bucket(seconds: int) -> str:
    if seconds <= 0:
        return ""
    if seconds <= 180:
        return "short"
    if seconds <= 240:
        return "tiny"
    if seconds <= 1200:
        return "medium"
    if seconds <= 3600:
        return "long"
    return "xlong"


def _add_terms(counter: Counter[str], item: dict[str, Any], weight: float) -> None:
    if weight == 0:
        return
    for word in set(tokens(item.get("title"))):
        counter[word] += weight * 1.8
    for word in set(tokens(item.get("channelTitle"))):
        counter[word] += weight * 0.6
    for word in set(tokens(item.get("tags") and " ".join(item.get("tags") or []))):
        counter[word] += weight * 0.9
    for word in set(tokens(item.get("description"))[:60]):
        counter[word] += weight * 0.15


def build_profile(signals: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    now = now or time.time()
    long_terms: Counter[str] = Counter()
    session_terms: Counter[str] = Counter()
    negative: Counter[str] = Counter()
    pos_cat: Counter[str] = Counter()
    neg_cat: Counter[str] = Counter()
    channel_pos: Counter[str] = Counter()
    channel_neg: Counter[str] = Counter()
    channel_n: Counter[str] = Counter()
    length_pref: Counter[str] = Counter()
    hour_cat: Counter[str] = Counter()
    liked_ids: set[str] = set()
    disliked_ids: set[str] = set()
    ignored_channels: set[str] = set()
    watched_recent: set[str] = set()
    impressions: Counter[str] = Counter()
    opened: set[str] = set()
    impression_channel: dict[str, str] = {}
    subscribed = {str(r.get("channel_id")) for r in signals.get("subscriptions", []) if r.get("channel_id")}

    docs: dict[str, dict[str, Any]] = {}
    per_video: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    latest_rating: dict[str, tuple[str, float]] = {}

    for row in signals.get("events", []):
        vid = str(row.get("video_id") or "")
        if not vid:
            continue
        et = str(row.get("event_type") or "")
        t = float(row.get("created_at") or 0)
        if et in {"channel_visit", "subscribe"}:
            it = _item(row)
            cid = str(it.get("channelId") or "")
            if cid:
                w = (1.2 if et == "channel_visit" else 4.0) * _decay(t, 30, now)
                channel_pos[cid] += w
                channel_n[cid] += 0.5
                _add_terms(long_terms, {"title": it.get("channelTitle", "")}, 0.5 * w)
            continue
        if et == "impression":
            impressions[vid] += 1
            if vid not in impression_channel:
                impression_channel[vid] = str(_item(row).get("channelId") or "")
            continue
        item = docs.get(vid) or _item(row)
        docs[vid] = item
        pv = per_video[vid]
        pv["last"] = max(pv["last"], t)
        if et in {"open", "watch_progress", "completed"}:
            opened.add(vid)
        if et == "open":
            pv["opens"] += 1
        elif et == "watch_progress":
            pv["watched"] += max(0.0, float(row.get("watch_seconds") or 0))
            pv["duration"] = max(pv["duration"], float(row.get("duration_seconds") or 0))
        elif et == "completed":
            pv["completed"] += 1
        elif et == "loop":
            pv["loops"] += 1
        elif et == "skipped":
            pv["skipped"] += 1
        elif et == "not_interested":
            pv["not_interested"] = 1
        elif et == "channel_not_interested":
            cid = str(item.get("channelId") or "")
            if cid:
                ignored_channels.add(cid)
        elif et in {"liked", "disliked", "rating_removed"}:
            old = latest_rating.get(vid)
            if old is None or t >= old[1]:
                latest_rating[vid] = (et, t)

    # Local VideoHub reactions table is the source of truth for ratings (and survives backups).
    for row in signals.get("reactions", []):
        vid = str(row.get("video_id") or "")
        t = float(row.get("created_at") or 0)
        rating = "liked" if row.get("rating") == "like" else "disliked" if row.get("rating") == "dislike" else ""
        if vid and rating:
            old = latest_rating.get(vid)
            if old is None or t >= old[1]:
                latest_rating[vid] = (rating, t)
            docs.setdefault(vid, _item(row))
            per_video[vid]["last"] = max(per_video[vid]["last"], t)

    for vid, (rating, _t) in latest_rating.items():
        if rating == "liked":
            liked_ids.add(vid)
        elif rating == "disliked":
            disliked_ids.add(vid)

    # --- satisfaction per watched video ---
    for vid, pv in per_video.items():
        item = docs.get(vid, {})
        last = pv["last"]
        long_decay = _decay(last, 45, now)
        dur = pv["duration"] or duration_seconds(item.get("duration"))
        ratio = min(1.0, pv["watched"] / dur) if dur > 0 else 0.0
        sat = 0.0
        sat += 2.5 * max(0.0, ratio - 0.1)
        sat += min(3.0, pv["watched"] / 120.0)
        sat += 2.5 * min(1.0, pv["completed"])
        sat += 1.2 * min(3.0, pv["loops"])
        sat += 0.6 * max(0.0, min(3.0, pv["opens"] - 1))  # came back to it
        if vid in liked_ids:
            sat += 5.0
        neg = 0.0
        neg += 3.0 * min(2.0, pv["skipped"])
        neg += 9.0 * pv["not_interested"]
        if vid in disliked_ids:
            neg += 10.0
        cid = str(item.get("channelId") or "")
        cat = str(item.get("categoryId") or "")
        if sat > 0:
            _add_terms(long_terms, item, sat * long_decay)
            if now - last < SESSION_WINDOW:
                _add_terms(session_terms, item, sat)
            if cat:
                pos_cat[cat] += min(8.0, sat) * long_decay
                hour = datetime.fromtimestamp(last).hour
                hour_cat[f"{hour // 3}:{cat}"] += 1
            if cid:
                channel_pos[cid] += min(6.0, sat) * long_decay
            bucket = duration_bucket(int(dur))
            if bucket and sat >= 2:
                length_pref[bucket] += long_decay
        if neg > 0:
            _add_terms(negative, item, neg * _decay(last, 60, now))
            if cat:
                neg_cat[cat] += min(10.0, neg) * 0.5
            if cid:
                channel_neg[cid] += min(10.0, neg)
        if cid:
            channel_n[cid] += 1
        if now - last < 30 * 86400 and (pv["watched"] > 5 or pv["completed"] or pv["opens"]):
            watched_recent.add(vid)

    # Ignored impressions = implicit low click-through rate.
    ignored_impressions = {vid: n for vid, n in impressions.items() if vid not in opened and n >= 2}
    for vid, n in ignored_impressions.items():
        cid = impression_channel.get(vid)
        if cid:
            channel_neg[cid] += 0.35 * min(4, n)

    for row in signals.get("searches", []):
        age = _decay(float(row.get("last_used") or 0), 14, now)
        uses = min(6.0, max(1.0, float(row.get("uses") or 1)))
        weight = (1.4 + math.log1p(uses)) * age
        for word in tokens(row.get("query")):
            long_terms[word] += weight
        if now - float(row.get("last_used") or 0) < SESSION_WINDOW:
            for word in tokens(row.get("query")):
                session_terms[word] += 2.5

    for row in signals.get("history", []):
        try:
            item = json.loads(row.get("item_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            item = {}
        if isinstance(item, dict):
            w = 0.5 * _decay(float(row.get("watched_at") or 0), 21, now)
            if w > 0.04:
                _add_terms(long_terms, item, w)
    for item in signals.get("favorites", []):
        _add_terms(long_terms, item, 2.5)
        if item.get("channelId"):
            channel_pos[str(item["channelId"])] += 1.5
    for item in signals.get("watchLater", []):
        _add_terms(long_terms, item, 1.0)
    for row in signals.get("subscriptions", []):
        for word in tokens(row.get("title")):
            long_terms[word] += 0.2

    # Bayesian-smoothed channel affinity: (pos - neg) / (n + prior)
    affinity: dict[str, float] = {}
    for cid in set(channel_pos) | set(channel_neg):
        affinity[cid] = (channel_pos[cid] - channel_neg[cid]) / (channel_n[cid] + 2.0) * 2.0

    for term in signals.get("muted", []):
        for word in tokens(term):
            negative[word] += 40.0
            long_terms.pop(word, None)
            session_terms.pop(word, None)

    # Language profile: which writing systems the person actually watches.
    lang = Counter()
    for vid, pv in per_video.items():
        if pv["watched"] > 20 or pv["completed"] or vid in liked_ids:
            lang[script_of(docs.get(vid, {}).get("title"))] += 1
    lang_total = sum(lang.values())
    lang_share = {k: v / lang_total for k, v in lang.items()} if lang_total >= 3 else {}

    total_len = sum(length_pref.values())
    length_share = {k: v / total_len for k, v in length_pref.items()} if total_len >= 2 else {}

    return {
        "langShare": lang_share,
        "prefLang": str(signals.get("prefLang") or "ru"),
        "positive": long_terms,
        "session": session_terms,
        "negative": negative,
        "positiveCategories": pos_cat,
        "negativeCategories": neg_cat,
        "channelAffinity": affinity,
        "likedChannels": Counter({c: v for c, v in affinity.items() if v > 0}),
        "dislikedChannels": Counter({c: -v for c, v in affinity.items() if v < 0}),
        "ignoredChannels": ignored_channels,
        "subscribedChannels": subscribed,
        "likedIds": liked_ids,
        "dislikedIds": disliked_ids,
        "recentlyWatched": watched_recent,
        "ignoredImpressions": ignored_impressions,
        "lengthShare": length_share,
        "hourCategories": hour_cat,
        "hasSignals": bool(long_terms or negative or subscribed or affinity),
    }


def choose_topic(signals: dict[str, Any], profile: dict[str, Any], bucket: str = "") -> str:
    """Pick one search seed for this visit (search.list is expensive: 100 units).

    Session interests (what the user searched/watched in the last hours) win.
    Otherwise rotate across a few durable interests; stable within the bucket.
    """
    now = time.time()
    session = [w for w, v in profile.get("session", Counter()).most_common(4) if v >= 2.0]
    rng = random.Random(f"topic:{bucket}")
    if len(session) >= 2 and rng.random() < 0.6:
        return " ".join(session[:3])[:100]
    options: list[tuple[float, str]] = []
    for row in signals.get("searches", []):
        phrase = " ".join(str(row.get("query") or "").split()).strip()[:100]
        if len(phrase) < 2:
            continue
        last_used = float(row.get("last_used") or 0)
        age_days = max(0.0, (now - last_used) / 86400.0)
        uses = max(1, int(row.get("uses") or 1))
        if age_days > 21 or (uses < 2 and age_days > 1):
            continue
        score = (1.0 + math.log1p(min(uses, 8))) * _decay(last_used, 10, now)
        if score >= 0.6:
            options.append((score, phrase))
    options.sort(reverse=True)
    choices = [p for _s, p in options[:3]]
    terms = [w for w, v in profile["positive"].most_common(10) if v >= 0.3]
    if len(terms) >= 2:
        choices.append(" ".join(terms[:2])[:100])
        if len(terms) >= 4:
            choices.append(" ".join(terms[2:4])[:100])
    if not choices:
        return ""
    return rng.choice(choices)[:100]


def _wilson(pos: float, n: float, z: float = 1.64) -> float:
    if n <= 0:
        return 0.0
    phat = pos / n
    denom = 1 + z * z / n
    centre = phat + z * z / (2 * n)
    margin = z * math.sqrt((phat * (1 - phat) + z * z / (4 * n)) / n)
    return max(0.0, (centre - margin) / denom)


def _lang_score(item: dict[str, Any], profile: dict[str, Any]) -> float:
    sc = script_of(f"{item.get('title', '')} {item.get('channelTitle', '')}")
    pref = profile.get("prefLang", "ru")
    share = profile.get("langShare") or {}
    if pref == "any":
        return 0.0
    want = {"ru": "cyr", "uz": "lat", "en": "lat"}.get(pref, "cyr")
    s = 0.0
    if sc == want:
        s += 3.0
    elif sc == "cyr" and pref == "uz":
        s += 2.0  # many Uzbek channels write in Cyrillic or Russian
    elif sc in {"cjk", "deva", "arab", "thai"}:
        s -= 14.0 * (1.0 - min(1.0, share.get(sc, 0.0) * 4))
    elif sc == "lat" and pref == "ru":
        s -= 1.5 * (1.0 - min(1.0, share.get("lat", 0.0) * 2.5))
    return s


def _score(item: dict[str, Any], profile: dict[str, Any], idf: dict[str, float], seen_ids: set[str],
           base_index: int, kind: str, now: float, hour_slot: int) -> tuple[float, float]:
    """Return (score, uncertainty)."""
    vid = str(item.get("videoId") or "")
    title_t = set(tokens(item.get("title")))
    chan_t = set(tokens(item.get("channelTitle")))
    desc_t = set(tokens(item.get("description"))[:60])
    tag_t = set(tokens(" ".join(item.get("tags") or []))) if item.get("tags") else set()
    pos, neg, ses = profile["positive"], profile["negative"], profile["session"]

    rel = 0.0
    for w in title_t | chan_t | desc_t | tag_t:
        place = 1.35 if w in title_t else 0.8 if w in tag_t else 0.4 if w in chan_t else 0.12
        g = idf.get(w, 1.0)
        rel += min(pos[w], 8.0) * place * g
        rel += min(ses[w], 8.0) * place * g * 1.6
        rel -= min(neg[w], 10.0) * place * g * 1.4
    rel /= math.sqrt(max(4, len(title_t) + 0.3 * len(desc_t)))
    score = rel * 2.2

    score += _lang_score(item, profile)

    cid = str(item.get("channelId") or "")
    aff = profile["channelAffinity"].get(cid, 0.0)
    score += max(-7.0, min(5.5, aff))
    if cid in profile["subscribedChannels"]:
        score += 2.5
    known_channel = cid in profile["channelAffinity"] or cid in profile["subscribedChannels"]

    cat = str(item.get("categoryId") or "")
    if cat:
        score += min(5.0, profile["positiveCategories"][cat]) * 0.7
        score -= min(6.0, profile["negativeCategories"][cat]) * 0.7
        score += min(1.0, profile["hourCategories"].get(f"{hour_slot}:{cat}", 0) * 0.25)

    if vid in profile["likedIds"]:
        score += 1.0
    if vid in profile["dislikedIds"]:
        score -= 25.0
    if vid in profile["recentlyWatched"]:
        score -= 5.0
    if vid in seen_ids:
        score -= 4.0
    score -= 1.6 * min(4, profile["ignoredImpressions"].get(vid, 0))

    secs = duration_seconds(item.get("duration"))
    share = profile.get("lengthShare") or {}
    if share and kind != "shorts":
        bucket = duration_bucket(secs)
        if bucket:
            score += 2.4 * (share.get(bucket, 0.0) - 0.2)
    if kind == "shorts" and secs:
        score += 0.6 if secs <= 60 else 0.0  # very short clips get completed more often

    published = item.get("publishedAt")
    if published:
        try:
            stamp = datetime.fromisoformat(str(published).replace("Z", "+00:00")).timestamp()
            age_days = max(0.0, (now - stamp) / 86400.0)
            score += 3.2 * math.exp(-age_days / 10.0)
            if age_days > 540:
                score -= min(2.0, 0.4 + (age_days - 540) / 900.0)
        except (ValueError, TypeError, OverflowError):
            pass

    try:
        views = max(0, int(item.get("viewCount") or 0))
        likes = int(item.get("likeCount") or 0)
        comments = int(item.get("commentCount") or 0)
        score += min(1.8, math.log10(views + 1) * 0.22)
        if views >= 50:
            score += min(2.5, _wilson(likes, views) * 40.0)
            score += min(0.8, _wilson(comments, views) * 120.0)
    except (ValueError, TypeError, OverflowError):
        pass

    score += max(0.0, 0.8 - base_index * 0.02)
    uncertainty = 0.6 if known_channel else 1.4
    return score, uncertainty


def rank_candidates(
    candidates: list[dict[str, Any]],
    signals: dict[str, Any],
    seen_ids: set[str] | None = None,
    limit: int = 24,
    seed: str | None = None,
    exclude_ids: set[str] | None = None,
    kind: str = "videos",
    profile: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    now = time.time()
    profile = profile or build_profile(signals, now)
    seen_ids = seen_ids or set()
    exclude_ids = exclude_ids or set()
    muted = [str(m).casefold() for m in signals.get("muted", []) if len(str(m)) >= 2]
    unique: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, item in enumerate(candidates):
        vid = str(item.get("videoId") or "")
        cid = str(item.get("channelId") or "")
        if not vid or vid in exclude_ids or cid in profile["ignoredChannels"] or vid in profile["dislikedIds"]:
            continue
        if muted and any(m in str(item.get("title") or "").casefold() for m in muted):
            continue
        if _lang_score(item, profile) <= -10.0:
            continue  # foreign script the person never watches (Chinese, Hindi, Arabic...)
        cur = unique.get(vid)
        if cur is None or (not cur[1].get("viewCount") and item.get("viewCount")):
            unique[vid] = (index, item)

    # IDF over the candidate pool: words in every title carry little information.
    df: Counter[str] = Counter()
    for _i, item in unique.values():
        df.update(set(tokens(item.get("title"))) | set(tokens(item.get("description"))[:60]))
    n_docs = max(1, len(unique))
    idf = {w: max(0.25, min(2.0, math.log((1 + n_docs) / (1 + c)) + 0.5)) for w, c in df.items()}

    rng = random.Random(seed or f"{time.time_ns()}")
    hour_slot = datetime.fromtimestamp(now).hour // 3
    scored: list[tuple[float, float, int, dict[str, Any]]] = []
    for index, item in unique.values():
        base, unc = _score(item, profile, idf, seen_ids, index, kind, now, hour_slot)
        # Thompson-style exploration: unknown channels get wider random spread.
        noise = rng.gauss(0, unc) if profile["hasSignals"] else rng.random() * 3.0
        scored.append((base + noise, base, index, item))
    scored.sort(key=lambda r: r[0], reverse=True)

    fresh = [r for r in scored if str(r[3].get("videoId")) not in seen_ids]
    if len(fresh) >= min(8, limit):
        scored = fresh

    # Exploration pool: decent quality videos outside the user's known channels/topics.
    explore_every = 6 if profile["hasSignals"] else 0
    known = profile["subscribedChannels"] | set(profile["channelAffinity"])

    channel_cap = 1 if kind == "shorts" else 2
    chosen: list[dict[str, Any]] = []
    chosen_terms: list[set[str]] = []
    per_channel: Counter[str] = Counter()
    remaining = scored[:]
    while remaining and len(chosen) < limit:
        want_explore = explore_every and len(chosen) % explore_every == explore_every - 1
        best_pos, best_val = -1, float("-inf")
        for pos, (val, base, _idx, item) in enumerate(remaining[:80]):
            cid = str(item.get("channelId") or "")
            if want_explore and cid in known:
                continue
            terms = set(tokens(item.get("title")))
            penalty = 0.0
            if cid and per_channel[cid] >= channel_cap:
                penalty += 6.0 * (per_channel[cid] - channel_cap + 1)
            if chosen and cid and str(chosen[-1].get("channelId") or "") == cid:
                penalty += 4.0
            sim = 0.0
            for other in chosen_terms[-8:]:
                if terms and other:
                    sim = max(sim, len(terms & other) / len(terms | other))
            penalty += 6.0 * max(0.0, sim - 0.35)  # MMR-style redundancy penalty
            adjusted = (base if want_explore else val) - penalty
            if adjusted > best_val:
                best_pos, best_val = pos, adjusted
        if best_pos < 0:
            best_pos = 0
        _v, _b, _i, item = remaining.pop(best_pos)
        chosen.append(item)
        cid = str(item.get("channelId") or "")
        if cid:
            per_channel[cid] += 1
        chosen_terms.append(set(tokens(item.get("title"))))
    return chosen
