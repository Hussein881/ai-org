"""S19: the CEO and Chief of Staff deliberation behind each plan

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "deliberations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("data_class", sa.String(20), nullable=False),
        sa.Column("request_task_id", sa.String(36), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("plans.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(24), nullable=True),
        sa.Column("rounds", sa.Integer, nullable=False),
        sa.Column("changed", sa.Boolean, nullable=False),
        sa.Column("cos_vendor", sa.String(16), nullable=True),
        sa.Column("draft", sa.JSON, nullable=False),
        sa.Column("critique", sa.JSON, nullable=False),
        sa.Column("final", sa.JSON, nullable=False),
        sa.Column("marks", sa.JSON, nullable=False),
        sa.Column("calls", sa.JSON, nullable=False),
        sa.Column("added_ms", sa.Integer, nullable=False),
        sa.Column("ratings", sa.JSON, nullable=False),
        sa.UniqueConstraint("request_task_id"),
    )
    op.create_index("ix_deliberations_plan_id", "deliberations", ["plan_id"])


def downgrade() -> None:
    op.drop_index("ix_deliberations_plan_id", table_name="deliberations")
    op.drop_table("deliberations")
