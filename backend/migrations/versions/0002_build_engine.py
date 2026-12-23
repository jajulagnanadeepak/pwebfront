"""build engine: build statuses, queue leases, build plans, GitHub links, workers

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 09:00:00.000000

Data changes on upgrade:
- deployments that "succeeded" become "ready", the Phase 2 name for a finished build.

Data changes on downgrade:
- "ready" becomes "succeeded"; any in-progress Phase 2 status becomes "building".
- projects on "auto" become "other"; empty output folder and Node.js version get the old
  defaults ("dist" and "24").
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

OLD_STATUSES = ("queued", "building", "succeeded", "failed", "cancelled")
NEW_STATUSES = (
    "queued",
    "cloning",
    "installing",
    "building",
    "packaging",
    "ready",
    "failed",
    "cancelled",
)
OLD_FRAMEWORKS = (
    "nextjs-static",
    "vite",
    "react",
    "vue",
    "svelte",
    "angular",
    "astro",
    "static",
    "other",
)
NEW_FRAMEWORKS = ("auto", *OLD_FRAMEWORKS)
STEPS = ("setup", "clone", "detect", "install", "build", "package")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    # Deployment statuses. The constraint goes first so the data change is allowed.
    op.drop_constraint(op.f("ck_deployments_status"), "deployments", type_="check")
    op.drop_constraint(op.f("ck_deployments_live_requires_success"), "deployments", type_="check")
    op.execute("UPDATE deployments SET status = 'ready' WHERE status = 'succeeded'")
    op.create_check_constraint(
        op.f("ck_deployments_status"), "deployments", _in("status", NEW_STATUSES)
    )
    op.create_check_constraint(
        op.f("ck_deployments_live_requires_success"),
        "deployments",
        "NOT is_live OR status = 'ready'",
    )

    # Queue leases, cancellation and the build plan.
    op.add_column("deployments", sa.Column("commit_author", sa.String(length=200)))
    op.add_column(
        "deployments", sa.Column("attempt", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("deployments", sa.Column("worker_id", sa.String(length=120)))
    op.add_column("deployments", sa.Column("heartbeat_at", sa.DateTime(timezone=True)))
    op.add_column("deployments", sa.Column("cancel_requested_at", sa.DateTime(timezone=True)))
    op.add_column(
        "deployments",
        sa.Column("build_plan", postgresql.JSONB(astext_type=sa.Text())),
    )
    op.create_check_constraint(
        op.f("ck_deployments_attempt_not_negative"), "deployments", "attempt >= 0"
    )

    # Which step wrote each log line.
    op.add_column(
        "build_logs",
        sa.Column(
            "step",
            sa.Enum(*STEPS, name="step", native_enum=False, create_constraint=False, length=32),
        ),
    )
    op.create_check_constraint(op.f("ck_build_logs_step"), "build_logs", _in("step", STEPS))

    # What an artifact holds.
    op.add_column(
        "deployment_artifacts",
        sa.Column("file_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "deployment_artifacts",
        sa.Column("content_bytes", sa.BigInteger(), server_default="0", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_deployment_artifacts_file_count_not_negative"),
        "deployment_artifacts",
        "file_count >= 0",
    )

    # Framework detection: "auto", and settings that may be left to detection.
    op.drop_constraint(op.f("ck_projects_framework"), "projects", type_="check")
    op.create_check_constraint(
        op.f("ck_projects_framework"), "projects", _in("framework", NEW_FRAMEWORKS)
    )
    op.alter_column("projects", "output_directory", existing_type=sa.String(255), nullable=True)
    op.alter_column("projects", "node_version", existing_type=sa.String(10), nullable=True)

    # What GitHub told us about a repository.
    op.add_column("repositories", sa.Column("full_name", sa.String(length=200)))
    op.add_column("repositories", sa.Column("external_id", sa.BigInteger()))
    op.add_column("repositories", sa.Column("installation_id", sa.BigInteger()))
    op.add_column(
        "repositories",
        sa.Column("is_private", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )

    op.create_table(
        "github_accounts",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("github_user_id", sa.BigInteger(), nullable=False),
        sa.Column("login", sa.String(length=100), nullable=False),
        sa.Column("tokens_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("encryption_key_id", sa.String(length=12), nullable=False),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_github_accounts_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_github_accounts")),
        sa.UniqueConstraint("user_id", name=op.f("uq_github_accounts_user_id")),
    )
    op.create_index(
        op.f("ix_github_accounts_encryption_key_id"),
        "github_accounts",
        ["encryption_key_id"],
        unique=False,
    )

    op.create_table(
        "build_workers",
        sa.Column("id", sa.String(length=120), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("running", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_build_workers")),
    )
    op.create_index(
        op.f("ix_build_workers_last_seen_at"), "build_workers", ["last_seen_at"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_build_workers_last_seen_at"), table_name="build_workers")
    op.drop_table("build_workers")
    op.drop_index(op.f("ix_github_accounts_encryption_key_id"), table_name="github_accounts")
    op.drop_table("github_accounts")

    op.drop_column("repositories", "is_private")
    op.drop_column("repositories", "installation_id")
    op.drop_column("repositories", "external_id")
    op.drop_column("repositories", "full_name")

    op.execute("UPDATE projects SET output_directory = 'dist' WHERE output_directory IS NULL")
    op.execute("UPDATE projects SET node_version = '24' WHERE node_version IS NULL")
    op.alter_column("projects", "node_version", existing_type=sa.String(10), nullable=False)
    op.alter_column("projects", "output_directory", existing_type=sa.String(255), nullable=False)
    op.drop_constraint(op.f("ck_projects_framework"), "projects", type_="check")
    op.execute("UPDATE projects SET framework = 'other' WHERE framework = 'auto'")
    op.create_check_constraint(
        op.f("ck_projects_framework"), "projects", _in("framework", OLD_FRAMEWORKS)
    )

    op.drop_constraint(
        op.f("ck_deployment_artifacts_file_count_not_negative"),
        "deployment_artifacts",
        type_="check",
    )
    op.drop_column("deployment_artifacts", "content_bytes")
    op.drop_column("deployment_artifacts", "file_count")

    op.drop_constraint(op.f("ck_build_logs_step"), "build_logs", type_="check")
    op.drop_column("build_logs", "step")

    op.drop_constraint(op.f("ck_deployments_attempt_not_negative"), "deployments", type_="check")
    op.drop_column("deployments", "build_plan")
    op.drop_column("deployments", "cancel_requested_at")
    op.drop_column("deployments", "heartbeat_at")
    op.drop_column("deployments", "worker_id")
    op.drop_column("deployments", "attempt")
    op.drop_column("deployments", "commit_author")

    op.drop_constraint(op.f("ck_deployments_live_requires_success"), "deployments", type_="check")
    op.drop_constraint(op.f("ck_deployments_status"), "deployments", type_="check")
    op.execute("UPDATE deployments SET status = 'succeeded' WHERE status = 'ready'")
    op.execute(
        "UPDATE deployments SET status = 'building' "
        "WHERE status IN ('cloning', 'installing', 'packaging')"
    )
    op.create_check_constraint(
        op.f("ck_deployments_status"), "deployments", _in("status", OLD_STATUSES)
    )
    op.create_check_constraint(
        op.f("ck_deployments_live_requires_success"),
        "deployments",
        "NOT is_live OR status = 'succeeded'",
    )
