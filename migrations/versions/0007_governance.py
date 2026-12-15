"""S08: CEO plans, task dependencies, approvals, role messages

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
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
    # plans first: tasks.plan_id points at it (and plans point back by plain id columns only)
    op.create_table(
        "plans",
        *_row(),
        sa.Column("request_task_id", sa.String(36), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("review_task_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("raw_excerpt", sa.Text, nullable=True),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("body", sa.JSON, nullable=False),
        sa.Column("ceo_risk", sa.String(16), nullable=True),
        sa.Column("risk", sa.String(16), nullable=True),
        sa.Column("change", sa.String(16), nullable=True),
        sa.Column("risk_reasons", sa.JSON, nullable=False),
        sa.Column("board_verdict", sa.String(24), nullable=True),
        sa.Column("board_rationale", sa.Text, nullable=True),
        sa.Column("board_alternative", sa.Text, nullable=True),
        sa.Column("ceo_model", sa.String(80), nullable=True),
        sa.Column("board_model", sa.String(80), nullable=True),
        sa.Column("policy_hash", sa.String(64), nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.UniqueConstraint("request_task_id", name="uq_plans_request_task"),
    )
    op.add_column("tasks", sa.Column("kind", sa.String(16), nullable=False, server_default="work"))
    op.add_column("tasks", sa.Column("plan_id", sa.String(36), sa.ForeignKey("plans.id")))
    op.create_index("ix_tasks_plan_id", "tasks", ["plan_id"])
    op.create_table(
        "task_dependencies",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id"), primary_key=True),
        sa.Column("depends_on_id", sa.String(36), sa.ForeignKey("tasks.id"), primary_key=True),
        sa.CheckConstraint("task_id <> depends_on_id", name="ck_task_dependencies_differ"),
    )
    op.create_table(
        "approvals",
        *_row(),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("plan_id", sa.String(36), sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text, nullable=False),
        sa.Column("risk", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("requested_by", sa.String(64), nullable=False),
        sa.Column("decided_by", sa.String(255), nullable=True),
        sa.Column("decided_at", TS, nullable=True),
    )
    op.create_index(
        "uq_approvals_one_pending_per_plan",
        "approvals",
        ["plan_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "messages",
        *_row(),
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("recipient", sa.String(64), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("task_id", sa.String(36), nullable=True),
        sa.Column("plan_id", sa.String(36), nullable=True),
        sa.Column("evidence_refs", sa.JSON, nullable=False),
        sa.Column("escalation", sa.Boolean, nullable=False),
    )
    op.create_index("ix_messages_sender_purpose", "messages", ["sender", "purpose", "created_at"])


def downgrade() -> None:
    # Refused while it would lose something: founder decisions and dependency gates (older code
    # would run the gated tasks unapproved and out of order), recorded messages, or the kind of an
    # open task (a queued request or review would run as ordinary work).
    # Lock first (held to the end of the migration): nothing can appear between check and drop.
    op.execute("lock table tasks, plans, messages in access exclusive mode")
    blockers = {
        "plan(s)": "select count(*) from plans",
        "message(s)": "select count(*) from messages",
        "open request or review task(s)": "select count(*) from tasks "
        "where kind <> 'work' and status not in ('completed', 'cancelled')",
    }
    for what, query in blockers.items():
        if found := op.get_bind().execute(sa.text(query)).scalar():
            raise RuntimeError(
                f"0007 downgrade refused: {found} {what}. Restore a pre-0007 backup instead."
            )
    op.drop_index("ix_messages_sender_purpose", table_name="messages")
    op.drop_table("messages")
    op.drop_index("uq_approvals_one_pending_per_plan", table_name="approvals")
    op.drop_table("approvals")
    op.drop_table("task_dependencies")
    op.drop_index("ix_tasks_plan_id", table_name="tasks")
    op.drop_column("tasks", "plan_id")
    op.drop_column("tasks", "kind")
    op.drop_table("plans")
