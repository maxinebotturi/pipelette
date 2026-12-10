import re

import pytest

from pipelette import __version__
from pipelette.cli import main
from pipelette.clients import ClientStore, hash_token, load_clients

TOKEN = re.compile(r"pip_[A-Za-z0-9_-]+")


def run(clients_file, *arguments):
    return main(["--file", str(clients_file), *arguments])


def created_token(capsys):
    """The token printed by the last `token new`."""
    tokens = set(TOKEN.findall(capsys.readouterr().out))
    assert len(tokens) == 1
    return tokens.pop()


def test_new_prints_a_working_token(clients_file, capsys):
    assert run(clients_file, "token", "new", "backup-nas", "--scope", "sms:send") == 0

    token = created_token(capsys)
    client = ClientStore(clients_file).authenticate(token)
    assert client.name == "backup-nas"
    assert client.scopes == ("sms:send",)


def test_new_never_writes_the_token_to_the_file(clients_file, capsys):
    run(clients_file, "token", "new", "backup-nas", "--scope", "sms:send")

    token = created_token(capsys)
    text = clients_file.read_text(encoding="utf-8")
    assert token not in text
    assert hash_token(token) in text


def test_new_accepts_several_scopes_and_limits(clients_file, capsys):
    code = run(
        clients_file,
        "token", "new", "ad-server",
        "--scope", "sms:send", "--scope", "calls",
        "--sms-per-hour", "3", "--calls-per-hour", "1",
    )

    assert code == 0
    client = load_clients(clients_file)["ad-server"]
    assert client.scopes == ("sms:send", "calls")
    assert client.sms_per_hour == 3
    assert client.calls_per_hour == 1


def test_new_without_scope_fails_and_writes_nothing(clients_file, capsys):
    assert run(clients_file, "token", "new", "backup-nas") == 1

    captured = capsys.readouterr()
    assert "at least one scope" in captured.err
    assert not TOKEN.search(captured.out)
    assert not clients_file.exists()


def test_new_refuses_an_existing_name(clients_file, capsys):
    run(clients_file, "token", "new", "backup-nas", "--scope", "sms:send")
    first = created_token(capsys)

    assert run(clients_file, "token", "new", "backup-nas", "--scope", "calls") == 1

    captured = capsys.readouterr()
    assert "already exists" in captured.err
    assert not TOKEN.search(captured.out)
    assert ClientStore(clients_file).authenticate(first).scopes == ("sms:send",)


def test_new_refuses_an_unknown_scope(clients_file, capsys):
    with pytest.raises(SystemExit) as exit_info:
        run(clients_file, "token", "new", "backup-nas", "--scope", "admin")

    assert exit_info.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
    assert not clients_file.exists()


def test_new_refuses_a_negative_limit(clients_file, capsys):
    with pytest.raises(SystemExit) as exit_info:
        run(clients_file, "token", "new", "one", "--scope", "calls", "--calls-per-hour", "-1")

    assert exit_info.value.code == 2
    assert not clients_file.exists()


def test_list_when_empty(clients_file, capsys):
    assert run(clients_file, "token", "list") == 0

    assert "No client yet" in capsys.readouterr().out


def test_list_shows_clients_without_any_secret(clients_file, capsys):
    run(clients_file, "token", "new", "backup-nas", "--scope", "sms:send")
    token = created_token(capsys)
    run(clients_file, "token", "new", "ad-server", "--scope", "calls", "--calls-per-hour", "2")
    capsys.readouterr()

    assert run(clients_file, "token", "list") == 0

    output = capsys.readouterr().out
    lines = output.splitlines()
    assert lines[0].startswith("ad-server")
    assert "calls" in lines[0] and "2 calls/hour" in lines[0]
    assert lines[1].startswith("backup-nas")
    assert "sms:send" in lines[1]
    assert token not in output
    assert hash_token(token) not in output


def test_revoke_makes_the_token_useless(clients_file, capsys):
    run(clients_file, "token", "new", "backup-nas", "--scope", "sms:send")
    token = created_token(capsys)

    assert run(clients_file, "token", "revoke", "backup-nas") == 0

    assert "revoked" in capsys.readouterr().out
    assert ClientStore(clients_file).authenticate(token) is None


def test_revoke_unknown_client_fails(clients_file, capsys):
    assert run(clients_file, "token", "revoke", "nobody") == 1

    assert "no client named 'nobody'" in capsys.readouterr().err


def test_broken_file_is_reported_not_overwritten(clients_file, capsys):
    clients_file.parent.mkdir(parents=True)
    clients_file.write_text("clients = [", encoding="utf-8")

    assert run(clients_file, "token", "new", "one", "--scope", "calls") == 1
    assert run(clients_file, "token", "list") == 1

    assert "not valid TOML" in capsys.readouterr().err
    assert clients_file.read_text(encoding="utf-8") == "clients = ["


def test_file_defaults_to_the_environment_variable(clients_file, capsys, monkeypatch):
    monkeypatch.setenv("PIPELETTE_CLIENTS_FILE", str(clients_file))

    assert main(["token", "new", "one", "--scope", "calls"]) == 0

    assert "one" in load_clients(clients_file)


def test_version(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])

    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out
