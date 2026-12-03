"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/Badge";
import { Pagination } from "@/components/Pagination";
import { DataTable } from "@/components/DataTable";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { Draft, Publish } from "@/lib/types";

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

export default function PublishPage() {
  const [queue, setQueue] = useState<Draft[]>([]);
  const [records, setRecords] = useState<Publish[]>([]);
  const [total, setTotal] = useState(0);
  const [noImage, setNoImage] = useState(0);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [queueLimit, setQueueLimit] = useState(20);
  const [queueOffset, setQueueOffset] = useState(0);
  const [queueTotal, setQueueTotal] = useState(0);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [loadError, setLoadError] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [approved, published, status] = await Promise.all([
        api.drafts({ status: "approved", limit: queueLimit, offset: queueOffset }),
        api.publishes({ limit, offset }),
        api.status(),
      ]);
      setQueue(approved.items);
      setQueueTotal(approved.total);
      setRecords(published.items);
      setTotal(published.total);
      setNoImage(status.approved_no_image);
    } catch (cause: unknown) {
      setLoadError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [limit, offset, queueLimit, queueOffset]);

  useEffect(() => {
    void load();
  }, [load]);

  const publish = async (draft: Draft) => {
    setBusyId(draft.id);
    setToast(null);
    try {
      const record = await api.publishDraft(draft.id);
      setToast({
        kind: record.mode === "live" ? "ok" : "info",
        text: `草稿 #${draft.id} 已记录发布，mode=${record.mode}${
          record.tweet_url ? `（${record.tweet_url}）` : ""
        }`,
      });
      await load();
      // 当前页被发空了且不在第一页：回退一页，别让用户盯着空列表
      const pageFilled = queue.length > 1 || queueOffset === 0;
      if (!pageFilled) {
        setQueueOffset(Math.max(0, queueOffset - queueLimit));
      }
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">发布</h1>
        <p className="mt-1 text-sm text-neutral-500">
          状态机 draft → approved → published。dry-run 只写 dry_run 记录，不占真实配额，也不会发真帖。
        </p>
      </header>

      {loadError ? <ErrorState detail={loadError} onRetry={() => void load()} /> : null}

      {noImage > 0 ? (
        <div className="rounded-lg border border-amber-900/70 bg-amber-950/40 px-4 py-3 text-sm text-amber-200">
          有 <span className="tabular-nums font-medium">{noImage}</span> 条待发布草稿没有配图，
          当前策略不会自动发布（可在草稿页手动处理）。
        </div>
      ) : null}

      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="text-sm text-neutral-400">
            {loadError ? "待发布" : `待发布 ${queueTotal} 条`}
          </h2>
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-md border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:border-neutral-500"
          >
            刷新
          </button>
        </div>

        {loadError ? null : (
          <div className="mb-3">
            <Pagination
              total={queueTotal}
              limit={queueLimit}
              offset={queueOffset}
              loading={busyId !== null}
              pageSizes={[20, 50, 100]}
              onOffsetChange={setQueueOffset}
              onLimitChange={setQueueLimit}
            />
          </div>
        )}

        {loadError ? null : queue.length === 0 ? (
          <EmptyState text="没有 approved 的草稿。先去「草稿」页审核通过一条。" />
        ) : (
          <div className="space-y-3">
            {queue.map((draft) => (
              <article key={draft.id} className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4">
                <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                  <Badge tone="info">{draft.status}</Badge>
                  <span>#{draft.id}</span>
                  <span>素材 {draft.item_id}</span>
                  <span>score {draft.score}</span>
                  <span>配图 {draft.image_status}</span>
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm text-neutral-100">{draft.body}</p>
                <div className="mt-3">
                  <button
                    type="button"
                    disabled={busyId === draft.id || !draft.image_usable}
                    onClick={() => void publish(draft)}
                    title={
                      draft.image_usable
                        ? undefined
                        : "未配图，当前策略不允许自动发布（可到草稿页处理）"
                    }
                    className="rounded-md border border-sky-800/70 bg-sky-950/40 px-3 py-1.5 text-sm text-sky-200 hover:border-sky-600 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {busyId === draft.id ? "发布中…" : draft.image_usable ? "发布" : "未配图"}
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      <section>
        <div className="mb-2 flex flex-wrap items-baseline gap-2">
          <h2 className="text-sm text-neutral-400">
            {loadError ? "发布记录" : `发布记录（${total}）`}
          </h2>
          <span className="text-xs text-neutral-500">
            force 不检查 72 分钟间隔，只在你确认上一条没发出去时使用
          </span>
        </div>
        {loadError ? null : (
          <div className="mb-3">
            <Pagination
              total={total}
              limit={limit}
              offset={offset}
              loading={busyId !== null}
              onOffsetChange={setOffset}
              onLimitChange={setLimit}
            />
          </div>
        )}
        <DataTable<Publish>
          columns={[
            { key: "id", header: "#", render: (row) => row.id, className: "tabular-nums" },
            { key: "draft", header: "草稿", render: (row) => `#${row.draft_id}`, className: "whitespace-nowrap tabular-nums" },
            {
              key: "mode",
              header: "模式",
              render: (row) => (
                <Badge tone={row.mode === "live" ? "ok" : "warn"}>{row.mode}</Badge>
              ),
            },
            {
              key: "verified",
              header: "核对",
              render: (row) => (
                <span className="whitespace-nowrap">
                  {row.verified === null ? (
                    <span className="text-neutral-500">—</span>
                  ) : row.verified ? (
                    <Badge tone="ok">可见</Badge>
                  ) : row.pending ? (
                    <Badge tone="warn">待核对</Badge>
                  ) : (
                    <Badge tone="warn">未确认</Badge>
                  )}
                </span>
              ),
            },
            {
              key: "url",
              header: "tweet_url",
              render: (row) =>
                row.tweet_url ? (
                  <a
                    href={row.tweet_url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-sky-400 hover:underline"
                  >
                    {row.tweet_url}
                  </a>
                ) : (
                  "—"
                ),
            },
            { key: "at", header: "时间", render: (row) => formatTime(row.created_at) },
          ]}
          rows={records}
          rowKey={(row) => row.id}
          empty="还没有发布记录"
        />
      </section>

      <Toast
        message={toast?.text ?? ""}
        kind={toast?.kind ?? "info"}
        onClose={() => setToast(null)}
      />
    </div>
  );
}
