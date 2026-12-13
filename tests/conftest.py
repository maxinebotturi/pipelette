import pytest

from pipelette.modem import ModemStatus
from pipelette.settings import Settings

#: Numbers reserved for fiction by the French regulator: nobody owns them.
MINE = "+33639980000"
OTHER = "+33639980001"
STRANGER = "+33639980099"


class FakeModem:
    """Stands in for the modem: remembers what it was asked, fails on demand."""

    def __init__(self):
        self.sent = []
        self.fail_with = None

    def send_sms(self, number, text, unicode):
        if self.fail_with is not None:
            raise self.fail_with
        self.sent.append({"number": number, "text": text, "unicode": unicode})
        return 1

    def status(self):
        if self.fail_with is not None:
            raise self.fail_with
        return ModemStatus(
            manufacturer="SIMCOM",
            model="SIM7600G-H",
            operator="Fake Telecom",
            network_state="HomeNetwork",
            signal_percent=77,
        )


class FakeVoice:
    """Stands in for Piper: remembers the texts, returns a short sound."""

    def __init__(self):
        self.texts = []
        self.unavailable = None
        self.fail_with = None

    def check(self):
        if self.unavailable is not None:
            raise self.unavailable

    def synthesize(self, text):
        if self.fail_with is not None:
            raise self.fail_with
        self.texts.append(text)
        return b"sound of: " + text.encode("utf-8")


class FakePhone:
    """Stands in for the call side of the modem."""

    def __init__(self):
        self.dialled = []
        self.unavailable = None
        self.fail_with = None
        self.played_to_the_end = True

    def check(self):
        if self.unavailable is not None:
            raise self.unavailable

    def dial(self, number, sound, stop):
        self.dialled.append({"number": number, "sound": sound})
        if self.fail_with is not None:
            raise self.fail_with
        return self.played_to_the_end


@pytest.fixture
def clients_file(tmp_path):
    """Where the clients file of this test lives. It does not exist at first."""
    return tmp_path / "config" / "clients.toml"


@pytest.fixture
def journal_file(tmp_path):
    return tmp_path / "pipelette.log"


@pytest.fixture
def settings(clients_file, journal_file):
    return Settings(
        clients_file=clients_file,
        journal_file=journal_file,
        allowed_numbers=(MINE, OTHER),
        default_number=MINE,
    )


@pytest.fixture
def modem():
    return FakeModem()


@pytest.fixture
def voice():
    return FakeVoice()


@pytest.fixture
def phone():
    return FakePhone()


@pytest.fixture
def app(settings, modem, voice, phone):
    # Imported here so that the tests of plain modules run without FastAPI.
    from pipelette.app import create_app

    return create_app(settings, modem, voice, phone)


@pytest.fixture
def api(app):
    from fastapi.testclient import TestClient

    return TestClient(app)
