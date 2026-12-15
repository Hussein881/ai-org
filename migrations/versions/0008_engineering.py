"""S09: engineering pipeline (QA reviews per round, parent links for dispatched tasks)

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.add_column(
        "tasks",
        sa.Column("parent_id", sa.String(36), sa.ForeignKey("tasks.id"), nullable=True),
    )
    op.create_index("ix_tasks_parent_id", "tasks", ["parent_id"])
    op.create_table(
        "qa_reviews",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("data_class", sa.String(20), nullable=False),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("tasks.id"), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id"), nullable=False),
        sa.Column("round", sa.Integer, nullable=False),
        sa.Column("verdict", sa.String(8), nullable=False),
        sa.Column("commit_sha", sa.String(40), nullable=True),
        sa.Column("branch", sa.String(64), nullable=False),
        sa.Column("tests_passed", sa.Boolean, nullable=False),
        sa.Column("tests_output", sa.Text, nullable=False),
        sa.Column("defects", sa.JSON, nullable=False),
        sa.Column("reviewer", sa.String(80), nullable=False),
        sa.Column("diff", sa.Text, nullable=False),
        sa.CheckConstraint("verdict in ('pass', 'fail')", name="ck_qa_reviews_verdict"),
        # a pass needs green tests: no code path can record a pass over a red run
        sa.CheckConstraint("verdict = 'fail' or tests_passed", name="ck_qa_reviews_pass_green"),
        sa.UniqueConstraint("task_id", "round", name="uq_qa_reviews_task_round"),
    )
    op.create_index("ix_qa_reviews_task", "qa_reviews", ["task_id", "created_at"])


def downgrade() -> None:
    # Refused while it would lose QA evidence or an open engineering task (older code would run it
    # as ordinary work and complete it without QA). Lock first, as 0007 does.
    op.execute("lock table tasks, qa_reviews in access exclusive mode")
    blockers = {
        "QA review(s)": "select count(*) from qa_reviews",
        "open engineering task(s)": "select count(*) from tasks "
        "where kind in ('engineering', 'code', 'answer') "
        "and status not in ('completed', 'cancelled')",
    }
    for what, query in blockers.items():
        if found := op.get_bind().execute(sa.text(query)).scalar():
            raise RuntimeError(
                f"0008 downgrade refused: {found} {what}. Restore a pre-0008 backup instead."
            )
    op.drop_index("ix_qa_reviews_task", table_name="qa_reviews")
    op.drop_table("qa_reviews")
    op.drop_index("ix_tasks_parent_id", table_name="tasks")
    op.drop_column("tasks", "parent_id")
