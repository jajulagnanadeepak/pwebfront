"""The site store: unpacked releases, and the hostnames that point at them.

    <sites_dir>/releases/<deployment id>/          the files of one deployment, read-only
    <sites_dir>/releases/.staging-<id>-<random>/   an unpack in progress
    <sites_dir>/hosts/<hostname> -> ../releases/<deployment id>

Nginx serves /srv/sites/hosts/$host and resolves the link on every request. A switch writes a
new link beside the old one and renames it over it: rename(2) is atomic, so every request is
served entirely by the old release or entirely by the new one, and a release is complete
before any link points at it (it is unpacked under a staging name and renamed into place).

Nothing here trusts the archive: the worker checked it when it wrote it and the SHA-256 was
checked when it was opened, but names, types, sizes and counts are checked again.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import stat
import tarfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import IO

_HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")
_STAGING = ".staging-"
_LINK_TEMP = ".link-"
STAGING_MAX_AGE = 3600
FILE_MODE = 0o444
DIR_MODE = 0o555


class UnpackError(Exception):
    pass


def valid_hostname(hostname: str) -> bool:
    return bool(_HOSTNAME.match(hostname)) and ".." not in hostname


def _member_parts(name: str) -> tuple[str, ...]:
    if "\\" in name or any(ord(char) < 32 for char in name):
        raise UnpackError(f"Unsafe name in the artifact: {name!r}")
    pure = PurePosixPath(name)
    parts = tuple(part for part in pure.parts if part != ".")
    if pure.is_absolute() or ".." in parts:
        raise UnpackError(f"Unsafe name in the artifact: {name!r}")
    return parts


@dataclass
class ApplyResult:
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    # Hostnames whose release is not on disk. Their old link, if any, is left serving.
    missing: list[str] = field(default_factory=list)


class SiteStore:
    def __init__(self, root: Path, *, max_bytes: int, max_files: int) -> None:
        self.root = root
        self.releases = root / "releases"
        self.hosts = root / "hosts"
        self.max_bytes = max_bytes
        self.max_files = max_files

    def ensure(self) -> None:
        for folder in (self.releases, self.hosts):
            folder.mkdir(parents=True, exist_ok=True)

    # Releases

    def release_path(self, deployment_id: uuid.UUID) -> Path:
        return self.releases / str(deployment_id)

    def has_release(self, deployment_id: uuid.UUID) -> bool:
        path = self.release_path(deployment_id)
        return path.is_dir() and not path.is_symlink()

    def release_ids(self) -> set[uuid.UUID]:
        ids = set()
        for entry in self.releases.iterdir():
            try:
                ids.add(uuid.UUID(entry.name))
            except ValueError:
                continue
        return ids

    def unpack(self, deployment_id: uuid.UUID, stream: IO[bytes]) -> int:
        """Unpack a .tar.gz as the release of a deployment. Returns the number of files.
        Idempotent: an existing release is complete by construction and is kept."""
        final = self.release_path(deployment_id)
        if self.has_release(deployment_id):
            return sum(1 for item in final.rglob("*") if item.is_file())
        staging = self.releases / f"{_STAGING}{deployment_id}-{secrets.token_hex(4)}"
        staging.mkdir(mode=0o755)
        try:
            files = self._extract(stream, staging)
            if not (staging / "index.html").is_file():
                raise UnpackError("The artifact has no index.html at its top.")
            self._seal(staging, self.file_time(deployment_id))
            try:
                staging.rename(final)
            except OSError:
                if not self.has_release(deployment_id):
                    raise
                self._remove_tree(staging)  # Another agent finished the same release first.
            return files
        except BaseException:
            self._remove_tree(staging)
            raise

    def _extract(self, stream: IO[bytes], target: Path) -> int:
        files = total = 0
        seen: set[tuple[str, ...]] = set()
        try:
            with tarfile.open(fileobj=stream, mode="r|gz") as archive:
                for member in archive:
                    parts = _member_parts(member.name)
                    if not parts:
                        continue
                    if parts in seen:
                        raise UnpackError(f"Duplicate name in the artifact: {member.name!r}")
                    seen.add(parts)
                    # Folders are created only here, so no path below `target` is a link.
                    path = target.joinpath(*parts)
                    if member.isdir():
                        path.mkdir(mode=0o755, parents=True, exist_ok=True)
                        continue
                    if not member.isfile():
                        raise UnpackError(f"Only files and folders are served: {member.name!r}")
                    files += 1
                    total += member.size
                    if files > self.max_files:
                        raise UnpackError(f"The artifact has more than {self.max_files} files.")
                    if total > self.max_bytes:
                        raise UnpackError("The artifact is larger than the output limit.")
                    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
                    source = archive.extractfile(member)
                    if source is None:
                        raise UnpackError(f"Could not read {member.name!r}")
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                    descriptor = os.open(path, flags | getattr(os, "O_BINARY", 0), 0o644)
                    with os.fdopen(descriptor, "wb") as handle:
                        shutil.copyfileobj(source, handle, 1024 * 1024)
        except FileExistsError as exc:
            raise UnpackError("The artifact names one file twice.") from exc
        except (tarfile.ReadError, tarfile.CompressionError, EOFError) as exc:
            raise UnpackError(f"The artifact is not a readable archive: {exc}") from exc
        except (tarfile.TarError, OSError) as exc:
            raise UnpackError(f"The artifact could not be unpacked: {exc}") from exc
        return files

    @staticmethod
    def file_time(deployment_id: uuid.UUID) -> int:
        """The modification time every file of a release gets.

        Nginx's ETag is the file's time and size, and browsers revalidate with it. Files of
        two releases at the same path, with the same size, must never share a time, or a
        browser could keep the old one after a switch. Unpack times can collide (several
        releases unpack in one second); a time derived from the deployment id does not, in
        practice (one in 500 million per pair), and If-Modified-Since is matched exactly."""
        return 1_500_000_000 + deployment_id.int % 500_000_000

    def _seal(self, root: Path, stamp: int) -> None:
        """Make a release read-only, so nothing changes it after it is served."""
        for current, folders, names in os.walk(root, topdown=False):
            for name in names:
                full = os.path.join(current, name)
                os.utime(full, (stamp, stamp))
                os.chmod(full, FILE_MODE)
            for name in folders:
                os.chmod(os.path.join(current, name), DIR_MODE)
        os.chmod(root, DIR_MODE)

    @staticmethod
    def _remove_tree(path: Path) -> None:
        if not path.exists() and not path.is_symlink():
            return
        if path.is_symlink():
            path.unlink()
            return
        for current, folders, _ in os.walk(path):
            os.chmod(current, 0o700)
            for name in folders:
                full = os.path.join(current, name)
                if not os.path.islink(full):
                    os.chmod(full, 0o700)
        shutil.rmtree(path, ignore_errors=True)

    def remove_release(self, deployment_id: uuid.UUID) -> None:
        self._remove_tree(self.release_path(deployment_id))

    # Hostnames

    def _target(self, deployment_id: uuid.UUID) -> str:
        return f"../releases/{deployment_id}"

    def linked(self) -> dict[str, uuid.UUID | None]:
        """Every hostname link and the release it points at (None if it points elsewhere)."""
        links: dict[str, uuid.UUID | None] = {}
        for entry in self.hosts.iterdir():
            if entry.name.startswith(".") or not entry.is_symlink():
                continue
            target = os.readlink(entry)
            try:
                links[entry.name] = uuid.UUID(PurePosixPath(target).name)
            except ValueError:
                links[entry.name] = None
        return links

    def link(self, hostname: str, deployment_id: uuid.UUID) -> bool:
        """Point a hostname at a release, atomically. Returns whether anything changed."""
        if not valid_hostname(hostname):
            raise ValueError(f"Not a hostname: {hostname!r}")
        link = self.hosts / hostname
        target = self._target(deployment_id)
        if link.is_symlink() and os.readlink(link) == target:
            return False
        temporary = self.hosts / f"{_LINK_TEMP}{secrets.token_hex(6)}"
        os.symlink(target, temporary, target_is_directory=True)
        try:
            os.replace(temporary, link)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
        return True

    def unlink(self, hostname: str) -> None:
        (self.hosts / hostname).unlink(missing_ok=True)

    def apply(self, wanted: dict[str, uuid.UUID]) -> ApplyResult:
        """Make the hostname links match `wanted`. A hostname whose release is missing keeps
        its current link: serving the previous release beats serving nothing."""
        result = ApplyResult()
        for hostname, deployment_id in sorted(wanted.items()):
            if not self.has_release(deployment_id):
                result.missing.append(hostname)
                continue
            if self.link(hostname, deployment_id):
                result.changed.append(hostname)
        for hostname in sorted(set(self.linked()) - set(wanted)):
            self.unlink(hostname)
            result.removed.append(hostname)
        return result

    def collect(self, keep: set[uuid.UUID]) -> list[uuid.UUID]:
        """Remove releases nothing needs: not in `keep` and not the target of any link. Also
        removes unpacks and link files left behind by a crash."""
        in_use = keep | {target for target in self.linked().values() if target}
        removed = []
        for deployment_id in self.release_ids() - in_use:
            self.remove_release(deployment_id)
            removed.append(deployment_id)
        cutoff = time.time() - STAGING_MAX_AGE
        for folder, prefix in ((self.releases, _STAGING), (self.hosts, _LINK_TEMP)):
            for entry in folder.iterdir():
                if entry.name.startswith(prefix):
                    try:
                        old = entry.lstat().st_mtime < cutoff
                    except FileNotFoundError:
                        continue
                    if old:
                        self._remove_tree(entry)
        return removed

    def stats(self) -> tuple[int, int]:
        """(hostname links, releases) on disk."""
        return len(self.linked()), len(self.release_ids())


def is_read_only(path: Path) -> bool:
    mode = path.stat().st_mode
    return not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
