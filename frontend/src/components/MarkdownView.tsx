"use client";

import { memo, useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import "katex/dist/katex.min.css";
import EChartsPanel from "@/components/EChartsPanel";

/**
 * AI 回答的 Markdown 渲染：标题、列表、表格（GFM）、代码、引用、链接、图片、公式（KaTeX），
 * 以及 ```echarts / ```chart 代码块（ECharts option JSON）直接渲染成图表。
 * 文中的 [1] [2] 引用标记渲染成可点击徽章，点击跳到对应 PDF 页。
 */
function tryParseChart(src: string): any | null {
  try {
    const obj = JSON.parse(src);
    return obj && typeof obj === "object" ? obj : null;
  } catch {
    return null;
  }
}

/** 让 AI 生成的图表适配窄栏：标题、图例不重叠，坐标轴文字不被裁掉。 */
export function fitChart(option: any): any {
  const hasTitle = Boolean(option.title && (option.title.text || (Array.isArray(option.title) && option.title.length)));
  const title = hasTitle && !Array.isArray(option.title)
    ? { left: 0, top: 0, ...option.title, textStyle: { fontSize: 13, fontWeight: 600, ...(option.title.textStyle || {}) } }
    : option.title;
  const legend = option.legend && !Array.isArray(option.legend)
    ? { type: "scroll", left: 0, ...option.legend, top: hasTitle ? 26 : 0, textStyle: { fontSize: 11, ...(option.legend.textStyle || {}) } }
    : option.legend;
  const yAxes = Array.isArray(option.yAxis) ? option.yAxis : option.yAxis ? [option.yAxis] : [];
  const top = (hasTitle ? 26 : 0) + (option.legend ? 30 : 6) + 8 + (yAxes.some((y: any) => y?.name) ? 16 : 0);
  const grid = Array.isArray(option.grid)
    ? option.grid
    : { ...(option.grid || {}), top, left: 4, right: 12, bottom: 4, containLabel: true };
  return { ...option, title, legend, grid };
}

function MarkdownViewInner({
  content,
  onCite,
  citedIndexes,
}: {
  content: string;
  onCite?: (index: number) => void;
  citedIndexes?: Set<number>;
}) {
  // 把 [n] 引用标记改写成内部链接，交给 a 渲染器处理（已是 Markdown 链接的不动）
  const source = useMemo(() => {
    if (!onCite) return content;
    return content.replace(/\[(\d{1,3})\](?![(:])/g, (m, n) =>
      !citedIndexes || citedIndexes.has(Number(n)) ? `[\\[${n}\\]](#cite-${n})` : m
    );
  }, [content, onCite, citedIndexes]);

  return (
    <div className="md-view">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: false }]]}
        rehypePlugins={[rehypeKatex]}
        components={{
          a({ href, children }) {
            const m = href?.match(/^#cite-(\d+)$/);
            if (m && onCite) {
              return (
                <button
                  type="button"
                  onClick={() => onCite(Number(m[1]))}
                  className="mx-0.5 inline-flex items-center rounded bg-rose-50 px-1 align-baseline text-[0.8em] font-medium text-rose-600 hover:bg-rose-100"
                  title="跳到 PDF 对应页"
                >
                  {m[1]}
                </button>
              );
            }
            return (
              <a href={href} target="_blank" rel="noreferrer noopener">
                {children}
              </a>
            );
          },
          img({ src, alt }) {
            if (!src) return null;
            return (
              <a href={String(src)} target="_blank" rel="noreferrer noopener" className="block">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img src={String(src)} alt={alt || ""} loading="lazy" />
              </a>
            );
          },
          table({ children }) {
            return (
              <div className="md-table-wrap">
                <table>{children}</table>
              </div>
            );
          },
          code({ className, children, ...props }) {
            const lang = /language-([\w-]+)/.exec(className || "")?.[1]?.toLowerCase();
            const text = String(children ?? "").replace(/\n$/, "");
            if (lang === "echarts" || lang === "chart" || lang === "echart") {
              const option = tryParseChart(text);
              if (option) {
                return (
                  <span className="my-2 block rounded-xl border border-line bg-surface p-2">
                    <EChartsPanel option={fitChart(option)} height={option.__height || 260} />
                  </span>
                );
              }
            }
            if (!lang && !text.includes("\n")) {
              return <code className="md-inline-code">{children}</code>;
            }
            return (
              <code className={className} {...props}>
                {children}
              </code>
            );
          },
          pre({ children }) {
            const cls = String((children as any)?.props?.className || "");
            if (/language-(echarts|chart|echart)\b/i.test(cls)) {
              const option = tryParseChart(String((children as any)?.props?.children ?? ""));
              if (option) return <>{children}</>;
            }
            return <pre className="md-pre">{children}</pre>;
          },
        }}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}

const MarkdownView = memo(MarkdownViewInner);
export default MarkdownView;
