"use client";

import { use, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api, DocumentItem } from "@/lib/api-client";
import KLineChart from "@/components/KLineChart";
import EChartsPanel from "@/components/EChartsPanel";
import BriefCard from "@/components/stock/BriefCard";
import TrackingCard from "@/components/stock/TrackingCard";
import StockAlertsCard from "@/components/stock/StockAlertsCard";
import RedFlagsCard from "@/components/stock/RedFlagsCard";
import { ArrowLeft, RefreshCw, BookOpen, FileText, ExternalLink } from "lucide-react";

const DOC_STATUS_MAP: Record<string, { label: string; cls: string }> = {
  indexed: { label: "已索引", cls: "bg-down-soft text-down" },
  parsing: { label: "解析中", cls: "bg-amber-soft text-amber" },
  pending: { label: "等待解析", cls: "bg-sunken text-ink-muted" },
  failed: { label: "解析失败", cls: "bg-up-soft text-up" },
};

export default function StockDetailPage({ params }: { params: Promise<{ code: string }> }) {
  const { code: rawCode } = use(params);
  const code = decodeURIComponent(rawCode);
  const [overview, setOverview] = useState<any>(null);
  const [metrics, setMetrics] = useState<any[]>([]);
  const [statements, setStatements] = useState<any[]>([]);
  const [valuation, setValuation] = useState<any[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [syncing, setSyncing] = useState(false);
  const [alertsKey, setAlertsKey] = useState(0);

  useEffect(() => {
    api.financials.overview(code).then(setOverview).catch(() => {});
    api.financials.metrics(code).then(setMetrics).catch(() => {});
    api.financials.statements(code).then(setStatements).catch(() => {});
    api.financials.valuation(code).then(setValuation).catch(() => {});
    api.documents.list(code).then(setDocuments).catch(() => {});
  }, [code]);

  async function handleSync() {
    setSyncing(true);
    try {
      await api.financials.triggerSync(code);
    } finally {
      setSyncing(false);
    }
  }

  // 营收与净利润（单位：亿元）。财报里 Q1/H1/Q3/FY 都是年初累计值，直接连线会每年冲高再跌回 Q1，呈锯齿状；
  // 这里换算成单季值（Q2=H1-Q1，Q3=前三季-H1，Q4=全年-前三季），或只看年度。
  const [revMode, setRevMode] = useState<"quarter" | "annual">("quarter");
  useEffect(() => {
    if (statements.length > 0 && !statements.some((x) => x.report_period === "Q1" || x.report_period === "Q3")) {
      setRevMode("annual");
    }
  }, [statements]);
  const revProfitOption = useMemo(() => {
    const RANK: Record<string, number> = { Q1: 1, H1: 2, Q3: 3, FY: 4 };
    const byKey = new Map<string, any>();
    statements.forEach((s) => byKey.set(`${s.report_year}-${s.report_period}`, s));
    const sorted = statements
      .filter((s) => RANK[s.report_period])
      .slice()
      .sort((x, y) => x.report_year - y.report_year || RANK[x.report_period] - RANK[y.report_period]);
    const PREV: Record<string, string | null> = { Q1: null, H1: "Q1", Q3: "H1", FY: "Q3" };
    const QLABEL: Record<string, string> = { Q1: "Q1", H1: "Q2", Q3: "Q3", FY: "Q4" };
    const diff = (cur: number | null, prev: number | null | undefined) =>
      cur == null || prev == null ? null : cur - prev;
    const ordered: { label: string; revenue: number | null; net_profit: number | null }[] = [];
    sorted.forEach((s) => {
      if (revMode === "annual") {
        if (s.report_period === "FY") ordered.push({ label: `${s.report_year}`, revenue: s.revenue, net_profit: s.net_profit });
        return;
      }
      const prevKey = PREV[s.report_period];
      const prev = prevKey ? byKey.get(`${s.report_year}-${prevKey}`) : null;
      if (prevKey && !prev) return; // 缺上一期累计值就算不出单季，跳过
      ordered.push({
        label: `${String(s.report_year).slice(2)}${QLABEL[s.report_period]}`,
        revenue: prevKey ? diff(s.revenue, prev?.revenue) : s.revenue,
        net_profit: prevKey ? diff(s.net_profit, prev?.net_profit) : s.net_profit,
      });
    });
    const shown = revMode === "quarter" ? ordered.slice(-20) : ordered;
    return {
      tooltip: { trigger: "axis" },
      legend: { top: 0, right: 8, textStyle: { color: "#64748B", fontSize: 11 } },
      grid: { left: 52, right: 20, top: 32, bottom: 28 },
      xAxis: {
        type: "category",
        data: shown.map((s) => s.label),
        axisLine: { lineStyle: { color: "#E2E8F0" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        name: "亿元",
        nameTextStyle: { color: "#64748B", fontSize: 11 },
        splitLine: { lineStyle: { color: "#EDF1F5" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      series: [
        {
          name: "营业收入",
          type: "bar",
          barMaxWidth: 22,
          itemStyle: { color: "#BFD5EA", borderRadius: [4, 4, 0, 0] },
          data: shown.map((s) => (s.revenue != null ? Number((s.revenue / 1e8).toFixed(2)) : null)),
        },
        {
          name: "净利润",
          type: "line",
          smooth: false,
          symbolSize: 6,
          lineStyle: { width: 2, color: "#2C5282" },
          itemStyle: { color: "#2C5282" },
          data: shown.map((s) => (s.net_profit != null ? Number((s.net_profit / 1e8).toFixed(2)) : null)),
        },
      ],
    };
  }, [statements, revMode]);

  // 盈利能力趋势（ROE / 毛利率 / 净利率）
  const profitabilityOption = useMemo(() => {
    // ROE 按年初累计计算（Q1 只有全年约 1/4），季度点混在一起会锯齿，这里只取年报
    const ordered = metrics
      .filter((m) => String(m.report_date).endsWith("12-31"))
      .slice()
      .sort((x, y) => String(x.report_date).localeCompare(String(y.report_date)));
    const toPct = (v: number | null | undefined) => (v != null ? Number((v * 100).toFixed(2)) : null);
    return {
      tooltip: { trigger: "axis", valueFormatter: (v: any) => (v != null ? `${v}%` : "-") },
      legend: { top: 0, right: 8, textStyle: { color: "#64748B", fontSize: 11 } },
      grid: { left: 48, right: 20, top: 32, bottom: 28 },
      xAxis: {
        type: "category",
        data: ordered.map((m) => String(m.report_date).slice(0, 4)),
        axisLine: { lineStyle: { color: "#E2E8F0" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        name: "%",
        nameTextStyle: { color: "#64748B", fontSize: 11 },
        splitLine: { lineStyle: { color: "#EDF1F5" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      series: [
        { name: "ROE", type: "line", smooth: true, lineStyle: { width: 2 }, data: ordered.map((m) => toPct(m.roe)) },
        { name: "毛利率", type: "line", smooth: true, lineStyle: { width: 2 }, data: ordered.map((m) => toPct(m.gross_margin)) },
        { name: "净利率", type: "line", smooth: true, lineStyle: { width: 2 }, data: ordered.map((m) => toPct(m.net_margin)) },
      ],
    };
  }, [metrics]);

  // PE-TTM 历史估值面积折线图
  const peOption = useMemo(() => {
    const ordered = valuation.slice().reverse();
    return {
      tooltip: { trigger: "axis" },
      grid: { left: 48, right: 20, top: 24, bottom: 28 },
      xAxis: {
        type: "category",
        data: ordered.map((v) => v.trade_date),
        axisLine: { lineStyle: { color: "#E2E8F0" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        scale: true,
        name: "倍",
        nameTextStyle: { color: "#64748B", fontSize: 11 },
        splitLine: { lineStyle: { color: "#EDF1F5" } },
        axisLabel: { color: "#64748B", fontSize: 11 },
      },
      series: [
        {
          name: "PE-TTM",
          type: "line",
          showSymbol: false,
          smooth: true,
          lineStyle: { width: 1.8, color: "#2C5282" },
          areaStyle: {
            color: {
              type: "linear",
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: "rgba(44, 82, 130, 0.16)" },
                { offset: 1, color: "rgba(44, 82, 130, 0.01)" },
              ],
            },
          },
          data: ordered.map((v) => v.pe_ttm),
        },
      ],
    };
  }, [valuation]);

  const stockName = overview?.stock?.name && overview.stock.name !== code ? overview.stock.name : code;

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 p-4 md:space-y-6 md:p-8 animate-fade-in">
      {/* 顶部返回与标的头 */}
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <Link href="/dashboard" className="btn-outline h-9 w-9 p-0" title="返回自选总览">
            <ArrowLeft size={16} />
          </Link>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-[20px] font-semibold tracking-tight text-ink">{stockName}</h1>
              <span className="num rounded-md bg-sunken px-2 py-0.5 text-[12px] text-ink-soft">
                {code}
              </span>
              {overview?.stock?.industry && (
                <span className="chip bg-rose-50 text-rose-600">{overview.stock.industry}</span>
              )}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-2.5">
          <button onClick={handleSync} disabled={syncing} className="btn-outline h-9 px-3.5">
            <RefreshCw size={14} className={syncing ? "animate-spin text-rose-500" : ""} />
            {syncing ? "已提交同步..." : "同步财务数据"}
          </button>
          <Link
            href={documents[0] ? `/reader?docId=${documents[0].id}` : "/reader"}
            className="btn-primary h-9 px-4"
          >
            <BookOpen size={14} /> 进入财报精读
          </Link>
        </div>
      </header>

      {/* K 线主图 */}
      <section className="card p-5">
        <KLineChart code={code} height={420} />
      </section>

      {/* 核心财务指标 6 卡 */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <MetricCard label="ROE" value={overview?.latest_metric?.roe} format="percent" />
        <MetricCard label="毛利率" value={overview?.latest_metric?.gross_margin} format="percent" />
        <MetricCard label="净利率" value={overview?.latest_metric?.net_margin} format="percent" />
        <MetricCard label="资产负债率" value={overview?.latest_metric?.debt_to_asset} format="percent" />
        <MetricCard label="PE-TTM" value={overview?.latest_valuation?.pe_ttm} format="number" suffix="x" />
        <MetricCard label="市净率 PB" value={overview?.latest_valuation?.pb} format="number" suffix="x" />
      </section>

      {/* 财务排雷红绿灯（受设置开关控制） */}
      <RedFlagsCard code={code} />

      {/* AI 速览 + 跟踪指标 + 提醒 */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-5">
        <div className="lg:col-span-3">
          <BriefCard code={code} />
        </div>
        <div className="space-y-5 lg:col-span-2">
          <TrackingCard code={code} onChanged={() => setAlertsKey((k) => k + 1)} />
          <StockAlertsCard code={code} refreshKey={alertsKey} />
        </div>
      </section>

      {/* 多维财务与估值图表 */}
      <section className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="card p-5">
          <div className="mb-3 flex items-center justify-between">
            <span className="card-title">营收与净利润</span>
            <div className="flex items-center gap-2">
              <span className="text-[11px] text-ink-muted">{overview?.stock?.currency === "USD" ? "亿美元" : overview?.stock?.currency === "HKD" ? "亿港元" : "亿元"}</span>
              <div className="flex rounded-lg bg-sunken p-0.5 text-[11px]">
                {(["quarter", "annual"] as const).map((m) => (
                  <button
                    key={m}
                    onClick={() => setRevMode(m)}
                    className={`rounded-md px-2 py-0.5 ${revMode === m ? "bg-surface text-ink shadow-sm" : "text-ink-muted"}`}
                  >
                    {m === "quarter" ? "单季" : "年度"}
                  </button>
                ))}
              </div>
            </div>
          </div>
          {statements.length > 0 ? (
            <EChartsPanel option={revProfitOption as any} height={260} />
          ) : (
            <EmptyChart hint="点击右上角「同步财务数据」拉取历史财报" />
          )}
        </div>

        <div className="card p-5">
          <div className="mb-3 flex items-center justify-between">
            <span className="card-title">盈利能力趋势</span>
            <span className="text-[11px] text-ink-muted">年报口径</span>
          </div>
          {metrics.length > 0 ? (
            <EChartsPanel option={profitabilityOption as any} height={260} />
          ) : (
            <EmptyChart hint="暂无财务指标序列" />
          )}
        </div>

        <div className="card p-5">
          <div className="mb-3 flex items-center justify-between">
            <span className="card-title">PE-TTM 历史估值</span>
            <span className="text-[11px] text-ink-muted">近 5 年估值区间</span>
          </div>
          {valuation.length > 0 ? (
            <EChartsPanel option={peOption as any} height={260} />
          ) : (
            <EmptyChart hint="暂无历史估值数据" />
          )}
        </div>
      </section>

      {/* 已上传文档列表（点击直达财报精读） */}
      <section className="card overflow-hidden">
        <div className="card-header">
          <div className="flex items-center gap-2">
            <FileText size={15} className="text-rose-500" />
            <span className="card-title">已上传财报与研报文档</span>
          </div>
          <Link href="/reader" className="btn-soft h-7 px-2.5 text-[12px]">
            管理 / 上传文档
          </Link>
        </div>

        <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-left">
          <thead>
            <tr className="border-b border-line bg-canvas/60">
              <th className="table-head px-5 py-2.5">文档标题</th>
              <th className="table-head px-3 py-2.5">类型</th>
              <th className="table-head px-3 py-2.5">页数</th>
              <th className="table-head px-3 py-2.5">解析状态</th>
              <th className="table-head px-5 py-2.5 text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {documents.map((doc) => {
              const st = DOC_STATUS_MAP[doc.parse_status] || {
                label: doc.parse_status,
                cls: "bg-sunken text-ink-muted",
              };
              return (
                <tr key={doc.id} className="hover:bg-sunken/40">
                  <td className="px-5 py-3 font-medium text-ink">{doc.title}</td>
                  <td className="px-3 py-3 text-[12px] text-ink-muted">{doc.doc_type}</td>
                  <td className="num px-3 py-3 text-[12px] text-ink-muted">
                    {doc.page_count ? `${doc.page_count} 页` : "—"}
                  </td>
                  <td className="px-3 py-3">
                    <span className={`chip ${st.cls}`}>{st.label}</span>
                  </td>
                  <td className="px-5 py-3 text-right">
                    <Link
                      href={`/reader?docId=${doc.id}`}
                      className="btn-soft h-7 px-3 text-[12px]"
                    >
                      在财报精读中查看 <ExternalLink size={12} />
                    </Link>
                  </td>
                </tr>
              );
            })}
            {documents.length === 0 && (
              <tr>
                <td colSpan={5} className="px-5 py-10 text-center text-[12px] text-ink-muted">
                  该标的暂无已上传文档，可在「财报精读」页面直接上传 PDF
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </div>
      </section>
    </div>
  );
}

function MetricCard({
  label,
  value,
  format,
  suffix = "",
}: {
  label: string;
  value: number | null | undefined;
  format: "percent" | "number";
  suffix?: string;
}) {
  const display =
    value == null ? "—" : format === "percent" ? `${(value * 100).toFixed(2)}%` : `${value.toFixed(2)}${suffix}`;
  return (
    <div className="card p-4">
      <div className="text-[11px] font-medium text-ink-muted">{label}</div>
      <div className="num mt-1.5 text-[20px] font-semibold text-ink">{display}</div>
    </div>
  );
}

function EmptyChart({ hint }: { hint: string }) {
  return (
    <div className="flex h-[260px] items-center justify-center rounded-xl bg-sunken/40 text-[12px] text-ink-muted">
      {hint}
    </div>
  );
}
