"""采集规范化与去重。"""

from app.services import browse


class StubProvider:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def search(self, query, limit=10):
        self.calls.append(("search", query, limit))
        return self.rows

    def tweets(self, user, limit=10):
        self.calls.append(("tweets", user, limit))
        return self.rows

    def trending(self, limit=20):
        return [{"topic": "AI agent", "rank": 1}]


ROW = {
    "id": "1001",
    "author": "@alpha",
    "text": "AI agent 缺的是可观测性 https://t.co/abc",
    "created_at": "Wed Dec 02 00:30:10 +0000 2026",
    "likes": 1,
    "retweets": 2,
    "replies": 3,
    "views": "1500",
    "url": "https://x.com/alpha/status/1001",
    "media_urls": ["https://pbs.twimg.com/media/a.jpg"],
}


def test_normalize_row_strips_tco_and_handle():
    payload = browse.normalize_row(ROW, "search")
    assert payload["author"] == "alpha"
    assert "t.co" not in payload["body"]
    assert payload["metrics"]["views"] == "1500"
    assert payload["media"] == ["https://pbs.twimg.com/media/a.jpg"]


def test_normalize_row_adds_video_poster_for_gallery():
    """视频没有图片 URL，media_posters 的封面必须一起存，否则瀑布流是空卡。"""
    payload = browse.normalize_row(
        {
            **ROW,
            "url": "https://x.com/alpha/status/1009",
            "media_urls": ["https://video.twimg.com/amplify_video/1/vid/avc1/a.mp4"],
            "media_posters": ["https://pbs.twimg.com/amplify_video_thumb/1/img/p.jpg"],
        },
        "search",
    )
    assert payload["media"] == [
        "https://video.twimg.com/amplify_video/1/vid/avc1/a.mp4",
        "https://pbs.twimg.com/amplify_video_thumb/1/img/p.jpg",
    ]


def test_normalize_row_rejects_incomplete():
    assert browse.normalize_row({"text": ""}, "search") is None
    assert browse.normalize_row({"url": "https://x.com/a/status/1"}, "search") is None


def test_store_rows_deduplicates(session):
    first = browse.store_rows(session, [ROW, dict(ROW, url="https://x.com/alpha/status/1002")], "search")
    assert first["stored"] == 2 and first["skipped"] == 0

    again = browse.store_rows(session, [ROW], "search")
    assert again["stored"] == 0 and again["skipped"] == 1
    total, rows = browse.list_items(session)
    assert total == 2 and len(rows) == 2


def test_store_rows_caches_images_under_media_collected(session, tmp_path, monkeypatch):
    """采集入库后图片落盘到 media/collected/<日期>/，media_local 存本地 URL。"""
    from app.core.config import settings
    from app.providers import media as media_provider

    monkeypatch.setattr(settings, "cache_media", True)
    monkeypatch.setattr(settings, "media_dir", tmp_path)
    downloaded: list[str] = []

    def fake_download(url, folder, prefix="", *, timeout=30.0):
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "deadbeefdeadbeef.jpg"
        path.write_bytes(b"\xff\xd8\xfffake")
        downloaded.append(url)
        return path, "deadbeefdeadbeef"

    monkeypatch.setattr(media_provider, "download_image", fake_download)

    item = browse.store_rows(session, [ROW], "search")["items"][0]

    assert downloaded == ["https://pbs.twimg.com/media/a.jpg"]
    assert len(item.media_local) == 1
    assert item.media_local[0].startswith("/media/collected/")
    assert item.media_local[0].endswith("/deadbeefdeadbeef.jpg")
    assert item.media == ["https://pbs.twimg.com/media/a.jpg"]


def test_browse_search_and_users_use_provider(session):
    stub = StubProvider([ROW])
    assert browse.browse_search(session, "AI agent", 3, provider=stub)["stored"] == 1
    assert stub.calls[0] == ("search", "AI agent", 3)

    assert browse.browse_users(session, ["beta"], 2, provider=stub)["stored"] == 0
    assert stub.calls[-1] == ("tweets", "beta", 2)


def test_trending_stores_topics(session):
    result = browse.browse_trending(session, 5, provider=StubProvider([]))
    assert result["stored"] == 1
    total, rows = browse.list_items(session, source="trending")
    assert total == 1
    assert rows[0].body == "AI agent"
