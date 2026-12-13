import array
import json
import math
import stat
import sys
import wave

import pytest

from pipelette.audio import RATE, silence
from pipelette.voice import PiperVoice, VoiceError

VOICE = "fr_FR-test-medium"


@pytest.fixture
def voices(tmp_path):
    folder = tmp_path / "voices"
    folder.mkdir()
    (folder / f"{VOICE}.onnx").write_bytes(b"model")
    (folder / f"{VOICE}.onnx.json").write_text("{}")
    return folder


@pytest.fixture
def piper(tmp_path):
    """A program standing in for `python -m piper`.

    It notes its arguments, then writes one second of a 440 Hz tone at
    22 050 Hz to the file it was asked for, as Piper would write a voice.
    Dropping a file named "broken", "garbage" or "slow" next to it changes
    what it does.
    """
    model = tmp_path / "model.wav"
    with wave.open(str(model), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(22050)
        tone = (int(9000 * math.sin(2 * math.pi * 440 * i / 22050)) for i in range(22050))
        file.writeframes(array.array("h", tone).tobytes())

    program = tmp_path / "fake-piper"
    program.write_text(
        f"""#!{sys.executable}
import json, os, shutil, sys, time
here = {str(tmp_path)!r}
arguments = sys.argv[1:]
with open(os.path.join(here, "arguments.json"), "w") as file:
    json.dump(arguments, file)
if os.path.exists(os.path.join(here, "broken")):
    sys.stderr.write("Traceback...\\nRuntimeError: secret internal detail\\n")
    sys.exit(1)
if os.path.exists(os.path.join(here, "slow")):
    time.sleep(30)
target = arguments[arguments.index("-f") + 1]
if os.path.exists(os.path.join(here, "garbage")):
    open(target, "w").write("not a recording")
else:
    shutil.copy({str(model)!r}, target)
"""
    )
    program.chmod(stat.S_IRWXU)
    return program


def arguments(tmp_path):
    return json.loads((tmp_path / "arguments.json").read_text())


# --- is the voice installed? ------------------------------------------------


def test_installed_voice_passes_the_check(voices, piper):
    PiperVoice(VOICE, voices, python=str(piper)).check()


@pytest.mark.parametrize("missing", [".onnx", ".onnx.json"])
def test_voice_with_a_missing_file_is_reported(voices, piper, missing):
    (voices / f"{VOICE}{missing}").unlink()
    voice = PiperVoice(VOICE, voices, python=str(piper))

    with pytest.raises(VoiceError, match=f"'{VOICE}' is not installed"):
        voice.check()
    with pytest.raises(VoiceError, match="not installed"):
        voice.synthesize("Hello")


def test_missing_voices_folder_is_reported(tmp_path, piper):
    with pytest.raises(VoiceError, match="not installed"):
        PiperVoice(VOICE, tmp_path / "nowhere", python=str(piper)).check()


# --- making the voice --------------------------------------------------------


def test_text_becomes_sound_ready_for_the_modem(voices, piper):
    sound = PiperVoice(VOICE, voices, volume=45, repeat=2, python=str(piper)).synthesize("Hello")

    phrase = RATE * 2  # one second at 16 kHz, 16 bits
    gap = len(silence(0.8))
    assert len(sound) == len(silence(1.0)) + (phrase + gap) * 2
    assert sound.startswith(silence(1.0))

    samples = array.array("h")
    samples.frombytes(sound[len(silence(1.0)) : len(silence(1.0)) + phrase])
    assert 14000 < max(abs(value) for value in samples) <= 0.45 * 32767 + 1


def test_repeat_and_volume_are_applied(voices, piper):
    once = PiperVoice(VOICE, voices, volume=90, repeat=1, python=str(piper)).synthesize("Hello")

    assert len(once) == len(silence(1.0)) + RATE * 2 + len(silence(0.8))
    samples = array.array("h")
    samples.frombytes(once)
    assert max(abs(value) for value in samples) > 28000


def test_piper_is_called_with_the_voice_its_folder_and_the_text(voices, piper, tmp_path):
    PiperVoice(VOICE, voices, python=str(piper)).synthesize("The backup is done.")

    called = arguments(tmp_path)
    assert called[:6] == ["-m", "piper", "-m", VOICE, "--data-dir", str(voices)]
    assert called[6] == "-f"
    assert called[7].endswith("voice.wav")
    assert called[8:] == ["--", "The backup is done."]


@pytest.mark.parametrize("text", ["--help", "-m other-voice", "$(reboot); `id` && 'x' \"y\""])
def test_text_cannot_be_taken_for_an_option_or_a_command(voices, piper, tmp_path, text):
    PiperVoice(VOICE, voices, python=str(piper)).synthesize(text)

    assert arguments(tmp_path)[-2:] == ["--", text]


def test_recording_is_not_left_behind(voices, piper, tmp_path):
    PiperVoice(VOICE, voices, python=str(piper)).synthesize("Hello")

    recording = arguments(tmp_path)[7]
    assert not (tmp_path / recording).exists()


# --- when Piper fails --------------------------------------------------------


def test_failure_of_piper_is_reported_without_its_internals(voices, piper, tmp_path):
    (tmp_path / "broken").touch()

    with pytest.raises(VoiceError) as caught:
        PiperVoice(VOICE, voices, python=str(piper)).synthesize("Hello")

    assert str(caught.value) == "The voice could not be made."
    assert "secret" not in str(caught.value)


def test_unusable_recording_is_reported(voices, piper, tmp_path):
    (tmp_path / "garbage").touch()

    with pytest.raises(VoiceError, match="could not be made"):
        PiperVoice(VOICE, voices, python=str(piper)).synthesize("Hello")


def test_piper_that_never_ends_is_given_up(voices, piper, tmp_path):
    (tmp_path / "slow").touch()

    with pytest.raises(VoiceError, match="too long"):
        PiperVoice(VOICE, voices, python=str(piper), timeout=0.5).synthesize("Hello")


def test_missing_program_is_reported(voices, tmp_path):
    voice = PiperVoice(VOICE, voices, python=str(tmp_path / "no-such-program"))

    with pytest.raises(VoiceError, match="cannot be started"):
        voice.synthesize("Hello")
