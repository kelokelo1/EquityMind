"use client";

/** 极简迷你走势图 SVG，用于自选股列表和快捷搜索预览。 */
export default function Sparkline({
  data,
  width = 88,
  height = 28,
  positive,
}: {
  data: number[];
  width?: number;
  height?: number;
  positive?: boolean | null;
}) {
  if (!data || data.length < 2) {
    return (
      <div
        className="flex items-center justify-center text-[11px] text-ink-faint"
        style={{ width, height }}
      >
        —
      </div>
    );
  }

  const min = Math.min(...data);
  const max = Math.max(...data);
  const span = max - min || 1;
  const pad = 2;

  const points = data.map((v, i) => {
    const x = pad + (i / (data.length - 1)) * (width - pad * 2);
    const y = height - pad - ((v - min) / span) * (height - pad * 2);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });

  const isUp = positive !== undefined && positive !== null ? positive : data[data.length - 1] >= data[0];
  const stroke = isUp ? "#B84A4A" : "#2F7D63";
  const areaFill = isUp ? "rgba(184, 74, 74, 0.09)" : "rgba(47, 125, 99, 0.09)";
  const areaPath = `M ${points[0]} L ${points.join(" L ")} L ${(width - pad).toFixed(1)},${height} L ${pad},${height} Z`;

  return (
    <svg width={width} height={height} className="overflow-visible">
      <path d={areaPath} fill={areaFill} />
      <polyline
        fill="none"
        stroke={stroke}
        strokeWidth={1.6}
        strokeLinecap="round"
        strokeLinejoin="round"
        points={points.join(" ")}
      />
    </svg>
  );
}
