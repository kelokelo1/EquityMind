"""一键拉取 2~3 家真实 A 股龙头（贵州茅台/宁德时代）的真实历史财务数据，
并生成示例投资假设，方便开箱体验。运行：`uv run python scripts/seed_demo.py`。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.research import InvestmentThesis  # noqa: E402
from app.models.watchlist import WatchlistGroup, WatchlistItem  # noqa: E402
from app.services.market_data.sync import sync_financials  # noqa: E402

DEMO_STOCKS = [
    {"code": "600519.SH", "name": "贵州茅台"},
    {"code": "300750.SZ", "name": "宁德时代"},
]


async def main() -> None:
    async with AsyncSessionLocal() as db:
        group = WatchlistGroup(name="示例自选股", sort_order=0)
        db.add(group)
        await db.flush()

        for stock in DEMO_STOCKS:
            print(f"正在同步 {stock['name']}（{stock['code']}）的真实历史财务数据...")
            try:
                await sync_financials(db, stock["code"], years=10)
            except Exception as exc:  # noqa: BLE001
                print(f"同步 {stock['code']} 失败（可能是网络或数据源限制）：{exc}，跳过。")
                continue

            db.add(WatchlistItem(group_id=group.id, stock_code=stock["code"], tags=["demo"], notes="演示数据"))

        db.add(
            InvestmentThesis(
                stock_code="600519.SH",
                title="高端白酒提价逻辑持续验证",
                hypothesis="贵州茅台凭借品牌壁垒与渠道改革，未来3年营收和净利润增速保持在15%以上，且毛利率维持在90%以上",
                target_metrics_json={"revenue_yoy": 0.15, "gross_margin": 0.90},
            )
        )
        db.add(
            InvestmentThesis(
                stock_code="300750.SZ",
                title="动力电池龙头地位与技术迭代领先性",
                hypothesis="宁德时代凭借规模效应与技术迭代（钠离子电池/麒麟电池），维持全球动力电池市占率第一且毛利率不低于20%",
                target_metrics_json={"gross_margin": 0.20},
            )
        )
        await db.commit()
        print("Demo 数据初始化完成：2 只自选股 + 2 条投资假设。")


if __name__ == "__main__":
    asyncio.run(main())
