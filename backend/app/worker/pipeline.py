"""One deployment, from a claimed row to a stored artifact.

    queued -> cloning -> installing -> building -> packaging -> ready
                 \\-----------\\-----------\\-----------\\----> failed | cancelled

Every status change is an UPDATE that only matches while this worker still holds the row
(worker_id and an active status). If it matches nothing, the lease is gone: a sweeper gave
the row to someone else, or the project was deleted. The build then stops without writing
anything more.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import IO

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, sessionmaker

from app.core.config import Settings
from app.core.crypto import DecryptionError, SecretBox
from app.models import Deployment, DeploymentArtifact, EnvironmentVariable, Project
from app.models.enums import (
    ACTIVE_STATUSES,
    ArtifactKind,
    BuildStep,
    DeploymentStatus,
    Environment,
    ReleaseStatus,
    RepositoryProvider,
)
from app.schemas.validators import safe_relative_path
from app.services import artifacts, hosting
from app.services.detection import (
    APP_CONFIG_FILES,
    DEFAULT_NODE,
    ROOT_CONFIG_FILES,
    BuildPlan,
    ProjectSettings,
    RepoFacts,
    build_plan,
    detect,
)
from app.services.github import GitHubClient
from app.worker.logs import LogSink
from app.worker.packager import PackageResult, PackagingError, package
from app.worker.sandbox import (
    SOURCE,
    Docker,
    DockerError,
    Sandbox,
    StepResult,
    ensure_builder_image,
)
from app.worker.sources import Commit, GitSource, Source

logger = logging.getLogger("pweb.worker")

# Names a project's variables may not use: the platform sets them for every build.
RESERVED_VARIABLES = {"PATH", "HOME", "TMPDIR", "PWD", "SHELL", "USER"}
_MARKER = "PWEB_"
_EXPORT_ERRORS = {
    "missing_app": "The app folder does not exist after the build.",
    "app_outside": "The app folder resolves outside the repository.",
    "output_symlink": "The output folder is a symbolic link. It must be a real folder.",
    "output_missing": "The output folder {output} does not exist after the build.",
    "output_not_directory": "The output path {output} is a file, not a folder.",
    "output_outside": "The output folder {output} resolves outside the repository.",
}


STAGE_OF = {
    DeploymentStatus.CLONING: BuildStep.CLONE,
    DeploymentStatus.INSTALLING: BuildStep.INSTALL,
    DeploymentStatus.BUILDING: BuildStep.BUILD,
    DeploymentStatus.PACKAGING: BuildStep.PACKAGE,
}


class BuildFailed(Exception):
    """The build cannot succeed as configured. The message is shown to the user."""

    def __init__(self, message: str, step: BuildStep | None = None) -> None:
        super().__init__(message)
        self.step = step


class Transient(Exception):
    """An infrastructure problem. The deployment goes back to the queue if attempts remain."""


class Stopped(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Control:
    """How the outside world stops a build: cancelled, lease lost, or worker shutting down."""

    stop: threading.Event = field(default_factory=threading.Event)
    reason: str | None = None

    def request(self, reason: str) -> None:
        if self.reason is None:
            self.reason = reason
        self.stop.set()

    def check(self) -> None:
        if self.stop.is_set():
            raise Stopped(self.reason or "shutdown")


@dataclass(frozen=True)
class Job:
    deployment_id: uuid.UUID
    worker_id: str
    attempt: int


@dataclass
class _Snapshot:
    number: int
    project_id: uuid.UUID
    project_name: str
    environment: Environment
    branch: str
    commit_sha: str | None
    url: str
    provider: RepositoryProvider
    installation_id: int | None
    external_id: int | None
    settings: ProjectSettings
    variables: dict[str, str]


def duration_text(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}m {seconds % 60:02d}s"


class StepContext:
    """What a pipeline step and a source need: run a sandboxed step, log, stop, sleep."""

    def __init__(
        self,
        pipeline: Pipeline,
        sandbox: Sandbox,
        sink: LogSink,
        image: str,
        deadline: float,
    ) -> None:
        self.pipeline = pipeline
        self.sandbox = sandbox
        self.sink = sink
        self.image = image
        self.deadline = deadline

    def github(self) -> GitHubClient:
        return self.pipeline.github()

    def log(self, step: BuildStep | None, message: str) -> None:
        self.sink.system(step, message)

    def sleep(self, seconds: float) -> None:
        if self.pipeline.control.stop.wait(seconds):
            self.pipeline.control.check()

    def run(
        self,
        step: BuildStep,
        argv: list[str],
        *,
        network: bool,
        env: dict[str, str] | None = None,
        stdin: bytes = b"",
        workdir: str = "/workspace",
        consume_stdout: Callable[[IO[bytes]], object] | None = None,
    ) -> tuple[StepResult, dict[str, str]]:
        """Run a step, logging its output. Lines starting with PWEB_ are markers, not logs."""
        markers: dict[str, str] = {}
        handler = self.sink.output(step)

        def on_output(stream: str, line: str) -> None:
            if stream == "stdout" and line.startswith(_MARKER) and " " in line:
                key, _, value = line.partition(" ")
                markers[key] = value
                return
            handler(stream, line)

        result = self.sandbox.run(
            step.value,
            self.image,
            argv,
            workdir=workdir,
            network=network,
            env=env,
            stdin=stdin,
            deadline=self.deadline,
            on_output=on_output,
            consume_stdout=consume_stdout,
        )
        return result, markers

    def check(self, result: StepResult, step: BuildStep, what: str) -> None:
        """Turn a failed step into the right exception. Returns only if the step succeeded."""
        self.pipeline.control.check()
        settings = self.pipeline.settings
        if result.timed_out:
            limit = duration_text(settings.build_timeout_seconds)
            raise BuildFailed(f"The build took longer than {limit} and was stopped.", step)
        if result.oom_killed:
            raise BuildFailed(
                f"{what} ran out of memory (limit {settings.build_memory_mb} MB).", step
            )
        if result.mentions("ENOSPC", "No space left on device"):
            raise BuildFailed(
                f"{what} ran out of disk space (limit {settings.build_disk_mb} MB).", step
            )
        if result.exit_code != 0:
            raise BuildFailed(f"{what} failed with exit code {result.exit_code}.", step)


class Pipeline:
    def __init__(
        self,
        job: Job,
        settings: Settings,
        sessions: sessionmaker[Session],
        docker: Docker,
        control: Control,
        *,
        github_factory: Callable[[], GitHubClient] | None = None,
        source: Source | None = None,
    ) -> None:
        self.job = job
        self.settings = settings
        self.sessions = sessions
        self.docker = docker
        self.control = control
        self._github_factory = github_factory or (lambda: GitHubClient(settings))
        self._github: GitHubClient | None = None
        # The step the build is in, for failure statistics when an error names none.
        self.stage = BuildStep.SETUP
        self._source = source

    def github(self) -> GitHubClient:
        if self._github is None:
            self._github = self._github_factory()
        return self._github

    # Database

    def _owned(self):
        return (
            Deployment.id == self.job.deployment_id,
            Deployment.worker_id == self.job.worker_id,
            Deployment.status.in_(ACTIVE_STATUSES),
        )

    def set_status(self, status: DeploymentStatus) -> None:
        self.stage = STAGE_OF.get(status, self.stage)
        with self.sessions() as db:
            row = db.execute(
                update(Deployment)
                .where(*self._owned())
                .values(status=status, heartbeat_at=datetime.now(UTC))
                .returning(Deployment.cancel_requested_at)
            ).first()
            db.commit()
        if row is None:
            self.control.request("lost")
        elif row.cancel_requested_at is not None:
            self.control.request("cancelled")
        self.control.check()

    def _update(self, **values: object) -> None:
        with self.sessions() as db:
            db.execute(update(Deployment).where(*self._owned()).values(**values))
            db.commit()

    def _load(self) -> _Snapshot:
        box = SecretBox.from_settings(self.settings)
        with self.sessions() as db:
            deployment = db.scalar(
                select(Deployment)
                .options(joinedload(Deployment.project).joinedload(Project.repository))
                .where(*self._owned())
            )
            if deployment is None:
                raise Stopped("lost")
            project, repository = deployment.project, deployment.project.repository
            if repository is None:
                raise BuildFailed("The project has no repository any more.", BuildStep.SETUP)
            variables: dict[str, str] = {}
            rows = db.scalars(
                select(EnvironmentVariable).where(
                    EnvironmentVariable.project_id == project.id,
                    EnvironmentVariable.environment == deployment.environment,
                )
            )
            for row in rows:
                try:
                    variables[row.key] = box.decrypt(
                        row.value_encrypted, row.encryption_key_id, row.encryption_context
                    )
                except DecryptionError as exc:
                    raise BuildFailed(
                        f"The variable {row.key} could not be decrypted. Enter its value again.",
                        BuildStep.SETUP,
                    ) from exc
            return _Snapshot(
                number=deployment.number,
                project_id=project.id,
                project_name=project.name,
                environment=deployment.environment,
                branch=deployment.branch,
                commit_sha=deployment.commit_sha,
                url=repository.url,
                provider=repository.provider,
                installation_id=repository.installation_id,
                external_id=repository.external_id,
                settings=ProjectSettings(
                    framework=project.framework,
                    install_command=project.install_command,
                    build_command=project.build_command,
                    output_directory=project.output_directory,
                    node_version=project.node_version,
                    root_directory=repository.root_directory,
                ),
                variables=variables,
            )

    # Steps

    def _inspect(self, ctx: StepContext, root: str) -> RepoFacts:
        def read_json(stream: IO[bytes]) -> dict:
            data = stream.read(4 * 1024 * 1024 + 1)
            if len(data) > 4 * 1024 * 1024:
                raise BuildFailed("The repository's configuration files are too large to read.")
            return json.loads(data or b"{}")

        result, _ = ctx.run(
            BuildStep.DETECT,
            ["node", "/opt/pweb/inspect.mjs", root],
            network=False,
            env={
                "PWEB_APP_FILES": json.dumps(APP_CONFIG_FILES),
                "PWEB_ROOT_FILES": json.dumps(ROOT_CONFIG_FILES),
            },
            consume_stdout=read_json,
        )
        ctx.check(result, BuildStep.DETECT, "Reading the repository")
        if isinstance(result.error, BuildFailed):
            raise result.error
        if result.error is not None or not isinstance(result.value, dict):
            raise BuildFailed("Could not read the repository's files.", BuildStep.DETECT)
        problem = result.value.get("error")
        if problem == "missing_root":
            raise BuildFailed(f"The app folder {root} does not exist.", BuildStep.DETECT)
        if problem in {"root_escapes", "root_not_dir"}:
            raise BuildFailed(f"The app folder {root} is not a folder in the repository.")
        return RepoFacts.from_json(result.value, root)

    def _environment(self, snapshot: _Snapshot, commit: Commit, sink: LogSink) -> dict[str, str]:
        env = {
            "HOME": "/workspace/.home",
            "TMPDIR": "/tmp",  # noqa: S108 - a private tmpfs inside the container
            "XDG_CACHE_HOME": "/workspace/.cache",
            "npm_config_cache": "/workspace/.cache/npm",
            "YARN_CACHE_FOLDER": "/workspace/.cache/yarn",
            "COREPACK_HOME": "/workspace/.cache/corepack",
            "PWEB": "1",
            "PWEB_ENVIRONMENT": snapshot.environment.value,
            "PWEB_BRANCH": snapshot.branch,
            "PWEB_COMMIT_SHA": commit.sha or "",
            "PWEB_DEPLOYMENT_NUMBER": str(snapshot.number),
        }
        passed, refused = [], []
        for key, value in sorted(snapshot.variables.items()):
            if key.upper() in RESERVED_VARIABLES or key.upper().startswith("PWEB_"):
                refused.append(key)
                continue
            env[key] = value
            passed.append(key)
        if passed:
            sink.system(
                BuildStep.SETUP,
                f"Passing {len(passed)} {snapshot.environment.value} variable"
                f"{'s' if len(passed) != 1 else ''} to the build: {', '.join(passed)}. "
                "Their values are hidden in this log.",
            )
        if refused:
            sink.system(
                BuildStep.SETUP,
                f"Warning: not passing {', '.join(refused)}: the platform sets these names.",
            )
        return env

    def _log_plan(self, sink: LogSink, plan: BuildPlan) -> None:
        def source(name: str) -> str:
            return {"project": " (project setting)", "detected": " (detected)"}.get(
                plan.sources.get(name, ""), ""
            )

        sink.system(BuildStep.DETECT, f"Framework: {plan.framework_label}")
        if plan.package_manager:
            sink.system(BuildStep.DETECT, f"Package manager: {plan.package_manager}")
        sink.system(BuildStep.DETECT, f"Node.js: {plan.node_version}{source('node_version')}")
        sink.system(
            BuildStep.DETECT,
            f"Install command: {plan.install_command or 'none'}{source('install_command')}",
        )
        sink.system(
            BuildStep.DETECT,
            f"Build command: {plan.build_command or 'none'}{source('build_command')}",
        )
        sink.system(
            BuildStep.DETECT,
            f"Output folder: {plan.output_directory}{source('output_directory')}",
        )
        for warning in plan.warnings:
            sink.system(BuildStep.DETECT, f"Warning: {warning}")

    def _package(self, ctx: StepContext, plan: BuildPlan, snapshot: _Snapshot) -> PackageResult:
        tar_path, manifest_path = artifacts.relative_paths(
            snapshot.project_id, self.job.deployment_id
        )
        root = self.settings.artifacts_dir.resolve()

        def write(stream: IO[bytes]) -> PackageResult:
            return package(
                stream,
                root,
                tar_path,
                manifest_path,
                max_bytes=self.settings.build_max_output_mb * 2**20,
                max_files=self.settings.build_max_output_files,
            )

        output = plan.output_directory
        result, _ = ctx.run(
            BuildStep.PACKAGE,
            ["/opt/pweb/export.sh", plan.root_directory, output],
            network=False,
            consume_stdout=write,
        )
        self.control.check()
        for line in result.tail:
            if line.startswith("PWEB_EXPORT_ERROR "):
                code = line.split(" ", 1)[1].strip()
                message = _EXPORT_ERRORS.get(code, "The build output could not be read.")
                raise BuildFailed(message.format(output=output), BuildStep.PACKAGE)
        # A packaging error stops reading the output, which then also fails the step: report
        # the packaging error, which says why.
        if isinstance(result.error, PackagingError):
            raise BuildFailed(str(result.error), BuildStep.PACKAGE)
        if result.error is not None:
            raise result.error
        ctx.check(result, BuildStep.PACKAGE, "Packaging")
        return result.value

    def _build(self, snapshot: _Snapshot, sink: LogSink, sandbox: Sandbox) -> PackageResult:
        settings = self.settings
        deadline = time.monotonic() + settings.build_timeout_seconds
        sink.system(
            BuildStep.SETUP,
            f"Deployment {snapshot.number} of {snapshot.project_name} "
            f"({snapshot.environment.value}), attempt {self.job.attempt}, on {self.job.worker_id}.",
        )
        sink.system(
            BuildStep.SETUP,
            f"Limits: {settings.build_memory_mb} MB memory, {settings.build_cpus:g} CPUs, "
            f"{settings.build_disk_mb} MB disk, {duration_text(settings.build_timeout_seconds)}. "
            f"Installing has network access; building has "
            f"{'network access' if settings.build_network_during_build else 'none'}.",
        )
        root = safe_relative_path(snapshot.settings.root_directory)
        if root is None:
            raise BuildFailed("The app folder setting is not a path inside the repository.")

        image = ensure_builder_image(
            self.docker, settings, DEFAULT_NODE, lambda m: sink.system(BuildStep.SETUP, m)
        )
        sandbox.create(image)
        ctx = StepContext(self, sandbox, sink, image, deadline)

        # Clone
        source = self._source or GitSource(
            snapshot.url,
            snapshot.branch,
            snapshot.commit_sha,
            snapshot.installation_id if snapshot.provider == RepositoryProvider.GITHUB else None,
            snapshot.external_id,
        )
        sink.system(BuildStep.CLONE, f"Cloning {source.description}")
        commit = source.fetch(ctx)
        if snapshot.commit_sha and commit.sha and commit.sha != snapshot.commit_sha:
            sink.system(
                BuildStep.CLONE,
                f"Warning: the branch moved since the request; building {commit.sha[:12]}.",
            )
        sink.system(
            BuildStep.CLONE,
            f"Commit {(commit.sha or 'unknown')[:12]}: {commit.subject or ''}".rstrip(": "),
        )
        self._update(
            commit_sha=commit.sha, commit_message=commit.subject, commit_author=commit.author
        )

        # Detect
        facts = self._inspect(ctx, root)
        plan = build_plan(detect(facts), snapshot.settings)
        self._update(build_plan=plan.to_json())
        self._log_plan(sink, plan)
        if plan.unsupported:
            raise BuildFailed(plan.unsupported, BuildStep.DETECT)
        if plan.node_version != DEFAULT_NODE:
            ctx.image = ensure_builder_image(
                self.docker, settings, plan.node_version, lambda m: sink.system(BuildStep.SETUP, m)
            )
        env = self._environment(snapshot, commit, sink)

        # Install
        if plan.install_command:
            self.set_status(DeploymentStatus.INSTALLING)
            where = plan.install_directory
            sink.system(BuildStep.INSTALL, f"$ {plan.install_command}  (in {where})")
            started = time.monotonic()
            result, _ = ctx.run(
                BuildStep.INSTALL,
                ["sh", "-c", plan.install_command],
                network=True,
                env=env,
                workdir=f"{SOURCE}/{where}" if where != "." else SOURCE,
            )
            ctx.check(result, BuildStep.INSTALL, "Installing dependencies")
            sink.system(
                BuildStep.INSTALL,
                f"Installed dependencies in {duration_text(time.monotonic() - started)}.",
            )
        else:
            sink.system(BuildStep.INSTALL, "No install command, so nothing to install.")

        # Build
        workdir = f"{SOURCE}/{root}" if root != "." else SOURCE
        if plan.build_command:
            self.set_status(DeploymentStatus.BUILDING)
            sink.system(BuildStep.BUILD, f"$ {plan.build_command}  (in {root})")
            started = time.monotonic()
            result, _ = ctx.run(
                BuildStep.BUILD,
                ["sh", "-c", plan.build_command],
                network=settings.build_network_during_build,
                env=env,
                workdir=workdir,
            )
            ctx.check(result, BuildStep.BUILD, "The build command")
            sink.system(BuildStep.BUILD, f"Built in {duration_text(time.monotonic() - started)}.")
        else:
            sink.system(BuildStep.BUILD, "No build command: the files are published as they are.")

        # Package
        self.set_status(DeploymentStatus.PACKAGING)
        sink.system(BuildStep.PACKAGE, f"Packaging {plan.output_directory}")
        artifact = self._package(ctx, plan, snapshot)
        for skipped in artifact.skipped[:20]:
            sink.system(BuildStep.PACKAGE, f"Skipped {skipped}")
        if len(artifact.skipped) > 20:
            sink.system(BuildStep.PACKAGE, f"Skipped {len(artifact.skipped) - 20} more entries.")
        sink.system(
            BuildStep.PACKAGE,
            f"Artifact: {artifact.file_count} files, {artifact.content_bytes / 2**20:.2f} MB "
            f"({artifact.size_bytes / 2**20:.2f} MB compressed), sha256 {artifact.sha256}",
        )
        return artifact

    # The whole run

    def run(self) -> DeploymentStatus | None:
        """Build the deployment. Returns the final status, or None if the lease was lost."""
        started = time.monotonic()
        try:
            snapshot = self._load()
        except Stopped:
            return None
        except BuildFailed as exc:
            self._finish(DeploymentStatus.FAILED, str(exc), None, exc.step or BuildStep.SETUP)
            return DeploymentStatus.FAILED

        secrets = [*self.settings.platform_secrets(), *snapshot.variables.values()]
        sink = LogSink(
            self.sessions, self.job.deployment_id, secrets, self.settings.build_log_max_lines
        )
        sandbox = Sandbox(
            self.docker, self.settings, self.job.deployment_id, self.job.attempt, self.control.stop
        )
        artifact: PackageResult | None = None
        status: DeploymentStatus | None
        error: str | None = None
        failed_step: BuildStep | None = None
        retry = False
        try:
            artifact = self._build(snapshot, sink, sandbox)
            status = DeploymentStatus.READY
        except BuildFailed as exc:
            status, error = DeploymentStatus.FAILED, str(exc)
            failed_step = exc.step or self.stage
            sink.system(exc.step, f"Error: {error}")
        except Stopped as exc:
            if exc.reason == "cancelled":
                status, error = DeploymentStatus.CANCELLED, "Cancelled while building."
                sink.system(None, "Build cancelled. Stopping its containers.")
            elif exc.reason == "shutdown":
                status, retry, error = DeploymentStatus.QUEUED, True, "The worker shut down."
                sink.system(None, "The worker is shutting down. The build will run again.")
            else:
                status = None
        except (Transient, DockerError) as exc:
            status, retry, error = DeploymentStatus.QUEUED, True, str(exc)
            sink.system(None, f"Infrastructure problem: {exc}")
        except Exception:
            logger.exception("Build %s failed unexpectedly", self.job.deployment_id)
            status = DeploymentStatus.FAILED
            failed_step = self.stage
            error = "The build stopped because of an error in the platform. Try again."
            sink.system(None, f"Error: {error}")
        finally:
            try:
                sandbox.destroy()
                sink.system(None, "Removed the build's containers and workspace.")
            except DockerError:
                logger.warning("Could not clean up %s; it is retried later", sandbox.prefix)
                sink.system(None, "Could not remove the build's containers yet; retrying later.")
            if self._github is not None:
                self._github.close()

        if status is not None:
            label = "will retry" if retry else status.value
            sink.system(None, f"Finished in {duration_text(time.monotonic() - started)}: {label}.")
        sink.close()
        if status is None:
            if artifact is not None:
                self._discard(artifact)
            return None
        if retry:
            return release_for_retry(
                self.sessions, self.job, self.settings.worker_max_attempts, error or ""
            )
        return self._finish(status, error, artifact, failed_step)

    def _discard(self, artifact: PackageResult) -> None:
        for path in (artifact.storage_path, artifact.manifest_path):
            with contextlib.suppress(artifacts.ArtifactMissing):
                artifacts.resolve(self.settings, path).unlink(missing_ok=True)

    def _finish(
        self,
        status: DeploymentStatus,
        error: str | None,
        artifact: PackageResult | None,
        failed_step: BuildStep | None = None,
    ) -> DeploymentStatus | None:
        # A ready build asks the hosting agent to unpack it, in the same transaction, so a
        # deployment is never ready without the agent hearing about it.
        release = ReleaseStatus.PENDING if artifact is not None else None
        with self.sessions() as db:
            updated = db.scalar(
                update(Deployment)
                .where(*self._owned())
                .values(
                    status=status,
                    error_message=error[:1000] if error else None,
                    failed_step=failed_step if status == DeploymentStatus.FAILED else None,
                    finished_at=datetime.now(UTC),
                    worker_id=None,
                    heartbeat_at=None,
                    release_status=release,
                )
                .returning(Deployment.id)
            )
            if updated is None:
                db.rollback()
                if artifact is not None:
                    self._discard(artifact)
                return None
            if artifact is not None:
                db.add(
                    DeploymentArtifact(
                        deployment_id=self.job.deployment_id,
                        kind=ArtifactKind.STATIC_BUNDLE,
                        storage_path=artifact.storage_path,
                        size_bytes=artifact.size_bytes,
                        content_bytes=artifact.content_bytes,
                        file_count=artifact.file_count,
                        sha256=artifact.sha256,
                    )
                )
                hosting.notify(db)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                if artifact is not None:
                    self._discard(artifact)
                return None
        return status


def release_for_retry(
    sessions: sessionmaker[Session], job: Job, max_attempts: int, reason: str
) -> DeploymentStatus | None:
    """Give a deployment back to the queue after an infrastructure failure, or fail it once
    it has used every attempt."""
    owned = (
        Deployment.id == job.deployment_id,
        Deployment.worker_id == job.worker_id,
        Deployment.status.in_(ACTIVE_STATUSES),
    )
    now = datetime.now(UTC)
    message = f"{reason} Gave up after {job.attempt} attempts."
    with sessions() as db:
        if job.attempt < max_attempts:
            try:
                with db.begin_nested():
                    requeued = db.scalar(
                        update(Deployment)
                        .where(*owned)
                        .values(
                            status=DeploymentStatus.QUEUED,
                            worker_id=None,
                            heartbeat_at=None,
                            started_at=None,
                            finished_at=None,
                        )
                        .returning(Deployment.id)
                    )
                if requeued is not None:
                    db.commit()
                    return DeploymentStatus.QUEUED
            except IntegrityError:
                message = f"{reason} A newer deployment was already waiting, so this one stopped."
        failed = db.scalar(
            update(Deployment)
            .where(*owned)
            .values(
                status=DeploymentStatus.FAILED,
                error_message=message[:1000],
                finished_at=now,
                worker_id=None,
                heartbeat_at=None,
            )
            .returning(Deployment.id)
        )
        db.commit()
    return DeploymentStatus.FAILED if failed is not None else None
