import stat
import tomllib

import pytest

from pipelette.clients import (
    TOKEN_PREFIX,
    ClientError,
    ClientsFileError,
    ClientStore,
    add_client,
    hash_token,
    load_clients,
    new_token,
    remove_client,
)

HASH = "a" * 64


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --- tokens ---------------------------------------------------------------


def test_tokens_are_long_random_and_recognisable():
    tokens = {new_token() for _ in range(50)}

    assert len(tokens) == 50
    for token in tokens:
        assert token.startswith(TOKEN_PREFIX)
        assert len(token) >= 40


# --- the file ---------------------------------------------------------------


def test_missing_file_means_no_client(clients_file):
    assert load_clients(clients_file) == {}


def test_add_client_returns_the_token_and_stores_only_its_hash(clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])

    text = clients_file.read_text(encoding="utf-8")
    assert token not in text
    assert hash_token(token) in text

    client = load_clients(clients_file)["backup-nas"]
    assert client.token_sha256 == hash_token(token)
    assert client.scopes == ("sms:send",)
    assert client.created
    assert client.sms_per_hour is None
    assert client.calls_per_hour is None


def test_file_is_created_with_its_folder_and_readable_by_the_service(clients_file):
    assert not clients_file.parent.exists()

    add_client(clients_file, "backup-nas", ["sms:send"])

    assert stat.S_IMODE(clients_file.stat().st_mode) == 0o644
    assert [path.name for path in clients_file.parent.iterdir()] == ["clients.toml"]


def test_written_file_is_valid_toml_and_keeps_every_field(clients_file):
    add_client(clients_file, "ad-server", ["sms:send", "calls"], sms_per_hour=3, calls_per_hour=0)
    add_client(clients_file, "backup-nas", ["sms:read"])

    document = tomllib.loads(clients_file.read_text(encoding="utf-8"))
    assert set(document["clients"]) == {"ad-server", "backup-nas"}

    client = load_clients(clients_file)["ad-server"]
    assert client.scopes == ("sms:send", "calls")
    assert client.sms_per_hour == 3
    assert client.calls_per_hour == 0


def test_adding_a_client_keeps_the_others(clients_file):
    first = add_client(clients_file, "one", ["sms:send"])
    add_client(clients_file, "two", ["calls"])

    clients = load_clients(clients_file)
    assert set(clients) == {"one", "two"}
    assert clients["one"].token_sha256 == hash_token(first)


def test_duplicate_scopes_are_stored_once(clients_file):
    add_client(clients_file, "one", ["sms:send", "sms:send"])

    assert load_clients(clients_file)["one"].scopes == ("sms:send",)


def test_existing_name_is_refused_and_its_token_kept(clients_file):
    token = add_client(clients_file, "backup-nas", ["sms:send"])

    with pytest.raises(ClientError, match="already exists"):
        add_client(clients_file, "backup-nas", ["calls"])

    assert load_clients(clients_file)["backup-nas"].token_sha256 == hash_token(token)


@pytest.mark.parametrize("name", ["", "Backup", "-nas", "a b", "é", "a" * 33, "nas.home", "a/b"])
def test_invalid_names_are_refused(clients_file, name):
    with pytest.raises(ClientError, match="invalid name"):
        add_client(clients_file, name, ["sms:send"])

    assert not clients_file.exists()


def test_scopes_are_checked(clients_file):
    with pytest.raises(ClientError, match="at least one scope"):
        add_client(clients_file, "one", [])
    with pytest.raises(ClientError, match="unknown scope 'admin'"):
        add_client(clients_file, "one", ["admin"])
    with pytest.raises(ClientError, match="zero or more"):
        add_client(clients_file, "one", ["calls"], calls_per_hour=-1)

    assert not clients_file.exists()


def test_remove_client(clients_file):
    add_client(clients_file, "one", ["sms:send"])
    add_client(clients_file, "two", ["calls"])

    remove_client(clients_file, "one")

    assert set(load_clients(clients_file)) == {"two"}


def test_remove_unknown_client_is_refused(clients_file):
    add_client(clients_file, "one", ["sms:send"])

    with pytest.raises(ClientError, match="no client named 'two'"):
        remove_client(clients_file, "two")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("clients = [", "not valid TOML"),
        ('other = "x"', "unexpected entry 'other'"),
        ("clients = 3", "'clients' must be a table"),
        ("[clients]\none = 3", "must be a table"),
        (f'[clients.One]\ntoken_sha256 = "{HASH}"\nscopes = []', "invalid name"),
        ('[clients.one]\nscopes = ["calls"]', "needs a token_sha256"),
        ('[clients.one]\ntoken_sha256 = "abc"\nscopes = []', "needs a token_sha256"),
        (f'[clients.one]\ntoken_sha256 = "{HASH.upper()}"\nscopes = []', "needs a token_sha256"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"', "needs a list of scopes"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = "calls"', "needs a list of scopes"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = ["admin"]', "unknown scope 'admin'"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = []\nrole = "x"', "unexpected key"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = []\nsms_per_hour = -1', "zero or more"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = []\nsms_per_hour = true', "zero or"),
        (f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = []\ncalls_per_hour = 1.5', "zero or"),
        (
            f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = []\n'
            f'[clients.two]\ntoken_sha256 = "{HASH}"\nscopes = []',
            "reuses the token",
        ),
    ],
)
def test_invalid_files_are_refused(clients_file, text, message):
    write(clients_file, text)

    with pytest.raises(ClientsFileError, match=message):
        load_clients(clients_file)


def test_file_that_is_not_text_is_refused(clients_file):
    clients_file.parent.mkdir(parents=True)
    clients_file.write_bytes(b"\xff\xfe\x00")

    with pytest.raises(ClientsFileError, match="not valid TOML"):
        load_clients(clients_file)


def test_a_broken_file_is_not_overwritten_by_a_new_client(clients_file):
    write(clients_file, "clients = [")

    with pytest.raises(ClientsFileError):
        add_client(clients_file, "one", ["sms:send"])

    assert clients_file.read_text(encoding="utf-8") == "clients = ["


def test_hand_written_file_without_optional_fields_is_accepted(clients_file):
    write(clients_file, f'[clients.one]\ntoken_sha256 = "{HASH}"\nscopes = ["calls"]\n')

    client = load_clients(clients_file)["one"]
    assert client.scopes == ("calls",)
    assert client.created == ""


# --- the store used by the service -------------------------------------------


def test_store_recognises_a_token(clients_file):
    token = add_client(clients_file, "one", ["sms:send"])
    store = ClientStore(clients_file)

    client = store.authenticate(token)

    assert client is not None
    assert client.name == "one"
    assert store.count() == 1


def test_store_refuses_unknown_tokens(clients_file):
    token = add_client(clients_file, "one", ["sms:send"])
    store = ClientStore(clients_file)

    assert store.authenticate(new_token()) is None
    assert store.authenticate("") is None
    assert store.authenticate(token[:-1]) is None
    assert store.authenticate(token + "x") is None
    assert store.authenticate(hash_token(token)) is None


def test_store_without_file_refuses_everyone(clients_file):
    store = ClientStore(clients_file)

    assert store.authenticate(new_token()) is None
    assert store.count() == 0


def test_store_sees_a_token_created_later(clients_file):
    store = ClientStore(clients_file)
    assert store.count() == 0

    token = add_client(clients_file, "one", ["sms:send"])

    assert store.authenticate(token).name == "one"


def test_store_forgets_a_revoked_token_at_once(clients_file):
    kept = add_client(clients_file, "kept", ["sms:send"])
    revoked = add_client(clients_file, "revoked", ["calls"])
    store = ClientStore(clients_file)
    assert store.authenticate(revoked).name == "revoked"

    remove_client(clients_file, "revoked")

    assert store.authenticate(revoked) is None
    assert store.authenticate(kept).name == "kept"


def test_store_with_a_broken_file_refuses_everyone_until_it_is_fixed(clients_file):
    token = add_client(clients_file, "one", ["sms:send"])
    good = clients_file.read_text(encoding="utf-8")
    store = ClientStore(clients_file)
    assert store.authenticate(token).name == "one"

    write(clients_file, good + "\nbroken = [")
    with pytest.raises(ClientsFileError):
        store.authenticate(token)
    with pytest.raises(ClientsFileError):
        store.authenticate(token)

    write(clients_file, good)
    assert store.authenticate(token).name == "one"


def test_store_forgets_everyone_when_the_file_is_deleted(clients_file):
    token = add_client(clients_file, "one", ["sms:send"])
    store = ClientStore(clients_file)
    assert store.authenticate(token).name == "one"

    clients_file.unlink()

    assert store.authenticate(token) is None
