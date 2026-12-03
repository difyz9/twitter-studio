"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Field } from "@/components/Field";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { Watch } from "@/lib/types";

type Form = {
  query: string;
  product: "top" | "live";
  min_faves: string;
  lang: string;
  limit: string;
  interval_minutes: string;
  exclude_replies: boolean;
};

const EMPTY_FORM: Form = {
  query: "",
  product: "top",
  min_faves: "0",
  lang: "",
  limit: "20",
  interval_minutes: "30",
  exclude_replies: true,
};

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function relativeTime(value: string | null): string {
  if (!value) return "从未";
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return value;
  const minutes = Math.floor((Date.now() - then) / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  return `${Math.floor(hours / 24)} 天前`;
}

export default function WatchPage() {
  const [rows, setRows] = useState<Watch[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [form, setForm] = useState<Form>(EMPTY_FORM);
  const [busy, setBusy] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const data = await api.watches();
      setRows(data.items);
    } catch (cause: unknown) {
      setLoadError(message(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const update = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((previous) => ({ ...previous, [key]: value }));
  };

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const query = form.query.trim();
    if (!query) {
      setToast({ kind: "err", text: "先填关键词（可带 X 搜索操作符，如 from:runwayml）" });
      return;
    }
    const limit = Number(form.limit);
    const interval = Number(form.interval_minutes);
    const minFaves = Number(form.min_faves);
    if ([limit, interval, minFaves].some((value) => Number.isNaN(value))) {
      setToast({ kind: "err", text: "条数、间隔、最低点赞必须是数字" });
      return;
    }
    setBusy("create");
    setToast(null);
    try {
      const created = await api.createWatch({
        query,
        product: form.product,
        min_faves: minFaves,
        lang: form.lang.trim(),
        limit,
        exclude_replies: form.exclude_replies,
        interval_minutes: interval,
      });
      setForm((previous) => ({ ...previous, query: "" }));
      setToast({ kind: "ok", text: `已开始监听「${created.query}」` });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const run = async (row: Watch) => {
    setBusy(`run-${row.id}`);
    setToast(null);
    try {
      const result = await api.runWatch(row.id);
      setToast({
        kind: "ok",
        text: `「${row.query}」入库 ${result.stored} 条，跳过 ${result.skipped} 条`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
      await load(); // 失败状态也落库了，刷新能看到 last_error
    } finally {
      setBusy("");
    }
  };

  const runAll = async () => {
    setBusy("all");
    setToast(null);
    try {
      const result = await api.runJob("watch");
      setToast({
        kind: "ok",
        text: `全部监听完成：入库 ${result.stored} 条，跳过 ${result.skipped} 条（用时 ${result.elapsed_ms}ms）`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const toggle = async (row: Watch) => {
    setBusy(`toggle-${row.id}`);
    setToast(null);
    try {
      const updated = await api.updateWatch(row.id, { enabled: !row.enabled });
      setRows((previous) => previous.map((item) => (item.id === updated.id ? updated : item)));
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const remove = async (row: Watch) => {
    if (!window.confirm(`删除监听「${row.query}」？已采集的素材不会删。`)) return;
    setBusy(`del-${row.id}`);
    setToast(null);
    try {
      await api.deleteWatch(row.id);
      setRows((previous) => previous.filter((item) => item.id !== row.id));
      setToast({ kind: "ok", text: `已删除「${row.query}」` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">关键词监听</h1>
          <p className="mt-1 text-sm text-neutral-500">
            定时用 opencli 搜索 X，把新素材按 URL 去重后入库；质量分析、出稿仍走原有队列。
          </p>
        </div>
        <button
          type="button"
          disabled={Boolean(busy)}
          onClick={() => void runAll()}
          className="rounded-md border border-neutral-700 bg-neutral-800 px-4 py-1.5 text-sm hover:border-neutral-500 disabled:opacity-50"
        >
          {busy === "all" ? "执行中…" : "全部立即跑一轮"}
        </button>
      </header>

      {loadError ? <ErrorState detail={loadError} onRetry={() => void load()} /> : null}

      <form onSubmit={create} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field label="关键词 / 搜索表达式" hint="原样透传 X 操作符：from:、#tag、OR、-filter:replies">
          <input
            value={form.query}
            onChange={(event) => update("query", event.target.value)}
            placeholder='"AI video" OR "video model"'
          />
        </Field>
        <Field label="搜索 tab" hint="top = 相关性排序；live = 最新">
          <select
            value={form.product}
            onChange={(event) => update("product", event.target.value as Form["product"])}
          >
            <option value="top">top（质量优先）</option>
            <option value="live">live（时效优先）</option>
          </select>
        </Field>
        <Field label="最低点赞（min_faves）" hint="0 表示不限；按 X 搜索索引过滤">
          <input
            type="number"
            min={0}
            value={form.min_faves}
            onChange={(event) => update("min_faves", event.target.value)}
          />
        </Field>
        <Field label="语言" hint="en / zh / ja；留空不限">
          <input value={form.lang} onChange={(event) => update("lang", event.target.value)} />
        </Field>
        <Field label="每轮条数" hint="1–50；越大越慢，也越容易触发限流">
          <input
            type="number"
            min={1}
            max={50}
            value={form.limit}
            onChange={(event) => update("limit", event.target.value)}
          />
        </Field>
        <Field label="最短间隔（分钟）" hint="5–1440；调度每 5 分钟检查一次到期">
          <input
            type="number"
            min={5}
            max={1440}
            value={form.interval_minutes}
            onChange={(event) => update("interval_minutes", event.target.value)}
          />
        </Field>
        <label className="flex items-center gap-2 self-end pb-2 text-sm text-neutral-300">
          <input
            type="checkbox"
            className="h-4 w-4 min-h-0 shrink-0"
            checked={form.exclude_replies}
            onChange={(event) => update("exclude_replies", event.target.checked)}
          />
          排除回复（-filter:replies）
        </label>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={Boolean(busy)}
            className="rounded-md border border-emerald-800/70 bg-emerald-950/40 px-4 py-1.5 text-sm text-emerald-200 hover:border-emerald-600 disabled:opacity-50"
          >
            {busy === "create" ? "保存中…" : "添加监听"}
          </button>
        </div>
      </form>

      {loading ? <div className="text-sm text-neutral-500">加载中…</div> : null}

      {!loading && !loadError && rows.length === 0 ? (
        <EmptyState text="还没有监听。加一个关键词，调度会按各自间隔跑；也可以先「全部立即跑一轮」验证 profile 与登录态。" />
      ) : null}

      <section className="space-y-3">
        {rows.map((row) => (
          <article
            key={row.id}
            className="rounded-lg border border-neutral-800 bg-neutral-950/40 p-4"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="break-all font-medium text-neutral-100">{row.query}</span>
                  <Badge tone={row.enabled ? "ok" : "muted"}>
                    {row.enabled ? "监听中" : "已暂停"}
                  </Badge>
                  <Badge tone="info">{row.product}</Badge>
                  {row.min_faves > 0 ? <Badge tone="muted">min_faves {row.min_faves}</Badge> : null}
                  {row.lang ? <Badge tone="muted">lang {row.lang}</Badge> : null}
                  <Badge tone="muted">每 {row.interval_minutes} 分钟</Badge>
                  <Badge tone="muted">{row.limit} 条/轮</Badge>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-neutral-500">
                  <span>上次：{relativeTime(row.last_run_at)}</span>
                  <span>
                    状态：
                    {row.last_status === "ok" ? (
                      <span className="text-emerald-300">成功（入库 {row.last_stored}）</span>
                    ) : row.last_status === "error" ? (
                      <span className="text-red-300">失败</span>
                    ) : (
                      "尚未运行"
                    )}
                  </span>
                  <Link
                    href={`/collect?q=${encodeURIComponent(row.query)}`}
                    className="text-sky-400 hover:text-sky-300"
                  >
                    查看素材 →
                  </Link>
                </div>
                {row.last_error ? (
                  <p className="mt-1 break-words text-xs text-amber-400">错误：{row.last_error}</p>
                ) : null}
              </div>
              <div className="flex shrink-0 flex-wrap gap-2">
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void run(row)}
                  className="rounded-md border border-neutral-700 px-3 py-1 text-xs hover:border-neutral-500 disabled:opacity-50"
                >
                  {busy === `run-${row.id}` ? "执行中…" : "立即跑"}
                </button>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void toggle(row)}
                  className="rounded-md border border-neutral-700 px-3 py-1 text-xs hover:border-neutral-500 disabled:opacity-50"
                >
                  {row.enabled ? "暂停" : "启用"}
                </button>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void remove(row)}
                  className="rounded-md border border-red-900/70 px-3 py-1 text-xs text-red-300 hover:border-red-700 disabled:opacity-50"
                >
                  删除
                </button>
              </div>
            </div>
          </article>
        ))}
      </section>

      <Toast
        message={toast?.text ?? ""}
        kind={toast?.kind ?? "info"}
        onClose={() => setToast(null)}
      />
    </div>
  );
}
