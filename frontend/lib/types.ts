/** 与 app/core/schemas.py 一一对应的类型。字段名即 API 契约，不要改名。 */

export interface Health {
  status: string;
  version: string;
  dry_run: boolean;
  database: string;
  scheduler: boolean;
  opencli_profile_set: boolean;
  publish_username: string;
  live_publishing: boolean;
}

export interface Caps {
  daily_limit: number;
  min_gap_minutes: number;
  active_hours: string;
  engage_max_per_day: number;
  engage_min_gap_minutes: number;
  engage_max_per_target_per_day: number;
  engage_target_window_minutes: number;
}

export interface Status {
  items: number;
  drafts_pending: number;
  approved: number;
  approved_no_image: number;
  published_today: number;
  dry_run_today: number;
  engaged_today: number;
  caps: Caps;
}

export interface Item {
  id: number;
  source: string;
  url: string;
  author: string;
  text: string;
  created_at: string | null;
  metrics: Record<string, number | string>;
  media: string[];
  media_local: string[];
  status: string;
  first_seen_at: string | null;
  published_at: string | null;
  query: string;
  draft_id: number | null;
  quality_total: number | null;
  quality_verdict: string;
  distributions: Record<string, string>;
}

export interface ItemList {
  total: number;
  items: Item[];
}

export interface ItemDraftMini {
  id: number;
  status: string;
  body: string;
  score: number;
}

export interface ItemDetail extends Item {
  drafts: ItemDraftMini[];
}

export interface ItemStats {
  total: number;
  today: number;
  last_7d: number;
  by_source: Record<string, number>;
  by_status: Record<string, number>;
}

export interface ListResult<T> {
  total: number;
  items: T[];
}

export interface JobRunResult {
  job: string;
  ok: boolean;
  stored: number;
  skipped: number;
  elapsed_ms: number;
}

export interface BrowseResult {
  stored: number;
  skipped: number;
  items: Item[];
}

export interface Draft {
  id: number;
  item_id: number;
  body: string;
  image_prompt: string;
  image_path: string;
  image_status: string;
  style: string;
  model: string;
  score: number;
  summary: string;
  reason: string;
  status: string;
  error: string;
  created_at: string;
  image_usable: boolean;
}

export interface Publish {
  id: number;
  draft_id: number;
  tweet_url: string;
  mode: string;
  verified: boolean | null;
  pending?: boolean;
  created_at: string;
}

export interface Engagement {
  id: number;
  target: string;
  post_url: string;
  body: string;
  mode: string;
  created_at: string;
}

export interface Candidate {
  candidate_id: string;
  kind: string;
  author: string;
  url: string;
  text: string;
}

export interface SettingsInfo extends Caps {
  dry_run: boolean;
  publish_username: string;
  llm_configured: boolean;
  image_configured: boolean;
  auto_approve: boolean;
  auto_approve_min_score: number;
}

export type SettingsUpdate = Partial<Caps>;

export interface Job {
  id: string;
  name: string;
  next_run_time: string | null;
}

export interface Jobs {
  enabled: boolean;
  jobs: Job[];
}

export interface Topic {
  id: number;
  key: string;
  label: string;
  bucket: string;
  source: string;
  volume: number;
  engagement_rate: number;
  velocity: number;
  novelty: number;
  audience_fit: number;
  risk: number;
  growth_score: number;
  samples: number;
  confidence: "low" | "medium" | "high";
  last_seen_at: string;
}

export interface GrowthCandidate {
  topic: string;
  bucket: string;
  score: number;
  confidence: string;
  reason: string;
  stance: string;
  explore_slot: boolean;
}

export interface GrowthNext {
  candidates: GrowthCandidate[];
  planned: boolean;
  hint: string | null;
}

export interface BucketStatRow {
  bucket: string;
  trials: number;
  wins: number;
  follower_per_1k: number;
  confidence: string;
  explore_rate: number;
}

export interface GrowthSummary {
  buckets: BucketStatRow[];
  last_learn_at: string | null;
  explore_rate: number;
}

export interface StyleStat {
  style: string;
  trials: number;
  wins: number;
  follower_per_1k: number;
  confidence: string;
}

export interface StyleSummary {
  styles: StyleStat[];
  recommended: string;
}

export interface DailyReportStats {
  date: string;
  day_number: number;
  posts: number;
  measured_posts: number;
  views: number;
  prev_views: number;
  likes: number;
  retweets: number;
  replies: number;
  engagement_rate: number;
  followers_start: number | null;
  followers_end: number | null;
  follower_delta: number | null;
  delta_source: string;
  measured: boolean;
}

export interface DailyReport {
  draft_id: number;
  stats: DailyReportStats;
}

export interface GrowthPerformance {
  publish_id: number;
  tweet_url: string;
  mode: string;
  views: number;
  engagement: number;
  follower_delta_est: number | null;
  samples: number;
  confidence: string;
  measured_at: string | null;
}

export interface QualityReport {
  item_id: number;
  virality: number;
  heat: number;
  novelty: number;
  audience_fit: number;
  risk: number;
  total: number;
  verdict: "publish" | "maybe" | "skip";
  reason: string;
  angle: string;
  hook: string;
  analyzer: string;
  model: string;
  error: string;
  created_at: string;
}

export interface QualityAnalyzeResult {
  aborted: boolean;
  reason: string;
  analyzed: number;
  publish: number;
  maybe: number;
  skip: number;
  failed: number;
}

export interface Watch {
  id: number;
  query: string;
  product: "top" | "live";
  min_faves: number;
  lang: string;
  limit: number;
  exclude_replies: boolean;
  interval_minutes: number;
  enabled: boolean;
  last_run_at: string | null;
  last_status: string;
  last_error: string;
  last_stored: number;
  created_at: string;
}

export interface WatchList {
  total: number;
  items: Watch[];
}

export interface WatchInput {
  query: string;
  product?: "top" | "live";
  min_faves?: number;
  lang?: string;
  limit?: number;
  exclude_replies?: boolean;
  interval_minutes?: number;
  enabled?: boolean;
}

export interface WatchRun {
  watch_id: number;
  stored: number;
  skipped: number;
}

export interface Distribution {
  id: number;
  item_id: number;
  target: "x" | "qq" | "xhs";
  title: string;
  caption: string;
  tags: string[];
  media_urls: string[];
  status: string;
  mode: string;
  remote_url: string;
  verified: boolean;
  error: string;
  item_author: string;
  item_url: string;
  created_at: string;
  published_at: string | null;
}

export interface DistributionList {
  total: number;
  items: Distribution[];
}

export interface DistributionConfig {
  allow_source_media: boolean;
  qq_configured: boolean;
  qq_hint: string;
  x_live: boolean;
  xhs_available: boolean;
  xhs_hint: string;
  xhs_url: string;
}

export interface XhsLogin {
  logged_in: boolean;
  message: string;
}

export interface XhsQr {
  logged_in: boolean;
  image: string;
  message: string;
}

export interface FeedCandidate {
  tweet_id: string;
  source: string;
  author: string;
  url: string;
  text: string;
  created_at: string | null;
  age_minutes: number;
  metrics: Record<string, number>;
  score: number;
  reason: string;
}

export interface FeedPreview {
  generated_at: string;
  sources: string[];
  fetched: number;
  kept: number;
  min_score: number;
  skipped: Record<string, number>;
  errors: Record<string, string>;
  candidates: FeedCandidate[];
}

export interface EngageQueueRow {
  id: number;
  tweet_id: string;
  url: string;
  author: string;
  source: string;
  text: string;
  score: number;
  reason: string;
  age_minutes: number;
  metrics: Record<string, number>;
  context: string[];
  proposed_text: string;
  status: string;
  mode: string;
  error: string;
  engaged_id: number | null;
  created_at: string;
  decided_at: string | null;
}

export interface EngageQueueList {
  total: number;
  items: EngageQueueRow[];
}

export interface QueueSyncResult {
  fetched: number;
  kept: number;
  queued: number;
  expired: number;
  enriched: number;
  errors: Record<string, string>;
}
