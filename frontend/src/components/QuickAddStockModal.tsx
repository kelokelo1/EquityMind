"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, DiscoverStockItem, QuoteSummary } from "@/lib/api-client";
import Sparkline from "./Sparkline";
import { Search, Plus, Check, X, ArrowUpRight, Sparkles, ChevronLeft, ChevronRight } from "lucide-react";

const BOARDS = [
  { key: "amount", label: "成交额榜", tip: "今日资金最活跃的热门股" },
  { key: "mktcap", label: "大盘龙头", tip: "A 股总市值靠前的核心蓝筹" },
  { key: "gainers", label: "今日涨幅", tip: "今日领涨强势股" },
  { key: "losers", label: "今日跌幅", tip: "今日回调较多的标的" },
  { key: "turnover", label: "活跃换手", tip: "今日换手率最高的活跃股" },
] as const;

type BoardKey = (typeof BOARDS)[number]["key"];

export default function QuickAddStockModal({
  open,
  onClose,
  groupId,
  existingCodes,
  onAdded,
}: {
  open: boolean;
  onClose: () => void;
  groupId: string | null;
  existingCodes: Set<string>;
  onAdded: () => Promise<void> | void;
}) {
  const [query, setQuery] = useState("");
  const [board, setBoard] = useState<BoardKey>("amount");
  const [page, setPage] = useState(1);
  const [results, setResults] = useState<DiscoverStockItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [selected, setSelected] = useState<DiscoverStockItem | null>(null);
  const [previewQuote, setPreviewQuote] = useState<QuoteSummary | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [addingCode, setAddingCode] = useState<string | null>(null);
  const [addedLocal, setAddedLocal] = useState<Set<string>>(new Set());

  // 搜索有内容时走全市场关键词检索；为空时走实时榜单分页发现
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setSearching(true);
    const trimmed = query.trim();
    const timer = setTimeout(() => {
      const req = trimmed
        ? api.market.search(trimmed, 15)
        : api.market.discover(board, page, 15);
      req
        .then((list) => {
          if (cancelled) return;
          setResults(list);
          if (list.length > 0) {
            setSelected((prev) => (prev && list.some((x) => x.code === prev.code) ? prev : list[0]));
          } else {
            setSelected(null);
          }
        })
        .catch(() => {
          if (!cancelled) setResults([]);
        })
        .finally(() => {
          if (!cancelled) setSearching(false);
        });
    }, trimmed ? 180 : 30);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [open, query, board, page]);

  // 加载右侧预览 60 日走势行情
  useEffect(() => {
    if (!open || !selected) {
      setPreviewQuote(null);
      return;
    }
    let cancelled = false;
    setLoadingPreview(true);
    api.market
      .quotes([selected.code])
      .then((list) => {
        if (!cancelled) setPreviewQuote(list[0] || null);
      })
      .catch(() => {
        if (!cancelled) setPreviewQuote(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingPreview(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, selected?.code]);

  if (!open) return null;

  async function handleQuickAdd(item: DiscoverStockItem) {
    if (!groupId) return;
    setAddingCode(item.code);
    try {
      await api.watchlist.addItem({
        group_id: groupId,
        stock_code: item.code,
        name: item.name,
      });
      setAddedLocal((prev) => new Set(prev).add(item.code));
      await onAdded();
    } finally {
      setAddingCode(null);
    }
  }

  const isAdded = (code: string) => existingCodes.has(code) || addedLocal.has(code);
  const activeBoardMeta = BOARDS.find((b) => b.key === board)!;

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-ink/30 px-4 pt-12 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="animate-pop-in max-h-[88dvh] w-full max-w-4xl overflow-y-auto rounded-2xl border border-line bg-surface shadow-float"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 顶部搜索框 */}
        <div className="flex items-center gap-3 border-b border-line px-5 py-3.5">
          <Search size={18} className="text-rose-500" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="知道代码/简称可直接搜索；不知道买什么，下方按实时榜单直接逛..."
            className="flex-1 bg-transparent text-[14px] text-ink outline-none placeholder:text-ink-faint"
          />
          {query && (
            <button onClick={() => setQuery("")} className="text-ink-muted hover:text-ink">
              <X size={15} />
            </button>
          )}
          <button
            onClick={onClose}
            className="rounded-lg px-2 py-1 text-[11px] text-ink-muted hover:bg-sunken hover:text-ink"
          >
            ESC
          </button>
        </div>

        {/* 未输入关键词时：实时发现榜单 Tab */}
        {!query.trim() && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-sunken/40 px-4 py-2.5">
            <div className="flex flex-wrap items-center gap-1.5">
              {BOARDS.map((b) => (
                <button
                  key={b.key}
                  type="button"
                  onClick={() => {
                    setBoard(b.key);
                    setPage(1);
                  }}
                  className={`rounded-full px-3 py-1 text-[12px] transition ${
                    board === b.key
                      ? "bg-rose-500 font-medium text-white shadow-sm"
                      : "bg-surface text-ink-soft hover:bg-line/70 hover:text-ink"
                  }`}
                >
                  {b.label}
                </button>
              ))}
            </div>
            <span className="hidden text-[11px] text-ink-muted sm:inline">{activeBoardMeta.tip}</span>
          </div>
        )}

        {/* 双栏：左实时榜单/搜索结果，右 60 日行情预览 */}
        <div className="grid grid-cols-1 md:grid-cols-12">
          <div className="flex max-h-[430px] flex-col border-b border-line md:col-span-7 md:border-r md:border-b-0">
            <div className="flex items-center justify-between px-4 py-2">
              <span className="eyebrow">
                {query.trim() ? "搜索结果" : `${activeBoardMeta.label} · 实时行情（第 ${page} 页）`}
              </span>
              {searching && <span className="text-[11px] text-ink-muted">加载中...</span>}
            </div>

            <div className="flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
              {results.map((item) => {
                const active = selected?.code === item.code;
                const added = isAdded(item.code);
                const pct = item.pct;
                const amtYi = item.amount ? item.amount / 1e8 : null;
                return (
                  <div
                    key={item.code}
                    onMouseEnter={() => setSelected(item)}
                    onClick={() => setSelected(item)}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-xl px-3 py-2 transition-colors ${
                      active ? "bg-rose-50/90" : "hover:bg-sunken/70"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13px] font-medium text-ink">{item.name}</span>
                        <span className="num text-[11px] text-ink-muted">{item.code}</span>
                      </div>
                      <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-ink-muted">
                        {amtYi != null && amtYi > 0 && <span className="num">成交 {amtYi.toFixed(1)}亿</span>}
                        {item.pe != null && item.pe > 0 && <span className="num">PE {item.pe.toFixed(1)}</span>}
                        {item.turnover != null && item.turnover > 0 && (
                          <span className="num">换手 {item.turnover.toFixed(1)}%</span>
                        )}
                      </div>
                    </div>

                    {item.price != null && (
                      <div className="text-right">
                        <div className="num text-[13px] font-semibold text-ink">{item.price.toFixed(2)}</div>
                        {pct != null && (
                          <div className={`num text-[11px] font-medium ${pct >= 0 ? "value-up" : "value-down"}`}>
                            {pct >= 0 ? "+" : ""}
                            {pct.toFixed(2)}%
                          </div>
                        )}
                      </div>
                    )}

                    <button
                      type="button"
                      disabled={added || addingCode === item.code || !groupId}
                      onClick={(e) => {
                        e.stopPropagation();
                        handleQuickAdd(item);
                      }}
                      className={`ml-1 shrink-0 rounded-lg px-2.5 py-1 text-[11px] font-medium transition ${
                        added
                          ? "bg-emerald-50 text-emerald-700"
                          : "bg-rose-500 text-white hover:bg-rose-600 disabled:opacity-50"
                      }`}
                    >
                      {added ? (
                        <span className="inline-flex items-center gap-0.5">
                          <Check size={12} /> 已自选
                        </span>
                      ) : addingCode === item.code ? (
                        "添加中..."
                      ) : (
                        <span className="inline-flex items-center gap-0.5">
                          <Plus size={12} /> 加自选
                        </span>
                      )}
                    </button>
                  </div>
                );
              })}

              {!searching && results.length === 0 && (
                <div className="px-4 py-12 text-center text-[12px] text-ink-muted">
                  {query.trim() ? "未匹配到标的，可尝试输入完整代码（如 600519.SH / AAPL）" : "暂未拉取到实时榜单，请稍后重试"}
                </div>
              )}
            </div>

            {!query.trim() && (
              <div className="flex items-center justify-between border-t border-line bg-sunken/30 px-3 py-2 text-[11px] text-ink-muted">
                <button
                  type="button"
                  disabled={page <= 1 || searching}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-0.5 rounded-lg border border-line bg-surface px-2.5 py-1 hover:bg-sunken disabled:opacity-40"
                >
                  <ChevronLeft size={12} /> 上一页
                </button>
                <span className="num">第 {page} 页</span>
                <button
                  type="button"
                  disabled={results.length < 15 || searching}
                  onClick={() => setPage((p) => p + 1)}
                  className="inline-flex items-center gap-0.5 rounded-lg border border-line bg-surface px-2.5 py-1 hover:bg-sunken disabled:opacity-40"
                >
                  下一页 <ChevronRight size={12} />
                </button>
              </div>
            )}
          </div>

          {/* 右侧：选中标的 60 日实时行情预览 */}
          <div className="flex flex-col justify-between bg-sunken/30 p-5 md:col-span-5">
            {selected ? (
              <div className="space-y-4">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-[16px] font-semibold text-ink">{selected.name}</div>
                    <div className="num mt-0.5 text-[12px] text-ink-muted">
                      {selected.code} · {selected.market}
                    </div>
                  </div>
                  <Link
                    href={`/stock/${encodeURIComponent(selected.code)}`}
                    onClick={onClose}
                    className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1 text-[11px] text-ink-soft hover:text-ink"
                  >
                    深度页 <ArrowUpRight size={12} />
                  </Link>
                </div>

                {loadingPreview ? (
                  <div className="flex h-36 items-center justify-center rounded-xl bg-surface text-[12px] text-ink-muted">
                    加载 60 日走势预览...
                  </div>
                ) : previewQuote && previewQuote.price != null ? (
                  <div className="space-y-3 rounded-xl border border-line bg-surface p-4">
                    <div className="flex items-baseline justify-between">
                      <span
                        className={`num text-[24px] font-semibold ${
                          (previewQuote.pct || 0) >= 0 ? "value-up" : "value-down"
                        }`}
                      >
                        {previewQuote.price.toFixed(2)}
                      </span>
                      <span
                        className={`chip num ${
                          (previewQuote.pct || 0) >= 0
                            ? "bg-up-soft text-up"
                            : "bg-down-soft text-down"
                        }`}
                      >
                        {(previewQuote.pct || 0) >= 0 ? "+" : ""}
                        {(previewQuote.pct || 0).toFixed(2)}%
                      </span>
                    </div>

                    {previewQuote.spark && previewQuote.spark.length > 1 && (
                      <div className="pt-1">
                        <Sparkline
                          data={previewQuote.spark}
                          positive={(previewQuote.pct || 0) >= 0}
                          width={260}
                          height={64}
                        />
                        <div className="mt-1 flex justify-between text-[10px] text-ink-muted">
                          <span>近 60 日走势</span>
                          <span>{previewQuote.date || ""}</span>
                        </div>
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="flex h-36 items-center justify-center rounded-xl border border-line bg-surface text-[12px] text-ink-muted">
                    暂无 60 日走势预览，可直接添加自选后查看
                  </div>
                )}

                <div className="flex items-center gap-1.5 rounded-xl bg-rose-50/70 px-3 py-2 text-[11px] text-rose-700">
                  <Sparkles size={13} className="shrink-0" />
                  <span>加入自选后自动后台同步 10 年财报、排雷红绿灯与估值数据</span>
                </div>
              </div>
            ) : (
              <div className="flex h-full items-center justify-center text-[12px] text-ink-muted">
                从左侧实时榜单选择股票查看走势预览
              </div>
            )}

            {selected && (
              <button
                type="button"
                disabled={isAdded(selected.code) || addingCode === selected.code || !groupId}
                onClick={() => handleQuickAdd(selected)}
                className="btn-primary mt-4 w-full justify-center py-2.5 text-[13px] disabled:opacity-50"
              >
                {isAdded(selected.code)
                  ? "已在自选股中"
                  : addingCode === selected.code
                    ? "正在加入..."
                    : `将 ${selected.name} 加入自选`}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
