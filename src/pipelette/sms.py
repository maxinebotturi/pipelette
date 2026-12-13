# SPDX-License-Identifier: GPL-3.0-or-later
"""How a text fits into SMS messages.

One SMS carries 140 bytes. With the basic GSM alphabet, 7 bits per character,
that is 160 characters. As soon as one character is outside that alphabet (an
emoji, "ê", "ç"...), the whole text is sent with 16 bits per character and 70
fit. A longer text is cut into parts that the phone glues back together; each
part then loses a few characters to a header: 153 and 67.

This is the SMS standard, not a Gammu rule. Gammu does the actual encoding;
this module only predicts the result, to refuse a text that is too long before
the modem is involved.
"""

from dataclasses import dataclass

#: A text needing more parts than this is refused.
MAX_PARTS = 4

_GSM_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ ÆæßÉ"
    " !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
#: These exist in the GSM alphabet too, but take the room of two characters.
_GSM_EXTENDED = frozenset("^{}\\[~]|€")


@dataclass(frozen=True)
class Plan:
    """How a text will be sent."""

    #: True when the text needs 16 bits per character.
    unicode: bool
    #: Room taken, in characters of the chosen encoding.
    units: int
    #: Number of SMS the text is cut into.
    parts: int


def plan(text: str) -> Plan:
    """Tell how `text` will be encoded and how many SMS it takes."""
    if all(char in _GSM_BASIC or char in _GSM_EXTENDED for char in text):
        units = sum(2 if char in _GSM_EXTENDED else 1 for char in text)
        return Plan(unicode=False, units=units, parts=_parts(units, single=160, each=153))

    # An emoji outside the basic plane takes two 16-bit units.
    units = len(text.encode("utf-16-be")) // 2
    return Plan(unicode=True, units=units, parts=_parts(units, single=70, each=67))


def _parts(units: int, single: int, each: int) -> int:
    if units <= single:
        return 1
    return -(-units // each)


def shorten(text: str) -> str:
    """Cut `text` so that it fits in MAX_PARTS SMS, marking the cut with "..."."""
    if plan(text).parts <= MAX_PARTS:
        return text
    while text and plan(text + "...").parts > MAX_PARTS:
        text = text[:-1]
    return text.rstrip() + "..."


def mask(number: str) -> str:
    """Hide a phone number except its last two digits, for logs and answers."""
    return "…" + number[-2:]
