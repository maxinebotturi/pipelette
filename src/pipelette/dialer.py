# SPDX-License-Identifier: GPL-3.0-or-later
"""Placing a voice call and playing a sound into it.

Two ports of the modem are used. Commands go through one: dial, hang up. The
sound of the call goes through the other, once the modem says the call has
been picked up.

The steps of a call:

1. set the modem to 16 kHz sound, and check that it obeyed;
2. dial, and wait for the pick-up;
3. open the sound channel and send the recording at its real pace, while
   watching for a hang-up;
4. hang up and close the sound channel, whatever happened.
"""

import contextlib
import os
import re
import select
import termios
import threading
import time

from .audio import FRAME_BYTES, FRAME_SECONDS
from .modem import SIM_LOCKED


class CallError(Exception):
    """The call could not be made. The message is safe to show."""


class NoAnswer(CallError):
    """Nobody picked up: refused, busy, or rang out."""


def _open_port(path: str) -> int:
    """Open a serial port in raw mode: no byte may be altered, least of all sound."""
    descriptor = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        settings = termios.tcgetattr(descriptor)
        settings[0] = 0
        settings[1] = 0
        settings[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        settings[3] = 0
        settings[4] = settings[5] = termios.B115200
        termios.tcsetattr(descriptor, termios.TCSANOW, settings)
        termios.tcflush(descriptor, termios.TCIOFLUSH)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


class _CommandPort:
    """The command port of the modem, with a memory of what it answered."""

    def __init__(self, path: str) -> None:
        self.descriptor = _open_port(path)
        self.received = ""

    def read_available(self) -> None:
        with contextlib.suppress(BlockingIOError):
            self.received += os.read(self.descriptor, 1024).decode("ascii", "replace")

    def forget(self) -> None:
        """Drop what the modem said so far, so that an old answer is not taken for a new one."""
        self.read_available()
        self.received = ""

    def send(self, command: str) -> None:
        os.write(self.descriptor, (command + "\r").encode("ascii"))

    def find(self, words: tuple[str, ...]) -> str | None:
        """Return the first expected word found in the answers, and forget what precedes it."""
        positions = [(self.received.find(word), word) for word in words if word in self.received]
        if not positions:
            return None
        position, word = min(positions)
        self.received = self.received[position + len(word) :]
        return word

    def wait_for(
        self, words: tuple[str, ...], seconds: float, stop: threading.Event | None = None
    ) -> str | None:
        """Wait for one of the words. None when time is up, or when `stop` is set."""
        end = time.monotonic() + seconds
        while True:
            word = self.find(words)
            if word:
                return word
            left = end - time.monotonic()
            if left <= 0 or (stop is not None and stop.is_set()):
                return None
            ready, _, _ = select.select([self.descriptor], [], [], min(0.5, left))
            if ready:
                self.read_available()

    def ask(self, command: str, seconds: float = 3) -> tuple[str | None, str]:
        """Send a command; return its status (OK, ERROR or None) and the text before it."""
        self.forget()
        self.send(command)
        end = time.monotonic() + seconds
        while True:
            positions = [
                (self.received.find(word), word)
                for word in ("OK", "ERROR")
                if word in self.received
            ]
            if positions:
                position, word = min(positions)
                text = self.received[:position]
                self.received = self.received[position + len(word) :]
                return word, text
            left = end - time.monotonic()
            if left <= 0:
                return None, self.received
            ready, _, _ = select.select([self.descriptor], [], [], min(0.5, left))
            if ready:
                self.read_available()

    def close(self) -> None:
        os.close(self.descriptor)


class Dialer:
    def __init__(self, command_device: str, audio_device: str, ring_seconds: int = 15) -> None:
        self.command_device = command_device
        self.audio_device = audio_device
        self.ring_seconds = ring_seconds

    def check(self) -> None:
        """Raise CallError if the modem ports for calls are missing."""
        for device in (self.command_device, self.audio_device):
            if not device or not os.path.exists(device):
                raise CallError("The modem ports for calls are not connected.")

    def dial(self, number: str, sound: bytes, stop: threading.Event) -> bool:
        """Call `number`, wait for the pick-up, play `sound`, hang up.

        Returns True when the whole sound was played, False when the call was
        cut before the end. Raises NoAnswer when nobody picks up, CallError
        when the modem is in trouble. Setting `stop` ends the call at once.
        """
        self.check()
        try:
            commands = _CommandPort(self.command_device)
        except (OSError, termios.error) as error:
            raise CallError("The modem command port cannot be opened.") from error
        try:
            audio = _open_port(self.audio_device)
        except (OSError, termios.error) as error:
            commands.close()
            raise CallError("The modem sound port cannot be opened.") from error

        dialled = False
        try:
            _set_16khz(commands)

            commands.forget()
            commands.send(f"ATD{number};")  # the final semicolon asks for a voice call
            dialled = True
            answer = commands.wait_for(("OK", "ERROR", "NO CARRIER", "BUSY"), 15)
            if answer != "OK":
                # A locked SIM card makes the modem refuse without saying why.
                if _sim_locked(commands):
                    raise CallError(SIM_LOCKED)
                raise NoAnswer(f"The call was refused ({answer or 'no answer from the modem'}).")

            answer = commands.wait_for(
                ("VOICE CALL: BEGIN", "NO CARRIER", "BUSY", "NO ANSWER"),
                self.ring_seconds,
                stop,
            )
            if answer != "VOICE CALL: BEGIN":
                if stop.is_set():
                    raise CallError("The service is stopping.")
                if answer is None:
                    raise NoAnswer(f"Nobody picked up within {self.ring_seconds} seconds.")
                raise NoAnswer(f"Nobody picked up ({answer}).")

            # Open the sound channel. Some modems only agree after a few tries.
            for _ in range(5):
                commands.send("AT+CPCMREG=1")
                if commands.wait_for(("OK", "ERROR"), 3) == "OK":
                    break
                time.sleep(0.5)
            else:
                raise CallError("The modem refuses to open the sound channel.")

            termios.tcflush(audio, termios.TCIOFLUSH)
            return _play(commands, audio, sound, stop)
        except (OSError, termios.error) as error:
            raise CallError("The modem stopped answering during the call.") from error
        finally:
            # Whatever happened: hang up, then close the sound channel. Each
            # command is given the time to be answered, so that a late answer
            # cannot be taken for the answer to the first command of the next
            # call.
            with contextlib.suppress(OSError):
                if dialled:
                    commands.ask("AT+CHUP", 5)
                    commands.ask("AT+CPCMREG=0", 3)
            os.close(audio)
            commands.close()


def _sim_locked(commands: _CommandPort) -> bool:
    """Ask the modem whether the SIM card waits for a code. False when it cannot say."""
    _, text = commands.ask("AT+CPIN?")
    state = re.search(r"\+CPIN:\s*([^\r\n]+)", text or "")
    return bool(state) and state.group(1).strip() != "READY"


def _set_16khz(commands: _CommandPort) -> None:
    """Set the modem to 16 kHz sound and check that it really is.

    Without the check, a modem left at 8 kHz would play the voice at half
    speed, and the reverse would give a high-pitched, choppy voice.
    """
    status, _ = commands.ask("AT+CPCMFRM=1")
    _, text = commands.ask("AT+CPCMFRM?")
    read = re.search(r"\+CPCMFRM:\s*(\d)", text or "")
    if read and read.group(1) != "1":
        raise CallError("The modem refuses 16 kHz sound.")
    if not read and status != "OK":
        raise CallError("The modem does not answer on its command port.")


def _play(commands: _CommandPort, audio: int, sound: bytes, stop: threading.Event) -> bool:
    """Send the sound at its real pace. Return False if the call was cut before the end."""
    start = time.monotonic()
    for number, position in enumerate(range(0, len(sound), FRAME_BYTES)):
        if stop.is_set():
            return False
        frame = sound[position : position + FRAME_BYTES].ljust(FRAME_BYTES, b"\0")
        # Wait for the exact moment of this slice, while discarding what the
        # modem sends back (the voice of the person called) and watching for a
        # hang-up.
        while True:
            left = start + number * FRAME_SECONDS - time.monotonic()
            if left <= 0:
                break
            ready, _, _ = select.select([audio, commands.descriptor], [], [], left)
            if audio in ready:
                with contextlib.suppress(BlockingIOError):
                    os.read(audio, 4096)
            if commands.descriptor in ready:
                commands.read_available()
                if commands.find(("VOICE CALL: END", "NO CARRIER")):
                    return False
        # If the modem did not keep up, this slice is skipped instead of
        # falling behind.
        with contextlib.suppress(BlockingIOError):
            os.write(audio, frame)
    return True
