"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { createPortal } from "react-dom";
import { api } from "@/lib/api-client";
import { getViewCache, setViewCache } from "@/lib/view-cache";
import { Plus, X, Search, RotateCcw, Pencil, Check } from "lucide-react";

type Quote = {
  symbol: string;
  name: string;
  price: number | null;
  prev?: number | null;
  chg: number | null;
  pct: number | null;
  open?: number | null;
  high?: number | null;
  low?: number | null;
  volume?: number | null;
  amount?: number | null;
  open_interest?: number | null;
  acc_nav?: number | null;
  is_nav?: boolean;
  time?: string;
  empty?: boolean;
  from_watchlist?: boolean;
};

const TABS = [
  { key: "index", label: "指数" },
  { key: "a", label: "A股" },
  { key: "hk", label: "港股" },
  { key: "us", label: "美股" },
  { key: "futures", label: "期货" },
  { key: "options", label: "期权" },
  { key: "fund", label: "基金" },
  { key: "fx", label: "外汇" },
];
const TAB_LABEL: Record<string, string> = Object.fromEntries(TABS.map((t) => [t.key, t.label]));

function fmtPrice(v: number | null | undefined, symbol = "") {
  if (v == null || Number.isNaN(v)) return "--";
  if (symbol.startsWith("fx_") || symbol.startsWith("CON_OP_")) return v.toFixed(4);
  if (symbol.startsWith("f_")) return v.toFixed(4);
  if (Math.abs(v) < 10) return v.toFixed(3);
  return v.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function fmtBig(v: number | null | undefined) {
  if (v == null || !v) return "--";
  if (Math.abs(v) >= 1e8) return (v / 1e8).toFixed(2) + "亿";
  if (Math.abs(v) >= 1e4) return (v / 1e4).toFixed(1) + "万";
  return v.toFixed(0);
}
function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(v)) return "--";
  return (v > 0 ? "+" : "") + v.toFixed(2) + "%";
}
function tone(v: number | null | undefined) {
  if (v == null || v === 0) return "text-ink-muted";
  return v > 0 ? "text-up" : "text-down";
}
function pill(v: number | null | undefined) {
  if (v == null || v === 0) return "bg-sunken text-ink-muted";
  return v > 0 ? "bg-up text-white" : "bg-down text-white";
}
function shortCode(symbol: string) {
  return symbol.replace(/^(gb_|nf_|hf_|fx_s|fx_|f_|hk|CON_OP_)/, "").replace("$", ".").toUpperCase();
}
function toStockCode(symbol: string) {
  const cn = symbol.match(/^(sh|sz|bj)(\d{6})$/);
  if (cn) return `${cn[2]}.${cn[1].toUpperCase()}`;
  const hk = symbol.match(/^hk(\d{5})$/i);
  if (hk) return `${hk[1]}.HK`;
  const us = symbol.match(/^gb_([a-z][a-z0-9$]*)$/i);
  if (us) return us[1].replace("$", ".").toUpperCase();
  return null;
}
function extraCol(tab: string) {
  if (tab === "futures") return "持仓量";
  if (tab === "fund") return "成交额/净值日";
  if (tab === "us") return "成交量";
  if (tab === "fx") return "最高/最低";
  return "成交额";
}
function extraVal(tab: string, q: Quote) {
  if (tab === "futures") return fmtBig(q.open_interest);
  if (tab === "fund") return q.is_nav ? (q.time || "").slice(5) : fmtBig(q.amount);
  if (tab === "us") return fmtBig(q.volume);
  if (tab === "fx") return `${fmtPrice(q.high, q.symbol)} / ${fmtPrice(q.low, q.symbol)}`;
  if (tab === "index" && !/^(sh|sz)/.test(q.symbol)) return "--";
  return fmtBig(q.amount);
}

export default function MarketPage() {
  const router = useRouter();
  const [tab, setTab] = useState(() => getViewCache<string>("market:tab") ?? "index");
  const [items, setItems] = useState<Quote[]>(() => getViewCache<Quote[]>(`market:items:${getViewCache<string>("market:tab") ?? "index"}`) ?? []);
  const [loading, setLoading] = useState(() => !getViewCache<Quote[]>(`market:items:${getViewCache<string>("market:tab") ?? "index"}`));
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [adding, setAdding] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [flash, setFlash] = useState<Record<string, "up" | "down">>({});
  const prevPrices = useRef<Record<string, number | null>>({});

  const load = useCallback(
    async (t: string, silent = false) => {
      if (t === "options") return;
      if (!silent) setLoading(true);
      try {
        const res = await api.quotes.board(t);
        const fl: Record<string, "up" | "down"> = {};
        res.items.forEach((q: Quote) => {
          const old = prevPrices.current[q.symbol];
          if (silent && old != null && q.price != null && q.price !== old) fl[q.symbol] = q.price > old ? "up" : "down";
          prevPrices.current[q.symbol] = q.price;
        });
        setItems(res.items);
        setViewCache<Quote[]>(`market:items:${t}`, res.items);
        setFlash(fl);
        setError(null);
        setUpdatedAt(new Date());
        if (Object.keys(fl).length) setTimeout(() => setFlash({}), 900);
      } catch (e: any) {
        if (!silent) setError(e?.message || "行情加载失败");
      } finally {
        if (!silent) setLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    setViewCache("market:tab", tab);
    const cachedTab = getViewCache<Quote[]>(`market:items:${tab}`);
    prevPrices.current = {};
    if (cachedTab && cachedTab.length > 0) {
      setItems(cachedTab);
      setLoading(false);
      cachedTab.forEach((q) => {
        prevPrices.current[q.symbol] = q.price;
      });
      load(tab, true);
    } else {
      setItems([]);
      load(tab);
    }
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") load(tab, true);
    }, 5000);
    return () => clearInterval(timer);
  }, [tab, load]);

  async function remove(symbol: string) {
    await api.quotes.remove(tab, symbol);
    setItems((xs) => xs.filter((x) => x.symbol !== symbol));
  }
  async function resetTab() {
    if (!confirm(`把「${TAB_LABEL[tab]}」恢复成默认品种？`)) return;
    await api.quotes.reset(tab);
    load(tab);
  }

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 p-4 md:space-y-5 md:p-8 animate-fade-in">
      <header className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-[20px] font-semibold tracking-tight text-ink">行情</h1>
          <p className="mt-0.5 text-[11px] text-ink-muted">
            每 5 秒刷新{updatedAt ? ` · ${updatedAt.toLocaleTimeString("zh-CN", { hour12: false })}` : ""}
          </p>
        </div>
        {tab !== "options" && (
          <div className="flex shrink-0 items-center gap-2">
            {editing && (
              <button onClick={resetTab} className="btn-outline h-8 px-2.5 text-[12px]">
                <RotateCcw size={13} /> <span className="hidden sm:inline">恢复默认</span>
              </button>
            )}
            <button onClick={() => setEditing((v) => !v)} className="btn-outline h-8 px-2.5 text-[12px]">
              {editing ? <Check size={13} /> : <Pencil size={13} />} {editing ? "完成" : "编辑"}
            </button>
            <button onClick={() => setAdding(true)} className="btn-primary h-8 px-3 text-[12px]">
              <Plus size={14} /> 添加
            </button>
          </div>
        )}
      </header>

      <nav className="-mx-4 flex gap-1 overflow-x-auto px-4 pb-1 md:mx-0 md:px-0">
        {TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => {
              setTab(t.key);
              setEditing(false);
            }}
            className={`shrink-0 rounded-lg px-3.5 py-1.5 text-[13px] transition ${
              tab === t.key ? "bg-ink text-white" : "text-ink-soft hover:bg-sunken"
            }`}
          >
            {t.label}
          </button>
        ))}
      </nav>

      {tab === "options" ? (
        <OptionsChain />
      ) : (
        <div className="card overflow-hidden">
          {error && <div className="px-5 py-3 text-[12px] text-up">{error}</div>}
          {/* 桌面表格 */}
          <table className="hidden w-full text-left md:table">
            <thead>
              <tr className="border-b border-line bg-canvas/60">
                <th className="table-head px-5 py-2.5">名称</th>
                <th className="table-head px-3 py-2.5 text-right">最新</th>
                <th className="table-head px-3 py-2.5 text-right">涨跌幅</th>
                <th className="table-head px-3 py-2.5 text-right">涨跌</th>
                {tab !== "fx" && <th className="table-head px-3 py-2.5 text-right">最高 / 最低</th>}
                <th className="table-head px-3 py-2.5 text-right">{extraCol(tab)}</th>
                <th className="table-head px-5 py-2.5 text-right">时间</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {items.map((q) => {
                const code = toStockCode(q.symbol);
                const fl = flash[q.symbol];
                return (
                  <tr
                    key={q.symbol}
                    onClick={() => code && !editing && router.push(`/stock/${code}`)}
                    className={`transition-colors duration-700 ${code && !editing ? "cursor-pointer" : ""} ${
                      fl === "up" ? "bg-up-soft" : fl === "down" ? "bg-down-soft" : "hover:bg-sunken/40"
                    }`}
                  >
                    <td className="px-5 py-2.5">
                      <div className="flex items-center gap-2">
                        {editing && !q.from_watchlist && (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              remove(q.symbol);
                            }}
                            className="grid h-5 w-5 place-items-center rounded-full bg-up-soft text-up"
                            aria-label="移除"
                          >
                            <X size={12} />
                          </button>
                        )}
                        <span className="font-medium text-ink">{q.empty ? "无行情" : q.name}</span>
                        <span className="num text-[11px] text-ink-muted">{shortCode(q.symbol)}</span>
                        {q.from_watchlist && <span className="chip bg-sunken text-ink-muted">自选</span>}
                        {q.is_nav && <span className="chip bg-sunken text-ink-muted">净值</span>}
                      </div>
                    </td>
                    <td className={`num px-3 py-2.5 text-right font-medium ${tone(q.chg)}`}>{fmtPrice(q.price, q.symbol)}</td>
                    <td className={`num px-3 py-2.5 text-right ${tone(q.pct)}`}>{fmtPct(q.pct)}</td>
                    <td className={`num px-3 py-2.5 text-right ${tone(q.chg)}`}>
                      {q.chg == null ? "--" : (q.chg > 0 ? "+" : "") + fmtPrice(q.chg, q.symbol)}
                    </td>
                    {tab !== "fx" && (
                      <td className="num px-3 py-2.5 text-right text-[12px] text-ink-soft">
                        {q.is_nav ? "--" : `${fmtPrice(q.high, q.symbol)} / ${fmtPrice(q.low, q.symbol)}`}
                      </td>
                    )}
                    <td className="num px-3 py-2.5 text-right text-[12px] text-ink-soft">{extraVal(tab, q)}</td>
                    <td className="num px-5 py-2.5 text-right text-[11px] text-ink-muted">{(q.time || "").trim().split(" ").pop()}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          {/* 手机列表 */}
          <ul className="divide-y divide-line md:hidden">
            {items.map((q) => {
              const code = toStockCode(q.symbol);
              const fl = flash[q.symbol];
              return (
                <li
                  key={q.symbol}
                  onClick={() => code && !editing && router.push(`/stock/${code}`)}
                  className={`flex items-center gap-3 px-4 py-3 transition-colors duration-700 ${
                    fl === "up" ? "bg-up-soft" : fl === "down" ? "bg-down-soft" : ""
                  }`}
                >
                  {editing && !q.from_watchlist && (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        remove(q.symbol);
                      }}
                      className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-up-soft text-up"
                      aria-label="移除"
                    >
                      <X size={13} />
                    </button>
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-[14px] font-medium text-ink">{q.empty ? "无行情" : q.name}</div>
                    <div className="num mt-0.5 truncate text-[11px] text-ink-muted">
                      {shortCode(q.symbol)}
                      {q.from_watchlist ? " · 自选" : ""}
                      {q.is_nav ? ` · 净值 ${(q.time || "").slice(5)}` : ""}
                      {tab === "futures" && q.open_interest ? ` · 持仓 ${fmtBig(q.open_interest)}` : ""}
                    </div>
                  </div>
                  <div className={`num text-right text-[15px] font-medium ${tone(q.chg)}`}>{fmtPrice(q.price, q.symbol)}</div>
                  <div className={`num w-[76px] shrink-0 rounded-md py-1 text-center text-[13px] font-medium ${pill(q.pct)}`}>
                    {fmtPct(q.pct)}
                  </div>
                </li>
              );
            })}
          </ul>

          {!loading && items.length === 0 && (
            <div className="px-5 py-10 text-center text-[12px] text-ink-muted">
              {tab === "a" ? "自选股会自动出现在这里，也可以点「添加」加其他 A 股" : "这个标签还没有品种，点「添加」搜索"}
            </div>
          )}
          {loading && items.length === 0 && <div className="px-5 py-10 text-center text-[12px] text-ink-muted">加载中…</div>}
        </div>
      )}

      {adding && (
        <AddDialog
          defaultTab={tab}
          onClose={() => setAdding(false)}
          onAdded={(t) => {
            setAdding(false);
            if (t === tab) load(tab);
            else setTab(t);
          }}
        />
      )}
    </div>
  );
}

function AddDialog({
  defaultTab,
  onClose,
  onAdded,
}: {
  defaultTab: string;
  onClose: () => void;
  onAdded: (tab: string) => void;
}) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!q.trim()) {
      setRes([]);
      return;
    }
    const t = setTimeout(() => {
      setBusy(true);
      api.quotes
        .search(q.trim())
        .then(setRes)
        .catch(() => setRes([]))
        .finally(() => setBusy(false));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function add(item: any) {
    const tab = item.tab || defaultTab;
    await api.quotes.add(tab, item.symbol);
    onAdded(tab);
  }

  // 挂到 body 上：页面容器有 transform 动画，fixed 遮罩放在里面盖不住侧栏
  return createPortal(
    <div className="fixed inset-0 z-[100] flex items-start justify-center bg-ink/30 p-4 pt-[12vh]" onClick={onClose}>
      <div
        className="animate-pop-in w-full max-w-md rounded-2xl border border-line bg-surface p-4 shadow-float"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex h-10 items-center gap-2 rounded-xl border border-line px-3">
          <Search size={15} className="text-ink-muted" />
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="名称、代码、拼音，或期货合约如 RB2605"
            className="min-w-0 flex-1 bg-transparent text-[14px] text-ink outline-none placeholder:text-ink-muted"
          />
          <button onClick={onClose} className="text-ink-muted">
            <X size={16} />
          </button>
        </div>
        <ul className="mt-2 max-h-[50vh] overflow-y-auto">
          {res.map((r) => (
            <li key={r.symbol}>
              <button
                onClick={() => add(r)}
                className="flex w-full items-center gap-2 rounded-lg px-2 py-2.5 text-left hover:bg-sunken"
              >
                <span className="min-w-0 flex-1 truncate text-[14px] text-ink">{r.name}</span>
                <span className="num text-[11px] text-ink-muted">{r.code}</span>
                <span className="chip bg-sunken text-ink-muted">{TAB_LABEL[r.tab] || r.tab}</span>
              </button>
            </li>
          ))}
          {busy && <li className="px-2 py-3 text-[12px] text-ink-muted">搜索中…</li>}
          {!busy && q.trim() && res.length === 0 && <li className="px-2 py-3 text-[12px] text-ink-muted">没找到</li>}
          {!q.trim() && (
            <li className="px-2 py-3 text-[12px] leading-relaxed text-ink-muted">
              支持 A 股、港股、美股、指数、ETF、场外基金、国内期货（连续或具体合约）、外盘期货。
            </li>
          )}
        </ul>
      </div>
    </div>
  , document.body);
}

function OptionsChain() {
  const [meta, setMeta] = useState<{ underlyings: any[]; months: string[] } | null>(null);
  const [underlying, setUnderlying] = useState("510050");
  const [month, setMonth] = useState("");
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.quotes
      .optionsMeta()
      .then((m) => {
        setMeta(m);
        setMonth(m.months[0] || "");
      })
      .catch((e) => setError(e?.message || "期权月份获取失败"));
  }, []);

  useEffect(() => {
    if (!month) return;
    let alive = true;
    const run = () =>
      api.quotes
        .optionsChain(underlying, month)
        .then((d) => alive && (setData(d), setError(null)))
        .catch((e) => alive && setError(e?.message || "期权报价获取失败"));
    setData(null);
    run();
    const t = setInterval(() => document.visibilityState === "visible" && run(), 5000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [underlying, month]);

  const spot: number | null = data?.underlying?.price ?? null;
  const atm = useMemo(() => {
    if (!data?.rows?.length || spot == null) return null;
    return data.rows.reduce((a: any, b: any) => (Math.abs(b.strike - spot) < Math.abs(a.strike - spot) ? b : a)).strike;
  }, [data, spot]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {(meta?.underlyings || []).map((u) => (
          <button
            key={u.id}
            onClick={() => setUnderlying(u.id)}
            className={`rounded-lg px-3 py-1.5 text-[12px] ${underlying === u.id ? "bg-rose-50 text-ink ring-1 ring-line" : "text-ink-soft hover:bg-sunken"}`}
          >
            {u.label}
          </button>
        ))}
        <span className="mx-1 h-4 w-px bg-line" />
        {(meta?.months || []).map((m) => (
          <button
            key={m}
            onClick={() => setMonth(m)}
            className={`num rounded-lg px-2.5 py-1.5 text-[12px] ${month === m ? "bg-ink text-white" : "text-ink-soft hover:bg-sunken"}`}
          >
            {m.slice(2).replace("-", "")}
          </button>
        ))}
      </div>

      {data && (
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[12px] text-ink-soft">
          <span className="text-[14px] font-medium text-ink">{data.underlying.name}</span>
          <span className={`num text-[15px] font-medium ${tone(data.underlying.chg)}`}>{fmtPrice(spot, "")}</span>
          <span className={`num ${tone(data.underlying.pct)}`}>{fmtPct(data.underlying.pct)}</span>
          {data.expiry && <span>到期 {data.expiry}</span>}
        </div>
      )}
      {error && <div className="text-[12px] text-up">{error}</div>}

      <div className="card overflow-x-auto">
        <table className="w-full text-right">
          <thead>
            <tr className="border-b border-line bg-canvas/60">
              <th className="table-head hidden px-3 py-2.5 text-right sm:table-cell">持仓</th>
              <th className="table-head px-2 py-2.5 text-right sm:px-3">涨跌幅</th>
              <th className="table-head px-2 py-2.5 text-right sm:px-3">认购</th>
              <th className="table-head bg-sunken/60 px-3 py-2.5 text-center">行权价</th>
              <th className="table-head px-2 py-2.5 text-left sm:px-3">认沽</th>
              <th className="table-head px-2 py-2.5 text-left sm:px-3">涨跌幅</th>
              <th className="table-head hidden px-3 py-2.5 text-left sm:table-cell">持仓</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {(data?.rows || []).map((r: any) => {
              const callItm = spot != null && r.strike < spot;
              const putItm = spot != null && r.strike > spot;
              const isAtm = r.strike === atm;
              return (
                <tr key={r.strike} className={isAtm ? "outline outline-1 -outline-offset-1 outline-amber" : ""}>
                  <td className={`num hidden px-3 py-2 text-[12px] text-ink-muted sm:table-cell ${callItm ? "bg-up-soft/40" : ""}`}>{fmtBig(r.call?.open_interest)}</td>
                  <td className={`num px-2 py-2 sm:px-3 text-[12px] ${tone(r.call?.pct)} ${callItm ? "bg-up-soft/40" : ""}`}>{fmtPct(r.call?.pct)}</td>
                  <td className={`num px-2 py-2 sm:px-3 font-medium text-ink ${callItm ? "bg-up-soft/40" : ""}`}>{fmtPrice(r.call?.price, "CON_OP_")}</td>
                  <td className="num bg-sunken/60 px-2 py-2 text-center sm:px-3 font-medium text-ink">{r.strike.toFixed(3)}</td>
                  <td className={`num px-2 py-2 sm:px-3 text-left font-medium text-ink ${putItm ? "bg-down-soft/40" : ""}`}>{fmtPrice(r.put?.price, "CON_OP_")}</td>
                  <td className={`num px-2 py-2 sm:px-3 text-left text-[12px] ${tone(r.put?.pct)} ${putItm ? "bg-down-soft/40" : ""}`}>{fmtPct(r.put?.pct)}</td>
                  <td className={`num hidden px-3 py-2 text-left text-[12px] text-ink-muted sm:table-cell ${putItm ? "bg-down-soft/40" : ""}`}>{fmtBig(r.put?.open_interest)}</td>
                </tr>
              );
            })}
            {!data && !error && (
              <tr>
                <td colSpan={7} className="px-5 py-10 text-center text-[12px] text-ink-muted">加载中…</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <p className="text-[11px] text-ink-muted">浅色底为实值合约，黄框为最接近平值的行权价。</p>
    </div>
  );
}
