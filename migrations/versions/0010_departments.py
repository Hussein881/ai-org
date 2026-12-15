"""S12: departments/projects registered through the founder's approval flow

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("data_class", sa.String(20), nullable=False),
        sa.Column("slug", sa.String(32), nullable=False, unique=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("purpose", sa.Text, nullable=False),
        sa.Column("roles", sa.JSON, nullable=False),
        sa.Column("sources", sa.JSON, nullable=False),
        sa.Column("schedule", sa.String(80), nullable=False),
        sa.Column("briefing_key", sa.String(32), nullable=False),
        sa.Column("briefing_title", sa.String(80), nullable=False),
        sa.Column("budget_usd_month", sa.Integer, nullable=False),
        sa.Column("backlog_ref", sa.String(16), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("active", sa.Boolean, nullable=False),
        sa.Column("policy", sa.JSON, nullable=False),
        sa.Column("build_slice", sa.Text, nullable=True),
        sa.Column("approval_id", sa.String(36), nullable=True),
        sa.Column("proposed_by", sa.String(255), nullable=False),
        sa.Column("decided_by", sa.String(255), nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.CheckConstraint(
            "status in ('proposed', 'approved', 'rejected')", name="department_status"
        ),
        sa.CheckConstraint("not active or status = 'approved'", name="department_active_approved"),
    )
    op.add_column("roles", sa.Column("department_id", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("roles", "department_id")
    op.drop_table("departments")
