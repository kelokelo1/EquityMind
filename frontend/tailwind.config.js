/** @type {import('tailwindcss').Config} */
// EquityMind 设计令牌：瑞士冷静灰白（机构研报风）
// 原则：雾灰底色 + 柔白卡片（拒绝刺眼纯白）+ 牛津蓝克制点缀；涨跌沿用 A 股低饱和砖红/青绿。
module.exports = {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#F2F4F7", // 页面底色：冷雾灰
        surface: "#FAFBFC", // 卡片：柔白
        sunken: "#E9EDF2", // 凹陷区 / hover
        line: "#E2E8F0", // 分隔线
        "line-strong": "#CBD5E1",
        ink: {
          DEFAULT: "#1E293B", // 主文字：深石板灰
          soft: "#475569",
          muted: "#64748B",
          faint: "#94A3B8",
        },
        // 品牌主色阶梯（牛津蓝，保留 rose 令牌名以无缝覆盖全站组件）
        rose: {
          50: "#EFF4F9",
          100: "#DDE8F3",
          200: "#BFD5EA",
          300: "#93B8DB",
          400: "#5B8EC2",
          500: "#2C5282", // 牛津蓝主色
          600: "#234269",
          700: "#1B3454",
        },
        up: { DEFAULT: "#B84A4A", soft: "#F6E7E7" },
        down: { DEFAULT: "#2F7D63", soft: "#E4F1EC" },
        amber: { DEFAULT: "#B47B38", soft: "#F7EFE3" },
      },
      fontFamily: {
        sans: [
          "-apple-system",
          "BlinkMacSystemFont",
          "'PingFang SC'",
          "'HarmonyOS Sans SC'",
          "'Microsoft YaHei UI'",
          "'Microsoft YaHei'",
          "'Segoe UI'",
          "sans-serif",
        ],
        num: ["'DIN Alternate'", "'Bahnschrift'", "'SF Pro Display'", "'Segoe UI'", "-apple-system", "sans-serif"],
        serif: ["'Songti SC'", "'Noto Serif SC'", "'STSong'", "'SimSun'", "serif"],
      },
      boxShadow: {
        card: "0 1px 2px rgba(30,41,59,0.04), 0 1px 1px rgba(30,41,59,0.02)",
        float: "0 12px 32px -8px rgba(30,41,59,0.14), 0 2px 6px rgba(30,41,59,0.05)",
        ring: "0 0 0 3px rgba(44,82,130,0.14)",
      },
      borderRadius: {
        xl: "14px",
        "2xl": "18px",
      },
      keyframes: {
        "fade-in": { from: { opacity: 0, transform: "translateY(4px)" }, to: { opacity: 1, transform: "none" } },
        "pop-in": { from: { opacity: 0, transform: "scale(0.98) translateY(-6px)" }, to: { opacity: 1, transform: "none" } },
      },
      animation: {
        "fade-in": "fade-in .28s ease-out both",
        "pop-in": "pop-in .18s ease-out both",
      },
    },
  },
  plugins: [],
};
