"""小红书分发：选图、标题/正文/标签生成、dry-run 与 MCP 发布。"""

import hashlib
import json
from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.models import Distribution, Item
from app.providers import xhs
from app.services import distribute

MEDIA = [
    "https://pbs.twimg.com/media/a.jpg",
    "https://pbs.twimg.com/media/b.jpg",
]


class CopyLLM:
    configured = True

    def chat(self, prompt, **_kwargs):
        return json.dumps(
            {
                "title": "AI 插画工作流",
                "content": "最近把 AI 插画拆成三步：先定构图，再上色，最后统一光线。返工少了很多。",
                "tags": ["#AI绘画", "工作流"],
            },
            ensure_ascii=False,
        )


class FakeXhs:
    def __init__(self, error=None):
        self.error = error
        self.calls = []
        self.available_flag = True

    def available(self, timeout=2.0):
        return self.available_flag

    def login_status(self, timeout=60.0):
        return False, "❌ 未登录"

    def login_qrcode(self, timeout=None):
        return {
            "logged_in": False,
            "image": "data:image/png;base64,AAA",
            "message": "请用小红书 App 扫码登录",
        }

    def publish(self, title, content, images, tags=None):
        self.calls.append({"title": title, "content": content,
                           "images": images, "tags": tags or []})
        if self.error:
            raise self.error
        return "内容发布成功: {NoteID:66aa77}"


def fake_download(url, folder, prefix="", *, timeout=30.0):
    folder.mkdir(parents=True, exist_ok=True)
    data = b"\xff\xd8\xff" + url.encode()
    path = folder / f"{prefix}-{hashlib.sha256(data).hexdigest()[:8]}.jpg"
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    monkeypatch.setattr(settings, "allow_source_media", True)
    monkeypatch.setattr(settings, "xhs_mcp_url", "http://127.0.0.1:18060/mcp")
    monkeypatch.setattr(distribute.media, "download_image", fake_download)


def seed_item(session):
    item = Item(
        source="search",
        source_url="https://x.com/alpha/status/xhs1",
        author="alpha",
        body="AI 插画的新工作流",
        metrics={"views": 100},
        media=list(MEDIA),
        status="new",
        query="AI 插画",
        first_seen_at=datetime.now(timezone.utc),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def create(session, item, **kwargs):
    return distribute.create_distribution(
        session, item.id, "xhs", client=CopyLLM(), **kwargs
    )


def test_create_uses_selected_image_and_generated_copy(session):
    item = seed_item(session)
    row = create(session, item, images=[MEDIA[1]])

    assert row.status == "draft"
    assert row.title == "AI 插画工作流"
    assert "返工" in row.caption
    assert row.tags == ["AI绘画", "工作流"]
    assert len(row.media) == 1, "只下载选中的那张"
    assert row.media[0].endswith(".jpg")


def test_empty_selection_is_rejected(session):
    item = seed_item(session)
    with pytest.raises(distribute.DistributionRejected, match="至少选中一张"):
        create(session, item, images=[])


def test_update_copy_validates_title_length(session):
    item = seed_item(session)
    row = create(session, item)

    updated = distribute.update_copy(session, row.id, title="改过的标题")
    assert updated.title == "改过的标题"

    with pytest.raises(distribute.DistributionRejected, match="标题"):
        distribute.update_copy(session, row.id, title="标" * 21)


def test_create_and_publish_now_dry_run(session, monkeypatch):
    from app.services import distribution_queue

    monkeypatch.setattr(settings, "dry_run", True)
    monkeypatch.setattr(distribute.llm, "get_client", lambda: CopyLLM())
    fake = FakeXhs()
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)

    row = create(session, item, publish_now=True)
    assert row.status == "queued"
    assert distribution_queue.process_once(session, limit=1)["processed"] == 1

    session.expire_all()
    stored = session.get(distribute.Distribution, row.id)
    assert stored.status == "published"
    assert stored.mode == "dry_run"
    assert fake.calls == []


def test_create_and_publish_now_live(session, monkeypatch):
    from app.services import distribution_queue

    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "tester")
    monkeypatch.setattr(distribute.llm, "get_client", lambda: CopyLLM())
    fake = FakeXhs()
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)

    row = create(session, item, publish_now=True)
    assert row.status == "queued"
    assert distribution_queue.process_once(session, limit=1)["failed"] == 0

    session.expire_all()
    stored = session.get(distribute.Distribution, row.id)
    assert stored.status == "published"
    assert stored.mode == "live"
    assert stored.remote_url.endswith("/66aa77")
    assert fake.calls and fake.calls[0]["title"] == "AI 插画工作流"


def test_publish_dry_run_does_not_call_mcp(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", True)
    fake = FakeXhs()
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)
    row = create(session, item)
    distribute.approve(session, row.id)

    published = distribute.publish_distribution(session, row.id)

    assert published.status == "published"
    assert published.mode == "dry_run"
    assert fake.calls == []


def test_publish_live_sends_local_paths_and_tags(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "tester")
    fake = FakeXhs()
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)
    row = create(session, item, images=[MEDIA[0], MEDIA[1]])
    distribute.approve(session, row.id)

    published = distribute.publish_distribution(session, row.id)

    assert published.status == "published"
    assert published.mode == "live"
    assert published.remote_url.endswith("/66aa77")
    assert fake.calls[0]["title"] == "AI 插画工作流"
    assert fake.calls[0]["tags"] == ["AI绘画", "工作流"]
    assert len(fake.calls[0]["images"]) == 2
    assert all(path.startswith("/") for path in fake.calls[0]["images"])


def test_publish_failure_marks_row_and_raises(session, monkeypatch):
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "tester")
    fake = FakeXhs(error=xhs.XhsError("mcp_error", "发布失败: 未登录"))
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)
    row = create(session, item)
    distribute.approve(session, row.id)

    with pytest.raises(distribute.DistributionFailed, match="未登录"):
        distribute.publish_distribution(session, row.id)

    session.expire_all()
    stored = session.get(Distribution, row.id)
    assert stored.status == "failed"
    assert "未登录" in stored.error


def test_api_create_xhs_and_config(client, session, monkeypatch):
    monkeypatch.setattr(distribute.llm, "get_client", lambda: CopyLLM())
    fake = FakeXhs()
    monkeypatch.setattr(distribute.xhs, "get_client", lambda: fake)
    item = seed_item(session)

    created = client.post(
        f"/api/items/{item.id}/distribution",
        json={"target": "xhs", "images": [MEDIA[0]]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["title"] == "AI 插画工作流"
    assert body["tags"] == ["AI绘画", "工作流"]
    assert len(body["media_urls"]) == 1

    patched = client.patch(
        f"/api/distributions/{body['id']}", json={"title": "新标题"}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "新标题"

    config = client.get("/api/distributions/config").json()
    assert config["xhs_available"] is True
    assert "登录" in config["xhs_hint"]

    login = client.get("/api/distributions/xhs/login").json()
    assert login["logged_in"] is False
    assert "未登录" in login["message"]

    qr = client.get("/api/distributions/xhs/qrcode").json()
    assert qr["logged_in"] is False
    assert qr["image"].startswith("data:image/png;base64,")
