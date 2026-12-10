"""Local, per-user recommendation ranking for VideoHub.

Candidate videos still come from YouTube Data API. This module only ranks and
filters those candidates; it does not make network requests or change UI data.
"""
from __future__ import annotations

import json
import math
import random
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

TOKEN_RE = re.compile(r"[a-zа-яё0-9]{2,}", re.IGNORECASE)
STOP_WORDS = {
    "the", "and", "for", "with", "this", "that", "from", "your", "you", "are", "was", "how", "what",
    "что", "как", "это", "для", "или", "при", "над", "под", "про", "видео", "новый", "новая", "новое",
    "лучший", "лучшие", "официальный", "официальная", "official", "смотреть", "полная", "версия", "часть",
    "серия", "выпуск", "на", "по", "из", "в", "и", "а", "но", "не", "за", "от", "до", "без", "the",
    "все", "всё", "мой", "моя", "его", "ее", "её", "они", "мы", "ты", "он", "она", "это", "этот",
}


def _tokens(value: Any) -> list[str]:
    if not value:
        return []
    return [word.casefold() for word in TOKEN_RE.findall(str(value)) if word.casefold() not in STOP_WORDS]


def _decay(created_at: float, half_life_days: float = 30.0) -> float:
    age_days = max(0.0, (time.time() - float(created_at or 0)) / 86400.0)
    return math.exp(-math.log(2) * age_days / half_life_days)


def _item_from_event(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(row.get("item_json") or "{}")
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def build_profile(signals: dict[str, Any]) -> dict[str, Any]:
    """Build weighted positive/negative topics and video/channel preferences."""
    positive: Counter[str] = Counter()
    negative: Counter[str] = Counter()
    subscribed_channels = {
        str(row.get("channel_id") or "")
        for row in signals.get("subscriptions", [])
        if row.get("channel_id")
    }
    liked_channels: Counter[str] = Counter()
    disliked_channels: Counter[str] = Counter()
    positive_categories: Counter[str] = Counter()
    negative_categories: Counter[str] = Counter()
    liked_ids: set[str] = set()
    disliked_ids: set[str] = set()
    ignored_channels: set[str] = set()
    recently_watched: set[str] = set()
    latest_watch_activity: dict[str, float] = {}
    watch_totals: dict[str, dict[str, float]] = defaultdict(lambda: {"watched": 0.0, "duration": 0.0})
    liked_documents: list[dict[str, Any]] = []

    # Searches are useful intent signals, but their value fades with time.
    for row in signals.get("searches", []):
        age = _decay(float(row.get("last_used") or 0), 24)
        uses = min(5.0, max(1.0, float(row.get("uses") or 1)))
        weight = (1.5 + math.log1p(uses)) * age
        for word in _tokens(row.get("query")):
            positive[word] += weight

    # Aggregate watch time once per video to avoid over-counting periodic progress pings.
    video_docs: dict[str, dict[str, Any]] = {}
    event_strength: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    newest_event: dict[str, float] = {}
    latest_rating: dict[str, tuple[str, float, float]] = {}
    for row in signals.get("events", []):
        video_id = str(row.get("video_id") or "")
        if not video_id:
            continue
        item = video_docs.setdefault(video_id, _item_from_event(row))
        created_at = float(row.get("created_at") or 0)
        newest_event[video_id] = max(newest_event.get(video_id, 0), created_at)
        event_type = str(row.get("event_type") or "")
        decay = _decay(created_at, 32)
        if event_type == "channel_not_interested":
            channel_id = str(item.get("channelId") or "")
            if channel_id:
                ignored_channels.add(channel_id)
        if event_type in {"watch_progress", "completed", "skipped"}:
            latest_watch_activity[video_id] = max(latest_watch_activity.get(video_id, 0), created_at)
        if event_type == "watch_progress":
            watch_totals[video_id]["watched"] += max(0.0, float(row.get("watch_seconds") or 0))
            watch_totals[video_id]["duration"] = max(
                watch_totals[video_id]["duration"], float(row.get("duration_seconds") or 0)
            )
        elif event_type in {"liked", "disliked", "rating_removed"}:
            old = latest_rating.get(video_id)
            if old is None or created_at >= old[2]:
                latest_rating[video_id] = (event_type, decay, created_at)
        elif event_type == "not_interested":
            event_strength[video_id]["not_interested"] = max(event_strength[video_id]["not_interested"], 10.0 * decay)
        elif event_type == "completed":
            event_strength[video_id]["completed"] = max(event_strength[video_id]["completed"], 6.0 * decay)
        elif event_type == "skipped":
            event_strength[video_id]["skipped"] = max(event_strength[video_id]["skipped"], 4.0 * decay)

    for video_id, (rating, decay, _created_at) in latest_rating.items():
        if rating == "liked":
            liked_ids.add(video_id)
            event_strength[video_id]["liked"] = 8.0 * decay
            channel_id = str(video_docs.get(video_id, {}).get("channelId") or "")
            if channel_id:
                liked_channels[channel_id] += 2.8 * decay
        elif rating == "disliked":
            disliked_ids.add(video_id)
            event_strength[video_id]["disliked"] = 12.0 * decay
            channel_id = str(video_docs.get(video_id, {}).get("channelId") or "")
            if channel_id:
                disliked_channels[channel_id] += 3.5 * decay

    for video_id, item in video_docs.items():
        decay = _decay(newest_event.get(video_id, 0), 32)
        strengths = event_strength[video_id]
        watched = watch_totals[video_id]["watched"]
        duration = watch_totals[video_id]["duration"]
        ratio = min(1.0, watched / duration) if duration > 0 else 0.0
        watch_weight = min(5.0, (watched / 30.0)) * decay
        positive_weight = (
            strengths.get("liked", 0) + strengths.get("completed", 0)
            + max(0.0, ratio - 0.15) * 5.0 * decay + watch_weight
        )
        negative_weight = strengths.get("disliked", 0) + strengths.get("not_interested", 0) + strengths.get("skipped", 0)
        if latest_watch_activity.get(video_id, 0) > time.time() - 21 * 86400:
            recently_watched.add(video_id)
        if positive_weight > 0:
            _add_document_terms(positive, item, positive_weight)
            category_id = str(item.get("categoryId") or "")
            if category_id:
                positive_categories[category_id] += min(8.0, positive_weight)
        if negative_weight > 0:
            _add_document_terms(negative, item, negative_weight)
            category_id = str(item.get("categoryId") or "")
            if category_id:
                negative_categories[category_id] += min(10.0, negative_weight)
        if video_id in liked_ids:
            liked_documents.append(item)

    # Recent legacy history can seed the model after an upgrade. It is weak and
    # decays quickly; old history remains a suppression list, not a stale interest.
    for row in signals.get("history", []):
        try:
            item = json.loads(row.get("item_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            item = {}
        if isinstance(item, dict):
            weight = 0.65 * _decay(float(row.get("watched_at") or 0), 24)
            if weight >= 0.04:
                _add_document_terms(positive, item, weight)

    # Personal collections carry a clear but smaller preference signal than an explicit rating.
    for item in signals.get("favorites", []):
        _add_document_terms(positive, item, 3.0)
    for item in signals.get("watchLater", []):
        _add_document_terms(positive, item, 1.1)

    # A little channel information helps discover related creators without making the feed one-channel-only.
    for row in signals.get("subscriptions", []):
        for word in _tokens(row.get("title")):
            positive[word] += 0.25

    return {
        "positive": positive,
        "negative": negative,
        "positiveCategories": positive_categories,
        "negativeCategories": negative_categories,
        "likedChannels": liked_channels,
        "dislikedChannels": disliked_channels,
        "ignoredChannels": ignored_channels,
        "subscribedChannels": subscribed_channels,
        "likedIds": liked_ids,
        "dislikedIds": disliked_ids,
        "recentlyWatched": recently_watched,
        "likedDocuments": liked_documents[:40],
        "hasSignals": bool(positive or negative or subscribed_channels),
    }


def _add_document_terms(counter: Counter[str], item: dict[str, Any], weight: float) -> None:
    title = _tokens(item.get("title"))
    channel = _tokens(item.get("channelTitle"))
    description = _tokens(item.get("description"))[:80]
    for word in set(title):
        counter[word] += weight * 1.8
    for word in set(channel):
        counter[word] += weight * 0.65
    for word in set(description):
        counter[word] += weight * 0.18


def choose_topic(signals: dict[str, Any], profile: dict[str, Any], bucket: str = "") -> str:
    """Pick one search seed for this visit from several strong interests.

    A single old or one-off query must not decide the whole feed, so the seed
    rotates across a few interests. The choice is stable within one time bucket
    (for example one hour), so reloading the page does not change the topic.
    """
    options: list[tuple[float, str]] = []
    for row in signals.get("searches", []):
        phrase = " ".join(str(row.get("query") or "").split()).strip()[:100]
        if len(phrase) < 2:
            continue
        last_used = float(row.get("last_used") or 0)
        age_days = max(0.0, (time.time() - last_used) / 86400.0)
        uses = max(1, int(row.get("uses") or 1))
        if age_days > 21:
            continue
        # One search is only a weak hint. A repeated or very recent search is a real interest.
        if uses < 2 and age_days > 1:
            continue
        score = (1.0 + math.log1p(min(uses, 8))) * _decay(last_used, 10)
        if score >= 0.6:
            options.append((score, phrase))
    options.sort(reverse=True)
    choices = [phrase for _score, phrase in options[:3]]
    terms = [word for word, weight in profile["positive"].most_common(8) if weight >= 0.25]
    if len(terms) >= 2:
        choices.append(" ".join(terms[:3])[:100])
    if not choices:
        return ""
    return random.Random(f"topic:{bucket}").choice(choices)[:100]


def _candidate_score(item: dict[str, Any], profile: dict[str, Any], seen_ids: set[str], base_index: int) -> float:
    video_id = str(item.get("videoId") or "")
    title_tokens = set(_tokens(item.get("title")))
    desc_tokens = set(_tokens(item.get("description")))
    channel_tokens = set(_tokens(item.get("channelTitle")))
    positive: Counter[str] = profile["positive"]
    negative: Counter[str] = profile["negative"]

    score = 0.0
    score += sum(min(positive[word], 8.0) * (1.35 if word in title_tokens else 0.35 if word in channel_tokens else 0.12)
                 for word in title_tokens | channel_tokens | desc_tokens)
    score -= sum(min(negative[word], 10.0) * (1.8 if word in title_tokens else 0.6 if word in channel_tokens else 0.2)
                 for word in title_tokens | channel_tokens | desc_tokens)

    channel_id = str(item.get("channelId") or "")
    if channel_id and channel_id in profile["subscribedChannels"]:
        score += 3.0
    elif channel_id and channel_id in profile["likedChannels"]:
        score += min(5.0, profile["likedChannels"][channel_id])
    if channel_id and channel_id in profile["dislikedChannels"]:
        score -= min(7.0, profile["dislikedChannels"][channel_id])
    category_id = str(item.get("categoryId") or "")
    if category_id:
        score += min(5.0, profile["positiveCategories"][category_id]) * 0.8
        score -= min(6.0, profile["negativeCategories"][category_id]) * 0.8
    if video_id in profile["likedIds"]:
        score += 2.0  # A liked video is a positive signal, but it should not dominate every refresh.
    if video_id in profile["dislikedIds"]:
        score -= 18.0

    if video_id in profile["recentlyWatched"]:
        score -= 4.0
    if video_id in seen_ids:
        score -= 6.0

    published = item.get("publishedAt")
    if published:
        try:
            stamp = datetime.fromisoformat(str(published).replace("Z", "+00:00")).timestamp()
            age_days = max(0.0, (time.time() - stamp) / 86400.0)
            # Favor current uploads without excluding evergreen videos outright.
            score += 4.2 * math.exp(-age_days / 24.0)
            if age_days > 365:
                score -= min(2.5, 0.5 + (age_days - 365) / 730.0)
        except (ValueError, TypeError, OverflowError):
            pass

    views = item.get("viewCount")
    likes = item.get("likeCount")
    try:
        view_count = max(0, int(views or 0))
        score += min(1.6, math.log10(view_count + 1) * 0.18)
        if likes is not None and view_count > 0:
            score += min(2.2, (int(likes) / view_count) * 22.0)
    except (ValueError, TypeError, OverflowError):
        pass

    # Keep YouTube's original relevance order as a small signal, not the main ranking.
    score += max(0.0, 1.0 - base_index * 0.025)
    return score


def rank_candidates(
    candidates: list[dict[str, Any]],
    signals: dict[str, Any],
    seen_ids: set[str] | None = None,
    limit: int = 24,
    seed: str | None = None,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Score, de-duplicate, and re-rank candidates with channel/topic diversity."""
    profile = build_profile(signals)
    seen_ids = seen_ids or set()
    exclude_ids = exclude_ids or set()
    unique: dict[str, tuple[int, dict[str, Any]]] = {}
    for index, item in enumerate(candidates):
        video_id = str(item.get("videoId") or "")
        channel_id = str(item.get("channelId") or "")
        if not video_id or video_id in exclude_ids or channel_id in profile["ignoredChannels"]:
            continue
        current = unique.get(video_id)
        if current is None or (not current[1].get("viewCount") and item.get("viewCount")):
            unique[video_id] = (index, item)

    scored: list[tuple[float, int, dict[str, Any]]] = []
    rng = random.Random(seed or f"{time.time_ns()}")
    for index, item in unique.values():
        value = _candidate_score(item, profile, seen_ids, index)
        value += rng.random() * (2.2 if profile["hasSignals"] else 3.5)  # controlled exploration
        scored.append((value, index, item))
    scored.sort(key=lambda row: row[0], reverse=True)

    # First pass: avoid videos already shown recently when there is a useful alternative.
    fresh = [row for row in scored if str(row[2].get("videoId")) not in seen_ids]
    if len(fresh) >= min(8, limit):
        scored = fresh

    chosen: list[dict[str, Any]] = []
    channel_counts: Counter[str] = Counter()
    chosen_tokens: list[set[str]] = []
    remaining = scored[:]
    while remaining and len(chosen) < limit:
        best_pos, best_row, best_value = 0, remaining[0], float("-inf")
        for pos, row in enumerate(remaining[:60]):
            value, _idx, item = row
            channel = str(item.get("channelId") or "")
            title_terms = set(_tokens(item.get("title")))
            penalty = max(0, channel_counts[channel] - 1) * 4.5 if channel else 0
            for existing in chosen_tokens:
                union = title_terms | existing
                similarity = len(title_terms & existing) / max(1, len(union))
                if similarity > 0.62:
                    penalty += 2.8
            adjusted = value - penalty
            if adjusted > best_value:
                best_pos, best_row, best_value = pos, row, adjusted
        remaining.pop(best_pos)
        item = best_row[2]
        chosen.append(item)
        channel = str(item.get("channelId") or "")
        if channel:
            channel_counts[channel] += 1
        chosen_tokens.append(set(_tokens(item.get("title"))))
    return chosen
