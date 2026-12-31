"""The sound of one call: what the caller says comes in, what the assistant says goes out."""
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio

from phone_assistant.speech import FRAME, RATE

SILENCE_AFTER = 0.1  # Windows sends no data while a speaker is silent, so fill the gap after this long


def resample(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or not len(samples):
        return samples
    if src_rate > dst_rate:  # average neighbours first, so high sounds don't fold into the speech band
        width = max(1, round(src_rate / dst_rate))
        samples = np.convolve(samples, np.ones(width) / width, mode="same")
    positions = np.arange(int(len(samples) * dst_rate / src_rate)) * src_rate / dst_rate
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


class CallAudio:
    """`hear` and `speak` are device descriptions from find_devices()."""

    def __init__(self, hear: dict, speak: dict):
        self._audio = pyaudio.PyAudio()
        self._lock = threading.Lock()
        self._heard = np.zeros(0, dtype=np.float32)
        self._last_sound = time.monotonic()
        self._gap_filled = 0.0  # seconds of silence made up since the last sound
        self._to_play = np.zeros(0, dtype=np.float32)
        self.began: float | None = None  # when the sound that is playing started
        self._hear_rate, self._hear_channels = int(hear["defaultSampleRate"]), hear["maxInputChannels"]
        self._speak_rate, self._speak_channels = int(speak["defaultSampleRate"]), min(2, speak["maxOutputChannels"])
        self._streams = []
        self._speak_delay = 0.0  # seconds Windows needs to play what it is given
        try:
            self._streams.append(self._audio.open(
                format=pyaudio.paFloat32, channels=self._hear_channels, rate=self._hear_rate, input=True,
                input_device_index=hear["index"], frames_per_buffer=self._hear_rate // 50, stream_callback=self._on_heard,
            ))
            self._streams.append(self._audio.open(
                format=pyaudio.paFloat32, channels=self._speak_channels, rate=self._speak_rate, output=True,
                output_device_index=speak["index"], frames_per_buffer=self._speak_rate // 50, stream_callback=self._on_play,
            ))
            self._speak_delay = self._streams[1].get_output_latency()
        except Exception:
            self.close()
            raise

    def _on_heard(self, data, frame_count, time_info, status):
        mono = np.frombuffer(data, dtype=np.float32).reshape(-1, self._hear_channels).mean(axis=1)
        mono = resample(mono, self._hear_rate, RATE)
        with self._lock:
            self._heard = np.concatenate([self._heard, mono])
            self._last_sound, self._gap_filled = time.monotonic(), 0.0
        return None, pyaudio.paContinue

    def _on_play(self, data, frame_count, time_info, status):
        with self._lock:
            now, self._to_play = self._to_play[:frame_count], self._to_play[frame_count:]
            if len(now) and self.began is None:
                self.began = time.monotonic() + self._speak_delay
        out = np.zeros(frame_count, dtype=np.float32)
        out[: len(now)] = now
        return np.repeat(out, self._speak_channels).tobytes(), pyaudio.paContinue

    def read(self) -> np.ndarray:
        """Waits for the next 32 ms of the caller's side."""
        while True:
            with self._lock:
                if len(self._heard) >= FRAME:
                    frame, self._heard = self._heard[:FRAME], self._heard[FRAME:]
                    return frame
                # Silence is made up as fast as time passes, so the end of a sentence is noticed without delay.
                gap = time.monotonic() - self._last_sound
                silent = gap > SILENCE_AFTER and self._gap_filled + FRAME / RATE <= gap
                if silent:
                    self._gap_filled += FRAME / RATE
            if silent:
                return np.zeros(FRAME, dtype=np.float32)
            time.sleep(0.005)

    def play(self, samples: np.ndarray, rate: int) -> None:
        samples = resample(samples, rate, self._speak_rate)
        with self._lock:
            if not len(self._to_play):
                self.began = None
            self._to_play = np.concatenate([self._to_play, samples])

    def behind(self) -> float:
        """Seconds of the caller's sound that wait to be read."""
        with self._lock:
            return len(self._heard) / RATE

    def seconds_left(self) -> float:
        with self._lock:
            return len(self._to_play) / self._speak_rate

    def stop_playing(self) -> None:
        with self._lock:
            self._to_play = np.zeros(0, dtype=np.float32)

    def close(self) -> None:
        for stream in self._streams:
            stream.stop_stream()
            stream.close()
        self._audio.terminate()


def find_devices(hear: str, speak: str) -> tuple[dict, dict]:
    """`hear` is "speaker" (whatever the laptop plays), "microphone", or the start of a device's name.
    `speak` is "speaker" or the start of a device's name."""
    audio = pyaudio.PyAudio()
    try:
        wasapi = audio.get_host_api_info_by_type(pyaudio.paWASAPI)["index"]
        found = [d for d in map(audio.get_device_info_by_index, range(audio.get_device_count())) if d["hostApi"] == wasapi]

        def named(start: str, channels: str) -> dict:
            for d in found:
                if d[channels] > 0 and d["name"].lower().startswith(start.lower()):
                    return d
            raise LookupError(f'Windows has no sound device whose name starts with "{start}".')

        if hear == "speaker":
            source = audio.get_default_wasapi_loopback()
        elif hear == "microphone":
            source = audio.get_default_wasapi_device(d_in=True)
        else:
            source = named(hear, "maxInputChannels")
        target = audio.get_default_wasapi_device(d_out=True) if speak == "speaker" else named(speak, "maxOutputChannels")
        return source, target
    finally:
        audio.terminate()
