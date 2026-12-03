"""P2（dry-run 不吃配额）/ P3（调度不重复出稿）与两个新增只读端点。"""

from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.models import Draft, Engagement, Item, Publish
from app.providers import llm
from app.scheduler import job_compose

def _test_image() -> str:
    """写一张最小的假 jpg：图像策略下 live 发布必须有图。"""
    import tempfile
    from pathlib import Path as _Path

    path = _Path(tempfile.gettempdir()) / "studio-test-image.jpg"
    if not path.exists():
        path.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)
    return str(path)



@pytest.fixture()
def api(monkeypatch, use_fake_opencli):
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 72)
    monkeypatch.setattr(settings, "daily_limit", 20)
    return use_fake_opencli


def seed_item(session, url="https://x.com/alpha/status/2001", status="new"):
    item = Item(source="search", source_url=url, author="alpha",
                body="AI agent 需要可观测性", metrics={"views": 100}, media=[], status=status)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item, body, status="approved", with_image=True):
    draft = Draft(item_id=item.id, body=body, model="test", score=1.0, summary="s",
                  reason="r", status=status, created_at=datetime.now(timezone.utc),
                  image_path=_test_image() if with_image else "",
                  image_status="ready" if with_image else "failed")
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_dry_run_does_not_consume_publish_quota(client, session, api):
    """B7：dry-run 演练后 published_today 仍为 0，且不触发 72 分钟间隔。"""
    item = seed_item(session)
    first = seed_draft(session, item, "第一条：dry-run 演练不该占用真实配额。")
    response = client.post(f"/api/drafts/{first.id}/publish")
    assert response.status_code == 200
    assert response.json()["mode"] == "dry_run"

    status = client.get("/api/status").json()
    assert status["published_today"] == 0
    assert status["dry_run_today"] == 1

    second = seed_draft(session, item, "第二条：紧接着发也不该被 72 分钟间隔挡住。")
    again = client.post(f"/api/drafts/{second.id}/publish")
    assert again.status_code == 200, again.text
    assert again.json()["mode"] == "dry_run"

    status = client.get("/api/status").json()
    assert status["published_today"] == 0
    assert status["dry_run_today"] == 2


def test_live_publish_counts_and_blocks_gap(client, session, api, monkeypatch):
    """对照：live 记录既进 published_today，也参与最小间隔。"""
    monkeypatch.setattr(settings, "dry_run", False)
    monkeypatch.setattr(settings, "publish_username", "me")
    item = seed_item(session)
    first = seed_draft(session, item, "第一条真实发布记录。")
    assert client.post(f"/api/drafts/{first.id}/publish").json()["mode"] == "live"

    status = client.get("/api/status").json()
    assert status["published_today"] == 1
    assert status["dry_run_today"] == 0

    second = seed_draft(session, item, "第二条会被 72 分钟间隔挡住。")
    blocked = client.post(f"/api/drafts/{second.id}/publish")
    assert blocked.status_code == 409
    assert "72 分钟" in blocked.json()["detail"]


def test_publishes_endpoint_returns_records(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item, "一条用于 /api/publishes 的记录。")
    client.post(f"/api/drafts/{draft.id}/publish")

    payload = client.get("/api/publishes?limit=50").json()
    assert payload["total"] == 1
    rows = payload["items"]
    assert len(rows) == 1
    assert rows[0]["draft_id"] == draft.id
    assert rows[0]["mode"] == "dry_run"
    assert rows[0]["verified"] is None, "dry-run 从没核对过，必须是 null"
    assert set(rows[0]) == {
        "id", "draft_id", "tweet_url", "mode", "verified", "pending", "created_at"
    }


def test_engagements_endpoint_returns_records(client, session, api):
    session.add(Engagement(target="alpha", post_url="https://x.com/alpha/status/3001",
                           body="这个角度有意思。", mode="dry_run",
                           created_at=datetime.now(timezone.utc)))
    session.commit()

    payload = client.get("/api/engagements?limit=50").json()
    assert payload["total"] == 1
    rows = payload["items"]
    assert len(rows) == 1
    assert rows[0]["target"] == "alpha"
    assert set(rows[0]) == {"id", "target", "post_url", "body", "mode", "created_at"}


class CountingLLM:
    """数调用次数的假客户端：只验证「有没有调模型」，不产出真实文案。"""

    configured = True
    model = "counting-fake"

    def __init__(self):
        self.calls = 0

    def chat(self, *_args, **_kwargs) -> str:
        self.calls += 1
        return f"第 {self.calls} 次调用生成的测试文案，含数字 42。"


def test_job_compose_only_takes_new_items(client, session, monkeypatch):
    """B8：连续跑两次 compose，第二次没有 status=new 素材就不再调 LLM。"""
    seed_item(session, status="new")
    fake = CountingLLM()
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(llm, "get_client", lambda: fake)

    job_compose()
    assert fake.calls == 1
    session.expire_all()
    assert [item.status for item in session.query(Item).all()] == ["drafted"]
    assert session.query(Draft).count() == 1

    job_compose()
    assert fake.calls == 1, "第二次不应再调用模型"
    session.expire_all()
    assert session.query(Draft).count() == 1


def test_job_compose_skips_drafted_items(client, session, monkeypatch):
    """已经是 drafted 的素材不会被再次出稿。"""
    seed_item(session, status="drafted")
    fake = CountingLLM()
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(llm, "get_client", lambda: fake)

    job_compose()
    assert fake.calls == 0
    assert session.query(Draft).count() == 0


def test_publishes_only_lists_dry_run_after_dry_run_publish(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item, "只应留下 dry_run 记录。")
    client.post(f"/api/drafts/{draft.id}/publish")
    assert {row.mode for row in session.query(Publish).all()} == {"dry_run"}
