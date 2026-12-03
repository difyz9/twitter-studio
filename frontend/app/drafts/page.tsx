"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge, type BadgeTone } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Pagination } from "@/components/Pagination";
import { Field } from "@/components/Field";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { Draft } from "@/lib/types";

const STATUS_TONE: Record<string, BadgeTone> = {
  draft: "warn",
  approved: "info",
  published: "ok",
  unverified: "warn",
  published_pending_verify: "warn",
  failed: "err",
};

const STATUS_LABEL: Record<string, string> = {
  draft: "draft",
  approved: "approved",
  published: "published",
  unverified: "未确认",
  published_pending_verify: "待核对",
  failed: "failed",
};

const STYLE_LABEL: Record<string, string> = {
  choice: "二选一",
  tip: "干货",
  showcase: "作品展示",
  progress: "进度复盘",
  other: "其他",
};

export default function DraftsPage() {
  const [itemId, setItemId] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [reports, setReports] = useState<Record<number, { total: number; verdict: string; reason: string }>>({});
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [listError, setListError] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setListError("");
    try {
      const page = await api.drafts({
        status: statusFilter || undefined,
        limit,
        offset,
      });
      setDrafts(page.items);
      setTotal(page.total);
      try {
        const quality = await api.qualityReports({ limit: 200 });
        setReports(
          Object.fromEntries(
            quality.items.map((row) => [
              row.item_id,
              { total: row.total, verdict: row.verdict, reason: row.reason },
            ]),
          ),
        );
      } catch {
        setReports({}); // 报告拿不到不影响草稿列表
      }
    } catch (cause: unknown) {
      setListError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [statusFilter, limit, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const createDraft = async () => {
    const id = Number(itemId);
    if (!Number.isInteger(id) || id <= 0) {
      setToast({ kind: "err", text: "素材 id 必须是正整数" });
      return;
    }
    setBusy(true);
    setToast(null);
    try {
      const draft = await api.createDraft(id);
      setToast({
        kind: "ok",
        text: `草稿 #${draft.id} 已生成（配图 ${draft.image_status}，score ${draft.score}）`,
      });
      setItemId("");
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy(false);
    }
  };

  const approve = async (draft: Draft) => {
    setBusy(true);
    try {
      await api.approveDraft(draft.id);
      setToast({ kind: "ok", text: `草稿 #${draft.id} 已审核通过` });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">草稿</h1>
        <p className="mt-1 text-sm text-neutral-500">
          从素材出稿，红线不通过会直接报错，不会产出「看起来正常」的假文案。
        </p>
      </header>

      <section className="grid gap-3 rounded-lg border border-neutral-800 bg-neutral-900/50 p-4 sm:grid-cols-[1fr_auto]">
        <Field label="素材 id" hint="从「采集」页的素材列表里取 # 号">
          <input
            value={itemId}
            onChange={(event) => setItemId(event.target.value)}
            placeholder="1"
            inputMode="numeric"
          />
        </Field>
        <div className="flex items-end">
          <button
            type="button"
            disabled={busy || itemId.trim() === ""}
            onClick={() => void createDraft()}
            className="rounded-md border border-neutral-700 bg-neutral-800 px-3 py-1.5 text-sm hover:border-neutral-500"
          >
            {busy ? "处理中…" : "出稿"}
          </button>
        </div>
      </section>

      <section>
        <div className="mb-2 flex items-center gap-3">
          <h2 className="text-sm text-neutral-400">草稿列表</h2>
          <select
            value={statusFilter}
            onChange={(event) => {
              setOffset(0);
              setStatusFilter(event.target.value);
            }}
            className="max-w-40"
          >
            <option value="">全部</option>
            <option value="draft">draft</option>
            <option value="approved">approved</option>
            <option value="published">published</option>
            <option value="failed">failed</option>
          </select>
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-md border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:border-neutral-500"
          >
            刷新
          </button>
        </div>

        {listError ? (
          <ErrorState detail={listError} onRetry={() => void load()} />
        ) : (
          <div className="mb-3">
            <Pagination
              total={total}
              limit={limit}
              offset={offset}
              loading={busy}
              onOffsetChange={setOffset}
              onLimitChange={setLimit}
            />
          </div>
        )}

        {listError ? null : drafts.length === 0 ? (
          <EmptyState text="这个状态下没有草稿。" />
        ) : (
          <div className="space-y-3">
            {drafts.map((draft) => (
              <article key={draft.id} className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4">
                <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                  <Badge tone={STATUS_TONE[draft.status] ?? "muted"}>
                    {STATUS_LABEL[draft.status] ?? draft.status}
                  </Badge>
                  {draft.style ? (
                    <Badge tone="muted">{STYLE_LABEL[draft.style] ?? draft.style}</Badge>
                  ) : null}
                  <span>#{draft.id}</span>
                  <span>素材 {draft.item_id}</span>
                  <span>score {draft.score}</span>
                  <span>配图 {draft.image_status}</span>
                  {draft.status === "approved" && !draft.image_usable ? (
                    <span
                      className="rounded border border-amber-800/70 px-1.5 py-0.5 text-amber-300"
                      title="未配图，当前策略不允许自动发布"
                    >
                      缺图
                    </span>
                  ) : null}
                  <span>模型 {draft.model || "—"}</span>
                  {reports[draft.item_id] ? (
                    <span
                      className="rounded border border-violet-900/70 px-1.5 py-0.5 text-violet-300"
                      title={reports[draft.item_id].reason}
                    >
                      素材 {reports[draft.item_id].total} · {reports[draft.item_id].verdict}
                    </span>
                  ) : null}
                </div>
                <p className="mt-2 whitespace-pre-wrap text-sm text-neutral-100">{draft.body}</p>
                <p className="mt-2 text-xs text-neutral-500">摘要：{draft.summary}</p>
                <p className="mt-1 text-xs text-neutral-500">审核说明：{draft.reason}</p>
                {draft.error ? (
                  <p className="mt-1 text-xs text-amber-400">错误：{draft.error}</p>
                ) : null}
                {draft.status === "draft" ? (
                  <div className="mt-3">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void approve(draft)}
                      className="rounded-md border border-emerald-800/70 bg-emerald-950/40 px-3 py-1.5 text-sm text-emerald-200 hover:border-emerald-600"
                    >
                      审核通过
                    </button>
                  </div>
                ) : null}
              </article>
            ))}
          </div>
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
