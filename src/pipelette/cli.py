# SPDX-License-Identifier: GPL-3.0-or-later
"""The `pipelette` command: manage API tokens.

    pipelette token new backup-nas --scope sms:send
    pipelette token list
    pipelette token revoke backup-nas
"""

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .clients import (
    SCOPES,
    ClientError,
    ClientsFileError,
    add_client,
    load_clients,
    remove_client,
)
from .settings import Settings


def _limit(value: str) -> int:
    if not value.isascii() or not value.isdigit():
        raise argparse.ArgumentTypeError("must be a whole number, zero or more")
    return int(value)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pipelette", description="Manage Pipelette.")
    parser.add_argument("--version", action="version", version=f"pipelette {__version__}")
    parser.add_argument(
        "--file",
        type=Path,
        default=Path(os.environ.get("PIPELETTE_CLIENTS_FILE") or Settings().clients_file),
        help="clients file (default: $PIPELETTE_CLIENTS_FILE or %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    token = commands.add_parser("token", help="manage API tokens")
    actions = token.add_subparsers(dest="action", required=True)

    new = actions.add_parser("new", help="create a client and print its token once")
    new.add_argument("name", help="client name, such as backup-nas")
    new.add_argument(
        "--scope",
        action="append",
        default=[],
        choices=SCOPES,
        help="what the token may do; repeat for several",
    )
    new.add_argument("--sms-per-hour", type=_limit, help="hourly SMS limit of this client")
    new.add_argument("--calls-per-hour", type=_limit, help="hourly call limit of this client")

    actions.add_parser("list", help="list the clients")

    revoke = actions.add_parser("revoke", help="delete a client; its token stops working at once")
    revoke.add_argument("name")

    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.action == "new":
            return _new(arguments)
        if arguments.action == "list":
            return _list(arguments)
        return _revoke(arguments)
    except (ClientError, ClientsFileError) as error:
        print(f"pipelette: {error}", file=sys.stderr)
        return 1


def _new(arguments: argparse.Namespace) -> int:
    token = add_client(
        arguments.file,
        arguments.name,
        arguments.scope,
        sms_per_hour=arguments.sms_per_hour,
        calls_per_hour=arguments.calls_per_hour,
    )
    print(f"Client '{arguments.name}' created with: {', '.join(arguments.scope)}")
    print()
    print("Its token, shown only this once. Store it now:")
    print()
    print(f"    {token}")
    print()
    print("Check it with:")
    print()
    print(f'    curl -H "Authorization: Bearer {token}" http://127.0.0.1:8000/whoami')
    return 0


def _list(arguments: argparse.Namespace) -> int:
    clients = load_clients(arguments.file)
    if not clients:
        print("No client yet. Create one with: pipelette token new NAME --scope sms:send")
        return 0
    width = max(len(name) for name in clients)
    for name in sorted(clients):
        client = clients[name]
        details = [", ".join(client.scopes) or "no scope"]
        if client.created:
            details.append(f"created {client.created}")
        if client.sms_per_hour is not None:
            details.append(f"{client.sms_per_hour} SMS/hour")
        if client.calls_per_hour is not None:
            details.append(f"{client.calls_per_hour} calls/hour")
        print(f"{name.ljust(width)}  {' | '.join(details)}")
    return 0


def _revoke(arguments: argparse.Namespace) -> int:
    remove_client(arguments.file, arguments.name)
    print(f"Client '{arguments.name}' revoked: its token no longer works.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
