"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api-client";
import { Crosshair, Plus, Trash2, Check, X } from "lucide-react";

const OPS = [">=", "<=", ">", "<"];

/** 跟踪指标：写下你持有它的理由对应的数字（如 毛利率 >= 90%），新财报入库自动核对，不达标/恢复时提醒。 */
export default function TrackingCard({ code, onChanged }: { code: string; onChanged?: () => void }) {
  const [items, setItems] = useState<any[]>([]);
  const [metrics, setMetrics] = useState<{ key: string; label: string; is_pct: boolean }[]>([]);
  const [adding, setAdding] = useState(false);
  const [metric, setMetric] = useState("gross_margin");
  const [op, setOp] = useState(">=");
  const [value, setValue] = useState("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);

  const load = () => api.alerts.tracking(code).then(setItems).catch(() => {});
  useEffect(() => {
    load();
    api.alerts.trackMetrics().then(setMetrics).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code]);

  const meta = metrics.find((m) => m.key === metric);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (value.trim() === "" || Number.isNaN(Number(value))) return;
    setSaving(true);
    try {
      await api.alerts.createRule({
        stock_code: code,
        rule_type: "metric_check",
        threshold_json: { metric, op, value: Number(value), note: note.trim() },
      });
      setAdding(false);
      setValue("");
      setNote("");
      await load();
      onChanged?.();
    } finally {
      setSaving(false);
    }
  }

  async function remove(id: string) {
    await api.alerts.deleteRule(id);
    await load();
    onChanged?.();
  }

  return (
    <section className="card overflow-hidden">
      <div className="card-header">
        <div className="flex items-center gap-2">
          <Crosshair size={15} className="text-rose-500" />
          <span className="card-title whitespace-nowrap">跟踪指标</span>
        </div>
        <button onClick={() => setAdding((v) => !v)} className="btn-soft h-7 px-2.5 text-[12px]">
          <Plus size={12} /> 添加
        </button>
      </div>

      {adding && (
        <form onSubmit={save} className="space-y-2 border-b border-line bg-canvas/50 px-5 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <select className="input h-8 w-auto text-[12px]" value={metric} onChange={(e) => setMetric(e.target.value)}>
              {metrics.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.label}
                </option>
              ))}
            </select>
            <select className="input h-8 w-auto text-[12px]" value={op} onChange={(e) => setOp(e.target.value)}>
              {OPS.map((o) => (
                <option key={o}>{o}</option>
              ))}
            </select>
            <input
              className="input h-8 w-24 text-[12px]"
              inputMode="decimal"
              placeholder="数值"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
            <span className="text-[12px] text-ink-muted">{meta?.is_pct ? "%" : ""}</span>
          </div>
          <input
            className="input h-8 w-full text-[12px]"
            placeholder="为什么盯它（可选），比如：提价逻辑成立的前提"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setAdding(false)} className="btn-ghost h-7 px-3 text-[12px]">
              取消
            </button>
            <button type="submit" disabled={saving} className="btn-primary h-7 px-3 text-[12px]">
              {saving ? "保存中…" : "保存"}
            </button>
          </div>
        </form>
      )}

      <div className="divide-y divide-line">
        {items.map((it) => {
          const c = it.current || {};
          const pass = c.passed;
          return (
            <div key={it.id} className="flex items-start gap-3 px-5 py-3">
              <span
                className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full ${
                  pass === true ? "bg-down-soft text-down" : pass === false ? "bg-up-soft text-up" : "bg-sunken text-ink-muted"
                }`}
              >
                {pass === true ? <Check size={12} /> : pass === false ? <X size={12} /> : "?"}
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-[13px] text-ink">
                  {c.label} {it.op} {it.value}
                  {c.is_pct ? "%" : ""}
                  <span className="num ml-2 text-[12px] text-ink-muted">
                    当前 {c.display}
                    {c.as_of ? `（${c.as_of}）` : "（暂无数据）"}
                  </span>
                </div>
                {it.note && <div className="mt-0.5 truncate text-[12px] text-ink-muted">{it.note}</div>}
              </div>
              <button onClick={() => remove(it.id)} className="btn-ghost h-7 w-7 p-0 text-ink-muted" title="删除">
                <Trash2 size={13} />
              </button>
            </div>
          );
        })}
        {items.length === 0 && !adding && (
          <div className="px-5 py-6 text-[12px] text-ink-muted">
            把你看好它的理由写成数字，比如「毛利率 ≥ 90%」「营收同比 ≥ 10%」。新财报同步后自动核对，不达标会提醒你。
          </div>
        )}
      </div>
    </section>
  );
}
