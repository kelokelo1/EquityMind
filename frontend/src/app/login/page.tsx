"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, setAuthToken } from "@/lib/api-client";
import { Lock, Sparkles } from "lucide-react";

export default function LoginPage() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!password) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.auth.login(password);
      setAuthToken(res.token);
      router.replace("/dashboard");
    } catch {
      setError("访问密码错误");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex h-full w-full items-center justify-center bg-canvas p-4">
      <form onSubmit={handleSubmit} className="card w-full max-w-sm p-7 space-y-5 shadow-float">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-rose-500 text-white">
            <Sparkles size={17} />
          </div>
          <div className="text-[18px] font-semibold tracking-tight text-ink">EquityMind</div>
        </div>

        <div className="space-y-2">
          <div className="relative flex items-center">
            <Lock size={14} className="pointer-events-none absolute left-3 text-ink-muted" />
            <input
              autoFocus
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="输入访问密码"
              className="input h-10 pl-9"
            />
          </div>
          {error && <div className="text-[12px] text-up">{error}</div>}
        </div>

        <button type="submit" disabled={loading || !password} className="btn-primary h-10 w-full">
          {loading ? "验证中..." : "进入工作台"}
        </button>
      </form>
    </div>
  );
}
