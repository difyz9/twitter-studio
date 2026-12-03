"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { Badge } from "@/components/Badge";
import { Field } from "@/components/Field";
import { Toast, type ToastKind } from "@/components/Toast";
import { api } from "@/lib/api";
import type { SettingsInfo, SettingsUpdate } from "@/lib/types";

type CapsForm = {
  daily_limit: string;
  min_gap_minutes: string;
  active_hours: string;
  engage_max_per_day: string;
  engage_min_gap_minutes: string;
  engage_max_per_target_per_day: string;
  engage_target_window_minutes: string;
};

const EMPTY_FORM: CapsForm = {
  daily_limit: "",
  min_gap_minutes: "",
  active_hours: "",
  engage_max_per_day: "",
  engage_min_gap_minutes: "",
  engage_max_per_target_per_day: "",
  engage_target_window_minutes: "",
};

function toForm(info: SettingsInfo): CapsForm {
  return {
    daily_limit: String(info.daily_limit),
    min_gap_minutes: String(info.min_gap_minutes),
    active_hours: info.active_hours,
    engage_max_per_day: String(info.engage_max_per_day),
    engage_min_gap_minutes: String(info.engage_min_gap_minutes),
    engage_max_per_target_per_day: String(info.engage_max_per_target_per_day),
    engage_target_window_minutes: String(info.engage_target_window_minutes),
  };
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<SettingsInfo | null>(null);
  const [form, setForm] = useState<CapsForm>(EMPTY_FORM);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [toast, setToast] = useState<{ kind: ToastKind; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError("");
    try {
      const info = await api.settings();
      setSettings(info);
      setForm(toForm(info));
    } catch (cause: unknown) {
      setLoadError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const update = (key: keyof CapsForm, value: string) => {
    setForm((previous) => ({ ...previous, [key]: value }));
  };

  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const payload: SettingsUpdate = {
      daily_limit: Number(form.daily_limit),
      min_gap_minutes: Number(form.min_gap_minutes),
      active_hours: form.active_hours.trim(),
      engage_max_per_day: Number(form.engage_max_per_day),
      engage_min_gap_minutes: Number(form.engage_min_gap_minutes),
      engage_max_per_target_per_day: Number(form.engage_max_per_target_per_day),
      engage_target_window_minutes: Number(form.engage_target_window_minutes),
    };
    const invalid = Object.entries(payload).some(
      ([key, value]) => key !== "active_hours" && (typeof value !== "number" || Number.isNaN(value)),
    );
    if (invalid) {
      setToast({ kind: "err", text: "限额必须是数字；时段写成 7-23 或 22-6" });
      return;
    }
    setSaving(true);
    setToast(null);
    try {
      const updated = await api.updateSettings(payload);
      setSettings(updated);
      setForm(toForm(updated));
      setToast({ kind: "ok", text: "已保存，下面显示的是服务端返回值" });
    } catch (cause: unknown) {
      setToast({ kind: "err", text: cause instanceof Error ? cause.message : String(cause) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">设置</h1>
        <p className="mt-1 text-sm text-neutral-500">
          限额写进 settings 表，覆盖环境变量默认值；dry-run 与账号等运行态只读。
        </p>
      </header>

      {loadError ? (
        <div className="rounded-lg border border-red-900/70 bg-red-950/40 px-4 py-3 text-sm text-red-300">
          {loadError}
        </div>
      ) : null}

      {loading ? <div className="text-sm text-neutral-500">加载中…</div> : null}

      {settings ? (
        <section className="flex flex-wrap items-center gap-2 text-xs">
          <Badge tone={settings.dry_run ? "warn" : "err"}>
            {settings.dry_run ? "dry-run" : "LIVE"}
          </Badge>
          <Badge tone={settings.llm_configured ? "ok" : "err"}>
            LLM {settings.llm_configured ? "已配置" : "未配置（出稿会 503）"}
          </Badge>
          <Badge tone={settings.image_configured ? "ok" : "muted"}>
            配图 {settings.image_configured ? "已配置" : "未配置（skipped）"}
          </Badge>
          <Badge tone="muted">发布账号 {settings.publish_username || "（未设置）"}</Badge>
        </section>
      ) : null}

      <form onSubmit={save} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <Field label="每日发帖上限" hint="1–20">
          <input
            type="number"
            min={1}
            max={20}
            value={form.daily_limit}
            onChange={(event) => update("daily_limit", event.target.value)}
          />
        </Field>
        <Field label="最小发帖间隔（分钟）" hint="0–1440">
          <input
            type="number"
            min={0}
            max={1440}
            value={form.min_gap_minutes}
            onChange={(event) => update("min_gap_minutes", event.target.value)}
          />
        </Field>
        <Field label="允许发帖时段" hint="7-23；22-6 可跨零点；留空不限">
          <input
            value={form.active_hours}
            onChange={(event) => update("active_hours", event.target.value)}
            placeholder="7-23"
          />
        </Field>
        <Field label="每日评论上限" hint="0–20">
          <input
            type="number"
            min={0}
            max={20}
            value={form.engage_max_per_day}
            onChange={(event) => update("engage_max_per_day", event.target.value)}
          />
        </Field>
        <Field label="评论最小间隔（分钟）" hint="0–1440">
          <input
            type="number"
            min={0}
            max={1440}
            value={form.engage_min_gap_minutes}
            onChange={(event) => update("engage_min_gap_minutes", event.target.value)}
          />
        </Field>
        <Field label="单账号每日评论" hint="0 表示暂停该账号">
          <input
            type="number"
            min={0}
            max={10}
            value={form.engage_max_per_target_per_day}
            onChange={(event) => update("engage_max_per_target_per_day", event.target.value)}
          />
        </Field>
        <Field label="候选时间窗（分钟）" hint="白名单账号帖子多久内算新">
          <input
            type="number"
            min={5}
            max={1440}
            value={form.engage_target_window_minutes}
            onChange={(event) => update("engage_target_window_minutes", event.target.value)}
          />
        </Field>
        <div className="flex items-end">
          <button
            type="submit"
            disabled={saving}
            className="rounded-md border border-neutral-700 bg-neutral-800 px-4 py-1.5 text-sm hover:border-neutral-500"
          >
            {saving ? "保存中…" : "保存限额"}
          </button>
        </div>
      </form>

      <Toast
        message={toast?.text ?? ""}
        kind={toast?.kind ?? "info"}
        onClose={() => setToast(null)}
      />
    </div>
  );
}
