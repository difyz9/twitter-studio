"""统计与限额：当日计数、状态汇总、settings 表覆盖环境变量默认值。"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.files import image_usable
from ..core.timeutil import local_day_end, local_day_start
from ..core.models import (Draft, Engagement, Item, Publish, QualityReportRow, Setting, Topic,
                           TopicCandidate)
from ..pipeline.limits import as_utc, local_day

CAP_KEYS = (
    "daily_limit",
    "min_gap_minutes",
    "active_hours",
    "engage_max_per_day",
    "engage_min_gap_minutes",
    "engage_max_per_target_per_day",
    "engage_target_window_minutes",
)
_INT_KEYS = {key for key in CAP_KEYS if key != "active_hours"}


def _local_today(now: datetime | None = None):
    return local_day(now or datetime.now(timezone.utc))


def published_today(session: Session, now: datetime | None = None) -> int:
    """只计真实发布（mode='live'）；dry-run 走 dry_run_today。"""
    day = _local_today(now)
    moments = session.scalars(select(Publish.created_at).where(Publish.mode == "live"))
    return sum(1 for moment in moments if local_day(as_utc(moment)) == day)


def dry_run_today(session: Session, now: datetime | None = None) -> int:
    day = _local_today(now)
    moments = session.scalars(select(Publish.created_at).where(Publish.mode == "dry_run"))
    return sum(1 for moment in moments if local_day(as_utc(moment)) == day)


def engaged_today(session: Session, now: datetime | None = None) -> int:
    day = _local_today(now)
    moments = session.scalars(select(Engagement.created_at))
    return sum(1 for moment in moments if local_day(as_utc(moment)) == day)


def _count(session: Session, model, *where) -> int:
    stmt = select(func.count()).select_from(model)
    for clause in where:
        stmt = stmt.where(clause)
    return int(session.scalar(stmt) or 0)


def default_caps() -> dict:
    return {
        "daily_limit": settings.daily_limit,
        "min_gap_minutes": settings.min_gap_minutes,
        "active_hours": settings.active_hours,
        "engage_max_per_day": settings.engage_max_per_day,
        "engage_min_gap_minutes": settings.engage_min_gap_minutes,
        "engage_max_per_target_per_day": settings.engage_max_per_target_per_day,
        "engage_target_window_minutes": settings.engage_target_window_minutes,
    }


def load_caps(session: Session) -> dict:
    """settings 表里的值覆盖环境变量默认值；无法解析的行忽略。"""
    caps = default_caps()
    for row in session.scalars(select(Setting).where(Setting.key.in_(CAP_KEYS))):
        if row.key in _INT_KEYS:
            try:
                caps[row.key] = int(row.value)
            except (TypeError, ValueError):
                continue
        elif row.value.strip():
            caps[row.key] = row.value.strip()
    return caps


def save_caps(session: Session, values: dict) -> dict:
    for key, value in values.items():
        if key not in CAP_KEYS or value is None:
            continue
        row = session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=str(value)))
        else:
            row.value = str(value)
    session.commit()
    return load_caps(session)


def approved_without_usable_image(session: Session) -> int:
    """approved 里「配图不可用」的条数：没路径，或路径在但文件已删。

    与 job_publish 的候选/跳过判断共用 core.files.image_usable，
    避免三处口径漂移（横幅、status、调度）。
    """
    rows = session.scalars(select(Draft).where(Draft.status == "approved"))
    return sum(1 for draft in rows if not image_usable(draft))


def snapshot(session: Session, now: datetime | None = None) -> dict:
    """`now` 可注入：日界计数（published_today / planned）据此判断，便于用例断言。"""
    moment = now or datetime.now(timezone.utc)
    return {
        "items": _count(session, Item),
        "drafts_pending": _count(session, Draft, Draft.status == "draft"),
        "approved": _count(session, Draft, Draft.status == "approved"),
        "approved_no_image": approved_without_usable_image(session),
        "topics": _count(session, Topic),
        "quality_reports": _count(session, QualityReportRow),
        "quality_publish": _count(session, QualityReportRow,
                                  QualityReportRow.verdict == "publish"),
        "planned": _count(
            session, TopicCandidate,
            TopicCandidate.status == "planned",
            TopicCandidate.planned_at >= local_day_start(moment),
            TopicCandidate.planned_at < local_day_end(moment),
        ),
        "published_today": published_today(session, moment),
        "dry_run_today": dry_run_today(session, moment),
        "engaged_today": engaged_today(session, moment),
        "caps": load_caps(session),
    }
