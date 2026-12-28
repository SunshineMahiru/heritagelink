"""审计整改迁移：pg_trgm 中文检索索引、模型版本列扩展与任务挂起状态。

- ``pg_trgm`` 扩展与标题/正文 GIN 索引支撑无空格中文关键词降级检索（A-ML-02）；
- ``work_analysis.model_version`` 扩展为 VARCHAR(200) 以完整保存真实模型版本串（A-ML-06）；
- ``async_tasks.status`` 增加 ``waiting``（低置信分析等待人工确认，不标记成功，A-BE-02）。
"""

# ruff: noqa: E501
from __future__ import annotations

from alembic import op

revision = "0002_audit_remediation"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX IF NOT EXISTS idx_knowledge_title_trgm ON knowledge_docs USING GIN (title gin_trgm_ops)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_knowledge_content_trgm ON knowledge_docs USING GIN (content gin_trgm_ops)"
    )
    op.execute("ALTER TABLE work_analysis ALTER COLUMN model_version TYPE VARCHAR(200)")
    op.execute("ALTER TABLE async_tasks DROP CONSTRAINT IF EXISTS async_tasks_status_check")
    op.execute(
        "ALTER TABLE async_tasks ADD CONSTRAINT async_tasks_status_check "
        "CHECK (status IN ('queued', 'running', 'waiting', 'succeeded', 'failed'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE async_tasks DROP CONSTRAINT IF EXISTS async_tasks_status_check")
    op.execute(
        "ALTER TABLE async_tasks ADD CONSTRAINT async_tasks_status_check "
        "CHECK (status IN ('queued', 'running', 'succeeded', 'failed'))"
    )
    op.execute("ALTER TABLE work_analysis ALTER COLUMN model_version TYPE VARCHAR(50)")
    op.execute("DROP INDEX IF EXISTS idx_knowledge_content_trgm")
    op.execute("DROP INDEX IF EXISTS idx_knowledge_title_trgm")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
