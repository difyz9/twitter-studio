"use client";

import { useEffect, useState } from "react";

export type PaginationProps = {
  total: number;
  limit: number;
  offset: number;
  loading?: boolean;
  pageSizes?: number[];
  onOffsetChange: (offset: number) => void;
  onLimitChange: (limit: number) => void;
};

const DEFAULT_PAGE_SIZES = [20, 50, 100, 200];

type Slot = number | "gap";

/** 首页、末页、当前页 ±1 常驻，中间用省略号；页数 ≤7 时全列。 */
export function pageSlots(current: number, pages: number): Slot[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, index) => index + 1);
  const keep = new Set<number>([1, pages, current - 1, current, current + 1]);
  const sorted = [...keep].filter((page) => page >= 1 && page <= pages).sort((a, b) => a - b);
  const slots: Slot[] = [];
  let previous = 0;
  for (const page of sorted) {
    if (previous && page - previous > 1) slots.push("gap");
    slots.push(page);
    previous = page;
  }
  return slots;
}

export function Pagination({
  total,
  limit,
  offset,
  loading = false,
  pageSizes = DEFAULT_PAGE_SIZES,
  onOffsetChange,
  onLimitChange,
}: PaginationProps) {
  const pages = Math.max(1, Math.ceil(total / Math.max(limit, 1)));
  const current = Math.min(pages, Math.floor(offset / Math.max(limit, 1)) + 1);
  const [jump, setJump] = useState(String(current));

  useEffect(() => {
    setJump(String(current));
  }, [current]);

  const goTo = (page: number) => {
    const target = Math.min(Math.max(page, 1), pages);
    onOffsetChange((target - 1) * limit);
  };

  const submitJump = () => {
    const parsed = Number(jump.trim());
    // 非法输入（非数字 / 越界）静默回到当前页，不弹窗
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > pages) {
      setJump(String(current));
      return;
    }
    goTo(parsed);
  };

  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, total);

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-neutral-400">
      <span className="tabular-nums">
        共 <span className="text-neutral-200">{total}</span> 条
        {total > 0 ? (
          <>
            {" · 第 "}
            <span className="text-neutral-200">{current}</span>/
            <span className="text-neutral-200">{pages}</span> 页
            {" · 显示 "}
            <span className="text-neutral-200">{from}</span>–
            <span className="text-neutral-200">{to}</span>
          </>
        ) : null}
      </span>

      <div className="flex flex-wrap items-center gap-1">
        <button
          type="button"
          disabled={loading || current <= 1}
          onClick={() => goTo(current - 1)}
          className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
        >
          上一页
        </button>

        {total > 0
          ? pageSlots(current, pages).map((slot, index) =>
              slot === "gap" ? (
                <span key={`gap-${index}`} className="px-1 text-xs text-neutral-600">
                  …
                </span>
              ) : (
                <button
                  key={slot}
                  type="button"
                  disabled={loading}
                  onClick={() => goTo(slot)}
                  aria-current={slot === current ? "page" : undefined}
                  className={`min-w-8 rounded-md border px-2 py-1 text-xs tabular-nums ${
                    slot === current
                      ? "border-sky-700 bg-sky-950/60 text-sky-200"
                      : "border-neutral-700 text-neutral-300 hover:border-neutral-500"
                  } disabled:opacity-40`}
                >
                  {slot}
                </button>
              ),
            )
          : null}

        <button
          type="button"
          disabled={loading || current >= pages}
          onClick={() => goTo(current + 1)}
          className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
        >
          下一页
        </button>

        <select
          value={limit}
          disabled={loading}
          onChange={(event) => {
            onLimitChange(Number(event.target.value));
            onOffsetChange(0);
          }}
          className="ml-1 rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs text-neutral-300 disabled:opacity-40"
          aria-label="每页条数"
        >
          {pageSizes.map((size) => (
            <option key={size} value={size}>
              每页 {size}
            </option>
          ))}
        </select>

        <input
          value={jump}
          disabled={loading || total === 0}
          onChange={(event) => setJump(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") submitJump();
          }}
          inputMode="numeric"
          aria-label="跳页"
          className="w-14 rounded-md border border-neutral-700 bg-neutral-900 px-2 py-1 text-xs tabular-nums text-neutral-300 disabled:opacity-40"
        />
        <button
          type="button"
          disabled={loading || total === 0}
          onClick={submitJump}
          className="rounded-md border border-neutral-700 px-2 py-1 text-xs text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
        >
          跳
        </button>
      </div>
    </div>
  );
}
