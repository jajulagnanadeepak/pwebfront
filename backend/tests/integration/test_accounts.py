from sqlalchemy import select

from app.core.security import SESSION_COOKIE
from app.models import AuditEvent, User
from tests.conftest import PASSWORD


def login(client, email="owner@example.com", password=PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_first_account_is_admin_and_the_next_is_not(client, other):
    assert client.get("/api/users/me").json()["role"] == "admin"
    assert other.get("/api/users/me").json()["role"] == "member"


def test_signup_sets_a_protected_cookie_and_never_returns_the_hash(anonymous):
    response = anonymous.post(
        "/api/auth/signup",
        json={"full_name": " Ada ", "email": "Ada@Example.com", "password": PASSWORD},
    )
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert response.json()["email"] == "ada@example.com"
    assert response.json()["full_name"] == "Ada"
    assert "password" not in response.text


def test_password_is_stored_hashed(client, db):
    stored = db.scalar(select(User.password_hash))
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


def test_signup_validation_does_not_echo_input(anonymous):
    response = anonymous.post(
        "/api/auth/signup", json={"full_name": "A", "email": "nope", "password": "tiny-pw"}
    )
    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"email", "password"}
    assert "tiny-pw" not in response.text


def test_duplicate_email(client, anonymous):
    body = {"full_name": "B", "email": "OWNER@example.com", "password": PASSWORD}
    response = anonymous.post("/api/auth/signup", json=body)
    assert response.status_code == 409
    assert "email" in response.json()["error"]["fields"]


def test_login_and_logout(client, anonymous):
    assert login(anonymous).status_code == 200
    assert anonymous.get("/api/users/me").status_code == 200
    assert anonymous.post("/api/auth/logout").status_code == 204
    assert anonymous.get("/api/users/me").status_code == 401


def test_wrong_password_and_unknown_email_look_the_same(client, anonymous):
    wrong = login(anonymous, password="wrong password")
    unknown = login(anonymous, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_repeated_failures_are_throttled(client, anonymous, db):
    for _ in range(10):
        assert login(anonymous, password="wrong password").status_code == 401
    assert login(anonymous).status_code == 429
    details = db.scalars(select(AuditEvent.details).where(AuditEvent.action == "login.failed"))
    assert all("example.com" not in str(item) for item in details)


def test_password_change_ends_other_sessions(client, anonymous):
    login(anonymous)
    body = {"current_password": "wrong", "new_password": "a brand new password"}
    assert client.post("/api/users/me/password", json=body).status_code == 400
    body["current_password"] = PASSWORD
    assert client.post("/api/users/me/password", json=body).status_code == 200
    assert client.get("/api/users/me").status_code == 200
    assert anonymous.get("/api/users/me").status_code == 401
    assert login(anonymous).status_code == 401
    assert login(anonymous, password="a brand new password").status_code == 200


def test_revoke_sessions(client, anonymous):
    login(anonymous)
    assert client.post("/api/users/me/revoke-sessions").status_code == 200
    assert client.get("/api/users/me").status_code == 200
    assert anonymous.get("/api/users/me").status_code == 401


def test_profile_update(client):
    response = client.patch("/api/users/me", json={"full_name": "New Name"})
    assert response.json()["full_name"] == "New Name"
    assert client.patch("/api/users/me", json={"role": "admin"}).status_code == 422


def test_account_deletion(client, other):
    assert client.post("/api/users/me/delete", json={"password": "wrong"}).status_code == 400
    blocked = client.post("/api/users/me/delete", json={"password": PASSWORD})
    assert blocked.json()["error"]["code"] == "last_admin"
    assert other.post("/api/users/me/delete", json={"password": PASSWORD}).status_code == 204
    assert other.get("/api/users/me").status_code == 401
    assert client.post("/api/users/me/delete", json={"password": PASSWORD}).status_code == 204


def test_foreign_origin_is_refused(client):
    headers = {"Origin": "https://evil.example"}
    assert client.post("/api/auth/logout", headers=headers).status_code == 403
    headers = {"Origin": "http://localhost:3000"}
    assert client.post("/api/auth/logout", headers=headers).status_code == 204


def test_garbage_cookie(anonymous):
    anonymous.cookies.set(SESSION_COOKIE, "garbage")
    response = anonymous.get("/api/users/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


def test_registration_can_be_closed(anonymous):
    from app.core.config import get_settings
    from app.main import app

    closed = get_settings().model_copy(update={"allow_registration": False})
    app.dependency_overrides[get_settings] = lambda: closed
    body = {"full_name": "A", "email": "a@example.com", "password": PASSWORD}
    assert anonymous.post("/api/auth/signup", json=body).status_code == 403
    assert anonymous.get("/api/platform/info").json()["registration_open"] is False
