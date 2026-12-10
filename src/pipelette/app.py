# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP API.

Only the health route exists for now. SMS and calls arrive in later steps.
"""

from fastapi import FastAPI
from pydantic import BaseModel

from . import __version__


class Health(BaseModel):
    """Answer of GET /health."""

    status: str
    version: str


def create_app() -> FastAPI:
    """Build the application. Tests call this to get a fresh instance."""
    app = FastAPI(
        title="Pipelette",
        version=__version__,
        summary="SMS and voice calls for a SIM7600 modem, behind one REST API.",
    )

    @app.get("/health", response_model=Health, tags=["monitoring"])
    def health() -> Health:
        """Tell whether the service is running. The modem is not checked yet."""
        return Health(status="ok", version=__version__)

    return app


app = create_app()
