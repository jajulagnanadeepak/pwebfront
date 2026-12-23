"""Reusable field types. Build input is constrained here because Phase 2 will execute it."""

from __future__ import annotations

import ipaddress
import re
from typing import Annotated
from urllib.parse import urlsplit

import idna
from pydantic import AfterValidator, StringConstraints

_BRANCH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./#+-]*$")
_PATH = re.compile(r"^[A-Za-z0-9_@. -]+(/[A-Za-z0-9_@. -]+)*$")
_REPO_PATH = re.compile(r"^(/[A-Za-z0-9_.~-]+){2,}$")


def _branch(value: str) -> str:
    bad = ("..", "//", "/.", ".lock")
    if not _BRANCH.match(value) or any(b in value for b in bad) or value.endswith(("/", ".")):
        raise ValueError("Enter a valid branch name, such as main.")
    return value


def _relative_path(value: str) -> str:
    value = value.removeprefix("./").rstrip("/") or "."
    if not _PATH.match(value) or ".." in value.split("/"):
        raise ValueError("Enter a path inside the repository, such as apps/web.")
    return value


def safe_relative_path(value: str) -> str | None:
    """The normalised path if it stays inside its folder, otherwise None.

    Used again by the build worker on paths that came from repository files, not only from
    the API, because a configuration file is untrusted input too.
    """
    try:
        return _relative_path(value.strip())
    except ValueError:
        return None


def _command(value: str) -> str:
    if any(ord(char) < 32 for char in value):
        raise ValueError("Enter the command on a single line.")
    return value


def _public_host(host: str) -> str:
    """Normalise a hostname and reject addresses and names that are not public DNS names."""
    host = host.lower().rstrip(".")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ValueError("Use a domain name, not an IP address.")
    try:
        ascii_host = idna.encode(host, uts46=True).decode()
    except idna.IDNAError as exc:
        raise ValueError("Enter a valid domain, such as www.example.com.") from exc
    labels = ascii_host.split(".")
    if len(labels) < 2 or labels[-1] in {"localhost", "local", "internal"} or labels[-1].isdigit():
        raise ValueError("Enter a public domain, such as www.example.com.")
    return ascii_host


def _repository_url(value: str) -> str:
    message = "Enter an HTTPS repository URL, such as https://github.com/you/app."
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError(message) from exc
    if parts.username or parts.password:
        raise ValueError("Remove the credentials from the URL. Never store tokens here.")
    path = parts.path.rstrip("/").removesuffix(".git")
    if parts.scheme != "https" or not parts.hostname or parts.query or parts.fragment:
        raise ValueError(message)
    if not _REPO_PATH.match(path) or any(p in {".", ".."} for p in path.split("/")):
        raise ValueError(message)
    host = _public_host(parts.hostname)
    return f"https://{host}{f':{port}' if port and port != 443 else ''}{path}"


_SUBDOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")
# Names a project may not take: they mean something else, or look like it, to visitors.
RESERVED_SUBDOMAINS = frozenset(
    {
        "new",
        "www",
        "api",
        "app",
        "admin",
        "static",
        "assets",
        "mail",
        "pweb",
        "localhost",
        "dashboard",
        "traefik",
        "sites",
        "status",
        "docs",
        "login",
        "auth",
        "webhooks",
    }
)


def subdomain(value: str) -> str:
    """One DNS label. `--` is refused: deployment addresses use it (<subdomain>--<number>)."""
    value = value.strip().lower()
    if not _SUBDOMAIN.match(value):
        raise ValueError(
            "Use 1 to 50 lowercase letters, digits and hyphens, starting and ending with a "
            "letter or digit."
        )
    if "--" in value:
        raise ValueError("Two hyphens in a row are kept for deployment addresses.")
    if value in RESERVED_SUBDOMAINS:
        raise ValueError(f"{value} is reserved. Choose another name.")
    return value


def _no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Values cannot contain NUL characters.")
    return value


PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
BranchName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_branch),
]
RelativePath = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=255), AfterValidator(_relative_path)
]
Command = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=500), AfterValidator(_command)
]
RepositoryUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=500), AfterValidator(_repository_url)
]
Hostname = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=253), AfterValidator(_public_host)
]
Subdomain = Annotated[str, StringConstraints(max_length=60), AfterValidator(subdomain)]
VariableKey = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=128, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$"),
]
# Whitespace in passwords is significant, so it is not trimmed.
Password = Annotated[str, StringConstraints(min_length=10, max_length=128)]
SecretValue = Annotated[str, StringConstraints(max_length=32_768), AfterValidator(_no_nul)]
