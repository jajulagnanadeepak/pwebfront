"""Traefik's site routes, written as a file that Traefik watches.

One router per hostname and entry point (`web` for HTTP, `websecure` for HTTPS), all to the
Nginx service. The file is JSON, which YAML 1.2 (and Traefik's parser) reads as YAML. It is
written to a temporary name and renamed into place, and only when its content changes, so
Traefik never reads half a file and reloads only on real changes. If the agent stops, the
last file stays and Traefik keeps routing: serving never depends on the agent running.

Middlewares (defined in infrastructure/traefik/routes.yml, always present):
- pweb-spa sets X-PWeb-Fallback: spa, so Nginx answers unknown paths with /index.html;
- pweb-files removes that header, so a visitor cannot ask for the fallback themselves.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from collections.abc import Iterable
from pathlib import Path

from app.hosting.store import valid_hostname
from app.services.hosting import Route

ROUTES_FILE = "sites.yml"
PRIORITY = 10  # Above the catch-all (1), below the dashboard (50) and API (100).


def router_name(hostname: str) -> str:
    return "site-" + hashlib.sha256(hostname.encode()).hexdigest()[:16]


def render(routes: Iterable[Route], certificates: dict[str, tuple[str, str]], service: str) -> dict:
    """The dynamic configuration for these routes. `certificates` maps a hostname to the
    certificate and key paths as the gateway sees them."""
    routers: dict[str, dict] = {}
    for route in sorted(routes, key=lambda item: item.hostname):
        if not valid_hostname(route.hostname):
            continue  # Never let a value reach a rule unless it is a plain hostname.
        base = {
            "rule": f"Host(`{route.hostname}`)",
            "service": service,
            "priority": PRIORITY,
            "middlewares": ["pweb-spa@file" if route.spa_fallback else "pweb-files@file"],
        }
        name = router_name(route.hostname)
        routers[name] = {**base, "entryPoints": ["web"]}
        routers[f"{name}-tls"] = {**base, "entryPoints": ["websecure"], "tls": {}}
    # With no routes the file is an empty document: Traefik refuses an empty `http` section,
    # and that error would drop the platform's own routes from the same provider.
    config: dict = {"http": {"routers": routers}} if routers else {}
    if certificates:
        config["tls"] = {
            "certificates": [
                {"certFile": cert, "keyFile": key}
                for _, (cert, key) in sorted(certificates.items())
            ]
        }
    return config


class GatewayWriter:
    def __init__(self, directory: Path, gateway_directory: str = "") -> None:
        self.directory = directory
        # Where the gateway mounts the same folder, for the certificate paths in the file.
        self.gateway_directory = gateway_directory.rstrip("/") or directory.as_posix()

    @property
    def path(self) -> Path:
        return self.directory / ROUTES_FILE

    def gateway_path(self, local: Path) -> str:
        relative = local.relative_to(self.directory).as_posix()
        return f"{self.gateway_directory}/{relative}"

    def write(self, config: dict) -> bool:
        """Write the file if it changed. Returns whether it did."""
        self.directory.mkdir(parents=True, exist_ok=True)
        content = json.dumps(config, indent=2, sort_keys=True) + "\n"
        try:
            if self.path.read_text(encoding="utf-8") == content:
                return False
        except FileNotFoundError:
            pass
        # Traefik reads only .yml, .yaml and .toml files, so the temporary file is ignored.
        temporary = self.directory / f".{ROUTES_FILE}.{secrets.token_hex(4)}.tmp"
        temporary.write_text(content, encoding="utf-8")
        os.chmod(temporary, 0o644)
        os.replace(temporary, self.path)
        return True

    def read(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
