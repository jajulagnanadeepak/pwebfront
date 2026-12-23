"""The packager receives a tar stream from inside the sandbox: every entry is hostile input."""

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from app.worker.packager import PackagingError, package, safe_name


def tar_stream(*entries: tuple) -> io.BytesIO:
    """entries: (name, kind, data_or_target). kind is file, dir, symlink, hardlink, fifo, char."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, kind, payload in entries:
            info = tarfile.TarInfo(name)
            if kind == "file":
                data = payload.encode() if isinstance(payload, str) else payload
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
                continue
            info.type = {
                "dir": tarfile.DIRTYPE,
                "symlink": tarfile.SYMTYPE,
                "hardlink": tarfile.LNKTYPE,
                "fifo": tarfile.FIFOTYPE,
                "char": tarfile.CHRTYPE,
            }[kind]
            if kind in {"symlink", "hardlink"}:
                info.linkname = payload
            tar.addfile(info)
    buffer.seek(0)
    return buffer


def run(stream, root: Path, **limits):
    options = {"max_bytes": 10_000_000, "max_files": 1000} | limits
    return package(stream, root, "p/d.tar.gz", "p/d.manifest.json", **options)


INDEX = ("./index.html", "file", "<h1>hi</h1>")


def stored(root: Path) -> dict[str, bytes]:
    with tarfile.open(root / "p/d.tar.gz", "r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}


def test_a_normal_output_is_stored_with_checksums(tmp_path):
    result = run(
        tar_stream(
            ("./", "dir", None), INDEX, ("./assets", "dir", None), ("./assets/a.js", "file", "x")
        ),
        tmp_path,
    )
    archive = tmp_path / "p/d.tar.gz"
    assert result.sha256 == hashlib.sha256(archive.read_bytes()).hexdigest()
    assert (result.file_count, result.content_bytes) == (2, len("<h1>hi</h1>") + 1)
    assert stored(tmp_path) == {"index.html": b"<h1>hi</h1>", "assets/a.js": b"x"}
    manifest = json.loads((tmp_path / "p/d.manifest.json").read_text())
    by_path = {f["path"]: f for f in manifest["files"]}
    assert by_path["assets/a.js"]["sha256"] == hashlib.sha256(b"x").hexdigest()
    with tarfile.open(archive, "r:gz") as tar:
        modes = {m.name: (m.mode, m.uid, m.gid) for m in tar}
    assert modes["index.html"] == (0o644, 0, 0) and modes["assets"] == (0o755, 0, 0)
    assert not list(tmp_path.glob("p/.*tmp"))


@pytest.mark.parametrize(
    "name",
    ["../escape.html", "./a/../../b", "/etc/passwd", "a/./b", "a//b", "a\\..\\b", "bad\nname"],
)
def test_unsafe_names_stop_packaging(tmp_path, name):
    with pytest.raises(PackagingError):
        run(tar_stream(INDEX, (name, "file", "x")), tmp_path)
    assert not (tmp_path / "p/d.tar.gz").exists()
    assert not list(tmp_path.rglob("*.tmp"))


@pytest.mark.parametrize(
    ("name", "expected"), [("./", ""), (".", ""), ("./a/b/", "a/b"), ("a", "a")]
)
def test_safe_names(name, expected):
    assert safe_name(name) == expected


def test_links_and_special_files_are_dropped_not_followed(tmp_path):
    result = run(
        tar_stream(
            INDEX,
            ("./passwd", "symlink", "/etc/passwd"),
            ("./up", "symlink", "../../.."),
            ("./copy.html", "hardlink", "index.html"),
            ("./pipe", "fifo", None),
            ("./tty", "char", None),
        ),
        tmp_path,
    )
    assert set(stored(tmp_path)) == {"index.html"}
    assert sorted(result.skipped) == [
        "copy.html (link, not published)",
        "passwd (link, not published)",
        "pipe (special file, not published)",
        "tty (special file, not published)",
        "up (link, not published)",
    ]


def test_version_control_and_env_files_are_not_published(tmp_path):
    result = run(
        tar_stream(
            INDEX,
            ("./.git", "dir", None),
            ("./.git/config", "file", "[remote]"),
            ("./.env", "file", "SECRET=1"),
            ("./.env.production", "file", "SECRET=2"),
            ("./.well-known/security.txt", "file", "Contact: x"),
        ),
        tmp_path,
    )
    assert set(stored(tmp_path)) == {"index.html", ".well-known/security.txt"}
    assert len(result.skipped) == 4


def test_duplicates_are_refused(tmp_path):
    with pytest.raises(PackagingError, match="twice"):
        run(tar_stream(INDEX, ("index.html", "file", "other")), tmp_path)


def test_limits(tmp_path):
    big = tar_stream(INDEX, ("./big.bin", "file", b"x" * 5000))
    with pytest.raises(PackagingError, match="larger than"):
        run(big, tmp_path, max_bytes=4000)
    many = tar_stream(INDEX, *[(f"./f{i}", "file", "x") for i in range(5)])
    with pytest.raises(PackagingError, match="more than 3 files"):
        run(many, tmp_path, max_files=3)


def test_index_html_is_required_at_the_top(tmp_path):
    with pytest.raises(PackagingError, match=r"no index\.html"):
        run(tar_stream(("./docs/index.html", "file", "x")), tmp_path)


def test_garbage_and_empty_streams(tmp_path):
    for data in (b"", b"this is not a tar archive at all" * 50):
        with pytest.raises(PackagingError, match="could not be read"):
            run(io.BytesIO(data), tmp_path)
