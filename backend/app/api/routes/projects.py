from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import AppSettings, Box, CurrentActor, Db, GitHub, OwnedProject, user_limit
from app.schemas.api import (
    DeploymentCreate,
    DeploymentOut,
    DomainCreate,
    DomainOut,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    RepositoryIn,
    VariableCreate,
    VariableOut,
    VariableUpdate,
)
from app.services import (
    artifacts,
    deployments,
    domains,
    github_accounts,
    hosting,
    projects,
    ratelimit,
    variables,
)

router = APIRouter(prefix="/projects")


@router.get("", tags=["Projects"])
def list_projects(db: Db, actor: CurrentActor, settings: AppSettings) -> list[ProjectOut]:
    return projects.present(db, projects.list_projects(db, actor), settings)


@router.post("", status_code=201, tags=["Projects"], dependencies=[user_limit(ratelimit.WRITE)])
def create_project(
    data: ProjectCreate,
    db: Db,
    actor: CurrentActor,
    settings: AppSettings,
    github: GitHub,
    box: Box,
) -> ProjectOut:
    facts = None
    if data.repository:
        facts = github_accounts.resolve_repository(db, actor.user, github, box, data.repository.url)
    return projects.present(db, [projects.create_project(db, actor, data, facts)], settings)[0]


@router.get("/{slug}", tags=["Projects"])
def read_project(project: OwnedProject, db: Db, settings: AppSettings) -> ProjectOut:
    return projects.present(db, [project], settings)[0]


@router.put("/{slug}", tags=["Projects"], dependencies=[user_limit(ratelimit.WRITE)])
def update_project(
    data: ProjectUpdate, project: OwnedProject, db: Db, actor: CurrentActor, settings: AppSettings
) -> ProjectOut:
    updated = projects.update_project(db, actor, project, data)
    return projects.present(db, [updated], settings)[0]


@router.delete(
    "/{slug}", status_code=204, tags=["Projects"], dependencies=[user_limit(ratelimit.WRITE)]
)
def delete_project(
    project: OwnedProject, db: Db, actor: CurrentActor, settings: AppSettings
) -> None:
    """Delete the project, its stored artifacts, and its sites. Its addresses stop serving
    within seconds (the hosting agent removes their routes, then their files). A running
    build stops by itself.

    Where the API cannot write the artifact store (Docker Compose mounts it read-only), the
    worker removes the files within minutes."""
    project_id = project.id
    projects.delete_project(db, actor, project)
    artifacts.remove_project(settings, project_id)


@router.put("/{slug}/repository", tags=["Repositories"], dependencies=[user_limit(ratelimit.WRITE)])
def set_repository(
    data: RepositoryIn,
    project: OwnedProject,
    db: Db,
    actor: CurrentActor,
    settings: AppSettings,
    github: GitHub,
    box: Box,
) -> ProjectOut:
    """Connect a repository. For GitHub, the platform first confirms that your account can
    see it and, for a private one, that the GitHub App is installed on it."""
    facts = github_accounts.resolve_repository(db, actor.user, github, box, data.url)
    updated = projects.set_repository(db, actor, project, data, facts)
    return projects.present(db, [updated], settings)[0]


@router.delete(
    "/{slug}/repository",
    status_code=204,
    tags=["Repositories"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def remove_repository(project: OwnedProject, db: Db, actor: CurrentActor) -> None:
    projects.remove_repository(db, actor, project)


@router.post(
    "/{slug}/deployments",
    status_code=201,
    tags=["Deployments"],
    dependencies=[user_limit(ratelimit.DEPLOY)],
)
def queue_deployment(
    data: DeploymentCreate,
    project: OwnedProject,
    db: Db,
    actor: CurrentActor,
    github: GitHub,
    box: Box,
    settings: AppSettings,
) -> DeploymentOut:
    """Queue a build. The same as POST /deployments with the project in the path."""
    deployment = deployments.queue_deployment(db, actor, project, data, github, box)
    return hosting.deployment_out(deployment, settings)


@router.get("/{slug}/variables", tags=["Environment variables"])
def list_variables(project: OwnedProject, db: Db) -> list[VariableOut]:
    return [VariableOut.model_validate(v) for v in variables.list_variables(db, project)]


@router.post(
    "/{slug}/variables",
    status_code=201,
    tags=["Environment variables"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def create_variable(
    data: VariableCreate, project: OwnedProject, db: Db, actor: CurrentActor, box: Box
) -> VariableOut:
    return VariableOut.model_validate(variables.create_variable(db, actor, project, data, box))


@router.put(
    "/{slug}/variables/{variable_id}",
    tags=["Environment variables"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def update_variable(
    variable_id: uuid.UUID,
    data: VariableUpdate,
    project: OwnedProject,
    db: Db,
    actor: CurrentActor,
    box: Box,
) -> VariableOut:
    variable = variables.get_variable(db, project, variable_id)
    updated = variables.update_variable(db, actor, project, variable, data.value, box)
    return VariableOut.model_validate(updated)


@router.delete(
    "/{slug}/variables/{variable_id}",
    status_code=204,
    tags=["Environment variables"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def delete_variable(
    variable_id: uuid.UUID, project: OwnedProject, db: Db, actor: CurrentActor
) -> None:
    variable = variables.get_variable(db, project, variable_id)
    variables.delete_variable(db, actor, project, variable)


@router.get("/{slug}/domains", tags=["Domains"])
def list_domains(project: OwnedProject, db: Db) -> list[DomainOut]:
    return [domains.present(d) for d in domains.list_domains(db, project)]


@router.post(
    "/{slug}/domains", status_code=201, tags=["Domains"], dependencies=[user_limit(ratelimit.WRITE)]
)
def add_domain(
    data: DomainCreate, project: OwnedProject, db: Db, actor: CurrentActor, settings: AppSettings
) -> DomainOut:
    return domains.present(domains.add_domain(db, actor, project, data.hostname, settings))


@router.post(
    "/{slug}/domains/{domain_id}/verify",
    tags=["Domains"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def verify_domain(
    domain_id: uuid.UUID,
    project: OwnedProject,
    db: Db,
    actor: CurrentActor,
    lookup: Annotated[domains.TxtLookup, Depends(domains.get_txt_lookup)],
) -> DomainOut:
    """Look up the TXT record and mark the domain verified when it matches."""
    domain = domains.get_domain(db, project, domain_id)
    return domains.present(domains.verify_domain(db, actor, project, domain, lookup))


@router.delete(
    "/{slug}/domains/{domain_id}",
    status_code=204,
    tags=["Domains"],
    dependencies=[user_limit(ratelimit.WRITE)],
)
def remove_domain(domain_id: uuid.UUID, project: OwnedProject, db: Db, actor: CurrentActor) -> None:
    domains.remove_domain(db, actor, project, domains.get_domain(db, project, domain_id))
