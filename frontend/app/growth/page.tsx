"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Pagination } from "@/components/Pagination";
import { StatusCard } from "@/components/StatusCard";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type {
  GrowthCandidate,
  GrowthPerformance,
  GrowthSummary,
  StyleSummary,
  Topic,
} from "@/lib/types";

const CONFIDENCE_TONE: Record<string, "ok" | "warn" | "muted"> = {
  high: "ok",
  medium: "warn",
  low: "muted",
};

const STYLE_LABEL: Record<string, string> = {
  choice: "二选一",
  tip: "干货",
  showcase: "作品展示",
  progress: "进度复盘",
  other: "其他",
};

function confidenceLabel(confidence: string): string {
  return confidence === "high" ? "高置信" : confidence === "medium" ? "中置信" : "样本不足";
}

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

export default function GrowthPage() {
  const [topics, setTopics] = useState<Topic[]>([]);
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(20);
  const [offset, setOffset] = useState(0);
  const [summary, setSummary] = useState<GrowthSummary | null>(null);
  const [styles, setStyles] = useState<StyleSummary | null>(null);
  const [candidates, setCandidates] = useState<GrowthCandidate[]>([]);
  const [planned, setPlanned] = useState(false);
  const [performance, setPerformance] = useState<GrowthPerformance[]>([]);
  const [explore, setExplore] = useState(0.2);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [reportDraft, setReportDraft] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [page, growth, stylePage, next, perf] = await Promise.all([
        api.topics({ limit, offset }),
        api.growthSummary(),
        api.growthStyles(),
        // 只读：当天没有计划就返回 planned=false，不会在这里写库
        api.growthNext(),
        api.growthPerformance(),
      ]);
      setTopics(page.items);
      setTotal(page.total);
      setSummary(growth);
      setStyles(stylePage);
      setExplore(growth.explore_rate);
      setCandidates(next.candidates);
      setPlanned(next.planned);
      setPerformance(perf);
    } catch (cause: unknown) {
      setError(message(cause));
      setSummary(null);
    } finally {
      setLoading(false);
    }
  }, [limit, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const refreshTopics = async () => {
    setBusy(true);
    setToast(null);
    try {
      const result = await api.refreshTopics(20);
      setToast({
        kind: "ok",
        text: `刷新完成：${result.topics} 个话题（新增 ${result.new}，更新 ${result.updated}）`,
      });
      await load();
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy(false);
    }
  };

  const generatePlan = async () => {
    setBusy(true);
    setToast(null);
    try {
      const result = await api.growthPlan(3);
      setCandidates(result.candidates);
      setPlanned(result.planned);
      setToast({ kind: "ok", text: `已生成今日计划：${result.candidates.length} 条候选` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy(false);
    }
  };

  const generateReport = async () => {
    setBusy(true);
    setToast(null);
    try {
      const result = await api.dailyReport();
      setReportDraft(result.draft_id);
      const delta =
        result.stats.follower_delta === null ? "粉丝—" : `粉丝 ${result.stats.follower_delta >= 0 ? "+" : ""}${result.stats.follower_delta}`;
      setToast({
        kind: "ok",
        text: `复盘草稿 #${result.draft_id} 已生成（曝光 ${result.stats.views}，${delta}）`,
      });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy(false);
    }
  };

  const saveExplore = async (value: number) => {
    setExplore(value);
    try {
      const saved = await api.setWeights(value);
      setExplore(saved.explore_rate);
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    }
  };

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">增长</h1>
          <p className="mt-1 text-sm text-neutral-500">
            话题发现 → 评分 → 计划 → 测量 → 学习。涨粉是<span className="text-neutral-300">窗口估计</span>
            （粉丝净变化按曝光占比分摊），不是因果；样本不足时只做探索。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => void generateReport()}
            className="rounded-md border border-emerald-800/70 bg-emerald-950/40 px-3 py-1.5 text-sm text-emerald-200 hover:border-emerald-600 disabled:opacity-40"
          >
            {busy ? "处理中…" : "生成昨日复盘"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void refreshTopics()}
            className="rounded-md border border-sky-800/70 bg-sky-950/40 px-3 py-1.5 text-sm text-sky-200 hover:border-sky-600 disabled:opacity-40"
          >
            {busy ? "刷新中…" : "刷新话题（真实 trending）"}
          </button>
        </div>
      </header>

      {reportDraft !== null ? (
        <p className="text-xs text-neutral-400">
          复盘草稿 #{reportDraft} 已生成，去{" "}
          <Link href="/drafts" className="text-sky-400 hover:underline">
            草稿页
          </Link>{" "}
          审核后再发布。
        </p>
      ) : null}

      {error ? <ErrorState detail={error} onRetry={() => void load()} /> : null}

      <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatusCard label="话题总数" value={error ? "—" : total} hint="topics" />
        <StatusCard
          label="高置信话题"
          value={error ? "—" : topics.filter((row) => row.confidence === "high").length}
          hint="samples ≥ 20"
        />
        <StatusCard
          label="上一次学习"
          value={error ? "—" : (summary?.last_learn_at?.slice(0, 10) ?? "—")}
          hint="growth.learn"
        />
        <StatusCard
          label="探索率"
          value={error ? "—" : explore.toFixed(2)}
          hint="0 只发已知好的 / 1 全探索"
        />
      </section>

      <section>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm text-neutral-400">话题榜</h2>
          {!error && total > 0 ? (
            <Pagination
              total={total}
              limit={limit}
              offset={offset}
              loading={loading}
              onOffsetChange={setOffset}
              onLimitChange={setLimit}
            />
          ) : null}
        </div>

        {error ? null : loading && topics.length === 0 ? (
          <div className="h-24 animate-pulse rounded-lg border border-neutral-800 bg-neutral-900/60" />
        ) : topics.length === 0 ? (
          <EmptyState text="还没有话题：点右上「刷新话题」，或等 60 分钟一次的 job_topics。" />
        ) : (
          <div className="overflow-x-auto rounded-lg border border-neutral-800">
            <table className="min-w-full divide-y divide-neutral-800 text-sm">
              <thead className="bg-neutral-900/70 text-xs text-neutral-400">
                <tr>
                  {["话题", "桶", "体量", "互动率", "分数", "样本", "置信度"].map((header) => (
                    <th key={header} className="whitespace-nowrap px-3 py-2 text-left font-medium">
                      {header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-800/70">
                {topics.map((topic) => (
                  <tr key={topic.id} className={topic.confidence === "low" ? "text-neutral-500" : ""}>
                    <td className="max-w-56 truncate px-3 py-2 text-neutral-200" title={topic.label}>
                      {topic.label || topic.key}
                    </td>
                    <td className="px-3 py-2">{topic.bucket}</td>
                    <td className="px-3 py-2 tabular-nums">{topic.volume}</td>
                    <td className="px-3 py-2 tabular-nums">
                      {(topic.engagement_rate * 100).toFixed(1)}%
                    </td>
                    <td className="px-3 py-2 tabular-nums text-neutral-200">
                      {topic.growth_score.toFixed(1)}
                    </td>
                    <td className="px-3 py-2 tabular-nums">{topic.samples}</td>
                    <td className="px-3 py-2">
                      <Badge tone={CONFIDENCE_TONE[topic.confidence] ?? "muted"}>
                        {confidenceLabel(topic.confidence)}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">桶权重（Thompson 后验）</h2>
        <div className="overflow-x-auto rounded-lg border border-neutral-800">
          <table className="min-w-full divide-y divide-neutral-800 text-sm">
            <thead className="bg-neutral-900/70 text-xs text-neutral-400">
              <tr>
                {["桶", "样本", "命中", "每千曝光涨粉估计", "置信度"].map((header) => (
                  <th key={header} className="whitespace-nowrap px-3 py-2 text-left font-medium">
                    {header}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-800/70">
              {(summary?.buckets ?? []).map((row) => (
                <tr key={row.bucket}>
                  <td className="px-3 py-2 text-neutral-200">{row.bucket}</td>
                  <td className="px-3 py-2 tabular-nums">{row.trials}</td>
                  <td className="px-3 py-2 tabular-nums">{row.wins}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {row.follower_per_1k ? row.follower_per_1k.toFixed(2) : "—"}
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={CONFIDENCE_TONE[row.confidence] ?? "muted"}>
                      {confidenceLabel(row.confidence)}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm text-neutral-400">格式权重（按每千曝光涨粉）</h2>
          {styles ? (
            <Badge tone="ok">
              推荐：{STYLE_LABEL[styles.recommended] ?? styles.recommended}
            </Badge>
          ) : null}
        </div>
        <div className="overflow-x-auto rounded-lg border border-neutral-800">
          <table className="min-w-full divide-y divide-neutral-800 text-sm">
            <thead className="bg-neutral-900/70 text-xs text-neutral-400">
              <tr>
                {["格式", "样本", "命中", "每千曝光涨粉", "置信度"].map((header) => (
                  <th key={header} className="whitespace-nowrap px-3 py-2 text-left font-medium">
                    {header}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-800/70">
              {(styles?.styles ?? []).map((row) => (
                <tr
                  key={row.style}
                  className={row.style === styles?.recommended ? "text-neutral-100" : ""}
                >
                  <td className="px-3 py-2">{STYLE_LABEL[row.style] ?? row.style}</td>
                  <td className="px-3 py-2 tabular-nums">{row.trials}</td>
                  <td className="px-3 py-2 tabular-nums">{row.wins}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {row.follower_per_1k ? row.follower_per_1k.toFixed(2) : "—"}
                  </td>
                  <td className="px-3 py-2">
                    <Badge tone={CONFIDENCE_TONE[row.confidence] ?? "muted"}>
                      {confidenceLabel(row.confidence)}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {styles && styles.styles.every((row) => row.trials === 0) ? (
          <p className="mt-2 text-xs text-neutral-500">
            还没有格式样本：发布并测量后，`growth.learn` 会按格式重算。
          </p>
        ) : null}
      </section>

      <section className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm text-neutral-400">探索率</h2>
            <p className="mt-1 text-xs text-neutral-500">
              0 = 只发已知好的，1 = 全探索（未充分探索的桶优先）
            </p>
          </div>
          <div className="flex items-center gap-3">
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={explore}
              onChange={(event) => void saveExplore(Number(event.target.value))}
              className="w-48"
              aria-label="探索率"
            />
            <span className="w-10 text-right tabular-nums text-sm text-neutral-200">
              {explore.toFixed(2)}
            </span>
          </div>
        </div>
      </section>

      <section>
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm text-neutral-400">下一帖计划（{candidates.length} 条）</h2>
          <button
            type="button"
            disabled={busy}
            onClick={() => void generatePlan()}
            className="rounded-md border border-neutral-700 px-3 py-1 text-xs text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
          >
            生成今日计划
          </button>
        </div>
        {candidates.length === 0 ? (
          <EmptyState
            text={
              planned
                ? "今日计划已生成但候选为空：话题的置信度还不够，先积累测量数据。"
                : "今日还没有计划：点「生成今日计划」（或等 04:00 的 job_plan）。"
            }
          />
        ) : (
          <div className="space-y-2">
            {candidates.map((candidate, index) => (
              <article
                key={`${candidate.topic}-${index}`}
                className="rounded-lg border border-neutral-800 bg-neutral-900/40 p-3"
              >
                <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-500">
                  <Badge tone={candidate.explore_slot ? "muted" : candidate.stance === "explore" ? "warn" : "ok"}>
                    {candidate.explore_slot ? "探索位（低置信）" : candidate.stance}
                  </Badge>
                  <span className="text-neutral-200">{candidate.topic}</span>
                  <span>{candidate.bucket}</span>
                  <span className="tabular-nums">score {candidate.score.toFixed(1)}</span>
                  <Badge tone={CONFIDENCE_TONE[candidate.confidence] ?? "muted"}>
                    {confidenceLabel(candidate.confidence)}
                  </Badge>
                </div>
                <p className="mt-1 text-sm text-neutral-300">{candidate.reason}</p>
                <Link
                  href="/collect"
                  className="mt-2 inline-block rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500"
                >
                  去出稿
                </Link>
              </article>
            ))}
          </div>
        )}
      </section>

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">24h 发帖表现</h2>
        {performance.length === 0 ? (
          <EmptyState text="尚无真实信号，当前按代理信号探索；发布并测量后会出现在这里。" />
        ) : (
          <div className="overflow-x-auto rounded-lg border border-neutral-800">
            <table className="min-w-full divide-y divide-neutral-800 text-sm">
              <thead className="bg-neutral-900/70 text-xs text-neutral-400">
                <tr>
                  {["帖", "曝光", "互动", "估算涨粉", "采样点", "置信度", "测量时间"].map((header) => (
                    <th key={header} className="whitespace-nowrap px-3 py-2 text-left font-medium">
                      {header}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-800/70">
                {performance.map((row) => (
                  <tr key={row.publish_id}>
                    <td className="px-3 py-2">
                      <a
                        href={row.tweet_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sky-400 hover:underline"
                      >
                        #{row.publish_id}
                      </a>
                    </td>
                    <td className="px-3 py-2 tabular-nums">{row.views}</td>
                    <td className="px-3 py-2 tabular-nums">{row.engagement}</td>
                    <td className="px-3 py-2 tabular-nums">
                      {row.follower_delta_est === null ? "—" : row.follower_delta_est.toFixed(2)}
                    </td>
                    <td className="px-3 py-2 tabular-nums">{row.samples}</td>
                    <td className="px-3 py-2">
                      <Badge tone={CONFIDENCE_TONE[row.confidence] ?? "muted"}>
                        {confidenceLabel(row.confidence)}
                      </Badge>
                    </td>
                    <td className="px-3 py-2 text-xs text-neutral-500">
                      {row.measured_at ? new Date(row.measured_at).toLocaleString("zh-CN") : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Toast message={toast?.text ?? ""} kind={toast?.kind ?? "info"} onClose={() => setToast(null)} />
    </div>
  );
}
