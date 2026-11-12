"use client";

import { useEffect, useRef, useState } from "react";
import { api, StockSearchItem } from "@/lib/api-client";
import { Search } from "lucide-react";

/** 带下拉联想的标的输入框，支持按代码或简称搜索并直接回填。 */
export default function StockPickerInput({
  value,
  onChange,
  onSelectStock,
  placeholder = "搜索代码或简称，如 600519 / 茅台",
}: {
  value: string;
  onChange: (code: string) => void;
  onSelectStock?: (item: StockSearchItem) => void;
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<StockSearchItem[]>([]);
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      api.market
        .search(value, 8)
        .then((res) => {
          if (!cancelled) setOptions(res);
        })
        .catch(() => {});
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [open, value]);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  return (
    <div ref={boxRef} className="relative">
      <div className="relative flex items-center">
        <Search size={14} className="pointer-events-none absolute left-3 text-ink-muted" />
        <input
          value={value}
          onFocus={() => setOpen(true)}
          onChange={(e) => {
            onChange(e.target.value);
            setOpen(true);
          }}
          placeholder={placeholder}
          className="input pl-8"
        />
      </div>
      {open && options.length > 0 && (
        <div className="absolute left-0 right-0 z-30 mt-1 max-h-56 overflow-y-auto rounded-xl border border-line bg-surface p-1 shadow-float">
          {options.map((item) => (
            <button
              key={item.code}
              type="button"
              onClick={() => {
                onChange(item.code);
                onSelectStock?.(item);
                setOpen(false);
              }}
              className="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-[13px] hover:bg-sunken"
            >
              <span className="font-medium text-ink">{item.name}</span>
              <span className="num text-[12px] text-ink-muted">{item.code}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
