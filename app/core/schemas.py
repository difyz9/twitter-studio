"""所有请求/响应模型。字段名是 API 契约的一部分，不要随手改名。"""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer


class HealthOut(BaseModel):
    status: str
    version: str
    dry_run: bool
    database: str
    scheduler: bool
    opencli_profile_set: bool
    publish_username: str
    live_publishing: bool


class CapsOut(BaseModel):
    daily_limit: int
    min_gap_minutes: int
    active_hours: str
    engage_max_per_day: int
    engage_min_gap_minutes: int
    engage_max_per_target_per_day: int
    engage_target_window_minutes: int


class StatusOut(BaseModel):
    items: int
    drafts_pending: int
    approved: int
    approved_no_image: int
    topics: int
    planned: int
    quality_reports: int
    quality_publish: int
    published_today: int
    dry_run_today: int
    engaged_today: int
    caps: CapsOut


class BrowseSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=10, ge=1, le=20)


class BrowseUsersIn(BaseModel):
    users: list[str] = Field(min_length=1, max_length=20)
    limit: int = Field(default=10, ge=1, le=20)


class ItemOut(BaseModel):
    id: int
    source: str
    url: str
    author: str
    text: str
    created_at: datetime | None = None
    metrics: dict = Field(default_factory=dict)
    media: list[str] = Field(default_factory=list)
    media_local: list[str] = Field(default_factory=list)
    status: str = "new"
    first_seen_at: datetime | None = None
    published_at: datetime | None = None
    query: str = ""
    draft_id: int | None = None
    quality_total: float | None = None
    quality_verdict: str = ""
    # target -> status：x / qq / xhs；任意状态都算已占用，避免二次发布
    distributions: dict[str, str] = Field(default_factory=dict)


class ItemListOut(BaseModel):
    total: int
    items: list[ItemOut]


class DraftMini(BaseModel):
    id: int
    status: str
    body: str
    score: float


class ItemDetailOut(ItemOut):
    drafts: list[DraftMini] = Field(default_factory=list)


class ItemStatsOut(BaseModel):
    total: int
    today: int
    last_7d: int
    by_source: dict[str, int] = Field(default_factory=dict)
    by_status: dict[str, int] = Field(default_factory=dict)


class JobRunOut(BaseModel):
    job: str
    ok: bool
    stored: int = 0
    skipped: int = 0
    elapsed_ms: int


class BrowseOut(BaseModel):
    stored: int
    skipped: int
    items: list[ItemOut]


class WatchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    product: Literal["top", "live"] = "top"
    min_faves: int = Field(default=0, ge=0, le=100_000)
    lang: str = Field(default="", max_length=8)
    limit: int = Field(default=20, ge=1, le=50)
    exclude_replies: bool = True
    interval_minutes: int = Field(default=30, ge=5, le=1440)
    enabled: bool = True


class WatchPatch(BaseModel):
    query: str | None = Field(default=None, min_length=1, max_length=200)
    product: Literal["top", "live"] | None = None
    min_faves: int | None = Field(default=None, ge=0, le=100_000)
    lang: str | None = Field(default=None, max_length=8)
    limit: int | None = Field(default=None, ge=1, le=50)
    exclude_replies: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=5, le=1440)
    enabled: bool | None = None


class WatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    query: str
    product: str
    min_faves: int
    lang: str
    limit: int
    exclude_replies: bool
    interval_minutes: int
    enabled: bool
    last_run_at: datetime | None = None
    last_status: str = ""
    last_error: str = ""
    last_stored: int = 0
    created_at: datetime

    @field_serializer("last_run_at", "created_at")
    def _utc(self, value: datetime | None) -> str | None:
        """SQLite 读回是 naive UTC；补上 Z，否则浏览器按本地时区解析会差 8 小时。"""
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class WatchListOut(BaseModel):
    total: int
    items: list[WatchOut]


class WatchRunOut(BaseModel):
    watch_id: int
    stored: int
    skipped: int


class DistributionIn(BaseModel):
    target: Literal["x", "qq", "xhs"]
    caption: str | None = Field(default=None, max_length=1000)
    title: str | None = Field(default=None, max_length=64)
    # 只发选中/选中的图片（item.media 里的 URL）；不传 = 全部可发布图片
    images: list[str] | None = Field(default=None, max_length=18)
    # 生成文案后立即审核并发布；默认 False（只落 draft）
    publish_now: bool = False


class DistributionPatch(BaseModel):
    caption: str | None = Field(default=None, min_length=1, max_length=1000)
    title: str | None = Field(default=None, max_length=64)
    tags: list[str] | None = Field(default=None, max_length=10)


class DistributionPublishIn(BaseModel):
    force: bool = False


class DistributionOut(BaseModel):
    id: int
    item_id: int
    target: str
    title: str = ""
    caption: str
    tags: list[str] = Field(default_factory=list)
    media_urls: list[str] = Field(default_factory=list)
    status: str
    mode: str = ""
    remote_url: str = ""
    verified: bool = False
    error: str = ""
    item_author: str = ""
    item_url: str = ""
    created_at: datetime
    published_at: datetime | None = None

    @field_serializer("created_at", "published_at")
    def _utc(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class DistributionListOut(BaseModel):
    total: int
    items: list[DistributionOut]


class DistributionConfigOut(BaseModel):
    allow_source_media: bool
    qq_configured: bool
    qq_hint: str
    x_live: bool
    xhs_available: bool = False
    xhs_hint: str = ""
    xhs_url: str = ""


class XhsQrOut(BaseModel):
    logged_in: bool
    image: str = ""
    message: str = ""


class DraftIn(BaseModel):
    item_id: int
    style: str | None = Field(default=None, max_length=16)


class DraftOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: int
    body: str
    image_prompt: str
    image_path: str
    image_status: str
    style: str = ""
    model: str
    score: float
    summary: str
    reason: str
    status: str
    error: str
    created_at: datetime
    image_usable: bool = True


class DraftListOut(BaseModel):
    total: int
    items: list[DraftOut]


class PublishOut(BaseModel):
    id: int
    draft_id: int
    tweet_url: str
    mode: str
    verified: bool | None = None
    pending: bool = False
    created_at: datetime


class PublishListOut(BaseModel):
    total: int
    items: list[PublishOut]


class PublishRequest(BaseModel):
    force: bool = False


class CandidateOut(BaseModel):
    candidate_id: str
    kind: str
    author: str
    url: str
    text: str


class ReplyIn(BaseModel):
    candidate_id: str
    text: str | None = None


class EngageOut(BaseModel):
    id: int
    target: str
    post_url: str
    body: str
    mode: str
    created_at: datetime


class EngagementListOut(BaseModel):
    total: int
    items: list[EngageOut]


class FeedCandidateOut(BaseModel):
    tweet_id: str
    source: str
    author: str
    url: str
    text: str
    created_at: datetime | None = None
    age_minutes: int
    metrics: dict = Field(default_factory=dict)
    score: float
    reason: str


class FeedOut(BaseModel):
    generated_at: datetime
    sources: list[str] = Field(default_factory=list)
    fetched: int = 0
    kept: int = 0
    min_score: float = 0.0
    skipped: dict[str, int] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)
    candidates: list[FeedCandidateOut] = Field(default_factory=list)


class EngageQueueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tweet_id: str
    url: str
    author: str
    source: str
    text: str
    score: float
    reason: str
    age_minutes: int
    metrics: dict = Field(default_factory=dict)
    context: list[str] = Field(default_factory=list)
    proposed_text: str = ""
    status: str
    mode: str = ""
    error: str = ""
    engaged_id: int | None = None
    created_at: datetime
    decided_at: datetime | None = None

    @field_serializer("created_at", "decided_at")
    def _utc(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class EngageQueueListOut(BaseModel):
    total: int
    items: list[EngageQueueOut] = Field(default_factory=list)


class QueueSyncIn(BaseModel):
    limit: int = Field(default=10, ge=1, le=50)
    enrich: int = Field(default=2, ge=0, le=5)


class QueueSyncOut(BaseModel):
    fetched: int = 0
    kept: int = 0
    queued: int = 0
    expired: int = 0
    enriched: int = 0
    errors: dict[str, str] = Field(default_factory=dict)


class QueueApproveIn(BaseModel):
    text: str | None = Field(default=None, max_length=500)


class QualityReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_id: int
    virality: int
    heat: int
    novelty: int
    audience_fit: int
    risk: int
    total: int
    verdict: str
    reason: str
    angle: str
    hook: str
    analyzer: str
    model: str
    error: str
    created_at: datetime


class QualityReportListOut(BaseModel):
    total: int
    items: list[QualityReportOut]


class QualityAnalyzeIn(BaseModel):
    limit: int = Field(default=10, ge=1, le=50)
    force: bool = False


class QualityAnalyzeOut(BaseModel):
    aborted: bool = False
    reason: str = ""
    analyzed: int
    publish: int
    maybe: int
    skip: int
    failed: int


class RefineIn(BaseModel):
    force: bool = False


class TopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    key: str
    label: str
    bucket: str
    source: str
    volume: int
    engagement_rate: float
    velocity: float
    novelty: float
    audience_fit: float
    risk: int
    growth_score: float
    samples: int
    confidence: str
    last_seen_at: datetime


class TopicListOut(BaseModel):
    total: int
    items: list[TopicOut]


class TopicRefreshIn(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class TopicRefreshOut(BaseModel):
    topics: int
    new: int
    updated: int


class GrowthCandidateOut(BaseModel):
    topic: str
    bucket: str
    score: float
    confidence: str
    reason: str
    stance: str
    explore_slot: bool = False


class GrowthNextOut(BaseModel):
    candidates: list[GrowthCandidateOut]
    planned: bool = False
    hint: str | None = None


class GrowthPlanIn(BaseModel):
    n: int = Field(default=3, ge=1, le=10)
    force: bool = False


class BucketStatOut(BaseModel):
    bucket: str
    trials: int
    wins: int
    follower_per_1k: float
    confidence: str
    explore_rate: float


class GrowthSummaryOut(BaseModel):
    buckets: list[BucketStatOut]
    last_learn_at: datetime | None = None
    explore_rate: float


class StyleStatOut(BaseModel):
    style: str
    trials: int
    wins: int
    follower_per_1k: float
    confidence: str


class StyleSummaryOut(BaseModel):
    styles: list[StyleStatOut]
    recommended: str


class GrowthPerformanceOut(BaseModel):
    publish_id: int
    tweet_url: str
    mode: str
    views: int
    engagement: int
    follower_delta_est: float | None = None
    samples: int
    confidence: str
    measured_at: datetime | None = None


class WeightsIn(BaseModel):
    explore_rate: float = Field(ge=0, le=1)


class WeightsOut(BaseModel):
    explore_rate: float


class SettingsOut(CapsOut):
    dry_run: bool
    publish_username: str
    llm_configured: bool
    image_configured: bool
    auto_approve: bool
    auto_approve_min_score: float


class SettingsIn(BaseModel):
    daily_limit: int | None = Field(default=None, ge=1, le=20)
    min_gap_minutes: int | None = Field(default=None, ge=0, le=1440)
    active_hours: str | None = Field(default=None, max_length=16)
    engage_max_per_day: int | None = Field(default=None, ge=0, le=20)
    engage_min_gap_minutes: int | None = Field(default=None, ge=0, le=1440)
    engage_max_per_target_per_day: int | None = Field(default=None, ge=0, le=10)
    engage_target_window_minutes: int | None = Field(default=None, ge=5, le=1440)


class JobOut(BaseModel):
    id: str
    name: str
    next_run_time: datetime | None = None


class JobsOut(BaseModel):
    enabled: bool
    jobs: list[JobOut]


class DailyReportStatsOut(BaseModel):
    date: str
    day_number: int
    posts: int
    measured_posts: int = 0
    views: int
    prev_views: int = 0
    likes: int = 0
    retweets: int = 0
    replies: int = 0
    engagement_rate: float = 0.0
    followers_start: int | None = None
    followers_end: int | None = None
    follower_delta: int | None = None
    delta_source: str = "none"
    measured: bool = False


class DailyReportOut(BaseModel):
    draft_id: int
    stats: DailyReportStatsOut


class DailyReportIn(BaseModel):
    date: str | None = Field(default=None, max_length=10)
    force: bool = False
