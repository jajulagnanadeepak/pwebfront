from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    false,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdMixin, TimestampMixin, enum_column
from app.models.enums import DomainStatus, Environment, Framework, RepositoryProvider

if TYPE_CHECKING:
    from app.models.deployment import Deployment
    from app.models.user import User


class Project(IdMixin, TimestampMixin, Base):
    __tablename__ = "projects"

    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(80))
    slug: Mapped[str] = mapped_column(String(63), unique=True)
    framework: Mapped[Framework] = mapped_column(enum_column(Framework, "framework"))
    install_command: Mapped[str | None] = mapped_column(String(500))
    build_command: Mapped[str | None] = mapped_column(String(500))
    # With framework "auto", an empty value means "detect it"; a set value overrides detection.
    output_directory: Mapped[str | None] = mapped_column(String(255))
    node_version: Mapped[str | None] = mapped_column(String(10))
    # True only for rows made by the development seed command. The UI labels them.
    is_fixture: Mapped[bool] = mapped_column(server_default=false(), default=False)

    # Hosting. The project is served at <subdomain>.<PWEB_SITES_DOMAIN>, and each published
    # deployment at <subdomain>--<number>.<PWEB_SITES_DOMAIN>.
    subdomain: Mapped[str] = mapped_column(String(50), unique=True)
    # A successful production build goes live by itself, unless an older one is pinned.
    auto_publish: Mapped[bool] = mapped_column(server_default=true(), default=True)
    # Serve index.html for paths with no file, for single-page apps with client-side routing.
    spa_fallback: Mapped[bool] = mapped_column(server_default=false(), default=False)
    # Pushes to the default branch, delivered by a GitHub webhook, queue a production build.
    auto_deploy: Mapped[bool] = mapped_column(server_default=false(), default=False)
    # The project's own webhook secret, sealed like variables. Never returned after creation.
    webhook_secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    webhook_key_id: Mapped[str | None] = mapped_column(String(12))

    owner: Mapped[User] = relationship(back_populates="projects")
    repository: Mapped[Repository | None] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    deployments: Mapped[list[Deployment]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    environment_variables: Mapped[list[EnvironmentVariable]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )
    domains: Mapped[list[Domain]] = relationship(
        back_populates="project", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def webhook_context(self) -> str:
        return f"project_webhook:{self.id}"


class Repository(IdMixin, TimestampMixin, Base):
    __tablename__ = "repositories"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), unique=True
    )
    provider: Mapped[RepositoryProvider] = mapped_column(
        enum_column(RepositoryProvider, "provider")
    )
    url: Mapped[str] = mapped_column(String(500))
    default_branch: Mapped[str] = mapped_column(String(200))
    root_directory: Mapped[str] = mapped_column(String(255), server_default=".")
    # Filled in when GitHub confirms the repository. installation_id lets the worker ask the
    # GitHub App for a short-lived, read-only token for this one repository.
    full_name: Mapped[str | None] = mapped_column(String(200))
    external_id: Mapped[int | None] = mapped_column(BigInteger)
    installation_id: Mapped[int | None] = mapped_column(BigInteger)
    is_private: Mapped[bool] = mapped_column(server_default=false(), default=False)

    project: Mapped[Project] = relationship(back_populates="repository")

    @property
    def github_app_access(self) -> bool:
        return self.installation_id is not None


class EnvironmentVariable(IdMixin, TimestampMixin, Base):
    __tablename__ = "environment_variables"
    __table_args__ = (UniqueConstraint("project_id", "environment", "key"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(128))
    environment: Mapped[Environment] = mapped_column(enum_column(Environment, "environment"))
    value_encrypted: Mapped[bytes] = mapped_column(LargeBinary)
    encryption_key_id: Mapped[str] = mapped_column(String(12), index=True)

    project: Mapped[Project] = relationship(back_populates="environment_variables")

    @property
    def encryption_context(self) -> str:
        return f"environment_variable:{self.id}"


class Domain(IdMixin, TimestampMixin, Base):
    __tablename__ = "domains"
    __table_args__ = (
        UniqueConstraint("project_id", "hostname"),
        # Anyone may claim a hostname, but only one project can hold it once verified.
        Index(
            "uq_domains_verified_hostname",
            "hostname",
            unique=True,
            postgresql_where=text("status = 'verified'"),
        ),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    hostname: Mapped[str] = mapped_column(String(253))
    status: Mapped[DomainStatus] = mapped_column(
        enum_column(DomainStatus, "status"), server_default=DomainStatus.PENDING.value
    )
    verification_token: Mapped[str] = mapped_column(String(64))
    last_checked_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(String(300))
    verified_at: Mapped[datetime | None]

    project: Mapped[Project] = relationship(back_populates="domains")
