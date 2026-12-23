"""Development sample data.

Phase 1 has no build engine, so finished deployments exist only as fixtures. Every fixture
hangs off a project with `is_fixture = true`, which the UI shows as "Sample data".
"""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import BuildLog, Deployment, Project, Repository, User
from app.models.enums import (
    DeploymentStatus,
    Environment,
    Framework,
    LogStream,
    RepositoryProvider,
)

_SAMPLES = [
    ("Sample storefront", Framework.VITE, 34, 48.0, 0.12),
    ("Sample docs site", Framework.ASTRO, 21, 26.0, 0.05),
    ("Sample portfolio", Framework.NEXTJS_STATIC, 13, 71.0, 0.3),
]
_COMMITS = [
    "Tighten checkout spacing",
    "Add size guide",
    "Fix menu focus order",
    "Upgrade dependencies",
    "Cache product images",
    "Rewrite the returns page",
]


def _logs(deployment: Deployment, failed: bool) -> list[BuildLog]:
    start = deployment.started_at or deployment.created_at
    lines = [
        (LogStream.SYSTEM, "Sample log written by the seed command. No build ran."),
        (LogStream.STDOUT, "$ npm ci"),
        (LogStream.STDOUT, "added 312 packages in 9s"),
        (LogStream.STDOUT, "$ npm run build"),
    ]
    if failed:
        lines += [
            (LogStream.STDERR, "src/pages/Cart.tsx:42:18 - error TS2339"),
            (LogStream.STDERR, "Property 'total' does not exist on type 'CartLine'."),
            (LogStream.SYSTEM, "Build command exited with code 2"),
        ]
    else:
        lines += [
            (LogStream.STDOUT, "148 modules transformed"),
            (LogStream.STDOUT, "dist/index.html  0.61 kB"),
            (LogStream.SYSTEM, "Build finished"),
        ]
    return [
        BuildLog(sequence=i, stream=stream, message=text, created_at=start + timedelta(seconds=i))
        for i, (stream, text) in enumerate(lines)
    ]


def seed(db: Session, user: User) -> int:
    """Add the sample projects, replacing any that an earlier run left."""
    unseed(db, user)
    rng = random.Random(7)  # noqa: S311 - sample data, not security
    now = datetime.now(UTC)
    for name, framework, count, typical, failure_rate in _SAMPLES:
        slug = f"{name.lower().replace(' ', '-')}-{user.id.hex[:8]}"
        project = Project(
            owner_id=user.id,
            name=name,
            slug=slug,
            subdomain=slug,
            framework=framework,
            install_command="npm ci",
            build_command="npm run build",
            output_directory="dist",
            node_version="24",
            is_fixture=True,
            repository=Repository(
                provider=RepositoryProvider.OTHER,
                url=f"https://git.example.com/samples/{name.lower().replace(' ', '-')}",
                default_branch="main",
                root_directory=".",
            ),
        )
        for number in range(1, count + 1):
            failed = number != count and rng.random() < failure_rate
            created = now - timedelta(hours=(count - number) * 19 + rng.uniform(1, 9))
            started = created + timedelta(seconds=2)
            seconds = typical * rng.uniform(0.7, 1.5) * (0.6 if failed else 1)
            deployment = Deployment(
                created_by_id=user.id,
                number=number,
                status=DeploymentStatus.FAILED if failed else DeploymentStatus.READY,
                environment=Environment.PRODUCTION,
                branch="main",
                commit_sha=f"{rng.getrandbits(160):040x}",
                commit_message=rng.choice(_COMMITS),
                error_message="Build command exited with code 2" if failed else None,
                # Sample builds have no files, so none is served (live) by the hosting agent.
                created_at=created,
                started_at=started,
                finished_at=started + timedelta(seconds=seconds),
            )
            deployment.logs = _logs(deployment, failed)
            project.deployments.append(deployment)
        db.add(project)
    db.commit()
    return len(_SAMPLES)


def unseed(db: Session, user: User) -> int:
    owned = (Project.owner_id == user.id, Project.is_fixture.is_(True))
    removed = len(db.scalars(select(Project.id).where(*owned)).all())
    db.execute(delete(Project).where(*owned))
    db.commit()
    return removed
