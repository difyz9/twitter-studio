"use client";

import { useCallback, useEffect, useState } from "react";

import { DataTable } from "@/components/DataTable";
import { StatusCard } from "@/components/StatusCard";
import { api } from "@/lib/api";
import type { Health, Job, Jobs, Status } from "@/lib/types";

export default function OverviewPage() {
  const [health, setHealth] = useState<Health | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [jobs, setJobs] = useState<Jobs | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [healthData, statusData, jobsData] = await Promise.all([
        api.health(),
        api.status(),
        api.jobs(),
      ]);
      setHealth(healthData);
      setStatus(statusData);
      setJobs(jobsData);
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">概览</h1>
          <p className="mt-1 text-sm text-neutral-500">
            /api/health、/api/status、/api/jobs 的实时结果
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
        >
          刷新
        </button>
      </header>

      {error ? (
        <div className="rounded-lg border border-red-900/70 bg-red-950/40 px-4 py-3 text-sm text-red-300">
          {error}
        </div>
      ) : null}

      {loading && !status ? <div className="text-sm text-neutral-500">加载中…</div> : null}

      {health ? (
        <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <StatusCard label="版本" value={health.version} hint={health.status} />
          <StatusCard
            label="运行模式"
            value={health.dry_run ? "dry-run" : "live"}
            hint={health.dry_run ? "不会真实发帖" : "会真实发帖"}
            tone={health.dry_run ? "warn" : "default"}
          />
          <StatusCard label="数据库" value={health.database} hint="SQLite 默认" />
          <StatusCard
            label="调度"
            value={health.scheduler ? "开" : "关"}
            hint="STUDIO_SCHEDULER"
          />
        </section>
      ) : null}

      {status ? (
        <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
          <StatusCard label="素材" value={status.items} hint="items" />
          <StatusCard label="待审草稿" value={status.drafts_pending} hint="draft" />
          <StatusCard label="已通过" value={status.approved} hint="approved" />
          <StatusCard
            label="今日真实发布"
            value={status.published_today}
            hint={`dry-run ${status.dry_run_today} 条`}
            tone="ok"
          />
          <StatusCard label="今日 dry-run" value={status.dry_run_today} hint="不占真实配额" tone="warn" />
          <StatusCard label="今日互动" value={status.engaged_today} hint="engagements" />
        </section>
      ) : null}

      {status ? (
        <section>
          <h2 className="mb-2 text-sm text-neutral-400">限额</h2>
          <div className="grid gap-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-md border border-neutral-800 px-3 py-2">
              每日发帖 <span className="tabular-nums text-neutral-100">{status.caps.daily_limit}</span>
            </div>
            <div className="rounded-md border border-neutral-800 px-3 py-2">
              最小间隔{" "}
              <span className="tabular-nums text-neutral-100">{status.caps.min_gap_minutes} 分钟</span>
            </div>
            <div className="rounded-md border border-neutral-800 px-3 py-2">
              发帖时段 <span className="text-neutral-100">{status.caps.active_hours || "不限"}</span>
            </div>
            <div className="rounded-md border border-neutral-800 px-3 py-2">
              每日评论{" "}
              <span className="tabular-nums text-neutral-100">{status.caps.engage_max_per_day}</span>
            </div>
          </div>
        </section>
      ) : null}

      <section>
        <h2 className="mb-2 text-sm text-neutral-400">
          调度任务{jobs ? (jobs.enabled ? "（已启用）" : "（未启用，STUDIO_SCHEDULER=0）") : ""}
        </h2>
        <DataTable<Job>
          columns={[
            { key: "id", header: "id", render: (job) => job.id },
            { key: "name", header: "名称", render: (job) => job.name },
            {
              key: "next",
              header: "下次运行",
              render: (job) => job.next_run_time ?? "—",
            },
          ]}
          rows={jobs?.jobs ?? []}
          rowKey={(job) => job.id}
          empty="没有调度任务"
        />
      </section>
    </div>
  );
}
