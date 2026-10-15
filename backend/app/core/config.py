"""EquityMind 配置中心。

后端的全部可配置项集中在这里声明，Pydantic Settings 会自动从环境变量 /
.env 文件读取并做类型校验；任何模块需要配置时都应从这里的 `settings`
单例读取，禁止在业务代码里直接 os.getenv。
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录的 .env（backend/app/core/config.py 向上三级），不依赖进程的当前工作目录，
# 确保无论从 backend/ 还是从项目根目录启动（uvicorn/alembic/arq/脚本）都能读到同一份配置。
_PROJECT_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
_BACKEND_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(_PROJECT_ROOT_ENV_FILE), str(_BACKEND_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---------------- 应用基础 ----------------
    app_env: Literal["development", "production", "test"] = "development"
    app_secret_key: str = "change-me"
    cors_origins: str = "http://localhost:3000"

    # ---------------- 数据库 ----------------
    database_url: str = Field(
        default="postgresql+asyncpg://equitymind:equitymind_pwd_change_me@localhost:5432/equitymind"
    )
    # Text2SQL 专用只读连接池：仅授予 equity_readonly 角色，且设置 statement_timeout=5s
    equity_readonly_url: str = Field(
        default="postgresql+asyncpg://equity_readonly:equity_readonly_pwd_change_me@localhost:5432/equitymind"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 10
    readonly_pool_size: int = 5
    readonly_statement_timeout_ms: int = 5000

    # ---------------- Redis ----------------
    redis_url: str = "redis://localhost:6380/0"

    # ---------------- LLM / Embedding / Reranker ----------------
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = "changeme"
    llm_model: str = "deepseek-chat"
    llm_fast_model: str = "deepseek-chat"

    embedding_base_url: str = "https://api.siliconflow.cn/v1"
    embedding_api_key: str = "changeme"
    embedding_model: str = "BAAI/bge-large-zh-v1.5"
    embedding_dim: int = 1024

    reranker_provider: Literal["local", "jina", "cohere", "siliconflow", "none"] = "local"
    reranker_base_url: str = ""
    reranker_api_key: str = ""
    reranker_model: str = "BAAI/bge-reranker-v2-m3"

    # ---------------- 文档解析（MinerU API / Docling）----------------
    # 默认支持通过 MinerU 云端 API 解析 PDF，避免在本地部署模型权重；
    # DocumentParser 抽象层同样保留 Docling 作为本地解析备选引擎。
    document_parser_engine: Literal["docling", "mineru_api"] = "docling"
    mineru_api_base_url: str = "https://mineru.net/api/v4"
    mineru_api_key: str = "changeme"
    mineru_api_poll_interval_seconds: int = 5
    mineru_api_poll_timeout_seconds: int = 1800
    # MinerU 云端 API 对单个文件的页数有硬上限（当前账户额度为 200 页），超过此页数的
    # PDF 会在服务端直接报错。本地超限时自动按页拆分成多个临时子文件分别解析，
    # 解析完成后再按原始页码顺序拼接合并为一份完整的 ParsedDocument。
    mineru_max_pages_per_file: int = 200
    # MinerU 账户级别限流：每分钟最多提交 50 个文件（官方文档披露的真实上限）。
    # 这个配额是跨任务共享的：同一时刻可能有多份不同文档在被不同 ARQ worker 任务
    # 并发解析，一份超过页数上限的大文档拆分后也会产生多次独立提交，所有这些
    # 提交合计不能超过该阈值，否则会被 MinerU 直接拒绝。
    mineru_rate_limit_per_minute: int = 50

    # ---------------- 可选：联网搜索 ----------------
    web_search_provider: str = ""
    web_search_api_key: str = ""

    # ---------------- 告警推送 ----------------
    alert_webhook_url: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""

    # ---------------- 文件上传 ----------------
    upload_dir: str = "./uploads"
    max_upload_size_mb: int = 100

    # ---------------- 限流与并发 ----------------
    llm_rate_limit_per_minute: int = 60
    market_data_rate_limit_per_minute: int = 30

    # ---------------- 访问鉴权（公网部署推荐配置） ----------------
    app_access_password: str = ""
    app_auth_secret: str = "equitymind-auth-secret-key"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
