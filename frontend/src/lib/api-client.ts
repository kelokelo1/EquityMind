export interface PaperEquityCurve {
  benchmark: string;
  benchmark_name: string;
  benchmarks: { symbol: string; name: string }[];
  dates: string[];
  portfolio_pct: number[];
  benchmark_pct: number[];
  excess_pct: number;
}

export interface DiscoverStockItem extends StockSearchItem {
  price?: number | null;
  pct?: number | null;
  amount?: number | null;
  turnover?: number | null;
  pe?: number | null;
  mktcap?: number | null;
}

export interface RedFlagItem {
  rule_name: string;
  level: "red" | "yellow" | "green";
  message: string;
  triggered_value?: number | null;
  threshold?: number | null;
}



export interface EmailConfig {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  use_ssl: boolean;
  smtp_user: string;
  smtp_password: string;
  to_email: string;
}


export interface PaperPosition {
  stock_code: string;
  stock_name: string;
  quantity: number;
  avg_cost: number;
  current_price: number;
  market_value: number;
  unrealized_pnl: number;
  unrealized_pnl_pct: number;
  take_profit_price?: number | null;
  stop_loss_price?: number | null;
}

export interface PaperTradeItem {
  id: string;
  stock_code: string;
  stock_name: string;
  side: "buy" | "sell";
  price: number;
  quantity: number;
  amount: number;
  trade_date: string;
  note?: string | null;
  created_at: string;
  realized_pnl?: number | null;
}

export interface PaperSummary {
  initial_capital: number;
  cash: number;
  market_value: number;
  total_equity: number;
  total_pnl: number;
  total_pnl_pct: number;
  realized_pnl: number;
  unrealized_pnl: number;
  trade_count: number;
  positions: PaperPosition[];
  trades: PaperTradeItem[];
}

/** 类型安全的后端 API 客户端：统一处理 Base URL、JSON 序列化与错误抛出。 */

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";
const TOKEN_KEY = "equitymind_token";

export function getAuthToken(): string {
  if (typeof window === "undefined") return "";
  return window.localStorage.getItem(TOKEN_KEY) || "";
}

export function setAuthToken(token: string) {
  if (typeof window !== "undefined") window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearAuthToken() {
  if (typeof window !== "undefined") window.localStorage.removeItem(TOKEN_KEY);
}

function appendToken(url: string): string {
  const token = getAuthToken();
  if (!token) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const isFormData = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const token = getAuthToken();
  const headers: Record<string, string> = isFormData
    ? { ...(init?.headers as Record<string, string> | undefined) }
    : { "Content-Type": "application/json", ...(init?.headers as Record<string, string> | undefined) };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE_URL}/api/v1${path}`, {
    ...init,
    headers,
  });
  if (res.status === 401 && typeof window !== "undefined" && !path.startsWith("/auth/")) {
    clearAuthToken();
    if (!window.location.pathname.startsWith("/login")) {
      window.location.href = "/login";
    }
    throw new Error("未登录或会话已过期");
  }
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API 请求失败 [${res.status}] ${path}: ${text}`);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export interface Stock {
  code: string;
  name: string;
  market: string;
  industry?: string | null;
  sector?: string | null;
  currency: string;
  last_synced_at?: string | null;
}

export interface WatchlistGroup {
  id: string;
  name: string;
  sort_order: number;
  created_at: string;
}

export interface WatchlistItem {
  id: string;
  group_id: string;
  stock_code: string;
  tags?: string[] | null;
  notes?: string | null;
  added_at: string;
  stock?: Stock | null;
}

export interface StockSearchItem {
  code: string;
  name: string;
  market: string;
}

export interface KLineRow {
  date: string;
  open: number;
  close: number;
  high: number;
  low: number;
  volume: number;
  amount: number;
  pct: number;
  turnover: number;
}

export interface KLineResponse {
  code: string;
  period: "daily" | "weekly" | "monthly";
  source: string;
  rows: KLineRow[];
}

export interface QuoteSummary {
  code: string;
  price: number | null;
  change: number | null;
  pct: number | null;
  high?: number;
  low?: number;
  volume?: number;
  amount?: number;
  turnover?: number;
  date: string | null;
  spark: number[];
  high_52w?: number;
  low_52w?: number;
}

export interface DocumentItem {
  id: string;
  stock_code: string;
  title: string;
  doc_type: string;
  report_year?: number | null;
  report_period?: string | null;
  page_count?: number | null;
  parse_status: string;
  parse_error?: string | null;
  created_at: string;
}

export const api = {
  auth: {
    status: () => request<{ auth_enabled: boolean }>("/auth/status"),
    login: (password: string) =>
      request<{ token: string; auth_enabled: boolean }>("/auth/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      }),
  },
  quotes: {
    board: (tab: string) => request<{ tab: string; items: any[] }>(`/quotes/board?tab=${tab}`),
    search: (q: string) => request<any[]>(`/quotes/search?q=${encodeURIComponent(q)}`),
    add: (tab: string, symbol: string) =>
      request<{ ok: boolean }>(`/quotes/board/items`, { method: "POST", body: JSON.stringify({ tab, symbol }) }),
    remove: (tab: string, symbol: string) =>
      request<{ ok: boolean }>(`/quotes/board/items?tab=${tab}&symbol=${encodeURIComponent(symbol)}`, { method: "DELETE" }),
    reset: (tab: string) => request<{ ok: boolean }>(`/quotes/board/reset?tab=${tab}`, { method: "POST" }),
    optionsMeta: () => request<{ underlyings: any[]; months: string[] }>(`/quotes/options/meta`),
    optionsChain: (underlying: string, month: string) =>
      request<any>(`/quotes/options/chain?underlying=${underlying}&month=${month}`),
  },
  market: {
    discover: (board = "amount", page = 1, limit = 15) =>
      request<DiscoverStockItem[]>(`/market/discover?board=${encodeURIComponent(board)}&page=${page}&limit=${limit}`),
    search: (q: string, limit = 10) =>
      request<StockSearchItem[]>(`/market/search?q=${encodeURIComponent(q)}&limit=${limit}`),
    kline: (code: string, period: "daily" | "weekly" | "monthly" = "daily") =>
      request<KLineResponse>(`/market/${encodeURIComponent(code)}/kline?period=${period}`),
    quotes: (codes: string[]) =>
      codes.length === 0
        ? Promise.resolve([] as QuoteSummary[])
        : request<QuoteSummary[]>(`/market/quotes?codes=${encodeURIComponent(codes.join(","))}`),
    materials: (code: string) =>
      request<{ code: string; filings: any[]; broker_reports: any[] }>(
        `/market/${encodeURIComponent(code)}/materials`
      ),
    pdfProxyUrl: (url: string, download = false, filename = "report.pdf") =>
      appendToken(
        `${API_BASE_URL}/api/v1/market/pdf-proxy?url=${encodeURIComponent(url)}&download=${
          download ? "true" : "false"
        }&filename=${encodeURIComponent(filename)}`
      ),
  },
  watchlist: {
    listGroups: () => request<WatchlistGroup[]>("/watchlist/groups"),
    createGroup: (name: string) =>
      request<WatchlistGroup>("/watchlist/groups", { method: "POST", body: JSON.stringify({ name }) }),
    listItems: (groupId?: string) =>
      request<WatchlistItem[]>(`/watchlist/items${groupId ? `?group_id=${groupId}` : ""}`),
    addItem: (payload: { group_id: string; stock_code: string; name?: string; tags?: string[]; notes?: string }) =>
      request<WatchlistItem>("/watchlist/items", { method: "POST", body: JSON.stringify(payload) }),
    removeItem: (itemId: string) => request<any>(`/watchlist/items/${itemId}`, { method: "DELETE" }),
  },
  financials: {
    overview: (code: string) => request<any>(`/financials/${encodeURIComponent(code)}/overview`),
    statements: (code: string, statementType?: string) =>
      request<any[]>(
        `/financials/${encodeURIComponent(code)}/statements${statementType ? `?statement_type=${statementType}` : ""}`
      ),
    metrics: (code: string) => request<any[]>(`/financials/${encodeURIComponent(code)}/metrics`),
    valuation: (code: string) => request<any[]>(`/financials/${encodeURIComponent(code)}/valuation`),
    redFlags: (code: string) => request<RedFlagItem[]>(`/financials/${encodeURIComponent(code)}/red-flags`),
    triggerSync: (code: string, years = 10) =>
      request<any>(`/financials/${encodeURIComponent(code)}/sync?years=${years}`, { method: "POST" }),
  },
  documents: {
    list: (stockCode?: string) =>
      request<DocumentItem[]>(`/documents/${stockCode ? `?stock_code=${encodeURIComponent(stockCode)}` : ""}`),
    get: (id: string) => request<any>(`/documents/${id}`),
    fileUrl: (id: string) => appendToken(`${API_BASE_URL}/api/v1/documents/${id}/file`),
    importUrl: (payload: {
      stock_code: string;
      title: string;
      doc_type: string;
      pdf_url: string;
      report_year?: number;
    }) =>
      request<{ document_id: string; duplicated: boolean; parse_status: string }>("/documents/import-url", {
        method: "POST",
        body: JSON.stringify(payload),
      }),
    upload: (params: {
      stock_code: string;
      doc_type: string;
      title: string;
      report_year?: number;
      report_period?: string;
      file: File;
    }) => {
      const qs = new URLSearchParams({
        stock_code: params.stock_code,
        doc_type: params.doc_type,
        title: params.title,
      });
      if (params.report_year) qs.set("report_year", String(params.report_year));
      if (params.report_period) qs.set("report_period", params.report_period);
      const fd = new FormData();
      fd.append("file", params.file);
      return request<{ document_id: string; duplicated: boolean; parse_status: string }>(
        `/documents/upload?${qs.toString()}`,
        { method: "POST", body: fd }
      );
    },
  },
  chat: {
    listSessions: (documentId?: string) =>
      request<any[]>(`/chat/sessions${documentId ? `?document_id=${encodeURIComponent(documentId)}` : ""}`),
    createSession: (payload: { title?: string; scope_stock_codes?: string[]; scope_document_ids?: string[] }) =>
      request<any>("/chat/sessions", { method: "POST", body: JSON.stringify(payload) }),
    deleteSession: (sessionId: string) => request<any>(`/chat/sessions/${sessionId}`, { method: "DELETE" }),
    messages: (sessionId: string) => request<any[]>(`/chat/sessions/${sessionId}/messages`),
  },
  research: {
    create: (payload: { stock_code: string; title: string; perspective: string; document_ids?: string[] }) =>
      request<any>("/research/", { method: "POST", body: JSON.stringify(payload) }),
    get: (id: string) => request<any>(`/research/${id}`),
    list: (stockCode?: string) =>
      request<any[]>(`/research/${stockCode ? `?stock_code=${encodeURIComponent(stockCode)}` : ""}`),
    approve: (payload: { report_id: string; outline?: any; feedback?: string }) =>
      request<any>("/research/approve", { method: "POST", body: JSON.stringify(payload) }),
    delete: (id: string) => request<any>(`/research/${id}`, { method: "DELETE" }),
    brief: (stockCode: string) =>
      request<any>("/research/brief", { method: "POST", body: JSON.stringify({ stock_code: stockCode }) }),
    exportMdUrl: (id: string) => appendToken(`${API_BASE_URL}/api/v1/research/${id}/export.md`),
    exportPdfUrl: (id: string) => appendToken(`${API_BASE_URL}/api/v1/research/${id}/export.pdf`),
  },
  alerts: {
    listRules: (stockCode?: string) =>
      request<any[]>(`/alerts/rules${stockCode ? `?stock_code=${encodeURIComponent(stockCode)}` : ""}`),
    createRule: (payload: {
      stock_code: string;
      rule_type: string;
      threshold_json?: any;
      channel?: string;
      webhook_url?: string;
    }) => request<any>("/alerts/rules", { method: "POST", body: JSON.stringify(payload) }),
    toggleRule: (id: string, is_enabled: boolean) =>
      request<any>(`/alerts/rules/${id}`, { method: "PATCH", body: JSON.stringify({ is_enabled }) }),
    deleteRule: (id: string) => request<any>(`/alerts/rules/${id}`, { method: "DELETE" }),
    checkNow: (stockCode?: string) =>
      request<{ triggered_count: number }>(
        `/alerts/check${stockCode ? `?stock_code=${encodeURIComponent(stockCode)}` : ""}`,
        { method: "POST" }
      ),
    tracking: (stockCode: string) => request<any[]>(`/alerts/tracking?stock_code=${encodeURIComponent(stockCode)}`),
    trackMetrics: () => request<{ key: string; label: string; is_pct: boolean }[]>("/alerts/track-metrics"),
    getEmailConfig: () => request<EmailConfig>("/alerts/email-config"),
    saveEmailConfig: (payload: EmailConfig) =>
      request<EmailConfig>("/alerts/email-config", { method: "POST", body: JSON.stringify(payload) }),
    testEmail: () => request<{ ok: boolean }>("/alerts/email-test", { method: "POST" }),
    sendDailyDigest: () => request<{ sent: boolean; title?: string; body?: string; email_sent?: boolean; reason?: string }>("/alerts/daily-digest/send", { method: "POST" }),
    listNotifications: (unreadOnly = false, stockCode?: string) => {
      const qs = new URLSearchParams();
      if (unreadOnly) qs.set("unread_only", "true");
      if (stockCode) qs.set("stock_code", stockCode);
      const q = qs.toString();
      return request<any[]>(`/alerts/notifications${q ? `?${q}` : ""}`);
    },
    markRead: (id: string) => request<any>(`/alerts/notifications/${id}/read`, { method: "POST" }),
  },
  observability: {
    traces: (traceId?: string) =>
      request<any[]>(`/observability/traces${traceId ? `?trace_id=${traceId}` : ""}`),
    costSummary: (days = 7) => request<any[]>(`/observability/cost-summary?days=${days}`),
    jobs: (status?: string) => request<any[]>(`/observability/jobs${status ? `?status=${status}` : ""}`),
    retryJob: (jobId: string) => request<any>(`/observability/jobs/${jobId}/retry`, { method: "POST" }),
    evalRuns: () => request<any[]>("/observability/eval-runs"),
  },
  settings: {
    get: () => request<any>("/settings"),
    save: (patch: Record<string, any>) =>
      request<any>("/settings", { method: "PUT", body: JSON.stringify(patch) }),
    reset: () => request<any>("/settings/reset", { method: "POST" }),
  },
  paper: {
    summary: () => request<PaperSummary>("/paper/summary"),
    trades: (stockCode?: string) =>
      request<PaperTradeItem[]>(`/paper/trades${stockCode ? `?stock_code=${encodeURIComponent(stockCode)}` : ""}`),
    quote: (stockCode: string) =>
      request<{ stock_code: string; stock_name: string; price: number | null }>(
        `/paper/quote?stock_code=${encodeURIComponent(stockCode)}`
      ),
    updateConfig: (initial_capital: number) =>
      request<PaperSummary>("/paper/config", { method: "POST", body: JSON.stringify({ initial_capital }) }),
    reset: (initial_capital?: number) =>
      request<PaperSummary>("/paper/reset", {
        method: "POST",
        body: JSON.stringify(initial_capital ? { initial_capital } : {}),
      }),
    setStopAlert: (payload: {
      stock_code: string;
      stock_name?: string;
      take_profit_price?: number | null;
      stop_loss_price?: number | null;
    }) => request<PaperSummary>("/paper/stop-alert", { method: "POST", body: JSON.stringify(payload) }),
    equityCurve: (benchmark = "sh000300", days = 30) =>
      request<PaperEquityCurve>(`/paper/equity-curve?benchmark=${encodeURIComponent(benchmark)}&days=${days}`),
    trade: (payload: {
      stock_code: string;
      stock_name?: string;
      side: "buy" | "sell";
      quantity: number;
      price?: number;
      trade_date?: string;
      note?: string;
    }) => request<PaperSummary>("/paper/trade", { method: "POST", body: JSON.stringify(payload) }),
  },
};
