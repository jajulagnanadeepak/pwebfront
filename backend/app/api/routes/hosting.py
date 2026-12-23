from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from starlette.concurrency import run_in_threadpool

from app.api.deps import (
    AppSettings,
    Box,
    ClientIp,
    CurrentActor,
    Db,
    GitHub,
    OwnedProject,
    client_ip,
    ip_limit,
    user_limit,
)
from app.core.errors import ApiError
from app.schemas.api import (
    DeploymentOut,
    HostingOut,
    HostingUpdate,
    RedeployRequest,
    WebhookResult,
    WebhookSecretOut,
)
from app.services import deployments, hosting, ratelimit, webhooks

router = APIRouter()


def webhook_limit(request: Request, settings: AppSettings) -> None:
    """Deliveries are counted per project, so one noisy repository cannot crowd out others."""
    subject = request.path_params.get("project_id") or client_ip(request)
    ratelimit.hit(settings, ratelimit.WEBHOOK, subject)


@router.get("/projects/{slug}/hosting", tags=["Hosting"])
def read_hosting(project: OwnedProject, db: Db, settings: AppSettings) -> HostingOut:
    """What the project serves: its addresses, the live deployment, every route, and the
    history of production changes."""
    return hosting.present(db, project, settings)


@router.patch(
    "/projects/{slug}/hosting", tags=["Hosting"], dependencies=[user_limit(ratelimit.HOSTING)]
)
def update_hosting(
    data: HostingUpdate, project: OwnedProject, db: Db, actor: CurrentActor, settings: AppSettings
) -> HostingOut:
    """Change the subdomain, automatic publishing, the single-page-app fallback, or automatic
    deployments. A new subdomain is served, and the old one stops, within seconds."""
    hosting.update_settings(db, actor, project, data)
    return hosting.present(db, project, settings)


@router.post(
    "/projects/{slug}/hosting/offline",
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def take_offline(
    project: OwnedProject, db: Db, actor: CurrentActor, settings: AppSettings
) -> HostingOut:
    """Stop serving the project's addresses. Activate any deployment to bring it back."""
    hosting.take_offline(db, actor, project)
    return hosting.present(db, project, settings)


@router.post(
    "/projects/{slug}/redeploy",
    status_code=201,
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.DEPLOY)],
)
def redeploy(
    project: OwnedProject,
    db: Db,
    actor: CurrentActor,
    settings: AppSettings,
    github: GitHub,
    box: Box,
    data: RedeployRequest | None = None,
) -> DeploymentOut:
    """Build a commit again as a new production deployment (see the body)."""
    deployment = deployments.redeploy(
        db, actor, project, data.deployment_id if data else None, github, box
    )
    return hosting.deployment_out(deployment, settings)


@router.post(
    "/projects/{slug}/webhook/secret",
    status_code=201,
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def create_webhook_secret(
    project: OwnedProject, db: Db, actor: CurrentActor, box: Box, settings: AppSettings
) -> WebhookSecretOut:
    """Create or replace the repository webhook secret, and turn automatic deployments on.
    The secret is in this response only."""
    return webhooks.create_secret(db, actor, project, box, settings)


@router.delete(
    "/projects/{slug}/webhook/secret",
    status_code=204,
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def remove_webhook_secret(project: OwnedProject, db: Db, actor: CurrentActor) -> None:
    webhooks.remove_secret(db, actor, project)


@router.post(
    "/deployments/{deployment_id}/activate",
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def activate(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> DeploymentOut:
    """Serve this deployment at the project's addresses: promote a new one, or roll back to an
    older one. Rolling back pauses automatic publishing. The switch is atomic."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    return hosting.deployment_out(hosting.activate(db, actor, deployment), settings)


@router.post(
    "/deployments/{deployment_id}/publish",
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def publish(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> DeploymentOut:
    """Serve this deployment at its own address, unpacking its files again if needed."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    return hosting.deployment_out(hosting.publish(db, actor, deployment), settings)


@router.post(
    "/deployments/{deployment_id}/unpublish",
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def unpublish(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> DeploymentOut:
    """Stop serving this deployment at its own address. Refused for the live deployment."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    return hosting.deployment_out(hosting.unpublish(db, actor, deployment), settings)


@router.delete(
    "/deployments/{deployment_id}/artifact",
    status_code=204,
    tags=["Hosting"],
    dependencies=[user_limit(ratelimit.HOSTING)],
)
def delete_artifact(
    deployment_id: uuid.UUID, db: Db, actor: CurrentActor, settings: AppSettings
) -> None:
    """Delete the deployment's stored files. Refused for the live deployment. The record and
    its logs stay."""
    deployment = deployments.get_deployment(db, actor, deployment_id)
    hosting.delete_artifact(db, actor, deployment, settings)


# Webhooks. No session: GitHub authenticates with the signature.


async def _delivery(request: Request, event: str | None, delivery_id: str | None) -> bytes:
    if not event or not delivery_id:
        raise ApiError(400, "not_github", "X-GitHub-Event and X-GitHub-Delivery are required.")
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > webhooks.MAX_BODY_BYTES:
        raise ApiError(413, "too_large", "The payload is too large.")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > webhooks.MAX_BODY_BYTES:
            raise ApiError(413, "too_large", "The payload is too large.")
    return body


GitHubEvent = Annotated[str | None, Header(alias="X-GitHub-Event")]
GitHubDelivery = Annotated[str | None, Header(alias="X-GitHub-Delivery")]
GitHubSignature = Annotated[str | None, Header(alias="X-Hub-Signature-256")]


@router.post(
    "/webhooks/github/{project_id}", tags=["Webhooks"], dependencies=[Depends(webhook_limit)]
)
async def project_webhook(
    project_id: uuid.UUID,
    request: Request,
    db: Db,
    settings: AppSettings,
    github: GitHub,
    box: Box,
    ip: ClientIp,
    event: GitHubEvent = None,
    delivery_id: GitHubDelivery = None,
    signature: GitHubSignature = None,
) -> WebhookResult:
    """A repository webhook (content type application/json, push events), signed with the
    project's secret."""
    body = await _delivery(request, event, delivery_id)
    delivery = webhooks.Delivery("project", delivery_id or "", event or "", body, ip)
    return await run_in_threadpool(
        webhooks.handle_project, db, project_id, delivery, signature, settings, github, box
    )


@router.post("/webhooks/github", tags=["Webhooks"], dependencies=[ip_limit(ratelimit.WEBHOOK)])
async def app_webhook(
    request: Request,
    db: Db,
    settings: AppSettings,
    github: GitHub,
    box: Box,
    ip: ClientIp,
    event: GitHubEvent = None,
    delivery_id: GitHubDelivery = None,
    signature: GitHubSignature = None,
) -> WebhookResult:
    """The GitHub App's webhook, signed with PWEB_GITHUB_WEBHOOK_SECRET. A push queues a
    build of every project that builds that repository's branch."""
    body = await _delivery(request, event, delivery_id)
    delivery = webhooks.Delivery("app", delivery_id or "", event or "", body, ip)
    return await run_in_threadpool(
        webhooks.handle_app, db, delivery, signature, settings, github, box
    )
