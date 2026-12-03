/** 手写 fetch 封装：统一 base、JSON、错误映射（取后端 detail 原文）。 */

import type {
  BrowseResult,
  Candidate,
  DailyReport,
  Draft,
  Engagement,
  Health,
  ItemDetail,
  ItemList,
  GrowthCandidate,
  GrowthNext,
  GrowthPerformance,
  GrowthSummary,
  ItemStats,
  Jobs,
  ListResult,
  JobRunResult,
  Publish,
  QualityAnalyzeResult,
  QualityReport,
  SettingsInfo,
  SettingsUpdate,
  Distribution,
  DistributionConfig,
  DistributionList,
  EngageQueueList,
  EngageQueueRow,
  FeedPreview,
  QueueSyncResult,
  Status,
  StyleSummary,
  Topic,
  Watch,
  WatchInput,
  WatchList,
  WatchRun,
  XhsLogin,
  XhsQr,
} from "./types";

function resolveBase(): string {
  const explicit = process.env.NEXT_PUBLIC_API_BASE?.trim();
  if (explicit) return explicit.replace(/\/$/, "");
  // next dev 默认 3000 端口，后端在 8799；生产同源（FastAPI 托管 out/）。
  if (typeof window !== "undefined" && window.location.port === "3000") {
    return "http://127.0.0.1:8799";
  }
  return "";
}

export const API_BASE = resolveBase();

/** 本地媒体路径（/media/...）在 dev 跨端口时要补后端地址；远端 https 原样返回。 */
export function mediaUrl(path: string): string {
  if (!path.startsWith("/")) return path;
  return `${API_BASE}${path}`;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * 三档超时，按「请求语义」区分，不是拍脑袋：
 * - 默认 15s：普通读请求（列表/状态），uvicorn --reload 重载的 4–6 秒窗口也能覆盖；
 * - 180s（runJob）：一键采集要跑 20 个关键词，实测 171810ms，15s 必然误报失败而后端还在写库；
 * - 60s（publishDraft）：live 发布后会做 oembed 核对（3 次 × (10s + 2s) 最坏约 36s），
 *   提前掐断会让「帖已发出」显示成失败。
 */
const TIMEOUT_MS = 15000;
const JOB_TIMEOUT_MS = 180_000;
const PUBLISH_TIMEOUT_MS = 60_000;
const CANDIDATES_TIMEOUT_MS = 120_000;
// 分发会先下载图片、再调模型写文案；live 时 opencli 写超时是 300s。
const DISTRIBUTE_TIMEOUT_MS = 330_000;

async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  timeoutMs: number = TIMEOUT_MS,
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (cause: unknown) {
    if (
      cause instanceof DOMException &&
      (cause.name === "TimeoutError" || cause.name === "AbortError")
    ) {
      throw new ApiError(0, "请求超时（后端可能正在重载），请稍后点「重试」");
    }
    throw new ApiError(0, `无法连接后端（${API_BASE || "同源"}），确认 uvicorn 已在 8799 运行`);
  }

  const text = await response.text();
  let payload: unknown = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = text;
  }

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    if (payload && typeof payload === "object" && "detail" in payload) {
      const raw = (payload as { detail: unknown }).detail;
      detail = typeof raw === "string" ? raw : JSON.stringify(raw);
    }
    throw new ApiError(response.status, detail);
  }

  return payload as T;
}

export const api = {
  health: () => request<Health>("GET", "/api/health"),
  status: () => request<Status>("GET", "/api/status"),
  jobs: () => request<Jobs>("GET", "/api/jobs"),

  items: (params: {
    limit?: number;
    offset?: number;
    q?: string;
    source?: string;
    status?: string;
    verdict?: string;
    min_quality?: number;
    since?: string;
    has_image?: boolean;
  } = {}) => {
    const search = new URLSearchParams();
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    if (params.q) search.set("q", params.q);
    if (params.source) search.set("source", params.source);
    if (params.status) search.set("status", params.status);
    if (params.verdict) search.set("verdict", params.verdict);
    if (params.min_quality !== undefined) search.set("min_quality", String(params.min_quality));
    if (params.since) search.set("since", params.since);
    if (params.has_image) search.set("has_image", "true");
    const suffix = search.toString();
    return request<ItemList>("GET", suffix ? `/api/items?${suffix}` : "/api/items");
  },
  item: (id: number) => request<ItemDetail>("GET", `/api/items/${id}`),
  itemStats: () => request<ItemStats>("GET", "/api/items/stats"),
  runJob: (jobId: string) =>
    request<JobRunResult>("POST", `/api/jobs/${jobId}/run`, undefined, JOB_TIMEOUT_MS),

  browseSearch: (query: string, limit: number) =>
    request<BrowseResult>("POST", "/api/browse/search", { query, limit }),
  browseUsers: (users: string[], limit: number) =>
    request<BrowseResult>("POST", "/api/browse/users", { users, limit }),

  watches: () => request<WatchList>("GET", "/api/watches"),
  createWatch: (payload: WatchInput) => request<Watch>("POST", "/api/watches", payload),
  updateWatch: (id: number, patch: Partial<WatchInput>) =>
    request<Watch>("PATCH", `/api/watches/${id}`, patch),
  deleteWatch: (id: number) => request<void>("DELETE", `/api/watches/${id}`),
  runWatch: (id: number) =>
    request<WatchRun>("POST", `/api/watches/${id}/run`, undefined, JOB_TIMEOUT_MS),

  distributionConfig: () =>
    request<DistributionConfig>("GET", "/api/distributions/config"),
  distributions: (params: { status?: string; target?: string } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.target) search.set("target", params.target);
    const suffix = search.toString();
    return request<DistributionList>(
      "GET",
      suffix ? `/api/distributions?${suffix}` : "/api/distributions",
    );
  },
  createDistribution: (
    itemId: number,
    target: "x" | "qq" | "xhs",
    caption?: string,
    images?: string[],
    title?: string,
    publishNow = false,
  ) =>
    request<Distribution>(
      "POST",
      `/api/items/${itemId}/distribution`,
      { target, caption, images, title, publish_now: publishNow },
      DISTRIBUTE_TIMEOUT_MS,
    ),
  updateDistribution: (
    id: number,
    patch: { caption?: string; title?: string; tags?: string[] },
  ) => request<Distribution>("PATCH", `/api/distributions/${id}`, patch),
  xhsLogin: () =>
    request<XhsLogin>("GET", "/api/distributions/xhs/login", undefined, 60_000),
  xhsQrcode: () =>
    request<XhsQr>("GET", "/api/distributions/xhs/qrcode", undefined, 180_000),
  approveDistribution: (id: number) =>
    request<Distribution>("POST", `/api/distributions/${id}/approve`),
  publishDistribution: (id: number, force = false) =>
    request<Distribution>(
      "POST",
      `/api/distributions/${id}/publish`,
      { force },
      DISTRIBUTE_TIMEOUT_MS,
    ),
  deleteDistribution: (id: number) => request<void>("DELETE", `/api/distributions/${id}`),

  drafts: (params: { status?: string; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<ListResult<Draft>>("GET", suffix ? `/api/drafts?${suffix}` : "/api/drafts");
  },
  createDraft: (itemId: number) => request<Draft>("POST", "/api/drafts", { item_id: itemId }),
  approveDraft: (id: number) => request<Draft>("POST", `/api/drafts/${id}/approve`),
  publishDraft: (id: number) =>
    request<Publish>("POST", `/api/drafts/${id}/publish`, undefined, PUBLISH_TIMEOUT_MS),
  publishes: (params: { limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<ListResult<Publish>>("GET", suffix ? `/api/publishes?${suffix}` : "/api/publishes");
  },

  candidates: () =>
    request<Candidate[]>("GET", "/api/engage/candidates", undefined, CANDIDATES_TIMEOUT_MS),
  engageFeed: (params: { refresh?: boolean; limit?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.refresh) search.set("refresh", "true");
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    const suffix = search.toString();
    return request<FeedPreview>(
      "GET",
      suffix ? `/api/engage/feed?${suffix}` : "/api/engage/feed",
      undefined,
      CANDIDATES_TIMEOUT_MS,
    );
  },
  engageQueue: (params: { status?: string; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.status) search.set("status", params.status);
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<EngageQueueList>(
      "GET",
      suffix ? `/api/engage/queue?${suffix}` : "/api/engage/queue",
    );
  },
  syncEngageQueue: (limit = 10, enrich = 2) =>
    request<QueueSyncResult>(
      "POST",
      "/api/engage/queue/sync",
      { limit, enrich },
      JOB_TIMEOUT_MS,
    ),
  approveQueue: (id: number, text?: string) =>
    request<EngageQueueRow>(
      "POST",
      `/api/engage/queue/${id}/approve`,
      { text: text?.trim() ? text.trim() : null },
      PUBLISH_TIMEOUT_MS,
    ),
  rejectQueue: (id: number) =>
    request<EngageQueueRow>("POST", `/api/engage/queue/${id}/reject`),
  reply: (candidateId: string, text: string) =>
    request<Engagement>("POST", "/api/engage/reply", { candidate_id: candidateId, text }),
  engagements: (params: { limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<ListResult<Engagement>>("GET", suffix ? `/api/engagements?${suffix}` : "/api/engagements");
  },

  topics: (params: { bucket?: string; min_score?: number; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.bucket) search.set("bucket", params.bucket);
    if (params.min_score !== undefined) search.set("min_score", String(params.min_score));
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<ListResult<Topic>>("GET", suffix ? `/api/topics?${suffix}` : "/api/topics");
  },
  refreshTopics: (limit = 20) =>
    request<{ topics: number; new: number; updated: number }>("POST", "/api/topics/refresh", { limit }, 180_000),
  growthSummary: () => request<GrowthSummary>("GET", "/api/growth/summary"),
  growthStyles: () => request<StyleSummary>("GET", "/api/growth/styles"),
  // GET 只读当天已有计划；生成计划走 POST /api/growth/plan
  growthNext: () => request<GrowthNext>("GET", "/api/growth/next"),
  growthPlan: (n = 3, force = false) =>
    request<GrowthNext>("POST", "/api/growth/plan", { n, force }),
  growthPerformance: () => request<GrowthPerformance[]>("GET", "/api/growth/performance"),
  dailyReport: (date?: string, force = false) =>
    request<DailyReport>(
      "POST",
      "/api/reports/daily",
      { date: date || null, force },
      120_000,
    ),
  weights: () => request<{ explore_rate: number }>("GET", "/api/growth/weights"),
  setWeights: (exploreRate: number) =>
    request<{ explore_rate: number }>("PUT", "/api/growth/weights", { explore_rate: exploreRate }),

  qualityAnalyze: (limit = 10, force = false) =>
    request<QualityAnalyzeResult>("POST", "/api/quality/analyze", { limit, force }, 180_000),
  qualityReports: (params: { verdict?: string; min_total?: number; limit?: number; offset?: number } = {}) => {
    const search = new URLSearchParams();
    if (params.verdict) search.set("verdict", params.verdict);
    if (params.min_total !== undefined) search.set("min_total", String(params.min_total));
    if (params.limit !== undefined) search.set("limit", String(params.limit));
    if (params.offset) search.set("offset", String(params.offset));
    const suffix = search.toString();
    return request<ListResult<QualityReport>>(
      "GET",
      suffix ? `/api/quality/reports?${suffix}` : "/api/quality/reports",
    );
  },
  qualityReport: (itemId: number) =>
    request<QualityReport>("GET", `/api/items/${itemId}/quality`),
  refineItem: (itemId: number, force = false) =>
    request<Draft>("POST", `/api/items/${itemId}/refine`, { force }, 120_000),

  settings: () => request<SettingsInfo>("GET", "/api/settings"),
  updateSettings: (payload: SettingsUpdate) =>
    request<SettingsInfo>("PUT", "/api/settings", payload),
};
