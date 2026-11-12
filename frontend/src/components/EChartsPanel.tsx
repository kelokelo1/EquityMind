"use client";

import { useMemo } from "react";
import dynamic from "next/dynamic";
import type { EChartsOption } from "echarts";

const ReactECharts = dynamic(() => import("echarts-for-react"), { ssr: false });

// 瑞士冷静灰白图表调色板：牛津蓝为主，青绿、暖琥珀、低饱和砖红、石板灰辅助
export const SWISS_PALETTE = [
  "#2C5282", // 牛津蓝
  "#2F7D63", // 青绿
  "#B47B38", // 暖琥珀
  "#B84A4A", // 低饱和砖红
  "#64748B", // 石板灰
  "#5B8EC2", // 浅钢蓝
];

export default function EChartsPanel({
  option,
  height = 280,
}: {
  option: EChartsOption;
  height?: number;
}) {
  const mergedOption: EChartsOption = useMemo(() => ({
    backgroundColor: "transparent",
    color: SWISS_PALETTE,
    textStyle: {
      color: "#475569",
      fontFamily: "'PingFang SC', 'Microsoft YaHei UI', sans-serif",
      fontSize: 12,
    },
    tooltip: {
      backgroundColor: "rgba(250, 251, 252, 0.98)",
      borderColor: "#E2E8F0",
      borderWidth: 1,
      textStyle: { color: "#1E293B", fontSize: 12 },
      extraCssText: "box-shadow: 0 8px 24px -6px rgba(30,41,59,0.12); border-radius: 10px;",
      ...(typeof option.tooltip === "object" && !Array.isArray(option.tooltip) ? option.tooltip : {}),
    },
    ...option,
  }), [option]);

  // 不按 Ctrl 的滚轮在到达图表前截住：页面照常滚动，图表不会被滚轮缩放得上下乱跳（Ctrl+滚轮仍可缩放）
  return (
    <div onWheelCapture={(e) => { if (!e.ctrlKey) e.stopPropagation(); }}>
      <ReactECharts
        option={mergedOption}
        style={{ height, width: "100%" }}
        notMerge={true}
        lazyUpdate={true}
      />
    </div>
  );
}
