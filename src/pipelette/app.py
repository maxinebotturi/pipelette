# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTTP API.

Health, token checking, modem state, sending SMS and voice calls exist so
far. Reading SMS arrives in a later step.
"""

import contextlib
import logging
import os
import threading
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Protocol

from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel, Field

from . import __version__
from .auth import CurrentClient, require_scope
from .calls import MAX_TEXT, Call, CallService, Phone, QueueFull, Voice, clean
from .clients import Client, ClientsFileError, ClientStore
from .dialer import CallError, Dialer
from .journal import Journal
from .limits import RateLimiter
from .modem import GammuModem, ModemError, ModemStatus
from .settings import Settings, normalise_number
from .sms import MAX_PARTS, mask, plan
from .voice import PiperVoice, VoiceError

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


class CallRequest(BaseModel):
    """Body of POST /calls."""

    text: str = Field(
        max_length=2000,
        description=f"What the voice says, {MAX_TEXT} characters at most.",
    )
    to: str | None = Field(
        default=None,
        description="Number to call, in international format, such as +33612345678. "
        "Leave it out to call the default number.",
    )


class CallState(BaseModel):
    """Answer of POST /calls and GET /calls/{id}."""

    id: str
    status: str = Field(
        description="queued, preparing (the voice is being made) or calling; "
        "then completed, no_answer or failed."
    )
    to: str = Field(description="The number called, hidden except its last two digits.")
    detail: str | None = Field(description="Why the call did not go as hoped, if it did not.")
    sms_fallback: str | None = Field(
        description="'sent' or 'failed' when the text was sent by SMS instead; otherwise null."
    )
    created: datetime
    finished: datetime | None


def _setup_logging() -> None:
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:     %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


def create_app(
    settings: Settings | None = None,
    modem: Modem | None = None,
    voice: Voice | None = None,
    phone: Phone | None = None,
) -> FastAPI:
    """Build the application.

    Without argument the settings come from the environment and the modem, the
    voice and the phone are the real ones, which is what the server does.
    Tests pass their own.
    """
    if settings is None:
        settings = Settings.from_env(os.environ)
    _setup_logging()

    # One modem, one thing at a time: an SMS waits while a call is in progress.
    gate = threading.Lock()
    if modem is None:
        modem = GammuModem(
            settings.sms_device, settings.sms_connection, settings.sms_model, lock=gate
        )
    if voice is None:
        voice = PiperVoice(
            settings.voice, settings.voices_dir, settings.call_volume, settings.call_repeat
        )
    if phone is None:
        phone = Dialer(
            settings.call_command_device, settings.call_audio_device, settings.call_ring_seconds
        )

    journal = Journal(settings.journal_file)
    limiter = RateLimiter()

    def text_instead_of_call(number: str, text: str) -> None:
        modem.send_sms(number, text, plan(text).unicode)

    calls = CallService(
        voice,
        phone,
        text_instead_of_call,
        journal,
        gate=gate,
        sms_fallback=settings.call_sms_fallback,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        # The service is stopping: a call in progress is hung up first.
        calls.stop()

    app = FastAPI(
        title="Pipelette",
        version=__version__,
        summary="SMS and voice calls for a SIM7600 modem, behind one REST API.",
        docs_url="/docs" if settings.docs else None,
        redoc_url="/redoc" if settings.docs else None,
        openapi_url="/openapi.json" if settings.docs else None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.clients = ClientStore(settings.clients_file)
    app.state.modem = modem
    app.state.journal = journal
    app.state.limiter = limiter
    app.state.calls = calls

    try:
        log.info("%d API client(s) in %s", app.state.clients.count(), settings.clients_file)
    except ClientsFileError as error:
        log.error("Clients file rejected, every token is refused: %s", error)
    if not settings.allowed_numbers:
        log.warning("PIPELETTE_ALLOWED_NUMBERS is empty: nothing can be sent")
    if journal.writes_to_file:
        log.info("Journal file: %s", settings.journal_file)
    try:
        calls.check()
        log.info("Voice calls are ready, with the voice %s", settings.voice)
    except (VoiceError, CallError) as error:
        log.info("Voice calls are not available: %s", error)

    def recipient(to: str | None, kind: str, client: Client) -> str:
        """Return the number a request is for, or refuse the request."""
        if to is None:
            number = settings.default_number
            if number is None:
                raise HTTPException(422, "No recipient given, and no default number is set.")
        else:
            number = normalise_number(to)
            if number is None:
                raise HTTPException(
                    422, "The recipient must be in international format, such as +33612345678."
                )
        if number not in settings.allowed_numbers:
            journal.record(kind, client.name, "refused", to=mask(number), reason="not allowed")
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "This recipient is not in the allowed numbers."
            )
        return number

    def within_limit(kind: str, name: str, client: Client, number: str, limit: int) -> None:
        """Count one more action of the client, or refuse the request."""
        wait = limiter.take(client.name, kind, limit)
        if wait is not None:
            journal.record(kind, client.name, "refused", to=mask(number), reason="hourly limit")
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"The hourly {name} limit of this client is reached.",
                headers={"Retry-After": str(wait)},
            )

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
                422, f"The text needs {how.parts} SMS; the most allowed is {MAX_PARTS}."
            )
        number = recipient(request.to, "sms", client)
        within_limit(
            "sms", "SMS", client, number, _limit(client.sms_per_hour, settings.sms_per_hour)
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

    @app.post(
        "/calls", response_model=CallState, status_code=status.HTTP_202_ACCEPTED, tags=["calls"]
    )
    def place_call(
        request: CallRequest,
        client: Annotated[Client, Depends(require_scope("calls"))],
    ) -> CallState:
        """Ask for a call in which a synthetic voice reads the text.

        The answer comes at once, with an id: the call itself takes up to a
        minute. Ask GET /calls/{id} how it went. If the call does not go
        through, the text is sent by SMS instead.

        Refusals: 422 for an empty or too long text or a malformed number, 403
        for a number outside the allowed list, 429 once the hourly limit of the
        client is reached or when too many calls are waiting, 503 when calls
        cannot be made at all (no voice installed, modem not connected).
        """
        text = clean(request.text)
        if not text:
            raise HTTPException(422, "The text is empty.")
        if len(text) > MAX_TEXT:
            raise HTTPException(
                422,
                f"The text has {len(text)} characters; the most allowed for a call is {MAX_TEXT}.",
            )
        number = recipient(request.to, "call", client)
        try:
            calls.check()
        except (VoiceError, CallError) as error:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(error)) from error
        within_limit(
            "call", "call", client, number, _limit(client.calls_per_hour, settings.calls_per_hour)
        )

        try:
            call = calls.submit(client.name, number, text)
        except QueueFull as error:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many calls are waiting already.",
                headers={"Retry-After": "60"},
            ) from error
        return _call_state(call)

    @app.get("/calls/{call_id}", response_model=CallState, tags=["calls"])
    def call_state(
        call_id: str,
        client: Annotated[Client, Depends(require_scope("calls"))],
    ) -> CallState:
        """Tell how a call went. A client only sees the calls it asked for.

        Calls are kept in memory: they are forgotten when the service restarts,
        and the oldest ones go once a hundred are remembered.
        """
        call = calls.get(call_id)
        if call is None or call.client != client.name:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown call.")
        return _call_state(call)

    return app


def _limit(own: int | None, default: int) -> int:
    return own if own is not None else default


def _call_state(call: Call) -> CallState:
    return CallState(
        id=call.id,
        status=call.status,
        to=mask(call.number),
        detail=call.detail,
        sms_fallback=call.sms_fallback,
        created=call.created,
        finished=call.finished,
    )
