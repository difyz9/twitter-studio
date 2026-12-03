"""增长评分、Thompson 计划与学习落账。

口径要点（README「增长闭环」有完整说明）：
- X 没有单帖涨粉数据，「每千曝光涨粉」只能由账号级粉丝净变化按曝光占比分摊估计；
- 样本不足（<5）时该维度按 0 计入，并把 confidence 标 low；
- low 置信度的话题不允许出现在推荐榜前三（冷启动噪声不冒充结论）。
"""

from __future__ import annotations

import random
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.config import settings
from ..core.logging import get_logger
from ..core.models import (Audit, BucketStat, Draft, MetricSnapshot, Publish, Setting, StyleStat,
                           Topic, TopicCandidate)
from ..core.timeutil import local_day_end, local_day_start
from ..pipeline.limits import as_utc
from ..pipeline.styles import COMPOSE_STYLES, STYLES, infer_style
from ..pipeline.topics_rules import BUCKETS

log = get_logger("services.growth")

EXPLORE_RATE_KEY = "explore_rate"


class GrowthError(RuntimeError):
    """增长模块的可预期错误（路由映射 400/409）。"""


def confidence_of(samples: int) -> str:
    if samples >= 20:
        return "high"
    if samples >= 5:
        return "medium"
    return "low"


def _zscores(values: list[float]) -> list[float]:
    if not values:
        return []
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    std = variance ** 0.5
    if std == 0:
        return [0.0 for _ in values]
    return [(value - mean) / std for value in values]


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _bucket_map(session: Session) -> dict[str, BucketStat]:
    return {row.bucket: row for row in session.scalars(select(BucketStat)).all()}


def score_topics(session: Session) -> int:
    """重算所有话题的 growth_score / confidence，返回条数。"""
    topics = list(session.scalars(select(Topic)).all())
    if not topics:
        return 0
    buckets = _bucket_map(session)
    best_per_1k = max((row.follower_per_1k for row in buckets.values()), default=0.0)

    estimates: list[float] = []
    for topic in topics:
        stat = buckets.get(topic.bucket)
        usable = stat is not None and topic.samples >= 5
        estimates.append(max(0.0, stat.follower_per_1k) if usable else 0.0)

    z_est = _zscores(estimates)
    z_engage = _zscores([topic.engagement_rate for topic in topics])

    for topic, est, ze, zg in zip(topics, estimates, z_est, z_engage):
        stat = buckets.get(topic.bucket)
        fit = _clamp(stat.follower_per_1k / best_per_1k) if (stat and best_per_1k > 0) else 0.5
        topic.audience_fit = round(fit, 4)
        topic.confidence = confidence_of(topic.samples)
        if topic.risk >= 100:
            topic.growth_score = 0.0
            continue
        raw = (
            0.40 * ze
            + 0.25 * zg
            + 0.15 * _clamp(topic.velocity)
            + 0.20 * fit
        ) * (1 - topic.risk / 100)
        topic.growth_score = round(_clamp(raw, -1.0, 1.0) * 100, 2)
    session.commit()
    return len(topics)


def _bucket_posterior(stat: BucketStat | None) -> tuple[float, float]:
    trials = int(stat.trials or 0) if stat else 0
    wins = int(stat.wins or 0) if stat else 0
    return wins + 1.0, max(1.0, trials - wins + 1.0)


def explore_rate(session: Session) -> float:
    override = session.get(Setting, EXPLORE_RATE_KEY)
    if override is not None:
        try:
            return _clamp(float(override.value))
        except (TypeError, ValueError):
            pass
    return _clamp(float(settings.explore_rate))


def set_explore_rate(session: Session, value: float) -> float:
    rate = _clamp(float(value))
    row = session.get(Setting, EXPLORE_RATE_KEY)
    if row is None:
        session.add(Setting(key=EXPLORE_RATE_KEY, value=str(rate)))
    else:
        row.value = str(rate)
    session.commit()
    return rate


def _confident(topics: list[Topic]) -> list[Topic]:
    return [topic for topic in topics if topic.confidence in ("high", "medium") and topic.risk < 100]


def pick_topics(session: Session, n: int = 3, explore_rate_value: float | None = None,
                rng: random.Random | None = None) -> list[dict]:
    """唯一的选择函数：/api/growth/next 与 plan_next 共用。

    - 常规位只从 high/medium 里选，不足 n 条就给不足 n 条（绝不用 low 补位）；
    - low 只能占 1 个探索位（explore_slot=True），且 explore_rate==0 时不出现。
    """
    rng = rng or random.Random()
    rate = explore_rate(session) if explore_rate_value is None else _clamp(explore_rate_value)
    all_topics = list(session.scalars(select(Topic)).all())
    confident = _confident(all_topics)
    low = [topic for topic in all_topics if topic.confidence == "low" and topic.risk < 100]

    buckets = _bucket_map(session)
    by_bucket: dict[str, list[Topic]] = {}
    for topic in confident:
        by_bucket.setdefault(topic.bucket, []).append(topic)

    chosen: list[dict] = []
    remaining = dict(by_bucket)
    while len(chosen) < n and remaining:
        explore = rng.random() < rate
        if explore:
            under = [bucket for bucket in remaining
                     if (buckets[bucket].trials if bucket in buckets else 0) < 20]
            pool = under or list(remaining)
        else:
            pool = list(remaining)
        best_bucket, best_sample = None, -1.0
        for bucket in pool:
            alpha, beta = _bucket_posterior(buckets.get(bucket))
            sample = rng.betavariate(alpha, beta)
            if sample > best_sample:
                best_bucket, best_sample = bucket, sample
        if best_bucket is None:
            break
        top = max(remaining.pop(best_bucket), key=lambda row: (row.growth_score, row.id))
        chosen.append({"topic": top, "stance": "explore" if explore else "exploit",
                       "explore_slot": False})

    if len(chosen) < n and low and rate > 0:
        best_low = max(low, key=lambda row: (row.growth_score, row.id))
        chosen.append({"topic": best_low, "stance": "explore", "explore_slot": True})
    return chosen


def recommendable(session: Session, limit: int = 3, explore_rate_value: float | None = None,
                  rng: random.Random | None = None) -> list[Topic]:
    """推荐榜 = pick_topics 的话题部分（low 只会出现在探索位）。"""
    return [item["topic"] for item in pick_topics(session, n=limit,
                                                  explore_rate_value=explore_rate_value, rng=rng)]


def _reason(topic: Topic, stance: str, explore_slot: bool, session: Session) -> str:
    stat = _bucket_map(session).get(topic.bucket)
    trials = stat.trials if stat else 0
    if explore_slot:
        return (f"{topic.label or topic.key} 属「{topic.bucket}」桶，样本仅 {topic.samples}"
                f"（置信度 low），只作探索位：拿一条换信息，不当作结论")
    if stance == "explore":
        return (f"{topic.label or topic.key} 属「{topic.bucket}」桶，增长分 {topic.growth_score:.1f}"
                f"（置信度 {topic.confidence}，样本 {topic.samples}）；"
                f"探索：该桶只积累了 {trials} 次样本，先换信息")
    return (f"{topic.label or topic.key} 属「{topic.bucket}」桶，增长分 {topic.growth_score:.1f}"
            f"（置信度 {topic.confidence}，样本 {topic.samples}）；"
            f"利用：该桶后验胜率 {stat.wins if stat else 0}/{trials}，命中率最高")


def _today_candidates(session: Session, now: datetime | None = None) -> list[TopicCandidate]:
    """当天的计划（按本地时区日界），且只认 status='planned'。"""
    start = local_day_start(now)
    end = local_day_end(now)
    rows = session.scalars(
        select(TopicCandidate)
        .where(
            TopicCandidate.status == "planned",
            TopicCandidate.planned_at >= start,
            TopicCandidate.planned_at < end,
        )
        .order_by(TopicCandidate.id.asc())
    ).all()
    return list(rows)


def list_planned(session: Session, now: datetime | None = None) -> list[TopicCandidate]:
    """只读：当天已有的候选，不写库。"""
    return _today_candidates(session, now)


def plan_next(session: Session, n: int = 3, explore_rate_value: float | None = None,
              rng: random.Random | None = None, force: bool = False,
              now: datetime | None = None) -> list[TopicCandidate]:
    """生成当天计划；同一天重复调用幂等（除非 force）。"""
    moment = now or datetime.now(timezone.utc)
    existing = _today_candidates(session, moment)
    if existing and not force:
        return existing
    if force:
        # 替换而不是追加：旧一代置 superseded（保留行，便于回看改计划的原因）
        for row in existing:
            row.status = "superseded"
            row.superseded_at = moment
        session.commit()

    picks = pick_topics(session, n=n, explore_rate_value=explore_rate_value, rng=rng)
    written: list[TopicCandidate] = []
    for pick in picks:
        topic = pick["topic"]
        from ..core.models import Item

        item = session.scalar(
            select(Item).where(Item.body.ilike(f"%{topic.key}%")).order_by(Item.id.desc())
        )
        candidate = TopicCandidate(
            topic_id=topic.id,
            item_id=item.id if item else None,
            score=float(topic.growth_score),
            reason=_reason(topic, pick["stance"], pick["explore_slot"], session),
            stance=pick["stance"],
            explore_slot=bool(pick["explore_slot"]),
            planned_at=moment,
            status="planned",
        )
        session.add(candidate)
        written.append(candidate)
    session.commit()
    for candidate in written:
        session.refresh(candidate)
    return written


def mark_used(session: Session, item_id: int, now: datetime | None = None) -> int:
    """出稿成功后把指向该素材的 planned 候选标成 used。"""
    rows = session.scalars(
        select(TopicCandidate).where(
            TopicCandidate.item_id == item_id, TopicCandidate.status == "planned"
        )
    ).all()
    moment = now or datetime.now(timezone.utc)
    for row in rows:
        row.status = "used"
        row.used_at = moment
    if rows:
        session.commit()
    return len(rows)


def summary(session: Session) -> dict:
    buckets = _bucket_map(session)
    rows = []
    for bucket in BUCKETS:
        stat = buckets.get(bucket)
        trials = stat.trials if stat else 0
        rows.append({
            "bucket": bucket,
            "trials": trials,
            "wins": stat.wins if stat else 0,
            "follower_per_1k": round(stat.follower_per_1k, 4) if stat else 0.0,
            "confidence": confidence_of(trials),
            "explore_rate": explore_rate(session),
        })
    last = session.scalar(select(func.max(Audit.created_at)).where(Audit.action == "growth.learn"))
    return {"buckets": rows, "last_learn_at": last.isoformat() if last else None,
            "explore_rate": explore_rate(session)}


def style_summary(session: Session) -> dict:
    """格式权重：只展示常规出稿格式 + progress，推荐用探索率 0 的 argmax。"""
    stats = {row.style: row for row in session.scalars(select(StyleStat))}
    rows = []
    for style in (*COMPOSE_STYLES, "progress"):
        stat = stats.get(style)
        trials = int(stat.trials or 0) if stat else 0
        rows.append({
            "style": style,
            "trials": trials,
            "wins": int(stat.wins or 0) if stat else 0,
            "follower_per_1k": round(float(stat.follower_per_1k or 0.0), 4) if stat else 0.0,
            "confidence": confidence_of(trials),
        })
    return {"styles": rows, "recommended": pick_style(session, explore_rate_value=0.0)}


def pick_style(session: Session, rng: random.Random | None = None,
               explore_rate_value: float | None = None) -> str:
    """给下一条常规草稿选格式：按 explore_rate 探索，否则选每千曝光涨粉最高的。"""
    rng = rng or random.Random()
    rate = explore_rate(session) if explore_rate_value is None else _clamp(explore_rate_value)
    stats = {row.style: row for row in session.scalars(select(StyleStat))}
    if rate > 0 and rng.random() < rate:
        return rng.choice(list(COMPOSE_STYLES))
    best_style = ""
    best_key: tuple[float, int, int] | None = None
    for style in COMPOSE_STYLES:
        stat = stats.get(style)
        if stat is None or int(stat.trials or 0) == 0:
            continue
        key = (float(stat.follower_per_1k or 0.0), int(stat.wins or 0), -int(stat.trials or 0))
        if best_key is None or key > best_key:
            best_key, best_style = key, style
    return best_style or "choice"


def _publish_bucket(session: Session, publish: Publish) -> str:
    from ..pipeline.topics_rules import bucket_for

    draft = session.get(Draft, publish.draft_id)
    return bucket_for(draft.body if draft else "")


def learn(session: Session, now: datetime | None = None) -> dict:
    """全量重算 bucket_stats（覆盖写，不累加），所以每天跑几次结果都一样。

    wins 定义固定为 follower_delta_est > 0；delta 为 None（缺粉丝快照）的帖
    既不进 trials 也不进 wins —— 否则 0 会把胜率往下拖。
    """
    moment = now or datetime.now(timezone.utc)
    published = list(session.scalars(select(Publish).where(Publish.mode == "live")).all())

    latest: dict[int, MetricSnapshot] = {}
    for snapshot in session.scalars(select(MetricSnapshot).order_by(MetricSnapshot.at)).all():
        latest[snapshot.publish_id] = snapshot

    totals: dict[str, dict[str, float]] = {}
    for publish in published:
        snapshot = latest.get(publish.id)
        if snapshot is None or snapshot.follower_delta_est is None:
            continue
        bucket = _publish_bucket(session, publish)
        entry = totals.setdefault(bucket, {"trials": 0, "wins": 0, "impressions": 0.0,
                                           "engagement": 0.0, "delta": 0.0})
        entry["trials"] += 1
        entry["impressions"] += float(snapshot.views)
        entry["engagement"] += snapshot.likes + snapshot.retweets + snapshot.replies
        entry["delta"] += float(snapshot.follower_delta_est)
        if snapshot.follower_delta_est > 0:
            entry["wins"] += 1

    existing = {row.bucket: row for row in session.scalars(select(BucketStat)).all()}
    changed: list[dict] = []
    for bucket, entry in totals.items():
        stat = existing.get(bucket) or BucketStat(
            bucket=bucket, trials=0, wins=0, impressions_sum=0.0, engagement_sum=0.0,
            follower_delta_sum=0.0, follower_per_1k=0.0, alpha=1.0, beta=1.0,
        )
        before = {"trials": int(stat.trials or 0), "wins": int(stat.wins or 0),
                  "follower_per_1k": round(float(stat.follower_per_1k or 0.0), 4)}
        stat.trials = int(entry["trials"])
        stat.wins = int(entry["wins"])
        stat.impressions_sum = float(entry["impressions"])
        stat.engagement_sum = float(entry["engagement"])
        stat.follower_delta_sum = float(entry["delta"])
        stat.follower_per_1k = (
            stat.follower_delta_sum / (stat.impressions_sum / 1000)
            if stat.impressions_sum else 0.0
        )
        stat.alpha = float(stat.wins) + 1.0
        stat.beta = max(1.0, float(stat.trials - stat.wins) + 1.0)
        stat.updated_at = moment
        session.add(stat)
        session.add(Audit(action="growth.learn", payload={
            "bucket": bucket, "before": before,
            "after": {"trials": stat.trials, "wins": stat.wins,
                      "follower_per_1k": round(stat.follower_per_1k, 4)},
            "samples": stat.trials,
        }))
        changed.append({"bucket": bucket, "trials": stat.trials, "wins": stat.wins})

    # 没有数据的桶归零（覆盖写，避免旧的虚高值留着）
    for bucket, stat in existing.items():
        if bucket in totals:
            continue
        if int(stat.trials or 0) == 0 and float(stat.follower_delta_sum or 0.0) == 0.0:
            continue
        session.add(Audit(action="growth.learn", payload={
            "bucket": bucket,
            "before": {"trials": int(stat.trials or 0), "wins": int(stat.wins or 0),
                       "follower_per_1k": round(float(stat.follower_per_1k or 0.0), 4)},
            "after": {"trials": 0, "wins": 0, "follower_per_1k": 0.0},
            "samples": 0,
        }))
        stat.trials = 0
        stat.wins = 0
        stat.impressions_sum = 0.0
        stat.engagement_sum = 0.0
        stat.follower_delta_sum = 0.0
        stat.follower_per_1k = 0.0
        stat.alpha = 1.0
        stat.beta = 1.0
        stat.updated_at = moment
        session.add(stat)

    style_totals: dict[str, dict[str, float]] = {}
    for publish in published:
        snapshot = latest.get(publish.id)
        if snapshot is None or snapshot.follower_delta_est is None:
            continue
        draft = session.get(Draft, publish.draft_id)
        style = (draft.style or infer_style(draft.body)) if draft else "other"
        entry = style_totals.setdefault(style, {"trials": 0, "wins": 0, "impressions": 0.0,
                                                "engagement": 0.0, "delta": 0.0})
        entry["trials"] += 1
        entry["impressions"] += float(snapshot.views)
        entry["engagement"] += snapshot.likes + snapshot.retweets + snapshot.replies
        entry["delta"] += float(snapshot.follower_delta_est)
        if snapshot.follower_delta_est > 0:
            entry["wins"] += 1

    existing_styles = {row.style: row for row in session.scalars(select(StyleStat)).all()}
    style_snapshot: dict[str, dict] = {}
    for style in STYLES:
        entry = style_totals.get(style)
        stat = existing_styles.get(style) or StyleStat(style=style)
        stat.trials = int(entry["trials"]) if entry else 0
        stat.wins = int(entry["wins"]) if entry else 0
        stat.impressions_sum = float(entry["impressions"]) if entry else 0.0
        stat.engagement_sum = float(entry["engagement"]) if entry else 0.0
        stat.follower_delta_sum = float(entry["delta"]) if entry else 0.0
        stat.follower_per_1k = (
            stat.follower_delta_sum / (stat.impressions_sum / 1000)
            if stat.impressions_sum else 0.0
        )
        stat.updated_at = moment
        session.add(stat)
        style_snapshot[style] = {
            "trials": stat.trials,
            "wins": stat.wins,
            "follower_per_1k": round(stat.follower_per_1k, 4),
        }
    session.add(Audit(action="growth.learn_style", payload={"styles": style_snapshot}))

    session.commit()
    score_topics(session)
    return {"skipped": False, "date": moment.strftime("%Y-%m-%d"), "buckets": changed}


def bucket_for_publish(session: Session, publish: Publish) -> str:
    return _publish_bucket(session, publish)


__all__ = [
    "confidence_of", "score_topics", "recommendable", "pick_topics", "plan_next",
    "list_planned", "mark_used", "summary", "style_summary", "pick_style",
    "explore_rate", "set_explore_rate", "learn", "GrowthError", "as_utc",
]


def performance(session: Session, limit: int = 20) -> list[dict]:
    """最近 live 帖的最新一次测量（曝光/互动/估算涨粉 + 置信度）。"""
    publishes = list(
        session.scalars(
            select(Publish).where(Publish.mode == "live").order_by(Publish.id.desc()).limit(limit)
        ).all()
    )
    rows: list[dict] = []
    for publish in publishes:
        snapshot = session.scalar(
            select(MetricSnapshot).where(MetricSnapshot.publish_id == publish.id)
            .order_by(MetricSnapshot.at.desc())
        )
        if snapshot is None:
            continue
        count = int(session.scalar(
            select(func.count()).select_from(MetricSnapshot)
            .where(MetricSnapshot.publish_id == publish.id)
        ) or 0)
        rows.append({
            "publish_id": publish.id,
            "tweet_url": publish.tweet_url,
            "mode": publish.mode,
            "views": snapshot.views,
            "engagement": snapshot.likes + snapshot.retweets + snapshot.replies,
            "follower_delta_est": snapshot.follower_delta_est,
            "samples": count,
            "confidence": confidence_of(count),
            "measured_at": snapshot.at,
        })
    return rows
