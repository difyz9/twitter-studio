"use client";

import "./globals.css";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { api } from "@/lib/api";
import type { Health } from "@/lib/types";

const NAV = [
  { href: "/", label: "概览" },
  { href: "/collect", label: "采集" },
  { href: "/watch", label: "监听" },
  { href: "/drafts", label: "草稿" },
  { href: "/distribute", label: "分发" },
  { href: "/publish", label: "发布" },
  { href: "/engage", label: "互动" },
  { href: "/growth", label: "增长" },
  { href: "/settings", label: "设置" },
];

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [health, setHealth] = useState<Health | null>(null);
  const [error, setError] = useState("");
  const [checkingHealth, setCheckingHealth] = useState(true);

  useEffect(() => {
    let alive = true;
    api
      .health()
      .then((data) => {
        if (alive) setHealth(data);
      })
      .catch((cause: unknown) => {
        if (alive) setError(cause instanceof Error ? cause.message : String(cause));
      })
      .finally(() => {
        if (alive) setCheckingHealth(false);
      });
    return () => {
      alive = false;
    };
  }, []);

  const isActive = (href: string) =>
    href === "/" ? pathname === "/" || pathname === "" : pathname.startsWith(href);

  return (
    <html lang="zh-CN">
      <body className="min-h-screen">
        <title>twitter-studio</title>
        <div className="app-shell">
          <a className="app-skip-link" href="#main-content">跳到主要内容</a>
          <aside className="app-sidebar">
            <div className="app-brand">
              <span className="app-brand-mark" aria-hidden="true">TS</span>
              <div className="app-brand-copy">
                <div className="app-brand-title">twitter-studio</div>
                <div className="app-brand-description">采集 · 出稿 · 审核 · 发布 · 互动 · 增长</div>
              </div>
            </div>

            <nav className="app-nav" aria-label="主导航">
              {NAV.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={isActive(item.href) ? "page" : undefined}
                  className="app-nav-link text-sm"
                >
                  {item.label}
                </Link>
              ))}
            </nav>

            <div className="app-sidebar-footer space-y-2 text-xs" aria-live="polite">
              {health ? (
                health.dry_run ? (
                  <div className="rounded-md border border-amber-800/60 bg-amber-950/40 px-3 py-2 text-amber-300">
                    dry-run 模式，不会真实发帖
                  </div>
                ) : (
                  <div className="rounded-md border border-red-900/70 bg-red-950/50 px-3 py-2 text-red-300">
                    LIVE 模式 · 会真实发帖
                  </div>
                )
              ) : checkingHealth ? (
                <div className="rounded-md border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-neutral-400">
                  正在连接后端…
                </div>
              ) : (
                <div
                  title={error || undefined}
                  aria-label={error ? `后端未连接。${error}` : undefined}
                  className="rounded-md border border-neutral-800 bg-neutral-900/60 px-3 py-2 text-neutral-400"
                >
                  后端未连接
                </div>
              )}
              {health ? (
                <div className="app-health-details">
                  v{health.version} · db {health.database} · 调度 {health.scheduler ? "开" : "关"}
                </div>
              ) : null}
            </div>
          </aside>

          <main id="main-content" className="app-main" tabIndex={-1}>
            <div className="app-content">{children}</div>
          </main>
        </div>
      </body>
    </html>
  );
}
