# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP API.

Health, token checking, modem state and sending SMS exist so far. Reading SMS
and calls arrive in later steps.
"""

import logging
import os
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from . import __version__
from .auth import CurrentClient, require_scope
from .clients import Client, ClientsFileError, ClientStore
from .journal import Journal
from .limits import RateLimiter
from .modem import GammuModem, ModemError, ModemStatus
from .settings import Settings, normalise_number
from .sms import MAX_PARTS, mask, plan

log = logging.getLogger("pipelette")


class Modem(Protocol):
    """What the API needs from a modem. Tests plug in a fake one."""

    def send_sms(self, number: str, text: str, unicode: bool) -> int:
        """Send a text and return the number of SMS it took."""
        ...

    def status(self) -> ModemStatus:
        """Ask the modem for its state."""
        ...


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


class ModemState(BaseModel):
    """Answer of GET /modem."""

    manufacturer: str
    model: str
    operator: str
    network_state: str
    signal_percent: int


class SmsRequest(BaseModel):
    """Body of POST /sms."""

    text: str = Field(
        max_length=2000,
        description="The message. Long texts are cut into several SMS.",
    )
    to: str | None = Field(
        default=None,
        description="Recipient in international format, such as +33612345678. "
        "Leave it out to use the default number.",
    )


class SmsSent(BaseModel):
    """Answer of POST /sms."""

    status: str
    to: str = Field(description="The recipient, hidden except its last two digits.")
    parts: int = Field(description="Number of SMS the text took.")


def _setup_logging() -> None:
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


def create_app(settings: Settings | None = None, modem: Modem | None = None) -> FastAPI:
    """Build the application.

    Without argument the settings come from the environment and the modem is
    the real one, which is what the server does. Tests pass their own.
    """
    if settings is None:
        settings = Settings.from_env(os.environ)
    if modem is None:
        modem = GammuModem(settings.sms_device, settings.sms_connection, settings.sms_model)
    _setup_logging()

    app = FastAPI(
        title="Pipelette",
        version=__version__,
        summary="SMS and voice calls for a SIM7600 modem, behind one REST API.",
        docs_url="/docs" if settings.docs else None,
        redoc_url="/redoc" if settings.docs else None,
        openapi_url="/openapi.json" if settings.docs else None,
    )
    journal = Journal(settings.journal_file)
    limiter = RateLimiter()
    app.state.settings = settings
    app.state.clients = ClientStore(settings.clients_file)
    app.state.modem = modem
    app.state.journal = journal
    app.state.limiter = limiter

    try:
        log.info("%d API client(s) in %s", app.state.clients.count(), settings.clients_file)
    except ClientsFileError as error:
        log.error("Clients file rejected, every token is refused: %s", error)
    if not settings.allowed_numbers:
        log.warning("PIPELETTE_ALLOWED_NUMBERS is empty: nothing can be sent")
    if journal.writes_to_file:
        log.info("Journal file: %s", settings.journal_file)

    @app.get("/health", response_model=Health, tags=["monitoring"])
    def health() -> Health:
        """Tell whether the service is running. Open to all; the modem is not checked."""
        return Health(status="ok", version=__version__)

    @app.get("/whoami", response_model=WhoAmI, tags=["auth"])
    def whoami(client: CurrentClient) -> WhoAmI:
        """Check a token: name of its client, what it may do, and its hourly limits."""
        return WhoAmI(
            client=client.name,
            scopes=list(client.scopes),
            limits=Limits(
                sms_per_hour=_limit(client.sms_per_hour, settings.sms_per_hour),
                calls_per_hour=_limit(client.calls_per_hour, settings.calls_per_hour),
            ),
        )

    @app.get("/modem", response_model=ModemState, tags=["monitoring"])
    def modem_state(client: CurrentClient) -> ModemState:
        """Ask the modem who it is, which network it is on and how strong the signal is."""
        try:
            state = modem.status()
        except ModemError as error:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error
        return ModemState(
            manufacturer=state.manufacturer,
            model=state.model,
            operator=state.operator,
            network_state=state.network_state,
            signal_percent=state.signal_percent,
        )

    @app.post("/sms", response_model=SmsSent, tags=["sms"])
    def send_sms(
        request: SmsRequest,
        client: Annotated[Client, Depends(require_scope("sms:send"))],
    ) -> SmsSent:
        """Send a text message and answer once the modem has taken it.

        Refusals: 422 for an empty or too long text or a malformed number, 403
        for a number outside the allowed list, 429 once the hourly limit of the
        client is reached, 503 when the modem cannot send.
        """
        text = request.text
        if not text.strip():
            raise HTTPException(422, "The text is empty.")
        how = plan(text)
        if how.parts > MAX_PARTS:
            raise HTTPException(
                422,
                f"The text needs {how.parts} SMS; the most allowed is {MAX_PARTS}.",
            )

        if request.to is None:
            number = settings.default_number
            if number is None:
                raise HTTPException(
                    422,
                    "No recipient given, and no default number is set.",
                )
        else:
            number = normalise_number(request.to)
            if number is None:
                raise HTTPException(
                    422,
                    "The recipient must be in international format, such as +33612345678.",
                )
        if number not in settings.allowed_numbers:
            journal.record("sms", client.name, "refused", to=mask(number), reason="not allowed")
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "This recipient is not in the allowed numbers."
            )

        wait = limiter.take(client.name, "sms", _limit(client.sms_per_hour, settings.sms_per_hour))
        if wait is not None:
            journal.record("sms", client.name, "refused", to=mask(number), reason="hourly limit")
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "The hourly SMS limit of this client is reached.",
                headers={"Retry-After": str(wait)},
            )

        try:
            parts = modem.send_sms(number, text, how.unicode)
        except ModemError as error:
            journal.record(
                "sms", client.name, "failed", to=mask(number), chars=len(text), reason=str(error)
            )
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error

        journal.record("sms", client.name, "sent", to=mask(number), chars=len(text), parts=parts)
        return SmsSent(status="sent", to=mask(number), parts=parts)

    return app


def _limit(own: int | None, default: int) -> int:
    return own if own is not None else default
