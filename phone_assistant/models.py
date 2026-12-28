"""Downloads the free speech models once (about 530 MB) and checks that they arrived intact."""
import hashlib
import tarfile
import urllib.request
from pathlib import Path

FOLDER = Path(__file__).resolve().parent / "models"
RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"

SPEECH_DETECTOR = FOLDER / "silero_vad.onnx"
RECOGNIZER = FOLDER / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
VOICE = FOLDER / "vits-piper-en_US-lessac-medium" / "en_US-lessac-medium.onnx"

DOWNLOADS = (
    ("asr-models/silero_vad.onnx", SPEECH_DETECTOR, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
    ("asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2", RECOGNIZER, "32138e576b4f074155bb3c51f3a7c242c741948b5fce2c6e670cfbf43ccd4775"),
    ("tts-models/vits-piper-en_US-lessac-medium.tar.bz2", VOICE.parent, "9e3febfacf0abf4270172d2958bcec246032b7e88efc2720840cc80c93de334e"),
)


def _fetch(url: str, target: Path, sha256: str) -> None:
    digest, done, shown = hashlib.sha256(), 0, -1
    with urllib.request.urlopen(url, timeout=60) as reply, open(target, "wb") as f:
        total = int(reply.headers.get("Content-Length") or 0)
        while chunk := reply.read(1 << 20):
            f.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            percent = done * 100 // total if total else 0
            if percent != shown:
                print(f"\r   {percent}%", end="", flush=True)
                shown = percent
    print()
    if digest.hexdigest() != sha256:
        target.unlink()
        raise RuntimeError(f"The download of {target.name} was damaged. Please run this again.")


def ensure_models() -> None:
    FOLDER.mkdir(exist_ok=True)
    for name, wanted, sha256 in DOWNLOADS:
        if wanted.exists():
            continue
        file = FOLDER / name.rsplit("/", 1)[1]
        print(f"Downloading {file.name} (only the first time)...")
        partial = file.with_name(file.name + ".part")
        _fetch(RELEASES + name, partial, sha256)
        if file.suffix == ".onnx":
            partial.rename(file)
            continue
        # Unpack next to the final place first, so an interrupted run is never mistaken for a complete one.
        unpacked = FOLDER / f"{wanted.name}.unpacking"
        with tarfile.open(partial) as archive:
            archive.extractall(unpacked, filter="data")
        (unpacked / wanted.name).rename(wanted)
        unpacked.rmdir()
        partial.unlink()
