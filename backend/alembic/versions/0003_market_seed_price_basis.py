"""市场种子价格性质列（price_basis），用于成交价与流拍起拍价分离统计。

- 为 ``market_seed_data`` 增加 ``price_basis`` 列（默认 ``transaction``，兼容存量与既有测试种子）；
- 流拍起拍价（``unsold_starting_bid``）与估价（``estimate``）不计入成交价格中位数与分位数。
"""

# ruff: noqa: E501
from __future__ import annotations

from alembic import op

revision = "0003_market_seed_basis"
down_revision = "0002_audit_remediation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE market_seed_data ADD COLUMN IF NOT EXISTS price_basis VARCHAR(30) NOT NULL DEFAULT 'transaction'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE market_seed_data DROP COLUMN IF EXISTS price_basis")
