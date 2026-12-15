-- 在空库首次初始化时启用 PgVector 扩展；Alembic 初始迁移仍会保留幂等的 CREATE EXTENSION。
CREATE EXTENSION IF NOT EXISTS vector;
