"""发布：限额 → 状态机 → opencli post → 记账 → 可见性核对。

两个硬门一起才发真帖：STUDIO_DRY_RUN=0 且 TWITTER_PUBLISH_USERNAME 非空。
写操作执行前先落 audit 记录，避免超时后重复发布。
live 发布后用 X 官方 oembed 核对，查不到就把记录标成 verified=False、草稿置 unverified，
并允许显式 force 重发。
"""

from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.logging import get_logger
from ..core.models import Audit, Draft, Publish
from ..pipeline import safety
from ..pipeline.limits import check_publish
from ..core.files import image_usable
from ..providers import media, opencli, verify
from .stats import load_caps

log = get_logger("services.publish")

PENDING_VERIFY_STATUS = "published_pending_verify"


class PublishRejected(RuntimeError):
    """状态或限额不允许。路由映射 409。"""


class PublishFailed(RuntimeError):
    """opencli 执行失败。路由映射 502。"""


def approve_draft(session: Session, draft_id: int) -> Draft:
    draft = session.get(Draft, draft_id)
    if draft is None:
        raise LookupError(f"draft {draft_id} 不存在")
    if draft.status != "draft":
        raise PublishRejected(f"草稿状态是 {draft.status}，只有 draft 可以审核通过")
    ok, reason = safety.review_text(draft.body)
    if not ok:
        raise PublishRejected(f"红线未通过: {reason}")
    draft.status = "approved"
    draft.error = ""
    session.add(Audit(action="draft.approve", payload={"draft_id": draft.id}))
    session.commit()
    session.refresh(draft)
    log.info("草稿 #%s 已审核通过", draft.id)
    return draft


def _recent_publishes(session: Session) -> list[datetime]:
    """只统计「已确认可见」的真实发布：dry-run 与未确认的都不占配额。"""
    return list(
        session.scalars(
            select(Publish.created_at).where(Publish.mode == "live", Publish.verified.is_(True))
        )
    )


def _latest_live(session: Session, draft_id: int) -> Publish | None:
    return session.scalar(
        select(Publish)
        .where(Publish.draft_id == draft_id, Publish.mode == "live")
        .order_by(Publish.id.desc())
    )


# 兼容旧名字（H 轮之前已经在用的调用点）；实现只在 pipeline.text 里有一份
draft_has_image = image_usable


def publish_draft(session: Session, draft_id: int, provider=None, verifier=None,
                  force: bool = False) -> Publish:
    draft = session.get(Draft, draft_id)
    if draft is None:
        raise LookupError(f"draft {draft_id} 不存在")

    # 已有 live 记录：pending / unverified / verified 三种处理不同，但都不允许静默重发
    previous_unverified = None
    previous_live = _latest_live(session, draft.id)
    if previous_live is not None:
        if previous_live.verified is False and draft.status == "unverified":
            if not force:
                raise PublishRejected("上一条 live 未确认可见，如需重发加 force=true")
            previous_unverified = previous_live
        elif previous_live.verified is False and draft.status == PENDING_VERIFY_STATUS:
            raise PublishRejected("这条草稿已经真实发布过，正在等待核对；不要重发")
        else:
            raise PublishRejected("这条草稿已经真实发布过并确认可见，不重复发")

    allowed_status = {"approved"}
    if force:
        allowed_status.add("unverified")
    if draft.status not in allowed_status:
        raise PublishRejected(f"草稿状态是 {draft.status}，必须先 approved 才能发布")

    ok, reason = safety.review_text(draft.body)
    if not ok:
        raise PublishRejected(f"红线未通过: {reason}")

    caps = load_caps(session)
    decision = check_publish(
        now=datetime.now(timezone.utc),
        recent=_recent_publishes(session),
        daily_limit=caps["daily_limit"],
        min_gap_minutes=caps["min_gap_minutes"],
        active_hours=caps["active_hours"],
    )
    if not decision.allowed:
        raise PublishRejected(decision.reason)

    images = (
        [str(media.prepare_x_image(draft.image_path))] if draft_has_image(draft) else []
    )
    live = settings.live_publishing
    no_image_blocked = live and settings.require_image and not images
    if no_image_blocked and not force:
        raise PublishRejected(
            "未带图，当前策略不允许纯文本发布（STUDIO_REQUIRE_IMAGE）；确需发布请带 force=true"
        )

    session.add(
        Audit(
            action="publish.attempt",
            payload={
                "draft_id": draft.id,
                "mode": settings.publish_mode,
                "text": draft.body,
                "images": images,
            },
        )
    )
    if previous_unverified is not None:
        session.add(
            Audit(
                action="publish.retry",
                payload={"draft_id": draft.id, "previous_id": previous_unverified.id},
            )
        )
    if no_image_blocked and force:
        session.add(Audit(action="publish.force_no_image", payload={"draft_id": draft.id}))
    session.commit()

    if not live:
        # 双门未全开：不启动子进程，只记 dry-run（不核对，所以 API 会回 verified=null）
        record = Publish(
            draft_id=draft.id,
            tweet_url="",
            mode="dry_run",
            verified=True,
            created_at=datetime.now(timezone.utc),
        )
        session.add(record)
        draft.status = "published"
        draft.error = ""
        session.add(Audit(action="publish.result", payload={"draft_id": draft.id, "mode": "dry_run"}))
        session.commit()
        session.refresh(record)
        log.info("草稿 #%s 发布结果 mode=dry_run", draft.id)
        return record

    provider = provider or opencli.get_provider()
    try:
        result = provider.post(draft.body, images=images)
    except opencli.OpenCLIError as exc:
        draft.status = "failed"
        draft.error = f"{exc.reason}: {exc}"[:500]
        session.add(
            Audit(
                action="publish.failed",
                payload={"draft_id": draft.id, "reason": exc.reason, "detail": exc.detail[:300]},
            )
        )
        session.commit()
        raise PublishFailed(f"发布失败（{exc.reason}）: {exc}") from exc

    tweet_url = str(result.get("url") or "")
    # 先落库再核对：核对抛异常也不能出现「帖已发、库里没记录」
    record = Publish(
        draft_id=draft.id,
        tweet_url=tweet_url,
        mode="live",
        verified=False,
        created_at=datetime.now(timezone.utc),
    )
    session.add(record)
    draft.status = PENDING_VERIFY_STATUS
    draft.error = ""
    session.add(
        Audit(action="publish.result", payload={"draft_id": draft.id, "mode": "live", "pending": True})
    )
    session.commit()
    session.refresh(record)

    checker = verifier if verifier is not None else verify.get_verifier()
    try:
        visible, reason = checker.verify(tweet_url) if tweet_url else (False, "no_url")
    except Exception as exc:  # 核对自身异常：帖子已发出，不能 500，也不能重复发
        draft.error = f"发布已发出但核对异常：{exc}"[:500]
        session.add(
            Audit(
                action="publish.verify_error",
                payload={"draft_id": draft.id, "url": tweet_url, "error": str(exc)[:300]},
            )
        )
        session.commit()
        log.warning("草稿 #%s 发布后核对异常（保留 pending）：%s", draft.id, exc)
        return record

    if visible is True:
        record.verified = True
        draft.status = "published"
        draft.error = ""
        log.info("草稿 #%s 发布后核对：可见 %s", draft.id, tweet_url)
    else:
        record.verified = False
        draft.status = "unverified"
        draft.error = "发布未确认：X 上查不到该帖"
        session.add(
            Audit(
                action="publish.unverified",
                payload={
                    "draft_id": draft.id,
                    "url": tweet_url,
                    "reason": reason,
                    "checked": "visible" if visible else "unknown" if visible is None else "missing",
                },
            )
        )
        log.warning("草稿 #%s 发布后核对失败（%s）：%s", draft.id, reason, tweet_url)

    session.commit()
    session.refresh(record)
    log.info("草稿 #%s 发布结果 mode=live verified=%s", draft.id, record.verified)
    return record


def list_publishes(session: Session, limit: int = 50, offset: int = 0) -> tuple[int, list[Publish]]:
    total = session.scalar(select(func.count()).select_from(Publish)) or 0
    stmt = select(Publish).order_by(Publish.id.desc()).offset(offset).limit(limit)
    return int(total), list(session.scalars(stmt))
