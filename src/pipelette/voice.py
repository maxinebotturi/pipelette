# SPDX-License-Identifier: GPL-3.0-or-later
"""The synthetic voice, made by Piper.

Piper runs as a separate program for each text: it loads its voice, writes a
recording, and leaves. That is slower than keeping it loaded, but its memory
is given back between calls, which matters on a small computer.
"""

import logging
import subprocess
import sys
import tempfile
from pathlib import Path

from .audio import AudioError, message, wav_to_pcm

log = logging.getLogger("pipelette")


class VoiceError(Exception):
    """The voice could not be made. The message is safe to show."""


class PiperVoice:
    def __init__(
        self,
        voice: str,
        voices_dir: Path,
        volume: int = 45,
        repeat: int = 2,
        python: str = sys.executable,
        timeout: float = 180.0,
    ) -> None:
        self.voice = voice
        self.voices_dir = voices_dir
        self.volume = volume
        self.repeat = repeat
        self.python = python
        self.timeout = timeout

    def check(self) -> None:
        """Raise VoiceError if the voice is not installed."""
        for suffix in (".onnx", ".onnx.json"):
            if not (self.voices_dir / f"{self.voice}{suffix}").is_file():
                raise VoiceError(f"The voice '{self.voice}' is not installed.")

    def synthesize(self, text: str) -> bytes:
        """Return `text` spoken, as raw sound ready for the modem."""
        self.check()
        with tempfile.TemporaryDirectory() as folder:
            recording = Path(folder) / "voice.wav"
            # The text is one argument of the command, after "--": no shell
            # reads it, and Piper cannot take it for an option.
            command = [
                self.python,
                "-m",
                "piper",
                "-m",
                self.voice,
                "--data-dir",
                str(self.voices_dir),
                "-f",
                str(recording),
                "--",
                text,
            ]
            try:
                done = subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=self.timeout,
                    check=False,
                )
            except OSError as error:
                log.error("Piper cannot be started: %s", error)
                raise VoiceError("The voice program cannot be started.") from error
            except subprocess.TimeoutExpired as error:
                log.error("Piper gave nothing after %.0f s", self.timeout)
                raise VoiceError("The voice took too long to make.") from error
            if done.returncode != 0:
                lines = done.stderr.decode("utf-8", "replace").strip().splitlines()
                log.error("Piper failed (code %d): %s", done.returncode, lines[-1:] or "")
                raise VoiceError("The voice could not be made.")
            try:
                phrase = wav_to_pcm(recording, self.volume)
            except AudioError as error:
                log.error("Piper recording rejected: %s", error)
                raise VoiceError("The voice could not be made.") from error
        return message(phrase, self.repeat)
