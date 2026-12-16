"""S22: cache tokens and prompt size per part kind in the usage ledger

Revision ID: 0016
"""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("model_usage", sa.Column("cache_read_tokens", sa.Integer, nullable=True))
    op.add_column("model_usage", sa.Column("cache_write_tokens", sa.Integer, nullable=True))
    op.add_column("model_usage", sa.Column("prompt_parts", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("model_usage", "prompt_parts")
    op.drop_column("model_usage", "cache_write_tokens")
    op.drop_column("model_usage", "cache_read_tokens")
