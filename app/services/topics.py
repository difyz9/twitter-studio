"""话题发现：trending + 关键词搜索 → topics 表（只读 X）。"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.logging import get_logger
from ..core.models import Draft, Topic
from ..pipeline import safety, text as text_utils
from ..pipeline.topics_rules import bucket_for

log = get_logger("services.topics")

# 保留中文、日文假名与英文数字；其余标点一律压成空格
_KEEP = re.compile(r"[^0-9a-z\u3040-\u30ff\u4e00-\u9fff\s]+")
_SPACES = re.compile(r"\s+")

# 政治敏感词：命中直接判风险 100（不复用 LLM，避免每条都花钱）
_POLITICAL = ("选举", "游行", "抗议", "政治", "领导人", "体制", "示威", "六四", "台独", "港独")


def normalize_key(label: str) -> str:
    """小写、去 #、去标点、中文保留、英文压空格。"""
    raw = str(label or "").lower().replace("#", " ")
    raw = _KEEP.sub(" ", raw)
    return _SPACES.sub(" ", raw).strip()


def risk_of(label: str, sample_text: str = "") -> int:
    ok, _ = safety.review_text(label)
    if not ok:
        return 100
    haystack = f"{label} {sample_text}"
    if any(word in haystack for word in _POLITICAL):
        return 100
    return 0


def _three_grams(value: str) -> set[str]:
    cleaned = text_utils.normalize_text(value)
    return {cleaned[index : index + 3] for index in range(max(0, len(cleaned) - 2))}


def _recent_history(session: Session, days: int = 30) -> list[set[str]]:
    """近 N 天草稿正文的 3-gram 集合，用于同质判断。"""
    from ..pipeline.limits import as_utc

    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
    grams: list[set[str]] = []
    for body, created_at in session.execute(
        select(Draft.body, Draft.created_at).order_by(Draft.id.desc()).limit(300)
    ):
        if as_utc(created_at).timestamp() < cutoff:
            continue
        value = _three_grams(body or "")
        if value:
            grams.append(value)
    return grams


def novelty_of(label: str, history: list[set[str]]) -> float:
    grams = _three_grams(label)
    if not grams or not history:
        return 1.0
    worst = 0.0
    for other in history:
        union = grams | other
        if not union:
            continue
        worst = max(worst, len(grams & other) / len(union))
    return 0.2 if worst >= 0.6 else 1.0


def _upsert(session: Session, *, key: str, label: str, source: str, bucket: str,
            volume: int, engagement_rate: float, velocity: float, samples: int,
            risk: int, novelty: float, audience_fit: float) -> tuple[Topic, bool]:
    topic = session.scalar(select(Topic).where(Topic.key == key))
    now = datetime.now(timezone.utc)
    created = topic is None
    if topic is None:
        topic = Topic(key=key, label=label, bucket=bucket, source=source,
                      first_seen_at=now, last_seen_at=now, volume=volume,
                      engagement_rate=engagement_rate, velocity=velocity,
                      novelty=novelty, risk=risk, audience_fit=audience_fit,
                      samples=samples, updated_at=now)
        session.add(topic)
    else:
        topic.label = label or topic.label
        topic.last_seen_at = now
        topic.volume = volume
        topic.engagement_rate = engagement_rate
        topic.velocity = velocity
        topic.risk = risk
        topic.novelty = novelty
        topic.samples = samples
        topic.bucket = bucket
        topic.audience_fit = audience_fit
        topic.updated_at = now
    session.commit()
    session.refresh(topic)
    return topic, created


def refresh_from_trending(session: Session, provider, limit: int = 20) -> dict:
    """trending 归一化：rank → velocity 初始代理，category → bucket 提示。"""
    rows = provider.trending(limit=limit) or []
    history = _recent_history(session)
    verdict = {"topics": 0, "new": 0, "updated": 0}
    for row in rows:
        label = str(row.get("topic") or row.get("name") or "").strip()
        key = normalize_key(label)
        if not key:
            continue
        rank = int(row.get("rank") or 0) or len(rows)
        velocity = max(0.0, 1.0 - (rank - 1) / max(len(rows), 1))
        bucket = bucket_for(label, str(row.get("category") or ""))
        risk = risk_of(label)
        topic, created = _upsert(
            session, key=key, label=label, source="trending", bucket=bucket,
            volume=int(row.get("volume") or 0) or len(rows) - rank + 1,
            engagement_rate=0.0, velocity=round(velocity, 4), samples=0,
            risk=risk, novelty=novelty_of(label, history), audience_fit=0.5,
        )
        verdict["topics"] += 1
        verdict["new" if created else "updated"] += 1
        if topic.risk >= 100:
            topic.growth_score = 0.0
            session.commit()
    from .growth import score_topics

    score_topics(session)
    return verdict


def refresh_from_search(session: Session, provider, keywords: list[str], per_keyword: int = 10) -> dict:
    """按关键词搜样本，聚合出 volume / engagement_rate / velocity。"""
    history = _recent_history(session)
    verdict = {"topics": 0, "new": 0, "updated": 0}
    for keyword in keywords:
        rows = provider.search(keyword, per_keyword) or []
        if not rows:
            continue
        metrics: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            metrics[keyword].append(row)
        engagement_sum = 0.0
        for row in rows:
            views = float((row.get("metrics") or {}).get("views") or row.get("views") or 0)
            likes = float((row.get("metrics") or {}).get("likes") or row.get("likes") or 0)
            replies = float((row.get("metrics") or {}).get("replies") or row.get("replies") or 0)
            retweets = float((row.get("metrics") or {}).get("retweets") or row.get("retweets") or 0)
            engagement_sum += (likes + replies + retweets) / views if views else 0.0
        key = normalize_key(keyword)
        previous = session.scalar(select(Topic).where(Topic.key == key))
        prior_volume = previous.volume if previous else 0
        volume = len(rows)
        velocity = 0.5 if not prior_volume else max(0.0, min(1.0, (volume - prior_volume) / max(prior_volume, 1) + 0.5))
        bucket = bucket_for(keyword)
        topic, created = _upsert(
            session, key=key, label=keyword, source="search", bucket=bucket,
            volume=volume, engagement_rate=round(engagement_sum / max(len(rows), 1), 4),
            velocity=round(velocity, 4), samples=len(rows),
            risk=risk_of(keyword), novelty=novelty_of(keyword, history), audience_fit=0.5,
        )
        verdict["topics"] += 1
        verdict["new" if created else "updated"] += 1
        if topic.risk >= 100:
            topic.growth_score = 0.0
            session.commit()
    from .growth import score_topics

    score_topics(session)
    return verdict


def list_topics(session: Session, bucket: str | None = None, min_score: float | None = None,
                limit: int = 50, offset: int = 0) -> tuple[int, list[Topic]]:
    from sqlalchemy import func

    conditions = []
    if bucket:
        conditions.append(Topic.bucket == bucket)
    if min_score is not None:
        conditions.append(Topic.growth_score >= min_score)
    total = int(session.scalar(select(func.count()).select_from(Topic).where(*conditions)) or 0)
    rows = list(
        session.scalars(
            select(Topic).where(*conditions)
            .order_by(Topic.growth_score.desc(), Topic.id.desc())
            .offset(offset).limit(limit)
        )
    )
    return total, rows


def search_keywords() -> list[str]:
    from ..core.config import PROJECT_ROOT

    path = PROJECT_ROOT / "configs" / "search-keywords.txt"
    if not path.exists():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")]


__all__ = [
    "normalize_key", "risk_of", "novelty_of", "refresh_from_trending",
    "refresh_from_search", "list_topics", "search_keywords",
]
