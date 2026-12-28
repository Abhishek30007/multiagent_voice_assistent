"""Ears (the caller's voice to text) and voice (text to speech). Both run on this PC, for free."""
import os

import numpy as np
import sherpa_onnx
from piper_tts import PiperVoice

from phone_assistant.models import RECOGNIZER, SPEECH_DETECTOR, VOICE
from phone_assistant.text import speakable, tidy_transcript

RATE = 16000
FRAME = 512  # samples per step of the speech detector, 32 ms
PAUSE_ENDS_TURN = 0.6  # seconds of silence that mean the caller has finished
THREADS = min(4, os.cpu_count() or 1)


class Ears:
    def __init__(self):
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(RECOGNIZER / "encoder.int8.onnx"),
            decoder=str(RECOGNIZER / "decoder.int8.onnx"),
            joiner=str(RECOGNIZER / "joiner.int8.onnx"),
            tokens=str(RECOGNIZER / "tokens.txt"),
            model_type="nemo_transducer",
            num_threads=THREADS,
        )
        silero = sherpa_onnx.SileroVadModelConfig(
            model=str(SPEECH_DETECTOR), min_silence_duration=PAUSE_ENDS_TURN, min_speech_duration=0.25,
            window_size=FRAME, max_speech_duration=25,
        )
        self._detector = sherpa_onnx.VoiceActivityDetector(
            sherpa_onnx.VadModelConfig(silero_vad=silero, sample_rate=RATE), buffer_size_in_seconds=60
        )

    @property
    def caller_is_talking(self) -> bool:
        return self._detector.is_speech_detected()

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        """Takes the next 32 ms of sound. Returns what the caller said once they stop talking."""
        self._detector.accept_waveform(frame)
        if self._detector.empty():
            return None
        speech = np.array(self._detector.front.samples, dtype=np.float32)
        self._detector.pop()
        return speech

    def transcribe(self, speech: np.ndarray) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(RATE, speech)
        self._recognizer.decode_stream(stream)
        return tidy_transcript(stream.result.text)

    def reset(self) -> None:
        self._detector.reset()
        while not self._detector.empty():
            self._detector.pop()


class Voice:
    def __init__(self):
        self._voice = PiperVoice.load(str(VOICE))

    def say(self, text: str) -> tuple[np.ndarray, int]:
        chunks = list(self._voice.synthesize(speakable(text)))
        if not chunks:
            return np.zeros(0, dtype=np.float32), RATE
        return np.concatenate([c.audio_float_array for c in chunks]), chunks[0].sample_rate
