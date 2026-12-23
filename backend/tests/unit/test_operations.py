import json
import subprocess
from datetime import UTC, datetime

from app.core import metrics
from app.core.config import get_settings
from app.services import ratelimit
from app.worker import hostreport


def test_sizes_and_percentages_as_docker_stats_writes_them():
    assert hostreport.parse_size("12.5MiB") == int(12.5 * 1024**2)
    assert hostreport.parse_size("1.2GB") == 1_200_000_000
    assert hostreport.parse_size("512B") == 512
    assert hostreport.parse_size("lots") is None
    assert hostreport.parse_percent("3.25%") == 3.25
    assert hostreport.parse_percent("--") is None


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def run(self, *args: str, timeout: float = 0, check: bool = True, input: bytes | None = None):
        self.calls.append(args)
        out = ""
        if args[0] == "info":
            out = json.dumps({"ServerVersion": "28.5.1", "NCPU": 8, "MemTotal": 16 * 2**30})
        elif args[0] == "ps" and "-a" in args:
            rows = [
                {
                    "ID": "aaaaaaaaaaaa",
                    "Names": "pweb-backend-1",
                    "Image": "pweb/backend",
                    "State": "running",
                    "Status": "Up 2 minutes (healthy)",
                    "Labels": "com.docker.compose.service=backend,com.docker.compose.project=pweb",
                },
                {
                    "ID": "bbbbbbbbbbbb",
                    "Names": "pweb-migrate-1",
                    "Image": "pweb/backend",
                    "State": "exited",
                    "Status": "Exited (0) 2 minutes ago",
                    "Labels": "com.docker.compose.service=migrate",
                },
            ]
            out = "\n".join(json.dumps(row) for row in rows)
        elif args[0] == "ps":
            out = json.dumps({"ID": "cccc"})
        elif args[0] == "stats":
            out = json.dumps(
                {
                    "ID": "aaaaaaaaaaaa",
                    "CPUPerc": "1.50%",
                    "MemUsage": "100MiB / 512MiB",
                    "PIDs": "12",
                }
            )
        return subprocess.CompletedProcess(args, 0, out, "")


def test_host_report_lists_platform_containers_without_their_configuration():
    docker = FakeDocker()
    report = hostreport.collect(docker, get_settings(), "pweb")  # type: ignore[arg-type]
    assert report["engine"]["version"] == "28.5.1" and report["build_containers"] == 1
    backend, migrate = report["containers"]
    assert backend["service"] == "backend" and backend["health"] == "healthy"
    assert backend["memory_bytes"] == 100 * 2**20 and backend["cpu_percent"] == 1.5
    assert backend["pids"] == 12
    assert migrate["state"] == "exited" and migrate["memory_bytes"] is None
    # Only the running container is measured, and nothing reads environment or commands.
    stats = next(call for call in docker.calls if call[0] == "stats")
    assert "aaaaaaaaaaaa" in stats and "bbbbbbbbbbbb" not in stats
    assert all("inspect" not in call for call in docker.calls)
    assert "Env" not in json.dumps(report) and "Cmd" not in json.dumps(report)


def test_outside_compose_only_the_engine_is_reported():
    report = hostreport.collect(FakeDocker(), get_settings(), None)  # type: ignore[arg-type]
    assert report["containers"] == [] and report["engine"]["cpus"] == 8


def test_prometheus_text_format():
    counter = metrics.Counter("t_total", "A test.")
    counter.inc((("route", '/a"b'),))
    counter.inc((("route", '/a"b'),), 2)
    assert list(counter.render())[-1] == 't_total{route="/a\\"b"} 3'
    histogram = metrics.Histogram("t_seconds", "A test.", (0.1, 1.0))
    histogram.observe(0.05)
    histogram.observe(0.5)
    histogram.observe(5)
    lines = list(histogram.render())
    assert 't_seconds_bucket{le="0.1"} 1' in lines
    assert 't_seconds_bucket{le="1"} 2' in lines
    assert 't_seconds_bucket{le="+Inf"} 3' in lines
    assert "t_seconds_count 3" in lines and "t_seconds_sum 5.55" in lines
    assert histogram.snapshot()[()] == (3, 5.55)


def test_rate_limit_windows_are_aligned():
    limit = ratelimit.Limit("t", 1, 300)
    start, end = ratelimit.window(limit, datetime(2026, 1, 1, 12, 7, 31, tzinfo=UTC))
    assert start == datetime(2026, 1, 1, 12, 5, tzinfo=UTC)
    assert end == datetime(2026, 1, 1, 12, 10, tzinfo=UTC)


def test_build_local_refuses_what_is_not_a_bundle(tmp_path, capsys):
    from app.worker.__main__ import main

    fake = tmp_path / "not.bundle"
    fake.write_bytes(b"PK\x03\x04 a zip file")
    code = main(["build-local", "--project", "shop", "--bundle", str(fake)])
    assert code == 1 and "not a git bundle" in capsys.readouterr().err
    code = main(["build-local", "--project", "shop", "--bundle", str(tmp_path / "missing")])
    assert code == 1 and "is not a file" in capsys.readouterr().err


class RacingDocker:
    """`docker run` is a real child process; the first `docker kill` finds no container yet,
    as when a stop lands while Docker is still creating it."""

    def __init__(self) -> None:
        self.kills = 0
        self.process: subprocess.Popen[bytes] | None = None

    def popen(self, *args: str) -> subprocess.Popen[bytes]:
        import sys

        self.process = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; sys.stdin.read(); time.sleep(60)"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return self.process

    def run(self, *args: str, timeout: float = 0, check: bool = True, input: bytes | None = None):
        if args[0] == "kill":
            self.kills += 1
            if self.kills == 1:
                return subprocess.CompletedProcess(args, 1, "", "No such container")
            assert self.process is not None
            self.process.kill()
        return subprocess.CompletedProcess(args, 0, "false", "")


def test_a_stop_during_container_creation_still_stops_the_step():
    import threading
    import time
    import uuid

    from app.worker.sandbox import Sandbox

    docker = RacingDocker()
    stop = threading.Event()
    stop.set()
    sandbox = Sandbox(docker, get_settings(), uuid.uuid4(), 1, stop)  # type: ignore[arg-type]
    started = time.monotonic()
    result = sandbox.run("build", "image", ["sleep"], deadline=time.monotonic() + 120)
    assert result.stopped and not result.ok
    assert docker.kills >= 2
    assert time.monotonic() - started < 10


def test_a_deadline_during_container_creation_still_stops_the_step():
    import threading
    import time
    import uuid

    from app.worker.sandbox import Sandbox

    docker = RacingDocker()
    sandbox = Sandbox(docker, get_settings(), uuid.uuid4(), 1, threading.Event())  # type: ignore[arg-type]
    result = sandbox.run("build", "image", ["sleep"], deadline=time.monotonic() - 1)
    assert result.timed_out and docker.kills >= 2
