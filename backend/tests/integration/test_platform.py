import pytest


def test_health(anonymous):
    assert anonymous.get("/api/health/live").json() == {"status": "ok"}
    assert anonymous.get("/api/health/ready").json() == {"status": "ok", "database": "ok"}


def test_info_is_public_and_honest_about_the_engine(anonymous):
    info = anonymous.get("/api/platform/info").json()
    assert info["build_engine_available"] is False
    assert info["needs_first_account"] is True
    assert {"vite", "static"} <= {f["id"] for f in info["frameworks"]}


@pytest.mark.parametrize("path", ["status", "users", "audit"])
def test_admin_routes_need_an_admin(client, other, anonymous, path):
    assert client.get(f"/api/admin/{path}").status_code == 200
    assert other.get(f"/api/admin/{path}").status_code == 403
    assert anonymous.get(f"/api/admin/{path}").status_code == 401


def test_status_exposes_no_secrets(client):
    from app.core.config import get_settings

    text = client.get("/api/admin/status").text
    settings = get_settings()
    for secret in (settings.jwt_secret, settings.encryption_key):
        assert secret.get_secret_value() not in text
    assert client.get("/api/admin/status").json()["schema_revision"] == "0004"


def test_disabling_an_account_ends_its_sessions(client, other):
    users = {u["email"]: u for u in client.get("/api/admin/users").json()}
    url = f"/api/admin/users/{users['other@example.com']['id']}"
    assert client.patch(url, json={"is_active": False}).status_code == 200
    assert other.get("/api/users/me").status_code == 401
    client.patch(url, json={"is_active": True})
    assert other.get("/api/users/me").status_code == 401
    own = f"/api/admin/users/{users['owner@example.com']['id']}"
    assert client.patch(own, json={"is_active": False}).status_code == 409


def test_unknown_route_uses_the_error_shape(anonymous):
    response = anonymous.get("/api/nope")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
