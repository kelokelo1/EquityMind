"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api, PaperEquityCurve, PaperPosition, PaperSummary, StockSearchItem } from "@/lib/api-client";
import { useSettings } from "@/lib/settings";
import { getViewCache, setViewCache } from "@/lib/view-cache";
import KLineChart, { KLineTradeMarker } from "@/components/KLineChart";
import StockPickerInput from "@/components/StockPickerInput";
import EChartsPanel from "@/components/EChartsPanel";
import type { EChartsOption } from "echarts";
import { RefreshCw, Settings, ShieldAlert, TrendingUp, Wallet, X } from "lucide-react";

const BENCHMARKS = [
  { symbol: "sh000300", name: "沪深300" },
  { symbol: "sh000001", name: "上证指数" },
  { symbol: "sz399006", name: "创业板指" },
  { symbol: "sh000688", name: "科创50" },
  { symbol: "sh000905", name: "中证500" },
];

function fmtMoney(v: number) {
  return `¥${v.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function fmtSigned(v: number, suffix = "") {
  const sign = v > 0 ? "+" : "";
  return `${sign}${v.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}${suffix}`;
}

function todayStr() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

export default function PaperTradingPage() {
  const [appSettings, updateSettings, settingsLoaded] = useSettings();
  const cachedSummary = getViewCache<PaperSummary>("paper:summary") ?? null;
  const cachedWl = getViewCache<StockSearchItem[]>("paper:watchlist") ?? [];
  const [summary, setSummary] = useState<PaperSummary | null>(() => cachedSummary);
  const [watchlist, setWatchlist] = useState<StockSearchItem[]>(() => cachedWl);
  const [loading, setLoading] = useState(() => !cachedSummary);
  const [refreshing, setRefreshing] = useState(false);

  const [selectedCode, setSelectedCode] = useState("");
  const [selectedName, setSelectedName] = useState("");
  const [pickerVal, setPickerVal] = useState("");

  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [price, setPrice] = useState("");
  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [quantity, setQuantity] = useState("100");
  const [tradeDate, setTradeDate] = useState(todayStr);
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState<{ type: "ok" | "err"; text: string } | null>(null);
  const [bottomTab, setBottomTab] = useState<"positions" | "trades">("positions");

  // 大盘对比曲线状态
  const benchmark = appSettings.paperBenchmark || "sh000300";
  const [curveDays, setCurveDays] = useState<0 | 30 | 60 | 120>(0);
  const [curve, setCurve] = useState<PaperEquityCurve | null>(() => getViewCache<PaperEquityCurve>(`paper:curve:${benchmark}:0`) ?? null);
  const [curveLoading, setCurveLoading] = useState(false);

  // 止盈 / 止损设置弹窗状态
  const [stopModalPos, setStopModalPos] = useState<PaperPosition | null>(null);
  const [tpInput, setTpInput] = useState("");
  const [slInput, setSlInput] = useState("");
  const [stopSaving, setStopSaving] = useState(false);
  const [stopErr, setStopErr] = useState<string | null>(null);

  const loadCurve = useCallback(async (bench: string, days: number) => {
    setCurveLoading(true);
    try {
      const c = await api.paper.equityCurve(bench, days);
      setCurve(c);
    } catch {
      setCurve(null);
    } finally {
      setCurveLoading(false);
    }
  }, []);

  const loadData = useCallback(
    async (silent = false) => {
      if (silent) setRefreshing(true);
      else setLoading(true);
      try {
        const [data, wl] = await Promise.all([
          api.paper.summary(),
          api.market.search("", 20).catch(() => [] as StockSearchItem[]),
        ]);
        setSummary(data);
        setWatchlist(wl);
        setViewCache("paper:summary", data);
        setViewCache("paper:watchlist", wl);
        setSelectedCode((prev) => {
          if (prev) return prev;
          const firstPos = data.positions[0];
          if (firstPos) {
            setSelectedName(firstPos.stock_name);
            setPickerVal(firstPos.stock_code);
            return firstPos.stock_code;
          }
          const firstWl = wl[0];
          if (firstWl) {
            setSelectedName(firstWl.name);
            setPickerVal(firstWl.code);
            return firstWl.code;
          }
          return "";
        });
      } catch (e: any) {
        setMsg({ type: "err", text: e?.message || "加载模拟盘数据失败" });
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    []
  );

  useEffect(() => {
    loadData(Boolean(cachedSummary));
  }, [loadData]);

  useEffect(() => {
    if (!settingsLoaded) return;
    let cancelled = false;
    const ck = `paper:curve:${benchmark}:${curveDays}`;
    const cachedC = getViewCache<PaperEquityCurve>(ck);
    if (cachedC) {
      setCurve(cachedC);
      setCurveLoading(false);
    } else {
      setCurveLoading(true);
    }
    api.paper
      .equityCurve(benchmark, curveDays)
      .then((c) => {
        if (!cancelled) {
          setCurve(c);
          setViewCache(ck, c);
        }
      })
      .catch(() => {
        if (!cancelled && !cachedC) setCurve(null);
      })
      .finally(() => {
        if (!cancelled) setCurveLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [benchmark, curveDays, settingsLoaded]);

  const quickStocks = useMemo(() => {
    const out: { code: string; name: string; held: boolean }[] = [];
    const seen = new Set<string>();
    for (const p of summary?.positions || []) {
      if (!seen.has(p.stock_code)) {
        seen.add(p.stock_code);
        out.push({ code: p.stock_code, name: p.stock_name, held: true });
      }
    }
    for (const w of watchlist) {
      if (!seen.has(w.code)) {
        seen.add(w.code);
        out.push({ code: w.code, name: w.name, held: false });
      }
    }
    return out;
  }, [summary, watchlist]);

  useEffect(() => {
    if (!selectedCode) {
      setLivePrice(null);
      setPrice("");
      return;
    }
    let cancelled = false;
    setLivePrice(null);
    api.paper
      .quote(selectedCode)
      .then((q) => {
        if (cancelled) return;
        if (q.stock_name && q.stock_name !== q.stock_code) setSelectedName(q.stock_name);
        if (q.price && q.price > 0) {
          setLivePrice(q.price);
          setPrice(String(q.price));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [selectedCode]);

  const currentPos = useMemo(
    () => summary?.positions.find((p) => p.stock_code === selectedCode) ?? null,
    [summary, selectedCode]
  );

  const chartMarkers = useMemo<KLineTradeMarker[]>(() => {
    if (!summary || !selectedCode) return [];
    return summary.trades
      .filter((t) => t.stock_code === selectedCode)
      .map((t) => ({
        date: t.trade_date,
        side: t.side,
        price: t.price,
        quantity: t.quantity,
      }));
  }, [summary, selectedCode]);

  const curveOption = useMemo<EChartsOption>(() => {
    const dates = curve?.dates || [];
    const port = curve?.portfolio_pct || [];
    const bench = curve?.benchmark_pct || [];
    const benchName = curve?.benchmark_name || "沪深300";
    return {
      animation: false,
      legend: {
        top: 2,
        left: 8,
        textStyle: { color: "#64748B", fontSize: 11 },
        data: ["我的模拟盘", benchName],
      },
      tooltip: {
        trigger: "axis",
        formatter: (params: any) => {
          const list = Array.isArray(params) ? params : [params];
          if (!list.length) return "";
          const dt = list[0].axisValue;
          const pVal = list.find((x: any) => x.seriesName === "我的模拟盘")?.value;
          const bVal = list.find((x: any) => x.seriesName === benchName)?.value;
          const diff = typeof pVal === "number" && typeof bVal === "number" ? pVal - bVal : null;
          return `
            <div style="min-width:155px;font-size:12px;line-height:1.7;">
              <div style="font-weight:600;color:#1E293B;margin-bottom:3px;border-bottom:1px solid #E2E8F0;">${dt}</div>
              <div style="display:flex;justify-content:space-between;"><span>我的模拟盘</span><span class="num" style="font-weight:600;color:#B84A4A;">${typeof pVal === "number" ? (pVal >= 0 ? "+" : "") + pVal.toFixed(2) + "%" : "--"}</span></div>
              <div style="display:flex;justify-content:space-between;"><span>${benchName}</span><span class="num" style="color:#475569;">${typeof bVal === "number" ? (bVal >= 0 ? "+" : "") + bVal.toFixed(2) + "%" : "--"}</span></div>
              ${diff !== null ? `<div style="display:flex;justify-content:space-between;border-top:1px dashed #E2E8F0;margin-top:2px;padding-top:2px;"><span>超额收益</span><span class="num" style="font-weight:600;color:${diff >= 0 ? "#B84A4A" : "#2F7D63"};">${diff >= 0 ? "+" : ""}${diff.toFixed(2)}%</span></div>` : ""}
            </div>
          `;
        },
      },
      grid: { left: 48, right: 18, top: 34, bottom: 26 },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: "#E2E8F0" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        scale: true,
        axisLabel: { color: "#64748B", fontSize: 11, formatter: "{value}%" },
        splitLine: { lineStyle: { color: "#F1F5F9" } },
      },
      series: [
        {
          name: "我的模拟盘",
          type: "line",
          data: port,
          smooth: false,
          showSymbol: dates.length <= 20,
          symbolSize: 7,
          itemStyle: { color: "#B84A4A" },
          lineStyle: { width: 2.5, color: "#B84A4A" },
          areaStyle: { color: "rgba(184, 74, 74, 0.08)" },
        },
        {
          name: benchName,
          type: "line",
          data: bench,
          smooth: false,
          showSymbol: dates.length <= 20,
          symbolSize: 5,
          itemStyle: { color: "#64748B" },
          lineStyle: { width: 1.8, type: "dashed", color: "#64748B" },
        },
      ],
    };
  }, [curve]);

  function selectStock(code: string, name?: string) {
    const c = code.trim().toUpperCase();
    if (!c) return;
    setSelectedCode(c);
    setPickerVal(c);
    setSelectedName(name || c);
    setMsg(null);
  }

  function applyRatio(ratio: number) {
    const p = Number(price) || livePrice || 0;
    if (side === "buy") {
      if (!summary || p <= 0) return;
      const maxShares = Math.floor((summary.cash * ratio) / p / 100) * 100;
      setQuantity(String(Math.max(100, maxShares)));
    } else {
      const held = currentPos?.quantity || 0;
      if (held <= 0) return;
      const shares = ratio >= 1 ? held : Math.max(100, Math.floor((held * ratio) / 100) * 100);
      setQuantity(String(Math.min(held, shares)));
    }
  }

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setMsg(null);
    const qty = Math.floor(Number(quantity));
    const px = Number(price);
    if (!selectedCode) {
      setMsg({ type: "err", text: "请先搜索并选择股票标的" });
      return;
    }
    if (!Number.isFinite(qty) || qty <= 0) {
      setMsg({ type: "err", text: "请输入大于 0 的股数" });
      return;
    }
    if (!Number.isFinite(px) || px <= 0) {
      setMsg({ type: "err", text: "请输入有效的成交价格" });
      return;
    }

    setSubmitting(true);
    try {
      const next = await api.paper.trade({
        stock_code: selectedCode,
        stock_name: selectedName,
        side,
        quantity: qty,
        price: px,
        trade_date: tradeDate || todayStr(),
      });
      setSummary(next);
      loadCurve(benchmark, curveDays);
      setMsg({
        type: "ok",
        text: `已${side === "buy" ? "买入" : "卖出"} ${selectedName} (${selectedCode}) ${qty} 股 @ ¥${px.toFixed(2)}`,
      });
    } catch (err: any) {
      setMsg({ type: "err", text: err?.message || "下单失败" });
    } finally {
      setSubmitting(false);
    }
  }

  function openStopModal(p: PaperPosition) {
    setStopModalPos(p);
    setTpInput(p.take_profit_price ? String(p.take_profit_price) : "");
    setSlInput(p.stop_loss_price ? String(p.stop_loss_price) : "");
    setStopErr(null);
  }

  async function saveStopAlert() {
    if (!stopModalPos) return;
    setStopErr(null);
    const tp = tpInput.trim() ? Number(tpInput) : null;
    const sl = slInput.trim() ? Number(slInput) : null;
    if (tp !== null && (!Number.isFinite(tp) || tp <= 0)) {
      setStopErr("止盈价需大于 0");
      return;
    }
    if (sl !== null && (!Number.isFinite(sl) || sl <= 0)) {
      setStopErr("止损价需大于 0");
      return;
    }
    setStopSaving(true);
    try {
      const next = await api.paper.setStopAlert({
        stock_code: stopModalPos.stock_code,
        stock_name: stopModalPos.stock_name,
        take_profit_price: tp,
        stop_loss_price: sl,
      });
      setSummary(next);
      setStopModalPos(null);
      setMsg({
        type: "ok",
        text: `已更新 ${stopModalPos.stock_name} 止盈/止损提醒（到价将自动右上角弹窗并按设置发邮件）`,
      });
    } catch (e: any) {
      setStopErr(e?.message || "保存失败");
    } finally {
      setStopSaving(false);
    }
  }

  const estAmount = (Number(price) || 0) * (Number(quantity) || 0);
  const pnlClass = (v: number) => (v > 0 ? "value-up" : v < 0 ? "value-down" : "text-ink");

  return (
    <div className="mx-auto max-w-7xl space-y-5 p-4 animate-fade-in md:p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Wallet size={20} className="text-rose-500" />
          <h1 className="text-[20px] font-semibold tracking-tight text-ink">模拟盘</h1>
          <span className="hidden text-[12px] text-ink-muted sm:inline">
            K 线买卖点标注 · 收益对比大盘 · 持仓一键设止盈/止损告警
          </span>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              loadData(true);
              loadCurve(benchmark, curveDays);
            }}
            disabled={refreshing}
            className="btn-outline h-8 px-3 text-[12px]"
          >
            <RefreshCw size={13} className={refreshing ? "animate-spin" : ""} /> 刷新行情
          </button>
          <Link href="/settings" className="btn-outline h-8 px-3 text-[12px]">
            <Settings size={13} /> 资金设置 / 重置
          </Link>
        </div>
      </header>

      {/* 上半区：K 线买卖点 + 下单面板 */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <section className="card p-4 lg:col-span-2">
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <div className="w-60 max-w-full">
              <StockPickerInput
                value={pickerVal}
                onChange={setPickerVal}
                onSelectStock={(item) => selectStock(item.code, item.name)}
                placeholder="搜索股票代码或名称"
              />
            </div>
            {quickStocks.length > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5">
                {quickStocks.slice(0, 8).map((it) => (
                  <button
                    key={it.code}
                    type="button"
                    onClick={() => selectStock(it.code, it.name)}
                    className={`rounded-full px-2.5 py-1 text-[11px] transition ${
                      selectedCode === it.code
                        ? "bg-rose-500 font-medium text-white"
                        : "bg-sunken text-ink-soft hover:bg-line"
                    }`}
                  >
                    {it.held ? "● " : ""}
                    {it.name}
                  </button>
                ))}
              </div>
            ) : (
              !loading && (
                <span className="text-[12px] text-ink-muted">
                  暂无持仓或自选股，可在左侧搜索标的，或前往{" "}
                  <Link href="/dashboard" className="text-rose-600 hover:underline">
                    自选股总览
                  </Link>{" "}
                  添加
                </span>
              )
            )}
          </div>

          {selectedCode ? (
            <>
              <KLineChart code={selectedCode} name={selectedName} height={390} markers={chartMarkers} />
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-ink-muted">
                <div className="flex items-center gap-3">
                  <span className="inline-flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-full bg-[#B84A4A]" /> B 买点
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="inline-block h-2.5 w-2.5 rounded-full bg-[#2F7D63]" /> S 卖点
                  </span>
                  <span>当前标的成交：{chartMarkers.length} 笔</span>
                </div>
                <Link
                  href={`/stock/${encodeURIComponent(selectedCode)}`}
                  className="text-rose-600 hover:underline"
                >
                  查看个股深度页 →
                </Link>
              </div>
            </>
          ) : (
            <div className="flex h-[390px] items-center justify-center rounded-xl bg-sunken/50 text-[13px] text-ink-muted">
              {loading ? "正在加载持仓与自选列表..." : "请在上方搜索并选择一只股票查看 K 线与下单"}
            </div>
          )}
        </section>

        <section className="card flex flex-col justify-between p-4">
          <form noValidate onSubmit={handleSubmit} className="space-y-3.5">
            <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-sunken p-1">
              <button
                type="button"
                onClick={() => {
                  setSide("buy");
                  setMsg(null);
                }}
                className={`rounded-lg py-1.5 text-[13px] font-semibold transition ${
                  side === "buy" ? "bg-[#B84A4A] text-white shadow-sm" : "text-ink-soft hover:text-ink"
                }`}
              >
                买入
              </button>
              <button
                type="button"
                onClick={() => {
                  setSide("sell");
                  setMsg(null);
                }}
                className={`rounded-lg py-1.5 text-[13px] font-semibold transition ${
                  side === "sell" ? "bg-[#2F7D63] text-white shadow-sm" : "text-ink-soft hover:text-ink"
                }`}
              >
                卖出
              </button>
            </div>

            <div className="flex items-baseline justify-between rounded-xl bg-sunken/70 px-3 py-2">
              <div>
                <div className="text-[14px] font-semibold text-ink">{selectedName || "未选择标的"}</div>
                <div className="num text-[11px] text-ink-muted">{selectedCode || "请在左侧搜索或点选"}</div>
              </div>
              <div className="text-right">
                <div className="text-[11px] text-ink-muted">最新参考价</div>
                <div className="num text-[15px] font-semibold text-ink">
                  {livePrice ? `¥${livePrice.toFixed(2)}` : "--"}
                </div>
              </div>
            </div>

            <div>
              <label className="mb-1 block text-[12px] text-ink-muted">成交价格 (元)</label>
              <input
                type="number"
                step="any"
                min="0.01"
                value={price}
                onChange={(e) => setPrice(e.target.value)}
                placeholder="自动带入最新价，也可手动修改"
                className="input num"
              />
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between text-[12px] text-ink-muted">
                <span>数量 (股)</span>
                <span className="num">
                  {side === "buy"
                    ? `可用 ${summary ? fmtMoney(summary.cash) : "--"}`
                    : `可卖 ${currentPos?.quantity || 0} 股`}
                </span>
              </div>
              <input
                type="number"
                step="1"
                min="1"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
                className="input num"
              />
              <div className="mt-1.5 grid grid-cols-4 gap-1.5">
                {[
                  { label: "100股", fn: () => setQuantity("100") },
                  { label: "1/4仓", fn: () => applyRatio(0.25) },
                  { label: "半仓", fn: () => applyRatio(0.5) },
                  { label: "全仓", fn: () => applyRatio(1) },
                ].map((b) => (
                  <button
                    key={b.label}
                    type="button"
                    onClick={b.fn}
                    className="rounded-lg border border-line bg-surface py-1 text-[11px] text-ink-soft hover:bg-sunken"
                  >
                    {b.label}
                  </button>
                ))}
              </div>
            </div>

            <div>
              <label className="mb-1 block text-[12px] text-ink-muted">交易日期 (用于 K 线标注)</label>
              <input
                type="date"
                value={tradeDate}
                onChange={(e) => setTradeDate(e.target.value)}
                className="input num"
              />
            </div>

            <div className="flex items-center justify-between rounded-xl border border-line px-3 py-2 text-[12px]">
              <span className="text-ink-muted">预估成交额</span>
              <span className="num font-semibold text-ink">{fmtMoney(estAmount)}</span>
            </div>

            {msg && (
              <div
                className={`rounded-xl px-3 py-2 text-[12px] ${
                  msg.type === "ok" ? "bg-emerald-50 text-emerald-700" : "bg-rose-50 text-rose-700"
                }`}
              >
                {msg.text}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting || !selectedCode}
              className={`w-full rounded-xl py-2.5 text-[13px] font-semibold text-white transition disabled:opacity-50 ${
                side === "buy" ? "bg-[#B84A4A] hover:opacity-90" : "bg-[#2F7D63] hover:opacity-90"
              }`}
            >
              {submitting ? "提交中..." : side === "buy" ? "确认买入" : "确认卖出"}
            </button>
          </form>
        </section>
      </div>

      {/* 账户盈利数据 4 卡 */}
      <section className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="card p-4">
          <div className="text-[12px] text-ink-muted">总资产</div>
          <div className="num mt-1 text-[20px] font-semibold text-ink">
            {summary ? fmtMoney(summary.total_equity) : loading ? "..." : "--"}
          </div>
          <div className="num mt-1 text-[11px] text-ink-muted">
            初始资金 {summary ? fmtMoney(summary.initial_capital) : "--"}
          </div>
        </div>

        <div className="card p-4">
          <div className="flex items-center gap-1 text-[12px] text-ink-muted">
            <TrendingUp size={13} /> 总盈亏 / 收益率
          </div>
          <div className={`num mt-1 text-[20px] font-semibold ${summary ? pnlClass(summary.total_pnl) : ""}`}>
            {summary ? fmtSigned(summary.total_pnl) : "--"}
          </div>
          <div className={`num mt-1 text-[12px] font-medium ${summary ? pnlClass(summary.total_pnl_pct) : ""}`}>
            {summary ? fmtSigned(summary.total_pnl_pct, "%") : "--"}
          </div>
        </div>

        <div className="card p-4">
          <div className="text-[12px] text-ink-muted">浮动盈亏 / 已实现盈亏</div>
          <div className={`num mt-1 text-[18px] font-semibold ${summary ? pnlClass(summary.unrealized_pnl) : ""}`}>
            {summary ? fmtSigned(summary.unrealized_pnl) : "--"}
          </div>
          <div className="num mt-1 text-[11px] text-ink-muted">
            已实现{" "}
            <span className={summary ? pnlClass(summary.realized_pnl) : ""}>
              {summary ? fmtSigned(summary.realized_pnl) : "--"}
            </span>
          </div>
        </div>

        <div className="card p-4">
          <div className="text-[12px] text-ink-muted">可用现金 / 持仓市值</div>
          <div className="num mt-1 text-[18px] font-semibold text-ink">
            {summary ? fmtMoney(summary.cash) : "--"}
          </div>
          <div className="num mt-1 text-[11px] text-ink-muted">
            持仓市值 {summary ? fmtMoney(summary.market_value) : "--"}
          </div>
        </div>
      </section>

      {/* 账户收益率 vs 大盘指数对比折线图 */}
      <section className="card p-4 sm:p-5">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="card-title">收益率对比大盘</span>
            {curve && curve.dates.length > 0 && (
              <span
                className={`chip num text-[11px] ${
                  curve.excess_pct >= 0 ? "bg-up-soft text-up" : "bg-down-soft text-down"
                }`}
              >
                {curve.excess_pct >= 0 ? "跑赢" : "跑输"} {curve.benchmark_name}{" "}
                {curve.excess_pct >= 0 ? "+" : ""}
                {curve.excess_pct.toFixed(2)}%
              </span>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex flex-wrap items-center gap-1">
              {BENCHMARKS.map((b) => (
                <button
                  key={b.symbol}
                  type="button"
                  onClick={() => updateSettings({ paperBenchmark: b.symbol })}
                  className={`rounded-full px-2.5 py-1 text-[11px] transition ${
                    benchmark === b.symbol
                      ? "bg-rose-500 font-medium text-white"
                      : "bg-sunken text-ink-soft hover:bg-line"
                  }`}
                >
                  {b.name}
                </button>
              ))}
            </div>
            <div className="seg">
              {([
                [0, "建仓以来"],
                [30, "近30日"],
                [60, "近60日"],
                [120, "近120日"],
              ] as const).map(([d, label]) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setCurveDays(d)}
                  className={`seg-item ${curveDays === d ? "seg-item-active" : ""}`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {curveLoading ? (
          <div className="flex h-[240px] items-center justify-center rounded-xl bg-sunken/50 text-[12px] text-ink-muted">
            正在加载大盘对比曲线...
          </div>
        ) : curve && curve.dates.length > 0 ? (
          <EChartsPanel option={curveOption} height={240} />
        ) : (
          <div className="flex h-[240px] items-center justify-center rounded-xl bg-sunken/50 text-[12px] text-ink-muted">
            暂未获取到对比基准行情
          </div>
        )}
      </section>

      {/* 持仓明细与成交记录 */}
      <section className="card overflow-hidden">
        <div className="card-header flex items-center justify-between px-4 sm:px-5">
          <div className="seg">
            <button
              type="button"
              onClick={() => setBottomTab("positions")}
              className={`seg-item ${bottomTab === "positions" ? "seg-item-active" : ""}`}
            >
              当前持仓 ({summary?.positions.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setBottomTab("trades")}
              className={`seg-item ${bottomTab === "trades" ? "seg-item-active" : ""}`}
            >
              交易记录 ({summary?.trade_count ?? 0})
            </button>
          </div>
          <span className="hidden text-[11px] text-ink-muted sm:inline">
            点击任意标的切换上方 K 线，止盈/止损到价将自动告警
          </span>
        </div>

        {bottomTab === "positions" ? (
          <div className="overflow-x-auto">
            {!summary || summary.positions.length === 0 ? (
              <div className="px-5 py-10 text-center text-[13px] text-ink-muted">
                当前暂无持仓，在上方选择股票买入一笔试试吧
              </div>
            ) : (
              <table className="w-full text-left text-[13px]">
                <thead className="border-b border-line bg-sunken/50 text-[11px] text-ink-muted">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">标的</th>
                    <th className="px-4 py-2.5 text-right font-medium">持仓股数</th>
                    <th className="px-4 py-2.5 text-right font-medium">成本 / 现价</th>
                    <th className="px-4 py-2.5 text-right font-medium">市值</th>
                    <th className="px-4 py-2.5 text-right font-medium">浮动盈亏</th>
                    <th className="px-4 py-2.5 text-right font-medium">止盈 / 止损线</th>
                    <th className="px-4 py-2.5 text-right font-medium">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {summary.positions.map((p) => (
                    <tr
                      key={p.stock_code}
                      onClick={() => selectStock(p.stock_code, p.stock_name)}
                      className={`cursor-pointer transition hover:bg-sunken/50 ${
                        selectedCode === p.stock_code ? "bg-rose-50/40" : ""
                      }`}
                    >
                      <td className="px-4 py-3">
                        <div className="font-medium text-ink">{p.stock_name}</div>
                        <div className="num text-[11px] text-ink-muted">{p.stock_code}</div>
                      </td>
                      <td className="num px-4 py-3 text-right">{p.quantity}</td>
                      <td className="num px-4 py-3 text-right">
                        <div>{p.current_price.toFixed(2)}</div>
                        <div className="text-[11px] text-ink-muted">成本 {p.avg_cost.toFixed(2)}</div>
                      </td>
                      <td className="num px-4 py-3 text-right">{fmtMoney(p.market_value)}</td>
                      <td className={`num px-4 py-3 text-right font-medium ${pnlClass(p.unrealized_pnl)}`}>
                        <div>{fmtSigned(p.unrealized_pnl)}</div>
                        <div className="text-[11px]">{fmtSigned(p.unrealized_pnl_pct, "%")}</div>
                      </td>
                      <td className="num px-4 py-3 text-right text-[11px]">
                        {p.take_profit_price || p.stop_loss_price ? (
                          <div className="space-y-0.5">
                            {p.take_profit_price && (
                              <div className="text-up">盈 ≥ {p.take_profit_price.toFixed(2)}</div>
                            )}
                            {p.stop_loss_price && (
                              <div className="text-down">损 &lt; {p.stop_loss_price.toFixed(2)}</div>
                            )}
                          </div>
                        ) : (
                          <span className="text-ink-muted">未设置</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => openStopModal(p)}
                            className="btn-outline h-7 px-2 text-[11px]"
                          >
                            <ShieldAlert size={11} /> 止盈/止损
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              selectStock(p.stock_code, p.stock_name);
                              setSide("sell");
                              setQuantity(String(p.quantity));
                            }}
                            className="btn-outline h-7 px-2.5 text-[11px]"
                          >
                            卖出
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            {!summary || summary.trades.length === 0 ? (
              <div className="px-5 py-10 text-center text-[13px] text-ink-muted">暂无成交记录</div>
            ) : (
              <table className="w-full text-left text-[13px]">
                <thead className="border-b border-line bg-sunken/50 text-[11px] text-ink-muted">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">日期</th>
                    <th className="px-4 py-2.5 font-medium">标的</th>
                    <th className="px-4 py-2.5 font-medium">方向</th>
                    <th className="px-4 py-2.5 text-right font-medium">成交价</th>
                    <th className="px-4 py-2.5 text-right font-medium">数量</th>
                    <th className="px-4 py-2.5 text-right font-medium">成交额</th>
                    <th className="px-4 py-2.5 text-right font-medium">实现盈亏</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {summary.trades.map((t) => (
                    <tr
                      key={t.id}
                      onClick={() => selectStock(t.stock_code, t.stock_name)}
                      className="cursor-pointer transition hover:bg-sunken/50"
                    >
                      <td className="num px-4 py-2.5 text-ink-muted">{t.trade_date}</td>
                      <td className="px-4 py-2.5">
                        <span className="font-medium text-ink">{t.stock_name}</span>
                        <span className="num ml-1.5 text-[11px] text-ink-muted">{t.stock_code}</span>
                      </td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`chip text-[11px] ${
                            t.side === "buy" ? "bg-up-soft text-up" : "bg-down-soft text-down"
                          }`}
                        >
                          {t.side === "buy" ? "买入" : "卖出"}
                        </span>
                      </td>
                      <td className="num px-4 py-2.5 text-right">{t.price.toFixed(2)}</td>
                      <td className="num px-4 py-2.5 text-right">{t.quantity}</td>
                      <td className="num px-4 py-2.5 text-right">{fmtMoney(t.amount)}</td>
                      <td
                        className={`num px-4 py-2.5 text-right font-medium ${
                          t.realized_pnl != null ? pnlClass(t.realized_pnl) : "text-ink-muted"
                        }`}
                      >
                        {t.realized_pnl != null ? fmtSigned(t.realized_pnl) : "--"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </section>

      {/* 止盈 / 止损设置弹窗 */}
      {stopModalPos && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4 backdrop-blur-[2px]"
          onClick={() => setStopModalPos(null)}
        >
          <div
            className="animate-pop-in w-full max-w-md rounded-2xl border border-line bg-surface p-5 shadow-float"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-line pb-3">
              <div>
                <div className="text-[15px] font-semibold text-ink">
                  设置止盈 / 止损 · {stopModalPos.stock_name}
                </div>
                <div className="num mt-0.5 text-[11px] text-ink-muted">
                  成本价 ¥{stopModalPos.avg_cost.toFixed(2)} · 现价 ¥{stopModalPos.current_price.toFixed(2)}
                </div>
              </div>
              <button onClick={() => setStopModalPos(null)} className="text-ink-muted hover:text-ink">
                <X size={16} />
              </button>
            </div>

            <div className="mt-4 space-y-4">
              <div>
                <div className="mb-1 flex items-center justify-between text-[12px]">
                  <span className="font-medium text-up">止盈价（突破该价提醒）</span>
                  <div className="flex gap-1">
                    {[0.1, 0.15, 0.2].map((r) => (
                      <button
                        key={r}
                        type="button"
                        onClick={() => setTpInput((stopModalPos.avg_cost * (1 + r)).toFixed(2))}
                        className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-soft hover:bg-sunken"
                      >
                        +{Math.round(r * 100)}%
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => setTpInput("")}
                      className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-sunken"
                    >
                      清空
                    </button>
                  </div>
                </div>
                <input
                  type="number"
                  step="any"
                  value={tpInput}
                  onChange={(e) => setTpInput(e.target.value)}
                  placeholder="留空则不设止盈提醒"
                  className="input num"
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between text-[12px]">
                  <span className="font-medium text-down">止损价（跌破该价提醒）</span>
                  <div className="flex gap-1">
                    {[0.05, 0.08, 0.1].map((r) => (
                      <button
                        key={r}
                        type="button"
                        onClick={() => setSlInput((stopModalPos.avg_cost * (1 - r)).toFixed(2))}
                        className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-soft hover:bg-sunken"
                      >
                        -{Math.round(r * 100)}%
                      </button>
                    ))}
                    <button
                      type="button"
                      onClick={() => setSlInput("")}
                      className="rounded border border-line px-1.5 py-0.5 text-[10px] text-ink-muted hover:bg-sunken"
                    >
                      清空
                    </button>
                  </div>
                </div>
                <input
                  type="number"
                  step="any"
                  value={slInput}
                  onChange={(e) => setSlInput(e.target.value)}
                  placeholder="留空则不设止损提醒"
                  className="input num"
                />
              </div>

              {stopErr && <div className="text-[12px] text-rose-600">{stopErr}</div>}

              <div className="flex items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setStopModalPos(null)}
                  className="btn-outline h-8 px-3 text-[12px]"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={saveStopAlert}
                  disabled={stopSaving}
                  className="btn-primary h-8 px-4 text-[12px]"
                >
                  {stopSaving ? "保存中..." : "保存并启用提醒"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
