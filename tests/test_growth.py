"""增长闭环：话题发现、评分、Thompson 计划、测量归因与学习幂等。"""

import random
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import (Audit, BucketStat, Draft, FollowerSnapshot, Item, MetricSnapshot,
                             Publish, StyleStat, Topic, TopicCandidate)
from app.pipeline.topics_rules import bucket_for
from app.services import growth, measure, topics


class FakeProvider:
    def __init__(self, trending=None, search=None, tweets=None, profile=None):
        self._trending = trending or []
        self._search = search or {}
        self._tweets = tweets or []
        self._profile = profile or {}

    def trending(self, limit=20):
        return self._trending[:limit]

    def search(self, query, limit=10):
        return self._search.get(query, [])[:limit]

    def tweets(self, user, limit=10):
        return self._tweets[:limit]

    def profile(self, user):
        from app.providers.opencli import OpenCLIError

        if self._profile is None:
            raise OpenCLIError("nonzero", "profile 拉取失败", detail="")
        return self._profile


def make_topic(session, key="ai agent", bucket="AI 工具", *, samples=10, volume=100,
               engagement=0.02, velocity=0.5, risk=0, score=0.0):
    topic = Topic(key=key, label=key, bucket=bucket, source="trending", volume=volume,
                  engagement_rate=engagement, velocity=velocity, novelty=1.0,
                  audience_fit=0.5, risk=risk, growth_score=score, samples=samples,
                  confidence=growth.confidence_of(samples))
    session.add(topic)
    session.commit()
    session.refresh(topic)
    return topic


# ── 规则 / 归一化 ──────────────────────────────────────────────


def test_bucket_rules_hit_and_fallback():
    assert bucket_for("AI 绘画 prompt") == "AI 工具"
    assert bucket_for("anime イラスト") == "二次元"
    assert bucket_for("效率工具推荐") == "职场效率"
    assert bucket_for("完全无关的东西") == "其他"
    assert bucket_for("x", "科技 的趋势") == "泛科技"


def test_normalize_key_strips_hash_and_punctuation():
    assert topics.normalize_key("#AI イラスト!!") == "ai イラスト"
    assert topics.normalize_key("  Hello   World ") == "hello world"


# ── 评分 ──────────────────────────────────────────────────────


def test_score_monotonic_in_engagement(session):
    low = make_topic(session, key="low", engagement=0.01)
    high = make_topic(session, key="high", engagement=0.10)
    growth.score_topics(session)
    session.refresh(low)
    session.refresh(high)
    assert high.growth_score > low.growth_score


def test_score_monotonic_in_bucket_fit(session):
    session.add(BucketStat(bucket="AI 工具", trials=20, wins=12, follower_per_1k=8.0))
    session.add(BucketStat(bucket="生活", trials=20, wins=2, follower_per_1k=0.5))
    session.commit()
    fit = make_topic(session, key="fit topic", bucket="AI 工具")
    cold = make_topic(session, key="cold topic", bucket="生活")
    growth.score_topics(session)
    session.refresh(fit)
    session.refresh(cold)
    assert fit.growth_score > cold.growth_score


def test_risk_100_zeroes_score(session):
    risky = make_topic(session, key="选举 结果", risk=100, samples=30, engagement=0.5)
    growth.score_topics(session)
    session.refresh(risky)
    assert risky.growth_score == 0.0


def test_confidence_thresholds():
    assert growth.confidence_of(4) == "low"
    assert growth.confidence_of(5) == "medium"
    assert growth.confidence_of(19) == "medium"
    assert growth.confidence_of(20) == "high"


def test_low_confidence_never_fills_top3(session):
    """M3：confident 只有 2 条时，就返回 2 条，绝不用 low 补第 3 条。"""
    make_topic(session, key="c-ai", bucket="AI 工具", samples=25, score=50)
    make_topic(session, key="c-life", bucket="生活", samples=25, score=40)
    make_topic(session, key="cold", bucket="泛科技", samples=2, score=99)
    growth.score_topics(session)
    top = growth.recommendable(session, limit=3, explore_rate_value=0.0)
    assert len(top) == 2
    assert all(row.confidence in ("high", "medium") for row in top)


# ── 发现 ──────────────────────────────────────────────────────


def test_refresh_from_trending_maps_rank_and_bucket(session):
    provider = FakeProvider(trending=[
        {"topic": "#AI 工具", "rank": 1, "category": "科技 的趋势"},
        {"topic": "anime イラスト", "rank": 5, "category": "日本 的趋势"},
    ])
    result = topics.refresh_from_trending(session, provider, limit=20)
    assert result == {"topics": 2, "new": 2, "updated": 0}
    rows = list(session.scalars(select(Topic)).all())
    assert {row.key for row in rows} == {"ai 工具", "anime イラスト"}
    first = session.scalar(select(Topic).where(Topic.key == "ai 工具"))
    second = session.scalar(select(Topic).where(Topic.key == "anime イラスト"))
    assert first.velocity > second.velocity, "rank 越靠前，velocity 越高"


def test_refresh_from_trending_is_idempotent(session):
    provider = FakeProvider(trending=[{"topic": "AI 工具", "rank": 1}])
    topics.refresh_from_trending(session, provider)
    second = topics.refresh_from_trending(session, provider)
    assert second == {"topics": 1, "new": 0, "updated": 1}
    assert session.scalar(select(Topic).where(Topic.key == "ai 工具")).id is not None


def test_refresh_from_search_aggregates_engagement(session):
    rows = [
        {"text": "x", "metrics": {"views": 1000, "likes": 50, "replies": 10, "retweets": 40}},
        {"text": "y", "metrics": {"views": 500, "likes": 10, "replies": 0, "retweets": 0}},
    ]
    provider = FakeProvider(search={"AI 工具": rows})
    result = topics.refresh_from_search(session, provider, ["AI 工具"])
    assert result["topics"] == 1
    topic = session.scalar(select(Topic).where(Topic.key == "ai 工具"))
    assert topic.volume == 2
    assert topic.samples == 2
    assert topic.engagement_rate == pytest.approx((0.1 + 0.02) / 2, abs=1e-6)


def test_political_keyword_marks_risk_100(session):
    provider = FakeProvider(trending=[{"topic": "选举 结果", "rank": 1}])
    topics.refresh_from_trending(session, provider)
    topic = session.scalar(select(Topic).where(Topic.key == "选举 结果"))
    assert topic.risk == 100
    assert topic.growth_score == 0.0


def test_novelty_drops_for_similar_history(session):
    item = Item(source="search", source_url="https://x.com/a/status/1", author="a",
                body="seed", metrics={}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    session.add(Draft(item_id=item.id, body="AI 工具推荐：十个提示词模板",
                      image_status="skipped", model="t", score=1.0, summary="s", reason="r",
                      status="draft", created_at=datetime.now(timezone.utc)))
    session.commit()
    history = topics._recent_history(session)
    assert topics.novelty_of("AI 工具推荐：十个提示词模板", history) == 0.2
    assert topics.novelty_of("完全不同的另一个主题", history) == 1.0


# ── 计划 ──────────────────────────────────────────────────────


def test_plan_next_writes_candidates_with_reason(session):
    make_topic(session, key="aa", bucket="AI 工具", samples=25, score=80)
    make_topic(session, key="bb", bucket="生活", samples=25, score=40)
    growth.score_topics(session)
    candidates = growth.plan_next(session, n=2, rng=random.Random(7))
    assert len(candidates) == 2
    assert all("桶" in candidate.reason for candidate in candidates)
    assert {candidate.stance for candidate in candidates} <= {"explore", "exploit"}


def test_explore_rate_zero_stays_on_best_bucket(session):
    session.add(BucketStat(bucket="AI 工具", trials=40, wins=35, follower_per_1k=9.0))
    session.add(BucketStat(bucket="生活", trials=40, wins=2, follower_per_1k=0.2))
    session.commit()
    make_topic(session, key="ai-1", bucket="AI 工具", samples=25, score=90)
    make_topic(session, key="life-1", bucket="生活", samples=25, score=10)
    growth.score_topics(session)
    picks = set()
    for _ in range(200):
        growth.plan_next(session, n=1, explore_rate_value=0.0, rng=random.Random())
        candidate = session.scalars(select(TopicCandidate).order_by(TopicCandidate.id.desc())).first()
        picks.add(session.get(Topic, candidate.topic_id).bucket)
    assert picks == {"AI 工具"}


def test_explore_rate_one_reaches_cold_bucket(session):
    session.add(BucketStat(bucket="AI 工具", trials=60, wins=55))
    session.add(BucketStat(bucket="生活", trials=0, wins=0))
    session.commit()
    make_topic(session, key="ai-1", bucket="AI 工具", samples=25, score=90)
    make_topic(session, key="life-1", bucket="生活", samples=25, score=10)
    growth.score_topics(session)
    seen = set()
    for _ in range(300):
        growth.plan_next(session, n=1, explore_rate_value=1.0, rng=random.Random())
        candidate = session.scalars(select(TopicCandidate).order_by(TopicCandidate.id.desc())).first()
        seen.add(session.get(Topic, candidate.topic_id).bucket)
    assert "生活" in seen, "全探索时必须能抽到未充分探索的桶"


# ── 测量 ──────────────────────────────────────────────────────


def _publish(session, *, url, created_at, mode="live", style=""):
    item = session.scalar(select(Item))
    if item is None:
        item = Item(source="search", source_url=f"https://x.com/a/status/{url[-4:]}",
                    author="a", body="AI 工具", metrics={}, media=[], status="drafted")
        session.add(item)
        session.commit()
        session.refresh(item)
    draft = Draft(item_id=item.id, body="AI 工具推荐", image_status="ready", model="t",
                  style=style, score=1.0, summary="s", reason="r", status="published",
                  created_at=created_at)
    session.add(draft)
    session.commit()
    session.refresh(draft)
    publish = Publish(draft_id=draft.id, tweet_url=url, mode=mode, verified=True,
                      created_at=created_at)
    session.add(publish)
    session.commit()
    session.refresh(publish)
    return publish


def test_snapshot_posts_dedupes_and_respects_window(session):
    now = datetime.now(timezone.utc)
    publish = _publish(session, url="https://x.com/a/status/9001", created_at=now - timedelta(hours=7))
    provider = FakeProvider(tweets=[{"url": publish.tweet_url,
                                     "metrics": {"views": 100, "likes": 5, "retweets": 1, "replies": 0}}])
    first = measure.snapshot_posts(session, provider, "a", now=now)
    assert first["snapshots"] == 2, "7 小时前发的帖，1h/6h 两个点位都该写"
    second = measure.snapshot_posts(session, provider, "a", now=now)
    assert second["snapshots"] == 0
    rows = list(session.scalars(select(MetricSnapshot)).all())
    assert len(rows) == 2 and all(row.views == 100 for row in rows)


def test_snapshot_followers_hourly_dedupe(session):
    # 固定到整点后 5 分钟，避免用真实时钟跑在 :50 时跨小时导致偶发失败
    now = datetime(2026, 12, 2, 10, 5, tzinfo=timezone.utc)
    provider = FakeProvider(profile={"followers": 9, "screen_name": "a"})
    assert measure.snapshot_followers(session, provider, "a", now=now)["followers"] == 9
    again = measure.snapshot_followers(session, provider, "a", now=now + timedelta(minutes=20))
    assert again.get("skipped") is True
    assert len(list(session.scalars(select(FollowerSnapshot)).all())) == 1


def test_snapshot_followers_unavailable_records_audit(session):
    provider = FakeProvider(profile=None)
    result = measure.snapshot_followers(session, provider, "a")
    assert result["ok"] is False
    assert session.scalars(select(Audit).where(Audit.action == "growth.follower_unavailable")).all()


def test_window_attribution_splits_by_views(session):
    """2 条帖、曝光 300/700、粉丝 +5 → 1.5 / 3.5。"""
    now = datetime.now(timezone.utc)
    base = now - timedelta(hours=30)
    first = _publish(session, url="https://x.com/a/status/1111", created_at=base)
    second = _publish(session, url="https://x.com/a/status/2222", created_at=base + timedelta(minutes=5))
    session.add(MetricSnapshot(publish_id=first.id, at=base + timedelta(hours=24), views=300))
    session.add(MetricSnapshot(publish_id=second.id,
                               at=base + timedelta(minutes=5, hours=24), views=700))
    session.add(FollowerSnapshot(at=base - timedelta(minutes=10), followers=100))
    session.add(FollowerSnapshot(at=base + timedelta(hours=24), followers=105))
    session.commit()

    assert measure.settle_windows(session) == 2
    deltas = {
        row.publish_id: row.follower_delta_est
        for row in session.scalars(select(MetricSnapshot).where(MetricSnapshot.views.in_([300, 700]))).all()
    }
    assert deltas[first.id] == pytest.approx(1.5, abs=0.1)
    assert deltas[second.id] == pytest.approx(3.5, abs=0.1)


# ── 学习 ──────────────────────────────────────────────────────


def test_learn_accumulates_buckets_and_is_idempotent(session):
    now = datetime.now(timezone.utc)
    publish = _publish(session, url="https://x.com/a/status/3333", created_at=now - timedelta(hours=30))
    session.add(MetricSnapshot(publish_id=publish.id, at=now - timedelta(hours=6),
                               views=1000, likes=10, retweets=5, replies=5,
                               follower_delta_est=3.0))
    session.commit()

    first = growth.learn(session, now=now)
    assert first["skipped"] is False
    stat = session.get(BucketStat, "AI 工具")
    assert stat.trials == 1 and stat.wins == 1
    assert stat.follower_per_1k == pytest.approx(3.0, abs=0.01)

    second = growth.learn(session, now=now + timedelta(hours=2))
    assert second["skipped"] is False, "现在是全量重算，不再靠 marker 跳过"
    session.expire_all()
    assert session.get(BucketStat, "AI 工具").trials == 1, "重算后仍是 1 次，不是 2 次"


def test_learn_tracks_style_and_picks_best(session):
    base = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
    choice = _publish(session, url="https://x.com/a/status/6001", created_at=base, style="choice")
    tip = _publish(session, url="https://x.com/a/status/6002",
                   created_at=base + timedelta(hours=1), style="tip")
    for publish, delta in ((choice, 5.0), (tip, 1.0)):
        session.add(MetricSnapshot(
            publish_id=publish.id, at=base + timedelta(hours=24),
            views=1000, likes=10, retweets=1, replies=2, follower_delta_est=delta,
        ))
    session.commit()

    growth.learn(session, now=base + timedelta(days=1))
    session.expire_all()

    assert session.get(StyleStat, "choice").follower_per_1k == pytest.approx(5.0, abs=0.01)
    assert session.get(StyleStat, "tip").follower_per_1k == pytest.approx(1.0, abs=0.01)
    assert growth.pick_style(session, explore_rate_value=0.0) == "choice"
    summary = growth.style_summary(session)
    assert summary["recommended"] == "choice"
    assert {row["style"] for row in summary["styles"]} == {
        "choice", "tip", "showcase", "progress",
    }


def test_pick_style_explores_when_rate_is_one(session):
    growth.learn(session)
    picks = {growth.pick_style(session, explore_rate_value=1.0, rng=random.Random(i))
             for i in range(20)}
    assert picks <= {"choice", "tip", "showcase"}
    assert len(picks) > 1


def test_learn_writes_audit_with_before_after(session):
    now = datetime.now(timezone.utc)
    publish = _publish(session, url="https://x.com/a/status/4444", created_at=now - timedelta(hours=30))
    session.add(MetricSnapshot(publish_id=publish.id, at=now - timedelta(hours=6),
                               views=500, likes=1, retweets=0, replies=0, follower_delta_est=1.0))
    session.commit()
    growth.learn(session, now=now)
    row = session.scalars(select(Audit).where(Audit.action == "growth.learn")).first()
    assert row is not None
    assert {"bucket", "before", "after", "samples"} == set(row.payload)


# ── API ───────────────────────────────────────────────────────


def test_weight_endpoints_roundtrip(client):
    assert client.get("/api/growth/weights").json()["explore_rate"] == pytest.approx(0.2)
    updated = client.put("/api/growth/weights", json={"explore_rate": 0.7}).json()
    assert updated["explore_rate"] == pytest.approx(0.7)
    assert client.get("/api/growth/weights").json()["explore_rate"] == pytest.approx(0.7)
    assert client.put("/api/growth/weights", json={"explore_rate": 1.5}).status_code == 422


def test_style_endpoint_lists_formats(client):
    body = client.get("/api/growth/styles").json()
    assert body["recommended"] == "choice"
    assert {row["style"] for row in body["styles"]} == {
        "choice", "tip", "showcase", "progress",
    }


def test_topics_endpoint_paginates(client, session):
    for index in range(5):
        make_topic(session, key=f"t{index}", score=50 - index)
    page = client.get("/api/topics?limit=2&offset=2").json()
    assert page["total"] == 5
    assert len(page["items"]) == 2
    assert set(page["items"][0]) >= {"id", "key", "label", "bucket", "growth_score",
                                     "samples", "confidence"}


def test_topics_endpoint_filters(client, session):
    make_topic(session, key="a", bucket="AI 工具", score=80)
    make_topic(session, key="b", bucket="生活", score=10)
    assert client.get("/api/topics?bucket=生活").json()["total"] == 1
    assert client.get("/api/topics?min_score=50").json()["total"] == 1


def test_topics_refresh_endpoint_uses_provider(client, monkeypatch):
    from app.providers import opencli as opencli_provider

    monkeypatch.setattr(opencli_provider, "get_provider",
                        lambda: FakeProvider(trending=[{"topic": "AI 工具", "rank": 1}]))
    body = client.post("/api/topics/refresh", json={"limit": 5}).json()
    assert body == {"topics": 1, "new": 1, "updated": 0}


def test_growth_next_endpoint_is_read_only(client, session):
    """M4：GET 不写库；没有当天计划就返回 planned=false。"""
    for index, bucket in enumerate(["AI 工具", "生活", "泛科技", "二次元"]):
        make_topic(session, key=f"c{index}", bucket=bucket, samples=25, score=60 - index)
    growth.score_topics(session)

    empty = client.get("/api/growth/next").json()
    assert empty == {"candidates": [], "planned": False, "hint": "先生成今日计划"}
    assert session.scalars(select(TopicCandidate)).all() == []

    created = client.post("/api/growth/plan", json={"n": 3}).json()
    assert created["planned"] is True
    assert len(created["candidates"]) == 3
    assert all(candidate["reason"] and candidate["bucket"] for candidate in created["candidates"])

    read_back = client.get("/api/growth/next").json()
    assert read_back["planned"] is True
    assert len(read_back["candidates"]) == 3


def test_growth_summary_endpoint(client, session):
    session.add(BucketStat(bucket="AI 工具", trials=10, wins=6, follower_per_1k=2.5))
    session.commit()
    body = client.get("/api/growth/summary").json()
    assert body["explore_rate"] == pytest.approx(0.2)
    buckets = {row["bucket"]: row for row in body["buckets"]}
    assert buckets["AI 工具"]["trials"] == 10
    assert buckets["AI 工具"]["follower_per_1k"] == pytest.approx(2.5)


def test_status_reports_topics_and_planned(client, session):
    make_topic(session, key="s1", score=30)
    growth.plan_next(session, n=1, explore_rate_value=0.0, rng=random.Random(1))
    body = client.get("/api/status").json()
    assert body["topics"] == 1
    assert body["planned"] == 1


# ── M5：返工后的必补用例（先算期望值，再写断言）───────────────


def test_cross_day_attribution_does_not_dilute(session):
    """两条帖隔 48h、各自窗口 +5 粉 / 1000 曝光 → 各自 5.0（不是 2.5）。"""
    t0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
    first = _publish(session, url="https://x.com/a/status/5101", created_at=t0)
    second = _publish(session, url="https://x.com/a/status/5102", created_at=t0 + timedelta(days=2))
    session.add(MetricSnapshot(publish_id=first.id, at=t0 + timedelta(hours=24), views=1000))
    session.add(MetricSnapshot(publish_id=second.id, at=t0 + timedelta(days=2, hours=24), views=1000))
    session.add(FollowerSnapshot(at=t0 - timedelta(minutes=30), followers=100))
    session.add(FollowerSnapshot(at=t0 + timedelta(hours=24), followers=105))
    session.add(FollowerSnapshot(at=t0 + timedelta(days=2) - timedelta(minutes=30), followers=105))
    session.add(FollowerSnapshot(at=t0 + timedelta(days=2, hours=24), followers=110))
    session.commit()

    assert measure.settle_windows(session) == 2
    first_delta = session.scalar(select(MetricSnapshot).where(MetricSnapshot.publish_id == first.id)).follower_delta_est
    second_delta = session.scalar(select(MetricSnapshot).where(MetricSnapshot.publish_id == second.id)).follower_delta_est
    assert first_delta == pytest.approx(5.0, abs=0.05)
    assert second_delta == pytest.approx(5.0, abs=0.05)
    assert first_delta != pytest.approx(2.5, abs=0.05), "跨天不能被历史帖稀释"


def test_same_window_attribution_splits_by_views(session):
    """同窗两条（相隔 5 分钟）、300/700 曝光、+5 粉 → 1.5 / 3.5。"""
    base = datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc)
    first = _publish(session, url="https://x.com/a/status/5201", created_at=base)
    second = _publish(session, url="https://x.com/a/status/5202", created_at=base + timedelta(minutes=5))
    session.add(MetricSnapshot(publish_id=first.id, at=base + timedelta(hours=24), views=300))
    session.add(MetricSnapshot(publish_id=second.id,
                               at=base + timedelta(minutes=5, hours=24), views=700))
    session.add(FollowerSnapshot(at=base - timedelta(minutes=10), followers=200))
    session.add(FollowerSnapshot(at=base + timedelta(hours=24), followers=205))
    session.commit()

    measure.settle_windows(session)
    values = {
        row.publish_id: row.follower_delta_est
        for row in session.scalars(select(MetricSnapshot)).all()
    }
    assert values[first.id] == pytest.approx(1.5, abs=0.05)
    assert values[second.id] == pytest.approx(3.5, abs=0.05)


def test_missing_follower_snapshot_keeps_none(session):
    """缺粉丝快照 → None，不能当 0 记账。"""
    base = datetime(2026, 11, 7, 9, 0, tzinfo=timezone.utc)
    publish = _publish(session, url="https://x.com/a/status/5301", created_at=base)
    session.add(MetricSnapshot(publish_id=publish.id, at=base + timedelta(hours=24), views=500))
    session.commit()
    measure.settle_windows(session)
    row = session.scalar(select(MetricSnapshot).where(MetricSnapshot.publish_id == publish.id))
    assert row.follower_delta_est is None


def test_learn_is_full_recompute_across_days(session):
    """同一批 3 条 live 帖，Day1/Day2/Day3 各跑一次 → trials 恒为 3。"""
    base = datetime(2026, 11, 9, 9, 0, tzinfo=timezone.utc)
    for index in range(3):
        publish = _publish(session, url=f"https://x.com/a/status/54{index:02d}",
                           created_at=base + timedelta(hours=index))
        session.add(MetricSnapshot(publish_id=publish.id, at=base + timedelta(hours=24),
                                   views=1000, likes=10, retweets=2, replies=1,
                                   follower_delta_est=1.0))
    session.commit()

    results = []
    for day in range(3):
        result = growth.learn(session, now=base + timedelta(days=day))
        session.expire_all()
        stat = session.get(BucketStat, "AI 工具")
        results.append((stat.trials, stat.wins, growth.confidence_of(stat.trials)))
    # 3 次样本按门槛就是 low（<5）；关键是三天都停在 3 次，不会膨胀成 9 次跳 high
    assert results == [(3, 3, "low")] * 3, results
    assert "high" not in {row[2] for row in results}


def test_learn_skips_none_delta(session):
    """delta=None 不计 trials，也不计 wins。"""
    base = datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc)
    publish = _publish(session, url="https://x.com/a/status/5501", created_at=base)
    session.add(MetricSnapshot(publish_id=publish.id, at=base + timedelta(hours=24), views=800))
    session.commit()
    growth.learn(session, now=base)
    assert session.get(BucketStat, "AI 工具") is None


def test_low_confidence_only_as_explore_slot(client, session):
    """5 个 samples=0 话题：explore_rate=0 → 0 条；>0 → 1 条且 explore_slot=true。"""
    for index in range(5):
        make_topic(session, key=f"cold-{index}", bucket="泛科技", samples=0, score=30 - index)
    growth.score_topics(session)

    client.put("/api/growth/weights", json={"explore_rate": 0.0})
    assert client.get("/api/growth/next").json()["candidates"] == []
    assert client.post("/api/growth/plan", json={"n": 3}).json()["candidates"] == []

    client.put("/api/growth/weights", json={"explore_rate": 0.5})
    planned = client.post("/api/growth/plan", json={"n": 3, "force": True}).json()["candidates"]
    assert len(planned) == 1, "低置信度只能占一个探索位，不能凑到 3 条"
    assert planned[0]["explore_slot"] is True


def test_get_next_and_plan_are_idempotent_per_day(client, session):
    """GET 两次不写库；POST 同日两次不重复写。"""
    for index, bucket in enumerate(["AI 工具", "生活", "泛科技"]):
        make_topic(session, key=f"d{index}", bucket=bucket, samples=25, score=50 - index)
    growth.score_topics(session)

    client.get("/api/growth/next")
    client.get("/api/growth/next")
    assert session.scalars(select(TopicCandidate)).all() == []

    client.post("/api/growth/plan", json={"n": 3})
    rows_after_first = len(session.scalars(select(TopicCandidate)).all())
    client.post("/api/growth/plan", json={"n": 3})
    session.expire_all()
    assert len(session.scalars(select(TopicCandidate)).all()) == rows_after_first == 3


def test_draft_creation_marks_candidate_used(client, session, monkeypatch):
    """出稿成功后，指向该素材的候选变 used 且 used_at 非空。"""
    from app.api import routes_drafts

    item = Item(source="search", source_url="https://x.com/a/status/5601", author="a",
                body="AI 工具 新玩法", metrics={}, media=[], status="new")
    session.add(item)
    session.commit()
    session.refresh(item)

    make_topic(session, key="ai 工具", bucket="AI 工具", samples=25, score=40)
    growth.score_topics(session)
    growth.plan_next(session, n=1, explore_rate_value=0.0, rng=random.Random(3))
    candidate = session.scalars(select(TopicCandidate)).all()[0]
    assert candidate.item_id == item.id

    draft = Draft(item_id=item.id, body="草稿正文", image_status="skipped", model="t",
                  score=1.0, summary="s", reason="r", status="draft",
                  created_at=datetime.now(timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)
    monkeypatch.setattr(routes_drafts.compose, "create_draft", lambda *a, **k: draft)

    response = client.post("/api/drafts", json={"item_id": item.id})
    assert response.status_code == 201
    session.expire_all()
    refreshed = session.get(TopicCandidate, candidate.id)
    assert refreshed.status == "used"
    assert refreshed.used_at is not None
    assert client.get("/api/status").json()["planned"] == 0


# ── N1/N2：force 替换语义 + 本地时区日界 ──────────────────────


def test_plan_force_supersedes_previous_generation(client, session):
    """同日 plan(2) → force plan(3)：总行数 5、planned=3、superseded=2、GET 3 条不重复。"""
    for index, bucket in enumerate(["AI 工具", "二次元", "职场效率", "生活", "泛科技"]):
        make_topic(session, key=f"n{index}", bucket=bucket, samples=25, score=60 - index)
    growth.score_topics(session)

    first = client.post("/api/growth/plan", json={"n": 2}).json()["candidates"]
    assert len(first) == 2

    second = client.post("/api/growth/plan", json={"n": 3, "force": True}).json()["candidates"]
    assert len(second) == 3

    rows = session.scalars(select(TopicCandidate)).all()
    assert len(rows) == 5, "旧一代保留（superseded），不是删掉"
    assert sum(1 for row in rows if row.status == "planned") == 3
    assert sum(1 for row in rows if row.status == "superseded") == 2
    assert all(row.superseded_at is not None for row in rows if row.status == "superseded")

    today = client.get("/api/growth/next").json()
    assert len(today["candidates"]) == 3
    assert len({candidate["topic"] for candidate in today["candidates"]}) == 3, "同一话题不能出现两遍"
    assert client.get("/api/status").json()["planned"] == 3


def _freeze_day(monkeypatch, moment):
    from app.core import timeutil
    from app.services import growth as growth_module
    from app.services import stats as stats_module

    monkeypatch.setattr(growth_module, "local_day_start", lambda now=None: timeutil.local_day_start(moment))
    monkeypatch.setattr(growth_module, "local_day_end", lambda now=None: timeutil.local_day_end(moment))
    monkeypatch.setattr(stats_module, "local_day_start", lambda now=None: timeutil.local_day_start(moment))
    monkeypatch.setattr(stats_module, "local_day_end", lambda now=None: timeutil.local_day_end(moment))


def test_plan_day_boundary_uses_local_timezone(client, session, monkeypatch):
    """UTC 20:00 生成（本地次日 04:00）的计划，按本地日界判断可见性。"""
    topic = make_topic(session, key="night", bucket="AI 工具", samples=25, score=50)
    planned_at = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)  # 本地 12-03 04:00
    session.add(TopicCandidate(topic_id=topic.id, score=50.0, reason="夜间计划",
                               stance="exploit", planned_at=planned_at, status="planned"))
    session.commit()

    # 同一本地日（12-03）：UTC 23:55 与 UTC 次日 00:05 都看得到
    for moment in (datetime(2026, 12, 2, 23, 55, tzinfo=timezone.utc),
                   datetime(2026, 12, 3, 0, 5, tzinfo=timezone.utc)):
        _freeze_day(monkeypatch, moment)
        assert len(client.get("/api/growth/next").json()["candidates"]) == 1, moment
        assert client.get("/api/status").json()["planned"] == 1, moment

    # 本地次日 00:05（UTC 16:05）：看不到，计数归零
    _freeze_day(monkeypatch, datetime(2026, 12, 3, 16, 5, tzinfo=timezone.utc))
    assert client.get("/api/growth/next").json()["candidates"] == []
    assert client.get("/api/status").json()["planned"] == 0


def test_local_day_start_uses_configured_timezone(monkeypatch):
    """STUDIO_TIMEZONE 决定日界：UTC 20:00 在 Asia/Shanghai 属于次日。"""
    from app.core import timeutil

    moment = datetime(2026, 12, 2, 20, 0, tzinfo=timezone.utc)
    assert timeutil.local_day_start(moment) == datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc)
    assert timeutil.local_day_start(moment, tz="UTC") == datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)
    assert timeutil.local_day_end(moment) == datetime(2026, 12, 3, 16, 0, tzinfo=timezone.utc)


def test_mark_used_ignores_superseded_rows(client, session):
    """superseded 的候选不该被出稿动作标成 used。"""
    item = Item(source="search", source_url="https://x.com/a/status/5701", author="a",
                body="AI 工具", metrics={}, media=[], status="new")
    session.add(item)
    session.commit()
    session.refresh(item)
    topic = make_topic(session, key="ai 工具", bucket="AI 工具", samples=25, score=50)
    planned = TopicCandidate(topic_id=topic.id, item_id=item.id, score=50.0, reason="旧计划",
                             stance="exploit", planned_at=datetime.now(timezone.utc),
                             status="superseded", superseded_at=datetime.now(timezone.utc))
    session.add(planned)
    session.commit()

    assert growth.mark_used(session, item.id) == 0
    session.expire_all()
    assert session.get(TopicCandidate, planned.id).status == "superseded"


def test_force_plan_keeps_used_rows_untouched(client, session):
    """force 只把 planned 置 superseded，已经 used 的历史不能被改写。"""
    for index, bucket in enumerate(["AI 工具", "生活"]):
        make_topic(session, key=f"f{index}", bucket=bucket, samples=25, score=40 - index)
    growth.score_topics(session)
    topic = session.scalar(select(Topic))
    used = TopicCandidate(topic_id=topic.id, score=10.0, reason="已用掉",
                          stance="exploit", planned_at=datetime.now(timezone.utc),
                          status="used", used_at=datetime.now(timezone.utc))
    session.add(used)
    session.commit()

    client.post("/api/growth/plan", json={"n": 1, "force": True})
    session.expire_all()
    assert session.get(TopicCandidate, used.id).status == "used"
