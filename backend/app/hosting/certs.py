"""Local HTTPS: a certificate authority for this computer, and a certificate per site.

The authority is created on first start in PWEB_CA_DIR, which only the hosting agent mounts.
It carries an X.509 name constraint that permits `localhost` and its subdomains only, so even
if someone trusts it and its key leaks, it cannot vouch for any real website.

Browsers show a warning until the authority is trusted (see docs/HOSTING_ARCHITECTURE.md);
plain HTTP on the same addresses always works as the fallback. Hostnames outside .localhost,
such as verified custom domains, get no certificate from here: public certificates need ACME,
which is planned, not built.
"""

from __future__ import annotations

import datetime as dt
import os
import secrets
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

CA_DAYS = 3650
LEAF_DAYS = 365
RENEW_BEFORE = dt.timedelta(days=30)
PERMITTED = "localhost"


def covered(hostname: str) -> bool:
    """Whether the local authority may issue for this hostname."""
    return hostname == PERMITTED or hostname.endswith(f".{PERMITTED}")


def _write_private(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    os.replace(temporary, path)


def _write_public(path: Path, data: bytes) -> None:
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_bytes(data)
    os.chmod(temporary, 0o644)
    os.replace(temporary, path)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class LocalCA:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.cert_path = directory / "ca.crt"
        self.key_path = directory / "ca.key"
        self._cert: x509.Certificate | None = None
        self._key: ec.EllipticCurvePrivateKey | None = None

    def load(self) -> None:
        """Load the authority, creating it the first time."""
        if self._cert is not None:
            return
        if self.cert_path.is_file() and self.key_path.is_file():
            self._cert = x509.load_pem_x509_certificate(self.cert_path.read_bytes())
            key = serialization.load_pem_private_key(self.key_path.read_bytes(), password=None)
            if not isinstance(key, ec.EllipticCurvePrivateKey):
                raise ValueError(f"{self.key_path} is not an EC private key")
            self._key = key
            if self._cert.not_valid_after_utc - RENEW_BEFORE > _now():
                return
        self.directory.mkdir(parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name(
            [
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, "PWeb Deployment (local)"),
                x509.NameAttribute(NameOID.COMMON_NAME, f"PWeb local CA {secrets.token_hex(3)}"),
            ]
        )
        now = _now()
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=False,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .add_extension(
                x509.NameConstraints(
                    permitted_subtrees=[x509.DNSName(PERMITTED)], excluded_subtrees=None
                ),
                critical=True,
            )
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .sign(key, hashes.SHA256())
        )
        _write_private(
            self.key_path,
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )
        _write_public(self.cert_path, cert.public_bytes(serialization.Encoding.PEM))
        self._cert, self._key = cert, key

    @property
    def certificate(self) -> x509.Certificate:
        self.load()
        if self._cert is None:
            raise RuntimeError("The local CA did not load")
        return self._cert

    def signed_by_me(self, cert: x509.Certificate) -> bool:
        public = self.certificate.public_key()
        if not isinstance(public, ec.EllipticCurvePublicKey):
            return False
        try:
            public.verify(
                cert.signature,
                cert.tbs_certificate_bytes,
                ec.ECDSA(cert.signature_hash_algorithm),  # type: ignore[arg-type]
            )
        except InvalidSignature:
            return False
        return True

    def issue(self, hostname: str) -> tuple[bytes, bytes]:
        """A certificate and key for one hostname, as PEM."""
        if not covered(hostname):
            raise ValueError(f"The local authority cannot issue for {hostname}")
        self.load()
        if self._key is None or self._cert is None:
            raise RuntimeError("The local CA did not load")
        key = ec.generate_private_key(ec.SECP256R1())
        now = _now()
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
            .issuer_name(self._cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(days=LEAF_DAYS))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()),
                critical=False,
            )
            .sign(self._key, hashes.SHA256())
        )
        return (
            cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ),
        )


class CertificateStore:
    """Site certificates in the gateway's routes folder: <dir>/certs/<hostname>.crt and .key."""

    def __init__(self, directory: Path, ca: LocalCA) -> None:
        self.directory = directory / "certs"
        self.ca = ca

    def paths(self, hostname: str) -> tuple[Path, Path]:
        return self.directory / f"{hostname}.crt", self.directory / f"{hostname}.key"

    def _current(self, hostname: str) -> bool:
        cert_path, key_path = self.paths(hostname)
        if not (cert_path.is_file() and key_path.is_file()):
            return False
        try:
            cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        except ValueError:
            return False
        return cert.not_valid_after_utc - RENEW_BEFORE > _now() and self.ca.signed_by_me(cert)

    def ensure(self, hostnames: set[str]) -> tuple[set[str], int]:
        """Have a valid certificate for each hostname the authority covers, and none for any
        other. Returns the hostnames with a certificate and how many were issued now."""
        self.directory.mkdir(parents=True, exist_ok=True)
        wanted = {hostname for hostname in hostnames if covered(hostname)}
        issued = 0
        for hostname in sorted(wanted):
            if self._current(hostname):
                continue
            cert, key = self.ca.issue(hostname)
            cert_path, key_path = self.paths(hostname)
            _write_private(key_path, key)
            _write_public(cert_path, cert)
            issued += 1
        for entry in self.directory.iterdir():
            hostname = entry.name.removesuffix(".crt").removesuffix(".key")
            if entry.suffix in {".crt", ".key"} and hostname not in wanted:
                entry.unlink(missing_ok=True)
        return wanted, issued
