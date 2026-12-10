from fastapi.testclient import TestClient

from pipelette.app import create_app
from pipelette.clients import add_client
from pipelette.modem import ModemBusy, ModemError
from pipelette.settings import Settings

# The same fictional numbers as in conftest.py.
MINE = "+33639980000"
OTHER = "+33639980001"
STRANGER = "+33639980099"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def sender(clients_file, name="backup-nas", **limits):
    return bearer(add_client(clients_file, name, ["sms:send"], **limits))


def journal(journal_file):
    return journal_file.read_text(encoding="utf-8").splitlines()


# --- sending ---------------------------------------------------------------


def test_sms_goes_to_the_default_number(api, modem, clients_file):
    response = api.post("/sms", json={"text": "Backup done."}, headers=sender(clients_file))

    assert response.status_code == 200
    assert response.json() == {"status": "sent", "to": "…00", "parts": 1}
    assert modem.sent == [{"number": MINE, "text": "Backup done.", "unicode": False}]


def test_sms_goes_to_another_allowed_number(api, modem, clients_file):
    response = api.post(
        "/sms", json={"text": "Hello", "to": "+33 6 39 98 00 01"}, headers=sender(clients_file)
    )

    assert response.status_code == 200
    assert response.json()["to"] == "…01"
    assert modem.sent[0]["number"] == OTHER


def test_text_outside_the_basic_alphabet_is_sent_as_unicode(api, modem, clients_file):
    api.post("/sms", json={"text": "Terminé, tout est prêt 👍"}, headers=sender(clients_file))

    assert modem.sent[0]["unicode"] is True
    assert modem.sent[0]["text"] == "Terminé, tout est prêt 👍"


def test_answer_never_shows_the_full_number(api, clients_file):
    response = api.post("/sms", json={"text": "Hello"}, headers=sender(clients_file))

    assert MINE not in response.text
    assert MINE[1:] not in response.text


# --- who may send ------------------------------------------------------------


def test_sms_needs_a_token(api, modem):
    assert api.post("/sms", json={"text": "Hello"}).status_code == 401
    assert modem.sent == []


def test_sms_needs_the_send_scope(api, modem, clients_file):
    reader = bearer(add_client(clients_file, "reader", ["sms:read", "calls"]))

    response = api.post("/sms", json={"text": "Hello"}, headers=reader)

    assert response.status_code == 403
    assert modem.sent == []


# --- what is refused ---------------------------------------------------------


def test_number_outside_the_allowed_list_is_refused(api, modem, clients_file, journal_file):
    response = api.post(
        "/sms", json={"text": "Hello", "to": STRANGER}, headers=sender(clients_file)
    )

    assert response.status_code == 403
    assert modem.sent == []
    assert 'result=refused to=…99 reason="not allowed"' in journal(journal_file)[-1]


def test_malformed_number_is_refused(api, modem, clients_file):
    headers = sender(clients_file)

    for number in ["0639980000", "+33", "my phone", ""]:
        response = api.post("/sms", json={"text": "Hello", "to": number}, headers=headers)
        assert response.status_code == 422, number
    assert modem.sent == []


def test_empty_text_is_refused(api, modem, clients_file):
    headers = sender(clients_file)

    for text in ["", "   ", "\n"]:
        assert api.post("/sms", json={"text": text}, headers=headers).status_code == 422
    assert api.post("/sms", json={}, headers=headers).status_code == 422
    assert modem.sent == []


def test_longest_text_is_accepted_and_one_more_character_is_refused(api, modem, clients_file):
    headers = sender(clients_file, sms_per_hour=10)

    assert api.post("/sms", json={"text": "a" * 612}, headers=headers).status_code == 200
    assert api.post("/sms", json={"text": "ê" * 268}, headers=headers).status_code == 200

    too_long = api.post("/sms", json={"text": "a" * 613}, headers=headers)
    assert too_long.status_code == 422
    assert "5 SMS" in too_long.json()["detail"]
    assert api.post("/sms", json={"text": "ê" * 269}, headers=headers).status_code == 422
    assert len(modem.sent) == 2


def test_no_default_number_and_no_recipient_is_refused(clients_file, modem):
    settings = Settings(clients_file=clients_file, journal_file=None, allowed_numbers=())
    api = TestClient(create_app(settings, modem))

    response = api.post("/sms", json={"text": "Hello"}, headers=sender(clients_file))

    assert response.status_code == 422
    assert modem.sent == []


def test_nothing_is_allowed_when_the_list_is_empty(clients_file, modem):
    settings = Settings(clients_file=clients_file, journal_file=None, allowed_numbers=())
    api = TestClient(create_app(settings, modem))

    response = api.post("/sms", json={"text": "Hello", "to": MINE}, headers=sender(clients_file))

    assert response.status_code == 403
    assert modem.sent == []


# --- hourly limit ------------------------------------------------------------


def test_hourly_limit_of_the_client_stops_a_loop(api, modem, clients_file, journal_file):
    headers = sender(clients_file, sms_per_hour=3)

    codes = [api.post("/sms", json={"text": "x"}, headers=headers).status_code for _ in range(6)]

    assert codes == [200, 200, 200, 429, 429, 429]
    assert len(modem.sent) == 3
    assert 'result=refused to=…00 reason="hourly limit"' in journal(journal_file)[-1]


def test_refusal_says_when_to_come_back(api, clients_file):
    headers = sender(clients_file, sms_per_hour=1)
    api.post("/sms", json={"text": "x"}, headers=headers)

    response = api.post("/sms", json={"text": "x"}, headers=headers)

    assert response.status_code == 429
    assert 3590 <= int(response.headers["retry-after"]) <= 3600


def test_default_limit_comes_from_the_settings(clients_file, modem):
    settings = Settings(
        clients_file=clients_file,
        journal_file=None,
        allowed_numbers=(MINE,),
        default_number=MINE,
        sms_per_hour=2,
    )
    api = TestClient(create_app(settings, modem))
    headers = sender(clients_file)

    codes = [api.post("/sms", json={"text": "x"}, headers=headers).status_code for _ in range(3)]

    assert codes == [200, 200, 429]


def test_each_client_has_its_own_count(api, clients_file):
    first = sender(clients_file, "one", sms_per_hour=1)
    second = sender(clients_file, "two", sms_per_hour=1)

    assert api.post("/sms", json={"text": "x"}, headers=first).status_code == 200
    assert api.post("/sms", json={"text": "x"}, headers=first).status_code == 429
    assert api.post("/sms", json={"text": "x"}, headers=second).status_code == 200


def test_refused_requests_do_not_use_up_the_limit(api, modem, clients_file):
    headers = sender(clients_file, sms_per_hour=1)

    assert api.post("/sms", json={"text": ""}, headers=headers).status_code == 422
    assert api.post("/sms", json={"text": "x", "to": STRANGER}, headers=headers).status_code == 403

    assert api.post("/sms", json={"text": "x"}, headers=headers).status_code == 200


# --- modem trouble -----------------------------------------------------------


def test_modem_failure_is_told_to_the_caller(api, modem, clients_file, journal_file):
    modem.fail_with = ModemError("The modem does not answer.")

    response = api.post("/sms", json={"text": "Hello"}, headers=sender(clients_file))

    assert response.status_code == 503
    assert response.json() == {"detail": "The modem does not answer."}
    line = journal(journal_file)[-1]
    assert "result=failed" in line
    assert 'reason="The modem does not answer."' in line


def test_busy_modem_is_told_to_the_caller(api, modem, clients_file):
    modem.fail_with = ModemBusy("The modem is busy. Try again in a moment.")

    response = api.post("/sms", json={"text": "Hello"}, headers=sender(clients_file))

    assert response.status_code == 503
    assert "busy" in response.json()["detail"]


def test_failed_attempts_count_toward_the_limit(api, modem, clients_file):
    headers = sender(clients_file, sms_per_hour=2)
    modem.fail_with = ModemError("The modem does not answer.")

    codes = [api.post("/sms", json={"text": "x"}, headers=headers).status_code for _ in range(4)]

    # A script hammering a broken modem is stopped like any other loop.
    assert codes == [503, 503, 429, 429]


def test_service_without_modem_answers_503(clients_file, tmp_path):
    settings = Settings(
        clients_file=clients_file,
        journal_file=None,
        allowed_numbers=(MINE,),
        default_number=MINE,
        sms_device=str(tmp_path / "no-modem"),
    )
    api = TestClient(create_app(settings))
    headers = sender(clients_file)

    assert api.post("/sms", json={"text": "Hello"}, headers=headers).status_code == 503
    assert api.get("/modem", headers=headers).status_code == 503
    assert api.get("/health").status_code == 200


# --- the journal -------------------------------------------------------------


def test_sent_sms_leaves_a_line_without_the_text_or_the_number(api, clients_file, journal_file):
    api.post("/sms", json={"text": "Secret backup report"}, headers=sender(clients_file))

    (line,) = journal(journal_file)
    assert "sms client=backup-nas result=sent to=…00 chars=20 parts=1" in line
    assert "Secret" not in line
    assert MINE not in line


# --- modem state -------------------------------------------------------------


def test_modem_state_needs_a_token(api):
    assert api.get("/modem").status_code == 401


def test_modem_state_is_given_to_any_client(api, clients_file):
    reader = bearer(add_client(clients_file, "reader", ["sms:read"]))

    response = api.get("/modem", headers=reader)

    assert response.status_code == 200
    assert response.json() == {
        "manufacturer": "SIMCOM",
        "model": "SIM7600G-H",
        "operator": "Fake Telecom",
        "network_state": "HomeNetwork",
        "signal_percent": 77,
    }


def test_modem_state_reports_a_modem_that_does_not_answer(api, modem, clients_file):
    modem.fail_with = ModemError("The modem does not answer.")

    response = api.get("/modem", headers=sender(clients_file))

    assert response.status_code == 503
    assert response.json() == {"detail": "The modem does not answer."}
