import io
import json
import os
import tarfile
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.x509.oid import ExtensionOID

from app.hosting.certs import CertificateStore, LocalCA, covered
from app.hosting.gateway import GatewayWriter, render, router_name
from app.hosting.store import SiteStore, UnpackError, is_read_only
from app.services.hosting import Route
from app.services.webhooks import parse_push, sign, signature_valid
from tests.hosting_helpers import bundle, needs_symlinks, site


def store(tmp_path, **limits) -> SiteStore:
    result = SiteStore(
        tmp_path / "sites",
        max_bytes=limits.get("max_bytes", 10_000_000),
        max_files=limits.get("max_files", 1000),
    )
    result.ensure()
    return result


def raw_archive(*members: tuple[tarfile.TarInfo, bytes | None]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for info, data in members:
            archive.addfile(info, io.BytesIO(data) if data is not None else None)
    return buffer.getvalue()


def member(name: str, data: bytes = b"x", kind: bytes = tarfile.REGTYPE) -> tuple:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.size = len(data) if kind == tarfile.REGTYPE else 0
    if kind == tarfile.SYMTYPE:
        info.linkname = "/etc/passwd"
    return info, data if kind == tarfile.REGTYPE else None


# Unpacking


def test_unpack_makes_a_complete_read_only_release(tmp_path):
    sites = store(tmp_path)
    deployment = uuid.uuid4()
    files = sites.unpack(deployment, io.BytesIO(bundle(site("one", **{"a/b/c.txt": "deep"}))))
    release = sites.release_path(deployment)
    assert files == 3
    assert (release / "index.html").read_text() == "<h1>one</h1>"
    assert (release / "a" / "b" / "c.txt").read_text() == "deep"
    assert is_read_only(release / "index.html") and is_read_only(release / "a")
    # Every file carries the release's own time, so ETags differ between releases.
    stamp = SiteStore.file_time(deployment)
    assert int((release / "assets" / "app.js").stat().st_mtime) == stamp
    assert SiteStore.file_time(uuid.uuid4()) != stamp
    assert not [p for p in sites.releases.iterdir() if p.name.startswith(".staging")]


def test_unpack_is_idempotent(tmp_path):
    sites = store(tmp_path)
    deployment = uuid.uuid4()
    sites.unpack(deployment, io.BytesIO(bundle(site("one"))))
    assert sites.unpack(deployment, io.BytesIO(b"not even an archive")) == 2


@pytest.mark.parametrize(
    "bad",
    [
        member("../escape.html"),
        member("/etc/cron.d/evil"),
        member("a\\..\\b"),
        member("bad\x01name"),
        member("link", kind=tarfile.SYMTYPE),
        member("device", kind=tarfile.CHRTYPE),
        member("fifo", kind=tarfile.FIFOTYPE),
    ],
)
def test_unsafe_entries_are_refused_and_nothing_is_left(tmp_path, bad):
    sites = store(tmp_path)
    archive = raw_archive(member("index.html", b"<h1>ok</h1>"), bad)
    with pytest.raises(UnpackError):
        sites.unpack(uuid.uuid4(), io.BytesIO(archive))
    assert list(sites.releases.iterdir()) == []


def test_duplicates_missing_index_limits_and_garbage_are_refused(tmp_path):
    sites = store(tmp_path, max_files=2, max_bytes=1000)
    cases = [
        raw_archive(member("index.html"), member("index.html")),
        raw_archive(member("about.html")),
        raw_archive(member("index.html"), member("a"), member("b")),
        raw_archive(member("index.html", b"x" * 2000)),
        b"this is not gzip",
        bundle(site("x"))[:40],
    ]
    for archive in cases:
        with pytest.raises(UnpackError):
            sites.unpack(uuid.uuid4(), io.BytesIO(archive))
    assert list(sites.releases.iterdir()) == []


# Hostname links


@needs_symlinks
def test_links_switch_atomically_and_never_to_a_missing_release(tmp_path):
    sites = store(tmp_path)
    one, two = uuid.uuid4(), uuid.uuid4()
    sites.unpack(one, io.BytesIO(bundle(site("one"))))
    sites.unpack(two, io.BytesIO(bundle(site("two"))))
    host = sites.hosts / "shop.localhost"

    result = sites.apply({"shop.localhost": one})
    assert result.changed == ["shop.localhost"]
    assert (host / "index.html").read_text() == "<h1>one</h1>"
    assert sites.apply({"shop.localhost": one}).changed == []

    # Readers during a switch see one release or the other, never an error or a mix.
    seen, stop = set(), threading.Event()

    def read() -> None:
        while not stop.is_set():
            seen.add((host / "index.html").read_text())

    reader = threading.Thread(target=read)
    reader.start()
    for _ in range(200):
        sites.link("shop.localhost", two)
        sites.link("shop.localhost", one)
    stop.set()
    reader.join()
    assert seen <= {"<h1>one</h1>", "<h1>two</h1>"}

    # A release that is not on disk is never linked; the old link keeps serving.
    missing = sites.apply({"shop.localhost": uuid.uuid4()})
    assert missing.missing == ["shop.localhost"]
    assert (host / "index.html").read_text() == "<h1>one</h1>"

    removed = sites.apply({})
    assert removed.removed == ["shop.localhost"] and not host.exists()


@needs_symlinks
def test_collect_removes_only_what_nothing_uses(tmp_path):
    sites = store(tmp_path)
    linked, kept, unused = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for deployment in (linked, kept, unused):
        sites.unpack(deployment, io.BytesIO(bundle(site(str(deployment)))))
    sites.link("a.localhost", linked)
    stale = sites.releases / f".staging-{uuid.uuid4()}-abcd"
    stale.mkdir()
    old = (datetime.now(UTC) - timedelta(hours=2)).timestamp()
    os.utime(stale, (old, old))
    assert sites.collect(keep={kept}) == [unused]
    assert sites.release_ids() == {linked, kept}
    assert not stale.exists()


def test_link_refuses_anything_but_a_hostname(tmp_path):
    sites = store(tmp_path)
    for bad in ("../etc", "a/b", ".hidden", "UPPER.localhost", ""):
        with pytest.raises(ValueError):
            sites.link(bad, uuid.uuid4())


# Gateway routes


def route(host: str, spa: bool = False) -> Route:
    return Route(host, uuid.uuid4(), 1, uuid.uuid4(), "production", spa)


def test_routes_render_one_router_per_hostname_and_entry_point(tmp_path):
    config = render(
        [route("shop.localhost", spa=True), route("blog.localhost"), route("evil`) || Host(`x")],
        {"shop.localhost": ("/c/shop.crt", "/c/shop.key")},
        "sites@file",
    )
    routers = config["http"]["routers"]
    shop = routers[router_name("shop.localhost")]
    assert shop["rule"] == "Host(`shop.localhost`)" and shop["entryPoints"] == ["web"]
    assert shop["middlewares"] == ["pweb-spa@file"]
    assert routers[router_name("shop.localhost") + "-tls"]["tls"] == {}
    assert routers[router_name("blog.localhost")]["middlewares"] == ["pweb-files@file"]
    assert len(routers) == 4  # The hostname with a backtick never reaches a rule.
    assert config["tls"]["certificates"] == [{"certFile": "/c/shop.crt", "keyFile": "/c/shop.key"}]
    assert render([], {}, "sites@file") == {}


def test_route_file_is_written_atomically_and_only_on_change(tmp_path):
    writer = GatewayWriter(tmp_path / "routes", "/etc/traefik/dynamic")
    config = render([route("shop.localhost")], {}, "sites@file")
    assert writer.write(config) is True
    assert writer.write(config) is False
    assert json.loads(writer.path.read_text()) == config
    assert [p.name for p in writer.directory.iterdir()] == ["sites.yml"]
    cert = writer.directory / "certs" / "a.crt"
    assert writer.gateway_path(cert) == "/etc/traefik/dynamic/certs/a.crt"


# Certificates


def test_local_ca_is_name_constrained_and_issues_for_localhost_only(tmp_path):
    ca = LocalCA(tmp_path / "ca")
    ca.load()
    constraints = ca.certificate.extensions.get_extension_for_oid(ExtensionOID.NAME_CONSTRAINTS)
    assert constraints.critical
    assert constraints.value.permitted_subtrees == [x509.DNSName("localhost")]
    assert (tmp_path / "ca" / "ca.key").stat().st_mode & 0o077 == 0 or os.name == "nt"

    cert_pem, _ = ca.issue("shop.localhost")
    cert = x509.load_pem_x509_certificate(cert_pem)
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["shop.localhost"]
    assert ca.signed_by_me(cert)
    assert covered("localhost") and covered("a.b.localhost")
    assert not covered("example.com") and not covered("notlocalhost")
    with pytest.raises(ValueError):
        ca.issue("www.example.com")

    # The same authority comes back after a restart; a new one would not have signed it.
    again = LocalCA(tmp_path / "ca")
    assert again.signed_by_me(cert)
    assert not LocalCA(tmp_path / "other").signed_by_me(cert)


def test_certificate_store_issues_keeps_and_removes(tmp_path):
    certs = CertificateStore(tmp_path / "routes", LocalCA(tmp_path / "ca"))
    covered_hosts, issued = certs.ensure({"a.localhost", "b.localhost", "shop.example.com"})
    assert covered_hosts == {"a.localhost", "b.localhost"} and issued == 2
    assert certs.ensure({"a.localhost", "b.localhost"}) == ({"a.localhost", "b.localhost"}, 0)
    certs.ensure({"a.localhost"})
    assert sorted(p.name for p in certs.directory.iterdir()) == [
        "a.localhost.crt",
        "a.localhost.key",
    ]


# Webhook signatures


def test_webhook_signatures():
    body = b'{"zen": "Keep it logically awesome."}'
    header = sign("s3cret", body)
    assert signature_valid("s3cret", body, header)
    assert not signature_valid("s3cret", body + b" ", header)
    assert not signature_valid("other", body, header)
    assert not signature_valid("s3cret", body, header.replace("sha256=", "sha1="))
    assert not signature_valid("s3cret", body, None)
    assert not signature_valid("", body, sign("", body))


def test_push_payload_parsing():
    push = parse_push(
        {
            "ref": "refs/heads/main",
            "after": "b" * 40,
            "repository": {
                "id": 7,
                "full_name": "acme/shop",
                "html_url": "https://github.com/acme/shop",
                "pushed_at": 1,
            },
            "head_commit": {"message": "Fix", "author": {"name": "Ada"}},
        }
    )
    assert (push.branch, push.repository_id, push.author, push.deleted) == ("main", 7, "Ada", False)
    tag = parse_push({"ref": "refs/tags/v1", "after": "0" * 40, "repository": {}})
    assert tag.branch is None and tag.deleted
