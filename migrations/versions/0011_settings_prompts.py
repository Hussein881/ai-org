"""S17: prompts as data, the prompt versions each model call used, how a plan was approved

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "prompts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("data_class", sa.String(20), nullable=False),
        sa.Column("key", sa.String(48), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.UniqueConstraint("key", "version"),
        sa.CheckConstraint("version >= 1", name="ck_prompts_version"),
        sa.CheckConstraint("source in ('default', 'founder', 'reset')", name="ck_prompts_source"),
    )
    op.add_column("model_usage", sa.Column("prompt_versions", sa.JSON, nullable=True))
    op.add_column("plans", sa.Column("approval_mode", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("plans", "approval_mode")
    op.drop_column("model_usage", "prompt_versions")
    op.drop_table("prompts")
