"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge, type BadgeTone } from "@/components/Badge";
import { Pagination } from "@/components/Pagination";
import { DataTable } from "@/components/DataTable";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { EngageQueueRow, Engagement, FeedPreview } from "@/lib/types";

const SOURCE_LABEL: Record<string, string> = {
  following: "关注",
  "for-you": "推荐",
  list: "列表",
  keyword: "关键词",
  mention: "提及",
};

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

function scoreTone(score: number): BadgeTone {
  if (score >= 60) return "ok";
  if (score >= 40) return "info";
  return "muted";
}

export default function EngagePage() {
  const [queue, setQueue] = useState<EngageQueueRow[]>([]);
  const [queueTotal, setQueueTotal] = useState(0);
  const [feed, setFeed] = useState<FeedPreview | null>(null);
  const [records, setRecords] = useState<Engagement[]>([]);
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [drafts, setDrafts] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [loadingQueue, setLoadingQueue] = useState(true);
  const [loadingFeed, setLoadingFeed] = useState(false);
  const [loadingRecords, setLoadingRecords] = useState(true);
  const [queueError, setQueueError] = useState("");
  const [feedError, setFeedError] = useState("");
  const [recordsError, setRecordsError] = useState("");
  const [syncInfo, setSyncInfo] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const loadQueue = useCallback(async () => {
    setLoadingQueue(true);
    setQueueError("");
    try {
      const page = await api.engageQueue({ status: "queued", limit: 50 });
      setQueue(page.items);
      setQueueTotal(page.total);
    } catch (cause: unknown) {
      setQueueError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingQueue(false);
    }
  }, []);

  const loadFeed = useCallback(async (refresh = false) => {
    setLoadingFeed(true);
    setFeedError("");
    try {
      setFeed(await api.engageFeed({ refresh, limit: 10 }));
    } catch (cause: unknown) {
      setFeedError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingFeed(false);
    }
  }, []);

  const loadRecords = useCallback(async () => {
    setLoadingRecords(true);
    setRecordsError("");
    try {
      const page = await api.engagements({ limit, offset });
      setRecords(page.items);
      setTotal(page.total);
    } catch (cause: unknown) {
      setRecordsError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoadingRecords(false);
    }
  }, [limit, offset]);

  useEffect(() => {
    void loadQueue();
    void loadRecords();
  }, [loadQueue, loadRecords]);

  const sync = async () => {
    setBusy("sync");
    setToast(null);
    setSyncInfo("");
    try {
      const result = await api.syncEngageQueue(10, 2);
      setSyncInfo(
        `扫描 ${result.fetched} 条，保留 ${result.kept}，入队 ${result.queued}，` +
          `过期 ${result.expired}，补上下文 ${result.enriched}` +
          (Object.keys(result.errors).length
            ? `；失败源：${Object.keys(result.errors).join("、")}`
            : ""),
      );
      await loadQueue();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy(null);
    }
  };

  const approve = async (row: EngageQueueRow) => {
    const text = (drafts[row.id] ?? "").trim();
    setBusy(`q:${row.id}`);
    setToast(null);
    try {
      const result = await api.approveQueue(row.id, text);
      setToast({
        kind: result.mode === "live" ? "ok" : "info",
        text: `已记录回复，mode=${result.mode}`,
      });
      setDrafts((previous) => {
        const next = { ...previous };
        delete next[row.id];
        return next;
      });
      await Promise.all([loadQueue(), loadRecords()]);
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy(null);
    }
  };

  const reject = async (row: EngageQueueRow) => {
    setBusy(`q:${row.id}`);
    setToast(null);
    try {
      await api.rejectQueue(row.id);
      await loadQueue();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">互动</h1>
          <p className="mt-1 text-sm text-neutral-500">
            从首页信息流发现值得回的帖子 → 打分入队 → 你点通过才发送。点赞 / 转推 / 关注 / 私信一律不做。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={loadingFeed || busy !== null}
            onClick={() => void loadFeed(true)}
            className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
          >
            {loadingFeed ? "扫描中…" : "刷新信息流"}
          </button>
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void sync()}
            className="rounded-md border border-neutral-700 bg-neutral-800 px-3 py-1.5 text-sm hover:border-neutral-500"
          >
            {busy === "sync" ? "入队中…" : "扫描并入队"}
          </button>
        </div>
      </header>

      {syncInfo ? <p className="text-xs text-neutral-400">{syncInfo}</p> : null}

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">
          {loadingQueue && queue.length === 0
            ? "待发队列（加载中…）"
            : `待发队列（${queueTotal}）`}
        </h2>
        {queueError ? (
          <ErrorState detail={queueError} onRetry={() => void loadQueue()} />
        ) : loadingQueue && queue.length === 0 ? (
          <div className="rounded-lg border border-neutral-800 bg-neutral-900/40 px-4 py-6 text-sm text-neutral-400">
            正在读取队列…
          </div>
        ) : queue.length === 0 ? (
          <EmptyState text="队列为空。点「扫描并入队」从信息流里挑一批。" />
        ) : (
          <div className="space-y-3">
            {queue.map((row) => {
              const text = drafts[row.id] ?? "";
              return (
                <article
                  key={row.id}
                  className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4"
                >
                  <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                    <Badge tone={scoreTone(row.score)}>{row.score.toFixed(1)}</Badge>
                    <Badge tone="muted">{SOURCE_LABEL[row.source] ?? row.source}</Badge>
                    <span>@{row.author}</span>
                    <span>{row.age_minutes} 分钟前</span>
                    <a
                      href={row.url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-sky-400 hover:underline"
                    >
                      原帖
                    </a>
                  </div>
                  <p className="mt-2 text-xs text-neutral-500">{row.reason}</p>
                  <p className="mt-2 whitespace-pre-wrap text-sm text-neutral-100">{row.text}</p>
                  {row.context.length > 0 ? (
                    <details className="mt-2 text-xs text-neutral-500">
                      <summary className="cursor-pointer">已有回复（生成时会避开）</summary>
                      <ul className="mt-1 list-disc space-y-1 pl-5">
                        {row.context.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </details>
                  ) : null}
                  <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                    <input
                      value={text}
                      onChange={(event) =>
                        setDrafts((previous) => ({ ...previous, [row.id]: event.target.value }))
                      }
                      placeholder="留空 = 按原帖生成；4–80 字，不带链接 / @"
                    />
                    <button
                      type="button"
                      disabled={busy === `q:${row.id}`}
                      onClick={() => void approve(row)}
                      className="shrink-0 rounded-md border border-neutral-700 bg-neutral-800 px-4 py-1.5 text-sm hover:border-neutral-500"
                    >
                      {busy === `q:${row.id}` ? "提交中…" : "通过并发送"}
                    </button>
                    <button
                      type="button"
                      disabled={busy === `q:${row.id}`}
                      onClick={() => void reject(row)}
                      className="shrink-0 rounded-md border border-neutral-800 px-3 py-1.5 text-sm text-neutral-400 hover:border-neutral-600"
                    >
                      跳过
                    </button>
                  </div>
                </article>
              );
            })}
            {queueTotal > queue.length ? (
              <p className="text-xs text-neutral-500">只显示前 {queue.length} 条。</p>
            ) : null}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">信息流预览</h2>
        {feedError ? (
          <ErrorState detail={feedError} onRetry={() => void loadFeed(false)} />
        ) : !feed ? (
          <div className="rounded-lg border border-neutral-800 bg-neutral-900/40 px-4 py-6 text-sm text-neutral-400">
            还没扫描。点右上角「刷新信息流」看当前按分数排好的候选（约 30 秒）。
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
              <span>{formatTime(feed.generated_at)}</span>
              <span>来源：{feed.sources.join("、") || "—"}</span>
              <span>抓取 {feed.fetched}</span>
              <span>保留 {feed.kept}</span>
              <span>阈值 {feed.min_score}</span>
              {Object.entries(feed.skipped).map(([reason, count]) => (
                <Badge key={reason} tone="muted">
                  {reason} {count}
                </Badge>
              ))}
              {Object.entries(feed.errors).map(([source, reason]) => (
                <Badge key={source} tone="err">
                  {source} {reason}
                </Badge>
              ))}
            </div>
            {feed.candidates.length === 0 ? (
              <EmptyState text="这一轮没有达到阈值的帖子。" />
            ) : (
              <div className="space-y-2">
                {feed.candidates.map((item) => (
                  <article
                    key={item.tweet_id}
                    className="rounded-lg border border-neutral-800 bg-neutral-900/20 p-3"
                  >
                    <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                      <Badge tone={scoreTone(item.score)}>{item.score.toFixed(1)}</Badge>
                      <Badge tone="muted">{SOURCE_LABEL[item.source] ?? item.source}</Badge>
                      <span>@{item.author}</span>
                      <span>{item.age_minutes} 分钟前</span>
                      <a
                        href={item.url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sky-400 hover:underline"
                      >
                        原帖
                      </a>
                    </div>
                    <p className="mt-1 text-xs text-neutral-500">{item.reason}</p>
                    <p className="mt-1 line-clamp-3 text-sm text-neutral-200">{item.text}</p>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">
          {recordsError ? "互动记录" : `互动记录（${total}）`}
        </h2>
        {recordsError ? (
          <ErrorState detail={recordsError} onRetry={() => void loadRecords()} />
        ) : (
          <>
            <div className="mb-3">
              <Pagination
                total={total}
                limit={limit}
                offset={offset}
                loading={loadingRecords || busy !== null}
                onOffsetChange={setOffset}
                onLimitChange={setLimit}
              />
            </div>
            <DataTable<Engagement>
              columns={[
                { key: "id", header: "#", render: (row) => row.id, className: "tabular-nums" },
                { key: "target", header: "目标", render: (row) => `@${row.target}` },
                {
                  key: "body",
                  header: "回复",
                  render: (row) => <span className="whitespace-pre-wrap">{row.body}</span>,
                },
                {
                  key: "mode",
                  header: "模式",
                  render: (row) => (
                    <Badge tone={row.mode === "live" ? "ok" : "warn"}>{row.mode}</Badge>
                  ),
                },
                { key: "at", header: "时间", render: (row) => formatTime(row.created_at) },
              ]}
              rows={records}
              rowKey={(row) => row.id}
              empty="还没有互动记录"
            />
          </>
        )}
      </section>

      <Toast
        message={toast?.text ?? ""}
        kind={toast?.kind ?? "info"}
        onClose={() => setToast(null)}
      />
    </div>
  );
}
