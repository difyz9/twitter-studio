# 变更记录

契约级变更倒序排列。每条写明**影响谁**（页面 / 外部脚本 / cron）。

## 未发布（当前分支）

- **X 发布自动压缩配图，修复带图发帖 `sendCommand` 超时**（修复）
  `media.prepare_x_image` 用 `sips` 把超过 300KB 的配图压成 JPEG（1600/60 → 1200/45 → 900/35），
  发布/分发 X 时统一走它。原因：opencli Browser Bridge 缺少 CDP 上传时退回 base64，
  大图（2MB PNG 的 base64 约 3MB）会触发 `max_attempts_exhausted`；87KB JPEG 实测可发。
  GIF 不压缩以免丢动画。影响：`services.publish` 与 `distribute._publish_x` 传给 opencli 的
  是压缩后的路径；草稿/分发记录里的原图路径不变。

- **采集素材增加分发标识：`ItemOut.distributions` + 卡片/详情徽标**（新增）
  `GET /api/items` 与详情返回 `distributions: {target: status}`；采集卡片和详情显示
  「X / QQ / 小红书 · 状态」，已分发过的平台按钮禁用，避免二次发布。
  影响：`/api/items*` 响应多一个字段（向后兼容）；前端类型 `Item.distributions`。

- **采集页一键直发改为后台队列：小红书 / QQ 频道**（新增）
  `POST /api/items/{id}/distribution` 的 `publish_now=true` 现在只写入
  `distributions(status='queued', payload={images,caption,title})` 并返回 **202**；
  进程内 `distribution_queue` worker 异步执行「下载图片 → agent 文案 → approve → publish」，
  单线程一次一条，条件 UPDATE 领取。页面不再阻塞，可连续发其他图片；`/distribute` 增加
  `queued/generating` 状态。失败的行保留 `error`，可改文案后重试。
  `STUDIO_PUBLISH_WORKER=0` 可停 worker。影响：`publish_now` 不再同步返回 `published`；
  新增 `distributions.payload` 列（SQLite 自动补，Postgres 手动 ALTER）。

- **增长学习新增 style 维度：`drafts.style` + `style_stats` + `/api/growth/styles`**（新增）
  草稿/复盘带 `choice/progress/tip/showcase`；`growth.learn` 按格式全量重算每千曝光涨粉，
  `job_compose` 用 `growth.pick_style` 选格式（`explore_rate` 控探索），新格式无样本先探索。
  API：`GET /api/growth/styles`；`DraftOut.style`、`DraftIn.style` 可选。
  影响：`drafts` 新增列（SQLite 自动补，Postgres 需手动 `ALTER TABLE drafts ADD COLUMN style VARCHAR(16) NOT NULL DEFAULT '';`）；
  自动出稿会按格式选 prompt；`/growth` 页新增格式权重表。

- **新增每日进度复盘：`/api/reports/daily` + `report` 调度 + 无图草稿**（新增）
  `report.generate_daily` 读昨天（`STUDIO_TIMEZONE` 日界）的 live 帖最新 `metric_snapshots`
  与 `follower_snapshots`，生成「第 N 天｜发帖 X，曝光 A（前日 B），粉丝 C→D（+E），互动率 F%」
  的复盘帖；结尾强制问题/二选一，`with_image=False`，同一天幂等。
  `GET /api/reports/daily` 只读预览，`POST` 生成草稿；调度 `report` 每天 21:30 自动跑一次
  （`STUDIO_REPORT_ENABLED=0` 可关），CLI 增 `run report`。`compose.persist_draft` 新增
  `with_image` 参数。影响：`/api/jobs` 多一条 `report`；草稿页会出现 `source=report` 的素材。

- **新增小红书图文分发：MCP provider + `distributions.title/tags` + 选图**（新增）
  采集详情勾选图片 → `POST /api/items/{id}/distribution {"target":"xhs","images":[...]}`；
  agent 生成 20 字内标题 + 正文 + 3-5 个标签，落 `draft`，审核后 `publish` 调
  `xiaohongshu-mcp` 的 `publish_content`（JSON-RPC over HTTP，本地图片路径）。
  `distributions` 新增 `title`/`tags`（SQLite 自动补列；Postgres 需手动 ALTER）；
  `GET /api/distributions/config` 增 `xhs_available/xhs_hint/xhs_url`；
  新增 `GET /api/distributions/xhs/login` 与 `GET /api/distributions/xhs/qrcode`
  （后者返回 `data:image/png;base64,...` 二维码）；`/distribute` 顶部可扫码登录。
  配置：`STUDIO_XHS_MCP_URL`（默认 `http://127.0.0.1:18060/mcp`）、`STUDIO_XHS_MCP_TOKEN`、
  `STUDIO_XHS_TIMEOUT`。
  影响：`/api/items/{id}/distribution` 接受 `target=xhs`、`images`、`title`；
  `PATCH /api/distributions/{id}` 改为部分更新（caption/title/tags）。

- **调度新增 `engage-queue`：每 30 分钟把信息流候选加入互动队列**（新增）
  `job_engage_queue` → `engage_queue.sync(limit=10, enrich=2)`；只入队、不发送。
  `STUDIO_ENGAGE_QUEUE_MINUTES`（默认 30，设 0 不注册）控制间隔；`/api/jobs`
  未启用清单也新增该任务；CLI 增 `run engage-queue`，但 `run all` 不含它（避免 cron 每轮打 X）。
  影响：启用 `STUDIO_SCHEDULER=1` 时会周期性读取 X 时间线并写 `engage_queue`。

- **新增互动候选队列：`engage_queue` 表 + 4 端点 + `/engage` 页面改版**（新增）
  `POST /api/engage/queue/sync` 跑一轮信息流（`feed.sweep`）把候选落库，`url` 唯一去重、
  `queued` 超过 2 小时自动过期；前 N 条补 `provider.thread` 的已有回复，生成时避免重复观点。
  `GET /api/engage/queue`、`POST /api/engage/queue/{id}/approve|reject`。
  通过后复用 `engage.reply_to`：限额、dry-run、唯一防重全部沿用；**仍然人工点通过才发送**。
  `engage.reply_to` / `generate_reply` 新增可选 `context`；回复语言跟随原帖（中文占比 <20% 用英文）。
  打分新增硬过滤：`has_card`（短正文 + 链接卡片）、`bait`（抽奖/点赞转发）、
  `duplicate_author`（同轮同作者最多 2 条）。
  `/engage` 页替换「白名单候选」为「待发队列 + 信息流预览」，保留互动记录。
  影响：新增 4 个端点与新表；`feed.sweep` 的 `skipped` 多两个归因键。

- **新增互动信息流预览：`GET /api/engage/feed` + `services/feed.py` + `pipeline/engage_rank.py`**（新增）
  从 X 首页时间线（following / for-you，20 分钟桶轮转）、列表、关键词搜索（每 3 轮）与提及中
  取 60–180 分钟内的原创帖；硬过滤转推/自己/过短/过期/过热（>2000 赞或 >80 回复）/黑名单，
  再按「速度 30 + 甜点区 25 + 时效 20 + 相关性 15 + 对话开放 10」打分。
  **只读**：不写 items/engagements、不发送；结果缓存 `STUDIO_ENGAGE_FEED_TTL` 秒。
  配置：`STUDIO_ENGAGE_SOURCES`（默认 `following,for-you,list,keyword,mention`）、
  `STUDIO_ENGAGE_LIST_IDS`、`STUDIO_ENGAGE_MIN_SCORE`（默认 40）、`STUDIO_ENGAGE_FEED_TTL`。
  `OpenCLIProvider` 新增 `timeline(type, limit)`、`list_tweets(list_id, limit)`、
  `lists(limit)`、`thread(tweet_id, limit)`，全部只读。
  `configs/engage-blocklist.txt` 为话题黑名单（默认全注释）。
  影响：`/api/engage/feed` 是新增端点；`configs/engage-targets.txt` 不再参与信息流发现。

- **采集图片落盘：`items.media_local` + `media/collected/<日期>/` + `cache-media` CLI**（新增）
  采集入库后把 `pbs.twimg.com` 图片（含视频封面）下载到 `media/collected/<YYYY-MM-DD>/`，
  以 SHA-256 前 16 位命名（跨素材去重），单条最多 4 张；失败只记日志，不影响入库。
  `ItemOut` 新增 `media_local`（`/media/...` 列表）；前端 `/collect` 优先加载本地副本，
  `media_local` 为空时回落到远端 `media`。远端 URL 与 `has_image`、分发白名单的语义不变。
  历史数据补缓存：`python -m app.cli run cache-media --once`；配置 `STUDIO_CACHE_MEDIA`（默认 1）。
  影响：`/api/items*` 响应多一个字段；采集耗时会增加每图一次下载；`media/` 仍不入库。

- **新增素材分发：`distributions` 表 + 6 端点 + `/distribute` 页 + `/media` 静态目录**（新增）
  从采集详情把「图片 + agent 文案」发到 X / QQ 频道；创建后停在 `draft`，人工改文案并
  approve 后才 publish，没有调度任务。
  端点：`POST /api/items/{id}/distribution`、`GET /api/distributions`、
  `GET /api/distributions/config`、`PATCH /api/distributions/{id}`、
  `POST /api/distributions/{id}/approve|publish`、`DELETE /api/distributions/{id}`。
  新增 `media/distributed/` 下载（SHA-256 命名、同目标哈希去重）与 `/media` 只读静态目录；
  X 分发复用账号级配额与 oembed 核对，QQ 走 `tencent-channel-cli`。
  配置：`STUDIO_ALLOW_SOURCE_MEDIA`（默认 1）、`STUDIO_QQ_BIN`、`STUDIO_QQ_GUILD_ID`、
  `STUDIO_QQ_CHANNEL_ID`、`STUDIO_QQ_PUBLISH_TIMEOUT`。
  影响：新增 `/media/*` 路由；前端多一个页面；`/api/status` 未变。

- **采集页改为图片瀑布流；`/api/items` 新增 `has_image`；采集补视频封面**（新增）
  前端 `/collect` 默认只查有图素材，卡片只展示图片与元数据，正文、质量报告与出稿操作收进
  「详情 / 文案」；桌面 3 列（≥1500px 4 列），移动 1 列。
  后端 `normalize_row` 把 `media_posters` 合并进 `media`（视频封面也是图）；
  `GET /api/items` 新增 `has_image=true`，按 `pbs.twimg.com` 文本匹配，过滤掉只有 mp4 的素材。
  影响：`/api/items` 默认行为不变（`has_image` 默认 false）；只读 `media_urls` 的消费方会多出封面 URL。

- **新增关键词监听：`keyword_watches` 表 + 5 端点 + 调度/CLI 任务**（新增）
  端点：`GET|POST /api/watches`、`PATCH|DELETE /api/watches/{id}`、`POST /api/watches/{id}/run`。
  每条监听带 `product`(top|live)、`min_faves`、`lang`、`limit`、`exclude_replies`、`interval_minutes`；
  结果落 `items`（`source=search`），失败写 `last_status/last_error`。
  `OpenCLIProvider.search` 新增 `product`/`exclude_replies` 参数；`services.browse.browse_search`
  新增 `search_query/product/exclude_replies` 透传（向后兼容）。
  调度增 `watch`（每 5 分钟检查，只跑到期项），`/api/jobs` 由 10 条变 11 条；
  `/api/jobs/watch/run` 跑全部启用项；CLI 增 `run watch`，`run all` 默认序列插入 `watch`。
  影响：`/api/jobs` 消费方（多一条，向后兼容）；按行数解析 `run all` 输出的 cron 脚本需要改。

- **新增素材质量分析：`quality_reports` 表 + 4 端点 + 3 配置 + agentscope 依赖**（新增）
  端点：`POST /api/quality/analyze`、`GET /api/quality/reports`、`GET /api/items/{id}/quality`、
  `POST /api/items/{id}/refine`；配置：`STUDIO_ANALYZER`（agentscope|llm）、`STUDIO_ANALYZE_BATCH`、
  `STUDIO_ANALYZE_MIN_TOTAL`、`STUDIO_ANALYZE_MODEL`。
  `ItemOut` 增 `quality_total`/`quality_verdict` 并支持 `verdict`/`min_quality` 过滤；
  `GET /api/status` 增 `quality_reports`/`quality_publish`；调度增 `job_quality`（30 分钟）；
  CLI 增 `run quality`（`run all` 排在 compose 之前）。
  **依赖升级**：fastapi 0.115.6 → 0.116.1、httpx 0.28.1 → 0.29.0、新增 agentscope 2.0.12。
  影响：`/api/items` 消费方（多两个字段，向后兼容）；`/api/jobs` 由 9 条变 10 条；
  不用 agentscope 时把 `STUDIO_ANALYZER=llm` 即可。


- **计划 `force` 改为替换语义 + 日界改按本地时区**（行为变更）
  `POST /api/growth/plan {"force": true}` 会把当天旧的 `planned` 候选置 `superseded`（保留行），
  不再与新一代并存；`topic_candidates` 新增 `superseded_at`。
  日界（`GET /next`、`status.planned`、`plan` 幂等判断）改用 `STUDIO_TIMEZONE`（默认 Asia/Shanghai）
  的当天 00:00，不再用 UTC 日期。影响：`/growth` 页看到的「今日计划」与 `/api/status.planned` 一致；
  任何按 UTC 日期查询 `topic_candidates` 的外部脚本需要改。


- **增长归因改为窗口分组 + 学习改为全量重算**（行为变更）
  `follower_delta_est` 的分母从「所有历史帖曝光」改成「同 24h 窗口内的曝光」，
  跨天的帖 `share=1` 不再被稀释；`growth.learn` 每次覆盖重算 `bucket_stats`（不再 `+=`），
  同一天跑多次、连续跑多天结果一致。影响：`/growth` 的每千曝光涨粉估计、
  推荐排序与探索策略都会随之变化（历史数据无需迁移，下次 `learn` 自然修正）。

- **`GET /api/growth/next` 改为只读，新增 `POST /api/growth/plan`**（破坏性）
  GET 不再写库，没有当天计划时返回 `{candidates: [], planned: false, hint}`；
  生成计划必须用 POST（同一天幂等，`force` 重生成）。
  `topic_candidates` 新增 `explore_slot`、`used_at`；出稿成功后候选自动 `planned → used`。
  影响：`/growth` 页（已改为 GET 读取 + 「生成今日计划」按钮）；任何直接 GET 取候选的脚本。


- **新增增长闭环：5 张表 + 5 个端点 + 3 个配置**（新增，非破坏）
  表：`topics` / `topic_candidates` / `metric_snapshots` / `follower_snapshots` / `bucket_stats`；
  端点：`GET /api/topics`、`POST /api/topics/refresh`、`GET /api/growth/summary|next|performance`、
  `GET|PUT /api/growth/weights`；配置：`STUDIO_EXPLORE_RATE`（默认 0.2）。
  `GET /api/status` 增 `topics`、`planned`；调度增 `topics`（60 分钟）/`measure`（30 分钟）/
  `learn`（03:00）/`plan`（04:00）；CLI 增 `run topics|measure|learn|plan`。
  影响：概览页与 `/api/status` 消费方（多两个字段，向后兼容）；`/api/jobs` 由 5 条变 9 条。


- **`/api/items` 由纯数组改为 `{total, items}`**（破坏性）
  新增 `limit/offset/q/source/status/since`；`total` 是过滤后的总数。
  影响：`/collect` 页（已同步）；任何直接遍历返回数组的外部脚本都要改成读 `.items`。

- **`/api/drafts`、`/api/publishes`、`/api/engagements` 改为 `{total, items}` 并支持 `offset`**（破坏性）
  `limit` 1–200，`offset >= 0`；`/api/drafts` 的 `status` 会计入 `total`。
  影响：`/drafts` `/publish` `/engage` 三个页面（已同步）；外部脚本与任何直接 `for row in resp.json()` 的调用。

- **`PublishOut.verified` 变为 `bool | None`**
  `mode != 'live'`（dry-run）一律返回 `null`，不再假装 `true`；live 行仍是 `true/false`。
  影响：`/publish` 页「核对」列（`—` / 可见 / 未确认 / 待核对）；读 `verified` 做判断的脚本要处理 `null`。

- **草稿状态机新增 `unverified`、`published_pending_verify`**
  发布后先落库 `publishes(verified=false)` + 草稿 `published_pending_verify`，再核对；
  核对可见 → `published`，查不到 → `unverified`。
  影响：`/drafts`、`/publish` 的状态徽标；按 `status == 'published'` 统计的脚本会漏掉这两个状态。

- **`STUDIO_REQUIRE_IMAGE`（默认 true，只作用于 live）+ `force` 语义**
  无图 live 发布 → 409；`force=true` 可越过并写 `audit(publish.force_no_image)`；
  `force` 只用于「上一条 live 未确认可见」的重发，**不检查 72 分钟间隔**、只在 live 门打开时有效、仅限人工。
  影响：调度 `job_publish`（无图草稿不进候选、缺文件置 `failed`）、`/publish` 页（横幅 + 禁用按钮）、cron 脚本。

- **CLI `run publish|engage` 默认强制 dry-run，必须加 `--live` 才真发**
  `python -m app.cli run all` 默认只跑 search/users/compose。
  影响：所有把 CLI 接进 cron 的脚本 —— 不加 `--live` 就只写 dry-run 记录。

- **`GET /api/status` 新增 `dry_run_today`、`approved_no_image`**
  `published_today` 只计 `mode='live'`；`approved_no_image` 统计「approved 且配图不可用」（无路径或文件已删）。
  影响：概览页、`/publish` 页横幅；按 `published_today` 判断配额的脚本语义变了（dry-run 不再占用）。
