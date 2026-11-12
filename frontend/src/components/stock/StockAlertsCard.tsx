"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api-client";
import { Bell, Plus, Trash2 } from "lucide-react";

const QUICK = [
  { key: "price_below", label: "股价低于", unit: "元" },
  { key: "pct_move", label: "单日涨跌超过", unit: "%" },
  { key: "pe_ttm_below", label: "PE-TTM 低于", unit: "倍" },
  { key: "pe_percentile_low", label: "PE 5年分位低于", unit: "%" },
  { key: "new_filing", label: "发布新定期报告", unit: "" },
  { key: "red_flag_triggered", label: "出现财务红灯", unit: "" },
];
const LABEL: Record<string, string> = Object.fromEntries(QUICK.map((q) => [q.key, q.label]));

/** 个股页里的提醒：直接设，不用去告警中心选股票；下面列这只股票最近的提醒。 */
export default function StockAlertsCard({ code, refreshKey = 0 }: { code: string; refreshKey?: number }) {
  const [rules, setRules] = useState<any[]>([]);
  const [notes, setNotes] = useState<any[]>([]);
  const [type, setType] = useState(QUICK[0].key);
  const [value, setValue] = useState("");
  const [saving, setSaving] = useState(false);

  async function load() {
    try {
      const [r, n] = await Promise.all([api.alerts.listRules(code), api.alerts.listNotifications(false, code)]);
      setRules(r.filter((x: any) => x.rule_type !== "metric_check"));
      setNotes(n.slice(0, 5));
    } catch {}
  }
  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, refreshKey]);

  const meta = QUICK.find((q) => q.key === type)!;

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (meta.unit && (value.trim() === "" || Number.isNaN(Number(value)))) return;
    setSaving(true);
    try {
      await api.alerts.createRule({
        stock_code: code,
        rule_type: type,
        threshold_json: meta.unit ? { value: Number(value), unit: meta.unit } : undefined,
      });
      setValue("");
      await load();
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card overflow-hidden">
      <div className="card-header">
        <div className="flex items-center gap-2">
          <Bell size={15} className="text-rose-500" />
          <span className="card-title whitespace-nowrap">提醒</span>
        </div>
      </div>
      <form onSubmit={add} className="flex flex-wrap items-center gap-2 border-b border-line px-5 py-3">
        <select className="input h-8 w-auto text-[12px]" value={type} onChange={(e) => setType(e.target.value)}>
          {QUICK.map((q) => (
            <option key={q.key} value={q.key}>
              {q.label}
            </option>
          ))}
        </select>
        {meta.unit && (
          <>
            <input
              className="input h-8 w-24 text-[12px]"
              inputMode="decimal"
              placeholder="数值"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
            <span className="text-[12px] text-ink-muted">{meta.unit}</span>
          </>
        )}
        <button type="submit" disabled={saving} className="btn-primary h-8 px-3 text-[12px]">
          <Plus size={12} /> 设提醒
        </button>
      </form>
      <div className="divide-y divide-line">
        {rules.map((r) => (
          <div key={r.id} className="flex items-center gap-2 px-5 py-2.5 text-[13px]">
            <span className={r.is_enabled ? "text-ink" : "text-ink-muted line-through"}>
              {LABEL[r.rule_type] || r.rule_type}
              {r.threshold_json?.value != null ? ` ${r.threshold_json.value}${r.threshold_json.unit || ""}` : ""}
            </span>
            <span className="flex-1" />
            <button onClick={() => api.alerts.deleteRule(r.id).then(load)} className="btn-ghost h-7 w-7 p-0 text-ink-muted" title="删除">
              <Trash2 size={13} />
            </button>
          </div>
        ))}
        {notes.length > 0 && (
          <div className="bg-canvas/50 px-5 py-2 text-[11px] font-medium text-ink-muted">最近提醒</div>
        )}
        {notes.map((n) => (
          <div key={n.id} className="px-5 py-2.5">
            <div className={`text-[13px] ${n.is_read ? "text-ink-soft" : "font-medium text-ink"}`}>{n.title}</div>
            <div className="mt-0.5 whitespace-pre-line text-[12px] text-ink-muted">{n.summary_markdown}</div>
          </div>
        ))}
        {rules.length === 0 && notes.length === 0 && (
          <div className="px-5 py-5 text-[12px] text-ink-muted">还没有提醒。每天 9:00、12:00、17:00 自动检查。</div>
        )}
      </div>
    </section>
  );
}
