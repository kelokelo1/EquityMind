"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api-client";
import StockPickerInput from "@/components/StockPickerInput";
import { Bell, Plus, Play, Trash2, Check, X, ArrowUpRight } from "lucide-react";

const RULE_TYPES = [
  { key: "pe_percentile_low", label: "PE 分位低估", unit: "%", defaultVal: "20" },
  { key: "pe_ttm_below", label: "PE-TTM 低于", unit: "x", defaultVal: "25" },
  { key: "pct_move", label: "单日涨跌超过", unit: "%", defaultVal: "5" },
  { key: "price_below", label: "股价低于", unit: "元", defaultVal: "" },
  { key: "red_flag_triggered", label: "财务红灯预警", unit: "", defaultVal: "" },
  { key: "new_filing", label: "新财报/公告发布", unit: "", defaultVal: "" },
];

export default function AlertsPage() {
  const [rules, setRules] = useState<any[]>([]);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [checking, setChecking] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  // 新建弹窗
  const [modalOpen, setModalOpen] = useState(false);
  const [stockCode, setStockCode] = useState("");
  const [ruleType, setRuleType] = useState(RULE_TYPES[0].key);
  const [thresholdVal, setThresholdVal] = useState("20");
  const [channel, setChannel] = useState("in_app");
  const [webhookUrl, setWebhookUrl] = useState("");
  const [saving, setSaving] = useState(false);

  async function load() {
    try {
      const [r, n] = await Promise.all([
        api.alerts.listRules(),
        api.alerts.listNotifications(unreadOnly),
      ]);
      setRules(r);
      setNotifications(n);
    } catch {}
  }

  useEffect(() => {
    load();
  }, [unreadOnly]);

  function showToast(msg: string) {
    setToast(msg);
    setTimeout(() => setToast((c) => (c === msg ? null : c)), 2500);
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!stockCode.trim()) return;
    setSaving(true);
    try {
      const meta = RULE_TYPES.find((x) => x.key === ruleType);
      const threshold_json =
        thresholdVal.trim() !== "" && !Number.isNaN(Number(thresholdVal))
          ? { value: Number(thresholdVal), unit: meta?.unit || "" }
          : undefined;
      await api.alerts.createRule({
        stock_code: stockCode.trim().toUpperCase(),
        rule_type: ruleType,
        threshold_json,
        channel,
        webhook_url: channel === "webhook" && webhookUrl.trim() ? webhookUrl.trim() : undefined,
      });
      setModalOpen(false);
      setStockCode("");
      setWebhookUrl("");
      await load();
      showToast("告警规则已创建");
    } finally {
      setSaving(false);
    }
  }

  async function handleToggle(rule: any) {
    await api.alerts.toggleRule(rule.id, !rule.is_enabled);
    await load();
  }

  async function handleDelete(id: string) {
    await api.alerts.deleteRule(id);
    await load();
  }

  async function handleCheckNow() {
    setChecking(true);
    try {
      const res = await api.alerts.checkNow();
      await load();
      showToast(`检查完成，触发 ${res.triggered_count} 条通知`);
    } finally {
      setChecking(false);
    }
  }

  async function handleMarkRead(id: string) {
    await api.alerts.markRead(id);
    await load();
  }

  const ruleLabel = (k: string) => RULE_TYPES.find((x) => x.key === k)?.label || (k === "metric_check" ? "跟踪指标" : k);

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 p-4 md:space-y-6 md:p-8 animate-fade-in">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">告警中心</h1>
        <div className="flex items-center gap-2">
          {toast && (
            <span className="rounded-full bg-rose-50 px-3 py-1 text-[12px] text-rose-600 border border-rose-200">
              {toast}
            </span>
          )}
          <button onClick={handleCheckNow} disabled={checking} className="btn-outline h-8 px-3 text-[12px]">
            <Play size={12} /> {checking ? "检查中..." : "立即检查"}
          </button>
          <button onClick={() => setModalOpen(true)} className="btn-primary h-8 px-3.5 text-[12px]">
            <Plus size={14} /> 新建规则
          </button>
        </div>
      </header>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* 左侧规则列表 */}
        <section className="card overflow-hidden lg:col-span-6">
          <div className="card-header">
            <span className="card-title">监控规则 ({rules.length})</span>
          </div>
          <div className="divide-y divide-line">
            {rules.map((r) => (
              <div key={r.id} className="flex items-center justify-between gap-3 px-5 py-3.5 hover:bg-sunken/40">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <Link
                      href={`/stock/${encodeURIComponent(r.stock_code)}`}
                      className="num inline-flex items-center gap-0.5 font-semibold text-ink hover:text-rose-600"
                    >
                      {r.stock_code} <ArrowUpRight size={12} />
                    </Link>
                    <span className="chip bg-rose-50 text-rose-600">{ruleLabel(r.rule_type)}</span>
                    {r.threshold_json?.value != null && (
                      <span className="num text-[12px] text-ink-soft">
                        {r.threshold_json.value}
                        {r.threshold_json.unit || ""}
                      </span>
                    )}
                  </div>
                  <div className="mt-1 text-[11px] text-ink-muted">
                    通道：{r.channel === "webhook" ? "Webhook" : "站内通知"}
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    onClick={() => handleToggle(r)}
                    className={`chip cursor-pointer ${
                      r.is_enabled ? "bg-down-soft text-down" : "bg-sunken text-ink-muted"
                    }`}
                  >
                    {r.is_enabled ? "已启用" : "已停用"}
                  </button>
                  <button
                    onClick={() => handleDelete(r.id)}
                    className="btn-ghost h-7 w-7 p-0 hover:text-up"
                    title="删除"
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            ))}
            {rules.length === 0 && (
              <div className="px-5 py-14 text-center">
                <button onClick={() => setModalOpen(true)} className="btn-soft h-8 px-3 text-[12px]">
                  <Plus size={13} /> 新建监控规则
                </button>
              </div>
            )}
          </div>
        </section>

        {/* 右侧通知记录 */}
        <section className="card overflow-hidden lg:col-span-6">
          <div className="card-header">
            <div className="flex items-center gap-2">
              <Bell size={14} className="text-rose-500" />
              <span className="card-title">触发通知 ({notifications.length})</span>
            </div>
            <div className="seg">
              <button
                onClick={() => setUnreadOnly(false)}
                className={`seg-item ${!unreadOnly ? "seg-item-active" : ""}`}
              >
                全部
              </button>
              <button
                onClick={() => setUnreadOnly(true)}
                className={`seg-item ${unreadOnly ? "seg-item-active" : ""}`}
              >
                仅未读
              </button>
            </div>
          </div>

          <div className="divide-y divide-line">
            {notifications.map((n) => (
              <div key={n.id} className={`px-5 py-3.5 ${!n.is_read ? "bg-rose-50/35" : ""}`}>
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="num text-[12px] font-medium text-rose-600">{n.stock_code}</span>
                    <span className="text-[13px] font-semibold text-ink">{n.title}</span>
                  </div>
                  {!n.is_read && (
                    <button
                      onClick={() => handleMarkRead(n.id)}
                      className="btn-soft h-6 px-2 text-[11px]"
                    >
                      <Check size={11} /> 已读
                    </button>
                  )}
                </div>
                {n.summary_markdown && (
                  <div className="mt-1.5 whitespace-pre-wrap text-[12.5px] leading-relaxed text-ink-soft">
                    {n.summary_markdown}
                  </div>
                )}
                {n.created_at && (
                  <div className="num mt-1.5 text-[11px] text-ink-muted">
                    {new Date(n.created_at).toLocaleString("zh-CN")}
                  </div>
                )}
              </div>
            ))}
            {notifications.length === 0 && (
              <div className="px-5 py-14 text-center text-[12px] text-ink-muted">暂无触发通知</div>
            )}
          </div>
        </section>
      </div>

      {/* 新建告警规则弹窗 */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4 backdrop-blur-[2px]"
          onClick={() => setModalOpen(false)}
        >
          <form
            onSubmit={handleCreate}
            onClick={(e) => e.stopPropagation()}
            className="animate-pop-in w-full max-w-md max-h-[88dvh] overflow-y-auto rounded-2xl border border-line bg-surface p-4 shadow-float space-y-4 sm:p-6"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-[15px] font-semibold text-ink">新建监控规则</h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="btn-ghost h-7 w-7 p-0"
              >
                <X size={15} />
              </button>
            </div>

            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-[12px] font-medium text-ink-soft">标的</label>
                <StockPickerInput value={stockCode} onChange={setStockCode} />
              </div>
              <div>
                <label className="mb-1 block text-[12px] font-medium text-ink-soft">触发条件</label>
                <select
                  value={ruleType}
                  onChange={(e) => {
                    setRuleType(e.target.value);
                    const m = RULE_TYPES.find((x) => x.key === e.target.value);
                    setThresholdVal(m?.defaultVal || "");
                  }}
                  className="input"
                >
                  {RULE_TYPES.map((t) => (
                    <option key={t.key} value={t.key}>
                      {t.label}
                    </option>
                  ))}
                </select>
              </div>
              {RULE_TYPES.find((x) => x.key === ruleType)?.unit && (
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-ink-soft">
                    阈值 ({RULE_TYPES.find((x) => x.key === ruleType)?.unit})
                  </label>
                  <input
                    type="number"
                    step="any"
                    value={thresholdVal}
                    onChange={(e) => setThresholdVal(e.target.value)}
                    className="input num"
                  />
                </div>
              )}
              <div>
                <label className="mb-1 block text-[12px] font-medium text-ink-soft">推送通道</label>
                <select value={channel} onChange={(e) => setChannel(e.target.value)} className="input">
                  <option value="in_app">站内通知</option>
                  <option value="webhook">飞书 / 企微 Webhook</option>
                </select>
              </div>
              {channel === "webhook" && (
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-ink-soft">Webhook URL</label>
                  <input
                    value={webhookUrl}
                    onChange={(e) => setWebhookUrl(e.target.value)}
                    placeholder="https://..."
                    className="input"
                  />
                </div>
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setModalOpen(false)} className="btn-outline h-9 px-4">
                取消
              </button>
              <button type="submit" disabled={saving || !stockCode.trim()} className="btn-primary h-9 px-5">
                {saving ? "保存中..." : "创建规则"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
