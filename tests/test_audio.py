import array
import math
import wave

import pytest

from pipelette.audio import (
    FRAME_BYTES,
    RATE,
    AudioError,
    message,
    resample,
    silence,
    wav_to_pcm,
)


def tone(frequency, rate, seconds=1.0, amplitude=10000):
    count = int(rate * seconds)
    return [amplitude * math.sin(2 * math.pi * frequency * i / rate) for i in range(count)]


def crossings(samples):
    return sum(1 for a, b in zip(samples, samples[1:], strict=False) if (a < 0) != (b < 0))


def write_wav(path, samples, rate=22050, channels=1, width=2):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(width)
        file.setframerate(rate)
        if width == 2:
            file.writeframes(array.array("h", (int(sample) for sample in samples)).tobytes())
        else:
            file.writeframes(bytes(int(sample) % 256 for sample in samples))
    return path


def read_pcm(data):
    samples = array.array("h")
    samples.frombytes(data)
    return samples


# --- changing the rate -------------------------------------------------------


def test_frames_are_20_ms_of_16_khz_sound():
    assert RATE == 16000
    assert FRAME_BYTES == 640


def test_same_rate_changes_nothing():
    assert resample([1, -2, 3], 16000, 16000) == [1.0, -2.0, 3.0]


@pytest.mark.parametrize("rate", [22050, 44100, 48000, 8000])
def test_one_second_stays_one_second(rate):
    assert len(resample(tone(440, rate), rate, RATE)) == RATE


def test_pitch_is_kept():
    converted = resample(tone(440, 22050), 22050, RATE)

    # A 440 Hz tone crosses zero 880 times a second, whatever the rate.
    assert abs(crossings(converted) - 880) <= 4


def test_sounds_the_phone_can_carry_are_kept():
    converted = resample(tone(3000, 22050), 22050, RATE)

    assert max(abs(value) for value in converted[2000:14000]) > 0.8 * 10000


def test_sounds_too_high_for_the_phone_are_removed():
    # 10 kHz cannot exist at 16 kHz. Left in, it would come back as a 6 kHz crackle.
    converted = resample(tone(10000, 22050), 22050, RATE)

    assert max(abs(value) for value in converted[2000:14000]) < 0.03 * 10000


def test_empty_input_gives_empty_output():
    assert resample([], 22050, RATE) == []


# --- reading a recording -----------------------------------------------------


def test_recording_is_converted_to_16_khz_at_the_asked_volume(tmp_path):
    recording = write_wav(tmp_path / "voice.wav", tone(440, 22050, amplitude=9000))

    samples = read_pcm(wav_to_pcm(recording, 45))

    assert len(samples) == RATE
    assert 14000 < max(abs(value) for value in samples) <= 0.45 * 32767 + 1
    assert abs(crossings(samples) - 880) <= 4


def test_volume_is_bounded(tmp_path):
    recording = write_wav(tmp_path / "voice.wav", tone(440, 22050, amplitude=9000))

    loud = max(abs(value) for value in read_pcm(wav_to_pcm(recording, 500)))
    quiet = max(abs(value) for value in read_pcm(wav_to_pcm(recording, -3)))

    assert 32000 < loud <= 32767
    assert 0 < quiet <= 0.01 * 32767 + 1


def test_a_faint_recording_is_not_amplified_without_limit(tmp_path):
    recording = write_wav(tmp_path / "voice.wav", tone(440, 22050, amplitude=100))

    peak = max(abs(value) for value in read_pcm(wav_to_pcm(recording, 45)))

    # Eight times at most, so that a near-silent recording does not become noise.
    assert 700 < peak <= 820


def test_stereo_recording_keeps_one_channel(tmp_path):
    left = tone(440, 22050, amplitude=9000)
    both = [value for sample in left for value in (sample, 0)]
    recording = write_wav(tmp_path / "voice.wav", both, channels=2)

    samples = read_pcm(wav_to_pcm(recording, 45))

    assert len(samples) == RATE
    assert abs(crossings(samples) - 880) <= 4


def test_recordings_that_cannot_be_used_are_refused(tmp_path):
    with pytest.raises(AudioError, match="16-bit"):
        wav_to_pcm(write_wav(tmp_path / "eight.wav", [1, 2, 3], width=1), 45)
    with pytest.raises(AudioError, match="empty"):
        wav_to_pcm(write_wav(tmp_path / "empty.wav", []), 45)

    garbage = tmp_path / "garbage.wav"
    garbage.write_bytes(b"this is not sound")
    with pytest.raises(AudioError, match="cannot be read"):
        wav_to_pcm(garbage, 45)
    with pytest.raises(AudioError, match="cannot be read"):
        wav_to_pcm(tmp_path / "missing.wav", 45)


# --- what is played ----------------------------------------------------------


def test_silence_is_made_of_zeros():
    assert silence(0.5) == bytes(RATE)
    assert silence(0) == b""


def test_message_starts_with_a_pause_and_repeats_the_phrase():
    phrase = b"\x01\x02" * 100
    gap = silence(0.8)

    assert message(phrase, 2) == silence(1.0) + phrase + gap + phrase + gap
    assert message(phrase, 1) == silence(1.0) + phrase + gap
    assert message(phrase, 0) == message(phrase, 1)
