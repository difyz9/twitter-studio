"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/Badge";
import { EmptyState } from "@/components/EmptyState";
import { ErrorState } from "@/components/ErrorState";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { Distribution, DistributionConfig, XhsQr } from "@/lib/types";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function statusTone(status: string): "ok" | "warn" | "err" | "info" | "muted" {
  if (status === "published") return "ok";
  if (status === "queued" || status === "generating" || status === "publishing") return "info";
  if (status === "approved") return "info";
  if (status === "unconfirmed") return "warn";
  if (status === "failed") return "err";
  return "muted";
}

function time(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

export default function DistributePage() {
  const [rows, setRows] = useState<Distribution[]>([]);
  const [config, setConfig] = useState<DistributionConfig | null>(null);
  const [captions, setCaptions] = useState<Record<number, string>>({});
  const [titles, setTitles] = useState<Record<number, string>>({});
  const [xhsLogin, setXhsLogin] = useState<{ logged_in: boolean; message: string } | null>(null);
  const [qr, setQr] = useState<XhsQr | null>(null);
  const [status, setStatus] = useState("");
  const [target, setTarget] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const [list, capability] = await Promise.all([
        api.distributions({ status: status || undefined, target: target || undefined }),
        api.distributionConfig(),
      ]);
      setRows(list.items);
      setConfig(capability);
      setCaptions(Object.fromEntries(list.items.map((row) => [row.id, row.caption])));
      setTitles(Object.fromEntries(list.items.map((row) => [row.id, row.title])));
    } catch (cause: unknown) {
      setLoadError(message(cause));
    } finally {
      setLoading(false);
    }
  }, [status, target]);

  useEffect(() => {
    void load();
  }, [load]);

  const replace = (row: Distribution) => {
    setRows((previous) => previous.map((item) => (item.id === row.id ? row : item)));
    setCaptions((previous) => ({ ...previous, [row.id]: row.caption }));
    setTitles((previous) => ({ ...previous, [row.id]: row.title }));
  };

  const save = async (row: Distribution) => {
    setBusy(`save-${row.id}`);
    setToast(null);
    try {
      const patch: { caption?: string; title?: string } = {
        caption: (captions[row.id] ?? "").trim(),
      };
      if (row.target === "xhs") patch.title = (titles[row.id] ?? "").trim();
      replace(await api.updateDistribution(row.id, patch));
      setToast({ kind: "ok", text: `#${row.id} 文案已保存` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const checkXhsLogin = async () => {
    setBusy("xhs-login");
    setToast(null);
    try {
      const result = await api.xhsLogin();
      setXhsLogin(result);
      if (result.logged_in) setQr(null);
      setToast({ kind: result.logged_in ? "ok" : "info", text: result.message });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const loadQr = async () => {
    setBusy("xhs-qrcode");
    setToast(null);
    try {
      const result = await api.xhsQrcode();
      if (result.logged_in) {
        setQr(null);
        setXhsLogin({ logged_in: true, message: result.message || "已登录" });
        setToast({ kind: "ok", text: "小红书已登录" });
        return;
      }
      setQr(result);
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const approve = async (row: Distribution) => {
    setBusy(`approve-${row.id}`);
    setToast(null);
    try {
      replace(await api.approveDistribution(row.id));
      setToast({ kind: "ok", text: `#${row.id} 已审核通过，可以发布` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  const publish = async (row: Distribution, force = false) => {
    if (force && !window.confirm(`#${row.id} 上次分发结果未确认。已核对平台上确实不存在这条内容，仍要重发？`)) {
      return;
    }
    setBusy(`publish-${row.id}`);
    setToast(null);
    try {
      const result = await api.publishDistribution(row.id, force);
      replace(result);
      setToast({
        kind: result.status === "published" ? "ok" : "info",
        text:
          result.status === "published"
            ? `#${row.id} 分发完成（${result.mode}${result.remote_url ? ` · ${result.remote_url}` : ""}）`
            : `#${row.id} 状态：${result.status}${result.error ? `（${result.error}）` : ""}`,
      });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
      await load();
    } finally {
      setBusy("");
    }
  };

  const remove = async (row: Distribution) => {
    if (!window.confirm(`删除分发草稿 #${row.id}？已下载的图片不会删。`)) return;
    setBusy(`del-${row.id}`);
    setToast(null);
    try {
      await api.deleteDistribution(row.id);
      setRows((previous) => previous.filter((item) => item.id !== row.id));
      setToast({ kind: "ok", text: `#${row.id} 已删除` });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: message(cause) });
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="space-y-5">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">分发</h1>
        <p className="mt-1 text-sm text-neutral-500">
          采集素材的图片 + agent 文案，审核后发到 X / QQ 频道 / 小红书；不会自动发。
        </p>
      </header>

      {config ? (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <Badge tone={config.allow_source_media ? "ok" : "err"}>
            {config.allow_source_media ? "素材分发已开启" : "素材分发已关闭"}
          </Badge>
          <Badge tone={config.x_live ? "err" : "warn"}>
            X {config.x_live ? "LIVE（会真实发帖）" : "dry-run"}
          </Badge>
          <Badge tone={config.qq_configured ? "ok" : "muted"}>
            QQ 频道 {config.qq_configured ? "已配置" : "未配置"}
          </Badge>
          <Badge tone={config.xhs_available ? "ok" : "err"}>
            小红书 {config.xhs_available ? "MCP 在线" : "MCP 未连接"}
          </Badge>
          <button
            type="button"
            disabled={Boolean(busy) || !config.xhs_available}
            onClick={() => void checkXhsLogin()}
            className="rounded-md border border-neutral-700 px-2 py-0.5 text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
          >
            {busy === "xhs-login" ? "检查中…" : "检查小红书登录"}
          </button>
          <button
            type="button"
            disabled={Boolean(busy) || !config.xhs_available || Boolean(qr)}
            onClick={() => void loadQr()}
            className="rounded-md border border-rose-800/70 bg-rose-950/30 px-2 py-0.5 text-rose-200 hover:border-rose-600 disabled:opacity-40"
          >
            {busy === "xhs-qrcode" ? "获取二维码…" : "扫码登录"}
          </button>
          {xhsLogin ? (
            <Badge tone={xhsLogin.logged_in ? "ok" : "warn"}>
              {xhsLogin.logged_in ? "已登录" : "未登录"}
            </Badge>
          ) : null}
          {!config.qq_configured ? (
            <span className="text-neutral-500">{config.qq_hint}</span>
          ) : null}
          {!config.xhs_available ? (
            <span className="text-neutral-500">{config.xhs_hint}</span>
          ) : null}
        </div>
      ) : null}

      {qr && !qr.logged_in ? (
        <section className="rounded-lg border border-rose-900/60 bg-rose-950/20 p-4">
          <div className="flex flex-wrap items-start gap-4">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={qr.image}
              alt="小红书登录二维码"
              className="h-56 w-56 rounded-md bg-white p-2"
            />
            <div className="space-y-2 text-xs text-neutral-300">
              <p className="text-sm font-medium text-neutral-100">
                用小红书 App 扫码登录
              </p>
              <p>{qr.message || "二维码已生成"}</p>
              <p className="text-neutral-500">
                二维码约 4 分钟过期；过期或失效时点「刷新二维码」。
              </p>
              <div className="flex flex-wrap gap-2 pt-1">
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void checkXhsLogin()}
                  className="rounded-md border border-emerald-800/70 bg-emerald-950/40 px-3 py-1 text-emerald-200 hover:border-emerald-600 disabled:opacity-40"
                >
                  {busy === "xhs-login" ? "检查中…" : "我已扫码，检查登录"}
                </button>
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void loadQr()}
                  className="rounded-md border border-neutral-700 px-3 py-1 text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
                >
                  {busy === "xhs-qrcode" ? "获取中…" : "刷新二维码"}
                </button>
                <button
                  type="button"
                  onClick={() => setQr(null)}
                  className="rounded-md border border-neutral-800 px-3 py-1 text-neutral-400 hover:border-neutral-600"
                >
                  关闭
                </button>
              </div>
            </div>
          </div>
        </section>
      ) : null}

      <section className="flex flex-wrap items-end gap-3 rounded-lg border border-neutral-800 bg-neutral-900/50 p-3">
        <label className="flex flex-col gap-1 text-xs text-neutral-400">
          状态
          <select value={status} onChange={(event) => setStatus(event.target.value)}>
            <option value="">全部</option>
            <option value="queued">queued</option>
            <option value="generating">generating</option>
            <option value="draft">draft</option>
            <option value="approved">approved</option>
            <option value="published">published</option>
            <option value="unconfirmed">unconfirmed</option>
            <option value="failed">failed</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-neutral-400">
          目标
          <select value={target} onChange={(event) => setTarget(event.target.value)}>
            <option value="">全部</option>
            <option value="x">X</option>
            <option value="qq">QQ 频道</option>
            <option value="xhs">小红书</option>
          </select>
        </label>
        <button
          type="button"
          onClick={() => void load()}
          className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500"
        >
          刷新
        </button>
      </section>

      {loadError ? <ErrorState detail={loadError} onRetry={() => void load()} /> : null}
      {loading ? <div className="text-sm text-neutral-500">加载中…</div> : null}

      {!loading && !loadError && rows.length === 0 ? (
        <EmptyState text="还没有分发。去「采集」页展开素材详情，点「分发到 X / QQ / 小红书」。" />
      ) : null}

      <section className="space-y-3">
        {rows.map((row) => (
          <article key={row.id} className="rounded-lg border border-neutral-800 bg-neutral-950/40 p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-400">
                <span className="text-sm font-medium text-neutral-100">#{row.id}</span>
                <Badge tone="info">
                  {row.target === "x" ? "X" : row.target === "qq" ? "QQ 频道" : "小红书"}
                </Badge>
                <Badge tone={statusTone(row.status)}>{row.status}</Badge>
                {row.mode ? <Badge tone={row.mode === "live" ? "err" : "warn"}>{row.mode}</Badge> : null}
                {row.target === "x" && row.status === "published" ? (
                  row.mode === "dry_run" ? (
                    <Badge tone="muted">dry-run 演练</Badge>
                  ) : (
                    <Badge tone={row.verified ? "ok" : "warn"}>
                      {row.verified ? "已核对可见" : "未核对"}
                    </Badge>
                  )
                ) : null}
                <span>@{row.item_author || "—"}</span>
                <span>{time(row.published_at || row.created_at)}</span>
                {row.item_url ? (
                  <a href={row.item_url} target="_blank" rel="noreferrer" className="text-sky-400 hover:text-sky-300">
                    原帖 ↗
                  </a>
                ) : null}
                {row.remote_url ? (
                  <a href={row.remote_url} target="_blank" rel="noreferrer" className="text-emerald-400 hover:text-emerald-300">
                    分发结果 ↗
                  </a>
                ) : null}
              </div>
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
              {row.media_urls.map((url, index) => (
                <a key={url} href={url} target="_blank" rel="noreferrer" aria-label={`打开图片 ${index + 1}`}>
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={url}
                    alt=""
                    loading="lazy"
                    className="h-24 w-24 rounded-md border border-neutral-800 object-cover"
                  />
                </a>
              ))}
            </div>

            {row.status === "queued" || row.status === "generating" ? (
              <p className="mt-2 text-xs text-neutral-500">
                后台生成文案中，完成后自动发布；点「刷新」看进度。
              </p>
            ) : null}

            {row.target === "xhs" ? (
              <label className="mt-3 block text-xs text-neutral-400">
                标题（{(titles[row.id] ?? row.title).length} 字，上限 20）
                <input
                  value={titles[row.id] ?? row.title}
                  disabled={row.status !== "draft"}
                  onChange={(event) =>
                    setTitles((previous) => ({ ...previous, [row.id]: event.target.value }))
                  }
                  className="mt-1 w-full"
                />
              </label>
            ) : null}

            <label className="mt-3 block text-xs text-neutral-400">
              文案（{row.caption.length} 字）
              <textarea
                rows={3}
                value={captions[row.id] ?? row.caption}
                disabled={row.status !== "draft"}
                onChange={(event) =>
                  setCaptions((previous) => ({ ...previous, [row.id]: event.target.value }))
                }
                className="mt-1 w-full"
              />
            </label>

            {row.tags.length > 0 ? (
              <div className="mt-1 flex flex-wrap gap-1">
                {row.tags.map((tag) => (
                  <Badge key={tag} tone="muted">
                    #{tag}
                  </Badge>
                ))}
              </div>
            ) : null}

            {row.error ? <p className="mt-1 break-words text-xs text-amber-400">错误：{row.error}</p> : null}

            <div className="mt-3 flex flex-wrap gap-2">
              {row.status === "draft" ? (
                <>
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void save(row)}
                    className="rounded-md border border-neutral-700 px-3 py-1.5 text-sm text-neutral-300 hover:border-neutral-500 disabled:opacity-40"
                  >
                    {busy === `save-${row.id}` ? "保存中…" : "保存文案"}
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void approve(row)}
                    className="rounded-md border border-emerald-800/70 bg-emerald-950/40 px-3 py-1.5 text-sm text-emerald-200 hover:border-emerald-600 disabled:opacity-40"
                  >
                    {busy === `approve-${row.id}` ? "审核中…" : "审核通过"}
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busy)}
                    onClick={() => void remove(row)}
                    className="rounded-md border border-red-900/70 px-3 py-1.5 text-sm text-red-300 hover:border-red-700 disabled:opacity-40"
                  >
                    删除
                  </button>
                </>
              ) : null}
              {row.status === "failed" || row.status === "queued" ? (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void remove(row)}
                  className="rounded-md border border-red-900/70 px-3 py-1.5 text-sm text-red-300 hover:border-red-700 disabled:opacity-40"
                >
                  删除任务
                </button>
              ) : null}
              {row.status === "approved" ? (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void publish(row)}
                  className="rounded-md border border-sky-800/70 bg-sky-950/40 px-3 py-1.5 text-sm text-sky-200 hover:border-sky-600 disabled:opacity-40"
                >
                  {busy === `publish-${row.id}`
                    ? "分发中…"
                    : row.target === "xhs"
                      ? "发布到小红书"
                      : "发布"}
                </button>
              ) : null}
              {row.status === "unconfirmed" ? (
                <button
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => void publish(row, true)}
                  className="rounded-md border border-amber-800/70 bg-amber-950/30 px-3 py-1.5 text-sm text-amber-200 hover:border-amber-600 disabled:opacity-40"
                >
                  已核对不存在，强制重发
                </button>
              ) : null}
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
