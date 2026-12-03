"""配额与间隔：纯函数，不碰数据库。"""

from datetime import datetime, timedelta

from app.pipeline.limits import (
    Decision,
    active_hour,
    check_engage,
    check_publish,
    local_day,
    parse_x_time,
    within_window,
)

NOW = datetime(2026, 12, 2, 12, 0).astimezone()


def test_daily_limit_reached():
    recent = [NOW - timedelta(hours=5), NOW - timedelta(hours=2)]
    decision = check_publish(
        now=NOW, recent=recent, daily_limit=2, min_gap_minutes=72, active_hours="7-23"
    )
    assert decision.allowed is False
    assert "上限" in decision.reason


def test_min_gap_blocks_and_allows():
    blocked = check_publish(
        now=NOW,
        recent=[NOW - timedelta(minutes=30)],
        daily_limit=20,
        min_gap_minutes=72,
        active_hours="7-23",
    )
    assert blocked.allowed is False and "不足 72 分钟" in blocked.reason

    allowed = check_publish(
        now=NOW,
        recent=[NOW - timedelta(minutes=100)],
        daily_limit=20,
        min_gap_minutes=72,
        active_hours="7-23",
    )
    assert allowed == Decision(True, "可以发帖")


def test_cross_day_resets_daily_count():
    """昨天发了 2 条，今天只发 0 条：日上限按本地日期重置。"""
    now = datetime(2026, 12, 3, 1, 0).astimezone()
    recent = [now - timedelta(hours=3), now - timedelta(hours=4)]
    decision = check_publish(
        now=now, recent=recent, daily_limit=2, min_gap_minutes=72, active_hours="0-23"
    )
    assert decision.allowed is True


def test_cross_day_min_gap_still_applies():
    """跨零点也要满足最小间隔：23:50 发过，00:30 不能再发。"""
    now = datetime(2026, 12, 3, 0, 30).astimezone()
    recent = [datetime(2026, 12, 2, 23, 50).astimezone()]
    decision = check_publish(
        now=now, recent=recent, daily_limit=20, min_gap_minutes=72, active_hours="0-23"
    )
    assert decision.allowed is False
    assert "72 分钟" in decision.reason


def test_active_hours_window_and_wrap():
    assert active_hour(5, "7-23") is False
    assert active_hour(9, "7-23") is True
    assert active_hour(23, "22-6") is True
    assert active_hour(3, "22-6") is True
    assert active_hour(12, "22-6") is False
    assert active_hour(3, "") is True

    decision = check_publish(
        now=datetime(2026, 12, 2, 5, 0).astimezone(),
        recent=[],
        daily_limit=20,
        min_gap_minutes=72,
        active_hours="7-23",
    )
    assert decision.allowed is False and "时段" in decision.reason


def test_engage_per_target_daily_limit():
    recent = [("alpha", NOW - timedelta(hours=2))]
    decision = check_engage(
        now=NOW,
        recent=recent,
        target="alpha",
        max_per_day=4,
        min_gap_minutes=60,
        max_per_target_per_day=1,
    )
    assert decision.allowed is False and "单账号上限" in decision.reason

    other = check_engage(
        now=NOW,
        recent=recent,
        target="beta",
        max_per_day=4,
        min_gap_minutes=60,
        max_per_target_per_day=1,
    )
    assert other.allowed is True


def test_engage_daily_cap_and_gap():
    recent = [
        ("a", NOW - timedelta(hours=4)),
        ("b", NOW - timedelta(hours=3)),
        ("c", NOW - timedelta(hours=2)),
        ("d", NOW - timedelta(hours=2)),
    ]
    capped = check_engage(
        now=NOW, recent=recent, target="e", max_per_day=4,
        min_gap_minutes=60, max_per_target_per_day=1,
    )
    assert capped.allowed is False and "上限" in capped.reason

    gapped = check_engage(
        now=NOW, recent=[("a", NOW - timedelta(minutes=10))], target="e",
        max_per_day=4, min_gap_minutes=60, max_per_target_per_day=1,
    )
    assert gapped.allowed is False and "60 分钟" in gapped.reason


def test_parse_and_window_helpers():
    parsed = parse_x_time("Wed Dec 02 00:30:10 +0000 2026")
    assert parsed is not None and parsed.year == 2026
    assert parse_x_time("not a date") is None
    assert within_window(NOW, NOW - timedelta(minutes=30), 90) is True
    assert within_window(NOW, NOW - timedelta(minutes=120), 90) is False
    assert local_day(NOW) == NOW.date()
