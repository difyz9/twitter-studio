"""图像策略（STUDIO_REQUIRE_IMAGE）与「先记账再核对」的顺序保证。"""

import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import Audit, Draft, Item, Publish
from app.scheduler import job_publish


def _test_image() -> str:
    path = Path(tempfile.gettempdir()) / "studio-test-image.jpg"
    if not path.exists():
        path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    return str(path)


class FakeProvider:
    def __init__(self, url: str = "https://x.com/hvt2ju/status/666001"):
        self.url = url
        self.calls: list[tuple[str, list[str]]] = []

    def post(self, text: str, images=None):
        self.calls.append((text, list(images or [])))
        return {"status": "success", "url": self.url}


class RaisingVerifier:
    def __init__(self):
        self.calls: list[str] = []

    def verify(self, url: str):
        self.calls.append(url)
        raise RuntimeError("oembed 连接被重置")


@pytest.fixture()
def api(monkeypatch, use_fake_opencli):
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 72)
    monkeypatch.setattr(settings, "daily_limit", 20)
    return use_fake_opencli


@pytest.fixture()
def live(monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")


def seed_item(session, url="https://x.com/alpha/status/5001"):
    item = Item(source="search", source_url=url, author="alpha", body="seed",
                metrics={"views": 100}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item_id, body, status="approved", with_image=True):
    draft = Draft(
        item_id=item_id,
        body=body,
        model="seed",
        score=20.0,
        summary="s",
        reason="r",
        status=status,
        created_at=datetime.now(timezone.utc),
        image_path=_test_image() if with_image else "",
        image_status="ready" if with_image else "failed",
    )
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_live_without_image_is_rejected_by_policy(client, session, api, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "无图的纯文本草稿不该发出去。", with_image=False)

    response = client.post(f"/api/drafts/{draft.id}/publish")

    assert response.status_code == 409
    assert "STUDIO_REQUIRE_IMAGE" in response.json()["detail"]
    session.expire_all()
    assert session.query(Publish).count() == 0


def test_force_bypasses_image_policy_and_audits(client, session, api, live):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "人工确认可以不配图发一条。", with_image=False)

    response = client.post(f"/api/drafts/{draft.id}/publish", json={"force": True})

    assert response.status_code == 200
    assert response.json()["mode"] == "live"
    audits = session.scalars(select(Audit).where(Audit.action == "publish.force_no_image")).all()
    assert len(audits) == 1 and audits[0].payload == {"draft_id": draft.id}


def test_dry_run_ignores_image_policy(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item.id, "dry-run 演练不要求配图。", with_image=False)

    response = client.post(f"/api/drafts/{draft.id}/publish")

    assert response.status_code == 200
    assert response.json()["mode"] == "dry_run"
    assert response.json()["verified"] is None


def test_verify_exception_keeps_pending_and_blocks_repost(client, session, api, live, monkeypatch):
    from app.providers import verify

    monkeypatch.setattr(verify, "get_verifier", lambda: RaisingVerifier())
    item = seed_item(session)
    draft = seed_draft(session, item.id, "核对炸了也不能重复发。")

    response = client.post(f"/api/drafts/{draft.id}/publish")

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "live"
    assert body["verified"] is False
    assert body["pending"] is True

    session.expire_all()
    refreshed = session.get(Draft, draft.id)
    assert refreshed.status == "published_pending_verify"
    assert "核对异常" in refreshed.error
    live_rows = session.scalars(select(Publish).where(Publish.mode == "live")).all()
    assert len(live_rows) == 1, "帖子已发出，必须留下唯一一条 live 记录"
    assert session.scalars(select(Audit).where(Audit.action == "publish.verify_error")).all()

    again = client.post(f"/api/drafts/{draft.id}/publish")
    assert again.status_code == 409
    assert "发布过" in again.json()["detail"]
    session.expire_all()
    assert len(session.scalars(select(Publish).where(Publish.mode == "live")).all()) == 1


def test_pending_draft_cannot_be_forced(session, live, monkeypatch):
    from app.services import publish

    monkeypatch.setattr("app.providers.verify.get_verifier", lambda: RaisingVerifier())
    item = seed_item(session)
    draft = seed_draft(session, item.id, "pending 不能靠 force 越过。")
    publish.publish_draft(session, draft.id, provider=FakeProvider())

    with pytest.raises(publish.PublishRejected) as exc:
        publish.publish_draft(session, draft.id, provider=FakeProvider(url="https://x.com/hvt2ju/status/666002"),
                              force=True)
    assert "等待核对" in str(exc.value)


def test_job_publish_skips_no_image_and_continues(session, live, monkeypatch):
    monkeypatch.setattr(settings, "publish_batch_size", 2)
    from app.providers import opencli as opencli_provider

    provider = FakeProvider()
    monkeypatch.setattr(opencli_provider, "get_provider", lambda: provider)

    item = seed_item(session)
    no_image = seed_draft(session, item.id, "第一条没有配图，应该被跳过。", with_image=False)
    with_image = seed_draft(session, item.id, "第二条有配图，应该照常发出去。")

    job_publish()

    session.expire_all()
    assert session.get(Draft, no_image.id).status == "approved", "无图草稿保持原状，不阻塞队列"
    assert session.get(Draft, with_image.id).status == "published"
    assert [text for text, _ in provider.calls] == ["第二条有配图，应该照常发出去。"]
    assert len(provider.calls[0][1]) == 1, "带图的草稿要把图片一起传给 opencli"
