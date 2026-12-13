import time

from fastapi.testclient import TestClient

from pipelette.app import create_app
from pipelette.clients import add_client
from pipelette.dialer import CallError, NoAnswer
from pipelette.settings import Settings
from pipelette.voice import VoiceError

# The same fictional numbers as in conftest.py.
MINE = "+33639980000"
OTHER = "+33639980001"
STRANGER = "+33639980099"

FINAL = ("completed", "no_answer", "failed")


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def caller(clients_file, name="ad-server", **limits):
    return bearer(add_client(clients_file, name, ["calls"], **limits))


def result(api, call_id, headers, seconds=5.0):
    """Wait for the call to end and return its last state."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        state = api.get(f"/calls/{call_id}", headers=headers).json()
        if state["status"] in FINAL:
            return state
        time.sleep(0.01)
    raise AssertionError(f"call still {state['status']}")


def journal(journal_file):
    return journal_file.read_text(encoding="utf-8").splitlines()


# --- asking for a call ---------------------------------------------------------


def test_call_is_accepted_at_once_then_made(api, voice, phone, clients_file):
    headers = caller(clients_file)

    response = api.post("/calls", json={"text": "The certificate was renewed."}, headers=headers)

    assert response.status_code == 202
    accepted = response.json()
    assert accepted["status"] in ("queued", "preparing", "calling", "completed")
    assert accepted["to"] == "…00"
    assert accepted["created"]

    done = result(api, accepted["id"], headers)
    assert done == {
        "id": accepted["id"],
        "status": "completed",
        "to": "…00",
        "detail": None,
        "sms_fallback": None,
        "created": accepted["created"],
        "finished": done["finished"],
    }
    assert done["finished"] >= done["created"]
    assert voice.texts == ["The certificate was renewed."]
    assert phone.dialled[0]["number"] == MINE


def test_call_goes_to_another_allowed_number(api, phone, clients_file):
    headers = caller(clients_file)

    accepted = api.post(
        "/calls", json={"text": "Hello", "to": "+33 6 39 98 00 01"}, headers=headers
    ).json()

    assert accepted["to"] == "…01"
    result(api, accepted["id"], headers)
    assert phone.dialled[0]["number"] == OTHER


def test_line_breaks_and_control_characters_are_not_spoken(api, voice, clients_file):
    headers = caller(clients_file)

    accepted = api.post(
        "/calls", json={"text": "  line one\r\nATD112;\x00  line two  "}, headers=headers
    ).json()
    result(api, accepted["id"], headers)

    assert voice.texts == ["line one ATD112; line two"]


def test_answers_never_show_the_full_number(api, clients_file):
    headers = caller(clients_file)

    response = api.post("/calls", json={"text": "Hello"}, headers=headers)
    state = api.get(f"/calls/{response.json()['id']}", headers=headers)

    for answer in (response, state):
        assert MINE not in answer.text
        assert MINE[1:] not in answer.text


def test_completed_call_is_journalled_without_its_text(api, clients_file, journal_file):
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "Secret report"}, headers=headers).json()
    result(api, accepted["id"], headers)

    (line,) = journal(journal_file)
    assert "call client=ad-server result=completed to=…00 chars=13" in line
    assert "Secret" not in line


# --- the call does not go through ---------------------------------------------


def test_unanswered_call_sends_the_text_by_sms(api, modem, phone, clients_file, journal_file):
    phone.fail_with = NoAnswer("Nobody picked up within 30 seconds.")
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "Serveur tombé à 3 h"}, headers=headers).json()
    done = result(api, accepted["id"], headers)

    assert done["status"] == "no_answer"
    assert done["detail"] == "Nobody picked up within 30 seconds."
    assert done["sms_fallback"] == "sent"
    assert modem.sent == [{"number": MINE, "text": "Serveur tombé à 3 h", "unicode": False}]
    assert journal(journal_file)[-1].endswith("sms=sent")


def test_sms_sent_instead_uses_unicode_when_the_text_needs_it(api, modem, phone, clients_file):
    phone.fail_with = NoAnswer("Nobody picked up.")
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "Arrêt du serveur"}, headers=headers).json()
    result(api, accepted["id"], headers)

    assert modem.sent == [{"number": MINE, "text": "Arrêt du serveur", "unicode": True}]


def test_failed_call_with_a_failing_sms_is_reported(api, modem, phone, clients_file):
    phone.fail_with = CallError("The modem refuses 16 kHz sound.")
    modem.fail_with = RuntimeError("no network")
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "Hello"}, headers=headers).json()
    done = result(api, accepted["id"], headers)

    assert done["status"] == "failed"
    assert done["detail"] == "The modem refuses 16 kHz sound."
    assert done["sms_fallback"] == "failed"


def test_sms_fallback_can_be_turned_off(clients_file, modem, voice, phone):
    settings = Settings(
        clients_file=clients_file,
        journal_file=None,
        allowed_numbers=(MINE,),
        default_number=MINE,
        call_sms_fallback=False,
    )
    api = TestClient(create_app(settings, modem, voice, phone))
    phone.fail_with = NoAnswer("Nobody picked up.")
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "Hello"}, headers=headers).json()
    done = result(api, accepted["id"], headers)

    assert done["status"] == "no_answer"
    assert done["sms_fallback"] is None
    assert modem.sent == []


# --- who may call ---------------------------------------------------------------


def test_calls_need_a_token(api, phone):
    assert api.post("/calls", json={"text": "Hello"}).status_code == 401
    assert api.get("/calls/anything").status_code == 401
    assert phone.dialled == []


def test_calls_need_the_calls_scope(api, phone, voice, clients_file):
    texter = bearer(add_client(clients_file, "backup-nas", ["sms:send", "sms:read"]))

    assert api.post("/calls", json={"text": "Hello"}, headers=texter).status_code == 403
    assert api.get("/calls/anything", headers=texter).status_code == 403
    assert voice.texts == []
    assert phone.dialled == []


def test_a_client_only_sees_its_own_calls(api, clients_file):
    mine = caller(clients_file, "one")
    theirs = caller(clients_file, "two")
    call_id = api.post("/calls", json={"text": "Hello"}, headers=mine).json()["id"]

    assert api.get(f"/calls/{call_id}", headers=mine).status_code == 200
    assert api.get(f"/calls/{call_id}", headers=theirs).status_code == 404


def test_unknown_call_is_not_found(api, clients_file):
    response = api.get("/calls/no-such-call", headers=caller(clients_file))

    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown call."}


# --- what is refused ------------------------------------------------------------


def test_number_outside_the_allowed_list_is_refused(api, voice, phone, clients_file, journal_file):
    response = api.post(
        "/calls", json={"text": "Hello", "to": STRANGER}, headers=caller(clients_file)
    )

    assert response.status_code == 403
    assert voice.texts == []
    assert phone.dialled == []
    assert 'call client=ad-server result=refused to=…99 reason="not allowed"' in (
        journal(journal_file)[-1]
    )


def test_malformed_number_is_refused(api, phone, clients_file):
    headers = caller(clients_file)

    for number in ["0639980000", "112", "+33", "my phone", "+33639980000;ATD112"]:
        response = api.post("/calls", json={"text": "Hello", "to": number}, headers=headers)
        assert response.status_code == 422, number
    assert phone.dialled == []


def test_empty_text_is_refused(api, voice, clients_file):
    headers = caller(clients_file)

    for text in ["", "   ", "\r\n\t", "\x00\x01"]:
        assert api.post("/calls", json={"text": text}, headers=headers).status_code == 422
    assert api.post("/calls", json={}, headers=headers).status_code == 422
    assert voice.texts == []


def test_longest_text_is_accepted_and_one_more_character_is_refused(api, voice, clients_file):
    headers = caller(clients_file)

    accepted = api.post("/calls", json={"text": "a" * 400}, headers=headers)
    too_long = api.post("/calls", json={"text": "a" * 401}, headers=headers)

    assert accepted.status_code == 202
    assert too_long.status_code == 422
    assert "401 characters" in too_long.json()["detail"]
    result(api, accepted.json()["id"], headers)
    assert voice.texts == ["a" * 400]


# --- calls cannot be made at all --------------------------------------------------


def test_missing_voice_is_told_at_once(api, voice, phone, clients_file):
    voice.unavailable = VoiceError("The voice 'fr_FR-siwis-medium' is not installed.")

    response = api.post("/calls", json={"text": "Hello"}, headers=caller(clients_file))

    assert response.status_code == 503
    assert response.json() == {"detail": "The voice 'fr_FR-siwis-medium' is not installed."}
    assert phone.dialled == []


def test_unplugged_modem_is_told_at_once(api, voice, phone, clients_file):
    phone.unavailable = CallError("The modem ports for calls are not connected.")

    response = api.post("/calls", json={"text": "Hello"}, headers=caller(clients_file))

    assert response.status_code == 503
    assert "not connected" in response.json()["detail"]
    assert voice.texts == []


def test_unavailable_calls_do_not_use_up_the_limit(api, voice, clients_file):
    headers = caller(clients_file, calls_per_hour=1)
    voice.unavailable = VoiceError("The voice is not installed.")
    for _ in range(3):
        assert api.post("/calls", json={"text": "Hello"}, headers=headers).status_code == 503

    voice.unavailable = None

    assert api.post("/calls", json={"text": "Hello"}, headers=headers).status_code == 202


def test_service_without_voice_or_modem_answers_503(clients_file, tmp_path):
    settings = Settings(
        clients_file=clients_file,
        journal_file=None,
        allowed_numbers=(MINE,),
        default_number=MINE,
        voices_dir=tmp_path / "no-voices",
        call_command_device=str(tmp_path / "no-port"),
        call_audio_device=str(tmp_path / "no-port"),
    )
    api = TestClient(create_app(settings))

    response = api.post("/calls", json={"text": "Hello"}, headers=caller(clients_file))

    assert response.status_code == 503
    assert response.json() == {"detail": "The voice 'fr_FR-siwis-medium' is not installed."}
    assert api.get("/health").status_code == 200


# --- hourly limit and queue ---------------------------------------------------------


def test_hourly_limit_of_the_client_stops_a_loop(api, phone, clients_file, journal_file):
    headers = caller(clients_file, calls_per_hour=2)

    responses = [api.post("/calls", json={"text": "x"}, headers=headers) for _ in range(4)]

    assert [response.status_code for response in responses] == [202, 202, 429, 429]
    assert 3590 <= int(responses[-1].headers["retry-after"]) <= 3600
    for response in responses[:2]:
        result(api, response.json()["id"], headers)
    assert len(phone.dialled) == 2
    refusals = [line for line in journal(journal_file) if "result=refused" in line]
    assert len(refusals) == 2
    assert 'reason="hourly limit"' in refusals[0]


def test_default_limit_is_five_calls_an_hour(api, clients_file):
    headers = caller(clients_file)

    codes = [api.post("/calls", json={"text": "x"}, headers=headers).status_code for _ in range(6)]

    assert codes == [202] * 5 + [429]


def test_calls_and_sms_are_counted_apart(api, clients_file):
    headers = bearer(
        add_client(clients_file, "both", ["sms:send", "calls"], sms_per_hour=1, calls_per_hour=1)
    )

    assert api.post("/calls", json={"text": "x"}, headers=headers).status_code == 202
    assert api.post("/sms", json={"text": "x"}, headers=headers).status_code == 200
    assert api.post("/calls", json={"text": "x"}, headers=headers).status_code == 429
    assert api.post("/sms", json={"text": "x"}, headers=headers).status_code == 429


# --- documentation ------------------------------------------------------------------


def test_calls_are_documented(api):
    paths = api.get("/openapi.json").json()["paths"]

    assert "post" in paths["/calls"]
    assert "get" in paths["/calls/{call_id}"]
    assert paths["/calls"]["post"]["security"]
    assert "202" in paths["/calls"]["post"]["responses"]
