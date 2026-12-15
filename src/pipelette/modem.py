# SPDX-License-Identifier: GPL-3.0-or-later
"""Talking to the modem, through Gammu.

The modem does one thing at a time, so every operation waits for its turn.
Each operation opens the connection, works, and closes it: slower than keeping
it open, but a modem that was unplugged and plugged back is found again
without restarting anything.
"""

import contextlib
import logging
import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass

from .sms import MAX_PARTS

log = logging.getLogger("pipelette")

#: A SIM card that waits for its PIN code lets nothing through, and the modem
#: then fails in ways that do not name the cause. Said the same way for SMS
#: and for calls.
SIM_LOCKED = (
    "The SIM card is locked and waits for its code. Pipelette does not enter it: "
    "unlock the card and remove its PIN (see the README)."
)

#: What to tell the caller for the Gammu errors seen most often.
_MESSAGES = {
    "ERR_DEVICENOTEXIST": "The modem is not connected.",
    "ERR_DEVICEOPENERROR": "The modem port cannot be opened: busy, or permission denied.",
    "ERR_DEVICELOCKED": "The modem port is used by another program.",
    "ERR_DEVICEWRITEERROR": "Writing to the modem failed: it may have been unplugged.",
    "ERR_DEVICEREADERROR": "Reading from the modem failed: it may have been unplugged.",
    "ERR_TIMEOUT": "The modem does not answer.",
    "ERR_NOSIM": "The modem finds no SIM card.",
    "ERR_SECURITYERROR": SIM_LOCKED,
    "ERR_EMPTYSMSC": "The SIM card holds no message centre number.",
}


class ModemError(Exception):
    """The modem could not do what was asked. The message is safe to show."""


class ModemBusy(ModemError):
    """The modem stayed busy for too long."""


@dataclass(frozen=True)
class ModemStatus:
    manufacturer: str
    model: str
    operator: str
    network_state: str
    signal_percent: int


class GammuModem:
    def __init__(
        self,
        device: str,
        connection: str = "at",
        model: str = "",
        wait: float = 30.0,
        lock: threading.Lock | None = None,
    ) -> None:
        self.device = device
        self.connection = connection
        self.model = model
        self.wait = wait
        #: Shared with the calls, so that an SMS waits for a call to end.
        self._lock = lock or threading.Lock()

    def send_sms(self, number: str, text: str, unicode: bool) -> int:
        """Send `text` to `number` and return the number of SMS it took."""
        with self._session() as (gammu, phone):
            parts = gammu.EncodeSMS(
                {
                    "Class": -1,
                    "Unicode": unicode,
                    "Entries": [{"ID": "ConcatenatedTextLong", "Buffer": text}],
                }
            )
            if len(parts) > MAX_PARTS:
                raise ModemError(f"The text needs {len(parts)} SMS, more than {MAX_PARTS}.")
            for sent, part in enumerate(parts):
                # The message centre number comes from the SIM card.
                part["SMSC"] = {"Location": 1}
                part["Number"] = number
                try:
                    phone.SendSMS(part)
                except gammu.GSMError as error:
                    if sent:
                        raise ModemError(
                            f"{_explain(error)} {sent} of {len(parts)} parts were already sent."
                        ) from error
                    raise
            return len(parts)

    def status(self) -> ModemStatus:
        with self._session() as (_, phone):
            network = phone.GetNetworkInfo()
            signal = phone.GetSignalQuality()
            model = phone.GetModel()
            return ModemStatus(
                manufacturer=str(phone.GetManufacturer()),
                model=str(model[1] if len(model) > 1 and model[1] else model[0]),
                operator=str(network.get("NetworkName") or network.get("NetworkCode") or ""),
                network_state=str(network.get("State") or ""),
                signal_percent=int(signal.get("SignalPercent", -1)),
            )

    @contextlib.contextmanager
    def _session(self) -> Iterator[tuple]:
        if not self.device or not os.path.exists(self.device):
            raise ModemError("The modem is not connected.")
        if not self._lock.acquire(timeout=self.wait):
            raise ModemBusy("The modem is busy. Try again in a moment.")
        try:
            # Imported here: Gammu is only needed once a modem is really used.
            import gammu

            phone = gammu.StateMachine()
            config = {"Device": self.device, "Connection": self.connection}
            if self.model:
                config["Model"] = self.model
            locked = False
            try:
                phone.SetConfig(0, config)
                phone.Init()
                try:
                    yield gammu, phone
                except gammu.GSMError:
                    # Asked only once something failed, and before closing: a
                    # locked SIM card is the real reason behind other errors.
                    locked = _sim_locked(gammu, phone)
                    raise
                finally:
                    with contextlib.suppress(gammu.GSMError):
                        phone.Terminate()
            except gammu.GSMError as error:
                log.error("Gammu error: %s %s", type(error).__name__, error)
                raise ModemError(SIM_LOCKED if locked else _explain(error)) from error
        finally:
            self._lock.release()


def _sim_locked(gammu, phone) -> bool:
    """Tell whether the SIM card waits for a code. False when the modem cannot say."""
    try:
        return bool(phone.GetSecurityStatus())
    except gammu.GSMError:
        return False


def _explain(error: Exception) -> str:
    name = type(error).__name__
    return _MESSAGES.get(name, f"The modem reported an error ({name}).")
