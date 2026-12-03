"""候选队列：入队去重、过期、通过发送（dry-run）与跳过。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.models import EngageQueue, Engagement
from app.providers import opencli
from app.services import engage, engage_queue

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def candidate(tid="5001", author="alpha", score=80.0):
    return {
        "tweet_id": tid,
        "source": "following",
        "author": author,
        "url": f"https://x.com/{author}/status/{tid}",
        "text": "agent 的记忆策略：先写检索日志，再谈长期记忆",
        "created_at": NOW - timedelta(minutes=5),
        "age_minutes": 5,
        "metrics": {"likes": 100, "replies": 5},
        "score": score,
        "reason": "5 分钟前 · 100 赞 / 5 回复 · 速度 3.0/分",
    }


def canned(*candidates):
    return {
        "generated_at": NOW,
        "sources": ["following"],
        "fetched": len(candidates),
        "kept": len(candidates),
        "min_score": 40.0,
        "skipped": {},
        "errors": {},
        "candidates": list(candidates),
    }


class FakeProvider:
    def __init__(self, replies=None):
        self.replies = replies or []

    def thread(self, tweet_id, *, limit=10):
        return self.replies


class FakeLLM:
    configured = True

    def __init__(self):
        self.prompts: list[str] = []

    def chat(self, prompt, **_kwargs):
        self.prompts.append(prompt)
        return "这个成本估算可能漏了维护开销"


def queue_row(session, **overrides):
    data = {
        "tweet_id": "5001",
        "url": "https://x.com/alpha/status/5001",
        "author": "alpha",
        "source": "following",
        "text": "agent 的记忆策略：先写检索日志，再谈长期记忆",
        "score": 80.0,
        "reason": "测试",
        "age_minutes": 5,
        "status": "queued",
        "created_at": NOW,
    }
    data.update(overrides)
    row = EngageQueue(**data)
    session.add(row)
    session.commit()
    return row


def test_sync_enqueues_once_and_dedupes(session, monkeypatch):
    result = canned(candidate("5001"), candidate("5002", author="beta"))
    monkeypatch.setattr(engage_queue.feed, "sweep", lambda *a, **k: result)

    first = engage_queue.sync(session, provider=FakeProvider(), now=NOW, limit=10, enrich=0)
    assert first["queued"] == 2
    assert session.query(EngageQueue).count() == 2

    second = engage_queue.sync(session, provider=FakeProvider(), now=NOW, limit=10, enrich=0)
    assert second["queued"] == 0
    assert session.query(EngageQueue).count() == 2


def test_sync_expires_stale_queue_rows(session, monkeypatch):
    stale = queue_row(session)
    stale.created_at = NOW - timedelta(hours=3)
    session.commit()
    monkeypatch.setattr(engage_queue.feed, "sweep", lambda *a, **k: canned())

    result = engage_queue.sync(session, provider=FakeProvider(), now=NOW, enrich=0)
    assert result["expired"] == 1
    session.refresh(stale)
    assert stale.status == "expired"


def test_sync_stores_thread_context(session, monkeypatch):
    monkeypatch.setattr(
        engage_queue.feed, "sweep", lambda *a, **k: canned(candidate("5001"))
    )
    provider = FakeProvider(replies=[
        {"id": "5001", "text": "原帖"},
        {"id": "9001", "text": "这个角度我不同意，成本被低估了"},
        {"id": "9002", "text": "我们团队上周试过，延迟反而更高"},
    ])
    engage_queue.sync(session, provider=provider, now=NOW, enrich=1)

    row = session.query(EngageQueue).one()
    assert row.context == [
        "这个角度我不同意，成本被低估了",
        "我们团队上周试过，延迟反而更高",
    ]


def test_approve_sends_with_explicit_text(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    opencli.reset_provider()
    row = queue_row(session)

    approved = engage_queue.approve(session, row.id, text="这个成本估算可能漏了维护开销", now=NOW)

    assert approved.status == "sent"
    assert approved.mode == "dry_run"
    assert approved.proposed_text == "这个成本估算可能漏了维护开销"
    record = session.query(Engagement).one()
    assert approved.engaged_id == record.id
    assert record.body == approved.proposed_text


def test_approve_generates_with_queue_context(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    opencli.reset_provider()
    row = queue_row(session)
    row.context = ["成本被低估了"]
    session.commit()
    fake = FakeLLM()

    approved = engage_queue.approve(session, row.id, client=fake, now=NOW)

    assert approved.status == "sent"
    assert fake.prompts and "existing_replies_do_not_repeat" in fake.prompts[0]
    assert "成本被低估了" in fake.prompts[0]


def test_reject_marks_row(session):
    row = queue_row(session)
    rejected = engage_queue.reject(session, row.id, now=NOW)
    assert rejected.status == "rejected"
    assert rejected.decided_at is not None


def test_approve_rejects_wrong_state_and_expiry(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    opencli.reset_provider()

    done = queue_row(session)
    done.status = "rejected"
    session.commit()
    with pytest.raises(engage_queue.QueueRejected):
        engage_queue.approve(session, done.id, text="可以吗", now=NOW)

    stale = queue_row(session, tweet_id="5002", url="https://x.com/alpha/status/5002")
    stale.created_at = NOW - timedelta(hours=3)
    session.commit()
    with pytest.raises(engage_queue.QueueRejected, match="过期"):
        engage_queue.approve(session, stale.id, text="可以吗", now=NOW)


def test_queue_api_sync_list_approve(client, monkeypatch):
    monkeypatch.setattr(
        engage_queue.feed, "sweep", lambda *a, **k: canned(candidate("5001"))
    )
    monkeypatch.setattr(settings, "dry_run", True)
    opencli.reset_provider()

    synced = client.post("/api/engage/queue/sync", json={"limit": 10, "enrich": 0})
    assert synced.status_code == 200
    assert synced.json()["queued"] == 1

    listing = client.get("/api/engage/queue?status=queued")
    assert listing.status_code == 200
    rows = listing.json()["items"]
    assert len(rows) == 1
    assert rows[0]["score"] == 80.0

    approved = client.post(
        f"/api/engage/queue/{rows[0]['id']}/approve",
        json={"text": "这个成本估算可能漏了维护开销"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "sent"
    assert approved.json()["mode"] == "dry_run"

    empty = client.get("/api/engage/queue?status=queued")
    assert empty.json()["total"] == 0


def test_scheduler_registers_engage_queue(monkeypatch):
    from app import scheduler

    monkeypatch.setattr(settings, "engage_queue_minutes", 30)
    ids = {job.id for job in scheduler.build_scheduler().get_jobs()}
    assert "engage-queue" in ids

    monkeypatch.setattr(settings, "engage_queue_minutes", 0)
    ids = {job.id for job in scheduler.build_scheduler().get_jobs()}
    assert "engage-queue" not in ids


def test_job_engage_queue_calls_sync(monkeypatch):
    from app import scheduler

    calls = []

    def fake_sync(_session, **kwargs):
        calls.append(kwargs)
        return {"fetched": 1, "kept": 1, "queued": 1, "expired": 0,
                "enriched": 0, "errors": {}}

    monkeypatch.setattr(scheduler.engage_queue, "sync", fake_sync)
    scheduler.job_engage_queue()
    assert calls == [{"limit": 10, "enrich": 2}]


def test_job_engage_queue_swallows_failures(monkeypatch):
    from app import scheduler

    def boom(_session, **_kwargs):
        raise engage.EngageFailed("opencli 挂了")

    monkeypatch.setattr(scheduler.engage_queue, "sync", boom)
    scheduler.job_engage_queue()  # 不抛异常，等下一轮
