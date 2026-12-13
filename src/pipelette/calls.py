# SPDX-License-Identifier: GPL-3.0-or-later
"""The calls waiting to be made, and what became of them.

A call takes time: the voice has to be made, the phone rings, the message is
read. So a request is only put in a queue, and answered at once; one worker
then makes the calls one after the other. The state of each call is kept in
memory for a while, so that whoever asked can find out how it went.

When a call does not go through, its text is sent by SMS instead, so that the
information still arrives.
"""

import dataclasses
import logging
import queue
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from .dialer import CallError, NoAnswer
from .journal import Journal
from .sms import mask, shorten
from .voice import VoiceError

log = logging.getLogger("pipelette")

#: A longer text is refused: read twice, it would make an endless call.
MAX_TEXT = 400

#: States a call goes through, then the three it can end in.
QUEUED, PREPARING, CALLING = "queued", "preparing", "calling"
COMPLETED, NO_ANSWER, FAILED = "completed", "no_answer", "failed"


class Voice(Protocol):
    def check(self) -> None:
        """Raise VoiceError if the voice cannot be used."""
        ...

    def synthesize(self, text: str) -> bytes:
        """Return the text spoken, as sound ready for the modem."""
        ...


class Phone(Protocol):
    def check(self) -> None:
        """Raise CallError if calls cannot be placed."""
        ...

    def dial(self, number: str, sound: bytes, stop: threading.Event) -> bool:
        """Place the call and play the sound; True if it was played to the end."""
        ...


class QueueFull(Exception):
    """Too many calls are already waiting."""


@dataclass
class Call:
    id: str
    client: str
    number: str
    status: str
    created: datetime
    #: Why the call did not go as hoped, when it did not.
    detail: str | None = None
    #: What happened to the SMS sent instead: "sent", "failed", or None if none was due.
    sms_fallback: str | None = None
    finished: datetime | None = None


def clean(text: str) -> str:
    """Turn control characters and line breaks into spaces, and trim."""
    return " ".join("".join(char if char.isprintable() else " " for char in text).split())


class CallService:
    def __init__(
        self,
        voice: Voice,
        phone: Phone,
        send_sms: Callable[[str, str], None],
        journal: Journal,
        gate: threading.Lock | None = None,
        sms_fallback: bool = True,
        waiting: int = 5,
        remembered: int = 100,
    ) -> None:
        self.voice = voice
        self.phone = phone
        self.send_sms = send_sms
        self.journal = journal
        #: Held while the modem is on a call, so that nothing else uses it.
        self.gate = gate or threading.Lock()
        self.sms_fallback = sms_fallback
        self.remembered = remembered
        self._queue: queue.Queue[tuple[Call, str]] = queue.Queue(maxsize=waiting)
        self._calls: OrderedDict[str, Call] = OrderedDict()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None

    def check(self) -> None:
        """Raise VoiceError or CallError if calls cannot be made at all right now."""
        self.voice.check()
        self.phone.check()

    def submit(self, client: str, number: str, text: str) -> Call:
        """Queue a call and return its record. Raises QueueFull."""
        call = Call(
            id=secrets.token_urlsafe(9),
            client=client,
            number=number,
            status=QUEUED,
            created=datetime.now(UTC),
        )
        with self._lock:
            try:
                self._queue.put_nowait((call, text))
            except queue.Full:
                raise QueueFull from None
            self._calls[call.id] = call
            while len(self._calls) > self.remembered:
                self._calls.popitem(last=False)
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, name="calls", daemon=True)
                self._worker.start()
            return dataclasses.replace(call)

    def get(self, call_id: str) -> Call | None:
        """Return a copy of the record of a call, or None if it is unknown or forgotten."""
        with self._lock:
            call = self._calls.get(call_id)
            return dataclasses.replace(call) if call else None

    def stop(self, timeout: float = 20.0) -> None:
        """Stop the worker; a call in progress is hung up first."""
        self._stop.set()
        worker = self._worker
        if worker is not None:
            worker.join(timeout)

    # --- the worker ---------------------------------------------------------

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                call, text = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self._handle(call, text)
            except Exception:
                log.exception("Call %s: unexpected error", call.id)
                self._finish(call, text, FAILED, "Unexpected error.", None)

    def _handle(self, call: Call, text: str) -> None:
        status, detail = self._call(call, text)

        fallback = None
        if status != COMPLETED and self.sms_fallback and not self._stop.is_set():
            try:
                self.send_sms(call.number, shorten(text))
                fallback = "sent"
            except Exception as error:
                log.error("Call %s: the SMS sent instead failed too: %s", call.id, error)
                fallback = "failed"
        self._finish(call, text, status, detail, fallback)

    def _call(self, call: Call, text: str) -> tuple[str, str | None]:
        """Make the call; return how it ended and, if not well, why."""
        try:
            self._set(call, PREPARING)
            sound = self.voice.synthesize(text)
            self._set(call, CALLING)
            with self.gate:
                played = self.phone.dial(call.number, sound, self._stop)
        except NoAnswer as error:
            return NO_ANSWER, str(error)
        except (CallError, VoiceError) as error:
            return FAILED, str(error)
        except Exception:
            log.exception("Call %s: unexpected error", call.id)
            return FAILED, "Unexpected error."
        if played:
            return COMPLETED, None
        return COMPLETED, "The call ended before the end of the message."

    def _set(self, call: Call, status: str) -> None:
        with self._lock:
            call.status = status

    def _finish(
        self, call: Call, text: str, status: str, detail: str | None, fallback: str | None
    ) -> None:
        with self._lock:
            call.status = status
            call.detail = detail
            call.sms_fallback = fallback
            call.finished = datetime.now(UTC)
        details: dict[str, object] = {"to": mask(call.number), "chars": len(text)}
        if detail:
            details["reason"] = detail
        if fallback:
            details["sms"] = fallback
        self.journal.record("call", call.client, status, **details)
