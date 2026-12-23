"""hosting: releases, publishing, live switching, subdomains, webhooks, hosting agents

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23 16:00:00.000000

Data changes on upgrade:
- every project gets a subdomain: its slug, shortened with part of its id past 50 characters.
- no deployment stays live: Phase 2 never served anything, and only sample data set is_live.
  Ready deployments that have a stored artifact get release_status "pending", so the hosting
  agent unpacks them and the newest production one of each project goes live.

Data changes on downgrade:
- hosting columns, webhook deliveries and hosting agents are dropped. Live flags are kept.
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

RELEASE_STATUSES = ("pending", "available", "failed", "removed")
TRIGGERS = ("manual", "redeploy", "webhook", "local")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    # Projects
    op.add_column("projects", sa.Column("subdomain", sa.String(length=50), nullable=True))
    op.execute(
        "UPDATE projects SET subdomain = CASE WHEN length(slug) <= 50 THEN slug "
        "ELSE rtrim(left(slug, 43), '-') || '-' || left(replace(id::text, '-', ''), 6) END"
    )
    op.alter_column("projects", "subdomain", nullable=False)
    op.create_unique_constraint(op.f("uq_projects_subdomain"), "projects", ["subdomain"])
    for name, default in (("auto_publish", "true"), ("spa_fallback", "false")):
        op.add_column(
            "projects",
            sa.Column(name, sa.Boolean(), server_default=sa.text(default), nullable=False),
        )
    op.add_column(
        "projects",
        sa.Column("auto_deploy", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("projects", sa.Column("webhook_secret_encrypted", sa.LargeBinary()))
    op.add_column("projects", sa.Column("webhook_key_id", sa.String(length=12)))

    # Deployments
    op.add_column(
        "deployments",
        sa.Column(
            "trigger", sa.String(length=32), server_default=sa.text("'manual'"), nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_deployments_trigger"), "deployments", _in("trigger", TRIGGERS)
    )
    op.add_column("deployments", sa.Column("release_status", sa.String(length=32)))
    op.create_check_constraint(
        op.f("ck_deployments_release_status"),
        "deployments",
        _in("release_status", RELEASE_STATUSES),
    )
    op.add_column("deployments", sa.Column("release_error", sa.String(length=500)))
    op.add_column(
        "deployments",
        sa.Column("is_published", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("deployments", sa.Column("published_at", sa.DateTime(timezone=True)))
    op.add_column("deployments", sa.Column("activated_at", sa.DateTime(timezone=True)))

    op.drop_constraint(op.f("ck_deployments_live_requires_success"), "deployments", type_="check")
    op.execute("UPDATE deployments SET is_live = false WHERE is_live")
    op.execute(
        "UPDATE deployments d SET release_status = 'pending' WHERE d.status = 'ready' AND EXISTS "
        "(SELECT 1 FROM deployment_artifacts a "
        "WHERE a.deployment_id = d.id AND a.kind = 'static_bundle')"
    )
    op.create_check_constraint(
        op.f("ck_deployments_live_requires_release"),
        "deployments",
        "NOT is_live OR (status = 'ready' AND release_status IS NOT NULL "
        "AND release_status = 'available' AND is_published AND environment = 'production')",
    )
    op.create_check_constraint(
        op.f("ck_deployments_published_requires_release"),
        "deployments",
        "NOT is_published OR (release_status IS NOT NULL AND release_status = 'available')",
    )
    op.create_check_constraint(
        op.f("ck_deployments_release_requires_success"),
        "deployments",
        "release_status IS NULL OR status = 'ready'",
    )

    # Hosting agents
    op.create_table(
        "hosting_agents",
        sa.Column("id", sa.String(length=120), nullable=False),
        sa.Column("hostname", sa.String(length=255), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("routes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("releases", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hosting_agents")),
    )

    # Webhook deliveries
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("delivery_id", sa.String(length=80), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("event", sa.String(length=40), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("deployment_id", sa.Uuid(), nullable=True),
        sa.Column("branch", sa.String(length=200), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("message", sa.String(length=300), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["deployment_id"],
            ["deployments.id"],
            name=op.f("fk_webhook_deliveries_deployment_id_deployments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_webhook_deliveries_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_webhook_deliveries")),
        sa.UniqueConstraint(
            "delivery_id", "project_id", name=op.f("uq_webhook_deliveries_delivery_id_project_id")
        ),
        sa.UniqueConstraint(
            "payload_sha256",
            "project_id",
            name=op.f("uq_webhook_deliveries_payload_sha256_project_id"),
        ),
    )
    op.create_index(
        "ix_webhook_deliveries_project_created",
        "webhook_deliveries",
        ["project_id", "created_at"],
    )
    op.create_index("ix_webhook_deliveries_deployment_id", "webhook_deliveries", ["deployment_id"])


def downgrade() -> None:
    op.drop_index("ix_webhook_deliveries_deployment_id", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_deliveries_project_created", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_table("hosting_agents")

    for name in ("release_requires_success", "published_requires_release", "live_requires_release"):
        op.drop_constraint(op.f(f"ck_deployments_{name}"), "deployments", type_="check")
    op.create_check_constraint(
        op.f("ck_deployments_live_requires_success"),
        "deployments",
        "NOT is_live OR status = 'ready'",
    )
    op.drop_constraint(op.f("ck_deployments_release_status"), "deployments", type_="check")
    op.drop_constraint(op.f("ck_deployments_trigger"), "deployments", type_="check")
    for column in (
        "activated_at",
        "published_at",
        "is_published",
        "release_error",
        "release_status",
        "trigger",
    ):
        op.drop_column("deployments", column)

    op.drop_constraint(op.f("uq_projects_subdomain"), "projects", type_="unique")
    for column in (
        "webhook_key_id",
        "webhook_secret_encrypted",
        "auto_deploy",
        "spa_fallback",
        "auto_publish",
        "subdomain",
    ):
        op.drop_column("projects", column)
