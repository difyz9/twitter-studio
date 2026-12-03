"""关键词监听：表达式构建、到期判断、入库状态、失败可诊断、API 契约。"""

from datetime import datetime, timedelta, timezone

import pytest

from app.pipeline.search import build_query, is_due
from app.providers.opencli import OpenCLIError
from app.services import watch

ROW = {
    "id": "3001",
    "author": "alpha",
    "text": "AI video model 的新对比",
    "created_at": "Wed Dec 02 00:30:10 +0000 2026",
    "likes": 40,
    "retweets": 5,
    "replies": 2,
    "views": "9000",
    "url": "https://x.com/alpha/status/3001",
    "media_urls": [],
}


class StubProvider:
    def __init__(self, rows=None, error: Exception | None = None):
        self.rows = [ROW] if rows is None else rows
        self.error = error
        self.calls: list[tuple] = []

    def search(self, query, limit=10, **options):
        self.calls.append((query, limit, options))
        if self.error:
            raise self.error
        return self.rows


def test_build_query_appends_operators():
    assert build_query("AI video", min_faves=50, lang="en") == "AI video min_faves:50 lang:en"
    assert build_query("  AI video  ") == "AI video"
    assert build_query("AI video", min_faves=0, lang=" ") == "AI video"


def test_is_due_handles_naive_utc_and_interval():
    now = datetime.now(timezone.utc)
    assert is_due(now, None, 30) is True
    naive_recent = (now - timedelta(minutes=5)).replace(tzinfo=None)
    assert is_due(now, naive_recent, 30) is False
    naive_old = (now - timedelta(minutes=31)).replace(tzinfo=None)
    assert is_due(now, naive_old, 30) is True


def test_create_watch_rejects_duplicate(session):
    watch.create_watch(session, query="AI video")
    with pytest.raises(watch.WatchRejected):
        watch.create_watch(session, query=" AI video ")
    assert len(watch.list_watches(session)) == 1


def test_run_watch_sends_expression_and_records_status(session):
    row = watch.create_watch(
        session,
        query="AI video",
        product="live",
        min_faves=50,
        lang="en",
        limit=10,
        exclude_replies=True,
        interval_minutes=30,
    )
    stub = StubProvider()

    result = watch.run_watch(session, row, provider=stub)

    assert result == {"stored": 1, "skipped": 0}
    assert stub.calls == [
        ("AI video min_faves:50 lang:en", 10, {"product": "live", "exclude_replies": True})
    ]
    session.refresh(row)
    assert row.last_status == "ok"
    assert row.last_stored == 1
    assert row.last_error == ""
    assert row.last_run_at is not None


def test_run_watch_persists_error_and_reraises(session):
    row = watch.create_watch(session, query="AI video")
    stub = StubProvider(error=OpenCLIError("timeout", "opencli search 超时"))

    with pytest.raises(OpenCLIError):
        watch.run_watch(session, row, provider=stub)

    session.refresh(row)
    assert row.last_status == "error"
    assert "超时" in row.last_error
    assert row.last_stored == 0
    assert row.last_run_at is not None, "失败也要记时间，避免坏配置在调度里空转"


def test_run_due_skips_fresh_and_disabled(session):
    now = datetime.now(timezone.utc)
    old = watch.create_watch(session, query="old", interval_minutes=5)
    old.last_run_at = now - timedelta(minutes=30)
    fresh = watch.create_watch(session, query="fresh", interval_minutes=60)
    fresh.last_run_at = now - timedelta(minutes=1)
    disabled = watch.create_watch(session, query="off", enabled=False)
    disabled.last_run_at = None
    session.commit()

    stub = StubProvider()
    result = watch.run_due(session, provider=stub, now=now)

    assert result["due"] == 1
    assert result["stored"] == 1
    assert [call[0] for call in stub.calls] == ["old"]


def test_run_due_continues_after_one_failure(session):
    first = watch.create_watch(session, query="bad")
    second = watch.create_watch(session, query="good")

    class FlakyProvider(StubProvider):
        def search(self, query, limit=10, **options):
            self.calls.append((query, limit, options))
            if "bad" in query:
                raise OpenCLIError("nonzero", "opencli search 返回失败")
            return self.rows

    stub = FlakyProvider()
    result = watch.run_due(session, provider=stub, now=datetime.now(timezone.utc))

    assert result["due"] == 2
    assert result["failed"] == ["bad"]
    assert result["stored"] == 1
    session.refresh(first)
    session.refresh(second)
    assert first.last_status == "error"
    assert second.last_status == "ok"


def test_watch_api_crud_and_run(client, use_fake_opencli):
    created = client.post(
        "/api/watches",
        json={"query": "AI video", "product": "live", "min_faves": 10, "limit": 5},
    )
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload["query"] == "AI video"
    assert payload["product"] == "live"
    assert payload["last_status"] == ""

    duplicate = client.post("/api/watches", json={"query": "AI video"})
    assert duplicate.status_code == 409

    listing = client.get("/api/watches").json()
    assert listing["total"] == 1

    patched = client.patch(f"/api/watches/{payload['id']}", json={"enabled": False})
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False

    ran = client.post(f"/api/watches/{payload['id']}/run")
    assert ran.status_code == 200, ran.text
    assert ran.json() == {"watch_id": payload["id"], "stored": 2, "skipped": 0}

    again = client.post(f"/api/watches/{payload['id']}/run").json()
    assert again["stored"] == 0 and again["skipped"] == 2

    refreshed = client.get("/api/watches").json()["items"][0]
    assert refreshed["last_status"] == "ok"
    assert refreshed["last_run_at"].endswith("Z"), "naive UTC 必须补 Z，否则前端按本地时区解析会差 8 小时"

    assert client.delete(f"/api/watches/{payload['id']}").status_code == 204
    assert client.get("/api/watches").json()["total"] == 0
