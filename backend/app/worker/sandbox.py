"""Build steps in locked-down containers, driven through the Docker CLI.

Every step of a deployment is its own container, created from the builder image with:

- user 1000, every Linux capability dropped, no-new-privileges, a read-only root filesystem
  and a small tmpfs for /tmp;
- memory (without swap), CPU and process-count limits;
- either no network, or the dedicated builds network (no container-to-container traffic);
- one shared workspace: a tmpfs Docker volume with a hard size limit, which is the disk limit.
  Docker unmounts (and so empties) a tmpfs volume when no container uses it, so a "holder"
  container that only sleeps keeps it mounted between steps;
- no Docker socket, no host folders, and no platform secret in its environment.

Secrets reach a step through its standard input (see builder/scripts/step.mjs), so they never
appear in a command line, in `docker inspect`, or on disk.

The worker process itself talks to Docker with a minimal environment, so none of its own
settings (database password, encryption key) can leak into a container either.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from app.core.config import Settings

logger = logging.getLogger("pweb.worker")

# Seconds between attempts to kill a step that must stop.
KILL_RETRY = 1.0
MANAGED_LABEL = "pweb.managed"
DEPLOYMENT_LABEL = "pweb.deployment"
ATTEMPT_LABEL = "pweb.attempt"
INSTANCE_LABEL = "pweb.instance"
WORKSPACE = "/workspace"
SOURCE = "/workspace/src"
BUILD_UID = "1000:1000"
MAX_LINE = 4000
TAIL_LINES = 40
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[@-Z\\-_]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# Variables the Docker CLI may need. Everything else, PWEB_* above all, is left out.
_CLI_ENVIRONMENT = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "PROGRAMFILES",
    "XDG_RUNTIME_DIR",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_CERT_PATH",
    "DOCKER_TLS_VERIFY",
)

OutputHandler = Callable[[str, str], None]  # (stream, line)


class DockerError(Exception):
    """Docker itself failed (daemon down, image missing). Not the build's fault."""


def clean_line(raw: bytes) -> str:
    """One readable log line: progress-bar redraws collapsed, colours and controls removed."""
    text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
    if "\r" in text:
        parts = [part for part in text.split("\r") if part.strip()]
        text = parts[-1] if parts else ""
    text = _CONTROL.sub("", _ANSI.sub("", text)).rstrip()
    if len(text) > MAX_LINE:
        text = text[:MAX_LINE] + " [line shortened]"
    return text


@dataclass(frozen=True)
class Limits:
    memory_mb: int
    cpus: float
    pids: int
    disk_mb: int
    tmp_mb: int

    @classmethod
    def from_settings(cls, settings: Settings) -> Limits:
        return cls(
            settings.build_memory_mb,
            settings.build_cpus,
            settings.build_pids,
            settings.build_disk_mb,
            settings.build_tmp_mb,
        )

    @property
    def container_memory_mb(self) -> int:
        # Writes to a tmpfs count as memory of the container that writes them, so the limit
        # covers the processes plus a full workspace. The workspace's own size stops disk use.
        return self.memory_mb + self.disk_mb + self.tmp_mb


@dataclass
class StepResult:
    exit_code: int
    seconds: float
    timed_out: bool = False
    stopped: bool = False
    oom_killed: bool = False
    tail: deque[str] = field(default_factory=lambda: deque(maxlen=TAIL_LINES))
    # With consume_stdout: what the consumer returned, or the exception it raised.
    value: Any = None
    error: BaseException | None = None

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not (self.timed_out or self.stopped or self.oom_killed)

    def mentions(self, *needles: str) -> bool:
        text = "\n".join(self.tail).lower()
        return any(needle.lower() in text for needle in needles)


class Docker:
    def __init__(self, binary: str = "docker") -> None:
        self.binary = binary
        self.environment = {k: v for k, v in os.environ.items() if k.upper() in _CLI_ENVIRONMENT}

    def run(
        self, *args: str, timeout: float = 120, check: bool = True, input: bytes | None = None
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(  # noqa: S603 - fixed binary, arguments are a list
                [self.binary, *args],
                input=input,
                capture_output=True,
                timeout=timeout,
                env=self.environment,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DockerError(f"docker {args[0]} failed: {exc}") from exc
        completed = subprocess.CompletedProcess(
            result.args,
            result.returncode,
            result.stdout.decode(errors="replace"),
            result.stderr.decode(errors="replace"),
        )
        if check and result.returncode != 0:
            raise DockerError(f"docker {args[0]}: {completed.stderr.strip()[:500]}")
        return completed

    def popen(self, *args: str) -> subprocess.Popen[bytes]:
        try:
            return subprocess.Popen(  # noqa: S603 - fixed binary, arguments are a list
                [self.binary, *args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=self.environment,
            )
        except OSError as exc:
            raise DockerError(f"Could not start docker: {exc}") from exc

    def available(self) -> bool:
        try:
            self.run("version", "--format", "{{.Server.Version}}", timeout=15)
        except DockerError:
            return False
        return True

    def remove_labelled(self, label: str) -> int:
        """Remove every container and volume carrying a label. Returns how many were found."""
        found = 0
        containers = self.run("ps", "-aq", "--filter", f"label={label}", check=False).stdout
        ids = containers.split()
        if ids:
            found += len(ids)
            self.run("rm", "-f", "-v", *ids, check=False, timeout=60)
        volumes = self.run("volume", "ls", "-q", "--filter", f"label={label}", check=False)
        names = volumes.stdout.split()
        if names:
            found += len(names)
            self.run("volume", "rm", "-f", *names, check=False, timeout=60)
        return found

    def managed_deployments(self, instance: str) -> set[str]:
        """Deployment ids of one platform that have containers or volumes on this host."""
        found: set[str] = set()
        template = f'{{{{index .Labels "{DEPLOYMENT_LABEL}"}}}}'
        for kind in (("ps", "-a"), ("volume", "ls")):
            result = self.run(
                *kind,
                "--filter",
                f"label={INSTANCE_LABEL}={instance}",
                "--format",
                template,
                check=False,
            )
            found.update(line.strip() for line in result.stdout.splitlines() if line.strip())
        return found

    def ensure_network(self, name: str) -> None:
        if self.run("network", "inspect", name, check=False).returncode == 0:
            return
        self.run(
            "network",
            "create",
            "--driver",
            "bridge",
            # Builds on this network reach the internet but not each other.
            "--opt",
            "com.docker.network.bridge.enable_icc=false",
            "--label",
            f"{MANAGED_LABEL}=1",
            name,
        )


_image_lock = threading.Lock()


def builder_context_hash(context: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in context.rglob("*") if p.is_file()):
        digest.update(path.relative_to(context).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def ensure_builder_image(
    docker: Docker, settings: Settings, node: str, log: Callable[[str], None]
) -> str:
    """The builder image for a Node.js major, built with BuildKit if it does not exist yet."""
    tag = f"{settings.builder_image}:node{node}-{builder_context_hash(settings.builder_context)}"
    with _image_lock:
        if docker.run("image", "inspect", tag, check=False, timeout=30).returncode == 0:
            return tag
        log(f"Preparing the build image for Node.js {node}. This happens once per version.")
        last_error = ""
        for attempt in range(1, 3):
            process = docker.popen(
                "buildx",
                "build",
                "--load",
                "--progress=plain",
                "--build-arg",
                f"NODE_MAJOR={node}",
                "--label",
                f"{MANAGED_LABEL}.builder=1",
                "--tag",
                tag,
                str(settings.builder_context),
            )
            try:
                stdout, stderr = process.communicate(timeout=1800)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                process.communicate()
                message = f"Building the image {tag} took longer than 30 minutes."
                raise DockerError(message) from exc
            output = stderr + stdout  # BuildKit writes its progress to standard error
            if process.returncode == 0:
                log(f"Build image {tag} is ready.")
                return tag
            last_error = output.decode(errors="replace")[-800:]
            logger.warning("Building %s failed (attempt %s): %s", tag, attempt, last_error)
            time.sleep(3 * attempt)
        raise DockerError(f"Could not build the image {tag}: {last_error.strip()[-300:]}")


class Sandbox:
    """The containers and the workspace volume of one deployment attempt."""

    def __init__(
        self,
        docker: Docker,
        settings: Settings,
        deployment_id: uuid.UUID,
        attempt: int,
        stop: threading.Event,
    ) -> None:
        self.docker = docker
        self.settings = settings
        self.limits = Limits.from_settings(settings)
        self.deployment_id = deployment_id
        self.stop = stop
        self.labels = (
            f"{MANAGED_LABEL}=1",
            f"{DEPLOYMENT_LABEL}={deployment_id}",
            f"{ATTEMPT_LABEL}={deployment_id}.{attempt}",
            f"{INSTANCE_LABEL}={settings.instance_id}",
        )
        # Clean-up goes by attempt, so a worker that lost its lease can never remove the
        # containers of the attempt that replaced it.
        self.label = self.labels[2]
        self.prefix = f"pweb-{deployment_id.hex[:12]}-a{attempt}"
        self.volume = f"{self.prefix}-workspace"
        self._steps = 0

    def create(self, image: str) -> None:
        self.docker.ensure_network(self.settings.build_network)
        self.docker.run(
            "volume",
            "create",
            "--driver",
            "local",
            "--opt",
            "type=tmpfs",
            "--opt",
            "device=tmpfs",
            "--opt",
            f"o=size={self.limits.disk_mb}m,uid=1000,gid=1000,mode=0700",
            *(arg for label in self.labels for arg in ("--label", label)),
            self.volume,
        )
        self.docker.run(
            "run",
            "--detach",
            "--name",
            f"{self.prefix}-holder",
            *(arg for label in self.labels for arg in ("--label", label)),
            "--init",
            "--user",
            BUILD_UID,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--read-only",
            "--network",
            "none",
            "--memory",
            "32m",
            "--pids-limit",
            "8",
            "--mount",
            f"type=volume,src={self.volume},dst={WORKSPACE},readonly",
            "--entrypoint",
            "sleep",
            image,
            "infinity",
        )

    def destroy(self) -> int:
        return self.docker.remove_labelled(self.label)

    def _run_arguments(self, name: str, image: str, workdir: str, network: bool) -> list[str]:
        limits = self.limits
        memory = f"{limits.container_memory_mb}m"
        return [
            "run",
            "--interactive",
            "--name",
            name,
            *(arg for label in self.labels for arg in ("--label", label)),
            "--init",
            "--user",
            BUILD_UID,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--read-only",
            "--tmpfs",
            f"/tmp:rw,nosuid,nodev,size={limits.tmp_mb}m",  # noqa: S108 - inside the container
            "--memory",
            memory,
            "--memory-swap",
            memory,
            "--cpus",
            f"{limits.cpus:g}",
            "--pids-limit",
            str(limits.pids),
            "--ulimit",
            "nofile=8192:8192",
            "--ulimit",
            "core=0",
            "--network",
            self.settings.build_network if network else "none",
            "--hostname",
            "pweb-build",
            "--mount",
            f"type=volume,src={self.volume},dst={WORKSPACE}",
            "--workdir",
            workdir,
            image,
        ]

    def run(
        self,
        step: str,
        image: str,
        argv: list[str],
        *,
        workdir: str = WORKSPACE,
        network: bool = False,
        env: dict[str, str] | None = None,
        stdin: bytes = b"",
        deadline: float,
        on_output: OutputHandler | None = None,
        consume_stdout: Callable[[IO[bytes]], Any] | None = None,
    ) -> StepResult:
        """Run one step and wait for it. Kills it at the deadline or when `stop` is set.

        Output lines go to on_output. With consume_stdout, standard output is handed over as a
        byte stream instead (used to receive the build output as a tar); its return value or
        exception is on the result, for the caller to weigh against the exit code.
        """
        self._steps += 1
        name = f"{self.prefix}-{self._steps}-{step}"
        header = json.dumps({"argv": argv, "env": env or {}}).encode() + b"\n"
        started = time.monotonic()
        process = self.docker.popen(*self._run_arguments(name, image, workdir, network))
        if process.stdin is None or process.stdout is None or process.stderr is None:
            raise DockerError("docker started without pipes")
        result = StepResult(exit_code=-1, seconds=0)
        lines: queue.Queue[tuple[str, str] | None] = queue.Queue()

        def feed() -> None:
            try:
                process.stdin.write(header + stdin)
                process.stdin.close()
            except OSError:
                pass  # The container ended early; its exit code tells why.

        def read(stream: IO[bytes], label: str) -> None:
            for raw in iter(stream.readline, b""):
                lines.put((label, clean_line(raw)))
            lines.put(None)

        def kill() -> None:
            self.docker.run("kill", name, check=False, timeout=30)

        def watchdog() -> None:
            # Kill again every second until the docker client exits: a stop or deadline that
            # lands while `docker run` is still creating the container finds no container
            # to kill yet, and a single attempt would let the step run on unchecked.
            last_kill = float("-inf")
            while process.poll() is None:
                now = time.monotonic()
                if now > deadline:
                    result.timed_out = True
                elif self.stop.is_set():
                    result.stopped = True
                if (result.timed_out or result.stopped) and now - last_kill >= KILL_RETRY:
                    last_kill = now
                    kill()
                time.sleep(0.25)

        threads = [
            threading.Thread(target=feed, daemon=True),
            threading.Thread(target=read, args=(process.stderr, "stderr"), daemon=True),
            threading.Thread(target=watchdog, daemon=True),
        ]
        readers = 1
        if consume_stdout is None:
            threads.append(
                threading.Thread(target=read, args=(process.stdout, "stdout"), daemon=True)
            )
            readers = 2
        for thread in threads:
            thread.start()

        if consume_stdout is not None:
            try:
                result.value = consume_stdout(process.stdout)
            except Exception as exc:  # stop the container; the caller decides what it means
                result.error = exc
                kill()
            finally:
                process.stdout.read()  # drain, so the container is never blocked on a pipe

        finished = 0
        while finished < readers:
            item = lines.get()
            if item is None:
                finished += 1
                continue
            label, text = item
            result.tail.append(text)
            if on_output is not None and text:
                on_output(label, text)
        result.exit_code = process.wait()
        result.seconds = time.monotonic() - started
        for thread in threads:
            thread.join(timeout=5)

        state = self.docker.run(
            "inspect", "--format", "{{.State.OOMKilled}}", name, check=False, timeout=30
        )
        if state.returncode != 0 and result.exit_code == 125:
            raise DockerError(f"Docker could not run the {step} step: {' '.join(result.tail)}")
        result.oom_killed = state.stdout.strip() == "true"
        self.docker.run("rm", "-f", name, check=False, timeout=60)
        return result
