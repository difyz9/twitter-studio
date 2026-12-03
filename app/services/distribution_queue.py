"""异步发布队列：API 只入队，后台 worker 生成文案并发布。

队列就是 `distributions.status='queued'` 的行；`payload` 保存用户选择的图片/标题/正文。
worker 单线程、一次一条，避免同一账号并发写；领取用条件 UPDATE，多进程也不会重复消费。
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.db import SessionLocal
from ..core.logging import get_logger
from ..core.models import Audit, Distribution, Item
from ..pipeline.limits import as_utc
from . import distribute

log = get_logger("services.distribution_queue")

_stop = threading.Event()
_thread: threading.Thread | None = None
_RETRY_HINTS = ("距离上一条", "上限", "时段", "配额")
_RETRY_DELAY = timedelta(minutes=10)


def _fail(session: Session, row_id: int, reason: str) -> Distribution | None:
    session.rollback()
    row = session.get(Distribution, row_id)
    if row is None:
        return None
    row.status = "failed"
    row.error = reason[:500]
    session.add(Audit(action="distribution.queue_failed",
                      payload={"distribution_id": row.id, "error": reason[:300]}))
    session.commit()
    return row


def _requeue(session: Session, row_id: int, reason: str) -> Distribution | None:
    """配额/间隔类拒绝：退回 queued，10 分钟后再试，而不是直接失败。"""
    session.rollback()
    row = session.get(Distribution, row_id)
    if row is None:
        return None
    row.status = "queued"
    row.not_before = datetime.now(timezone.utc) + _RETRY_DELAY
    row.error = reason[:500]
    session.add(Audit(action="distribution.requeued",
                      payload={"distribution_id": row.id, "reason": reason[:200]}))
    session.commit()
    return row


def claim_next(session: Session) -> Distribution | None:
    """原子领取一条到期 queued；条件 UPDATE 保证多进程只有一个 worker 成功。"""
    now = datetime.now(timezone.utc)
    rows = list(
        session.scalars(
            select(Distribution)
            .where(Distribution.status == "queued")
            .order_by(Distribution.id.asc())
        )
    )
    for row in rows:
        if row.not_before is not None and as_utc(row.not_before) > now:
            continue
        claimed = session.execute(
            update(Distribution)
            .where(Distribution.id == row.id, Distribution.status == "queued")
            .values(status="generating")
        )
        session.commit()
        if claimed.rowcount:
            session.refresh(row)
            return row
        session.expire_all()
    return None


def process_row(session: Session, row: Distribution) -> Distribution | None:
    item = session.get(Item, row.item_id)
    if item is None:
        return _fail(session, row.id, "素材不存在")
    payload = row.payload or {}
    try:
        title, body, tags, paths, hashes = distribute.build_content(
            session,
            item,
            row.target,
            images=payload.get("images"),
            caption=payload.get("caption"),
            title=payload.get("title"),
            exclude_id=row.id,
        )
        row.title = title
        row.caption = body
        row.tags = tags
        row.media = paths
        row.image_hashes = hashes
        row.status = "draft"
        row.error = ""
        session.add(Audit(action="distribution.queue_ready",
                          payload={"distribution_id": row.id}))
        session.commit()

        distribute.approve(session, row.id)
        session.add(Audit(action="distribution.queue_publish",
                          payload={"distribution_id": row.id, "target": row.target}))
        session.commit()
        result = distribute.publish_distribution(session, row.id)
        log.info("队列分发 #%s 完成：%s", row.id, result.status)
        return result
    except distribute.DistributionRejected as exc:
        reason = str(exc)
        if any(hint in reason for hint in _RETRY_HINTS):
            log.info("队列分发 #%s 延后重试：%s", row.id, reason)
            return _requeue(session, row.id, reason)
        log.warning("队列分发 #%s 失败：%s", row.id, exc)
        return _fail(session, row.id, reason)
    except Exception as exc:  # noqa: BLE001 - 单条失败不能拖垮 worker
        log.warning("队列分发 #%s 失败：%s", row.id, exc)
        return _fail(session, row.id, str(exc))


def process_once(session: Session, limit: int = 1) -> dict:
    processed = 0
    failed = 0
    ids: list[int] = []
    for _ in range(max(1, limit)):
        row = claim_next(session)
        if row is None:
            break
        result = process_row(session, row)
        processed += 1
        ids.append(row.id)
        if result is None or result.status == "failed":
            failed += 1
    return {"processed": processed, "failed": failed, "ids": ids}


def pending(session: Session) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(Distribution)
            .where(Distribution.status.in_(("queued", "generating", "publishing")))
        ) or 0
    )


def _loop() -> None:
    while not _stop.is_set():
        worked = 0
        try:
            with SessionLocal() as session:
                worked = process_once(session, limit=1)["processed"]
        except Exception as exc:  # noqa: BLE001 - 数据库/进程异常也只记日志
            log.warning("发布 worker 异常：%s", exc)
        _stop.wait(1 if worked else 5)


def start() -> None:
    global _thread
    if not settings.publish_worker:
        return
    if _thread is not None and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="distribution-worker", daemon=True)
    _thread.start()
    log.info("发布队列 worker 已启动")


def stop() -> None:
    global _thread
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=3)
        _thread = None


def reset() -> None:
    """测试用：停止线程并清空停止标记。"""
    stop()
