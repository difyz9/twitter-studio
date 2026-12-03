import type { ReactNode } from "react";

export function StatusCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "default" | "warn" | "ok";
}) {
  const valueTone =
    tone === "warn" ? "text-amber-300" : tone === "ok" ? "text-emerald-300" : "text-neutral-100";
  return (
    <div className="status-card rounded-lg border border-neutral-800 bg-neutral-900/60 p-4">
      <div className="text-xs text-neutral-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${valueTone}`}>{value}</div>
      {hint ? <div className="mt-1 text-xs text-neutral-500">{hint}</div> : null}
    </div>
  );
}
