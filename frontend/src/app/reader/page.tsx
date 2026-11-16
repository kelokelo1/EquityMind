"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Document, Page, pdfjs } from "react-pdf";
import { api, DocumentItem } from "@/lib/api-client";
import { useSettings } from "@/lib/settings";
import MarkdownView, { fitChart } from "@/components/MarkdownView";
import "react-pdf/dist/Page/TextLayer.css";
import { parseSSEStream, postSSE } from "@/lib/sse-client";
import EChartsPanel from "@/components/EChartsPanel";
import MaterialsModal from "@/components/MaterialsModal";
import {
  FileText,
  Upload,
  FolderOpen,
  FolderDown,
  ChevronLeft,
  ChevronRight,
  ZoomIn,
  ZoomOut,
  Send,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  MessageSquare,
  Library,
  Sparkles,
  ListChecks,
  MessageSquareQuote,
  RefreshCw,
  X,
  History,
  Plus,
  Trash2,
} from "lucide-react";

// pdfjs-dist v4 使用 .mjs worker（仅在浏览器端初始化）
if (typeof window !== "undefined") {
  // worker 随前端一起部署（构建时从 node_modules 复制到 public），不依赖 unpkg 外网 CDN
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
}

export const dynamic = "force-dynamic";

interface ChatMsg {
  role: "user" | "assistant";
  content: string;
  citations?: any[];
  charts?: any[];
}

const CHAT_FONT = { sm: "text-[12px]", md: "text-[13px]", lg: "text-[15px]" } as const;

const STATUS_STYLE: Record<string, { label: string; cls: string }> = {
  indexed: { label: "已索引", cls: "bg-down-soft text-down" },
  parsing: { label: "解析中", cls: "bg-amber-soft text-amber" },
  pending: { label: "排队中", cls: "bg-sunken text-ink-muted" },
  failed: { label: "失败", cls: "bg-up-soft text-up" },
};

const QUICK_PROMPTS = [
  "这份报告的核心业绩亮点和增速驱动是什么？",
  "主要风险因素与潜在财务隐患有哪些？",
  "毛利率与研发费用率的变化趋势如何？",
];

function ReaderInner() {
  const searchParams = useSearchParams();
  const initialDocId = searchParams.get("docId");
  const initialPage = Number(searchParams.get("page") || "1") || 1;

  // 文档库状态
  const [docs, setDocs] = useState<DocumentItem[]>([]);
  const [docsLoading, setDocsLoading] = useState(true);
  const [docSearch, setDocSearch] = useState("");
  const [drawerOpen, setDrawerOpen] = useState(true);
  // 电脑端：AI 问答栏可收起；手机端：文档库 / 阅读 / 问答 三个面板切换显示
  const [chatOpen, setChatOpen] = useState(true);
  const [mobilePane, setMobilePane] = useState<"docs" | "pdf" | "chat">("pdf");
  // PDF 自适应宽度：记录阅读区可用宽度，缩放按钮在「适应宽度」的基础上放大缩小
  const viewerRef = useRef<HTMLDivElement | null>(null);
  const [viewerWidth, setViewerWidth] = useState(0);
  const [viewerHeight, setViewerHeight] = useState(0);
  const pageRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const [jumpReq, setJumpReq] = useState<{ page: number; smooth: boolean; n: number } | null>(null);
  const [highlightPage, setHighlightPage] = useState<number | null>(null);
  const [pageInput, setPageInput] = useState<string | null>(null);
  const [settings, , settingsLoaded] = useSettings();

  // 划线提问：在 PDF 文字层选中文字后弹出的工具条，以及附在输入框上的引用
  const [sel, setSel] = useState<{ text: string; page: number; x: number; top: number; bottom: number } | null>(null);
  const [quote, setQuote] = useState<{ text: string; page: number } | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  function readSelection() {
    const s = window.getSelection();
    const root = viewerRef.current;
    if (!s || s.isCollapsed || !root || s.rangeCount === 0) return setSel(null);
    const range = s.getRangeAt(0);
    const node = range.commonAncestorContainer;
    const el = (node.nodeType === 1 ? node : node.parentElement) as HTMLElement | null;
    if (!el || !root.contains(el)) return setSel(null);
    const pageEl = el.closest("[data-page]") as HTMLElement | null;
    const text = s.toString().replace(/\s+/g, " ").trim();
    if (!pageEl || text.length < 2) return setSel(null);
    const r = range.getBoundingClientRect();
    setSel({ text: text.slice(0, 1500), page: Number(pageEl.dataset.page), x: r.left + r.width / 2, top: r.top, bottom: r.bottom });
  }

  useEffect(() => {
    let t: any;
    const onChange = () => {
      clearTimeout(t);
      t = setTimeout(readSelection, 180);
    };
    document.addEventListener("selectionchange", onChange);
    return () => {
      clearTimeout(t);
      document.removeEventListener("selectionchange", onChange);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function openChatPane() {
    setChatOpen(true);
    setMobilePane("chat");
  }

  function quoteBlock(q: { text: string; page: number }) {
    return `> 第 ${q.page} 页原文：${q.text}`;
  }

  function askAboutSelection(kind: "explain" | "summary" | "followup") {
    if (!sel) return;
    const q = { text: sel.text, page: sel.page };
    window.getSelection()?.removeAllRanges();
    setSel(null);
    openChatPane();
    if (kind === "followup") {
      setQuote(q);
      setTimeout(() => inputRef.current?.focus(), 80);
      return;
    }
    const ask =
      kind === "explain"
        ? "请结合本篇报告上下文解释这段话：它在说什么、涉及的关键数字或术语是什么意思、对公司基本面意味着什么。"
        : "请用三到五条要点总结这段话，标出关键数字。";
    handleAsk(`${quoteBlock(q)}\n\n${ask}`);
  }

  function goToPage(p: number, smooth = true) {
    setCurrentPage(p);
    setJumpReq({ page: p, smooth, n: Date.now() });
  }
  const [activeDoc, setActiveDoc] = useState<DocumentItem | null>(null);
  const [localFileName, setLocalFileName] = useState<string | null>(null);
  const [documentUrl, setDocumentUrl] = useState<string | null>(null);

  // PDF 阅读状态
  const [numPages, setNumPages] = useState(0);
  const [currentPage, setCurrentPage] = useState(initialPage);
  const [scale, setScale] = useState(1.0);
  const [pageDim, setPageDim] = useState<{ width: number; height: number } | null>(null);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [highlightBbox, setHighlightBbox] = useState<any | null>(null);

  // 上传与在线拉取弹窗状态
  const [uploadOpen, setUploadOpen] = useState(false);
  const [materialsOpen, setMaterialsOpen] = useState(false);
  const [upCode, setUpCode] = useState("600519.SH");
  const [upTitle, setUpTitle] = useState("");
  const [upType, setUpType] = useState("annual_report");
  const [upYear, setUpYear] = useState(String(new Date().getFullYear() - 1));
  const [upFile, setUpFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadErr, setUploadErr] = useState<string | null>(null);

  // 对话与历史会话状态
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [messages, setMessages] = useState<ChatMsg[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [sessions, setSessions] = useState<any[]>([]);
  const [historyScope, setHistoryScope] = useState<"doc" | "all">("doc");
  const [historyOpen, setHistoryOpen] = useState(false);
  const streamingRef = useRef<ChatMsg | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  async function loadDocSessions(docId?: string, scope: "doc" | "all" = historyScope, autoSelect = true) {
    try {
      const list = await api.chat.listSessions(scope === "doc" ? docId : undefined);
      setSessions(list);
      if (autoSelect) {
        if (list.length > 0) {
          const latest = list[0];
          setSessionId(latest.id);
          const msgs = await api.chat.messages(latest.id);
          setMessages(msgs);
        } else {
          setSessionId(null);
          setMessages([]);
        }
      }
    } catch {
      setSessions([]);
    }
  }

  async function switchSession(sessionObj: any) {
    setSessionId(sessionObj.id);
    setHistoryOpen(false);
    // 若该历史会话绑定了其他文档，自动切换左侧 PDF
    const boundDocId = sessionObj.scope_document_ids?.[0];
    if (boundDocId && boundDocId !== activeDoc?.id) {
      const targetDoc = docs.find((d) => d.id === boundDocId);
      if (targetDoc) {
        setActiveDoc(targetDoc);
        setLocalFileName(null);
        setDocumentUrl(api.documents.fileUrl(targetDoc.id));
        goToPage(1, false);
        setNumPages(targetDoc.page_count || 0);
        setHighlightBbox(null);
      }
    }
    try {
      setMessages(await api.chat.messages(sessionObj.id));
    } catch {
      setMessages([]);
    }
  }

  async function startNewSession() {
    setSessionId(null);
    setMessages([]);
    setHistoryOpen(false);
  }

  async function handleDeleteSession(sid: string) {
    await api.chat.deleteSession(sid);
    const next = sessions.filter((s) => s.id !== sid);
    setSessions(next);
    if (sessionId === sid) {
      if (next.length > 0) await switchSession(next[0]);
      else startNewSession();
    }
  }

  async function loadDocuments(selectId?: string | null) {
    setDocsLoading(true);
    try {
      const list = await api.documents.list();
      setDocs(list);
      const target =
        (selectId && list.find((d) => d.id === selectId)) ||
        (activeDoc && list.find((d) => d.id === activeDoc.id)) ||
        list.find((d) => d.parse_status === "indexed") ||
        list[0] ||
        null;
      if (target && !localFileName) {
        const targetPage = selectId && target.id === selectId ? initialPage : 1;
        selectServerDoc(target, true, targetPage);
      }
    } catch {
      setDocs([]);
    } finally {
      setDocsLoading(false);
    }
  }

  useEffect(() => {
    loadDocuments(initialDocId);
  }, [initialDocId, initialPage]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // 屏幕不够宽时默认收起文档库，三栏不再互相挤压
  useEffect(() => {
    if (!settingsLoaded) return;
    const mode = settings.docLibraryDefault;
    setDrawerOpen(mode === "open" ? true : mode === "closed" ? false : window.innerWidth >= 1536);
    setChatOpen(settings.chatPanelDefault !== "closed");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settingsLoaded]);

  useEffect(() => {
    const el = viewerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => {
      const r = entries[0].target as HTMLElement;
      setViewerWidth(r.clientWidth);
      setViewerHeight(r.clientHeight);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  function selectServerDoc(doc: DocumentItem, loadHistory = true, targetPage = 1) {
    setActiveDoc(doc);
    setMobilePane("pdf");
    setLocalFileName(null);
    setDocumentUrl(api.documents.fileUrl(doc.id));
    goToPage(targetPage, false);
    setNumPages(doc.page_count || 0);
    setPdfError(null);
    setHighlightBbox(null);
    if (loadHistory) {
      loadDocSessions(doc.id);
    }
  }

  function openLocalFile(file: File) {
    setActiveDoc(null);
    setMobilePane("pdf");
    setLocalFileName(file.name);
    setDocumentUrl(URL.createObjectURL(file));
    goToPage(1, false);
    setNumPages(0);
    setPdfError(null);
    setHighlightBbox(null);
  }

  async function handleUploadSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!upFile || !upCode.trim() || !upTitle.trim()) return;
    setUploading(true);
    setUploadErr(null);
    try {
      const res = await api.documents.upload({
        stock_code: upCode.trim().toUpperCase(),
        doc_type: upType,
        title: upTitle.trim(),
        report_year: upYear ? Number(upYear) : undefined,
        file: upFile,
      });
      setUploadOpen(false);
      setUpFile(null);
      setUpTitle("");
      await loadDocuments(res.document_id);
    } catch (err: any) {
      setUploadErr(err?.message || "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function ensureSession(firstQuestion?: string) {
    if (sessionId) return sessionId;
    const titlePrefix = firstQuestion ? firstQuestion.slice(0, 22) : activeDoc?.title || "财报精读";
    const session = await api.chat.createSession({
      title: titlePrefix,
      scope_stock_codes: activeDoc ? [activeDoc.stock_code] : undefined,
      scope_document_ids: activeDoc ? [activeDoc.id] : undefined,
    });
    setSessionId(session.id);
    setSessions((prev) => [session, ...prev]);
    return session.id as string;
  }

  async function handleAsk(customText?: string) {
    let q = (customText ?? question).trim();
    if (!q || asking) return;
    if (customText === undefined && quote) {
      q = `${quoteBlock(quote)}\n\n${q}`;
      setQuote(null);
    }
    setAsking(true);
    try {
      const sid = await ensureSession(q);
      const userMsg: ChatMsg = { role: "user", content: q };
      const assistantMsg: ChatMsg = { role: "assistant", content: "" };
      streamingRef.current = assistantMsg;
      setMessages((prev) => [...prev, userMsg, assistantMsg]);
      if (!customText) setQuestion("");

      const res = await postSSE(`${process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"}/api/v1/chat/turn`, {
        session_id: sid,
        question: q,
      });
      for await (const evt of parseSSEStream(res)) {
        if (evt.event === "token") {
          streamingRef.current!.content += evt.data.content || "";
          setMessages((prev) => [...prev.slice(0, -1), { ...streamingRef.current! }]);
        } else if (evt.event === "citation") {
          streamingRef.current!.citations = evt.data.citations;
          setMessages((prev) => [...prev.slice(0, -1), { ...streamingRef.current! }]);
        } else if (evt.event === "chart") {
          streamingRef.current!.charts = [...(streamingRef.current!.charts || []), evt.data.echarts_option];
          setMessages((prev) => [...prev.slice(0, -1), { ...streamingRef.current! }]);
        }
      }
    } catch (err: any) {
      setMessages((prev) => [
        ...prev.slice(0, -1),
        { role: "assistant", content: `问答请求失败：${err?.message || "请检查后端与模型配置"}` },
      ]);
    } finally {
      setAsking(false);
    }
  }

  function jumpToCitation(citation: any) {
    setMobilePane("pdf");
    setHighlightBbox(citation.bbox?.[0] || citation.bbox || null);
    setHighlightPage(citation.page || null);
    if (citation.page) goToPage(citation.page);
  }

  const filteredDocs = useMemo(() => {
    const kw = docSearch.trim().toLowerCase();
    if (!kw) return docs;
    return docs.filter(
      (d) => d.title.toLowerCase().includes(kw) || d.stock_code.toLowerCase().includes(kw)
    );
  }, [docs, docSearch]);

  // 适应宽度的基础缩放 × 用户缩放；高亮框坐标同样按它换算
  const fitByWidth = pageDim && viewerWidth > 0 ? (viewerWidth - (viewerWidth < 640 ? 16 : 40)) / pageDim.width : 1;
  const fitByPage =
    pageDim && viewerWidth > 0 && viewerHeight > 0
      ? Math.min(fitByWidth, (viewerHeight - (viewerWidth < 640 ? 16 : 32)) / pageDim.height)
      : fitByWidth;
  const fitMode = settings.pdfFit === "auto" ? (settings.readerMode === "swipe" ? "page" : "width") : settings.pdfFit;
  const fitScale = Math.min(1.6, Math.max(0.3, fitMode === "page" ? fitByPage : fitByWidth));
  const renderScale = fitScale * scale;

  const isSwipe = settings.readerMode === "swipe";

  // 引用高亮框：统一处理 MinerU（norm_1000 归一化坐标）与 Docling（pdf_bottom_left 左下角原点）
  function highlightStyle(highlightBbox: any): React.CSSProperties {
                // 统一处理 MinerU（norm_1000 归一化坐标）与 Docling（pdf_bottom_left 左下角原点）
                const pw = pageDim?.width || highlightBbox.page_width || 595;
                const ph = pageDim?.height || highlightBbox.page_height || 842;
                let left = (highlightBbox.x0 || 0) * renderScale;
                let top = (highlightBbox.y0 || 0) * renderScale;
                let width = Math.abs((highlightBbox.x1 || 0) - (highlightBbox.x0 || 0)) * renderScale;
                let height = Math.abs((highlightBbox.y1 || 0) - (highlightBbox.y0 || 0)) * renderScale;

                const isNorm1000 =
                  highlightBbox.coord_system === "norm_1000" ||
                  (!highlightBbox.coord_system && !highlightBbox.page_width && (highlightBbox.x1 || 0) <= 1000 && (highlightBbox.y1 || 0) <= 1000);
                const isBottomLeft =
                  highlightBbox.coord_system === "pdf_bottom_left" ||
                  ((highlightBbox.y0 || 0) > (highlightBbox.y1 || 0));

                if (isNorm1000) {
                  left = ((highlightBbox.x0 || 0) / 1000) * pw * renderScale;
                  top = ((highlightBbox.y0 || 0) / 1000) * ph * renderScale;
                  width = (Math.abs((highlightBbox.x1 || 0) - (highlightBbox.x0 || 0)) / 1000) * pw * renderScale;
                  height = (Math.abs((highlightBbox.y1 || 0) - (highlightBbox.y0 || 0)) / 1000) * ph * renderScale;
                } else if (isBottomLeft) {
                  const srcW = highlightBbox.page_width || pw;
                  const srcH = highlightBbox.page_height || ph;
                  const sx = (pw / srcW) * renderScale;
                  const sy = (ph / srcH) * renderScale;
                  const yTop = Math.max(highlightBbox.y0 || 0, highlightBbox.y1 || 0);
                  const yBot = Math.min(highlightBbox.y0 || 0, highlightBbox.y1 || 0);
                  left = (highlightBbox.x0 || 0) * sx;
                  top = (srcH - yTop) * sy;
                  width = Math.abs((highlightBbox.x1 || 0) - (highlightBbox.x0 || 0)) * sx;
                  height = Math.abs(yTop - yBot) * sy;
                }

    return { left, top, width: Math.max(8, width), height: Math.max(8, height) };
  }

  // 根据滚动位置计算当前页（页面尺寸按第 1 页估算，财报基本都是统一版式）
  function handleViewerScroll() {
    if (sel) setSel(null);
    const el = viewerRef.current;
    if (!el || !numPages) return;
    let p = 1;
    if (isSwipe) {
      p = Math.round(el.scrollLeft / Math.max(1, el.clientWidth)) + 1;
    } else {
      const mid = el.scrollTop + el.clientHeight * 0.35;
      for (let i = 1; i <= numPages; i++) {
        const node = pageRefs.current[i];
        if (node && node.offsetTop <= mid) p = i;
      }
    }
    p = Math.min(numPages, Math.max(1, p));
    if (p !== currentPage) setCurrentPage(p);
  }

  function scrollToPage(p: number, smooth = true) {
    const el = viewerRef.current;
    if (!el) return;
    const behavior: ScrollBehavior = smooth ? "smooth" : "auto";
    if (isSwipe) {
      el.scrollTo({ left: (p - 1) * el.clientWidth, behavior });
    } else {
      const node = pageRefs.current[p];
      if (node) el.scrollTo({ top: node.offsetTop - 12, behavior });
    }
  }

  function handleViewerKey(e: React.KeyboardEvent) {
    if (!numPages) return;
    const next = ["ArrowRight", "PageDown"].includes(e.key) || (isSwipe && e.key === " ");
    const prev = ["ArrowLeft", "PageUp"].includes(e.key);
    if (!next && !prev) return;
    if (!isSwipe && (e.key === "ArrowLeft" || e.key === "ArrowRight") === false) return;
    e.preventDefault();
    const t = Math.min(numPages, Math.max(1, currentPage + (next ? 1 : -1)));
    goToPage(t);
  }

  // 有跳页请求时（打开文档、点击引用、输入页码、切换阅读方式），等页面布局好再滚过去
  useEffect(() => {
    if (!jumpReq || !pageDim || !numPages) return;
    const t = setTimeout(() => scrollToPage(Math.min(numPages, jumpReq.page), jumpReq.smooth), 60);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jumpReq, pageDim, numPages, isSwipe]);

  // 切换阅读方式或缩放后保持在当前页
  useEffect(() => {
    if (numPages) setJumpReq({ page: currentPage, smooth: false, n: Date.now() });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isSwipe, renderScale]);

  const paneTab = (key: "docs" | "pdf" | "chat", label: string, Icon: any) => (
    <button
      key={key}
      onClick={() => setMobilePane(key)}
      className={`seg-item flex flex-1 items-center justify-center gap-1 ${mobilePane === key ? "seg-item-active" : ""}`}
    >
      <Icon size={13} /> {label}
    </button>
  );

  const selToolbar = sel && (() => {
    const W = 248;
    const left = Math.min(Math.max(8, sel.x - W / 2), window.innerWidth - W - 8);
    const touch = window.matchMedia("(pointer: coarse)").matches;
    // 手机上系统自带的选择菜单在上方，工具条放到选区下方
    const placeBelow = touch || sel.top < 70;
    const top = placeBelow ? Math.min(sel.bottom + 10, window.innerHeight - 120) : sel.top - 46;
    const btn = "flex flex-1 items-center justify-center gap-1 rounded-lg px-2 py-1.5 text-[12px] font-medium text-white hover:bg-white/15";
    return (
      <div
        className="fixed z-50 flex items-center gap-0.5 rounded-xl bg-[#1E293B] p-1 shadow-lg animate-fade-in"
        style={{ left, top, width: W }}
        onMouseDown={(e) => e.preventDefault()}
      >
        <button className={btn} onClick={() => askAboutSelection("explain")}><Sparkles size={13} /> 解释</button>
        <button className={btn} onClick={() => askAboutSelection("summary")}><ListChecks size={13} /> 总结</button>
        <button className={btn} onClick={() => askAboutSelection("followup")}><MessageSquareQuote size={13} /> 追问</button>
      </div>
    );
  })();

  return (
    <div className="flex h-full flex-col overflow-hidden bg-canvas md:flex-row">
      {selToolbar}
      {/* 手机端面板切换 */}
      <div className="shrink-0 border-b border-line bg-surface p-2 md:hidden">
        <div className="seg flex w-full">
          {paneTab("docs", `文档库 (${docs.length})`, Library)}
          {paneTab("pdf", "阅读", FileText)}
          {paneTab("chat", "AI 问答", MessageSquare)}
        </div>
      </div>

      {/* 左栏：已上传 PDF 文档库 */}
      {(
        <aside
          className={`${mobilePane === "docs" ? "flex" : "hidden"} ${
            drawerOpen ? "md:flex" : "md:hidden"
          } min-h-0 w-full flex-1 shrink-0 flex-col border-r border-line bg-surface md:w-64 md:flex-none`}
        >
          <div className="flex items-center justify-between border-b border-line px-4 py-3.5">
            <div>
              <div className="text-[13px] font-semibold text-ink">已上传文档库</div>
              <div className="text-[11px] text-ink-muted">共 {docs.length} 份文档</div>
            </div>
            <div className="flex items-center gap-1">
              <button
                onClick={() => loadDocuments(activeDoc?.id)}
                className="btn-ghost h-7 w-7 p-0"
                title="刷新文档列表"
              >
                <RefreshCw size={13} className={docsLoading ? "animate-spin text-rose-500" : ""} />
              </button>
              <button
                onClick={() => setDrawerOpen(false)}
                className="btn-ghost hidden h-7 w-7 p-0 md:inline-flex"
                title="收起文档库"
              >
                <PanelLeftClose size={14} />
              </button>
            </div>
          </div>

          <div className="space-y-2 border-b border-line p-3">
            <input
              value={docSearch}
              onChange={(e) => setDocSearch(e.target.value)}
              placeholder="筛选标题或代码..."
              className="input h-8 text-[12px]"
            />
            <div className="flex gap-1.5">
              <button
                onClick={() => setMaterialsOpen(true)}
                className="btn-primary h-8 flex-1 text-[12px]"
              >
                <FolderDown size={13} /> 在线拉取
              </button>
              <button
                onClick={() => setUploadOpen(true)}
                className="btn-soft h-8 px-2.5 text-[12px]"
                title="上传本地 PDF 入库"
              >
                <Upload size={13} /> 上传
              </button>
              <label className="btn-outline h-8 cursor-pointer px-2 text-[12px]" title="仅本地临时查看">
                <FolderOpen size={13} />
                <input
                  type="file"
                  accept="application/pdf"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) openLocalFile(f);
                  }}
                />
              </label>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-2 space-y-1">
            {docsLoading && (
              <div className="py-10 text-center text-[12px] text-ink-muted">正在加载文档...</div>
            )}
            {!docsLoading && filteredDocs.length === 0 && (
              <div className="px-3 py-10 text-center text-[12px] text-ink-muted">
                暂无匹配的已上传 PDF
              </div>
            )}
            {filteredDocs.map((doc) => {
              const selected = activeDoc?.id === doc.id;
              const st = STATUS_STYLE[doc.parse_status] || {
                label: doc.parse_status,
                cls: "bg-sunken text-ink-muted",
              };
              return (
                <button
                  key={doc.id}
                  onClick={() => selectServerDoc(doc)}
                  className={`w-full rounded-xl border px-3 py-2.5 text-left transition ${
                    selected
                      ? "border-rose-200 bg-rose-50/80"
                      : "border-transparent hover:bg-sunken/70"
                  }`}
                >
                  <div className="flex items-start gap-2">
                    <FileText
                      size={14}
                      className={`mt-0.5 shrink-0 ${selected ? "text-rose-500" : "text-ink-muted"}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="line-clamp-2 text-[12px] font-medium leading-snug text-ink">
                        {doc.title}
                      </div>
                      <div className="mt-1.5 flex items-center justify-between gap-1">
                        <span className="num text-[11px] text-ink-muted">{doc.stock_code}</span>
                        <span className={`chip px-1.5 py-0 text-[10px] ${st.cls}`}>{st.label}</span>
                      </div>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </aside>
      )}

      {/* 中栏：PDF 阅读器 */}
      <section
        className={`${mobilePane === "pdf" ? "flex" : "hidden"} min-h-0 min-w-0 flex-1 flex-col border-r border-line md:flex`}
      >
        {/* 阅读器顶栏 */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface px-3 py-2 md:px-4 md:py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            {!drawerOpen && (
              <button
                onClick={() => setDrawerOpen(true)}
                className="btn-outline hidden h-8 shrink-0 px-2.5 text-[12px] md:inline-flex"
              >
                <PanelLeftOpen size={14} /> 文档库 ({docs.length})
              </button>
            )}
            <div className="min-w-0">
              <div className="truncate text-[13px] font-semibold text-ink">
                {activeDoc?.title || localFileName || "未选择文档"}
              </div>
              {activeDoc && (
                <div className="text-[11px] text-ink-muted">
                  <span className="num">{activeDoc.stock_code}</span> ·{" "}
                  {STATUS_STYLE[activeDoc.parse_status]?.label || activeDoc.parse_status}
                </div>
              )}
            </div>
          </div>

          {/* 翻页与缩放控件 */}
          {documentUrl && (
            <div className="flex items-center gap-1.5">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const n = Number(pageInput);
                  if (n >= 1 && (!numPages || n <= numPages)) goToPage(n);
                  setPageInput(null);
                }}
                className="flex items-center rounded-lg border border-line bg-canvas px-2 py-0.5"
                title={isSwipe ? "左右滑动翻页，也可以输入页码跳转" : "上下滚动阅读，也可以输入页码跳转"}
              >
                <input
                  value={pageInput ?? String(currentPage)}
                  onFocus={(e) => { setPageInput(String(currentPage)); e.target.select(); }}
                  onChange={(e) => setPageInput(e.target.value.replace(/\D/g, ""))}
                  onBlur={() => setPageInput(null)}
                  inputMode="numeric"
                  className="num h-6 w-8 bg-transparent text-center text-[12px] text-ink outline-none"
                />
                <span className="num text-[12px] text-ink-muted">/ {numPages || "?"}</span>
              </form>

              <div className="flex items-center rounded-lg border border-line bg-canvas px-1 py-0.5">
                <button
                  onClick={() => setScale((s) => Math.max(0.6, Number((s - 0.15).toFixed(2))))}
                  className="btn-ghost h-6 w-6 p-0"
                  title="缩小"
                >
                  <ZoomOut size={13} />
                </button>
                <span className="num px-1.5 text-[11px] text-ink-soft">
                  {Math.round(scale * 100)}%
                </span>
                <button
                  onClick={() => setScale((s) => Math.min(2.0, Number((s + 0.15).toFixed(2))))}
                  className="btn-ghost h-6 w-6 p-0"
                  title="放大"
                >
                  <ZoomIn size={13} />
                </button>
              </div>
              {!chatOpen && (
                <button
                  onClick={() => setChatOpen(true)}
                  className="btn-soft hidden h-8 px-2.5 text-[12px] md:inline-flex"
                  title="展开 AI 研报问答"
                >
                  <PanelRightOpen size={14} /> AI 问答
                </button>
              )}
            </div>
          )}
        </div>

        {/* PDF 渲染画布：竖向连续滚动 / 横向滑动翻页（设置页切换） */}
        <div
          ref={viewerRef}
          tabIndex={0}
          onScroll={handleViewerScroll}
          onKeyDown={handleViewerKey}
          className={`relative flex-1 bg-sunken/70 outline-none ${
            !documentUrl || pdfError
              ? "overflow-auto p-2 md:p-5"
              : isSwipe
                ? "flex snap-x snap-mandatory overflow-x-auto overflow-y-hidden overscroll-x-contain"
                : "overflow-auto"
          }`}
          style={isSwipe ? { scrollbarWidth: "none" } : undefined}
        >
          {documentUrl ? (
            pdfError ? (
              <div className="card mx-auto max-w-md p-6 text-center">
                <div className="text-[13px] font-medium text-rose-600">PDF 加载失败</div>
                <p className="mt-1 text-[12px] text-ink-muted">{pdfError}</p>
              </div>
            ) : (
              <Document
                key={documentUrl}
                file={documentUrl}
                className={isSwipe ? "flex h-full" : "flex flex-col items-center gap-3 px-2 py-2 md:gap-4 md:px-5 md:py-5"}
                onLoadSuccess={async (d: any) => {
                  setNumPages(d.numPages);
                  setPdfError(null);
                  try {
                    const p1 = await d.getPage(1);
                    const vp = p1.getViewport({ scale: 1 });
                    setPageDim({ width: vp.width, height: vp.height });
                  } catch {}
                }}
                onLoadError={(err) => setPdfError(err?.message || "无法读取 PDF 文件")}
                loading={
                  <div className="w-full py-24 text-center text-[12px] text-ink-muted">正在加载 PDF 文档...</div>
                }
              >
                {pageDim &&
                  Array.from({ length: numPages }, (_, i) => i + 1).map((n) => {
                    const w = Math.round(pageDim.width * renderScale);
                    const h = Math.round(pageDim.height * renderScale);
                    // 只渲染当前页前后几页，长年报也不卡
                    const near = Math.abs(n - currentPage) <= (isSwipe ? 1 : 2);
                    const pageBox = (
                      <div
                        className="relative shrink-0 bg-white shadow-card"
                        style={{ width: w, height: h }}
                        data-page={n}
                      >
                        {near ? (
                          <Page
                            pageNumber={n}
                            scale={renderScale}
                            renderTextLayer
                            renderAnnotationLayer={false}
                            loading={<div style={{ width: w, height: h }} />}
                          />
                        ) : (
                          <div className="flex h-full items-center justify-center text-[12px] text-ink-faint">
                            第 {n} 页
                          </div>
                        )}
                        {highlightBbox && highlightPage === n && (
                          <div
                            className="pointer-events-none absolute animate-pulse rounded border-2 border-rose-500 bg-rose-400/20"
                            style={highlightStyle(highlightBbox)}
                          />
                        )}
                      </div>
                    );
                    return isSwipe ? (
                      <div
                        key={n}
                        className="flex h-full shrink-0 snap-center snap-always overflow-auto p-2 md:p-4"
                        style={{ width: viewerWidth || "100%" }}
                      >
                        <div className="m-auto">{pageBox}</div>
                      </div>
                    ) : (
                      <div key={n} ref={(el) => { pageRefs.current[n] = el; }}>{pageBox}</div>
                    );
                  })}
              </Document>
            )
          ) : (
            <div className="flex h-full flex-col items-center justify-center text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-rose-50 text-rose-500">
                <FileText size={22} />
              </div>
              <div className="mt-3 text-[14px] font-medium text-ink">从左侧选择已上传的 PDF 开始精读</div>
              <p className="mt-1 text-[12px] text-ink-muted">
                或直接上传新的年报、季报、券商研报到平台自动解析建索引
              </p>
              <div className="mt-4 flex items-center gap-2">
                <button onClick={() => setMaterialsOpen(true)} className="btn-primary">
                  <FolderDown size={14} /> 在线拉取财报/研报
                </button>
                <button onClick={() => setUploadOpen(true)} className="btn-outline">
                  <Upload size={14} /> 上传本地 PDF
                </button>
              </div>
            </div>
          )}
        </div>
      </section>

      {/* 右栏：AI 财报问答副驾驶 */}
      <section
        className={`${mobilePane === "chat" ? "flex" : "hidden"} ${
          chatOpen ? "md:flex" : "md:hidden"
        } relative min-h-0 w-full flex-1 shrink-0 flex-col bg-surface md:w-[340px] md:flex-none xl:w-[380px] 2xl:w-[420px]`}
      >
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <div className="flex items-center gap-2">
            <Sparkles size={15} className="text-rose-500" />
            <span className="text-[13px] font-semibold text-ink">AI 研报问答</span>
          </div>
          <div className="flex items-center gap-1">
            <button
              onClick={() => setHistoryOpen((v) => !v)}
              className={`btn-ghost h-7 px-2 text-[12px] ${historyOpen ? "bg-sunken text-ink" : ""}`}
              title="历史会话"
            >
              <History size={13} /> {sessions.length}
            </button>
            <button
              onClick={startNewSession}
              className="btn-soft h-7 px-2 text-[12px]"
              title="新建会话"
            >
              <Plus size={13} /> 新对话
            </button>
            <button
              onClick={() => setChatOpen(false)}
              className="btn-ghost hidden h-7 w-7 p-0 md:inline-flex"
              title="收起 AI 问答，给 PDF 更多空间"
            >
              <PanelRightClose size={14} />
            </button>
          </div>
        </div>

        {/* 历史会话下拉面板 */}
        {historyOpen && (
          <div className="border-b border-line bg-canvas/90 p-2.5 space-y-2">
            <div className="flex items-center justify-between">
              <div className="seg">
                <button
                  onClick={() => {
                    setHistoryScope("doc");
                    loadDocSessions(activeDoc?.id, "doc", false);
                  }}
                  className={`seg-item py-0.5 text-[11px] ${historyScope === "doc" ? "seg-item-active" : ""}`}
                >
                  当前文档
                </button>
                <button
                  onClick={() => {
                    setHistoryScope("all");
                    loadDocSessions(activeDoc?.id, "all", false);
                  }}
                  className={`seg-item py-0.5 text-[11px] ${historyScope === "all" ? "seg-item-active" : ""}`}
                >
                  全部会话
                </button>
              </div>
              <span className="num text-[11px] text-ink-muted">{sessions.length} 条</span>
            </div>
            <div className="max-h-56 overflow-y-auto space-y-1">
              {sessions.length === 0 ? (
                <div className="py-3 text-center text-[12px] text-ink-muted">暂无历史会话</div>
              ) : (
                sessions.map((s) => (
                  <div
                    key={s.id}
                    onClick={() => switchSession(s)}
                    className={`group flex cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-[12px] ${
                      sessionId === s.id ? "bg-rose-50 text-rose-600 font-medium" : "hover:bg-sunken text-ink"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="truncate">{s.title || "未命名会话"}</div>
                      {s.scope_stock_codes?.[0] && (
                        <div className="num text-[10px] text-ink-muted">{s.scope_stock_codes[0]}</div>
                      )}
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteSession(s.id);
                      }}
                      className="opacity-0 transition group-hover:opacity-100 hover:text-up"
                      title="删除会话"
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        <div className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.length === 0 && (
            <div className="space-y-4 pt-6">
              <div className="rounded-xl border border-line bg-canvas/70 p-4">
                <div className="text-[13px] font-medium text-ink">针对当前研报直接提问</div>
                <p className="mt-1 text-[12px] text-ink-muted">
                  回答会自动标注页码引用，点击引用徽章可联动左侧 PDF 自动翻页。
                </p>
              </div>
              <div className="space-y-1.5">
                <div className="eyebrow px-1">推荐提问</div>
                {QUICK_PROMPTS.map((p) => (
                  <button
                    key={p}
                    onClick={() => handleAsk(p)}
                    className="block w-full rounded-xl border border-line bg-surface px-3.5 py-2.5 text-left text-[12px] text-ink-soft transition hover:border-rose-200 hover:bg-rose-50/50 hover:text-ink"
                  >
                    {p}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((msg, idx) => (
            <div key={idx} className={`flex ${msg.role === "user" ? "justify-end" : "justify-start"}`}>
              <div
                className={`${msg.role === "user" ? "max-w-[88%]" : "w-full max-w-full"} min-w-0 rounded-2xl px-3.5 py-2.5 ${CHAT_FONT[settings.chatFontSize]} leading-relaxed ${
                  msg.role === "user"
                    ? "bg-rose-500 text-white"
                    : "border border-line bg-canvas text-ink"
                }`}
              >
                {msg.role === "user" ? (
                  (() => {
                    const m = msg.content.match(/^> 第 (\d+) 页原文：([\s\S]*?)\n\n([\s\S]*)$/);
                    if (!m) return <div className="whitespace-pre-wrap">{msg.content}</div>;
                    return (
                      <div>
                        <div className="mb-1.5 line-clamp-4 border-l-2 border-white/60 pl-2 text-[0.92em] text-white/85">
                          <span className="mr-1 rounded bg-white/20 px-1 text-[0.85em]">P{m[1]}</span>
                          {m[2]}
                        </div>
                        <div className="whitespace-pre-wrap">{m[3]}</div>
                      </div>
                    );
                  })()
                ) : msg.content ? (
                  <MarkdownView
                    content={msg.content}
                    onCite={(i) => {
                      const c = msg.citations?.find((x: any) => Number(x.index) === i);
                      if (c) jumpToCitation(c);
                    }}
                    citedIndexes={
                      msg.citations?.length ? new Set(msg.citations.map((x: any) => Number(x.index))) : undefined
                    }
                  />
                ) : (
                  <div className="text-ink-muted">
                    {asking && idx === messages.length - 1 ? "正在检索财报并思考..." : ""}
                  </div>
                )}
                {msg.citations && msg.citations.length > 0 && (
                  <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-line pt-2">
                    {msg.citations.map((c) => (
                      <button
                        key={c.index}
                        onClick={() => jumpToCitation(c)}
                        className="chip bg-rose-50 text-rose-600 hover:bg-rose-100"
                      >
                        [{c.index}] 第 {c.page} 页
                      </button>
                    ))}
                  </div>
                )}
                {msg.charts?.map((chart, cIdx) => (
                  <div key={cIdx} className="mt-3 rounded-xl bg-surface p-2 border border-line">
                    <EChartsPanel option={fitChart(chart)} height={240} />
                  </div>
                ))}
              </div>
            </div>
          ))}
          <div ref={chatEndRef} />
        </div>

        <div className="border-t border-line p-2.5 md:p-3.5">
          {quote && (
            <div className="mb-2 flex items-start gap-2 rounded-lg border border-rose-100 bg-rose-50/60 px-2.5 py-1.5 text-[12px] text-ink-soft">
              <span className="mt-px shrink-0 rounded bg-rose-100 px-1 text-[11px] font-medium text-rose-600">P{quote.page}</span>
              <span className="line-clamp-2 min-w-0 flex-1">{quote.text}</span>
              <button onClick={() => setQuote(null)} className="shrink-0 text-ink-muted hover:text-ink" title="移除引用">
                <X size={13} />
              </button>
            </div>
          )}
          <div className="flex items-center gap-2">
            <input
              ref={inputRef}
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleAsk()}
              placeholder={quote ? "针对引用的这段原文提问..." : "针对本篇财报提问，或在 PDF 里选中文字提问..."}
              className="input flex-1"
            />
            <button
              onClick={() => handleAsk()}
              disabled={asking || !question.trim()}
              className="btn-primary h-9 px-3.5"
            >
              <Send size={14} />
            </button>
          </div>
        </div>
      </section>

      {/* 在线拉取财报与券商研报弹窗 */}
      <MaterialsModal
        open={materialsOpen}
        onClose={() => setMaterialsOpen(false)}
        initialStockCode={activeDoc?.stock_code || ""}
        onImported={(docId) => {
          loadDocuments(docId);
        }}
      />

      {/* 上传 PDF 弹窗 */}
      {uploadOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4 backdrop-blur-[2px]"
          onClick={() => setUploadOpen(false)}
        >
          <form
            onSubmit={handleUploadSubmit}
            onClick={(e) => e.stopPropagation()}
            className="animate-pop-in w-full max-w-md max-h-[88dvh] overflow-y-auto rounded-2xl border border-line bg-surface p-4 shadow-float space-y-4 sm:p-6"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-[15px] font-semibold text-ink">上传财报 / 研报 PDF</h3>
                <p className="text-[12px] text-ink-muted">上传后立即可预览，后台自动解析建索引</p>
              </div>
              <button
                type="button"
                onClick={() => setUploadOpen(false)}
                className="btn-ghost h-7 w-7 p-0"
              >
                <X size={15} />
              </button>
            </div>

            <div className="space-y-3">
              <div>
                <label className="mb-1 block text-[12px] text-ink-soft">标的代码</label>
                <input
                  required
                  value={upCode}
                  onChange={(e) => setUpCode(e.target.value)}
                  placeholder="如 600519.SH"
                  className="input"
                />
              </div>
              <div>
                <label className="mb-1 block text-[12px] text-ink-soft">文档标题</label>
                <input
                  required
                  value={upTitle}
                  onChange={(e) => setUpTitle(e.target.value)}
                  placeholder="如 贵州茅台 2024 年年度报告"
                  className="input"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-[12px] text-ink-soft">文档类型</label>
                  <select value={upType} onChange={(e) => setUpType(e.target.value)} className="input">
                    <option value="annual_report">年度报告</option>
                    <option value="quarterly_report">季度/半年度报告</option>
                    <option value="broker_report">券商研报</option>
                    <option value="announcement">公司公告</option>
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[12px] text-ink-soft">报告年份</label>
                  <input
                    type="number"
                    value={upYear}
                    onChange={(e) => setUpYear(e.target.value)}
                    className="input num"
                  />
                </div>
              </div>
              <div>
                <label className="mb-1 block text-[12px] text-ink-soft">选择 PDF 文件</label>
                <input
                  required
                  type="file"
                  accept="application/pdf"
                  onChange={(e) => {
                    const f = e.target.files?.[0] || null;
                    setUpFile(f);
                    if (f && !upTitle) setUpTitle(f.name.replace(/\.pdf$/i, ""));
                  }}
                  className="block w-full rounded-lg border border-dashed border-line-strong bg-canvas px-3 py-3 text-[12px] text-ink-soft"
                />
              </div>
            </div>

            {uploadErr && <div className="text-[12px] text-up">{uploadErr}</div>}

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setUploadOpen(false)}
                className="btn-outline h-9 px-4"
              >
                取消
              </button>
              <button type="submit" disabled={uploading || !upFile} className="btn-primary h-9 px-4">
                {uploading ? "上传中..." : "上传并预览"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export default function ReaderPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center bg-canvas text-[12px] text-ink-muted">
          正在打开财报精读...
        </div>
      }
    >
      <ReaderInner />
    </Suspense>
  );
}
