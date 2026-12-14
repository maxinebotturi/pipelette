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
    #: Modem port used for SMS, as seen inside the container, and how Gammu
    #: should talk to it ("at" suits the SIM7600).
    sms_device: str = "/dev/modem-sms"
    sms_connection: str = "at"
    sms_model: str = ""
    #: Journal of the messages asked. None: journal lines go to the output only.
    journal_file: Path | None = Path("/logs/pipelette.log")
    #: Modem ports used for calls, as seen inside the container: one for the
    #: commands, one for the sound.
    call_command_device: str = "/dev/modem-at"
    call_audio_device: str = "/dev/modem-audio"
    #: The Piper voice that speaks, and the folder holding its files.
    voice: str = "fr_FR-siwis-medium"
    voices_dir: Path = Path("/voices")
    #: How many times the message is said, and how loud (1 to 100).
    call_repeat: int = 2
    call_volume: int = 45
    #: How long a call may go unanswered before giving up, counted from the
    #: moment the modem dials. Short on purpose: a voicemail that picks up
    #: first counts as picked up, and then no SMS is sent instead.
    call_ring_seconds: int = 15
    #: Send the text by SMS when a call does not go through.
    call_sms_fallback: bool = True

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
            sms_device=env.get("PIPELETTE_SMS_DEVICE", "").strip() or defaults.sms_device,
            sms_connection=(
                env.get("PIPELETTE_SMS_CONNECTION", "").strip() or defaults.sms_connection
            ),
            sms_model=env.get("PIPELETTE_SMS_MODEL", "").strip(),
            journal_file=_journal(env, defaults.journal_file),
            call_command_device=(
                env.get("PIPELETTE_CALL_COMMAND_DEVICE", "").strip()
                or defaults.call_command_device
            ),
            call_audio_device=(
                env.get("PIPELETTE_CALL_AUDIO_DEVICE", "").strip() or defaults.call_audio_device
            ),
            voice=_voice(env, defaults.voice),
            voices_dir=Path(env.get("PIPELETTE_VOICES_DIR", "").strip() or defaults.voices_dir),
            call_repeat=_within(env, "PIPELETTE_CALL_REPEAT", defaults.call_repeat, 1, 5),
            call_volume=_within(env, "PIPELETTE_CALL_VOLUME", defaults.call_volume, 1, 100),
            call_ring_seconds=_within(
                env, "PIPELETTE_CALL_RING_SECONDS", defaults.call_ring_seconds, 5, 120
            ),
            call_sms_fallback=_boolean(
                env, "PIPELETTE_CALL_SMS_FALLBACK", defaults.call_sms_fallback
            ),
        )


def _voice(env: Mapping[str, str], default: str) -> str:
    value = env.get("PIPELETTE_VOICE", "").strip()
    if not value:
        return default
    # A voice is named like fr_FR-siwis-medium. Anything else, a path above
    # all, is refused: the name ends up in a file name and on a command line.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value):
        raise ConfigError("PIPELETTE_VOICE must be a voice name, such as fr_FR-siwis-medium")
    return value


def _within(env: Mapping[str, str], variable: str, default: int, low: int, high: int) -> int:
    value = _count(env, variable, default)
    if not low <= value <= high:
        raise ConfigError(f"{variable} must be between {low} and {high}")
    return value


def _journal(env: Mapping[str, str], default: Path | None) -> Path | None:
    value = env.get("PIPELETTE_JOURNAL_FILE", "").strip()
    if not value:
        return default
    if value.lower() in _FALSE | {"none"}:
        return None
    return Path(value)


def normalise_number(value: str) -> str | None:
    """Return `value` as an international number, or None if it is not one."""
    number = value.replace(" ", "")
    return number if E164.fullmatch(number) else None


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
