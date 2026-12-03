"use client";

const TONES = {
  ok: "border-emerald-800/70 bg-emerald-950/60 text-emerald-200",
  err: "border-red-900/70 bg-red-950/60 text-red-200",
  info: "border-neutral-700 bg-neutral-900 text-neutral-200",
} as const;

export type ToastKind = keyof typeof TONES;

export function Toast({
  message,
  kind = "info",
  onClose,
}: {
  message: string;
  kind?: ToastKind;
  onClose: () => void;
}) {
  if (!message) return null;
  return (
    <div
      role="status"
      className={`fixed bottom-6 right-6 z-50 flex max-w-md items-start gap-3 rounded-lg border px-4 py-3 text-sm shadow-lg ${TONES[kind]}`}
    >
      <span className="whitespace-pre-wrap">{message}</span>
      <button
        type="button"
        onClick={onClose}
        className="rounded px-1 text-xs text-neutral-400 hover:text-neutral-100"
        aria-label="关闭提示"
      >
        ✕
      </button>
    </div>
  );
}
