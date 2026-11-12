"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api-client";
import MarkdownView from "@/components/MarkdownView";
import { Sparkles, RefreshCw, Download } from "lucide-react";

/** 个股 AI 速览：用库里的财务、估值、排雷和原文生成一页短评，可重新生成、导出 PDF。 */
export default function BriefCard({ code }: { code: string }) {
  const router = useRouter();
  const [brief, setBrief] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<any>(null);

  async function poll(id: string) {
    clearTimeout(timer.current);
    try {
      const r = await api.research.get(id);
      setBrief(r);
      if (r.status === "generating" || r.status === "planning") {
        setBusy(true);
        timer.current = setTimeout(() => poll(id), 2500);
      } else {
        setBusy(false);
        if (r.status === "failed") setError("生成失败，可以再试一次");
      }
    } catch {
      setBusy(false);
    }
  }

  useEffect(() => {
    setLoading(true);
    api.research
      .list(code)
      .then((list) => {
        const latest = list.find((r: any) => r.perspective === "速览");
        if (latest) return poll(latest.id);
      })
      .catch(() => {})
      .finally(() => setLoading(false));
    return () => clearTimeout(timer.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code]);

  async function generate() {
    setError(null);
    setBusy(true);
    try {
      const r = await api.research.brief(code);
      setBrief(r);
      poll(r.id);
    } catch (e: any) {
      setBusy(false);
      setError(e?.message || "生成失败");
    }
  }

  const citations: any[] = brief?.citations_json || [];
  const cited = new Set<number>(citations.map((c) => c.index));
  const done = brief?.status === "completed" && brief?.content_markdown;

  return (
    <section className="card overflow-hidden">
      <div className="card-header">
        <div className="flex items-center gap-2">
          <Sparkles size={15} className="text-rose-500" />
          <span className="card-title whitespace-nowrap">AI 速览</span>
          {done && (
            <span className="hidden text-[11px] text-ink-muted sm:inline">
              {new Date(brief.created_at).toLocaleString("zh-CN", { hour12: false })}
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          {done && (
            <a href={api.research.exportPdfUrl(brief.id)} target="_blank" className="btn-soft h-7 px-2.5 text-[12px]">
              <Download size={12} /> PDF
            </a>
          )}
          <button onClick={generate} disabled={busy} className="btn-outline h-7 px-2.5 text-[12px]">
            <RefreshCw size={12} className={busy ? "animate-spin text-rose-500" : ""} />
            {busy ? "生成中…" : done ? "重新生成" : "生成速览"}
          </button>
        </div>
      </div>
      <div className="px-5 py-4">
        {loading ? (
          <div className="text-[12px] text-ink-muted">加载中…</div>
        ) : busy && !done ? (
          <div className="text-[12px] text-ink-muted">正在读财务数据、估值和原文，大约半分钟…</div>
        ) : done ? (
          <>
            <MarkdownView
              content={brief.content_markdown}
              citedIndexes={cited}
              onCite={(n) => {
                const c = citations.find((x) => x.index === n);
                if (c?.document_id) router.push(`/reader?docId=${c.document_id}&page=${c.page || 1}`);
              }}
            />
            {citations.length > 0 && (
              <div className="mt-3 border-t border-line pt-2 text-[11px] text-ink-muted">
                引用：
                {citations.map((c) => (
                  <button
                    key={c.index}
                    onClick={() => router.push(`/reader?docId=${c.document_id}&page=${c.page || 1}`)}
                    className="ml-2 underline decoration-dotted hover:text-rose-600"
                  >
                    [{c.index}] 第 {c.page} 页
                  </button>
                ))}
              </div>
            )}
          </>
        ) : (
          <div className="text-[12px] text-ink-muted">
            {error || "一键生成这只股票的短评：业绩趋势、估值位置、风险信号和接下来该盯的指标。"}
          </div>
        )}
        {error && done && <div className="mt-2 text-[12px] text-up">{error}</div>}
      </div>
    </section>
  );
}
