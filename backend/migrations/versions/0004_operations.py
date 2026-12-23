"""operations: server-side sessions, rate limits, failure statistics, host reports

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-23 18:30:00.000000

Data changes on upgrade:
- session cookies now name a row in user_sessions. Cookies issued before this revision name
  none, so everyone signs in once more after upgrading.
- failed deployments get failed_step: the step of their last log line.

Data changes on downgrade:
- sessions, rate limit counts, failed_step and host reports are dropped.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

STEPS = ("setup", "clone", "detect", "install", "build", "package")


def upgrade() -> None:
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ip_address", sa.String(length=45), nullable=True),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
    )
    op.create_index(
        "ix_user_sessions_user_expires", "user_sessions", ["user_id", "expires_at"], unique=False
    )
    op.create_index("ix_user_sessions_expires_at", "user_sessions", ["expires_at"], unique=False)

    op.create_table(
        "rate_limits",
        sa.Column("key", sa.String(length=200), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("key", "window_start", name=op.f("pk_rate_limits")),
        prefixes=["UNLOGGED"],
    )
    op.create_index("ix_rate_limits_window_end", "rate_limits", ["window_end"], unique=False)

    steps = ", ".join(repr(step) for step in STEPS)
    op.add_column("deployments", sa.Column("failed_step", sa.String(length=32), nullable=True))
    op.create_check_constraint(
        op.f("ck_deployments_failed_step"), "deployments", f"failed_step IN ({steps})"
    )
    op.execute(
        "UPDATE deployments AS d SET failed_step = last.step FROM ("
        " SELECT DISTINCT ON (deployment_id) deployment_id, step FROM build_logs"
        " WHERE step IS NOT NULL ORDER BY deployment_id, sequence DESC"
        ") AS last WHERE last.deployment_id = d.id AND d.status = 'failed'"
    )

    op.add_column(
        "build_workers",
        sa.Column("host_report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "build_workers",
        sa.Column("host_report_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("build_workers", "host_report_at")
    op.drop_column("build_workers", "host_report")
    op.drop_constraint(op.f("ck_deployments_failed_step"), "deployments", type_="check")
    op.drop_column("deployments", "failed_step")
    op.drop_index("ix_rate_limits_window_end", table_name="rate_limits")
    op.drop_table("rate_limits")
    op.drop_index("ix_user_sessions_expires_at", table_name="user_sessions")
    op.drop_index("ix_user_sessions_user_expires", table_name="user_sessions")
    op.drop_table("user_sessions")
