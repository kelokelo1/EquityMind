"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api, QuoteSummary, WatchlistGroup, WatchlistItem } from "@/lib/api-client";
import { getViewCache, setViewCache } from "@/lib/view-cache";
import KLineChart from "@/components/KLineChart";
import Sparkline from "@/components/Sparkline";
import QuickAddStockModal from "@/components/QuickAddStockModal";
import {
  Search,
  Plus,
  RefreshCw,
  Trash2,
  ArrowUpRight,
  TrendingUp,
  TrendingDown,
  Layers,
  FolderPlus,
} from "lucide-react";

interface DashCache {
  groups: WatchlistGroup[];
  groupId: string | null;
  items: WatchlistItem[];
  quotes: Record<string, QuoteSummary>;
  selectedCode: string | null;
}

export default function DashboardPage() {
  const cached = getViewCache<DashCache>("dashboard:main");
  const [groups, setGroups] = useState<WatchlistGroup[]>(() => cached?.groups ?? []);
  const [groupId, setGroupId] = useState<string | null>(() => cached?.groupId ?? null);
  const [items, setItems] = useState<WatchlistItem[]>(() => cached?.items ?? []);
  const [quotes, setQuotes] = useState<Record<string, QuoteSummary>>(() => cached?.quotes ?? {});
  const [loading, setLoading] = useState(() => !cached);
  const [selectedCode, setSelectedCode] = useState<string | null>(() => cached?.selectedCode ?? null);
  const [quickAddOpen, setQuickAddOpen] = useState(false);
  const [syncingCode, setSyncingCode] = useState<string | null>(null);
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [newGroupName, setNewGroupName] = useState("");
  const [toast, setToast] = useState<string | null>(null);

  function showToast(msg: string) {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? null : cur)), 2600);
  }

  async function loadGroupsAndItems(targetGroupId?: string, silent = false) {
    if (!silent) setLoading(true);
    try {
      let gs = await api.watchlist.listGroups();
      if (gs.length === 0) {
        gs = [await api.watchlist.createGroup("默认自选")];
      }
      setGroups(gs);
      const gid = targetGroupId || groupId || gs[0].id;
      setGroupId(gid);
      const data = await api.watchlist.listItems(gid);
      // 前端按 stock_code 去重展示（兼容历史脏数据）
      const deduped: WatchlistItem[] = [];
      const seen = new Set<string>();
      for (const it of data) {
        if (!seen.has(it.stock_code)) {
          seen.add(it.stock_code);
          deduped.push(it);
        }
      }
      setItems(deduped);
      const nextSelected = deduped.length > 0 ? (selectedCode && seen.has(selectedCode) ? selectedCode : deduped[0].stock_code) : null;
      setSelectedCode(nextSelected);
      setViewCache<DashCache>("dashboard:main", {
        groups: gs,
        groupId: gid,
        items: deduped,
        quotes: getViewCache<DashCache>("dashboard:main")?.quotes ?? {},
        selectedCode: nextSelected,
      });
      if (deduped.length > 0) {
        api.market
          .quotes(deduped.map((x) => x.stock_code))
          .then((qs) => {
            const map: Record<string, QuoteSummary> = {};
            for (const q of qs) map[q.code] = q;
            setQuotes(map);
            const cur = getViewCache<DashCache>("dashboard:main");
            if (cur) setViewCache<DashCache>("dashboard:main", { ...cur, quotes: map });
          })
          .catch(() => {});
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    loadGroupsAndItems(undefined, Boolean(cached));
  }, []);

  // 支持快捷键 Ctrl+K / Cmd+K 唤起快捷添加弹窗
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setQuickAddOpen(true);
      } else if (e.key === "Escape") {
        setQuickAddOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  async function handleSync(code: string) {
    setSyncingCode(code);
    try {
      await api.financials.triggerSync(code);
      showToast(`已触发 ${code} 财务与估值同步任务`);
    } finally {
      setSyncingCode(null);
    }
  }

  async function handleRemove(item: WatchlistItem) {
    await api.watchlist.removeItem(item.id);
    showToast(`已从自选移除 ${item.stock?.name || item.stock_code}`);
    await loadGroupsAndItems(groupId || undefined);
  }

  async function handleCreateGroup() {
    if (!newGroupName.trim()) return;
    const g = await api.watchlist.createGroup(newGroupName.trim());
    setNewGroupName("");
    setCreatingGroup(false);
    await loadGroupsAndItems(g.id);
  }

  const existingCodes = useMemo(() => new Set(items.map((x) => x.stock_code)), [items]);

  const stats = useMemo(() => {
    let up = 0;
    let down = 0;
    let latestDate: string | null = null;
    for (const it of items) {
      const q = quotes[it.stock_code];
      if (!q) continue;
      if (q.pct !== null && q.pct > 0) up++;
      else if (q.pct !== null && q.pct < 0) down++;
      if (q.date && (!latestDate || q.date > latestDate)) latestDate = q.date;
    }
    return { total: items.length, up, down, latestDate };
  }, [items, quotes]);

  const selectedItem = items.find((x) => x.stock_code === selectedCode) || null;

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 p-4 md:space-y-6 md:p-8 animate-fade-in">
      {/* 顶部标题与快捷搜索入口 */}
      <header className="flex flex-wrap items-center justify-between gap-4">
        <h1 className="text-[20px] font-semibold tracking-tight text-ink">自选股总览</h1>

        <div className="flex w-full flex-wrap items-center gap-2.5 sm:w-auto">
          <button
            onClick={() => setQuickAddOpen(true)}
            className="flex h-9 w-full items-center justify-between rounded-xl sm:w-64 border border-line bg-surface px-3.5 text-[13px] text-ink-muted shadow-card transition hover:border-rose-300 hover:text-ink"
          >
            <span className="flex items-center gap-2">
              <Search size={14} className="text-rose-500" />
              搜索代码或名称预览...
            </span>
            <kbd className="hidden rounded bg-sunken sm:inline px-1.5 py-0.5 text-[10px] text-ink-muted">Ctrl K</kbd>
          </button>

          <button onClick={() => setQuickAddOpen(true)} className="btn-primary h-9 px-4">
            <Plus size={15} /> 快捷添加自选
          </button>
        </div>
      </header>

      {/* 分组切换栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3">
        <div className="flex flex-wrap items-center gap-1.5">
          {groups.map((g) => {
            const active = g.id === groupId;
            return (
              <button
                key={g.id}
                onClick={() => loadGroupsAndItems(g.id)}
                className={`rounded-full px-3.5 py-1.5 text-[12px] font-medium transition ${
                  active
                    ? "bg-rose-500 text-white shadow-sm"
                    : "bg-surface text-ink-soft border border-line hover:border-rose-200 hover:text-ink"
                }`}
              >
                {g.name}
              </button>
            );
          })}

          {creatingGroup ? (
            <div className="flex items-center gap-1.5">
              <input
                autoFocus
                value={newGroupName}
                onChange={(e) => setNewGroupName(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleCreateGroup()}
                placeholder="分组名称"
                className="input h-8 w-32 text-[12px]"
              />
              <button onClick={handleCreateGroup} className="btn-soft h-8 px-2.5 text-[12px]">
                确定
              </button>
              <button
                onClick={() => setCreatingGroup(false)}
                className="btn-ghost h-8 px-2 text-[12px]"
              >
                取消
              </button>
            </div>
          ) : (
            <button
              onClick={() => setCreatingGroup(true)}
              className="btn-ghost h-8 rounded-full px-3 text-[12px]"
            >
              <FolderPlus size={13} /> 新建分组
            </button>
          )}
        </div>

        {toast && (
          <div className="animate-fade-in rounded-full bg-rose-50 px-3 py-1 text-[12px] text-rose-600 border border-rose-200">
            {toast}
          </div>
        )}
      </div>

      {/* 顶部三张汇总卡片 */}
      <section className="grid grid-cols-3 gap-2 sm:gap-4">
        <div className="card p-3 sm:p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-ink-muted sm:text-[12px]">当前分组标的</span>
            <Layers size={15} className="hidden sm:block text-rose-400" />
          </div>
          <div className="num mt-1.5 text-[20px] font-semibold text-ink sm:mt-2 sm:text-[26px]">{stats.total}</div>
        </div>

        <div className="card p-3 sm:p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-ink-muted sm:text-[12px]">涨跌分布</span>
            <TrendingUp size={15} className="hidden sm:block text-up" />
          </div>
          <div className="mt-1.5 flex items-baseline gap-1.5 sm:mt-2 sm:gap-4">
            <span className="num text-[20px] font-semibold value-up sm:text-[26px]">{stats.up}</span>
            <span className="text-[12px] text-ink-muted">涨</span>
            <span className="num text-[20px] font-semibold value-down sm:text-[26px]">{stats.down}</span>
            <span className="text-[12px] text-ink-muted">跌</span>
          </div>
        </div>

        <div className="card p-3 sm:p-4">
          <div className="flex items-center justify-between">
            <span className="text-[11px] text-ink-muted sm:text-[12px]">行情日期</span>
            <TrendingDown size={15} className="hidden sm:block text-down" />
          </div>
          <div className="num mt-1.5 truncate text-[14px] font-semibold text-ink sm:mt-2 sm:text-[22px]">
            {stats.latestDate || "—"}
          </div>
        </div>
      </section>

      {/* 主体：左自选股列表 + 右实时 K 线联动预览 */}
      <section className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        {/* 左侧自选股列表 */}
        <div className="card overflow-hidden xl:col-span-7">
          <div className="card-header">
            <span className="card-title">自选股行情</span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left">
              <thead>
                <tr className="border-b border-line bg-canvas/60">
                  <th className="table-head px-4 py-2.5">标的</th>
                  <th className="table-head px-3 py-2.5 text-right">最新价</th>
                  <th className="table-head px-3 py-2.5 text-right">涨跌幅</th>
                  <th className="table-head hidden px-3 py-2.5 sm:table-cell">60日走势</th>
                  <th className="table-head hidden px-3 py-2.5 md:table-cell">行业</th>
                  <th className="table-head px-4 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {loading && (
                  <tr>
                    <td colSpan={6} className="px-4 py-12 text-center text-[12px] text-ink-muted">
                      正在加载自选股与行情...
                    </td>
                  </tr>
                )}
                {!loading && items.length === 0 && (
                  <tr>
                    <td colSpan={6} className="px-4 py-14 text-center">
                      <div className="text-[13px] font-medium text-ink">当前分组还没有自选股</div>
                      <p className="mt-1 text-[12px] text-ink-muted">
                        点击下方按钮通过代码或名称实时搜索并快捷添加
                      </p>
                      <button
                        onClick={() => setQuickAddOpen(true)}
                        className="btn-primary mt-4 h-8 px-4"
                      >
                        <Plus size={14} /> 快捷添加自选
                      </button>
                    </td>
                  </tr>
                )}
                {!loading &&
                  items.map((item) => {
                    const q = quotes[item.stock_code];
                    const active = selectedCode === item.stock_code;
                    const pct = q?.pct ?? null;
                    return (
                      <tr
                        key={item.id}
                        onClick={() => setSelectedCode(item.stock_code)}
                        className={`cursor-pointer transition-colors ${
                          active ? "bg-rose-50/70" : "hover:bg-sunken/50"
                        }`}
                      >
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <span
                              className={`h-2 w-2 rounded-full ${
                                active ? "bg-rose-500" : "bg-transparent"
                              }`}
                            />
                            <div>
                              <Link
                                href={`/stock/${encodeURIComponent(item.stock_code)}`}
                                onClick={(e) => e.stopPropagation()}
                                className="font-medium text-ink hover:text-rose-600"
                              >
                                {item.stock?.name && item.stock.name !== item.stock_code
                                  ? item.stock.name
                                  : item.stock_code}
                              </Link>
                              <div className="num text-[11px] text-ink-muted">{item.stock_code}</div>
                            </div>
                          </div>
                        </td>
                        <td className="num px-3 py-3 text-right text-[14px] font-medium text-ink">
                          {q?.price != null ? q.price.toFixed(2) : "—"}
                        </td>
                        <td className="px-3 py-3 text-right">
                          {pct != null ? (
                            <span
                              className={`chip num ${
                                pct >= 0 ? "bg-up-soft text-up" : "bg-down-soft text-down"
                              }`}
                            >
                              {pct >= 0 ? "+" : ""}
                              {pct.toFixed(2)}%
                            </span>
                          ) : (
                            <span className="text-ink-faint">—</span>
                          )}
                        </td>
                        <td className="hidden px-3 py-3 sm:table-cell">
                          <Sparkline
                            data={q?.spark || []}
                            width={84}
                            height={26}
                            positive={pct !== null ? pct >= 0 : undefined}
                          />
                        </td>
                        <td className="hidden px-3 py-3 text-[12px] text-ink-muted md:table-cell">
                          {item.stock?.industry || "—"}
                        </td>
                        <td className="px-4 py-3 text-right" onClick={(e) => e.stopPropagation()}>
                          <div className="inline-flex items-center gap-1">
                            <button
                              onClick={() => handleSync(item.stock_code)}
                              disabled={syncingCode === item.stock_code}
                              className="btn-ghost h-7 w-7 p-0"
                              title="同步财务与估值"
                            >
                              <RefreshCw
                                size={13}
                                className={syncingCode === item.stock_code ? "animate-spin text-rose-500" : ""}
                              />
                            </button>
                            <Link
                              href={`/stock/${encodeURIComponent(item.stock_code)}`}
                              className="btn-ghost h-7 w-7 p-0"
                              title="进入个股深度页"
                            >
                              <ArrowUpRight size={14} />
                            </Link>
                            <button
                              onClick={() => handleRemove(item)}
                              className="btn-ghost h-7 w-7 p-0 hover:text-up"
                              title="移除自选"
                            >
                              <Trash2 size={13} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </div>
        </div>

        {/* 右侧 K 线联动预览 */}
        <div className="card flex flex-col xl:col-span-5">
          <div className="card-header">
            <span className="card-title">K 线快捷预览</span>
            {selectedCode && (
              <Link
                href={`/stock/${encodeURIComponent(selectedCode)}`}
                className="btn-soft h-7 px-2.5 text-[12px]"
              >
                深度分析 <ArrowUpRight size={13} />
              </Link>
            )}
          </div>
          <div className="flex-1 p-5">
            {selectedCode ? (
              <KLineChart
                code={selectedCode}
                name={
                  selectedItem?.stock?.name && selectedItem.stock.name !== selectedCode
                    ? selectedItem.stock.name
                    : undefined
                }
                height={340}
                compact
              />
            ) : (
              <div className="flex h-[340px] flex-col items-center justify-center text-center text-ink-muted">
                <p className="text-[13px]">选择左侧任意自选股查看 K 线图</p>
                <p className="mt-1 text-[11px]">支持日 K / 周 K / 月 K、均线与成交量</p>
              </div>
            )}
          </div>
        </div>
      </section>

      {/* 快捷搜索与实时预览弹窗 */}
      <QuickAddStockModal
        open={quickAddOpen}
        onClose={() => setQuickAddOpen(false)}
        groupId={groupId}
        existingCodes={existingCodes}
        onAdded={() => loadGroupsAndItems(groupId || undefined)}
      />
    </div>
  );
}
