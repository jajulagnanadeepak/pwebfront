"""Tests run against a real PostgreSQL server, in a throwaway database.

Point PWEB_DB_HOST, PWEB_DB_PORT, PWEB_DB_USER and PWEB_DB_PASSWORD at any server where the
user may create databases. The database `pweb_test` is dropped and recreated on every run.
"""

from __future__ import annotations

import base64
import os
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

os.environ["PWEB_ENVIRONMENT"] = "test"
os.environ["PWEB_DB_NAME"] = "pweb_test"
os.environ["PWEB_JWT_SECRET"] = "test-only-secret-" + "x" * 32
os.environ["PWEB_ENCRYPTION_KEY"] = base64.b64encode(b"k" * 32).decode()
os.environ["PWEB_ENCRYPTION_KEYS_PREVIOUS"] = ""
os.environ["PWEB_ALLOWED_ORIGINS"] = "http://localhost:3000"
os.environ["PWEB_ALLOW_REGISTRATION"] = "true"
os.environ["PWEB_SITES_DOMAIN"] = "pweb.localhost"
os.environ["PWEB_COOKIE_SECURE"] = "false"
os.environ["PWEB_PUBLIC_URL"] = "http://localhost:3000"
os.environ["PWEB_ARTIFACTS_DIR"] = tempfile.mkdtemp(prefix="pweb-artifacts-")
os.environ["PWEB_SITES_DIR"] = tempfile.mkdtemp(prefix="pweb-sites-")
os.environ["PWEB_ROUTES_DIR"] = tempfile.mkdtemp(prefix="pweb-routes-")
os.environ["PWEB_CA_DIR"] = tempfile.mkdtemp(prefix="pweb-ca-")
os.environ["PWEB_SITES_HTTP_PORT"] = "80"
os.environ["PWEB_SITES_HTTPS_PORT"] = "443"
os.environ["PWEB_SITES_HTTPS"] = "true"
os.environ["PWEB_GITHUB_WEBHOOK_SECRET"] = ""
# No GitHub App unless a test turns one on (see the github_app fixture).
os.environ["PWEB_GITHUB_APP_ID"] = ""
os.environ["PWEB_GITHUB_CLIENT_ID"] = ""
os.environ["PWEB_GITHUB_CLIENT_SECRET"] = ""
os.environ["PWEB_GITHUB_PRIVATE_KEY"] = ""
os.environ["PWEB_GITHUB_PRIVATE_KEY_FILE"] = ""

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.api.deps import AppSettings, get_github
from app.api.routes.monitoring import _health_cache as health_cache
from app.core.config import Settings, get_settings
from app.db.base import Base
from app.db.session import get_engine, get_sessionmaker
from app.main import app
from app.services.github import GitHubClient
from tests.github_fake import APP_KEY_PEM, FakeGitHub

PASSWORD = "correct horse battery"


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    admin = create_engine(
        get_settings().database_url.set(database="postgres"),
        isolation_level="AUTOCOMMIT",
        # The Compose tests restart PostgreSQL; check the connection before the final DROP.
        pool_pre_ping=True,
    )
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS pweb_test WITH (FORCE)"))
        connection.execute(text("CREATE DATABASE pweb_test"))
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    yield
    get_engine().dispose()
    with admin.connect() as connection:
        connection.execute(text("DROP DATABASE IF EXISTS pweb_test WITH (FORCE)"))
    admin.dispose()


@pytest.fixture(autouse=True)
def clean_tables(database: None) -> Iterator[None]:
    yield
    app.dependency_overrides.clear()
    health_cache.clear()
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with get_engine().begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def github() -> FakeGitHub:
    """Every request's GitHub client talks to this fake instead of the internet."""
    fake = FakeGitHub()

    def client(settings: AppSettings) -> Iterator[GitHubClient]:
        github_client = GitHubClient(settings, transport=fake.transport)
        yield github_client
        github_client.close()

    app.dependency_overrides[get_github] = client
    return fake


def github_settings() -> Settings:
    return get_settings().model_copy(
        update={
            "github_app_id": "123",
            "github_app_slug": "pweb-test",
            "github_client_id": "Iv1.test",
            "github_client_secret": SecretStr("secret"),
            "github_private_key": SecretStr(APP_KEY_PEM),
        }
    )


@pytest.fixture
def github_app(github: FakeGitHub) -> FakeGitHub:
    """A platform with a GitHub App configured."""
    app.dependency_overrides[get_settings] = github_settings
    return github


@pytest.fixture
def artifacts_dir() -> Path:
    return get_settings().artifacts_dir


@pytest.fixture
def db() -> Iterator[Session]:
    with get_sessionmaker()() as session:
        yield session


@pytest.fixture
def anonymous() -> TestClient:
    return TestClient(app)


@pytest.fixture
def sign_up() -> Callable[[str], TestClient]:
    def _sign_up(email: str) -> TestClient:
        client = TestClient(app)
        response = client.post(
            "/api/auth/signup",
            json={"full_name": "Test Person", "email": email, "password": PASSWORD},
        )
        assert response.status_code == 201, response.text
        return client

    return _sign_up


@pytest.fixture
def client(sign_up: Callable[[str], TestClient]) -> TestClient:
    """The first account, which is the administrator."""
    return sign_up("owner@example.com")


@pytest.fixture
def other(client: TestClient, sign_up: Callable[[str], TestClient]) -> TestClient:
    """A second, ordinary account."""
    return sign_up("other@example.com")


@pytest.fixture
def project(client: TestClient) -> dict:
    response = client.post("/api/projects", json=project_body())
    assert response.status_code == 201, response.text
    return response.json()


def project_body(**changes: object) -> dict:
    return {
        "name": "Storefront",
        "framework": "vite",
        "install_command": "npm ci",
        "build_command": "npm run build",
        "output_directory": "dist",
        "node_version": "24",
        "repository": {"url": "https://github.com/acme/storefront.git"},
        **changes,
    }
