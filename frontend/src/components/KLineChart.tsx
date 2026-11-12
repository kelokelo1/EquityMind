"use client";

import { useEffect, useMemo, useState } from "react";
import { api, KLineRow } from "@/lib/api-client";
import { getViewCache, setViewCache } from "@/lib/view-cache";
import EChartsPanel from "./EChartsPanel";
import type { EChartsOption } from "echarts";

export interface KLineTradeMarker {
  date: string;
  side: "buy" | "sell";
  price: number;
  quantity: number;
}

function calcMA(rows: KLineRow[], period: number): (number | null)[] {
  const out: (number | null)[] = [];
  let sum = 0;
  for (let i = 0; i < rows.length; i++) {
    sum += rows[i].close;
    if (i >= period) sum -= rows[i - period].close;
    out.push(i >= period - 1 ? Number((sum / period).toFixed(2)) : null);
  }
  return out;
}

export default function KLineChart({
  code,
  name,
  height = 380,
  compact = false,
  markers = [],
}: {
  code: string;
  name?: string;
  height?: number;
  compact?: boolean;
  markers?: KLineTradeMarker[];
}) {
  const [period, setPeriod] = useState<"daily" | "weekly" | "monthly">("daily");
  const [showMA, setShowMA] = useState(true);
  const [rows, setRows] = useState<KLineRow[]>([]);
  const [source, setSource] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const ck = `kline:${code}:${period}`;
    const cachedKl = getViewCache<{ rows: KLineRow[]; source: string }>(ck);
    if (cachedKl) {
      setRows(cachedKl.rows);
      setSource(cachedKl.source);
      setLoading(false);
    } else {
      setLoading(true);
    }
    setError(null);
    api.market
      .kline(code, period)
      .then((res) => {
        if (cancelled) return;
        const r = res.rows || [];
        const s = res.source || "";
        setRows(r);
        setSource(s);
        setViewCache(ck, { rows: r, source: s });
      })
      .catch((err) => {
        if (!cancelled && !cachedKl) setError(err?.message || "加载 K 线失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [code, period]);

  const latest = rows.length > 0 ? rows[rows.length - 1] : null;
  const prev = rows.length > 1 ? rows[rows.length - 2] : null;
  const latestChange = latest && prev ? latest.close - prev.close : 0;
  const latestPct = latest && prev && prev.close ? (latestChange / prev.close) * 100 : latest?.pct || 0;

  const option = useMemo<EChartsOption>(() => {
    const dates = rows.map((r) => r.date);
    // ECharts candlestick 数据顺序：[open, close, low, high]
    const ohlc = rows.map((r) => [r.open, r.close, r.low, r.high]);
    const volumes = rows.map((r) => ({
      value: r.volume,
      itemStyle: {
        color: r.close >= r.open ? "rgba(184, 74, 74, 0.38)" : "rgba(47, 125, 99, 0.38)",
      },
    }));

    const hasVolume = rows.some((r) => r.volume > 0);
    const defaultStart = rows.length > 90 ? Math.max(0, Math.round(((rows.length - 90) / rows.length) * 100)) : 0;

    // 将交易日期对齐到最接近的 K 线日期（如周末或盘中尚未落日线时吸附到最近一根 K 线）
    const markersByDate = new Map<string, KLineTradeMarker[]>();
    const markPoints: any[] = [];
    if (dates.length > 0 && markers.length > 0) {
      for (const m of markers) {
        let targetDate = dates[dates.length - 1];
        if (dates.includes(m.date)) {
          targetDate = m.date;
        } else {
          for (let i = dates.length - 1; i >= 0; i--) {
            if (dates[i] <= m.date) {
              targetDate = dates[i];
              break;
            }
          }
        }
        const list = markersByDate.get(targetDate) || [];
        list.push(m);
        markersByDate.set(targetDate, list);
        const isBuy = m.side === "buy";
        markPoints.push({
          name: isBuy ? "买入" : "卖出",
          coord: [targetDate, m.price],
          value: isBuy ? "B" : "S",
          symbol: "pin",
          symbolSize: 34,
          symbolRotate: isBuy ? 180 : 0,
          itemStyle: { color: isBuy ? "#B84A4A" : "#2F7D63" },
          label: { color: "#FFFFFF", fontSize: 11, fontWeight: 700 },
        });
      }
    }

    const series: any[] = [
      {
        name: "K线",
        type: "candlestick",
        data: ohlc,
        xAxisIndex: 0,
        yAxisIndex: 0,
        itemStyle: {
          color: "#B84A4A", // 阳线：低饱和砖红
          color0: "#2F7D63", // 阴线：低饱和青绿
          borderColor: "#B84A4A",
          borderColor0: "#2F7D63",
        },
        markPoint: markPoints.length > 0 ? { data: markPoints, animation: false } : undefined,
      },
    ];

    if (showMA && rows.length >= 5) {
      series.push(
        {
          name: "MA5",
          type: "line",
          data: calcMA(rows, 5),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#2C5282" },
        },
        {
          name: "MA10",
          type: "line",
          data: calcMA(rows, 10),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#B47B38" },
        },
        {
          name: "MA20",
          type: "line",
          data: calcMA(rows, 20),
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.2, color: "#64748B" },
        }
      );
    }

    if (hasVolume) {
      series.push({
        name: "成交量",
        type: "bar",
        xAxisIndex: 1,
        yAxisIndex: 1,
        data: volumes,
        barMaxWidth: 10,
      });
    }

    return {
      animation: false,
      legend: showMA
        ? {
            top: 2,
            left: 8,
            itemWidth: 12,
            itemHeight: 2,
            textStyle: { color: "#64748B", fontSize: 11 },
            data: ["MA5", "MA10", "MA20"],
          }
        : undefined,
      tooltip: {
        trigger: "axis",
        axisPointer: {
          type: "cross",
          lineStyle: { color: "#94A3B8", width: 1, type: "dashed" },
          crossStyle: { color: "#94A3B8" },
          label: { backgroundColor: "#1E293B", color: "#FFFFFF", fontSize: 11 },
        },
        formatter: (params: any) => {
          const list = Array.isArray(params) ? params : [params];
          const idx = list[0]?.dataIndex;
          const r = rows[idx];
          if (!r) return "";
          const pctColor = r.pct >= 0 ? "#B84A4A" : "#2F7D63";
          const pctSign = r.pct >= 0 ? "+" : "";
          return `
            <div style="min-width:168px;font-size:12px;line-height:1.7;">
              <div style="font-weight:600;color:#1E293B;margin-bottom:4px;border-bottom:1px solid #E2E8F0;padding-bottom:3px;">${r.date}</div>
              <div style="display:flex;justify-content:space-between;"><span style="color:#64748B;">开盘</span><span class="num">${r.open.toFixed(2)}</span></div>
              <div style="display:flex;justify-content:space-between;"><span style="color:#64748B;">收盘</span><span class="num" style="font-weight:600;color:${pctColor};">${r.close.toFixed(2)} (${pctSign}${r.pct.toFixed(2)}%)</span></div>
              <div style="display:flex;justify-content:space-between;"><span style="color:#64748B;">最高</span><span class="num">${r.high.toFixed(2)}</span></div>
              <div style="display:flex;justify-content:space-between;"><span style="color:#64748B;">最低</span><span class="num">${r.low.toFixed(2)}</span></div>
              ${r.volume > 0 ? `<div style="display:flex;justify-content:space-between;"><span style="color:#64748B;">成交量</span><span class="num">${(r.volume / 10000).toFixed(2)} 万手</span></div>` : ""}
              ${(markersByDate.get(r.date) || [])
                .map(
                  (m) =>
                    `<div style="margin-top:3px;padding-top:3px;border-top:1px dashed #E2E8F0;color:${
                      m.side === "buy" ? "#B84A4A" : "#2F7D63"
                    };font-weight:600;">${m.side === "buy" ? "▲ 买入" : "▼ 卖出"} ${m.quantity}股 @ ${m.price.toFixed(2)}</div>`
                )
                .join("")}
            </div>
          `;
        },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: hasVolume
        ? [
            { left: 54, right: 18, top: 32, height: "58%" },
            { left: 54, right: 18, top: "74%", height: "16%" },
          ]
        : [{ left: 54, right: 18, top: 32, bottom: 48 }],
      xAxis: hasVolume
        ? [
            {
              type: "category",
              data: dates,
              boundaryGap: true,
              axisLine: { lineStyle: { color: "#E2E8F0" } },
              axisLabel: { show: false },
              axisTick: { show: false },
            },
            {
              type: "category",
              gridIndex: 1,
              data: dates,
              boundaryGap: true,
              axisLine: { lineStyle: { color: "#E2E8F0" } },
              axisLabel: { color: "#64748B", fontSize: 11 },
              axisTick: { show: false },
            },
          ]
        : [
            {
              type: "category",
              data: dates,
              boundaryGap: true,
              axisLine: { lineStyle: { color: "#E2E8F0" } },
              axisLabel: { color: "#64748B", fontSize: 11 },
            },
          ],
      yAxis: hasVolume
        ? [
            {
              scale: true,
              splitArea: { show: false },
              splitLine: { lineStyle: { color: "#EDF1F5" } },
              axisLabel: { color: "#64748B", fontSize: 11 },
            },
            {
              min: 0,
              gridIndex: 1,
              splitNumber: 2,
              axisLabel: { show: false },
              axisLine: { show: false },
              axisTick: { show: false },
              splitLine: { show: false },
            },
          ]
        : [
            {
              scale: true,
              splitLine: { lineStyle: { color: "#EDF1F5" } },
              axisLabel: { color: "#64748B", fontSize: 11 },
            },
          ],
      dataZoom: [
        {
          type: "inside",
          xAxisIndex: hasVolume ? [0, 1] : [0],
          start: defaultStart,
          end: 100,
          // 滚轮留给页面滚动，按住 Ctrl 再滚才缩放；拖动平移
          zoomOnMouseWheel: "ctrl",
          moveOnMouseWheel: false,
          moveOnMouseMove: true,
          preventDefaultMouseMove: false,
        },
        ...(compact
          ? []
          : [
              {
                show: true,
                type: "slider",
                xAxisIndex: hasVolume ? [0, 1] : [0],
                bottom: 4,
                height: 18,
                start: defaultStart,
                end: 100,
                borderColor: "#E2E8F0",
                fillerColor: "rgba(44, 82, 130, 0.12)",
                handleStyle: { color: "#2C5282", borderColor: "#2C5282" },
                textStyle: { color: "#64748B", fontSize: 10 },
              },
            ]),
      ],
      series,
    };
  }, [rows, showMA, compact]);

  return (
    <div className="flex flex-col">
      {/* 头部信息 + 周期切换 */}
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          {name && <span className="text-[15px] font-semibold text-ink">{name}</span>}
          <span className="num text-[12px] text-ink-muted">{code}</span>
          {latest && (
            <div className="flex items-baseline gap-2">
              <span className={`num text-[20px] font-semibold ${latestPct >= 0 ? "value-up" : "value-down"}`}>
                {latest.close.toFixed(2)}
              </span>
              <span
                className={`chip num ${
                  latestPct >= 0 ? "bg-up-soft text-up" : "bg-down-soft text-down"
                }`}
              >
                {latestPct >= 0 ? "+" : ""}
                {latestPct.toFixed(2)}%
              </span>
              <span className="hidden text-[11px] text-ink-muted sm:inline">
                {latest.date}
                {source === "valuation_close" ? " · 估值收盘价兜底" : ""}
              </span>
            </div>
          )}
        </div>

        <div className="flex items-center gap-2">
          <div className="seg">
            {(
              [
                ["daily", "日K"],
                ["weekly", "周K"],
                ["monthly", "月K"],
              ] as const
            ).map(([k, label]) => (
              <button
                key={k}
                onClick={() => setPeriod(k)}
                className={`seg-item ${period === k ? "seg-item-active" : ""}`}
              >
                {label}
              </button>
            ))}
          </div>
          <button
            onClick={() => setShowMA((v) => !v)}
            className={`btn h-7 px-2.5 text-[12px] ${showMA ? "btn-soft" : "btn-outline"}`}
          >
            均线
          </button>
        </div>
      </div>

      {/* 主图区域 */}
      {loading ? (
        <div
          className="flex items-center justify-center rounded-xl bg-sunken/50 text-[12px] text-ink-muted"
          style={{ height }}
        >
          正在加载 K 线行情...
        </div>
      ) : error ? (
        <div
          className="flex items-center justify-center rounded-xl bg-rose-50/60 text-[12px] text-rose-600"
          style={{ height }}
        >
          {error}
        </div>
      ) : rows.length === 0 ? (
        <div
          className="flex items-center justify-center rounded-xl bg-sunken/50 text-[12px] text-ink-muted"
          style={{ height }}
        >
          暂无该标的的 K 线行情数据
        </div>
      ) : (
        <EChartsPanel option={option} height={height} />
      )}
    </div>
  );
}
