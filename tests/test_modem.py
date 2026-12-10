import threading

import pytest

from pipelette.modem import GammuModem, ModemBusy, ModemError
from pipelette.sms import MAX_PARTS, plan

# --- without Gammu --------------------------------------------------------


def test_missing_port_is_reported_as_not_connected(tmp_path):
    modem = GammuModem(str(tmp_path / "no-such-port"))

    with pytest.raises(ModemError, match="not connected"):
        modem.status()
    with pytest.raises(ModemError, match="not connected"):
        modem.send_sms("+33639980000", "hello", False)


def test_empty_port_setting_is_reported_as_not_connected():
    with pytest.raises(ModemError, match="not connected"):
        GammuModem("").status()


def test_modem_already_in_use_gives_up_after_the_wait(tmp_path):
    modem = GammuModem(str(tmp_path), wait=0.05)
    release = threading.Event()
    holding = threading.Event()

    def hold():
        with modem._lock:
            holding.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(5)
        with pytest.raises(ModemBusy, match="busy"):
            modem.status()
    finally:
        release.set()
        thread.join()


# --- with Gammu and its simulated phone ----------------------------------


@pytest.fixture
def dummy(tmp_path):
    """A modem backed by Gammu's simulated phone, which lives in a folder."""
    pytest.importorskip("gammu")
    folder = tmp_path / "gammu-dummy"
    folder.mkdir()
    return GammuModem(str(folder), connection="none", model="dummy")


def test_simulated_phone_reports_its_state(dummy):
    state = dummy.status()

    assert isinstance(state.manufacturer, str)
    assert isinstance(state.model, str)
    assert isinstance(state.operator, str)
    assert isinstance(state.network_state, str)
    assert isinstance(state.signal_percent, int)


def test_simulated_phone_sends_a_short_text(dummy):
    assert dummy.send_sms("+33639980000", "Backup done.", False) == 1


def test_simulated_phone_sends_a_unicode_text(dummy):
    assert dummy.send_sms("+33639980000", "Sauvegarde terminée, tout est prêt 👍", True) == 1


def test_simulated_phone_sends_a_long_text_in_parts(dummy):
    text = "a" * 400

    assert dummy.send_sms("+33639980000", text, False) == plan(text).parts == 3


def test_too_long_text_is_refused_before_anything_is_sent(dummy):
    with pytest.raises(ModemError, match=f"more than {MAX_PARTS}"):
        dummy.send_sms("+33639980000", "a" * 1000, False)


def test_modem_is_free_again_after_an_operation(dummy):
    dummy.status()
    dummy.send_sms("+33639980000", "one", False)

    assert dummy._lock.acquire(timeout=1)
    dummy._lock.release()


@pytest.mark.parametrize(
    "text",
    [
        "Backup done.",
        "a" * 160,
        "a" * 161,
        "a" * 306,
        "a" * 307,
        "a" * 612,
        "ê" * 70,
        "ê" * 71,
        "ê" * 268,
        "Prix : 12 € [TTC] {ok}",
        "é" * 153 + "€" * 4,
        "Sauvegarde terminée 👍" * 5,
    ],
)
def test_our_part_count_matches_gammu(text):
    gammu = pytest.importorskip("gammu")
    how = plan(text)

    encoded = gammu.EncodeSMS(
        {
            "Class": -1,
            "Unicode": how.unicode,
            "Entries": [{"ID": "ConcatenatedTextLong", "Buffer": text}],
        }
    )

    assert len(encoded) == how.parts
