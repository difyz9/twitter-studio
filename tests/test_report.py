"""每日复盘：按本地日界聚合、草稿幂等与配图跳过。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.models import Draft, FollowerSnapshot, Item, MetricSnapshot, Publish
from app.services import report

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
YESTERDAY_NOON = datetime(2026, 12, 2, 4, 0, tzinfo=timezone.utc)
PREV_NOON = datetime(2026, 12, 1, 4, 0, tzinfo=timezone.utc)


class FakeLLM:
    configured = True
    model = "fake-report"

    def __init__(self):
        self.calls = 0

    def chat(self, prompt, **_kwargs):
        self.calls += 1
        return (
            "第 2 天｜发帖 1 条，曝光 300（前日 500），粉丝 1000→1050（+50），"
            "互动率 8%。最高的一条反而是复盘本身，你更想看曝光还是评论？"
        )


def seed_publish(session, body, created_at, views):
    item = Item(
        source="search",
        source_url=f"https://x.com/alpha/status/{int(created_at.timestamp())}",
        author="alpha",
        body=body,
        metrics={},
        media=[],
        status="drafted",
        first_seen_at=created_at,
    )
    session.add(item)
    session.flush()
    draft = Draft(
        item_id=item.id,
        body=body,
        model="seed",
        score=20.0,
        summary="s",
        reason="r",
        status="published",
        created_at=created_at,
    )
    session.add(draft)
    session.flush()
    publish = Publish(
        draft_id=draft.id,
        tweet_url=f"https://x.com/alpha/status/{int(created_at.timestamp())}",
        mode="live",
        verified=True,
        created_at=created_at,
    )
    session.add(publish)
    session.flush()
    session.add(MetricSnapshot(
        publish_id=publish.id,
        at=created_at + timedelta(hours=24),
        views=views,
        likes=20,
        retweets=2,
        replies=4,
    ))
    session.commit()
    return publish


@pytest.fixture()
def seeded(session):
    seed_publish(session, "昨天的帖子", YESTERDAY_NOON, 300)
    seed_publish(session, "前天的帖子", PREV_NOON, 500)
    session.add(FollowerSnapshot(
        at=YESTERDAY_NOON - timedelta(hours=13), followers=1000
    ))
    session.add(FollowerSnapshot(
        at=YESTERDAY_NOON + timedelta(hours=11), followers=1050
    ))
    session.commit()
    return session


def test_collect_aggregates_local_yesterday(seeded):
    stats = report.collect(seeded, now=NOW)

    assert stats["date"] == "2026-12-02"
    assert stats["day_number"] == 2
    assert stats["posts"] == 1
    assert stats["views"] == 300
    assert stats["prev_views"] == 500
    assert stats["follower_delta"] == 50
    assert stats["delta_source"] == "snapshot"
    assert stats["measured"] is True


def test_generate_daily_is_idempotent_and_skips_image(seeded, monkeypatch):
    monkeypatch.setattr(settings, "auto_approve", False)
    fake = FakeLLM()

    draft, stats = report.generate_daily(seeded, llm_client=fake, now=NOW)
    assert draft.status == "draft"
    assert draft.style == "progress"
    assert draft.image_status == "skipped"
    assert draft.image_path == ""
    assert stats["views"] == 300
    assert "你更想看" in draft.body

    again, _ = report.generate_daily(seeded, llm_client=fake, now=NOW)
    assert again.id == draft.id
    assert fake.calls == 1, "同一天已有草稿时不应再调模型"


def test_generate_daily_rejects_empty_day(session):
    with pytest.raises(report.ReportRejected, match="没有可复盘"):
        report.generate_daily(session, llm_client=FakeLLM(), now=NOW)


def test_report_api_preview_and_generate(client, seeded, monkeypatch):
    from app.services import report as report_service

    fake = FakeLLM()
    monkeypatch.setattr(report_service.llm, "get_client", lambda: fake)

    preview = client.get("/api/reports/daily")
    assert preview.status_code == 200
    assert preview.json()["views"] == 300
    assert preview.json()["follower_delta"] == 50

    created = client.post("/api/reports/daily", json={})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["draft_id"] > 0
    assert body["stats"]["views"] == 300
