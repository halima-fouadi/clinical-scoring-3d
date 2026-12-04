"""Local multilingual dictation. Audio is processed in memory, never saved."""
from __future__ import annotations

import io
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

MAX_SECONDS = 180
MAX_BYTES = 40 * 1024 * 1024
MEDICAL_VOCABULARY = (
    "Pulmonary nodule, chest CT, spiculation, lobulation. "
    "Nodule pulmonaire, scanner thoracique, spiculation, lobulation. "
    "عقدة رئوية، تصوير مقطعي للصدر."
)


class DictationError(ValueError):
    pass


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str


def validate_recording(audio: bytes) -> None:
    if not audio or len(audio) > MAX_BYTES:
        raise DictationError("The recording is empty or too large. Keep voice comments under 3 minutes.")
    try:
        with wave.open(io.BytesIO(audio), "rb") as recording:
            duration = recording.getnframes() / recording.getframerate()
            if duration <= 0 or duration > MAX_SECONDS:
                raise DictationError("The recording must contain audio and last no longer than 3 minutes.")
    except (wave.Error, EOFError, ZeroDivisionError) as error:
        raise DictationError("The audio recording could not be read. Please record your comment again.") from error


def append_transcript(current: str, text: str) -> str:
    """Keep the existing draft and append dictation in its original language."""
    text = text.strip()
    if not text:
        return current
    return current.rstrip() + "\n" + text if current.strip() else text


class LocalTranscriber:
    def __init__(self, model_dir: Path, model_name: str = "base"):
        self.model_dir = model_dir
        self.model_name = model_name
        self.model = None
        self.lock = threading.Lock()

    def transcribe(self, audio: bytes) -> Transcript:
        validate_recording(audio)
        # Limit CPU and memory use; only one inference runs at a time.
        with self.lock:
            if self.model is None:
                from faster_whisper import WhisperModel
                self.model = WhisperModel(self.model_name, device="cpu", compute_type="int8",
                                          cpu_threads=2, num_workers=1,
                                          download_root=str(self.model_dir))
            segments, info = self.model.transcribe(
                io.BytesIO(audio), task="transcribe", language=None,
                beam_size=3, vad_filter=True, condition_on_previous_text=False,
                initial_prompt=MEDICAL_VOCABULARY)
            text = " ".join(segment.text.strip() for segment in segments if segment.text.strip())
        if not text:
            raise DictationError("No speech detected. Check your microphone and try again.")
        return Transcript(text=text, language=info.language)
