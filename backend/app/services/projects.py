from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Sequence
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, joinedload

from app.core.config import Settings
from app.core.errors import ApiError, not_found
from app.models import Deployment, Project, Repository
from app.models.enums import RepositoryProvider
from app.schemas.api import (
    DeploymentRef,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    RepositoryIn,
    RepositoryOut,
)
from app.schemas.validators import RESERVED_SUBDOMAINS
from app.services import hosting
from app.services.audit import Actor, record
from app.services.github_accounts import RepositoryFacts

RECENT_BUILDS = 24
# The slug is also the first subdomain, so it avoids the names subdomains may not take.
RESERVED_SLUGS = RESERVED_SUBDOMAINS
_PROVIDERS = {
    "github.com": RepositoryProvider.GITHUB,
    "gitlab.com": RepositoryProvider.GITLAB,
    "bitbucket.org": RepositoryProvider.BITBUCKET,
}


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")[:50].strip("-") or "project"


_GITHUB_FIELDS = ("full_name", "external_id", "installation_id", "is_private")


def _repository(data: RepositoryIn, facts: RepositoryFacts | None = None) -> Repository:
    """A repository row. `facts` come from GitHub when it confirmed the user can see it."""
    provider = _PROVIDERS.get(urlsplit(data.url).hostname or "", RepositoryProvider.OTHER)
    # Always set every GitHub field: replacing a private repository must not leave its
    # installation behind, or builds could read the old repository's access for a new URL.
    if facts:
        github = {name: getattr(facts, name) for name in _GITHUB_FIELDS}
    else:
        github = {"full_name": None, "external_id": None, "installation_id": None}
        github["is_private"] = False
    return Repository(provider=provider, **data.model_dump(), **github)


def get_project(db: Session, actor: Actor, slug: str) -> Project:
    """Load a project the actor owns. Someone else's project looks like a missing one."""
    project = db.scalar(
        select(Project)
        .options(joinedload(Project.repository))
        .where(Project.slug == slug, Project.owner_id == actor.user.id)
    )
    if project is None:
        raise not_found("Project")
    return project


def list_projects(db: Session, actor: Actor) -> Sequence[Project]:
    return db.scalars(
        select(Project)
        .options(joinedload(Project.repository))
        .where(Project.owner_id == actor.user.id)
        .order_by(Project.updated_at.desc(), Project.id)
    ).all()


def create_project(
    db: Session, actor: Actor, data: ProjectCreate, facts: RepositoryFacts | None = None
) -> Project:
    base = slugify(data.name)
    slug = f"{base}-app" if base in RESERVED_SLUGS else base
    values = data.model_dump(exclude={"repository"})
    for _ in range(5):
        # The slug doubles as the subdomain: at most 50 characters and never "--".
        project = Project(owner_id=actor.user.id, slug=slug, subdomain=slug, **values)
        project.repository = _repository(data.repository, facts) if data.repository else None
        try:
            with db.begin_nested():
                db.add(project)
        except IntegrityError:
            slug = f"{base[:43].rstrip('-')}-{secrets.token_hex(3)}"
            continue
        record(db, "project.created", f"Created {project.name}", actor=actor, project=project)
        db.commit()
        db.refresh(project)
        return project
    raise ApiError(409, "slug_unavailable", "Could not reserve an address. Try another name.")


def update_project(db: Session, actor: Actor, project: Project, data: ProjectUpdate) -> Project:
    for field, value in data.model_dump().items():
        setattr(project, field, value)
    summary = f"Updated the settings of {project.name}"
    record(db, "project.updated", summary, actor=actor, project=project)
    db.commit()
    db.refresh(project)
    return project


def delete_project(db: Session, actor: Actor, project: Project) -> None:
    summary = f"Deleted {project.name}"
    record(db, "project.deleted", summary, actor=actor, slug=project.slug)
    db.delete(project)
    # Its routes and releases go with it: the hosting agent sees they are no longer wanted.
    hosting.notify(db)
    db.commit()


def set_repository(
    db: Session,
    actor: Actor,
    project: Project,
    data: RepositoryIn,
    facts: RepositoryFacts | None = None,
) -> Project:
    replacement = _repository(data, facts)
    if project.repository is None:
        project.repository = replacement
    else:
        for field in ("provider", "url", "default_branch", "root_directory", *_GITHUB_FIELDS):
            setattr(project.repository, field, getattr(replacement, field))
    summary = f"Connected {data.url} to {project.name}"
    record(db, "repository.connected", summary, actor=actor, project=project)
    db.commit()
    db.refresh(project)
    return project


def remove_repository(db: Session, actor: Actor, project: Project) -> None:
    if project.repository is None:
        return
    project.repository = None
    summary = f"Disconnected the repository from {project.name}"
    record(db, "repository.removed", summary, actor=actor, project=project)
    db.commit()


def recent_builds(
    db: Session, project_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[Deployment]]:
    """The newest deployments of each project, read with one query."""
    position = func.row_number().over(
        partition_by=Deployment.project_id, order_by=Deployment.number.desc()
    )
    ranked = (
        select(Deployment, position.label("position"))
        .where(Deployment.project_id.in_(project_ids))
        .subquery()
    )
    deployment = aliased(Deployment, ranked)
    rows = db.scalars(
        select(deployment)
        .where(ranked.c.position <= RECENT_BUILDS)
        .order_by(deployment.project_id, deployment.number.desc())
    )
    grouped: dict[uuid.UUID, list[Deployment]] = defaultdict(list)
    for row in rows:
        grouped[row.project_id].append(row)
    return grouped


def present(db: Session, projects: Sequence[Project], settings: Settings) -> list[ProjectOut]:
    ids = [project.id for project in projects]
    builds = recent_builds(db, ids) if ids else {}
    live = {
        deployment.project_id: deployment
        for deployment in db.scalars(
            select(Deployment).where(Deployment.project_id.in_(ids), Deployment.is_live.is_(True))
        )
    }
    computed = {
        "repository",
        "default_hostname",
        "production_url",
        "production_http_url",
        "is_live",
        "live_deployment",
        "recent_builds",
    }
    out = []
    for project in projects:
        host = hosting.production_hostname(project, settings)
        current = live.get(project.id)
        out.append(
            ProjectOut(
                **{
                    name: getattr(project, name)
                    for name in ProjectOut.model_fields
                    if name not in computed
                },
                repository=(
                    RepositoryOut.model_validate(project.repository) if project.repository else None
                ),
                default_hostname=host,
                production_url=settings.site_url(host),
                production_http_url=settings.site_url(host, https=False),
                is_live=current is not None,
                live_deployment=DeploymentRef.model_validate(current) if current else None,
                recent_builds=[DeploymentRef.model_validate(b) for b in builds.get(project.id, [])],
            )
        )
    return out
