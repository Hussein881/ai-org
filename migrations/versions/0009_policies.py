"""S10: versioned policies, correction drafting, weekly reviews, review proposals in approvals

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def _row() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("data_class", sa.String(20), nullable=False),
    ]


def upgrade() -> None:
    # a founder correction may add a line to the Constitution (source "correction")
    op.drop_constraint("constitution_source", "constitution_versions", type_="check")
    op.create_check_constraint(
        "constitution_source",
        "constitution_versions",
        "source in ('file', 'founder', 'correction')",
    )
    op.add_column("corrections", sa.Column("target_kind", sa.String(24), nullable=True))
    op.add_column("corrections", sa.Column("policy_key", sa.String(24), nullable=True))
    op.add_column("corrections", sa.Column("version_id", sa.String(36), nullable=True))
    op.add_column("corrections", sa.Column("note", sa.Text, nullable=True))
    op.add_column("corrections", sa.Column("updated_at", TS, nullable=True))
    op.execute("update corrections set updated_at = created_at")
    op.alter_column("corrections", "updated_at", nullable=False)
    op.create_table(
        "policy_versions",
        *_row(),
        sa.Column("key", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("diff", sa.Text, nullable=False),
        sa.Column("author", sa.String(255), nullable=False),
        sa.Column("approved_by", sa.String(255), nullable=False),
        sa.Column("correction_id", sa.String(36), nullable=True),
        sa.Column("proposal_id", sa.String(36), nullable=True),
        sa.Column("reverted_to", sa.Integer, nullable=True),
        sa.UniqueConstraint("key", "version", name="uq_policy_versions_key_version"),
    )
    op.create_table(
        "weekly_reviews",
        *_row(),
        sa.Column("week_start", sa.Date, nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("metrics", sa.JSON, nullable=False),
        sa.Column("note", sa.Text, nullable=True),
    )
    op.create_index(
        "uq_weekly_reviews_scheduled_day",
        "weekly_reviews",
        ["week_start"],
        unique=True,
        postgresql_where=sa.text("trigger = 'scheduler'"),
    )
    op.alter_column("approvals", "plan_id", nullable=True)
    op.add_column("approvals", sa.Column("review_id", sa.String(36), nullable=True))
    op.add_column("approvals", sa.Column("proposal", sa.JSON, nullable=True))


def downgrade() -> None:
    # Refused while it would lose founder policy history, reviews or proposals. Lock first.
    op.execute(
        "lock table policy_versions, weekly_reviews, approvals, constitution_versions "
        "in access exclusive mode"
    )
    blockers = {
        "correction-sourced Constitution version(s)": "select count(*) from "
        "constitution_versions where source = 'correction'",
        "policy version(s)": "select count(*) from policy_versions",
        "weekly review(s)": "select count(*) from weekly_reviews",
        "review proposal(s)": "select count(*) from approvals where plan_id is null",
    }
    for what, query in blockers.items():
        if found := op.get_bind().execute(sa.text(query)).scalar():
            raise RuntimeError(
                f"0009 downgrade refused: {found} {what}. Restore a pre-0009 backup instead."
            )
    op.drop_column("approvals", "proposal")
    op.drop_column("approvals", "review_id")
    op.alter_column("approvals", "plan_id", nullable=False)
    op.drop_table("weekly_reviews")
    op.drop_table("policy_versions")
    op.drop_constraint("constitution_source", "constitution_versions", type_="check")
    op.create_check_constraint(
        "constitution_source", "constitution_versions", "source in ('file', 'founder')"
    )
    for col in ("updated_at", "note", "version_id", "policy_key", "target_kind"):
        op.drop_column("corrections", col)
