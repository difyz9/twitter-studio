"""信息流发现：轮转、过滤、去重、错误隔离与只读接口。"""

import time
from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.models import Engagement
from app.providers.opencli import OpenCLIError
from app.services import feed

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def stamp(minutes: int) -> str:
    return time.strftime(
        "%a %b %d %H:%M:%S +0000 %Y", time.gmtime(NOW.timestamp() - minutes * 60)
    )


def raw(tid="3001", author="alpha", minutes=6, likes=180, replies=12, retweets=9, text=None):
    return {
        "id": tid,
        "author": author,
        "text": text or "agent 的记忆策略：先写检索日志，再谈长期记忆",
        "created_at": stamp(minutes),
        "likes": likes,
        "retweets": retweets,
        "replies": replies,
        "views": 6200,
        "url": f"https://x.com/{author}/status/{tid}",
    }


class FakeProvider:
    def __init__(self, *, timeline=None, list_tweets=None, search=None, notifications=None,
                 lists=None, fail=()):
        self._timeline = timeline or []
        self._list_tweets = list_tweets or []
        self._search = search or []
        self._notifications = notifications or []
        self._lists = lists or []
        self._fail = set(fail)
        self.calls: list[str] = []

    def _maybe_fail(self, source):
        if source in self._fail:
            raise OpenCLIError("timeout", f"{source} 超时")

    def timeline(self, *, type="for-you", limit=20):
        self.calls.append(f"timeline:{type}")
        self._maybe_fail("timeline")
        return self._timeline

    def list_tweets(self, list_id, *, limit=30):
        self.calls.append(f"list-tweets:{list_id}")
        self._maybe_fail("list-tweets")
        return self._list_tweets

    def search(self, query, limit=10, **kwargs):
        self.calls.append("search")
        self._maybe_fail("search")
        return self._search

    def notifications(self, limit=40):
        self.calls.append("notifications")
        self._maybe_fail("notifications")
        return self._notifications

    def lists(self, *, limit=50):
        self.calls.append("lists")
        return self._lists


def even_round_now():
    """挑一个落在偶数 20 分钟桶里的时间点，固定轮转分支。"""
    base = int(NOW.timestamp() // feed.ROUND_SECONDS)
    base -= base % 2
    return datetime.fromtimestamp(base * feed.ROUND_SECONDS, tz=timezone.utc)


def test_sweep_keeps_fresh_and_counts_rejections(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following")
    provider = FakeProvider(timeline=[
        raw("3001"),
        raw("3002", likes=5000, replies=200),
        raw("3003", minutes=200),
    ])
    result = feed.sweep(session, provider=provider, now=NOW)

    assert [row["tweet_id"] for row in result["candidates"]] == ["3001"]
    assert result["kept"] == 1
    assert result["skipped"]["too_hot"] == 1
    assert result["skipped"]["too_old"] == 1
    assert result["sources"] == ["following"]


def test_sweep_skips_already_replied(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following")
    session.add(Engagement(
        target="alpha",
        post_url="https://x.com/alpha/status/3001",
        body="之前回过",
        mode="dry_run",
    ))
    session.commit()

    result = feed.sweep(session, provider=FakeProvider(timeline=[raw("3001")]), now=NOW)
    assert result["candidates"] == []
    assert result["skipped"]["already_replied"] == 1


def test_rotation_uses_list_on_odd_rounds(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following,for-you,list")
    monkeypatch.setattr(settings, "engage_list_ids", "111")
    feed.reset()

    even = even_round_now()
    odd = datetime.fromtimestamp(even.timestamp() + feed.ROUND_SECONDS, tz=timezone.utc)
    provider = FakeProvider(timeline=[raw("3001")], list_tweets=[raw("3101")])

    feed.sweep(session, provider=provider, now=even)
    assert "timeline:for-you" in provider.calls
    assert not any(call.startswith("list-tweets") for call in provider.calls)

    provider.calls.clear()
    feed.sweep(session, provider=provider, now=odd)
    assert "list-tweets:111" in provider.calls
    assert "timeline:for-you" not in provider.calls


def test_keyword_branch_runs_on_third_round(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following,keyword")
    now = even_round_now()
    while int(now.timestamp() // feed.ROUND_SECONDS) % 3 != 0:
        now = datetime.fromtimestamp(now.timestamp() + feed.ROUND_SECONDS, tz=timezone.utc)

    provider = FakeProvider(timeline=[raw("3001")], search=[raw("3201", author="echo")])
    feed.sweep(session, provider=provider, now=now)
    assert "search" in provider.calls


def test_one_broken_source_does_not_sink_the_sweep(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following,mention")
    provider = FakeProvider(
        notifications=[raw("4001", author="gamma", minutes=0)],
        fail={"timeline"},
    )
    result = feed.sweep(session, provider=provider, now=NOW)

    assert result["errors"] == {"following": "timeout"}
    assert [row["tweet_id"] for row in result["candidates"]] == ["4001"]


def test_all_sources_failing_raises(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following")
    with pytest.raises(OpenCLIError):
        feed.sweep(session, provider=FakeProvider(fail={"timeline"}), now=NOW)


def test_min_score_filters_low_candidates(session, monkeypatch):
    monkeypatch.setattr(settings, "engage_sources", "following")
    monkeypatch.setattr(settings, "engage_min_score", 99.0)
    result = feed.sweep(session, provider=FakeProvider(timeline=[raw("3001")]), now=NOW)
    assert result["candidates"] == []
    assert result["skipped"]["low_score"] == 1


def test_feed_api_is_read_only(client, use_fake_opencli):
    from app.core.db import SessionLocal

    feed.reset()
    response = client.get("/api/engage/feed")
    assert response.status_code == 200

    payload = response.json()
    assert payload["candidates"], "假 opencli 的时间线应至少留下一条"
    assert payload["kept"] >= 1
    assert "following" in payload["sources"]
    assert payload["candidates"][0]["score"] >= payload["min_score"]
    assert payload["candidates"][0]["reason"]

    with SessionLocal() as session:
        assert session.query(Engagement).count() == 0, "预览接口不许写互动记录"
