"""配额与间隔：纯函数，输入历史记录，输出允许/拒绝 + 原因。

不读数据库、不发网络请求、不读时钟——`now` 一律由调用方传入，便于测试跨日边界。
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str = ""


def as_utc(value: datetime) -> datetime:
    """SQLite 读回 naive 时间，按 UTC 补齐时区后再比较。"""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def local_day(value: datetime) -> date:
    return as_utc(value).astimezone().date()


def active_hour(hour: int, spec: str) -> bool:
    """`7-23` 或跨零点的 `22-6`；空 / off / 0-23 表示不限。"""
    spec = (spec or "").strip().lower()
    if not spec or spec in ("off", "0-23"):
        return True
    try:
        start, end = (int(part) for part in spec.split("-", 1))
    except ValueError:
        return True
    if not (0 <= start <= 23 and 0 <= end <= 23):
        return True
    if start <= end:
        return start <= hour <= end
    return hour >= start or hour <= end


def in_active_window(now: datetime, spec: str) -> bool:
    return active_hour(as_utc(now).astimezone().hour, spec)


def count_on(occurrences: list[datetime], day: date) -> int:
    return sum(1 for moment in occurrences if local_day(moment) == day)


def check_publish(
    *,
    now: datetime,
    recent: list[datetime],
    daily_limit: int,
    min_gap_minutes: int,
    active_hours: str,
) -> Decision:
    if not 1 <= daily_limit <= 20:
        return Decision(False, f"每日上限必须在 1-20 之间（当前 {daily_limit}）")
    if not in_active_window(now, active_hours):
        return Decision(False, f"当前不在允许发帖时段 {active_hours}")
    today = local_day(now)
    if count_on(recent, today) >= daily_limit:
        return Decision(False, f"今日发帖已达上限 {daily_limit}")
    if recent:
        last = max(as_utc(moment) for moment in recent)
        elapsed = as_utc(now) - last
        if elapsed < timedelta(minutes=min_gap_minutes):
            remaining = int((timedelta(minutes=min_gap_minutes) - elapsed).total_seconds() // 60) + 1
            return Decision(False, f"距离上一条发帖不足 {min_gap_minutes} 分钟（还需约 {remaining} 分钟）")
    return Decision(True, "可以发帖")


def check_engage(
    *,
    now: datetime,
    recent: list[tuple[str, datetime]],
    target: str,
    max_per_day: int,
    min_gap_minutes: int,
    max_per_target_per_day: int,
) -> Decision:
    moments = [moment for _, moment in recent]
    today = local_day(now)
    if count_on(moments, today) >= max_per_day:
        return Decision(False, f"今日评论已达上限 {max_per_day}")
    if moments:
        last = max(as_utc(moment) for moment in moments)
        elapsed = as_utc(now) - last
        if elapsed < timedelta(minutes=min_gap_minutes):
            remaining = int((timedelta(minutes=min_gap_minutes) - elapsed).total_seconds() // 60) + 1
            return Decision(False, f"距离上次评论不足 {min_gap_minutes} 分钟（还需约 {remaining} 分钟）")
    if max_per_target_per_day <= 0:
        return Decision(False, f"账号 @{target} 已停用互动")
    same_target_today = sum(
        1
        for name, moment in recent
        if name.lower() == target.lower() and local_day(moment) == today
    )
    if same_target_today >= max_per_target_per_day:
        return Decision(False, f"今日已回复 @{target} {same_target_today} 次，达到单账号上限")
    return Decision(True, "可以评论")


def within_window(now: datetime, created_at: datetime, minutes: int) -> bool:
    return as_utc(now) - as_utc(created_at) <= timedelta(minutes=minutes)


def parse_x_time(value: str | None) -> datetime | None:
    """X/OpenCLI 的 `Wed Dec 02 00:30:10 +0000 2026` 格式。"""
    if not value or not str(value).strip():
        return None
    try:
        return datetime.strptime(str(value).strip(), "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        return None

