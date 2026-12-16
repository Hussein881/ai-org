"""S20: QA review mode (full / verify) and the defects a verify round checked

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "qa_reviews",
        sa.Column("mode", sa.String(8), nullable=False, server_default="full"),
    )
    op.add_column(
        "qa_reviews",
        sa.Column("checked", sa.JSON, nullable=False, server_default=sa.text("'[]'::json")),
    )
    op.create_check_constraint("ck_qa_reviews_mode", "qa_reviews", "mode IN ('full', 'verify')")


def downgrade() -> None:
    op.drop_constraint("ck_qa_reviews_mode", "qa_reviews", type_="check")
    op.drop_column("qa_reviews", "checked")
    op.drop_column("qa_reviews", "mode")
