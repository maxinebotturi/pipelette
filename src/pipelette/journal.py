# SPDX-License-Identifier: GPL-3.0-or-later
"""The journal: one line per message asked, sent or not.

It never holds the text of a message, and shows only the last two digits of a
phone number.

Lines go to the service output and, when a journal file is set, to that file.
The file lives in a folder of the host, so it survives updates of the
container, and it is meant to be rotated by logrotate: it is opened again
whenever logrotate replaces it.
"""

import logging
import logging.handlers
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger("pipelette")


class Journal:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._file: logging.Handler | None = None
        if path is None:
            return
        try:
            handler = logging.handlers.WatchedFileHandler(path, encoding="utf-8")
        except OSError as error:
            log.warning(
                "Journal file %s cannot be opened (%s): journal lines go to the output only",
                path,
                error.strerror,
            )
            return
        handler.setFormatter(logging.Formatter("%(message)s"))
        self._file = handler

    @property
    def writes_to_file(self) -> bool:
        return self._file is not None

    def record(self, kind: str, client: str, result: str, **details: object) -> None:
        """Write one line, such as `... sms client=nas result=sent to=…78 parts=1`."""
        fields = [f"client={client}", f"result={result}"]
        fields += [f"{key}={_value(value)}" for key, value in details.items()]
        line = f"{datetime.now(UTC).isoformat(timespec='seconds')} {kind} {' '.join(fields)}"

        log.info("%s", line)
        if self._file is not None:
            record = logging.LogRecord("pipelette.journal", logging.INFO, "", 0, line, None, None)
            self._file.handle(record)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()


def _value(value: object) -> str:
    text = str(value)
    if any(char.isspace() for char in text) or '"' in text:
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'
    return text
