import sys
import threading
import types

import pytest

from pipelette.modem import SIM_LOCKED, GammuModem, ModemBusy, ModemError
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


# --- with a stand-in for Gammu: failures its simulated phone cannot play --


def failing_gammu(monkeypatch, failure, security):
    """Put in place of Gammu a modem that fails to send.

    `failure` is the name of the Gammu error, `security` what the modem says
    when asked whether the SIM card waits for a code.
    """
    module = types.ModuleType("gammu")

    class GSMError(Exception):
        pass

    class StateMachine:
        closed = False

        def SetConfig(self, position, config):
            pass

        def Init(self):
            pass

        def Terminate(self):
            StateMachine.closed = True

        def SendSMS(self, part):
            raise type(failure, (GSMError,), {})("simulated")

        def GetSecurityStatus(self):
            if security == "cannot say":
                raise type("ERR_NOTSUPPORTED", (GSMError,), {})("simulated")
            return security

    module.GSMError = GSMError
    module.StateMachine = StateMachine
    module.EncodeSMS = lambda message: [{}]
    monkeypatch.setitem(sys.modules, "gammu", module)
    return StateMachine


def test_locked_sim_card_is_named_instead_of_the_error_it_causes(tmp_path, monkeypatch):
    # Seen on a real modem after a power cut: the SIM card waits for its PIN,
    # and Gammu only reports that it finds no message centre number.
    phone = failing_gammu(monkeypatch, "ERR_EMPTYSMSC", "PIN")
    modem = GammuModem(str(tmp_path))

    with pytest.raises(ModemError) as caught:
        modem.send_sms("+33639980000", "hello", False)

    assert str(caught.value) == SIM_LOCKED
    assert phone.closed is True
    assert modem._lock.acquire(timeout=1)
    modem._lock.release()


def test_same_error_with_an_unlocked_sim_card_keeps_its_own_message(tmp_path, monkeypatch):
    failing_gammu(monkeypatch, "ERR_EMPTYSMSC", None)

    with pytest.raises(ModemError, match="no message centre number"):
        GammuModem(str(tmp_path)).send_sms("+33639980000", "hello", False)


def test_modem_that_cannot_tell_the_sim_state_keeps_the_error(tmp_path, monkeypatch):
    failing_gammu(monkeypatch, "ERR_EMPTYSMSC", "cannot say")

    with pytest.raises(ModemError, match="no message centre number"):
        GammuModem(str(tmp_path)).send_sms("+33639980000", "hello", False)


def test_security_error_of_gammu_names_the_locked_sim_card(tmp_path, monkeypatch):
    failing_gammu(monkeypatch, "ERR_SECURITYERROR", None)

    with pytest.raises(ModemError) as caught:
        GammuModem(str(tmp_path)).send_sms("+33639980000", "hello", False)

    assert str(caught.value) == SIM_LOCKED


def test_unknown_error_is_reported_by_its_name(tmp_path, monkeypatch):
    failing_gammu(monkeypatch, "ERR_SOMETHINGELSE", None)

    with pytest.raises(ModemError, match=r"reported an error \(ERR_SOMETHINGELSE\)"):
        GammuModem(str(tmp_path)).send_sms("+33639980000", "hello", False)


# --- with Gammu and its simulated phone ----------------------------------


@pytest.fixture
def dummy(tmp_path):
    """A modem backed by Gammu's simulated phone, which lives in a folder."""
    pytest.importorskip("gammu")
    folder = tmp_path / "gammu-dummy"
    folder.mkdir()
    return GammuModem(str(folder), connection="none", model="dummy")


def test_gammu_can_be_asked_whether_the_sim_card_is_locked():
    # The question is only asked once something failed, which the simulated
    # phone cannot play: at least check that Gammu knows it under this name.
    gammu = pytest.importorskip("gammu")

    assert callable(getattr(gammu.StateMachine, "GetSecurityStatus", None))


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
