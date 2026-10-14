-- EquityMind 数据库初始化脚本
-- 启用 pgvector 向量检索扩展与 pg_trgm 模糊匹配扩展
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- 创建只读角色 equity_readonly，专供 Text2SQL 引擎使用
-- 仅授予财务结构化表的 SELECT 权限，并通过连接级 statement_timeout 做兜底保护
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'equity_readonly') THEN
        CREATE ROLE equity_readonly LOGIN PASSWORD 'equity_readonly_pwd_change_me';
    END IF;
END
$$;

ALTER ROLE equity_readonly SET statement_timeout = '5s';
ALTER ROLE equity_readonly SET default_transaction_read_only = on;

GRANT CONNECT ON DATABASE equitymind TO equity_readonly;
GRANT USAGE ON SCHEMA public TO equity_readonly;

-- 仅暴露财务结构化表给 Text2SQL；RAG/会话/任务等表不授权，防止越权读取
-- 注意：这些表由 Alembic 迁移创建，此处的授权语句在迁移跑完后由
-- scripts/grant_readonly.py 幂等执行一次（避免 db_init 先于迁移执行导致表不存在报错）。
