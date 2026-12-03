"use client";

/** 请求失败时的错误条：贴后端 detail 原文 + 重试，绝不冒充「空列表」。 */
export function ErrorState({ detail, onRetry }: { detail: string; onRetry?: () => void }) {
  return (
    <div
      role="alert"
      className="rounded-lg border border-red-900/70 bg-red-950/40 px-4 py-3 text-sm text-red-300"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">加载失败</p>
          <p className="mt-1 whitespace-pre-wrap break-words text-red-200/90">{detail}</p>
        </div>
        {onRetry ? (
          <button
            type="button"
            onClick={onRetry}
            className="shrink-0 rounded-md border border-red-800/70 px-3 py-1 text-xs text-red-200 hover:border-red-600"
          >
            重试
          </button>
        ) : null}
      </div>
    </div>
  );
}
