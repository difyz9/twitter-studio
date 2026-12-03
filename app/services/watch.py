"""关键词监听编排：定义 → 到期判断 → opencli 搜索 → 入库 → 记录状态。

一轮监听就是一次 `opencli twitter search`；X 没有流式订阅，靠 `interval_minutes`
控制频率。失败也会写 `last_run_at`，避免坏关键词在调度里无限重试。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.logging import get_logger
from ..core.models import KeywordWatch
from ..pipeline.search import build_query, is_due
from ..providers import opencli
from . import browse

log = get_logger("services.watch")


class WatchRejected(RuntimeError):
    """重复关键词（路由映射 409）。"""


def list_watches(session: Session) -> list[KeywordWatch]:
    return list(session.scalars(select(KeywordWatch).order_by(KeywordWatch.id.desc())))


def get_watch(session: Session, watch_id: int) -> KeywordWatch:
    row = session.get(KeywordWatch, watch_id)
    if row is None:
        raise LookupError("监听不存在")
    return row


def _clean_query(query: str) -> str:
    value = query.strip()
    if not value:
        raise WatchRejected("关键词不能为空")
    return value


def _duplicate(session: Session, query: str, exclude_id: int | None = None) -> bool:
    stmt = select(KeywordWatch.id).where(KeywordWatch.query == query)
    if exclude_id is not None:
        stmt = stmt.where(KeywordWatch.id != exclude_id)
    return session.scalar(stmt) is not None


def create_watch(session: Session, *, query: str, **fields) -> KeywordWatch:
    name = _clean_query(query)
    if _duplicate(session, name):
        raise WatchRejected(f"关键词已在监听：{name}")
    row = KeywordWatch(query=name, **fields)
    session.add(row)
    try:
        session.commit()
    except IntegrityError as exc:  # 并发下唯一索引兜底
        session.rollback()
        raise WatchRejected(f"关键词已在监听：{name}") from exc
    return row


def update_watch(session: Session, watch_id: int, patch: dict) -> KeywordWatch:
    row = get_watch(session, watch_id)
    if "query" in patch and patch["query"] is not None:
        name = _clean_query(patch["query"])
        if name != row.query and _duplicate(session, name, exclude_id=row.id):
            raise WatchRejected(f"关键词已在监听：{name}")
        row.query = name
    for key, value in patch.items():
        if key == "query" or value is None:
            continue
        setattr(row, key, value)
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise WatchRejected("关键词已在监听") from exc
    return row


def delete_watch(session: Session, watch_id: int) -> None:
    row = get_watch(session, watch_id)
    session.delete(row)
    session.commit()


def run_watch(session: Session, watch: KeywordWatch, provider=None) -> dict:
    """跑一轮；成功后更新 last_*，失败落 last_error 后原样抛出（调度层吞掉）。"""
    provider = provider or opencli.get_provider()
    expression = build_query(watch.query, min_faves=watch.min_faves, lang=watch.lang)
    watch.last_run_at = datetime.now(timezone.utc)
    try:
        result = browse.browse_search(
            session,
            watch.query,
            watch.limit,
            provider=provider,
            search_query=expression,
            product=watch.product,
            exclude_replies=watch.exclude_replies,
        )
    except Exception as exc:
        watch.last_status = "error"
        watch.last_error = str(exc)[:500]
        watch.last_stored = 0
        session.commit()
        raise
    watch.last_status = "ok"
    watch.last_error = ""
    watch.last_stored = result["stored"]
    session.commit()
    log.info(
        "监听 %r 完成：入库 %d 条，跳过 %d 条",
        watch.query,
        result["stored"],
        result["skipped"],
    )
    return {"stored": result["stored"], "skipped": result["skipped"]}


def run_due(
    session: Session,
    provider=None,
    now: datetime | None = None,
) -> dict:
    """跑所有到期的 enabled 监听；单条失败不阻断其它关键词。"""
    now = now or datetime.now(timezone.utc)
    rows = list(session.scalars(select(KeywordWatch).where(KeywordWatch.enabled.is_(True))))
    due = [row for row in rows if is_due(now, row.last_run_at, row.interval_minutes)]
    stored = skipped = 0
    failed: list[str] = []
    for watch in due:
        try:
            result = run_watch(session, watch, provider=provider)
            stored += result["stored"]
            skipped += result["skipped"]
        except Exception as exc:  # noqa: BLE001 - 单条失败继续跑下一条
            log.warning("监听 %r 失败：%s", watch.query, exc)
            failed.append(watch.query)
    return {
        "due": len(due),
        "stored": stored,
        "skipped": skipped,
        "failed": failed,
    }
