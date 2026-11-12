"use client";

import { useEffect, useState } from "react";
import { api, RedFlagItem } from "@/lib/api-client";
import { useSettings } from "@/lib/settings";
import { ShieldAlert, ShieldCheck } from "lucide-react";

const LEVEL_META = {
  red: { dot: "bg-rose-500", pill: "border-rose-200 bg-rose-50 text-rose-700", label: "红灯", order: 0 },
  yellow: { dot: "bg-amber-500", pill: "border-amber-200 bg-amber-50 text-amber-700", label: "黄灯", order: 1 },
  green: { dot: "bg-emerald-500", pill: "border-emerald-200 bg-emerald-50 text-emerald-700", label: "绿灯", order: 2 },
} as const;

export default function RedFlagsCard({ code }: { code: string }) {
  const [settings] = useSettings();
  const [items, setItems] = useState<RedFlagItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeRule, setActiveRule] = useState<string | null>(null);

  useEffect(() => {
    if (!settings.showRedFlags) return;
    let cancelled = false;
    setLoading(true);
    api.financials
      .redFlags(code)
      .then((res) => {
        if (cancelled) return;
        const sorted = [...res].sort((a, b) => LEVEL_META[a.level].order - LEVEL_META[b.level].order);
        setItems(sorted);
        const firstRisk = sorted.find((x) => x.level !== "green");
        setActiveRule(firstRisk ? firstRisk.rule_name : null);
      })
      .catch(() => {
        if (!cancelled) setItems([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [code, settings.showRedFlags]);

  if (!settings.showRedFlags) return null;

  const redCount = items.filter((i) => i.level === "red").length;
  const yellowCount = items.filter((i) => i.level === "yellow").length;
  const greenCount = items.filter((i) => i.level === "green").length;
  const activeItem = items.find((i) => i.rule_name === activeRule) || null;

  return (
    <section className="card p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {redCount > 0 ? (
            <ShieldAlert size={16} className="text-rose-500" />
          ) : (
            <ShieldCheck size={16} className="text-emerald-600" />
          )}
          <span className="card-title">财务排雷红绿灯</span>
          <span className="hidden text-[11px] text-ink-muted sm:inline">基于确定性财务规则自动体检，点击标签查看明细</span>
        </div>
        {!loading && items.length > 0 && (
          <div className="flex items-center gap-2 text-[11px]">
            <span className="rounded-full bg-rose-50 px-2 py-0.5 font-medium text-rose-700">红灯 {redCount}</span>
            <span className="rounded-full bg-amber-50 px-2 py-0.5 font-medium text-amber-700">黄灯 {yellowCount}</span>
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700">绿灯 {greenCount}</span>
          </div>
        )}
      </div>

      {loading ? (
        <div className="mt-3 text-[12px] text-ink-muted">正在计算财务排雷指标...</div>
      ) : items.length === 0 ? (
        <div className="mt-3 text-[12px] text-ink-muted">暂无财务数据，请先点击右上角「同步财务数据」</div>
      ) : (
        <>
          <div className="mt-3 flex flex-wrap gap-2">
            {items.map((item) => {
              const meta = LEVEL_META[item.level];
              const selected = activeRule === item.rule_name;
              return (
                <button
                  key={item.rule_name}
                  type="button"
                  onClick={() => setActiveRule(selected ? null : item.rule_name)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] font-medium transition ${
                    meta.pill
                  } ${selected ? "ring-2 ring-ink/15" : "hover:opacity-85"}`}
                >
                  <span className={`h-2 w-2 rounded-full ${meta.dot}`} />
                  {item.rule_name}
                </button>
              );
            })}
          </div>
          {activeItem && (
            <div className="mt-3 rounded-xl border border-line bg-sunken/50 px-3.5 py-2.5 text-[12px] text-ink-soft">
              <span className="font-semibold text-ink">
                [{LEVEL_META[activeItem.level].label}] {activeItem.rule_name}：
              </span>
              {activeItem.message}
            </div>
          )}
        </>
      )}
    </section>
  );
}
