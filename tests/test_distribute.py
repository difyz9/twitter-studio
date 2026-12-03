"""采集素材分发：图片校验、文案、去重、审核、X/QQ 发布与配额。"""

from datetime import datetime, timezone
import hashlib

import pytest

from app.core.config import settings
from app.core.models import Audit, Distribution, Item
from app.providers import media, qq
from app.services import distribute


ROW_MEDIA = [
    "https://pbs.twimg.com/media/a.jpg",
    "https://video.twimg.com/amplify_video/1/vid/avc1/a.mp4",
    "https://pbs.twimg.com/amplify_video_thumb/1/img/p.jpg",
]


class FakeLLM:
    configured = True

    def chat(self, prompt, system=None, max_tokens=600, temperature=0.9):
        return "这条配图值得一个具体判断，数字 42 不是装饰。"


def fake_download(url, folder, prefix="", *, timeout=30.0):
    folder.mkdir(parents=True, exist_ok=True)
    data = b"\xff\xd8\xff" + url.encode()
    path = folder / f"{prefix}-{hashlib.sha256(data).hexdigest()[:8]}.jpg"
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def allow_distribution(monkeypatch):
    monkeypatch.setattr(settings, "allow_source_media", True)
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 0)
    monkeypatch.setattr(settings, "daily_limit", 20)
    monkeypatch.setattr(distribute.media, "download_image", fake_download)
    monkeypatch.setattr(distribute.llm, "get_client", lambda: FakeLLM())


def seed_item(session, url_suffix="d1", media_urls=None):
    item = Item(
        source="search",
        source_url=f"https://x.com/alpha/status/{url_suffix}",
        author="alpha",
        body="AI 插画的新工作流",
        metrics={"views": 100, "likes": 5},
        media=media_urls if media_urls is not None else ROW_MEDIA,
        status="new",
        query="AI 插画",
        first_seen_at=datetime.now(timezone.utc),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_media_url_whitelist_and_format_detection():
    assert media.is_image_url("https://pbs.twimg.com/media/a.jpg")
    assert media.is_image_url("https://pbs.twimg.com/amplify_video_thumb/1/img/p.jpg")
    assert not media.is_image_url("https://video.twimg.com/a.mp4")
    assert not media.is_image_url("http://pbs.twimg.com/media/a.jpg")
    assert not media.is_image_url("https://evil.example/pbs.twimg.com/media/a.jpg")
    assert media.detect_image_ext(b"\xff\xd8\xffabc") == "jpg"
    assert media.detect_image_ext(b"\x89PNG\r\n\x1a\n") == "png"
    assert media.detect_image_ext(b"not an image") is None


def test_create_distribution_keeps_only_images_and_limits(session):
    item = seed_item(session, media_urls=ROW_MEDIA)
    row = distribute.create_distribution(session, item.id, "x", client=FakeLLM())

    assert row.status == "draft"
    assert len(row.media) == 2, "mp4 不下载，视频封面保留"
    assert all(path.endswith(".jpg") for path in row.media)
    assert len(row.image_hashes) == 2
    assert "42" in row.caption


def test_publish_now_enqueues_and_worker_publishes(session, monkeypatch):
    from app.services import distribution_queue

    monkeypatch.setattr(settings, "dry_run", True)
    item = seed_item(session)
    row = distribute.create_distribution(
        session, item.id, "x", client=FakeLLM(), publish_now=True
    )
    assert row.status == "queued"
    assert row.payload == {"images": None, "caption": None, "title": None}

    result = distribution_queue.process_once(session, limit=1)
    assert result == {"processed": 1, "failed": 0, "ids": [row.id]}

    session.expire_all()
    stored = session.get(Distribution, row.id)
    assert stored.status == "published"
    assert stored.mode == "dry_run"
    actions = {audit.action for audit in session.query(Audit).all()}
    assert {"distribution.enqueue", "distribution.queue_ready",
            "distribution.queue_publish"} <= actions


def test_queue_requeues_quota_rejection(session, monkeypatch):
    from app.services import distribution_queue

    item = seed_item(session)
    row = distribute.create_distribution(
        session, item.id, "x", client=FakeLLM(), publish_now=True
    )

    def reject(*_args, **_kwargs):
        raise distribute.DistributionRejected("距离上一条发帖不足 72 分钟")

    monkeypatch.setattr(distribute, "publish_distribution", reject)
    result = distribution_queue.process_once(session, limit=1)
    assert result["failed"] == 0

    session.expire_all()
    stored = session.get(Distribution, row.id)
    assert stored.status == "queued"
    assert stored.not_before is not None
    assert "不足 72 分钟" in stored.error
    assert distribution_queue.process_once(session, limit=1)["processed"] == 0


def test_create_rejects_duplicate_item_and_hash(session):
    first = seed_item(session, "d1")
    distribute.create_distribution(session, first.id, "x", client=FakeLLM())
    with pytest.raises(distribute.DistributionRejected):
        distribute.create_distribution(session, first.id, "x", client=FakeLLM())

    second = seed_item(session, "d2")
    with pytest.raises(distribute.DistributionRejected, match="哈希"):
        distribute.create_distribution(session, second.id, "x", client=FakeLLM())


def test_approve_and_caption_edit_gate(session):
    item = seed_item(session)
    row = distribute.create_distribution(session, item.id, "x", client=FakeLLM())
    updated = distribute.update_copy(session, row.id, "人工改过的文案 42。")
    assert updated.caption.startswith("人工改过")
    distribute.approve(session, row.id)
    with pytest.raises(distribute.DistributionRejected):
        distribute.update_copy(session, row.id, "审核后不许改")


def test_x_publish_dry_run_marks_mode(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    item = seed_item(session)
    row = distribute.create_distribution(session, item.id, "x", client=FakeLLM())
    distribute.approve(session, row.id)

    published = distribute.publish_distribution(session, row.id)

    assert published.status == "published"
    assert published.mode == "dry_run"
    assert published.remote_url == ""
    assert published.verified is False


def test_x_publish_live_uses_provider_and_verify(session, monkeypatch, use_fake_opencli):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "hvt2ju")
    item = seed_item(session)
    row = distribute.create_distribution(session, item.id, "x", client=FakeLLM())
    distribute.approve(session, row.id)

    published = distribute.publish_distribution(session, row.id)

    assert published.status == "published"
    assert published.mode == "live"
    assert published.verified is True
    assert published.remote_url.endswith("/999")


def test_qq_requires_cli_and_ids(session, monkeypatch):
    monkeypatch.setattr(settings, "qq_guild_id", "")
    monkeypatch.setattr(settings, "qq_channel_id", "")
    item = seed_item(session)
    with pytest.raises(distribute.DistributionRejected, match="QQ"):
        distribute.create_distribution(session, item.id, "qq", client=FakeLLM())


def test_qq_publish_dry_run_with_configured_client(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    monkeypatch.setattr(settings, "qq_guild_id", "guild")
    monkeypatch.setattr(settings, "qq_channel_id", "channel")
    monkeypatch.setattr(qq.shutil, "which", lambda name: "/usr/bin/true")
    qq.reset_client()
    try:
        item = seed_item(session)
        row = distribute.create_distribution(session, item.id, "qq", client=FakeLLM())
        distribute.approve(session, row.id)
        published = distribute.publish_distribution(session, row.id)
        assert published.status == "published"
        assert published.mode == "dry_run"
    finally:
        qq.reset_client()


def test_distribution_api_flow(client, session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    item = seed_item(session)

    created = client.post(f"/api/items/{item.id}/distribution", json={"target": "x"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["caption"] and body["status"] == "draft"
    assert body["media_urls"][0].startswith("/media/distributed/")
    assert body["item_author"] == "alpha"

    patched = client.patch(
        f"/api/distributions/{body['id']}", json={"caption": "人工文案 42。"}
    )
    assert patched.status_code == 200

    assert client.post(f"/api/distributions/{body['id']}/approve").status_code == 200
    published = client.post(f"/api/distributions/{body['id']}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"
    assert published.json()["mode"] == "dry_run"

    listing = client.get("/api/distributions").json()
    assert listing["total"] == 1


def test_distribution_api_publish_now_returns_202(client, session):
    item = seed_item(session)
    response = client.post(
        f"/api/items/{item.id}/distribution",
        json={"target": "x", "publish_now": True},
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued"
    assert body["media_urls"] == []

    page = client.get("/api/items?limit=200").json()
    row = next(entry for entry in page["items"] if entry["id"] == item.id)
    assert row["distributions"] == {"x": "queued"}
    detail = client.get(f"/api/items/{item.id}").json()
    assert detail["distributions"] == {"x": "queued"}


def test_distribution_api_rejects_unknown_item(client):
    assert client.post("/api/items/9999/distribution", json={"target": "x"}).status_code == 404
