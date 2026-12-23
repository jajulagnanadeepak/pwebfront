"""Where finished builds are kept, and how to read them back safely.

Layout under PWEB_ARTIFACTS_DIR:

    <project id>/<deployment id>.tar.gz          the files, gzip-compressed tar
    <project id>/<deployment id>.manifest.json   every file with its size and SHA-256

Rows store paths relative to the directory. The archive holds only regular files and folders
with relative, normalised names; the worker checked every entry when it wrote it. Phase 3
hosting reads it through `open_verified`, which checks the SHA-256 first.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import IO, Any

from app.core.config import Settings
from app.models import DeploymentArtifact


class ArtifactMissing(Exception):
    pass


class ArtifactCorrupt(Exception):
    pass


def relative_paths(project_id: uuid.UUID, deployment_id: uuid.UUID) -> tuple[str, str]:
    folder = PurePosixPath(str(project_id))
    return (
        str(folder / f"{deployment_id}.tar.gz"),
        str(folder / f"{deployment_id}.manifest.json"),
    )


def resolve(settings: Settings, storage_path: str) -> Path:
    """The absolute path of a stored file. Refuses anything that would leave the directory."""
    root = settings.artifacts_dir.resolve()
    pure = PurePosixPath(storage_path)
    if pure.is_absolute() or ".." in pure.parts or not pure.parts:
        raise ArtifactMissing(storage_path)
    path = (root / Path(*pure.parts)).resolve()
    if not path.is_relative_to(root):
        raise ArtifactMissing(storage_path)
    return path


def manifest_path(storage_path: str) -> str:
    return storage_path.removesuffix(".tar.gz") + ".manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_verified(settings: Settings, artifact: DeploymentArtifact) -> IO[bytes]:
    """Open an artifact after checking that its bytes still match the recorded SHA-256."""
    path = resolve(settings, artifact.storage_path)
    if not path.is_file():
        raise ArtifactMissing(artifact.storage_path)
    if sha256_file(path) != artifact.sha256:
        raise ArtifactCorrupt(artifact.storage_path)
    return path.open("rb")


def read_manifest(settings: Settings, artifact: DeploymentArtifact) -> dict[str, Any]:
    path = resolve(settings, manifest_path(artifact.storage_path))
    if not path.is_file():
        raise ArtifactMissing(path.name)
    return json.loads(path.read_text(encoding="utf-8"))


def remove_project(settings: Settings, project_id: uuid.UUID) -> None:
    """Delete every stored artifact of a project. Called after the project row is deleted."""
    folder = resolve(settings, str(project_id))
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
