"""统一配置：STUDIO_ 前缀，兼容 twitter-agent-workflow 已有的上限变量名。

真实发布需要同时满足 `STUDIO_DRY_RUN=0` 且 `TWITTER_PUBLISH_USERNAME` 非空，
见 `Settings.live_publishing`；任何单个开关都不能单独打开真实发布。
"""

from pathlib import Path
from typing import Annotated

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 前端 dev 服务器（3000）的默认放行来源；STUDIO_WEB_ORIGINS 留空时回落到这里。
DEFAULT_WEB_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="STUDIO_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "twitter-studio"
    version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8799
    dry_run: bool = True
    database_url: str = ""
    data_dir: Path = PROJECT_ROOT / "data"
    scheduler: bool = False
    log_level: str = "INFO"
    # 前端开发服务器（next dev，3000 端口）跨端口调用本 API 时放行；
    # 生产由 FastAPI 直接托管 frontend/out，同源，用不到 CORS。
    web_origins: Annotated[list[str], NoDecode] = list(DEFAULT_WEB_ORIGINS)

    @field_validator("web_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """环境变量是逗号分隔的字符串；空串回落到默认值，不是「留空即关闭 CORS」。"""
        if isinstance(value, str):
            parsed = [item.strip() for item in value.split(",") if item.strip()]
            return parsed or list(DEFAULT_WEB_ORIGINS)
        return value

    # ── opencli：全项目唯一出口 ────────────────────────────────
    opencli_bin: str = "opencli"
    opencli_profile: str = Field(
        default="",
        validation_alias=AliasChoices("STUDIO_OPENCLI_PROFILE", "TWITTER_OPENCLI_PROFILE"),
    )
    opencli_read_timeout: float = 120.0
    opencli_write_timeout: float = 300.0

    # ── DeepSeek（OpenAI 兼容）──────────────────────────────────
    deepseek_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("STUDIO_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY"),
    )
    deepseek_base_url: str = Field(
        default="https://api.deepseek.com/v1",
        validation_alias=AliasChoices("STUDIO_DEEPSEEK_BASE_URL", "DEEPSEEK_BASE_URL"),
    )
    deepseek_model: str = Field(
        default="deepseek-chat",
        validation_alias=AliasChoices("STUDIO_DEEPSEEK_MODEL", "DEEPSEEK_MODEL"),
    )
    llm_timeout: float = 120.0

    # ── KIE 配图 ───────────────────────────────────────────────
    kie_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("STUDIO_KIE_API_KEY", "KIE_API_KEY"),
    )
    kie_base_url: str = Field(
        default="https://api.kie.ai",
        validation_alias=AliasChoices("STUDIO_KIE_BASE_URL", "KIE_BASE_URL"),
    )
    kie_image_model: str = Field(
        default="gpt-image-2-text-to-image",
        validation_alias=AliasChoices("STUDIO_KIE_IMAGE_MODEL", "KIE_IMAGE_MODEL"),
    )
    kie_poll_interval: float = 3.0
    kie_task_timeout: float = 300.0
    media_dir: Path = PROJECT_ROOT / "media"
    # 采集时把 pbs.twimg.com 图片落盘到 media/collected/<日期>/；失败不影响入库
    cache_media: bool = True

    # ── 发布上限（沿用 taw 的语义与变量名）────────────────────
    publish_username: str = Field(
        default="",
        validation_alias=AliasChoices("STUDIO_TWITTER_PUBLISH_USERNAME", "TWITTER_PUBLISH_USERNAME"),
    )
    daily_limit: int = Field(
        default=20,
        validation_alias=AliasChoices("STUDIO_TWITTER_DAILY_LIMIT", "TWITTER_DAILY_LIMIT"),
    )
    min_gap_minutes: int = Field(
        default=72,
        validation_alias=AliasChoices("STUDIO_TWITTER_MIN_GAP_MINUTES", "TWITTER_MIN_GAP_MINUTES"),
    )
    active_hours: str = Field(
        default="7-23",
        validation_alias=AliasChoices("STUDIO_TWITTER_ACTIVE_HOURS", "TWITTER_ACTIVE_HOURS"),
    )
    # 自动运营：草稿出库后按分数自动过审（默认关，先保留人工审核）
    auto_approve: bool = False
    # 每日 21:30 自动生成一条进度复盘草稿（只落草稿，不发布）
    report_enabled: bool = True
    # score_item 的量级是 10–25（log1p(views)+log1p(engagement)+长度加成），15 约等于「真实好稿」
    auto_approve_min_score: float = 15.0
    # 图像策略：live 发布必须带图（dry-run 不受限）
    require_image: bool = True
    # job_publish 每轮最多发几条
    publish_batch_size: int = 1
    # 增长闭环：探索率（0 = 只发已知好的，1 = 全探索）
    explore_rate: float = 0.2
    # 业务日界所在时区（当天 00:00 按它算，再换算 UTC）
    timezone: str = "Asia/Shanghai"

    # ── 素材质量分析 ──────────────────────────────────────────
    # agentscope（默认）| llm（不依赖 agentscope）
    analyzer: str = "agentscope"
    analyze_batch: int = 10
    analyze_min_total: int = 65
    analyze_model: str = ""  # 留空则沿用 deepseek_model

    # ── 互动上限 ───────────────────────────────────────────────
    engage_max_per_day: int = Field(
        default=4,
        validation_alias=AliasChoices("STUDIO_ENGAGE_MAX_PER_DAY", "ENGAGE_MAX_PER_DAY"),
    )
    engage_min_gap_minutes: int = Field(
        default=60,
        validation_alias=AliasChoices("STUDIO_ENGAGE_MIN_GAP_MINUTES", "ENGAGE_MIN_GAP_MINUTES"),
    )
    engage_max_per_target_per_day: int = Field(
        default=1,
        validation_alias=AliasChoices(
            "STUDIO_ENGAGE_MAX_PER_TARGET_PER_DAY", "ENGAGE_MAX_PER_TARGET_PER_DAY"
        ),
    )
    engage_target_window_minutes: int = Field(
        default=90,
        validation_alias=AliasChoices(
            "STUDIO_ENGAGE_TARGET_WINDOW_MINUTES", "ENGAGE_TARGET_WINDOW_MINUTES"
        ),
    )
    engage_max_reply_chars: int = Field(
        default=80,
        validation_alias=AliasChoices("STUDIO_ENGAGE_MAX_REPLY_CHARS", "ENGAGE_MAX_REPLY_CHARS"),
    )

    # ── 互动信息流发现（M0：只读预览，不发回复）────────────────
    # 逗号分隔；可选 following / for-you / list / keyword / mention。
    # 白名单账号（configs/engage-targets.txt）不再默认参与，需要时显式加 targets。
    engage_sources: str = "following,for-you,list,keyword,mention"
    # 逗号分隔的 X 列表 ID；留空则从 `opencli twitter lists` 取一次并缓存 24h。
    engage_list_ids: str = ""
    # 低于这个分数不进候选（0-100）；AUTO_MIN=60 见 pipeline/engage_rank。
    engage_min_score: float = 40.0
    # 预览结果缓存秒数：重复刷新页面不重复打 X。
    engage_feed_ttl: float = 120.0
    # 定时把信息流候选加入互动队列的间隔（分钟）；0 = 不注册该调度任务。
    engage_queue_minutes: int = 30

    max_post_chars: int = 280

    # ── 采集素材分发（手动审核后发到 X / QQ 频道）────────────
    # 默认允许：入口只在采集详情里手动点，不会自动跑；设为 0 可整体关闭。
    allow_source_media: bool = True
    # 后台发布队列 worker；测试/特殊部署可关（STUDIO_PUBLISH_WORKER=0）
    publish_worker: bool = True
    # QQ 频道：tencent-channel-cli 需要单独安装并扫码登录，两个 ID 都非空才算配置好。
    qq_bin: str = "tencent-channel-cli"
    qq_guild_id: str = ""
    qq_channel_id: str = ""
    qq_publish_timeout: float = 300.0

    # ── 小红书（通过 xiaohongshu-mcp 的 HTTP MCP 端点）──────────
    xhs_mcp_url: str = "http://127.0.0.1:18060/mcp"
    xhs_mcp_token: str = ""
    xhs_timeout: float = 180.0
    xhs_title_max: int = 20
    xhs_content_max: int = 600
    xhs_max_images: int = 9

    @property
    def sqlalchemy_url(self) -> str:
        """默认 SQLite；设置 STUDIO_DATABASE_URL 可切 Postgres。"""
        explicit = self.database_url.strip()
        if explicit:
            return explicit
        return f"sqlite:///{self.data_dir / 'studio.db'}"

    @property
    def live_publishing(self) -> bool:
        return (not self.dry_run) and bool(self.publish_username.strip())

    @property
    def publish_mode(self) -> str:
        return "live" if self.live_publishing else "dry_run"


settings = Settings()
