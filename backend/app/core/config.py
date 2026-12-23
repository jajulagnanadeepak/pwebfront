"""Application settings, read from PWEB_* environment variables.

Outside Docker, the .env file at the top of the repository fills in whatever is not set.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

# The repository's top folder when running from a checkout. Containers set paths explicitly.
_CHECKOUT = Path(__file__).resolve().parents[3]


def decode_key(value: str) -> bytes:
    """Decode a base64 (standard or URL-safe) 256-bit key."""
    try:
        raw = base64.b64decode(value.strip().replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("encryption keys must be base64 encoded") from exc
    if len(raw) != 32:
        raise ValueError("encryption keys must decode to exactly 32 bytes")
    return raw


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PWEB_", extra="ignore", env_file="../.env")

    environment: Literal["development", "test", "production"] = "development"
    version: str = "0.1.0"

    db_host: str = "localhost"
    db_port: int = 5433
    db_name: str = "pweb"
    db_user: str = "pweb"
    db_password: SecretStr

    jwt_secret: SecretStr
    session_hours: int = 12
    cookie_secure: bool = False

    encryption_key: SecretStr
    encryption_keys_previous: Annotated[list[SecretStr], NoDecode] = []

    allowed_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:3000",
        "http://localhost:8080",
    ]
    allow_registration: bool = True
    # Projects are served at <subdomain>.<sites_domain>. Browsers resolve *.localhost to this
    # computer by themselves, and so does Windows 11.
    sites_domain: str = "localhost"
    # The ports visitors use, as published by the gateway; used to write site addresses.
    sites_http_port: int = Field(80, ge=1, le=65_535)
    sites_https_port: int = Field(443, ge=1, le=65_535)
    # Show https:// addresses. The http:// address always works too (the local fallback).
    sites_https: bool = True
    dns_nameservers: Annotated[list[str], NoDecode] = []
    # The address people open the dashboard at. GitHub sends people back to it after sign-in.
    public_url: str = "http://localhost:3000"

    # GitHub App. All four of id, client id, client secret and private key are needed to link
    # accounts and read private repositories. Without them, public repositories still work.
    github_app_id: str = ""
    github_app_slug: str = ""
    github_client_id: str = ""
    github_client_secret: SecretStr = SecretStr("")
    # The PEM text (literal \n sequences are accepted), or a path in github_private_key_file.
    github_private_key: SecretStr = SecretStr("")
    github_private_key_file: str = ""
    # The App's webhook secret. Pushes to a project's branch then queue builds.
    github_webhook_secret: SecretStr = SecretStr("")
    # Signed deliveries older than this are refused, so a captured one cannot be replayed later.
    webhook_max_age_seconds: int = Field(86_400, ge=60, le=30 * 86_400)
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"

    # Finished builds. The worker writes here; the API only reads.
    artifacts_dir: Path = _CHECKOUT / ".data" / "artifacts"

    # Hosting. The hosting agent unpacks releases into sites_dir (Nginx serves it, read-only)
    # and writes Traefik's site routes and certificates into routes_dir.
    sites_dir: Path = _CHECKOUT / ".data" / "sites"
    routes_dir: Path = _CHECKOUT / ".data" / "routes"
    # Where the gateway sees routes_dir, when it mounts it elsewhere. Empty: the same path.
    gateway_routes_dir: str = ""
    # The local certificate authority that signs *.localhost certificates. Only the agent.
    ca_dir: Path = _CHECKOUT / ".data" / "ca"
    # Traefik's name for the Nginx service, from infrastructure/traefik/routes.yml.
    sites_service: str = "sites@file"
    # Published releases kept on disk per project, besides the live one. Older ones are
    # unpublished and their files removed; their artifacts stay, so they can come back.
    hosting_keep_releases: int = Field(10, ge=1, le=1000)
    # Artifacts kept per project, besides the live one. 0 keeps every artifact.
    artifact_keep: int = Field(20, ge=0, le=10_000)
    hosting_poll_seconds: float = Field(5.0, ge=0.2, le=300)

    # Limits for each build container. The workspace is a tmpfs volume of build_disk_mb, so
    # each container may use build_memory_mb for processes plus whatever it writes there.
    build_memory_mb: int = Field(2048, ge=256, le=65_536)
    build_cpus: float = Field(2.0, gt=0, le=64)
    build_pids: int = Field(1024, ge=64, le=32_768)
    build_disk_mb: int = Field(2048, ge=32, le=262_144)
    build_tmp_mb: int = Field(256, ge=16, le=8192)
    build_timeout_seconds: int = Field(900, ge=10, le=7200)
    build_network: str = "pweb-builds"
    # The build command runs with no network unless this is true. Install always has network.
    build_network_during_build: bool = False
    build_max_output_mb: int = Field(512, ge=1, le=16_384)
    build_max_output_files: int = Field(50_000, ge=1, le=1_000_000)
    build_log_max_lines: int = Field(20_000, ge=100, le=1_000_000)
    builder_image: str = "pweb-builder"
    builder_context: Path = Path(__file__).resolve().parents[2] / "builder"
    docker_binary: str = "docker"

    # Worker and queue.
    worker_concurrency: int = Field(1, ge=1, le=32)
    worker_max_active: int = Field(4, ge=1, le=1000)
    worker_max_per_owner: int = Field(2, ge=1, le=100)
    worker_max_attempts: int = Field(3, ge=1, le=10)
    worker_lease_seconds: int = Field(90, ge=15, le=3600)
    worker_heartbeat_seconds: float = Field(5.0, ge=0.5, le=60)
    worker_poll_seconds: float = Field(2.0, ge=0.1, le=60)

    # Abuse limits. Rate limits count in PostgreSQL, so every API process shares them.
    rate_limit_enabled: bool = True
    # Request bodies larger than this are refused before they are read (webhooks: 5 MB).
    max_request_bytes: int = Field(1_048_576, ge=16_384, le=64 * 1_048_576)

    # Monitoring. /api/metrics answers an administrator's session, or this bearer token
    # (for a Prometheus scraper). Empty: administrators only.
    metrics_token: SecretStr = SecretStr("")
    # "text" for people, "json" for log collectors. Request logs never include query strings.
    log_format: Literal["text", "json"] = "text"
    # Where the API checks the serving path for the health page. Empty: not checked.
    gateway_health_url: str = ""
    sites_health_url: str = ""

    @field_validator(
        "allowed_origins", "encryption_keys_previous", "dns_nameservers", mode="before"
    )
    @classmethod
    def split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip().rstrip("/") for item in value.split(",") if item.strip()]
        return value

    @field_validator("jwt_secret")
    @classmethod
    def strong_jwt_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("PWEB_JWT_SECRET must be at least 32 characters")
        return value

    @field_validator("encryption_key")
    @classmethod
    def valid_encryption_key(cls, value: SecretStr) -> SecretStr:
        decode_key(value.get_secret_value())
        return value

    @field_validator("public_url", "github_api_url", "github_web_url")
    @classmethod
    def no_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @model_validator(mode="after")
    def secure_production(self) -> Settings:
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("PWEB_COOKIE_SECURE must be true in production")
        if self.worker_heartbeat_seconds * 3 > self.worker_lease_seconds:
            raise ValueError("PWEB_WORKER_LEASE_SECONDS must be at least 3 heartbeats long")
        return self

    @property
    def instance_id(self) -> str:
        """Names this platform's build containers. Two platforms that share a Docker host (the
        test suite next to a running stack, say) then never clean up each other's builds."""
        identity = f"{self.db_host}:{self.db_port}/{self.db_name}".encode()
        return hashlib.sha256(identity).hexdigest()[:12]

    def site_url(self, hostname: str, *, https: bool | None = None) -> str:
        """The address visitors open for a hostname served by the gateway."""
        secure = self.sites_https if https is None else https
        port = self.sites_https_port if secure else self.sites_http_port
        default = 443 if secure else 80
        return (
            f"{'https' if secure else 'http'}://{hostname}{'' if port == default else f':{port}'}"
        )

    @property
    def github_private_key_pem(self) -> str:
        if self.github_private_key_file:
            return Path(self.github_private_key_file).read_text(encoding="utf-8")
        return self.github_private_key.get_secret_value().replace("\\n", "\n")

    @property
    def github_configured(self) -> bool:
        return bool(
            self.github_app_id
            and self.github_client_id
            and self.github_client_secret.get_secret_value()
            and (self.github_private_key_file or self.github_private_key.get_secret_value())
        )

    def platform_secrets(self) -> list[str]:
        """Values that must never appear in a build log, whatever a build prints."""
        values = [
            self.db_password.get_secret_value(),
            self.jwt_secret.get_secret_value(),
            self.encryption_key.get_secret_value(),
            self.github_client_secret.get_secret_value(),
            self.github_private_key.get_secret_value(),
            self.github_webhook_secret.get_secret_value(),
            self.metrics_token.get_secret_value(),
            *(key.get_secret_value() for key in self.encryption_keys_previous),
        ]
        return [value for value in values if value]

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
