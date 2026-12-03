"""job_publish：approved 队列消费、batch_size、空队列、限额拒绝不抛异常。"""

from datetime import datetime, timezone

from sqlalchemy import select

from app.core.config import settings
from app.core.models import Draft, Item, Publish
from app.scheduler import job_publish


def seed_item(session, url="https://x.com/alpha/status/4001"):
    item = Item(source="search", source_url=url, author="alpha", body="seed",
                metrics={"views": 10}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item_id, body, status="approved"):
    draft = Draft(item_id=item_id, body=body, model="seed", score=1.0, summary="s",
                  reason="r", status=status, created_at=datetime.now(timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_job_publish_consumes_oldest_approved_first(session, monkeypatch):
    monkeypatch.setattr(settings, "publish_batch_size", 1)
    item = seed_item(session)
    first = seed_draft(session, item.id, "第一条 approved")
    second = seed_draft(session, item.id, "第二条 approved")

    job_publish()
    session.expire_all()
    assert session.get(Draft, first.id).status == "published"
    assert session.get(Draft, second.id).status == "approved"

    job_publish()
    session.expire_all()
    assert session.get(Draft, second.id).status == "published"


def test_job_publish_respects_batch_size(session, monkeypatch):
    monkeypatch.setattr(settings, "publish_batch_size", 2)
    item = seed_item(session)
    first = seed_draft(session, item.id, "批量第一条")
    second = seed_draft(session, item.id, "批量第二条")
    third = seed_draft(session, item.id, "批量第三条")

    job_publish()
    session.expire_all()
    assert session.get(Draft, first.id).status == "published"
    assert session.get(Draft, second.id).status == "published"
    assert session.get(Draft, third.id).status == "approved"


def test_job_publish_no_approved_is_noop(session):
    job_publish()
    assert session.scalars(select(Publish)).all() == []


def test_job_publish_swallows_quota_rejection(session, monkeypatch):
    """有 live 记录时会被最小间隔拒绝：只记 debug，不抛，草稿保持 approved。"""
    monkeypatch.setattr(settings, "publish_batch_size", 2)
    item = seed_item(session)
    published = seed_draft(session, item.id, "已真实发布的旧稿", status="published")
    session.add(Publish(draft_id=published.id, mode="live", tweet_url="https://x.com/a/status/1",
                        created_at=datetime.now(timezone.utc)))
    session.commit()

    blocked = seed_draft(session, item.id, "会被间隔挡住的稿")
    job_publish()  # 不抛异常
    session.expire_all()
    assert session.get(Draft, blocked.id).status == "approved"
    assert session.scalars(select(Publish).where(Publish.mode == "dry_run")).all() == []
