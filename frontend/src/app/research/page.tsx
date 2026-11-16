import { redirect } from "next/navigation";

// 研报与假设已并入个股页（AI 速览、跟踪指标），旧入口回到自选总览
export default function Page() {
  redirect("/dashboard");
}
