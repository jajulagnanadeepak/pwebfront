"""What the worker reports about its Docker host, for the monitoring page.

The worker is the only service that can reach Docker, so it looks for the others: the engine,
the platform's own containers (found by the Compose project label of the worker's container),
their state, health, CPU and memory, and this platform's running build containers. Only
names, states and numbers are reported: never environment variables or command lines.
"""

from __future__ import annotations

import json
import logging
import socket
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings
from app.worker.sandbox import INSTANCE_LABEL, MANAGED_LABEL, Docker, DockerError

logger = logging.getLogger("pweb.worker")

COMPOSE_PROJECT = "com.docker.compose.project"
COMPOSE_SERVICE = "com.docker.compose.service"
_UNITS = {
    "b": 1,
    "kb": 1000,
    "kib": 1024,
    "mb": 1000**2,
    "mib": 1024**2,
    "gb": 1000**3,
    "gib": 1024**3,
    "tb": 1000**4,
    "tib": 1024**4,
}


def parse_size(text: str) -> int | None:
    """'12.5MiB' -> bytes, as `docker stats` writes sizes."""
    text = text.strip().lower()
    number = text.rstrip("abcdefghijklmnopqrstuvwxyz")
    unit = text[len(number) :].strip() or "b"
    try:
        return int(float(number) * _UNITS[unit])
    except (ValueError, KeyError):
        return None


def parse_percent(text: str) -> float | None:
    try:
        return round(float(text.strip().rstrip("%")), 2)
    except ValueError:
        return None


def _json_lines(output: str) -> list[dict[str, Any]]:
    rows = []
    for line in output.splitlines():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def _labels(text: str) -> dict[str, str]:
    labels = {}
    for item in (text or "").split(","):
        name, _, value = item.partition("=")
        if name:
            labels[name] = value
    return labels


def compose_project(docker: Docker) -> str | None:
    """The Compose project of the worker's own container; None outside Compose."""
    try:
        result = docker.run(
            "inspect",
            socket.gethostname(),
            "--format",
            f'{{{{index .Config.Labels "{COMPOSE_PROJECT}"}}}}',
            timeout=15,
            check=False,
        )
    except DockerError:
        return None
    name = result.stdout.strip()
    return name if result.returncode == 0 and name and name != "<no value>" else None


def collect(docker: Docker, settings: Settings, project: str | None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "collected_at": datetime.now(UTC).isoformat(),
        "compose_project": project,
    }
    info = docker.run("info", "--format", "{{json .}}", timeout=20)
    engine = json.loads(info.stdout or "{}")
    report["engine"] = {
        "version": engine.get("ServerVersion"),
        "os": engine.get("OperatingSystem"),
        "cpus": engine.get("NCPU"),
        "memory_bytes": engine.get("MemTotal"),
        "containers_running": engine.get("ContainersRunning"),
        "images": engine.get("Images"),
    }

    builds = docker.run(
        "ps",
        "--filter",
        f"label={MANAGED_LABEL}=1",
        "--filter",
        f"label={INSTANCE_LABEL}={settings.instance_id}",
        "--format",
        "{{json .}}",
        timeout=20,
        check=False,
    )
    report["build_containers"] = len(_json_lines(builds.stdout))

    containers: list[dict[str, Any]] = []
    if project:
        listed = docker.run(
            "ps",
            "-a",
            "--filter",
            f"label={COMPOSE_PROJECT}={project}",
            "--format",
            "{{json .}}",
            timeout=20,
        )
        rows = _json_lines(listed.stdout)
        ids = [row["ID"] for row in rows if row.get("State") == "running"]
        stats: dict[str, dict[str, Any]] = {}
        if ids:
            measured = docker.run(
                "stats", "--no-stream", "--format", "{{json .}}", *ids, timeout=30, check=False
            )
            for row in _json_lines(measured.stdout):
                stats[row.get("ID", "")[:12]] = row
        for row in rows:
            labels = _labels(row.get("Labels", ""))
            status = row.get("Status", "")
            health = None
            for word in ("healthy", "unhealthy", "starting"):
                if f"({word})" in status or f"(health: {word})" in status:
                    health = word
                    break
            measured_row = stats.get(row.get("ID", "")[:12], {})
            usage, _, limit = measured_row.get("MemUsage", "").partition("/")
            containers.append(
                {
                    "name": row.get("Names"),
                    "service": labels.get(COMPOSE_SERVICE),
                    "image": row.get("Image"),
                    "state": row.get("State"),
                    "health": health,
                    "status": status,
                    "cpu_percent": parse_percent(measured_row.get("CPUPerc", "")),
                    "memory_bytes": parse_size(usage) if usage else None,
                    "memory_limit_bytes": parse_size(limit) if limit else None,
                    "pids": int(measured_row["PIDs"])
                    if str(measured_row.get("PIDs", "")).isdigit()
                    else None,
                }
            )
    containers.sort(key=lambda item: item.get("service") or item.get("name") or "")
    report["containers"] = containers
    return report
