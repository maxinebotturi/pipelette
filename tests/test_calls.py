import threading
import time

import pytest

from conftest import FakePhone, FakeVoice
from pipelette.calls import (
    CALLING,
    COMPLETED,
    FAILED,
    NO_ANSWER,
    PREPARING,
    QUEUED,
    CallService,
    QueueFull,
    clean,
)
from pipelette.dialer import CallError, NoAnswer
from pipelette.journal import Journal
from pipelette.sms import MAX_PARTS, plan
from pipelette.voice import VoiceError

NUMBER = "+33639980000"
FINAL = (COMPLETED, NO_ANSWER, FAILED)


class Sms:
    """Stands in for the SMS side: keeps what was sent, fails on demand."""

    def __init__(self):
        self.sent = []
        self.fail = False

    def __call__(self, number, text):
        if self.fail:
            raise RuntimeError("no network")
        self.sent.append((number, text))


class Bench:
    """A call service wired to fakes, with helpers to watch it."""

    def __init__(self, journal_file, **options):
        self.voice = FakeVoice()
        self.phone = FakePhone()
        self.sms = Sms()
        self.journal_file = journal_file
        self.service = CallService(
            self.voice, self.phone, self.sms, Journal(journal_file), **options
        )

    def call(self, text="The backup is done.", client="nas"):
        return self.service.submit(client, NUMBER, text)

    def result(self, call, seconds=5.0):
        """Wait for the call to end and return its record."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            record = self.service.get(call.id)
            if record.status in FINAL:
                return record
            time.sleep(0.01)
        raise AssertionError(f"call still {self.service.get(call.id).status}")

    def journal(self):
        return self.journal_file.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def bench(journal_file):
    created = Bench(journal_file)
    yield created
    created.service.stop(2)


# --- a call that goes through --------------------------------------------------


def test_call_is_queued_then_made(bench):
    call = bench.call("The backup is done.")

    assert call.status == QUEUED
    assert call.finished is None
    done = bench.result(call)
    assert done.status == COMPLETED
    assert done.detail is None
    assert done.sms_fallback is None
    assert done.finished >= done.created
    assert bench.voice.texts == ["The backup is done."]
    assert bench.phone.dialled == [{"number": NUMBER, "sound": b"sound of: The backup is done."}]
    assert bench.sms.sent == []


def test_completed_call_leaves_a_journal_line_without_the_text(bench):
    bench.result(bench.call("Secret report"))

    (line,) = bench.journal()
    assert "call client=nas result=completed to=…00 chars=13" in line
    assert "Secret" not in line
    assert NUMBER not in line


def test_call_cut_before_the_end_still_counts_as_made(bench):
    bench.phone.played_to_the_end = False

    done = bench.result(bench.call())

    assert done.status == COMPLETED
    assert "before the end" in done.detail
    assert bench.sms.sent == []


def test_each_call_gets_its_own_unguessable_id(bench):
    ids = {bench.call().id for _ in range(5)}

    assert len(ids) == 5
    assert all(len(identifier) >= 12 for identifier in ids)


# --- a call that does not go through: the text goes by SMS ---------------------


def test_no_answer_sends_the_text_by_sms(bench):
    bench.phone.fail_with = NoAnswer("Nobody picked up within 30 seconds.")

    done = bench.result(bench.call("The backup is done."))

    assert done.status == NO_ANSWER
    assert done.detail == "Nobody picked up within 30 seconds."
    assert done.sms_fallback == "sent"
    assert bench.sms.sent == [(NUMBER, "The backup is done.")]
    assert 'result=no_answer to=…00 chars=19 reason="Nobody picked up' in bench.journal()[-1]
    assert bench.journal()[-1].endswith("sms=sent")


def test_modem_trouble_sends_the_text_by_sms(bench):
    bench.phone.fail_with = CallError("The modem refuses 16 kHz sound.")

    done = bench.result(bench.call())

    assert done.status == FAILED
    assert done.detail == "The modem refuses 16 kHz sound."
    assert done.sms_fallback == "sent"
    assert len(bench.sms.sent) == 1


def test_voice_trouble_sends_the_text_by_sms_without_dialling(bench):
    bench.voice.fail_with = VoiceError("The voice could not be made.")

    done = bench.result(bench.call())

    assert done.status == FAILED
    assert done.detail == "The voice could not be made."
    assert done.sms_fallback == "sent"
    assert bench.phone.dialled == []


def test_unexpected_error_is_contained_and_the_text_still_goes_by_sms(bench):
    bench.phone.fail_with = RuntimeError("bug")

    done = bench.result(bench.call())

    assert done.status == FAILED
    assert done.detail == "Unexpected error."
    assert "bug" not in done.detail
    assert done.sms_fallback == "sent"


def test_sms_that_fails_too_is_reported_and_the_service_goes_on(bench):
    bench.phone.fail_with = NoAnswer("Nobody picked up.")
    bench.sms.fail = True

    done = bench.result(bench.call())

    assert done.status == NO_ANSWER
    assert done.sms_fallback == "failed"
    assert bench.journal()[-1].endswith("sms=failed")

    bench.phone.fail_with = None
    assert bench.result(bench.call()).status == COMPLETED


def test_sms_fallback_can_be_turned_off(journal_file):
    bench = Bench(journal_file, sms_fallback=False)
    bench.phone.fail_with = NoAnswer("Nobody picked up.")

    done = bench.result(bench.call())

    assert done.status == NO_ANSWER
    assert done.sms_fallback is None
    assert bench.sms.sent == []
    assert "sms=" not in bench.journal()[-1]


def test_text_too_long_for_an_sms_is_shortened(bench):
    bench.phone.fail_with = NoAnswer("Nobody picked up.")
    text = "Le serveur s'est arrêté à trois heures. " * 9 + "Fin."

    bench.result(bench.call(text))

    ((_, sent),) = bench.sms.sent
    assert plan(text).parts > MAX_PARTS
    assert plan(sent).parts == MAX_PARTS
    assert sent.endswith("...")
    assert text.startswith(sent[:-3])


def test_text_that_fits_in_an_sms_is_sent_whole(bench):
    bench.phone.fail_with = NoAnswer("Nobody picked up.")
    text = "a" * 400

    bench.result(bench.call(text))

    assert bench.sms.sent == [(NUMBER, text)]


# --- one thing at a time -------------------------------------------------------


class SlowPhone(FakePhone):
    """A phone whose calls last until the test lets them end."""

    def __init__(self):
        super().__init__()
        self.in_call = threading.Event()
        self.hang_up = threading.Event()
        self.gate_was_held = []
        self.gate = None

    def dial(self, number, sound, stop):
        self.in_call.set()
        if self.gate is not None:
            self.gate_was_held.append(self.gate.locked())
        while not self.hang_up.is_set() and not stop.is_set():
            time.sleep(0.01)
        return super().dial(number, sound, stop) and not stop.is_set()


@pytest.fixture
def slow(journal_file):
    created = Bench(journal_file)
    created.phone = created.service.phone = SlowPhone()
    yield created
    created.phone.hang_up.set()
    created.service.stop(2)


def test_states_of_a_call_in_progress(slow):
    slow.voice.fail_with = None
    call = slow.call()

    assert slow.phone.in_call.wait(5)
    assert slow.service.get(call.id).status == CALLING

    slow.phone.hang_up.set()
    assert slow.result(call).status == COMPLETED


def test_call_is_preparing_while_the_voice_is_made(journal_file):
    bench = Bench(journal_file)
    making = threading.Event()
    made = threading.Event()

    def slow_voice(text):
        making.set()
        made.wait(5)
        return b"sound"

    bench.voice.synthesize = slow_voice
    call = bench.call()

    assert making.wait(5)
    assert bench.service.get(call.id).status == PREPARING
    assert bench.phone.dialled == []

    made.set()
    assert bench.result(call).status == COMPLETED
    bench.service.stop(2)


def test_calls_are_made_one_after_the_other_in_order(slow):
    calls = [slow.call(f"message {index}") for index in range(4)]

    assert slow.phone.in_call.wait(5)
    states = [slow.service.get(call.id).status for call in calls]
    assert states == [CALLING, QUEUED, QUEUED, QUEUED]

    slow.phone.hang_up.set()
    for call in calls:
        assert slow.result(call).status == COMPLETED
    assert slow.voice.texts == [f"message {index}" for index in range(4)]


def test_too_many_waiting_calls_are_refused(slow):
    first = slow.call()
    assert slow.phone.in_call.wait(5)
    waiting = [slow.call() for _ in range(5)]

    with pytest.raises(QueueFull):
        slow.call()

    slow.phone.hang_up.set()
    for call in [first, *waiting]:
        assert slow.result(call).status == COMPLETED
    # Room again once the queue has emptied.
    assert slow.result(slow.call()).status == COMPLETED


def test_modem_is_held_during_the_call_and_freed_for_the_sms(journal_file):
    gate = threading.Lock()
    bench = Bench(journal_file, gate=gate)
    bench.phone = bench.service.phone = SlowPhone()
    bench.phone.gate = gate
    bench.phone.hang_up.set()
    bench.phone.fail_with = NoAnswer("Nobody picked up.")
    held_during_sms = []

    def sms_like_the_real_modem(number, text):
        # The real modem takes the same lock to send: it must be free by then.
        held_during_sms.append(gate.locked())
        with gate:
            pass

    bench.service.send_sms = sms_like_the_real_modem

    done = bench.result(bench.call())

    assert done.sms_fallback == "sent"
    assert bench.phone.gate_was_held == [True]
    assert held_during_sms == [False]
    assert gate.locked() is False
    bench.service.stop(2)


# --- records -------------------------------------------------------------------


def test_unknown_call_is_not_found(bench):
    assert bench.service.get("no-such-call") is None


def test_records_given_out_are_copies(bench):
    call = bench.call()
    done = bench.result(call)

    done.status = "tampered"
    call.status = "tampered"

    assert bench.service.get(call.id).status == COMPLETED


def test_oldest_calls_are_forgotten(journal_file):
    bench = Bench(journal_file, remembered=3)

    calls = []
    for _ in range(5):
        call = bench.call()
        bench.result(call)
        calls.append(call)

    assert [bench.service.get(call.id) is not None for call in calls] == [
        False,
        False,
        True,
        True,
        True,
    ]
    bench.service.stop(2)


# --- stopping ------------------------------------------------------------------


def test_stopping_hangs_up_the_call_in_progress_without_sms(slow):
    call = slow.call()
    assert slow.phone.in_call.wait(5)

    started = time.monotonic()
    slow.service.stop(5)

    assert time.monotonic() - started < 2
    done = slow.service.get(call.id)
    assert done.status in (COMPLETED, FAILED)
    assert slow.sms.sent == []


def test_stopping_an_idle_service_is_quick(bench):
    bench.result(bench.call())
    started = time.monotonic()

    bench.service.stop(5)

    assert time.monotonic() - started < 2


def test_stopping_a_service_that_never_worked_does_nothing(journal_file):
    Bench(journal_file).service.stop(1)


# --- availability and text cleaning --------------------------------------------


def test_check_reports_what_prevents_calls(bench):
    bench.service.check()

    bench.voice.unavailable = VoiceError("The voice 'x' is not installed.")
    with pytest.raises(VoiceError, match="not installed"):
        bench.service.check()

    bench.voice.unavailable = None
    bench.phone.unavailable = CallError("The modem ports for calls are not connected.")
    with pytest.raises(CallError, match="not connected"):
        bench.service.check()


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("  hello   world  ", "hello world"),
        ("line one\r\nline two", "line one line two"),
        ("two\r\nATD112;\x00  end", "two ATD112; end"),
        ("tab\there", "tab here"),
        ("accents stay: été, ça, 👍", "accents stay: été, ça, 👍"),
        (" \n\t ", ""),
        ("", ""),
    ],
)
def test_clean(text, cleaned):
    assert clean(text) == cleaned
