# SPDX-License-Identifier: GPL-3.0-or-later
"""API clients and their tokens.

Each client (a server, a script) owns one token. The clients file keeps only
the SHA-256 of that token, so reading the file does not let anyone call the
API. Tokens are long random strings, which is why a plain hash is enough: there
is nothing to guess.

The file is written by `pipelette token` and read by the service.
"""

import hashlib
import hmac
import os
import re
import secrets
import tempfile
import threading
import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

#: What a token may be allowed to do.
SCOPES = ("sms:send", "sms:read", "calls")

TOKEN_PREFIX = "pip_"

_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_KEYS = {"token_sha256", "scopes", "created", "sms_per_hour", "calls_per_hour"}

_HEADER = """\
# API clients of Pipelette. Managed by "pipelette token new / list / revoke".
# Only token hashes are stored here. Deleting a client's block revokes its
# token at once. Comments added by hand are not kept.
"""


class ClientsFileError(Exception):
    """The clients file cannot be read or holds invalid content."""


class ClientError(ValueError):
    """A request on the clients file cannot be carried out."""


@dataclass(frozen=True)
class Client:
    name: str
    token_sha256: str
    scopes: tuple[str, ...]
    created: str = ""
    #: Hourly limits of this client; None means the service default.
    sms_per_hour: int | None = None
    calls_per_hour: int | None = None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    """Return a fresh token: 256 random bits behind a recognisable prefix."""
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def load_clients(path: Path) -> dict[str, Client]:
    """Read the clients file. A missing file means no client yet."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ClientsFileError(f"cannot read {path}: {error.strerror}") from error

    try:
        document = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ClientsFileError(f"{path} is not valid TOML: {error}") from error

    unknown = set(document) - {"clients"}
    if unknown:
        raise ClientsFileError(f"{path}: unexpected entry '{sorted(unknown)[0]}'")
    tables = document.get("clients", {})
    if not isinstance(tables, dict):
        raise ClientsFileError(f"{path}: 'clients' must be a table")

    clients: dict[str, Client] = {}
    hashes: set[str] = set()
    for name, table in tables.items():
        client = _client(path, name, table)
        if client.token_sha256 in hashes:
            raise ClientsFileError(f"{path}: client '{name}' reuses the token of another")
        hashes.add(client.token_sha256)
        clients[name] = client
    return clients


def _client(path: Path, name: str, table: object) -> Client:
    where = f"{path}: client '{name}'"
    if not _NAME.fullmatch(name):
        raise ClientsFileError(f"{where} has an invalid name")
    if not isinstance(table, dict):
        raise ClientsFileError(f"{where} must be a table")
    unknown = set(table) - _KEYS
    if unknown:
        raise ClientsFileError(f"{where} has an unexpected key '{sorted(unknown)[0]}'")

    digest = table.get("token_sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ClientsFileError(f"{where} needs a token_sha256 of 64 hexadecimal characters")

    scopes = table.get("scopes")
    if not isinstance(scopes, list) or not all(isinstance(scope, str) for scope in scopes):
        raise ClientsFileError(f"{where} needs a list of scopes")
    for scope in scopes:
        # An unknown scope is refused instead of ignored: a typo must not pass silently.
        if scope not in SCOPES:
            raise ClientsFileError(f"{where} has an unknown scope '{scope}'")

    created = table.get("created", "")
    if not isinstance(created, str):
        raise ClientsFileError(f"{where}: 'created' must be a string")

    limits = {}
    for key in ("sms_per_hour", "calls_per_hour"):
        value = table.get(key)
        # bool is a kind of int in Python, hence the explicit check.
        is_count = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        if value is not None and not is_count:
            raise ClientsFileError(f"{where}: '{key}' must be a whole number, zero or more")
        limits[key] = value

    return Client(
        name=name,
        token_sha256=digest,
        scopes=tuple(dict.fromkeys(scopes)),
        created=created,
        **limits,
    )


def save_clients(path: Path, clients: dict[str, Client]) -> None:
    """Write the clients file in one step, so a reader never sees half of it."""
    lines = [_HEADER]
    for name in sorted(clients):
        client = clients[name]
        scopes = ", ".join(f'"{scope}"' for scope in client.scopes)
        lines.append(f"[clients.{name}]")
        lines.append(f'token_sha256 = "{client.token_sha256}"')
        lines.append(f"scopes = [{scopes}]")
        if client.created:
            lines.append(f'created = "{client.created}"')
        if client.sms_per_hour is not None:
            lines.append(f"sms_per_hour = {client.sms_per_hour}")
        if client.calls_per_hour is not None:
            lines.append(f"calls_per_hour = {client.calls_per_hour}")
        lines.append("")
    content = "\n".join(lines)

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".clients-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())
            # Readable by the service, which runs under another account. The
            # file holds hashes of random tokens, not the tokens themselves.
            os.chmod(temporary, 0o644)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    except OSError as error:
        raise ClientError(f"cannot write {path}: {error.strerror}") from error


def add_client(
    path: Path,
    name: str,
    scopes: list[str],
    sms_per_hour: int | None = None,
    calls_per_hour: int | None = None,
) -> str:
    """Add a client and return its token, which is not stored anywhere."""
    if not _NAME.fullmatch(name):
        raise ClientError(
            "invalid name: use 1 to 32 lowercase letters, digits or dashes, "
            "starting with a letter or a digit"
        )
    if not scopes:
        raise ClientError("give at least one scope")
    for scope in scopes:
        if scope not in SCOPES:
            raise ClientError(f"unknown scope '{scope}' (known: {', '.join(SCOPES)})")
    for limit in (sms_per_hour, calls_per_hour):
        if limit is not None and limit < 0:
            raise ClientError("a limit must be zero or more")

    clients = load_clients(path)
    if name in clients:
        raise ClientError(f"client '{name}' already exists: revoke it first to replace its token")

    token = new_token()
    clients[name] = Client(
        name=name,
        token_sha256=hash_token(token),
        scopes=tuple(dict.fromkeys(scopes)),
        created=date.today().isoformat(),
        sms_per_hour=sms_per_hour,
        calls_per_hour=calls_per_hour,
    )
    save_clients(path, clients)
    return token


def remove_client(path: Path, name: str) -> None:
    clients = load_clients(path)
    if name not in clients:
        raise ClientError(f"no client named '{name}'")
    del clients[name]
    save_clients(path, clients)


class ClientStore:
    """The clients as the service sees them.

    The file is read again whenever it changes, so a token created or revoked
    with `pipelette token` takes effect at once, without a restart.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._loaded = False
        self._signature: tuple[int, int, int] | None = None
        self._by_hash: dict[str, Client] = {}
        self._error: ClientsFileError | None = None

    def authenticate(self, token: str) -> Client | None:
        """Return the client owning `token`, or None.

        Raises ClientsFileError while the file is invalid: with a broken file
        nobody gets in, which is safer than trusting an older copy that may
        still hold a token someone just tried to revoke.
        """
        clients = self._current()
        digest = hash_token(token)
        client = clients.get(digest)
        if client is not None and hmac.compare_digest(client.token_sha256, digest):
            return client
        return None

    def count(self) -> int:
        return len(self._current())

    def _current(self) -> dict[str, Client]:
        with self._lock:
            signature = self._stat()
            if not self._loaded or signature != self._signature:
                self._loaded = True
                self._signature = signature
                try:
                    clients = load_clients(self.path)
                except ClientsFileError as error:
                    self._by_hash = {}
                    self._error = error
                else:
                    self._by_hash = {client.token_sha256: client for client in clients.values()}
                    self._error = None
            if self._error is not None:
                raise self._error
            return self._by_hash

    def _stat(self) -> tuple[int, int, int] | None:
        try:
            status = self.path.stat()
        except OSError:
            return None
        return (status.st_mtime_ns, status.st_size, status.st_ino)
