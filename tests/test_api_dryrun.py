"""API 端到端：dry-run 下全链路，不发真帖、不调真实 LLM。"""

from datetime import datetime, timezone

import pytest

from app.core.config import settings
from app.core.models import Draft, Item, Publish


@pytest.fixture()
def api(monkeypatch, use_fake_opencli):
    """fake opencli + 与当前时刻无关的限额。"""
    monkeypatch.setattr(settings, "active_hours", "0-23")
    monkeypatch.setattr(settings, "min_gap_minutes", 72)
    monkeypatch.setattr(settings, "daily_limit", 20)
    monkeypatch.setattr(settings, "engage_target_window_minutes", 1440)
    return use_fake_opencli


def seed_item(session, url="https://x.com/alpha/status/1001"):
    item = Item(source="search", source_url=url, author="alpha", body="AI agent 需要可观测性",
                metrics={"views": 100}, media=[])
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_draft(session, item, status="draft", body="把 agent 当同事，评估方式会不一样。你怎么看？"):
    draft = Draft(item_id=item.id, body=body, model="test-model", score=1.5,
                  summary="s", reason="r", status=status,
                  created_at=datetime.now(timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def test_health_reports_dry_run(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["dry_run"] is True
    assert body["database"] == "sqlite"
    assert body["scheduler"] is False
    assert body["version"]
    assert body["opencli_profile_set"] is False
    assert body["publish_username"] == ""
    assert body["live_publishing"] is False


def test_status_shape(client):
    body = client.get("/api/status").json()
    assert set(body) == {
        "items", "drafts_pending", "approved", "approved_no_image", "published_today",
        "dry_run_today", "engaged_today", "caps", "topics", "planned",
        "quality_reports", "quality_publish",
    }
    assert body["quality_reports"] == 0 and body["quality_publish"] == 0
    assert body["approved_no_image"] == 0
    assert body["topics"] == 0 and body["planned"] == 0
    assert body["caps"]["daily_limit"] == 20
    assert body["items"] == 0
    assert body["dry_run_today"] == 0


def test_browse_end_to_end(client, api):
    response = client.post("/api/browse/search", json={"query": "AI agent", "limit": 3})
    assert response.status_code == 200
    body = response.json()
    assert body["stored"] == 2 and body["skipped"] == 0
    assert body["items"][0]["url"].startswith("https://x.com/")

    again = client.post("/api/browse/search", json={"query": "AI agent", "limit": 3}).json()
    assert again["stored"] == 0 and again["skipped"] == 2

    items = client.get("/api/items?limit=10").json()
    assert items["total"] == 2 and len(items["items"]) == 2
    assert client.get("/api/items?source=search").json()["items"][0]["source"] == "search"


def test_drafts_require_llm_key(client, session):
    item = seed_item(session)
    response = client.post("/api/drafts", json={"item_id": item.id})
    assert response.status_code == 503
    assert "DEEPSEEK_API_KEY" in response.json()["detail"]


def test_approve_then_publish_is_dry_run(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item)

    approved = client.post(f"/api/drafts/{draft.id}/approve")
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    published = client.post(f"/api/drafts/{draft.id}/publish")
    assert published.status_code == 200
    body = published.json()
    assert body["mode"] == "dry_run"

    session.expire_all()
    modes = {row.mode for row in session.query(Publish).all()}
    assert modes == {"dry_run"}
    assert session.get(Draft, draft.id).status == "published"

    again = client.post(f"/api/drafts/{draft.id}/publish")
    assert again.status_code == 409


def test_publish_requires_approval(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item, status="draft")
    response = client.post(f"/api/drafts/{draft.id}/publish")
    assert response.status_code == 409
    assert "approved" in response.json()["detail"]


def test_approve_blocks_unsafe_draft(client, session, api):
    item = seed_item(session)
    draft = seed_draft(session, item, body="约炮加我，今晚见")
    response = client.post(f"/api/drafts/{draft.id}/approve")
    assert response.status_code == 409
    assert "红线" in response.json()["detail"]


def test_settings_override_env_defaults(client):
    response = client.put("/api/settings", json={"daily_limit": 3, "active_hours": "8-22"})
    assert response.status_code == 200
    assert response.json()["daily_limit"] == 3

    body = client.get("/api/settings").json()
    assert body["daily_limit"] == 3 and body["active_hours"] == "8-22"
    assert body["dry_run"] is True and body["llm_configured"] is False


def test_jobs_disabled_by_default(client):
    body = client.get("/api/jobs").json()
    assert body["enabled"] is False
    assert {job["id"] for job in body["jobs"]} == {
        "browse-search", "browse-users", "watch", "compose", "engage", "publish",
        "topics", "measure", "learn", "plan", "quality", "engage-queue", "report",
    }


def test_engage_candidates_and_dry_run_reply(client, api):
    candidates = client.get("/api/engage/candidates").json()
    assert candidates, "fake opencli 应至少给出一条白名单候选或提及"
    candidate = candidates[0]

    response = client.post("/api/engage/reply",
                           json={"candidate_id": candidate["candidate_id"],
                                 "text": "这个角度有意思，具体卡在哪一步？"})
    assert response.status_code == 200
    assert response.json()["mode"] == "dry_run"

    duplicate = client.post("/api/engage/reply",
                            json={"candidate_id": candidate["candidate_id"],
                                  "text": "这次会被判重复"})
    assert duplicate.status_code == 409
    refreshed = client.get("/api/engage/candidates")
    assert refreshed.status_code == 200
    assert candidate["candidate_id"] not in {row["candidate_id"] for row in refreshed.json()}


def test_engage_rate_limit_stops_sweep_and_cools_down(client, monkeypatch):
    from app.providers.opencli import OpenCLIError
    from app.services import engage

    calls = []

    class RateLimited:
        def tweets(self, user, *, limit):
            calls.append(user)
            if len(calls) == 1:
                raise OpenCLIError("nonzero", "opencli tweets 退出码 1", "HTTP 429: UserTweets")
            return []

        def notifications(self, *, limit):
            calls.append("notifications")
            return []

    now = [100.0]
    monkeypatch.setattr(engage, "monotonic", lambda: now[0])
    monkeypatch.setattr(engage, "candidate_cache", engage.CandidateCache())
    monkeypatch.setattr(engage.opencli, "get_provider", RateLimited)
    monkeypatch.setattr(engage, "load_targets", lambda: [
        {"username": name, "limit": 1} for name in ("alpha", "beta")
    ])

    first = client.get("/api/engage/candidates")
    assert first.status_code == 429
    assert first.headers["Retry-After"] == "1800"
    assert "已暂停" in first.json()["detail"]
    now[0] += 1799
    assert client.get("/api/engage/candidates").headers["Retry-After"] == "1"
    assert calls == ["alpha"]
    assert client.get("/api/engagements").json() == {"total": 0, "items": []}

    now[0] += 1
    recovered = client.get("/api/engage/candidates")
    assert recovered.status_code == 200
    assert calls == ["alpha", "alpha", "beta", "notifications"]


def test_frontend_root_is_served_or_explains_missing_build(client):
    """产物存在则托管 HTML；不存在则 503 并给构建命令，绝不静默 404。"""
    response = client.get("/")
    if response.status_code == 200:
        assert "<title>" in response.text
    else:
        assert response.status_code == 503
        assert "make web-build" in response.json()["detail"]


def test_cors_only_allows_dev_origin(client):
    allowed = client.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"

    denied = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert "access-control-allow-origin" not in denied.headers
