"""ORM 模型。只用方言中立类型：JSON / DateTime / String / Integer / Text。

时间统一以 UTC 写入；SQLite 读回是 naive，比较前用 pipeline.limits.as_utc 归一。
"""

from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .files import image_usable


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Item(Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32), default="search")
    source_url: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    author: Mapped[str] = mapped_column(String(128), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    media: Mapped[list] = mapped_column(JSON, default=list)
    # 采集时落盘的本地副本（/media/collected/<日期>/...）；空表示还没缓存
    media_local: Mapped[list] = mapped_column(JSON, default=list)
    query: Mapped[str] = mapped_column(String(200), default="")
    # 质量分析回填（便于列表排序/筛选）
    quality_total: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality_verdict: Mapped[str] = mapped_column(String(16), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(32), default="new")


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    body: Mapped[str] = mapped_column(Text, default="")
    image_prompt: Mapped[str] = mapped_column(Text, default="")
    image_path: Mapped[str] = mapped_column(String(512), default="")
    image_status: Mapped[str] = mapped_column(String(32), default="skipped")
    style: Mapped[str] = mapped_column(String(16), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    score: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[str] = mapped_column(Text, default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


    @property
    def image_usable(self) -> bool:
        """有 image_path 且文件真的在（口径见 core.files.image_usable）。

        注意：每行一次 Path.exists()，`limit=200` 就是 200 次 stat —— 本地单用户可忽略。
        """
        return image_usable(self)


class Publish(Base):
    __tablename__ = "publishes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    draft_id: Mapped[int] = mapped_column(ForeignKey("drafts.id"), index=True)
    tweet_url: Mapped[str] = mapped_column(String(512), default="")
    mode: Mapped[str] = mapped_column(String(16), default="dry_run")
    # live 发布后用 X oembed 核对是否真的可见；未确认可见的会置 False
    verified: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Distribution(Base):
    """把一条采集素材的图片分发到 X / QQ 频道（人工审核后才发）。

    (item_id, target) 唯一：一条素材对同一目标只允许一次分发，避免重复发图。
    媒体是本地文件路径（下载时按 SHA-256 去重），不是远端 URL。
    """

    __tablename__ = "distributions"
    __table_args__ = (
        UniqueConstraint("item_id", "target", name="uq_distribution_item_target"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    target: Mapped[str] = mapped_column(String(8), default="x")  # x | qq | xhs
    title: Mapped[str] = mapped_column(String(64), default="")
    caption: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list] = mapped_column(JSON, default=list)
    media: Mapped[list] = mapped_column(JSON, default=list)
    image_hashes: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(32), default="draft")
    mode: Mapped[str] = mapped_column(String(16), default="")
    # 入队时保存用户选择：images / caption / title；worker 消费后填充正文与本地图片
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    # 配额/间隔拒绝时，worker 把行退回 queued 并延迟到这里再试
    not_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    remote_url: Mapped[str] = mapped_column(String(512), default="")
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Engagement(Base):
    __tablename__ = "engagements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target: Mapped[str] = mapped_column(String(128), default="")
    post_url: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    body: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(16), default="dry_run")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EngageQueue(Base):
    """信息流候选队列：feed 打分结果落库，人工通过后才调用 reply。

    `url` 唯一：同一帖不会二次入队；`Engagement.post_url` 唯一是最后一道防重。
    状态：queued | sent | rejected | expired | failed。
    """

    __tablename__ = "engage_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tweet_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    url: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    author: Mapped[str] = mapped_column(String(128), default="")
    source: Mapped[str] = mapped_column(String(16), default="following")
    text: Mapped[str] = mapped_column(Text, default="")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    age_minutes: Mapped[int] = mapped_column(Integer, default=0)
    # 预生成回复（人工可改）与已有回复摘要（生成时避免重复观点）
    proposed_text: Mapped[str] = mapped_column(Text, default="")
    context: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    mode: Mapped[str] = mapped_column(String(16), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    engaged_id: Mapped[int | None] = mapped_column(ForeignKey("engagements.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class Audit(Base):
    __tablename__ = "audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    action: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Topic(Base):
    """聚合出来的话题（trending + 搜索结果归一化）。"""

    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    bucket: Mapped[str] = mapped_column(String(32), default="其他", index=True)
    source: Mapped[str] = mapped_column(String(16), default="trending")
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    volume: Mapped[int] = mapped_column(Integer, default=0)
    engagement_rate: Mapped[float] = mapped_column(Float, default=0.0)
    velocity: Mapped[float] = mapped_column(Float, default=0.0)
    novelty: Mapped[float] = mapped_column(Float, default=1.0)
    audience_fit: Mapped[float] = mapped_column(Float, default=0.5)
    risk: Mapped[int] = mapped_column(Integer, default=0)
    growth_score: Mapped[float] = mapped_column(Float, default=0.0)
    samples: Mapped[int] = mapped_column(Integer, default=0)
    confidence: Mapped[str] = mapped_column(String(8), default="low")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TopicCandidate(Base):
    """下一帖计划：为什么选它、赌的是什么。"""

    __tablename__ = "topic_candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    topic_id: Mapped[int] = mapped_column(ForeignKey("topics.id"), index=True)
    item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"), nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    reason: Mapped[str] = mapped_column(Text, default="")
    stance: Mapped[str] = mapped_column(String(32), default="")
    # low 置信度只能占一个「探索位」，用它标记
    explore_slot: Mapped[bool] = mapped_column(Boolean, default=False)
    planned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    status: Mapped[str] = mapped_column(String(16), default="planned")
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # force 重生成时旧候选置 superseded（保留不删，便于回看「为什么改计划」）
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MetricSnapshot(Base):
    """单帖在 1h/6h/24h 三个点位的指标。"""

    __tablename__ = "metric_snapshots"
    __table_args__ = (UniqueConstraint("publish_id", "at", name="uq_metric_publish_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    publish_id: Mapped[int] = mapped_column(ForeignKey("publishes.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    retweets: Mapped[int] = mapped_column(Integer, default=0)
    replies: Mapped[int] = mapped_column(Integer, default=0)
    followers_at: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 窗口估计：这条帖分摊到的粉丝净变化（不是因果，见 README）
    follower_delta_est: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="tweets")


class FollowerSnapshot(Base):
    """账号级粉丝数快照（每小时一条）。"""

    __tablename__ = "follower_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), unique=True, index=True)
    followers: Mapped[int] = mapped_column(Integer, default=0)


class StyleStat(Base):
    """按格式累计的涨粉效率（全量重算，覆盖写）。"""

    __tablename__ = "style_stats"

    style: Mapped[str] = mapped_column(String(16), primary_key=True)
    trials: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    impressions_sum: Mapped[float] = mapped_column(Float, default=0.0)
    engagement_sum: Mapped[float] = mapped_column(Float, default=0.0)
    follower_delta_sum: Mapped[float] = mapped_column(Float, default=0.0)
    follower_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BucketStat(Base):
    """按内容桶的 Beta 后验 + 历史累计。"""

    __tablename__ = "bucket_stats"

    bucket: Mapped[str] = mapped_column(String(32), primary_key=True)
    trials: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    impressions_sum: Mapped[float] = mapped_column(Float, default=0.0)
    engagement_sum: Mapped[float] = mapped_column(Float, default=0.0)
    follower_delta_sum: Mapped[float] = mapped_column(Float, default=0.0)
    follower_per_1k: Mapped[float] = mapped_column(Float, default=0.0)
    alpha: Mapped[float] = mapped_column(Float, default=1.0)
    beta: Mapped[float] = mapped_column(Float, default=1.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KeywordWatch(Base):
    """关键词监听：按间隔轮询 X 搜索，新素材落 items，状态落本表。

    不是 X 的流式订阅：opencli 每次调用都是一次真实搜索，`interval_minutes`
    决定两轮之间的最短间隔，失败也更新 `last_run_at`，避免坏配置把额度打光。
    """

    __tablename__ = "keyword_watches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    query: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    product: Mapped[str] = mapped_column(String(8), default="top")  # top | live
    min_faves: Mapped[int] = mapped_column(Integer, default=0)
    lang: Mapped[str] = mapped_column(String(8), default="")
    limit: Mapped[int] = mapped_column(Integer, default=20)
    exclude_replies: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_minutes: Mapped[int] = mapped_column(Integer, default=30)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str] = mapped_column(String(16), default="")
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_stored: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class QualityReportRow(Base):
    """一条素材的质量分析结果（item_id 唯一：一素材一报告，重算覆盖）。"""

    __tablename__ = "quality_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), unique=True, index=True)
    virality: Mapped[int] = mapped_column(Integer, default=0)
    heat: Mapped[int] = mapped_column(Integer, default=0)
    novelty: Mapped[int] = mapped_column(Integer, default=0)
    audience_fit: Mapped[int] = mapped_column(Integer, default=0)
    risk: Mapped[int] = mapped_column(Integer, default=0)
    total: Mapped[int] = mapped_column(Integer, default=0)
    verdict: Mapped[str] = mapped_column(String(16), default="skip")
    reason: Mapped[str] = mapped_column(Text, default="")
    angle: Mapped[str] = mapped_column(Text, default="")
    hook: Mapped[str] = mapped_column(Text, default="")
    analyzer: Mapped[str] = mapped_column(String(32), default="")
    model: Mapped[str] = mapped_column(String(128), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
