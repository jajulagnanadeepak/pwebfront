from __future__ import annotations

import secrets
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import dns.exception
import dns.resolver
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import ApiError, conflict, not_found
from app.models import Domain, Project
from app.models.enums import DomainStatus
from app.schemas.api import DomainOut
from app.services.audit import Actor, record

TxtLookup = Callable[[str], list[str]]


class LookupFailed(Exception):
    """The DNS server could not be asked. This is not the same as a missing record."""


def lookup_txt(name: str) -> list[str]:
    nameservers = get_settings().dns_nameservers
    try:
        resolver = dns.resolver.Resolver(configure=not nameservers)
        if nameservers:
            resolver.nameservers = nameservers
        answer = resolver.resolve(name, "TXT", lifetime=5)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError) as exc:
        raise LookupFailed(str(exc)) from exc
    return [b"".join(item.strings).decode(errors="replace") for item in answer]


def get_txt_lookup() -> TxtLookup:
    return lookup_txt


def present(domain: Domain) -> DomainOut:
    return DomainOut(
        **{
            name: getattr(domain, name)
            for name in DomainOut.model_fields
            if name not in {"record_name", "record_value"}
        },
        record_name=f"_pweb.{domain.hostname}",
        record_value=f"pweb-verify={domain.verification_token}",
    )


def list_domains(db: Session, project: Project) -> Sequence[Domain]:
    query = select(Domain).where(Domain.project_id == project.id).order_by(Domain.hostname)
    return db.scalars(query).all()


def get_domain(db: Session, project: Project, domain_id: uuid.UUID) -> Domain:
    domain = db.get(Domain, domain_id)
    if domain is None or domain.project_id != project.id:
        raise not_found("Domain")
    return domain


def add_domain(
    db: Session, actor: Actor, project: Project, hostname: str, settings: Settings
) -> Domain:
    if hostname == settings.sites_domain or hostname.endswith(f".{settings.sites_domain}"):
        message = f"Addresses under {settings.sites_domain} are assigned automatically."
        raise ApiError(422, "reserved_domain", message, {"hostname": message})
    domain = Domain(
        project_id=project.id, hostname=hostname, verification_token=secrets.token_hex(16)
    )
    db.add(domain)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        message = "This project already has that domain."
        raise conflict("domain_exists", message, "hostname") from exc
    record(db, "domain.added", f"Added {hostname} to {project.name}", actor=actor, project=project)
    db.commit()
    db.refresh(domain)
    return domain


def verify_domain(
    db: Session, actor: Actor, project: Project, domain: Domain, lookup: TxtLookup
) -> Domain:
    if domain.status == DomainStatus.VERIFIED:
        return domain
    expected = present(domain)
    try:
        found = expected.record_value in lookup(expected.record_name)
    except LookupFailed as exc:
        raise ApiError(
            502, "dns_unavailable", "The DNS server did not answer. Try again in a minute."
        ) from exc

    domain.last_checked_at = datetime.now(UTC)
    if not found:
        domain.last_error = f"No matching TXT record at {expected.record_name} yet."
        db.commit()
        db.refresh(domain)
        return domain

    hostname = domain.hostname
    domain.status = DomainStatus.VERIFIED
    domain.verified_at = domain.last_checked_at
    domain.last_error = None
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise conflict("domain_taken", f"{hostname} is verified on another project.") from exc
    record(db, "domain.verified", f"Verified {hostname}", actor=actor, project=project)
    db.commit()
    db.refresh(domain)
    return domain


def remove_domain(db: Session, actor: Actor, project: Project, domain: Domain) -> None:
    summary = f"Removed {domain.hostname} from {project.name}"
    record(db, "domain.removed", summary, actor=actor, project=project)
    db.delete(domain)
    db.commit()
