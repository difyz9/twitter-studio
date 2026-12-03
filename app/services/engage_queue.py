"""候选队列：feed 打分结果落库 → 人工通过 → 复用 engage.reply_to 发送。

这一步仍然不自动发：入队只是把「值得回」的帖子排好，发送必须有人点通过。
`Engagement.post_url` 唯一 + `engage_queue.url` 唯一，保证同一帖不会二次回复。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.logging import get_logger
from ..core.models import EngageQueue
from ..pipeline.limits import as_utc
from ..pipeline.text import normalize_text
from ..providers import opencli
from . import engage, feed

log = get_logger("services.engage_queue")

EXPIRE_MINUTES = 120
CONTEXT_LIMIT = 5


class QueueRejected(RuntimeError):
    """状态不允许或候选已过期。路由映射 409。"""


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now(timezone.utc)


def expire(session: Session, now: datetime | None = None) -> int:
    """queued 超过 2 小时自动过期：旧帖再回已经没有曝光价值。"""
    moment = _now(now)
    cutoff = moment - timedelta(minutes=EXPIRE_MINUTES)
    rows = list(session.scalars(select(EngageQueue).where(EngageQueue.status == "queued")))
    expired = 0
    for row in rows:
        if as_utc(row.created_at) < cutoff:
            row.status = "expired"
            row.decided_at = moment
            expired += 1
    if expired:
        session.commit()
    return expired


def _thread_context(provider, tweet_id: str) -> list[str]:
    """原帖之外的已有回复，生成时用来避开「别人已经说过的话」。失败不阻断入队。"""
    try:
        rows = provider.thread(tweet_id, limit=10)
    except opencli.OpenCLIError as exc:
        log.warning("读取帖子 %s 的回复失败（%s）：%s", tweet_id, exc.reason, exc)
        return []
    texts = []
    for row in rows:
        if str(row.get("id") or "") == str(tweet_id):
            continue
        text = normalize_text(str(row.get("text") or ""))
        if len(text) >= 4 and text not in texts:
            texts.append(text)
    return texts[:CONTEXT_LIMIT]


def sync(
    session: Session,
    *,
    provider=None,
    now: datetime | None = None,
    limit: int = 10,
    enrich: int = 2,
) -> dict:
    """跑一轮信息流，把前 `limit` 条新候选入队；前 `enrich` 条补已有回复上下文。"""
    provider = provider or opencli.get_provider()
    moment = _now(now)
    expired = expire(session, moment)
    result = feed.sweep(session, provider=provider, now=moment)

    existing = set(session.scalars(select(EngageQueue.url)))
    queued = 0
    fresh: list[EngageQueue] = []
    for candidate in result["candidates"]:
        if queued >= limit:
            break
        url = candidate["url"]
        if not url or url in existing:
            continue
        row = EngageQueue(
            tweet_id=candidate["tweet_id"],
            url=url,
            author=candidate["author"],
            source=candidate["source"],
            text=candidate["text"],
            metrics=candidate["metrics"],
            score=candidate["score"],
            reason=candidate["reason"],
            age_minutes=candidate["age_minutes"],
            status="queued",
        )
        session.add(row)
        session.flush()
        existing.add(url)
        fresh.append(row)
        queued += 1
    session.commit()

    enriched = 0
    for row in fresh[: max(0, enrich)]:
        context = _thread_context(provider, row.tweet_id)
        if context:
            row.context = context
            enriched += 1
    if enriched:
        session.commit()

    log.info(
        "互动入队：fetched=%d kept=%d queued=%d expired=%d enriched=%d",
        result["fetched"],
        result["kept"],
        queued,
        expired,
        enriched,
    )
    return {
        "fetched": result["fetched"],
        "kept": result["kept"],
        "queued": queued,
        "expired": expired,
        "enriched": enriched,
        "errors": result["errors"],
    }


def list_queue(
    session: Session,
    *,
    status: str | None = "queued",
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[EngageQueue]]:
    conditions = []
    if status:
        conditions.append(EngageQueue.status == status)
    total = int(
        session.scalar(select(func.count()).select_from(EngageQueue).where(*conditions)) or 0
    )
    rows = list(
        session.scalars(
            select(EngageQueue)
            .where(*conditions)
            .order_by(EngageQueue.score.desc(), EngageQueue.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return total, rows


def _get(session: Session, queue_id: int) -> EngageQueue:
    row = session.get(EngageQueue, queue_id)
    if row is None:
        raise LookupError("候选不存在")
    return row


def approve(
    session: Session,
    queue_id: int,
    *,
    text: str | None = None,
    provider=None,
    client=None,
    now: datetime | None = None,
) -> EngageQueue:
    """人工通过：生成（或使用传入的）回复并发送；dry-run 下只记账。"""
    moment = _now(now)
    row = _get(session, queue_id)
    if row.status != "queued":
        raise QueueRejected(f"当前状态是 {row.status}，只有 queued 可以通过")
    if as_utc(row.created_at) + timedelta(minutes=EXPIRE_MINUTES) < moment:
        row.status = "expired"
        row.decided_at = moment
        session.commit()
        raise QueueRejected("候选已过期，重新扫描信息流")

    candidate = {
        "candidate_id": f"{row.source}:{row.tweet_id}:{row.author}",
        "kind": row.source,
        "author": row.author,
        "url": row.url,
        "text": row.text,
    }
    try:
        record = engage.reply_to(
            session,
            candidate,
            text,
            provider=provider,
            client=client,
            context=list(row.context or []) or None,
        )
    except engage.EngageFailed as exc:
        row.status = "failed"
        row.error = str(exc)[:500]
        row.decided_at = moment
        session.commit()
        raise

    row.status = "sent"
    row.mode = record.mode
    row.engaged_id = record.id
    row.proposed_text = record.body
    row.decided_at = moment
    session.commit()
    return row


def reject(session: Session, queue_id: int, *, now: datetime | None = None) -> EngageQueue:
    row = _get(session, queue_id)
    if row.status != "queued":
        raise QueueRejected(f"当前状态是 {row.status}，只有 queued 可以跳过")
    row.status = "rejected"
    row.decided_at = _now(now)
    session.commit()
    return row


__all__ = ["QueueRejected", "expire", "sync", "list_queue", "approve", "reject"]
