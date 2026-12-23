import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import func, inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.core.config import get_settings
from app.core.crypto import SecretBox
from app.db.session import get_engine, get_sessionmaker
from app.models import (
    AuditEvent,
    BuildLog,
    Deployment,
    DeploymentArtifact,
    Domain,
    EnvironmentVariable,
    Project,
    User,
)
from app.models.enums import (
    ArtifactKind,
    DeploymentStatus,
    DomainStatus,
    Environment,
    Framework,
    LogStream,
    ReleaseStatus,
)
from app.schemas.api import DeploymentCreate
from app.services.audit import Actor
from app.services.deployments import queue_deployment
from app.services.github import GitHubClient
from app.services.projects import get_project
from app.services.variables import rotate_keys

TABLES = {
    "users",
    "github_accounts",
    "build_workers",
    "projects",
    "repositories",
    "deployments",
    "build_logs",
    "environment_variables",
    "domains",
    "deployment_artifacts",
    "audit_events",
    "webhook_deliveries",
    "user_sessions",
    "rate_limits",
}


def make_project(db, slug="site") -> Project:
    user = User(email=f"{slug}@example.com", full_name="A", password_hash="x")
    project = Project(
        owner=user,
        name=slug,
        slug=slug,
        subdomain=slug,
        framework=Framework.VITE,
        output_directory="dist",
        node_version="24",
    )
    db.add(project)
    db.commit()
    return project


def deployment(project, number, status=DeploymentStatus.READY, **extra) -> Deployment:
    extra.setdefault("environment", Environment.PRODUCTION)
    return Deployment(project_id=project.id, number=number, status=status, branch="main", **extra)


def rejected(db, *rows) -> bool:
    db.add_all(rows)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return True
    return False


def test_every_required_table_exists_with_timestamps():
    inspector = inspect(get_engine())
    assert set(inspector.get_table_names()) >= TABLES
    # Rate-limit windows are counters with their own start and end, not records.
    for table in TABLES - {"rate_limits"}:
        assert "created_at" in {c["name"] for c in inspector.get_columns(table)}


def test_every_foreign_key_is_indexed():
    inspector = inspect(get_engine())
    for table in TABLES:
        leading = {i["column_names"][0] for i in inspector.get_indexes(table)}
        leading |= {u["column_names"][0] for u in inspector.get_unique_constraints(table)}
        for key in inspector.get_foreign_keys(table):
            assert key["constrained_columns"][0] in leading, (table, key)


def test_models_match_the_migrations():
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    command.check(config)


def test_migrations_can_be_reversed():
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    try:
        command.downgrade(config, "base")
        assert not TABLES & set(inspect(get_engine()).get_table_names())
    finally:
        command.upgrade(config, "head")
    with get_engine().connect() as connection:
        assert MigrationContext.configure(connection).get_current_revision() == "0004"


SERVED = {"release_status": ReleaseStatus.AVAILABLE, "is_published": True}


def test_deployment_constraints(db):
    project = make_project(db)
    now = datetime.now(UTC)
    assert not rejected(db, deployment(project, 1, is_live=True, **SERVED))
    assert rejected(db, deployment(project, 1))
    # One live deployment per project.
    assert rejected(db, deployment(project, 2, is_live=True, **SERVED))
    assert rejected(db, deployment(project, 2, DeploymentStatus.FAILED, is_live=True))
    earlier = now - timedelta(minutes=1)
    assert rejected(db, deployment(project, 2, started_at=now, finished_at=earlier))
    assert not rejected(db, deployment(project, 2, DeploymentStatus.QUEUED))
    assert rejected(db, deployment(project, 3, DeploymentStatus.QUEUED))
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE deployments SET status = 'exploded'"))


def test_only_a_served_production_release_can_be_live(db):
    project = make_project(db)
    unpublished = {"release_status": ReleaseStatus.AVAILABLE}
    assert rejected(db, deployment(project, 1, is_live=True))  # not unpacked
    assert rejected(db, deployment(project, 1, is_live=True, **unpublished))
    for status in (ReleaseStatus.PENDING, ReleaseStatus.FAILED, ReleaseStatus.REMOVED):
        assert rejected(
            db, deployment(project, 1, is_live=True, is_published=True, release_status=status)
        )
    assert rejected(
        db, deployment(project, 1, is_live=True, environment=Environment.PREVIEW, **SERVED)
    )
    # Published means unpacked; a release exists only for a successful build.
    assert rejected(db, deployment(project, 1, is_published=True))
    assert rejected(
        db, deployment(project, 1, DeploymentStatus.FAILED, release_status=ReleaseStatus.PENDING)
    )
    assert not rejected(db, deployment(project, 1, **SERVED))
    with pytest.raises(IntegrityError):
        db.execute(text("UPDATE deployments SET release_status = 'gone'"))


def test_subdomains_are_unique(db):
    make_project(db, "one")
    user = User(email="two@example.com", full_name="B", password_hash="x")
    clash = Project(owner=user, name="two", slug="two", subdomain="one", framework=Framework.VITE)
    assert rejected(db, clash)


def test_email_must_be_lowercase(db):
    assert rejected(db, User(email="A@example.com", full_name="A", password_hash="x"))


def test_deleting_a_project_removes_its_rows_but_keeps_the_audit_trail(db):
    project = make_project(db)
    row = deployment(project, 1)
    row.logs = [BuildLog(sequence=0, stream=LogStream.STDOUT, message="hi")]
    row.artifacts = [
        DeploymentArtifact(
            kind=ArtifactKind.STATIC_BUNDLE, storage_path="a", size_bytes=1, sha256="0" * 64
        )
    ]
    domain = Domain(
        project_id=project.id,
        hostname="a.example.com",
        status=DomainStatus.PENDING,
        verification_token="t",
    )
    event = AuditEvent(project_id=project.id, action="x", summary="x")
    db.add_all([row, domain, event])
    db.commit()
    db.execute(text("DELETE FROM projects"))
    db.commit()
    for model in (Deployment, BuildLog, DeploymentArtifact, Domain):
        assert db.scalar(select(func.count()).select_from(model)) == 0
    assert db.scalar(select(func.count()).where(AuditEvent.project_id.is_(None))) == 1


def test_key_rotation(db):
    project = make_project(db)
    old, new = SecretBox(b"o" * 32), SecretBox(b"n" * 32, [b"o" * 32])
    variable = EnvironmentVariable(
        id=uuid.uuid4(), project_id=project.id, key="A", environment=Environment.PREVIEW
    )
    blob, key_id = old.encrypt("value", variable.encryption_context)
    variable.value_encrypted, variable.encryption_key_id = blob, key_id
    db.add(variable)
    db.commit()
    assert rotate_keys(db, new) == 1
    assert rotate_keys(db, new) == 0
    db.refresh(variable)
    only_new = SecretBox(b"n" * 32)
    args = (variable.value_encrypted, variable.encryption_key_id, variable.encryption_context)
    assert only_new.decrypt(*args) == "value"


def test_concurrent_requests_get_distinct_numbers(client, project, github):
    results: list[int] = []

    def queue(environment: Environment) -> None:
        with get_sessionmaker()() as db:
            actor = Actor(db.scalar(select(User)))
            owned = get_project(db, actor, "storefront")
            data = DeploymentCreate(environment=environment)
            client = GitHubClient(get_settings(), transport=github.transport)
            box = SecretBox.from_settings(get_settings())
            results.append(queue_deployment(db, actor, owned, data, client, box).number)

    threads = [threading.Thread(target=queue, args=(env,)) for env in Environment]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results) == [1, 2]
