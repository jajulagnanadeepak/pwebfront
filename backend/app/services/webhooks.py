"""GitHub push webhooks: a push to a project's branch queues a production build.

Two ways in, one handler:
- POST /api/webhooks/github/{project id}: a repository webhook, signed with the project's own
  secret (created in the dashboard, shown once, stored sealed like variables).
- POST /api/webhooks/github: the GitHub App's webhook, signed with PWEB_GITHUB_WEBHOOK_SECRET.
  One push can match several projects that build from the same repository.

Each delivery is checked in this order, and stops at the first failure:
1. Signature: HMAC-SHA256 of the raw body (X-Hub-Signature-256), compared in constant time.
2. Event: `ping` is answered, `push` is handled, anything else is ignored.
3. Age: the signed `repository.pushed_at` must be within PWEB_WEBHOOK_MAX_AGE_SECONDS.
4. Repository and branch: the payload's repository must be the project's (GitHub id when
   known, else its address), and the ref its default branch. Branch deletions are ignored.
5. Replay and duplicates: the delivery id and the SHA-256 of the signed body are unique per
   project in `webhook_deliveries`. GitHub signs the body, so a replayed delivery has the same
   body even under a new delivery id, and is recognised. Rows are kept 30 days, longer than
   the age limit, so an older replay is refused by its age instead.
6. The commit: the branch's head is asked of GitHub (deliveries can arrive out of order, and
   the newest commit is what should be live); if GitHub cannot be reached, the pushed commit.
   If that commit is already queued, building or live, nothing new is queued.
7. Queue: a production deployment, trigger `webhook`. If one is already waiting, it is moved
   to the newest commit instead (coalesced), so bursts of pushes build once.

The build then goes live by the usual rule: only if it succeeds, and only if nothing newer is
live. A failed build never replaces the working site.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import Settings
from app.core.crypto import DecryptionError, SecretBox
from app.core.errors import ApiError
from app.models import Deployment, Project, Repository, WebhookDelivery
from app.models.enums import (
    ACTIVE_STATUSES,
    DeploymentStatus,
    DeploymentTrigger,
    Environment,
    RepositoryProvider,
)
from app.schemas.api import DeploymentCreate, WebhookResult, WebhookSecretOut
from app.services import deployments
from app.services.audit import Actor, record
from app.services.github import CommitInfo, GitHubClient

MAX_BODY_BYTES = 5 * 1024 * 1024
ZERO_SHA = "0" * 40


class Rejected(Exception):
    """The delivery is not acted on. Recorded, and answered with 2xx so GitHub does not
    retry something that will never succeed."""

    def __init__(self, outcome: str, message: str) -> None:
        super().__init__(message)
        self.outcome = outcome
        self.message = message


def signature_valid(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def sign(secret: str, body: bytes) -> str:
    """The header value GitHub would send. Used by tests and the delivery simulator."""
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Push:
    repository_id: int | None
    full_name: str
    html_url: str
    ref: str
    after: str
    deleted: bool
    pushed_at: int | None
    message: str
    author: str | None

    @property
    def branch(self) -> str | None:
        return self.ref.removeprefix("refs/heads/") if self.ref.startswith("refs/heads/") else None


def parse_push(payload: Any) -> Push:
    try:
        repository = payload["repository"]
        head = payload.get("head_commit") or {}
        pushed_at = repository.get("pushed_at")
        return Push(
            repository_id=repository.get("id"),
            full_name=str(repository.get("full_name") or ""),
            html_url=str(repository.get("html_url") or ""),
            ref=str(payload["ref"]),
            after=str(payload.get("after") or ""),
            deleted=bool(payload.get("deleted")) or payload.get("after") == ZERO_SHA,
            pushed_at=pushed_at if isinstance(pushed_at, int) else None,
            message=str(head.get("message") or "")[:500],
            author=((head.get("author") or {}).get("name") or None),
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise ApiError(400, "bad_payload", "This is not a GitHub push payload.") from exc


def _same_repository(repository: Repository, push: Push) -> bool:
    if repository.provider != RepositoryProvider.GITHUB:
        return False
    if repository.external_id is not None and push.repository_id is not None:
        return repository.external_id == push.repository_id
    return repository.url.lower().rstrip("/") == push.html_url.lower().rstrip("/")


# Secrets


def create_secret(
    db: Session, actor: Actor, project: Project, box: SecretBox, settings: Settings
) -> WebhookSecretOut:
    """Make (or replace) the project's webhook secret and turn automatic deployments on."""
    if project.repository is None:
        raise ApiError(409, "repository_required", "Connect a repository first.")
    secret = secrets.token_urlsafe(32)
    sealed, key_id = box.encrypt(secret, project.webhook_context)
    replaced = project.webhook_secret_encrypted is not None
    project.webhook_secret_encrypted, project.webhook_key_id = sealed, key_id
    project.auto_deploy = True
    verb = "Replaced" if replaced else "Created"
    record(
        db,
        "hosting.webhook_secret",
        f"{verb} the webhook secret of {project.name}",
        actor=actor,
        project=project,
    )
    db.commit()
    return WebhookSecretOut(
        url=f"{settings.public_url}/api/webhooks/github/{project.id}", secret=secret
    )


def remove_secret(db: Session, actor: Actor, project: Project) -> None:
    if project.webhook_secret_encrypted is None:
        return
    project.webhook_secret_encrypted = project.webhook_key_id = None
    record(
        db,
        "hosting.webhook_removed",
        f"Removed the webhook secret of {project.name}",
        actor=actor,
        project=project,
    )
    db.commit()


def rotate_secrets(db: Session, box: SecretBox) -> int:
    count = 0
    for project in db.scalars(
        select(Project).where(
            Project.webhook_secret_encrypted.is_not(None), Project.webhook_key_id != box.primary_id
        )
    ):
        value = project_secret(project, box)
        if value is None:
            continue
        project.webhook_secret_encrypted, project.webhook_key_id = box.encrypt(
            value, project.webhook_context
        )
        count += 1
    db.commit()
    return count


def project_secret(project: Project, box: SecretBox) -> str | None:
    if project.webhook_secret_encrypted is None or project.webhook_key_id is None:
        return None
    try:
        return box.decrypt(
            project.webhook_secret_encrypted, project.webhook_key_id, project.webhook_context
        )
    except DecryptionError:
        return None


# Deliveries


@dataclass(frozen=True)
class Delivery:
    source: str  # "project" or "app"
    delivery_id: str
    event: str
    body: bytes
    ip_address: str | None

    @property
    def payload_sha256(self) -> str:
        return hashlib.sha256(self.body).hexdigest()


def load_project(db: Session, project_id: uuid.UUID) -> Project | None:
    return db.scalar(
        select(Project)
        .options(joinedload(Project.repository), joinedload(Project.owner))
        .where(Project.id == project_id)
    )


def _check(project: Project, push: Push, settings: Settings) -> str:
    """The branch to build, or Rejected."""
    repository = project.repository
    if project.is_fixture or repository is None:
        raise Rejected("ignored", "The project has no repository to build.")
    if not _same_repository(repository, push):
        raise Rejected("ignored", f"{push.full_name} is not this project's repository.")
    if push.branch is None:
        raise Rejected("ignored", f"{push.ref} is not a branch.")
    if push.branch != repository.default_branch:
        raise Rejected("ignored", f"Only pushes to {repository.default_branch} deploy.")
    if push.deleted:
        raise Rejected("ignored", "The branch was deleted.")
    if not project.auto_deploy:
        raise Rejected("ignored", "Automatic deployments are turned off for this project.")
    return push.branch


def _too_old(push: Push, settings: Settings) -> bool:
    if push.pushed_at is None:
        return False
    return time.time() - push.pushed_at > settings.webhook_max_age_seconds


def _commit(
    db: Session,
    actor: Actor,
    project: Project,
    branch: str,
    push: Push,
    github: GitHubClient,
    box: SecretBox,
) -> CommitInfo:
    try:
        head = deployments._resolve_commit(db, actor, project, branch, github, box)
    except ApiError as exc:
        raise Rejected("ignored", f"GitHub refused the branch: {exc.message}") from exc
    if head is not None:
        return head
    if not push.after or push.after == ZERO_SHA:
        raise Rejected("ignored", "The push names no commit.")
    return CommitInfo(
        sha=push.after, message=push.message, author=push.author, committed_at=None, url=None
    )


def _already_handled(db: Session, project: Project, sha: str) -> Deployment | None:
    return db.scalar(
        select(Deployment).where(
            Deployment.project_id == project.id,
            Deployment.commit_sha == sha,
            Deployment.environment == Environment.PRODUCTION,
            or_(
                Deployment.status.in_([DeploymentStatus.QUEUED, *ACTIVE_STATUSES]),
                Deployment.is_live.is_(True),
            ),
        )
    )


def _remember(
    db: Session,
    project: Project,
    delivery: Delivery,
    push: Push | None,
    outcome: str,
    message: str,
    deployment_id: uuid.UUID | None = None,
    commit: str | None = None,
) -> None:
    db.add(
        WebhookDelivery(
            delivery_id=delivery.delivery_id[:80],
            payload_sha256=delivery.payload_sha256,
            source=delivery.source,
            event=delivery.event[:40],
            project_id=project.id,
            deployment_id=deployment_id,
            branch=push.branch if push else None,
            commit_sha=commit or (push.after if push else None),
            outcome=outcome,
            message=message[:300],
        )
    )


def _seen(db: Session, project: Project, delivery: Delivery) -> bool:
    return bool(
        db.scalar(
            select(WebhookDelivery.id).where(
                WebhookDelivery.project_id == project.id,
                or_(
                    WebhookDelivery.delivery_id == delivery.delivery_id[:80],
                    WebhookDelivery.payload_sha256 == delivery.payload_sha256,
                ),
            )
        )
    )


def deliver_push(
    db: Session,
    project: Project,
    delivery: Delivery,
    push: Push,
    settings: Settings,
    github: GitHubClient,
    box: SecretBox,
) -> dict[str, Any]:
    """Apply one push to one project. Returns what happened, for the response and the log."""
    result: dict[str, Any] = {"project": project.slug}
    if _seen(db, project, delivery):
        result.update(outcome="duplicate", message="This delivery was already handled.")
        return result
    actor = Actor(project.owner, delivery.ip_address)
    try:
        if _too_old(push, settings):
            raise Rejected("ignored", "The push is older than the webhook age limit.")
        branch = _check(project, push, settings)
        commit = _commit(db, actor, project, branch, push, github, box)
        existing = _already_handled(db, project, commit.sha)
        if existing is not None:
            raise Rejected(
                "duplicate", f"Commit {commit.sha[:7]} is already deployment {existing.number}."
            )
    except Rejected as exc:
        try:
            _remember(db, project, delivery, push, exc.outcome, exc.message)
            db.commit()
        except IntegrityError:
            db.rollback()
            exc = Rejected("duplicate", "This delivery was already handled.")
        result.update(outcome=exc.outcome, message=exc.message)
        return result

    data = DeploymentCreate(environment=Environment.PRODUCTION, branch=branch)
    # The delivery row and the deployment commit together: if either fails, neither stays.
    _remember(
        db, project, delivery, push, "queued", "Queued a production build.", commit=commit.sha
    )
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        result.update(outcome="duplicate", message="This delivery was already handled.")
        return result
    try:
        deployment = deployments.queue_deployment(
            db, actor, project, data, github, box, trigger=DeploymentTrigger.WEBHOOK, commit=commit
        )
    except ApiError as exc:
        if exc.code != "already_queued":
            raise
        return _coalesce(db, project, delivery, push, commit, result)
    db.execute(
        update(WebhookDelivery)
        .where(
            WebhookDelivery.project_id == project.id,
            WebhookDelivery.payload_sha256 == delivery.payload_sha256,
        )
        .values(deployment_id=deployment.id)
    )
    db.commit()
    result.update(
        outcome="queued",
        message=f"Queued deployment {deployment.number} of {commit.sha[:7]}.",
        deployment_id=str(deployment.id),
        deployment_number=deployment.number,
    )
    return result


def _coalesce(
    db: Session,
    project: Project,
    delivery: Delivery,
    push: Push,
    commit: CommitInfo,
    result: dict[str, Any],
) -> dict[str, Any]:
    """A production build is already waiting: build the newest commit in it instead."""
    waiting = db.execute(
        update(Deployment)
        .where(
            Deployment.project_id == project.id,
            Deployment.environment == Environment.PRODUCTION,
            Deployment.status == DeploymentStatus.QUEUED,
        )
        .values(commit_sha=commit.sha, commit_message=commit.message, commit_author=commit.author)
        .returning(Deployment.id, Deployment.number)
    ).first()
    if waiting is None:
        db.rollback()
        result.update(outcome="ignored", message="A build started meanwhile; push again.")
        return result
    message = f"Deployment {waiting.number} was waiting; it now builds {commit.sha[:7]}."
    _remember(db, project, delivery, push, "coalesced", message, waiting.id, commit.sha)
    record(db, "deployment.coalesced", message, project=project, commit=commit.sha)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        result.update(outcome="duplicate", message="This delivery was already handled.")
        return result
    result.update(
        outcome="coalesced",
        message=message,
        deployment_id=str(waiting.id),
        deployment_number=waiting.number,
    )
    return result


def parse_body(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(
            400, "bad_payload", "The body must be JSON (content type application/json)."
        ) from exc


def handle_project(
    db: Session,
    project_id: uuid.UUID,
    delivery: Delivery,
    signature: str | None,
    settings: Settings,
    github: GitHubClient,
    box: SecretBox,
) -> WebhookResult:
    project = load_project(db, project_id)
    secret = project_secret(project, box) if project else None
    # Unknown projects and projects without a secret answer like a bad signature: nothing
    # tells a caller which projects exist.
    if project is None or secret is None or not signature_valid(secret, delivery.body, signature):
        raise ApiError(401, "bad_signature", "The signature does not match.")
    if delivery.event == "ping":
        return WebhookResult(outcome="pong", message="Webhook connected.")
    if delivery.event != "push":
        return WebhookResult(outcome="ignored", message=f"{delivery.event} events are ignored.")
    push = parse_push(parse_body(delivery.body))
    outcome = deliver_push(db, project, delivery, push, settings, github, box)
    return WebhookResult(
        outcome=outcome["outcome"], message=outcome["message"], deliveries=[outcome]
    )


def handle_app(
    db: Session,
    delivery: Delivery,
    signature: str | None,
    settings: Settings,
    github: GitHubClient,
    box: SecretBox,
) -> WebhookResult:
    secret = settings.github_webhook_secret.get_secret_value()
    if not secret:
        raise ApiError(404, "not_found", "The GitHub App webhook is not configured.")
    if not signature_valid(secret, delivery.body, signature):
        raise ApiError(401, "bad_signature", "The signature does not match.")
    if delivery.event == "ping":
        return WebhookResult(outcome="pong", message="Webhook connected.")
    if delivery.event != "push":
        return WebhookResult(outcome="ignored", message=f"{delivery.event} events are ignored.")
    push = parse_push(parse_body(delivery.body))
    matches = (
        db.scalars(
            select(Project)
            .join(Project.repository)
            .options(joinedload(Project.repository), joinedload(Project.owner))
            .where(
                Repository.provider == RepositoryProvider.GITHUB,
                or_(
                    Repository.external_id == push.repository_id,
                    func.lower(Repository.url) == push.html_url.lower().rstrip("/"),
                ),
            )
            .order_by(Project.created_at)
        )
        .unique()
        .all()
    )
    results = [
        deliver_push(db, project, delivery, push, settings, github, box) for project in matches
    ]
    if not results:
        return WebhookResult(outcome="ignored", message=f"No project builds {push.full_name}.")
    queued = sum(1 for item in results if item["outcome"] in {"queued", "coalesced"})
    return WebhookResult(
        outcome="queued" if queued else results[0]["outcome"],
        message=f"{queued} of {len(results)} projects queued a build.",
        deliveries=results,
    )
