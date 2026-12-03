"""互动打分：时效窗口、甜点区、硬过滤与理由文案。"""

from datetime import datetime, timedelta, timezone

from app.pipeline import engage_rank as rank

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
TEXT = "agent 的记忆策略第 3 个误区：先写检索日志，再谈长期记忆"


def row(*, minutes=5, likes=300, replies=10, retweets=20, text=TEXT,
        author="alpha", metrics=None, **overrides):
    data = {
        "tweet_id": "1",
        "url": "https://x.com/alpha/status/1",
        "author": author,
        "text": text,
        "created_at": NOW - timedelta(minutes=minutes),
        "metrics": metrics if metrics is not None else {
            "likes": likes, "replies": replies, "retweets": retweets, "views": 5000,
        },
        "is_retweet": False,
    }
    data.update(overrides)
    return data


def evaluate(data, **kwargs):
    kwargs.setdefault("source", "following")
    return rank.evaluate(data, now=NOW, **kwargs)


def test_good_post_scores_high_and_explains_itself():
    scored, reason = evaluate(row())
    assert reason == ""
    assert scored is not None
    assert scored.score >= rank.SUGGEST_MIN
    assert "分钟前" in scored.reason
    assert "赞" in scored.reason
    assert "速度" in scored.reason


def test_fresh_mid_size_beats_old_large():
    fresh, _ = evaluate(
        row(minutes=5, likes=300, replies=10), source="for-you"
    )
    old, _ = evaluate(
        row(
            tweet_id="2",
            minutes=150,
            likes=1500,
            replies=40,
            text="老帖：AI 行业的 10 个判断",
        ),
        source="for-you",
    )
    assert fresh is not None and old is not None
    assert fresh.score > old.score


def test_too_hot_is_filtered():
    assert evaluate(row(likes=2500))[1] == "too_hot"
    assert evaluate(row(replies=120))[1] == "too_hot"


def test_retweet_self_and_short_are_filtered():
    assert evaluate(row(text="RT @" + TEXT))[1] == "retweet"
    assert evaluate(row(), self_username="alpha")[1] == "self"
    assert evaluate(row(text="太短"))[1] == "too_short"
    assert evaluate(row(tweet_id="", url=""))[1] == "no_id"


def test_window_depends_on_source():
    stale = row(minutes=100)
    assert evaluate(stale, source="following")[1] == "too_old"
    assert evaluate(stale, source="for-you")[1] == ""


def test_keyword_match_lifts_score():
    plain, _ = evaluate(row(), keywords=())
    matched, _ = evaluate(row(), keywords=("记忆",))
    assert plain is not None and matched is not None
    assert matched.score > plain.score
    assert "记忆" in matched.reason


def test_compact_metric_strings_are_parsed():
    assert rank.as_int("1.2K") == 1200
    assert rank.as_int("3,400") == 3400
    assert rank.as_int("") == 0
    scored, _ = evaluate(row(metrics={"likes": "1.2K", "replies": 10, "retweets": 0}))
    assert scored is not None
    assert scored.score > 0
