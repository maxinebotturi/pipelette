# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP API.

Health and token checking exist so far. SMS and calls arrive in later steps.
"""

import logging
import os

from fastapi import FastAPI
from pydantic import BaseModel

from . import __version__
from .auth import CurrentClient
from .clients import ClientsFileError, ClientStore
from .settings import Settings

log = logging.getLogger("pipelette")


class Health(BaseModel):
    """Answer of GET /health."""

    status: str
    version: str


class Limits(BaseModel):
    sms_per_hour: int
    calls_per_hour: int


class WhoAmI(BaseModel):
    """Answer of GET /whoami."""

    client: str
    scopes: list[str]
    limits: Limits


def _setup_logging() -> None:
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the application.

    Without argument the settings come from the environment, which is what the
    server does. Tests pass their own settings.
    """
    if settings is None:
        settings = Settings.from_env(os.environ)
    _setup_logging()

    app = FastAPI(
        title="Pipelette",
        version=__version__,
        summary="SMS and voice calls for a SIM7600 modem, behind one REST API.",
        docs_url="/docs" if settings.docs else None,
        redoc_url="/redoc" if settings.docs else None,
        openapi_url="/openapi.json" if settings.docs else None,
    )
    app.state.settings = settings
    app.state.clients = ClientStore(settings.clients_file)

    try:
        log.info("%d API client(s) in %s", app.state.clients.count(), settings.clients_file)
    except ClientsFileError as error:
        log.error("Clients file rejected, every token is refused: %s", error)
    if not settings.allowed_numbers:
        log.warning("PIPELETTE_ALLOWED_NUMBERS is empty: nothing can be sent")

    @app.get("/health", response_model=Health, tags=["monitoring"])
    def health() -> Health:
        """Tell whether the service is running. Open to all; the modem is not checked yet."""
        return Health(status="ok", version=__version__)

    @app.get("/whoami", response_model=WhoAmI, tags=["auth"])
    def whoami(client: CurrentClient) -> WhoAmI:
        """Check a token: name of its client, what it may do, and its hourly limits."""
        sms = client.sms_per_hour if client.sms_per_hour is not None else settings.sms_per_hour
        calls = (
            client.calls_per_hour
            if client.calls_per_hour is not None
            else settings.calls_per_hour
        )
        return WhoAmI(
            client=client.name,
            scopes=list(client.scopes),
            limits=Limits(sms_per_hour=sms, calls_per_hour=calls),
        )

    return app
