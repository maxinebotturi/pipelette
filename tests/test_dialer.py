import contextlib
import os
import threading
import time

import pytest

from pipelette.audio import FRAME_BYTES, RATE
from pipelette.dialer import CallError, Dialer, NoAnswer
from pipelette.modem import SIM_LOCKED

NUMBER = "+33639980000"


class FakeModem:
    """A modem made of two pseudo-terminals: one for commands, one for sound.

    It answers the commands of a call as a SIM7600 does, and keeps what it was
    sent. `mode` chooses how the call goes.
    """

    def __init__(self):
        self.command_master, self.command_slave = os.openpty()
        self.audio_master, self.audio_slave = os.openpty()
        self.command_port = os.ttyname(self.command_slave)
        self.audio_port = os.ttyname(self.audio_slave)
        self.commands = []
        self.audio = bytearray()
        self.mode = "answers"
        #: What the SIM card says of itself: READY, or the code it waits for.
        self.sim = "READY"
        self.sound_format = "0"
        self.refuses_16khz = False
        self.slow_to_hang_up = 0.0
        self.in_call = False
        self.overlap = False
        self.first_sound = self.last_sound = None
        self._timers = []
        threading.Thread(target=self._serve_commands, daemon=True).start()
        threading.Thread(target=self._serve_audio, daemon=True).start()

    def close(self):
        for timer in self._timers:
            timer.cancel()
        for descriptor in (
            self.command_master,
            self.command_slave,
            self.audio_master,
            self.audio_slave,
        ):
            with contextlib.suppress(OSError):
                os.close(descriptor)

    def say(self, text):
        with contextlib.suppress(OSError):
            os.write(self.command_master, f"\r\n{text}\r\n".encode())

    def later(self, seconds, text):
        timer = threading.Timer(seconds, self.say, [text])
        self._timers.append(timer)
        timer.start()

    def _serve_commands(self):
        buffer = b""
        while True:
            try:
                buffer += os.read(self.command_master, 1024)
            except OSError:
                return
            while b"\r" in buffer:
                line, buffer = buffer.split(b"\r", 1)
                command = line.decode().strip()
                if command:
                    self.commands.append(command)
                    self._answer(command)

    def _answer(self, command):
        if self.mode == "silent":
            return
        if command.startswith("ATD"):
            if self.in_call:
                self.overlap = True
            if self.sim != "READY" or self.mode == "errors":
                self.say("ERROR")
                return
            if self.mode == "refuses":
                self.say("NO CARRIER")
                return
            self.in_call = True
            self.say("OK")
            if self.mode == "busy":
                self.later(0.3, "BUSY")
            elif self.mode != "rings forever":
                self.later(0.3, "VOICE CALL: BEGIN")
                if self.mode == "hangs up":
                    self.later(0.8, "VOICE CALL: END: 000005")
        elif command == "AT+CPIN?":
            self.say(f"+CPIN: {self.sim}\r\n\r\nOK")
        elif command == "AT+CPCMREG=1":
            self.say("OK")
        elif command.startswith("AT+CPCMFRM="):
            if self.refuses_16khz:
                self.say("ERROR")
            else:
                self.sound_format = command[-1]
                self.say("OK")
        elif command == "AT+CPCMFRM?":
            self.say(f"+CPCMFRM: {self.sound_format}\r\n\r\nOK")
        elif command == "AT+CHUP":
            self.in_call = False
            self.later(self.slow_to_hang_up, "VOICE CALL: END: 000005\r\n\r\nOK")
        elif command == "AT+CPCMREG=0":
            self.later(self.slow_to_hang_up, "OK")

    def _serve_audio(self):
        while True:
            try:
                data = os.read(self.audio_master, 8192)
            except OSError:
                return
            now = time.monotonic()
            if self.first_sound is None:
                self.first_sound = now
            self.last_sound = now
            self.audio += data
            # The voice of the person called comes back on the same port; it
            # includes bytes that a badly set port would swallow or alter.
            with contextlib.suppress(OSError):
                os.write(self.audio_master, bytes([0x11, 0x13, 0x0D, 0x0A]) * 8)


@pytest.fixture
def modem():
    fake = FakeModem()
    yield fake
    fake.close()


@pytest.fixture
def dialer(modem):
    return Dialer(modem.command_port, modem.audio_port, ring_seconds=2)


def sound(seconds):
    """A recognisable sound: every byte value in turn, control characters included."""
    return bytes(i % 256 for i in range(int(RATE * seconds) * 2))


def settle():
    """Leave the fake modem the time to note the last commands."""
    time.sleep(0.2)


CALL = [
    "AT+CPCMFRM=1",
    "AT+CPCMFRM?",
    f"ATD{NUMBER};",
    "AT+CPCMREG=1",
    "AT+CHUP",
    "AT+CPCMREG=0",
]


# --- a call that goes well ---------------------------------------------------


def test_call_follows_the_expected_steps(modem, dialer):
    played = dialer.dial(NUMBER, sound(0.5), threading.Event())
    settle()

    assert played is True
    assert modem.commands == CALL
    assert modem.in_call is False


def test_sound_arrives_whole_and_unaltered(modem, dialer):
    recording = sound(0.5)

    dialer.dial(NUMBER, recording, threading.Event())
    settle()

    assert bytes(modem.audio) == recording


def test_last_slice_is_padded_with_silence(modem, dialer):
    recording = sound(0.1)[: FRAME_BYTES * 4 + 100]

    dialer.dial(NUMBER, recording, threading.Event())
    settle()

    assert len(modem.audio) == FRAME_BYTES * 5
    assert bytes(modem.audio[: len(recording)]) == recording
    assert bytes(modem.audio[len(recording) :]) == bytes(FRAME_BYTES - 100)


def test_sound_is_sent_at_its_real_pace(modem, dialer):
    dialer.dial(NUMBER, sound(1.0), threading.Event())
    settle()

    # One second of sound takes one second, neither rushed nor dragged.
    assert 0.9 < modem.last_sound - modem.first_sound < 1.2


def test_modem_is_set_to_16_khz_before_dialling(modem, dialer):
    dialer.dial(NUMBER, sound(0.1), threading.Event())

    assert modem.sound_format == "1"
    assert modem.commands.index("AT+CPCMFRM=1") < modem.commands.index(f"ATD{NUMBER};")


def test_two_calls_in_a_row(modem, dialer):
    assert dialer.dial(NUMBER, sound(0.2), threading.Event()) is True
    assert dialer.dial(NUMBER, sound(0.2), threading.Event()) is True
    settle()

    assert modem.commands == CALL * 2
    assert modem.overlap is False
    assert len(modem.audio) == len(sound(0.2)) * 2


def test_late_answers_of_one_call_do_not_leak_into_the_next(modem, dialer):
    # A modem that takes its time to confirm the hang-up. If the dialer left
    # before the confirmation, it would arrive during the next call and be
    # taken for the answer to its first command.
    modem.slow_to_hang_up = 0.4

    assert dialer.dial(NUMBER, sound(0.2), threading.Event()) is True
    assert dialer.dial(NUMBER, sound(0.2), threading.Event()) is True
    settle()

    assert modem.commands == CALL * 2
    assert modem.overlap is False
    assert len(modem.audio) == len(sound(0.2)) * 2


# --- nobody picks up ----------------------------------------------------------


def test_phone_that_rings_out_is_given_up(modem, dialer):
    modem.mode = "rings forever"
    started = time.monotonic()

    with pytest.raises(NoAnswer, match="within 2 seconds"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())
    settle()

    assert 1.9 < time.monotonic() - started < 4
    assert "AT+CHUP" in modem.commands
    assert "AT+CPCMREG=1" not in modem.commands
    assert not modem.audio


def test_refused_call(modem, dialer):
    modem.mode = "refuses"

    with pytest.raises(NoAnswer, match=r"refused \(NO CARRIER\)"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())

    assert not modem.audio


def test_modem_that_answers_error_with_a_ready_sim_card(modem, dialer):
    modem.mode = "errors"

    with pytest.raises(NoAnswer, match=r"refused \(ERROR\)"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())

    assert "AT+CPIN?" in modem.commands


def test_locked_sim_card_is_named_instead_of_a_refused_call(modem, dialer):
    # Seen on a real modem after a power cut: the SIM card waits for its PIN,
    # and the modem answers a bare ERROR to the dialling command.
    modem.sim = "SIM PIN"

    with pytest.raises(CallError) as caught:
        dialer.dial(NUMBER, sound(0.5), threading.Event())
    settle()

    # A trouble of the modem, not somebody who did not pick up.
    assert type(caught.value) is CallError
    assert str(caught.value) == SIM_LOCKED
    assert "AT+CPIN?" in modem.commands
    assert "AT+CHUP" in modem.commands
    assert not modem.audio


def test_sim_card_blocked_after_wrong_codes_is_named_too(modem, dialer):
    modem.sim = "SIM PUK"

    with pytest.raises(CallError, match="locked and waits for its code"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())


def test_busy_line(modem, dialer):
    modem.mode = "busy"

    with pytest.raises(NoAnswer, match=r"Nobody picked up \(BUSY\)"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())
    settle()

    assert "AT+CHUP" in modem.commands
    assert not modem.audio


# --- the call is cut -----------------------------------------------------------


def test_hang_up_during_the_message_stops_the_sound(modem, dialer):
    modem.mode = "hangs up"

    played = dialer.dial(NUMBER, sound(3.0), threading.Event())
    settle()

    assert played is False
    assert 0 < len(modem.audio) < len(sound(1.5))
    assert modem.commands[-2:] == ["AT+CHUP", "AT+CPCMREG=0"]


def test_stopping_while_it_rings_hangs_up_at_once(modem):
    modem.mode = "rings forever"
    dialer = Dialer(modem.command_port, modem.audio_port, ring_seconds=60)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()

    with pytest.raises(CallError, match="stopping"):
        dialer.dial(NUMBER, sound(0.5), stop)
    settle()

    assert time.monotonic() - started < 3
    assert "AT+CHUP" in modem.commands
    assert not modem.audio


def test_stopping_during_the_message_hangs_up_at_once(modem, dialer):
    stop = threading.Event()
    threading.Timer(1.0, stop.set).start()
    started = time.monotonic()

    played = dialer.dial(NUMBER, sound(10.0), stop)
    settle()

    assert played is False
    assert time.monotonic() - started < 4
    assert modem.commands[-2:] == ["AT+CHUP", "AT+CPCMREG=0"]


# --- the modem is in trouble ---------------------------------------------------


def test_modem_stuck_at_8_khz_is_not_dialled(modem, dialer):
    modem.refuses_16khz = True

    with pytest.raises(CallError, match="16 kHz"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())
    settle()

    # Calling anyway would play the voice at half speed.
    assert not any(command.startswith("ATD") for command in modem.commands)
    assert "AT+CHUP" not in modem.commands


def test_modem_that_says_nothing_is_reported(modem, dialer):
    modem.mode = "silent"

    with pytest.raises(CallError, match="does not answer"):
        dialer.dial(NUMBER, sound(0.5), threading.Event())

    assert not any(command.startswith("ATD") for command in modem.commands)


def test_missing_ports_are_reported_without_touching_anything(modem, tmp_path):
    missing = str(tmp_path / "no-such-port")

    for dialer in (
        Dialer(missing, modem.audio_port),
        Dialer(modem.command_port, missing),
        Dialer("", ""),
    ):
        with pytest.raises(CallError, match="not connected"):
            dialer.check()
        with pytest.raises(CallError, match="not connected"):
            dialer.dial(NUMBER, sound(0.5), threading.Event())

    assert modem.commands == []


def test_connected_ports_pass_the_check(dialer):
    dialer.check()


def test_something_that_is_not_a_serial_port_is_reported(modem, tmp_path):
    plain_file = tmp_path / "plain-file"
    plain_file.touch()

    with pytest.raises(CallError, match="command port cannot be opened"):
        Dialer(str(plain_file), modem.audio_port).dial(NUMBER, sound(0.5), threading.Event())
    with pytest.raises(CallError, match="sound port cannot be opened"):
        Dialer(modem.command_port, str(plain_file)).dial(NUMBER, sound(0.5), threading.Event())
