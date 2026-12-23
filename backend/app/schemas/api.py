"""Request and response bodies."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationInfo, field_validator

from app.models.enums import (
    ArtifactKind,
    BuildStep,
    DeploymentStatus,
    DeploymentTrigger,
    DomainStatus,
    Environment,
    Framework,
    LogStream,
    ReleaseStatus,
    RepositoryProvider,
    UserRole,
)
from app.schemas.validators import (
    BranchName,
    Command,
    Hostname,
    Password,
    PersonName,
    ProjectName,
    RelativePath,
    RepositoryUrl,
    SecretValue,
    Subdomain,
    VariableKey,
)

NodeVersion = Literal["22", "24", "26"]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Auth and users


class SignUpRequest(RequestModel):
    full_name: PersonName
    email: EmailStr = Field(max_length=254)
    password: Password


class LoginRequest(RequestModel):
    email: EmailStr = Field(max_length=254)
    password: str = Field(min_length=1, max_length=128)


class UserOut(ResponseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime


class ProfileUpdate(RequestModel):
    full_name: PersonName


class PasswordChange(RequestModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: Password


class AccountDelete(RequestModel):
    password: str = Field(min_length=1, max_length=128)


class SessionOut(ResponseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool = False


# Repositories and projects


class RepositoryIn(RequestModel):
    url: RepositoryUrl
    default_branch: BranchName = "main"
    root_directory: RelativePath = "."


class RepositoryOut(ResponseModel):
    provider: RepositoryProvider
    url: str
    default_branch: str
    root_directory: str
    full_name: str | None
    is_private: bool
    github_app_access: bool = Field(
        description="True when builds read this repository through the GitHub App."
    )
    updated_at: datetime


class BuildSettings(RequestModel):
    """With framework "auto", empty values are detected from the repository at build time."""

    framework: Framework = Framework.AUTO
    install_command: Command | None = None
    build_command: Command | None = None
    output_directory: RelativePath | None = Field(default=None, validate_default=True)
    node_version: NodeVersion | None = Field(default=None, validate_default=True)

    @field_validator("install_command", "build_command")
    @classmethod
    def empty_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("output_directory", mode="before")
    @classmethod
    def blank_output_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("output_directory")
    @classmethod
    def output_needed_without_detection(cls, value: str | None, info: ValidationInfo) -> str | None:
        framework = info.data.get("framework")
        if value is None and framework is not None and framework != Framework.AUTO:
            raise ValueError("Enter the output folder, or choose Detect automatically.")
        return value

    @field_validator("node_version")
    @classmethod
    def node_default_without_detection(cls, value: str | None, info: ValidationInfo) -> str | None:
        framework = info.data.get("framework")
        if value is None and framework is not None and framework != Framework.AUTO:
            return "24"
        return value


class ProjectCreate(BuildSettings):
    name: ProjectName
    repository: RepositoryIn | None = None


class ProjectUpdate(BuildSettings):
    """Replaces the project's name and build settings."""

    name: ProjectName


class DeploymentRef(ResponseModel):
    id: uuid.UUID
    number: int
    status: DeploymentStatus
    environment: Environment
    created_at: datetime
    duration_seconds: float | None


class ProjectOut(ResponseModel):
    id: uuid.UUID
    name: str
    slug: str
    framework: Framework
    install_command: str | None
    build_command: str | None
    output_directory: str | None
    node_version: str | None
    is_fixture: bool
    created_at: datetime
    updated_at: datetime
    repository: RepositoryOut | None
    default_hostname: str
    subdomain: str
    production_url: str = Field(description="Where visitors open the live deployment.")
    production_http_url: str = Field(description="The same address over plain HTTP.")
    auto_publish: bool
    spa_fallback: bool
    auto_deploy: bool
    is_live: bool
    live_deployment: DeploymentRef | None
    recent_builds: list[DeploymentRef] = Field(description="Newest first, at most 24.")


# Deployments


class DeploymentCreate(RequestModel):
    environment: Environment = Environment.PRODUCTION
    branch: BranchName | None = Field(default=None, description="Defaults to the default branch.")


class DeploymentRequest(DeploymentCreate):
    project: str = Field(min_length=1, max_length=63, description="The project's slug.")


class ProjectRef(ResponseModel):
    id: uuid.UUID
    name: str
    slug: str
    is_fixture: bool


class DeploymentOut(DeploymentRef):
    project: ProjectRef
    branch: str
    commit_sha: str | None
    commit_message: str | None
    commit_author: str | None
    error_message: str | None
    failed_step: BuildStep | None = Field(
        default=None, description="The step a failed build stopped in."
    )
    is_live: bool
    started_at: datetime | None
    finished_at: datetime | None
    attempt: int
    cancel_requested: bool
    trigger: DeploymentTrigger
    release_status: ReleaseStatus | None = Field(
        description="Whether the files are unpacked for serving. Null until the build is ready."
    )
    release_error: str | None
    is_published: bool = Field(description="Served at its own deployment address.")
    published_at: datetime | None
    activated_at: datetime | None = Field(description="When it last went live.")
    url: str | None = Field(default=None, description="Its own address, while published.")


class ArtifactOut(ResponseModel):
    id: uuid.UUID
    kind: ArtifactKind
    size_bytes: int
    content_bytes: int
    file_count: int
    sha256: str
    created_at: datetime


class DeploymentDetail(DeploymentOut):
    artifacts: list[ArtifactOut]
    log_line_count: int
    build_plan: dict[str, Any] | None = Field(
        description="What the worker ran: framework, commands, folders and where each came from."
    )


class RedeployRequest(RequestModel):
    deployment_id: uuid.UUID | None = Field(
        default=None,
        description="Rebuild this deployment's commit. Default: the live one's, else the "
        "default branch's latest commit.",
    )


class DeploymentPage(BaseModel):
    items: list[DeploymentOut]
    total: int


class LogLine(ResponseModel):
    sequence: int
    stream: LogStream
    step: BuildStep | None
    message: str
    created_at: datetime


class LogPage(BaseModel):
    lines: list[LogLine]
    next_after: int | None = Field(description="Pass as `after` for the next page.")
    status: DeploymentStatus


# Environment variables


class VariableCreate(RequestModel):
    key: VariableKey
    value: SecretValue
    environment: Environment


class VariableUpdate(RequestModel):
    value: SecretValue


class VariableOut(ResponseModel):
    """Has no value field: stored values are never returned."""

    id: uuid.UUID
    key: str
    environment: Environment
    created_at: datetime
    updated_at: datetime


# Domains


class DomainCreate(RequestModel):
    hostname: Hostname


class DomainOut(ResponseModel):
    id: uuid.UUID
    hostname: str
    status: DomainStatus
    record_name: str
    record_value: str
    last_checked_at: datetime | None
    last_error: str | None
    verified_at: datetime | None
    created_at: datetime


# Hosting


class RouteOut(BaseModel):
    hostname: str
    url: str
    http_url: str
    kind: Literal["production", "domain", "deployment"]
    deployment_id: uuid.UUID
    deployment_number: int


class WebhookInfo(BaseModel):
    enabled: bool = Field(description="Pushes to the branch queue production builds.")
    has_secret: bool
    url: str = Field(description="Payload URL for a repository webhook.")
    branch: str | None
    app_webhooks: bool = Field(description="The GitHub App's own webhook is configured.")


class HostingOut(BaseModel):
    subdomain: str
    production_hostname: str
    production_url: str
    production_http_url: str
    live: DeploymentOut | None
    auto_publish: bool
    spa_fallback: bool
    webhook: WebhookInfo
    routes: list[RouteOut]
    history: list[ActivityOut] = Field(description="Production changes, newest first.")
    agent_available: bool = Field(description="A hosting agent reported in the last minute.")
    https: bool
    local: bool = Field(description="Addresses only resolve on this computer.")


class HostingUpdate(RequestModel):
    """Only the fields that are sent change."""

    subdomain: Subdomain | None = None
    auto_publish: bool | None = None
    spa_fallback: bool | None = None
    auto_deploy: bool | None = None


class WebhookSecretOut(BaseModel):
    """Shown once. Paste it into GitHub; it cannot be read again, only replaced."""

    url: str
    secret: str
    content_type: Literal["application/json"] = "application/json"
    events: list[str] = ["push"]


class WebhookResult(BaseModel):
    outcome: str
    message: str
    deliveries: list[dict[str, Any]] = []


# Dashboard, analytics and platform


class DashboardStats(BaseModel):
    total_projects: int
    successful_deployments: int
    failed_deployments: int
    running_websites: int
    fixture_projects: int


class ActivityOut(ResponseModel):
    id: int
    action: str
    summary: str
    created_at: datetime


class DashboardOut(BaseModel):
    stats: DashboardStats
    recent_deployments: list[DeploymentOut]
    activity: list[ActivityOut]


class DailyBuilds(BaseModel):
    day: date
    succeeded: int
    failed: int


class ProjectBuilds(BaseModel):
    project: ProjectRef
    succeeded: int
    failed: int
    median_seconds: float | None


class AnalyticsOut(BaseModel):
    days: int
    succeeded: int
    failed: int
    success_rate: float | None
    median_seconds: float | None
    daily: list[DailyBuilds]
    projects: list[ProjectBuilds]


class FrameworkPreset(BaseModel):
    id: Framework
    name: str
    install_command: str | None
    build_command: str | None
    output_directory: str | None


class PlatformInfo(BaseModel):
    version: str
    registration_open: bool
    needs_first_account: bool
    build_engine_available: bool
    github_configured: bool
    sites_domain: str
    hosting_available: bool
    frameworks: list[FrameworkPreset]


class WorkerOut(ResponseModel):
    id: str
    hostname: str
    version: str
    concurrency: int
    running: int
    last_seen_at: datetime
    created_at: datetime


class HostingAgentOut(ResponseModel):
    id: str
    hostname: str
    version: str
    last_seen_at: datetime
    routes: int
    releases: int
    last_error: str | None


class BuildLimits(BaseModel):
    memory_mb: int
    cpus: float
    pids: int
    disk_mb: int
    timeout_seconds: int
    network_during_build: bool
    max_output_mb: int


class PlatformStatus(BaseModel):
    environment: str
    database_version: str
    schema_revision: str | None
    session_hours: int
    cookie_secure: bool
    registration_open: bool
    allowed_origins: list[str]
    sites_domain: str
    encryption_key_id: str
    variables_on_old_keys: int
    github_configured: bool
    workers: list[WorkerOut]
    hosting_agents: list[HostingAgentOut]
    live_sites: int
    queued_deployments: int
    active_builds: int
    build_limits: BuildLimits


class AdminUserOut(UserOut):
    project_count: int


class AdminUserUpdate(RequestModel):
    is_active: bool


class AuditOut(ActivityOut):
    user_email: str | None
    project_name: str | None = None
    ip_address: str | None = None


class AuditPage(BaseModel):
    items: list[AuditOut]
    total: int


# Monitoring

CheckStatus = Literal["ok", "warning", "error"]


class HealthCheck(BaseModel):
    name: str
    status: CheckStatus
    detail: str | None = None
    latency_ms: float | None = None


class HealthOut(BaseModel):
    status: Literal["ok", "degraded", "down"] = Field(
        description="down: the API cannot do its job (database). degraded: some part is not "
        "working (no build worker, no hosting agent, gateway unreachable)."
    )
    version: str
    checked_at: datetime
    checks: list[HealthCheck]


class ContainerOut(BaseModel):
    name: str | None
    service: str | None
    image: str | None
    state: str | None
    health: str | None
    status: str | None
    cpu_percent: float | None
    memory_bytes: int | None
    memory_limit_bytes: int | None
    pids: int | None


class HostOut(BaseModel):
    worker_id: str
    reported_at: datetime
    compose_project: str | None
    engine: dict[str, str | int | None]
    build_containers: int
    containers: list[ContainerOut]


class StepFailures(BaseModel):
    step: BuildStep | None
    count: int


class FailureOut(BaseModel):
    id: uuid.UUID
    number: int
    project: ProjectRef
    error_message: str | None
    failed_step: BuildStep | None
    finished_at: datetime | None


class BuildPeriod(BaseModel):
    start: datetime
    succeeded: int
    failed: int
    cancelled: int


class BuildMetrics(BaseModel):
    window_hours: int
    finished: int
    succeeded: int
    failed: int
    cancelled: int
    success_rate: float | None
    queued: int
    active: int
    duration_p50: float | None = Field(description="Seconds, finished builds in the window.")
    duration_p95: float | None
    duration_max: float | None
    queue_wait_p50: float | None = Field(description="Seconds from request to start.")
    queue_wait_p95: float | None
    failures_by_step: list[StepFailures]
    by_trigger: dict[str, int]
    series: list[BuildPeriod]
    recent_failures: list[FailureOut]


class StorageOut(BaseModel):
    artifacts: int
    artifact_bytes: int
    content_bytes: int
    releases_available: int
    live_sites: int
    database_bytes: int
    log_lines: int = Field(description="An estimate from the table statistics.")
    open_sessions: int


class RouteStats(BaseModel):
    route: str
    requests: int
    mean_ms: float


class MonitoringOut(BaseModel):
    health: HealthOut
    builds: BuildMetrics
    storage: StorageOut
    host: HostOut | None
    workers: list[WorkerOut]
    hosting_agents: list[HostingAgentOut]
    routes: list[RouteStats] = Field(
        description="The busiest API routes since this API process started."
    )


# GitHub


class GitHubStatus(BaseModel):
    configured: bool
    connected: bool
    login: str | None
    install_url: str | None


class GitHubConnect(RequestModel):
    next: str | None = Field(default=None, max_length=300)


class GitHubConnectOut(BaseModel):
    authorize_url: str


class GitHubRepository(BaseModel):
    id: int
    full_name: str
    name: str
    owner: str
    private: bool
    default_branch: str
    url: str
    description: str
    pushed_at: str | None
    installation_id: int | None


class GitHubRepositoryPage(BaseModel):
    items: list[GitHubRepository]
    total: int


class GitHubBranch(BaseModel):
    name: str
    sha: str
    protected: bool


class CommitOut(BaseModel):
    sha: str
    message: str
    author: str | None
    committed_at: str | None
    url: str | None


class DetectRequest(RequestModel):
    url: RepositoryUrl
    branch: BranchName | None = None
    root_directory: RelativePath = "."


class DetectionOut(BaseModel):
    framework: Framework
    framework_label: str
    package_manager: str | None
    install_command: str | None
    build_command: str | None
    output_directory: str
    node_version: str
    warnings: list[str]
    unsupported: str | None
    commit: CommitOut | None
