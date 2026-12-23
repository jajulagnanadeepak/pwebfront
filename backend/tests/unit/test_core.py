import base64
import uuid

import jwt
import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.config import Settings, get_settings
from app.core.crypto import DecryptionError, SecretBox
from app.core.security import (
    create_session_token,
    hash_password,
    read_session_token,
    verify_password,
)
from app.schemas.validators import BranchName, Command, Hostname, RelativePath, RepositoryUrl
from app.services.projects import slugify


def test_password_hash_round_trip():
    hashed = hash_password("a long password")
    assert hashed.startswith("$argon2id$")
    assert verify_password("a long password", hashed)
    assert not verify_password("another password", hashed)
    assert not verify_password("no-such-account", None)


def test_session_token_round_trip_and_tampering():
    settings = get_settings()
    user_id, session_id = uuid.uuid4(), uuid.uuid4()
    token = create_session_token(user_id, 3, session_id, settings)
    claims = read_session_token(token, settings)
    assert claims is not None
    assert (claims.user_id, claims.token_version, claims.session_id) == (user_id, 3, session_id)
    body = {"sub": str(user_id), "ver": 3, "sid": str(session_id), "aud": "pweb-dashboard"}
    forged = jwt.encode(body, "x" * 40, algorithm="HS256")
    unsigned = jwt.encode(body, None, algorithm="none")
    assert read_session_token(forged, settings) is None
    assert read_session_token(unsigned, settings) is None


def test_session_token_without_a_session_is_refused():
    """Tokens from before server-side sessions name no session row, so they no longer count."""
    settings = get_settings()
    body = {"sub": str(uuid.uuid4()), "ver": 1, "aud": "pweb-dashboard", "exp": 2_000_000_000}
    old = jwt.encode(body, settings.jwt_secret.get_secret_value(), algorithm="HS256")
    assert read_session_token(old, settings) is None


def test_expired_session_token():
    settings = get_settings().model_copy(update={"session_hours": -1})
    token = create_session_token(uuid.uuid4(), 1, uuid.uuid4(), settings)
    assert read_session_token(token, settings) is None


def test_secret_box_hides_and_binds_values():
    box = SecretBox(b"a" * 32)
    blob, key_id = box.encrypt("s3cret-välue", "row:1")
    assert b"s3cret" not in blob
    assert box.decrypt(blob, key_id, "row:1") == "s3cret-välue"
    assert box.encrypt("s3cret-välue", "row:1")[0] != blob
    with pytest.raises(DecryptionError):
        box.decrypt(blob, key_id, "row:2")
    with pytest.raises(DecryptionError):
        SecretBox(b"b" * 32).decrypt(blob, key_id, "row:1")


def test_secret_box_reads_values_from_previous_keys():
    blob, key_id = SecretBox(b"a" * 32).encrypt("value", "row:1")
    assert SecretBox(b"b" * 32, [b"a" * 32]).decrypt(blob, key_id, "row:1") == "value"


@pytest.mark.parametrize(
    "changes",
    [
        {"jwt_secret": "short"},
        {"encryption_key": "not base64!"},
        {"encryption_key": base64.b64encode(b"short").decode()},
        {"environment": "production", "cookie_secure": False},
    ],
)
def test_unsafe_settings_are_refused(changes):
    valid = {
        "db_password": "x",
        "jwt_secret": "j" * 32,
        "encryption_key": base64.b64encode(b"k" * 32).decode(),
    }
    Settings(**valid)
    with pytest.raises(ValidationError):
        Settings(**{**valid, **changes})


def accepts(kind, value):
    return TypeAdapter(kind).validate_python(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://github.com/acme/app.git", "https://github.com/acme/app"),
        ("https://GitHub.com/acme/app/", "https://github.com/acme/app"),
        ("https://gitlab.com/group/sub/app", "https://gitlab.com/group/sub/app"),
    ],
)
def test_repository_urls(value, expected):
    assert accepts(RepositoryUrl, value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "http://github.com/acme/app",
        "git@github.com:acme/app.git",
        "https://token@github.com/acme/app",
        "https://127.0.0.1/acme/app",
        "https://localhost/acme/app",
        "https://[::1]/acme/app",
        "https://github.com/acme",
        "https://github.com/acme/../app",
        "https://github.com/acme/app?x=1",
        "file:///etc/passwd",
        "https://github.com:99999/acme/app",
    ],
)
def test_rejected_repository_urls(value):
    with pytest.raises(ValidationError):
        accepts(RepositoryUrl, value)


@pytest.mark.parametrize("value", ["--upload-pack=x", "a..b", "a b", "a;b", "a/", ".hidden", ""])
def test_rejected_branches(value):
    with pytest.raises(ValidationError):
        accepts(BranchName, value)


def test_paths_and_commands():
    assert accepts(RelativePath, "./apps/web/") == "apps/web"
    assert accepts(RelativePath, ".") == "."
    for value in ("/etc", "../up", "a/../../b", "C:\\x", "a//b", "a\x00b"):
        with pytest.raises(ValidationError):
            accepts(RelativePath, value)
    assert accepts(Command, "npm run build -- --mode prod") == "npm run build -- --mode prod"
    with pytest.raises(ValidationError):
        accepts(Command, "npm ci\nrm -rf /")


def test_hostnames():
    assert accepts(Hostname, "WWW.Example.com.") == "www.example.com"
    assert accepts(Hostname, "bücher.example") == "xn--bcher-kva.example"
    for value in ("localhost", "app.localhost", "10.0.0.1", "exa mple.com", "https://a.com", "a"):
        with pytest.raises(ValidationError):
            accepts(Hostname, value)


def test_slugify():
    assert slugify("My Café App!") == "my-cafe-app"
    assert slugify("日本") == "project"
    assert len(slugify("x" * 80)) <= 50
