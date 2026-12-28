"""Ears (the caller's voice to text) and voice (text to speech). Both run on this PC, for free."""
import os

import numpy as np
import sherpa_onnx
from piper_tts import PiperVoice

from phone_assistant.models import RECOGNIZER, SPEECH_DETECTOR, VOICE
from phone_assistant.text import speakable, tidy_transcript

RATE = 16000
FRAME = 512  # samples per step of the speech detector, 32 ms
PAUSE_NOTICED = 0.16  # seconds of silence before the words are written down, long before the turn is over
LONGEST_TURN = 25.0
FRESH_DETECTOR = 3.0  # the detector notices pauses later and later the longer it runs, so it starts anew this often
BEFORE_SPEECH = 0.5  # sound kept from before the detector is sure, so the first word is complete
THREADS = min(4, os.cpu_count() or 1)


def _detector(shortest_speech: float) -> sherpa_onnx.VoiceActivityDetector:
    silero = sherpa_onnx.SileroVadModelConfig(
        model=str(SPEECH_DETECTOR), min_silence_duration=PAUSE_NOTICED, min_speech_duration=shortest_speech,
        window_size=FRAME, max_speech_duration=LONGEST_TURN,
    )
    return sherpa_onnx.VoiceActivityDetector(
        sherpa_onnx.VadModelConfig(silero_vad=silero, sample_rate=RATE), buffer_size_in_seconds=60
    )


def last_sound(sound: np.ndarray) -> int:
    """Where the last word ends. The detector itself hears a word up to 60 ms longer than it lasts."""
    step = RATE // 100
    levels = np.sqrt((sound[: len(sound) // step * step].reshape(-1, step) ** 2).mean(axis=1))
    if not len(levels) or not levels.max():
        return len(sound)
    return int(np.nonzero(levels > levels.max() * 0.05)[0][-1] + 1) * step


class Ears:
    """Follows the caller's turn: it starts when they speak, and lasts until end_turn(), however often they pause."""

    def __init__(self):
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(RECOGNIZER / "encoder.int8.onnx"),
            decoder=str(RECOGNIZER / "decoder.int8.onnx"),
            joiner=str(RECOGNIZER / "joiner.int8.onnx"),
            tokens=str(RECOGNIZER / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=THREADS,
        )
        self._speech = _detector(0.25)  # sure that someone speaks: starts a turn, and interrupts the assistant
        self._any_voice = _detector(0.06)  # also hears short words such as "at", so a turn doesn't end on them
        self.reset()
        self.transcribe(np.zeros(RATE, dtype=np.float32))  # the first use is slow, so it must not be the caller's

    @property
    def caller_is_talking(self) -> bool:
        return self._speech.is_speech_detected()

    @property
    def quiet_for(self) -> float:
        """Seconds since the caller's last sound."""
        if self._voiced:
            return 0.0
        return (self._heard - self._voice_ended) / RATE

    def feed(self, frame: np.ndarray) -> bool:
        """Takes the next 32 ms of sound. True when the caller has just paused, or has talked for very long."""
        self._sound.append(frame)
        self._heard += len(frame)
        for detector in (self._speech, self._any_voice):
            detector.accept_waveform(frame)
            while not detector.empty():
                detector.pop()
        was_voiced, self._voiced = self._voiced, self._any_voice.is_speech_detected() or self.caller_is_talking
        if self.caller_is_talking:
            self.in_turn = True
        if not self.in_turn:
            del self._sound[: -int(BEFORE_SPEECH * RATE / FRAME)]
            if not self._voiced and self._heard - self._detectors_since > FRESH_DETECTOR * RATE:
                self._start_detectors()
            return False
        if was_voiced and not self._voiced:
            self._voice_ended = self._heard - int(PAUSE_NOTICED * RATE)
            return True
        return False

    @property
    def turn_is_too_long(self) -> bool:
        return self.in_turn and len(self._sound) * FRAME / RATE > LONGEST_TURN

    def turn_so_far(self) -> tuple[np.ndarray, float]:
        """The caller's turn, and how many seconds ago its last word ended."""
        sound = np.concatenate(self._sound)
        return sound, (len(sound) - last_sound(sound)) / RATE

    def end_turn(self) -> None:
        self.in_turn = False
        self._sound = []
        self._start_detectors()

    def _start_detectors(self) -> None:
        self._detectors_since = self._heard
        for detector in (self._speech, self._any_voice):
            detector.reset()
            while not detector.empty():
                detector.pop()

    def transcribe(self, speech: np.ndarray) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(RATE, speech)
        self._recognizer.decode_stream(stream)
        return tidy_transcript(stream.result.text)

    def reset(self) -> None:
        self._heard = self._voice_ended = 0
        self._voiced = False
        self.end_turn()


class Voice:
    def __init__(self):
        self._voice = PiperVoice.load(str(VOICE))
        self.say("Hello.")  # the first use is slow, so it must not be during a call

    def say(self, text: str) -> tuple[np.ndarray, int]:
        chunks = list(self._voice.synthesize(speakable(text)))
        if not chunks:
            return np.zeros(0, dtype=np.float32), RATE
        samples, rate = np.concatenate([c.audio_float_array for c in chunks]), chunks[0].sample_rate
        loud = np.nonzero(np.abs(samples) > 0.01)[0]
        return samples[max(0, loud[0] - rate // 100):] if len(loud) else samples, rate  # Piper starts with 60 ms of silence
