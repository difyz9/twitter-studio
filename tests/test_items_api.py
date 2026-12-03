"""素材浏览 API：过滤、分页、统计、详情、手动任务的硬白名单与并发保护。"""

from datetime import datetime, timedelta, timezone

import pytest

from app import scheduler
from app.core.config import settings
from app.core.models import Draft, Item


def add_item(session, *, url_suffix: str, source="search", body="AI agent 可观测性",
             author="alpha", status="new", query="AI agent", days_ago=0, media=None, metrics=None):
    item = Item(
        source=source,
        source_url=f"https://x.com/{author}/status/{url_suffix}",
        author=author,
        body=body,
        metrics=metrics or {"views": 100, "likes": 1, "retweets": 0, "replies": 0},
        media=media or [],
        status=status,
        query=query,
        first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_ago),
        published_at=datetime.now(timezone.utc),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_list_items_shape_and_fields(client, session):
    item = add_item(session, url_suffix="1", media=["https://pbs.twimg.com/media/a.jpg"])

    body = client.get("/api/items").json()
    assert body["total"] == 1
    row = body["items"][0]
    assert row["id"] == item.id
    for field in ("metrics", "media", "status", "first_seen_at", "published_at", "query", "draft_id"):
        assert field in row
    assert row["metrics"]["views"] == 100
    assert row["media"] == ["https://pbs.twimg.com/media/a.jpg"]
    assert row["media_local"] == []
    assert row["status"] == "new"
    assert row["query"] == "AI agent"
    assert row["draft_id"] is None


def test_q_filter_matches_body_and_author(client, session):
    add_item(session, url_suffix="1", body="LLM agent memory", author="alpha")
    add_item(session, url_suffix="2", body="完全无关的素材", author="beta")

    by_body = client.get("/api/items?q=agent").json()
    assert by_body["total"] == 1 and by_body["items"][0]["author"] == "alpha"

    by_author = client.get("/api/items?q=BET").json()
    assert by_author["total"] == 1 and by_author["items"][0]["author"] == "beta"


def test_source_status_and_since_filters(client, session):
    add_item(session, url_suffix="1", source="search", status="new", days_ago=0)
    add_item(session, url_suffix="2", source="users", status="drafted", days_ago=10)

    assert client.get("/api/items?source=users").json()["total"] == 1
    assert client.get("/api/items?status=drafted").json()["total"] == 1

    since = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    recent = client.get("/api/items", params={"since": since}).json()
    assert recent["total"] == 1 and recent["items"][0]["source"] == "search"


def test_has_image_filter_only_returns_displayable_media(client, session):
    add_item(session, url_suffix="img1", media=["https://pbs.twimg.com/media/a.jpg"])
    add_item(session, url_suffix="vid1", media=["https://video.twimg.com/amplify_video/1/a.mp4"])
    add_item(session, url_suffix="txt1", media=[])

    filtered = client.get("/api/items?has_image=true").json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["media"] == ["https://pbs.twimg.com/media/a.jpg"]

    assert client.get("/api/items").json()["total"] == 3


def test_invalid_filters_rejected(client):
    assert client.get("/api/items?source=weibo").status_code == 422
    assert client.get("/api/items?since=not-a-date").status_code == 422


def test_pagination_keeps_total(client, session):
    for index in range(5):
        add_item(session, url_suffix=f"p{index}", body=f"分页素材 {index}")

    page = client.get("/api/items?limit=2&offset=2").json()
    assert page["total"] == 5
    assert len(page["items"]) == 2

    beyond = client.get("/api/items?limit=2&offset=99").json()
    assert beyond["total"] == 5 and beyond["items"] == []


def test_item_detail_with_drafts(client, session):
    item = add_item(session, url_suffix="d1", status="drafted")
    draft = Draft(item_id=item.id, body="草稿正文", model="m", score=19.2, summary="s",
                  reason="r", status="draft", created_at=datetime.now(timezone.utc))
    session.add(draft)
    session.commit()
    session.refresh(draft)

    detail = client.get(f"/api/items/{item.id}").json()
    assert detail["id"] == item.id
    assert detail["draft_id"] == draft.id
    assert len(detail["drafts"]) == 1
    assert set(detail["drafts"][0]) == {"id", "status", "body", "score"}

    missing = client.get("/api/items/999999")
    assert missing.status_code == 404
    assert missing.json()["detail"] == "item 不存在"


def test_stats_matches_table(client, session):
    add_item(session, url_suffix="s1", source="search", days_ago=0)
    add_item(session, url_suffix="s2", source="search", days_ago=0, status="drafted")
    add_item(session, url_suffix="u1", source="users", days_ago=10)

    stats = client.get("/api/items/stats").json()
    assert stats["total"] == 3
    assert stats["today"] == 2
    assert stats["last_7d"] == 2
    assert stats["by_source"] == {"search": 2, "users": 1}
    assert stats["by_status"] == {"new": 2, "drafted": 1}


def test_manual_job_whitelist(client):
    for job_id in ("publish", "engage", "nope"):
        response = client.post(f"/api/jobs/{job_id}/run")
        assert response.status_code == 400, job_id
        assert response.json()["detail"] == "该任务不允许从页面触发"


def test_manual_job_busy_returns_409(client):
    lock = scheduler._job_locks["browse-search"]
    assert lock.acquire(blocking=False)
    try:
        response = client.post("/api/jobs/browse-search/run")
        assert response.status_code == 409
        assert "正在运行" in response.json()["detail"]
    finally:
        lock.release()


def test_manual_browse_search_writes_items(client, session, monkeypatch):
    """把 handler 换成「写一条素材」的 fake，验证接口 → 入库 → 列表可见。"""

    def fake_handler() -> dict:
        from app.core.db import SessionLocal

        with SessionLocal() as db:
            db.add(Item(source="search", source_url="https://x.com/alpha/status/job1",
                        author="alpha", body="手动任务写入的素材", metrics={"views": 5},
                        media=[], status="new", query="AI agent",
                        first_seen_at=datetime.now(timezone.utc).replace(tzinfo=None)))
            db.commit()
        return {"stored": 1, "skipped": 0}

    monkeypatch.setitem(scheduler._MANUAL_HANDLERS, "browse-search", fake_handler)

    response = client.post("/api/jobs/browse-search/run")
    assert response.status_code == 200
    body = response.json()
    assert body["stored"] == 1 and body["skipped"] == 0
    assert body["job"] == "browse-search"

    assert client.get("/api/items").json()["total"] == 1


def test_manual_job_uses_config_keywords(client, session, monkeypatch):
    """browse-search 真的会读 configs/search-keywords.txt（用 fake provider 避免联网）。"""
    from app.services import browse as browse_service

    seen: list[str] = []

    def fake_browse_search(db, keyword, limit, provider=None):
        seen.append(keyword)
        return {"stored": 1, "skipped": 0, "items": []}

    monkeypatch.setattr(browse_service, "browse_search", fake_browse_search)
    monkeypatch.setattr(settings, "opencli_bin", settings.opencli_bin)  # 保持原样

    response = client.post("/api/jobs/browse-search/run")
    assert response.status_code == 200
    assert seen, "应该至少跑一个关键词"
    assert response.json()["stored"] == len(seen)
