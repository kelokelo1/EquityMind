"use client";

import { useEffect, useMemo, useState } from "react";
import { api } from "@/lib/api-client";
import EChartsPanel from "@/components/EChartsPanel";
import { RefreshCw, RotateCcw } from "lucide-react";

const JOB_STYLE: Record<string, { label: string; cls: string }> = {
  completed: { label: "已完成", cls: "bg-down-soft text-down" },
  running: { label: "运行中", cls: "bg-amber-soft text-amber" },
  pending: { label: "排队中", cls: "bg-sunken text-ink-muted" },
  failed: { label: "失败", cls: "bg-up-soft text-up" },
};

export default function ObservabilityPage() {
  const [traces, setTraces] = useState<any[]>([]);
  const [costSummary, setCostSummary] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [evalRuns, setEvalRuns] = useState<any[]>([]);
  const [refreshing, setRefreshing] = useState(false);

  async function load() {
    setRefreshing(true);
    try {
      const [t, c, j, e] = await Promise.allSettled([
        api.observability.traces(),
        api.observability.costSummary(),
        api.observability.jobs(),
        api.observability.evalRuns(),
      ]);
      // 数据没变就不更新，避免每 8 秒图表重绘、动画重播
      const keep = (prev: any[], next: any[]) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next);
      if (t.status === "fulfilled") setTraces((p) => keep(p, t.value));
      if (c.status === "fulfilled") setCostSummary((p) => keep(p, c.value));
      if (j.status === "fulfilled") setJobs((p) => keep(p, j.value));
      if (e.status === "fulfilled") setEvalRuns((p) => keep(p, e.value));
    } finally {
      setRefreshing(false);
    }
  }

  useEffect(() => {
    load();
    const timer = setInterval(load, 8000);
    return () => clearInterval(timer);
  }, []);

  const costOption = useMemo(() => ({
    tooltip: {
      trigger: "axis",
      formatter: (ps: any) => {
        const d = costSummary[ps?.[0]?.dataIndex] || {};
        return `${d.day}<br/>成本 $${Number(d.cost_usd || 0).toFixed(4)}<br/>输入 ${d.prompt_tokens || 0} / 输出 ${d.completion_tokens || 0} token`;
      },
    },
    grid: { left: 8, right: 12, top: 28, bottom: 4, containLabel: true },
    xAxis: {
      type: "category",
      data: costSummary.map((c) => c.day.slice(5)),
      axisLine: { lineStyle: { color: "#E2E8F0" } },
      axisLabel: { color: "#64748B", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      name: "美元",
      nameTextStyle: { color: "#64748B", fontSize: 11, align: "left" },
      splitLine: { lineStyle: { color: "#EDF1F5" } },
      axisLabel: { color: "#64748B", fontSize: 11 },
    },
    series: [
      {
        name: "每日成本",
        type: "bar",
        barMaxWidth: 26,
        itemStyle: { color: "#2C5282", borderRadius: [4, 4, 0, 0] },
        data: costSummary.map((c) => c.cost_usd),
      },
    ],
  }), [costSummary]);

  const evalOption = useMemo(() => ({
    tooltip: { trigger: "axis" },
    legend: { top: 0, right: 8, textStyle: { color: "#64748B", fontSize: 11 } },
    grid: { left: 44, right: 18, top: 32, bottom: 28 },
    xAxis: {
      type: "category",
      data: evalRuns.map((r) => r.run_name),
      axisLine: { lineStyle: { color: "#E2E8F0" } },
      axisLabel: { color: "#64748B", fontSize: 11 },
    },
    yAxis: {
      type: "value",
      splitLine: { lineStyle: { color: "#EDF1F5" } },
      axisLabel: { color: "#64748B", fontSize: 11 },
    },
    series: [
      { name: "Recall@5", type: "bar", barMaxWidth: 18, itemStyle: { borderRadius: [4, 4, 0, 0] }, data: evalRuns.map((r) => r.metrics_summary?.recall_at_5) },
      { name: "Faithfulness", type: "bar", barMaxWidth: 18, itemStyle: { borderRadius: [4, 4, 0, 0] }, data: evalRuns.map((r) => r.metrics_summary?.faithfulness) },
      { name: "Citation Precision", type: "bar", barMaxWidth: 18, itemStyle: { borderRadius: [4, 4, 0, 0] }, data: evalRuns.map((r) => r.metrics_summary?.citation_precision) },
    ],
  }), [evalRuns]);

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 p-4 md:space-y-6 md:p-8 animate-fade-in">
      <header className="flex items-center justify-between">
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">可观测性与评测后台</h1>
        <button onClick={load} className="btn-outline h-8 px-3 text-[12px]">
          <RefreshCw size={13} className={refreshing ? "animate-spin text-rose-500" : ""} /> 刷新
        </button>
      </header>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="card p-5">
          <div className="mb-3 flex items-center justify-between">
            <span className="card-title">每日 LLM 成本</span>
            <span className="text-[11px] text-ink-muted">近 7 天</span>
          </div>
          {costSummary.length > 0 ? (
            <EChartsPanel option={costOption as any} height={260} />
          ) : (
            <ChartEmpty text="还没有 LLM 调用记录，问答、速览等用到模型后会出现在这里" />
          )}
        </div>
        <div className="card p-5">
          <div className="mb-3 card-title">RAG 评测方案对比</div>
          {evalRuns.length > 0 ? (
            <EChartsPanel option={evalOption as any} height={260} />
          ) : (
            <ChartEmpty text="还没跑过 RAG 评测。评测题是茅台、宁德年报的问题，先上传这两份年报再跑才有意义" />
          )}
        </div>
      </div>

      <div className="card overflow-hidden">
        <div className="card-header">
          <span className="card-title">后台任务队列</span>
          <span className="text-[11px] text-ink-muted">共 {jobs.length} 条记录</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr className="border-b border-line bg-canvas/60">
                <th className="table-head px-5 py-2.5">类型</th>
                <th className="table-head px-3 py-2.5">状态</th>
                <th className="table-head px-3 py-2.5">进度与日志</th>
                <th className="table-head px-5 py-2.5 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {jobs.map((j) => {
                const st = JOB_STYLE[j.status] || { label: j.status, cls: "bg-sunken text-ink-muted" };
                return (
                  <tr key={j.id} className="hover:bg-sunken/40">
                    <td className="px-5 py-2.5 font-medium text-ink">{j.job_type}</td>
                    <td className="px-3 py-2.5">
                      <span className={`chip ${st.cls}`}>{st.label}</span>
                    </td>
                    <td className="px-3 py-2.5 text-[12px] text-ink-soft">
                      <span className="num font-medium text-ink">{j.progress ?? 0}%</span>{" "}
                      {j.progress_msg || j.error_message || ""}
                    </td>
                    <td className="px-5 py-2.5 text-right">
                      {j.status === "failed" && (
                        <button
                          onClick={() => api.observability.retryJob(j.id).then(load)}
                          className="btn-soft h-7 px-2.5 text-[12px]"
                        >
                          <RotateCcw size={12} /> 重试
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {jobs.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-5 py-8 text-center text-[12px] text-ink-muted">
                    暂无后台任务
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card overflow-hidden">
        <div className="card-header">
          <span className="card-title">Agent 执行链路 Trace</span>
          <span className="text-[11px] text-ink-muted">最近 30 条</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead>
              <tr className="border-b border-line bg-canvas/60">
                <th className="table-head px-5 py-2.5">节点</th>
                <th className="table-head px-3 py-2.5">类型</th>
                <th className="table-head px-3 py-2.5 text-right">耗时 (ms)</th>
                <th className="table-head px-5 py-2.5 text-right">Token</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {traces.slice(0, 30).map((t) => (
                <tr key={t.id} className="hover:bg-sunken/40">
                  <td className="px-5 py-2.5 font-medium text-ink">{t.node_name}</td>
                  <td className="px-3 py-2.5 text-[12px] text-ink-muted">{t.span_type}</td>
                  <td className="num px-3 py-2.5 text-right text-ink">{t.latency_ms}</td>
                  <td className="num px-5 py-2.5 text-right text-ink">
                    {(t.prompt_tokens || 0) + (t.completion_tokens || 0)}
                  </td>
                </tr>
              ))}
              {traces.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-5 py-8 text-center text-[12px] text-ink-muted">
                    暂无 Trace 记录
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function ChartEmpty({ text }: { text: string }) {
  return (
    <div className="flex h-[260px] items-center justify-center rounded-xl bg-sunken/40 px-6 text-center text-[12px] text-ink-muted">
      {text}
    </div>
  );
}
