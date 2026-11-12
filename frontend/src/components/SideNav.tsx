"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { api, clearAuthToken } from "@/lib/api-client";
import { LayoutDashboard, BookOpen, Bell, Activity, Sparkles, LogOut, Settings, CandlestickChart, Wallet } from "lucide-react";

const NAV_ITEMS = [
  { href: "/dashboard", label: "自选股总览", short: "总览", icon: LayoutDashboard },
  { href: "/market", label: "行情", short: "行情", icon: CandlestickChart },
  { href: "/paper", label: "模拟盘", short: "模拟盘", icon: Wallet },
  { href: "/reader", label: "财报精读", short: "精读", icon: BookOpen },
  { href: "/alerts", label: "告警中心", short: "告警", icon: Bell },
  { href: "/admin/observability", label: "可观测性", short: "观测", icon: Activity },
];

export default function SideNav() {
  const pathname = usePathname();
  const router = useRouter();
  const [authEnabled, setAuthEnabled] = useState(false);

  useEffect(() => {
    api.auth
      .status()
      .then((res) => setAuthEnabled(Boolean(res.auth_enabled)))
      .catch(() => {});
  }, []);

  if (pathname?.startsWith("/login")) return null;

  function handleLogout() {
    clearAuthToken();
    router.replace("/login");
  }

  const isActive = (href: string) =>
    pathname?.startsWith(href) || (href === "/dashboard" && pathname?.startsWith("/stock/"));

  return (
    <>
    {/* 手机底部导航 */}
    <nav
      className="order-last flex shrink-0 items-stretch border-t border-line bg-surface/95 backdrop-blur md:hidden"
      style={{ paddingBottom: "env(safe-area-inset-bottom)" }}
    >
      {NAV_ITEMS.map((item) => {
        const active = isActive(item.href);
        const Icon = item.icon;
        return (
          <Link
            key={item.href}
            href={item.href}
            className={`flex flex-1 flex-col items-center justify-center gap-0.5 py-1.5 text-[10px] ${
              active ? "font-semibold text-rose-600" : "text-ink-muted"
            }`}
          >
            <Icon size={19} strokeWidth={active ? 2.1 : 1.75} />
            {item.short}
          </Link>
        );
      })}
      <Link
        href="/settings"
        className={`flex flex-1 flex-col items-center justify-center gap-0.5 py-1.5 text-[10px] ${
          isActive("/settings") ? "font-semibold text-rose-600" : "text-ink-muted"
        }`}
      >
        <Settings size={19} strokeWidth={isActive("/settings") ? 2.1 : 1.75} />
        设置
      </Link>
    </nav>

    {/* 平板/电脑左侧导航：xl 以下只显示图标，给内容让出宽度 */}
    <aside className="hidden w-16 shrink-0 flex-col border-r border-line bg-surface md:flex xl:w-52">
      <div className="flex items-center gap-2.5 border-b border-line px-3.5 py-4 xl:px-5">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-rose-500 text-white shadow-sm">
          <Sparkles size={16} strokeWidth={2.2} />
        </div>
        <div className="hidden text-[15px] font-semibold tracking-tight text-ink xl:block">EquityMind</div>
      </div>

      <nav className="flex-1 space-y-1 px-2.5 py-4 xl:px-3">
        {NAV_ITEMS.map((item) => {
            const active = isActive(item.href);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              title={item.label}
              className={`group relative flex items-center gap-3 rounded-xl px-2.5 py-2.5 transition-colors xl:px-3 ${
                active
                  ? "bg-rose-50 text-rose-600 font-semibold"
                  : "text-ink-soft hover:bg-sunken/80 hover:text-ink font-medium"
              }`}
            >
              {active && (
                <span className="absolute left-0 top-2 bottom-2 w-[3px] rounded-r-full bg-rose-500" />
              )}
              <Icon
                size={17}
                strokeWidth={active ? 2.1 : 1.75}
                className={active ? "text-rose-500" : "text-ink-muted group-hover:text-ink-soft"}
              />
              <span className="hidden text-[13px] xl:inline">{item.label}</span>
            </Link>
          );
        })}
      </nav>

      <div className={`border-t border-line px-2.5 pt-2.5 xl:px-3 xl:pt-3 ${authEnabled ? "" : "pb-2.5 xl:pb-3"}`}>
        <Link
          href="/settings"
          title="设置"
          className={`flex items-center gap-3 rounded-xl px-2.5 py-2 transition-colors xl:px-3 ${
            isActive("/settings")
              ? "bg-rose-50 font-semibold text-rose-600"
              : "font-medium text-ink-soft hover:bg-sunken/80 hover:text-ink"
          }`}
        >
          <Settings size={16} strokeWidth={isActive("/settings") ? 2.1 : 1.75} />
          <span className="hidden text-[13px] xl:inline">设置</span>
        </Link>
      </div>
      {authEnabled && (
        <div className="p-2.5 pt-1 xl:p-3 xl:pt-1">
          <button
            onClick={handleLogout}
            className="btn-ghost w-full justify-start gap-2.5 px-2.5 text-[12px] xl:px-3"
          >
            <LogOut size={15} />
            <span className="hidden xl:inline">退出登录</span>
          </button>
        </div>
      )}
    </aside>
    </>
  );
}
