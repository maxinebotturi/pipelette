from pipelette import __version__


def test_health_reports_ok_and_version(api):
    response = api.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_health_needs_no_token(api):
    assert api.get("/health").status_code == 200


def test_health_is_documented(api):
    paths = api.get("/openapi.json").json()["paths"]

    assert "/health" in paths


def test_unknown_route_is_not_found(api):
    assert api.get("/nope").status_code == 404
