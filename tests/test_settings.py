from pathlib import Path

import pytest

from pipelette.settings import ConfigError, Settings


def test_defaults_when_nothing_is_set():
    settings = Settings.from_env({})

    assert settings.allowed_numbers == ()
    assert settings.default_number is None
    assert settings.clients_file == Path("/config/clients.toml")
    assert settings.docs is True
    assert settings.sms_per_hour == 20
    assert settings.calls_per_hour == 5


def test_allowed_numbers_are_split_cleaned_and_deduplicated():
    settings = Settings.from_env(
        {"PIPELETTE_ALLOWED_NUMBERS": " +33612345678, +33 7 11 22 33 44 ,+33612345678,"}
    )

    assert settings.allowed_numbers == ("+33612345678", "+33711223344")


def test_default_number_is_the_first_allowed_one():
    settings = Settings.from_env({"PIPELETTE_ALLOWED_NUMBERS": "+33612345678,+33711223344"})

    assert settings.default_number == "+33612345678"


def test_default_number_can_be_chosen():
    settings = Settings.from_env(
        {
            "PIPELETTE_ALLOWED_NUMBERS": "+33612345678,+33711223344",
            "PIPELETTE_DEFAULT_NUMBER": "+33 7 11 22 33 44",
        }
    )

    assert settings.default_number == "+33711223344"


def test_default_number_must_be_allowed():
    with pytest.raises(ConfigError, match="PIPELETTE_DEFAULT_NUMBER must be one of"):
        Settings.from_env(
            {
                "PIPELETTE_ALLOWED_NUMBERS": "+33612345678",
                "PIPELETTE_DEFAULT_NUMBER": "+33711223344",
            }
        )


def test_default_number_without_allowed_numbers_is_refused():
    with pytest.raises(ConfigError):
        Settings.from_env({"PIPELETTE_DEFAULT_NUMBER": "+33612345678"})


@pytest.mark.parametrize(
    "number",
    ["0612345678", "+0612345678", "447123456789", "+44", "+44712345678901234", "+44abc45678"],
)
def test_numbers_must_be_international(number):
    with pytest.raises(ConfigError, match="PIPELETTE_ALLOWED_NUMBERS") as caught:
        Settings.from_env({"PIPELETTE_ALLOWED_NUMBERS": number})

    # A phone number, even mistyped, stays out of error messages and logs.
    assert number not in str(caught.value)


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "no", "off"])
def test_docs_can_be_turned_off(value):
    assert Settings.from_env({"PIPELETTE_DOCS": value}).docs is False


@pytest.mark.parametrize("value", ["true", "1", "Yes", "on"])
def test_docs_can_be_turned_on(value):
    assert Settings.from_env({"PIPELETTE_DOCS": value}).docs is True


def test_docs_refuses_anything_else():
    with pytest.raises(ConfigError, match="PIPELETTE_DOCS"):
        Settings.from_env({"PIPELETTE_DOCS": "maybe"})


def test_limits_and_clients_file_are_read():
    settings = Settings.from_env(
        {
            "PIPELETTE_SMS_PER_HOUR": "50",
            "PIPELETTE_CALLS_PER_HOUR": "0",
            "PIPELETTE_CLIENTS_FILE": "/somewhere/clients.toml",
        }
    )

    assert settings.sms_per_hour == 50
    assert settings.calls_per_hour == 0
    assert settings.clients_file == Path("/somewhere/clients.toml")


@pytest.mark.parametrize("value", ["-1", "1.5", "ten", "²"])
def test_limits_must_be_whole_numbers(value):
    with pytest.raises(ConfigError, match="PIPELETTE_SMS_PER_HOUR"):
        Settings.from_env({"PIPELETTE_SMS_PER_HOUR": value})


def test_empty_values_fall_back_to_defaults():
    settings = Settings.from_env(
        {
            "PIPELETTE_ALLOWED_NUMBERS": "",
            "PIPELETTE_DEFAULT_NUMBER": " ",
            "PIPELETTE_DOCS": "",
            "PIPELETTE_SMS_PER_HOUR": "",
            "PIPELETTE_CLIENTS_FILE": "",
        }
    )

    assert settings == Settings()


def test_modem_and_journal_defaults():
    settings = Settings.from_env({})

    assert settings.sms_device == "/dev/modem-sms"
    assert settings.sms_connection == "at"
    assert settings.sms_model == ""
    assert settings.journal_file == Path("/logs/pipelette.log")


def test_modem_and_journal_can_be_set():
    settings = Settings.from_env(
        {
            "PIPELETTE_SMS_DEVICE": "/dev/ttyUSB7",
            "PIPELETTE_SMS_CONNECTION": "at115200",
            "PIPELETTE_SMS_MODEL": "dummy",
            "PIPELETTE_JOURNAL_FILE": "/somewhere/journal.log",
        }
    )

    assert settings.sms_device == "/dev/ttyUSB7"
    assert settings.sms_connection == "at115200"
    assert settings.sms_model == "dummy"
    assert settings.journal_file == Path("/somewhere/journal.log")


@pytest.mark.parametrize("value", ["none", "None", "off", "false"])
def test_journal_file_can_be_turned_off(value):
    assert Settings.from_env({"PIPELETTE_JOURNAL_FILE": value}).journal_file is None


def test_call_defaults():
    settings = Settings.from_env({})

    assert settings.call_command_device == "/dev/modem-at"
    assert settings.call_audio_device == "/dev/modem-audio"
    assert settings.voice == "fr_FR-siwis-medium"
    assert settings.voices_dir == Path("/voices")
    assert settings.call_repeat == 2
    assert settings.call_volume == 45
    # Short on purpose: longer, a voicemail picks up first and no SMS is sent.
    assert settings.call_ring_seconds == 15
    assert settings.call_sms_fallback is True


def test_call_settings_can_be_set():
    settings = Settings.from_env(
        {
            "PIPELETTE_CALL_COMMAND_DEVICE": "/dev/ttyUSB3",
            "PIPELETTE_CALL_AUDIO_DEVICE": "/dev/ttyUSB4",
            "PIPELETTE_VOICE": "en_US-lessac-medium",
            "PIPELETTE_VOICES_DIR": "/somewhere/voices",
            "PIPELETTE_CALL_REPEAT": "1",
            "PIPELETTE_CALL_VOLUME": "80",
            "PIPELETTE_CALL_RING_SECONDS": "45",
            "PIPELETTE_CALL_SMS_FALLBACK": "false",
        }
    )

    assert settings.call_command_device == "/dev/ttyUSB3"
    assert settings.call_audio_device == "/dev/ttyUSB4"
    assert settings.voice == "en_US-lessac-medium"
    assert settings.voices_dir == Path("/somewhere/voices")
    assert settings.call_repeat == 1
    assert settings.call_volume == 80
    assert settings.call_ring_seconds == 45
    assert settings.call_sms_fallback is False


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PIPELETTE_CALL_REPEAT", "0"),
        ("PIPELETTE_CALL_REPEAT", "6"),
        ("PIPELETTE_CALL_VOLUME", "0"),
        ("PIPELETTE_CALL_VOLUME", "101"),
        ("PIPELETTE_CALL_RING_SECONDS", "4"),
        ("PIPELETTE_CALL_RING_SECONDS", "121"),
        ("PIPELETTE_CALL_RING_SECONDS", "soon"),
    ],
)
def test_call_settings_out_of_range_are_refused(variable, value):
    with pytest.raises(ConfigError, match=variable):
        Settings.from_env({variable: value})


@pytest.mark.parametrize(
    "value", ["../../etc/passwd", "/voices/x", "voice name", "-m", "voix;rm", "a" * 65]
)
def test_voice_must_be_a_plain_name(value):
    with pytest.raises(ConfigError, match="PIPELETTE_VOICE"):
        Settings.from_env({"PIPELETTE_VOICE": value})
