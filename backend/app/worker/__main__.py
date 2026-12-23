"""python -m app.worker [serve | once | health | build-local ...]

build-local --project SLUG (--path DIR | --bundle FILE) [--environment production|preview]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.logs import configure_logging
from app.db.session import get_sessionmaker
from app.models import Deployment, Project
from app.models.enums import DeploymentStatus, DeploymentTrigger, Environment
from app.worker.runner import HEALTH_FILE, Worker
from app.worker.sources import LocalRepositorySource


def _health() -> int:
    """Healthy while this host's worker reported to the database within the last minute."""
    try:
        age = time.time() - HEALTH_FILE.stat().st_mtime
    except FileNotFoundError:
        return 1
    return 0 if age < 60 else 1


def _build_local(
    worker: Worker, slug: str, path: Path | None, bundle: Path | None, environment: str
) -> int:
    """Queue a deployment of a project and build it from a local git repository, or from a
    git bundle of one (`git bundle create FILE HEAD`), which needs no git where this runs."""
    if bundle is not None:
        # "-" reads the bundle from standard input, so nothing is written inside a container.
        if str(bundle) == "-":
            data = sys.stdin.buffer.read()
        elif bundle.is_file():
            data = bundle.read_bytes()
        else:
            print(f"{bundle} is not a file.", file=sys.stderr)
            return 1
        if not data.startswith(b"# v2 git bundle") and not data.startswith(b"# v3 git bundle"):
            print("That is not a git bundle (git bundle create FILE HEAD).", file=sys.stderr)
            return 1
        source = LocalRepositorySource(Path("stdin" if str(bundle) == "-" else bundle.name), data)
    elif path is not None and (path / ".git").exists():
        source = LocalRepositorySource(path.resolve())
    else:
        print(f"{path} is not a git repository.", file=sys.stderr)
        return 1
    with get_sessionmaker()() as db:
        project = db.scalar(select(Project).where(Project.slug == slug))
        if project is None:
            print(f"No project has the slug {slug}.", file=sys.stderr)
            return 1
        last = db.scalar(
            select(func.max(Deployment.number)).where(Deployment.project_id == project.id)
        )
        deployment = Deployment(
            project_id=project.id,
            number=(last or 0) + 1,
            status=DeploymentStatus.QUEUED,
            environment=Environment(environment),
            branch="local",
            trigger=DeploymentTrigger.LOCAL,
        )
        db.add(deployment)
        db.commit()
        deployment_id = deployment.id
    print(f"Building deployment {deployment_id} from {source.description}")
    outcome = worker.run_once(deployment_id, source)
    if outcome is None:
        print("The deployment could not be claimed (limits reached?).", file=sys.stderr)
        return 1
    _, status = outcome
    print(f"Finished: {status}")
    return 0 if status == DeploymentStatus.READY else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="run builds until stopped (the default)")
    commands.add_parser("once", help="build the oldest queued deployment, then exit")
    commands.add_parser("health", help="exit 0 if this host's worker is reporting")
    local = commands.add_parser("build-local", help="build a project from a local repository")
    local.add_argument("--project", required=True, help="the project's slug")
    where = local.add_mutually_exclusive_group(required=True)
    where.add_argument("--path", type=Path, help="a local git repository")
    where.add_argument(
        "--bundle", type=Path, help="a git bundle of one (git bundle create), or - for stdin"
    )
    local.add_argument("--environment", default="preview", choices=["production", "preview"])
    args = parser.parse_args(argv)

    configure_logging(get_settings())
    if args.command == "health":
        return _health()
    worker = Worker(get_settings(), get_sessionmaker())
    if args.command == "once":
        outcome = worker.run_once()
        print("Nothing to build." if outcome is None else f"Finished: {outcome[1]}")
        return 0
    if args.command == "build-local":
        return _build_local(worker, args.project, args.path, args.bundle, args.environment)
    worker.serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
