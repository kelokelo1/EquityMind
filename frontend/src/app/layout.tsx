import type { Metadata, Viewport } from "next";
import "./globals.css";
import SideNav from "@/components/SideNav";
import TopNotificationBell from "@/components/TopNotificationBell";

export const metadata: Metadata = {
  title: "EquityMind · 个人全栈 AI 投研工作台",
  description: "个人全栈 AI 投研与财务数据洞察平台",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#FAFBFC",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="bg-canvas text-ink antialiased">
        {/* 手机：上内容、下底部导航；平板/电脑：左侧导航 + 右内容 */}
        <div className="flex h-[100dvh] w-full flex-col overflow-hidden bg-canvas md:flex-row">
          <TopNotificationBell />
          <SideNav />
          <main className="min-h-0 min-w-0 flex-1 overflow-y-auto">{children}</main>
        </div>
      </body>
    </html>
  );
}
