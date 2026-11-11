"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api-client";

/** 个人偏好设置（持久化保存在服务器后端，多设备与多浏览器自动同步）。 */
export interface AppSettings {
  /** 财报阅读方式：竖向连续滚动 / 横向滑动翻页 */
  readerMode: "scroll" | "swipe";
  /** PDF 默认缩放：自动（滚动=适应宽度，翻页=适应整页）/ 适应宽度 / 适应整页 */
  pdfFit: "auto" | "width" | "page";
  /** 电脑端打开财报精读时是否展开 AI 问答栏 */
  chatPanelDefault: "open" | "closed";
  /** 电脑端文档库栏：自动（宽屏展开、窄屏收起）/ 总是展开 / 总是收起 */
  docLibraryDefault: "auto" | "open" | "closed";
  /** AI 回答字号 */
  chatFontSize: "sm" | "md" | "lg";
  /** 个股页是否展示财务排雷红绿灯 */
  showRedFlags: boolean;
  /** 交易日收盘（15:35）自动推送日报通知 */
  dailyDigestEnabled: boolean;
  /** 收盘日报：模拟盘今日盈亏通知 */
  digestPaperPnl: boolean;
  /** 收盘日报：自选股今日涨跌排行 */
  digestWatchlistRank: boolean;
  /** 收盘日报：当天触发的价格/估值/财报告警汇总 */
  digestAlertsSummary: boolean;
  /** 模拟盘收益对比大盘基准 */
  paperBenchmark: string;
}

export const DEFAULT_SETTINGS: AppSettings = {
  readerMode: "scroll",
  pdfFit: "auto",
  chatPanelDefault: "open",
  docLibraryDefault: "auto",
  chatFontSize: "md",
  showRedFlags: true,
  dailyDigestEnabled: true,
  digestPaperPnl: true,
  digestWatchlistRank: true,
  digestAlertsSummary: true,
  paperBenchmark: "sh000300",
};

const EVENT = "equitymind-settings-changed";

let _cache: AppSettings = { ...DEFAULT_SETTINGS };
let _fetched = false;
let _inflight: Promise<AppSettings> | null = null;

function emit() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(EVENT));
  }
}

export function loadSettings(): AppSettings {
  return _cache;
}

export async function fetchServerSettings(): Promise<AppSettings> {
  if (_inflight) return _inflight;
  _inflight = api.settings
    .get()
    .then((res) => {
      _cache = { ...DEFAULT_SETTINGS, ...res };
      _fetched = true;
      emit();
      return _cache;
    })
    .catch(() => _cache)
    .finally(() => {
      _inflight = null;
    });
  return _inflight;
}

export function saveSettings(patch: Partial<AppSettings>): AppSettings {
  _cache = { ..._cache, ...patch };
  _fetched = true;
  emit();
  api.settings
    .save(patch)
    .then((res) => {
      _cache = { ...DEFAULT_SETTINGS, ...res };
      emit();
    })
    .catch(() => {});
  return _cache;
}

export function resetSettings(): AppSettings {
  _cache = { ...DEFAULT_SETTINGS };
  _fetched = true;
  emit();
  api.settings
    .reset()
    .then((res) => {
      _cache = { ...DEFAULT_SETTINGS, ...res };
      emit();
    })
    .catch(() => {});
  return _cache;
}

/** 读取服务器设置并在其它页面修改后自动同步。loaded 为 false 时表示正在从后端拉取。 */
export function useSettings(): [AppSettings, (patch: Partial<AppSettings>) => void, boolean] {
  const [settings, setSettings] = useState<AppSettings>(_cache);
  const [loaded, setLoaded] = useState(_fetched);

  useEffect(() => {
    const sync = () => setSettings({ ..._cache });
    window.addEventListener(EVENT, sync);
    if (!_fetched) {
      fetchServerSettings().finally(() => {
        setSettings({ ..._cache });
        setLoaded(true);
      });
    } else {
      sync();
      setLoaded(true);
    }
    return () => {
      window.removeEventListener(EVENT, sync);
    };
  }, []);

  return [settings, (patch) => setSettings(saveSettings(patch)), loaded];
}
