"""增长测量：只读 X，把每帖指标与账号粉丝数落库（不做任何写操作）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.logging import get_logger
from ..core.models import Audit, FollowerSnapshot, MetricSnapshot, Publish
from ..pipeline.limits import as_utc
from ..providers.opencli import OpenCLIError

log = get_logger("services.measure")

SNAPSHOT_HOURS = (1, 6, 24)


def tweet_id(url: str) -> str:
    return str(url or "").rstrip("/").split("/")[-1].split("?")[0]


def _metrics(row: dict) -> tuple[int, int, int, int]:
    metrics = row.get("metrics") or {}
    views = int(metrics.get("views") or row.get("views") or 0)
    likes = int(metrics.get("likes") or row.get("likes") or 0)
    retweets = int(metrics.get("retweets") or row.get("retweets") or 0)
    replies = int(metrics.get("replies") or row.get("replies") or 0)
    return views, likes, retweets, replies


def snapshot_posts(session: Session, provider, username: str, now: datetime | None = None) -> dict:
    """对 24h 内的 live 帖取 1h/6h/24h 三个点位。"""
    moment = now or datetime.now(timezone.utc)
    recent = [
        publish for publish in session.scalars(select(Publish).where(Publish.mode == "live")).all()
        if publish.tweet_url and moment - as_utc(publish.created_at) <= timedelta(hours=24)
        and as_utc(publish.created_at) <= moment
    ]
    if not recent:
        return {"publishes": 0, "snapshots": 0}

    rows = provider.tweets(username, limit=50) or []
    by_id = {tweet_id(row.get("url") or row.get("tweet_url") or ""): row for row in rows}

    written = 0
    for publish in recent:
        created = as_utc(publish.created_at)
        for hours in SNAPSHOT_HOURS:
            at = created + timedelta(hours=hours)
            if moment < at:
                continue
            exists = session.scalar(
                select(MetricSnapshot).where(
                    MetricSnapshot.publish_id == publish.id, MetricSnapshot.at == at
                )
            )
            if exists is not None:
                continue
            row = by_id.get(tweet_id(publish.tweet_url))
            if row is None:
                continue
            views, likes, retweets, replies = _metrics(row)
            session.add(MetricSnapshot(
                publish_id=publish.id, at=at, views=views, likes=likes,
                retweets=retweets, replies=replies, source="tweets",
            ))
            written += 1
    session.commit()
    return {"publishes": len(recent), "snapshots": written}


def snapshot_followers(session: Session, provider, username: str,
                       now: datetime | None = None) -> dict:
    """账号级粉丝数（每小时一条）；拿不到就记 audit 跳过，绝不用互动数倒推。"""
    moment = (now or datetime.now(timezone.utc)).replace(minute=0, second=0, microsecond=0)
    try:
        profile = provider.profile(username)
    except OpenCLIError as exc:
        session.add(Audit(action="growth.follower_unavailable",
                          payload={"reason": exc.reason, "detail": exc.detail[:200]}))
        session.commit()
        return {"ok": False, "reason": exc.reason}
    followers = profile.get("followers")
    if followers is None:
        session.add(Audit(action="growth.follower_unavailable", payload={"reason": "no_field"}))
        session.commit()
        return {"ok": False, "reason": "no_field"}
    exists = session.scalar(select(FollowerSnapshot).where(FollowerSnapshot.at == moment))
    if exists is not None:
        return {"ok": True, "followers": exists.followers, "skipped": True}
    session.add(FollowerSnapshot(at=moment, followers=int(followers)))
    session.commit()
    return {"ok": True, "followers": int(followers)}


def _nearest(session: Session, at: datetime, *, after: bool = False) -> FollowerSnapshot | None:
    rows = list(session.scalars(select(FollowerSnapshot).order_by(FollowerSnapshot.at)).all())
    candidates = [row for row in rows if (as_utc(row.at) >= at if after else as_utc(row.at) <= at)]
    if not candidates:
        return None
    return candidates[0] if after else candidates[-1]


def _window_peers(publishes: list[Publish], publish: Publish) -> list[Publish]:
    """与 publish 的 24h 窗口**相交**的帖（含自己）。

    用相交而不是「起点在 [c, c+24h) 内」：后者会让 5 分钟内连发的第二条
    看不到第一条（分母只剩自己 → share=1 → 3.5 变 5.0），与「同窗按曝光分摊」矛盾。
    相交定义下：同日连发按曝光分摊，相隔 ≥24h 的帖互不相交（share=1，不稀释）。
    """
    start = as_utc(publish.created_at)
    end = start + timedelta(hours=24)
    return [
        peer for peer in publishes
        if as_utc(peer.created_at) < end and as_utc(peer.created_at) + timedelta(hours=24) > start
    ]


def settle_windows(session: Session) -> int:
    """窗口分组归因：delta × (本帖 24h 曝光 / 同窗口内所有帖 24h 曝光)。

    分母只取**同一窗口**的 peers，所以跨天的帖 share=1（不稀释），
    同窗口的帖才按曝光分摊。缺粉丝快照 → follower_delta_est=None（不当 0 记账）。
    """
    publishes = [
        publish for publish in session.scalars(select(Publish).where(Publish.mode == "live")).all()
        if publish.tweet_url
    ]
    if not publishes:
        return 0

    snapshot_of: dict[int, MetricSnapshot] = {}
    for publish in publishes:
        snapshot = session.scalar(
            select(MetricSnapshot).where(
                MetricSnapshot.publish_id == publish.id,
                MetricSnapshot.at == as_utc(publish.created_at) + timedelta(hours=24),
            )
        )
        if snapshot is not None:
            snapshot_of[publish.id] = snapshot

    settled = 0
    for publish in publishes:
        snapshot = snapshot_of.get(publish.id)
        if snapshot is None:
            continue
        start = _nearest(session, as_utc(publish.created_at))
        end = _nearest(session, as_utc(publish.created_at) + timedelta(hours=24))
        if start is None or end is None or end.at <= start.at:
            snapshot.follower_delta_est = None
            continue
        peers = _window_peers(publishes, publish)
        denominator = sum(snapshot_of[peer.id].views for peer in peers if peer.id in snapshot_of)
        if not denominator:
            snapshot.follower_delta_est = None
            continue
        delta = float(end.followers - start.followers)
        snapshot.follower_delta_est = round(delta * (snapshot.views / denominator), 4)
        settled += 1
    session.commit()
    return settled


def measure_once(session: Session, provider, username: str) -> dict:
    posts = snapshot_posts(session, provider, username)
    followers = snapshot_followers(session, provider, username)
    settled = settle_windows(session)
    return {"posts": posts, "followers": followers, "settled": settled}
