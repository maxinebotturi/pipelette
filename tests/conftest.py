import pytest

from pipelette.settings import Settings


@pytest.fixture
def clients_file(tmp_path):
    """Where the clients file of this test lives. It does not exist at first."""
    return tmp_path / "config" / "clients.toml"


@pytest.fixture
def settings(clients_file):
    return Settings(clients_file=clients_file)


@pytest.fixture
def app(settings):
    # Imported here so that the tests of plain modules run without FastAPI.
    from pipelette.app import create_app

    return create_app(settings)


@pytest.fixture
def api(app):
    from fastapi.testclient import TestClient

    return TestClient(app)
