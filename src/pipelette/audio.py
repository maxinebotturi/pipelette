# SPDX-License-Identifier: GPL-3.0-or-later
"""Turning a voice recording into the sound the modem expects.

During a call the modem takes raw sound: 16 000 samples per second, 16 bits,
one channel, handed over in slices of 20 ms. Piper produces a WAV file at
another rate, so the sound is converted, and its volume set, before the call.
"""

import array
import math
import operator
import sys
import wave
from collections.abc import Sequence
from pathlib import Path

#: Sound exchanged with the modem: 16 kHz, 16 bits, mono.
RATE = 16000
#: The modem is fed in slices of this length.
FRAME_SECONDS = 0.020
FRAME_BYTES = int(RATE * FRAME_SECONDS) * 2


class AudioError(Exception):
    """A recording cannot be used."""


def _filter_table(
    scale: float, phases: int, lobes: int = 7, cutoff: float = 0.43
) -> tuple[list[list[float]], int]:
    """Low-pass filter (windowed sinc) used when changing the rate of a sound.

    It removes what is too high-pitched for the target rate. Left in, those
    sounds would fold back as an audible crackle.
    """
    fc = cutoff / scale
    half = lobes / (2 * fc)
    reach = math.ceil(half)
    table = []
    for phase in range(phases):
        fraction = phase / phases
        coefficients = []
        for offset in range(-reach + 1, reach + 1):
            t = fraction - offset
            if abs(t) >= half:
                coefficients.append(0.0)
                continue
            x = 2 * fc * t
            sinc = 1.0 if x == 0 else math.sin(math.pi * x) / (math.pi * x)
            coefficients.append(sinc * 0.5 * (1 + math.cos(math.pi * t / half)))
        total = sum(coefficients)
        table.append([coefficient / total for coefficient in coefficients])
    return table, reach


def resample(samples: Sequence[float], source_rate: int, target_rate: int) -> list[float]:
    """Convert samples from `source_rate` to `target_rate` samples per second."""
    if source_rate == target_rate:
        return [float(sample) for sample in samples]
    step = source_rate / target_rate
    phases = 32
    table, reach = _filter_table(max(1.0, step), phases)
    source = array.array("d", [0.0] * reach)
    source.extend(map(float, samples))
    source.extend([0.0] * (reach + 1))
    output = []
    for index in range(int(len(samples) / step)):
        position = index * step
        base = int(position)
        phase = int((position - base) * phases + 0.5)
        if phase == phases:
            phase = 0
            base += 1
        window = source[base + 1 : base + 1 + 2 * reach]
        output.append(sum(map(operator.mul, table[phase], window)))
    return output


def wav_to_pcm(path: Path, volume: int) -> bytes:
    """Read a WAV file and return it as raw sound for the modem.

    `volume` goes from 1 to 100. A moderate level is on purpose: a sound close
    to the maximum saturates in the phone.
    """
    try:
        with wave.open(str(path), "rb") as file:
            if file.getsampwidth() != 2:
                raise AudioError("The recording is not 16-bit sound.")
            channels = file.getnchannels()
            source_rate = file.getframerate()
            samples = array.array("h")
            samples.frombytes(file.readframes(file.getnframes()))
    except (OSError, EOFError, wave.Error) as error:
        raise AudioError("The recording cannot be read.") from error
    if sys.byteorder == "big":
        samples.byteswap()
    if channels > 1:
        samples = samples[::channels]
    if not samples:
        raise AudioError("The recording is empty.")

    converted = resample(samples, source_rate, RATE)
    peak = max(1.0, max(abs(value) for value in converted))
    gain = min(8.0, 32767 * max(1, min(100, volume)) / 100 / peak)
    result = array.array(
        "h", (max(-32767, min(32767, int(round(value * gain)))) for value in converted)
    )
    if sys.byteorder == "big":
        result.byteswap()
    return result.tobytes()


def silence(seconds: float) -> bytes:
    return bytes(int(RATE * seconds) * 2)


def message(phrase: bytes, repeat: int) -> bytes:
    """Build what is played in a call from one spoken phrase.

    One second of silence first, the time to bring the phone to the ear, then
    the phrase said `repeat` times.
    """
    return silence(1.0) + (phrase + silence(0.8)) * max(1, repeat)
