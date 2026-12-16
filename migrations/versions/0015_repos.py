"""S21: repository registry and the repository a task works on

Revision ID: 0015
Revises: 0014
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

AI_ORG_ID = "00000000-0000-4000-8000-0000000a1046"


def upgrade() -> None:
    op.create_table(
        "repos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("schema_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("data_class", sa.String(20), nullable=False, server_default="public"),
        sa.Column("name", sa.String(64), nullable=False, unique=True),
        sa.Column("remote_url", sa.String(500), nullable=False),
        # a path on the host, never the key itself (D-055 / S21)
        sa.Column("deploy_key_path", sa.String(500), nullable=True),
        sa.Column("default_branch", sa.String(100), nullable=False, server_default="main"),
        sa.Column("install_cmd", sa.Text, nullable=False, server_default=""),
        sa.Column("lint_cmd", sa.Text, nullable=False, server_default=""),
        sa.Column("test_cmd", sa.Text, nullable=False, server_default=""),
        sa.Column("merge_mode", sa.String(16), nullable=False, server_default="pr"),
        sa.Column("deploy_hook", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.CheckConstraint("merge_mode IN ('pr', 'local-merge')", name="ck_repos_merge_mode"),
        # only a locally merged repository may deploy itself; an outside repo's PR is never merged
        sa.CheckConstraint(
            "NOT deploy_hook OR merge_mode = 'local-merge'", name="ck_repos_deploy_needs_merge"
        ),
    )
    op.add_column(
        "tasks",
        sa.Column("repo_id", sa.String(36), sa.ForeignKey("repos.id"), nullable=True),
    )
    op.create_index("ix_tasks_repo_id", "tasks", ["repo_id"])
    repos = sa.table(
        "repos",
        sa.column("id", sa.String),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("name", sa.String),
        sa.column("remote_url", sa.String),
        sa.column("default_branch", sa.String),
        sa.column("install_cmd", sa.Text),
        sa.column("lint_cmd", sa.Text),
        sa.column("test_cmd", sa.Text),
        sa.column("merge_mode", sa.String),
        sa.column("deploy_hook", sa.Boolean),
    )
    op.execute(
        repos.insert().values(
            id=str(uuid.UUID(AI_ORG_ID)),
            created_at=sa.func.now(),
            updated_at=sa.func.now(),
            name="ai-org",
            remote_url="/home/aiorg/ai-org",
            default_branch="main",
            install_cmd="uv sync --frozen",
            lint_cmd="uv run --offline ruff check .",
            # plain text (no ':'), so the coder's Bash(<test cmd>:*) rule can name it; the
            # pytest cache goes to the sandbox's tmpfs, the checkout may be read-only
            test_cmd=(
                "uv run --offline pytest -q -x -o cache_dir=/tmp/pytest-cache tests/unit "
                "--ignore=tests/unit/test_sandbox.py"
            ),
            merge_mode="local-merge",
            deploy_hook=True,
        )
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_repo_id", table_name="tasks")
    op.drop_column("tasks", "repo_id")
    op.drop_table("repos")
