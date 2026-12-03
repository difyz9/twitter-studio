"""信息流发现：首页时间线 / 列表 / 关键词 / 提及 → 归一化 → 硬过滤 → 打分。

只读：不写 items、不写 engagements、不发送任何请求。候选只在内存里停留
`STUDIO_ENGAGE_FEED_TTL` 秒，接口重复调用不会反复打 X。

轮转用挂钟时间分桶（20 分钟一桶），不持久化游标：GET 请求因此没有副作用，
重启也不会丢状态。
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from threading import Lock

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import PROJECT_ROOT, settings
from ..core.logging import get_logger
from ..core.models import Engagement
from ..pipeline import engage_rank
from ..pipeline.limits import parse_x_time
from ..pipeline.search import build_query
from ..pipeline.text import normalize_text
from ..providers import opencli
from . import topics as topics_service

log = get_logger("services.feed")

ROUND_SECONDS = 20 * 60
MAX_PER_AUTHOR = 2
DEFAULT_SOURCES = ("following", "for-you", "list", "keyword", "mention")
BLOCKLIST_FILE = PROJECT_ROOT / "configs" / "engage-blocklist.txt"
LIST_CACHE_SECONDS = 24 * 3600

_list_cache: tuple[float, list[str]] = (0.0, [])


def _split(value: str) -> list[str]:
    return [part.strip() for part in (value or "").split(",") if part.strip()]


def blocked_terms(path=None) -> tuple[str, ...]:
    file = path or BLOCKLIST_FILE
    if not file.exists():
        return ()
    terms = []
    for raw in file.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            terms.append(line)
    return tuple(terms)


def _resolve_list_ids(provider) -> list[str]:
    """显式配置优先；否则从 `opencli twitter lists` 取一次，内存缓存 24 小时。"""
    explicit = _split(settings.engage_list_ids)
    if explicit:
        return explicit
    global _list_cache
    expires_at, cached = _list_cache
    if time.monotonic() < expires_at:
        return cached
    try:
        rows = provider.lists(limit=50)
    except opencli.OpenCLIError as exc:
        log.warning("读取 X 列表失败（%s）：%s", exc.reason, exc)
        return cached
    ids = [str(row.get("id")) for row in rows if row.get("id")]
    _list_cache = (time.monotonic() + LIST_CACHE_SECONDS, ids)
    return ids


def _normalize(row: dict, source: str, now: datetime) -> dict:
    tweet_id = str(row.get("id") or "").strip()
    url = str(row.get("url") or "").strip()
    author = str(row.get("author") or "").strip().lstrip("@")
    if not tweet_id and "/status/" in url:
        tweet_id = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    if not url and tweet_id and author:
        url = f"https://x.com/{author}/status/{tweet_id}"
    created = parse_x_time(row.get("created_at"))
    if created is None and source == "mention":
        # 通知没有时间戳，按「刚刚」处理；其余来源没有时间就出局，不猜。
        created = now
    return {
        "tweet_id": tweet_id,
        "url": url,
        "author": author,
        "text": normalize_text(str(row.get("text") or "")),
        "created_at": created,
        "metrics": {
            key: engage_rank.as_int(row.get(key))
            for key in ("likes", "retweets", "replies", "views", "bookmarks")
        },
        "source": source,
        "is_retweet": bool(row.get("is_retweet")),
        "card": row.get("card") or "",
    }


def _plan(now: datetime, provider, enabled: set[str]) -> list[tuple[str, object]]:
    """按挂钟桶轮转来源；每轮最多 4 次读调用。"""
    round_no = int(now.timestamp() // ROUND_SECONDS)
    calls: list[tuple[str, object]] = []
    if "following" in enabled:
        calls.append(("following", lambda: provider.timeline(type="following", limit=40)))
    if round_no % 2 == 0:
        if "for-you" in enabled:
            calls.append(("for-you", lambda: provider.timeline(type="for-you", limit=40)))
    elif "list" in enabled:
        ids = _resolve_list_ids(provider)
        if ids:
            list_id = ids[round_no % len(ids)]
            calls.append(("list", lambda: provider.list_tweets(list_id, limit=30)))
    if round_no % 3 == 0 and "keyword" in enabled:
        keywords = topics_service.search_keywords()
        if keywords:
            keyword = keywords[round_no % len(keywords)]
            query = build_query(keyword, min_faves=10)
            calls.append((
                "keyword",
                lambda: provider.search(
                    query, limit=20, product="live", exclude_replies=True
                ),
            ))
    if "mention" in enabled:
        calls.append(("mention", lambda: provider.notifications(limit=40)))
    return calls


def _engaged_ids(session: Session) -> set[str]:
    ids: set[str] = set()
    for url in session.scalars(select(Engagement.post_url)):
        if url:
            ids.add(url.rstrip("/").rsplit("/", 1)[-1].split("?")[0])
    return ids


def sweep(
    session: Session,
    *,
    provider=None,
    now: datetime | None = None,
    min_score: float | None = None,
) -> dict:
    """抓一轮信息流并打分。任何单个来源失败都不影响其它来源。"""
    provider = provider or opencli.get_provider()
    now = now or datetime.now(timezone.utc)
    floor = settings.engage_min_score if min_score is None else min_score
    enabled = set(_split(settings.engage_sources)) or set(DEFAULT_SOURCES)
    keywords = topics_service.search_keywords()
    blocked = blocked_terms()
    engaged = _engaged_ids(session)
    self_username = settings.publish_username

    skipped: dict[str, int] = {}
    errors: dict[str, str] = {}
    pool: list[dict] = []
    seen: set[str] = set()
    fetched = 0
    used: list[str] = []
    first_error: opencli.OpenCLIError | None = None

    for source, call in _plan(now, provider, enabled):
        try:
            rows = call() or []
        except opencli.OpenCLIError as exc:
            log.warning("信息流 %s 读取失败（%s）：%s", source, exc.reason, exc)
            errors[source] = exc.reason
            first_error = first_error or exc
            continue
        used.append(source)
        fetched += len(rows)
        for row in rows:
            normalized = _normalize(row, source, now)
            key = normalized["tweet_id"] or normalized["url"]
            if not key or key in seen:
                skipped["duplicate"] = skipped.get("duplicate", 0) + 1
                continue
            seen.add(key)
            if key in engaged:
                skipped["already_replied"] = skipped.get("already_replied", 0) + 1
                continue
            window = (
                settings.engage_target_window_minutes if source == "mention" else None
            )
            ranked, reason = engage_rank.evaluate(
                normalized,
                now=now,
                source=source,
                keywords=keywords,
                blocked=blocked,
                self_username=self_username,
                author_followed=source in ("following", "list"),
                window_minutes=window,
            )
            if ranked is None:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            pool.append({
                "tweet_id": normalized["tweet_id"],
                "source": source,
                "author": normalized["author"],
                "url": normalized["url"],
                "text": normalized["text"],
                "created_at": normalized["created_at"],
                "age_minutes": ranked.age_minutes,
                "metrics": normalized["metrics"],
                "score": ranked.score,
                "reason": ranked.reason,
            })

    if first_error is not None and not used:
        raise first_error

    pool.sort(key=lambda item: (-item["score"], item["age_minutes"]))
    candidates: list[dict] = []
    per_author: dict[str, int] = {}
    for candidate in pool:
        if candidate["score"] < floor:
            skipped["low_score"] = skipped.get("low_score", 0) + 1
            continue
        author = candidate["author"].lower()
        if per_author.get(author, 0) >= MAX_PER_AUTHOR:
            skipped["duplicate_author"] = skipped.get("duplicate_author", 0) + 1
            continue
        per_author[author] = per_author.get(author, 0) + 1
        candidates.append(candidate)
    log.info(
        "信息流扫描 sources=%s fetched=%d kept=%d skipped=%s",
        ",".join(used) or "-",
        fetched,
        len(candidates),
        skipped or {},
    )
    return {
        "generated_at": now,
        "sources": used,
        "fetched": fetched,
        "kept": len(candidates),
        "min_score": floor,
        "skipped": skipped,
        "errors": errors,
        "candidates": candidates,
    }


class FeedCache:
    """结果缓存：页面轮询/重复 curl 不重复打 X；`refresh=True` 强制重扫。"""

    def __init__(self) -> None:
        self._lock = Lock()
        self._value: dict | None = None
        self._expires_at = 0.0

    def get(self, session: Session, *, refresh: bool = False, provider=None,
            now: datetime | None = None) -> dict:
        with self._lock:
            fresh = self._value is not None and time.monotonic() < self._expires_at
            if fresh and not refresh:
                return self._value  # type: ignore[return-value]
        result = sweep(session, provider=provider, now=now)
        with self._lock:
            self._value = result
            self._expires_at = time.monotonic() + max(1.0, settings.engage_feed_ttl)
        return result

    def clear(self) -> None:
        with self._lock:
            self._value = None
            self._expires_at = 0.0


feed_cache = FeedCache()


def reset() -> None:
    """测试用：清掉结果缓存与列表 ID 缓存。"""
    global _list_cache
    feed_cache.clear()
    _list_cache = (0.0, [])
