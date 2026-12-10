# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings, read from environment variables.

Nothing personal lives in the code: phone numbers and limits come from the
environment (the `.env` file next to `compose.yaml`).
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self

E164 = re.compile(r"\+[1-9]\d{6,14}")

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class ConfigError(ValueError):
    """A setting is invalid."""


@dataclass(frozen=True)
class Settings:
    #: Numbers Pipelette may text or call. Empty: nothing can be sent.
    allowed_numbers: tuple[str, ...] = ()
    #: Recipient used when a request names none.
    default_number: str | None = None
    #: File holding the API clients, managed by `pipelette token`.
    clients_file: Path = Path("/config/clients.toml")
    #: Serve the interactive documentation at /docs.
    docs: bool = True
    #: Hourly limits applied to clients that define none of their own.
    sms_per_hour: int = 20
    calls_per_hour: int = 5

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        """Build the settings from `env`, or raise ConfigError naming the bad variable."""
        allowed = _numbers(env.get("PIPELETTE_ALLOWED_NUMBERS", ""))

        default = env.get("PIPELETTE_DEFAULT_NUMBER", "").strip() or None
        if default is not None:
            default = _number(default, "PIPELETTE_DEFAULT_NUMBER")
            if default not in allowed:
                raise ConfigError(
                    "PIPELETTE_DEFAULT_NUMBER must be one of PIPELETTE_ALLOWED_NUMBERS"
                )
        elif allowed:
            default = allowed[0]

        defaults = cls()
        return cls(
            allowed_numbers=allowed,
            default_number=default,
            clients_file=Path(
                env.get("PIPELETTE_CLIENTS_FILE", "").strip() or defaults.clients_file
            ),
            docs=_boolean(env, "PIPELETTE_DOCS", defaults.docs),
            sms_per_hour=_count(env, "PIPELETTE_SMS_PER_HOUR", defaults.sms_per_hour),
            calls_per_hour=_count(env, "PIPELETTE_CALLS_PER_HOUR", defaults.calls_per_hour),
        )


def _number(value: str, variable: str) -> str:
    number = value.replace(" ", "")
    if not E164.fullmatch(number):
        # The value is not echoed: a mistyped phone number should not end up in logs.
        raise ConfigError(
            f"{variable} holds an invalid phone number: use the international "
            "format, such as +33612345678"
        )
    return number


def _numbers(value: str) -> tuple[str, ...]:
    numbers: list[str] = []
    for item in value.split(","):
        if not item.strip():
            continue
        number = _number(item, "PIPELETTE_ALLOWED_NUMBERS")
        if number not in numbers:
            numbers.append(number)
    return tuple(numbers)


def _boolean(env: Mapping[str, str], variable: str, default: bool) -> bool:
    value = env.get(variable, "").strip().lower()
    if not value:
        return default
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigError(f"{variable} must be true or false")


def _count(env: Mapping[str, str], variable: str, default: int) -> int:
    value = env.get(variable, "").strip()
    if not value:
        return default
    if not value.isascii() or not value.isdigit():
        raise ConfigError(f"{variable} must be a whole number, zero or more")
    return int(value)
