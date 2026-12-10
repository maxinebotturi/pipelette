from fastapi.testclient import TestClient

from pipelette import __version__
from pipelette.app import create_app


def test_health_reports_ok_and_version():
    client = TestClient(create_app())

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_health_is_documented():
    client = TestClient(create_app())

    paths = client.get("/openapi.json").json()["paths"]

    assert "/health" in paths


def test_unknown_route_is_not_found():
    client = TestClient(create_app())

    assert client.get("/nope").status_code == 404
