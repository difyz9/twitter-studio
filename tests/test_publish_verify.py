"""发布后核对：可见 → published；不可见 → unverified + audit；force 重发；未确认不占配额。"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import Audit, Draft, Item, Publish
from app.services import publish

def _test_image() -> str:
    """写一张最小的假 jpg：图像策略下 live 发布必须有图。"""
    import tempfile
    from pathlib import Path as _Path

    path = _Path(tempfile.gettempdir()) / "studio-test-image.jpg"
    if not path.exists():
        path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    return str(path)



class FakeVerifier:
    def __init__(self, visible: bool | None, reason: str = "not_found"):
        self.visible = visible
        self.reason = reason
        self.calls: list[str] = []

    def verify(self, url: str):
        self.calls.append(url)
        return self.visible, self.reason


class FakeProvider:
    def __init__(self, url: str = "https://x.com/hvt2ju/status/777001"):
        self.url = url
        self.calls: list[tuple[str, list[str]]] = []

    def post(self, text: str, images=None):
        self.calls.append((text, list(images or [])))
        return {"status": "success", "url": self.url}


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 72)
    monkeypatch.setattr(settings, "daily_limit", 20)


def seed_item(session, url="https://x.com/alpha/status/7001"):
    item = Item(source="search", source_url=url, author="alpha", body="seed",
                metrics={"views": 10}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item_id, body, status="approved", with_image=True):
    draft = Draft(item_id=item_id, body=body, model="seed", score=1.0, summary="s",
                  reason="r", status=status, created_at=datetime.now(timezone.utc),
                  image_path=_test_image() if with_image else "",
                  image_status="ready" if with_image else "failed")
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_visible_publish_keeps_published(session, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "可见的发布")
    provider = FakeProvider()
    verifier = FakeVerifier(True, "visible")

    record = publish.publish_draft(session, draft.id, provider=provider, verifier=verifier)

    assert record.mode == "live"
    assert record.verified is True
    session.expire_all()
    assert session.get(Draft, draft.id).status == "published"
    assert verifier.calls == [provider.url]


def test_unverified_marks_draft_and_audit(session, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "查不到的发布")
    record = publish.publish_draft(
        session, draft.id, provider=FakeProvider(), verifier=FakeVerifier(False, "not_found")
    )

    assert record.verified is False
    session.expire_all()
    refreshed = session.get(Draft, draft.id)
    assert refreshed.status == "unverified"
    assert "发布未确认" in refreshed.error

    audits = session.scalars(select(Audit).where(Audit.action == "publish.unverified")).all()
    assert len(audits) == 1
    assert audits[0].payload["url"] == record.tweet_url
    assert audits[0].payload["reason"] == "not_found"


def test_second_publish_requires_force(session, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "需要 force 的发布")
    publish.publish_draft(session, draft.id, provider=FakeProvider(), verifier=FakeVerifier(False))

    with pytest.raises(publish.PublishRejected) as exc:
        publish.publish_draft(session, draft.id, provider=FakeProvider(), verifier=FakeVerifier(True))
    assert "force=true" in str(exc.value)


def test_force_republishes_and_writes_retry_audit(session, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "重发测试")
    first = publish.publish_draft(session, draft.id, provider=FakeProvider(url="https://x.com/hvt2ju/status/1"),
                                  verifier=FakeVerifier(False))
    second = publish.publish_draft(session, draft.id, provider=FakeProvider(url="https://x.com/hvt2ju/status/2"),
                                   verifier=FakeVerifier(True), force=True)

    assert second.id != first.id
    assert second.verified is True
    session.expire_all()
    assert session.get(Draft, draft.id).status == "published"

    retries = session.scalars(select(Audit).where(Audit.action == "publish.retry")).all()
    assert len(retries) == 1
    assert retries[0].payload == {"draft_id": draft.id, "previous_id": first.id}


def test_unverified_does_not_consume_quota(session, live):
    item = seed_item(session)
    first = seed_draft(session, item.id, "未确认的第一条")
    publish.publish_draft(session, first.id, provider=FakeProvider(), verifier=FakeVerifier(False))

    second = seed_draft(session, item.id, "紧接着的第二条", status="approved")
    record = publish.publish_draft(
        session, second.id, provider=FakeProvider(url="https://x.com/hvt2ju/status/9"),
        verifier=FakeVerifier(True),
    )
    assert record.verified is True, "未确认的 live 记录不该触发 72 分钟间隔"


def test_verified_live_blocks_republish(session, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "已经确认可见")
    publish.publish_draft(session, draft.id, provider=FakeProvider(), verifier=FakeVerifier(True))

    with pytest.raises(publish.PublishRejected) as exc:
        publish.publish_draft(session, draft.id, provider=FakeProvider(), verifier=FakeVerifier(True))
    assert "确认可见" in str(exc.value)
    assert session.scalars(select(Publish)).all()[0].verified is True
