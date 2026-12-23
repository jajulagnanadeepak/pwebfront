"""Turns the tar stream of a build output into a stored, checked artifact.

The tar comes from inside the sandbox, so every entry is treated as hostile:

- names must be relative and normalised: no absolute paths, no "..", no backslashes, no
  control characters, no duplicates;
- only regular files and folders are kept. Symbolic links, hard links, devices and pipes are
  dropped and reported, so nothing in the artifact can point outside it;
- version-control folders and .env files are dropped;
- the total size and the number of files are limited;
- the output must have an index.html at its top level.

Nothing is extracted. Entries are copied straight into a new gzip-compressed tar with fixed
owners and permissions, written to a temporary file and renamed into place once complete.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import secrets
import tarfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

_BAD_NAME = re.compile(r"[\x00-\x1f\x7f\\]")
_DROPPED_FOLDERS = {".git", ".svn", ".hg"}
REQUIRED_FILE = "index.html"


class PackagingError(Exception):
    """The output cannot become an artifact. The message is shown to the user."""


@dataclass
class PackageResult:
    storage_path: str
    manifest_path: str
    size_bytes: int
    content_bytes: int
    file_count: int
    sha256: str
    skipped: list[str] = field(default_factory=list)


class _HashingWriter(io.RawIOBase):
    def __init__(self, target: IO[bytes]) -> None:
        self.target = target
        self.digest = hashlib.sha256()
        self.size = 0

    def writable(self) -> bool:
        return True

    def write(self, data: bytes) -> int:  # type: ignore[override]
        self.digest.update(data)
        self.size += len(data)
        self.target.write(data)
        return len(data)


class _HashingReader(io.RawIOBase):
    def __init__(self, source: IO[bytes]) -> None:
        self.source = source
        self.digest = hashlib.sha256()

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray) -> int:  # type: ignore[override]
        data = self.source.read(len(buffer))
        self.digest.update(data)
        buffer[: len(data)] = data
        return len(data)


def safe_name(name: str) -> str:
    """The normalised relative path of a tar entry, or PackagingError if it is not one."""
    if _BAD_NAME.search(name):
        raise PackagingError(f"The build output contains a file with an unsafe name: {name!r}.")
    if name.startswith("/"):
        raise PackagingError(f"The build output contains an absolute path: {name!r}.")
    stripped = name.removeprefix("./").rstrip("/")
    if stripped in {"", "."}:
        return ""
    parts = stripped.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise PackagingError(f"The build output contains a path that leaves its folder: {name!r}.")
    normal = posixpath.normpath(stripped)
    if normal != stripped or normal.startswith(".."):
        raise PackagingError(f"The build output contains an unsafe path: {name!r}.")
    return normal


def _dropped(name: str) -> bool:
    parts = name.split("/")
    return any(part in _DROPPED_FOLDERS for part in parts) or parts[-1].startswith(".env")


def package(
    stream: IO[bytes],
    root: Path,
    storage_path: str,
    manifest_path: str,
    *,
    max_bytes: int,
    max_files: int,
) -> PackageResult:
    destination = root / storage_path
    manifest_file = root / manifest_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.tmp")
    files: list[dict] = []
    seen: set[str] = set()
    skipped: list[str] = []
    total = 0

    try:
        with temporary.open("wb") as handle:
            hasher = _HashingWriter(handle)
            with (
                gzip.GzipFile(fileobj=hasher, mode="wb", mtime=0) as compressed,
                tarfile.open(fileobj=compressed, mode="w|", format=tarfile.PAX_FORMAT) as out,
                tarfile.open(fileobj=stream, mode="r|") as source,
            ):
                for member in source:
                    name = safe_name(member.name)
                    if not name:
                        continue
                    if name in seen:
                        raise PackagingError(f"The build output lists {name!r} twice.")
                    seen.add(name)
                    if _dropped(name):
                        skipped.append(f"{name} (not published)")
                        continue
                    if member.isdir():
                        info = tarfile.TarInfo(name)
                        info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, member.mtime
                        out.addfile(info)
                    elif member.isreg():
                        total += member.size
                        if total > max_bytes:
                            raise PackagingError(
                                f"The build output is larger than {max_bytes // 2**20} MB."
                            )
                        if len(files) + 1 > max_files:
                            raise PackagingError(
                                f"The build output has more than {max_files} files."
                            )
                        data = source.extractfile(member)
                        if data is None:
                            raise PackagingError(f"Could not read {name!r} from the output.")
                        reader = _HashingReader(data)
                        info = tarfile.TarInfo(name)
                        info.size, info.mode, info.mtime = member.size, 0o644, member.mtime
                        out.addfile(info, io.BufferedReader(reader))
                        files.append(
                            {"path": name, "size": member.size, "sha256": reader.digest.hexdigest()}
                        )
                    else:
                        kind = "link" if member.issym() or member.islnk() else "special file"
                        skipped.append(f"{name} ({kind}, not published)")
            handle.flush()
            os.fsync(handle.fileno())
        if not any(entry["path"] == REQUIRED_FILE for entry in files):
            raise PackagingError(
                "The output folder has no index.html at its top level. Check the output folder "
                "setting: it must be the folder the build writes the site into."
            )
        os.replace(temporary, destination)
    except (tarfile.TarError, EOFError) as exc:
        temporary.unlink(missing_ok=True)
        raise PackagingError(f"The build output could not be read: {exc}") from exc
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

    manifest = {
        "format": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "sha256": hasher.digest.hexdigest(),
        "file_count": len(files),
        "content_bytes": total,
        "files": files,
        "skipped": skipped,
    }
    temporary_manifest = manifest_file.with_name(f".{manifest_file.name}.tmp")
    temporary_manifest.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    os.replace(temporary_manifest, manifest_file)
    return PackageResult(
        storage_path=storage_path,
        manifest_path=manifest_path,
        size_bytes=hasher.size,
        content_bytes=total,
        file_count=len(files),
        sha256=hasher.digest.hexdigest(),
        skipped=skipped,
    )
