# EquityMind

<p align="center">
  <strong>个人全栈 AI 股票投研、财报精读与模拟交易工作台</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/LangGraph-Multi--Agent-1C3C3C" alt="LangGraph" />
  <img src="https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white" alt="Next.js 15" />
  <img src="https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL + pgvector" />
  <img src="https://img.shields.io/badge/Redis-7%20%2B%20ARQ-DC382D?logo=redis&logoColor=white" alt="Redis + ARQ" />
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License: MIT" />
</p>

**EquityMind** 是一个面向个人的全栈 AI 投研工作台，打通「行情与财务数据同步 → 财报 PDF 精解析与原文定位 → 父子块混合 RAG 与 Text2SQL 自动绘图 → LangGraph 多 Agent 深度研报（含 HITL 大纲确认与数字一致性核验）→ 模拟盘交易与持仓跟踪 → 智能告警与全链路可观测性」的完整研究闭环。

---

## 目录

- [页面预览](#页面预览)
- [核心特性](#核心特性)
- [系统架构](#系统架构)
- [功能页面](#功能页面)
- [快速开始](#快速开始)
  - [前置要求](#前置要求)
  - [环境变量说明](#环境变量说明)
  - [本地开发启动](#本地开发启动)
  - [Docker Compose 一键部署](#docker-compose-一键部署)
- [项目结构](#项目结构)
- [免责声明与 License](#免责声明与-license)

---

## 页面预览

| 自选股总览与 K 线预览 | 个股详情、财务指标与排雷红绿灯 |
| --- | --- |
| ![自选股总览与 K 线快捷预览](docs/screenshots/01-dashboard.png) | ![个股 K 线与财务排雷](docs/screenshots/02-stock-detail.png) |

| 模拟交易与买卖点复盘 | 多市场实时行情 |
| --- | --- |
| ![模拟盘交易与持仓盈亏](docs/screenshots/03-paper.png) | ![全球指数与多市场行情](docs/screenshots/04-market.png) |

| 双栏财报精读（PDF 原文 + AI 图表问答） | 可观测性与 LLM 成本监控 |
| --- | --- |
| ![双栏财报精读与引用溯源](docs/screenshots/05-reader.png) | ![可观测性后台与任务队列](docs/screenshots/06-observability.png) |

---

## 核心特性

- **行情总览与自选追踪**：接入 AkShare / yfinance 实时拉取行情与历史财报，提供自选股分组看板、估值分位进度条、K 线与 ECharts 财务趋势图，以及个股 AI 投研简报与红旗财务排雷。
- **模拟交易与持仓复盘（Paper Trading）**：内置模拟盘账户、买卖委托、持仓成本与盈亏统计，便于将投研结论直接转化为可量化追踪的模拟仓位。
- **财报精解析与原文溯源**：支持 MinerU 云端 API（自动分片突破单文件页数上限并支持跨任务限流）或本地 Docling 解析复杂 PDF 表格，保留页码与坐标框（`bbox`）；在双栏精读页点击问答引用角标即可跳转并高亮财报原文。
- **父子块混合检索（Hybrid RAG + RRF）**：基于 PostgreSQL 16 + `pgvector` + `pg_trgm` 构建语义与关键词双路召回，经 RRF 融合排序与可选 Reranker 精排，兼顾召回精度与上下文完整度。
- **Text2SQL 财务分析与自动绘图**：内置财务语义层与 `sqlglot` 只读校验器，通过独立只读数据库角色（`equity_readonly`，5s 超时限制）执行查询并自动渲染 ECharts 图表。
- **LangGraph 多 Agent 深度研报**：支持 Human-in-the-Loop（HITL）大纲审阅与调整、多章节并行研究，并在成稿时自动执行**数字一致性核验**，支持导出 PDF。
- **智能告警与全链路可观测性**：支持价格与财务异动告警规则、每日告警摘要推送（Webhook / SMTP）与站内通知铃铛；后台提供 Agent Trace 瀑布流、Token / 成本统计及 ARQ 异步任务监控。

---

## 系统架构

```mermaid
flowchart LR
    subgraph FE["前端工作台 (Next.js 15 + React 18 + Tailwind + ECharts + react-pdf)"]
        UI1["自选总览 · 市场行情 · 个股主页"]
        UI2["模拟交易 (/paper)"]
        UI3["双栏财报精读 (PDF bbox 高亮)"]
        UI4["深度研报 (HITL) · 告警 · 可观测"]
    end

    subgraph API["后端服务 (FastAPI 全异步 + SSE)"]
        GW["REST / SSE 网关 & 访问鉴权"]
        AG["LangGraph 多 Agent<br/>Copilot · Research"]
        RAG["Hybrid RAG<br/>父子块 · RRF · 引用溯源"]
        T2S["Text2SQL 引擎<br/>语义层 · sqlglot 只读校验"]
        BIZ["量化排雷 · 投研简报 · 模拟盘 · 告警"]
    end

    subgraph ASYNC["异步执行层 (Redis 7 + ARQ Worker)"]
        W1["财报解析 (MinerU API / Docling)"]
        W2["行情财务同步 & 定时告警摘要"]
        W3["Pub/Sub 实时进度推送"]
    end

    subgraph DATA["存储与缓存层"]
        PG["PostgreSQL 16<br/>pgvector · pg_trgm · 只读角色"]
        RD["Redis 7<br/>任务队列 · 分布式锁 · 限流 · 缓存"]
    end

    FE <-- "HTTP / SSE" --> GW
    GW --> AG & RAG & T2S & BIZ
    GW <--> RD
    RD <--> ASYNC
    AG & RAG & T2S & BIZ <--> PG
    ASYNC <--> PG
```

---

## 功能页面

| 路由 | 模块 | 核心功能 |
| --- | --- | --- |
| `/dashboard` | 自选股总览 | 分组自选股表格、估值分位进度条、迷你走势图与一键同步 |
| `/market` | 市场行情 | 实时行情浏览、涨跌排行与快速检索加入自选 |
| `/stock/[code]` | 个股投研主页 | K 线图、AI 投研简报、核心财务指标卡、财务排雷、追踪与个股告警 |
| `/paper` | 模拟交易 | 模拟盘资金账户、下单记录、持仓明细与收益复盘 |
| `/reader` | 双栏财报精读 | PDF 原文渲染 + 融合问答，点击引用角标自动定位并高亮 `bbox` |
| `/research` | 深度研报工作室 | 大纲 HITL 确认、多 Agent 并行撰写、数字核验徽章与 PDF 导出 |
| `/alerts` | 告警中心 | 价格与财务异动规则配置、触发记录与推送摘要 |
| `/settings` | 系统设置 | 模型、告警与个人偏好设置 |
| `/admin/observability` | 可观测性后台 | Agent Trace 瀑布流、Token / 成本统计与 ARQ 任务队列监控 |

---

## 快速开始

### 前置要求

- **Docker Desktop / Docker Engine 24+**（支持 `docker compose` v2）
- **Python 3.11+**（推荐使用 `uv`）
- **Node.js 20+**
- OpenAI 兼容的 **LLM API Key**、**Embedding API Key**，以及 **MinerU API Key**（用于云端 PDF 解析）

### 环境变量说明

```bash
cp .env.example .env
```

| 变量名 | 必填 | 说明 |
| --- | :---: | --- |
| `POSTGRES_PASSWORD` / `DATABASE_URL` | 是 | PostgreSQL 16 主库密码与连接串 |
| `EQUITY_READONLY_PASSWORD` / `EQUITY_READONLY_URL` | 是 | Text2SQL 专用只读数据库密码与连接串 |
| `REDIS_PORT` / `REDIS_URL` | 是 | Redis 端口与连接串（本地默认 `6380` 避免冲突） |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 是 | OpenAI 兼容对话模型配置（如 DeepSeek、OpenAI 等） |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` | 是 | 向量模型配置（默认 `BAAI/bge-large-zh-v1.5`，1024 维） |
| `DOCUMENT_PARSER_ENGINE` / `MINERU_API_KEY` | 是 | 文档解析引擎（默认 `mineru_api`，填入 MinerU API Key） |
| `APP_SECRET_KEY` | 是 | 应用签名密钥（部署前务必更换为随机值） |
| `APP_ACCESS_PASSWORD` / `APP_AUTH_SECRET` | 否 | 公网部署访问登录口令与令牌签名密钥 |
| `WEB_SEARCH_PROVIDER` / `ALERT_WEBHOOK_URL` | 否 | 可选联网搜索与告警推送配置，留空自动降级 |

### 本地开发启动

```bash
# 1. 克隆仓库并配置环境变量
git clone https://github.com/kelokelo1/EquityMind.git
cd EquityMind
cp .env.example .env

# 2. 启动 PostgreSQL (pgvector) 与 Redis
docker compose up -d postgres redis

# 3. 启动后端 API 与 ARQ Worker
cd backend
uv sync
uv run alembic upgrade head
uv run python scripts/seed_demo.py        # 可选：写入示例自选股与财务数据
uv run uvicorn app.main:app --reload      # 终端 1：启动 API（http://localhost:8000）
uv run arq app.worker.WorkerSettings      # 终端 2：启动异步 Worker

# 4. 启动前端
cd ../frontend
npm install
npm run dev                               # 浏览器访问 http://localhost:3000
```

### Docker Compose 一键部署

```bash
cp .env.example .env   # 配置数据库密码、APP_SECRET_KEY、APP_ACCESS_PASSWORD 与 API Key
docker compose up -d --build
docker compose exec backend uv run alembic upgrade head
```

---

## 项目结构

```text
.
├── docker-compose.yml               # PostgreSQL(pgvector) / Redis / Backend / Worker / Frontend 编排
├── .env.example                     # 环境变量模板
├── backend/
│   ├── alembic/                     # 数据库迁移脚本
│   ├── db_init/                     # PostgreSQL 扩展与只读角色初始化 SQL
│   ├── docker/                      # 后端与数据库 Dockerfile
│   ├── scripts/seed_demo.py         # 示例数据初始化脚本
│   └── app/
│       ├── agents/                  # LangGraph 状态机（Copilot / Research）
│       ├── api/v1/                  # FastAPI 接口（行情、模拟盘、对话、财报、研报、设置、监控等）
│       ├── core/                    # 配置、异步数据库、Redis、LLM 客户端与日志
│       ├── models/                  # SQLAlchemy 2.0 ORM 模型（含模拟盘、财报、研报与运维）
│       ├── schemas/                 # Pydantic 请求与响应模型
│       └── services/                # RAG、Text2SQL、量化排雷、AI 简报、行情同步、ARQ 任务、告警与 Trace
└── frontend/
    └── src/
        ├── app/                     # Next.js 15 App Router 页面（dashboard / market / stock / paper / reader / research / alerts / settings）
        ├── components/              # K 线、ECharts、PDF 交互、个股卡片、通知铃铛等组件
        └── lib/                     # API、流式 SSE、设置与视图缓存客户端
```

---

## 免责声明与 License

- **免责声明**：本项目仅用于技术学习与个人投研辅助，平台输出的研报、财务分析与模拟交易记录均**不构成任何投资建议**。
- **开源协议**：本项目采用 [MIT License](LICENSE) 开源协议。
