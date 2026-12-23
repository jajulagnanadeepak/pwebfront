"""Where a build's source code comes from.

`GitSource` is what every deployment from the API uses: an HTTPS clone of one commit, with a
read-only GitHub token for private repositories. `LocalRepositorySource` checks out a git
repository on the worker's own disk; only the test suite and `python -m app.worker
build-local` use it, and the API cannot select it.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from app.models.enums import BuildStep
from app.services.github import GitHubError, GitHubUnavailable

if TYPE_CHECKING:
    from app.worker.pipeline import StepContext

CLONE_ATTEMPTS = 3
_TRANSIENT = (
    "could not resolve host",
    "connection timed out",
    "connection reset",
    "connection refused",
    "failed to connect",
    "the requested url returned error: 5",
    "rpc failed",
    "early eof",
    "tls",
    "gnutls",
    "unexpected disconnect",
    "operation timed out",
    "temporary failure in name resolution",
)
_NO_ACCESS = (
    "repository not found",
    "could not read username",
    "authentication failed",
    "terminal prompts disabled",
    "returned error: 403",
    "returned error: 401",
)
_NO_BRANCH = ("couldn't find remote ref", "not our ref", "unknown revision")


@dataclass(frozen=True)
class Commit:
    sha: str | None
    author: str | None
    subject: str | None


class Source(Protocol):
    description: str

    def fetch(self, ctx: StepContext) -> Commit: ...


def _commit(markers: dict[str, str]) -> Commit:
    return Commit(
        sha=markers.get("PWEB_COMMIT") or None,
        author=(markers.get("PWEB_AUTHOR") or "")[:200] or None,
        subject=(markers.get("PWEB_SUBJECT") or "")[:500] or None,
    )


@dataclass
class GitSource:
    url: str
    branch: str
    commit_sha: str | None
    installation_id: int | None
    external_id: int | None

    @property
    def description(self) -> str:
        return f"{self.url} at {self.branch}"

    def _token(self, ctx: StepContext) -> str | None:
        from app.worker.pipeline import BuildFailed, Transient

        if not (self.installation_id and self.external_id):
            return None
        client = ctx.github()
        if not client.configured:
            raise BuildFailed(
                "This repository is private, but the platform's GitHub App is not configured.",
                BuildStep.CLONE,
            )
        try:
            token = client.installation_token(self.installation_id, self.external_id)
        except GitHubUnavailable as exc:
            raise Transient("GitHub could not be reached to get access to the repository.") from exc
        except GitHubError as exc:
            raise BuildFailed(
                "The GitHub App can no longer read this repository. Install it on the "
                "repository again.",
                BuildStep.CLONE,
            ) from exc
        ctx.sink.add_secret(token.token)
        ctx.log(BuildStep.CLONE, "Got a read-only GitHub token for this repository only.")
        return token.token

    def fetch(self, ctx: StepContext) -> Commit:
        from app.worker.pipeline import BuildFailed, Transient

        token = self._token(ctx)
        try:
            for attempt in range(1, CLONE_ATTEMPTS + 1):
                result, markers = ctx.run(
                    BuildStep.CLONE,
                    ["/opt/pweb/clone.sh", self.url, self.branch, self.commit_sha or ""],
                    network=True,
                    env={"PWEB_GIT_TOKEN": token or ""},
                )
                if result.ok:
                    return _commit(markers)
                ctx.check(result, BuildStep.CLONE, "Cloning")  # stop, timeout, memory, disk
                if result.mentions(*_NO_BRANCH):
                    raise BuildFailed(
                        f"The branch {self.branch} does not exist in the repository.",
                        BuildStep.CLONE,
                    )
                if result.mentions(*_NO_ACCESS):
                    raise BuildFailed(
                        "Could not read the repository. If it is private, connect GitHub and "
                        "install the app on it.",
                        BuildStep.CLONE,
                    )
                if not result.mentions(*_TRANSIENT):
                    raise BuildFailed(
                        f"Cloning failed with exit code {result.exit_code}.", BuildStep.CLONE
                    )
                if attempt == CLONE_ATTEMPTS:
                    raise Transient("Cloning kept failing because of network problems.")
                wait = 2**attempt
                ctx.log(
                    BuildStep.CLONE, f"A network problem stopped the clone. Retrying in {wait}s."
                )
                ctx.sleep(wait)
            raise Transient("Cloning failed.")
        finally:
            if token:
                ctx.github().revoke_installation_token(token)
                ctx.log(BuildStep.CLONE, "Revoked the GitHub token.")


@dataclass
class LocalRepositorySource:
    """A git repository on this machine, or the bytes of a git bundle of one (`git bundle
    create - HEAD`). Either way it is checked out inside a build container, like a clone."""

    path: Path
    bundle: bytes | None = None

    @property
    def description(self) -> str:
        kind = "a git bundle of" if self.bundle is not None else "the local repository"
        return f"{kind} {self.path.name}"

    def _read(self) -> bytes:
        from app.worker.pipeline import BuildFailed

        if self.bundle is not None:
            return self.bundle
        created = subprocess.run(  # noqa: S603 - fixed program, arguments are a list
            ["git", "-C", str(self.path), "bundle", "create", "-", "HEAD"],  # noqa: S607
            capture_output=True,
            check=False,
            timeout=120,
        )
        if created.returncode != 0:
            raise BuildFailed(
                f"{self.path} is not a git repository with a commit.", BuildStep.CLONE
            )
        return created.stdout

    def fetch(self, ctx: StepContext) -> Commit:
        data = self._read()
        started = time.monotonic()
        result, markers = ctx.run(
            BuildStep.CLONE, ["/opt/pweb/clone-bundle.sh"], network=False, stdin=data
        )
        ctx.check(result, BuildStep.CLONE, "Checking out the repository")
        ctx.log(
            BuildStep.CLONE,
            f"Checked out {len(data) // 1024} KB in {time.monotonic() - started:.1f}s.",
        )
        return _commit(markers)
