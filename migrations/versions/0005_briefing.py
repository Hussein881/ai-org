"""S05: constitution versions, notify settings, briefings, alerts, outbox

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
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
    op.create_table(
        "constitution_versions",
        *_row(),
        sa.Column("version", sa.Integer, nullable=False, unique=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.CheckConstraint("source in ('file', 'founder')", name="constitution_source"),
    )
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON, nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_table(
        "briefings",
        *_row(),
        sa.Column("day", sa.Date, nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("window_start", TS, nullable=False),
        sa.Column("window_end", TS, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary", sa.Text, nullable=True),
        sa.Column("summary_usage_id", sa.String(36), nullable=True),
        sa.Column("qa", sa.JSON, nullable=False),
        sa.CheckConstraint("trigger in ('scheduler', 'manual')", name="briefing_trigger"),
        sa.CheckConstraint("window_start <= window_end", name="briefing_window"),
    )
    # one scheduled briefing per local day; manual ones are unlimited
    op.create_index(
        "uq_briefing_scheduled_day",
        "briefings",
        ["day"],
        unique=True,
        postgresql_where=sa.text("trigger = 'scheduler'"),
    )
    op.create_index("ix_briefing_created", "briefings", ["created_at"])
    op.create_table(
        "briefing_items",
        *_row(),
        sa.Column(
            "briefing_id",
            sa.String(36),
            sa.ForeignKey("briefings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("section", sa.String(64), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("evidence_kind", sa.String(32), nullable=False),
        sa.Column("evidence_id", sa.String(64), nullable=False),
        sa.Column("occurred_at", TS, nullable=False),
        sa.UniqueConstraint("briefing_id", "evidence_kind", "evidence_id", name="uq_item_evidence"),
    )
    op.create_index("ix_item_briefing", "briefing_items", ["briefing_id", "position"])
    op.create_table(
        "alerts",
        *_row(),
        sa.Column("kind", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("action_needed", sa.Boolean, nullable=False),
        sa.Column("link", sa.String(300), nullable=False),
        sa.Column("evidence_kind", sa.String(32), nullable=False),
        sa.Column("evidence_id", sa.String(64), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=True, unique=True),
        sa.Column("read_at", TS, nullable=True),
        sa.CheckConstraint("severity in ('info', 'warning', 'critical')", name="alert_severity"),
    )
    op.create_index("ix_alert_created", "alerts", ["created_at"])
    op.create_index(
        "ix_alert_unread", "alerts", ["created_at"], postgresql_where=sa.text("read_at is null")
    )
    op.create_table(
        "outbox",
        *_row(),
        sa.Column(
            "alert_id",
            sa.String(36),
            sa.ForeignKey("alerts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("next_attempt_at", TS, nullable=False),
        sa.Column("last_error", sa.String(200), nullable=True),
        sa.Column("last_attempt_at", TS, nullable=True),
        sa.Column("failing_since", TS, nullable=True),
        sa.Column("external_id", sa.String(100), nullable=True),
        sa.Column("sent_at", TS, nullable=True),
        sa.UniqueConstraint("alert_id", "channel", name="uq_outbox_alert_channel"),
        sa.CheckConstraint("channel in ('notion', 'ntfy')", name="outbox_channel"),
        sa.CheckConstraint("status in ('pending', 'sent')", name="outbox_status"),
    )
    op.create_index(
        "ix_outbox_due",
        "outbox",
        ["next_attempt_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_table("outbox")
    op.drop_table("alerts")
    op.drop_table("briefing_items")
    op.drop_table("briefings")
    op.drop_table("app_settings")
    op.drop_table("constitution_versions")
