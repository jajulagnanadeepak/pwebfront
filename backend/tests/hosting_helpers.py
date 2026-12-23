"""Helpers for hosting tests: finished builds without Docker.

`finish_build` does what the worker does when a build succeeds (app.worker.pipeline._finish):
stores a real .tar.gz with its SHA-256 in the artifact store, adds the artifact row, and marks
the deployment ready with release_status "pending" in one transaction. The hosting agent then
works on it exactly as in production. Real builds through Docker are in tests/engine.
"""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import update

from app.core.config import Settings, get_settings
from app.db.session import get_sessionmaker
from app.models import Deployment, DeploymentArtifact
from app.models.enums import ArtifactKind, DeploymentStatus, ReleaseStatus
from app.services import artifacts, hosting


def can_symlink() -> bool:
    folder = Path(tempfile.mkdtemp(prefix="pweb-link-"))
    try:
        os.symlink("target", folder / "link")
    except OSError:
        return False
    return True


needs_symlinks = pytest.mark.skipif(
    not can_symlink(),
    reason="creating symbolic links needs extra rights here; run in the Linux test image",
)


def bundle(files: dict[str, bytes | str]) -> bytes:
    """A .tar.gz shaped like the packager's: folders, then regular files, relative names."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        folders = sorted({str(Path(name).parent).replace("\\", "/") for name in files} - {"."})
        for folder in folders:
            info = tarfile.TarInfo(folder)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            archive.addfile(info)
        for name, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def site(title: str, **extra: str) -> dict[str, bytes | str]:
    return {"index.html": f"<h1>{title}</h1>", "assets/app.js": f"// {title}", **extra}


def finish_build(
    deployment_id: str | uuid.UUID,
    files: dict[str, bytes | str] | None = None,
    *,
    status: DeploymentStatus = DeploymentStatus.READY,
    archive: bytes | None = None,
    settings: Settings | None = None,
) -> None:
    settings = settings or get_settings()
    deployment_id = uuid.UUID(str(deployment_id))
    now = datetime.now(UTC)
    with get_sessionmaker()() as db:
        deployment = db.get(Deployment, deployment_id)
        assert deployment is not None
        values: dict = {"status": status, "started_at": now, "finished_at": now}
        if status == DeploymentStatus.READY:
            data = archive if archive is not None else bundle(files or site("hello"))
            tar_path, manifest_path = artifacts.relative_paths(deployment.project_id, deployment_id)
            path = artifacts.resolve(settings, tar_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            artifacts.resolve(settings, manifest_path).write_text("{}", encoding="utf-8")
            db.add(
                DeploymentArtifact(
                    deployment_id=deployment_id,
                    kind=ArtifactKind.STATIC_BUNDLE,
                    storage_path=tar_path,
                    size_bytes=len(data),
                    content_bytes=len(data),
                    file_count=len(files or {}),
                    sha256=hashlib.sha256(data).hexdigest(),
                )
            )
            values["release_status"] = ReleaseStatus.PENDING
        else:
            values["error_message"] = "Build command exited with code 1"
        db.execute(update(Deployment).where(Deployment.id == deployment_id).values(**values))
        hosting.notify(db)
        db.commit()


def deploy(client, slug: str, files=None, *, environment: str = "production", **finish) -> dict:
    """Queue a deployment through the API and finish its build. Returns the queued body."""
    response = client.post(f"/api/projects/{slug}/deployments", json={"environment": environment})
    assert response.status_code == 201, response.text
    body = response.json()
    finish_build(body["id"], files, **finish)
    return body


def served(settings: Settings, hostname: str, path: str = "index.html") -> str | None:
    """What Nginx would serve: the file reached through the hostname's link, or None."""
    target = settings.sites_dir / "hosts" / hostname / path
    try:
        return target.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return None
