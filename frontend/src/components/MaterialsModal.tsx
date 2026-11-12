"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api-client";
import StockPickerInput from "./StockPickerInput";
import { Download, Eye, FolderDown, Check, X, Search } from "lucide-react";

/** 财报与券商研报资料检索弹窗：按标的拉取巨潮官方财报 + 东财券商研报，支持在线预览、下载与一键导入文档库。 */
export default function MaterialsModal({
  open,
  onClose,
  initialStockCode = "",
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  initialStockCode?: string;
  onImported?: (docId: string) => void;
}) {
  const [code, setCode] = useState(initialStockCode);
  const [loading, setLoading] = useState(false);
  const [filings, setFilings] = useState<any[]>([]);
  const [reports, setReports] = useState<any[]>([]);
  const [watchlist, setWatchlist] = useState<any[]>([]);
  const [importingUrl, setImportingUrl] = useState<string | null>(null);
  const [importedMap, setImportedMap] = useState<Record<string, string>>({});
  const [previewPdf, setPreviewPdf] = useState<{ title: string; url: string; downloadUrl: string } | null>(null);
  const [tab, setTab] = useState<"broker" | "filing">("broker");

  async function fetchMaterials(targetCode: string) {
    const c = targetCode.trim().toUpperCase();
    if (!c) return;
    setLoading(true);
    try {
      const res = await api.market.materials(c);
      setFilings(res.filings || []);
      setReports(res.broker_reports || []);
      if ((res.filings || []).length > 0 && (res.broker_reports || []).length === 0) {
        setTab("filing");
      }
    } catch {
      setFilings([]);
      setReports([]);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (!open) return;
    api.watchlist
      .listItems()
      .then((items) => {
        const seen = new Set<string>();
        setWatchlist(
          items.filter((x) => {
            if (seen.has(x.stock_code)) return false;
            seen.add(x.stock_code);
            return true;
          })
        );
      })
      .catch(() => {});
    const init = (initialStockCode || "").trim();
    setCode(init);
    if (init) {
      fetchMaterials(init);
    } else {
      setFilings([]);
      setReports([]);
    }
  }, [open, initialStockCode]);

  if (!open) return null;

  async function handleImport(item: any) {
    setImportingUrl(item.pdf_url);
    try {
      const yearMatch = String(item.date || "").match(/^(\d{4})/);
      const res = await api.documents.importUrl({
        stock_code: code.trim().toUpperCase(),
        title: item.title,
        doc_type: item.doc_type || "broker_report",
        pdf_url: item.pdf_url,
        report_year: yearMatch ? Number(yearMatch[1]) : undefined,
      });
      setImportedMap((prev) => ({ ...prev, [item.pdf_url]: res.document_id }));
      onImported?.(res.document_id);
    } finally {
      setImportingUrl(null);
    }
  }

  const activeList = tab === "filing" ? filings : reports;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/35 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="animate-pop-in flex h-[88dvh] w-full max-w-4xl sm:h-[82vh] flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-float"
      >
        {/* 顶栏 */}
        <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <h3 className="text-[15px] font-semibold text-ink">拉取财报与券商研报</h3>
          <button onClick={onClose} className="btn-ghost h-7 w-7 p-0">
            <X size={16} />
          </button>
        </div>

        {/* 标的搜索与分类切换 */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line bg-canvas/60 px-5 py-3">
          <div className="flex flex-1 items-center gap-2 min-w-[240px]">
            <div className="flex-1 max-w-xs">
              <StockPickerInput
                value={code}
                onChange={setCode}
                onSelectStock={(item) => {
                  setCode(item.code);
                  fetchMaterials(item.code);
                }}
              />
            </div>
            <button
              onClick={() => fetchMaterials(code)}
              disabled={loading || !code.trim()}
              className="btn-primary h-9 px-3.5 text-[12px]"
            >
              <Search size={13} /> {loading ? "拉取中..." : "查询"}
            </button>
          </div>

          <div className="seg">
            <button
              onClick={() => setTab("broker")}
              className={`seg-item ${tab === "broker" ? "seg-item-active" : ""}`}
            >
              券商研报 ({reports.length})
            </button>
            <button
              onClick={() => setTab("filing")}
              className={`seg-item ${tab === "filing" ? "seg-item-active" : ""}`}
            >
              官方财报 ({filings.length})
            </button>
          </div>
        </div>

        {/* 自选股快捷切换 */}
        {watchlist.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-line bg-surface px-5 py-2">
            {watchlist.slice(0, 10).map((item) => (
              <button
                key={item.stock_code}
                type="button"
                onClick={() => {
                  setCode(item.stock_code);
                  fetchMaterials(item.stock_code);
                }}
                className={`rounded-full px-2.5 py-0.5 text-[11px] transition ${
                  code.toUpperCase() === item.stock_code
                    ? "bg-rose-500 text-white"
                    : "bg-sunken text-ink-soft hover:bg-rose-50 hover:text-rose-600"
                }`}
              >
                {item.stock?.name && item.stock.name !== item.stock_code
                  ? `${item.stock.name} ${item.stock_code}`
                  : item.stock_code}
              </button>
            ))}
          </div>
        )}

        {/* 列表主体 */}
        <div className="flex-1 overflow-y-auto divide-y divide-line">
          {loading ? (
            <div className="py-16 text-center text-[13px] text-ink-muted">正在获取资料列表...</div>
          ) : !code.trim() ? (
            <div className="py-16 text-center text-[13px] text-ink-muted">输入股票代码或简称，或点击上方自选股查询</div>
          ) : activeList.length === 0 ? (
            <div className="py-16 text-center text-[13px] text-ink-muted">暂无记录</div>
          ) : (
            activeList.map((item, idx) => {
              const importedId = importedMap[item.pdf_url];
              return (
                <div
                  key={idx}
                  className="flex flex-wrap items-center justify-between gap-3 px-5 py-3 hover:bg-sunken/40"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[13px] font-medium text-ink">{item.title}</span>
                      {item.rating && <span className="chip shrink-0 bg-up-soft text-up">{item.rating}</span>}
                    </div>
                    <div className="mt-0.5 flex items-center gap-2 text-[11px] text-ink-muted">
                      <span>{item.org || item.source}</span>
                      <span className="num">{item.date}</span>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      onClick={() =>
                        setPreviewPdf({
                          title: item.title,
                          url: api.market.pdfProxyUrl(item.pdf_url, false, `${item.title}.pdf`),
                          downloadUrl: api.market.pdfProxyUrl(item.pdf_url, true, `${item.title}.pdf`),
                        })
                      }
                      className="btn-outline h-7 px-2.5 text-[12px]"
                    >
                      <Eye size={12} /> 预览
                    </button>
                    <a
                      href={api.market.pdfProxyUrl(item.pdf_url, true, `${item.title}.pdf`)}
                      className="btn-outline h-7 px-2.5 text-[12px]"
                    >
                      <Download size={12} /> 下载
                    </a>
                    <button
                      disabled={Boolean(importedId) || importingUrl === item.pdf_url}
                      onClick={() => handleImport(item)}
                      className={`btn h-7 px-2.5 text-[12px] ${importedId ? "btn-soft" : "btn-primary"}`}
                    >
                      {importedId ? (
                        <>
                          <Check size={12} /> 已入库
                        </>
                      ) : importingUrl === item.pdf_url ? (
                        "导入中..."
                      ) : (
                        <>
                          <FolderDown size={12} /> 导入文档库
                        </>
                      )}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* 在线预览二层弹窗 */}
      {previewPdf && (
        <div
          className="fixed inset-0 z-[60] flex items-center justify-center bg-ink/50 p-4"
          onClick={() => setPreviewPdf(null)}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-line bg-surface shadow-float"
          >
            <div className="flex items-center justify-between border-b border-line px-5 py-3">
              <div className="truncate text-[14px] font-semibold text-ink">{previewPdf.title}</div>
              <div className="flex items-center gap-2">
                <a href={previewPdf.downloadUrl} className="btn-outline h-8 px-3 text-[12px]">
                  <Download size={13} /> 下载 PDF
                </a>
                <button onClick={() => setPreviewPdf(null)} className="btn-ghost h-8 w-8 p-0">
                  <X size={16} />
                </button>
              </div>
            </div>
            <iframe src={previewPdf.url} className="flex-1 w-full bg-sunken" title={previewPdf.title} />
          </div>
        </div>
      )}
    </div>
  );
}
