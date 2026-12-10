from typing import Annotated

from fastapi import Depends
from fastapi.testclient import TestClient

from pipelette.app import create_app
from pipelette.auth import require_scope
from pipelette.clients import Client, add_client, new_token, remove_client
from pipelette.settings import Settings


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# --- 401: who are you? --------------------------------------------------------


def test_whoami_without_token_is_unauthorized(api):
    response = api.get("/whoami")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_whoami_with_unknown_token_is_unauthorized(api, clients_file):
    add_client(clients_file, "backup-nas", ["sms:send"])

    response = api.get("/whoami", headers=bearer(new_token()))

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_whoami_with_another_scheme_is_unauthorized(api, clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])

    assert api.get("/whoami", headers={"Authorization": f"Basic {token}"}).status_code == 401
    assert api.get("/whoami", headers={"Authorization": token}).status_code == 401


def test_token_is_not_accepted_in_the_url(api, clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])

    assert api.get("/whoami", params={"token": token}).status_code == 401
    assert api.get("/whoami", params={"access_token": token}).status_code == 401


def test_the_hash_of_a_token_is_not_a_token(api, clients_file):
    add_client(clients_file, "backup-nas", ["sms:send"])
    stored_hash = clients_file.read_text(encoding="utf-8").split('token_sha256 = "')[1][:64]

    assert api.get("/whoami", headers=bearer(stored_hash)).status_code == 401


# --- 200: a valid token -------------------------------------------------------


def test_whoami_describes_the_client(api, clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send", "sms:read"])

    response = api.get("/whoami", headers=bearer(token))

    assert response.status_code == 200
    assert response.json() == {
        "client": "backup-nas",
        "scopes": ["sms:send", "sms:read"],
        "limits": {"sms_per_hour": 20, "calls_per_hour": 5},
    }


def test_whoami_never_returns_the_token_or_its_hash(api, clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])
    stored_hash = clients_file.read_text(encoding="utf-8").split('token_sha256 = "')[1][:64]

    body = api.get("/whoami", headers=bearer(token)).text

    assert token not in body
    assert stored_hash not in body


def test_limits_of_the_client_win_over_the_defaults(clients_file):
    token = add_client(clients_file, "ad-server", ["calls"], sms_per_hour=0, calls_per_hour=2)
    settings = Settings(clients_file=clients_file, sms_per_hour=50, calls_per_hour=9)
    api = TestClient(create_app(settings))

    limits = api.get("/whoami", headers=bearer(token)).json()["limits"]

    assert limits == {"sms_per_hour": 0, "calls_per_hour": 2}


def test_default_limits_come_from_the_settings(clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])
    settings = Settings(clients_file=clients_file, sms_per_hour=50, calls_per_hour=9)
    api = TestClient(create_app(settings))

    limits = api.get("/whoami", headers=bearer(token)).json()["limits"]

    assert limits == {"sms_per_hour": 50, "calls_per_hour": 9}


def test_each_client_is_recognised_by_its_own_token(api, clients_file):
    first = add_client(clients_file, "one", ["sms:send"])
    second = add_client(clients_file, "two", ["calls"])

    assert api.get("/whoami", headers=bearer(first)).json()["client"] == "one"
    assert api.get("/whoami", headers=bearer(second)).json()["client"] == "two"


# --- changes take effect without a restart ----------------------------------


def test_token_created_while_the_service_runs_works_at_once(api, clients_file):
    assert api.get("/whoami", headers=bearer(new_token())).status_code == 401

    token = add_client(clients_file, "backup-nas", ["sms:send"])

    assert api.get("/whoami", headers=bearer(token)).status_code == 200


def test_revoked_token_stops_working_at_once(api, clients_file):
    kept = add_client(clients_file, "kept", ["sms:send"])
    revoked = add_client(clients_file, "revoked", ["calls"])
    assert api.get("/whoami", headers=bearer(revoked)).status_code == 200

    remove_client(clients_file, "revoked")

    assert api.get("/whoami", headers=bearer(revoked)).status_code == 401
    assert api.get("/whoami", headers=bearer(kept)).status_code == 200


def test_broken_clients_file_locks_everyone_out_until_fixed(api, clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])
    good = clients_file.read_text(encoding="utf-8")
    assert api.get("/whoami", headers=bearer(token)).status_code == 200

    clients_file.write_text(good + "\nbroken = [", encoding="utf-8")
    response = api.get("/whoami", headers=bearer(token))
    assert response.status_code == 503
    assert token not in response.text
    # The service itself is still up, and says so.
    assert api.get("/health").status_code == 200

    clients_file.write_text(good, encoding="utf-8")
    assert api.get("/whoami", headers=bearer(token)).status_code == 200


def test_service_starts_with_a_broken_clients_file(clients_file):
    clients_file.parent.mkdir(parents=True)
    clients_file.write_text("clients = [", encoding="utf-8")

    api = TestClient(create_app(Settings(clients_file=clients_file)))

    assert api.get("/health").status_code == 200
    assert api.get("/whoami", headers=bearer(new_token())).status_code == 503


# --- 403: you may not do that -------------------------------------------------


def with_calls_route(app):
    """Add a route that needs the 'calls' scope, as the real ones will."""

    @app.get("/needs-calls")
    def needs_calls(client: Annotated[Client, Depends(require_scope("calls"))]) -> dict[str, str]:
        return {"client": client.name}


def test_route_refuses_a_token_without_its_scope(app, api, clients_file):
    with_calls_route(app)
    token = add_client(clients_file, "backup-nas", ["sms:send", "sms:read"])

    response = api.get("/needs-calls", headers=bearer(token))

    assert response.status_code == 403
    assert "calls" in response.json()["detail"]


def test_route_accepts_a_token_with_its_scope(app, api, clients_file):
    with_calls_route(app)
    token = add_client(clients_file, "ad-server", ["sms:send", "calls"])

    response = api.get("/needs-calls", headers=bearer(token))

    assert response.status_code == 200
    assert response.json() == {"client": "ad-server"}


def test_route_with_a_scope_still_needs_a_token(app, api):
    with_calls_route(app)

    assert api.get("/needs-calls").status_code == 401
    assert api.get("/needs-calls", headers=bearer(new_token())).status_code == 401


# --- documentation ------------------------------------------------------------


def test_docs_are_served_by_default(api):
    assert api.get("/docs").status_code == 200
    assert api.get("/openapi.json").status_code == 200


def test_docs_declare_the_bearer_token(api):
    schema = api.get("/openapi.json").json()

    schemes = schema["components"]["securitySchemes"]
    assert any(
        scheme["type"] == "http" and scheme["scheme"] == "bearer" for scheme in schemes.values()
    )
    assert schema["paths"]["/whoami"]["get"]["security"]
    assert "security" not in schema["paths"]["/health"]["get"]


def test_docs_can_be_turned_off(clients_file):
    api = TestClient(create_app(Settings(clients_file=clients_file, docs=False)))

    assert api.get("/docs").status_code == 404
    assert api.get("/redoc").status_code == 404
    assert api.get("/openapi.json").status_code == 404
    assert api.get("/health").status_code == 200


# --- settings from the environment ---------------------------------------------


def test_app_reads_its_settings_from_the_environment(clients_file, monkeypatch):
    monkeypatch.setenv("PIPELETTE_CLIENTS_FILE", str(clients_file))
    monkeypatch.setenv("PIPELETTE_ALLOWED_NUMBERS", "+33612345678")
    monkeypatch.setenv("PIPELETTE_SMS_PER_HOUR", "7")
    token = add_client(clients_file, "backup-nas", ["sms:send"])

    app = create_app()

    assert app.state.settings.default_number == "+33612345678"
    limits = TestClient(app).get("/whoami", headers=bearer(token)).json()["limits"]
    assert limits["sms_per_hour"] == 7
