"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { api } from "@/lib/api-client";
import { AlertTriangle, Bell, Check, CheckCircle2, X } from "lucide-react";

interface NotifItem {
  id: string;
  stock_code: string;
  title: string;
  summary_markdown: string;
  is_read: boolean;
  created_at: string;
}

interface ToastItem {
  key: string;
  title: string;
  body: string;
  level: "success" | "warning" | "error";
}

function classifyLevel(title: string): "success" | "warning" | "error" {
  if (title.includes("达标") || title.includes("恢复") || title.includes("confirmed")) return "success";
  if (title.includes("失败") || title.includes("红灯") || title.includes("证伪")) return "error";
  return "warning";
}

export default function TopNotificationBell() {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<NotifItem[]>([]);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const seenIdsRef = useRef<Set<string>>(new Set());
  const initializedRef = useRef(false);
  const boxRef = useRef<HTMLDivElement | null>(null);

  const pushToast = useCallback((toast: ToastItem) => {
    setToasts((prev) => [toast, ...prev.filter((t) => t.key !== toast.key)].slice(0, 3));
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.key !== toast.key));
    }, 8000);
  }, []);

  const fetchUnread = useCallback(async () => {
    if (pathname?.startsWith("/login")) return;
    try {
      const list: NotifItem[] = await api.alerts.listNotifications(true);
      setItems(list);
      if (initializedRef.current) {
        for (const n of list) {
          if (!seenIdsRef.current.has(n.id)) {
            pushToast({
              key: n.id,
              title: n.title,
              body: n.summary_markdown?.slice(0, 120) || "",
              level: classifyLevel(n.title),
            });
          }
        }
      }
      for (const n of list) seenIdsRef.current.add(n.id);
      initializedRef.current = true;
    } catch {
      // 未登录或接口不可用时静默
    }
  }, [pathname, pushToast]);

  useEffect(() => {
    fetchUnread();
    const timer = window.setInterval(fetchUnread, 30000);
    const onCustomNotify = (e: Event) => {
      const detail = (e as CustomEvent<{ title: string; body?: string; level?: "success" | "warning" | "error" }>).detail;
      if (detail?.title) {
        pushToast({
          key: `custom-${Date.now()}`,
          title: detail.title,
          body: (detail.body || "").slice(0, 140),
          level: detail.level || classifyLevel(detail.title),
        });
      }
      fetchUnread();
    };
    window.addEventListener("equitymind:notify", onCustomNotify);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("equitymind:notify", onCustomNotify);
    };
  }, [fetchUnread, pushToast]);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  if (pathname?.startsWith("/login")) return null;

  async function markOneRead(id: string) {
    try {
      await api.alerts.markRead(id);
      setItems((prev) => prev.filter((x) => x.id !== id));
    } catch {}
  }

  async function markAllRead() {
    await Promise.all(items.map((x) => api.alerts.markRead(x.id).catch(() => {})));
    setItems([]);
  }

  return (
    <>
      {/* 右上角浮动通知铃铛 */}
      <div ref={boxRef} className="fixed right-4 top-3.5 z-40">
        <button
          type="button"
          onClick={() => {
            setOpen((v) => !v);
            if (!open) fetchUnread();
          }}
          title="通知与告警"
          className="relative flex h-9 w-9 items-center justify-center rounded-full border border-line bg-surface/95 text-ink-soft shadow-sm backdrop-blur transition hover:border-line-strong hover:text-ink"
        >
          <Bell size={16} />
          {items.length > 0 && (
            <span className="num absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-semibold text-white">
              {items.length > 9 ? "9+" : items.length}
            </span>
          )}
        </button>

        {open && (
          <div className="animate-pop-in absolute right-0 mt-2 w-80 max-w-[90vw] overflow-hidden rounded-2xl border border-line bg-surface shadow-float">
            <div className="flex items-center justify-between border-b border-line px-3.5 py-2.5">
              <span className="text-[13px] font-semibold text-ink">未读通知 ({items.length})</span>
              <div className="flex items-center gap-2 text-[11px]">
                {items.length > 0 && (
                  <button type="button" onClick={markAllRead} className="text-ink-muted hover:text-ink">
                    全部已读
                  </button>
                )}
                <Link href="/alerts" onClick={() => setOpen(false)} className="text-rose-600 hover:underline">
                  告警中心
                </Link>
              </div>
            </div>
            <div className="max-h-80 divide-y divide-line overflow-y-auto">
              {items.length === 0 ? (
                <div className="px-4 py-8 text-center text-[12px] text-ink-muted">暂无未读通知</div>
              ) : (
                items.map((n) => {
                  const lvl = classifyLevel(n.title);
                  return (
                    <div key={n.id} className="flex items-start gap-2.5 px-3.5 py-2.5 hover:bg-sunken/50">
                      <span className="mt-0.5 shrink-0">
                        {lvl === "success" ? (
                          <CheckCircle2 size={14} className="text-emerald-600" />
                        ) : (
                          <AlertTriangle size={14} className={lvl === "error" ? "text-rose-600" : "text-amber-500"} />
                        )}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="text-[12px] font-medium text-ink">{n.title}</div>
                        <div className="mt-0.5 line-clamp-2 text-[11px] text-ink-muted">{n.summary_markdown}</div>
                      </div>
                      <button
                        type="button"
                        onClick={() => markOneRead(n.id)}
                        title="标为已读"
                        className="shrink-0 rounded p-1 text-ink-muted hover:bg-sunken hover:text-ink"
                      >
                        <Check size={13} />
                      </button>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        )}
      </div>

      {/* 右上角实时弹窗通知/警告 Toast */}
      {toasts.length > 0 && (
        <div className="pointer-events-none fixed right-4 top-14 z-50 flex w-80 max-w-[90vw] flex-col gap-2">
          {toasts.map((t) => (
            <div
              key={t.key}
              className={`pointer-events-auto animate-pop-in flex items-start gap-2.5 rounded-xl border bg-surface p-3 shadow-float ${
                t.level === "success"
                  ? "border-emerald-300"
                  : t.level === "error"
                    ? "border-rose-300"
                    : "border-amber-300"
              }`}
            >
              <span className="mt-0.5 shrink-0">
                {t.level === "success" ? (
                  <CheckCircle2 size={16} className="text-emerald-600" />
                ) : (
                  <AlertTriangle size={16} className={t.level === "error" ? "text-rose-600" : "text-amber-500"} />
                )}
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-[12px] font-semibold text-ink">{t.title}</div>
                {t.body && <div className="mt-0.5 line-clamp-3 text-[11px] text-ink-muted">{t.body}</div>}
                <Link href="/alerts" className="mt-1 inline-block text-[11px] text-rose-600 hover:underline">
                  查看详情 →
                </Link>
              </div>
              <button
                type="button"
                onClick={() => setToasts((prev) => prev.filter((x) => x.key !== t.key))}
                className="shrink-0 text-ink-muted hover:text-ink"
              >
                <X size={13} />
              </button>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
