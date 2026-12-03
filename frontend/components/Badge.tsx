import type { ReactNode } from "react";

const TONES = {
  ok: "border-emerald-700/60 text-emerald-300",
  warn: "border-amber-700/60 text-amber-300",
  err: "border-red-800/60 text-red-300",
  info: "border-sky-800/60 text-sky-300",
  muted: "border-neutral-700 text-neutral-400",
} as const;

export type BadgeTone = keyof typeof TONES;

export function Badge({ tone = "muted", children }: { tone?: BadgeTone; children: ReactNode }) {
  return (
    <span className={`inline-flex items-center rounded border px-2 py-0.5 text-xs ${TONES[tone]}`}>
      {children}
    </span>
  );
}
