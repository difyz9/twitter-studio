"""时间与日界工具。

日界一律按账号所在时区（`STUDIO_TIMEZONE`，默认 Asia/Shanghai）算「当天 00:00」，
再换算成 UTC 存库/比较 —— 不要拿 UTC 日期当业务日，否则 04:00 生成的计划会在 08:00 消失。
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import settings


def local_zone(tz: str | None = None) -> ZoneInfo:
    return ZoneInfo(tz or settings.timezone)


def local_day_start(now: datetime | None = None, tz: str | None = None) -> datetime:
    """返回「该时区当天 00:00」对应的 UTC 时刻（带时区）。"""
    zone = local_zone(tz)
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    local = moment.astimezone(zone)
    start = datetime(local.year, local.month, local.day, tzinfo=zone)
    return start.astimezone(timezone.utc)


def local_day_end(now: datetime | None = None, tz: str | None = None) -> datetime:
    """当天 24:00（用于 [start, end) 半开区间）。"""
    return local_day_start(now, tz) + timedelta(days=1)
