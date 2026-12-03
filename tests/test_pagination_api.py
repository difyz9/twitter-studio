"""三个列表端点的统一分页契约：{total, items} + offset。"""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import Draft, Engagement, Item, Publish


@pytest.fixture()
def api(monkeypatch, use_fake_opencli):
    monkeypatch.setattr(settings, "active_hours", "0-23")
    return use_fake_opencli


def seed_items(session, count: int = 7):
    item = Item(source="search", source_url="https://x.com/alpha/status/4001",
                author="alpha", body="seed", metrics={"views": 1}, media=[], status="drafted")
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def seed_drafts(session, item_id: int, count: int, status: str = "draft"):
    rows = []
    for index in range(count):
        draft = Draft(item_id=item_id, body=f"草稿文案 {index}", model="t", score=float(index),
                      summary="s", reason="r", status=status,
                      created_at=datetime.now(timezone.utc))
        session.add(draft)
        rows.append(draft)
    session.commit()
    for row in rows:
        session.refresh(row)
    return rows


def test_drafts_pagination_and_total(client, session):
    item = seed_items(session)
    seed_drafts(session, item.id, 7)

    first = client.get("/api/drafts?limit=3&offset=0").json()
    assert first["total"] == 7
    assert [row["id"] for row in first["items"]] == [7, 6, 5], "排序保持 created_at desc / id desc"

    last = client.get("/api/drafts?limit=3&offset=6").json()
    assert last["total"] == 7
    assert len(last["items"]) == 1


def test_drafts_total_respects_status_filter(client, session):
    item = seed_items(session)
    seed_drafts(session, item.id, 4, status="approved")
    seed_drafts(session, item.id, 3, status="draft")

    approved = client.get("/api/drafts?status=approved&limit=2").json()
    assert approved["total"] == 4, "total 必须是过滤后的总数"
    assert len(approved["items"]) == 2
    assert {row["status"] for row in approved["items"]} == {"approved"}

    everything = client.get("/api/drafts?limit=50").json()
    assert everything["total"] == 7


def test_drafts_offset_beyond_total_returns_empty_200(client, session):
    item = seed_items(session)
    seed_drafts(session, item.id, 3)

    response = client.get("/api/drafts?limit=50&offset=13")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["items"] == []


def test_publishes_pagination(client, session):
    for index in range(5):
        session.add(Publish(draft_id=index + 1, tweet_url=f"https://x.com/a/status/{index}",
                            mode="dry_run", verified=True,
                            created_at=datetime.now(timezone.utc)))
    session.commit()

    page = client.get("/api/publishes?limit=2&offset=2").json()
    assert page["total"] == 5
    assert [row["id"] for row in page["items"]] == [3, 2]

    beyond = client.get("/api/publishes?limit=2&offset=99").json()
    assert beyond["total"] == 5 and beyond["items"] == []


def test_engagements_pagination(client, session):
    for index in range(6):
        session.add(Engagement(target=f"u{index}", post_url=f"https://x.com/u/status/{index}",
                               body="留言", mode="dry_run",
                               created_at=datetime.now(timezone.utc)))
    session.commit()

    page = client.get("/api/engagements?limit=4&offset=4").json()
    assert page["total"] == 6
    assert [row["id"] for row in page["items"]] == [2, 1]

    beyond = client.get("/api/engagements?limit=4&offset=10").json()
    assert beyond["total"] == 6 and beyond["items"] == []


def test_limit_and_offset_validation(client):
    assert client.get("/api/drafts?limit=0").status_code == 422
    assert client.get("/api/drafts?limit=201").status_code == 422
    assert client.get("/api/drafts?offset=-1").status_code == 422
    assert client.get("/api/publishes?offset=-1").status_code == 422
    assert client.get("/api/engagements?offset=-1").status_code == 422
