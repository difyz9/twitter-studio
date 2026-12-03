"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { Badge, type BadgeTone } from "@/components/Badge";
import { Pagination } from "@/components/Pagination";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Field } from "@/components/Field";
import { StatusCard } from "@/components/StatusCard";
import { Toast, type ToastKind } from "@/components/Toast";
import { api, mediaUrl } from "@/lib/api";
import type {
  Distribution,
  DistributionConfig,
  Item,
  ItemDetail,
  ItemList,
  ItemStats,
  QualityReport,
} from "@/lib/types";

const PAGE_SIZES = [20, 50, 100];

const TARGET_LABEL: Record<string, string> = { x: "X", qq: "QQ", xhs: "小红书" };
const DIST_STATUS: Record<string, { label: string; tone: BadgeTone }> = {
  published: { label: "已发布", tone: "ok" },
  queued: { label: "排队中", tone: "info" },
  generating: { label: "生成中", tone: "info" },
  publishing: { label: "发布中", tone: "info" },
  approved: { label: "待发布", tone: "info" },
  draft: { label: "草稿", tone: "muted" },
  unconfirmed: { label: "待确认", tone: "warn" },
  failed: { label: "失败", tone: "err" },
};

function relativeTime(value: string | null): string {
  if (!value) return "—";
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return value;
  const minutes = Math.floor((Date.now() - then) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days} 天前`;
  return new Date(then).toLocaleDateString("zh-CN");
}

function fullTime(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** X 的 media 里混着视频（video.twimg.com/*.mp4），<img> 渲染不了，先过滤掉。 */
/** 采集请求被中断 / 超时：后端多半还在跑，别直接报「失败」。 */
function interrupted(cause: unknown): boolean {
  const text = message(cause);
  return (
    text.includes("超时") ||
    text.includes("无法连接") ||
    text.includes("Failed to fetch") ||
    text.includes("NetworkError")
  );
}

/** 优先用采集时落盘的本地副本；还没有缓存时退回远端 pbs 地址。 */
function imageMedia(item: Pick<Item, "media" | "media_local">): string[] {
  const local = (item.media_local ?? []).filter(Boolean).map(mediaUrl);
  if (local.length) return local;
  return (item.media ?? [])
    .filter((url) => !url.includes("video.twimg.com"))
    .map(mediaUrl);
}

/** remote 用于提交给后端（item.media），display 只用于渲染缩略图。 */
function imagePairs(
  item: Pick<Item, "media" | "media_local">,
): { remote: string; display: string }[] {
  const local = item.media_local ?? [];
  return (item.media ?? [])
    .filter((url) => !url.includes("video.twimg.com"))
    .map((url, index) => ({
      remote: url,
      display: local[index] ? mediaUrl(local[index]) : url,
    }));
}

export default function CollectPage() {
  const [queryText, setQueryText] = useState("");
  const [q, setQ] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [range, setRange] = useState("all");
  const [verdict, setVerdict] = useState("");
  const [minQuality, setMinQuality] = useState("");
  const [hasImage, setHasImage] = useState(true);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);

  const [data, setData] = useState<ItemList>({ total: 0, items: [] });
  const [stats, setStats] = useState<ItemStats | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [keyword, setKeyword] = useState("AI agent");
  const [usersText, setUsersText] = useState("");
  const [busy, setBusy] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);
  const [distConfig, setDistConfig] = useState<DistributionConfig | null>(null);
  const [selectedMedia, setSelectedMedia] = useState<Record<number, string[]>>({});
  const [xhsDraft, setXhsDraft] = useState<Distribution | null>(null);

  const [expanded, setExpanded] = useState<number | null>(null);
  const [detail, setDetail] = useState<ItemDetail | null>(null);
  const [previewImage, setPreviewImage] = useState<string | null>(null);
  const previewDialogRef = useRef<HTMLDialogElement>(null);
  const previewTriggerRef = useRef<HTMLButtonElement | null>(null);
  const [report, setReport] = useState<QualityReport | null>(null);
  const [reportError, setReportError] = useState("");
  const [detailError, setDetailError] = useState("");

  useEffect(() => {
    const dialog = previewDialogRef.current;
    if (previewImage && dialog && !dialog.open) {
      dialog.showModal();
    }
  }, [previewImage]);

  const since = useMemo(() => {
    if (range === "today") {
      const start = new Date();
      start.setHours(0, 0, 0, 0);
      return start.toISOString();
    }
    if (range === "7d") return new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString();
    return undefined;
  }, [range]);

  useEffect(() => {
    const timer = setTimeout(() => setQ(queryText.trim()), 300);
    return () => clearTimeout(timer);
  }, [queryText]);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [list, summary] = await Promise.all([
        api.items({
          limit,
          offset,
          q: q || undefined,
          source: source || undefined,
          status: status || undefined,
          verdict: verdict || undefined,
          min_quality: minQuality.trim() === "" ? undefined : Number(minQuality),
          since,
          has_image: hasImage,
        }),
        api.itemStats(),
      ]);
      setData(list);
      setStats(summary);
    } catch (cause: unknown) {
      setError(message(cause));
      setStats(null); // 统计拿不到就显示「—」，不要留旧数字冒充最新
    } finally {
      setLoading(false);
    }
  }, [limit, offset, q, source, status, verdict, minQuality, since, hasImage]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    api
      .distributionConfig()
      .then(setDistConfig)
      .catch(() => setDistConfig(null));
  }, []);

  const resetAnd = (action: () => void) => {
    setOffset(0);
    action();
  };

  const runJob = async (jobId: "browse-search" | "browse-users") => {
    setBusy(jobId);
    setToast(null);
    try {
      const result = await api.runJob(jobId);
      setToast({
        kind: "ok",
        text: `${result.job} 完成：入库 ${result.stored} 条，跳过 ${result.skipped} 条，用时 ${result.elapsed_ms}ms`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({
        kind: "err",
        text: interrupted(cause)
          ? `${message(cause)}；后端可能仍在写库，稍后刷新查看结果`
          : message(cause),
      });
    } finally {
      setBusy("");
    }
  };

  const searchNow = async () => {
    if (!keyword.trim()) {
      setToast({ kind: "err", text: "先填关键词" });
      return;
    }
    setBusy("search");
    setToast(null);
    try {
      const result = await api.browseSearch(keyword.trim(), 10);
      setToast({ kind: "ok", text: `入库 ${result.stored} 条，跳过 ${result.skipped} 条` });
      await load();
    } catch (cause: unknown) {
      setToast({
        kind: "err",
        text: interrupted(cause)
          ? `${message(cause)}；后端可能仍在写库，稍后刷新查看结果`
          : message(cause),
      });
    } finally {
      setBusy("");
    }
  };

  const browseUsers = async () => {
    const users = usersText.split("\n").map((row) => row.trim()).filter(Boolean);
    if (users.length === 0) {
      setToast({ kind: "err", text: "先填至少一个账号（每行一个，不带 @）" });
      return;
    }
    setBusy("users");
    setToast(null);
    try {
      const result = await api.browseUsers(users, 10);
      setToast({ kind: "ok", text: `入库 ${result.stored} 条，跳过 ${result.skipped} 条` });
      await load();
    } catch (cause: unknown) {
      setToast({
        kind: "err",
        text: interrupted(cause)
          ? `${message(cause)}；后端可能仍在写库，稍后刷新查看结果`
          : message(cause),
      });
    } finally {
      setBusy("");
    }
  };

  const analyzePage = async () => {
    setBusy("analyze");
    setToast(null);
    try {
      const result = await api.qualityAnalyze(10);
      if (result.aborted) {
        setToast({
          kind: "err",
          text: `分析引擎不可用，检查 STUDIO_ANALYZER 或依赖：${result.reason || "未返回原因"}`,
        });
        return;
      }
      setToast({
        kind: "ok",
        text: `已分析 ${result.analyzed} 条（publish ${result.publish} / maybe ${result.maybe} / skip ${result.skip} / 失败 ${result.failed}）`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const refineItem = async (item: Item) => {
    setBusy(`refine-${item.id}`);
    setToast(null);
    try {
      const draft = await api.refineItem(item.id);
      setToast({ kind: "ok", text: `二次加工完成：草稿 #${draft.id}（score ${draft.score}）` });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const toggleDetail = async (item: Item) => {
    if (expanded === item.id) {
      setExpanded(null);
      setDetail(null);
      return;
    }
    setExpanded(item.id);
    setDetail(null);
    setDetailError("");
    setReport(null);
    setReportError("");
    try {
      const loaded = await api.item(item.id);
      setDetail(loaded);
      setSelectedMedia((previous) => ({
        ...previous,
        [item.id]: imagePairs(loaded).map((pair) => pair.remote),
      }));
      try {
        setReport(await api.qualityReport(item.id));
      } catch {
        setReport(null); // 还没分析过就是 404，不算错误
      }
    } catch (cause: unknown) {
      setDetailError(message(cause));
    }
  };

  const createDraft = async (item: Item) => {
    setBusy(`draft-${item.id}`);
    setToast(null);
    try {
      const draft = await api.createDraft(item.id);
      setToast({ kind: "ok", text: `草稿 #${draft.id} 已生成（score ${draft.score}）` });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const toggleImage = (itemId: number, url: string) => {
    setSelectedMedia((previous) => {
      const current = previous[itemId] ?? [];
      return {
        ...previous,
        [itemId]: current.includes(url)
          ? current.filter((entry) => entry !== url)
          : [...current, url],
      };
    });
  };

  const distributeItem = async (
    item: Item,
    target: "x" | "qq" | "xhs",
    publishNow = false,
  ) => {
    const label = target === "xhs" ? "小红书" : target === "qq" ? "QQ 频道" : "X";
    if (publishNow) {
      const count = (selectedMedia[item.id] ?? imageMedia(item)).length;
      const ok = window.confirm(
        `将用 agent 文案立即发布到${label}（${count} 张图），发布后不可撤回。确认？`,
      );
      if (!ok) return;
    }
    setBusy(`dist-${item.id}-${target}`);
    setToast(null);
    try {
      const row = await api.createDistribution(
        item.id,
        target,
        undefined,
        selectedMedia[item.id],
        undefined,
        publishNow,
      );
      if (publishNow) {
        setToast({
          kind: "info",
          text:
            row.status === "queued"
              ? `${label} #${row.id} 已加入发布队列，后台生成文案并发布；可在「分发」页看进度。`
              : `${label}状态：${row.status}${row.error ? `（${row.error}）` : ""}`,
        });
        await load();
        return;
      }
      if (target === "xhs") {
        setXhsDraft(row);
        setToast({
          kind: "info",
          text: `小红书草稿 #${row.id} 已生成：确认标题与正文后再发布。`,
        });
        await load();
        return;
      }
      setToast({
        kind: "ok",
        text: `分发草稿 #${row.id} 已生成（${label}）：去「分发」页检查文案后审核。`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const publishXhsDraft = async () => {
    if (!xhsDraft) return;
    setBusy(`xhs-pub-${xhsDraft.id}`);
    setToast(null);
    try {
      await api.approveDistribution(xhsDraft.id);
      const row = await api.publishDistribution(xhsDraft.id);
      setToast({
        kind: row.status === "published" ? (row.mode === "live" ? "ok" : "info") : "err",
        text:
          row.status === "published"
            ? `小红书${row.mode === "live" ? "已发布" : " dry-run 演练"}${
                row.remote_url ? ` · ${row.remote_url}` : ""
              }`
            : `小红书状态：${row.status}${row.error ? `（${row.error}）` : ""}`,
      });
      setXhsDraft(null);
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
      setXhsDraft(null);
    } finally {
      setBusy("");
    }
  };

  const discardXhsDraft = async () => {
    if (!xhsDraft) return;
    setBusy(`xhs-del-${xhsDraft.id}`);
    setToast(null);
    try {
      await api.deleteDistribution(xhsDraft.id);
      setXhsDraft(null);
      setToast({ kind: "ok", text: `草稿 #${xhsDraft.id} 已删除` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">采集</h1>
        <p className="mt-1 text-sm text-neutral-500">
          图片瀑布流：默认只看有图素材，点图放大。正文、质量报告和出稿操作收进「详情 / 文案」。
        </p>
      </header>

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatusCard label="总素材" value={error ? "—" : (stats?.total ?? "—")} hint="items" />
        <StatusCard label="今日新增" value={error ? "—" : (stats?.today ?? "—")} hint="first_seen_at 今天" />
        <StatusCard label="搜索来源" value={error ? "—" : (stats?.by_source?.search ?? "—")} hint="source=search" />
        <StatusCard label="用户时间线" value={error ? "—" : (stats?.by_source?.users ?? "—")} hint="source=users" />
      </section>

      <section className="flex flex-wrap items-end gap-2 rounded-lg border border-neutral-800 bg-neutral-900/50 p-3">
        <div className="min-w-40 flex-1">
          <Field label="搜索素材（300ms 防抖）">
            <input
              value={queryText}
              onChange={(event) => resetAnd(() => setQueryText(event.target.value))}
              placeholder="正文 / 作者"
            />
          </Field>
        </div>
        <Field label="来源">
          <select value={source} onChange={(event) => resetAnd(() => setSource(event.target.value))}>
            <option value="">全部</option>
            <option value="search">搜索</option>
            <option value="users">用户时间线</option>
          </select>
        </Field>
        <Field label="状态">
          <select value={status} onChange={(event) => resetAnd(() => setStatus(event.target.value))}>
            <option value="">全部</option>
            <option value="new">新素材</option>
            <option value="drafted">已出稿</option>
          </select>
        </Field>
        <Field label="裁决">
          <select value={verdict} onChange={(event) => resetAnd(() => setVerdict(event.target.value))}>
            <option value="">全部</option>
            <option value="publish">publish</option>
            <option value="maybe">maybe</option>
            <option value="skip">skip</option>
          </select>
        </Field>
        <Field label="最低分">
          <input
            value={minQuality}
            onChange={(event) => resetAnd(() => setMinQuality(event.target.value))}
            inputMode="numeric"
            className="w-20"
            placeholder="65"
          />
        </Field>
        <Field label="时间">
          <select value={range} onChange={(event) => resetAnd(() => setRange(event.target.value))}>
            <option value="all">全部</option>
            <option value="today">今天</option>
            <option value="7d">近 7 天</option>
          </select>
        </Field>
        <Field label="每页">
          <select
            value={limit}
            onChange={(event) => resetAnd(() => setLimit(Number(event.target.value)))}
          >
            {PAGE_SIZES.map((size) => (
              <option key={size} value={size}>
                {size}
              </option>
            ))}
          </select>
        </Field>
        <label className="flex items-center gap-2 pb-2 text-sm text-neutral-300">
          <input
            type="checkbox"
            className="h-4 w-4 min-h-0 shrink-0"
            checked={hasImage}
            onChange={(event) => resetAnd(() => setHasImage(event.target.checked))}
          />
          只看有图
        </label>
        <button
          type="button"
          onClick={() => void load()}
          className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
        >
          刷新
        </button>
        <button
          type="button"
          disabled={busy !== ""}
          onClick={() => void analyzePage()}
          className="rounded-md border border-violet-800/70 bg-violet-950/40 px-3 py-1.5 text-sm text-violet-200 hover:border-violet-600 disabled:opacity-40"
          title="对本页最多 10 条未分析素材打分（每条 1 次模型调用）"
        >
          {busy === "analyze" ? "分析中…" : "分析本页素材"}
        </button>
      </section>

      <section className="grid gap-3 lg:grid-cols-2">
        <div className="flex flex-wrap items-end gap-2 rounded-lg border border-neutral-800 bg-neutral-900/50 p-3">
          <div className="min-w-40 flex-1">
            <Field label="立即采集一轮（configs/search-keywords.txt）">
              <input
                value={keyword}
                onChange={(event) => setKeyword(event.target.value)}
                placeholder="单次关键词"
              />
            </Field>
          </div>
          <button
            type="button"
            disabled={busy !== ""}
            onClick={() => void runJob("browse-search")}
            className="rounded-md border border-sky-800/70 bg-sky-950/40 px-3 py-1.5 text-sm text-sky-200 hover:border-sky-600"
          >
            {busy === "browse-search" ? "采集中…" : "一键采集"}
          </button>
          <button
            type="button"
            disabled={busy !== "" || !keyword.trim()}
            onClick={() => void searchNow()}
            className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
          >
            {busy === "search" ? "搜索中…" : "只搜这个词"}
          </button>
          {busy === "browse-search" || busy === "search" ? (
            <p className="w-full text-xs text-amber-300/90">采集约需 1–3 分钟，请勿关闭页面</p>
          ) : null}
        </div>

        <div className="flex flex-wrap items-end gap-2 rounded-lg border border-neutral-800 bg-neutral-900/50 p-3">
          <div className="min-w-40 flex-1">
            <Field label="账号（每行一个）" hint="configs/twitter-users.txt 或手填">
              <textarea
                rows={2}
                value={usersText}
                onChange={(event) => setUsersText(event.target.value)}
                placeholder={"ai2chiuo\nliyue_ai"}
              />
            </Field>
          </div>
          <button
            type="button"
            disabled={busy !== ""}
            onClick={() => void runJob("browse-users")}
            className="rounded-md border border-sky-800/70 bg-sky-950/40 px-3 py-1.5 text-sm text-sky-200 hover:border-sky-600"
          >
            {busy === "browse-users" ? "采集中…" : "采集名单"}
          </button>
          <button
            type="button"
            disabled={busy !== ""}
            onClick={() => void browseUsers()}
            className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
          >
            {busy === "users" ? "采集中…" : "采这几个账号"}
          </button>
          {busy === "browse-users" || busy === "users" ? (
            <p className="w-full text-xs text-amber-300/90">采集约需 1–3 分钟，请勿关闭页面</p>
          ) : null}
        </div>
      </section>

      <section>
        {error ? (
          <ErrorState detail={error} onRetry={() => void load()} />
        ) : null}

        {error ? null : loading && data.items.length === 0 ? (
          <div className="space-y-2">
            {[0, 1, 2].map((row) => (
              <div key={row} className="h-20 animate-pulse rounded-lg border border-neutral-800 bg-neutral-900/60" />
            ))}
          </div>
        ) : data.items.length === 0 ? (
          <EmptyState text="还没有素材：点「一键采集」或等调度 / CLI 采集；也可以只搜一个关键词。" />
        ) : (
          <div className="collect-masonry">
            {data.items.map((item) => (
              <article key={item.id} className="collect-item">
                <div className="collect-item-row">
                  <div className="collect-item-content">
                    {imageMedia(item)[0] ? (
                      <button
                        type="button"
                        className="collect-item-preview-trigger"
                        aria-label={`放大查看素材图片，作者 ${item.author || "未知"}`}
                        onClick={(event) => {
                          previewTriggerRef.current = event.currentTarget;
                          setPreviewImage(imageMedia(item)[0]);
                        }}
                      >
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={imageMedia(item)[0]}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="collect-item-image"
                        />
                        {imageMedia(item).length > 1 ? (
                          <span className="collect-image-count">
                            {imageMedia(item).length} 图
                          </span>
                        ) : null}
                        {(item.media ?? []).some((url) => url.includes("video.twimg.com")) ? (
                          <span className="collect-image-flag">视频</span>
                        ) : null}
                        <span className="collect-image-hint" aria-hidden="true">放大</span>
                      </button>
                    ) : (
                      <div className="collect-item-image collect-item-image-empty">
                        无图
                      </div>
                    )}
                    <button
                      type="button"
                      onClick={() => void toggleDetail(item)}
                      aria-expanded={expanded === item.id}
                      className="collect-item-copy-toggle text-left"
                    >
                      <div className="collect-item-copy">
                        <div className="collect-item-byline">
                          <span className="collect-item-author">@{item.author || "—"}</span>
                          <span title={fullTime(item.published_at)}>
                            {relativeTime(item.published_at)}
                          </span>
                        </div>
                        <div className="collect-item-badges">
                          <Badge tone={item.status === "drafted" ? "info" : "muted"}>
                            {item.status}
                          </Badge>
                          {item.quality_total !== null ? (
                            <Badge
                              tone={
                                item.quality_verdict === "publish"
                                  ? "ok"
                                  : item.quality_verdict === "maybe"
                                    ? "warn"
                                    : "muted"
                              }
                            >
                              {Math.round(item.quality_total)} · {item.quality_verdict}
                            </Badge>
                          ) : null}
                          {Object.entries(item.distributions ?? {}).map(([target, status]) => {
                            const meta = DIST_STATUS[status] ?? {
                              label: status,
                              tone: "muted" as BadgeTone,
                            };
                            return (
                              <Badge key={target} tone={meta.tone}>
                                {TARGET_LABEL[target] ?? target} · {meta.label}
                              </Badge>
                            );
                          })}
                        </div>
                        <p
                          className={`collect-item-text ${
                            expanded === item.id ? "whitespace-pre-wrap" : "line-clamp-4"
                          }`}
                        >
                          {item.text}
                        </p>
                        <div className="collect-item-metrics tabular-nums">
                          <span>浏览 {item.metrics?.views ?? 0}</span>
                          <span>喜欢 {item.metrics?.likes ?? 0}</span>
                          <span>回复 {item.metrics?.replies ?? 0}</span>
                          <span>转推 {item.metrics?.retweets ?? 0}</span>
                        </div>
                        {item.query ? (
                          <div className="collect-item-source">来源：{item.query}</div>
                        ) : null}
                      </div>
                    </button>
                  </div>

                  <div className="collect-item-actions">
                    <button
                      type="button"
                      onClick={() => void toggleDetail(item)}
                      aria-expanded={expanded === item.id}
                      className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500"
                    >
                      {expanded === item.id ? "收起" : "详情 / 文案"}
                    </button>
                    {item.url ? (
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="collect-item-source-link"
                        title="打开原帖"
                      >
                        原帖 ↗
                      </a>
                    ) : null}
                    {item.draft_id ? (
                      <Link
                        href="/drafts"
                        className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500"
                      >
                        查看草稿
                      </Link>
                    ) : (
                      <button
                        type="button"
                        disabled={busy === `draft-${item.id}`}
                        onClick={() => void createDraft(item)}
                        className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500"
                      >
                        {busy === `draft-${item.id}` ? "出稿中…" : "出稿"}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={
                        busy !== "" ||
                        imageMedia(item).length === 0 ||
                        distConfig?.allow_source_media === false ||
                        distConfig?.xhs_available === false ||
                        Boolean(item.distributions?.xhs)
                      }
                      title={
                        item.distributions?.xhs
                          ? "已分发到小红书，避免重复发布"
                          : distConfig?.xhs_hint || "生成文案后立即发到小红书"
                      }
                      onClick={() => void distributeItem(item, "xhs", true)}
                      className="rounded-md border border-rose-900/70 bg-rose-950/30 px-2 py-1 text-xs text-rose-200 hover:border-rose-600 disabled:opacity-40"
                    >
                      {busy === `dist-${item.id}-xhs` ? "发布中…" : "小红书直发"}
                    </button>
                    <button
                      type="button"
                      disabled={
                        busy !== "" ||
                        imageMedia(item).length === 0 ||
                        distConfig?.allow_source_media === false ||
                        distConfig?.qq_configured === false ||
                        Boolean(item.distributions?.qq)
                      }
                      title={
                        item.distributions?.qq
                          ? "已分发到 QQ 频道，避免重复发布"
                          : distConfig?.qq_hint || "生成文案后立即发到 QQ 频道"
                      }
                      onClick={() => void distributeItem(item, "qq", true)}
                      className="rounded-md border border-sky-900/70 bg-sky-950/30 px-2 py-1 text-xs text-sky-200 hover:border-sky-600 disabled:opacity-40"
                    >
                      {busy === `dist-${item.id}-qq` ? "发布中…" : "QQ 直发"}
                    </button>
                    {Object.keys(item.distributions ?? {}).length > 0 ? (
                      <Link
                        href="/distribute"
                        className="rounded-md border border-neutral-800 px-2 py-1 text-xs text-neutral-400 hover:border-neutral-600"
                      >
                        分发记录
                      </Link>
                    ) : null}
                  </div>
                </div>

                {expanded === item.id ? (
                  <div id={`item-detail-${item.id}`} className="collect-item-detail border-t border-neutral-800/70 bg-neutral-950/40 px-4 py-3 text-sm">
                    {detailError ? (
                      <div className="text-red-400">{detailError}</div>
                    ) : detail === null ? (
                      <div className="text-neutral-500">加载详情…</div>
                    ) : (
                      <div className="space-y-3">
                        <p className="whitespace-pre-wrap text-neutral-200">{detail.text}</p>
                        {imagePairs(detail).length > 0 ? (
                          <div className="flex flex-wrap gap-3">
                            {imagePairs(detail).map((pair, index) => {
                              const chosen = (selectedMedia[item.id] ?? []).includes(pair.remote);
                              return (
                                <label
                                  key={pair.remote}
                                  className={`flex flex-col gap-1 rounded-md border p-1 text-xs ${
                                    chosen
                                      ? "border-emerald-700/70 bg-emerald-950/20"
                                      : "border-neutral-800"
                                  }`}
                                >
                                  <a
                                    href={pair.display}
                                    target="_blank"
                                    rel="noreferrer"
                                    aria-label={`打开素材图片 ${index + 1}`}
                                  >
                                    {/* eslint-disable-next-line @next/next/no-img-element */}
                                    <img
                                      src={pair.display}
                                      alt=""
                                      width={192}
                                      height={144}
                                      loading="lazy"
                                      referrerPolicy="no-referrer"
                                      className="collect-detail-image"
                                    />
                                  </a>
                                  <span className="flex items-center gap-1 text-neutral-400">
                                    <input
                                      type="checkbox"
                                      checked={chosen}
                                      onChange={() => toggleImage(item.id, pair.remote)}
                                    />
                                    选图 {index + 1}
                                  </span>
                                </label>
                              );
                            })}
                          </div>
                        ) : detail.media.length > 0 ? (
                          <div className="text-xs text-neutral-500">
                            该素材只有视频（{detail.media.length} 个），点「↗ 原帖」观看。
                          </div>
                        ) : null}
                        <div className="flex flex-wrap items-center gap-2 rounded-md border border-neutral-800 bg-neutral-900/40 p-2 text-xs">
                          {Object.entries(item.distributions ?? {}).map(([target, status]) => {
                            const meta = DIST_STATUS[status] ?? {
                              label: status,
                              tone: "muted" as BadgeTone,
                            };
                            return (
                              <Badge key={target} tone={meta.tone}>
                                {TARGET_LABEL[target] ?? target} · {meta.label}
                              </Badge>
                            );
                          })}
                          <span className="text-neutral-400">分发到：</span>
                          <button
                            type="button"
                            disabled={
                              Boolean(busy) ||
                              distConfig?.allow_source_media === false ||
                              Boolean(item.distributions?.x)
                            }
                            onClick={() => void distributeItem(item, "x")}
                            className="rounded-md border border-neutral-700 px-2 py-1 text-neutral-200 hover:border-neutral-500 disabled:opacity-40"
                          >
                            {busy === `dist-${item.id}-x` ? "生成中…" : "X"}
                          </button>
                          <button
                            type="button"
                            disabled={
                              Boolean(busy) ||
                              distConfig?.allow_source_media === false ||
                              distConfig?.qq_configured === false ||
                              Boolean(item.distributions?.qq)
                            }
                            title={distConfig?.qq_hint || undefined}
                            onClick={() => void distributeItem(item, "qq")}
                            className="rounded-md border border-neutral-700 px-2 py-1 text-neutral-200 hover:border-neutral-500 disabled:opacity-40"
                          >
                            {busy === `dist-${item.id}-qq` ? "生成中…" : "QQ 草稿"}
                          </button>
                          <button
                            type="button"
                            disabled={
                              Boolean(busy) ||
                              distConfig?.allow_source_media === false ||
                              distConfig?.qq_configured === false ||
                              Boolean(item.distributions?.qq)
                            }
                            title={distConfig?.qq_hint || "生成文案后立即发到 QQ 频道"}
                            onClick={() => void distributeItem(item, "qq", true)}
                            className="rounded-md border border-sky-900/70 bg-sky-950/30 px-2 py-1 text-sky-200 hover:border-sky-600 disabled:opacity-40"
                          >
                            QQ 直发
                          </button>
                          <button
                            type="button"
                            disabled={
                              Boolean(busy) ||
                              distConfig?.allow_source_media === false ||
                              distConfig?.xhs_available === false ||
                              Boolean(item.distributions?.xhs)
                            }
                            title={distConfig?.xhs_hint || undefined}
                            onClick={() => void distributeItem(item, "xhs")}
                            className="rounded-md border border-rose-900/70 bg-rose-950/30 px-2 py-1 text-rose-200 hover:border-rose-600 disabled:opacity-40"
                          >
                            {busy === `dist-${item.id}-xhs` ? "生成中…" : "小红书草稿"}
                          </button>
                          <button
                            type="button"
                            disabled={
                              Boolean(busy) ||
                              distConfig?.allow_source_media === false ||
                              distConfig?.xhs_available === false ||
                              Boolean(item.distributions?.xhs)
                            }
                            title={distConfig?.xhs_hint || "生成文案后立即发到小红书"}
                            onClick={() => void distributeItem(item, "xhs", true)}
                            className="rounded-md border border-rose-700/70 bg-rose-900/40 px-2 py-1 text-rose-100 hover:border-rose-500 disabled:opacity-40"
                          >
                            小红书直发
                          </button>
                          {distConfig && !distConfig.qq_configured ? (
                            <span className="text-neutral-500">QQ 未配置：{distConfig.qq_hint}</span>
                          ) : null}
                          {distConfig && !distConfig.xhs_available ? (
                            <span className="text-neutral-500">小红书未连接：{distConfig.xhs_hint}</span>
                          ) : null}
                          {distConfig && !distConfig.x_live ? (
                            <span className="text-amber-400/90">X 当前 dry-run，分发只演练</span>
                          ) : null}
                        </div>

                        {xhsDraft && xhsDraft.item_id === item.id ? (
                          <div className="rounded-md border border-rose-900/60 bg-rose-950/20 p-3 text-xs">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge tone="info">小红书草稿 #{xhsDraft.id}</Badge>
                              <span className="text-neutral-400">
                                已选 {xhsDraft.media_urls.length} 张图
                              </span>
                            </div>
                            <p className="mt-2 text-sm font-medium text-neutral-100">
                              {xhsDraft.title || "（无标题）"}
                            </p>
                            <p className="mt-1 whitespace-pre-wrap text-neutral-200">
                              {xhsDraft.caption}
                            </p>
                            {xhsDraft.tags.length > 0 ? (
                              <p className="mt-1 text-rose-300">
                                {xhsDraft.tags.map((tag) => `#${tag}`).join(" ")}
                              </p>
                            ) : null}
                            <div className="mt-2 flex flex-wrap gap-2">
                              <button
                                type="button"
                                disabled={Boolean(busy)}
                                onClick={() => void publishXhsDraft()}
                                className="rounded-md border border-rose-800/70 bg-rose-900/40 px-3 py-1 text-rose-100 hover:border-rose-500 disabled:opacity-40"
                              >
                                {busy === `xhs-pub-${xhsDraft.id}` ? "发布中…" : "确认发布"}
                              </button>
                              <button
                                type="button"
                                disabled={Boolean(busy)}
                                onClick={() => void discardXhsDraft()}
                                className="rounded-md border border-neutral-800 px-3 py-1 text-neutral-400 hover:border-neutral-600 disabled:opacity-40"
                              >
                                {busy === `xhs-del-${xhsDraft.id}` ? "删除中…" : "删除草稿"}
                              </button>
                              <Link
                                href="/distribute"
                                className="rounded-md border border-neutral-800 px-3 py-1 text-neutral-300 hover:border-neutral-600"
                              >
                                去分发页编辑
                              </Link>
                            </div>
                          </div>
                        ) : null}
                        <div className="flex flex-wrap gap-4 text-xs text-neutral-500">
                          <span>采集来源：{detail.query || "—"}</span>
                          <span>首次见到：{fullTime(detail.first_seen_at)}</span>
                          <span>发布：{fullTime(detail.published_at)}</span>
                          <span>状态：{detail.status}</span>
                        </div>
                        {detail.drafts.length > 0 ? (
                          <div className="text-xs text-neutral-400">
                            草稿：
                            {detail.drafts.map((draft) => (
                              <span key={draft.id} className="ml-2">
                                #{draft.id} {draft.status}（score {draft.score}）
                              </span>
                            ))}
                          </div>
                        ) : null}
                        {report ? (
                          <div className="rounded-md border border-neutral-800 bg-neutral-900/40 p-3">
                            <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-400">
                              <Badge
                                tone={
                                  report.verdict === "publish"
                                    ? "ok"
                                    : report.verdict === "maybe"
                                      ? "warn"
                                      : "muted"
                                }
                              >
                                {report.verdict}
                              </Badge>
                              <span className="tabular-nums text-neutral-200">总分 {report.total}</span>
                              <span className="text-neutral-500">
                                analyzer={report.analyzer || "—"} · model={report.model || "—"}
                              </span>
                            </div>
                            <div className="mt-2 grid gap-1 text-xs text-neutral-400 sm:grid-cols-2">
                              {(
                                [
                                  ["传播性", report.virality],
                                  ["热度", report.heat],
                                  ["新颖度", report.novelty],
                                  ["受众契合", report.audience_fit],
                                  ["风险", report.risk],
                                ] as [string, number][]
                              ).map(([label, value]) => (
                                <div key={label} className="flex items-center gap-2">
                                  <span className="w-16 shrink-0">{label}</span>
                                  <div className="h-1.5 flex-1 rounded bg-neutral-800">
                                    <div
                                      className={`h-1.5 rounded ${
                                        label === "风险" ? "bg-red-700" : "bg-sky-700"
                                      }`}
                                      style={{ width: `${value}%` }}
                                    />
                                  </div>
                                  <span className="w-8 text-right tabular-nums">{value}</span>
                                </div>
                              ))}
                            </div>
                            <p className="mt-2 text-xs text-neutral-300">{report.reason}</p>
                            <p className="mt-1 text-xs text-neutral-500">
                              角度：{report.angle || "—"} · 钩子：{report.hook || "—"}
                            </p>
                            <div className="mt-2 flex items-center gap-2">
                              {item.draft_id ? (
                                <Link
                                  href="/drafts"
                                  className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500"
                                >
                                  查看草稿
                                </Link>
                              ) : (
                                <button
                                  type="button"
                                  disabled={
                                    busy === `refine-${item.id}` ||
                                    report.verdict !== "publish" ||
                                    report.total < 65
                                  }
                                  onClick={() => void refineItem(item)}
                                  title={
                                    report.verdict !== "publish"
                                      ? "只有 publish 才允许二次加工"
                                      : report.total < 65
                                        ? "总分低于阈值 65"
                                        : undefined
                                  }
                                  className="rounded-md border border-violet-800/70 px-2 py-1 text-xs text-violet-200 hover:border-violet-600 disabled:opacity-40"
                                >
                                  {busy === `refine-${item.id}` ? "加工中…" : "二次加工出稿"}
                                </button>
                              )}
                            </div>
                          </div>
                        ) : (
                          <p className="text-xs text-neutral-500">
                            {reportError || "这条素材还没有质量报告：点工具栏「分析本页素材」。"}
                          </p>
                        )}

                        <details className="text-xs text-neutral-500">
                          <summary className="cursor-pointer">指标 JSON</summary>
                          <pre className="mt-1 overflow-auto rounded bg-neutral-900 p-2 text-[11px]">
                            {JSON.stringify(detail.metrics, null, 2)}
                          </pre>
                        </details>
                      </div>
                    )}
                  </div>
                ) : null}
              </article>
            ))}
          </div>
        )}

        {!error && data.total > 0 ? (
          <div className="mt-4">
            <Pagination
              total={data.total}
              limit={limit}
              offset={offset}
              loading={loading}
              onOffsetChange={setOffset}
              onLimitChange={setLimit}
            />
          </div>
        ) : null}
      </section>

      <dialog
        ref={previewDialogRef}
        className="image-preview-dialog"
        aria-labelledby="image-preview-title"
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            previewDialogRef.current?.close();
          }
        }}
        onCancel={(event) => {
          event.preventDefault();
          event.currentTarget.close();
        }}
        onClose={() => {
          setPreviewImage(null);
          previewTriggerRef.current?.focus();
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            event.currentTarget.close();
          }
        }}
      >
        <div className="image-preview-toolbar">
          <h2 id="image-preview-title">图片预览</h2>
          <button
            type="button"
            autoFocus
            className="image-preview-close"
            onClick={() => previewDialogRef.current?.close()}
          >
            关闭
          </button>
        </div>
        {previewImage ? (
          <div className="image-preview-canvas">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={previewImage}
              alt="素材图片预览"
              referrerPolicy="no-referrer"
              className="image-preview-image"
            />
          </div>
        ) : null}
      </dialog>

      <Toast message={toast?.text ?? ""} kind={toast?.kind ?? "info"} onClose={() => setToast(null)} />
    </div>
  );
}
